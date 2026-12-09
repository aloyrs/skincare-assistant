-- Two product fields the raw data turned out to have (found while building
-- product ingestion in PR 4).

ALTER TABLE products
    -- Second category level, e.g. category 'Moisturizers' -> subcategory
    -- 'Night Creams'. NULL when the data has no second level.
    ADD COLUMN subcategory text,
    -- Skin concerns the product targets, from 'Good for: ...' tags, lowercased:
    -- e.g. {'acne/blemishes', 'dryness'}. Empty means unknown, not "none".
    ADD COLUMN concerns text[] NOT NULL DEFAULT '{}';
