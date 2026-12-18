"""Batch 3.2: independent functional test of SemanticRetriever against Supabase pgvector.

Read-only for stored data. No corpus re-embedding, Gemini, BM25, graph, hybrid or ranking.
Writes outputs to results/test/semantic/. Exit 0 = all checks passed, 1 = a check failed.
"""
import dataclasses
import json
import logging
import math
import os
import statistics
import sys
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if not logging.getLogger('curamind').handlers:
    logging.getLogger('curamind').addHandler(logging.NullHandler())
if __name__ == '__main__':
    logging.disable(logging.CRITICAL)

from scripts import initialize_test_databases as schema
from scripts import populate_supabase_test_data as corpus
from scripts.populate_pgvector_test_data import MODEL, prepare_cache
from scripts.verify_test_infrastructure import check_project, test_environment
from src.contracts import ConfigurationError, RetrievalError, RetrievalMethod, RetrievalResult
from src.knowledge_base.database_loader import DatabaseLoader, PostgresConnectionManager
from src.knowledge_base.embedding_generator import EmbeddingGenerator
from src.retrieval.semantic_retriever import SemanticRetriever

OUTPUT_DIR = ROOT / 'results/test/semantic'
REPORTS = ROOT / 'results/test/reports'
RETRIEVAL_CONFIG = ROOT / 'config/retrieval.yaml'
MARKER = '[SYNTHETIC TEST DATA – NOT CLINICAL EVIDENCE]'
REPEATS = 5
# Natural-language queries written from each synthetic query's intent, deliberately avoiding
# the evidence wording. Relevance labels were assigned manually by reading every chunk for the
# stated concept before execution (see the report for the rationale).
SCENARIOS = [
    ('SEM_T1', 1, 'CAD-related clinical concept',
     'What do the records say about a stable, long-term coronary heart condition?',
     'Names chronic coronary syndrome(s)',
     ['CAD_DOC_001_CHUNK_002', 'CAD_DOC_001_CHUNK_003', 'CAD_DOC_002_CHUNK_002', 'CAD_DOC_008_CHUNK_001']),
    ('SEM_T2', 2, 'Symptom in different wording',
     'Someone feels heavy pressure in the middle of the chest when walking uphill, and it eases after resting.',
     'Describes exertional chest discomfort in any wording',
     ['CAD_DOC_001_CHUNK_001', 'CAD_DOC_001_CHUNK_003', 'CAD_DOC_002_CHUNK_001', 'CAD_DOC_002_CHUNK_002',
      'CAD_DOC_007_CHUNK_001', 'CAD_DOC_007_CHUNK_002']),
    ('SEM_T3', 4, 'Medication concept',
     'Which blood-thinning tablets that stop platelets from clumping were given?',
     'Mentions antiplatelet medication or therapy',
     ['CAD_DOC_004_CHUNK_001', 'CAD_DOC_004_CHUNK_002', 'CAD_DOC_004_CHUNK_003', 'CAD_DOC_010_CHUNK_001']),
    ('SEM_T4', 5, 'Risk-factor concept',
     'Does tobacco use or heart disease running in the family raise coronary risk?',
     'Links coronary disease to tobacco use or family history',
     ['CAD_DOC_003_CHUNK_001', 'CAD_DOC_003_CHUNK_002', 'CAD_DOC_009_CHUNK_001']),
    ('SEM_T5', 6, 'Diagnostic and investigation concept',
     'Which heart tracings or imaging investigations were used to examine the coronary vessels?',
     'Describes an ECG, electrocardiogram or coronary angiography investigation',
     ['CAD_DOC_001_CHUNK_002', 'CAD_DOC_006_CHUNK_001', 'CAD_DOC_007_CHUNK_002']),
    ('SEM_T6', 4, 'Treatment and intervention concept',
     'Procedures that restore blood flow to the heart, such as stents or bypass surgery.',
     'Describes a revascularization procedure (catheter-based or surgical)',
     ['CAD_DOC_005_CHUNK_001', 'CAD_DOC_005_CHUNK_002', 'CAD_DOC_005_CHUNK_003', 'CAD_DOC_006_CHUNK_002']),
    ('SEM_T7', 7, 'Multiple clinical concepts',
     'A smoker who also has high blood pressure and diabetes: what coronary risk history is recorded?',
     'Records smoking, hypertension or diabetes history',
     ['CAD_DOC_003_CHUNK_001', 'CAD_DOC_003_CHUNK_003', 'CAD_DOC_009_CHUNK_001', 'CAD_DOC_009_CHUNK_002']),
    ('SEM_T8', None, 'No meaningful semantic match',
     'Instructions for repotting tropical houseplants and pruning roses in early spring.',
     'No chunk is about gardening', []),
]


class Failure(Exception):
    pass


def check(condition, message):
    if not condition:
        raise Failure(message)


def write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix='.tmp')
    with os.fdopen(handle, 'w', encoding='utf-8', newline='\n') as stream:
        json.dump(payload, stream, indent=2)
        stream.write('\n')
    os.replace(temp, path)


def read_only_snapshot(config, expected_ids):
    """Fetch stored vectors and evidence for independent verification (no writes)."""
    with closing(PostgresConnectionManager(config)) as manager:
        with manager.get_connection() as conn, conn.cursor() as cur:
            cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            corpus.verify_target(conn, cur, config)
            cur.execute('SET LOCAL search_path = public, extensions')
            cur.execute("SELECT extversion FROM pg_extension WHERE extname='vector'")
            version = cur.fetchone()
            cur.execute("""SELECT atttypmod FROM pg_attribute WHERE attrelid='public.chunk_embeddings'::regclass
                           AND attname='embedding' AND NOT attisdropped""")
            column = cur.fetchone()
            cur.execute('SELECT chunk_id, embedding::text FROM public.chunk_embeddings')
            vectors = {key: np.array(json.loads(raw)) for key, raw in cur.fetchall()}
            loader = DatabaseLoader(connection_manager=corpus.TransactionConnection(conn))
            rows = {row['chunk_id']: row for row in loader.get_chunks_by_ids(sorted(expected_ids))}
    return (version[0] if version else None), (column[0] if column else None), vectors, rows


def run_query(retriever, generator, scenario, vectors, rows, fixture):
    qid, source, label, text, rule, relevant = scenario
    started = time.perf_counter()
    query_vector = generator.generate_embedding(text)
    embed_ms = (time.perf_counter() - started) * 1000
    vector = np.array(query_vector)
    check(len(query_vector) == generator.config.dimension, f'{qid}: query dimension mismatch')
    check(bool(np.all(np.isfinite(vector))) and abs(np.linalg.norm(vector) - 1) < 1e-5, f'{qid}: invalid query vector')
    timings, outputs = [], []
    for _ in range(REPEATS):
        started = time.perf_counter()
        outputs.append(retriever.retrieve(qid, text))
        timings.append((time.perf_counter() - started) * 1000)
    results = outputs[0]
    check(all([r.chunk_id for r in o] == [r.chunk_id for r in results] for o in outputs), f'{qid}: unstable results')
    check(len(results) <= retriever.top_k, f'{qid}: top-K exceeded')
    ids = [r.chunk_id for r in results]
    check(len(ids) == len(set(ids)), f'{qid}: duplicate chunk IDs')
    check([r.retrieval_rank for r in results] == list(range(1, len(results) + 1)), f'{qid}: invalid ranks')
    # Independent cosine similarity from stored vectors: verifies the operator is distance
    # converted to similarity (1 - distance) and that ordering and top-K selection are correct.
    sims = {key: float(vec @ vector / (np.linalg.norm(vec) * np.linalg.norm(vector))) for key, vec in vectors.items()}
    eligible = sorted((k for k, s in sims.items() if s >= retriever.min_similarity), key=lambda k: -sims[k])
    check(len(results) == min(retriever.top_k, len(eligible)), f'{qid}: unexpected result count')
    kth = sims[ids[-1]] if ids else None
    check(all(sims[k] <= kth + 1e-6 for k in eligible if k not in ids) if ids else not eligible,
          f'{qid}: a higher-similarity chunk was omitted')
    scores = [r.retrieval_score for r in results]
    check(all(a >= b - 1e-6 for a, b in zip(scores, scores[1:])), f'{qid}: scores not descending')
    out_rows = []
    for result in results:
        RetrievalResult.model_validate(result.model_dump())
        check(result.query_id == qid and result.retrieval_method == RetrievalMethod.SEMANTIC.value,
              f'{qid}: wrong query ID or method')
        check(0 <= result.retrieval_score <= 1 and abs(result.retrieval_score - sims[result.chunk_id]) < 1e-5,
              f'{qid}: score is not cosine similarity')
        row = rows.get(result.chunk_id)
        check(row is not None and row['content'] == fixture[result.chunk_id]
              and row['document_id'] == result.document_id, f'{qid}: unresolved or mismatched evidence')
        out_rows.append({'rank': result.retrieval_rank, 'chunk_id': result.chunk_id,
                         'document_id': result.document_id, 'similarity': result.retrieval_score,
                         'cosine_distance': round(1 - result.retrieval_score, 6),
                         'labelled_relevant': result.chunk_id in relevant,
                         'excerpt': row['content'].removeprefix(MARKER).strip()[:150]})
    metrics = None
    if relevant:
        hits = [r['labelled_relevant'] for r in out_rows]
        first = next((i + 1 for i, hit in enumerate(hits) if hit), None)
        metrics = {'precision_at_5': sum(hits[:5]) / 5, 'precision_at_10': sum(hits[:10]) / 10,
                   'recall_at_10': sum(hits[:10]) / len(relevant), 'reciprocal_rank': 1 / first if first else 0.0}
    relevant_sims = [sims[k] for k in relevant]
    return {
        'query_id': qid, 'source_query_id': source, 'scenario': label, 'query': text,
        'relevance_rule': rule, 'relevant_chunk_ids': relevant, 'results': out_rows, 'returned': len(out_rows),
        'query_embedding_dimension': len(query_vector), 'query_embedding_ms': round(embed_ms, 2),
        'median_retrieve_ms': round(statistics.median(timings), 2), 'mean_retrieve_ms': round(statistics.fmean(timings), 2),
        'top_similarity': out_rows[0]['similarity'] if out_rows else None,
        'max_relevant_similarity': round(max(relevant_sims), 6) if relevant_sims else None, 'metrics': metrics,
    }


def expect(name, action, errors=(RetrievalError,), simulated=False):
    try:
        outcome = action()
    except errors as exc:
        return {'case': name, 'passed': True, 'simulated': simulated,
                'behaviour': f'{type(exc).__name__}: {str(exc)[:150]}'}
    except Exception as exc:
        return {'case': name, 'passed': False, 'simulated': simulated, 'behaviour': f'Unexpected {type(exc).__name__}'}
    return {'case': name, 'passed': False, 'simulated': simulated, 'behaviour': f'No error; returned {outcome!r}'[:180]}


class ScopedManager(PostgresConnectionManager):
    """Runs session-local statements in a transaction that is always rolled back."""

    def __init__(self, config, statements):
        super().__init__(config)
        self.statements = statements

    @contextmanager
    def get_connection(self):
        with super().get_connection() as conn:
            with conn.cursor() as cur:
                for statement in self.statements:
                    cur.execute(statement)
            yield conn
            conn.rollback()


class StubRowsLoader(DatabaseLoader):
    def __init__(self, rows, **kwargs):
        super().__init__(**kwargs)
        self.rows = rows
        self.calls = []

    def similarity_search(self, query_embedding, top_k=10, min_similarity=0.0, ef_search=None):
        self.calls.append({'top_k': top_k, 'min_similarity': min_similarity, 'ef_search': ef_search})
        return self.rows


def ef_search_cases(config, generator, retriever):
    """Live check that hnsw.ef_search is applied to the search transaction only."""
    cases = []
    recorder = StubRowsLoader([], connection_manager=PostgresConnectionManager(config))
    SemanticRetriever(retrieval_config_path=RETRIEVAL_CONFIG, embedding_generator=generator,
                      database_loader=recorder).retrieve('EDGE', 'chest pain')
    cases.append({'case': 'Retriever passes configured ef_search', 'simulated': True,
                  'passed': retriever.ef_search == 64 and recorder.calls[-1]['ef_search'] == 64,
                  'behaviour': f"Configured {retriever.ef_search}; loader received {recorder.calls[-1]['ef_search']}"})
    vector = generator.generate_embedding('chest pain')
    with closing(PostgresConnectionManager(config)) as manager:
        with manager.get_connection() as conn, conn.cursor() as cur:
            cur.execute('SET TRANSACTION READ ONLY')
            corpus.verify_target(conn, cur, config)
            cur.execute("SELECT current_setting('hnsw.ef_search', true)")
            before = cur.fetchone()[0]
            loader = DatabaseLoader(connection_manager=corpus.TransactionConnection(conn))
            rows = loader.similarity_search(vector, top_k=5, ef_search=64)
            cur.execute("SELECT current_setting('hnsw.ef_search', true)")
            during = cur.fetchone()[0]
        with manager.get_connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT current_setting('hnsw.ef_search', true)")
            after = cur.fetchone()[0]
    cases.append({'case': 'ef_search applied in Supabase, transaction-scoped', 'simulated': False,
                  'passed': during == '64' and after != '64' and len(rows) == 5,
                  'behaviour': f'Before {before}, during search {during}, next transaction {after}; {len(rows)} rows'})
    with tempfile.TemporaryDirectory() as folder:
        bad = Path(folder) / 'retrieval.yaml'
        bad.write_text(RETRIEVAL_CONFIG.read_text(encoding='utf-8').replace('ef_search: 64', 'ef_search: 0'),
                       encoding='utf-8')
        cases.append(expect('Invalid ef_search configuration (0)', lambda: SemanticRetriever(
            retrieval_config_path=bad, embedding_generator=generator, database_loader=retriever.database_loader),
            errors=(ConfigurationError,)))
    cases.append(expect('Invalid ef_search argument (-1)', lambda: retriever.database_loader.similarity_search(
        vector, top_k=5, ef_search=-1), errors=(ValueError,)))
    return cases


def edge_cases(config, generator, retriever, valid_ids):
    base = generator.config
    unit = [1 / math.sqrt(base.dimension)] * base.dimension
    stub = EmbeddingGenerator(config=base, encoder=lambda texts: [unit for _ in texts])

    def with_loader(loader, gen=stub, cfg=RETRIEVAL_CONFIG):
        return SemanticRetriever(retrieval_config_path=cfg, embedding_generator=gen, database_loader=loader)

    live_loader = retriever.database_loader
    cases = [
        expect('Empty query', lambda: retriever.retrieve('EDGE', '')),
        expect('Whitespace-only query', lambda: retriever.retrieve('EDGE', '  \n\t ')),
        expect('Non-string query', lambda: retriever.retrieve('EDGE', None)),
        expect('top_k = 0', lambda: retriever.retrieve('EDGE', 'chest pain', top_k=0)),
        expect('top_k = -2', lambda: retriever.retrieve('EDGE', 'chest pain', top_k=-2)),
    ]
    three = retriever.retrieve('EDGE', 'chest pain', top_k=3)
    cases.append({'case': 'top_k = 3', 'passed': len(three) == 3, 'simulated': False,
                  'behaviour': f'Returned {len(three)} results'})
    many = retriever.retrieve('EDGE', 'chest pain', top_k=50)
    cases.append({'case': 'top_k larger than corpus', 'passed': len(many) == len(valid_ids), 'simulated': False,
                  'behaviour': f'Returned all {len(many)} stored chunks'})
    missing = EmbeddingGenerator(config=base.model_copy(update={'model_name': 'curamind-test/nonexistent-model'}))
    cases.append(expect('Missing embedding model', lambda: with_loader(live_loader, missing).retrieve('EDGE', 'chest pain')))
    short = EmbeddingGenerator(config=base, encoder=lambda texts: [[0.1] * 512 for _ in texts])
    cases.append(expect('Query dimension mismatch (512 vs 768)', lambda: with_loader(live_loader, short).retrieve('EDGE', 'x')))
    nan = EmbeddingGenerator(config=base, encoder=lambda texts: [[float('nan')] * base.dimension for _ in texts])
    cases.append(expect('NaN embedding values', lambda: with_loader(live_loader, nan).retrieve('EDGE', 'x')))
    inf = EmbeddingGenerator(config=base, encoder=lambda texts: [[float('inf')] + unit[1:] for _ in texts])
    cases.append(expect('Infinite embedding value', lambda: with_loader(live_loader, inf).retrieve('EDGE', 'x')))
    offline = dataclasses.replace(config, host='127.0.0.1', port=1, dsn=None, user='invalid', password='invalid',
                                  sslmode='disable', connect_timeout=3)
    cases.append(expect('Supabase connection failure', lambda: with_loader(
        DatabaseLoader(connection_manager=PostgresConnectionManager(offline))).retrieve('EDGE', 'x')))
    cases.append(expect('pgvector schema objects not visible', lambda: with_loader(DatabaseLoader(
        connection_manager=ScopedManager(config, ['SET LOCAL search_path TO pg_catalog']))).retrieve('EDGE', 'x')))
    cases.append(expect('Vector column missing (temp table shadow, rolled back)', lambda: with_loader(DatabaseLoader(
        connection_manager=ScopedManager(config, ['CREATE TEMP TABLE chunk_embeddings (chunk_id varchar(80)) ON COMMIT DROP']))
    ).retrieve('EDGE', 'x')))
    with tempfile.TemporaryDirectory() as folder:
        strict = Path(folder) / 'retrieval.yaml'
        strict.write_text(RETRIEVAL_CONFIG.read_text(encoding='utf-8').replace(
            'min_similarity: 0.0', 'min_similarity: 0.999'), encoding='utf-8')
        empty = SemanticRetriever(retrieval_config_path=strict, embedding_generator=generator,
                                  database_loader=live_loader).retrieve('EDGE', 'chest pain')
    cases.append({'case': 'Empty result (min_similarity 0.999)', 'passed': empty == [], 'simulated': False,
                  'behaviour': f'Returned {len(empty)} results without error'})
    unknown = with_loader(StubRowsLoader([{'chunk_id': 'CAD_DOC_999_CHUNK_001', 'document_id': 'CAD_DOC_999',
                                           'similarity': 0.9}], connection_manager=PostgresConnectionManager(config))
                          ).retrieve('EDGE', 'x')
    cases.append({'case': 'Unknown chunk reference (stubbed row) detected', 'simulated': True,
                  'passed': [r.chunk_id for r in unknown] == ['CAD_DOC_999_CHUNK_001'] and 'CAD_DOC_999_CHUNK_001' not in valid_ids,
                  'behaviour': 'Retriever passes rows through; Supabase cross-check flags the ID as unresolved'})
    cases.append(expect('Malformed chunk ID (stubbed row)', lambda: with_loader(StubRowsLoader(
        [{'chunk_id': 'BAD_ID', 'document_id': None, 'similarity': 0.9}], connection_manager=PostgresConnectionManager(config))
    ).retrieve('EDGE', 'x'), simulated=True))
    cases.append(expect('Row missing chunk_id (stubbed row)', lambda: with_loader(StubRowsLoader(
        [{'document_id': 'CAD_DOC_001', 'similarity': 0.9}], connection_manager=PostgresConnectionManager(config))
    ).retrieve('EDGE', 'x'), simulated=True))
    return cases + ef_search_cases(config, generator, retriever)


def main():
    summary = {'stage': 'preflight'}
    try:
        check('**ALL KNOWLEDGE BASES CONSISTENT**' in (REPORTS / 'batch_2_5_consistency_report.md').read_text(encoding='utf-8'),
              'Batch 2.5 did not report consistent knowledge bases')
        env = test_environment()
        config = schema.pg_target(env)
        summary['supabase_project'] = check_project(env)
        source = {}
        _, expected = corpus.load_corpus(source)
        fixture = {key: row[2] for key, row in expected['evidence_chunks'].items()}
        version, column_dim, vectors, rows = read_only_snapshot(config, fixture)
        check(set(vectors) == set(fixture) == set(rows), 'Stored embeddings or chunks differ from the dataset')
        summary.update(pgvector=version, stored_dimension=column_dim, stored_vectors=len(vectors))
        summary['stage'] = 'load model'
        prepare_cache()
        generator = EmbeddingGenerator()
        cfg = generator.config
        check(cfg.model_name == MODEL and cfg.dimension == column_dim and cfg.distance_metric == 'cosine',
              'Model configuration differs from stored embeddings')
        started = time.perf_counter()
        probe = generator.generate_embedding('model warm-up')
        summary['model_load_ms'] = round((time.perf_counter() - started) * 1000, 1)
        summary.update(model=cfg.model_name, dimension=cfg.dimension, query_dimension=len(probe),
                       normalize=cfg.normalize_embeddings, batch_size=cfg.batch_size, device_config=cfg.device,
                       device=str(generator._model.device), distance_metric=cfg.distance_metric)
        retriever = SemanticRetriever(embedding_generator=generator,
                                      database_loader=DatabaseLoader(connection_manager=PostgresConnectionManager(config)))
        summary.update(top_k=retriever.top_k, min_similarity=retriever.min_similarity,
                       score_semantics='similarity = 1 - pgvector cosine distance (<=>), clamped to [0, 1]')
        summary['stage'] = 'queries'
        queries = {q['query_id']: q['original_query'] for q in
                   json.loads((ROOT / 'data/test/synthetic_queries.json').read_text(encoding='utf-8'))}
        results, failures = [], []
        for scenario in SCENARIOS:
            try:
                item = run_query(retriever, generator, scenario, vectors, rows, fixture)
                item['original_query'] = queries.get(scenario[1])
                results.append(item)
            except Exception as exc:
                failures.append({'query_id': scenario[0], 'error': str(exc) if isinstance(exc, Failure) else type(exc).__name__})
        summary['stage'] = 'edge cases'
        edges = edge_cases(config, generator, retriever, set(fixture))
        _, _, after, _ = read_only_snapshot(config, fixture)
        check(after.keys() == vectors.keys() and all(np.array_equal(after[k], vectors[k]) for k in vectors),
              'Stored vectors changed during testing')
        scored = [item['metrics'] for item in results if item['metrics']]
        returned = {r['chunk_id'] for item in results for r in item['results']}
        summary.update(
            stage='complete', queries_executed=len(SCENARIOS), queries_failed=len(failures),
            queries_with_results=sum(1 for i in results if i['returned']),
            queries_without_results=sum(1 for i in results if not i['returned']),
            average_returned=round(statistics.fmean(i['returned'] for i in results), 3) if results else 0,
            mean_query_embedding_ms=round(statistics.fmean(i['query_embedding_ms'] for i in results), 2) if results else None,
            mean_median_retrieve_ms=round(statistics.fmean(i['median_retrieve_ms'] for i in results), 2) if results else None,
            unique_returned_chunks=len(returned), invalid_chunk_ids=sorted(returned - set(rows)),
            labelled_queries=len(scored),
            mean_precision_at_5=round(statistics.fmean(m['precision_at_5'] for m in scored), 4) if scored else None,
            mean_precision_at_10=round(statistics.fmean(m['precision_at_10'] for m in scored), 4) if scored else None,
            mean_recall_at_10=round(statistics.fmean(m['recall_at_10'] for m in scored), 4) if scored else None,
            mrr=round(statistics.fmean(m['reciprocal_rank'] for m in scored), 4) if scored else None,
            edge_cases_passed=sum(c['passed'] for c in edges), edge_cases_total=len(edges),
            stored_vectors_unchanged=True, failures=failures,
        )
        passed = not failures and not summary['invalid_chunk_ids'] and all(c['passed'] for c in edges)
        summary['passed'] = passed
        write_json(OUTPUT_DIR / 'query_results.json', results)
        write_json(OUTPUT_DIR / 'edge_cases.json', edges)
        write_json(OUTPUT_DIR / 'summary.json', summary)
        print(json.dumps(summary, indent=2))
        return 0 if passed else 1
    except Exception as exc:
        summary['error'] = str(exc) if isinstance(exc, (Failure, corpus.Stop)) else type(exc).__name__
        print(json.dumps(summary, indent=2))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
