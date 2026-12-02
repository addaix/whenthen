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

import hashlib
import os
import shlex
import shutil
import subprocess
import sys

from .errors import WhenthenError
from .store import DATA_DIR_ENV, DFLT_DATA_DIR, clock_log_path, data_dir

#: The comment that marks whenthen's crontab line. Only a line carrying it is ever
#: replaced or removed; every other line of the crontab is left exactly as it was.
MARKER = "# whenthen:clock"

_NO_SUCH_TOOL = 127


class ClockError(WhenthenError, RuntimeError):
    """The clock could not be read or written on this machine."""


def tick_spec(
    *, python: str | None = None, root: str | os.PathLike | None = None
) -> dict:
    """What a clock must run each minute, in parts: ``argv``, ``env`` and the ``log`` path.

    A crontab line joins them into one shell command; a launchd agent or a systemd
    unit takes them separately. The tick's standard output is to be discarded (what
    ran is in the run records, and the tick leaves a heartbeat); only its standard
    error, a crash, belongs in the log.
    """
    pinned = root or os.environ.get(DATA_DIR_ENV)
    spec = {
        "argv": [python or sys.executable, "-m", "whenthen", "tick"],
        "env": {DATA_DIR_ENV: str(pinned)} if pinned else {},
        "log": str(clock_log_path(root)),
    }
    for text in (*spec["argv"], *spec["env"].values(), spec["log"]):
        if "\n" in text or "\r" in text:
            raise ClockError(
                "a path with a line break in it cannot be put in a scheduler entry"
            )
    return spec


def tick_command(
    *, python: str | None = None, root: str | os.PathLike | None = None
) -> str:
    """The shell command the cron clock runs each minute.

    >>> print(tick_command(python='/usr/bin/python3', root='/data/wt'))
    WHENTHEN_DATA_DIR=/data/wt /usr/bin/python3 -m whenthen tick > /dev/null 2>> /data/wt/clock.log
    """
    spec = tick_spec(python=python, root=root)
    prefix = "".join(
        f"{name}={shlex.quote(value)} " for name, value in spec["env"].items()
    )
    return (
        f"{prefix}{shlex.join(spec['argv'])} > /dev/null 2>> {shlex.quote(spec['log'])}"
    )


def marker_for(root: str | os.PathLike | None = None) -> str:
    """The comment that marks the crontab line of one data root.

    The default data root has the plain marker. A root that was pinned (given, or
    set in the environment) and is another folder gets a marker of its own, so that
    two data roots each keep their line and neither replaces the other's.

    >>> marker_for('/data/wt') == marker_for('/data/wt') != marker_for('/data/other')
    True
    """
    pinned = root or os.environ.get(DATA_DIR_ENV)
    if not pinned or data_dir(pinned) == data_dir(DFLT_DATA_DIR):
        return MARKER
    digest = hashlib.sha256(str(data_dir(pinned)).encode("utf-8")).hexdigest()[:8]
    return f"{MARKER}:{digest}"


def cron_line(
    *, python: str | None = None, root: str | os.PathLike | None = None
) -> str:
    """whenthen's crontab line: every minute, the tick command, the marker.

    cron turns an unescaped ``%`` into a newline, so each one is escaped.
    """
    return f"* * * * * {tick_command(python=python, root=root).replace('%', chr(92) + '%')} {marker_for(root)}"


def _lines(crontab: str) -> list[str]:
    """``crontab`` split on newlines only.

    ``str.splitlines`` also breaks on form feeds, vertical tabs and U+2028, none of
    which ends a crontab line: a user's command containing one would be written back
    as two entries.
    """
    return crontab.split("\n")


def _is_ours(line: str, marker: str = MARKER) -> bool:
    """Whether ``line`` is the live entry with ``marker`` (a commented-out copy is not)."""
    return line.startswith("* * * * * ") and line.rstrip().endswith(" " + marker)


def without_line(crontab: str, marker: str = MARKER) -> str:
    """``crontab`` with the line marked ``marker`` removed; every other line untouched.

    >>> without_line('0 1 * * * backup\\n* * * * * x # whenthen:clock\\n')
    '0 1 * * * backup\\n'
    >>> without_line('# * * * * * x # whenthen:clock\\n')
    '# * * * * * x # whenthen:clock\\n'
    """
    kept = [line for line in _lines(crontab) if not _is_ours(line, marker)]
    while kept and kept[-1] == "":
        kept.pop()
    return "\n".join(kept) + "\n" if kept else ""


def with_line(crontab: str, line: str, marker: str = MARKER) -> str:
    """``crontab`` with the line marked ``marker`` replaced by (or appended as) ``line``."""
    return without_line(crontab, marker) + line + "\n"


def find_line(crontab: str, marker: str = MARKER) -> str | None:
    """The line marked ``marker`` in ``crontab``, if it has one."""
    for line in _lines(crontab):
        if _is_ours(line, marker):
            return line.rstrip("\r")
    return None


class CronClock:
    """The default clock: one marked line in the invoking user's crontab."""

    name = "cron"

    def __init__(
        self, *, python: str | None = None, root: str | os.PathLike | None = None
    ):
        self.python = python or sys.executable
        self.root = root
        self.marker = marker_for(root)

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
        done = (
            _run(["crontab", "-"], stdin=text)
            if text.strip()
            else _run(["crontab", "-r"])
        )
        if done.returncode != 0 and not (
            not text.strip() and "no crontab" in done.stderr.lower()
        ):
            raise ClockError(f"could not write the crontab: {done.stderr.strip()}")

    def line(self) -> str:
        """The line this clock would install."""
        return cron_line(python=self.python, root=self.root)

    def status(self) -> dict:
        """Whether the line is installed, and what it is."""
        try:
            found = find_line(self.read(), self.marker)
        except ClockError as e:
            return {"clock": self.name, "installed": False, "problem": str(e)}
        status = {"clock": self.name, "installed": found is not None, "line": found}
        if found is not None and found != self.line():
            status["note"] = (
                "the installed line differs from the one this environment would write; `whenthen clock install` refreshes it"
            )
        return status

    def install(self) -> dict:
        """Add or refresh the line. Idempotent; every other crontab line is kept."""
        current = self.read()
        wanted = self.line()
        action = (
            "unchanged" if find_line(current, self.marker) == wanted else "installed"
        )
        if action == "installed":
            self.write(with_line(current, wanted, self.marker))
        return {"clock": self.name, "installed": True, "line": wanted, "action": action}

    def remove(self) -> dict:
        """Remove the line. Idempotent; every other crontab line is kept."""
        current = self.read()
        had = find_line(current, self.marker) is not None
        if had:
            self.write(without_line(current, self.marker))
        return {
            "clock": self.name,
            "installed": False,
            "action": "removed" if had else "unchanged",
        }


def _run(argv: list[str], *, stdin: str | None = None) -> subprocess.CompletedProcess:
    """Run ``argv`` capturing text; a missing tool is exit 127, not an exception."""
    if shutil.which(argv[0]) is None:
        return subprocess.CompletedProcess(
            argv, _NO_SUCH_TOOL, "", f"{argv[0]}: not found"
        )
    # surrogateescape: a crontab holding a byte that is not UTF-8 is read without an
    # error and written back byte for byte.
    done = subprocess.run(
        argv,
        input=None if stdin is None else stdin.encode("utf-8", "surrogateescape"),
        capture_output=True,
        check=False,
    )
    return subprocess.CompletedProcess(
        argv,
        done.returncode,
        done.stdout.decode("utf-8", "surrogateescape"),
        done.stderr.decode("utf-8", "replace"),
    )


#: name -> clock class. Each takes ``root=`` and has ``install()``, ``remove()``, ``status()``.
CLOCKS = {CronClock.name: CronClock}
