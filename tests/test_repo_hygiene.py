"""Repo safety checks: secrets and raw data must never be committed.

These run in CI on every PR, so a bad .gitignore edit or an accidentally
staged .env fails the build instead of leaking into a public repo.
"""

import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

REQUIRED_ENV_KEYS = {
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
    "POSTGRES_DB",
    "POSTGRES_PORT",
    "DATABASE_URL",
    "ANTHROPIC_API_KEY",
    "CLAUDE_AGENT_MODEL",
    "CLAUDE_JUDGE_MODEL",
}


def git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False)


def is_ignored(path: str) -> bool:
    # `git check-ignore -q` exits 0 if the path is ignored, 1 if not.
    # The path doesn't need to exist.
    result = git("check-ignore", "-q", "--no-index", path)
    assert result.returncode in (0, 1), result.stderr
    return result.returncode == 0


@pytest.mark.parametrize(
    "path",
    [".env", ".env.local", ".env.production", "data/products.csv", "data/raw/reviews_0.csv"],
)
def test_secrets_and_data_are_ignored(path: str) -> None:
    assert is_ignored(path), f"{path} must be git-ignored"


def test_env_example_is_not_ignored() -> None:
    assert not is_ignored(".env.example"), ".env.example must stay committed"


def test_no_secrets_or_data_are_tracked() -> None:
    tracked = git("ls-files").stdout.splitlines()
    bad = [
        f
        for f in tracked
        if f.startswith("data/")
        or (Path(f).name.startswith(".env") and Path(f).name != ".env.example")
    ]
    assert bad == [], f"These files must not be committed: {bad}"


def test_env_example_has_required_keys() -> None:
    lines = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    keys = {
        line.split("=", 1)[0].strip()
        for line in lines
        if "=" in line and not line.lstrip().startswith("#")
    }
    missing = REQUIRED_ENV_KEYS - keys
    assert not missing, f".env.example is missing: {sorted(missing)}"


def test_env_example_has_no_real_api_key() -> None:
    for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        if line.startswith("ANTHROPIC_API_KEY="):
            assert line.strip() == "ANTHROPIC_API_KEY=", "Never put a real key in .env.example"
            return
    pytest.fail("ANTHROPIC_API_KEY line not found")
