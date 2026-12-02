"""The engine: a tick derives what is due, fire runs it once, records say what happened."""

import json
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

from whenthen import core, tools, triggers

UTC = timezone.utc


def job(root, name, code, *, now, **when):
    """Store a job running a line of Python, as if added at ``now``."""
    task = core.command_task([sys.executable, "-c", code])
    made = core.make_job(name, trigger=triggers.build(now=now, **when), task=task, now=now)
    return core.put_job(made, root=root)


NOW = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)


def test_one_off_fires_once_and_only_when_due(root, spawn_inline):
    job(root, "hello", "print('hi from the job')", now=NOW, in_="10h")
    early = core.tick(root=root, now=NOW + timedelta(hours=9, minutes=59), spawn=spawn_inline)
    assert early["fired"] == []
    done = core.tick(root=root, now=NOW + timedelta(hours=10, seconds=20), spawn=spawn_inline)
    assert [f["job"] for f in done["fired"]] == ["hello"]
    (record,) = core.runs("hello", root=root)
    assert (record["status"], record["exit_code"], record["source"]) == ("ok", 0, "tick")
    assert record["last_line"] == "hi from the job"
    assert record["late_s"] is not None
    # the next tick finds nothing: the occurrence is claimed and the one-off is over
    again = core.tick(root=root, now=NOW + timedelta(hours=11), spawn=spawn_inline)
    assert again["fired"] == []
    assert core.next_run(core.get_job("hello", root=root), root=root) is None
    assert tools.ls(root=root) == [] and tools.ls(all=True, root=root)[0]["state"] == "done"


def test_a_machine_that_slept_catches_up_once(root, spawn_inline):
    job(root, "hourly", "print('x')", now=NOW, every="1h")
    woke = core.tick(root=root, now=NOW + timedelta(hours=5, minutes=7), spawn=spawn_inline)
    (fired,) = woke["fired"]
    assert fired["coalesced"] is True and fired["late_s"] == 7 * 60
    assert len(core.runs("hourly", root=root)) == 1
    assert core.tick(root=root, now=NOW + timedelta(hours=5, minutes=8), spawn=spawn_inline)["fired"] == []


def test_grace_turns_a_late_occurrence_into_a_recorded_miss(root, spawn_inline):
    task = core.command_task([sys.executable, "-c", "print('x')"])
    made = core.make_job("strict", trigger=triggers.build(now=NOW, in_="1h"), task=task, misfire_grace_s=300, now=NOW)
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
    with file_lock(data_dir(root) / "locks" / "job.slow.lock") as held:
        assert held
        # flock is per open file, so a second handle in this process contends like another process
        skipped = core.fire("slow", occurrence="k1", root=root)
    assert skipped["status"] == "skipped_overlap"
    assert core.fire("slow", occurrence="k2", root=root)["status"] == "ok"


def test_failure_timeout_and_missing_program_are_told_apart(root, tmp_path, clock):
    job(root, "fails", "import sys; print('boom'); sys.exit(3)", now=NOW, every="1h")
    failed = core.fire("fails", root=root)
    assert (failed["status"], failed["exit_code"], failed["last_line"]) == ("failed", 3, "boom")

    task = core.command_task([sys.executable, "-c", "import time; time.sleep(30)"])
    core.put_job(core.make_job("hangs", trigger=triggers.build(now=NOW, every="1h"), task=task, timeout_s=0.5, now=NOW), root=root)
    timed_out = core.fire("hangs", root=root)
    assert timed_out["status"] == "timeout" and timed_out["duration_s"] < 10

    script = tmp_path / "gone.sh"
    script.write_text("#!/bin/sh\necho hi\n")
    script.chmod(0o755)
    core.put_job(core.make_job("gone", trigger=triggers.build(now=NOW, every="1h"), task=core.command_task([str(script)]), now=NOW), root=root)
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
    task = core.command_task([sys.executable, "-c", code], env={"GREETING": "hi"}, env_file=str(env_file))
    assert "s3cret" not in json.dumps(task)  # the secret's value is never in the record
    core.put_job(core.make_job("envy", trigger=triggers.build(now=NOW, every="1h"), task=task, now=NOW), root=root)
    assert core.fire("envy", occurrence="k", root=root)["status"] == "ok"
    seen = json.loads(out.read_text())
    assert seen["GREETING"] == "hi" and seen["API_TOKEN"] == "s3cret" and seen["PLAIN"] == "1"
    assert seen["WHENTHEN_JOB"] == "envy" and seen["WHENTHEN_OCCURRENCE"] == "k" and seen[core.FIRE_ENV] == "1"
    assert "SECRET_IN_SHELL" not in seen
    assert seen["PATH"] == os.environ["PATH"]


def test_a_scheduled_run_may_not_schedule(root, monkeypatch):
    monkeypatch.setenv(core.FIRE_ENV, "1")
    task = core.command_task([sys.executable, "-c", "pass"])
    with pytest.raises(core.JobError, match="may not add or change jobs"):
        core.put_job(core.make_job("sneaky", trigger=triggers.build(now=NOW, every="1h"), task=task, now=NOW), root=root)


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
    core.put_job(core.make_job("dup", trigger=trig, task=task, now=NOW), replace=True, root=root)


def test_pause_resume_and_remove(root, spawn_inline):
    job(root, "p", "print('x')", now=NOW, every="1h")
    core.set_paused("p", True, root=root)
    assert core.tick(root=root, now=NOW + timedelta(hours=3), spawn=spawn_inline)["fired"] == []
    core.set_paused("p", False, root=root, now=NOW + timedelta(hours=3, minutes=10))
    # what was missed while paused is not replayed; the next one fires
    assert core.tick(root=root, now=NOW + timedelta(hours=3, minutes=11), spawn=spawn_inline)["fired"] == []
    assert len(core.tick(root=root, now=NOW + timedelta(hours=4, minutes=1), spawn=spawn_inline)["fired"]) == 1
    kept = core.remove_job("p", root=root)
    assert kept.is_file() and json.loads(kept.read_text())["name"] == "p"
    with pytest.raises(core.JobError, match="no job named 'p'"):
        core.get_job("p", root=root)


def test_one_bad_job_does_not_stop_the_tick(root, spawn_inline):
    job(root, "good", "print('x')", now=NOW, every="1h")
    core.jobs_store(root)["broken"] = {"name": "broken", "trigger": {"kind": "place"}, "created_at": "2026-12-02T10:00:00+00:00", "policy": {}}
    result = core.tick(root=root, now=NOW + timedelta(hours=1, minutes=1), spawn=spawn_inline)
    assert [f["job"] for f in result["fired"]] == ["good"]
    assert result["errors"][0]["job"] == "broken"


def test_the_tick_leaves_a_heartbeat(root, spawn_inline):
    assert core.clock_heartbeat(root=root)["stale"] is True
    core.tick(root=root, now=NOW, spawn=spawn_inline)
    beat = core.clock_heartbeat(root=root, now=NOW + timedelta(seconds=30))
    assert beat["stale"] is False and beat["age_s"] == 30
    assert core.clock_heartbeat(root=root, now=NOW + timedelta(minutes=10))["stale"] is True


def test_old_run_records_are_pruned(root):
    job(root, "chatty", "print('x')", now=NOW, every="1h")
    for i in range(6):
        core.fire("chatty", occurrence=f"k{i}", root=root, keep_runs=3)
    folder = core.runs_dir("chatty", root)
    assert len(list(folder.glob("*.json"))) == 3 and len(list(folder.glob("*.log"))) == 3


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


def test_an_occurrence_that_could_not_be_started_is_retried_by_the_next_tick(root, spawn_inline):
    job(root, "retry", "print('x')", now=NOW, every="1h")

    def broken(*args, **kwargs):
        raise OSError("cannot fork")

    later = NOW + timedelta(hours=1, minutes=1)
    failed = core.tick(root=root, now=later, spawn=broken)
    assert failed["fired"] == [] and "cannot fork" in failed["errors"][0]["error"]
    assert core.clock_heartbeat(root=root, now=later)["tick_errors"][0]["job"] == "retry"
    again = core.tick(root=root, now=later + timedelta(minutes=1), spawn=spawn_inline)
    assert [f["job"] for f in again["fired"]] == ["retry"]
    assert core.clock_heartbeat(root=root, now=later + timedelta(minutes=1))["tick_errors"] == []


def test_the_clock_log_cannot_grow_without_bound(root, spawn_inline):
    from whenthen.store import data_dir

    log = data_dir(root) / "clock.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("x" * (core.MAX_CLOCK_LOG_BYTES + 5000))
    core.tick(root=root, now=NOW, spawn=spawn_inline)
    assert log.stat().st_size == core.MAX_CLOCK_LOG_BYTES // 10
