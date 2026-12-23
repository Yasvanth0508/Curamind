"""Module 7 offline tests; never connect to Supabase."""
import unittest
import sys
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts import populate_supabase as job
from src.contracts import StorageAlignmentError


class PopulationTests(unittest.TestCase):
    def setUp(self):
        self.batch = job.PreprocessedCorpusBatch(documents=[dict(document_id='CAD_DOC_001',title='Trial',
            document_type='RCT',source='Fixture',publication_year=2024,source_url='https://example.org')],
            chunks=[dict(document_id='CAD_DOC_001',chunk_id=f'CAD_DOC_001_CHUNK_{n:03}',content='Evidence')
                    for n in (1,2)])
        self.gen = job.EmbeddingGenerator(encoder=lambda texts:[[1.]+[0.]*767 for text in texts])
        self.rows = {c.chunk_id:(c.document_id,c.content,768,1.) for c in self.batch.chunks}
        self.docs = {'CAD_DOC_001':('Trial','RCT','Fixture',2024,None,'https://example.org')}

    def test_batch(self):
        vectors = self.gen.generate_chunk_embeddings(self.batch.chunks)
        self.assertEqual([v.chunk_id for v in vectors],list(self.rows))
        self.assertEqual(len(vectors[0].embedding),768)

    def test_blank(self):
        with self.assertRaises(ValueError):
            self.gen.generate_embedding(' ')

    def test_dimension(self):
        with self.assertRaises(StorageAlignmentError):
            self.gen.validate_dimension([1.])

    def test_invalid(self):
        with self.assertRaises(StorageAlignmentError):
            self.gen.validate_dimension([float('nan')]*768)

    def test_duplicates(self):
        self.batch.chunks.append(self.batch.chunks[0])
        with self.assertRaises(ValueError):
            job.plan(self.batch,{}, {})

    def test_resume(self):
        docs,work,counts = job.plan(self.batch,self.docs,self.rows)
        self.assertFalse(docs or work)
        self.assertEqual(counts['embeddings_skipped'],2)

    def test_missing_vector(self):
        self.rows[self.batch.chunks[0].chunk_id] = ('CAD_DOC_001','Evidence',None,None)
        self.assertEqual(job.plan(self.batch,self.docs,self.rows)[1],[(self.batch.chunks[0],False)])

    def test_update(self):
        self.rows[self.batch.chunks[0].chunk_id] = ('CAD_DOC_001','Earlier',768,1.)
        counts = job.plan(self.batch,self.docs,self.rows)[2]
        self.assertEqual(counts['embeddings_updated'],1)
        self.assertEqual(counts['chunks_updated'],1)

    def test_foreign_parent(self):
        self.rows[self.batch.chunks[0].chunk_id] = ('CAD_DOC_002','Evidence',768,1.)
        with self.assertRaises(ValueError):
            job.plan(self.batch,self.docs,self.rows)

    @patch('src.knowledge_base.database_loader.execute_values')
    def test_upserts(self,execute):
        docs,work,counts = job.plan(self.batch,{}, {})
        job.commit_batch(MagicMock(),docs,work,self.gen.generate_chunk_embeddings(self.batch.chunks))
        self.assertEqual(execute.call_count,3)
        for call in execute.call_args_list:
            self.assertIn('ON CONFLICT',call.args[1])

    @patch('src.knowledge_base.database_loader.execute_values')
    def test_transaction_failure(self,execute):
        conn = MagicMock()
        execute.side_effect = [None,None,job.psycopg2.IntegrityError()]
        docs,work,_ = job.plan(self.batch,{}, {})
        with self.assertRaises(job.psycopg2.IntegrityError):
            job.commit_batch(conn,docs,work,self.gen.generate_chunk_embeddings(self.batch.chunks))
        self.assertIs(conn.__exit__.call_args.args[0],job.psycopg2.IntegrityError)

    @patch('time.sleep')
    def test_connection_failure(self,sleep):
        action = Mock(side_effect=job.psycopg2.OperationalError())
        with self.assertRaises(job.psycopg2.OperationalError):
            job.retry(action)
        self.assertEqual(action.call_count,3)

    @patch('time.sleep')
    def test_transient(self,sleep):
        self.assertTrue(job.retry(Mock(side_effect=[job.psycopg2.OperationalError(),True])))


if __name__=='__main__':
    unittest.main()
