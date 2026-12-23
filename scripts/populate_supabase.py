"""Offline model, confirmed Supabase test project only. Default is a read-only plan."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import time
from collections import Counter
from contextlib import nullcontext
from types import SimpleNamespace
import psycopg2
from psycopg2.extensions import parse_dsn
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.contracts import PreprocessedCorpusBatch
from src.knowledge_base.database_loader import DatabaseLoader, PostgresConnectionConfig
from src.knowledge_base.embedding_generator import EmbeddingGenerator

BASE = ROOT/'data/corpus'
LOG = BASE/'metadata/embedding_manifest.json'
REPORT = ROOT/'results/part1/reports/module_7_embedding_supabase_report.md'


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def connection():
    env = dotenv_values(ROOT/'.env.test',interpolate=False)
    config = PostgresConnectionConfig.from_settings(environ=env)
    ref = env.get('SUPABASE_TEST_PROJECT_REF')
    opts = parse_dsn(config.dsn)
    require(ref and env['CURAMIND_ENV']=='test' and env['CURAMIND_TEST_SUPABASE_CONFIRMED'].lower() in ('true','yes','1') and
            (opts['host']=='db.'+ref+'.supabase.co' or (opts['host'].endswith('.pooler.supabase.com') and
            opts['user']=='postgres.'+ref)) and not opts.get('hostaddr'),'Unconfirmed environment')
    return psycopg2.connect(config.dsn,sslmode='require',connect_timeout=12)


def inventory(conn, batch):
    with conn.cursor() as cur:
        cur.execute("select extversion from pg_extension where extname='vector'")
        version = cur.fetchone()[0]
        cur.execute("""select format_type(atttypid,atttypmod) from pg_attribute
                    where attrelid='public.chunk_embeddings'::regclass and attname='embedding'""")
        require(cur.fetchone()[0].endswith('vector(768)'),'Vector schema')
        cur.execute("""select pg_get_constraintdef(oid) from pg_constraint where convalidated and conrelid in
                    ('public.documents'::regclass,'public.evidence_chunks'::regclass,'public.chunk_embeddings'::regclass)""")
        rules = {r[0].replace('public.','') for r in cur.fetchall()}
        require({'PRIMARY KEY (document_id)','PRIMARY KEY (chunk_id)','UNIQUE (chunk_id)',
                 'FOREIGN KEY (document_id) REFERENCES documents(document_id)',
                 'FOREIGN KEY (chunk_id) REFERENCES evidence_chunks(chunk_id)'}<=rules,'Keys')
        cur.execute("""select document_id,title,document_type,source,publication_year,doi,source_url
                    from public.documents where document_id=any(%s)""",([d.document_id for d in batch.documents],))
        docs = {r[0]:r[1:] for r in cur.fetchall()}
        cur.execute("""select c.chunk_id,c.document_id,c.content,vector_dims(v.embedding),vector_norm(v.embedding)
                   from public.evidence_chunks c left join public.chunk_embeddings v using(chunk_id)
                   where c.chunk_id=any(%s)""",([c.chunk_id for c in batch.chunks],))
        rows = {r[0]:r[1:] for r in cur.fetchall()}
    return version,docs,rows


def plan(batch, docs, rows):
    changes = []
    work = []
    totals = Counter()
    for d in batch.documents:
        existing = docs.get(d.document_id)
        require(not existing or existing[4]==d.doi,'Unrelated document')
        if existing!=(d.title,d.document_type,d.source,d.publication_year,d.doi,d.source_url):
            changes.append(d)
            totals['documents_updated' if existing else 'documents_inserted']+=1
        else:
            totals['documents_skipped']+=1
    seen = set()
    for c in batch.chunks:
        require(c.chunk_id not in seen,'Duplicate chunk')
        seen.add(c.chunk_id)
        old = rows.get(c.chunk_id)
        require(not old or old[0]==c.document_id,'Unrelated chunk')
        changed = not old or old[1]!=c.content
        good = old and old[2]==768 and abs(old[3]-1)<0.0001
        totals['chunks_inserted' if not old else 'chunks_updated' if changed else 'chunks_skipped']+=1
        if not changed and good:
            totals['embeddings_skipped']+=1
        else:
            totals['embeddings_updated' if old and old[2] else 'embeddings_inserted']+=1
            work.append((c,changed))
    return changes,work,totals


def commit_batch(conn, docs, rows, vectors):
    loader = DatabaseLoader(connection_manager=SimpleNamespace(get_connection=lambda:nullcontext(conn)))
    with conn:
        with conn.cursor() as cur:
            cur.execute('SET LOCAL search_path TO public, extensions')
        if docs:
            loader.insert_documents(docs)
        changed = [c for c,dirty in rows if dirty]
        if changed:
            loader.insert_evidence_chunks(changed)
        if vectors:
            loader.insert_chunk_embeddings(vectors)


def retry(action):
    for attempt in range(3):
        try:
            return action()
        except (psycopg2.OperationalError,psycopg2.InterfaceError):
            if attempt==2:
                raise
            time.sleep(2**attempt)


def load_inputs(size):
    active = json.loads((BASE/'metadata/active_corpus.json').read_bytes())
    data = BASE/active['directory']
    require(digest(data/'eligibility_manifest.json')==active['manifest_sha256'],'Active snapshot')
    manifest = json.loads((data/'eligibility_manifest.json').read_bytes())
    for name,expected in manifest['files'].items():
        require(digest(data/name)==expected,'Active corpus changed')
    audit = json.loads((BASE/'metadata/corpus_validation_manifest.json').read_bytes())
    require(audit['verdict'] in ('PASS','PASS WITH WARNINGS') and not audit['severity'].get('ERROR'),'Module 6')
    for path,expected in audit['input_sha256'].items():
        require(digest(ROOT/path)==expected,'Changed corpus')
    require(manifest['summary']['configuration']==audit['configuration'],'Model drift')
    raw = [json.loads(line) for line in (data/'chunks.jsonl').read_bytes().splitlines()]
    batch = PreprocessedCorpusBatch(documents=json.loads((data/'documents.json').read_bytes()),chunks=raw)
    cfg = audit['configuration']
    os.environ['HF_HOME'] = str(ROOT/'models/huggingface')
    os.environ['HF_HUB_CACHE'] = str(ROOT/'models/huggingface/hub')
    os.environ['HF_HUB_OFFLINE'] = '1'
    os.environ['TRANSFORMERS_OFFLINE'] = '1'
    folder = Path(os.environ['HF_HUB_CACHE'])/('models--'+cfg['model'].replace('/','--'))
    require((folder/'refs/main').read_text().strip()==cfg['revision'] and
            digest(folder/'snapshots'/cfg['revision']/'tokenizer.json')==cfg['tokenizer_sha256'],'Revision')
    gen = EmbeddingGenerator()
    require(gen.config.model_name==cfg['model'] and gen.config.dimension==768 and gen.config.normalize_embeddings,'Model')
    model = gen._load_model()
    require(model.get_sentence_embedding_dimension()==768 and model.max_seq_length==cfg['encoder_limit'],'Encoder')
    for i in range(0,len(raw),size):
        inputs = [x['content'] for x in raw[i:i+size]]
        ids = model.tokenizer(inputs,truncation=False,padding=False)['input_ids']
        for j,tokens in enumerate(ids):
            c = batch.chunks[i+j]
            require(c.content==inputs[j] and len(tokens)==c.token_count<=model.max_seq_length,'Token mismatch')
    return batch,gen,dict(environment='confirmed Supabase test',model=cfg['model'],revision=cfg['revision'],
        tokenizer_sha256=cfg['tokenizer_sha256'],dimension=768,normalized=True,batch_size=size,
        documents=len(batch.documents),chunks=len(raw),corpus_sha256=digest(data/'chunks.jsonl'),
        eligibility_manifest=active['manifest_sha256'])


def publish(info):
    body = json.dumps(info,indent=2)
    LOG.write_text(body,encoding='utf8')
    REPORT.write_text('# Module 7 — Supabase test population\n\n```json\n'+body+'\n```\n'
        'The initial plan is not a commit count. Progress is recorded after transactions. Verification compares all scoped IDs, content, parents, metadata, vector dimensions and unit norms; replay checks for pending writes. '
        'The schema stores model provenance locally, not per database row. Preserve this manifest. All validated chunks included; apply Module 6 advisory exclusions before clinical use.\n',encoding='utf8')


def execute(args):
    size = args.batch_size
    require(1<=size<=256,'Batch size')
    batch,gen,info = load_inputs(size)
    conn = retry(connection)
    try:
        conn.set_session(readonly=True)
        version,docs,rows = inventory(conn,batch)
        conn.rollback()
        changes,work,totals = plan(batch,docs,rows)
        print('Confirmed Supabase TEST',version,'plan',dict(totals),flush=True)
        if not args.apply:
            return
        conn.set_session(readonly=False)
        info.update(pgvector=version,plan=dict(totals),status='RUNNING',generated=0,failed=0,committed_vectors=0)
        publish(info)
        def write():
            nonlocal conn
            try:
                if conn is None or conn.closed:
                    conn = connection()
                commit_batch(conn,changes,block,vectors)
            except (psycopg2.OperationalError,psycopg2.InterfaceError):
                if conn is not None:
                    conn.close()
                raise
        for start in range(0,max(len(work),1),size):
            block = work[start:start+size]
            if not block and not changes:
                break
            try:
                vectors = gen.generate_chunk_embeddings([c for c,_ in block])
                require(all(abs(math.hypot(*v.embedding)-1)<0.0001 for v in vectors),'Invalid norm')
                info['generated']+=len(vectors)
                retry(write)
            except Exception as exc:
                info.update(status='INCOMPLETE',failed=len(block),batch_error=type(exc).__name__,
                            failed_batch=[c.chunk_id for c,_ in block])
                publish(info)
                raise
            changes = []
            info['committed_vectors']+=len(vectors)
            publish(info)
            print(info['committed_vectors'],'of',len(work),flush=True)
        version,docs,rows = inventory(conn,batch)
        missing,remaining,replay = plan(batch,docs,rows)
        require(not missing and not remaining,'Verification failed')
        info.update(status='VERIFIED',verified_documents=len(docs),verified_chunks=len(rows),
                    verified_embeddings=len(rows),idempotency_replay=dict(replay),actual=dict(totals))
        publish(info)
        print('Verified',dict(replay))
    finally:
        conn.close()


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--batch-size',type=int,default=32)
    parser.add_argument('--resume',action='store_true',help='Default: reuse validated stored vectors')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--dry-run',action='store_true')
    mode.add_argument('--apply',action='store_true')
    try:
        execute(parser.parse_args())
    except Exception as exc:
        print('Stopped:',type(exc).__name__,getattr(exc,'pgcode',None))
        sys.exit(1)
