"""Offline Module 3 dispatcher. No client is instantiated and no endpoints are called."""
from collections import Counter
from pathlib import Path
import json

from src.contracts import CollectedDocumentRecord, DocumentMetadata
from .clients import PMCClient, ClinicalTrialsClient, Problem
from .document_downloader import ROOT, FOLDERS, eligible, sha, timestamp, write_atomic
from .extraction_contracts import ExtractedDocument, ExtractionIssue, VERSION
from .xml_extractor import XMLDocumentExtractor, language_screen
from .json_extractor import JSONDocumentExtractor
from .html_extractor import HTMLDocumentExtractor
from .pdf_extractor import PDFDocumentExtractor

PARSERS = {'xml': XMLDocumentExtractor, 'html': HTMLDocumentExtractor,
           'pdf': PDFDocumentExtractor, 'json': JSONDocumentExtractor}
COMPLETE = {'EXTRACTED','PARTIALLY_EXTRACTED'}


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, indent=2)+'\n').encode()


def check(value, message):
    if not value:
        raise ExtractionIssue('SOURCE_INVALID',message)


def counts(doc):
    return dict(section_count=len(doc.sections),
                paragraph_count=sum(len(s.paragraphs) for s in doc.sections),
                table_count=len(doc.tables), figure_count=len(doc.figures),
                figure_caption_count=sum(bool(f.get('caption')) for f in doc.figures),
                reference_count=len(doc.references),warning_count=len(doc.warnings))


class DocumentExtractor:
    def __init__(self,root=ROOT):
        self.root = Path(root).resolve()
        base = self.root / 'data/corpus'
        metadata = base / 'metadata'
        selection = metadata / 'document_manifest.option_b.json'
        downloads = metadata / 'download_manifest.json'
        self.output = base / 'extracted'
        self.manifest = metadata / 'extraction_manifest.json'
        self.report = self.root / 'results/part1/reports/module_3_extraction_report.md'
        download = json.loads(downloads.read_bytes())
        self.selection_sha = sha(selection.read_bytes())
        self.download_sha = sha(downloads.read_bytes())
        check(self.selection_sha == download['selection_sha256'],'Unverified selection')
        rows = json.loads(selection.read_bytes())
        self.selected = {r['document_id']:r for r in rows}
        self.entries = {e['document_id']:e for e in download['records']}
        check(len(rows)==len(self.selected) and len(download['records'])==len(self.entries)
              and set(self.entries)==set(self.selected),'Missing or duplicate manifest key')
        self.records = {}
        if self.manifest.exists():
            previous = json.loads(self.manifest.read_bytes())
            check(previous['selection_sha256']==self.selection_sha,'Unrelated output manifest')
            self.records = {r['document_id']:r for r in previous['records']}
        for key, row in self.selected.items():
            check(DocumentMetadata.model_validate(row).document_id==key,'Invalid document ID')
            e = self.entries[key]
            self.records.setdefault(key,dict(document_id=key,category=row['category'],
                original_file_path=e.get('saved_path'),original_sha256=e.get('sha256'),
                original_format=row['original_format'],extraction_status='PENDING',eligible=False,
                extraction_timestamp=None,output_path=None,extractor_version=VERSION,
                section_count=0,paragraph_count=0,table_count=0,figure_count=0,
                figure_caption_count=0,reference_count=0,warning_count=0,warnings=[]))

    def verify(self,key):
        row = self.selected[key]
        entry = self.entries[key]
        check(eligible(row) and entry['status']=='DOWNLOADED','Not an approved download')
        fmt = row['original_format']
        if fmt not in PARSERS:
            raise ExtractionIssue('UNSUPPORTED_FORMAT','No parser registered')
        check(all(row.get(k)==entry.get(k) for k in ('doi','pmid','pmcid','nct_id','license_name',
              'license_url','source_url','title','original_format','category')),'Acquisition identity mismatch')
        path = self.root/'data/corpus/raw'/FOLDERS[row['document_type']]/(key+'.'+fmt)
        check(path.resolve()==path and path.is_file() and path.name==entry.get('saved_filename')
              and path.relative_to(self.root).as_posix()==entry.get('saved_path'),'Missing or mislocated file')
        CollectedDocumentRecord(metadata=row,raw_file_path=entry['saved_path'],file_format=fmt)
        data = path.read_bytes()
        check(sha(data)==entry['sha256'] and len(data)==entry['size_bytes'],
              'SHA-256 or size mismatch; restore a verified Module 2 original before retrying')
        try:
            if fmt=='xml':
                check(row.get('automated_retrieval_url')==entry.get('retrieved_from'),'PMC route mismatch')
                PMCClient.validate(row,data,entry['content_type'])
                decision = language_screen(data,row)
                self.records[key]['language_selection'] = decision
                check(decision['status']=='SELECTED','LANGUAGE_REVIEW_REQUIRED')
            elif fmt=='json':
                check(row.get('third_party_cleared') is True,'Registry rights not cleared')
                ClinicalTrialsClient.validate(row,data,entry['content_type'])
        except Problem as exc:
            raise ExtractionIssue('SOURCE_INVALID',str(exc)) from None
        return data

    def process(self,key,data,force):
        row = self.selected[key]
        e = self.entries[key]
        state = self.records[key]
        fmt = row['original_format']
        path = self.output / (key+'.json')
        check(path.resolve()==path,'Output path redirected')
        if path.exists():
            current = path.read_bytes()
            if sha(current)!=state.get('output_sha256'):
                raise ExtractionIssue('EXTRACTION_FAILED','Unrecognized or modified output; review first')
            doc = ExtractedDocument.model_validate_json(current)
            check(doc.document_id==key,'Wrong output identity')
            if not force and doc.original_sha256==e['sha256'] and doc.extractor_version==VERSION and (fmt!='xml' or doc.metadata.get('language_selection')):
                state.update(extraction_status=doc.extraction_status,warnings=doc.warnings,
                             last_action='SKIPPED_VALID',**counts(doc))
                return
        parser = PARSERS[fmt]()
        if fmt=='xml':
            content = parser.extract(data,approved_license=row['license_url'],strict=True)
        else:
            content = parser.extract(data)
        warnings = content.pop('warnings',[])
        partial = content.pop('partial',False)
        if not content.get('title'):
            warnings.append('No source title; original selection title retained in metadata')
        if row.get('correction'):
            warnings.append('Correction requires reconciliation before clinical use: '+row['correction']['url'])
        identity = {k:row.get(k) for k in ('pmid','pmcid','doi','nct_id')}
        content.setdefault('metadata',{}).update(
            selection_title=row['title'], license_name=row['license_name'],license_url=row['license_url'],
            source_retrieved_from=e['retrieved_from'], source_sha256=e['sha256'],
            correction=row.get('correction'), study_design=row.get('study_design'),
            document_metadata=DocumentMetadata.model_validate(row).model_dump(mode='json'))
        doc = ExtractedDocument(
            document_id=key,document_type=row['document_type'],source=row['source'],
            publication_year=row['publication_year'],doi=row.get('doi'),source_url=row['source_url'],
            source_identifiers=identity,original_file_path=e['saved_path'],original_format=fmt,
            original_sha256=e['sha256'],extractor_type=type(parser).__name__,
            extraction_timestamp=timestamp(),warnings=warnings,
            extraction_status='PARTIALLY_EXTRACTED' if partial else 'EXTRACTED',**content)
        payload = encoded(doc.model_dump(mode='json'))
        write_atomic(path,payload,replace=path.exists())
        if path.read_bytes()!=payload:
            raise ValueError('Output persistence error')
        state.update(extraction_status=doc.extraction_status,original_sha256=e['sha256'],
                     extraction_timestamp=doc.extraction_timestamp,extractor_version=VERSION,
                     output_path=path.relative_to(self.root).as_posix(), output_sha256=sha(payload),
                     warnings=warnings, last_action='REPROCESSED' if force else 'EXTRACTED',**counts(doc))

    def save(self):
        payload = dict(updated_at=timestamp(),selection_sha256=self.selection_sha,
                       download_manifest_sha256=self.download_sha,records=list(self.records.values()))
        write_atomic(self.manifest,encoded(payload),replace=self.manifest.exists())

    def run(self,ids=None,force=False,dry_run=False):
        if force and not ids:
            raise ValueError('Select a document for explicit reprocessing')
        if ids and set(ids)-self.selected.keys():
            raise ValueError('Unknown document ID')
        summary = Counter()
        for key in ids or self.selected.keys():
            state = self.records[key]
            try:
                state['eligible'] = False
                data = self.verify(key)
                state['eligible'] = True
                if dry_run:
                    summary['ELIGIBLE'] += 1
                    continue
                self.process(key,data,force)
            except Exception as exc:
                if isinstance(exc,ExtractionIssue):
                    status, reason = exc.status,str(exc)
                else:
                    status, reason = 'EXTRACTION_FAILED',type(exc).__name__
                state.update(extraction_status=status,warnings=[reason],warning_count=1,
                             last_action='BLOCKED',extraction_timestamp=timestamp(),output_path=None,
                             section_count=0,paragraph_count=0,table_count=0,figure_count=0,
                             figure_caption_count=0,reference_count=0)
                print(key,status,reason)
            summary[state['extraction_status']] += 1
            if not dry_run:
                self.save()
        if not dry_run:
            self.write_report()
        return dict(summary)

    def write_report(self):
        records = list(self.records.values())
        accepted = [r for r in records if r['extraction_status'] in COMPLETE]
        def total(field):
            return sum(r[field] for r in accepted)
        lines = ['# CuraMind Module 3 — clinical source extraction','',
                 'Source selection: approved Option B. Generated '+timestamp()+'.',
                 f"Eligible: {sum(r['eligible'] for r in records)} of {len(records)}.",
                 '', '| Format | Eligible | Extracted | Partial | Failed | Invalid | OCR | Pending |',
                 '|---|---:|---:|---:|---:|---:|---:|---:|']
        for fmt in sorted(set(r['original_format'] for r in records)):
            group = [r for r in records if r['original_format']==fmt]
            c = Counter(r['extraction_status'] for r in group)
            values = [sum(r['eligible'] for r in group),c['EXTRACTED'],c['PARTIALLY_EXTRACTED'],
                      c['EXTRACTION_FAILED']+c['UNSUPPORTED_FORMAT'],c['SOURCE_INVALID'],
                      c['NEEDS_OCR_REVIEW'],c['PENDING']]
            lines.append('| '+fmt+' | '+' | '.join(map(str,values))+' |')
        lines.extend(['', '## Structure and checks','',
            f"Sections (including body-level containers): {total('section_count')}. Body paragraphs: {total('paragraph_count')}. "
            f"Table wrappers: {total('table_count')}. Figures: {total('figure_count')}; with captions: {total('figure_caption_count')}. "
            f"References: {total('reference_count')}. Output warnings: {total('warning_count')}.",
            '', 'Checks: selection digest, approval, acquisition identity, source SHA-256, size, JATS IDs, title and licence, parent and paragraph order, unique locations and nonempty prose. Output checksums are in the extraction manifest.',
            '', 'JATS element paths are source coordinates, not page numbers. Pages are not inferred. Use the ordered section paragraphs for prose. Markup and ancillary subarticles are preservation views, not extra independent evidence. Table cell spans, citations and inline symbols remain in markup. External artwork was not fetched. No OCR, cleaning or ranking.',
            '', '| ID | Status | Sections | Paragraphs | Tables | Captions | Warnings |',
            '|---|---|---:|---:|---:|---:|---|'])
        for r in records:
            lines.append('| '+' | '.join(str(r[k]) for k in ('document_id','extraction_status','section_count',
                         'paragraph_count','table_count','figure_caption_count'))+' | '+'; '.join(r['warnings'])+' |')
        verdict = 'MODULE 3 PASSED'
        if len(accepted)<len(records):
            verdict = 'MODULE 3 PARTIALLY COMPLETED' if accepted else 'MODULE 3 FAILED'
        elif total('warning_count') or any(r['extraction_status']!='EXTRACTED' for r in records):
            verdict = 'MODULE 3 PASSED WITH WARNINGS'
        lines.extend(['','**'+verdict+'**',''])
        write_atomic(self.report,'\n'.join(lines).encode(),replace=self.report.exists())
