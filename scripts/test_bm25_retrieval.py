"""Batch 3.1: independent functional test of BM25Retriever on the synthetic test index.

Read-only: no index rebuild, no database writes, no Gemini, semantic, graph, hybrid or ranking calls.
Writes query-level outputs to results/test/bm25/. Exit 0 = all checks passed, 1 = a check failed.
"""
import json
import logging
import os
import re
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
from scripts.build_bm25_test_index import FILES, TEST_DIR, file_hashes
from scripts.verify_test_infrastructure import check_project, test_environment
from src.contracts import BM25ChunkMapping, BM25Query, RetrievalError, RetrievalMethod, RetrievalResult
from src.knowledge_base.bm25_builder import BM25ArtifactBundle
from src.knowledge_base.database_loader import DatabaseLoader, PostgresConnectionManager
from src.retrieval.bm25_retriever import BM25Retriever

TEST_CONFIG = ROOT / 'config/retrieval.test.yaml'
OUTPUT_DIR = ROOT / 'results/test/bm25'
REPORTS = ROOT / 'results/test/reports'
MARKER = '[SYNTHETIC TEST DATA – NOT CLINICAL EVIDENCE]'
INDEX_SHA256 = {
    'bm25_index.pkl': '6f9663e5fa6de96ef79a85f855d62a84f8bdc3279e8a06f3208a22792e5cf351',
    'chunk_mapping.json': 'be1dc54b5e46acc83bcd6cbec48399c2f420d9e84b1bb7f0a1ec37943bc380a7',
}
# Manually written keyword queries derived from the synthetic query intent (no Gemini).
# A chunk is labelled relevant when its text, excluding the synthetic marker line, contains
# at least one listed concept phrase as a whole word or phrase (case-insensitive).
SCENARIOS = [
    ('BM25_T1', 1, 'Direct CAD keyword matching',
     ['coronary artery disease', 'CAD'], ['coronary artery disease']),
    ('BM25_T2', 3, 'Symptom keyword matching',
     ['chest pain', 'angina', 'breathlessness'], ['chest pain', 'angina', 'breathlessness']),
    ('BM25_T3', 4, 'Medication keyword matching',
     ['aspirin', 'clopidogrel', 'atorvastatin'], ['aspirin', 'clopidogrel', 'atorvastatin']),
    ('BM25_T4', 5, 'Risk-factor keyword matching',
     ['smoking', 'family history', 'high cholesterol'], ['smoking', 'family history', 'high cholesterol']),
    ('BM25_T5', 6, 'Diagnostic-test keyword matching',
     ['ECG', 'electrocardiogram', 'coronary angiography'], ['ecg', 'electrocardiogram', 'coronary angiography']),
    ('BM25_T6', 4, 'Treatment keyword matching',
     ['revascularization', 'percutaneous coronary intervention', 'coronary artery bypass grafting',
      'antiplatelet therapy'],
     ['revascularization', 'percutaneous coronary intervention', 'coronary artery bypass grafting',
      'antiplatelet therapy']),
    ('BM25_T7', 7, 'Multiple-keyword query',
     ['coronary', 'smoking', 'diabetes', 'hypertension'], ['smoking', 'diabetes', 'hypertension']),
    ('BM25_T8', None, 'No matching terms',
     ['zygomorphic', 'xenolith'], []),
]
LATENCY_REPEATS = 20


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


def body(content):
    return content.removeprefix(MARKER).strip()


def relevant_ids(concepts, texts):
    if not concepts:
        return []
    pattern = re.compile(r'\b(?:' + '|'.join(map(re.escape, concepts)) + r')\b', re.I)
    return sorted(key for key, text in texts.items() if pattern.search(body(text)))


def supabase_rows(env, ids):
    config = schema.pg_target(env)
    with closing(PostgresConnectionManager(config)) as manager:
        with manager.get_connection() as conn, conn.cursor() as cur:
            cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            corpus.verify_target(conn, cur, config)
            loader = DatabaseLoader(connection_manager=corpus.TransactionConnection(conn))
            rows = loader.get_chunks_by_ids(sorted(ids))
    return {row['chunk_id']: row for row in rows}


def expected_order(retriever, keywords, k):
    """Independent check of ordering from the index's own raw scores (same library call)."""
    tokens = retriever._prepare_tokens(keywords)
    bundle = retriever._load_bundle()
    raw = bundle.index.get_scores(tokens)
    ids = bundle.mapping.index_to_chunk_id
    positive = sorted(((ids[i], float(s)) for i, s in enumerate(raw) if s > 0), key=lambda p: (-p[1], p[0]))
    return tokens, positive[:k], {ids[i]: float(s) for i, s in enumerate(raw)}, bundle


def run_query(retriever, scenario, fixture_text):
    qid, source, label, keywords, concepts = scenario
    query = BM25Query(keywords=keywords)
    started = time.perf_counter()
    results = retriever.retrieve(qid, query)
    first_ms = (time.perf_counter() - started) * 1000
    timings = []
    for _ in range(LATENCY_REPEATS):
        started = time.perf_counter()
        repeat = retriever.retrieve(qid, query)
        timings.append((time.perf_counter() - started) * 1000)
        check([r.chunk_id for r in repeat] == [r.chunk_id for r in results], f'{qid}: unstable results')
    tokens, expected, raw, bundle = expected_order(retriever, keywords, retriever.top_k)
    check(len(results) <= retriever.top_k, f'{qid}: top-K exceeded')
    ids = [r.chunk_id for r in results]
    check(len(ids) == len(set(ids)), f'{qid}: duplicate chunk IDs')
    check(ids == [key for key, _ in expected], f'{qid}: order differs from BM25 raw scores')
    check([r.retrieval_rank for r in results] == list(range(1, len(results) + 1)), f'{qid}: invalid ranks')
    max_raw = expected[0][1] if expected else 0
    positions = {key: i for i, key in enumerate(bundle.mapping.index_to_chunk_id)}
    rows = []
    for result, (_, raw_score) in zip(results, expected, strict=True):
        RetrievalResult.model_validate(result.model_dump())
        check(result.query_id == qid and result.retrieval_method == RetrievalMethod.BM25.value,
              f'{qid}: wrong query ID or method')
        check(result.document_id == result.chunk_id.split('_CHUNK_')[0], f'{qid}: document mismatch')
        check(0 <= result.retrieval_score <= 1 and result.retrieval_score == round(raw_score / max_raw, 6),
              f'{qid}: score is not raw/max normalization')
        overlap = sorted(set(tokens) & set(bundle.tokenized_corpus[positions[result.chunk_id]]))
        check(overlap, f'{qid}: result without keyword overlap')
        rows.append({'rank': result.retrieval_rank, 'chunk_id': result.chunk_id,
                     'document_id': result.document_id, 'retrieval_score': result.retrieval_score,
                     'raw_bm25_score': round(raw_score, 6), 'matched_tokens': overlap})
    labels = relevant_ids(concepts, fixture_text)
    hits = [r['chunk_id'] in labels for r in rows]
    metrics = None
    if labels:
        first = next((i + 1 for i, hit in enumerate(hits) if hit), None)
        metrics = {'precision_at_5': sum(hits[:5]) / 5, 'precision_at_10': sum(hits[:10]) / 10,
                   'recall_at_10': sum(hits[:10]) / len(labels), 'reciprocal_rank': 1 / first if first else 0.0}
    return {
        'query_id': qid, 'source_query_id': source, 'scenario': label, 'keywords': keywords,
        'tokens': tokens, 'relevance_concepts': concepts, 'relevant_chunk_ids': labels,
        'results': rows, 'returned': len(rows), 'first_call_ms': round(first_ms, 3),
        'median_latency_ms': round(statistics.median(timings), 3),
        'mean_latency_ms': round(statistics.fmean(timings), 3), 'metrics': metrics,
    }


def expect_error(name, action, errors=(RetrievalError,)):
    try:
        outcome = action()
    except errors as exc:
        return {'case': name, 'passed': True, 'behaviour': f'{type(exc).__name__}: {str(exc)[:160]}'}
    except Exception as exc:
        return {'case': name, 'passed': False, 'behaviour': f'Unexpected {type(exc).__name__}'}
    return {'case': name, 'passed': False, 'behaviour': f'No error; returned {outcome!r}'[:200]}


def edge_cases():
    live = BM25Retriever(retrieval_config_path=TEST_CONFIG)
    cases = [
        expect_error('Empty keyword list', lambda: live.retrieve('EDGE', [])),
        expect_error('Empty BM25Query contract', lambda: BM25Query(keywords=[]), (ValidationError,)),
        expect_error('Empty dict payload', lambda: live.retrieve('EDGE', {'keywords': []})),
        expect_error('Whitespace-only keywords', lambda: live.retrieve('EDGE', ['  ', '\t'])),
        expect_error('Whitespace-only BM25Query', lambda: BM25Query(keywords=['   ']), (ValidationError,)),
        expect_error('Punctuation-only keywords', lambda: live.retrieve('EDGE', ['!!!', '??'])),
        expect_error('Bare string payload', lambda: live.retrieve('EDGE', 'aspirin')),
        expect_error('top_k = 0', lambda: live.retrieve('EDGE', ['aspirin'], top_k=0)),
        expect_error('top_k = -3', lambda: live.retrieve('EDGE', ['aspirin'], top_k=-3)),
    ]
    unknown = live.retrieve('EDGE', ['zygomorphic', 'xenolith'])
    cases.append({'case': 'Unknown keywords / empty result', 'passed': unknown == [],
                  'behaviour': f'Returned {len(unknown)} results without error'})
    # Hyphen-only keywords have no letters or digits and must be rejected,
    # while hyphenated terms such as "beta-blocker" must still be searchable.
    cases.append(expect_error('Hyphen-only keyword', lambda: live.retrieve('EDGE', ['--', '- -'])))
    hyphenated = live._prepare_tokens(['beta-blocker', 'ACE -- inhibitor'])
    cases.append({'case': 'Hyphenated term kept', 'passed': hyphenated == ['beta-blocker', 'ace', 'inhibitor'],
                  'behaviour': f'Tokens {hyphenated!r}'})
    for k in (1, 3):
        out = live.retrieve('EDGE', ['coronary artery disease'], top_k=k)
        cases.append({'case': f'top_k = {k}', 'passed': len(out) == k and [r.retrieval_rank for r in out] == list(range(1, k + 1)),
                      'behaviour': f'Returned {len(out)} ranked results'})
    large = live.retrieve('EDGE', ['aspirin'], top_k=50)
    cases.append({'case': 'top_k larger than matches', 'passed': 0 < len(large) <= 25,
                  'behaviour': f'Returned only the {len(large)} positive matches'})
    with tempfile.TemporaryDirectory() as folder:
        config_text = TEST_CONFIG.read_text(encoding='utf-8')
        missing = (Path(folder) / 'missing.bin').as_posix()
        for name, old in [('Missing BM25 index', 'storage/test/bm25/bm25_index.pkl'),
                          ('Missing chunk mapping', 'storage/test/bm25/chunk_mapping.json')]:
            alt = Path(folder) / f'{len(cases)}.yaml'
            alt.write_text(config_text.replace(old, missing), encoding='utf-8')
            cases.append(expect_error(name, lambda alt=alt: BM25Retriever(retrieval_config_path=alt)
                                      .retrieve('EDGE', ['aspirin'])))
    bundle = live._load_bundle()
    short = BM25ArtifactBundle(index=bundle.index, tokenized_corpus=bundle.tokenized_corpus,
                               mapping=BM25ChunkMapping(index_to_chunk_id=bundle.mapping.index_to_chunk_id[:-1]))
    broken = BM25Retriever(retrieval_config_path=TEST_CONFIG, bundle=short)
    cases.append(expect_error('Unmapped position (term in unmapped chunk)', lambda: broken.retrieve('EDGE', ['stroke'])))
    cases.append(expect_error('Unmapped position (term in mapped chunk)', lambda: broken.retrieve('EDGE', ['stairs'])))
    return cases


def main():
    summary = {'stage': 'preflight'}
    try:
        check('**ALL KNOWLEDGE BASES CONSISTENT**' in (REPORTS / 'batch_2_5_consistency_report.md').read_text(encoding='utf-8'),
              'Batch 2.5 has not reported consistent knowledge bases')
        check(file_hashes(TEST_DIR) == INDEX_SHA256, 'Test BM25 artifacts differ from Batch 2.3')
        env = test_environment()
        summary['supabase_project'] = check_project(env)
        source = {}
        _, expected = corpus.load_corpus(source)
        fixture = {key: row[2] for key, row in expected['evidence_chunks'].items()}
        queries = {q['query_id']: q['original_query'] for q in
                   json.loads((ROOT / 'data/test/synthetic_queries.json').read_text(encoding='utf-8'))}
        retriever = BM25Retriever(retrieval_config_path=TEST_CONFIG)
        check(retriever.index_path == TEST_DIR / FILES[0] and retriever.mapping_path == TEST_DIR / FILES[1],
              'Retriever is not using the test index paths')
        started = time.perf_counter()
        bundle = retriever._load_bundle()
        summary['index_load_ms'] = round((time.perf_counter() - started) * 1000, 3)
        check(bundle.index.corpus_size == len(bundle.mapping.index_to_chunk_id) == 25, 'Unexpected index size')
        summary.update(index_loaded=True, corpus_size=bundle.index.corpus_size, top_k=retriever.top_k,
                       index_path=str(retriever.index_path), mapping_path=str(retriever.mapping_path))
        summary['stage'] = 'queries'
        results, failures = [], []
        for scenario in SCENARIOS:
            try:
                item = run_query(retriever, scenario, fixture)
                item['original_query'] = queries.get(scenario[1])
                results.append(item)
            except Exception as exc:
                failures.append({'query_id': scenario[0], 'error': str(exc) if isinstance(exc, Failure)
                                 else type(exc).__name__})
        summary['stage'] = 'supabase resolution'
        returned = {r['chunk_id'] for item in results for r in item['results']}
        rows = supabase_rows(env, returned)
        invalid = sorted(returned - rows.keys())
        mismatched = sorted(k for k in rows if rows[k]['content'] != fixture.get(k)
                            or rows[k]['document_id'] != k.split('_CHUNK_')[0])
        for item in results:
            for r in item['results']:
                row = rows.get(r['chunk_id'])
                r['title'] = row['title'] if row else None
                r['excerpt'] = body(row['content'])[:160] if row else None
        summary['stage'] = 'edge cases'
        edges = edge_cases()
        check(file_hashes(TEST_DIR) == INDEX_SHA256, 'Index files changed during testing')
        scored = [item['metrics'] for item in results if item['metrics']]
        summary.update(
            stage='complete', queries_executed=len(SCENARIOS), queries_failed=len(failures),
            queries_with_results=sum(1 for item in results if item['returned']),
            queries_without_results=sum(1 for item in results if not item['returned']),
            average_returned=round(statistics.fmean(item['returned'] for item in results), 3) if results else 0,
            average_median_latency_ms=round(statistics.fmean(item['median_latency_ms'] for item in results), 3)
            if results else None,
            unique_returned_chunks=len(returned), invalid_chunk_ids=invalid, content_mismatches=mismatched,
            labelled_queries=len(scored),
            mean_precision_at_5=round(statistics.fmean(m['precision_at_5'] for m in scored), 4) if scored else None,
            mean_precision_at_10=round(statistics.fmean(m['precision_at_10'] for m in scored), 4) if scored else None,
            mean_recall_at_10=round(statistics.fmean(m['recall_at_10'] for m in scored), 4) if scored else None,
            mrr=round(statistics.fmean(m['reciprocal_rank'] for m in scored), 4) if scored else None,
            edge_cases_passed=sum(case['passed'] for case in edges), edge_cases_total=len(edges),
            failures=failures, index_unchanged=True,
        )
        write_json(OUTPUT_DIR / 'query_results.json', results)
        write_json(OUTPUT_DIR / 'edge_cases.json', edges)
        write_json(OUTPUT_DIR / 'summary.json', summary)
        passed = not failures and not invalid and not mismatched and all(case['passed'] for case in edges)
        summary['passed'] = passed
        write_json(OUTPUT_DIR / 'summary.json', summary)
        print(json.dumps(summary, indent=2))
        return 0 if passed else 1
    except Exception as exc:
        summary['error'] = str(exc) if isinstance(exc, (Failure, corpus.Stop)) else type(exc).__name__
        print(json.dumps(summary, indent=2))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
