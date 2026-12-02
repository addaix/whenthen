"""The engine: a job is ``(trigger, task, policy)``; a tick finds what is due; ``fire`` runs it.

Three verbs carry the whole design.

- :func:`make_job` builds and checks a job record (plain JSON) and :func:`put_job`
  stores it.
- :func:`tick` is stateless: it derives what is due from the records and the time it
  is given, claims each due occurrence by writing its key, and starts one detached
  ``fire`` per occurrence. Nothing is held in memory between ticks, so a tick that
  crashes is repaired by the next one, and a machine that slept catches up on waking.
- :func:`fire` is the single entry point every run goes through, whoever asks: the
  tick, a person (``whenthen run``), or later an event source. Dedupe by occurrence
  key, the overlap lock, the environment, the timeout, the log and the run record
  all live here and nowhere else.

That last point is the seam for conditions that are not about time: anything that
can decide "now" calls ``fire`` with a key of its own and inherits every guarantee.

Seams, each one keyword argument with a working default: ``root`` (the data root;
the stores under it are mappings), ``now`` (the time, for tests and replays), and
``spawn`` (how the tick starts a run; default a detached process).
"""

from __future__ import annotations

import hashlib
import json
import secrets
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Mapping, MutableMapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import triggers
from .store import JsonFiles, check_name, data_dir, file_lock, is_locked, write_atomic

Job = dict[str, Any]

#: Set in the environment of every task whenthen runs. ``put_job`` refuses to add a
#: job when it is present: a scheduled run may not schedule more runs.
FIRE_ENV = "WHENTHEN_FIRE"

#: Variables copied from the firing process into a task's environment. A scheduler
#: hands a job almost nothing; these are the ones a program needs to find its home.
BASE_ENV = ("HOME", "USER", "LOGNAME", "SHELL", "LANG", "LC_ALL", "TMPDIR")

#: The clock is called stale when its last tick is older than this many seconds.
STALE_CLOCK_SECONDS = 180

#: The clock's own log (what the tick wrote to stderr) is cut back when it passes this size.
MAX_CLOCK_LOG_BYTES = 1_000_000

#: Run records (and their logs) kept per job; older ones are dropped after each run.
DFLT_KEEP_RUNS = 200

OVERLAP_POLICIES = ("skip", "allow")

#: Run statuses that mean the task did not do its work.
FAILED_STATUSES = ("failed", "timeout", "error", "interrupted")


class JobError(ValueError):
    """A job could not be made, found or run as asked."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(when: datetime) -> str:
    return when.astimezone(timezone.utc).isoformat(timespec="seconds")


# ----------------------------------------------------------------------------- stores


def jobs_store(root: str | os.PathLike | None = None) -> MutableMapping:
    """Job definitions by name."""
    return JsonFiles(data_dir(root) / "jobs")


def state_store(root: str | os.PathLike | None = None) -> MutableMapping:
    """Per job, the last occurrence the tick handled."""
    return JsonFiles(data_dir(root) / "state")


def runs_dir(name: str, root: str | os.PathLike | None = None) -> Path:
    """The folder of one job's run records and logs."""
    return data_dir(root) / "runs" / check_name(name, what="job name")


def get_job(name: str, *, root: str | os.PathLike | None = None) -> Job:
    """The job called ``name``; an error naming the jobs that exist when there is none."""
    jobs = jobs_store(root)
    try:
        return jobs[name]
    except KeyError:
        known = ", ".join(jobs) or "none yet"
        raise JobError(f"no job named {name!r} (jobs: {known})") from None


# --------------------------------------------------------------------------- the task


def resolve_program(program: str, *, path: str | None = None, cwd: str | None = None) -> str:
    """The absolute path of ``program``, looked up on ``path`` as the scheduler would.

    A job stores an absolute program path because the process that fires it has a
    minimal ``PATH``; resolving when the job is made is what turns "command not
    found, every tick, silently" into an error the person sees at once.
    """
    expanded = os.path.expanduser(program)
    if os.sep in expanded:
        candidate = Path(expanded) if os.path.isabs(expanded) else Path(cwd or os.getcwd()) / expanded
        if candidate.is_file() and os.access(candidate, os.X_OK):
            # abspath, never resolve(): following the symlink of a virtual environment's
            # python lands on the base interpreter, which has none of its packages.
            return os.path.abspath(candidate)
        raise JobError(f"{program!r} is not an executable file")
    found = shutil.which(program, path=path)
    if found is None:
        raise JobError(
            f"{program!r} was not found on the PATH the job will run with; give its full path, or pass the PATH it needs"
        )
    return os.path.abspath(found)


def command_task(
    argv: list[str],
    *,
    cwd: str | None = None,
    env: Mapping[str, str] | None = None,
    env_file: str | None = None,
) -> dict:
    """A command task: one program and its arguments, run without a shell.

    The program is pinned to its absolute path and the ``PATH`` of the caller is kept
    with the task (unless ``env`` gives one), so the run finds the same tools the
    caller has. ``env`` holds names and values that are not secret; secrets belong
    in ``env_file`` (``NAME=value`` lines), read when the task runs and never copied
    into the record.
    """
    if not argv:
        raise JobError("the command is empty")
    kept = dict(env or {})
    kept.setdefault("PATH", os.environ.get("PATH", os.defpath))
    for key, value in kept.items():
        if "\n" in key or "\n" in str(value) or "=" in key:
            raise JobError(f"the environment entry {key!r} cannot be stored")
    if cwd is not None and not Path(cwd).expanduser().is_dir():
        raise JobError(f"the working directory {cwd!r} does not exist")
    if env_file is not None and not Path(env_file).expanduser().is_file():
        raise JobError(f"the environment file {env_file!r} does not exist")
    resolved_cwd = str(Path(cwd).expanduser().resolve()) if cwd else None
    program = resolve_program(argv[0], path=kept["PATH"], cwd=resolved_cwd)
    return {
        "kind": "command",
        "argv": [program, *map(str, argv[1:])],
        "cwd": resolved_cwd,
        "env": kept,
        "env_file": str(Path(env_file).expanduser().resolve()) if env_file else None,
    }


def _read_env_file(path: str) -> dict[str, str]:
    found = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.removeprefix("export ").partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        found[key.strip()] = value
    return found


def task_environment(task: Mapping, *, name: str, occurrence: str) -> dict[str, str]:
    """The environment a task runs with: a small base, the task's own, the file's, ours."""
    env = {key: os.environ[key] for key in BASE_ENV if key in os.environ}
    env.update(task.get("env") or {})
    if task.get("env_file"):
        env.update(_read_env_file(task["env_file"]))
    env.update({FIRE_ENV: "1", "WHENTHEN_JOB": name, "WHENTHEN_OCCURRENCE": occurrence})
    return env


# ---------------------------------------------------------------------------- the job


def make_job(
    name: str,
    *,
    trigger: Mapping,
    task: Mapping,
    overlap: str = "skip",
    timeout_s: float | None = None,
    misfire_grace_s: float | None = None,
    source: str | None = None,
    quote: str | None = None,
    intent: str | None = None,
    now: datetime | None = None,
) -> Job:
    """A checked job record, not yet stored.

    ``overlap`` says what to do when the previous run is still going (``skip`` or
    ``allow``); ``timeout_s`` stops a run that outlives it; ``misfire_grace_s`` is how
    late an occurrence may start (``None``: however late, once). ``source`` and
    ``quote`` record who asked and in which words.
    """
    now = now or _now()
    check_name(name, what="job name")
    if overlap not in OVERLAP_POLICIES:
        raise JobError(f"overlap must be one of {', '.join(OVERLAP_POLICIES)}; got {overlap!r}")
    if task.get("kind") != "command" or not task.get("argv"):
        raise JobError("this version runs one kind of task: a command (a program and its arguments)")
    if triggers.next_fire(trigger, now) is None:
        raise JobError(f"this trigger never fires after now: {triggers.describe(trigger)}")
    for label, value in (("timeout", timeout_s), ("grace", misfire_grace_s)):
        if value is not None and value <= 0:
            raise JobError(f"the {label} must be a positive number of seconds")
    return {
        "name": name,
        "trigger": dict(trigger),
        "task": dict(task),
        "policy": {"overlap": overlap, "timeout_s": timeout_s, "misfire_grace_s": misfire_grace_s},
        "paused": False,
        "created_at": _iso(now),
        "machine": socket.gethostname(),
        "source": source,
        "quote": quote,
        "intent": intent,
    }


def refuse_inside_a_run(what: str) -> None:
    """Raise when this process was started by whenthen: a scheduled run may not ``what``.

    Every verb that changes what will run (jobs, scripts, the vocabulary, the clock)
    calls this. It is a guard against accident and against an agent that follows its
    instructions loosely, not a security boundary: a process running as the same
    user can always write the files directly.
    """
    if os.environ.get(FIRE_ENV):
        raise JobError(f"a scheduled run may not {what}: this process was started by whenthen itself")


def file_sha256(path: str | os.PathLike) -> str:
    """The SHA-256 of a file's bytes, as hex."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def put_job(job: Job, *, replace: bool = False, root: str | os.PathLike | None = None) -> Job:
    """Store ``job``. Refuses a name that exists unless ``replace``; refuses inside a run."""
    refuse_inside_a_run("add or change jobs")
    jobs = jobs_store(root)
    if job["name"] in jobs and not replace:
        raise JobError(f"a job named {job['name']!r} exists; remove it first, or replace it on purpose")
    jobs[job["name"]] = job
    state = state_store(root)
    if job["name"] in state:  # a replaced job starts its schedule afresh
        del state[job["name"]]
    return job


def remove_job(name: str, *, root: str | os.PathLike | None = None) -> Path:
    """Take a job out of the schedule. Its definition is kept under ``removed/``."""
    refuse_inside_a_run("remove jobs")
    job = get_job(name, root=root)
    kept = data_dir(root) / "removed" / f"{name}.{triggers.key_of(_now())}.json"
    write_atomic(kept, json.dumps(job, indent=2, sort_keys=True) + "\n")
    del jobs_store(root)[name]
    state = state_store(root)
    if name in state:
        del state[name]
    return kept


def set_paused(name: str, paused: bool, *, root: str | os.PathLike | None = None, now: datetime | None = None) -> Job:
    """Pause or resume a job. Resuming does not replay what was missed while paused."""
    refuse_inside_a_run("pause or resume jobs")
    job = get_job(name, root=root)
    job["paused"] = paused
    jobs_store(root)[name] = job
    if not paused:
        state_store(root)[name] = {"last_occurrence": _iso(now or _now()), "note": "resumed"}
    return job


def _handled_until(job: Mapping, state: Mapping | None) -> datetime:
    """The instant up to which a job's occurrences are already dealt with."""
    stamp = (state or {}).get("last_occurrence") or job["created_at"]
    return triggers.instant(stamp)


def next_run(job: Mapping, *, root: str | os.PathLike | None = None) -> datetime | None:
    """The first occurrence not yet handled (``None`` if paused or finished).

    It can be in the past: an occurrence that came due while the machine slept is
    fired, late, by the next tick.
    """
    if job.get("paused"):
        return None
    return triggers.next_fire(job["trigger"], _handled_until(job, state_store(root).get(job["name"])))


# --------------------------------------------------------------------------- the tick


def _spawn_fire(name: str, occurrence: str, scheduled_for: str, coalesced: bool, *, root) -> None:
    """Start ``whenthen fire`` detached, so a long run never holds up the next tick."""
    argv = [sys.executable, "-m", "whenthen", "fire", name, "--occurrence", occurrence,
            "--scheduled-for", scheduled_for, "--source", "tick"]  # fmt: skip
    if coalesced:
        argv.append("--coalesced")
    env = dict(os.environ)
    if root is not None:
        env["WHENTHEN_DATA_DIR"] = str(data_dir(root))
    subprocess.Popen(
        argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT, start_new_session=True,
    )  # fmt: skip


def tick(
    *,
    root: str | os.PathLike | None = None,
    now: datetime | None = None,
    spawn: Callable[..., None] | None = None,
) -> dict:
    """Fire every job that is due at ``now``; return what was done.

    Each due occurrence is claimed (its key written to the state store) before its
    run is started, so a second tick cannot start it again. Missed occurrences are
    coalesced into the latest one. An occurrence later than the job's grace is
    recorded as missed and not run.
    """
    now = now or _now()
    spawn = spawn or _spawn_fire
    root_dir = data_dir(root)
    result: dict[str, Any] = {"ticked_at": _iso(now), "fired": [], "missed": [], "errors": []}
    with file_lock(root_dir / "locks" / "tick.lock") as mine:
        if not mine:
            return {**result, "skipped": "another tick is running"}
        jobs, state = jobs_store(root), state_store(root)
        for name in list(jobs):
            try:
                job = jobs[name]
                if job.get("paused"):
                    continue
                found = triggers.due(job["trigger"], after=_handled_until(job, state.get(name)), now=now)
                if found is None:
                    continue
                when, coalesced = found
                key = triggers.key_of(when)
                before = state.get(name)
                state[name] = {"last_occurrence": _iso(when), "claimed_at": _iso(now)}
                late = (now - when).total_seconds()
                grace = job["policy"].get("misfire_grace_s")
                if grace is not None and late > grace:
                    _write_record(name, key, {
                        "job": name, "occurrence": key, "status": "missed", "source": "tick",
                        "scheduled_for": _iso(when), "late_s": round(late),
                        "detail": f"due {triggers.format_duration(late)} ago, beyond the job's grace of {triggers.format_duration(grace)}",
                    }, root=root)  # fmt: skip
                    result["missed"].append({"job": name, "occurrence": key})
                    continue
                try:
                    spawn(name, key, _iso(when), coalesced, root=root)
                except Exception:  # not started: give the occurrence back so the next tick retries it
                    if before is None:
                        del state[name]
                    else:
                        state[name] = before
                    raise
                result["fired"].append({"job": name, "occurrence": key, "late_s": round(late), "coalesced": coalesced})
            except Exception as e:  # one unreadable job must not stop the others
                result["errors"].append({"job": name, "error": f"{type(e).__name__}: {e}"})
        stamp = {"last_tick": _iso(now), "errors": result["errors"]}
        write_atomic(root_dir / "clock.json", json.dumps(stamp) + "\n")
        _trim(root_dir / "clock.log")
    return result


def _trim(path: Path, *, limit: int = MAX_CLOCK_LOG_BYTES, keep: int = MAX_CLOCK_LOG_BYTES // 10) -> None:
    """Keep a log from growing without bound: past ``limit``, keep only its last ``keep`` bytes."""
    try:
        if path.stat().st_size <= limit:
            return
        with open(path, "rb") as f:
            f.seek(-keep, os.SEEK_END)
            tail = f.read()
        write_atomic(path, tail.decode("utf-8", errors="replace"))
    except OSError:
        pass


# ---------------------------------------------------------------------------- the run


def _record_path(name: str, occurrence: str, root) -> Path:
    return runs_dir(name, root) / f"{check_name(occurrence.lower(), what='occurrence key')}.json"


def _write_record(name: str, occurrence: str, record: Mapping, *, root) -> None:
    write_atomic(_record_path(name, occurrence, root), json.dumps(record, indent=2, sort_keys=True) + "\n")


def _claim(name: str, occurrence: str, record: Mapping, *, root) -> bool:
    """Create the run record, failing if it exists: the dedupe by occurrence key."""
    path = _record_path(name, occurrence, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(path, "x", encoding="utf-8") as f:
            f.write(json.dumps(record, indent=2, sort_keys=True) + "\n")
    except FileExistsError:
        return False
    os.chmod(path, 0o600)
    return True


def _tail(path: Path, *, limit: int = 4096) -> str:
    """The last non-empty line of a log, read from its tail only."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - limit))
            lines = f.read().decode("utf-8", "replace").strip().splitlines()
    except OSError:
        return ""
    return lines[-1].strip()[:300] if lines else ""


def _run_command(task: Mapping, env: Mapping[str, str], log_path: Path, timeout_s: float | None) -> tuple[str, int | None, str]:
    """Run the task; return ``(status, exit_code, detail)``. Output goes to the log."""
    with open(log_path, "ab") as log:
        os.chmod(log_path, 0o600)
        try:
            process = subprocess.Popen(
                task["argv"], cwd=task.get("cwd") or env.get("HOME"), env=dict(env),
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                start_new_session=True,
            )  # fmt: skip
        except OSError as e:
            return "error", 127, f"could not start {task['argv'][0]}: {e.strerror or e}"
        try:
            code = process.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            _stop(process)
            return "timeout", None, f"stopped after {triggers.format_duration(timeout_s)}"
    return ("ok" if code == 0 else "failed"), code, ""


def _stop(process: subprocess.Popen, *, patience_s: float = 5.0) -> None:
    """Stop a run and everything it started: ask, wait a little, then insist."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(process.pid, sig)
        except ProcessLookupError:
            return
        try:
            process.wait(timeout=patience_s)
            return
        except subprocess.TimeoutExpired:
            continue


def _script_changed(task: Mapping) -> str | None:
    """Why the task's script may not run: it is not the script the job was added with."""
    expected = task.get("script_sha256")
    if not expected:
        return None
    script = task["argv"][0]
    try:
        actual = file_sha256(script)
    except OSError as e:
        return f"the job's script could not be read: {e.strerror or e}"
    if actual != expected:
        return (
            "the job's script changed after the job was added, so it was not run: "
            "check the script, then add the job again with --replace to accept it"
        )
    return None


def fire(
    name: str,
    *,
    occurrence: str | None = None,
    scheduled_for: str | None = None,
    source: str = "manual",
    coalesced: bool = False,
    root: str | os.PathLike | None = None,
    now: datetime | None = None,
    keep_runs: int = DFLT_KEEP_RUNS,
) -> dict:
    """Run job ``name`` once, for one occurrence, and return the run record.

    ``occurrence`` is the key that makes the run happen at most once: the tick passes
    the scheduled instant, an event source passes the event's id, and a run asked for
    by hand gets a key of its own. A second ``fire`` with a key already recorded does
    nothing and says so (``status: duplicate``).
    """
    job = get_job(name, root=root)
    started = now or _now()
    key = occurrence or f"manual-{triggers.key_of(started)}-{secrets.token_hex(3)}"
    log_path = _record_path(name, key, root).with_suffix(".log")
    record: dict[str, Any] = {
        "job": name,
        "occurrence": key,
        "source": source,
        "status": "started",
        "started_at": _iso(started),
        "scheduled_for": scheduled_for,
        "coalesced": coalesced,
        "machine": socket.gethostname(),
        "argv": job["task"]["argv"],
        "log": str(log_path),
    }
    if scheduled_for:
        record["late_s"] = round((started - triggers.instant(scheduled_for)).total_seconds())
    if not _claim(name, key, record, root=root):
        return {"job": name, "occurrence": key, "status": "duplicate", "detail": "this occurrence already has a run record"}

    def finish(status: str, **more: Any) -> dict:
        record.update(status=status, **more)
        _write_record(name, key, record, root=root)
        return record

    with file_lock(data_dir(root) / "locks" / f"job.{name}.lock") as free:
        if not free and job["policy"].get("overlap", "skip") == "skip":
            return finish("skipped_overlap", detail="the previous run is still going")
        clock = time.monotonic()
        changed = _script_changed(job["task"])
        if changed:
            return finish("error", exit_code=None, detail=changed)
        try:
            env = task_environment(job["task"], name=name, occurrence=key)
        except OSError as e:
            return finish("error", exit_code=None, detail=f"could not read the environment file: {e.strerror or e}")
        status, code, detail = _run_command(job["task"], env, log_path, job["policy"].get("timeout_s"))
        finished = finish(
            status,
            exit_code=code,
            detail=detail,
            ended_at=_iso(_now()),
            duration_s=round(time.monotonic() - clock, 1),
            last_line=_tail(log_path),
        )
    _prune(name, keep=keep_runs, root=root)
    return finished


def _prune(name: str, *, keep: int, root) -> None:
    """Drop the oldest run records (and logs) beyond ``keep``."""
    records = sorted(runs_dir(name, root).glob("*.json"), key=lambda p: p.stat().st_mtime)
    for old in records[: max(0, len(records) - keep)]:
        for path in (old, old.with_suffix(".log")):
            try:
                path.unlink()
            except OSError:
                pass


# ------------------------------------------------------------------------ the reading


def runs(name: str, *, limit: int = 10, root: str | os.PathLike | None = None) -> list[dict]:
    """A job's latest run records, newest first."""
    folder = runs_dir(name, root)
    paths = sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True) if folder.is_dir() else []
    found = []
    for path in paths[:limit]:
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if record.get("status") == "started" and not is_locked(data_dir(root) / "locks" / f"job.{name}.lock"):
            record["status"] = "interrupted"
            record["detail"] = "the run started and left no result: it was killed, or the machine went down"
        found.append(record)
    return found


def failures_in_a_row(records: list[Mapping]) -> int:
    """How many of the latest runs failed, counting back from the newest."""
    count = 0
    for record in records:
        if record.get("status") in FAILED_STATUSES:
            count += 1
        elif record.get("status") in ("ok",):
            break
    return count


def clock_heartbeat(*, root: str | os.PathLike | None = None, now: datetime | None = None) -> dict:
    """When the tick last ran, and whether that is too long ago."""
    path = data_dir(root) / "clock.json"
    try:
        stamp = json.loads(path.read_text(encoding="utf-8"))
        last = triggers.instant(stamp["last_tick"])
    except (OSError, ValueError, KeyError, TypeError):
        return {"last_tick": None, "stale": True, "tick_errors": []}
    age = ((now or _now()) - last).total_seconds()
    return {
        "last_tick": _iso(last),
        "age_s": round(age),
        "stale": age > STALE_CLOCK_SECONDS,
        "tick_errors": stamp.get("errors") or [],
    }
