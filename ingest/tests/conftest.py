"""Fixtures for the ingest tests."""

from pathlib import Path

import pytest

from skincare_ingest.products import load_products, read_products
from skincare_ingest.testing import FakeEmbedder

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def fake_embedder() -> FakeEmbedder:
    return FakeEmbedder()


@pytest.fixture
def products_db(migrated_db: str) -> str:
    """A migrated database with the three fixture skincare products loaded."""
    _, products = read_products(FIXTURES / "products_sample.csv")
    load_products(migrated_db, products)
    return migrated_db
