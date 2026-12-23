"""Isolated in-memory fixtures; no corpus or network writes."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.document_collection.corpus_validator import Audit, DocumentMetadata, sha


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.audit = Audit()
        self.key = 'CAD_DOC_001'
        self.doc = dict(document_id=self.key,title='Trial',source='Fixture',publication_year=2025,
                        source_url='https://example.org',document_type='RCT')
        content = 'No benefit was observed. '*25+'No excess bleeding.'
        self.row = dict(self.doc,content=content,chunk_id=self.key+'_CHUNK_001',section='Results',
                        chunk_index=0,token_count=self.audit.engine.count(content))
        self.docs = {self.key:self.doc}
        self.refs = {self.row['chunk_id']:dict(content_sha256=sha(content.encode()))}

    def codes(self):
        return {f['code'] for f in self.audit.findings}

    def test_valid_document(self):
        self.assertTrue(self.audit.model(DocumentMetadata,self.doc,'sample'))

    def test_required_field(self):
        self.doc.pop('title')
        self.assertIsNone(self.audit.model(DocumentMetadata,self.doc,'sample'))

    def test_type(self):
        self.doc['document_type'] = 'Unknown'
        self.assertIsNone(self.audit.model(DocumentMetadata,self.doc,'sample'))

    def test_repeated_document(self):
        self.audit.index([self.doc,self.doc],'test')
        self.assertIn('DUPLICATE_DOCUMENT_ID',self.codes())

    def test_same_doi(self):
        self.assertEqual(self.audit.duplicates({'a':{'doi':'10.1234/X'},'b':{'doi':'10.1234/x'}},['doi'],'source'),2)

    def test_valid_chunk(self):
        self.audit.inspect_chunks(self.docs,[self.row],self.refs)
        self.assertFalse(self.audit.findings)

    def test_missing_content(self):
        self.row.pop('content')
        self.audit.chunk(self.row,self.docs,0,1)
        self.assertIn('EvidenceChunk',self.codes())

    def test_bad_id(self):
        self.audit.chunk(dict(self.row,chunk_id='invalid'),self.docs,0,1)
        self.assertIn('EvidenceChunk',self.codes())

    def test_duplicate_chunk(self):
        self.audit.inspect_chunks(self.docs,[self.row]*2,self.refs)
        self.assertIn('DUPLICATE_CHUNK_ID',self.codes())

    def test_bad_parent(self):
        self.audit.chunk(dict(self.row,document_id='CAD_DOC_002'),self.docs,0,1)
        self.assertIn('EvidenceChunk',self.codes())

    def test_orphan(self):
        self.audit.chunk(self.row,{},0,1)
        self.assertIn('ORPHAN',self.codes())

    def test_count(self):
        self.audit.chunk(dict(self.row,token_count=9),self.docs,0,1)
        self.assertIn('TOKEN_COUNT',self.codes())

    def test_metadata(self):
        self.audit.chunk(dict(self.row,title='Other'),self.docs,0,1)
        self.assertIn('PARENT_METADATA',self.codes())

    def test_missing_manifest_entry(self):
        self.audit.same_ids(self.docs,{},'download')
        self.assertIn('MISSING_ENTRY',self.codes())

    def test_cross_manifest(self):
        self.audit.same_ids(self.docs,{'CAD_DOC_002'},'processing')
        self.assertEqual(self.codes(),{'MISSING_ENTRY','UNEXPECTED_ENTRY'})

    def test_empty(self):
        self.audit.inspect_chunks({},[],{})
        self.assertIn('EMPTY_CORPUS',self.codes())

    def test_partial(self):
        self.docs['CAD_DOC_002'] = dict(self.doc,document_id='CAD_DOC_002')
        self.audit.inspect_chunks(self.docs,[self.row],self.refs)
        self.assertIn('MISSING_ENTRY',self.codes())


if __name__=='__main__':
    unittest.main()
