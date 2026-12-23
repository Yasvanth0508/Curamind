"""Align generated graph-query entities with the knowledge-graph taxonomy (Full-stack B33).

The query generator (Gemini) may label an entity differently from the graph — e.g. it calls
"hypertension" a Disease, while the graph stores Hypertension as a RiskFactor — or use a synonym
("PCI", "high blood pressure"). Graph seeds match only on exact label + canonical name, so those
entities silently found nothing.

This module maps each generated entity onto the same reviewed terminology that built the graph
(`entity_extractor.TERMS` / `ALIASES`, 131 terms → 82 canonical entities). Rules:

* Only exact (normalized) alias matches are remapped; nothing is fuzzy-matched or invented.
* Unknown entities are kept unchanged (they just will not match the graph).
* Requested relationship types are never changed, added or dropped, so relationship-mode queries
  are never silently widened into entity lookups.
* Every remap is returned so callers can log and display it; the original query is preserved.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from src.contracts import GraphQuery, GraphQueryEntity, MedicalEntityType
from src.knowledge_base.entity_extractor import ALIASES, normalized

# Plural/hyphen variants of registry terms (e.g. "statins", "beta blockers") resolve to the singular.
_PLURAL = re.compile(r'(?<=[a-z])s$')


@dataclass
class AlignmentReport:
    remapped: list[dict] = field(default_factory=list)   # {from: {name,type}, to: {name,type}}
    unmatched: list[dict] = field(default_factory=list)  # entities with no registry term
    merged: int = 0                                      # duplicates collapsed after remapping

    @property
    def changed(self) -> bool:
        return bool(self.remapped or self.merged)

    def as_dict(self) -> dict:
        return {'remapped': self.remapped, 'unmatched': self.unmatched, 'merged_duplicates': self.merged}


def canonical(name: str) -> tuple[MedicalEntityType, str] | None:
    """Registry label and canonical name for a term, or None if the graph does not know it."""
    key = normalized(name)
    for candidate in (key, key.replace('-', ' '), _PLURAL.sub('', key), _PLURAL.sub('', key.replace('-', ' '))):
        if candidate in ALIASES:
            return ALIASES[candidate]
    return None


def align_graph_query(graph_query: GraphQuery) -> tuple[GraphQuery, AlignmentReport]:
    report = AlignmentReport()
    entities: list[GraphQueryEntity] = []
    seen: set[tuple[str, str]] = set()
    for entity in graph_query.entities:
        original_type = MedicalEntityType(entity.type).value
        match = canonical(entity.name)
        if match is None:
            report.unmatched.append({'name': entity.name, 'type': original_type})
            target = (entity.name, original_type)
        else:
            label, name = match
            target = (name, label.value)
            # Case-only differences are normalisation, not remaps (seed matching ignores case).
            if (normalized(name), label.value) != (normalized(entity.name), original_type):
                report.remapped.append({'from': {'name': entity.name, 'type': original_type},
                                        'to': {'name': name, 'type': label.value}})
        key = (target[0].lower(), target[1])
        if key in seen:
            report.merged += 1
            continue
        seen.add(key)
        entities.append(entity.model_copy(update={'name': target[0], 'type': MedicalEntityType(target[1])}))
    if not report.changed and all(
            (e.name, MedicalEntityType(e.type).value) == (a.name, MedicalEntityType(a.type).value)
            for e, a in zip(graph_query.entities, entities)
    ):
        return graph_query, report
    return graph_query.model_copy(update={'entities': entities}), report
