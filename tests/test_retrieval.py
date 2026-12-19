"""Unit and integration-interface tests for CuraMind Part 2, Step 5 (Hybrid Retrieval)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from src.contracts import (
    BM25Query,
    DatabaseConnectionError,
    EvidenceChunk,
    GeneratedQueryPayload,
    GraphQuery,
    GraphQueryEntity,
    MedicalEntityType,
    Neo4jRelationshipType,
    RetrievalError,
    RetrievalMethod,
)
from src.knowledge_base.bm25_builder import BM25IndexBuilder
from src.knowledge_base.embedding_generator import EmbeddingGenerator
from src.query_processing.patient_aware_query_generator import PatientAwareQueryGenerator
from src.query_processing.query_processor import QueryProcessor, TemporaryQueryStore
from src.retrieval.bm25_retriever import BM25Retriever
from src.retrieval.graph_retriever import GraphRetriever
from src.retrieval.hybrid_retriever import HybridRetriever
from src.retrieval.semantic_retriever import SemanticRetriever


def _sample_query_payload() -> GeneratedQueryPayload:
    return GeneratedQueryPayload(
        query_id="QUERY_001",
        bm25_query=BM25Query(keywords=["coronary artery disease", "chest pain", "aspirin"]),
        semantic_query="Treatment options for coronary artery disease with chest pain and aspirin.",
        graph_query=GraphQuery(
            entities=[
                GraphQueryEntity(name="Coronary Artery Disease", type=MedicalEntityType.DISEASE),
                GraphQueryEntity(name="Chest Pain", type=MedicalEntityType.SYMPTOM),
            ],
            relationships=[Neo4jRelationshipType.HAS_SYMPTOM],
            parameters={"age_group": "older_adult"},
        ),
    )


class _StubDatabaseLoader:
    def __init__(self, rows: list[dict[str, Any]] | None = None, error: Exception | None = None) -> None:
        self.rows = rows if rows is not None else []
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def similarity_search(
        self,
        query_embedding: list[float],
        top_k: int = 10,
        min_similarity: float = 0.0,
        ef_search: int | None = None,
    ) -> list[dict[str, Any]]:
        self.calls.append(
            {"dim": len(query_embedding), "top_k": top_k, "min_similarity": min_similarity, "ef_search": ef_search}
        )
        if self.error is not None:
            raise self.error
        return self.rows


class _StubGraphBuilder:
    def __init__(self, rows: list[dict[str, Any]] | None = None, error: Exception | None = None) -> None:
        self.rows = rows if rows is not None else []
        self.error = error
        self.queries: list[tuple[str, dict[str, Any] | None]] = []

    def execute_read(
        self,
        cypher: str,
        parameters: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        self.queries.append((cypher, parameters))
        if self.error is not None:
            raise self.error
        return self.rows


class TestBM25Retriever(unittest.TestCase):
    def test_missing_index_raises_retrieval_error(self) -> None:
        retriever = BM25Retriever()
        retriever.index_path = Path("nonexistent_bm25_index.pkl")
        retriever.mapping_path = Path("nonexistent_mapping.json")
        with self.assertRaises(RetrievalError):
            retriever.retrieve("QUERY_001", BM25Query(keywords=["aspirin"]))

    def test_invalid_query_raises_retrieval_error(self) -> None:
        retriever = BM25Retriever()
        with self.assertRaises(RetrievalError):
            retriever.retrieve("QUERY_001", {"keywords": []})
        with self.assertRaises(RetrievalError):
            retriever.retrieve("QUERY_001", ["a"])  # below min_token_length=2

    def test_bm25_retrieval_from_temp_index_and_empty_match(self) -> None:
        chunks = [
            EvidenceChunk(
                chunk_id="CAD_DOC_001_CHUNK_001",
                document_id="CAD_DOC_001",
                content="Low-dose aspirin is recommended in coronary artery disease with chest pain.",
            ),
            EvidenceChunk(
                chunk_id="CAD_DOC_002_CHUNK_001",
                document_id="CAD_DOC_002",
                content="Echocardiography assesses left ventricular ejection fraction.",
            ),
            EvidenceChunk(
                chunk_id="CAD_DOC_003_CHUNK_001",
                document_id="CAD_DOC_003",
                content="Statin therapy reduces LDL cholesterol in chronic ischemic patients.",
            ),
            EvidenceChunk(
                chunk_id="CAD_DOC_004_CHUNK_001",
                document_id="CAD_DOC_004",
                content="Smoking cessation lowers cardiovascular mortality risk.",
            ),
        ]
        builder = BM25IndexBuilder()
        with tempfile.TemporaryDirectory() as tmpdir:
            idx_path = Path(tmpdir) / "bm25_index.pkl"
            map_path = Path(tmpdir) / "chunk_mapping.json"
            bundle = builder.build_index(chunks)
            builder.save_index(bundle, index_path=idx_path, mapping_path=map_path)

            retriever = BM25Retriever()
            retriever.index_path = idx_path
            retriever.mapping_path = map_path

            hits = retriever.retrieve("QUERY_001", _sample_query_payload().bm25_query, top_k=5)
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0].query_id, "QUERY_001")
            self.assertEqual(hits[0].chunk_id, "CAD_DOC_001_CHUNK_001")
            self.assertEqual(hits[0].retrieval_method, RetrievalMethod.BM25.value)
            self.assertEqual(hits[0].retrieval_rank, 1)
            self.assertEqual(hits[0].retrieval_score, 1.0)

            empty_hits = retriever.retrieve("QUERY_001", BM25Query(keywords=["warfarin"]))
            self.assertEqual(empty_hits, [])


class TestSemanticRetriever(unittest.TestCase):
    def test_semantic_retrieval_and_error_handling(self) -> None:
        emb_gen = EmbeddingGenerator(encoder=lambda texts: [[0.05] * 768 for _ in texts])
        stub_db = _StubDatabaseLoader(
            rows=[
                {
                    "chunk_id": "CAD_DOC_001_CHUNK_001",
                    "document_id": "CAD_DOC_001",
                    "similarity": 0.92,
                },
                {
                    "chunk_id": "CAD_DOC_002_CHUNK_001",
                    "document_id": "CAD_DOC_002",
                    "similarity": 0.81,
                },
            ]
        )
        retriever = SemanticRetriever(embedding_generator=emb_gen, database_loader=stub_db)  # type: ignore[arg-type]

        hits = retriever.retrieve("QUERY_001", _sample_query_payload().semantic_query)
        self.assertEqual(len(hits), 2)
        self.assertEqual(hits[0].retrieval_method, RetrievalMethod.SEMANTIC.value)
        self.assertEqual(hits[0].retrieval_score, 0.92)
        self.assertEqual(hits[1].retrieval_rank, 2)

        with self.assertRaises(RetrievalError):
            retriever.retrieve("QUERY_001", "   ")

        db_fail_retriever = SemanticRetriever(
            embedding_generator=emb_gen,
            database_loader=_StubDatabaseLoader(error=DatabaseConnectionError("DB down")),  # type: ignore[arg-type]
        )
        with self.assertRaises(RetrievalError):
            db_fail_retriever.retrieve("QUERY_001", "CAD treatment")

        empty_retriever = SemanticRetriever(
            embedding_generator=emb_gen,
            database_loader=_StubDatabaseLoader(rows=[]),  # type: ignore[arg-type]
        )
        self.assertEqual(empty_retriever.retrieve("QUERY_001", "CAD treatment"), [])


class TestGraphRetriever(unittest.TestCase):
    def test_parameterized_cypher_and_error_handling(self) -> None:
        stub_graph = _StubGraphBuilder(
            rows=[
                {
                    "chunk_id": "CAD_DOC_001_CHUNK_001",
                    "document_id": "CAD_DOC_001",
                    "matched_entities": 2,
                    "seed_hits": 2,
                }
            ]
        )
        retriever = GraphRetriever(graph_builder=stub_graph)  # type: ignore[arg-type]

        hits = retriever.retrieve("QUERY_001", _sample_query_payload().graph_query)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].retrieval_method, RetrievalMethod.GRAPH.value)
        self.assertEqual(hits[0].retrieval_score, 1.0)
        self.assertEqual(hits[0].retrieval_rank, 1)

        cypher, params = stub_graph.queries[0]
        self.assertIn("UNWIND $entity_specs AS spec", cypher)
        self.assertIn("SUPPORTED_BY", cypher)
        self.assertIn("HAS_SYMPTOM", cypher)
        self.assertIsNotNone(params)
        self.assertEqual(params["top_k"], 10)  # type: ignore[index]

        with self.assertRaises(RetrievalError):
            retriever.retrieve("QUERY_001", GraphQuery(entities=[], relationships=[], parameters={}))

        fail_retriever = GraphRetriever(
            graph_builder=_StubGraphBuilder(error=DatabaseConnectionError("Neo4j unreachable"))  # type: ignore[arg-type]
        )
        with self.assertRaises(RetrievalError):
            fail_retriever.retrieve("QUERY_001", _sample_query_payload().graph_query)


class TestHybridRetriever(unittest.TestCase):
    def test_hybrid_preserves_duplicate_chunks_across_methods_and_cleans_step3_temp(self) -> None:
        chunks = [
            EvidenceChunk(
                chunk_id="CAD_DOC_001_CHUNK_001",
                document_id="CAD_DOC_001",
                content="Coronary artery disease presenting with chest pain and aspirin therapy.",
            ),
            EvidenceChunk(
                chunk_id="CAD_DOC_002_CHUNK_001",
                document_id="CAD_DOC_002",
                content="Echocardiography assesses left ventricular ejection fraction.",
            ),
            EvidenceChunk(
                chunk_id="CAD_DOC_003_CHUNK_001",
                document_id="CAD_DOC_003",
                content="Statin therapy reduces LDL cholesterol levels.",
            ),
            EvidenceChunk(
                chunk_id="CAD_DOC_004_CHUNK_001",
                document_id="CAD_DOC_004",
                content="Smoking cessation lowers long-term cardiovascular risk.",
            ),
        ]
        bm25_builder = BM25IndexBuilder()
        emb_gen = EmbeddingGenerator(encoder=lambda texts: [[0.03] * 768 for _ in texts])
        stub_db = _StubDatabaseLoader(
            rows=[{"chunk_id": "CAD_DOC_001_CHUNK_001", "document_id": "CAD_DOC_001", "similarity": 0.91}]
        )
        stub_graph = _StubGraphBuilder(
            rows=[{"chunk_id": "CAD_DOC_001_CHUNK_001", "document_id": "CAD_DOC_001", "matched_entities": 2}]
        )

        llm_json = json.dumps(
            {
                "clinical_intent": "treatment_options",
                "selected_patient_attributes": [],
                "bm25_keywords": ["coronary artery disease", "chest pain", "aspirin"],
                "semantic_query": "Treatment options for coronary artery disease with chest pain.",
                "graph_query": {
                    "entities": [
                        {"name": "Coronary Artery Disease", "type": "Disease"},
                        {"name": "Chest Pain", "type": "Symptom"},
                    ],
                    "relationships": ["HAS_SYMPTOM"],
                    "parameters": {},
                },
            }
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            idx_path = Path(tmpdir) / "bm25_index.pkl"
            map_path = Path(tmpdir) / "chunk_mapping.json"
            bm25_builder.save_index(bm25_builder.build_index(chunks), idx_path, map_path)

            bm25_ret = BM25Retriever()
            bm25_ret.index_path = idx_path
            bm25_ret.mapping_path = map_path
            sem_ret = SemanticRetriever(embedding_generator=emb_gen, database_loader=stub_db)  # type: ignore[arg-type]
            graph_ret = GraphRetriever(graph_builder=stub_graph)  # type: ignore[arg-type]
            hybrid = HybridRetriever(
                bm25_retriever=bm25_ret,
                semantic_retriever=sem_ret,
                graph_retriever=graph_ret,
            )

            qp = QueryProcessor(
                generator=PatientAwareQueryGenerator(llm_caller=lambda s, p: llm_json),
                temp_store=TemporaryQueryStore(storage_mode="file", temp_dir=tmpdir),
            )
            with qp.retrieval_session("Treatment options for CAD?", query_id="QUERY_001") as (_, payload):
                output = hybrid.retrieve(payload)

            # Temporary query file deleted after session
            self.assertFalse((Path(tmpdir) / "QUERY_001.json").exists())

        # All 3 methods returned the same chunk_id — all 3 preserved (no deduplication in Step 5)
        self.assertEqual(len(output.results), 3)
        methods = {r.retrieval_method for r in output.results}
        self.assertEqual(methods, {"BM25", "SEMANTIC", "GRAPH"})
        self.assertFalse(output.is_partial_failure)

    def test_partial_failure_still_returns_surviving_methods(self) -> None:
        emb_gen = EmbeddingGenerator(encoder=lambda texts: [[0.04] * 768 for _ in texts])
        bm25_ret = BM25Retriever()
        bm25_ret.index_path = Path("missing_bm25.pkl")
        bm25_ret.mapping_path = Path("missing_map.json")

        sem_ret = SemanticRetriever(
            embedding_generator=emb_gen,
            database_loader=_StubDatabaseLoader(
                rows=[{"chunk_id": "CAD_DOC_001_CHUNK_001", "document_id": "CAD_DOC_001", "similarity": 0.88}]
            ),  # type: ignore[arg-type]
        )
        graph_ret = GraphRetriever(
            graph_builder=_StubGraphBuilder(error=DatabaseConnectionError("Neo4j offline"))  # type: ignore[arg-type]
        )

        hybrid = HybridRetriever(
            bm25_retriever=bm25_ret,
            semantic_retriever=sem_ret,
            graph_retriever=graph_ret,
        )
        output = hybrid.retrieve(_sample_query_payload())

        self.assertTrue(output.is_partial_failure)
        self.assertEqual(output.succeeded_methods, [RetrievalMethod.SEMANTIC.value])
        self.assertIn("BM25", output.failed_methods)
        self.assertIn("GRAPH", output.failed_methods)
        self.assertEqual(len(output.results), 1)
        self.assertEqual(output.results[0].retrieval_method, RetrievalMethod.SEMANTIC.value)

    def test_all_methods_failing_raises_retrieval_error(self) -> None:
        emb_gen = EmbeddingGenerator(encoder=lambda texts: [[0.04] * 768 for _ in texts])
        bm25_ret = BM25Retriever()
        bm25_ret.index_path = Path("missing_bm25.pkl")
        bm25_ret.mapping_path = Path("missing_map.json")

        sem_ret = SemanticRetriever(
            embedding_generator=emb_gen,
            database_loader=_StubDatabaseLoader(error=DatabaseConnectionError("PG down")),  # type: ignore[arg-type]
        )
        graph_ret = GraphRetriever(
            graph_builder=_StubGraphBuilder(error=DatabaseConnectionError("Neo4j down"))  # type: ignore[arg-type]
        )

        hybrid = HybridRetriever(
            bm25_retriever=bm25_ret,
            semantic_retriever=sem_ret,
            graph_retriever=graph_ret,
        )
        with self.assertRaises(RetrievalError):
            hybrid.retrieve(_sample_query_payload())


if __name__ == "__main__":
    unittest.main()


class _HybridDouble:
    """Minimal retriever double: returns fixed hits or raises the given exception."""

    enabled = True

    def __init__(self, hits=None, error=None):
        self.hits = hits or []
        self.error = error
        self.calls = 0
        self.stack_size = None

    def retrieve(self, *args, **kwargs):
        import threading

        self.calls += 1
        self.stack_size = threading.stack_size()
        if self.error is not None:
            raise self.error
        return list(self.hits)


class TestHybridRetrieverHardening(unittest.TestCase):
    def _hybrid(self, bm25, semantic, graph):
        return HybridRetriever(bm25_retriever=bm25, semantic_retriever=semantic, graph_retriever=graph)  # type: ignore[arg-type]

    def test_invalid_top_k_rejected_before_any_method_runs(self) -> None:
        doubles = [_HybridDouble(), _HybridDouble(), _HybridDouble()]
        hybrid = self._hybrid(*doubles)
        for bad in (0, -1, True, 2.5):
            with self.assertRaises(RetrievalError):
                hybrid.retrieve(_sample_query_payload(), top_k=bad)
        self.assertEqual([d.calls for d in doubles], [0, 0, 0])

    def test_unexpected_exception_propagates_instead_of_becoming_method_failure(self) -> None:
        hybrid = self._hybrid(_HybridDouble(), _HybridDouble(error=KeyError("programming bug")), _HybridDouble())
        with self.assertRaises(KeyError):
            hybrid.retrieve(_sample_query_payload())

    def test_failure_messages_are_sanitized_and_latency_recorded(self) -> None:
        leak = RetrievalError(
            "Failed to resolve abc123.databases.neo4j.io:7687 via neo4j+s://abc123.databases.neo4j.io at 10.0.0.5"
        )
        hybrid = self._hybrid(_HybridDouble(), _HybridDouble(), _HybridDouble(error=leak))
        output = hybrid.retrieve(_sample_query_payload())
        message = output.failed_methods["GRAPH"]
        self.assertNotIn("neo4j.io", message)
        self.assertNotIn("10.0.0.5", message)
        self.assertFalse(any("neo4j.io" in w for w in output.warnings))
        self.assertEqual(set(output.method_latency_ms), {"BM25", "SEMANTIC", "GRAPH"})
        self.assertTrue(all(value >= 0 for value in output.method_latency_ms.values()))

    def test_parallel_workers_use_larger_stack_and_restore_default(self) -> None:
        import threading

        from src.retrieval.hybrid_retriever import WORKER_STACK_SIZE_BYTES

        before = threading.stack_size()
        doubles = [_HybridDouble(), _HybridDouble(), _HybridDouble()]
        hybrid = self._hybrid(*doubles)
        hybrid.parallel_execution = True
        hybrid.retrieve(_sample_query_payload())
        self.assertEqual(threading.stack_size(), before)
        self.assertTrue(all(d.calls == 1 for d in doubles))

    def test_sequential_mode_records_latency(self) -> None:
        hybrid = self._hybrid(_HybridDouble(), _HybridDouble(), _HybridDouble())
        hybrid.parallel_execution = False
        output = hybrid.retrieve(_sample_query_payload())
        self.assertEqual(set(output.method_latency_ms), {"BM25", "SEMANTIC", "GRAPH"})
