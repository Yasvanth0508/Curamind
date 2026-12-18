"""Medical entity extraction interfaces for Neo4j Knowledge Graph construction.

Defines entity contracts, deterministic ID generation across the 7 approved
Neo4j node types (Docs/DB-design.md), and reusable extractor interfaces
supporting rule/pattern extraction and optional ScispaCy integration.
"""

from __future__ import annotations

import hashlib
import re
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Sequence

from pydantic import Field

from src.contracts import (
    ConfigurationError,
    ContractBaseModel,
    EvidenceChunk,
    MedicalEntityType,
    load_yaml_config,
)
from src.logging_config import get_logger

DEFAULT_SETTINGS_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "settings.yaml"

logger = get_logger("knowledge_base.entity_extractor")

ENTITY_ID_PREFIX: dict[MedicalEntityType, str] = {
    MedicalEntityType.DISEASE: "DIS",
    MedicalEntityType.SYMPTOM: "SYM",
    MedicalEntityType.MEDICATION: "MED",
    MedicalEntityType.TREATMENT: "TRT",
    MedicalEntityType.RISK_FACTOR: "RSK",
    MedicalEntityType.DIAGNOSTIC_TEST: "TST",
    MedicalEntityType.CLINICAL_OUTCOME: "OUT",
}

ENTITY_ID_PROPERTY: dict[MedicalEntityType, str] = {
    MedicalEntityType.DISEASE: "disease_id",
    MedicalEntityType.SYMPTOM: "symptom_id",
    MedicalEntityType.MEDICATION: "medication_id",
    MedicalEntityType.TREATMENT: "treatment_id",
    MedicalEntityType.RISK_FACTOR: "risk_id",
    MedicalEntityType.DIAGNOSTIC_TEST: "test_id",
    MedicalEntityType.CLINICAL_OUTCOME: "outcome_id",
}


class ExtractedEntity(ContractBaseModel):
    """Normalized medical entity linked to its supporting evidence chunk."""

    entity_id: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    label: MedicalEntityType
    chunk_id: str = Field(..., max_length=80)
    document_id: str = Field(..., max_length=50)
    source_method: str = "pattern"


def generate_entity_id(label: MedicalEntityType, name: str) -> str:
    """Create a deterministic unique ID for a Neo4j medical entity node."""
    prefix = ENTITY_ID_PREFIX[label]
    normalized = re.sub(r"\s+", " ", name.strip().lower())
    digest = hashlib.sha1(f"{label.value}:{normalized}".encode("utf-8")).hexdigest()[:10].upper()
    return f"{prefix}_{digest}"


class BaseEntityExtractor(ABC):
    """Abstract interface for medical entity extractors."""

    @abstractmethod
    def extract(self, chunk: EvidenceChunk) -> list[ExtractedEntity]:
        """Extract normalized medical entities from a clinical evidence chunk."""

    def extract_batch(self, chunks: Sequence[EvidenceChunk]) -> list[ExtractedEntity]:
        """Extract entities across multiple evidence chunks."""
        results: list[ExtractedEntity] = []
        for chunk in chunks:
            results.extend(self.extract(chunk))
        return results


class RuleBasedEntityExtractor(BaseEntityExtractor):
    """Dictionary/pattern-based entity extractor interface with optional ScispaCy hook."""

    DEFAULT_PATTERNS: dict[MedicalEntityType, tuple[str, ...]] = {
        MedicalEntityType.DISEASE: (
            "coronary artery disease",
            "chronic coronary syndrome",
            "myocardial infarction",
            "hypertension",
            "diabetes mellitus",
            "heart failure",
        ),
        MedicalEntityType.SYMPTOM: (
            "chest pain",
            "angina",
            "breathlessness",
            "dyspnea",
            "palpitations",
        ),
        MedicalEntityType.MEDICATION: (
            "aspirin",
            "clopidogrel",
            "statin",
            "atorvastatin",
            "beta-blocker",
            "ace inhibitor",
        ),
        MedicalEntityType.TREATMENT: (
            "percutaneous coronary intervention",
            "coronary artery bypass grafting",
            "revascularization",
            "antiplatelet therapy",
        ),
        MedicalEntityType.RISK_FACTOR: (
            "smoking",
            "hyperlipidemia",
            "high cholesterol",
            "obesity",
            "family history",
        ),
        MedicalEntityType.DIAGNOSTIC_TEST: (
            "ecg",
            "electrocardiogram",
            "echocardiography",
            "coronary angiography",
            "troponin",
        ),
        MedicalEntityType.CLINICAL_OUTCOME: (
            "major adverse cardiovascular events",
            "mortality",
            "stroke",
            "bleeding",
        ),
    }

    def __init__(
        self,
        patterns: dict[MedicalEntityType, Sequence[str]] | None = None,
        use_scispacy: bool = False,
        settings_path: Path | str | None = None,
    ) -> None:
        self.patterns = patterns or self.DEFAULT_PATTERNS
        self.use_scispacy = use_scispacy
        self._nlp: Any = None

        cfg_path = Path(settings_path) if settings_path else DEFAULT_SETTINGS_PATH
        settings = load_yaml_config(cfg_path)
        kg_cfg = settings.get("knowledge_graph", {})
        self.spacy_model_name = kg_cfg.get("default_spacy_model", "en_core_sci_sm")

    def _load_scispacy(self) -> Any:
        if self._nlp is not None:
            return self._nlp
        try:
            import spacy
        except ImportError as exc:
            raise ConfigurationError(
                "spacy/scispacy is not installed. Disable use_scispacy or install scispacy."
            ) from exc
        logger.info("Loading ScispaCy model: %s", self.spacy_model_name)
        self._nlp = spacy.load(self.spacy_model_name)
        return self._nlp

    def extract(self, chunk: EvidenceChunk) -> list[ExtractedEntity]:
        """Extract matched medical entities with chunk_id traceability."""
        if self.use_scispacy:
            self._load_scispacy()

        lowered = chunk.content.lower()
        found: list[ExtractedEntity] = []
        seen_ids: set[str] = set()

        for label, terms in self.patterns.items():
            for term in terms:
                if re.search(rf"\b{re.escape(term.lower())}\b", lowered):
                    canonical = term.strip().title() if len(term) > 3 else term.strip().upper()
                    ent_id = generate_entity_id(label, canonical)
                    if ent_id not in seen_ids:
                        seen_ids.add(ent_id)
                        found.append(
                            ExtractedEntity(
                                entity_id=ent_id,
                                name=canonical,
                                label=label,
                                chunk_id=chunk.chunk_id,
                                document_id=chunk.document_id,
                                source_method="pattern",
                            )
                        )
        return found
