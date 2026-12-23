"""Build and verify Part 2 lexical artifacts against the active corpus only."""
import argparse
import hashlib
import json
import math
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from dataclasses import replace
from importlib.metadata import version
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.contracts import EvidenceChunk, PreprocessedCorpusBatch, RetrievalError
from src.knowledge_base.bm25_builder import BM25Config, BM25IndexBuilder
from src.retrieval.bm25_retriever import BM25Retriever

BASE = ROOT/'data/corpus'
META = BASE/'metadata'
REPORT = ROOT/'results/part1/reports/module_8_bm25_report.md'
LOG = META/'bm25_manifest.json'


def check(ok,reason):
    if not ok:
        raise ValueError(reason)


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def load(p):
    return json.loads(p.read_bytes())


def smoke(ret,records):
    hits = {}
    for phrase in ('allopurinol trimetazidine angina','dual antiplatelet therapy PCI','LDL-C statin',
                   'chronic coronary syndrome diagnosis'):
        result = ret.retrieve('audit',[phrase],top_k=5)
        check(result and all(v.document_id==records[v.chunk_id].document_id and v.retrieval_rank==i
              for i,v in enumerate(result,1)),'Result identity')
        scores = [v.retrieval_score for v in result]
        check(scores==sorted(scores,reverse=True),'Ordering')
        hits[phrase] = [v.chunk_id for v in result]
    check(not ret.retrieve('audit',['zzzznotacorpuswordzzzz']),'Unexpected hit')
    try:
        ret.retrieve('audit',[])
    except RetrievalError:
        return hits
    raise ValueError('Empty query accepted')


def build(args):
    active = load(META/'active_corpus.json')
    folder = BASE/active['directory']
    source = args.input or folder/'chunks.jsonl'
    eligibility = folder/'eligibility_manifest.json'
    check(digest(eligibility)==active['manifest_sha256'],'Candidate changed')
    approved = load(eligibility)
    gate = load(META/'corpus_validation_manifest.json')
    check(gate['verdict'] in ('PASS','PASS WITH WARNINGS') and not gate['severity'].get('ERROR'),'Module 6')
    check(load(META/'embedding_manifest.json')['status']=='VERIFIED','Module 7')
    check(digest(source)==approved['files']['chunks.jsonl'],'Use the active validated corpus or identical copy')
    check(digest(folder/'documents.json')==approved['files']['documents.json'],'Document drift')
    config = BM25Config.from_settings()
    config = replace(config,k1=args.k1 if args.k1 is not None else config.k1,
                     b=args.b if args.b is not None else config.b)
    check(math.isfinite(config.k1) and config.k1>0 and 0<=config.b<=1,'Invalid parameters')
    builder = BM25IndexBuilder(config)
    dest = args.output or config.index_path.parent
    records = {}
    rejected = []
    lines = source.read_bytes().splitlines()
    for i,line in enumerate(lines,1):
        key = f'line {i}'
        try:
            raw = json.loads(line)
            key = raw.get('chunk_id',key)
            c = EvidenceChunk.model_validate(raw)
            check(key not in records,'Duplicate ID')
            if not builder.tokenizer.tokenize(c.content):
                rejected.append([key,'empty tokens'])
                continue
            records[key] = c
        except (ValueError,AttributeError):
            rejected.append([key,'invalid or duplicate chunk'])
    check(not rejected,f'Excluded; refusing partial publication: {rejected}')
    batch = PreprocessedCorpusBatch(documents=load(folder/'documents.json'),chunks=list(records.values()))
    check(len(records)==active['chunks'] and set(records)==set(load(folder/'chunk_metadata.json')),'Coverage')
    check(digest(folder/'chunk_metadata.json')==approved['files']['chunk_metadata.json'],'Provenance drift')
    print('Validated',len(records),'chunks')
    if args.dry_run:
        return
    names = [config.index_path.name,config.mapping_path.name,'index_metadata.json']
    shared = dest.resolve()==config.index_path.parent.resolve()
    existing = {n:digest(dest/n) for n in names if (dest/n).exists()}
    check(not existing or args.rebuild,'Output exists; explicit --rebuild required')
    dest.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=dest) as tmp:
        paths = [Path(tmp)/n for n in names]
        bundle = builder.build_index(batch.chunks)
        builder.save_index(bundle,*paths[:2])
        ret = BM25Retriever(index_builder=builder)
        ret.index_path,ret.mapping_path = paths[:2]
        hits = smoke(ret,records)
        restored = builder.load_index(*paths[:2])
        second = builder.build_index(batch.chunks)
        check(restored.mapping.index_to_chunk_id==list(records)==second.mapping.index_to_chunk_id,'Mapping')
        check(restored.index.corpus_size==len(records) and restored.tokenized_corpus==second.tokenized_corpus and
              restored.index.doc_freqs==second.index.doc_freqs and restored.index.idf==second.index.idf,'Rebuild mismatch')
        info = dict(source=str(source.resolve()),sha256=digest(source),source_count=len(lines),indexed=len(records),
                    excluded=rejected,implementation='rank_bm25.BM25Okapi',version=version('rank-bm25'),
                    k1=config.k1,b=config.b,epsilon=bundle.index.epsilon,lowercase=config.lowercase,
                    min_token_length=config.min_token_length,remove_punctuation=config.remove_punctuation,
                    tokenizer_sha256=digest(ROOT/'src/knowledge_base/bm25_builder.py'),
                    ordered_mapping_verified=True,reproducible=True,smoke=hits,artifacts=[str((dest/n).resolve()) for n in names])
        metadata = {k:v.model_dump(mode='json',exclude={'content'}) for k,v in records.items()}
        paths[2].write_text(json.dumps(dict(index=info,chunks=metadata),ensure_ascii=False),encoding='utf8')
        check(load(paths[2])['chunks']==metadata,'Metadata')
        if existing:
            from shutil import copy2
            backup = dest/('prior-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f'))
            backup.mkdir()
            for n in existing:
                copy2(dest/n,backup/n)
            (backup/'rebuild.json').write_text(json.dumps(dict(previous=existing,replacement=info)))
        for path in paths:
            path.replace(dest/path.name)
    if shared:
        check(smoke(BM25Retriever(),records)==hits,'Default Part 2 load failed')
        info['digests'] = {n:digest(dest/n) for n in names}
        body = json.dumps(info,indent=2)
        LOG.write_text(body,encoding='utf8')
        REPORT.write_text('# Module 8 — BM25 verified\n\nCorrected Module 7A snapshot, not the historical 1616 chunks. '
            'Shared lowercase clinical tokenizer retains digits, decimals, percentages, hyphens, units and negation. '
            'Adds CAD, PCI, CABG, DAPT and MI aliases for full phrases. No stemming or stop list. '
            'Mapping, metadata, reload, score ordering, empty-query rejection, no-hit and repeat build checks passed. '
            'Smoke tests are not clinical accuracy evaluation. Upstream table holds remain.\n```json\n'+body+'\n```\n',encoding='utf8')
    print({k:v[0] for k,v in hits.items()})


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--input',type=Path)
    parser.add_argument('--output',type=Path)
    parser.add_argument('--k1',type=float)
    parser.add_argument('--b',type=float)
    parser.add_argument('--dry-run',action='store_true')
    parser.add_argument('--rebuild',action='store_true')
    build(parser.parse_args())
