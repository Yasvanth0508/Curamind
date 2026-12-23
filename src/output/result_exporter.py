"""Ranked clinical evidence exporter for CuraMind (Part 2, Step 7).

Accepts Step 6 RankingPipelineOutput directly and exports validated JSON and CSV
evidence reports with source traceability, configurable output settings, and
strict error/validation handling. Does not invent missing metadata or scores.
"""

from __future__ import annotations

import csv
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from pydantic import ValidationError

from src.contracts import (
    ConfigurationError,
    ContractValidationError,
    ConsolidatedCandidate,
    EvidenceRanking,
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
    "missing_criteria",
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

        def component(key: str) -> float | None:
            if not include_details or key in ranking.missing_criteria:
                return None
            return getattr(ranking, key)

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
            query_relevance=component("query_relevance"),
            patient_relevance=component("patient_relevance"),
            graph_relevance=component("graph_relevance"),
            evidence_quality=component("evidence_quality"),
            evidence_quality_available=ranking.evidence_quality_available,
            evidence_recency=component("evidence_recency"),
            missing_criteria=list(ranking.missing_criteria),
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
        ranks = ranking_output.rankings
        if not isinstance(ranks, list) or not isinstance(details, list) or len(ranks) != len(details):
            raise ExportError("Rankings and evidence details must have equal lengths.")
        seen: set[str] = set()
        for pos, (rank, detail) in enumerate(zip(ranks, details, strict=True), 1):
            if not isinstance(rank, EvidenceRanking) or not isinstance(detail, RankedEvidenceDetail):
                raise ExportError(f"Malformed ranked evidence at position {pos}.")
            candidate = detail.candidate
            if (not isinstance(candidate, ConsolidatedCandidate) or detail.ranking != rank
                    or rank.query_id != ranking_output.query_id or candidate.query_id != rank.query_id
                    or candidate.chunk_id != rank.chunk_id or rank.chunk_id in seen or rank.final_rank != pos):
                raise ExportError(f"Inconsistent or duplicate ranked evidence at position {pos}.")
            seen.add(rank.chunk_id)
        if limit is not None:
            if type(limit) is not int or limit <= 0:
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
                    "missing_criteria": json.dumps(item.missing_criteria),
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
            except (OSError, csv.Error) as exc:
                raise ExportError(f"CSV export validation failed for {path}: {exc}") from exc
            if len(rows) != expected_count:
                raise ExportError(
                    f"CSV export row count mismatch in {path}: expected {expected_count}, got {len(rows)}"
                )
        else:
            raise ExportError(f"Unsupported format for validation: {fmt!r}")

    def _publish(
        self, bundle: ExportBundle, output_dir: Path | str | None, names: dict[str, str],
    ) -> dict[str, Path]:
        """Stage all outputs. Hard links publish complete files without replacing any destination."""
        if not isinstance(bundle, ExportBundle) or bundle.total_results != len(bundle.results):
            raise ExportError("Invalid export bundle or result count.")
        seen: set[str] = set()
        for pos, item in enumerate(bundle.results, 1):
            if (not isinstance(item, ExportedRankedEvidenceItem) or item.query_id != bundle.query_id
                    or item.final_rank != pos or item.chunk_id in seen):
                raise ExportError(f"Invalid export item at position {pos}.")
            seen.add(item.chunk_id)
        if any(not name or Path(name).name != name or name in ('.', '..') for name in names.values()):
            raise ExportError("Expected a filename within the export directory.")
        target = self.ensure_output_directory(output_dir)
        paths = {fmt: target / name for fmt, name in names.items()}
        if any(p.exists() or p.is_symlink() for p in paths.values()):
            raise ExportError("Export destination already exists; choose a different filename or directory.")
        try:
            with tempfile.TemporaryDirectory(dir=target, prefix='.export-') as tmp:
                staged = {fmt: Path(tmp) / name for fmt, name in names.items()}
                for fmt, path in staged.items():
                    if fmt == 'json':
                        path.write_text(bundle.model_dump_json(indent=2) + '\n', encoding='utf-8')
                    else:
                        with path.open('x', encoding='utf-8', newline='') as stream:
                            writer = csv.DictWriter(stream, fieldnames=self.get_csv_columns())
                            writer.writeheader()
                            for item in bundle.results:
                                writer.writerow(self._item_to_csv_row(item))
                    self.validate_exported_file(path, fmt, bundle.total_results)

                published = []
                try:
                    for fmt, path in paths.items():
                        os.link(staged[fmt], path)
                        published.append(fmt)
                except BaseException:
                    # Remove only links created by this request, never a conflicting file.
                    for fmt in published:
                        if paths[fmt].exists() and paths[fmt].samefile(staged[fmt]):
                            paths[fmt].unlink()
                    raise
        except (OSError, csv.Error) as exc:
            raise ExportError("Could not write or publish export files without overwriting existing data.") from exc
        logger.info("Exported %d ranked items in formats: %s", bundle.total_results, list(paths))
        return paths

    def export_json(
        self, bundle: ExportBundle, output_dir: Path | str | None = None, filename: str | None = None,
    ) -> Path:
        name = filename or self.generate_filename(bundle.query_id, 'json', bundle.exported_at)
        return self._publish(bundle, output_dir, {'json': name})['json']

    def export_csv(
        self, bundle: ExportBundle, output_dir: Path | str | None = None, filename: str | None = None,
    ) -> Path:
        name = filename or self.generate_filename(bundle.query_id, 'csv', bundle.exported_at)
        return self._publish(bundle, output_dir, {'csv': name})['csv']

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
        requested = self.config.formats if formats is None else formats
        if not requested or not all(isinstance(fmt, str) for fmt in requested):
            raise ExportError("Expected at least one supported export format.")
        names = {fmt.strip().lower(): self.generate_filename(bundle.query_id, fmt, bundle.exported_at)
                 for fmt in requested}
        return self._publish(bundle, output_dir, names)
