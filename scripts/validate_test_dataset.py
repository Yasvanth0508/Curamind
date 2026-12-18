"""Validate the synthetic Batch 1.3 files offline, without initializing application services."""

import json
import logging
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Avoid development dotenv and application file logging during fixture checks.
if not logging.getLogger("curamind").handlers:
    logging.getLogger("curamind").addHandler(logging.NullHandler())

from src.knowledge_base.entity_extractor import RuleBasedEntityExtractor
from src.contracts import (
    ClinicalQuery,
    DocumentMetadata,
    DocumentType,
    EvidenceChunk,
    MedicalEntityType,
    PreprocessedCorpusBatch,
    StructuredPatientContext,
)

DATA = ROOT / "data" / "test"
MARKER = "[SYNTHETIC TEST DATA – NOT CLINICAL EVIDENCE]"
CATEGORIES = {
    "demographics", "symptoms", "medical_history", "medication_history",
    "clinical_measurements", "diagnostic_findings", "lifestyle_and_risk_factors",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def reject_constant(token):
    raise ValueError(f"Invalid JSON constant: {token}")


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def load_records(filename, model, count, key):
    path = DATA / filename
    raw = path.read_text(encoding="utf-8")
    options = dict(parse_constant=reject_constant, object_pairs_hook=unique_keys)
    if path.suffix == ".jsonl":
        rows = []
        for line_number, line in enumerate(raw.splitlines(), 1):
            try:
                rows.append(json.loads(line, **options))
            except ValueError as error:
                raise ValueError(f"{filename}:{line_number}: {error}") from error
    else:
        try:
            rows = json.loads(raw, **options)
        except ValueError as error:
            raise ValueError(f"{filename}: {error}") from error
    require(isinstance(rows, list) and len(rows) == count, f"{filename}: expected {count} records")
    ids = set()
    for number, row in enumerate(rows, 1):
        location = f"{filename} record {number}"
        require(isinstance(row, dict) and key in row, f"{location}: missing {key}")
        require(row.keys() <= model.model_fields.keys(), f"{location}: unknown field")
        try:
            model.model_validate(row)
        except ValueError as error:
            raise ValueError(f"{location}: {error}") from error
        require(row[key] not in ids, f"{location}: repeated {key}")
        ids.add(row[key])
    return rows


def validate():
    docs = load_records("synthetic_documents.json", DocumentMetadata, 10, "document_id")
    chunks = load_records("synthetic_chunks.jsonl", EvidenceChunk, 25, "chunk_id")
    patients = load_records("synthetic_patients.json", StructuredPatientContext, 4, "patient_id")
    queries = load_records("synthetic_queries.json", ClinicalQuery, 8, "query_id")
    PreprocessedCorpusBatch.model_validate({"documents": docs, "chunks": chunks})

    parents = {doc["document_id"]: doc for doc in docs}
    for index, doc in enumerate(docs, 1):
        key = doc["document_id"]
        require(key == f"CAD_DOC_{index:03d}", f"{key}: unexpected document ID")
        require(doc["title"].startswith(MARKER), f"{key}: missing synthetic marker")
        url = urlsplit(doc["source_url"])
        require(doc.get("source", "").strip() and url.scheme == "https"
                and url.netloc == "example.invalid" and url.path.endswith("/" + key)
                and not re.search(r"\s", doc["source_url"]), f"{key}: invalid source or placeholder URL")
        require(doc["doi"] is None, f"{key}: synthetic records cannot cite DOIs")

    per_parent = Counter()
    for row in chunks:
        key = row["document_id"]
        per_parent[key] += 1
        expected = f"{key}_CHUNK_{per_parent[key]:03d}"
        require(row["chunk_id"] == expected, f"Expected {expected}")
        require(row["content"].startswith(MARKER + "\n") and row["content"][len(MARKER):].strip(),
                f"{expected}: missing synthetic marker or content")
        require(all(row.get(field) == value for field, value in parents[key].items()),
                f"{expected}: inconsistent document metadata")
    require(per_parent.keys() == parents.keys(), "Document without chunks")
    for rows, expected in [(docs, 2), (chunks, 5)]:
        counts = Counter(row["document_type"] for row in rows)
        require(counts == {category.value: expected for category in DocumentType}, "Category imbalance")

    patient_ids = set()
    formats = Counter()
    false_count = 0
    missing_demo = 0
    for row in patients:
        key = row["patient_id"]
        require(UUID(key).version == 4 and str(UUID(key)) == key, "Expected canonical UUIDv4")
        require(set(row) == CATEGORIES | {"patient_id"}, f"{key}: incorrect patient fields")
        demographics = row["demographics"]
        require(demographics["additional_attributes"].get("synthetic") is True, "Unmarked patient")
        require("bmi" not in demographics, "BMI must not be supplied")
        model = StructuredPatientContext.model_validate(row)
        # Round-trip the supplied fields only; absent values must stay absent.
        supplied = model.model_dump(mode="json", exclude_unset=True)
        require(supplied == row, f"{key}: patient fields changed during parsing")
        missing_demo += any(demographics.get(field) is None
                            for field in ("age", "gender", "height_cm", "weight_kg"))
        for category in CATEGORIES - {"demographics"}:
            block = row[category]
            attributes = block.get("attributes") or {}
            text = block.get("text")
            if text is not None:
                require(text.strip(), f"{key}: blank text in {category}")
            kind = "both" if attributes and text else "attributes" if attributes else "text" if text else "empty"
            formats[kind] += 1
            for name, value in attributes.items():
                if value is False:
                    require(supplied[category]["attributes"][name] is False,
                            f"{key}: lost explicit false in {category}")
                    false_count += 1
        patient_ids.add(key)
    require(false_count and missing_demo and len(formats) == 4, "Missing patient variation")
    for row in queries:
        require(set(row) == {"query_id", "patient_id", "original_query"}, "Unexpected query fields")
        require(row["patient_id"] in patient_ids, f"Unlinked query: {row['query_id']}")
    require({q["patient_id"] for q in queries} == patient_ids, "Patient without a query")
    # Count literal vocabulary matches; do not instantiate the extractor or build a graph.
    content = {row["chunk_id"]: row["content"].removeprefix(MARKER).strip() for row in chunks}
    entity_counts = {}
    for category, terms in RuleBasedEntityExtractor.DEFAULT_PATTERNS.items():
        pattern = re.compile(r"\b(?:" + "|".join(map(re.escape, terms)) + r")\b", re.I)
        entity_counts[category.value] = sum(bool(pattern.search(body)) for body in content.values())
    require({kind.value for kind in MedicalEntityType} == {k for k, n in entity_counts.items() if n},
            "Missing medical vocabulary category")

    # Check the documented wording edits only, not pairwise similarity or ranking.
    variants = [(1, 7, "the landing", "the upper landing"), (3, 9, "blank.", "unfilled.")]
    for first, second, before, after in variants:
        left = content[f"CAD_DOC_{first:03d}_CHUNK_001"]
        right = content[f"CAD_DOC_{second:03d}_CHUNK_001"]
        require(before in left and left.replace(before, after, 1) == right,
                f"Documented near-duplicate fixture changed: {first:03d} and {second:03d}")
    return {
        "documents": len(docs), "chunks": len(chunks), "patients": len(patients),
        "queries": len(queries), "document_types": dict(Counter(d["document_type"] for d in docs)),
        "patient_categories": len(CATEGORIES), "category_formats": dict(formats),
        "incomplete_demographics": missing_demo, "preserved_false": false_count,
        "entity_categories_by_chunk": entity_counts, "near_duplicate_pairs": len(variants),
        "unique_passages": len(set(content.values())),
    }


if __name__ == "__main__":
    try:
        print(json.dumps(validate(), indent=2))
        print("PASS: Pydantic, identifiers, cross-file links, markers and coverage.")
    except (ValueError, KeyError, OSError, TypeError) as exc:
        print(f"Dataset validation failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
