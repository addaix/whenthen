# whenthen

whenthen: run a task at a time, on a schedule, on an event or when a condition comes true.

One light interface for scheduling commands, made to be driven by AI agents:

- a **job** is `(trigger, task, policy)`, stored as a small JSON record;
- a **clock** (one line in the user’s crontab) calls `whenthen tick` each minute;
- the tick derives what is due from the records, and `fire` runs it, once.

So a one-off (“in 10 hours”), an interval (“every 90 minutes”) and a calendar rule
(“07:00 on weekdays”) all work the same way, and a machine that slept catches up
when it wakes.

```pycon
>>> from whenthen import triggers
>>> from datetime import datetime, timezone
>>> now = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
>>> triggers.describe(triggers.build(now=now, times='07:00', weekdays='mon-fri', tz='UTC'))
'at 07:00 on mon, tue, wed, thu, fri (UTC)'
```

The verbs live in [`whenthen.tools`](whenthen.tools.html.md#module-whenthen.tools) (`add`, `ls`, `status`, `run`, …)
and on the command line as `python -m whenthen <verb>`. Every verb in
`tools.verbs` is importable from here; a test keeps the two lists the same.

### Functions

| [`add`](#whenthen.add)(name, \*[, command, intent, script, ...])      | Add a job: what to run, and when.                                                             |
|-----------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------|
| [`emit`](#whenthen.emit)(type, \*[, id, source, subject, data, ...])   | Say that something happened.                                                                  |
| [`fire`](#whenthen.fire)(name, \*[, occurrence, scheduled_for, ...])   | Run a job for one occurrence.                                                                 |
| [`intent_add`](#whenthen.intent_add)([key, command, phrase, ...])            | Add an intent to the vocabulary, from flags or from a JSON document.                          |
| [`intent_rm`](#whenthen.intent_rm)(key, \*[, root])                         | Remove an intent from the vocabulary.                                                         |
| [`intents`](#whenthen.intents)(\*[, discover, root])                      | The vocabulary: each intent's key, the phrases people use for it, its command and parameters. |
| [`log`](#whenthen.log)(name, \*[, occurrence, lines, root])           | The end of a run's log (the latest run, or the one with `occurrence`).                        |
| [`ls`](#whenthen.ls)(\*[, all, root])                                | The jobs: name, state, when, next fire, last run, command.                                    |
| [`pause`](#whenthen.pause)(name, \*[, root])                            | Stop a job from firing until it is resumed.                                                   |
| [`resume`](#whenthen.resume)(name, \*[, root])                           | Let a paused job fire again.                                                                  |
| [`rm`](#whenthen.rm)(name, \*[, root])                               | Remove a job from the schedule.                                                               |
| [`run`](#whenthen.run)(name, \*[, root])                              | Run a job now, once, exactly as the clock would, and return the run record.                   |
| [`runs`](#whenthen.runs)(name, \*[, limit, root])                      | A job's latest runs, newest first: status, exit code, times, the log's last line.             |
| [`script_put`](#whenthen.script_put)(name, \*[, text, from_, replace, root]) | Store a script under the data root so a job can point at it.                                  |
| [`show`](#whenthen.show)(name, \*[, root])                             | One job in full: its record, its echo line, its next fire times and its latest runs.          |
| [`status`](#whenthen.status)(\*[, exit_code, root, clock])               | Is everything running? The clock's heartbeat, and each job that is failing or overdue.        |

### Exceptions

| [`WhenthenError`](#whenthen.WhenthenError)   | What was asked cannot be done; the message says why and what to do.   |
|------------------------------------------------------------------|-----------------------------------------------------------------------|

### *exception* whenthen.WhenthenError

Bases: [`Exception`](https://docs.python.org/3/builtins/exceptions.html#Exception)

What was asked cannot be done; the message says why and what to do.

### whenthen.add(name, `*`, command=None, intent=None, script=None, call=None, param=None, at=None, in_=None, every=None, cron=None, times=None, weekdays=None, days=None, months=None, nth=None, every_weeks=None, every_days=None, except_days=None, anchor=None, tz=None, on_event=None, event_source=None, event_subject=None, when=None, check_every=None, check_timeout=None, cwd=None, env=None, env_file=None, timeout=None, grace=None, delay=None, jitter=None, overlap='skip', on_failure_streak=None, ping_url=None, on_failure_command=None, owner_repo=None, subscription_only=None, agent=None, agent_from=None, agent_tools=None, agent_budget=None, agent_model=None, machine=None, until=None, count=None, catch_up='latest', retry=None, retry_after=None, no_retry_on=None, retry_on=None, confirmed_by=None, source=None, quote=None, replace=False, dry_run=False, root=None, clock=None, reviewer=None)

Add a job: what to run, and when. Returns the record, an echo line and the next fire times.

What (exactly one): `agent` (a prompt for a headless agent run, or `agent_from`,
a file holding it, with `agent_tools` (default read-only: Read, Grep, Glob),
`agent_budget` in dollars and `agent_model`; the run is deny-by-default, capped
in spend and time, on the subscription only, and its final message and cost go in
the run record), `command` (one program with its arguments, no shell syntax),
`intent` (a vocabulary key, with `param` NAME=value), `script` (a stored
script’s name, then its arguments), or `call` (a Python function as
`package.module:function`, with `param` as keyword arguments).

When (exactly one): `at` (an ISO date-time, or HH:MM), `in_` (`--in`; a duration
from now: 10h, 1h30m), `every` (an interval: 30m, 1d), `cron` (five fields), or
`times` (HH:MM, several with commas) with optional `weekdays`, `days`,
`months`. `days` may include `last` (the last day of the month); `nth`
(1 to 5, or `last`) with `weekdays` is the 1st Monday or the last Friday;
`every_weeks` with `weekdays` is every other (2) or third (3) week of that
weekday and `every_days` every Nth day, both counted from `anchor` (YYYY-MM-DD;
default today); `except_days` skips MM-DD or YYYY-MM-DD days. `tz` is an IANA
zone for wall-clock times; default this machine’s.
Or `on_event` (a name): no time at all, the job runs only when something
outside says so: `whenthen emit <name> --id <unique id>`, for every job that
listens, or `whenthen fire <job> --occurrence <unique id>`. `event_source` and
`event_subject` listen only for an emitted event whose source or subject match
(`*` for any text).
Or `when` (one program with its arguments): the job runs each time that command’s
answer turns from no (exit 1) to yes (exit 0), and once only while it stays yes. It
is asked every `check_every` (default 5m) and given `check_timeout` (default
30s), with the job’s own `cwd`, `env` and `env_file`; any other ending is
unknown, which runs nothing. The first answer is the starting point, not a change.

`dry_run` checks everything and stores nothing. `timeout`, `grace`, `jitter` and
`delay` are durations; `jitter` (5m) adds a wait between 0 and that, fixed for each
occurrence and machine, so many jobs or machines do not start together; `delay` (20s, 2m) makes each run the clock starts wait
that long first, which keeps jobs that fall due together from starting together.
`on_failure_command` (one program with its arguments, as `on-failure --command`) is
run for this job’s failure reports instead of the installation’s command, which must
still be set (it holds the streak and time limit); it is reviewed like the job’s own.
`ping_url` is requested (a plain GET) after each run of this job that succeeds, so
an outside monitor notices when it stops succeeding; it is a credential, shown masked.
`on_failure_streak` is how many failed runs in a row get this job reported by
the `on-failure` command (default: that command’s own number; 0: never), and
`owner_repo` (`owner/name`) the repository the job belongs to, which a report
that opens an issue uses. `subscription_only` refuses to start the job while an
API-key route is reachable (on by default when the program is `claude`; pass
false to turn it off). `machine` is the machine whose tick runs the job (default:
this one; `*`: whichever machine ticks). `catch_up` `all` runs every occurrence missed while the machine slept, one per
tick, oldest first (default `latest`: only the last, once). `until` (a date-time, as `at`) and `count` end the job: nothing runs after that
instant, and at most `count` runs start. `retry` N gives a failed run N more
attempts within the same occurrence, `retry_after` (default 1m) apart, and
`no_retry_on` (`2,3`) lists exit codes that mean a retry will not help, or
`retry_on` (`2`) the only ones that do (a run stopped by its timeout is then not
retried: its command may have done its work); the run record keeps every attempt. A command that deletes, publishes, sends,
spends or runs elsewhere, a stored script and an agent run are *marked*
([`whenthen.risk`](whenthen.risk.html.md#module-whenthen.risk)): `add` refuses them unless `confirmed_by` names who saw
the exact command and agreed, and `dry_run` reports the mark (`review`) so that
the agent knows to ask first. Unmarked does not mean safe. `reviewer` (Python only) adds reasons to the floor. `source` and `quote` record who asked, and in which
words.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.emit(type, `*`, id=None, source=None, subject=None, data=None, from_=None, at=None, root=None)

Say that something happened. Every job added with `--on-event` for it runs once.

Returns at once: free jobs are started, and a busy one runs it at a later tick, so
that needs the clock. `type` is what happened (`build.finished`). `source` (who
says so) and `id` tell one event from another: the same two never run a job twice,
so an event can be sent again. Without `id` every call is a new event. `subject`
is what it is about, and `at` (an ISO time) when it happened, if not now: a job’s
`--grace` counts from then.

`data` (JSON) or `from_` (`--from`: a file of JSON, `-` for stdin) goes with
it. A run finds the whole event in the JSON file named by `$WHENTHEN_EVENT_FILE`,
kept as long as its record. That text is the sender’s: a task treats it as data.

Exits 1 when a job’s state could not take the event: send it again.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.fire(name, `*`, occurrence=None, scheduled_for=None, source='manual', coalesced=False, attempt=1, defined_at=None, detach=False, root=None)

Run a job for one occurrence. The entry point for the tick and for outside events.

`occurrence` is a key that makes the run happen at most once: fire the same key
twice and the second call does nothing. `attempt` above 1 is the tick starting
a retry (see `add --retry`), and `defined_at` says which definition of the job it
claimed the occurrence for: one replaced since is not run.

With `detach` this only starts the run and returns `{"status": "started"}` at
once, or `busy` when a run of the job is going on; a key that already has a record is
answered `duplicate` either way. How it ended is then for `whenthen runs` to say.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.intent_add(key=None, `*`, command=None, phrase=None, description='', cwd=None, contributed_by=None, text=None, from_=None, discovered=None, replace=False, root=None)

Add an intent to the vocabulary, from flags or from a JSON document.

`discovered` is the key of an entry an installed package offers (see
`intents --discover`): adding it is the explicit act that puts it in the vocabulary.

`command` is a template: `{name}` is a required parameter, an argument that is
exactly `{name?}` an optional one, `{python}` the interpreter running whenthen.
The JSON document (how a package contributes its entry) is given as `text`, or
read from `from_`: a file, or `-` for standard input.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.intent_rm(key, `*`, root=None)

Remove an intent from the vocabulary. Jobs already made from it keep their command.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.intents(`*`, discover=False, root=None)

The vocabulary: each intent’s key, the phrases people use for it, its command and parameters.

With `discover`, what the installed packages offer instead (each entry new, the
same as the stored one, or different), nothing stored: add one with
`intent-add --discovered KEY`.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]]

### whenthen.log(name, `*`, occurrence=None, lines=40, root=None)

The end of a run’s log (the latest run, or the one with `occurrence`).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.ls(`*`, all=False, root=None)

The jobs: name, state, when, next fire, last run, command. `all` includes finished one-offs.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]]

### whenthen.pause(name, `*`, root=None)

Stop a job from firing until it is resumed.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.resume(name, `*`, root=None)

Let a paused job fire again. What it missed while paused is not replayed.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.rm(name, `*`, root=None)

Remove a job from the schedule. Its definition is kept aside, and the path is returned.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.run(name, `*`, root=None)

Run a job now, once, exactly as the clock would, and return the run record.

The way to test a job before trusting it: same program, same environment, same
log. It is a real run, so use it when running the task now is harmless.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.runs(name, `*`, limit=10, root=None)

A job’s latest runs, newest first: status, exit code, times, the log’s last line.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]]

### whenthen.script_put(name, `*`, text=None, from_=None, replace=False, root=None)

Store a script under the data root so a job can point at it.

The script is given as `text`, or read from `from_`: a file, or `-` (the
default) for standard input.

For work that is more than one program with arguments: several steps, a pipe, a
condition. The script must start with a `#!` line. It is stored executable and
readable by its owner only.

A job runs the script it was added with and no other. Changing a stored script
needs `replace`, and every job that used the old one then refuses to run until
it is added again (`needs_re_adding` lists them).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.show(name, `*`, root=None)

One job in full: its record, its echo line, its next fire times and its latest runs.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.status(`*`, exit_code=False, root=None, clock=None)

Is everything running? The clock’s heartbeat, and each job that is failing or overdue.

`ok` is true when there is nothing to look at. Read `problems`: each line says
what is wrong and what to do. With `exit_code`, the command exits with status 1
when `ok` is false, so another program can check health with one call.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### Modules

| [`agents`](whenthen.agents.html.md#module-whenthen.agents)             | Agent tasks: a headless agent run described by what matters, not by a hand-built command line.   |
|--------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------|
| [`alerts`](whenthen.alerts.html.md#module-whenthen.alerts)             | Telling someone when a job keeps failing, and when it works again.                               |
| [`checks`](whenthen.checks.html.md#module-whenthen.checks)             | Checks: asking a job's condition, and remembering what it answered.                              |
| [`clocks`](whenthen.clocks.html.md#module-whenthen.clocks)             | The clock: the one OS entry that wakes whenthen once a minute.                                   |
| [`core`](whenthen.core.html.md#module-whenthen.core)                 | The engine: a job is `(trigger, task, policy)`; a tick finds what is due; `fire` runs it.        |
| [`errors`](whenthen.errors.html.md#module-whenthen.errors)             | The one base class of every error whenthen raises on purpose.                                    |
| [`github_issue`](whenthen.github_issue.html.md#module-whenthen.github_issue) | A report command: one GitHub issue per failing job, closed when the job works again.             |
| [`guards`](whenthen.guards.html.md#module-whenthen.guards)             | Guards: checks a job must pass before its task starts, failing closed.                           |
| [`ping`](whenthen.ping.html.md#module-whenthen.ping)                 | A dead-man ping: the one thing that can report a clock that stopped.                             |
| [`risk`](whenthen.risk.html.md#module-whenthen.risk)                 | A risk floor: mark the commands that change things, so that no job is added unasked.             |
| [`store`](whenthen.store.html.md#module-whenthen.store)               | Where whenthen keeps its records: JSON files behind a mapping, and file locks.                   |
| [`tools`](whenthen.tools.html.md#module-whenthen.tools)               | The verbs: plain functions, JSON-ready values in and out.                                        |
| [`triggers`](whenthen.triggers.html.md#module-whenthen.triggers)         | Triggers: the "when" of a job, as plain data, and the maths that says when it is due.            |
| [`vocabulary`](whenthen.vocabulary.html.md#module-whenthen.vocabulary)     | The vocabulary: names for tasks that come back, each one a command template.                     |
