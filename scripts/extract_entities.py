import hashlib
import sys
import json
from collections import Counter
from importlib.metadata import version
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.contracts import GraphEntityNode,PreprocessedCorpusBatch
from src.knowledge_base.entity_extractor import RuleBasedEntityExtractor,mentions


def load(p):
    return json.loads(p.read_bytes())


def require(condition):
    if not condition:
        raise ValueError('Corpus or provenance integrity failure')


def run():
    base = ROOT/'data/corpus'
    meta = base/'metadata'
    folder = base/load(meta/'active_corpus.json')['directory']
    source = (folder/'chunks.jsonl').read_bytes()
    bm = load(meta/'bm25_manifest.json')
    require(hashlib.sha256(source).hexdigest()==bm['sha256'])
    batch = PreprocessedCorpusBatch(documents=load(folder/'documents.json'),chunks=[json.loads(line) for line in source.splitlines()])
    ids = [c.chunk_id for c in batch.chunks]
    require(len(set(ids))==len(ids)==bm['indexed'] and ids==load(ROOT/'storage/bm25/chunk_mapping.json')['index_to_chunk_id'])
    nlp = RuleBasedEntityExtractor(use_scispacy=True)._load_scispacy()
    require('ner' in nlp.pipe_names)
    registry = {}
    rows = []
    counts = {}
    unmapped = detected = 0
    for chunk,doc in zip(batch.chunks,nlp.pipe((c.content for c in batch.chunks),batch_size=16),strict=True):
        found,unknown = mentions(chunk,doc)
        unmapped += unknown
        detected += len(doc.ents)
        counts[chunk.chunk_id] = len(found)
        for m in found:
            node = GraphEntityNode.model_validate({k:m[k] for k in ('entity_id','name','label')}).model_dump(mode='json')
            require(registry.setdefault(m['entity_id'],node)==node)
            require(chunk.content[m['start']:m['end']]==m['original_text'] and m['chunk_id']==chunk.chunk_id and m['document_id']==chunk.document_id)
            require(chunk.content[m['context_start']:m['context_end']]==m['context'])
            rows.append(m)
    require(len({m['mention_id'] for m in rows})==len(rows))
    stats = dict(model=nlp.meta['name'],version=nlp.meta['version'],spacy=version('spacy'),scispacy=version('scispacy'),
        chunks=len(ids),failed=0,skipped=0,no_mentions=sum(not n for n in counts.values()),entities=len(registry),mentions=len(rows),
        categories=Counter(v['label'] for v in registry.values()),mention_categories=Counter(v['label'] for v in rows),
        methods=Counter(v['source_method'] for v in rows),raw_ner_spans=detected,unmapped_raw_spans=unmapped,
        flags={k:sum(m[k] for m in rows) for k in ('negated','uncertain','conditional','family_history','historical','explicit_confirmation','alias')},
        verified_offsets=len(rows),sha256=bm['sha256'])
    target = base/'extracted_entities'
    target.mkdir(exist_ok=True)
    for name,items in [('entities',registry.values()),('entity_mentions',rows)]:
        (target/(name+'.jsonl')).write_bytes(b''.join(json.dumps(m,ensure_ascii=False).encode()+b'\n' for m in items))
    (meta/'entity_extraction_manifest.json').write_text(json.dumps(dict(summary=stats,counts=counts),indent=2))
    (ROOT/'results/part1/reports/module_9_entity_extraction_report.md').write_text('# Module 9 — biomedical mentions\n\nOfficial en_core_sci_sm doc.ents with explicit CAD alias classification and supplementary longest-span rules. Unmapped raw spans excluded; some contain shorter classified mentions. One registry node per category and canonical name; distinct chunk offsets retained. Context flags overlap and are heuristic, especially in lists, ambiguous abbreviations and tables. Not patient diagnoses or validated clinical assertions.\n```json\n'+json.dumps(stats,indent=2)+'\n```\n',encoding='utf8')
    print(len(rows))


if __name__=='__main__':
    run()
