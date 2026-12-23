import unittest
import json
from tempfile import TemporaryDirectory
from unittest.mock import Mock
from scripts.validate_integration import *
from src.contracts import HybridRetrievalOutput, RetrievalResult


class Integration(unittest.TestCase):
    def test_context(self):
        self.assertIsNone(context({}).demographics.bmi)
        self.assertEqual(context(CASES[0][2]).demographics.bmi,24.91)
        with self.assertRaises(ValueError):
            context(dict(demographics=dict(age=-1)))

    def test_metrics(self):
        self.assertAlmostEqual(evaluate(['a','b'],{'b'})['reciprocal_rank'],0.5)

    def test_empty(self):
        with self.assertRaises(Exception):
            QueryProcessor.clean_query('  ')

    def test_service_error(self):
        processor=Mock()
        processor.process_patient_query.side_effect=TimeoutError()
        with self.assertRaises(TimeoutError):
            pipeline('audit','CAD?',None,processor,Mock(),{},None)

    def test_export(self):
        from src.contracts import QueryProcessingResult
        processor=Mock()
        processor.process_patient_query.return_value=QueryProcessingResult(query_id='audit',original_query='CAD?',cleaned_query='CAD?',clinical_intent='Evidence',bm25_query=dict(keywords=['CAD']),semantic_query='CAD evidence',graph_query={})
        hybrid=Mock()
        key='CAD_DOC_001_CHUNK_001'
        hybrid.retrieve.return_value=HybridRetrievalOutput(query_id='audit',results=[RetrievalResult(query_id='audit',document_id='CAD_DOC_001',chunk_id=key,retrieval_rank=1,retrieval_score=0.8,retrieval_method=method) for method in ['GRAPH','BM25','SEMANTIC']])
        with TemporaryDirectory(dir=ROOT) as tmp:
            with self.assertRaises(ValueError):
                pipeline('audit','CAD?',None,processor,hybrid,{},tmp)
            evidence=dict(document_id='CAD_DOC_001',chunk_id=key,content='CAD evidence.',title='Test',source='Test',source_url='https://example.org',document_type='RCT',publication_year=2025)
            result=pipeline('audit','CAD?',None,processor,hybrid,{key:evidence},tmp)
            self.assertEqual(result['ranked'],[key])
