"""The verbs: plain functions, JSON-ready values in and out. The single list every surface reads.

This module is the one description of what whenthen can do. The command line
(``python -m whenthen``) is generated from :data:`_dispatch_funcs`; an MCP server or
an HTTP service would be generated from the same list. Nothing here prints or exits:
a function returns a dict (or raises one of the package's errors), and the surface
decides how to show it.

Two keyword arguments recur and are the seams: ``root`` (the data root; default
``$WHENTHEN_DATA_DIR`` or ``~/.local/share/whenthen``) and ``clock`` (what wakes the
tick; default the cron clock). The command line hides both.
"""

from __future__ import annotations

import importlib
import json
import os
import shlex
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from . import core, intents as _intents, triggers
from .clock import ClockError, CronClock
from .store import check_name, data_dir, write_atomic

DATA = Path(__file__).parent / "data"

#: A job whose next occurrence is this many seconds in the past is called overdue.
OVERDUE_SECONDS = 600


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _pairs(items: Iterable[str] | str | None, *, what: str) -> dict[str, str]:
    """``["a=1", "b=2"]`` as a dict; an entry without ``=`` is an error."""
    if isinstance(items, str):
        items = [items]
    found = {}
    for item in items or ():
        key, sep, value = item.partition("=")
        if not sep or not key:
            raise core.JobError(f"{what} is written NAME=value; got {item!r}")
        found[key] = value
    return found


def _when_text(when: datetime | None, now: datetime) -> str | None:
    if when is None:
        return None
    gap = (when - now).total_seconds()
    relative = f"in {triggers.format_duration(gap)}" if gap >= 0 else f"{triggers.format_duration(gap)} ago"
    return f"{triggers.format_instant(when)} ({relative})"


def _echo(job: dict, upcoming: list[datetime], now: datetime) -> str:
    """The one line a person checks before trusting a job."""
    text = f"{job['name']}: runs `{shlex.join(job['task']['argv'])}` "
    if not upcoming:
        return text + triggers.describe(job["trigger"]) + "; it will not fire again."
    if job["trigger"].get("kind") == "at":
        return text + f"once, {_when_text(upcoming[0], now)}."
    text += triggers.describe(job["trigger"])
    text += f"; next {_when_text(upcoming[0], now)}"
    if len(upcoming) > 1:
        text += ", then " + ", ".join(triggers.format_instant(w) for w in upcoming[1:])
    return text + "."


def _task_argv(*, command, intent, script, call, params, root) -> tuple[list[str], str | None, str | None]:
    """The argv for the one task form given, the intent's working directory, a stored script's hash."""
    forms = {"--command": command, "--intent": intent, "--script": script, "--call": call}
    given = [flag for flag, value in forms.items() if value]
    if len(given) != 1:
        raise core.JobError(
            "say what to run with exactly one of: --command, --intent, --script, --call"
            + (f" (got {', '.join(given)})" if given else " (got none)")
        )
    if params and not (intent or call):
        raise core.JobError("--param goes with --intent (its parameters) or --call (keyword arguments)")
    if command:
        return shlex.split(command), None, None
    if intent:
        record = _intents.get_intent(intent, root=root)
        return _intents.expand(record, params), record.get("cwd"), None
    if script:
        name, *rest = shlex.split(script)
        path = data_dir(root) / "scripts" / check_name(name, what="script name")
        if not path.is_file():
            raise core.JobError(f"no script named {name!r}; store it first with `whenthen script-put {name} --from <file>`")
        return [str(path), *rest], None, core.file_sha256(path)
    _resolve(call)  # an import that fails should fail now, not at 3 a.m.
    argv = [sys.executable, "-m", "whenthen", "call", call]
    return argv + (["--kwargs", json.dumps(params, sort_keys=True)] if params else []), None, None


def add(
    name: str,
    *,
    command: str | None = None,
    intent: str | None = None,
    script: str | None = None,
    call: str | None = None,
    param: list[str] = (),
    at: str | None = None,
    in_: str | None = None,
    every: str | None = None,
    cron: str | None = None,
    times: str | None = None,
    weekdays: str | None = None,
    days: str | None = None,
    months: str | None = None,
    tz: str | None = None,
    cwd: str | None = None,
    env: list[str] = (),
    env_file: str | None = None,
    timeout: str | None = None,
    grace: str | None = None,
    overlap: str = "skip",
    source: str | None = None,
    quote: str | None = None,
    replace: bool = False,
    dry_run: bool = False,
    root: str | None = None,
    clock: Any = None,
) -> dict:
    """Add a job: what to run, and when. Returns the record, an echo line and the next fire times.

    What (exactly one): ``command`` (one program with its arguments, no shell syntax),
    ``intent`` (a vocabulary key, with ``param`` NAME=value), ``script`` (a stored
    script's name, then its arguments), or ``call`` (a Python function as
    ``package.module:function``, with ``param`` as keyword arguments).

    When (exactly one): ``at`` (an ISO date-time, or HH:MM), ``in_`` (``--in``; a duration
    from now: 10h, 1h30m), ``every`` (an interval: 30m, 1d), ``cron`` (five fields), or
    ``times`` (HH:MM, several with commas) with optional ``weekdays``, ``days``,
    ``months``. ``tz`` is an IANA zone for wall-clock times; default this machine's.

    ``dry_run`` checks everything and stores nothing. ``timeout`` and ``grace`` are
    durations. ``source`` and ``quote`` record who asked, and in which words.
    """
    now = _now()
    params = _pairs(param, what="--param")
    argv, intent_cwd, script_hash = _task_argv(command=command, intent=intent, script=script, call=call, params=params, root=root)
    task = core.command_task(argv, cwd=cwd or intent_cwd, env=_pairs(env, what="--env"), env_file=env_file)
    if script_hash:  # the job runs this script and no other: fire() refuses a changed one
        task["script_sha256"] = script_hash
    trigger = triggers.build(
        now=now, at=at, in_=in_, every=every, cron=cron, times=times,
        weekdays=weekdays, days=days, months=months, tz=tz,
    )  # fmt: skip
    job = core.make_job(
        name,
        trigger=trigger,
        task=task,
        overlap=overlap,
        timeout_s=triggers.parse_duration(timeout).total_seconds() if timeout else None,
        misfire_grace_s=triggers.parse_duration(grace).total_seconds() if grace else None,
        source=source,
        quote=quote,
        intent=intent,
        now=now,
    )
    upcoming = triggers.upcoming(trigger, after=now, count=3)
    result: dict[str, Any] = {
        "registered": False,
        "echo": _echo(job, upcoming, now),
        "next": [w.isoformat(timespec="seconds") for w in upcoming],
        "job": job,
        "warnings": [],
    }
    if dry_run:
        return result
    core.put_job(job, replace=replace, root=root)
    result["registered"] = True
    try:
        result["clock"] = (clock or CronClock(root=root)).install()
    except ClockError as e:
        result["clock"] = {"installed": False, "problem": str(e)}
        result["warnings"].append(f"the job is stored but nothing will run it: {e}")
    return result


def _read_jobs(root) -> tuple[list[dict], list[dict]]:
    """Every job that can be read and evaluated, and a row for each that cannot."""
    good, unreadable = [], []
    store = core.jobs_store(root)
    for name in store:
        try:
            job = store[name]
            core.next_run(job, root=root)
            shlex.join(job["task"]["argv"])
            good.append(job)
        except Exception as e:  # a damaged record must not hide the others
            unreadable.append({"name": name, "state": "unreadable", "error": f"{type(e).__name__}: {e}"})
    return good, unreadable


def _summary(job: dict, *, root, now: datetime) -> dict:
    latest = core.runs(job["name"], limit=1, root=root)
    nxt = core.next_run(job, root=root)
    state = "paused" if job.get("paused") else ("done" if nxt is None else "active")
    return {
        "name": job["name"],
        "state": state,
        "when": triggers.describe(job["trigger"]),
        "next": _when_text(nxt, now),
        "last": f"{latest[0]['status']} at {latest[0].get('started_at') or latest[0].get('scheduled_for')}" if latest else None,
        "command": shlex.join(job["task"]["argv"]),
    }


def ls(*, all: bool = False, root: str | None = None) -> list[dict]:
    """The jobs: name, state, when, next fire, last run, command. ``all`` includes finished one-offs."""
    now = _now()
    jobs, unreadable = _read_jobs(root)
    rows = [_summary(job, root=root, now=now) for job in jobs]
    return [row for row in rows if all or row["state"] != "done"] + unreadable


def show(name: str, *, root: str | None = None) -> dict:
    """One job in full: its record, its echo line, its next fire times and its latest runs."""
    now = _now()
    job = core.get_job(name, root=root)
    nxt = core.next_run(job, root=root)
    upcoming = [nxt, *triggers.upcoming(job["trigger"], after=max(nxt, now), count=2)] if nxt else []
    return {
        **_summary(job, root=root, now=now),
        "echo": _echo(job, upcoming, now),
        "job": job,
        "runs": core.runs(name, limit=3, root=root),
    }


def rm(name: str, *, root: str | None = None) -> dict:
    """Remove a job from the schedule. Its definition is kept aside, and the path is returned."""
    kept = core.remove_job(name, root=root)
    return {"removed": name, "kept_at": str(kept)}


def pause(name: str, *, root: str | None = None) -> dict:
    """Stop a job from firing until it is resumed."""
    core.set_paused(name, True, root=root)
    return {"name": name, "state": "paused"}


def resume(name: str, *, root: str | None = None) -> dict:
    """Let a paused job fire again. What it missed while paused is not replayed."""
    job = core.set_paused(name, False, root=root)
    return _summary(job, root=root, now=_now())


def run(name: str, *, root: str | None = None) -> dict:
    """Run a job now, once, exactly as the clock would, and return the run record.

    The way to test a job before trusting it: same program, same environment, same
    log. It is a real run, so use it when running the task now is harmless.
    """
    return core.fire(name, source="manual", root=root)


def runs(name: str, *, limit: int = 10, root: str | None = None) -> list[dict]:
    """A job's latest runs, newest first: status, exit code, times, the log's last line."""
    core.get_job(name, root=root)
    return core.runs(name, limit=limit, root=root)


def log(name: str, *, occurrence: str | None = None, lines: int = 40, root: str | None = None) -> dict:
    """The end of a run's log (the latest run, or the one with ``occurrence``)."""
    records = core.runs(name, limit=200, root=root)
    chosen = next((r for r in records if occurrence in (None, r["occurrence"])), None)
    if chosen is None or not chosen.get("log"):
        raise core.JobError(f"no run with a log found for {name!r}")
    try:
        text = Path(chosen["log"]).read_text(encoding="utf-8", errors="replace").splitlines()[-lines:]
    except OSError:
        text = []
    return {"job": name, "occurrence": chosen["occurrence"], "status": chosen["status"], "log": chosen["log"], "lines": text}


def status(*, root: str | None = None, clock: Any = None) -> dict:
    """Is everything running? The clock's heartbeat, and each job that is failing or overdue.

    ``ok`` is true when there is nothing to look at. Read ``problems``: each line says
    what is wrong and what to do.
    """
    now = _now()
    jobs, unreadable = _read_jobs(root)
    active = [j for j in jobs if not j.get("paused") and core.next_run(j, root=root) is not None]
    installed = (clock or CronClock(root=root)).status()
    beat = core.clock_heartbeat(root=root, now=now)
    problems = []
    if active and not installed.get("installed"):
        problems.append(
            f"{len(active)} job(s) are waiting and the clock is not installed"
            + (f" ({installed['problem']})" if installed.get("problem") else "")
            + ": run `whenthen clock install`"
        )
    elif installed.get("installed") and beat["stale"]:
        since = f"since {beat['last_tick']}" if beat["last_tick"] else "yet"
        problems.append(f"the clock is installed but has not ticked {since}: check that the scheduler is running (`whenthen clock`)")
    for row in unreadable:
        problems.append(f"{row['name']}: this job's record cannot be read or evaluated ({row['error']}); it will not run. Add it again with --replace, or remove its file")
    known = {row["name"] for row in unreadable}
    for error in beat.get("tick_errors", []):
        if error.get("job") not in known:
            problems.append(f"{error.get('job')}: the last tick could not start this job ({error.get('error')})")
    failing, overdue = [], []
    for job in jobs:
        records = core.runs(job["name"], limit=10, root=root)
        streak = core.failures_in_a_row(records)
        if streak:
            failing.append({"name": job["name"], "failures_in_a_row": streak, "last": records[0]["status"], "last_line": records[0].get("last_line", "")})
            problems.append(f"{job['name']}: the last {streak} run(s) failed ({records[0]['status']}): `whenthen log {job['name']}`")
        nxt = None if job.get("paused") else core.next_run(job, root=root)
        if nxt is not None and (now - nxt).total_seconds() > OVERDUE_SECONDS:
            overdue.append({"name": job["name"], "due": nxt.isoformat(timespec="seconds")})
            problems.append(f"{job['name']}: due {triggers.format_duration((now - nxt).total_seconds())} ago and not run")
    return {
        "ok": not problems,
        "problems": problems,
        "clock": {**installed, **beat},
        "jobs": {"total": len(jobs) + len(unreadable), "active": len(active), "paused": sum(1 for j in jobs if j.get("paused")), "unreadable": len(unreadable)},
        "failing": failing,
        "overdue": overdue,
    }


def tick(*, root: str | None = None) -> dict:
    """Fire whatever is due. The clock calls this once a minute; calling it by hand is harmless."""
    return core.tick(root=root)


def fire(
    name: str,
    *,
    occurrence: str | None = None,
    scheduled_for: str | None = None,
    source: str = "manual",
    coalesced: bool = False,
    root: str | None = None,
) -> dict:
    """Run a job for one occurrence. The entry point for the tick and for outside events.

    ``occurrence`` is a key that makes the run happen at most once: fire the same key
    twice and the second call does nothing.
    """
    return core.fire(name, occurrence=occurrence, scheduled_for=scheduled_for, source=source, coalesced=coalesced, root=root)


def clock(action: str = "status", *, root: str | None = None, clock: Any = None) -> dict:
    """The clock that wakes whenthen each minute: ``status``, ``install`` or ``remove``."""
    it = clock or CronClock(root=root)
    if action not in ("status", "install", "remove"):
        raise core.JobError(f"the clock takes status, install or remove; got {action!r}")
    if action != "status":
        core.refuse_inside_a_run("install or remove the clock")
    done = getattr(it, action)()
    return {**done, **core.clock_heartbeat(root=root)} if action == "status" else done


def intents(*, root: str | None = None) -> list[dict]:
    """The vocabulary: each intent's key, the phrases people use for it, its command and parameters."""
    rows = []
    for record in _intents.intents_store(root).values():
        takes = _intents.parameters(record["argv"])
        rows.append({
            "key": record["key"],
            "phrases": record.get("phrases", []),
            "command": shlex.join(record["argv"]),
            "params": {name: ("required" if required else "optional") for name, required in takes.items()},
            "description": record.get("description", ""),
            "contributed_by": record.get("contributed_by"),
        })  # fmt: skip
    return rows


def intent_add(
    key: str | None = None,
    *,
    command: str | None = None,
    phrase: list[str] = (),
    description: str = "",
    cwd: str | None = None,
    contributed_by: str | None = None,
    from_: str | None = None,
    replace: bool = False,
    root: str | None = None,
) -> dict:
    """Add an intent to the vocabulary, from flags or from a JSON document (``from_``, ``-`` for stdin).

    ``command`` is a template: ``{name}`` is a required parameter, an argument that is
    exactly ``{name?}`` an optional one, ``{python}`` the interpreter running whenthen.
    """
    core.refuse_inside_a_run("change the vocabulary")
    if from_:
        text = sys.stdin.read() if from_ == "-" else Path(from_).expanduser().read_text(encoding="utf-8")
        try:
            given = json.loads(text)
        except ValueError as e:
            raise _intents.IntentError(f"{from_} is not a JSON document: {e}") from e
        record = _intents.make_intent(
            key or given.get("key", ""),
            argv=given.get("argv") or shlex.split(given.get("command", "")),
            phrases=given.get("phrases"),
            description=given.get("description", ""),
            cwd=given.get("cwd"),
            contributed_by=given.get("contributed_by"),
        )
    else:
        if not key or not command:
            raise _intents.IntentError("an intent needs a key and a --command (or --from a JSON document)")
        record = _intents.make_intent(
            key, argv=shlex.split(command), phrases=list(phrase), description=description, cwd=cwd, contributed_by=contributed_by
        )
    store = _intents.intents_store(root)
    if record["key"] in store and not replace:
        raise _intents.IntentError(f"an intent with the key {record['key']!r} exists; pass --replace to change it")
    store[record["key"]] = record
    return record


def intent_rm(key: str, *, root: str | None = None) -> dict:
    """Remove an intent from the vocabulary. Jobs already made from it keep their command."""
    core.refuse_inside_a_run("change the vocabulary")
    _intents.get_intent(key, root=root)
    del _intents.intents_store(root)[key]
    return {"removed": key}


def script_put(name: str, *, from_: str = "-", replace: bool = False, root: str | None = None) -> dict:
    """Store a script under the data root so a job can point at it (``from_``: a file, or ``-`` for stdin).

    For work that is more than one program with arguments: several steps, a pipe, a
    condition. The script must start with a ``#!`` line. It is stored executable and
    readable by its owner only.

    A job runs the script it was added with and no other. Changing a stored script
    needs ``replace``, and every job that used the old one then refuses to run until
    it is added again (``needs_re_adding`` lists them).
    """
    core.refuse_inside_a_run("store or change scripts")
    text = sys.stdin.read() if from_ == "-" else Path(from_).expanduser().read_text(encoding="utf-8")
    if not text.startswith("#!"):
        raise core.JobError("a script must start with a #! line (for example #!/bin/sh) so it can be run directly")
    path = data_dir(root) / "scripts" / check_name(name, what="script name")
    if path.exists() and not replace:
        raise core.JobError(f"a script named {name!r} exists; pass --replace to change it (jobs using it must then be added again)")
    write_atomic(path, text if text.endswith("\n") else text + "\n", mode=0o700)
    digest = core.file_sha256(path)
    stale = sorted(
        job["name"]
        for job in core.jobs_store(root).values()
        if job["task"]["argv"][0] == str(path) and job["task"].get("script_sha256") != digest
    )
    return {"script": name, "path": str(path), "sha256": digest, "needs_re_adding": stale, "use": f"whenthen add <job> --script {name} ..."}


def _resolve(ref: str):
    module_name, _, attr = ref.partition(":")
    if not module_name or not attr:
        raise core.JobError(f"a function is written package.module:function; got {ref!r}")
    try:
        target: Any = importlib.import_module(module_name)
        for part in attr.split("."):
            target = getattr(target, part)
    except (ImportError, AttributeError) as e:
        raise core.JobError(f"cannot find {ref!r} from {sys.executable}: {e}") from e
    if not callable(target):
        raise core.JobError(f"{ref!r} is not callable")
    return target


def call(ref: str, *, kwargs: str | None = None) -> Any:
    """Call a Python function (``package.module:function``) with JSON keyword arguments.

    What a job made with ``--call`` runs. An exception is the run's failure.
    """
    try:
        given = json.loads(kwargs) if kwargs else {}
    except ValueError as e:
        raise core.JobError(f"--kwargs is not JSON: {e}") from e
    result = _resolve(ref)(**given)
    try:
        json.dumps(result)
    except TypeError:
        return repr(result)
    return result


def install_skills(*, home: str | None = None, force: bool = False, dry_run: bool = False) -> list[dict]:
    """Link the bundled skill and agent into a Claude Code home (default ``~/.claude``). Idempotent.

    Something else already at a name is reported as ``conflict`` and left alone
    unless ``force``.
    """
    target = Path(home or os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude").expanduser()
    assets = [(p, target / "skills" / p.name) for p in sorted((DATA / "skills").iterdir()) if p.is_dir()]
    assets += [(p, target / "agents" / p.name) for p in sorted((DATA / "agents").glob("*.md"))]
    rows = []
    for src, dest in assets:
        linked = dest.is_symlink() and Path(os.readlink(dest)).resolve() == src.resolve()
        exists = dest.exists() or dest.is_symlink()
        action = "ok" if linked else ("conflict" if exists and not force else "install")
        if action == "install" and not dry_run:
            if exists:
                dest.unlink() if dest.is_symlink() or dest.is_file() else shutil.rmtree(dest)
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(src, dest, target_is_directory=src.is_dir())
        rows.append({"name": src.name, "to": str(dest), "action": action})
    return rows


#: The single list the command line (and any later surface) is generated from.
_dispatch_funcs = [
    add, ls, show, rm, pause, resume, run, runs, log, status,
    clock, intents, intent_add, intent_rm, script_put, install_skills,
    tick, fire, call,
]  # fmt: skip
