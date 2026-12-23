# whenthen.tools

The verbs: plain functions, JSON-ready values in and out. The lists every surface reads.

This module is the one description of what whenthen can do. [`verbs`](#whenthen.tools.verbs) is what any
surface may expose (a command line, an MCP server, an HTTP service);
[`machine_verbs`](#whenthen.tools.machine_verbs) is plumbing for the machine whenthen runs on and belongs on the
command line only. `python -m whenthen` is generated from both. Nothing here prints
or exits: a function returns a dict (or raises a
[`WhenthenError`](whenthen.errors.html.md#whenthen.errors.WhenthenError)), and the surface decides how to show it.

Two keyword arguments recur: `root` (the data directory; default
`$WHENTHEN_DATA_DIR` or `~/.local/share/whenthen`) and `clock` (what wakes the
tick: an object, or a name in [`whenthen.clocks.CLOCKS`](whenthen.clocks.html.md#whenthen.clocks.CLOCKS); default: the one installed). The
command line hides both, except `--clock` on the `clock` verb.

### Module Attributes

| [`CALL_CHECK_TIMEOUT_S`](#whenthen.tools.CALL_CHECK_TIMEOUT_S)   | How long the add-time check of a `--call` target may take.                                                                                         |
|-------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------|
| [`OVERDUE_SECONDS`](#whenthen.tools.OVERDUE_SECONDS)        | A job whose next occurrence is this many seconds in the past is called overdue.                                                                    |
| [`verbs`](#whenthen.tools.verbs)                  | What whenthen does, as functions any surface may expose (a command line, an MCP server, an HTTP service): the single list they are generated from. |
| [`machine_verbs`](#whenthen.tools.machine_verbs)          | these install or remove an OS entry, run arbitrary importable code, or write into a Claude home.                                                   |

### Functions

| [`add`](#whenthen.tools.add)(name, \*[, command, intent, script, ...])      | Add a job: what to run, and when.                                                             |
|-----------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------|
| [`call`](#whenthen.tools.call)(ref, \*[, kwargs, check])                     | Call a Python function (`package.module:function`) with JSON keyword arguments.               |
| [`check`](#whenthen.tools.check)(name, \*[, root])                            | Ask a job's condition (`add --when`) once, and remember the answer.                           |
| [`clock`](#whenthen.tools.clock)([action, pin, root, clock])                  | The clock that wakes whenthen each minute: `status`, `install` or `remove`.                   |
| [`emit`](#whenthen.tools.emit)(type, \*[, id, source, subject, data, ...])   | Say that something happened.                                                                  |
| [`fire`](#whenthen.tools.fire)(name, \*[, occurrence, scheduled_for, ...])   | Run a job for one occurrence.                                                                 |
| [`install_skills`](#whenthen.tools.install_skills)(\*[, home, force, dry_run])         | Link the bundled skill and agent into Claude Code homes.                                      |
| [`intent_add`](#whenthen.tools.intent_add)([key, command, phrase, ...])            | Add an intent to the vocabulary, from flags or from a JSON document.                          |
| [`intent_rm`](#whenthen.tools.intent_rm)(key, \*[, root])                         | Remove an intent from the vocabulary.                                                         |
| [`intents`](#whenthen.tools.intents)(\*[, discover, root])                      | The vocabulary: each intent's key, the phrases people use for it, its command and parameters. |
| [`log`](#whenthen.tools.log)(name, \*[, occurrence, lines, root])           | The end of a run's log (the latest run, or the one with `occurrence`).                        |
| [`ls`](#whenthen.tools.ls)(\*[, all, root])                                | The jobs: name, state, when, next fire, last run, command.                                    |
| [`on_failure`](#whenthen.tools.on_failure)(\*[, command, streak, timeout, ...])    | Set, show or remove the command run when a job keeps failing, and when it works again.        |
| [`pause`](#whenthen.tools.pause)(name, \*[, root])                            | Stop a job from firing until it is resumed.                                                   |
| [`ping`](#whenthen.tools.ping)(\*[, url, off, test, root])                   | Set, show or remove the dead-man ping: a URL the tick requests after each run.                |
| [`report`](#whenthen.tools.report)(name, \*[, event, root])                    | Send the report that is waiting for a job now.                                                |
| [`resume`](#whenthen.tools.resume)(name, \*[, root])                           | Let a paused job fire again.                                                                  |
| [`rm`](#whenthen.tools.rm)(name, \*[, root])                               | Remove a job from the schedule.                                                               |
| [`run`](#whenthen.tools.run)(name, \*[, root])                              | Run a job now, once, exactly as the clock would, and return the run record.                   |
| [`runs`](#whenthen.tools.runs)(name, \*[, limit, root])                      | A job's latest runs, newest first: status, exit code, times, the log's last line.             |
| [`script_put`](#whenthen.tools.script_put)(name, \*[, text, from_, replace, root]) | Store a script under the data root so a job can point at it.                                  |
| [`show`](#whenthen.tools.show)(name, \*[, root])                             | One job in full: its record, its echo line, its next fire times and its latest runs.          |
| [`status`](#whenthen.tools.status)(\*[, exit_code, root, clock])               | Is everything running? The clock's heartbeat, and each job that is failing or overdue.        |
| [`tick`](#whenthen.tools.tick)(\*[, root])                                   | Fire whatever is due.                                                                         |

### Classes

| [`Result`](#whenthen.tools.Result)   | A verb's result that also says how a command line should exit (`exit_status`).   |
|-----------------------------------------------------------|----------------------------------------------------------------------------------|

### whenthen.tools.CALL_CHECK_TIMEOUT_S *= 30*

How long the add-time check of a `--call` target may take.

### whenthen.tools.OVERDUE_SECONDS *= 600*

A job whose next occurrence is this many seconds in the past is called overdue.

### *class* whenthen.tools.Result

Bases: [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

A verb’s result that also says how a command line should exit (`exit_status`).

### whenthen.tools.add(name, `*`, command=None, intent=None, script=None, call=None, param=None, at=None, in_=None, every=None, cron=None, times=None, weekdays=None, days=None, months=None, nth=None, every_weeks=None, every_days=None, except_days=None, anchor=None, tz=None, on_event=None, event_source=None, event_subject=None, when=None, check_every=None, check_timeout=None, cwd=None, env=None, env_file=None, timeout=None, grace=None, delay=None, jitter=None, overlap='skip', on_failure_streak=None, ping_url=None, on_failure_command=None, owner_repo=None, subscription_only=None, agent=None, agent_from=None, agent_tools=None, agent_budget=None, agent_model=None, machine=None, until=None, count=None, catch_up='latest', retry=None, retry_after=None, no_retry_on=None, retry_on=None, confirmed_by=None, source=None, quote=None, replace=False, dry_run=False, root=None, clock=None, reviewer=None)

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

### whenthen.tools.call(ref, `*`, kwargs=None, check=False)

Call a Python function (`package.module:function`) with JSON keyword arguments.

What a job made with `--call` runs. An exception is the run’s failure.
`check` only finds the function and calls nothing.

* **Return type:**
  [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)

### whenthen.tools.check(name, `*`, root=None)

Ask a job’s condition (`add --when`) once, and remember the answer. The tick starts this.

Asking by hand is harmless and counts as one look: when the answer has just become
true, the next tick runs the job.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.tools.clock(action='status', `*`, pin=False, root=None, clock=None)

The clock that wakes whenthen each minute: `status`, `install` or `remove`.

`clock` names which one (`cron`, `launchd`, `systemd`); without it, the one installed, and
on a machine with none, the one that suits it. Installing one removes the others;
`remove` with none named removes whichever is installed. `pin` (with
`install`) makes the clock run a copy of whenthen kept under the data root instead
of the code that is installed, so that an edit in progress in a checkout (an editable
install) cannot stop every job; `whenthen clock install --pin` again refreshes the copy.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.tools.emit(type, `*`, id=None, source=None, subject=None, data=None, from_=None, at=None, root=None)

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

### whenthen.tools.fire(name, `*`, occurrence=None, scheduled_for=None, source='manual', coalesced=False, attempt=1, defined_at=None, detach=False, root=None)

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

### whenthen.tools.install_skills(`*`, home=None, force=False, dry_run=False)

Link the bundled skill and agent into Claude Code homes. Idempotent.

`home` names one or more homes; by default every home on this machine
(`~/.claude`, any `~/.claude-*` that has skills, `$CLAUDE_CONFIG_DIR`).
Something else already at a name is reported as `conflict` and left alone
unless `force`.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]]

### whenthen.tools.intent_add(key=None, `*`, command=None, phrase=None, description='', cwd=None, contributed_by=None, text=None, from_=None, discovered=None, replace=False, root=None)

Add an intent to the vocabulary, from flags or from a JSON document.

`discovered` is the key of an entry an installed package offers (see
`intents --discover`): adding it is the explicit act that puts it in the vocabulary.

`command` is a template: `{name}` is a required parameter, an argument that is
exactly `{name?}` an optional one, `{python}` the interpreter running whenthen.
The JSON document (how a package contributes its entry) is given as `text`, or
read from `from_`: a file, or `-` for standard input.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.tools.intent_rm(key, `*`, root=None)

Remove an intent from the vocabulary. Jobs already made from it keep their command.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.tools.intents(`*`, discover=False, root=None)

The vocabulary: each intent’s key, the phrases people use for it, its command and parameters.

With `discover`, what the installed packages offer instead (each entry new, the
same as the stored one, or different), nothing stored: add one with
`intent-add --discovered KEY`.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]]

### whenthen.tools.log(name, `*`, occurrence=None, lines=40, root=None)

The end of a run’s log (the latest run, or the one with `occurrence`).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.tools.ls(`*`, all=False, root=None)

The jobs: name, state, when, next fire, last run, command. `all` includes finished one-offs.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]]

### whenthen.tools.machine_verbs *: [list](https://docs.python.org/3/builtins/stdtypes.html#list)[[Callable](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[..., [Any](https://docs.python.org/3/library/typing.html#typing.Any)]]* *= [<function clock>, <function tick>, <function check>, <function call>, <function install_skills>, <function on_failure>, <function report>, <function ping>]*

these install or
remove an OS entry, run arbitrary importable code, or write into a Claude home.

* **Type:**
  Plumbing for the machine whenthen runs on. Command line only

### whenthen.tools.on_failure(`*`, command=None, streak=None, timeout=None, cwd=None, env=None, env_file=None, off=False, confirmed_by=None, reviewer=None, root=None)

Set, show or remove the command run when a job keeps failing, and when it works again.

With no option: what is set, and the reports that are open. `command` is one
program with its arguments (no shell syntax; `{python}` stands for the
interpreter whenthen runs in), run once when a job has failed
`streak` runs in a row (default 3; a job’s own `--on-failure-streak` wins,
and a job that runs once is reported at its first failure),
once when that job next succeeds, and once if it is removed while failing. It
reads what happened from its environment (`WHENTHEN_EVENT`, `WHENTHEN_JOB`,
`WHENTHEN_STATUS`, `WHENTHEN_STREAK`, `WHENTHEN_SINCE`,
`WHENTHEN_LAST_LINE`, `WHENTHEN_WHEN`, `WHENTHEN_OWNER_REPO`). `timeout`
(default 2m) stops a report that hangs. `env` and `env_file` are as for
`add`: secrets go in the file. A command the risk floor marks (it deletes, sends,
spends, runs inline code or an agent) is refused unless `confirmed_by` says who
agreed to it, as for `add`; the confirmation is kept with the setting. `off` removes the command; jobs then fail
without a report, as before.

Setting the command looks at every job at once, so one already failing is
reported within a minute.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.tools.pause(name, `*`, root=None)

Stop a job from firing until it is resumed.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.tools.ping(`*`, url=None, off=False, test=False, root=None)

Set, show or remove the dead-man ping: a URL the tick requests after each run.

An outside monitor that alerts when the request stops arriving is the only thing
that can report a clock that stopped. `url` is an http(s) address (it is the
credential of the monitor, so it is stored with the settings and only its host is
ever shown); `off` removes it; `test` sends one request now. With no option:
what is set and how the latest request went.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.tools.report(name, `*`, event=None, root=None)

Send the report that is waiting for a job now. The tick does this by itself.

`event` (failing, recovered, removed) runs the `on-failure` command for a
report made up from the job’s latest runs, and records nothing: a trial by hand.
The command is told it is a trial (`WHENTHEN_TRIAL=1`); the shipped GitHub
command then only says what it would do. A command of your own that ignores the
variable acts for real.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.tools.resume(name, `*`, root=None)

Let a paused job fire again. What it missed while paused is not replayed.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.tools.rm(name, `*`, root=None)

Remove a job from the schedule. Its definition is kept aside, and the path is returned.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.tools.run(name, `*`, root=None)

Run a job now, once, exactly as the clock would, and return the run record.

The way to test a job before trusting it: same program, same environment, same
log. It is a real run, so use it when running the task now is harmless.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.tools.runs(name, `*`, limit=10, root=None)

A job’s latest runs, newest first: status, exit code, times, the log’s last line.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]]

### whenthen.tools.script_put(name, `*`, text=None, from_=None, replace=False, root=None)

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

### whenthen.tools.show(name, `*`, root=None)

One job in full: its record, its echo line, its next fire times and its latest runs.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.tools.status(`*`, exit_code=False, root=None, clock=None)

Is everything running? The clock’s heartbeat, and each job that is failing or overdue.

`ok` is true when there is nothing to look at. Read `problems`: each line says
what is wrong and what to do. With `exit_code`, the command exits with status 1
when `ok` is false, so another program can check health with one call.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.tools.tick(`*`, root=None)

Fire whatever is due. The clock calls this once a minute; calling it by hand is harmless.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.tools.verbs *: [list](https://docs.python.org/3/builtins/stdtypes.html#list)[[Callable](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[..., [Any](https://docs.python.org/3/library/typing.html#typing.Any)]]* *= [<function add>, <function ls>, <function show>, <function rm>, <function pause>, <function resume>, <function run>, <function runs>, <function log>, <function status>, <function intents>, <function intent_add>, <function intent_rm>, <function script_put>, <function fire>, <function emit>]*

What whenthen does, as functions any surface may expose (a command line, an MCP
server, an HTTP service): the single list they are generated from.
