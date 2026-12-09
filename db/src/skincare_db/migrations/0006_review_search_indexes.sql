-- Search indexes for review_chunks, used by review_search (PR 8).
--
-- 0003 planned to build these after the bulk load, because building an index
-- in one go is faster than updating it row by row. In practice embedding is
-- the slow step (about 130 reviews/s on a laptop CPU), so the index updates
-- add little, and creating them here means every database (dev, tests, CI)
-- has them. Queries that pass without an index and behave differently with
-- one would be a quiet trap.

-- Vector search: "chunks whose meaning is closest to this question".
-- HNSW is an approximate nearest-neighbour graph. vector_cosine_ops matches
-- the cosine-distance operator `<=>`, so queries must use `<=>` to use it.
CREATE INDEX review_chunks_embedding_idx
    ON review_chunks USING hnsw (embedding vector_cosine_ops);

-- Keyword search: "chunks containing these (stemmed) words", via `@@`.
CREATE INDEX review_chunks_content_tsv_idx
    ON review_chunks USING gin (content_tsv);
