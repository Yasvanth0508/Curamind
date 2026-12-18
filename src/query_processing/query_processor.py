"""Clinical query processor and temporary query storage lifecycle (Part 2, Step 3).

Coordinates query cleaning, structured patient JSON validation, Gemini-based
patient-aware query generation, and ephemeral per-query storage without
persisting generated retrieval queries in PostgreSQL.
"""

from __future__ import annotations

import json
import re
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Literal

from pydantic import ValidationError

from src.contracts import (
    ContractValidationError,
    DataExchangeError,
    GeneratedQueryPayload,
    QueryProcessingResult,
    StructuredPatientContext,
)
from src.logging_config import get_logger
from src.patient_context.patient_loader import LoadedPatientInput, PatientInputLoader
from src.query_processing.patient_aware_query_generator import PatientAwareQueryGenerator

PatientInputSource = (
    StructuredPatientContext
    | LoadedPatientInput
    | dict[str, Any]
    | Path
    | str
    | None
)

logger = get_logger("query_processing.processor")

CONTROL_CHAR_PATTERN = re.compile(r"[\x00-\x1f\x7f]+")
WHITESPACE_PATTERN = re.compile(r"\s+")
VALID_QUERY_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")


class TemporaryQueryStore:
    """Ephemeral per-query storage (local JSON file or in-memory) with cleanup."""

    def __init__(
        self,
        storage_mode: Literal["file", "memory"] = "file",
        temp_dir: Path | str | None = None,
    ) -> None:
        if storage_mode not in ("file", "memory"):
            raise ValueError(f"Unsupported storage_mode: {storage_mode!r}")
        self.storage_mode = storage_mode
        self.temp_dir = (
            Path(temp_dir)
            if temp_dir is not None
            else Path(tempfile.gettempdir()) / "curamind_temp_queries"
        )
        self._memory_store: dict[str, GeneratedQueryPayload] = {}

    def _get_file_path(self, query_id: str) -> Path:
        if not VALID_QUERY_ID_PATTERN.match(query_id):
            raise ContractValidationError(
                f"Invalid query_id for temporary storage: {query_id!r}"
            )
        return self.temp_dir / f"{query_id}.json"

    def save(self, payload: GeneratedQueryPayload) -> Path | None:
        """Persist generated queries temporarily for retrieval handoff."""
        if self.storage_mode == "memory":
            self._memory_store[payload.query_id] = payload
            logger.debug("Saved temporary query %s in memory", payload.query_id)
            return None

        file_path = self._get_file_path(payload.query_id)
        try:
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text(
                json.dumps(payload.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        except OSError as exc:
            raise DataExchangeError(
                f"Failed to write temporary query file {file_path}: {exc}"
            ) from exc
        logger.debug("Saved temporary query %s to %s", payload.query_id, file_path)
        return file_path

    def get(self, query_id: str) -> GeneratedQueryPayload:
        """Load generated queries for a given query_id."""
        if self.storage_mode == "memory":
            if query_id not in self._memory_store:
                raise DataExchangeError(f"Temporary query {query_id!r} not found in memory store.")
            return self._memory_store[query_id]

        file_path = self._get_file_path(query_id)
        if not file_path.exists():
            raise DataExchangeError(f"Temporary query file not found: {file_path}")
        try:
            raw = json.loads(file_path.read_text(encoding="utf-8"))
            return GeneratedQueryPayload.model_validate(raw)
        except (OSError, json.JSONDecodeError) as exc:
            raise DataExchangeError(
                f"Failed to read temporary query file {file_path}: {exc}"
            ) from exc
        except ValidationError as exc:
            raise ContractValidationError(
                f"Invalid temporary query payload in {file_path}: {exc}"
            ) from exc

    def exists(self, query_id: str) -> bool:
        """Check whether temporary queries exist for query_id."""
        if self.storage_mode == "memory":
            return query_id in self._memory_store
        return self._get_file_path(query_id).exists()

    def delete(self, query_id: str) -> bool:
        """Delete temporary query data after retrieval completes or fails."""
        if self.storage_mode == "memory":
            removed = self._memory_store.pop(query_id, None) is not None
            if removed:
                logger.debug("Deleted in-memory temporary query %s", query_id)
            return removed

        file_path = self._get_file_path(query_id)
        if file_path.exists():
            try:
                file_path.unlink()
            except OSError as exc:
                raise DataExchangeError(
                    f"Failed to delete temporary query file {file_path}: {exc}"
                ) from exc
            logger.debug("Deleted temporary query file %s", file_path)
            return True
        return False

    def cleanup_all(self) -> int:
        """Remove all temporary queries managed by this store."""
        if self.storage_mode == "memory":
            count = len(self._memory_store)
            self._memory_store.clear()
            return count

        if not self.temp_dir.exists():
            return 0
        count = 0
        for file_path in self.temp_dir.glob("*.json"):
            file_path.unlink()
            count += 1
        return count


class QueryProcessor:
    """Processes clinical queries and manages temporary retrieval query generation."""

    def __init__(
        self,
        generator: PatientAwareQueryGenerator | None = None,
        temp_store: TemporaryQueryStore | None = None,
        patient_loader: PatientInputLoader | None = None,
        context_processor: Any | None = None,
    ) -> None:
        self.generator = generator or PatientAwareQueryGenerator()
        self.temp_store = temp_store or TemporaryQueryStore(storage_mode="file")
        self.patient_loader = patient_loader or PatientInputLoader()
        self.context_processor = (
            context_processor
            if context_processor is not None
            else self._resolve_optional_context_processor()
        )
        self._last_loaded_patient: LoadedPatientInput | None = None
        self._counter = 0

    @staticmethod
    def _resolve_optional_context_processor() -> Any | None:
        """Load PatientContextProcessor if Rectification Part 2 is present; never duplicate it."""
        try:
            from src.patient_context.context_processor import PatientContextProcessor
        except ImportError:
            return None
        return PatientContextProcessor()

    @property
    def last_loaded_patient_input(self) -> LoadedPatientInput | None:
        """Locally preserved original patient input (never forwarded to Gemini)."""
        return self._last_loaded_patient

    def _next_query_id(self) -> str:
        self._counter += 1
        return f"QUERY_{self._counter:03d}"

    @staticmethod
    def clean_query(original_query: str) -> str:
        """Clean and normalize clinical query text without altering clinical meaning."""
        if not isinstance(original_query, str):
            raise ContractValidationError("original_query must be a string.")
        without_ctrl = CONTROL_CHAR_PATTERN.sub(" ", original_query)
        cleaned = WHITESPACE_PATTERN.sub(" ", without_ctrl).strip()
        if not cleaned:
            raise ContractValidationError("original_query must not be empty or whitespace.")
        return cleaned

    @staticmethod
    def validate_patient_context(
        patient_context: PatientInputSource,
    ) -> StructuredPatientContext | None:
        """Validate structured patient JSON using PatientInputLoader without duplicating logic."""
        if patient_context is None:
            return None
        if isinstance(patient_context, StructuredPatientContext):
            return patient_context
        if isinstance(patient_context, LoadedPatientInput):
            return patient_context.patient_context
        return PatientInputLoader().load(patient_context)

    def _run_optional_processor(
        self,
        patient_ctx: StructuredPatientContext,
        loaded_input: LoadedPatientInput | None,
    ) -> StructuredPatientContext:
        """Invoke Part 2 PatientContextProcessor if available; otherwise return validated context."""
        if self.context_processor is None:
            logger.debug(
                "PatientContextProcessor (Part 2) unavailable; passing validated StructuredPatientContext."
            )
            return patient_ctx

        if hasattr(self.context_processor, "process"):
            processed = self.context_processor.process(
                loaded_input if loaded_input is not None else patient_ctx
            )
        elif callable(self.context_processor):
            processed = self.context_processor(
                loaded_input if loaded_input is not None else patient_ctx
            )
        else:
            raise ContractValidationError(
                "Configured context_processor must expose a .process() method or be callable."
            )

        if isinstance(processed, StructuredPatientContext):
            return processed
        if hasattr(processed, "patient_context") and isinstance(
            processed.patient_context, StructuredPatientContext
        ):
            return processed.patient_context
        raise ContractValidationError(
            f"Unsupported context_processor return type: {type(processed).__name__}"
        )

    def prepare_patient_context(
        self,
        patient_context: PatientInputSource,
    ) -> StructuredPatientContext | None:
        """Load raw inputs via Part 1, run Part 2 processor if present, and skip re-processing."""
        if patient_context is None:
            self._last_loaded_patient = None
            return None

        # Already-processed StructuredPatientContext: avoid loading/re-processing
        if isinstance(patient_context, StructuredPatientContext):
            self._last_loaded_patient = None
            return patient_context

        if isinstance(patient_context, LoadedPatientInput):
            self._last_loaded_patient = patient_context
            return self._run_optional_processor(patient_context.patient_context, patient_context)

        if isinstance(patient_context, dict):
            loaded = self.patient_loader.load_with_original_from_dict(patient_context)
        elif isinstance(patient_context, Path):
            loaded = self.patient_loader.load_with_original_from_file(patient_context)
        elif isinstance(patient_context, str):
            stripped = patient_context.strip()
            if stripped.startswith("{") or stripped.startswith("["):
                loaded = self.patient_loader.load_with_original_from_json(patient_context)
            else:
                loaded = self.patient_loader.load_with_original_from_file(patient_context)
        else:
            raise ContractValidationError(
                f"Unsupported patient_context type: {type(patient_context).__name__}"
            )

        self._last_loaded_patient = loaded
        return self._run_optional_processor(loaded.patient_context, loaded)

    def process_query(
        self,
        original_query: str,
        patient_context: PatientInputSource = None,
        query_id: str | None = None,
        persist_temp: bool = True,
        db_query_id: int | None = None,
    ) -> QueryProcessingResult:
        """Clean query, process/validate patient JSON, generate 3 queries, and store temporarily."""
        cleaned = self.clean_query(original_query)
        prepared_patient = self.prepare_patient_context(patient_context)

        resolved_query_id = (query_id or self._next_query_id()).strip()
        if not resolved_query_id or not VALID_QUERY_ID_PATTERN.match(resolved_query_id):
            raise ContractValidationError(
                f"query_id must be alphanumeric/underscore/hyphen, got {resolved_query_id!r}"
            )

        result = self.generator.generate(
            query_id=resolved_query_id,
            original_query=original_query.strip(),
            cleaned_query=cleaned,
            patient_context=prepared_patient,
        )
        if db_query_id is not None:
            result = result.model_copy(update={"db_query_id": db_query_id})

        if persist_temp:
            self.temp_store.save(result.to_retrieval_payload())

        return result

    def process_patient_query(
        self,
        original_query: str,
        patient_input: PatientInputSource = None,
        query_id: str | None = None,
        persist_temp: bool = True,
        db_query_id: int | None = None,
    ) -> QueryProcessingResult:
        """Explicit orchestration entry point from raw/processed patient input to Gemini queries."""
        return self.process_query(
            original_query=original_query,
            patient_context=patient_input,
            query_id=query_id,
            persist_temp=persist_temp,
            db_query_id=db_query_id,
        )

    def get_retrieval_queries(self, query_id: str) -> GeneratedQueryPayload:
        """Retrieve temporarily stored queries for downstream retrieval modules."""
        return self.temp_store.get(query_id)

    def cleanup_query(self, query_id: str) -> bool:
        """Delete temporary query storage for a completed or failed retrieval."""
        return self.temp_store.delete(query_id)

    @contextmanager
    def retrieval_session(
        self,
        original_query: str,
        patient_context: PatientInputSource = None,
        query_id: str | None = None,
    ) -> Iterator[tuple[QueryProcessingResult, GeneratedQueryPayload]]:
        """Run query generation and guarantee temporary file cleanup after retrieval."""
        result = self.process_query(
            original_query=original_query,
            patient_context=patient_context,
            query_id=query_id,
            persist_temp=True,
        )
        try:
            yield result, self.get_retrieval_queries(result.query_id)
        finally:
            self.cleanup_query(result.query_id)
