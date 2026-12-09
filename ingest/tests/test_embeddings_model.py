"""Tests that run the real embedding model (marked `model`).

The first run downloads about 90 MB into .cache/models; CI caches that folder.
Run only these with:  uv run --env-file .env pytest -m model
"""

import math

import pytest

from skincare_ingest.embeddings import DIMENSIONS, MODEL_NAME, LocalEmbedder

pytestmark = pytest.mark.model


@pytest.fixture(scope="module")
def embedder() -> LocalEmbedder:
    return LocalEmbedder()


def cosine(a, b) -> float:
    # The vectors have length 1, so the dot product is the cosine similarity.
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_vectors_have_384_dimensions_and_length_one(embedder: LocalEmbedder) -> None:
    (vector,) = embedder.embed(["Gentle cleanser that never dries me out."])
    assert len(vector) == DIMENSIONS
    assert math.isclose(math.sqrt(sum(x * x for x in vector)), 1.0, abs_tol=1e-4)
    assert embedder.model_name == MODEL_NAME


def test_same_text_same_vector_in_any_position(embedder: LocalEmbedder) -> None:
    short, long = "Too oily.", "Lovely light gel moisturiser that layers well under sunscreen."
    a = embedder.embed([long, short])
    b = embedder.embed([short, long])
    assert cosine(a[0], b[1]) > 0.9999
    assert cosine(a[1], b[0]) > 0.9999


def test_similar_meaning_scores_higher_than_unrelated(embedder: LocalEmbedder) -> None:
    question, reworded, unrelated = embedder.embed(
        [
            "this gave me acne",
            "it caused breakouts and pimples",
            "the bottle is pretty and the pump works well",
        ]
    )
    assert cosine(question, reworded) > cosine(question, unrelated)
