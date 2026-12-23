"""Evidence-grounded medical relationship extraction for Neo4j Knowledge Graph.

Validates clinical relationships against explicit supporting sentences,
directional cue patterns, and negation/uncertainty guards so relationships are
never created from entity co-occurrence alone. Enforces all approved node and
relationship schemas from Docs/DB-design.md.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Literal, Sequence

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

SENTENCE_SPLIT_PATTERN = re.compile(r"(?<=[.!?])\s+|\n+")

NEGATION_PATTERN = re.compile(
    r"\b("
    r"no|not|without|never|neither|nor|cannot|can't|did not|does not|do not|is not|are not|"
    r"was not|were not|lack of|absence of|ruled out|excluded|contraindicated|avoid|discontinued|"
    r"stopped|failed to|ineffective|no evidence of|not recommended|not associated with|"
    r"no effect on|no benefit|unlikely to"
    r")\b",
    re.IGNORECASE,
)

SPECULATION_PATTERN = re.compile(
    r"\b("
    r"may|might|could|possibly|potentially|hypothesized|hypothesis|speculative|unclear|"
    r"uncertain|whether|proposed|investigational|theoretically|warrants further study|"
    r"remains to be determined|future trials|preliminary|if"
    r")\b",
    re.IGNORECASE,
)

CONTRAST_BOUNDARY_PATTERN = re.compile(
    r"\b(however|whereas|unlike|except|on the other hand)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class _DirectionalCueSpec:
    """Explicit directional linguistic cues linking source and target entities."""

    source_before_target: tuple[re.Pattern[str], ...]
    target_before_source: tuple[re.Pattern[str], ...]


def _compile_cues(*phrases: str) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(rf"\b{p}\b", re.IGNORECASE) for p in phrases)


RELATIONSHIP_CUE_SPECS: dict[Neo4jRelationshipType, _DirectionalCueSpec] = {
    Neo4jRelationshipType.HAS_SYMPTOM: _DirectionalCueSpec(
        source_before_target=_compile_cues(
            r"presenting with",
            r"presents with",
            r"manifesting with",
            r"manifesting as",
            r"manifests with",
            r"characterized by",
            r"causes",
            r"accompanied by",
            r"symptoms(?: of)? include",
        ),
        target_before_source=_compile_cues(
            r"secondary to",
            r"due to",
            r"caused by",
            r"symptom of",
            r"symptoms of",
            r"in patients with",
            r"associated with",
        ),
    ),
    Neo4jRelationshipType.TREATED_BY: _DirectionalCueSpec(
        source_before_target=_compile_cues(
            r"treated with",
            r"managed with",
            r"therapy with",
            r"receives",
            r"receiving",
            r"prescribed",
            r"administered",
            r"responds to",
        ),
        target_before_source=_compile_cues(
            r"(?:is |are )?recommended (?:in|for)",
            r"(?:is |are )?indicated for",
            r"(?:is |are )?used (?:to treat|for)",
            r"treats",
            r"for the treatment of",
            r"for the management of",
            r"prescribed for",
        ),
    ),
    Neo4jRelationshipType.HAS_TREATMENT: _DirectionalCueSpec(
        source_before_target=_compile_cues(
            r"treated with",
            r"managed with",
            r"undergoing",
            r"requires",
            r"receives",
            r"managed by",
        ),
        target_before_source=_compile_cues(
            r"(?:is |are )?indicated for",
            r"(?:is |are )?recommended (?:in|for)",
            r"(?:is |are )?used for",
            r"treats",
            r"for the treatment of",
            r"for the management of",
            r"in patients with",
        ),
    ),
    Neo4jRelationshipType.ASSOCIATED_WITH: _DirectionalCueSpec(
        source_before_target=_compile_cues(
            r"associated with",
            r"linked to",
            r"attributed to",
            r"aggravated by",
            r"risk factors? (?:include|such as)",
        ),
        target_before_source=_compile_cues(
            r"increases (?:the )?risk of",
            r"risk factor for",
            r"predisposes to",
            r"contributes to",
            r"associated with",
            r"linked to",
        ),
    ),
    Neo4jRelationshipType.DIAGNOSED_BY: _DirectionalCueSpec(
        source_before_target=_compile_cues(
            r"diagnosed (?:by|with)",
            r"evaluated (?:by|with)",
            r"assessed (?:by|with)",
            r"detected (?:by|with)",
            r"confirmed (?:by|with)",
            r"screened with",
        ),
        target_before_source=_compile_cues(
            r"diagnoses",
            r"detects",
            r"evaluates",
            r"assesses",
            r"confirms",
            r"used to diagnose",
            r"diagnostic for",
            r"evaluation of",
        ),
    ),
    Neo4jRelationshipType.HAS_OUTCOME: _DirectionalCueSpec(
        source_before_target=_compile_cues(
            r"reduces",
            r"decreases",
            r"lowers",
            r"prevents",
            r"improves",
            r"leads to",
            r"results in",
            r"associated with (?:reduced|lower|improved)",
        ),
        target_before_source=_compile_cues(
            r"reduced by",
            r"decreased by",
            r"lowered by",
            r"prevented by",
            r"improved by",
        ),
    ),
    Neo4jRelationshipType.INTERACTS_WITH: _DirectionalCueSpec(
        source_before_target=_compile_cues(
            r"interacts with",
            r"interaction with",
            r"co-administered with",
            r"combined with",
            r"concomitant(?:ly)? with",
            r"potentiates",
            r"antagonizes",
        ),
        target_before_source=_compile_cues(
            r"interacts with",
            r"interaction with",
            r"co-administered with",
            r"combined with",
            r"concomitant(?:ly)? with",
        ),
    ),
}


def split_sentences(text: str) -> list[str]:
    """Split evidence chunk text into trimmed sentences."""
    return [part.strip() for part in SENTENCE_SPLIT_PATTERN.split(text.strip()) if part.strip()]


class ExtractedRelationship(ContractBaseModel):
    """Validated, evidence-grounded medical relationship ready for Neo4j ingestion."""

    source_label: MedicalEntityType
    source_id: str = Field(..., min_length=1)
    relationship_type: Neo4jRelationshipType
    target_label: MedicalEntityType
    target_id: str = Field(..., min_length=1)
    chunk_id: str = Field(..., max_length=80)
    document_id: str = Field(..., max_length=50)
    supporting_sentence: str = Field(..., min_length=1)
    validation_method: str = Field(default="sentence_cue_rule_v1", min_length=1)
    validation_status: Literal["validated"] = "validated"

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
        if not self.supporting_sentence.strip():
            raise ValueError("supporting_sentence must not be empty.")
        return self


class BaseRelationshipExtractor(ABC):
    """Abstract interface for clinical relationship extraction."""

    @abstractmethod
    def extract(
        self,
        entities: Sequence[ExtractedEntity],
        chunk: EvidenceChunk,
    ) -> list[ExtractedRelationship]:
        """Extract validated medical relationships grounded in chunk text."""


class RuleBasedRelationshipExtractor(BaseRelationshipExtractor):
    """Sentence-level, cue-verified, negation/speculation-guarded relationship extractor."""

    @staticmethod
    def _find_entity_spans(sentence: str, entity_name: str) -> list[tuple[int, int]]:
        pattern = re.compile(rf"\b{re.escape(entity_name.strip())}\b", re.IGNORECASE)
        return [(m.start(), m.end()) for m in pattern.finditer(sentence)]

    @staticmethod
    def _has_negation_or_speculation(clause_text: str) -> bool:
        return bool(
            NEGATION_PATTERN.search(clause_text) or SPECULATION_PATTERN.search(clause_text)
        )

    @classmethod
    def _validate_sentence_link(
        cls,
        sentence: str,
        rel_type: Neo4jRelationshipType,
        src_spans: list[tuple[int, int]],
        tgt_spans: list[tuple[int, int]],
    ) -> bool:
        cue_spec = RELATIONSHIP_CUE_SPECS.get(rel_type)
        if cue_spec is None:
            return False

        for s_start, s_end in src_spans:
            for t_start, t_end in tgt_spans:
                if s_start == t_start and s_end == t_end:
                    continue

                if s_end <= t_start:
                    between = sentence[s_end:t_start]
                    context_window = sentence[max(0, s_start - 35) : min(len(sentence), t_end + 25)]
                    patterns = cue_spec.source_before_target
                elif t_end <= s_start:
                    between = sentence[t_end:s_start]
                    context_window = sentence[max(0, t_start - 35) : min(len(sentence), s_end + 25)]
                    patterns = cue_spec.target_before_source
                else:
                    continue

                if CONTRAST_BOUNDARY_PATTERN.search(between):
                    continue
                if cls._has_negation_or_speculation(context_window):
                    continue
                if any(pat.search(between) for pat in patterns):
                    return True
        return False

    def extract(
        self,
        entities: Sequence[ExtractedEntity],
        chunk: EvidenceChunk,
    ) -> list[ExtractedRelationship]:
        """Extract only relationships explicitly supported by non-negated, non-speculative sentences."""
        chunk_entities = [e for e in entities if e.chunk_id == chunk.chunk_id]
        if len(chunk_entities) < 2:
            return []

        by_label: dict[str, list[ExtractedEntity]] = {}
        for entity in chunk_entities:
            by_label.setdefault(str(entity.label), []).append(entity)

        sentences = split_sentences(chunk.content)
        relationships: list[ExtractedRelationship] = []
        seen: set[tuple[str, str, str]] = set()

        for sentence in sentences:
            entity_spans: dict[str, list[tuple[int, int]]] = {}
            for entity in chunk_entities:
                spans = self._find_entity_spans(sentence, entity.name)
                if spans:
                    entity_spans[entity.entity_id] = spans

            if len(entity_spans) < 2:
                continue

            for rel_type, (src_type, tgt_type) in ALLOWED_RELATIONSHIP_ENDPOINTS.items():
                sources = by_label.get(src_type.value, [])
                targets = by_label.get(tgt_type.value, [])
                for src in sources:
                    src_spans = entity_spans.get(src.entity_id)
                    if not src_spans:
                        continue
                    for tgt in targets:
                        if src.entity_id == tgt.entity_id:
                            continue
                        tgt_spans = entity_spans.get(tgt.entity_id)
                        if not tgt_spans:
                            continue

                        dedup_key = (
                            (
                                tuple(sorted((src.entity_id, tgt.entity_id)))[0],
                                rel_type.value,
                                tuple(sorted((src.entity_id, tgt.entity_id)))[1],
                            )
                            if rel_type == Neo4jRelationshipType.INTERACTS_WITH
                            else (src.entity_id, rel_type.value, tgt.entity_id)
                        )
                        if dedup_key in seen:
                            continue

                        if not self._validate_sentence_link(sentence, rel_type, src_spans, tgt_spans):
                            continue

                        seen.add(dedup_key)
                        relationships.append(
                            ExtractedRelationship(
                                source_label=src_type,
                                source_id=src.entity_id,
                                relationship_type=rel_type,
                                target_label=tgt_type,
                                target_id=tgt.entity_id,
                                chunk_id=chunk.chunk_id,
                                document_id=chunk.document_id,
                                supporting_sentence=sentence,
                                validation_method="sentence_cue_rule_v1",
                                validation_status="validated",
                            )
                        )
        return relationships


def normalized_token(span,mention):
    return span.start_char!=mention['start'] or span.end_char!=mention['end']


class DependencyRelationshipExtractor(RuleBasedRelationshipExtractor):
    """Mention-aware offline audit. Only explicit predicate links can pass."""
    verbs = {
        'HAS_SYMPTOM': ('present','manifest','cause','characterize'),
        'TREATED_BY': ('treat','manage','prescribe','recommend','indicate'),
        'HAS_TREATMENT': ('treat','manage','recommend','indicate','require'),
        'ASSOCIATED_WITH': ('associate','link','predispose','increase','contribute'),
        'DIAGNOSED_BY': ('diagnose','detect','confirm'),
        'HAS_OUTCOME': ('reduce','decrease','lower','prevent','improve','increase','associate','lead','result'),
        'INTERACTS_WITH': ('interact','potentiate','antagonize'),
    }

    @staticmethod
    def link(left,right,kind,forward,between):
        subject = left.root
        obj = right.root
        verb = subject.head
        if subject.dep_ not in ('nsubj','nsubjpass') or not subject.i<verb.i<obj.i:
            return None
        lemma = verb.lemma_.lower()
        if lemma not in DependencyRelationshipExtractor.verbs[kind.value]:
            return None
        if obj.dep_ not in ('dobj','obj','nmod','obl'):
            return None
        if obj.head!=verb and not (obj.head.lower_ in ('risk','incidence','rate','rates') and obj.head.head==verb):
            return None
        spec = RELATIONSHIP_CUE_SPECS[kind]
        patterns = spec.source_before_target if forward else spec.target_before_source
        cue = any(p.search(between) for p in patterns)
        if kind.value=='HAS_OUTCOME' and forward:
            cue = cue or lemma in ('reduce','decrease','lower','increase','prevent','improve') or 'associated with' in between.lower()
        if kind.value=='ASSOCIATED_WITH' and lemma=='associate':
            cue = bool(re.search(r'associated .{0,40}with\b',between,re.I))
        if not cue:
            return None
        return dict(subject=subject.text,predicate=verb.text,object=obj.text,lemma=lemma,
                    subject_dependency=subject.dep_,object_dependency=obj.dep_,predicate_start=verb.idx)

    def candidates(self,chunk,rows,doc):
        from itertools import combinations
        from hashlib import sha256
        if doc.text!=chunk.content or not doc.has_annotation('DEP'):
            raise ValueError('Missing parse or text mismatch')
        spans = {}
        for m in rows:
            span = doc.char_span(m['start'],m['end'],alignment_mode='expand')
            if not span or m['chunk_id']!=chunk.chunk_id or m['document_id']!=chunk.document_id or chunk.content[m['start']:m['end']]!=m['original_text']:
                raise ValueError('Invalid mention')
            spans[m['mention_id']] = (m,span)
        for (a,left),(b,right) in combinations(sorted(spans.values(),key=lambda v:v[0]['start']),2):
            if left.sent!=right.sent or a['entity_id']==b['entity_id']:
                continue
            sentence = left.sent
            between = doc.text[a['end']:b['start']]
            if '|' in sentence.text or ';' in between or '\n' in between:
                continue
            for kind,(src,dst) in ALLOWED_RELATIONSHIP_ENDPOINTS.items():
                forward = (a['label'],b['label'])==(src.value,dst.value)
                if not forward and (a['label'],b['label'])!=(dst.value,src.value):
                    continue
                source,target = (a,b) if forward else (b,a)
                key = ':'.join([source['entity_id'],kind.value,target['entity_id']])
                link = self.link(left,right,kind,forward,between)
                local = sentence.text
                negative = bool(NEGATION_PATTERN.search(local) or re.search(r'\b(?:neither|denied|non-significant)\b',local,re.I))
                possible = bool(SPECULATION_PATTERN.search(local) or re.search(r'\b(?:suspected|possible|potential|likely|suggests?|appears?|rule out)\b',local,re.I))
                flags = dict(negated=negative,uncertain=possible,
                             historical=bool(re.search(r'\b(?:previously|history of|prior|previous|historical)\b',local,re.I)),
                             conditional=bool(re.search(r'\b(?:if|unless|would|hypothetical|should|assuming)\b|\?',local,re.I)),
                             family_history=bool(re.search('family history|familial history',local,re.I)))
                for flag in flags:
                    flags[flag] |= bool(a.get(flag) or b.get(flag))
                reason = 'no_direct_predicate' if not link else 'context_hold' if any(flags.values()) else None
                if not reason and (normalized_token(left,a) or normalized_token(right,b)):
                    reason='partial_token'
                fields = dict(source_id=source['entity_id'],target_id=target['entity_id'],source_label=src.value,
                    target_label=dst.value,relationship_type=kind.value,chunk_id=chunk.chunk_id,document_id=chunk.document_id,
                    supporting_sentence=local,validation_method='scispacy_dependency_cue_v1')
                rid = sha256(key.encode()).hexdigest()[:24]
                eid = f'{rid}:{chunk.chunk_id}:{sentence.start_char}:{source["start"]}:{target["start"]}'
                yield dict(**fields,relationship_id=rid,evidence_id=eid,source_mention=source['mention_id'],
                           target_mention=target['mention_id'],sentence_start=sentence.start_char,sentence_end=sentence.end_char,
                           syntax=link,**flags,rejection=reason)
