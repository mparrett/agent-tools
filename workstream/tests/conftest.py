"""Shared fixtures: every store a module reads, built synthetically under tmp_path."""

from __future__ import annotations

from collections.abc import Mapping

import pytest
from synthetic import CASES, SyntheticStore, build_all


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "ranks: the test ranks a session against the whole store, so its fixture"
        " builds every synthetic case rather than only the one it reads",
    )


@pytest.fixture(autouse=True)
def _isolate_weft_actor(monkeypatch, tmp_path):
    """`workstream hook` sets WEFT_ACTOR in os.environ, and the session lookup
    is cached per process; neither may carry from one test to the next."""
    from workstream import seam, store

    # Forks are read from the hook log and cached per process; a test sees only
    # the log its own store writes, never this machine's.
    monkeypatch.setenv("CLAUDE_HOOK_LOG_DIR", "/nonexistent/claude-hooks")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg-cache"))
    seam._cl._fork_session_ids.cache_clear()

    # setenv then delenv: teardown removes the key even if a test set it.
    monkeypatch.setenv("WEFT_ACTOR", "")
    monkeypatch.delenv("WEFT_ACTOR")
    store._session_for_actor.cache_clear()
    yield
    store._session_for_actor.cache_clear()


@pytest.fixture
def synthetic_store(tmp_path, monkeypatch):
    store = SyntheticStore(tmp_path / "store")
    for key, value in store.env().items():
        monkeypatch.setenv(key, value)
    # gh cache lives under XDG_CACHE_HOME (anchors.py); keep it in the tmp root too.
    monkeypatch.setenv("XDG_CACHE_HOME", str(store.root / "xdg-cache"))
    # The weft binary itself is left to seam.weft_bin(); only its store is redirected.
    yield store


@pytest.fixture
def acceptance_cases(synthetic_store):
    return build_all(synthetic_store)


@pytest.fixture
def lazy_cases(synthetic_store):
    """`acceptance_cases`, building each case on first lookup. Most tests read one
    case, and every case is a few dozen git subprocesses; building all of them for
    each test dominated the suite. Only for tests that read their own case: one
    that lists repos, scans the store, or ranks against other cases' sessions
    needs `acceptance_cases`, or it sees a store missing what it expects."""
    return _LazyCases(synthetic_store)


class _LazyCases(Mapping):
    """Iterates and sizes over every case, as `acceptance_cases` does, so a loop over
    its values checks all of them instead of only those built so far."""

    def __init__(self, store: SyntheticStore):
        self.store = store
        self.built: dict[str, dict] = {}

    def __getitem__(self, name: str) -> dict:
        if name not in self.built:
            self.built[name] = CASES[name](self.store)
        return self.built[name]

    def __iter__(self):
        return iter(CASES)

    def __len__(self) -> int:
        return len(CASES)
