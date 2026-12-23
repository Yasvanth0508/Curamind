"""B32: export formatting and spreadsheet safety (offline)."""
import csv
import io
import json
import unittest
import uuid
from datetime import datetime, timezone

from src.services import exports


def item(rank, title, content='Passage text.'):
    return dict(rank=rank, chunk_id=f'CAD_DOC_101_CHUNK_00{rank}', document_id='CAD_DOC_101', final_score=0.912345 - rank / 10,
                retrieval_methods=['BM25', 'SEMANTIC'], ranking_factors={'query_relevance': 0.8, 'patient_relevance': None},
                item=dict(title=title, document_type='Clinical Guideline', publication_year=2025, doi='10.1/x',
                          source_url='https://example.org', section='1. Intro', content=content))


RUN = dict(id=uuid.UUID('12345678-1234-5678-1234-567812345678'), question='=HYPERLINK("http://evil")', state='completed',
           created_at=datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc), finished_at=datetime(2026, 12, 22, 10, 1, tzinfo=timezone.utc),
           original_input={'patient_context': {'demographics': {'age': 60}}}, method_status={'BM25': {'status': 'matched', 'count': 2}},
           result_meta={'snapshot': {'manifest_sha256': 'a' * 64}, 'notice': 'Relevance only.'})


class ExportTests(unittest.TestCase):
    def test_csv_order_and_formula_safety(self):
        items = [item(1, '+cmd|calc'), item(2, 'Normal title', 'Line one\nLine two with "quotes", commas')]
        rows = list(csv.reader(io.StringIO(exports.to_csv(RUN, items).decode('utf-8-sig'))))
        self.assertTrue(rows[0][0].startswith('# Research use only'))
        self.assertEqual(rows[1][1], '\'=HYPERLINK("http://evil")')  # question neutralised
        header, data = rows[2], rows[3:]
        self.assertEqual([r[header.index('rank')] for r in data], ['1', '2'])
        self.assertEqual(data[0][header.index('title')], "'+cmd|calc")
        self.assertEqual(data[1][header.index('content')], 'Line one Line two with "quotes", commas')
        self.assertEqual(data[0][header.index('final_score')], '0.8123')
        self.assertEqual(data[0][header.index('patient_relevance')], '')  # unknown stays empty, not 0
        self.assertEqual(data[0][header.index('retrieval_methods')], 'BM25;SEMANTIC')

    def test_negative_numbers_not_mangled(self):
        self.assertEqual(exports.safe_cell(-0.5), '-0.5')
        self.assertEqual(exports.safe_cell('-text'), "'-text")
        self.assertEqual(exports.safe_cell('@SUM(A1)'), "'@SUM(A1)")

    def test_json_payload(self):
        data = json.loads(exports.to_json(RUN, [item(1, 'A'), item(2, 'B')]))
        self.assertEqual([r['rank'] for r in data['results']], [1, 2])
        self.assertEqual(data['patient_context'], {'demographics': {'age': 60}})
        self.assertIn('not a measure of clinical correctness', data['disclaimer'])

    def test_filename_is_sanitised(self):
        self.assertEqual(exports.filename(RUN, 'csv'), 'curamind-search-12345678-20261222-1001.csv')


if __name__ == '__main__':
    unittest.main()
