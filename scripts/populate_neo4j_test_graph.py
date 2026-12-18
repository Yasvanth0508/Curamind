"""Batch 2.4: populate the confirmed synthetic Aura graph from Supabase evidence."""
import hashlib
import json
import logging
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if not logging.getLogger('curamind').handlers:
    logging.getLogger('curamind').addHandler(logging.NullHandler())
if __name__ == '__main__':
    logging.disable(logging.CRITICAL)

from neo4j import READ_ACCESS
from scripts import initialize_test_databases as schema
from scripts import populate_supabase_test_data as corpus
from scripts.build_bm25_test_index import read_source
from scripts.verify_test_infrastructure import graph as verify_graph_schema, test_environment
from src.contracts import GraphEvidenceLink
from src.knowledge_base.entity_extractor import ENTITY_ID_PROPERTY, RuleBasedEntityExtractor
from src.knowledge_base.graph_builder import GraphBuilder
from src.knowledge_base.relationship_extractor import RuleBasedRelationshipExtractor

TARGET_FINGERPRINT = 'e612e077e783097427af51a5dd8a0f1a3006db99c38868e191250a0724404b48'
REPORTS = ROOT / 'results/test/reports'
LABELS = list(ENTITY_ID_PROPERTY)
# Precision rejections from manual review of the extractor's 19 candidates.
REJECTED = {
    ('CAD_DOC_001_CHUNK_002', 'DIAGNOSED_BY', 'Chronic Coronary Syndrome', 'ECG'):
        'The sentence states evaluation, not diagnosis.',
    ('CAD_DOC_006_CHUNK_001', 'DIAGNOSED_BY', 'Coronary Artery Disease', 'Coronary Angiography'):
        'The sentence states assessment, not diagnosis.',
    ('CAD_DOC_004_CHUNK_003', 'INTERACTS_WITH', 'Aspirin', 'Clopidogrel'):
        'The source explicitly records co-administration and makes no interaction claim.',
}
EXPECTED_CANDIDATES = 19
EXPECTED_ACCEPTED = 16
require = corpus.require


def confirmed_target(env, settings):
    config = schema.graph_target(env, settings)
    address = urlsplit(config.uri)
    identity = f'{address.hostname}/{config.database}'.encode()
    require(address.scheme == 'neo4j+s' and env.get('CURAMIND_TEST_NEO4J_CONFIRMED') == 'true',
            'Expected confirmed encrypted Aura endpoint')
    require(hashlib.sha256(identity).hexdigest() == TARGET_FINGERPRINT,
            'Neo4j target differs from the confirmed test instance')
    return config


def as_names(record, names):
    return (record.chunk_id, record.relationship_type, names[record.source_id], names[record.target_id])


def prepare(chunks):
    entity_extractor = RuleBasedEntityExtractor()
    relationship_extractor = RuleBasedRelationshipExtractor()
    mentions = []
    candidates = []
    for chunk in chunks:
        extracted = entity_extractor.extract(chunk)
        require(len({item.entity_id for item in extracted}) == len(extracted), 'Repeated entity in chunk')
        for item in extracted:
            GraphEvidenceLink(entity_label=item.label, entity_id=item.entity_id,
                              chunk_id=chunk.chunk_id, document_id=chunk.document_id)
            require(item.chunk_id == chunk.chunk_id and item.document_id == chunk.document_id,
                    'Entity provenance mismatch')
        mentions.extend(extracted)
        candidates.extend(relationship_extractor.extract(extracted, chunk))
    names = {}
    labels = {}
    for item in mentions:
        require(names.setdefault(item.entity_id, item.name) == item.name, 'Entity ID name collision')
        require(labels.setdefault(item.entity_id, item.label) == item.label, 'Entity ID label collision')
    keys = [as_names(item, names) for item in candidates]
    require(len(candidates) == EXPECTED_CANDIDATES and len(set(keys)) == len(keys),
            'Extractor output changed; review before population')
    require(set(REJECTED) <= set(keys), 'Reviewed rejection no longer matches')
    accepted = [item for item, key in zip(candidates, keys, strict=True) if key not in REJECTED]
    require(len(accepted) == EXPECTED_ACCEPTED, 'Unexpected accepted count')
    for item in accepted:
        require(item.validation_status == 'validated' and item.supporting_sentence.strip(),
                'Relationship missing validated provenance')
    return mentions, candidates, accepted, names, labels


def graph_counts(session):
    query = """
    CALL () { MATCH (n) RETURN count(n) AS nodes }
    CALL () { MATCH ()-[r]->() RETURN count(r) AS relationships }
    RETURN nodes, relationships
    """
    return session.run(query).single().data()


def existing_plan(session, chunks, mentions, accepted, labels):
    chunk_rows = session.run("""
        UNWIND $ids AS id
        OPTIONAL MATCH (c:EvidenceChunk {chunk_id: id})
        RETURN id, c IS NOT NULL AS present, c.document_id AS document_id
    """, ids=[chunk.chunk_id for chunk in chunks]).data()
    existing_chunks = 0
    expected_docs = {chunk.chunk_id: chunk.document_id for chunk in chunks}
    for row in chunk_rows:
        if row['present']:
            require(row['document_id'] == expected_docs[row['id']], 'Evidence node conflict')
            existing_chunks += 1
    existing_entities = 0
    unique_entities = {item.entity_id: item for item in mentions}
    for entity_id, item in unique_entities.items():
        prop = ENTITY_ID_PROPERTY[item.label]
        row = session.run(f'MATCH (n:{item.label} {{{prop}: $id}}) RETURN n.name AS name',
                          id=entity_id).single()
        if row:
            require(row['name'] == item.name, 'Entity name conflict')
            existing_entities += 1
    return existing_chunks, existing_entities, len(unique_entities)


def verify(session, chunks, mentions, accepted, labels, names):
    ids = [chunk.chunk_id for chunk in chunks]
    docs = {chunk.chunk_id: chunk.document_id for chunk in chunks}
    rows = session.run('MATCH (c:EvidenceChunk) RETURN c.chunk_id AS id, c.document_id AS doc').data()
    require({row['id']: row['doc'] for row in rows} == docs and len(rows) == 25,
            'Graph evidence references do not exactly match Supabase')
    expected_entities = {item.entity_id: item for item in mentions}
    by_label = Counter(item.label for item in expected_entities.values())
    actual_by_label = {}
    for label in LABELS:
        prop = ENTITY_ID_PROPERTY[label]
        found = session.run(f'MATCH (n:{label.value}) RETURN n.{prop} AS id, n.name AS name').data()
        require(len(found) == len({row['id'] for row in found}), 'Duplicate entity IDs')
        for row in found:
            require(row['id'] in expected_entities and row['name'] == names[row['id']], 'Unexpected entity')
        actual_by_label[label.value] = len(found)
    require(actual_by_label == {label.value: by_label[label] for label in LABELS}, 'Entity count mismatch')
    expected_support = {(item.entity_id, item.chunk_id, item.document_id) for item in mentions}
    support = session.run("""
        MATCH (e)-[r:SUPPORTED_BY]->(c:EvidenceChunk)
        RETURN coalesce(e.disease_id, e.symptom_id, e.medication_id, e.treatment_id,
                        e.risk_id, e.test_id, e.outcome_id) AS entity,
               c.chunk_id AS chunk, c.document_id AS chunk_document, r.document_id AS document
    """).data()
    actual_support = {(row['entity'], row['chunk'], row['document']) for row in support}
    require(len(support) == len(actual_support) == len(expected_support) and actual_support == expected_support,
            'Unexpected, duplicate or missing evidence link')
    require(all(row['chunk_document'] == row['document'] for row in support), 'Evidence document mismatch')
    expected_relationships = {
        (r.relationship_type, r.source_id, r.target_id, r.chunk_id, r.document_id,
         r.supporting_sentence, r.validation_method, r.validation_status)
        for r in accepted
    }
    relationships = session.run("""
        MATCH (a)-[r]->(b) WHERE type(r) <> 'SUPPORTED_BY'
        RETURN type(r) AS type,
               coalesce(a.disease_id, a.medication_id, a.treatment_id) AS source,
               coalesce(b.symptom_id, b.medication_id, b.treatment_id, b.risk_id, b.test_id, b.outcome_id) AS target,
               r.chunk_id AS chunk, r.document_id AS document, r.supporting_sentence AS sentence,
               r.validation_method AS method, r.validation_status AS status
    """).data()
    actual_relationships = {tuple(row.values()) for row in relationships}
    require(len(relationships) == len(actual_relationships) == len(expected_relationships)
            and actual_relationships == expected_relationships, 'Medical relationship mismatch')
    for _, source, target, chunk, document, *_ in actual_relationships:
        require(chunk in docs and docs[chunk] == document, 'Invalid relationship provenance')
        require((source, chunk, document) in actual_support and (target, chunk, document) in actual_support,
                'Relationship endpoint lacks matching evidence')
    totals = graph_counts(session)
    require(totals == {'nodes': 25 + len(expected_entities),
                       'relationships': len(expected_support) + len(expected_relationships)},
            'Unexpected graph content')
    return {
        'evidence_nodes': len(rows), 'entity_nodes': len(expected_entities),
        'entities_by_label': actual_by_label, 'supported_by': len(support),
        'relationships_by_type': dict(Counter(row['type'] for row in relationships)), **totals,
    }


def populate(report):
    env = test_environment()
    settings = schema.load_yaml_config(ROOT / 'config/settings.yaml')
    config = confirmed_target(env, settings)
    source = {}
    chunks = read_source(source)
    digest = source['source_sha256']['synthetic_chunks.jsonl']
    require(all(digest in (REPORTS / name).read_text(encoding='utf-8') for name in
                ['batch_2_1_supabase_population_report.md', 'batch_2_3_bm25_population_report.md']),
            'Prerequisite reports do not match source')
    report.update(project=source['project'], chunks=len(chunks), source_sha256=digest)
    mentions, candidates, accepted, names, labels = prepare(chunks)
    unique = {item.entity_id: item for item in mentions}
    report.update(entity_mentions=len(mentions), unique_entities=len(unique),
                  extracted_by_label=dict(Counter(item.label for item in unique.values())),
                  no_entity_chunks=sorted({c.chunk_id for c in chunks} - {m.chunk_id for m in mentions}),
                  candidates=len(candidates), accepted=len(accepted), rejected=len(REJECTED))
    with closing(schema.Neo4jConnectionManager(config)) as manager:
        builder = GraphBuilder(connection_manager=manager)
        with manager.get_driver().session(database=config.database, default_access_mode=READ_ACCESS) as session:
            target = session.run('CALL db.info() YIELD name RETURN name').single()['name']
            require(target.lower() == config.database.lower(), 'Unexpected Neo4j database')
            before = graph_counts(session)
            existing_chunks, existing_entities, expected_entities = existing_plan(
                session, chunks, mentions, accepted, labels)
        if before['nodes'] or before['relationships']:
            with manager.get_driver().session(database=config.database, default_access_mode=READ_ACCESS) as session:
                report['repeat_verification'] = verify(session, chunks, mentions, accepted, labels, names)
            report.update(before=before, inserted_chunks=0, inserted_entities=0,
                          inserted_supported_by=0, inserted_relationships=0,
                          existing_chunks=existing_chunks, existing_entities=existing_entities,
                          stage='verified existing graph')
            return
        schema_report = {}
        verify_graph_schema(env, settings, schema_report)
        require(schema_report.get('nodes') == 0 and schema_report.get('relationships') == 0,
                'Graph changed before population')
        report.update(before=before, existing_chunks=0, existing_entities=0)
        report['stage'] = 'insert evidence chunk nodes'
        builder.upsert_evidence_chunk_nodes(chunks)
        report['stage'] = 'insert entities and evidence links'
        builder.upsert_entities(mentions)
        report['stage'] = 'insert validated relationships'
        builder.upsert_relationships(accepted)
        report['stage'] = 'verify graph'
        with manager.get_driver().session(database=config.database, default_access_mode=READ_ACCESS) as session:
            report['verification'] = verify(session, chunks, mentions, accepted, labels, names)
    report.update(inserted_chunks=25, inserted_entities=expected_entities,
                  inserted_supported_by=len(mentions), inserted_relationships=len(accepted), stage='complete')


if __name__ == '__main__':
    output = {'stage': 'verify targets'}
    try:
        populate(output)
    except Exception as exc:
        output['error'] = str(exc) if isinstance(exc, corpus.Stop) else type(exc).__name__
        print(json.dumps(output, indent=2))
        raise SystemExit(1) from None
    print(json.dumps(output, indent=2))
