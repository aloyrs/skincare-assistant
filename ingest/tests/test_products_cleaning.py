"""Unit tests for the cleaning rules. No database needed.

Each case mirrors a pattern found in the real products CSV.
"""

from decimal import Decimal
from pathlib import Path

import pytest

from skincare_ingest.products import (
    clean_ingredients,
    clean_row,
    is_skincare,
    parse_concerns,
    parse_int,
    parse_list_field,
    parse_rating,
    parse_skin_types,
    read_products,
    split_top_level_commas,
)

FIXTURE = Path(__file__).parent / "fixtures" / "products_sample.csv"


# --- List fields ---------------------------------------------------------------


def test_parse_list_field_reads_python_style_lists() -> None:
    assert parse_list_field("['Vegan', ' Hydrating ', '']") == ["Vegan", "Hydrating"]


@pytest.mark.parametrize("blank", ["", "   ", None])
def test_parse_list_field_blank_is_empty(blank: str | None) -> None:
    assert parse_list_field(blank) == []


def test_parse_list_field_rejects_non_lists() -> None:
    with pytest.raises(ValueError, match="list of strings"):
        parse_list_field("{'a': 1}")


def test_parse_list_field_never_runs_code() -> None:
    # literal_eval refuses anything that isn't a plain literal.
    with pytest.raises(ValueError):
        parse_list_field("__import__('os').getcwd()")


# --- Ingredients ---------------------------------------------------------------


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Water (Aqua, Eau), Glycerin", ["Water (Aqua, Eau)", " Glycerin"]),
        ("1,2-Hexanediol, Glycerin", ["1,2-Hexanediol", " Glycerin"]),
        ("Water,Glycerin,Squalane", ["Water", "Glycerin", "Squalane"]),
        # Unclosed bracket (typo): brackets ignored so the list still splits.
        ("Chickweed( Extract, Malt Extract", ["Chickweed( Extract", " Malt Extract"]),
    ],
)
def test_split_top_level_commas(text: str, expected: list[str]) -> None:
    assert split_top_level_commas(text) == expected


def test_clean_ingredients_rejoins_line_wrapped_fragments() -> None:
    display, names = clean_ingredients("['Glycerin, Pentylene', 'Glycol, Squalane']")
    assert display == "Glycerin, Pentylene Glycol, Squalane"
    assert names == ["glycerin", "pentylene glycol", "squalane"]


def test_clean_ingredients_removes_footnotes_and_duplicates() -> None:
    _, names = clean_ingredients("['Niacinamide*, Glycerin, glycerin, Tocopherol. *Organic']")
    assert names == ["niacinamide", "glycerin", "tocopherol"]


def test_clean_ingredients_keeps_kit_headings_out_of_the_list() -> None:
    display, names = clean_ingredients(
        "['Gentle Cleanser:', 'Water, Glycerin', 'Daily Moisturizer:', 'Water, Squalane']"
    )
    assert display == "Gentle Cleanser: Water, Glycerin\nDaily Moisturizer: Water, Squalane"
    assert names == ["water", "glycerin", "squalane"]


@pytest.mark.parametrize("blank", ["", "[]"])
def test_clean_ingredients_blank_is_unknown(blank: str) -> None:
    assert clean_ingredients(blank) == (None, [])


# --- Skin types and concerns ---------------------------------------------------


@pytest.mark.parametrize(
    "tag, expected",
    [
        ("Best for Dry, Combo, Normal Skin", ["dry", "combination", "normal"]),
        ("Best for Oily, Combo, Normal Skin", ["oily", "combination", "normal"]),
        ("Best for Combination Skin", ["combination"]),
        ("Best for Dry Skin", ["dry"]),
        ("Best for Normal Skin", ["normal"]),
        ("Best for Oily Skin", ["oily"]),
    ],
)
def test_parse_skin_types_covers_every_tag_in_the_data(tag: str, expected: list[str]) -> None:
    assert parse_skin_types(["Vegan", tag]) == expected


def test_no_skin_type_tag_means_unknown() -> None:
    assert parse_skin_types(["Vegan", "Hydrating"]) == []


def test_parse_concerns() -> None:
    tags = ["Good for: Acne/Blemishes", "Vegan", "Good for: Dark spots"]
    assert parse_concerns(tags) == ["acne/blemishes", "dark spots"]


# --- Numbers -------------------------------------------------------------------


def test_numbers() -> None:
    assert parse_rating("4.5413") == Decimal("4.54")
    assert parse_rating("") is None
    assert parse_int("1321") == 1321
    assert parse_int("12.0") == 12
    assert parse_int("") is None
    with pytest.raises(ValueError, match="whole number"):
        parse_int("12.5")


# --- Rows and files ------------------------------------------------------------


def raw_row(**overrides: str) -> dict[str, str]:
    row = {
        "product_id": "P1",
        "product_name": "Cream",
        "brand_name": "Brand",
        "primary_category": "Skincare",
        "secondary_category": "Moisturizers",
        "tertiary_category": "",
        "price_usd": "20.0",
        "size": "",
        "ingredients": "",
        "highlights": "",
        "rating": "",
        "reviews": "",
        "loves_count": "",
    }
    return row | overrides


def test_clean_row_blanks_become_none() -> None:
    product = clean_row(raw_row())
    assert product.subcategory is None
    assert product.size is None
    assert product.rating is None
    assert product.ingredient_list == []


def test_clean_row_error_names_the_product() -> None:
    with pytest.raises(ValueError, match="product P9: not a number"):
        clean_row(raw_row(product_id="P9", price_usd="cheap"))


def test_is_skincare() -> None:
    assert is_skincare(raw_row())
    assert not is_skincare(raw_row(primary_category="Makeup"))


def test_read_products_keeps_only_skincare() -> None:
    total, products = read_products(FIXTURE)
    assert total == 5
    assert [p.product_id for p in products] == ["P100", "P101", "P102"]

    cream = products[0]
    assert cream.category == "Moisturizers"
    assert cream.subcategory == "Night Creams"
    assert cream.price_usd == Decimal("42.0")
    assert cream.skin_types == ["dry", "combination", "normal"]
    assert cream.concerns == ["dryness", "anti-aging"]
    assert "1,2-hexanediol" in cream.ingredient_list
    assert "pentylene glycol" in cream.ingredient_list


def test_read_products_reports_missing_columns(tmp_path: Path) -> None:
    bad = tmp_path / "bad.csv"
    bad.write_text("product_id,product_name\nP1,Cream\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing columns: brand_name"):
        read_products(bad)


def test_read_products_rejects_duplicate_ids(tmp_path: Path) -> None:
    lines = FIXTURE.read_text(encoding="utf-8").splitlines()
    duplicated = tmp_path / "dup.csv"
    duplicated.write_text("\n".join([*lines, lines[1]]) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate product_id"):
        read_products(duplicated)
