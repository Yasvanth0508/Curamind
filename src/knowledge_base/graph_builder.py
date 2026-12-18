"""Neo4j connection management, Cypher utilities, and graph builder infrastructure.

Provides lazy Neo4j driver management, Cypher read/write execution helpers,
schema file loading, and parameterized graph construction methods aligned with
Docs/DB-design.md. Does not connect to or populate Neo4j automatically.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, Sequence

from dotenv import load_dotenv
from neo4j import Driver, GraphDatabase
from neo4j.exceptions import Neo4jError

from src.contracts import (
    ConfigurationError,
    DatabaseConnectionError,
    EvidenceChunk,
    GraphEvidenceLink,
    MedicalEntityType,
    Neo4jRelationshipType,
    load_yaml_config,
)
from src.knowledge_base.entity_extractor import ENTITY_ID_PROPERTY, ExtractedEntity
from src.knowledge_base.relationship_extractor import ExtractedRelationship
from src.logging_config import get_logger

DEFAULT_SETTINGS_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "settings.yaml"
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

logger = get_logger("knowledge_base.graph_builder")


@dataclass(frozen=True)
class Neo4jConnectionConfig:
    """Resolved Neo4j Community Edition connection settings."""

    uri: str
    user: str | None
    password: str | None
    database: str
    connection_timeout: float
    max_connection_lifetime: float
    schema_path: Path

    @classmethod
    def from_settings(
        cls,
        settings_path: Path | str | None = None,
    ) -> Neo4jConnectionConfig:
        load_dotenv()
        cfg_path = Path(settings_path) if settings_path else DEFAULT_SETTINGS_PATH
        settings = load_yaml_config(cfg_path)
        neo_cfg = settings.get("database", {}).get("neo4j")
        if not isinstance(neo_cfg, dict):
            raise ConfigurationError("Missing 'database.neo4j' configuration in settings.yaml.")

        storage_cfg = settings.get("storage", {})
        schema_rel = storage_cfg.get("graph_schema_path", "storage/knowledge_graph/graph_schema.cypher")
        schema_path = Path(schema_rel)
        if not schema_path.is_absolute():
            schema_path = PROJECT_ROOT / schema_path

        uri = os.getenv(neo_cfg.get("uri_env", "NEO4J_URI")) or neo_cfg.get("default_uri", "bolt://localhost:7687")
        user = os.getenv(neo_cfg.get("user_env", "NEO4J_USER")) or None
        password = os.getenv(neo_cfg.get("password_env", "NEO4J_PASSWORD")) or None
        database = os.getenv(neo_cfg.get("database_env", "NEO4J_DATABASE")) or neo_cfg.get("default_database", "neo4j")

        return cls(
            uri=uri,
            user=user,
            password=password,
            database=database,
            connection_timeout=float(neo_cfg.get("connection_timeout", 15)),
            max_connection_lifetime=float(neo_cfg.get("max_connection_lifetime", 3600)),
            schema_path=schema_path,
        )

    def validate_credentials(self) -> tuple[str, str]:
        if not self.user or not self.password:
            raise ConfigurationError(
                "Missing Neo4j credentials. Set NEO4J_USER and NEO4J_PASSWORD."
            )
        return self.user, self.password


class Neo4jConnectionManager:
    """Lazy Neo4j GraphDatabase driver manager."""

    def __init__(self, config: Neo4jConnectionConfig | None = None) -> None:
        self.config = config or Neo4jConnectionConfig.from_settings()
        self._driver: Driver | None = None

    def get_driver(self) -> Driver:
        if self._driver is None:
            user, password = self.config.validate_credentials()
            try:
                self._driver = GraphDatabase.driver(
                    self.config.uri,
                    auth=(user, password),
                    connection_timeout=self.config.connection_timeout,
                    max_connection_lifetime=self.config.max_connection_lifetime,
                )
                logger.info("Initialized Neo4j driver (uri=%s, db=%s)", self.config.uri, self.config.database)
            except Neo4jError as exc:
                raise DatabaseConnectionError(f"Failed to initialize Neo4j driver: {exc}") from exc
        return self._driver

    @contextmanager
    def session(self) -> Iterator[Any]:
        driver = self.get_driver()
        session = driver.session(database=self.config.database)
        try:
            yield session
        except Neo4jError as exc:
            raise DatabaseConnectionError(f"Neo4j Cypher execution error: {exc}") from exc
        finally:
            session.close()

    def verify_connectivity(self) -> bool:
        driver = self.get_driver()
        try:
            driver.verify_connectivity()
        except Neo4jError as exc:
            raise DatabaseConnectionError(f"Neo4j connectivity check failed: {exc}") from exc
        return True

    def close(self) -> None:
        if self._driver is not None:
            self._driver.close()
            self._driver = None
            logger.info("Closed Neo4j driver.")


class GraphBuilder:
    """Parameterized Cypher execution and Neo4j Knowledge Graph construction interface."""

    def __init__(
        self,
        connection_manager: Neo4jConnectionManager | None = None,
        settings_path: Path | str | None = None,
    ) -> None:
        self.conn_manager = connection_manager or Neo4jConnectionManager(
            Neo4jConnectionConfig.from_settings(settings_path)
        )

    def load_graph_schema_statements(self) -> list[str]:
        """Load and split executable Cypher statements from graph_schema.cypher without running them."""
        schema_path = self.conn_manager.config.schema_path
        if not schema_path.exists():
            raise ConfigurationError(f"Neo4j schema file not found: {schema_path}")
        raw_lines = [
            line
            for line in schema_path.read_text(encoding="utf-8").splitlines()
            if not line.strip().startswith("//")
        ]
        joined = "\n".join(raw_lines)
        return [stmt.strip() for stmt in joined.split(";") if stmt.strip()]

    def execute_read(
        self,
        cypher: str,
        parameters: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Execute a read Cypher query and return record dictionaries."""
        with self.conn_manager.session() as session:
            return session.execute_read(lambda tx: [dict(record) for record in tx.run(cypher, parameters or {})])

    def execute_write(
        self,
        cypher: str,
        parameters: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Execute a write Cypher query and return summary/record dictionaries."""
        with self.conn_manager.session() as session:
            return session.execute_write(lambda tx: [dict(record) for record in tx.run(cypher, parameters or {})])

    @staticmethod
    def build_entity_merge_cypher(label: MedicalEntityType) -> str:
        """Build a schema-validated parameterized MERGE query for a medical entity node."""
        validated_label = MedicalEntityType(label)
        id_prop = ENTITY_ID_PROPERTY[validated_label]
        return (
            f"MERGE (n:{validated_label.value} {{{id_prop}: $entity_id}}) "
            "SET n.name = $name "
            "RETURN n"
        )

    @staticmethod
    def build_relationship_merge_cypher(
        source_label: MedicalEntityType,
        relationship_type: Neo4jRelationshipType,
        target_label: MedicalEntityType,
    ) -> str:
        """Build a schema-validated parameterized MERGE query for a relationship."""
        src_enum = MedicalEntityType(source_label)
        rel_enum = Neo4jRelationshipType(relationship_type)
        tgt_enum = MedicalEntityType(target_label)
        src_id_prop = ENTITY_ID_PROPERTY[src_enum]
        tgt_id_prop = ENTITY_ID_PROPERTY[tgt_enum]
        return (
            f"MATCH (a:{src_enum.value} {{{src_id_prop}: $source_id}}), "
            f"(b:{tgt_enum.value} {{{tgt_id_prop}: $target_id}}) "
            f"MERGE (a)-[r:{rel_enum.value} {{chunk_id: $chunk_id, document_id: $document_id}}]->(b) "
            "SET r.supporting_sentence = $supporting_sentence, "
            "r.validation_method = $validation_method, "
            "r.validation_status = $validation_status "
            "RETURN type(r) AS relationship_type"
        )

    def upsert_evidence_chunk_nodes(self, chunks: Sequence[EvidenceChunk]) -> int:
        """Create or update EvidenceChunk nodes preserving chunk_id traceability."""
        cypher = (
            "MERGE (c:EvidenceChunk {chunk_id: $chunk_id}) "
            "SET c.document_id = $document_id "
            "RETURN c.chunk_id AS chunk_id"
        )
        for chunk in chunks:
            self.execute_write(cypher, {"chunk_id": chunk.chunk_id, "document_id": chunk.document_id})
        return len(chunks)

    def upsert_entities(self, entities: Sequence[ExtractedEntity]) -> int:
        """Create or update medical entity nodes and link SUPPORTED_BY EvidenceChunk."""
        for entity in entities:
            label_enum = MedicalEntityType(entity.label)
            id_prop = ENTITY_ID_PROPERTY[label_enum]
            merge_cypher = self.build_entity_merge_cypher(label_enum)
            self.execute_write(
                merge_cypher,
                {"entity_id": entity.entity_id, "name": entity.name},
            )
            link = GraphEvidenceLink(
                entity_label=label_enum.value,
                entity_id=entity.entity_id,
                chunk_id=entity.chunk_id,
                document_id=entity.document_id,
            )
            support_cypher = (
                f"MATCH (e:{label_enum.value} {{{id_prop}: $entity_id}}), "
                "(c:EvidenceChunk {chunk_id: $chunk_id}) "
                "MERGE (e)-[:SUPPORTED_BY {document_id: $document_id}]->(c)"
            )
            self.execute_write(
                support_cypher,
                {
                    "entity_id": link.entity_id,
                    "chunk_id": link.chunk_id,
                    "document_id": link.document_id,
                },
            )
        return len(entities)

    def upsert_relationships(self, relationships: Sequence[ExtractedRelationship]) -> int:
        """Create or update validated relationships with provenance in Neo4j."""
        for rel in relationships:
            cypher = self.build_relationship_merge_cypher(
                MedicalEntityType(rel.source_label),
                Neo4jRelationshipType(rel.relationship_type),
                MedicalEntityType(rel.target_label),
            )
            self.execute_write(
                cypher,
                {
                    "source_id": rel.source_id,
                    "target_id": rel.target_id,
                    "chunk_id": rel.chunk_id,
                    "document_id": rel.document_id,
                    "supporting_sentence": rel.supporting_sentence,
                    "validation_method": rel.validation_method,
                    "validation_status": rel.validation_status,
                },
            )
        return len(relationships)
