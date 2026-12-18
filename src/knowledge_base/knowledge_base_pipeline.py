"""Modular Knowledge Base Construction pipeline interface (Part 2, Step 4).

Coordinates PostgreSQL, pgvector, BM25, and Neo4j infrastructure components.
Prepared as reusable orchestration interfaces without executing any database
initialization or corpus ingestion during Step 4.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from src.contracts import PreprocessedCorpusBatch, read_jsonl_models, EvidenceChunk
from src.knowledge_base.bm25_builder import BM25ArtifactBundle, BM25IndexBuilder
from src.knowledge_base.database_loader import DatabaseLoader
from src.knowledge_base.embedding_generator import EmbeddingGenerator
from src.knowledge_base.entity_extractor import BaseEntityExtractor, RuleBasedEntityExtractor
from src.knowledge_base.graph_builder import GraphBuilder
from src.knowledge_base.relationship_extractor import (
    BaseRelationshipExtractor,
    RuleBasedRelationshipExtractor,
)
from src.logging_config import get_logger

logger = get_logger("knowledge_base.pipeline")


@dataclass(frozen=True)
class KnowledgeBaseSummary:
    """Summary metrics produced when the Knowledge Base pipeline runs in Phase 8+."""

    documents_loaded: int
    chunks_loaded: int
    embeddings_loaded: int
    bm25_indexed_chunks: int
    graph_entities_loaded: int
    graph_relationships_loaded: int


class KnowledgeBasePipeline:
    """Coordinates relational, vector, BM25, and Neo4j ingestion interfaces."""

    def __init__(
        self,
        database_loader: DatabaseLoader | None = None,
        embedding_generator: EmbeddingGenerator | None = None,
        bm25_builder: BM25IndexBuilder | None = None,
        entity_extractor: BaseEntityExtractor | None = None,
        relationship_extractor: BaseRelationshipExtractor | None = None,
        graph_builder: GraphBuilder | None = None,
        settings_path: Path | str | None = None,
    ) -> None:
        self.database_loader = database_loader or DatabaseLoader(settings_path=settings_path)
        self.embedding_generator = embedding_generator or EmbeddingGenerator(settings_path=settings_path)
        self.bm25_builder = bm25_builder or BM25IndexBuilder(settings_path=settings_path)
        self.entity_extractor = entity_extractor or RuleBasedEntityExtractor(settings_path=settings_path)
        self.relationship_extractor = relationship_extractor or RuleBasedRelationshipExtractor()
        self.graph_builder = graph_builder or GraphBuilder(settings_path=settings_path)

    @staticmethod
    def load_chunks_from_jsonl(jsonl_path: Path | str) -> list[EvidenceChunk]:
        """Load and validate preprocessed Part 1 JSONL evidence chunks."""
        return read_jsonl_models(jsonl_path, EvidenceChunk)

    def build_bm25_artifacts(
        self,
        batch: PreprocessedCorpusBatch,
        persist: bool = True,
    ) -> BM25ArtifactBundle:
        """Build (and optionally serialize) the BM25 index for a validated corpus batch."""
        bundle = self.bm25_builder.build_index(batch.chunks)
        if persist:
            self.bm25_builder.save_index(bundle)
        return bundle

    def populate_relational_and_vectors(self, batch: PreprocessedCorpusBatch) -> tuple[int, int, int]:
        """Insert documents, chunks, and pgvector embeddings into PostgreSQL."""
        docs_count = self.database_loader.insert_documents(batch.documents)
        chunks_count = self.database_loader.insert_evidence_chunks(batch.chunks)
        embeddings = self.embedding_generator.generate_chunk_embeddings(batch.chunks)
        emb_count = self.database_loader.insert_chunk_embeddings(embeddings)
        return docs_count, chunks_count, emb_count

    def populate_knowledge_graph(self, batch: PreprocessedCorpusBatch) -> tuple[int, int]:
        """Extract medical entities/relationships and load them into Neo4j."""
        self.graph_builder.upsert_evidence_chunk_nodes(batch.chunks)
        entities = self.entity_extractor.extract_batch(batch.chunks)
        relationships = []
        for chunk in batch.chunks:
            relationships.extend(self.relationship_extractor.extract(entities, chunk))
        ent_count = self.graph_builder.upsert_entities(entities)
        rel_count = self.graph_builder.upsert_relationships(relationships)
        return ent_count, rel_count

    def run(self, batch: PreprocessedCorpusBatch) -> KnowledgeBaseSummary:
        """Execute full tri-modal knowledge base ingestion on a validated Part 1 batch."""
        logger.info(
            "Starting KnowledgeBasePipeline for %d documents and %d chunks",
            len(batch.documents),
            len(batch.chunks),
        )
        docs_count, chunks_count, emb_count = self.populate_relational_and_vectors(batch)
        bm25_bundle = self.build_bm25_artifacts(batch, persist=True)
        ent_count, rel_count = self.populate_knowledge_graph(batch)
        return KnowledgeBaseSummary(
            documents_loaded=docs_count,
            chunks_loaded=chunks_count,
            embeddings_loaded=emb_count,
            bm25_indexed_chunks=len(bm25_bundle.mapping.index_to_chunk_id),
            graph_entities_loaded=ent_count,
            graph_relationships_loaded=rel_count,
        )
