"""Synthetic-only Module 13 integration runner. No patient persistence."""
import csv
import json
import math
import os
import re
import sys
from contextlib import nullcontext,closing
from pathlib import Path
from types import SimpleNamespace
from collections import Counter
from dotenv import dotenv_values
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scripts.populate_supabase import connection,BASE,digest

from src.contracts import StructuredPatientContext,RANKING_WEIGHTS,ExportBundle
from src.patient_context.context_processor import PatientContextProcessor
from src.query_processing.patient_aware_query_generator import PatientAwareQueryGenerator
from src.query_processing.query_processor import QueryProcessor
from src.knowledge_base.knowledge_base_pipeline import KnowledgeBasePipeline
from src.knowledge_base.database_loader import DatabaseLoader
from src.retrieval.hybrid_retriever import HybridRetriever
from src.retrieval.semantic_retriever import SemanticRetriever
from src.retrieval.graph_retriever import GraphRetriever
from src.ranking.ranking_pipeline import RankingPipeline
from src.output.result_exporter import ResultExporter

OUT=ROOT/'results/part1/module13'
CASES=[
 ('diabetes','What evidence addresses cardiovascular risk and CAD management with diabetes?',dict(medical_history=dict(text='Coronary artery disease and type 2 diabetes'),demographics=dict(age=60,height_cm=170,weight_kg=72),clinical_measurements=dict(text='HbA1c 7.4%'),lifestyle_and_risk_factors=dict(text='Former smoker')),r'diabet|T2DM'),
 ('hypertension','What evidence addresses hypertension in coronary artery disease?',dict(medical_history=dict(text='CAD and hypertension'),clinical_measurements=dict(text='Blood pressure 142/90 mmHg')),r'hypertens|blood pressure'),
 ('medication','What evidence addresses medication safety and secondary prevention in CAD?',dict(medical_history=dict(text='CAD'),medication_history=dict(text='Aspirin and clopidogrel')),r'aspirin|clopidogrel|antiplatelet|DAPT'),
 ('diagnostics','What diagnostic evaluation is supported for suspected CAD?',dict(symptoms=dict(text='Exertional chest pain'),diagnostic_findings=dict(text='Abnormal resting ECG')),r'ECG|electrocardi|angiograph|stress test|CCTA'),
 ('incomplete','What evidence addresses chest pain evaluation for possible CAD?',dict(symptoms=dict(text='Chest pain')),r'chest pain|angina'),
 ('general','What is the evidence for managing chronic coronary syndrome?',None,r'chronic coronary syndrome|stable coronary|stable angina')]


def check(ok,message):
    if not ok:
        raise ValueError(message)


def evaluate(ids,gold,k=5):
    check(bool(gold),'No reference labels')
    bits=[int(key in gold) for key in ids[:k]]
    discounts=[1/math.log2(i+2) for i in range(k)]
    return dict(precision=sum(bits)/k,recall=sum(bits)/len(gold),
                reciprocal_rank=next((1/i for i,key in enumerate(ids,1) if key in gold),0),
                ndcg=sum(d*b for d,b in zip(discounts,bits))/sum(discounts[:len(gold)]))


def context(raw):
    return PatientContextProcessor().process(StructuredPatientContext.model_validate(raw)) if raw is not None else None


def pipeline(name,question,raw,processor,hybrid,records,output):
    patient=context(raw)
    query=processor.process_patient_query(question,patient,query_id=name,persist_temp=False)
    hits=hybrid.retrieve(query,top_k=10)
    check(hits.results and not hits.failed_methods,'Empty or failed retrieval')
    methods={}
    for h in hits.results:
        check(h.chunk_id in records and records[h.chunk_id]['document_id']==h.document_id,'Orphan evidence')
        methods.setdefault(h.retrieval_method,[]).append(h.chunk_id)
    ranker=RankingPipeline()
    check(ranker.scorer.config.weights.model_dump()==RANKING_WEIGHTS,'Weights')
    def rank(person):
        return ranker.rank(hits,evidence_metadata=records,query_context=query,patient_context=person)
    ranked=rank(patient)
    ids=[v.chunk_id for v in ranked.rankings]
    check(len(set(ids))==len(ids) and ids,'Duplicate or empty rankings')
    check([v.model_dump() for v in ranked.rankings]==[v.model_dump() for v in rank(patient).rankings],'Unstable ranking')
    for detail in ranked.ranked_details:
        v=detail.ranking
        check(abs(v.final_score-sum(w*(getattr(v,f) or 0) for f,w in detail.effective_weights.items()))<0.00002,'Weight application')
        check(set(detail.candidate.retrieval_methods)=={m for m,keys in methods.items() if v.chunk_id in keys},'Lost source')
    baseline=rank(None)
    changed=sum(v.final_score!=next(b.final_score for b in baseline.rankings if b.chunk_id==v.chunk_id) for v in ranked.rankings)
    paths=ResultExporter().export(ranked,output_dir=output,formats=['json','csv'],top_k=len(ids))
    bundle=ExportBundle.model_validate_json(paths['json'].read_bytes())
    with paths['csv'].open(encoding='utf-8-sig',newline='') as stream:
        rows=list(csv.DictReader(stream))
    check([r['chunk_id'] for r in rows]==ids==[r.chunk_id for r in bundle.results],'Export order')
    for row,item in zip(rows,bundle.results):
        src=records[item.chunk_id]
        check(item.content==src['content'] and item.document_id==src['document_id'] and item.title==src['title'] and item.source_url==src['source_url'],'Export metadata')
        check(row['content']==item.content and abs(float(row['final_score'])-item.final_score)<0.0001,'CSV drift')
    return dict(name=name,question=question,raw=raw,normalized=patient.model_dump(mode='json') if patient else None,
                generated=query.model_dump(mode='json'),methods=methods,ranked=ids,changed_scores=changed,
                merged=ranked.exact_duplicates_merged,paths={k:str(v) for k,v in paths.items()})


def main():
    os.environ.update(HF_HOME=str(ROOT/'models/huggingface'),HF_HUB_CACHE=str(ROOT/'models/huggingface/hub'),HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1')
    def meta(name):
        return json.loads((BASE/'metadata'/name).read_bytes())
    active=meta('active_corpus.json')
    folder=BASE/active['directory']
    source=folder/'chunks.jsonl'
    check(meta('cross_store_validation_manifest.json')['verdict'].startswith('PASS') and digest(source)==meta('bm25_manifest.json')['sha256'],'Gate')
    records={c.chunk_id:c.model_dump(mode='json') for c in KnowledgeBasePipeline.load_chunks_from_jsonl(source)}
    env=dotenv_values(ROOT/'.env.test')
    from google import genai
    client=genai.Client(api_key=env['GEMINI_API_KEY'],http_options={'timeout':30000,'retry_options':{'attempts':1}})
    generator=PatientAwareQueryGenerator(client=client,api_key=env['GEMINI_API_KEY'],model_name=env['GEMINI_MODEL'])
    processor=QueryProcessor(generator=generator)
    OUT.mkdir(parents=True,exist_ok=True)
    from scripts.build_knowledge_graph import graph
    builder=graph()
    with closing(connection()) as db:
        db.set_session(readonly=True)
        loader=DatabaseLoader(connection_manager=SimpleNamespace(get_connection=lambda:nullcontext(db)))
        hybrid=HybridRetriever(semantic_retriever=SemanticRetriever(database_loader=loader),graph_retriever=GraphRetriever(graph_builder=builder))
        for name,question,raw,pattern in CASES:
            path=OUT/(name+'.audit.json')
            if path.exists():
                continue
            try:
                result=pipeline(name,question,raw,processor,hybrid,records,OUT)
                gold={k for k,v in records.items() if re.search(pattern,v['content'],re.I)}
                result.update(pattern=pattern,positive=len(gold),metrics={m:evaluate(ids,gold) for m,ids in dict(result['methods'],ranked=result['ranked']).items()})
                path.write_text(json.dumps(result,indent=2),encoding='utf8')
                print(name,len(result['ranked']),flush=True)
            except Exception as exc:
                import traceback
                print(name,type(exc).__name__,[f.lineno for f in traceback.extract_tb(exc.__traceback__)][-4:],type(exc.__cause__).__name__,[w for w in ('SSL','CERTIFICATE','timeout','429','403','400','404','quota','API key','503','connect','WinError') if w.lower() in str(exc).lower()],flush=True)
                continue
    builder.conn_manager.close()


if __name__=='__main__':
    main()
