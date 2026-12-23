import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.knowledge_base.entity_extractor import RuleBasedEntityExtractor,mentions,EvidenceChunk
from src.knowledge_base.relationship_extractor import DependencyRelationshipExtractor,ExtractedRelationship


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.nlp=RuleBasedEntityExtractor(use_scispacy=True)._load_scispacy()
        cls.engine=DependencyRelationshipExtractor()

    def parse(self,text,bad=False):
        c=EvidenceChunk(document_id='CAD_DOC_001',chunk_id='CAD_DOC_001_CHUNK_001',content=text)
        doc=self.nlp(c.content)
        rows,_=mentions(c,doc)
        if bad:
            rows[0]['chunk_id']='unknown'
        return list(self.engine.candidates(c,rows+rows,doc))

    def test_types(self):
        for text,kind in [('CAD presents with angina.','HAS_SYMPTOM'),('CAD is treated with aspirin.','TREATED_BY'),
                          ('CAD is treated with PCI.','HAS_TREATMENT'),('Diabetes is associated with CAD.','ASSOCIATED_WITH'),
                          ('CAD is diagnosed by ECG.','DIAGNOSED_BY'),('PCI reduces mortality.','HAS_OUTCOME'),
                          ('Aspirin interacts with clopidogrel.','INTERACTS_WITH')]:
            with self.subTest(text=text):
                row,=self.parse(text)
                self.assertIsNone(row['rejection'])
                self.assertEqual(row['relationship_type'],kind)
                self.assertEqual(row['supporting_sentence'],text)
                self.assertIn('subj',row['syntax']['subject_dependency'])
                if text.startswith('Diabetes'):
                    self.assertEqual(row['source_label'],'Disease')

    def test_context(self):
        for text,flag in [('PCI may reduce mortality.','uncertain'),('PCI previously reduced mortality.','historical'),
                          ('If PCI reduces mortality, investigate.','conditional'),('No association was observed between diabetes and CAD.','negated'),
                          ('Family history of diabetes is associated with CAD.','family_history')]:
            row,=self.parse(text)
            self.assertTrue(row[flag])
            self.assertTrue(row['rejection'])

    def test_unsupported(self):
        self.assertFalse(self.parse('CAD. Aspirin.'))
        self.assertFalse(self.parse('ECG and smoking.'))
        self.assertTrue(self.parse('CAD and aspirin.')[0]['rejection'])
        with self.assertRaises(ValueError):
            self.parse(' ')
        with self.assertRaises(ValueError):
            self.parse('CAD and aspirin.',True)

    def test_opposition(self):
        text='PCI reduces mortality. PCI does not reduce mortality.'
        rows=self.parse(text)
        self.assertEqual(rows,self.parse(text))
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[0]['relationship_id'],rows[1]['relationship_id'])
        self.assertNotEqual(rows[0]['evidence_id'],rows[1]['evidence_id'])
        self.assertTrue(rows[1]['negated'])
        self.assertTrue(rows[1]['rejection'])

if __name__=='__main__':
    unittest.main()
