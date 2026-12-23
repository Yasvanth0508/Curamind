"""Module 2: immutable acquisition, separate selection and acquisition records."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import os
import tempfile

from src.contracts import DocumentMetadata
from .xml_extractor import language_screen
from .clients import ClinicalTrialsClient, PMCClient, PubMedClient, Transport, Problem, permission

ROOT = Path(__file__).resolve().parents[2]
SELECTION = ROOT / 'data/corpus/metadata/document_manifest.option_b.json'
FOLDERS = {
    'Clinical Guideline': 'guidelines',
    'Systematic Review': 'systematic_reviews',
    'RCT': 'rct',
    'Original Research': 'observational',
    'Clinical Trial': 'clinical_trials',
}


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def load_manifest(path):
    rows = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(rows, list) or not rows:
        raise ValueError('Expected nonempty selection array')
    for row in rows:
        record = DocumentMetadata.model_validate(row)
        if record.document_id != row['document_id']:
            raise ValueError('Noncanonical identifier')
    for field in ('document_id','pmid','pmcid','doi','nct_id'):
        keys = [str(row[field]).casefold() for row in rows if row.get(field)]
        if len(keys) != len(set(keys)):
            raise ValueError('Duplicate ' + field)
    return rows


def eligible(row):
    return row.get('record_status') == 'APPROVED' and all(row.get(k) is True for k in (
        'download_authorized','license_verified','academic_processing_allowed','automated_retrieval_allowed'
    ))


def write_atomic(path, data, replace=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as fh:
        temp = Path(fh.name)
        fh.write(data)
    try:
        if replace:
            temp.replace(path)
        else:
            os.link(temp,path)
    finally:
        temp.unlink(missing_ok=True)


class DocumentDownloader:
    def __init__(self, selection=SELECTION, root=ROOT, transport=None):
        self.root = root.resolve()
        self.raw = self.root / 'data/corpus/raw'
        self.log = self.root / 'data/corpus/metadata/download_manifest.json'
        self.report = self.root / 'results/part1/reports/module_2_download_report.md'
        self.rows = load_manifest(selection)
        self.digest = sha(selection.read_bytes())
        if selection == SELECTION:
            if self.digest != 'cf571054ca07e3fcffc66dcb681f9aee654a5a185d9dec263e4dca3c8bbd12c8':
                raise ValueError('Option B selection changed; review before acquisition')
        transport = transport or Transport()
        self.pubmed = PubMedClient(transport)
        self.pmc = PMCClient(transport)
        self.trials = ClinicalTrialsClient(transport)
        self.entries = {}
        for row in self.rows:
            key = row['document_id']
            self.entries[key] = dict(document_id=key,status='PENDING',history=[])
        if self.log.exists():
            existing = json.loads(self.log.read_text(encoding='utf-8'))
            if existing.get('selection_sha256') != self.digest:
                raise ValueError('Unrelated acquisition manifest')
            self.entries = {entry['document_id']:entry for entry in existing['records']}
        if self.report.exists() and not self.report.read_text(encoding='utf-8').startswith('# CuraMind Module 2 · '+self.digest):
            raise ValueError('Unrelated report at output path')

    def save(self):
        payload = dict(selection_sha256=self.digest,updated_at=timestamp(),records=list(self.entries.values()))
        write_atomic(self.log,(json.dumps(payload,indent=2,ensure_ascii=False)+'\n').encode(),replace=True)

    def client(self,row):
        if row['document_type']=='Clinical Trial' and row['original_format']=='json':
            return self.trials
        if row.get('pmcid') and row['original_format']=='xml':
            return self.pmc
        raise Problem('No approved acquisition route','LICENCE_BLOCKED')

    def destination(self,row):
        folder = FOLDERS[row['document_type']]
        path = self.raw / folder / (row['document_id']+'.'+row['original_format'])
        if path.resolve()!=path or path.is_symlink():
            raise Problem('Unexpected redirected path')
        return path

    def event(self, row, status, detail):
        entry = self.entries[row['document_id']]
        entry.update(status=status,last_action=detail)
        entry['history'].append(dict(time=timestamp(),status=status,action=detail))
        self.save()
        print(row['document_id'],status,detail,flush=True)

    def prepare(self,row):
        permission(eligible(row),'Selection or licence not cleared')
        client = self.client(row)
        path = self.destination(row)
        entry = self.entries[row['document_id']]
        if path.exists():
            if not entry.get('sha256') or entry.get('saved_filename') != path.name:
                raise Problem('Protect existing unverified file','IDENTITY_MISMATCH')
            data = path.read_bytes()
            if sha(data) == entry['sha256']:
                client.validate(row,data,entry['content_type'])
                entry['language_selection'] = language_screen(data,row)
                self.event(row,'DOWNLOADED','SKIPPED: verified existing original')
                return False
            # Never overwrite changed bytes. A verified replacement is staged first.
            return sha(data)
        return True

    def acquire(self,row,existing,bibliography):
        client = self.client(row)
        path = self.destination(row)
        entry = self.entries[row['document_id']]
        if client is self.pmc:
            self.pubmed.validate(row,bibliography)
        data,mime = client.fetch(row)
        source = row['api_url'] if client is self.trials else row['automated_retrieval_url']
        if isinstance(existing,str):
            if not path.is_file() or sha(path.read_bytes()) != existing:
                raise Problem('File changed during acquisition')
            quarantine = path.with_name(path.name+'.unverified-'+existing)
            os.link(path,quarantine)
            path.unlink()
            entry.setdefault('quarantined',[]).append(quarantine.name)
        write_atomic(path,data)
        if sha(path.read_bytes())!=sha(data):
            raise Problem('Saved checksum mismatch')
        entry.update(
            language_selection=language_screen(data,row),
            category=row['category'], title=row['title'], sha256=sha(data), size_bytes=len(data),
            original_filename=source.split('/')[-1] if client is self.pmc else None,
            saved_filename=path.name, saved_path=path.relative_to(self.root).as_posix(),
            source_url=row['source_url'],retrieved_from=source,download_timestamp=timestamp(),
            original_format=row['original_format'],content_type=mime,
            license_name=row['license_name'],license_url=row['license_url'],
            license_evidence_url=row.get('license_evidence_url'),attribution=row.get('attribution'),
            doi=row.get('doi'),pmid=row.get('pmid'),pmcid=row.get('pmcid'),nct_id=row.get('nct_id'),
            pubmed=bibliography,correction=row.get('correction')
        )
        self.event(row,'DOWNLOADED','Saved and verified original')

    def run(self,ids=None,dry_run=False):
        if ids and set(ids)-self.entries.keys():
            raise ValueError('Unknown document ID')
        selected = [row for row in self.rows if not ids or row['document_id'] in ids]
        if dry_run:
            return Counter('ELIGIBLE' if eligible(row) else 'BLOCKED' for row in selected)
        for folder in FOLDERS.values():
            (self.raw/folder).mkdir(parents=True,exist_ok=True)
        pending = []
        for row in selected:
            try:
                state = self.prepare(row)
                if state is not False:
                    pending.append((row,state))
            except Problem as exc:
                self.event(row,exc.status,str(exc))
        for offset in range(0,len(pending),10):
            batch = pending[offset:offset+10]
            pmids = [r['pmid'] for r,_ in batch if self.client(r) is self.pmc]
            try:
                entries = self.pubmed.fetch(pmids) if pmids else {}
            except Problem as exc:
                for row,_ in batch:
                    self.event(row,exc.status,str(exc))
                continue
            for row,state in batch:
                try:
                    self.acquire(row,state,entries.get(row.get('pmid')))
                except Problem as exc:
                    self.event(row,exc.status,str(exc))
                except (OSError,ValueError,KeyError,TypeError,AttributeError) as exc:
                    self.event(row,'DOWNLOAD_FAILED','File or response validation error: '+type(exc).__name__)
        self.summarize()
        return Counter(self.entries[row['document_id']]['status'] for row in selected)

    def summarize(self):
        counts = Counter(e['status'] for e in self.entries.values())
        skipped = sum(e.get('last_action','').startswith('SKIPPED') for e in self.entries.values())
        lines = [
            '# CuraMind Module 2 · '+self.digest, '',
            'Option B: 24 approved papers plus six explicitly substituted RCT papers. No registry downloads.',
            'The ILUMIEN IV subgroup analysis is not an independent new trial. Preserve the corrections for CAD_DOC_101 and CAD_DOC_113 before subsequent processing.',
            'Source: National Library of Medicine, PubMed and PMC Cloud. Noncommercial academic use only; retain creator credits, source, notices and licence links. No redistribution of unreviewed third-party content.',
            'Acquisition only. PubMed abstracts are bibliographic metadata, not extracted JATS text.',
            'The official PMC XML objects may use binary/octet-stream. Acceptance requires JATS structure, title, identifiers, article-level permissions and saved-file SHA-256; provider MD5 is checked when supplied.',
            '',f'Updated {timestamp()}. Eligible: {sum(map(eligible,self.rows))}. Status counts: {dict(counts)}. Last-action skips: {skipped} (included in downloaded).',
            '', '| ID | Status / last action | Format / bytes | UTC | Source | SHA-256 |', '|---|---|---|---|---|---|'
        ]
        for row in self.rows:
            e = self.entries[row['document_id']]
            url = row.get('automated_retrieval_url') or row.get('api_url')
            lines.append(f"| {row['document_id']} | {e['status']} {e.get('last_action','')} | {row['original_format']} / {e.get('size_bytes','—')} | {e.get('download_timestamp','—')} | [source]({url}) | {e.get('sha256','—')} |")
        lines.extend(['','Retry transient failures with --resume. Review identity or licence mismatches against the official source; never substitute silently. Keep unverified files separate.',''])
        write_atomic(self.report,'\n'.join(lines).encode(),replace=True)
