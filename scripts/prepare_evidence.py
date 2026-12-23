"""Build the separate, offline Phase 2 candidate; never publish to live stores."""
import json
import sys
from pathlib import Path
from collections import Counter,defaultdict
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.document_collection.evidence_eligibility import select,screen
from src.document_collection.corpus_validator import Audit
from src.document_collection.evidence_chunking import BASE,ROOT,Chunker,validate,sha,encoded
from src.document_collection.text_cleaner import ClinicalTextCleaner,ProcessedDocumentValidator,verify
from src.document_collection.extraction_contracts import ExtractedDocument

OUT = BASE/'remediation/phase2'


def build():
    manifest = BASE/'remediation/phase1/language_manifest.json'
    records = json.loads(manifest.read_bytes())['records']
    selection = BASE/'metadata/document_manifest.option_b.json'
    approved = {r['document_id']:r for r in json.loads(selection.read_bytes()) if r['record_status']=='APPROVED'}
    verify(len(records)==len(approved) and {r['document_id'] for r in records}==set(approved),'Incomplete selection')
    audit = Audit()
    engine = audit.engine
    docs = []
    chunks = []
    refs = {}
    trace = {}
    for item in sorted(records,key=lambda r:r['document_id']):
        key = item['document_id']
        row = approved[key]
        edition = item['language_selection']
        data = (ROOT/item['output_path']).read_bytes()
        verify(sha(data)==item['output_sha256'],'Changed extraction')
        src = ExtractedDocument.model_validate_json(data).model_dump(mode='json')
        verify(src['document_id']==key and src['doi']==row['doi'] and src['extraction_status']=='EXTRACTED','Source identity')
        verify(sha((ROOT/src['original_file_path']).read_bytes())==item['original_sha256']==src['original_sha256'],'Raw integrity')
        verify(edition['status']=='SELECTED' and edition['selected']==src['metadata']['language']=='en','Language')
        verify(row['academic_processing_allowed'] and row['license_verified'] and row['license_url']==edition['license_url'],'Licence')
        if edition['translated']:
            verify(edition==dict(src['metadata']['language_selection'],status='SELECTED'),'Edition drift')
        processed = ClinicalTextCleaner().transform(src,row)
        ProcessedDocumentValidator.validate(src,processed)
        verify(not processed['metadata_review'],key+str(processed['metadata_review']))
        selected,removed = select(processed)
        import re
        mixed = [t for t in selected['tables'] if re.search(r'(?i)\b(?:tabela|recomendação|evidência|incluindo|pacientes|recomenda-se|tratamento|hemograma|doença)\b',t['markup'])]
        selected['tables'] = [t for t in selected['tables'] if t not in mixed]
        batch,links,holds = engine.build(selected)
        for table in mixed:
            holds.append(dict(table_id=table['table_id'],location=table['location'],reason='Language review'))
        docs.append(engine.doc.model_dump(mode='json'))
        trace[key] = dict(item,excluded=removed,holds=holds,chunk_count=len(batch),
                          subtype=processed['collection']['subtype'],correction=processed['collection'].get('correction_resolution'))
        tables = defaultdict(list)
        for ref in links.values():
            if ref['kind']=='table':
                tables[ref['table_id']].append(ref)
        for parts in tables.values():
            for n,ref in enumerate(parts,1):
                ref.update(segment=n,segment_count=len(parts))
        audit.coverage(selected,batch,links,trace[key])
        refs.update(links)
        chunks.extend(batch)
    errors = [f for f in audit.findings if f['severity']=='ERROR']
    verify(not errors,str(errors[:3]))
    counts = validate(docs,chunks,refs,engine)
    exact,near,language = screen(chunks,refs)
    verify(not exact and not language,str((exact,language)))
    summary = dict(status='CANDIDATE_ONLY',documents=len(docs),chunks=len(chunks),by_document=counts,
                   excluded=Counter(e['reason'] for s in trace.values() for e in s['excluded']),
                   held_tables=sum('table_id' in h for s in trace.values() for h in s['holds']),
                   kinds=Counter(r['kind'] for r in refs.values()),warnings=Counter(f['code'] for f in audit.findings),
                   exact=exact,near=near,portuguese_flags=language,configuration=engine.cfg)
    payloads = {'documents.json':encoded(docs),'chunks.jsonl':b''.join(json.dumps(c,ensure_ascii=False).encode()+b'\n' for c in chunks),
                'chunk_metadata.json':encoded(refs)}
    payloads['eligibility_manifest.json'] = encoded(dict(summary=summary,records=trace,findings=audit.findings,
        files={k:sha(v) for k,v in payloads.items()},selection_sha256=sha(selection.read_bytes()),phase1_sha256=sha(manifest.read_bytes())))
    OUT.mkdir(exist_ok=True)
    for name,payload in payloads.items():
        path = OUT/name
        if path.exists():
            verify(path.read_bytes()==payload,'Different candidate; protect prior output')
        else:
            with path.open('xb') as stream:
                stream.write(payload)
    print(len(docs),len(chunks),summary['excluded'],len(near))


if __name__=='__main__':
    build()
