"""Database tests for loading products. Each test gets a fresh migrated database."""

from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest

from skincare_ingest.products import load_products, main, read_products

FIXTURE = Path(__file__).parent / "fixtures" / "products_sample.csv"


def count_products(conninfo: str) -> int:
    with psycopg.connect(conninfo) as conn:
        return conn.execute("SELECT count(*) FROM products").fetchone()[0]


def test_loads_exactly_the_skincare_rows(migrated_db: str) -> None:
    _, products = read_products(FIXTURE)
    assert load_products(migrated_db, products) == 3
    assert count_products(migrated_db) == 3


def test_arrays_and_numbers_are_stored_typed(migrated_db: str) -> None:
    _, products = read_products(FIXTURE)
    load_products(migrated_db, products)
    with psycopg.connect(migrated_db) as conn:
        row = conn.execute(
            "SELECT price_usd, rating, skin_types, concerns, ingredient_list "
            "FROM products WHERE product_id = 'P100'"
        ).fetchone()
        # Array filters work the way PR 7 will use them.
        (oily,) = conn.execute(
            "SELECT array_agg(product_id) FROM products WHERE 'oily' = ANY(skin_types)"
        ).fetchone()
    price, rating, skin_types, concerns, ingredients = row
    assert price == Decimal("42.00")
    assert rating == Decimal("4.54")
    assert skin_types == ["dry", "combination", "normal"]
    assert concerns == ["dryness", "anti-aging"]
    assert "glycerin" in ingredients
    assert oily == ["P101"]


def test_rerun_updates_instead_of_duplicating(migrated_db: str) -> None:
    _, products = read_products(FIXTURE)
    load_products(migrated_db, products)

    price_drop = [
        replace(p, price_usd=Decimal("9.99")) if p.product_id == "P100" else p for p in products
    ]
    load_products(migrated_db, price_drop)

    assert count_products(migrated_db) == 3
    with psycopg.connect(migrated_db) as conn:
        (price,) = conn.execute(
            "SELECT price_usd FROM products WHERE product_id = 'P100'"
        ).fetchone()
    assert price == Decimal("9.99")


def test_rerun_keeps_existing_review_chunks(migrated_db: str) -> None:
    """Upsert never deletes products, so cascaded review chunks survive a reload."""
    _, products = read_products(FIXTURE)
    load_products(migrated_db, products)
    with psycopg.connect(migrated_db) as conn:
        conn.execute(
            "INSERT INTO review_chunks "
            "(review_id, chunk_index, product_id, content, embedding, embedding_model) "
            "VALUES ('R1', 0, 'P100', 'Lovely.', %s::vector, 'test')",
            ("[" + ",".join(["0.1"] * 384) + "]",),
        )

    load_products(migrated_db, products)

    with psycopg.connect(migrated_db) as conn:
        (chunks,) = conn.execute("SELECT count(*) FROM review_chunks").fetchone()
    assert chunks == 1


def test_command_line_end_to_end(
    migrated_db: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DATABASE_URL", migrated_db)
    assert main(["--csv", str(FIXTURE)]) == 0
    assert "read 5 rows -> kept 3 skincare -> 3 in products table" in capsys.readouterr().out


def test_command_line_missing_csv(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://unused")
    assert main(["--csv", str(tmp_path / "nope.csv")]) == 1
    assert "Download the dataset" in capsys.readouterr().err
