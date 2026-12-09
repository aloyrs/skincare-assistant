"""Turn text into embeddings with a small model that runs locally on the CPU.

An embedding is a list of numbers that represents what a text means: texts
with similar meanings get vectors pointing in similar directions, even when
they share no words. Review chunks are embedded here at ingestion time; the
search tool (PR 8) must embed questions with the same model, or the numbers
are not comparable.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Protocol

# all-MiniLM-L6-v2: 384 dimensions, about 90 MB, free, fast on a CPU.
# The review_chunks.embedding column is vector(384), so a model with a
# different size is rejected by the database rather than mixed in silently.
MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
DIMENSIONS = 384

# Where the downloaded model is kept (git-ignored), relative to the repo root.
DEFAULT_CACHE_DIR = Path(".cache/models")

Vector = Sequence[float]


class Embedder(Protocol):
    """Anything that turns texts into vectors. Tests use a fake one."""

    model_name: str

    def embed(self, texts: Sequence[str]) -> list[Vector]:
        """Return one vector per text, in the same order as the texts."""
        ...


def embed_in_length_order(
    texts: Sequence[str], embed_all: Callable[[list[str]], Iterable[Vector]]
) -> list[Vector]:
    """Embed texts shortest-first, then put the vectors back in the original order.

    The model processes a batch as a rectangle: every text is padded to the
    length of the longest one in its batch. Sorting by length first means
    similar-length texts share a batch, so much less padding is wasted
    (measured: 36 -> 132 reviews/s). Getting the order back wrong would attach
    every vector to the wrong review, so this is tested on its own.
    """
    order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
    vectors = list(embed_all([texts[i] for i in order]))
    if len(vectors) != len(texts):
        raise ValueError(f"expected {len(texts)} vectors, got {len(vectors)}")

    result: list[Vector] = [()] * len(texts)
    for position, vector in zip(order, vectors, strict=True):
        result[position] = vector
    return result


class LocalEmbedder:
    """all-MiniLM-L6-v2 via fastembed (ONNX Runtime, no PyTorch needed).

    The first use downloads the model into cache_dir; later runs load it from
    disk in a few seconds. Vectors come back with length 1 ("normalised"), so
    cosine similarity is a plain dot product.
    """

    model_name = MODEL_NAME

    def __init__(self, cache_dir: Path = DEFAULT_CACHE_DIR, batch_size: int = 64) -> None:
        # Windows can't create the symlinks the download cache prefers; it
        # falls back to copying, which is fine, so hide the warning about it.
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
        # Imported here, not at the top, so code that never embeds (and the
        # tests that use a fake embedder) doesn't pay the slow import.
        from fastembed import TextEmbedding

        self._model = TextEmbedding(MODEL_NAME, cache_dir=str(cache_dir))
        self._batch_size = batch_size

    def embed(self, texts: Sequence[str]) -> list[Vector]:
        return embed_in_length_order(
            texts, lambda batch: self._model.embed(batch, batch_size=self._batch_size)
        )
