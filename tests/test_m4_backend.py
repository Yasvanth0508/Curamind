"""M4 backend: per-method progress hook, patient-context preview, identifier blocking."""
import unittest

from src.contracts import RetrievalError
from src.retrieval.hybrid_retriever import HybridRetriever
from tests.test_api import BODY, StubEngine, client
from tests.test_retrieval import _HybridDouble, _sample_query_payload


class MethodProgressTests(unittest.TestCase):
    def hybrid(self, *doubles):
        return HybridRetriever(bm25_retriever=doubles[0], semantic_retriever=doubles[1], graph_retriever=doubles[2])  # type: ignore[arg-type]

    def test_each_method_reported_once_with_count_or_failure(self):
        bm25 = _HybridDouble()
        semantic = _HybridDouble()
        graph = _HybridDouble(error=RetrievalError('graph down'))
        seen = []
        out = self.hybrid(bm25, semantic, graph).retrieve(_sample_query_payload(),
                                                          on_method_done=lambda m, c: seen.append((m, c)))
        self.assertEqual(sorted(seen), [('BM25', 0), ('GRAPH', None), ('SEMANTIC', 0)])
        self.assertIn('GRAPH', out.failed_methods)

    def test_hook_errors_do_not_break_retrieval(self):
        def broken(method, count):
            raise RuntimeError('progress store down')
        out = self.hybrid(_HybridDouble(), _HybridDouble(), _HybridDouble()).retrieve(
            _sample_query_payload(), on_method_done=broken)
        self.assertEqual(len(out.succeeded_methods), 3)

    def test_default_behaviour_unchanged_without_hook(self):
        out = self.hybrid(_HybridDouble(), _HybridDouble(), _HybridDouble()).retrieve(_sample_query_payload())
        self.assertEqual(out.failed_methods, {})


class ContextPreviewTests(unittest.TestCase):
    def test_bmi_and_missing_groups(self):
        body = {'demographics': {'age': 58, 'height_cm': 170, 'weight_kg': 80},
                'medical_history': {'text': 'Type 2 diabetes'}}
        r = client().post('/api/v1/context/validate', json=body)
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertEqual(data['bmi'], 27.68)
        self.assertTrue(data['bmi_calculated'])
        self.assertEqual(data['provided_groups'], ['demographics', 'medical_history'])
        self.assertIn('symptoms', data['missing_categories'])
        self.assertIn('demographics.gender', data['missing_fields'])

    def test_no_bmi_without_both_measures(self):
        data = client().post('/api/v1/context/validate', json={'demographics': {'height_cm': 170}}).json()
        self.assertIsNone(data['bmi'])
        self.assertFalse(data['bmi_calculated'])

    def test_empty_context_is_all_unknown(self):
        data = client().post('/api/v1/context/validate', json={}).json()
        self.assertEqual(data['provided_groups'], [])
        self.assertEqual(len(data['missing_categories']), 7)

    def test_invalid_values_have_field_paths(self):
        r = client().post('/api/v1/context/validate', json={'demographics': {'age': 300, 'height_cm': -1}})
        self.assertEqual(r.status_code, 422)
        self.assertEqual(set(r.json()['error']['fields']), {'demographics.age', 'demographics.height_cm'})

    def test_identifiers_rejected(self):
        for body, field in (({'demographics': {'name': 'Jane Doe'}}, 'demographics.name'),
                            ({'patient_id': 'MRN-123'}, 'patient_id'),
                            ({'symptoms': {'attributes': {'Email': 'x@y.z'}}}, 'symptoms.Email')):
            r = client().post('/api/v1/context/validate', json=body)
            self.assertEqual(r.status_code, 422)
            self.assertEqual(r.json()['error']['code'], 'IDENTIFIERS_NOT_ALLOWED')
            self.assertIn(field, r.json()['error']['fields'])
            self.assertNotIn('Jane', r.text)  # never echo input

    def test_search_rejects_identifiers(self):
        engine = StubEngine()
        r = client(engine).post('/api/v1/dev/search',
                                json=dict(BODY, patient_context={'demographics': {'name': 'Jane Doe'}}))
        self.assertEqual(r.status_code, 422)
        self.assertEqual(engine.calls, [])


class DependencyFailureTests(unittest.TestCase):
    """B34: each external dependency failure maps to a specific, retry-aware error (no partial results)."""

    def service(self, processor=None, hybrid=None, records=None):
        from types import SimpleNamespace
        from src.services.search_service import EvidenceSearchService
        svc = EvidenceSearchService()
        svc._ready = True
        svc.records = records or {}
        svc.snapshot = SimpleNamespace(manifest_sha256='a' * 64, chunks=1)
        svc.processor = processor or SimpleNamespace(process_patient_query=lambda *a, **k: SimpleNamespace())
        svc.hybrid = hybrid
        return svc

    def test_gemini_failure(self):
        from types import SimpleNamespace
        from src.contracts import LLMServiceError
        from src.services.search_service import SearchUnavailable

        def boom(*args, **kwargs):
            raise LLMServiceError('Gemini timeout')
        svc = self.service(processor=SimpleNamespace(process_patient_query=boom))
        with self.assertRaises(SearchUnavailable) as ctx:
            svc.search('q', None, 5)
        self.assertEqual(ctx.exception.code, 'QUERY_GENERATION_UNAVAILABLE')

    def test_all_stores_down(self):
        from types import SimpleNamespace
        from src.services.search_service import SearchUnavailable

        def down(*args, **kwargs):
            raise RetrievalError('Supabase and Neo4j unreachable')
        svc = self.service(hybrid=SimpleNamespace(retrieve=down))
        with self.assertRaises(SearchUnavailable) as ctx:
            svc.search('q', None, 5)
        self.assertEqual(ctx.exception.code, 'RETRIEVAL_UNAVAILABLE')

    def test_unknown_evidence_rejected(self):
        from types import SimpleNamespace
        from src.services.search_service import SearchUnavailable
        hit = SimpleNamespace(chunk_id='CAD_DOC_999_CHUNK_001', document_id='CAD_DOC_999', retrieval_method='BM25')
        svc = self.service(hybrid=SimpleNamespace(retrieve=lambda *a, **k: SimpleNamespace(failed_methods={}, results=[hit])))
        with self.assertRaises(SearchUnavailable) as ctx:
            svc.search('q', None, 5)
        self.assertEqual(ctx.exception.code, 'INVALID_EVIDENCE')

    def test_stages_reported_in_order_and_can_stop_the_run(self):
        from types import SimpleNamespace
        stages = []

        def stop_at_search(name):
            stages.append(name)
            if name == 'searching':
                raise KeyboardInterrupt  # stands in for RunCancelled
        svc = self.service(hybrid=SimpleNamespace(retrieve=lambda *a, **k: self.fail('retrieval must not run')))
        with self.assertRaises(KeyboardInterrupt):
            svc.search('q', None, 5, on_stage=stop_at_search)
        self.assertEqual(stages, ['preparing', 'searching'])


if __name__ == '__main__':
    unittest.main()
