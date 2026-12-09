# Short commands for the project. Run `make` (or `make help`) to list them.
# Recipes are plain `docker compose` / `uv run` calls so they behave the same
# in PowerShell, Git Bash, macOS/Linux and CI. Avoid shell-specific syntax here.
# `uv run --env-file .env` loads settings such as DATABASE_URL from .env.

.DEFAULT_GOAL := help
.PHONY: help up down ps logs psql migrate ingest-products ingest-reviews ingest-reviews-full \
	check-env lint format test check

help:
	@echo Available commands:
	@echo   make up     - start the database and wait until it is ready
	@echo   make down   - stop containers, keeping the data volume
	@echo   make ps     - show running containers
	@echo   make logs   - follow container logs, Ctrl+C to exit
	@echo   make psql   - open a SQL shell in the database
	@echo   make migrate - start the database and apply new migrations
	@echo   make ingest-products - load skincare products from data/product_info.csv
	@echo   make ingest-reviews  - embed and load a 50k review sample, about 9 minutes
	@echo   make ingest-reviews-full - embed and load all reviews, about 3 hours
	@echo   make lint   - check code style without changing files
	@echo   make format - fix code style in place
	@echo   make test   - run the tests
	@echo   make check  - lint + test, exactly what CI runs

# --- Code quality: CI runs `make check`, so local and CI always agree --------

lint:
	uv run ruff check .
	uv run ruff format --check .

format:
	uv run ruff check --fix .
	uv run ruff format .

# Tests need DATABASE_URL, so they load .env too.
test: check-env
	uv run --env-file .env pytest

check: lint test

# --- Docker -------------------------------------------------------------------

# Stop early with a clear message if .env is missing. Uses make's own
# functions rather than shell commands, so it works on any OS.
check-env:
	$(if $(wildcard .env),,$(error .env not found. Copy .env.example to .env first))

up: check-env
	docker compose up -d --wait

down: check-env
	docker compose down

ps: check-env
	docker compose ps

logs: check-env
	docker compose logs -f

psql: check-env
	docker compose exec db psql

# --- Database -----------------------------------------------------------------

migrate: up
	uv run --env-file .env python -m skincare_db.migrate

# Safe to re-run: products are upserted, never deleted.
ingest-products: migrate
	uv run --env-file .env python -m skincare_ingest.products

# Safe to re-run and to interrupt: reviews already embedded are skipped, so a
# second run adds nothing and a stopped run carries on where it left off.
# The full run includes the 50k sample, so it never re-embeds those.
ingest-reviews: ingest-products
	uv run --env-file .env python -m skincare_ingest.reviews --sample 50000

ingest-reviews-full: ingest-products
	uv run --env-file .env python -m skincare_ingest.reviews
