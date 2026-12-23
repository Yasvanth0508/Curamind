import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.build_bm25_index import BM25IndexBuilder,BM25Retriever,EvidenceChunk,RetrievalError


class IndexTests(unittest.TestCase):
    def setUp(self):
        self.builder = BM25IndexBuilder()
        self.rows = [EvidenceChunk(document_id='CAD_DOC_001',chunk_id=f'CAD_DOC_001_CHUNK_{n:03}',content=text)
                     for n,text in enumerate(['Coronary artery disease','aspirin 5 mg','angina'],1)]

    def test_clinical(self):
        tokens = self.builder.tokenizer.tokenize('PCI not aspirin 5 mg 2.5% LDL-C mg/dL beta-blocker')
        self.assertEqual(tokens,'pci not aspirin 5 mg 2.5% ldl-c mg/dl beta-blocker'.split())

    def test_empty(self):
        with self.assertRaises(ValueError):
            self.builder.build_index([])
        with self.assertRaises(ValueError):
            EvidenceChunk(document_id='CAD_DOC_001',chunk_id='CAD_DOC_001_CHUNK_001',content=' ')
        with self.assertRaises(ValueError):
            self.builder.build_index([self.rows[0].model_copy(update={'content':'!!!'})])

    def test_duplicate(self):
        with self.assertRaises(ValueError):
            self.builder.build_index(self.rows*2)

    def test_repeat(self):
        left = self.builder.build_index(self.rows)
        right = self.builder.build_index(self.rows)
        self.assertEqual(left.mapping.index_to_chunk_id,[c.chunk_id for c in self.rows])
        self.assertEqual(left.index.idf,right.index.idf)
        self.assertEqual(left.tokenized_corpus,right.tokenized_corpus)

    def test_reload(self):
        with TemporaryDirectory() as tmp:
            ret = BM25Retriever()
            ret.index_path,ret.mapping_path = self.builder.save_index(self.builder.build_index(self.rows),
                Path(tmp)/'index.pkl',Path(tmp)/'mapping.json')
            self.assertEqual(ret.retrieve('test',['CAD'])[0].chunk_id,self.rows[0].chunk_id)
            self.assertEqual(ret.retrieve('test',['aspirin'])[0].chunk_id,self.rows[1].chunk_id)
            self.assertEqual(ret.retrieve('test',['xyzunknown']),[])
            with self.assertRaises(RetrievalError):
                ret.retrieve('test',[])


if __name__=='__main__':
    unittest.main()
