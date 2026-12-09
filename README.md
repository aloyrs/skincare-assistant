# Skincare Shopping Assistant

An AI shopping assistant for skincare. Describe your skin, budget and concerns in plain language, and an agent recommends 2–3 products, with every claim backed by real reviews or ingredient data.

> **Status: under construction.** Built in small pull requests; see [CLAUDE.md](CLAUDE.md) for the plan and the [learning log](docs/learning-log.md) for what each PR built and taught.
> The demo video, architecture diagram and eval results will land here when the MVP is done.

## Repo layout

```
web/      chat UI (Next.js)
api/      agent loop + tools (FastAPI)
db/       shared schema: SQL migrations + runner
ingest/   loaders: CSV -> clean -> chunk -> embed -> Postgres
evals/    test questions + scoring script
data/     raw CSVs (git-ignored; you create it)
```

## Quickstart

Requires Docker Desktop and GNU Make.

```powershell
Copy-Item .env.example .env   # bash: cp .env.example .env
make up                       # starts Postgres + pgvector on localhost:5433
make migrate                  # creates the tables (safe to re-run)
make ingest-products          # loads skincare products from data/ (safe to re-run)
make ingest-reviews           # embeds a 50k review sample locally, ~9 min (safe to re-run)
make psql                     # SQL shell inside the database
make down                     # stop (data is kept)
```

### Development

Requires [uv](https://docs.astral.sh/uv/), which installs Python 3.12 and the dev tools for you.

```powershell
uv sync        # install Python 3.12 + dev tools into .venv
make check     # lint + tests, the same checks CI runs on every PR
make format    # auto-fix code style
```

The raw data is a public Kaggle dataset of skincare products and reviews (about 8k products and 1M reviews, scraped in March 2023). Download its CSVs into a `data/` folder at the repo root. Reviews are embedded on your machine with a small free model (downloaded once, about 90 MB); no API calls.

## License

[MIT](LICENSE)
