"""Confirmed test-store connections for the web application (read-only use)."""
from __future__ import annotations

import hashlib
import json
import os
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from dotenv import dotenv_values
from psycopg2.extensions import parse_dsn

from src.contracts import load_yaml_config
from src.knowledge_base.database_loader import PostgresConnectionConfig, PostgresConnectionManager
from src.knowledge_base.graph_builder import GraphBuilder, Neo4jConnectionConfig, Neo4jConnectionManager

ROOT = Path(__file__).resolve().parents[2]
TRUE = {'1', 'true', 'yes'}


class StoreConfigurationError(RuntimeError):
    """Raised when the configured stores are not the confirmed test targets."""


def require(condition: Any, message: str) -> None:
    if not condition:
        raise StoreConfigurationError(message)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# Settings the deployed service may take from process environment variables (platform secrets).
ENV_KEYS = ('CURAMIND_', 'SUPABASE_', 'DATABASE_URL', 'POSTGRES_', 'NEO4J_', 'GEMINI_', 'LOG_LEVEL', 'TEST_')


def load_environment(env_file: Path) -> dict[str, str]:
    """Settings from the env file (local) and/or process environment (deployed; overrides the file)."""
    env = {k: v for k, v in dotenv_values(env_file, interpolate=False).items() if v is not None} if env_file.is_file() else {}
    env.update({k: v for k, v in os.environ.items() if k.startswith(ENV_KEYS) and v})
    require(env, 'No configuration found (env file or environment variables)')
    require(env.get('CURAMIND_ENV') == 'test', 'Only the confirmed test environment is supported')
    return env


class ReadOnlyPostgres(PostgresConnectionManager):
    """Pooled connections forced into read-only sessions."""

    @contextmanager
    def get_connection(self) -> Iterator[Any]:
        with super().get_connection() as conn:
            if conn.readonly is not True:
                conn.set_session(readonly=True)
            yield conn


def confirmed_postgres_config(env: dict[str, str]) -> PostgresConnectionConfig:
    """Connection settings, only when they point at the confirmed Supabase test project."""
    require(env.get('CURAMIND_TEST_SUPABASE_CONFIRMED', '').lower() in TRUE, 'Supabase test target not confirmed')
    config = PostgresConnectionConfig.from_settings(environ=env)
    ref = env.get('SUPABASE_TEST_PROJECT_REF')
    require(config.dsn and ref, 'Incomplete Supabase settings')
    opts = parse_dsn(config.dsn)
    host = opts.get('host', '')
    require(host == f'db.{ref}.supabase.co' or (host.endswith('.pooler.supabase.com') and opts.get('user') == f'postgres.{ref}'),
            'Supabase host does not match the confirmed test project')
    require(not opts.get('hostaddr'), 'Unexpected Supabase routing option')
    return config


def postgres(env: dict[str, str]) -> ReadOnlyPostgres:
    return ReadOnlyPostgres(confirmed_postgres_config(env))


def neo4j(env: dict[str, str]) -> GraphBuilder:
    require(env.get('CURAMIND_TEST_NEO4J_CONFIRMED', '').lower() in TRUE, 'Neo4j test target not confirmed')
    keys = ('NEO4J_URI', 'NEO4J_USER', 'NEO4J_PASSWORD', 'NEO4J_DATABASE')
    require(all(env.get(k) for k in keys), 'Incomplete Neo4j settings')
    settings = load_yaml_config(ROOT / 'config/settings.yaml')
    neo = settings['database']['neo4j']
    config = Neo4jConnectionConfig(
        uri=env['NEO4J_URI'], user=env['NEO4J_USER'], password=env['NEO4J_PASSWORD'],
        database=env['NEO4J_DATABASE'], connection_timeout=float(neo.get('connection_timeout', 15)),
        max_connection_lifetime=float(neo.get('max_connection_lifetime', 3600)),
        schema_path=ROOT / settings['storage']['graph_schema_path'],
    )
    return GraphBuilder(Neo4jConnectionManager(config))


@dataclass(frozen=True)
class Snapshot:
    directory: Path
    manifest_sha256: str
    chunks_sha256: str
    chunks: int
    documents: int


def verify_snapshot() -> Snapshot:
    """Check the active corpus, BM25 artifacts and model revision against recorded digests."""
    meta = ROOT / 'data/corpus/metadata'
    active = json.loads((meta / 'active_corpus.json').read_bytes())
    folder = ROOT / 'data/corpus' / active['directory']
    gate = folder / 'eligibility_manifest.json'
    require(digest(gate) == active['manifest_sha256'], 'Active corpus manifest changed')
    for name, expected in json.loads(gate.read_bytes())['files'].items():
        require(digest(folder / name) == expected, f'Active corpus file changed: {name}')
    chunks_sha = digest(folder / 'chunks.jsonl')
    bm25 = json.loads((meta / 'bm25_manifest.json').read_bytes())
    require(bm25['sha256'] == chunks_sha and bm25['indexed'] == active['chunks'], 'BM25 index built from another corpus')
    for name, expected in bm25['digests'].items():
        require(digest(ROOT / 'storage/bm25' / name) == expected, f'BM25 artifact changed: {name}')
    embedding = json.loads((meta / 'embedding_manifest.json').read_bytes())
    model = ROOT / 'models/huggingface/hub' / ('models--' + embedding['model'].replace('/', '--'))
    require((model / 'refs/main').read_text().strip() == embedding['revision'], 'Embedding model revision changed')
    validation = json.loads((meta / 'cross_store_validation_manifest.json').read_bytes())
    require(validation['verdict'].startswith('PASS') and not validation['errors'], 'Cross-store validation not passing')
    return Snapshot(folder, active['manifest_sha256'], chunks_sha, active['chunks'], active['documents'])


def configure_offline_models() -> None:
    os.environ.setdefault('HF_HOME', str(ROOT / 'models/huggingface'))
    os.environ.setdefault('HF_HUB_CACHE', str(ROOT / 'models/huggingface/hub'))
    os.environ.setdefault('HF_HUB_OFFLINE', '1')
    os.environ.setdefault('TRANSFORMERS_OFFLINE', '1')
