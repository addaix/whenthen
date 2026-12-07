"""Paths of the scheduler core that only fail when something is off: damaged files, signals, a taken lock."""

import errno
import os
import signal
import socket
import sys
import threading
from datetime import datetime, timedelta, timezone

import pytest

from whenthen import core, triggers
from whenthen.store import file_lock, lock_path

T0 = datetime(2026, 12, 7, tzinfo=timezone.utc)


def _job(root, name="j", argv=None, **kw):
    task = core.command_task(argv or [sys.executable, "-c", "pass"])
    core.put_job(
        core.make_job(
            name, trigger=triggers.build(now=T0, every="1h"), task=task, now=T0, **kw
        ),
        root=root,
    )
    return name


def test_alive_is_false_for_what_is_not_a_pid_and_true_for_this_process():
    assert (
        not core._alive(None)
        and not core._alive(0)
        and not core._alive("12")
        and not core._alive(-3)
    )
    assert core._alive(os.getpid())
    assert not core._alive(2**22 + 999_999)


def test_alive_counts_a_process_of_someone_else_as_alive(monkeypatch):
    def denied(pid, sig):
        raise PermissionError

    monkeypatch.setattr(os, "kill", denied)
    assert core._alive(1234)


@pytest.mark.parametrize(
    "argv, kw, match",
    [
        ([], {}, "empty"),
        (["true"], {"env": {"A\nB": "x"}}, "cannot be stored"),
        (["true"], {"env": {"A": "x\ny"}}, "cannot be stored"),
        (["true"], {"env": {"A=B": "x"}}, "cannot be stored"),
        (["true"], {"cwd": "/no/such/folder"}, "does not exist"),
        (["true"], {"env_file": "/no/such/file"}, "does not exist"),
        (["/no/such/program"], {}, "not an executable"),
        (["no-such-program-anywhere"], {"env": {"PATH": "/nonexistent"}}, "not"),
    ],
)
def test_a_command_task_that_cannot_run_is_refused_when_it_is_added(argv, kw, match):
    with pytest.raises(core.JobError, match=match):
        core.command_task(argv, **kw)


def test_unreadable_run_files_are_skipped_not_fatal(root):
    name = _job(root)
    folder = core.runs_dir(name, root)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "broken.json").write_text("{not json")
    assert core.running(name, root=root) is None
    assert core.runs(name, root=root) == []
    assert core._status_of(folder / "broken.json") is None
    (folder / "list.json").write_text("[1, 2]")
    assert core._status_of(folder / "list.json") is None
    assert core._read_record(folder / "broken.json") is None
    assert core._read_record(folder / "list.json") is None
    assert core._read_record(folder / "absent.json") is None


def test_a_script_that_cannot_be_read_is_reported(tmp_path):
    gone = tmp_path / "gone.py"
    assert "could not be read" in core._script_changed(
        {"argv": [str(gone)], "script_sha256": "abc"}
    )
    assert core._script_changed({"argv": [str(gone)]}) is None
    gone.write_text("print(1)")
    assert "changed after" in core._script_changed(
        {"argv": [str(gone)], "script_sha256": "abc"}
    )


def test_the_tick_does_nothing_while_another_tick_holds_its_lock(root):
    _job(root)
    with file_lock(lock_path(root, "tick")):
        done = core.tick(
            root=root,
            now=T0 + timedelta(hours=2),
            spawn=lambda o, *, root: pytest.fail("fired"),
        )
    assert done["skipped"] == "another tick is running"


def test_the_tick_spawns_fire_with_every_argument_the_occurrence_carries(
    root, monkeypatch
):
    seen = []
    monkeypatch.setattr(core, "spawn_detached", lambda argv, *, root: seen.append(argv))
    core._spawn_fire(
        {
            "job": "j",
            "key": "k",
            "scheduled_for": "2026-12-07T01:00:00+00:00",
            "coalesced": True,
            "attempt": 3,
        },
        root=root,
    )
    (argv,) = seen
    assert argv[-7:] == [
        "--source",
        "tick",
        "--scheduled-for",
        "2026-12-07T01:00:00+00:00",
        "--coalesced",
        "--attempt",
        "3",
    ]
    assert (
        argv[argv.index("fire") + 1] == "j"
        and argv[argv.index("--occurrence") + 1] == "k"
    )
    assert "--coalesced" in argv and argv[argv.index("--attempt") + 1] == "3"
    core._spawn_fire({"job": "j", "key": "k", "scheduled_for": None}, root=root)
    assert (
        "--coalesced" not in seen[-1]
        and "--attempt" not in seen[-1]
        and "--scheduled-for" not in seen[-1]
    )


def test_spawn_detached_points_the_child_at_the_data_root(root, tmp_path):
    out = tmp_path / "out.txt"
    core.spawn_detached(
        [
            sys.executable,
            "-c",
            f"import os; open({str(out)!r}, 'w').write(os.environ['WHENTHEN_DATA_DIR'])",
        ],
        root=root,
    )
    import time

    for _ in range(100):
        if out.exists() and out.read_text():
            break
        time.sleep(0.1)
    assert out.read_text() == str(core.data_dir(root))


def test_the_same_occurrence_run_twice_at_once_is_a_duplicate(root):
    name = _job(root)
    with file_lock(core.run_lock_path(root, name, "k")):
        assert core.fire(name, occurrence="k", root=root)["status"] == "duplicate"
    assert core.fire(name, occurrence="k", root=root)["status"] == "ok"
    assert core.fire(name, occurrence="k", root=root)["status"] == "duplicate"
    assert not core.run_lock_path(
        root, name, "k"
    ).exists()  # a lock does not outlive its run


def test_a_retry_that_is_not_waiting_is_a_duplicate(root):
    name = _job(root)
    assert (
        core.fire(name, occurrence="nope", attempt=2, root=root)["status"]
        == "duplicate"
    )
    core.fire(name, occurrence="done", root=root)
    assert (
        core.fire(name, occurrence="done", attempt=2, root=root)["status"]
        == "duplicate"
    )


def test_an_unexpected_failure_in_a_run_is_recorded_not_left_started(root, monkeypatch):
    name = _job(root)

    def boom(*a, **k):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(core, "run_command", boom)
    record = core.fire(name, occurrence="k", root=root)
    assert record["status"] == "error" and "disk on fire" in record["detail"]
    assert core.runs(name, root=root)[0]["status"] == "error"


def test_telling_whenthen_to_stop_ends_the_run_and_says_so(root, monkeypatch):
    name = _job(root, argv=[sys.executable, "-c", "import time; time.sleep(30)"])
    threading.Timer(1.0, os.kill, (os.getpid(), signal.SIGTERM)).start()
    record = core.fire(name, occurrence="k", root=root)
    assert record["status"] == "interrupted"
    assert signal.getsignal(signal.SIGTERM) is not None  # the handler is put back


def test_the_stop_handler_is_not_installed_off_the_main_thread():
    result = []

    def work():
        with core._stoppable():
            result.append("ran")

    t = threading.Thread(target=work)
    t.start()
    t.join()
    assert result == ["ran"]


def test_stop_previous_ignores_a_run_that_is_already_gone(root, monkeypatch):
    name = _job(root, overlap="replace")
    monkeypatch.setattr(core, "running", lambda *a, **k: {"pid": 2**22 + 777_777})
    code = "import sys; from whenthen import core; core._stop_previous(sys.argv[1], root=sys.argv[2])"
    import subprocess

    with file_lock(
        lock_path(root, f"job.{name}")
    ):  # a run holds the job, but the pid it names is gone
        monkeypatch.setattr(
            os, "kill", lambda pid, sig: (_ for _ in ()).throw(ProcessLookupError())
        )
        # same process: the probe sees the lock taken by another descriptor
        core._stop_previous(name, root=root)  # must not raise


def test_the_local_host_name_is_only_asked_of_macos(monkeypatch):
    core._local_host_name.cache_clear()
    monkeypatch.setattr(sys, "platform", "linux")
    assert core._local_host_name() is None
    core._local_host_name.cache_clear()
    monkeypatch.setattr(sys, "platform", "darwin")

    class Done:
        returncode, stdout = 0, " Mac-Mini \n"

    monkeypatch.setattr(core.subprocess, "run", lambda *a, **k: Done)
    assert core._local_host_name() == "Mac-Mini"
    core._local_host_name.cache_clear()
    Done.returncode = 1
    assert core._local_host_name() is None
    core._local_host_name.cache_clear()

    def missing(*a, **k):
        raise FileNotFoundError

    monkeypatch.setattr(core.subprocess, "run", missing)
    assert core._local_host_name() is None
    core._local_host_name.cache_clear()


def test_running_skips_a_run_file_that_is_json_but_not_a_record(root):
    """#72: a list, a string or a number in a run file must not crash the tick."""
    name = _job(root)
    folder = core.runs_dir(name, root)
    folder.mkdir(parents=True, exist_ok=True)
    for i, text in enumerate(("[1]", '"x"', "3", "null")):
        (folder / f"bad{i}.json").write_text(text)
    assert core.running(name, root=root) is None


# ---- damaged files (#76): each one is skipped or reported, none uses up an occurrence ----


@pytest.mark.parametrize(
    "damage", ['{"retry": null}', '"x"', "[1]", '{"retry": "x"}', '{"retry": [1]}']
)
def test_a_damaged_state_file_does_not_stop_the_job_running(root, damage):
    name = _job(root)
    path = core.data_dir(root) / "state" / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(damage)
    record = core.fire(name, occurrence="k1", root=root)
    assert record["status"] == "ok", record


def test_a_retrying_record_with_damaged_attempts_does_not_stop_the_next_run(root):
    name = _job(root)
    core._write_record(
        name,
        "old",
        {
            "job": name,
            "occurrence": "old",
            "status": "retrying",
            "started_at": core.iso(T0),
            "attempts": [1],
        },
        root=root,
    )
    assert core.fire(name, occurrence="new", root=root)["status"] == "ok"
    assert core._read_record(core._record_path(name, "old", root))["status"] == "failed"


@pytest.mark.parametrize(
    "damage",
    [
        "{}",
        '{"status": "ok"}',
        '{"status": 3, "occurrence": "x"}',
        '{"status": "failed", "occurrence": "x", "started_at": 5}',
    ],
)
def test_a_run_file_without_the_fields_readers_need_is_skipped(root, clock, damage):
    name = _job(root)
    folder = core.runs_dir(name, root)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "bad.json").write_text(damage)
    core.fire(name, occurrence="good", root=root)
    assert [r["occurrence"] for r in core.runs(name, root=root)] == ["good"]
    assert core.running(name, root=root) is None
    from whenthen import tools

    assert (
        tools.status(root=root, clock=clock)["jobs"]["total"] == 1
    )  # the health check itself survives


def test_a_damaged_heartbeat_reports_what_it_can(root):
    path = core.heartbeat_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f'{{"last_tick": "{core.iso(core.utcnow())}", "errors": "boom", "elsewhere": [1, "a"]}}'
    )
    beat = core.clock_heartbeat(root=root)
    assert beat["tick_errors"] == [] and beat["elsewhere"] == ["a"]
    path.write_text(
        f'{{"last_tick": "{core.iso(core.utcnow())}", "errors": [{{"job": "j", "error": "e"}}, 3]}}'
    )
    assert core.clock_heartbeat(root=root)["tick_errors"] == [
        {"job": "j", "error": "e"}
    ]


@pytest.mark.parametrize("stamp", ["garbage", "2026-12-07T00:00:00"])
def test_a_run_record_with_an_unreadable_start_is_skipped(root, clock, stamp):
    from whenthen import tools

    name = _job(root)
    folder = core.runs_dir(name, root)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "bad.json").write_text(
        f'{{"status": "ok", "occurrence": "x", "started_at": "{stamp}"}}'
    )
    assert core.runs(name, root=root) == []
    assert tools.status(root=root, clock=clock)["jobs"]["total"] == 1


@pytest.mark.parametrize("beat", ['{"last_tick": 5}', '{"last_tick": null}', "[1]"])
def test_a_heartbeat_that_is_not_one_reads_as_no_tick(root, beat):
    path = core.heartbeat_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(beat)
    assert core.clock_heartbeat(root=root)["last_tick"] is None


def test_tick_errors_of_the_wrong_shape_do_not_reach_status(root, clock):
    from whenthen import tools

    path = core.heartbeat_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f'{{"last_tick": "{core.iso(core.utcnow())}", "errors": [{{"job": ["a"], "error": "x"}}, {{"job": "j", "error": "boom"}}]}}'
    )
    assert core.clock_heartbeat(root=root)["tick_errors"] == [
        {"job": "j", "error": "boom"}
    ]
    assert any("boom" in p for p in tools.status(root=root, clock=clock)["problems"])


def test_a_damaged_retry_is_dropped_by_the_tick_and_the_job_runs_on(root, spawn_inline):
    name = _job(root)
    path = core.data_dir(root) / "state" / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"retry": "x", "last_key": "20261207T000000Z"}')
    done = core.tick(
        root=root, now=T0 + timedelta(hours=2, minutes=1), spawn=spawn_inline
    )
    assert not done["errors"], done
    assert done["fired"]
    assert "retry" not in core.state_store(root)[name]


def test_a_failure_while_ending_old_retries_is_recorded_not_left_started(
    root, monkeypatch
):
    name = _job(root)

    def boom(*a, **k):
        raise OSError("disk")

    monkeypatch.setattr(core, "_supersede_retries", boom)
    record = core.fire(name, occurrence="k", root=root)
    assert record["status"] == "error" and "disk" in record["detail"]
    assert core.runs(name, root=root)[0]["status"] == "error"


def test_a_run_file_removed_during_a_listing_does_not_stop_the_run(tmp_path):
    assert core._mtime(tmp_path / "gone.json") == 0.0


# ----- a damaged state file or claim (#79)


@pytest.mark.parametrize(
    "state",
    [
        {"last_key": 5, "claimed_at": "x"},
        {"last_key": "", "claimed_at": "x"},
        {"last_key": "k"},
    ],
)
def test_a_claim_that_names_no_run_counts_as_no_claim(root, state):
    name = _job(root)
    core.state_store(root)[name] = state
    job = core.get_job(name, root=root)
    assert core.unstarted(job, root=root, now=T0 + timedelta(days=1)) is None
    assert core.job_state(job, root=root, now=T0 + timedelta(minutes=1)) == "active"
    assert core.next_run(job, root=root, now=T0 + timedelta(minutes=1)) is not None


@pytest.mark.parametrize("claimed", ["garbage", 7, ["x"]])
def test_a_claim_of_unknown_age_is_started_again_not_lost(root, claimed):
    """A claimed run with no record, whose claim time is damaged, is respawned (#91)."""
    name = _job(root)
    core.state_store(root)[name] = {
        "last_key": "k1", "last_occurrence": T0.isoformat(), "claimed_at": claimed,
    }  # fmt: skip
    job = core.get_job(name, root=root)
    lost = core.unstarted(job, root=root, now=T0 + timedelta(minutes=1))
    assert lost and lost["occurrence"] == "k1"
    spawned = []
    core.tick(root=root, now=T0 + timedelta(minutes=5), spawn=lambda o, *, root: spawned.append(o))
    assert [o["key"] for o in spawned] == ["k1"]
    repaired = core.state_store(root)[name]
    assert triggers.instant(repaired["claimed_at"]) and repaired["respawns"] == 1
    # and not again at once: the claim is fresh now
    core.tick(root=root, now=T0 + timedelta(minutes=6), spawn=lambda o, *, root: spawned.append(o))
    assert len(spawned) == 1


@pytest.mark.parametrize(
    "state, word",
    [
        ({"last_occurrence": "garbage"}, "last_occurrence"),
        ({"fired": "two"}, "fired"),
        (["x"], "JSON object"),
    ],
)
def test_state_problem_names_what_is_wrong(root, state, word):
    name = _job(root)
    assert core.state_problem(name, root=root) is None
    core.state_store(root)[name] = state
    assert word in core.state_problem(name, root=root)
    assert core.state_problem("absent", root=root) is None


@pytest.mark.parametrize("claimed_at", ["garbage", ["x"], 3])
def test_an_unreadable_claim_time_is_not_a_damaged_state(root, claimed_at):
    """The tick reads it as no claim and runs the job (#90), so status must not say
    the job will not run, nor send the owner to remove the file and its count."""
    name = _job(root)
    core.state_store(root)[name] = {"fired": 1, "claimed_at": claimed_at}
    assert core.state_problem(name, root=root) is None


def test_status_names_a_damaged_state_file(root, clock):
    from whenthen import tools

    name = _job(root)
    core.state_store(root)[name] = {"last_occurrence": "garbage"}
    shown = tools.status(root=root, clock=clock)
    mine = [p for p in shown["problems"] if p.startswith(f"{name}:")]
    assert (
        len(mine) == 1
        and f"state/{name}.json" in mine[0]
        and "last_occurrence" in mine[0]
    )
    assert "--replace" not in mine[0] and "count" in mine[0]


def test_status_does_not_call_a_state_that_is_not_an_object_healthy(root, clock):
    from whenthen import tools

    name = _job(root)
    core.state_store(root)[name] = [
        "not",
        "a",
        "dict",
    ]  # the tick cannot read this either
    shown = tools.status(root=root, clock=clock)
    assert any(
        p.startswith(f"{name}:") and "JSON object" in p for p in shown["problems"]
    )


def test_a_claim_is_whole_or_absent(root, monkeypatch):
    record = {"status": "started", "occurrence": "a"}
    assert core._claim("j", "a", record, root=root) is True
    assert core._claim("j", "a", record, root=root) is False  # the dedupe
    folder = core.runs_dir("j", root)
    assert [p.name for p in folder.iterdir()] == ["a.json"]  # no temp file left

    # a crash while writing leaves no record behind, so the occurrence can still run
    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(core.json, "dumps", boom)
    with pytest.raises(OSError):
        core._claim("j", "b", record, root=root)
    assert not (folder / "b.json").exists()


def test_a_claim_falls_back_where_hard_links_are_refused(root, monkeypatch):
    def refused(*a, **k):
        raise OSError(errno.EPERM, "no links here")

    monkeypatch.setattr(os, "link", refused)
    record = {"status": "started", "occurrence": "a"}
    assert core._claim("j", "a", record, root=root) is True
    assert core._claim("j", "a", record, root=root) is False
    assert [p.name for p in core.runs_dir("j", root).iterdir()] == ["a.json"]


def test_a_failure_after_the_temp_file_leaves_nothing_and_no_empty_claim(
    root, monkeypatch
):
    import errno

    def full(*a, **k):
        raise OSError(errno.ENOSPC, "no space")

    monkeypatch.setattr(os, "link", full)
    with pytest.raises(OSError):
        core._claim("j", "a", {"status": "started", "occurrence": "a"}, root=root)
    assert list(core.runs_dir("j", root).iterdir()) == []  # no temp, no empty record


def test_a_write_that_fails_in_the_fallback_removes_the_empty_claim(root, monkeypatch):
    import builtins
    import errno

    def refused(*a, **k):
        raise OSError(errno.EPERM, "no links")

    real_open = builtins.open

    class Failing:
        def __init__(self, f):
            self.f = f

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.f.close()

        def write(self, text):
            raise OSError(errno.ENOSPC, "no space")

    def opening(path, mode="r", *a, **k):
        f = real_open(path, mode, *a, **k)
        return Failing(f) if mode == "x" and str(path).endswith("a.json") else f

    monkeypatch.setattr(os, "link", refused)
    monkeypatch.setattr(core, "open", opening, raising=False)
    with pytest.raises(OSError):
        core._claim("j", "a", {"status": "started", "occurrence": "a"}, root=root)
    assert not (core.runs_dir("j", root) / "a.json").exists()


@pytest.mark.parametrize("respawns", ["x", None, 2.5, True, [1]])
def test_a_damaged_respawn_count_does_not_stop_the_tick(root, respawns):
    name = _job(root)
    core.state_store(root)[name] = {
        "last_key": "k1", "last_occurrence": T0.isoformat(), "claimed_at": "garbage", "respawns": respawns,
    }  # fmt: skip
    spawned = []
    core.tick(root=root, now=T0 + timedelta(minutes=5), spawn=lambda o, *, root: spawned.append(o))
    assert [o["key"] for o in spawned] == ["k1"]
    assert core.state_store(root)[name]["respawns"] == 1
