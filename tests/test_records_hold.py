"""What a job's records and state must still say when something comes between two steps.

A clock that was ahead and is put right, a definition replaced while it runs, a stop during
a stop, a tick cut short, a pause: each used to lose a run, repeat one, or leave a record
that never ended.
"""

import os
import signal
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone

import pytest

from whenthen import alerts, core, store, triggers
from whenthen.store import file_lock

NOW = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
M = timedelta(minutes=1)
H = timedelta(hours=1)


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.delenv(core.FIRE_ENV, raising=False)
    monkeypatch.delenv("WHENTHEN_DATA_DIR", raising=False)
    return str(tmp_path / "data")


@pytest.fixture
def outcome(monkeypatch):
    """What each run ends with, in turn; the last one stands for all that follow."""
    left = [("ok", 0, "")]
    monkeypatch.setattr(
        core, "run_command", lambda *a, **k: left.pop(0) if len(left) > 1 else left[0]
    )
    return left


FAILED = ("failed", 1, "")


def put(root, *, when, now=NOW, replace=False, says="x", **policy):
    made = core.make_job(
        "j",
        trigger=triggers.build(now=now, **when),
        task=core.command_task(["/bin/echo", says]),
        now=now,
        **policy,
    )
    return core.put_job(made, replace=replace, root=root)


def tick(root, now, log=None, *, keep_runs=core.DFLT_KEEP_RUNS):
    """One tick whose runs happen in this process, at the tick's own time."""

    def spawn(o, *, root):
        out = core.fire(
            o["job"],
            occurrence=o["key"],
            scheduled_for=o["scheduled_for"],
            source="tick",
            attempt=o.get("attempt", 1),
            root=root,
            now=now,
            keep_runs=keep_runs,
        )
        if log is not None:
            log.append((o["key"], o.get("attempt", 1), out["status"]))

    return core.tick(root=root, now=now, spawn=spawn)


def ran(log):
    return [key for key, _, status in log if status == "ok"]


def newest(root):
    return core.runs("j", root=root)[0]


# A stop while a task is being stopped ------------------------------------------------------

STUBBORN = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print(1, flush=True); time.sleep(60)"


@pytest.mark.parametrize("sent", [signal.SIGTERM, signal.SIGINT])
def test_a_second_stop_waits_until_the_task_is_gone(sent):
    # a suite started in the background of a shell ignores Ctrl-C: here it does not
    before = signal.signal(signal.SIGINT, signal.default_int_handler)
    task = subprocess.Popen(
        [sys.executable, "-c", STUBBORN], stdout=subprocess.PIPE, start_new_session=True
    )
    task.stdout.readline()  # it ignores the first request from here on
    timer = threading.Timer(0.3, os.kill, (os.getpid(), sent))
    timer.start()
    try:
        with pytest.raises((core._Stopped, KeyboardInterrupt)), core._stoppable():
            core._stop(task, patience_s=1.0)
        assert task.returncode == -signal.SIGKILL
    finally:
        timer.cancel()
        signal.signal(signal.SIGINT, before)
        task.stdout.close()
        if task.poll() is None:
            task.kill()
            task.wait()


def test_whatever_goes_wrong_beside_the_task_it_is_not_left_behind(
    tmp_path, monkeypatch
):
    class Broken(Exception):
        pass

    made = []

    class Popen(subprocess.Popen):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            made.append(self)
            self.broke = False

        def wait(self, timeout=None):
            if not self.broke:
                self.broke = True
                raise Broken
            return super().wait(timeout)

    monkeypatch.setattr(core.subprocess, "Popen", Popen)
    sleeps = core.command_task(["sleep", "60"])
    with pytest.raises(Broken):
        core.run_command(sleeps, {}, tmp_path / "log", None)
    assert made[0].poll() is not None


def test_a_stop_just_after_the_end_was_recorded_leaves_it(root, monkeypatch, outcome):
    put(root, when={"every": "1h"})
    real = core._write_record

    def then_stopped(name, key, record, **kw):
        real(name, key, record, **kw)
        if record.get("status") == "ok":
            os.kill(os.getpid(), signal.SIGTERM)

    monkeypatch.setattr(core, "_write_record", then_stopped)
    assert core.fire("j", occurrence="k1", root=root)["status"] == "ok"
    assert newest(root)["status"] == "ok"


def test_a_stop_while_a_retry_is_recorded_still_ends_it(root, monkeypatch, outcome):
    outcome[:] = [FAILED]
    put(root, when={"every": "1h"}, retry=1)
    real = core._write_record

    def then_stopped(name, key, record, **kw):
        real(name, key, record, **kw)
        if record.get("status") == "retrying":
            os.kill(os.getpid(), signal.SIGTERM)

    monkeypatch.setattr(core, "_write_record", then_stopped)
    assert core.fire("j", occurrence="k1", root=root)["status"] == "interrupted"
    assert "retry" not in (core.state_store(root).get("j") or {})


# A definition replaced or removed while it runs ---------------------------------------------


@pytest.mark.parametrize("how", ["replaced", "removed", "removed and added"])
def test_a_retry_is_not_kept_for_another_definition(root, monkeypatch, how):
    put(root, when={"every": "1h"}, retry=2, retry_after_s=60)

    def task(*a, **k):  # within the same second: `created_at` alone tells nothing apart
        if how != "replaced":
            core.remove_job("j", root=root)
        if how != "removed":
            put(root, when={"in_": "10d"}, replace=how == "replaced", says="new")
        return FAILED

    monkeypatch.setattr(core, "run_command", task)
    out = core.fire("j", occurrence="old", root=root, now=NOW)
    assert out["status"] == "failed" and "replaced or removed" in out["detail"]
    started = []
    core.tick(root=root, now=NOW + 5 * M, spawn=lambda o, *, root: started.append(o))
    assert not started


def test_a_pause_while_it_runs_keeps_its_retry(root, monkeypatch):
    put(root, when={"every": "1h"}, retry=1)

    def task(*a, **k):
        core.set_paused("j", True, root=root)
        return FAILED

    monkeypatch.setattr(core, "run_command", task)
    assert core.fire("j", occurrence="k", root=root, now=NOW)["status"] == "retrying"


def test_a_retry_started_just_before_a_replacement_does_not_run(root, outcome):
    outcome[:] = [FAILED, ("ok", 0, "")]
    put(root, when={"every": "1h"}, retry=1, retry_after_s=60)
    core.fire("j", occurrence="k", root=root, now=NOW)
    put(root, when={"in_": "10d"}, now=NOW + M, replace=True, says="new")
    core.fire("j", occurrence="k", attempt=2, source="tick", root=root, now=NOW + M)
    (record,) = core.runs("j", root=root)
    assert record["status"] == "failed" and "replaced" in record["detail"]


@pytest.mark.parametrize("paused", [True, False])
@pytest.mark.parametrize("how", ["replaced", "removed"])
def test_a_pause_does_not_undo_what_was_written_meanwhile(
    root, monkeypatch, paused, how
):
    put(root, when={"every": "1h"})
    real = core.get_job

    def then_changed(name, *, root=None):
        found = real(name, root=root)
        monkeypatch.setattr(core, "get_job", real)
        if how == "replaced":
            put(root, when={"every": "2h"}, replace=True, says="new")
        else:
            core.remove_job("j", root=root)
        return found

    monkeypatch.setattr(core, "get_job", then_changed)
    if how == "removed":
        with pytest.raises(core.JobError, match="no job named"):
            core.set_paused("j", paused, root=root, now=NOW)
        assert "j" not in core.jobs_store(root)
    else:
        core.set_paused("j", paused, root=root, now=NOW)
        assert core.jobs_store(root)["j"]["task"]["argv"][-1] == "new"


# A clock that was ahead ---------------------------------------------------------------------


def test_catch_up_does_not_run_the_history_again(root, outcome):
    put(root, when={"every": "10m"}, catch_up="all")
    log = []
    for i in range(1, 41):  # 40 occurrences, of which 10 records are kept
        tick(root, NOW + i * 10 * M, log, keep_runs=10)
    end = NOW + 400 * M
    tick(root, end + 10 * M, log, keep_runs=10)  # ten minutes fast, once
    for i in range(1, 61):
        tick(root, end + i * M, log, keep_runs=10)
    assert len(ran(log)) == len(set(ran(log))) == 46


def test_an_until_still_ahead_does_not_end_the_job(root, outcome):
    put(root, when={"every": "1h"}, until=(NOW + 30 * 24 * H).isoformat())
    log = []
    for at in (H, 400 * 24 * H, 400 * 24 * H + M):
        tick(root, NOW + at, log)
    assert core.state_store(root)["j"]["ended"]
    before = len(ran(log))
    for h in range(2, 8):
        tick(root, NOW + h * H, log)
    assert len(ran(log)) == before + 6


def test_missed_is_not_written_over_a_run_that_was_ok(root, outcome):
    put(root, when={"every": "1h"}, misfire_grace_s=300)
    tick(root, NOW + H)
    key = newest(root)["occurrence"]
    tick(root, NOW + 3 * H)
    tick(root, NOW + H + 20 * M)
    said = {r["occurrence"]: r["status"] for r in core.runs("j", root=root)}
    assert said[key] == "ok"


def test_the_count_is_not_spent_on_what_already_ran(root, outcome):
    put(root, when={"every": "1h"}, count=5)
    log = []
    for at in (H, 2 * H, 3 * H, 2.5 * H, *(h * H + M for h in range(3, 12))):
        tick(root, NOW + at, log)
    assert len(ran(log)) == 5


def test_a_retry_claimed_ahead_is_started_again(root, outcome):
    outcome[:] = [FAILED]
    put(root, when={"every": "30d"}, retry=1, retry_after_s=60)
    core.fire("j", occurrence="k", root=root, now=NOW)
    started = []
    for at in (20 * 24 * H, 5 * M):  # its first start never comes up
        core.tick(root=root, now=NOW + at, spawn=lambda o, *, root: started.append(o))
    assert [o["attempt"] for o in started] == [2, 2]


def test_a_report_tried_ahead_is_tried_again(root, outcome):
    outcome[:] = [FAILED]
    put(root, when={"every": "1h"}, on_failure_streak=1)
    alerts.set_on_failure(core.command_task(["/bin/false"]), root=root)
    core.fire("j", root=root, now=NOW)
    assert alerts.watch("j", root=root, now=NOW)
    assert alerts.claim_due(root=root, now=NOW + 30 * 24 * H) == ["j"]
    assert alerts.claim_due(root=root, now=NOW + M) == ["j"]
    assert alerts.claim_due(root=root, now=NOW + M) == []  # and not twice at once


# A retry that waits or runs -----------------------------------------------------------------


@pytest.mark.parametrize("overlap", ["replace", "allow", "skip"])
def test_a_retry_that_hangs_holds_up_only_a_job_that_skips(root, outcome, overlap):
    outcome[:] = [FAILED]
    put(root, when={"every": "1h"}, overlap=overlap, retry=1, retry_after_s=60)
    tick(root, NOW + H)
    first = newest(root)
    hangs = {**first, "status": "started", "pid": os.getpid()}
    hangs["machine"] = core.this_machine()
    core._write_record("j", first["occurrence"], hangs, root=root)
    started = []
    with file_lock(core.run_lock_path(root, "j", first["occurrence"])):
        for m in (62, 65, 121, 125, 181):
            core.tick(
                root=root,
                now=NOW + m * M,
                spawn=lambda o, *, root: started.append(o.get("attempt", 1)),
            )
    assert (1 in started) is (overlap != "skip")
    assert overlap == "skip" or 2 not in started


def test_an_attempt_that_ran_is_not_run_again_by_a_late_start(root, outcome):
    outcome[:] = [FAILED]
    put(root, when={"in_": "5m"}, retry=2, retry_after_s=600)
    core.fire("j", occurrence="k", root=root, now=NOW)
    for attempt, status in ((2, "retrying"), (2, "duplicate"), (3, "failed")):
        out = core.fire("j", occurrence="k", attempt=attempt, root=root, now=NOW)
        assert out["status"] == status
    assert [a["attempt"] for a in newest(root)["attempts"]] == [1, 2, 3]


def test_the_retry_of_the_last_occurrence_before_until_runs(root, outcome):
    outcome[:] = [FAILED]
    until = (NOW + 7 * M).isoformat()
    put(root, when={"every": "5m"}, retry=2, retry_after_s=600, until=until)
    log = []
    for m in range(1, 60):
        tick(root, NOW + m * M, log)
    assert [attempt for _, attempt, _ in log] == [1, 2, 3]
    assert newest(root)["status"] == "failed"


def test_a_missed_occurrence_keeps_the_retry_that_waits(root, outcome):
    outcome[:] = [FAILED]
    put(root, when={"every": "30m"}, retry=1, retry_after_s=3000, misfire_grace_s=300)
    log = []
    for m in (30, 70, 81):  # fails; asleep over 11:00; its retry is due at 11:20
        tick(root, NOW + m * M, log)
    assert [attempt for _, attempt, _ in log] == [1, 2]


@pytest.mark.parametrize("resumed, runs", [(5, True), (15, False)])
def test_a_resume_keeps_a_retry_still_ahead_and_ends_one_that_passed(
    root, outcome, resumed, runs
):
    outcome[:] = [FAILED]
    put(root, when={"every": "7d"}, retry=1, retry_after_s=600)
    core.fire("j", occurrence="k", root=root, now=NOW)
    core.set_paused("j", True, root=root)
    core.set_paused("j", False, root=root, now=NOW + resumed * M)
    log = []
    tick(root, NOW + 16 * M, log)
    assert [attempt for _, attempt, _ in log] == ([2] if runs else [])
    assert newest(root)["status"] == "failed"
    assert ("paused" in newest(root)["detail"]) is not runs


@pytest.mark.parametrize("when", [{"in_": "5m"}, {"on_event": "e.v"}])
def test_a_resume_runs_the_retry_of_what_happens_once(root, outcome, when):
    """That run is all there is of the occurrence: nothing after it makes up for it."""
    outcome[:] = [FAILED, ("ok", 0, "")]
    put(root, when=when, retry=1, retry_after_s=600)
    core.fire("j", occurrence="e1", source="tick", root=root, now=NOW)
    core.set_paused("j", True, root=root)
    core.set_paused("j", False, root=root, now=NOW + 30 * M)
    log = []
    tick(root, NOW + 31 * M, log)
    assert log[0] == ("e1", 2, "ok")


@pytest.mark.parametrize("waited, runs", [(1, True), (3, False)])
def test_a_quick_pause_does_not_end_a_retry_that_is_starting(
    root, outcome, waited, runs
):
    outcome[:] = [FAILED, ("ok", 0, "")]
    put(root, when={"every": "7d"}, retry=1, retry_after_s=60)
    core.fire("j", occurrence="k", root=root, now=NOW)
    started = []
    core.tick(
        root=root, now=NOW + 2 * M, spawn=lambda o, *, root: started.append(o["key"])
    )
    assert started == ["k"]
    core.set_paused("j", True, root=root)
    core.set_paused("j", False, root=root, now=NOW + (2 + waited) * M)
    core.fire("j", occurrence="k", attempt=2, source="tick", root=root, now=NOW + 5 * M)
    assert newest(root)["status"] == ("ok" if runs else "failed")


@pytest.mark.parametrize("grace, first", [(None, ("1020", 1)), (30, ("1010", 2))])
def test_a_retry_due_with_the_next_occurrence_is_not_started_to_be_replaced(
    root, outcome, grace, first
):
    outcome[:] = [FAILED]
    put(
        root,
        when={"every": "10m"},
        overlap="replace",
        retry=1,
        retry_after_s=600,
        misfire_grace_s=grace,
    )
    tick(root, NOW + 10 * M)
    started = []
    core.tick(
        root=root,
        now=NOW + 21 * M,
        spawn=lambda o, *, root: started.append((o["key"][9:13], o.get("attempt", 1))),
    )
    assert started == [first]


def test_replace_with_catch_up_all_makes_every_retry_of_a_backlog(root, outcome):
    """Another missed occurrence is due at every tick, and each of them counts."""
    outcome[:] = [FAILED, ("ok", 0, "")] * 4
    policy = {"overlap": "replace", "catch_up": "all", "retry": 1, "retry_after_s": 30}
    put(root, when={"every": "10m"}, **policy)
    log = []
    for i in range(40, 49):
        tick(root, NOW + i * M, log)
    assert [key[9:13] for key in ran(log)] == ["1010", "1020", "1030", "1040"]


@pytest.mark.parametrize("last", [{"count": 1}, {"until": core.iso(NOW + 15 * M)}])
def test_the_last_retry_under_replace_waits_for_no_occurrence(root, outcome, last):
    """The job is over: the occurrence that would come next is never claimed."""
    outcome[:] = [FAILED, ("ok", 0, "")]
    policy = {"overlap": "replace", "retry": 1, "retry_after_s": 600, **last}
    put(root, when={"every": "10m"}, **policy)
    log = []
    # the first tick past `until` ends the job, the next one retries
    for at in (10, 21, 22):
        tick(root, NOW + at * M, log)
    assert [(key[9:13], n, status) for key, n, status in log][1:] == [("1010", 2, "ok")]


def test_a_trigger_that_cannot_be_read_here_keeps_no_retry_back(
    root, outcome, monkeypatch
):
    outcome[:] = [FAILED, ("ok", 0, "")]
    put(root, when={"every": "10m"}, overlap="replace", retry=1, retry_after_s=60)
    log = []
    tick(root, NOW + 10 * M, log)

    def unreadable(*args, **kwargs):
        raise triggers.TriggerError("unknown time zone")

    monkeypatch.setattr(triggers, "due", unreadable)
    tick(root, NOW + 12 * M, log)
    assert [(n, status) for _, n, status in log] == [(1, "retrying"), (2, "ok")]


@pytest.mark.parametrize("overlap, next_one", [("allow", ["e2"]), ("skip", [])])
def test_an_event_started_by_hand_holds_the_queue_only_where_it_may_find_it_busy(
    root, outcome, overlap, next_one
):
    put(root, when={"on_event": "e.v"}, overlap=overlap)

    def fails(o, *, root):
        raise OSError("no fork")

    for event in ("e1", "e2"):
        core.emit("e.v", id=event, root=root, now=NOW, spawn=fails)
    mine = {"job": "j", "occurrence": "e1", "status": "started", "pid": os.getpid()}
    mine["machine"] = core.this_machine()
    core._write_record("j", "e1", mine, root=root)
    log = []
    with file_lock(core.run_lock_path(root, "j", "e1")):
        for i in range(1, 5):
            tick(root, NOW + i * M, log)
    assert ran(log) == next_one


def test_an_event_someone_else_starts_now_stays_queued(root, outcome):
    """That start may find the job busy and take its record back: the event must be left."""
    put(root, when={"on_event": "e.v"})

    def fails(o, *, root):
        raise OSError("no fork")

    core.emit("e.v", id="e1", root=root, now=NOW, spawn=fails)
    mine = {
        "job": "j",
        "occurrence": "e1",
        "status": "started",
        "pid": os.getpid(),
        "machine": core.this_machine(),
    }
    core._write_record("j", "e1", mine, root=root)
    log = []
    with file_lock(core.run_lock_path(root, "j", "e1")):
        tick(root, NOW + M, log)
    assert log == []
    core._record_path("j", "e1", root).rename(os.path.join(root, "taken-back"))
    tick(root, NOW + 2 * M, log)
    assert log == [("e1", 1, "ok")]


def test_a_resume_of_a_job_that_was_not_paused_keeps_a_retry_that_is_due(root, outcome):
    outcome[:] = [FAILED]
    put(root, when={"every": "7d"}, retry=1, retry_after_s=600)
    core.fire("j", occurrence="k", root=root, now=NOW)
    core.set_paused("j", False, root=root, now=NOW + 15 * M)
    log = []
    tick(root, NOW + 16 * M, log)
    assert [attempt for _, attempt, _ in log] == [2]


# A tick cut short, a job that is busy --------------------------------------------------------


class Killed(BaseException):
    """The tick's process is gone."""


@pytest.mark.parametrize("write", [1, 2, 3])
def test_a_tick_cut_short_in_its_claim_keeps_the_count(
    root, monkeypatch, outcome, write
):
    put(root, when={"every": "1h"}, count=3)
    log, real, writes = [], store.write_atomic, []
    tick(root, NOW + H, log)
    tick(root, NOW + 2 * H, log)

    def cut(path, text, **k):
        if path.parent.name == "state":
            writes.append(1)
            if len(writes) == write:
                raise Killed
        return real(path, text, **k)

    monkeypatch.setattr(store, "write_atomic", cut)
    try:
        tick(root, NOW + 3 * H, log)
    except Killed:
        pass
    monkeypatch.setattr(store, "write_atomic", real)
    for h in range(4, 10):
        tick(root, NOW + h * H + M, log)
        tick(root, NOW + h * H + 10 * M, log)
    assert len(ran(log)) <= 3 and core.state_store(root)["j"]["fired"] == 3


def test_what_came_too_late_does_not_run_when_its_record_fails(root, monkeypatch):
    put(root, when={"in_": "1h"}, misfire_grace_s=300)
    real, started = core._write_record, []

    def full(*a, **k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(core, "_write_record", full)
    for m in range(6):
        if m == 1:
            monkeypatch.setattr(core, "_write_record", real)
        core.tick(
            root=root,
            now=NOW + 5 * H + m * M,
            spawn=lambda o, *, root: started.append(o),
        )
    assert not started and newest(root)["status"] == "missed"


def test_a_one_off_that_found_the_job_busy_runs_once_it_is_free(
    root, monkeypatch, outcome
):
    put(root, when={"in_": "10m"})
    log, at, real = [], NOW + 10 * M, core.running
    by_hand = {"job": "j", "occurrence": "manual-x", "started_at": core.iso(at)}
    going = core._attempt_part(core.get_job("j", root=root))
    with (
        file_lock(core.run_lock_path(root, "j", "manual-x")),
        file_lock(core.lock_path(root, "job.j")),
    ):
        # a run by hand begins between the claim and the start of the one-off
        monkeypatch.setattr(core, "running", lambda *a, **k: None)
        tick(root, at, log)
        monkeypatch.setattr(core, "running", real)
        core._write_record("j", "manual-x", {**by_hand, **going}, root=root)
        for m in range(1, 15):
            tick(root, at + m * M, log)
    core._write_record("j", "manual-x", {**by_hand, "status": "ok"}, root=root)
    for m in range(15, 30):
        tick(root, at + m * M, log)
    assert len(ran(log)) == 1
