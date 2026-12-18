"""Reusable logging configuration for CuraMind modules."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

DEFAULT_SETTINGS_PATH = Path(__file__).resolve().parent.parent / "config" / "settings.yaml"
DEFAULT_LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
DEFAULT_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
DEFAULT_LOG_LEVEL = "INFO"


def load_logging_config(settings_path: Path | str | None = None) -> dict[str, Any]:
    """Load logging configuration from settings.yaml with safe defaults."""
    load_dotenv()

    config_path = Path(settings_path) if settings_path else DEFAULT_SETTINGS_PATH
    logging_cfg: dict[str, Any] = {}

    if config_path.exists():
        with config_path.open("r", encoding="utf-8") as f:
            parsed = yaml.safe_load(f) or {}
            if isinstance(parsed, dict):
                logging_cfg = parsed.get("logging", {}) or {}

    env_level = os.getenv("LOG_LEVEL")
    level = (env_level or logging_cfg.get("level") or DEFAULT_LOG_LEVEL).upper()

    return {
        "level": level,
        "format": logging_cfg.get("format", DEFAULT_LOG_FORMAT),
        "date_format": logging_cfg.get("date_format", DEFAULT_DATE_FORMAT),
        "console_enabled": bool(logging_cfg.get("console_enabled", True)),
        "file_enabled": bool(logging_cfg.get("file_enabled", True)),
        "log_dir": logging_cfg.get("log_dir", "logs"),
        "log_file": logging_cfg.get("log_file", "curamind.log"),
    }


def setup_logging(
    settings_path: Path | str | None = None,
    log_level: str | None = None,
    logger_name: str = "curamind",
) -> logging.Logger:
    """Configure and return a reusable CuraMind logger."""
    cfg = load_logging_config(settings_path=settings_path)
    resolved_level_name = (log_level or cfg["level"]).upper()
    resolved_level = getattr(logging, resolved_level_name, logging.INFO)

    logger = logging.getLogger(logger_name)
    logger.setLevel(resolved_level)
    logger.propagate = False

    # Reset existing handlers to keep repeated calls idempotent.
    if logger.handlers:
        for handler in list(logger.handlers):
            handler.close()
            logger.removeHandler(handler)

    formatter = logging.Formatter(fmt=cfg["format"], datefmt=cfg["date_format"])

    if cfg["console_enabled"]:
        console_handler = logging.StreamHandler()
        console_handler.setLevel(resolved_level)
        console_handler.setFormatter(formatter)
        logger.addHandler(console_handler)

    if cfg["file_enabled"]:
        project_root = Path(__file__).resolve().parent.parent
        log_dir = Path(cfg["log_dir"])
        if not log_dir.is_absolute():
            log_dir = project_root / log_dir
        log_dir.mkdir(parents=True, exist_ok=True)

        file_handler = logging.FileHandler(log_dir / cfg["log_file"], encoding="utf-8")
        file_handler.setLevel(resolved_level)
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)

    return logger


def get_logger(name: str) -> logging.Logger:
    """Return a child logger under the curamind namespace."""
    base_logger = logging.getLogger("curamind")
    if not base_logger.handlers:
        setup_logging()
    if name == "curamind" or name.startswith("curamind."):
        return logging.getLogger(name)
    return logging.getLogger(f"curamind.{name}")
