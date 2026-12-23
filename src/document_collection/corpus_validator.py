"""Offline quality gate. Read original artifacts only; never invoke generation."""
import json
import re
import statistics
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urlsplit
from pydantic import ValidationError
from src.contracts import DocumentMetadata, EvidenceChunk, PreprocessedCorpusBatch, format_chunk_id
from .evidence_chunking import Chunker, ROOT, sha
from .extraction_contracts import ExtractedDocument
from .text_cleaner import ClinicalTextCleaner, ProcessedDocumentValidator

TARGET = {'Guidelines and consensus':2, 'Systematic reviews':6, 'RCT publications':10,
          'Observational research':6, 'ClinicalTrials.gov records':6}
TYPES = dict(zip(TARGET, ['Clinical Guideline','Systematic Review','RCT','Original Research','Clinical Trial']))
FIELDS = ('title','doi','publication_year','document_type','source','source_url')


class StopStage(Exception):
    pass


class Audit:
    def __init__(self, root=ROOT):
        self.root = Path(root)
        self.findings = []
        self.inputs = {}
        self.stats = {}
        self.trace = {}
        self.invalid = set()
        self.sizes = []
        self.engine = Chunker()

    def issue(self, code, location, detail='', severity='ERROR'):
        self.findings.append(dict(severity=severity, code=code, location=location, detail=detail))

    def warn(self, code, location, detail=''):
        self.issue(code, location, detail, 'WARNING')

    def check(self, condition, code, where, detail=''):
        if not condition:
            self.issue(code, where, detail)

    def read(self, path, expected=None, binary=False):
        path = Path(path).as_posix()
        file = (self.root/path).resolve()
        if not file.is_relative_to(self.root.resolve()/'data/corpus') or not file.is_file():
            self.issue('MISSING_OR_UNSAFE',path)
            raise StopStage
        data = file.read_bytes()
        self.inputs[path] = sha(data)
        if expected and expected != self.inputs[path]:
            self.issue('CHECKSUM',path,dict(expected=expected,actual=self.inputs[path],bytes=len(data)))
            raise StopStage
        if binary:
            return data
        try:
            return json.loads(data)
        except ValueError:
            self.issue('INVALID_JSON',path)
            raise StopStage

    def index(self, rows, name):
        result = {}
        for i,row in enumerate(rows):
            key = row['document_id']
            if key in result:
                self.issue('DUPLICATE_DOCUMENT_ID',f'{name}[{i}]',key)
            result[key] = row
        return result

    def same_ids(self, expected, actual, stage):
        for key in sorted(set(expected)^set(actual)):
            self.issue('MISSING_ENTRY' if key not in actual else 'UNEXPECTED_ENTRY',stage,key)

    def model(self, cls, row, where):
        try:
            return cls.model_validate(row)
        except ValidationError as exc:
            self.issue(cls.__name__,where,[(e['loc'],e['type']) for e in exc.errors()])

    def duplicates(self, rows, fields, code):
        affected = set()
        for field in fields:
            groups = defaultdict(list)
            for key,row in rows.items():
                value = str(row.get(field) or '').strip().casefold()
                if field in ('title','content'):
                    value = ' '.join(value.split())
                if value:
                    groups[value].append(key)
            for ids in groups.values():
                if len(ids)>1:
                    self.warn(code,field,ids)
                    affected.update(ids)
        return len(affected)

    def chunk(self, row, docs, ordinal, line):
        where = f'chunks.jsonl:{line}'
        start = len(self.findings)
        key = row.get('document_id')
        self.check(key in docs,'ORPHAN',where,key)
        c = self.model(EvidenceChunk,row,where)
        if c:
            self.check(c.chunk_index==ordinal and c.chunk_id==format_chunk_id(key,ordinal+1),
                       'SEQUENCE',where,c.chunk_id)
            self.check(bool((c.section or '').strip()),'NO_SECTION',where)
            size = self.engine.count(row.get('content',c.content))
            self.sizes.append(size)
            self.check(size==c.token_count and size<=self.engine.limit,'TOKEN_COUNT',where,size)
            if size<self.engine.cfg['minimum']:
                self.warn('SHORT',c.chunk_id,size)
            if key in docs:
                for field in FIELDS:
                    self.check(getattr(c,field)==docs[key].get(field),'PARENT_METADATA',where,field)
        if any(f['severity']=='ERROR' for f in self.findings[start:]):
            self.invalid.add(line)

    def inspect_chunks(self, docs, chunks, refs):
        if not docs or not chunks:
            self.issue('EMPTY_CORPUS','preprocessed')
        seen = {}
        groups = defaultdict(list)
        for line,row in enumerate(chunks,1):
            key = row.get('document_id')
            cid = row.get('chunk_id')
            self.chunk(row,docs,len(groups[key]),line)
            if cid in seen:
                self.issue('DUPLICATE_CHUNK_ID',f'chunks.jsonl:{line}',cid)
                self.invalid.update([line,seen[cid]])
            seen[cid] = line
            groups[key].append(row)
            if cid not in refs or refs[cid].get('content_sha256')!=sha(str(row.get('content','')).encode()):
                self.issue('CHUNK_HASH_OR_REFERENCE',f'chunks.jsonl:{line}',cid)
                self.invalid.add(line)
        self.same_ids(docs,groups,'chunk parents')
        self.same_ids(seen,refs,'chunk_metadata')
        self.model(PreprocessedCorpusBatch,dict(documents=list(docs.values()),chunks=chunks),'batch')
        self.stats['duplicate_chunks'] = self.duplicates({r['chunk_id']:r for r in chunks},['content'],'REPEATED_CONTENT')
        return groups

    def coverage(self, doc, chunks, refs, state):
        key = doc['document_id']
        sources = {}
        hierarchy = {}
        spans = defaultdict(list)
        tables = {t['table_id']:t for t in doc['tables']}
        covered = defaultdict(list)
        held = set()
        for h in state['holds']:
            self.warn('HELD',key,h)
            held.add(h.get('table_id'))
        for s in doc['sections']:
            sid = s['section_id']
            hierarchy[sid] = hierarchy.get(s['parent_id'],[])+[s['title']]
            for p in s['paragraphs']:
                sources[p['location']] = (p['text'],sid,p['order'],p.get('page'))
        for a in doc['abstract']:
            node = ET.fromstring(a['markup'])
            for i,part in enumerate(node.findall('sec') or [node],1):
                loc = a['location']+(f'/sec[{i}]' if part is not node else '')
                for j,p in enumerate(part.findall('p'),1):
                    sources[f'{loc}/p[{j}]'] = (''.join(p.itertext()),loc,j,None)
        previous = None
        last_order = -1
        for row in chunks:
            cid = row['chunk_id']
            r = refs[cid]
            text = row['content']
            kind = r['kind']
            heading = ' > '.join(v for v in r['hierarchy'] if v) or kind
            if not str(r['hierarchy'][-1] or '').strip() and 'UNTITLED' not in r['flags']:
                self.warn('CONTENT_BLANK_HEADING',cid)
            self.check(row['section']==heading.strip(),'SECTION',cid)
            for flag in r['flags']:
                if flag not in ('SHORT','DUPLICATE'):
                    self.warn('CONTENT_'+flag,cid)
            if kind=='table':
                t = tables[r['table_id']]
                self.check(t['location']==r['location'] and t['section_id']==r['section_id'] and
                           t['caption'] in text and t['table_status']=='NORMALIZED','TABLE_CONTEXT',cid)
                grid = t['grids'][0]['rows']
                for n in r['header_rows']+r['rows']:
                    values = [c['text'] for c in grid[n]['cells']]
                    if n in r['rows']:
                        self.check(' | '.join(values).rstrip() in text.splitlines() or ' | '.join(values) in text,'TABLE_ROW',cid,n)
                        covered[t['table_id']].append(n)
                    else:
                        self.check(all(v in text for v in values),'TABLE_HEADER',cid,n)
                self.check(all(note['text'] in text for note in t['footnotes']),'TABLE_NOTE',cid)
            elif kind=='registry':
                value = doc['registry']
                for part in r['location'].strip('/').split('/'):
                    value = value[int(part)] if isinstance(value,list) else value[part]
                original = value if isinstance(value,str) else json.dumps(value,ensure_ascii=False)
                self.check(' '.join(text.split()) in ' '.join(original.split()),'REGISTRY_CONTEXT',cid)
            elif kind in ('body','abstract'):
                parts = []
                overlap = []
                for span in r['spans']:
                    loc = span['location']
                    source,sid,order,page = sources[loc]
                    left,right = span['start'],span['end']
                    self.check(sid==r['location'] and order==span['order'] and page==span['page'] and
                               0<=left<right<=len(source),'SPAN',cid,loc)
                    parts.append(source[left:right])
                    if span.get('overlap'):
                        overlap.append(parts[-1])
                    else:
                        spans[loc].append((left,right))
                        if kind=='body':
                            self.check(order>=last_order and hierarchy[sid]==r['hierarchy'],'BODY_ORDER',cid)
                            last_order = order
                self.check('\n\n'.join(parts).strip()==text,'SOURCE_TEXT',cid)
                suffix = '\n\n'.join(overlap)
                size = self.engine.count(suffix)-2 if suffix else 0
                self.check(size==r['overlap_tokens'] and size<=self.engine.cfg['overlap']*1.3,'OVERLAP_SIZE',cid)
                if suffix:
                    self.check(previous and previous['section']==row['section'] and
                               refs[previous['chunk_id']]['location']==r['location'] and
                               ' '.join(previous['content'].split()).endswith(' '.join(suffix.split())),
                               'OVERLAP_CONTEXT',cid)
            else:
                self.issue('UNKNOWN_KIND',cid)
            previous = row
        for loc,(value,*_) in sources.items():
            end = 0
            for start,finish in spans[loc]:
                self.check(start>=end and not value[end:start].strip(),'PARAGRAPH_GAP_OR_REPEAT',key,loc)
                end = finish
            if value[end:].strip():
                self.warn('CONTENT_UNCOVERED',key,loc)
        for tid,t in tables.items():
            if tid not in held:
                rows = t['grids'][0]['rows']
                start = next((i for i,row in enumerate(rows) if any(c['kind']!='th' for c in row['cells'])),len(rows))
                self.check(covered[tid]==list(range(start,len(rows))) and bool(covered[tid]),'TABLE_COVERAGE',key,tid)
        if doc['figures']:
            self.issue('FIGURES_OUTSIDE_SCOPE',key,len(doc['figures']),'INFO')

    def inspect(self):
        meta = 'data/corpus/metadata/'
        out = 'data/corpus/preprocessed/'
        def manifest(stage):
            return self.read(meta+stage+'_manifest.json')
        original = manifest('document')
        dl,ex,pr,ch = [manifest(stage) for stage in ('download','extraction','processing','chunking')]
        selected = self.read(meta+'document_manifest.option_b.json',dl['selection_sha256'])
        self.stats['original_selection'] = Counter(r['record_status'] for r in original)
        self.stats['active_selection'] = Counter(r['record_status'] for r in selected)
        self.check(ex['selection_sha256']==dl['selection_sha256'],'SNAPSHOT','selection')
        for name,expected in [('download',ex['download_manifest_sha256']),('extraction',pr['extraction_sha256'])]:
            self.check(expected==self.inputs[meta+name+'_manifest.json'],'SNAPSHOT',name)
        self.index(selected,'selection')
        approved = {s['document_id']:s for s in selected if s['record_status']=='APPROVED'}
        down,ext,proc,states = [self.index(m['records'],name) for m,name in
                               [(dl,'download'),(ex,'extraction'),(pr,'processing'),(ch,'chunking')]]
        self.same_ids(approved,down,'download')
        self.same_ids([k for k,v in down.items() if v['status']=='DOWNLOADED'],ext,'extraction')
        ok = {k for k,v in ext.items() if v['extraction_status'] in ('EXTRACTED','PARTIALLY_EXTRACTED')}
        self.same_ids(set(ext)-ok,pr['excluded'],'exclusions')
        self.same_ids(ok,proc,'processing')
        ready = {k for k,v in proc.items() if v['processing_status'] in ('PROCESSED','PROCESSED_WITH_WARNINGS')}
        self.same_ids(ready,states,'chunking')
        self.stats.update(approved=len(approved),processed=len(ready),failed_or_skipped=len(set(approved)-ready),
                          licences=Counter(s['license_name'] for s in approved.values()),
                          duplicate_documents=self.duplicates(approved,['doi','pmid','pmcid','nct_id','title'],'DUPLICATE_SOURCE'))
        trials = {k:dict(trial=v.get('associated_trial_id') or v.get('nct_id')) for k,v in approved.items()}
        self.duplicates(trials,['trial'],'LINKED_TRIAL')
        supplement = meta+'attribution_supplement.json'
        credits = self.read(supplement) if (self.root/supplement).exists() else {}
        valid = set()
        for key,s in approved.items():
            d = down.get(key,{})
            e = ext.get(key,{})
            self.trace[key] = [d.get('status'),e.get('extraction_status'),proc.get(key,{}).get('processing_status'),
                               states.get(key,{}).get('status')]
            self.model(DocumentMetadata,{f:s.get(f) for f in ('document_id',*FIELDS)},key)
            self.check(TYPES.get(s['category'])==s['document_type'],'CLASSIFICATION',key)
            self.check(bool(urlsplit(s['source_url']).hostname),'URL',key)
            if not s.get('doi') and not s.get('nct_id'):
                self.warn('OPTIONAL_DOI',key)
            elif s.get('doi'):
                self.check(re.fullmatch(r'10\.\d{4,9}/\S+',s['doi']),'DOI',key)
            self.check(s['original_selection_sha256']==self.inputs[meta+'document_manifest.json'],'LINEAGE',key)
            for field in ('license_verified','academic_processing_allowed','automated_retrieval_allowed','download_authorized'):
                self.check(s.get(field) is True,'LICENCE_BLOCK',key,field)
            for field in ('license_name','license_url','license_verified_date'):
                self.check(bool(s.get(field)),'LICENCE_MISSING',key,field)
            if s.get('attribution_required') and not s.get('attribution'):
                credit = credits.get(key,{})
                if not credit:
                    self.warn('LICENCE_ATTRIBUTION',key,'Missing attribution')
                else:
                    for field in ('title','authors','source','doi','source_url','license_name','license_url','restrictions'):
                        self.check(credit.get(field) and credit[field]==s[field],'LICENCE_CREDIT',key,field)
                    self.check(credit.get('changes') and credit.get('year')==s['publication_year'],'LICENCE_CREDIT',key)
                    self.issue('SUPPLEMENTAL_CREDIT',key,'Validated','INFO')
            if d.get('status')!='DOWNLOADED':
                self.warn('UNAVAILABLE',key,d.get('status'))
                continue
            for field in ('title','source_url','pmid','pmcid','doi','nct_id','category','original_format','license_name','license_url'):
                self.check(s.get(field)==d.get(field),'DOWNLOAD_METADATA',key,field)
            path = d['saved_path']
            self.check(Path(path).name==d['saved_filename']==key+'.'+d['original_format'],'FILENAME',key,path)
            self.check(e.get('original_file_path')==path and e.get('original_sha256')==d['sha256'],'RAW_REFERENCE',key)
            try:
                raw = self.read(path,d['sha256'],True)
            except StopStage:
                if self.findings[-1]['code']=='CHECKSUM':
                    self.findings[-1]['detail']['expected_bytes'] = d['size_bytes']
                continue
            self.check(len(raw)==d['size_bytes'],'RAW_SIZE',path,d['size_bytes'])
            if key not in ready:
                self.warn('EXCLUDED',key,self.trace[key])
            else:
                valid.add(key)
        self.check(self.engine.cfg==ch['configuration'],'TOKENIZER_CONFIG','chunking')
        def artifact(name):
            return self.read(out+name,ch['files'][name],name.endswith('.jsonl'))
        docs = self.index(artifact('documents.json'),'documents')
        self.same_ids(ready,docs,'documents')
        refs = artifact('chunk_metadata.json')
        summary = artifact('chunking_summary.json')
        chunks = []
        for i,line in enumerate(artifact('chunks.jsonl').splitlines(),1):
            try:
                chunks.append(json.loads(line))
            except ValueError:
                self.issue('INVALID_JSONL',f'chunks.jsonl:{i}')
                raise StopStage
        for k,doc in docs.items():
            self.model(DocumentMetadata,doc,k)
        groups = self.inspect_chunks(docs,chunks,refs)
        nonclinical = {}
        for c in chunks:
            cid = c['chunk_id']
            if c['content'] in ('The authors declare no conflicts of interest.',
                                 'Below is the link to the electronic supplementary material.'):
                nonclinical[cid] = 'Disclosure or supplementary link'
            elif c['content'].startswith('See the editorial comment for this article'):
                nonclinical[cid] = 'Editorial pointer'
            elif c['document_id']=='CAD_DOC_101' and c['chunk_index']<9 and c['section']=='body' and all(
                    '/list[1]/list-item' in span['location'] for span in refs[cid]['spans']):
                nonclinical[cid] = 'Table of contents'
        self.stats['exclude_from_clinical_retrieval'] = nonclinical
        self.stats.update(documents=len(docs),chunks=len(chunks),invalid_chunks=len(self.invalid),
                          optional_missing=sum(not v.get('doi') or not v.get('created_at') for v in docs.values()),
                          missing_created_at=sum(not v.get('created_at') for v in docs.values()),
                          missing_doi=sum(not v.get('doi') for v in docs.values()),
                          flagged_chunks=sum(bool(v['flags']) for v in refs.values()),
                          kinds=Counter(v['kind'] for v in refs.values()),
                          held_tables=sum('table_id' in h for s in states.values() for h in s['holds']))
        if self.sizes:
            self.stats.update(minimum=min(self.sizes),maximum=max(self.sizes),average=round(statistics.mean(self.sizes),2))
        distribution = {}
        for cat,target in TARGET.items():
            ids = {k for k,v in approved.items() if v['category']==cat}
            distribution[cat] = [target,len(ids),len(ids & docs.keys()),sum(len(groups[k]) for k in sorted(ids & docs.keys()))]
            if len(ids & docs.keys())!=target:
                self.warn('TARGET',cat,distribution[cat])
        self.stats['distribution'] = distribution
        for field in ('documents','chunks','minimum','maximum','average','kinds'):
            self.check(summary.get(field)==self.stats.get(field),'SUMMARY',field)
        self.check(summary['by_document']=={k:len(v) for k,v in groups.items()},'SUMMARY','by_document')
        self.check(summary['by_category']=={k:v[-1] for k,v in distribution.items() if v[-1]},'SUMMARY','by_category')
        self.same_ids(pr['excluded'],summary['excluded'],'summary exclusions')
        for k in sorted(valid & docs.keys() & states.keys()):
            s,d,e,p,state = approved[k],down[k],ext[k],proc[k],states[k]
            try:
                old = self.read(e['output_path'],e['output_sha256'])
                doc = self.read(p['processed_output_path'],p['output_sha256'])
                self.model(ExtractedDocument,old,e['output_path'])
                self.model(ExtractedDocument,doc,p['processed_output_path'])
                ProcessedDocumentValidator.validate(old,doc)
                self.check(doc['document_metadata']==docs[k],'PROCESSED_METADATA',k)
                for field in FIELDS:
                    expected = s.get(field)
                    if field=='title' and expected!=docs[k].get(field):
                        expected = ClinicalTextCleaner.clean(expected)
                        if expected==docs[k].get(field):
                            self.issue('NORMALIZED_TITLE',k,'Module 4 whitespace normalization','INFO')
                    self.check(expected==docs[k].get(field),'SELECTION_METADATA',k,field)
                self.check(e['output_path']==p['extracted_input_path']==doc['extracted_input_path'] and
                           p['processed_output_path']==state['processed_input_path'],'FILE_PATH',k)
                self.check(e['output_sha256']==p['extracted_sha256']==doc['extracted_sha256'] and
                           p['output_sha256']==state['processed_sha256'],'DIGEST_CHAIN',k)
                self.check(all(x['original_sha256']==d['sha256'] for x in (old,doc,p,state)) and
                           all(x['original_file_path']==d['saved_path'] for x in (old,doc,state)),'RAW_CHAIN',k)
                self.check(doc['processing_status']==p['processing_status'] and old['extraction_status']==e['extraction_status']
                           and e['eligible'] and state['status'] in ('CHUNKED','CHUNKED_WITH_WARNINGS') and
                           p['validation_status']==state['validation_status']=='PASSED','STATUS',k)
                self.check(doc['source_identifiers']==old['source_identifiers']==state['identifiers'] and
                           all(s.get(f)==v for f,v in state['identifiers'].items()),'SOURCE_IDENTIFIERS',k)
                self.check(s['category']==e['category']==p['category']==state['category']==doc['collection']['category'] and
                           state['subtype']==doc['collection']['subtype'],'CATEGORY',k)
                if s.get('formal_guideline') is False and s['document_type']=='Clinical Guideline':
                    self.warn('CONSENSUS_ENUM',k,state['subtype'])
                for record,data in [(e,old),(p,doc)]:
                    self.check(record['section_count']==len(data['sections']) and record['table_count']==len(data['tables'])
                               and record['paragraph_count']==sum(len(v['paragraphs']) for v in data['sections']),'COUNTS',k)
                self.check(state['chunk_ids']==[c['chunk_id'] for c in groups[k]] and state['chunk_count']==len(groups[k]),'CHUNK_LIST',k)
                self.coverage(doc,groups[k],refs,state)
            except StopStage:
                continue
            except (KeyError,IndexError,ValueError,TypeError,RuntimeError,ET.ParseError) as exc:
                self.issue('INCOMPATIBLE_DOCUMENT',k,type(exc).__name__)

    def run(self):
        try:
            self.inspect()
        except StopStage:
            pass
        except (KeyError,ValueError,IndexError,TypeError,AttributeError,OSError) as exc:
            self.issue('INCOMPATIBLE_STAGE',next(reversed(self.inputs),'input'),type(exc).__name__)
        counts = Counter(f['code'] for f in self.findings)
        severity = Counter(f['severity'] for f in self.findings)
        self.stats.update(orphan_chunks=counts['ORPHAN'],licence_warnings=sum(f['severity']=='WARNING' and
                          'LICENCE' in f['code'] for f in self.findings),content_warnings=sum(n for c,n in counts.items()
                          if c.startswith('CONTENT_') or c in ('SHORT','HELD','REPEATED_CONTENT')))
        verdict = 'FAILED' if severity['ERROR'] else 'PASS WITH WARNINGS' if severity['WARNING'] else 'PASS'
        return dict(verdict=verdict,statistics=self.stats,counts=counts,severity=severity,
                    stages=self.trace,findings=self.findings,input_sha256=self.inputs,configuration=self.engine.cfg)
