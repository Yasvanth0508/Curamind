"""Unit tests for CuraMind Part 2, Step 6 (Evidence Deduplication and Fusion)."""

from __future__ import annotations

import unittest

from src.contracts import (
    DeduplicationSettingsConfig,
    HybridRetrievalOutput,
    NearDuplicateConfig,
    RankingError,
    RetrievalMethod,
    RetrievalResult,
)
from src.ranking.evidence_deduplicator import EvidenceDeduplicator


def _hit(chunk_id: str, method: RetrievalMethod, score: float, rank: int = 1) -> RetrievalResult:
    return RetrievalResult(
        query_id="QUERY_001",
        chunk_id=chunk_id,
        retrieval_method=method,
        retrieval_score=score,
        retrieval_rank=rank,
    )


class TestEvidenceDeduplicator(unittest.TestCase):
    def test_exact_duplicate_fusion_preserves_methods_and_scores(self) -> None:
        hybrid_output = HybridRetrievalOutput(
            query_id="QUERY_001",
            results=[
                _hit("CAD_DOC_001_CHUNK_001", RetrievalMethod.BM25, 0.85, 1),
                _hit("CAD_DOC_001_CHUNK_001", RetrievalMethod.SEMANTIC, 0.92, 1),
                _hit("CAD_DOC_001_CHUNK_001", RetrievalMethod.GRAPH, 0.80, 1),
                _hit("CAD_DOC_002_CHUNK_001", RetrievalMethod.BM25, 0.70, 2),
            ],
            succeeded_methods=[
                RetrievalMethod.BM25,
                RetrievalMethod.SEMANTIC,
                RetrievalMethod.GRAPH,
            ],
        )

        dedup = EvidenceDeduplicator()
        result = dedup.deduplicate(hybrid_output)

        self.assertEqual(result.exact_duplicates_merged, 2)
        self.assertEqual(result.near_duplicates_suppressed, 0)
        self.assertEqual(len(result.candidates), 2)

        first = next(c for c in result.candidates if c.chunk_id == "CAD_DOC_001_CHUNK_001")
        self.assertEqual(set(first.retrieval_methods), {"BM25", "SEMANTIC", "GRAPH"})
        self.assertEqual(first.method_scores[RetrievalMethod.BM25], 0.85)
        self.assertEqual(first.method_scores[RetrievalMethod.SEMANTIC], 0.92)
        self.assertEqual(first.method_scores[RetrievalMethod.GRAPH], 0.80)

    def test_distinct_chunks_from_same_document_are_not_merged(self) -> None:
        results = [
            _hit("CAD_DOC_001_CHUNK_001", RetrievalMethod.SEMANTIC, 0.90, 1),
            _hit("CAD_DOC_001_CHUNK_002", RetrievalMethod.BM25, 0.82, 1),
        ]
        embeddings = {
            "CAD_DOC_001_CHUNK_001": [1.0, 0.0, 0.0],
            "CAD_DOC_001_CHUNK_002": [0.0, 1.0, 0.0],  # orthogonal: distinct section content
        }
        dedup = EvidenceDeduplicator()
        res = dedup.deduplicate(results, embeddings_by_chunk_id=embeddings)

        self.assertEqual(len(res.candidates), 2)
        self.assertEqual(res.near_duplicates_suppressed, 0)

    def test_near_duplicate_suppression_preserves_provenance_and_respects_threshold(self) -> None:
        results = [
            _hit("CAD_DOC_001_CHUNK_001", RetrievalMethod.SEMANTIC, 0.94, 1),
            _hit("CAD_DOC_002_CHUNK_001", RetrievalMethod.BM25, 0.78, 1),
            _hit("CAD_DOC_003_CHUNK_001", RetrievalMethod.GRAPH, 0.75, 1),
        ]
        embeddings = {
            "CAD_DOC_001_CHUNK_001": [1.0, 0.0, 0.0],
            "CAD_DOC_002_CHUNK_001": [0.98, 0.198, 0.0],  # cosine just above 0.98
            "CAD_DOC_003_CHUNK_001": [0.0, 0.0, 1.0],
        }
        metadata = {
            "CAD_DOC_001_CHUNK_001": {"content": "Mock diary entry.", "source_url": "https://example.org/1", "title": "ESC Guideline"},
            "CAD_DOC_002_CHUNK_001": {"content": "Mock  diary\nentry.", "source_url": "https://example.org/2", "title": "Duplicate Review"},
            "CAD_DOC_003_CHUNK_001": {"content": "Other entry.", "source_url": "https://example.org/3", "title": "RCT Study"},
        }

        dedup = EvidenceDeduplicator()
        self.assertEqual(dedup.config.near_duplicate.similarity_threshold, 0.98)
        self.assertEqual(NearDuplicateConfig().similarity_threshold, 0.98)
        res = dedup.deduplicate(results, embeddings_by_chunk_id=embeddings, evidence_metadata=metadata)

        self.assertEqual(res.near_duplicates_suppressed, 1)
        self.assertEqual(len(res.candidates), 2)
        rep = next(c for c in res.candidates if c.chunk_id == "CAD_DOC_001_CHUNK_001")
        self.assertEqual(rep.near_duplicate_group_ids, ["CAD_DOC_002_CHUNK_001"])
        self.assertEqual(len(res.duplicate_groups), 1)
        self.assertEqual(res.duplicate_groups[0].suppressed[0].source_url, "https://example.org/2")

        # Strict threshold (0.99) keeps both chunks
        strict_dedup = EvidenceDeduplicator(
            config=DeduplicationSettingsConfig(
                near_duplicate=NearDuplicateConfig(similarity_threshold=0.99)
            )
        )
        strict_res = strict_dedup.deduplicate(results, embeddings_by_chunk_id=embeddings, evidence_metadata=metadata)
        self.assertEqual(len(strict_res.candidates), 3)
        self.assertEqual(strict_res.near_duplicates_suppressed, 0)

    def test_identical_vectors_cannot_override_text_differences_or_missing_text(self) -> None:
        a, b = "CAD_DOC_001_CHUNK_001", "CAD_DOC_002_CHUNK_001"
        hits = [_hit(a, RetrievalMethod.BM25, 0.8), _hit(b, RetrievalMethod.GRAPH, 0.7)]
        vectors = {a: [1.0, 0.0], b: [1.0, 0.0]}
        dedup = EvidenceDeduplicator()
        for left, right in [
            ("Fewer events", "No fewer events"), ("5 mg", "0.5 mg"), ("5 mg", "5 mcg"),
            ("Age < 65", "Age > 65"), ("Adults", "Children"), ("Aspirin", "Clopidogrel"),
            ("Lower risk", "Higher risk"), ("Stroke", "Mortality"),
            ("Mock case. Pain in the upper limb.", "Mock case. Pain in the limb."),
            ("Mock case. Pause at the upper landing.", "Mock case. Pause at the lower landing."),
            ("Recorded", "  "), (None, None),
        ]:
            with self.subTest(left=left, right=right):
                meta = {a: {"content": left}, b: {"content": right}}
                result = dedup.deduplicate(hits, embeddings_by_chunk_id=vectors, evidence_metadata=meta)
                self.assertEqual(len(result.candidates), 2)
                self.assertFalse(result.duplicate_groups)
        self.assertEqual(len(dedup.deduplicate(hits, embeddings_by_chunk_id=vectors).candidates), 2)

    def test_malformed_inputs_raise_ranking_error(self):
        dedup = EvidenceDeduplicator()
        for invalid in (None, [{}], 'bad'):
            with self.subTest(value=invalid), self.assertRaises(RankingError):
                dedup.deduplicate(invalid, query_id='QUERY_001')

    def test_empty_retrieval_output(self) -> None:
        dedup = EvidenceDeduplicator()
        res = dedup.deduplicate(HybridRetrievalOutput(query_id="QUERY_001", results=[]))
        self.assertEqual(res.candidates, [])
        self.assertEqual(res.exact_duplicates_merged, 0)
        self.assertEqual(res.near_duplicates_suppressed, 0)


if __name__ == "__main__":
    unittest.main()
