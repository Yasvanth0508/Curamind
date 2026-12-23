"""Run the local validation gate. Nonzero status blocks downstream processing."""
import sys
import json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.document_collection.corpus_validator import Audit, ROOT


def publish(result):
    stats = result['statistics']
    lines = ['# Module 6 — CAD corpus quality', '', '**Verdict: '+result['verdict']+'**', '',
             'Scope: offline Modules 1–5. Option B is pinned by the download selection hash. Original selection is historical.',
             'Checks: Pydantic documents, chunks and batch; shared IDs, ordinal, tokenizer, limits, references, digest chain, licences and statuses. Source ranges checked verbatim for retained wording (including doses, units, uncertainty, negation and recommendations), section order and adjacent overlap. Table checks cover headers, captions, row values, notes and coverage. This is not clinical review or live licence verification.',
             '', '| Category | Target | Approved | In corpus | Chunks |','|---|---:|---:|---:|---:|']
    for cat,values in stats.get('distribution',{}).items():
        lines.append('| '+cat+' | '+' | '.join(map(str,values))+' |')
    lines.extend(['', 'Option B replaced the six registry slots with publications. Registry field coverage is not demonstrated by this snapshot. Counts are records, not independent studies. See exclusions below.',
                  '', '## Statistics and issue counts', '```json',
                  json.dumps({k:result[k] for k in ('statistics','severity','counts','configuration')},indent=2), '```',
                  '', '## Failures and review priorities',
                  'Recovery: CAD_DOC_116 restored from the approved PMC object (133925 bytes, original Module 2 digest); extracted, processed and chunked again. The original selection and download digests were retained.',
                  'Use the verified supplemental credits together with the approved metadata. Retain corrected credits and non-commercial restrictions. Preserve expert consensus subtype instead of inferring guideline status from the broad enum.',
                  'The exclusion map identifies nonclinical material including repeated disclosures and links. It is advisory; no source chunks were deleted. Check blank headings, disclosures, context and short fragments; compare omitted tables and abstract elements with source. Figures are not standalone evidence here. Content warning counts are events, not distinct chunks. Optional creation timestamps are not required.',
                  'Detailed per-ID warnings, held locations, stage statuses and input hashes are in the validation manifest.'])
    for f in result['findings']:
        if f['severity']=='ERROR' or f['code'] in ('LICENCE_ATTRIBUTION','REPEATED_CONTENT','CONTENT_UNCOVERED','CONTENT_BLANK_HEADING','CONSENSUS_ENUM'):
            lines.append(f"- {f['code']} · {f['location']} · {f['detail']}")
    lines.extend(['','## Input files inspected',*['- '+p for p in sorted(result['input_sha256'])]])
    (ROOT/'data/corpus/metadata/corpus_validation_manifest.json').write_text(json.dumps(result,indent=2,sort_keys=True),encoding='utf8')
    (ROOT/'results/part1/reports/module_6_corpus_quality_report.md').write_text('\n'.join(lines)+'\n',encoding='utf8')


if __name__=='__main__':
    result = Audit().run()
    publish(result)
    print(result['verdict'],result['severity'])
    sys.exit(int(not result['verdict'].startswith('PASS')))
