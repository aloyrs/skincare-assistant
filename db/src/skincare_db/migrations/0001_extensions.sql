-- pgvector adds the `vector` column type and vector similarity search.
-- The pgvector/pgvector Docker image ships the extension; this switches it
-- on for this database.
CREATE EXTENSION IF NOT EXISTS vector;
