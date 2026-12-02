"""Shared fixtures: a scratch data root, a clock that touches no crontab, a spawn that runs in-process."""

import pytest

from whenthen import core


class FakeClock:
    """A clock that records what was asked of it and leaves the OS alone."""

    name = "fake"

    def __init__(self):
        self.installed = False

    def status(self):
        return {"clock": self.name, "installed": self.installed}

    def install(self):
        self.installed = True
        return {"clock": self.name, "installed": True, "action": "installed"}

    def remove(self):
        self.installed = False
        return {"clock": self.name, "installed": False, "action": "removed"}


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.delenv(core.FIRE_ENV, raising=False)
    monkeypatch.delenv("WHENTHEN_DATA_DIR", raising=False)
    return str(tmp_path / "data")


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def spawn_inline():
    """A ``spawn`` for ``tick`` that fires in this process, so a test sees the result at once."""

    def spawn(occurrence, *, root):
        return core.fire(
            occurrence["job"], occurrence=occurrence["key"], scheduled_for=occurrence["scheduled_for"],
            source="tick", coalesced=occurrence["coalesced"], root=root,
        )  # fmt: skip

    return spawn
