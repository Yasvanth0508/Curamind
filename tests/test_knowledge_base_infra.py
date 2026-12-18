"""Infrastructure readiness tests for CuraMind Part 2, Step 4 (Knowledge Base)."""

from __future__ import annotations

import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError

from src.contracts import (
    ChunkEmbeddingRecord,
    ConfigurationError,
    DocumentMetadata,
    DocumentType,
    EvidenceChunk,
    MedicalEntityType,
    Neo4jRelationshipType,
    PreprocessedCorpusBatch,
    StorageAlignmentError,
)
from src.knowledge_base.bm25_builder import BM25IndexBuilder, BM25Tokenizer
from src.knowledge_base.database_loader import (
    DatabaseLoader,
    PostgresConnectionConfig,
    PostgresConnectionManager,
    format_vector_literal,
)
from src.knowledge_base.embedding_generator import EmbeddingGenerator
from src.knowledge_base.entity_extractor import (
    RuleBasedEntityExtractor,
    generate_entity_id,
)
from src.knowledge_base.graph_builder import (
    GraphBuilder,
    Neo4jConnectionConfig,
    Neo4jConnectionManager,
)
from src.knowledge_base.knowledge_base_pipeline import KnowledgeBasePipeline
from src.knowledge_base.relationship_extractor import (
    ExtractedRelationship,
    RuleBasedRelationshipExtractor,
)


def _sample_batch() -> PreprocessedCorpusBatch:
    doc = DocumentMetadata(
        document_id="CAD_DOC_001",
        title="2024 ESC Guidelines for chronic coronary syndromes",
        document_type=DocumentType.CLINICAL_GUIDELINE,
        source="ESC",
        publication_year=2024,
        source_url="https://example.org/esc2024",
    )
    chunk1 = EvidenceChunk(
        chunk_id="CAD_DOC_001_CHUNK_001",
        document_id="CAD_DOC_001",
        content="Coronary artery disease presenting with chest pain is treated with aspirin and evaluated with ECG.",
    )
    chunk2 = EvidenceChunk(
        chunk_id="CAD_DOC_001_CHUNK_002",
        document_id="CAD_DOC_001",
        content="Percutaneous coronary intervention reduces major adverse cardiovascular events.",
    )
    return PreprocessedCorpusBatch(documents=[doc], chunks=[chunk1, chunk2])


class _FakeCursor:
    def __init__(self) -> None:
        self.executed: list[tuple[str, object]] = []

    def execute(self, sql, params=None) -> None:
        self.executed.append((sql, params))

    def fetchone(self):
        return {"chunk_id": "CAD_DOC_001_CHUNK_001"}

    def fetchall(self):
        return [{"chunk_id": "CAD_DOC_001_CHUNK_001", "similarity": 0.91}]

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class _FakePgConnection:
    def __init__(self) -> None:
        self.cursor_obj = _FakeCursor()

    def cursor(self, cursor_factory=None):
        return self.cursor_obj


class _FakePgManager(PostgresConnectionManager):
    def __init__(self, config: PostgresConnectionConfig) -> None:
        super().__init__(config)
        self.conn = _FakePgConnection()

    @contextmanager
    def get_connection(self):
        yield self.conn


class TestPostgresAndPgvectorInfra(unittest.TestCase):
    def test_postgres_config_requires_credentials_only_on_connect(self) -> None:
        with patch.dict(os.environ, {"DATABASE_URL": "", "POSTGRES_USER": "", "POSTGRES_PASSWORD": ""}):
            cfg = PostgresConnectionConfig.from_settings()
            self.assertEqual(cfg.port, 5432)
            with self.assertRaises(ConfigurationError):
                cfg.build_connect_kwargs()

        with patch.dict(os.environ, {"DATABASE_URL": "postgresql://u:p@localhost:5432/curamind"}):
            cfg = PostgresConnectionConfig.from_settings()
            self.assertIn("dsn", cfg.build_connect_kwargs())

    def test_vector_literal_formatting_and_dimension_guard(self) -> None:
        vec = [0.1] * 768
        lit = format_vector_literal(vec, 768)
        self.assertTrue(lit.startswith("[0.10000000,"))
        self.assertTrue(lit.endswith("]"))

        with self.assertRaises(StorageAlignmentError):
            format_vector_literal([0.1] * 128, 768)

    def test_database_loader_sql_and_pgvector_interfaces(self) -> None:
        cfg = PostgresConnectionConfig.from_settings()
        fake_mgr = _FakePgManager(cfg)
        loader = DatabaseLoader(connection_manager=fake_mgr)

        schema_sql = loader.load_schema_sql()
        self.assertIn("CREATE EXTENSION IF NOT EXISTS vector;", schema_sql)

        rows = loader.similarity_search([0.05] * 768, top_k=5, min_similarity=0.5)
        self.assertEqual(len(rows), 1)
        self.assertIn("<=>", fake_mgr.conn.cursor_obj.executed[-1][0])

        chunks = loader.get_chunks_by_ids(["CAD_DOC_001_CHUNK_001"])
        self.assertEqual(len(chunks), 1)


class TestEmbeddingAndBM25Infra(unittest.TestCase):
    def test_embedding_generator_interface_and_dimension_check(self) -> None:
        batch = _sample_batch()
        gen = EmbeddingGenerator(encoder=lambda texts: [[0.02] * 768 for _ in texts])
        records = gen.generate_chunk_embeddings(batch.chunks)
        self.assertEqual(len(records), 2)
        self.assertIsInstance(records[0], ChunkEmbeddingRecord)
        self.assertEqual(len(records[0].embedding), 768)

        bad_gen = EmbeddingGenerator(encoder=lambda texts: [[0.02] * 384 for _ in texts])
        with self.assertRaises(StorageAlignmentError):
            bad_gen.generate_embedding("coronary artery disease")

    def test_bm25_builder_serialize_load_and_update_in_temp_dir(self) -> None:
        batch = _sample_batch()
        tokenizer = BM25Tokenizer()
        tokens = tokenizer.tokenize("Coronary artery disease (CAD), chest pain!")
        self.assertEqual(tokens, ["coronary", "artery", "disease", "cad", "chest", "pain"])

        builder = BM25IndexBuilder()
        with tempfile.TemporaryDirectory() as tmpdir:
            idx_path = Path(tmpdir) / "bm25_index.pkl"
            map_path = Path(tmpdir) / "chunk_mapping.json"

            bundle = builder.build_index(batch.chunks)
            builder.save_index(bundle, index_path=idx_path, mapping_path=map_path)
            self.assertTrue(idx_path.exists())
            self.assertTrue(map_path.exists())

            loaded = builder.load_index(index_path=idx_path, mapping_path=map_path)
            self.assertEqual(
                loaded.mapping.index_to_chunk_id,
                ["CAD_DOC_001_CHUNK_001", "CAD_DOC_001_CHUNK_002"],
            )

            extra_chunk = EvidenceChunk(
                chunk_id="CAD_DOC_001_CHUNK_003",
                document_id="CAD_DOC_001",
                content="Statins lower LDL cholesterol in CAD patients.",
            )
            updated = builder.update_index([extra_chunk], index_path=idx_path, mapping_path=map_path)
            self.assertEqual(len(updated.mapping.index_to_chunk_id), 3)

        # Ensure strict rule: real storage/bm25/ artifacts were NOT created
        project_root = Path(__file__).resolve().parent.parent
        self.assertFalse((project_root / "storage" / "bm25" / "bm25_index.pkl").exists())
        self.assertFalse((project_root / "storage" / "bm25" / "chunk_mapping.json").exists())


class TestNeo4jAndGraphInfra(unittest.TestCase):
    def test_neo4j_config_and_schema_loading(self) -> None:
        with patch.dict(os.environ, {"NEO4J_USER": "", "NEO4J_PASSWORD": ""}):
            cfg = Neo4jConnectionConfig.from_settings()
            self.assertEqual(cfg.database, "neo4j")
            with self.assertRaises(ConfigurationError):
                cfg.validate_credentials()

        builder = GraphBuilder(connection_manager=Neo4jConnectionManager(Neo4jConnectionConfig.from_settings()))
        statements = builder.load_graph_schema_statements()
        self.assertGreaterEqual(len(statements), 16)
        self.assertTrue(any("CREATE CONSTRAINT disease_id_unique" in s for s in statements))

        cypher_node = builder.build_entity_merge_cypher(MedicalEntityType.DISEASE)
        self.assertIn("MERGE (n:Disease {disease_id: $entity_id})", cypher_node)

        cypher_rel = builder.build_relationship_merge_cypher(
            MedicalEntityType.DISEASE,
            Neo4jRelationshipType.HAS_SYMPTOM,
            MedicalEntityType.SYMPTOM,
        )
        self.assertIn("HAS_SYMPTOM", cypher_rel)
        self.assertIn("r.supporting_sentence = $supporting_sentence", cypher_rel)
        self.assertIn("r.validation_method = $validation_method", cypher_rel)
        self.assertIn("r.validation_status = $validation_status", cypher_rel)

    def test_entity_and_relationship_extraction_interfaces(self) -> None:
        batch = _sample_batch()
        ent_extractor = RuleBasedEntityExtractor()
        rel_extractor = RuleBasedRelationshipExtractor()

        entities = ent_extractor.extract(batch.chunks[0])
        labels = {e.label for e in entities}
        self.assertIn(MedicalEntityType.DISEASE.value, labels)
        self.assertIn(MedicalEntityType.SYMPTOM.value, labels)
        self.assertIn(MedicalEntityType.MEDICATION.value, labels)
        self.assertIn(MedicalEntityType.DIAGNOSTIC_TEST.value, labels)

        # Deterministic ID check
        self.assertEqual(
            generate_entity_id(MedicalEntityType.DISEASE, "Coronary Artery Disease"),
            generate_entity_id(MedicalEntityType.DISEASE, "coronary   artery disease"),
        )

        rels = rel_extractor.extract(entities, batch.chunks[0])
        rel_types = {r.relationship_type for r in rels}
        self.assertIn(Neo4jRelationshipType.HAS_SYMPTOM.value, rel_types)
        self.assertIn(Neo4jRelationshipType.TREATED_BY.value, rel_types)
        self.assertIn(Neo4jRelationshipType.DIAGNOSED_BY.value, rel_types)
        self.assertTrue(all(r.supporting_sentence for r in rels))
        self.assertTrue(all(r.validation_status == "validated" for r in rels))

        # Reject mere cross-sentence co-occurrence, negation, and speculation
        for bad_text in (
            "Coronary artery disease is common. Aspirin was mentioned later.",
            "Coronary artery disease is not treated with aspirin in this subgroup.",
            "Aspirin may potentially treat coronary artery disease, pending future trials.",
        ):
            bad_chunk = EvidenceChunk(
                chunk_id="CAD_DOC_001_CHUNK_009",
                document_id="CAD_DOC_001",
                content=bad_text,
            )
            bad_entities = ent_extractor.extract(bad_chunk)
            self.assertEqual(rel_extractor.extract(bad_entities, bad_chunk), [], msg=bad_text)

        with self.assertRaises(ValidationError):
            ExtractedRelationship(
                source_label=MedicalEntityType.SYMPTOM,
                source_id="SYM_1",
                relationship_type=Neo4jRelationshipType.HAS_SYMPTOM,
                target_label=MedicalEntityType.DISEASE,
                target_id="DIS_1",
                chunk_id="CAD_DOC_001_CHUNK_001",
                document_id="CAD_DOC_001",
                supporting_sentence="Coronary artery disease presents with chest pain.",
            )

    def test_pipeline_instantiates_without_db_connections(self) -> None:
        pipeline = KnowledgeBasePipeline()
        self.assertIsNotNone(pipeline.database_loader)
        self.assertIsNotNone(pipeline.embedding_generator)
        self.assertIsNotNone(pipeline.bm25_builder)
        self.assertIsNotNone(pipeline.entity_extractor)
        self.assertIsNotNone(pipeline.relationship_extractor)
        self.assertIsNotNone(pipeline.graph_builder)


if __name__ == "__main__":
    unittest.main()
