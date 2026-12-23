"""Run exports (B32): JSON and spreadsheet-safe CSV in the exact on-screen order."""
from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timezone

FACTORS = ('query_relevance', 'patient_relevance', 'graph_relevance', 'evidence_quality', 'evidence_recency')
COLUMNS = ['rank', 'final_score', 'title', 'document_type', 'publication_year', 'source', 'section', 'doi', 'source_url',
           'retrieval_methods', *FACTORS, 'chunk_id', 'document_id', 'content']
FORMULA_START = ('=', '+', '-', '@', '\t', '\r')
DISCLAIMER = ('Research use only. Relevance scores describe how well each passage matches the search; they are not a '
              'measure of clinical correctness or a recommendation.')


def safe_cell(value) -> str:
    """Neutralise spreadsheet formula injection (CWE-1236) and flatten line breaks."""
    if value is None:
        return ''
    text = str(value)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return text
    text = text.replace('\r\n', ' ').replace('\n', ' ').replace('\r', ' ')
    return "'" + text if text.startswith(FORMULA_START) else text


def flat_rows(items: list[dict]) -> list[dict]:
    rows = []
    for item in items:
        info = item['item']
        factors = item.get('ranking_factors') or {}
        rows.append({
            'rank': item['rank'], 'final_score': round(float(item['final_score']), 4),
            'title': info.get('title'), 'document_type': info.get('document_type'),
            'publication_year': info.get('publication_year'), 'source': info.get('source'),
            'section': info.get('section'), 'doi': info.get('doi'), 'source_url': info.get('source_url'),
            'retrieval_methods': ';'.join(item['retrieval_methods']),
            **{f: factors.get(f) for f in FACTORS},
            'chunk_id': item['chunk_id'], 'document_id': item['document_id'], 'content': info.get('content'),
        })
    return rows


def filename(run: dict, extension: str) -> str:
    stamp = (run.get('finished_at') or run['created_at']).astimezone(timezone.utc).strftime('%Y%m%d-%H%M')
    return f"curamind-search-{str(run['id'])[:8]}-{stamp}.{extension}"


def to_json(run: dict, items: list[dict]) -> bytes:
    meta = run.get('result_meta') or {}
    payload = {
        'run_id': str(run['id']), 'question': run.get('question'), 'state': run['state'],
        'created_at': run['created_at'].isoformat(),
        'finished_at': run['finished_at'].isoformat() if run.get('finished_at') else None,
        'exported_at': datetime.now(timezone.utc).isoformat(),
        'patient_context': (run.get('original_input') or {}).get('patient_context'),
        'methods': run.get('method_status'), 'snapshot': meta.get('snapshot'),
        'total_results': len(items), 'disclaimer': DISCLAIMER, 'notice': meta.get('notice'),
        'results': flat_rows(items),
    }
    return json.dumps(payload, ensure_ascii=False, indent=2).encode('utf-8')


def to_csv(run: dict, items: list[dict]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, quoting=csv.QUOTE_MINIMAL, lineterminator='\r\n')
    writer.writerow(['# ' + DISCLAIMER])
    writer.writerow(['# Question', safe_cell(run.get('question'))])
    writer.writerow(COLUMNS)
    for row in flat_rows(items):
        writer.writerow([safe_cell(row[c]) for c in COLUMNS])
    return ('\ufeff' + buffer.getvalue()).encode('utf-8')  # BOM so Excel reads UTF-8
