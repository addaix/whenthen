# ADR 0001: home, language, seams, and what version 1 contains

- Status: accepted, 2026-12-02
- Evidence: the five research reports and their synthesis in `docs/research/` (start with `docs/research/README.md`)

## Context

The need: one light interface through which an AI agent can schedule a command, once ("in 10 hours") or on a recurring rule, turn a person's English into that command and that rule, and keep a vocabulary of recurring requests; later, run a task when a condition other than time holds (a place, an event, a state). It must be usable only through agents, be thin over the schedulers that already exist, and start with cron.

What was found before building (details in the synthesis):

- No operating-system scheduler offers the same guarantees as another. cron has no one-off, no catch-up after sleep, no overlap control, no "every 90 minutes" and no record of the last run; `at` is switched off on macOS; launchd and systemd timers each add a different subset.
- Every mature scheduler separates the same things: when (trigger), what (task), how (policy: lateness, overlap, time limit), the stored records, and whatever runs a due job.
- On the one benchmark found (self-published, not peer-reviewed, older models) language models turned English into a correct cron expression about four times in five, and far less often on the hard cases. Indicative only, but enough that a model must not be the last thing between a sentence and a schedule.
- A coding agent's own scheduling tools end with its session or run in a vendor's cloud without the local files. Neither replaces a scheduler on the machine.
- In-process scheduling libraries need a resident process, which is the thing to avoid.

## Decisions

### 1. Home: a new package, `whenthen`

No existing package had scheduling as its subject; the same small "install an OS job for my own command" helper had been written several times inside unrelated packages. A scheduler does not belong inside a messaging, retrieval or session-watching package, and each of those should be able to use it without importing the others. So: a package of its own, named for the model it implements (when a condition holds, then run a task), which still reads correctly once conditions other than time arrive.

### 2. Language: Python only, standard library plus `cw`

The work is reading a few small files, comparing times and starting a process once a minute. There is no hot path. The standard library covers all of it (`zoneinfo`, `subprocess`, `fcntl`, `json`). The one dependency is `cw`, a zero-dependency adapter that generates the command line from function signatures, so there is no hand-written parser to keep in step with the functions.

Not Rust. What would change this: a requirement to run on machines with no Python, or a measured need for a tick that costs under about 20 ms. The answer then is a small Rust program that reads the same JSON records, not a port: the records are the contract.

No scheduling library is a dependency. Cron-expression maths is about 100 lines here, and only as an input convenience. `cronsim` and `cron-descriptor` are named in an issue as optional extras for richer cron syntax.

### 3. The model

- A **job** is `(trigger, task, policy)`, one JSON file.
- A **trigger** is a tagged record: `{"kind": "at", ...}`, `{"kind": "every", ...}`, `{"kind": "calendar", ...}`. The kind selects an evaluator: two pure functions giving the next and the previous fire time.
- An **occurrence** is one firing, identified by a key. For time triggers the key is the scheduled instant in UTC (`20261203T060000Z`).
- **`fire(job, occurrence)`** is the single entry point that runs a task. It refuses a key it has already seen, skips when the previous run is still going (unless the job allows overlap), builds a small fixed environment, enforces the time limit, and writes a run record and a log. Every policy lives here, behind one function.

### 4. The clock is one cron line and a stateless tick, not one cron line per job

Rejected: rendering each job as its own crontab line. That inherits every one of cron's gaps and makes cron the place where the truth about jobs is kept.

Chosen: a single crontab line runs `whenthen tick` each minute. The tick reads the job records, computes what has come due since each job was last handled, and starts `fire` for it. Consequences:

- "in 10 hours", "every 90 minutes" and "the 1st and 15th" all work on the weakest scheduler there is;
- a machine that slept runs what it missed, once, when it wakes, and the run record says how late it was;
- a later, stronger clock (a launchd agent, a systemd user timer) changes one line, not every job;
- polling a condition every minute, which the next phase needs, is the same loop.

The costs, accepted: a process start every minute (tens of milliseconds); times honoured to the minute, not the second; nothing runs while the machine sleeps.

### 5. Code does not parse English

The agent reads the person's sentence and emits typed flags (`--in 10h`, `--times 07:00 --weekdays mon-fri`). The command validates them, refuses what it cannot honour exactly, and returns a plain-English reading with the next three fire times, which the agent repeats to the person. A cron expression is accepted as input and immediately converted to the structured form; it is never the stored form.

### 6. A task is a command

One program and its arguments, no shell. The program's path is resolved and stored when the job is added, with the `PATH` it will need, because cron supplies almost none. Anything with several steps is a script stored under the data root; a Python function is reached through `whenthen call package.module:function`. A run by an agent (`claude -p …`) is a command like any other for now.

### 7. The vocabulary is data

A recurring request ("update correspondences") is a small JSON record: a key, the phrases people use, a command template with named parameters. Records live in the user's data root. Another package contributes one by handing a JSON document to `whenthen intent-add --from`; neither package imports the other. whenthen ships no entry that names a third-party command.

### 8. Guard rails in version 1

- A run started by whenthen cannot change what will run: it may not add, replace, pause, resume or remove jobs, store scripts, change the vocabulary, or install or remove the clock.
- A job that runs a stored script is bound to that script's content (its SHA-256 is stored with the job). A changed script is not run: the run is recorded as an error until the job is added again on purpose. Replacing a stored script is itself explicit (`--replace`) and names the jobs it affects.
- A job records who asked and in which words (`source`, `quote`).
- Secrets are never in a job record: a job names a file of `NAME=value` lines, read when it runs.
- Removing a job keeps its definition aside.
- The skill, not the code, carries the rule that only the person's own words schedule anything, and the review of commands that change things beyond their own data or that run an agent.

These are guards against accident and against an agent that follows its instructions loosely. They are not a security boundary: any process running as the same user can write the records directly.

### 9. The agent surface

A skill (`whenthen`) for any session, and a subagent (`whenthen-keeper`) that does multi-job set-up, script writing, audits and diagnosis in a fresh context and returns a short JSON report. Both ship inside the package (`whenthen/data/`) and are linked into a Claude Code home by `whenthen install-skills`. No hook: nothing in a scheduling request needs to run on every tool call.

## Seams

| Seam | Where | Default (works with nothing else installed) | A replacement that already exists |
|---|---|---|---|
| The clock: what wakes the tick | `clock=` on `add`, `status`, `clock`; any object with `install()`, `remove()`, `status()` | `CronClock`: one marked line in the user's crontab | a launchd agent or a systemd user timer running the same `tick` command |
| Trigger kinds | `triggers.EVALUATORS`: kind → (next, previous) | `at`, `every`, `calendar` | a predicate polled by the tick; RFC 5545 recurrence rules; `cronsim` for full cron syntax |
| Where records live | `root=` on every function; the stores are `MutableMapping`s of JSON records | files under `~/.local/share/whenthen/` (or `$WHENTHEN_DATA_DIR`) | any mapping-shaped store |
| How a due occurrence is started | `spawn=` on `tick` | a detached `whenthen fire` process on this machine | a transient systemd unit; the same command over SSH on another machine |

NOT seams (decided, and deliberately closed for now): the run-record and job-record formats; the policy fields; the command-line adapter; the task kind (only `command`; a second kind is an issue, not a hidden switch); English parsing (there is none, by decision 5).

One-command test of the whole path with every seam on a test double: `pytest tests/test_tools.py::test_smoke_add_tick_run_status`.

## Version 1 against later

| In version 1 | Later (each filed as an issue) |
|---|---|
| one-off jobs (`--in`, `--at`), intervals (`--every`), calendar rules (`--times` with weekdays, days of the month, months), cron expressions as input | "every other Friday", "last day of the month", "first Monday"; several triggers on one job; end conditions |
| the cron clock | launchd and systemd clocks; rendering a job natively to an OS scheduler where exact timing or wake-from-sleep matters |
| catch-up after sleep, a grace period, overlap skip or allow, a time limit, pause and resume | retries with back-off, jitter, "replace the running one", a policy for exit codes that mean "do not retry" |
| run records, logs, `status` reporting failing jobs, overdue jobs and a stopped clock | telling the person without being asked: a push, an entry in an attention list, a dead-man ping |
| commands, stored scripts, Python functions | a first-class agent task with its own limits and result contract |
| the vocabulary, contributed as JSON; a job bound to its script's hash | packages shipping their entries; typed parameters |
| `fire <job> --occurrence <key>` callable by any outside program | conditions other than time: predicates polled by the tick, events from outside, places (as named-place events from a phone, never coordinates in the store) |
| this machine (the record stores the machine it was added on; nothing reads it yet) | honouring that field when a data root is shared; fan-out to other machines |
| owner's-words rule and risk review in the skill | a risk floor enforced in code |

## Consequences

- An agent can be handed "do this every weekday at six" and return a checked job and one line to read back, without knowing cron.
- The registry is readable JSON, so any other tool (a dashboard, a second implementation) can read it without importing whenthen.
- Adding a condition that is not a time is an addition (an evaluator, or a caller of `fire`), not a change to jobs, policy or records.
- Because the tick is the only thing cron runs, a broken interpreter path stops every job at once; `whenthen status` reports a clock that has stopped ticking, and nothing reports it unasked until the "telling the person" issue is done. Until then the readers of `status` are the agents: the skill makes every scheduling request start with `whenthen status` and repeat any problem it lists.
