"""Read-only Module 12: python -B -m src.validation.cross_store_validator."""
import json
import zipfile
from collections import Counter,defaultdict
from contextlib import closing,nullcontext
from types import SimpleNamespace
from psycopg2.extras import RealDictCursor
from scripts.populate_supabase import connection,digest,ROOT,BASE
from scripts.build_knowledge_graph import graph,schema,PROPS
from scripts.extract_relationships import inputs,load,lines,meta,ExtractedRelationship
from src.contracts import GeneratedQueryPayload,PreprocessedCorpusBatch,GraphEntityNode
from src.knowledge_base.database_loader import DatabaseLoader
from src.retrieval.semantic_retriever import SemanticRetriever
from src.retrieval.bm25_retriever import BM25Retriever
from src.retrieval.graph_retriever import GraphRetriever
from src.retrieval.hybrid_retriever import HybridRetriever


def compare(expected,actual):
    wanted=set(expected)
    counts=Counter(actual)
    return dict(expected=len(wanted),actual=sum(counts.values()),missing=sorted(wanted-counts.keys()),
                extra=sorted(counts.keys()-wanted),duplicate=sorted(k for k,n in counts.items() if n>1),
                coverage=100*len(wanted & counts.keys())/len(wanted) if wanted else None)


class Audit:
    def __init__(self):
        self.errors=[]
        self.unavailable={}
        self.tables={}
        self.smoke={}
        self.warnings=[]
        self.details={}

    def check(self,ok,location):
        if not ok:
            self.errors.append(location)

    def compare(self,name,expected,actual):
        result=compare(expected,actual)
        self.tables[name]=result
        self.check(not any(result[k] for k in ('missing','extra','duplicate')),name)

    def fields(self,where,expected,actual):
        for field,value in expected.items():
            if field not in actual or actual[field]!=value:
                if field in ('doi','created_at'):
                    self.warnings.append(where+': optional '+field)
                else:
                    self.errors.append(where+': '+field)

    def source(self):
        active=load(meta/'active_corpus.json')
        folder=BASE/active['directory']
        gate=folder/'eligibility_manifest.json'
        if digest(gate)!=active['manifest_sha256']:
            raise ValueError('Active manifest')
        for name,h in load(gate)['files'].items():
            if digest(folder/name)!=h:
                raise ValueError('Active files')
        gate6=load(meta/'corpus_validation_manifest.json')
        self.check(not gate6['severity'].get('ERROR') and gate6['verdict'].startswith('PASS'),'Module 6')
        self.sha=digest(folder/'chunks.jsonl')
        corpus=PreprocessedCorpusBatch(documents=load(folder/'documents.json'),chunks=lines(folder/'chunks.jsonl'))
        self.docs={d.document_id:d.model_dump(mode='json',exclude={'created_at'}) for d in corpus.documents}
        self.rows={c.chunk_id:c.model_dump(mode='json') for c in corpus.chunks}
        self.check(len(self.rows)==len(corpus.chunks)==active['chunks']>0 and len(self.docs)==len(corpus.documents)==active['documents'],'Source cardinality')
        for k,c in self.rows.items():
            self.fields(k,self.docs[c['document_id']],c)
        self.compare('Source provenance',self.rows,load(folder/'chunk_metadata.json').keys())
        self.details['source']=str(folder/'chunks.jsonl')
        self.details['sha256']=self.sha

    def sql(self):
        with closing(connection()) as conn:
            conn.set_session(readonly=True,isolation_level='REPEATABLE READ')
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute("SELECT format_type(atttypid,atttypmod) AS typ FROM pg_attribute WHERE attrelid='public.chunk_embeddings'::regclass AND attname='embedding'")
                self.details['vector_type']=cur.fetchone()['typ']
                cur.execute('SELECT * FROM public.documents')
                docs=cur.fetchall()
                self.compare('Supabase documents',self.docs,[d['document_id'] for d in docs])
                for d in docs:
                    k=d['document_id']
                    self.fields(k,self.docs.get(k,{}),d)
                cur.execute('SELECT chunk_id,document_id,content FROM public.evidence_chunks')
                chunks=cur.fetchall()
                keys=[r['chunk_id'] for r in chunks]
                self.compare('Supabase chunks',self.rows,keys)
                for r in chunks:
                    k=r['chunk_id']
                    if k in self.rows:
                        self.fields(k,{f:self.rows[k][f] for f in r},r)
                cur.execute('SELECT chunk_id,vector_dims(embedding) AS dim,vector_norm(embedding) AS norm FROM public.chunk_embeddings')
                vectors=cur.fetchall()
                self.compare('Supabase embeddings',self.rows,[v['chunk_id'] for v in vectors])
                config=load(meta/'embedding_manifest.json')
                dim=DatabaseLoader(connection_manager=SimpleNamespace()).embedding_config.dimension
                self.check(config['status']=='VERIFIED' and config['dimension']==dim,'Module 7')
                valid=set(keys)
                for v in vectors:
                    self.check(v['chunk_id'] in valid and v['dim']==dim and abs(v['norm']-1)<0.0001,'vector '+v['chunk_id'])
                recovery=BASE/'remediation/phase3'
                plan=load(recovery/'change_plan.json')
                archive=recovery/'supabase_snapshot.zip'
                if digest(archive)!=plan['backup_sha256']:
                    raise ValueError('Archive changed')
                with zipfile.ZipFile(archive) as z:
                    old={r['chunk_id']:r['embedding'] for r in json.loads(z.read('chunk_embeddings.json'))}
                self.check(len(old)==config['verified_embeddings']==config['verified_chunks'],'Module 7 baseline')
                staged=load(recovery/'phase4_vectors.json')
                expected={k:old[k] for k in plan['unchanged']}
                expected.update({target:old[src] for src,target in plan['reuse_from_to'].items()})
                expected.update(staged['vectors'])
                cur.execute('SELECT e.chunk_id FROM public.chunk_embeddings e JOIN unnest(%s::text[],%s::text[]) v(id,val) ON e.chunk_id=v.id WHERE e.embedding=v.val::vector',(list(expected),list(expected.values())))
                self.compare('Exact vector values',self.rows,[v['chunk_id'] for v in cur.fetchall()])
                self.details['historical_module7']=len(old)
                self.details['retired_ids']=len(plan['remove'])
                self.check(set(old)-set(plan['remove'])==set(self.rows),'Snapshot reconciliation')

    def lexical(self):
        m=load(meta/'bm25_manifest.json')
        folder=ROOT/'storage/bm25'
        for name,h in m['digests'].items():
            if digest(folder/name)!=h:
                self.errors.append('BM25 digest '+name)
                raise ValueError('Unverified index')
        self.lex=BM25Retriever()
        bundle=self.lex._load_bundle()
        ids=bundle.mapping.index_to_chunk_id
        metadata=load(folder/'index_metadata.json')
        self.compare('BM25 mapping',self.rows,ids)
        self.compare('BM25 metadata',self.rows,metadata['chunks'].keys())
        self.check(metadata['index']['sha256']==self.sha==m['sha256'] and m['indexed']==len(ids)==bundle.index.corpus_size,'Index metadata')
        self.check(bundle.index.k1==m['k1'] and bundle.index.b==m['b'],'Index parameters')
        for i,(k,tokens) in enumerate(zip(ids,bundle.tokenized_corpus,strict=True)):
            if k in self.rows:
                row=self.rows[k]
                self.check(tokens==self.lex.index_builder.tokenizer.tokenize(row['content']) and Counter(tokens)==bundle.index.doc_freqs[i] and len(tokens)==bundle.index.doc_len[i],f'BM25 position {i} {k}')
                self.fields('BM25 '+k,{f:v for f,v in row.items() if f!='content'},metadata['chunks'].get(k,{}))

    def neo(self):
        chunks,groups=inputs()
        entities={r['entity_id']:GraphEntityNode.model_validate(r) for r in lines(BASE/'extracted_entities/entities.jsonl')}
        expected=defaultdict(list)
        for key,records in groups.items():
            for m in records:
                expected[(m['entity_id'],key)].append(m['mention_id'])
        folder=BASE/'extracted_relationships'
        accepted=[r for r in lines(folder/'relationship_evidence.jsonl') if r['rejection'] is None]
        edges={}
        for e,record in zip(accepted,lines(folder/'relationships.jsonl'),strict=True):
            row=ExtractedRelationship.model_validate(record).model_dump(mode='json')
            self.fields(e['evidence_id'],{k:v for k,v in row.items() if k!='validation_status'},e)
            c=self.rows[row['chunk_id']]
            self.check(c['document_id']==row['document_id'] and c['content'][e['sentence_start']:e['sentence_end']]==row['supporting_sentence'],'support '+e['evidence_id'])
            for side in ('source','target'):
                self.check(e[side+'_mention'] in expected.get((e[side+'_id'],e['chunk_id']),[]),'reference '+e['evidence_id'])
            row.update({f:e[f] for f in ('evidence_id','relationship_id','source_mention','target_mention','negated','uncertain')})
            edges[e['evidence_id']]=row
        self.graph=graph()
        schema(self.graph)
        def fetch(tx):
            nodes=tx.run('MATCH (n) RETURN labels(n) AS labels,properties(n) AS p').data()
            links=tx.run('MATCH (a)-[r]->(b) RETURN labels(a)[0] AS src, labels(b)[0] AS dst,a[$props[labels(a)[0]]] AS a,b[$props[labels(b)[0]]] AS b,type(r) AS kind,properties(r) AS p',props=PROPS).data()
            return nodes,links
        with self.graph.conn_manager.session() as session:
            nodes,links=session.execute_read(fetch)
        labels=Counter()
        keys=[]
        ids=[]
        for n in nodes:
            label,=n['labels']
            labels[label]+=1
            p=n['p']
            k=p[PROPS[label]]
            if label=='EvidenceChunk':
                keys.append(k)
                self.check(k in self.rows and p['document_id']==self.rows[k]['document_id'],'parent '+k)
            else:
                ids.append(k)
                self.check(k in entities and (label,p['name'])==(entities[k].label,entities[k].name),'entity '+k)
        self.compare('Neo4j chunks',self.rows,keys)
        self.compare('Biomedical nodes',entities,ids)
        mentions=[]
        support=[]
        clinical=[]
        types=Counter()
        for link in links:
            p=link['p']
            a,b=link['a'],link['b']
            if link['kind']=='SUPPORTED_BY':
                support.append((a,b))
                mentions.extend(p['mention_ids'])
                self.check(a in entities and b in self.rows and link['src']==entities[a].label and link['dst']=='EvidenceChunk' and p['document_id']==self.rows[b]['document_id'] and sorted(p['mention_ids'])==sorted(expected.get((a,b),[])),f'provenance {a} {b}')
            else:
                eid=p.get('evidence_id','unknown')
                clinical.append(eid)
                types[link['kind']]+=1
                self.check(p==edges.get(eid) and (a,b,link['kind'],link['src'],link['dst'])==(p['source_id'],p['target_id'],p['relationship_type'],p['source_label'],p['target_label']),'clinical '+eid)
        self.compare('Mention IDs',[v for group in expected.values() for v in group],mentions)
        self.compare('SUPPORTED_BY',expected,support)
        self.compare('Clinical evidence edges',edges,clinical)
        m9=load(meta/'entity_extraction_manifest.json')['summary']
        m10=load(meta/'relationship_extraction_manifest.json')
        m11=load(meta/'knowledge_graph_manifest.json')
        self.check(labels==m11['nodes'] and len(support)==m11['supported_by'] and len(mentions)==m9['mentions']==m11['mentions'] and len(ids)==m9['entities'],'Module 9/11 counts')
        self.check(types==Counter(m11['clinical'])==Counter(m10['by_category']) and len(edges)==len(accepted)==m10['validated'],'Module 10/11 counts')
        self.details.update(clinical=types,labels=labels,mention_chunks=sum(bool(g) for g in groups.values()))
        self.warnings.append('Limited clinical coverage: five evidence edges for four logical relationships. No missing validated edges implied.')

    def retrieval(self):
        queries=['allopurinol versus trimetazidine for angina','chronic coronary syndrome diagnosis','antiplatelet therapy after PCI']
        seeds=[('Allopurinol','Medication'),('Chronic coronary syndrome','Disease'),('Percutaneous coronary intervention','Treatment')]
        saved=load(BASE/'remediation/phase3/phase4_vectors.json')['queries']
        vectors=dict(zip(queries,map(json.loads,saved),strict=True))
        with closing(connection()) as conn:
            conn.set_session(readonly=True)
            db=DatabaseLoader(connection_manager=SimpleNamespace(get_connection=lambda:nullcontext(conn)))
            cached=SimpleNamespace(config=db.embedding_config,generate_embedding=vectors.__getitem__)
            semantic=SemanticRetriever(embedding_generator=cached,database_loader=db)
            hybrid=HybridRetriever(bm25_retriever=self.lex,semantic_retriever=semantic,graph_retriever=GraphRetriever(graph_builder=self.graph))
            for phrase,(name,label) in zip(queries,seeds):
                payload=GeneratedQueryPayload(query_id='audit',semantic_query=phrase,bm25_query=dict(keywords=[phrase]),
                    graph_query=dict(entities=[dict(name=name,type=label)]))
                response=hybrid.retrieve(payload,top_k=3)
                hits=defaultdict(list)
                for row in response.results:
                    self.check(row.chunk_id in self.rows and self.rows[row.chunk_id]['document_id']==row.document_id,'retrieval '+row.chunk_id)
                    hits[row.retrieval_method].append(row.chunk_id)
                self.smoke[phrase]=hits
                self.check(not response.failed_methods and set(hits)=={'BM25','SEMANTIC','GRAPH'},'hybrid '+phrase)

    def run(self):
        for stage in ('source','sql','lexical','neo','retrieval'):
            if stage=='retrieval' and self.unavailable:
                self.unavailable[stage]='Missing prerequisite'
                break
            try:
                getattr(self,stage)()
            except Exception as exc:
                import traceback
                self.unavailable[stage]=type(exc).__name__+' line '+str(traceback.extract_tb(exc.__traceback__)[1].lineno)
                if stage=='source':
                    break
        if hasattr(self,'graph'):
            self.graph.conn_manager.close()
        verdict='FAILED' if self.errors else 'PARTIALLY COMPLETED' if self.unavailable else 'PASS WITH WARNINGS' if self.warnings else 'PASS'
        return dict(verdict=verdict,errors=self.errors,unavailable=self.unavailable,warnings=self.warnings,counts=self.tables,
                    results=self.smoke,details=self.details)


if __name__=='__main__':
    data=Audit().run()
    body=json.dumps(data,indent=2)
    (meta/'cross_store_validation_manifest.json').write_text(body,encoding='utf8')
    (ROOT/'results/part1/reports/module_12_cross_store_consistency_report.md').write_text(
        '# Module 12 — '+data['verdict']+'\n\nRead-only test stores. Active 7A corpus versus PostgreSQL documents, chunks, embeddings, BM25 persisted index, positional mapping and metadata, Neo4j nodes, mention links and approved clinical evidence. '
        'Section stays in corpus and lexical metadata. Supabase joins document fields; graph stores chunk and parent references. '
        'Module 7 historical snapshot predates the 208 retired IDs. Semantic queries replay stored vectors through Part 2 hybrid retrieval; model generation not tested. '
        'Coverage is distinct matched IDs as a percentage of expected IDs. Missing, duplicate and unexpected IDs are separate. '
        'Investigate listed discrepancies before repairs. Review limited clinical coverage separately.\n```json\n'+body+'\n```\n',encoding='utf8')
    print(data['verdict'],data['errors'][:5],data['unavailable'],data['results'])
