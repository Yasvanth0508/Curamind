"""Live tests for patients and sessions against the Supabase TEST project (opt-in: CURAMIND_LIVE_DB_TESTS=1).

Covers: context entered once and reused by every session query, context snapshots per run, 30-day
session retention, owner isolation (RLS), identifier screening of labels and cascade deletion.
"""
import unittest
import uuid
from datetime import timedelta

from src.services.patients import PatientStore, label_problem
from src.services.runs import RunError
from tests import test_runs_live as base

CONTEXT = {'demographics': {'age': 62, 'gender': 'male'},
           'medical_history': {'conditions': ['type 2 diabetes', 'stable angina']}}


class ContextGroupCountTest(unittest.TestCase):
    def test_empty_groups_do_not_count(self):
        from src.services.runs import count_context_groups
        stored = {'demographics': {'additional_attributes': {}}, 'symptoms': {'text': 'chest pain'}, 'medical_history': {},
                  'clinical_measurements': {'attributes': {'ldl_mg_dl': 130}}, 'missing_fields': []}
        self.assertEqual(count_context_groups(stored), 2)
        self.assertEqual(count_context_groups(None), 0)


class LabelScreeningTest(unittest.TestCase):
    """Offline: case labels must not carry direct identifiers."""

    def test_rejects_identifier_like_labels(self):
        for label in ('jane@example.com', 'MRN 12345678', '+44 7700 900123', 'seen 12/03/2024'):
            self.assertIsNotNone(label_problem(label), label)

    def test_accepts_synthetic_labels(self):
        for label in ('62M, stable angina', 'Case A – post-PCI, HBR', '45F diabetic, LDL 3.4'):
            self.assertIsNone(label_problem(label), label)


@unittest.skipUnless(base.LIVE, 'set CURAMIND_LIVE_DB_TESTS=1 to run against the Supabase test project')
class PatientSessionLiveTest(base.LiveFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.patients = PatientStore(cls.db)

    def setUp(self):
        super().setUp()
        with self.admin.cursor() as cur:
            cur.execute('DELETE FROM curamind.patients WHERE owner_id = ANY(%s::uuid[])', (self.users,))

    def ask(self, session_id: str, question: str = base.QUESTION, user: int = 0) -> dict:
        sid, _pid, context, version = self.patients.context_for_session(self.users[user], session_id)
        run, _ = self.repo.create(self.users[user], question=question, patient_context=context, top_k=5,
                                  request_key=uuid.uuid4().hex, session_id=sid, context_version=version)
        return run

    def test_context_entered_once_is_used_by_every_session_query(self):
        a = self.users[0]
        patient = self.patients.create(a, label='62M, stable angina', context=CONTEXT)
        first = self.patients.create_session(a, str(patient['id']))
        second = self.patients.create_session(a, str(patient['id']))
        runs = []
        for session_id, question in ((first['id'], base.QUESTION), (first['id'], 'Statin intensity?'), (second['id'], base.QUESTION)):
            runs.append(self.ask(str(session_id), question))
            self.assertEqual(self.worker.run_once(), 'completed')  # at most 2 active searches per user
        for run in runs:
            self.assertEqual(run['original_input']['patient_context'], CONTEXT)
            self.assertEqual(str(run['patient_id']), str(patient['id']))  # bound by the database trigger
            self.assertEqual(run['context_version'], 1)
            self.assertAlmostEqual((run['expires_at'] - run['created_at']).total_seconds(),
                                   timedelta(days=30).total_seconds(), delta=5)
        session, owner_patient, session_runs, _ = self.patients.get_session(a, str(first['id']))
        self.assertEqual([r['question'] for r in session_runs], [base.QUESTION, 'Statin intensity?'])
        self.assertEqual(session['title'], base.QUESTION[:160])  # untitled session takes its first question
        self.assertEqual(owner_patient['label'], '62M, stable angina')
        self.assertEqual([s['queries'] for s in self.patients.list_sessions(a, str(patient['id']))].count(2), 1)

    def test_worker_searches_with_the_patient_context(self):
        a = self.users[0]
        patient = self.patients.create(a, label='Case B', context=CONTEXT)
        session = self.patients.create_session(a, str(patient['id']))
        seen = []
        original = self.engine.search
        self.engine.search = lambda q, ctx, k, **kw: (seen.append(ctx), original(q, ctx, k, **kw))[1]
        self.ask(str(session['id']))
        self.assertEqual(self.worker.run_once(), 'completed')
        self.assertEqual(seen, [CONTEXT])
        _, _, runs, previews = self.patients.get_session(a, str(session['id']))
        self.assertEqual(len(previews[str(runs[0]['id'])]), 2)

    def test_editing_context_versions_it_and_keeps_earlier_snapshots(self):
        a = self.users[0]
        patient = self.patients.create(a, label='Case C', context=CONTEXT)
        session = self.patients.create_session(a, str(patient['id']))
        before = self.ask(str(session['id']))
        self.assertEqual(self.worker.run_once(), 'completed')
        updated = {**CONTEXT, 'demographics': {'age': 63, 'gender': 'male'}}
        edited = self.patients.update(a, str(patient['id']), context=updated)
        self.assertEqual(edited['context_version'], 2)
        after = self.ask(str(session['id']), 'Follow-up question?')
        self.assertEqual(self.repo.get(a, before['id'])['original_input']['patient_context'], CONTEXT)
        self.assertEqual(after['original_input']['patient_context'], updated)
        self.assertEqual(after['context_version'], 2)

    def test_other_users_cannot_see_or_use_a_patient(self):
        a, b = self.users
        patient = self.patients.create(a, label='Case D', context=CONTEXT)
        session = self.patients.create_session(a, str(patient['id']))
        self.assertEqual(self.patients.list(b), [])
        for action in (lambda: self.patients.get(b, str(patient['id'])),
                       lambda: self.patients.get_session(b, str(session['id'])),
                       lambda: self.patients.create_session(b, str(patient['id'])),
                       lambda: self.patients.update(b, str(patient['id']), label='taken'),
                       lambda: self.patients.delete(b, str(patient['id'])),
                       lambda: self.ask(str(session['id']), user=1)):
            with self.assertRaises(RunError) as caught:
                action()
            self.assertEqual(caught.exception.status, 404)

    def test_label_with_identifier_is_rejected(self):
        with self.assertRaises(RunError) as caught:
            self.patients.create(self.users[0], label='MRN 12345678', context=CONTEXT)
        self.assertEqual(caught.exception.code, 'IDENTIFIER_IN_LABEL')

    def test_delete_is_blocked_while_running_then_cascades(self):
        a = self.users[0]
        patient = self.patients.create(a, label='Case E', context=CONTEXT)
        session = self.patients.create_session(a, str(patient['id']))
        run = self.ask(str(session['id']))
        with self.assertRaises(RunError) as caught:
            self.patients.delete(a, str(patient['id']))
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(self.worker.run_once(), 'completed')
        self.patients.delete(a, str(patient['id']))
        with self.admin.cursor() as cur:
            cur.execute('SELECT count(*) FROM curamind.runs WHERE id = %s', (run['id'],))
            self.assertEqual(cur.fetchone()[0], 0)
            cur.execute('SELECT count(*) FROM curamind.sessions WHERE id = %s', (session['id'],))
            self.assertEqual(cur.fetchone()[0], 0)

    def test_unsaving_a_session_run_keeps_session_retention(self):
        a = self.users[0]
        patient = self.patients.create(a, label='Case F', context=CONTEXT)
        session = self.patients.create_session(a, str(patient['id']))
        run = self.ask(str(session['id']))
        self.assertEqual(self.worker.run_once(), 'completed')
        from src.services.runs import RunHistory
        history = RunHistory(self.repo)
        history.set_saved(a, str(run['id']), True)
        unsaved = history.set_saved(a, str(run['id']), False)
        self.assertGreater((unsaved['expires_at'] - unsaved['created_at']).days, 28)


if __name__ == '__main__':
    unittest.main()
