"""The engine: a job is ``(trigger, task, policy)``; a tick finds what is due; ``fire`` runs it.

Three verbs carry the whole design.

- :func:`make_job` builds and checks a job record (plain JSON) and :func:`put_job`
  stores it.
- :func:`tick` is stateless: it derives what is due from the records and the time it
  is given, claims each due occurrence by writing its key, and starts one detached
  ``fire`` per occurrence. Nothing is held in memory between ticks, so a tick that
  crashes is repaired by the next one, and a machine that slept catches up on waking.
- :func:`fire` is the single entry point every run goes through, whoever asks: the
  tick, a person (``whenthen run``), or an outside program with an event. Dedupe by occurrence
  key, the overlap lock, the environment, the timeout, the log and the run record
  all live here and nowhere else.

That last point is the seam for conditions that are not about time: anything that
can decide "now" calls ``fire`` with a key of its own and inherits every guarantee.

The tick knows nothing about time: it asks each job's trigger whether an occurrence
is due (:func:`whenthen.triggers.due`), so a new kind of condition is an entry in
:data:`whenthen.triggers.KINDS` and no change here.

Keyword arguments with working defaults: ``root`` (the data directory), ``now`` (the
time, for tests and replays), and ``spawn`` (how the tick starts a run, for a program
that embeds the tick; default a detached process).
"""

from __future__ import annotations

import contextlib
import errno
import functools
import hashlib
import itertools
import json
import math
import os
import re
import secrets
import selectors
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.parse
from collections.abc import (
    Collection, Iterable, Iterator, Mapping, MutableMapping, Sequence,
)  # fmt: skip
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from . import agents, guards, triggers
from .errors import WhenthenError
from .store import (
    JsonFiles,
    check_name,
    clock_log_path,
    data_dir,
    file_lock,
    heartbeat_path,
    lock_held,
    lock_path,
    write_atomic,
)

Job = dict[str, Any]

#: Set in the environment of every task whenthen runs. ``put_job`` refuses to add a
#: job when it is present: a scheduled run may not schedule more runs.
FIRE_ENV = "WHENTHEN_FIRE"

#: Variables copied from the firing process into a task's environment. A scheduler
#: hands a job almost nothing; these are the ones a program needs to find its home.
BASE_ENV = ("HOME", "USER", "LOGNAME", "SHELL", "LANG", "LC_ALL", "TMPDIR")

#: The clock is called stale when its last tick is older than this many seconds.
STALE_CLOCK_SECONDS = 180

#: An occurrence the tick claimed is reported if it has no run record after this long.
UNSTARTED_SECONDS = 120

#: The clock's own log (what the tick wrote to stderr) is cut back when it passes this size.
MAX_CLOCK_LOG_BYTES = 1_000_000

#: Seconds between two looks at a log that is kept short while its task runs.
LOG_LOOK_S = 0.05
#: ... and how much of its end is kept when it is emptied.
LOG_KEPT_BYTES = 4096
#: What a pipe can hold at most (Linux, unprivileged), and how much is read of it at a time.
MAX_PIPE_BYTES = 1 << 20
_PIPE_READ = 1 << 16

#: Run records (and their logs) kept per job; older ones are dropped after each run.
DFLT_KEEP_RUNS = 200

#: Beyond those, this many older failed runs of a streak that is still going are kept
#: too, so that a job whose runs are mostly skipped still shows its failures. It is
#: also the longest failure streak a job can be asked to reach.
KEEP_TRIED_RUNS = 20

#: The longest a job's start may be delayed after the tick finds it due.
MAX_DELAY_SECONDS = 600

#: ``catch_up=all`` starts one occurrence per tick (a minute), so gaps must be at least two ticks.
MIN_CATCH_UP_GAP_S = 120.0

CATCH_UP_POLICIES = ("latest", "all")
OVERLAP_POLICIES = ("skip", "allow", "replace")

#: Seconds a run that replaces the previous one waits for it to end (it is stopped, then killed).
#: How long a run waits for a job lock that looks taken before it counts as overlapping:
#: longer than a probe (``store.lock_held``) holds a shared lock, far shorter than any run.
PROBE_GRACE_S = 0.1

REPLACE_WAIT_S = 20.0

#: A job's ``machine`` that means "whichever machine ticks": the tick never skips it.
ANY_MACHINE = "*"

#: Run statuses that mean the task did not do its work.
FAILED_STATUSES = ("failed", "timeout", "error", "interrupted")

#: How much of the end of a run's log is read for an agent's result.
AGENT_LOG_BYTES = 1_000_000

#: Seconds between a failed attempt and its retry when the job gives no ``retry_after``.
DFLT_RETRY_AFTER_S = 60

#: The most retries a job can ask for.
MAX_RETRIES = 10

#: Where a run started by an event (:func:`emit`) finds it: a JSON file, a CloudEvent.
EVENT_FILE_ENV = "WHENTHEN_EVENT_FILE"

#: The largest event, its data included, and how many may wait for one job.
MAX_EVENT_BYTES = 64_000
MAX_EVENTS_WAITING = 100

#: The longest id, source or subject of an event.
MAX_EVENT_ATTRIBUTE = 200

#: Events about a place (``place.entered``, ``place.left``): its name is the subject, and
#: they carry nothing else, so that no coordinate is ever stored or logged here.
PLACE_EVENTS = re.compile(r"place[.:]", re.I)

#: What a position looks like where a name is meant (the text as :func:`_says_position`
#: reads it: plain signs, one space at most): ``geo:``; ``lat`` or its like beside a number;
#: degrees; a plus code; or two numbers: decimal ones with a comma or a semicolon between
#: them, or with a compass letter each; next to each other when one has two decimals; of
#: three decimals or more with something short between them; or one of three decimals beside
#: a whole one. An address (``192.168.1.20``), a version (``18.10.2``), hours
#: (``09.30-10.15``) and ``Room 1.2-1.4`` are names. A name refused by mistake (``Python
#: 3.12/3.9``) costs another name; a position let through is stored, so a doubtful one is
#: refused. Every repeat here is bounded: the text is a stranger's.
_DEGREES = r"(?:(?<![\d.])|(?=[-+]))[-+]?\d{1,3}(?:\.\d{%d,}|,\d{4,})"
_WHOLE = r"[-+]?\d{1,3}(?![\d.])"
_BESIDE = r" ?°? ?[NSEW]? ?[ ,;:/|_+&] ?[NSEW]? ?"
_LABEL = r"\b(?:lat|lon|lng|long|latitude|longitude)"
_COMPASS = r"(?:north|south|east|west|[NSEW])?"
_POSITION = re.compile(
    r"\bgeo:|\d ?° ?\d"
    rf"|{_LABEL} ?[=:].{{0,16}}\d"
    rf"|{_LABEL}\W{{1,8}}{_COMPASS}\W{{0,4}}\d{{1,3}}[.,]\d"
    r"|\b[2-9CFGHJMPQRVWX]{8}\+[2-9CFGHJMPQRVWX]{2,}"
    rf"|{_DEGREES % 1} ?[,;] ?{_DEGREES % 1}"
    rf"|{_DEGREES % 1} ?° ?[NSEW]? ?[,;:/]? ?[NSEW]? ?{_DEGREES % 1}"
    r"|(?<![\d.,])[-+]?\d{1,3},\d+ ?; ?[-+]?\d{1,3},\d"
    rf"|{_DEGREES % 1} ?°? ?[NS]\b\W{{0,8}}{_DEGREES % 1} ?°? ?[EW]\b"
    rf"|{_DEGREES % 2}{_BESIDE}{_DEGREES % 1}|{_DEGREES % 1}{_BESIDE}{_DEGREES % 2}"
    rf"|{_DEGREES % 3} ?[,;] ?{_WHOLE}|(?<![\d.,]){_WHOLE} ?[,;] ?{_DEGREES % 3}"
    rf"|{_DEGREES % 3}\D{{0,16}}{_DEGREES % 3}",
    re.I,
)

#: Signs that stand for another in a position: the minus and dashes, and the ordinal ``º``.
_PLAIN_SIGNS = str.maketrans(
    {
        **dict.fromkeys("\u2212\u2010\u2011\u2012\u2013\u2014", "-"),
        "\u00ba": "°",
        "\u02da": "°",
    }
)


def _says_position(text: str) -> bool:
    """Whether ``text`` holds a position, as written or once what a link quotes is read.

    >>> [_says_position(t) for t in ('home', '48.8584,2', 'q=48.85%2C2.35', 'long:term')]
    [False, True, True, False]
    """
    for _ in range(
        4
    ):  # as written, then quoted once, twice, three times (links in links)
        plain = unicodedata.normalize("NFKC", text.translate(_PLAIN_SIGNS))
        if _POSITION.search(" ".join(plain.split())):
            return True
        text = urllib.parse.unquote(text)
    return False


#: How many events may follow from one another (a job that an event started sends one, and
#: so on): two jobs that answer each other stop there.
MAX_EVENT_HOPS = 10

#: The shortest grace of a job with a check: its run starts a tick after the answer.
MIN_CHECK_GRACE_S = 120

#: A claimed occurrence whose run never started, or a retry that never ran (the job was busy,
#: or its run never came up), is started again at most this many times.
MAX_RESPAWNS = 3

#: How often the tick looks for records that say ``retrying`` with no retry left (each look
#: reads every record kept).
LOST_RETRY_LOOK_S = 600

#: Reading a stored definition or state raises one of these when it was damaged.
#: (``RecursionError``: JSON nested too deep.)
_DAMAGED = (
    ValueError,
    KeyError,
    TypeError,
    AttributeError,
    OverflowError,
    RecursionError,
)

_OWNER_REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9_.-]+")


class JobError(WhenthenError, ValueError):
    """A job could not be made, found or run as asked."""


def _host_key(name: str) -> str:
    """A host name as compared: its first label, in lower case (``Mac.local`` is ``mac``)."""
    return name.partition(".")[0].casefold()


@functools.lru_cache(maxsize=1)
def _local_host_name() -> str | None:
    """macOS's own name for the machine (``scutil --get LocalHostName``): it does not follow the network."""
    if sys.platform != "darwin":
        return None
    try:
        done = subprocess.run(
            ["scutil", "--get", "LocalHostName"],
            capture_output=True, text=True, timeout=5, stdin=subprocess.DEVNULL,
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return None
    return (done.stdout.strip() or None) if done.returncode == 0 else None


def this_machine() -> str:
    """The name a new job is bound to: a stable one (on macOS the host name changes with the network)."""
    return _local_host_name() or socket.gethostname()


def belongs_here(job: Mapping[str, Any]) -> bool:
    """Whether the tick of this machine runs the job: it was added here, or is for any machine.

    A data root shared between machines holds every machine's jobs; each machine's
    tick runs only its own. A record written before jobs were bound to a machine
    (without ``machine_bound``: its ``machine`` was the host name of the day, for
    information only) runs anywhere, as does one without a machine.
    """
    machine = job.get("machine")
    if not machine or machine == ANY_MACHINE or not job.get("machine_bound"):
        return True
    return _is_this_machine(machine)


def _is_this_machine(name: Any) -> bool:
    """Whether ``name``, as a job or a run record holds it, is this machine's."""
    here = {_host_key(socket.gethostname()), _host_key(this_machine())}
    return isinstance(name, str) and _host_key(name) in here


def utcnow() -> datetime:
    """Now, in UTC."""
    return datetime.now(timezone.utc)


def iso(when: datetime) -> str:
    """An instant as ISO text in UTC, to the second."""
    return when.astimezone(timezone.utc).isoformat(timespec="seconds")


# ----------------------------------------------------------------------------- stores


def jobs_store(root: str | os.PathLike[str] | None = None) -> MutableMapping[str, Any]:
    """Job definitions by name."""
    return JsonFiles(data_dir(root) / "jobs")


def state_store(root: str | os.PathLike[str] | None = None) -> MutableMapping[str, Any]:
    """Per job, the last occurrence the tick handled."""
    return JsonFiles(data_dir(root) / "state", keep_damaged=True)


def runs_dir(name: str, root: str | os.PathLike[str] | None = None) -> Path:
    """The folder of one job's run records and logs."""
    return data_dir(root) / "runs" / check_name(name, what="job name")


def get_job(name: str, *, root: str | os.PathLike[str] | None = None) -> Job:
    """The job called ``name``; an error naming the jobs that exist when there is none."""
    jobs = jobs_store(root)
    try:
        return jobs[name]
    except KeyError:
        known = ", ".join(jobs) or "none yet"
        raise JobError(f"no job named {name!r} (jobs: {known})") from None


# --------------------------------------------------------------------------- the task


def resolve_program(
    program: str, *, path: str | None = None, cwd: str | None = None
) -> str:
    """The absolute path of ``program``, looked up on ``path`` as the scheduler would.

    A job stores an absolute program path because the process that fires it has a
    minimal ``PATH``; resolving when the job is made is what turns "command not
    found, every tick, silently" into an error the person sees at once.
    """
    expanded = os.path.expanduser(program)
    if os.sep in expanded:
        candidate = (
            Path(expanded)
            if os.path.isabs(expanded)
            else Path(cwd or os.getcwd()) / expanded
        )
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
) -> dict[str, Any]:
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


def describe_task(task: Mapping[str, Any]) -> str:
    """A task as one line a person can read (and, for a command, paste into a shell)."""
    return shlex.join(task["argv"])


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


def task_environment(
    task: Mapping[str, Any],
    *,
    name: str,
    occurrence: str,
    root: str | os.PathLike[str] | None = None,
) -> dict[str, str]:
    """The environment a task runs with: a small base, the task's own, the file's, ours.

    A data root that is not the default one is named in it, unless the task names one
    itself: a ``whenthen emit`` in the task is then heard by the jobs beside it."""
    env = {key: os.environ[key] for key in BASE_ENV if key in os.environ}
    env.update(task.get("env") or {})
    if task.get("env_file"):
        env.update(_read_env_file(task["env_file"]))
    if root is not None or os.environ.get("WHENTHEN_DATA_DIR"):
        # whole: the task runs in a folder of its own
        env.setdefault("WHENTHEN_DATA_DIR", os.path.abspath(data_dir(root)))
    env.update({FIRE_ENV: "1", "WHENTHEN_JOB": name, "WHENTHEN_OCCURRENCE": occurrence})
    return env


# ---------------------------------------------------------------------------- the job


def make_job(
    name: str,
    *,
    trigger: Mapping[str, Any],
    task: Mapping[str, Any],
    overlap: str = "skip",
    timeout_s: float | None = None,
    misfire_grace_s: float | None = None,
    delay_s: float | None = None,
    jitter_s: float | None = None,
    on_failure_streak: int | None = None,
    ping_url: str | None = None,
    on_failure_task: Mapping[str, Any] | None = None,
    owner_repo: str | None = None,
    subscription_only: bool | None = None,
    machine: str | None = None,
    until: str | None = None,
    count: int | None = None,
    catch_up: str = "latest",
    retry: int | None = None,
    retry_after_s: float | None = None,
    no_retry_on: list[int] | None = None,
    retry_on: list[int] | None = None,
    confirmed_by: str | None = None,
    review: list[str] | None = None,
    source: str | None = None,
    quote: str | None = None,
    intent: str | None = None,
    now: datetime | None = None,
) -> Job:
    """A checked job record, not yet stored.

    ``overlap`` says what to do when the previous run is still going (``skip``, ``allow`` or
    ``replace``: stop the previous run, then start); ``timeout_s`` stops a run that outlives it; ``misfire_grace_s`` is how
    late an occurrence may start (``None``: however late, once); ``delay_s`` is how
    long a run the tick starts waits before its task begins, so that jobs falling due
    on the same tick do not all start in the same second. ``on_failure_streak`` is
    how many failed runs in a row get the job reported (``None``: the installation's
    number; ``0``: never), and ``owner_repo`` (``owner/name``) is the repository the
    job belongs to, for a report that goes to one (:mod:`whenthen.alerts`).
    ``subscription_only`` refuses to start an agent run while an API-key route exists
    (:mod:`whenthen.guards`); ``None`` turns it on when the program is ``claude``.
    ``catch_up`` says what a job does for occurrences missed while the machine slept:
    ``latest`` runs the last one (default), ``all`` runs each, one per tick, oldest first
    (``misfire_grace_s`` still drops the ones that are too late). ``until`` (an ISO instant) and ``count`` end the job: no occurrence after the instant
    runs, and no more than ``count`` do. ``retry`` is how many more attempts a failed run gets within the same occurrence,
    ``retry_after_s`` the wait before each, and ``no_retry_on`` the exit codes that mean
    a retry will not help; ``retry_on`` instead lists the only exit codes that are
    retried (a run stopped by its timeout has no code, so it is not retried either). ``machine`` is the machine whose tick runs the job (default: this one; ``*`` for
    whichever machine ticks, which is what a root that only one machine uses needs
    when its host name may change). ``confirmed_by`` is who saw the command and said yes,
    and ``review`` the reasons it was marked (:mod:`whenthen.risk`). ``source`` and
    ``quote`` record who asked and in which words.
    """
    now = now or utcnow()
    check_name(name, what="job name")
    if overlap not in OVERLAP_POLICIES:
        raise JobError(
            f"overlap must be one of {', '.join(OVERLAP_POLICIES)}; got {overlap!r}"
        )
    if task.get("kind") != "command" or not task.get("argv"):
        raise JobError(
            "this version runs one kind of task: a command (a program and its arguments)"
        )
    if triggers.finished(trigger, state={}, since=now):
        raise JobError(
            f"this trigger never fires after now: {triggers.describe(trigger)}"
        )
    for label, value in (
        ("timeout", timeout_s),
        ("grace", misfire_grace_s),
        ("delay", delay_s),
        ("jitter", jitter_s),
    ):
        if value is not None and value <= 0:
            raise JobError(f"the {label} must be a positive number of seconds")
    if (
        triggers.is_polled(trigger)
        and misfire_grace_s is not None
        and misfire_grace_s < MIN_CHECK_GRACE_S
    ):
        raise JobError(
            f"with --when, --grace is at least {triggers.format_duration(MIN_CHECK_GRACE_S)}: a run "
            "starts at the tick after the answer, so a shorter one would miss every change"
        )
    if (
        delay_s or jitter_s
    ) and overlap != "allow":  # skip drops the next runs, replace stops this one
        gap = triggers.min_gap_seconds(trigger, after=now, look=10)
        wait = (delay_s or 0) + (jitter_s or 0)
        if gap is not None and wait * 2 > gap:
            # the wait holds the job's lock, so the next occurrences would find it taken and be skipped
            raise JobError(
                f"a delay of {triggers.format_duration(delay_s or 0)} plus a jitter of {triggers.format_duration(jitter_s or 0)} "
                f"must be at most half of the {triggers.format_duration(gap)} between runs (the run itself needs the rest), or runs would be skipped as overlapping (or, with `replace`, stopped by the next one); `--overlap allow` lifts this"
            )
    if jitter_s is not None and jitter_s > MAX_DELAY_SECONDS:
        raise JobError(
            f"jitter can be at most {triggers.format_duration(MAX_DELAY_SECONDS)}"
        )
    if delay_s is not None and delay_s > MAX_DELAY_SECONDS:
        raise JobError(
            f"a delay spreads out jobs that fall due together; it can be at most {triggers.format_duration(MAX_DELAY_SECONDS)} (for a later start, give a later time)"
        )
    if on_failure_streak is not None and not 0 <= on_failure_streak <= KEEP_TRIED_RUNS:
        raise JobError(
            f"the failure streak is a number of failed runs in a row, at most {KEEP_TRIED_RUNS} (0: never report this job)"
        )
    if catch_up not in CATCH_UP_POLICIES:
        raise JobError(
            f"catch_up must be one of {', '.join(CATCH_UP_POLICIES)}; got {catch_up!r}"
        )
    if catch_up == "all":
        gap = triggers.min_gap_seconds(trigger, after=now)
        if gap is not None and gap < MIN_CATCH_UP_GAP_S:
            raise JobError(
                f"--catch-up all runs one missed occurrence per tick (a minute), so it cannot work through a backlog "
                f"for a job that runs every {triggers.format_duration(gap)}; it needs gaps of at least {triggers.format_duration(MIN_CATCH_UP_GAP_S)}"
            )
    if until is not None:
        if triggers.instant(until) <= now:
            raise JobError(f"--until {until} is already past")
        first = (
            triggers.next_fire(trigger, now) if triggers.can_forecast(trigger) else None
        )
        if first is not None and first > triggers.instant(until):
            raise JobError(
                f"--until {until} is before the job's first run ({first.isoformat(timespec='seconds')}), so it would never run"
            )
    if count is not None and count < 1:
        raise JobError("--count is a number of runs, 1 or more")
    if retry is not None and not 0 <= retry <= MAX_RETRIES:
        raise JobError(f"retry is a number of extra attempts, from 0 to {MAX_RETRIES}")
    if retry_after_s is not None and retry_after_s <= 0:
        raise JobError("the wait before a retry must be a positive number of seconds")
    if (retry_after_s is not None or no_retry_on or retry_on) and not retry:
        raise JobError("--retry-after, --no-retry-on and --retry-on go with --retry")
    if no_retry_on and retry_on:
        raise JobError(
            "--retry-on and --no-retry-on are two ways to say the same thing: give one"
        )
    for flag, codes in (("--no-retry-on", no_retry_on), ("--retry-on", retry_on)):
        if codes is not None and not all(
            isinstance(c, int) and not isinstance(c, bool) and 0 < c < 256
            for c in codes
        ):
            raise JobError(f"{flag} is a list of exit codes, 1 to 255")
    if owner_repo is not None and not _OWNER_REPO.fullmatch(owner_repo):
        raise JobError(f"a repository is written owner/name; got {owner_repo!r}")
    return {
        "name": name,
        "trigger": dict(trigger),
        "task": dict(task),
        "policy": {
            "overlap": overlap,
            "timeout_s": timeout_s,
            "misfire_grace_s": misfire_grace_s,
            "delay_s": delay_s,
            "jitter_s": jitter_s,
            "on_failure_streak": on_failure_streak,
            "ping_url": ping_url,
            "on_failure_task": dict(on_failure_task) if on_failure_task else None,
            "owner_repo": owner_repo,
            "subscription_only": subscription_only,
            "catch_up": catch_up,
            "until": until,
            "count": count,
            "retry": retry or 0,
            "retry_after_s": retry_after_s,
            "no_retry_on": sorted(set(no_retry_on or [])),
            "retry_on": sorted(set(retry_on or [])),
        },
        "paused": False,
        "created_at": iso(now),
        "machine": machine or this_machine(),
        "machine_bound": True,
        "confirmed_by": confirmed_by,
        "review": review or [],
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
        raise JobError(
            f"a scheduled run may not {what}: this process was started by whenthen itself"
        )


def file_sha256(path: str | os.PathLike[str]) -> str:
    """The SHA-256 of a file's bytes, as hex."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def put_job(
    job: Job, *, replace: bool = False, root: str | os.PathLike[str] | None = None
) -> Job:
    """Store ``job``. Refuses a name that exists unless ``replace``; refuses inside a run."""
    refuse_inside_a_run("add or change jobs")
    jobs = jobs_store(root)
    # under the job's state lock, so no tick runs the old job's retry with the new task (#128)
    with job_state_lock(job["name"], root=root):
        if job["name"] in jobs and not replace:
            raise JobError(
                f"a job named {job['name']!r} exists; remove it first, or replace it on purpose"
            )
        jobs[job["name"]] = job
        _forget_state(job["name"], root)  # a replaced job starts its schedule afresh
    return job


def _forget_state(name: str, root) -> None:
    """Drop a job's scheduling state, readable or not, and the events that waited in it."""
    with job_state_lock(name, root=root), contextlib.suppress(KeyError):
        states = state_store(root)
        _forget_events(name, _state_of(states, name), root)
        del states[name]


def _forget_events(name: str, state: Mapping[str, Any], root) -> None:
    for event in triggers.events_waiting(state):
        event_path(name, event["key"], root).unlink(missing_ok=True)


def remove_job(name: str, *, root: str | os.PathLike[str] | None = None) -> Path:
    """Take a job out of the schedule. Its definition is kept under ``removed/``."""
    refuse_inside_a_run("remove jobs")
    get_job(name, root=root)  # no such job: no lock file is made for it
    # the definition and the state go together (#128)
    with job_state_lock(name, root=root):
        job = get_job(name, root=root)
        kept = data_dir(root) / "removed" / f"{name}.{triggers.key_of(utcnow())}.json"
        write_atomic(kept, json.dumps(job, indent=2, sort_keys=True) + "\n")
        del jobs_store(root)[name]
        _forget_state(name, root)
        with contextlib.suppress(OSError, *_DAMAGED):  # the job is gone all the same
            _end_retrying(name, but=None, detail=_REMOVED, root=root)
        # its lock file last, when nothing of the job is left to write: one that waits on
        # it finds it gone and locks the new one
        _state_lock_path(name, root).unlink(missing_ok=True)
    return kept


def set_paused(
    name: str,
    paused: bool,
    *,
    root: str | os.PathLike[str] | None = None,
    now: datetime | None = None,
) -> Job:
    """Pause or resume a job. Resuming does not replay what was missed while paused: a
    recurring job's retry that came due meanwhile will not run. One still ahead does, and
    so does that of a one-off or an event, whose run is all there is of it."""
    refuse_inside_a_run("pause or resume jobs")
    get_job(name, root=root)  # no such job: no lock file is made for it
    # read again under the lock: written from an older read, the definition would undo a
    # replacement or a removal made meanwhile
    with job_state_lock(name, root=root):
        stored = get_job(name, root=root)
        job = {**stored, "paused": paused}
        if paused:
            jobs_store(root)[name] = job
            return job
        state, now = state_store(root), now or utcnow()
        before = _state_of(state, name)
        resumed = {  # worked out first: a job that cannot be resumed stays paused
            **triggers.skip_to(job["trigger"], before, now),
            **_carried(job, before),  # --count survives a pause
            "note": "resumed",
        }
        retry = resumed.get("retry")
        if (
            retry
            and stored.get("paused")
            and _known_recurring(job["trigger"])
            and not (
                _is_retry(retry)
                and (triggers.instant(retry["at"]) > now or _just_claimed(retry, now))
            )
        ):
            del resumed["retry"]
            _end_retry_record(name, retry, _MISSED_PAUSED, root=root)
        _refuse_lost_count(name, root=root)
        jobs_store(root)[name] = job
        _forget_events(name, before, root)
        state[name] = resumed
    return job


def _just_claimed(retry: Mapping[str, Any], now: datetime) -> bool:
    """Whether a tick started ``retry`` so lately that its process may still come up."""
    claimed = retry.get("claimed_at")
    return (
        bool(claimed)
        and _readable_instant(claimed)  # does not parse: no claim (#87)
        # later than now: made while the clock was ahead, so of unknown age
        and 0 <= (now - triggers.instant(claimed)).total_seconds() <= UNSTARTED_SECONDS
    )


def _carried(job: Mapping[str, Any], state: Mapping[str, Any]) -> dict[str, Any]:
    """What a job's state keeps when it is written for an occurrence that does not run: how
    many runs were started (``--count``), and the retry that waits. Dropped with them, that
    retry would leave a record that says ``retrying`` for good."""
    kept = {k: state[k] for k in ("fired", "retry") if state.get(k)}
    if job["policy"].get("count") and "fired" in state:
        kept["fired"] = state[
            "fired"
        ]  # also no number: without it the count starts again
    return kept


def _since(job: Mapping[str, Any]) -> datetime:
    return triggers.instant(job["created_at"])


def next_run(
    job: Mapping[str, Any],
    *,
    root: str | os.PathLike[str] | None = None,
    now: datetime | None = None,
) -> datetime | None:
    """The first occurrence not yet handled (``None`` if paused, finished, or not forecastable).

    It can be in the past: an occurrence that came due while the machine slept is
    fired, late, by the next tick. With ``now``, a remembered occurrence later than
    ``now`` (written while the machine's clock was wrong) is disregarded, as the tick does.
    """
    if job.get("paused"):
        return None
    state = _state_of(state_store(root), job["name"])
    if _ended(job, state):
        return None
    first = triggers.first_unhandled(
        job["trigger"], state=state, since=_since(job), now=now
    )
    return first if first is None or within_end(job, [first]) else None


def within_end(
    job: Mapping[str, Any], instants: Sequence[datetime], *, fired: float = 0
) -> list[datetime]:
    """The instants that fall inside the job's own end conditions (``until``, and ``count`` less ``fired``)."""
    policy = job.get("policy") or {}
    found = list(instants)
    if policy.get("until"):
        found = [w for w in found if w <= triggers.instant(policy["until"])]
    if policy.get("count"):
        # (a ``fired`` with a fraction, in a damaged file: the tick starts what is left of one)
        found = found[: max(math.ceil(policy["count"] - fired), 0)]
    return found


def _ended(
    job: Mapping[str, Any], state: Mapping[str, Any], *, when: datetime | None = None
) -> bool:
    """Whether the job's own end condition holds: ``count`` runs have been started, or ``when`` is past ``until``."""
    policy = job.get("policy") or {}
    if policy.get("count") and state.get("fired", 0) >= policy["count"]:
        return True
    return bool(
        policy.get("until") and when and when > triggers.instant(policy["until"])
    )


def _ended_for_good(
    job: Mapping[str, Any], state: Mapping[str, Any], *, now: datetime
) -> bool:
    """Whether a tick ended the job at its ``until``. Not believed while ``until`` is still
    ahead: the clock was wrong when it was written."""
    until = (job.get("policy") or {}).get("until")
    return bool(state.get("ended")) and (not until or now > triggers.instant(until))


def job_state(
    job: Mapping[str, Any],
    *,
    root: str | os.PathLike[str] | None = None,
    now: datetime | None = None,
) -> str:
    """``paused``, ``done`` (it will never fire again), ``waiting`` (for an event) or ``active``."""
    if job.get("paused"):
        return "paused"
    polled = triggers.is_polled(job["trigger"])
    state = _state_of(state_store(root), job["name"])
    if not triggers.can_forecast(job["trigger"]) and not polled:
        return "done" if _ended(job, state, when=now or utcnow()) else "waiting"
    if polled:  # it needs the clock, and has no next time to show
        now = now or utcnow()
        over = _ended_for_good(job, state, now=now) or _ended(job, state, when=now)
        return "done" if over else "active"
    if _ended(job, state, when=now or utcnow()) or triggers.finished(
        job["trigger"], state=state, since=_since(job), now=now
    ):
        return "done"
    # nothing left before `until`, though `until` itself has not passed
    return "done" if next_run(job, root=root, now=now) is None else "active"


def unstarted(
    job: Mapping[str, Any],
    *,
    root: str | os.PathLike[str] | None = None,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """The occurrence the tick claimed for ``job`` that never got a run record, if any.

    The tick claims an occurrence, then starts its run in another process. If that
    process never came up (a broken interpreter, a bad flag), nothing else would say.
    """
    state = _state_of(state_store(root), job["name"])
    key, claimed = state.get("last_key"), state.get("claimed_at")
    if (
        not isinstance(key, str)
        or not key
        or not claimed
        or _record_path(job["name"], key, root).exists()
    ):
        return None  # no claim, or one that never named a run
    # A claim time that does not parse is a claim of unknown age: read it as old enough,
    # so the occurrence is started again rather than lost (as a retry's claim is, #91).
    # So is one later than now (a clock that was ahead): it would otherwise hold the claim,
    # and a catch_up="all" job with it, for as long as the clock was off (#132).
    age = (
        ((now or utcnow()) - triggers.instant(claimed)).total_seconds()
        if _readable_instant(claimed)
        else UNSTARTED_SECONDS + 1
    )
    if age < 0:
        age = UNSTARTED_SECONDS + 1
    return (
        {"job": job["name"], "occurrence": key, "claimed_at": claimed}
        if age > UNSTARTED_SECONDS
        else None
    )


def _claim_unstarted(
    name: str, state: Mapping[str, Any], *, root, now: datetime
) -> bool:
    """Whether job ``name``'s last claim is too recent to call lost, and its run has not
    written its record yet: started a moment ago, or its start failed and the claim
    could not be given back. An unreadable claim time is no such claim (#87)."""
    key, claimed = state.get("last_key"), state.get("claimed_at")
    if (
        not isinstance(key, str)
        or not key
        or not claimed
        or not _readable_instant(claimed)
    ):
        return False
    if _record_path(name, key, root).exists():
        return False
    age = (now - triggers.instant(claimed)).total_seconds()
    return (
        0 <= age <= UNSTARTED_SECONDS
    )  # a claim from the future is restarted (unstarted)


def _is_retry(found: Any) -> bool:
    """Whether a state's ``retry`` entry is one the tick can run: a text key and a readable time."""
    return (
        isinstance(found, dict)
        and isinstance(found.get("key"), str)
        and bool(found["key"])
        and bool(found.get("at"))
        and _readable_instant(found.get("at"))
    )


def _respawns(state: Any) -> int:
    """How many times the tick started a claimed run again (0 when the state holds anything else)."""
    found = state.get("respawns") if isinstance(state, dict) else None
    return (
        found
        if isinstance(found, int) and not isinstance(found, bool) and found > 0
        else 0
    )


def _alive(pid: Any) -> bool:
    """Whether a process with this id exists on this machine."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # it exists, and is someone else's
        return True
    return True


def _in_flight(record: Mapping[str, Any], *, root) -> bool:
    """Whether a run record marked ``started`` is a run still going on this machine.

    A live pid is not proof: a record stays ``started`` when its run died without
    writing its end, and the pid can then be any process. The proof is that someone
    holds this run's own lock (:func:`run_lock_path`), which the run holds from before its record is written to its end.
    """
    return (
        record.get("status") == "started"
        and _is_this_machine(record.get("machine"))
        and _alive(record.get("pid"))
        and lock_held(
            run_lock_path(root, record.get("job"), str(record.get("occurrence")))
        )
    )


def _cut_short(record: Mapping[str, Any], *, root) -> bool:
    """Whether a record says ``started`` and its run is over. One that another machine
    started is not said to be: only that machine can tell."""
    machine = record.get("machine")
    return (
        record.get("status") == "started"
        and (not machine or _is_this_machine(machine))
        and not _in_flight(record, root=root)
    )


def _is_record(found: Any) -> bool:
    """Whether what a run file held is a run record: the fields every reader relies on are there and text."""
    return (
        isinstance(found, dict)
        and isinstance(found.get("status"), str)
        and isinstance(found.get("occurrence"), str)
        and _readable_instant(found.get("started_at", ""))
    )


def _readable_instant(text: Any) -> bool:
    """Whether ``text`` is an instant as whenthen stores them (absent counts: ``""``)."""
    if text == "":
        return True
    try:
        triggers.instant(text)
    except (ValueError, TypeError, AttributeError, triggers.TriggerError):
        return False
    return True


def _mtime(path: Path) -> float:
    """When a file was last changed; 0 for one that was removed meanwhile (a prune)."""
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


#: How long a reader-writer of a job's state waits for another one to finish.
STATE_LOCK_WAIT_S = 60.0

#: How long the tick waits for a job's state: it holds the tick lock meanwhile, so a job
#: held longer is left to the next tick rather than delaying every other job (#128).
TICK_STATE_LOCK_WAIT_S = 2.0

_held_state_locks = threading.local()


class StateLockTimeout(WhenthenError):
    """A job's state stayed locked longer than :data:`STATE_LOCK_WAIT_S`."""


def _state_lock_path(name: str, root) -> Path:
    return lock_path(root, f"state.{check_name(name, what='job name')}").resolve()


@contextlib.contextmanager
def job_state_lock(
    name: str,
    *,
    root: str | os.PathLike[str] | None = None,
    wait: float | None = None,
) -> Iterator[None]:
    """Hold job ``name``'s state lock: one read and the write made from it at a time (#123).

    The tick's pass over the job, a run setting, replacing or dropping its retry, and a
    pause or resume all read the job's state and write it back; without one lock a
    write made from a stale read erases another occurrence's retry. Re-entrant within a
    thread. Waits at most ``wait`` seconds (default :data:`STATE_LOCK_WAIT_S`), then
    raises :class:`StateLockTimeout`.
    """
    wait = STATE_LOCK_WAIT_S if wait is None else wait
    held = _held_state_locks.__dict__.setdefault("names", {})
    path = _state_lock_path(name, root)
    if held.get(path):
        held[path] += 1
        try:
            yield
        finally:
            held[path] -= 1
        return
    with file_lock(path, wait=wait) as mine:
        if not mine:
            raise StateLockTimeout(f"the state of {name!r} stayed locked for {wait:g}s")
        try:
            held[path] = 1
            yield
        finally:
            held.pop(path, None)


def _state_of(states: Mapping[str, Any], name: str) -> dict[str, Any]:
    """A job's state, or an empty one when the file holds something else."""
    found = states.get(name)
    return dict(found) if isinstance(found, dict) else {}


#: What :func:`state_problem` says of a file that is there and holds nothing readable, and
#: of one that holds something else than a state: what the job has run already is in neither.
_UNREADABLE = "it cannot be read as JSON, or is empty"
_NO_OBJECT = "it does not hold a JSON object"
_NO_INSTANT = "last_occurrence is not an instant"
_FIRED_NO_NUMBER = "fired is not a number"


class StateFileError(WhenthenError):
    """A job's state file holds something the scheduler cannot use."""


def runs_counted(name: str, *, root: str | os.PathLike[str] | None = None) -> float:
    """How many runs job ``name``'s state says it has started; 0 when it says nothing of it."""
    return _state_of(state_store(root), name).get("fired", 0)


def state_problem(
    name: str, *, root: str | os.PathLike[str] | None = None
) -> str | None:
    """What is wrong with job ``name``'s state file, in words; ``None`` when it is fine or absent."""
    states = state_store(root)
    found = states.get(name)
    if found is None and name in states:
        found = states.get(name)  # it may have been written between the two looks
        if found is None:
            return _UNREADABLE
    if found is None:
        return None
    if not isinstance(found, dict):
        return _NO_OBJECT
    # (an unreadable ``claimed_at`` is not one: the tick reads it as no claim and runs
    # the job, which writes it afresh, #90)
    if found.get("last_occurrence") not in (None, "") and not _readable_instant(
        found["last_occurrence"]
    ):
        return _NO_INSTANT
    if "fired" in found and (
        not isinstance(found["fired"], int) or isinstance(found["fired"], bool)
    ):
        return _FIRED_NO_NUMBER
    return None


def stopped_by_state(
    job: Mapping[str, Any], *, root: str | os.PathLike[str] | None = None
) -> str | None:
    """What in ``job``'s state file keeps it from running, in words, or ``None``.

    A file that holds nothing readable stops only a job with a count, which would start
    over; any other job runs on, and its next start writes the file afresh. A job with a
    condition to ask is stopped by anything else that is wrong. One without starts when the
    tick can go on from what the file holds: a ``fired`` that can still be counted from, an
    empty value that is no state or an empty occurrence, and, for an event's job, any of
    these, for it does not look at them. A count needs a state to be in the file.
    """

    def counts_on(state: Mapping[str, Any]) -> bool:
        fired = state.get("fired", 0)
        return isinstance(fired, int) or (
            isinstance(fired, float) and math.isfinite(fired)
        )

    problem = state_problem(job["name"], root=root)
    counted = bool(job["policy"].get("count"))
    if problem == _UNREADABLE:
        return problem if counted else None
    if problem is None or triggers.has_check(job["trigger"]):
        return problem
    states, on_event = state_store(root), job["trigger"].get("kind") == "event"
    if problem == _NO_OBJECT:
        goes_on = not counted and (on_event or not states.get(job["name"]))
        return None if goes_on else problem
    state = _state_of(states, job["name"])
    if problem == _NO_INSTANT and state.get("last_occurrence") and not on_event:
        return problem
    return None if counts_on(state) else _FIRED_NO_NUMBER


def _refuse_lost_count(name: str, *, root) -> None:
    """Raise when job ``name`` has a count and its state file is there without a state in
    it: one written over it would start the count again."""
    job = jobs_store(root).get(name)
    if isinstance(job, dict) and (job.get("policy") or {}).get("count"):
        problem = state_problem(name, root=root)
        if problem in (_UNREADABLE, _NO_OBJECT):
            raise StateFileError(
                f"{name!r}: its state file is damaged: {problem}. Remove state/{name}.json "
                "in the data directory to start the job and its count afresh"
            )


def running(
    name: str, *, root: str | os.PathLike[str] | None = None, not_pid: int | None = None
) -> dict[str, Any] | None:
    """The record of a run of ``name`` that is going on right now, if there is one (not ``not_pid``'s)."""
    folder = runs_dir(name, root)
    paths = (
        sorted(folder.glob("*.json"), key=_mtime, reverse=True)
        if folder.is_dir()
        else []
    )
    for path in paths[:20]:
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            continue
        if not _is_record(record):  # damaged: skipped, as iter_runs does
            continue
        if _in_flight(record, root=root) and record.get("pid") != not_pid:
            return record
    return None


# --------------------------------------------------------------------------- the tick


def _spawn_fire(occurrence: Mapping[str, Any], *, root) -> None:
    """Start ``whenthen fire`` detached, so a long run never holds up the next tick.

    ``occurrence`` has ``job``, ``key``, ``scheduled_for`` (an ISO instant or ``None``),
    ``coalesced`` and ``defined_at`` (which definition of the job it is a run of). A spawner must ignore fields it does not know.
    """

    def option(flag: str, value: str) -> list[str]:
        """``flag value``; as one word when the value (an event's id) starts with a dash."""
        return [f"{flag}={value}"] if value.startswith("-") else [flag, value]

    argv = [sys.executable, "-m", "whenthen", "fire", occurrence["job"],
            *option("--occurrence", occurrence["key"]),
            *option("--source", occurrence.get("source", "tick"))]  # fmt: skip
    if occurrence.get("scheduled_for"):
        argv += ["--scheduled-for", occurrence["scheduled_for"]]
    if occurrence.get("coalesced"):
        argv.append("--coalesced")
    if occurrence.get("attempt", 1) > 1:
        argv += ["--attempt", str(occurrence["attempt"])]
    if occurrence.get("defined_at"):
        argv += ["--defined-at", occurrence["defined_at"]]
    spawn_detached(argv, root=root)


def fire_detached(
    name: str,
    *,
    occurrence: str | None = None,
    scheduled_for: str | None = None,
    source: str = "manual",
    root: str | os.PathLike[str] | None = None,
    spawn: Callable[..., None] | None = None,
) -> dict[str, Any]:
    """Start a run of the job and return at once: what :func:`fire` does, in a process of
    its own, which records how it ended."""
    job = get_job(name, root=root)
    key = occurrence or f"manual-{triggers.key_of(utcnow())}-{secrets.token_hex(3)}"
    said = {"job": name, "occurrence": key}
    if job.get("paused") and source != "manual":
        return {**said, "status": "paused"}
    if _record_path(name, key, root).exists():
        return {**said, "status": "duplicate"}
    if job["policy"].get("overlap", "skip") == "skip" and running(name, root=root):
        return {**said, "status": "busy"}
    start = {"job": name, "key": key, "scheduled_for": scheduled_for, "source": source}
    (spawn or _spawn_fire)(start, root=root)
    return {**said, "status": "started"}


def _spawn_look(name: str, *, root) -> None:
    """Start ``whenthen check`` detached: a check that hangs holds up no tick."""
    spawn_detached([sys.executable, "-m", "whenthen", "check", name], root=root)


def spawn_detached(argv: list[str], *, root: str | os.PathLike[str] | None) -> None:
    """Start ``argv`` in a session of its own, pointed at ``root``; what it cannot say goes to the clock log."""
    env = dict(os.environ)
    if root is not None:
        env["WHENTHEN_DATA_DIR"] = str(data_dir(root))
    log = clock_log_path(root)
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "ab") as errors:  # a run that cannot even start says why here
        subprocess.Popen(
            argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=errors, start_new_session=True,
        )  # fmt: skip


def tick(
    *,
    root: str | os.PathLike[str] | None = None,
    now: datetime | None = None,
    spawn: Callable[..., None] | None = None,
    look: Callable[..., Any] | None = None,
    only: Collection[str] | None = None,
) -> dict[str, Any]:
    """Fire every job that is due at ``now``; return what was done.

    ``only`` looks at those jobs and no other, and is not the clock's tick: it leaves the
    heartbeat, by which a stopped clock is told, as it is.

    The tick asks each job's trigger one question (:func:`whenthen.triggers.due`) and
    knows nothing about instants. Each due occurrence is claimed (its key and the
    trigger's new state written to the state store) before its run is started, so a
    second tick cannot start it again; if the run cannot be started the claim is
    undone and the next tick retries. An occurrence later than the job's grace is
    recorded as missed and not run.

    ``given_up`` lists the occurrences the tick stopped starting again: a retry's
    (``{"job", "occurrence", "retry"}``, its record ended as a failure) and a
    ``catch_up="all"`` job's lost claim (``{"job", "occurrence", "respawns"}``, recorded
    ``error``: a job that never runs is a failure, #136).

    ``spawn(occurrence, *, root)`` starts one run; the default starts a detached
    ``whenthen fire`` on this machine. It is a seam for a Python caller that embeds
    the tick (and for tests); the tick that cron runs always uses the default. It is
    called once the job's state lock is let go, so a ``spawn`` that runs the task
    in-process holds nothing another run of the job needs; a start that fails gives
    the occurrence back, except what another writer changed meanwhile.

    A job with a condition (``--when``) is asked about when it is time:
    ``look(name, *, root)`` starts that (default: a detached ``whenthen check``), and a
    later tick finds in the job's state what the look answered. ``looking`` lists them.

    A job whose state another writer holds past :data:`TICK_STATE_LOCK_WAIT_S` is
    listed under ``busy`` and left to the next tick. A failed start whose claim could
    not be given back even then is listed under ``not_given_back``, with what happens to
    it: the claim stays, a ``catch_up="all"`` job claims nothing after it, and
    :func:`unstarted` starts it again once it is :data:`UNSTARTED_SECONDS` old (a
    coalescing job's next occurrence is claimed over it instead). A restart of such a claim, or of a retry,
    that fails to start is not given back either: it stays claimed and is started again
    later, at most :data:`MAX_RESPAWNS` times, so that bound cannot be undone.
    """
    now = now or utcnow()
    spawn = spawn or _spawn_fire
    look = look or _spawn_look
    result: dict[str, Any] = {
        "ticked_at": iso(now),
        "fired": [],
        "missed": [],
        "given_up": [],
        "errors": [],
        "elsewhere": [],
        "busy": [],
        "not_given_back": [],
        "looking": [],
    }

    def usable(name: str) -> None:
        """Raise when job ``name``'s state file is one the listing says it will not run with."""
        if problem := stopped_by_state(jobs[name], root=root):
            raise StateFileError(problem)

    def claim_look(name: str) -> bool:
        """Whether to ask job ``name``'s condition now; the state then says it was started."""
        job = jobs.get(name)
        if not job or job.get("paused") or not belongs_here(job):
            return False
        now_state = _state_of(state, name)
        if _ended_for_good(job, now_state, now=now) or _ended(job, now_state, when=now):
            return False
        if not triggers.look_due(job["trigger"], state=now_state, now=now):
            return False
        # since when no look has reported: a new one must not hide that the last was lost
        since = triggers.read_instant(now_state.get("asking_since"))
        state[name] = {
            **now_state,
            "look_at": iso(now),
            "asking_since": iso(since if since and since <= now else now),
        }
        return True

    def unclaim_look(name: str, before: Mapping[str, Any]) -> None:
        now_state = state.get(name)
        if not isinstance(now_state, dict) or now_state.get("look_at") != iso(now):
            return  # changed meanwhile
        for field in ("look_at", "asking_since"):
            now_state.pop(field, None)
            if field in before:
                now_state[field] = before[field]
        state[name] = now_state

    def ask(name: str) -> None:
        job = jobs[name]
        if job.get("paused") or not belongs_here(job):
            return
        if not triggers.has_check(job["trigger"]):
            return
        usable(name)
        with job_state_lock(name, root=root, wait=TICK_STATE_LOCK_WAIT_S):
            before = _state_of(state, name)
            mine = claim_look(name)
        if not mine:
            return
        try:
            look(name, root=root)
        except (
            Exception
        ):  # not started: asked again at the next tick, not in --check-every
            with job_state_lock(name, root=root, wait=TICK_STATE_LOCK_WAIT_S):
                unclaim_look(name, before)
            raise
        result["looking"].append(name)

    def claim(name: str) -> dict[str, Any] | None:
        """Read job ``name``'s state and claim what is due, under its state lock;
        return what to start, which the caller starts once the lock is let go: a spawn
        that runs the task in-process must not hold the job's state for the whole run
        (#128)."""
        if name not in jobs:  # removed since the tick listed the jobs
            return None
        job = jobs[name]
        if job.get("paused"):
            return None
        if not belongs_here(job):  # another machine's job in a shared root
            result["elsewhere"].append(name)
            return None
        if triggers.has_check(job["trigger"]):
            # before a retry or a lost claim starts it too: `ls` says that one whose check
            # or state file is damaged will not run
            usable(name)
            triggers.check_settings(job["trigger"])
        else:
            _refuse_lost_count(name, root=root)
        before = state.get(name)
        lost = unstarted(job, root=root, now=now)
        if lost and _queues(job) and _retry_owed(name, before, root=root):
            lost = None  # after that retry, uncounted: its start would end the retry
        if (
            lost
            and not _known_recurring(job["trigger"])
            and job["policy"].get("overlap", "skip") == "skip"
            and running(name, root=root)
        ):
            # another run took the job between the claim and its start: the event (or the
            # one-off, which is the whole job) waits for it, uncounted, as a retry does; its
            # start would only find the job busy again
            return None
        if lost and _respawns(before) < MAX_RESPAWNS:
            # Claimed, and its run never came up (or found the job busy): start it again.
            # `fire` refuses a key that has a record, so this cannot run it twice.
            state[name] = {
                **before,
                "claimed_at": iso(now),
                "respawns": _respawns(before) + 1,
            }
            again = {
                "job": name,
                "key": lost["occurrence"],
                "scheduled_for": before.get("last_occurrence"),
                "coalesced": False,
                "defined_at": job.get("created_at"),
            }
            return {
                "start": again,
                "fired": {
                    "job": name,
                    "occurrence": lost["occurrence"],
                    "respawned": True,
                },
            }
        if lost and (_each_counts(job) or _happens_once(job)):
            # started again MAX_RESPAWNS times and it never came up: its occurrence is given
            # up with a record, as a retry's is, before the next one is claimed over it
            # (#134), or because it is the whole job (#152). The claim of a kind this version
            # does not know stays (and its due retry still starts).
            gave_up = _give_up_claim(job, lost, before, root=root, now=now)
            if gave_up is None:
                return None  # its run came up after all and is writing its record: wait
            if gave_up:
                result["given_up"].append(
                    {"job": name, "occurrence": lost["occurrence"],
                     "respawns": _respawns(before)}
                )  # fmt: skip
        pending = before.get("retry") if isinstance(before, dict) else None
        if pending is not None and not _is_retry(pending):
            _set_retry(name, None, root=root)  # damaged: it cannot run (#96)
            before, pending = state.get(name), None
        if pending and _retry_ended(name, pending, root=root):
            # it was skipped, refused, killed or stopped: its occurrence is over (#57)
            _drop_own_retry(name, pending["key"], root=root)
            before, pending = state.get(name), None
        if pending and (moved := _brought_back(job, pending, now)):
            _set_retry(name, moved, root=root)
            _say_retry_at(name, moved, root=root)
            before, pending = state.get(name), moved
        # a retry that is running holds up the next occurrence only for a job that skips:
        # `replace` stops it, and `allow` runs beside it
        beside = (
            pending
            and job["policy"].get("overlap", "skip") != "skip"
            and _in_flight(
                _read_record(_record_path(name, pending["key"], root)) or {}, root=root
            )
        )
        if (
            pending
            and not beside
            and triggers.instant(pending["at"]) <= now
            and not _would_be_replaced(job, before, now=now)
        ):
            claimed = pending.get("claimed_at")
            if not _just_claimed(pending, now):
                if claimed and _retry_waiting(name, pending, root=root):
                    # started before, and it never ran
                    if job["policy"].get("overlap", "skip") == "skip" and running(
                        name, root=root
                    ):
                        # a run of the job is going on: the retry waits for it,
                        # uncounted (it would only find the job busy again; `replace`
                        # stops that run, and `allow` runs beside it)
                        return None
                    # nothing holds the job, so the start never came up or the lock
                    # is held by something that is not a run: started again a few
                    # times, then given up (#121)
                    if _respawns(pending) >= MAX_RESPAWNS:
                        if _give_up_retry(name, pending, root=root):
                            result["given_up"].append(
                                {"job": name, "occurrence": pending["key"],
                                 "retry": pending["attempt"]}
                            )  # fmt: skip
                        return None
                    pending = {
                        **pending,
                        "respawns": _respawns(pending) + 1,
                    }
                state[name] = {
                    **before,
                    "retry": {**pending, "claimed_at": iso(now)},
                }
                return {
                    "start": {
                        "job": name, "key": pending["key"], "attempt": pending["attempt"],
                        "scheduled_for": pending.get("scheduled_for"), "coalesced": False,
                        "defined_at": job.get("created_at"),
                    },
                    "fired": {
                        "job": name,
                        "occurrence": pending["key"],
                        "retry": pending["attempt"],
                    },
                }  # fmt: skip
            return None
        if _ended(job, before or {}) or _ended_for_good(job, before or {}, now=now):
            return None
        if pending and _queues(job):
            return (
                None  # its events are run in turn: the next waits for this one's retry
            )
        if (
            job["policy"].get("catch_up") == "all" or _each_counts(job)
        ) and _claim_unstarted(name, before or {}, root=root, now=now):
            # its last claim has not started yet (a run's record is its first write): a
            # later occurrence claimed now would overwrite it before `unstarted` starts it
            # again, and that run would be lost without a record (#132)
            return None
        found = triggers.due(
            job["trigger"],
            state=before or {},
            since=_since(job),
            now=now,
            all_missed=job["policy"].get("catch_up") == "all",
            until=job["policy"].get("until"),
        )
        if found is None:
            return None
        if _record_path(name, found.key, root).exists():
            theirs = _read_record(_record_path(name, found.key, root)) or {}
            going_on = (
                not _known_recurring(job["trigger"])
                and job["policy"].get("overlap", "skip") != "allow"
                and _in_flight(theirs, root=root)
            )
            if going_on and not _has_the_job(name, theirs, root=root):
                return None  # someone starts it now, and may yet find the job busy
            # it has a record, so it was handled, whatever the state says (the clock was put
            # back, or a tick was cut short): not started, not counted, its record kept
            state[name] = {
                **found.state,
                **_carried(job, before or {}),
                "last_key": found.key,
                # started again after all, should that run take its record back
                **({"claimed_at": iso(now)} if going_on else {}),
            }
            return None
        if _ended(job, before or {}, when=found.scheduled_for or now):
            # past its `until`: the occurrence is used up, not run, and says so once
            state[name] = {
                **found.state,
                **_carried(job, before or {}),
                "last_key": found.key,
                "ended": True,
            }
            return None
        recurring = triggers.kind_of(job["trigger"]).recurring
        if (
            (not recurring or job["policy"].get("catch_up") == "all")
            and job["policy"].get("overlap", "skip") == "skip"
            and running(name, root=root)
        ):
            # a one-off is the whole job, and with `catch_up=all` each missed occurrence counts:
            # either waits for the run in progress, it is not skipped
            return None
        key, when = found.key, found.scheduled_for
        # written once, whole: a tick cut short between two writes would leave a claim
        # without its count
        claimed = {**found.state, "last_key": key, "claimed_at": iso(now)}
        late = (now - when).total_seconds() if when else 0.0
        grace = job["policy"].get("misfire_grace_s")
        if grace is not None and late > grace:
            dropped_to = None
            if job["policy"].get("catch_up") == "all" and recurring:
                # every occurrence older than the grace is dropped at once, not one per tick
                edge = now - timedelta(seconds=grace)
                if job["policy"].get("until"):
                    edge = min(edge, triggers.instant(job["policy"]["until"]))
                newest_old = triggers.prev_fire(job["trigger"], edge)
                if newest_old and (now - newest_old).total_seconds() <= grace:
                    newest_old = None  # exactly at the grace counts as inside it
                if newest_old and newest_old > when:
                    dropped_to = newest_old
                    claimed["last_occurrence"] = iso(newest_old)
            # the record first: cut short before the state, the next tick finds it and
            # does not run what came too late
            _write_record(name, key, {
                "job": name, "occurrence": key, "status": "missed", "source": "tick",
                "scheduled_for": iso(when), "late_s": round(late),
                "detail": f"due {triggers.format_duration(late)} ago, beyond the job's grace of {triggers.format_duration(grace)}"
                + (f"; so is every occurrence up to {iso(dropped_to)}, dropped with it" if dropped_to else ""),
            }, root=root)  # fmt: skip
            # what is missed is no run: it is not counted, and ends no retry
            state[name] = {**claimed, **_carried(job, before or {})}
            _prune(name, keep=DFLT_KEEP_RUNS, root=root)
            result["missed"].append({"job": name, "occurrence": key})
            return None
        occurrence = {
            "job": name,
            "key": key,
            "scheduled_for": iso(when) if when else None,
            "coalesced": found.coalesced,
            "defined_at": job.get("created_at"),
        }
        wrote = {**claimed, "fired": (before or {}).get("fired", 0) + 1}
        state[name] = wrote
        return {
            "start": occurrence,
            "fired": {
                "job": name,
                "occurrence": key,
                "late_s": round(late),
                "coalesced": found.coalesced,
            },
            # not started: the occurrence is given back so the next tick retries it
            "give_back": {"before": before, "wrote": wrote},
            # what happens to a claim that cannot be given back (read now: the job may be
            # removed or replaced before the give-back ends)
            "then": f"started again after {UNSTARTED_SECONDS}s"
            if job["policy"].get("catch_up") == "all"
            or _each_counts(job)
            or _happens_once(job)
            else "replaced by the next occurrence",
        }

    def give_back(name: str, undo: Mapping[str, Any]) -> None:
        """Undo a claim whose run could not be started: each field the claim wrote goes
        back to what it was, unless another writer changed it since the lock was let go
        (a run setting its retry keeps it). It waits as briefly as the claim did, then,
        rarely (a failed start while another writer holds the job), as long as any writer:
        a claim left in place is lost when a later occurrence of a ``catch_up="all"`` job
        is claimed over it before :func:`unstarted` would start it again."""
        try:
            with job_state_lock(name, root=root, wait=TICK_STATE_LOCK_WAIT_S):
                put_back(name, undo)
        except StateLockTimeout:
            with job_state_lock(name, root=root):
                put_back(name, undo)

    def put_back(name: str, undo: Mapping[str, Any]) -> None:
        before = undo["before"] if isinstance(undo["before"], dict) else {}
        wrote = json.loads(json.dumps(undo["wrote"]))  # as the store reads it back
        now_state = state.get(name)
        if not isinstance(now_state, dict):
            return
        out = dict(now_state)
        for field in set(before) | set(wrote):
            if out.get(field) != wrote.get(field):
                continue  # changed since the claim: the other writer's value stays
            if field in before:
                out[field] = before[field]
            else:
                out.pop(field, None)
        if out:
            state[name] = out
        else:
            _forget_state(name, root)

    def end_lost_retries(name: str) -> None:
        """End each record that says ``retrying`` while the job's state holds no retry for
        it: whatever took that retry away (a claim whose run then found the job paused, a
        run killed at the wrong moment, a job replaced or added again) left nothing to
        start it, and the record would say so for good (#152)."""
        if name not in jobs or not belongs_here(jobs[name]):
            return
        with job_state_lock(name, root=root, wait=TICK_STATE_LOCK_WAIT_S):
            now_state = state.get(name)
            if not isinstance(now_state, dict):
                if name in state:  # damaged: it cannot say that it holds none
                    return
                now_state = {}
            if _claim_unstarted(name, now_state, root=root, now=now):
                return  # the run that starts ends the retries of older occurrences itself
            retry = now_state.get("retry")
            _end_retrying(
                name,
                but=retry["key"] if _is_retry(retry) else None,
                detail=_LOST_RETRY,
                root=root,
            )

    # each claim is made under its job's own lock; the tick's lock keeps the clock's ticks
    # from piling up, and an event must not make the clock miss one
    alone = (
        file_lock(lock_path(root, "tick"))
        if only is None
        else contextlib.nullcontext(True)
    )
    with alone as mine:
        if not mine:
            return {**result, "skipped": "another tick is running"}
        jobs, state = jobs_store(root), state_store(root)
        names = [name for name in jobs if only is None or name in only]
        for name in names:
            try:
                try:  # one writer of its state (#123)
                    with job_state_lock(name, root=root, wait=TICK_STATE_LOCK_WAIT_S):
                        todo = claim(name)
                except StateLockTimeout:  # only the claim's own lock is "busy" (#128)
                    result["busy"].append(name)  # held by another writer: the next tick
                    continue
                if todo is None:
                    continue
                try:
                    spawn(todo["start"], root=root)
                except Exception:
                    if todo.get("give_back"):
                        try:
                            give_back(name, todo["give_back"])
                        except StateLockTimeout:
                            # the claim stays: the tick starts it again once it is
                            # UNSTARTED_SECONDS old, and claims nothing after it meanwhile
                            result["not_given_back"].append({
                                "job": name, "occurrence": todo["start"]["key"],
                                "then": todo["then"],
                            })  # fmt: skip
                    raise
                result["fired"].append(todo["fired"])
            except Exception as e:  # one unreadable job must not stop the others
                result["errors"].append(
                    {"job": name, "error": f"{type(e).__name__}: {e}"}
                )
        # after every due run has started: asking is never what makes one late
        broken = {e["job"] for e in result["errors"]} | set(result["busy"])
        for name in names:
            if name in broken or name not in jobs:  # removed since the listing
                continue
            try:
                ask(name)
            except StateLockTimeout:
                result["busy"].append(name)
            except Exception as e:
                result["errors"].append(
                    {"job": name, "error": f"its check: {type(e).__name__}: {e}"}
                )
        if only is not None:
            return result
        looked = _lost_retries_looked(root)  # by each machine that ticks in this root
        last = looked.get(this_machine())
        if last is None or not 0 <= (now - last).total_seconds() < LOST_RETRY_LOOK_S:
            for name in names:
                if name in broken:
                    continue
                try:
                    end_lost_retries(name)
                except StateLockTimeout:
                    pass  # held by another writer: the next look
                except Exception as e:
                    result["errors"].append(
                        {"job": name, "error": f"its records: {type(e).__name__}: {e}"}
                    )
            # also when a job could not be looked at: a file that stays bad would have every
            # tick read every record
            looked[this_machine()] = now
        stamp = {
            "last_tick": iso(now),
            "lost_retries": {machine: iso(at) for machine, at in looked.items()},
            "errors": result["errors"],
            "elsewhere": result["elsewhere"],
        }
        write_atomic(heartbeat_path(root), json.dumps(stamp) + "\n")
        _trim(clock_log_path(root))
    return result


# -------------------------------------------------------------------------- the events


def events_waiting(name: str, *, root: str | os.PathLike[str] | None = None) -> int:
    """How many events wait for job ``name`` to be free."""
    return len(triggers.events_waiting(_state_of(state_store(root), name)))


def _check_attribute(value: str | None, what: str, *, spaces: bool = True) -> None:
    if value is None:
        return
    if not value.strip() or len(value) > MAX_EVENT_ATTRIBUTE or not value.isprintable():
        raise JobError(
            f"an event's {what} is one line of 1 to {MAX_EVENT_ATTRIBUTE} characters"
        )
    if not spaces and any(c.isspace() for c in value):
        raise JobError(f"an event's {what} has no spaces; got {value!r}")


def _hops_so_far() -> int:
    """How many events led to the run this is called in; 0 outside a run."""
    try:
        event = json.loads(Path(os.environ[EVENT_FILE_ENV]).read_text("utf-8"))
        return int(event["whenthenhops"])
    except (KeyError, OSError, ValueError, TypeError):
        return 0


def emit(
    type: str,
    *,
    id: str | None = None,
    source: str | None = None,
    subject: str | None = None,
    data: Any = None,
    at: datetime | None = None,
    root: str | os.PathLike[str] | None = None,
    now: datetime | None = None,
    spawn: Callable[..., None] | None = None,
) -> dict[str, Any]:
    """Say that something happened: every job that listens for it runs once, and this
    returns at once.

    The event is put in each job's state, then the jobs that are free are started
    (:func:`tick` with ``only``); the others' runs start at a later tick, oldest event
    first. An event is the same event when its ``source`` and ``id`` are, and sending it
    again is safe. ``at`` is when it happened: a job's grace counts from it.

    The task finds the event, its ``data`` included, as a JSON file (a CloudEvent) at
    :data:`EVENT_FILE_ENV`. It is written by whoever sent it.

    Returns the ``event`` without its data and, under ``jobs``, what became of it for each
    job that listens: ``started``, ``queued``, ``duplicate``, ``paused``, ``done``,
    ``missed`` (older than the job's grace), ``itself`` (a job is not run by its own
    event), or ``refused`` with why: send that one again. ``unreadable`` lists the jobs
    whose definition is damaged, when there are any: sending again does not help them.
    """
    now = now or utcnow()
    if not triggers.is_event_name(type):
        raise JobError(f"{type!r} cannot be an event type: {triggers.EVENT_NAME_RULE}")
    _check_attribute(id, "id", spaces=False)
    _check_attribute(source, "source", spaces=False)
    _check_attribute(subject, "subject")
    about_place = PLACE_EVENTS.match(type)
    if about_place and (
        data is not None
        or not subject
        or any(_says_position(text or "") for text in (id, source, subject))
    ):
        raise JobError(
            f"{type!r} says which place by its name, with --subject, and carries no --data "
            "and no position: where the place is stays with the device that knows"
        )
    try:  # a sender whose clock is ahead is not in the future
        happened = min(at or now, now).astimezone(timezone.utc)
    except OverflowError as e:
        raise JobError(f"that is not a time an event can have: {at}") from e
    hops = _hops_so_far() + 1
    if hops > MAX_EVENT_HOPS:
        raise JobError(
            f"{MAX_EVENT_HOPS} events already followed from one another, each sent by the run "
            "the last one started: the jobs answer each other, so this one is not sent"
        )
    event = {
        "specversion": "1.0",
        "type": type,
        "id": id or secrets.token_hex(8),
        "source": source or "whenthen",
        **({"subject": subject} if subject else {}),
        "time": iso(happened),
        "whenthenhops": hops,
        **({} if data is None else {"data": data}),
    }
    try:
        text = json.dumps(event, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
        size = len(text.encode("utf-8"))
    except (ValueError, TypeError, RecursionError) as e:  # NaN, half a character, a pit
        raise JobError(f"the data of an event cannot be written as JSON: {e}") from e
    if size > MAX_EVENT_BYTES:
        raise JobError(
            f"an event is at most {MAX_EVENT_BYTES} bytes: put what is larger in a file and name it"
        )
    key = f"{source} {event['id']}" if source else event["id"]
    jobs, state = jobs_store(root), state_store(root)

    def queue(name: str) -> dict[str, Any]:
        job = jobs[name]
        if job.get("paused"):
            return {
                "status": "paused",
                "detail": "the event was not kept: send it again",
            }
        _refuse_lost_count(name, root=root)
        before = _state_of(state, name)
        if _ended_for_good(job, before, now=now) or _ended(job, before, when=happened):
            return {"status": "done"}
        waiting = triggers.events_waiting(before)
        if (
            key in (before.get("last_key"), *(e["key"] for e in waiting))
            or _record_path(name, key, root).exists()
        ):
            return {"status": "duplicate"}
        count = job["policy"].get("count")
        if count and before.get("fired", 0) + len(waiting) >= count:
            return {
                "status": "refused",
                "detail": "the events that wait are the job's last runs, if none is missed",
            }
        if len(waiting) >= MAX_EVENTS_WAITING:
            return {
                "status": "refused",
                "detail": f"{len(waiting)} events wait for this job",
            }
        kept = event_path(name, key, root)
        kept.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(kept, text)
        state[name] = {
            **before,
            "events": [
                *_dicts(before.get("events")),
                {"key": key, "at": event["time"]},
            ],
        }
        return {"status": "queued"}

    found: list[dict[str, Any]] = []
    unreadable: list[dict[str, str]] = []
    for name in list(jobs):
        try:
            job = jobs[name]
        except KeyError:
            continue  # removed since the jobs were listed
        except (
            Exception
        ) as e:  # nobody can say what it listens for: `ls` says it is damaged
            unreadable.append({"job": name, "detail": f"{e.__class__.__name__}: {e}"})
            continue
        try:
            if not triggers.listens_for(job["trigger"], event) or not belongs_here(job):
                continue
        except Exception as e:
            unreadable.append({"job": name, "detail": f"{e.__class__.__name__}: {e}"})
            continue
        try:
            if os.environ.get(FIRE_ENV) and os.environ.get("WHENTHEN_JOB") == name:
                found.append({"job": name, "occurrence": key, "status": "itself"})
                continue
            with job_state_lock(name, root=root):
                said = queue(name)
        except KeyError as e:
            if name in jobs:  # damaged, not removed since the jobs were listed
                unreadable.append({"job": name, "detail": f"it has no {e}"})
            continue
        except Exception as e:  # one unreadable job must not stop the others
            said = {"status": "refused", "detail": f"{e.__class__.__name__}: {e}"}
        found.append({"job": name, "occurrence": key, **said})
    queued = [job for job in found if job["status"] == "queued"]
    if queued:
        ticked = tick(root=root, now=now, spawn=spawn, only={j["job"] for j in queued})
        started = {(f["job"], f["occurrence"]) for f in ticked["fired"]}
        missed = {(m["job"], m["occurrence"]) for m in ticked["missed"]}
        errors = {e["job"]: e["error"] for e in ticked["errors"]}
        for job in queued:
            if (job["job"], key) in started:
                job["status"] = "started"
            elif (job["job"], key) in missed:
                job["status"] = "missed"
                job["detail"] = "it happened longer ago than the job's --grace"
            elif job["job"] in errors:
                job["detail"] = f"tried again at the next tick: {errors[job['job']]}"
            else:
                job["detail"] = "it starts at a tick of the clock, once the job is free"
    return {
        "event": {k: v for k, v in event.items() if k != "data"},
        "jobs": found,
        **({"unreadable": unreadable} if unreadable else {}),
    }


def _trim(
    path: Path,
    *,
    limit: int = MAX_CLOCK_LOG_BYTES,
    keep: int = MAX_CLOCK_LOG_BYTES // 10,
) -> None:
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


_PLAIN_KEY = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
_OUR_KEY = re.compile(r"(manual-)?\d{8}T\d{6}Z(-[0-9a-f]{6})?")


def record_stem(occurrence: str) -> str:
    """The file name a run record gets for an occurrence key.

    Keys come from outside too (an event's id), so any non-empty text is a key and
    two keys that differ at all are different occurrences, on a file system that
    ignores case as well. A plain lower-case key is its own file name, a key whenthen
    made keeps its readable form, and anything else is named by its hash. The key
    itself is always in the record.

    >>> record_stem('20261203T060000Z'), record_stem('evt-42')
    ('20261203t060000z', 'evt-42')
    >>> record_stem('Order:17/a') == record_stem('order:17/a')
    False
    """
    if not occurrence:
        raise JobError("an occurrence key cannot be empty")
    if _PLAIN_KEY.fullmatch(occurrence):
        return occurrence
    if _OUR_KEY.fullmatch(occurrence):
        return occurrence.lower()
    return "k-" + hashlib.sha256(occurrence.encode("utf-8")).hexdigest()[:40]


def _record_path(name: str, occurrence: str, root) -> Path:
    return runs_dir(name, root) / f"{record_stem(occurrence)}.json"


def _write_record(
    name: str,
    occurrence: str,
    record: Mapping[str, Any],
    *,
    root,
    mtime: float | None = None,
) -> None:
    write_atomic(
        _record_path(name, occurrence, root),
        json.dumps(record, indent=2, sort_keys=True) + "\n",
        mtime=mtime,
    )


def event_path(name: str, occurrence: str, root) -> Path:
    """Where the event an occurrence is a run of is kept, beside its run record."""
    return _record_path(name, occurrence, root).with_suffix(".event")


#: What ``os.link`` answers on a file system that cannot make hard links.
_NO_HARD_LINKS = {
    code
    for name in ("EPERM", "ENOTSUP", "EOPNOTSUPP", "EXDEV", "ENOSYS", "EMLINK")
    if (code := getattr(errno, name, None))
}


def _claim(name: str, occurrence: str, record: Mapping[str, Any], *, root) -> bool:
    """Create the run record, failing if it exists: the dedupe by occurrence key."""
    path = _record_path(name, occurrence, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(record, indent=2, sort_keys=True) + "\n"
    # Written whole under another name, then linked into place: a crash or a full disk
    # leaves a stray temp file, never an empty record that would answer "duplicate".
    temp = path.with_name(f".claim.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    try:
        with open(temp, "x", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(temp, 0o600)
        try:
            os.link(temp, path)
        except FileExistsError:
            return False
        except OSError as e:
            if e.errno not in _NO_HARD_LINKS:
                raise  # a full disk or a failing one is not "no links here"
            try:  # a file system without hard links: the plain exclusive create
                with open(path, "x", encoding="utf-8") as f:
                    f.write(text)
            except FileExistsError:
                return False
            except BaseException:
                try:
                    os.unlink(
                        path
                    )  # never leave an empty record: it answers "duplicate"
                except OSError:
                    pass
                raise
            os.chmod(path, 0o600)
        return True
    finally:
        try:
            os.unlink(temp)
        except OSError:
            pass


#: Record keys that belong to the occurrence, not to one attempt: a retry's record keeps these
#: and starts every other key afresh, so a key added for a new kind of attempt never carries over.
#: A first record is these plus :func:`_attempt_part` (a test holds the two in step).
_OCCURRENCE_KEYS = frozenset(
    {"job", "occurrence", "source", "started_at", "scheduled_for", "coalesced", "late_s",
     "log", "attempts"}
)  # fmt: skip


def _attempt_part(job: Mapping[str, Any]) -> dict[str, Any]:
    """The keys of a run record that each attempt of an occurrence writes afresh."""
    return {
        "status": "started",
        "machine": this_machine(),  # stable: the host name follows the network (#94)
        "pid": os.getpid(),
        "task": describe_task(job["task"]),
        "argv": job["task"]["argv"],
        "defined_at": job.get("created_at"),  # which definition ran (of_definition)
    }


def tail(path: Path, *, limit: int = 4096, since: int = 0) -> str:
    """The last non-empty line of a log written after byte ``since``, read from its tail only."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(since if since <= size else 0, size - limit))
            lines = f.read().decode("utf-8", "replace").strip().splitlines()
    except OSError:
        return ""
    return lines[-1].strip()[:300] if lines else ""


def _stop_previous(name: str, *, root) -> None:
    """Ask the run of ``name`` that is going on to end (SIGTERM: it stops its task and says so).

    Only while someone holds the job's lock: a ``started`` record left by a run that died
    (a reboot, a kill) names a pid that may by now be any process of the user's.
    """
    with file_lock(lock_path(root, f"job.{name}")) as free:
        if free:
            return
    previous = running(name, root=root, not_pid=os.getpid())
    if previous:
        try:
            os.kill(previous["pid"], signal.SIGTERM)
        except OSError:
            pass


def _log_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _log_end(path: Path, limit: int, *, since: int = 0) -> str:
    """The last ``limit`` bytes of a log written after byte ``since``, as text (empty when it cannot be read)."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(since if since <= size else 0, size - limit))
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


class _Stopped(BaseException):
    """whenthen itself was told to stop (SIGTERM) while a task ran."""


@contextlib.contextmanager
def _stoppable():
    """For the block, turn SIGTERM into :class:`_Stopped`, so a run can end its task and say so.

    Only the main thread can take signals; elsewhere the block runs unchanged.
    """
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def stop(signum, frame):
        raise _Stopped(signum)

    previous = signal.signal(signal.SIGTERM, stop)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def run_command(
    task: Mapping[str, Any],
    env: Mapping[str, str],
    log_path: Path,
    timeout_s: float | None,
    *,
    max_log_bytes: int | None = None,
    leave_nothing: bool = False,
) -> tuple[str, int | None, str]:
    """Run the task; return ``(status, exit_code, detail)``. Output goes to the log.

    ``max_log_bytes`` empties the log (but for its end) each time it passes that size, for
    output nobody keeps. ``leave_nothing`` also stops what the task left running when it ended.
    """
    cwd = task.get("cwd") or env.get("HOME")
    if cwd and not os.path.isdir(cwd):
        return "error", None, f"the folder the job runs in does not exist: {cwd}"
    # the second handle cuts the log short: opened now, since the task may take the file away
    with open(log_path, "ab") as log, open(log_path, "r+b", buffering=0) as cut:
        os.chmod(log_path, 0o600)
        process = None
        # a log kept short is written here, from a pipe: cut under a task that writes to it,
        # it could lose the task's last words (#152)
        piped = max_log_bytes is not None

        def last_words() -> None:
            if process is not None and process.stdout is not None:
                with contextlib.suppress(OSError):
                    _copy_said(process.stdout, log, 0)

        def stop() -> None:
            if piped:
                _stop(process, meanwhile=last_words)
            else:
                _stop(process)

        try:
            try:
                try:
                    # a stop that came inside would leave a task that nobody knows of
                    with _undisturbed():
                        process = subprocess.Popen(
                            task["argv"], cwd=cwd, env=dict(env),
                            stdin=subprocess.DEVNULL, stderr=subprocess.STDOUT,
                            stdout=subprocess.PIPE if piped else log,
                            start_new_session=True,
                        )  # fmt: skip
                except OSError as e:
                    return (
                        "error",
                        127,
                        f"could not start {task['argv'][0]}: {e.strerror or e}",
                    )
                code = (
                    process.wait(timeout=timeout_s)
                    if not piped
                    else _wait_emptying(
                        process,
                        cut,
                        timeout_s,
                        max_bytes=max_log_bytes,
                        copy=functools.partial(_copy_said, process.stdout, log),
                    )  # fmt: skip
                )
                if leave_nothing and not _group_gone(process.pid):
                    stop()
            except subprocess.TimeoutExpired:
                stop()
                return (
                    "timeout",
                    None,
                    f"stopped after {triggers.format_duration(timeout_s)}",
                )
            except (KeyboardInterrupt, _Stopped):
                if process is None:
                    raise
                stop()
                return (
                    "interrupted",
                    None,
                    "whenthen was told to stop while the task ran, and stopped the task",
                )
        except BaseException:
            # whatever went wrong here (a stop that came between two lines above, too), the
            # task is not left behind; one that is gone already is left alone
            if process is not None:
                stop()
            raise
        finally:
            if process is not None and process.stdout is not None:
                last_words()
                process.stdout.close()
    return ("ok" if code == 0 else "failed"), code, ""


def _keep_end(log: Any, kept: int, *, tries: int = 20) -> None:
    """Cut ``log`` (open to read and write, not to append), which a process is appending
    to, down to its last ``kept`` bytes (at most half of it).

    The end is copied to the front first and the rest cut after, and only once nothing was
    added meanwhile: cut first, and a line written before the copy would stand ahead of it,
    so that the last words of a process that then ended were no longer the last. One that
    never stops writing is cut after ``tries`` all the same.
    """
    fd = log.fileno()
    for _ in range(tries):
        size = os.fstat(fd).st_size
        end = os.pread(fd, kept, max(0, size - kept))
        os.pwrite(fd, end, 0)
        if os.fstat(fd).st_size == size:
            break
    os.ftruncate(fd, len(end))


def _wait_emptying(
    process: subprocess.Popen,
    log: Any,
    timeout_s: float | None,
    *,
    max_bytes: int,
    copy: Callable[[float], None] | None = None,
) -> int:
    """Wait for ``process``, emptying ``log`` (as :func:`_keep_end`) whenever it is too long, but
    for its end: the process may have said its last words and ended since it was looked at.

    ``copy(wait)`` puts in the log what the process said since, waiting that long for
    something to come: nobody else then writes to it, and no line is lost to a cut."""
    deadline = None if timeout_s is None else time.monotonic() + timeout_s
    while True:
        try:
            code = process.wait(timeout=LOG_LOOK_S if copy is None else 0)
        except subprocess.TimeoutExpired:
            code = None
        if copy is not None:  # after that look: all that an ended process said is there
            copy(LOG_LOOK_S if code is None else 0)
        if code is not None:
            return code
        if os.fstat(log.fileno()).st_size > max_bytes:
            _keep_end(log, min(LOG_KEPT_BYTES, max_bytes // 2))
        if deadline is not None and time.monotonic() >= deadline:
            raise subprocess.TimeoutExpired(process.args, timeout_s)


def _copy_said(pipe: Any, log: Any, wait: float) -> None:
    """Append to ``log`` what is in ``pipe``, waiting at most ``wait`` seconds for something
    to come; at most what a pipe can hold, since what a task left running may never stop."""
    os.set_blocking(pipe.fileno(), False)
    with (
        selectors.DefaultSelector() as ready
    ):  # not `select`: a process may hold over 1024 files
        ready.register(pipe, selectors.EVENT_READ)
        ready.select(wait)
    came = 0
    for _ in range(MAX_PIPE_BYTES // _PIPE_READ):
        try:
            said = os.read(pipe.fileno(), _PIPE_READ)
        except BlockingIOError:
            break
        if not said:  # closed, though the task may go on
            time.sleep(wait)
            return
        log.write(said)
        log.flush()
        came += len(said)
    if 0 < came < _PIPE_READ // 4 and wait:
        # a look for each small write would keep a processor busy; longer than this, and one
        # that writes much would wait for us
        time.sleep(min(wait, 0.001))


def _group_gone(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except (
        ProcessLookupError,
        PermissionError,
    ):  # nobody left (or only what is not ours)
        return True
    return False


@contextlib.contextmanager
def _undisturbed():
    """Hold back SIGTERM and Ctrl-C for the block; the first that came is acted on after it.

    By taking their handlers' place, not by blocking them: a signal blocked in this thread
    is delivered to another, and Python runs its handler here all the same.
    """
    if threading.current_thread() is not threading.main_thread():
        yield  # no signal is handled in this thread
        return
    came: list[int] = []
    handlers = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    # only a function would interrupt the block (None: a handler not set from Python)
    handlers = {s: handler for s, handler in handlers.items() if callable(handler)}
    try:
        for number in handlers:
            signal.signal(number, lambda signum, frame: came.append(signum))
        yield
    finally:
        for number, handler in handlers.items():
            signal.signal(number, handler)
    if came:
        signal.raise_signal(came[0])


def _stop(
    process: subprocess.Popen,
    *,
    patience_s: float = 5.0,
    meanwhile: Callable[[], None] | None = None,
) -> None:
    """Stop a run and everything it started: ask, wait a little, then insist.

    A second request to stop, while this waits, is held back until the task is gone: acted
    on at once, it would leave a task that ignores the first request running for good.

    The task is the leader of its own process group. The group is asked to stop;
    whatever is left of it after ``patience_s`` (a child that ignores the request,
    even when the task itself has gone) is killed. ``meanwhile`` is called as it waits: a
    task whose output goes to a pipe cannot end while nobody reads what it says.
    """
    with _undisturbed():
        _stop_group(process, patience_s=patience_s, meanwhile=meanwhile)


def _stop_group(
    process: subprocess.Popen,
    *,
    patience_s: float,
    meanwhile: Callable[[], None] | None,
) -> None:
    pgid = process.pid
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pgid, signal.SIGTERM)
    deadline = time.monotonic() + patience_s
    while time.monotonic() < deadline:
        if meanwhile is not None:
            meanwhile()
        process.poll()  # reap the task, so that a group of one counts as gone
        if process.returncode is not None and _group_gone(pgid):
            return
        time.sleep(0.05)
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pgid, signal.SIGKILL)
    process.wait()


def _script_changed(task: Mapping[str, Any]) -> str | None:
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


def _jitter(job: Mapping[str, Any], key: str) -> float:
    """A wait in ``[0, jitter_s)`` that depends only on the job and the occurrence.

    Many machines (or jobs) given the same ``jitter_s`` start at different seconds, and
    the same occurrence always waits the same time, so a replay or a retry is predictable.
    """
    spread = job["policy"].get("jitter_s") or 0
    if not spread:
        return 0.0
    digest = hashlib.sha256(
        f"{socket.gethostname()}|{job['name']}|{key}".encode()
    ).digest()
    return spread * int.from_bytes(digest[:8], "big") / 2**64


def _read_record(path: Path) -> dict[str, Any] | None:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    return found if isinstance(found, dict) else None


def _retry_after(
    policy: Mapping[str, Any], status: str, code: int | None, attempt: int
) -> tuple[float | None, str]:
    """Seconds to wait before the next attempt, or ``None`` when there is none, and why not."""
    if (
        status not in FAILED_STATUSES
        or status == "interrupted"
        or not policy.get("retry")
    ):
        return None, ""
    if code in (policy.get("no_retry_on") or ()):
        return None, f"exit code {code} means a retry will not help (the job says so)"
    only = policy.get("retry_on") or ()
    if only and code not in only:
        said = (
            f"exit code {code}"
            if code is not None
            else "a run stopped by its timeout"
            if status == "timeout"
            else f"a run with no exit code ({status})"
        )
        return (
            None,
            f"{said} is not one this job retries (it retries only {_codes(only)})",
        )
    if attempt > policy["retry"]:
        return None, f"gave up after {attempt} attempts"
    return policy.get("retry_after_s") or DFLT_RETRY_AFTER_S, ""


def _codes(codes) -> str:
    """``[2, 75]`` as ``exit 2 or 75``."""
    return "exit " + " or ".join(str(c) for c in codes)


def _retry_ended(name: str, pending: Mapping[str, Any], *, root) -> bool:
    """Whether a pending retry can no longer run: its record no longer says ``retrying`` and no run of it is going on."""
    record = _read_record(_record_path(name, pending["key"], root)) or {}
    return record.get("status") != "retrying" and not _in_flight(record, root=root)


def _retry_owed(name: str, state: Any, *, root) -> bool:
    """Whether ``state`` holds a retry that can still run."""
    pending = state.get("retry") if isinstance(state, dict) else None
    return _is_retry(pending) and not _retry_ended(name, pending, root=root)


def _brought_back(
    job: Mapping[str, Any], pending: Mapping[str, Any], now: datetime
) -> dict[str, Any] | None:
    """The retry with its delay counted from ``now``, when it is further ahead than that
    delay: it was stored while the clock was ahead, and would wait for that date (#150).
    ``None`` for any other, one that a small correction of the clock put ahead included.

    A clock that is behind for a while looks the same: that retry may then run before its
    delay is over, once the clock is right. Early is the lesser mistake."""
    delay = (job.get("policy") or {}).get("retry_after_s")
    if not isinstance(delay, (int, float)) or isinstance(delay, bool) or delay <= 0:
        delay = DFLT_RETRY_AFTER_S
    ahead = (triggers.instant(pending["at"]) - now).total_seconds()
    if ahead <= delay + UNSTARTED_SECONDS:
        return None
    return {**pending, "at": iso(now + timedelta(seconds=delay))}


def _has_the_job(name: str, record: Mapping[str, Any], *, root) -> bool:
    """Whether the run of ``record``, which is going on, holds the job's lock: it is held,
    and no other run is going on. That run will not find the job busy any more."""
    return (
        lock_held(lock_path(root, f"job.{name}"))
        and running(name, root=root, not_pid=record.get("pid")) is None
    )


def _lost_retries_looked(root) -> dict[str, datetime]:
    """When each machine last looked at every job's records for a lost retry (#152)."""
    stamp = (_read_record(heartbeat_path(root)) or {}).get("lost_retries")
    looked = {}
    for machine, at in (stamp if isinstance(stamp, dict) else {}).items():
        with contextlib.suppress(*_DAMAGED):
            found = triggers.instant(at)
            iso(found)  # it is written again: a time that cannot be is left out here
            looked[machine] = found
    return looked


def still_waits(name: str, *, root: str | os.PathLike[str] | None = None) -> bool:
    """Whether the tick would still start something of a job whose definition or state is
    damaged: a retry, or a claimed run that never came up. Not of one with a check, which
    :func:`tick` leaves alone (#149)."""
    try:
        job = jobs_store(root)[name]
        if (
            job.get("paused")
            or not belongs_here(job)
            or triggers.has_check(job["trigger"])
        ):
            return False
        now_state = state_store(root).get(name)
        if _retry_owed(name, now_state, root=root):
            return _respawns(now_state["retry"]) < MAX_RESPAWNS
        return (
            _respawns(now_state) < MAX_RESPAWNS
            and unstarted(job, root=root) is not None
        )
    except (OSError, *_DAMAGED):  # one that cannot be opened included
        return False


def _retry_waiting(name: str, pending: Mapping[str, Any], *, root) -> bool:
    """Whether a retry's record still says ``retrying``: no attempt of it is running or ran."""
    record = _read_record(_record_path(name, pending["key"], root)) or {}
    return record.get("status") == "retrying"


def _give_up_retry(name: str, pending: Mapping[str, Any], *, root) -> bool:
    """End a retry that was started :data:`MAX_RESPAWNS` times more and never ran.

    Holding the occurrence's run lock, so no attempt of it ends between the read of its
    record and the write (#123): while one runs, nothing is given up.
    """
    path = run_lock_path(root, name, pending["key"])
    with file_lock(path) as free:
        if not free:  # an attempt of this occurrence is running after all
            return False
        try:
            _end_given_up_retry(name, pending, root=root)
        finally:
            path.unlink(missing_ok=True)
    return True


def _would_be_replaced(
    job: Mapping[str, Any], state: Mapping[str, Any], *, now: datetime
) -> bool:
    """Whether a run started now is stopped by the next tick, for an occurrence that is due
    already: under ``replace`` that one starts first. Not where each occurrence counts: a
    retry that waited for the last one missed would never be made. Nor for a trigger that
    cannot be read here: that is no reason to keep back a retry."""
    policy = job["policy"]
    if (
        policy.get("overlap") != "replace"
        or policy.get("catch_up") == "all"
        or not _known_recurring(job["trigger"])
    ):
        return False
    try:
        if _ended(job, state) or _ended_for_good(job, state, now=now):
            return False
        found = triggers.due(
            job["trigger"],
            state=state,
            since=_since(job),
            now=now,
            until=policy.get("until"),
        )
    except _DAMAGED:
        return False
    grace = policy.get("misfire_grace_s")
    return found is not None and not (
        grace is not None
        and found.scheduled_for
        and (now - found.scheduled_for).total_seconds() > grace  # it will not run
    )


def _known_recurring(trigger: Mapping[str, Any]) -> bool:
    """Whether ``trigger`` is of a kind this version knows and that recurs; an unknown kind
    (a shared root, a newer version) is not an error here, so a retry due still starts (#136).

    >>> _known_recurring({"kind": "every"}), _known_recurring({"kind": "from-the-future"})
    (True, False)
    """
    try:
        return triggers.kind_of(trigger).recurring
    except triggers.TriggerError:
        return False


def _each_counts(job: Mapping[str, Any]) -> bool:
    """Whether each of a job's occurrences is to be run, so that one whose run never came
    up is given up with a record before the next is claimed: a recurring job that catches
    up on all, or one that events are queued for."""
    if job["policy"].get("catch_up") == "all" and _known_recurring(job["trigger"]):
        return True
    return _queues(job)


def _happens_once(job: Mapping[str, Any]) -> bool:
    """Whether an occurrence of the job is not followed by another by itself (a one-off, a
    condition): nothing would ever be claimed over one whose run never came up."""
    kind = triggers.KINDS.get(job["trigger"].get("kind"))
    return kind is not None and not kind.recurring


def _queues(job: Mapping[str, Any]) -> bool:
    """Whether occurrences are put in the job's state from outside, each to be run."""
    kind = triggers.KINDS.get(job["trigger"].get("kind"))
    return kind is not None and kind.queued


def _give_up_claim(
    job: Mapping[str, Any], lost: Mapping[str, Any], before: Any, *, root, now: datetime
) -> bool | None:
    """Record a claimed occurrence that was started :data:`MAX_RESPAWNS` times more and never
    came up (status ``error``), so a ``catch_up="all"`` job's next claim does not drop it
    without a trace (#134). An ``error``, not ``missed``: a job whose start is broken never
    runs, and that is a failure its alerts and its health must see (#136).

    Holding the occurrence's run lock, so a run of it that came up after all writes its
    own record: ``None`` while one holds that lock, ``False`` once its record exists,
    ``True`` when given up.
    """
    name, key = job["name"], lost["occurrence"]
    path = run_lock_path(root, name, key)
    with file_lock(path) as free:
        if not free:  # a run of this occurrence is going on after all
            return None
        try:
            if _record_path(name, key, root).exists():
                return False
            starts = _respawns(before) + 1
            scheduled = (
                before.get("last_occurrence") if isinstance(before, dict) else None
            )
            _write_record(name, key, {
                "job": name, "occurrence": key, "status": "error", "source": "tick",
                "scheduled_for": scheduled,
                # never started: the tick that gives it up dates it, for a count that starts
                # at the job's definition (failures_in_a_row, alerts.health); not its claim
                # time, which can be unreadable or ahead of the clock (#138, #132)
                "ended_at": iso(now), "defined_at": job.get("created_at"),
                "detail": f"claimed and started {starts} times, and its run never came up: given up "
                "(read the end of the clock log)",
            }, root=root)  # fmt: skip
        finally:
            path.unlink(missing_ok=True)
    _prune(name, keep=DFLT_KEEP_RUNS, root=root)
    return True


def _end_given_up_retry(name: str, pending: Mapping[str, Any], *, root) -> None:
    record = _read_record(_record_path(name, pending["key"], root))
    if record and record.get("status") == "retrying":
        starts = _respawns(pending) + 1
        detail = (
            f"its retry was started {starts} times and never ran (the job's lock stayed taken, "
            "by a run that would not stop or by something that is not a run, or the run never "
            "came up): given up"
        )
        _write_record(
            name, pending["key"], _superseded(record, detail=detail), root=root
        )
    _drop_own_retry(name, pending["key"], root=root)


def _set_retry(name: str, pending: Mapping[str, Any] | None, *, root) -> None:
    """Remember (or forget) the retry the tick must start for ``name``."""
    with job_state_lock(name, root=root):
        states = state_store(root)
        current = _state_of(states, name)
        if pending is None:
            if "retry" not in current:
                return
            current.pop("retry")
        else:
            _refuse_lost_count(name, root=root)
            current["retry"] = dict(pending)
        states[name] = current


def _drop_own_retry(name: str, key: str, *, root) -> None:
    """Forget ``name``'s pending retry when it is ``key``'s: a run that ends leaves another
    occurrence's retry alone (#121), or that occurrence's record says ``retrying`` for good."""
    with job_state_lock(name, root=root):  # the read and the write as one (#123)
        pending = _state_of(state_store(root), name).get("retry")
        if isinstance(pending, dict) and pending.get("key") == key:
            _set_retry(name, None, root=root)


def _still_defined(name: str, job: Mapping[str, Any], *, root) -> bool:
    """Whether ``job`` is still what is stored under ``name`` (a pause changes nothing here)."""
    stored = jobs_store(root).get(name)
    return isinstance(stored, dict) and {**stored, "paused": None} == {
        **job,
        "paused": None,
    }


def _replace_retry(name: str, pending: Mapping[str, Any], *, root) -> None:
    """Make ``pending`` the job's one retry; another occurrence's retry it replaces ends.

    A job holds one retry at a time. The one it replaces will never run, so its record,
    still ``retrying``, is ended first (as a newer occurrence ends it): otherwise nothing
    would ever start it or end it (#121).
    """
    with job_state_lock(name, root=root):  # the read and the write as one (#123)
        before = _state_of(state_store(root), name).get("retry")
        other = before.get("key") if isinstance(before, dict) else None
        # the state first, then the other's record: a busy retry of `other` writes
        # `retrying` back and then reads the state, so either this read sees `retrying`
        # and ends it, or that read sees its retry gone and ends it itself
        _set_retry(name, pending, root=root)
        if isinstance(other, str) and other != pending["key"]:
            record = _read_record(_record_path(name, other, root))
            if record and record.get("status") == "retrying":
                ended = _superseded(record, detail=_REPLACED)
                _write_record(name, other, ended, root=root)


def _supersede_retries(name: str, *, but: str, root) -> None:
    """A new occurrence ends the retries of an older one: its record says so, as failed.

    Every kept record is looked at, not only the newest few: a ``retrying`` record older
    than them would otherwise stay ``retrying`` with nothing left to run it (#130). Each
    keeps its time, so an old occurrence does not show as the newest run. The records are
    read and ended under the job's state lock, which a retry holds while it turns its
    ``retrying`` record into ``started``: a retry that starts now is seen as started, or
    finds its record ended and does not run (#142).
    """
    with job_state_lock(name, root=root):  # the read and the write as one (#123)
        states = state_store(root)
        retry = _state_of(states, name).get("retry")
        if isinstance(retry, dict) and retry.get("key") not in (None, but):
            _set_retry(name, None, root=root)
        elif "retry" in _state_of(states, name) and not isinstance(retry, dict):
            _set_retry(name, None, root=root)  # a retry that is not one cannot run
        with contextlib.suppress(RecursionError):  # one nested too deep to write back
            _end_retrying(name, but=but, detail=_NEWER, root=root)


def _end_retrying(name: str, *, but: str | None, detail: str, root) -> None:
    """End every record that says ``retrying``, except ``but``'s, each keeping its time.
    For a caller that holds the job's state lock. One that cannot be written back keeps
    none of the others from ending; its error is raised once they have."""
    failed = None
    for record in iter_runs(name, root=root):
        if record.get("status") == "retrying" and record.get("occurrence") != but:
            try:
                when = _record_path(name, record["occurrence"], root).stat().st_mtime
            except FileNotFoundError:
                continue  # pruned since it was read: writing it would bring it back as new
            except OSError:
                when = None  # it is there but cannot be dated: end it all the same, dated now
            try:
                _write_record(
                    name,
                    record["occurrence"],
                    _superseded(record, detail=detail),
                    root=root,
                    mtime=when,
                )
            except (OSError, *_DAMAGED) as e:
                if failed is None or isinstance(failed, RecursionError):
                    failed = e
    if failed:
        raise failed


_NEWER = "a newer occurrence started before this one's retry ran"
_LOST_RETRY = "nothing was left to start its retry (the job was paused, replaced or added again, or a run was killed, at that moment): not run"
_MISSED_PAUSED = "its retry came due while the job was paused: not run"
_REDEFINED = "the job was replaced or removed while this ran: not retried"
_REDEFINED_SINCE = "the job was replaced before this one's retry ran"
_REMOVED = "the job was removed before this one's retry ran"
_REPLACED = "another occurrence's retry replaced this one's before it ran (a job holds one retry)"


def _end_retry_record(name: str, pending: Any, detail: str, *, root) -> None:
    """End the ``retrying`` record of a retry that will not run, saying why in ``detail``."""
    key = pending.get("key") if isinstance(pending, dict) else None
    record = _read_record(_record_path(name, key, root)) if _is_key(key) else None
    if record and record.get("status") == "retrying":
        _write_record(name, key, _superseded(record, detail=detail), root=root)


def _say_retry_at(name: str, pending: Mapping[str, Any], *, root) -> None:
    """Put the time a waiting retry now has in its record, which keeps its own time."""
    path = _record_path(name, pending["key"], root)
    record = _read_record(path)
    if record and record.get("status") == "retrying":
        record["retry_at"] = pending["at"]
        _write_record(
            name, pending["key"], record, root=root, mtime=path.stat().st_mtime
        )


def _superseded(record: Mapping[str, Any], *, detail: str = _NEWER) -> dict[str, Any]:
    """A ``retrying`` record whose retry will not run: its last attempt's status when that
    is a failure (:data:`FAILED_STATUSES`), else ``failed`` (a record that was waiting for a
    retry failed, whatever an older entry says), and why."""
    tried = record.get("attempts")
    tried = tried[-1] if isinstance(tried, list) and tried else {}
    last = tried.get("status") if isinstance(tried, dict) else None
    return {
        **record,
        "status": last if last in FAILED_STATUSES else "failed",
        "detail": detail,
    }


def run_lock_path(root: str | os.PathLike[str] | None, name: str, key: str) -> Path:
    """The lock one run (a job's occurrence) holds from before its record is written until it ends.

    It is the proof that the run behind a ``started`` record is alive: a pid can be reused
    after a reboot, and the job's own lock is held by one run at a time (not by overlapping
    ``--overlap allow`` runs).
    """
    digest = hashlib.sha1(key.encode()).hexdigest()[:16]
    return lock_path(root, f"run.{name}.{digest}")


def fire(
    name: str,
    *,
    occurrence: str | None = None,
    scheduled_for: str | None = None,
    source: str = "manual",
    coalesced: bool = False,
    attempt: int = 1,
    defined_at: str | None = None,
    root: str | os.PathLike[str] | None = None,
    now: datetime | None = None,
    keep_runs: int = DFLT_KEEP_RUNS,
) -> dict[str, Any]:
    """Run job ``name`` once, for one occurrence, and return the run record (see :func:`_fire`).

    The run holds its own lock for as long as it lasts, so that a ``started`` record
    can be told from one a dead run left.
    """
    started = now or utcnow()
    key = occurrence or f"manual-{triggers.key_of(started)}-{secrets.token_hex(3)}"
    path = run_lock_path(root, name, key)
    with file_lock(path) as mine:
        if not mine:  # the same occurrence is being run right now
            return {
                "job": name,
                "occurrence": key,
                "status": "duplicate",
                "detail": "this occurrence is being run",
            }
        try:
            return _fire(
                name, occurrence=key, scheduled_for=scheduled_for, source=source,
                coalesced=coalesced, attempt=attempt, defined_at=defined_at, root=root,
                now=started, keep_runs=keep_runs,
            )  # fmt: skip
        finally:
            path.unlink(missing_ok=True)


def _fire(
    name: str,
    *,
    occurrence: str | None = None,
    scheduled_for: str | None = None,
    source: str = "manual",
    coalesced: bool = False,
    attempt: int = 1,
    defined_at: str | None = None,
    root: str | os.PathLike[str] | None = None,
    now: datetime | None = None,
    keep_runs: int = DFLT_KEEP_RUNS,
) -> dict[str, Any]:
    """Run job ``name`` once, for one occurrence, and return the run record.

    ``attempt`` above 1 is the tick starting a retry of an occurrence whose run record
    says ``retrying``; it is the only way a key already recorded runs again.
    ``defined_at`` is the definition the tick claimed the occurrence for (its
    ``created_at``): a first attempt does not run another one's task (``status: replaced``,
    nothing recorded).

    ``occurrence`` is the key that makes the run happen at most once: the tick passes
    the scheduled instant, an event source passes the event's id (any non-empty
    text), and a run asked for by hand gets a key of its own. A second ``fire`` with
    a key already recorded does nothing and says so (``status: duplicate``). A key is
    remembered for as long as its run record is kept: the latest ``keep_runs`` runs of
    the job.
    """
    defined = get_job(name, root=root)
    job = {
        **defined,
        "task": agents.current(defined["task"]),
    }  # today's safe flags, for jobs added earlier
    started = now or utcnow()
    began = time.monotonic()
    key = occurrence or f"manual-{triggers.key_of(started)}-{secrets.token_hex(3)}"
    if job.get("paused") and source != "manual":
        # Not recorded: the key is not used up, so the same event can be sent again after a resume.
        return {
            "job": name,
            "occurrence": key,
            "status": "paused",
            "recorded": False,
            "detail": "the job is paused: nothing was run",
        }
    if attempt == 1 and defined_at not in (None, job.get("created_at")):
        # no record (it would keep a one-off added again for that instant from running), but
        # a word where the tick's runs say theirs: the clock's log
        print(
            f"whenthen: {name}: the run due {scheduled_for or key} was not made: the job was "
            "replaced, or added again, before it started",
            file=sys.stderr,
        )
        return {
            "job": name,
            "occurrence": key,
            "status": "replaced",
            "recorded": False,
            "detail": "the job was replaced before this occurrence started: nothing was run",
        }
    record_path = _record_path(name, key, root)
    log_path = record_path.with_suffix(".log")
    record: dict[str, Any] = {
        "job": name,
        "occurrence": key,
        "source": source,
        "started_at": iso(started),
        "scheduled_for": scheduled_for,
        "coalesced": coalesced,
        "log": str(log_path),
        **_attempt_part(job),
    }
    if scheduled_for:
        record["late_s"] = round(
            (started - triggers.instant(scheduled_for)).total_seconds()
        )
    if attempt > 1:
        try:
            # the read and the write as one: a newer occurrence ends `retrying` records
            # under this lock, and must not end one whose retry has just started (#142)
            with job_state_lock(name, root=root):
                previous = _read_record(record_path)
                tried = (previous or {}).get("attempts")
                if (
                    not previous
                    or previous.get("status") != "retrying"
                    # a second start of an attempt that ran (its claim lapsed meanwhile)
                    or (isinstance(tried, list) and len(tried) >= attempt)
                ):
                    return {
                        "job": name,
                        "occurrence": key,
                        "status": "duplicate",
                        "detail": "this occurrence has no retry waiting",
                    }
                if previous.get("defined_at") not in (None, job.get("created_at")):
                    ended = _superseded(previous, detail=_REDEFINED_SINCE)
                    _write_record(name, key, ended, root=root)
                    return ended
                record = {
                    # what the last attempt alone said does not carry over to this one: a
                    # retry that is killed or refused must not show the earlier attempt's
                    # outcome as its own
                    **{k: v for k, v in previous.items() if k in _OCCURRENCE_KEYS},
                    **_attempt_part(job),
                }
                _write_record(name, key, record, root=root)
        except StateLockTimeout as e:
            # nothing was written: the record still says `retrying`, and the tick starts it
            # again once its claim lapses
            return {
                "job": name,
                "occurrence": key,
                "status": "busy",
                "recorded": True,
                "detail": f"{e}: the retry waits for a later tick",
            }
    elif not _claim(name, key, record, root=root):
        return {
            "job": name,
            "occurrence": key,
            "status": "duplicate",
            "detail": "this occurrence already has a run record",
        }

    def finish(status: str, **more: Any) -> dict[str, Any]:
        record.update(status=status, **more)
        tried = record.get("attempts")
        if attempt > 1 and isinstance(tried, list):
            if not any(
                isinstance(t, dict) and t.get("attempt") == attempt for t in tried
            ):
                # a retry that ends before it ran (refused, script changed, an exception):
                # its own entry, so the record does not show one attempt next to its error
                record["attempts"] = [
                    *tried,
                    {"attempt": attempt, "status": status, "started_at": iso(started),
                     "ended_at": iso(started + timedelta(seconds=time.monotonic() - began))},
                ]  # fmt: skip
        _write_record(name, key, record, root=root)
        return record

    ran = False  # the command ran: a later stop or exception happened after it ended
    stored_retry: str | None = None  # the next attempt's time, once stored in the state
    late: dict[str, Any] = {}  # what the run said, kept by a stop or exception after it

    def ran_fields() -> dict[str, Any]:
        """The fields the normal finish records of a run that ended, for a late finish."""
        out = dict(late)
        # the log's tail may be what failed (or was stopped): the record is finished
        # without it then
        with contextlib.suppress(Exception, _Stopped):
            out["last_line"] = tail(log_path, since=before)
        return out

    def next_retry_stored() -> bool:
        """Whether the state holds this run's next attempt (a state that cannot be read
        reads as empty, so as not: a ``retrying`` record nothing starts is the worse mistake)."""
        pending = _state_of(state_store(root), name).get("retry")
        return (
            isinstance(pending, dict)
            and pending.get("key") == key
            and pending.get("attempt") == attempt + 1
            and stored_retry is not None  # its time may have been moved (_brought_back)
        )

    def finish_superseded(detail: str) -> dict[str, Any]:
        """End a ``retrying`` record whose stored retry was taken away before it ran."""
        gone = "its retry was taken away before it ran (a newer occurrence, or another's retry)"
        record.update(_superseded(record, detail=f"{detail}; {gone}"))
        record.pop("retry_at", None)
        _write_record(name, key, record, root=root)
        return record

    def drop_own_retry_quietly() -> None:
        """Forget this key's retry after its record is final: a lock that stays taken or a
        state that cannot be written (a full disk) leaves only a stale claim, which the
        tick drops itself once the record no longer says ``retrying``."""
        with contextlib.suppress(StateLockTimeout, OSError, ValueError):
            _drop_own_retry(name, key, root=root)

    try:
        if attempt == 1:
            # inside the try: a failure is recorded
            _supersede_retries(name, but=key, root=root)
        replacing = job["policy"].get("overlap") == "replace"
        if replacing:
            _stop_previous(name, root=root)
        with (
            _stoppable(),
            file_lock(
                lock_path(root, f"job.{name}"),
                wait=REPLACE_WAIT_S if replacing else PROBE_GRACE_S,
            ) as free,
        ):
            if not free and job["policy"].get("overlap", "skip") != "allow":
                if not triggers.kind_of(job["trigger"]).recurring:
                    # A one-off or an event is not skipped because the job was busy. A first
                    # attempt gives the key back, so the tick (or the event's sender) can fire
                    # it again. A retry puts back the record it found, every attempt kept:
                    # still `retrying` while the tick still holds its retry (it starts it again
                    # once the claim lapses), or ended as superseded when a newer occurrence
                    # (likely the run holding the lock) took the retry away meanwhile.
                    if attempt == 1:
                        record_path.unlink(missing_ok=True)
                        return {
                            "job": name,
                            "occurrence": key,
                            "status": "busy",
                            "recorded": False,
                            "detail": "the previous run is still going: fire this occurrence again later",
                        }
                    # `retrying` first, then the state: a newer occurrence drops the retry
                    # before it scans the records, so either its scan sees `retrying` and
                    # ends the record, or this read sees the retry gone
                    _write_record(name, key, previous, root=root)
                    pending = _state_of(state_store(root), name).get("retry")
                    if isinstance(pending, dict) and pending.get("key") == key:
                        return {
                            **previous,
                            "status": "busy",
                            "recorded": True,
                            "detail": "the previous run is still going: the retry waits for a later tick",
                        }
                    ended = _superseded(previous)
                    _write_record(name, key, ended, root=root)
                    return ended
                return finish(
                    "skipped_overlap", detail="the previous run is still going"
                )
            clock = time.monotonic()
            if job["task"].get("refused"):
                return finish("error", exit_code=None, detail=job["task"]["refused"])
            changed = _script_changed(job["task"])
            if changed:
                return finish("error", exit_code=None, detail=changed)
            try:
                env = task_environment(
                    job["task"], name=name, occurrence=key, root=root
                )
            except (OSError, ValueError) as e:
                return finish(
                    "error",
                    exit_code=None,
                    detail=f"could not read the environment file: {getattr(e, 'strerror', None) or e}",
                )
            delay = (job["policy"].get("delay_s") or 0) + _jitter(job, key)
            if delay and source == "tick":
                # Holding the job's lock, so the wait counts as the run for the overlap rule.
                time.sleep(delay)
                clock = time.monotonic()
            reason = guards.refusal(job, env)  # as late as possible: after the wait
            if reason:
                return finish("error", exit_code=None, detail=reason)
            env = guards.job_env(job, env)
            event = event_path(name, key, root)
            if event.exists():
                env[EVENT_FILE_ENV] = os.path.abspath(event)
            attempt_began = iso(utcnow())
            task, facts = agents.one_run(job["task"])
            if facts:  # on disk before the start, so a run that is killed keeps them
                record.update(facts, argv=task["argv"])
                _write_record(name, key, record, root=root)
            # the log holds every attempt of the occurrence
            before = _log_size(log_path)
            status, code, detail = run_command(
                task, env, log_path, job["policy"].get("timeout_s")
            )
            ran = True
            # follows a given `now`
            ended = started + timedelta(seconds=time.monotonic() - began)
            late.update(
                ended_at=iso(ended), duration_s=round(time.monotonic() - clock, 1)
            )
            tried = [
                *record.get("attempts", []),
                {"attempt": attempt, "status": status, "exit_code": code,
                 "started_at": attempt_began, "ended_at": iso(ended), **facts},
            ]  # fmt: skip
            more: dict[str, Any] = (
                {"attempts": tried}
                if len(tried) > 1 or attempt > 1 or job["policy"].get("retry")
                else {}
            )
            # in the record now: an exception from here on keeps what the run did
            if more:
                record["attempts"] = tried
            if outcome := agents.read_run(
                job["task"], _log_end(log_path, AGENT_LOG_BYTES, since=before)
            ):
                more["result"] = late["result"] = outcome
                if outcome["is_error"] and status == "ok":
                    status = "failed"
                    detail = f"the agent reported an error ({outcome['subtype']})"
                    # the attempt failed too, not only the record
                    tried[-1]["status"] = status
            wait, why = _retry_after(job["policy"], status, code, attempt)
            if why:
                detail = f"{detail}; {why}" if detail else why
            if wait is not None:
                # before the store: a stop or exception from inside it on knows a retry may
                # be in the state (each late branch then keeps or drops this key's own)
                stored_retry = iso(ended + timedelta(seconds=wait))
                try:
                    # one lock for the look and the store: a retry kept for a definition that
                    # was replaced meanwhile would run the new one's task
                    with job_state_lock(name, root=root):
                        kept = _still_defined(name, defined, root=root)
                        if kept:
                            _replace_retry(name, {
                                "key": key, "attempt": attempt + 1,
                                "scheduled_for": scheduled_for, "at": stored_retry,
                            }, root=root)  # fmt: skip
                except (StateLockTimeout, StateFileError) as e:
                    # nothing was stored: the failure stands
                    stored_retry = None
                    lost = f"its retry could not be stored ({e})"
                    detail = f"{detail}; {lost}" if detail else lost
                    # the lock just stayed taken: waiting for it again only holds the
                    # job longer, and the tick drops this key's stale claim itself
                    record.pop("retry_at", None)
                else:
                    if kept:
                        more["retry_at"] = stored_retry
                        status = "retrying"
                    else:
                        stored_retry = None
                        detail = f"{detail}; {_REDEFINED}" if detail else _REDEFINED
                        record.pop("retry_at", None)
            if wait is None:
                # a stale claim of this key is also dropped by the tick once the record
                # no longer says `retrying`, so a lock that stays taken is only noted
                with contextlib.suppress(StateLockTimeout):
                    _drop_own_retry(name, key, root=root)
                record.pop("retry_at", None)
            done = finish(
                status,
                exit_code=code,
                detail=detail,
                ended_at=iso(ended),
                duration_s=round(time.monotonic() - clock, 1),
                last_line=tail(log_path, since=before),
                **more,
            )
            if status == "retrying" and not next_retry_stored():
                # a newer occurrence took the retry away between its store and this record,
                # and passed over a record that still said `started` (#142)
                return finish_superseded(detail or "the attempt failed")
            return done
    except _Stopped:
        written = _read_record(record_path) or {}
        if written.get("status") not in (None, "started", "retrying"):
            return written  # its end was on disk before the stop: it stands
        record.pop("retry_at", None)
        if not ran:
            return finish(
                "interrupted", detail="whenthen was told to stop before the task ended"
            )
        done = finish(
            "interrupted",
            exit_code=code,
            detail="whenthen was told to stop after the task ended, before its "
            "result was recorded",
            **ran_fields(),
        )
        if stored_retry:  # the stop ends the occurrence: its retry is not left behind
            drop_own_retry_quietly()  # after the record: it must not stay `started`
        return done
    # whatever went wrong, the record must say so rather than stay "started"
    except Exception as e:
        if not ran:
            return finish(
                "error",
                exit_code=None,
                detail=f"whenthen could not run the task: {type(e).__name__}: {e}",
            )
        detail = (
            "the task ran, but whenthen failed while recording its result: "
            f"{type(e).__name__}: {e}"
        )
        if stored_retry and next_retry_stored():  # the next attempt is in the state
            # `retrying` first, then the state again, as the busy branch does: a newer
            # occurrence drops the retry before it scans the records, so either its scan
            # sees `retrying` and ends the record, or this read sees the retry gone
            done = finish(
                "retrying",
                exit_code=code,
                retry_at=stored_retry,
                detail=detail,
                **ran_fields(),
            )
            if next_retry_stored():
                return done
            # taken away meanwhile (a newer occurrence, a replacing retry): nothing will
            # start it, so the record ends as one whose retry will not run
            return finish_superseded(detail)
        # never stored, or gone before the record said `retrying`: what is there is the tick's
        # claim of this attempt, which must not start it again. Never `retrying` before
        # this check: that claim's record saying `retrying` is what the tick starts again.
        record.pop("retry_at", None)
        done = finish("error", exit_code=code, detail=detail, **ran_fields())
        if stored_retry:
            drop_own_retry_quietly()
        return done
    finally:
        _prune(name, keep=keep_runs, root=root)


def _status_of(path: Path) -> str | None:
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("status")
    except (OSError, *_DAMAGED):
        return None


def _is_key(found: Any) -> bool:
    """Whether a state's ``last_key`` names an occurrence (a damaged file holds anything)."""
    return isinstance(found, str) and bool(found)


def _prune(name: str, *, keep: int, root) -> None:
    """Drop the oldest run records (and logs) beyond ``keep``.

    Except the failures of a streak that is still going: a job that runs every minute
    and hangs for an hour writes one failure and fifty-nine skipped runs an hour, and
    the skips must not push out the failures that say how long it has been failing.
    Of the records beyond ``keep``, the failed ones newer than the latest ok run stay,
    up to :data:`KEEP_TRIED_RUNS`. And except the record of the occurrence claimed last:
    without it that occurrence reads as one that never started, and runs again.
    """
    records = sorted(runs_dir(name, root).glob("*.json"), key=_mtime)
    claimed = _state_of(state_store(root), name).get("last_key")
    last = _record_path(name, claimed, root) if _is_key(claimed) else None
    beyond = [r for r in records[: max(0, len(records) - keep)] if r != last]
    spared: list[Path] = []
    for old in reversed(beyond):
        status = _status_of(old)
        if status == "ok" or len(spared) == KEEP_TRIED_RUNS:
            break
        if status == "started" or status in FAILED_STATUSES:
            spared.append(old)  # "started" this far back is a run that was killed
    for old in beyond:
        if old in spared:
            continue
        for path in (old, old.with_suffix(".log"), old.with_suffix(".event")):
            try:
                path.unlink()
            except OSError:
                pass
    _prune_events(name, root=root)


def _prune_events(name: str, *, root) -> None:
    """Drop the events kept for a run that never came: no record, nothing waits for them,
    and a day old (a run that is starting has not written its record yet)."""
    state = _state_of(state_store(root), name)
    keys = [state.get("last_key"), *(e["key"] for e in triggers.events_waiting(state))]
    wanted = {event_path(name, key, root) for key in keys if _is_key(key)}
    for path in runs_dir(name, root).glob("*.event"):
        with contextlib.suppress(OSError):
            old = time.time() - _mtime(path) > 86_400
            if old and path not in wanted and not path.with_suffix(".json").exists():
                path.unlink()


# ------------------------------------------------------------------------ the reading


def runs(
    name: str, *, limit: int = 10, root: str | os.PathLike[str] | None = None
) -> list[dict[str, Any]]:
    """A job's latest run records, newest first."""
    return list(itertools.islice(iter_runs(name, root=root), limit))


def iter_runs(
    name: str, *, root: str | os.PathLike[str] | None = None
) -> Iterator[dict[str, Any]]:
    """A job's run records, newest first, each read only when asked for.

    One that says ``started`` and whose run is over reads as ``interrupted``. One that
    another machine started (a shared data root) stays ``started``: it cannot be known here.
    """
    folder = runs_dir(name, root)
    paths = (
        sorted(folder.glob("*.json"), key=_mtime, reverse=True)
        if folder.is_dir()
        else []
    )
    for path in paths:
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            continue
        if not _is_record(record):
            continue
        if _cut_short(record, root=root):
            record["status"] = "interrupted"
            record["detail"] = (
                "the run started and left no result: it was killed, or the machine went down"
            )
        yield record


def failures_in_a_row(
    records: list[Mapping[str, Any]], *, since: str | None = None
) -> int:
    """How many of the latest runs failed, counting back from the newest.

    ``since`` (an ISO instant: when the job was added or last replaced) leaves out the
    runs of an earlier definition of the job, which say nothing about this one.
    """
    count = 0
    for record in of_definition(records, since):
        if record.get("status") in FAILED_STATUSES:
            count += 1
        elif record.get("status") in ("ok",):
            break
    return count


def of_definition(
    records: Iterable[Mapping[str, Any]], since: str | None
) -> Iterator[Mapping[str, Any]]:
    """The ``records`` (newest first) of the job's definition of ``since``; all without one.

    A record names its definition (``defined_at``), so a clock that stepped back between
    the two neither makes a run of an earlier one count nor leaves out one of this one
    (#140); the order of the records is still the clock's. A record written before it did is told by its time, and ends the reading when
    it is older than the definition.

    >>> new, old = "2026-01-02T00:00:00+00:00", "2026-01-01T00:00:00+00:00"
    >>> records = [{"defined_at": old, "ended_at": new}, {"defined_at": new, "ended_at": old}]
    >>> list(of_definition(records, new)) == records[1:]
    True
    """
    floor = triggers.instant(since) if since else None
    for record in records:
        named = record.get("defined_at")
        if floor and isinstance(named, str) and named:
            if named != since:
                continue
        elif floor and (at := _dated(record)) and triggers.instant(at) < floor:
            return
        yield record


def _dated(record: Mapping[str, Any]) -> str | None:
    """When a run record happened, for counting from a job's definition: its start, else
    its end (a claim given up never started, #136), the first of them that can be read (#138).

    >>> _dated({"ended_at": "2026-01-01T00:00:00+00:00"}), _dated({"ended_at": "soon"})
    ('2026-01-01T00:00:00+00:00', None)
    >>> _dated({"started_at": "garbage", "ended_at": "2026-01-01T00:00:00+00:00"})
    '2026-01-01T00:00:00+00:00'
    """
    return next(
        (
            found
            for found in (record.get("started_at"), record.get("ended_at"))
            if isinstance(found, str) and found and _readable_instant(found)
        ),
        None,
    )


def _dicts(found: Any) -> list[dict[str, Any]]:
    """The entries of ``found`` that are mappings (a heartbeat file that was damaged may hold anything)."""
    return [e for e in found if isinstance(e, dict)] if isinstance(found, list) else []


def _strings(found: Any) -> list[str]:
    """The entries of ``found`` that are text."""
    return [e for e in found if isinstance(e, str)] if isinstance(found, list) else []


def clock_heartbeat(
    *, root: str | os.PathLike[str] | None = None, now: datetime | None = None
) -> dict[str, Any]:
    """When the tick last ran, and whether that is too long ago."""
    path = heartbeat_path(root)
    try:
        stamp = json.loads(path.read_text(encoding="utf-8"))
        last = triggers.instant(stamp["last_tick"])
    except (OSError, *_DAMAGED):
        return {"last_tick": None, "stale": True, "tick_errors": []}
    age = ((now or utcnow()) - last).total_seconds()
    return {
        "last_tick": iso(last),
        "age_s": round(age),
        "stale": age > STALE_CLOCK_SECONDS,
        "tick_errors": [
            e
            for e in _dicts(stamp.get("errors"))
            if isinstance(e.get("job"), str) and isinstance(e.get("error"), str)
        ],
        "elsewhere": _strings(stamp.get("elsewhere")),
    }
