"""B33: graph-query entity alignment to the canonical graph taxonomy."""
import unittest

from src.contracts import GraphQuery, GraphQueryEntity, MedicalEntityType, Neo4jRelationshipType
from src.retrieval.graph_alignment import align_graph_query, canonical
from src.retrieval.graph_retriever import GraphRetriever
from tests.test_retrieval import _StubGraphBuilder


def query(*entities, relationships=()):
    return GraphQuery(entities=[GraphQueryEntity(name=n, type=t) for n, t in entities],
                      relationships=list(relationships), parameters={})


class AlignmentTests(unittest.TestCase):
    def test_label_and_synonym_remapped(self):
        aligned, report = align_graph_query(query(('Hypertension', MedicalEntityType.DISEASE),
                                                  ('PCI', MedicalEntityType.TREATMENT),
                                                  ('Type 2 diabetes', MedicalEntityType.DISEASE)))
        self.assertEqual([(e.name, MedicalEntityType(e.type).value) for e in aligned.entities],
                         [('Hypertension', 'RiskFactor'), ('Percutaneous coronary intervention', 'Treatment'),
                          ('Type 2 diabetes mellitus', 'RiskFactor')])
        self.assertEqual(report.remapped[0], {'from': {'name': 'Hypertension', 'type': 'Disease'},
                                              'to': {'name': 'Hypertension', 'type': 'RiskFactor'}})
        self.assertEqual(len(report.remapped), 3)

    def test_plural_and_hyphen_variants(self):
        self.assertEqual(canonical('Statins')[1], 'Statin')
        self.assertEqual(canonical('beta blockers')[1], 'Beta-blocker')

    def test_unknown_entities_kept_and_reported(self):
        original = query(('Coronary artery disease', MedicalEntityType.DISEASE), ('Ivabradine', MedicalEntityType.MEDICATION))
        aligned, report = align_graph_query(original)
        self.assertIs(aligned, original)  # nothing to change → same object
        self.assertEqual(report.unmatched, [{'name': 'Ivabradine', 'type': 'Medication'}])
        self.assertFalse(report.changed)

    def test_relationships_never_changed(self):
        original = query(('High blood pressure', MedicalEntityType.DISEASE), relationships=[Neo4jRelationshipType.HAS_TREATMENT])
        aligned, _ = align_graph_query(original)
        self.assertEqual(aligned.relationships, original.relationships)

    def test_case_only_difference_is_not_a_remap(self):
        aligned, report = align_graph_query(query(('Coronary Artery Disease', MedicalEntityType.DISEASE)))
        self.assertEqual(report.remapped, [])
        self.assertEqual(aligned.entities[0].name, 'Coronary artery disease')

    def test_duplicates_after_remap_are_merged(self):
        aligned, report = align_graph_query(query(('PCI', MedicalEntityType.TREATMENT),
                                                  ('Percutaneous coronary intervention', MedicalEntityType.TREATMENT)))
        self.assertEqual(len(aligned.entities), 1)
        self.assertEqual(report.merged, 1)


class RetrieverIntegrationTests(unittest.TestCase):
    def test_retriever_queries_with_aligned_seeds(self):
        stub = _StubGraphBuilder(rows=[])
        retriever = GraphRetriever(graph_builder=stub)  # type: ignore[arg-type]
        retriever.retrieve('QUERY_001', query(('Hypertension', MedicalEntityType.DISEASE)))
        seeds = stub.queries[0][1]['entity_specs']
        self.assertEqual(seeds, [{'name': 'hypertension', 'type': 'RiskFactor'}])

    def test_alignment_can_be_disabled(self):
        stub = _StubGraphBuilder(rows=[])
        retriever = GraphRetriever(graph_builder=stub)  # type: ignore[arg-type]
        retriever.align_entities = False
        retriever.retrieve('QUERY_001', query(('Hypertension', MedicalEntityType.DISEASE)))
        self.assertEqual(stub.queries[0][1]['entity_specs'][0]['type'], 'Disease')


if __name__ == '__main__':
    unittest.main()
