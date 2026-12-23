"""Offline Batch 3.7 checks. Run as a script; no retrieval, model, DB or export calls."""
import copy
import json
import logging
import math
import platform
import sys
from pathlib import Path

from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if __name__ == '__main__':
    logging.disable(logging.CRITICAL)
    logging.getLogger('curamind').addHandler(logging.NullHandler())

from src.contracts import (ConsolidatedCandidate, EvidenceChunk, EvidenceRanking,
                           GeneratedQueryPayload, GraphQuery, HybridRetrievalOutput,
                           RetrievalResult, StructuredPatientContext)
from src.ranking.ranking_pipeline import RankingPipeline
from src.ranking.relevance_scorer import RelevanceScorer

BASE = ROOT / 'results/test'
REPORTS = BASE / 'reports'
DATA = ROOT / 'data/test'
QID = 'RANK_TEST'
A, B, C = [f'CAD_DOC_{i:03}_CHUNK_001' for i in (951, 952, 953)]
ORIGINAL = dict(query_relevance=.30, patient_relevance=.30, graph_relevance=.15,
                evidence_quality=.15, evidence_recency=.10)


def read(path):
    return path.read_text(encoding='utf-8-sig')


def hit(cid=A, score=.6, method='SEMANTIC', rank=1, qid=QID):
    return RetrievalResult(query_id=qid, chunk_id=cid, document_id=cid.split('_CHUNK')[0],
                           retrieval_method=method, retrieval_score=score, retrieval_rank=rank)


def fixture(cid, content):
    return EvidenceChunk(chunk_id=cid, document_id=cid.split('_CHUNK')[0], content=content,
                         title='Synthetic ranking check', source='Synthetic fixture',
                         document_type='RCT', publication_year=2023,
                         source_url='https://example.invalid/' + cid).model_dump()


def patient(term='angina', **fields):
    return StructuredPatientContext(symptoms={'text': term}, **fields)


def main():
    s = RelevanceScorer()
    pipeline = RankingPipeline(scorer=s)
    cfg = s.config
    weights = cfg.weights.model_dump()
    cases = []
    audit = ['# Batch 3.7 — offline checks and score audit',
             'Synthetic only. Component order: query / patient / graph / quality / recency. Weights follow the same order.',
             'Missing criteria are listed explicitly; numeric placeholders are excluded from the weighted mean. No patient payloads recorded.']
    errors = []
    def check(name, ok, observation):
        cases.append((name, 'PASS' if ok else 'FAIL', str(observation)))

    def reject(name, fn):
        try:
            value = fn()
        except (ValidationError, ValueError, TypeError, OverflowError) as exc:
            check(name, True, 'Rejected: ' + type(exc).__name__)
        except Exception as exc:
            check(name, False, 'Unexpected ' + type(exc).__name__)
        else:
            check(name, False, f'Accepted; returned {value}')

    def run(label, hits, meta, query=None, context=None):
        before = copy.deepcopy((hits, meta, query, context))
        rows = hits.results if isinstance(hits, HybridRetrievalOutput) else hits
        qid = hits.query_id if isinstance(hits, HybridRetrievalOutput) else QID
        out = pipeline.rank(hits, query_id=qid, evidence_metadata=meta,
                            query_context=query, patient_context=context)
        def verify(ok, reason):
            if not ok:
                errors.append(label + ': ' + reason)
        verify(before == (hits, meta, query, context), 'mutated input')
        ids = {h.chunk_id for h in rows}
        verify(len(out.rankings) == len(out.ranked_details) == len(ids), 'count')
        verify({r.chunk_id for r in out.rankings} == ids, 'identity')
        verify(out.exact_duplicates_merged == len(rows)-len(ids), 'fusion')
        verify(out.rankings == sorted(out.rankings, key=lambda r: (-r.final_score, -r.query_relevance,
                                                                  -r.patient_relevance, r.chunk_id)), 'order')
        audit.extend(['', '## ' + label, f'{len(rows)} hits; {len(ids)} distinct IDs; {len(out.rankings)} ranked.',
                      '| Rank | Chunk / document | Methods and scores | Components / missing | Effective weights | Final / checked | Source / indicator source |',
                      '|---|---|---|---|---|---|---|'])
        for pos, d in enumerate(out.ranked_details, 1):
            r = d.ranking
            c = d.candidate
            restored = EvidenceRanking.model_validate(r.model_dump())
            verify(restored.missing_criteria == r.missing_criteria, 'missing flags round trip')
            verify(math.isclose(r.compute_weighted_score(), r.final_score, abs_tol=.00001), 'contract formula')
            ConsolidatedCandidate.model_validate(c.model_dump())
            verify(r == out.rankings[pos-1] and r.final_rank == pos and r.query_id == c.query_id == qid, 'rank/query')
            verify(c.chunk_id == r.chunk_id and c.document_id == r.chunk_id.split('_CHUNK')[0], 'document')
            matching = [h for h in rows if h.chunk_id == r.chunk_id]
            methods = {h.retrieval_method for h in matching}
            expected_scores = {}
            for h in matching:
                if h.retrieval_score is not None:
                    expected_scores[h.retrieval_method] = max(expected_scores.get(h.retrieval_method, 0), h.retrieval_score)
            verify(set(c.retrieval_methods) == methods and c.method_scores == expected_scores, 'methods/scores')
            m = meta.get(c.chunk_id, {})
            for k in ('title','source','source_url','document_type','publication_year','doi','section','content'):
                verify(getattr(d, k) == m.get(k), k)
            values = {k: getattr(r, k) for k in ORIGINAL}
            verify(all(v is None or math.isfinite(v) and 0 <= v <= 1 for v in [*values.values(),r.final_score]), 'range')
            verify(r.evidence_quality_available == d.quality_assessment.available == (r.evidence_quality is not None), 'quality flag')
            available = [k for k in weights if k not in r.missing_criteria]
            denom = sum(weights[k] for k in available)
            target = {k: weights[k]/denom if k in available else 0 for k in weights}
            verify(all(math.isclose(d.effective_weights[k], target[k]) for k in weights), 'weights')
            expected = sum(weights[k]*values[k] for k in available)/denom if denom else 0
            verify(abs(r.final_score-expected) <= .000005001, 'score arithmetic')
            ws = [round(d.effective_weights[k], 6) for k in ORIGINAL]
            sources = [i.source for i in d.quality_assessment.indicators_used]
            audit.append(f'|{pos}|{c.chunk_id} / {c.document_id}|{sorted(methods)} {expected_scores}|{list(values.values())} / {r.missing_criteria}|{ws}|{r.final_score} / {expected:.5f}|{d.source} / {sources}|')
        return out

    prior = [read(REPORTS / f'batch_3_{n}_{suffix}_report.md').splitlines()[2] for n, suffix in
             [(5,'hybrid_retrieval'),(6,'deduplication')]]
    check('Base weight configuration', math.isclose(sum(weights.values()),1), weights)
    meta = {A: fixture(A,'angina chest pain'), B: fixture(B,'chest pressure'), C: fixture(C,'garden bench')}
    meta[A].update(quality_indicator=.8, quality_indicator_source='Synthetic audit')
    meta[B].update(quality_indicator=0, quality_indicator_source='Synthetic audit')
    full = GeneratedQueryPayload(query_id=QID, bm25_query={'keywords':['angina']},
        semantic_query='angina chest pain', graph_query={'entities':[{'name':'angina','type':'Symptom'}],
                                                        'relationships':['HAS_SYMPTOM']})
    mixed = [hit(C),hit(B),hit(),hit(A,.8,'GRAPH'),hit(A,.4,'BM25')]
    result = run('Complete, zero-quality and missing-quality cases', mixed, meta, full, patient())
    by_id = {d.candidate.chunk_id:d for d in result.ranked_details}
    a,b,c = [by_id[i].ranking for i in (A,B,C)]
    check('Query: full, partial, unrelated', a.query_relevance>b.query_relevance>c.query_relevance,
          [a.query_relevance,b.query_relevance,c.query_relevance])
    check('Full criteria and explicit quality source', all(getattr(a,k)>0 for k in weights) and a.evidence_quality == .8
          and by_id[A].quality_assessment.indicators_used[0].source=='Synthetic audit', a.final_score)
    check('Quality: absent versus measured zero', b.evidence_quality == 0 and c.evidence_quality is None
          and by_id[B].effective_weights['evidence_quality']>0 and by_id[C].effective_weights['evidence_quality']==0,
          f'Zero: {b.final_score}; missing: {c.final_score} (different passages)')
    check('Graph score plus matched entity', a.graph_relevance == .86, a.graph_relevance)
    check('Duplicate methods retained', result.exact_duplicates_merged==2 and len(by_id[A].candidate.retrieval_methods)==3,
          'Five hits; ' + str(len(result.rankings)) + ' ranked')
    cand = by_id[A].candidate
    for text in ('','   '):
        value = s.score_query_relevance(cand, meta[A]['content'],text)
        check('Query: empty' if not text else 'Query: whitespace', value==.5, f'Retrieval fallback {value}')
    reject('Invalid structured query', lambda: GeneratedQueryPayload.model_validate({**full.model_dump(),'semantic_query':' '}))
    reject('Invalid query object at scorer boundary', lambda: s.score_candidates([cand],meta,query_context=42)[0].query_relevance)
    reject('Unsupported relationship', lambda: GraphQuery(relationships=['UNSUPPORTED']))
    no_graph = run('Entity mention without graph hit', [hit()], meta, full, patient()).rankings[0]
    check('Mention alone is not a verified link', no_graph.graph_relevance==0,
          f'No graph hit; entity text overlap yielded {no_graph.graph_relevance}')
    bad_pair = GraphQuery(entities=[{'name':'angina','type':'Symptom'}], relationships=['INTERACTS_WITH'])
    g = s.score_graph_relevance(by_id[B].candidate,'angina',bad_pair)
    check('Inapplicable interaction without graph hit', g==0, f'Symptom with medication interaction: {g}')
    qa = s.assess_evidence_quality({'document_type':'RCT','quality_indicators':{'randomization':'adequate','risk_of_bias':'some concerns'},'source':'Synthetic rubric'})
    check('Explicit RCT rubric', qa.score==.825 and all(i.source=='Synthetic rubric' for i in qa.indicators_used), qa.score)
    categories = [s.score_evidence_quality(document_type=t) for t in cfg.evidence_quality_rubric]
    check('Category alone supplies no quality', all(v is None for v in categories),categories)
    years = [s.score_evidence_recency(y) for y in [2026,2023,2000,None]]
    check('Publication year and missing date fallback', years==[1,.8,.1,0], years)
    updated = s.score_evidence_recency(2000,2023)
    check('Update year takes priority',updated==.8,updated)
    reject('Invalid date text',lambda:s.score_evidence_recency('not-a-year'))
    reject('Invalid year outside evidence contract',lambda:s.score_evidence_recency(9999))
    reject('Evidence contract: invalid year',lambda:EvidenceChunk.model_validate({**meta[A],'publication_year':9999}))

    def patient_score(ctx, text='angina'):
        return s.score_candidates([cand], {A:{'content':text}}, patient_context=ctx)[0].patient_relevance
    p = patient_score(patient())
    changed = patient_score(patient('fatigue'))
    check('Partial context: relevant symptom changes score',p>changed, f'Match {p}; other symptom {changed}')
    matched = {A:fixture(A,'angina'), B:fixture(B,'fatigue')}
    leaders = []
    for symptom in ('angina','fatigue'):
        comparison = run('Controlled patient switch: '+symptom, [hit(),hit(B)], matched,
                         'coronary disease', patient(symptom))
        leaders.append(comparison.rankings[0].chunk_id)
    check('Only the symptom changes: rank reverses',leaders==[A,B],leaders)
    identifier = patient_score(patient(patient_id='artificial-token'))
    check('Patient ID excluded',identifier==p, [p,identifier])
    named = patient_score(patient(demographics={'name':'FictionalToken'}))
    check('Name excluded',named==p, f'Before {p}; after adding synthetic name {named}')
    hobby = patient_score(patient('fatigue',demographics={'additional_attributes':{'hobby':'gardening'}}),'gardening')
    neutral = patient_score(patient('fatigue'),'gardening')
    check('Unrelated field cannot boost overlap',hobby<=neutral,[neutral,hobby])
    partial = [patient_score(StructuredPatientContext(medical_history={'attributes':fields}),'diabetes')
               for fields in ({},{'diabetes':False},{'diabetes':True})]
    check('Unreported condition does not create a positive match',partial[0]==partial[1]==0<partial[2],
          f'Unknown / false / true {partial}; zero does not establish absence')
    blank = patient_score(StructuredPatientContext(),'medical history')
    check('Empty categories do not supply clinical terms',blank==0, f'Empty profile vs category heading: {blank}')
    term = s.score_patient_relevance('angina', {'angina'}, [1,0], [0,1])
    check('Patient term and vector blend',term==.7, f'Full overlap with orthogonal test vectors: {term}')

    single = run('One item, quality alone missing',[hit(), hit(A,.8,'GRAPH')],
                 {A:fixture(A,'angina chest pain')},full,patient()).ranked_details[0]
    check('One candidate: proportional redistribution',single.ranking.evidence_quality is None and
          math.isclose(single.effective_weights['query_relevance'],weights['query_relevance']/(1-weights['evidence_quality'])),
          single.effective_weights)
    missing = run('Multiple missing: only retrieval signal',[hit()],{},None,None).rankings[0]
    check('Missing patient, graph and date distinguishable from zero',
          set(missing.missing_criteria)==set(weights)-{'query_relevance'} and missing.final_score==.6,
          f'Patient {missing.patient_relevance}, graph {missing.graph_relevance}, date {missing.evidence_recency}, final {missing.final_score}')
    zero = run('Explicit zero signal',[hit(score=0)],{}).rankings[0]
    absent = run('No signal',[hit(score=None)],{}).rankings[0]
    check('Missing query versus measured zero',set(absent.missing_criteria)==set(weights) and set(zero.missing_criteria)==set(weights)-{'query_relevance'},
          f'Absent: {absent.missing_criteria}; true zero: {zero.missing_criteria}')
    empty = run('Empty input',[],{})
    check('Empty list with query ID',not empty.rankings,len(empty.rankings))
    order = []
    for label, seq in [('Ties',[B,A,C]),('Permuted ties',[C,A,B]),('Repeated ties',[B,A,C])]:
        ranked = run(label,[hit(i,.6001 if i==C else .6) for i in seq],{})
        order.append([r.chunk_id for r in ranked.rankings])
    check('Near ties and deterministic ID tie break',order==[[C,A,B]]*3,order[0])
    for val in (-.2,1.2,float('nan'),float('inf')):
        reject('Retrieval contract '+str(val),lambda:hit(score=val))
        reject('Direct component '+str(val),lambda:s.compute_final_score(val,.5,.5,.5,.5))
    for val in (float('nan'),float('inf'),'invalid'):
        reject('Pipeline quality '+str(val),lambda:pipeline.rank([hit()],evidence_metadata={A:{'quality_indicator':val}}).rankings[0].evidence_quality)
    reject('Malformed evidence metadata',lambda:pipeline.rank([hit()],evidence_metadata={A:'malformed'}).rankings[0].final_score)
    reject('Non-finite patient vector',lambda:s.score_patient_relevance(chunk_embedding=[1,0], patient_embedding=[float('nan'),1]))

    chunks = [EvidenceChunk.model_validate_json(line) for line in read(DATA/'synthetic_chunks.jsonl').splitlines()]
    library = {x.chunk_id:x.model_dump() for x in chunks}
    if not all('[SYNTHETIC TEST DATA' in x.content for x in chunks):
        raise ValueError('Non-synthetic fixture')
    query = json.loads(read(DATA/'synthetic_queries.json'))[0]['original_query']
    sample = run('Synthetic corpus, uniform retrieval signal',[hit(i) for i in library],library,query,patient('chest pain'))
    check('Full corpus conservation',len(sample.rankings)==len(chunks),len(sample.rankings))
    hybrid = BASE/'hybrid_retrieval/scenarios.json'
    saved = [r for r in json.loads(read(hybrid)) if r['scenario'].startswith('S1 ')] if hybrid.exists() else []
    if not saved:
        cases.append(('Saved hybrid integration','SKIP','No S1 cases available'))
    for scenario in saved:
        qid = scenario['query_id']
        hits = [hit(x['chunk_id'],x['score'],x['method'],x['rank'],qid) for x in scenario['results']]
        packet = HybridRetrievalOutput(query_id=qid,results=hits,succeeded_methods=['BM25','SEMANTIC','GRAPH'])
        replay = run('Hybrid replay '+qid,packet,library)
        ids = {h.chunk_id for h in hits}
        check('Saved hybrid integration '+qid,ids<=library.keys() and len(replay.rankings)==len(ids),
              f'{len(hits)} hits; {len(ids)} unique; {len(replay.rankings)} ranked')
    check('All normal pipeline runs: arithmetic, contracts, provenance, order and input integrity',not errors,
          errors or 'Every retained row checked; independent weighted sum within five-place rounding tolerance')
    passed, failed, skipped = [sum(status==state for _,status,_ in cases) for state in ('PASS','FAIL','SKIP')]
    verdict = 'FAIL' if failed else ('PASS WITH MINOR ISSUES' if skipped else 'PASS')
    summary = f'{verdict}: {passed} passed, {failed} failed, {skipped} skipped.'
    table = ['| Check | Status | Actual observation |','|---|---|---|']
    table.extend(f'|{name}|{status}|{obs}|' for name,status,obs in cases)
    output = BASE/'ranking'
    output.mkdir(exist_ok=True,parents=True)
    (output/'checks.md').write_text('\n'.join(audit+['','## Scenarios',*table])+'\n',encoding='utf-8')
    report = ['# Batch 3.7 — Patient-aware relevance scoring and ranking',summary,
              '## Scope and prerequisites',f'Python {platform.python_version()}. Existing RelevanceScorer and RankingPipeline, offline synthetic fixtures only. No retrieval, writes to stores, model calls, exports, or scoring changes.',
              'Batch 3.5: '+prior[0], 'Batch 3.6: '+prior[1],
              'The prior malformed-object failure does not block typed inputs. Pipeline runs include the actual deduplicator. Saved hybrid replay uses retrieval signals and metadata only, without patient/query replay or stored vectors. Near-copy detection is not retested. Controlled patient contexts and test vectors are in memory only.',
              '## Weights','| Criterion | Original | Active |','|---|---:|---:|']
    report.extend(f'|{key}|{value}|{weights[key]}|' for key,value in ORIGINAL.items())
    report.extend(['## Rules and interpretation',f'Quality policy: {cfg.missing_quality_policy}. Defaults: {cfg.missing_values.model_dump()}. Recency: {cfg.recency}. Subweights: {cfg.scoring}.',
                   'Normal rows checked independently against the active weighted mean, excluding unavailable criteria. A measured zero retains weight. With no signal, all five flags are set and all effective weights and final score are zero. Query uses primary retrieval scores and token overlap; patient uses terms and optional cosine. Graph requires a graph hit; entity overlap alone cannot earn a score. Edge validation remains upstream. Quality uses explicit indicators. Update year overrides publication year. Sort: final, query and patient descending, then chunk ID ascending.',
                   'See [per-row score audit](../ranking/checks.md) for components, weights, ranks and source attribution. Synthetic tests do not establish clinical accuracy.',
                   '## Scenario results',*table,'## Recommendations before Batch 3.8',
                   'Preserve missing_criteria in downstream consumers. Numeric SQL columns alone cannot distinguish placeholders from genuine zero. No database persistence tested. Direct identifiers in structured fields were tested, not redaction of arbitrary free text.'])
    (REPORTS/'batch_3_7_ranking_report.md').write_text('\n'.join(report)+'\n',encoding='utf-8')
    print(summary)
    for name,status,obs in cases:
        if status!='PASS':
            print(name,status,obs)
    return int(bool(failed))


if __name__ == '__main__':
    raise SystemExit(main())
