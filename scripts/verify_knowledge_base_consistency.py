"""Batch 2.5: read-only consistency check across Supabase, pgvector, BM25 and Neo4j.

Prints a JSON report. Exit 0 = consistent, 1 = critical inconsistency or failed check.
No inserts, updates, rebuilds, model loading or retrieval are performed.
"""
import hashlib
import json
import logging
import math
import re
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if not logging.getLogger('curamind').handlers:
    logging.getLogger('curamind').addHandler(logging.NullHandler())
if __name__ == '__main__':
    logging.disable(logging.CRITICAL)

from neo4j import READ_ACCESS
from scripts import initialize_test_databases as schema
from scripts import populate_supabase_test_data as corpus
from scripts.build_bm25_test_index import FILES, TEST_DIR, file_hashes, test_builder
from scripts.populate_neo4j_test_graph import confirmed_target, prepare
from scripts.populate_pgvector_test_data import fingerprints
from scripts.verify_test_infrastructure import check_project, test_environment
from src.contracts import EvidenceChunk
from src.knowledge_base.database_loader import DatabaseLoader, PostgresConnectionManager, format_vector_literal
from src.knowledge_base.entity_extractor import ENTITY_ID_PROPERTY
from src.knowledge_base.relationship_extractor import ALLOWED_RELATIONSHIP_ENDPOINTS

REPORTS = ROOT / 'results/test/reports'
ENTITY_LABELS = {label.value: prop for label, prop in ENTITY_ID_PROPERTY.items()}
APPROVED_TYPES = {rel.value for rel in ALLOWED_RELATIONSHIP_ENDPOINTS} | {'SUPPORTED_BY'}


def compare_ids(expected, actual):
    counts = Counter(actual)
    return {
        'expected': len(expected), 'actual': len(actual),
        'missing': sorted(set(expected) - set(counts)),
        'unexpected': sorted(set(counts) - set(expected)),
        'duplicates': sorted(key for key, n in counts.items() if n > 1),
    }


def clean(result):
    return not (result['missing'] or result['unexpected'] or result['duplicates'])


def supabase(env, expected, critical, minor):
    out = {}
    config = schema.pg_target(env)
    out['project'] = check_project(env)
    docs_expected = expected['documents']
    chunks_expected = expected['evidence_chunks']
    settings = schema.load_yaml_config(ROOT / 'config/settings.yaml')
    dimension = settings['embedding']['dimension']
    stored_prints = dict(re.findall(r'(?m)^(CAD_DOC_\d{3}_CHUNK_\d{3}) ([0-9a-f]{64})$',
                                    (REPORTS / 'batch_2_2_pgvector_population_report.md').read_text(encoding='utf-8')))
    with closing(PostgresConnectionManager(config)) as manager:
        with manager.get_connection() as conn, conn.cursor() as cur:
            cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            corpus.verify_target(conn, cur, config)
            cur.execute('SET LOCAL search_path = public, extensions')
            cur.execute('SHOW transaction_read_only')
            corpus.require(cur.fetchone() == ('on',), 'Read-only transaction required')
            out.update(tls=conn.info.ssl_in_use, database=config.database, read_only=True)
            out['table_counts'] = corpus.counts(cur)

            fields = corpus.FIELDS['documents']
            cur.execute(f'SELECT {", ".join(fields)} FROM public.documents')
            doc_rows = cur.fetchall()
            out['documents'] = compare_ids(list(docs_expected), [row[0] for row in doc_rows])
            out['documents']['metadata_mismatches'] = sorted(
                row[0] for row in doc_rows if row[0] in docs_expected and row != docs_expected[row[0]])

            cur.execute("""SELECT c.chunk_id, c.document_id, c.content, d.document_id IS NOT NULL
                           FROM public.evidence_chunks c LEFT JOIN public.documents d USING (document_id)""")
            chunk_rows = cur.fetchall()
            out['chunks'] = compare_ids(list(chunks_expected), [row[0] for row in chunk_rows])
            out['chunks']['content_mismatches'] = sorted(
                row[0] for row in chunk_rows if row[0] in chunks_expected and row[:3] != chunks_expected[row[0]])
            out['chunks']['orphaned'] = sorted(row[0] for row in chunk_rows if not row[3])

            loader = DatabaseLoader(connection_manager=corpus.TransactionConnection(conn))
            joined = loader.get_chunks_by_ids(sorted(chunks_expected))
            recovered = 0
            for row in joined:
                doc = docs_expected.get(row['document_id'])
                if doc and (row['title'], row['document_type'], row['source'], row['publication_year'],
                            row['doi'], row['source_url']) == doc[1:]:
                    recovered += 1
            out['chunks']['metadata_recovered'] = recovered

            cur.execute("""SELECT e.chunk_id, vector_dims(e.embedding), e.embedding::text, c.chunk_id IS NOT NULL
                           FROM public.chunk_embeddings e LEFT JOIN public.evidence_chunks c USING (chunk_id)""")
            vector_rows = cur.fetchall()
            out['embeddings'] = compare_ids(list(chunks_expected), [row[0] for row in vector_rows])
            invalid, orphaned, vectors = [], [], {}
            for key, width, raw, linked in vector_rows:
                values = json.loads(raw)
                norm = math.sqrt(math.fsum(x * x for x in values)) if values else 0
                if width != dimension or len(values) != dimension or not all(map(math.isfinite, values)) \
                        or abs(norm - 1) > 1e-5:
                    invalid.append(key)
                if not linked:
                    orphaned.append(key)
                vectors[key] = values
            out['embeddings'].update(
                dimension=dimension, invalid=sorted(invalid), orphaned=sorted(orphaned),
                fingerprint_mismatches=sorted(k for k, v in fingerprints(vectors).items()
                                              if stored_prints.get(k) != v))
            probe = sorted(chunks_expected)[0]
            if probe in vectors:
                cur.execute("""SELECT e.chunk_id, e.embedding <=> %s::vector, c.document_id
                               FROM public.chunk_embeddings e JOIN public.evidence_chunks c USING (chunk_id)
                               WHERE e.chunk_id = ANY(%s)""",
                            (format_vector_literal(vectors[probe], dimension), sorted(chunks_expected)))
                distances = {key: (dist, doc) for key, dist, doc in cur.fetchall()}
                out['vector_resolution'] = {
                    'probe': probe, 'resolved': len(distances),
                    'self_distance': distances.get(probe, (None,))[0],
                    'valid_distances': all(math.isfinite(d) and 0 <= d <= 2 for d, _ in distances.values()),
                    'documents_match': all(doc == chunks_expected[key][1] for key, (_, doc) in distances.items()),
                }
    for name in ('documents', 'chunks', 'embeddings'):
        if not clean(out[name]):
            critical.append(f'Supabase {name}: missing, unexpected or duplicate IDs')
    if out['documents']['metadata_mismatches'] or out['chunks']['content_mismatches'] or out['chunks']['orphaned']:
        critical.append('Supabase document or chunk content mismatch')
    if out['chunks']['metadata_recovered'] != len(chunks_expected):
        critical.append('Document metadata not recoverable for every chunk')
    vec = out['embeddings']
    if vec['invalid'] or vec['orphaned']:
        critical.append('Invalid or orphaned embeddings')
    if vec['fingerprint_mismatches']:
        critical.append('Stored vectors differ from Batch 2.2 fingerprints')
    probe = out.get('vector_resolution', {})
    if not (probe.get('resolved') == len(chunks_expected) and probe.get('self_distance') is not None
            and abs(probe['self_distance']) < 1e-5 and probe.get('valid_distances') and probe.get('documents_match')):
        critical.append('pgvector distance results did not resolve to evidence chunks')
    others = {t: n for t, n in out['table_counts'].items()
              if t not in ('documents', 'evidence_chunks', 'chunk_embeddings') and n}
    if others:
        minor.append(f'Unexpected rows in non-corpus tables: {others}')
    return out, {row[0]: row for row in chunk_rows}


def bm25(expected_chunks, supabase_rows, critical):
    out = {}
    report = (REPORTS / 'batch_2_3_bm25_population_report.md').read_text(encoding='utf-8')
    recorded = dict(re.findall(r'(bm25_index\.pkl|chunk_mapping\.json)` .*?\n\s+SHA-256: `([0-9a-f]{64})`', report))
    actual = file_hashes(TEST_DIR)
    out['files'] = [str(TEST_DIR / name) for name in FILES]
    out['hashes_match_batch_2_3'] = actual == recorded
    raw_mapping = json.loads((TEST_DIR / FILES[1]).read_text(encoding='utf-8'))['index_to_chunk_id']
    out['mapping'] = compare_ids(list(expected_chunks), raw_mapping)
    if not out['hashes_match_batch_2_3']:
        # Never unpickle an unreviewed artifact.
        critical.append('BM25 artifacts differ from Batch 2.3 hashes; index not loaded')
        return out, raw_mapping
    builder = test_builder()
    bundle = builder.load_index()
    ids = bundle.mapping.index_to_chunk_id
    misaligned = [key for key, tokens in zip(ids, bundle.tokenized_corpus, strict=True)
                  if key not in supabase_rows or builder.tokenizer.tokenize(supabase_rows[key][2]) != tokens]
    out.update(loaded=True, corpus_size=bundle.index.corpus_size, tokenized_documents=len(bundle.tokenized_corpus),
               mapping_length=len(ids), misaligned_positions=misaligned,
               parameters_match=(bundle.index.k1, bundle.index.b) == (builder.config.k1, builder.config.b),
               uses_test_paths=builder.config.index_path.parent == TEST_DIR)
    if not clean(out['mapping']):
        critical.append('BM25 mapping: missing, unexpected or duplicate IDs')
    if not (out['corpus_size'] == out['tokenized_documents'] == out['mapping_length']):
        critical.append('BM25 corpus size and mapping length differ')
    if misaligned or not out['parameters_match']:
        critical.append('BM25 positions or parameters misaligned')
    return out, ids


def neo4j(env, expected_chunks, supabase_rows, critical):
    out = {}
    settings = schema.load_yaml_config(ROOT / 'config/settings.yaml')
    config = confirmed_target(env, settings)
    chunks = [EvidenceChunk(chunk_id=k, document_id=supabase_rows[k][1], content=supabase_rows[k][2])
              for k in sorted(expected_chunks) if k in supabase_rows]
    mentions, candidates, accepted, names, labels = prepare(chunks)
    exp_entities = {(str(m.label), m.entity_id, m.name) for m in mentions}
    exp_support = {(m.entity_id, m.chunk_id, m.document_id) for m in mentions}
    exp_rels = {(str(r.relationship_type), r.source_id, r.target_id, r.chunk_id) for r in accepted}
    chunk_docs = {k: supabase_rows[k][1] for k in expected_chunks if k in supabase_rows}
    with closing(schema.Neo4jConnectionManager(config)) as manager:
        with manager.get_driver().session(database=config.database, default_access_mode=READ_ACCESS) as session:
            label_rows = session.run('MATCH (n) RETURN labels(n) AS labels, count(*) AS n').data()
            out['unapproved_nodes'] = sum(row['n'] for row in label_rows if len(row['labels']) != 1
                                          or row['labels'][0] not in set(ENTITY_LABELS) | {'EvidenceChunk'})
            evidence = session.run('MATCH (c:EvidenceChunk) RETURN c.chunk_id AS id, c.document_id AS doc').data()
            out['evidence'] = compare_ids(list(expected_chunks), [row['id'] for row in evidence])
            out['evidence']['document_mismatches'] = sorted(
                row['id'] for row in evidence if chunk_docs.get(row['id']) not in (None, row['doc']))
            entities, by_label, dup_entities, invalid_names = set(), {}, [], []
            for label, prop in ENTITY_LABELS.items():
                rows = session.run(f'MATCH (n:{label}) RETURN n.{prop} AS id, n.name AS name').data()
                by_label[label] = len(rows)
                dup_entities += [k for k, n in Counter(r['id'] for r in rows).items() if n > 1 or k is None]
                invalid_names += [r['id'] for r in rows if not (r['name'] or '').strip()]
                entities |= {(label, r['id'], r['name']) for r in rows}
            out['entities'] = {
                'expected': len(exp_entities), 'actual': sum(by_label.values()), 'by_label': by_label,
                'missing': sorted(map(list, exp_entities - entities)),
                'unexpected': sorted(map(list, entities - exp_entities)),
                'duplicates': sorted(set(dup_entities)), 'invalid_names': invalid_names,
            }
            id_of = 'coalesce(' + ', '.join(f'{{v}}.{p}' for p in ENTITY_LABELS.values()) + ', {v}.chunk_id)'
            rels = session.run(
                'MATCH (a)-[r]->(b) RETURN elementId(a) AS a, labels(a) AS al, type(r) AS t, '
                'elementId(b) AS b, labels(b) AS bl, properties(r) AS p, '
                f'{id_of.format(v="a")} AS ak, {id_of.format(v="b")} AS bk').data()
    types = Counter(row['t'] for row in rels)
    unapproved = sorted(t for t in types if t not in APPROVED_TYPES)
    bad_endpoints, support, medical, provenance = [], [], [], []
    for row in rels:
        a_label = row['al'][0] if len(row['al']) == 1 else None
        b_label = row['bl'][0] if len(row['bl']) == 1 else None
        if row['t'] == 'SUPPORTED_BY':
            if a_label not in ENTITY_LABELS or b_label != 'EvidenceChunk':
                bad_endpoints.append([row['t'], row['ak'], row['bk']])
            support.append((row['ak'], row['bk'], row['p'].get('document_id')))
            if chunk_docs.get(row['bk']) != row['p'].get('document_id'):
                provenance.append(['SUPPORTED_BY', row['ak'], row['bk']])
        elif row['t'] in APPROVED_TYPES:
            rule = next(v for k, v in ALLOWED_RELATIONSHIP_ENDPOINTS.items() if k.value == row['t'])
            if (a_label, b_label) != (rule[0].value, rule[1].value):
                bad_endpoints.append([row['t'], row['ak'], row['bk']])
            chunk = row['p'].get('chunk_id')
            medical.append((row['t'], row['ak'], row['bk'], chunk))
            sentence = row['p'].get('supporting_sentence') or ''
            if (chunk not in chunk_docs or row['p'].get('document_id') != chunk_docs[chunk]
                    or not sentence.strip() or sentence not in supabase_rows[chunk][2]
                    or row['p'].get('validation_status') != 'validated'):
                provenance.append([row['t'], row['ak'], row['bk']])
    support_set = set(support)
    endpoint_unsupported = sorted([list(r) for r in set(medical)
                                   if (r[1], r[3], chunk_docs.get(r[3])) not in support_set
                                   or (r[2], r[3], chunk_docs.get(r[3])) not in support_set])
    out['supported_by'] = {
        'expected': len(exp_support), 'actual': len(support),
        'missing': sorted(map(list, exp_support - support_set)),
        'unexpected': sorted(map(list, support_set - exp_support)),
        'duplicates': sorted(list(k) for k, n in Counter(support).items() if n > 1),
    }
    out['relationships'] = {
        'expected': len(exp_rels), 'actual': len(medical), 'by_type': dict(types),
        'missing': sorted(map(list, exp_rels - set(medical))),
        'unexpected': sorted(map(list, set(medical) - exp_rels)),
        'duplicates': sorted(list(k) for k, n in Counter(medical).items() if n > 1),
        'unapproved_types': unapproved, 'invalid_endpoints': bad_endpoints,
        'provenance_failures': provenance, 'endpoints_without_evidence': endpoint_unsupported,
        'extractor_candidates': len(candidates),
    }
    if out['unapproved_nodes'] or not clean(out['evidence']) or out['evidence']['document_mismatches']:
        critical.append('Neo4j evidence nodes inconsistent')
    entity_check = out['entities']
    if entity_check['missing'] or entity_check['unexpected'] or entity_check['duplicates'] or entity_check['invalid_names']:
        critical.append('Neo4j entity nodes inconsistent')
    if not clean(out['supported_by']):
        critical.append('Neo4j SUPPORTED_BY links inconsistent')
    rel = out['relationships']
    if not clean(rel) or unapproved or bad_endpoints or provenance or endpoint_unsupported:
        critical.append('Neo4j medical relationships inconsistent')
    return out, [row['id'] for row in evidence]


def main():
    critical, minor, report = [], [], {}
    try:
        env = test_environment()
        source = {}
        _, expected = corpus.load_corpus(source)
        report['source_sha256'] = source['source_sha256']
    except Exception as exc:
        print(json.dumps({'result': 'CRITICAL INCONSISTENCIES FOUND',
                          'critical': [f'Setup failed: {type(exc).__name__}']}))
        return 1
    chunk_ids = sorted(expected['evidence_chunks'])
    stores = {}
    rows = {}
    sections = [('supabase', lambda: supabase(env, expected, critical, minor)),
                ('bm25', lambda: bm25(chunk_ids, rows, critical)),
                ('neo4j', lambda: neo4j(env, chunk_ids, rows, critical))]
    for name, run in sections:
        try:
            report[name], extra = run()
            if name == 'supabase':
                rows.update(extra)
                stores['supabase_evidence_chunks'] = list(extra)
            elif name == 'bm25':
                stores['bm25_chunk_mapping'] = extra
            else:
                stores['neo4j_evidence_chunks'] = extra
        except Exception as exc:
            message = str(exc) if isinstance(exc, corpus.Stop) else type(exc).__name__
            report[name] = {'error': message}
            critical.append(f'{name} check failed: {message}')
    if 'embeddings' in report.get('supabase', {}):
        stores['pgvector_embeddings'] = [k for k in chunk_ids if k not in report['supabase']['embeddings']['missing']] \
            + report['supabase']['embeddings']['unexpected'] + report['supabase']['embeddings']['duplicates']
    report['cross_store'] = {name: compare_ids(chunk_ids, ids) for name, ids in stores.items()}
    if len(report['cross_store']) != 4 or not all(map(clean, report['cross_store'].values())):
        critical.append('Chunk ID sets differ across stores')
    report['critical'] = sorted(set(critical))
    report['minor'] = minor
    report['result'] = ('CRITICAL INCONSISTENCIES FOUND' if critical else
                        'CONSISTENT WITH MINOR ISSUES' if minor else 'ALL KNOWLEDGE BASES CONSISTENT')
    print(json.dumps(report, indent=2, default=str))
    return 1 if critical else 0


if __name__ == '__main__':
    raise SystemExit(main())
