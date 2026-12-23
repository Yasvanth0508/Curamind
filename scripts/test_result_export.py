"""Batch 3.8: offline round trips through the existing exporter. Run as a script."""
import csv
import io
import json
import logging
import math
import os
import platform
import re
import sys
import tempfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
LOG = io.StringIO()
if __name__ == '__main__':
    logger = logging.getLogger('curamind')
    logger.handlers = [logging.StreamHandler(LOG)]
    logger.setLevel(logging.INFO)
    logger.propagate = False

from src.contracts import (ContractValidationError, EvidenceChunk, ExportBundle, ExportError,
                           ExportedRankedEvidenceItem, RetrievalResult, StructuredPatientContext)
from src.output.result_exporter import ResultExporter
from src.ranking.ranking_pipeline import RankingPipeline

TEST = ROOT / 'results/test'
REPORTS = TEST / 'reports'
EXPORT = TEST / 'exports'
FIELDS = ('query_id original_query patient_aware_query document_id chunk_id title document_type '
          'source publication_year source_url content retrieval_methods individual_retrieval_scores '
          'query_relevance patient_relevance graph_relevance evidence_quality evidence_quality_available '
          'evidence_recency missing_criteria final_score final_rank').split()
SCORES = 'query_relevance patient_relevance graph_relevance evidence_quality evidence_recency final_score'.split()
MARKER = '[SYNTHETIC TEST DATA'


def read(path):
    return path.read_text(encoding='utf-8-sig')


def csv_item(row):
    data = {k: v if v != '' else None for k, v in row.items()}
    data['missing_criteria'] = json.loads(row['missing_criteria'])
    data['retrieval_methods'] = row['retrieval_methods'].split('|') if row['retrieval_methods'] else []
    data['individual_retrieval_scores'] = json.loads(row['individual_retrieval_scores'])
    for key in SCORES:
        if data[key] is not None:
            data[key] = float(data[key])
    if data['query_id'].isdigit():
        data['query_id'] = int(data['query_id'])
    for key in ('publication_year','final_rank'):
        if data[key] is not None:
            data[key] = int(data[key])
    return ExportedRankedEvidenceItem.model_validate(data).model_dump(mode='json')


def expected(detail, original, aware):
    rank = detail.ranking
    candidate = detail.candidate
    values = {k:getattr(detail,k) for k in ('title','document_type','source','publication_year','source_url','content')}
    values.update({k:getattr(rank,k) for k in SCORES})
    values.update(query_id=rank.query_id, original_query=original, patient_aware_query=aware,
                  chunk_id=rank.chunk_id, document_id=candidate.document_id,
                  retrieval_methods=list(candidate.retrieval_methods),
                  individual_retrieval_scores={k:round(v,6) for k,v in candidate.method_scores.items()},
                  evidence_quality_available=rank.evidence_quality_available, final_rank=rank.final_rank)
    values['missing_criteria'] = list(rank.missing_criteria)
    for criterion in rank.missing_criteria:
        values[criterion] = None
    return values


def main():
    prerequisites = [next(line for line in read(next(REPORTS.glob(f'batch_3_{n}_*_report.md'))).splitlines()
                          if 'PASS' in line or 'FAIL' in line) for n in (5,6,7)]
    if EXPORT.resolve().parent != TEST.resolve() or TEST.resolve() != ROOT / 'results/test':
        raise RuntimeError('Unexpected output location')
    EXPORT.mkdir(exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix='synthetic_',dir=EXPORT))
    exporter = ResultExporter()
    production = exporter.resolve_output_dir()
    def snapshot():
        return {(p.name,p.stat().st_size,p.stat().st_mtime_ns) for p in production.iterdir()} if production.exists() else set()
    before = snapshot()
    exporter.config.output_dir = str(run)
    exporter.config.filename_template = 'synthetic_{query_id}_{timestamp}'
    checks = []
    scanned = []
    def check(group, name, ok, note):
        checks.append((group,name,'PASS' if ok else 'FAIL',note))

    query = json.loads(read(ROOT/'data/test/synthetic_queries.json'))[0]
    qid = query['query_id']
    text = query['original_query']
    chunks = [EvidenceChunk.model_validate_json(line) for line in read(ROOT/'data/test/synthetic_chunks.jsonl').splitlines()]
    if not all(x.content.startswith(MARKER) for x in chunks):
        raise ValueError('Expected synthetic inputs')
    meta = {x.chunk_id:x.model_dump() for x in chunks}
    ids = list(meta)
    meta[ids[0]].update(quality_indicator=.85, quality_indicator_source='Synthetic audit')
    hits = [RetrievalResult(query_id=qid,chunk_id=cid,retrieval_method='SEMANTIC',retrieval_score=.61,retrieval_rank=i)
            for i,cid in enumerate(ids,1)]
    for method, score in [('BM25',.7321154),('GRAPH',0.0)]:
        hits.append(RetrievalResult(query_id=qid,chunk_id=ids[0],retrieval_method=method,retrieval_score=score,retrieval_rank=1))
    pipeline = RankingPipeline()
    synthetic = StructuredPatientContext(patient_id='PRIVATE_ID_CANARY', demographics={'name':'PRIVATE_NAME_CANARY'}, symptoms={'text':'chest pain'})
    ranked = pipeline.rank(hits,evidence_metadata=meta,query_context=text,patient_context=synthetic)
    aware = 'Synthetic — chest pain, "angina"\nexertion · 心臓'
    ranked = replace(ranked, patient_aware_query=aware)
    check('Integration','Ranking to export handoff',len(ranked.rankings)==len(ids)==25 and ranked.exact_duplicates_merged==2,
          f'{len(hits)} controlled hits; {len(ranked.rankings)} ranks. No live retrieval.')

    def roundtrip(label, output, directory, limit=None):
        wanted = [expected(d,output.original_query,output.patient_aware_query) for d in output.ranked_details[:limit]]
        paths = exporter.export(output,output_dir=directory,top_k=limit)
        for path in paths.values():
            if not path.resolve().is_relative_to(run.resolve()):
                raise RuntimeError('Isolation failure')
            scanned.append(read(path))
        raw = json.loads(read(paths['json']))
        bundle = ExportBundle.model_validate(raw)
        items = raw['results']
        good = (bundle.total_results==len(items)==len(wanted) and raw['query_id']==output.query_id
                and raw['original_query']==output.original_query and raw['patient_aware_query']==output.patient_aware_query
                and raw['clinical_disclaimer']==exporter.config.clinical_disclaimer
                and set(ExportBundle.model_fields)<=set(raw)
                and all(set(ExportedRankedEvidenceItem.model_fields)<=set(item) for item in items))
        check('JSON',label+' structure',good,f'{len(items)} rows; parsed as ExportBundle')
        numeric = all(type(v) in (int,float) and math.isfinite(v) for row in items
                      for v in [row['final_rank'],*(row[k] for k in SCORES),*row['individual_retrieval_scores'].values()] if v is not None)
        check('JSON',label+' typed values',numeric and all({k:r[k] for k in FIELDS}==w for r,w in zip(items,wanted,strict=True)),
              'Direct comparison to ranking details, including source URLs, methods, component scores and order')
        with paths['csv'].open(encoding='utf8',newline='') as stream:
            reader = csv.DictReader(stream,strict=True)
            rows = list(reader)
            shape = reader.fieldnames==FIELDS and all(None not in row and None not in row.values() for row in rows)
        check('CSV',label+' header and width',shape,f'{len(reader.fieldnames)} columns; {len(rows)} logical rows')
        parsed = [csv_item(row) for row in rows]
        check('CSV',label+' typed values',len(rows)==len(wanted) and all({k:r[k] for k in FIELDS}==w for r,w in zip(parsed,wanted)),
              'Read back through ExportedRankedEvidenceItem; empty optional cells treated as null')
        same = len({r['chunk_id'] for r in items})==len(parsed)==len(items)==len(wanted)
        same = same and all(all(j[k]==c[k] for k in FIELDS) for j,c in zip(items,parsed))
        check('Both',label+' parity',same,'Compared every shared field, including rank, content and nested method scores')
        return paths, items, rows

    paths, items, rows = roundtrip('Corpus',ranked,None)
    for fmt, records in [('JSON',items),('CSV',rows)]:
        by_id = {r['chunk_id']:r for r in records}
        missing = by_id[ids[1]]
        zero = by_id[ids[0]]
        distinguish = 'graph_relevance' in missing['missing_criteria'] and missing['graph_relevance'] in (None,'')
        check(fmt,'Missing versus measured zero',distinguish and float(zero['graph_relevance'])==0,
              f"Missing graph value: {missing['graph_relevance']!r}; measured zero: {zero['graph_relevance']!r}; flags present: {'missing_criteria' in missing}")
    check('Both','Explicit quality and unavailable quality',any(i['evidence_quality']==.85 for i in items) and
          any(i['evidence_quality'] is None and not i['evidence_quality_available'] for i in items),'Presence flag checked separately')
    with tempfile.TemporaryDirectory(dir=run,prefix='probes_') as work:
        probe = Path(work)
        empty = pipeline.rank([],query_id=qid)
        roundtrip('Empty',empty,probe/'empty')
        long_text = '[SYNTHETIC TEST DATA] '+('α, "quoted"\n心臓 — naïve ≥ 5\n'*3000)+'end'
        detail = replace(ranked.ranked_details[0],content=long_text,title=None,source=None,source_url=None,document_type=None)
        single = replace(ranked,rankings=[detail.ranking],ranked_details=[detail],original_query=None,patient_aware_query=None)
        _, js, cs = roundtrip('Single sparse multiline',single,probe/'single')
        check('Both','Long, Unicode, commas, quotes, newline',js[0]['content']==cs[0]['content']==long_text and js[0]['title'] is None and cs[0]['title']=='',f'{len(long_text)} characters, null title')
        roundtrip('Top two',ranked,probe/'limited',2)
        _, js, cs = roundtrip('Repeated corpus',ranked,probe/'repeat')
        check('Both','Repeatability',js==items and cs==rows,'Compared rows without volatile bundle timestamp')

        def rejection(label, value, **kwargs):
            folder = probe/label
            status = 'accepted'
            try:
                exporter.export(value,output_dir=folder,**kwargs)
            except (ExportError,ContractValidationError) as exc:
                status = type(exc).__name__
            except Exception as exc:
                status = 'unexpected '+type(exc).__name__
            remains = len(list(folder.glob('*')))
            check('Errors',label,status in ('ExportError','ContractValidationError') and not remains,
                  f'{status}; files left: {remains}')
        rejection('Wrong object',{})
        rejection('Unsupported format',ranked,formats=['xml'])
        rejection('Mixed valid and unsupported formats',ranked,formats=['json','xml'])
        rejection('Invalid limit',ranked,top_k=0)
        rejection('Inconsistent rank and detail counts',replace(ranked,ranked_details=ranked.ranked_details[:-1]))
        rejection('Mismatched candidate',replace(single, ranked_details=[replace(detail,candidate=ranked.ranked_details[1].candidate)]))
        rejection('Reversed details',replace(ranked,ranked_details=ranked.ranked_details[::-1]))
        rejection('Mismatched query',replace(ranked,query_id='OTHER'))
        rejection('Invalid year',replace(single,ranked_details=[replace(detail,publication_year=9999)]))
        bad = probe/'Invalid directory'
        bad.write_text('Synthetic sentinel',encoding='utf8')
        rejection('Invalid directory',ranked)
        bundle = exporter.build_export_bundle(ranked)
        for fmt in ('json','csv'):
            name = 'collision.'+fmt
            target = probe/name
            target.write_text('Synthetic sentinel',encoding='utf8')
            try:
                getattr(exporter,'export_'+fmt)(bundle,output_dir=probe,filename=name)
            except ExportError:
                pass
            kept = read(target)=='Synthetic sentinel'
            check('Safety',fmt+' existing filename',kept,'Sentinel preserved' if kept else 'Exporter replaced the disposable sentinel without warning')
        real_link = os.link
        def fail_second(src, dst):
            if dst.suffix == '.csv':
                raise OSError('Second publication interrupted')
            real_link(src, dst)
        with patch('src.output.result_exporter.os.link',side_effect=fail_second):
            rejection('Second publication rollback',ranked,formats=['json','csv'])
        failed_file = probe/'interrupted.csv'
        try:
            with patch.object(exporter,'_item_to_csv_row',side_effect=OSError('Controlled interruption')):
                exporter.export_csv(bundle,output_dir=probe,filename=failed_file.name)
        except ExportError:
            check('Safety','Interrupted CSV write',not failed_file.exists() and not list(probe.glob('.export-*')),f'ExportError; partial file left: {failed_file.exists()}')
        else:
            check('Safety','Interrupted CSV write',False,'No exception')
    check('Isolation','Test output only',before==snapshot() and set(run.iterdir())==set(paths.values()),
          'Explicit test directory, production directory listing and file metadata unchanged; temporary probes removed')
    pattern = re.compile(r'PRIVATE_(?:NAME|ID)_CANARY|patient_id|patient_name|GEMINI_API_KEY|POSTGRES_PASSWORD|NEO4J_PASSWORD|postgres(?:ql)?://|neo4j\\+s://',re.I)
    check('Privacy','Outputs and logging',bool(LOG.getvalue()) and not any(pattern.search(x) for x in [*scanned,LOG.getvalue()]),
          'Structured identifier canaries and credential markers checked; not a general free-text redaction test')
    check('Privacy','Synthetic marker',all(MARKER in i['content'] for i in items),'All corpus records explicitly marked')
    passed = sum(status=='PASS' for _,_,status,_ in checks)
    failed = len(checks)-passed
    verdict = 'FAIL' if failed else 'PASS'
    summary = f'{verdict}: {passed} passed, {failed} failed, 0 skipped, 0 blocked.'
    report = ['# Batch 3.8 — JSON and CSV evidence export',summary,'## Scope and prerequisites',
              f'Python {platform.python_version()}. Offline synthetic tests of ResultExporter with RankingPipelineOutput. No database, retrieval, LLM, or knowledge-base operations.',
              *[f'- Batch 3.{i}: {line}' for i,line in enumerate(prerequisites,5)],
              'The prior malformed-input issue does not block typed ranking inputs. Integration used controlled hits, synthetic corpus metadata and an in-memory quality indicator. Isolated edge probes used temporary subdirectories and disposable files.',
              '## Configuration and interpretation',
              'Both configured formats, detailed scores, JSON disclaimer, timestamps, no default limit. Only output directory and filename template overridden. Empty output: JSON empty list and CSV header. CSV uses pipe-separated methods, JSON score maps and blank nulls. JSON bundle metadata and database query ID are not CSV columns. Retrieval scores are rounded to six places by design.',
              'Core source metadata was compared directly with ranking input. The current schema does not carry effective weights, quality indicator provenance, DOI, section or duplicate groups. Synthetic results do not verify clinical correctness.',
              *[f'- [{fmt.upper()} sample](../exports/{run.name}/{path.name})' for fmt,path in paths.items()],
              '## Executed checks','| Area | Check | Result | Observed |','|---|---|---|---|']
    report.extend(f'|{area}|{name}|{status}|{note}|' for area,name,status,note in checks)
    report.extend(['## Fixes and limits','Detailed exports carry missing_criteria and null/blank missing scores; real zeros remain numeric. Requests and ranked details are validated before writing. Publication uses no-replace hard links after staging and validation. This requires filesystem hard-link support. Rollback tests simulate handled exceptions, not power loss or process termination.'])
    (REPORTS/'batch_3_8_export_report.md').write_text('\n'.join(report)+'\n',encoding='utf8')
    print(summary)
    for area,name,status,note in checks:
        if status=='FAIL':
            print(area,name,note)
    for path in paths.values():
        print(path)
    return int(bool(failed))


if __name__=='__main__':
    raise SystemExit(main())
