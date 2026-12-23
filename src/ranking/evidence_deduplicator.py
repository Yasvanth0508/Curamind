"""Evidence deduplication and retrieval result fusion for CuraMind (Part 2, Step 6).

Performs exact chunk_id deduplication, retrieval method/score fusion, and
configurable embedding-based near-duplicate suppression while preserving
document_id, chunk_id, and source references.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

import numpy as np
from sklearn.metrics.pairwise import cosine_similarity

from src.contracts import (
    ConfigurationError,
    ConsolidatedCandidate,
    DeduplicationSettingsConfig,
    HybridRetrievalOutput,
    QueryId,
    RankingError,
    RetrievalMethod,
    RetrievalResult,
    extract_document_id_from_chunk_id,
    load_yaml_config,
)
from src.knowledge_base.embedding_generator import EmbeddingGenerator
from src.logging_config import get_logger

DEFAULT_RANKING_CONFIG_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "ranking.yaml"

logger = get_logger("ranking.deduplicator")


@dataclass(frozen=True)
class SuppressedDuplicateRef:
    """Preserved source metadata for a suppressed near-duplicate chunk."""

    chunk_id: str
    document_id: str
    similarity_score: float
    retrieval_methods: list[RetrievalMethod]
    method_scores: dict[RetrievalMethod, float]
    source_url: str | None = None
    title: str | None = None


@dataclass(frozen=True)
class NearDuplicateGroup:
    """Tracks one retained representative chunk and any suppressed near-duplicates."""

    representative_chunk_id: str
    representative_document_id: str
    suppressed: list[SuppressedDuplicateRef] = field(default_factory=list)


@dataclass(frozen=True)
class DeduplicationResult:
    """Output of retrieval result fusion and two-stage deduplication."""

    query_id: QueryId
    candidates: list[ConsolidatedCandidate]
    exact_duplicates_merged: int
    near_duplicates_suppressed: int
    duplicate_groups: list[NearDuplicateGroup] = field(default_factory=list)


class EvidenceDeduplicator:
    """Consolidates multi-method retrieval hits and removes exact/near duplicates."""

    def __init__(
        self,
        ranking_config_path: Path | str | None = None,
        config: DeduplicationSettingsConfig | None = None,
        embedding_generator: EmbeddingGenerator | None = None,
    ) -> None:
        if config is not None:
            self.config = config
        else:
            cfg_path = Path(ranking_config_path) if ranking_config_path else DEFAULT_RANKING_CONFIG_PATH
            raw_cfg = load_yaml_config(cfg_path)
            dedup_section = raw_cfg.get("deduplication")
            if not isinstance(dedup_section, dict):
                raise ConfigurationError("Missing 'deduplication' section in ranking.yaml.")
            self.config = DeduplicationSettingsConfig.model_validate(dedup_section)

        self.embedding_generator = embedding_generator

    @staticmethod
    def _coerce_results(
        retrieval_input: HybridRetrievalOutput | Sequence[RetrievalResult],
        query_id: QueryId | None = None,
    ) -> tuple[QueryId, list[RetrievalResult]]:
        if isinstance(retrieval_input, HybridRetrievalOutput):
            return retrieval_input.query_id, list(retrieval_input.results)
        if not isinstance(retrieval_input, Sequence) or isinstance(retrieval_input, (str, bytes)):
            raise RankingError('Expected a hybrid output or a sequence of retrieval results.')
        results = list(retrieval_input)
        if not all(isinstance(item, RetrievalResult) for item in results):
            raise RankingError('Each retrieval hit must be a validated RetrievalResult.')
        if not results:
            if query_id is None:
                raise RankingError("query_id is required when deduplicating an empty result list.")
            return query_id, []
        resolved_qid = query_id if query_id is not None else results[0].query_id
        for item in results:
            if item.query_id != resolved_qid:
                raise RankingError(
                    f"Inconsistent query_id in retrieval results: expected {resolved_qid!r}, got {item.query_id!r}."
                )
        return resolved_qid, results

    def fuse_exact_duplicates(
        self,
        query_id: QueryId,
        results: Sequence[RetrievalResult],
    ) -> tuple[list[ConsolidatedCandidate], int]:
        """Merge identical chunk_id records while preserving all retrieval methods and scores."""
        if not results:
            return [], 0

        grouped: dict[str, dict[str, Any]] = {}
        for hit in results:
            entry = grouped.get(hit.chunk_id)
            doc_id = hit.document_id or extract_document_id_from_chunk_id(hit.chunk_id)
            method = RetrievalMethod(hit.retrieval_method)
            score = float(hit.retrieval_score) if hit.retrieval_score is not None else 0.0

            if entry is None:
                grouped[hit.chunk_id] = {
                    "document_id": doc_id,
                    "methods": [method],
                    "method_scores": {method: score} if hit.retrieval_score is not None else {},
                }
            else:
                if method not in entry["methods"]:
                    entry["methods"].append(method)
                if hit.retrieval_score is not None:
                    prev = entry["method_scores"].get(method)
                    if prev is None or score > prev:
                        entry["method_scores"][method] = score

        candidates = [
            ConsolidatedCandidate(
                query_id=query_id,
                chunk_id=chunk_id,
                document_id=data["document_id"],
                retrieval_methods=data["methods"],
                method_scores=data["method_scores"],
            )
            for chunk_id, data in grouped.items()
        ]
        exact_merged = len(results) - len(candidates)
        return candidates, exact_merged

    @staticmethod
    def _candidate_priority(candidate: ConsolidatedCandidate) -> tuple[float, int, str]:
        best_score = max(candidate.method_scores.values()) if candidate.method_scores else 0.0
        return (best_score, len(candidate.retrieval_methods), candidate.chunk_id)

    @staticmethod
    def _comparison_text(content: Any) -> str:
        """Normalize formatting and narrow editorial variants, not clinical terms.

        Use a positive list: unknown changes stay distinct, even with identical
        vectors. Preserve case (units), signs, decimals, negation and word order.
        """
        if not isinstance(content, str):
            return ""
        text = " ".join(content.split())
        # Only normalize wording about uncompleted documentation, not e.g. prescriptions.
        text = re.sub(r"\b(field|entry|form|history|record) unfilled\b", r"\1 blank", text)
        return text

    @staticmethod
    def _texts_agree(left: str, right: str) -> bool:
        """Allow one incidental location detail after an otherwise identical sentence."""
        if left == right:
            return True
        short, long = sorted((left, right), key=len)
        # Keep conflicting qualifiers (upper vs lower) separate. Do not discard
        # adjectives generally: upper limb and upper limit are meaningful.
        prefix, separator, tail = long.rpartition('. ')
        if not separator or not short.startswith(prefix + separator):
            return False
        reduced = re.sub(
            r'\b(at|on|beside) the (?:upper|lower|nearby|adjacent) (landing|bench|gate|platform|doorway)(?=[.!?]?$)',
            r'\1 the \2', tail,
        )
        return short == prefix + separator + reduced

    def _resolve_embeddings(
        self,
        candidates: Sequence[ConsolidatedCandidate],
        embeddings_by_chunk_id: dict[str, Sequence[float]] | None,
        evidence_metadata: dict[str, dict[str, Any]] | None,
    ) -> dict[str, np.ndarray]:
        resolved: dict[str, np.ndarray] = {}
        missing_text_chunks: list[tuple[str, str]] = []

        for cand in candidates:
            cid = cand.chunk_id
            raw_vec = None
            if embeddings_by_chunk_id and cid in embeddings_by_chunk_id:
                raw_vec = embeddings_by_chunk_id[cid]
            elif evidence_metadata and cid in evidence_metadata:
                meta = evidence_metadata[cid]
                if meta.get("embedding") is not None:
                    raw_vec = meta["embedding"]
                elif meta.get("content") and self.embedding_generator is not None:
                    missing_text_chunks.append((cid, str(meta["content"])))

            if raw_vec is not None:
                resolved[cid] = np.asarray(raw_vec, dtype=float)

        if missing_text_chunks and self.embedding_generator is not None:
            texts = [t for _, t in missing_text_chunks]
            vectors = self.embedding_generator.encode_texts(texts)
            for (cid, _), vec in zip(missing_text_chunks, vectors, strict=True):
                resolved[cid] = np.asarray(vec, dtype=float)

        return resolved

    def suppress_near_duplicates(
        self,
        candidates: list[ConsolidatedCandidate],
        embeddings_by_chunk_id: dict[str, Sequence[float]] | None = None,
        evidence_metadata: dict[str, dict[str, Any]] | None = None,
    ) -> tuple[list[ConsolidatedCandidate], list[NearDuplicateGroup], int]:
        """Require both text agreement and sufficient cosine similarity for suppression."""
        near_cfg = self.config.near_duplicate
        if not near_cfg.enabled or len(candidates) <= 1:
            return candidates, [], 0

        metadata = evidence_metadata or {}
        texts = {
            c.chunk_id: self._comparison_text(metadata.get(c.chunk_id, {}).get("content"))
            for c in candidates
        }
        comparable = [c for c in candidates if texts[c.chunk_id]]
        if len(comparable) <= 1:
            return candidates, [], 0
        vectors = self._resolve_embeddings(comparable, embeddings_by_chunk_id, evidence_metadata)
        if len(vectors) <= 1:
            return candidates, [], 0

        ordered = (
            sorted(candidates, key=self._candidate_priority, reverse=True)
            if near_cfg.keep_highest_score
            else list(candidates)
        )

        threshold = float(near_cfg.similarity_threshold)
        retained: list[ConsolidatedCandidate] = []
        groups_by_rep: dict[str, NearDuplicateGroup] = {}
        suppressed_count = 0

        for cand in ordered:
            cand_vec = vectors.get(cand.chunk_id)
            if cand_vec is None:
                retained.append(cand)
                continue

            matched_rep: ConsolidatedCandidate | None = None
            matched_sim = 0.0
            for rep in retained:
                rep_vec = vectors.get(rep.chunk_id)
                if rep_vec is None or rep_vec.shape != cand_vec.shape:
                    continue
                sim = float(cosine_similarity(cand_vec.reshape(1, -1), rep_vec.reshape(1, -1))[0][0])
                if (sim >= threshold and sim > matched_sim
                        and self._texts_agree(texts[cand.chunk_id], texts[rep.chunk_id])):
                    matched_sim = sim
                    matched_rep = rep

            if matched_rep is None:
                retained.append(cand)
                continue

            suppressed_count += 1
            if cand.chunk_id not in matched_rep.near_duplicate_group_ids:
                matched_rep.near_duplicate_group_ids.append(cand.chunk_id)

            meta = (evidence_metadata or {}).get(cand.chunk_id, {})
            sup_ref = SuppressedDuplicateRef(
                chunk_id=cand.chunk_id,
                document_id=cand.document_id,
                similarity_score=round(matched_sim, 6),
                retrieval_methods=list(cand.retrieval_methods),
                method_scores=dict(cand.method_scores),
                source_url=meta.get("source_url"),
                title=meta.get("title"),
            )
            group = groups_by_rep.get(matched_rep.chunk_id)
            if group is None:
                group = NearDuplicateGroup(
                    representative_chunk_id=matched_rep.chunk_id,
                    representative_document_id=matched_rep.document_id,
                    suppressed=[],
                )
                groups_by_rep[matched_rep.chunk_id] = group
            group.suppressed.append(sup_ref)

        return retained, list(groups_by_rep.values()), suppressed_count

    def deduplicate(
        self,
        retrieval_input: HybridRetrievalOutput | Sequence[RetrievalResult],
        query_id: QueryId | None = None,
        embeddings_by_chunk_id: dict[str, Sequence[float]] | None = None,
        evidence_metadata: dict[str, dict[str, Any]] | None = None,
    ) -> DeduplicationResult:
        """Execute retrieval fusion, exact chunk deduplication, and near-duplicate suppression."""
        resolved_qid, raw_results = self._coerce_results(retrieval_input, query_id=query_id)
        fused, exact_merged = self.fuse_exact_duplicates(resolved_qid, raw_results)
        deduped, groups, near_suppressed = self.suppress_near_duplicates(
            fused,
            embeddings_by_chunk_id=embeddings_by_chunk_id,
            evidence_metadata=evidence_metadata,
        )
        logger.info(
            "Deduplication for %s: raw=%d, exact_merged=%d, near_suppressed=%d, remaining=%d",
            resolved_qid,
            len(raw_results),
            exact_merged,
            near_suppressed,
            len(deduped),
        )
        return DeduplicationResult(
            query_id=resolved_qid,
            candidates=deduped,
            exact_duplicates_merged=exact_merged,
            near_duplicates_suppressed=near_suppressed,
            duplicate_groups=groups,
        )
