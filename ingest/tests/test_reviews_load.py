"""Database tests for loading reviews, using the fake embedder.

Each test gets a fresh migrated database with the fixture products loaded.
"""

from datetime import date
from pathlib import Path

import psycopg
import pytest

from skincare_ingest.reviews import find_review_files, ingest_reviews, main, vector_text
from skincare_ingest.testing import FakeEmbedder

REVIEWS_DIR = Path(__file__).parent / "fixtures" / "reviews"
FILES = find_review_files(REVIEWS_DIR)


def run(conninfo: str, embedder: FakeEmbedder, **kwargs):
    return ingest_reviews(conninfo, FILES, embedder, progress=lambda _: None, **kwargs)


def test_loads_every_usable_review(products_db: str, fake_embedder: FakeEmbedder) -> None:
    report = run(products_db, fake_embedder)

    assert report.reviews_added == 5
    assert report.chunks_added == 6  # the 179-word review is split in two
    assert (report.reviews_in_table, report.chunks_in_table) == (5, 6)
    assert report.products_covered == 3


def test_stores_metadata_and_model_name(products_db: str, fake_embedder: FakeEmbedder) -> None:
    run(products_db, fake_embedder)
    with psycopg.connect(products_db) as conn:
        rows = conn.execute(
            "SELECT content, rating, is_recommended, reviewer_skin_type, submitted_at, "
            "embedding_model FROM review_chunks WHERE product_id = 'P100' ORDER BY submitted_at"
        ).fetchall()

    assert len(rows) == 4  # 3 reviews of P100; the long one is 2 chunks
    by_content = {row[0]: row[1:] for row in rows}
    assert by_content["Love it. Hydrating and calm. No breakouts at all."] == (
        5,
        True,
        "combination",
        date(2023, 1, 5),
        "fake-test-model",
    )
    # "0.0" means not recommended; "Oily" is lower-cased.
    assert by_content["Broke me out within a week."][:3] == (2, False, "oily")
    # The long review's blank is_recommended is stored as unknown, not False.
    long_review = [v for c, v in by_content.items() if v[0] == 4]
    assert len(long_review) == 2
    assert all(v[1] is None for v in long_review)


def test_long_review_chunks_share_one_review_id(
    products_db: str, fake_embedder: FakeEmbedder
) -> None:
    run(products_db, fake_embedder)
    with psycopg.connect(products_db) as conn:
        (indexes,) = conn.execute(
            "SELECT array_agg(chunk_index ORDER BY chunk_index) FROM review_chunks "
            "GROUP BY review_id HAVING count(*) > 1"
        ).fetchone()
    assert indexes == [0, 1]


def test_second_run_adds_nothing_and_embeds_nothing(products_db: str) -> None:
    run(products_db, FakeEmbedder())

    second = FakeEmbedder()
    report = run(products_db, second)

    assert report.already_embedded == 5
    assert report.reviews_added == 0
    assert report.chunks_in_table == 6
    assert second.calls == 0  # skipped before the slow step, not just at insert time


def test_growing_the_sample_embeds_only_the_new_reviews(products_db: str) -> None:
    first = run(products_db, FakeEmbedder(), sample=3)
    assert first.reviews_added == 3
    assert first.products_covered == 3  # one review from each product first

    rest = run(products_db, FakeEmbedder())
    assert rest.already_embedded == 3
    assert rest.reviews_added == 2
    assert rest.reviews_in_table == 5


def test_interrupted_run_keeps_finished_batches(products_db: str) -> None:
    class FailsOnSecondBatch(FakeEmbedder):
        def embed(self, texts):
            if self.calls == 1:
                raise RuntimeError("power cut")
            return super().embed(texts)

    with pytest.raises(RuntimeError, match="power cut"):
        run(products_db, FailsOnSecondBatch(), batch_reviews=2)

    resumed = run(products_db, FakeEmbedder(), batch_reviews=2)
    assert resumed.already_embedded == 2  # the first batch was committed
    assert resumed.reviews_added == 3
    assert resumed.reviews_in_table == 5


def test_refuses_to_run_before_products_are_loaded(
    migrated_db: str, fake_embedder: FakeEmbedder
) -> None:
    with pytest.raises(ValueError, match="make ingest-products"):
        run(migrated_db, fake_embedder)


def test_nearest_neighbour_query_uses_the_embeddings(
    products_db: str, fake_embedder: FakeEmbedder
) -> None:
    """The query PR 8 will build on: order by cosine distance to a vector."""
    run(products_db, fake_embedder)
    target = "Great kit for travel."
    with psycopg.connect(products_db) as conn:
        (nearest,) = conn.execute(
            "SELECT content FROM review_chunks ORDER BY embedding <=> %s::vector LIMIT 1",
            (vector_text(FakeEmbedder.vector(target)),),
        ).fetchone()
    assert nearest == target


def test_keyword_search_finds_stemmed_words(products_db: str, fake_embedder: FakeEmbedder) -> None:
    run(products_db, fake_embedder)
    with psycopg.connect(products_db) as conn:
        rows = conn.execute(
            "SELECT content FROM review_chunks "
            "WHERE content_tsv @@ plainto_tsquery('english', 'breakout')"
        ).fetchall()
    assert rows == [("Love it. Hydrating and calm. No breakouts at all.",)]


def test_command_line_end_to_end(
    products_db: str,
    fake_embedder: FakeEmbedder,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DATABASE_URL", products_db)
    assert main(["--data-dir", str(REVIEWS_DIR)], embedder=fake_embedder) == 0
    out = capsys.readouterr().out
    assert (
        "read 8 rows: 1 empty, 1 duplicates, 1 for products not loaded -> 5 usable reviews" in out
    )
    assert "already embedded 0 -> added 5 reviews (6 chunks)" in out
    assert "review_chunks now holds 5 reviews in 6 chunks" in out


def test_command_line_without_review_files(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://unused")
    assert main(["--data-dir", str(tmp_path)], embedder=FakeEmbedder()) == 1
    assert "Download the dataset" in capsys.readouterr().err
