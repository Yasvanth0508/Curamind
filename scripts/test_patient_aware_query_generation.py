"""Batch 3.4: functional test of Gemini patient-aware query generation (synthetic data only).

Makes at most one Gemini request per selected query (5 total, no retries). Does not execute
BM25, semantic, graph or hybrid retrieval, and writes no database records. Saved outputs exclude
patient names, patient IDs, API keys, prompts and raw patient payloads.
Exit 0 = all checks passed, 1 = a check failed or Gemini was unavailable.
"""
import json
import logging
import os
import re
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if not logging.getLogger('curamind').handlers:
    logging.getLogger('curamind').addHandler(logging.NullHandler())
if __name__ == '__main__':
    logging.disable(logging.CRITICAL)

from dotenv import dotenv_values
from scripts.verify_test_infrastructure import test_environment
from src.contracts import (BM25Query, ContractValidationError, GeneratedQueryPayload, GraphQuery, LLMServiceError,
                           MedicalEntityType, Neo4jRelationshipType, QueryProcessingResult, load_yaml_config)
from src.knowledge_base.entity_extractor import RuleBasedEntityExtractor
from src.patient_context import PatientInputLoader
from src.query_processing.patient_aware_query_generator import (PatientAwareQueryGenerator,
                                                                 _verify_selected_attributes_grounded,
                                                                 sanitize_patient_context_for_llm)
from src.query_processing.query_processor import QueryProcessor, TemporaryQueryStore
from src.retrieval.bm25_retriever import BM25Retriever
from src.retrieval.graph_retriever import GraphRetriever

DATA = ROOT / 'data/test'
OUTPUT_DIR = ROOT / 'results/test/query_generation'
# (test id, synthetic query id, patient index, scenario). Five Gemini calls in total.
SELECTED = [
    ('QG_T1', 1, 0, 'Keyword CAD/symptom query, fully populated profile'),
    ('QG_T2', 4, 2, 'Medication/treatment query, profile with missing demographics'),
    ('QG_T3', 5, 1, 'Risk-factor query, family history explicitly not recorded'),
    ('QG_T4', 7, 1, 'Patient-context-sensitive risk-history query'),
    ('QG_T5', 8, 3, 'Sparse profile: one symptom narrative, five empty categories'),
]
PROFILE_LABELS = ['P1 (fully populated)', 'P2 (partial, no medication/diagnostics)',
                  'P3 (missing age, gender and weight)', 'P4 (minimal)']
CLINICAL_TERMS = sorted({t for terms in RuleBasedEntityExtractor.DEFAULT_PATTERNS.values() for t in terms} | {
    'diabetes', 'blood pressure', 'bmi', 'obesity', 'overweight', 'smoker', 'smokes', 'tobacco', 'statin',
    'nitroglycerin', 'heart attack', 'stent', 'troponin', 'cholesterol', 'stress test', 'exercise test'})
NEGATION_PATTERN = re.compile(r'\b(non-smoker|nonsmoker|no history of|without (?:a )?history|denies|absence of|'
                              r'never smoked|no (?:diabetes|hypertension|family history))\b', re.I)
ADVICE_PATTERN = re.compile(r'\b(should (?:take|start|receive|be treated)|recommend(?:ed|ation)? (?:to|that)|'
                            r'prescribe|we suggest|start (?:taking|on)|diagnosis is)\b', re.I)
NON_CLINICAL_KEYS = {'preferred_language', 'work_schedule', 'synthetic'}


class Failure(Exception):
    pass


def check(condition, message):
    if not condition:
        raise Failure(message)


def write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix='.tmp')
    with os.fdopen(handle, 'w', encoding='utf-8', newline='\n') as stream:
        json.dump(payload, stream, indent=2, ensure_ascii=False)
        stream.write('\n')
    os.replace(temp, path)


def grounding_review(result, original_query, context_text):
    """Heuristic grounding review of generated text (flags are reviewed manually in the report)."""
    allowed = (original_query + ' ' + context_text).lower()
    texts = {'semantic': result.semantic_query, 'bm25': ' | '.join(result.bm25_query.keywords),
             'graph': ' | '.join(e.name for e in result.graph_query.entities)}
    flags = []
    for field, text in texts.items():
        lowered = text.lower()
        for term in CLINICAL_TERMS:
            if re.search(rf'\b{re.escape(term)}\b', lowered) and term not in allowed:
                flags.append({'field': field, 'type': 'clinical term not in query or patient context', 'term': term})
        for number in re.findall(r'\b\d+(?:\.\d+)?\b', text):
            if number not in allowed:
                flags.append({'field': field, 'type': 'number not in query or patient context', 'term': number})
        for match in NEGATION_PATTERN.finditer(text):
            if match.group(0).lower() not in allowed:
                flags.append({'field': field, 'type': 'possible assumed negative finding', 'term': match.group(0)})
        for match in ADVICE_PATTERN.finditer(text):
            flags.append({'field': field, 'type': 'possible clinical advice', 'term': match.group(0)})
    return flags


def compatibility(payload):
    """Interface checks only: no retriever execution, no database or network access."""
    bm25 = BM25Retriever(retrieval_config_path=ROOT / 'config/retrieval.test.yaml')
    tokens = bm25._prepare_tokens(payload.bm25_query)
    graph = GraphRetriever(graph_builder=object())
    validated = graph._validate_graph_query(payload.graph_query)
    mode, rels = graph._resolve_relationships(validated)
    cypher, params = graph.build_parameterized_cypher(validated, top_k=graph.top_k)
    names = [e.name for e in validated.entities]
    check(not any(n.lower() in cypher.lower() for n in names), 'Entity value inserted into Cypher')
    vocabulary = {t.lower() for terms in RuleBasedEntityExtractor.DEFAULT_PATTERNS.values() for t in terms}
    return {
        'bm25_retriever_tokens': tokens,
        'semantic_input_is_nonempty_str': isinstance(payload.semantic_query, str) and bool(payload.semantic_query.strip()),
        'graph_mode': mode, 'graph_relationships_used': rels,
        'graph_entities_in_graph_vocabulary': {n: n.lower() in vocabulary for n in names},
        'graph_parameters_not_applied': sorted(validated.parameters),
        'manual_conversion_needed': False,
    }


def cleanup_checks(processor, sample_payload):
    store = processor.temp_store
    other = sample_payload.model_copy(update={'query_id': 'QG_OTHER'})
    store.save(sample_payload)
    store.save(other)
    path = store._get_file_path(sample_payload.query_id)
    reloaded = store.get(sample_payload.query_id)
    results = [{'check': 'Stored under query ID and reloaded unchanged', 'passed':
                path.name == f'{sample_payload.query_id}.json' and reloaded == sample_payload}]
    results.append({'check': 'Deleting one query keeps the other', 'passed':
                    store.delete(sample_payload.query_id) and not store.exists(sample_payload.query_id)
                    and store.exists('QG_OTHER')})
    store.delete('QG_OTHER')
    # Cleanup on exception: replay a real Gemini response through an offline caller (no API call).
    raw = json.dumps({'clinical_intent': 'risk_assessment', 'selected_patient_attributes': [],
                      'bm25_keywords': sample_payload.bm25_query.keywords,
                      'semantic_query': sample_payload.semantic_query,
                      'graph_query': {'entities': [e.model_dump(mode='json') for e in sample_payload.graph_query.entities],
                                      'relationships': [str(r) for r in sample_payload.graph_query.relationships],
                                      'parameters': []}})
    replay = QueryProcessor(generator=PatientAwareQueryGenerator(llm_caller=lambda system, prompt: raw), temp_store=store)
    try:
        with replay.retrieval_session('Replayed synthetic query', None, query_id='QG_EXCEPTION') as (_, payload):
            stored = store.exists('QG_EXCEPTION') and payload.query_id == 'QG_EXCEPTION'
            raise RuntimeError('simulated retrieval failure')
    except RuntimeError:
        pass
    results.append({'check': 'Session stores the payload and cleans up after an exception', 'passed':
                    stored and not store.exists('QG_EXCEPTION')})
    return results


def grounding_validator_probe(patient):
    """Offline probe of the existing grounding validator with crafted selections (not Gemini output)."""
    ctx = PatientInputLoader().load_from_dict(patient)
    cases = []
    for label, selected, should_pass in [
        ('Grounded value', {'symptoms': {'trigger': 'climbing stairs'}}, True),
        ('Invented condition', {'medical_history': {'condition': 'atrial fibrillation'}}, False),
        ('Invented medication', {'medication_history': {'medication': 'warfarin'}}, False),
        ('Flipped boolean (diabetes recorded false, selected true)', {'medical_history': {'diabetes_mellitus': 'true'}}, False),
        ('Invented measurement', {'clinical_measurements': {'systolic_bp_mmHg': '182'}}, False),
        ('Descriptive label on text-only category', {'diagnostic_findings': {'finding': 'resting ECG recorded after the walk'}}, True),
        ('Invented flag-style condition', {'medical_history': {'atrial_fibrillation': 'true'}}, False),
        ('Recorded false kept false', {'lifestyle_and_risk_factors': {'current_smoking': 'false'}}, True),
    ]:
        try:
            _verify_selected_attributes_grounded(selected, ctx)
            accepted = True
        except ContractValidationError:
            accepted = False
        cases.append({'case': label, 'expected_accept': should_pass, 'accepted': accepted, 'correct': accepted == should_pass})
    return cases


def main():
    summary = {'stage': 'preflight', 'gemini_requests': 0}
    try:
        env = test_environment()
        key = dotenv_values(ROOT / '.env.test', interpolate=False).get('GEMINI_API_KEY') or ''
        check(key and key != 'your_test_gemini_api_key', 'GEMINI_API_KEY is not configured in .env.test')
        llm = load_yaml_config(ROOT / 'config/settings.yaml')['llm']
        model = env.get('GEMINI_MODEL') or llm['model']
        check(model == llm['model'], 'Model differs from config/settings.yaml')
        patients = json.loads((DATA / 'synthetic_patients.json').read_text(encoding='utf-8'))
        queries = {q['query_id']: q for q in json.loads((DATA / 'synthetic_queries.json').read_text(encoding='utf-8'))}
        generator = PatientAwareQueryGenerator(api_key=key, model_name=model)
        captured = []
        original_call = generator._call_gemini

        raw_selections = []

        def counted_call(prompt):
            captured.append(prompt)
            summary['gemini_requests'] += 1
            raw = original_call(prompt)
            try:
                raw_selections.append(json.loads(raw).get('selected_patient_attributes'))
            except (ValueError, AttributeError):
                raw_selections.append('unparseable')
            return raw
        generator._call_gemini = counted_call
        work = tempfile.TemporaryDirectory(prefix='curamind_qg_')
        processor = QueryProcessor(generator=generator, temp_store=TemporaryQueryStore('file', Path(work.name)))
        summary.update(model=model, sdk_response_schema='GeminiQuerySchema (response_mime_type application/json)',
                       context_processor_available=processor.context_processor is not None)
        summary['stage'] = 'generation'
        records, errors, latencies = [], [], []
        for test_id, source_id, patient_index, scenario in SELECTED:
            query, patient = queries[source_id], patients[patient_index]
            check(query['patient_id'] == patient['patient_id'], f'{test_id}: query/patient mismatch')
            context = processor.prepare_patient_context(patient)
            sanitized = sanitize_patient_context_for_llm(context)
            context_text = json.dumps(sanitized).lower().replace('_', ' ')
            record = {'test_id': test_id, 'source_query_id': source_id, 'patient_profile': PROFILE_LABELS[patient_index],
                      'scenario': scenario, 'original_query': query['original_query']}
            prompts_before = len(captured)
            started = time.perf_counter()
            try:
                with processor.retrieval_session(query['original_query'], patient, query_id=test_id) as (result, payload):
                    latencies.append((time.perf_counter() - started) * 1000)
                    check(processor.temp_store.exists(test_id), f'{test_id}: not stored temporarily')
                    check(GeneratedQueryPayload.model_validate(json.loads(payload.model_dump_json())) == payload,
                          f'{test_id}: payload not serializable')
                    QueryProcessingResult.model_validate(result.model_dump())
                    BM25Query.model_validate(payload.bm25_query.model_dump())
                    GraphQuery.model_validate(payload.graph_query.model_dump())
                    record.update(
                        clinical_intent=result.clinical_intent,
                        selected_patient_attributes=result.selected_patient_attributes,
                        bm25_keywords=payload.bm25_query.keywords, semantic_query=payload.semantic_query,
                        graph_query=payload.graph_query.model_dump(mode='json'),
                        compatibility=compatibility(payload),
                        grounding_flags=grounding_review(result, query['original_query'], context_text),
                        latency_ms=round(latencies[-1], 1), status='valid')
                    if test_id == 'QG_T4':
                        sample = payload
                record['temporary_file_removed'] = not processor.temp_store.exists(test_id)
            except (ContractValidationError, LLMServiceError) as exc:
                text = str(exc).replace(key, '[redacted]')
                record.update(status='invalid' if isinstance(exc, ContractValidationError) else 'api_error',
                              error=f'{type(exc).__name__}: {text[:300]}',
                              rejected_selection=raw_selections[-1] if len(raw_selections) > prompts_before else None,
                              temporary_file_removed=not processor.temp_store.exists(test_id))
                errors.append(test_id)
                if isinstance(exc, LLMServiceError):
                    # Do not spend further requests on a model, quota or authentication failure.
                    summary['stopped_early'] = f'{test_id}: Gemini API error; remaining queries skipped'
            prompt = captured[prompts_before] if len(captured) > prompts_before else ''
            demo = context.demographics
            record['privacy'] = {
                'name_absent': bool(prompt) and (demo.name or '') not in prompt,
                'patient_id_absent': bool(prompt) and str(patient['patient_id']) not in prompt and 'patient_id' not in prompt,
                'raw_json_absent': bool(prompt) and json.dumps(patient) not in prompt,
                'non_clinical_keys_sent': sorted(k for k in NON_CLINICAL_KEYS if f'"{k}"' in prompt),
                'missing_values_sent_as_null_or_false': bool(re.search(r'"(?:age|gender|height_cm|weight_kg)": null', prompt)),
                'prompt_characters': len(prompt),
            }
            records.append(record)
            if 'stopped_early' in summary:
                break
        summary['stage'] = 'cleanup and validator checks'
        cleanup = cleanup_checks(processor, sample) if 'sample' in locals() else [{'check': 'No valid sample', 'passed': False}]
        remaining = sorted(p.name for p in Path(work.name).glob('*.json'))
        work.cleanup()
        validator = grounding_validator_probe(patients[0])
        valid = [r for r in records if r['status'] == 'valid']
        summary.update(
            stage='complete', queries_selected=len(SELECTED), successful_responses=len(valid),
            invalid_responses=sum(r['status'] == 'invalid' for r in records),
            api_errors=sum(r['status'] == 'api_error' for r in records),
            bm25_validated=len(valid), semantic_validated=len(valid), graph_validated=len(valid),
            average_latency_ms=round(statistics.fmean(latencies), 1) if latencies else None,
            grounding_flags=sum(len(r.get('grounding_flags', [])) for r in valid),
            privacy_identifiers_excluded=all(r['privacy']['name_absent'] and r['privacy']['patient_id_absent']
                                             and r['privacy']['raw_json_absent'] for r in records),
            non_clinical_fields_sent=sorted({k for r in records for k in r['privacy']['non_clinical_keys_sent']}),
            temporary_files_removed=all(r['temporary_file_removed'] for r in records) and not remaining,
            cleanup_checks_passed=sum(c['passed'] for c in cleanup), cleanup_checks_total=len(cleanup),
            grounding_validator_correct=sum(c['correct'] for c in validator), grounding_validator_total=len(validator),
            manual_conversion_needed=any(r.get('compatibility', {}).get('manual_conversion_needed') for r in valid),
            errors=errors,
        )
        summary['passed'] = (not errors and summary['privacy_identifiers_excluded'] and summary['temporary_files_removed']
                             and summary['cleanup_checks_passed'] == summary['cleanup_checks_total'])
        write_json(OUTPUT_DIR / 'generated_queries.json', records)
        write_json(OUTPUT_DIR / 'checks.json', {'cleanup': cleanup, 'grounding_validator_probe': validator})
        write_json(OUTPUT_DIR / 'summary.json', summary)
        print(json.dumps(summary, indent=2))
        return 0 if summary['passed'] else 1
    except Exception as exc:
        summary['error'] = str(exc) if isinstance(exc, Failure) else type(exc).__name__
        print(json.dumps(summary, indent=2))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
