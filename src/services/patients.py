"""Owner-scoped patients (synthetic cases) and their chat sessions.

A clinician enters a patient's structured context once; every query asked in one of that patient's
sessions reuses it. Runs keep a snapshot of the context they used, so editing the patient later never
changes earlier answers. All access goes through `AppDatabase.as_user`, so Row Level Security decides
visibility and another user's patient is indistinguishable from a missing one (404).
"""
from __future__ import annotations

import re
import uuid
from typing import Any

import psycopg2.extras

from src.services.app_db import AppDatabase
from src.services.runs import ACTIVE, RunError, count_context_groups

# Case labels are free text ("62M, stable angina"), so they are screened for direct identifiers.
LABEL_IDENTIFIER_PATTERNS = (
    (re.compile(r'[\w.+-]+@[\w-]+\.[\w.]+'), 'an email address'),
    (re.compile(r'(?:\+?\d[\s-]?){8,}'), 'a phone or record number'),
    (re.compile(r'\b\d{6,}\b'), 'a record number'),
    (re.compile(r'\b\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4}\b'), 'a date'),
)


def label_problem(label: str) -> str | None:
    for pattern, what in LABEL_IDENTIFIER_PATTERNS:
        if pattern.search(label):
            return f'The case label looks like it contains {what}. Use a synthetic label such as "62M, stable angina".'
    return None


def _uuid(value: str, what: str) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        raise RunError(404, 'NOT_FOUND', f'{what} not found.') from None


def context_groups_of(context: dict | None) -> int:
    return count_context_groups(context)


def _audit(cur, user_id: str, action: str, status: str = 'ok') -> None:
    cur.execute('INSERT INTO curamind.audit_events (owner_id, action, status) VALUES (%s, %s, %s)',
                (user_id, action, status))


class PatientStore:
    def __init__(self, db: AppDatabase):
        self.db = db

    # ------------------------------------------------------------------ patients
    def list(self, user_id: str) -> list[dict]:
        """Patients by latest activity (context edit or newest session)."""
        with self.db.as_user(user_id) as cur:
            cur.execute("""SELECT p.*, coalesce(s.sessions, 0) AS sessions,
                                  greatest(p.updated_at, s.last_session_at) AS last_activity_at
                             FROM curamind.patients p
                             LEFT JOIN LATERAL (SELECT count(*) AS sessions, max(updated_at) AS last_session_at
                                                  FROM curamind.sessions WHERE patient_id = p.id) s ON true
                            ORDER BY last_activity_at DESC, p.id DESC""")
            return [dict(r) for r in cur.fetchall()]

    def create(self, user_id: str, *, label: str, context: dict) -> dict:
        label = label.strip()
        if problem := label_problem(label):
            raise RunError(422, 'IDENTIFIER_IN_LABEL', problem)
        with self.db.as_user(user_id) as cur:
            cur.execute("""INSERT INTO curamind.patients (owner_id, label, context) VALUES (%s, %s, %s)
                           RETURNING *, 0 AS sessions, updated_at AS last_activity_at""",
                        (user_id, label, psycopg2.extras.Json(context)))
            patient = dict(cur.fetchone())
            _audit(cur, user_id, 'patient.create')
            return patient

    def _fetch(self, cur, patient_id: str) -> dict:
        cur.execute("""SELECT p.*, (SELECT count(*) FROM curamind.sessions s WHERE s.patient_id = p.id) AS sessions,
                              p.updated_at AS last_activity_at
                         FROM curamind.patients p WHERE p.id = %s""", (_uuid(patient_id, 'Patient'),))
        row = cur.fetchone()
        if row is None:
            raise RunError(404, 'NOT_FOUND', 'Patient not found.')
        return dict(row)

    def get(self, user_id: str, patient_id: str) -> dict:
        with self.db.as_user(user_id) as cur:
            return self._fetch(cur, patient_id)

    def update(self, user_id: str, patient_id: str, *, label: str | None = None, context: dict | None = None) -> dict:
        with self.db.as_user(user_id) as cur:
            patient = self._fetch(cur, patient_id)
            sets, params = [], []
            if label is not None and label.strip() != patient['label']:
                label = label.strip()
                if problem := label_problem(label):
                    raise RunError(422, 'IDENTIFIER_IN_LABEL', problem)
                sets.append('label = %s')
                params.append(label)
            if context is not None and context != patient['context']:
                # New version: later queries use it; earlier runs keep their own snapshot.
                sets += ['context = %s', 'context_version = context_version + 1']
                params.append(psycopg2.extras.Json(context))
            if sets:
                cur.execute(f"UPDATE curamind.patients SET {', '.join(sets)}, updated_at = now() WHERE id = %s",
                            (*params, patient['id']))
                _audit(cur, user_id, 'patient.update')
            return self._fetch(cur, patient_id)

    def _ensure_idle(self, cur, column: str, value: str, what: str) -> None:
        cur.execute(f"SELECT count(*) AS active FROM curamind.runs WHERE {column} = %s AND state IN %s", (value, ACTIVE))
        if cur.fetchone()['active']:
            raise RunError(409, 'RUN_ACTIVE', f'A search is still running in this {what}. Wait for it or cancel it first.')

    def delete(self, user_id: str, patient_id: str) -> None:
        with self.db.as_user(user_id) as cur:
            patient = self._fetch(cur, patient_id)
            self._ensure_idle(cur, 'patient_id', patient['id'], 'patient')
            _audit(cur, user_id, 'patient.delete')
            cur.execute('DELETE FROM curamind.patients WHERE id = %s', (patient['id'],))

    # ------------------------------------------------------------------ sessions
    def list_sessions(self, user_id: str, patient_id: str) -> list[dict]:
        with self.db.as_user(user_id) as cur:
            patient = self._fetch(cur, patient_id)
            cur.execute("""SELECT s.*, (SELECT count(*) FROM curamind.runs r WHERE r.session_id = s.id) AS queries
                             FROM curamind.sessions s WHERE s.patient_id = %s
                            ORDER BY s.updated_at DESC, s.id DESC""", (patient['id'],))
            return [dict(r) for r in cur.fetchall()]

    def create_session(self, user_id: str, patient_id: str, title: str | None = None) -> dict:
        with self.db.as_user(user_id) as cur:
            patient = self._fetch(cur, patient_id)
            cur.execute("""INSERT INTO curamind.sessions (owner_id, patient_id, title) VALUES (%s, %s, %s)
                           RETURNING *, 0 AS queries""", (user_id, patient['id'], (title or '').strip() or None))
            session = dict(cur.fetchone())
            _audit(cur, user_id, 'session.create')
            return session

    def _fetch_session(self, cur, session_id: str) -> dict:
        cur.execute("""SELECT s.*, (SELECT count(*) FROM curamind.runs r WHERE r.session_id = s.id) AS queries
                         FROM curamind.sessions s WHERE s.id = %s""", (_uuid(session_id, 'Session'),))
        row = cur.fetchone()
        if row is None:
            raise RunError(404, 'NOT_FOUND', 'Session not found.')
        return dict(row)

    def get_session(self, user_id: str, session_id: str) -> tuple[dict, dict, list[dict], dict[str, list[dict]]]:
        """Session, its patient, its runs (oldest first) and the top-3 result preview of each run."""
        with self.db.as_user(user_id) as cur:
            session = self._fetch_session(cur, session_id)
            patient = self._fetch(cur, str(session['patient_id']))
            cur.execute("""SELECT * FROM curamind.runs WHERE session_id = %s
                            ORDER BY created_at, id""", (session['id'],))
            runs = [dict(r) for r in cur.fetchall()]
            previews: dict[str, list[dict]] = {}
            ids = [r['id'] for r in runs if r['state'] in ('completed', 'partial')]
            if ids:
                cur.execute("""SELECT run_id, rank, chunk_id, item FROM curamind.run_items
                                WHERE run_id = ANY(%s::uuid[]) AND rank <= 3 ORDER BY run_id, rank""",
                            ([str(i) for i in ids],))
                for row in cur.fetchall():
                    previews.setdefault(str(row['run_id']), []).append(dict(row))
            return session, patient, runs, previews

    def rename_session(self, user_id: str, session_id: str, title: str) -> dict:
        with self.db.as_user(user_id) as cur:
            session = self._fetch_session(cur, session_id)
            cur.execute('UPDATE curamind.sessions SET title = %s WHERE id = %s', (title.strip() or None, session['id']))
            return self._fetch_session(cur, session_id)

    def delete_session(self, user_id: str, session_id: str) -> None:
        with self.db.as_user(user_id) as cur:
            session = self._fetch_session(cur, session_id)
            self._ensure_idle(cur, 'session_id', session['id'], 'session')
            _audit(cur, user_id, 'session.delete')
            cur.execute('DELETE FROM curamind.sessions WHERE id = %s', (session['id'],))

    def context_for_session(self, user_id: str, session_id: str) -> tuple[str, str, dict, int]:
        """(session_id, patient_id, context, context_version) used to start a query in this session."""
        with self.db.as_user(user_id) as cur:
            session = self._fetch_session(cur, session_id)
            patient = self._fetch(cur, str(session['patient_id']))
            return str(session['id']), str(patient['id']), patient['context'] or {}, patient['context_version']


def touch_session(cur: Any, session_id: str, question: str) -> None:
    """Mark activity and give an untitled session its first question as title."""
    cur.execute("""UPDATE curamind.sessions SET updated_at = now(), title = coalesce(title, left(%s, 160))
                    WHERE id = %s""", (question, session_id))
