"""Initialize only explicitly confirmed, empty CuraMind test targets.

Run with the repository virtual environment. Reads .env.test only. JSON on
stdout; exit 0 means both schemas verified, 2 means blocked, 1 means failed.
No model, data loader, retrieval pipeline or text generation is run.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sys
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values
from psycopg2.extensions import parse_dsn

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    # Do not bootstrap the application's development dotenv/file logger.
    logging.getLogger("curamind").addHandler(logging.NullHandler())
    logging.disable(logging.CRITICAL)

from src.contracts import Neo4jRelationshipType, load_yaml_config
from src.knowledge_base.database_loader import PostgresConnectionConfig, PostgresConnectionManager
from src.knowledge_base.entity_extractor import ENTITY_ID_PROPERTY
from src.knowledge_base.graph_builder import Neo4jConnectionConfig, Neo4jConnectionManager

# Reviewed, create-only schema files. Re-review DDL before changing these pins.
SQL_PIN = "c91b24c89183230391b7b1531c16a77f6e3547eab02476a105267514807ec3bb"
CYPHER_PIN = "846a84af9d1d52823d75b27146dbfde766bd3284d6dc80e01e2ecf95f0b184c8"
ENTITY_IDS = {label.value: prop for label, prop in ENTITY_ID_PROPERTY.items()}
GRAPH_IDS = {**ENTITY_IDS, "EvidenceChunk": "chunk_id"}
GRAPH_INDEXES = {**dict.fromkeys(ENTITY_IDS, "name"), "EvidenceChunk": "document_id"}
TABLES = {
    "documents": "document_id", "evidence_chunks": "chunk_id",
    "chunk_embeddings": "embedding_id", "patient_profiles": "patient_id",
    "patient_context": "context_id", "clinical_queries": "query_id",
    "retrieval_results": "retrieval_id", "evidence_ranking": "ranking_id",
}
UNIQUE = {
    ("documents", ("doi",)), ("chunk_embeddings", ("chunk_id",)),
    ("retrieval_results", ("query_id", "chunk_id", "retrieval_method")),
    ("evidence_ranking", ("query_id", "chunk_id")),
}


class Blocked(Exception):
    """Safe, constant message for the operator; never include driver details."""


def require(ok, message):
    if not ok:
        raise Blocked(message)


def reviewed(path, pin):
    content = path.read_text(encoding="utf-8-sig").strip()
    require(hashlib.sha256(content.encode()).hexdigest() == pin,
            "Schema differs from the reviewed create-only DDL. Review before applying.")
    return content


def sql_plan(settings):
    sql = reviewed(ROOT / settings["storage"]["postgres_schema_path"], SQL_PIN)
    dimension = settings["embedding"]["dimension"]
    ddl = re.sub(r"(?m)^\s*--.*$", "", sql)
    require(re.findall(r"\bVECTOR\((\d+)\)", ddl) == [str(dimension)],
            "Embedding dimension mismatch.")
    bodies = dict(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+) \((.*?)\n\);", ddl, re.S))
    require(bodies.keys() == TABLES.keys(), "Unexpected PostgreSQL tables.")
    foreign = set()
    for table, body in bodies.items():
        for column, target, key in re.findall(
            r"(?m)^\s*(\w+) [^\n]*REFERENCES (\w+)\((\w+)\)", body
        ):
            foreign.add((table, column, target, key))
    indexes = {}
    for name, table, method, columns in re.findall(
        r"CREATE INDEX IF NOT EXISTS (\w+)\s+ON (\w+)(?: USING (\w+))? \(([^)]+)\)", ddl
    ):
        keys = tuple(item.strip().split()[0] for item in columns.split(","))
        indexes[name] = (table, method or "btree", keys)
    require(len(foreign) == 8 and len(indexes) == 6, "Incomplete PostgreSQL plan.")
    return sql, dimension, foreign, indexes


def graph_plan(settings):
    raw = reviewed(ROOT / settings["storage"]["graph_schema_path"], CYPHER_PIN)
    ddl = re.sub(r"(?m)^\s*//.*$", "", raw)
    statements = [s.strip() for s in ddl.split(";") if s.strip()]
    ids = dict(re.findall(r"FOR \(n:(\w+)\) REQUIRE n\.(\w+) IS UNIQUE", ddl))
    indexes = dict(re.findall(r"FOR \(n:(\w+)\) ON \(n\.(\w+)\)", ddl))
    require(len(ENTITY_IDS) == 7 and ids == GRAPH_IDS and indexes == GRAPH_INDEXES,
            "Neo4j schema differs from the approved entity contracts.")
    require("SUPPORTED_BY" in raw and "SUPPORTED_BY" in {r.value for r in Neo4jRelationshipType},
            "Evidence relationship missing from graph contract.")
    return statements


def configuration(env, service):
    missing = []
    if env.get("CURAMIND_ENV") != "test":
        missing.append("CURAMIND_ENV=test")
    confirmation = f"CURAMIND_TEST_{service}_CONFIRMED"
    if env.get(confirmation) != "true":
        missing.append(confirmation + "=true (only after verifying the test target)")
    if service == "SUPABASE":
        if not env.get("SUPABASE_TEST_PROJECT_REF"):
            missing.append("SUPABASE_TEST_PROJECT_REF")
        if not (env.get("SUPABASE_DB_URL") or env.get("DATABASE_URL")):
            fields = ["POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD"]
            unset = [key for key in fields if not env.get(key)]
            if unset:
                missing.append("SUPABASE_DB_URL or DATABASE_URL or " + ", ".join(unset))
    else:
        missing.extend(key for key in ("NEO4J_URI", "NEO4J_USER", "NEO4J_PASSWORD", "NEO4J_DATABASE")
                       if not env.get(key))
    require(not missing, "Required: " + "; ".join(missing))


def pg_target(env):
    configuration(env, "SUPABASE")
    ref = env["SUPABASE_TEST_PROJECT_REF"]
    require(re.fullmatch(r"[a-z0-9]{20}", ref), "Invalid Supabase project reference.")
    require(not any(os.environ.get(k) for k in ("PGHOSTADDR", "PGSERVICE", "PGOPTIONS")),
            "Clear inherited libpq routing options before initialization.")
    cfg = PostgresConnectionConfig.from_settings(environ=env)
    if cfg.dsn:
        params = parse_dsn(cfg.dsn)
        required = {"host", "user", "password", "dbname"}
        require(cfg.dsn.startswith(("postgresql://", "postgres://"))
                and all(params.get(k) for k in required)
                and not params.keys() - required - {"port", "sslmode", "sslrootcert"},
                "Use a complete single-host PostgreSQL URI with only TLS options.")
        require(params.get("port", "5432") == "5432", "Use the direct or session endpoint.")
    direct = cfg.host == f"db.{ref}.supabase.co"
    pooled = (re.fullmatch(r"[a-z0-9-]+\.pooler\.supabase\.com", cfg.host)
              and re.fullmatch(r"[A-Za-z0-9_-]+\." + ref, cfg.user or ""))
    require((direct or pooled) and cfg.port == 5432 and cfg.database not in {"template0", "template1"},
            "Expected the pinned Supabase project via direct or session endpoint on 5432.")
    require(cfg.sslmode in {"require", "verify-ca", "verify-full"}, "TLS is required.")
    return cfg


def graph_target(env, settings):
    configuration(env, "NEO4J")
    uri = urlsplit(env["NEO4J_URI"])
    local = uri.hostname in {"localhost", "127.0.0.1", "::1"}
    require(uri.hostname and uri.username is None and uri.password is None
            and not uri.query and not uri.fragment and uri.path in {"", "/"}
            and (uri.scheme in {"neo4j+s", "bolt+s"} or
                 (local and uri.scheme in {"neo4j", "bolt", "neo4j+ssc", "bolt+ssc"})),
            "Use a TLS Neo4j endpoint or loopback, without embedded credentials.")
    require(env["NEO4J_DATABASE"].lower() != "system", "Refusing the system database.")
    neo = settings["database"]["neo4j"]
    return Neo4jConnectionConfig(
        uri=env["NEO4J_URI"], user=env["NEO4J_USER"], password=env["NEO4J_PASSWORD"],
        database=env["NEO4J_DATABASE"], connection_timeout=neo["connection_timeout"],
        max_connection_lifetime=neo["max_connection_lifetime"],
        schema_path=ROOT / settings["storage"]["graph_schema_path"],
    )


def empty_public_tables(cur):
    cur.execute("""
        SELECT relname, relkind FROM pg_class
        WHERE relnamespace = 'public'::regnamespace AND relkind IN ('r','p','v','m','f')
    """)
    tables = dict(cur.fetchall())
    require(all(t in TABLES and kind == 'r' for t, kind in tables.items()),
            "Refusing unrelated objects in the public schema.")
    for table in sorted(tables):
        # Names are restricted to the TABLES allowlist. Do not read row contents.
        cur.execute(f'LOCK TABLE public."{table}" IN SHARE MODE NOWAIT')
        cur.execute(f'SELECT EXISTS (SELECT 1 FROM public."{table}")')
        require(not cur.fetchone()[0], "Refusing a populated PostgreSQL schema.")
    return set(tables)


def verify_sql(cur, dimension, foreign, indexes):
    require(empty_public_tables(cur) == TABLES.keys(), "Missing tables.")
    cur.execute("""
        SELECT a.atttypmod, a.attnotnull, a.atttypid = 'vector'::regtype
        FROM pg_attribute a WHERE a.attrelid = 'public.chunk_embeddings'::regclass
        AND a.attname = 'embedding' AND NOT a.attisdropped
    """)
    require(cur.fetchone() == (dimension, True, True), "Wrong embedding column definition.")
    cur.execute("""
        SELECT t.relname, c.contype,
               ARRAY(SELECT a.attname FROM unnest(c.conkey) WITH ORDINALITY k(num,pos)
                     JOIN pg_attribute a ON a.attrelid=c.conrelid AND a.attnum=k.num ORDER BY k.pos),
               target.relname, ref.attname
        FROM pg_constraint c JOIN pg_class t ON c.conrelid=t.oid
        LEFT JOIN pg_class target ON target.oid=c.confrelid AND target.relnamespace=t.relnamespace
        LEFT JOIN pg_attribute ref ON ref.attrelid=target.oid AND ref.attnum=c.confkey[1]
        WHERE t.relnamespace='public'::regnamespace AND c.convalidated
    """)
    rows = cur.fetchall()
    primary = {t: cols[0] for t, kind, cols, _, _ in rows if kind == 'p' and len(cols) == 1}
    unique = {(t, tuple(cols)) for t, kind, cols, _, _ in rows if kind == 'u'}
    refs = {(t, cols[0], dest, key) for t, kind, cols, dest, key in rows
            if kind == 'f' and len(cols) == 1}
    require(primary == TABLES and UNIQUE <= unique and foreign == refs,
            "Primary, unique or foreign key mismatch.")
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
    actual = {name: (table, method, tuple(keys)) for name, table, method, keys, op in cur.fetchall()
              if method != 'hnsw' or op == 'vector_cosine_ops'}
    require(indexes.items() <= actual.items(), "Missing or incompatible PostgreSQL index.")


def postgres(env, settings, report):
    sql, dimension, foreign, indexes = sql_plan(settings)
    report["reviewed_plan"] = dict(tables=sorted(TABLES), foreign_keys=len(foreign),
                                   indexes=sorted(indexes), vector_dimension=dimension)
    cfg = pg_target(env)
    report["stage"] = "connect"
    with closing(PostgresConnectionManager(cfg)) as manager:
        with manager.get_connection() as conn, conn.cursor() as cur:
            require(conn.info.ssl_in_use and conn.info.host == cfg.host and conn.info.dbname == cfg.database,
                    "Live connection does not match the pinned TLS endpoint.")
            cur.execute("SELECT current_database(), current_setting('server_version')")
            database, version = cur.fetchone()
            require(database == cfg.database, "Wrong PostgreSQL database.")
            report.update(connected=True, server_version=version, tls=True, stage="empty target check")
            cur.execute("SET LOCAL search_path = public, extensions")
            cur.execute("SET LOCAL row_security = off")  # fail instead of silently hiding rows
            cur.execute("SET LOCAL lock_timeout = '5s'")
            cur.execute("SET LOCAL statement_timeout = '60s'")
            existing = empty_public_tables(cur)
            report["stage"] = "pgvector availability"
            cur.execute("SELECT installed_version FROM pg_available_extensions WHERE name='vector'")
            available = cur.fetchone()
            require(available is not None, "vector extension unavailable on the server.")
            report["pgvector_before"] = available[0] or "available, not enabled"
            # Pinned SQL starts with CREATE EXTENSION IF NOT EXISTS vector.
            report["stage"] = "create extension and schema in one transaction"
            cur.execute(sql)
            cur.execute("SELECT extversion FROM pg_extension WHERE extname='vector'")
            extension = cur.fetchone()
            require(extension is not None, "pgvector activation could not be verified.")
            # New Supabase public tables must not expose data via the public API.
            for table in sorted(TABLES.keys() - existing):
                cur.execute(f'ALTER TABLE public."{table}" ENABLE ROW LEVEL SECURITY')
            report["stage"] = "verify catalogs and emptiness"
            verify_sql(cur, dimension, foreign, indexes)
            report["stage"] = "commit"
    report.update(pgvector=extension[0], verified=True, empty=True, stage="complete")


def graph_empty(session):
    require(session.run("MATCH (n) RETURN 1 AS present LIMIT 1").single() is None,
            "Refusing a populated Neo4j graph.")


def graph(env, settings, report):
    statements = graph_plan(settings)
    report["reviewed_plan"] = dict(unique_ids=GRAPH_IDS, indexes=GRAPH_INDEXES,
                                   evidence_relationship="SUPPORTED_BY")
    cfg = graph_target(env, settings)
    report["stage"] = "connect"
    with closing(Neo4jConnectionManager(cfg)) as manager, manager.session() as session:
        target = session.run("CALL db.info() YIELD name RETURN name").single()
        require(target and target["name"].lower() == cfg.database.lower(), "Wrong Neo4j database.")
        report.update(connected=True, stage="empty graph check")
        graph_empty(session)
        edition = session.run("CALL dbms.components() YIELD edition RETURN edition LIMIT 1").single()
        enterprise = edition and edition["edition"].lower() == "enterprise"
        report["stage"] = "create graph schema"
        # Node-property existence constraints require Enterprise. Community
        # relies on the required ID and name fields in the application contracts.
        required = set(GRAPH_IDS.items()) | {(label, "name") for label in ENTITY_IDS}
        if enterprise:
            for label, prop in sorted(required):
                statements.append(f"CREATE CONSTRAINT cm_{label}_{prop}_required IF NOT EXISTS "
                                  f"FOR (n:{label}) REQUIRE n.{prop} IS NOT NULL")
        report["ddl_completed"] = 0
        for statement in statements:
            session.run(statement).consume()
            report["ddl_completed"] += 1
        report["stage"] = "verify Neo4j constraints and indexes"
        session.run("CALL db.awaitIndexes(60)").consume()
        constraints = session.run("SHOW CONSTRAINTS YIELD type, entityType, labelsOrTypes, properties")
        unique = set()
        present = set()
        for row in constraints:
            if row["entityType"] != "NODE" or len(row["properties"] or []) != 1:
                continue
            pair = (row["labelsOrTypes"][0], row["properties"][0])
            if row["type"] in {"UNIQUENESS", "NODE_UNIQUENESS", "NODE_PROPERTY_UNIQUENESS", "NODE_KEY"}:
                unique.add(pair)
            if row["type"] in {"NODE_PROPERTY_EXISTENCE", "NODE_KEY"}:
                present.add(pair)
        require(GRAPH_IDS.items() <= unique, "Missing unique node ID constraints.")
        if enterprise:
            require(required <= present, "Missing required property constraints.")
        indexes = session.run("SHOW INDEXES YIELD type, entityType, labelsOrTypes, properties, state")
        online = {(row["labelsOrTypes"][0], row["properties"][0]) for row in indexes
                  if row["state"] == "ONLINE" and row["type"] == "RANGE" and row["entityType"] == "NODE"
                  and len(row["properties"] or []) == 1}
        require(GRAPH_INDEXES.items() <= online, "Missing or offline Neo4j indexes.")
        session.run("EXPLAIN MATCH (n)-[:SUPPORTED_BY]->(c:EvidenceChunk) RETURN c.chunk_id").consume()
        graph_empty(session)
    report.update(verified=True, empty=True, stage="complete", supported_by="query plan only",
                  property_existence="database" if required <= present else "application contracts only")


def run(env):
    settings = load_yaml_config(ROOT / "config/settings.yaml")
    results = {}
    for name, initialize in (("supabase", postgres), ("neo4j", graph)):
        report = {"stage": "preflight", "connected": False, "verified": False}
        results[name] = report
        try:
            initialize(env, settings, report)
        except Blocked as exc:
            report.update(status="blocked", reason=str(exc))
        except Exception as exc:
            # Driver errors may contain passwords, query text or full URIs.
            report.update(status="failed", error_type=type(exc).__name__)
        else:
            report["status"] = "verified"
    statuses = {report["status"] for report in results.values()}
    return results, 1 if "failed" in statuses else 2 if "blocked" in statuses else 0


def main():
    path = ROOT / ".env.test"
    try:
        values = dotenv_values(path, encoding="utf-8-sig", interpolate=False) if path.is_file() else {}
        results, code = run({k: v for k, v in values.items() if v is not None})
    except Exception as exc:
        results, code = {"status": "failed", "stage": "configuration", "error_type": type(exc).__name__}, 1
    print(json.dumps({"test_config_present": path.is_file(), **results}, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
