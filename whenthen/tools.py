"""The verbs: plain functions, JSON-ready values in and out. The lists every surface reads.

This module is the one description of what whenthen can do. :data:`verbs` is what any
surface may expose (a command line, an MCP server, an HTTP service);
:data:`machine_verbs` is plumbing for the machine whenthen runs on and belongs on the
command line only. ``python -m whenthen`` is generated from both. Nothing here prints
or exits: a function returns a dict (or raises a
:class:`~whenthen.errors.WhenthenError`), and the surface decides how to show it.

Two keyword arguments recur: ``root`` (the data directory; default
``$WHENTHEN_DATA_DIR`` or ``~/.local/share/whenthen``) and ``clock`` (what wakes the
tick: an object, or a name in :data:`whenthen.clocks.CLOCKS`; default: the one installed). The
command line hides both, except ``--clock`` on the ``clock`` verb.
"""

from __future__ import annotations

import importlib
import itertools
import json
import re
import shlex
import subprocess
import sys
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from . import agents, alerts, checks, core, guards, risk, triggers
from . import ping as _ping
from . import vocabulary as _intents
from ._bundled import claude_homes, install_bundled
from . import clocks
from .clocks import ClockError
from .store import check_name, scripts_dir, write_atomic

DATA = Path(__file__).parent / "data"

#: Arguments that only mean something to a shell, which a job's command never has.
_SHELL_WORDS = ("|", "||", "&&", ";", ">", ">>", "<", "2>", "2>&1", "&")

#: How long the add-time check of a ``--call`` target may take.
CALL_CHECK_TIMEOUT_S = 30

#: A job whose next occurrence is this many seconds in the past is called overdue.
OVERDUE_SECONDS = 600


def _clock_for(
    clock: Any,
    root,
    *,
    installed: list[str] | None = None,
    pythonpath: str | None = None,
) -> Any:
    """The clock to use: an object as given, or one named in ``clocks.CLOCKS``.

    With none named, it is the clock installed for this data root (``installed``, when
    the caller has already asked), and on a machine with none, or with two, the one
    ``clocks.default_name`` picks. The one place a default clock is chosen.
    """
    if clock is None:
        found = clocks.installed_names(root) if installed is None else installed
        clock = found[0] if len(found) == 1 else clocks.default_name()
        if found and clock not in found:
            clock = found[0]
    if isinstance(clock, str):
        if clock not in clocks.CLOCKS:
            raise core.JobError(
                f"no clock named {clock!r}; this version has: {', '.join(sorted(clocks.CLOCKS))}"
            )
        return clocks.CLOCKS[clock](root=root, pythonpath=pythonpath)
    return clock


def _remove_clocks(root, *, but: str | None = None) -> tuple[list[str], list[str]]:
    """Remove every clock except ``but``: the names removed, and a warning for each that stayed."""
    removed, warnings = [], []
    for name, make in clocks.CLOCKS.items():
        if name == but:
            continue
        try:
            if make(root=root).remove().get("action") == "removed":
                removed.append(name)
        except ClockError as e:
            # A scheduler this machine does not have holds no clock of ours; one that
            # still holds it after a failed removal has to be said.
            if name in clocks.installed_names(root):
                warnings.append(
                    f"the {name} clock is still installed and could not be removed ({e}): until `whenthen clock remove --clock {name}` works, the tick is woken by both"
                )
    return removed, warnings


def _install_clock(
    clock: Any, root, *, pin: bool = False, keep_pin: bool = False
) -> dict[str, Any]:
    """Install the clock, and remove any other one, so the tick is woken once a minute, not twice.

    Other clocks are looked for only when the clock was chosen by name or by default: an
    object handed in by a Python caller is installed and nothing else is touched.
    ``keep_pin`` (what ``add`` asks) keeps the copy a pinned clock runs; only an explicit
    ``clock install`` without ``pin`` goes back to the installed code.
    """
    named = clock is None or isinstance(clock, str)
    if pin and not named:
        raise core.JobError("a clock handed in as an object cannot be pinned")
    it = _clock_for(clock, root, pythonpath=clocks.pin_package(root) if pin else None)
    if keep_pin and not pin and named and (kept := it.status().get("pinned")):
        it = _clock_for(clock, root, pythonpath=kept)
    done = it.install()
    if clock is None or isinstance(clock, str):
        removed, warnings = _remove_clocks(root, but=it.name)
        if removed:
            done["replaced"] = removed
        if warnings:
            done["warnings"] = [*done.get("warnings", []), *warnings]
    return done


def _text_from(text: str | None, from_: str | None, *, what: str) -> str:
    """The content given directly (``text``) or to be read (``from_``: a file, ``-`` for stdin)."""
    if text is not None and from_ is not None:
        raise core.JobError(f"give {what} as text or with --from, not both")
    if text is not None:
        return text
    if from_ in (None, "-"):
        return sys.stdin.read()
    try:
        return Path(from_).expanduser().read_text(encoding="utf-8")
    except OSError as e:
        raise core.JobError(f"cannot read {from_}: {e.strerror or e}") from e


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
    relative = (
        f"in {triggers.format_duration(gap)}"
        if gap >= 0
        else f"{triggers.format_duration(gap)} ago"
    )
    return f"{triggers.format_instant(when)} ({relative})"


def _event_flags(trigger: dict[str, Any]) -> str:
    """What to give ``emit`` for an event this trigger listens for."""
    only = (f"--{k} {shlex.quote(trigger[k])}" for k in ("source", "subject") if trigger.get(k))  # fmt: skip
    return " ".join([str(trigger.get("event")), *only])


def _echo(
    job: dict[str, Any],
    upcoming: list[datetime],
    now: datetime,
    *,
    stopped: bool = False,
) -> str:
    """The one line a person checks before trusting a job."""
    text = f"{job['name']}: runs `{core.describe_task(job['task'])}` "
    if stopped:
        return (
            text
            + triggers.describe(job["trigger"])
            + "; its state file is damaged: `whenthen status` says what is wrong with it."
        )
    polled = triggers.is_polled(job["trigger"])
    if not triggers.can_forecast(job["trigger"]) and not polled:
        return (
            text
            + triggers.describe(job["trigger"])
            + f": `whenthen emit {_event_flags(job['trigger'])} --id <unique id>`, or "
            f"`whenthen fire {job['name']} --occurrence <unique id>`."
        )
    if polled:
        text += f"each time `{core.describe_task(job['trigger']['check'])}` turns from no to yes, "
    elif not upcoming:
        return text + triggers.describe(job["trigger"]) + "; it will not fire again."
    if job["trigger"].get("kind") == "at":
        return text + f"once, {_when_text(upcoming[0], now)}."
    text += triggers.describe(job["trigger"])
    if job["policy"].get("ping_url"):
        text += (
            f", pinging {_ping.masked(job['policy']['ping_url'])} after each success"
        )
    if job["policy"].get("jitter_s"):
        text += f", each run starting up to {triggers.format_duration(job['policy']['jitter_s'])} late"
    if job["policy"].get("delay_s"):
        text += f", each run starting {triggers.format_duration(job['policy']['delay_s'])} after it is due"
    policy = job["policy"]
    if policy.get("until"):
        text += f", until {triggers.format_instant(triggers.instant(policy['until']))}"
    if policy.get("count"):
        text += f", {policy['count']} run{'s' if policy['count'] > 1 else ''} at most"
    if policy.get("retry"):
        n = policy["retry"]
        text += f", a failed run retried up to {n} time{'s' if n > 1 else ''}"
        if policy.get("retry_on"):
            text += " (only on exit " + " or ".join(map(str, policy["retry_on"])) + ")"
        elif policy.get("no_retry_on"):
            text += (
                " (never on exit " + " or ".join(map(str, policy["no_retry_on"])) + ")"
            )
    if polled:
        limit = triggers.format_duration(job["trigger"]["timeout_s"])
        return (
            text
            + f". Exit 0 is yes, 1 is no, anything else (or {limit} without an answer) "
            "is unknown and changes nothing; a yes to the first question is not a change."
        )
    text += f"; next {_when_text(upcoming[0], now)}"
    if len(upcoming) > 1:
        text += ", then " + ", ".join(triggers.format_instant(w) for w in upcoming[1:])
    return text + "."


def _task_argv(
    *, command, intent, script, call, params, root
) -> tuple[list[str], str | None, str | None]:
    """The argv for the one task form given, the intent's working directory, a stored script's hash."""
    forms = {
        "--command": command,
        "--intent": intent,
        "--script": script,
        "--call": call,
    }
    given = [flag for flag, value in forms.items() if value]
    if len(given) != 1:
        raise core.JobError(
            "say what to run with exactly one of: --command, --intent, --script, --call"
            + (f" (got {', '.join(given)})" if given else " (got none)")
        )
    if params and not (intent or call):
        raise core.JobError(
            "--param goes with --intent (its parameters) or --call (keyword arguments)"
        )
    if command:
        return _split(command, what="--command"), None, None
    if intent:
        record = _intents.get_intent(intent, root=root)
        return _intents.expand(record, params), record.get("cwd"), None
    if script:
        name, *rest = _split(script, what="--script") or [""]
        path = scripts_dir(root) / check_name(name, what="script name")
        if not path.is_file():
            raise core.JobError(
                f"no script named {name!r}; store it first with `whenthen script-put {name} --from <file>`"
            )
        return [str(path), *rest], None, core.file_sha256(path)
    _resolve(
        call
    )  # a misspelt name fails here; add() then checks it where the job will run
    argv = [sys.executable, "-m", "whenthen", "call", call]
    return (
        argv + (["--kwargs", json.dumps(params, sort_keys=True)] if params else []),
        None,
        None,
    )


def _split(
    text: Any, *, what: str, error: type[Exception] = core.JobError
) -> list[str]:
    """The words of a command line, as a shell splits it; ``error`` naming ``what`` when it cannot be."""
    if not isinstance(text, str):
        raise error(f"{what} must be text, not {type(text).__name__}")
    try:
        return shlex.split(text)
    except ValueError as e:
        fix = (
            "remove the backslash at its end, or double it"
            if "escaped" in str(e)
            else "close the quote, or put a lone apostrophe between double quotes"
        )
        raise error(
            f"{what} cannot be split into words ({str(e).lower()}): {fix}"
        ) from e


def _shell_warnings(argv: list[str]) -> list[str]:
    """Say so when a command looks written for a shell: it is not run by one."""
    odd = [
        a
        for a in argv[1:]
        if a in _SHELL_WORDS or a.startswith(("$", "~")) or "$(" in a or "`" in a
    ]
    if not odd:
        return []
    return [
        f"the command is run without a shell, so {', '.join(repr(a) for a in odd[:4])} "
        "reach the program as plain arguments (no pipe, no redirection, no $VARIABLE, no ~): "
        "for more than one program with arguments, store a script (`whenthen script-put`) and use --script"
    ]


def _check_call_where_it_runs(ref: str, task: dict[str, Any]) -> None:
    """Import a ``--call`` target the way the run will: its folder, its small environment.

    The process adding the job may find the module (the current folder is on its
    path) when the run, started in another folder with a pinned environment, will not.
    """
    try:
        env = core.task_environment(task, name="check", occurrence="check")
    except (OSError, ValueError):
        env = core.task_environment(
            {**task, "env_file": None}, name="check", occurrence="check"
        )
    cwd = task.get("cwd") or env.get("HOME")
    try:
        done = subprocess.run(
            [task["argv"][0], "-m", "whenthen", "call", ref, "--check"],
            cwd=cwd if cwd and Path(cwd).is_dir() else None, env=env, capture_output=True, text=True,
            timeout=CALL_CHECK_TIMEOUT_S, check=False,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as e:
        raise core.JobError(
            f"could not check {ref!r} where the job will run: {e}"
        ) from e
    if done.returncode != 0:
        why = (done.stderr.strip().splitlines() or ["no reason given"])[-1]
        raise core.JobError(
            f"{ref!r} can be imported here but not where the job will run (folder {cwd}, a small fixed environment): {why}. "
            "Install the package for this interpreter, or give the job its folder with --cwd"
        )


def _exit_codes(text: str | None, *, flag: str = "--no-retry-on") -> list[int] | None:
    """``2,3`` as exit codes."""
    if not text:
        return None
    try:
        return [int(c) for c in re.split(r"[,\s]+", str(text).strip()) if c]
    except ValueError:
        raise core.JobError(f"{flag} is exit codes such as 2,3; got {text!r}") from None


def _truth(value: bool | str | None, *, what: str) -> bool | None:
    """``True``/``False`` from a bool or from the text a command line gives (``false``, ``no``, ``0``...)."""
    if value is None or isinstance(value, bool):
        return value
    lowered = str(value).strip().lower()
    if lowered in ("true", "yes", "on", "1"):
        return True
    if lowered in ("false", "no", "off", "0"):
        return False
    raise core.JobError(f"{what} is true or false; got {value!r}")


def add(
    name: str,
    *,
    command: str | None = None,
    intent: str | None = None,
    script: str | None = None,
    call: str | None = None,
    param: list[str] | None = None,
    at: str | None = None,
    in_: str | None = None,
    every: str | None = None,
    cron: str | None = None,
    times: str | None = None,
    weekdays: str | None = None,
    days: str | None = None,
    months: str | None = None,
    nth: str | None = None,
    every_weeks: str | None = None,
    every_days: str | None = None,
    except_days: str | None = None,
    anchor: str | None = None,
    tz: str | None = None,
    on_event: str | None = None,
    event_source: str | None = None,
    event_subject: str | None = None,
    when: str | None = None,
    check_every: str | None = None,
    check_timeout: str | None = None,
    cwd: str | None = None,
    env: list[str] | None = None,
    env_file: str | None = None,
    timeout: str | None = None,
    grace: str | None = None,
    delay: str | None = None,
    jitter: str | None = None,
    overlap: str = "skip",
    on_failure_streak: int | None = None,
    ping_url: str | None = None,
    on_failure_command: str | None = None,
    owner_repo: str | None = None,
    subscription_only: str | None = None,
    agent: str | None = None,
    agent_from: str | None = None,
    agent_tools: str | None = None,
    agent_budget: float | None = None,
    agent_model: str | None = None,
    machine: str | None = None,
    until: str | None = None,
    count: int | None = None,
    catch_up: str = "latest",
    retry: int | None = None,
    retry_after: str | None = None,
    no_retry_on: str | None = None,
    retry_on: str | None = None,
    confirmed_by: str | None = None,
    source: str | None = None,
    quote: str | None = None,
    replace: bool = False,
    dry_run: bool = False,
    root: str | None = None,
    clock: Any = None,
    reviewer: Any = None,
) -> dict[str, Any]:
    """Add a job: what to run, and when. Returns the record, an echo line and the next fire times.

    What (exactly one): ``agent`` (a prompt for a headless agent run, or ``agent_from``,
    a file holding it, with ``agent_tools`` (default read-only: Read, Grep, Glob),
    ``agent_budget`` in dollars and ``agent_model``; the run is deny-by-default, capped
    in spend and time, on the subscription only, and its final message and cost go in
    the run record), ``command`` (one program with its arguments, no shell syntax),
    ``intent`` (a vocabulary key, with ``param`` NAME=value), ``script`` (a stored
    script's name, then its arguments), or ``call`` (a Python function as
    ``package.module:function``, with ``param`` as keyword arguments).

    When (exactly one): ``at`` (an ISO date-time, or HH:MM), ``in_`` (``--in``; a duration
    from now: 10h, 1h30m), ``every`` (an interval: 30m, 1d), ``cron`` (five fields), or
    ``times`` (HH:MM, several with commas) with optional ``weekdays``, ``days``,
    ``months``. ``days`` may include ``last`` (the last day of the month); ``nth``
    (1 to 5, or ``last``) with ``weekdays`` is the 1st Monday or the last Friday;
    ``every_weeks`` with ``weekdays`` is every other (2) or third (3) week of that
    weekday and ``every_days`` every Nth day, both counted from ``anchor`` (YYYY-MM-DD;
    default today); ``except_days`` skips MM-DD or YYYY-MM-DD days. ``tz`` is an IANA
    zone for wall-clock times; default this machine's.
    Or ``on_event`` (a name): no time at all, the job runs only when something
    outside says so: ``whenthen emit <name> --id <unique id>``, for every job that
    listens, or ``whenthen fire <job> --occurrence <unique id>``. ``event_source`` and
    ``event_subject`` listen only for an emitted event whose source or subject match
    (``*`` for any text).
    Or ``when`` (one program with its arguments): the job runs each time that command's
    answer turns from no (exit 1) to yes (exit 0), and once only while it stays yes. It
    is asked every ``check_every`` (default 5m) and given ``check_timeout`` (default
    30s), with the job's own ``cwd``, ``env`` and ``env_file``; any other ending is
    unknown, which runs nothing. The first answer is the starting point, not a change.

    ``dry_run`` checks everything and stores nothing. ``timeout``, ``grace``, ``jitter`` and
    ``delay`` are durations; ``jitter`` (5m) adds a wait between 0 and that, fixed for each
    occurrence and machine, so many jobs or machines do not start together; ``delay`` (20s, 2m) makes each run the clock starts wait
    that long first, which keeps jobs that fall due together from starting together.
    ``on_failure_command`` (one program with its arguments, as ``on-failure --command``) is
    run for this job's failure reports instead of the installation's command, which must
    still be set (it holds the streak and time limit); it is reviewed like the job's own.
    ``ping_url`` is requested (a plain GET) after each run of this job that succeeds, so
    an outside monitor notices when it stops succeeding; it is a credential, shown masked.
    ``on_failure_streak`` is how many failed runs in a row get this job reported by
    the ``on-failure`` command (default: that command's own number; 0: never), and
    ``owner_repo`` (``owner/name``) the repository the job belongs to, which a report
    that opens an issue uses. ``subscription_only`` refuses to start the job while an
    API-key route is reachable (on by default when the program is ``claude``; pass
    false to turn it off). ``machine`` is the machine whose tick runs the job (default:
    this one; ``*``: whichever machine ticks). ``catch_up`` ``all`` runs every occurrence missed while the machine slept, one per
    tick, oldest first (default ``latest``: only the last, once). ``until`` (a date-time, as ``at``) and ``count`` end the job: nothing runs after that
    instant, and at most ``count`` runs start. ``retry`` N gives a failed run N more
    attempts within the same occurrence, ``retry_after`` (default 1m) apart, and
    ``no_retry_on`` (``2,3``) lists exit codes that mean a retry will not help, or
    ``retry_on`` (``2``) the only ones that do (a run stopped by its timeout is then not
    retried: its command may have done its work); the run record keeps every attempt. A command that deletes, publishes, sends,
    spends or runs elsewhere, a stored script and an agent run are *marked*
    (:mod:`whenthen.risk`): ``add`` refuses them unless ``confirmed_by`` names who saw
    the exact command and agreed, and ``dry_run`` reports the mark (``review``) so that
    the agent knows to ask first. Unmarked does not mean safe. ``reviewer`` (Python only) adds reasons to the floor. ``source`` and ``quote`` record who asked, and in which
    words.
    """
    now = _now()
    params = _pairs(param, what="--param")
    prompt = _text_from(None, agent_from, what="the prompt") if agent_from else agent
    marker = None
    if prompt:
        if any((command, intent, script, call)):
            raise core.JobError(
                "say what to run with exactly one of: --command, --intent, --script, --call, --agent"
            )
        argv, marker = agents.build(
            prompt,
            tools=agents.split_tools(agent_tools) if agent_tools else None,
            budget_usd=agent_budget,
            model=agent_model,
            name=name,
        )
        intent_cwd = script_hash = None
        timeout = timeout or f"{agents.DFLT_TIMEOUT_S}s"
    else:
        if any((agent_tools, agent_budget, agent_model)):
            raise core.JobError(
                "--agent-tools, --agent-budget and --agent-model go with --agent"
            )
        argv, intent_cwd, script_hash = _task_argv(
            command=command,
            intent=intent,
            script=script,
            call=call,
            params=params,
            root=root,
        )
    task = core.command_task(
        argv, cwd=cwd or intent_cwd, env=_pairs(env, what="--env"), env_file=env_file
    )
    if marker:
        task["agent"] = marker
    if (
        script_hash
    ):  # the job runs this script and no other: fire() refuses a changed one
        task["script_sha256"] = script_hash
    if call:
        _check_call_where_it_runs(call, task)
    check = None
    if when:
        check = core.command_task(
            _split(when, what="--when"), cwd=cwd or intent_cwd,
            env=_pairs(env, what="--env"), env_file=env_file,
        )  # fmt: skip
        if guards.is_agent(check):
            raise core.JobError(
                "a check cannot run an agent: it is asked every few minutes, and each "
                "time would spend. Give --when a plain command"
            )
    trigger = triggers.build(
        now=now, at=at, in_=in_, every=every, cron=cron, times=times,
        weekdays=weekdays, days=days, months=months, tz=tz, on_event=on_event,
        event_source=event_source, event_subject=event_subject,
        nth=nth, every_weeks=every_weeks, every_days=every_days,
        except_days=except_days, anchor=anchor,
        check=check, check_every=check_every, check_timeout=check_timeout,
    )  # fmt: skip
    confirmed_by = (confirmed_by or "").strip() or None
    failure_task = None
    if on_failure_command:
        failure_task = core.command_task(
            [
                sys.executable if a == "{python}" else a
                for a in _split(on_failure_command, what="--on-failure-command")
            ],
            cwd=cwd,
        )
    reasons = risk.review(task, root=root, reviewer=reviewer)
    if check:
        reasons += [
            f"its check: {r}" for r in risk.review(check, root=root, reviewer=reviewer)
        ]
    if failure_task:
        reasons += [
            f"its failure command: {r}"
            for r in risk.review(failure_task, root=root, reviewer=reviewer)
        ]
    if reasons and not confirmed_by and not dry_run:
        raise core.JobError(
            "this job needs a person's yes before it is scheduled: "
            + "; ".join(reasons)
            + ". Show them the exact command (`whenthen add ... --dry-run`), and when they agree, "
            "add it again with --confirmed-by <who>"
        )
    job = core.make_job(
        name,
        trigger=trigger,
        task=task,
        overlap=overlap,
        timeout_s=triggers.parse_duration(timeout).total_seconds() if timeout else None,
        misfire_grace_s=triggers.parse_duration(grace).total_seconds()
        if grace
        else None,
        delay_s=triggers.parse_duration(delay).total_seconds() if delay else None,
        jitter_s=triggers.parse_duration(jitter).total_seconds() if jitter else None,
        on_failure_streak=on_failure_streak,
        ping_url=_ping.check_url(ping_url) if ping_url else None,
        on_failure_task=failure_task,
        owner_repo=owner_repo,
        subscription_only=_truth(subscription_only, what="subscription_only"),
        machine=machine,
        until=triggers.parse_instant(until, now=now, tz=tz).isoformat(
            timespec="seconds"
        )
        if until
        else None,
        count=count,
        catch_up=catch_up,
        retry=retry,
        retry_after_s=triggers.parse_duration(retry_after).total_seconds()
        if retry_after
        else None,
        no_retry_on=_exit_codes(no_retry_on),
        retry_on=_exit_codes(retry_on, flag="--retry-on"),
        confirmed_by=confirmed_by,
        review=reasons,
        source=source,
        quote=quote,
        intent=intent,
        now=now,
    )
    upcoming = core.within_end(job, triggers.upcoming(trigger, after=now, count=3))
    result: dict[str, Any] = {
        "registered": False,
        "echo": _echo(job, upcoming, now),
        "next": [w.isoformat(timespec="seconds") for w in upcoming],
        "job": _without_secrets(job),
        "warnings": [
            w
            for given in (command, when)
            if given
            for w in _shell_warnings(shlex.split(given))
        ],
        "review": {
            "marked": bool(reasons),
            "reasons": reasons,
            "confirmed_by": confirmed_by,
            "needs": "--confirmed-by <who>" if reasons and not confirmed_by else None,
        },
    }
    if reasons and confirmed_by:
        result["echo"] += (
            f" Marked ({'; '.join(reasons)}); confirmed by {confirmed_by}, as stated by the caller."
        )
    if dry_run:
        return result
    core.put_job(job, replace=replace, root=root)
    result["registered"] = True
    try:
        if triggers.needs_clock(
            trigger
        ):  # a job that waits for an event needs no clock
            result["clock"] = _install_clock(clock, root, keep_pin=True)
            result["warnings"].extend(result["clock"].get("warnings", []))
    except ClockError as e:
        result["clock"] = {"installed": False, "problem": str(e)}
        result["warnings"].append(f"the job is stored but nothing will run it: {e}")
    return result


def _read_jobs(root) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Every job that can be read and evaluated, and a row for each that cannot."""
    good, unreadable = [], []
    store = core.jobs_store(root)
    for name in store:
        try:
            job = store[name]
            core.job_state(job, root=root)
            if problem := core.stopped_by_state(job, root=root):
                raise core.StateFileError(problem)
            core.describe_task(job["task"])
            triggers.describe(job["trigger"])
            if triggers.has_check(
                job["trigger"]
            ):  # what every listing and `status` will ask of it
                checks.summary(job, root=root)
                checks.problem(job, now=_now(), root=root)
            good.append(job)
        except Exception as e:  # a damaged record must not hide the others
            row = {
                "name": name,
                "state": "unreadable",
                "error": f"{type(e).__name__}: {e}",
            }
            if isinstance(e, core.StateFileError):
                row["state_file"] = f"state/{name}.json"
                row["error"] = str(e)
            else:
                try:  # a record that evaluates badly because of its state file
                    if problem := core.state_problem(name, root=root):
                        row["state_file"] = f"state/{name}.json"
                        row["error"] = problem
                except Exception:  # the check itself must not hide the others either
                    pass
            unreadable.append(row)
    return good, unreadable


def _but_what_waits(name: str, root) -> str:
    """What still runs of a damaged job, in words: a run that began, or was claimed, before the damage."""
    if not core.still_waits(name, root=root):
        return ""
    return (
        ", except for the one that waits already (a retry, or a run that was claimed)"
    )


def _summary(job: dict[str, Any], *, root, now: datetime) -> dict[str, Any]:
    latest = core.runs(job["name"], limit=1, root=root)
    stopped = core.stopped_by_state(job, root=root)
    nxt = None if stopped else core.next_run(job, root=root, now=now)
    state = "unreadable" if stopped else core.job_state(job, root=root, now=now)
    waiting = core.events_waiting(job["name"], root=root)
    return {
        "name": job["name"],
        "state": state,
        "when": triggers.describe(job["trigger"]),
        "next": _when_text(nxt, now),
        "last": f"{latest[0]['status']} at {latest[0].get('started_at') or latest[0].get('scheduled_for')}"
        if latest
        else None,
        "command": core.describe_task(job["task"]),
        **({"events_waiting": waiting} if waiting else {}),
        **(
            {"state_file": f"state/{job['name']}.json", "error": stopped}
            if stopped
            else {}
        ),
        **(
            {"check": checks.summary(job, root=root)}
            if triggers.has_check(job["trigger"])
            else {}
        ),
    }


def _without_secrets(job: dict[str, Any]) -> dict[str, Any]:
    """The job as shown to a reader: a ping URL is a credential, so only where it goes is kept."""
    url = (job.get("policy") or {}).get("ping_url")
    if not url:
        return job
    return {**job, "policy": {**job["policy"], "ping_url": _ping.masked(url)}}


def ls(*, all: bool = False, root: str | None = None) -> list[dict[str, Any]]:
    """The jobs: name, state, when, next fire, last run, command. ``all`` includes finished one-offs."""
    now = _now()
    jobs, unreadable = _read_jobs(root)
    rows = [_summary(job, root=root, now=now) for job in jobs]
    return [row for row in rows if all or row["state"] != "done"] + unreadable


def show(name: str, *, root: str | None = None) -> dict[str, Any]:
    """One job in full: its record, its echo line, its next fire times and its latest runs."""
    now = _now()
    job = core.get_job(name, root=root)
    stopped = core.stopped_by_state(job, root=root)
    nxt = None if stopped else core.next_run(job, root=root, now=now)
    upcoming = (
        [nxt, *triggers.upcoming(job["trigger"], after=max(nxt, now), count=2)]
        if nxt
        else []
    )
    upcoming = core.within_end(
        job,
        upcoming,
        fired=0
        if stopped
        else (core.state_store(root).get(name) or {}).get("fired", 0),
    )
    return {
        **_summary(job, root=root, now=now),
        "echo": _echo(job, upcoming, now, stopped=bool(stopped)),
        "job": _without_secrets(job),
        "runs": core.runs(name, limit=3, root=root),
    }


def rm(name: str, *, root: str | None = None) -> dict[str, Any]:
    """Remove a job from the schedule. Its definition is kept aside, and the path is returned."""
    kept = core.remove_job(name, root=root)
    return {"removed": name, "kept_at": str(kept)}


def pause(name: str, *, root: str | None = None) -> dict[str, Any]:
    """Stop a job from firing until it is resumed."""
    core.set_paused(name, True, root=root)
    return {"name": name, "state": "paused"}


def resume(name: str, *, root: str | None = None) -> dict[str, Any]:
    """Let a paused job fire again. What it missed while paused is not replayed."""
    job = core.set_paused(name, False, root=root)
    return _summary(job, root=root, now=_now())


def run(name: str, *, root: str | None = None) -> dict[str, Any]:
    """Run a job now, once, exactly as the clock would, and return the run record.

    The way to test a job before trusting it: same program, same environment, same
    log. It is a real run, so use it when running the task now is harmless.
    """
    return fire(name, source="manual", root=root)


def runs(
    name: str, *, limit: int = 10, root: str | None = None
) -> list[dict[str, Any]]:
    """A job's latest runs, newest first: status, exit code, times, the log's last line."""
    core.get_job(name, root=root)
    return core.runs(name, limit=limit, root=root)


def log(
    name: str,
    *,
    occurrence: str | None = None,
    lines: int = 40,
    root: str | None = None,
) -> dict[str, Any]:
    """The end of a run's log (the latest run, or the one with ``occurrence``)."""
    records = core.runs(name, limit=200, root=root)
    wanted = [r for r in records if occurrence in (None, r["occurrence"])]
    chosen = next(
        (r for r in wanted if r.get("log") and Path(r["log"]).is_file()), None
    )
    if chosen is None:
        why = (
            f"; the latest is {wanted[0]['status']!r}, which ran nothing"
            if wanted
            else ""
        )
        raise core.JobError(f"no run with a log found for {name!r}{why}")
    try:
        text = (
            Path(chosen["log"])
            .read_text(encoding="utf-8", errors="replace")
            .splitlines()[-lines:]
        )
    except OSError:
        text = []
    return {
        "job": name,
        "occurrence": chosen["occurrence"],
        "status": chosen["status"],
        "log": chosen["log"],
        "lines": text,
    }


class Result(dict[str, Any]):
    """A verb's result that also says how a command line should exit (``exit_status``)."""

    exit_status: int = 0


def status(
    *, exit_code: bool = False, root: str | None = None, clock: Any = None
) -> dict[str, Any]:
    """Is everything running? The clock's heartbeat, and each job that is failing or overdue.

    ``ok`` is true when there is nothing to look at. Read ``problems``: each line says
    what is wrong and what to do. With ``exit_code``, the command exits with status 1
    when ``ok`` is false, so another program can check health with one call.
    """
    now = _now()
    jobs, unreadable = _read_jobs(root)
    active = [j for j in jobs if core.job_state(j, root=root, now=now) == "active"]
    named = clock is None or isinstance(clock, str)
    several = clocks.installed_names(root) if named else []
    installed = _clock_for(
        clock, root, installed=several if clock is None else None
    ).status()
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
        problems.append(
            f"the clock is installed but has not ticked {since}: check that the scheduler is running (`whenthen clock`)"
        )
    if len(several) > 1:
        problems.append(
            f"two clocks are installed ({', '.join(several)}), so the tick is woken twice a minute: `whenthen clock install --clock <one of them>` keeps that one"
        )
    for job in jobs:  # one whose state stops it is in `unreadable`
        if problem := core.state_problem(job["name"], root=root):
            problems.append(
                f"{job['name']}: its state file (state/{job['name']}.json in the data directory) is damaged ({problem}), so what it held is lost (the last occurrence, a retry or events that waited). This alone does not stop the job: the file is written afresh when it is next due"
            )
    for row in unreadable:
        if row.get("state_file"):
            problems.append(
                f"{row['name']}: its state file ({row['state_file']} in the data directory) is damaged ({row['error']}), so the job will not run{_but_what_waits(row['name'], root)}. Remove that file to start the job afresh: it forgets how many times the job has run, so a job with a count or an end may run again"
            )
            continue
        problems.append(
            f"{row['name']}: this job's record cannot be read or evaluated ({row['error']}); it will not run{_but_what_waits(row['name'], root)}. Add it again with --replace, or remove its file"
        )
    known = {row["name"] for row in unreadable}
    for error in beat.get("tick_errors", []):
        if error.get("job") not in known:
            problems.append(
                f"{error.get('job')}: the last tick could not start this job ({error.get('error')})"
            )
    elsewhere = [j["name"] for j in active if not core.belongs_here(j)]
    if active and len(elsewhere) == len(active):
        problems.append(
            f"none of the {len(active)} job(s) belongs to this machine, so its tick runs none of them "
            f"(they were added on {', '.join(sorted({j['machine'] for j in active}))}): "
            "add them again here with --replace, or add them with --machine '*'"
        )
    failing, overdue = [], []
    for job in jobs:
        # of this definition only, before the count is cut to the newest (#140)
        since = job.get("created_at")
        ran = core.of_definition(core.iter_runs(job["name"], root=root), since)
        records = list(itertools.islice(ran, 10))
        streak = core.failures_in_a_row(records, since=since)
        if streak:
            latest = next(r for r in records if r["status"] in core.FAILED_STATUSES)
            failing.append(
                {
                    "name": job["name"],
                    "failures_in_a_row": streak,
                    "last": latest["status"],
                    "last_line": latest.get("last_line", ""),
                }
            )
            # a claim given up never ran, so it has no log: its cause is in the clock's (#136)
            look = (
                f"`whenthen log {job['name']}`"
                if latest.get("log")
                else f"{latest.get('detail') or 'it ran nothing'}"
            )
            problems.append(
                f"{job['name']}: the last {streak} run(s) failed ({latest['status']}): {look}"
            )
        if records and records[0]["status"] == "missed":
            problems.append(
                f"{job['name']}: the latest occurrence was not run ({records[0].get('detail', 'missed')}): `whenthen run {job['name']}` to run it now"
            )
        lost = core.unstarted(job, root=root, now=now)
        if lost:
            problems.append(
                f"{job['name']}: the occurrence {lost['occurrence']} was claimed at {lost['claimed_at']} and its run never started: read the end of the clock log, then `whenthen run {job['name']}`"
            )
        if (
            job in active
            and triggers.is_polled(job["trigger"])
            and core.belongs_here(job)
            and (unsure := checks.problem(job, now=now, root=root))
        ):
            problems.append(unsure)
        nxt = None if job.get("paused") else core.next_run(job, root=root, now=now)
        if nxt is not None and (now - nxt).total_seconds() > OVERDUE_SECONDS:
            overdue.append(
                {"name": job["name"], "due": nxt.isoformat(timespec="seconds")}
            )
            problems.append(
                f"{job['name']}: due {triggers.format_duration((now - nxt).total_seconds())} ago and not run"
            )
    pinged = _ping.last(root) if _ping.setting(root) else {}
    if pinged and not pinged.get("ok"):
        problems.append(
            f"the dead-man ping failed at {pinged.get('at')} ({pinged.get('error')}): the outside monitor will report this clock as stopped; `whenthen ping --test`"
        )
    setting = alerts.on_failure_setting(root)
    for late in alerts.undelivered(root) if setting else []:
        if late.get("unreadable"):
            problems.append(
                f"{late['name']}: the record of this job's failure report (alerts/{late['name']}.json "
                "in the data directory) cannot be read; remove that file"
            )
            continue
        problems.append(
            f"{late['name']}: the {late['event']} report could not be delivered after {late['tries']} "
            f"tr{'y' if late['tries'] == 1 else 'ies'} ({late['detail'] or 'no detail'})"
            + ("; no more tries" if late["gave_up"] else "")
            + f": `whenthen report {late['name']}` sends it now"
        )
    result = Result({
        "ok": not problems,
        "problems": problems,
        "clock": {**installed, **beat},
        "jobs": {
            "total": len(jobs) + len(unreadable),
            "active": len(active),
            "paused": sum(1 for j in jobs if j.get("paused")),
            "waiting_for_an_event": sum(
                1 for j in jobs if core.job_state(j, root=root) == "waiting"
            ),
            "unreadable": len(unreadable),
            "on_other_machines": elsewhere,
        },
        "failing": failing,
        "overdue": overdue,
        "on_failure": core.describe_task(setting["task"]) if setting else None,
        "ping": _ping.masked(_ping.setting(root)) if _ping.setting(root) else None,
    })  # fmt: skip
    if exit_code and problems:
        result.exit_status = 1
    return result


def tick(*, root: str | None = None) -> dict[str, Any]:
    """Fire whatever is due. The clock calls this once a minute; calling it by hand is harmless."""
    result = core.tick(root=root)
    if "skipped" not in result:
        try:  # the schedule comes first: nothing about reports may break a tick
            setting = alerts.on_failure_setting(root)
            if (
                setting
            ):  # a job whose runs never come up never reaches `fire`'s watch (#136)
                for name in sorted({g["job"] for g in result.get("given_up", [])}):
                    alerts.watch(name, root=root, setting=setting)
            result["reports"] = alerts.deliver_due(root=root)
        except Exception as e:
            result["reports"] = []
            result["report_error"] = f"{type(e).__name__}: {e}"
        result["ping"] = _ping.send(root=root)  # last: it says the whole tick ran
    return result


def check(name: str, *, root: str | None = None) -> dict[str, Any]:
    """Ask a job's condition (``add --when``) once, and remember the answer. The tick starts this.

    Asking by hand is harmless and counts as one look: when the answer has just become
    true, the next tick runs the job.
    """
    return checks.look(name, root=root)


def ping(
    *,
    url: str | None = None,
    off: bool = False,
    test: bool = False,
    root: str | None = None,
) -> dict[str, Any]:
    """Set, show or remove the dead-man ping: a URL the tick requests after each run.

    An outside monitor that alerts when the request stops arriving is the only thing
    that can report a clock that stopped. ``url`` is an http(s) address (it is the
    credential of the monitor, so it is stored with the settings and only its host is
    ever shown); ``off`` removes it; ``test`` sends one request now. With no option:
    what is set and how the latest request went.
    """
    if off and (url or test):
        raise core.JobError("--off removes the ping; give nothing else with it")
    if off:
        alerts.set_section("ping", None, root=root)
    elif url is not None:
        alerts.set_section(
            "ping",
            {"url": _ping.check_url(url), "set_at": core.iso(core.utcnow())},
            root=root,
        )
    current = _ping.setting(root)
    result: dict[str, Any] = {
        "set": bool(current),
        "url": _ping.masked(current) if current else None,
        "last": _ping.last(root) or None,
    }
    if test:
        if not current:
            raise core.JobError("no ping is set: `whenthen ping --url <address>`")
        result["tested"] = _ping.send(root=root)
        result["last"] = result["tested"]
    return result


def fire(
    name: str,
    *,
    occurrence: str | None = None,
    scheduled_for: str | None = None,
    source: str = "manual",
    coalesced: bool = False,
    attempt: int = 1,
    defined_at: str | None = None,
    detach: bool = False,
    root: str | None = None,
) -> dict[str, Any]:
    """Run a job for one occurrence. The entry point for the tick and for outside events.

    ``occurrence`` is a key that makes the run happen at most once: fire the same key
    twice and the second call does nothing. ``attempt`` above 1 is the tick starting
    a retry (see ``add --retry``), and ``defined_at`` says which definition of the job it
    claimed the occurrence for: one replaced since is not run.

    With ``detach`` this only starts the run and returns ``{"status": "started"}`` at
    once, or ``busy`` when a run of the job is going on; a key that already has a record is
    answered ``duplicate`` either way. How it ended is then for ``whenthen runs`` to say.
    """
    if detach:
        return core.fire_detached(
            name, occurrence=occurrence, scheduled_for=scheduled_for, source=source, root=root
        )  # fmt: skip
    setting = alerts.on_failure_setting(root)
    if setting:  # the previous run may have been killed before it could be looked at
        alerts.watch(name, root=root, setting=setting)
    result = core.fire(
        name,
        occurrence=occurrence,
        scheduled_for=scheduled_for,
        source=source,
        coalesced=coalesced,
        attempt=attempt,
        defined_at=defined_at,
        root=root,
    )
    if setting:
        alerts.watch(name, root=root, setting=setting)
    if result.get("status") == "ok":
        job = core.jobs_store(root).get(name) or {}
        url = (job.get("policy") or {}).get("ping_url")
        if url:  # the job's own dead-man ping: only a run that succeeded sends it
            result["ping"] = _ping.request(url)
    return result


def emit(
    type: str,
    *,
    id: str | None = None,
    source: str | None = None,
    subject: str | None = None,
    data: str | None = None,
    from_: str | None = None,
    at: str | None = None,
    root: str | None = None,
) -> dict[str, Any]:
    """Say that something happened. Every job added with ``--on-event`` for it runs once.

    Returns at once: free jobs are started, and a busy one runs it at a later tick, so
    that needs the clock. ``type`` is what happened (``build.finished``). ``source`` (who
    says so) and ``id`` tell one event from another: the same two never run a job twice,
    so an event can be sent again. Without ``id`` every call is a new event. ``subject``
    is what it is about, and ``at`` (an ISO time) when it happened, if not now: a job's
    ``--grace`` counts from then.

    ``data`` (JSON) or ``from_`` (``--from``: a file of JSON, ``-`` for stdin) goes with
    it. A run finds the whole event in the JSON file named by ``$WHENTHEN_EVENT_FILE``,
    kept as long as its record. That text is the sender's: a task treats it as data.

    Exits 1 when a job's state could not take the event: send it again.
    """
    payload = None
    if data is not None or from_ is not None:
        try:
            payload = json.loads(_text_from(data, from_, what="the data"))
        except (ValueError, RecursionError) as e:
            raise core.JobError(f"the data of an event is JSON: {e}") from e
    try:
        happened = triggers.instant(at) if at else None
    except (ValueError, OverflowError) as e:
        raise core.JobError(f"--at is an ISO time; got {at!r}") from e
    result = Result(
        core.emit(
            type,
            id=id,
            source=source,
            subject=subject,
            data=payload,
            at=happened,
            root=root,
        )
    )
    if not result["jobs"]:
        result["note"] = f"no job here listens for {type!r}"
    late = any(job["status"] == "queued" for job in result["jobs"])
    if late and core.clock_heartbeat(root=root)["stale"]:
        result["note"] = (
            "no clock ticks here, so a queued event waits for the next emit: "
            "`whenthen clock install`"
        )
    if any(job["status"] == "refused" for job in result["jobs"]):
        result.exit_status = 1
    return result


def clock(
    action: str = "status",
    *,
    pin: bool = False,
    root: str | None = None,
    clock: Any = None,
) -> dict[str, Any]:
    """The clock that wakes whenthen each minute: ``status``, ``install`` or ``remove``.

    ``clock`` names which one (``cron``, ``launchd``, ``systemd``); without it, the one installed, and
    on a machine with none, the one that suits it. Installing one removes the others;
    ``remove`` with none named removes whichever is installed. ``pin`` (with
    ``install``) makes the clock run a copy of whenthen kept under the data root instead
    of the code that is installed, so that an edit in progress in a checkout (an editable
    install) cannot stop every job; ``whenthen clock install --pin`` again refreshes the copy.
    """
    if action not in ("status", "install", "remove"):
        raise core.JobError(
            f"the clock takes status, install or remove; got {action!r}"
        )
    if action != "status":
        core.refuse_inside_a_run("install or remove the clock")
    if pin and action != "install":
        raise core.JobError("--pin goes with install")
    if action == "install":
        return _install_clock(clock, root, pin=pin)
    if action == "remove" and clock is None:
        removed, warnings = _remove_clocks(root)
        done = {
            "installed": bool(warnings),
            "action": "removed" if removed else "unchanged",
            "removed": removed,
        }
        return {**done, "warnings": warnings} if warnings else done
    done = getattr(_clock_for(clock, root), action)()
    return {**done, **core.clock_heartbeat(root=root)} if action == "status" else done


def on_failure(
    *,
    command: str | None = None,
    streak: int | None = None,
    timeout: str | None = None,
    cwd: str | None = None,
    env: list[str] | None = None,
    env_file: str | None = None,
    off: bool = False,
    confirmed_by: str | None = None,
    reviewer: Any = None,
    root: str | None = None,
) -> dict[str, Any]:
    """Set, show or remove the command run when a job keeps failing, and when it works again.

    With no option: what is set, and the reports that are open. ``command`` is one
    program with its arguments (no shell syntax; ``{python}`` stands for the
    interpreter whenthen runs in), run once when a job has failed
    ``streak`` runs in a row (default 3; a job's own ``--on-failure-streak`` wins,
    and a job that runs once is reported at its first failure),
    once when that job next succeeds, and once if it is removed while failing. It
    reads what happened from its environment (``WHENTHEN_EVENT``, ``WHENTHEN_JOB``,
    ``WHENTHEN_STATUS``, ``WHENTHEN_STREAK``, ``WHENTHEN_SINCE``,
    ``WHENTHEN_LAST_LINE``, ``WHENTHEN_WHEN``, ``WHENTHEN_OWNER_REPO``). ``timeout``
    (default 2m) stops a report that hangs. ``env`` and ``env_file`` are as for
    ``add``: secrets go in the file. A command the risk floor marks (it deletes, sends,
    spends, runs inline code or an agent) is refused unless ``confirmed_by`` says who
    agreed to it, as for ``add``; the confirmation is kept with the setting. ``off`` removes the command; jobs then fail
    without a report, as before.

    Setting the command looks at every job at once, so one already failing is
    reported within a minute.
    """
    given = [command, streak, timeout, cwd, env, env_file]
    if off:
        if any(value is not None for value in given):
            raise core.JobError("--off removes the command; give nothing else with it")
        alerts.set_on_failure(None, root=root)
    elif command is not None:
        # `{python}` is the interpreter whenthen itself runs in, as in a vocabulary entry
        argv = [
            sys.executable if a == "{python}" else a
            for a in _split(command, what="--command")
        ]
        task = core.command_task(
            argv, cwd=cwd, env=_pairs(env, what="--env"), env_file=env_file
        )
        reasons = risk.review(task, root=root, reviewer=reviewer)
        confirmed_by = (confirmed_by or "").strip() or None
        if reasons and not confirmed_by:
            raise core.JobError(
                "this failure command needs a person's yes before it is stored: "
                + "; ".join(reasons)
                + ". Show them the exact command, and when they agree, set it again with --confirmed-by <who>"
            )
        alerts.set_on_failure(
            task,
            review={"reasons": reasons, "confirmed_by": confirmed_by}
            if reasons
            else None,
            streak=alerts.DFLT_STREAK if streak is None else streak,
            timeout_s=triggers.parse_duration(timeout).total_seconds()
            if timeout
            else alerts.DFLT_REPORT_TIMEOUT_S,
            root=root,
        )
        alerts.watch_all(root=root)
    elif any(value is not None for value in given):
        raise core.JobError(
            "say what to run with --command (the other options go with it)"
        )
    setting = alerts.on_failure_setting(root)
    store = alerts.alerts_store(root)
    result: dict[str, Any] = {
        "set": bool(setting),
        "command": core.describe_task(setting["task"]) if setting else None,
        "streak": setting.get("streak") if setting else None,
        "timeout_s": setting.get("timeout_s") if setting else None,
        "alerts": [store.get(name) for name in store if store.get(name)],
    }
    if setting and setting.get("review"):
        result["review"] = setting["review"]  # who agreed to a marked command
    if command is not None:
        result["warnings"] = _shell_warnings(shlex.split(command))
    return result


def report(
    name: str,
    *,
    event: str | None = None,
    root: str | None = None,
) -> dict[str, Any]:
    """Send the report that is waiting for a job now. The tick does this by itself.

    ``event`` (failing, recovered, removed) runs the ``on-failure`` command for a
    report made up from the job's latest runs, and records nothing: a trial by hand.
    The command is told it is a trial (``WHENTHEN_TRIAL=1``); the shipped GitHub
    command then only says what it would do. A command of your own that ignores the
    variable acts for real.
    """
    if event is None:
        return alerts.deliver(name, root=root)
    if event not in alerts.EVENTS:
        raise core.JobError(
            f"an event is one of {', '.join(alerts.EVENTS)}; got {event!r}"
        )
    job = core.get_job(name, root=root)
    found = alerts.health(
        core.iter_runs(name, root=root),
        since=job.get("created_at"),
        enough=core.KEEP_TRIED_RUNS,
    )
    made = {**alerts.make_alert(event, job, found, _now()), "trial": True}
    return alerts.deliver(name, root=root, alert=made)


def _declared_note(spec: dict[str, Any] | None) -> str:
    """``" (int, default 7)"`` for a declared parameter, nothing for a plain one."""
    if not spec:
        return ""
    default = f", default {spec['default']}" if "default" in spec else ""
    return f" ({spec['type']}{default})"


def intents(*, discover: bool = False, root: str | None = None) -> list[dict[str, Any]]:
    """The vocabulary: each intent's key, the phrases people use for it, its command and parameters.

    With ``discover``, what the installed packages offer instead (each entry new, the
    same as the stored one, or different), nothing stored: add one with
    ``intent-add --discovered KEY``.
    """
    if discover:
        return [
            {k: v for k, v in row.items() if k != "record"}
            | (
                {
                    "command": shlex.join(row["record"]["argv"]),
                    "description": row["record"]["description"],
                }
                if "record" in row
                else {}
            )
            for row in _intents.discover(root=root)
        ]
    rows = []
    for record in _intents.intents_store(root).values():
        takes = _intents.parameters(record["argv"], record.get("params"))
        rows.append({
            "key": record["key"],
            "phrases": record.get("phrases", []),
            "command": shlex.join(record["argv"]),
            "params": {
                name: (
                    ("required" if required else "optional")
                    + _declared_note((record.get("params") or {}).get(name))
                )
                for name, required in takes.items()
            },
            "description": record.get("description", ""),
            "cwd": record.get("cwd"),  # where it runs: a caller compares it with its own (#130)
            "contributed_by": record.get("contributed_by"),
        })  # fmt: skip
    return rows


def intent_add(
    key: str | None = None,
    *,
    command: str | None = None,
    phrase: list[str] | None = None,
    description: str = "",
    cwd: str | None = None,
    contributed_by: str | None = None,
    text: str | None = None,
    from_: str | None = None,
    discovered: str | None = None,
    replace: bool = False,
    root: str | None = None,
) -> dict[str, Any]:
    """Add an intent to the vocabulary, from flags or from a JSON document.

    ``discovered`` is the key of an entry an installed package offers (see
    ``intents --discover``): adding it is the explicit act that puts it in the vocabulary.

    ``command`` is a template: ``{name}`` is a required parameter, an argument that is
    exactly ``{name?}`` an optional one, ``{python}`` the interpreter running whenthen.
    The JSON document (how a package contributes its entry) is given as ``text``, or
    read from ``from_``: a file, or ``-`` for standard input.
    """
    core.refuse_inside_a_run("change the vocabulary")
    if discovered:
        offered = [
            row for row in _intents.discover(root=root) if row["key"] == discovered
        ]
        if len(offered) != 1:
            raise _intents.IntentError(
                f"no installed package offers exactly one intent {discovered!r}"
                if not offered
                else f"{len(offered)} installed packages offer {discovered!r}; add the one you mean with --from"
            )
        record = offered[0]["record"]
    elif text is not None or from_:
        try:
            given = json.loads(_text_from(text, from_, what="the intent"))
        except ValueError as e:
            raise _intents.IntentError(f"the intent is not a JSON document: {e}") from e
        if not isinstance(given, dict):
            raise _intents.IntentError("the intent document must be a JSON object")
        record = _intents.make_intent(
            key or given.get("key", ""),
            argv=given.get("argv")
            or _split(
                given.get("command", ""), what='"command"', error=_intents.IntentError
            ),
            phrases=given.get("phrases"),
            description=given.get("description", ""),
            cwd=given.get("cwd"),
            contributed_by=given.get("contributed_by"),
            params=given.get("params"),
        )
    else:
        if not key or not command:
            raise _intents.IntentError(
                "an intent needs a key and a --command (or --from a JSON document)"
            )
        record = _intents.make_intent(
            key,
            argv=_split(command, what="--command", error=_intents.IntentError),
            phrases=list(phrase or ()),
            description=description,
            cwd=cwd,
            contributed_by=contributed_by,
        )
    store = _intents.intents_store(root)
    if record["key"] in store and not replace:
        raise _intents.IntentError(
            f"an intent with the key {record['key']!r} exists; pass --replace to change it"
        )
    store[record["key"]] = record
    return record


def intent_rm(key: str, *, root: str | None = None) -> dict[str, Any]:
    """Remove an intent from the vocabulary. Jobs already made from it keep their command."""
    core.refuse_inside_a_run("change the vocabulary")
    _intents.get_intent(key, root=root)
    del _intents.intents_store(root)[key]
    return {"removed": key}


def script_put(
    name: str,
    *,
    text: str | None = None,
    from_: str | None = None,
    replace: bool = False,
    root: str | None = None,
) -> dict[str, Any]:
    """Store a script under the data root so a job can point at it.

    The script is given as ``text``, or read from ``from_``: a file, or ``-`` (the
    default) for standard input.

    For work that is more than one program with arguments: several steps, a pipe, a
    condition. The script must start with a ``#!`` line. It is stored executable and
    readable by its owner only.

    A job runs the script it was added with and no other. Changing a stored script
    needs ``replace``, and every job that used the old one then refuses to run until
    it is added again (``needs_re_adding`` lists them).
    """
    core.refuse_inside_a_run("store or change scripts")
    text = _text_from(text, from_, what="the script")
    if not text.startswith("#!"):
        raise core.JobError(
            "a script must start with a #! line (for example #!/bin/sh) so it can be run directly"
        )
    path = scripts_dir(root) / check_name(name, what="script name")
    if path.exists() and not replace:
        raise core.JobError(
            f"a script named {name!r} exists; pass --replace to change it (jobs using it must then be added again)"
        )
    jobs, _ = _read_jobs(
        root
    )  # read before writing: a damaged record must not stop half-way
    write_atomic(path, text if text.endswith("\n") else text + "\n", mode=0o700)
    digest = core.file_sha256(path)
    stale = sorted(
        job["name"]
        for job in jobs
        if job["task"]["argv"][0] == str(path)
        and job["task"].get("script_sha256") != digest
    )
    return {
        "script": name,
        "path": str(path),
        "sha256": digest,
        "needs_re_adding": stale,
        "use": f"whenthen add <job> --script {name} ...",
    }


def _resolve(ref: str):
    module_name, _, attr = ref.partition(":")
    if not module_name or not attr:
        raise core.JobError(
            f"a function is written package.module:function; got {ref!r}"
        )
    try:
        target: Any = importlib.import_module(module_name)
        for part in attr.split("."):
            target = getattr(target, part)
    except (ImportError, AttributeError) as e:
        raise core.JobError(f"cannot find {ref!r} from {sys.executable}: {e}") from e
    if not callable(target):
        raise core.JobError(f"{ref!r} is not callable")
    return target


def call(ref: str, *, kwargs: str | None = None, check: bool = False) -> Any:
    """Call a Python function (``package.module:function``) with JSON keyword arguments.

    What a job made with ``--call`` runs. An exception is the run's failure.
    ``check`` only finds the function and calls nothing.
    """
    try:
        given = json.loads(kwargs) if kwargs else {}
    except ValueError as e:
        raise core.JobError(f"--kwargs is not JSON: {e}") from e
    if not isinstance(given, dict):
        raise core.JobError("--kwargs must be a JSON object of keyword arguments")
    target = _resolve(ref)
    if check:
        return {"found": ref}
    result = target(**given)
    try:
        json.dumps(result)
    except TypeError:
        return repr(result)
    return result


def install_skills(
    *, home: list[str] | None = None, force: bool = False, dry_run: bool = False
) -> list[dict[str, Any]]:
    """Link the bundled skill and agent into Claude Code homes. Idempotent.

    ``home`` names one or more homes; by default every home on this machine
    (``~/.claude``, any ``~/.claude-*`` that has skills, ``$CLAUDE_CONFIG_DIR``).
    Something else already at a name is reported as ``conflict`` and left alone
    unless ``force``.
    """
    homes = [home] if isinstance(home, str) else list(home or ())
    return install_bundled(
        DATA, homes=homes or claude_homes(), force=force, dry_run=dry_run
    )


#: What whenthen does, as functions any surface may expose (a command line, an MCP
#: server, an HTTP service): the single list they are generated from.
verbs: list[Callable[..., Any]] = [
    add, ls, show, rm, pause, resume, run, runs, log, status,
    intents, intent_add, intent_rm, script_put, fire, emit,
]  # fmt: skip

#: Plumbing for the machine whenthen runs on. Command line only: these install or
#: remove an OS entry, run arbitrary importable code, or write into a Claude home.
machine_verbs: list[Callable[..., Any]] = [
    clock,
    tick,
    check,
    call,
    install_skills,
    on_failure,
    report,
    ping,
]

_dispatch_funcs = [*verbs, *machine_verbs]
