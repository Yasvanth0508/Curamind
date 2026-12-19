"""Batch 3.5: functional test of HybridRetriever (BM25 + semantic + graph), read-only.

Reuses the validated Gemini outputs saved by Batch 3.4 (replayed offline through QueryProcessor),
so no Gemini request is made. Failure scenarios use test doubles; Supabase, Neo4j and the BM25
index are only read. Outputs go to results/test/hybrid_retrieval/.
Exit 0 = all executed scenarios passed, 1 = a scenario failed or setup was blocked.
"""
import json
import logging
import os
import statistics
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if not logging.getLogger('curamind').handlers:
    logging.getLogger('curamind').addHandler(logging.NullHandler())
if __name__ == '__main__':
    logging.disable(logging.CRITICAL)

from pydantic import ValidationError
from scripts import initialize_test_databases as schema
from scripts import populate_supabase_test_data as corpus
from scripts.populate_neo4j_test_graph import confirmed_target
from scripts.populate_pgvector_test_data import prepare_cache
from scripts.verify_test_infrastructure import check_project, test_environment
from src.contracts import (BM25Query, GeneratedQueryPayload, GraphQuery, HybridRetrievalOutput, RetrievalError,
                           RetrievalMethod, RetrievalResult)
from src.knowledge_base.database_loader import DatabaseLoader, PostgresConnectionManager
from src.knowledge_base.embedding_generator import EmbeddingGenerator
from src.knowledge_base.graph_builder import GraphBuilder, Neo4jConnectionManager
from src.query_processing.patient_aware_query_generator import PatientAwareQueryGenerator
from src.query_processing.query_processor import QueryProcessor, TemporaryQueryStore
from src.retrieval.bm25_retriever import BM25Retriever
from src.retrieval.graph_retriever import GraphRetriever
from src.retrieval.hybrid_retriever import HybridRetriever
from src.retrieval.semantic_retriever import SemanticRetriever

CONFIG = ROOT / 'config/retrieval.test.yaml'
REPORTS = ROOT / 'results/test/reports'
SAVED = ROOT / 'results/test/query_generation/generated_queries.json'
OUTPUT_DIR = ROOT / 'results/test/hybrid_retrieval'
METHODS = ('BM25', 'SEMANTIC', 'GRAPH')
PROFILE_INDEX = {'P1': 0, 'P2': 1, 'P3': 2, 'P4': 3}
REPEATS = 3


class Failure(Exception):
    pass


def check(condition, message):
    if not condition:
        raise Failure(message)


def write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix='.tmp')
    with os.fdopen(handle, 'w', encoding='utf-8', newline='\n') as stream:
        json.dump(payload, stream, indent=2, ensure_ascii=False)
        stream.write('\n')
    os.replace(temp, path)


class Timed:
    """Transparent proxy recording per-method latency; HybridRetriever uses .enabled and .retrieve()."""

    def __init__(self, inner):
        self.inner = inner
        self.enabled = getattr(inner, 'enabled', True)
        self.timings = []

    def retrieve(self, *args, **kwargs):
        started = time.perf_counter()
        try:
            return self.inner.retrieve(*args, **kwargs)
        finally:
            self.timings.append((time.perf_counter() - started) * 1000)


class EmptyDouble:
    enabled = True

    def retrieve(self, *args, **kwargs):
        return []


class FailingDouble:
    enabled = True

    def __init__(self, label):
        self.label = label

    def retrieve(self, *args, **kwargs):
        raise RetrievalError(f'Simulated {self.label} outage (test double)')


def replay_json(record):
    """Rebuild the Batch 3.4 Gemini response from the sanitized saved output (no API call)."""
    return json.dumps({
        'clinical_intent': record['clinical_intent'],
        'selected_patient_attributes': [{'category': c, 'key': k, 'value': str(v)}
                                        for c, entries in record['selected_patient_attributes'].items()
                                        for k, v in entries.items()],
        'bm25_keywords': record['bm25_keywords'],
        'semantic_query': record['semantic_query'],
        'graph_query': {'entities': record['graph_query']['entities'],
                        'relationships': record['graph_query']['relationships'],
                        'parameters': [{'key': k, 'value': str(v)} for k, v in record['graph_query']['parameters'].items()]},
    })


def summarize(output, timers, valid_ids, expected_methods=None):
    HybridRetrievalOutput.model_validate(output.model_dump())
    by_method = {m: [r for r in output.results if r.retrieval_method == m] for m in METHODS}
    issues = []
    for method, hits in by_method.items():
        ids = [r.chunk_id for r in hits]
        if len(ids) != len(set(ids)):
            issues.append(f'{method}: duplicate chunk IDs within method')
        if [r.retrieval_rank for r in hits] != list(range(1, len(hits) + 1)):
            issues.append(f'{method}: ranks not consecutive')
        for r in hits:
            RetrievalResult.model_validate(r.model_dump())
            if r.query_id != output.query_id:
                issues.append(f'{method}: query ID mismatch')
            if r.retrieval_score is None or not 0 <= r.retrieval_score <= 1:
                issues.append(f'{method}: invalid score for {r.chunk_id}')
    sets = {m: {r.chunk_id for r in hits} for m, hits in by_method.items()}
    unknown = sorted(set().union(*sets.values()) - valid_ids)
    if unknown:
        issues.append(f'unknown chunk IDs: {unknown}')
    if set(output.method_latency_ms) != {str(m) for m in output.succeeded_methods} | set(output.failed_methods):
        issues.append('method_latency_ms does not cover every executed method')
    succeeded = [str(m) for m in output.succeeded_methods]
    return {
        'query_id': output.query_id,
        'method_status': {m: ('failed' if m in output.failed_methods else 'ok' if m in succeeded else 'not run') for m in METHODS},
        'counts': {m: len(by_method[m]) for m in METHODS},
        'total_results': len(output.results),
        'unique_chunks': len(set().union(*sets.values())),
        'overlap': {
            'BM25&SEMANTIC': len(sets['BM25'] & sets['SEMANTIC']), 'BM25&GRAPH': len(sets['BM25'] & sets['GRAPH']),
            'SEMANTIC&GRAPH': len(sets['SEMANTIC'] & sets['GRAPH']), 'ALL_THREE': len(sets['BM25'] & sets['SEMANTIC'] & sets['GRAPH'])},
        'unknown_chunk_ids': unknown,
        'latency_ms': {m: round(t.timings[-1], 1) if t.timings else None for m, t in timers.items()},
        'failed_methods': dict(output.failed_methods), 'warnings': list(output.warnings),
        'partial_failure': output.is_partial_failure, 'contract_valid': True, 'issues': issues,
        'output_method_latency_ms': dict(output.method_latency_ms),
        'results': [{'method': str(r.retrieval_method), 'chunk_id': r.chunk_id, 'rank': r.retrieval_rank,
                     'score': r.retrieval_score} for r in output.results],
    }


def build_hybrid(bm25, semantic, graph):
    timers = {'BM25': Timed(bm25), 'SEMANTIC': Timed(semantic), 'GRAPH': Timed(graph)}
    hybrid = HybridRetriever(retrieval_config_path=CONFIG, bm25_retriever=timers['BM25'],
                             semantic_retriever=timers['SEMANTIC'], graph_retriever=timers['GRAPH'])
    return hybrid, timers


def run(hybrid, timers, payload, valid_ids, **kwargs):
    started = time.perf_counter()
    output = hybrid.retrieve(payload, **kwargs)
    total = (time.perf_counter() - started) * 1000
    item = summarize(output, timers, valid_ids)
    item['hybrid_latency_ms'] = round(total, 1)
    return output, item


def payload(qid, keywords, semantic, entities, relationships):
    return GeneratedQueryPayload(query_id=qid, bm25_query=BM25Query(keywords=keywords), semantic_query=semantic,
                                 graph_query=GraphQuery(entities=entities, relationships=relationships))


def main():
    summary = {'stage': 'prerequisites'}
    scenarios = []

    def record(name, kind, passed, detail, data=None):
        scenarios.append({'scenario': name, 'type': kind, 'status': 'PASS' if passed else 'FAIL', 'detail': detail, **(data or {})})

    try:
        markers = {'batch_2_5_consistency_report.md': 'ALL KNOWLEDGE BASES CONSISTENT',
                   'batch_3_1_bm25_retrieval_report.md': 'BM25 RETRIEVAL PASSED',
                   'batch_3_2_semantic_retrieval_report.md': 'SEMANTIC RETRIEVAL PASSED',
                   'batch_3_3_graph_retrieval_report.md': 'GRAPH RETRIEVAL PASSED',
                   'batch_3_4_gemini_query_generation_report.md': 'QUERY GENERATION PASSED'}
        for name, marker in markers.items():
            check(marker in (REPORTS / name).read_text(encoding='utf-8'), f'Prerequisite not passed: {name}')
        summary['prerequisites'] = 'all five prerequisite reports passed (two with minor issues)'
        env = test_environment()
        settings = schema.load_yaml_config(ROOT / 'config/settings.yaml')
        pg = schema.pg_target(env)
        summary['supabase_project'] = check_project(env)
        source = {}
        _, expected = corpus.load_corpus(source)
        with closing(PostgresConnectionManager(pg)) as manager:
            with manager.get_connection() as conn, conn.cursor() as cur:
                cur.execute('SET TRANSACTION READ ONLY')
                corpus.verify_target(conn, cur, pg)
                cur.execute('SELECT chunk_id FROM public.evidence_chunks')
                valid_ids = {row[0] for row in cur.fetchall()}
        check(valid_ids == set(expected['evidence_chunks']), 'Supabase evidence differs from the synthetic dataset')
        summary['stage'] = 'retrievers'
        prepare_cache()
        bm25 = BM25Retriever(retrieval_config_path=CONFIG)
        semantic = SemanticRetriever(retrieval_config_path=CONFIG, embedding_generator=EmbeddingGenerator(),
                                     database_loader=DatabaseLoader(connection_manager=PostgresConnectionManager(pg)))
        graph = GraphRetriever(retrieval_config_path=CONFIG,
                               graph_builder=GraphBuilder(connection_manager=Neo4jConnectionManager(confirmed_target(env, settings))))
        semantic.embedding_generator.generate_embedding('warm-up')
        bm25._load_bundle()
        patients = json.loads((ROOT / 'data/test/synthetic_patients.json').read_text(encoding='utf-8'))
        saved = [r for r in json.loads(SAVED.read_text(encoding='utf-8')) if r['status'] == 'valid']
        check(saved, 'No validated Batch 3.4 query outputs to reuse')
        summary['reused_queries'] = [r['test_id'] for r in saved]

        # S1: normal hybrid retrieval with the replayed Gemini outputs, inside QueryProcessor sessions.
        summary['stage'] = 'S1 normal'
        temp_dir = tempfile.TemporaryDirectory(prefix='curamind_hybrid_')
        store = TemporaryQueryStore('file', Path(temp_dir.name))
        normal = []
        for rec in saved:
            hybrid, timers = build_hybrid(bm25, semantic, graph)
            caller = (lambda text: (lambda system, prompt: text))(replay_json(rec))
            processor = QueryProcessor(generator=PatientAwareQueryGenerator(llm_caller=caller), temp_store=store)
            patient = patients[PROFILE_INDEX[rec['patient_profile'].split()[0]]]
            qid = rec['test_id'].replace('QG', 'HY')
            with processor.retrieval_session(rec['original_query'], patient, query_id=qid) as (_, generated):
                stored = store.exists(qid)
                output, item = run(hybrid, timers, generated, valid_ids)
            item.update(source_query_id=rec['source_query_id'], patient_profile=rec['patient_profile'],
                        temp_file_stored=stored, temp_file_removed=not store.exists(qid))
            normal.append(item)
            # Method-specific scores preserved: compare with direct retriever calls on the same payload.
            direct = {'BM25': bm25.retrieve(qid, generated.bm25_query), 'SEMANTIC': semantic.retrieve(qid, generated.semantic_query),
                      'GRAPH': graph.retrieve(qid, generated.graph_query)}
            preserved = all([(r.chunk_id, r.retrieval_rank, r.retrieval_score) for r in direct[m]] ==
                            [(r['chunk_id'], r['rank'], r['score']) for r in item['results'] if r['method'] == m] for m in METHODS)
            ok = (not item['issues'] and stored and item['temp_file_removed'] and preserved
                  and all(item['counts'][m] > 0 for m in METHODS) and not item['failed_methods'])
            item['scores_match_direct_calls'] = preserved
            record(f'S1 normal hybrid · {qid}', 'live', ok, f"counts {item['counts']}, unique {item['unique_chunks']}", item)

        # Controlled single-method scenarios (live retrievers + test doubles where a real empty is impossible).
        summary['stage'] = 'single-method scenarios'
        cad = [{'name': 'Coronary Artery Disease', 'type': 'Disease'}]
        unknown_entity = [{'name': 'Kawasaki Disease', 'type': 'Disease'}]
        cases = [
            ('S2 BM25 only (graph has no DIAGNOSED_BY edges; semantic double returns none)', 'live + double',
             (bm25, EmptyDouble(), graph), payload('HY_S2', ['coronary angiography', 'ECG'], 'diagnostic imaging', cad, ['DIAGNOSED_BY']),
             {'BM25': True, 'SEMANTIC': False, 'GRAPH': False}),
            ('S3 semantic only (unknown BM25 terms; unknown graph entity)', 'live',
             (bm25, semantic, graph), payload('HY_S3', ['zygomorphic', 'xenolith'], 'Heavy pressure in the chest when walking uphill.', unknown_entity, ['HAS_SYMPTOM']),
             {'BM25': False, 'SEMANTIC': True, 'GRAPH': False}),
            ('S4 graph only (unknown BM25 terms; semantic double returns none)', 'live + double',
             (bm25, EmptyDouble(), graph), payload('HY_S4', ['zygomorphic'], 'unused', cad, ['HAS_SYMPTOM']),
             {'BM25': False, 'SEMANTIC': False, 'GRAPH': True}),
            ('S5 all methods return none', 'live + double',
             (bm25, EmptyDouble(), graph), payload('HY_S5', ['zygomorphic'], 'unused', unknown_entity, ['HAS_SYMPTOM']),
             {'BM25': False, 'SEMANTIC': False, 'GRAPH': False}),
        ]
        for name, kind, parts, query, expect in cases:
            hybrid, timers = build_hybrid(*parts)
            output, item = run(hybrid, timers, query, valid_ids)
            ok = (not item['issues'] and not item['failed_methods'] and len(output.succeeded_methods) == 3
                  and all((item['counts'][m] > 0) == expect[m] for m in METHODS)
                  and all(f'{m} retrieval returned 0 results.' in item['warnings'] for m in METHODS if not expect[m]))
            record(name, kind, ok, f"counts {item['counts']}; warnings {len(item['warnings'])}", item)

        # S6: one method fails, others keep their results (partial failure).
        summary['stage'] = 'failure scenarios'
        base = payload('HY_S6', ['coronary artery disease', 'smoking'], 'Smoking as a coronary risk factor.', cad, ['ASSOCIATED_WITH'])
        for failing in METHODS:
            parts = [bm25, semantic, graph]
            parts[METHODS.index(failing)] = FailingDouble(failing)
            hybrid, timers = build_hybrid(*parts)
            output, item = run(hybrid, timers, base, valid_ids)
            others = [m for m in METHODS if m != failing]
            ok = (output.is_partial_failure and list(output.failed_methods) == [failing]
                  and all(item['counts'][m] > 0 for m in others) and item['counts'][failing] == 0 and not item['issues'])
            record(f'S6 {failing} fails, others succeed', 'live + double', ok,
                   f"failed {list(output.failed_methods)}; kept counts {item['counts']}", item)

        # S7: all methods fail.
        hybrid, timers = build_hybrid(FailingDouble('BM25'), FailingDouble('SEMANTIC'), FailingDouble('GRAPH'))
        try:
            hybrid.retrieve(base)
            raised = False
        except RetrievalError:
            raised = True
        soft = hybrid.retrieve(base, fail_on_all_failed=False)
        HybridRetrievalOutput.model_validate(soft.model_dump())
        record('S7 all methods fail', 'double', raised and not soft.results and set(soft.failed_methods) == set(METHODS),
               f'raised RetrievalError: {raised}; with fail_on_all_failed=False returned {len(soft.results)} results and 3 failures')

        # S8: invalid or incomplete input.
        hybrid, _ = build_hybrid(bm25, semantic, graph)
        invalid = []
        for label, value in [('None', None), ('dict', {'query_id': 'X'}), ('string', 'chest pain')]:
            try:
                hybrid.retrieve(value)
                invalid.append(f'{label}: accepted')
            except RetrievalError:
                invalid.append(f'{label}: RetrievalError')
        for label, kwargs in [('empty keywords', {'bm25_query': {'keywords': []}}), ('blank semantic query', {'semantic_query': '  '}),
                              ('Cypher in graph parameters', {'graph_query': {'entities': cad, 'parameters': {'q': 'MATCH (n) DELETE n'}}})]:
            fields = {'query_id': 'HY_S8', 'bm25_query': {'keywords': ['x']}, 'semantic_query': 'x', 'graph_query': {'entities': cad}}
            fields.update(kwargs)
            try:
                GeneratedQueryPayload.model_validate(fields)
                invalid.append(f'{label}: accepted')
            except ValidationError:
                invalid.append(f'{label}: rejected by contract')
        try:
            hybrid.retrieve(payload('HY_S8', ['aspirin'], 'aspirin', cad, ['TREATED_BY']), top_k=0)
            invalid.append('top_k=0: accepted')
        except RetrievalError:
            invalid.append('top_k=0: RetrievalError')
        try:
            hybrid.retrieve(payload('HY_S8', ['aspirin'], 'aspirin', cad, ['TREATED_BY']), top_k=0, fail_on_all_failed=False)
            invalid.append('top_k=0 with fail_on_all_failed=False: accepted')
        except RetrievalError:
            invalid.append('top_k=0 with fail_on_all_failed=False: RetrievalError before any method ran')
        record('S8 invalid or incomplete input', 'live', not any('accepted' in r for r in invalid), '; '.join(invalid))

        # S8b: unexpected (non-CuraMind) exceptions propagate instead of being recorded as method failures.
        class BuggyDouble:
            enabled = True

            def retrieve(self, *args, **kwargs):
                raise KeyError('simulated programming error')

        buggy, _ = build_hybrid(bm25, BuggyDouble(), graph)
        try:
            buggy.retrieve(payload('HY_S8B', ['aspirin'], 'aspirin', cad, ['TREATED_BY']))
            propagated = False
        except KeyError:
            propagated = True
        record('S8b unexpected exception propagates', 'live + double', propagated,
               f'KeyError propagated to caller: {propagated}')

        # S9: repeated execution consistency.
        hybrid, timers = build_hybrid(bm25, semantic, graph)
        first = saved[0]
        replay_payload = None
        caller = (lambda text: (lambda system, prompt: text))(replay_json(first))
        processor = QueryProcessor(generator=PatientAwareQueryGenerator(llm_caller=caller), temp_store=store)
        with processor.retrieval_session(first['original_query'], patients[PROFILE_INDEX[first['patient_profile'].split()[0]]],
                                         query_id='HY_REPEAT') as (_, replay_payload):
            runs = [run(hybrid, timers, replay_payload, valid_ids) for _ in range(REPEATS)]
        signatures = [[(r['method'], r['chunk_id'], r['rank'], r['score']) for r in item['results']] for _, item in runs]
        latencies = [item['hybrid_latency_ms'] for _, item in runs]
        record(f'S9 repeated execution ({REPEATS} runs)', 'live', all(s == signatures[0] for s in signatures),
               f'identical results across runs; hybrid latency {latencies} ms')

        # S10: temporary-query cleanup when retrieval raises inside the session.
        failing_hybrid, _ = build_hybrid(FailingDouble('BM25'), FailingDouble('SEMANTIC'), FailingDouble('GRAPH'))
        caller = (lambda text: (lambda system, prompt: text))(replay_json(first))
        processor = QueryProcessor(generator=PatientAwareQueryGenerator(llm_caller=caller), temp_store=store)
        stored = False
        try:
            with processor.retrieval_session(first['original_query'], None, query_id='HY_EXCEPTION') as (_, p):
                stored = store.exists('HY_EXCEPTION')
                failing_hybrid.retrieve(p)
        except RetrievalError:
            pass
        leftovers = sorted(x.name for x in Path(temp_dir.name).glob('*.json'))
        record('S10 temporary query cleanup after a retrieval exception', 'live + double',
               stored and not store.exists('HY_EXCEPTION') and not leftovers,
               f'stored during session: {stored}; files left in temp store: {leftovers}')
        temp_dir.cleanup()

        passed = sum(s['status'] == 'PASS' for s in scenarios)
        hy_latency = [s['hybrid_latency_ms'] for s in scenarios if 'hybrid_latency_ms' in s]
        method_latency = {m: [s['latency_ms'][m] for s in scenarios if s.get('latency_ms', {}).get(m) is not None
                              and s.get('method_status', {}).get(m) == 'ok'] for m in METHODS}
        summary.update(
            stage='complete', scenarios_total=len(scenarios), scenarios_passed=passed,
            scenarios_failed=len(scenarios) - passed, scenarios_skipped=0, gemini_requests=0,
            unknown_chunk_ids=sorted({c for s in scenarios for c in s.get('unknown_chunk_ids', [])}),
            mean_hybrid_latency_ms=round(statistics.fmean(hy_latency), 1) if hy_latency else None,
            mean_method_latency_ms={m: round(statistics.fmean(v), 1) if v else None for m, v in method_latency.items()},
            database_writes=0,
        )
        summary['passed'] = summary['scenarios_failed'] == 0
        write_json(OUTPUT_DIR / 'scenarios.json', scenarios)
        write_json(OUTPUT_DIR / 'summary.json', summary)
        print(json.dumps(summary, indent=2))
        return 0 if summary['passed'] else 1
    except Exception as exc:
        summary['error'] = str(exc) if isinstance(exc, (Failure, corpus.Stop)) else type(exc).__name__
        if scenarios:
            write_json(OUTPUT_DIR / 'scenarios.json', scenarios)
        print(json.dumps(summary, indent=2))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
