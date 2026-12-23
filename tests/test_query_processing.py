"""Unit tests for CuraMind Part 2, Step 3 (Gemini-based patient-aware query generation)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.contracts import (
    ContractValidationError,
    DataExchangeError,
    GeneratedQueryPayload,
    LLMServiceError,
    MedicalEntityType,
    Neo4jRelationshipType,
    StructuredPatientContext,
)
from src.query_processing.patient_aware_query_generator import PatientAwareQueryGenerator
from src.query_processing.query_processor import QueryProcessor, TemporaryQueryStore


def _synthetic_patient_json() -> dict:
    return {
        "patient_id": "550e8400-e29b-41d4-a716-446655440000",
        "demographics": {
            "name": "John Doe",
            "age": 62,
            "gender": "Male",
            "height_cm": 172.0,
            "weight_kg": 81.5,
            "bmi": 27.55,
            "additional_attributes": {"ethnicity": "South Asian"},
        },
        "symptoms": {
            "attributes": {"chest_pain": True, "breathlessness": True},
            "text": "Exertional chest pain and mild breathlessness on climbing stairs.",
        },
        "medical_history": {
            "attributes": {"hypertension": True, "diabetes": True},
            "text": "History of hypertension and type 2 diabetes mellitus.",
        },
        "medication_history": {
            "attributes": {"current_medications": ["Aspirin 75 mg"]},
            "text": "Currently taking aspirin 75 mg daily.",
        },
        "clinical_measurements": {
            "attributes": {"blood_pressure": "146/88 mmHg", "heart_rate_bpm": 78},
            "text": None,
        },
        "diagnostic_findings": {
            "attributes": None,
            "text": "Resting ECG shows nonspecific ST-T changes.",
        },
        "lifestyle_and_risk_factors": {
            "attributes": {"smoking": "current", "family_history_cad": True},
            "text": "Current smoker with family history of CAD.",
        },
    }


def _valid_gemini_response_json() -> str:
    return json.dumps(
        {
            "clinical_intent": "treatment_options",
            "selected_patient_attributes": [
                {"category": "Demographics", "key": "age", "value": "62"},
                {"category": "Demographics", "key": "gender", "value": "Male"},
                {"category": "Symptoms", "key": "symptom", "value": "chest pain"},
                {"category": "Medical History", "key": "hypertension", "value": "true"},
                {"category": "Medical History", "key": "diabetes", "value": "true"},
                {"category": "Medication History", "key": "medication", "value": "Aspirin 75 mg"},
            ],
            "bm25_keywords": [
                "coronary artery disease",
                "treatment",
                "chest pain",
                "hypertension",
                "diabetes",
                "aspirin",
            ],
            "semantic_query": (
                "What treatment options are available for coronary artery disease in a "
                "62-year-old male with chest pain, hypertension, diabetes, and current aspirin use?"
            ),
            "graph_query": {
                "entities": [
                    {"name": "Coronary Artery Disease", "type": "Disease"},
                    {"name": "Chest Pain", "type": "Symptom"},
                    {"name": "Aspirin", "type": "Medication"},
                ],
                "relationships": ["HAS_SYMPTOM", "TREATED_BY"],
                "parameters": [{"key": "patient_age_group", "value": "older_adult"}],
            },
        }
    )


class TestPatientAwareQueryGenerator(unittest.TestCase):
    def test_keyword_prompt_keeps_lookup_intent_and_omits_identifiers(self):
        patient = StructuredPatientContext.model_validate(_synthetic_patient_json())
        prompt = PatientAwareQueryGenerator().build_prompt('CAD chest pressure', patient)
        self.assertIn('descriptive evidence lookup', prompt)
        self.assertIn('empty parameters list', prompt)
        self.assertNotIn(str(patient.patient_id), prompt)
        self.assertNotIn(patient.demographics.name, prompt)

    def test_model_configuration_and_env_override(self) -> None:
        gen_default = PatientAwareQueryGenerator(llm_caller=lambda sys_p, usr_p: _valid_gemini_response_json())
        self.assertEqual(gen_default.model_name, "gemini-3.1-flash-lite")

        with patch.dict(os.environ, {"GEMINI_MODEL": "gemini-2.5-flash"}):
            gen_env = PatientAwareQueryGenerator(
                llm_caller=lambda sys_p, usr_p: _valid_gemini_response_json()
            )
            self.assertEqual(gen_env.model_name, "gemini-2.5-flash")

        gen_explicit = PatientAwareQueryGenerator(
            model_name="custom-gemini-model",
            llm_caller=lambda sys_p, usr_p: _valid_gemini_response_json(),
        )
        self.assertEqual(gen_explicit.model_name, "custom-gemini-model")

    def test_missing_api_key_raises_llm_service_error(self) -> None:
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            gen = PatientAwareQueryGenerator(api_key=None)
            gen._api_key = None
            with self.assertRaises(LLMServiceError):
                gen._get_client()

    def test_valid_generation_and_markdown_fence_handling(self) -> None:
        fenced = f"```json\n{_valid_gemini_response_json()}\n```"
        gen = PatientAwareQueryGenerator(llm_caller=lambda s, p: fenced)
        patient = StructuredPatientContext.model_validate(_synthetic_patient_json())

        result = gen.generate(
            query_id="QUERY_001",
            original_query="What treatment options are available for coronary artery disease?",
            cleaned_query="What treatment options are available for coronary artery disease?",
            patient_context=patient,
        )

        payload = result.to_retrieval_payload()
        self.assertIsInstance(payload, GeneratedQueryPayload)
        dumped = payload.model_dump(mode="json")
        self.assertEqual(set(dumped.keys()), {"query_id", "bm25_query", "semantic_query", "graph_query"})
        self.assertEqual(dumped["query_id"], "QUERY_001")
        self.assertIn("coronary artery disease", dumped["bm25_query"]["keywords"])
        self.assertEqual(dumped["graph_query"]["entities"][0]["type"], MedicalEntityType.DISEASE.value)
        self.assertIn(Neo4jRelationshipType.HAS_SYMPTOM.value, dumped["graph_query"]["relationships"])

    def test_rejects_invented_patient_attributes(self) -> None:
        hallucinated = json.loads(_valid_gemini_response_json())
        hallucinated["selected_patient_attributes"].append(
            {"category": "Medication History", "key": "allergy", "value": "Penicillin anaphylaxis"}
        )
        gen = PatientAwareQueryGenerator(llm_caller=lambda s, p: json.dumps(hallucinated))
        patient = StructuredPatientContext.model_validate(_synthetic_patient_json())

        # The invented attribute is rejected (dropped and reported); grounded output is kept.
        result = gen.generate(
            query_id="QUERY_001",
            original_query="What treatment options are available for CAD?",
            cleaned_query="What treatment options are available for CAD?",
            patient_context=patient,
        )
        self.assertEqual(gen.last_dropped_attributes, ["Medication History.allergy"])
        self.assertNotIn("allergy", result.selected_patient_attributes.get("Medication History", {}))
        self.assertEqual(result.selected_patient_attributes["Medication History"]["medication"], "Aspirin 75 mg")

    def test_contradicted_attribute_is_dropped(self) -> None:
        contradicted = json.loads(_valid_gemini_response_json())
        contradicted["selected_patient_attributes"].append(
            {"category": "Lifestyle and Risk Factors", "key": "family_history_cad", "value": "false"}
        )
        gen = PatientAwareQueryGenerator(llm_caller=lambda s, p: json.dumps(contradicted))
        patient = StructuredPatientContext.model_validate(_synthetic_patient_json())
        gen.generate(
            query_id="QUERY_001",
            original_query="What treatment options are available for CAD?",
            cleaned_query="What treatment options are available for CAD?",
            patient_context=patient,
        )
        self.assertEqual(gen.last_dropped_attributes, ["Lifestyle and Risk Factors.family_history_cad"])

    def test_rejects_unrestricted_cypher_in_parameters(self) -> None:
        unsafe = json.loads(_valid_gemini_response_json())
        unsafe["graph_query"]["parameters"] = [
            {"key": "query", "value": "MATCH (n:Disease) RETURN n"}
        ]
        gen = PatientAwareQueryGenerator(llm_caller=lambda s, p: json.dumps(unsafe))
        patient = StructuredPatientContext.model_validate(_synthetic_patient_json())

        with self.assertRaises(ContractValidationError):
            gen.generate(
                query_id="QUERY_001",
                original_query="What treatment options are available for CAD?",
                cleaned_query="What treatment options are available for CAD?",
                patient_context=patient,
            )

    def test_handles_malformed_and_incomplete_llm_responses(self) -> None:
        patient = StructuredPatientContext.model_validate(_synthetic_patient_json())

        gen_bad_json = PatientAwareQueryGenerator(llm_caller=lambda s, p: "{not valid json")
        with self.assertRaises(LLMServiceError):
            gen_bad_json.generate("QUERY_001", "CAD treatment?", "CAD treatment?", patient)

        gen_empty = PatientAwareQueryGenerator(llm_caller=lambda s, p: "   ")
        with self.assertRaises(LLMServiceError):
            gen_empty.generate("QUERY_001", "CAD treatment?", "CAD treatment?", patient)

        incomplete = json.dumps({"clinical_intent": "treatment_options", "semantic_query": "CAD?"})
        gen_incomplete = PatientAwareQueryGenerator(llm_caller=lambda s, p: incomplete)
        with self.assertRaises(ContractValidationError):
            gen_incomplete.generate("QUERY_001", "CAD treatment?", "CAD treatment?", patient)

    def test_google_genai_client_invocation_path(self) -> None:
        class _FakeResponse:
            text = _valid_gemini_response_json()

        class _FakeModels:
            def __init__(self) -> None:
                self.calls: list[dict] = []

            def generate_content(self, **kwargs):
                self.calls.append(kwargs)
                return _FakeResponse()

        class _FakeClient:
            def __init__(self) -> None:
                self.models = _FakeModels()

        fake_client = _FakeClient()
        gen = PatientAwareQueryGenerator(client=fake_client)
        patient = StructuredPatientContext.model_validate(_synthetic_patient_json())
        res = gen.generate("QUERY_001", "CAD treatment?", "CAD treatment?", patient)

        self.assertEqual(len(fake_client.models.calls), 1)
        self.assertEqual(fake_client.models.calls[0]["model"], "gemini-3.1-flash-lite")
        self.assertEqual(res.query_id, "QUERY_001")


class TestQueryProcessorAndTempStorage(unittest.TestCase):
    def test_query_cleaning_and_preserves_original_query(self) -> None:
        gen = PatientAwareQueryGenerator(llm_caller=lambda s, p: _valid_gemini_response_json())
        with tempfile.TemporaryDirectory() as tmpdir:
            store = TemporaryQueryStore(storage_mode="file", temp_dir=tmpdir)
            processor = QueryProcessor(generator=gen, temp_store=store)

            raw_query = "  What   treatment options\t are available for CAD? \n"
            result = processor.process_query(
                original_query=raw_query,
                patient_context=_synthetic_patient_json(),
            )

            self.assertEqual(result.query_id, "QUERY_001")
            self.assertEqual(result.original_query, raw_query.strip())
            self.assertEqual(result.cleaned_query, "What treatment options are available for CAD?")
            self.assertTrue(store.exists("QUERY_001"))

            loaded = processor.get_retrieval_queries("QUERY_001")
            self.assertEqual(loaded.query_id, "QUERY_001")
            self.assertEqual(loaded.bm25_query.keywords[0], "coronary artery disease")

            self.assertTrue(processor.cleanup_query("QUERY_001"))
            self.assertFalse(store.exists("QUERY_001"))

    def test_rejects_empty_query(self) -> None:
        gen = PatientAwareQueryGenerator(llm_caller=lambda s, p: _valid_gemini_response_json())
        processor = QueryProcessor(
            generator=gen, temp_store=TemporaryQueryStore(storage_mode="memory")
        )
        with self.assertRaises(ContractValidationError):
            processor.process_query("   \t\n ", _synthetic_patient_json())

    def test_retrieval_session_cleans_up_on_success_and_error(self) -> None:
        gen = PatientAwareQueryGenerator(llm_caller=lambda s, p: _valid_gemini_response_json())
        with tempfile.TemporaryDirectory() as tmpdir:
            store = TemporaryQueryStore(storage_mode="file", temp_dir=tmpdir)
            processor = QueryProcessor(generator=gen, temp_store=store)

            with processor.retrieval_session(
                original_query="What treatment options are available for CAD?",
                patient_context=_synthetic_patient_json(),
                query_id="QUERY_010",
            ) as (res, temp_payload):
                self.assertEqual(res.query_id, "QUERY_010")
                self.assertEqual(temp_payload.query_id, "QUERY_010")
                self.assertTrue((Path(tmpdir) / "QUERY_010.json").exists())

            self.assertFalse((Path(tmpdir) / "QUERY_010.json").exists())

            with self.assertRaises(RuntimeError):
                with processor.retrieval_session(
                    original_query="What treatment options are available for CAD?",
                    patient_context=_synthetic_patient_json(),
                    query_id="QUERY_011",
                ):
                    self.assertTrue((Path(tmpdir) / "QUERY_011.json").exists())
                    raise RuntimeError("Simulated retrieval failure")

            self.assertFalse((Path(tmpdir) / "QUERY_011.json").exists())
            with self.assertRaises(DataExchangeError):
                processor.get_retrieval_queries("QUERY_011")

    def test_in_memory_store_and_query_without_patient_context(self) -> None:
        no_patient_resp = json.dumps(
            {
                "clinical_intent": "general_evidence",
                "selected_patient_attributes": [],
                "bm25_keywords": ["low-dose aspirin", "chronic coronary syndrome"],
                "semantic_query": "What is the role of low-dose aspirin in chronic coronary syndromes?",
                "graph_query": {
                    "entities": [
                        {"name": "Aspirin", "type": "Medication"},
                        {"name": "Chronic Coronary Syndrome", "type": "Disease"},
                    ],
                    "relationships": ["TREATED_BY"],
                    "parameters": {},
                },
            }
        )
        gen = PatientAwareQueryGenerator(llm_caller=lambda s, p: no_patient_resp)
        store = TemporaryQueryStore(storage_mode="memory")
        processor = QueryProcessor(generator=gen, temp_store=store)

        with processor.retrieval_session(
            original_query="What is the role of low-dose aspirin in chronic coronary syndromes?",
            patient_context=None,
            query_id="QUERY_020",
        ) as (res, payload):
            self.assertIsNone(res.patient_id)
            self.assertEqual(res.selected_patient_attributes, {})
            self.assertTrue(store.exists("QUERY_020"))
            self.assertEqual(payload.graph_query.parameters, {})

        self.assertFalse(store.exists("QUERY_020"))


if __name__ == "__main__":
    unittest.main()
