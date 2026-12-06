"""The clock is what makes every job run: its contact with crontab and launchctl, and its refusals."""

import os
import shlex
import subprocess
import sys

import pytest

from whenthen import clocks

REAL_RUN = clocks._run  # the suite's autouse fixture replaces it with a refusal


def done(code=0, out="", err=""):
    return subprocess.CompletedProcess([], code, out, err)


def test_a_missing_tool_is_exit_127_not_an_exception():
    got = REAL_RUN(["no-such-tool-anywhere-xyz"])
    assert got.returncode == clocks._NO_SUCH_TOOL and "not found" in got.stderr


def test_a_tool_is_run_with_text_in_and_text_out():
    got = REAL_RUN([sys.executable, "-c", "import sys; print(sys.stdin.read().upper(), end='')"], stdin="abc")
    assert (got.returncode, got.stdout) == (0, "ABC")


def test_a_tool_that_does_not_answer_is_exit_124(monkeypatch):
    monkeypatch.setattr(clocks, "RUN_TIMEOUT_S", 0.5)
    got = REAL_RUN([sys.executable, "-c", "import time; time.sleep(30)"])
    assert got.returncode == clocks._TIMED_OUT and "did not answer" in got.stderr


def test_crontab_bytes_that_are_not_utf8_survive_a_round_trip(monkeypatch):
    seen = {}

    def fake(argv, *, stdin=None):
        seen["stdin"] = stdin
        return done(0, "x\udcff\n")

    monkeypatch.setattr(clocks, "_run", fake)
    cron = clocks.CronClock(root="/tmp/x")
    assert cron.read() == "x\udcff\n"


class TestCronReadWrite:
    def setup_method(self):
        self.cron = clocks.CronClock(root="/tmp/x")

    def test_no_crontab_yet_reads_as_empty(self, monkeypatch):
        monkeypatch.setattr(clocks, "_run", lambda argv, **k: done(1, "", "no crontab for me"))
        assert self.cron.read() == ""

    def test_a_machine_without_crontab_says_so(self, monkeypatch):
        monkeypatch.setattr(clocks, "_run", lambda argv, **k: done(clocks._NO_SUCH_TOOL, "", "crontab: not found"))
        with pytest.raises(clocks.ClockError, match="no `crontab` command"):
            self.cron.read()
        assert "no `crontab`" in self.cron.status()["problem"]

    def test_any_other_read_failure_is_reported(self, monkeypatch):
        monkeypatch.setattr(clocks, "_run", lambda argv, **k: done(2, "", "permission denied"))
        with pytest.raises(clocks.ClockError, match="could not read the crontab: permission denied"):
            self.cron.read()

    def test_writing_text_pipes_it_in_and_empty_text_removes_the_crontab(self, monkeypatch):
        calls = []
        monkeypatch.setattr(clocks, "_run", lambda argv, **k: calls.append((argv, k.get("stdin"))) or done())
        self.cron.write("* * * * * x\n")
        self.cron.write("  \n")
        assert calls == [(["crontab", "-"], "* * * * * x\n"), (["crontab", "-r"], None)]

    def test_removing_a_crontab_that_is_not_there_is_not_an_error(self, monkeypatch):
        monkeypatch.setattr(clocks, "_run", lambda argv, **k: done(1, "", "no crontab for me"))
        self.cron.write("")

    def test_a_refused_write_is_an_error(self, monkeypatch):
        monkeypatch.setattr(clocks, "_run", lambda argv, **k: done(1, "", "bad line 3"))
        with pytest.raises(clocks.ClockError, match="could not write the crontab: bad line 3"):
            self.cron.write("junk\n")


def test_the_environment_words_of_a_crontab_line():
    line = "* * * * * A=1 B='two words' /usr/bin/python -m whenthen tick # m"
    assert clocks._line_env(line) == {"A": "1", "B": "two words"}
    assert clocks._line_env("* * * * * 'unclosed") == {}
    assert clocks._line_env("* * * * * /usr/bin/python A=1") == {}


def test_a_pinned_copy_is_made_once_and_others_are_removed(tmp_path):
    root = str(tmp_path / "data")
    first = clocks.pin_package(root)
    assert (clocks.Path(first) / "whenthen" / "core.py").is_file()
    assert clocks.pin_package(root) == first  # the same code pins to the same copy
    stale = clocks.pinned_dir(root) / "old"
    stale.mkdir()
    (stale / "x").write_text("x")
    assert clocks.pin_package(root) == first
    assert not stale.exists()
    assert not list(clocks.pinned_dir(root).glob("*.part"))


def test_a_pin_is_recognised_only_under_the_data_root(tmp_path):
    root = str(tmp_path / "data")
    pin = str(clocks.pinned_dir(root) / "abc")
    assert clocks.installed_pin({clocks.PYTHONPATH_ENV: pin}, root) == pin
    assert clocks.installed_pin({clocks.PYTHONPATH_ENV: "/elsewhere/x"}, root) is None
    assert clocks.installed_pin(None, root) is None


class TestLaunchdFiles:
    def clock(self, tmp_path):
        return clocks.LaunchdClock(root=str(tmp_path / "data"), agents_dir=str(tmp_path / "agents"))

    def test_an_agent_file_that_cannot_be_written_is_a_clock_error(self, tmp_path, monkeypatch):
        clock = self.clock(tmp_path)

        def refuse(*a, **k):
            raise OSError("read-only file system")

        monkeypatch.setattr(clocks, "write_atomic", refuse)
        monkeypatch.setattr(clock, "launchctl", lambda *a: done(113 if a[0] == "print" else 0))
        with pytest.raises(clocks.ClockError, match="could not write the agent file"):
            clock.install()

    def test_an_agent_file_that_cannot_be_removed_is_a_clock_error(self, tmp_path, monkeypatch):
        clock = self.clock(tmp_path)
        calls = []
        monkeypatch.setattr(clock, "launchctl", lambda *a: calls.append(a[0]) or done(113 if a[0] == "print" else 0))
        clock.install()
        assert clock.path.is_file()
        monkeypatch.setattr(type(clock.path), "unlink", lambda self, *a, **k: (_ for _ in ()).throw(PermissionError("no")))
        with pytest.raises(clocks.ClockError, match="could not remove the agent file"):
            clock.remove()

    def test_an_unreadable_agent_file_reads_as_none(self, tmp_path):
        clock = self.clock(tmp_path)
        clock.path.parent.mkdir(parents=True)
        clock.path.write_text("<plist><oops")
        assert clock._on_disk() is None
