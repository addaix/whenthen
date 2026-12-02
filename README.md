# whenthen

When a condition holds, then run a task: a light scheduler for commands, made to be driven by AI agents.

```bash
pip install whenthen
whenthen add backup --command "rsync -a /home/me/notes /backup/notes" --times 03:00 --dry-run
```

```text
backup: runs `/usr/bin/rsync -a /home/me/notes /backup/notes` at 03:00 every day; next Thu 3 Dec 2026 03:00 CET (in 15h 52m), then Fri 4 Dec 2026 03:00 CET, Sat 5 Dec 2026 03:00 CET.
```

Drop `--dry-run` and the job is stored, and one line is added to your crontab. That line, the clock, runs `whenthen tick` every minute; the tick works out what is due and runs it. Jobs are small JSON records, not cron lines, so things cron cannot do work anyway:

```bash
whenthen add check-build --command "curl -fsS https://example.com/build" --in 10h   # once
whenthen add poll --command "curl -fsS https://example.com/health" --every 90m     # any interval
whenthen add report --script "weekly-report" --times 09:00 --weekdays mon          # a stored script
whenthen status                                                                    # is everything running?
```

A laptop that was asleep runs what it missed, once, when it wakes.

## Made for agents

A person rarely types these commands. An agent reads "update my feeds every weekday at six", emits typed flags, and whenthen checks them and answers with the sentence above, which the agent reads back. The command never parses English, and never stores a cron expression: models get schedules wrong often enough ([research](docs/research/README.md)) that a deterministic check and a plain read-back sit between the sentence and the schedule.

Two things ship for Claude Code and are linked into `~/.claude` by one command:

```bash
whenthen install-skills
```

- the **`whenthen` skill**: English to flags, which tool to use when it is not this one, the dry-run and read-back procedure, what needs a person's yes;
- the **`whenthen-keeper` agent**: sets up several jobs, writes the script when a task is more than one command, audits the schedule, finds out why a job did not run, and returns a short JSON report.

Every command prints JSON.

## What to run

| Form | Flag | Notes |
|---|---|---|
| one program with arguments | `--command "prog arg"` | no shell syntax; the program's full path is resolved and stored when you add the job |
| a stored script | `--script "name arg"` | store it first: `whenthen script-put name --from file` |
| a Python function | `--call pkg.module:function --param k=v` | runs under the interpreter that added the job |
| a named recurring request | `--intent key --param k=v` | from the vocabulary, below |

Secrets do not go in any of these (they would be stored in the job). Name a file of `NAME=value` lines with `--env-file`; it is read when the job runs.

A job runs the script it was added with and no other: the script's hash is stored with the job, and a script changed afterwards is not run until the job is added again with `--replace`. A run started by whenthen cannot add or change jobs, scripts, the vocabulary or the clock.

## When to run it

| Flag | Meaning |
|---|---|
| `--in 10h` | once, a duration from now (`90s`, `20m`, `1h30m`, `2d`, `1w`) |
| `--at 2026-12-03T07:00` or `--at 15:00` | once, at that time (a bare time means the next time it is that time) |
| `--every 90m` | repeatedly, at any interval of a minute or more |
| `--times 07:00,19:00` with `--weekdays mon-fri`, `--days 1,15`, `--months jun-aug` | on a calendar rule |
| `--cron "0 6 * * 1-6"` | a five-field cron expression, converted to the calendar form |
| `--tz Europe/Paris` | the zone for wall-clock times (default: the machine's) |

A rule whenthen cannot honour exactly is refused with the reason, not approximated. On the days clocks change, a daily job runs once.

Policy: `--timeout 30m` stops a long run; `--grace 1h` skips an occurrence that would start later than that (default: run it once, however late); `--overlap allow` lets a run start while the previous one is going (default: skip and record it).

## Looking after jobs

```bash
whenthen ls                 # every job: when, next, last run
whenthen show <name>        # the full record and its latest runs
whenthen run <name>         # run it now, exactly as the clock would
whenthen runs <name>        # history
whenthen log <name>         # the end of the latest run's log
whenthen pause <name>       # resume <name>, rm <name>
whenthen clock              # the crontab line: status | install | remove
```

`whenthen status` reports the things that go wrong silently: a clock that stopped ticking, a job that keeps failing, a job that is overdue, a job record that cannot be read.

A job record and the JSON these commands print hold the machine's name, absolute paths and the stored request. Quote the `echo` line in a bug report, not the raw output.

## The vocabulary

Name a request once, use it by name afterwards:

```bash
whenthen intent-add backup-notes \
  --command "{python} -m mynotes backup {target?}" \
  --phrase "back up my notes" "save my notes"
whenthen add nightly-backup --intent backup-notes --times 02:00
```

`{name}` is a required parameter, an argument that is exactly `{name?}` an optional one, `{python}` the interpreter running whenthen. A package can contribute its own entry as a JSON document: `whenthen intent-add --from entry.json`.

## From Python

```python
import whenthen

result = whenthen.add("poll", command="curl -fsS https://example.com/health", every="90m", dry_run=True)
print(result["echo"])
whenthen.status()
```

The verbs are plain functions in `whenthen.tools`; the command line is generated from them.

## How it is built, and where it grows

A job is `(trigger, task, policy)`. One function, `fire(job, occurrence)`, runs a task: it refuses an occurrence it has already seen, applies the overlap rule and the time limit, and writes a run record. Four things are replaceable by a keyword argument:

| Seam | Default | Could be |
|---|---|---|
| `clock=` | one line in the crontab | a launchd agent, a systemd user timer |
| `triggers.EVALUATORS` | `at`, `every`, `calendar` | a polled condition, recurrence rules |
| `root=` | JSON files under `~/.local/share/whenthen/` (or `$WHENTHEN_DATA_DIR`) | any mapping-shaped store |
| `spawn=` on `tick` | a detached process on this machine | a transient unit, another machine |

Conditions other than time (an event, a place, a state) are the next phase. The entry point exists already: any program can fire a job with its own unique key, `whenthen fire <name> --occurrence <key>`.

The reasoning is in [the decision record](docs/adr/0001-home-language-seams-and-v1.md); the evidence in [the research](docs/research/README.md).

## Limits

- Times are honoured to the minute, and only while the machine is awake.
- Jobs run on the machine where they were added.
- The clock is cron: macOS and Linux. On macOS, cron may need Full Disk Access to reach protected folders.
- Nothing reports a failure unasked: ask `whenthen status`.
- Requires Python 3.10 or later. One dependency: [`cw`](https://pypi.org/project/cw/), which generates the command line.
