"""What a job's records and state must still say when something comes between two steps.

A clock that was ahead and is put right, a definition replaced while it runs, a stop during
a stop, a tick cut short, a pause: each used to lose a run, repeat one, or leave a record
that never ended.
"""

import contextlib
import json
import os
import signal
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone

import pytest

from whenthen import alerts, core, store, tools, triggers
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
NESTED = "[" * 200_000  # more than the reader of JSON goes down


class NoClock:
    """A machine with no scheduler: nothing real is asked."""

    def status(self, *a, **k):
        return {"installed": False}


def put(root, *, when, name="j", now=NOW, replace=False, says="x", **policy):
    made = core.make_job(
        name,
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


# Records that said ``retrying`` for good, and the other rare moments of #152 ----------------

RETRY = {"retry": 1, "retry_after_s": 600}


def never_starts(o, *, root):
    """A detached start that never comes up."""


def statuses(root):
    return [r["status"] for r in core.runs("j", root=root)]


def test_a_retry_dropped_for_a_run_that_found_the_job_paused_does_not_stay_retrying(
    root, outcome
):
    outcome[:] = [FAILED]
    put(root, when={"every": "10m"}, until=core.iso(NOW + 25 * M), **{**RETRY, "retry_after_s": 1500})
    tick(root, NOW + 10 * M)
    claimed = []
    core.tick(root=root, now=NOW + 20 * M, spawn=lambda o, *, root: claimed.append(o))
    core.set_paused("j", True, root=root)
    late = core.fire("j", occurrence=claimed[0]["key"], source="tick", root=root)
    assert late["status"] == "paused" and statuses(root) == ["retrying"]
    tick(root, NOW + 21 * M)
    assert statuses(root) == ["retrying"], "its start is recent: it may yet come up"
    tick(root, NOW + 30 * M)
    assert statuses(root) == ["failed"]
    assert "nothing was left to start its retry" in newest(root)["detail"]


@pytest.mark.parametrize("again", ["replaced", "removed and added"])
def test_a_retry_of_a_job_defined_again_does_not_stay_retrying(root, outcome, again):
    outcome[:] = [FAILED]
    put(root, when={"every": "1h"}, **RETRY)
    tick(root, NOW + H)
    if again != "replaced":
        core.remove_job("j", root=root)
    put(root, when={"every": "1h"}, now=NOW + H + M, replace=again == "replaced")
    log = []
    tick(root, NOW + H + 11 * M, log)
    assert (statuses(root), log) == (["failed"], [])


def test_what_a_run_killed_while_it_ended_older_retries_left_is_ended(root, outcome):
    """A one-off, so that no later occurrence ends it. The retry that waits is left alone."""
    outcome[:] = [FAILED]
    put(root, when={"in_": "5m"}, retry=1, retry_after_s=3600)
    tick(root, NOW + 6 * M)
    other = {**newest(root), "occurrence": "older"}
    core._write_record("j", "older", other, root=root)
    tick(root, NOW + 16 * M)
    found = {r["occurrence"]: r["status"] for r in core.runs("j", root=root)}
    assert found.pop("older") == "failed" and list(found.values()) == ["retrying"]


def _looks(monkeypatch):
    looked = []
    real = core._end_retrying
    monkeypatch.setattr(
        core, "_end_retrying", lambda name, **k: (looked.append(name), real(name, **k))
    )
    return looked


def test_lost_retries_are_looked_for_now_and_then_by_each_machine(root, monkeypatch):
    put(root, when={"every": "1d"})
    looked = _looks(monkeypatch)
    for minute in range(12):
        tick(root, NOW + minute * M)
    assert looked == ["j", "j"]
    put(root, when={"every": "1d"}, name="other")
    monkeypatch.setattr(core, "this_machine", lambda: "elsewhere")
    monkeypatch.setattr(core, "belongs_here", lambda job: job["name"] == "other")
    tick(root, NOW + 12 * M)
    assert looked == ["j", "j", "other"], "what one machine looked at says nothing for another"
    monkeypatch.undo()
    looked = _looks(monkeypatch)
    tick(root, NOW - 30 * M)  # the clock was put back
    assert looked == ["j", "other"]


def test_a_job_found_locked_holds_up_no_other_and_is_looked_at_next_time(root, monkeypatch):
    put(root, when={"every": "1d"})
    put(root, when={"every": "1d"}, name="other")
    looked = _looks(monkeypatch)
    real, held = core.job_state_lock, ["j"]

    @contextlib.contextmanager
    def lock(name, **kwargs):
        if name in held and sys._getframe(2).f_code.co_name == "end_lost_retries":
            raise core.StateLockTimeout("held")
        with real(name, **kwargs) as got:
            yield got

    monkeypatch.setattr(core, "job_state_lock", lock)
    tick(root, NOW)
    held.clear()
    for minute in range(1, 11):
        tick(root, NOW + minute * M)
    assert looked == ["other", "j", "other"]


@pytest.mark.parametrize("odd", ["a name", "a lock", "a definition", "a folder"])
def test_one_odd_file_stops_no_tick_and_no_other_job(root, outcome, odd):
    outcome[:] = [FAILED]
    put(root, when={"in_": "5m"}, **RETRY)
    put(root, when={"every": "1d"}, name="a-first")
    tick(root, NOW + 6 * M)
    kept = store.data_dir(root)
    core._write_record("j", "older", {**newest(root), "occurrence": "older"}, root=root)
    core._write_record("a-first", "older", {**newest(root), "job": "a-first", "occurrence": "older"}, root=root)
    if odd == "a name":
        (kept / "jobs" / "good copy.json").write_text((kept / "jobs" / "j.json").read_text())
    elif odd == "a lock":
        made = core._state_lock_path("a-first", root)
        made.unlink(missing_ok=True)
        made.mkdir()
    elif odd == "a definition":
        (kept / "jobs" / "a-first.json").chmod(0)
    else:
        core.runs_dir("a-first", root).chmod(0o500)
    try:
        for minute in (20, 21, 40):
            result = core.tick(root=root, now=NOW + minute * M, spawn=never_starts)
            said = {e["job"] for e in result["errors"]}  # its records are looked at now and then
            assert len(said) == (0 if odd == "a folder" and minute == 21 else 1), said
            assert core.clock_heartbeat(root=root, now=NOW + minute * M)["stale"] is False
        assert tools.status(root=root, clock=NoClock())["ok"] is False
    finally:
        core.runs_dir("a-first", root).chmod(0o700)
        (kept / "jobs" / "a-first.json").chmod(0o600)
    found = {r["occurrence"]: r["status"] for r in core.runs("j", root=root)}
    assert found["older"] == "failed"


@pytest.mark.parametrize("when", [{"on_event": "e.v"}, {"every": "1d"}])
def test_a_retry_stored_while_the_clock_was_ahead_waits_its_delay_from_now(
    root, outcome, when
):
    outcome[:] = [FAILED, ("ok", 0, "")]
    put(root, when=when, retry=1, retry_after_s=600)
    ahead = NOW + 30 * 24 * H
    if "on_event" in when:
        core.emit("e.v", id="e1", root=root, now=ahead, spawn=never_starts)
        core.state_store(root)["j"] = {}
        core.fire("j", occurrence="e1", source="tick", root=root, now=ahead)
    else:
        tick(root, ahead)
    assert statuses(root) == ["retrying"]
    log = []
    for minute in (0, 1, 9):
        tick(root, NOW + minute * M, log)
    assert [n for _, n, _ in log if n > 1] == []
    tick(root, NOW + 10 * M, log)
    assert [(n, status) for _, n, status in log if n > 1] == [(2, "ok")]


def test_a_retry_waits_its_delay_through_a_small_correction(root, outcome):
    outcome[:] = [FAILED, ("ok", 0, "")]
    put(root, when={"every": "1h"}, retry=1, retry_after_s=600)
    log = []
    tick(root, NOW + H, log)
    for at in (-M, 5 * M, 9 * M):  # put back by a minute, then on
        tick(root, NOW + H + at, log)
    assert [n for _, n, _ in log] == [1]
    tick(root, NOW + H + 11 * M, log)
    assert [n for _, n, _ in log] == [1, 2]


def test_an_occurrence_claimed_for_another_definition_does_not_run_the_new_task(
    root, outcome, capsys
):
    put(root, when={"every": "10m"}, says="old")
    claimed = []
    core.tick(root=root, now=NOW + 10 * M, spawn=lambda o, *, root: claimed.append(o))
    put(root, when={"every": "10m"}, says="new", now=NOW + 11 * M, replace=True, count=1)
    (o,) = claimed
    late = core.fire("j", occurrence=o["key"], source="tick", defined_at=o["defined_at"], root=root)
    assert "was not made: the job was replaced" in capsys.readouterr().err
    assert (late["status"], late["recorded"], statuses(root)) == ("replaced", False, [])
    log = []
    tick(root, NOW + 21 * M, log)
    assert [status for _, _, status in log] == ["ok"]


def test_the_definition_reaches_the_process_that_runs_it(root, monkeypatch):
    put(root, when={"every": "10m"})
    argv = []
    monkeypatch.setattr(core, "spawn_detached", lambda words, *, root: argv.extend(words))
    core.tick(root=root, now=NOW + 10 * M)
    at = argv.index("--defined-at")
    assert argv[at + 1] == core.get_job("j", root=root)["created_at"]


def test_a_stop_while_the_task_is_being_started_leaves_no_task(tmp_path, monkeypatch):
    made = []

    class Popen(subprocess.Popen):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            made.append(self)
            os.kill(os.getpid(), signal.SIGTERM)
            core.time.sleep(0.05)  # it is handled in here, with the task already there

    monkeypatch.setattr(core.subprocess, "Popen", Popen)
    sleeps = core.command_task(["sleep", "60"])
    try:
        with core._stoppable():
            status, _, _ = core.run_command(sleeps, {}, tmp_path / "log", None)
        assert status == "interrupted" and made[0].poll() is not None
    finally:
        if made[0].poll() is None:
            made[0].kill()
            made[0].wait()


def _by_hand(root, key):
    record = {"job": "j", "occurrence": key, "status": "started", "pid": os.getpid()}
    core._write_record("j", key, {**record, "machine": core.this_machine()}, root=root)


def test_an_event_started_by_hand_holds_the_queue_until_it_has_the_job(root, outcome):
    """Under ``replace``: from there on the next event replaces it, however long it runs."""
    put(root, when={"on_event": "e.v"}, overlap="replace")

    def fails(o, *, root):
        raise OSError("no fork")

    for event in ("e1", "e2"):
        core.emit("e.v", id=event, root=root, now=NOW, spawn=fails)
    _by_hand(root, "e1")
    started = []

    def starts(o, *, root):
        started.append(o["key"])

    with file_lock(core.run_lock_path(root, "j", "e1")):
        core.tick(root=root, now=NOW + M, spawn=starts)
        core.tick(root=root, now=NOW + 2 * M, spawn=starts)
        assert started == []
        with file_lock(store.lock_path(root, "job.j")):
            core.tick(root=root, now=NOW + 3 * M, spawn=starts)
            core.tick(root=root, now=NOW + 4 * M, spawn=starts)
    assert started == ["e2"]


def test_an_event_whose_run_by_hand_took_its_record_back_is_started_again(root, outcome):
    """Something else held the job's lock after all: the event is not lost."""
    put(root, when={"on_event": "e.v"}, overlap="replace")

    def fails(o, *, root):
        raise OSError("no fork")

    core.emit("e.v", id="e1", root=root, now=NOW, spawn=fails)
    _by_hand(root, "e1")
    with (
        file_lock(core.run_lock_path(root, "j", "e1")),
        file_lock(store.lock_path(root, "job.j")),
    ):
        tick(root, NOW + M)
    core._record_path("j", "e1", root).unlink()
    log = []
    tick(root, NOW + 5 * M, log)
    assert log == [("e1", 1, "ok")]


def test_a_retry_runs_after_the_until_that_ended_the_job(root, outcome):
    outcome[:] = [FAILED, ("ok", 0, "")]
    policy = {"until": core.iso(NOW + 15 * M), "retry": 1, "retry_after_s": 1500}
    put(root, when={"every": "10m"}, overlap="replace", **policy)
    log = []
    for at in (10, 21, 36, 37, 60, 90):
        tick(root, NOW + at * M, log)
        if at == 36:
            assert [(n, status) for _, n, status in log] == [(1, "retrying"), (2, "ok")]
    assert len(log) == 2


@pytest.mark.parametrize(
    "damage", [{"last_occurrence": "soon"}, {"trigger": {"kind": "every"}}, {"until": "x"}, {"count": "x"}]
)  # fmt: skip
def test_a_damaged_job_keeps_no_retry_back_and_status_says_so(root, outcome, damage):
    from tests.conftest import FakeClock
    from whenthen import tools

    outcome[:] = [FAILED, ("ok", 0, "")]
    put(root, when={"every": "10m"}, overlap="replace", retry=1, retry_after_s=60)
    log = []
    tick(root, NOW + 10 * M, log)
    jobs, states = core.jobs_store(root), core.state_store(root)
    if "last_occurrence" in damage:
        states["j"] = {**states["j"], **damage}
    elif "trigger" in damage:
        jobs["j"] = {**jobs["j"], **damage}
    else:
        jobs["j"] = {**jobs["j"], "policy": {**jobs["j"]["policy"], **damage}}

    def said():
        return [p for p in tools.status(root=root, clock=FakeClock())["problems"] if "will not run" in p]

    assert "except for the one that waits already" in said()[0]
    tick(root, NOW + 12 * M, log)
    assert [(n, status) for _, n, status in log] == [(1, "retrying"), (2, "ok")]
    assert "except" not in said()[0]


def test_a_retry_lost_with_its_state_file_does_not_stay_retrying(root, outcome):
    """``status`` says to remove a damaged one: nothing says that something changed."""
    outcome[:] = [FAILED]
    put(root, when={"on_event": "e.v"}, retry=1, retry_after_s=3600)
    core.fire("j", occurrence="e1", source="tick", root=root, now=NOW)
    tick(root, NOW + 6 * M)
    path = store.data_dir(root) / "state" / "j.json"
    path.write_text("{")
    tick(root, NOW + 20 * M)
    assert statuses(root) == ["retrying"], "a damaged state cannot say that it holds none"
    path.unlink()
    tick(root, NOW + 31 * M)
    assert "retrying" not in statuses(root)


def test_what_is_not_started_again_is_not_said_to_wait(root, outcome, monkeypatch):
    outcome[:] = [FAILED]
    put(root, when={"every": "10m"}, retry=1, retry_after_s=60)
    tick(root, NOW + 10 * M)
    assert core.still_waits("j", root=root)
    monkeypatch.setattr(core, "belongs_here", lambda job: False)
    assert not core.still_waits("j", root=root)
    monkeypatch.undo()
    state = core.state_store(root)["j"]
    given_up = {**state["retry"], "respawns": core.MAX_RESPAWNS}
    core.state_store(root)["j"] = {**state, "retry": given_up}
    assert not core.still_waits("j", root=root)


def test_a_time_no_clock_can_say_in_the_heartbeat_does_not_stop_it(root):
    put(root, when={"every": "1d"})
    tick(root, NOW)
    found = json.loads(core.heartbeat_path(root).read_text())
    found["lost_retries"]["other"] = "0001-01-01T00:00:00+14:00"
    core.heartbeat_path(root).write_text(json.dumps(found))
    tick(root, NOW + M)
    assert core.clock_heartbeat(root=root, now=NOW + M)["stale"] is False


def test_a_retry_brought_back_is_moved_once_and_its_record_says_when(root, outcome):
    outcome[:] = [FAILED]
    put(root, when={"on_event": "e.v"}, **RETRY)
    core.fire("j", occurrence="e1", source="tick", root=root, now=NOW + 24 * H)
    for minute in (0, 1, 5):
        tick(root, NOW + minute * M)
        due = core.state_store(root)["j"]["retry"]["at"]
        assert due == newest(root)["retry_at"] == core.iso(NOW + 10 * M)


def test_a_retry_moved_while_its_run_ends_is_still_its_own(root, outcome, monkeypatch):
    outcome[:] = [FAILED]
    put(root, when={"on_event": "e.v"}, **RETRY)
    real = core._set_retry

    def then_a_tick(name, retry, *, root):
        real(name, retry, root=root)
        if retry:
            monkeypatch.setattr(core, "_set_retry", real)
            real(name, {**retry, "at": core.iso(NOW + 5 * M)}, root=root)

    monkeypatch.setattr(core, "_set_retry", then_a_tick)
    assert core.fire("j", occurrence="e1", root=root, now=NOW)["status"] == "retrying"


@pytest.mark.parametrize("state", ["sound", "{", "null", "[]", "{}", pytest.param(NESTED, id="nested")])
def test_a_job_removed_while_its_retry_waits_leaves_no_record_retrying(
    root, outcome, state
):
    outcome[:] = [FAILED]
    put(root, when={"every": "1h"}, **RETRY)
    tick(root, NOW + H)
    if state != "sound":
        (store.data_dir(root) / "state" / "j.json").write_text(state)
    core.remove_job("j", root=root)
    assert statuses(root) == ["failed"] and "removed" in newest(root)["detail"]
    put(root, when={"every": "1h"}, **RETRY)  # and it can be made again
    assert statuses(root) == ["failed"]


def _retrying(root, *occurrences):
    """Records that wait for a retry, as fires that failed leave them, oldest first."""
    folder = core.runs_dir("j", root)
    held = newest(root)
    for age, occurrence in enumerate(reversed(occurrences), 1):
        path = folder / f"{occurrence}.json"
        path.write_text(json.dumps({**held, "occurrence": occurrence}))
        os.utime(path, (NOW.timestamp() - age,) * 2)


def test_the_records_of_a_removed_job_end_before_its_lock_goes(
    root, outcome, monkeypatch
):
    outcome[:] = [FAILED]
    put(root, when={"every": "1h"}, **RETRY)
    tick(root, NOW + H)
    lock, seen = core._state_lock_path("j", root), []
    real = core._end_retrying

    def end(*args, **more):
        seen.append((lock.exists(), store.lock_held(lock)))
        return real(*args, **more)

    monkeypatch.setattr(core, "_end_retrying", end)
    core.remove_job("j", root=root)
    assert seen == [(True, True)] and not lock.exists()


def test_a_record_that_cannot_be_written_keeps_no_other_from_ending(
    root, outcome, monkeypatch
):
    outcome[:] = [FAILED]
    put(root, when={"every": "1h"}, **RETRY)
    tick(root, NOW + H)
    _retrying(root, "older", "stuck")
    real = core._write_record

    def write(name, occurrence, record, **more):
        if occurrence == "stuck":
            raise PermissionError("not yours")
        return real(name, occurrence, record, **more)

    monkeypatch.setattr(core, "_write_record", write)
    core.remove_job("j", root=root)
    left = {r["occurrence"]: r["status"] for r in core.iter_runs("j", root=root)}
    assert left.pop("stuck") == "retrying" and set(left.values()) == {"failed"}
    assert len(left) == 2


def test_a_record_nested_too_deep_is_passed_over(root):
    put(root, when={"every": "1h"})
    folder = core.runs_dir("j", root)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "deep.json").write_text(NESTED)
    os.utime(folder / "deep.json", (NOW.timestamp() - 9,) * 2)
    assert core.running("j", root=root) is None
    core.fire("j", occurrence="e1", root=root, now=NOW)
    core._prune("j", keep=1, root=root)
    assert [r["occurrence"] for r in core.iter_runs("j", root=root)] == ["e1"]


def test_a_state_nested_too_deep_is_kept_beside_the_new_one(tmp_path):
    states = store.JsonFiles(tmp_path, keep_damaged=True)
    (tmp_path / "j.json").write_text(NESTED)
    assert states.get("j", "none") == "none"
    states["j"] = {"x": 1}
    assert states["j"] == {"x": 1} and (tmp_path / "j.damaged").read_text() == NESTED


@pytest.mark.parametrize("where", ["jobs", "state", "clock"])
def test_a_file_nested_too_deep_stops_neither_status_nor_the_clock(root, where):
    put(root, when={"every": "1d"})
    put(root, when={"every": "1d"}, name="other")
    tick(root, NOW)
    beat = core.heartbeat_path(root)
    path = beat if where == "clock" else store.data_dir(root) / where / "j.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(NESTED)
    says = {"jobs": "j: this job's record cannot be read", "state": "j: its state file (state/j.json"}

    def named():
        found = tools.status(root=root, clock=NoClock())["problems"]
        return [p for p in found if p.startswith(says.get(where, "?"))]

    assert len(named()) == (where in says)  # a stopped clock writes no other heartbeat
    tick(root, NOW + M)
    assert core.clock_heartbeat(root=root, now=NOW + M)["stale"] is False
    assert len(named()) == (where in says)


@pytest.mark.parametrize("held", ["{", "null", "", pytest.param(NESTED, id="nested")])
def test_a_job_with_a_count_does_not_start_over_when_its_state_is_lost(root, held):
    put(root, when={"every": "1h"}, count=1)
    put(root, when={"every": "1h"}, name="plain")
    tick(root, NOW + H)
    folder = store.data_dir(root) / "state"
    for name in ("j", "plain"):
        (folder / f"{name}.json").write_text(held)
    before = tools.status(root=root, clock=NoClock())["problems"]
    (counted,) = [p for p in before if p.startswith("j: its state file")]
    (plain,) = [p for p in before if p.startswith("plain: its state file")]
    assert "will not run" in counted and "will not run" not in plain
    assert [r["state"] for r in tools.ls(root=root) if r["name"] == "j"] == ["unreadable"]
    done = tick(root, NOW + 2 * H)
    assert [f["job"] for f in done["fired"]] == ["plain"]  # which goes on, afresh
    assert [e["job"] for e in done["errors"]] == ["j"]
    assert len(core.runs("j", root=root)) == 1
    after = tools.status(root=root, clock=NoClock())["problems"]
    assert [p.split(":")[0] for p in after if "its state file" in p] == ["j"]
    (folder / "j.json").unlink()  # as status says
    assert [f["job"] for f in tick(root, NOW + 3 * H)["fired"]] == ["j", "plain"]


def _lose_the_state(root, held):
    path = store.data_dir(root) / "state" / "j.json"
    path.write_text(held)
    return path


@pytest.mark.parametrize("held", ["{", "[]", '"x"', "0"])
@pytest.mark.parametrize("way", ["an event", "a pause", "a retry"])
def test_nothing_writes_over_the_lost_state_of_a_job_with_a_count(root, outcome, way, held):
    when = {"on_event": "e.v"} if way == "an event" else {"every": "1h"}
    put(root, when=when, count=1, **(RETRY if way == "a retry" else {}))
    if way == "an event":
        core.emit("e.v", id="e1", root=root, now=NOW, spawn=never_starts)
    tick(root, NOW + H)
    path = _lose_the_state(root, held)
    ran = len(core.runs("j", root=root))
    if way == "an event":
        core.emit("e.v", id="e2", root=root, now=NOW + H, spawn=never_starts)
    elif way == "a pause":
        core.set_paused("j", True, root=root)
        with pytest.raises(core.StateFileError, match="Remove state/j.json"):
            core.set_paused("j", False, root=root, now=NOW + H)
        assert core.get_job("j", root=root)["paused"]
    else:
        outcome[:] = [FAILED]
        done = core.fire("j", occurrence="by-hand", root=root, now=NOW + H)
        assert done["status"] == "failed" and "could not be stored" in done["detail"]
        ran += 1
    for hours in (2, 3):
        tick(root, NOW + hours * H)
    assert path.read_text() == held and len(core.runs("j", root=root)) == ran
    shown = tools.show("j", root=root)
    assert (shown["state"], shown["next"]) == ("unreadable", None) and "JSON" in shown["error"]
    assert "its state file is damaged" in shown["echo"]


@pytest.mark.parametrize("more, runs", [({"count": 1}, 1), ({}, 2)])
def test_a_count_that_is_no_number_is_kept_through_a_pause(root, outcome, more, runs):
    """Only where there is one: any other job runs on."""
    put(root, when={"every": "1h"}, **more)
    tick(root, NOW + H)
    states = core.state_store(root)
    states["j"] = {**states["j"], "fired": None}
    core.set_paused("j", True, root=root)
    core.set_paused("j", False, root=root, now=NOW + H)
    tick(root, NOW + 2 * H)
    assert len(core.runs("j", root=root)) == runs
    stopped = tools.show("j", root=root)["state"] == "unreadable"
    assert stopped is bool(more)


def test_the_retry_of_a_job_with_a_count_and_one_odd_field_still_runs(root, outcome):
    outcome[:] = [FAILED, ("ok", 0, "")]
    put(root, when={"every": "1h"}, count=3, **RETRY)
    tick(root, NOW + H)
    states = core.state_store(root)
    states["j"] = {**states["j"], "last_occurrence": "garbage"}
    tick(root, NOW + H + 11 * M)
    assert statuses(root) == ["ok"]


def test_a_state_written_between_two_looks_is_no_damage(root, monkeypatch):
    put(root, when={"every": "1h"})
    real, gone = store.JsonFiles.get, [True]

    def get(self, key, default=None):
        if gone and self.rootdir.name == "state":
            gone.pop()
            self[key] = {"fired": 1}
            return default
        return real(self, key, default)

    monkeypatch.setattr(store.JsonFiles, "get", get)
    assert core.state_problem("j", root=root) is None and not gone


def test_settings_nested_too_deep_keep_no_job_from_running(root, outcome):
    put(root, when={"every": "1h"})
    (store.data_dir(root) / "settings.json").write_text(NESTED)
    assert tools.fire("j", root=root)["status"] == "ok"
    with pytest.raises(core.JobError, match="repair or remove it"):
        tools.on_failure(command="true", root=root)
    with pytest.raises(core.JobError, match="repair or remove it"):
        alerts.set_section("other", {}, root=root)


def test_a_record_that_cannot_be_written_for_another_reason_is_said(root, outcome, monkeypatch):
    outcome[:] = [FAILED]
    put(root, when={"every": "1h"}, **RETRY)
    tick(root, NOW + H)
    _retrying(root, "older", "deep")
    why = {"deep": RecursionError("too deep"), "older": PermissionError("not yours")}

    def write(name, occurrence, record, **more):
        raise why.get(occurrence) or AssertionError(occurrence)

    held = newest(root)["occurrence"]
    monkeypatch.setattr(core, "_write_record", write)
    with pytest.raises(PermissionError):
        core._supersede_retries("j", but=held, root=root)


def test_a_run_that_goes_on_is_known_by_any_name_of_this_machine(root):
    put(root, when={"every": "1h"})
    lock = core.run_lock_path(root, "j", "k")
    with store.file_lock(lock) as mine:
        assert mine
        name = core.this_machine().partition(".")[0].upper() + ".example"
        core._write_record("j", "k", {
            "job": "j", "occurrence": "k", "status": "started", "started_at": core.iso(NOW),
            "machine": name, "pid": os.getpid(),
        }, root=root)  # fmt: skip
        assert statuses(root) == ["started"] and core.running("j", root=root)
    assert statuses(root) == ["interrupted"]


def test_an_old_record_that_cannot_be_written_back_stops_no_new_run(root, outcome):
    outcome[:] = [FAILED]
    put(root, when={"every": "1h"}, **RETRY)
    tick(root, NOW + H)
    _retrying(root, "older", "deep")
    deep = core.runs_dir("j", root) / "deep.json"
    held = json.loads(deep.read_text())
    deep.write_text(json.dumps(held)[:-1] + ', "more": ' + "[" * 3000 + "]" * 3000 + "}")
    os.utime(deep, (NOW.timestamp() - 9,) * 2)
    outcome[:] = [("ok", 0, "")]
    assert core.fire("j", occurrence="new", root=root, now=NOW + 2 * H)["status"] == "ok"
    left = {r["occurrence"]: r["status"] for r in core.iter_runs("j", root=root)}
    # Python 3.10 cannot read a record that deep, and leaves it out
    assert left.pop("deep", "retrying") == "retrying"
    assert "retrying" not in left.values()


@pytest.mark.parametrize("held", [
    "{", "[]", '""', "0", "false", '["x"]', '"x"', "7", '{"fired": false}', '{"fired": true}', '{"fired": 1.5}',
    '{"fired": null}', '{"fired": "two"}', '{"fired": [1]}', '{"last_occurrence": "soon"}', '{"last_occurrence": 5}',
    '{"last_occurrence": 0}', '{"last_occurrence": []}', '{"last_occurrence": 0, "fired": null}',
    '{"last_occurrence": "soon", "fired": null}', '{"last_occurrence": "soon", "fired": "two"}',
    '{"last_occurrence": "soon", "fired": [1]}', '{"last_occurrence": "soon", "fired": 1}'])  # fmt: skip
@pytest.mark.parametrize("more", [{}, {"count": 3}, {"catch_up": "all"}])
@pytest.mark.parametrize("when", [{"every": "1h"}, {"at": "2026-12-02T10:30:00Z"}, {"on_event": "e.v"}])
def test_the_listing_says_what_the_tick_does_with_a_damaged_state(root, outcome, when, more, held):
    put(root, when=when, **more)
    core.state_store(root)["j"] = {}
    _lose_the_state(root, held)
    shown, (row,) = tools.show("j", root=root), tools.ls(root=root)
    problems = [p for p in tools.status(root=root, clock=NoClock())["problems"] if "state/j.json" in p]
    if "on_event" in when:
        with contextlib.suppress(core.WhenthenError):
            core.emit("e.v", id="e1", root=root, now=NOW, spawn=never_starts)
    tick(root, NOW + H)
    runs = bool(core.runs("j", root=root))
    assert ((shown["state"] != "unreadable"), (row["state"] != "unreadable")) == (runs, runs)
    assert ("damaged" in shown["echo"]) is not runs
    assert shown.get("error") == row.get("error")
    (problem,) = problems
    assert ("does not stop the job" in problem) is runs and ("will not run" in problem) is not runs


@pytest.mark.parametrize("more, runs", [({}, True), ({"count": 3}, False)])
def test_a_count_of_any_size_is_read(root, outcome, more, runs):
    put(root, when={"every": "1h"}, **more)
    core.state_store(root)["j"] = {}
    _lose_the_state(root, '{"last_occurrence": 0, "fired": 1%s}' % ("0" * 400))
    shown, (row,) = tools.show("j", root=root), tools.ls(root=root, all=True)
    assert shown["state"] == row["state"] == ("active" if runs else "done")
    tick(root, NOW + H)
    assert bool(core.runs("j", root=root)) is runs


def test_a_retry_that_could_not_be_stored_is_all_there_is_to_say_of_a_silent_run(root, outcome):
    put(root, when={"every": "1h"}, count=5, **RETRY)
    core.state_store(root)["j"] = {}
    _lose_the_state(root, "[]")
    outcome[:] = [FAILED]
    done = core.fire("j", occurrence="by-hand", root=root, now=NOW + H)
    assert done["detail"].startswith("its retry could not be stored (")
    outcome[:] = [("failed", 1, "no such host")]
    done = core.fire("j", occurrence="again", root=root, now=NOW + H)
    assert done["detail"].startswith("no such host; its retry could not be stored (")
