# whenthen.store

Where whenthen keeps its records: JSON files behind a mapping, and file locks.

Everything whenthen remembers is a small JSON document in a folder under one data
root (`$WHENTHEN_DATA_DIR`, else `~/.local/share/whenthen`):

- `jobs/<name>.json`: a job’s definition, written when it is added or changed;
- `state/<name>.json`: the last occurrence the clock handled, written by the tick;
- `runs/<name>/<occurrence>.json` and `.log`: one record and one log per run;
- `intents/<key>.json`: the vocabulary;
- `scripts/<name>`: scripts that jobs point at;
- `removed/`: definitions that were removed (kept, so a removal can be undone).

[`JsonFiles`](#whenthen.store.JsonFiles) is a `MutableMapping`, so any other mapping (a `dict` in a
test, a `dol` store over S3) can stand in for it: that is the `store` seam.

### Module Attributes

| [`DFLT_DATA_DIR`](#whenthen.store.DFLT_DATA_DIR)   | Where the records live when nothing says otherwise.   |
|------------------------------------------------------------------|-------------------------------------------------------|

### Functions

| [`check_name`](#whenthen.store.check_name)(name, \*[, what])                | `name` if it is a usable key (lowercase letters, digits, `.`, `_`, `-`).          |
|----------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------|
| [`clock_log_path`](#whenthen.store.clock_log_path)([root])                      | Where a crash of the tick, or of a run it started, is appended.                   |
| [`data_dir`](#whenthen.store.data_dir)([root])                            | The data root: `root`, else `$WHENTHEN_DATA_DIR`, else `~/.local/share/whenthen`. |
| [`file_lock`](#whenthen.store.file_lock)(path, \*[, wait])                 | Hold an exclusive lock on `path` for the block; yields `False` if it is taken.    |
| [`heartbeat_path`](#whenthen.store.heartbeat_path)([root])                      | Where the tick writes the time of its last run.                                   |
| [`lock_held`](#whenthen.store.lock_held)(path)                             | Whether someone holds the exclusive lock on `path`, without taking it.            |
| [`lock_path`](#whenthen.store.lock_path)(root, name)                       | The lock file called `name` (`tick`, or `job.<job name>`).                        |
| [`scripts_dir`](#whenthen.store.scripts_dir)([root])                         | Where stored scripts live.                                                        |
| [`write_atomic`](#whenthen.store.write_atomic)(path, text, \*[, mode, mtime]) | Replace `path` with `text` in one step, so a reader never sees half a file.       |

### Classes

| [`JsonFiles`](#whenthen.store.JsonFiles)(rootdir, \*[, keep_damaged])   | A folder of `<key>.json` files as a mapping from key to the decoded document.   |
|-------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------|

### Exceptions

| [`BadName`](#whenthen.store.BadName)   | A name that cannot be used as a job, intent or script name.   |
|------------------------------------------------------------|---------------------------------------------------------------|

### *exception* whenthen.store.BadName

Bases: [`WhenthenError`](whenthen.errors.html.md#whenthen.errors.WhenthenError), [`ValueError`](https://docs.python.org/3/builtins/exceptions.html#ValueError)

A name that cannot be used as a job, intent or script name.

### whenthen.store.DFLT_DATA_DIR *= '~/.local/share/whenthen'*

Where the records live when nothing says otherwise.

### *class* whenthen.store.JsonFiles(rootdir, `*`, keep_damaged=False)

Bases: [`MutableMapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.MutableMapping)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

A folder of `<key>.json` files as a mapping from key to the decoded document.

```pycon
>>> import tempfile
>>> store = JsonFiles(tempfile.mkdtemp())
>>> store['a-job'] = {'x': 1}
>>> store['a-job'], list(store), 'nope' in store
({'x': 1}, ['a-job'], False)
```

#### get(key, default=None)

The record, or `default` when it is missing or cannot be decoded.

* **Return type:**
  [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)

### whenthen.store.check_name(name, `*`, what='name')

`name` if it is a usable key (lowercase letters, digits, `.`, `_`, `-`).

```pycon
>>> check_name('nightly-sync')
'nightly-sync'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.store.clock_log_path(root=None)

Where a crash of the tick, or of a run it started, is appended.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### whenthen.store.data_dir(root=None)

The data root: `root`, else `$WHENTHEN_DATA_DIR`, else `~/.local/share/whenthen`.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### whenthen.store.file_lock(path, `*`, wait=0.0)

Hold an exclusive lock on `path` for the block; yields `False` if it is taken.

Waits at most `wait` seconds for a lock that is taken (by default, not at all).
The lock belongs to the process and is released when it exits, however it exits,
so a crashed run cannot leave a job locked.

The holder may remove the file before it lets go (a run’s lock, a removed job’s):
a lock taken on a file that is no longer the one at `path` guards nothing, so it
is let go and the file at `path` is opened and locked instead.

* **Return type:**
  [`Iterator`](https://docs.python.org/3/library/typing.html#typing.Iterator)[[`bool`](https://docs.python.org/3/builtins/functions.html#bool)]

### whenthen.store.heartbeat_path(root=None)

Where the tick writes the time of its last run.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### whenthen.store.lock_held(path)

Whether someone holds the exclusive lock on `path`, without taking it.

Probes with a shared lock on a separate descriptor and lets go at once; the
window in which a run starting at the same instant could find the file taken
is a few microseconds (a run that finds the file taken waits a short while, [`whenthen.core.PROBE_GRACE_S`](whenthen.core.html.md#whenthen.core.PROBE_GRACE_S)).
On NFS, where flock is emulated with record locks, do not probe from the process that holds the lock.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### whenthen.store.lock_path(root, name)

The lock file called `name` (`tick`, or `job.<job name>`).

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### whenthen.store.scripts_dir(root=None)

Where stored scripts live.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### whenthen.store.write_atomic(path, text, `*`, mode=384, mtime=None)

Replace `path` with `text` in one step, so a reader never sees half a file.

`mtime` (default: now) dates the new file, set before it takes `path`’s place, so
no write that lands after it can be given that date by mistake.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)
