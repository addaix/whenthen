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

The alert record is the one piece of state: whether the job's failure was said. The
streak itself is always counted afresh from the run records.

>>> health([{'status': 'failed', 'started_at': '2026-12-04T10:02:00+00:00'},
...         {'status': 'skipped_overlap'},
...         {'status': 'timeout', 'started_at': '2026-12-04T10:00:00+00:00'},
...         {'status': 'ok'}])['streak']
2
"""

from __future__ import annotations

import json
import os
import secrets
import sys
from collections.abc import Callable, Iterable, Mapping, MutableMapping
from datetime import datetime
from pathlib import Path
from typing import Any

from . import core, guards, triggers
from .store import JsonFiles, data_dir, file_lock, lock_path, write_atomic

#: Failed runs in a row before a job is reported, unless the job or the setting says otherwise.
DFLT_STREAK = 3

#: The report command is stopped after this many seconds unless the setting gives a timeout.
DFLT_REPORT_TIMEOUT_S = 120.0

#: A report whose command failed is tried again at most this many times in all.
MAX_REPORT_TRIES = 5

#: Seconds between two tries of the same report.
REPORT_RETRY_SECONDS = 600

#: A report is tried again no sooner than this many seconds after its command's timeout.
RETRY_MARGIN_SECONDS = 60

#: Seconds a watch or a delivery waits for a job's alert lock before giving up.
LOCK_WAIT_S = 10.0

EVENTS = ("failing", "recovered", "removed")

#: What the report command finds in its environment, besides the setting's own.
REPORT_ENV = {
    "WHENTHEN_EVENT": "failing, recovered or removed",
    "WHENTHEN_JOB": "the job's name",
    "WHENTHEN_STATUS": "the latest run's status (failed, timeout, error, interrupted, ok)",
    "WHENTHEN_STREAK": "failed runs in a row when the report was raised",
    "WHENTHEN_SINCE": "when the first failed run of the streak started (ISO, UTC)",
    "WHENTHEN_LAST_LINE": "the last line the latest failed run wrote; treat it as private",
    "WHENTHEN_DETAIL": "why the latest failed run failed, when whenthen knows (a refused run has no log, so no last line); treat it as private, it can name paths",
    "WHENTHEN_WHEN": "the job's schedule, in words",
    "WHENTHEN_OWNER_REPO": "the repository the job declares (owner/name), or empty",
    "WHENTHEN_INSTALLATION": "a random id of this installation, made once: tells two machines apart, names neither",
    "WHENTHEN_TRIAL": "1 when the report was asked for by hand as a trial: say what would be done, change nothing",
}

# --------------------------------------------------------------------------- settings


def settings_path(root: str | os.PathLike[str] | None = None) -> Path:
    """The installation's settings file."""
    return data_dir(root) / "settings.json"


def read_settings(root: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """The installation's settings (``{}`` when there are none, or the file cannot be read)."""
    try:
        found = json.loads(settings_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):  # nested too deep, too
        return {}
    return found if isinstance(found, dict) else {}


def _write_settings(settings: Mapping[str, Any], root) -> None:
    write_atomic(
        settings_path(root), json.dumps(settings, indent=2, sort_keys=True) + "\n"
    )


def on_failure_setting(
    root: str | os.PathLike[str] | None = None,
) -> dict[str, Any] | None:
    """The ``on_failure`` section: ``{"task", "streak", "timeout_s"}``, or ``None`` when unset."""
    section = read_settings(root).get("on_failure")
    if not isinstance(section, dict) or not isinstance(section.get("task"), dict):
        return None
    return section


def installation_path(root: str | os.PathLike[str] | None = None) -> Path:
    """The file that holds this installation's random id."""
    return data_dir(root) / "installation-id"


def installation_id(root: str | os.PathLike[str] | None = None) -> str:
    """A random id for this installation, made the first time it is asked for.

    A report command uses it to tell this installation's issue for a job from another
    machine's. It is random, not derived from the machine's name or any path, so it
    can be written where others read it. It has a file of its own and is written
    once, whole (a link to a finished file), so nothing that rewrites the settings can
    change it and two processes asking at once get the same answer.
    """
    path = installation_path(root)
    try:
        found = path.read_text(encoding="utf-8").strip()
    except OSError:
        found = ""
    if found:
        return found
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}")
    draft.write_text(secrets.token_hex(6) + "\n", encoding="utf-8")
    try:
        if path.exists() and not path.read_text(encoding="utf-8").strip():
            path.unlink()  # an empty file: nothing was ever published under it
        os.link(
            draft, path
        )  # fails if another process got there first: theirs is the id
    except OSError:
        pass
    finally:
        draft.unlink(missing_ok=True)
    return path.read_text(encoding="utf-8").strip()


def set_on_failure(
    task: Mapping[str, Any] | None,
    *,
    review: Mapping[str, Any] | None = None,
    streak: int = DFLT_STREAK,
    timeout_s: float = DFLT_REPORT_TIMEOUT_S,
    root: str | os.PathLike[str] | None = None,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Store the report command (a command task), or remove it with ``task=None``.

    Refuses to write over a settings file it cannot read.
    """
    core.refuse_inside_a_run("change what is run when a job fails")
    if not 1 <= streak <= core.KEEP_TRIED_RUNS:
        raise core.JobError(
            f"the streak is a number of failed runs in a row: from 1 to {core.KEEP_TRIED_RUNS}"
        )
    if timeout_s <= 0:
        raise core.JobError("the timeout must be a positive number of seconds")
    installation_id(root)
    with file_lock(lock_path(root, "settings"), wait=LOCK_WAIT_S) as mine:
        if not mine:
            raise core.JobError(
                "the settings are being changed by another process: try again"
            )
        path = settings_path(root)
        if path.exists():
            try:
                settings = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError, RecursionError) as e:
                raise core.JobError(
                    f"{path.name} in the data directory cannot be read ({e}); repair or remove it first"
                ) from e
            if not isinstance(settings, dict):
                raise core.JobError(
                    f"{path.name} in the data directory is not a settings record; repair or remove it first"
                )
        else:
            settings = {}
        if task is None:
            settings.pop("on_failure", None)
        else:
            settings["on_failure"] = {
                "task": dict(task),
                **({"review": dict(review)} if review else {}),
                "streak": streak,
                "timeout_s": timeout_s,
                "set_at": core.iso(now or core.utcnow()),
            }
        _write_settings(settings, root)
    return settings.get("on_failure")


def set_section(
    name: str,
    value: Mapping[str, Any] | None,
    *,
    root: str | os.PathLike[str] | None = None,
) -> None:
    """Store (or, with ``None``, remove) one named section of the settings file.

    Refuses to write over a settings file it cannot read, and is refused inside a run.
    """
    core.refuse_inside_a_run(f"change the {name} setting")
    with file_lock(lock_path(root, "settings"), wait=LOCK_WAIT_S) as mine:
        if not mine:
            raise core.JobError(
                "the settings are being changed by another process: try again"
            )
        path = settings_path(root)
        settings: Any = {}
        if path.exists():
            try:
                settings = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError, RecursionError) as e:
                raise core.JobError(
                    f"{path.name} in the data directory cannot be read ({e}); repair or remove it first"
                ) from e
            if not isinstance(settings, dict):
                raise core.JobError(
                    f"{path.name} in the data directory is not a settings record; repair or remove it first"
                )
        if value is None:
            settings.pop(name, None)
        else:
            settings[name] = dict(value)
        _write_settings(settings, root)


# ----------------------------------------------------------------------------- alerts


def alerts_store(
    root: str | os.PathLike[str] | None = None,
) -> MutableMapping[str, Any]:
    """Per job, the report that is pending or the failure that is still open."""
    return JsonFiles(data_dir(root) / "alerts")


def _read(alerts: MutableMapping[str, Any], name: str) -> dict[str, Any] | None:
    """The alert of ``name`` when it is a readable record, else ``None``."""
    alert = alerts.get(name)
    return alert if isinstance(alert, dict) and alert.get("event") in EVENTS else None


def report_log_path(name: str, root: str | os.PathLike[str] | None = None) -> Path:
    """Where the output of the latest report command for one job is kept."""
    return data_dir(root) / "alerts" / f"{name}.log"


def health(
    records: Iterable[Mapping[str, Any]],
    *,
    since: str | None = None,
    enough: int | None = None,
) -> dict[str, Any]:
    """What a job's runs (newest first) say: ``streak``, ``since``, ``recovered``.

    Only runs that tried the task count: a run skipped because the previous one was
    still going, or an occurrence that was missed, says nothing either way. ``since``
    (an ISO instant: when the job was added or last replaced) leaves out the runs of
    an earlier definition of the job. ``enough`` stops the count there, so a job that
    has failed for a month is not read to its first failure every time; ``records``
    may be a lazy iterable, read only as far as needed.

    >>> health([{'status': 'ok'}, {'status': 'failed'}])
    {'streak': 0, 'since': None, 'recovered': True, 'status': 'ok', 'last_line': '', 'detail': ''}
    """
    streak, first, latest, recovered = 0, None, None, False
    for record in core.of_definition(records, since):
        started = core._dated(record)  # a claim given up has only its end (#136)
        status = record.get("status")
        if status in core.FAILED_STATUSES:
            latest = latest or record
            streak += 1
            first = started or first
            if enough and streak >= enough:
                break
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
        "detail": _one_line((latest or {}).get("detail")),
    }


def _one_line(text: Any, *, limit: int = 300) -> str:
    """``text`` as one short line of text safe for an environment variable (a damaged record may hold anything)."""
    if text is None or text == "":
        return ""
    line = str(text).replace("\x00", "").strip().splitlines()
    return line[0].strip()[:limit] if line else ""


def threshold(job: Mapping[str, Any], setting: Mapping[str, Any]) -> int:
    """Failed runs in a row before ``job`` is reported; ``0`` means never.

    The job's own number, else the installation's; except that a job which runs once
    (``--at``, ``--in``) is reported at its first failure, its only run being its only
    chance.
    """
    own = (job.get("policy") or {}).get("on_failure_streak")
    if own is not None:
        return int(own)
    trigger = job.get("trigger") or {}
    try:
        once = (
            triggers.can_forecast(trigger) and not triggers.kind_of(trigger).recurring
        )
    except Exception:
        once = False
    return 1 if once else int(setting.get("streak", DFLT_STREAK))


def make_alert(
    event: str, job: Mapping[str, Any], found: Mapping[str, Any], now: datetime
) -> dict[str, Any]:
    """The record of one thing to report about ``job``: what happened, and what the report needs."""
    return {
        "job": job["name"],
        "event": event,
        "at": core.iso(now),
        "streak": found.get("streak", 0),
        "since": found.get("since"),
        "status": found.get("status"),
        "last_line": found.get("last_line", ""),
        "detail": found.get("detail", ""),
        "when": triggers.describe(job["trigger"]) if job.get("trigger") else "",
        "owner_repo": (job.get("policy") or {}).get("owner_repo"),
        "report": {"status": "pending", "tries": 0, "last_try": None},
    }


def _was_told(alert: Mapping[str, Any]) -> bool:
    """Whether the failure behind ``alert`` may have reached the report command.

    True once a try was started, however it was recorded as ending (a command killed
    at its timeout may have done its work), and when the alert took the place of a
    report about a failure that had been told (``told``). Only an alert no try was
    ever started for is known to have told nobody.
    """
    report = alert.get("report") or {}
    return bool(
        alert.get("told") or report.get("status") == "ok" or report.get("tries", 0) > 0
    )


def watch(
    name: str,
    *,
    root: str | os.PathLike[str] | None = None,
    now: datetime | None = None,
    setting: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Raise or clear the alert of job ``name`` if its latest runs call for it.

    Returns the alert written, or ``None`` when nothing is to be reported. Does nothing
    while no report command is set. A paused job is not newly reported. When a job
    recovers before anyone was told it was failing, its alert is dropped and nothing
    is sent. Never raises: a watch must not break the run it follows.
    """
    try:
        setting = on_failure_setting(root) if setting is None else setting
        if not setting:
            return None
        with file_lock(lock_path(root, f"alert.{name}"), wait=LOCK_WAIT_S) as mine:
            if not mine:
                return None  # held for longer than a watch may wait; the next run looks again
            job = core.jobs_store(root).get(name)
            if not isinstance(job, dict):
                return None
            alerts = alerts_store(root)
            current = _read(alerts, name)
            open_ = bool(current) and current["event"] == "failing"
            limit = threshold(job, setting)
            if not open_ and (not limit or job.get("paused")):
                return None
            found = health(
                core.iter_runs(name, root=root),
                since=job.get("created_at"),
                # open: only "did it end ok since" matters; else count the streak in full
                enough=1 if open_ else core.KEEP_TRIED_RUNS,
            )
            now = now or core.utcnow()
            if not open_ and found["streak"] >= limit:
                alert = make_alert("failing", job, found, now)
                if current:
                    # it replaces a `recovered` or `removed` not yet delivered: that failure
                    # was told and is still open wherever it was reported
                    alert["told"] = True
                    alert["owner_repo"] = (
                        current.get("owner_repo") or alert["owner_repo"]
                    )
                alerts[name] = alert
                return alert
            if open_ and found["recovered"]:
                if not _was_told(current):
                    del alerts[
                        name
                    ]  # nobody heard it was failing: nothing to take back
                    return None
                # the report goes where the failure was reported, whatever the job says now
                alert = make_alert("recovered", job, found, now)
                alert["owner_repo"] = current.get("owner_repo")
                alerts[name] = alert
                return alert
            return None
    except (
        Exception
    ):  # an unreadable record: `whenthen status` is where that is reported
        return None


def watch_all(
    *, root: str | os.PathLike[str] | None = None, now: datetime | None = None
) -> list[dict[str, Any]]:
    """:func:`watch` every job: for when the report command is first set.

    A job that will never run again (a one-off that has run) is left out: its old
    failure could be reported, but nothing would ever close the report.
    """
    setting = on_failure_setting(root)
    if not setting:
        return []
    jobs, raised = core.jobs_store(root), []
    for name in list(jobs):
        try:
            job = jobs.get(name)
            if (
                not isinstance(job, dict)
                or core.job_state(job, root=root, now=now) == "done"
            ):
                continue
        except Exception:
            continue
        alert = watch(name, root=root, now=now, setting=setting)
        if alert:
            raised.append(alert)
    return raised


def mark_removed(
    *, root: str | os.PathLike[str] | None = None, now: datetime | None = None
) -> list[str]:
    """Turn the open alert of a job that no longer exists into a ``removed`` report.

    An alert whose failure was never said is dropped instead.
    """
    jobs, alerts, marked = core.jobs_store(root), alerts_store(root), []
    for name in list(alerts):
        try:
            if name in jobs:
                continue
            with file_lock(lock_path(root, f"alert.{name}")) as mine:
                alert = _read(alerts, name) if mine else None
                if not alert or alert["event"] != "failing":
                    continue
                if not _was_told(alert):
                    del alerts[name]
                    continue
                alerts[name] = {
                    **alert,
                    "event": "removed",
                    "at": core.iso(now or core.utcnow()),
                    "report": {"status": "pending", "tries": 0, "last_try": None},
                }
                marked.append(name)
        except Exception:  # one unreadable alert must not stop the others, or the tick
            continue
    return marked


def retry_seconds(setting: Mapping[str, Any]) -> float:
    """Seconds between two tries of a report: never sooner than its command can still be running."""
    timeout = float(setting.get("timeout_s") or DFLT_REPORT_TIMEOUT_S)
    return max(REPORT_RETRY_SECONDS, timeout + RETRY_MARGIN_SECONDS)


def claim_due(
    *, root: str | os.PathLike[str] | None = None, now: datetime | None = None
) -> list[str]:
    """The jobs whose report should be sent now; each is claimed, so two ticks send it once.

    A report is due when it was never tried, or when its last try failed (or never
    came back) at least :func:`retry_seconds` ago, up to :data:`MAX_REPORT_TRIES`
    tries. Never raises.
    """
    setting = on_failure_setting(root)
    if not setting:
        return []
    now = now or core.utcnow()
    mark_removed(root=root, now=now)
    alerts, due, spacing = alerts_store(root), [], retry_seconds(setting)
    for name in list(alerts):
        try:
            with file_lock(lock_path(root, f"alert.{name}")) as mine:
                alert = _read(alerts, name) if mine else None
                report = (alert or {}).get("report") or {}
                if not alert or report.get("status") == "ok":
                    continue
                tries, last = report.get("tries", 0), report.get("last_try")
                if tries >= MAX_REPORT_TRIES:
                    continue
                # a last try later than now was made while the clock was ahead: due
                if (
                    last
                    and 0 <= (now - triggers.instant(last)).total_seconds() < spacing
                ):
                    continue
                alert["report"] = {
                    **report,
                    "status": "pending",
                    "tries": tries + 1,
                    "last_try": core.iso(now),
                }
                alerts[name] = alert
                due.append(name)
        except Exception:  # one unreadable alert must not stop the others, or the tick
            continue
    return due


def report_environment(
    alert: Mapping[str, Any],
    task: Mapping[str, Any],
    *,
    root: str | os.PathLike[str] | None = None,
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
            "WHENTHEN_LAST_LINE": _one_line(
                alert.get("last_line")
            ),  # a NUL would stop the report starting (#95)
            "WHENTHEN_DETAIL": _one_line(alert.get("detail")),
            "WHENTHEN_WHEN": alert.get("when") or "",
            "WHENTHEN_OWNER_REPO": alert.get("owner_repo") or "",
            "WHENTHEN_INSTALLATION": installation_id(root),
        }
    )
    if alert.get("trial"):
        env["WHENTHEN_TRIAL"] = "1"
    return env


def deliver(
    name: str,
    *,
    root: str | os.PathLike[str] | None = None,
    alert: Mapping[str, Any] | None = None,
    run: Callable[..., tuple[str, int | None, str]] | None = None,
) -> dict[str, Any]:
    """Run the report command for job ``name``'s alert and record how it went.

    ``alert`` sends that alert instead of the stored one and records nothing (a trial
    by hand). ``run(task, env, log_path, timeout_s)`` runs the command
    (:func:`whenthen.core.run_command` by default). Whatever goes wrong while the
    command is prepared or run is recorded as a failed try, so it is tried again and
    shows in ``status``. After a ``recovered`` or ``removed`` report is delivered,
    the alert is dropped: there is nothing left to watch.
    """
    setting = on_failure_setting(root)
    if not setting:
        raise core.JobError(
            "no command is set for failures: `whenthen on-failure --command ...`"
        )
    alerts = alerts_store(root)
    stored = alert is None
    alert = _read(alerts, name) if stored else alert
    if not alert:
        raise core.JobError(f"no report is waiting for the job {name!r}")
    job = core.jobs_store(root).get(name)
    own = (
        (job.get("policy") or {}).get("on_failure_task")
        if isinstance(job, dict)
        else None
    )
    task = (
        own or setting["task"]
    )  # a job's own command, when it has one, else the installation's
    # a trial has a log of its own: it must not wipe, or mix into, that of a real report
    log_path = report_log_path(name, root)
    if not stored:
        log_path = log_path.with_suffix(".trial.log")
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_bytes(b"")  # the log is of this try only
        env = report_environment(alert, task, root=root)
        gate = {"policy": {}, "task": task}  # the report command passes a job's guards
        refused = guards.refusal(gate, env)
        if refused:
            status, code, detail = "error", None, refused
        else:
            status, code, detail = (run or core.run_command)(
                task,
                guards.job_env(gate, env),
                log_path,
                setting.get("timeout_s", DFLT_REPORT_TIMEOUT_S),
            )
    except Exception as e:
        status, code = "error", None
        detail = f"the report could not be run: {getattr(e, 'strerror', None) or e}"
    last_line = core.tail(log_path)
    outcome = {
        "job": name,
        "event": alert["event"],
        "status": status,
        "exit_code": code,
        "detail": detail,
        "last_line": last_line,
        "log": str(log_path),
    }
    if not stored:
        return outcome
    with file_lock(lock_path(root, f"alert.{name}"), wait=LOCK_WAIT_S) as mine:
        current = _read(alerts, name) if mine else None
        if not current or (current["event"], current["at"]) != (
            alert["event"],
            alert["at"],
        ):
            return outcome  # the job moved on while the command ran: that report is still pending
        if status == "ok" and current["event"] in ("recovered", "removed"):
            del alerts[name]
            return outcome
        why = detail or last_line or (f"exit {code}" if code is not None else status)
        current["report"] = {
            **(current.get("report") or {}),
            "status": "ok" if status == "ok" else "failed",
            "detail": "" if status == "ok" else why,
            "at": core.iso(core.utcnow()),
        }
        alerts[name] = current
    return outcome


def spawn_report(name: str, *, root: str | os.PathLike[str] | None = None) -> None:
    """Start ``whenthen report <name>`` detached, so the tick does not wait for it."""
    core.spawn_detached([sys.executable, "-m", "whenthen", "report", name], root=root)


def deliver_due(
    *,
    root: str | os.PathLike[str] | None = None,
    now: datetime | None = None,
    spawn: Callable[..., None] | None = None,
) -> list[str]:
    """Start the reports that are due; return the jobs they are for. The tick calls this."""
    started = []
    for name in claim_due(root=root, now=now):
        try:
            (spawn or spawn_report)(name, root=root)
        except Exception:
            continue  # claimed and not started: tried again after the retry interval
        started.append(name)
    return started


def undelivered(root: str | os.PathLike[str] | None = None) -> list[dict[str, Any]]:
    """Alerts whose report did not get through: what ``status`` shows as a problem.

    That is a report whose command failed, and one whose tries are used up without
    the command ever saying how it went.
    """
    alerts = alerts_store(root)
    found = []
    for name in list(alerts):
        alert = _read(alerts, name)
        if alert is None:
            if name in alerts:
                found.append(
                    {"name": name, "event": "unknown", "tries": 0, "gave_up": True,
                     "unreadable": True, "detail": "the record cannot be read"}
                )  # fmt: skip
            continue
        report = alert.get("report") or {}
        tries = report.get("tries", 0)
        gave_up = tries >= MAX_REPORT_TRIES
        silent = report.get("status") == "pending" and gave_up
        if report.get("status") == "failed" or silent:
            found.append(
                {
                    "name": name,
                    "event": alert["event"],
                    "tries": tries,
                    "detail": report.get("detail", "")
                    or ("the report never said how it went" if silent else ""),
                    "gave_up": gave_up,
                }
            )
    return found
