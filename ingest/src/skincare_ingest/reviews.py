"""Load skincare reviews into review_chunks: clean, chunk, embed, load.

Usage:  python -m skincare_ingest.reviews [--sample 50000] [--data-dir data]
        make ingest-reviews        (50k sample, about 9 minutes)
        make ingest-reviews-full   (all ~1.09M reviews, about 3 hours)

Extract: read data/reviews_*.csv with the standard library, twice. The first
         pass only computes review ids (to pick the sample); the second keeps
         just the reviews still to embed, so the whole file set is never held
         in memory.
Transform: give each review a stable id, skip empty ones, split long ones
           into chunks of at most 150 words.
Load: embed a batch, COPY it into a staging table, then insert into
      review_chunks with ON CONFLICT DO NOTHING. Each batch is committed, so
      an interrupted run keeps its progress and the next run continues.

Re-running is cheap: reviews already in review_chunks are skipped before
embedding, which is the slow step.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import os
import re
import sys
import time
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import astuple, dataclass, field, fields
from datetime import date
from pathlib import Path

import psycopg
from psycopg import sql

from skincare_ingest.embeddings import DEFAULT_CACHE_DIR, Embedder, Vector
from skincare_ingest.products import blank_to_none, parse_int

DEFAULT_DATA_DIR = Path("data")
FILE_PATTERN = "reviews_*.csv"

# The only CSV columns we read. Anything else in the files is ignored.
REQUIRED_COLUMNS = (
    "author_id",
    "rating",
    "is_recommended",
    "submission_time",
    "review_text",
    "review_title",
    "skin_type",
    "product_id",
)

# About 200 tokens. The model reads at most 256 tokens and silently ignores
# the rest, so chunks must stay below that. 95% of reviews fit in one chunk.
MAX_CHUNK_WORDS = 150

# Reviews per embed-and-commit batch: the unit of progress that survives a crash.
BATCH_REVIEWS = 2000

# A sentence ends at . ! or ? followed by whitespace.
SENTENCE_END = re.compile(r"(?<=[.!?])\s+")

# Some CSV fields hold very long text; the standard limit is 128 KB.
csv.field_size_limit(10_000_000)


@dataclass(frozen=True)
class Review:
    review_id: str
    product_id: str
    title: str | None
    text: str
    rating: int | None
    is_recommended: bool | None
    skin_type: str | None
    submitted_at: date | None


@dataclass(frozen=True)
class Chunk:
    """One piece of a review, with field names matching review_chunks."""

    review_id: str
    chunk_index: int
    product_id: str
    content: str
    rating: int | None
    is_recommended: bool | None
    reviewer_skin_type: str | None
    submitted_at: date | None


# --- Transform: small pure functions -----------------------------------------


def make_review_id(author_id: str, product_id: str, submitted: str, text: str) -> str:
    """A stable id from the review's own content.

    The files have no review id, and their row numbers restart in every file.
    Author + product + date is not unique either (one author can review the
    same product twice in a day), so the text is part of the key. The same
    review always gets the same id, and exact duplicate rows merge into one.
    The fields are joined with a control character that never appears in
    text, so ('ab', 'c') and ('a', 'bc') can't produce the same key.
    """
    key = "\x1f".join([author_id.strip(), product_id.strip(), submitted.strip(), text])
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]


def parse_bool(value: str | None) -> bool | None:
    """'1.0' -> True, '0.0' -> False, '' -> None (unknown, not False)."""
    text = blank_to_none(value)
    if text is None:
        return None
    number = parse_int(text)
    if number not in (0, 1):
        raise ValueError(f"not a 0/1 flag: {value!r}")
    return number == 1


def parse_rating(value: str | None) -> int | None:
    rating = parse_int(value)
    if rating is not None and not 1 <= rating <= 5:
        raise ValueError(f"rating out of range: {value!r}")
    return rating


def parse_date(value: str | None) -> date | None:
    text = blank_to_none(value)
    if text is None:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"not a date: {value!r}") from exc


def clean_review(row: dict[str, str]) -> Review | None:
    """Turn one raw CSV row into a Review, or None if it has no text."""
    text = blank_to_none(row["review_text"])
    if text is None:
        return None
    product_id = blank_to_none(row["product_id"])
    try:
        if product_id is None:
            raise ValueError("missing product_id")
        skin_type = blank_to_none(row["skin_type"])
        return Review(
            review_id=make_review_id(row["author_id"], product_id, row["submission_time"], text),
            product_id=product_id,
            title=blank_to_none(row["review_title"]),
            text=text,
            rating=parse_rating(row["rating"]),
            is_recommended=parse_bool(row["is_recommended"]),
            skin_type=skin_type.lower() if skin_type else None,
            submitted_at=parse_date(row["submission_time"]),
        )
    except ValueError as exc:
        raise ValueError(f"review of product {product_id or '?'}: {exc}") from exc


def chunk_text(title: str | None, text: str, max_words: int = MAX_CHUNK_WORDS) -> list[str]:
    """Split a review into chunks of at most max_words, keeping sentences whole.

    The title goes first, because titles often state the verdict
    ("Broke me out", "Holy grail for dry skin"). Sentences are packed into a
    chunk until the next one would not fit. A single sentence longer than
    max_words (reviews without full stops) is cut on word boundaries.
    """
    if title:
        separator = "" if title[-1] in ".!?" else "."
        text = f"{title}{separator} {text}"

    chunks: list[str] = []
    current: list[str] = []
    for sentence in SENTENCE_END.split(text):
        words = sentence.split()
        if current and len(current) + len(words) > max_words:
            chunks.append(" ".join(current))
            current = []
        while len(words) > max_words:
            chunks.append(" ".join(words[:max_words]))
            words = words[max_words:]
        current.extend(words)
    if current:
        chunks.append(" ".join(current))
    return chunks


def make_chunks(review: Review) -> list[Chunk]:
    return [
        Chunk(
            review_id=review.review_id,
            chunk_index=index,
            product_id=review.product_id,
            content=content,
            rating=review.rating,
            is_recommended=review.is_recommended,
            reviewer_skin_type=review.skin_type,
            submitted_at=review.submitted_at,
        )
        for index, content in enumerate(chunk_text(review.title, review.text))
    ]


def pick_sample(reviews: Iterable[tuple[str, str]], size: int | None) -> set[str]:
    """Choose `size` review ids spread evenly across products.

    Takes every product's 1st review, then every product's 2nd, and so on,
    so a 50k sample covers every product (a random one leaves hundreds with
    none). Within a product, reviews are taken in id order, which is fixed
    but unrelated to rating or date. Deterministic, and a bigger sample
    always contains the smaller one, so growing it only embeds the new ones.
    `reviews` is (review_id, product_id) pairs; size None means all of them.
    """
    by_product: dict[str, list[str]] = defaultdict(list)
    for review_id, product_id in reviews:
        by_product[product_id].append(review_id)
    if size is None:
        return {rid for ids in by_product.values() for rid in ids}

    ranked = sorted(
        (rank, review_id)
        for ids in by_product.values()
        for rank, review_id in enumerate(sorted(ids))
    )
    return {review_id for _, review_id in ranked[:size]}


def vector_text(vector: Vector) -> str:
    """[0.1, 0.2] -> '[0.1,0.2]', pgvector's text format.

    9 significant digits keep a float32 exactly, which is what pgvector stores.
    """
    return "[" + ",".join(format(float(x), ".9g") for x in vector) + "]"


# --- Extract -----------------------------------------------------------------


@dataclass
class ScanStats:
    """What the first pass over the files found."""

    rows: int = 0
    empty: int = 0
    duplicates: int = 0
    unknown_product: int = 0
    usable: dict[str, str] = field(default_factory=dict)  # review_id -> product_id


def find_review_files(data_dir: Path) -> list[Path]:
    return sorted(data_dir.glob(FILE_PATTERN))


def read_reviews(files: Sequence[Path], stats: ScanStats | None = None) -> Iterator[Review]:
    """Yield cleaned reviews from every file, skipping empty ones."""
    for path in files:
        with path.open(encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            missing = [c for c in REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
            if missing:
                raise ValueError(f"{path} is missing columns: {', '.join(missing)}")
            for row in reader:
                if stats:
                    stats.rows += 1
                review = clean_review(row)
                if review is None:
                    if stats:
                        stats.empty += 1
                    continue
                yield review


def scan(files: Sequence[Path], known_products: set[str]) -> ScanStats:
    """First pass: which reviews exist and can be loaded."""
    stats = ScanStats()
    for review in read_reviews(files, stats):
        if review.review_id in stats.usable:
            stats.duplicates += 1
        elif review.product_id not in known_products:
            stats.unknown_product += 1
        else:
            stats.usable[review.review_id] = review.product_id
    return stats


# --- Load --------------------------------------------------------------------

COLUMNS = [f.name for f in fields(Chunk)] + ["embedding", "embedding_model"]
COLUMN_LIST = sql.SQL(", ").join(map(sql.Identifier, COLUMNS))

# A temporary table with the same column types as review_chunks but no rows
# and no constraints. It lives only for the current transaction
# (ON COMMIT DROP), so nothing is left behind.
CREATE_STAGING_SQL = sql.SQL(
    "CREATE TEMP TABLE review_chunks_staging ON COMMIT DROP AS "
    "SELECT {columns} FROM review_chunks WITH NO DATA"
).format(columns=COLUMN_LIST)
COPY_SQL = sql.SQL("COPY review_chunks_staging ({columns}) FROM STDIN").format(columns=COLUMN_LIST)
# COPY can't skip rows that already exist, so it fills the staging table and
# this statement moves the rows across, skipping any (review_id, chunk_index)
# already present. "Run twice, add nothing" is enforced by the database.
MERGE_SQL = sql.SQL(
    "INSERT INTO review_chunks ({columns}) SELECT {columns} FROM review_chunks_staging "
    "ON CONFLICT (review_id, chunk_index) DO NOTHING"
).format(columns=COLUMN_LIST)


def write_chunks(
    conn: psycopg.Connection, chunks: Sequence[Chunk], vectors: Sequence[Vector], model: str
) -> int:
    """Load one batch in its own transaction. Returns the number of new rows."""
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(CREATE_STAGING_SQL)
        with cur.copy(COPY_SQL) as copy:
            for chunk, vector in zip(chunks, vectors, strict=True):
                copy.write_row((*astuple(chunk), vector_text(vector), model))
        cur.execute(MERGE_SQL)
        return cur.rowcount


def table_totals(conn: psycopg.Connection) -> tuple[int, int]:
    """(reviews, chunks) currently in review_chunks."""
    return conn.execute("SELECT count(DISTINCT review_id), count(*) FROM review_chunks").fetchone()


@dataclass
class Report:
    scan: ScanStats
    selected: int
    products_covered: int
    already_embedded: int
    reviews_added: int = 0
    chunks_added: int = 0
    reviews_in_table: int = 0
    chunks_in_table: int = 0


def ingest_reviews(
    conninfo: str,
    files: Sequence[Path],
    embedder: Embedder,
    sample: int | None = None,
    batch_reviews: int = BATCH_REVIEWS,
    progress: Callable[[str], None] = print,
) -> Report:
    """Embed and load the chosen reviews that aren't in review_chunks yet."""
    # autocommit: each write_chunks() transaction commits on its own, so
    # progress is saved batch by batch.
    with psycopg.connect(conninfo, autocommit=True) as conn:
        known = {row[0] for row in conn.execute("SELECT product_id FROM products")}
        if not known:
            raise ValueError("the products table is empty. Run `make ingest-products` first")
        existing = {row[0] for row in conn.execute("SELECT DISTINCT review_id FROM review_chunks")}

        stats = scan(files, known)
        selected = pick_sample(stats.usable.items(), sample)
        todo = selected - existing
        report = Report(
            scan=stats,
            selected=len(selected),
            products_covered=len({stats.usable[rid] for rid in selected}),
            already_embedded=len(selected) - len(todo),
        )

        to_embed = len(todo)
        started = time.monotonic()
        batch: list[Review] = []

        def flush() -> None:
            chunks = [chunk for review in batch for chunk in make_chunks(review)]
            vectors = embedder.embed([chunk.content for chunk in chunks])
            report.chunks_added += write_chunks(conn, chunks, vectors, embedder.model_name)
            report.reviews_added += len(batch)
            batch.clear()
            rate = report.reviews_added / max(time.monotonic() - started, 1e-9)
            minutes_left = (to_embed - report.reviews_added) / rate / 60
            progress(
                f"  {report.reviews_added:,}/{to_embed:,} reviews embedded "
                f"({rate:,.0f}/s, about {minutes_left:,.0f} min left)"
            )

        if todo:
            for review in read_reviews(files):
                if review.review_id in todo:
                    batch.append(review)
                    # Removed once taken, so an exact duplicate later on is skipped.
                    todo.discard(review.review_id)
                    if len(batch) >= batch_reviews:
                        flush()
            if batch:
                flush()

        report.reviews_in_table, report.chunks_in_table = table_totals(conn)
    return report


# --- Command line --------------------------------------------------------------


def format_report(report: Report) -> str:
    s = report.scan
    return "\n".join(
        [
            f"read {s.rows:,} rows: {s.empty:,} empty, {s.duplicates:,} duplicates, "
            f"{s.unknown_product:,} for products not loaded -> {len(s.usable):,} usable reviews",
            f"selected {report.selected:,} reviews across {report.products_covered:,} products",
            f"already embedded {report.already_embedded:,} -> added {report.reviews_added:,} "
            f"reviews ({report.chunks_added:,} chunks)",
            f"review_chunks now holds {report.reviews_in_table:,} reviews "
            f"in {report.chunks_in_table:,} chunks",
        ]
    )


def positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return number


def main(argv: Sequence[str] | None = None, embedder: Embedder | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument(
        "--sample", type=positive_int, help="load only this many reviews, spread over products"
    )
    parser.add_argument("--model-cache", type=Path, default=DEFAULT_CACHE_DIR)
    args = parser.parse_args(argv)

    conninfo = os.environ.get("DATABASE_URL")
    if not conninfo:
        print("DATABASE_URL is not set. Copy .env.example to .env first.", file=sys.stderr)
        return 1
    files = find_review_files(args.data_dir)
    if not files:
        print(
            f"No {FILE_PATTERN} files in {args.data_dir}. Download the dataset CSVs into data/.",
            file=sys.stderr,
        )
        return 1

    try:
        if embedder is None:
            from skincare_ingest.embeddings import LocalEmbedder

            print("loading the embedding model (downloads about 90 MB the first time)...")
            embedder = LocalEmbedder(args.model_cache)
        report = ingest_reviews(conninfo, files, embedder, sample=args.sample)
    except KeyboardInterrupt:
        print("\nStopped. Finished batches are saved; run again to continue.", file=sys.stderr)
        return 130
    except (ValueError, psycopg.Error) as exc:
        print(f"Review ingestion failed: {exc}", file=sys.stderr)
        return 1

    print(format_report(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
