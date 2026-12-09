# ingest/

Offline loaders: raw CSVs in `data/` -> cleaned rows in Postgres.

- `skincare_ingest/products.py` (PR 4): `make ingest-products`
- `skincare_ingest/reviews.py` (PR 5): chunks, embeddings, search indexes
