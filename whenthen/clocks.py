"""The clock: the one OS entry that wakes whenthen once a minute.

whenthen runs no daemon. Something outside it has to call ``whenthen tick`` every
minute; that something is the clock, and it is a seam. The implementation here is
cron: a single marked line in the user's crontab. Jobs are not cron lines. They are
records that the tick reads, which is why a one-off, an "every 90 minutes" and a
catch-up after sleep all work on a scheduler (cron) that offers none of them.

A clock is any object with ``install()``, ``remove()`` and ``status()`` returning a
JSON-ready dict. Three are here: cron (one marked crontab line), launchd (one agent
file under ``~/Library/LaunchAgents``) and systemd (a user service and its timer).

Which one is the default depends on the machine (:func:`default_name`). On macOS it is
launchd, for a measured reason: a process started by cron there cannot read the login
Keychain, so neither can ``gh`` nor any tool that keeps its token in it, while an agent
in the user's own launchd domain can. Elsewhere it is cron, because a systemd user
timer stops at logout unless lingering is on; systemd is picked only where there is no
``crontab`` command.

The line is self-contained on purpose: an absolute interpreter (cron resolves
nothing against the shell's ``PATH``), the data root pinned when it was set in the
installing environment (so the job reads the same records the installer wrote), and
nothing left on standard output or error (so cron sends no mail): a crash is appended
to a log, the ordinary result is discarded.
"""

from __future__ import annotations

from typing import Any
import contextlib
import hashlib
import os
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .errors import WhenthenError
from .store import (
    DATA_DIR_ENV,
    DFLT_DATA_DIR,
    clock_log_path,
    data_dir,
    write_atomic,
)

#: The comment that marks whenthen's crontab line. Only a line carrying it is ever
#: replaced or removed; every other line of the crontab is left exactly as it was.
MARKER = "# whenthen:clock"

#: The label of whenthen's launchd agent, and the name of its file.
LAUNCHD_LABEL = "com.whenthen.clock"

#: Where a user's own launchd agents live.
DFLT_AGENTS_DIR = "~/Library/LaunchAgents"

#: The name of whenthen's systemd units: ``<name>.service`` and ``<name>.timer``.
SYSTEMD_UNIT = "whenthen-clock"

#: How often a clock runs the tick.
TICK_SECONDS = 60

#: The variable that puts a folder ahead of the installed packages on the import path.
PYTHONPATH_ENV = "PYTHONPATH"

#: The folder, under the data root, that holds the copies of the package a pinned clock runs.
PINNED_FOLDER = "pinned"

#: How long to wait for launchd to let go of an agent before loading its new file.
UNLOAD_WAIT_S = 5.0

#: How long one call to the machine's scheduler may take before it counts as failed.
RUN_TIMEOUT_S = 20

_TIMED_OUT = 124

_NO_SUCH_TOOL = 127


class ClockError(WhenthenError, RuntimeError):
    """The clock could not be read or written on this machine."""


def tick_spec(
    *,
    python: str | None = None,
    root: str | os.PathLike[str] | None = None,
    pythonpath: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """What a clock must run each minute, in parts: ``argv``, ``env`` and the ``log`` path.

    A crontab line joins them into one shell command; a launchd agent or a systemd
    unit takes them separately. The tick's standard output is to be discarded (what
    ran is in the run records, and the tick leaves a heartbeat); only its standard
    error, a crash, belongs in the log. ``pythonpath`` (see :func:`pin_package`) makes
    the tick import whenthen from that folder, ahead of an editable install.
    """
    pinned = root or os.environ.get(DATA_DIR_ENV)
    spec = {
        "argv": [python or sys.executable, "-m", "whenthen", "tick"],
        "env": {
            **({DATA_DIR_ENV: str(pinned)} if pinned else {}),
            **({PYTHONPATH_ENV: str(pythonpath)} if pythonpath else {}),
        },
        "log": str(clock_log_path(root)),
    }
    for text in (*spec["argv"], *spec["env"].values(), spec["log"]):
        if "\n" in text or "\r" in text:
            raise ClockError(
                "a path with a line break in it cannot be put in a scheduler entry"
            )
    return spec


def pinned_dir(root: str | os.PathLike[str] | None = None) -> Path:
    """The folder under the data root that holds the pinned copies of the package."""
    return data_dir(root) / PINNED_FOLDER


def pin_package(root: str | os.PathLike[str] | None = None) -> str:
    """Copy the running package under the data root; return the folder to put on ``PYTHONPATH``.

    A clock that runs the tick from an editable install runs whatever the working tree
    holds, so an edit in progress stops every job. A clock pinned to the copy this
    makes never sees the tree again: it changes only when ``whenthen clock install
    --pin`` is run again. The folder is named by a digest of the package's files, so
    pinning the same code twice makes one copy, and other copies are removed.
    """
    source = Path(__file__).resolve().parent
    files = sorted(
        p for p in source.rglob("*") if p.is_file() and "__pycache__" not in p.parts
    )
    digest = hashlib.sha256()
    for path in files:
        digest.update(str(path.relative_to(source)).encode("utf-8"))
        digest.update(path.read_bytes())
    target = pinned_dir(root) / digest.hexdigest()[:12]
    if not (target / source.name).is_dir():
        staging = target.with_name(f"{target.name}.{os.getpid()}.part")
        shutil.rmtree(staging, ignore_errors=True)
        shutil.copytree(
            source, staging / source.name, ignore=shutil.ignore_patterns("__pycache__")
        )
        try:
            staging.rename(target)
        except OSError:  # another install made the same copy first
            shutil.rmtree(staging, ignore_errors=True)
    for other in pinned_dir(root).iterdir():
        if other != target:
            shutil.rmtree(other, ignore_errors=True)
    return str(target)


def installed_pin(
    env: dict[str, Any] | None, root: str | os.PathLike[str] | None = None
) -> str | None:
    """The pinned folder an installed clock's environment names, when it is one of ours."""
    found = (env or {}).get(PYTHONPATH_ENV)
    if found and Path(found).parent == pinned_dir(root):
        return found
    return None


def tick_command(
    *,
    python: str | None = None,
    root: str | os.PathLike[str] | None = None,
    pythonpath: str | os.PathLike[str] | None = None,
) -> str:
    """The shell command the cron clock runs each minute.

    >>> print(tick_command(python='/usr/bin/python3', root='/data/wt'))
    WHENTHEN_DATA_DIR=/data/wt /usr/bin/python3 -m whenthen tick > /dev/null 2>> /data/wt/clock.log
    """
    spec = tick_spec(python=python, root=root, pythonpath=pythonpath)
    prefix = "".join(
        f"{name}={shlex.quote(value)} " for name, value in spec["env"].items()
    )
    return (
        f"{prefix}{shlex.join(spec['argv'])} > /dev/null 2>> {shlex.quote(spec['log'])}"
    )


def marker_for(root: str | os.PathLike[str] | None = None) -> str:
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
    *,
    python: str | None = None,
    root: str | os.PathLike[str] | None = None,
    pythonpath: str | os.PathLike[str] | None = None,
) -> str:
    """whenthen's crontab line: every minute, the tick command, the marker.

    cron turns an unescaped ``%`` into a newline, so each one is escaped.
    """
    return f"* * * * * {tick_command(python=python, root=root, pythonpath=pythonpath).replace('%', chr(92) + '%')} {marker_for(root)}"


def _line_env(line: str) -> dict[str, str]:
    """The ``NAME=value`` words that lead a crontab line's command."""
    try:
        words = shlex.split(line.partition("* * * * *")[2])
    except ValueError:
        return {}
    found = {}
    for word in words:
        name, equals, value = word.partition("=")
        if not equals or not name.isidentifier():
            break
        found[name] = value
    return found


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
        self,
        *,
        python: str | None = None,
        root: str | os.PathLike[str] | None = None,
        pythonpath: str | os.PathLike[str] | None = None,
    ) -> None:
        """Use ``python`` (default: this interpreter) to run jobs; ``root`` is the store the jobs belong to (its marker keeps their crontab lines apart) and ``pythonpath`` is exported to the job as ``PYTHONPATH``."""
        self.python: str = python or sys.executable
        self.root = root
        self.pythonpath = pythonpath
        self.marker: str = marker_for(root)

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

    def line(self, *, pythonpath: str | os.PathLike[str] | None = None) -> str:
        """The line this clock would install (``pythonpath``: the pinned copy it runs)."""
        return cron_line(
            python=self.python, root=self.root, pythonpath=pythonpath or self.pythonpath
        )

    def status(self) -> dict[str, Any]:
        """Whether the line is installed, and what it is."""
        try:
            found = find_line(self.read(), self.marker)
        except ClockError as e:
            return {"clock": self.name, "installed": False, "problem": str(e)}
        status = {"clock": self.name, "installed": found is not None, "line": found}
        pin = installed_pin(_line_env(found), self.root) if found else None
        if pin:
            status["pinned"] = pin
        if found is not None and found != self.line(pythonpath=pin):
            status["note"] = (
                "the installed line differs from the one this environment would write; `whenthen clock install` refreshes it"
            )
        if found is not None and sys.platform == "darwin":
            status["advice"] = (
                "on macOS a job run by the cron clock cannot read the login Keychain (so `gh` and other tools that keep a token there fail); `whenthen clock install --clock launchd` switches clocks"
            )
        return status

    def install(self) -> dict[str, Any]:
        """Add or refresh the line. Idempotent; every other crontab line is kept."""
        current = self.read()
        wanted = self.line()
        action = (
            "unchanged" if find_line(current, self.marker) == wanted else "installed"
        )
        if action == "installed":
            self.write(with_line(current, wanted, self.marker))
        return {"clock": self.name, "installed": True, "line": wanted, "action": action}

    def remove(self) -> dict[str, Any]:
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


def label_for(root: str | os.PathLike[str] | None = None) -> str:
    """The launchd label of one data root's agent: the plain one, or one with the root's digest.

    >>> label_for('/data/wt') == label_for('/data/wt') != label_for('/data/other')
    True
    """
    digest = marker_for(root)[len(MARKER) :].lstrip(":")
    return f"{LAUNCHD_LABEL}.{digest}" if digest else LAUNCHD_LABEL


def launchd_agent(
    *,
    python: str | None = None,
    root: str | os.PathLike[str] | None = None,
    pythonpath: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """whenthen's launchd agent as the dict its file holds: the tick, on every minute.

    ``StartCalendarInterval`` with an empty dictionary (every field a wildcard) fires at
    second 0 of each minute, as cron does, and launchd runs it once on waking when a
    minute was missed. ``StartInterval`` counted from when the agent was loaded, so it
    drifted, and a job due at 05:00 could start up to a minute late.

    ``AbandonProcessGroup`` keeps launchd from ending the runs a tick started when the
    tick itself exits a moment later. ``ProcessType`` is ``Interactive``: without it,
    launchd applies its light limits to the agent and every run it starts, throttling
    their CPU and disk, and a job that takes half a minute in a shell runs past its
    timeout (a courier that walks a few hundred session folders did, every minute).

    >>> agent = launchd_agent(python='/usr/bin/python3', root='/data/wt')
    >>> agent['ProgramArguments'], agent['StartCalendarInterval'], agent['EnvironmentVariables']
    (['/usr/bin/python3', '-m', 'whenthen', 'tick'], {}, {'WHENTHEN_DATA_DIR': '/data/wt'})
    >>> agent['ProcessType']
    'Interactive'
    """
    spec = tick_spec(python=python, root=root, pythonpath=pythonpath)
    agent = {
        "Label": label_for(root),
        "ProgramArguments": spec["argv"],
        "StartCalendarInterval": {},
        "RunAtLoad": True,
        "AbandonProcessGroup": True,
        "ProcessType": "Interactive",
        "StandardOutPath": os.devnull,
        "StandardErrorPath": spec["log"],
    }
    if spec["env"]:
        agent["EnvironmentVariables"] = spec["env"]
    return agent


class LaunchdClock:
    """One agent file in the user's own launchd domain, which runs the tick each minute.

    The clock for macOS: its runs have what the logged-in user has (the login Keychain
    among it), which a cron job there does not.
    """

    name = "launchd"

    def __init__(
        self,
        *,
        python: str | None = None,
        root: str | os.PathLike[str] | None = None,
        agents_dir: str | os.PathLike[str] | None = None,
        pythonpath: str | os.PathLike[str] | None = None,
    ) -> None:
        """Use ``python`` (default: this interpreter) to run jobs; ``root`` names the store the plist label comes from, ``agents_dir`` is where plists are written (default: the user's LaunchAgents folder) and ``pythonpath`` is exported to the job as ``PYTHONPATH``."""
        self.python: str = python or sys.executable
        self.root = root
        self.pythonpath = pythonpath
        self.label: str = label_for(root)
        self.path: Path = (
            Path(agents_dir or DFLT_AGENTS_DIR).expanduser() / f"{self.label}.plist"
        )

    # The method below is the whole contact with launchd; a test replaces it.
    def launchctl(self, *args: str) -> subprocess.CompletedProcess[str]:
        """Run ``launchctl`` with ``args``."""
        return _run(["launchctl", *args])

    @property
    def target(self) -> str:
        """The agent as launchctl names it: the user's own domain, then the label."""
        return f"{self._domain}/{self.label}"

    @property
    def _domain(self) -> str:
        return f"gui/{os.getuid()}"

    def agent(
        self, *, pythonpath: str | os.PathLike[str] | None = None
    ) -> dict[str, Any]:
        """The agent this clock would install (``pythonpath``: the pinned copy it runs)."""
        return launchd_agent(
            python=self.python, root=self.root, pythonpath=pythonpath or self.pythonpath
        )

    def _on_disk(self) -> dict[str, Any] | None:
        """What the agent file holds now (``None``: no file, or not a readable one)."""
        try:
            return plistlib.loads(self.path.read_bytes())
        except Exception:  # a hand-edited file can fail in the XML parser's own ways
            return None

    def _pin(self) -> str | None:
        """The pinned copy the installed agent runs, if it runs one."""
        return installed_pin(
            (self._on_disk() or {}).get("EnvironmentVariables"), self.root
        )

    def _loaded(self) -> bool:
        return self.launchctl("print", self.target).returncode == 0

    def _unload(self) -> bool:
        """Ask launchd to let go of the agent and wait for it; whether it has."""
        self.launchctl("bootout", self.target)
        deadline = time.monotonic() + UNLOAD_WAIT_S
        while self._loaded():
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.1)
        return True

    def status(self) -> dict[str, Any]:
        """Whether launchd has the agent loaded, and whether its file is there."""
        has_file, loaded = self.path.exists(), self._loaded()
        status = {
            "clock": self.name,
            "installed": loaded,
            "unit": str(self.path) if has_file else None,
        }
        if self._pin():
            status["pinned"] = self._pin()
        if has_file and not loaded:
            status["problem"] = (
                "the agent file is there but launchd has not loaded it: `whenthen clock install` loads it"
            )
        elif loaded and not has_file:
            status["note"] = (
                "launchd has the agent loaded but its file is gone, so it stops at the next logout; `whenthen clock install` writes it again"
            )
        elif loaded and self._on_disk() != self.agent(pythonpath=self._pin()):
            status["note"] = (
                "the installed agent differs from the one this environment would write; `whenthen clock install` replaces it, hand edits included"
            )
        return status

    def install(self) -> dict[str, Any]:
        """Write the agent file and have launchd load it. Idempotent."""
        probe = self.launchctl("print", self.target)
        if probe.returncode == _NO_SUCH_TOOL:
            raise ClockError(
                "this machine has no `launchctl` command, so the launchd clock cannot be used here"
            )
        wanted = self.agent()
        done = {"clock": self.name, "installed": True, "unit": str(self.path)}
        if probe.returncode == 0:
            if self._on_disk() == wanted:
                return {**done, "action": "unchanged"}
            if not self._unload():
                raise ClockError(
                    "launchd did not let go of the agent that is running, so it was left as it is; try again"
                )
        try:
            # launchd creates neither the log's folder nor the agents' one.
            Path(wanted["StandardErrorPath"]).parent.mkdir(parents=True, exist_ok=True)
            write_atomic(self.path, plistlib.dumps(wanted).decode("utf-8"), mode=0o644)
        except OSError as e:
            raise ClockError(f"could not write the agent file: {e}") from e
        load = self.launchctl("bootstrap", self._domain, str(self.path))
        if load.returncode != 0:
            if self._loaded() and self._on_disk() == wanted:
                return {
                    **done,
                    "action": "unchanged",
                }  # another install got there first
            with contextlib.suppress(OSError):
                self.path.unlink()  # or it would load at the next login, unannounced
            raise ClockError(
                f"launchd did not load the agent ({load.stderr.strip() or load.returncode}); it loads only into the session of a user logged in at the screen (`whenthen clock install --clock cron` needs none)"
            )
        return {**done, "action": "installed"}

    def remove(self) -> dict[str, Any]:
        """Have launchd let go of the agent and remove its file. Idempotent."""
        had_file, loaded = self.path.exists(), self._loaded()
        if loaded and not self._unload():
            raise ClockError("launchd did not let go of the agent; it is still running")
        if had_file:
            try:
                self.path.unlink()
            except OSError as e:
                raise ClockError(f"could not remove the agent file: {e}") from e
        return {
            "clock": self.name,
            "installed": False,
            "action": "removed" if had_file or loaded else "unchanged",
        }


def units_dir() -> Path:
    """Where the user's own systemd units live."""
    config = os.environ.get("XDG_CONFIG_HOME") or "~/.config"
    return Path(config).expanduser() / "systemd" / "user"


def unit_name_for(root: str | os.PathLike[str] | None = None) -> str:
    """The name of one data root's units: the plain one, or one with the root's digest.

    >>> unit_name_for('/data/wt') == unit_name_for('/data/wt') != unit_name_for('/data/other')
    True
    """
    digest = marker_for(root)[len(MARKER) :].lstrip(":")
    return f"{SYSTEMD_UNIT}-{digest}" if digest else SYSTEMD_UNIT


def _unit_quote(text: str) -> str:
    """``text`` as one quoted word of a unit file: no escape or ``%`` specifier is read in it."""
    escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return f'"{escaped}"'


def _unit_env(service: str) -> dict[str, str]:
    """The variables a service file written by :func:`systemd_units` sets."""
    found = {}
    for line in service.split("\n"):
        key, _, quoted = line.partition("=")
        if key == "Environment" and quoted[:1] == quoted[-1:] == '"':
            plain = re.sub(r"\\(.)", r"\1", quoted[1:-1]).replace("%%", "%")
            name, _, value = plain.partition("=")
            found[name] = value
    return found


def systemd_units(
    *,
    python: str | None = None,
    root: str | os.PathLike[str] | None = None,
    pythonpath: str | os.PathLike[str] | None = None,
) -> dict[str, str]:
    """whenthen's service and timer, as ``file name -> text``: the tick, on every minute.

    ``KillMode=process`` keeps systemd from ending the runs a tick started when the tick
    itself exits a moment later. ``AccuracySec`` is set because its default lets a timer
    fire up to a minute late. ``Persistent`` runs a missed tick once on waking.

    >>> units = systemd_units(python='/usr/bin/python3', root='/data/wt')
    >>> service, timer = units.values()
    >>> print([l for l in service.splitlines() if l.startswith(('Exec', 'Env'))])
    ['Environment="WHENTHEN_DATA_DIR=/data/wt"', 'ExecStart="/usr/bin/python3" "-m" "whenthen" "tick"']
    """
    spec = tick_spec(python=python, root=root, pythonpath=pythonpath)
    name = unit_name_for(root)
    program, *args = spec["argv"]
    # systemd expands $VARIABLES in the arguments, though not in the program itself.
    command = [_unit_quote(program), *(_unit_quote(a.replace("$", "$$")) for a in args)]
    service = [
        "[Unit]",
        "Description=whenthen tick",
        "",
        "[Service]",
        "Type=oneshot",
        "KillMode=process",
        *(f"Environment={_unit_quote(f'{k}={v}')}" for k, v in spec["env"].items()),
        f"ExecStart={' '.join(command)}",
        "StandardOutput=null",
        f"StandardError=append:{spec['log'].replace('%', '%%')}",
        "",
    ]
    timer = [
        "[Unit]",
        "Description=Wake whenthen every minute",
        "",
        "[Timer]",
        "OnCalendar=*-*-* *:*:00",
        "AccuracySec=1s",
        "Persistent=true",
        "",
        "[Install]",
        "WantedBy=timers.target",
        "",
    ]
    return {f"{name}.service": "\n".join(service), f"{name}.timer": "\n".join(timer)}


class SystemdClock:
    """A systemd user service and timer that run the tick each minute."""

    name = "systemd"

    def __init__(
        self,
        *,
        python: str | None = None,
        root: str | os.PathLike[str] | None = None,
        unit_dir: str | os.PathLike[str] | None = None,
        pythonpath: str | os.PathLike[str] | None = None,
    ) -> None:
        """Like the launchd clock; ``unit_dir`` is where the units are written (default: the user's)."""
        self.python: str = python or sys.executable
        self.root = root
        self.pythonpath = pythonpath
        folder = Path(unit_dir).expanduser() if unit_dir else units_dir()
        unit = unit_name_for(root)
        self.service: Path = folder / f"{unit}.service"
        self.timer: Path = folder / f"{unit}.timer"

    # The two methods below are the whole contact with systemd; a test replaces them.
    def systemctl(self, *args: str) -> subprocess.CompletedProcess[str]:
        """Run ``systemctl --user`` with ``args``.

        cron, ``su`` and ``docker exec`` give no ``XDG_RUNTIME_DIR``, without which
        the user's running manager is not found; its usual place is tried then.
        """
        env = None
        if not os.environ.get("XDG_RUNTIME_DIR") and hasattr(os, "getuid"):
            runtime = f"/run/user/{os.getuid()}"
            if os.path.isdir(runtime):
                env = {**os.environ, "XDG_RUNTIME_DIR": runtime}
        return _run(["systemctl", "--user", *args], env=env)

    def loginctl(self, *args: str) -> subprocess.CompletedProcess[str]:
        """Run ``loginctl`` with ``args``."""
        return _run(["loginctl", *args])

    def units(
        self, *, pythonpath: str | os.PathLike[str] | None = None
    ) -> dict[Path, str]:
        """The files this clock would install (``pythonpath``: the pinned copy it runs)."""
        made = systemd_units(
            python=self.python, root=self.root, pythonpath=pythonpath or self.pythonpath
        )
        return {self.service.parent / name: text for name, text in made.items()}

    def _on_disk(self) -> dict[Path, str | None]:
        found: dict[Path, str | None] = {}
        for path in (self.service, self.timer):
            try:
                found[path] = path.read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                found[path] = None
        return found

    def _pin(self) -> str | None:
        return installed_pin(_unit_env(self._on_disk()[self.service] or ""), self.root)

    def _is(self, state: str) -> bool:
        """Whether systemd says the timer is ``state`` (``active`` or ``enabled``)."""
        return self.systemctl(f"is-{state}", self.timer.name).returncode == 0

    def _running(self) -> bool:
        return self._is("enabled") and self._is("active")

    def _enabled_on_disk(self) -> bool:
        """Whether the timer is linked to start, which can be read without systemd."""
        link = self.timer.parent / "timers.target.wants" / self.timer.name
        return link.is_symlink() or link.exists()

    def _lingering_advice(self) -> str | None:
        done = self.loginctl(
            "show-user", str(os.getuid()), "--property=Linger", "--value"
        )
        if done.returncode == 0 and done.stdout.strip() == "no":
            return "lingering is off, so the timer stops when you log out: `loginctl enable-linger` keeps it running"
        return None

    def status(self) -> dict[str, Any]:
        """Whether the timer is running, and what stands in its way.

        systemd is asked even with no unit file here, since it may be running one from
        another unit folder. A machine without ``systemctl`` has no such clock, whatever a
        shared home folder holds.
        """
        status: dict[str, Any] = {
            "clock": self.name,
            "installed": False,
            "unit": None,
        }
        probe = self.systemctl("show-environment")
        if probe.returncode == _NO_SUCH_TOOL:
            return status
        has_file = self.timer.exists()
        if has_file:
            status["unit"] = str(self.timer)
            if self._pin():
                status["pinned"] = self._pin()
        if probe.returncode != 0:
            if has_file:
                status["installed"] = self._enabled_on_disk()
                status["problem"] = (
                    "systemd's user manager cannot be reached from here, so whether the timer runs is not known"
                )
            return status
        status["installed"] = self._is("active")
        if not status["installed"]:
            if has_file:
                status["problem"] = (
                    "the timer file is there but systemd is not running it: `whenthen clock install` starts it"
                )
            return status
        if not has_file:
            status["note"] = (
                "systemd is running a timer whose file is not in this unit folder; `whenthen clock install` writes it, `whenthen clock remove --clock systemd` stops it"
            )
        elif not self._is("enabled"):
            status["problem"] = (
                "the timer runs but is not enabled, so it will not survive a restart: `whenthen clock install` enables it"
            )
        elif self._on_disk() != self.units(pythonpath=self._pin()):
            status["note"] = (
                "the installed units differ from the ones this environment would write; `whenthen clock install` replaces them, hand edits included"
            )
        if advice := self._lingering_advice():
            status["advice"] = advice
        return status

    def install(self) -> dict[str, Any]:
        """Write both units, then enable and start the timer. Idempotent."""
        probe = self.systemctl("show-environment")
        if probe.returncode == _NO_SUCH_TOOL:
            raise ClockError(
                "this machine has no `systemctl` command, so the systemd clock cannot be used here"
            )
        if probe.returncode != 0:
            raise ClockError(
                f"systemd's user manager cannot be reached ({probe.stderr.strip() or probe.returncode}); `whenthen clock install --clock cron` needs none"
            )
        if "$" in self.python:
            raise ClockError(
                "systemd rewrites a `$` in the program's path, so this interpreter cannot be used by the systemd clock"
            )
        wanted, before = self.units(), self._on_disk()
        done = {"clock": self.name, "installed": True, "unit": str(self.timer)}
        if advice := self._lingering_advice():
            done["warnings"] = [advice]
        if before == wanted and self._running():
            return {**done, "action": "unchanged"}
        try:
            Path(tick_spec(root=self.root)["log"]).parent.mkdir(
                parents=True, exist_ok=True
            )
            for path, text in wanted.items():
                write_atomic(path, text, mode=0o644)
        except OSError as e:
            raise ClockError(f"could not write the unit files: {e}") from e
        was = {state: self._is(state) for state in ("enabled", "active")}
        # restart, not start: an already running timer keeps its old definition otherwise
        for args in (
            ("daemon-reload",),
            ("enable", self.timer.name),
            ("restart", self.timer.name),
        ):
            step = self.systemctl(*args)
            if step.returncode != 0:
                self._put_back(before, **was)
                raise ClockError(
                    f"systemd did not start the timer ({step.stderr.strip() or step.returncode})"
                )
        return {**done, "action": "installed"}

    def _put_back(
        self, before: dict[Path, str | None], *, enabled: bool, active: bool
    ) -> None:
        """Return the units, and the timer's state, to what they were before a failed install."""
        if not enabled:
            self.systemctl("disable", self.timer.name)
        if not active:
            self.systemctl("stop", self.timer.name)
        for path, text in before.items():
            with contextlib.suppress(OSError):
                if text is None:
                    path.unlink()
                else:
                    write_atomic(path, text, mode=0o644)
        self.systemctl("daemon-reload")
        if enabled:
            self.systemctl("enable", self.timer.name)
        if active:
            # a failed restart has stopped the old timer: start it again
            self.systemctl("restart", self.timer.name)

    def remove(self) -> dict[str, Any]:
        """Stop and disable the timer and remove both units. Idempotent."""
        done = {"clock": self.name, "installed": False}
        probe = self.systemctl("show-environment")
        if probe.returncode == _NO_SUCH_TOOL:
            return {**done, "action": "unchanged"}
        present = [p for p in (self.timer, self.service) if p.exists()]
        reachable = probe.returncode == 0
        active = reachable and self._is("active")
        if not present and not active:
            return {**done, "action": "unchanged"}
        if self.timer in present or active:
            # by name, so that a timer enabled from another unit folder is disabled
            # too, or it would be back at the next login
            stop = self.systemctl("disable", "--now", self.timer.name)
            if stop.returncode != 0 and self.timer not in present:
                stop = self.systemctl("stop", self.timer.name)
            if stop.returncode != 0:
                raise ClockError(
                    f"systemd did not stop the timer ({stop.stderr.strip() or stop.returncode})"
                )
        try:
            for path in present:
                path.unlink()
        except OSError as e:
            raise ClockError(f"could not remove the unit files: {e}") from e
        self.systemctl("daemon-reload")
        return {**done, "action": "removed"}


def _run(
    argv: list[str], *, stdin: str | None = None, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    """Run ``argv`` capturing text; a missing tool is exit 127 and a hung one 124, not an exception."""
    if shutil.which(argv[0]) is None:
        return subprocess.CompletedProcess(
            argv, _NO_SUCH_TOOL, "", f"{argv[0]}: not found"
        )
    # surrogateescape: a crontab holding a byte that is not UTF-8 is read without an
    # error and written back byte for byte.
    try:
        done = subprocess.run(
            argv,
            input=None if stdin is None else stdin.encode("utf-8", "surrogateescape"),
            capture_output=True,
            check=False,
            env=env,
            timeout=RUN_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(
            argv, _TIMED_OUT, "", f"{argv[0]} did not answer in {RUN_TIMEOUT_S} s"
        )
    return subprocess.CompletedProcess(
        argv,
        done.returncode,
        done.stdout.decode("utf-8", "surrogateescape"),
        done.stderr.decode("utf-8", "replace"),
    )


#: name -> clock class. Each takes ``root=`` and has ``install()``, ``remove()``, ``status()``.
CLOCKS: dict[str, type[CronClock] | type[LaunchdClock] | type[SystemdClock]] = {
    CronClock.name: CronClock,
    LaunchdClock.name: LaunchdClock,
    SystemdClock.name: SystemdClock,
}


def default_name() -> str:
    """The clock to install on this machine when none is named.

    launchd on a Mac whose user is logged in at the screen (an agent loads only into
    that session), cron everywhere else: Linux, and a Mac reached only over ssh. On a
    Linux with no ``crontab`` command but a reachable systemd user manager, systemd.
    """
    if sys.platform != "darwin":
        if shutil.which("crontab") is None:
            if _run(["systemctl", "--user", "show-environment"]).returncode == 0:
                return SystemdClock.name
        return CronClock.name
    session = _run(["launchctl", "print", f"gui/{os.getuid()}"])
    return LaunchdClock.name if session.returncode == 0 else CronClock.name


def installed_names(root: str | os.PathLike[str] | None = None) -> list[str]:
    """The names of the clocks installed for ``root`` now (normally one, or none)."""
    names = []
    for name, make in CLOCKS.items():
        try:
            if make(root=root).status().get("installed"):
                names.append(name)
        except Exception:  # a clock that cannot even be asked is not one that ticks
            continue
    return names
