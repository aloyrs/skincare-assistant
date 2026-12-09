"""Load skincare products from the raw products CSV into the products table.

Usage:  python -m skincare_ingest.products [--csv data/product_info.csv]
        make ingest-products

Extract: read the CSV with the standard library.
Transform: keep the Skincare category, clean prices, ingredients, skin types
           and concerns into typed fields (pure functions, unit-tested).
Load: upsert into products, so re-running is always safe.

Never empty the products table to reload it: review_chunks references
products with ON DELETE CASCADE, so that would delete every embedded review.
"""

from __future__ import annotations

import argparse
import ast
import csv
import os
import re
import sys
import warnings
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, fields
from decimal import Decimal, InvalidOperation
from pathlib import Path

import psycopg
from psycopg import sql

DEFAULT_CSV = Path("data/product_info.csv")
SKINCARE = "Skincare"

# The only CSV columns we read. Anything else in the file is ignored.
REQUIRED_COLUMNS = (
    "product_id",
    "product_name",
    "brand_name",
    "primary_category",
    "secondary_category",
    "tertiary_category",
    "price_usd",
    "size",
    "ingredients",
    "highlights",
    "rating",
    "reviews",
    "loves_count",
)

# Skin-type words used in "Best for ... Skin" tags, mapped to our values.
SKIN_TYPE_WORDS = {
    "dry": "dry",
    "oily": "oily",
    "combo": "combination",
    "combination": "combination",
    "normal": "normal",
    "sensitive": "sensitive",
}
SKIN_TYPE_TAG = re.compile(r"^Best for (?P<types>.+) Skin$")
CONCERN_TAG = re.compile(r"^Good for:\s*(?P<concern>.+)$")


@dataclass(frozen=True)
class Product:
    """One cleaned row, with field names matching the products table."""

    product_id: str
    name: str
    brand: str
    category: str | None
    subcategory: str | None
    price_usd: Decimal | None
    size: str | None
    ingredients: str | None
    ingredient_list: list[str]
    skin_types: list[str]
    concerns: list[str]
    highlights: list[str]
    rating: Decimal | None
    review_count: int | None
    loves_count: int | None


# --- Transform: small pure functions -----------------------------------------


def blank_to_none(value: str | None) -> str | None:
    """Trim a text field; empty becomes None."""
    if value is None:
        return None
    value = " ".join(value.split())
    return value or None


def parse_decimal(value: str | None) -> Decimal | None:
    text = blank_to_none(value)
    if text is None:
        return None
    try:
        return Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"not a number: {value!r}") from exc


def parse_int(value: str | None) -> int | None:
    """Whole numbers, also written as '1321.0' by some CSV exporters."""
    number = parse_decimal(value)
    if number is None:
        return None
    if number != number.to_integral_value():
        raise ValueError(f"not a whole number: {value!r}")
    return int(number)


def parse_rating(value: str | None) -> Decimal | None:
    """Ratings like '4.5413' are stored to 2 decimal places."""
    rating = parse_decimal(value)
    return None if rating is None else rating.quantize(Decimal("0.01"))


def parse_list_field(value: str | None) -> list[str]:
    """Parse a list stored as Python-literal text, e.g. "['Vegan', 'Hydrating']".

    ast.literal_eval only reads literals (strings, lists, numbers); unlike
    eval it can never run code, so it is safe on downloaded data.
    """
    text = (value or "").strip()
    if not text:
        return []
    with warnings.catch_warnings():
        # Some ingredient texts contain stray backslashes; harmless here.
        warnings.simplefilter("ignore", SyntaxWarning)
        parsed = ast.literal_eval(text)
    if not isinstance(parsed, list) or not all(isinstance(item, str) for item in parsed):
        raise ValueError(f"expected a list of strings, got {text[:60]!r}")
    return [stripped for item in parsed if (stripped := " ".join(item.split()))]


def split_top_level_commas(text: str) -> list[str]:
    """Split on commas, except inside parentheses or inside chemical names.

    'Water (Aqua, Eau), Glycerin'  -> ['Water (Aqua, Eau)', 'Glycerin']
    '1,2-Hexanediol, Glycerin'     -> ['1,2-Hexanediol', 'Glycerin']
    'Water,Glycerin'               -> ['Water', 'Glycerin']   (some brands omit spaces)
    A comma between two digits (as in 1,2-) is part of a name.

    If a bracket is never closed (a typo in the source), brackets are ignored,
    so one typo can't swallow the rest of the list into a single item.
    Known limit: lists written without any commas stay as one item.
    """
    if _brackets_unbalanced(text):
        return _split_commas(text, respect_brackets=False)
    return _split_commas(text, respect_brackets=True)


def _brackets_unbalanced(text: str) -> bool:
    depth = 0
    for char in text:
        if char in "([":
            depth += 1
        elif char in ")]":
            depth -= 1
            if depth < 0:
                return True
    return depth != 0


def _split_commas(text: str, *, respect_brackets: bool) -> list[str]:
    items: list[str] = []
    depth = 0
    start = 0
    for i, char in enumerate(text):
        if respect_brackets and char in "([":
            depth += 1
        elif respect_brackets and char in ")]":
            depth -= 1
        elif char == "," and depth == 0:
            between_digits = text[i - 1 : i].isdigit() and text[i + 1 : i + 2].isdigit()
            if not between_digits:
                items.append(text[start:i])
                start = i + 1
    items.append(text[start:])
    return items


def normalise_ingredient(item: str) -> str | None:
    """'Glycerin*' -> 'glycerin'; 'Tocopherol. *Organic' -> 'tocopherol'."""
    # Text after a full stop is a footnote, not part of the name.
    item = item.split(". ", 1)[0]
    item = item.replace("*", "")
    item = " ".join(item.split()).strip(" .;").lower()
    return item or None


def clean_ingredients(raw: str | None) -> tuple[str | None, list[str]]:
    """Return (display text, normalised ingredient names).

    The raw field is a list of fragments: line-wrapped pieces of one list
    ('...Pentylene', 'Glycol, ...'), and for gift sets a heading per product
    ('The Essence:'). Fragments are re-joined; headings are kept in the
    display text but are not ingredients.
    """
    parts = parse_list_field(raw)
    if not parts:
        return None, []

    sections: list[tuple[str | None, list[str]]] = [(None, [])]
    for part in parts:
        if part.endswith(":"):
            sections.append((part, []))
        else:
            sections[-1][1].append(part)

    display_lines: list[str] = []
    names: list[str] = []
    for heading, fragments in sections:
        text = " ".join(" ".join(fragments).split())
        if not text and heading is None:
            continue
        display_lines.append(f"{heading} {text}".strip() if heading else text)
        for item in split_top_level_commas(text):
            name = normalise_ingredient(item)
            if name and name not in names:
                names.append(name)

    return ("\n".join(display_lines) or None), names


def parse_skin_types(highlights: Iterable[str]) -> list[str]:
    """'Best for Dry, Combo, Normal Skin' -> ['dry', 'combination', 'normal']."""
    found: list[str] = []
    for tag in highlights:
        match = SKIN_TYPE_TAG.match(tag)
        if not match:
            continue
        for word in match.group("types").split(","):
            skin_type = SKIN_TYPE_WORDS.get(word.strip().lower())
            if skin_type and skin_type not in found:
                found.append(skin_type)
    return found


def parse_concerns(highlights: Iterable[str]) -> list[str]:
    """'Good for: Acne/Blemishes' -> ['acne/blemishes']."""
    found: list[str] = []
    for tag in highlights:
        match = CONCERN_TAG.match(tag)
        if match:
            concern = match.group("concern").strip().lower()
            if concern not in found:
                found.append(concern)
    return found


def is_skincare(row: dict[str, str]) -> bool:
    return row["primary_category"].strip() == SKINCARE


def clean_row(row: dict[str, str]) -> Product:
    """Turn one raw CSV row into a Product. Raises ValueError on bad data."""
    product_id = blank_to_none(row["product_id"])
    try:
        if product_id is None:
            raise ValueError("missing product_id")
        name = blank_to_none(row["product_name"])
        brand = blank_to_none(row["brand_name"])
        if name is None or brand is None:
            raise ValueError("missing product name or brand")

        highlights = parse_list_field(row["highlights"])
        ingredients, ingredient_list = clean_ingredients(row["ingredients"])
        return Product(
            product_id=product_id,
            name=name,
            brand=brand,
            category=blank_to_none(row["secondary_category"]),
            subcategory=blank_to_none(row["tertiary_category"]),
            price_usd=parse_decimal(row["price_usd"]),
            size=blank_to_none(row["size"]),
            ingredients=ingredients,
            ingredient_list=ingredient_list,
            skin_types=parse_skin_types(highlights),
            concerns=parse_concerns(highlights),
            highlights=highlights,
            rating=parse_rating(row["rating"]),
            review_count=parse_int(row["reviews"]),
            loves_count=parse_int(row["loves_count"]),
        )
    except (ValueError, SyntaxError) as exc:
        raise ValueError(f"product {product_id or '?'}: {exc}") from exc


# --- Extract -----------------------------------------------------------------


def read_products(csv_path: Path) -> tuple[int, list[Product]]:
    """Read the CSV. Returns (rows in file, cleaned skincare products)."""
    with csv_path.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        missing = [c for c in REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"{csv_path} is missing columns: {', '.join(missing)}")
        rows = list(reader)

    products = [clean_row(row) for row in rows if is_skincare(row)]

    ids = [p.product_id for p in products]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{csv_path} has duplicate product_id values")
    return len(rows), products


# --- Load --------------------------------------------------------------------

COLUMNS = [f.name for f in fields(Product)]

# INSERT INTO products (product_id, name, ...) VALUES (%(product_id)s, %(name)s, ...)
# ON CONFLICT (product_id) DO UPDATE SET name = EXCLUDED.name, ...
# Built with psycopg.sql so names are quoted safely, never by string formatting.
UPSERT_SQL = sql.SQL(
    "INSERT INTO products ({columns}) VALUES ({values}) "
    "ON CONFLICT (product_id) DO UPDATE SET {updates}"
).format(
    columns=sql.SQL(", ").join(map(sql.Identifier, COLUMNS)),
    values=sql.SQL(", ").join(map(sql.Placeholder, COLUMNS)),
    updates=sql.SQL(", ").join(
        sql.SQL("{col} = EXCLUDED.{col}").format(col=sql.Identifier(c))
        for c in COLUMNS
        if c != "product_id"
    ),
)


def load_products(conninfo: str, products: Sequence[Product]) -> int:
    """Upsert products in one transaction. Returns how many of them are now in the table."""
    ids = [p.product_id for p in products]
    with psycopg.connect(conninfo) as conn:  # commits on success, rolls back on error
        with conn.cursor() as cur:
            cur.executemany(UPSERT_SQL, [asdict(p) for p in products])
        (present,) = conn.execute(
            "SELECT count(*) FROM products WHERE product_id = ANY(%s)", (ids,)
        ).fetchone()
    return present


# --- Command line --------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV, help="products CSV path")
    args = parser.parse_args(argv)

    conninfo = os.environ.get("DATABASE_URL")
    if not conninfo:
        print("DATABASE_URL is not set. Copy .env.example to .env first.", file=sys.stderr)
        return 1
    if not args.csv.exists():
        print(f"{args.csv} not found. Download the dataset CSVs into data/.", file=sys.stderr)
        return 1

    try:
        total, products = read_products(args.csv)
        present = load_products(conninfo, products)
    except (ValueError, psycopg.Error) as exc:
        print(f"Product ingestion failed: {exc}", file=sys.stderr)
        return 1

    print(f"read {total} rows -> kept {len(products)} skincare -> {present} in products table")
    if present != len(products):
        print("Row counts do not match.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
