"""Unit tests for CuraMind Part 2, Step 6 (Patient-Aware Evidence Ranking)."""

from __future__ import annotations

import unittest

from src.contracts import (
    EvidenceRanking,
    HybridRetrievalOutput,
    MissingValuesConfig,
    RankingSettingsConfig,
    RankingWeightsConfig,
    RetrievalMethod,
    RetrievalResult,
    StructuredPatientContext,
)
from src.ranking.ranking_pipeline import RankingPipeline
from src.ranking.relevance_scorer import RelevanceScorer


class TestRelevanceScorerAndRankingPipeline(unittest.TestCase):
    def test_five_criteria_and_weighted_formula(self) -> None:
        scorer = RelevanceScorer()
        final = scorer.compute_final_score(
            query_relevance=0.90,
            patient_relevance=0.85,
            graph_relevance=0.80,
            evidence_quality=0.90,
            evidence_recency=0.75,
        )
        expected = round(0.30 * 0.90 + 0.30 * 0.85 + 0.15 * 0.80 + 0.15 * 0.90 + 0.10 * 0.75, 5)
        self.assertAlmostEqual(final, expected, places=5)
        self.assertAlmostEqual(final, 0.855, places=5)

    def test_missing_quality_and_recency_are_not_invented(self) -> None:
        scorer = RelevanceScorer()
        self.assertIsNone(scorer.score_evidence_quality(document_type=None))
        self.assertIsNone(scorer.score_evidence_quality(document_type="Unknown Category"))
        # Category alone must never fabricate a quality score
        self.assertIsNone(scorer.score_evidence_quality(document_type="Clinical Guideline"))
        self.assertIsNone(scorer.score_evidence_quality(document_type="Systematic Review"))
        # Trial phase / status / registration alone do not establish quality
        trial_assessment = scorer.assess_evidence_quality(
            evidence_meta={
                "document_type": "Clinical Trial",
                "trial_phase": "Phase 3",
                "trial_status": "Completed",
                "nct_id": "NCT01234567",
            }
        )
        self.assertFalse(trial_assessment.available)
        self.assertIsNone(trial_assessment.score)
        self.assertEqual(trial_assessment.descriptive_metadata["trial_phase"], "Phase 3")

        # Explicit rubric indicators DO produce explainable quality scores with provenance
        guideline_assessment = scorer.assess_evidence_quality(
            evidence_meta={
                "document_type": "Clinical Guideline",
                "evidence_level": "Level A",
                "recommendation_class": "Class I",
                "source": "ESC",
            }
        )
        self.assertTrue(guideline_assessment.available)
        self.assertEqual(guideline_assessment.score, 1.0)
        self.assertEqual(len(guideline_assessment.indicators_used), 2)

        rct_assessment = scorer.assess_evidence_quality(
            evidence_meta={
                "document_type": "RCT",
                "randomization": "adequate",
                "risk_of_bias": "some concerns",
            }
        )
        self.assertTrue(rct_assessment.available)
        self.assertAlmostEqual(rct_assessment.score, 0.825, places=4)

        self.assertEqual(scorer.score_evidence_recency(publication_year=None), 0.0)
        self.assertEqual(scorer.score_evidence_recency(publication_year=2026), 1.0)
        self.assertEqual(scorer.score_evidence_recency(publication_year=2000), 0.10)

    def test_unavailable_quality_renormalizes_available_weights(self) -> None:
        scorer = RelevanceScorer()
        renorm_score = scorer.compute_final_score(
            query_relevance=0.90,
            patient_relevance=0.80,
            graph_relevance=0.60,
            evidence_quality=None,
            evidence_recency=0.70,
        )
        expected = round((0.30 * 0.90 + 0.30 * 0.80 + 0.15 * 0.60 + 0.10 * 0.70) / 0.85, 5)
        self.assertAlmostEqual(renorm_score, expected, places=5)
        eff = scorer.get_effective_weights(evidence_quality_available=False)
        self.assertEqual(eff["evidence_quality"], 0.0)
        self.assertAlmostEqual(sum(eff.values()), 1.0, places=6)

    def test_normalize_scores_with_sklearn_and_uniform_guard(self) -> None:
        scorer = RelevanceScorer()
        self.assertEqual(scorer.normalize_scores([0.85, 0.85]), [0.85, 0.85])
        scaled = scorer.normalize_scores([2.0, 6.0, 10.0])
        self.assertEqual(scaled, [0.0, 0.5, 1.0])

    def test_custom_configurable_weights_respected(self) -> None:
        custom_cfg = RankingSettingsConfig(
            score_range={"min": 0.0, "max": 1.0},
            normalization_method="min_max",
            weights=RankingWeightsConfig(
                query_relevance=0.50,
                patient_relevance=0.20,
                graph_relevance=0.10,
                evidence_quality=0.10,
                evidence_recency=0.10,
            ),
            evidence_quality_rubric={"RCT": {"risk_of_bias": {"low": 1.0}}},
            recency={"reference_year": 2026, "max_age_years": 15, "min_score": 0.10},
            missing_values=MissingValuesConfig(),
        )
        scorer = RelevanceScorer(config=custom_cfg)
        score = scorer.compute_final_score(1.0, 0.0, 0.0, 0.0, 0.0)
        self.assertEqual(score, 0.5)

    def test_end_to_end_ranking_pipeline_output_and_ordering(self) -> None:
        hybrid_output = HybridRetrievalOutput(
            query_id="QUERY_001",
            results=[
                RetrievalResult(
                    query_id="QUERY_001",
                    chunk_id="CAD_DOC_001_CHUNK_001",
                    retrieval_method=RetrievalMethod.BM25,
                    retrieval_score=0.90,
                    retrieval_rank=1,
                ),
                RetrievalResult(
                    query_id="QUERY_001",
                    chunk_id="CAD_DOC_001_CHUNK_001",
                    retrieval_method=RetrievalMethod.SEMANTIC,
                    retrieval_score=0.95,
                    retrieval_rank=1,
                ),
                RetrievalResult(
                    query_id="QUERY_001",
                    chunk_id="CAD_DOC_001_CHUNK_001",
                    retrieval_method=RetrievalMethod.GRAPH,
                    retrieval_score=0.85,
                    retrieval_rank=1,
                ),
                RetrievalResult(
                    query_id="QUERY_001",
                    chunk_id="CAD_DOC_002_CHUNK_001",
                    retrieval_method=RetrievalMethod.BM25,
                    retrieval_score=0.65,
                    retrieval_rank=2,
                ),
            ],
            succeeded_methods=[
                RetrievalMethod.BM25,
                RetrievalMethod.SEMANTIC,
                RetrievalMethod.GRAPH,
            ],
        )

        patient = StructuredPatientContext.model_validate(
            {
                "patient_id": "550e8400-e29b-41d4-a716-446655440000",
                "demographics": {"age": 62, "gender": "Male"},
                "symptoms": {"attributes": {"chest_pain": True}, "text": "chest pain"},
                "medical_history": {"attributes": {"hypertension": True, "diabetes": True}},
                "medication_history": {"attributes": {"current_medications": ["aspirin"]}},
            }
        )

        evidence_metadata = {
            "CAD_DOC_001_CHUNK_001": {
                "title": "2024 ESC Guidelines for chronic coronary syndromes",
                "document_type": "Clinical Guideline",
                "source": "ESC",
                "publication_year": 2024,
                "evidence_level": "Level A",
                "recommendation_class": "Class I",
                "source_url": "https://example.org/esc2024",
                "section": "Antithrombotic Therapy",
                "content": (
                    "Low-dose aspirin is recommended in male patients with coronary artery disease, "
                    "chest pain, hypertension, and diabetes."
                ),
            },
            "CAD_DOC_002_CHUNK_001": {
                "title": "Observational CAD cohort study",
                "document_type": "Original Research",
                "source": "PubMed Central",
                "publication_year": 2015,
                "source_url": "https://example.org/obs2015",
                "section": "Methods",
                "content": "Baseline echocardiography measurements were collected in clinic.",
            },
        }

        pipeline = RankingPipeline()
        output = pipeline.rank(
            retrieval_input=hybrid_output,
            evidence_metadata=evidence_metadata,
            query_context="What treatment options for coronary artery disease with chest pain?",
            patient_context=patient,
        )

        self.assertEqual(output.exact_duplicates_merged, 2)
        self.assertEqual(len(output.rankings), 2)
        self.assertEqual(output.rankings[0].chunk_id, "CAD_DOC_001_CHUNK_001")
        self.assertEqual(output.rankings[0].final_rank, 1)
        self.assertEqual(output.rankings[1].final_rank, 2)
        self.assertGreater(output.rankings[0].final_score, output.rankings[1].final_score)

        # Verify exact Section 6 output keys, quality availability, and formula consistency
        r0 = output.rankings[0]
        r1 = output.rankings[1]
        self.assertTrue(r0.evidence_quality_available)
        self.assertEqual(r0.evidence_quality, 1.0)
        self.assertFalse(r1.evidence_quality_available)
        self.assertIsNone(r1.evidence_quality)
        self.assertAlmostEqual(r1.final_score, r1.compute_weighted_score(), places=5)
        self.assertIsInstance(r0, EvidenceRanking)
        self.assertAlmostEqual(r0.final_score, r0.compute_weighted_score(), places=5)
        dumped = r0.model_dump(mode="json", exclude={"ranking_id"})
        self.assertEqual(
            set(dumped.keys()),
            {
                "query_id",
                "chunk_id",
                "query_relevance",
                "patient_relevance",
                "graph_relevance",
                "evidence_quality",
                "evidence_recency",
                "final_score",
                "final_rank",
            },
        )

        # Verify source references preserved in ranked_details
        self.assertEqual(output.ranked_details[0].source_url, "https://example.org/esc2024")
        self.assertEqual(set(output.ranked_details[0].candidate.retrieval_methods), {"BM25", "SEMANTIC", "GRAPH"})


if __name__ == "__main__":
    unittest.main()
