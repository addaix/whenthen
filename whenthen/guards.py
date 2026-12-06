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

>>> check_env({'HOME': '/h', 'ANTHROPIC_API_KEY': 'x', 'OPENAI_API_KEY': 'y'})
['ANTHROPIC_API_KEY is set']
>>> sorted(worker_env({'HOME': '/h', 'PATH': '/bin', 'FOO': '1', 'CLAUDE_CODE_OAUTH_TOKEN': 't'}))
['CLAUDE_CODE_OAUTH_TOKEN', 'HOME', 'PATH']
>>> auth_verdict({'authMethod': 'claude.ai', 'subscriptionType': 'max'}, {})
>>> auth_verdict({'authMethod': 'oauth_token'}, {})
'the login is a token (oauth_token) but CLAUDE_CODE_OAUTH_TOKEN is not set: it is not the subscription'
"""

from __future__ import annotations

from typing import Any
import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable, Collection, Mapping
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

#: A variable named like one Claude Code reads to reach a provider, listed above or not.
#: Other keys (an MCP server's, another provider's) are not routes: the allowlist drops them.
ROUTE_PATTERN = re.compile(
    r"^(ANTHROPIC_.*(KEY|TOKEN|URL|BEARER|FOUNDRY).*|CLAUDE_CODE_USE_.*|AWS_BEARER_TOKEN_BEDROCK)$"
)

#: What a guarded task is allowed to see; everything else is dropped.
ALLOWED_ENV = (
    "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LC_ALL", "TMPDIR", "PATH", "TERM",
    "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR", "GH_TOKEN", "GITHUB_TOKEN",
)  # fmt: skip

#: Allowed by prefix: whenthen's own variables and the XDG folders.
ALLOWED_PREFIXES = ("WHENTHEN_", "XDG_")

#: The words that make a command an agent run, for the default: any of its parts named so.
AGENT_PROGRAMS = ("claude", "claude-code")

#: Seconds ``claude auth status`` may take.
STATUS_TIMEOUT_S = 30

_MANAGED_SETTINGS = (
    "/Library/Application Support/ClaudeCode/managed-settings.json",
    "/etc/claude-code/managed-settings.json",
)

Status = Callable[[Mapping[str, str], str | None], Mapping[str, Any]]


def is_route(name: str) -> bool:
    """Whether an environment variable name is an API-key (or other provider) route."""
    return name in ROUTE_VARS or bool(ROUTE_PATTERN.match(name))


def check_env(env: Mapping[str, str]) -> list[str]:
    """The route variables set in ``env``, as reasons (empty when there are none)."""
    return [f"{name} is set" for name in sorted(env) if is_route(name) and env[name]]


def worker_env(
    env: Mapping[str, str], *, extra: Collection[str] = ()
) -> dict[str, str]:
    """``env`` cut down to the allowlist: a variable not named there never reaches the task.

    ``extra`` names variables the job was configured with on purpose; a route is never
    kept, whoever asked.
    """
    return {
        k: v
        for k, v in env.items()
        if (k in ALLOWED_ENV or k.startswith(ALLOWED_PREFIXES) or k in extra)
        and not is_route(k)
    }


def _read(path: Path) -> tuple[Mapping[str, Any], str | None]:
    """A JSON file as a dict, and the problem with it (a file that is there but cannot be read)."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}, None
    except OSError as e:
        return (
            {},
            f"{path} cannot be read ({e.strerror or e}), so what it sets is unknown",
        )
    try:
        found = json.loads(text)
    except ValueError:
        return {}, f"{path} is not valid JSON, so what it sets is unknown"
    return (found, None) if isinstance(found, dict) else ({}, None)


def check_files(
    env: Mapping[str, str],
    cwd: str | None,
    *,
    managed: Collection[str] | None = None,
) -> list[str]:
    """Routes configured in Claude Code's own files: settings (user, managed, project) and the stored key.

    The folder is ``CLAUDE_CONFIG_DIR`` when the job sets it, else ``~/.claude``; a
    project is the job's folder, which is ``$HOME`` when it has none (as ``run_command``).
    A file that is there but unreadable is a reason too: what it sets is unknown.
    """
    home = Path(env.get("HOME") or os.path.expanduser("~"))
    config = Path(env.get("CLAUDE_CONFIG_DIR") or home / ".claude")
    project = Path(cwd or home) / ".claude"
    settings = [
        config / "settings.json",
        *map(Path, _MANAGED_SETTINGS if managed is None else managed),
        project / "settings.json",
        project / "settings.local.json",
    ]
    reasons = []
    for path in settings:
        data, problem = _read(path)
        if problem:
            reasons.append(problem)
        if data.get("apiKeyHelper"):
            reasons.append(f"apiKeyHelper is set in {path}")
        if data.get("forceLoginMethod") == "console":
            reasons.append(f"forceLoginMethod is console in {path}")
        configured = data.get("env")
        for name in sorted(configured if isinstance(configured, dict) else ()):
            if is_route(name):
                reasons.append(f"{name} is set under env in {path}")
    stored = (
        config / ".claude.json"
        if env.get("CLAUDE_CONFIG_DIR")
        else home / ".claude.json"
    )
    data, problem = _read(stored)
    if problem:
        reasons.append(problem)
    if data.get("primaryApiKey"):
        reasons.append(f"a console key (primaryApiKey) is stored in {stored}")
    return reasons


def auth_verdict(status: Mapping[str, Any], env: Mapping[str, str]) -> str | None:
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
    env: Mapping[str, str], cwd: str | None, *, program: str | None = None
) -> Mapping[str, Any]:
    """``claude auth status --json`` run under ``env``; ``{}`` when it cannot be read.

    ``program`` is the ``claude`` to ask; by default the one on the job's ``PATH``. It is
    never the job's own program, which may be a script that does something else.
    """
    program = program or shutil.which("claude", path=env.get("PATH")) or "claude"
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


def is_agent(task: Mapping[str, Any]) -> bool:
    """Whether the command runs an agent: any part of it is named ``claude`` (``env claude -p``, ``timeout 9 claude``)."""
    return any(
        os.path.basename(str(part)).casefold() in AGENT_PROGRAMS
        for part in task["argv"]
    )


def wants_subscription_only(job: Mapping[str, Any]) -> bool:
    """The job's ``subscription_only`` policy: its own value, else on for an agent."""
    explicit = job["policy"].get("subscription_only")
    return is_agent(job["task"]) if explicit is None else bool(explicit)


def require_subscription(
    env: Mapping[str, str],
    *,
    cwd: str | None = None,
    status: Status = claude_status,
    managed: Collection[str] | None = None,
) -> str | None:
    """Why this ``env`` may not run an agent on the subscription, or ``None`` when it may.

    ``status`` (default: run ``claude auth status --json``) is the seam for tests and
    for another agent's login check; ``managed`` the places managed settings live.
    """
    reasons = check_env(env) or check_files(env, cwd, managed=managed)
    if reasons:
        return "; ".join(reasons)
    return auth_verdict(status(dict(env), cwd), env)


def refusal(
    job: Mapping[str, Any], env: Mapping[str, str], *, status: Status | None = None
) -> str | None:
    """The reason the job may not start, or ``None`` (also when the job has no such policy)."""
    if not wants_subscription_only(job):
        return None
    reason = require_subscription(
        env, cwd=job["task"].get("cwd"), status=status or claude_status
    )
    return f"subscription_only refused the run: {reason}" if reason else None


def job_env(job: Mapping[str, Any], env: Mapping[str, str]) -> dict[str, str]:
    """The environment the job's task gets: ``env``, cut to the allowlist when the guard is on.

    What the job was configured with on purpose (its ``env`` and ``env_file``) is kept.
    """
    if not wants_subscription_only(job):
        return dict(env)
    task = job["task"]
    return worker_env(env, extra=set(task.get("env") or ()) | _file_names(task))


def _file_names(task: Mapping[str, Any]) -> set[str]:
    """The names an environment file sets (``NAME=value`` lines, ``export`` allowed)."""
    if not task.get("env_file"):
        return set()
    try:
        lines = Path(task["env_file"]).read_text(encoding="utf-8").splitlines()
    except OSError:
        return set()
    return {
        line.strip().removeprefix("export ").partition("=")[0].strip()
        for line in lines
        if "=" in line and not line.strip().startswith("#")
    }
