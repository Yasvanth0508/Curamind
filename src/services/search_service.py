"""Reusable search service: question + optional context -> ranked evidence (B05)."""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol

from src.contracts import RANKING_WEIGHTS, RetrievalMethod, StructuredPatientContext
from src.logging_config import get_logger
from src.retrieval.graph_alignment import align_graph_query
from src.services import stores

logger = get_logger('services.search')
METHODS = [m.value for m in RetrievalMethod]


class SearchUnavailable(RuntimeError):
    """A dependency needed for searching is unavailable."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


StageCallback = Callable[[str], None]
MethodCallback = Callable[[str, int | None], None]


class SearchEngine(Protocol):
    def search(self, question: str, patient_context: dict | None, top_k: int,
               on_stage: StageCallback | None = None, on_method: MethodCallback | None = None) -> dict: ...
    def readiness(self) -> dict: ...


@dataclass
class EvidenceSearchService:
    """Loads the engine once and serves read-only searches against the active snapshot."""

    env_file: Path = field(default_factory=lambda: stores.ROOT / '.env.test')
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _ready: bool = field(default=False, init=False)

    def _initialize(self) -> None:
        if self._ready:
            return
        stores.configure_offline_models()
        from google import genai
        from src.knowledge_base.database_loader import DatabaseLoader
        from src.knowledge_base.knowledge_base_pipeline import KnowledgeBasePipeline
        from src.query_processing.patient_aware_query_generator import PatientAwareQueryGenerator
        from src.query_processing.query_processor import QueryProcessor, TemporaryQueryStore
        from src.ranking.ranking_pipeline import RankingPipeline
        from src.retrieval.bm25_retriever import BM25Retriever
        from src.retrieval.graph_retriever import GraphRetriever
        from src.retrieval.hybrid_retriever import HybridRetriever
        from src.retrieval.semantic_retriever import SemanticRetriever

        self.snapshot = stores.verify_snapshot()
        env = stores.load_environment(self.env_file)
        chunks = KnowledgeBasePipeline.load_chunks_from_jsonl(self.snapshot.directory / 'chunks.jsonl')
        self.records = {c.chunk_id: c.model_dump(mode='json') for c in chunks}
        stores.require(len(self.records) == self.snapshot.chunks, 'Chunk count differs from snapshot')
        self.postgres = stores.postgres(env)
        self.graph = stores.neo4j(env)
        client = genai.Client(api_key=env.get('GEMINI_API_KEY'),
                              http_options={'timeout': 30000, 'retry_options': {'attempts': 2}})
        generator = PatientAwareQueryGenerator(client=client, api_key=env.get('GEMINI_API_KEY'),
                                               model_name=env.get('GEMINI_MODEL') or None)
        self.processor = QueryProcessor(generator=generator, temp_store=TemporaryQueryStore(storage_mode='memory'))
        lexical = BM25Retriever()
        lexical._load_bundle()
        semantic = SemanticRetriever(database_loader=DatabaseLoader(connection_manager=self.postgres))
        semantic.embedding_generator._load_model()
        self.hybrid = HybridRetriever(bm25_retriever=lexical, semantic_retriever=semantic,
                                      graph_retriever=GraphRetriever(graph_builder=self.graph))
        self.ranker = RankingPipeline()
        stores.require(self.ranker.scorer.config.weights.model_dump() == RANKING_WEIGHTS, 'Ranking weights changed')
        self._ready = True
        logger.info('Search engine ready: %d chunks', len(self.records))

    def ensure_ready(self) -> None:
        with self._lock:
            try:
                self._initialize()
            except stores.StoreConfigurationError as exc:
                raise SearchUnavailable('SNAPSHOT_INVALID', str(exc)) from None

    def readiness(self) -> dict:
        components: dict[str, dict] = {}
        try:
            snap = stores.verify_snapshot()
            components['snapshot'] = dict(ok=True, chunks=snap.chunks, documents=snap.documents)
        except Exception as exc:  # report, never raise from a health check
            components['snapshot'] = dict(ok=False, error=type(exc).__name__, detail=str(exc)[:200])
            return dict(ready=False, components=components)
        try:
            self.ensure_ready()
            components['engine'] = dict(ok=True)
        except Exception as exc:
            components['engine'] = dict(ok=False, error=type(exc).__name__, detail=str(exc)[:200])
            return dict(ready=False, components=components)
        try:
            rows = self.postgres_query('SELECT count(*) AS n FROM public.evidence_chunks')
            components['supabase'] = dict(ok=rows == self.snapshot.chunks, chunks=rows)
        except Exception as exc:
            components['supabase'] = dict(ok=False, error=type(exc).__name__)
        try:
            n = self.graph.execute_read('MATCH (c:EvidenceChunk) RETURN count(c) AS n')[0]['n']
            components['neo4j'] = dict(ok=n == self.snapshot.chunks, evidence_nodes=n)
        except Exception as exc:
            components['neo4j'] = dict(ok=False, error=type(exc).__name__)
        components['bm25'] = dict(ok=True, indexed=self.snapshot.chunks)
        return dict(ready=all(c['ok'] for c in components.values()), components=components)

    def postgres_query(self, sql: str) -> int:
        with self.postgres.get_connection() as conn, conn.cursor() as cur:
            cur.execute(sql)
            return cur.fetchone()[0]

    def search(self, question: str, patient_context: dict | None, top_k: int = 10,
               on_stage: StageCallback | None = None, on_method: MethodCallback | None = None) -> dict:
        """Run one search. `on_stage` is called before each stage and may raise to stop the run;
        `on_method(method, count)` reports each retrieval method as it finishes (count None = failed)."""
        from src.contracts import LLMServiceError, RetrievalError
        from src.output.result_exporter import ResultExporter
        from src.patient_context.context_processor import PatientContextProcessor

        stage = on_stage or (lambda _name: None)
        self.ensure_ready()
        started = time.perf_counter()
        stage('preparing')
        patient = None
        if patient_context is not None:
            patient = PatientContextProcessor().process(StructuredPatientContext.model_validate(patient_context))
        query_id = 'run-' + uuid.uuid4().hex[:12]
        try:
            query = self.processor.process_patient_query(question, patient, query_id=query_id, persist_temp=False)
        except LLMServiceError as exc:
            raise SearchUnavailable('QUERY_GENERATION_UNAVAILABLE', 'Query generation service is unavailable.') from exc
        stage('searching')
        try:
            hits = self.hybrid.retrieve(query, top_k=top_k, on_method_done=on_method)
        except RetrievalError as exc:
            raise SearchUnavailable('RETRIEVAL_UNAVAILABLE', 'All retrieval methods failed.') from exc
        except (RuntimeError, MemoryError) as exc:
            # e.g. "can't start new thread" when the host is out of commit memory
            logger.error('Retrieval could not run for %s: %s', query_id, exc)
            raise SearchUnavailable('RETRIEVAL_UNAVAILABLE', 'Retrieval is temporarily unavailable. Try again.') from exc
        methods = {}
        for method in METHODS:
            if method in hits.failed_methods:
                methods[method] = dict(status='unavailable', count=0)
            else:
                count = sum(r.retrieval_method == method for r in hits.results)
                methods[method] = dict(status='matched' if count else 'no_match', count=count)
        for row in hits.results:
            if row.chunk_id not in self.records or self.records[row.chunk_id]['document_id'] != row.document_id:
                raise SearchUnavailable('INVALID_EVIDENCE', 'Retrieved evidence failed integrity checks.')
        stage('ranking')
        ranked = self.ranker.rank(hits, evidence_metadata=self.records, query_context=query, patient_context=patient)
        bundle = ResultExporter().build_export_bundle(ranked)
        details = {d.ranking.chunk_id: d for d in ranked.ranked_details}
        items = []
        for item in bundle.results:
            detail = details[item.chunk_id]
            row = item.model_dump(mode='json')
            row.update(section=detail.section, doi=detail.doi, effective_weights=detail.effective_weights)
            items.append(row)
        if not items:
            state = 'empty'
        elif any(m['status'] == 'unavailable' for m in methods.values()):
            state = 'partial'
        else:
            state = 'completed'
        return dict(
            run_id=query_id, state=state, question=question,
            queries=dict(bm25=query.bm25_query.keywords, semantic=query.semantic_query,
                         graph=query.graph_query.model_dump(mode='json'),
                         graph_alignment=align_graph_query(query.graph_query)[1].as_dict()),
            patient_context=patient.model_dump(mode='json') if patient else None,
            methods=methods, total_results=len(items), results=items,
            duplicates_merged=ranked.exact_duplicates_merged,
            snapshot=dict(manifest_sha256=self.snapshot.manifest_sha256, chunks=self.snapshot.chunks),
            elapsed_ms=round((time.perf_counter() - started) * 1000),
            disclaimer=bundle.clinical_disclaimer,
            notice='Ranking scores indicate retrieval relevance only, not clinical correctness or suitability.',
        )
