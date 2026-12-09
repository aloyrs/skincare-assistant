# CLAUDE.md

Project brief, rules and PR plan for Claude Code. Read this at the start of every session: it is the only shared memory between sessions.

## Project brief

An AI shopping assistant for skincare. A shopper describes their skin, budget and concerns in plain language, and an agent recommends 2–3 products, with every claim backed by real reviews or ingredient data.

**Problem.** Beauty sites have thousands of products and millions of reviews, but shoppers still filter by brand and price and then read reviews by hand. Questions like "won't break out oily skin, under $50, fragrance-free" are hard to answer with keyword search.

**Who it's for.** Shoppers in APAC markets. The MVP works in English with US-dollar prices; a second language (Chinese or Malay) and local currencies are stretch goals.

**Data.** Public data only: a public Kaggle dataset of beauty products and skincare reviews, scraped in March 2023. It has 8,000+ products across all categories and about 1M reviews covering about 2,000 skincare products, so the assistant covers **skincare only**. The user downloads the CSVs into `data/` (git-ignored). Discover column names by reading the CSV headers; don't guess them. Do not name the dataset's source retailer anywhere in the repo.

**What the data looks like** (profiled in PRs 4 and 5):
- `data/product_info.csv`: 8,494 products, all categories. Skincare = `primary_category == "Skincare"`: **2,420 products**, which are exactly the products the reviews cover (2,351 of them have reviews).
- `data/reviews_*.csv` (5 files, split by size): about 1.09M review rows. First column is an unnamed index. Columns include `author_id, rating, is_recommended, helpfulness, submission_time, review_text, review_title, skin_type, product_id`. There is no review id column.
- Reviews: 1,094,411 rows; 1,444 have no text (skipped); 524 are exact duplicates (after whitespace clean-up), leaving 1,092,443 usable. Author + product + date is *not* unique (885 clashes are real separate reviews), so the review id is a hash that includes the text. Median 50 words, 95% under 142, max 1,216. `is_recommended` is blank in 168k rows and `skin_type` in 112k: store NULL (unknown).
- List-like fields (`ingredients`, `highlights`) are stored as Python-literal strings; read them with `ast.literal_eval`, never `eval`.
- **Empty means unknown, not "none".** Only 792 products have skin types (from "Best for … Skin" tags), 1,667 have concerns ("Good for: …" tags), and 134 have no ingredient list. Filters must not treat an empty `ingredient_list` as "fragrance-free" or an empty `skin_types` as "suits everyone".
- Known limit: about 20 products write ingredients without commas, so their `ingredient_list` is one long item.

**Principle.** Ship the MVP end to end before touching any stretch item. A finished, measured MVP beats a half-built big system.

### MVP (must ship)

- Chat UI with streaming answers and product recommendation cards
- Agent with four tools: structured product search, semantic review search, ingredient lookup, product comparison
- Hybrid retrieval (keyword + vector) over review chunks, with reranking
- Grounded answers: every recommendation cites the review or ingredient it relies on
- Guardrails: no medical claims, honest "no good match" answers, budget and constraint checks
- Offline eval suite (200 labelled queries) run in CI, results in the README
- Request logging, an exact-match answer cache, one-command local setup (`make demo`) and a 2-minute demo video

### Stretch (only after MVP)

- Second language (Chinese or Malay) and multi-currency prices (SGD, MYR, AUD)
- Model routing: small model for simple filter queries, larger model for multi-step reasoning
- Semantic cache for reworded questions, reused only when hard filters (budget, skin type) match exactly
- Observability dashboard: latency, cost and failure rate per query type
- Load test with a published p95 latency under concurrent users
- A technical blog post on the eval results and tradeoffs (not a PR; the user writes it)

## Architecture

Request path, left to right:

```
browser (web/) ──SSE──▶ api/ ──▶ answer cache? ──hit──▶ return cached answer
                              │
                              └─miss─▶ agent loop ◀──▶ Claude API
                                          │
                                          ▼
                     tools: product_search · review_search · get_ingredients · compare_products
                                          │
                                          ▼
                     Postgres (one database): products table + review_chunks (pgvector + full-text)
                                          ▲
                     ingest/ (offline job: CSV → clean → chunk → embed → load)
```

- **Only the agent loop talks to Claude.** Tools are plain Python functions over Postgres.
- **One Postgres database** holds products, review chunks (with embeddings and a full-text index) and request logs. No separate vector database.
- **evals/** sends questions through the API and scores the answers; a 20-question smoke set runs in CI.

### Repo layout

```
skincare-assistant/
├── CLAUDE.md           this file
├── web/                chat UI (Next.js)
├── api/                agent loop + tools (FastAPI)
├── db/                 shared schema: SQL migrations + migration runner
├── ingest/             scripts that load the Kaggle data
├── evals/              200 test questions + scoring script
├── data/               raw Kaggle CSVs (git-ignored, never committed)
├── Makefile            short commands: make up, make migrate, make demo
├── docker-compose.yml  starts Postgres, api and web together
└── README.md           demo video, diagram, eval results
```

### Caching (all local or built in)

1. **Prompt caching:** on Anthropic's side, enabled with one setting on the system prompt and tool list. The biggest cost saver (PR 21).
2. **Answer cache:** in memory in the backend, keyed by the normalised, hashed question (PR 19). Add Redis in Docker only if it must survive restarts.
3. **Embedding cache:** embeddings stored in Postgres, so ingestion never embeds the same review twice (PR 5).

## Tech stack

| Area | Choice |
|---|---|
| Frontend | Next.js (TypeScript), streaming via server-sent events |
| Backend | Python 3.12, FastAPI, Anthropic Python SDK; **uv** for packages and Python versions; pytest |
| Data | Postgres 17 with pgvector (`pgvector/pgvector:pg17` image), Postgres full-text search for the keyword side |
| Embeddings | `all-MiniLM-L6-v2` (384 dimensions), runs locally for free; a multilingual model replaces it in PR 24 |
| Claude models | Names set in `.env` (`CLAUDE_AGENT_MODEL`, `CLAUDE_JUDGE_MODEL`), never hard-coded: a Sonnet model for the agent, a Haiku model for the eval judge |
| Evals | `evals/run.py`; 20-question smoke set in GitHub Actions |
| Linters | ruff (Python), ESLint (TypeScript) |
| Run | Docker Compose on the laptop; nothing is hosted. The Claude API is the only cloud part |

## Local environment

- **OS:** Windows 11. The user works in **PowerShell**. Give commands in PowerShell syntax (e.g. `Copy-Item`, not `cp`) unless they're for bash/CI.
- **Python:** the system `python` is 3.14. Always use uv-managed **Python 3.12** (`uv python pin 3.12`, `uv run …`). Never install packages globally.
- **Make:** GNU Make 4.4.1 (installed via winget). Claude Code's own shell may not have it on PATH; prepend `$env:LOCALAPPDATA\Microsoft\WinGet\Packages\ezwinports.make_Microsoft.Winget.Source_8wekyb3d8bbwe\bin`. Makefile recipes must stay shell-neutral: plain commands only, no bash-only or cmd-only syntax, no unquoted parentheses in `echo`. They must run in PowerShell/cmd, Git Bash and Linux CI.
- **Database port:** a separately installed PostgreSQL 15 Windows service owns port **5432**. The Docker database is exposed on **5433** (`POSTGRES_PORT` in `.env`). Code on the host connects to `localhost:5433`; code inside Docker connects to `db:5432`.
- **Line endings:** `.gitattributes` forces LF. Keep it that way; CRLF breaks scripts in Linux containers. The Windows system `python` writes CRLF from `write_text()`; edit files with the editor tools or `uv run python` with `newline="\n"`.

### Commands

```
make up      start the database (waits for the healthcheck)
make down    stop containers; data stays in the pgdata volume
make ps      show running containers
make logs    follow logs
make psql    SQL shell in the database
make migrate start the database and apply new migrations
make ingest-products  load the 2,420 skincare products (safe to re-run)
make ingest-reviews   embed + load a 50k review sample, ~9 min (safe to re-run or stop)
make ingest-reviews-full  all ~1.09M reviews, ~3 h; skips what is already embedded
make lint    ruff check + ruff format --check (no changes)
make format  fix style in place
make test    pytest (loads .env; DB tests need `make up`)
make check   lint + test: exactly what CI runs
```

`make demo` arrives in PR 20.

### Python workspace and CI

- The root `pyproject.toml` is a **uv workspace root** (not a package). It holds the shared dev tools (ruff, pytest), the ruff and pytest config, and the single `uv.lock`. Members so far: `db/` (package `skincare_db`), `ingest/` (package `skincare_ingest`). `api/` and `evals/` are added as workspace members (each with its own `pyproject.toml` and dependencies) when their first code lands. Each new member is also added to the root `dependencies` and `[tool.uv.sources]` (so `uv sync` installs everything) and to ruff's `src` list.
- Repo-level tests live in `tests/`; member packages keep their own tests in their folder. The shared database fixtures (`server_url`, `empty_db`, `migrated_db`) live in `skincare_db/testing.py` and are loaded for every folder by the root `conftest.py`. Add new test folders to `testpaths` in the root `pyproject.toml`.
- After changing dependencies, run `uv lock` and commit `uv.lock`. CI runs `uv sync --locked`, which fails if the lockfile is stale.
- CI (`.github/workflows/ci.yml`, job `checks`) starts a `pgvector/pgvector:pg17` service container on port 5433, copies `.env.example` to `.env`, applies migrations, runs `make check` and validates `docker-compose.yml`. `main` is branch-protected: the `checks` status must pass before merging.
- ruff also formats Python code blocks inside Markdown files.
- ESLint for the frontend is added in PR 13, when `web/` has code.

### Database and migrations

- Schema changes are plain SQL files in `db/src/skincare_db/migrations/`, named `NNNN_description.sql` and applied in order by `python -m skincare_db.migrate` (`make migrate`). Each runs once, in its own transaction; `schema_migrations` records the version and a checksum.
- **Never edit a migration that has been merged.** The runner refuses changed files. To change the schema, add the next numbered file.
- Tables: `products`, `review_chunks` (with `embedding vector(384)` and a generated `content_tsv`), `request_logs`. Review chunks are unique on `(review_id, chunk_index)` so ingestion can be re-run safely.
- Search indexes (migration 0006): HNSW on `embedding` with `vector_cosine_ops`, GIN on `content_tsv`. They were planned for after the bulk load, but embedding is the slow step, so they live in a migration and every database has them. Vector queries must use the cosine-distance operator `<=>` to use the index.
- Database tests use the shared fixtures in `skincare_db/testing.py`: each test gets a fresh `skincare_test_<random>` database that is dropped afterwards, so the dev data is never touched. Locally they skip if the database is down; in CI they fail.
- **Never empty or truncate `products` to reload it.** `review_chunks` references it with `ON DELETE CASCADE`, so that would delete every embedded review. Ingestion upserts (`INSERT … ON CONFLICT DO UPDATE`).
- Ingestion tests use small handmade fixture CSVs in `ingest/tests/fixtures/` with made-up products and only the columns the code reads. CI never sees the real data.
- Use psycopg 3 with raw SQL and `%s` parameters. Never build SQL by string formatting; use `psycopg.sql.Identifier` for names.

### Reviews and embeddings

- Model: `sentence-transformers/all-MiniLM-L6-v2` via **fastembed** (ONNX Runtime, no PyTorch), defined once in `skincare_ingest/embeddings.py` (`MODEL_NAME`, `LocalEmbedder`). Vectors are normalised (length 1). Every row records `embedding_model`. **Search (PR 8) must embed questions with the same model**, or the numbers are not comparable.
- The model downloads (about 90 MB) into `.cache/models/` (git-ignored). CI caches that folder. Tests that need the real model are marked `@pytest.mark.model`; all other tests use `skincare_ingest.testing.FakeEmbedder`.
- `review_id` = first 32 hex chars of SHA-256 over `author_id, product_id, submission_time, review_text` joined by `\x1f`. Never change this recipe: every stored review would get a new id and be embedded again.
- Known limit, seen on real data: the small model matches topic more than meaning, so "didn't break me out" ranks reviews saying "broke me out" highest. Keyword search (PR 8), the reranker (PR 18) and the evals exist partly for this.
- Chunks: title first, then sentences packed up to 150 words (about 200 tokens; the model ignores text past 256 tokens). About 1.05 chunks per review.
- `--sample N` takes each product's 1st review, then each product's 2nd, and so on (in review-id order), so every product is covered and a bigger sample contains the smaller one.
- Ingestion skips review ids already in `review_chunks` *before* embedding, commits every 2,000 reviews, and loads via COPY into a temp staging table + `INSERT … ON CONFLICT DO NOTHING`. Stopping it is safe; re-running continues.
- Speed on the user's laptop (Ryzen 5 5600X): about 100 reviews/s end to end (embedding alone 130/s after sorting each batch by length; 36/s without). The 50k sample takes about 9 minutes and gives 52,584 chunks over all 2,351 reviewed products; a re-run takes about 20 s. fastembed's `parallel=` option breaks on Windows; don't use it.

## Rules

**Workflow**
- One PR per Claude Code session: plan → build → review → merge. Start each PR in plan mode and wait for approval before editing files.
- Work on a branch named `pr-NN-short-name` (e.g. `pr-03-database-schema`). Never commit directly to `main`. Open the PR with `gh pr create`.
- One PR = one idea, small enough to read in 20–30 minutes. If it grows, split it and say so.
- Don't start the next PR's work. If something belongs in a later PR, note it in the PR description instead.

**Tests**
- Every PR includes tests, and they run locally before the PR is opened. Report failures honestly.
- Run `make check` before every push. A PR is only ready when CI is green.
- Unit and integration tests use **recorded Claude responses** (mocks/fixtures). Tests never call the real Claude API or spend credit.
- From PR 17 on, the eval smoke set must pass before merging. Every change after PR 17 is judged against the recorded baseline.

**Secrets and public-repo hygiene**
- The repo is **public**. The API key never appears in code, chat, logs, commits or PR text. It lives only in the local `.env` and, from PR 17, in the GitHub Actions secret `ANTHROPIC_API_KEY`.
- `.env` and `data/` are never committed. Check `git status` before every commit.
- Keep repo files about the project only: no hiring or career material, no employer references, no personal details. Don't name the dataset's source retailer.

**Code**
- Claude model names come from settings read from `.env`; never hard-code them.
- Typed request/response schemas in FastAPI. Validate Claude's structured output against a schema.

**"You write" PRs (9 and 14)**
- The user writes PR 9 (agent loop) and PR 14 (eval harness) by hand. Claude Code explains, answers questions and reviews, but does **not** write the implementation unless the user explicitly asks for a specific piece. The user must be able to explain every line of every PR, and these two most of all.

## Teaching mode

The user is learning as they build. For every PR:

**Before writing any code**, explain in plain language:
1. **Why this PR exists:** the problem it solves and what would break or be missing without it.
2. **How it fits the architecture:** which part of the system it touches and what earlier/later PRs it connects to.
3. **Alternatives considered:** the realistic options, and why this choice won (cost, simplicity, what the evals will show, etc.).
4. **New terms:** define every term that hasn't come up in an earlier PR, in one or two plain sentences.

Then show the plan and wait for approval.

**After writing the code**, walk through the key files: what each one does, the few lines that matter most, and **what to look for when reviewing**, such as edge cases, design decisions worth questioning, and how to run and check it yourself.

## Evaluation plan

Every design choice is backed by a number from a fixed eval set.

**Eval set (200 hand-labelled queries):** 120 normal shopping questions, 40 hard multi-constraint, 20 that should get "no good match", 20 adversarial (medical claims, prompt injection in reviews). Each has expected products or an expected behaviour. Claude drafts each question with candidate products pulled from the database; the user approves or fixes every label. Prompt-injection cases use planted fake reviews kept in a **test-only table**.

| Metric | How it's measured | Target |
|---|---|---|
| Retrieval recall@5 | Expected product appears in the top 5 retrieved | Set after baseline run |
| Groundedness | Share of claims traceable to a cited review or ingredient (LLM judge, spot-checked by hand) | 95%+ |
| Constraint accuracy | Recommendations within budget, skin type and exclusions | 99%+ |
| Correct refusal | Medical and no-match queries handled honestly | 100% on the 40 cases |
| Latency | p50 and p95, end to end | p95 under 5 s |
| Cost | USD per query, averaged over the set | Set after baseline run |

**Ablations (one change at a time):**
1. Vector search only vs hybrid vs hybrid + reranker
2. Chunk size: whole review vs 200-token chunks
3. Small model vs large model vs routing between them (stretch, PR 21)
4. With vs without prompt caching: cost and latency only, since answers should not change (stretch, PR 21)

**Reporting:** one results table in the README, a chart of quality against cost per configuration, and a short note on the tradeoff chosen and why.

## PR workflow

1. The user says "Let's do PR N from CLAUDE.md".
2. Claude Code gives the teaching-mode explanation, then the plan, and waits for approval.
3. Claude Code creates the branch, writes code and tests, runs them locally, and verifies the "Done when" condition.
4. Claude Code opens the PR with `gh pr create` using the template below, then gives the teaching-mode walkthrough.
5. The user reads the diff, runs it, asks questions, and merges.
6. Each PR's branch ticks the previous PR's box in the checklist below and adds that PR to `docs/learning-log.md` (a row in "At a glance" plus a short section: in one line, what it built, biggest lesson, try it, new words; update "Where we are"). Nobody commits directly to `main`.

**PR description template**

```
## What changed
<bullets>

## Why
<the problem this solves; how it fits the plan>

## How to test
<exact PowerShell commands, and what you should see>

## Done when
<the checklist condition, and how it was verified>
```

## PR checklist

Twenty MVP PRs in six phases (about one weekend each), then five stretch PRs. Record the eval baseline right after PR 17. Tick a box after the PR is merged.

### Phase 1: Setup and data

| ✓ | # | PR | What changes | Done when |
|---|---|---|---|---|
| [x] | 1 | Repo skeleton | CLAUDE.md (project brief + this PR list), folders (web, api, ingest, evals, data), README stub, .gitignore covering .env and data/, .env.example, docker-compose.yml with Postgres + pgvector, a Makefile of short commands | `make up` starts Postgres and you can connect; `git status` shows no data or .env files |
| [x] | 2 | CI and code style | GitHub Actions running linters (automatic style checkers) and tests on every PR | The PR shows a green check |
| [x] | 3 | Database schema | Migrations (versioned scripts that create tables) for products, review_chunks and request_logs | `make migrate` creates all three tables |
| [x] | 4 | Product ingestion | `ingest/products.py`: reads the products CSV, keeps skincare, cleans prices and ingredients, extracts skin-type info where the data has it, loads the products table | Row count matches the CSV; cleaning rules have tests |
| [ ] | 5 | Review ingestion + embeddings | `ingest/reviews.py`: chunks reviews, embeds them locally, loads review_chunks, builds the vector and full-text indexes; a `--sample` flag; skips rows already embedded | A 50k-review sample loads; running it again adds nothing |

### Phase 2: Backend and agent

| ✓ | # | PR | What changes | Done when |
|---|---|---|---|---|
| [ ] | 6 | API server skeleton | FastAPI app, `/health` endpoint, settings read from .env (including Claude model names), Anthropic SDK client, structured logs | `/health` returns OK inside Docker |
| [ ] | 7 | Product tools | product_search, get_ingredients, compare_products, with unit tests on a test database | Tests pass for budget, skin type and exclusion filters |
| [ ] | 8 | Review search | review_search with vector, keyword and hybrid modes; hybrid merges both lists by rank (reciprocal rank fusion) | A test shows "no breakouts" finds reworded reviews |
| [ ] | 9 | Agent loop (*user writes*) | Tool-use loop with a max number of rounds, tool-error handling and timeouts; system prompt; `POST /ask` | A real question returns an answer that used at least 2 tools |
| [ ] | 10 | Structured output + guardrails | JSON schema for recommendations with citations, validation with one retry; medical-claim refusal; honest no-match answer; constraint checker | Bad JSON is retried; over-budget picks are blocked |
| [ ] | 11 | Streaming | `POST /ask/stream` using server-sent events | Words arrive one by one in the terminal |
| [ ] | 12 | Request logging | One request_logs row per question: model, tokens, cost, latency, tools used, errors | Cost per question is visible in the table |

### Phase 3: Frontend

| ✓ | # | PR | What changes | Done when |
|---|---|---|---|---|
| [ ] | 13 | Chat UI | Next.js chat page: streaming text, product cards with citation links, loading and error states | A full question works end to end in the browser |

### Phase 4: Evals

| ✓ | # | PR | What changes | Done when |
|---|---|---|---|---|
| [ ] | 14 | Eval harness (*user writes*) | `evals/run.py`: sends each case through the API, scores recall@5, constraint accuracy, refusals, latency and cost, writes a results file | Prints a scorecard for 10 sample cases |
| [ ] | 15 | Eval dataset | 200 cases: 120 normal, 40 multi-constraint, 20 no-match, 20 adversarial. Candidate products pulled from the database; prompt-injection cases use planted test reviews | Claude drafts; the user has checked every label |
| [ ] | 16 | Groundedness judge | LLM-as-judge scorer, plus 20 answers the user grades by hand to check the judge | The judge's grades have been compared with the user's and the rubric fixed where they differ |
| [ ] | 17 | CI eval gate | 20-question smoke set on every PR, run against a small fixture dataset that contains every product those questions expect; full 200 run on demand; API key from a GitHub secret | A PR that breaks retrieval fails CI; baseline recorded |

### Phase 5: Improve

| ✓ | # | PR | What changes | Done when |
|---|---|---|---|---|
| [ ] | 18 | Reranker + ablation runner | Optional reranking step with a small local cross-encoder model; `evals/ablate.py` runs each configuration and writes a comparison table | Table of vector vs hybrid vs hybrid + reranker |
| [ ] | 19 | Exact-match answer cache | Normalised, hashed question cache in the API server, behind a feature flag, off during evals | A repeated question returns instantly with no Claude call |

### Phase 6: Package

| ✓ | # | PR | What changes | Done when |
|---|---|---|---|---|
| [ ] | 20 | README + one-command setup | README with demo video, diagram, eval results and tradeoffs; `make demo` loads sample data and starts everything | A fresh clone runs with one command |

### Stretch (after the MVP; do 21 and 22 first)

| ✓ | # | PR | What changes | Done when |
|---|---|---|---|---|
| [ ] | 21 | Model routing + prompt caching | Simple questions go to a small model; prompt caching on the system prompt and tool list | README shows cost per question before and after, with eval scores held |
| [ ] | 22 | Semantic cache | Reuse an answer only if meaning similarity passes a threshold AND hard filters match exactly; near-miss eval pairs ($30 vs $50) | Hit rate and wrong-hit rate reported; wrong hits at 0% |
| [ ] | 23 | Dashboard | `/dashboard` page reading request_logs: cost per question, p95 latency, cache hit rate, error rate | Charts update after running the eval suite |
| [ ] | 24 | Multilingual + currencies | Chinese or Malay questions with a multilingual embedding model; SGD, MYR and AUD prices converted from USD; language eval cases | Non-English eval cases pass at a similar rate to English |
| [ ] | 25 | Load test | `loadtest/` scripts with k6 or Locust | README reports p95 latency under concurrent users |

## User-only tasks

These need the user's accounts, machine or judgment. Remind the user when a PR depends on one.

- Download the Kaggle CSVs into `data/` (needed before PR 4)
- Create a Claude API key in the Claude Console, set a monthly spend limit (e.g. $20), and paste it into the local `.env` (needed before PR 9)
- Before PR 17: create a second key with a lower limit and add it as the GitHub Actions secret `ANTHROPIC_API_KEY`
- Write PR 9 (agent loop) and PR 14 (eval harness), with Claude Code reviewing
- Check and correct every label in the 200 eval questions (PR 15)
- Grade 20 answers by hand to check the judge (PR 16)
- Record the 2-minute demo video (PR 20)
- Review, run and merge each PR
