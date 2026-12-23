"""Unit and contract-validation tests for CuraMind Phase 3 shared data contracts."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from uuid import UUID

import yaml
from pydantic import ValidationError

from src.contracts import (
    BM25ChunkMapping,
    ChunkEmbeddingRecord,
    ClinicalQuery,
    CollectedDocumentRecord,
    ConsolidatedCandidate,
    ContractValidationError,
    DataExchangeError,
    DocumentMetadata,
    DocumentType,
    EvidenceChunk,
    EvidenceRanking,
    ExportedEvidenceRecord,
    GraphEntityNode,
    GraphEvidenceLink,
    IDConsistencyError,
    Neo4jNodeLabel,
    PatientContext,
    PatientContextCategory,
    PatientProfile,
    PreprocessedCorpusBatch,
    RetrievalMethod,
    RetrievalQueryBundle,
    RetrievalResult,
    StructuredPatientBundle,
    extract_document_id_from_chunk_id,
    format_chunk_id,
    format_document_id,
    generate_patient_id,
    read_json_models,
    read_jsonl_models,
    validate_chunk_belongs_to_document,
    write_json_models,
    write_jsonl_models,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_DIR = PROJECT_ROOT / "data" / "sample"


class TestIDConventions(unittest.TestCase):
    def test_id_formatters_and_extractors(self) -> None:
        doc_id = format_document_id(1)
        self.assertEqual(doc_id, "CAD_DOC_001")
        chunk_id = format_chunk_id(doc_id, 12)
        self.assertEqual(chunk_id, "CAD_DOC_001_CHUNK_012")
        self.assertEqual(extract_document_id_from_chunk_id(chunk_id), doc_id)
        validate_chunk_belongs_to_document(chunk_id, doc_id)

        patient_id = generate_patient_id()
        self.assertIsInstance(patient_id, UUID)

    def test_invalid_id_raises_id_consistency_error(self) -> None:
        with self.assertRaises(IDConsistencyError):
            format_document_id(0)
        with self.assertRaises(IDConsistencyError):
            format_chunk_id("BAD_ID", 1)
        with self.assertRaises(IDConsistencyError):
            format_chunk_id("CAD_DOC_001", 0)
        with self.assertRaises(IDConsistencyError):
            validate_chunk_belongs_to_document("CAD_DOC_002_CHUNK_001", "CAD_DOC_001")


class TestCoreDataContracts(unittest.TestCase):
    def test_document_metadata_validation(self) -> None:
        doc = DocumentMetadata(
            document_id="CAD_DOC_001",
            title="ESC CCS Guidelines",
            document_type=DocumentType.CLINICAL_GUIDELINE,
            source="ESC",
            publication_year=2024,
            doi=None,
            source_url="https://example.org/esc-2024",
        )
        self.assertIsNone(doc.doi)

        with self.assertRaises(ValidationError):
            DocumentMetadata(
                document_id="DOC_1",
                title="Invalid ID",
                document_type=DocumentType.RCT,
                source="PubMed",
                publication_year=2024,
                source_url="https://example.org",
            )

        with self.assertRaises(ValidationError):
            DocumentMetadata(
                document_id="CAD_DOC_001",
                title="Old Year",
                document_type=DocumentType.RCT,
                source="PubMed",
                publication_year=1900,
                source_url="https://example.org",
            )

    def test_evidence_chunk_supports_content_and_text_alias(self) -> None:
        c1 = EvidenceChunk(
            chunk_id="CAD_DOC_001_CHUNK_001",
            document_id="CAD_DOC_001",
            content="Aspirin reduces ischemic events.",
        )
        c2 = EvidenceChunk.model_validate(
            {
                "chunk_id": "CAD_DOC_001_CHUNK_002",
                "document_id": "CAD_DOC_001",
                "text": "Statin therapy lowers LDL cholesterol.",
            }
        )
        self.assertEqual(c1.content, "Aspirin reduces ischemic events.")
        self.assertEqual(c2.content, "Statin therapy lowers LDL cholesterol.")

        with self.assertRaises(ValidationError):
            EvidenceChunk(
                chunk_id="CAD_DOC_002_CHUNK_001",
                document_id="CAD_DOC_001",
                content="Mismatched parent ID.",
            )

        with self.assertRaises(ValidationError):
            EvidenceChunk(
                chunk_id="CAD_DOC_001_CHUNK_001",
                document_id="CAD_DOC_001",
                content="   ",
            )

    def test_all_seven_patient_context_categories(self) -> None:
        pid = generate_patient_id()
        expected = {
            "Demographics",
            "Symptoms",
            "Medical History",
            "Medication History",
            "Clinical Measurements",
            "Diagnostic Findings",
            "Lifestyle and Risk Factors",
        }
        self.assertEqual({cat.value for cat in PatientContextCategory}, expected)

        for cat in PatientContextCategory:
            ctx = PatientContext(
                patient_id=pid,
                raw_input=f"Sample input for {cat.value}",
                category=cat,
                structured_context={"category": cat.value},
            )
            self.assertEqual(ctx.category, cat.value)

        # NULL category and NULL structured_context allowed per DB-design.md
        nullable_ctx = PatientContext(
            patient_id=pid,
            raw_input="Unclassified clinical note",
            category=None,
            structured_context=None,
        )
        self.assertIsNone(nullable_ctx.category)

        with self.assertRaises(ValidationError):
            PatientContext(
                patient_id=pid,
                raw_input="Invalid category test",
                category="UnknownCategory",  # type: ignore[arg-type]
            )

    def test_patient_profile_constraints(self) -> None:
        pid = generate_patient_id()
        profile = PatientProfile(patient_id=pid, age=62, sex="Male", height_cm=172.0, weight_kg=81.5, bmi=27.55)
        self.assertEqual(profile.age, 62)

        with self.assertRaises(ValidationError):
            PatientProfile(patient_id=pid, age=130)

        with self.assertRaises(ValidationError):
            PatientProfile(patient_id=pid, weight_kg=-5)

    def test_clinical_query_and_retrieval_result_constraints(self) -> None:
        q = ClinicalQuery(
            query_id=1,
            patient_id=None,
            original_query="What are CAD treatment options?",
            patient_aware_query=None,
        )
        self.assertIsNone(q.patient_id)

        for method in (RetrievalMethod.BM25, RetrievalMethod.SEMANTIC, RetrievalMethod.GRAPH):
            res = RetrievalResult(
                query_id=1,
                chunk_id="CAD_DOC_001_CHUNK_001",
                retrieval_method=method,
                retrieval_score=0.85,
                retrieval_rank=1,
            )
            self.assertEqual(res.retrieval_method, method.value)

        with self.assertRaises(ValidationError):
            RetrievalResult(
                query_id=1,
                chunk_id="CAD_DOC_001_CHUNK_001",
                retrieval_method="TFIDF",  # type: ignore[arg-type]
                retrieval_score=0.5,
                retrieval_rank=1,
            )

        with self.assertRaises(ValidationError):
            RetrievalResult(
                query_id=1,
                chunk_id="CAD_DOC_001_CHUNK_001",
                retrieval_method=RetrievalMethod.BM25,
                retrieval_score=1.25,
                retrieval_rank=1,
            )

    def test_evidence_ranking_and_formula(self) -> None:
        ranking = EvidenceRanking(
            query_id=1,
            chunk_id="CAD_DOC_001_CHUNK_001",
            query_relevance=0.92,
            patient_relevance=0.88,
            graph_relevance=0.85,
            evidence_quality=0.95,
            evidence_recency=0.90,
            final_score=0.90,
            final_rank=1,
        )
        self.assertAlmostEqual(ranking.compute_weighted_score(), 0.90, places=5)

        with self.assertRaises(ValidationError):
            EvidenceRanking(
                query_id=1,
                chunk_id="CAD_DOC_001_CHUNK_001",
                query_relevance=1.1,
                patient_relevance=0.8,
                graph_relevance=0.8,
                evidence_quality=0.8,
                evidence_recency=0.8,
                final_score=0.8,
                final_rank=1,
            )


class TestModuleInterfacesAndStorageAlignment(unittest.TestCase):
    def test_end_to_end_contract_handoff(self) -> None:
        docs = read_json_models(SAMPLE_DIR / "sample_documents.json", DocumentMetadata)
        chunks = read_jsonl_models(SAMPLE_DIR / "sample_chunks.jsonl", EvidenceChunk)
        patient_bundle = StructuredPatientBundle.model_validate(
            json.loads((SAMPLE_DIR / "sample_patient.json").read_text(encoding="utf-8"))
        )
        queries = read_json_models(SAMPLE_DIR / "sample_queries.json", ClinicalQuery)
        retrieval_results = read_json_models(
            SAMPLE_DIR / "sample_retrieval_results.json", RetrievalResult
        )
        rankings = read_json_models(
            SAMPLE_DIR / "sample_ranked_evidence.json", EvidenceRanking
        )

        self.assertEqual(len(docs), 2)
        self.assertEqual(len(chunks), 2)
        self.assertEqual(len(patient_bundle.contexts), 7)
        self.assertEqual(len(queries), 2)
        self.assertEqual(len(retrieval_results), 4)
        self.assertEqual(len(rankings), 2)

        for rank_item in rankings:
            self.assertAlmostEqual(rank_item.final_score, rank_item.compute_weighted_score(), places=5)

        collected = CollectedDocumentRecord(
            metadata=docs[0],
            raw_file_path="data/raw/guidelines/CAD_DOC_001.pdf",
            file_format="pdf",
        )
        self.assertEqual(collected.file_format, "pdf")

        batch = PreprocessedCorpusBatch(documents=docs, chunks=chunks)
        self.assertEqual(len(batch.chunks), 2)

        query_bundle = RetrievalQueryBundle(
            clinical_query=queries[0],
            clinical_intent="treatment_options",
            selected_patient_attributes={"age": 62, "conditions": ["hypertension", "diabetes"]},
            bm25_query="CAD treatment hypertension diabetes aspirin",
            semantic_query=queries[0].patient_aware_query or queries[0].original_query,
            graph_entities=["Coronary Artery Disease", "Aspirin", "Hypertension"],
            cypher_conditions={"disease": "Coronary Artery Disease"},
        )
        self.assertEqual(query_bundle.clinical_query.query_id, 1)

        candidate = ConsolidatedCandidate(
            query_id=1,
            chunk_id=chunks[0].chunk_id,
            document_id=docs[0].document_id,
            retrieval_methods=[RetrievalMethod.BM25, RetrievalMethod.SEMANTIC, RetrievalMethod.GRAPH],
            method_scores={
                RetrievalMethod.BM25: 0.89,
                RetrievalMethod.SEMANTIC: 0.94,
                RetrievalMethod.GRAPH: 0.85,
            },
        )
        exported = ExportedEvidenceRecord(
            ranking=rankings[0],
            document=docs[0],
            content=chunks[0].content,
            section=chunks[0].section,
            retrieval_methods=candidate.retrieval_methods,
        )
        self.assertEqual(exported.document.source_url, docs[0].source_url)

    def test_storage_alignment_models_and_schema_files(self) -> None:
        settings = yaml.safe_load((PROJECT_ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
        dim = settings["embedding"]["dimension"]
        self.assertEqual(dim, 768)

        emb = ChunkEmbeddingRecord(chunk_id="CAD_DOC_001_CHUNK_001", embedding=[0.01] * dim)
        self.assertEqual(len(emb.embedding), dim)

        bm25_map = BM25ChunkMapping(
            index_to_chunk_id=["CAD_DOC_001_CHUNK_001", "CAD_DOC_002_CHUNK_001"]
        )
        self.assertEqual(len(bm25_map.index_to_chunk_id), 2)

        with self.assertRaises(ValidationError):
            BM25ChunkMapping(index_to_chunk_id=["CAD_DOC_001_CHUNK_001", "CAD_DOC_001_CHUNK_001"])

        node = GraphEntityNode(label=Neo4jNodeLabel.DISEASE, entity_id="DIS_001", name="Coronary Artery Disease")
        link = GraphEvidenceLink(
            entity_label=Neo4jNodeLabel.DISEASE,
            entity_id=node.entity_id,
            chunk_id="CAD_DOC_001_CHUNK_001",
            document_id="CAD_DOC_001",
        )
        self.assertEqual(link.chunk_id, "CAD_DOC_001_CHUNK_001")

        schema_sql = (PROJECT_ROOT / "storage" / "postgres" / "schema.sql").read_text(encoding="utf-8")
        for table in ("documents", "evidence_chunks", "chunk_embeddings"):
            self.assertIn(f"CREATE TABLE IF NOT EXISTS {table}", schema_sql)
        # Legacy Part 1 tables were removed (2026-12-24); the web app stores its data in the `curamind` schema.
        for table in ("patient_profiles", "patient_context", "clinical_queries", "retrieval_results", "evidence_ranking"):
            self.assertNotIn(f"CREATE TABLE IF NOT EXISTS {table}", schema_sql)
        self.assertIn(f"VECTOR({dim})", schema_sql)

        cypher = (PROJECT_ROOT / "storage" / "knowledge_graph" / "graph_schema.cypher").read_text(
            encoding="utf-8"
        )
        for label in ("Disease", "Symptom", "Medication", "Treatment", "RiskFactor", "DiagnosticTest", "ClinicalOutcome", "EvidenceChunk"):
            self.assertIn(f":{label})", cypher)

    def test_json_jsonl_roundtrip_and_invalid_file_errors(self) -> None:
        docs = read_json_models(SAMPLE_DIR / "sample_documents.json", DocumentMetadata)
        chunks = read_jsonl_models(SAMPLE_DIR / "sample_chunks.jsonl", EvidenceChunk)

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            json_out = write_json_models(tmp_path / "docs.json", docs)
            jsonl_out = write_jsonl_models(tmp_path / "chunks.jsonl", chunks)

            self.assertEqual(len(read_json_models(json_out, DocumentMetadata)), 2)
            self.assertEqual(len(read_jsonl_models(jsonl_out, EvidenceChunk)), 2)

            bad_jsonl = tmp_path / "bad.jsonl"
            bad_jsonl.write_text('{"chunk_id": "BAD", "document_id": "CAD_DOC_001", "content": "x"}\n', encoding="utf-8")
            with self.assertRaises(ContractValidationError):
                read_jsonl_models(bad_jsonl, EvidenceChunk)

            with self.assertRaises(DataExchangeError):
                read_json_models(tmp_path / "missing.json", DocumentMetadata)


if __name__ == "__main__":
    unittest.main()
