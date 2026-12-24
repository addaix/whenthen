"""Where whenthen keeps its records: JSON files behind a mapping, and file locks.

Everything whenthen remembers is a small JSON document in a folder under one data
root (``$WHENTHEN_DATA_DIR``, else ``~/.local/share/whenthen``):

- ``jobs/<name>.json``: a job's definition, written when it is added or changed;
- ``state/<name>.json``: the last occurrence the clock handled, written by the tick;
- ``runs/<name>/<occurrence>.json`` and ``.log``: one record and one log per run;
- ``intents/<key>.json``: the vocabulary;
- ``scripts/<name>``: scripts that jobs point at;
- ``removed/``: definitions that were removed (kept, so a removal can be undone).

:class:`JsonFiles` is a ``MutableMapping``, so any other mapping (a ``dict`` in a
test, a ``dol`` store over S3) can stand in for it: that is the ``store`` seam.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import time
import shutil
import tempfile
from collections.abc import MutableMapping
from pathlib import Path
from typing import Any, Iterator

from .errors import WhenthenError

DATA_DIR_ENV = "WHENTHEN_DATA_DIR"

_NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,79}")


class BadName(WhenthenError, ValueError):
    """A name that cannot be used as a job, intent or script name."""


#: Where the records live when nothing says otherwise.
DFLT_DATA_DIR = "~/.local/share/whenthen"

#: Seconds between two tries for a lock that is being waited for.
_LOCK_POLL_S = 0.05
#: how many times a lock is taken again after its file was removed under it, before
#: :func:`file_lock` says it is taken
_LOCK_REOPENS = 8


def data_dir(root: str | os.PathLike[str] | None = None) -> Path:
    """The data root: ``root``, else ``$WHENTHEN_DATA_DIR``, else ``~/.local/share/whenthen``."""
    chosen = root or os.environ.get(DATA_DIR_ENV) or DFLT_DATA_DIR
    return Path(chosen).expanduser()


def lock_path(root: str | os.PathLike[str] | None, name: str) -> Path:
    """The lock file called ``name`` (``tick``, or ``job.<job name>``)."""
    return data_dir(root) / "locks" / f"{name}.lock"


def scripts_dir(root: str | os.PathLike[str] | None = None) -> Path:
    """Where stored scripts live."""
    return data_dir(root) / "scripts"


def heartbeat_path(root: str | os.PathLike[str] | None = None) -> Path:
    """Where the tick writes the time of its last run."""
    return data_dir(root) / "clock.json"


def clock_log_path(root: str | os.PathLike[str] | None = None) -> Path:
    """Where a crash of the tick, or of a run it started, is appended."""
    return data_dir(root) / "clock.log"


def check_name(name: str, *, what: str = "name") -> str:
    """``name`` if it is a usable key (lowercase letters, digits, ``.``, ``_``, ``-``).

    >>> check_name('nightly-sync')
    'nightly-sync'
    """
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise BadName(
            f"{name!r} cannot be a {what}: use lowercase letters, digits, '.', '_' and '-', "
            "starting with a letter or digit, at most 80 characters"
        )
    return name


def write_atomic(
    path: Path, text: str, *, mode: int = 0o600, mtime: float | None = None
) -> None:
    """Replace ``path`` with ``text`` in one step, so a reader never sees half a file.

    ``mtime`` (default: now) dates the new file, set before it takes ``path``'s place, so
    no write that lands after it can be given that date by mistake."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())  # a power cut must not leave an empty record behind
        os.chmod(temp, mode)
        if mtime is not None:
            os.utime(temp, (mtime, mtime))
        os.replace(temp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temp)
        raise


class JsonFiles(MutableMapping[str, Any]):
    """A folder of ``<key>.json`` files as a mapping from key to the decoded document.

    >>> import tempfile
    >>> store = JsonFiles(tempfile.mkdtemp())
    >>> store['a-job'] = {'x': 1}
    >>> store['a-job'], list(store), 'nope' in store
    ({'x': 1}, ['a-job'], False)
    """

    def __init__(
        self, rootdir: str | os.PathLike[str], *, keep_damaged: bool = False
    ) -> None:
        """Keep the documents as files under ``rootdir`` (not created until the first write).

        With ``keep_damaged``, a file that is not JSON is kept as ``<key>.damaged`` when a
        document is written over it.
        """
        self.rootdir: Path = Path(rootdir)
        self.keep_damaged = keep_damaged

    def _path(self, key: str) -> Path:
        return self.rootdir / f"{check_name(key, what='key')}.json"

    def __getitem__(self, key: str) -> Any:
        """The document stored under ``key``; ``KeyError`` if there is none or the key is not a valid name."""
        try:
            return json.loads(self._path(key).read_text(encoding="utf-8"))
        except (FileNotFoundError, BadName):
            raise KeyError(key) from None

    def __contains__(self, key: object) -> bool:
        """Whether a record file exists for ``key``, readable or not."""
        try:
            return isinstance(key, str) and self._path(key).is_file()
        except BadName:
            return False

    def get(self, key: str, default: Any = None) -> Any:
        """The record, or ``default`` when it is missing or cannot be decoded."""
        try:
            return self[key]
        except (KeyError, ValueError, RecursionError, OSError):  # nested too deep, too
            return default

    def __setitem__(self, key: str, value: Any) -> None:
        """Write ``value`` as JSON to ``key``, atomically: a reader never sees half a file."""
        path, text = self._path(key), json.dumps(value, indent=2, sort_keys=True) + "\n"
        if self.keep_damaged:
            self._keep_if_damaged(path)
        write_atomic(path, text)

    def _keep_if_damaged(self, path: Path) -> None:
        with contextlib.suppress(OSError):  # none there, or nowhere to keep it
            held = path.read_bytes()
            try:
                json.loads(held.decode("utf-8"))
            except (ValueError, RecursionError):
                if held.strip():
                    shutil.copy2(path, path.with_suffix(".damaged"))

    def __delitem__(self, key: str) -> None:
        """Remove the document at ``key``; ``KeyError`` if there is none."""
        try:
            self._path(key).unlink()
        except (FileNotFoundError, BadName):
            raise KeyError(key) from None

    def __iter__(self) -> Iterator[str]:
        """The keys, sorted, leaving out hidden files."""
        if self.rootdir.is_dir():
            yield from sorted(
                p.stem
                for p in self.rootdir.glob("*.json")
                if not p.name.startswith(".")
            )

    def __len__(self) -> int:
        """The number of documents."""
        return sum(1 for _ in self)


def lock_held(path: str | os.PathLike[str]) -> bool:
    """Whether someone holds the exclusive lock on ``path``, without taking it.

    Probes with a shared lock on a separate descriptor and lets go at once; the
    window in which a run starting at the same instant could find the file taken
    is a few microseconds (a run that finds the file taken waits a short while, :data:`whenthen.core.PROBE_GRACE_S`).
    On NFS, where flock is emulated with record locks, do not probe from the process that holds the lock.
    """
    import fcntl

    path = Path(path)
    if not path.exists():
        return False
    try:
        handle = open(
            path, "r"
        )  # read-only: a lock file of another user can still be probed
    except OSError:
        return False
    with handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        except OSError:
            return False
        fcntl.flock(handle, fcntl.LOCK_UN)
    return False


@contextlib.contextmanager
def file_lock(path: str | os.PathLike[str], *, wait: float = 0.0) -> Iterator[bool]:
    """Hold an exclusive lock on ``path`` for the block; yields ``False`` if it is taken.

    Waits at most ``wait`` seconds for a lock that is taken (by default, not at all).
    The lock belongs to the process and is released when it exits, however it exits,
    so a crashed run cannot leave a job locked.

    The holder may remove the file before it lets go (a run's lock, a removed job's):
    a lock taken on a file that is no longer the one at ``path`` guards nothing, so it
    is let go and the file at ``path`` is opened and locked instead.
    """
    import fcntl  # POSIX only, like the schedulers whenthen drives

    def locked_until(handle, deadline: float) -> bool:
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except BlockingIOError:
                # taken; any other error (no locks on this file system) is raised
                if time.monotonic() >= deadline:
                    return False
                time.sleep(_LOCK_POLL_S)

    def still_at(handle, path: Path) -> bool:
        try:
            now = os.stat(path)
        except FileNotFoundError:
            return False
        mine = os.fstat(handle.fileno())
        return (now.st_dev, now.st_ino) == (mine.st_dev, mine.st_ino)

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + wait
    for _ in range(_LOCK_REOPENS):
        handle = open(path, "a")
        try:
            if not locked_until(handle, deadline):
                handle.close()
                yield False
                return
            if still_at(handle, path):
                break
            # removed while we waited: let go, and lock the file now at `path`
            fcntl.flock(handle, fcntl.LOCK_UN)
        except BaseException:
            handle.close()
            raise
        handle.close()
    else:  # removed each time, or a file system whose inodes do not hold still: taken
        yield False
        return
    with handle:
        try:
            yield True
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
