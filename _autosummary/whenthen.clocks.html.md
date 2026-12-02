# whenthen.clocks

The clock: the one OS entry that wakes whenthen once a minute.

whenthen runs no daemon. Something outside it has to call `whenthen tick` every
minute; that something is the clock, and it is a seam. The implementation here is
cron: a single marked line in the user’s crontab. Jobs are not cron lines. They are
records that the tick reads, which is why a one-off, an “every 90 minutes” and a
catch-up after sleep all work on a scheduler (cron) that offers none of them.

A clock is any object with `install()`, `remove()` and `status()` returning a
JSON-ready dict. A launchd agent or a systemd user timer that runs the same
`tick` command is a different clock behind the same three methods.

The line is self-contained on purpose: an absolute interpreter (cron resolves
nothing against the shell’s `PATH`), the data root pinned when it was set in the
installing environment (so the job reads the same records the installer wrote), and
nothing left on standard output or error (so cron sends no mail): a crash is appended
to a log, the ordinary result is discarded.

### Module Attributes

| [`MARKER`](#whenthen.clocks.MARKER)   | The comment that marks whenthen's crontab line.   |
|-----------------------------------------------------------|---------------------------------------------------|
| [`CLOCKS`](#whenthen.clocks.CLOCKS)   | name -> clock class.                              |

### Functions

| [`cron_line`](#whenthen.clocks.cron_line)(\*[, python, root])      | whenthen's crontab line: every minute, the tick command, the marker.           |
|-------------------------------------------------------------------------------------|--------------------------------------------------------------------------------|
| [`find_line`](#whenthen.clocks.find_line)(crontab[, marker])       | The line marked `marker` in `crontab`, if it has one.                          |
| [`marker_for`](#whenthen.clocks.marker_for)([root])                 | The comment that marks the crontab line of one data root.                      |
| [`tick_command`](#whenthen.clocks.tick_command)(\*[, python, root])   | The shell command the cron clock runs each minute.                             |
| [`tick_spec`](#whenthen.clocks.tick_spec)(\*[, python, root])      | What a clock must run each minute, in parts: `argv`, `env` and the `log` path. |
| [`with_line`](#whenthen.clocks.with_line)(crontab, line[, marker]) | `crontab` with the line marked `marker` replaced by (or appended as) `line`.   |
| [`without_line`](#whenthen.clocks.without_line)(crontab[, marker])    | `crontab` with the line marked `marker` removed; every other line untouched.   |

### Classes

| [`CronClock`](#whenthen.clocks.CronClock)(\*[, python, root])   | The default clock: one marked line in the invoking user's crontab.   |
|----------------------------------------------------------------------------------|----------------------------------------------------------------------|

### Exceptions

| [`ClockError`](#whenthen.clocks.ClockError)   | The clock could not be read or written on this machine.   |
|---------------------------------------------------------------|-----------------------------------------------------------|

### whenthen.clocks.CLOCKS *= {'cron': <class 'whenthen.clocks.CronClock'>}*

name -> clock class. Each takes `root=` and has `install()`, `remove()`, `status()`.

### *exception* whenthen.clocks.ClockError

Bases: [`WhenthenError`](whenthen.errors.html.md#whenthen.errors.WhenthenError), [`RuntimeError`](https://docs.python.org/3/builtins/exceptions.html#RuntimeError)

The clock could not be read or written on this machine.

### *class* whenthen.clocks.CronClock(, python=None, root=None)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

The default clock: one marked line in the invoking user’s crontab.

#### install()

Add or refresh the line. Idempotent; every other crontab line is kept.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

#### line()

The line this clock would install.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

#### read()

The user’s crontab as text (empty when there is none).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

#### remove()

Remove the line. Idempotent; every other crontab line is kept.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

#### status()

Whether the line is installed, and what it is.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

#### write(text)

Replace the user’s crontab with `text` (remove it when `text` is empty).

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.clocks.MARKER *= '# whenthen:clock'*

The comment that marks whenthen’s crontab line. Only a line carrying it is ever
replaced or removed; every other line of the crontab is left exactly as it was.

### whenthen.clocks.cron_line(, python=None, root=None)

whenthen’s crontab line: every minute, the tick command, the marker.

cron turns an unescaped `%` into a newline, so each one is escaped.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.clocks.find_line(crontab, marker='# whenthen:clock')

The line marked `marker` in `crontab`, if it has one.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.clocks.marker_for(root=None)

The comment that marks the crontab line of one data root.

The default data root has the plain marker. A root that was pinned (given, or
set in the environment) and is another folder gets a marker of its own, so that
two data roots each keep their line and neither replaces the other’s.

```pycon
>>> marker_for('/data/wt') == marker_for('/data/wt') != marker_for('/data/other')
True
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.clocks.tick_command(, python=None, root=None)

The shell command the cron clock runs each minute.

```pycon
>>> print(tick_command(python='/usr/bin/python3', root='/data/wt'))
WHENTHEN_DATA_DIR=/data/wt /usr/bin/python3 -m whenthen tick > /dev/null 2>> /data/wt/clock.log
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.clocks.tick_spec(, python=None, root=None)

What a clock must run each minute, in parts: `argv`, `env` and the `log` path.

A crontab line joins them into one shell command; a launchd agent or a systemd
unit takes them separately. The tick’s standard output is to be discarded (what
ran is in the run records, and the tick leaves a heartbeat); only its standard
error, a crash, belongs in the log.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### whenthen.clocks.with_line(crontab, line, marker='# whenthen:clock')

`crontab` with the line marked `marker` replaced by (or appended as) `line`.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.clocks.without_line(crontab, marker='# whenthen:clock')

`crontab` with the line marked `marker` removed; every other line untouched.

```pycon
>>> without_line('0 1 * * * backup\n* * * * * x # whenthen:clock\n')
'0 1 * * * backup\n'
>>> without_line('# * * * * * x # whenthen:clock\n')
'# * * * * * x # whenthen:clock\n'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)
