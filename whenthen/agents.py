"""Agent tasks: a headless agent run described by what matters, not by a hand-built command line.

``whenthen add --agent "<prompt>"`` builds the command for one agent program (a *runner*,
one entry in :data:`RUNNERS`; the first is ``claude -p``) with defaults that are safe
unattended: a permission mode that denies instead of asking, an explicit read-only tool
allowlist, a spend cap and a time limit. The task is stored as the ordinary command it
builds (so the tick, the guards and the risk floor see what will run), marked with
``task["agent"]`` so that a finished run's result is read into its run record.

What a measured run does (Claude Code 2.1.x, one trivial prompt, 6 Dec 2026):

- ``--output-format json`` prints one JSON object on standard output with ``type:
  "result"``, ``is_error``, ``subtype``, ``terminal_reason``, ``num_turns``,
  ``total_cost_usd`` and, when it finished, ``result`` (the final message).
- At the spend cap the run ends with ``is_error: true``, ``subtype:
  "error_max_budget_usd"`` and exit status 1. The cap is checked after a turn, so a run
  can spend more than it (0.27 USD against a cap of 0.01, and 1.85 USD against a cap of 1 on another run): it is a brake, not a limit.
- ``--allowedTools`` only *adds* permissions: with an allow rule such as ``Bash(**)`` in
  the user's settings, a run started with ``--allowedTools Read`` still ran a shell
  command (measured). What restricts the run is ``--tools`` (the built-in tools that
  exist at all) together with ``--strict-mcp-config`` (no connector servers): with both,
  the agent reported it had no shell and only ``Read``. So both are always passed.
- ``--allowedTools "Bash(git status)"`` with ``--tools Bash`` still let a run use any
  shell command while the user's settings held ``Bash(**)``: the pattern does not narrow
  what a user rule allows. With ``--setting-sources project`` (user settings, their hooks
  and their rules are not read) the same run was refused ``ls`` and the refusal is in
  ``permission_denials``. ``--disable-slash-commands`` drops skills. Settings of the
  job's own working folder still apply, as they do for the owner there.
- A trivial prompt cost about 0.3 to 0.4 USD at list price, mostly the start-up context
  (on a subscription this is allowance, not a bill).

Which credential pays is not a field of the task: the ``subscription_only`` guard
(:mod:`whenthen.guards`) is on for every agent job and refuses to start while an API key
could be used.

>>> argv = claude_argv('summarise the inbox', tools=['Read'], budget_usd=0.5, program='claude')
>>> argv[:4], argv[argv.index('--allowedTools') + 1], argv[argv.index('--tools') + 1]
(['claude', '-p', 'summarise the inbox', '--output-format'], 'Read', 'Read')
>>> '--strict-mcp-config' in argv
True
>>> read_result('noise\\n{"type": "result", "is_error": false, "result": "done", "total_cost_usd": 0.1, "num_turns": 2}')['message']
'done'
"""

from __future__ import annotations

import json
import re
import shutil
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .errors import WhenthenError

#: Tools an agent job may use unless the job names others: read-only ones.
DFLT_TOOLS = ("Read", "Grep", "Glob")

#: The spend cap of a job that names none, in dollars at list price.
DFLT_BUDGET_USD = 2.0

#: The time limit of an agent job that names none, in seconds.
DFLT_TIMEOUT_S = 1800

#: The longest final message kept in a run record, in characters.
MAX_MESSAGE_CHARS = 4000

#: ``--permission-mode`` values under which a tool that is not allowed is denied, not asked about.
UNATTENDED_MODES = ("dontAsk",)


class AgentError(WhenthenError, ValueError):
    """An agent task cannot be built."""


def _check_tools(tools: Sequence[str]) -> None:
    """Refuse a tool entry that would widen the run: ``default``, ``*``, an empty name, a connector tool."""
    for tool in tools:
        name = tool.split("(")[0].strip()
        if (
            not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name)
            or name.lower() == "default"
        ):
            raise AgentError(
                f"{tool!r} is not a tool name an unattended run may be given"
            )
        if name.startswith("mcp__"):
            raise AgentError(
                f"{tool!r}: an agent job has no connectors (--strict-mcp-config)"
            )


def split_tools(text: str) -> list[str]:
    """``Read,Bash(git log:*, x)`` -> ``['Read', 'Bash(git log:*, x)']``: commas inside parentheses stay."""
    parts, depth, current = [], 0, ""
    for ch in text:
        depth += ch == "("
        depth -= ch == ")"
        if ch == "," and depth <= 0:
            parts.append(current)
            current = ""
        else:
            current += ch
    return [p.strip() for p in [*parts, current] if p.strip()]


def _base_names(tools: Sequence[str]) -> list[str]:
    """``Bash(git log:*)`` -> ``Bash``: ``--tools`` takes names; the allowlist keeps the narrower pattern."""
    return list(dict.fromkeys(t.split("(")[0].strip() for t in tools))


def claude_argv(
    prompt: str,
    *,
    tools: Sequence[str] = DFLT_TOOLS,
    budget_usd: float = DFLT_BUDGET_USD,
    model: str | None = None,
    name: str | None = None,
    program: str | None = None,
) -> list[str]:
    """The ``claude -p`` command for ``prompt``: JSON output, deny-by-default, an allowlist and a cap."""
    _check_tools(tools)
    program = program or shutil.which("claude")
    if not program:
        raise AgentError(
            "`claude` was not found on the PATH; install Claude Code, or pass its full path as the program"
        )
    argv = [
        program, "-p", prompt, "--output-format", "json",
        "--permission-mode", UNATTENDED_MODES[0],
        "--tools", ",".join(_base_names(tools)),
        "--allowedTools", ",".join(tools),
        "--strict-mcp-config",
        "--setting-sources", "project",
        "--disable-slash-commands",
        "--max-budget-usd", f"{budget_usd:g}",
    ]  # fmt: skip
    if model:
        argv += ["--model", model]
    if name:
        argv += ["--name", name]  # the session is saved under it, and can be resumed
    return argv


def read_result(text: str) -> dict[str, Any] | None:
    """The result object a run printed: its message (cut), cost, turns, and how it ended."""
    for line in reversed(text.strip().splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            found = json.loads(line)
        except ValueError:
            continue
        if isinstance(found, dict) and found.get("type") == "result":
            message = found.get("result")
            return {
                "message": message[:MAX_MESSAGE_CHARS]
                if isinstance(message, str)
                else None,
                "is_error": bool(found.get("is_error")),
                "subtype": found.get("subtype"),
                "terminal_reason": found.get("terminal_reason"),
                "turns": found.get("num_turns"),
                "cost_usd": found.get("total_cost_usd"),
                "errors": found.get("errors") or [],
                **({"session_id": sid} if (sid := found.get("session_id")) else {}),
            }
    return None


def claude_one_run(argv: Sequence[str]) -> tuple[list[str], dict[str, str]]:
    """The command for one run, with a session id chosen before it starts.

    A run stopped before it prints a result can then still be found and resumed.

    >>> argv, facts = claude_one_run(['claude', '-p', 'x'])
    >>> argv[-2:] == ['--session-id', facts['session_id']]
    True
    """
    session_id = str(uuid.uuid4())
    return [*argv, "--session-id", session_id], {"session_id": session_id}


@dataclass(frozen=True)
class Runner:
    """One agent program: how its command is built, and how its output is read.

    ``argv`` builds the stored command (it is passed the job's ``name``); ``one_run``
    turns it into the command of a single run and says what to record before it starts.
    """

    argv: Callable[..., list[str]]
    result: Callable[[str], dict[str, Any] | None]
    one_run: Callable[[Sequence[str]], tuple[list[str], dict[str, str]]] = lambda argv: (
        list(argv),
        {},
    )


#: The agent programs a task can name, by the name stored in ``task["agent"]["runner"]``.
RUNNERS: dict[str, Runner] = {
    "claude": Runner(claude_argv, read_result, claude_one_run)
}


def build(
    prompt: str,
    *,
    runner: str = "claude",
    tools: Sequence[str] | None = None,
    budget_usd: float | None = None,
    model: str | None = None,
    name: str | None = None,
) -> tuple[list[str], dict[str, Any]]:
    """``(argv, marker)``: the command for a prompt, and what to put under ``task["agent"]``."""
    if runner not in RUNNERS:
        raise AgentError(
            f"no agent runner named {runner!r}; there is: {', '.join(RUNNERS)}"
        )
    if not prompt.strip():
        raise AgentError("the agent's prompt is empty")
    if budget_usd is not None and budget_usd <= 0:
        raise AgentError("the spend cap is a positive number of dollars")
    argv = RUNNERS[runner].argv(
        prompt,
        tools=tuple(tools) if tools else DFLT_TOOLS,
        budget_usd=budget_usd or DFLT_BUDGET_USD,
        model=model,
        name=name,
    )
    return argv, {"runner": runner}


def one_run(task: Mapping[str, Any]) -> tuple[Mapping[str, Any], dict[str, str]]:
    """``(task, facts)`` for a single run of ``task``; a task that is not an agent's is returned as is."""
    marker = task.get("agent")
    if not marker or marker.get("runner") not in RUNNERS:
        return task, {}
    argv, facts = RUNNERS[marker["runner"]].one_run(task["argv"])
    return {**task, "argv": argv}, facts


def read_run(task: Mapping[str, Any], log_text: str) -> dict[str, Any] | None:
    """The result of a finished agent run, read from its log; ``None`` for a task that is not an agent's."""
    marker = task.get("agent")
    if not marker or marker.get("runner") not in RUNNERS:
        return None
    return RUNNERS[marker["runner"]].result(log_text)


def current(task: Mapping[str, Any]) -> Mapping[str, Any]:
    """The task with its command rebuilt to today's safe defaults (a task that is not an agent's is returned as is).

    The prompt, tools, spend cap, model and session name are read back from the command stored when the job
    was added, so a fix to the defaults reaches jobs added before it. The program's path is kept.
    A command that cannot be rebuilt (tools refused today) comes back with ``refused``, the
    reason :func:`whenthen.core.fire` records instead of running it.
    """
    marker = task.get("agent")
    argv = list(task.get("argv") or [])
    if not marker or marker.get("runner") != "claude" or "-p" not in argv:
        return task

    def after(flag: str) -> str | None:
        return argv[argv.index(flag) + 1] if flag in argv[:-1] else None

    try:
        rebuilt = claude_argv(
            argv[argv.index("-p") + 1],
            tools=split_tools(after("--allowedTools") or "") or DFLT_TOOLS,
            budget_usd=float(after("--max-budget-usd") or DFLT_BUDGET_USD),
            model=after("--model"),
            name=after("--name"),
            program=argv[0],
        )
    except (ValueError, AgentError) as e:
        # fail closed: the stored command lacks today's restrictions, so it does not run
        return {**task, "refused": (
            f"the agent job's command could not be rebuilt with today's safe flags ({e}), "
            "so it was not run: add the job again with tools that are allowed"
        )}  # fmt: skip
    return {**task, "argv": rebuilt}
