import unittest
from collections import Counter
from src.validation.cross_store_validator import Audit,compare


class CrossStore(unittest.TestCase):
    def test_match(self):
        self.assertEqual(compare(['a','b'],['b','a'])['coverage'],100)

    def test_missing(self):
        for store in ['Supabase chunks','Supabase embeddings','BM25 mapping','Neo4j chunks','Biomedical nodes','Clinical evidence edges']:
            audit=Audit()
            audit.compare(store,['a','b'],['a'])
            self.assertEqual(audit.tables[store]['missing'],['b'])
            self.assertEqual(audit.tables[store]['coverage'],50)
            self.assertIn(store,audit.errors)

    def test_empty(self):
        self.assertEqual(compare(['a'],[])['coverage'],0)

    def test_duplicate(self):
        self.assertEqual(compare(['a'],['a','a'])['duplicate'],['a'])

    def test_orphan(self):
        self.assertEqual(compare([('e','c')],[('bad','c')])['extra'],[('bad','c')])

    def test_metadata(self):
        audit=Audit()
        audit.fields('a',dict(title='A',doi=None),dict(title='B',doi='x'))
        self.assertEqual(len(audit.errors),1)
        self.assertEqual(len(audit.warnings),1)

    def test_counts(self):
        self.assertEqual(Counter(a=0,b=1),Counter(b=1))

    def test_dimension(self):
        audit=Audit()
        audit.fields('vector',dict(dim=768),dict(dim=512))
        self.assertTrue(audit.errors)

    def test_positions(self):
        audit=Audit()
        audit.fields('position 0',dict(chunk_id='a'),dict(chunk_id='b'))
        self.assertTrue(audit.errors)
