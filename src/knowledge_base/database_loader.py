"""PostgreSQL / Supabase + pgvector connection and data access infrastructure.

Provides lazy connection pool management, SQL execution utilities, relational
evidence access, and pgvector insertion/similarity-search interfaces aligned
with Docs/DB-design.md. Does not initialize tables or connect on import.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

import psycopg2
from dotenv import load_dotenv
from psycopg2.extensions import parse_dsn
from psycopg2.extras import RealDictCursor, execute_values
from psycopg2.pool import ThreadedConnectionPool

from src.contracts import (
    ChunkEmbeddingRecord,
    ConfigurationError,
    DatabaseConnectionError,
    DocumentMetadata,
    EmbeddingConfig,
    EvidenceChunk,
    StorageAlignmentError,
    load_yaml_config,
)
from src.logging_config import get_logger

DEFAULT_SETTINGS_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "settings.yaml"
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

logger = get_logger("knowledge_base.database_loader")


@dataclass(frozen=True)
class PostgresConnectionConfig:
    """Resolved PostgreSQL / Supabase connection settings."""

    host: str
    port: int
    database: str
    user: str | None
    password: str | None = field(repr=False)
    sslmode: str
    dsn: str | None = field(repr=False)
    min_connections: int
    max_connections: int
    connect_timeout: int
    schema_path: Path

    @classmethod
    def from_settings(
        cls,
        settings_path: Path | str | None = None,
        *,
        environ: Mapping[str, str] | None = None,
    ) -> PostgresConnectionConfig:
        """An explicit environment never inherits development credentials."""
        if environ is None:
            load_dotenv()
            environ = os.environ
        cfg_path = Path(settings_path) if settings_path else DEFAULT_SETTINGS_PATH
        settings = load_yaml_config(cfg_path)
        pg_cfg = settings.get("database", {}).get("postgres")
        if not isinstance(pg_cfg, dict):
            raise ConfigurationError("Missing 'database.postgres' configuration in settings.yaml.")

        storage_cfg = settings.get("storage", {})
        schema_rel = storage_cfg.get("postgres_schema_path", "storage/postgres/schema.sql")
        schema_path = Path(schema_rel)
        if not schema_path.is_absolute():
            schema_path = PROJECT_ROOT / schema_path

        dsn = (
            environ.get(pg_cfg.get("supabase_url_env", "SUPABASE_DB_URL"))
            or environ.get(pg_cfg.get("url_env", "DATABASE_URL"))
            or None
        )
        try:
            params = parse_dsn(dsn) if dsn else {}
        except psycopg2.Error:
            raise ConfigurationError("Invalid PostgreSQL connection string.") from None

        def option(key: str, default: str = "") -> str:
            env_key = pg_cfg.get(f"{key}_env", "POSTGRES_DB" if key == "database" else f"POSTGRES_{key.upper()}")
            return environ.get(env_key) or pg_cfg.get(f"default_{key}", default)

        host = params.get("host") or option("host", "localhost")
        port = int(params.get("port") or option("port", "5432"))
        database = params.get("dbname") or option("database", "curamind")
        user = params.get("user") or option("user") or None
        password = params.get("password") or option("password") or None
        sslmode = params.get("sslmode") or option("sslmode", "prefer")
        if any(h.lower().rstrip(".").endswith((".supabase.co", ".supabase.com"))
               for h in host.split(",")):
            if sslmode not in {"require", "verify-ca", "verify-full"}:
                sslmode = "require"

        return cls(
            host=host,
            port=port,
            database=database,
            user=user,
            password=password,
            sslmode=sslmode,
            dsn=dsn,
            min_connections=int(pg_cfg.get("min_connections", 1)),
            max_connections=int(pg_cfg.get("max_connections", 5)),
            connect_timeout=int(pg_cfg.get("connect_timeout", 10)),
            schema_path=schema_path,
        )

    def build_connect_kwargs(self) -> dict[str, Any]:
        """Validate credentials at connection time and return psycopg2 kwargs."""
        if self.dsn:
            kwargs = {"dsn": self.dsn, "connect_timeout": self.connect_timeout}
            if self.sslmode in {"require", "verify-ca", "verify-full"}:
                kwargs["sslmode"] = self.sslmode
            return kwargs
        if not self.user or not self.password:
            raise ConfigurationError(
                "Missing PostgreSQL credentials. Set SUPABASE_DB_URL, DATABASE_URL or POSTGRES_USER/POSTGRES_PASSWORD."
            )
        return {
            "host": self.host,
            "port": self.port,
            "dbname": self.database,
            "user": self.user,
            "password": self.password,
            "sslmode": self.sslmode,
            "connect_timeout": self.connect_timeout,
        }


class PostgresConnectionManager:
    """Lazy ThreadedConnectionPool manager for PostgreSQL / Supabase."""

    def __init__(self, config: PostgresConnectionConfig | None = None) -> None:
        self.config = config or PostgresConnectionConfig.from_settings()
        self._pool: ThreadedConnectionPool | None = None

    def _ensure_pool(self) -> ThreadedConnectionPool:
        if self._pool is None:
            kwargs = self.config.build_connect_kwargs()
            try:
                self._pool = ThreadedConnectionPool(
                    self.config.min_connections,
                    self.config.max_connections,
                    **kwargs,
                )
                logger.info("Initialized PostgreSQL connection pool.")
            except psycopg2.Error:
                raise DatabaseConnectionError(
                    "Failed to initialize PostgreSQL connection pool. Check endpoint, TLS and credentials."
                ) from None
        return self._pool

    @contextmanager
    def get_connection(self) -> Iterator[Any]:
        """Borrow a pooled connection with commit/rollback transaction management."""
        pool = self._ensure_pool()
        conn = None
        try:
            conn = pool.getconn()
            yield conn
            conn.commit()
        except psycopg2.Error as exc:
            if conn is not None:
                conn.rollback()
            raise DatabaseConnectionError(f"PostgreSQL query failed (SQLSTATE {exc.pgcode or 'unknown'}).") from None
        except Exception:
            if conn is not None:
                conn.rollback()
            raise
        finally:
            if conn is not None:
                pool.putconn(conn)

    def health_check(self) -> bool:
        """Verify live PostgreSQL connectivity and pgvector availability."""
        with self.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1;")
                cur.fetchone()
        return True

    def close(self) -> None:
        """Close all pooled PostgreSQL connections."""
        if self._pool is not None:
            self._pool.closeall()
            self._pool = None
            logger.info("Closed PostgreSQL connection pool.")


def format_vector_literal(embedding: Sequence[float], expected_dimension: int) -> str:
    """Validate embedding dimension and format as a pgvector literal '[x1,x2,...]'."""
    if len(embedding) != expected_dimension:
        raise StorageAlignmentError(
            f"Embedding dimension mismatch: expected {expected_dimension}, got {len(embedding)}."
        )
    return "[" + ",".join(f"{float(v):.8f}" for v in embedding) + "]"


class DatabaseLoader:
    """Reusable SQL execution, relational evidence, and pgvector access layer."""

    def __init__(
        self,
        connection_manager: PostgresConnectionManager | None = None,
        settings_path: Path | str | None = None,
    ) -> None:
        self.conn_manager = connection_manager or PostgresConnectionManager(
            PostgresConnectionConfig.from_settings(settings_path)
        )
        cfg_path = Path(settings_path) if settings_path else DEFAULT_SETTINGS_PATH
        settings = load_yaml_config(cfg_path)
        self.embedding_config = EmbeddingConfig.model_validate(settings["embedding"])

    def load_schema_sql(self) -> str:
        """Read storage/postgres/schema.sql without executing it."""
        schema_path = self.conn_manager.config.schema_path
        if not schema_path.exists():
            raise ConfigurationError(f"PostgreSQL schema file not found: {schema_path}")
        return schema_path.read_text(encoding="utf-8")

    def execute_query(
        self,
        sql: str,
        params: Sequence[Any] | dict[str, Any] | None = None,
        fetch: LiteralFetch = "none",
    ) -> list[dict[str, Any]]:
        """Execute a parameterized SQL statement with optional row fetching."""
        with self.conn_manager.get_connection() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(sql, params)
                if fetch == "one":
                    row = cur.fetchone()
                    return [dict(row)] if row is not None else []
                if fetch == "all":
                    return [dict(row) for row in cur.fetchall()]
                return []

    def execute_batch(
        self,
        sql: str,
        rows: Sequence[tuple[Any, ...]],
        page_size: int = 100,
    ) -> int:
        """Execute a parameterized batch insert/upsert using psycopg2.extras.execute_values."""
        if not rows:
            return 0
        with self.conn_manager.get_connection() as conn:
            with conn.cursor() as cur:
                execute_values(cur, sql, rows, page_size=page_size)
        return len(rows)

    def insert_documents(self, documents: Sequence[DocumentMetadata]) -> int:
        """Upsert clinical document metadata records into `documents`."""
        sql = """
            INSERT INTO documents (
                document_id, title, document_type, source, publication_year, doi, source_url
            ) VALUES %s
            ON CONFLICT (document_id) DO UPDATE SET
                title = EXCLUDED.title,
                document_type = EXCLUDED.document_type,
                source = EXCLUDED.source,
                publication_year = EXCLUDED.publication_year,
                doi = EXCLUDED.doi,
                source_url = EXCLUDED.source_url;
        """
        rows = [
            (
                doc.document_id,
                doc.title,
                doc.document_type,
                doc.source,
                doc.publication_year,
                doc.doi,
                doc.source_url,
            )
            for doc in documents
        ]
        return self.execute_batch(sql, rows)

    def insert_evidence_chunks(self, chunks: Sequence[EvidenceChunk]) -> int:
        """Upsert preprocessed clinical evidence chunks into `evidence_chunks`."""
        sql = """
            INSERT INTO evidence_chunks (chunk_id, document_id, content)
            VALUES %s
            ON CONFLICT (chunk_id) DO UPDATE SET
                document_id = EXCLUDED.document_id,
                content = EXCLUDED.content;
        """
        rows = [(c.chunk_id, c.document_id, c.content) for c in chunks]
        return self.execute_batch(sql, rows)

    def insert_chunk_embeddings(self, embeddings: Sequence[ChunkEmbeddingRecord]) -> int:
        """Upsert pgvector embeddings into `chunk_embeddings` with dimension validation."""
        sql = """
            INSERT INTO chunk_embeddings (chunk_id, embedding)
            VALUES %s
            ON CONFLICT (chunk_id) DO UPDATE SET
                embedding = EXCLUDED.embedding;
        """
        dim = self.embedding_config.dimension
        rows = [
            (rec.chunk_id, format_vector_literal(rec.embedding, dim))
            for rec in embeddings
        ]
        with self.conn_manager.get_connection() as conn:
            with conn.cursor() as cur:
                execute_values(
                    cur,
                    sql,
                    rows,
                    template="(%s, %s::vector)",
                    page_size=100,
                )
        return len(rows)

    def similarity_search(
        self,
        query_embedding: Sequence[float],
        top_k: int = 10,
        min_similarity: float = 0.0,
        ef_search: int | None = None,
    ) -> list[dict[str, Any]]:
        """Interface for pgvector cosine similarity search over `chunk_embeddings`.

        When ef_search is given, hnsw.ef_search is set for this transaction only.
        """
        if top_k <= 0:
            raise ValueError(f"top_k must be positive, got {top_k}")
        if ef_search is not None and (isinstance(ef_search, bool) or not isinstance(ef_search, int) or ef_search <= 0):
            raise ValueError(f"ef_search must be a positive integer, got {ef_search!r}")
        vector_lit = format_vector_literal(query_embedding, self.embedding_config.dimension)
        sql = """
            SELECT
                ec.chunk_id,
                ec.document_id,
                ec.content,
                d.title,
                d.document_type,
                d.source,
                d.publication_year,
                d.source_url,
                1 - (ce.embedding <=> %s::vector) AS similarity
            FROM chunk_embeddings ce
            JOIN evidence_chunks ec ON ec.chunk_id = ce.chunk_id
            JOIN documents d ON d.document_id = ec.document_id
            WHERE (1 - (ce.embedding <=> %s::vector)) >= %s
            ORDER BY ce.embedding <=> %s::vector ASC
            LIMIT %s;
        """
        params = (vector_lit, vector_lit, float(min_similarity), vector_lit, int(top_k))
        if ef_search is None:
            return self.execute_query(sql, params=params, fetch="all")
        with self.conn_manager.get_connection() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute("SELECT set_config('hnsw.ef_search', %s, true);", (str(ef_search),))
                cur.execute(sql, params)
                return [dict(row) for row in cur.fetchall()]

    def get_chunks_by_ids(self, chunk_ids: Sequence[str]) -> list[dict[str, Any]]:
        """Fetch evidence chunks and document metadata by chunk_id list."""
        if not chunk_ids:
            return []
        sql = """
            SELECT
                ec.chunk_id,
                ec.document_id,
                ec.content,
                d.title,
                d.document_type,
                d.source,
                d.publication_year,
                d.doi,
                d.source_url
            FROM evidence_chunks ec
            JOIN documents d ON d.document_id = ec.document_id
            WHERE ec.chunk_id = ANY(%s);
        """
        return self.execute_query(sql, params=(list(chunk_ids),), fetch="all")


LiteralFetch = str
