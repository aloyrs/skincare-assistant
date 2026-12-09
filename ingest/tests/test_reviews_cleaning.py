"""Unit tests for review cleaning, chunking and sampling. No database needed."""

from datetime import date
from pathlib import Path

import pytest

from skincare_ingest.embeddings import embed_in_length_order
from skincare_ingest.reviews import (
    MAX_CHUNK_WORDS,
    chunk_text,
    clean_review,
    find_review_files,
    make_review_id,
    parse_bool,
    parse_date,
    parse_rating,
    pick_sample,
    scan,
    vector_text,
)

REVIEWS_DIR = Path(__file__).parent / "fixtures" / "reviews"


def raw_row(**overrides: str) -> dict[str, str]:
    row = {
        "author_id": "42",
        "rating": "4",
        "is_recommended": "1.0",
        "submission_time": "2023-01-31",
        "review_text": "Soft skin, no breakouts.",
        "review_title": "Nice",
        "skin_type": "combination",
        "product_id": "P100",
    }
    row.update(overrides)
    return row


# --- Review id -----------------------------------------------------------------


def test_review_id_is_stable_and_short() -> None:
    first = make_review_id("42", "P100", "2023-01-31", "Great.")
    assert first == make_review_id("42", "P100", "2023-01-31", "Great.")
    assert len(first) == 32
    assert all(c in "0123456789abcdef" for c in first)


def test_review_id_changes_with_any_field() -> None:
    base = make_review_id("42", "P100", "2023-01-31", "Great.")
    assert base != make_review_id("43", "P100", "2023-01-31", "Great.")
    assert base != make_review_id("42", "P101", "2023-01-31", "Great.")
    assert base != make_review_id("42", "P100", "2023-02-01", "Great.")
    # Same author, product and day but different text: a separate review.
    assert base != make_review_id("42", "P100", "2023-01-31", "Great!")


def test_review_id_fields_cannot_run_together() -> None:
    assert make_review_id("4", "2P100", "d", "t") != make_review_id("42", "P100", "d", "t")


# --- Field parsers ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"), [("1.0", True), ("1", True), ("0.0", False), ("", None), (" ", None)]
)
def test_parse_bool(raw: str, expected: bool | None) -> None:
    assert parse_bool(raw) is expected


def test_parse_bool_rejects_other_numbers() -> None:
    with pytest.raises(ValueError, match="0/1"):
        parse_bool("2.0")


def test_parse_rating() -> None:
    assert parse_rating("5") == 5
    assert parse_rating("") is None
    with pytest.raises(ValueError, match="out of range"):
        parse_rating("6")


def test_parse_date() -> None:
    assert parse_date("2023-03-21") == date(2023, 3, 21)
    assert parse_date("") is None
    with pytest.raises(ValueError, match="not a date"):
        parse_date("21/03/2023")


def test_clean_review_parses_every_field() -> None:
    review = clean_review(raw_row(skin_type="Oily", is_recommended=""))
    assert review is not None
    assert review.product_id == "P100"
    assert review.title == "Nice"
    assert review.text == "Soft skin, no breakouts."
    assert review.rating == 4
    assert review.is_recommended is None  # blank means unknown, not "no"
    assert review.skin_type == "oily"
    assert review.submitted_at == date(2023, 1, 31)


def test_clean_review_skips_empty_text() -> None:
    assert clean_review(raw_row(review_text="   ")) is None


def test_clean_review_blank_skin_type_is_unknown() -> None:
    review = clean_review(raw_row(skin_type="", review_title=""))
    assert review is not None
    assert review.skin_type is None
    assert review.title is None


def test_clean_review_errors_name_the_product() -> None:
    with pytest.raises(ValueError, match="review of product P100: rating out of range"):
        clean_review(raw_row(rating="9"))


# --- Chunking --------------------------------------------------------------------


def test_short_review_is_one_chunk_with_title_first() -> None:
    assert chunk_text("Love it", "No breakouts.") == ["Love it. No breakouts."]


def test_title_ending_in_punctuation_gets_no_extra_full_stop() -> None:
    assert chunk_text("Holy grail!", "Works.") == ["Holy grail! Works."]


def test_no_title() -> None:
    assert chunk_text(None, "Just text.") == ["Just text."]


def test_long_review_splits_between_sentences() -> None:
    sentence = "This cream is rich but it sinks in fast on dry skin."  # 12 words
    text = " ".join([sentence] * 20)  # 240 words
    chunks = chunk_text(None, text)

    assert len(chunks) == 2
    assert all(len(c.split()) <= MAX_CHUNK_WORDS for c in chunks)
    # Every chunk starts and ends on a sentence boundary.
    assert all(c.startswith("This") and c.endswith("skin.") for c in chunks)
    # Nothing is lost or repeated.
    assert " ".join(chunks) == text


def test_one_giant_sentence_is_cut_on_word_boundaries() -> None:
    words = [f"word{i}" for i in range(400)]
    chunks = chunk_text(None, " ".join(words))

    assert [len(c.split()) for c in chunks] == [150, 150, 100]
    assert " ".join(chunks).split() == words


def test_giant_sentence_after_a_short_one() -> None:
    giant = " ".join(["long"] * 200)
    chunks = chunk_text(None, f"Short start. {giant}")
    assert chunks[0] == "Short start."
    assert sum(len(c.split()) for c in chunks) == 202


# --- Sampling --------------------------------------------------------------------


def make_pairs() -> list[tuple[str, str]]:
    """Product A has 10 reviews, B has 3, C has 1."""
    pairs = [(f"a{i:02d}", "A") for i in range(10)]
    pairs += [(f"b{i:02d}", "B") for i in range(3)]
    pairs += [("c00", "C")]
    return pairs


def test_sample_covers_every_product_before_taking_seconds() -> None:
    assert pick_sample(make_pairs(), 3) == {"a00", "b00", "c00"}


def test_sample_takes_round_by_round() -> None:
    # Round 1: a00 b00 c00. Round 2: a01 b01. Round 3: a02 b02. Then A only.
    assert pick_sample(make_pairs(), 7) == {"a00", "b00", "c00", "a01", "b01", "a02", "b02"}


def test_bigger_sample_contains_the_smaller_one() -> None:
    pairs = make_pairs()
    assert pick_sample(pairs, 5) <= pick_sample(pairs, 9)


def test_sample_ignores_input_order() -> None:
    pairs = make_pairs()
    assert pick_sample(pairs, 6) == pick_sample(list(reversed(pairs)), 6)


def test_no_size_or_oversized_sample_means_everything() -> None:
    pairs = make_pairs()
    everything = {rid for rid, _ in pairs}
    assert pick_sample(pairs, None) == everything
    assert pick_sample(pairs, 1000) == everything


# --- Vectors ---------------------------------------------------------------------


def test_vector_text_is_pgvector_format() -> None:
    assert vector_text([0.5, -1.0, 0.25]) == "[0.5,-1,0.25]"


def test_embed_in_length_order_returns_vectors_in_input_order() -> None:
    texts = ["medium text", "a", "the longest text of all", "bb"]
    seen_order: list[str] = []

    def embed_all(batch: list[str]) -> list[list[float]]:
        seen_order.extend(batch)
        return [[float(len(t))] for t in batch]

    vectors = embed_in_length_order(texts, embed_all)

    assert seen_order == ["a", "bb", "medium text", "the longest text of all"]
    assert vectors == [[11.0], [1.0], [23.0], [2.0]]


def test_embed_in_length_order_catches_missing_vectors() -> None:
    with pytest.raises(ValueError, match="expected 2 vectors, got 1"):
        embed_in_length_order(["a", "b"], lambda batch: [[0.0]])


# --- Reading the fixture files -----------------------------------------------------


def test_scan_counts_what_it_skips() -> None:
    files = find_review_files(REVIEWS_DIR)
    assert [f.name for f in files] == ["reviews_0-1.csv", "reviews_1-end.csv"]

    stats = scan(files, known_products={"P100", "P101", "P102"})

    assert stats.rows == 8
    assert stats.empty == 1  # P102 review with no text
    assert stats.duplicates == 1  # exact copy across the two files
    assert stats.unknown_product == 1  # P200 is makeup, not loaded
    assert len(stats.usable) == 5
