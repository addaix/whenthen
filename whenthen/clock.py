"""The clock: the one OS entry that wakes whenthen once a minute.

whenthen runs no daemon. Something outside it has to call ``whenthen tick`` every
minute; that something is the clock, and it is a seam. The implementation here is
cron: a single marked line in the user's crontab. Jobs are not cron lines. They are
records that the tick reads, which is why a one-off, an "every 90 minutes" and a
catch-up after sleep all work on a scheduler (cron) that offers none of them.

A clock is any object with ``install()``, ``remove()`` and ``status()`` returning a
JSON-ready dict. A launchd agent or a systemd user timer that runs the same
``tick`` command is a different clock behind the same three methods.

The line is self-contained on purpose: an absolute interpreter (cron resolves
nothing against the shell's ``PATH``), the data root pinned when it was set in the
installing environment (so the job reads the same records the installer wrote), and
nothing left on standard output or error (so cron sends no mail): a crash is appended
to a log, the ordinary result is discarded.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from .store import DATA_DIR_ENV, data_dir

#: The comment that marks whenthen's crontab line. Only a line carrying it is ever
#: replaced or removed; every other line of the crontab is left exactly as it was.
MARKER = "# whenthen:clock"

_NO_SUCH_TOOL = 127


class ClockError(RuntimeError):
    """The clock could not be read or written on this machine."""


def tick_command(*, python: str | None = None, root: str | os.PathLike | None = None) -> str:
    """The shell command the clock runs each minute.

    >>> print(tick_command(python='/usr/bin/python3', root='/data/wt'))
    WHENTHEN_DATA_DIR=/data/wt /usr/bin/python3 -m whenthen tick > /dev/null 2>> /data/wt/clock.log

    The tick's result is discarded (what ran is in the run records, and the tick
    leaves a heartbeat); only what it writes to stderr, a crash, reaches the log.
    """
    pinned = root or os.environ.get(DATA_DIR_ENV)
    log = data_dir(root) / "clock.log"
    prefix = f"{DATA_DIR_ENV}={shlex.quote(str(pinned))} " if pinned else ""
    return f"{prefix}{shlex.quote(python or sys.executable)} -m whenthen tick > /dev/null 2>> {shlex.quote(str(log))}"


def cron_line(*, python: str | None = None, root: str | os.PathLike | None = None) -> str:
    """whenthen's crontab line: every minute, the tick command, the marker.

    cron turns an unescaped ``%`` into a newline, so each one is escaped.
    """
    return f"* * * * * {tick_command(python=python, root=root).replace('%', chr(92) + '%')} {MARKER}"


def without_line(crontab: str) -> str:
    """``crontab`` with whenthen's line removed; every other line untouched.

    >>> without_line('0 1 * * * backup\\n* * * * * x # whenthen:clock\\n')
    '0 1 * * * backup\\n'
    """
    kept = [line for line in crontab.splitlines() if not line.rstrip().endswith(MARKER)]
    return "\n".join(kept) + "\n" if kept else ""


def with_line(crontab: str, line: str) -> str:
    """``crontab`` with whenthen's line replaced by (or appended as) ``line``."""
    return without_line(crontab) + line + "\n"


def find_line(crontab: str) -> str | None:
    """whenthen's line in ``crontab``, if it has one."""
    for line in crontab.splitlines():
        if line.rstrip().endswith(MARKER):
            return line
    return None


class CronClock:
    """The default clock: one marked line in the invoking user's crontab."""

    name = "cron"

    def __init__(self, *, python: str | None = None, root: str | os.PathLike | None = None):
        self.python = python or sys.executable
        self.root = root

    # The two methods below are the whole contact with the OS; a test replaces them.
    def read(self) -> str:
        """The user's crontab as text (empty when there is none)."""
        done = _run(["crontab", "-l"])
        if done.returncode == _NO_SUCH_TOOL:
            raise ClockError(
                "this machine has no `crontab` command, so the cron clock cannot be used here"
            )
        if done.returncode != 0:
            if "no crontab" in done.stderr.lower():
                return ""
            raise ClockError(f"could not read the crontab: {done.stderr.strip()}")
        return done.stdout

    def write(self, text: str) -> None:
        """Replace the user's crontab with ``text`` (remove it when ``text`` is empty)."""
        done = _run(["crontab", "-"], stdin=text) if text.strip() else _run(["crontab", "-r"])
        if done.returncode != 0 and not (not text.strip() and "no crontab" in done.stderr.lower()):
            raise ClockError(f"could not write the crontab: {done.stderr.strip()}")

    def line(self) -> str:
        """The line this clock would install."""
        return cron_line(python=self.python, root=self.root)

    def status(self) -> dict:
        """Whether the line is installed, and what it is."""
        try:
            found = find_line(self.read())
        except ClockError as e:
            return {"clock": self.name, "installed": False, "problem": str(e)}
        status = {"clock": self.name, "installed": found is not None, "line": found}
        if found is not None and found != self.line():
            status["note"] = "the installed line differs from the one this environment would write; `whenthen clock install` refreshes it"
        return status

    def install(self) -> dict:
        """Add or refresh the line. Idempotent; every other crontab line is kept."""
        current = self.read()
        wanted = self.line()
        action = "unchanged" if find_line(current) == wanted else "installed"
        if action == "installed":
            self.write(with_line(current, wanted))
        return {"clock": self.name, "installed": True, "line": wanted, "action": action}

    def remove(self) -> dict:
        """Remove the line. Idempotent; every other crontab line is kept."""
        current = self.read()
        had = find_line(current) is not None
        if had:
            self.write(without_line(current))
        return {"clock": self.name, "installed": False, "action": "removed" if had else "unchanged"}


def _run(argv: list[str], *, stdin: str | None = None) -> subprocess.CompletedProcess:
    """Run ``argv`` capturing text; a missing tool is exit 127, not an exception."""
    if shutil.which(argv[0]) is None:
        return subprocess.CompletedProcess(argv, _NO_SUCH_TOOL, "", f"{argv[0]}: not found")
    return subprocess.run(argv, input=stdin, capture_output=True, text=True, check=False)


def stamp_path(root: str | os.PathLike | None = None) -> Path:
    """Where the tick writes the time of its last run: the clock's heartbeat."""
    return data_dir(root) / "clock.json"
