"""Shared fixtures: a scratch data root, a clock that touches no crontab, a spawn that runs in-process."""

import subprocess

import pytest

from whenthen import clocks, core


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


@pytest.fixture(autouse=True)
def no_real_scheduler(tmp_path, monkeypatch):
    """No test may read or change this machine's crontab or launchd agents."""

    def refuse(argv, **kwargs):
        if argv[0] in ("systemctl", "loginctl"):  # as on a machine without systemd
            return subprocess.CompletedProcess(argv, 127, "", "not found")
        raise AssertionError(f"a test ran {argv[0]} on the real machine")

    monkeypatch.setattr(clocks, "_run", refuse)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(clocks, "DFLT_AGENTS_DIR", str(tmp_path / "LaunchAgents"))
    monkeypatch.setattr(clocks, "default_name", lambda: "cron")
    monkeypatch.setattr(clocks, "UNLOAD_WAIT_S", 0.0)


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
            source="tick", coalesced=occurrence["coalesced"],
            attempt=occurrence.get("attempt", 1), root=root,
        )  # fmt: skip

    return spawn
