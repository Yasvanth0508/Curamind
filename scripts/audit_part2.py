"""Read-only Part 2 validation. No population, database writes or model downloads."""
import csv
import io
import json
import logging
import math
import os
import platform
import re
import sys
import tempfile
import time
import unittest
from collections import Counter
from contextlib import redirect_stdout
from dataclasses import asdict
from pathlib import Path
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def setup():
    os.chdir(ROOT)
    os.environ.update(PYTHON_DOTENV_DISABLED='1', HF_HOME=str(ROOT/'models/huggingface'),
                      HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', HF_HUB_DISABLE_IMPLICIT_TOKEN='1',
                      HF_HUB_DISABLE_TELEMETRY='1', OMP_NUM_THREADS='2', MKL_NUM_THREADS='2')
    logging.getLogger('curamind').addHandler(logging.NullHandler())
    logging.disable(logging.NOTSET)
    from scripts import manual_functional_test as manual
    base = ROOT/'results/test/end_to_end'
    if base.resolve()!=base:
        raise ValueError('Unexpected test path')
    base.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(dir=base, prefix=manual.now()+'_'))
    tempfile.tempdir = str(run)
    return manual.Session(run)


def save(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False, default=str),encoding='utf8')


def check(condition, why):
    if not condition:
        raise AssertionError(why)


def units():
    # Skip tests which construct even disposable indexes or corpus vectors.
    omit = ('test_bm25_builder_serialize_load_and_update_in_temp_dir','test_bm25_retrieval_from_temp_index_and_empty_match',
            'test_hybrid_preserves_duplicate_chunks_across_methods_and_cleans_step3_temp','test_embedding_generator_interface_and_dimension_check')
    cases = {}
    def walk(suite):
        for test in suite:
            if isinstance(test,unittest.TestSuite):
                walk(test)
            elif test.id().endswith(omit):
                cases[test.id()] = 'skipped'
            else:
                result = unittest.TestResult()
                test.run(result)
                cases[test.id()] = 'skipped' if result.skipped else ('passed' if result.wasSuccessful() else 'failed')
    walk(unittest.defaultTestLoader.discover(str(ROOT/'tests')))
    return cases


def foundation(session, audit):
    from scripts import verify_test_infrastructure as infra, verify_knowledge_base_consistency as consistency
    from scripts.populate_neo4j_test_graph import confirmed_target
    from src.contracts import load_yaml_config
    env = infra.test_environment()
    cfg = load_yaml_config(ROOT/'config/settings.yaml')
    confirmed_target(env,cfg)
    for label, fn, stop in [('postgres',infra.postgres,'Existing table data: inspect counts before population'),
                            ('graph',infra.graph,'Existing graph data: review counts')]:
        result = audit[label] = {}
        try:
            fn(env,cfg,result)
        except infra.CheckFailure as exc:
            if str(exc)!=stop:
                raise
        print(label,'schema checked',flush=True)
    with redirect_stdout(io.StringIO()) as buf:
        code = consistency.main()
    audit['consistency'] = json.loads(buf.getvalue())
    check(code==0,'Store consistency')
    session.environment()
    audit['services'] = list(session.services)
    check(set(session.services)>={'BM25','SEMANTIC','GRAPH','Supabase'},'Services')
    loader = session.services['Supabase']
    sql = (ROOT/'storage/postgres/schema.sql').read_text(encoding='utf8')
    with loader.conn_manager.get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT table_name,column_name FROM information_schema.columns WHERE table_schema='public'")
        actual = set(cur.fetchall())
        expected = set()
        for table,body in re.findall(r'CREATE TABLE IF NOT EXISTS (\w+)\s*\((.*?)\n\);',sql,re.S):
            for name in re.findall(r'^\s+([a-z][a-z_0-9]+)\s+[A-Z]',body,re.M):
                expected.add((table,name))
        audit['columns'] = {'expected':len(expected),'actual':len(actual),'missing':sorted(expected-actual)}
        check(len({t for t,c in expected})==8 and expected<=actual,'Required columns')
    docs = loader.get_chunks_by_ids(list(session.meta))
    check(len(docs)==len(session.meta),'Evidence count')
    for doc in docs:
        cid = doc['chunk_id']
        check(doc['content']==session.meta[cid]['content'],'Evidence alignment')
        session.meta[cid].update(doc)
    audit['settings'] = {'weights':session.pipeline.scorer.config.weights.model_dump(),
                         'model':cfg['llm']['model'],'encoder':cfg['embedding']['model_name'],
                         'threshold':session.pipeline.deduplicator.config.near_duplicate.similarity_threshold}


def error(exc):
    while exc.__cause__:
        exc = exc.__cause__
    code = getattr(exc,'code',None)
    return type(exc).__name__ + (f' {code}' if type(code)==int else '')


def main():
    session = setup()
    print(session.folder,flush=True)
    audit = {'python':platform.python_version(),'tests':units(),'scenarios':[]}
    logging.disable(logging.CRITICAL)
    print(Counter(audit['tests'].values()),flush=True)
    try:
        audit['phase'] = 'read-only store checks'
        foundation(session,audit)
        audit['phase'] = 'preflight passed'
        if '--preflight' not in sys.argv:
            execute(session,audit)
    except Exception as exc:
        audit['error'] = error(exc)
        audit['line'] = __import__('traceback').extract_tb(exc.__traceback__)[-1].lineno
        print(audit['phase'],audit['error'],audit['line'],flush=True)
    finally:
        session.close()
        save(session.folder/'audit.json',audit)
    return int('error' in audit or 'failed' in audit['tests'].values() or any(c['status']!='passed' for c in audit.get('controls',{}).values()) or any(x.get('status')!='passed' for x in audit['scenarios']))


def run_hybrid(s,payload,**overrides):
    from src.retrieval.hybrid_retriever import HybridRetriever
    from scripts.manual_functional_test import CONFIG
    services = {**s.services,**overrides}
    return HybridRetriever(retrieval_config_path=CONFIG,bm25_retriever=services['BM25'],
                           semantic_retriever=services['SEMANTIC'],graph_retriever=services['GRAPH']).retrieve(payload)


def controls(s,audit):
    from src.contracts import GeneratedQueryPayload, RetrievalError, RetrievalResult
    from scripts.manual_functional_test import Stop
    class Down:
        enabled = True
        def retrieve(self,*args,**kwargs):
            raise RetrievalError('Simulated outage')
    class Empty:
        enabled = True
        def retrieve(self,*args,**kwargs):
            return []
    def payload(empty=False):
        return GeneratedQueryPayload(query_id='CONTROL',bm25_query={'keywords':['unmatchedzzq' if empty else 'angina']},
            semantic_query='Which symptoms are associated with coronary artery disease?',
            graph_query={'entities':[{'name':'unmatchedzzq' if empty else 'Coronary Artery Disease','type':'Disease'}],
                         'relationships':['HAS_SYMPTOM']})
    checks = audit['controls'] = {}
    for label,query,override in [('all live',payload(),{}),('one empty',payload().model_copy(update={'bm25_query':payload(True).bm25_query}),{}),
                                  ('one outage',payload(),{'GRAPH':Down()}),('empty result simulation',payload(True),{'SEMANTIC':Empty()})]:
        result = run_hybrid(s,query,**override)
        counts = Counter(h.retrieval_method for h in result.results)
        valid = {'all live':len(counts)==3,'one empty':set(counts)=={'GRAPH','SEMANTIC'},
                 'one outage':set(counts)=={'BM25','SEMANTIC'} and set(result.failed_methods)=={'GRAPH'},
                 'empty result simulation':not counts}[label]
        valid = valid and all(h.chunk_id in s.meta for h in result.results) and (label=='one outage' or not result.failed_methods)
        checks[label] = {'status':'passed' if valid else 'failed','counts':dict(counts),'failed_methods':list(result.failed_methods),
                         'query':query.model_dump(mode='json'),'hits':[h.model_dump(mode='json') for h in result.results],
                         'latency_ms':result.method_latency_ms}
    try:
        s.verify_hits([RetrievalResult(query_id="CONTROL",chunk_id='CAD_DOC_999_CHUNK_777',
                                      retrieval_method='GRAPH',retrieval_rank=1)])
    except Stop:
        checks['unknown ID at orchestration boundary']={'status':'passed'}
    else:
        checks['unknown ID at orchestration boundary']={'status':'failed'}


def validate_outputs(s,folder,out,identifiers):
    from src.contracts import ExportBundle
    from scripts.test_result_export import csv_item,expected,FIELDS
    paths = s.exporter.export(out,output_dir=folder,formats=['json','csv'])
    for path in paths.values():
        text = path.read_text(encoding='utf8')
        check(all(not val or val not in text for val in identifiers),'Private field')
    raw = json.loads(paths['json'].read_text(encoding='utf8'))
    bundle = ExportBundle.model_validate(raw)
    with paths['csv'].open(encoding='utf8',newline='') as stream:
        reader = csv.DictReader(stream,strict=True)
        check(reader.fieldnames==FIELDS,'CSV header')
        rows = [csv_item(r) for r in reader]
    check(bundle.total_results==len(rows)==len(out.rankings)==len(bundle.results),'Export count')
    for item,row,d in zip(raw['results'],rows,out.ranked_details,strict=True):
        wanted = expected(d,out.original_query,out.patient_aware_query)
        check(all(item[k]==row[k]==v for k,v in wanted.items()),'Round trip')
    return {k:str(v) for k,v in paths.items()}


def scenario(s,record,patient,query):
    from src.patient_context.patient_loader import PatientInputLoader
    from src.patient_context.context_processor import PatientContextProcessor
    from src.contracts import EvidenceRanking, QueryProcessingResult
    from src.query_processing.query_processor import QueryProcessor, TemporaryQueryStore
    from src.query_processing.patient_aware_query_generator import sanitize_patient_context_for_llm, _verify_selected_attributes_grounded
    from scripts.manual_functional_test import safe
    folder = s.folder/record['id']
    folder.mkdir()
    times = record['ms'] = {}
    def timed(label,fn,*args,**kwargs):
        record['stage']=label
        start = time.perf_counter()
        try:
            return fn(*args,**kwargs)
        finally:
            times[label]=round((time.perf_counter()-start)*1000,2)
    loaded = timed('input',PatientInputLoader().load_with_original_from_dict,patient)
    ctx = timed('context',PatientContextProcessor().process,loaded)
    check(loaded.original_dict==patient==json.loads(loaded.raw_json) and UUID(str(ctx.patient_id))==UUID(query['patient_id']),'Raw input and ID')
    d = ctx.demographics
    if d.height_cm and d.weight_kg:
        check(d.bmi==round(d.weight_kg/(d.height_cm/100)**2,2),'BMI')
    redacted = sanitize_patient_context_for_llm(ctx)
    safe(redacted)
    record.update(bmi=d.bmi,missing=ctx.missing_categories,missing_fields=ctx.missing_fields,query=query['original_query'])
    save(folder/'context.json',redacted)
    ctx = ctx.model_copy(update={'patient_id':None,'demographics':d.model_copy(update={'name':None})})
    if 'Gemini' not in s.services:
        record.update(status='blocked',stage='Gemini configuration')
        return
    gen = s.services['Gemini'].generator
    store = TemporaryQueryStore('file',folder/'temporary')
    processor = QueryProcessor(generator=gen,temp_store=store)
    identifiers = [patient['patient_id'],patient['demographics'].get('name')]
    identifiers.extend(v for k,v in s.env.items() if ('PASSWORD' in k or k.endswith('_KEY') or k.endswith('_URL')) and v and len(v)>6)
    prompt = gen.build_prompt(processor.clean_query(record['query']),ctx)
    check(all(not val or val not in prompt for val in identifiers),'Prompt identifiers')
    record['stage']='Gemini'
    start = time.perf_counter()
    try:
        with processor.retrieval_session(record['query'],ctx,query_id=record['id']) as (result,payload):
            times['Gemini']=round((time.perf_counter()-start)*1000,2)
            record['stage']='generated contract'
            check(store.exists(result.query_id) and result.original_query==record['query'],'Temporary query or original')
            check(QueryProcessingResult.model_validate(result.model_dump())==result,'Generated schema')
            _verify_selected_attributes_grounded(result.selected_patient_attributes,ctx)
            check(all(not val or val not in result.model_dump_json() for val in identifiers),'Response identifiers')
            s.generated=result
            record.update(generated=payload.model_dump(mode='json'),warnings=gen.last_grounding_warnings,
                          dropped=len(gen.last_dropped_attributes),ignored_parameters=bool(payload.graph_query.parameters))
            save(folder/'queries.json',result.model_dump(mode='json',exclude={'patient_id'}))
            direct = record['direct'] = {}
            for method,value in [('BM25',payload.bm25_query),('SEMANTIC',payload.semantic_query),('GRAPH',payload.graph_query)]:
                hits = timed(method,s.services[method].retrieve,payload.query_id,value)
                s.verify_hits(hits)
                check(len({h.chunk_id for h in hits})==len(hits)<=10,'Duplicate or excess hits')
                check(all(h.retrieval_rank==i and h.document_id==s.meta[h.chunk_id]['document_id'] and
                          0<=h.retrieval_score<=1 for i,h in enumerate(hits,1)),'Invalid retrieval output')
                direct[method] = [h.model_dump(mode='json') for h in hits]
                if method=='GRAPH' and hits:
                    with redirect_stdout(io.StringIO()):
                        record['trace']=s.trace(hits)
            save(folder/'individual.json',direct)
            hybrid = timed('hybrid',run_hybrid,s,payload)
            s.verify_hits(hybrid.results)
            check(not hybrid.failed_methods and len(hybrid.succeeded_methods)==3,'Incomplete hybrid')
            for method in direct:
                check([h.model_dump(mode='json') for h in hybrid.results if h.retrieval_method==method]==direct[method],'Method mismatch')
            record.update(hybrid_ms=hybrid.method_latency_ms,hybrid_warnings=hybrid.warnings,raw=len(hybrid.results))
            save(folder/'hybrid.json',hybrid.model_dump(mode='json'))
    finally:
        record['cleanup']=not store.exists(record['id'])
        times.setdefault('Gemini',round((time.perf_counter()-start)*1000,2))
    check(record['cleanup'],'Temporary cleanup')
    check(not any((folder/'temporary').iterdir()),'Temporary file residue')
    args = dict(evidence_metadata=s.meta,embeddings_by_chunk_id=s.vectors)
    dedup = timed('dedup',s.pipeline.deduplicator.deduplicate,hybrid,**args)
    unique = {h.chunk_id for h in hybrid.results}
    kept = {c.chunk_id for c in dedup.candidates}
    hidden = {r.chunk_id for g in dedup.duplicate_groups for r in g.suppressed}
    check(kept.isdisjoint(hidden) and kept|hidden==unique and len(hybrid.results)-len(unique)==dedup.exact_duplicates_merged,'Conservation')
    for c in [*dedup.candidates,*(r for g in dedup.duplicate_groups for r in g.suppressed)]:
        check(c.method_scores=={h.retrieval_method:h.retrieval_score for h in hybrid.results if h.chunk_id==c.chunk_id},'Score preservation')
    record.update(unique=len(unique),exact=dedup.exact_duplicates_merged,near=len(hidden))
    save(folder/'dedup.json',{'retained':[c.model_dump(mode='json') for c in dedup.candidates],
                             'groups':[asdict(g) for g in dedup.duplicate_groups]})
    ranked = timed('ranking',s.pipeline.rank,hybrid,patient_context=ctx,query_context=result,**args)
    check(ranked.duplicate_groups==dedup.duplicate_groups and kept=={r.chunk_id for r in ranked.rankings},'Determinism')
    check(ranked.rankings==sorted(ranked.rankings,key=lambda r:(-r.final_score,-r.query_relevance,-r.patient_relevance,r.chunk_id)),'Order')
    table=[]
    base=s.pipeline.scorer.config.weights.model_dump()
    for pos,detail in enumerate(ranked.ranked_details,1):
        r=detail.ranking
        check(EvidenceRanking.model_validate(r.model_dump())==r and r.final_rank==pos,'Rank contract')
        total=sum(w for k,w in base.items() if k not in r.missing_criteria)
        eff={k:0 if k in r.missing_criteria else w/total for k,w in base.items()}
        check(all(math.isclose(detail.effective_weights[k],v) for k,v in eff.items()),'Weights')
        target=sum((getattr(r,k) or 0)*w for k,w in eff.items())
        check(abs(r.final_score-target)<.00000501 and 0<=r.final_score<=1,'Final score')
        check(('graph_relevance' in r.missing_criteria)==('GRAPH' not in detail.candidate.retrieval_methods),'Graph availability')
        check(detail.content==s.meta[r.chunk_id]['content'] and detail.source_url==s.meta[r.chunk_id]['source_url'],'Provenance')
        table.append(dict(rank=r.model_dump(mode='json'),weights=eff,candidate=detail.candidate.model_dump(mode='json')))
    record.update(ranked=len(table),top=[r.chunk_id for r in ranked.rankings[:3]])
    save(folder/'ranking.json',table)
    record['exports']=timed('export',validate_outputs,s,folder,ranked,identifiers)
    record['status']='passed'


def execute(s,audit):
    from scripts.manual_functional_test import DATA,read
    patients=json.loads(read(DATA/'synthetic_patients.json'))
    questions=json.loads(read(DATA/'synthetic_queries.json'))
    audit['phase']='live scenarios'
    for number,(index,qnum) in enumerate([(1,1),(4,8),(2,7)],1):
        rec={'id':f'AUDIT_{number}','profile':index,'query_number':qnum,'status':'failed'}
        audit['scenarios'].append(rec)
        start=time.perf_counter()
        try:
            scenario(s,rec,patients[index-1],questions[qnum-1])
        except Exception as exc:
            rec['error']=error(exc)
            rec['line']=__import__('traceback').extract_tb(exc.__traceback__)[-1].lineno
            if rec.get('stage')=='Gemini' and 'Error' in rec['error'] and not rec['error'].startswith(('Validation','Contract')):
                rec['status']='blocked'
        rec['seconds']=round(time.perf_counter()-start,3)
        print(rec['id'],rec['status'],rec.get('stage'),rec.get('error'),rec.get('line'),flush=True)
        save(s.folder/'audit.json',audit)
    audit['phase']='hybrid controls'
    controls(s,audit)
    audit['phase']='complete'


if __name__=='__main__':
    sys.exit(main())
