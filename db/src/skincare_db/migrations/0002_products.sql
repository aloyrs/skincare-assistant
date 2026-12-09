-- One row per skincare product. Filled by ingest/products.py (PR 4).
-- Queried by product_search, get_ingredients and compare_products (PR 7).

CREATE TABLE products (
    -- The dataset's own product id, kept so reviews can link to it.
    product_id      text PRIMARY KEY,
    name            text NOT NULL,
    brand           text NOT NULL,
    category        text,                -- e.g. 'Moisturizers', 'Cleansers'
    price_usd       numeric(10, 2) CHECK (price_usd >= 0),
    size            text,

    -- Raw ingredient text as published, shown to the user and cited.
    ingredients     text,
    -- Normalised (lowercase, trimmed) ingredient names, for exclusion
    -- filters like "no fragrance" or "no alcohol".
    ingredient_list text[] NOT NULL DEFAULT '{}',
    -- Skin types the product targets, where the data says so:
    -- values from {'dry', 'oily', 'combination', 'normal', 'sensitive'}.
    skin_types      text[] NOT NULL DEFAULT '{}',
    -- Short product claims, e.g. 'Fragrance Free', 'Vegan'.
    highlights      text[] NOT NULL DEFAULT '{}',

    rating          numeric(3, 2) CHECK (rating BETWEEN 0 AND 5),
    review_count    integer CHECK (review_count >= 0),
    loves_count     integer CHECK (loves_count >= 0),

    created_at      timestamptz NOT NULL DEFAULT now()
);
