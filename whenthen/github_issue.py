"""A report command: one GitHub issue per failing job, closed when the job works again.

Set it as the installation's ``on-failure`` command::

    whenthen on-failure --command "python -m whenthen.github_issue"

It reads what happened from the environment :mod:`whenthen.alerts` gives it and talks
to GitHub through the ``gh`` command, which must be signed in for the user the clock
runs as.

- ``failing``: opens an issue in the job's repository (``--owner-repo`` on the job,
  else ``--repo`` here), or adds a comment when the job's issue is already open.
- ``recovered``, ``removed``: comments on that issue and closes it.

The issue is found again by a hidden marker in its body, made of the job's name and a
hash that tells this installation from another, so running the command twice for the
same event changes nothing the second time.

**What is written.** The job's name, its schedule, the status and the number of failed
runs. Never the command line, a path or the machine's name. The last line of the
job's log is included only when the repository is not public (``--last-line``), and
``--if-public owner/name`` sends the report for a public repository to another one
instead, with the declared repository named in the title.

Exit status: 0 when done or when there was nothing to do, 1 when ``gh`` failed (the
tick tries again later).

>>> marker('nightly', installation='ab12cd34ef')
'<!-- whenthen: job=nightly installation=ab12cd34ef -->'
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import subprocess
import sys
from collections.abc import Callable, Mapping

from .store import data_dir

#: Seconds one ``gh`` call may take.
GH_TIMEOUT_S = 40

#: Open issues by the signed-in user read to find a job's issue.
MAX_ISSUES_READ = 300

LAST_LINE_MODES = ("private", "always", "never")

Gh = Callable[..., "tuple[int, str]"]


class GhError(RuntimeError):
    """``gh`` could not do what was asked."""


def installation_id(root: str | os.PathLike | None = None) -> str:
    """A short hash of this machine's name and data directory: tells installations apart, names neither."""
    seed = f"{socket.gethostname()}\0{data_dir(root)}"
    return hashlib.sha256(seed.encode()).hexdigest()[:10]


def marker(job: str, *, installation: str) -> str:
    """The hidden line that marks a job's issue."""
    return f"<!-- whenthen: job={job} installation={installation} -->"


def streak_marker(since: str) -> str:
    """The hidden line that marks what was written about one streak of failures."""
    return f"<!-- whenthen: streak-since={since} -->"


def run_gh(*args: str, input: str | None = None) -> tuple[int, str]:
    """Run ``gh`` and return ``(exit status, stdout or the error text)``. The one outside contact."""
    try:
        done = subprocess.run(
            ["gh", *args], input=input, capture_output=True, text=True,
            timeout=GH_TIMEOUT_S, check=False,
        )  # fmt: skip
    except FileNotFoundError:
        return 127, "the gh command is not on the PATH this report runs with"
    except subprocess.TimeoutExpired:
        return 124, f"gh did not answer in {GH_TIMEOUT_S} s"
    return done.returncode, done.stdout if done.returncode == 0 else done.stderr.strip()


def _ask(gh: Gh, *args: str, input: str | None = None) -> str:
    code, out = gh(*args, input=input)
    if code != 0:
        raise GhError(f"gh {' '.join(args[:2])} failed ({code}): {out[:300]}")
    return out


def is_public(repo: str, *, gh: Gh) -> bool:
    """Whether ``repo`` is public. Unknown counts as public: the careful answer."""
    code, out = gh("repo", "view", repo, "--json", "visibility", "-q", ".visibility")
    return code != 0 or out.strip().upper() == "PUBLIC"


def find_issue(repo: str, mark: str, *, gh: Gh) -> dict | None:
    """The open issue in ``repo`` whose body carries ``mark``, with its comments."""
    listed = json.loads(
        _ask(
            gh,
            "issue",
            "list",
            "-R",
            repo,
            "--state",
            "open",
            "--author",
            "@me",
            "--limit",
            str(MAX_ISSUES_READ),
            "--json",
            "number,body",
        )  # fmt: skip
        or "[]"
    )
    for issue in listed:
        if mark in (issue.get("body") or ""):
            seen = json.loads(
                _ask(
                    gh,
                    "issue",
                    "view",
                    str(issue["number"]),
                    "-R",
                    repo,
                    "--json",
                    "number,body,comments",
                )  # fmt: skip
            )
            texts = [seen.get("body") or ""] + [
                c.get("body") or "" for c in seen.get("comments") or []
            ]
            return {"number": seen["number"], "text": "\n".join(texts)}
    return None


def _facts(event: Mapping[str, str], *, with_last_line: bool) -> str:
    lines = [f"- Status of the latest run: `{event['status'] or 'unknown'}`"]
    if event["streak"] not in ("", "0"):
        lines.append(f"- Failed runs in a row: {event['streak']}")
    if event["since"]:
        lines.append(f"- First of them started: {event['since']}")
    if event["when"]:
        lines.append(f"- Schedule: {event['when']}")
    if with_last_line and event["last_line"]:
        lines.append(f"- Last line of its log: `{event['last_line'][:300]}`")
    return "\n".join(lines)


def report(
    event: Mapping[str, str],
    *,
    repo: str | None = None,
    if_public: str | None = None,
    last_line: str = "private",
    gh: Gh = run_gh,
    installation: str | None = None,
) -> str:
    """Bring GitHub in line with ``event``; return one line saying what was done.

    ``event`` has ``event``, ``job``, ``status``, ``streak``, ``since``, ``last_line``,
    ``when`` and ``owner_repo`` (see :func:`event_from_environment`).
    """
    job, declared = event["job"], event["owner_repo"] or repo
    if not declared:
        return f"{job}: the job declares no repository and no --repo was given: nothing written"
    public = is_public(declared, gh=gh)
    target, prefix = declared, ""
    if public and if_public:
        target, prefix = if_public, f"[{declared}] "
        public = is_public(target, gh=gh)
    shown = last_line == "always" or (last_line == "private" and not public)
    mark = marker(job, installation=installation or installation_id())
    issue = find_issue(target, mark, gh=gh)
    look = (
        f"On the machine that runs it: `whenthen log {job}` and `whenthen runs {job}`."
    )
    if event["event"] == "failing":
        streak = streak_marker(event["since"] or "unknown")
        facts = _facts(event, with_last_line=shown)
        if issue is None:
            body = (
                f"The scheduled job `{job}` keeps failing.\n\n{facts}\n\n{look}\n\n"
                "whenthen opened this issue, and closes it when the job next succeeds.\n\n"
                f"{mark}\n{streak}\n"
            )
            url = _ask(
                gh, "issue", "create", "-R", target, "--title",
                f"{prefix}Scheduled job {job} keeps failing", "--body-file", "-",
                input=body,
            )  # fmt: skip
            return f"{job}: opened {url.strip()}"
        if streak in issue["text"]:
            return f"{job}: issue #{issue['number']} in {target} already says so"
        _ask(
            gh, "issue", "comment", str(issue["number"]), "-R", target, "--body-file", "-",
            input=f"The job is failing again.\n\n{facts}\n\n{streak}\n",
        )  # fmt: skip
        return f"{job}: commented on #{issue['number']} in {target}"
    if issue is None:
        return f"{job}: no open issue in {target}: nothing to close"
    said = (
        "The job was removed from the schedule."
        if event["event"] == "removed"
        else "The job ran and ended ok."
    )
    _ask(
        gh, "issue", "close", str(issue["number"]), "-R", target, "--comment",
        f"{said} Closing.",
    )  # fmt: skip
    return f"{job}: closed #{issue['number']} in {target}"


def event_from_environment(env: Mapping[str, str]) -> dict[str, str]:
    """The event the report command was started for, read from ``WHENTHEN_*``."""
    names = (
        "event",
        "job",
        "status",
        "streak",
        "since",
        "last_line",
        "when",
        "owner_repo",
    )
    return {name: env.get(f"WHENTHEN_{name.upper()}", "") for name in names}


def main(
    argv: list[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    gh: Gh = run_gh,
) -> int:
    """The command: read the event from the environment, write it to GitHub."""
    parser = argparse.ArgumentParser(
        prog="python -m whenthen.github_issue",
        description="Open, update or close the GitHub issue of a failing whenthen job.",
    )
    parser.add_argument(
        "--repo", help="owner/name for jobs that declare no repository of their own"
    )
    parser.add_argument(
        "--if-public", metavar="OWNER/NAME",
        help="write here instead when the job's repository is public",
    )  # fmt: skip
    parser.add_argument(
        "--last-line", choices=LAST_LINE_MODES, default="private",
        help="when to include the last line of the job's log (default: only in a repository that is not public)",
    )  # fmt: skip
    args = parser.parse_args(argv)
    event = event_from_environment(os.environ if env is None else env)
    if event["event"] not in ("failing", "recovered", "removed") or not event["job"]:
        print(
            "this command is run by whenthen (`whenthen on-failure`): WHENTHEN_EVENT and WHENTHEN_JOB are not set",
            file=sys.stderr,
        )
        return 2
    try:
        print(
            report(
                event,
                repo=args.repo,
                if_public=args.if_public,
                last_line=args.last_line,
                gh=gh,
            )  # fmt: skip
        )
    except (GhError, ValueError) as e:
        print(f"{event['job']}: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
