"""Telling someone when a job keeps failing, and when it works again.

``whenthen status`` says what is failing, to whoever asks. This module is for when
nobody asks: one command, set once for the installation (``whenthen on-failure``),
is run

- once when a job has failed ``streak`` runs in a row (event ``failing``),
- once when a job reported as failing has a run that ends ok (``recovered``),
- once when a job reported as failing is removed (``removed``).

whenthen knows nothing about where the report goes. The command is any program: a
push tool, a mail command, a script; :mod:`whenthen.github_issue` is one that ships
with the package. It is told what happened through its environment
(:data:`REPORT_ENV`).

How it works. After each run (and before the next one, which catches a run that was
killed), :func:`watch` reads the job's latest run records and, when the job has
crossed into failing or out of it, writes an **alert** record under ``alerts/``. The
tick delivers what is pending (:func:`claim_due`, then ``whenthen report <job>`` in a
process of its own, so a slow report never holds up the schedule), and tries again
later when the command itself failed. Nothing is watched, and no alert is written,
while no command is set.

>>> health([{'status': 'failed', 'started_at': '2026-12-04T10:02:00+00:00'},
...         {'status': 'skipped_overlap'},
...         {'status': 'timeout', 'started_at': '2026-12-04T10:00:00+00:00'},
...         {'status': 'ok'}])['streak']
2
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable, Mapping, MutableMapping
from datetime import datetime
from pathlib import Path
from typing import Any

from . import core, triggers
from .store import JsonFiles, data_dir, file_lock, lock_path, write_atomic

#: Failed runs in a row before a job is reported, unless the job or the setting says otherwise.
DFLT_STREAK = 3

#: The report command is stopped after this many seconds unless the setting gives a timeout.
DFLT_REPORT_TIMEOUT_S = 120.0

#: A report whose command failed is tried again at most this many times in all.
MAX_REPORT_TRIES = 5

#: Seconds between two tries of the same report.
REPORT_RETRY_SECONDS = 600

#: Run records read to decide whether a job is failing (skipped runs sit between the ones that count).
RECENT_RUNS = 50

EVENTS = ("failing", "recovered", "removed")

#: What the report command finds in its environment, besides the setting's own.
REPORT_ENV = {
    "WHENTHEN_EVENT": "failing, recovered or removed",
    "WHENTHEN_JOB": "the job's name",
    "WHENTHEN_STATUS": "the latest run's status (failed, timeout, error, interrupted, ok)",
    "WHENTHEN_STREAK": "failed runs in a row when the report was raised",
    "WHENTHEN_SINCE": "when the first failed run of the streak started (ISO, UTC)",
    "WHENTHEN_LAST_LINE": "the last line the latest failed run wrote; treat it as private",
    "WHENTHEN_WHEN": "the job's schedule, in words",
    "WHENTHEN_OWNER_REPO": "the repository the job declares (owner/name), or empty",
}

# --------------------------------------------------------------------------- settings


def settings_path(root: str | os.PathLike | None = None) -> Path:
    """The installation's settings file."""
    return data_dir(root) / "settings.json"


def read_settings(root: str | os.PathLike | None = None) -> dict:
    """The installation's settings (``{}`` when there are none, or the file cannot be read)."""
    try:
        found = json.loads(settings_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def on_failure_setting(root: str | os.PathLike | None = None) -> dict | None:
    """The ``on_failure`` section: ``{"task", "streak", "timeout_s"}``, or ``None`` when unset."""
    section = read_settings(root).get("on_failure")
    return section if isinstance(section, dict) and section.get("task") else None


def set_on_failure(
    task: Mapping | None,
    *,
    streak: int = DFLT_STREAK,
    timeout_s: float = DFLT_REPORT_TIMEOUT_S,
    root: str | os.PathLike | None = None,
    now: datetime | None = None,
) -> dict | None:
    """Store the report command (a command task), or remove it with ``task=None``."""
    core.refuse_inside_a_run("change what is run when a job fails")
    if streak < 1:
        raise core.JobError("the streak is a number of failed runs: 1 or more")
    if timeout_s <= 0:
        raise core.JobError("the timeout must be a positive number of seconds")
    settings = read_settings(root)
    if task is None:
        settings.pop("on_failure", None)
    else:
        settings["on_failure"] = {
            "task": dict(task),
            "streak": streak,
            "timeout_s": timeout_s,
            "set_at": core.iso(now or core.utcnow()),
        }
    write_atomic(
        settings_path(root), json.dumps(settings, indent=2, sort_keys=True) + "\n"
    )
    return settings.get("on_failure")


# ----------------------------------------------------------------------------- alerts


def alerts_store(root: str | os.PathLike | None = None) -> MutableMapping:
    """Per job, the report that is pending or the failure that is still open."""
    return JsonFiles(data_dir(root) / "alerts")


def report_log_path(name: str, root: str | os.PathLike | None = None) -> Path:
    """Where the report command's output for one job is kept."""
    return data_dir(root) / "alerts" / f"{name}.log"


def health(records: list[Mapping], *, since: str | None = None) -> dict:
    """What a job's latest runs (newest first) say: ``streak``, ``since``, ``recovered``.

    Only runs that tried the task count: a run skipped because the previous one was
    still going, or an occurrence that was missed, says nothing either way. ``since``
    (an ISO instant: when the job was added or last replaced) leaves out the runs of
    an earlier definition of the job.

    >>> health([{'status': 'ok'}, {'status': 'failed'}])
    {'streak': 0, 'since': None, 'recovered': True, 'status': 'ok', 'last_line': ''}
    """
    floor = triggers.instant(since) if since else None
    streak, first, latest, recovered = 0, None, None, False
    for record in records:
        started = record.get("started_at")
        if floor and started and triggers.instant(started) < floor:
            break
        status = record.get("status")
        if status in core.FAILED_STATUSES:
            latest = latest or record
            streak += 1
            first = started or first
        elif status == "ok":
            latest = latest or record
            recovered = streak == 0
            break
    return {
        "streak": streak,
        "since": first,
        "recovered": recovered,
        "status": (latest or {}).get("status"),
        "last_line": (latest or {}).get("last_line", "") or "",
    }


def threshold(job: Mapping, setting: Mapping) -> int:
    """Failed runs in a row before ``job`` is reported; ``0`` means never."""
    own = (job.get("policy") or {}).get("on_failure_streak")
    return int(setting.get("streak", DFLT_STREAK) if own is None else own)


def make_alert(event: str, job: Mapping, found: Mapping, now: datetime) -> dict:
    """The record of one thing to report about ``job``: what happened, and what the report needs."""
    return {
        "job": job["name"],
        "event": event,
        "at": core.iso(now),
        "streak": found.get("streak", 0),
        "since": found.get("since"),
        "status": found.get("status"),
        "last_line": found.get("last_line", ""),
        "when": triggers.describe(job["trigger"]) if job.get("trigger") else "",
        "owner_repo": (job.get("policy") or {}).get("owner_repo"),
        "report": {"status": "pending", "tries": 0, "last_try": None},
    }


def watch(
    name: str,
    *,
    root: str | os.PathLike | None = None,
    now: datetime | None = None,
    setting: Mapping | None = None,
) -> dict | None:
    """Raise or clear the alert of job ``name`` if its latest runs call for it.

    Returns the alert written, or ``None`` when nothing changed. Does nothing while no
    report command is set. Never raises for a job it cannot read: a watch must not
    break the run it follows.
    """
    setting = on_failure_setting(root) if setting is None else setting
    if not setting:
        return None
    try:
        with file_lock(lock_path(root, f"alert.{name}")) as mine:
            if not mine:
                return (
                    None  # another run of the job is deciding; the next run looks again
                )
            job = core.jobs_store(root).get(name)
            if not job:
                return None
            found = health(
                core.runs(name, limit=RECENT_RUNS, root=root),
                since=job.get("created_at"),
            )
            alerts = alerts_store(root)
            open_ = (alerts.get(name) or {}).get("event") == "failing"
            limit = threshold(job, setting)
            if limit and found["streak"] >= limit and not open_:
                event = "failing"
            elif open_ and found["recovered"]:
                event = "recovered"
            else:
                return None
            alerts[name] = alert = make_alert(event, job, found, now or core.utcnow())
            return alert
    except (
        Exception
    ):  # an unreadable record: `whenthen status` is where that is reported
        return None


def watch_all(
    *, root: str | os.PathLike | None = None, now: datetime | None = None
) -> list[dict]:
    """:func:`watch` every job: for when the report command is first set."""
    setting = on_failure_setting(root)
    if not setting:
        return []
    raised = (
        watch(name, root=root, now=now, setting=setting)
        for name in list(core.jobs_store(root))
    )
    return [alert for alert in raised if alert]


def mark_removed(
    *, root: str | os.PathLike | None = None, now: datetime | None = None
) -> list[str]:
    """Turn the open alert of a job that no longer exists into a ``removed`` report."""
    jobs, alerts, marked = core.jobs_store(root), alerts_store(root), []
    for name in list(alerts):
        alert = alerts.get(name)
        if alert and alert.get("event") == "failing" and name not in jobs:
            alerts[name] = {
                **alert,
                "event": "removed",
                "at": core.iso(now or core.utcnow()),
                "report": {"status": "pending", "tries": 0, "last_try": None},
            }
            marked.append(name)
    return marked


def claim_due(
    *, root: str | os.PathLike | None = None, now: datetime | None = None
) -> list[str]:
    """The jobs whose report should be sent now; each is claimed, so two ticks send it once.

    A report is due when it was never tried, or when its last try failed (or never
    came back) at least :data:`REPORT_RETRY_SECONDS` ago, up to
    :data:`MAX_REPORT_TRIES` tries.
    """
    if not on_failure_setting(root):
        return []
    now = now or core.utcnow()
    mark_removed(root=root, now=now)
    alerts, due = alerts_store(root), []
    for name in list(alerts):
        with file_lock(lock_path(root, f"alert.{name}")) as mine:
            alert = alerts.get(name) if mine else None
            report = (alert or {}).get("report") or {}
            if not alert or report.get("status") == "ok":
                continue
            tries, last = report.get("tries", 0), report.get("last_try")
            if tries >= MAX_REPORT_TRIES:
                continue
            if (
                last
                and (now - triggers.instant(last)).total_seconds()
                < REPORT_RETRY_SECONDS
            ):
                continue
            alert["report"] = {**report, "tries": tries + 1, "last_try": core.iso(now)}
            alerts[name] = alert
            due.append(name)
    return due


def report_environment(
    alert: Mapping, task: Mapping, *, root: str | os.PathLike | None = None
) -> dict[str, str]:
    """The environment the report command runs with, for one alert."""
    env = core.task_environment(task, name=alert["job"], occurrence=alert["event"])
    env["WHENTHEN_DATA_DIR"] = str(data_dir(root))
    env.update(
        {
            "WHENTHEN_EVENT": alert["event"],
            "WHENTHEN_JOB": alert["job"],
            "WHENTHEN_STATUS": alert.get("status") or "",
            "WHENTHEN_STREAK": str(alert.get("streak") or 0),
            "WHENTHEN_SINCE": alert.get("since") or "",
            "WHENTHEN_LAST_LINE": alert.get("last_line") or "",
            "WHENTHEN_WHEN": alert.get("when") or "",
            "WHENTHEN_OWNER_REPO": alert.get("owner_repo") or "",
        }
    )
    return env


def deliver(
    name: str,
    *,
    root: str | os.PathLike | None = None,
    alert: Mapping | None = None,
    run: Callable[..., tuple[str, int | None, str]] | None = None,
) -> dict:
    """Run the report command for job ``name``'s alert and record how it went.

    ``alert`` sends that alert instead of the stored one and records nothing (a test
    of the command by hand). ``run(task, env, log_path, timeout_s)`` runs the command
    (:func:`whenthen.core.run_command` by default). After a ``recovered`` or
    ``removed`` report is delivered, the alert is dropped: there is nothing left to
    watch.
    """
    setting = on_failure_setting(root)
    if not setting:
        raise core.JobError(
            "no command is set for failures: `whenthen on-failure --command ...`"
        )
    alerts = alerts_store(root)
    stored = alert is None
    alert = alerts.get(name) if stored else alert
    if not alert:
        raise core.JobError(f"no report is waiting for the job {name!r}")
    log_path = report_log_path(name, root)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    status, code, detail = (run or core.run_command)(
        setting["task"],
        report_environment(alert, setting["task"], root=root),
        log_path,
        setting.get("timeout_s", DFLT_REPORT_TIMEOUT_S),
    )
    outcome = {
        "job": name,
        "event": alert["event"],
        "status": status,
        "exit_code": code,
        "detail": detail,
        "last_line": core.tail(log_path),
        "log": str(log_path),
    }
    if not stored:
        return outcome
    with file_lock(lock_path(root, f"alert.{name}")):
        current = alerts.get(name)
        if not current or (current["event"], current["at"]) != (
            alert["event"],
            alert["at"],
        ):
            return outcome  # the job moved on while the command ran: that report is still pending
        if status == "ok" and current["event"] in ("recovered", "removed"):
            del alerts[name]
            return outcome
        current["report"] = {
            **(current.get("report") or {}),
            "status": "ok" if status == "ok" else "failed",
            "detail": "" if status == "ok" else (detail or outcome["last_line"]),
            "at": core.iso(core.utcnow()),
        }
        alerts[name] = current
    return outcome


def spawn_report(name: str, *, root: str | os.PathLike | None = None) -> None:
    """Start ``whenthen report <name>`` detached, so the tick does not wait for it."""
    core.spawn_detached([sys.executable, "-m", "whenthen", "report", name], root=root)


def deliver_due(
    *,
    root: str | os.PathLike | None = None,
    now: datetime | None = None,
    spawn: Callable[..., None] | None = None,
) -> list[str]:
    """Start the reports that are due; return the jobs they are for. The tick calls this."""
    started = []
    for name in claim_due(root=root, now=now):
        try:
            (spawn or spawn_report)(name, root=root)
        except (OSError, subprocess.SubprocessError):
            continue  # claimed and not started: tried again after the retry interval
        started.append(name)
    return started


def undelivered(root: str | os.PathLike | None = None) -> list[dict[str, Any]]:
    """Alerts whose report command failed: what ``status`` shows as a problem."""
    alerts = alerts_store(root)
    found = []
    for name in list(alerts):
        alert = alerts.get(name) or {}
        report = alert.get("report") or {}
        if report.get("status") == "failed":
            found.append(
                {
                    "name": name,
                    "event": alert.get("event"),
                    "tries": report.get("tries", 0),
                    "detail": report.get("detail", ""),
                    "gave_up": report.get("tries", 0) >= MAX_REPORT_TRIES,
                }
            )
    return found
