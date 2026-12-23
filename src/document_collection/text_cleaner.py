"""Offline Module 4. Keep provenance views separate from cleaned content."""
from collections import Counter, defaultdict
from copy import deepcopy
import json
import re
import unicodedata
from src.contracts import DocumentMetadata
from .document_downloader import ROOT, eligible, sha, timestamp, write_atomic
from .document_extractor import encoded
from .extraction_contracts import ExtractedDocument
from .metadata_normalizer import DocumentMetadataNormalizer
from .table_normalizer import TableNormalizer

VERSION = '1.1.0'
VALID = {'EXTRACTED','PARTIALLY_EXTRACTED'}
CONTROL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]')


def verify(test, reason):
    if not test:
        raise ValueError(reason)


def signature(value):
    # Preserve every non-spacing character and every token boundary, not just numbers.
    value = CONTROL.sub(' ',unicodedata.normalize('NFC',value))
    return value.replace('\u00ad\n','').split()


class ClinicalTextCleaner:
    @staticmethod
    def clean(value, pdf=False):
        value = unicodedata.normalize('NFC',value).replace('\r\n','\n').replace('\r','\n')
        value = CONTROL.sub(' ',value)
        if pdf:
            value = re.sub(r'(?<=[^\W\d_])\u00ad\n(?=[^\W\d_])','',value)
            value = re.sub(r'(?<=\w)\n(?=[a-z])',' ',value)
        value = re.sub(r'[^\S\n]+',' ',value)
        return re.sub(r' *\n(?: *\n)* *','\n',value).strip()

    def registry(self, value, key=''):
        if isinstance(value,dict):
            return {name:self.registry(v,name) for name,v in value.items()}
        if isinstance(value,list):
            return [self.registry(v,key) for v in value]
        if isinstance(value,str) and not key.lower().endswith(('id','url','date')):
            return self.clean(value)
        return value

    @staticmethod
    def exclusion(paragraph, fmt, repeats):
        role = paragraph.get('verified_layout_role')
        if fmt=='html' and role in ('navigation','advertisement'):
            return role
        if fmt=='pdf' and role in ('page_header','page_footer') and repeats>=3:
            return role
        return None

    def transform(self, source, row):
        out = deepcopy(source)
        warnings = list(source['warnings'])
        normalized, collection, review = DocumentMetadataNormalizer().normalize(source,row,self.clean)
        out['document_metadata'] = normalized
        out['collection'] = collection
        out['title'] = self.clean(source['title']) if source['title'] else None
        fmt = source['original_format']
        exclusions = []
        changes = Counter()
        repeated = defaultdict(set)
        seen = {}
        for sec in out['sections']:
            for p in sec['paragraphs']:
                if p.get('page'):
                    repeated[p['text']].add(p['page'])
        for sec in out['sections']:
            kept = []
            for p in sec['paragraphs']:
                before = p['text']
                removal = self.exclusion(p,fmt,len(repeated[before]))
                if removal:
                    exclusions.append(dict(location=p['location'],reason=removal))
                    continue
                p['text'] = self.clean(before,pdf=fmt=='pdf')
                if p['text'] != before:
                    changes['paragraphs'] += 1
                if p['text'] in seen:
                    warnings.append('Repeated text retained: '+p['location']+' and '+seen[p['text']])
                seen[p['text']] = p['location']
                kept.append(p)
            sec['paragraphs'] = kept
        out['layout_exclusions'] = exclusions
        for group in ('abstract','keywords','references','figures'):
            for item in out[group]:
                for key in ('text','caption'):
                    if item.get(key):
                        after = self.clean(item[key])
                        changes[group] += int(after!=item[key])
                        item[key] = after
        if out.get('registry') is not None:
            out['registry'] = self.registry(out['registry'])
        out['tables'] = []
        for original in source['tables']:
            table = TableNormalizer().normalize(original,out['sections'],self.clean)
            if table['table_status']=='TABLE_REQUIRES_REVIEW':
                warnings.append('TABLE_REQUIRES_REVIEW: '+table['location'])
            changes['table_grids'] += int(table['grids']!=original['grids'])
            out['tables'].append(table)
        if source['extraction_status']=='PARTIALLY_EXTRACTED':
            review.append('Partial source extraction')
        if source['metadata'].get('correction'):
            correction = source['metadata']['correction']
            notice = correction.get('doi')
            abstract = ' '.join(a['text'] for a in source['abstract'])
            if (notice=='10.1093/eurheartj/ehaf446' and source['doi']=='10.1093/eurheartj/ehaf356'
                    and 'major adverse cardiac events (20.5% vs 29.9%' in abstract
                    and '29.5% vs 29.9%' not in abstract):
                collection['correction_resolution'] = dict(
                    url='https://pmc.ncbi.nlm.nih.gov/articles/PMC12401580/',
                    outcome='Revised MACE pair already present in source abstract; no clinical edit.')
            elif (notice=='10.36660/abc.20260565' and source['doi']=='10.36660/abc.20250619'
                  and source['original_sha256']=='e5918395178050cd0ad077a7f4d3440db47a7f5a8b67378aee9c7948589dc73d'):
                collection['correction_resolution'] = dict(
                    url='https://pmc.ncbi.nlm.nih.gov/articles/PMC13671145/',
                    outcome='Authorship and disclosures only. Include these additions in attribution.',
                    author_additions=[
                        dict(name='Erika Maria Gonçalves Campana', affiliation='Hospital Universitário Pedro Ernesto, Rio de Janeiro, RJ, Brasil', disclosure='See corrected financial declaration in notice'),
                        dict(name='Ricardo Stein', affiliation='Universidade Federal do Rio Grande do Sul, Porto Alegre, RS, Brasil', disclosure='Nothing to declare')])
            else:
                review.append('Reconcile publication correction before clinical use')
        out['cleaning_warnings'] = warnings
        out['metadata_review'] = review
        out['changes'] = dict(changes)
        out['processing_status'] = 'NEEDS_REVIEW' if review else (
            'PROCESSED_WITH_WARNINGS' if warnings else 'PROCESSED')
        return out


class ProcessedDocumentValidator:
    @staticmethod
    def validate(source, result):
        model = DocumentMetadata.model_validate(result['document_metadata'])
        verify(model.document_id==result['document_id']==source['document_id'],'ID mismatch')
        for name in ('original_sha256','source_identifiers','original_file_path','metadata','warnings'):
            verify(result[name]==source[name],'Provenance mismatch')
        excluded = {e['location'] for e in result['layout_exclusions']}
        for old, new in zip(source['sections'],result['sections'],strict=True):
            for key in ('section_id','title','parent_id','location','order'):
                verify(new[key]==old[key],'Section structure changed')
            original = [p for p in old['paragraphs'] if p['location'] not in excluded]
            for p,q in zip(original,new['paragraphs'],strict=True):
                verify(dict(p,text=q['text'])==q,'Paragraph order or location changed')
                verify(q['text'] and signature(p['text'])==signature(q['text']),'Clinical text changed')
        for before,after in zip(source['tables'],result['tables'],strict=True):
            if after['table_status']=='TABLE_REQUIRES_REVIEW':
                verify(all(before[k]==after[k] for k in before),'Review grid changed')
            else:
                for grid,cleaned in zip(before['grids'],after['grids'],strict=True):
                    for left,right in zip(grid['rows'],cleaned['rows'],strict=True):
                        for a,b in zip(left['cells'],right['cells'],strict=True):
                            verify(dict(a,text=b['text'])==b and signature(a['text'])==signature(b['text']),
                                   'Table cell structure or value changed')
        for group in ('tables','abstract','keywords','references','figures'):
            for a,b in zip(source[group],result[group],strict=True):
                for key in ('text','caption','label'):
                    verify(signature(a.get(key) or '')==signature(b.get(key) or ''),'Caption or citation changed')
                verify(a.get('location')==b.get('location'),'Source location changed')
                for x,y in zip(a.get('footnotes',[]),b.get('footnotes',[]),strict=True):
                    verify(signature(x['text'])==signature(y['text']),'Footnote changed')
        if source.get('registry') is not None:
            verify(result['registry']==ClinicalTextCleaner().registry(source['registry']),'Registry mismatch')


class CleaningPipeline:
    def __init__(self,root=ROOT):
        self.root = root.resolve()
        self.base = self.root/'data/corpus'
        meta = self.base/'metadata'
        self.output = self.base/'processed'
        self.log = meta/'processing_manifest.json'
        self.report = self.root/'results/part1/reports/module_4_cleaning_report.md'
        selection = (meta/'document_manifest.option_b.json').read_bytes()
        extraction = (meta/'extraction_manifest.json').read_bytes()
        self.digest = sha(extraction)
        manifest = json.loads(extraction)
        verify(sha(selection)==manifest['selection_sha256'],'Selection mismatch')
        verify(sha((meta/'download_manifest.json').read_bytes())==manifest['download_manifest_sha256'],
               'Download history changed')
        self.rows = {r['document_id']:r for r in json.loads(selection)}
        self.excluded = [r['document_id'] for r in manifest['records'] if r['extraction_status'] not in VALID]
        self.queue = {r['document_id']:r for r in manifest['records'] if r['extraction_status'] in VALID}
        self.states = {}
        if self.log.exists():
            prior = json.loads(self.log.read_bytes())
            verify(prior['extraction_sha256']==self.digest,'Different extraction snapshot')
            self.states = {s['document_id']:s for s in prior['records']}
        for key, rec in self.queue.items():
            self.states.setdefault(key,dict(document_id=key,category=rec['category'],
                extracted_input_path=rec['output_path'],processed_output_path=None,
                original_format=rec['original_format'],processing_status='PENDING',
                validation_status='PENDING',cleaner_version=VERSION,cleaning_timestamp=None,
                section_count=0,paragraph_count=0,table_count=0,warning_count=0))

    def read(self,key):
        rec = self.queue[key]
        row = self.rows[key]
        verify(rec['eligible'] and eligible(row),'Approval missing')
        path = self.base/'extracted'/(key+'.json')
        verify(path.resolve()==path and path==self.root/rec['output_path'],'Input path mismatch')
        raw = path.read_bytes()
        verify(sha(raw)==rec['output_sha256'],'Extracted checksum mismatch')
        doc = ExtractedDocument.model_validate_json(raw).model_dump(mode='json')
        verify(doc['document_id']==key and doc['extraction_status']==rec['extraction_status'],'Identity mismatch')
        verify(doc['original_file_path']==rec['original_file_path'],'Path mismatch')
        original = self.root/doc['original_file_path']
        verify(original.resolve().is_relative_to(self.base/'raw'),'Not a corpus source')
        verify(sha(original.read_bytes())==rec['original_sha256']==doc['original_sha256'],'Raw mismatch')
        verify(all(row.get(k)==v for k,v in doc['source_identifiers'].items()),'Identifier conflict')
        return doc

    def process(self,key,doc,force):
        dest = self.output/(key+'.json')
        state = self.states[key]
        rec = self.queue[key]
        verify(dest.resolve()==dest,'Output path redirected')
        if dest.exists():
            data = dest.read_bytes()
            verify(sha(data)==state.get('output_sha256'),'Protect unrecognized output')
            if not force and state['cleaner_version']==VERSION and state['validation_status']=='PASSED':
                ProcessedDocumentValidator.validate(doc,json.loads(data))
                state['last_action'] = 'SKIPPED_VALID'
                return
        out = ClinicalTextCleaner().transform(doc,self.rows[key])
        out.update(extracted_input_path=rec['output_path'],extracted_sha256=rec['output_sha256'],
                   cleaner_version=VERSION,cleaning_timestamp=timestamp())
        ProcessedDocumentValidator.validate(doc,out)
        data = encoded(out)
        write_atomic(dest,data,replace=dest.exists())
        verify(sha(dest.read_bytes())==sha(data),'Output checksum mismatch')
        state.update(processed_output_path=dest.relative_to(self.root).as_posix(),output_sha256=sha(data),
                     extracted_sha256=rec['output_sha256'],original_sha256=doc['original_sha256'],
                     section_count=len(out['sections']),paragraph_count=sum(len(s['paragraphs']) for s in out['sections']),
                     table_count=len(out['tables']),tables_for_review=sum(t['table_status']=='TABLE_REQUIRES_REVIEW' for t in out['tables']),
                     processing_status=out['processing_status'],cleaner_version=VERSION,changes=out['changes'],
                     warning_count=len(out['cleaning_warnings'])+len(out['metadata_review']),
                     review_reasons=out['metadata_review'],cleaning_timestamp=out['cleaning_timestamp'],
                     validation_status='PASSED',last_action='REPROCESSED' if force else 'PROCESSED')

    def run(self,ids=None,dry_run=False,force=False):
        if force and not ids:
            raise ValueError('Reprocessing requires an explicit ID')
        if ids and set(ids)-self.queue.keys():
            raise ValueError('Unknown or ineligible ID')
        summary = Counter()
        for key in ids or self.queue.keys():
            state = self.states[key]
            try:
                doc = self.read(key)
                if dry_run:
                    summary['ELIGIBLE']+=1
                    continue
                self.process(key,doc,force)
            except Exception as exc:
                print(key, type(exc).__name__)
                state.update(processing_status='PROCESSING_FAILED',validation_status='FAILED',
                             last_action='FAILED',error=type(exc).__name__)
            summary[state['processing_status']]+=1
            if not dry_run:
                payload = dict(extraction_sha256=self.digest,excluded=self.excluded,records=list(self.states.values()))
                write_atomic(self.log,encoded(payload),replace=self.log.exists())
        if not dry_run:
            self.summary_report()
        return dict(summary)

    def summary_report(self):
        states = list(self.states.values())
        valid = [s for s in states if s['validation_status']=='PASSED']
        changes = Counter()
        for state in valid:
            changes.update(state['changes'])
        lines = [
            '# CuraMind Module 4 — cleaning and metadata normalization', '',
            'Scope: user-authorized processing of eligible Module 3 records only. Excluded: '+', '.join(self.excluded),
            f'Eligible: {len(states)}. Validated: {len(valid)}. Status: {dict(Counter(s["processing_status"] for s in states))}.',
            'Format by status: '+str(dict(Counter((s['original_format'],s['processing_status']) for s in states))),
            'Retained totals: '+str({k:sum(s[k] for s in valid) for k in ('section_count','paragraph_count','table_count','tables_for_review')}),
            'Changes by field group (grids counted per table): '+str(dict(changes)), '',
            'Validation compares checksums, identifiers, exact order, headings, source locations and clinical token sequences before and after NFC/spacing changes. Non-spacing text, units, numbers, polarity and lexical boundaries must match. This is not a medical accuracy assessment.',
            'Both titles retained. Consensus is not a formal guideline; do not apply guideline scoring. Valid merged cells map to zero-based original row and cell indices. Ambiguous grids stay unchanged and flagged. Review their markup and original row context. Never use preservation markup as additional evidence.',
            '', '| ID | Status | Changed paragraphs | Tables for review | Review reasons |',
            '|---|---|---:|---:|---|'
        ]
        for s in states:
            lines.append('| {} | {} | {} | {} | {} |'.format(
                s['document_id'],s['processing_status'],s.get('changes',{}).get('paragraphs',0),
                s.get('tables_for_review',0),'; '.join(s.get('review_reasons',[])) or s.get('error','')))
        lines.extend(['','## Representative differences','',
                      'Escaped strings show source spacing. Samples are not clinical recommendations.'])
        sampled = set()
        for state in valid:
            if state['category'] in sampled:
                continue
            before = json.loads((self.root/state['extracted_input_path']).read_bytes())
            after = json.loads((self.root/state['processed_output_path']).read_bytes())
            original = {p['location']:p['text'] for s in before['sections'] for p in s['paragraphs']}
            for p in (p for s in after['sections'] for p in s['paragraphs']):
                a, b = original[p['location']],p['text']
                if a == b:
                    continue
                pos = next((i for i,(x,y) in enumerate(zip(a,b)) if x!=y),min(len(a),len(b)))
                excerpt = slice(max(0,pos-25),pos+35)
                lines.extend(['',state['document_id']+' · '+p['location'],
                              '','- Before: `'+ascii(a[excerpt])+'`','- After: `'+ascii(b[excerpt])+'`'])
                sampled.add(state['category'])
                break
        lines.extend(['','## Verified metadata resolutions', ''])
        for state in valid:
            data = json.loads((self.root/state['processed_output_path']).read_bytes())
            collection = data['collection']
            notes = []
            if collection['title_basis']!='matching source title':
                notes.append(collection['title_basis'])
            if collection.get('type_note'):
                notes.append(collection['type_note'])
            if collection.get('correction_resolution'):
                correction = collection['correction_resolution']
                notes.append(correction['outcome']+' '+correction['url'])
            if notes:
                lines.append('- '+state['document_id']+': '+'; '.join(notes))
        lines.extend(['','## Release decision','',
                      'Hold NEEDS_REVIEW outputs and flagged tables. Resolve upstream integrity problems separately. No chunking performed.'])
        if len(valid)<len(states):
            verdict = 'MODULE 4 PARTIALLY COMPLETED' if valid else 'MODULE 4 FAILED'
        else:
            verdict = 'MODULE 4 PASSED WITH WARNINGS' if self.excluded or any(s['warning_count'] for s in valid) else 'MODULE 4 PASSED'
        lines.extend(['',verdict,''])
        write_atomic(self.report,'\n'.join(lines).encode(),replace=self.report.exists())
