# whenthen.core

The engine: a job is `(trigger, task, policy)`; a tick finds what is due; `fire` runs it.

Three verbs carry the whole design.

- [`make_job()`](#whenthen.core.make_job) builds and checks a job record (plain JSON) and [`put_job()`](#whenthen.core.put_job)
  stores it.
- [`tick()`](#whenthen.core.tick) is stateless: it derives what is due from the records and the time it
  is given, claims each due occurrence by writing its key, and starts one detached
  `fire` per occurrence. Nothing is held in memory between ticks, so a tick that
  crashes is repaired by the next one, and a machine that slept catches up on waking.
- [`fire()`](#whenthen.core.fire) is the single entry point every run goes through, whoever asks: the
  tick, a person (`whenthen run`), or an outside program with an event. Dedupe by occurrence
  key, the overlap lock, the environment, the timeout, the log and the run record
  all live here and nowhere else.

That last point is the seam for conditions that are not about time: anything that
can decide “now” calls `fire` with a key of its own and inherits every guarantee.

The tick knows nothing about time: it asks each job’s trigger whether an occurrence
is due ([`whenthen.triggers.due()`](whenthen.triggers.html.md#whenthen.triggers.due)), so a new kind of condition is an entry in
[`whenthen.triggers.KINDS`](whenthen.triggers.html.md#whenthen.triggers.KINDS) and no change here.

Keyword arguments with working defaults: `root` (the data directory), `now` (the
time, for tests and replays), and `spawn` (how the tick starts a run, for a program
that embeds the tick; default a detached process).

### Module Attributes

| [`FIRE_ENV`](#whenthen.core.FIRE_ENV)               | Set in the environment of every task whenthen runs.                                                                                                             |
|-------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`BASE_ENV`](#whenthen.core.BASE_ENV)               | Variables copied from the firing process into a task's environment.                                                                                             |
| [`STALE_CLOCK_SECONDS`](#whenthen.core.STALE_CLOCK_SECONDS)    | The clock is called stale when its last tick is older than this many seconds.                                                                                   |
| [`UNSTARTED_SECONDS`](#whenthen.core.UNSTARTED_SECONDS)      | An occurrence the tick claimed is reported if it has no run record after this long.                                                                             |
| [`MAX_CLOCK_LOG_BYTES`](#whenthen.core.MAX_CLOCK_LOG_BYTES)    | The clock's own log (what the tick wrote to stderr) is cut back when it passes this size.                                                                       |
| [`LOG_LOOK_S`](#whenthen.core.LOG_LOOK_S)             | Seconds between two looks at a log that is kept short while its task runs.                                                                                      |
| [`LOG_KEPT_BYTES`](#whenthen.core.LOG_KEPT_BYTES)         |                                                                                                                                                                 |
| [`MAX_PIPE_BYTES`](#whenthen.core.MAX_PIPE_BYTES)         | What a pipe can hold at most (Linux, unprivileged), and how much is read of it at a time.                                                                       |
| [`DFLT_KEEP_RUNS`](#whenthen.core.DFLT_KEEP_RUNS)         | Run records (and their logs) kept per job; older ones are dropped after each run.                                                                               |
| [`KEEP_TRIED_RUNS`](#whenthen.core.KEEP_TRIED_RUNS)        | Beyond those, this many older failed runs of a streak that is still going are kept too, so that a job whose runs are mostly skipped still shows its failures.   |
| [`MAX_DELAY_SECONDS`](#whenthen.core.MAX_DELAY_SECONDS)      | The longest a job's start may be delayed after the tick finds it due.                                                                                           |
| [`MIN_CATCH_UP_GAP_S`](#whenthen.core.MIN_CATCH_UP_GAP_S)     | `catch_up=all` starts one occurrence per tick (a minute), so gaps must be at least two ticks.                                                                   |
| [`PROBE_GRACE_S`](#whenthen.core.PROBE_GRACE_S)          | Seconds a run that replaces the previous one waits for it to end (it is stopped, then killed).                                                                  |
| [`ANY_MACHINE`](#whenthen.core.ANY_MACHINE)            | the tick never skips it.                                                                                                                                        |
| [`FAILED_STATUSES`](#whenthen.core.FAILED_STATUSES)        | Run statuses that mean the task did not do its work.                                                                                                            |
| [`AGENT_LOG_BYTES`](#whenthen.core.AGENT_LOG_BYTES)        | How much of the end of a run's log is read for an agent's result.                                                                                               |
| [`DFLT_RETRY_AFTER_S`](#whenthen.core.DFLT_RETRY_AFTER_S)     | Seconds between a failed attempt and its retry when the job gives no `retry_after`.                                                                             |
| [`MAX_RETRIES`](#whenthen.core.MAX_RETRIES)            | The most retries a job can ask for.                                                                                                                             |
| [`EVENT_FILE_ENV`](#whenthen.core.EVENT_FILE_ENV)         | a JSON file, a CloudEvent.                                                                                                                                      |
| [`MAX_EVENT_BYTES`](#whenthen.core.MAX_EVENT_BYTES)        | The largest event, its data included, and how many may wait for one job.                                                                                        |
| [`MAX_EVENT_ATTRIBUTE`](#whenthen.core.MAX_EVENT_ATTRIBUTE)    | The longest id, source or subject of an event.                                                                                                                  |
| [`PLACE_EVENTS`](#whenthen.core.PLACE_EVENTS)           | its name is the subject, and they carry nothing else, so that no coordinate is ever stored or logged here.                                                      |
| [`MAX_EVENT_HOPS`](#whenthen.core.MAX_EVENT_HOPS)         | How many events may follow from one another (a job that an event started sends one, and so on): two jobs that answer each other stop there.                     |
| [`MIN_CHECK_GRACE_S`](#whenthen.core.MIN_CHECK_GRACE_S)      | its run starts a tick after the answer.                                                                                                                         |
| [`MAX_RESPAWNS`](#whenthen.core.MAX_RESPAWNS)           | A claimed occurrence whose run never started, or a retry that never ran (the job was busy, or its run never came up), is started again at most this many times. |
| [`LOST_RETRY_LOOK_S`](#whenthen.core.LOST_RETRY_LOOK_S)      | How often the tick looks for records that say `retrying` with no retry left (each look reads every record kept).                                                |
| [`STATE_LOCK_WAIT_S`](#whenthen.core.STATE_LOCK_WAIT_S)      | How long a reader-writer of a job's state waits for another one to finish.                                                                                      |
| [`TICK_STATE_LOCK_WAIT_S`](#whenthen.core.TICK_STATE_LOCK_WAIT_S) | it holds the tick lock meanwhile, so a job held longer is left to the next tick rather than delaying every other job (#128).                                    |

### Functions

| [`belongs_here`](#whenthen.core.belongs_here)(job)                                 | Whether the tick of this machine runs the job: it was added here, or is for any machine.                                                                           |
|----------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`clock_heartbeat`](#whenthen.core.clock_heartbeat)(\*[, root, now])                  | When the tick last ran, and whether that is too long ago.                                                                                                          |
| [`command_task`](#whenthen.core.command_task)(argv, \*[, cwd, env, env_file])      | A command task: one program and its arguments, run without a shell.                                                                                                |
| [`describe_task`](#whenthen.core.describe_task)(task)                               | A task as one line a person can read (and, for a command, paste into a shell).                                                                                     |
| [`emit`](#whenthen.core.emit)(type, \*[, id, source, subject, data, ...])  | Say that something happened: every job that listens for it runs once, and this returns at once.                                                                    |
| [`event_path`](#whenthen.core.event_path)(name, occurrence, root)                | Where the event an occurrence is a run of is kept, beside its run record.                                                                                          |
| [`events_waiting`](#whenthen.core.events_waiting)(name, \*[, root])                  | How many events wait for job `name` to be free.                                                                                                                    |
| [`failures_in_a_row`](#whenthen.core.failures_in_a_row)(records, \*[, since])           | How many of the latest runs failed, counting back from the newest.                                                                                                 |
| [`file_sha256`](#whenthen.core.file_sha256)(path)                                 | The SHA-256 of a file's bytes, as hex.                                                                                                                             |
| [`fire`](#whenthen.core.fire)(name, \*[, occurrence, scheduled_for, ...])  | Run job `name` once, for one occurrence, and return the run record (see `_fire()`).                                                                                |
| [`fire_detached`](#whenthen.core.fire_detached)(name, \*[, occurrence, ...])        | Start a run of the job and return at once: what [`fire()`](#whenthen.core.fire) does, in a process of its own, which records how it ended. |
| [`get_job`](#whenthen.core.get_job)(name, \*[, root])                         | The job called `name`; an error naming the jobs that exist when there is none.                                                                                     |
| [`iso`](#whenthen.core.iso)(when)                                         | An instant as ISO text in UTC, to the second.                                                                                                                      |
| [`iter_runs`](#whenthen.core.iter_runs)(name, \*[, root])                       | A job's run records, newest first, each read only when asked for.                                                                                                  |
| [`job_state`](#whenthen.core.job_state)(job, \*[, root, now])                   | `paused`, `done` (it will never fire again), `waiting` (for an event) or `active`.                                                                                 |
| [`job_state_lock`](#whenthen.core.job_state_lock)(name, \*[, root, wait])            | Hold job `name`'s state lock: one read and the write made from it at a time (#123).                                                                                |
| [`jobs_store`](#whenthen.core.jobs_store)([root])                                | Job definitions by name.                                                                                                                                           |
| [`make_job`](#whenthen.core.make_job)(name, \*, trigger, task[, overlap, ...]) | A checked job record, not yet stored.                                                                                                                              |
| [`next_run`](#whenthen.core.next_run)(job, \*[, root, now])                    | The first occurrence not yet handled (`None` if paused, finished, or not forecastable).                                                                            |
| [`of_definition`](#whenthen.core.of_definition)(records, since)                     | The `records` (newest first) of the job's definition of `since`; all without one.                                                                                  |
| [`put_job`](#whenthen.core.put_job)(job, \*[, replace, root])                 | Store `job`.                                                                                                                                                       |
| [`record_stem`](#whenthen.core.record_stem)(occurrence)                           | The file name a run record gets for an occurrence key.                                                                                                             |
| [`refuse_inside_a_run`](#whenthen.core.refuse_inside_a_run)(what)                         | Raise when this process was started by whenthen: a scheduled run may not `what`.                                                                                   |
| [`remove_job`](#whenthen.core.remove_job)(name, \*[, root])                      | Take a job out of the schedule.                                                                                                                                    |
| [`resolve_program`](#whenthen.core.resolve_program)(program, \*[, path, cwd])         | The absolute path of `program`, looked up on `path` as the scheduler would.                                                                                        |
| [`run_command`](#whenthen.core.run_command)(task, env, log_path, timeout_s, \*)   | Run the task; return `(status, exit_code, detail)`.                                                                                                                |
| [`run_lock_path`](#whenthen.core.run_lock_path)(root, name, key)                    | The lock one run (a job's occurrence) holds from before its record is written until it ends.                                                                       |
| [`running`](#whenthen.core.running)(name, \*[, root, not_pid])                | The record of a run of `name` that is going on right now, if there is one (not `not_pid`'s).                                                                       |
| [`runs`](#whenthen.core.runs)(name, \*[, limit, root])                     | A job's latest run records, newest first.                                                                                                                          |
| [`runs_counted`](#whenthen.core.runs_counted)(name, \*[, root])                    | How many runs job `name`'s state says it has started; 0 when it says nothing of it.                                                                                |
| [`runs_dir`](#whenthen.core.runs_dir)(name[, root])                            | The folder of one job's run records and logs.                                                                                                                      |
| [`set_paused`](#whenthen.core.set_paused)(name, paused, \*[, root, now])         | Pause or resume a job.                                                                                                                                             |
| [`spawn_detached`](#whenthen.core.spawn_detached)(argv, \*, root)                    | Start `argv` in a session of its own, pointed at `root`; what it cannot say goes to the clock log.                                                                 |
| [`state_problem`](#whenthen.core.state_problem)(name, \*[, root])                   | What is wrong with job `name`'s state file, in words; `None` when it is fine or absent.                                                                            |
| [`state_store`](#whenthen.core.state_store)([root])                               | Per job, the last occurrence the tick handled.                                                                                                                     |
| [`still_waits`](#whenthen.core.still_waits)(name, \*[, root])                     | Whether the tick would still start something of a job whose definition or state is damaged: a retry, or a claimed run that never came up.                          |
| [`stopped_by_state`](#whenthen.core.stopped_by_state)(job, \*[, root])                 | What in `job`'s state file keeps it from running, in words, or `None`.                                                                                             |
| [`tail`](#whenthen.core.tail)(path, \*[, limit, since])                    | The last non-empty line of a log written after byte `since`, read from its tail only.                                                                              |
| [`task_environment`](#whenthen.core.task_environment)(task, \*, name, occurrence)      | The environment a task runs with: a small base, the task's own, the file's, ours.                                                                                  |
| [`this_machine`](#whenthen.core.this_machine)()                                    | The name a new job is bound to: a stable one (on macOS the host name changes with the network).                                                                    |
| [`tick`](#whenthen.core.tick)(\*[, root, now, spawn, look, only])          | Fire every job that is due at `now`; return what was done.                                                                                                         |
| [`unstarted`](#whenthen.core.unstarted)(job, \*[, root, now])                   | The occurrence the tick claimed for `job` that never got a run record, if any.                                                                                     |
| [`utcnow`](#whenthen.core.utcnow)()                                          | Now, in UTC.                                                                                                                                                       |
| [`within_end`](#whenthen.core.within_end)(job, instants, \*[, fired])            | The instants that fall inside the job's own end conditions (`until`, and `count` less `fired`).                                                                    |

### Exceptions

| [`JobError`](#whenthen.core.JobError)         | A job could not be made, found or run as asked.                                                             |
|-------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------|
| [`StateFileError`](#whenthen.core.StateFileError)   | A job's state file holds something the scheduler cannot use.                                                |
| [`StateLockTimeout`](#whenthen.core.StateLockTimeout) | A job's state stayed locked longer than [`STATE_LOCK_WAIT_S`](#whenthen.core.STATE_LOCK_WAIT_S). |

### whenthen.core.AGENT_LOG_BYTES *= 1000000*

How much of the end of a run’s log is read for an agent’s result.

### whenthen.core.ANY_MACHINE *= '\*'*

the tick never skips it.

* **Type:**
  A job’s `machine` that means “whichever machine ticks”

### whenthen.core.BASE_ENV *= ('HOME', 'USER', 'LOGNAME', 'SHELL', 'LANG', 'LC_ALL', 'TMPDIR')*

Variables copied from the firing process into a task’s environment. A scheduler
hands a job almost nothing; these are the ones a program needs to find its home.

### whenthen.core.DFLT_KEEP_RUNS *= 200*

Run records (and their logs) kept per job; older ones are dropped after each run.

### whenthen.core.DFLT_RETRY_AFTER_S *= 60*

Seconds between a failed attempt and its retry when the job gives no `retry_after`.

### whenthen.core.EVENT_FILE_ENV *= 'WHENTHEN_EVENT_FILE'*

a JSON file, a CloudEvent.

* **Type:**
  Where a run started by an event ([`emit()`](#whenthen.core.emit)) finds it

### whenthen.core.FAILED_STATUSES *= ('failed', 'timeout', 'error', 'interrupted')*

Run statuses that mean the task did not do its work.

### whenthen.core.FIRE_ENV *= 'WHENTHEN_FIRE'*

Set in the environment of every task whenthen runs. `put_job` refuses to add a
job when it is present: a scheduled run may not schedule more runs.

### *exception* whenthen.core.JobError

Bases: [`WhenthenError`](whenthen.errors.html.md#whenthen.errors.WhenthenError), [`ValueError`](https://docs.python.org/3/builtins/exceptions.html#ValueError)

A job could not be made, found or run as asked.

### whenthen.core.KEEP_TRIED_RUNS *= 20*

Beyond those, this many older failed runs of a streak that is still going are kept
too, so that a job whose runs are mostly skipped still shows its failures. It is
also the longest failure streak a job can be asked to reach.

### whenthen.core.LOG_KEPT_BYTES *= 4096*

… and how much of its end is kept when it is emptied.

### whenthen.core.LOG_LOOK_S *= 0.05*

Seconds between two looks at a log that is kept short while its task runs.

### whenthen.core.LOST_RETRY_LOOK_S *= 600*

How often the tick looks for records that say `retrying` with no retry left (each look
reads every record kept).

### whenthen.core.MAX_CLOCK_LOG_BYTES *= 1000000*

The clock’s own log (what the tick wrote to stderr) is cut back when it passes this size.

### whenthen.core.MAX_DELAY_SECONDS *= 600*

The longest a job’s start may be delayed after the tick finds it due.

### whenthen.core.MAX_EVENT_ATTRIBUTE *= 200*

The longest id, source or subject of an event.

### whenthen.core.MAX_EVENT_BYTES *= 64000*

The largest event, its data included, and how many may wait for one job.

### whenthen.core.MAX_EVENT_HOPS *= 10*

How many events may follow from one another (a job that an event started sends one, and
so on): two jobs that answer each other stop there.

### whenthen.core.MAX_PIPE_BYTES *= 1048576*

What a pipe can hold at most (Linux, unprivileged), and how much is read of it at a time.

### whenthen.core.MAX_RESPAWNS *= 3*

A claimed occurrence whose run never started, or a retry that never ran (the job was busy,
or its run never came up), is started again at most this many times.

### whenthen.core.MAX_RETRIES *= 10*

The most retries a job can ask for.

### whenthen.core.MIN_CATCH_UP_GAP_S *= 120.0*

`catch_up=all` starts one occurrence per tick (a minute), so gaps must be at least two ticks.

### whenthen.core.MIN_CHECK_GRACE_S *= 120*

its run starts a tick after the answer.

* **Type:**
  The shortest grace of a job with a check

### whenthen.core.PLACE_EVENTS *= re.compile('place[.:]', re.IGNORECASE)*

its name is the subject, and
they carry nothing else, so that no coordinate is ever stored or logged here.

* **Type:**
  Events about a place (`place.entered`, `place.left`)

### whenthen.core.PROBE_GRACE_S *= 0.1*

Seconds a run that replaces the previous one waits for it to end (it is stopped, then killed).
How long a run waits for a job lock that looks taken before it counts as overlapping:
longer than a probe (`store.lock_held`) holds a shared lock, far shorter than any run.

### whenthen.core.STALE_CLOCK_SECONDS *= 180*

The clock is called stale when its last tick is older than this many seconds.

### whenthen.core.STATE_LOCK_WAIT_S *= 60.0*

How long a reader-writer of a job’s state waits for another one to finish.

### *exception* whenthen.core.StateFileError

Bases: [`WhenthenError`](whenthen.errors.html.md#whenthen.errors.WhenthenError)

A job’s state file holds something the scheduler cannot use.

### *exception* whenthen.core.StateLockTimeout

Bases: [`WhenthenError`](whenthen.errors.html.md#whenthen.errors.WhenthenError)

A job’s state stayed locked longer than [`STATE_LOCK_WAIT_S`](#whenthen.core.STATE_LOCK_WAIT_S).

### whenthen.core.TICK_STATE_LOCK_WAIT_S *= 2.0*

it holds the tick lock meanwhile, so a job
held longer is left to the next tick rather than delaying every other job (#128).

* **Type:**
  How long the tick waits for a job’s state

### whenthen.core.UNSTARTED_SECONDS *= 120*

An occurrence the tick claimed is reported if it has no run record after this long.

### whenthen.core.belongs_here(job)

Whether the tick of this machine runs the job: it was added here, or is for any machine.

A data root shared between machines holds every machine’s jobs; each machine’s
tick runs only its own. A record written before jobs were bound to a machine
(without `machine_bound`: its `machine` was the host name of the day, for
information only) runs anywhere, as does one without a machine.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### whenthen.core.clock_heartbeat(`*`, root=None, now=None)

When the tick last ran, and whether that is too long ago.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.core.command_task(argv, `*`, cwd=None, env=None, env_file=None)

A command task: one program and its arguments, run without a shell.

The program is pinned to its absolute path and the `PATH` of the caller is kept
with the task (unless `env` gives one), so the run finds the same tools the
caller has. `env` holds names and values that are not secret; secrets belong
in `env_file` (`NAME=value` lines), read when the task runs and never copied
into the record.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.core.describe_task(task)

A task as one line a person can read (and, for a command, paste into a shell).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.core.emit(type, `*`, id=None, source=None, subject=None, data=None, at=None, root=None, now=None, spawn=None)

Say that something happened: every job that listens for it runs once, and this
returns at once.

The event is put in each job’s state, then the jobs that are free are started
([`tick()`](#whenthen.core.tick) with `only`); the others’ runs start at a later tick, oldest event
first. An event is the same event when its `source` and `id` are, and sending it
again is safe. `at` is when it happened: a job’s grace counts from it.

The task finds the event, its `data` included, as a JSON file (a CloudEvent) at
[`EVENT_FILE_ENV`](#whenthen.core.EVENT_FILE_ENV). It is written by whoever sent it.

Returns the `event` without its data and, under `jobs`, what became of it for each
job that listens: `started`, `queued`, `duplicate`, `paused`, `done`,
`missed` (older than the job’s grace), `itself` (a job is not run by its own
event), or `refused` with why: send that one again. `unreadable` lists the jobs
whose definition is damaged, when there are any: sending again does not help them.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.core.event_path(name, occurrence, root)

Where the event an occurrence is a run of is kept, beside its run record.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### whenthen.core.events_waiting(name, `*`, root=None)

How many events wait for job `name` to be free.

* **Return type:**
  [`int`](https://docs.python.org/3/builtins/functions.html#int)

### whenthen.core.failures_in_a_row(records, `*`, since=None)

How many of the latest runs failed, counting back from the newest.

`since` (an ISO instant: when the job was added or last replaced) leaves out the
runs of an earlier definition of the job, which say nothing about this one.

* **Return type:**
  [`int`](https://docs.python.org/3/builtins/functions.html#int)

### whenthen.core.file_sha256(path)

The SHA-256 of a file’s bytes, as hex.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.core.fire(name, `*`, occurrence=None, scheduled_for=None, source='manual', coalesced=False, attempt=1, defined_at=None, root=None, now=None, keep_runs=200)

Run job `name` once, for one occurrence, and return the run record (see `_fire()`).

The run holds its own lock for as long as it lasts, so that a `started` record
can be told from one a dead run left.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.core.fire_detached(name, `*`, occurrence=None, scheduled_for=None, source='manual', root=None, spawn=None)

Start a run of the job and return at once: what [`fire()`](#whenthen.core.fire) does, in a process of
its own, which records how it ended.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.core.get_job(name, `*`, root=None)

The job called `name`; an error naming the jobs that exist when there is none.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.core.iso(when)

An instant as ISO text in UTC, to the second.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.core.iter_runs(name, `*`, root=None)

A job’s run records, newest first, each read only when asked for.

One that says `started` and whose run is over reads as `interrupted`. One that
another machine started (a shared data root) stays `started`: it cannot be known here.

* **Return type:**
  [`Iterator`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Iterator)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]]

### whenthen.core.job_state(job, `*`, root=None, now=None)

`paused`, `done` (it will never fire again), `waiting` (for an event) or `active`.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.core.job_state_lock(name, `*`, root=None, wait=None)

Hold job `name`’s state lock: one read and the write made from it at a time (#123).

The tick’s pass over the job, a run setting, replacing or dropping its retry, and a
pause or resume all read the job’s state and write it back; without one lock a
write made from a stale read erases another occurrence’s retry. Re-entrant within a
thread. Waits at most `wait` seconds (default [`STATE_LOCK_WAIT_S`](#whenthen.core.STATE_LOCK_WAIT_S)), then
raises [`StateLockTimeout`](#whenthen.core.StateLockTimeout).

* **Return type:**
  [`Iterator`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Iterator)[[`None`](https://docs.python.org/3/builtins/constants.html#None)]

### whenthen.core.jobs_store(root=None)

Job definitions by name.

* **Return type:**
  [`MutableMapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.MutableMapping)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.core.make_job(name, `*`, trigger, task, overlap='skip', timeout_s=None, misfire_grace_s=None, delay_s=None, jitter_s=None, on_failure_streak=None, ping_url=None, on_failure_task=None, owner_repo=None, subscription_only=None, machine=None, until=None, count=None, catch_up='latest', retry=None, retry_after_s=None, no_retry_on=None, retry_on=None, confirmed_by=None, review=None, source=None, quote=None, intent=None, now=None)

A checked job record, not yet stored.

`overlap` says what to do when the previous run is still going (`skip`, `allow` or
`replace`: stop the previous run, then start); `timeout_s` stops a run that outlives it; `misfire_grace_s` is how
late an occurrence may start (`None`: however late, once); `delay_s` is how
long a run the tick starts waits before its task begins, so that jobs falling due
on the same tick do not all start in the same second. `on_failure_streak` is
how many failed runs in a row get the job reported (`None`: the installation’s
number; `0`: never), and `owner_repo` (`owner/name`) is the repository the
job belongs to, for a report that goes to one ([`whenthen.alerts`](whenthen.alerts.html.md#module-whenthen.alerts)).
`subscription_only` refuses to start an agent run while an API-key route exists
([`whenthen.guards`](whenthen.guards.html.md#module-whenthen.guards)); `None` turns it on when the program is `claude`.
`catch_up` says what a job does for occurrences missed while the machine slept:
`latest` runs the last one (default), `all` runs each, one per tick, oldest first
(`misfire_grace_s` still drops the ones that are too late). `until` (an ISO instant) and `count` end the job: no occurrence after the instant
runs, and no more than `count` do. `retry` is how many more attempts a failed run gets within the same occurrence,
`retry_after_s` the wait before each, and `no_retry_on` the exit codes that mean
a retry will not help; `retry_on` instead lists the only exit codes that are
retried (a run stopped by its timeout has no code, so it is not retried either). `machine` is the machine whose tick runs the job (default: this one; `*` for
whichever machine ticks, which is what a root that only one machine uses needs
when its host name may change). `confirmed_by` is who saw the command and said yes,
and `review` the reasons it was marked ([`whenthen.risk`](whenthen.risk.html.md#module-whenthen.risk)). `source` and
`quote` record who asked and in which words.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.core.next_run(job, `*`, root=None, now=None)

The first occurrence not yet handled (`None` if paused, finished, or not forecastable).

It can be in the past: an occurrence that came due while the machine slept is
fired, late, by the next tick. With `now`, a remembered occurrence later than
`now` (written while the machine’s clock was wrong) is disregarded, as the tick does.

* **Return type:**
  [`datetime`](https://docs.python.org/3/library/datetime.html#datetime.datetime) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.core.of_definition(records, since)

The `records` (newest first) of the job’s definition of `since`; all without one.

A record names its definition (`defined_at`), so a clock that stepped back between
the two neither makes a run of an earlier one count nor leaves out one of this one
(#140); the order of the records is still the clock’s. A record written before it did is told by its time, and ends the reading when
it is older than the definition.

```pycon
>>> new, old = "2026-01-02T00:00:00+00:00", "2026-01-01T00:00:00+00:00"
>>> records = [{"defined_at": old, "ended_at": new}, {"defined_at": new, "ended_at": old}]
>>> list(of_definition(records, new)) == records[1:]
True
```

* **Return type:**
  [`Iterator`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Iterator)[[`Mapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Mapping)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]]

### whenthen.core.put_job(job, `*`, replace=False, root=None)

Store `job`. Refuses a name that exists unless `replace`; refuses inside a run.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.core.record_stem(occurrence)

The file name a run record gets for an occurrence key.

Keys come from outside too (an event’s id), so any non-empty text is a key and
two keys that differ at all are different occurrences, on a file system that
ignores case as well. A plain lower-case key is its own file name, a key whenthen
made keeps its readable form, and anything else is named by its hash. The key
itself is always in the record.

```pycon
>>> record_stem('20261203T060000Z'), record_stem('evt-42')
('20261203t060000z', 'evt-42')
>>> record_stem('Order:17/a') == record_stem('order:17/a')
False
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.core.refuse_inside_a_run(what)

Raise when this process was started by whenthen: a scheduled run may not `what`.

Every verb that changes what will run (jobs, scripts, the vocabulary, the clock)
calls this. It is a guard against accident and against an agent that follows its
instructions loosely, not a security boundary: a process running as the same
user can always write the files directly.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.core.remove_job(name, `*`, root=None)

Take a job out of the schedule. Its definition is kept under `removed/`.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### whenthen.core.resolve_program(program, `*`, path=None, cwd=None)

The absolute path of `program`, looked up on `path` as the scheduler would.

A job stores an absolute program path because the process that fires it has a
minimal `PATH`; resolving when the job is made is what turns “command not
found, every tick, silently” into an error the person sees at once.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.core.run_command(task, env, log_path, timeout_s, `*`, max_log_bytes=None, leave_nothing=False)

Run the task; return `(status, exit_code, detail)`. Output goes to the log.

`max_log_bytes` empties the log (but for its end) each time it passes that size, for
output nobody keeps. `leave_nothing` also stops what the task left running when it ended.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`int`](https://docs.python.org/3/builtins/functions.html#int) | [`None`](https://docs.python.org/3/builtins/constants.html#None), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.core.run_lock_path(root, name, key)

The lock one run (a job’s occurrence) holds from before its record is written until it ends.

It is the proof that the run behind a `started` record is alive: a pid can be reused
after a reboot, and the job’s own lock is held by one run at a time (not by overlapping
`--overlap allow` runs).

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### whenthen.core.running(name, `*`, root=None, not_pid=None)

The record of a run of `name` that is going on right now, if there is one (not `not_pid`’s).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.core.runs(name, `*`, limit=10, root=None)

A job’s latest run records, newest first.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]]

### whenthen.core.runs_counted(name, `*`, root=None)

How many runs job `name`’s state says it has started; 0 when it says nothing of it.

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)

### whenthen.core.runs_dir(name, root=None)

The folder of one job’s run records and logs.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### whenthen.core.set_paused(name, paused, `*`, root=None, now=None)

Pause or resume a job. Resuming does not replay what was missed while paused: a
recurring job’s retry that came due meanwhile will not run. One still ahead does, and
so does that of a one-off or an event, whose run is all there is of it.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.core.spawn_detached(argv, `*`, root)

Start `argv` in a session of its own, pointed at `root`; what it cannot say goes to the clock log.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.core.state_problem(name, `*`, root=None)

What is wrong with job `name`’s state file, in words; `None` when it is fine or absent.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.core.state_store(root=None)

Per job, the last occurrence the tick handled.

* **Return type:**
  [`MutableMapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.MutableMapping)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.core.still_waits(name, `*`, root=None)

Whether the tick would still start something of a job whose definition or state is
damaged: a retry, or a claimed run that never came up. Not of one with a check, which
[`tick()`](#whenthen.core.tick) leaves alone (#149).

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### whenthen.core.stopped_by_state(job, `*`, root=None)

What in `job`’s state file keeps it from running, in words, or `None`.

A file that holds nothing readable stops only a job with a count, which would start
over; any other job runs on, and its next start writes the file afresh. A job with a
condition to ask is stopped by anything else that is wrong. One without starts when the
tick can go on from what the file holds: a `fired` that can still be counted from, an
empty value that is no state or an empty occurrence, and, for an event’s job, any of
these, for it does not look at them. A count needs a state to be in the file.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.core.tail(path, `*`, limit=4096, since=0)

The last non-empty line of a log written after byte `since`, read from its tail only.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.core.task_environment(task, `*`, name, occurrence, root=None)

The environment a task runs with: a small base, the task’s own, the file’s, ours.

A data root that is not the default one is named in it, unless the task names one
itself: a `whenthen emit` in the task is then heard by the jobs beside it.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.core.this_machine()

The name a new job is bound to: a stable one (on macOS the host name changes with the network).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.core.tick(`*`, root=None, now=None, spawn=None, look=None, only=None)

Fire every job that is due at `now`; return what was done.

`only` looks at those jobs and no other, and is not the clock’s tick: it leaves the
heartbeat, by which a stopped clock is told, as it is.

The tick asks each job’s trigger one question ([`whenthen.triggers.due()`](whenthen.triggers.html.md#whenthen.triggers.due)) and
knows nothing about instants. Each due occurrence is claimed (its key and the
trigger’s new state written to the state store) before its run is started, so a
second tick cannot start it again; if the run cannot be started the claim is
undone and the next tick retries. An occurrence later than the job’s grace is
recorded as missed and not run.

`given_up` lists the occurrences the tick stopped starting again: a retry’s
(`{"job", "occurrence", "retry"}`, its record ended as a failure) and a
`catch_up="all"` job’s lost claim (`{"job", "occurrence", "respawns"}`, recorded
`error`: a job that never runs is a failure, #136).

`spawn(occurrence, *, root)` starts one run; the default starts a detached
`whenthen fire` on this machine. It is a seam for a Python caller that embeds
the tick (and for tests); the tick that cron runs always uses the default. It is
called once the job’s state lock is let go, so a `spawn` that runs the task
in-process holds nothing another run of the job needs; a start that fails gives
the occurrence back, except what another writer changed meanwhile.

A job with a condition (`--when`) is asked about when it is time:
`look(name, *, root)` starts that (default: a detached `whenthen check`), and a
later tick finds in the job’s state what the look answered. `looking` lists them.

A job whose state another writer holds past [`TICK_STATE_LOCK_WAIT_S`](#whenthen.core.TICK_STATE_LOCK_WAIT_S) is
listed under `busy` and left to the next tick. A failed start whose claim could
not be given back even then is listed under `not_given_back`, with what happens to
it: the claim stays, a `catch_up="all"` job claims nothing after it, and
[`unstarted()`](#whenthen.core.unstarted) starts it again once it is [`UNSTARTED_SECONDS`](#whenthen.core.UNSTARTED_SECONDS) old (a
coalescing job’s next occurrence is claimed over it instead). A restart of such a claim, or of a retry,
that fails to start is not given back either: it stays claimed and is started again
later, at most [`MAX_RESPAWNS`](#whenthen.core.MAX_RESPAWNS) times, so that bound cannot be undone.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.core.unstarted(job, `*`, root=None, now=None)

The occurrence the tick claimed for `job` that never got a run record, if any.

The tick claims an occurrence, then starts its run in another process. If that
process never came up (a broken interpreter, a bad flag), nothing else would say.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.core.utcnow()

Now, in UTC.

* **Return type:**
  [`datetime`](https://docs.python.org/3/library/datetime.html#datetime.datetime)

### whenthen.core.within_end(job, instants, `*`, fired=0)

The instants that fall inside the job’s own end conditions (`until`, and `count` less `fired`).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`datetime`](https://docs.python.org/3/library/datetime.html#datetime.datetime)]
