"""Batch 3.6: functional test of the existing EvidenceDeduplicator (synthetic data only).

Stored corpus embeddings are read from Supabase (read-only). Test-only records exist only in memory
and are embedded locally with the configured model; nothing is written to any store. No LLM calls.
Outputs go to results/test/deduplication/. Exit 0 = all scenarios passed, 1 = a scenario failed.
Similarity grouping is a technical result, not a judgement of clinical equivalence.
"""
import copy
import itertools
import json
import logging
import os
import random
import sys
import tempfile
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if not logging.getLogger('curamind').handlers:
    logging.getLogger('curamind').addHandler(logging.NullHandler())
if __name__ == '__main__':
    logging.disable(logging.CRITICAL)

import numpy as np
from pydantic import ValidationError
from scripts import initialize_test_databases as schema
from scripts import populate_supabase_test_data as corpus
from scripts.populate_pgvector_test_data import prepare_cache
from scripts.verify_test_infrastructure import test_environment
from src.contracts import (ConsolidatedCandidate, IDConsistencyError, DeduplicationSettingsConfig, HybridRetrievalOutput, RankingError,
                           RetrievalMethod, RetrievalResult)
from src.knowledge_base.database_loader import PostgresConnectionManager
from src.knowledge_base.embedding_generator import EmbeddingGenerator
from src.ranking.evidence_deduplicator import EvidenceDeduplicator

OUTPUT_DIR = ROOT / 'results/test/deduplication'
REPORTS = ROOT / 'results/test/reports'
HYBRID_SAVED = ROOT / 'results/test/hybrid_retrieval/scenarios.json'
MARKER = '[SYNTHETIC TEST DATA – NOT CLINICAL EVIDENCE]'
QID = 'DEDUP_TEST'

# Test-only records (never stored). Document IDs 9xx are outside the synthetic corpus.
TEST_ONLY = {
    'CAD_DOC_901_CHUNK_001': 'COPY_OF:CAD_DOC_004_CHUNK_001',
    'CAD_DOC_902_CHUNK_001': 'COPY_OF:CAD_DOC_004_CHUNK_001',
    'CAD_DOC_903_CHUNK_001': f'{MARKER}\nIn the fictional medication arm,   coronary artery disease is managed with aspirin.\n'
                             'The diary records a medication name, an encounter date and a separate field for missed entries.',
    'CAD_DOC_904_CHUNK_001': f'{MARKER}\nIn the fictional cohort, aspirin reduced major adverse cardiovascular events at follow-up.',
    'CAD_DOC_905_CHUNK_001': f'{MARKER}\nIn the fictional cohort, aspirin did not reduce major adverse cardiovascular events at follow-up.',
    'CAD_DOC_906_CHUNK_001': f'{MARKER}\nIn the fictional protocol, aspirin 75 mg once daily is recorded for adults with coronary artery disease.',
    'CAD_DOC_907_CHUNK_001': f'{MARKER}\nIn the fictional protocol, aspirin 325 mg once daily is recorded for adults with coronary artery disease.',
    'CAD_DOC_908_CHUNK_001': f'{MARKER}\nIn the fictional protocol, aspirin is recorded for adults aged 40-60 with coronary artery disease.',
    'CAD_DOC_909_CHUNK_001': f'{MARKER}\nIn the fictional protocol, aspirin is recorded for adults aged over 80 with coronary artery disease.',
    'CAD_DOC_910_CHUNK_001': 'Instructions for repotting tropical houseplants and pruning roses in early spring.',
}


class Failure(Exception):
    pass


def check(condition, message):
    if not condition:
        raise Failure(message)


def write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix='.tmp')
    with os.fdopen(handle, 'w', encoding='utf-8', newline='\n') as stream:
        json.dump(payload, stream, indent=2, ensure_ascii=False, default=str)
        stream.write('\n')
    os.replace(temp, path)


def hit(chunk_id, method='SEMANTIC', score=0.9, rank=1, document_id='auto', query_id=QID):
    doc = chunk_id.split('_CHUNK_')[0] if document_id == 'auto' else document_id
    return RetrievalResult(query_id=query_id, chunk_id=chunk_id, document_id=doc, retrieval_method=method,
                           retrieval_score=score, retrieval_rank=rank)


def cosine(a, b):
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b)))


class Harness:
    def __init__(self, texts, vectors):
        self.texts = texts
        self.vectors = vectors
        self.scenarios = []

    def run(self, results, threshold=None, embeddings=True, metadata=None, query_id=None, near_enabled=True, supply_text=True):
        dedup = EvidenceDeduplicator()
        dedup.config.near_duplicate.enabled = near_enabled
        if threshold is not None:
            dedup.config.near_duplicate.similarity_threshold = threshold
        before = copy.deepcopy([r.model_dump() for r in results]) if isinstance(results, list) else None
        ids = {r.chunk_id for r in results} if isinstance(results, list) else {r.chunk_id for r in results.results}
        vectors = {cid: self.vectors[cid] for cid in ids if cid in self.vectors} if embeddings else None
        if supply_text:
            metadata = {cid: {'content': self.texts[cid], **(metadata or {}).get(cid, {})} for cid in ids}
        out = dedup.deduplicate(results, query_id=query_id, embeddings_by_chunk_id=vectors, evidence_metadata=metadata)
        if before is not None:
            check([r.model_dump() for r in results] == before, 'Deduplication modified its input objects')
        for cand in out.candidates:
            ConsolidatedCandidate.model_validate(cand.model_dump())
        suppressed = [s.chunk_id for g in out.duplicate_groups for s in g.suppressed]
        retained = [c.chunk_id for c in out.candidates]
        check(sorted(retained + suppressed) == sorted(ids), 'Evidence lost without a recorded reason')
        check(out.near_duplicates_suppressed == len(suppressed), 'Suppressed count mismatch')
        return out, retained, suppressed

    def record(self, name, group, passed, detail, results, out, retained, suppressed, expect=None):
        n_in = len(results) if isinstance(results, list) else len(results.results)
        groups = [{'representative': g.representative_chunk_id,
                   'representative_document': g.representative_document_id,
                   'suppressed': [{'chunk_id': s.chunk_id, 'document_id': s.document_id,
                                   'similarity': s.similarity_score, 'methods': [str(m) for m in s.retrieval_methods]}
                                  for s in g.suppressed]} for g in out.duplicate_groups]
        self.scenarios.append({
            'scenario': name, 'group': group, 'status': 'PASS' if passed else 'FAIL', 'detail': detail,
            'expected': expect, 'input_count': n_in, 'output_count': len(out.candidates),
            'exact_duplicates_merged': out.exact_duplicates_merged, 'near_duplicates_suppressed': out.near_duplicates_suppressed,
            'distinct_preserved': len(out.candidates), 'retained_chunk_ids': retained,
            'retained_documents': sorted({c.document_id for c in out.candidates}),
            'retrieval_methods': {c.chunk_id: [str(m) for m in c.retrieval_methods] for c in out.candidates},
            'method_scores': {c.chunk_id: {str(k): v for k, v in c.method_scores.items()} for c in out.candidates},
            'duplicate_groups': groups,
        })

    def simple(self, name, group, passed, detail, extra=None):
        self.scenarios.append({'scenario': name, 'group': group, 'status': 'PASS' if passed else 'FAIL', 'detail': detail, **(extra or {})})


def load_vectors():
    env = test_environment()
    source = {}
    _, expected = corpus.load_corpus(source)
    texts = {k: v[2] for k, v in expected['evidence_chunks'].items()}
    config = schema.pg_target(env)
    with closing(PostgresConnectionManager(config)) as manager:
        with manager.get_connection() as conn, conn.cursor() as cur:
            cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            corpus.verify_target(conn, cur, config)
            cur.execute('SET LOCAL search_path = public, extensions')
            cur.execute('SELECT chunk_id, embedding::text FROM public.chunk_embeddings')
            vectors = {cid: np.array(json.loads(raw)) for cid, raw in cur.fetchall()}
    check(set(vectors) == set(texts), 'Stored embeddings do not match the synthetic corpus')
    prepare_cache()
    generator = EmbeddingGenerator()
    for cid, text in TEST_ONLY.items():
        texts[cid] = texts[text.split(':', 1)[1]] if text.startswith('COPY_OF:') else text
    local_ids = list(TEST_ONLY)
    for cid, vec in zip(local_ids, generator.encode_texts([texts[c] for c in local_ids]), strict=True):
        vectors[cid] = np.array(vec)
    return texts, vectors, generator


def main():
    summary = {'stage': 'prerequisites', 'database_writes': 0, 'llm_calls': 0}
    try:
        for name, marker in {'batch_2_5_consistency_report.md': 'ALL KNOWLEDGE BASES CONSISTENT',
                             'batch_3_1_bm25_retrieval_report.md': 'BM25 RETRIEVAL PASSED',
                             'batch_3_2_semantic_retrieval_report.md': 'SEMANTIC RETRIEVAL PASSED',
                             'batch_3_3_graph_retrieval_report.md': 'GRAPH RETRIEVAL PASSED',
                             'batch_3_5_hybrid_retrieval_report.md': 'PASS'}.items():
            check(marker in (REPORTS / name).read_text(encoding='utf-8'), f'Prerequisite not passed: {name}')
        summary['config'] = EvidenceDeduplicator().config.model_dump()
        texts, vectors, generator = load_vectors()
        h = Harness(texts, vectors)
        corpus_ids = sorted(c for c in vectors if not c.startswith(('CAD_DOC_9',)))
        sims = {f'{a}|{b}': round(cosine(vectors[a], vectors[b]), 6) for a, b in itertools.combinations(corpus_ids, 2)}
        summary['corpus_pairwise_similarity'] = {'pairs': len(sims), 'min': min(sims.values()), 'max': max(sims.values()),
                                                 'at_or_above_0.90': sum(v >= 0.90 for v in sims.values())}
        summary['stage'] = 'scenarios'

        # A. Exact and cross-retriever duplicates.
        res = [hit('CAD_DOC_001_CHUNK_001', 'BM25', 1.0, 1), hit('CAD_DOC_001_CHUNK_001', 'SEMANTIC', 0.91, 2),
               hit('CAD_DOC_001_CHUNK_001', 'GRAPH', 0.5, 1), hit('CAD_DOC_001_CHUNK_001', 'SEMANTIC', 0.88, 5)]
        out, kept, sup = h.run(res, embeddings=False)
        cand = out.candidates[0]
        ok = (kept == ['CAD_DOC_001_CHUNK_001'] and out.exact_duplicates_merged == 3
              and [str(m) for m in cand.retrieval_methods] == ['BM25', 'SEMANTIC', 'GRAPH']
              and {str(k): v for k, v in cand.method_scores.items()} == {'BM25': 1.0, 'SEMANTIC': 0.91, 'GRAPH': 0.5})
        h.record('A1 same chunk from BM25, semantic and graph (plus a repeat)', 'exact / cross-retriever', ok,
                 'merged into one candidate; all methods kept; highest score kept per method', res, out, kept, sup)

        res = [hit('CAD_DOC_901_CHUNK_001', score=0.9), hit('CAD_DOC_902_CHUNK_001', score=0.8)]
        out, kept, sup = h.run(res)
        h.record('A2 identical content, different chunk IDs (embeddings supplied)', 'exact content', sup == ['CAD_DOC_902_CHUNK_001'],
                 'caught only by the near-duplicate stage (similarity 1.0); exact stage keys on chunk_id', res, out, kept, sup)
        out, kept, sup = h.run(res, embeddings=False, supply_text=False)
        h.record('A3 different chunk IDs (no embeddings or content supplied)', 'exact content',
                 not sup and len(kept) == 2,
                 'The caller knows these are copies, but the module only receives IDs. Keep both.', res, out, kept, sup,
                 expect='do not infer duplicate content from different IDs alone')
        meta = {c: {'content': texts[c]} for c in ['CAD_DOC_901_CHUNK_001', 'CAD_DOC_902_CHUNK_001']}
        # Reuse the loaded model: a second copy exhausted memory on the test PC (native crash).
        dedup_with_generator = EvidenceDeduplicator(embedding_generator=generator)
        out_g = dedup_with_generator.deduplicate(res, evidence_metadata=meta)
        h.simple('A4 identical content via evidence_metadata content + embedding generator', 'exact content',
                 out_g.near_duplicates_suppressed == 1, f'suppressed {out_g.near_duplicates_suppressed} via on-the-fly embedding')

        # B. Near duplicates (designed fixture pairs and formatting variants).
        pairs = [('CAD_DOC_001_CHUNK_001', 'CAD_DOC_007_CHUNK_001'), ('CAD_DOC_003_CHUNK_001', 'CAD_DOC_009_CHUNK_001'),
                 ('CAD_DOC_004_CHUNK_001', 'CAD_DOC_903_CHUNK_001')]
        for a, b in pairs:
            res = [hit(a, score=0.9), hit(b, score=0.8)]
            out, kept, sup = h.run(res)
            h.record(f'B near-duplicate {a[8:]} / {b[8:]} (similarity {cosine(vectors[a], vectors[b]):.4f})', 'near duplicate',
                     sup == [b] and kept == [a], 'lower-scored item suppressed; provenance kept in the group', res, out, kept, sup)

        # C. Clinically distinct evidence must remain distinct at the configured threshold.
        distinct_pairs = [
            ('CAD_DOC_004_CHUNK_001', 'CAD_DOC_004_CHUNK_002', 'different medications (aspirin vs clopidogrel), same document'),
            ('CAD_DOC_005_CHUNK_002', 'CAD_DOC_006_CHUNK_002', 'different procedures (PCI vs CABG), different documents'),
            ('CAD_DOC_003_CHUNK_001', 'CAD_DOC_003_CHUNK_002', 'different risk factors (smoking vs family history)'),
            ('CAD_DOC_004_CHUNK_002', 'CAD_DOC_010_CHUNK_001', 'same topic (antiplatelet), different documents'),
            ('CAD_DOC_001_CHUNK_001', 'CAD_DOC_002_CHUNK_002', 'overlapping symptom evidence, different conditions'),
            ('CAD_DOC_904_CHUNK_001', 'CAD_DOC_905_CHUNK_001', 'contradictory findings (reduced vs did not reduce)'),
            ('CAD_DOC_906_CHUNK_001', 'CAD_DOC_907_CHUNK_001', 'different dosages (75 mg vs 325 mg)'),
            ('CAD_DOC_908_CHUNK_001', 'CAD_DOC_909_CHUNK_001', 'different populations (40-60 vs over 80)'),
        ]
        for a, b, why in distinct_pairs:
            res = [hit(a, score=0.9), hit(b, score=0.8)]
            out, kept, sup = h.run(res)
            h.record(f'C distinct: {why} (similarity {cosine(vectors[a], vectors[b]):.4f})', 'distinct preservation',
                     not sup, 'both kept' if not sup else f'{sup[0]} suppressed into {kept[0]}', res, out, kept, sup,
                     expect='both items preserved')

        # D. Whole synthetic corpus as one candidate set: only the two designed pairs are near duplicates.
        res = [hit(c, score=round(1 - i * 0.01, 2), rank=i + 1) for i, c in enumerate(corpus_ids)]
        out, kept, sup = h.run(res)
        designed = {frozenset(pair) for pair in pairs[:2]}

        def correct_groups(output, ids):
            expected = {pair for pair in designed if pair <= set(ids)}
            actual = {frozenset([g.representative_chunk_id, s.chunk_id])
                      for g in output.duplicate_groups for s in g.suppressed}
            return actual == expected

        h.record('D all 25 corpus chunks, default threshold', 'distinct preservation', correct_groups(out, corpus_ids),
                 f'{len(sup)} suppressed, {len(kept)} kept (expected 2 suppressed, 23 kept)', res, out, kept, sup,
                 expect='only the two designed near-duplicate pairs grouped')

        # E. Threshold is configurable.
        for threshold in (0.95, 0.98, 0.99):
            out, kept, sup = h.run(res, threshold=threshold)
            h.record(f'E all 25 corpus chunks, threshold {threshold}', 'configuration', correct_groups(out, corpus_ids),
                     f'{len(sup)} suppressed, {len(kept)} kept', res, out, kept, sup)
        res2 = [hit('CAD_DOC_904_CHUNK_001', score=0.9), hit('CAD_DOC_905_CHUNK_001', score=0.8)]
        out, kept, sup = h.run(res2, near_enabled=False, threshold=0.9)
        h.record('E near-duplicate stage disabled', 'configuration', not sup, 'no near-duplicate suppression', res2, out, kept, sup)

        # F. Metadata and provenance.
        res = [hit('CAD_DOC_001_CHUNK_001', 'BM25', 0.7), hit('CAD_DOC_007_CHUNK_001', 'GRAPH', 1.0)]
        metadata = {'CAD_DOC_001_CHUNK_001': {'title': 'T1', 'source_url': 'https://example.invalid/curamind/test/CAD_DOC_001'}}
        out, kept, sup = h.run(res, metadata=metadata)
        group = out.duplicate_groups[0] if out.duplicate_groups else None
        ref = group.suppressed[0] if group else None
        ok = (ref is not None and kept == ['CAD_DOC_007_CHUNK_001'] and ref.chunk_id == 'CAD_DOC_001_CHUNK_001'
              and ref.document_id == 'CAD_DOC_001' and [str(m) for m in ref.retrieval_methods] == ['BM25']
              and ref.title == 'T1' and ref.source_url.endswith('CAD_DOC_001'))
        h.record('F1 suppressed record keeps chunk, document, methods, scores, title and URL', 'provenance', ok,
                 'representative is the higher-scored GRAPH hit; suppressed BM25 provenance retained', res, out, kept, sup)
        out, kept, sup = h.run([hit('CAD_DOC_007_CHUNK_001', 'GRAPH', 1.0), hit('CAD_DOC_001_CHUNK_001', 'BM25', 0.7)])
        ref = out.duplicate_groups[0].suppressed[0] if out.duplicate_groups else None
        h.simple('F2 missing metadata is not invented', 'provenance', ref is not None and ref.title is None and ref.source_url is None,
                 'title and source_url stay None when not supplied')
        no_doc = RetrievalResult(query_id=QID, chunk_id='CAD_DOC_002_CHUNK_001', retrieval_method='BM25', retrieval_score=0.5, retrieval_rank=1)
        out, kept, sup = h.run([no_doc], embeddings=False)
        h.simple('F3 missing document_id is derived from the chunk ID convention', 'provenance',
                 out.candidates[0].document_id == 'CAD_DOC_002', f'document_id = {out.candidates[0].document_id}')
        try:
            hit('CAD_DOC_002_CHUNK_001', document_id='CAD_DOC_003')
            conflict = 'accepted'
        except (ValidationError, IDConsistencyError) as exc:
            conflict = f'rejected by RetrievalResult contract ({type(exc).__name__})'
        h.simple('F4 conflicting document and chunk IDs', 'provenance', conflict != 'accepted', conflict)

        # G. Edge cases.
        try:
            EvidenceDeduplicator().deduplicate([])
            empty_no_qid = 'accepted'
        except RankingError:
            empty_no_qid = 'RankingError'
        empty = EvidenceDeduplicator().deduplicate([], query_id=QID)
        h.simple('G1 empty input', 'edge case', empty_no_qid == 'RankingError' and empty.candidates == [],
                 f'without query_id: {empty_no_qid}; with query_id: {len(empty.candidates)} candidates')
        out, kept, sup = h.run([hit('CAD_DOC_005_CHUNK_001')])
        h.record('G2 one evidence item', 'edge case', kept == ['CAD_DOC_005_CHUNK_001'], 'unchanged', [hit('CAD_DOC_005_CHUNK_001')], out, kept, sup)
        res = [hit('CAD_DOC_901_CHUNK_001', score=0.9), hit('CAD_DOC_902_CHUNK_001', score=0.8), hit('CAD_DOC_901_CHUNK_001', 'BM25', 0.7)]
        out, kept, sup = h.run(res)
        h.record('G3 all items duplicates', 'edge case', len(kept) == 1, f'{len(kept)} kept', res, out, kept, sup)
        res = [hit('CAD_DOC_010_CHUNK_002', score=0.9), hit('CAD_DOC_910_CHUNK_001', score=0.8)]
        out, kept, sup = h.run(res)
        h.record(f"G4 no duplicates (similarity {cosine(vectors['CAD_DOC_010_CHUNK_002'], vectors['CAD_DOC_910_CHUNK_001']):.4f})",
                 'edge case', not sup, 'both kept' if not sup else 'unexpected suppression', res, out, kept, sup)
        res = [hit('CAD_DOC_901_CHUNK_001', score=0.9), hit('CAD_DOC_902_CHUNK_001', score=0.8)]
        partial = {'CAD_DOC_901_CHUNK_001': vectors['CAD_DOC_901_CHUNK_001']}
        out_p = EvidenceDeduplicator().deduplicate(res, embeddings_by_chunk_id=partial)
        h.simple('G5 missing content/embedding for one item', 'edge case', len(out_p.candidates) == 2,
                 'item without a vector is retained (never suppressed); no warning is emitted')
        malformed = []
        for label, value in [('list of dicts', [{'chunk_id': 'CAD_DOC_001_CHUNK_001'}]), ('None', None)]:
            try:
                EvidenceDeduplicator().deduplicate(value, query_id=QID)
                malformed.append(f'{label}: accepted')
            except RankingError:
                malformed.append(f'{label}: RankingError')
            except Exception as exc:
                malformed.append(f'{label}: raw {type(exc).__name__}')
        try:
            EvidenceDeduplicator().deduplicate([hit('CAD_DOC_001_CHUNK_001'), hit('CAD_DOC_002_CHUNK_001', query_id='OTHER')])
            malformed.append('mixed query IDs: accepted')
        except RankingError:
            malformed.append('mixed query IDs: RankingError')
        h.simple('G6 malformed evidence objects', 'edge case', all(m.endswith('RankingError') for m in malformed), '; '.join(malformed))

        # H. Determinism and order independence.
        res = [hit(c, score=round(1 - i * 0.01, 2), rank=i + 1) for i, c in enumerate(corpus_ids)]
        runs = []
        for seed in (None, 1, 2):
            shuffled = list(res)
            if seed is not None:
                random.Random(seed).shuffle(shuffled)
            out, kept, sup = h.run(shuffled)
            runs.append((sorted(kept), sorted((g.representative_chunk_id, tuple(sorted(s.chunk_id for s in g.suppressed)))
                                              for g in out.duplicate_groups)))
        h.simple('H repeated and shuffled execution', 'determinism', all(r == runs[0] for r in runs),
                 'identical retained set and groups across 3 runs (original + 2 shuffles)')

        # I. Integration: saved Batch 3.5 hybrid output (no retrieval re-run).
        saved = [s for s in json.loads(HYBRID_SAVED.read_text(encoding='utf-8')) if s['scenario'].startswith('S1 ')]
        integration = []
        for scenario in saved:
            hits_ = [RetrievalResult(query_id=scenario['query_id'], chunk_id=r['chunk_id'], document_id=r['chunk_id'].split('_CHUNK_')[0],
                                     retrieval_method=r['method'], retrieval_score=r['score'], retrieval_rank=r['rank'])
                     for r in scenario['results']]
            hybrid = HybridRetrievalOutput(query_id=scenario['query_id'], results=hits_,
                                           succeeded_methods=['BM25', 'SEMANTIC', 'GRAPH'])
            out, kept, sup = h.run(hybrid)
            integration.append({'query_id': scenario['query_id'], 'raw': len(hits_), 'unique': len({x.chunk_id for x in hits_}),
                                'exact_merged': out.exact_duplicates_merged, 'near_suppressed': len(sup), 'final': len(kept)})
            h.record(f"I integration · saved hybrid output {scenario['query_id']}", 'integration',
                     out.exact_duplicates_merged == len(hits_) - len({x.chunk_id for x in hits_})
                     and correct_groups(out, {x.chunk_id for x in hits_}),
                     f"raw {len(hits_)} → after exact {len(hits_) - out.exact_duplicates_merged} → final {len(kept)} ({len(sup)} near-suppressed)",
                     hybrid, out, kept, sup)

        passed = sum(s['status'] == 'PASS' for s in h.scenarios)
        summary.update(stage='complete', scenarios_total=len(h.scenarios), scenarios_passed=passed,
                       scenarios_failed=len(h.scenarios) - passed, scenarios_skipped=0, integration=integration)
        summary['passed'] = summary['scenarios_failed'] == 0
        write_json(OUTPUT_DIR / 'scenarios.json', h.scenarios)
        write_json(OUTPUT_DIR / 'pairwise_similarity.json', sims)
        write_json(OUTPUT_DIR / 'summary.json', summary)
        print(json.dumps({k: v for k, v in summary.items() if k != 'config'}, indent=2))
        return 0 if summary['passed'] else 1
    except Exception as exc:
        summary['error'] = str(exc) if isinstance(exc, Failure) else type(exc).__name__
        print(json.dumps({k: v for k, v in summary.items() if k != 'config'}, indent=2))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
