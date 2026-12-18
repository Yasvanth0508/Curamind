"""Ranked clinical evidence exporter for CuraMind (Part 2, Step 7).

Accepts Step 6 RankingPipelineOutput directly and exports validated JSON and CSV
evidence reports with source traceability, configurable output settings, and
strict error/validation handling. Does not invent missing metadata or scores.
"""

from __future__ import annotations

import csv
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from pydantic import ValidationError

from src.contracts import (
    ConfigurationError,
    ContractValidationError,
    ExportBundle,
    ExportedRankedEvidenceItem,
    ExportError,
    ExportSettingsConfig,
    QueryId,
    RetrievalMethod,
    load_yaml_config,
)
from src.logging_config import get_logger
from src.ranking.ranking_pipeline import RankedEvidenceDetail, RankingPipelineOutput

DEFAULT_SETTINGS_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "settings.yaml"
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

logger = get_logger("output.result_exporter")

SAFE_FILENAME_CHARS = re.compile(r"[^A-Za-z0-9_.-]+")

CSV_BASE_COLUMNS = [
    "query_id",
    "original_query",
    "patient_aware_query",
    "document_id",
    "chunk_id",
    "title",
    "document_type",
    "source",
    "publication_year",
    "source_url",
    "content",
    "retrieval_methods",
]

CSV_DETAILED_SCORE_COLUMNS = [
    "individual_retrieval_scores",
    "query_relevance",
    "patient_relevance",
    "graph_relevance",
    "evidence_quality",
    "evidence_quality_available",
    "evidence_recency",
]

CSV_FINAL_COLUMNS = [
    "final_score",
    "final_rank",
]


class ResultExporter:
    """Exports Step 6 ranked clinical evidence to validated JSON and CSV files."""

    def __init__(
        self,
        settings_path: Path | str | None = None,
        config: ExportSettingsConfig | None = None,
    ) -> None:
        if config is not None:
            self.config = config
        else:
            cfg_path = Path(settings_path) if settings_path else DEFAULT_SETTINGS_PATH
            settings = load_yaml_config(cfg_path)
            export_section = settings.get("export")
            if not isinstance(export_section, dict):
                raise ConfigurationError("Missing 'export' section in settings.yaml.")
            self.config = ExportSettingsConfig.model_validate(export_section)

    def resolve_output_dir(self, output_dir: Path | str | None = None) -> Path:
        """Resolve configured or overridden output directory path."""
        raw_dir = Path(output_dir) if output_dir is not None else Path(self.config.output_dir)
        return raw_dir if raw_dir.is_absolute() else PROJECT_ROOT / raw_dir

    def ensure_output_directory(self, output_dir: Path | str | None = None) -> Path:
        """Ensure the export directory exists and is writable."""
        target = self.resolve_output_dir(output_dir)
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ExportError(f"Failed to create export directory {target}: {exc}") from exc
        if not target.is_dir():
            raise ExportError(f"Export destination is not a directory: {target}")
        return target

    def generate_filename(
        self,
        query_id: QueryId,
        fmt: str,
        timestamp: datetime | None = None,
    ) -> str:
        """Generate a sanitized export filename from config template."""
        clean_fmt = fmt.strip().lower()
        if clean_fmt not in ("json", "csv"):
            raise ExportError(f"Unsupported export format: {fmt!r}")

        safe_qid = SAFE_FILENAME_CHARS.sub("_", str(query_id).strip()) or "query"
        ts = timestamp or datetime.now(timezone.utc)
        ts_str = ts.strftime("%Y%m%dT%H%M%SZ") if self.config.include_timestamp else ""

        stem = self.config.filename_template.format(
            query_id=safe_qid,
            timestamp=ts_str,
        )
        stem = re.sub(r"_+", "_", stem).strip("_")
        return f"{stem}.{clean_fmt}"

    def _detail_to_export_item(
        self,
        detail: RankedEvidenceDetail,
        original_query: str | None,
        patient_aware_query: str | None,
    ) -> ExportedRankedEvidenceItem:
        ranking = detail.ranking
        cand = detail.candidate
        include_details = self.config.include_detailed_scores

        method_scores = (
            {
                (m.value if isinstance(m, RetrievalMethod) else str(m)): round(float(score), 6)
                for m, score in cand.method_scores.items()
            }
            if include_details
            else None
        )

        return ExportedRankedEvidenceItem(
            query_id=ranking.query_id,
            db_query_id=ranking.db_query_id,
            original_query=original_query,
            patient_aware_query=patient_aware_query,
            document_id=cand.document_id,
            chunk_id=ranking.chunk_id,
            title=detail.title,
            document_type=detail.document_type,
            source=detail.source,
            publication_year=detail.publication_year,
            source_url=detail.source_url,
            content=detail.content,
            retrieval_methods=list(cand.retrieval_methods),
            individual_retrieval_scores=method_scores,
            query_relevance=ranking.query_relevance if include_details else None,
            patient_relevance=ranking.patient_relevance if include_details else None,
            graph_relevance=ranking.graph_relevance if include_details else None,
            evidence_quality=ranking.evidence_quality if include_details else None,
            evidence_quality_available=ranking.evidence_quality_available,
            evidence_recency=ranking.evidence_recency if include_details else None,
            final_score=ranking.final_score,
            final_rank=ranking.final_rank,
        )

    def build_export_bundle(
        self,
        ranking_output: RankingPipelineOutput,
        original_query: str | None = None,
        patient_aware_query: str | None = None,
        top_k: int | None = None,
        exported_at: datetime | None = None,
    ) -> ExportBundle:
        """Convert Step 6 RankingPipelineOutput directly into a validated ExportBundle."""
        if not isinstance(ranking_output, RankingPipelineOutput):
            raise ExportError("ranking_output must be a RankingPipelineOutput instance.")

        resolved_orig = (
            original_query if original_query is not None else ranking_output.original_query
        )
        resolved_aware = (
            patient_aware_query
            if patient_aware_query is not None
            else ranking_output.patient_aware_query
        )

        limit = top_k if top_k is not None else self.config.top_k
        details = ranking_output.ranked_details
        if limit is not None:
            if limit <= 0:
                raise ExportError(f"top_k limit must be positive, got {limit}")
            details = details[:limit]

        try:
            items = [
                self._detail_to_export_item(detail, resolved_orig, resolved_aware)
                for detail in details
            ]
            disclaimer = (
                self.config.clinical_disclaimer if self.config.include_clinical_disclaimer else None
            )
            bundle = ExportBundle(
                query_id=ranking_output.query_id,
                db_query_id=ranking_output.db_query_id,
                original_query=resolved_orig,
                patient_aware_query=resolved_aware,
                total_results=len(items),
                exported_at=exported_at or datetime.now(timezone.utc),
                clinical_disclaimer=disclaimer,
                results=items,
            )
        except ValidationError as exc:
            raise ContractValidationError(
                f"Export validation failed for query {ranking_output.query_id}: {exc}"
            ) from exc

        return bundle

    def get_csv_columns(self) -> list[str]:
        """Return ordered CSV column names based on include_detailed_scores setting."""
        cols = list(CSV_BASE_COLUMNS)
        if self.config.include_detailed_scores:
            cols.extend(CSV_DETAILED_SCORE_COLUMNS)
        cols.extend(CSV_FINAL_COLUMNS)
        return cols

    def _item_to_csv_row(self, item: ExportedRankedEvidenceItem) -> dict[str, Any]:
        row: dict[str, Any] = {
            "query_id": item.query_id,
            "original_query": item.original_query if item.original_query is not None else "",
            "patient_aware_query": (
                item.patient_aware_query if item.patient_aware_query is not None else ""
            ),
            "document_id": item.document_id,
            "chunk_id": item.chunk_id,
            "title": item.title if item.title is not None else "",
            "document_type": item.document_type if item.document_type is not None else "",
            "source": item.source if item.source is not None else "",
            "publication_year": item.publication_year if item.publication_year is not None else "",
            "source_url": item.source_url if item.source_url is not None else "",
            "content": item.content if item.content is not None else "",
            "retrieval_methods": "|".join(str(m) for m in item.retrieval_methods),
        }
        if self.config.include_detailed_scores:
            scores_str = (
                json.dumps(item.individual_retrieval_scores, sort_keys=True)
                if item.individual_retrieval_scores is not None
                else ""
            )
            row.update(
                {
                    "individual_retrieval_scores": scores_str,
                    "query_relevance": (
                        item.query_relevance if item.query_relevance is not None else ""
                    ),
                    "patient_relevance": (
                        item.patient_relevance if item.patient_relevance is not None else ""
                    ),
                    "graph_relevance": (
                        item.graph_relevance if item.graph_relevance is not None else ""
                    ),
                    "evidence_quality": (
                        item.evidence_quality if item.evidence_quality is not None else ""
                    ),
                    "evidence_quality_available": item.evidence_quality_available,
                    "evidence_recency": (
                        item.evidence_recency if item.evidence_recency is not None else ""
                    ),
                }
            )
        row.update(
            {
                "final_score": item.final_score,
                "final_rank": item.final_rank,
            }
        )
        return row

    def validate_exported_file(
        self,
        file_path: Path | str,
        fmt: str,
        expected_count: int,
    ) -> None:
        """Verify exported JSON or CSV file exists, parses cleanly, and matches record count."""
        path = Path(file_path)
        if not path.exists():
            raise ExportError(f"Exported file does not exist after write: {path}")

        if fmt == "json":
            try:
                parsed = json.loads(path.read_text(encoding="utf-8"))
                validated = ExportBundle.model_validate(parsed)
            except (OSError, json.JSONDecodeError, ValidationError) as exc:
                raise ExportError(f"JSON export validation failed for {path}: {exc}") from exc
            if len(validated.results) != expected_count:
                raise ExportError(
                    f"JSON export count mismatch in {path}: expected {expected_count}, got {len(validated.results)}"
                )
        elif fmt == "csv":
            try:
                with path.open("r", encoding="utf-8", newline="") as handle:
                    reader = csv.DictReader(handle)
                    if reader.fieldnames != self.get_csv_columns():
                        raise ExportError(
                            f"CSV header mismatch in {path}: {reader.fieldnames}"
                        )
                    rows = list(reader)
            except OSError as exc:
                raise ExportError(f"CSV export validation failed for {path}: {exc}") from exc
            if len(rows) != expected_count:
                raise ExportError(
                    f"CSV export row count mismatch in {path}: expected {expected_count}, got {len(rows)}"
                )
        else:
            raise ExportError(f"Unsupported format for validation: {fmt!r}")

    def export_json(
        self,
        bundle: ExportBundle,
        output_dir: Path | str | None = None,
        filename: str | None = None,
    ) -> Path:
        """Write and validate a JSON export file."""
        target_dir = self.ensure_output_directory(output_dir)
        fname = filename or self.generate_filename(bundle.query_id, "json", bundle.exported_at)
        out_path = target_dir / fname
        try:
            out_path.write_text(
                json.dumps(bundle.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        except OSError as exc:
            raise ExportError(f"Failed to write JSON export {out_path}: {exc}") from exc

        self.validate_exported_file(out_path, "json", expected_count=bundle.total_results)
        logger.info("Exported %d ranked evidence items to JSON: %s", bundle.total_results, out_path)
        return out_path

    def export_csv(
        self,
        bundle: ExportBundle,
        output_dir: Path | str | None = None,
        filename: str | None = None,
    ) -> Path:
        """Write and validate a CSV export file."""
        target_dir = self.ensure_output_directory(output_dir)
        fname = filename or self.generate_filename(bundle.query_id, "csv", bundle.exported_at)
        out_path = target_dir / fname
        columns = self.get_csv_columns()

        try:
            with out_path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=columns)
                writer.writeheader()
                for item in bundle.results:
                    writer.writerow(self._item_to_csv_row(item))
        except OSError as exc:
            raise ExportError(f"Failed to write CSV export {out_path}: {exc}") from exc

        self.validate_exported_file(out_path, "csv", expected_count=bundle.total_results)
        logger.info("Exported %d ranked evidence items to CSV: %s", bundle.total_results, out_path)
        return out_path

    def export(
        self,
        ranking_output: RankingPipelineOutput,
        original_query: str | None = None,
        patient_aware_query: str | None = None,
        output_dir: Path | str | None = None,
        formats: Sequence[str] | None = None,
        top_k: int | None = None,
    ) -> dict[str, Path]:
        """Export Step 6 RankingPipelineOutput into all configured formats."""
        bundle = self.build_export_bundle(
            ranking_output=ranking_output,
            original_query=original_query,
            patient_aware_query=patient_aware_query,
            top_k=top_k,
        )
        selected_formats = [f.strip().lower() for f in (formats or self.config.formats)]
        if not selected_formats:
            raise ExportError("At least one export format must be specified.")

        written: dict[str, Path] = {}
        for fmt in selected_formats:
            if fmt == "json":
                written["json"] = self.export_json(bundle, output_dir=output_dir)
            elif fmt == "csv":
                written["csv"] = self.export_csv(bundle, output_dir=output_dir)
            else:
                raise ExportError(f"Unsupported export format: {fmt!r}")
        return written
