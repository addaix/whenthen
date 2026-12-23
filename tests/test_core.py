"""The engine: a tick derives what is due, fire runs it once, records say what happened."""

import contextlib
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import pytest

from whenthen import alerts, core, tools, triggers
from whenthen.store import file_lock, lock_path

UTC = timezone.utc


def job(root, name, code, *, now, **when):
    """Store a job running a line of Python, as if added at ``now``."""
    task = core.command_task([sys.executable, "-c", code])
    made = core.make_job(
        name, trigger=triggers.build(now=now, **when), task=task, now=now
    )
    return core.put_job(made, root=root)


NOW = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)


def test_one_off_fires_once_and_only_when_due(root, spawn_inline, monkeypatch):
    monkeypatch.setattr(
        tools, "_now", lambda: NOW + timedelta(hours=11)
    )  # the verbs read the same clock as the ticks
    job(root, "hello", "print('hi from the job')", now=NOW, in_="10h")
    early = core.tick(
        root=root, now=NOW + timedelta(hours=9, minutes=59), spawn=spawn_inline
    )
    assert early["fired"] == []
    done = core.tick(
        root=root, now=NOW + timedelta(hours=10, seconds=20), spawn=spawn_inline
    )
    assert [f["job"] for f in done["fired"]] == ["hello"]
    (record,) = core.runs("hello", root=root)
    assert (record["status"], record["exit_code"], record["source"]) == (
        "ok",
        0,
        "tick",
    )
    assert record["last_line"] == "hi from the job"
    assert record["late_s"] is not None
    # the next tick finds nothing: the occurrence is claimed and the one-off is over
    again = core.tick(root=root, now=NOW + timedelta(hours=11), spawn=spawn_inline)
    assert again["fired"] == []
    assert core.next_run(core.get_job("hello", root=root), root=root) is None
    assert (
        tools.ls(root=root) == []
        and tools.ls(all=True, root=root)[0]["state"] == "done"
    )


def test_a_machine_that_slept_catches_up_once(root, spawn_inline):
    job(root, "hourly", "print('x')", now=NOW, every="1h")
    woke = core.tick(
        root=root, now=NOW + timedelta(hours=5, minutes=7), spawn=spawn_inline
    )
    (fired,) = woke["fired"]
    assert fired["coalesced"] is True and fired["late_s"] == 7 * 60
    assert len(core.runs("hourly", root=root)) == 1
    assert (
        core.tick(
            root=root, now=NOW + timedelta(hours=5, minutes=8), spawn=spawn_inline
        )["fired"]
        == []
    )


def test_grace_turns_a_late_occurrence_into_a_recorded_miss(root, spawn_inline):
    task = core.command_task([sys.executable, "-c", "print('x')"])
    made = core.make_job(
        "strict",
        trigger=triggers.build(now=NOW, in_="1h"),
        task=task,
        misfire_grace_s=300,
        now=NOW,
    )
    core.put_job(made, root=root)
    late = core.tick(root=root, now=NOW + timedelta(hours=3), spawn=spawn_inline)
    assert late["fired"] == [] and [m["job"] for m in late["missed"]] == ["strict"]
    (record,) = core.runs("strict", root=root)
    assert record["status"] == "missed" and "beyond the job's grace" in record["detail"]


def test_fire_dedupes_by_occurrence_key(root):
    job(root, "once", "print('x')", now=NOW, every="1h")
    first = core.fire("once", occurrence="evt-42", root=root)
    second = core.fire("once", occurrence="evt-42", root=root)
    assert first["status"] == "ok" and second["status"] == "duplicate"
    assert len(core.runs("once", root=root)) == 1


def test_overlap_is_skipped_and_recorded(root):
    from whenthen.store import data_dir, file_lock

    job(root, "slow", "print('x')", now=NOW, every="1h")
    with file_lock(
        data_dir(root) / "locks" / "job.slow.lock"
    ) as held:  # the path lock_path() gives
        assert held
        # flock is per open file, so a second handle in this process contends like another process
        skipped = core.fire("slow", occurrence="k1", root=root)
    assert skipped["status"] == "skipped_overlap"
    assert core.fire("slow", occurrence="k2", root=root)["status"] == "ok"


def test_failure_timeout_and_missing_program_are_told_apart(root, tmp_path, clock):
    job(root, "fails", "import sys; print('boom'); sys.exit(3)", now=NOW, every="1h")
    failed = core.fire("fails", root=root)
    assert (failed["status"], failed["exit_code"], failed["last_line"]) == (
        "failed",
        3,
        "boom",
    )

    task = core.command_task([sys.executable, "-c", "import time; time.sleep(30)"])
    core.put_job(
        core.make_job(
            "hangs",
            trigger=triggers.build(now=NOW, every="1h"),
            task=task,
            timeout_s=0.5,
            now=NOW,
        ),
        root=root,
    )
    timed_out = core.fire("hangs", root=root)
    assert timed_out["status"] == "timeout" and timed_out["duration_s"] < 10

    script = tmp_path / "gone.sh"
    script.write_text("#!/bin/sh\necho hi\n")
    script.chmod(0o755)
    core.put_job(
        core.make_job(
            "gone",
            trigger=triggers.build(now=NOW, every="1h"),
            task=core.command_task([str(script)]),
            now=NOW,
        ),
        root=root,
    )
    script.unlink()
    missing = core.fire("gone", root=root)
    assert missing["status"] == "error" and "could not start" in missing["detail"]

    report = tools.status(root=root, clock=clock)
    assert {f["name"] for f in report["failing"]} == {"fails", "hangs", "gone"}
    assert report["ok"] is False


def test_the_task_environment_is_small_pinned_and_marked(root, tmp_path, monkeypatch):
    monkeypatch.setenv("SECRET_IN_SHELL", "leak")
    env_file = tmp_path / "job.env"
    env_file.write_text("# tokens\nexport API_TOKEN='s3cret'\nPLAIN=1\n")
    out = tmp_path / "env.json"
    code = f"import json,os; json.dump(dict(os.environ), open({str(out)!r}, 'w'))"
    task = core.command_task(
        [sys.executable, "-c", code], env={"GREETING": "hi"}, env_file=str(env_file)
    )
    assert "s3cret" not in json.dumps(task)  # the secret's value is never in the record
    core.put_job(
        core.make_job(
            "envy", trigger=triggers.build(now=NOW, every="1h"), task=task, now=NOW
        ),
        root=root,
    )
    assert core.fire("envy", occurrence="k", root=root)["status"] == "ok"
    seen = json.loads(out.read_text())
    assert (
        seen["GREETING"] == "hi"
        and seen["API_TOKEN"] == "s3cret"
        and seen["PLAIN"] == "1"
    )
    assert (
        seen["WHENTHEN_JOB"] == "envy"
        and seen["WHENTHEN_OCCURRENCE"] == "k"
        and seen[core.FIRE_ENV] == "1"
    )
    assert "SECRET_IN_SHELL" not in seen
    assert seen["PATH"] == os.environ["PATH"]


def test_a_scheduled_run_may_not_schedule(root, monkeypatch):
    monkeypatch.setenv(core.FIRE_ENV, "1")
    task = core.command_task([sys.executable, "-c", "pass"])
    with pytest.raises(core.JobError, match="may not add or change jobs"):
        core.put_job(
            core.make_job(
                "sneaky",
                trigger=triggers.build(now=NOW, every="1h"),
                task=task,
                now=NOW,
            ),
            root=root,
        )


def test_names_programs_and_replacement_are_checked(root):
    task = core.command_task([sys.executable, "-c", "pass"])
    trig = triggers.build(now=NOW, every="1h")
    with pytest.raises(ValueError, match="cannot be a job name"):
        core.make_job("Bad Name", trigger=trig, task=task, now=NOW)
    with pytest.raises(core.JobError, match="was not found on the PATH"):
        core.command_task(["no-such-program-xyz"])
    core.put_job(core.make_job("dup", trigger=trig, task=task, now=NOW), root=root)
    with pytest.raises(core.JobError, match="exists"):
        core.put_job(core.make_job("dup", trigger=trig, task=task, now=NOW), root=root)
    core.put_job(
        core.make_job("dup", trigger=trig, task=task, now=NOW), replace=True, root=root
    )


def test_pause_resume_and_remove(root, spawn_inline):
    job(root, "p", "print('x')", now=NOW, every="1h")
    core.set_paused("p", True, root=root)
    assert (
        core.tick(root=root, now=NOW + timedelta(hours=3), spawn=spawn_inline)["fired"]
        == []
    )
    core.set_paused("p", False, root=root, now=NOW + timedelta(hours=3, minutes=10))
    # what was missed while paused is not replayed; the next one fires
    assert (
        core.tick(
            root=root, now=NOW + timedelta(hours=3, minutes=11), spawn=spawn_inline
        )["fired"]
        == []
    )
    assert (
        len(
            core.tick(
                root=root, now=NOW + timedelta(hours=4, minutes=1), spawn=spawn_inline
            )["fired"]
        )
        == 1
    )
    kept = core.remove_job("p", root=root)
    assert kept.is_file() and json.loads(kept.read_text())["name"] == "p"
    with pytest.raises(core.JobError, match="no job named 'p'"):
        core.get_job("p", root=root)


def test_one_bad_job_does_not_stop_the_tick(root, spawn_inline):
    job(root, "good", "print('x')", now=NOW, every="1h")
    core.jobs_store(root)["broken"] = {
        "name": "broken",
        "trigger": {"kind": "place"},
        "created_at": "2026-12-02T10:00:00+00:00",
        "policy": {},
    }
    result = core.tick(
        root=root, now=NOW + timedelta(hours=1, minutes=1), spawn=spawn_inline
    )
    assert [f["job"] for f in result["fired"]] == ["good"]
    assert result["errors"][0]["job"] == "broken"


def test_the_tick_leaves_a_heartbeat(root, spawn_inline):
    assert core.clock_heartbeat(root=root)["stale"] is True
    core.tick(root=root, now=NOW, spawn=spawn_inline)
    beat = core.clock_heartbeat(root=root, now=NOW + timedelta(seconds=30))
    assert beat["stale"] is False and beat["age_s"] == 30
    assert (
        core.clock_heartbeat(root=root, now=NOW + timedelta(minutes=10))["stale"]
        is True
    )


def test_old_run_records_are_pruned(root):
    job(root, "chatty", "print('x')", now=NOW, every="1h")
    for i in range(6):
        core.fire("chatty", occurrence=f"k{i}", root=root, keep_runs=3)
    folder = core.runs_dir("chatty", root)
    assert (
        len(list(folder.glob("*.json"))) == 3 and len(list(folder.glob("*.log"))) == 3
    )


def test_pinning_a_program_never_follows_symlinks(tmp_path):
    """A virtual environment's python is a symlink; resolving it would lose the environment."""
    real = tmp_path / "base" / "python-real"
    real.parent.mkdir()
    real.write_text("#!/bin/sh\necho hi\n")
    real.chmod(0o755)
    venv = tmp_path / "venv" / "bin"
    venv.mkdir(parents=True)
    (venv / "python").symlink_to(real)
    assert core.resolve_program(str(venv / "python")) == str(venv / "python")
    assert core.resolve_program("python", path=str(venv)) == str(venv / "python")


def test_an_occurrence_that_could_not_be_started_is_retried_by_the_next_tick(
    root, spawn_inline
):
    job(root, "retry", "print('x')", now=NOW, every="1h")

    def broken(*args, **kwargs):
        raise OSError("cannot fork")

    later = NOW + timedelta(hours=1, minutes=1)
    failed = core.tick(root=root, now=later, spawn=broken)
    assert failed["fired"] == [] and "cannot fork" in failed["errors"][0]["error"]
    assert (
        core.clock_heartbeat(root=root, now=later)["tick_errors"][0]["job"] == "retry"
    )
    again = core.tick(root=root, now=later + timedelta(minutes=1), spawn=spawn_inline)
    assert [f["job"] for f in again["fired"]] == ["retry"]
    assert (
        core.clock_heartbeat(root=root, now=later + timedelta(minutes=1))["tick_errors"]
        == []
    )


def test_the_clock_log_cannot_grow_without_bound(root, spawn_inline):
    from whenthen.store import data_dir

    log = data_dir(root) / "clock.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("x" * (core.MAX_CLOCK_LOG_BYTES + 5000))
    core.tick(root=root, now=NOW, spawn=spawn_inline)
    assert log.stat().st_size == core.MAX_CLOCK_LOG_BYTES // 10


def test_any_text_is_an_occurrence_key_and_case_matters(root):
    job(root, "evt", "print('x')", now=NOW, every="1h")
    keys = [
        "Order:17/a",
        "order:17/a",
        "https://example.com/e?id=1",
        "x" * 300,
        "ÉVÉNEMENT 1",
    ]
    assert [core.fire("evt", occurrence=key, root=root)["status"] for key in keys] == [
        "ok"
    ] * 5
    assert [core.fire("evt", occurrence=key, root=root)["status"] for key in keys] == [
        "duplicate"
    ] * 5
    assert {record["occurrence"] for record in core.runs("evt", root=root)} == set(keys)
    with pytest.raises(core.JobError, match="cannot be empty"):
        core.record_stem("")


def test_a_job_that_waits_for_an_event_runs_only_when_fired(root, spawn_inline):
    task = core.command_task([sys.executable, "-c", "print('event handled')"])
    made = core.make_job(
        "on-build",
        trigger=triggers.build(now=NOW, on_event="build-finished"),
        task=task,
        now=NOW,
    )
    core.put_job(made, root=root)
    assert (
        core.job_state(made, root=root) == "waiting"
        and core.next_run(made, root=root) is None
    )
    assert (
        core.tick(root=root, now=NOW + timedelta(days=30), spawn=spawn_inline)["fired"]
        == []
    )
    assert (
        core.fire("on-build", occurrence="build-881", source="ci", root=root)[
            "last_line"
        ]
        == "event handled"
    )
    assert (
        core.fire("on-build", occurrence="build-881", source="ci", root=root)["status"]
        == "duplicate"
    )


def test_the_default_spawn_really_starts_a_run(root):
    """The one path with no test double: the tick starts `python -m whenthen fire` itself."""
    import time

    job(root, "real", "print('started by the tick')", now=NOW, every="1h")
    fired = core.tick(root=root, now=NOW + timedelta(hours=1, minutes=1))
    assert [f["job"] for f in fired["fired"]] == ["real"]
    for _ in range(100):
        records = core.runs("real", root=root)
        if records and records[0]["status"] == "ok":
            break
        time.sleep(0.1)
    assert records and records[0]["status"] == "ok", records
    assert (
        records[0]["last_line"] == "started by the tick"
        and records[0]["source"] == "tick"
    )
    assert (
        records[0]["occurrence"] == "20261202T110000Z"
        and records[0]["late_s"] is not None
    )


def test_a_claimed_occurrence_whose_run_never_started_is_reported(root):
    job(root, "lost", "print('x')", now=NOW, every="1h")
    later = NOW + timedelta(hours=1, minutes=1)
    core.tick(
        root=root, now=later, spawn=lambda occurrence, *, root: None
    )  # claims, starts nothing
    made = core.get_job("lost", root=root)
    assert (
        core.unstarted(made, root=root, now=later + timedelta(seconds=30)) is None
    )  # give it time
    lost = core.unstarted(made, root=root, now=later + timedelta(minutes=5))
    assert lost["occurrence"] == "20261202T110000Z"


# ---- what an adversarial review found: each of these was a way to lose or double a run


def test_a_timeout_stops_what_the_task_started_even_if_it_ignores_the_request(
    root, tmp_path
):
    """The task starts a child that ignores SIGTERM and exits; the child must not survive."""
    pid_file = tmp_path / "child.pid"
    child = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"
    parent = (
        "import subprocess, sys, time; "
        f"p = subprocess.Popen([sys.executable, '-c', {child!r}]); "
        f"open({str(pid_file)!r}, 'w').write(str(p.pid)); time.sleep(60)"
    )
    made = core.make_job(
        "stubborn",
        trigger=triggers.build(now=NOW, every="1h"),
        task=core.command_task([sys.executable, "-c", parent]),
        timeout_s=1.0,
        now=NOW,
    )
    core.put_job(made, root=root)
    import whenthen.core as engine

    stop = engine._stop
    record = None
    try:
        engine._stop = lambda process: stop(process, patience_s=0.5)
        record = core.fire("stubborn", root=root)
    finally:
        engine._stop = stop
    assert record["status"] == "timeout"
    child_pid = int(pid_file.read_text())
    deadline = time.monotonic() + 30  # a busy machine reaps late; wait, with a bound
    while core._alive(child_pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not core._alive(child_pid)


def test_a_one_off_is_not_used_up_while_the_job_is_busy(root, spawn_inline):
    job(root, "once", "print('ran')", now=NOW, in_="1h")
    due = NOW + timedelta(hours=1, minutes=1)
    busy = {
        "job": "once",
        "occurrence": "manual-x",
        "status": "started",
        "machine": __import__("socket").gethostname(),
        "pid": os.getpid(),
    }
    core._claim(
        "once", "manual-x", busy, root=root
    )  # a run of this job, by this very process, is going
    with file_lock(
        core.run_lock_path(root, "once", "manual-x")
    ):  # a run holds its own lock
        assert core.running("once", root=root)["occurrence"] == "manual-x"
        assert core.tick(root=root, now=due, spawn=spawn_inline)["fired"] == []
    assert (
        core.next_run(core.get_job("once", root=root), root=root) is not None
    )  # still to come
    core._write_record("once", "manual-x", {**busy, "status": "ok"}, root=root)
    assert [
        f["job"]
        for f in core.tick(
            root=root, now=due + timedelta(minutes=1), spawn=spawn_inline
        )["fired"]
    ] == ["once"]


def test_an_event_that_finds_the_job_busy_can_be_sent_again(root):
    from whenthen.store import file_lock, lock_path

    task = core.command_task([sys.executable, "-c", "print('handled')"])
    core.put_job(
        core.make_job(
            "evt", trigger=triggers.build(now=NOW, on_event="e"), task=task, now=NOW
        ),
        root=root,
    )
    with file_lock(lock_path(root, "job.evt")):
        busy = core.fire("evt", occurrence="e-1", source="hook", root=root)
    assert (busy["status"], busy["recorded"]) == ("busy", False) and core.runs(
        "evt", root=root
    ) == []
    assert (
        core.fire("evt", occurrence="e-1", source="hook", root=root)["status"] == "ok"
    )


def test_a_paused_job_is_not_fired_from_outside_and_keeps_the_key(root):
    job(root, "p", "print('x')", now=NOW, every="1h")
    core.set_paused("p", True, root=root)
    assert (
        core.fire("p", occurrence="e-9", source="hook", root=root)["status"] == "paused"
    )
    assert (
        core.fire("p", root=root)["status"] == "ok"
    )  # a run asked for by hand is a decision
    core.set_paused("p", False, root=root, now=NOW)
    assert core.fire("p", occurrence="e-9", source="hook", root=root)["status"] == "ok"


def test_a_one_off_paused_over_its_time_runs_after_resume(root, spawn_inline):
    job(root, "later", "print('x')", now=NOW, in_="1h")
    core.set_paused("later", True, root=root)
    after = NOW + timedelta(hours=3)
    assert core.tick(root=root, now=after, spawn=spawn_inline)["fired"] == []
    core.set_paused("later", False, root=root, now=after)
    assert [
        f["job"] for f in core.tick(root=root, now=after, spawn=spawn_inline)["fired"]
    ] == ["later"]


def test_a_run_that_never_started_is_started_again_a_few_times_only(root):
    job(root, "ghost", "print('x')", now=NOW, every="1d")
    spawned = []
    spawn = lambda occurrence, *, root: spawned.append(occurrence["key"])  # noqa: E731  starts nothing
    core.tick(root=root, now=NOW + timedelta(days=1, minutes=1), spawn=spawn)
    for minute in range(4, 40, 3):
        core.tick(root=root, now=NOW + timedelta(days=1, minutes=minute), spawn=spawn)
    assert spawned == ["20261203T100000Z"] * (1 + core.MAX_RESPAWNS)
    assert core.unstarted(
        core.get_job("ghost", root=root),
        root=root,
        now=NOW + timedelta(days=1, hours=1),
    )


def test_a_damaged_state_file_does_not_block_ticks_or_repairs(root, spawn_inline):
    job(root, "good", "print('x')", now=NOW, every="1h")
    state_file = core.data_dir(root) / "state" / "good.json"
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text("")  # what a power cut can leave
    fired = core.tick(
        root=root, now=NOW + timedelta(hours=1, minutes=1), spawn=spawn_inline
    )
    assert fired["errors"] == [] and [f["job"] for f in fired["fired"]] == ["good"]
    state_file.write_text("{")
    assert core.next_run(core.get_job("good", root=root), root=root) is not None
    core.remove_job("good", root=root)
    assert not state_file.exists()


def test_a_clock_set_in_the_future_does_not_silence_a_job(root, spawn_inline):
    job(root, "steady", "print('x')", now=NOW, every="1h")
    assert core.tick(root=root, now=NOW + timedelta(days=3650), spawn=spawn_inline)[
        "fired"
    ]  # the clock was wrong
    # Back at the right time: what the wrong clock "handled" is not believed, so the
    # job carries on instead of waiting ten years.
    back = NOW + timedelta(hours=2, minutes=1)
    assert [
        f["occurrence"]
        for f in core.tick(root=root, now=back, spawn=spawn_inline)["fired"]
    ] == ["20261202T120000Z"]
    assert (
        core.tick(root=root, now=back + timedelta(minutes=1), spawn=spawn_inline)[
            "fired"
        ]
        == []
    )
    later = NOW + timedelta(hours=3, minutes=1)
    assert [
        f["occurrence"]
        for f in core.tick(root=root, now=later, spawn=spawn_inline)["fired"]
    ] == ["20261202T130000Z"]


def test_any_failure_inside_fire_ends_the_record(root, tmp_path):
    bad = tmp_path / "secrets.env"
    bad.write_bytes(b"A=\xff\xfe\n")
    task = core.command_task([sys.executable, "-c", "print('x')"], env_file=str(bad))
    core.put_job(
        core.make_job(
            "badenv", trigger=triggers.build(now=NOW, every="1h"), task=task, now=NOW
        ),
        root=root,
    )
    record = core.fire("badenv", root=root)
    assert record["status"] == "error" and "environment file" in record["detail"]
    (tmp_path / "was-here").mkdir()
    gone = core.command_task(
        [sys.executable, "-c", "print('x')"], cwd=str(tmp_path / "was-here")
    )
    (tmp_path / "was-here").rmdir()
    core.put_job(
        core.make_job(
            "nocwd", trigger=triggers.build(now=NOW, every="1h"), task=gone, now=NOW
        ),
        root=root,
    )
    assert "does not exist" in core.fire("nocwd", root=root)["detail"]


def test_records_are_pruned_on_every_path(root):
    from whenthen.store import file_lock, lock_path

    job(root, "busy", "print('x')", now=NOW, every="1h")
    with file_lock(lock_path(root, "job.busy")):
        for n in range(12):
            assert (
                core.fire("busy", occurrence=f"k{n}", root=root, keep_runs=5)["status"]
                == "skipped_overlap"
            )
    assert len(list(core.runs_dir("busy", root).glob("*.json"))) == 5


def test_runs_of_an_earlier_definition_do_not_count_as_failures(root):
    job(root, "x", "raise SystemExit(3)", now=NOW, every="1h")
    assert core.fire("x", root=root)["status"] == "failed"
    records = core.runs("x", root=root)
    assert (
        core.failures_in_a_row(records, since=_iso_later()) == 0
        and core.failures_in_a_row(records) == 1
    )


def _iso_later():
    return (datetime.now(UTC) + timedelta(minutes=1)).isoformat(timespec="seconds")


def test_stopping_whenthen_stops_the_task_and_says_so(root, tmp_path):
    """SIGTERM to the `fire` process: the task must not run on unrecorded and unlocked."""
    import signal
    import subprocess
    import time

    pid_file = tmp_path / "task.pid"
    code = f"import os, time; open({str(pid_file)!r}, 'w').write(str(os.getpid())); time.sleep(60)"
    job(root, "long", code, now=NOW, every="1h")
    env = {**os.environ, "WHENTHEN_DATA_DIR": str(root)}
    runner = subprocess.Popen(
        [sys.executable, "-m", "whenthen", "fire", "long", "--occurrence", "o1"],
        env=env,
        stdout=subprocess.DEVNULL,
    )
    for _ in range(100):
        if pid_file.exists() and pid_file.read_text():
            break
        time.sleep(0.1)
    task_pid = int(pid_file.read_text())
    runner.send_signal(signal.SIGTERM)
    runner.wait(timeout=20)
    (record,) = core.runs("long", root=root)
    assert record["status"] == "interrupted" and "told to stop" in record["detail"]
    assert not core._alive(task_pid)


def test_a_delay_spreads_the_runs_the_clock_starts(
    root, spawn_inline, clock, monkeypatch
):
    waits = []
    monkeypatch.setattr(core.time, "sleep", waits.append)
    monkeypatch.setattr(tools, "_now", lambda: NOW)
    added = tools.add(
        "spread",
        command=f"{sys.executable} -c \"print('late on purpose')\"",
        every="1m",
        delay="20s",
        confirmed_by="test",
        root=root,
        clock=clock,
    )
    assert (
        added["job"]["policy"]["delay_s"] == 20
        and "each run starting 20s after it is due" in added["echo"]
    )
    core.tick(root=root, now=NOW + timedelta(minutes=1, seconds=5), spawn=spawn_inline)
    assert (
        waits == [20] and tools.runs("spread", root=root)[0]["status"] == "ok"
    )  # the clock's run waited, holding the job's lock
    assert tools.run("spread", root=root)["status"] == "ok" and waits == [
        20
    ]  # a run asked for by hand does not wait
    with pytest.raises(core.JobError, match="at most 10m"):
        tools.add(
            "far", command="echo a", every="1h", delay="11m", root=root, clock=clock
        )
    with pytest.raises(core.JobError, match="positive"):
        core.make_job(
            "zero",
            trigger=triggers.build(now=NOW, every="1h"),
            task=core.command_task(["echo"]),
            delay_s=0,
            now=NOW,
        )


def test_the_tick_runs_only_the_jobs_of_its_own_machine(
    root, spawn_inline, monkeypatch
):
    monkeypatch.setattr(core.socket, "gethostname", lambda: "My-Box.local")
    for name, machine in (("mine", None), ("theirs", "other-box"), ("anywhere", "*")):
        task = core.command_task([sys.executable, "-c", "print('ran')"])
        made = core.make_job(
            name, trigger=triggers.build(now=NOW, every="1h"), task=task,
            machine=machine, now=NOW,
        )  # fmt: skip
        core.put_job(made, root=root)
    core.put_job(
        core.make_job(
            "same-host",
            trigger=triggers.build(now=NOW, every="1h"),
            task=core.command_task([sys.executable, "-c", "pass"]),
            machine="my-box.home",  # the same machine under another domain
            now=NOW,
        ),
        root=root,
    )
    done = core.tick(
        root=root, now=NOW + timedelta(hours=1, seconds=5), spawn=spawn_inline
    )
    assert sorted(f["job"] for f in done["fired"]) == ["anywhere", "mine", "same-host"]
    assert done["elsewhere"] == ["theirs"]
    assert core.clock_heartbeat(root=root, now=NOW)["elsewhere"] == ["theirs"]
    assert core.belongs_here({"name": "old"})  # a record from before the field


def test_a_record_from_before_jobs_were_bound_runs_anywhere(
    root, spawn_inline, monkeypatch
):
    """Records written before #30 carry the host name of the day for information only (#46).

    On macOS that name follows the network (``Laptop.local`` at home, ``laptop-2.home``
    elsewhere): binding old records to it stopped every job added on the other network.
    """
    monkeypatch.setattr(core.socket, "gethostname", lambda: "Laptop.local")
    old = core.make_job(
        "old", trigger=triggers.build(now=NOW, every="1h"),
        task=core.command_task([sys.executable, "-c", "pass"]), now=NOW,
    )  # fmt: skip
    old = {k: v for k, v in old.items() if k != "machine_bound"}
    old["machine"] = "laptop-2.home"  # the name it had on the day it was added
    core.put_job(old, root=root)
    done = core.tick(
        root=root, now=NOW + timedelta(hours=1, seconds=5), spawn=spawn_inline
    )
    assert [f["job"] for f in done["fired"]] == ["old"] and done["elsewhere"] == []


def test_a_new_job_is_bound_to_the_stable_name_of_the_machine(monkeypatch):
    core._local_host_name.cache_clear()
    monkeypatch.setattr(core, "_local_host_name", lambda: "Laptop")
    monkeypatch.setattr(core.socket, "gethostname", lambda: "laptop-2.home")
    made = core.make_job(
        "new", trigger=triggers.build(now=NOW, every="1h"),
        task=core.command_task([sys.executable, "-c", "pass"]), now=NOW,
    )  # fmt: skip
    assert made["machine"] == "Laptop" and made["machine_bound"]
    assert core.belongs_here(made)  # on the network that names it laptop-2.home
    monkeypatch.setattr(core.socket, "gethostname", lambda: "Laptop.local")
    assert core.belongs_here(made)  # and back home
    assert not core.belongs_here({**made, "machine": "other-box"})


def test_status_says_when_no_job_belongs_to_this_machine(root, clock, monkeypatch):
    task = core.command_task([sys.executable, "-c", "pass"])
    made = core.make_job(
        "theirs", trigger=triggers.build(now=NOW, every="1h"), task=task,
        machine="other-box", now=NOW,
    )  # fmt: skip
    core.put_job(made, root=root)
    report = tools.status(root=root, clock=clock)
    assert any("belongs to this machine" in p for p in report["problems"])
    assert report["jobs"]["on_other_machines"] == ["theirs"]


def _tick(root, when):
    """A tick at ``when`` whose runs also happen at ``when`` (the fire gets the same clock)."""

    def spawn(occurrence, *, root):
        return core.fire(
            occurrence["job"], occurrence=occurrence["key"], scheduled_for=occurrence["scheduled_for"],
            source="tick", coalesced=occurrence["coalesced"], attempt=occurrence.get("attempt", 1),
            root=root, now=when,
        )  # fmt: skip

    return core.tick(root=root, now=when, spawn=spawn)


def _retry_job(
    root,
    tmp_path,
    *,
    retry=2,
    no_retry_on=None,
    retry_on=None,
    fail_times=1,
    code=1,
    after=120,
):
    """A job that fails ``fail_times`` times (counted in a file), then succeeds."""
    counter = tmp_path / "n"
    counter.write_text("0")
    script = (
        f"import sys; p={str(counter)!r}; n=int(open(p).read())+1; open(p,'w').write(str(n)); "
        f"sys.exit({code} if n <= {fail_times} else 0)"
    )
    task = core.command_task([sys.executable, "-c", script])
    made = core.make_job(
        "flaky", trigger=triggers.build(now=NOW, every="1h"), task=task, now=NOW,
        retry=retry, retry_after_s=after, no_retry_on=no_retry_on, retry_on=retry_on,
    )  # fmt: skip
    core.put_job(made, root=root)
    return counter


def test_a_failed_run_is_retried_within_its_occurrence(root, tmp_path):
    counter = _retry_job(root, tmp_path, fail_times=2)
    t = NOW + timedelta(hours=1, seconds=5)
    _tick(root, t)
    (first,) = core.runs("flaky", root=root)
    assert first["status"] == "retrying" and len(first["attempts"]) == 1
    _tick(root, t + timedelta(seconds=60))  # too early
    assert counter.read_text() == "1"
    again = _tick(root, t + timedelta(seconds=130))
    assert again["fired"][0].get("retry") == 2 and counter.read_text() == "2"
    _tick(root, t + timedelta(seconds=270))
    (final,) = core.runs("flaky", root=root)  # one record for the occurrence
    assert final["status"] == "ok"
    assert [a["status"] for a in final["attempts"]] == ["failed", "failed", "ok"]
    assert core.failures_in_a_row([final]) == 0
    assert "retry" not in (core.state_store(root).get("flaky") or {})
    assert counter.read_text() == "3"


def test_retries_end_when_they_run_out_and_the_record_says_so(root, tmp_path):
    _retry_job(root, tmp_path, retry=1, fail_times=9)
    t = NOW + timedelta(hours=1, seconds=5)
    for seconds in (0, 130, 400):
        _tick(root, t + timedelta(seconds=seconds))
    (final,) = core.runs("flaky", root=root)
    assert final["status"] == "failed" and len(final["attempts"]) == 2
    assert "gave up after 2 attempts" in final["detail"]
    assert core.failures_in_a_row([final]) == 1  # one occurrence, one failure


def test_an_exit_code_that_means_do_not_retry_is_not_retried(root, tmp_path):
    counter = _retry_job(root, tmp_path, no_retry_on=[2], fail_times=9, code=2)
    t = NOW + timedelta(hours=1, seconds=5)
    _tick(root, t)
    (final,) = core.runs("flaky", root=root)
    assert final["status"] == "failed"
    assert "exit code 2 means a retry will not help" in final["detail"]
    _tick(root, t + timedelta(seconds=200))
    assert counter.read_text() == "1"


def test_retry_on_retries_only_the_codes_it_names(root, tmp_path):
    # exit 2 ("busy, nothing was done"): retried
    counter = _retry_job(root, tmp_path, retry_on=[2], fail_times=1, code=2)
    t = NOW + timedelta(hours=1, seconds=5)
    _tick(root, t)
    (first,) = core.runs("flaky", root=root)
    assert first["status"] == "retrying"
    _tick(root, t + timedelta(seconds=130))
    (final,) = core.runs("flaky", root=root)
    assert final["status"] == "ok" and counter.read_text() == "2"


def test_retry_on_does_not_retry_another_code(root, tmp_path):
    # exit 1 may come after the work was done: not retried (whenthen#102)
    counter = _retry_job(root, tmp_path, retry_on=[2], fail_times=9, code=1)
    t = NOW + timedelta(hours=1, seconds=5)
    _tick(root, t)
    (final,) = core.runs("flaky", root=root)
    assert final["status"] == "failed"
    assert (
        "exit code 1 is not one this job retries (it retries only exit 2)"
        in final["detail"]
    )
    _tick(root, t + timedelta(seconds=200))
    assert counter.read_text() == "1"


def test_retry_on_does_not_retry_a_timeout():
    policy = {"retry": 2, "retry_after_s": 60, "retry_on": [2]}
    wait, why = core._retry_after(policy, "timeout", None, 1)
    assert (
        wait is None
        and "a run stopped by its timeout is not one this job retries" in why
    )
    assert core._retry_after(policy, "failed", 2, 1)[0] == 60
    _, why = core._retry_after(policy, "error", None, 1)
    assert "a run with no exit code (error)" in why  # not blamed on a timeout
    # without retry_on, a timeout is retried as before
    assert (
        core._retry_after({"retry": 2, "retry_after_s": 60}, "timeout", None, 1)[0]
        == 60
    )


def test_a_job_stored_before_retry_on_reads_as_before():
    old = {"retry": 1, "retry_after_s": 30, "no_retry_on": []}  # no "retry_on" key
    assert core._retry_after(old, "failed", 1, 1)[0] == 30


def test_a_newer_occurrence_ends_the_retries_of_an_older_one(root, tmp_path):
    _retry_job(root, tmp_path, fail_times=1, after=3 * 3600)
    _tick(root, NOW + timedelta(hours=1, seconds=5))  # fails; its retry is 3 hours away
    _tick(root, NOW + timedelta(hours=2, seconds=5))  # the next occurrence comes first
    old, new = sorted(core.runs("flaky", root=root), key=lambda r: r["started_at"])
    assert old["status"] == "failed" and "newer occurrence" in old["detail"]
    assert new["status"] == "ok"
    assert "retry" not in (core.state_store(root).get("flaky") or {})


def test_retry_options_are_checked():
    task = core.command_task([sys.executable, "-c", "pass"])
    when = triggers.build(now=NOW, every="1h")
    for bad in (
        dict(retry=11), dict(retry_after_s=60), dict(no_retry_on=[2]),
        dict(retry=1, no_retry_on=[0]), dict(retry=1, retry_after_s=-1),
        dict(retry_on=[2]), dict(retry=1, retry_on=[0]), dict(retry=1, retry_on=[True]),
        dict(retry=1, retry_on=[2], no_retry_on=[3]),
    ):  # fmt: skip
        with pytest.raises(core.JobError):
            core.make_job("x", trigger=when, task=task, now=NOW, **bad)


def test_count_ends_a_job_after_that_many_runs(root, spawn_inline):
    task = core.command_task([sys.executable, "-c", "pass"])
    core.put_job(
        core.make_job(
            "thrice",
            trigger=triggers.build(now=NOW, every="1h"),
            task=task,
            count=3,
            now=NOW,
        ),
        root=root,
    )
    for hours in range(1, 7):
        core.tick(
            root=root, now=NOW + timedelta(hours=hours, seconds=5), spawn=spawn_inline
        )
    assert len(core.runs("thrice", root=root)) == 3
    job_ = core.get_job("thrice", root=root)
    assert (
        core.job_state(job_, root=root) == "done"
        and core.next_run(job_, root=root) is None
    )


def test_until_ends_a_job_at_that_instant(root, spawn_inline):
    task = core.command_task([sys.executable, "-c", "pass"])
    until = (NOW + timedelta(hours=3, minutes=30)).isoformat()
    core.put_job(
        core.make_job(
            "brief",
            trigger=triggers.build(now=NOW, every="1h"),
            task=task,
            until=until,
            now=NOW,
        ),
        root=root,
    )
    for hours in range(1, 7):
        core.tick(
            root=root, now=NOW + timedelta(hours=hours, seconds=5), spawn=spawn_inline
        )
    assert len(core.runs("brief", root=root)) == 3  # 11:00, 12:00, 13:00; not 14:00
    assert (
        core.job_state(
            core.get_job("brief", root=root), root=root, now=NOW + timedelta(hours=7)
        )
        == "done"
    )


def test_end_conditions_are_checked_and_shown(root, clock):
    task = core.command_task([sys.executable, "-c", "pass"])
    when = triggers.build(now=NOW, every="1h")
    for bad in (dict(count=0), dict(until=(NOW - timedelta(hours=1)).isoformat())):
        with pytest.raises(core.JobError):
            core.make_job("x", trigger=when, task=task, now=NOW, **bad)
    added = tools.add(
        "e",
        command="echo a",
        every="1h",
        count=2,
        until="2099-01-01T00:00",
        dry_run=True,
        root=root,
        clock=clock,
    )
    assert "until" in added["echo"] and "2 runs at most" in added["echo"]


def test_jitter_is_a_stable_spread_per_machine_job_and_occurrence(root):
    task = core.command_task([sys.executable, "-c", "pass"])
    made = core.make_job(
        "j",
        trigger=triggers.build(now=NOW, every="1h"),
        task=task,
        jitter_s=300,
        now=NOW,
    )
    waits = {core._jitter(made, f"k{i}") for i in range(50)}
    assert all(0 <= w < 300 for w in waits) and len(waits) > 40  # spread out
    assert core._jitter(made, "k1") == core._jitter(made, "k1")  # and repeatable
    plain = core.make_job(
        "p", trigger=triggers.build(now=NOW, every="1h"), task=task, now=NOW
    )
    assert core._jitter(plain, "k1") == 0
    with pytest.raises(core.JobError, match="jitter"):
        core.make_job(
            "x",
            trigger=triggers.build(now=NOW, every="1h"),
            task=task,
            jitter_s=99999,
            now=NOW,
        )


def test_a_tick_run_waits_its_jitter(root, monkeypatch):
    waits = []
    monkeypatch.setattr(core.time, "sleep", waits.append)
    task = core.command_task([sys.executable, "-c", "pass"])
    made = core.make_job(
        "j",
        trigger=triggers.build(now=NOW, every="1h"),
        task=task,
        jitter_s=60,
        delay_s=10,
        now=NOW,
    )
    core.put_job(made, root=root)
    core.fire("j", occurrence="k", source="tick", root=root)
    assert len(waits) == 1 and 10 <= waits[0] < 70
    waits.clear()
    core.fire("j", occurrence="m", root=root)  # by hand: no wait
    assert waits == []


def test_overlap_replace_stops_the_previous_run_and_starts_the_new_one(root, tmp_path):
    import subprocess

    script = tmp_path / "slow.py"
    marker = tmp_path / "done"
    began = tmp_path / "began"
    script.write_text(
        f"import time, pathlib\npathlib.Path({str(began)!r}).write_text('x')\ntime.sleep(60)\npathlib.Path({str(marker)!r}).write_text('x')\n"
    )
    task = core.command_task([sys.executable, str(script)])
    core.put_job(
        core.make_job(
            "r",
            trigger=triggers.build(now=NOW, every="1h"),
            task=task,
            overlap="replace",
            now=NOW,
        ),
        root=root,
    )
    first = subprocess.Popen(
        [sys.executable, "-m", "whenthen", "fire", "r", "--occurrence", "a"],
        cwd=os.getcwd(),
        env={**os.environ, "WHENTHEN_DATA_DIR": str(root), "PYTHONPATH": os.getcwd()},
    )
    for _ in range(100):
        if began.exists():  # the task runs, so its fire holds the job's lock
            break
        time.sleep(0.1)
    assert core.running("r", root=root)
    script.write_text("pass\n")  # the replacement finishes at once
    second = core.fire("r", occurrence="b", root=root)
    assert second["status"] == "ok", second
    first.wait(timeout=30)
    assert not marker.exists()  # the first run was stopped before it finished
    assert {
        r["occurrence"] if "occurrence" in r else r.get("key")
        for r in core.runs("r", root=root)
    } >= {"b"}
    assert all(r["status"] != "started" for r in core.runs("r", root=root))


def test_overlap_replace_signals_nothing_for_a_record_a_dead_run_left(root, tmp_path):
    """After a reboot, a stale ``started`` record's pid can be any process of the user's (#48)."""
    import socket
    import subprocess

    task = core.command_task([sys.executable, "-c", "pass"])
    core.put_job(
        core.make_job(
            "r",
            trigger=triggers.build(now=NOW, every="1h"),
            task=task,
            overlap="replace",
            now=NOW,
        ),
        root=root,
    )
    bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        core._write_record("r", "a", {
            "job": "r", "occurrence": "a", "status": "started", "started_at": core.iso(NOW),
            "machine": socket.gethostname(), "pid": bystander.pid,
        }, root=root)  # fmt: skip
        assert not core.running(
            "r", root=root
        )  # its pid is alive, but nobody holds its run's lock (#69)
        assert core.fire("r", occurrence="b", root=root)["status"] == "ok"
        assert bystander.poll() is None  # and it was not signalled
    finally:
        bystander.kill()
        bystander.wait()


def test_overlap_replace_is_accepted_and_others_are_not(root):
    task = core.command_task([sys.executable, "-c", "pass"])
    core.make_job(
        "x",
        trigger=triggers.build(now=NOW, every="1h"),
        task=task,
        overlap="replace",
        now=NOW,
    )
    with pytest.raises(core.JobError, match="overlap"):
        core.make_job(
            "x",
            trigger=triggers.build(now=NOW, every="1h"),
            task=task,
            overlap="kill",
            now=NOW,
        )


def test_catch_up_all_runs_each_missed_occurrence_oldest_first(root, spawn_inline):
    task = core.command_task([sys.executable, "-c", "pass"])
    for name, mode in (("each", "all"), ("last", "latest")):
        core.put_job(
            core.make_job(
                name,
                trigger=triggers.build(now=NOW, every="1h"),
                task=task,
                catch_up=mode,
                now=NOW,
            ),
            root=root,
        )
    for minute in range(5):  # the machine wakes 3.5 hours later and ticks a few times
        core.tick(
            root=root,
            now=NOW + timedelta(hours=3, minutes=30 + minute),
            spawn=spawn_inline,
        )
    keys = lambda n: sorted(r["occurrence"] for r in core.runs(n, root=root))
    assert len(keys("each")) == 3 and len(keys("last")) == 1
    assert keys("each")[-1] == keys("last")[-1]
    with pytest.raises(core.JobError, match="catch_up"):
        core.make_job(
            "x",
            trigger=triggers.build(now=NOW, every="1h"),
            task=task,
            catch_up="some",
            now=NOW,
        )


def test_a_retry_that_could_not_run_does_not_block_the_job(root, spawn_inline):
    """A retry skipped for overlap (or refused, killed, stopped) ends its occurrence's retries (#57)."""
    from whenthen.store import file_lock

    start = core.utcnow().replace(microsecond=0) + timedelta(
        days=1
    )  # after the real clock: a retry's time is real
    core.put_job(core.make_job(
        "j", trigger=triggers.build(now=start, every="10m"), task=core.command_task(["false"]),
        retry=2, retry_after_s=60, now=start,
    ), root=root)  # fmt: skip
    now = start + timedelta(minutes=10)
    core.tick(root=root, now=now, spawn=spawn_inline)  # fails: retrying
    now += timedelta(minutes=1, seconds=5)
    with file_lock(core.lock_path(root, "job.j")):  # another run holds the job
        core.tick(
            root=root, now=now, spawn=spawn_inline
        )  # the retry is skipped for overlap
    now += timedelta(minutes=10)
    fired = core.tick(root=root, now=now, spawn=spawn_inline)["fired"]
    assert [f.get("retry") for f in fired] == [
        None
    ]  # the next occurrence, not the dead retry
    assert core.runs("j", limit=1, root=root)[0]["occurrence"] == fired[0]["occurrence"]


def _spawn_now(o, *, root):
    core.fire(
        o["job"],
        occurrence=o["key"],
        scheduled_for=o["scheduled_for"],
        source="tick",
        root=root,
    )


def test_pause_and_resume_keep_the_count(root):
    t0 = datetime(2026, 12, 7, 9, 0, tzinfo=timezone.utc)
    job = core.make_job(
        "c",
        trigger=triggers.build(now=t0, every="10m"),
        task=core.command_task(["true"]),
        count=2,
        now=t0,
    )
    core.put_job(job, root=root)
    now = t0
    for _ in range(2):
        now += timedelta(minutes=10)
        core.tick(root=root, now=now, spawn=_spawn_now)
    assert core.job_state(job, root=root, now=now) == "done"
    core.set_paused("c", True, root=root, now=now)
    core.set_paused("c", False, root=root, now=now)
    assert core.job_state(job, root=root, now=now) == "done"
    for _ in range(4):
        now += timedelta(minutes=10)
        core.tick(root=root, now=now, spawn=_spawn_now)
    assert len(core.runs("c", limit=50, root=root)) == 2


def test_a_sleep_across_until_still_runs_the_last_occurrence_inside_it(root):
    t = datetime(2026, 12, 7, 6, 0, tzinfo=timezone.utc)
    core.put_job(
        core.make_job(
            "u",
            trigger=triggers.build(now=t, times="09:00", tz="UTC"),
            task=core.command_task(["true"]),
            until="2026-12-09T12:00:00+00:00",
            now=t,
        ),
        root=root,
    )
    fired = core.tick(
        root=root,
        now=datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc),
        spawn=_spawn_now,
    )["fired"]
    assert [f["occurrence"] for f in fired] == ["20261209T090000Z"]
    assert (
        core.tick(
            root=root,
            now=datetime(2026, 12, 10, 10, 1, tzinfo=timezone.utc),
            spawn=_spawn_now,
        )["fired"]
        == []
    )


def test_the_echo_and_next_run_stop_at_the_end_conditions(root):
    r = tools.add("e", command="true", every="1h", count=1, dry_run=True, root=root)
    assert len(r["next"]) == 1 and "then" not in r["echo"]
    now = core.utcnow()
    r = tools.add(
        "f",
        command="true",
        every="1h",
        until=(now + timedelta(minutes=150)).isoformat(timespec="seconds"),
        dry_run=True,
        root=root,
    )
    assert len(r["next"]) == 2
    with pytest.raises(core.JobError, match="never run"):
        tools.add(
            "g",
            command="true",
            every="1h",
            until=(now + timedelta(minutes=2)).isoformat(timespec="seconds"),
            dry_run=True,
            root=root,
        )


def test_catch_up_all_waits_for_the_run_in_progress_instead_of_skipping_the_backlog(
    root,
):
    import threading

    def _fire_now(o, *, root):
        core.fire(
            o["job"],
            occurrence=o["key"],
            scheduled_for=o["scheduled_for"],
            source="tick",
            root=root,
        )

    t0 = datetime(2026, 12, 7, 0, 0, tzinfo=timezone.utc)
    core.put_job(
        core.make_job(
            "h",
            trigger=triggers.build(now=t0, every="1h"),
            task=core.command_task(["sleep", "1.5"]),
            catch_up="all",
            now=t0,
        ),
        root=root,
    )
    threads = []

    def spawn(o, *, root):
        t = threading.Thread(target=_fire_now, args=(o,), kwargs={"root": root})
        t.start()
        threads.append(t)

    now = t0 + timedelta(hours=4, minutes=5)
    for _ in range(14):
        core.tick(root=root, now=now, spawn=spawn)
        now += timedelta(minutes=1)
        time.sleep(0.5)
    for t in threads:
        t.join()
    statuses = [r["status"] for r in core.runs("h", limit=50, root=root)]
    assert "skipped_overlap" not in statuses and statuses.count("ok") == 4


def test_catch_up_all_drops_everything_beyond_the_grace_in_one_step(root):
    t0 = datetime(2026, 12, 7, tzinfo=timezone.utc)
    core.put_job(
        core.make_job(
            "m",
            trigger=triggers.build(now=t0, every="3m"),
            task=core.command_task(["true"]),
            catch_up="all",
            misfire_grace_s=300,
            now=t0,
        ),
        root=root,
    )
    fired = []
    now = t0 + timedelta(days=1)
    out = core.tick(root=root, now=now, spawn=lambda o, root: fired.append(o))
    assert len(out["missed"]) == 1 and fired == []  # one record, the whole day dropped
    out = core.tick(
        root=root, now=now + timedelta(minutes=1), spawn=lambda o, root: fired.append(o)
    )
    assert len(fired) == 1  # and the very next tick runs an occurrence inside the grace


def test_catch_up_all_needs_gaps_of_two_ticks(root):
    t0 = datetime(2026, 12, 7, tzinfo=timezone.utc)
    with pytest.raises(core.JobError, match="one missed occurrence per tick"):
        core.make_job(
            "x",
            trigger=triggers.build(now=t0, every="1m"),
            task=core.command_task(["true"]),
            catch_up="all",
            now=t0,
        )
    core.make_job(
        "x",
        trigger=triggers.build(now=t0, every="2m"),
        task=core.command_task(["true"]),
        catch_up="all",
        now=t0,
    )


def test_a_delay_and_jitter_must_be_shorter_than_the_gap_between_runs(root):
    t0 = datetime(2026, 12, 7, tzinfo=timezone.utc)
    task = core.command_task(["true"])
    every = lambda e: triggers.build(now=t0, every=e)  # noqa: E731
    with pytest.raises(core.JobError, match="at most half"):
        core.make_job("a", trigger=every("1m"), task=task, jitter_s=600, now=t0)
    with pytest.raises(core.JobError, match="at most half"):
        core.make_job(
            "b", trigger=every("1m"), task=task, delay_s=20, jitter_s=20, now=t0
        )
    core.make_job("c", trigger=every("1m"), task=task, delay_s=22, jitter_s=5, now=t0)
    core.make_job(
        "c2", trigger=every("1m"), task=task, jitter_s=600, overlap="allow", now=t0
    )
    core.make_job("d", trigger=every("1h"), task=task, jitter_s=600, now=t0)
    core.make_job(
        "e",
        trigger=triggers.build(now=t0, at="2026-12-08T10:00"),
        task=task,
        jitter_s=600,
        now=t0,
    )  # one run: no gap


def _stale_started(root, name, key, pid):
    import socket

    core._write_record(name, key, {
        "job": name, "occurrence": key, "status": "started", "started_at": core.iso(NOW),
        "machine": socket.gethostname(), "pid": pid,
    }, root=root)  # fmt: skip


def test_a_stale_started_record_with_a_reused_pid_does_not_stop_a_catch_up_all_job(
    root, spawn_inline
):
    """#69: a record a dead run left names a pid that is alive; the job must still be claimed."""
    import subprocess

    bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    try:
        t0 = datetime(2026, 12, 7, tzinfo=timezone.utc)
        core.put_job(core.make_job("h", trigger=triggers.build(now=t0, every="1h"),
                     task=core.command_task(["true"]), catch_up="all", now=t0), root=root)  # fmt: skip
        _stale_started(root, "h", "stale", bystander.pid)
        now = t0 + timedelta(hours=3, minutes=5)
        for _ in range(3):
            core.tick(root=root, now=now, spawn=spawn_inline)
            now += timedelta(hours=1)
        ran = {r["occurrence"] for r in core.runs("h", root=root)}
        assert {"20261207T010000Z", "20261207T020000Z", "20261207T030000Z"} <= ran, ran
    finally:
        bystander.kill()
        bystander.wait()


def test_a_retry_whose_attempt_died_is_dropped_even_when_its_pid_is_reused(root):
    """#69 part 2: the retry's record says started with a live, unrelated pid and no lock is held."""
    import subprocess

    bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    try:
        t0 = datetime(2026, 12, 7, tzinfo=timezone.utc)
        core.put_job(core.make_job("h", trigger=triggers.build(now=t0, every="1h"),
                     task=core.command_task(["true"]), now=t0), root=root)  # fmt: skip
        _stale_started(root, "h", "k", bystander.pid)
        assert core._retry_ended("h", {"key": "k"}, root=root)
        with file_lock(
            core.run_lock_path(root, "h", "k")
        ):  # but while its lock is held, the attempt is alive
            assert not core._retry_ended("h", {"key": "k"}, root=root)
    finally:
        bystander.kill()
        bystander.wait()


def test_a_delay_and_jitter_must_also_be_shorter_than_the_gap_with_overlap_replace(
    root,
):
    """#70: with replace the next occurrence stops a run that is still waiting."""
    t0 = datetime(2026, 12, 7, tzinfo=timezone.utc)
    task = core.command_task(["true"])
    every = triggers.build(now=t0, every="1m")
    for kw in ({"jitter_s": 600}, {"delay_s": 90}):
        with pytest.raises(core.JobError, match="at most half"):
            core.make_job(
                "x", trigger=every, task=task, overlap="replace", now=t0, **kw
            )
    core.make_job("ok", trigger=every, task=task, overlap="replace", delay_s=20, now=t0)
    core.make_job(
        "ok2", trigger=every, task=task, overlap="allow", jitter_s=600, now=t0
    )


def test_overlapping_allow_runs_each_count_as_going_while_they_last(root):
    """Review of #71: the second of two overlapping runs holds no job lock, but its own."""
    import subprocess

    t0 = datetime(2026, 12, 7, tzinfo=timezone.utc)
    task = core.command_task([sys.executable, "-c", "import time; time.sleep(8)"])
    core.put_job(
        core.make_job(
            "o",
            trigger=triggers.build(now=t0, every="1h"),
            task=task,
            overlap="allow",
            now=t0,
        ),
        root=root,
    )
    env = {**os.environ, "WHENTHEN_DATA_DIR": str(root), "PYTHONPATH": os.getcwd()}
    procs = [
        subprocess.Popen(
            [sys.executable, "-m", "whenthen", "fire", "o", "--occurrence", k], env=env
        )
        for k in ("one", "two")
    ]
    try:
        for _ in range(100):
            if (
                len([r for r in core.runs("o", root=root) if r["status"] == "started"])
                == 2
            ):
                break
            time.sleep(0.1)
        assert {r["status"] for r in core.runs("o", root=root)} == {"started"}
        assert core.running("o", root=root)
    finally:
        for pr in procs:
            pr.kill()
            pr.wait()


def test_replace_signals_the_live_run_not_a_newer_stale_record_s_reused_pid(
    root, tmp_path
):
    import subprocess

    started = tmp_path / "go"
    script = f"import pathlib,time; pathlib.Path({str(started)!r}).write_text('x'); time.sleep(60)"
    t0 = datetime(2026, 12, 7, tzinfo=timezone.utc)
    task = core.command_task([sys.executable, "-c", script])
    core.put_job(
        core.make_job(
            "r",
            trigger=triggers.build(now=t0, every="1h"),
            task=task,
            overlap="replace",
            now=t0,
        ),
        root=root,
    )
    env = {**os.environ, "WHENTHEN_DATA_DIR": str(root), "PYTHONPATH": os.getcwd()}
    live = subprocess.Popen(
        [sys.executable, "-m", "whenthen", "fire", "r", "--occurrence", "live"], env=env
    )
    bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        for _ in range(100):
            if started.exists():
                break
            time.sleep(0.1)
        time.sleep(0.5)
        _stale_started(root, "r", "stale-newer", bystander.pid)
        core._stop_previous("r", root=root)
        assert live.wait(timeout=30) is not None
        assert bystander.poll() is None  # the bystander was not signalled
    finally:
        for pr in (live, bystander):
            pr.kill()
            pr.wait()


@pytest.mark.parametrize(
    "retry",
    [
        {"at": "2026-12-07T09:00:00+00:00", "attempt": 2},
        {"key": "k", "attempt": 2},
        {"key": "k", "at": "soon"},
        {"key": 3, "at": "2026-12-07T09:00:00+00:00"},
    ],
)
def test_a_damaged_retry_entry_is_dropped_and_the_job_runs(root, retry):
    """A retry entry without a text key or a readable time is dropped, not raised on every tick (#96)."""
    t0 = datetime(2026, 12, 7, 9, 0, tzinfo=timezone.utc)
    core.put_job(
        core.make_job(
            "j",
            trigger=triggers.build(now=t0, every="10m"),
            task=core.command_task(["true"]),
            now=t0,
        ),
        root=root,
    )
    core.state_store(root)["j"] = {"retry": retry}
    found = core.tick(
        root=root, now=t0 + timedelta(minutes=10), spawn=lambda o, *, root: None
    )
    assert found["errors"] == [] and [f["job"] for f in found["fired"]] == ["j"]


def test_a_run_is_still_going_after_the_host_name_changes(root, monkeypatch):
    """A record names the stable machine, so a network that renames the host does not end a live run (#94)."""
    record = {"job": "j", "occurrence": "k", "status": "started", "pid": os.getpid()}
    monkeypatch.setattr(
        core, "this_machine", lambda: "stable-name"
    )  # macOS LocalHostName
    monkeypatch.setattr(core.socket, "gethostname", lambda: "renamed-by-dhcp.example")
    record["machine"] = "stable-name"
    with file_lock(core.run_lock_path(root, "j", "k")):
        assert core._in_flight(record, root=root)


def test_a_run_record_names_the_stable_machine(root):
    core.put_job(
        core.make_job(
            "m",
            trigger=triggers.build(now=core.utcnow(), every="10m"),
            task=core.command_task(["true"]),
        ),
        root=root,
    )
    assert core.fire("m", root=root)["machine"] == core.this_machine()


def test_a_retry_that_prints_nothing_does_not_show_the_earlier_last_line(
    root, tmp_path
):
    counter = tmp_path / "n"
    counter.write_text("0")
    script = (
        f"import sys; p={str(counter)!r}; n=int(open(p).read())+1; open(p,'w').write(str(n))\n"
        "if n == 1: print('first attempt says boom'); sys.exit(1)\n"
        "sys.exit(1)"
    )
    made = core.make_job(
        "quiet", trigger=triggers.build(now=NOW, every="1h"),
        task=core.command_task([sys.executable, "-c", script]), now=NOW, retry=1, retry_after_s=60,
    )  # fmt: skip
    core.put_job(made, root=root)
    t = NOW + timedelta(hours=1, seconds=5)
    _tick(root, t)
    (first,) = core.runs("quiet", root=root)
    assert first["last_line"] == "first attempt says boom"
    _tick(root, t + timedelta(seconds=130))
    (final,) = core.runs("quiet", root=root)
    assert final["status"] == "failed" and len(final["attempts"]) == 2
    assert final["last_line"] == ""  # the retry printed nothing


def test_a_retry_that_fails_to_run_shows_nothing_of_the_attempt_before_it(
    root, tmp_path, monkeypatch
):
    _retry_job(root, tmp_path, fail_times=9)
    t = NOW + timedelta(hours=1, seconds=5)
    _tick(root, t)
    (first,) = core.runs("flaky", root=root)
    assert (
        first["status"] == "retrying" and first["exit_code"] == 1 and first["ended_at"]
    )

    def boom(*a, **k):
        raise RuntimeError("could not start")

    monkeypatch.setattr(core, "run_command", boom)
    _tick(root, t + timedelta(seconds=130))
    (final,) = core.runs("flaky", root=root)
    assert final["status"] == "error" and "could not start" in final["detail"]
    assert final.get("exit_code") is None  # not the earlier attempt's 1
    for key in ("ended_at", "duration_s", "last_line", "retry_at"):
        assert key not in final, key
    first_try, second_try = final["attempts"]  # what attempt 1 did is still there
    assert first_try["attempt"] == 1 and first_try["exit_code"] == 1
    assert second_try["attempt"] == 2 and second_try["status"] == "error"
    assert second_try["started_at"] and second_try["ended_at"]


def test_tail_reads_from_the_start_when_the_log_shrank(tmp_path):
    log = tmp_path / "a.log"
    log.write_text("short\n")
    assert core.tail(log, since=500) == "short"
    assert core._log_end(log, 100, since=500) == "short\n"


def _event_retry_job(root, tmp_path):
    """An event job that fails once (counted in a file), then succeeds; one retry allowed."""
    counter = tmp_path / "n"
    counter.write_text("0")
    script = (
        f"import sys; p={str(counter)!r}; n=int(open(p).read())+1; open(p,'w').write(str(n)); "
        "sys.exit(1 if n == 1 else 0)"
    )
    made = core.make_job(
        "evt", trigger=triggers.build(now=NOW, on_event="e"),
        task=core.command_task([sys.executable, "-c", script]), now=NOW, retry=1, retry_after_s=60,
    )  # fmt: skip
    core.put_job(made, root=root)
    return counter


def test_a_busy_retry_keeps_its_occurrences_record(root, tmp_path):
    """A retry that finds the job's lock taken puts back the record it found (#114)."""
    counter = _event_retry_job(root, tmp_path)
    first = core.fire("evt", occurrence="e-1", source="hook", root=root, now=NOW)
    assert first["status"] == "retrying" and len(first["attempts"]) == 1
    assert (
        core.state_store(root).get("evt")["retry"]["key"] == "e-1"
    )  # the tick holds it
    with file_lock(lock_path(root, "job.evt")):
        busy = core.fire(
            "evt", occurrence="e-1", source="hook", attempt=2, root=root, now=NOW
        )
    assert (busy["status"], busy["recorded"]) == ("busy", True)
    (kept,) = core.runs("evt", root=root)
    assert kept["status"] == "retrying" and kept["attempts"] == first["attempts"]
    assert counter.read_text() == "1"  # the retry did not run
    done = core.fire(
        "evt", occurrence="e-1", source="hook", attempt=2, root=root, now=NOW
    )
    assert done["status"] == "ok" and [a["attempt"] for a in done["attempts"]] == [1, 2]


def test_a_busy_retry_is_started_again_by_a_later_tick(root, tmp_path, spawn_inline):
    counter = _event_retry_job(root, tmp_path)
    core.fire("evt", occurrence="e-1", source="hook", root=root, now=NOW)
    due = NOW + timedelta(minutes=2)
    with file_lock(lock_path(root, "job.evt")):
        core.tick(
            root=root, now=due, spawn=spawn_inline
        )  # the retry finds the job busy
    assert core.runs("evt", root=root)[0]["status"] == "retrying"
    later = due + timedelta(seconds=core.UNSTARTED_SECONDS + 1)  # its claim has lapsed
    core.tick(root=root, now=later, spawn=spawn_inline)
    (final,) = core.runs("evt", root=root)
    assert final["status"] == "ok" and counter.read_text() == "2"


def test_a_busy_retry_that_a_newer_occurrence_superseded_ends(
    root, tmp_path, monkeypatch
):
    """The run holding the lock is a newer occurrence: it took the retry away, so the retry ends.

    Between the retry's interim `started` record and its lock probe, event e-2 starts: its
    supersede skips e-1's record (not `retrying` then) and drops the tick's retry. Putting
    back `retrying` would leave a retry that nothing ever starts.
    """
    counter = _event_retry_job(root, tmp_path)
    core.fire("evt", occurrence="e-1", source="hook", root=root, now=NOW)
    write = core._write_record

    def newer_starts(name, key, record, *, root, **kw):
        write(name, key, record, root=root, **kw)
        if key == "e-1" and record.get("status") == "started":
            core._supersede_retries(
                "evt", but="e-2", root=root
            )  # what e-2's start does

    monkeypatch.setattr(core, "_write_record", newer_starts)
    with file_lock(lock_path(root, "job.evt")):  # e-2 holds the job's lock
        busy = core.fire(
            "evt", occurrence="e-1", source="hook", attempt=2, root=root, now=NOW
        )
    monkeypatch.setattr(core, "_write_record", write)
    (ended,) = core.runs("evt", root=root)
    assert (
        busy["status"] == ended["status"] == "failed"
        and "newer occurrence" in ended["detail"]
    )
    assert [a["attempt"] for a in ended["attempts"]] == [
        1
    ] and counter.read_text() == "1"
    assert "retry" not in core.state_store(root).get("evt")


def test_a_supersede_right_after_the_write_back_still_ends_the_retry(
    root, tmp_path, monkeypatch
):
    """Round 2 of the review: the newer occurrence's supersede lands just before the write-back."""
    counter = _event_retry_job(root, tmp_path)
    core.fire("evt", occurrence="e-1", source="hook", root=root, now=NOW)
    write, interim = core._write_record, []

    def newer_starts_late(name, key, record, *, root, **kw):
        if key == "e-1" and record.get("status") == "retrying" and interim:
            # e-2's start, just before `retrying` is put back: it skips e-1's record (still
            # `started`) and drops the retry
            core._supersede_retries("evt", but="e-2", root=root)
        write(name, key, record, root=root, **kw)
        if key == "e-1" and record.get("status") == "started":
            interim.append(record)

    monkeypatch.setattr(core, "_write_record", newer_starts_late)
    with file_lock(lock_path(root, "job.evt")):  # e-2 holds the job's lock
        core.fire("evt", occurrence="e-1", source="hook", attempt=2, root=root, now=NOW)
    monkeypatch.setattr(core, "_write_record", write)
    (ended,) = core.runs("evt", root=root)
    assert ended["status"] == "failed" and "newer occurrence" in ended["detail"]
    assert (
        "retry" not in core.state_store(root).get("evt") and counter.read_text() == "1"
    )


def test_a_first_record_is_the_occurrence_keys_and_an_attempts(root, monkeypatch):
    """A key of a first record that a retry would neither keep nor write again would be lost."""
    job(root, "k", "print('x')", now=NOW, every="1h")
    seen = {}
    claim = core._claim

    def spy(name, key, record, *, root):
        seen.update(record)
        return claim(name, key, record, root=root)

    monkeypatch.setattr(core, "_claim", spy)
    core.fire("k", occurrence="2026-12-02T11:00:00Z", scheduled_for="2026-12-02T11:00:00Z",
              source="tick", root=root, now=NOW + timedelta(hours=1))  # fmt: skip
    attempt_keys = set(core._attempt_part(core.get_job("k", root=root)))
    assert set(seen) and set(seen) <= core._OCCURRENCE_KEYS | attempt_keys
    assert not core._OCCURRENCE_KEYS & attempt_keys  # each key has one owner


def _first_attempt_fails(root, tmp_path):
    """The flaky job's first attempt, failed and waiting for its retry; returns the retry's time."""
    _retry_job(root, tmp_path, fail_times=9)
    t = NOW + timedelta(hours=1, seconds=5)
    _tick(root, t)
    (first,) = core.runs("flaky", root=root)
    assert first["status"] == "retrying"
    return t + timedelta(seconds=130)


def test_a_retry_that_fails_after_its_command_ran_keeps_the_commands_exit_code(
    root, tmp_path, monkeypatch
):
    """An exception once the command has returned (reading its output) keeps the attempt's code (#115)."""
    retry_at = _first_attempt_fails(root, tmp_path)

    def boom(*a, **k):
        raise RuntimeError("could not read the output")

    monkeypatch.setattr(core.agents, "read_run", boom)
    _tick(root, retry_at)
    (final,) = core.runs("flaky", root=root)
    assert final["status"] == "error" and "could not read the output" in final["detail"]
    first_try, second_try = final["attempts"]
    assert first_try["exit_code"] == 1 and second_try["attempt"] == 2
    assert (
        second_try["exit_code"] == 1 and second_try["ended_at"]
    )  # the command did run


def _refused_task(monkeypatch):
    current = core.agents.current
    monkeypatch.setattr(
        core.agents, "current", lambda t: {**current(t), "refused": "tools refused"}
    )


def _changed_script(monkeypatch):
    monkeypatch.setattr(
        core, "_script_changed", lambda task: "the script changed since it was added"
    )


def _unreadable_env(monkeypatch):
    def unreadable(*a, **k):
        raise OSError(13, "Permission denied")

    monkeypatch.setattr(core, "task_environment", unreadable)


def _stopped(monkeypatch):
    def stop(*a, **k):
        raise core._Stopped(15)

    monkeypatch.setattr(core, "run_command", stop)


@pytest.mark.parametrize(
    ("make", "status", "detail"),
    [
        (_refused_task, "error", "tools refused"),
        (_changed_script, "error", "the script changed"),
        (_unreadable_env, "error", "Permission denied"),
        (_stopped, "interrupted", "told to stop"),
    ],
    ids=["refused", "script-changed", "env-unreadable", "interrupted"],
)
def test_a_retry_that_ends_before_its_command_has_its_own_entry(
    root, tmp_path, monkeypatch, make, status, detail
):
    retry_at = _first_attempt_fails(root, tmp_path)
    make(monkeypatch)
    _tick(root, retry_at)
    (final,) = core.runs("flaky", root=root)
    assert final["status"] == status and detail in final["detail"]
    assert final.get("exit_code") is None  # not the first attempt's 1
    first_try, second_try = final["attempts"]
    assert first_try["exit_code"] == 1
    assert (second_try["attempt"], second_try["status"]) == (2, status)
    assert "exit_code" not in second_try and second_try["ended_at"]
    _tick(root, retry_at + timedelta(seconds=core.UNSTARTED_SECONDS + 1))
    assert "retry" not in core.state_store(root).get("flaky")  # the next tick ends it
    assert (
        len(core.runs("flaky", root=root)[0]["attempts"]) == 2
    )  # without running it again


def test_a_retry_of_a_recurring_job_that_finds_it_busy_is_skipped_with_its_own_entry(
    root, tmp_path
):
    retry_at = _first_attempt_fails(root, tmp_path)
    with file_lock(lock_path(root, "job.flaky")):
        _tick(root, retry_at)
    (final,) = core.runs("flaky", root=root)
    assert final["status"] == "skipped_overlap" and final.get("exit_code") is None
    assert [(a["attempt"], a["status"]) for a in final["attempts"]] == [
        (1, "failed"),
        (2, "skipped_overlap"),
    ]


def _counting_event_job(root, tmp_path, *, fail_on):
    """An event job that fails on the runs numbered in ``fail_on`` (counted in a file)."""
    counter = tmp_path / "n"
    counter.write_text("0")
    script = (
        f"import sys; p={str(counter)!r}; n=int(open(p).read())+1; open(p,'w').write(str(n)); "
        f"sys.exit(1 if n in {sorted(fail_on)!r} else 0)"
    )
    made = core.make_job(
        "evt", trigger=triggers.build(now=NOW, on_event="e"),
        task=core.command_task([sys.executable, "-c", script]), now=NOW, retry=1, retry_after_s=60,
    )  # fmt: skip
    core.put_job(made, root=root)
    return counter


def _record(root, key):
    return next(r for r in core.runs("evt", root=root) if r["occurrence"] == key)


def test_a_run_that_ends_keeps_another_occurrences_retry(root, tmp_path, monkeypatch):
    """#121: e-2's supersede ran before e-1 failed; e-2 ending ok must not drop e-1's retry."""
    counter = _counting_event_job(root, tmp_path, fail_on={1})
    supersede = core._supersede_retries
    monkeypatch.setattr(core, "_supersede_retries", lambda *a, **k: None)  # it ran earlier
    core.fire("evt", occurrence="e-1", source="hook", root=root, now=NOW)
    assert _record(root, "e-1")["status"] == "retrying"
    second = core.fire("evt", occurrence="e-2", source="hook", root=root, now=NOW)
    monkeypatch.setattr(core, "_supersede_retries", supersede)
    assert second["status"] == "ok"
    assert core.state_store(root).get("evt")["retry"]["key"] == "e-1"  # still there
    done = core.tick(root=root, now=NOW + timedelta(minutes=2), spawn=_inline_at(NOW))
    assert done["fired"][0]["retry"] == 2
    assert _record(root, "e-1")["status"] == "ok" and counter.read_text() == "3"
    assert "retry" not in core.state_store(root).get("evt")


def test_a_run_that_sets_its_retry_ends_the_one_it_replaces(root, tmp_path, monkeypatch):
    """#121: e-2 fails too and takes the job's one retry: e-1's record must not stay ``retrying``."""
    counter = _counting_event_job(root, tmp_path, fail_on={1, 2})
    monkeypatch.setattr(core, "_supersede_retries", lambda *a, **k: None)  # it ran earlier
    core.fire("evt", occurrence="e-1", source="hook", root=root, now=NOW)
    second = core.fire("evt", occurrence="e-2", source="hook", root=root, now=NOW)
    assert second["status"] == "retrying"
    ended = _record(root, "e-1")
    assert ended["status"] == "failed" and "replaced this one's" in ended["detail"]
    assert core.state_store(root).get("evt")["retry"]["key"] == "e-2"
    assert counter.read_text() == "2"


def test_a_run_that_sets_its_own_retry_again_ends_nothing(root, tmp_path):
    """A retry that fails again replaces its own retry: its record stays one occurrence's."""
    counter = _counting_event_job(root, tmp_path, fail_on={1, 2})
    made = core.get_job("evt", root=root)
    made["policy"]["retry"] = 2
    core.put_job(made, replace=True, root=root)
    core.fire("evt", occurrence="e-1", source="hook", root=root, now=NOW)
    again = core.fire("evt", occurrence="e-1", source="hook", attempt=2, root=root, now=NOW)
    assert again["status"] == "retrying" and [a["attempt"] for a in again["attempts"]] == [1, 2]
    assert core.state_store(root).get("evt")["retry"]["attempt"] == 3
    assert counter.read_text() == "2"


def _inline_at(when):
    def spawn(occurrence, *, root):
        return core.fire(
            occurrence["job"], occurrence=occurrence["key"], scheduled_for=occurrence["scheduled_for"],
            source="tick", coalesced=occurrence["coalesced"], attempt=occurrence.get("attempt", 1),
            root=root, now=when,
        )  # fmt: skip

    return spawn


def test_a_retry_that_stays_busy_is_given_up_after_its_respawns(root, tmp_path):
    """#121: a lock held by something that never ends must not restart the retry forever."""
    counter = _counting_event_job(root, tmp_path, fail_on={1})
    core.fire("evt", occurrence="e-1", source="hook", root=root, now=NOW)
    t = NOW + timedelta(minutes=2)
    lapse = timedelta(seconds=core.UNSTARTED_SECONDS + 1)
    with file_lock(lock_path(root, "job.evt")):
        first = core.tick(root=root, now=t, spawn=_inline_at(t))  # the first start: busy
        assert first["fired"][0]["retry"] == 2
        for n in range(1, core.MAX_RESPAWNS + 1):
            t += lapse
            again = core.tick(root=root, now=t, spawn=_inline_at(t))
            assert again["fired"][0]["retry"] == 2
            assert core.state_store(root).get("evt")["retry"]["respawns"] == n
        t += lapse
        last = core.tick(root=root, now=t, spawn=_inline_at(t))
    assert last["fired"] == [] and last["missed"] == []
    assert last["given_up"] == [{"job": "evt", "occurrence": "e-1", "retry": 2}]
    ended = _record(root, "e-1")
    assert ended["status"] == "failed" and "never ran" in ended["detail"]
    assert "retry" not in core.state_store(root).get("evt")
    assert counter.read_text() == "1"  # the retry never ran
    t += lapse
    assert core.tick(root=root, now=t, spawn=_inline_at(t))["fired"] == []


def test_a_retry_whose_attempt_is_running_is_never_given_up(root, tmp_path):
    """A claim lapses under a long attempt: the restart is a duplicate, not a respawn to count."""
    _counting_event_job(root, tmp_path, fail_on={1})
    core.fire("evt", occurrence="e-1", source="hook", root=root, now=NOW)
    state = core.state_store(root)
    entry = state.get("evt")
    claimed = NOW + timedelta(minutes=1)
    state["evt"] = {
        **entry,
        "retry": {**entry["retry"], "claimed_at": core.iso(claimed), "respawns": core.MAX_RESPAWNS},
    }
    running = {**_record(root, "e-1"), "status": "started", "pid": os.getpid(),
               "machine": core.this_machine()}  # fmt: skip
    core._write_record("evt", "e-1", running, root=root)
    started = []
    t = claimed + timedelta(seconds=core.UNSTARTED_SECONDS + 1)
    with file_lock(core.run_lock_path(root, "evt", "e-1")):
        out = core.tick(root=root, now=t, spawn=lambda occ, *, root: started.append(occ))
        assert _record(root, "e-1")["status"] == "started"  # read while it still runs
    assert out["given_up"] == [] and len(started) == 1
    assert core.state_store(root).get("evt")["retry"]["respawns"] == core.MAX_RESPAWNS


def _in_flight_run(root, key):
    """A run record of ``key`` that is going on now: ``started``, this process, its lock to hold."""
    record = {"job": "evt", "occurrence": key, "status": "started", "pid": os.getpid(),
              "machine": core.this_machine(), "started_at": core.iso(NOW)}  # fmt: skip
    core._write_record("evt", key, record, root=root)
    return file_lock(core.run_lock_path(root, "evt", key))


def test_a_busy_retry_waits_uncounted_while_a_run_of_the_job_goes_on(root, tmp_path):
    """Round 1 of #121's review: a long run that is working normally must not give the retry up."""
    counter = _counting_event_job(root, tmp_path, fail_on={1})
    core.fire("evt", occurrence="e-1", source="hook", root=root, now=NOW)
    t = NOW + timedelta(minutes=2)
    lapse = timedelta(seconds=core.UNSTARTED_SECONDS + 1)
    with _in_flight_run(root, "e-2"), file_lock(lock_path(root, "job.evt")):
        assert core.tick(root=root, now=t, spawn=_inline_at(t))["fired"][0]["retry"] == 2
        for _ in range(core.MAX_RESPAWNS + 3):
            t += lapse
            out = core.tick(root=root, now=t, spawn=_inline_at(t))
            assert out["fired"] == [] and out["given_up"] == []
        assert "respawns" not in core.state_store(root).get("evt")["retry"]
    t += lapse  # e-2 has ended (its record is read as interrupted now): the retry runs
    assert core.tick(root=root, now=t, spawn=_inline_at(t))["fired"][0]["retry"] == 2
    assert _record(root, "e-1")["status"] == "ok" and counter.read_text() == "2"


def test_a_retry_replaced_while_its_attempt_waits_for_the_lock_still_ends(
    root, tmp_path, monkeypatch
):
    """Round 1 of #121's review: e-1's attempt 2 (interim ``started``) finds the job busy while
    e-2 sets its own retry. Between e-2's two steps (the state, the other's record), e-1 writes
    ``retrying`` back and reads the state, as ``_fire``'s busy path does. Whatever the order of
    e-2's steps, one of the two reads must see the other's write, so e-1 ends.
    """
    _counting_event_job(root, tmp_path, fail_on={1})
    core.fire("evt", occurrence="e-1", source="hook", root=root, now=NOW)
    retrying = _record(root, "e-1")
    core._write_record("evt", "e-1", {**retrying, "status": "started"}, root=root)
    e2 = {"key": "e-2", "attempt": 2, "scheduled_for": None, "at": core.iso(NOW)}
    read, state_set, done = core._read_record, core._set_retry, []

    def e1_busy_tail():
        # _fire's busy path for a retry: `retrying` back first, then the state
        core._write_record("evt", "e-1", retrying, root=root)
        pending = core._state_of(core.state_store(root), "evt").get("retry")
        if not (isinstance(pending, dict) and pending.get("key") == "e-1"):
            core._write_record("evt", "e-1", core._superseded(retrying), root=root)

    def after_first_step():
        if not done:
            done.append(1)
            e1_busy_tail()

    def read_then(path):
        found = read(path)
        after_first_step()
        return found

    def set_then(name, pending, *, root):
        state_set(name, pending, root=root)
        after_first_step()

    monkeypatch.setattr(core, "_read_record", read_then)
    monkeypatch.setattr(core, "_set_retry", set_then)
    core._replace_retry("evt", e2, root=root)
    monkeypatch.setattr(core, "_read_record", read)
    monkeypatch.setattr(core, "_set_retry", state_set)
    assert done and _record(root, "e-1")["status"] == "failed"
    assert core.state_store(root).get("evt")["retry"]["key"] == "e-2"


def test_a_give_up_leaves_a_retry_that_replaced_the_one_given_up(root, tmp_path, monkeypatch):
    """Round 1: e-2 sets its retry between the tick's read and the give-up: e-2's stays."""
    _counting_event_job(root, tmp_path, fail_on={1})
    core.fire("evt", occurrence="e-1", source="hook", root=root, now=NOW)
    pending = core.state_store(root).get("evt")["retry"]
    core._set_retry("evt", {**pending, "key": "e-2"}, root=root)  # e-2's, set meanwhile
    core._give_up_retry("evt", pending, root=root)
    assert core.state_store(root).get("evt")["retry"]["key"] == "e-2"
    assert _record(root, "e-1")["status"] == "failed"


@pytest.mark.parametrize("respawns", [-50, "3", True, 2.5, None])
def test_a_damaged_respawn_count_reads_as_none(respawns):
    assert core._respawns({"respawns": respawns}) == 0


def test_a_dead_run_s_record_does_not_make_a_busy_retry_wait_forever(root, tmp_path):
    """Round 2: a ``started`` record whose run is gone is no run; the lock's holder is not one."""
    _counting_event_job(root, tmp_path, fail_on={1})
    core.fire("evt", occurrence="e-1", source="hook", root=root, now=NOW)
    dead = {"job": "evt", "occurrence": "e-2", "status": "started", "pid": 2**22 + 1,
            "machine": core.this_machine(), "started_at": core.iso(NOW)}  # fmt: skip
    core._write_record("evt", "e-2", dead, root=root)
    t = NOW + timedelta(minutes=2)
    lapse = timedelta(seconds=core.UNSTARTED_SECONDS + 1)
    with file_lock(lock_path(root, "job.evt")):
        core.tick(root=root, now=t, spawn=_inline_at(t))
        for _ in range(core.MAX_RESPAWNS + 1):
            t += lapse
            out = core.tick(root=root, now=t, spawn=_inline_at(t))
    assert out["given_up"] == [{"job": "evt", "occurrence": "e-1", "retry": 2}]


def test_under_replace_a_busy_retry_is_counted(root, tmp_path, monkeypatch):
    """``replace`` stops a run rather than wait for it: a retry that still finds the lock taken counts."""
    _counting_event_job(root, tmp_path, fail_on={1})
    made = core.get_job("evt", root=root)
    made["policy"]["overlap"] = "replace"
    core.put_job(made, replace=True, root=root)
    monkeypatch.setattr(core, "REPLACE_WAIT_S", 0.0)
    core.fire("evt", occurrence="e-1", source="hook", root=root, now=NOW)
    t = NOW + timedelta(minutes=2)
    lapse = timedelta(seconds=core.UNSTARTED_SECONDS + 1)
    with _in_flight_run(root, "e-2"), file_lock(lock_path(root, "job.evt")):
        core.tick(root=root, now=t, spawn=_inline_at(t))
        for _ in range(core.MAX_RESPAWNS + 1):
            t += lapse
            out = core.tick(root=root, now=t, spawn=_inline_at(t))
    assert out["given_up"] == [{"job": "evt", "occurrence": "e-1", "retry": 2}]


def test_an_ended_retry_s_drop_leaves_a_retry_set_meanwhile(root, tmp_path, monkeypatch):
    """Verification of #121: the tick drops an ended retry by its own key, not whatever is there."""
    _counting_event_job(root, tmp_path, fail_on={1})
    core.fire("evt", occurrence="e-1", source="hook", root=root, now=NOW)
    core._write_record("evt", "e-1", {**_record(root, "e-1"), "status": "failed"}, root=root)
    ended = core._retry_ended

    def e2_sets_its_retry_meanwhile(name, pending, *, root):
        found = ended(name, pending, root=root)
        core._set_retry("evt", {**pending, "key": "e-2"}, root=root)
        return found

    monkeypatch.setattr(core, "_retry_ended", e2_sets_its_retry_meanwhile)
    core.tick(root=root, now=NOW + timedelta(seconds=30), spawn=_inline_at(NOW))
    assert core.state_store(root).get("evt")["retry"]["key"] == "e-2"


# whenthen#122: retry records say what happened


def test_an_agent_error_on_exit_0_makes_the_attempt_entry_failed_too(
    root, tmp_path, monkeypatch
):
    """Its entry stayed `ok` while the record said `retrying`; a newer occurrence then ended
    the record as `ok` and the success ping went out for a run that failed."""
    _retry_job(root, tmp_path, fail_times=0)  # the command exits 0 every time
    monkeypatch.setattr(
        core.agents,
        "read_run",
        lambda task, text: {"is_error": True, "subtype": "error_max_turns"},
    )
    _tick(root, NOW + timedelta(hours=1, seconds=5))
    (first,) = core.runs("flaky", root=root)
    assert first["status"] == "retrying"
    assert [(a["attempt"], a["status"]) for a in first["attempts"]] == [(1, "failed")]
    ended = core._superseded(first)
    assert ended["status"] == "failed"


@pytest.mark.parametrize("last", ["ok", "retrying", None, 3])
def test_a_superseded_record_is_never_ended_as_a_success(last):
    record = {"status": "retrying", "attempts": [{"attempt": 1, "status": last}]}
    assert core._superseded(record)["status"] == "failed"


@pytest.mark.parametrize("last", list(core.FAILED_STATUSES))
def test_a_superseded_record_keeps_its_last_failure(last):
    record = {"status": "retrying", "attempts": [{"attempt": 1, "status": last}]}
    assert core._superseded(record)["status"] == last


def test_a_stop_after_the_command_ended_says_so_and_keeps_its_exit_code(
    root, tmp_path, monkeypatch
):
    """A SIGTERM while the output is read: the command did end (exit 1), the record is
    `interrupted`, and its detail no longer says the stop came before the task ended."""
    retry_at = _first_attempt_fails(root, tmp_path)

    def stop(*a, **k):
        raise core._Stopped(15)

    monkeypatch.setattr(core.agents, "read_run", stop)
    _tick(root, retry_at)
    (final,) = core.runs("flaky", root=root)
    assert final["status"] == "interrupted"
    assert "after the task ended" in final["detail"]
    first_try, second_try = final["attempts"]
    assert (second_try["attempt"], second_try["exit_code"]) == (2, 1)


def test_an_exception_after_the_retry_was_stored_keeps_the_retry(
    root, tmp_path, monkeypatch
):
    """The next attempt was already in the state: the record stays `retrying` (it used to
    end as `error`, and the tick then dropped the retry), and says the task did run."""
    retry_at = _first_attempt_fails(root, tmp_path)
    real_tail = core.tail

    def boom(*a, **k):  # after _replace_retry, inside the last finish() arguments
        raise RuntimeError("disk full")

    monkeypatch.setattr(core, "tail", boom)
    _tick(root, retry_at)
    monkeypatch.setattr(core, "tail", real_tail)
    (record,) = core.runs("flaky", root=root)
    assert record["status"] == "retrying" and record["retry_at"]
    assert "the task ran" in record["detail"] and "disk full" in record["detail"]
    assert core.state_store(root).get("flaky")["retry"]["attempt"] == 3


def test_an_exception_after_the_command_ran_without_a_retry_says_it_ran(
    root, tmp_path, monkeypatch
):
    _retry_job(root, tmp_path, fail_times=0)  # it succeeds: no retry is stored

    def boom(*a, **k):
        raise RuntimeError("could not read the output")

    monkeypatch.setattr(core.agents, "read_run", boom)
    _tick(root, NOW + timedelta(hours=1, seconds=5))
    (record,) = core.runs("flaky", root=root)
    assert record["status"] == "error"
    assert record["detail"].startswith("the task ran, but whenthen failed")


def test_a_stop_after_the_retry_was_stored_drops_it(root, tmp_path, monkeypatch):
    """A stop ends the occurrence (`interrupted` is never retried): no retry is left in
    the state for the tick to start or drop."""
    retry_at = _first_attempt_fails(root, tmp_path)

    def stop(*a, **k):
        raise core._Stopped(15)

    monkeypatch.setattr(core, "tail", stop)
    _tick(root, retry_at)
    (record,) = core.runs("flaky", root=root)
    assert record["status"] == "interrupted" and "retry_at" not in record
    assert "retry" not in core.state_store(root).get("flaky")
    assert record["exit_code"] == 1  # the command's own


def test_an_exception_inside_the_retry_store_keeps_the_stored_retry(
    root, tmp_path, monkeypatch
):
    """Review of #125: the retry is in the state once `_set_retry` returns, before
    `_replace_retry` does: an exception from there on still finds it."""
    retry_at = _first_attempt_fails(root, tmp_path)
    real = core._replace_retry

    def store_then_fail(*a, **k):
        real(*a, **k)
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(core, "_replace_retry", store_then_fail)
    _tick(root, retry_at)
    (record,) = core.runs("flaky", root=root)
    assert record["status"] == "retrying" and record["retry_at"]
    assert core.state_store(root).get("flaky")["retry"]["attempt"] == 3


def test_a_late_exception_keeps_the_commands_exit_code_without_a_retry_policy(
    root, monkeypatch
):
    task = core.command_task([sys.executable, "-c", "import sys; sys.exit(7)"])
    made = core.make_job(
        "plain", trigger=triggers.build(now=NOW, every="1h"), task=task, now=NOW
    )
    core.put_job(made, root=root)

    def boom(*a, **k):
        raise RuntimeError("could not read the output")

    monkeypatch.setattr(core.agents, "read_run", boom)
    _tick(root, NOW + timedelta(hours=1, seconds=5))
    (record,) = core.runs("plain", root=root)
    assert (record["status"], record["exit_code"]) == ("error", 7)


def test_an_exception_before_the_retry_store_does_not_run_the_attempt_again(
    root, tmp_path, monkeypatch
):
    """Review of #125: the state still held the tick's claim of this attempt (same key),
    which passed for the next retry; the tick then ran attempt 2 a second time."""
    retry_at = _first_attempt_fails(root, tmp_path)

    def fail_before_store(*a, **k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(core, "_replace_retry", fail_before_store)
    _tick(root, retry_at)
    (record,) = core.runs("flaky", root=root)
    assert record["status"] == "error" and "retry_at" not in record
    assert "retry" not in core.state_store(root).get("flaky")
    monkeypatch.undo()
    _tick(root, retry_at + timedelta(minutes=10))
    (record,) = core.runs("flaky", root=root)
    assert [(a["attempt"], a["status"]) for a in record["attempts"]] == [
        (1, "failed"),
        (2, "failed"),
    ]


# whenthen#123: one writer of a job's state at a time


def _in_a_thread(fn):
    """Start ``fn`` in another thread (its own state lock holder); return the thread."""
    import threading

    thread = threading.Thread(target=fn)
    thread.start()
    return thread


def test_a_late_finish_keeps_what_the_run_said(root, tmp_path, monkeypatch):
    """#127: an exception after the command ran kept its exit code, but dropped the
    fields the normal finish records: when it ended, how long it took, its last line
    and the agent's result."""
    retry_at = _first_attempt_fails(root, tmp_path)
    said = {"is_error": True, "subtype": "error_max_turns", "text": "ran out"}
    monkeypatch.setattr(core.agents, "read_run", lambda *a, **k: dict(said))

    def boom(*a, **k):
        raise RuntimeError("could not work out the retry")

    monkeypatch.setattr(core, "_retry_after", boom)
    _tick(root, retry_at)
    (record,) = core.runs("flaky", root=root)
    assert record["status"] == "error" and record["detail"].startswith("the task ran")
    assert record["ended_at"] and record["duration_s"] >= 0
    assert "last_line" in record and record["result"] == said
    assert record["exit_code"] == 1


def test_a_late_stop_whose_retry_drop_fails_still_finishes_the_record(
    root, tmp_path, monkeypatch
):
    """#127: the stop branch dropped the retry before it wrote the record, so a state
    write that failed too (a full disk) left the record `started`. The record comes
    first now, and the tick drops the stale retry itself."""
    retry_at = _first_attempt_fails(root, tmp_path)
    real_tail, real_drop = core.tail, core._drop_own_retry

    def stop(*a, **k):
        raise core._Stopped(15)

    def full(*a, **k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(core, "tail", stop)
    monkeypatch.setattr(core, "_drop_own_retry", full)
    _tick(root, retry_at)
    (record,) = core.runs("flaky", root=root)
    assert record["status"] == "interrupted" and "retry_at" not in record
    assert "after the task ended" in record["detail"] and record["exit_code"] == 1
    assert record["ended_at"] and record["duration_s"] >= 0
    assert core.state_store(root).get("flaky")["retry"]  # left behind, for the tick
    monkeypatch.setattr(core, "tail", real_tail)
    monkeypatch.setattr(core, "_drop_own_retry", real_drop)
    done = _tick(root, retry_at + timedelta(minutes=10))
    assert done["fired"] == [] and done["errors"] == []
    assert "retry" not in core.state_store(root).get("flaky")


def test_a_late_retrying_record_whose_retry_is_taken_meanwhile_ends(
    root, tmp_path, monkeypatch
):
    """#127: the late exception branch read the state, then wrote `retrying`. A newer
    occurrence that dropped the retry in between left a `retrying` record nothing would
    ever start. It writes `retrying` first now, reads the state again, and ends the
    record when the retry is gone."""
    retry_at = _first_attempt_fails(root, tmp_path)
    real_tail, real_write = core.tail, core._write_record

    def boom(*a, **k):
        raise RuntimeError("disk full")

    def write_then_lose_the_retry(name, key, record, *, root, **kw):
        real_write(name, key, record, root=root, **kw)
        if record.get("status") == "retrying" and "the task ran" in (record.get("detail") or ""):
            core._set_retry(name, None, root=root)  # as a newer occurrence's start does

    monkeypatch.setattr(core, "tail", boom)
    monkeypatch.setattr(core, "_write_record", write_then_lose_the_retry)
    _tick(root, retry_at)
    monkeypatch.setattr(core, "tail", real_tail)
    monkeypatch.setattr(core, "_write_record", real_write)
    (record,) = core.runs("flaky", root=root)
    assert record["status"] == "failed" and "retry_at" not in record
    assert "the task ran" in record["detail"] and "taken away" in record["detail"]
    assert "retry" not in core.state_store(root).get("flaky")


def test_a_retry_set_while_the_tick_reads_the_job_is_not_erased(
    root, tmp_path, monkeypatch
):
    """Item 1: the tick writes the job's state back from what it read; a run that set its
    retry in between lost it. The run now waits for the tick's pass over the job."""
    _retry_job(root, tmp_path)
    theirs = {"key": "other", "attempt": 2, "at": core.iso(NOW + timedelta(hours=9))}
    started = []
    real = core.unstarted

    def meanwhile(*a, **k):  # between the tick's read of the state and its write
        if not started:
            started.append(_in_a_thread(lambda: core._set_retry("flaky", theirs, root=root)))
            time.sleep(0.3)  # the run's write would land here without the lock
        return real(*a, **k)

    monkeypatch.setattr(core, "unstarted", meanwhile)
    # the tick's own write is the subject: its run starts nothing (a run that fails sets
    # its own retry, which may replace another occurrence's: one retry per job)
    nothing = lambda occurrence, *, root: None  # noqa: E731
    core.tick(root=root, now=NOW + timedelta(hours=1, seconds=5), spawn=nothing)
    started[0].join(timeout=30)
    assert core.state_store(root).get("flaky")["retry"] == theirs


def test_dropping_ones_own_retry_reads_and_writes_as_one(root, tmp_path, monkeypatch):
    """Item 2: `_drop_own_retry` checked the key in one read and wrote in another, so a
    third occurrence's retry set in between was dropped."""
    import threading

    _retry_job(root, tmp_path)
    mine = {"key": "mine", "attempt": 2, "at": core.iso(NOW)}
    third = {"key": "third", "attempt": 2, "at": core.iso(NOW)}
    core._set_retry("flaky", mine, root=root)
    real, setter = core._state_of, []

    def between(states, name):  # the dropper's read: the third retry is set right after
        found = real(states, name)
        if threading.current_thread().name == "dropper" and not setter:
            setter.append(
                _in_a_thread(lambda: core._set_retry("flaky", third, root=root))
            )
            time.sleep(0.3)  # it waits for the dropper's lock, or lands here without one
        return found

    monkeypatch.setattr(core, "_state_of", between)
    dropper = threading.Thread(
        target=lambda: core._drop_own_retry("flaky", "mine", root=root), name="dropper"
    )
    dropper.start()
    dropper.join(timeout=30)
    setter[0].join(timeout=30)
    assert core.state_store(root).get("flaky")["retry"] == third


def test_the_state_lock_is_reentrant_in_one_thread(root):
    from whenthen.store import lock_held

    with core.job_state_lock("j", root=root):
        with core.job_state_lock("j", root=root):
            pass
        assert lock_held(lock_path(root, "state.j"))  # the inner block did not free it
        with core.job_state_lock("j", root=root):  # still held by the outer block
            pass


def test_a_state_lock_held_too_long_is_an_error_not_a_hang(root, monkeypatch):
    monkeypatch.setattr(core, "STATE_LOCK_WAIT_S", 0.1)
    with file_lock(lock_path(root, "state.j")):
        thread_error = []

        def take():
            try:
                with core.job_state_lock("j", root=root):
                    pass
            except core.StateLockTimeout as e:
                thread_error.append(e)

        _in_a_thread(take).join(timeout=30)
    assert thread_error


def test_a_retry_is_never_given_up_while_an_attempt_of_it_runs(root, tmp_path):
    """Item 3: `_give_up_retry` wrote back the record it read; an attempt that ended in
    between lost its entry. It now holds the occurrence's run lock, and does nothing
    while an attempt holds it."""
    retry_at = _first_attempt_fails(root, tmp_path)
    pending = core.state_store(root).get("flaky")["retry"]
    with file_lock(core.run_lock_path(root, "flaky", pending["key"])):
        _in_a_thread(lambda: core._give_up_retry("flaky", pending, root=root)).join(30)
    (record,) = core.runs("flaky", root=root)
    assert record["status"] == "retrying"
    assert core.state_store(root).get("flaky")["retry"]["key"] == pending["key"]
    core._give_up_retry("flaky", pending, root=root)  # with no attempt running: ends it
    (record,) = core.runs("flaky", root=root)
    assert record["status"] == "failed" and "given up" in record["detail"]
    assert retry_at


def test_a_retry_not_given_up_is_not_reported_as_given_up(root, tmp_path, monkeypatch):
    """Review of #126: the tick listed a retry as given up when an attempt held its run
    lock and nothing was ended."""
    retry_at = _first_attempt_fails(root, tmp_path)
    pending = core.state_store(root).get("flaky")["retry"]
    stale = {
        **pending,
        "respawns": core.MAX_RESPAWNS,
        "claimed_at": core.iso(retry_at - timedelta(hours=1)),
    }
    core._set_retry("flaky", stale, root=root)
    monkeypatch.setattr(core, "running", lambda *a, **k: False)
    with file_lock(core.run_lock_path(root, "flaky", pending["key"])):
        done = []
        _in_a_thread(lambda: done.append(core.tick(root=root, now=retry_at, spawn=lambda *a, **k: None))).join(30)
    assert done[0]["given_up"] == []
    (record,) = core.runs("flaky", root=root)
    assert record["status"] == "retrying"


def test_a_state_lock_timeout_after_the_task_ran_keeps_its_failure(
    root, tmp_path, monkeypatch
):
    """Review of #126: a retry that cannot be stored leaves the attempt failed, with its
    exit code, not an `error` of whenthen's."""
    retry_at = _first_attempt_fails(root, tmp_path)

    def locked(*a, **k):
        raise core.StateLockTimeout("the state of 'flaky' stayed locked for 60s")

    monkeypatch.setattr(core, "_replace_retry", locked)
    _tick(root, retry_at)
    (record,) = core.runs("flaky", root=root)
    assert (record["status"], record["exit_code"]) == ("failed", 1)
    assert "could not be stored" in record["detail"] and "retry_at" not in record


def test_replacing_a_job_waits_for_the_ticks_pass_over_it(root, tmp_path):
    """Review of #126: `add --replace` and `remove` dropped the state outside the lock,
    so a tick in the middle of its pass wrote the old trigger's state back."""
    _retry_job(root, tmp_path)
    core.state_store(root)["flaky"] = {"last_key": "old"}
    with core.job_state_lock("flaky", root=root):
        forgetter = _in_a_thread(lambda: core._forget_state("flaky", root))
        time.sleep(0.3)
        assert core.state_store(root).get("flaky") == {"last_key": "old"}
    forgetter.join(timeout=30)
    assert core.state_store(root).get("flaky") is None


def test_the_state_lock_is_reentrant_under_another_spelling_of_the_root(root):
    import os

    other = os.path.join(root, "..", os.path.basename(root))
    with core.job_state_lock("j", root=root):
        with core.job_state_lock("j", root=other):
            pass


def test_a_late_stop_with_the_state_locked_still_finishes_the_record(
    root, tmp_path, monkeypatch
):
    """Review of #126: the stop branch's drop timed out and left the record `started`;
    the tick drops the stale entry itself on its next pass."""
    retry_at = _first_attempt_fails(root, tmp_path)
    monkeypatch.setattr(core, "STATE_LOCK_WAIT_S", 0.1)
    real_tail = core.tail
    holder = []

    def stop(*a, **k):
        import threading

        taken, release = threading.Event(), threading.Event()

        def hold():
            with file_lock(lock_path(root, "state.flaky")):
                taken.set()
                release.wait(30)

        holder.append((_in_a_thread(hold), release))
        taken.wait(30)
        raise core._Stopped(15)

    monkeypatch.setattr(core, "_replace_retry", lambda *a, **k: None)
    monkeypatch.setattr(core, "tail", stop)
    pending = core.state_store(root).get("flaky")["retry"]
    try:  # the fire alone, as a detached run: no tick holds the state lock for it
        core.fire(
            "flaky", occurrence=pending["key"], scheduled_for=pending.get("scheduled_for"),
            source="tick", attempt=pending["attempt"], root=root, now=retry_at,
        )  # fmt: skip
    finally:
        for thread, release in holder:
            release.set()
            thread.join(30)
    (record,) = core.runs("flaky", root=root)
    assert record["status"] == "interrupted" and "retry_at" not in record
    # finished by the run itself, not a `started` record read back as interrupted
    assert "after the task ended" in record["detail"] and record["exit_code"] == 1
    monkeypatch.setattr(core, "tail", real_tail)
    done = core.tick(root=root, now=retry_at + timedelta(minutes=1), spawn=lambda *a, **k: None)
    assert done["fired"] == [] and done["errors"] == []
    assert "retry" not in core.state_store(root).get("flaky")


# --- #128: state-lock edges -------------------------------------------------------------


def test_a_replace_that_cannot_take_the_state_lock_changes_nothing(root, monkeypatch):
    """#128: `put_job` wrote the new definition before it took the state lock; when that
    lock stayed taken, the tick later ran the old occurrence's retry with the new task."""
    monkeypatch.setattr(core, "STATE_LOCK_WAIT_S", 0.1)
    old = core.put_job(_job("j", "1h"), root=root)
    new = _job("j", "2h")
    with file_lock(core._state_lock_path("j", root)):
        error = []

        def replace():
            try:
                core.put_job(new, replace=True, root=root)
            except core.StateLockTimeout as e:
                error.append(e)

        _in_a_thread(replace).join(timeout=30)
    assert error and core.get_job("j", root=root) == old


def test_the_tick_starts_a_run_after_it_lets_go_of_the_job_s_state(root):
    """#128: an in-process spawn ran the whole task under the job's state lock, so another
    run of the job timed out writing its state."""
    from whenthen.store import lock_held

    core.put_job(_job("j", "1h"), root=root)
    held = []

    def spawn(occurrence, *, root):
        held.append(lock_held(core._state_lock_path("j", root)))

    core.tick(root=root, now=NOW + timedelta(hours=1, seconds=5), spawn=spawn)
    assert held == [False]


def test_a_job_whose_state_stays_taken_is_left_to_the_next_tick(root, monkeypatch):
    """#128: the tick waited 60 s per locked job while holding the tick lock."""
    monkeypatch.setattr(core, "TICK_STATE_LOCK_WAIT_S", 0.1)
    for name in ("a", "b"):
        core.put_job(_job(name, "1h"), root=root)
    started = []
    with file_lock(core._state_lock_path("a", root)):
        t0 = time.monotonic()
        result = core.tick(
            root=root,
            now=NOW + timedelta(hours=1, seconds=5),
            spawn=lambda occurrence, *, root: started.append(occurrence["job"]),
        )
        assert time.monotonic() - t0 < 5
    assert result["busy"] == ["a"] and result["errors"] == []
    assert started == ["b"]
    # the next tick runs it
    result = core.tick(
        root=root,
        now=NOW + timedelta(hours=1, seconds=10),
        spawn=lambda occurrence, *, root: started.append(occurrence["job"]),
    )
    assert started == ["b", "a"]


def test_a_failed_start_gives_back_only_what_the_claim_wrote(root):
    """#128: the claim is now given back after the state lock was let go; a retry another
    run set in between stays."""
    core.put_job(_job("j", "1h"), root=root)
    theirs = {"key": "other", "attempt": 2, "at": core.iso(NOW + timedelta(hours=9))}

    def spawn(occurrence, *, root):
        # lands between the claim and the failure
        core._set_retry("j", theirs, root=root)
        raise OSError("cannot start")

    result = core.tick(root=root, now=NOW + timedelta(hours=1, seconds=5), spawn=spawn)
    assert result["errors"] and not result["fired"]
    state = core.state_store(root).get("j")
    assert state["retry"] == theirs
    assert "claimed_at" not in state and "last_key" not in state
    # and the occurrence is claimed again by the next tick
    fired = []
    core.tick(
        root=root,
        now=NOW + timedelta(hours=1, seconds=10),
        spawn=lambda occurrence, *, root: fired.append(occurrence["key"]),
    )
    assert len(fired) == 1


def test_a_lock_on_a_file_removed_by_its_holder_is_taken_on_the_new_file(tmp_path):
    """#128: `fire` removes its run lock file while it holds it; one that had opened the
    old file locked it after the release and held a lock on a deleted file."""
    import threading

    from whenthen.store import lock_held

    path = tmp_path / "run.lock"
    got, done = threading.Event(), threading.Event()

    def second():
        with file_lock(path, wait=10) as mine:
            assert mine
            got.set()
            done.wait(10)

    with file_lock(path):
        t = _in_a_thread(second)
        time.sleep(0.3)  # it has opened the file and waits for the lock
        path.unlink()
    assert got.wait(10)
    assert lock_held(path)  # the lock is on the file now at the path
    done.set()
    t.join(10)


def test_removing_a_job_removes_its_state_lock_file(root):
    core.put_job(_job("j", "1h"), root=root)
    with core.job_state_lock("j", root=root):
        pass
    assert core._state_lock_path("j", root).exists()
    core.remove_job("j", root=root)
    assert not core._state_lock_path("j", root).exists()


def _job(name, every):
    """A job that runs `true` every ``every``, made at ``NOW``."""
    return core.make_job(
        name,
        trigger=triggers.build(now=NOW, every=every),
        task=core.command_task(["true"]),
        now=NOW,
    )


def test_a_failed_start_is_given_back_even_past_the_tick_s_short_wait(
    root, monkeypatch
):
    """#128 review: a give-back skipped after the short wait left the claim in place, and a
    later occurrence of a catch_up="all" job was claimed over it: that run was lost."""
    import threading

    monkeypatch.setattr(core, "TICK_STATE_LOCK_WAIT_S", 0.1)
    core.put_job(_job("j", "1h"), root=root)
    held = threading.Event()

    def holder():  # another writer, longer than the tick's wait, shorter than any writer's
        with file_lock(core._state_lock_path("j", root)):
            held.set()
            time.sleep(0.5)

    def spawn(occurrence, *, root):
        spawn.thread = _in_a_thread(holder)
        held.wait(10)
        raise OSError("cannot start")

    real_lock, waits = core.job_state_lock, []

    @contextlib.contextmanager
    def watched_lock(name, *, root=None, wait=None):
        try:
            with real_lock(name, root=root, wait=wait):
                waits.append((wait, "held"))
                yield
        except core.StateLockTimeout:
            waits.append((wait, "timed out"))
            raise

    monkeypatch.setattr(core, "job_state_lock", watched_lock)
    result = core.tick(root=root, now=NOW + timedelta(hours=1, seconds=5), spawn=spawn)
    spawn.thread.join(10)
    assert result["busy"] == [] and "cannot start" in result["errors"][0]["error"]
    assert result["not_given_back"] == []
    # the claim, then the give-back's short wait timing out, then its long one (the
    # store's write inside it takes the same lock again, re-entrant)
    assert waits[:3] == [(0.1, "held"), (0.1, "timed out"), (None, "held")], waits
    state = core.state_store(root).get("j") or {}
    assert "claimed_at" not in state and "last_key" not in state  # given back


def test_a_state_lock_timeout_inside_a_run_is_its_error_not_busy(root):
    """#128 review: only the claim's own lock makes a job "busy"; an in-process run that
    times out on a lock failed, and says so."""
    core.put_job(_job("j", "1h"), root=root)

    def spawn(occurrence, *, root):
        raise core.StateLockTimeout("the run's own wait")

    result = core.tick(root=root, now=NOW + timedelta(hours=1, seconds=5), spawn=spawn)
    assert result["busy"] == []
    assert "the run's own wait" in result["errors"][0]["error"]


def test_removing_a_job_that_is_not_there_makes_no_lock_file(root):
    with pytest.raises(core.JobError):
        core.remove_job("nope", root=root)
    assert not core._state_lock_path("nope", root).exists()


def test_a_job_removed_while_the_tick_runs_is_skipped_not_an_error(root, monkeypatch):
    for name in ("a", "b"):
        core.put_job(_job(name, "1h"), root=root)
    real = core.job_state_lock

    @contextlib.contextmanager
    def remove_b_first(name, **kw):
        if name == "b" and "b" in core.jobs_store(root):
            del core.jobs_store(root)["b"]
        with real(name, **kw):
            yield

    monkeypatch.setattr(core, "job_state_lock", remove_b_first)
    fired = []
    result = core.tick(
        root=root,
        now=NOW + timedelta(hours=1, seconds=5),
        spawn=lambda occurrence, *, root: fired.append(occurrence["job"]),
    )
    assert fired == ["a"] and result["errors"] == []


def _held_past_both_waits(monkeypatch, name, root):
    """A spawn that fails while another writer holds job ``name``'s state past both of
    give_back's waits, so its claim stays in place."""
    import threading

    monkeypatch.setattr(core, "TICK_STATE_LOCK_WAIT_S", 0.05)
    monkeypatch.setattr(core, "STATE_LOCK_WAIT_S", 0.1)
    held = threading.Event()

    def holder():
        with file_lock(core._state_lock_path(name, root)):
            held.set()
            time.sleep(0.6)

    def spawn(occurrence, *, root):
        spawn.key = occurrence["key"]
        spawn.thread = _in_a_thread(holder)
        held.wait(10)
        raise OSError("cannot start")

    return spawn


def test_an_unstarted_claim_of_a_catch_up_all_job_is_not_claimed_over(
    root, monkeypatch, spawn_inline
):
    """#132: a failed start whose claim could not be given back stayed in place, and the
    next tick claimed the following missed occurrence over it: that run was lost."""
    core.put_job(
        core.make_job(
            "j",
            trigger=triggers.build(now=NOW, every="5m"),
            task=core.command_task([sys.executable, "-c", "pass"]),
            catch_up="all",
            now=NOW,
        ),
        root=root,
    )
    t0 = NOW + timedelta(minutes=16)  # three occurrences missed: 10:05, 10:10, 10:15
    failing = _held_past_both_waits(monkeypatch, "j", root)
    first = core.tick(root=root, now=t0, spawn=failing)
    failing.thread.join(10)
    assert first["not_given_back"] == [
        {
            "job": "j",
            "occurrence": failing.key,
            "then": f"started again after {core.UNSTARTED_SECONDS}s",
        }
    ]
    assert core.state_store(root)["j"]["last_key"] == failing.key  # the claim stays

    # within UNSTARTED_SECONDS: nothing is claimed over it
    soon = core.tick(root=root, now=t0 + timedelta(minutes=1), spawn=spawn_inline)
    assert soon["fired"] == [] and core.runs("j", root=root) == []

    # past it: started again, then the rest, one per tick
    for minute in (3, 4, 5):
        core.tick(root=root, now=t0 + timedelta(minutes=minute), spawn=spawn_inline)
    ran = sorted(r["occurrence"] for r in core.runs("j", root=root))
    assert failing.key in ran and len(ran) == 3


def test_a_coalescing_job_still_claims_over_an_unstarted_claim(
    root, monkeypatch, spawn_inline
):
    """#132 holds back only catch_up="all": a coalescing job's newest occurrence stands
    for the ones before it, so it is not held back by an unstarted claim."""
    core.put_job(_job("j", "1m"), root=root)
    t0 = NOW + timedelta(minutes=5)
    failing = _held_past_both_waits(monkeypatch, "j", root)
    first = core.tick(root=root, now=t0, spawn=failing)
    failing.thread.join(10)
    assert first["not_given_back"][0]["then"] == "replaced by the next occurrence"
    later = core.tick(root=root, now=t0 + timedelta(minutes=1), spawn=spawn_inline)
    assert [f["occurrence"] for f in later["fired"]] != [failing.key]
    assert len(later["fired"]) == 1


def test_an_unstarted_claim_stamped_in_the_future_is_started_again(root, spawn_inline):
    """#132 review: a claim time later than now (a clock that was ahead) held a
    catch_up="all" job, and kept unstarted() from starting it, for as long as the clock
    was off."""
    core.put_job(
        core.make_job(
            "j",
            trigger=triggers.build(now=NOW, every="5m"),
            task=core.command_task([sys.executable, "-c", "pass"]),
            catch_up="all",
            now=NOW,
        ),
        root=root,
    )
    t0 = NOW + timedelta(minutes=16)

    def not_started(occurrence, *, root):
        """a detached start that never comes up: no error, no record"""

    key = core.tick(root=root, now=t0, spawn=not_started)["fired"][0]["occurrence"]
    state = core.state_store(root)
    state["j"] = {**state["j"], "claimed_at": core.iso(t0 + timedelta(hours=1))}
    job = core.jobs_store(root)["j"]
    later = t0 + timedelta(minutes=1)
    assert core.unstarted(job, root=root, now=later)["occurrence"] == key
    core.tick(root=root, now=later, spawn=spawn_inline)
    assert key in [r["occurrence"] for r in core.runs("j", root=root)]


def test_a_future_claim_past_its_restarts_does_not_hold_a_catch_up_all_job(root):
    """#133 review: once a claim from the future has used its restarts, unstarted() no
    longer starts it; the hold must not keep the job from its next occurrence either."""
    core.put_job(
        core.make_job(
            "j",
            trigger=triggers.build(now=NOW, every="5m"),
            task=core.command_task([sys.executable, "-c", "pass"]),
            catch_up="all",
            now=NOW,
        ),
        root=root,
    )
    t0 = NOW + timedelta(minutes=16)

    def not_started(occurrence, *, root):
        """a detached start that never comes up: no error, no record"""

    key = core.tick(root=root, now=t0, spawn=not_started)["fired"][0]["occurrence"]
    state = core.state_store(root)
    state["j"] = {
        **state["j"],
        "claimed_at": core.iso(t0 + timedelta(hours=1)),
        "respawns": core.MAX_RESPAWNS,
    }
    later = core.tick(root=root, now=t0 + timedelta(minutes=1), spawn=not_started)
    assert [f["occurrence"] for f in later["fired"]] not in ([], [key])


def test_a_catch_up_all_claim_that_never_comes_up_is_given_up_with_a_record(root):
    """#134: past its restarts, a catch_up="all" job's claimed occurrence was dropped
    without a trace when the next one was claimed; a retry's gets a record."""
    core.put_job(
        core.make_job(
            "j",
            trigger=triggers.build(now=NOW, every="5m"),
            task=core.command_task([sys.executable, "-c", "pass"]),
            catch_up="all",
            now=NOW,
        ),
        root=root,
    )
    started = []

    def not_started(occurrence, *, root):
        """a detached start that never comes up: no error, no record"""
        started.append(occurrence["key"])

    t = NOW + timedelta(minutes=6)
    first = core.tick(root=root, now=t, spawn=not_started)["fired"][0]["occurrence"]
    given_up = []
    for _ in range(4 * (core.MAX_RESPAWNS + 2)):
        t += timedelta(seconds=core.UNSTARTED_SECONDS + 1)
        given_up += core.tick(root=root, now=t, spawn=not_started)["given_up"]
        if given_up:
            break
    assert started.count(first) == 1 + core.MAX_RESPAWNS
    assert given_up[0] == {
        "job": "j", "occurrence": first, "respawns": core.MAX_RESPAWNS,
    }  # fmt: skip
    (record,) = [r for r in core.runs("j", root=root) if r["occurrence"] == first]
    assert record["status"] == "error" and "never came up" in record["detail"]
    assert started[-1] != first  # the next occurrence was claimed in the same tick
    # #136: a job that never runs is a failure its health and its alerts see
    assert record["status"] in core.FAILED_STATUSES


def test_a_one_off_claim_past_its_restarts_is_given_up_with_a_record(root):
    """#152: a one-off has no next occurrence to claim over its lost claim, so nothing would
    ever say that it did not run: an ``error``, as for any run that never came up."""
    core.put_job(
        core.make_job(
            "once",
            trigger=triggers.build(now=NOW, in_="5m"),
            task=core.command_task([sys.executable, "-c", "pass"]),
            catch_up="all",
            now=NOW,
        ),
        root=root,
    )

    def not_started(occurrence, *, root):
        """a detached start that never comes up"""

    t = NOW + timedelta(minutes=6)
    core.tick(root=root, now=t, spawn=not_started)
    given_up = []
    for _ in range(4 * (core.MAX_RESPAWNS + 2)):
        t += timedelta(seconds=core.UNSTARTED_SECONDS + 1)
        given_up += core.tick(root=root, now=t, spawn=not_started)["given_up"]
    assert [g["job"] for g in given_up] == ["once"]
    assert [r["status"] for r in core.runs("once", root=root)] == ["error"]
    assert not core.unstarted(core.get_job("once", root=root), root=root, now=t)


def test_a_lost_claim_whose_run_holds_its_lock_is_waited_for(root):
    """#135 review: while the occurrence's run lock is held (its run came up and has not
    written its record yet), nothing is given up and the next occurrence is not claimed."""
    core.put_job(
        core.make_job(
            "j",
            trigger=triggers.build(now=NOW, every="5m"),
            task=core.command_task([sys.executable, "-c", "pass"]),
            catch_up="all",
            now=NOW,
        ),
        root=root,
    )
    started = []

    def not_started(occurrence, *, root):
        started.append(occurrence["key"])

    t = NOW + timedelta(minutes=6)
    first = core.tick(root=root, now=t, spawn=not_started)["fired"][0]["occurrence"]
    state = core.state_store(root)
    state["j"] = {**state["j"], "respawns": core.MAX_RESPAWNS}
    t += timedelta(minutes=5)  # the next occurrence is due too
    with file_lock(core.run_lock_path(root, "j", first)):
        out = core.tick(root=root, now=t, spawn=not_started)
    assert out["given_up"] == [] and out["fired"] == [] and started == [first]


def test_a_due_retry_starts_though_the_trigger_kind_is_unknown(root, tmp_path):
    """#136: a lost claim out of restarts read the trigger's kind first, and a kind this
    version does not know (a shared root, a newer version) raised before the retry started."""
    counter = tmp_path / "n"
    counter.write_text("0")
    script = (
        f"p={str(counter)!r}; n=int(open(p).read())+1; open(p,'w').write(str(n)); "
        "raise SystemExit(1 if n == 1 else 0)"
    )
    core.put_job(
        core.make_job(
            "j", trigger=triggers.build(now=NOW, every="5m"),
            task=core.command_task([sys.executable, "-c", script]),
            catch_up="all", retry=1, retry_after_s=60, now=NOW,
        ),
        root=root,
    )  # fmt: skip
    t = NOW + timedelta(minutes=6)
    first = core.tick(root=root, now=t, spawn=_inline_at(t))["fired"][0]["occurrence"]
    assert next(r for r in core.runs("j", root=root) if r["occurrence"] == first)["status"] == "retrying"
    jobs, state = core.jobs_store(root), core.state_store(root)
    jobs["j"] = {**jobs["j"], "trigger": {**jobs["j"]["trigger"], "kind": "from-the-future"}}
    state["j"] = {
        **state["j"], "last_key": "lost-one", "respawns": core.MAX_RESPAWNS,
        "claimed_at": core.iso(t - timedelta(seconds=core.UNSTARTED_SECONDS + 1)),
    }  # fmt: skip
    t += timedelta(minutes=2)
    out = core.tick(root=root, now=t, spawn=_inline_at(t))
    assert [f.get("retry") for f in out["fired"]] == [2], out
    assert counter.read_text() == "2"
    assert out["given_up"] == []  # an unknown kind's claim stays, as a one-off's does


def test_a_new_definition_does_not_count_the_old_ones_given_up_claims(root):
    """#136 review: a claim given up never started, so it had no time to compare with the
    job's definition; once the job was fixed, its old give-ups still read as failures."""
    make = lambda now: core.make_job(  # noqa: E731
        "j", trigger=triggers.build(now=now, every="5m"),
        task=core.command_task([sys.executable, "-c", "pass"]), catch_up="all", now=now,
    )  # fmt: skip
    core.put_job(make(NOW), root=root)
    t = NOW + timedelta(minutes=6)
    given_up = []
    while not given_up:
        given_up = core.tick(root=root, now=t, spawn=lambda o, *, root: None)["given_up"]
        t += timedelta(seconds=core.UNSTARTED_SECONDS + 1)
    old = core.runs("j", root=root)
    assert core.failures_in_a_row(old, since=core.get_job("j", root=root)["created_at"]) == 1
    core.put_job(make(t), root=root, replace=True)
    since = core.get_job("j", root=root)["created_at"]
    assert core.failures_in_a_row(core.runs("j", root=root), since=since) == 0


@pytest.mark.parametrize("claimed", ["garbage", "2026-13-45T99:00:00Z", "ahead"])
def test_a_claim_given_up_is_dated_by_the_tick(root, claimed):
    """#138: an unreadable claim time, or one ahead of the clock, went into the record as its
    end, so the give-up counted against the job's next definition too."""
    core.put_job(
        core.make_job(
            "j", trigger=triggers.build(now=NOW, every="5m"),
            task=core.command_task([sys.executable, "-c", "pass"]), catch_up="all", now=NOW,
        ),
        root=root,
    )  # fmt: skip
    t = NOW + timedelta(minutes=6)
    core.tick(root=root, now=t, spawn=lambda o, *, root: None)
    state = core.state_store(root)
    t += timedelta(minutes=1)
    if claimed == "ahead":  # claimed by a tick whose clock ran an hour ahead (#132)
        claimed = core.iso(t + timedelta(hours=1))
    state["j"] = {**state["j"], "claimed_at": claimed, "respawns": core.MAX_RESPAWNS}
    out = core.tick(root=root, now=t, spawn=lambda o, *, root: None)
    assert out["given_up"], out
    (record,) = [r for r in core.runs("j", root=root) if r["status"] == "error"]
    assert record["ended_at"] == core.iso(t)
    later = t + timedelta(minutes=1)
    core.put_job(
        core.make_job(
            "j", trigger=triggers.build(now=later, every="5m"),
            task=core.command_task([sys.executable, "-c", "pass"]), catch_up="all", now=later,
        ),
        root=root, replace=True,
    )  # fmt: skip
    since = core.get_job("j", root=root)["created_at"]
    assert core.failures_in_a_row(core.runs("j", root=root), since=since) == 0


def test_a_retrying_record_older_than_the_newest_runs_is_ended_too(root, tmp_path):
    """#130: a new occurrence ended only the `retrying` records among the five newest runs."""
    import os

    _event_retry_job(root, tmp_path)
    first = core.fire("evt", occurrence="e-1", source="hook", root=root, now=NOW)
    assert first["status"] == "retrying"
    old = core._record_path("evt", "e-1", root)
    os.utime(old, (1_000_000, 1_000_000))
    for i in range(7):  # newer runs push e-1 out of the newest five
        key = f"x-{i}"
        core._write_record("evt", key, {**first, "occurrence": key, "status": "ok"}, root=root)
        path = core._record_path("evt", key, root)
        os.utime(path, (2_000_000 + i, 2_000_000 + i))
    core._supersede_retries("evt", but="e-new", root=root)
    ended = core._read_record(old)
    assert ended["status"] == "failed" and "newer occurrence" in ended["detail"]
    assert old.stat().st_mtime == 1_000_000  # still the oldest run, not shown as the newest
    assert core.runs("evt", root=root)[-1]["occurrence"] == "e-1"


def test_a_retrying_record_pruned_while_superseding_is_not_written_again(
    root, tmp_path, monkeypatch
):
    """#142: a record pruned between its read and its rewrite stays gone, not the newest run."""
    _event_retry_job(root, tmp_path)
    core.fire("evt", occurrence="e-1", source="hook", root=root, now=NOW)
    path = core._record_path("evt", "e-1", root)
    read = core.iter_runs

    def pruned_after_the_read(name, *, root):
        for record in read(name, root=root):
            if record.get("occurrence") == "e-1":
                path.unlink()  # another run's prune, right after this one read it
            yield record

    monkeypatch.setattr(core, "iter_runs", pruned_after_the_read)
    core._supersede_retries("evt", but="e-2", root=root)
    assert not path.exists()


@pytest.mark.parametrize("ender", ["a newer occurrence", "another's retry"])
def test_a_retry_that_starts_while_its_record_is_being_ended(
    root, tmp_path, monkeypatch, ender
):
    """#142: between the read of a `retrying` record and its rewrite, the retry starts. It
    waits for the lock and then finds its record ended: it never runs under a record that
    says it was given up."""
    import threading

    counter = _event_retry_job(root, tmp_path)
    core.fire("evt", occurrence="e-1", source="hook", root=root, now=NOW)
    superseded, started = core._superseded, []

    def retry():
        started.append(
            core.fire(
                "evt", occurrence="e-1", source="hook", attempt=2, root=root, now=NOW
            )
        )

    other = threading.Thread(target=retry)

    def starts_here(record, **kw):  # after the read, before the write
        if threading.current_thread() is not other and other.ident is None:
            other.start()
            other.join(0.5)  # unlocked, it would run to its end here
            assert not started
        return superseded(record, **kw)

    monkeypatch.setattr(core, "_superseded", starts_here)
    if ender == "a newer occurrence":
        core._supersede_retries("evt", but="e-2", root=root)
    else:
        pending = {"key": "e-2", "attempt": 2, "scheduled_for": None, "at": NOW.isoformat()}
        core._replace_retry("evt", pending, root=root)
    other.join(20)
    assert started[0]["status"] == "duplicate"
    (ended,) = core.runs("evt", root=root)
    assert ended["status"] == "failed" and counter.read_text() == "1"


def test_a_retry_taken_away_before_its_record_is_written_ends(root, tmp_path, monkeypatch):
    """A newer occurrence comes after the retry is stored and before the record says
    `retrying`: nothing would start that retry, or end its record."""
    _event_retry_job(root, tmp_path)
    store = core._replace_retry

    def then_a_newer_one(name, pending, *, root):
        store(name, pending, root=root)
        core._supersede_retries(name, but="e-2", root=root)

    monkeypatch.setattr(core, "_replace_retry", then_a_newer_one)
    first = core.fire("evt", occurrence="e-1", source="hook", root=root, now=NOW)
    (record,) = core.runs("evt", root=root)
    assert first["status"] == record["status"] == "failed"
    assert "taken away" in record["detail"] and "retry_at" not in record


def test_a_retry_that_cannot_get_the_state_lock_waits_for_a_later_tick(
    root, tmp_path, monkeypatch
):
    counter = _event_retry_job(root, tmp_path)
    core.fire("evt", occurrence="e-1", source="hook", root=root, now=NOW)
    monkeypatch.setattr(core, "STATE_LOCK_WAIT_S", 0.1)
    with file_lock(core._state_lock_path("evt", root)):
        busy = core.fire(
            "evt", occurrence="e-1", source="hook", attempt=2, root=root, now=NOW
        )
    assert busy["status"] == "busy" and counter.read_text() == "1"
    (record,) = core.runs("evt", root=root)
    assert record["status"] == "retrying"


def test_a_retrying_record_dated_1970_is_still_ended(root, tmp_path):
    """#143 review: a file time of 0 is a date, not a pruned record."""
    import os

    _event_retry_job(root, tmp_path)
    core.fire("evt", occurrence="e-1", source="hook", root=root, now=NOW)
    path = core._record_path("evt", "e-1", root)
    os.utime(path, (0, 0))
    core._supersede_retries("evt", but="e-2", root=root)
    assert core._read_record(path)["status"] == "failed" and path.stat().st_mtime == 0


def _failing(now, code=1):
    return core.make_job(
        "j", trigger=triggers.build(now=now, every="5m"), catch_up="all", now=now,
        task=core.command_task([sys.executable, "-c", f"raise SystemExit({code})"]),
    )  # fmt: skip


@pytest.mark.parametrize("what", ["run", "given up"])
def test_a_clock_that_steps_back_ties_each_record_to_its_own_definition(root, what):
    """#140: a failure of this definition dated before it was made counts, and one of an
    earlier definition dated after this one was made does not."""

    def fails(at):
        if what == "run":
            core.fire("j", root=root, now=at, source="tick", occurrence=core.iso(at))
            return
        state = core.state_store(root)
        state["j"] = {
            "last_key": core.iso(at), "respawns": core.MAX_RESPAWNS,
            "claimed_at": core.iso(at - timedelta(hours=1)),
        }  # fmt: skip
        out = core.tick(root=root, now=at, spawn=lambda o, *, root: None)
        assert out["given_up"], out

    def counted():
        since = core.get_job("j", root=root)["created_at"]
        records = core.runs("j", root=root)
        streak = core.failures_in_a_row(records, since=since)
        assert alerts.health(records, since=since)["streak"] == streak
        return streak

    core.put_job(_failing(NOW), root=root)
    fails(NOW - timedelta(minutes=8))  # the clock stepped back 15 minutes since
    assert counted() == 1
    fails(NOW + timedelta(hours=2))
    assert counted() == 2
    core.put_job(_failing(NOW + timedelta(hours=1)), root=root, replace=True)
    assert counted() == 0


def test_a_record_of_before_definitions_were_named_is_told_by_its_time():
    old = {"status": "failed", "started_at": "2026-01-01T00:00:00+00:00"}
    new = {"status": "failed", "started_at": "2026-01-03T00:00:00+00:00"}
    since = "2026-01-02T00:00:00+00:00"
    assert core.failures_in_a_row([new, old, new], since=since) == 1
    assert core.failures_in_a_row([new, {**old, "defined_at": 3}], since=since) == 1
    assert core.failures_in_a_row([new, old]) == 2


def test_status_describes_the_newest_failure_of_the_jobs_own_definition(root, clock):
    """An old definition's run that ends last is not what the new one's failures say."""
    core.put_job(_failing(NOW, code=0), root=root)
    for n in range(12):  # as many as status reads, all later than the new one's
        core.fire("j", root=root, now=NOW + timedelta(hours=n), source="tick")
    folder = core.runs_dir("j", root)
    for n, path in enumerate(folder.glob("*.json")):
        os.utime(path, (time.time() + 60 + n,) * 2)
    core.put_job(_failing(NOW + timedelta(hours=1)), root=root, replace=True)
    core.fire("j", root=root, now=NOW + timedelta(hours=1), source="tick")
    (row,) = tools.status(root=root, clock=clock)["failing"]
    assert (row["failures_in_a_row"], row["last"]) == (1, "failed")
