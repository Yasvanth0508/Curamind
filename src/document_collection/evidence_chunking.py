"""Module 5: deterministic offline evidence segmentation and lineage."""
import hashlib
import json
import re
import statistics
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
import tokenizers
import yaml

from src.contracts import DocumentMetadata, EvidenceChunk, PreprocessedCorpusBatch, format_chunk_id
from .document_downloader import ROOT, sha, timestamp, write_atomic
from .document_extractor import encoded
from .extraction_contracts import ExtractedDocument
from .text_cleaner import CleaningPipeline, ProcessedDocumentValidator, verify

BASE = ROOT/'data/corpus'
OUT = BASE/'preprocessed'
LOG = BASE/'metadata/chunking_manifest.json'
REPORT = ROOT/'results/part1/reports/module_5_chunking_report.md'
ALLOWED = {'PROCESSED','PROCESSED_WITH_WARNINGS'}
VERSION = '1.0.0'


def settings(**overrides):
    cfg = yaml.safe_load((ROOT/'config/chunking.yaml').read_text())
    cfg.update({k:v for k,v in overrides.items() if v is not None})
    model = yaml.safe_load((ROOT/'config/settings.yaml').read_text(encoding='utf8'))['embedding']['model_name']
    verify(model=='pritamdeka/S-PubMedBert-MS-MARCO','Unexpected model')
    folder = ROOT/'models/huggingface/hub'/('models--'+model.replace('/','--'))/'snapshots'/cfg['revision']
    verify(json.loads((folder/'sentence_bert_config.json').read_bytes())['max_seq_length']==cfg['encoder_limit'],
           'Check model length before segmentation')
    verify(0 < cfg['minimum'] <= cfg['target'] <= cfg['maximum'] and
           0 <= cfg['overlap'] < cfg['target'] <= cfg['encoder_limit'],'Invalid chunk configuration')
    cfg.update(model=model,tokenizer_version=tokenizers.__version__,version=VERSION,
               tokenizer_sha256=sha((folder/'tokenizer.json').read_bytes()))
    return cfg, folder/'tokenizer.json'


def sentences(value):
    start = 0
    for boundary in re.finditer(r'(?<=[.!?])\s+(?=[A-ZÀ-Þ0-9(])',value):
        if re.search(r'\b(?:Dr|Fig|Figs|Prof|vs|al|e\.g|i\.e|[A-Z])\.$',value[:boundary.start()]):
            continue
        yield start,boundary.start()
        start = boundary.end()
    if start<len(value):
        yield start,len(value)


class Chunker:
    def __init__(self, **overrides):
        self.cfg, path = settings(**overrides)
        self.tokenizer = tokenizers.Tokenizer.from_file(str(path))
        self.tokenizer.no_truncation()
        self.tokenizer.no_padding()
        self.limit = min(self.cfg['maximum'],self.cfg['encoder_limit'])

    @lru_cache(maxsize=6000)
    def count(self, value):
        return len(self.tokenizer.encode(value,add_special_tokens=True).ids)

    def units(self, paragraph):
        value = paragraph['text']
        ref = {k:paragraph.get(k) for k in ('location','order','page')}
        if self.count(value)<=self.limit:
            yield value,dict(ref,start=0,end=len(value))
            return
        for left,right in sentences(value):
            segment = value[left:right]
            if self.count(segment)>self.limit:
                self.holds.append(dict(reason='Oversized sentence; no unsafe split',**ref,start=left,end=right))
                yield None,None
            else:
                yield segment,dict(ref,start=left,end=right)

    def suffix(self, previous, following):
        if not previous or not self.cfg['overlap']:
            return []
        candidates = []
        for value,ref in reversed(previous):
            for start,end in reversed(list(sentences(value))):
                candidate = (value[start:end],dict(ref,start=ref['start']+start,end=ref['start']+end,overlap=True))
                parts = [candidate]+candidates
                size = self.count(self.join(parts))-2
                if size>self.cfg['overlap']*1.3 or self.count(self.join(parts+following))>self.limit:
                    return candidates
                if self.join(parts)==self.join(previous):
                    return candidates
                candidates = parts
                if size>=self.cfg['overlap']*0.8:
                    return candidates
        return candidates

    @staticmethod
    def join(parts):
        return '\n\n'.join(value for value,ref in parts)

    def prose(self, paragraphs, context):
        batch = []
        previous = []
        def flush():
            nonlocal batch,previous
            if not batch:
                return
            overlap = self.suffix(previous,batch)
            parts = overlap+batch
            self.emit(self.join(parts),dict(context,spans=[ref for _,ref in parts],
                      overlap_tokens=self.count(self.join(overlap))-2 if overlap else 0))
            previous = batch
            batch = []
        for p in paragraphs:
            for value,ref in self.units(p):
                if value is None:
                    flush()
                    previous = []
                    continue
                candidate = batch+[(value,ref)]
                if batch and (self.count(self.join(candidate))>self.limit or
                              self.count(self.join(batch))>=self.cfg['target']):
                    flush()
                batch.append((value,ref))
        flush()

    def emit(self, value, context):
        value = value.strip()
        if not value:
            return
        count = self.count(value)
        verify(count<=self.limit,'Unsafe evidence length')
        index = len(self.chunks)
        cid = format_chunk_id(self.doc.document_id,index+1)
        flags = []
        if count<self.cfg['minimum']:
            flags.append('SHORT')
        if not context.get('hierarchy') or not context['hierarchy'][-1]:
            flags.append('UNTITLED')
        if context['kind'] in ('body','abstract') and not re.search(r'''[.!?;:)\]”'"»]$''',value):
            flags.append('CHECK_ENDING')
        if re.match(r'(?i)^(?:this|these|such|however|therefore|it|they)\b',value):
            flags.append('CHECK_CONTEXT')
        if re.search(r'(?i)copyright|creative commons|conflict of interest|author contributions|funding statement',value):
            flags.append('CHECK_BOILERPLATE')
        section = ' > '.join(t for t in context['hierarchy'] if t) or context['kind']
        record = EvidenceChunk(**self.doc.model_dump(exclude={'created_at'}),chunk_id=cid,
                               chunk_index=index,content=value,token_count=count,section=section)
        self.chunks.append(record.model_dump(mode='json'))
        self.provenance[cid] = dict(context,flags=flags,content_sha256=sha(value.encode()))

    def table(self,t,context):
        ref = dict(location=t['location'],table_id=t['table_id'],page=t.get('page'))
        def hold(reason):
            self.holds.append(dict(ref,reason=reason))
        if t['table_status']!='NORMALIZED' or not t.get('caption'):
            return hold('Review grid or missing caption')
        rows = t['grids'][0]['rows']
        layout = t.get('grid_source_indices')
        if not layout or len(rows)<2:
            return hold('No verified row index')
        def cell(pos):
            i,j = pos
            return rows[i]['cells'][j]
        header_end = 0
        for row in rows:
            if not all(c['kind']=='th' for c in row['cells']):
                break
            header_end += 1
        if not header_end or header_end==len(rows):
            return hold('Header boundaries uncertain')
        title = '\n'.join(v for v in (t.get('label'),t['caption']) if v)
        notes = '\n'.join(n['text'] for n in t.get('footnotes',[]))
        headers = []
        for column in range(len(layout[0])):
            headings = [cell(line[column])['text'] for line in layout[:header_end]]
            headers.append(' / '.join(dict.fromkeys(h for h in headings if h)))
        if any(not h for h in headers[1:]) or len(headers)<2:
            return hold('Missing column heading')
        prefix = title+'\n'+' | '.join(headers)
        groups = []
        group = []
        def render(lines):
            return '\n'.join([prefix]+[text for number,text in lines]+([notes] if notes else []))
        for i,line in enumerate(layout[header_end:],header_end):
            if any(pos[0]!=i for pos in line) or len({tuple(pos) for pos in line})!=len(line):
                return hold('Merged data rows require contextual review')
            values = [cell(pos)['text'] for pos in line]
            if not values[0] or not any(values[1:]) or any('|' in v or '\n' in v for v in values):
                return hold('Unclear row context')
            entry = (i,' | '.join(values))
            if self.count(render([entry]))>self.limit:
                return hold('Header, row and notes exceed safe limit')
            if group and self.count(render(group+[entry]))>self.limit:
                groups.append(group)
                group = []
            group.append(entry)
        groups.append(group)
        for group in groups:
            self.emit(render(group),dict(context,**ref,kind='table',rows=[i for i,_ in group],
                                         header_rows=list(range(header_end)),overlap_tokens=0))

    def registry(self, record):
        protocol = record['protocolSection']
        for module, fields in protocol.items():
            if not isinstance(fields,dict):
                continue
            for key,value in fields.items():
                entries = value if isinstance(value,list) else [value]
                for index,item in enumerate(entries):
                    if item is None or item=='':
                        continue
                    location = f'/protocolSection/{module}/{key}'
                    if isinstance(value,list):
                        location += f'/{index}'
                    text = item if isinstance(item,str) else json.dumps(item,ensure_ascii=False)
                    ctx = dict(kind='registry',location=location,hierarchy=[module,key])
                    if not isinstance(item,str) and self.count(text)>self.limit:
                        self.holds.append(dict(ctx,reason='Large structured field'))
                    else:
                        self.prose([dict(text=text,location=location,order=1)],ctx)
        for key,value in record.get('resultsSection',{}).items():
            text = json.dumps(value,ensure_ascii=False)
            ctx = dict(kind='registry',location='/resultsSection/'+key,hierarchy=['resultsSection',key])
            if self.count(text)>self.limit:
                self.holds.append(dict(ctx,reason='Structured results need review'))
            else:
                self.emit(text,ctx)

    def build(self,source):
        self.doc = DocumentMetadata.model_validate(source['document_metadata'])
        self.holds = []
        self.chunks = []
        self.provenance = {}
        if source.get('registry'):
            self.registry(source['registry'])
        else:
            self.article(source)
        verify(self.chunks,'No eligible content')
        return self.chunks,self.provenance,self.holds

    def article(self,source):
        for item in source['abstract']:
            loc = item['location']
            if item.get('attributes',{}).get('abstract-type') in ('graphical','toc'):
                self.holds.append(dict(location=loc,reason='Graphical or TOC abstract'))
                continue
            # Use retained structure to avoid fused heading/paragraph boundaries.
            node = ET.fromstring(item['markup'])
            groups = node.findall('sec')
            for index,part in enumerate(groups or [node],1):
                path = loc+(f'/sec[{index}]' if groups else '')
                heading = part.findtext('title')
                paragraphs = [dict(location=f'{path}/p[{i}]',order=i,text=''.join(p.itertext()))
                              for i,p in enumerate(part.findall('p'),1) if ''.join(p.itertext()).strip()]
                if not paragraphs:
                    self.holds.append(dict(location=path,reason='Abstract layout requires review'))
                self.prose(paragraphs,dict(kind='abstract',hierarchy=['Abstract']+([heading] if heading else []),location=path))
        hierarchy = {}
        events = []
        for s in source['sections']:
            sid = s['section_id']
            hierarchy[sid] = hierarchy.get(s['parent_id'],[])+[s['title']]
            for p in s['paragraphs']:
                events.append((p['order'],sid,p))
        import itertools
        for sid,items in itertools.groupby(sorted(events,key=lambda e:e[0]),key=lambda e:e[1]):
            self.prose([e[2] for e in items],dict(kind='body',location=sid,hierarchy=hierarchy[sid]))
        for t in source['tables']:
            self.table(t,dict(hierarchy=hierarchy.get(t.get('section_id'),[])+[t.get('label') or 'Table'],
                              section_id=t.get('section_id')))


def validate(documents,chunks,refs,engine):
    batch = PreprocessedCorpusBatch(documents=documents,chunks=chunks)
    parents = {d.document_id:d for d in batch.documents}
    counts = Counter()
    seen = set()
    verify(len(parents)==len(documents),'Duplicate parent')
    for c in batch.chunks:
        key = c.document_id
        verify(c.chunk_id not in seen and c.chunk_index==counts[key],'Duplicate or unordered ID')
        seen.add(c.chunk_id)
        counts[key]+=1
        verify(c.chunk_id==format_chunk_id(key,counts[key]),'Unexpected ID')
        verify(c.token_count==engine.count(c.content)<=engine.limit,'Invalid count')
        verify(c.section and refs[c.chunk_id]['content_sha256']==sha(c.content.encode()),'Missing provenance')
        for name in ('doi','title','source','document_type','publication_year','source_url'):
            verify(getattr(c,name)==getattr(parents[key],name),'Metadata drift')
    verify(set(counts)==set(parents) and set(refs)==seen,'Coverage mismatch')
    return counts


def run(ids=None,force=False,dry=False,**overrides):
    engine = Chunker(**overrides)
    job = CleaningPipeline()
    eligible = {k:s for k,s in job.states.items() if s['processing_status'] in ALLOWED}
    selected = set(ids or eligible)
    verify(selected and selected<=eligible.keys(),'Unknown or ineligible source')
    verify(not force or ids,'Reprocess requires specific IDs')
    paths = [OUT/name for name in ('documents.json','chunks.jsonl','chunk_metadata.json','chunking_summary.json')]
    docs = {}
    grouped = defaultdict(list)
    refs = {}
    states = {}
    if LOG.exists() and not dry:
        previous = json.loads(LOG.read_bytes())
        verify(previous['configuration']==engine.cfg,'Configuration changed; use a fresh output snapshot')
        for path in paths:
            verify(sha(path.read_bytes())==previous['files'][path.name],'Output changed outside pipeline')
        states = {s['document_id']:s for s in previous['records']}
        verify(states.keys()<=eligible.keys(),'Ineligible previous record')
        docs = {row['document_id']:row for row in json.loads(paths[0].read_bytes())}
        for line in paths[1].read_bytes().splitlines():
            chunk = json.loads(line)
            grouped[chunk['document_id']].append(chunk)
        refs = json.loads(paths[2].read_bytes())
        validate(list(docs.values()),[c for group in grouped.values() for c in group],refs,engine)
        verify(all(state['processed_sha256']==eligible[k]['output_sha256'] for k,state in states.items()),'Input version changed')
    elif not dry:
        verify(not any(p.exists() for p in paths+[REPORT]),'Unverified pre-existing outputs')
    skipped = 0
    for key in sorted(selected):
        state = eligible[key]
        verify(state['validation_status']=='PASSED','Upstream validation failed')
        source = job.read(key)
        raw = (ROOT/state['processed_output_path']).read_bytes()
        verify(sha(raw)==state['output_sha256'],'Processed input changed')
        doc = json.loads(raw)
        verify(doc['processing_status']==state['processing_status'],'Status mismatch')
        ExtractedDocument.model_validate(doc)
        ProcessedDocumentValidator.validate(source,doc)
        if dry:
            continue
        if key in states and not force:
            skipped+=1
            continue
        chunks,metadata,holds = engine.build(doc)
        verify(engine.doc.document_id==key,'Wrong parent')
        if key in states:
            verify(chunks==grouped[key],'Determinism check failed')
            for c in grouped[key]:
                refs.pop(c['chunk_id'])
        docs[key] = engine.doc.model_dump(mode='json')
        grouped[key] = chunks
        refs.update(metadata)
        states[key] = dict(document_id=key,category=state['category'],processed_input_path=state['processed_output_path'],
                           processed_sha256=state['output_sha256'],original_sha256=doc['original_sha256'],
                           original_file_path=doc['original_file_path'],identifiers=doc['source_identifiers'],
                           subtype=doc['collection']['subtype'],chunk_count=len(chunks),
                           chunk_ids=[c['chunk_id'] for c in chunks],holds=holds,chunking_timestamp=timestamp(),
                           upstream_warnings=state['warning_count'],validation_status='PASSED',
                           configuration_reference='configuration')
    if dry:
        return dict(eligible=len(selected),configuration=engine.cfg)
    if skipped==len(selected):
        return dict(skipped=skipped)
    documents = [docs[k] for k in sorted(docs)]
    chunks = [c for k in sorted(grouped) for c in grouped[k]]
    refs = {c['chunk_id']:refs[c['chunk_id']] for c in chunks}
    counts = validate(documents,chunks,refs,engine)
    duplicates = Counter(c['content'] for c in chunks)
    for c in chunks:
        flags = refs[c['chunk_id']]['flags']
        if re.search(r'(?i)funding|conflicts? of interest|supplementary information|author contributions|acknowledg',c['section']):
            if 'CHECK_BOILERPLATE' not in flags:
                flags.append('CHECK_BOILERPLATE')
        if duplicates[c['content']]>1 and 'DUPLICATE' not in flags:
            flags.append('DUPLICATE')
    categories = Counter()
    for key,state in states.items():
        warnings = Counter(f for cid in state['chunk_ids'] for f in refs[cid]['flags'])
        state['warnings'] = dict(warnings)
        state['status'] = 'CHUNKED_WITH_WARNINGS' if warnings or state['holds'] or state['upstream_warnings'] else 'CHUNKED'
        categories[state['category']]+=counts[key]
    sizes = [c['token_count'] for c in chunks]
    overlaps = [r['overlap_tokens'] for r in refs.values() if r.get('overlap_tokens')]
    review = [k for k,v in refs.items() if v['flags']]
    holds = [h for s in states.values() for h in s['holds']]
    summary = dict(documents=len(docs),chunks=len(chunks),by_document=counts,by_category=categories,
                   average=round(statistics.mean(sizes),2),minimum=min(sizes),maximum=max(sizes),
                   overlaps=len(overlaps),mean_overlap=round(statistics.mean(overlaps),2) if overlaps else 0,
                   review_count=len(review),review_ids=review,configuration=engine.cfg,
                   holds=Counter(h['reason'] for h in holds),kinds=Counter(r['kind'] for r in refs.values()),
                   flags=Counter(f for r in refs.values() for f in r['flags']),
                   excluded=job.excluded+sorted(job.states.keys()-eligible.keys()),pending=sorted(eligible.keys()-states.keys()))
    payloads = [encoded(documents),b''.join(json.dumps(c,ensure_ascii=False).encode()+b'\n' for c in chunks),
                encoded(refs),encoded(summary)]
    log = dict(configuration=engine.cfg,records=[states[k] for k in sorted(states)],
               files={p.name:sha(data) for p,data in zip(paths,payloads)})
    lines = ['# Module 5 — evidence chunking','',f'Eligible: {len(eligible)}. Validated: {len(states)}. Failed: 0.',
             'Source selection: Option B. No registry documents. Excluded upstream IDs are not chunked.',
             'Shared EvidenceChunk IDs validated against DocumentMetadata and PreprocessedCorpusBatch, including parent, ordinal, metadata, content digest and untruncated WordPiece counts.',
             'The configured 450 ceiling does not override the 350 encoder limit including special tokens. Overlaps use complete trailing sentences only.',
             'Short evidence is retained for review. Inspect flagged IDs in the provenance map. Check held spans and tables in the manifest against the linked processed document; they are not emitted.',
             'Use only the primary article, not duplicate translations, peer reviews, references or other ancillary material. No clinical validation or ingestion is implied.',
             '', '```json',json.dumps({k:v for k,v in summary.items() if k!='review_ids'},indent=2),'```',
             '', '| Document | Chunks | Flagged | Held | Status |','|---|---:|---:|---:|---|']
    for s in log['records']:
        flagged = sum(bool(refs[k]['flags']) for k in s['chunk_ids'])
        lines.append(f"| {s['document_id']} | {s['chunk_count']} | {flagged} | {len(s['holds'])} | {s['status']} |")
    lines.extend(['','INCOMPLETE' if summary['pending'] else 'MODULE 5 PASSED WITH WARNINGS' if review or holds or summary['excluded'] else 'MODULE 5 PASSED',''])
    for path,data in zip(paths,payloads):
        write_atomic(path,data,replace=path.exists())
    write_atomic(LOG,encoded(log),replace=LOG.exists())
    write_atomic(REPORT,'\n'.join(lines).encode(),replace=REPORT.exists())
    return {k:v for k,v in summary.items() if k not in ('review_ids','by_document','configuration')}
