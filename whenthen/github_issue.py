"""A report command: one GitHub issue per failing job, closed when the job works again.

Set it as the installation's ``on-failure`` command::

    whenthen on-failure --command "{python} -m whenthen.github_issue" --confirmed-by me

It reads what happened from the environment :mod:`whenthen.alerts` gives it and talks
to GitHub through the ``gh`` command, which must be signed in for the user the clock
runs as.

- ``failing``: opens an issue in the job's repository (``--owner-repo`` on the job,
  else ``--repo`` here), or adds a comment when the job's issue is already open.
- ``recovered``, ``removed``: comments on that issue and closes it.

The issue is found again by a hidden marker in its body, made of the job's name and
the installation's random id, so running the command twice for the same event changes
nothing the second time, and two machines with a job of the same name keep two issues.

**What is written.** The job's name, its schedule, the status and the number of failed
runs. Never the command line, a path or the machine's name. The last line of the
job's log (and why a run was refused, when there is no log) is included only when the repository is private (``--last-line``), and
``--if-public owner/name`` sends the report for a public repository to another one
instead, with the declared repository named in the title.

A trial (``WHENTHEN_TRIAL=1``, from ``whenthen report <job> --event ...``) reads and
writes nothing on GitHub beyond looking up the repository and the job's issue: it
prints what it would do.

Exit status: 0 when done or when there was nothing to do, 1 when ``gh`` failed (the
tick tries again later), 2 when it was not started by whenthen.

>>> marker('nightly', installation='ab12cd34ef')
'<!-- whenthen: job=nightly installation=ab12cd34ef -->'
"""

from __future__ import annotations

from typing import Any
import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Mapping

#: Seconds one ``gh`` call may take. A report makes five calls at most, which must
#: fit in the report's own timeout (two minutes unless set otherwise).
GH_TIMEOUT_S = 20

#: Open issues by the signed-in user read to find a job's issue.
MAX_ISSUES_READ = 300

LAST_LINE_MODES = ("private", "always", "never")

Gh = Callable[..., "tuple[int, str]"]


class GhError(RuntimeError):
    """``gh`` could not do what was asked."""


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


def visibility(repo: str, *, gh: Gh) -> str | None:
    """``PUBLIC``, ``PRIVATE`` or ``INTERNAL``; ``None`` when GitHub did not say."""
    code, out = gh("repo", "view", repo, "--json", "visibility", "-q", ".visibility")
    answer = out.strip().upper() if code == 0 else ""
    return answer if answer in ("PUBLIC", "PRIVATE", "INTERNAL") else None


def find_issue(repo: str, mark: str, *, gh: Gh) -> dict[str, Any] | None:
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


def _code(text: str, *, limit: int = 300) -> str:
    """``text`` as one line in a Markdown code span that nothing inside it can close."""
    line = " ".join(text.split())[:limit]
    fence = "`" * (max((len(r) for r in re.findall("`+", line)), default=0) + 1)
    pad = " " if line.startswith("`") or line.endswith("`") else ""
    return f"{fence}{pad}{line}{pad}{fence}"


def _facts(event: Mapping[str, str], *, with_last_line: bool) -> str:
    lines = [f"- Status of the latest run: `{event['status'] or 'unknown'}`"]
    if event["streak"] not in ("", "0"):
        lines.append(f"- Failed runs in a row: {event['streak']}")
    if event["since"]:
        lines.append(f"- First of them started: {event['since']}")
    if event["when"]:
        lines.append(f"- Schedule: {event['when']}")
    if with_last_line and event["last_line"]:
        lines.append(f"- Last line of its log: {_code(event['last_line'])}")
    elif with_last_line and event.get("detail"):
        lines.append(f"- Why it failed: {_code(event['detail'])}")
    return "\n".join(lines)


def report(
    event: Mapping[str, str],
    *,
    repo: str | None = None,
    if_public: str | None = None,
    last_line: str = "private",
    gh: Gh = run_gh,
) -> str:
    """Bring GitHub in line with ``event``; return one line saying what was done.

    ``event`` has ``event``, ``job``, ``status``, ``streak``, ``since``, ``last_line``,
    ``when``, ``owner_repo``, ``installation`` and ``trial`` (see
    :func:`event_from_environment`). With ``trial`` set, nothing is written: the line
    says what would be.
    """
    job, declared = event["job"], event["owner_repo"] or repo
    trial = bool(event.get("trial"))
    would = "trial, nothing written: would have " if trial else ""
    if not declared:
        return f"{job}: the job declares no repository and no --repo was given: nothing written"
    seen = visibility(declared, gh=gh)
    target, prefix = declared, ""
    if if_public:
        if seen is None:
            # where to write depends on the answer: a guess could put it in the wrong place
            raise GhError(f"could not learn whether {declared} is public")
        if seen == "PUBLIC":
            target, prefix = if_public, f"[{declared}] "
            seen = visibility(target, gh=gh)
    # log text only where GitHub said the repository is private: anything else may be read widely
    shown = last_line == "always" or (last_line == "private" and seen == "PRIVATE")
    mark = marker(job, installation=event.get("installation") or "unknown")
    issue = find_issue(target, mark, gh=gh)
    look = (
        f"On the machine that runs it: `whenthen log {job}` and `whenthen runs {job}`."
    )
    if event["event"] == "failing":
        streak = streak_marker(event["since"] or "unknown")
        facts = _facts(event, with_last_line=shown)
        title = f"{prefix}Scheduled job {job} keeps failing"
        if issue is None:
            if trial:
                return f"{job}: {would}opened an issue in {target} titled {title!r}"
            body = (
                f"The scheduled job `{job}` keeps failing.\n\n{facts}\n\n{look}\n\n"
                "whenthen opened this issue, and closes it when the job next succeeds.\n\n"
                f"{mark}\n{streak}\n"
            )
            url = _ask(
                gh, "issue", "create", "-R", target, "--title", title,
                "--body-file", "-", input=body,
            )  # fmt: skip
            return f"{job}: opened {url.strip()}"
        if streak in issue["text"]:
            return f"{job}: issue #{issue['number']} in {target} already says so"
        if trial:
            return f"{job}: {would}commented on #{issue['number']} in {target}"
        _ask(
            gh, "issue", "comment", str(issue["number"]), "-R", target, "--body-file", "-",
            input=f"The job is failing again.\n\n{facts}\n\n{streak}\n",
        )  # fmt: skip
        return f"{job}: commented on #{issue['number']} in {target}"
    if issue is None:
        return f"{job}: no open issue in {target}: nothing to close"
    if trial:
        return f"{job}: {would}closed #{issue['number']} in {target}"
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
        "event", "job", "status", "streak", "since", "last_line", "detail", "when", "owner_repo",
        "installation", "trial",
    )  # fmt: skip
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
        help="when to include the last line of the job's log, or the reason of a run that left none (default: only in a private repository)",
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
