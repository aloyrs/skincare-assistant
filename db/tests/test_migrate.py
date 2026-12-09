"""Tests for the migration runner and for the schema the migrations create."""

from pathlib import Path

import psycopg
import pytest

from skincare_db.migrate import MIGRATIONS_DIR, MigrationError, load_migrations, migrate

EXPECTED_TABLES = {"products", "review_chunks", "request_logs", "schema_migrations"}


def vector_literal(dimensions: int) -> str:
    """A pgvector value like '[0.1,0.1,...]' with the given number of dimensions."""
    return "[" + ",".join(["0.1"] * dimensions) + "]"


def write_migrations(directory: Path, files: dict[str, str]) -> Path:
    for name, body in files.items():
        (directory / name).write_text(body, encoding="utf-8")
    return directory


# --- The runner --------------------------------------------------------------


def test_creates_all_tables_and_pgvector(migrated_db: str) -> None:
    with psycopg.connect(migrated_db) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
            )
        }
        extensions = {row[0] for row in conn.execute("SELECT extname FROM pg_extension")}
    assert tables >= EXPECTED_TABLES  # every expected table exists
    assert "vector" in extensions


def test_second_run_applies_nothing(empty_db: str) -> None:
    first = migrate(empty_db)
    second = migrate(empty_db)
    assert first == [m.version for m in load_migrations()]
    assert second == []


def test_records_every_version_with_its_checksum(migrated_db: str) -> None:
    with psycopg.connect(migrated_db) as conn:
        recorded = dict(conn.execute("SELECT version, checksum FROM schema_migrations"))
    assert recorded == {m.version: m.checksum for m in load_migrations()}


def test_refuses_an_edited_migration(empty_db: str, tmp_path: Path) -> None:
    write_migrations(tmp_path, {"0001_create_a.sql": "CREATE TABLE a (id int);"})
    migrate(empty_db, tmp_path)

    (tmp_path / "0001_create_a.sql").write_text("CREATE TABLE a (id bigint);", encoding="utf-8")
    with pytest.raises(MigrationError, match="changed after it was applied"):
        migrate(empty_db, tmp_path)


def test_failed_migration_rolls_back_and_is_not_recorded(empty_db: str, tmp_path: Path) -> None:
    write_migrations(
        tmp_path,
        {
            "0001_good.sql": "CREATE TABLE good (id int);",
            # The first statement succeeds, the second fails: both must be undone.
            "0002_bad.sql": "CREATE TABLE half_done (id int); SELECT 1 / 0;",
        },
    )
    with pytest.raises(psycopg.errors.DivisionByZero):
        migrate(empty_db, tmp_path)

    with psycopg.connect(empty_db) as conn:
        versions = [row[0] for row in conn.execute("SELECT version FROM schema_migrations")]
        half_done = conn.execute("SELECT to_regclass('half_done')").fetchone()[0]
    assert versions == ["0001_good"]
    assert half_done is None


@pytest.mark.parametrize(
    "files, message",
    [
        ({"create_a.sql": "SELECT 1;"}, "Bad migration file name"),
        ({"0001_a.sql": "SELECT 1;", "0001_b.sql": "SELECT 1;"}, "share the number 0001"),
    ],
)
def test_rejects_bad_file_names(tmp_path: Path, files: dict[str, str], message: str) -> None:
    write_migrations(tmp_path, files)
    with pytest.raises(MigrationError, match=message):
        load_migrations(tmp_path)


def test_real_migration_files_are_valid() -> None:
    migrations = load_migrations(MIGRATIONS_DIR)
    assert [m.version for m in migrations][:4] == [
        "0001_extensions",
        "0002_products",
        "0003_review_chunks",
        "0004_request_logs",
    ]


# --- The schema --------------------------------------------------------------


def insert_product(conn: psycopg.Connection, product_id: str = "P1") -> None:
    conn.execute(
        "INSERT INTO products (product_id, name, brand, price_usd) VALUES (%s, %s, %s, %s)",
        (product_id, "Test Moisturizer", "Test Brand", 25),
    )


def insert_chunk(
    conn: psycopg.Connection,
    *,
    product_id: str = "P1",
    review_id: str = "R1",
    chunk_index: int = 0,
    content: str = "Lovely cream.",
    dimensions: int = 384,
) -> None:
    conn.execute(
        """
        INSERT INTO review_chunks
            (review_id, chunk_index, product_id, content, embedding, embedding_model)
        VALUES (%s, %s, %s, %s, %s::vector, 'test-model')
        """,
        (review_id, chunk_index, product_id, content, vector_literal(dimensions)),
    )


def test_embedding_must_have_384_dimensions(migrated_db: str) -> None:
    with psycopg.connect(migrated_db) as conn:
        insert_product(conn)
        with pytest.raises(psycopg.errors.DataException, match="expected 384 dimensions"):
            insert_chunk(conn, dimensions=383)


def test_chunk_must_belong_to_a_known_product(migrated_db: str) -> None:
    with (
        psycopg.connect(migrated_db) as conn,
        pytest.raises(psycopg.errors.ForeignKeyViolation),
    ):
        insert_chunk(conn, product_id="does-not-exist")


def test_same_chunk_cannot_be_loaded_twice(migrated_db: str) -> None:
    with psycopg.connect(migrated_db) as conn:
        insert_product(conn)
        insert_chunk(conn)
        with pytest.raises(psycopg.errors.UniqueViolation):
            insert_chunk(conn)


def test_full_text_column_fills_itself_in(migrated_db: str) -> None:
    with psycopg.connect(migrated_db) as conn:
        insert_product(conn)
        insert_chunk(conn, content="This didn't cause any breakouts on my oily skin.")
        # English stemming: the query word "breakout" matches "breakouts".
        (matches,) = conn.execute(
            "SELECT count(*) FROM review_chunks "
            "WHERE content_tsv @@ plainto_tsquery('english', 'breakout')"
        ).fetchone()
    assert matches == 1


def test_negative_price_is_rejected(migrated_db: str) -> None:
    with (
        psycopg.connect(migrated_db) as conn,
        pytest.raises(psycopg.errors.CheckViolation),
    ):
        conn.execute(
            "INSERT INTO products (product_id, name, brand, price_usd) VALUES ('P2', 'X', 'Y', -1)"
        )


def test_review_search_indexes_exist(migrated_db: str) -> None:
    with psycopg.connect(migrated_db) as conn:
        indexes = dict(
            conn.execute(
                "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'review_chunks'"
            )
        )
    # The vector index must use cosine ops, or `<=>` queries can't use it.
    assert "USING hnsw (embedding vector_cosine_ops)" in indexes["review_chunks_embedding_idx"]
    assert "USING gin (content_tsv)" in indexes["review_chunks_content_tsv_idx"]
