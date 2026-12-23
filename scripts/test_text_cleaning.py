"""Offline Module 4 tests. Input fixtures are never written back."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.document_collection.text_cleaner import (
    CleaningPipeline, ClinicalTextCleaner, ProcessedDocumentValidator,
    DocumentMetadataNormalizer, TableNormalizer
)


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.job = CleaningPipeline()
        cls.doc = cls.job.read('CAD_DOC_102')
        cls.row = cls.job.rows['CAD_DOC_102']
        cls.cleaner = ClinicalTextCleaner()

    def test_unicode_and_spacing(self):
        self.assertEqual(self.cleaner.clean(' e\u0301   5\tmg\n\n  BID\x00 '),'é 5 mg\nBID')

    def test_clinical(self):
        value = 'CAD: aspirin 75 mg/day; not recommended without review. HR 0.82 (95% CI 0.7–0.9); p < 0.05.'
        self.assertEqual(self.cleaner.clean(value),value)
        self.assertEqual(self.cleaner.clean('no β-blocker; may be contraindicated'),'no β-blocker; may be contraindicated')

    def test_pdf(self):
        self.assertEqual(self.cleaner.clean('Coro\u00ad\nnary\nrisk.\nNo change.',pdf=True),'Coronary risk.\nNo change.')
        for role in ('page_header','page_footer'):
            self.assertEqual(self.cleaner.exclusion({'verified_layout_role':role},'pdf',3),role)
            self.assertIsNone(self.cleaner.exclusion({},'pdf',4))

    def test_html(self):
        self.assertEqual(self.cleaner.exclusion({'verified_layout_role':'navigation'},'html',0),'navigation')
        self.assertIsNone(self.cleaner.exclusion({'text':'Navigation'},'html',0))

    def test_merged_table(self):
        table = {'location':'/t','grids':[{'rows':[{'cells':[{'kind':'th','text':' 1.00 ',
                 'attributes':{'rowspan':'2'}}]}]}]}
        result = TableNormalizer().normalize(table,[],self.cleaner.clean)
        self.assertEqual(result['table_status'],'TABLE_REQUIRES_REVIEW')
        self.assertEqual(result['grids'],table['grids'])

    def test_span_coordinates(self):
        from src.document_collection.table_normalizer import grid_layout
        h = {'kind':'th','text':'Dose','attributes':{'colspan':'2'}}
        row = {'cells':[{'kind':'td','text':'A'},{'kind':'td','text':'B'}]}
        grid = {'rows':[{'cells':[h]},row]}
        self.assertEqual(grid_layout(grid), [[[0,0],[0,0]],[[1,0],[1,1]]])
        row['cells'].pop()
        self.assertIsNone(grid_layout(grid))

    def test_registry(self):
        sample = {'nctId':'NCT00000001','resultsSection':{'negative':False,'count':0,'date':None},
                  'description':'  not   significant '}
        after = self.cleaner.registry(sample)
        self.assertEqual(after['resultsSection'],sample['resultsSection'])
        self.assertNotIn('missing',after)
        self.assertEqual(after['nctId'],sample['nctId'])
        self.assertEqual(after['description'],'not significant')

    def test_metadata(self):
        model, extra, flags = DocumentMetadataNormalizer().normalize(self.doc,self.row,self.cleaner.clean)
        self.assertEqual(extra['subtype'],'Expert consensus')
        self.assertFalse(extra['formal_guideline'])
        self.assertFalse(extra['guideline_rubric_allowed'])
        self.assertFalse(flags)
        self.assertEqual(model['doi'],self.row['doi'])
        self.assertEqual(extra['identifiers']['pmid'],self.row['pmid'])
        missing = deepcopy(self.doc)
        missing['metadata']['document_metadata']['source'] = None
        with self.assertRaises(ValueError):
            DocumentMetadataNormalizer().normalize(missing,self.row,self.cleaner.clean)

    def test_duplicate_and_immutability(self):
        doc = deepcopy(self.doc)
        paragraphs = next(s['paragraphs'] for s in doc['sections'] if len(s['paragraphs'])>1)
        paragraphs[1]['text'] = paragraphs[0]['text']
        before = deepcopy(doc)
        result = self.cleaner.transform(doc,self.row)
        self.assertTrue(any('Repeated text' in w for w in result['cleaning_warnings']))
        self.assertEqual(before,doc)
        ProcessedDocumentValidator.validate(doc,result)
        self.assertEqual(self.cleaner.transform(doc,self.row),result)
        self.assertEqual(self.cleaner.transform(result,self.row)['sections'],result['sections'])

    def test_tampering(self):
        result = self.cleaner.transform(self.doc,self.row)
        next(p for s in result['sections'] for p in s['paragraphs'])['text'] += ' 10 mg'
        with self.assertRaises(ValueError):
            ProcessedDocumentValidator.validate(self.doc,result)


if __name__=='__main__':
    unittest.main()
