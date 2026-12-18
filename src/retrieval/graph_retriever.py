"""Neo4j Knowledge Graph evidence retriever for CuraMind (Part 2, Step 5).

Constructs safe, parameterized Cypher queries in Python from the structured
graph_query generated in Step 3 (never executes unrestricted LLM Cypher),
retrieves supporting evidence chunk IDs via SUPPORTED_BY links, and returns
normalized RetrievalResult records.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.contracts import (
    ConfigurationError,
    DatabaseConnectionError,
    GraphQuery,
    MedicalEntityType,
    Neo4jRelationshipType,
    QueryId,
    RetrievalError,
    RetrievalMethod,
    RetrievalResult,
    RetrievalSettingsConfig,
    extract_document_id_from_chunk_id,
    load_yaml_config,
)
from src.knowledge_base.graph_builder import GraphBuilder
from src.logging_config import get_logger

DEFAULT_RETRIEVAL_CONFIG_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "retrieval.yaml"

logger = get_logger("retrieval.graph")


class GraphRetriever:
    """Retrieves supporting evidence chunks from Neo4j using parameterized Cypher."""

    def __init__(
        self,
        retrieval_config_path: Path | str | None = None,
        settings_path: Path | str | None = None,
        graph_builder: GraphBuilder | None = None,
    ) -> None:
        cfg_path = Path(retrieval_config_path) if retrieval_config_path else DEFAULT_RETRIEVAL_CONFIG_PATH
        raw_cfg = load_yaml_config(cfg_path)
        ret_section = raw_cfg.get("retrieval")
        if not isinstance(ret_section, dict):
            raise ConfigurationError("Missing 'retrieval' section in retrieval.yaml.")

        self.retrieval_settings = RetrievalSettingsConfig.model_validate(ret_section)
        graph_cfg = self.retrieval_settings.graph
        self.enabled: bool = bool(graph_cfg.get("enabled", True))
        self.top_k: int = int(graph_cfg.get("top_k", self.retrieval_settings.default_top_k))
        self.max_hops: int = max(1, int(graph_cfg.get("max_hops", 2)))
        self.include_evidence_links: bool = bool(graph_cfg.get("include_evidence_links", True))
        self.allowed_relationships: set[str] = {
            str(r) for r in graph_cfg.get("relationship_types", [])
        }

        self.graph_builder = graph_builder or GraphBuilder(settings_path=settings_path)

    def _validate_graph_query(self, graph_query: GraphQuery | dict[str, Any]) -> GraphQuery:
        if isinstance(graph_query, GraphQuery):
            parsed = graph_query
        elif isinstance(graph_query, dict):
            try:
                parsed = GraphQuery.model_validate(graph_query)
            except Exception as exc:
                raise RetrievalError(f"Invalid graph_query payload: {exc}") from exc
        else:
            raise RetrievalError("graph_query must be a GraphQuery or dict.")

        if not parsed.entities:
            raise RetrievalError("Invalid graph query: at least one medical entity is required.")

        return parsed

    def build_parameterized_cypher(
        self,
        graph_query: GraphQuery,
        top_k: int,
    ) -> tuple[str, dict[str, Any]]:
        """Construct a safe, parameterized Cypher query strictly from allow-listed labels/rels."""
        allowed_labels = {e.value for e in MedicalEntityType}
        entity_specs = [
            {
                "name": ent.name.strip().lower(),
                "type": MedicalEntityType(ent.type).value,
            }
            for ent in graph_query.entities
            if MedicalEntityType(ent.type).value in allowed_labels
        ]
        entity_names = [spec["name"] for spec in entity_specs]

        # Resolve relationship types strictly against Neo4jRelationshipType + retrieval.yaml allow-list
        candidate_rels = [
            Neo4jRelationshipType(rel).value
            for rel in graph_query.relationships
            if Neo4jRelationshipType(rel) != Neo4jRelationshipType.SUPPORTED_BY
        ]
        if self.allowed_relationships:
            candidate_rels = [r for r in candidate_rels if r in self.allowed_relationships]

        if not candidate_rels:
            candidate_rels = [
                r.value
                for r in Neo4jRelationshipType
                if r != Neo4jRelationshipType.SUPPORTED_BY
                and (not self.allowed_relationships or r.value in self.allowed_relationships)
            ]

        rel_pattern = "|".join(candidate_rels)
        cypher = (
            "UNWIND $entity_specs AS spec "
            "MATCH (seed) "
            "WHERE spec.type IN labels(seed) AND toLower(seed.name) = spec.name "
            "OPTIONAL MATCH (seed)-[:"
            f"{rel_pattern}*1..{self.max_hops}"
            "]-(neighbor) "
            "WITH collect(DISTINCT seed) + collect(DISTINCT neighbor) AS matched_nodes, "
            "count(DISTINCT seed) AS direct_hits "
            "UNWIND matched_nodes AS m "
            "MATCH (m)-[:SUPPORTED_BY]->(c:EvidenceChunk) "
            "WITH c.chunk_id AS chunk_id, "
            "coalesce(c.document_id, '') AS document_id, "
            "count(DISTINCT m) AS matched_entities, "
            "max(direct_hits) AS seed_hits "
            "RETURN chunk_id, document_id, matched_entities, seed_hits "
            "ORDER BY matched_entities DESC, seed_hits DESC, chunk_id ASC "
            "LIMIT $top_k"
        )
        params: dict[str, Any] = {
            "entity_specs": entity_specs,
            "entity_names": entity_names,
            "top_k": int(top_k),
            "filters": dict(graph_query.parameters),
        }
        return cypher, params

    def retrieve(
        self,
        query_id: QueryId,
        graph_query: GraphQuery | dict[str, Any],
        top_k: int | None = None,
    ) -> list[RetrievalResult]:
        """Execute parameterized Neo4j graph retrieval and return RetrievalResult records."""
        if not self.enabled:
            logger.info("Graph retriever is disabled in retrieval.yaml.")
            return []

        k = top_k if top_k is not None else self.top_k
        if k <= 0:
            raise RetrievalError(f"top_k must be positive, got {k}")

        validated_query = self._validate_graph_query(graph_query)
        cypher, params = self.build_parameterized_cypher(validated_query, top_k=k)

        try:
            rows = self.graph_builder.execute_read(cypher, parameters=params)
        except (DatabaseConnectionError, ConfigurationError, ValueError) as exc:
            raise RetrievalError(f"Knowledge Graph retrieval failed for query {query_id}: {exc}") from exc

        if not rows:
            logger.info("Knowledge Graph retrieval returned 0 matching chunks for query %s.", query_id)
            return []

        max_hits = max(int(row.get("matched_entities") or 1) for row in rows)
        entity_denominator = max(len(validated_query.entities), max_hits, 1)

        results: list[RetrievalResult] = []
        for rank, row in enumerate(rows[:k], start=1):
            chunk_id = str(row["chunk_id"])
            raw_doc_id = str(row.get("document_id") or "").strip()
            doc_id = raw_doc_id or extract_document_id_from_chunk_id(chunk_id)
            matched = float(row.get("matched_entities") or 1.0)
            score = round(min(1.0, max(0.0, matched / entity_denominator)), 6)
            results.append(
                RetrievalResult(
                    query_id=query_id,
                    chunk_id=chunk_id,
                    document_id=doc_id,
                    retrieval_method=RetrievalMethod.GRAPH,
                    retrieval_score=score,
                    retrieval_rank=rank,
                )
            )
        return results
