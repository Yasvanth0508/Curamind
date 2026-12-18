"""Batch 1.4: read-only database checks and local configuration verification.

Run with the project Python. The initializer is imported for its configuration
and schema manifests only. No setup command or write transaction is executed.
"""
import json
import logging
import os
import subprocess
import sys
from contextlib import closing
from pathlib import Path

from dotenv import dotenv_values
from neo4j import READ_ACCESS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if not logging.getLogger("curamind").handlers:
    logging.getLogger("curamind").addHandler(logging.NullHandler())
if __name__ == "__main__":
    logging.disable(logging.CRITICAL)

from scripts import initialize_test_databases as schema
from src.contracts import (
    BM25ChunkMapping, EmbeddingConfig, EvidenceChunk, validate_chunk_belongs_to_document,
)
from src.knowledge_base.bm25_builder import BM25Config


class CheckFailure(Exception):
    """Only fixed, non-sensitive messages may be reported."""


def check(condition, message):
    if not condition:
        raise CheckFailure(message)


def test_environment():
    path = ROOT / ".env.test"
    check(path.is_file() and not path.is_symlink(), "Missing local test configuration")
    ignored = subprocess.run(["git", "check-ignore", "-q", "--", ".env.test"], cwd=ROOT, capture_output=True)
    tracked = subprocess.run(["git", "ls-files", "--", ".env.test"], cwd=ROOT, capture_output=True, check=True)
    check(ignored.returncode == 0 and not tracked.stdout, "Test configuration must be ignored and untracked")
    values = dotenv_values(path, encoding="utf-8-sig", interpolate=False)
    check(values.get("CURAMIND_ENV") == "test", "Unconfirmed test environment")
    return values


def check_project(env):
    # Compare the pinned project reference with the live Supabase organization listing.
    executable = ROOT / ".venv/Scripts/supabase.exe" if os.name == "nt" else "supabase"
    process = subprocess.run(
        [str(executable), "projects", "list", "-o", "json"], cwd=ROOT,
        capture_output=True, timeout=35, stdin=subprocess.DEVNULL,
    )
    check(process.returncode == 0, "Supabase project identity check needs CLI authentication")
    matches = [entry for entry in json.loads(process.stdout)
               if entry["ref"] == env["SUPABASE_TEST_PROJECT_REF"]]
    check(len(matches) == 1 and matches[0]["name"] == "curamind-part2-test",
          "Project identity mismatch")
    check(matches[0]["status"] == "ACTIVE_HEALTHY", "Test project not healthy")
    return matches[0]["name"]


def postgres(env, settings, report):
    cfg = schema.pg_target(env)
    report["project"] = check_project(env)
    _, dimension, foreign_keys, expected_indexes = schema.sql_plan(settings)
    with closing(schema.PostgresConnectionManager(cfg)) as manager:
        with manager.get_connection() as conn, conn.cursor() as cur:
            check(conn.info.ssl_in_use and conn.info.host == cfg.host, "Unexpected endpoint or TLS inactive")
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            cur.execute("SET LOCAL statement_timeout = '20s'")
            # Refuse silently filtered counts under row-level security.
            cur.execute("SET LOCAL row_security = off")
            cur.execute("""SELECT current_database(), current_setting('server_version'),
                                  current_setting('transaction_read_only')""")
            database, version, read_only = cur.fetchone()
            check(database == cfg.database and read_only == "on", "Database or read-only mode mismatch")
            report.update(tls=True, read_only=True, version=version)
            cur.execute("SELECT extversion FROM pg_extension WHERE extname='vector'")
            extension = cur.fetchone()
            check(extension, "Missing pgvector extension")
            report["pgvector"] = extension[0]
            cur.execute("""SELECT relname FROM pg_class WHERE relnamespace='public'::regnamespace
                           AND relkind IN ('r','p')""")
            found = {row[0] for row in cur.fetchall()}
            counts = {}
            for table in schema.TABLES:
                if table in found:
                    cur.execute(f'SELECT count(*) FROM public."{table}"')
                    counts[table] = cur.fetchone()[0]
            report["row_counts"] = counts
            report["unexpected_table_count"] = len(found - schema.TABLES.keys())
            check(found == schema.TABLES.keys(), "Missing or unexpected public tables")
            cur.execute("""
                SELECT a.atttypmod, a.attnotnull, t.typname, e.extname
                FROM pg_attribute a JOIN pg_type t ON t.oid=a.atttypid
                JOIN pg_depend d ON d.classid='pg_type'::regclass AND d.objid=t.oid AND d.deptype='e'
                JOIN pg_extension e ON d.refclassid='pg_extension'::regclass AND d.refobjid=e.oid
                WHERE a.attrelid='public.chunk_embeddings'::regclass AND a.attname='embedding'
                  AND NOT a.attisdropped
            """)
            check(cur.fetchone() == (dimension, True, 'vector', 'vector'), "Vector type or dimension mismatch")
            report["dimension"] = dimension
            cur.execute("""
                SELECT table_name, column_name, character_maximum_length
                FROM information_schema.columns WHERE table_schema='public'
                AND column_name IN ('chunk_id','document_id') AND data_type='character varying'
            """)
            widths = {(table, column): width for table, column, width in cur.fetchall()}
            expected_widths = {('documents', 'document_id'): 50, ('evidence_chunks', 'document_id'): 50,
                               ('evidence_chunks', 'chunk_id'): 80, ('chunk_embeddings', 'chunk_id'): 80}
            check(expected_widths.items() <= widths.items(), "Incompatible store identifier widths")
            report["id_limits"] = {"document_id": 50, "chunk_id": 80}
            cur.execute("""
                SELECT t.relname, c.contype, a.attname, target.relname, ref.attname
                FROM pg_constraint c JOIN pg_class t ON c.conrelid=t.oid
                JOIN pg_attribute a ON a.attrelid=t.oid AND a.attnum=c.conkey[1]
                LEFT JOIN pg_class target ON target.oid=c.confrelid AND target.relnamespace=t.relnamespace
                LEFT JOIN pg_attribute ref ON ref.attrelid=target.oid AND ref.attnum=c.confkey[1]
                WHERE t.relnamespace='public'::regnamespace AND c.convalidated
                  AND c.contype IN ('p','f') AND cardinality(c.conkey)=1
            """)
            keys = cur.fetchall()
            primary = {t: col for t, kind, col, _, _ in keys if kind == 'p'}
            refs = {(t, col, target, ref) for t, kind, col, target, ref in keys if kind == 'f'}
            check(primary == schema.TABLES and refs == foreign_keys, "Primary or foreign key mismatch")
            report.update(primary_keys=len(primary), foreign_keys=len(refs))
            cur.execute("""
                SELECT idx.relname, t.relname, am.amname,
                       ARRAY(SELECT a.attname FROM unnest(i.indkey) WITH ORDINALITY k(num,pos)
                             JOIN pg_attribute a ON a.attrelid=t.oid AND a.attnum=k.num ORDER BY k.pos),
                       op.opcname
                FROM pg_index i JOIN pg_class t ON t.oid=i.indrelid
                JOIN pg_class idx ON idx.oid=i.indexrelid JOIN pg_am am ON am.oid=idx.relam
                JOIN pg_opclass op ON op.oid=i.indclass[0]
                WHERE t.relnamespace='public'::regnamespace AND i.indisvalid AND i.indisready
                  AND i.indpred IS NULL AND i.indexprs IS NULL
            """)
            actual = {name: (t, method, tuple(cols)) for name, t, method, cols, op in cur.fetchall()
                      if method != 'hnsw' or op == 'vector_cosine_ops'}
            check(expected_indexes.items() <= actual.items(), "Missing or incompatible indexes")
            report["indexes"] = sorted(expected_indexes)
            check(not any(counts.values()), "Existing table data: inspect counts before population")


def graph(env, settings, report):
    cfg = schema.graph_target(env, settings)
    schema.graph_plan(settings)
    with closing(schema.Neo4jConnectionManager(cfg)) as manager:
        driver = manager.get_driver()
        check(driver.encrypted, "Expected encrypted Aura connection")
        with driver.session(database=cfg.database, default_access_mode=READ_ACCESS) as session:
            result = session.run("RETURN 1 AS ok")
            check(result.single(strict=True)["ok"] == 1 and result.consume().database == cfg.database,
                  "Neo4j database or authentication mismatch")
            report.update(tls=True, database_verified=True)
            report["nodes"] = session.run("MATCH (n) RETURN count(n) AS total").single()["total"]
            report["relationships"] = session.run("MATCH ()-[r]->() RETURN count(r) AS total").single()["total"]
            constraints = session.run("SHOW CONSTRAINTS YIELD type, entityType, labelsOrTypes, properties")
            unique = set()
            present = set()
            for row in constraints:
                if row['entityType'] != 'NODE' or len(row['properties'] or []) != 1:
                    continue
                pair = (row['labelsOrTypes'][0], row['properties'][0])
                if row['type'] in {'UNIQUENESS','NODE_UNIQUENESS','NODE_PROPERTY_UNIQUENESS','NODE_KEY'}:
                    unique.add(pair)
                if row['type'] in {'NODE_PROPERTY_EXISTENCE','NODE_KEY'}:
                    present.add(pair)
            required = set(schema.GRAPH_IDS.items()) | {(label, 'name') for label in schema.ENTITY_IDS}
            check(schema.GRAPH_IDS.items() <= unique and required <= present,
                  "Missing unique IDs or required node properties")
            indexes = session.run('SHOW INDEXES YIELD type, entityType, labelsOrTypes, properties, state')
            online = {(r['labelsOrTypes'][0], r['properties'][0]) for r in indexes
                      if r['type'] == 'RANGE' and r['state'] == 'ONLINE' and r['entityType'] == 'NODE'
                      and len(r['properties'] or []) == 1}
            check(schema.GRAPH_INDEXES.items() <= online, "Missing online entity or evidence index")
            report.update(labels=sorted(schema.ENTITY_IDS), unique_ids=len(schema.GRAPH_IDS),
                          required_properties=len(required), explicit_indexes=len(schema.GRAPH_INDEXES))
            summary = session.run('EXPLAIN MATCH (n)-[r:SUPPORTED_BY]->(c:EvidenceChunk) '
                                  'RETURN c.chunk_id, c.document_id, r.document_id').consume()
            check(summary.plan is not None, "Evidence link planning failed")
            report["supported_by"] = "EXPLAIN only"
            check(not (report['nodes'] or report['relationships']), "Existing graph data: review counts")


def storage(env, settings, report):
    embedding = EmbeddingConfig.model_validate(settings['embedding'])
    retrieval = schema.load_yaml_config(ROOT / 'config/retrieval.yaml')['retrieval']
    check(embedding.distance_metric == retrieval['semantic']['distance_metric'] == 'cosine',
          'Embedding distance mismatch')
    report.update(embedding_model=embedding.model_name, dimension=embedding.dimension,
                  distance=embedding.distance_metric)
    corpus = ROOT / env['TEST_DATA_DIR'] / 'synthetic_chunks.jsonl'
    check(corpus.resolve().parent == ROOT / 'data/test', 'Unexpected fixture path')
    rows = [EvidenceChunk.model_validate_json(line) for line in corpus.read_text(encoding='utf-8').splitlines()]
    ids = [row.chunk_id for row in rows]
    for row in rows:
        validate_chunk_belongs_to_document(row.chunk_id, row.document_id)
    check(len(ids) == 25 and BM25ChunkMapping(index_to_chunk_id=ids).index_to_chunk_id == ids,
          'Chunk mapping contract failed')
    report.update(checked_chunk_ids=len(ids), max_chunk_id=max(map(len, ids)),
                  max_document_id=max(len(row.document_id) for row in rows))
    cfg = BM25Config.from_settings()
    for key in ('index_path', 'mapping_path'):
        target = getattr(cfg, key).resolve()
        check(target == (ROOT / settings['storage']['bm25_' + key]).resolve()
              == (ROOT / retrieval['bm25'][key]).resolve(), 'BM25 configuration mismatch')
        check(target.parent == ROOT / 'storage/bm25', 'Unexpected BM25 location')
        check(not target.exists(), 'BM25 artifact already exists; left untouched')
        parent = target.parent if target.parent.is_dir() else target.parent.parent
        check(not target.parent.is_file() and parent.is_dir() and os.access(parent, os.W_OK),
              'BM25 parent directory unavailable')
        report[key] = target.relative_to(ROOT).as_posix()
    report['directory_exists'] = cfg.index_path.parent.is_dir()
    report['artifacts_present'] = False


def verify():
    settings = schema.load_yaml_config(ROOT / 'config/settings.yaml')
    env = test_environment()
    results = {}
    for name, operation in [('storage', storage), ('supabase', postgres), ('neo4j', graph)]:
        entry = {}
        results[name] = entry
        try:
            operation(env, settings, entry)
        except CheckFailure as error:
            entry.update(ok=False, reason=str(error))
        except Exception as error:
            # Never echo driver errors, environment values or URI fragments.
            entry.update(ok=False, reason=type(error).__name__)
        else:
            entry['ok'] = True
    return results


if __name__ == '__main__':
    try:
        results = verify()
    except Exception as error:
        print('Configuration verification failed:', type(error).__name__, file=sys.stderr)
        raise SystemExit(1) from None
    print(json.dumps(results, indent=2))
    raise SystemExit(0 if all(entry['ok'] for entry in results.values()) else 1)
