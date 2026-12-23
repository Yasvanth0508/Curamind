import sys
import unittest
from unittest.mock import MagicMock,patch
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts import build_knowledge_graph as g


from src.knowledge_base.relationship_extractor import ALLOWED_RELATIONSHIP_ENDPOINTS

class GraphTests(unittest.TestCase):
    def test_types(self):
        nodes={label:{} for label in g.PROPS}
        nodes["EvidenceChunk"]["C"]={"document_id":"doc"}
        edges=[dict(source_label=a.value,target_label=b.value,relationship_type=k.value)
               for k,(a,b) in ALLOWED_RELATIONSHIP_ENDPOINTS.items()]
        queries=list(g.batches(nodes,{('Disease','D','C'):['M']},edges))
        self.assertEqual(len(queries),16)
        for label in nodes:
            self.assertTrue(any('MERGE (n:'+label in q for q,_ in queries))
        self.assertIn('mention_ids',queries[8][0])
        for q,rows in queries[9:]:
            self.assertIn('MERGE (a)-[r:'+rows[0]['relationship_type'],q)
            self.assertIn(']->(b)',q)
            self.assertIn('chunk_id: v.chunk_id',q)

    def test_constraint_failure(self):
        with self.assertRaises(ValueError):
            g.schema(MagicMock())

    def test_connection_failure(self):
        with patch.object(g,'dotenv_values',return_value={}):
            with self.assertRaises(ValueError):
                g.graph()

    def test_batch_failure(self):
        tx=MagicMock()
        tx.run.side_effect=RuntimeError('failure')
        with self.assertRaises(RuntimeError):
            g.apply(tx,({},{},[]),1)

    def test_missing_reference(self):
        tx=MagicMock()
        tx.run.return_value=[]
        for label in ('Disease','EvidenceChunk'):
            with self.assertRaises(ValueError):
                g.inspect_graph(tx,{label:{'missing':{}}},{},[],True)

    def test_duplicate_prevention(self):
        tx=MagicMock()
        row=dict(labels=['Disease'],props=dict(disease_id='D'))
        tx.run.return_value=[row,row]
        with self.assertRaises(KeyError):
            g.inspect_graph(tx,{'Disease':{'D':row['props']}},{},[],True)

    def test_idempotent_readback(self):
        tx=MagicMock()
        tx.run.return_value=[]
        for _ in range(2):
            self.assertEqual(g.inspect_graph(tx,{},{},[],True),(0,0,0))


if __name__=='__main__':
    unittest.main()
