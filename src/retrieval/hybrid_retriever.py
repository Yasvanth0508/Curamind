"""Hybrid evidence retrieval orchestrator for CuraMind (Part 2, Step 5).

Coordinates BM25, dense semantic (pgvector), and Knowledge Graph (Neo4j)
retrievers using Step 3 query outputs and Step 4 storage infrastructure.
Consolidates candidate evidence while preserving every method's individual
scores and ranks (no deduplication or ranking fusion in this step).
"""

from __future__ import annotations

import asyncio
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from src.contracts import (
    ConfigurationError,
    CuraMindError,
    GeneratedQueryPayload,
    HybridRetrievalOutput,
    QueryProcessingResult,
    RetrievalError,
    RetrievalMethod,
    RetrievalResult,
    RetrievalSettingsConfig,
    load_yaml_config,
)
from src.logging_config import get_logger
from src.retrieval.bm25_retriever import BM25Retriever
from src.retrieval.graph_retriever import GraphRetriever
from src.retrieval.semantic_retriever import SemanticRetriever

DEFAULT_RETRIEVAL_CONFIG_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "retrieval.yaml"

logger = get_logger("retrieval.hybrid")

# Worker threads get a larger stack. A native stack overflow (0xC00000FD) was observed once in
# parallel mode on Windows; the cause is unconfirmed and this is a mitigation, not a proven fix.
WORKER_STACK_SIZE_BYTES = 32 * 1024 * 1024

_URL_PATTERN = re.compile(r"\b[a-z][a-z0-9+.-]*://\S+", re.IGNORECASE)
_HOST_PATTERN = re.compile(
    r"\b[\w-]+(?:\.[\w-]+)*\.(?:neo4j\.io|supabase\.co|supabase\.com|pooler\.supabase\.com)\b(?::\d+)?",
    re.IGNORECASE,
)
_IP_PATTERN = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b")


def sanitize_error_message(message: str, limit: int = 300) -> str:
    """Remove URLs, database hosts and IP addresses from error text before it is stored or logged."""
    cleaned = _URL_PATTERN.sub("[url]", message)
    cleaned = _HOST_PATTERN.sub("[host]", cleaned)
    cleaned = _IP_PATTERN.sub("[ip]", cleaned)
    return cleaned[:limit]


class HybridRetriever:
    """Orchestrates BM25, Semantic, and Knowledge Graph evidence retrieval."""

    def __init__(
        self,
        retrieval_config_path: Path | str | None = None,
        settings_path: Path | str | None = None,
        bm25_retriever: BM25Retriever | None = None,
        semantic_retriever: SemanticRetriever | None = None,
        graph_retriever: GraphRetriever | None = None,
    ) -> None:
        cfg_path = Path(retrieval_config_path) if retrieval_config_path else DEFAULT_RETRIEVAL_CONFIG_PATH
        raw_cfg = load_yaml_config(cfg_path)
        ret_section = raw_cfg.get("retrieval")
        if not isinstance(ret_section, dict):
            raise ConfigurationError("Missing 'retrieval' section in retrieval.yaml.")

        self.retrieval_settings = RetrievalSettingsConfig.model_validate(ret_section)
        self.parallel_execution: bool = self.retrieval_settings.parallel_execution
        self.configured_methods: list[RetrievalMethod] = [
            RetrievalMethod(m) for m in self.retrieval_settings.methods
        ]

        self.bm25_retriever = bm25_retriever or BM25Retriever(
            retrieval_config_path=cfg_path, settings_path=settings_path
        )
        self.semantic_retriever = semantic_retriever or SemanticRetriever(
            retrieval_config_path=cfg_path, settings_path=settings_path
        )
        self.graph_retriever = graph_retriever or GraphRetriever(
            retrieval_config_path=cfg_path, settings_path=settings_path
        )

    @staticmethod
    def _coerce_payload(
        query_input: GeneratedQueryPayload | QueryProcessingResult,
    ) -> GeneratedQueryPayload:
        if isinstance(query_input, QueryProcessingResult):
            return query_input.to_retrieval_payload()
        if isinstance(query_input, GeneratedQueryPayload):
            return query_input
        raise RetrievalError(
            "query_input must be a GeneratedQueryPayload or QueryProcessingResult."
        )

    def _build_tasks(
        self,
        payload: GeneratedQueryPayload,
        top_k: int | None = None,
    ) -> list[tuple[RetrievalMethod, Callable[[], list[RetrievalResult]]]]:
        tasks: list[tuple[RetrievalMethod, Callable[[], list[RetrievalResult]]]] = []
        for method in self.configured_methods:
            if method == RetrievalMethod.BM25 and self.bm25_retriever.enabled:
                tasks.append(
                    (
                        RetrievalMethod.BM25,
                        lambda q=payload: self.bm25_retriever.retrieve(
                            query_id=q.query_id, bm25_query=q.bm25_query, top_k=top_k
                        ),
                    )
                )
            elif method == RetrievalMethod.SEMANTIC and self.semantic_retriever.enabled:
                tasks.append(
                    (
                        RetrievalMethod.SEMANTIC,
                        lambda q=payload: self.semantic_retriever.retrieve(
                            query_id=q.query_id, semantic_query=q.semantic_query, top_k=top_k
                        ),
                    )
                )
            elif method == RetrievalMethod.GRAPH and self.graph_retriever.enabled:
                tasks.append(
                    (
                        RetrievalMethod.GRAPH,
                        lambda q=payload: self.graph_retriever.retrieve(
                            query_id=q.query_id, graph_query=q.graph_query, top_k=top_k
                        ),
                    )
                )
        return tasks

    @staticmethod
    def _timed_call(
        method: RetrievalMethod,
        fn: Callable[[], list[RetrievalResult]],
    ) -> tuple[RetrievalMethod, list[RetrievalResult] | None, str | None, float]:
        """Run one retriever. Only CuraMind errors become method failures; other exceptions propagate."""
        started = time.perf_counter()
        try:
            hits = fn()
            return method, hits, None, (time.perf_counter() - started) * 1000
        except CuraMindError as exc:
            message = sanitize_error_message(str(exc))
            logger.error("Retrieval method %s failed: %s", method.value, message)
            return method, None, message, (time.perf_counter() - started) * 1000

    async def _run_parallel(
        self,
        tasks: list[tuple[RetrievalMethod, Callable[[], list[RetrievalResult]]]],
    ) -> list[tuple[RetrievalMethod, list[RetrievalResult] | None, str | None, float]]:
        loop = asyncio.get_running_loop()
        executor = ThreadPoolExecutor(max_workers=len(tasks), thread_name_prefix="curamind-retrieval")
        previous = threading.stack_size()
        try:
            # Worker threads are created during submission, so the larger stack applies only to them.
            threading.stack_size(WORKER_STACK_SIZE_BYTES)
            try:
                futures = [loop.run_in_executor(executor, self._timed_call, method, fn) for method, fn in tasks]
            finally:
                threading.stack_size(previous)
            return list(await asyncio.gather(*futures))
        finally:
            executor.shutdown(wait=True)

    @staticmethod
    def _notifying(
        method: RetrievalMethod,
        fn: Callable[[], list[RetrievalResult]],
        on_method_done: Callable[[str, int | None], None],
    ) -> Callable[[], list[RetrievalResult]]:
        """Wrap a retriever so `on_method_done(method, hit_count or None)` fires when it finishes.

        Hook errors are logged and never affect retrieval.
        """

        def notify(count: int | None) -> None:
            try:
                on_method_done(method.value, count)
            except Exception as exc:  # progress reporting must not break retrieval
                logger.warning("Method progress hook failed for %s: %s", method.value, type(exc).__name__)

        def run() -> list[RetrievalResult]:
            try:
                hits = fn()
            except CuraMindError:
                notify(None)
                raise
            notify(len(hits))
            return hits

        return run

    async def retrieve_async(
        self,
        query_input: GeneratedQueryPayload | QueryProcessingResult,
        top_k: int | None = None,
        fail_on_all_failed: bool = True,
        on_method_done: Callable[[str, int | None], None] | None = None,
    ) -> HybridRetrievalOutput:
        """Execute enabled retrieval methods and consolidate results without deduplication.

        `on_method_done(method, count)` is called as each method finishes (count None = failed).
        """
        payload = self._coerce_payload(query_input)
        if top_k is not None and (isinstance(top_k, bool) or not isinstance(top_k, int) or top_k <= 0):
            raise RetrievalError(f"top_k must be a positive integer, got {top_k!r}")
        tasks = self._build_tasks(payload, top_k=top_k)
        if not tasks:
            raise RetrievalError("No retrieval methods are enabled in configuration.")
        if on_method_done is not None:
            tasks = [(method, self._notifying(method, fn, on_method_done)) for method, fn in tasks]

        if self.parallel_execution:
            outcomes = await self._run_parallel(tasks)
        else:
            outcomes = [self._timed_call(method, fn) for method, fn in tasks]

        consolidated: list[RetrievalResult] = []
        succeeded_methods: list[RetrievalMethod] = []
        failed_methods: dict[str, str] = {}
        warnings: list[str] = []
        latency: dict[str, float] = {}

        for method, hits, err, elapsed_ms in outcomes:
            latency[method.value] = round(elapsed_ms, 2)
            if err is not None:
                failed_methods[method.value] = err
                warnings.append(f"{method.value} retrieval failed: {err}")
                continue
            assert hits is not None
            succeeded_methods.append(method)
            if not hits:
                warnings.append(f"{method.value} retrieval returned 0 results.")
            if payload.db_query_id is not None:
                hits = [
                    h.model_copy(update={"db_query_id": payload.db_query_id})
                    if h.db_query_id is None
                    else h
                    for h in hits
                ]
            consolidated.extend(hits)

        if fail_on_all_failed and not succeeded_methods:
            raise RetrievalError(
                f"All retrieval methods failed for query {payload.query_id}: {failed_methods}"
            )

        if failed_methods:
            logger.warning(
                "Partial retrieval failure for query %s: succeeded=%s, failed=%s",
                payload.query_id,
                [m.value for m in succeeded_methods],
                list(failed_methods.keys()),
            )

        return HybridRetrievalOutput(
            query_id=payload.query_id,
            db_query_id=payload.db_query_id,
            results=consolidated,
            succeeded_methods=succeeded_methods,
            failed_methods=failed_methods,
            warnings=warnings,
            method_latency_ms=latency,
        )

    def retrieve(
        self,
        query_input: GeneratedQueryPayload | QueryProcessingResult,
        top_k: int | None = None,
        fail_on_all_failed: bool = True,
        on_method_done: Callable[[str, int | None], None] | None = None,
    ) -> HybridRetrievalOutput:
        """Synchronous wrapper around retrieve_async for CLI and script callers."""
        return asyncio.run(
            self.retrieve_async(
                query_input=query_input,
                top_k=top_k,
                fail_on_all_failed=fail_on_all_failed,
                on_method_done=on_method_done,
            )
        )
