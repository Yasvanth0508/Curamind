"""Five-criteria patient-aware evidence relevance scorer for CuraMind (Part 2, Step 6).

Computes normalized [0, 1] scores for:
  Q - Query Relevance (0.30)
  P - Patient Context Relevance (0.30)
  G - Knowledge Graph Relevance (0.15)
  C - Evidence Quality (0.15)
  R - Evidence Recency (0.10)
using configurable weights, normalization, and missing-value rules from config/ranking.yaml.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

import numpy as np
from sklearn.metrics.pairwise import cosine_similarity
from sklearn.preprocessing import MinMaxScaler

from src.contracts import (
    ConfigurationError,
    ConsolidatedCandidate,
    GeneratedQueryPayload,
    GraphQuery,
    QueryProcessingResult,
    RankingSettingsConfig,
    RetrievalMethod,
    StructuredPatientContext,
    load_yaml_config,
)
from src.logging_config import get_logger

DEFAULT_RANKING_CONFIG_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "ranking.yaml"

logger = get_logger("ranking.relevance_scorer")

TOKEN_PATTERN = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class QualityIndicatorDetail:
    """Single explicit quality indicator evaluated from evidence metadata."""

    indicator_name: str
    raw_value: Any
    mapped_score: float
    source: str


@dataclass(frozen=True)
class QualityAssessment:
    """Transparent evidence quality assessment with availability and provenance."""

    score: float | None
    available: bool
    method: str
    indicators_used: list[QualityIndicatorDetail] = field(default_factory=list)
    descriptive_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CriterionScores:
    """Intermediate 5-criterion scores and final weighted score for one candidate."""

    chunk_id: str
    query_relevance: float
    patient_relevance: float
    graph_relevance: float
    evidence_quality: float | None
    evidence_recency: float
    final_score: float
    missing_criteria: tuple[str, ...] = ()
    evidence_quality_available: bool = True
    quality_assessment: QualityAssessment | None = None
    effective_weights: dict[str, float] = field(default_factory=dict)


def _tokenize(text: str) -> set[str]:
    return {t for t in TOKEN_PATTERN.findall(text.lower()) if len(t) > 1}


def _extract_patient_terms(
    patient_context: StructuredPatientContext | dict[str, Any] | None,
    selected_attributes: dict[str, Any] | None = None,
) -> tuple[set[str], str]:
    """Collect normalized clinical terms and summary text from patient context."""
    parts: list[str] = []

    categories = set(StructuredPatientContext.model_fields) - {
        'patient_id', 'missing_categories', 'missing_fields', 'demographics'
    }
    demographics = {'age', 'gender', 'height_cm', 'weight_kg', 'bmi'}
    excluded = {'name', 'full_name', 'patient_name', 'first_name', 'last_name', 'patient_id',
                'id', 'email', 'phone', 'address', 'mrn', 'dob', 'date_of_birth', 'hobby',
                'hobbies', 'additional_attributes', 'missing_fields', 'missing_categories'}

    def collect(obj: Any) -> None:
        if isinstance(obj, dict):
            for key, value in obj.items():
                key = str(key).lower().strip().replace(' ', '_')
                if key in excluded or value is None or value is False:
                    continue
                if value is True:
                    parts.append(key.replace('_', ' '))
                elif isinstance(value, (int, float)):
                    parts.extend([key.replace('_', ' '), str(value)])
                else:
                    collect(value)
        elif isinstance(obj, list):
            for item in obj:
                collect(item)
        elif isinstance(obj, str):
            parts.append(obj)

    def clinical_sections(data: dict[str, Any]) -> None:
        for key, value in data.items():
            field_name = key.strip().lower().replace(' ', '_')
            if field_name == 'demographics' and isinstance(value, dict):
                collect({k: v for k, v in value.items() if k.lower() in demographics})
            elif field_name in categories or field_name in demographics or field_name == 'conditions':
                collect({field_name: value})

    if selected_attributes:
        clinical_sections(selected_attributes)
    if patient_context is not None:
        data = patient_context.model_dump(exclude_none=True) if isinstance(patient_context, StructuredPatientContext) else patient_context
        clinical_sections(data)

    summary = " ".join(parts)
    return _tokenize(summary), summary


class RelevanceScorer:
    """Computes five normalized evidence relevance criteria and weighted final scores."""

    def __init__(
        self,
        ranking_config_path: Path | str | None = None,
        config: RankingSettingsConfig | None = None,
    ) -> None:
        if config is not None:
            self.config = config
        else:
            cfg_path = Path(ranking_config_path) if ranking_config_path else DEFAULT_RANKING_CONFIG_PATH
            raw_cfg = load_yaml_config(cfg_path)
            rank_section = raw_cfg.get("ranking")
            if not isinstance(rank_section, dict):
                raise ConfigurationError("Missing 'ranking' section in ranking.yaml.")
            self.config = RankingSettingsConfig.model_validate(rank_section)

        self._rubric_lookup: dict[str, dict[str, dict[str, float]]] = {
            cat.strip().lower(): {
                ind.strip().lower(): {
                    val.strip().lower(): float(score) for val, score in mapping.items()
                }
                for ind, mapping in indicators.items()
            }
            for cat, indicators in self.config.evidence_quality_rubric.items()
        }

    @staticmethod
    def _component(value: float) -> float:
        if isinstance(value, bool) or not math.isfinite(float(value)) or not 0 <= float(value) <= 1:
            raise ValueError('Ranking components must be finite numbers in [0, 1].')
        return float(value)

    def clamp_score(self, value: float) -> float:
        if not math.isfinite(float(value)):
            raise ValueError('Non-finite score.')
        low = float(self.config.score_range.get("min", 0.0))
        high = float(self.config.score_range.get("max", 1.0))
        return round(min(high, max(low, float(value))), 4)

    def normalize_scores(self, values: Sequence[float]) -> list[float]:
        """Normalize a sequence of scores into configured score_range using scikit-learn."""
        if not values:
            return []
        arr = np.asarray(values, dtype=float)
        low = float(self.config.score_range.get("min", 0.0))
        high = float(self.config.score_range.get("max", 1.0))

        # Preserve already-bounded [low, high] values if uniform or single-element
        if len(arr) <= 1 or np.isclose(arr.min(), arr.max()):
            return [self.clamp_score(float(v)) for v in arr]

        if arr.min() >= low and arr.max() <= high:
            return [self.clamp_score(float(v)) for v in arr]

        if self.config.normalization_method == "min_max":
            scaler = MinMaxScaler(feature_range=(low, high))
            scaled = scaler.fit_transform(arr.reshape(-1, 1)).ravel()
            return [self.clamp_score(float(v)) for v in scaled]

        return [self.clamp_score(float(v)) for v in arr]

    def score_query_relevance(
        self,
        candidate: ConsolidatedCandidate,
        chunk_text: str | None = None,
        query_text: str | None = None,
    ) -> float:
        """Compute Query Relevance (Q) from retrieval scores and optional query-text overlap."""
        primary_scores = [
            float(candidate.method_scores[m])
            for m in (RetrievalMethod.SEMANTIC, RetrievalMethod.BM25)
            if m in candidate.method_scores
        ]
        if primary_scores:
            retrieval_component = sum(primary_scores) / len(primary_scores)
        elif RetrievalMethod.GRAPH in candidate.method_scores:
            retrieval_component = float(candidate.method_scores[RetrievalMethod.GRAPH])
        elif candidate.method_scores:
            retrieval_component = sum(candidate.method_scores.values()) / len(candidate.method_scores)
        else:
            retrieval_component = None

        lexical_component = None
        if chunk_text and query_text:
            q_tokens = _tokenize(query_text)
            c_tokens = _tokenize(chunk_text)
            if q_tokens and c_tokens:
                lexical_component = len(q_tokens & c_tokens) / len(q_tokens)

        if retrieval_component is not None and lexical_component is not None:
            w_ret = float(self.config.scoring.get("retrieval_score_weight", 0.70))
            w_lex = float(self.config.scoring.get("lexical_overlap_weight", 0.30))
            total_w = w_ret + w_lex
            blended = ((w_ret * retrieval_component) + (w_lex * lexical_component)) / total_w
            return self.clamp_score(blended)
        if retrieval_component is not None:
            return self.clamp_score(retrieval_component)
        if lexical_component is not None:
            return self.clamp_score(lexical_component)
        return self.clamp_score(self.config.missing_values.default_query_relevance)

    def score_patient_relevance(
        self,
        chunk_text: str | None = None,
        patient_terms: set[str] | None = None,
        chunk_embedding: Sequence[float] | None = None,
        patient_embedding: Sequence[float] | None = None,
    ) -> float:
        """Compute Patient Context Relevance (P) from patient terms and optional embedding match."""
        term_score = None
        if chunk_text and patient_terms:
            c_tokens = _tokenize(chunk_text)
            if c_tokens:
                term_score = len(patient_terms & c_tokens) / len(patient_terms)

        emb_score = None
        if chunk_embedding is not None and patient_embedding is not None:
            c_vec = np.asarray(chunk_embedding, dtype=float)
            p_vec = np.asarray(patient_embedding, dtype=float)
            if c_vec.shape != p_vec.shape or c_vec.ndim != 1 or not c_vec.size:
                raise ValueError('Patient and evidence vectors must be nonempty and aligned.')
            if not np.isfinite(c_vec).all() or not np.isfinite(p_vec).all():
                raise ValueError('Non-finite vector.')
            emb_score = float(cosine_similarity(c_vec.reshape(1, -1), p_vec.reshape(1, -1))[0][0])
            emb_score = max(0.0, min(1.0, emb_score))

        if term_score is not None and emb_score is not None:
            w_term = float(self.config.scoring.get("patient_term_weight", 0.70))
            w_sem = float(self.config.scoring.get("patient_semantic_weight", 0.30))
            total_w = w_term + w_sem
            return self.clamp_score(((w_term * term_score) + (w_sem * emb_score)) / total_w)
        if term_score is not None:
            return self.clamp_score(term_score)
        if emb_score is not None:
            return self.clamp_score(emb_score)
        return self.clamp_score(self.config.missing_values.default_patient_relevance)

    def score_graph_relevance(
        self,
        candidate: ConsolidatedCandidate,
        chunk_text: str | None = None,
        graph_query: GraphQuery | None = None,
    ) -> float:
        """Compute Knowledge Graph Relevance (G) from graph retrieval score and entity hits."""
        graph_score = candidate.method_scores.get(RetrievalMethod.GRAPH)
        if graph_score is None or RetrievalMethod.GRAPH not in candidate.retrieval_methods:
            return self.clamp_score(self.config.missing_values.default_graph_relevance)
        if graph_score == 0:
            return 0.0
        entity_overlap = None
        if chunk_text and graph_query and graph_query.entities:
            lowered = chunk_text.lower()
            hits = sum(1 for ent in graph_query.entities if ent.name.lower() in lowered)
            entity_overlap = hits / len(graph_query.entities)

        if entity_overlap is not None:
            return self.clamp_score(0.7 * float(graph_score) + 0.3 * entity_overlap)
        return self.clamp_score(float(graph_score))

    _INDICATOR_ALIASES: dict[str, str] = {
        "recommendation_strength": "recommendation_class",
        "explicit_grade": "grading_system",
        "amstar_rating": "methodology_quality",
        "grade_certainty": "quality_assessment",
    }

    _DESCRIPTIVE_METADATA_KEYS: tuple[str, ...] = (
        "document_type",
        "source",
        "publication_year",
        "trial_phase",
        "trial_status",
        "registration_id",
        "nct_id",
    )

    def assess_evidence_quality(
        self,
        evidence_meta: dict[str, Any] | None = None,
        document_type: str | None = None,
        quality_indicator: float | None = None,
    ) -> QualityAssessment:
        """Assess evidence quality strictly from explicit indicators; never invent from category."""
        meta = dict(evidence_meta or {})
        resolved_doc_type = document_type or meta.get("document_type")
        descriptive = {
            k: meta[k] for k in self._DESCRIPTIVE_METADATA_KEYS if meta.get(k) is not None
        }
        if resolved_doc_type and "document_type" not in descriptive:
            descriptive["document_type"] = resolved_doc_type

        indicators_used: list[QualityIndicatorDetail] = []

        explicit_q = quality_indicator if quality_indicator is not None else meta.get("quality_indicator")
        if explicit_q is not None:
            source_label = str(meta.get("quality_indicator_source") or meta.get("source") or "explicit_metadata")
            indicators_used.append(
                QualityIndicatorDetail(
                    indicator_name="quality_indicator",
                    raw_value=explicit_q,
                    mapped_score=self.clamp_score(self._component(explicit_q)),
                    source=source_label,
                )
            )

        # Merge nested quality_indicators dict with top-level rubric indicator keys
        candidate_fields: dict[str, Any] = {}
        nested = meta.get("quality_indicators")
        if isinstance(nested, dict):
            candidate_fields.update(nested)
        for k, v in meta.items():
            if k not in ("quality_indicators", "quality_indicator") and v is not None:
                candidate_fields.setdefault(k, v)

        if resolved_doc_type:
            cat_rubric = self._rubric_lookup.get(str(resolved_doc_type).strip().lower(), {})
        else:
            cat_rubric = {}

        # Search category rubric first; if doc_type absent, only match unambiguous explicit rubric keys
        rubrics_to_check = [cat_rubric] if cat_rubric else list(self._rubric_lookup.values())
        matched_names: set[str] = set()

        for raw_key, raw_val in candidate_fields.items():
            norm_key = self._INDICATOR_ALIASES.get(str(raw_key).strip().lower(), str(raw_key).strip().lower())
            if norm_key in matched_names:
                continue
            norm_val = str(raw_val).strip().lower() if not isinstance(raw_val, bool) else ("true" if raw_val else "false")
            for rubric in rubrics_to_check:
                val_map = rubric.get(norm_key)
                if val_map and norm_val in val_map:
                    matched_names.add(norm_key)
                    ind_source = str(
                        meta.get(f"{raw_key}_source")
                        or meta.get("quality_indicator_source")
                        or meta.get("source")
                        or resolved_doc_type
                        or "metadata"
                    )
                    indicators_used.append(
                        QualityIndicatorDetail(
                            indicator_name=norm_key,
                            raw_value=raw_val,
                            mapped_score=self.clamp_score(val_map[norm_val]),
                            source=ind_source,
                        )
                    )
                    break

        if not indicators_used:
            return QualityAssessment(
                score=None,
                available=False,
                method="unavailable",
                indicators_used=[],
                descriptive_metadata=descriptive,
            )

        mean_score = sum(item.mapped_score for item in indicators_used) / len(indicators_used)
        return QualityAssessment(
            score=self.clamp_score(mean_score),
            available=True,
            method="explicit_rubric",
            indicators_used=indicators_used,
            descriptive_metadata=descriptive,
        )

    def score_evidence_quality(
        self,
        document_type: str | None = None,
        quality_indicator: float | None = None,
        evidence_meta: dict[str, Any] | None = None,
    ) -> float | None:
        """Return explicit rubric quality score or None when unavailable (never category heuristic)."""
        assessment = self.assess_evidence_quality(
            evidence_meta=evidence_meta,
            document_type=document_type,
            quality_indicator=quality_indicator,
        )
        if assessment.available:
            return assessment.score
        if self.config.missing_quality_policy == "use_missing_default":
            return self.clamp_score(self.config.missing_values.default_evidence_quality)
        return None

    def get_effective_weights(
        self, evidence_quality_available: bool, missing: Sequence[str] = (),
    ) -> dict[str, float]:
        """Exclude unavailable criteria; measured zeros always retain their weight."""
        base = self.config.weights.model_dump()
        excluded = set(missing)
        if not evidence_quality_available:
            excluded.add('evidence_quality')
        if self.config.missing_quality_policy == 'use_missing_default':
            excluded.discard('evidence_quality')
        total = sum(w for key, w in base.items() if key not in excluded)
        return {key: w / total if total and key not in excluded else 0.0 for key, w in base.items()}

    def score_evidence_recency(
        self,
        publication_year: int | None = None,
        update_year: int | None = None,
    ) -> float:
        """Compute Evidence Recency (R) from publication/update year without inventing dates."""
        year = update_year if update_year is not None else publication_year
        if year is None:
            return self.clamp_score(self.config.missing_values.default_evidence_recency)

        rec_cfg = self.config.recency
        ref_year = int(rec_cfg.get("reference_year", 2026))
        max_age = max(1, int(rec_cfg.get("max_age_years", 15)))
        min_score = float(rec_cfg.get("min_score", 0.10))

        for date in (publication_year, update_year):
            if date is not None and (not re.fullmatch(r'[0-9]{4}', str(date)) or not 1900 < int(date) <= min(ref_year, 2100)):
                raise ValueError('Invalid or future evidence year.')
        age = ref_year - int(year)
        if age >= max_age:
            return self.clamp_score(min_score)
        raw = max(min_score, 1.0 - (age / max_age))
        return self.clamp_score(raw)

    def compute_final_score(
        self,
        query_relevance: float | None,
        patient_relevance: float | None,
        graph_relevance: float | None,
        evidence_quality: float | None,
        evidence_recency: float | None,
    ) -> float:
        """Use None for unavailable signals; never coerce invalid numbers to scores."""
        values = dict(query_relevance=query_relevance, patient_relevance=patient_relevance,
                      graph_relevance=graph_relevance, evidence_quality=evidence_quality,
                      evidence_recency=evidence_recency)
        missing = [k for k, v in values.items() if v is None]
        weights = self.get_effective_weights(evidence_quality is not None, missing)
        if evidence_quality is None and weights['evidence_quality']:
            values['evidence_quality'] = self.config.missing_values.default_evidence_quality
        score = sum(weights[k] * self._component(v) for k, v in values.items() if v is not None)
        return round(score, 5)

    def score_candidate(
        self,
        candidate: ConsolidatedCandidate,
        evidence_meta: dict[str, Any] | None = None,
        query_text: str | None = None,
        patient_terms: set[str] | None = None,
        patient_embedding: Sequence[float] | None = None,
        graph_query: GraphQuery | None = None,
    ) -> CriterionScores:
        """Score a single deduplicated candidate across all five criteria."""
        if evidence_meta is not None and not isinstance(evidence_meta, dict):
            raise TypeError('Evidence metadata must be a dictionary.')
        meta = evidence_meta or {}
        chunk_text = meta.get("content") or meta.get("text")
        if chunk_text is not None and not isinstance(chunk_text, str):
            raise TypeError('Evidence content must be text.')
        chunk_embedding = meta.get("embedding")

        q_score = self.score_query_relevance(candidate, chunk_text=chunk_text, query_text=query_text)
        p_score = self.score_patient_relevance(
            chunk_text=chunk_text,
            patient_terms=patient_terms,
            chunk_embedding=chunk_embedding,
            patient_embedding=patient_embedding,
        )
        g_score = self.score_graph_relevance(candidate, chunk_text=chunk_text, graph_query=graph_query)
        assessment = self.assess_evidence_quality(evidence_meta=meta)
        c_score = (
            assessment.score
            if assessment.available
            else (
                self.clamp_score(self.config.missing_values.default_evidence_quality)
                if self.config.missing_quality_policy == "use_missing_default"
                else None
            )
        )
        r_score = self.score_evidence_recency(
            publication_year=meta.get("publication_year"),
            update_year=meta.get("update_year"),
        )
        tokens = _tokenize(chunk_text or '')
        missing = []
        if not candidate.method_scores and not (tokens and _tokenize(query_text or '')):
            missing.append('query_relevance')
        if not (patient_terms and tokens) and not (patient_embedding is not None and chunk_embedding is not None):
            missing.append('patient_relevance')
        if RetrievalMethod.GRAPH not in candidate.method_scores or RetrievalMethod.GRAPH not in candidate.retrieval_methods:
            missing.append('graph_relevance')
        if not assessment.available:
            missing.append('evidence_quality')
        if meta.get('publication_year') is None and meta.get('update_year') is None:
            missing.append('evidence_recency')
        eff_weights = self.get_effective_weights(assessment.available, missing)
        components = dict(query_relevance=q_score, patient_relevance=p_score, graph_relevance=g_score,
                          evidence_quality=c_score, evidence_recency=r_score)
        final = self.compute_final_score(**{k: None if k in missing else v for k, v in components.items()})

        return CriterionScores(
            chunk_id=candidate.chunk_id,
            query_relevance=q_score,
            patient_relevance=p_score,
            graph_relevance=g_score,
            evidence_quality=c_score,
            evidence_recency=r_score,
            final_score=final,
            evidence_quality_available=assessment.available,
            quality_assessment=assessment,
            effective_weights=eff_weights,
            missing_criteria=tuple(missing),
        )

    def score_candidates(
        self,
        candidates: Sequence[ConsolidatedCandidate],
        evidence_metadata: dict[str, dict[str, Any]] | None = None,
        query_context: QueryProcessingResult | GeneratedQueryPayload | str | None = None,
        patient_context: StructuredPatientContext | dict[str, Any] | None = None,
        patient_embedding: Sequence[float] | None = None,
    ) -> list[CriterionScores]:
        """Score a batch of consolidated candidates."""
        query_text: str | None = None
        selected_attrs: dict[str, Any] | None = None
        graph_query: GraphQuery | None = None

        if isinstance(query_context, QueryProcessingResult):
            query_text = query_context.semantic_query
            selected_attrs = query_context.selected_patient_attributes
            graph_query = query_context.graph_query
        elif isinstance(query_context, GeneratedQueryPayload):
            query_text = query_context.semantic_query
            graph_query = query_context.graph_query
        elif isinstance(query_context, str):
            query_text = query_context
        elif query_context is not None:
            raise TypeError('Expected query text or a structured query.')

        patient_terms, _ = _extract_patient_terms(patient_context, selected_attributes=selected_attrs)
        meta_map = evidence_metadata or {}

        return [
            self.score_candidate(
                candidate=cand,
                evidence_meta=meta_map.get(cand.chunk_id),
                query_text=query_text,
                patient_terms=patient_terms,
                patient_embedding=patient_embedding,
                graph_query=graph_query,
            )
            for cand in candidates
        ]
