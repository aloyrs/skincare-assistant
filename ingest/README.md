# ingest/

Offline loaders: raw CSVs in `data/` -> cleaned rows in Postgres.

- `skincare_ingest/products.py` (PR 4): `make ingest-products`
- `skincare_ingest/reviews.py` (PR 5): `make ingest-reviews` (50k sample) or
  `make ingest-reviews-full`. Chunks reviews, embeds them locally, loads `review_chunks`.
- `skincare_ingest/embeddings.py`: the embedding model wrapper (search reuses it).
