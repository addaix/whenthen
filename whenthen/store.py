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
import tempfile
from collections.abc import MutableMapping
from pathlib import Path
from typing import Any, Iterator

DATA_DIR_ENV = "WHENTHEN_DATA_DIR"

_NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,79}")


class BadName(ValueError):
    """A name that cannot be used as a job, intent or script name."""


def data_dir(root: str | os.PathLike | None = None) -> Path:
    """The data root: ``root``, else ``$WHENTHEN_DATA_DIR``, else ``~/.local/share/whenthen``."""
    chosen = root or os.environ.get(DATA_DIR_ENV) or "~/.local/share/whenthen"
    return Path(chosen).expanduser()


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


def write_atomic(path: Path, text: str, *, mode: int = 0o600) -> None:
    """Replace ``path`` with ``text`` in one step, so a reader never sees half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(temp, mode)
        os.replace(temp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temp)
        raise


class JsonFiles(MutableMapping):
    """A folder of ``<key>.json`` files as a mapping from key to the decoded document.

    >>> import tempfile
    >>> store = JsonFiles(tempfile.mkdtemp())
    >>> store['a-job'] = {'x': 1}
    >>> store['a-job'], list(store), 'nope' in store
    ({'x': 1}, ['a-job'], False)
    """

    def __init__(self, rootdir: str | os.PathLike):
        self.rootdir = Path(rootdir)

    def _path(self, key: str) -> Path:
        return self.rootdir / f"{check_name(key, what='key')}.json"

    def __getitem__(self, key: str) -> Any:
        try:
            return json.loads(self._path(key).read_text(encoding="utf-8"))
        except (FileNotFoundError, BadName):
            raise KeyError(key) from None

    def __setitem__(self, key: str, value: Any) -> None:
        write_atomic(self._path(key), json.dumps(value, indent=2, sort_keys=True) + "\n")

    def __delitem__(self, key: str) -> None:
        try:
            self._path(key).unlink()
        except (FileNotFoundError, BadName):
            raise KeyError(key) from None

    def __iter__(self) -> Iterator[str]:
        if self.rootdir.is_dir():
            yield from sorted(p.stem for p in self.rootdir.glob("*.json") if not p.name.startswith("."))

    def __len__(self) -> int:
        return sum(1 for _ in self)


@contextlib.contextmanager
def file_lock(path: str | os.PathLike) -> Iterator[bool]:
    """Hold an exclusive lock on ``path`` for the block; yields ``False`` if it is taken.

    Never waits. The lock belongs to the process and is released when it exits, however
    it exits, so a crashed run cannot leave a job locked.
    """
    import fcntl  # POSIX only, like the schedulers whenthen drives

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def is_locked(path: str | os.PathLike) -> bool:
    """Whether another process holds the lock on ``path`` right now."""
    if not Path(path).exists():
        return False
    with file_lock(path) as mine:
        return not mine
