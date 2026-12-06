"""Guards: checks a job must pass before its task starts, failing closed.

A guard looks at the job and the environment the task would get, and returns the
reason the run must not start (or ``None``). :func:`fire` records a refusal as a
failed run with that reason and starts nothing, so a refused run spends nothing.

The one guard today is ``subscription_only``, for jobs that run an agent
(``claude -p``) unwatched. Claude Code uses an API-key route, when one is reachable,
before the subscription login, and each run is then billed per token. The guard
refuses to start while any such route exists, confirms the login with
``claude auth status --json`` run under the job's own environment, and hands the task
an allowlisted environment, so that a key variable invented tomorrow cannot slip
through. It is on by default for a job whose program is ``claude``.

>>> check_env({'HOME': '/h', 'ANTHROPIC_API_KEY': 'x'})
['ANTHROPIC_API_KEY is set']
>>> sorted(worker_env({'HOME': '/h', 'PATH': '/bin', 'FOO': '1', 'CLAUDE_CODE_OAUTH_TOKEN': 't'}))
['CLAUDE_CODE_OAUTH_TOKEN', 'HOME', 'PATH']
>>> auth_verdict({'authMethod': 'claude.ai', 'subscriptionType': 'max'}, {})
>>> auth_verdict({'authMethod': 'oauth_token'}, {})
'the login is a token (oauth_token) but CLAUDE_CODE_OAUTH_TOKEN is not set: it is not the subscription'
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from functools import partial
from collections.abc import Callable, Mapping
from pathlib import Path

#: Environment variables that make Claude Code bill an API key or another provider.
ROUTE_VARS = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
)

#: A variable whose name looks like a provider route, whether or not it is listed above.
ROUTE_PATTERN = re.compile(
    r"^(ANTHROPIC_.*|CLAUDE_CODE_USE_.*|AWS_BEARER_TOKEN_BEDROCK|.*_API_KEY|.*_ACCESS_KEY.*|GOOGLE_APPLICATION_CREDENTIALS)$"
)

#: What a guarded task is allowed to see; everything else is dropped.
ALLOWED_ENV = (
    "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LC_ALL", "TMPDIR", "PATH", "TERM",
    "CLAUDE_CODE_OAUTH_TOKEN", "GH_TOKEN", "GITHUB_TOKEN",
)  # fmt: skip

#: Allowed by prefix: whenthen's own variables and the XDG folders.
ALLOWED_PREFIXES = ("WHENTHEN_", "XDG_")

#: The program names that count as an agent, for the default.
AGENT_PROGRAMS = ("claude",)

#: Seconds ``claude auth status`` may take.
STATUS_TIMEOUT_S = 30

_MANAGED_SETTINGS = (
    "/Library/Application Support/ClaudeCode/managed-settings.json",
    "/etc/claude-code/managed-settings.json",
)

Status = Callable[[Mapping[str, str], str | None], Mapping]


def is_route(name: str) -> bool:
    """Whether an environment variable name is an API-key (or other provider) route."""
    return name in ROUTE_VARS or bool(ROUTE_PATTERN.match(name))


def check_env(env: Mapping[str, str]) -> list[str]:
    """The route variables set in ``env``, as reasons (empty when there are none)."""
    return [f"{name} is set" for name in sorted(env) if is_route(name) and env[name]]


def worker_env(env: Mapping[str, str]) -> dict[str, str]:
    """``env`` cut down to the allowlist: a variable not named there never reaches the task."""
    return {
        k: v
        for k, v in env.items()
        if k in ALLOWED_ENV or k.startswith(ALLOWED_PREFIXES)
    }


def _json(path: Path) -> Mapping:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def check_files(env: Mapping[str, str], cwd: str | None) -> list[str]:
    """Routes configured in Claude Code's own files: settings (user, managed, project) and the stored key."""
    home = Path(env.get("HOME") or os.path.expanduser("~"))
    settings = [home / ".claude" / "settings.json", *map(Path, _MANAGED_SETTINGS)]
    if cwd:
        folder = Path(cwd) / ".claude"
        settings += [folder / "settings.json", folder / "settings.local.json"]
    reasons = []
    for path in settings:
        data = _json(path)
        if data.get("apiKeyHelper"):
            reasons.append(f"apiKeyHelper is set in {path}")
        configured = data.get("env")
        for name in sorted(configured if isinstance(configured, dict) else ()):
            if is_route(name):
                reasons.append(f"{name} is set under env in {path}")
    if _json(home / ".claude.json").get("primaryApiKey"):
        reasons.append(f"a console key (primaryApiKey) is stored in {home}/.claude.json")
    return reasons


def auth_verdict(status: Mapping, env: Mapping[str, str]) -> str | None:
    """Why ``claude auth status --json`` does not show the subscription (``None``: it does).

    ``ANTHROPIC_AUTH_TOKEN`` and ``CLAUDE_CODE_OAUTH_TOKEN`` both report
    ``oauth_token``, so a token login counts only when the environment holds the
    latter (the former is refused by :func:`check_env`).
    """
    method = status.get("authMethod")
    if method == "claude.ai":
        if status.get("subscriptionType"):
            return None
        return "logged in with claude.ai but no subscription is shown"
    if method == "oauth_token":
        if env.get("CLAUDE_CODE_OAUTH_TOKEN") and not env.get("ANTHROPIC_AUTH_TOKEN"):
            return None
        return "the login is a token (oauth_token) but CLAUDE_CODE_OAUTH_TOKEN is not set: it is not the subscription"
    return f"the login is not the subscription (authMethod: {method!r})"


def claude_status(
    env: Mapping[str, str], cwd: str | None, *, program: str = "claude"
) -> Mapping:
    """``claude auth status --json`` run under ``env``; ``{}`` when it cannot be read."""
    try:
        done = subprocess.run(
            [program, "auth", "status", "--json"],
            env=dict(env), cwd=cwd or env.get("HOME"), capture_output=True,
            text=True, timeout=STATUS_TIMEOUT_S, stdin=subprocess.DEVNULL,
        )  # fmt: skip
        found = json.loads(done.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}
    return found if isinstance(found, dict) else {}


def is_agent(task: Mapping) -> bool:
    """Whether the task's program is an agent (what ``subscription_only`` defaults on for)."""
    return os.path.basename(task["argv"][0]) in AGENT_PROGRAMS


def wants_subscription_only(job: Mapping) -> bool:
    """The job's ``subscription_only`` policy: its own value, else on for an agent program."""
    explicit = job["policy"].get("subscription_only")
    return is_agent(job["task"]) if explicit is None else bool(explicit)


def require_subscription(
    env: Mapping[str, str], *, cwd: str | None = None, status: Status = claude_status
) -> str | None:
    """Why this ``env`` may not run an agent on the subscription, or ``None`` when it may.

    ``status`` (default: run ``claude auth status --json``) is the seam for tests and for another agent's login check.
    """
    reasons = check_env(env) or check_files(env, cwd)
    if reasons:
        return "; ".join(reasons)
    return auth_verdict(status(worker_env(env), cwd), env)


def refusal(
    job: Mapping, env: Mapping[str, str], *, status: Status | None = None
) -> tuple[str | None, dict[str, str]]:
    """``(reason, env)``: the reason the job may not start (or ``None``), and the env it gets.

    A job without the ``subscription_only`` policy gets its environment back as it was.
    """
    if not wants_subscription_only(job):
        return None, dict(env)
    task = job["task"]
    reason = require_subscription(
        env,
        cwd=task.get("cwd"),
        status=status or partial(claude_status, program=task["argv"][0]),
    )
    kept = worker_env(env)
    return (f"subscription_only refused the run: {reason}" if reason else None), kept
