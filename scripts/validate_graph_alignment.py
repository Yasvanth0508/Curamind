"""B33 acceptance: rerun the six Module 13 cases and compare graph retrieval before/after alignment.

For each case: generate the patient-aware query once (Gemini), then run graph retrieval against the
test Neo4j graph with entity alignment OFF and ON. Also measures — for information only — what an
entity-only lookup would return; that mode is NOT enabled in the product (owner approval required).

Usage: python scripts/validate_graph_alignment.py
Writes results/fullstack/b33_graph_alignment.json and .md
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.validate_integration import CASES  # noqa: E402
from src.contracts import MedicalEntityType, StructuredPatientContext  # noqa: E402
from src.retrieval.graph_alignment import align_graph_query  # noqa: E402
from src.retrieval.graph_retriever import GraphRetriever  # noqa: E402
from src.services import stores  # noqa: E402

OUT = ROOT / 'results/fullstack'


def main() -> int:
    from google import genai
    from src.patient_context.context_processor import PatientContextProcessor
    from src.query_processing.patient_aware_query_generator import PatientAwareQueryGenerator
    from src.query_processing.query_processor import QueryProcessor, TemporaryQueryStore

    env = stores.load_environment(ROOT / '.env.test')
    client = genai.Client(api_key=env.get('GEMINI_API_KEY'), http_options={'timeout': 30000, 'retry_options': {'attempts': 2}})
    generator = PatientAwareQueryGenerator(client=client, api_key=env.get('GEMINI_API_KEY'), model_name=env.get('GEMINI_MODEL') or None)
    processor = QueryProcessor(generator=generator, temp_store=TemporaryQueryStore(storage_mode='memory'))
    graph = stores.neo4j(env)
    retriever = GraphRetriever(graph_builder=graph)

    def run(graph_query, align: bool) -> tuple[str, int, list[str]]:
        retriever.align_entities = align
        query = align_graph_query(graph_query)[0] if align else graph_query
        mode, rels = retriever._resolve_relationships(query)
        hits = retriever.retrieve('B33_CHECK', graph_query, top_k=10)
        return mode, len(hits), [h.chunk_id for h in hits]

    def entity_only_count(graph_query) -> int:
        aligned = align_graph_query(graph_query)[0]
        specs = [{'name': e.name.lower(), 'type': MedicalEntityType(e.type).value} for e in aligned.entities]
        rows = graph.execute_read(
            'UNWIND $specs AS spec MATCH (seed) WHERE spec.type IN labels(seed) AND toLower(seed.name) = spec.name '
            'MATCH (seed)-[:SUPPORTED_BY]->(c:EvidenceChunk) RETURN count(DISTINCT c) AS n', parameters={'specs': specs})
        return int(rows[0]['n']) if rows else 0

    cases = []
    for name, question, raw, _pattern in CASES:
        patient = PatientContextProcessor().process(StructuredPatientContext.model_validate(raw)) if raw else None
        query = processor.process_patient_query(question, patient, query_id=f'B33_{name}'.upper(), persist_temp=False)
        aligned, report = align_graph_query(query.graph_query)
        before = run(query.graph_query, align=False)
        after = run(query.graph_query, align=True)
        cases.append(dict(
            case=name, question=question,
            generated_entities=[{'name': e.name, 'type': MedicalEntityType(e.type).value} for e in query.graph_query.entities],
            relationships=[str(getattr(r, 'value', r)) for r in query.graph_query.relationships],
            alignment=report.as_dict(),
            aligned_entities=[{'name': e.name, 'type': MedicalEntityType(e.type).value} for e in aligned.entities],
            before=dict(mode=before[0], hits=before[1]), after=dict(mode=after[0], hits=after[1], chunks=after[2]),
            graph_status_after='matched' if after[1] else 'no_match',
            entity_only_lookup_would_return=entity_only_count(query.graph_query),
        ))
        print(f"{name:13s} remaps={len(report.remapped)} mode={after[0]:12s} hits before={before[1]} after={after[1]} "
              f"entity-only(info)={cases[-1]['entity_only_lookup_would_return']}")

    summary = dict(
        generated_at=datetime.now(timezone.utc).isoformat(),
        graph=dict(entities=82, validated_clinical_relationships=5),
        cases=cases,
        totals=dict(remapped_entities=sum(len(c['alignment']['remapped']) for c in cases),
                    cases_matched_before=sum(c['before']['hits'] > 0 for c in cases),
                    cases_matched_after=sum(c['after']['hits'] > 0 for c in cases)),
        conclusion=('Alignment fixes entity labels and synonyms. Graph status stays honest: relationship-mode queries only '
                    'match the 5 validated clinical edges, so most cases remain "no_match". No edges or entity-only '
                    'fallbacks were added.'),
    )
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / 'b33_graph_alignment.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
    lines = ['# B33 Graph query alignment — six Module 13 cases', '', f"Generated {summary['generated_at']}", '',
             '| Case | Generated → aligned entities (remaps) | Relationships | Mode | Graph hits before → after | Entity-only lookup (not enabled) |',
             '|---|---|---|---|---|---|']
    for c in cases:
        remaps = '; '.join(f"{r['from']['name']} ({r['from']['type']}) → {r['to']['name']} ({r['to']['type']})" for r in c['alignment']['remapped']) or 'none'
        lines.append(f"| {c['case']} | {remaps} | {', '.join(c['relationships']) or '—'} | {c['after']['mode']} | "
                     f"{c['before']['hits']} → {c['after']['hits']} | {c['entity_only_lookup_would_return']} |")
    lines += ['', f"Totals: {summary['totals']}", '', summary['conclusion']]
    (OUT / 'b33_graph_alignment.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
