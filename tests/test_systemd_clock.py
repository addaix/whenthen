"""The systemd clock, with systemctl and loginctl replaced by a small model."""

import subprocess

import pytest

from whenthen import clocks


class FakeSystemd(clocks.SystemdClock):
    def __init__(
        self, *, missing=False, no_bus=False, fails=(), linger="yes", **kwargs
    ):
        super().__init__(**kwargs)
        self.missing, self.no_bus, self.fails, self.linger = (
            missing,
            no_bus,
            fails,
            linger,
        )
        self.enabled = self.active = False
        self.calls = []

    def systemctl(self, *args):
        verb = args[0]
        self.calls.append(verb)
        code = 0
        if self.missing:
            code = 127
        elif self.no_bus or verb in self.fails:
            code = 1
        elif verb == "enable":
            self.enabled = True
        elif verb == "restart":
            self.active = True
        elif verb == "disable":
            self.enabled = self.active = False
        elif verb == "is-enabled":
            code = 0 if self.enabled else 1
        elif verb == "is-active":
            code = 0 if self.active else 3
        return subprocess.CompletedProcess(args, code, "", "boom" if code == 1 else "")

    def loginctl(self, *args):
        return subprocess.CompletedProcess(args, 0, self.linger + "\n", "")


def _clock(tmp_path, **kwargs):
    kwargs.setdefault("python", "/py")
    return FakeSystemd(
        root=str(tmp_path / "data"), unit_dir=tmp_path / "units", **kwargs
    )


def test_install_status_and_remove(tmp_path):
    clock = _clock(tmp_path)
    assert clock.status()["installed"] is False and clock.calls == []
    assert clock.install()["action"] == "installed"
    assert clock.service.exists() and clock.timer.exists()
    status = clock.status()
    assert status["installed"] and "note" not in status and "advice" not in status
    assert clock.install()["action"] == "unchanged"
    assert clock.remove()["action"] == "removed"
    assert not clock.service.exists() and not clock.timer.exists()
    assert clock.remove()["action"] == "unchanged"


def test_lingering_off_is_said(tmp_path):
    clock = _clock(tmp_path, linger="no")
    assert "enable-linger" in clock.install()["advice"]
    assert "enable-linger" in clock.status()["advice"]


def test_missing_or_unreachable_systemd_writes_nothing(tmp_path):
    for options, words in (
        ({"missing": True}, "no `systemctl`"),
        ({"no_bus": True}, "cannot be reached"),
    ):
        clock = _clock(tmp_path, **options)
        with pytest.raises(clocks.ClockError, match=words):
            clock.install()
        assert not clock.timer.exists()


def test_a_failed_install_leaves_what_was_there(tmp_path):
    clock = _clock(tmp_path, fails=("enable",))
    with pytest.raises(clocks.ClockError, match="did not start"):
        clock.install()
    assert not clock.timer.exists() and not clock.service.exists()
    _clock(tmp_path).install()
    old = clock.service.read_text()
    moved = _clock(tmp_path, python="/new", fails=("restart",))
    with pytest.raises(clocks.ClockError):
        moved.install()
    assert moved.service.read_text() == old


def test_an_unreachable_manager_does_not_hide_an_enabled_timer(tmp_path):
    _clock(tmp_path).install()
    wants = tmp_path / "units" / "timers.target.wants"
    wants.mkdir()
    blind = _clock(tmp_path, no_bus=True)
    (wants / blind.timer.name).symlink_to(blind.timer)
    assert blind.status()["installed"] and "problem" in blind.status()
    with pytest.raises(clocks.ClockError, match="did not stop"):
        blind.remove()
    assert blind.timer.exists()


def test_awkward_paths_are_quoted_and_the_pin_is_read_back(tmp_path):
    root = str(tmp_path / 'da ta %h "x" $Y')
    pin = str(clocks.pinned_dir(root) / "abc")
    service = clocks.systemd_units(python="/a b/$py", root=root, pythonpath=pin)
    text = next(iter(service.values()))
    assert 'ExecStart="/a b/$py"' in text and "%%h" in text
    assert clocks._unit_env(text)["WHENTHEN_DATA_DIR"] == root
    assert clocks.installed_pin(clocks._unit_env(text), root) == pin


def test_systemd_is_the_default_only_without_cron(monkeypatch):
    real = _REAL_DEFAULT_NAME
    monkeypatch.setattr(clocks.sys, "platform", "linux")
    monkeypatch.setattr(
        clocks, "_run", lambda argv, **kw: subprocess.CompletedProcess(argv, 0, "", "")
    )
    monkeypatch.setattr(clocks.shutil, "which", lambda name: None)
    assert real() == "systemd"
    monkeypatch.setattr(clocks.shutil, "which", lambda name: f"/bin/{name}")
    assert real() == "cron"


_REAL_DEFAULT_NAME = clocks.default_name
