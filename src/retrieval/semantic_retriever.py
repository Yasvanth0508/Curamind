"""Dense semantic evidence retriever backed by biomedical embeddings and pgvector.

Generates query embeddings via Step 4 EmbeddingGenerator and searches PostgreSQL
pgvector via Step 4 DatabaseLoader. Does not execute against a live DB unless called.
"""

from __future__ import annotations

from pathlib import Path

from src.contracts import (
    ConfigurationError,
    CuraMindError,
    DatabaseConnectionError,
    QueryId,
    RetrievalError,
    RetrievalMethod,
    RetrievalResult,
    RetrievalSettingsConfig,
    StorageAlignmentError,
    extract_document_id_from_chunk_id,
    load_yaml_config,
)
from src.knowledge_base.database_loader import DatabaseLoader
from src.knowledge_base.embedding_generator import EmbeddingGenerator
from src.logging_config import get_logger

DEFAULT_RETRIEVAL_CONFIG_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "retrieval.yaml"

logger = get_logger("retrieval.semantic")


class SemanticRetriever:
    """Retrieves top-K clinical evidence chunks using pgvector cosine similarity."""

    def __init__(
        self,
        retrieval_config_path: Path | str | None = None,
        settings_path: Path | str | None = None,
        embedding_generator: EmbeddingGenerator | None = None,
        database_loader: DatabaseLoader | None = None,
    ) -> None:
        cfg_path = Path(retrieval_config_path) if retrieval_config_path else DEFAULT_RETRIEVAL_CONFIG_PATH
        raw_cfg = load_yaml_config(cfg_path)
        ret_section = raw_cfg.get("retrieval")
        if not isinstance(ret_section, dict):
            raise ConfigurationError("Missing 'retrieval' section in retrieval.yaml.")

        self.retrieval_settings = RetrievalSettingsConfig.model_validate(ret_section)
        sem_cfg = self.retrieval_settings.semantic
        self.enabled: bool = bool(sem_cfg.get("enabled", True))
        self.top_k: int = int(sem_cfg.get("top_k", self.retrieval_settings.default_top_k))
        self.distance_metric: str = str(sem_cfg.get("distance_metric", "cosine")).lower()
        self.min_similarity: float = float(sem_cfg.get("min_similarity", 0.0))
        ef_search = sem_cfg.get("ef_search")
        if ef_search is not None and (isinstance(ef_search, bool) or not isinstance(ef_search, int) or ef_search <= 0):
            raise ConfigurationError(f"retrieval.semantic.ef_search must be a positive integer, got {ef_search!r}")
        self.ef_search: int | None = ef_search

        self.embedding_generator = embedding_generator or EmbeddingGenerator(settings_path=settings_path)
        self.database_loader = database_loader or DatabaseLoader(settings_path=settings_path)

        if self.distance_metric != self.embedding_generator.config.distance_metric:
            raise ConfigurationError(
                f"Distance metric mismatch: retrieval.yaml={self.distance_metric!r}, "
                f"settings.yaml={self.embedding_generator.config.distance_metric!r}"
            )

    def retrieve(
        self,
        query_id: QueryId,
        semantic_query: str,
        top_k: int | None = None,
    ) -> list[RetrievalResult]:
        """Embed semantic_query, query pgvector, and return RetrievalResult records."""
        if not self.enabled:
            logger.info("Semantic retriever is disabled in retrieval.yaml.")
            return []

        if not isinstance(semantic_query, str) or not semantic_query.strip():
            raise RetrievalError("Invalid semantic query: query must be a non-empty string.")

        k = top_k if top_k is not None else self.top_k
        if k <= 0:
            raise RetrievalError(f"top_k must be positive, got {k}")

        try:
            query_vector = self.embedding_generator.generate_embedding(semantic_query.strip())
            rows = self.database_loader.similarity_search(
                query_embedding=query_vector,
                top_k=k,
                min_similarity=self.min_similarity,
                ef_search=self.ef_search,
            )
        except (DatabaseConnectionError, ConfigurationError, StorageAlignmentError, ValueError) as exc:
            raise RetrievalError(f"Semantic retrieval failed for query {query_id}: {exc}") from exc

        if not rows:
            logger.info("Semantic retrieval returned 0 matching chunks for query %s.", query_id)
            return []

        results: list[RetrievalResult] = []
        try:
            for rank, row in enumerate(rows, start=1):
                chunk_id = str(row["chunk_id"])
                doc_id = str(row.get("document_id") or extract_document_id_from_chunk_id(chunk_id))
                raw_sim = row.get("similarity")
                score = round(min(1.0, max(0.0, float(raw_sim))), 6) if raw_sim is not None else None
                results.append(
                    RetrievalResult(
                        query_id=query_id,
                        chunk_id=chunk_id,
                        document_id=doc_id,
                        retrieval_method=RetrievalMethod.SEMANTIC,
                        retrieval_score=score,
                        retrieval_rank=rank,
                    )
                )
        except (CuraMindError, KeyError, TypeError, ValueError) as exc:
            raise RetrievalError(f"Invalid semantic search row for query {query_id}: {exc}") from exc
        return results
