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
            rows,_ = mentions(chunk,self._load_scispacy()(chunk.content))
            return list({r['entity_id']:ExtractedEntity.model_validate({k:r[k] for k in ExtractedEntity.model_fields})
                         for r in rows}.values())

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


# Longest explicit concept wins. Unmapped NER spans are never assigned a default label.
TERMS = {
    'Disease': 'Coronary artery disease|CAD\nMyocardial infarction|MI|heart attack\nChronic coronary syndrome|chronic coronary syndromes\nAcute coronary syndrome|ACS\nHeart failure\nAtrial fibrillation\nCoronary atherosclerosis\nPeripheral artery disease\nChronic kidney disease|CKD\nST-elevation myocardial infarction|STEMI\nNon-ST-elevation myocardial infarction|NSTEMI',
    'Symptom': """Angina|angina pectoris
Stable angina
Unstable angina
Refractory angina
Chest pain
Dyspnea|dyspnoea|breathlessness|shortness of breath
Palpitations
Fatigue
Syncope""",
    'Medication': """Aspirin|acetylsalicylic acid
Clopidogrel
Ticagrelor
Prasugrel
Statin|statins
Atorvastatin
Rosuvastatin
Simvastatin
Beta-blocker|beta-blockers|beta blockers|beta blocker|β-blockers
ACE inhibitor|ACE inhibitors
Ezetimibe
Evolocumab
Alirocumab
Nitroglycerin
Ranolazine
Trimetazidine
Allopurinol
Empagliflozin
Colchicine
Rivaroxaban
Nitrate|nitrates
Calcium channel blocker|calcium channel blockers""",
    'Treatment': """Percutaneous coronary intervention|PCI|percutaneous coronary interventions
Coronary artery bypass grafting|CABG|coronary artery bypass surgery
Revascularization|revascularisation
Coronary revascularization|coronary revascularisation
Cardiac rehabilitation
Dual antiplatelet therapy|DAPT
Antiplatelet therapy
Smoking cessation
Drug-eluting stent|drug-eluting stents
Angioplasty""",
    'RiskFactor': """Hypertension|high blood pressure
Diabetes mellitus|diabetes
Type 2 diabetes mellitus|type 2 diabetes|T2DM
Type 1 diabetes mellitus|type 1 diabetes|T1DM
Smoking|cigarette smoking
Dyslipidemia|dyslipidaemia
Obesity
Hyperlipidemia
Hypercholesterolemia|high cholesterol
Physical inactivity""",
    'DiagnosticTest': """Electrocardiogram|ECG|EKG|electrocardiography
Echocardiography|echocardiogram
Stress echocardiography
Coronary angiography
Coronary computed tomography angiography|CCTA|coronary CT angiography
Stress testing|stress test
Exercise stress test
Fractional flow reserve|FFR
Myocardial perfusion imaging""",
    'ClinicalOutcome': """Mortality
All-cause mortality
Cardiovascular mortality
Major adverse cardiovascular events|MACE
Major adverse cardiac events
Bleeding
Major bleeding
Stroke
Hospitalization|hospitalisation
Restenosis
Stent thrombosis
Cardiovascular death"""
}


def normalized(value):
    return ' '.join(re.sub('[‐‑–]', '-', value.casefold()).split())


ALIASES = {}
for category, lines in TERMS.items():
    for line in lines.splitlines():
        for term in line.split('|'):
            ALIASES[normalized(term)] = (MedicalEntityType(category),line.split('|')[0])
PATTERN = re.compile(r'(?<!\w)(?:'+'|'.join(re.escape(t).replace(r'\ ',r'\s+').replace(r'\-', '[-‐‑–]')
                     for t in sorted(ALIASES,key=len,reverse=True))+r')(?!\w)',re.I)


def assertion(sentence, start, end):
    from .relationship_extractor import NEGATION_PATTERN, SPECULATION_PATTERN
    before = re.split(r'[;|\n]|\b(?:but|however|whereas)\b',sentence[:start].lower())[-1]
    before = ' '.join(before.split()[-9:])
    after = sentence[end:].lower()
    uncertain = bool(SPECULATION_PATTERN.search(before) or re.search(
        r'\b(?:suspected|possible|probable|potential|rule out|cannot exclude|cannot rule out)\b',before)
        or re.match(r'\s+(?:cannot be excluded|is suspected)',after))
    negated = bool(NEGATION_PATTERN.search(before) or re.search(r'\b(?:denies|denied|negative for)\b',before)
                   or re.match(r'\s+(?:was |is )?(?:ruled out|absent)',after))
    if re.search('cannot (?:exclude|rule out)|not only',before):
        negated = False
    family = bool(re.search('family history|familial history',before))
    historical = bool(re.search(r'\b(?:history of|prior|previous|past)\b',before)) and not family
    conditional = bool(re.search(r'\b(?:if|unless|hypothetical|would|in case of)\b',before))
    confirmed = bool(re.search(r'\b(?:confirmed|diagnosed with|documented)\b',before)) and not any(
        (negated,uncertain,family,historical,conditional))
    return dict(negated=negated,uncertain=uncertain,family_history=family,historical=historical,
                conditional=conditional,explicit_confirmation=confirmed)


def mentions(chunk,doc):
    if doc.text!=chunk.content:
        raise ValueError('Source mismatch')
    detected = {(e.start_char,e.end_char):e for e in doc.ents}
    candidates = {}
    for span,e in detected.items():
        alias = ALIASES.get(normalized(e.text))
        if alias:
            candidates[span] = (*alias,'scispacy')
    for m in PATTERN.finditer(doc.text):
        candidates.setdefault(m.span(),(*ALIASES[normalized(m.group())],'terminology'))
    result = []
    last = -1
    for (left,right),(label,name,method) in sorted(candidates.items(),key=lambda item:(item[0][0],-item[0][1])):
        if left<last:
            continue
        last = right
        raw = doc.text[left:right]
        span = doc.char_span(left,right,alignment_mode='expand')
        sentence = span.sent
        lo,hi = sentence.start_char,max(sentence.end_char,right)
        context = doc.text[lo:hi]
        entity = ExtractedEntity(entity_id=generate_entity_id(label,name),name=name,label=label,
            chunk_id=chunk.chunk_id,document_id=chunk.document_id,source_method=method)
        result.append(dict(**entity.model_dump(mode='json'),original_text=raw,start=left,end=right,
            mention_id=f'{chunk.chunk_id}:{left}:{right}',context=context,context_start=lo,context_end=hi,
            alias=normalized(raw)!=normalized(name),**assertion(context,left-lo,right-lo)))
    return result, sum(normalized(e.text) not in ALIASES for e in detected.values())
