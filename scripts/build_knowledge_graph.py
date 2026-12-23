import sys,json,hashlib,argparse
from pathlib import Path
from collections import Counter,defaultdict
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scripts.extract_relationships import inputs,load,lines,base,meta,check,ExtractedRelationship
from scripts.populate_supabase import connection
from src.knowledge_base.entity_extractor import ENTITY_ID_PROPERTY,ALIASES
from src.retrieval.graph_retriever import GraphRetriever
from dotenv import dotenv_values
import os,logging
logging.disable(logging.CRITICAL)
from src.knowledge_base.graph_builder import GraphBuilder,Neo4jConnectionConfig,Neo4jConnectionManager
from pathlib import Path


def graph():
    env=dotenv_values(ROOT/'.env.test',interpolate=False)
    if env.get('CURAMIND_ENV')!='test' or env.get('CURAMIND_TEST_NEO4J_CONFIRMED','').lower() not in ('1','true','yes'):
        raise ValueError('Unconfirmed test target')
    for key in ('NEO4J_URI','NEO4J_USER','NEO4J_PASSWORD','NEO4J_DATABASE'):
        if not env.get(key):
            raise ValueError('Incomplete settings')
        os.environ[key]=env[key]
    cfg=Neo4jConnectionConfig.from_settings()
    if (cfg.uri,cfg.database,cfg.user)!=(env['NEO4J_URI'],env['NEO4J_DATABASE'],env['NEO4J_USER']):
        raise ValueError('Target mismatch')
    return GraphBuilder(Neo4jConnectionManager(cfg))

PROPS={label.value:prop for label,prop in ENTITY_ID_PROPERTY.items()}
PROPS['EvidenceChunk']='chunk_id'


def prepare():
    chunks,groups=inputs()
    conn=connection()
    try:
        conn.set_session(readonly=True)
        with conn.cursor() as cur:
            cur.execute('select chunk_id,document_id,content from public.evidence_chunks')
            check(set(cur.fetchall())=={(c.chunk_id,c.document_id,c.content) for c in chunks})
    finally:
        conn.close()
    nodes=defaultdict(dict)
    links=defaultdict(list)
    mentions={}
    index={c.chunk_id:c for c in chunks}
    for c in chunks:
        nodes['EvidenceChunk'][c.chunk_id]=dict(chunk_id=c.chunk_id,document_id=c.document_id)
        for m in groups[c.chunk_id]:
            label=m['label']
            key=m['entity_id']
            aliases=sorted(t for t,(kind,name) in ALIASES.items() if name==m['name'] and kind.value==label)
            nodes[label][key]={PROPS[label]:key,'name':m['name'],'aliases':aliases}
            mentions[m['mention_id']]=m
            links[label,key,c.chunk_id].append(m['mention_id'])
    check(len(mentions)==load(meta/'entity_extraction_manifest.json')['summary']['mentions'])
    check(sum(map(len,nodes.values()))-len(index)==len(lines(base/'extracted_entities/entities.jsonl')))
    folder=base/'extracted_relationships'
    accepted=[r for r in lines(folder/'relationship_evidence.jsonl') if r['rejection'] is None]
    records=lines(folder/'relationships.jsonl')
    check(len(records)==len(accepted)==load(meta/'relationship_extraction_manifest.json')['validated'])
    edges=[]
    for raw,e in zip(records,accepted,strict=True):
        item=ExtractedRelationship.model_validate(raw).model_dump(mode='json')
        check(all(e[k]==v for k,v in item.items() if k!='validation_status'))
        check(not any(e[f] for f in ('negated','uncertain','historical','conditional','family_history')) and e['syntax'])
        c=index[e['chunk_id']]
        check(c.document_id==e['document_id'] and c.content[e['sentence_start']:e['sentence_end']]==e['supporting_sentence'])
        for side in ('source','target'):
            m=mentions[e[side+'_mention']]
            check(m['entity_id']==e[side+'_id'] and m['label']==e[side+'_label'] and m['chunk_id']==c.chunk_id)
            check(e['sentence_start']<=m['start']<m['end']<=e['sentence_end'])
        key=':'.join(e[f] for f in ('source_id','relationship_type','target_id'))
        check(hashlib.sha256(key.encode()).hexdigest()[:24]==e['relationship_id'])
        item.update({f:e[f] for f in ('relationship_id','evidence_id','source_mention','target_mention','negated','uncertain')})
        edges.append(item)
    check(len({e['evidence_id'] for e in edges})==len(edges))
    return nodes,links,edges


def schema(builder):
    unique={(r['labelsOrTypes'][0],r['properties'][0]) for r in builder.execute_read('SHOW CONSTRAINTS YIELD labelsOrTypes,properties,type') if r['type'] in ('UNIQUENESS','NODE_PROPERTY_UNIQUENESS')}
    online={(r['labelsOrTypes'][0],r['properties'][0]) for r in builder.execute_read('SHOW INDEXES YIELD labelsOrTypes,properties,state') if r['state']=='ONLINE' and r['properties']}
    check(set(PROPS.items())<=unique and set(PROPS.items())<=online)
    check(all((label,'name') in online for label in PROPS if label!='EvidenceChunk'))


def batches(nodes,links,edges):
    for label,prop in PROPS.items():
        yield (f'UNWIND $rows AS v MERGE (n:{label} {{{prop}:v.{prop}}}) ON CREATE SET n += v RETURN count(n) AS n',list(nodes[label].values()))
    for label,prop in PROPS.items():
        rows=[dict(id=k,cid=c,doc=nodes['EvidenceChunk'][c]['document_id'],ids=ids) for (l,k,c),ids in links.items() if l==label]
        if rows:
            yield (f'UNWIND $rows AS v MATCH (a:{label} {{{prop}:v.id}}), (c:EvidenceChunk {{chunk_id:v.cid}}) '
                   'MERGE (a)-[r:SUPPORTED_BY {document_id:v.doc}]->(c) ON CREATE SET r.mention_ids=v.ids RETURN count(r) AS n',rows)
    for e in edges:
        q=GraphBuilder.build_relationship_merge_cypher(e['source_label'],e['relationship_type'],e['target_label'])
        q=q.split('SET r.supporting_sentence')[0].replace('$','v.')
        yield ('UNWIND $rows AS v '+q+'ON CREATE SET r += v RETURN count(r) AS n',[e])


def inspect_graph(tx,nodes,links,edges,complete):
    expected={(l,k):v for l,group in nodes.items() for k,v in group.items()}
    for row in tx.run('MATCH (n) RETURN labels(n) AS labels,properties(n) AS props'):
        label,=row['labels']
        p=row['props']
        check(expected.pop((label,p[PROPS[label]]))==p)
    remaining=dict(links)
    clinical={e['evidence_id']:e for e in edges}
    for row in tx.run('MATCH (a)-[r]->(b) RETURN labels(a)[0] AS l, a[$props[labels(a)[0]]] AS src, b[$props[labels(b)[0]]] AS dst,type(r) AS t,properties(r) AS p',props=PROPS):
        p=row['p']
        if row['t']=='SUPPORTED_BY':
            check(remaining.pop((row['l'],row['src'],row['dst']))==p['mention_ids'])
            check(p['document_id']==nodes['EvidenceChunk'][row['dst']]['document_id'])
        else:
            check(clinical.pop(p['evidence_id'])==p and (row['src'],row['dst'],row['t'])==(p['source_id'],p['target_id'],p['relationship_type']))
    if complete:
        check(not expected and not remaining and not clinical)
    return len(expected),len(remaining),len(clinical)


def apply(tx,data,size):
    inspect_graph(tx,*data,False)
    created=Counter()
    for query,rows in batches(*data):
        for start in range(0,len(rows),size):
            block=rows[start:start+size]
            result=tx.run(query,rows=block)
            check(result.single()['n']==len(block))
            stats=result.consume().counters
            created.update(nodes=stats.nodes_created,relationships=stats.relationships_created)
    inspect_graph(tx,*data,True)
    return dict(created)


def run(args):
    check(0<args.batch_size<=1000)
    data=prepare()
    nodes,links,edges=data
    builder=graph()
    try:
        schema(builder)
        with builder.conn_manager.session() as session:
            pending=session.execute_read(inspect_graph,*data,False)
            print('Confirmed test; pending nodes, evidence links, clinical edges:',pending,flush=True)
            if not args.apply:
                return
            first=session.execute_write(apply,data,args.batch_size)
            print(first,flush=True)
            replay=session.execute_write(apply,data,args.batch_size)
            check(not any(replay.values()))
        ret=GraphRetriever(graph_builder=builder)
        hits=[]
        for e in edges:
            label=e['source_label']
            seed=nodes[label][e['source_id']]['name']
            found=ret.retrieve('audit',dict(entities=[dict(type=label,name=seed)],relationships=[e['relationship_type']]))
            check(e['chunk_id'] in {v.chunk_id for v in found})
            hits.append(e['chunk_id'])
        summary=dict(target='confirmed test',nodes={k:len(v) for k,v in nodes.items()},supported_by=len(links),
            mentions=sum(map(len,links.values())),clinical=Counter(e['relationship_type'] for e in edges),
            logical_relationships=len({e['relationship_id'] for e in edges}),created=first,replay=replay,
            retriever_hits=hits,invalid_references=0,duplicates=0,schema_changes=0)
        body=json.dumps(summary,indent=2)
        (meta/'knowledge_graph_manifest.json').write_text(body)
        (ROOT/'results/part1/reports/module_11_knowledge_graph_report.md').write_text('# Module 11 — verified test graph\n\nEight unique ID constraints and lookup indexes verified, seven name indexes online. EvidenceChunk uses document and chunk IDs to reference Supabase. SUPPORTED_BY references mention IDs; accepted edges retain relationship ID, sentence and evidence ID. No rejected assertions loaded. Limited Module 10 coverage: five categories empty. Not clinical validation.\n```json\n'+body+'\n```\n')
    finally:
        builder.conn_manager.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--dry-run',action='store_true')
    mode.add_argument('--apply',action='store_true')
    parser.add_argument('--resume',action='store_true',help='Already enabled: verify and merge')
    parser.add_argument('--batch-size',type=int,default=250)
    try:
        run(parser.parse_args())
    except Exception as exc:
        print('Stopped',type(exc).__name__,getattr(exc,'code',None))
        sys.exit(1)
