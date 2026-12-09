# Short commands for the project. Run `make` (or `make help`) to list them.
# Recipes are plain `docker compose` calls so they behave the same in
# PowerShell, Git Bash, macOS/Linux and CI. Avoid shell-specific syntax here.

.DEFAULT_GOAL := help
.PHONY: help up down ps logs psql check-env

help:
	@echo Available commands:
	@echo   make up   - start the database and wait until it is ready
	@echo   make down - stop containers, keeping the data volume
	@echo   make ps   - show running containers
	@echo   make logs - follow container logs, Ctrl+C to exit
	@echo   make psql - open a SQL shell in the database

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
