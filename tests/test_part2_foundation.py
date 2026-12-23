"""Foundation verification tests for CuraMind Part 2 (Step 1)."""

from __future__ import annotations

import importlib
import tempfile
import unittest
from pathlib import Path

from dotenv import dotenv_values

from src.contracts import (
    ConfigurationError,
    CuraMindError,
    DatabaseConnectionError,
    EmbeddingConfig,
    ExportError,
    LLMConfig,
    LLMServiceError,
    RankingError,
    RankingSettingsConfig,
    RetrievalError,
    RetrievalSettingsConfig,
    load_yaml_config,
)
from src.logging_config import get_logger, setup_logging

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = PROJECT_ROOT / "config"


class TestPart2Foundation(unittest.TestCase):
    def test_part2_packages_exist_and_import(self) -> None:
        packages = [
            "knowledge_base",
            "patient_context",
            "query_processing",
            "retrieval",
            "ranking",
            "output",
        ]
        for pkg in packages:
            pkg_dir = PROJECT_ROOT / "src" / pkg
            self.assertTrue(pkg_dir.is_dir(), f"Missing Part 2 directory: {pkg_dir}")
            self.assertTrue((pkg_dir / "__init__.py").is_file())
            mod = importlib.import_module(f"src.{pkg}")
            self.assertIsNotNone(mod)

    def test_configuration_files_valid(self) -> None:
        settings = load_yaml_config(CONFIG_DIR / "settings.yaml")
        self.assertIn("database", settings)
        self.assertIn("postgres", settings["database"])
        self.assertIn("neo4j", settings["database"])
        self.assertIn("logging", settings)

        emb_cfg = EmbeddingConfig.model_validate(settings["embedding"])
        self.assertEqual(emb_cfg.dimension, 768)
        self.assertEqual(emb_cfg.distance_metric, "cosine")

        llm_cfg = LLMConfig.model_validate(settings["llm"])
        self.assertEqual(llm_cfg.model, "gemini-3.1-flash-lite")
        self.assertTrue(llm_cfg.structured_output)

        retrieval_yaml = load_yaml_config(CONFIG_DIR / "retrieval.yaml")
        ret_cfg = RetrievalSettingsConfig.model_validate(retrieval_yaml["retrieval"])
        self.assertTrue(ret_cfg.parallel_execution)
        self.assertEqual(ret_cfg.methods, ["BM25", "SEMANTIC", "GRAPH"])

        ranking_yaml = load_yaml_config(CONFIG_DIR / "ranking.yaml")
        rank_cfg = RankingSettingsConfig.model_validate(ranking_yaml["ranking"])
        self.assertEqual(rank_cfg.weights.query_relevance, 0.30)
        self.assertEqual(rank_cfg.weights.patient_relevance, 0.30)
        self.assertEqual(rank_cfg.weights.graph_relevance, 0.15)
        self.assertEqual(rank_cfg.weights.evidence_quality, 0.15)
        self.assertEqual(rank_cfg.weights.evidence_recency, 0.10)

        with self.assertRaises(ConfigurationError):
            load_yaml_config(CONFIG_DIR / "nonexistent.yaml")

    def test_env_example_placeholders(self) -> None:
        env_values = dotenv_values(PROJECT_ROOT / ".env.example")
        required_keys = {
            "POSTGRES_HOST",
            "POSTGRES_PORT",
            "POSTGRES_DB",
            "POSTGRES_USER",
            "POSTGRES_PASSWORD",
            "DATABASE_URL",
            "NEO4J_URI",
            "NEO4J_USER",
            "NEO4J_PASSWORD",
            "NEO4J_DATABASE",
            "GEMINI_API_KEY",
            "GEMINI_MODEL",
        }
        self.assertTrue(required_keys.issubset(env_values.keys()))

    def test_logging_and_error_hierarchy(self) -> None:
        for exc_cls in (
            ConfigurationError,
            DatabaseConnectionError,
            LLMServiceError,
            RetrievalError,
            RankingError,
            ExportError,
        ):
            self.assertTrue(issubclass(exc_cls, CuraMindError))

        with tempfile.TemporaryDirectory() as work:
            cfg = Path(work) / 'logging.yaml'
            cfg.write_text(f"logging:\n  log_dir: '{Path(work).as_posix()}'\n  console_enabled: false\n", encoding='utf8')
            logger = setup_logging(cfg, log_level='INFO', logger_name='curamind.isolated_test')
            try:
                get_logger('isolated_test.child').info('Part 2 Step 1 logging verification')
                self.assertIn('Part 2 Step 1 logging verification', (Path(work) / 'curamind.log').read_text(encoding='utf8'))
            finally:
                for handler in list(logger.handlers):
                    handler.close()
                    logger.removeHandler(handler)


if __name__ == "__main__":
    unittest.main()
