"""BM25 keyword evidence retriever for CuraMind (Part 2, Step 5).

Loads serialized rank_bm25 index artifacts prepared by Step 4 infrastructure,
scores keyword queries from Step 3, and returns normalized RetrievalResult records.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence

from src.contracts import (
    BM25Query,
    ConfigurationError,
    DataExchangeError,
    QueryId,
    RetrievalError,
    RetrievalMethod,
    RetrievalResult,
    RetrievalSettingsConfig,
    StorageAlignmentError,
    extract_document_id_from_chunk_id,
    load_yaml_config,
)
from src.knowledge_base.bm25_builder import BM25ArtifactBundle, BM25Config, BM25IndexBuilder
from src.logging_config import get_logger

DEFAULT_RETRIEVAL_CONFIG_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "retrieval.yaml"
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

logger = get_logger("retrieval.bm25")


class BM25Retriever:
    """Retrieves top-K clinical evidence chunks using serialized rank_bm25 indexes."""

    def __init__(
        self,
        retrieval_config_path: Path | str | None = None,
        settings_path: Path | str | None = None,
        index_builder: BM25IndexBuilder | None = None,
        bundle: BM25ArtifactBundle | None = None,
    ) -> None:
        cfg_path = Path(retrieval_config_path) if retrieval_config_path else DEFAULT_RETRIEVAL_CONFIG_PATH
        raw_cfg = load_yaml_config(cfg_path)
        ret_section = raw_cfg.get("retrieval")
        if not isinstance(ret_section, dict):
            raise ConfigurationError("Missing 'retrieval' section in retrieval.yaml.")

        self.retrieval_settings = RetrievalSettingsConfig.model_validate(ret_section)
        bm25_section = self.retrieval_settings.bm25
        self.enabled: bool = bool(bm25_section.get("enabled", True))
        self.top_k: int = int(bm25_section.get("top_k", self.retrieval_settings.default_top_k))

        index_rel = bm25_section.get("index_path", "storage/bm25/bm25_index.pkl")
        mapping_rel = bm25_section.get("mapping_path", "storage/bm25/chunk_mapping.json")
        self.index_path = self._resolve_path(index_rel)
        self.mapping_path = self._resolve_path(mapping_rel)

        self.index_builder = index_builder or BM25IndexBuilder(settings_path=settings_path)
        self._bundle: BM25ArtifactBundle | None = bundle

    @staticmethod
    def _resolve_path(path_value: str) -> Path:
        p = Path(path_value)
        return p if p.is_absolute() else PROJECT_ROOT / p

    def _load_bundle(self) -> BM25ArtifactBundle:
        if self._bundle is not None:
            return self._bundle
        try:
            self._bundle = self.index_builder.load_index(
                index_path=self.index_path,
                mapping_path=self.mapping_path,
            )
            return self._bundle
        except (DataExchangeError, StorageAlignmentError, ConfigurationError) as exc:
            raise RetrievalError(f"BM25 index unavailable: {exc}") from exc

    def _prepare_tokens(self, bm25_query: BM25Query | Sequence[str] | dict[str, Any]) -> list[str]:
        if isinstance(bm25_query, BM25Query):
            keywords = bm25_query.keywords
        elif isinstance(bm25_query, dict):
            try:
                keywords = BM25Query.model_validate(bm25_query).keywords
            except Exception as exc:
                raise RetrievalError(f"Invalid BM25 query payload: {exc}") from exc
        elif isinstance(bm25_query, Sequence) and not isinstance(bm25_query, (str, bytes)):
            keywords = [str(k).strip() for k in bm25_query if str(k).strip()]
        else:
            raise RetrievalError("BM25 query must be a BM25Query, dict, or sequence of keywords.")

        if not keywords:
            raise RetrievalError("Invalid BM25 query: keywords list is empty.")

        tokens: list[str] = []
        for phrase in keywords:
            # Ignore tokens with no letters or digits (e.g. "--"); hyphenated terms such as
            # "beta-blocker" are kept. Query-side only, so the index needs no rebuild.
            tokens.extend(
                tok
                for tok in self.index_builder.tokenizer.tokenize(phrase)
                if any(ch.isalnum() for ch in tok)
            )
        if not tokens:
            raise RetrievalError("Invalid BM25 query: no searchable tokens after tokenization.")
        return tokens

    def retrieve(
        self,
        query_id: QueryId,
        bm25_query: BM25Query | Sequence[str] | dict[str, Any],
        top_k: int | None = None,
    ) -> list[RetrievalResult]:
        """Execute BM25 keyword retrieval and return normalized RetrievalResult records."""
        if not self.enabled:
            logger.info("BM25 retriever is disabled in retrieval.yaml.")
            return []

        k = top_k if top_k is not None else self.top_k
        if k <= 0:
            raise RetrievalError(f"top_k must be positive, got {k}")

        query_tokens = self._prepare_tokens(bm25_query)
        bundle = self._load_bundle()

        try:
            raw_scores = bundle.index.get_scores(query_tokens)
        except Exception as exc:
            raise RetrievalError(f"BM25 scoring failed for query {query_id}: {exc}") from exc

        chunk_ids = bundle.mapping.index_to_chunk_id
        if not (len(raw_scores) == len(chunk_ids) == len(bundle.tokenized_corpus)):
            raise RetrievalError(
                f"BM25 index/mapping misalignment for query {query_id}: "
                f"{len(raw_scores)} scored positions, {len(chunk_ids)} mapped chunk IDs, "
                f"{len(bundle.tokenized_corpus)} tokenized documents."
            )
        scored_pairs = [
            (chunk_ids[idx], float(score))
            for idx, score in enumerate(raw_scores)
            if float(score) > 0.0
        ]
        if not scored_pairs:
            logger.info("BM25 returned 0 matching chunks for query %s.", query_id)
            return []

        scored_pairs.sort(key=lambda item: (-item[1], item[0]))
        top_pairs = scored_pairs[:k]
        max_score = top_pairs[0][1]

        results: list[RetrievalResult] = []
        for rank, (chunk_id, score) in enumerate(top_pairs, start=1):
            normalized = round(min(1.0, max(0.0, score / max_score)), 6) if max_score > 0 else 0.0
            results.append(
                RetrievalResult(
                    query_id=query_id,
                    chunk_id=chunk_id,
                    document_id=extract_document_id_from_chunk_id(chunk_id),
                    retrieval_method=RetrievalMethod.BM25,
                    retrieval_score=normalized,
                    retrieval_rank=rank,
                )
            )
        return results
