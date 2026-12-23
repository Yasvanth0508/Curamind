import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.knowledge_base.entity_extractor import RuleBasedEntityExtractor,mentions,EvidenceChunk


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.nlp = RuleBasedEntityExtractor(use_scispacy=True)._load_scispacy()

    def find(self,text):
        chunk = EvidenceChunk(chunk_id='CAD_DOC_001_CHUNK_001',document_id='CAD_DOC_001',content=text)
        return mentions(chunk,self.nlp(text))[0]

    def test_model(self):
        self.assertIn('ner',self.nlp.pipe_names)
        self.assertEqual(self.find('Aspirin for coronary artery disease.')[0]['source_method'],'scispacy')

    def test_types(self):
        rows = self.find('CAD, chest pain, aspirin, PCI, smoking, ECG and mortality.')
        self.assertEqual(len({r['label'] for r in rows}),7)

    def test_duplicates(self):
        text = 'CAD and coronary artery disease. CAD.'
        rows = self.find(text)
        self.assertEqual(len(rows),3)
        self.assertEqual(len({r['entity_id'] for r in rows}),1)
        self.assertEqual(len({r['mention_id'] for r in rows}),3)
        self.assertEqual(rows,self.find(text))
        for r in rows:
            self.assertEqual(text[r['start']:r['end']],r['original_text'])
            self.assertEqual(r['document_id'],'CAD_DOC_001')

    def test_context(self):
        for prefix,flag in [('no history of','negated'),('possible','uncertain'),('prior','historical'),
                            ('family history of','family_history'),('if','conditional'),('confirmed','explicit_confirmation')]:
            self.assertTrue(self.find(prefix+' MI.')[0][flag])
        self.assertFalse(self.find('No history of MI.')[0]['explicit_confirmation'])

    def test_invalid(self):
        self.assertFalse(self.find('Protein synthesis.'))
        for item in (' ',None):
            with self.assertRaises(ValueError):
                self.find(item)


if __name__=='__main__':
    unittest.main()
