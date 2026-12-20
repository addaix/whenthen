# whenthen.clocks

The clock: the one OS entry that wakes whenthen once a minute.

whenthen runs no daemon. Something outside it has to call `whenthen tick` every
minute; that something is the clock, and it is a seam. The implementation here is
cron: a single marked line in the user’s crontab. Jobs are not cron lines. They are
records that the tick reads, which is why a one-off, an “every 90 minutes” and a
catch-up after sleep all work on a scheduler (cron) that offers none of them.

A clock is any object with `install()`, `remove()` and `status()` returning a
JSON-ready dict. Three are here: cron (one marked crontab line), launchd (one agent
file under `~/Library/LaunchAgents`) and systemd (a user service and its timer).

Which one is the default depends on the machine ([`default_name()`](#whenthen.clocks.default_name)). On macOS it is
launchd, for a measured reason: a process started by cron there cannot read the login
Keychain, so neither can `gh` nor any tool that keeps its token in it, while an agent
in the user’s own launchd domain can. Elsewhere it is cron, because a systemd user
timer stops at logout unless lingering is on; systemd is picked only where there is no
`crontab` command.

The line is self-contained on purpose: an absolute interpreter (cron resolves
nothing against the shell’s `PATH`), the data root pinned when it was set in the
installing environment (so the job reads the same records the installer wrote), and
nothing left on standard output or error (so cron sends no mail): a crash is appended
to a log, the ordinary result is discarded.

### Module Attributes

| [`MARKER`](#whenthen.clocks.MARKER)          | The comment that marks whenthen's crontab line.                                            |
|------------------------------------------------------------------|--------------------------------------------------------------------------------------------|
| [`LAUNCHD_LABEL`](#whenthen.clocks.LAUNCHD_LABEL)   | The label of whenthen's launchd agent, and the name of its file.                           |
| [`DFLT_AGENTS_DIR`](#whenthen.clocks.DFLT_AGENTS_DIR) | Where a user's own launchd agents live.                                                    |
| [`SYSTEMD_UNIT`](#whenthen.clocks.SYSTEMD_UNIT)    | `<name>.service` and `<name>.timer`.                                                       |
| [`TICK_SECONDS`](#whenthen.clocks.TICK_SECONDS)    | How often a clock runs the tick.                                                           |
| [`PYTHONPATH_ENV`](#whenthen.clocks.PYTHONPATH_ENV)  | The variable that puts a folder ahead of the installed packages on the import path.        |
| [`PINNED_FOLDER`](#whenthen.clocks.PINNED_FOLDER)   | The folder, under the data root, that holds the copies of the package a pinned clock runs. |
| [`UNLOAD_WAIT_S`](#whenthen.clocks.UNLOAD_WAIT_S)   | How long to wait for launchd to let go of an agent before loading its new file.            |
| [`RUN_TIMEOUT_S`](#whenthen.clocks.RUN_TIMEOUT_S)   | How long one call to the machine's scheduler may take before it counts as failed.          |
| [`CLOCKS`](#whenthen.clocks.CLOCKS)          | name -> clock class.                                                                       |

### Functions

| [`cron_line`](#whenthen.clocks.cron_line)(\*[, python, root, pythonpath])     | whenthen's crontab line: every minute, the tick command, the marker.                      |
|------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------|
| [`default_name`](#whenthen.clocks.default_name)()                                | The clock to install on this machine when none is named.                                  |
| [`find_line`](#whenthen.clocks.find_line)(crontab[, marker])                  | The line marked `marker` in `crontab`, if it has one.                                     |
| [`installed_names`](#whenthen.clocks.installed_names)([root])                       | The names of the clocks installed for `root` now (normally one, or none).                 |
| [`installed_pin`](#whenthen.clocks.installed_pin)(env[, root])                    | The pinned folder an installed clock's environment names, when it is one of ours.         |
| [`label_for`](#whenthen.clocks.label_for)([root])                             | The launchd label of one data root's agent: the plain one, or one with the root's digest. |
| [`launchd_agent`](#whenthen.clocks.launchd_agent)(\*[, python, root, pythonpath]) | whenthen's launchd agent as the dict its file holds: the tick, on every minute.           |
| [`marker_for`](#whenthen.clocks.marker_for)([root])                            | The comment that marks the crontab line of one data root.                                 |
| [`pin_package`](#whenthen.clocks.pin_package)([root])                           | Copy the running package under the data root; return the folder to put on `PYTHONPATH`.   |
| [`pinned_dir`](#whenthen.clocks.pinned_dir)([root])                            | The folder under the data root that holds the pinned copies of the package.               |
| [`systemd_units`](#whenthen.clocks.systemd_units)(\*[, python, root, pythonpath]) | whenthen's service and timer, as `file name -> text`: the tick, on every minute.          |
| [`tick_command`](#whenthen.clocks.tick_command)(\*[, python, root, pythonpath])  | The shell command the cron clock runs each minute.                                        |
| [`tick_spec`](#whenthen.clocks.tick_spec)(\*[, python, root, pythonpath])     | What a clock must run each minute, in parts: `argv`, `env` and the `log` path.            |
| [`unit_name_for`](#whenthen.clocks.unit_name_for)([root])                         | The name of one data root's units: the plain one, or one with the root's digest.          |
| [`units_dir`](#whenthen.clocks.units_dir)()                                   | Where the user's own systemd units live.                                                  |
| [`with_line`](#whenthen.clocks.with_line)(crontab, line[, marker])            | `crontab` with the line marked `marker` replaced by (or appended as) `line`.              |
| [`without_line`](#whenthen.clocks.without_line)(crontab[, marker])               | `crontab` with the line marked `marker` removed; every other line untouched.              |

### Classes

| [`CronClock`](#whenthen.clocks.CronClock)(\*[, python, root, pythonpath])         | The default clock: one marked line in the invoking user's crontab.                |
|----------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------|
| [`LaunchdClock`](#whenthen.clocks.LaunchdClock)(\*[, python, root, agents_dir, ...]) | One agent file in the user's own launchd domain, which runs the tick each minute. |
| [`SystemdClock`](#whenthen.clocks.SystemdClock)(\*[, python, root, unit_dir, ...])   | A systemd user service and timer that run the tick each minute.                   |

### Exceptions

| [`ClockError`](#whenthen.clocks.ClockError)   | The clock could not be read or written on this machine.   |
|---------------------------------------------------------------|-----------------------------------------------------------|

### whenthen.clocks.CLOCKS *: [dict](https://docs.python.org/3/builtins/stdtypes.html#dict)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [type](https://docs.python.org/3/builtins/functions.html#type)[[CronClock](#whenthen.clocks.CronClock)] | [type](https://docs.python.org/3/builtins/functions.html#type)[[LaunchdClock](#whenthen.clocks.LaunchdClock)] | [type](https://docs.python.org/3/builtins/functions.html#type)[[SystemdClock](#whenthen.clocks.SystemdClock)]]* *= {'cron': <class 'whenthen.clocks.CronClock'>, 'launchd': <class 'whenthen.clocks.LaunchdClock'>, 'systemd': <class 'whenthen.clocks.SystemdClock'>}*

name -> clock class. Each takes `root=` and has `install()`, `remove()`, `status()`.

### *exception* whenthen.clocks.ClockError

Bases: [`WhenthenError`](whenthen.errors.html.md#whenthen.errors.WhenthenError), [`RuntimeError`](https://docs.python.org/3/builtins/exceptions.html#RuntimeError)

The clock could not be read or written on this machine.

### *class* whenthen.clocks.CronClock(`*`, python=None, root=None, pythonpath=None)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

The default clock: one marked line in the invoking user’s crontab.

#### install()

Add or refresh the line. Idempotent; every other crontab line is kept.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

#### line(`*`, pythonpath=None)

The line this clock would install (`pythonpath`: the pinned copy it runs).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

#### read()

The user’s crontab as text (empty when there is none).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

#### remove()

Remove the line. Idempotent; every other crontab line is kept.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

#### status()

Whether the line is installed, and what it is.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

#### write(text)

Replace the user’s crontab with `text` (remove it when `text` is empty).

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.clocks.DFLT_AGENTS_DIR *= '~/Library/LaunchAgents'*

Where a user’s own launchd agents live.

### whenthen.clocks.LAUNCHD_LABEL *= 'com.whenthen.clock'*

The label of whenthen’s launchd agent, and the name of its file.

### *class* whenthen.clocks.LaunchdClock(`*`, python=None, root=None, agents_dir=None, pythonpath=None)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One agent file in the user’s own launchd domain, which runs the tick each minute.

The clock for macOS: its runs have what the logged-in user has (the login Keychain
among it), which a cron job there does not.

#### agent(`*`, pythonpath=None)

The agent this clock would install (`pythonpath`: the pinned copy it runs).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

#### install()

Write the agent file and have launchd load it. Idempotent.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

#### launchctl(\*args)

Run `launchctl` with `args`.

* **Return type:**
  [`CompletedProcess`](https://docs.python.org/3/library/subprocess.html#subprocess.CompletedProcess)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

#### remove()

Have launchd let go of the agent and remove its file. Idempotent.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

#### status()

Whether launchd has the agent loaded, and whether its file is there.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

#### *property* target *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)*

the user’s own domain, then the label.

* **Type:**
  The agent as launchctl names it

### whenthen.clocks.MARKER *= '# whenthen:clock'*

The comment that marks whenthen’s crontab line. Only a line carrying it is ever
replaced or removed; every other line of the crontab is left exactly as it was.

### whenthen.clocks.PINNED_FOLDER *= 'pinned'*

The folder, under the data root, that holds the copies of the package a pinned clock runs.

### whenthen.clocks.PYTHONPATH_ENV *= 'PYTHONPATH'*

The variable that puts a folder ahead of the installed packages on the import path.

### whenthen.clocks.RUN_TIMEOUT_S *= 20*

How long one call to the machine’s scheduler may take before it counts as failed.

### whenthen.clocks.SYSTEMD_UNIT *= 'whenthen-clock'*

`<name>.service` and `<name>.timer`.

* **Type:**
  The name of whenthen’s systemd units

### *class* whenthen.clocks.SystemdClock(`*`, python=None, root=None, unit_dir=None, pythonpath=None)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

A systemd user service and timer that run the tick each minute.

#### install()

Write both units, then enable and start the timer. Idempotent.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

#### loginctl(\*args)

Run `loginctl` with `args`.

* **Return type:**
  [`CompletedProcess`](https://docs.python.org/3/library/subprocess.html#subprocess.CompletedProcess)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

#### remove()

Stop and disable the timer and remove both units. Idempotent.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

#### status()

Whether the timer is running, and what stands in its way.

systemd is asked even with no unit file here, since it may be running one from
another unit folder. A machine without `systemctl` has no such clock, whatever a
shared home folder holds.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

#### systemctl(\*args)

Run `systemctl --user` with `args`.

cron, `su` and `docker exec` give no `XDG_RUNTIME_DIR`, without which
the user’s running manager is not found; its usual place is tried then.

* **Return type:**
  [`CompletedProcess`](https://docs.python.org/3/library/subprocess.html#subprocess.CompletedProcess)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

#### units(`*`, pythonpath=None)

The files this clock would install (`pythonpath`: the pinned copy it runs).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.clocks.TICK_SECONDS *= 60*

How often a clock runs the tick.

### whenthen.clocks.UNLOAD_WAIT_S *= 5.0*

How long to wait for launchd to let go of an agent before loading its new file.

### whenthen.clocks.cron_line(`*`, python=None, root=None, pythonpath=None)

whenthen’s crontab line: every minute, the tick command, the marker.

cron turns an unescaped `%` into a newline, so each one is escaped.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.clocks.default_name()

The clock to install on this machine when none is named.

launchd on a Mac whose user is logged in at the screen (an agent loads only into
that session), cron everywhere else: Linux, and a Mac reached only over ssh. On a
Linux with no `crontab` command but a reachable systemd user manager, systemd.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.clocks.find_line(crontab, marker='# whenthen:clock')

The line marked `marker` in `crontab`, if it has one.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.clocks.installed_names(root=None)

The names of the clocks installed for `root` now (normally one, or none).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.clocks.installed_pin(env, root=None)

The pinned folder an installed clock’s environment names, when it is one of ours.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.clocks.label_for(root=None)

The launchd label of one data root’s agent: the plain one, or one with the root’s digest.

```pycon
>>> label_for('/data/wt') == label_for('/data/wt') != label_for('/data/other')
True
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.clocks.launchd_agent(`*`, python=None, root=None, pythonpath=None)

whenthen’s launchd agent as the dict its file holds: the tick, on every minute.

`StartCalendarInterval` with an empty dictionary (every field a wildcard) fires at
second 0 of each minute, as cron does, and launchd runs it once on waking when a
minute was missed. `StartInterval` counted from when the agent was loaded, so it
drifted, and a job due at 05:00 could start up to a minute late.

`AbandonProcessGroup` keeps launchd from ending the runs a tick started when the
tick itself exits a moment later. `ProcessType` is `Interactive`: without it,
launchd applies its light limits to the agent and every run it starts, throttling
their CPU and disk, and a job that takes half a minute in a shell runs past its
timeout (a courier that walks a few hundred session folders did, every minute).

```pycon
>>> agent = launchd_agent(python='/usr/bin/python3', root='/data/wt')
>>> agent['ProgramArguments'], agent['StartCalendarInterval'], agent['EnvironmentVariables']
(['/usr/bin/python3', '-m', 'whenthen', 'tick'], {}, {'WHENTHEN_DATA_DIR': '/data/wt'})
>>> agent['ProcessType']
'Interactive'
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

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

### whenthen.clocks.pin_package(root=None)

Copy the running package under the data root; return the folder to put on `PYTHONPATH`.

A clock that runs the tick from an editable install runs whatever the working tree
holds, so an edit in progress stops every job. A clock pinned to the copy this
makes never sees the tree again: it changes only when `whenthen clock install
--pin` is run again. The folder is named by a digest of the package’s files, so
pinning the same code twice makes one copy, and other copies are removed.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.clocks.pinned_dir(root=None)

The folder under the data root that holds the pinned copies of the package.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### whenthen.clocks.systemd_units(`*`, python=None, root=None, pythonpath=None)

whenthen’s service and timer, as `file name -> text`: the tick, on every minute.

`KillMode=process` keeps systemd from ending the runs a tick started when the tick
itself exits a moment later. `AccuracySec` is set because its default lets a timer
fire up to a minute late. `Persistent` runs a missed tick once on waking.

```pycon
>>> units = systemd_units(python='/usr/bin/python3', root='/data/wt')
>>> service, timer = units.values()
>>> print([l for l in service.splitlines() if l.startswith(('Exec', 'Env'))])
['Environment="WHENTHEN_DATA_DIR=/data/wt"', 'ExecStart="/usr/bin/python3" "-m" "whenthen" "tick"']
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.clocks.tick_command(`*`, python=None, root=None, pythonpath=None)

The shell command the cron clock runs each minute.

```pycon
>>> print(tick_command(python='/usr/bin/python3', root='/data/wt'))
WHENTHEN_DATA_DIR=/data/wt /usr/bin/python3 -m whenthen tick > /dev/null 2>> /data/wt/clock.log
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.clocks.tick_spec(`*`, python=None, root=None, pythonpath=None)

What a clock must run each minute, in parts: `argv`, `env` and the `log` path.

A crontab line joins them into one shell command; a launchd agent or a systemd
unit takes them separately. The tick’s standard output is to be discarded (what
ran is in the run records, and the tick leaves a heartbeat); only its standard
error, a crash, belongs in the log. `pythonpath` (see [`pin_package()`](#whenthen.clocks.pin_package)) makes
the tick import whenthen from that folder, ahead of an editable install.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.clocks.unit_name_for(root=None)

The name of one data root’s units: the plain one, or one with the root’s digest.

```pycon
>>> unit_name_for('/data/wt') == unit_name_for('/data/wt') != unit_name_for('/data/other')
True
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.clocks.units_dir()

Where the user’s own systemd units live.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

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
