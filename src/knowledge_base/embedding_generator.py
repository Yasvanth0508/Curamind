"""Biomedical embedding generation infrastructure for pgvector (Part 2, Step 4).

Loads embedding configuration from config/settings.yaml, enforces vector
dimension alignment, and provides a lazy Sentence-Transformers interface.
Does not load model weights or embed any corpus unless explicitly invoked.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Callable, Sequence

from src.contracts import (
    ChunkEmbeddingRecord,
    ConfigurationError,
    EmbeddingConfig,
    EvidenceChunk,
    StorageAlignmentError,
    load_yaml_config,
)
from src.logging_config import get_logger

DEFAULT_SETTINGS_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "settings.yaml"

logger = get_logger("knowledge_base.embedding_generator")


class EmbeddingGenerator:
    """Lazy biomedical embedding generator aligned with pgvector VECTOR(N)."""

    def __init__(
        self,
        settings_path: Path | str | None = None,
        config: EmbeddingConfig | None = None,
        encoder: Callable[[list[str]], list[list[float]]] | None = None,
    ) -> None:
        if config is not None:
            self.config = config
        else:
            cfg_path = Path(settings_path) if settings_path else DEFAULT_SETTINGS_PATH
            settings = load_yaml_config(cfg_path)
            emb_section = settings.get("embedding")
            if not isinstance(emb_section, dict):
                raise ConfigurationError("Missing 'embedding' section in settings.yaml.")
            self.config = EmbeddingConfig.model_validate(emb_section)

        self._encoder = encoder
        self._model: Any = None

    def _load_model(self) -> Any:
        if self._model is not None:
            return self._model
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:
            raise ConfigurationError(
                "sentence-transformers is not installed. Install it before running embedding generation."
            ) from exc

        device = None if self.config.device == "auto" else self.config.device
        logger.info("Loading biomedical embedding model: %s", self.config.model_name)
        try:
            self._model = SentenceTransformer(self.config.model_name, device=device)
        except (OSError, ValueError, RuntimeError) as exc:
            raise ConfigurationError(
                f"Failed to load embedding model {self.config.model_name!r}: {type(exc).__name__}."
            ) from exc
        return self._model

    def validate_dimension(self, vector: Sequence[float]) -> list[float]:
        """Verify that an embedding vector matches the configured dimension and is finite."""
        if len(vector) != self.config.dimension:
            raise StorageAlignmentError(
                f"Embedding vector length {len(vector)} does not match configured dimension {self.config.dimension}."
            )
        values = [float(x) for x in vector]
        if not all(math.isfinite(x) for x in values):
            raise StorageAlignmentError("Embedding vector contains NaN or infinite values.")
        return values

    def encode_texts(self, texts: Sequence[str]) -> list[list[float]]:
        """Encode a sequence of texts into dimension-validated embedding vectors."""
        text_list = [t.strip() for t in texts]
        if not text_list:
            return []
        if any(not t for t in text_list):
            raise ValueError("Cannot generate embeddings for empty text entries.")

        if self._encoder is not None:
            raw_vectors = self._encoder(text_list)
        else:
            model = self._load_model()
            encoded = model.encode(
                text_list,
                batch_size=self.config.batch_size,
                normalize_embeddings=self.config.normalize_embeddings,
                show_progress_bar=False,
            )
            raw_vectors = [vec.tolist() if hasattr(vec, "tolist") else list(vec) for vec in encoded]

        if len(raw_vectors) != len(text_list):
            raise StorageAlignmentError(
                f"Encoder returned {len(raw_vectors)} vectors for {len(text_list)} inputs."
            )
        return [self.validate_dimension(vec) for vec in raw_vectors]

    def generate_embedding(self, text: str) -> list[float]:
        """Generate a single embedding vector for query or text similarity search."""
        return self.encode_texts([text])[0]

    def generate_chunk_embeddings(
        self,
        chunks: Sequence[EvidenceChunk],
    ) -> list[ChunkEmbeddingRecord]:
        """Generate validated ChunkEmbeddingRecord objects for a sequence of chunks."""
        if not chunks:
            return []
        vectors = self.encode_texts([chunk.content for chunk in chunks])
        return [
            ChunkEmbeddingRecord(chunk_id=chunk.chunk_id, embedding=vec)
            for chunk, vec in zip(chunks, vectors, strict=True)
        ]
