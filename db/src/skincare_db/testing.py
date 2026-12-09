"""Shared pytest fixtures: each test gets its own throwaway database.

Loaded for every test folder by the root conftest.py (pytest_plugins), so
db/, ingest/ and later packages all use the same fixtures. Only tests import
this module; it needs pytest, which is a dev dependency.

The server comes from DATABASE_URL (the Docker database locally, a service
container in CI). Tests never touch the dev database itself: they create
skincare_test_<random>, use it, and drop it.
"""

import os
import uuid
from collections.abc import Iterator

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from skincare_db.migrate import migrate


@pytest.fixture(scope="session")
def server_url() -> str:
    url = os.environ.get("DATABASE_URL")
    problem = None
    if not url:
        problem = "DATABASE_URL is not set"
    else:
        try:
            psycopg.connect(url, connect_timeout=3).close()
        except psycopg.OperationalError as exc:
            problem = f"database not reachable ({exc.__class__.__name__})"

    if problem:
        # In CI the database must be there: fail loudly, never skip silently.
        if os.environ.get("CI"):
            pytest.fail(f"{problem}. CI must provide a database.")
        pytest.skip(f"{problem}. Run `make up` to start the database.")
    return url


@pytest.fixture
def empty_db(server_url: str) -> Iterator[str]:
    """A brand-new, empty database. Yields its connection string."""
    name = f"skincare_test_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(server_url, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        yield make_conninfo(server_url, dbname=name)
    finally:
        with psycopg.connect(server_url, autocommit=True) as conn:
            conn.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
            )


@pytest.fixture
def migrated_db(empty_db: str) -> str:
    """A new database with every real migration applied."""
    migrate(empty_db)
    return empty_db
