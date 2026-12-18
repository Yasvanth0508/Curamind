"""Batch 3.3: independent functional test of GraphRetriever against the Neo4j test graph.

Read-only for Neo4j and Supabase. No Gemini, BM25, semantic, hybrid, deduplication or ranking.
Writes outputs to results/test/graph/. Exit 0 = all checks passed, 1 = a check or requirement failed.
"""
import dataclasses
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

from scripts import initialize_test_databases as schema
from scripts import populate_supabase_test_data as corpus
from scripts.populate_neo4j_test_graph import confirmed_target
from scripts.verify_test_infrastructure import check_project, test_environment
from src.contracts import (GraphQuery, MedicalEntityType, Neo4jRelationshipType, RetrievalError, RetrievalMethod,
                           RetrievalResult)
from src.knowledge_base.database_loader import DatabaseLoader, PostgresConnectionManager
from src.knowledge_base.graph_builder import GraphBuilder, Neo4jConnectionManager
from src.retrieval.graph_retriever import GraphRetriever

OUTPUT_DIR = ROOT / 'results/test/graph'
REPORTS = ROOT / 'results/test/reports'
REPEATS = 5
ENTITY_KEYS = 'coalesce(e.disease_id, e.symptom_id, e.medication_id, e.treatment_id, e.risk_id, e.test_id, e.outcome_id)'
CAD = {'name': 'Coronary Artery Disease', 'type': 'Disease'}
# Structured queries built manually from the synthetic query intent, using only names in the graph.
SCENARIOS = [
    ('GRAPH_T1', 1, 'Disease to symptom', {'entities': [CAD], 'relationships': ['HAS_SYMPTOM']}),
    ('GRAPH_T2', 5, 'Disease to risk factor', {'entities': [CAD], 'relationships': ['ASSOCIATED_WITH']}),
    ('GRAPH_T3', 4, 'Disease to medication', {'entities': [CAD], 'relationships': ['TREATED_BY']}),
    ('GRAPH_T4', 4, 'Disease to treatment', {'entities': [CAD], 'relationships': ['HAS_TREATMENT']}),
    ('GRAPH_T5', 6, 'Disease to diagnostic test (no validated edges)', {'entities': [CAD], 'relationships': ['DIAGNOSED_BY']}),
    ('GRAPH_T6', None, 'Treatment to clinical outcome',
     {'entities': [{'name': 'Revascularization', 'type': 'Treatment'}], 'relationships': ['HAS_OUTCOME']}),
    ('GRAPH_T7', 4, 'Medication interaction (no validated edges)',
     {'entities': [{'name': 'Aspirin', 'type': 'Medication'}, {'name': 'Clopidogrel', 'type': 'Medication'}],
      'relationships': ['INTERACTS_WITH']}),
    ('GRAPH_T8', 7, 'Multiple entities and relationships',
     {'entities': [CAD, {'name': 'Smoking', 'type': 'RiskFactor'}, {'name': 'Chest Pain', 'type': 'Symptom'}],
      'relationships': ['ASSOCIATED_WITH', 'HAS_SYMPTOM']}),
    ('GRAPH_T9', 7, 'Entity with evidence but no validated relationships',
     {'entities': [{'name': 'Hypertension', 'type': 'Disease'}], 'relationships': ['ASSOCIATED_WITH']}),
    ('GRAPH_T10', None, 'Non-existent entity',
     {'entities': [{'name': 'Kawasaki Disease', 'type': 'Disease'}], 'relationships': ['HAS_SYMPTOM']}),
    ('GRAPH_T11', 3, 'Direction probe: symptom seed with HAS_SYMPTOM',
     {'entities': [{'name': 'Chest Pain', 'type': 'Symptom'}], 'relationships': ['HAS_SYMPTOM']}),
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


def graph_counts(builder):
    nodes = builder.execute_read('MATCH (n) RETURN count(n) AS n')[0]['n']
    rels = builder.execute_read('MATCH ()-[r]->() RETURN count(r) AS r')[0]['r']
    return {'nodes': nodes, 'relationships': rels}


def relationship_labels(builder, query):
    """Relevance labels: chunk_id carried by validated edges of the requested types touching a seed entity."""
    types = [Neo4jRelationshipType(r).value for r in query.relationships]
    rows = builder.execute_read(
        'UNWIND $seeds AS s MATCH (e) WHERE s.type IN labels(e) AND toLower(e.name) = s.name '
        'MATCH (e)-[r]-() WHERE type(r) IN $types RETURN DISTINCT r.chunk_id AS chunk_id',
        {'seeds': [{'name': x.name.lower(), 'type': MedicalEntityType(x.type).value} for x in query.entities],
         'types': types})
    return sorted(row['chunk_id'] for row in rows if row['chunk_id'])


def matched_seeds(builder, query):
    rows = builder.execute_read(
        f'UNWIND $seeds AS s MATCH (e) WHERE s.type IN labels(e) AND toLower(e.name) = s.name '
        f'RETURN s.name AS name, labels(e)[0] AS label, {ENTITY_KEYS} AS id',
        {'seeds': [{'name': x.name.lower(), 'type': MedicalEntityType(x.type).value} for x in query.entities]})
    return rows


def inspect_cypher(retriever, query):
    cypher, params = retriever.build_parameterized_cypher(query, top_k=retriever.top_k)
    names = [x.name for x in query.entities]
    mode, _ = retriever._resolve_relationships(query)
    pattern = re.search(r'\[r:([A-Z_|]+)\]', cypher)
    rels = pattern.group(1).split('|') if pattern else []
    approved = {r.value for r in Neo4jRelationshipType} - {'SUPPORTED_BY'}
    check(not any(name.lower() in cypher.lower() for name in names), 'Entity value inserted into Cypher text')
    if mode == 'relationship':
        check(pattern and set(rels) <= approved and '*' not in pattern.group(0), 'Relationship pattern not restricted')
        check(set(params['rel_endpoints']) == set(rels), 'Direction parameters missing')
    else:
        check(pattern is None, 'Entity mode must not traverse relationships')
    check('$entity_specs' in cypher and 'LIMIT $top_k' in cypher, 'Missing query parameters')
    check([s['name'] for s in params['entity_specs']] == [n.strip().lower() for n in names], 'Parameter mismatch')
    check('filters' not in params, 'Unapplied parameters must not be sent to Neo4j')
    return {'cypher': cypher, 'parameters': params, 'traversed_types': rels, 'mode': mode}


def trace(builder, query, chunk_ids):
    """For each returned chunk: node exists, document matches, and a requested seed supports it."""
    seeds = [{'name': x.name.lower(), 'type': MedicalEntityType(x.type).value} for x in query.entities]
    rows = builder.execute_read(
        'UNWIND $ids AS id OPTIONAL MATCH (c:EvidenceChunk {chunk_id: id}) '
        'OPTIONAL MATCH (e)-[:SUPPORTED_BY]->(c) '
        'WITH id, c, collect(DISTINCT {label: labels(e)[0], name: e.name}) AS supporters '
        'RETURN id, c IS NOT NULL AS present, c.document_id AS document_id, supporters', {'ids': chunk_ids})
    supported = builder.execute_read(
        'UNWIND $seeds AS s MATCH (seed) WHERE s.type IN labels(seed) AND toLower(seed.name) = s.name '
        'MATCH (seed)-[:SUPPORTED_BY]->(c:EvidenceChunk) RETURN DISTINCT c.chunk_id AS id', {'seeds': seeds})
    allowed = {row['id'] for row in supported}
    return {row['id']: {'present': row['present'], 'document_id': row['document_id'],
                        'supported_by_matched_entity': row['id'] in allowed,
                        'supporting_entities': sorted(f"{s['label']}:{s['name']}" for s in row['supporters'] if s['name'])}
            for row in rows}


def run_query(retriever, builder, scenario, rows):
    qid, source, label, payload = scenario
    query = GraphQuery.model_validate(payload)
    cypher = inspect_cypher(retriever, query)
    timings, outputs = [], []
    for _ in range(REPEATS):
        started = time.perf_counter()
        outputs.append(retriever.retrieve(qid, query))
        timings.append((time.perf_counter() - started) * 1000)
    results = outputs[0]
    check(all([r.chunk_id for r in o] == [r.chunk_id for r in results] for o in outputs), f'{qid}: unstable')
    ids = [r.chunk_id for r in results]
    check(len(ids) <= retriever.top_k and len(ids) == len(set(ids)), f'{qid}: top-K or duplicates')
    check([r.retrieval_rank for r in results] == list(range(1, len(ids) + 1)), f'{qid}: ranks')
    for a, b in zip(results, results[1:]):
        check(a.retrieval_score > b.retrieval_score or
              (a.retrieval_score == b.retrieval_score and a.chunk_id < b.chunk_id), f'{qid}: ordering')
    traced = trace(builder, query, ids) if ids else {}
    labels = relationship_labels(builder, query)
    out = []
    for r in results:
        RetrievalResult.model_validate(r.model_dump())
        check(r.query_id == qid and r.retrieval_method == RetrievalMethod.GRAPH.value, f'{qid}: query ID or method')
        t = traced[r.chunk_id]
        row = rows.get(r.chunk_id)
        out.append({'rank': r.retrieval_rank, 'chunk_id': r.chunk_id, 'document_id': r.document_id,
                    'retrieval_score': r.retrieval_score, 'relationship_evidence': r.chunk_id in labels,
                    'neo4j_node': t['present'], 'neo4j_document_id': t['document_id'],
                    'supported_by_matched_entity': t['supported_by_matched_entity'],
                    'supporting_entities': t['supporting_entities'],
                    'supabase_resolved': row is not None,
                    'supabase_document_match': bool(row) and row['document_id'] == r.document_id == t['document_id'],
                    'excerpt': row['content'].split('\n', 1)[-1][:140] if row else None})
    metrics = None
    if labels:
        hits = [o['relationship_evidence'] for o in out]
        first = next((i + 1 for i, h in enumerate(hits) if h), None)
        metrics = {'precision_at_5': sum(hits[:5]) / 5, 'precision_at_10': sum(hits[:10]) / 10,
                   'recall_at_10': sum(hits[:10]) / len(labels), 'reciprocal_rank': 1 / first if first else 0.0}
    return {'query_id': qid, 'source_query_id': source, 'scenario': label, 'graph_query': query.model_dump(mode='json'),
            'matched_seeds': matched_seeds(builder, query), 'relationship_evidence_labels': labels,
            'results': out, 'returned': len(out), 'median_latency_ms': round(statistics.median(timings), 2),
            'mean_latency_ms': round(statistics.fmean(timings), 2), 'metrics': metrics,
            'generated_cypher': cypher['cypher'], 'cypher_parameters': cypher['parameters'],
            'traversed_types': cypher['traversed_types'], 'mode': cypher['mode']}


def expect(name, action, errors=(RetrievalError,), simulated=False):
    try:
        outcome = action()
    except errors as exc:
        return {'case': name, 'passed': True, 'simulated': simulated, 'behaviour': f'{type(exc).__name__}: {str(exc)[:140]}'}
    except Exception as exc:
        return {'case': name, 'passed': False, 'simulated': simulated, 'behaviour': f'Unexpected {type(exc).__name__}'}
    return {'case': name, 'passed': False, 'simulated': simulated, 'behaviour': f'No error; returned {outcome!r}'[:160]}


class StubBuilder:
    def __init__(self, rows):
        self.rows = rows

    def execute_read(self, cypher, parameters=None):
        return self.rows


def edge_cases(retriever, builder, config, valid_ids):
    cases = [
        expect('Empty entity list', lambda: retriever.retrieve('EDGE', {'entities': []})),
        expect('Invalid entity category', lambda: retriever.retrieve('EDGE', {'entities': [{'name': 'BRCA1', 'type': 'Gene'}]})),
        expect('Unsupported relationship type', lambda: retriever.retrieve('EDGE', {'entities': [CAD], 'relationships': ['CAUSES']})),
        expect('Unsafe Cypher in parameters', lambda: retriever.retrieve('EDGE', {'entities': [CAD], 'parameters': {'f': 'MATCH (n) DETACH DELETE n'}})),
        expect('Non-dict payload', lambda: retriever.retrieve('EDGE', 'Coronary Artery Disease')),
        expect('top_k = 0', lambda: retriever.retrieve('EDGE', {'entities': [CAD]}, top_k=0)),
        expect('top_k = -1', lambda: retriever.retrieve('EDGE', {'entities': [CAD]}, top_k=-1)),
    ]
    three = retriever.retrieve('EDGE', {'entities': [CAD]}, top_k=3)
    cases.append({'case': 'top_k = 3', 'passed': len(three) == 3, 'simulated': False, 'behaviour': f'Returned {len(three)}'})
    unknown = retriever.retrieve('EDGE', {'entities': [{'name': 'Kawasaki Disease', 'type': 'Disease'}]})
    cases.append({'case': 'Unknown entity / no matching evidence', 'passed': unknown == [], 'simulated': False,
                  'behaviour': f'Returned {len(unknown)} results'})
    before = graph_counts(builder)
    injected = retriever.retrieve('EDGE', {'entities': [{'name': "x' OR 1=1 // }) DETACH DELETE n", 'type': 'Disease'}]})
    cases.append({'case': 'Injection attempt in entity name', 'simulated': False,
                  'passed': injected == [] and graph_counts(builder) == before,
                  'behaviour': f'Returned {len(injected)} results; graph counts unchanged'})
    unreachable = dataclasses.replace(config, uri='neo4j+s://unreachable-curamind.databases.neo4j.io', connection_timeout=5)
    cases.append(expect('Missing Neo4j connection', lambda: GraphRetriever(
        graph_builder=GraphBuilder(connection_manager=Neo4jConnectionManager(unreachable))).retrieve('EDGE', {'entities': [CAD]})))
    failing = GraphRetriever(graph_builder=builder)
    failing.build_parameterized_cypher = lambda query, top_k: ('RETURN $missing_parameter AS x', {})
    cases.append(expect('Cypher execution failure (missing parameter)', lambda: failing.retrieve('EDGE', {'entities': [CAD]})))
    orphan = GraphRetriever(graph_builder=StubBuilder([{'chunk_id': 'CAD_DOC_999_CHUNK_001', 'document_id': 'CAD_DOC_999',
                                                       'matched_entities': 1, 'seed_hits': 1}])).retrieve('EDGE', {'entities': [CAD]})
    cases.append({'case': 'Missing EvidenceChunk reference (stubbed row) detected', 'simulated': True,
                  'passed': [r.chunk_id for r in orphan] == ['CAD_DOC_999_CHUNK_001'] and 'CAD_DOC_999_CHUNK_001' not in valid_ids,
                  'behaviour': 'Retriever passes rows through; Neo4j/Supabase cross-check flags the ID'})
    unlinked = builder.execute_read('MATCH (n) WHERE NOT n:EvidenceChunk AND NOT (n)-[:SUPPORTED_BY]->() RETURN count(n) AS c')[0]['c']
    stub_empty = GraphRetriever(graph_builder=StubBuilder([])).retrieve('EDGE', {'entities': [CAD]})
    cases.append({'case': 'Entity without SUPPORTED_BY', 'simulated': True, 'passed': stub_empty == [],
                  'behaviour': f'Live graph has {unlinked} such entities; stubbed empty evidence returned {len(stub_empty)} results'})
    restricted = GraphRetriever(graph_builder=builder)
    restricted.allowed_relationships = {'HAS_SYMPTOM'}
    blocked = restricted.retrieve('EDGE', {'entities': [CAD], 'relationships': ['TREATED_BY']})
    cases.append({'case': 'Requested relationship not in allow-list', 'passed': blocked == [], 'simulated': False,
                  'behaviour': f'Returned {len(blocked)} results instead of widening to other types'})
    return cases


def findings(retriever):
    revasc = {'entities': [{'name': 'Revascularization', 'type': 'Treatment'}], 'relationships': ['HAS_OUTCOME']}
    plain = [r.chunk_id for r in retriever.retrieve('F', revasc)]
    filtered = [r.chunk_id for r in retriever.retrieve('F', {**revasc, 'parameters': {'publication_year_min': '2025'}})]
    ignored = dict(retriever.last_ignored_parameters)
    supported_only = GraphQuery.model_validate({'entities': [CAD], 'relationships': ['SUPPORTED_BY']})
    mode, _ = retriever._resolve_relationships(supported_only)
    seed_only = [r.chunk_id for r in retriever.retrieve('F', supported_only, top_k=50)]
    no_rel = [r.chunk_id for r in retriever.retrieve('F', {'entities': [CAD]}, top_k=50)]
    return [
        {'finding': 'graph_query.parameters explicitly not applied and reported', 'observed': plain == filtered and ignored == {'publication_year_min': '2025'},
         'detail': f'Results unchanged ({plain}); last_ignored_parameters = {ignored}'},
        {'finding': 'SUPPORTED_BY-only request uses entity mode (no expansion)', 'observed': mode == 'entity' and seed_only == no_rel,
         'detail': f'Mode {mode}; returned the seed\'s own {len(seed_only)} evidence chunks, identical to a request with no relationships'},
    ]


def main():
    summary = {'stage': 'preflight'}
    try:
        check('**ALL KNOWLEDGE BASES CONSISTENT**' in (REPORTS / 'batch_2_5_consistency_report.md').read_text(encoding='utf-8'),
              'Batch 2.5 did not report consistent knowledge bases')
        env = test_environment()
        settings = schema.load_yaml_config(ROOT / 'config/settings.yaml')
        neo = confirmed_target(env, settings)
        builder = GraphBuilder(connection_manager=Neo4jConnectionManager(neo))
        retriever = GraphRetriever(graph_builder=builder)
        db = builder.execute_read('CALL db.info() YIELD name RETURN name')[0]['name']
        check(db.lower() == neo.database.lower(), 'Unexpected Neo4j database')
        labels = {r['l']: r['c'] for r in builder.execute_read('MATCH (n) UNWIND labels(n) AS l RETURN l, count(*) AS c')}
        types = {r['t']: r['c'] for r in builder.execute_read('MATCH ()-[r]->() RETURN type(r) AS t, count(*) AS c')}
        check(set(labels) == {e.value for e in MedicalEntityType} | {'EvidenceChunk'}, 'Unexpected node labels')
        check(set(types) <= {r.value for r in Neo4jRelationshipType} and types.get('SUPPORTED_BY', 0) > 0, 'Unexpected relationship types')
        check(retriever.max_hops == 1, 'Expected max_hops 1 (direct validated edges)')
        counts_before = graph_counts(builder)
        summary.update(neo4j_database_verified=True, tls=True, node_labels=labels, relationship_types=types,
                       graph_counts=counts_before, top_k=retriever.top_k, max_hops=retriever.max_hops)
        summary['supabase_project'] = check_project(env)
        source = {}
        _, expected = corpus.load_corpus(source)
        config = schema.pg_target(env)
        with closing(PostgresConnectionManager(config)) as manager:
            with manager.get_connection() as conn, conn.cursor() as cur:
                cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
                corpus.verify_target(conn, cur, config)
                loader = DatabaseLoader(connection_manager=corpus.TransactionConnection(conn))
                rows = {r['chunk_id']: r for r in loader.get_chunks_by_ids(sorted(expected['evidence_chunks']))}
        check(all(rows[k]['content'] == v[2] for k, v in expected['evidence_chunks'].items()), 'Supabase content mismatch')
        summary['stage'] = 'queries'
        results, failures = [], []
        for scenario in SCENARIOS:
            try:
                results.append(run_query(retriever, builder, scenario, rows))
            except Exception as exc:
                failures.append({'query_id': scenario[0], 'error': str(exc) if isinstance(exc, Failure) else type(exc).__name__})
        by_id = {r['query_id']: r for r in results}
        returned = [o for r in results for o in r['results']]
        trace_failures = [o['chunk_id'] for o in returned if not (o['neo4j_node'] and o['supported_by_matched_entity']
                          and o['supabase_resolved'] and o['supabase_document_match'])]
        relationship_queries = ['GRAPH_T1', 'GRAPH_T2', 'GRAPH_T3', 'GRAPH_T4', 'GRAPH_T6']
        requirements = [
            {'requirement': 'Only relationship evidence returned for single-relationship queries',
             'passed': all(all(o['relationship_evidence'] for o in by_id[q]['results']) for q in relationship_queries),
             'detail': {q: f"{sum(o['relationship_evidence'] for o in by_id[q]['results'])}/{by_id[q]['returned']}" for q in relationship_queries}},
            {'requirement': 'Relationship types without validated edges return no evidence',
             'passed': by_id['GRAPH_T5']['returned'] == 0 and by_id['GRAPH_T7']['returned'] == 0,
             'detail': f"DIAGNOSED_BY returned {by_id['GRAPH_T5']['returned']}; INTERACTS_WITH returned {by_id['GRAPH_T7']['returned']}"},
            {'requirement': 'Traversal stays on the seed entity\'s own edges (no sibling leakage)',
             'passed': set(o['chunk_id'] for o in by_id['GRAPH_T11']['results']) <= set(by_id['GRAPH_T11']['relationship_evidence_labels']),
             'detail': f"Chest Pain/HAS_SYMPTOM returned {by_id['GRAPH_T11']['returned']}; own edge evidence {by_id['GRAPH_T11']['relationship_evidence_labels']}"},
            {'requirement': 'Non-existent entity returns no evidence', 'passed': by_id['GRAPH_T10']['returned'] == 0,
             'detail': f"Returned {by_id['GRAPH_T10']['returned']}"},
        ]
        summary['stage'] = 'edge cases'
        edges = edge_cases(retriever, builder, neo, set(rows))
        other = findings(retriever)
        check(graph_counts(builder) == counts_before, 'Graph changed during testing')
        scored = [r['metrics'] for r in results if r['metrics']]
        summary.update(
            stage='complete', queries_executed=len(SCENARIOS), queries_failed=len(failures),
            queries_with_results=sum(1 for r in results if r['returned']),
            queries_without_results=sum(1 for r in results if not r['returned']),
            average_returned=round(statistics.fmean(r['returned'] for r in results), 3) if results else 0,
            mean_median_latency_ms=round(statistics.fmean(r['median_latency_ms'] for r in results), 2) if results else None,
            unique_returned_chunks=len({o['chunk_id'] for o in returned}), invalid_chunk_references=sorted(set(trace_failures)),
            unsupported_relationship_requests=2, labelled_queries=len(scored),
            mean_precision_at_5=round(statistics.fmean(m['precision_at_5'] for m in scored), 4) if scored else None,
            mean_precision_at_10=round(statistics.fmean(m['precision_at_10'] for m in scored), 4) if scored else None,
            mean_recall_at_10=round(statistics.fmean(m['recall_at_10'] for m in scored), 4) if scored else None,
            mrr=round(statistics.fmean(m['reciprocal_rank'] for m in scored), 4) if scored else None,
            edge_cases_passed=sum(c['passed'] for c in edges), edge_cases_total=len(edges),
            requirements_passed=sum(r['passed'] for r in requirements), requirements_total=len(requirements),
            graph_unchanged=True, failures=failures,
        )
        safe = not failures and not trace_failures and all(c['passed'] for c in edges) and all(f['observed'] for f in other)
        summary['safety_and_traceability_passed'] = safe
        summary['passed'] = safe and all(r['passed'] for r in requirements)
        write_json(OUTPUT_DIR / 'query_results.json', results)
        write_json(OUTPUT_DIR / 'edge_cases.json', edges)
        write_json(OUTPUT_DIR / 'requirements.json', {'requirements': requirements, 'findings': other})
        write_json(OUTPUT_DIR / 'summary.json', summary)
        print(json.dumps(summary, indent=2))
        return 0 if summary['passed'] else 1
    except Exception as exc:
        summary['error'] = str(exc) if isinstance(exc, (Failure, corpus.Stop)) else type(exc).__name__
        print(json.dumps(summary, indent=2))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
