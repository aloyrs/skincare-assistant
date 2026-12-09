-- One row per chunk of a review (long reviews are split into ~200-token
-- pieces). Filled by ingest/reviews.py (PR 5); searched by review_search (PR 8).
--
-- The vector (HNSW) and full-text (GIN) search indexes are NOT created here:
-- PR 5 builds them after bulk-loading, which is much faster than updating
-- them row by row during the load.

CREATE TABLE review_chunks (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    -- Stable id of the source review (assigned during ingestion) plus the
    -- chunk's position within it. Together they are unique, so re-running
    -- ingestion can skip chunks that already exist instead of duplicating them.
    review_id       text NOT NULL,
    chunk_index     integer NOT NULL CHECK (chunk_index >= 0),

    product_id      text NOT NULL REFERENCES products (product_id) ON DELETE CASCADE,
    content         text NOT NULL,

    -- Review metadata, copied onto each chunk so searches can filter on it
    -- (e.g. "what did reviewers with oily skin say?").
    rating          smallint CHECK (rating BETWEEN 1 AND 5),
    is_recommended  boolean,
    reviewer_skin_type text,
    submitted_at    date,

    -- all-MiniLM-L6-v2 produces 384 numbers per text. The column type rejects
    -- any other length, so a wrong model can't silently corrupt the index.
    embedding       vector(384) NOT NULL,
    -- Which model made the embedding, so a model swap (PR 24) is traceable.
    embedding_model text NOT NULL,

    -- Full-text search form of the content, computed by Postgres itself so it
    -- can never drift out of sync with `content`.
    content_tsv     tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,

    created_at      timestamptz NOT NULL DEFAULT now(),

    UNIQUE (review_id, chunk_index)
);

-- Lookups and joins by product ("all review chunks for product X").
CREATE INDEX review_chunks_product_id_idx ON review_chunks (product_id);
