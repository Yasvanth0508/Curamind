"""Medical relationship extraction interfaces for Neo4j Knowledge Graph.

Enforces the approved relationship endpoints from Docs/DB-design.md and
provides a reusable extraction interface linking extracted entities and
supporting evidence chunks.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Sequence

from pydantic import Field, model_validator

from src.contracts import (
    ContractBaseModel,
    EvidenceChunk,
    MedicalEntityType,
    Neo4jRelationshipType,
)
from src.knowledge_base.entity_extractor import ExtractedEntity

ALLOWED_RELATIONSHIP_ENDPOINTS: dict[
    Neo4jRelationshipType,
    tuple[MedicalEntityType, MedicalEntityType],
] = {
    Neo4jRelationshipType.HAS_SYMPTOM: (
        MedicalEntityType.DISEASE,
        MedicalEntityType.SYMPTOM,
    ),
    Neo4jRelationshipType.TREATED_BY: (
        MedicalEntityType.DISEASE,
        MedicalEntityType.MEDICATION,
    ),
    Neo4jRelationshipType.HAS_TREATMENT: (
        MedicalEntityType.DISEASE,
        MedicalEntityType.TREATMENT,
    ),
    Neo4jRelationshipType.ASSOCIATED_WITH: (
        MedicalEntityType.DISEASE,
        MedicalEntityType.RISK_FACTOR,
    ),
    Neo4jRelationshipType.DIAGNOSED_BY: (
        MedicalEntityType.DISEASE,
        MedicalEntityType.DIAGNOSTIC_TEST,
    ),
    Neo4jRelationshipType.HAS_OUTCOME: (
        MedicalEntityType.TREATMENT,
        MedicalEntityType.CLINICAL_OUTCOME,
    ),
    Neo4jRelationshipType.INTERACTS_WITH: (
        MedicalEntityType.MEDICATION,
        MedicalEntityType.MEDICATION,
    ),
}


class ExtractedRelationship(ContractBaseModel):
    """Validated medical relationship ready for Neo4j ingestion."""

    source_label: MedicalEntityType
    source_id: str = Field(..., min_length=1)
    relationship_type: Neo4jRelationshipType
    target_label: MedicalEntityType
    target_id: str = Field(..., min_length=1)
    chunk_id: str = Field(..., max_length=80)
    document_id: str = Field(..., max_length=50)

    @model_validator(mode="after")
    def validate_endpoints(self) -> ExtractedRelationship:
        rel = Neo4jRelationshipType(self.relationship_type)
        if rel == Neo4jRelationshipType.SUPPORTED_BY:
            raise ValueError("SUPPORTED_BY links entities to EvidenceChunk, use GraphEvidenceLink.")
        expected = ALLOWED_RELATIONSHIP_ENDPOINTS.get(rel)
        if expected is None:
            raise ValueError(f"Unsupported relationship type: {rel}")
        if (self.source_label, self.target_label) != (expected[0].value, expected[1].value):
            raise ValueError(
                f"Relationship {rel.value} requires {expected[0].value} -> {expected[1].value}, "
                f"got {self.source_label} -> {self.target_label}."
            )
        return self


class BaseRelationshipExtractor(ABC):
    """Abstract interface for clinical relationship extraction."""

    @abstractmethod
    def extract(
        self,
        entities: Sequence[ExtractedEntity],
        chunk: EvidenceChunk,
    ) -> list[ExtractedRelationship]:
        """Extract approved medical relationships from co-occurring entities."""


class RuleBasedRelationshipExtractor(BaseRelationshipExtractor):
    """Co-occurrence and schema-rule relationship extractor interface."""

    def extract(
        self,
        entities: Sequence[ExtractedEntity],
        chunk: EvidenceChunk,
    ) -> list[ExtractedRelationship]:
        """Build schema-valid candidate relationships within an evidence chunk."""
        by_label: dict[str, list[ExtractedEntity]] = {}
        for entity in entities:
            if entity.chunk_id == chunk.chunk_id:
                by_label.setdefault(str(entity.label), []).append(entity)

        relationships: list[ExtractedRelationship] = []
        seen: set[tuple[str, str, str]] = set()

        for rel_type, (src_type, tgt_type) in ALLOWED_RELATIONSHIP_ENDPOINTS.items():
            sources = by_label.get(src_type.value, [])
            targets = by_label.get(tgt_type.value, [])
            for src in sources:
                for tgt in targets:
                    if src.entity_id == tgt.entity_id:
                        continue
                    key = (src.entity_id, rel_type.value, tgt.entity_id)
                    if key in seen:
                        continue
                    seen.add(key)
                    relationships.append(
                        ExtractedRelationship(
                            source_label=src_type,
                            source_id=src.entity_id,
                            relationship_type=rel_type,
                            target_label=tgt_type,
                            target_id=tgt.entity_id,
                            chunk_id=chunk.chunk_id,
                            document_id=chunk.document_id,
                        )
                    )
        return relationships
