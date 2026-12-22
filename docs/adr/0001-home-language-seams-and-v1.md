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
- A **trigger** is a tagged record: `{"kind": "at", ...}`, `{"kind": "every", ...}`, `{"kind": "calendar", ...}`, `{"kind": "event", ...}`. The kind answers one question for the tick, `due(trigger, state, since, now)`: is an occurrence due, under which key, and what should be remembered. The tick knows nothing about instants. The three time kinds answer from a next and a previous fire time; the `event` kind always answers no, because its occurrences arrive from outside.
- An **occurrence** is one firing, identified by a key. For time triggers the key is the scheduled instant in UTC (`20261203T060000Z`); for an event it is whatever identifies the event, any non-empty text.
- **`fire(job, occurrence)`** is the single entry point that runs a task. It refuses a key it has already seen, skips when the previous run is still going (unless the job allows overlap), builds a small fixed environment, enforces the time limit on the task and on everything the task started, and writes a run record and a log. Every policy lives here, behind one function.
- A trigger that does not recur by itself (a one-off, an event) is never used up by a busy job: the tick leaves a one-off due until the job is free, and an event that finds the job busy is answered `busy`, unrecorded, so its sender can send it again (`fire`), or waits in the job's state for its turn (`emit`, which hands every job that listens the same event, a CloudEvent, and returns at once).

### 4. The clock is one cron line and a stateless tick, not one cron line per job

Rejected: rendering each job as its own crontab line. That inherits every one of cron's gaps and makes cron the place where the truth about jobs is kept.

Chosen: a single crontab line runs `whenthen tick` each minute. The tick reads the job records, computes what has come due since each job was last handled, and starts `fire` for it. Consequences:

- "in 10 hours", "every 90 minutes" and "the 1st and 15th" all work on the weakest scheduler there is;
- a machine that slept runs what it missed, once, when it wakes, and the run record says how late it was;
- a later, stronger clock (a launchd agent, a systemd user timer) changes one line, not every job (`clocks.tick_spec` gives the command in parts for those);
- polling a condition every minute, which the next phase needs, is the same loop.

The costs, accepted: a process start every minute (tens of milliseconds); times honoured to the minute, not the second; nothing runs while the machine sleeps.

The tick claims an occurrence, then starts its run in another process. Two things keep an occurrence from being lost in that gap: a run that could not be started gives the claim back, and a claim that never got a run record is started again on a later tick, three times at most, then reported by `status`. Running twice is prevented where it matters, in `fire`, by the run record of the key.

### 5. Code does not parse English

The agent reads the person's sentence and emits typed flags (`--in 10h`, `--times 07:00 --weekdays mon-fri`). The command validates them, refuses what it cannot honour exactly, and returns a plain-English reading with the next three fire times, which the agent repeats to the person. A cron expression is accepted as input and immediately converted to the structured form; it is never the stored form.

Input that two tools read differently is refused rather than guessed: a weekday is a name, never a number; a date-time has one accepted shape on every Python version; an interval is a whole number of seconds. A calendar rule stores the IANA name of the zone it was added in, so the process cron starts later reads the clock as the person did.

### 6. A task is a command

One program and its arguments, no shell. The program's path is resolved and stored when the job is added, with the `PATH` it will need, because cron supplies almost none. Anything with several steps is a script stored under the data root; a Python function is reached through `whenthen call package.module:function`, and is imported once when the job is added, in the folder and environment the run will have. A run by an agent (`claude -p …`) is a command like any other for now.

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

### 10. Surfaces

The functions are the interface; a surface is generated from them. `tools.verbs` is what any surface may expose; `tools.machine_verbs` (install or remove the clock, the tick, calling an importable function, linking the skill) is plumbing for the machine whenthen runs on and belongs on the command line only. Would another surface need the core to change?

- A command line: built, generated by `cw` from both lists.
- An MCP server or an HTTP service: no change to the core. Generate it from `tools.verbs`; the content arguments (`text=` on `script_put` and `intent_add`) exist so that such a surface never needs a file path or standard input. It must not expose `machine_verbs`.
- A page in a browser: it reads the JSON records or calls an HTTP surface; nothing here would run in the browser, since the whole point is a process on the machine.

### 11. What was reused, and what was not

- `cw` for the command line (a dependency).
- The linking of bundled skills and agents into Claude Code homes is the `skill` package's `install_bundled`, copied unchanged into `whenthen/_bundled.py` with its origin noted. That module is standard library only and was written to be copied by packages that keep their dependencies few; depending on `skill` itself would add five dependencies to a package that has one.
- The crontab handling follows the same in-house installer the research describes (one marked line, every other line untouched, split on newlines only, bytes that are not UTF-8 kept as they are).
- The JSON-files store is forty lines of standard library here rather than `dol`: the records are the contract, and nothing else from a storage library is needed.

### 12. On macOS the default clock is launchd (added in 0.0.4)

Decision 4 stands: one entry in the machine's scheduler and a stateless tick. Which scheduler holds the entry changed on macOS, for a measured reason. A probe job run through each clock on macOS 15 found that a process started by cron reaches the user's files, protected folders included, and an SSH key on disk, but not the login Keychain: `security` cannot open it, and `gh`, which keeps its token there, has none. The same probe started by a launchd agent in the user's own domain reads both. Most commands worth scheduling on a developer's Mac use a token kept in the Keychain, so a clock that cannot reach it fails exactly the jobs people add first, and fails them at run time, hours after the dry run passed.

So `clocks.default_name()` picks `launchd` on macOS and `cron` elsewhere, a machine that already has a clock keeps it until `whenthen clock install --clock <name>` says otherwise, installing one removes the other, and `whenthen clock` on macOS says what the cron clock cannot do. The agent file sets `AbandonProcessGroup`, because launchd otherwise ends what a job started when the job's own process exits, and the tick exits a moment after starting the runs.

### 13. A failing job is reported by one command the installation sets (added in 0.0.7)

`status` answers when asked, and a job can fail for days with nobody asking. The report is a command, set once (`whenthen on-failure`), so whenthen takes no notification dependency: it is run with the event in its environment when a job has failed `streak` runs in a row, when that job next succeeds, and when it is removed while failing. Three choices follow from what went wrong elsewhere. The decision is taken after each run and before the next one (which catches a run that was killed), and the streak is counted afresh from the run records each time; the one thing stored is whether the failure was said. So that the records can carry that count, pruning keeps the failed runs of a streak that is still going even when skipped runs would push them out. The delivery belongs to the tick, in a process of its own, with a few spaced retries and a line in `status` when they run out, because a report that fails silently is the problem being solved. And a job's alert is one record with an event, so "said once" is a property of the store rather than of the command.

A job that works again before any report about it was started is not reported (once a try has started, the recovery is sent even if the try was recorded as failed: the command may have done its work before it was stopped), and the recovery goes where the failure went, whatever the job's record says by then.

The shipped command, `whenthen.github_issue`, keeps one issue per failing job and finds it again by a hidden marker in the body, made of the job's name and a random id the installation makes once (a hash of the machine's name would change with the network on some machines, and could be guessed). It writes no command line, path or machine name, includes log text only in a repository GitHub says is private, and can send a public repository's reports elsewhere: a schedule's failures are often nobody else's business.

Not built: a ping to an outside monitor, the only thing that can report a clock that stopped.

## Seams

| Seam | Where | Default (works with nothing else installed) | A replacement that already exists |
|---|---|---|---|
| Trigger kinds | `triggers.KINDS`: kind → `Kind(due, recurring, next_after, previous, cursor, skip_to)`; only `due` is required | `at`, `every`, `calendar`, `event` | a predicate polled by the tick (its own key, its own remembered state, no instants); RFC 5545 recurrence rules; `cronsim` for full cron syntax |
| The clock: what wakes the tick | `clock=` on `add`, `status`, `clock`: an object with `install()`, `remove()`, `status()`, or a name in `clocks.CLOCKS`; one function chooses the default | the one installed; on a machine with none, `launchd` on macOS (one agent file per data root) and `cron` elsewhere (one marked crontab line per data root) | a systemd user timer running the same tick (`clocks.tick_spec`) |
| Occurrences from outside | `fire(job, occurrence=<any text>)`, the same function the tick ends in | the tick | a webhook receiver, a file watcher, a phone reporting a named place |
| Where records live | `root=` on every function | the data directory `~/.local/share/whenthen/` (or `$WHENTHEN_DATA_DIR`) | another directory. Not another kind of store: locks, logs and scripts are files, and the run that the tick starts is told the directory by an environment variable |
| Who is told that a job keeps failing | the `on-failure` command (`settings.json`), run with the event in its environment; `run=` and `spawn=` on `alerts.deliver` and `alerts.deliver_due` for a Python caller and for tests | nothing is set: failures are in `status` only | `python -m whenthen.github_issue` (shipped); a push tool; a mail command |
| How a due occurrence is started | `spawn=` on `tick`, for a Python program that embeds the tick (and for tests); the tick cron runs always uses the default | a detached `whenthen fire` process on this machine | a caller's own process supervisor |

NOT seams (decided, and deliberately closed for now): the run-record and job-record formats; the policy fields; the command-line adapter; the task kind (only `command`; a second kind is an issue, not a hidden switch); English parsing (there is none, by decision 5); which clock is installed is not recorded (the default is asked; a second clock needs that recorded first, and the place is marked in `tools._clock_for`).

One-command test of the whole path with every seam on a test double: `pytest tests/test_tools.py::test_smoke_add_tick_run_status`.

## Version 1 against later

| In version 1 | Later (each filed as an issue) |
|---|---|
| one-off jobs (`--in`, `--at`), intervals (`--every`), calendar rules (`--times` with weekdays, days of the month, months), cron expressions as input | "every other Friday", "last day of the month", "first Monday"; several triggers on one job; end conditions |
| the cron clock, and since 0.0.4 the launchd clock | a systemd clock; rendering a job natively to an OS scheduler where exact timing or wake-from-sleep matters |
| catch-up after sleep, a grace period, overlap skip or allow, a time limit that reaches the whole process group, pause and resume | retries with back-off, jitter, "replace the running one", a policy for exit codes that mean "do not retry" |
| run records, logs, `status` reporting failing jobs, overdue jobs and a stopped clock | telling the person without being asked: a push, an entry in an attention list, a dead-man ping |
| commands, stored scripts, Python functions | a first-class agent task with its own limits and result contract |
| the vocabulary, contributed as JSON; a job bound to its script's hash | packages shipping their entries; typed parameters |
| jobs that wait for an event sent by an outside program (`--on-event`, then `fire <job> --occurrence <key>`) | conditions whenthen itself watches: predicates polled by the tick (since built: `--when`); a receiver for events (since built: `emit`, with a payload, and a place as a named-place event from a phone, never coordinates in the store); an HTTP endpoint in front of it, off by default |
| this machine (the record stores the machine it was added on; nothing reads it yet) | honouring that field when a data root is shared; fan-out to other machines |
| owner's-words rule and risk review in the skill | a risk floor enforced in code |

## Consequences

- An agent can be handed "do this every weekday at six" and return a checked job and one line to read back, without knowing cron.
- The registry is readable JSON, so any other tool (a dashboard, a second implementation) can read it without importing whenthen.
- Adding a condition that is not a time is an addition (an entry in `KINDS`, or a caller of `fire`), not a change to the tick, jobs, policy or records. A test adds a polled kind in ten lines to keep that true.
- Retries are not an addition yet: an occurrence key runs at most once, and "not before" has no place in the remembered state. The retry issue says what has to move.
- Because the tick is the only thing cron runs, a broken interpreter path stops every job at once; `whenthen status` reports a clock that has stopped ticking, and nothing reports it unasked until the "telling the person" issue is done. Until then the readers of `status` are the agents: the skill makes every scheduling request start with `whenthen status` and repeat any problem it lists.
