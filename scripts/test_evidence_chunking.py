"""Offline Module 5 fixtures and whole-corpus regression checks."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.document_collection.evidence_chunking import Chunker, LOG, OUT, ROOT, validate
from src.contracts import EvidenceChunk


class EvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = Chunker()

    def setUp(self):
        self.source = dict(document_metadata=dict(document_id='CAD_DOC_001', title='CAD evidence',
                           source='Fixture', source_url='https://example.org/', document_type='Clinical Guideline', publication_year=2025),
                           abstract=[], sections=[], tables=[])

    def section(self, *values, title='Recommendations', parent=None):
        sid = str(len(self.source['sections'])+1)
        paragraphs = [dict(text=v, order=int(sid)*100+i, location=f'{sid}/{i}', page=7)
                      for i,v in enumerate(values)]
        self.source['sections'].append(dict(section_id=sid, parent_id=parent,
                                           title=title, paragraphs=paragraphs))

    def test_short_recommendation(self):
        text = 'For patients with bleeding, aspirin 75 mg is not recommended.'
        self.section(text)
        chunks, refs, _ = self.engine.build(self.source)
        c = EvidenceChunk.model_validate(chunks[0])
        self.assertEqual(c.content, text)
        self.assertIsNone(c.doi)
        self.assertIn('SHORT', refs[c.chunk_id]['flags'])
        self.assertEqual(refs[c.chunk_id]['spans'][0]['page'], 7)
        self.assertEqual(c.token_count, len(self.engine.tokenizer.encode(text).ids))

    def test_order_hierarchy_and_empty(self):
        self.section('One.', 'Two.')
        self.section(title='Empty')
        self.section('Three.', title='Safety', parent='1')
        chunks, refs, _ = self.engine.build(self.source)
        self.assertEqual([c['content'] for c in chunks], ['One.\n\nTwo.', 'Three.'])
        self.assertEqual(chunks[1]['section'], 'Recommendations > Safety')
        self.assertEqual(chunks[1]['chunk_id'], 'CAD_DOC_001_CHUNK_002')
        self.assertEqual(refs[chunks[1]['chunk_id']]['overlap_tokens'], 0)

    def test_sentences(self):
        self.section('Risk is low. '*220)
        chunks, _, _ = self.engine.build(self.source)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(c['content'].endswith('.') and c['token_count']<=350 for c in chunks))

    def test_overlap(self):
        self.section('Risk is low. '*50, 'Benefit is high. '*50)
        chunks, refs, _ = self.engine.build(self.source)
        self.assertTrue(0 < refs[chunks[1]['chunk_id']]['overlap_tokens'] <= 65)
        self.assertTrue(chunks[1]['content'].startswith('Risk is low.'))

    def test_table(self):
        rows = [dict(cells=[dict(kind=k, text=v) for v in values])
                for k,values in [('th',['Group','LDL (mg/dL)']),('td',['Control','92.7'])]]
        table = dict(location='t', table_id='t', table_status='NORMALIZED', caption='At baseline',
                     grids=[dict(rows=rows)], grid_source_indices=[[[0,0],[0,1]],[[1,0],[1,1]]],
                     footnotes=[dict(text='Mean values')])
        self.source['tables'].append(table)
        chunks, refs, _ = self.engine.build(self.source)
        self.assertEqual(chunks[0]['content'], 'At baseline\nGroup | LDL (mg/dL)\nControl | 92.7\nMean values')
        self.assertEqual(refs[chunks[0]['chunk_id']]['table_id'], 't')
        self.section('Safety.')
        table['table_status'] = 'TABLE_REQUIRES_REVIEW'
        self.assertTrue(self.engine.build(self.source)[2])

    def test_registry(self):
        self.source['document_metadata']['document_type'] = 'Clinical Trial'
        self.source['registry'] = dict(protocolSection=dict(identificationModule=dict(nctId='NCT00000001'),
            eligibilityModule=dict(eligibilityCriteria='No prior PCI.')), resultsSection=dict(events={'count':0}))
        chunks, refs, _ = self.engine.build(self.source)
        self.assertEqual(len(chunks), 3)
        self.assertEqual(chunks[0]['content'], 'NCT00000001')
        self.assertIn('eligibilityCriteria', chunks[1]['section'])
        self.assertIn('resultsSection', refs[chunks[2]['chunk_id']]['location'])

    def test_invalid_parent_and_duplicates(self):
        self.section('Clinical evidence.')
        chunks, refs, _ = self.engine.build(self.source)
        for bad in [chunks*2, [dict(chunks[0], document_id='CAD_DOC_002')]]:
            with self.assertRaises((ValueError, RuntimeError)):
                validate([self.engine.doc], bad, refs, self.engine)

    def test_repeat(self):
        self.section('Risk is low. '*100)
        self.assertEqual(self.engine.build(self.source), self.engine.build(self.source))

    @unittest.skipUnless(LOG.exists(), 'Run batch for published snapshot checks')
    def test_published_snapshot(self):
        manifest = json.loads(LOG.read_bytes())
        engine = Chunker(**{k:manifest['configuration'][k] for k in ('minimum','maximum','target','overlap')})
        chunks = [json.loads(line) for line in (OUT/'chunks.jsonl').read_bytes().splitlines()]
        refs = json.loads((OUT/'chunk_metadata.json').read_bytes())
        validate(json.loads((OUT/'documents.json').read_bytes()), chunks, refs, engine)
        rebuilt = []
        for state in manifest['records']:
            source = json.loads((ROOT/state['processed_input_path']).read_bytes())
            batch, links, holds = engine.build(source)
            self.assertEqual(holds, state['holds'])
            self.assertEqual(list(links), state['chunk_ids'])
            rebuilt.extend(batch)
        self.assertEqual(rebuilt, chunks)


if __name__ == '__main__':
    unittest.main()
