"""Reports of jobs that keep failing: when one is raised, how it is delivered, what GitHub is told."""

import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from whenthen import alerts, core, github_issue, tools
from whenthen.store import file_lock, lock_path
from whenthen.__main__ import main


def _recorder(tmp_path, *, exit_status=0):
    """A report command that appends the event it was given to a file, and the file."""
    seen = tmp_path / "seen.jsonl"
    script = tmp_path / "recorder.py"
    script.write_text(
        "import json, os, sys\n"
        f"open({str(seen)!r}, 'a').write(json.dumps({{k: v for k, v in os.environ.items() if k.startswith('WHENTHEN_')}}) + '\\n')\n"
        f"sys.exit({exit_status})\n"
    )
    return f"{sys.executable} {script}", seen


def _events(seen):
    return (
        [json.loads(line) for line in seen.read_text().splitlines()]
        if seen.exists()
        else []
    )


def _flaky_job(name, tmp_path, root, clock, **more):
    """A job that fails until ``<name>.ok`` exists."""
    flag = tmp_path / f"{name}.ok"
    tools.add(
        name,
        command=f"{sys.executable} -c \"import os, sys; print('ran'); sys.exit(0 if os.path.exists({str(flag)!r}) else 3)\"",
        every="1h", root=root, clock=clock, confirmed_by="test", **more,
    )  # fmt: skip
    return flag


@pytest.fixture
def deliver_inline(monkeypatch):
    """Reports started by the tick are delivered in this process."""
    monkeypatch.setattr(
        alerts,
        "spawn_report",
        lambda name, *, root=None: alerts.deliver(name, root=root),
    )


def test_health_counts_only_runs_that_tried_the_task():
    records = [
        {"status": "skipped_overlap"},
        {
            "status": "failed",
            "started_at": "2026-12-04T10:02:00+00:00",
            "last_line": "boom",
        },
        {"status": "missed"},
        {"status": "timeout", "started_at": "2026-12-04T10:00:00+00:00"},
        {"status": "ok", "started_at": "2026-12-04T09:00:00+00:00"},
        {"status": "failed", "started_at": "2026-12-04T08:00:00+00:00"},
    ]
    found = alerts.health(records)
    assert found == {
        "streak": 2, "since": "2026-12-04T10:00:00+00:00", "recovered": False,
        "status": "failed", "last_line": "boom", "detail": "",
    }  # fmt: skip
    assert alerts.health(records[4:])["recovered"] is True
    assert alerts.health([]) == {
        "streak": 0, "since": None, "recovered": False, "status": None, "last_line": "", "detail": "",
    }  # fmt: skip
    # the runs of an earlier definition of the job say nothing about this one
    assert alerts.health(records, since="2026-12-04T10:01:00+00:00")["streak"] == 1


@pytest.mark.parametrize(
    "detail, want",
    [(5, "5"), (["x"], "['x']"), ("a\x00b", "ab"), ("x" * 5000, "x" * 300), ("one\ntwo", "one"), (None, "")],
)
def test_a_damaged_detail_still_reaches_a_report_as_text(root, detail, want):
    found = alerts.health([{"status": "error", "started_at": "2026-12-04T10:00:00+00:00", "detail": detail}])
    assert found["detail"] == want
    alert = alerts.make_alert("failing", {"name": "j", "trigger": {}}, {**found, "detail": detail}, datetime(2026, 12, 4, tzinfo=timezone.utc))
    task = core.command_task([sys.executable, "-c", "pass"])
    env = alerts.report_environment(alert, task, root=root)
    assert env["WHENTHEN_DETAIL"] == want  # a str, no NUL, short: the report command can start


def test_a_last_line_with_a_nul_does_not_stop_the_report(root):
    """A log whose last line holds a NUL still gets its failure reported (#95)."""
    found = {"streak": 1, "since": None, "status": "failed", "last_line": "x\x00y", "detail": ""}
    alert = alerts.make_alert("failing", {"name": "j", "trigger": {}}, found, datetime(2026, 12, 4, tzinfo=timezone.utc))
    task = core.command_task([sys.executable, "-c", "pass"])
    env = alerts.report_environment(alert, task, root=root)
    assert env["WHENTHEN_LAST_LINE"] == "xy"
    subprocess.run(task["argv"], env=env, check=True)  # an env value with a NUL is refused here


def test_a_refused_run_hands_its_detail_to_the_report():
    """A run that was refused has no log, so no last line: its detail says why (#28)."""
    refused = {
        "status": "error",
        "started_at": "2026-12-04T10:00:00+00:00",
        "detail": "refused: the guard subscription_only is on",
    }
    found = alerts.health([refused])
    assert found["last_line"] == ""
    assert found["detail"] == refused["detail"]
    alert = alerts.make_alert(
        "failing", {"name": "j", "trigger": {}}, found, datetime(2026, 12, 4, tzinfo=timezone.utc)
    )
    assert alert["detail"] == refused["detail"]


def test_nothing_is_watched_until_a_command_is_set(root, clock, tmp_path):
    _flaky_job("quiet", tmp_path, root, clock)
    for _ in range(4):
        assert tools.fire("quiet", root=root)["status"] == "failed"
    assert list(alerts.alerts_store(root)) == []
    assert tools.tick(root=root)["reports"] == []
    assert tools.on_failure(root=root) == {
        "set": False, "command": None, "streak": None, "timeout_s": None, "alerts": [],
    }  # fmt: skip


def test_a_streak_is_reported_once_and_recovery_once(
    root, clock, tmp_path, deliver_inline
):
    command, seen = _recorder(tmp_path)
    assert tools.on_failure(command=command, root=root)["streak"] == 3
    flag = _flaky_job("nightly", tmp_path, root, clock, owner_repo="octo/tool")
    tools.fire("nightly", root=root)
    tools.fire("nightly", root=root)
    assert (
        list(alerts.alerts_store(root)) == [] and tools.tick(root=root)["reports"] == []
    )
    tools.fire("nightly", root=root)  # the third failure in a row
    assert alerts.alerts_store(root)["nightly"]["report"]["status"] == "pending"
    assert tools.tick(root=root)["reports"] == ["nightly"]
    (event,) = _events(seen)
    assert (
        event["WHENTHEN_EVENT"], event["WHENTHEN_JOB"], event["WHENTHEN_STATUS"],
        event["WHENTHEN_STREAK"], event["WHENTHEN_LAST_LINE"], event["WHENTHEN_OWNER_REPO"],
        event["WHENTHEN_WHEN"],
    ) == ("failing", "nightly", "failed", "3", "ran", "octo/tool", "every 1h")  # fmt: skip
    assert event["WHENTHEN_SINCE"] and event["WHENTHEN_DATA_DIR"] == root
    assert alerts.alerts_store(root)["nightly"]["report"]["status"] == "ok"

    tools.fire("nightly", root=root)  # still failing: said already
    assert tools.tick(root=root)["reports"] == [] and len(_events(seen)) == 1

    flag.write_text("")
    assert tools.fire("nightly", root=root)["status"] == "ok"
    assert tools.tick(root=root)["reports"] == ["nightly"]
    assert [e["WHENTHEN_EVENT"] for e in _events(seen)] == ["failing", "recovered"]
    assert list(alerts.alerts_store(root)) == []  # nothing left to watch
    tools.fire("nightly", root=root)
    assert tools.tick(root=root)["reports"] == [] and len(_events(seen)) == 2


def test_a_job_sets_its_own_streak_and_zero_means_never(
    root, clock, tmp_path, deliver_inline
):
    command, seen = _recorder(tmp_path)
    tools.on_failure(command=command, streak=5, root=root)
    _flaky_job("touchy", tmp_path, root, clock, on_failure_streak=1)
    _flaky_job("known-bad", tmp_path, root, clock, on_failure_streak=0)
    tools.fire("touchy", root=root)
    for _ in range(6):
        tools.fire("known-bad", root=root)
    assert tools.tick(root=root)["reports"] == ["touchy"]
    assert [e["WHENTHEN_JOB"] for e in _events(seen)] == ["touchy"]
    with pytest.raises(core.JobError, match="0: never report"):
        tools.add("x", command="echo a", every="1h", on_failure_streak=-1, root=root, clock=clock)  # fmt: skip
    with pytest.raises(core.JobError, match="owner/name"):
        tools.add("x", command="echo a", every="1h", owner_repo="just-a-name", root=root, clock=clock)  # fmt: skip


def test_setting_the_command_reports_what_is_already_failing(
    root, clock, tmp_path, deliver_inline
):
    _flaky_job("old-trouble", tmp_path, root, clock)
    for _ in range(3):
        tools.fire("old-trouble", root=root)
    command, seen = _recorder(tmp_path)
    shown = tools.on_failure(command=command, root=root)
    assert [a["job"] for a in shown["alerts"]] == ["old-trouble"]
    assert tools.tick(root=root)["reports"] == ["old-trouble"]
    assert _events(seen)[0]["WHENTHEN_EVENT"] == "failing"
    assert tools.on_failure(off=True, root=root)["set"] is False
    assert tools.tick(root=root)["reports"] == []
    with pytest.raises(core.JobError, match="give nothing else"):
        tools.on_failure(off=True, streak=2, root=root)
    with pytest.raises(core.JobError, match="--command"):
        tools.on_failure(streak=2, root=root)
    with pytest.raises(core.JobError, match="from 1 to 20"):
        tools.on_failure(command=command, streak=0, root=root)


def test_a_report_that_fails_is_tried_again_later_then_given_up(
    root, clock, tmp_path, deliver_inline
):
    command, seen = _recorder(tmp_path, exit_status=1)
    tools.on_failure(command=command, streak=1, root=root)
    _flaky_job("unlucky", tmp_path, root, clock)
    tools.fire("unlucky", root=root)
    now = core.utcnow()
    assert alerts.deliver_due(root=root, now=now) == ["unlucky"]
    report = alerts.alerts_store(root)["unlucky"]["report"]
    assert (report["status"], report["tries"]) == ("failed", 1)
    assert alerts.deliver_due(root=root, now=now + timedelta(seconds=60)) == []
    for n in range(2, alerts.MAX_REPORT_TRIES + 1):
        later = now + timedelta(seconds=n * alerts.REPORT_RETRY_SECONDS)
        assert alerts.deliver_due(root=root, now=later) == ["unlucky"]
    much_later = now + timedelta(days=1)
    assert alerts.deliver_due(root=root, now=much_later) == []
    assert len(_events(seen)) == alerts.MAX_REPORT_TRIES
    problems = tools.status(root=root, clock=clock)["problems"]
    assert any(
        "the failing report could not be delivered after 5 tries" in p
        and "no more tries" in p
        and "`whenthen report unlucky`" in p
        for p in problems
    )


def test_removing_a_failing_job_is_reported(root, clock, tmp_path, deliver_inline):
    command, seen = _recorder(tmp_path)
    tools.on_failure(command=command, streak=1, root=root)
    _flaky_job("short-lived", tmp_path, root, clock, owner_repo="octo/tool")
    tools.fire("short-lived", root=root)
    tools.tick(root=root)
    tools.rm("short-lived", root=root)
    assert tools.tick(root=root)["reports"] == ["short-lived"]
    last = _events(seen)[-1]
    assert (last["WHENTHEN_EVENT"], last["WHENTHEN_OWNER_REPO"]) == (
        "removed",
        "octo/tool",
    )
    assert list(alerts.alerts_store(root)) == []


def test_report_by_hand_sends_a_trial_event_and_records_nothing(root, clock, tmp_path):
    with pytest.raises(core.JobError, match="no command is set"):
        tools.report("anything", root=root)
    command, seen = _recorder(tmp_path)
    tools.on_failure(command=command, root=root)
    _flaky_job("trial", tmp_path, root, clock)
    with pytest.raises(core.JobError, match="no report is waiting"):
        tools.report("trial", root=root)
    with pytest.raises(core.JobError, match="an event is one of"):
        tools.report("trial", event="exploded", root=root)
    sent = tools.report("trial", event="failing", root=root)
    assert (sent["status"], sent["event"]) == ("ok", "failing")
    assert _events(seen)[0]["WHENTHEN_EVENT"] == "failing"
    assert list(alerts.alerts_store(root)) == []


def test_status_exit_code(root, clock, tmp_path, monkeypatch, capsys):
    assert tools.status(exit_code=True, root=root, clock=clock).exit_status == 0
    _flaky_job("bad", tmp_path, root, clock)
    tools.fire("bad", root=root)
    core.tick(root=root, spawn=lambda *a, **k: None)
    assert tools.status(root=root, clock=clock).exit_status == 0  # only when asked
    assert tools.status(exit_code=True, root=root, clock=clock).exit_status == 1
    monkeypatch.setenv("WHENTHEN_DATA_DIR", root)
    monkeypatch.setattr(tools, "_clock_for", lambda *a, **k: clock)
    assert main(["status"]) == 0
    capsys.readouterr()
    assert main(["status", "--exit-code"]) == 1
    assert (
        json.loads(capsys.readouterr().out)["ok"] is False
    )  # the report is still printed


def _write_run(root, name, key, status, *, age_s=0, **more):
    """A run record written by hand, ``age_s`` seconds old."""
    folder = core.runs_dir(name, root)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{key}.json"
    started = core.iso(core.utcnow() - timedelta(seconds=age_s))
    path.write_text(
        json.dumps(
            {
                "job": name,
                "occurrence": key,
                "status": status,
                "started_at": started,
                **more,
            }
        )
    )
    stamp = time.time() - age_s
    os.utime(path, (stamp, stamp))
    return path


def test_a_run_that_was_killed_counts_and_is_seen_before_the_next_run(
    root, clock, tmp_path, deliver_inline
):
    command, seen = _recorder(tmp_path)
    tools.on_failure(command=command, streak=2, root=root)
    _flaky_job("killed", tmp_path, root, clock)
    # two runs that started and left no result: their process is gone
    _write_run(root, "killed", "k1", "started", age_s=-5, pid=2**22 + 12345)
    _write_run(root, "killed", "k2", "started", age_s=-10, pid=2**22 + 12346)
    assert [r["status"] for r in core.runs("killed", root=root)] == ["interrupted"] * 2
    tools.fire("killed", root=root)  # looked at before this run starts
    assert tools.tick(root=root)["reports"] == ["killed"]
    (event,) = _events(seen)
    assert (event["WHENTHEN_EVENT"], event["WHENTHEN_STATUS"]) == (
        "failing",
        "interrupted",
    )


def test_a_run_of_another_machine_is_not_called_interrupted(root, clock, tmp_path):
    """Whether it still goes on is known there only: a shared data root shows it as started."""
    command, _ = _recorder(tmp_path)
    tools.on_failure(command=command, root=root)
    _flaky_job("shared", tmp_path, root, clock)
    _write_run(root, "shared", "k1", "started", age_s=-5, pid=1, machine="elsewhere")
    assert [r["status"] for r in core.runs("shared", root=root)] == ["started"]
    status = tools.status(root=root, clock=clock)
    assert status["failing"] == [] and tools.tick(root=root)["reports"] == []
    here = core.this_machine().partition(".")[0].upper() + ".local"
    _write_run(root, "shared", "k2", "started", age_s=-9, pid=2**22 + 1, machine=here)
    newest = core.runs("shared", root=root)[0]
    assert (newest["occurrence"], newest["status"]) == ("k2", "interrupted")


def test_skipped_runs_between_failures_do_not_hide_a_streak(root, clock, tmp_path):
    command, _ = _recorder(tmp_path)
    tools.on_failure(command=command, root=root)
    _flaky_job("hangs", tmp_path, root, clock)
    # a job that runs every minute and hangs for an hour: one timeout, then skips
    age = 0
    for hour in range(3):
        for skip in range(59):
            age += 1
            _write_run(
                root, "hangs", f"s{hour}-{skip}", "skipped_overlap", age_s=-3600 + age
            )
        age += 1
        _write_run(root, "hangs", f"t{hour}", "timeout", age_s=-3600 + age)
    assert alerts.watch("hangs", root=root)["streak"] == 3
    # and pruning keeps the failures of a streak that is still going
    core._prune("hangs", keep=100, root=root)
    kept = sorted(p.stem for p in core.runs_dir("hangs", root).glob("t*.json"))
    assert kept == ["t0", "t1", "t2"]
    assert len(list(core.runs_dir("hangs", root).glob("*.json"))) == 100 + 2
    # once a run ends ok, the old failures beyond the kept ones go
    _write_run(root, "hangs", "fine", "ok", age_s=-7200)
    for n in range(100):
        _write_run(root, "hangs", f"later{n}", "skipped_overlap", age_s=-7300 - n)
    core._prune("hangs", keep=100, root=root)
    assert list(core.runs_dir("hangs", root).glob("t*.json")) == []


def test_a_job_that_runs_once_is_reported_at_its_first_failure(
    root, clock, tmp_path, deliver_inline
):
    command, seen = _recorder(tmp_path)
    tools.on_failure(command=command, root=root)
    tools.add("once", command=f"{sys.executable} -c 'raise SystemExit(4)'", in_="1h", confirmed_by="test", root=root, clock=clock)  # fmt: skip
    tools.fire("once", root=root)
    assert tools.tick(root=root)["reports"] == ["once"]
    with pytest.raises(core.JobError, match="at most 20"):
        tools.add("x", command="echo a", every="1h", on_failure_streak=21, root=root, clock=clock)  # fmt: skip
    with pytest.raises(core.JobError, match="from 1 to 20"):
        tools.on_failure(command=command, streak=21, root=root)


def test_recovery_before_any_report_was_started_sends_nothing(
    root, clock, tmp_path, deliver_inline
):
    command, seen = _recorder(tmp_path, exit_status=1)
    tools.on_failure(command=command, streak=1, root=root)
    flag = _flaky_job("quick", tmp_path, root, clock)
    tools.fire("quick", root=root)  # failing, not yet sent
    flag.write_text("")
    tools.fire("quick", root=root)  # ok again before the tick
    assert list(alerts.alerts_store(root)) == []
    assert tools.tick(root=root)["reports"] == [] and _events(seen) == []
    # once a try was started the recovery is sent, even though the try was recorded as
    # failed: a command stopped at its timeout may have done its work
    flag.unlink()
    tools.fire("quick", root=root)
    assert tools.tick(root=root)["reports"] == ["quick"]
    assert alerts.alerts_store(root)["quick"]["report"]["status"] == "failed"
    flag.write_text("")
    tools.fire("quick", root=root)
    assert alerts.alerts_store(root)["quick"]["event"] == "recovered"


def test_a_told_failure_keeps_its_recovery_through_a_second_failure(
    root, clock, tmp_path, deliver_inline
):
    command, seen = _recorder(tmp_path)
    tools.on_failure(command=command, streak=1, root=root)
    flag = _flaky_job("bouncy", tmp_path, root, clock, owner_repo="octo/tool")
    tools.fire("bouncy", root=root)
    tools.tick(root=root)  # failing: told
    flag.write_text("")
    tools.fire("bouncy", root=root)  # recovered, waiting for the tick
    flag.unlink()
    tools.fire("bouncy", root=root)  # failing again before the recovery went out
    again = alerts.alerts_store(root)["bouncy"]
    assert (again["event"], again["told"], again["report"]["tries"]) == (
        "failing",
        True,
        0,
    )
    flag.write_text("")
    tools.fire("bouncy", root=root)  # and ok again, still before the tick
    assert alerts.alerts_store(root)["bouncy"]["event"] == "recovered"
    assert tools.tick(root=root)["reports"] == ["bouncy"]
    assert [e["WHENTHEN_EVENT"] for e in _events(seen)] == ["failing", "recovered"]
    # the same when it is removed instead
    flag.unlink()
    tools.fire("bouncy", root=root)
    tools.tick(root=root)
    flag.write_text("")
    tools.fire("bouncy", root=root)
    flag.unlink()
    tools.fire("bouncy", root=root)
    tools.rm("bouncy", root=root)
    assert tools.tick(root=root)["reports"] == ["bouncy"]
    assert _events(seen)[-1]["WHENTHEN_EVENT"] == "removed"


def test_a_late_report_gives_the_whole_streak_and_skips_finished_one_offs(
    root, clock, tmp_path, spawn_inline
):
    _flaky_job("long-bad", tmp_path, root, clock)
    for n in range(7):
        tools.fire("long-bad", root=root)
    tools.add("ran-once", command=f"{sys.executable} -c 'raise SystemExit(4)'", in_="1h", confirmed_by="test", root=root, clock=clock)  # fmt: skip
    late = core.utcnow() + timedelta(hours=2)
    assert len(core.tick(root=root, now=late, spawn=spawn_inline)["fired"]) >= 1
    job = core.jobs_store(root)["ran-once"]
    assert core.runs("ran-once", root=root)[0]["status"] == "failed"
    assert core.job_state(job, root=root, now=late) == "done"
    command, _ = _recorder(tmp_path)
    tools.on_failure(command=command, root=root)
    assert (
        alerts.watch_all(root=root, now=late) == []
    )  # long-bad was raised when the command was set
    (alert,) = tools.on_failure(root=root)["alerts"]
    failed = core.runs("long-bad", limit=50, root=root)  # the tick ran it once more
    assert len(failed) >= 7 and (alert["job"], alert["streak"], alert["since"]) == (
        "long-bad",
        len(failed),
        failed[-1]["started_at"],
    )


def test_settings_that_cannot_be_read_are_not_written_over(root, tmp_path):
    command, _ = _recorder(tmp_path)
    tools.on_failure(command=command, root=root)
    first = alerts.installation_id(root)
    alerts.settings_path(root).write_text(
        alerts.settings_path(root).read_text() + "garbage"
    )
    with pytest.raises(core.JobError, match="cannot be read"):
        tools.on_failure(command=command, streak=2, root=root)
    assert alerts.settings_path(root).read_text().endswith("garbage")
    assert (
        alerts.installation_id(root) == first
        and tools.on_failure(root=root)["set"] is False
    )
    alerts.installation_path(root).write_text("")  # an empty id file is made good, once
    assert alerts.installation_id(root) == alerts.installation_id(root) != ""


def test_a_spawn_that_fails_is_tried_again_and_a_trial_keeps_its_own_log(
    root, clock, tmp_path
):
    command, seen = _recorder(tmp_path)
    tools.on_failure(command=command, streak=1, root=root)
    _flaky_job("unspawned", tmp_path, root, clock)
    tools.fire("unspawned", root=root)

    def no_process(name, *, root=None):
        raise OSError("fork: resource temporarily unavailable")

    now = core.utcnow()
    assert alerts.deliver_due(root=root, now=now, spawn=no_process) == []
    assert alerts.alerts_store(root)["unspawned"]["report"]["tries"] == 1
    later = now + timedelta(seconds=alerts.REPORT_RETRY_SECONDS + 1)
    assert alerts.deliver_due(root=root, now=later, spawn=lambda name, *, root=None: None) == ["unspawned"]  # fmt: skip
    alerts.report_log_path("unspawned", root).write_text("the real report's log\n")
    tools.report("unspawned", event="failing", root=root)
    assert (
        alerts.report_log_path("unspawned", root).read_text()
        == "the real report's log\n"
    )
    assert alerts.report_log_path("unspawned", root).with_suffix(".trial.log").exists()


def test_recovery_is_reported_where_the_failure_was(
    root, clock, tmp_path, deliver_inline
):
    command, seen = _recorder(tmp_path)
    tools.on_failure(command=command, streak=1, root=root)
    flag = _flaky_job("moved", tmp_path, root, clock, owner_repo="octo/old")
    tools.fire("moved", root=root)
    tools.tick(root=root)
    flag.write_text("")
    _flaky_job("moved", tmp_path, root, clock, owner_repo="octo/new", replace=True)
    assert (
        alerts.alerts_store(root)["moved"]["event"] == "failing"
    )  # a replace is not a recovery
    tools.fire("moved", root=root)
    tools.tick(root=root)
    assert [(e["WHENTHEN_EVENT"], e["WHENTHEN_OWNER_REPO"]) for e in _events(seen)] == [
        ("failing", "octo/old"), ("recovered", "octo/old"),
    ]  # fmt: skip


def test_a_paused_job_is_not_newly_reported(root, clock, tmp_path, deliver_inline):
    _flaky_job("resting", tmp_path, root, clock)
    for _ in range(3):
        tools.fire("resting", root=root)
    tools.pause("resting", root=root)
    command, seen = _recorder(tmp_path)
    assert tools.on_failure(command=command, root=root)["alerts"] == []
    tools.resume("resting", root=root)
    tools.fire("resting", root=root)
    assert tools.tick(root=root)["reports"] == ["resting"]


def test_a_report_that_cannot_even_start_is_a_failed_try(
    root, clock, tmp_path, deliver_inline
):
    secrets = tmp_path / "report.env"
    secrets.write_text("TOKEN=x\n")
    command, seen = _recorder(tmp_path)
    tools.on_failure(command=command, streak=1, env_file=str(secrets), root=root)
    _flaky_job("stuck", tmp_path, root, clock)
    tools.fire("stuck", root=root)
    secrets.unlink()
    assert tools.tick(root=root)["reports"] == ["stuck"]
    report = alerts.alerts_store(root)["stuck"]["report"]
    assert report["status"] == "failed" and "could not be run" in report["detail"]
    assert any("stuck: the failing report could not be delivered after 1 try" in p
               for p in tools.status(root=root, clock=clock)["problems"])  # fmt: skip
    # a report whose process died without a word, every time: said too
    store = alerts.alerts_store(root)
    store["stuck"] = {**store["stuck"], "report": {"status": "pending", "tries": alerts.MAX_REPORT_TRIES, "last_try": core.iso(core.utcnow())}}  # fmt: skip
    assert any("never said how it went" in p and "no more tries" in p
               for p in tools.status(root=root, clock=clock)["problems"])  # fmt: skip


def test_the_detail_of_a_failed_report_is_of_that_try(root, clock, tmp_path):
    command, _ = _recorder(tmp_path, exit_status=7)
    tools.on_failure(command=command, streak=1, root=root)
    _flaky_job("mute", tmp_path, root, clock)
    alerts.report_log_path("mute", root).parent.mkdir(parents=True)
    alerts.report_log_path("mute", root).write_text(
        "mute: opened https://example.invalid/1\n"
    )
    tools.fire("mute", root=root)
    alerts.claim_due(root=root)
    assert alerts.deliver("mute", root=root)["last_line"] == ""
    assert alerts.alerts_store(root)["mute"]["report"]["detail"] == "exit 7"


def test_one_bad_alert_file_stops_neither_the_tick_nor_the_other_reports(
    root, clock, tmp_path, deliver_inline
):
    command, seen = _recorder(tmp_path)
    tools.on_failure(command=command, streak=1, root=root)
    _flaky_job("zed", tmp_path, root, clock)
    tools.fire("zed", root=root)
    folder = Path(root) / "alerts"
    (folder / "aaa.json").write_text("[1]")
    (folder / "bbb.json").write_text("{not json")
    assert tools.tick(root=root)["reports"] == ["zed"]
    problems = tools.status(root=root, clock=clock)["problems"]
    assert sum("cannot be read; remove that file" in p for p in problems) == 2
    assert not any("whenthen report aaa" in p for p in problems)

    # and whatever else goes wrong in there, the tick still answers
    def broken(**kwargs):
        raise RuntimeError("disk on fire")

    import whenthen.alerts as module

    original, module.deliver_due = module.deliver_due, broken
    try:
        result = tools.tick(root=root)
    finally:
        module.deliver_due = original
    assert result["reports"] == [] and "disk on fire" in result["report_error"]


def test_a_long_report_timeout_spaces_the_tries(root, clock, tmp_path):
    command, _ = _recorder(tmp_path, exit_status=1)
    tools.on_failure(command=command, streak=1, timeout="15m", root=root)
    _flaky_job("slow", tmp_path, root, clock)
    tools.fire("slow", root=root)
    now = core.utcnow()
    assert alerts.claim_due(root=root, now=now) == ["slow"]
    assert alerts.claim_due(root=root, now=now + timedelta(seconds=901)) == []
    assert alerts.claim_due(root=root, now=now + timedelta(seconds=961)) == ["slow"]


def test_a_delivery_that_the_job_overtook_writes_nothing(root, clock, tmp_path):
    command, _ = _recorder(tmp_path)
    tools.on_failure(command=command, streak=1, root=root)
    flag = _flaky_job("fast", tmp_path, root, clock)
    tools.fire("fast", root=root)
    alerts.claim_due(root=root)

    def run_while_the_job_recovers(task, env, log_path, timeout_s):
        flag.write_text("")
        tools.fire(
            "fast", root=root
        )  # ok: the alert becomes `recovered` under the command's feet
        return "ok", 0, ""

    alerts.deliver("fast", root=root, run=run_while_the_job_recovers)
    alert = alerts.alerts_store(root)["fast"]
    assert (alert["event"], alert["report"]["status"]) == ("recovered", "pending")


def test_the_lock_can_be_waited_for(tmp_path):
    path = tmp_path / "a.lock"
    with file_lock(path) as mine:
        assert mine
        with file_lock(path) as second:
            assert second is False
        release = threading.Timer(0.2, lambda: None)
    held = threading.Event()

    def hold():
        with file_lock(path):
            held.set()
            time.sleep(0.3)

    thread = threading.Thread(target=hold)
    thread.start()
    held.wait(2)
    with file_lock(path, wait=0.05) as too_soon:
        assert too_soon is False
    with file_lock(path, wait=3) as waited:
        assert waited is True
    thread.join()
    release.cancel()


def test_the_tick_really_starts_the_report_process(root, clock, tmp_path, monkeypatch):
    here = str(Path(tools.__file__).resolve().parent.parent)
    monkeypatch.setenv("PYTHONPATH", here)
    command, seen = _recorder(tmp_path)
    tools.on_failure(command=command, streak=1, root=root)
    _flaky_job("real", tmp_path, root, clock)
    tools.fire("real", root=root)
    assert tools.tick(root=root)["reports"] == ["real"]
    deadline = time.time() + 30
    while (
        time.time() < deadline
        and alerts.alerts_store(root)["real"]["report"]["status"] != "ok"
    ):
        time.sleep(0.2)
    assert alerts.alerts_store(root)["real"]["report"]["status"] == "ok"
    (event,) = _events(seen)
    assert event["WHENTHEN_INSTALLATION"] == alerts.installation_id(root)


def test_python_placeholder_and_the_installation_id(root, tmp_path):
    shown = tools.on_failure(command="{python} -m whenthen.github_issue --repo octo/tool", confirmed_by="test", root=root)  # fmt: skip
    assert shown["command"].startswith(f"{sys.executable} -m whenthen.github_issue")
    first = alerts.installation_id(root)
    assert len(first) == 12 and alerts.installation_id(root) == first
    tools.on_failure(off=True, root=root)
    assert alerts.installation_id(root) == first  # kept when the command is removed


# ---------------------------------------------------------------------- the GitHub command


class FakeGh:
    """An in-memory GitHub, driven through the ``gh`` arguments the command uses."""

    def __init__(self, *, visibility=None):
        self.visibility = visibility or {}
        self.issues = {}  # repo -> list of {number, title, body, comments, open}
        self.calls = []
        self.fail = False

    def __call__(self, *args, input=None):
        self.calls.append(args)
        if self.fail:
            return 1, "HTTP 502"
        kind, verb = args[0], args[1]
        if (kind, verb) == ("repo", "view"):
            return 0, self.visibility.get(args[2], "PRIVATE") + "\n"
        repo = args[args.index("-R") + 1]
        issues = self.issues.setdefault(repo, [])
        if verb == "list":
            return 0, json.dumps(
                [
                    {"number": i["number"], "body": i["body"]}
                    for i in issues
                    if i["open"]
                ]
            )
        if verb == "create":
            number = len(issues) + 1
            issues.append(
                {"number": number, "title": args[args.index("--title") + 1], "body": input,
                 "comments": [], "open": True}
            )  # fmt: skip
            return 0, f"https://github.com/{repo}/issues/{number}\n"
        issue = next(i for i in issues if i["number"] == int(args[2]))
        if verb == "view":
            return 0, json.dumps(
                {"number": issue["number"], "body": issue["body"],
                 "comments": [{"body": c} for c in issue["comments"]]}
            )  # fmt: skip
        if verb == "comment":
            issue["comments"].append(input)
            return 0, ""
        if verb == "close":
            issue["comments"].append(args[args.index("--comment") + 1])
            issue["open"] = False
            return 0, ""
        raise AssertionError(f"unexpected gh call: {args}")


def _env(event, **more):
    return {
        "WHENTHEN_EVENT": event, "WHENTHEN_JOB": "nightly", "WHENTHEN_STATUS": "failed",
        "WHENTHEN_STREAK": "3", "WHENTHEN_SINCE": "2026-12-04T02:00:00+00:00",
        "WHENTHEN_LAST_LINE": "TypeError: secret detail", "WHENTHEN_WHEN": "every 1h",
        "WHENTHEN_OWNER_REPO": "octo/tool", "WHENTHEN_INSTALLATION": "0123456789ab", **more,
    }  # fmt: skip


def test_an_issue_gives_the_reason_when_there_is_no_last_line():
    gh = FakeGh()
    env = _env("failing", WHENTHEN_LAST_LINE="", WHENTHEN_DETAIL="refused: guard on")
    assert github_issue.main([], env=env, gh=gh) == 0
    (issue,) = gh.issues["octo/tool"]
    assert "Why it failed: `refused: guard on`" in issue["body"]  # a private repository


def test_an_issue_keeps_a_detail_on_one_line_inside_its_code_span():
    gh = FakeGh()
    nasty = "first `@octocat` ping\nsecond line"
    env = _env("failing", WHENTHEN_LAST_LINE="", WHENTHEN_DETAIL=nasty)
    assert github_issue.main([], env=env, gh=gh) == 0
    body = gh.issues["octo/tool"][0]["body"]
    assert "``first `@octocat` ping second line``" in body and "\nsecond" not in body


def test_a_detail_stays_out_of_an_issue_in_a_public_repository():
    event = github_issue.event_from_environment(
        _env("failing", WHENTHEN_LAST_LINE="", WHENTHEN_DETAIL="refused: guard on")
    )
    assert "refused: guard on" not in github_issue._facts(event, with_last_line=False)
    assert "refused: guard on" in github_issue._facts(event, with_last_line=True)


def test_one_issue_per_job_updated_and_closed(capsys):
    gh = FakeGh()
    assert github_issue.main([], env=_env("failing"), gh=gh) == 0
    (issue,) = gh.issues["octo/tool"]
    assert issue["title"] == "Scheduled job nightly keeps failing"
    assert "Failed runs in a row: 3" in issue["body"] and "every 1h" in issue["body"]
    assert "TypeError: secret detail" in issue["body"]  # a private repository
    assert "<!-- whenthen: job=nightly installation=0123456789ab -->" in issue["body"]
    # the same event again (a retry): nothing is written twice
    assert github_issue.main([], env=_env("failing"), gh=gh) == 0
    assert len(gh.issues["octo/tool"]) == 1 and issue["comments"] == []
    assert "already says so" in capsys.readouterr().out
    # a new streak while the issue is still open: one comment
    again = _env("failing", WHENTHEN_SINCE="2026-12-05T02:00:00+00:00")
    assert github_issue.main([], env=again, gh=gh) == 0
    assert len(issue["comments"]) == 1 and "failing again" in issue["comments"][0]
    assert github_issue.main([], env=_env("recovered"), gh=gh) == 0
    assert issue["open"] is False and "ended ok" in issue["comments"][-1]
    # nothing open: recovery has nothing to do, and a later failure opens a new issue
    assert github_issue.main([], env=_env("recovered"), gh=gh) == 0
    assert github_issue.main([], env=_env("failing"), gh=gh) == 0
    assert [i["open"] for i in gh.issues["octo/tool"]] == [False, True]
    assert github_issue.main([], env=_env("removed"), gh=gh) == 0
    assert "removed from the schedule" in gh.issues["octo/tool"][1]["comments"][-1]


def test_a_public_repository_gets_no_log_text_and_can_be_redirected():
    gh = FakeGh(visibility={"octo/tool": "PUBLIC"})
    github_issue.main([], env=_env("failing"), gh=gh)
    body = gh.issues["octo/tool"][0]["body"]
    assert "secret detail" not in body and "Last line" not in body
    github_issue.main(
        ["--last-line", "always"], env=_env("failing", WHENTHEN_JOB="loud"), gh=gh
    )
    assert "secret detail" in gh.issues["octo/tool"][1]["body"]

    gh = FakeGh(visibility={"octo/tool": "PUBLIC"})
    github_issue.main(["--if-public", "octo/private-notes"], env=_env("failing"), gh=gh)
    assert "octo/tool" not in gh.issues
    (moved,) = gh.issues["octo/private-notes"]
    assert moved["title"] == "[octo/tool] Scheduled job nightly keeps failing"
    assert "secret detail" in moved["body"]  # the other repository is private
    github_issue.main(
        ["--if-public", "octo/private-notes"], env=_env("recovered"), gh=gh
    )
    assert moved["open"] is False

    # only a repository GitHub calls private gets log text: not an internal one, not an unknown one
    for answer in ("INTERNAL", "", "null"):
        gh = FakeGh(visibility={"octo/tool": answer})
        github_issue.main([], env=_env("failing"), gh=gh)
        assert "secret detail" not in gh.issues["octo/tool"][0]["body"], answer
    gh = FakeGh()
    github_issue.main(["--last-line", "never"], env=_env("failing"), gh=gh)
    assert "secret detail" not in gh.issues["octo/tool"][0]["body"]
    # redirected to a repository that is itself public: still no log text
    gh = FakeGh(visibility={"octo/tool": "PUBLIC", "octo/also-public": "PUBLIC"})
    github_issue.main(["--if-public", "octo/also-public"], env=_env("failing"), gh=gh)
    assert "secret detail" not in gh.issues["octo/also-public"][0]["body"]


def test_when_the_place_to_write_is_unknown_it_is_tried_again_not_guessed(capsys):
    gh = FakeGh()
    real = gh.__call__

    def no_answer(*args, input=None):
        return (
            (1, "HTTP 502")
            if args[:2] == ("repo", "view")
            else real(*args, input=input)
        )

    assert (
        github_issue.main(
            ["--if-public", "octo/notes"], env=_env("recovered"), gh=no_answer
        )
        == 1
    )
    assert "could not learn whether octo/tool is public" in capsys.readouterr().err
    # without --if-public the place is known; only the log text is left out
    assert github_issue.main([], env=_env("failing"), gh=no_answer) == 0
    assert "secret detail" not in gh.issues["octo/tool"][0]["body"]


def test_a_trial_writes_nothing(capsys):
    gh = FakeGh()
    trial = {"WHENTHEN_TRIAL": "1"}
    assert github_issue.main([], env=_env("failing", **trial), gh=gh) == 0
    assert (
        "trial, nothing written: would have opened an issue in octo/tool"
        in capsys.readouterr().out
    )
    assert gh.issues.get("octo/tool", []) == []
    github_issue.main([], env=_env("failing"), gh=gh)
    assert github_issue.main([], env=_env("recovered", **trial), gh=gh) == 0
    assert (
        "would have closed #1" in capsys.readouterr().out
        and gh.issues["octo/tool"][0]["open"]
    )
    assert not any(call[:2] in (("issue", "create"), ("issue", "close"), ("issue", "comment"))
                   for call in gh.calls[:3])  # fmt: skip


def test_report_by_hand_is_marked_as_a_trial(root, clock, tmp_path):
    command, seen = _recorder(tmp_path)
    tools.on_failure(command=command, root=root)
    _flaky_job("tried", tmp_path, root, clock)
    tools.report("tried", event="failing", root=root)
    assert _events(seen)[0]["WHENTHEN_TRIAL"] == "1"


def test_the_command_says_what_it_cannot_do(capsys):
    gh = FakeGh()
    # no repository anywhere: nothing written, and not an error to retry
    assert (
        github_issue.main([], env=_env("failing", WHENTHEN_OWNER_REPO=""), gh=gh) == 0
    )
    assert "declares no repository" in capsys.readouterr().out and gh.calls == []
    assert github_issue.main(["--repo", "octo/fallback"], env=_env("failing", WHENTHEN_OWNER_REPO=""), gh=gh) == 0  # fmt: skip
    assert len(gh.issues["octo/fallback"]) == 1
    gh.fail = True
    assert github_issue.main([], env=_env("recovered"), gh=gh) == 1  # tried again later
    assert "HTTP 502" in capsys.readouterr().err
    assert github_issue.main([], env={}, gh=gh) == 2
    assert "run by whenthen" in capsys.readouterr().err


def test_nothing_about_the_machine_is_in_what_is_written(
    root, clock, tmp_path, monkeypatch
):
    """The whole path: a real job with paths in its command, reported to a public repository."""
    import socket

    monkeypatch.setattr(socket, "gethostname", lambda: "my-laptop.local")
    gh = FakeGh(visibility={"octo/tool": "PUBLIC"})
    captured = {}

    def run(task, env, log_path, timeout_s):
        captured.update(env)
        return ("ok" if github_issue.main([], env=env, gh=gh) == 0 else "failed"), 0, ""

    tools.on_failure(command="{python} -m whenthen.github_issue", confirmed_by="test", streak=1, root=root)
    _flaky_job("leaky", tmp_path, root, clock, owner_repo="octo/tool")
    tools.fire("leaky", root=root)
    alerts.claim_due(root=root)
    alerts.deliver("leaky", root=root, run=run)
    (issue,) = gh.issues["octo/tool"]
    written = issue["title"] + issue["body"]
    for private in (
        str(tmp_path),
        root,
        sys.executable,
        "my-laptop",
        os.path.expanduser("~"),
        captured["PATH"],
    ):
        assert private not in written, private
    assert (
        captured["WHENTHEN_INSTALLATION"] in written
    )  # random, made once: says nothing


def _sub(tmp_path, name):
    (tmp_path / name).mkdir()
    return tmp_path / name


def test_a_job_can_have_its_own_failure_command(root, clock, tmp_path, deliver_inline):
    shared, shared_seen = _recorder(_sub(tmp_path, "a"))
    own, own_seen = _recorder(_sub(tmp_path, "b"))
    tools.on_failure(command=shared, streak=1, root=root)
    _flaky_job("special", tmp_path, root, clock, on_failure_command=own)
    _flaky_job("plain", tmp_path, root, clock)
    shown = tools.show("special", root=root)["job"]["policy"]["on_failure_task"]
    assert shown["argv"][-1].endswith("recorder.py")
    tools.fire("special", root=root)
    tools.fire("plain", root=root)
    assert sorted(tools.tick(root=root)["reports"]) == ["plain", "special"]
    assert [e["WHENTHEN_JOB"] for e in _events(own_seen)] == ["special"]
    assert [e["WHENTHEN_JOB"] for e in _events(shared_seen)] == ["plain"]


def test_a_failure_command_that_runs_an_agent_passes_the_subscription_guard(
    root, clock, tmp_path, monkeypatch
):
    """An unattended `claude` failure command is refused while an API key is reachable (#54)."""
    bin_ = _sub(tmp_path, "bin")
    agent = bin_ / "claude"
    agent.write_text("#!/bin/sh\nexit 0\n")
    agent.chmod(0o755)
    ran = []
    tools.on_failure(
        command=f"{agent} -p diagnose", env=["ANTHROPIC_API_KEY=sk-test"], streak=1, root=root
    , confirmed_by="test")
    _flaky_job("j", tmp_path, root, clock)
    tools.fire("j", root=root)
    alerts.claim_due(root=root)
    outcome = alerts.deliver("j", root=root, run=lambda *a: ran.append(a) or ("ok", 0, ""))
    assert ran == [] and outcome["status"] == "error"
    assert "subscription_only" in outcome["detail"] and "ANTHROPIC_API_KEY" in outcome["detail"]


def test_the_installations_failure_command_goes_through_the_risk_floor(root):
    for marked in ("gh issue create -R o/r --title x --body y", "rm -rf /tmp/somewhere", 'sh -c "echo hi"'):
        with pytest.raises(core.JobError, match="needs a person's yes"):
            tools.on_failure(command=marked, root=root)
        assert alerts.on_failure_setting(root) is None  # nothing stored
    shown = tools.on_failure(command="gh issue create -R o/r --title x --body y", confirmed_by="owner", root=root)
    assert shown["set"] is True
    assert alerts.on_failure_setting(root)["review"]["confirmed_by"] == "owner"
    tools.on_failure(off=True, root=root)
    tools.on_failure(command="echo reported", root=root)  # an unmarked command needs no yes
    assert "review" not in alerts.on_failure_setting(root)


def test_a_job_whose_runs_never_come_up_is_reported(
    root, tmp_path, deliver_inline, monkeypatch
):
    """#136: its claims are given up as failures, but no run ever reaches `fire`, where a
    job is watched: the tick watches the jobs it gave up on."""
    from whenthen import triggers

    command, seen = _recorder(tmp_path)
    tools.on_failure(command=command, streak=2, root=root)
    start = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
    core.put_job(
        core.make_job(
            "j", trigger=triggers.build(now=start, every="5m"),
            task=core.command_task([sys.executable, "-c", "pass"]), catch_up="all", now=start,
        ),
        root=root,
    )  # fmt: skip
    t = [start + timedelta(minutes=6)]
    real_tick = core.tick
    monkeypatch.setattr(
        core, "tick", lambda *, root: real_tick(root=root, now=t[0], spawn=lambda o, *, root: None)
    )  # a detached start that never comes up
    reports, given_up = [], 0
    for _ in range(4 * (core.MAX_RESPAWNS + 2) * 2):
        out = tools.tick(root=root)
        given_up += len(out["given_up"])
        reports += out["reports"]
        t[0] += timedelta(seconds=core.UNSTARTED_SECONDS + 1)
    assert given_up >= 2 and reports == ["j"]  # reported once, though it keeps failing
    (event,) = _events(seen)
    assert event["WHENTHEN_JOB"] == "j"
