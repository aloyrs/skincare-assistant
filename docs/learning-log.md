# Learning log

What each pull request built, and the main thing it taught.
One row per PR, added after it merges. Read the table for the short version;
open a PR's section below for the details.

---

## At a glance

| PR | What it built | Biggest lesson |
|---|---|---|
| [1](#pr-1--repo-skeleton) | Folders, Postgres in Docker, `make` shortcuts, `.gitignore` | Protect secrets and data **before** writing code |
| [2](#pr-2--ci-and-code-style) | GitHub runs lint + tests on every PR; `main` is protected | "Works on my machine" is not proof |
| [3](#pr-3--database-schema) | Three tables, created by numbered migration files | Never edit history: add the next change on top |
| [4](#pr-4--product-ingestion) | 2,420 skincare products, cleaned and loaded | Look at the real data first; **empty means unknown** |
| [5](#pr-5--review-ingestion--embeddings) | 50k reviews chunked, embedded locally, indexed for search | Make jobs safe to repeat, and **measure, don't assume** |

> **The thread running through all of them:** make everything **safe and checkable**:
> repeatable commands, rules the database enforces, fake data in tests, numbers
> instead of guesses. Then each new PR can trust what is underneath it.

---

## Where we are

```
                         ┌──────────── built ────────────┐
data/*.csv ──▶ ingest/ ──┤ products.py        reviews.py │──▶ Postgres (Docker, port 5433)
                         │ clean     chunk     embed     │      ├─ products        2,420 rows
                         └───────────────────────────────┘      ├─ review_chunks   52,584 rows + search indexes
                                                                └─ request_logs    empty until PR 12
                         ┌────────── coming next ────────┐
browser ──▶ web/ ──▶ api/ ──▶ agent loop ──▶ Claude
                         └─ tools: product_search · review_search · get_ingredients · compare
```

**Done:** the data half. Everything from here on reads from it.
**Not yet:** asking a question in plain English. That needs the API (PR 6),
search tools (PRs 7–8) and the agent loop (PR 9).

---

## PR 1 · Repo skeleton

**In one line:** the empty house with the plumbing connected.

**What it built**
- Folders: `web/`, `api/`, `db/`, `ingest/`, `evals/`, `data/`
- Postgres + pgvector running in Docker (`docker-compose.yml`)
- `Makefile`: short commands like `make up` and `make psql`
- `.gitignore`: keeps `.env` (secrets) and `data/` (raw CSVs) out of git

**Biggest lesson:** protect secrets and data *before* writing any code.
The repo is public, and a committed secret stays in git history forever.

**Try it**
```powershell
make up      # start the database
make psql    # SQL shell; \q to leave
```

**New words**
- **Container:** a program packaged with everything it needs, running in isolation.
- **Volume:** storage that survives container restarts (our data lives in `pgdata`).
- **`.env`:** your local settings and secrets. Never committed.

---

## PR 2 · CI and code style

**In one line:** a robot checks every PR before it can merge.

**What it built**
- **ruff:** checks style and catches common bugs
- **pytest:** runs the tests
- **GitHub Actions:** runs both on a clean Linux machine for every PR
- **Branch protection:** `main` refuses merges until the `checks` job is green

**Biggest lesson:** "works on my machine" is not proof. A neutral checker
runs the same steps every time, for everyone.

**Try it**
```powershell
make check   # exactly what CI runs
```

**New words**
- **CI (continuous integration):** automatic checks on every change.
- **Lockfile (`uv.lock`):** exact package versions, so every machine is identical.
- **Required check:** a status that must pass before merging.

---

## PR 3 · Database schema

**In one line:** three empty tables, plus a safe way to change them over time.

**What it built**
- `products`: one row per product
- `review_chunks`: pieces of review text, each with a meaning-vector and a keyword column
- `request_logs`: one row per question asked (used from PR 12)
- A migration runner that applies numbered SQL files once each, in order

**Biggest lesson:** never edit history. To change the schema, add the
*next* migration. The runner refuses edited files, so every copy of the
database (yours, CI's, a fresh clone) ends up identical.

**Try it**
```powershell
make migrate   # "Database is up to date" if nothing is new
```

**New words**
- **Migration:** a numbered script that changes the database's structure.
- **Checksum:** a fingerprint of a file, used to spot edits.
- **Transaction:** a group of changes that all succeed or all roll back.
- **Foreign key:** a link to a row in another table (`review_chunks` → `products`).

---

## PR 4 · Product ingestion

**In one line:** fill `products` from the messy CSV.

**What it built**
- Keeps the 2,420 skincare products out of 8,494
- Prices become numbers; ingredient text becomes a list (`["water", "glycerin", …]`)
- Tags become filters: "Best for Oily Skin" → `skin_types`, "Good for: Acne" → `concerns`
- Upsert: re-running updates rows instead of duplicating them

**Biggest lesson:** look at the real data before writing rules, and
**empty means unknown, not "none"**. A product with no skin-type tag is not
"for everyone"; we just don't know.

**Try it** (inside `make psql`)
```sql
SELECT name, brand, price_usd FROM products
WHERE 'oily' = ANY(skin_types) AND price_usd < 30
ORDER BY rating DESC LIMIT 10;
```

**New words**
- **ETL:** Extract, Transform, Load: read raw data, clean it, store it.
- **Upsert:** insert, or update if it already exists.
- **NULL:** the database's word for "unknown".
- **Fixture:** a tiny handmade data file used only by tests.

> ⚠️ Never empty the `products` table to reload it: that deletes every review with it.

---

## PR 5 · Review ingestion + embeddings

**In one line:** turn reviews into something the agent can search by *meaning*.

**What it built**
- Gives each review a stable id (a hash of author, product, date and text)
- Splits long reviews into chunks of at most 150 words
- Embeds each chunk on your laptop: free, no API calls
- Loads 50k reviews covering all 2,351 reviewed products, with two search indexes

**Biggest lesson:** make jobs **safe to repeat** and **measure, don't assume**.
- Running it twice adds nothing; stopping it halfway loses nothing.
- Timing the model found a 3.7× speedup (sort texts by length).
- One real search showed a weakness: "*didn't* break me out" matches reviews
  that say it *did*. Small models catch the topic but miss "not". Later PRs
  (hybrid search, reranker, evals) exist partly to fix and measure this.

**Try it** (inside `make psql`)
```sql
-- keyword search ("breakout" also matches "breakouts")
SELECT left(content, 100) FROM review_chunks
WHERE content_tsv @@ plainto_tsquery('english', 'sticky') LIMIT 5;

-- meaning search: reviews most similar to review 123
SELECT left(content, 100) FROM review_chunks
ORDER BY embedding <=> (SELECT embedding FROM review_chunks WHERE id = 123) LIMIT 5;
```

**New words**
- **Embedding:** 384 numbers that represent what a text means.
- **Chunk:** a piece of a review embedded on its own.
- **Cosine distance (`<=>`):** how different two meanings are (smaller = closer).
- **HNSW index:** makes "find the closest vectors" fast.
- **GIN index:** makes keyword search fast.
- **Idempotent:** running it twice gives the same result as once.

---

## Everyday commands

| Command | What it does |
|---|---|
| `make up` / `make down` | Start / stop the database (data is kept) |
| `make migrate` | Create or upgrade the tables |
| `make ingest-products` | Load products (safe to repeat) |
| `make ingest-reviews` | Load the 50k review sample (~9 min; safe to repeat or stop) |
| `make psql` | SQL shell (`\dt` lists tables, `\q` quits) |
| `make check` | Lint + tests: exactly what CI runs |

<details>
<summary><b>Full glossary</b> (click to open)</summary>

**Workflow**
- **Branch / PR:** a separate line of work / a request to merge it into `main` after review.
- **Make / Makefile:** short names for longer commands.
- **uv / workspace:** Python installer / several packages sharing one setup.
- **Linter / formatter:** finds likely bugs / fixes layout automatically.
- **Line endings (LF/CRLF):** invisible end-of-line characters; Linux needs LF.

**Database**
- **Primary key:** a row's unique id.
- **ON DELETE CASCADE:** deleting a product deletes its reviews.
- **Constraint:** a rule the database enforces (CHECK, NOT NULL, UNIQUE).
- **Advisory lock:** stops two migration runs at once.
- **`ON CONFLICT DO NOTHING`:** insert, or quietly skip if it exists.
- **COPY / staging table:** fast bulk load / a temporary table to load into first.
- **`text[]` / `ANY()`:** a list column / "is this value in the list".
- **Parameterised SQL:** values sent separately from the SQL text, preventing injection bugs.
- **EXPLAIN:** shows how Postgres will run a query, e.g. whether it uses an index.

**Data**
- **`ast.literal_eval`:** safely reads Python-style lists from text (never runs code).
- **Hash (SHA-256):** a fixed-length fingerprint of any text.
- **Round-robin sample:** every product's 1st review, then every 2nd, and so on.

**Search and AI**
- **pgvector:** the Postgres add-on that stores and compares vectors.
- **all-MiniLM-L6-v2:** the small, free embedding model, run on the CPU.
- **fastembed / ONNX Runtime:** a light way to run that model without PyTorch.
- **Token:** a word piece the model reads (about 1.3 per English word).
- **Batch / padding:** texts processed together / filler added to short ones.
- **Normalised vector:** length 1, so comparing two is a simple multiplication.
- **Full-text search / stemming:** keyword search where "breakouts" matches "breakout".
- **Hybrid search** *(PR 8)*: keyword + meaning search together.

</details>
