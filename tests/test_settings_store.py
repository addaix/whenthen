"""Settings and alert refusals: a damaged or busy settings file, a taken lock, and the storage helpers' edges."""

import os
import sys
import threading
import time

import pytest

from whenthen import alerts, core
from whenthen.store import JsonFiles, file_lock, lock_held, lock_path, write_atomic


def _task():
    return core.command_task([sys.executable, "-c", "pass"])


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(alerts, "LOCK_WAIT_S", 0.1)


def test_settings_are_not_written_over_a_file_that_cannot_be_read(root):
    path = alerts.settings_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json")
    with pytest.raises(core.JobError, match="cannot be read"):
        alerts.set_on_failure(_task(), root=root)
    with pytest.raises(core.JobError, match="cannot be read"):
        alerts.set_section("x", {"a": 1}, root=root)
    path.write_text("[1]")
    with pytest.raises(core.JobError, match="not a settings record"):
        alerts.set_on_failure(_task(), root=root)
    with pytest.raises(core.JobError, match="not a settings record"):
        alerts.set_section("x", {"a": 1}, root=root)
    assert path.read_text() == "[1]"  # and the file is left as it was


def test_settings_are_not_changed_while_another_process_changes_them(root, quick):
    with file_lock(lock_path(root, "settings")):
        with pytest.raises(core.JobError, match="another process"):
            alerts.set_on_failure(_task(), root=root)
        with pytest.raises(core.JobError, match="another process"):
            alerts.set_section("x", {"a": 1}, root=root)


@pytest.mark.parametrize("kw, match", [({"streak": 0}, "streak"), ({"streak": 10**6}, "streak"), ({"timeout_s": 0}, "timeout")])
def test_the_failure_command_refuses_nonsense_numbers(root, kw, match):
    with pytest.raises(core.JobError, match=match):
        alerts.set_on_failure(_task(), root=root, **kw)


def test_a_section_is_set_and_removed(root):
    alerts.set_section("ping", {"url": "x"}, root=root)
    assert alerts.read_settings(root)["ping"] == {"url": "x"}
    alerts.set_section("ping", None, root=root)
    assert "ping" not in alerts.read_settings(root)


def test_json_files_edges(tmp_path):
    store = JsonFiles(tmp_path / "s")
    assert "a/b" not in store and store.get("a/b", "d") == "d"
    with pytest.raises(KeyError):
        store["a/b"]
    with pytest.raises(KeyError):
        store["missing"]
    (tmp_path / "s").mkdir()
    (tmp_path / "s" / "bad.json").write_text("{oops")
    assert "bad" in store and store.get("bad", "fallback") == "fallback"
    store["ok"] = {"n": 1}
    assert len(store) == 2 and sorted(store) == ["bad", "ok"]
    del store["ok"]
    assert "ok" not in store


def test_a_failed_atomic_write_leaves_no_temp_file_and_keeps_the_old_text(tmp_path):
    path = tmp_path / "f.json"
    write_atomic(path, "old")

    class Boom:
        def __str__(self):
            raise RuntimeError("no")

    with pytest.raises(TypeError):
        write_atomic(path, Boom())  # type: ignore[arg-type]
    assert path.read_text() == "old"
    assert [p.name for p in tmp_path.iterdir()] == ["f.json"]


def test_lock_held_sees_another_process_holding_it_and_not_a_free_one(tmp_path):
    import subprocess

    path = tmp_path / "x.lock"
    assert lock_held(path) is False  # no file
    path.write_text("")
    assert lock_held(path) is False  # a file nobody holds
    code = "import sys,time,fcntl; f=open(sys.argv[1],'a'); fcntl.flock(f, fcntl.LOCK_EX); print('held', flush=True); time.sleep(20)"
    child = subprocess.Popen([sys.executable, "-c", code, str(path)], stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == "held"
        assert lock_held(path) is True
    finally:
        child.kill()
        child.wait()
    assert lock_held(path) is False  # released when the holder died


def test_a_lock_waits_for_a_holder_that_lets_go(tmp_path):
    path = tmp_path / "w.lock"
    ready, release = threading.Event(), threading.Event()

    def hold():
        with file_lock(path):
            ready.set()
            release.wait(5)

    t = threading.Thread(target=hold)
    t.start()
    ready.wait(5)
    with file_lock(path) as got:
        assert got is False
    threading.Timer(0.3, release.set).start()
    with file_lock(path, wait=5) as got:
        assert got is True
    t.join()
