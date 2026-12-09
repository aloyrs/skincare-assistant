"""Test helpers: a fake embedder, so tests don't need the real 90 MB model.

Only tests import this module. PR 8's search tests can reuse it too.
"""

import hashlib
import random
from collections.abc import Sequence

from skincare_ingest.embeddings import DIMENSIONS


class FakeEmbedder:
    """Stands in for the real model.

    The same text always gets the same vector (seeded from a hash of the
    text), and different texts get different ones. The numbers carry no
    meaning, which is fine for testing loading, skipping and ordering; the
    real model has its own tests (marked `model`).
    """

    model_name = "fake-test-model"

    def __init__(self) -> None:
        self.calls = 0

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls += 1
        return [self.vector(text) for text in texts]

    @staticmethod
    def vector(text: str) -> list[float]:
        seed = int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big")
        rng = random.Random(seed)
        return [rng.uniform(-1, 1) for _ in range(DIMENSIONS)]
