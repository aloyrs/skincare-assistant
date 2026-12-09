# Learning log

One line per PR: what it built, and the lesson worth keeping.

| PR | Built | Lesson |
|---|---|---|
| 1 | Repo skeleton: folders, Postgres in Docker, `make` shortcuts, `.gitignore` | Protect secrets and data before writing any code |
| 2 | CI: lint + tests on every PR; `main` protected | "Works on my machine" is not proof |
| 3 | Database schema via numbered migrations | Never edit history; add the next change on top |
| 4 | 2,420 skincare products cleaned and loaded | Look at real data first; empty means unknown, not "none" |
| 5 | 50k reviews chunked, embedded locally, indexed for search | Make jobs safe to repeat; measure, don't assume |

**Overall:** make everything safe to repeat and easy to check, so each PR can trust the one before it.
