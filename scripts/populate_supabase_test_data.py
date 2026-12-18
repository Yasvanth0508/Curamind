"""Batch 2.1 only: insert missing synthetic documents and chunks atomically.

The loaded rows are compared twice: under table locks before committing, then
again in a fresh read-only transaction. No vectors or graph writes are involved.
"""
import json
import logging
import sys
from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if not logging.getLogger('curamind').handlers:
    logging.getLogger('curamind').addHandler(logging.NullHandler())
if __name__ == '__main__':
    logging.disable(logging.CRITICAL)

from scripts import initialize_test_databases as schema
from scripts import validate_test_dataset as fixtures
from scripts.verify_test_infrastructure import check_project, test_environment
from src.contracts import DocumentMetadata, EvidenceChunk, PreprocessedCorpusBatch
from src.knowledge_base.database_loader import DatabaseLoader, PostgresConnectionManager

FIELDS = {
    'documents': ('document_id', 'title', 'document_type', 'source', 'publication_year', 'doi', 'source_url'),
    'evidence_chunks': ('chunk_id', 'document_id', 'content'),
}


class Stop(Exception):
    """Only non-sensitive, fixed messages are suitable for the report."""


def require(condition, message):
    if not condition:
        raise Stop(message)


class TransactionConnection:
    """Delegate both loader calls to one transaction owned by the outer manager."""

    def __init__(self, connection):
        self.connection = connection

    @contextmanager
    def get_connection(self):
        yield self.connection


def load_corpus(report):
    files = [fixtures.DATA / 'synthetic_documents.json', fixtures.DATA / 'synthetic_chunks.jsonl']
    hashes = {path.name: sha256(path.read_bytes()).hexdigest() for path in files}
    fixtures.validate()
    docs = fixtures.load_records(files[0].name, DocumentMetadata, 10, 'document_id')
    chunks = fixtures.load_records(files[1].name, EvidenceChunk, 25, 'chunk_id')
    corpus = PreprocessedCorpusBatch.model_validate({'documents': docs, 'chunks': chunks})
    models = {'documents': corpus.documents, 'evidence_chunks': corpus.chunks}
    expected = {}
    for table, raw in [('documents', docs), ('evidence_chunks', chunks)]:
        columns = FIELDS[table]
        expected[table] = {}
        for item, model in zip(raw, models[table], strict=True):
            row = tuple(item[field] for field in columns)
            require(row == tuple(getattr(model, field) for field in columns),
                    'Source fields would change during validation')
            expected[table][row[0]] = row
        require(len(expected[table]) == len(raw), 'Repeated source identifiers')
    require(all(sha256(path.read_bytes()).hexdigest() == hashes[path.name] for path in files),
            'Source changed during validation')
    report['source_sha256'] = hashes
    return models, expected


def verify_target(conn, cur, config):
    require(conn.info.ssl_in_use and conn.info.host == config.host and not conn.autocommit,
            'Connection, TLS or transaction mismatch')
    cur.execute("SET LOCAL search_path = public, pg_catalog")
    cur.execute("SET LOCAL row_security = off")
    cur.execute("SET LOCAL lock_timeout = '5s'")
    cur.execute("SET LOCAL statement_timeout = '30s'")
    cur.execute('SELECT current_database()')
    require(cur.fetchone()[0] == config.database == 'postgres', 'Expected test database postgres')
    cur.execute("""SELECT relname FROM pg_class WHERE relnamespace='public'::regnamespace
                   AND relkind IN ('r','p')""")
    require({row[0] for row in cur.fetchall()} == schema.TABLES.keys(), 'Unexpected public table set')
    cur.execute("""SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal
                   AND tgrelid IN ('public.documents'::regclass, 'public.evidence_chunks'::regclass)""")
    require(cur.fetchone()[0] == 0, 'Unexpected target trigger')
    cur.execute("""SELECT count(*) FROM pg_constraint c
                   JOIN pg_attribute a ON a.attrelid=c.conrelid AND a.attnum=c.conkey[1]
                   JOIN pg_attribute b ON b.attrelid=c.confrelid AND b.attnum=c.confkey[1]
                   WHERE c.conrelid='public.evidence_chunks'::regclass
                   AND c.confrelid='public.documents'::regclass AND c.contype='f'
                   AND c.convalidated AND cardinality(c.conkey)=1
                   AND a.attname='document_id' AND b.attname='document_id'""")
    require(cur.fetchone()[0] == 1, 'Document foreign key not verified')


def counts(cur):
    parts = [f'SELECT count(*) FROM public."{table}"' for table in schema.TABLES]
    cur.execute(' UNION ALL '.join(parts))
    return dict(zip(schema.TABLES, (row[0] for row in cur.fetchall()), strict=True))


def read_rows(cur, expected):
    current = {}
    for table, fields in FIELDS.items():
        cur.execute(f'SELECT {", ".join(fields)} FROM public."{table}" WHERE {fields[0]} = ANY(%s)',
                    (list(expected[table]),))
        rows = cur.fetchall()
        current[table] = {row[0]: row for row in rows}
        require(len(rows) == len(current[table]), 'Duplicate identifiers in database')
    return current


def compare(expected, current):
    conflicts = {}
    missing = {}
    for table, rows in expected.items():
        conflicts[table] = sorted(key for key, value in current[table].items() if rows[key] != value)
        missing[table] = rows.keys() - current[table].keys()
    return conflicts, missing


def verify_rows(cur, expected, before, additions):
    after = counts(cur)
    for table, previous in before.items():
        require(after[table] == previous + additions.get(table, 0), 'Unexpected table count change')
    require(read_rows(cur, expected) == expected, 'Stored records differ from input')
    cur.execute("""
        SELECT count(*), count(DISTINCT c.chunk_id), count(d.document_id)
        FROM public.evidence_chunks c LEFT JOIN public.documents d USING (document_id)
        WHERE c.chunk_id = ANY(%s)
    """, (list(expected['evidence_chunks']),))
    require(cur.fetchone() == (25, 25, 25), 'Missing, duplicate or unlinked evidence')
    return after


def populate(report):
    models, expected = load_corpus(report)
    report['stage'] = 'verify dedicated project'
    env = test_environment()
    config = schema.pg_target(env)
    report['project'] = check_project(env)
    require(config.database == env.get('POSTGRES_DB') == 'postgres', 'Unexpected database setting')
    with closing(PostgresConnectionManager(config)) as manager:
        with manager.get_connection() as conn, conn.cursor() as cur:
            verify_target(conn, cur, config)
            report.update(tls=True, database='postgres', stage='compare existing records')
            # The shared loader uses upserts. Block competing writes from comparison
            # through commit so a newly inserted key cannot become an update.
            cur.execute('LOCK TABLE public.documents, public.evidence_chunks IN SHARE ROW EXCLUSIVE MODE')
            before = counts(cur)
            current = read_rows(cur, expected)
            conflicts, missing = compare(expected, current)
            skipped = {table: len(current[table]) - len(conflicts[table]) for table in FIELDS}
            report.update(before=before, conflicts=conflicts, identical_skipped=skipped)
            require(not any(conflicts.values()), 'Conflicting IDs: no changes made')
            require(all(before[t] == len(current[t]) for t in FIELDS),
                    'Unrelated corpus rows found: no changes made')
            loader = DatabaseLoader(connection_manager=TransactionConnection(conn))
            inserted = {}
            for table, method in [('documents', loader.insert_documents),
                                  ('evidence_chunks', loader.insert_evidence_chunks)]:
                report['stage'] = 'insert ' + table
                pending = [model for model in models[table] if getattr(model, FIELDS[table][0]) in missing[table]]
                inserted[table] = method(pending) if pending else 0
                require(inserted[table] == len(missing[table]), 'Loader count mismatch')
            report['stage'] = 'check before commit'
            verify_rows(cur, expected, before, inserted)
            report['stage'] = 'commit'
        report.update(committed=True, inserted=inserted, stage='verify committed data')
        with manager.get_connection() as conn, conn.cursor() as cur:
            cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            verify_target(conn, cur, config)
            report['after'] = verify_rows(cur, expected, before, inserted)
    report.update(stage='complete', verified=True, matched={k: len(rows) for k, rows in expected.items()},
                  valid_chunk_links=25, duplicate_ids=0, failed_records=0)


def main():
    report = {'stage': 'validate inputs', 'committed': False, 'verified': False}
    try:
        populate(report)
    except Exception as exc:
        report['error'] = str(exc) if isinstance(exc, Stop) else type(exc).__name__
        if report['stage'] == 'commit':
            report['committed'] = 'unknown; verify before retrying'
        elif not report['committed']:
            report['inserted'] = dict.fromkeys(FIELDS, 0)
        report['conflict_count'] = sum(map(len, report.get('conflicts', {}).values()))
        if 'identical_skipped' in report and report['committed'] is False:
            report['not_loaded'] = {table: len_total - report['identical_skipped'][table]
                                    for table, len_total in [('documents', 10), ('evidence_chunks', 25)]}
        print(json.dumps(report, indent=2))
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
