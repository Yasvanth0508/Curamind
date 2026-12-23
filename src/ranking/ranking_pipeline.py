"""End-to-end evidence deduplication and patient-aware ranking pipeline (Part 2, Step 6).

Combines Step 5 hybrid retrieval results with EvidenceDeduplicator and
RelevanceScorer to produce descending-ranked EvidenceRanking records while
preserving all source metadata and duplicate provenance.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from src.contracts import (
    ConsolidatedCandidate,
    EvidenceRanking,
    GeneratedQueryPayload,
    HybridRetrievalOutput,
    QueryId,
    QueryProcessingResult,
    RetrievalResult,
    StructuredPatientContext,
)
from src.logging_config import get_logger
from src.ranking.evidence_deduplicator import (
    DeduplicationResult,
    EvidenceDeduplicator,
    NearDuplicateGroup,
)
from src.ranking.relevance_scorer import CriterionScores, QualityAssessment, RelevanceScorer

logger = get_logger("ranking.pipeline")


@dataclass(frozen=True)
class RankedEvidenceDetail:
    """Full ranked evidence record retaining source references for downstream export."""

    ranking: EvidenceRanking
    candidate: ConsolidatedCandidate
    title: str | None = None
    document_type: str | None = None
    source: str | None = None
    publication_year: int | None = None
    doi: str | None = None
    source_url: str | None = None
    section: str | None = None
    content: str | None = None
    quality_assessment: QualityAssessment | None = None
    effective_weights: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class RankingPipelineOutput:
    """Structured output of Step 6 deduplication and patient-aware ranking."""

    query_id: QueryId
    rankings: list[EvidenceRanking]
    ranked_details: list[RankedEvidenceDetail]
    exact_duplicates_merged: int
    near_duplicates_suppressed: int
    duplicate_groups: list[NearDuplicateGroup] = field(default_factory=list)
    original_query: str | None = None
    patient_aware_query: str | None = None
    db_query_id: int | None = None


class RankingPipeline:
    """Coordinates deduplication, 5-criteria scoring, sorting, and rank assignment."""

    def __init__(
        self,
        ranking_config_path: Path | str | None = None,
        deduplicator: EvidenceDeduplicator | None = None,
        scorer: RelevanceScorer | None = None,
    ) -> None:
        self.deduplicator = deduplicator or EvidenceDeduplicator(
            ranking_config_path=ranking_config_path
        )
        self.scorer = scorer or RelevanceScorer(
            ranking_config_path=ranking_config_path
        )

    def rank(
        self,
        retrieval_input: HybridRetrievalOutput | Sequence[RetrievalResult],
        query_id: QueryId | None = None,
        evidence_metadata: dict[str, dict[str, Any]] | None = None,
        embeddings_by_chunk_id: dict[str, Sequence[float]] | None = None,
        query_context: QueryProcessingResult | GeneratedQueryPayload | str | None = None,
        patient_context: StructuredPatientContext | dict[str, Any] | None = None,
        patient_embedding: Sequence[float] | None = None,
    ) -> RankingPipelineOutput:
        """Deduplicate Step 5 retrieval hits, score all criteria, and assign final ranks."""
        if evidence_metadata is not None and (
            not isinstance(evidence_metadata, dict)
            or any(not isinstance(meta, dict) for meta in evidence_metadata.values())
        ):
            raise TypeError('Expected evidence metadata dictionaries keyed by chunk ID.')
        dedup_result: DeduplicationResult = self.deduplicator.deduplicate(
            retrieval_input=retrieval_input,
            query_id=query_id,
            embeddings_by_chunk_id=embeddings_by_chunk_id,
            evidence_metadata=evidence_metadata,
        )

        orig_query: str | None = None
        aware_query: str | None = None
        resolved_db_query_id: int | None = (
            retrieval_input.db_query_id
            if isinstance(retrieval_input, HybridRetrievalOutput)
            else None
        )
        if resolved_db_query_id is None and isinstance(dedup_result.query_id, int) and not isinstance(dedup_result.query_id, bool):
            resolved_db_query_id = dedup_result.query_id
        if isinstance(query_context, QueryProcessingResult):
            orig_query = query_context.original_query
            aware_query = query_context.semantic_query
            if resolved_db_query_id is None:
                resolved_db_query_id = query_context.db_query_id
        elif isinstance(query_context, GeneratedQueryPayload):
            aware_query = query_context.semantic_query
            if resolved_db_query_id is None:
                resolved_db_query_id = query_context.db_query_id
        elif isinstance(query_context, str):
            orig_query = query_context

        if not dedup_result.candidates:
            logger.info("No candidates to rank for query %s.", dedup_result.query_id)
            return RankingPipelineOutput(
                query_id=dedup_result.query_id,
                rankings=[],
                ranked_details=[],
                exact_duplicates_merged=dedup_result.exact_duplicates_merged,
                near_duplicates_suppressed=dedup_result.near_duplicates_suppressed,
                duplicate_groups=dedup_result.duplicate_groups,
                original_query=orig_query,
                patient_aware_query=aware_query,
                db_query_id=resolved_db_query_id,
            )

        scored: list[CriterionScores] = self.scorer.score_candidates(
            candidates=dedup_result.candidates,
            evidence_metadata=evidence_metadata,
            query_context=query_context,
            patient_context=patient_context,
            patient_embedding=patient_embedding,
        )

        paired = list(zip(dedup_result.candidates, scored, strict=True))
        paired.sort(
            key=lambda item: (
                -item[1].final_score,
                -item[1].query_relevance,
                -item[1].patient_relevance,
                item[0].chunk_id,
            )
        )

        rankings: list[EvidenceRanking] = []
        ranked_details: list[RankedEvidenceDetail] = []
        meta_map = evidence_metadata or {}

        for rank_idx, (candidate, scores) in enumerate(paired, start=1):
            ranking = EvidenceRanking(
                query_id=dedup_result.query_id,
                db_query_id=resolved_db_query_id,
                chunk_id=candidate.chunk_id,
                query_relevance=scores.query_relevance,
                patient_relevance=scores.patient_relevance,
                graph_relevance=scores.graph_relevance,
                evidence_quality=scores.evidence_quality,
                evidence_quality_available=scores.evidence_quality_available,
                evidence_recency=scores.evidence_recency,
                final_score=scores.final_score,
                final_rank=rank_idx,
                missing_criteria=scores.missing_criteria,
            )
            rankings.append(ranking)

            meta = meta_map.get(candidate.chunk_id, {})
            ranked_details.append(
                RankedEvidenceDetail(
                    ranking=ranking,
                    candidate=candidate,
                    title=meta.get("title"),
                    document_type=meta.get("document_type"),
                    source=meta.get("source"),
                    publication_year=meta.get("publication_year"),
                    doi=meta.get("doi"),
                    source_url=meta.get("source_url"),
                    section=meta.get("section"),
                    content=meta.get("content") or meta.get("text"),
                    quality_assessment=scores.quality_assessment,
                    effective_weights=dict(scores.effective_weights),
                )
            )

        logger.info(
            "Ranked %d deduplicated evidence chunks for %s (top chunk=%s, top score=%.5f)",
            len(rankings),
            dedup_result.query_id,
            rankings[0].chunk_id,
            rankings[0].final_score,
        )
        return RankingPipelineOutput(
            query_id=dedup_result.query_id,
            rankings=rankings,
            ranked_details=ranked_details,
            exact_duplicates_merged=dedup_result.exact_duplicates_merged,
            near_duplicates_suppressed=dedup_result.near_duplicates_suppressed,
            duplicate_groups=dedup_result.duplicate_groups,
            original_query=orig_query,
            patient_aware_query=aware_query,
            db_query_id=resolved_db_query_id,
        )
