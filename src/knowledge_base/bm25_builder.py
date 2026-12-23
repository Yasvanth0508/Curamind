"""BM25 keyword index construction, serialization, and mapping infrastructure.

Provides configurable clinical tokenization, rank_bm25 index building,
chunk_mapping.json serialization/validation, and incremental update interfaces
aligned with Docs/DB-design.md. Does not build any index automatically.
"""

from __future__ import annotations

import json
import pickle
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from rank_bm25 import BM25Okapi

from src.contracts import (
    BM25ChunkMapping,
    ConfigurationError,
    DataExchangeError,
    EvidenceChunk,
    StorageAlignmentError,
    load_yaml_config,
)
from src.logging_config import get_logger

DEFAULT_SETTINGS_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "settings.yaml"
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

logger = get_logger("knowledge_base.bm25_builder")

PUNCTUATION_PATTERN = re.compile(r"[^\w\s-]")
WHITESPACE_PATTERN = re.compile(r"\s+")


@dataclass(frozen=True)
class BM25Config:
    """Configuration for BM25 tokenization and serialized storage."""

    k1: float
    b: float
    lowercase: bool
    remove_punctuation: bool
    min_token_length: int
    index_path: Path
    mapping_path: Path

    @classmethod
    def from_settings(cls, settings_path: Path | str | None = None) -> BM25Config:
        cfg_path = Path(settings_path) if settings_path else DEFAULT_SETTINGS_PATH
        settings = load_yaml_config(cfg_path)
        bm25_cfg = settings.get("bm25")
        if not isinstance(bm25_cfg, dict):
            raise ConfigurationError("Missing 'bm25' section in settings.yaml.")

        def _resolve(rel_or_abs: str) -> Path:
            p = Path(rel_or_abs)
            return p if p.is_absolute() else PROJECT_ROOT / p

        return cls(
            k1=float(bm25_cfg.get("k1", 1.5)),
            b=float(bm25_cfg.get("b", 0.75)),
            lowercase=bool(bm25_cfg.get("lowercase", True)),
            remove_punctuation=bool(bm25_cfg.get("remove_punctuation", True)),
            min_token_length=int(bm25_cfg.get("min_token_length", 2)),
            index_path=_resolve(bm25_cfg.get("index_path", "storage/bm25/bm25_index.pkl")),
            mapping_path=_resolve(bm25_cfg.get("mapping_path", "storage/bm25/chunk_mapping.json")),
        )


class BM25Tokenizer:
    """Configurable clinical text tokenizer for BM25 indexing and querying."""

    def __init__(
        self,
        lowercase: bool = True,
        remove_punctuation: bool = True,
        min_token_length: int = 2,
    ) -> None:
        self.lowercase = lowercase
        self.remove_punctuation = remove_punctuation
        self.min_token_length = min_token_length

    def tokenize(self, text: str) -> list[str]:
        """Tokenize clinical text into normalized lexical terms."""
        processed = text.lower() if self.lowercase else text
        if self.remove_punctuation:
            # Keep dose decimals, percentages, compound units and hyphenated terms.
            tokens = re.findall(r'\d+(?:\.\d+)?%?|[^\W\d_]+(?:[-/][\w]+)+|[\w]+', processed)
        else:
            tokens = processed.split()
        result = [t for t in tokens if len(t)>=self.min_token_length or t[0].isdigit()]
        if self.lowercase:
            for phrase, alias in (('coronary artery disease','cad'),
                                  ('percutaneous coronary intervention','pci'),
                                  ('coronary artery bypass grafting','cabg'),
                                  ('dual antiplatelet therapy','dapt'),
                                  ('myocardial infarction','mi')):
                if alias not in result and re.search(r'\b'+phrase+r'\b', ' '.join(result)):
                    result.append(alias)
        return result


@dataclass
class BM25ArtifactBundle:
    """In-memory representation of serialized BM25 index + chunk_id mapping."""

    index: BM25Okapi
    tokenized_corpus: list[list[str]]
    mapping: BM25ChunkMapping


class BM25IndexBuilder:
    """Builds, serializes, loads, and updates rank_bm25 indexes."""

    def __init__(
        self,
        config: BM25Config | None = None,
        tokenizer: BM25Tokenizer | None = None,
        settings_path: Path | str | None = None,
    ) -> None:
        self.config = config or BM25Config.from_settings(settings_path)
        self.tokenizer = tokenizer or BM25Tokenizer(
            lowercase=self.config.lowercase,
            remove_punctuation=self.config.remove_punctuation,
            min_token_length=self.config.min_token_length,
        )

    def build_index(self, chunks: Sequence[EvidenceChunk]) -> BM25ArtifactBundle:
        """Build a BM25Okapi index and validated chunk_id positional mapping."""
        if not chunks:
            raise ValueError("Cannot build BM25 index from an empty chunk sequence.")

        chunk_ids = [c.chunk_id for c in chunks]
        mapping = BM25ChunkMapping(index_to_chunk_id=chunk_ids)
        tokenized_corpus = [self.tokenizer.tokenize(c.content) for c in chunks]
        if not all(tokenized_corpus):
            raise ValueError("Empty tokenized evidence")
        index = BM25Okapi(tokenized_corpus, k1=self.config.k1, b=self.config.b)
        return BM25ArtifactBundle(
            index=index,
            tokenized_corpus=tokenized_corpus,
            mapping=mapping,
        )

    def save_index(
        self,
        bundle: BM25ArtifactBundle,
        index_path: Path | str | None = None,
        mapping_path: Path | str | None = None,
    ) -> tuple[Path, Path]:
        """Serialize BM25 index + tokenized corpus (.pkl) and chunk mapping (.json)."""
        if len(bundle.tokenized_corpus) != len(bundle.mapping.index_to_chunk_id):
            raise StorageAlignmentError(
                "BM25 corpus length does not match chunk_mapping length."
            )

        idx_target = Path(index_path) if index_path else self.config.index_path
        map_target = Path(mapping_path) if mapping_path else self.config.mapping_path
        idx_target.parent.mkdir(parents=True, exist_ok=True)
        map_target.parent.mkdir(parents=True, exist_ok=True)

        payload: dict[str, Any] = {
            "bm25": bundle.index,
            "tokenized_corpus": bundle.tokenized_corpus,
        }
        try:
            with idx_target.open("wb") as handle:
                pickle.dump(payload, handle)
            map_target.write_text(
                json.dumps(bundle.mapping.model_dump(mode="json"), indent=2) + "\n",
                encoding="utf-8",
            )
        except OSError as exc:
            raise DataExchangeError(f"Failed to save BM25 index artifacts: {exc}") from exc

        logger.info("Saved BM25 index (%d chunks) to %s", len(bundle.tokenized_corpus), idx_target)
        return idx_target, map_target

    def load_index(
        self,
        index_path: Path | str | None = None,
        mapping_path: Path | str | None = None,
    ) -> BM25ArtifactBundle:
        """Load serialized BM25 index and validate chunk_id mapping alignment."""
        idx_source = Path(index_path) if index_path else self.config.index_path
        map_source = Path(mapping_path) if mapping_path else self.config.mapping_path

        if not idx_source.exists() or not map_source.exists():
            raise DataExchangeError(
                f"BM25 index or mapping missing: {idx_source}, {map_source}"
            )

        try:
            with idx_source.open("rb") as handle:
                payload = pickle.load(handle)
            raw_mapping = json.loads(map_source.read_text(encoding="utf-8"))
        except (OSError, pickle.UnpicklingError, json.JSONDecodeError) as exc:
            raise DataExchangeError(f"Failed to load BM25 artifacts: {exc}") from exc

        mapping = BM25ChunkMapping.model_validate(raw_mapping)
        bm25_index = payload["bm25"]
        tokenized_corpus = payload["tokenized_corpus"]
        if len(tokenized_corpus) != len(mapping.index_to_chunk_id):
            raise StorageAlignmentError(
                "Loaded BM25 tokenized_corpus length does not match chunk_mapping."
            )
        return BM25ArtifactBundle(
            index=bm25_index,
            tokenized_corpus=tokenized_corpus,
            mapping=mapping,
        )

    def update_index(
        self,
        new_chunks: Sequence[EvidenceChunk],
        index_path: Path | str | None = None,
        mapping_path: Path | str | None = None,
    ) -> BM25ArtifactBundle:
        """Incrementally merge or insert chunks into an existing BM25 index."""
        if not new_chunks:
            return self.load_index(index_path=index_path, mapping_path=mapping_path)

        idx_target = Path(index_path) if index_path else self.config.index_path
        map_target = Path(mapping_path) if mapping_path else self.config.mapping_path

        if idx_target.exists() and map_target.exists():
            existing = self.load_index(index_path=idx_target, mapping_path=map_target)
            corpus_map: dict[str, list[str]] = {
                cid: tokens
                for cid, tokens in zip(
                    existing.mapping.index_to_chunk_id,
                    existing.tokenized_corpus,
                    strict=True,
                )
            }
        else:
            corpus_map = {}

        for chunk in new_chunks:
            corpus_map[chunk.chunk_id] = self.tokenizer.tokenize(chunk.content)

        ordered_ids = list(corpus_map.keys())
        ordered_tokens = [corpus_map[cid] for cid in ordered_ids]
        updated_bundle = BM25ArtifactBundle(
            index=BM25Okapi(ordered_tokens, k1=self.config.k1, b=self.config.b),
            tokenized_corpus=ordered_tokens,
            mapping=BM25ChunkMapping(index_to_chunk_id=ordered_ids),
        )
        self.save_index(updated_bundle, index_path=idx_target, mapping_path=map_target)
        return updated_bundle
