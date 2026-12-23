from pathlib import Path
import sys,json,hashlib
from collections import Counter,defaultdict
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.knowledge_base.entity_extractor import RuleBasedEntityExtractor,generate_entity_id,MedicalEntityType,ALIASES,normalized
from src.contracts import GraphEntityNode,EvidenceChunk
base=ROOT/'data/corpus'
meta=base/'metadata'
def load(path):
    return json.loads(path.read_bytes())
def lines(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]
def check(ok):
    if not ok:
        raise ValueError('Provenance check failed')

def inputs():
    folder=base/load(meta/'active_corpus.json')['directory']
    path=folder/'chunks.jsonl'
    m=load(meta/'entity_extraction_manifest.json')
    check(hashlib.sha256(path.read_bytes()).hexdigest()==m['summary']['sha256']==load(meta/'bm25_manifest.json')['sha256'])
    chunks=[EvidenceChunk.model_validate(v) for v in lines(path)]
    byid={c.chunk_id:c for c in chunks}
    check(len(chunks)==len(byid)==m['summary']['chunks'])
    registry={}
    for row in lines(base/'extracted_entities/entities.jsonl'):
        e=GraphEntityNode.model_validate(row)
        check(e.entity_id==generate_entity_id(MedicalEntityType(e.label),e.name) and e.entity_id not in registry)
        registry[e.entity_id]=e
    groups=defaultdict(list)
    seen=set()
    for r in lines(base/'extracted_entities/entity_mentions.jsonl'):
        e=registry[r['entity_id']]
        c=byid[r['chunk_id']]
        a,b=r['start'],r['end']
        check((e.label,e.name)==(r['label'],r['name'])==ALIASES[normalized(r['original_text'])])
        check(c.document_id==r['document_id'] and c.content[a:b]==r['original_text'])
        check(0<=r['context_start']<=a<b<=r['context_end']<=len(c.content) and c.content[r['context_start']:r['context_end']]==r['context'])
        check(r['mention_id']==f'{c.chunk_id}:{a}:{b}' and r['mention_id'] not in seen)
        seen.add(r['mention_id'])
        groups[c.chunk_id].append(r)
    check({k:len(groups[k]) for k in byid}==m['counts'] and len(seen)==m['summary']['mentions'])
    return chunks,groups

from src.knowledge_base.relationship_extractor import DependencyRelationshipExtractor, ExtractedRelationship, ALLOWED_RELATIONSHIP_ENDPOINTS


def run():
    chunks,groups=inputs()
    nlp=RuleBasedEntityExtractor(use_scispacy=True)._load_scispacy()
    extractor=DependencyRelationshipExtractor()
    audit=[]
    accepted=[]
    seen=set()
    duplicates=0
    polarity=defaultdict(set)
    for c,doc in zip(chunks,nlp.pipe((c.content for c in chunks),batch_size=16),strict=True):
        for row in extractor.candidates(c,groups[c.chunk_id],doc):
            check(c.content[row['sentence_start']:row['sentence_end']]==row['supporting_sentence'])
            if row['syntax']:
                polarity[row['relationship_id']].add(row['negated'])
            if not row['rejection']:
                item=ExtractedRelationship.model_validate({k:row[k] for k in ExtractedRelationship.model_fields if k in row})
                key=(row['relationship_id'],c.document_id,row['supporting_sentence'],row['syntax']['predicate_start']-row['sentence_start'])
                if key in seen:
                    row['rejection']='duplicate'
                    duplicates+=1
                else:
                    seen.add(key)
                    accepted.append(item.model_dump(mode='json'))
            audit.append(row)
    counts=Counter(r['relationship_type'] for r in accepted)
    summary=dict(chunks=len(chunks),model=nlp.meta['name'],version=nlp.meta['version'],candidates=len(audit),
        validated=len(accepted),unique_edges=len({r['relationship_id'] for r in audit if not r['rejection']}),
        by_category={k.value:counts[k.value] for k in ALLOWED_RELATIONSHIP_ENDPOINTS},
        rejected=Counter(r['rejection'] for r in audit if r['rejection']),duplicates=duplicates,
        flags={k:sum(r[k] for r in audit if r['syntax']) for k in ('negated','uncertain','historical','conditional','family_history')},
        polarity_conflicts=[k for k,v in polarity.items() if len(v)>1])
    folder=base/'extracted_relationships'
    folder.mkdir(exist_ok=True)
    for name,rows in [('relationships',accepted),('relationship_evidence',audit)]:
        (folder/(name+'.jsonl')).write_bytes(b''.join(json.dumps(r,ensure_ascii=False).encode()+b'\n' for r in rows))
    (meta/'relationship_extraction_manifest.json').write_text(json.dumps(summary,indent=2))
    print(summary)


if __name__=='__main__':
    run()
