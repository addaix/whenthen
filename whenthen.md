> built 2026-12-26 04:12 UTC from 08a76d1 (main) · whenthen 0.0.87. Details: build_info.json

# index.html.md

# whenthen

Run a task at a time, on a schedule or on an event: a light scheduler for commands, made to be driven by AI agents.

```bash
pip install whenthen
whenthen add backup --command "rsync -a /home/me/notes /backup/notes" --times 03:00 --dry-run
```

```text
backup: runs `/usr/bin/rsync -a /home/me/notes /backup/notes` at 03:00 every day (Europe/Paris); next Thu 3 Dec 2026 03:00 CET (in 15h 52m), then Fri 4 Dec 2026 03:00 CET, Sat 5 Dec 2026 03:00 CET.
```

Drop `--dry-run` and the job is stored, and one entry is added to your machine’s own scheduler (a crontab line; on macOS a launchd agent). That entry, the clock, runs `whenthen tick` every minute; the tick works out what is due and runs it. Jobs are small JSON records, not cron lines, so things cron cannot do work anyway:

```bash
whenthen add check-build --command "curl -fsS https://example.com/build" --in 10h   # once
whenthen add poll --command "curl -fsS https://example.com/health" --every 90m     # any interval
whenthen add report --script "weekly-report" --times 09:00 --weekdays mon          # a stored script
whenthen status                                                                    # is everything running?
```

A laptop that was asleep runs what it missed, once, when it wakes.

## Made for agents

A person rarely types these commands. An agent reads “update my feeds every weekday at six”, emits typed flags, and whenthen checks them and answers with the sentence above, which the agent reads back. The command never parses English, and never stores a cron expression: models get schedules wrong often enough ([research]()) that a deterministic check and a plain read-back sit between the sentence and the schedule.

Two things ship for Claude Code and are linked into `~/.claude` by one command:

```bash
whenthen install-skills
```

- the **`whenthen` skill**: English to flags, which tool to use when it is not this one, the dry-run and read-back procedure, what needs a person’s yes;
- the **`whenthen-keeper` agent**: sets up several jobs, writes the script when a task is more than one command, audits the schedule, finds out why a job did not run, and returns a short JSON report.

Every command prints JSON.

## What to run

| Form                       | Flag                                     | Notes                                                                                |
|----------------------------|------------------------------------------|--------------------------------------------------------------------------------------|
| one program with arguments | `--command "prog arg"`                   | no shell syntax; the program’s full path is resolved and stored when you add the job |
| a stored script            | `--script "name arg"`                    | store it first: `whenthen script-put name --from file`                               |
| a Python function          | `--call pkg.module:function --param k=v` | runs under the interpreter that added the job                                        |
| a named recurring request  | `--intent key --param k=v`               | from the vocabulary, below                                                           |

Secrets do not go in any of these (they would be stored in the job). Name a file of `NAME=value` lines with `--env-file`; it is read when the job runs.

A job runs the script it was added with and no other: the script’s hash is stored with the job, and a script changed afterwards is not run until the job is added again with `--replace`. A run started by whenthen cannot add or change jobs, scripts, the vocabulary or the clock.

## When to run it

| Flag                                                                               | Meaning                                                                                                                                       |
|------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------|
| `--in 10h`                                                                         | once, a duration from now (`90s`, `20m`, `1h30m`, `2d`, `1w`)                                                                                 |
| `--at 2026-12-03T07:00` or `--at 15:00`                                            | once, at that time (a bare time means the next time it is that time)                                                                          |
| `--every 90m`                                                                      | repeatedly, at any interval of a minute or more                                                                                               |
| `--times 07:00,19:00` with `--weekdays mon-fri`, `--days 1,15`, `--months jun-aug` | on a calendar rule                                                                                                                            |
| `--days last`, or `--days 1,last`                                                  | the last day of the month (leap years included)                                                                                               |
| `--weekdays fri --nth 1` / `--nth last` / `--nth 2,4`                              | the first, the last, the second and fourth Friday of the month                                                                                |
| `--weekdays fri --every-weeks 2`                                                   | every other Friday; `--every-days 3` is every third day. Counted from `--anchor 2026-12-04` (default: today; for weeks, the week it falls in) |
| `--except-days 12-25,2026-12-31`                                                   | skip these days (`MM-DD` every year, or `YYYY-MM-DD`)                                                                                         |
| `--cron "0 6 * * 1-6"`                                                             | a five-field cron expression, converted to the calendar form                                                                                  |
| `--tz Europe/Paris`                                                                | the zone for wall-clock times (default: the machine’s, stored by name when the job is added)                                                  |
| `--on-event build-finished`                                                        | no time: the job runs when another program says so (below)                                                                                    |
| `--when "test -e /data/new.csv"`                                                   | no time: the job runs each time that command’s answer turns from no to yes (below)                                                            |

A rule whenthen cannot honour exactly is refused with the reason, not approximated. “At 9 and again at 17 on Fridays” is two jobs. On the days clocks change, a daily job runs once and an hourly one runs every hour.

A job added with `--on-event` waits for a program that already knows the moment: a build script, a git hook, a shortcut on a phone. That program says what happened, and every job that listens for it runs once:

```bash
whenthen add publish-docs --command "python -m mytool.docs" --on-event build.finished --event-source "ci/*"
whenthen emit build.finished --source ci/main --id 1412 --data '{"commit": "3f2a91c"}'
```

- `emit` returns at once. A job that is busy, or that is still running an earlier event, gets this one at a later tick of the clock, in the order they came: one a minute, and at most 100 wait.
- The same `--source` and `--id` never run a job twice, so an event can be sent again when in doubt (for as long as the run’s record is kept: the last 200 runs). With `--count`, an event is `refused` while the ones that wait are the job’s last runs, and `done` once they have run.
- The task finds the event, `data` included, in the JSON file named by `$WHENTHEN_EVENT_FILE`. The fields are those of a [CloudEvent](https://cloudevents.io). It is written by whoever sent it: treat it as data, above all in a job that runs an agent.
- `--at` says when it happened, if not now; a job’s `--grace` counts from then. An event sent to a paused job is not kept.
- A place is a name, never a position: `whenthen add lights --command … --on-event place.entered --event-subject home`, and the phone that knows where home is sends `whenthen emit place.entered --subject home`. An event whose type starts with `place.` carries no `--data`, so no coordinate is stored here; a name that could be read as one (`Python 3.12/3.9`) is refused too.
- Nothing listens on a port. From another device, run the same command over SSH: `ssh me@server whenthen emit …`.
- A run may emit events of its own. A job is never run by its own event, and a chain stops after 10. The job it starts gets that run’s `HOME`, `LANG` and `TMPDIR`, so set them on a job with `--env` when they matter.
- From a systemd service, set `KillMode=process` in it, or the runs that `emit` started end when the service does.

To run one job by name instead, call `whenthen fire <job> --occurrence <id>`: it waits for the run and answers with its result, or, with `--detach`, returns once it is started.

A job added with `--when "<command>"` waits for a condition that whenthen asks about itself:

```bash
whenthen add import-new --command "python -m mytool.load" --when "test -e /data/new.csv" --check-every 10m
```

| The check ends with                                                   | Answer   | What happens                                                                        |
|-----------------------------------------------------------------------|----------|-------------------------------------------------------------------------------------|
| exit 0                                                                | yes      | after a no: the job runs, once. While it stays yes: nothing                         |
| exit 1                                                                | no       | the next yes will be a change                                                       |
| any other status, or no answer within `--check-timeout` (default 30s) | unknown  | nothing; the last answer stands, and after three in a row `whenthen status` says so |

It is the convention of `test`, `grep -q` and `git diff --quiet`; wrap a program that ends otherwise in a small script. Its output goes to whenthen through a pipe that closes when the check ends, so a program it leaves running must write elsewhere. The check is one program without shell syntax, run with the job’s own `--cwd`, `--env` and `--env-file`, every `--check-every` (default 5m, at least a minute). The first answer is only where the job starts from: a condition that is true already when the job is added, or resumed, does not run it. What comes and goes between two questions is not seen, a yes or a no: in the example, a second file that arrives before the next question after the first was taken away is not a change, so have the job do everything it finds. The job runs once per change even when that run fails: `--retry` tries it again. The run starts at the tick after the answer, so up to a minute later (`--grace` is at least 2m). `whenthen show <name>` has the last answer, and `whenthen check <name>` asks now. A check goes through the same review as a command (`--confirmed-by`), and it cannot be an agent, which would spend at every question.

End conditions: `--count 5` stops a job after five runs, `--until 2026-12-31T23:00` after that instant (`status` then shows it as `done`); a retry does not count as a run.

Per-job failure command: `add --on-failure-command "{python} -m mytool.alert"` sends that job’s failure and recovery reports to its own command instead of the installation’s (which must still be set: it holds the streak and the time limit). It is reviewed with the job, so `--confirmed-by` covers both. `on-failure --command` goes through the same risk floor: a marked command is refused without `--confirmed-by <who>`, which is kept with the setting. A report for a job that was removed goes to the installation’s command.

Per-job ping: `--ping-url https://hc-ping.com/<id>` requests that URL after each run of that job that succeeds (a failed run sends nothing, and that silence is what the outside monitor notices). The URL is a credential: `show` and the echo line print only `https://host/…`.

Catch-up: when a machine sleeps through several occurrences a job runs the latest once. `--catch-up all` runs each missed one instead, oldest first, one per tick; `--grace` still drops the ones that are too late, all at once. A missed occurrence waits for the run in progress (it is not recorded as skipped), and because one is started per tick (and a job whose runs outlast its gap falls further behind, so give it a `--grace`), `--catch-up all` is refused for a job that runs more often than every 2 minutes. An occurrence whose run never comes up (a broken interpreter, say) is started again three more times, then given up with an `error` record before the next one is claimed: the tick lists it under `given_up`, and it counts as a failure that `status` shows and the failure report is sent for.

Jitter: `--jitter 5m` (with `--delay`, at most half the gap between runs: the wait holds the job’s lock, so a longer one is refused unless `--overlap allow`) adds a wait between 0 and 5 minutes to each tick-started run, fixed for the machine, job and occurrence, so many jobs or machines do not start together.

Retries: `--retry 3 --retry-after 10m` gives a failed run up to three more attempts within the same occurrence (the run record keeps each attempt, and `status` shows `retrying` until the last one), and `--no-retry-on 2,3` lists exit codes that mean a retry will not help. `--retry-on 2` says the opposite: only those exit codes are retried, for a job whose other failures may come after its work was done (a message sent, then an error). A run stopped by its timeout has no exit code, so under `--retry-on` it is not retried either. A retry is started by the tick, so it survives a reboot or a sleep; a newer occurrence ends the retries of an older one, and so does another occurrence’s failed run that sets its own retry (a job holds one retry at a time). A retry that finds the job busy waits while a run of the job goes on (under the default `--overlap skip`); one that still cannot start after three more starts (the job’s lock held by something that is not a run, or a start that never came up) is given up, its record ending with its last attempt’s status, and the tick lists it under `given_up`. One occurrence counts as one failure in a streak, however many attempts it took. A retry belongs to the definition that ran: a job that is replaced or removed meanwhile is not retried. One of a recurring job that comes due while the job is paused does not run either; one still ahead when the job is resumed does, and so does that of a one-off or an event.

Policy: `--timeout 30m` stops a long run and everything it started; `--grace 1h` skips an occurrence that would start later than that (default: run it once, however late); `--overlap allow` lets a run start while the previous one is going `--overlap replace` stops the previous run first (SIGTERM, then the task’s group is killed) and then starts (default: skip and record it); `--delay 20s` makes each run wait that long before it starts, so that several jobs due in the same minute do not all start in the same second.

## Looking after jobs

```bash
whenthen ls                 # every job: when, next, last run
whenthen show <name>        # the full record and its latest runs
whenthen run <name>         # run it now, exactly as the clock would
whenthen runs <name>        # history
whenthen log <name>         # the end of the latest run's log
whenthen pause <name>       # resume <name>, rm <name>
whenthen clock              # what wakes the tick: status | install | remove (--clock cron | launchd | systemd)
```

`whenthen status` reports the things that go wrong silently: a clock that stopped ticking, a job that keeps failing, a job that is overdue, an occurrence skipped as too late or whose run never started, a job record that cannot be read.

`whenthen status --exit-code` exits with status 1 when something is wrong, so another program can check with one call.

### Being told when a job keeps failing

Set one command for the installation, and whenthen runs it once when a job has failed three runs in a row, once when that job next succeeds, and once if the job is removed while failing:

```bash
whenthen on-failure --command "notify-send 'a scheduled job is failing'"   # any program
whenthen on-failure --command "{python} -m whenthen.github_issue" --confirmed-by me          # one issue per failing job
whenthen on-failure                 # what is set, and the reports that are open
whenthen on-failure --off
```

The command reads what happened from its environment: `WHENTHEN_EVENT` (`failing`, `recovered`, `removed`), `WHENTHEN_JOB`, `WHENTHEN_STATUS`, `WHENTHEN_STREAK`, `WHENTHEN_SINCE`, `WHENTHEN_LAST_LINE`, `WHENTHEN_DETAIL` (why the run failed, when it left no log, e.g. a refused run), `WHENTHEN_WHEN`, `WHENTHEN_OWNER_REPO`. `{python}` in the command stands for the interpreter whenthen runs in. `--streak 5` changes the number for every job; `--on-failure-streak N` on `whenthen add` changes it for one (0: never report this job; 20 at most). A job that runs once (`--at`, `--in`) is reported at its first failure. A paused job is not newly reported. An open report stays open while its job is paused. A job that works again before any report about it was started is not reported at all. When the command is first set, jobs already failing are reported, except a one-off that has already run.

A report whose command fails is tried again ten minutes later (longer when the report’s own `--timeout` is longer), five times in all, and `whenthen status` says it could not be delivered. `whenthen report <job> --event failing` runs the command by hand as a trial: the command gets `WHENTHEN_TRIAL=1`, and a command of your own that ignores it acts for real.

`whenthen.github_issue` ships with the package. It opens one issue per failing job in the repository the job names (`whenthen add ... --owner-repo owner/name`, else its own `--repo owner/name`), adds a comment when the job fails again while the issue is open, and closes the issue when the job succeeds or is removed. It needs `gh`, signed in. It writes the job’s name, schedule, status and number of failed runs, and a random id of the installation in a hidden marker; never the command line, a path or the machine’s name. The last line of the job’s log is added only when GitHub says the repository is private, and `--if-public owner/name` sends the report for a public repository to another one instead. On a trial it writes nothing and prints what it would do.

A job record and the JSON these commands print hold the machine’s name, absolute paths and the stored request. Quote the `echo` line in a bug report, not the raw output.

## More than one machine

A job belongs to the machine it was added on (`whenthen add --machine '*'` makes it belong to whichever machine ticks). Each machine’s tick runs only its own jobs, so a data root that a file synchroniser shares between machines does not run every job twice; the jobs of other machines are left alone, and `whenthen status` lists them under `jobs.on_other_machines` and says so when none of the jobs is this machine’s (a changed host name looks like that). On macOS a job is bound to the machine’s own name (`scutil --get LocalHostName`), which does not change with the network; elsewhere to its host name. Names are compared by their first label, ignoring case. A job added before whenthen 0.0.26 runs on whichever machine ticks. A run that another machine started shows as `started` until that machine writes its end: only there can it be known that it was cut short, so one that was killed on a machine that is gone, or has another name now, stays `started`. whenthen does not reach other machines: to schedule something on another one, run the same `whenthen add` there.

## Changing whenthen itself

With an editable install the clock runs `python -m whenthen tick` from the working tree, so a half-edited checkout stops every job on the machine until it is whole again. Two ways to avoid it: change whenthen in a git worktree, never in the checkout the clock runs from; or run `whenthen clock install --pin`, which makes the clock run a copy of the package kept under the data root. The copy changes only when `whenthen clock install --pin` is run again, and `whenthen clock status` shows it as `pinned`. A plain `whenthen clock install` goes back to the installed code.

## A person’s yes before anything consequential

A command that deletes, publishes, sends, spends or runs elsewhere (`rm`, `git push`, `ssh`, `gh issue close`, `curl -X POST`, `npm publish`, `sudo`, `rsync` to a host…), inline code (`bash -c`, `python -c`, `perl -e`), a shell given a file, a stored script, a `--call` and an agent run are *marked*, also when wrapped in `env`, `timeout`, `xargs`, `find -exec` and the like. `whenthen add` refuses a marked job unless `--confirmed-by <who>` names the person who saw the exact command and agreed; the job record and the echo keep who, as stated by the caller, and why. `--dry-run` shows the mark (`review`) without storing anything, which is how an agent learns it must ask first.

This is a floor, not a verdict: an unmarked command is not thereby safe, and the confirmation is what the caller says. Your own rules go in `risk.json` in the data root, `{"deny": ["terraform", "gh issue"], "allow": ["rsync"]}`; `deny` wins, `allow` unmarks only that program’s own rule, and a file that is not valid is an error, not “no rules”. From Python, `add(reviewer=fn)` adds a stronger review (a model, say) on top of the floor; it cannot take any of it away.

## Scheduling an agent

`whenthen add digest --agent "Summarise yesterday's commits in this folder" --cwd ~/proj/x --times 07:00 --confirmed-by me` stores a headless `claude -p` run with defaults that are safe unattended: a permission mode that denies instead of asking, a read-only tool allowlist (`--agent-tools "Read,Grep,Bash(git log:*)"` changes it), a spend cap (`--agent-budget 2`, dollars at list price) and a 30-minute time limit (`--timeout`). `--agent-from prompt.md` reads the prompt from a file when the job is added, and `--agent-model` names a model. The final message, the cost, the turns and how the run ended go in the run record under `result`, and a run that reports an error counts as failed even when the exit status is 0. Measured on one trivial prompt: the budget cap ends a run with exit status 1 and `error_max_budget_usd`, it is checked after a turn (a cap of 0.01 USD let 0.27 through), and the start-up context alone cost about 0.3 USD at list price, so a cap below that stops every run. Tools are restricted with `--tools` plus `--strict-mcp-config` (no connectors), not only `--allowedTools`: measured, an allow rule in the user’s settings let a run started with `--allowedTools Read` run a shell command. Each run is a saved Claude Code session named after the job (`--name`), and the record keeps its `session_id`, chosen and written before the run starts, so a run stopped at its time limit has one too (each retry gets its own, listed under `attempts`): to go on from what a run did, `claude --resume <session_id>` in the job’s working folder. That resumed session is an ordinary one, with your own settings and rights, not the job’s restrictions, and its history holds whatever the unattended run read: treat it as untrusted input. A job added before runs were named records the id too, without the name. The runner is one entry in `whenthen.agents.RUNNERS`; another agent program adds one.

## Agents on a subscription, never on an API key

A job that runs `claude -p` unwatched is billed per token if an API-key route is reachable: Claude Code tries it before the subscription login. A job whose program is `claude` (or any job added with `--subscription-only true`) therefore refuses to start, and records a failed run with the reason, while any of these exists:

- a route variable in the job’s environment: `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_BASE_URL`, `CLAUDE_CODE_USE_BEDROCK`, `_VERTEX`, `_FOUNDRY`, or any `ANTHROPIC_*` name with KEY, TOKEN, URL or BEARER in it, or any `CLAUDE_CODE_USE_*`;
- `apiKeyHelper`, or such a variable under `env`, in the user, managed or project settings, or a stored console key (`primaryApiKey`) in `~/.claude.json`;
- a login that `claude auth status --json`, run under the job’s own environment, does not show as the subscription (`claude.ai` with a `subscriptionType`, or `oauth_token` from `CLAUDE_CODE_OAUTH_TOKEN`).

The task also gets an allowlisted environment (`whenthen.guards.ALLOWED_ENV`, plus what the job’s own `--env` and `--env-file` set, route variables excluded): any other variable never reaches it. `--subscription-only false` turns the guard off for one job. A command is taken for an agent when any part of it is named `claude` (`env claude -p`, `timeout 600 claude`). A script that runs `claude` is not detected: add that job with `--subscription-only true`; the login is then read with the `claude` found on the job’s `PATH`.

## The vocabulary

Name a request once, use it by name afterwards:

```bash
whenthen intent-add backup-notes \
  --command "{python} -m mynotes backup {target?}" \
  --phrase "back up my notes" "save my notes"
whenthen add nightly-backup --intent backup-notes --times 02:00
```

`{name}` is a required parameter, an argument that is exactly `{name?}` an optional one, `{python}` the interpreter running whenthen. A package can contribute its own entry as a JSON document: `whenthen intent-add --from entry.json`.

Parameters are text unless the entry declares them: `"params": {"days": {"type": "int", "default": 7}}` (types `str`, `int`, `float`, `bool`) makes `--param days=often` an error when the job is added, and a default makes the parameter optional.

A package can also offer its entries without whenthen importing it, by naming a JSON file (one entry or a list) in the `whenthen.intents` entry-point group of its `pyproject.toml`:

```toml
[project.entry-points."whenthen.intents"]
mynotes = "mynotes.data:intents.json"
```

`whenthen intents --discover` lists what the installed packages offer, each marked `new`, `same` or `differs` from the stored entry. Nothing is stored by looking: an entry joins the vocabulary when a person runs `whenthen intent-add --discovered KEY`.

## From Python

```python
import whenthen

result = whenthen.add("poll", command="curl -fsS https://example.com/health", every="90m", dry_run=True)
print(result["echo"])
whenthen.status()
```

The verbs are plain functions (`whenthen.tools.verbs`, each importable from `whenthen`); the command line is generated from them. Everything whenthen raises on purpose is a `whenthen.WhenthenError`.

## How it is built, and where it grows

A job is `(trigger, task, policy)`. One function, `fire(job, occurrence)`, runs a task: it refuses an occurrence it has already seen, applies the overlap rule and the time limit, and writes a run record. The tick asks each job’s trigger one question, “is an occurrence due, and under which key?”, and knows nothing about times. The places made to be extended:

| Seam                                                                | Default                                                                  | Could be                                                   |
|---------------------------------------------------------------------|--------------------------------------------------------------------------|------------------------------------------------------------|
| `triggers.KINDS`: a kind of trigger and its answer to the tick      | `at`, `every`, `calendar`, `event`, `check`                              | recurrence rules                                           |
| `clock=` (an object, or a name in `clocks.CLOCKS`)                  | `launchd` on macOS (one agent file), `cron` elsewhere (one crontab line) | another scheduler                                          |
| `emit <type>` and `fire <job> --occurrence <key>`, from any program | the tick                                                                 | a webhook, a file watcher, a phone reporting a named place |
| `root=`                                                             | the data directory: `~/.local/share/whenthen/` (or `$WHENTHEN_DATA_DIR`) | another directory                                          |
| `spawn=` on `tick`                                                  | a detached process on this machine                                       | a Python program that embeds the tick                      |

Conditions that whenthen itself watches (a state, a place) are the next phase: each is one more entry in `KINDS`.

The reasoning is in [the decision record](); the evidence in [the research]().

A package that installs its own launchd agent, systemd timer or crontab line can hand that schedule over: [how]().

## Limits

- Times are honoured to the minute, and only while the machine is awake.
- Jobs run on the machine where they were added.
- Two data roots on one machine each get their own clock entry.
- The guards (a run cannot reschedule; a job is bound to its script) protect against accidents and careless agents. They are not a security boundary: anything running as the same user can edit the records.
- The clock can also be a systemd user timer (`whenthen clock install --clock systemd`; needs systemd 240 or later). It is the default only on a Linux with no `crontab` command. Unless lingering is on (`loginctl enable-linger`), it stops, with its running jobs, when you log out.
- The clock is launchd on macOS and cron on Linux. The cron clock also works on macOS (`whenthen clock install --clock cron`), but a job it starts there cannot read the login Keychain, so `gh` and other tools that keep a token in it fail; that is why it is not the default. Installing one clock removes the others.
- A failure is reported unasked only once an `on-failure` command is set, and only while the clock ticks: a clock that stopped can report nothing, so something outside has to notice that: `whenthen ping --url <address>` makes the tick request that address after each run, for a monitor that alerts when the requests stop (the address is the monitor’s credential: it is kept with the settings and only its host is ever shown; `whenthen ping --test` sends one now, `whenthen status` says when a request failed). `whenthen status --exit-code` from another machine’s check is another way.
- Requires Python 3.10 or later. One dependency: [`cw`](https://pypi.org/project/cw/), which generates the command line.


# api.html.md

# API reference

| [`whenthen`](_autosummary/whenthen.html.md#module-whenthen)   | whenthen: run a task at a time, on a schedule, on an event or when a condition comes true.   |
|-----------------------------------------------------------------------------|----------------------------------------------------------------------------------------------|


# _autosummary/whenthen.html.md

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

The verbs live in [`whenthen.tools`](_autosummary/whenthen.tools.html.md#module-whenthen.tools) (`add`, `ls`, `status`, `run`, …)
and on the command line as `python -m whenthen <verb>`. Every verb in
`tools.verbs` is importable from here; a test keeps the two lists the same.

### Functions

| [`add`](_autosummary/whenthen.html.md#whenthen.add)(name, \*[, command, intent, script, ...])      | Add a job: what to run, and when.                                                             |
|-----------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------|
| [`emit`](_autosummary/whenthen.html.md#whenthen.emit)(type, \*[, id, source, subject, data, ...])   | Say that something happened.                                                                  |
| [`fire`](_autosummary/whenthen.html.md#whenthen.fire)(name, \*[, occurrence, scheduled_for, ...])   | Run a job for one occurrence.                                                                 |
| [`intent_add`](_autosummary/whenthen.html.md#whenthen.intent_add)([key, command, phrase, ...])            | Add an intent to the vocabulary, from flags or from a JSON document.                          |
| [`intent_rm`](_autosummary/whenthen.html.md#whenthen.intent_rm)(key, \*[, root])                         | Remove an intent from the vocabulary.                                                         |
| [`intents`](_autosummary/whenthen.html.md#whenthen.intents)(\*[, discover, root])                      | The vocabulary: each intent's key, the phrases people use for it, its command and parameters. |
| [`log`](_autosummary/whenthen.html.md#whenthen.log)(name, \*[, occurrence, lines, root])           | The end of a run's log (the latest run, or the one with `occurrence`).                        |
| [`ls`](_autosummary/whenthen.html.md#whenthen.ls)(\*[, all, root])                                | The jobs: name, state, when, next fire, last run, command.                                    |
| [`pause`](_autosummary/whenthen.html.md#whenthen.pause)(name, \*[, root])                            | Stop a job from firing until it is resumed.                                                   |
| [`resume`](_autosummary/whenthen.html.md#whenthen.resume)(name, \*[, root])                           | Let a paused job fire again.                                                                  |
| [`rm`](_autosummary/whenthen.html.md#whenthen.rm)(name, \*[, root])                               | Remove a job from the schedule.                                                               |
| [`run`](_autosummary/whenthen.html.md#whenthen.run)(name, \*[, root])                              | Run a job now, once, exactly as the clock would, and return the run record.                   |
| [`runs`](_autosummary/whenthen.html.md#whenthen.runs)(name, \*[, limit, root])                      | A job's latest runs, newest first: status, exit code, times, the log's last line.             |
| [`script_put`](_autosummary/whenthen.html.md#whenthen.script_put)(name, \*[, text, from_, replace, root]) | Store a script under the data root so a job can point at it.                                  |
| [`show`](_autosummary/whenthen.html.md#whenthen.show)(name, \*[, root])                             | One job in full: its record, its echo line, its next fire times and its latest runs.          |
| [`status`](_autosummary/whenthen.html.md#whenthen.status)(\*[, exit_code, root, clock])               | Is everything running? The clock's heartbeat, and each job that is failing or overdue.        |

### Exceptions

| [`WhenthenError`](_autosummary/whenthen.html.md#whenthen.WhenthenError)   | What was asked cannot be done; the message says why and what to do.   |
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
([`whenthen.risk`](_autosummary/whenthen.risk.html.md#module-whenthen.risk)): `add` refuses them unless `confirmed_by` names who saw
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

| [`agents`](_autosummary/whenthen.agents.html.md#module-whenthen.agents)             | Agent tasks: a headless agent run described by what matters, not by a hand-built command line.   |
|--------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------|
| [`alerts`](_autosummary/whenthen.alerts.html.md#module-whenthen.alerts)             | Telling someone when a job keeps failing, and when it works again.                               |
| [`checks`](_autosummary/whenthen.checks.html.md#module-whenthen.checks)             | Checks: asking a job's condition, and remembering what it answered.                              |
| [`clocks`](_autosummary/whenthen.clocks.html.md#module-whenthen.clocks)             | The clock: the one OS entry that wakes whenthen once a minute.                                   |
| [`core`](_autosummary/whenthen.core.html.md#module-whenthen.core)                 | The engine: a job is `(trigger, task, policy)`; a tick finds what is due; `fire` runs it.        |
| [`errors`](_autosummary/whenthen.errors.html.md#module-whenthen.errors)             | The one base class of every error whenthen raises on purpose.                                    |
| [`github_issue`](_autosummary/whenthen.github_issue.html.md#module-whenthen.github_issue) | A report command: one GitHub issue per failing job, closed when the job works again.             |
| [`guards`](_autosummary/whenthen.guards.html.md#module-whenthen.guards)             | Guards: checks a job must pass before its task starts, failing closed.                           |
| [`ping`](_autosummary/whenthen.ping.html.md#module-whenthen.ping)                 | A dead-man ping: the one thing that can report a clock that stopped.                             |
| [`risk`](_autosummary/whenthen.risk.html.md#module-whenthen.risk)                 | A risk floor: mark the commands that change things, so that no job is added unasked.             |
| [`store`](_autosummary/whenthen.store.html.md#module-whenthen.store)               | Where whenthen keeps its records: JSON files behind a mapping, and file locks.                   |
| [`tools`](_autosummary/whenthen.tools.html.md#module-whenthen.tools)               | The verbs: plain functions, JSON-ready values in and out.                                        |
| [`triggers`](_autosummary/whenthen.triggers.html.md#module-whenthen.triggers)         | Triggers: the "when" of a job, as plain data, and the maths that says when it is due.            |
| [`vocabulary`](_autosummary/whenthen.vocabulary.html.md#module-whenthen.vocabulary)     | The vocabulary: names for tasks that come back, each one a command template.                     |


# _autosummary/whenthen.agents.html.md

# whenthen.agents

Agent tasks: a headless agent run described by what matters, not by a hand-built command line.

`whenthen add --agent "<prompt>"` builds the command for one agent program (a *runner*,
one entry in [`RUNNERS`](_autosummary/whenthen.agents.html.md#whenthen.agents.RUNNERS); the first is `claude -p`) with defaults that are safe
unattended: a permission mode that denies instead of asking, an explicit read-only tool
allowlist, a spend cap and a time limit. The task is stored as the ordinary command it
builds (so the tick, the guards and the risk floor see what will run), marked with
`task["agent"]` so that a finished run’s result is read into its run record.

What a measured run does (Claude Code 2.1.x, one trivial prompt, 6 Dec 2026):

- `--output-format json` prints one JSON object on standard output with `type:
  "result"`, `is_error`, `subtype`, `terminal_reason`, `num_turns`,
  `total_cost_usd` and, when it finished, `result` (the final message).
- At the spend cap the run ends with `is_error: true`, `subtype:
  "error_max_budget_usd"` and exit status 1. The cap is checked after a turn, so a run
  can spend more than it (0.27 USD against a cap of 0.01, and 1.85 USD against a cap of 1 on another run): it is a brake, not a limit.
- `--allowedTools` only *adds* permissions: with an allow rule such as `Bash(**)` in
  the user’s settings, a run started with `--allowedTools Read` still ran a shell
  command (measured). What restricts the run is `--tools` (the built-in tools that
  exist at all) together with `--strict-mcp-config` (no connector servers): with both,
  the agent reported it had no shell and only `Read`. So both are always passed.
- `--allowedTools "Bash(git status)"` with `--tools Bash` still let a run use any
  shell command while the user’s settings held `Bash(**)`: the pattern does not narrow
  what a user rule allows. With `--setting-sources project` (user settings, their hooks
  and their rules are not read) the same run was refused `ls` and the refusal is in
  `permission_denials`. `--disable-slash-commands` drops skills. Settings of the
  job’s own working folder still apply, as they do for the owner there.
- A trivial prompt cost about 0.3 to 0.4 USD at list price, mostly the start-up context
  (on a subscription this is allowance, not a bill).

Which credential pays is not a field of the task: the `subscription_only` guard
([`whenthen.guards`](_autosummary/whenthen.guards.html.md#module-whenthen.guards)) is on for every agent job and refuses to start while an API key
could be used.

```pycon
>>> argv = claude_argv('summarise the inbox', tools=['Read'], budget_usd=0.5, program='claude')
>>> argv[:4], argv[argv.index('--allowedTools') + 1], argv[argv.index('--tools') + 1]
(['claude', '-p', 'summarise the inbox', '--output-format'], 'Read', 'Read')
>>> '--strict-mcp-config' in argv
True
>>> read_result('noise\n{"type": "result", "is_error": false, "result": "done", "total_cost_usd": 0.1, "num_turns": 2}')['message']
'done'
```

### Module Attributes

| [`DFLT_TOOLS`](_autosummary/whenthen.agents.html.md#whenthen.agents.DFLT_TOOLS)        | read-only ones.                                                                               |
|--------------------------------------------------------------------|-----------------------------------------------------------------------------------------------|
| [`DFLT_BUDGET_USD`](_autosummary/whenthen.agents.html.md#whenthen.agents.DFLT_BUDGET_USD)   | The spend cap of a job that names none, in dollars at list price.                             |
| [`DFLT_TIMEOUT_S`](_autosummary/whenthen.agents.html.md#whenthen.agents.DFLT_TIMEOUT_S)    | The time limit of an agent job that names none, in seconds.                                   |
| [`MAX_MESSAGE_CHARS`](_autosummary/whenthen.agents.html.md#whenthen.agents.MAX_MESSAGE_CHARS) | The longest final message kept in a run record, in characters.                                |
| [`UNATTENDED_MODES`](_autosummary/whenthen.agents.html.md#whenthen.agents.UNATTENDED_MODES)  | `--permission-mode` values under which a tool that is not allowed is denied, not asked about. |
| [`RUNNERS`](_autosummary/whenthen.agents.html.md#whenthen.agents.RUNNERS)           | The agent programs a task can name, by the name stored in `task["agent"]["runner"]`.          |

### Functions

| [`build`](_autosummary/whenthen.agents.html.md#whenthen.agents.build)(prompt, \*[, runner, tools, ...])           | `(argv, marker)`: the command for a prompt, and what to put under `task["agent"]`.                            |
|----------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------|
| [`claude_argv`](_autosummary/whenthen.agents.html.md#whenthen.agents.claude_argv)(prompt, \*[, tools, budget_usd, ...]) | The `claude -p` command for `prompt`: JSON output, deny-by-default, an allowlist and a cap.                   |
| [`claude_one_run`](_autosummary/whenthen.agents.html.md#whenthen.agents.claude_one_run)(argv)                              | The command for one run, with a session id chosen before it starts.                                           |
| [`current`](_autosummary/whenthen.agents.html.md#whenthen.agents.current)(task)                                     | The task with its command rebuilt to today's safe defaults (a task that is not an agent's is returned as is). |
| [`one_run`](_autosummary/whenthen.agents.html.md#whenthen.agents.one_run)(task)                                     | `(task, facts)` for a single run of `task`; a task that is not an agent's is returned as is.                  |
| [`read_result`](_autosummary/whenthen.agents.html.md#whenthen.agents.read_result)(text)                                 | The result object a run printed: its message (cut), cost, turns, and how it ended.                            |
| [`read_run`](_autosummary/whenthen.agents.html.md#whenthen.agents.read_run)(task, log_text)                          | The result of a finished agent run, read from its log; `None` for a task that is not an agent's.              |
| [`split_tools`](_autosummary/whenthen.agents.html.md#whenthen.agents.split_tools)(text)                                 | `Read,Bash(git log:*, x)` -> `['Read', 'Bash(git log:*, x)']`: commas inside parentheses stay.                |

### Classes

| [`Runner`](_autosummary/whenthen.agents.html.md#whenthen.agents.Runner)(argv, result[, one_run])   | One agent program: how its command is built, and how its output is read.   |
|------------------------------------------------------------------------------------|----------------------------------------------------------------------------|

### Exceptions

| [`AgentError`](_autosummary/whenthen.agents.html.md#whenthen.agents.AgentError)   | An agent task cannot be built.   |
|---------------------------------------------------------------|----------------------------------|

### *exception* whenthen.agents.AgentError

Bases: [`WhenthenError`](_autosummary/whenthen.errors.html.md#whenthen.errors.WhenthenError), [`ValueError`](https://docs.python.org/3/builtins/exceptions.html#ValueError)

An agent task cannot be built.

### whenthen.agents.DFLT_BUDGET_USD *= 2.0*

The spend cap of a job that names none, in dollars at list price.

### whenthen.agents.DFLT_TIMEOUT_S *= 1800*

The time limit of an agent job that names none, in seconds.

### whenthen.agents.DFLT_TOOLS *= ('Read', 'Grep', 'Glob')*

read-only ones.

* **Type:**
  Tools an agent job may use unless the job names others

### whenthen.agents.MAX_MESSAGE_CHARS *= 4000*

The longest final message kept in a run record, in characters.

### whenthen.agents.RUNNERS *: [dict](https://docs.python.org/3/builtins/stdtypes.html#dict)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [Runner](_autosummary/whenthen.agents.html.md#whenthen.agents.Runner)]* *= {'claude': Runner(argv=<function claude_argv>, result=<function read_result>, one_run=<function claude_one_run>)}*

The agent programs a task can name, by the name stored in `task["agent"]["runner"]`.

### *class* whenthen.agents.Runner(argv, result, one_run=<function Runner.<lambda>>)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One agent program: how its command is built, and how its output is read.

`argv` builds the stored command (it is passed the job’s `name`); `one_run`
turns it into the command of a single run and says what to record before it starts.

### whenthen.agents.UNATTENDED_MODES *= ('dontAsk',)*

`--permission-mode` values under which a tool that is not allowed is denied, not asked about.

### whenthen.agents.build(prompt, `*`, runner='claude', tools=None, budget_usd=None, model=None, name=None)

`(argv, marker)`: the command for a prompt, and what to put under `task["agent"]`.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]]

### whenthen.agents.claude_argv(prompt, `*`, tools=('Read', 'Grep', 'Glob'), budget_usd=2.0, model=None, name=None, program=None)

The `claude -p` command for `prompt`: JSON output, deny-by-default, an allowlist and a cap.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.agents.claude_one_run(argv)

The command for one run, with a session id chosen before it starts.

A run stopped before it prints a result can then still be found and resumed.

```pycon
>>> argv, facts = claude_one_run(['claude', '-p', 'x'])
>>> argv[-2:] == ['--session-id', facts['session_id']]
True
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]]

### whenthen.agents.current(task)

The task with its command rebuilt to today’s safe defaults (a task that is not an agent’s is returned as is).

The prompt, tools, spend cap, model and session name are read back from the command stored when the job
was added, so a fix to the defaults reaches jobs added before it. The program’s path is kept.
A command that cannot be rebuilt (tools refused today) comes back with `refused`, the
reason [`whenthen.core.fire()`](_autosummary/whenthen.core.html.md#whenthen.core.fire) records instead of running it.

* **Return type:**
  [`Mapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Mapping)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.agents.one_run(task)

`(task, facts)` for a single run of `task`; a task that is not an agent’s is returned as is.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`Mapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Mapping)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)], [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]]

### whenthen.agents.read_result(text)

The result object a run printed: its message (cut), cost, turns, and how it ended.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.agents.read_run(task, log_text)

The result of a finished agent run, read from its log; `None` for a task that is not an agent’s.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.agents.split_tools(text)

`Read,Bash(git log:*, x)` -> `['Read', 'Bash(git log:*, x)']`: commas inside parentheses stay.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]


# _autosummary/whenthen.alerts.html.md

# whenthen.alerts

Telling someone when a job keeps failing, and when it works again.

`whenthen status` says what is failing, to whoever asks. This module is for when
nobody asks: one command, set once for the installation (`whenthen on-failure`),
is run

- once when a job has failed `streak` runs in a row (event `failing`),
- once when a job reported as failing has a run that ends ok (`recovered`),
- once when a job reported as failing is removed (`removed`).

whenthen knows nothing about where the report goes. The command is any program: a
push tool, a mail command, a script; [`whenthen.github_issue`](_autosummary/whenthen.github_issue.html.md#module-whenthen.github_issue) is one that ships
with the package. It is told what happened through its environment
([`REPORT_ENV`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.REPORT_ENV)).

How it works. After each run (and before the next one, which catches a run that was
killed), [`watch()`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.watch) reads the job’s latest run records and, when the job has
crossed into failing or out of it, writes an **alert** record under `alerts/`. The
tick delivers what is pending ([`claim_due()`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.claim_due), then `whenthen report <job>` in a
process of its own, so a slow report never holds up the schedule), and tries again
later when the command itself failed. Nothing is watched, and no alert is written,
while no command is set.

The alert record is the one piece of state: whether the job’s failure was said. The
streak itself is always counted afresh from the run records.

```pycon
>>> health([{'status': 'failed', 'started_at': '2026-12-04T10:02:00+00:00'},
...         {'status': 'skipped_overlap'},
...         {'status': 'timeout', 'started_at': '2026-12-04T10:00:00+00:00'},
...         {'status': 'ok'}])['streak']
2
```

### Module Attributes

| [`DFLT_STREAK`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.DFLT_STREAK)           | Failed runs in a row before a job is reported, unless the job or the setting says otherwise.   |
|------------------------------------------------------------------------|------------------------------------------------------------------------------------------------|
| [`DFLT_REPORT_TIMEOUT_S`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.DFLT_REPORT_TIMEOUT_S) | The report command is stopped after this many seconds unless the setting gives a timeout.      |
| [`MAX_REPORT_TRIES`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.MAX_REPORT_TRIES)      | A report whose command failed is tried again at most this many times in all.                   |
| [`REPORT_RETRY_SECONDS`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.REPORT_RETRY_SECONDS)  | Seconds between two tries of the same report.                                                  |
| [`RETRY_MARGIN_SECONDS`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.RETRY_MARGIN_SECONDS)  | A report is tried again no sooner than this many seconds after its command's timeout.          |
| [`LOCK_WAIT_S`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.LOCK_WAIT_S)           | Seconds a watch or a delivery waits for a job's alert lock before giving up.                   |
| [`REPORT_ENV`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.REPORT_ENV)            | What the report command finds in its environment, besides the setting's own.                   |

### Functions

| [`alerts_store`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.alerts_store)([root])                            | Per job, the report that is pending or the failure that is still open.                                        |
|--------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------|
| [`claim_due`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.claim_due)(\*[, root, now])                      | The jobs whose report should be sent now; each is claimed, so two ticks send it once.                         |
| [`deliver`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.deliver)(name, \*[, root, alert, run])           | Run the report command for job `name`'s alert and record how it went.                                         |
| [`deliver_due`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.deliver_due)(\*[, root, now, spawn])             | Start the reports that are due; return the jobs they are for.                                                 |
| [`health`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.health)(records, \*[, since, enough])            | What a job's runs (newest first) say: `streak`, `since`, `recovered`.                                         |
| [`installation_id`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.installation_id)([root])                         | A random id for this installation, made the first time it is asked for.                                       |
| [`installation_path`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.installation_path)([root])                       | The file that holds this installation's random id.                                                            |
| [`make_alert`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.make_alert)(event, job, found, now)              | The record of one thing to report about `job`: what happened, and what the report needs.                      |
| [`mark_removed`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.mark_removed)(\*[, root, now])                   | Turn the open alert of a job that no longer exists into a `removed` report.                                   |
| [`on_failure_setting`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.on_failure_setting)([root])                      | The `on_failure` section: `{"task", "streak", "timeout_s"}`, or `None` when unset.                            |
| [`read_settings`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.read_settings)([root])                           | The installation's settings (`{}` when there are none, or the file cannot be read).                           |
| [`report_environment`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.report_environment)(alert, task, \*[, root])     | The environment the report command runs with, for one alert.                                                  |
| [`report_log_path`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.report_log_path)(name[, root])                   | Where the output of the latest report command for one job is kept.                                            |
| [`retry_seconds`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.retry_seconds)(setting)                          | Seconds between two tries of a report: never sooner than its command can still be running.                    |
| [`set_on_failure`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.set_on_failure)(task, \*[, review, streak, ...]) | Store the report command (a command task), or remove it with `task=None`.                                     |
| [`set_section`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.set_section)(name, value, \*[, root])            | Store (or, with `None`, remove) one named section of the settings file.                                       |
| [`settings_path`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.settings_path)([root])                           | The installation's settings file.                                                                             |
| [`spawn_report`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.spawn_report)(name, \*[, root])                  | Start `whenthen report <name>` detached, so the tick does not wait for it.                                    |
| [`threshold`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.threshold)(job, setting)                         | Failed runs in a row before `job` is reported; `0` means never.                                               |
| [`undelivered`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.undelivered)([root])                             | Alerts whose report did not get through: what `status` shows as a problem.                                    |
| [`watch`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.watch)(name, \*[, root, now, setting])           | Raise or clear the alert of job `name` if its latest runs call for it.                                        |
| [`watch_all`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.watch_all)(\*[, root, now])                      | [`watch()`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.watch) every job: for when the report command is first set. |

### whenthen.alerts.DFLT_REPORT_TIMEOUT_S *= 120.0*

The report command is stopped after this many seconds unless the setting gives a timeout.

### whenthen.alerts.DFLT_STREAK *= 3*

Failed runs in a row before a job is reported, unless the job or the setting says otherwise.

### whenthen.alerts.LOCK_WAIT_S *= 10.0*

Seconds a watch or a delivery waits for a job’s alert lock before giving up.

### whenthen.alerts.MAX_REPORT_TRIES *= 5*

A report whose command failed is tried again at most this many times in all.

### whenthen.alerts.REPORT_ENV *= {'WHENTHEN_DETAIL': 'why the latest failed run failed, when whenthen knows (a refused run has no log, so no last line); treat it as private, it can name paths', 'WHENTHEN_EVENT': 'failing, recovered or removed', 'WHENTHEN_INSTALLATION': 'a random id of this installation, made once: tells two machines apart, names neither', 'WHENTHEN_JOB': "the job's name", 'WHENTHEN_LAST_LINE': 'the last line the latest failed run wrote; treat it as private', 'WHENTHEN_OWNER_REPO': 'the repository the job declares (owner/name), or empty', 'WHENTHEN_SINCE': 'when the first failed run of the streak started (ISO, UTC)', 'WHENTHEN_STATUS': "the latest run's status (failed, timeout, error, interrupted, ok)", 'WHENTHEN_STREAK': 'failed runs in a row when the report was raised', 'WHENTHEN_TRIAL': '1 when the report was asked for by hand as a trial: say what would be done, change nothing', 'WHENTHEN_WHEN': "the job's schedule, in words"}*

What the report command finds in its environment, besides the setting’s own.

### whenthen.alerts.REPORT_RETRY_SECONDS *= 600*

Seconds between two tries of the same report.

### whenthen.alerts.RETRY_MARGIN_SECONDS *= 60*

A report is tried again no sooner than this many seconds after its command’s timeout.

### whenthen.alerts.alerts_store(root=None)

Per job, the report that is pending or the failure that is still open.

* **Return type:**
  [`MutableMapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.MutableMapping)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.alerts.claim_due(`*`, root=None, now=None)

The jobs whose report should be sent now; each is claimed, so two ticks send it once.

A report is due when it was never tried, or when its last try failed (or never
came back) at least [`retry_seconds()`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.retry_seconds) ago, up to [`MAX_REPORT_TRIES`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.MAX_REPORT_TRIES)
tries. Never raises.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.alerts.deliver(name, `*`, root=None, alert=None, run=None)

Run the report command for job `name`’s alert and record how it went.

`alert` sends that alert instead of the stored one and records nothing (a trial
by hand). `run(task, env, log_path, timeout_s)` runs the command
([`whenthen.core.run_command()`](_autosummary/whenthen.core.html.md#whenthen.core.run_command) by default). Whatever goes wrong while the
command is prepared or run is recorded as a failed try, so it is tried again and
shows in `status`. After a `recovered` or `removed` report is delivered,
the alert is dropped: there is nothing left to watch.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.alerts.deliver_due(`*`, root=None, now=None, spawn=None)

Start the reports that are due; return the jobs they are for. The tick calls this.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.alerts.health(records, `*`, since=None, enough=None)

What a job’s runs (newest first) say: `streak`, `since`, `recovered`.

Only runs that tried the task count: a run skipped because the previous one was
still going, or an occurrence that was missed, says nothing either way. `since`
(an ISO instant: when the job was added or last replaced) leaves out the runs of
an earlier definition of the job. `enough` stops the count there, so a job that
has failed for a month is not read to its first failure every time; `records`
may be a lazy iterable, read only as far as needed.

```pycon
>>> health([{'status': 'ok'}, {'status': 'failed'}])
{'streak': 0, 'since': None, 'recovered': True, 'status': 'ok', 'last_line': '', 'detail': ''}
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.alerts.installation_id(root=None)

A random id for this installation, made the first time it is asked for.

A report command uses it to tell this installation’s issue for a job from another
machine’s. It is random, not derived from the machine’s name or any path, so it
can be written where others read it. It has a file of its own and is written
once, whole (a link to a finished file), so nothing that rewrites the settings can
change it and two processes asking at once get the same answer.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.alerts.installation_path(root=None)

The file that holds this installation’s random id.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### whenthen.alerts.make_alert(event, job, found, now)

The record of one thing to report about `job`: what happened, and what the report needs.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.alerts.mark_removed(`*`, root=None, now=None)

Turn the open alert of a job that no longer exists into a `removed` report.

An alert whose failure was never said is dropped instead.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.alerts.on_failure_setting(root=None)

The `on_failure` section: `{"task", "streak", "timeout_s"}`, or `None` when unset.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.alerts.read_settings(root=None)

The installation’s settings (`{}` when there are none, or the file cannot be read).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.alerts.report_environment(alert, task, `*`, root=None)

The environment the report command runs with, for one alert.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.alerts.report_log_path(name, root=None)

Where the output of the latest report command for one job is kept.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### whenthen.alerts.retry_seconds(setting)

Seconds between two tries of a report: never sooner than its command can still be running.

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)

### whenthen.alerts.set_on_failure(task, `*`, review=None, streak=3, timeout_s=120.0, root=None, now=None)

Store the report command (a command task), or remove it with `task=None`.

Refuses to write over a settings file it cannot read.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.alerts.set_section(name, value, `*`, root=None)

Store (or, with `None`, remove) one named section of the settings file.

Refuses to write over a settings file it cannot read, and is refused inside a run.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.alerts.settings_path(root=None)

The installation’s settings file.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### whenthen.alerts.spawn_report(name, `*`, root=None)

Start `whenthen report <name>` detached, so the tick does not wait for it.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.alerts.threshold(job, setting)

Failed runs in a row before `job` is reported; `0` means never.

The job’s own number, else the installation’s; except that a job which runs once
(`--at`, `--in`) is reported at its first failure, its only run being its only
chance.

* **Return type:**
  [`int`](https://docs.python.org/3/builtins/functions.html#int)

### whenthen.alerts.undelivered(root=None)

Alerts whose report did not get through: what `status` shows as a problem.

That is a report whose command failed, and one whose tries are used up without
the command ever saying how it went.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]]

### whenthen.alerts.watch(name, `*`, root=None, now=None, setting=None)

Raise or clear the alert of job `name` if its latest runs call for it.

Returns the alert written, or `None` when nothing is to be reported. Does nothing
while no report command is set. A paused job is not newly reported. When a job
recovers before anyone was told it was failing, its alert is dropped and nothing
is sent. Never raises: a watch must not break the run it follows.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.alerts.watch_all(`*`, root=None, now=None)

[`watch()`](_autosummary/whenthen.alerts.html.md#whenthen.alerts.watch) every job: for when the report command is first set.

A job that will never run again (a one-off that has run) is left out: its old
failure could be reported, but nothing would ever close the report.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]]


# _autosummary/whenthen.checks.html.md

# whenthen.checks

Checks: asking a job’s condition, and remembering what it answered.

A job with `--when "<command>"` runs when that command’s answer turns from no to yes.
The tick only starts `whenthen check <job>` in a process of its own ([`look()`](_autosummary/whenthen.checks.html.md#whenthen.checks.look)), so
a check that hangs holds up no other job. The look writes the answer in the job’s state,
and the next tick finds the change there, as it finds a time that has come
([`whenthen.triggers.due()`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.due)).

The exit status is the answer, as for `test`, `grep -q` and `git diff --quiet`: 0
is yes, 1 is no. Anything else (another status, a program that cannot start, the time
limit) is *unknown*, which is neither: the last answer stands, nothing is run, and
`whenthen status` says so when it goes on.

```pycon
>>> answer_of("ok", 0), answer_of("failed", 1), answer_of("failed", 2), answer_of("timeout", None)
(True, False, None, None)
```

### Module Attributes

| [`UNKNOWN_IN_A_ROW`](_autosummary/whenthen.checks.html.md#whenthen.checks.UNKNOWN_IN_A_ROW)   | Looks in a row without an answer before `status` calls it a problem.               |
|---------------------------------------------------------------------|------------------------------------------------------------------------------------|
| [`MAX_OUTPUT_BYTES`](_autosummary/whenthen.checks.html.md#whenthen.checks.MAX_OUTPUT_BYTES)   | How much of a check's output is kept while it runs (only its end is ever shown).   |
| [`LOST_LOOK_S`](_autosummary/whenthen.checks.html.md#whenthen.checks.LOST_LOOK_S)        | Seconds past its time limit after which a look that never reported is called lost. |

### Functions

| [`answer_of`](_autosummary/whenthen.checks.html.md#whenthen.checks.answer_of)(status, code)       | Yes, no, or unknown (`None`), from how the check's command ended.                         |
|--------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------|
| [`ask`](_autosummary/whenthen.checks.html.md#whenthen.checks.ask)(job)                      | Run the job's check once; its answer, and for an unknown one, why.                        |
| [`look`](_autosummary/whenthen.checks.html.md#whenthen.checks.look)(name, \*[, root, now])   | Ask job `name`'s check once and remember the answer; one look at a time.                  |
| [`problem`](_autosummary/whenthen.checks.html.md#whenthen.checks.problem)(job, \*, now[, root]) | What is wrong with the job's check, for `status`; `None` when it answers.                 |
| [`summary`](_autosummary/whenthen.checks.html.md#whenthen.checks.summary)(job, \*[, root])      | What a person asks about a check: the command, its last answer and when, the last change. |

### whenthen.checks.LOST_LOOK_S *= 120*

Seconds past its time limit after which a look that never reported is called lost.

### whenthen.checks.MAX_OUTPUT_BYTES *= 1000000*

How much of a check’s output is kept while it runs (only its end is ever shown).

### whenthen.checks.UNKNOWN_IN_A_ROW *= 3*

Looks in a row without an answer before `status` calls it a problem.

### whenthen.checks.answer_of(status, code)

Yes, no, or unknown (`None`), from how the check’s command ended.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.checks.ask(job)

Run the job’s check once; its answer, and for an unknown one, why.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`bool`](https://docs.python.org/3/builtins/functions.html#bool) | [`None`](https://docs.python.org/3/builtins/constants.html#None), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.checks.look(name, `*`, root=None, now=None)

Ask job `name`’s check once and remember the answer; one look at a time.

The answer is dropped when the job was changed, paused or removed while the check
ran: it is not the answer to what the job asks now.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.checks.problem(job, `*`, now, root=None)

What is wrong with the job’s check, for `status`; `None` when it answers.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.checks.summary(job, `*`, root=None)

What a person asks about a check: the command, its last answer and when, the last change.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]


# _autosummary/whenthen.clocks.html.md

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

Which one is the default depends on the machine ([`default_name()`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.default_name)). On macOS it is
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

| [`MARKER`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.MARKER)          | The comment that marks whenthen's crontab line.                                            |
|------------------------------------------------------------------|--------------------------------------------------------------------------------------------|
| [`LAUNCHD_LABEL`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.LAUNCHD_LABEL)   | The label of whenthen's launchd agent, and the name of its file.                           |
| [`DFLT_AGENTS_DIR`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.DFLT_AGENTS_DIR) | Where a user's own launchd agents live.                                                    |
| [`SYSTEMD_UNIT`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.SYSTEMD_UNIT)    | `<name>.service` and `<name>.timer`.                                                       |
| [`TICK_SECONDS`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.TICK_SECONDS)    | How often a clock runs the tick.                                                           |
| [`PYTHONPATH_ENV`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.PYTHONPATH_ENV)  | The variable that puts a folder ahead of the installed packages on the import path.        |
| [`PINNED_FOLDER`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.PINNED_FOLDER)   | The folder, under the data root, that holds the copies of the package a pinned clock runs. |
| [`UNLOAD_WAIT_S`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.UNLOAD_WAIT_S)   | How long to wait for launchd to let go of an agent before loading its new file.            |
| [`RUN_TIMEOUT_S`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.RUN_TIMEOUT_S)   | How long one call to the machine's scheduler may take before it counts as failed.          |
| [`CLOCKS`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.CLOCKS)          | name -> clock class.                                                                       |

### Functions

| [`cron_line`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.cron_line)(\*[, python, root, pythonpath])     | whenthen's crontab line: every minute, the tick command, the marker.                      |
|------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------|
| [`default_name`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.default_name)()                                | The clock to install on this machine when none is named.                                  |
| [`find_line`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.find_line)(crontab[, marker])                  | The line marked `marker` in `crontab`, if it has one.                                     |
| [`installed_names`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.installed_names)([root])                       | The names of the clocks installed for `root` now (normally one, or none).                 |
| [`installed_pin`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.installed_pin)(env[, root])                    | The pinned folder an installed clock's environment names, when it is one of ours.         |
| [`label_for`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.label_for)([root])                             | The launchd label of one data root's agent: the plain one, or one with the root's digest. |
| [`launchd_agent`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.launchd_agent)(\*[, python, root, pythonpath]) | whenthen's launchd agent as the dict its file holds: the tick, on every minute.           |
| [`marker_for`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.marker_for)([root])                            | The comment that marks the crontab line of one data root.                                 |
| [`pin_package`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.pin_package)([root])                           | Copy the running package under the data root; return the folder to put on `PYTHONPATH`.   |
| [`pinned_dir`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.pinned_dir)([root])                            | The folder under the data root that holds the pinned copies of the package.               |
| [`systemd_units`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.systemd_units)(\*[, python, root, pythonpath]) | whenthen's service and timer, as `file name -> text`: the tick, on every minute.          |
| [`tick_command`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.tick_command)(\*[, python, root, pythonpath])  | The shell command the cron clock runs each minute.                                        |
| [`tick_spec`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.tick_spec)(\*[, python, root, pythonpath])     | What a clock must run each minute, in parts: `argv`, `env` and the `log` path.            |
| [`unit_name_for`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.unit_name_for)([root])                         | The name of one data root's units: the plain one, or one with the root's digest.          |
| [`units_dir`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.units_dir)()                                   | Where the user's own systemd units live.                                                  |
| [`with_line`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.with_line)(crontab, line[, marker])            | `crontab` with the line marked `marker` replaced by (or appended as) `line`.              |
| [`without_line`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.without_line)(crontab[, marker])               | `crontab` with the line marked `marker` removed; every other line untouched.              |

### Classes

| [`CronClock`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.CronClock)(\*[, python, root, pythonpath])         | The default clock: one marked line in the invoking user's crontab.                |
|----------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------|
| [`LaunchdClock`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.LaunchdClock)(\*[, python, root, agents_dir, ...]) | One agent file in the user's own launchd domain, which runs the tick each minute. |
| [`SystemdClock`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.SystemdClock)(\*[, python, root, unit_dir, ...])   | A systemd user service and timer that run the tick each minute.                   |

### Exceptions

| [`ClockError`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.ClockError)   | The clock could not be read or written on this machine.   |
|---------------------------------------------------------------|-----------------------------------------------------------|

### whenthen.clocks.CLOCKS *: [dict](https://docs.python.org/3/builtins/stdtypes.html#dict)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [type](https://docs.python.org/3/builtins/functions.html#type)[[CronClock](_autosummary/whenthen.clocks.html.md#whenthen.clocks.CronClock)] | [type](https://docs.python.org/3/builtins/functions.html#type)[[LaunchdClock](_autosummary/whenthen.clocks.html.md#whenthen.clocks.LaunchdClock)] | [type](https://docs.python.org/3/builtins/functions.html#type)[[SystemdClock](_autosummary/whenthen.clocks.html.md#whenthen.clocks.SystemdClock)]]* *= {'cron': <class 'whenthen.clocks.CronClock'>, 'launchd': <class 'whenthen.clocks.LaunchdClock'>, 'systemd': <class 'whenthen.clocks.SystemdClock'>}*

name -> clock class. Each takes `root=` and has `install()`, `remove()`, `status()`.

### *exception* whenthen.clocks.ClockError

Bases: [`WhenthenError`](_autosummary/whenthen.errors.html.md#whenthen.errors.WhenthenError), [`RuntimeError`](https://docs.python.org/3/builtins/exceptions.html#RuntimeError)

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
error, a crash, belongs in the log. `pythonpath` (see [`pin_package()`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.pin_package)) makes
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


# _autosummary/whenthen.core.html.md

# whenthen.core

The engine: a job is `(trigger, task, policy)`; a tick finds what is due; `fire` runs it.

Three verbs carry the whole design.

- [`make_job()`](_autosummary/whenthen.core.html.md#whenthen.core.make_job) builds and checks a job record (plain JSON) and [`put_job()`](_autosummary/whenthen.core.html.md#whenthen.core.put_job)
  stores it.
- [`tick()`](_autosummary/whenthen.core.html.md#whenthen.core.tick) is stateless: it derives what is due from the records and the time it
  is given, claims each due occurrence by writing its key, and starts one detached
  `fire` per occurrence. Nothing is held in memory between ticks, so a tick that
  crashes is repaired by the next one, and a machine that slept catches up on waking.
- [`fire()`](_autosummary/whenthen.core.html.md#whenthen.core.fire) is the single entry point every run goes through, whoever asks: the
  tick, a person (`whenthen run`), or an outside program with an event. Dedupe by occurrence
  key, the overlap lock, the environment, the timeout, the log and the run record
  all live here and nowhere else.

That last point is the seam for conditions that are not about time: anything that
can decide “now” calls `fire` with a key of its own and inherits every guarantee.

The tick knows nothing about time: it asks each job’s trigger whether an occurrence
is due ([`whenthen.triggers.due()`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.due)), so a new kind of condition is an entry in
[`whenthen.triggers.KINDS`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.KINDS) and no change here.

Keyword arguments with working defaults: `root` (the data directory), `now` (the
time, for tests and replays), and `spawn` (how the tick starts a run, for a program
that embeds the tick; default a detached process).

### Module Attributes

| [`FIRE_ENV`](_autosummary/whenthen.core.html.md#whenthen.core.FIRE_ENV)               | Set in the environment of every task whenthen runs.                                                                                                             |
|-------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`BASE_ENV`](_autosummary/whenthen.core.html.md#whenthen.core.BASE_ENV)               | Variables copied from the firing process into a task's environment.                                                                                             |
| [`STALE_CLOCK_SECONDS`](_autosummary/whenthen.core.html.md#whenthen.core.STALE_CLOCK_SECONDS)    | The clock is called stale when its last tick is older than this many seconds.                                                                                   |
| [`UNSTARTED_SECONDS`](_autosummary/whenthen.core.html.md#whenthen.core.UNSTARTED_SECONDS)      | An occurrence the tick claimed is reported if it has no run record after this long.                                                                             |
| [`MAX_CLOCK_LOG_BYTES`](_autosummary/whenthen.core.html.md#whenthen.core.MAX_CLOCK_LOG_BYTES)    | The clock's own log (what the tick wrote to stderr) is cut back when it passes this size.                                                                       |
| [`LOG_LOOK_S`](_autosummary/whenthen.core.html.md#whenthen.core.LOG_LOOK_S)             | Seconds between two looks at a log that is kept short while its task runs.                                                                                      |
| [`LOG_KEPT_BYTES`](_autosummary/whenthen.core.html.md#whenthen.core.LOG_KEPT_BYTES)         |                                                                                                                                                                 |
| [`MAX_PIPE_BYTES`](_autosummary/whenthen.core.html.md#whenthen.core.MAX_PIPE_BYTES)         | What a pipe can hold at most (Linux, unprivileged), and how much is read of it at a time.                                                                       |
| [`DFLT_KEEP_RUNS`](_autosummary/whenthen.core.html.md#whenthen.core.DFLT_KEEP_RUNS)         | Run records (and their logs) kept per job; older ones are dropped after each run.                                                                               |
| [`KEEP_TRIED_RUNS`](_autosummary/whenthen.core.html.md#whenthen.core.KEEP_TRIED_RUNS)        | Beyond those, this many older failed runs of a streak that is still going are kept too, so that a job whose runs are mostly skipped still shows its failures.   |
| [`MAX_DELAY_SECONDS`](_autosummary/whenthen.core.html.md#whenthen.core.MAX_DELAY_SECONDS)      | The longest a job's start may be delayed after the tick finds it due.                                                                                           |
| [`MIN_CATCH_UP_GAP_S`](_autosummary/whenthen.core.html.md#whenthen.core.MIN_CATCH_UP_GAP_S)     | `catch_up=all` starts one occurrence per tick (a minute), so gaps must be at least two ticks.                                                                   |
| [`PROBE_GRACE_S`](_autosummary/whenthen.core.html.md#whenthen.core.PROBE_GRACE_S)          | Seconds a run that replaces the previous one waits for it to end (it is stopped, then killed).                                                                  |
| [`ANY_MACHINE`](_autosummary/whenthen.core.html.md#whenthen.core.ANY_MACHINE)            | the tick never skips it.                                                                                                                                        |
| [`FAILED_STATUSES`](_autosummary/whenthen.core.html.md#whenthen.core.FAILED_STATUSES)        | Run statuses that mean the task did not do its work.                                                                                                            |
| [`AGENT_LOG_BYTES`](_autosummary/whenthen.core.html.md#whenthen.core.AGENT_LOG_BYTES)        | How much of the end of a run's log is read for an agent's result.                                                                                               |
| [`DFLT_RETRY_AFTER_S`](_autosummary/whenthen.core.html.md#whenthen.core.DFLT_RETRY_AFTER_S)     | Seconds between a failed attempt and its retry when the job gives no `retry_after`.                                                                             |
| [`MAX_RETRIES`](_autosummary/whenthen.core.html.md#whenthen.core.MAX_RETRIES)            | The most retries a job can ask for.                                                                                                                             |
| [`EVENT_FILE_ENV`](_autosummary/whenthen.core.html.md#whenthen.core.EVENT_FILE_ENV)         | a JSON file, a CloudEvent.                                                                                                                                      |
| [`MAX_EVENT_BYTES`](_autosummary/whenthen.core.html.md#whenthen.core.MAX_EVENT_BYTES)        | The largest event, its data included, and how many may wait for one job.                                                                                        |
| [`MAX_EVENT_ATTRIBUTE`](_autosummary/whenthen.core.html.md#whenthen.core.MAX_EVENT_ATTRIBUTE)    | The longest id, source or subject of an event.                                                                                                                  |
| [`PLACE_EVENTS`](_autosummary/whenthen.core.html.md#whenthen.core.PLACE_EVENTS)           | its name is the subject, and they carry nothing else, so that no coordinate is ever stored or logged here.                                                      |
| [`MAX_EVENT_HOPS`](_autosummary/whenthen.core.html.md#whenthen.core.MAX_EVENT_HOPS)         | How many events may follow from one another (a job that an event started sends one, and so on): two jobs that answer each other stop there.                     |
| [`MIN_CHECK_GRACE_S`](_autosummary/whenthen.core.html.md#whenthen.core.MIN_CHECK_GRACE_S)      | its run starts a tick after the answer.                                                                                                                         |
| [`MAX_RESPAWNS`](_autosummary/whenthen.core.html.md#whenthen.core.MAX_RESPAWNS)           | A claimed occurrence whose run never started, or a retry that never ran (the job was busy, or its run never came up), is started again at most this many times. |
| [`LOST_RETRY_LOOK_S`](_autosummary/whenthen.core.html.md#whenthen.core.LOST_RETRY_LOOK_S)      | How often the tick looks for records that say `retrying` with no retry left (each look reads every record kept).                                                |
| [`STATE_LOCK_WAIT_S`](_autosummary/whenthen.core.html.md#whenthen.core.STATE_LOCK_WAIT_S)      | How long a reader-writer of a job's state waits for another one to finish.                                                                                      |
| [`TICK_STATE_LOCK_WAIT_S`](_autosummary/whenthen.core.html.md#whenthen.core.TICK_STATE_LOCK_WAIT_S) | it holds the tick lock meanwhile, so a job held longer is left to the next tick rather than delaying every other job (#128).                                    |

### Functions

| [`belongs_here`](_autosummary/whenthen.core.html.md#whenthen.core.belongs_here)(job)                                 | Whether the tick of this machine runs the job: it was added here, or is for any machine.                                                                           |
|----------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`clock_heartbeat`](_autosummary/whenthen.core.html.md#whenthen.core.clock_heartbeat)(\*[, root, now])                  | When the tick last ran, and whether that is too long ago.                                                                                                          |
| [`command_task`](_autosummary/whenthen.core.html.md#whenthen.core.command_task)(argv, \*[, cwd, env, env_file])      | A command task: one program and its arguments, run without a shell.                                                                                                |
| [`describe_task`](_autosummary/whenthen.core.html.md#whenthen.core.describe_task)(task)                               | A task as one line a person can read (and, for a command, paste into a shell).                                                                                     |
| [`emit`](_autosummary/whenthen.core.html.md#whenthen.core.emit)(type, \*[, id, source, subject, data, ...])  | Say that something happened: every job that listens for it runs once, and this returns at once.                                                                    |
| [`event_path`](_autosummary/whenthen.core.html.md#whenthen.core.event_path)(name, occurrence, root)                | Where the event an occurrence is a run of is kept, beside its run record.                                                                                          |
| [`events_waiting`](_autosummary/whenthen.core.html.md#whenthen.core.events_waiting)(name, \*[, root])                  | How many events wait for job `name` to be free.                                                                                                                    |
| [`failures_in_a_row`](_autosummary/whenthen.core.html.md#whenthen.core.failures_in_a_row)(records, \*[, since])           | How many of the latest runs failed, counting back from the newest.                                                                                                 |
| [`file_sha256`](_autosummary/whenthen.core.html.md#whenthen.core.file_sha256)(path)                                 | The SHA-256 of a file's bytes, as hex.                                                                                                                             |
| [`fire`](_autosummary/whenthen.core.html.md#whenthen.core.fire)(name, \*[, occurrence, scheduled_for, ...])  | Run job `name` once, for one occurrence, and return the run record (see `_fire()`).                                                                                |
| [`fire_detached`](_autosummary/whenthen.core.html.md#whenthen.core.fire_detached)(name, \*[, occurrence, ...])        | Start a run of the job and return at once: what [`fire()`](_autosummary/whenthen.core.html.md#whenthen.core.fire) does, in a process of its own, which records how it ended. |
| [`get_job`](_autosummary/whenthen.core.html.md#whenthen.core.get_job)(name, \*[, root])                         | The job called `name`; an error naming the jobs that exist when there is none.                                                                                     |
| [`iso`](_autosummary/whenthen.core.html.md#whenthen.core.iso)(when)                                         | An instant as ISO text in UTC, to the second.                                                                                                                      |
| [`iter_runs`](_autosummary/whenthen.core.html.md#whenthen.core.iter_runs)(name, \*[, root])                       | A job's run records, newest first, each read only when asked for.                                                                                                  |
| [`job_state`](_autosummary/whenthen.core.html.md#whenthen.core.job_state)(job, \*[, root, now])                   | `paused`, `done` (it will never fire again), `waiting` (for an event) or `active`.                                                                                 |
| [`job_state_lock`](_autosummary/whenthen.core.html.md#whenthen.core.job_state_lock)(name, \*[, root, wait])            | Hold job `name`'s state lock: one read and the write made from it at a time (#123).                                                                                |
| [`jobs_store`](_autosummary/whenthen.core.html.md#whenthen.core.jobs_store)([root])                                | Job definitions by name.                                                                                                                                           |
| [`make_job`](_autosummary/whenthen.core.html.md#whenthen.core.make_job)(name, \*, trigger, task[, overlap, ...]) | A checked job record, not yet stored.                                                                                                                              |
| [`next_run`](_autosummary/whenthen.core.html.md#whenthen.core.next_run)(job, \*[, root, now])                    | The first occurrence not yet handled (`None` if paused, finished, or not forecastable).                                                                            |
| [`of_definition`](_autosummary/whenthen.core.html.md#whenthen.core.of_definition)(records, since)                     | The `records` (newest first) of the job's definition of `since`; all without one.                                                                                  |
| [`put_job`](_autosummary/whenthen.core.html.md#whenthen.core.put_job)(job, \*[, replace, root])                 | Store `job`.                                                                                                                                                       |
| [`record_stem`](_autosummary/whenthen.core.html.md#whenthen.core.record_stem)(occurrence)                           | The file name a run record gets for an occurrence key.                                                                                                             |
| [`refuse_inside_a_run`](_autosummary/whenthen.core.html.md#whenthen.core.refuse_inside_a_run)(what)                         | Raise when this process was started by whenthen: a scheduled run may not `what`.                                                                                   |
| [`remove_job`](_autosummary/whenthen.core.html.md#whenthen.core.remove_job)(name, \*[, root])                      | Take a job out of the schedule.                                                                                                                                    |
| [`resolve_program`](_autosummary/whenthen.core.html.md#whenthen.core.resolve_program)(program, \*[, path, cwd])         | The absolute path of `program`, looked up on `path` as the scheduler would.                                                                                        |
| [`run_command`](_autosummary/whenthen.core.html.md#whenthen.core.run_command)(task, env, log_path, timeout_s, \*)   | Run the task; return `(status, exit_code, detail)`.                                                                                                                |
| [`run_lock_path`](_autosummary/whenthen.core.html.md#whenthen.core.run_lock_path)(root, name, key)                    | The lock one run (a job's occurrence) holds from before its record is written until it ends.                                                                       |
| [`running`](_autosummary/whenthen.core.html.md#whenthen.core.running)(name, \*[, root, not_pid])                | The record of a run of `name` that is going on right now, if there is one (not `not_pid`'s).                                                                       |
| [`runs`](_autosummary/whenthen.core.html.md#whenthen.core.runs)(name, \*[, limit, root])                     | A job's latest run records, newest first.                                                                                                                          |
| [`runs_counted`](_autosummary/whenthen.core.html.md#whenthen.core.runs_counted)(name, \*[, root])                    | How many runs job `name`'s state says it has started; 0 when it says nothing of it.                                                                                |
| [`runs_dir`](_autosummary/whenthen.core.html.md#whenthen.core.runs_dir)(name[, root])                            | The folder of one job's run records and logs.                                                                                                                      |
| [`set_paused`](_autosummary/whenthen.core.html.md#whenthen.core.set_paused)(name, paused, \*[, root, now])         | Pause or resume a job.                                                                                                                                             |
| [`spawn_detached`](_autosummary/whenthen.core.html.md#whenthen.core.spawn_detached)(argv, \*, root)                    | Start `argv` in a session of its own, pointed at `root`; what it cannot say goes to the clock log.                                                                 |
| [`state_problem`](_autosummary/whenthen.core.html.md#whenthen.core.state_problem)(name, \*[, root])                   | What is wrong with job `name`'s state file, in words; `None` when it is fine or absent.                                                                            |
| [`state_store`](_autosummary/whenthen.core.html.md#whenthen.core.state_store)([root])                               | Per job, the last occurrence the tick handled.                                                                                                                     |
| [`still_waits`](_autosummary/whenthen.core.html.md#whenthen.core.still_waits)(name, \*[, root])                     | Whether the tick would still start something of a job whose definition or state is damaged: a retry, or a claimed run that never came up.                          |
| [`stopped_by_state`](_autosummary/whenthen.core.html.md#whenthen.core.stopped_by_state)(job, \*[, root])                 | What in `job`'s state file keeps it from running, in words, or `None`.                                                                                             |
| [`tail`](_autosummary/whenthen.core.html.md#whenthen.core.tail)(path, \*[, limit, since])                    | The last non-empty line of a log written after byte `since`, read from its tail only.                                                                              |
| [`task_environment`](_autosummary/whenthen.core.html.md#whenthen.core.task_environment)(task, \*, name, occurrence)      | The environment a task runs with: a small base, the task's own, the file's, ours.                                                                                  |
| [`this_machine`](_autosummary/whenthen.core.html.md#whenthen.core.this_machine)()                                    | The name a new job is bound to: a stable one (on macOS the host name changes with the network).                                                                    |
| [`tick`](_autosummary/whenthen.core.html.md#whenthen.core.tick)(\*[, root, now, spawn, look, only])          | Fire every job that is due at `now`; return what was done.                                                                                                         |
| [`unstarted`](_autosummary/whenthen.core.html.md#whenthen.core.unstarted)(job, \*[, root, now])                   | The occurrence the tick claimed for `job` that never got a run record, if any.                                                                                     |
| [`utcnow`](_autosummary/whenthen.core.html.md#whenthen.core.utcnow)()                                          | Now, in UTC.                                                                                                                                                       |
| [`within_end`](_autosummary/whenthen.core.html.md#whenthen.core.within_end)(job, instants, \*[, fired])            | The instants that fall inside the job's own end conditions (`until`, and `count` less `fired`).                                                                    |

### Exceptions

| [`JobError`](_autosummary/whenthen.core.html.md#whenthen.core.JobError)         | A job could not be made, found or run as asked.                                                             |
|-------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------|
| [`StateFileError`](_autosummary/whenthen.core.html.md#whenthen.core.StateFileError)   | A job's state file holds something the scheduler cannot use.                                                |
| [`StateLockTimeout`](_autosummary/whenthen.core.html.md#whenthen.core.StateLockTimeout) | A job's state stayed locked longer than [`STATE_LOCK_WAIT_S`](_autosummary/whenthen.core.html.md#whenthen.core.STATE_LOCK_WAIT_S). |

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
  Where a run started by an event ([`emit()`](_autosummary/whenthen.core.html.md#whenthen.core.emit)) finds it

### whenthen.core.FAILED_STATUSES *= ('failed', 'timeout', 'error', 'interrupted')*

Run statuses that mean the task did not do its work.

### whenthen.core.FIRE_ENV *= 'WHENTHEN_FIRE'*

Set in the environment of every task whenthen runs. `put_job` refuses to add a
job when it is present: a scheduled run may not schedule more runs.

### *exception* whenthen.core.JobError

Bases: [`WhenthenError`](_autosummary/whenthen.errors.html.md#whenthen.errors.WhenthenError), [`ValueError`](https://docs.python.org/3/builtins/exceptions.html#ValueError)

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

Bases: [`WhenthenError`](_autosummary/whenthen.errors.html.md#whenthen.errors.WhenthenError)

A job’s state file holds something the scheduler cannot use.

### *exception* whenthen.core.StateLockTimeout

Bases: [`WhenthenError`](_autosummary/whenthen.errors.html.md#whenthen.errors.WhenthenError)

A job’s state stayed locked longer than [`STATE_LOCK_WAIT_S`](_autosummary/whenthen.core.html.md#whenthen.core.STATE_LOCK_WAIT_S).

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
([`tick()`](_autosummary/whenthen.core.html.md#whenthen.core.tick) with `only`); the others’ runs start at a later tick, oldest event
first. An event is the same event when its `source` and `id` are, and sending it
again is safe. `at` is when it happened: a job’s grace counts from it.

The task finds the event, its `data` included, as a JSON file (a CloudEvent) at
[`EVENT_FILE_ENV`](_autosummary/whenthen.core.html.md#whenthen.core.EVENT_FILE_ENV). It is written by whoever sent it.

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

Start a run of the job and return at once: what [`fire()`](_autosummary/whenthen.core.html.md#whenthen.core.fire) does, in a process of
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
thread. Waits at most `wait` seconds (default [`STATE_LOCK_WAIT_S`](_autosummary/whenthen.core.html.md#whenthen.core.STATE_LOCK_WAIT_S)), then
raises [`StateLockTimeout`](_autosummary/whenthen.core.html.md#whenthen.core.StateLockTimeout).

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
job belongs to, for a report that goes to one ([`whenthen.alerts`](_autosummary/whenthen.alerts.html.md#module-whenthen.alerts)).
`subscription_only` refuses to start an agent run while an API-key route exists
([`whenthen.guards`](_autosummary/whenthen.guards.html.md#module-whenthen.guards)); `None` turns it on when the program is `claude`.
`catch_up` says what a job does for occurrences missed while the machine slept:
`latest` runs the last one (default), `all` runs each, one per tick, oldest first
(`misfire_grace_s` still drops the ones that are too late). `until` (an ISO instant) and `count` end the job: no occurrence after the instant
runs, and no more than `count` do. `retry` is how many more attempts a failed run gets within the same occurrence,
`retry_after_s` the wait before each, and `no_retry_on` the exit codes that mean
a retry will not help; `retry_on` instead lists the only exit codes that are
retried (a run stopped by its timeout has no code, so it is not retried either). `machine` is the machine whose tick runs the job (default: this one; `*` for
whichever machine ticks, which is what a root that only one machine uses needs
when its host name may change). `confirmed_by` is who saw the command and said yes,
and `review` the reasons it was marked ([`whenthen.risk`](_autosummary/whenthen.risk.html.md#module-whenthen.risk)). `source` and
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
[`tick()`](_autosummary/whenthen.core.html.md#whenthen.core.tick) leaves alone (#149).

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

The tick asks each job’s trigger one question ([`whenthen.triggers.due()`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.due)) and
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

A job whose state another writer holds past [`TICK_STATE_LOCK_WAIT_S`](_autosummary/whenthen.core.html.md#whenthen.core.TICK_STATE_LOCK_WAIT_S) is
listed under `busy` and left to the next tick. A failed start whose claim could
not be given back even then is listed under `not_given_back`, with what happens to
it: the claim stays, a `catch_up="all"` job claims nothing after it, and
[`unstarted()`](_autosummary/whenthen.core.html.md#whenthen.core.unstarted) starts it again once it is [`UNSTARTED_SECONDS`](_autosummary/whenthen.core.html.md#whenthen.core.UNSTARTED_SECONDS) old (a
coalescing job’s next occurrence is claimed over it instead). A restart of such a claim, or of a retry,
that fails to start is not given back either: it stays claimed and is started again
later, at most [`MAX_RESPAWNS`](_autosummary/whenthen.core.html.md#whenthen.core.MAX_RESPAWNS) times, so that bound cannot be undone.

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


# _autosummary/whenthen.errors.html.md

# whenthen.errors

The one base class of every error whenthen raises on purpose.

A surface (the command line, a server) catches [`WhenthenError`](_autosummary/whenthen.errors.html.md#whenthen.errors.WhenthenError) to tell “what
was asked cannot be done” (one line for the caller) from a bug (a traceback).

### Exceptions

| [`WhenthenError`](_autosummary/whenthen.errors.html.md#whenthen.errors.WhenthenError)   | What was asked cannot be done; the message says why and what to do.   |
|------------------------------------------------------------------|-----------------------------------------------------------------------|

### *exception* whenthen.errors.WhenthenError

Bases: [`Exception`](https://docs.python.org/3/builtins/exceptions.html#Exception)

What was asked cannot be done; the message says why and what to do.


# _autosummary/whenthen.github_issue.html.md

# whenthen.github_issue

A report command: one GitHub issue per failing job, closed when the job works again.

Set it as the installation’s `on-failure` command:

```default
whenthen on-failure --command "{python} -m whenthen.github_issue" --confirmed-by me
```

It reads what happened from the environment [`whenthen.alerts`](_autosummary/whenthen.alerts.html.md#module-whenthen.alerts) gives it and talks
to GitHub through the `gh` command, which must be signed in for the user the clock
runs as.

- `failing`: opens an issue in the job’s repository (`--owner-repo` on the job,
  else `--repo` here), or adds a comment when the job’s issue is already open.
- `recovered`, `removed`: comments on that issue and closes it.

The issue is found again by a hidden marker in its body, made of the job’s name and
the installation’s random id, so running the command twice for the same event changes
nothing the second time, and two machines with a job of the same name keep two issues.

**What is written.** The job’s name, its schedule, the status and the number of failed
runs. Never the command line, a path or the machine’s name. The last line of the
job’s log (and why a run was refused, when there is no log) is included only when the repository is private (`--last-line`), and
`--if-public owner/name` sends the report for a public repository to another one
instead, with the declared repository named in the title.

A trial (`WHENTHEN_TRIAL=1`, from `whenthen report <job> --event ...`) reads and
writes nothing on GitHub beyond looking up the repository and the job’s issue: it
prints what it would do.

Exit status: 0 when done or when there was nothing to do, 1 when `gh` failed (the
tick tries again later), 2 when it was not started by whenthen.

```pycon
>>> marker('nightly', installation='ab12cd34ef')
'<!-- whenthen: job=nightly installation=ab12cd34ef -->'
```

### Module Attributes

| [`GH_TIMEOUT_S`](_autosummary/whenthen.github_issue.html.md#whenthen.github_issue.GH_TIMEOUT_S)    | Seconds one `gh` call may take.                               |
|------------------------------------------------------------------|---------------------------------------------------------------|
| [`MAX_ISSUES_READ`](_autosummary/whenthen.github_issue.html.md#whenthen.github_issue.MAX_ISSUES_READ) | Open issues by the signed-in user read to find a job's issue. |

### Functions

| [`event_from_environment`](_autosummary/whenthen.github_issue.html.md#whenthen.github_issue.event_from_environment)(env)               | The event the report command was started for, read from `WHENTHEN_*`.     |
|--------------------------------------------------------------------------------------------|---------------------------------------------------------------------------|
| [`find_issue`](_autosummary/whenthen.github_issue.html.md#whenthen.github_issue.find_issue)(repo, mark, \*, gh)            | The open issue in `repo` whose body carries `mark`, with its comments.    |
| [`main`](_autosummary/whenthen.github_issue.html.md#whenthen.github_issue.main)([argv, env, gh])                     | The command: read the event from the environment, write it to GitHub.     |
| [`marker`](_autosummary/whenthen.github_issue.html.md#whenthen.github_issue.marker)(job, \*, installation)             | The hidden line that marks a job's issue.                                 |
| [`report`](_autosummary/whenthen.github_issue.html.md#whenthen.github_issue.report)(event, \*[, repo, if_public, ...]) | Bring GitHub in line with `event`; return one line saying what was done.  |
| [`run_gh`](_autosummary/whenthen.github_issue.html.md#whenthen.github_issue.run_gh)(\*args[, input])                   | Run `gh` and return `(exit status, stdout or the error text)`.            |
| [`streak_marker`](_autosummary/whenthen.github_issue.html.md#whenthen.github_issue.streak_marker)(since)                      | The hidden line that marks what was written about one streak of failures. |
| [`visibility`](_autosummary/whenthen.github_issue.html.md#whenthen.github_issue.visibility)(repo, \*, gh)                  | `PUBLIC`, `PRIVATE` or `INTERNAL`; `None` when GitHub did not say.        |

### Exceptions

| [`GhError`](_autosummary/whenthen.github_issue.html.md#whenthen.github_issue.GhError)   | `gh` could not do what was asked.   |
|------------------------------------------------------------|-------------------------------------|

### whenthen.github_issue.GH_TIMEOUT_S *= 20*

Seconds one `gh` call may take. A report makes five calls at most, which must
fit in the report’s own timeout (two minutes unless set otherwise).

### *exception* whenthen.github_issue.GhError

Bases: [`RuntimeError`](https://docs.python.org/3/builtins/exceptions.html#RuntimeError)

`gh` could not do what was asked.

### whenthen.github_issue.MAX_ISSUES_READ *= 300*

Open issues by the signed-in user read to find a job’s issue.

### whenthen.github_issue.event_from_environment(env)

The event the report command was started for, read from `WHENTHEN_*`.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.github_issue.find_issue(repo, mark, `*`, gh)

The open issue in `repo` whose body carries `mark`, with its comments.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.github_issue.main(argv=None, \*, env=None, gh=<function run_gh>)

The command: read the event from the environment, write it to GitHub.

* **Return type:**
  [`int`](https://docs.python.org/3/builtins/functions.html#int)

### whenthen.github_issue.marker(job, `*`, installation)

The hidden line that marks a job’s issue.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.github_issue.report(event, \*, repo=None, if_public=None, last_line='private', gh=<function run_gh>)

Bring GitHub in line with `event`; return one line saying what was done.

`event` has `event`, `job`, `status`, `streak`, `since`, `last_line`,
`when`, `owner_repo`, `installation` and `trial` (see
[`event_from_environment()`](_autosummary/whenthen.github_issue.html.md#whenthen.github_issue.event_from_environment)). With `trial` set, nothing is written: the line
says what would be.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.github_issue.run_gh(\*args, input=None)

Run `gh` and return `(exit status, stdout or the error text)`. The one outside contact.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`int`](https://docs.python.org/3/builtins/functions.html#int), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.github_issue.streak_marker(since)

The hidden line that marks what was written about one streak of failures.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.github_issue.visibility(repo, `*`, gh)

`PUBLIC`, `PRIVATE` or `INTERNAL`; `None` when GitHub did not say.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)


# _autosummary/whenthen.guards.html.md

# whenthen.guards

Guards: checks a job must pass before its task starts, failing closed.

A guard looks at the job and the environment the task would get, and returns the
reason the run must not start (or `None`). `fire()` records a refusal as a
failed run with that reason and starts nothing, so a refused run spends nothing.

The one guard today is `subscription_only`, for jobs that run an agent
(`claude -p`) unwatched. Claude Code uses an API-key route, when one is reachable,
before the subscription login, and each run is then billed per token. The guard
refuses to start while any such route exists, confirms the login with
`claude auth status --json` run under the job’s own environment, and hands the task
an allowlisted environment, so that a key variable invented tomorrow cannot slip
through. It is on by default for a job whose program is `claude`.

```pycon
>>> check_env({'HOME': '/h', 'ANTHROPIC_API_KEY': 'x', 'OPENAI_API_KEY': 'y'})
['ANTHROPIC_API_KEY is set']
>>> sorted(worker_env({'HOME': '/h', 'PATH': '/bin', 'FOO': '1', 'CLAUDE_CODE_OAUTH_TOKEN': 't'}))
['CLAUDE_CODE_OAUTH_TOKEN', 'HOME', 'PATH']
>>> auth_verdict({'authMethod': 'claude.ai', 'subscriptionType': 'max'}, {})
>>> auth_verdict({'authMethod': 'oauth_token'}, {})
'the login is a token (oauth_token) but CLAUDE_CODE_OAUTH_TOKEN is not set: it is not the subscription'
```

### Module Attributes

| [`ROUTE_VARS`](_autosummary/whenthen.guards.html.md#whenthen.guards.ROUTE_VARS)       | Environment variables that make Claude Code bill an API key or another provider.      |
|-------------------------------------------------------------------|---------------------------------------------------------------------------------------|
| [`ROUTE_PATTERN`](_autosummary/whenthen.guards.html.md#whenthen.guards.ROUTE_PATTERN)    | A variable named like one Claude Code reads to reach a provider, listed above or not. |
| [`ALLOWED_ENV`](_autosummary/whenthen.guards.html.md#whenthen.guards.ALLOWED_ENV)      | What a guarded task is allowed to see; everything else is dropped.                    |
| [`ALLOWED_PREFIXES`](_autosummary/whenthen.guards.html.md#whenthen.guards.ALLOWED_PREFIXES) | whenthen's own variables and the XDG folders.                                         |
| [`AGENT_PROGRAMS`](_autosummary/whenthen.guards.html.md#whenthen.guards.AGENT_PROGRAMS)   | any of its parts named so.                                                            |
| [`STATUS_TIMEOUT_S`](_autosummary/whenthen.guards.html.md#whenthen.guards.STATUS_TIMEOUT_S) | Seconds `claude auth status` may take.                                                |

### Functions

| [`auth_verdict`](_autosummary/whenthen.guards.html.md#whenthen.guards.auth_verdict)(status, env)                         | Why `claude auth status --json` does not show the subscription (`None`: it does).                          |
|----------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------|
| [`check_env`](_autosummary/whenthen.guards.html.md#whenthen.guards.check_env)(env)                                    | The route variables set in `env`, as reasons (empty when there are none).                                  |
| [`check_files`](_autosummary/whenthen.guards.html.md#whenthen.guards.check_files)(env, cwd, \*[, managed])              | Routes configured in Claude Code's own files: settings (user, managed, project) and the stored key.        |
| [`claude_status`](_autosummary/whenthen.guards.html.md#whenthen.guards.claude_status)(env, cwd, \*[, program])            | `claude auth status --json` run under `env`; `{}` when it cannot be read.                                  |
| [`is_agent`](_autosummary/whenthen.guards.html.md#whenthen.guards.is_agent)(task)                                    | Whether the command runs an agent: any part of it is named `claude` (`env claude -p`, `timeout 9 claude`). |
| [`is_route`](_autosummary/whenthen.guards.html.md#whenthen.guards.is_route)(name)                                    | Whether an environment variable name is an API-key (or other provider) route.                              |
| [`job_env`](_autosummary/whenthen.guards.html.md#whenthen.guards.job_env)(job, env)                                 | The environment the job's task gets: `env`, cut to the allowlist when the guard is on.                     |
| [`refusal`](_autosummary/whenthen.guards.html.md#whenthen.guards.refusal)(job, env, \*[, status])                   | The reason the job may not start, or `None` (also when the job has no such policy).                        |
| [`require_subscription`](_autosummary/whenthen.guards.html.md#whenthen.guards.require_subscription)(env, \*[, cwd, status, ...]) | Why this `env` may not run an agent on the subscription, or `None` when it may.                            |
| [`wants_subscription_only`](_autosummary/whenthen.guards.html.md#whenthen.guards.wants_subscription_only)(job)                      | The job's `subscription_only` policy: its own value, else on for an agent.                                 |
| [`worker_env`](_autosummary/whenthen.guards.html.md#whenthen.guards.worker_env)(env, \*[, extra])                      | `env` cut down to the allowlist: a variable not named there never reaches the task.                        |

### whenthen.guards.AGENT_PROGRAMS *= ('claude', 'claude-code')*

any of its parts named so.

* **Type:**
  The words that make a command an agent run, for the default

### whenthen.guards.ALLOWED_ENV *= ('HOME', 'USER', 'LOGNAME', 'SHELL', 'LANG', 'LC_ALL', 'TMPDIR', 'PATH', 'TERM', 'CLAUDE_CODE_OAUTH_TOKEN', 'CLAUDE_CONFIG_DIR', 'GH_TOKEN', 'GITHUB_TOKEN')*

What a guarded task is allowed to see; everything else is dropped.

### whenthen.guards.ALLOWED_PREFIXES *= ('WHENTHEN_', 'XDG_')*

whenthen’s own variables and the XDG folders.

* **Type:**
  Allowed by prefix

### whenthen.guards.ROUTE_PATTERN *= re.compile('^(ANTHROPIC_.\*(KEY|TOKEN|URL|BEARER|FOUNDRY).\*|CLAUDE_CODE_USE_.\*|AWS_BEARER_TOKEN_BEDROCK)$')*

A variable named like one Claude Code reads to reach a provider, listed above or not.
Other keys (an MCP server’s, another provider’s) are not routes: the allowlist drops them.

### whenthen.guards.ROUTE_VARS *= ('ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_BASE_URL', 'CLAUDE_CODE_USE_BEDROCK', 'CLAUDE_CODE_USE_VERTEX', 'CLAUDE_CODE_USE_FOUNDRY')*

Environment variables that make Claude Code bill an API key or another provider.

### whenthen.guards.STATUS_TIMEOUT_S *= 30*

Seconds `claude auth status` may take.

### whenthen.guards.auth_verdict(status, env)

Why `claude auth status --json` does not show the subscription (`None`: it does).

`ANTHROPIC_AUTH_TOKEN` and `CLAUDE_CODE_OAUTH_TOKEN` both report
`oauth_token`, so a token login counts only when the environment holds the
latter (the former is refused by [`check_env()`](_autosummary/whenthen.guards.html.md#whenthen.guards.check_env)).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.guards.check_env(env)

The route variables set in `env`, as reasons (empty when there are none).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.guards.check_files(env, cwd, `*`, managed=None)

Routes configured in Claude Code’s own files: settings (user, managed, project) and the stored key.

The folder is `CLAUDE_CONFIG_DIR` when the job sets it, else `~/.claude`; a
project is the job’s folder, which is `$HOME` when it has none (as `run_command`).
A file that is there but unreadable is a reason too: what it sets is unknown.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.guards.claude_status(env, cwd, `*`, program=None)

`claude auth status --json` run under `env`; `{}` when it cannot be read.

`program` is the `claude` to ask; by default the one on the job’s `PATH`. It is
never the job’s own program, which may be a script that does something else.

* **Return type:**
  [`Mapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Mapping)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.guards.is_agent(task)

Whether the command runs an agent: any part of it is named `claude` (`env claude -p`, `timeout 9 claude`).

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### whenthen.guards.is_route(name)

Whether an environment variable name is an API-key (or other provider) route.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### whenthen.guards.job_env(job, env)

The environment the job’s task gets: `env`, cut to the allowlist when the guard is on.

What the job was configured with on purpose (its `env` and `env_file`) is kept.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.guards.refusal(job, env, `*`, status=None)

The reason the job may not start, or `None` (also when the job has no such policy).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.guards.require_subscription(env, \*, cwd=None, status=<function claude_status>, managed=None)

Why this `env` may not run an agent on the subscription, or `None` when it may.

`status` (default: run `claude auth status --json`) is the seam for tests and
for another agent’s login check; `managed` the places managed settings live.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.guards.wants_subscription_only(job)

The job’s `subscription_only` policy: its own value, else on for an agent.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### whenthen.guards.worker_env(env, `*`, extra=())

`env` cut down to the allowlist: a variable not named there never reaches the task.

`extra` names variables the job was configured with on purpose; a route is never
kept, whoever asked.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]


# _autosummary/whenthen.ping.html.md

# whenthen.ping

A dead-man ping: the one thing that can report a clock that stopped.

Everything else whenthen says about a failure is said by the tick, so a tick that no
longer runs says nothing. The ping inverts that: after each tick, whenthen requests a
URL, and an outside monitor (any service that alerts when a request does not arrive in
time) notices the silence. Nothing about the jobs is sent: it is a plain `GET` with
no query and no body.

The URL is a secret of its own (a monitor’s URL is usually its only credential), so it
is kept in the installation’s settings file and shown only as `scheme://host/…`.
The request has a short timeout and never breaks a tick; its outcome is remembered in
`ping.json` in the data root and read by `whenthen status`.

```pycon
>>> masked('https://hc-ping.com/0a1b2c3d-secret')
'https://hc-ping.com/…'
```

### Module Attributes

| [`TIMEOUT_S`](_autosummary/whenthen.ping.html.md#whenthen.ping.TIMEOUT_S)   | Seconds the request may take; a monitor that is slow must not slow the tick.   |
|--------------------------------------------------------------|--------------------------------------------------------------------------------|
| [`Opener`](_autosummary/whenthen.ping.html.md#whenthen.ping.Opener)      | `(url, timeout_s) -> None`, raising on failure.                                |

### Functions

| [`check_url`](_autosummary/whenthen.ping.html.md#whenthen.ping.check_url)(url)                  | The URL when it is an http(s) address with a host; an error that says so otherwise.        |
|----------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------|
| [`last`](_autosummary/whenthen.ping.html.md#whenthen.ping.last)([root])                    | The outcome of the latest ping: `{"at", "ok", "error"}` (empty when none was sent).        |
| [`last_path`](_autosummary/whenthen.ping.html.md#whenthen.ping.last_path)([root])               | Where the latest ping's outcome is kept: `ping.json` in the data directory of `root`.      |
| [`masked`](_autosummary/whenthen.ping.html.md#whenthen.ping.masked)(url)                     | `scheme://host/…`: where the ping goes, without the part that is the credential.           |
| [`request`](_autosummary/whenthen.ping.html.md#whenthen.ping.request)(url, \*[, now, opener]) | Request `url` once; `{"at", "ok", "error"}`, never raising (the error text hides the URL). |
| [`send`](_autosummary/whenthen.ping.html.md#whenthen.ping.send)(\*[, root, now, opener])   | Request the ping URL if one is set; remember and return the outcome (`None`: none is set). |
| [`setting`](_autosummary/whenthen.ping.html.md#whenthen.ping.setting)([root])                 | The ping URL, or `None` when there is none.                                                |

### whenthen.ping.Opener

`(url, timeout_s) -> None`, raising on failure.

* **Type:**
  How the request is made (a seam for tests)

alias of [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`float`](https://docs.python.org/3/builtins/functions.html#float)], [`None`](https://docs.python.org/3/builtins/constants.html#None)]

### whenthen.ping.TIMEOUT_S *= 5.0*

Seconds the request may take; a monitor that is slow must not slow the tick.

### whenthen.ping.check_url(url)

The URL when it is an http(s) address with a host; an error that says so otherwise.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.ping.last(root=None)

The outcome of the latest ping: `{"at", "ok", "error"}` (empty when none was sent).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.ping.last_path(root=None)

Where the latest ping’s outcome is kept: `ping.json` in the data directory of `root`.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### whenthen.ping.masked(url)

`scheme://host/…`: where the ping goes, without the part that is the credential.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.ping.request(url, `*`, now=None, opener=None)

Request `url` once; `{"at", "ok", "error"}`, never raising (the error text hides the URL).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.ping.send(`*`, root=None, now=None, opener=None)

Request the ping URL if one is set; remember and return the outcome (`None`: none is set).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.ping.setting(root=None)

The ping URL, or `None` when there is none.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)


# _autosummary/whenthen.risk.html.md

# whenthen.risk

A risk floor: mark the commands that change things, so that no job is added unasked.

The skill tells an agent to show the person the exact command, and get a yes, before
scheduling anything that sends, publishes, spends, deploys or deletes. This is the part
of that rule code can enforce without the agent’s goodwill: a deterministic classifier
over the command’s argv. `whenthen add` refuses a marked job unless it is given
`--confirmed-by <who>`, and records who confirmed it and why it was marked. What is
recorded is what the caller said: it is a speed bump that makes the agent stop and ask,
not proof that a person did.

It is a **floor, not a verdict**: a command that is not marked is not thereby safe (a
program can do anything), and the skill’s rule still applies. Marked always: a stored
script, a `--call` (it runs a Python function), an agent run, inline code (`bash -c`,
`python -c`, `perl -e`), any shell given a file. A stronger reviewer (a model, say)
is *added* to the floor: `add(reviewer=...)` takes a function from a task to more
reasons, and cannot remove the built-in ones.

A person’s own rules live in `risk.json` in the data root:

```default
{"deny": ["terraform", "gh issue"], "allow": ["rsync", "git push"]}
```

An entry is a program (`rsync`) or a program and the words that follow it
(`gh issue`). `deny` marks, `allow` unmarks what the built-in rules mark *for that
program*, and `deny` wins. A file that is there but is not valid is an error, never
silently no rules.

```pycon
>>> classify({'argv': ['/usr/bin/rm', '-rf', 'x']})
['deletes files (rm)']
>>> classify({'argv': ['/usr/bin/env', '-u', 'HOME', 'git', '-C', 'x', 'push']})
['publishes or sends (git push)']
>>> classify({'argv': ['/usr/bin/python3', '-m', 'mypkg', 'sync']})
[]
```

### Module Attributes

| [`RULES_FILE`](_autosummary/whenthen.risk.html.md#whenthen.risk.RULES_FILE)   | The file in the data root that holds a person's own `allow` and `deny` rules.                                                         |
|---------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------|
| [`BUILTIN`](_autosummary/whenthen.risk.html.md#whenthen.risk.BUILTIN)      | why a command is marked, and for each program the phrases that earn it (words that follow the program; `()` means the program alone). |
| [`SHELLS`](_autosummary/whenthen.risk.html.md#whenthen.risk.SHELLS)       | marked when given a command line or a file.                                                                                           |
| [`INLINE`](_autosummary/whenthen.risk.html.md#whenthen.risk.INLINE)       | Interpreters, with the flags that give them code inline.                                                                              |
| [`WRAPPERS`](_autosummary/whenthen.risk.html.md#whenthen.risk.WRAPPERS)     | every part after them is looked at as a possible start of the wrapped command.                                                        |

### Functions

| [`classify`](_autosummary/whenthen.risk.html.md#whenthen.risk.classify)(task, \*[, rules_])       | Why this task needs a person's confirmation: a list of reasons, empty when it is unmarked.         |
|-------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------|
| [`review`](_autosummary/whenthen.risk.html.md#whenthen.risk.review)(task, \*[, root, reviewer]) | The reasons for `task`: the floor under the person's rules, plus `reviewer`'s.                     |
| [`rules`](_autosummary/whenthen.risk.html.md#whenthen.risk.rules)([root])                      | The person's `allow` and `deny` lists; empty when there is no file, an error when it is not valid. |

### Exceptions

| [`RiskError`](_autosummary/whenthen.risk.html.md#whenthen.risk.RiskError)   | The person's rules file cannot be read.   |
|--------------------------------------------------------------|-------------------------------------------|

### whenthen.risk.BUILTIN *: [dict](https://docs.python.org/3/builtins/stdtypes.html#dict)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [dict](https://docs.python.org/3/builtins/stdtypes.html#dict)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), ...]]]* *= {'deletes files': {'agent-trash': (), 'dd': (), 'git': ('clean',), 'mkfs': (), 'rm': (), 'rmdir': (), 'shred': (), 'trash': (), 'truncate': (), 'unlink': ()}, 'publishes or sends': {'aws': (), 'az': (), 'cargo': ('publish', 'yank'), 'docker': ('push',), 'fly': (), 'flyctl': (), 'gcloud': (), 'gh': ('issue close', 'issue comment', 'issue create', 'issue edit', 'issue delete', 'issue reopen', 'pr merge', 'pr create', 'pr comment', 'pr close', 'pr edit', 'pr review', 'release create', 'release delete', 'release edit', 'release upload', 'repo create', 'repo delete', 'repo edit', 'repo rename', 'repo archive', 'workflow run', 'gist create', 'gist delete', 'secret', 'variable', 'label create', 'label delete'), 'git': ('push',), 'hatch': ('publish',), 'kubectl': ('apply', 'delete', 'replace', 'patch', 'scale', 'rollout'), 'mail': (), 'msmtp': (), 'mutt': (), 'netlify': (), 'npm': ('publish', 'unpublish', 'deprecate'), 'pnpm': ('publish',), 'sendmail': (), 'stripe': (), 'terraform': ('apply', 'destroy'), 'tofu': ('apply', 'destroy'), 'twine': (), 'uv': ('publish',), 'vercel': (), 'yarn': ('publish',)}, 'runs commands elsewhere or as another user': {'doas': (), 'launchctl': (), 'nc': (), 'ncat': (), 'osascript': (), 'ssh': (), 'su': (), 'sudo': (), 'telnet': ()}}*

why a command is marked, and for each program the phrases that earn
it (words that follow the program; `()` means the program alone).

* **Type:**
  Built-in rules

### whenthen.risk.INLINE *: [dict](https://docs.python.org/3/builtins/stdtypes.html#dict)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), ...]]* *= {'bun': ('-e', '-p', '--eval', '--print'), 'deno': ('eval',), 'lua': ('-e', '-'), 'node': ('-e', '-p', '--eval', '--print', '-'), 'nu': ('-c',), 'osascript': ('-e',), 'perl': ('-e', '-E', '-'), 'php': ('-r',), 'pwsh': ('-c', '-command', '-encodedcommand'), 'pypy': ('-c', '-'), 'python': ('-c', '-'), 'python3': ('-c', '-'), 'rscript': ('-e',), 'ruby': ('-e', '-')}*

Interpreters, with the flags that give them code inline.

### whenthen.risk.RULES_FILE *= 'risk.json'*

The file in the data root that holds a person’s own `allow` and `deny` rules.

### *exception* whenthen.risk.RiskError

Bases: [`WhenthenError`](_autosummary/whenthen.errors.html.md#whenthen.errors.WhenthenError), [`ValueError`](https://docs.python.org/3/builtins/exceptions.html#ValueError)

The person’s rules file cannot be read.

### whenthen.risk.SHELLS *= ('sh', 'bash', 'zsh', 'dash', 'fish', 'ksh', 'csh', 'tcsh')*

marked when given a command line or a file.

* **Type:**
  Programs that run what they are given

### whenthen.risk.WRAPPERS *= ('env', 'nice', 'nohup', 'timeout', 'caffeinate', 'command', 'exec', 'time', 'xargs', 'flock', 'watch', 'setsid', 'stdbuf', 'ionice', 'sudo', 'doas', 'busybox', 'uv', 'uvx', 'npx', 'pipx', 'arch', 'chrt', 'unbuffer', 'script')*

every part after
them is looked at as a possible start of the wrapped command.

* **Type:**
  Programs that run another program given after their own options

### whenthen.risk.classify(task, `*`, rules_=None)

Why this task needs a person’s confirmation: a list of reasons, empty when it is unmarked.

Marked: a command, or one it wraps (`env`, `timeout`, `sudo`, `xargs`,
`find -exec`…), that deletes, publishes, sends, spends, runs code inline or runs
elsewhere; a stored script; a `--call`; an agent run. `rules_` is the person’s
`allow`/`deny` (see [`rules()`](_autosummary/whenthen.risk.html.md#whenthen.risk.rules)).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.risk.review(task, `*`, root=None, reviewer=None)

The reasons for `task`: the floor under the person’s rules, plus `reviewer`’s.

`reviewer` (a function from the task to more reasons: the seam for a stronger,
model-backed review) is added to the floor and cannot take any of it away.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.risk.rules(root=None)

The person’s `allow` and `deny` lists; empty when there is no file, an error when it is not valid.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]]


# _autosummary/whenthen.store.html.md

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

[`JsonFiles`](_autosummary/whenthen.store.html.md#whenthen.store.JsonFiles) is a `MutableMapping`, so any other mapping (a `dict` in a
test, a `dol` store over S3) can stand in for it: that is the `store` seam.

### Module Attributes

| [`DFLT_DATA_DIR`](_autosummary/whenthen.store.html.md#whenthen.store.DFLT_DATA_DIR)   | Where the records live when nothing says otherwise.   |
|------------------------------------------------------------------|-------------------------------------------------------|

### Functions

| [`check_name`](_autosummary/whenthen.store.html.md#whenthen.store.check_name)(name, \*[, what])                | `name` if it is a usable key (lowercase letters, digits, `.`, `_`, `-`).          |
|----------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------|
| [`clock_log_path`](_autosummary/whenthen.store.html.md#whenthen.store.clock_log_path)([root])                      | Where a crash of the tick, or of a run it started, is appended.                   |
| [`data_dir`](_autosummary/whenthen.store.html.md#whenthen.store.data_dir)([root])                            | The data root: `root`, else `$WHENTHEN_DATA_DIR`, else `~/.local/share/whenthen`. |
| [`file_lock`](_autosummary/whenthen.store.html.md#whenthen.store.file_lock)(path, \*[, wait])                 | Hold an exclusive lock on `path` for the block; yields `False` if it is taken.    |
| [`heartbeat_path`](_autosummary/whenthen.store.html.md#whenthen.store.heartbeat_path)([root])                      | Where the tick writes the time of its last run.                                   |
| [`lock_held`](_autosummary/whenthen.store.html.md#whenthen.store.lock_held)(path)                             | Whether someone holds the exclusive lock on `path`, without taking it.            |
| [`lock_path`](_autosummary/whenthen.store.html.md#whenthen.store.lock_path)(root, name)                       | The lock file called `name` (`tick`, or `job.<job name>`).                        |
| [`scripts_dir`](_autosummary/whenthen.store.html.md#whenthen.store.scripts_dir)([root])                         | Where stored scripts live.                                                        |
| [`write_atomic`](_autosummary/whenthen.store.html.md#whenthen.store.write_atomic)(path, text, \*[, mode, mtime]) | Replace `path` with `text` in one step, so a reader never sees half a file.       |

### Classes

| [`JsonFiles`](_autosummary/whenthen.store.html.md#whenthen.store.JsonFiles)(rootdir, \*[, keep_damaged])   | A folder of `<key>.json` files as a mapping from key to the decoded document.   |
|-------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------|

### Exceptions

| [`BadName`](_autosummary/whenthen.store.html.md#whenthen.store.BadName)   | A name that cannot be used as a job, intent or script name.   |
|------------------------------------------------------------|---------------------------------------------------------------|

### *exception* whenthen.store.BadName

Bases: [`WhenthenError`](_autosummary/whenthen.errors.html.md#whenthen.errors.WhenthenError), [`ValueError`](https://docs.python.org/3/builtins/exceptions.html#ValueError)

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
is a few microseconds (a run that finds the file taken waits a short while, [`whenthen.core.PROBE_GRACE_S`](_autosummary/whenthen.core.html.md#whenthen.core.PROBE_GRACE_S)).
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


# _autosummary/whenthen.tools.html.md

# whenthen.tools

The verbs: plain functions, JSON-ready values in and out. The lists every surface reads.

This module is the one description of what whenthen can do. [`verbs`](_autosummary/whenthen.tools.html.md#whenthen.tools.verbs) is what any
surface may expose (a command line, an MCP server, an HTTP service);
[`machine_verbs`](_autosummary/whenthen.tools.html.md#whenthen.tools.machine_verbs) is plumbing for the machine whenthen runs on and belongs on the
command line only. `python -m whenthen` is generated from both. Nothing here prints
or exits: a function returns a dict (or raises a
[`WhenthenError`](_autosummary/whenthen.errors.html.md#whenthen.errors.WhenthenError)), and the surface decides how to show it.

Two keyword arguments recur: `root` (the data directory; default
`$WHENTHEN_DATA_DIR` or `~/.local/share/whenthen`) and `clock` (what wakes the
tick: an object, or a name in [`whenthen.clocks.CLOCKS`](_autosummary/whenthen.clocks.html.md#whenthen.clocks.CLOCKS); default: the one installed). The
command line hides both, except `--clock` on the `clock` verb.

### Module Attributes

| [`CALL_CHECK_TIMEOUT_S`](_autosummary/whenthen.tools.html.md#whenthen.tools.CALL_CHECK_TIMEOUT_S)   | How long the add-time check of a `--call` target may take.                                                                                         |
|-------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------|
| [`OVERDUE_SECONDS`](_autosummary/whenthen.tools.html.md#whenthen.tools.OVERDUE_SECONDS)        | A job whose next occurrence is this many seconds in the past is called overdue.                                                                    |
| [`verbs`](_autosummary/whenthen.tools.html.md#whenthen.tools.verbs)                  | What whenthen does, as functions any surface may expose (a command line, an MCP server, an HTTP service): the single list they are generated from. |
| [`machine_verbs`](_autosummary/whenthen.tools.html.md#whenthen.tools.machine_verbs)          | these install or remove an OS entry, run arbitrary importable code, or write into a Claude home.                                                   |

### Functions

| [`add`](_autosummary/whenthen.tools.html.md#whenthen.tools.add)(name, \*[, command, intent, script, ...])      | Add a job: what to run, and when.                                                             |
|-----------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------|
| [`call`](_autosummary/whenthen.tools.html.md#whenthen.tools.call)(ref, \*[, kwargs, check])                     | Call a Python function (`package.module:function`) with JSON keyword arguments.               |
| [`check`](_autosummary/whenthen.tools.html.md#whenthen.tools.check)(name, \*[, root])                            | Ask a job's condition (`add --when`) once, and remember the answer.                           |
| [`clock`](_autosummary/whenthen.tools.html.md#whenthen.tools.clock)([action, pin, root, clock])                  | The clock that wakes whenthen each minute: `status`, `install` or `remove`.                   |
| [`emit`](_autosummary/whenthen.tools.html.md#whenthen.tools.emit)(type, \*[, id, source, subject, data, ...])   | Say that something happened.                                                                  |
| [`fire`](_autosummary/whenthen.tools.html.md#whenthen.tools.fire)(name, \*[, occurrence, scheduled_for, ...])   | Run a job for one occurrence.                                                                 |
| [`install_skills`](_autosummary/whenthen.tools.html.md#whenthen.tools.install_skills)(\*[, home, force, dry_run])         | Link the bundled skill and agent into Claude Code homes.                                      |
| [`intent_add`](_autosummary/whenthen.tools.html.md#whenthen.tools.intent_add)([key, command, phrase, ...])            | Add an intent to the vocabulary, from flags or from a JSON document.                          |
| [`intent_rm`](_autosummary/whenthen.tools.html.md#whenthen.tools.intent_rm)(key, \*[, root])                         | Remove an intent from the vocabulary.                                                         |
| [`intents`](_autosummary/whenthen.tools.html.md#whenthen.tools.intents)(\*[, discover, root])                      | The vocabulary: each intent's key, the phrases people use for it, its command and parameters. |
| [`log`](_autosummary/whenthen.tools.html.md#whenthen.tools.log)(name, \*[, occurrence, lines, root])           | The end of a run's log (the latest run, or the one with `occurrence`).                        |
| [`ls`](_autosummary/whenthen.tools.html.md#whenthen.tools.ls)(\*[, all, root])                                | The jobs: name, state, when, next fire, last run, command.                                    |
| [`on_failure`](_autosummary/whenthen.tools.html.md#whenthen.tools.on_failure)(\*[, command, streak, timeout, ...])    | Set, show or remove the command run when a job keeps failing, and when it works again.        |
| [`pause`](_autosummary/whenthen.tools.html.md#whenthen.tools.pause)(name, \*[, root])                            | Stop a job from firing until it is resumed.                                                   |
| [`ping`](_autosummary/whenthen.tools.html.md#whenthen.tools.ping)(\*[, url, off, test, root])                   | Set, show or remove the dead-man ping: a URL the tick requests after each run.                |
| [`report`](_autosummary/whenthen.tools.html.md#whenthen.tools.report)(name, \*[, event, root])                    | Send the report that is waiting for a job now.                                                |
| [`resume`](_autosummary/whenthen.tools.html.md#whenthen.tools.resume)(name, \*[, root])                           | Let a paused job fire again.                                                                  |
| [`rm`](_autosummary/whenthen.tools.html.md#whenthen.tools.rm)(name, \*[, root])                               | Remove a job from the schedule.                                                               |
| [`run`](_autosummary/whenthen.tools.html.md#whenthen.tools.run)(name, \*[, root])                              | Run a job now, once, exactly as the clock would, and return the run record.                   |
| [`runs`](_autosummary/whenthen.tools.html.md#whenthen.tools.runs)(name, \*[, limit, root])                      | A job's latest runs, newest first: status, exit code, times, the log's last line.             |
| [`script_put`](_autosummary/whenthen.tools.html.md#whenthen.tools.script_put)(name, \*[, text, from_, replace, root]) | Store a script under the data root so a job can point at it.                                  |
| [`show`](_autosummary/whenthen.tools.html.md#whenthen.tools.show)(name, \*[, root])                             | One job in full: its record, its echo line, its next fire times and its latest runs.          |
| [`status`](_autosummary/whenthen.tools.html.md#whenthen.tools.status)(\*[, exit_code, root, clock])               | Is everything running? The clock's heartbeat, and each job that is failing or overdue.        |
| [`tick`](_autosummary/whenthen.tools.html.md#whenthen.tools.tick)(\*[, root])                                   | Fire whatever is due.                                                                         |

### Classes

| [`Result`](_autosummary/whenthen.tools.html.md#whenthen.tools.Result)   | A verb's result that also says how a command line should exit (`exit_status`).   |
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
([`whenthen.risk`](_autosummary/whenthen.risk.html.md#module-whenthen.risk)): `add` refuses them unless `confirmed_by` names who saw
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


# _autosummary/whenthen.triggers.html.md

# whenthen.triggers

Triggers: the “when” of a job, as plain data, and the maths that says when it is due.

A trigger is a JSON-ready dict with a `kind`. Three kinds are about time:

- `{"kind": "at", "at": "2026-12-03T07:00:00+01:00"}`: once, at an instant.
- `{"kind": "every", "seconds": 1800, "anchor": "<instant>"}`: at `anchor` plus
  each multiple of `seconds`.
- `{"kind": "calendar", "times": ["07:00"], "weekdays": ["mon", ...] | None,
  "days": [1, 15] | None, "months": [1, ...] | None, "tz": "Europe/Paris" | None}`:
  at those wall-clock times on the days that match.

and one is not: `{"kind": "event", "event": "build.finished"}` (with `source` and
`subject` patterns when it is choosy), due when something outside sent such an event
([`whenthen.core.emit()`](_autosummary/whenthen.core.html.md#whenthen.core.emit)), and run too when something outside calls `fire`.

The last kind is a condition whenthen asks about itself: `{"kind": "check", "check":
<a command task>, "every_s": 300, "timeout_s": 30}`. It is
due once each time the answer turns from no to yes, never again while it stays yes.

Everything here is pure: no clock is read, no file is touched. A caller passes the
instants and the remembered state in. That is what lets [`whenthen.core.tick()`](_autosummary/whenthen.core.html.md#whenthen.core.tick)
derive “what is due” from the records alone. The tick asks one question of a
trigger, [`due()`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.due), and knows nothing about instants; each kind answers it through
its [`Kind`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.Kind) in [`KINDS`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.KINDS). A condition that is not a time is a new entry
there, with its own key and its own state.

The model never stores a cron string. A cron expression is accepted as input
([`parse_cron()`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.parse_cron)) and turned into the calendar form, because the calendar form
can be read back to a person in plain words and checked.

### Module Attributes

| [`MIN_EVERY_SECONDS`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.MIN_EVERY_SECONDS)    | The smallest interval an `every` trigger may have.                                   |
|-----------------------------------------------------------------------|--------------------------------------------------------------------------------------|
| [`MAX_CHECK_DAYS`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.MAX_CHECK_DAYS)       | a hundred years.                                                                     |
| [`DFLT_CHECK_EVERY_S`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.DFLT_CHECK_EVERY_S)   | How often a check is asked, and how long it may take, unless the job says otherwise. |
| [`LOOK_SLACK_S`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.LOOK_SLACK_S)         | ticks are a minute apart, give or take a few seconds.                                |
| [`ANSWERS`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.ANSWERS)              | A check's answer in words; `None` is "it could not say", which is not "no".          |
| [`MAX_DURATION_SECONDS`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.MAX_DURATION_SECONDS) | beyond it the arithmetic is a typo, not a plan.                                      |
| [`MAX_YEARS_AWAY`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.MAX_YEARS_AWAY)       | a typo in the year, not a plan.                                                      |
| [`KINDS`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.KINDS)                | kind -> how it is evaluated.                                                         |

### Functions

| [`build`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.build)(\*, now[, at, in_, every, cron, times, ...])   | One trigger from the flat fields a command line carries; exactly one form.                                                                                   |
|-------------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`calendar`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.calendar)(\*, times[, weekdays, days, months, ...])   | A calendar trigger from plain fields, validated.                                                                                                             |
| [`can_forecast`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.can_forecast)(trigger)                                | Whether the trigger's next fire time can be computed (false for an event or a check).                                                                        |
| [`check_settings`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.check_settings)(trigger)                              | Raise a [`TriggerError`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.TriggerError) unless a check's settings can be used as they are.                                     |
| [`describe`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.describe)(trigger)                                    | A trigger in plain words, for the line a person checks.                                                                                                      |
| [`due`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.due)(trigger, \*, state, since, now[, ...])           | The occurrence to fire now, or `None`.                                                                                                                       |
| [`events_waiting`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.events_waiting)(state)                                | The events in a job's state that no run was started for, oldest first, each `{"key", "at"}`.                                                                 |
| [`finished`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.finished)(trigger, \*, state, since[, now])           | Whether the trigger will never fire again.                                                                                                                   |
| [`first_unhandled`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.first_unhandled)(trigger, \*, state, since[, now])    | The first occurrence not yet handled; `None` if finished or not forecastable.                                                                                |
| [`format_duration`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.format_duration)(seconds)                             | Seconds as `2d 3h`, `9h 12m` or `45s`: the two largest units.                                                                                                |
| [`format_instant`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.format_instant)(when[, tz])                           | An instant as a person reads it: `Thu 3 Dec 2026 07:00 CET`.                                                                                                 |
| [`has_check`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.has_check)(trigger)                                   | [`is_polled()`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.is_polled), and no for a kind this version does not know, which a paused job or a waiting retry may be of. |
| [`instant`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.instant)(text)                                        | A stored instant back as an aware datetime (stored instants carry an offset).                                                                                |
| [`is_event_name`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.is_event_name)(text)                                  | Whether `text` can name an event (`EVENT_NAME_RULE`).                                                                                                        |
| [`is_polled`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.is_polled)(trigger)                                   | Whether the trigger is a condition the tick has to ask about.                                                                                                |
| [`key_of`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.key_of)(when)                                         | The occurrence key of a scheduled instant: UTC, to the second, safe in a file name.                                                                          |
| [`kind_of`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.kind_of)(trigger)                                     | The [`Kind`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.Kind) that evaluates `trigger`; an unknown kind is an error that names it.                               |
| [`listens_for`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.listens_for)(trigger, event)                          | Whether a job with `trigger` runs for `event` (its CloudEvents attributes).                                                                                  |
| [`local_zone_name`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.local_zone_name)()                                    | This machine's IANA zone name (`Europe/Paris`), or `None` if it cannot be told.                                                                              |
| [`look_due`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.look_due)(trigger, \*, state, now)                    | Whether it is time to ask the trigger's condition again (never, for one that has none).                                                                      |
| [`min_gap_seconds`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.min_gap_seconds)(trigger, \*, after[, look])          | The shortest time between two runs of the trigger, from its next `look` occurrences (`None`: fewer than two).                                                |
| [`needs_clock`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.needs_clock)(trigger)                                 | Whether the job depends on the tick (an event's job runs without one).                                                                                       |
| [`next_fire`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.next_fire)(trigger, after)                            | The first instant strictly after `after` at which `trigger` fires, if any.                                                                                   |
| [`parse_cron`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.parse_cron)(expression, \*[, tz])                     | A five-field cron expression as a calendar trigger (or an `every` hint refused).                                                                             |
| [`parse_duration`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.parse_duration)(text)                                 | A duration such as `90s`, `20m`, `3h`, `2d`, `1w` or `1h30m`.                                                                                                |
| [`parse_instant`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.parse_instant)(text, \*, now[, tz])                   | An instant from `2026-12-03T07:00` (no offset: read in `tz`) or `07:00`.                                                                                     |
| [`prev_fire`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.prev_fire)(trigger, now)                              | The latest instant at or before `now` at which `trigger` fires, if any.                                                                                      |
| [`read_instant`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.read_instant)(text)                                   | A stored instant, or `None` for anything that is not one.                                                                                                    |
| [`seen_after`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.seen_after)(state, answer, \*, now[, detail])         | What to remember once a check answered: the last answer, and when it last became true.                                                                       |
| [`seen_of`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.seen_of)(state)                                       | What the looks at a check left in the job's state, less what cannot be read.                                                                                 |
| [`skip_to`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.skip_to)(trigger, state, now)                         | The state that forgets every occurrence before `now`.                                                                                                        |
| [`upcoming`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.upcoming)(trigger, \*, after[, count])                | The next `count` instants `trigger` fires after `after` (fewer if it ends).                                                                                  |
| [`zone_of`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.zone_of)(tz)                                          | The `tzinfo` for an IANA name; `None` means this machine's own zone.                                                                                         |

### Classes

| [`Due`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.Due)(key, scheduled_for, coalesced, state)         | One occurrence that should fire now.                                              |
|----------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------|
| [`Kind`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.Kind)(due[, recurring, next_after, previous, ...]) | How one kind of trigger is evaluated: the seam for conditions that are not times. |

### Exceptions

| [`TriggerError`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.TriggerError)   | A trigger could not be read, or would never fire.   |
|-----------------------------------------------------------------|-----------------------------------------------------|

### whenthen.triggers.ANSWERS *= {False: 'no', None: 'unknown', True: 'yes'}*

A check’s answer in words; `None` is “it could not say”, which is not “no”.

### whenthen.triggers.DFLT_CHECK_EVERY_S *= 300*

How often a check is asked, and how long it may take, unless the job says otherwise.

### *class* whenthen.triggers.Due(key, scheduled_for, coalesced, state)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One occurrence that should fire now.

`key` identifies it (a run happens at most once per key); `scheduled_for` is
the instant it was meant for, when the kind has one; `coalesced` says earlier
occurrences were skipped in its favour; `state` is what the kind wants
remembered so that the same occurrence is not found again.

### whenthen.triggers.KINDS *: [dict](https://docs.python.org/3/builtins/stdtypes.html#dict)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [Kind](_autosummary/whenthen.triggers.html.md#whenthen.triggers.Kind)]* *= {'at': Kind(due=<function \_timed.<locals>.due>, recurring=False, next_after=<function \_at_next>, previous=<function \_at_prev>, cursor=<function \_timed.<locals>.cursor>, skip_to=<function \_timed.<locals>.skip_to>, look_due=None, queued=False), 'calendar': Kind(due=<function \_timed.<locals>.due>, recurring=True, next_after=<function \_calendar_next>, previous=<function \_calendar_prev>, cursor=<function \_timed.<locals>.cursor>, skip_to=<function \_timed.<locals>.skip_to>, look_due=None, queued=False), 'check': Kind(due=<function \_check_due>, recurring=False, next_after=None, previous=None, cursor=None, skip_to=<function \_forget_looks>, look_due=<function \_check_look_due>, queued=False), 'event': Kind(due=<function \_event_due>, recurring=False, next_after=None, previous=None, cursor=None, skip_to=<function \_forget_events>, look_due=None, queued=True), 'every': Kind(due=<function \_timed.<locals>.due>, recurring=True, next_after=<function \_every_next>, previous=<function \_every_prev>, cursor=<function \_timed.<locals>.cursor>, skip_to=<function \_timed.<locals>.skip_to>, look_due=None, queued=False)}*

kind -> how it is evaluated. A new kind of condition is an entry here, plus its
wording in [`describe()`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.describe) and its flags in [`build()`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.build). `event` is due when
something outside put an event in the job’s state ([`whenthen.core.emit()`](_autosummary/whenthen.core.html.md#whenthen.core.emit)); its job
also runs when something outside calls `fire` with a key of its own.

### *class* whenthen.triggers.Kind(due, recurring=True, next_after=None, previous=None, cursor=None, skip_to=<function \_keep_state>, look_due=None, queued=False)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

How one kind of trigger is evaluated: the seam for conditions that are not times.

`due(trigger, *, state, since, now)` is the only thing the tick asks of a kind:
is there an occurrence to fire now, under which key, and what must be remembered
so it is not found again. `state` is whatever this kind returned last time
(empty at first); `since` is when the job was made. The tick knows nothing
about instants: a kind that polls a condition returns its own key and state.

The rest is optional and only kinds that live on a timeline have it:
`next_after(trigger, instant)` and `previous(trigger, instant)` are pure
time maths, and `cursor(state, since)` is the instant up to which occurrences
are handled. A kind without `next_after` cannot be forecast: it is shown as
waiting, never as finished. `skip_to(trigger, state, now)` gives the state that
forgets everything before `now` (a paused job being resumed).

#### look_due *: [Optional](https://docs.python.org/3/library/typing.html#typing.Optional)[[Callable](https://docs.python.org/3/library/typing.html#typing.Callable)[[[Mapping](https://docs.python.org/3/library/typing.html#typing.Mapping)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [Any](https://docs.python.org/3/library/typing.html#typing.Any)], [Mapping](https://docs.python.org/3/library/typing.html#typing.Mapping)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [Any](https://docs.python.org/3/library/typing.html#typing.Any)], [datetime](https://docs.python.org/3/library/datetime.html#datetime.datetime)], [bool](https://docs.python.org/3/builtins/functions.html#bool)]]* *= None*

`(trigger, state, now)`, whether it is
time to ask again. The tick then starts a look, which records what `due` reads.

* **Type:**
  For a condition somebody must ask about

#### queued *: [bool](https://docs.python.org/3/builtins/functions.html#bool)* *= False*

Whether its occurrences are put in the job’s state from outside, one by one. Each
is run: a later one never replaces one whose run has not come up.

#### recurring *: [bool](https://docs.python.org/3/builtins/functions.html#bool)* *= True*

Whether another occurrence follows by itself. When false (a one-off, an event),
an occurrence that could not run because the job was busy is not used up.

### whenthen.triggers.LOOK_SLACK_S *= 10*

ticks are a minute apart, give or take a few seconds.

* **Type:**
  A look may start this much early

### whenthen.triggers.MAX_CHECK_DAYS *= 36500*

a hundred years.

* **Type:**
  The longest a check’s interval or time limit can be, in days

### whenthen.triggers.MAX_DURATION_SECONDS *= 316224000*

beyond it the arithmetic is a typo, not a plan.

* **Type:**
  The longest duration accepted (ten years)

### whenthen.triggers.MAX_YEARS_AWAY *= 100*

a typo in the year, not a plan.

* **Type:**
  A one-off further away than this is refused

### whenthen.triggers.MIN_EVERY_SECONDS *= 60*

The smallest interval an `every` trigger may have. The clock ticks once a minute,
so anything shorter could not be honoured.

### *exception* whenthen.triggers.TriggerError

Bases: [`WhenthenError`](_autosummary/whenthen.errors.html.md#whenthen.errors.WhenthenError), [`ValueError`](https://docs.python.org/3/builtins/exceptions.html#ValueError)

A trigger could not be read, or would never fire.

### whenthen.triggers.build(`*`, now, at=None, in_=None, every=None, cron=None, times=None, weekdays=None, days=None, months=None, tz=None, on_event=None, event_source=None, event_subject=None, nth=None, every_weeks=None, every_days=None, except_days=None, anchor=None, check=None, check_every=None, check_timeout=None)

One trigger from the flat fields a command line carries; exactly one form.

`at` or `in_` make a one-off, `every` an interval, `cron` or `times`
(with `weekdays`, `days`, `months`) a calendar rule, `on_event` a job
that runs only when something outside says so (`event_source` and `event_subject`
narrow whose event, and about what, with `*`). `check` (a command task) makes one
that runs when the command’s answer becomes true, asked every `check_every`.

```pycon
>>> now = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
>>> build(now=now, in_='10h')
{'kind': 'at', 'at': '2026-12-02T20:00:00+00:00'}
>>> build(now=now, every='30m')
{'kind': 'every', 'seconds': 1800, 'anchor': '2026-12-02T10:30:00+00:00'}
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.triggers.calendar(`*`, times, weekdays=None, days=None, months=None, tz=None, nth=None, every_weeks=None, every_days=None, except_days=None, anchor=None)

A calendar trigger from plain fields, validated.

`days` may include `last`, the last day of the month. `nth` (1 to 5, or
`last`) with `weekdays` picks which of them in the month: `weekdays='fri',
nth='last'` is the last Friday. `every_weeks` with `weekdays` keeps every Nth
week, and `every_days` every Nth day, counting from `anchor` (default: today
in `tz`). `except_days` skips `MM-DD` or `YYYY-MM-DD` days.

```pycon
>>> calendar(times='07:00', weekdays='mon-fri')
{'kind': 'calendar', 'times': ['07:00'], 'weekdays': ['mon', 'tue', 'wed', 'thu', 'fri'], 'days': None, 'months': None, 'tz': None}
>>> describe(calendar(times='09:00', weekdays='fri', every_weeks=2, anchor='2026-12-07', tz='UTC'))
'at 09:00 on fri, every 2nd week counting from the week of 2026-12-07 (UTC)'
>>> describe(calendar(times='09:00', weekdays='mon', nth='1', tz='UTC'))
'at 09:00 on mon, the 1st of the month (UTC)'
>>> describe(calendar(times='23:00', days='last', except_days='12-31', tz='UTC'))
'at 23:00 on the last day of the month, except 12-31 (UTC)'
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.triggers.can_forecast(trigger)

Whether the trigger’s next fire time can be computed (false for an event or a check).

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### whenthen.triggers.check_settings(trigger)

Raise a [`TriggerError`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.TriggerError) unless a check’s settings can be used as they are.

The tick, the listing and the look all come through here, so a job that is listed as
one that will not run is one that does not.

```pycon
>>> check_settings({'kind': 'check', 'check': {'argv': ['true']}, 'every_s': 300, 'timeout_s': None})
Traceback (most recent call last):
...
whenthen.triggers.TriggerError: the check's timeout_s is not a time between 0 and 36500 days: None
```

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.triggers.describe(trigger)

A trigger in plain words, for the line a person checks.

```pycon
>>> describe(calendar(times='07:00', weekdays='mon-fri', tz='Europe/Paris'))
'at 07:00 on mon, tue, wed, thu, fri (Europe/Paris)'
>>> describe({'kind': 'every', 'seconds': 5400, 'anchor': '2026-12-02T10:00:00+00:00'})
'every 1h 30m'
>>> describe({'kind': 'check', 'every_s': 300})
'when its check becomes true (asked every 5m)'
```

A check’s command is left out on purpose: these words go into failure reports,
which promise not to hold a command line.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.triggers.due(trigger, `*`, state, since, now, all_missed=False, until=None)

The occurrence to fire now, or `None`. What the tick calls, whatever the kind.

For a kind on a timeline, occurrences missed since the last one handled (the
machine was asleep) are coalesced: only the latest is returned, marked so. With
`all_missed`, the earliest unhandled one is returned instead, and the next call
returns the one after it. With `until` (an ISO instant), “the latest” is the latest
at or before it.

```pycon
>>> t = {'kind': 'every', 'seconds': 3600, 'anchor': '2026-12-02T10:00:00+00:00'}
>>> at = lambda h, m=0: datetime(2026, 12, 2, h, m, tzinfo=timezone.utc)
>>> due(t, state={}, since=at(9), now=at(9, 30)) is None
True
>>> found = due(t, state={}, since=at(9), now=at(14, 5))
>>> found.key, found.coalesced, found.state
('20261202T140000Z', True, {'last_occurrence': '2026-12-02T14:00:00+00:00'})
>>> due(t, state=found.state, since=at(9), now=at(14, 6)) is None
True
>>> due({'kind': 'event', 'event': 'build-finished'}, state={}, since=at(9), now=at(14)) is None
True
```

* **Return type:**
  [`Due`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.Due) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.triggers.events_waiting(state)

The events in a job’s state that no run was started for, oldest first, each
`{"key", "at"}`. What cannot be read is left out.

```pycon
>>> at = '2026-12-02T10:00:00+00:00'
>>> two = [{'key': 'a', 'at': at}, {'key': 'b', 'at': at}]
>>> [e['key'] for e in events_waiting({'events': two, 'handled': 'a'})]
['b']
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]]

### whenthen.triggers.finished(trigger, `*`, state, since, now=None)

Whether the trigger will never fire again. A trigger that cannot be forecast never finishes.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### whenthen.triggers.first_unhandled(trigger, `*`, state, since, now=None)

The first occurrence not yet handled; `None` if finished or not forecastable.

It can be in the past: an occurrence that came due while the machine slept.
Pass `now` to disregard a remembered instant that lies in the future.

* **Return type:**
  [`datetime`](https://docs.python.org/3/library/datetime.html#datetime.datetime) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.triggers.format_duration(seconds)

Seconds as `2d 3h`, `9h 12m` or `45s`: the two largest units.

```pycon
>>> format_duration(33120), format_duration(45), format_duration(90000)
('9h 12m', '45s', '1d 1h')
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.triggers.format_instant(when, tz=None)

An instant as a person reads it: `Thu 3 Dec 2026 07:00 CET`.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.triggers.has_check(trigger)

[`is_polled()`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.is_polled), and no for a kind this version does not know, which a paused job
or a waiting retry may be of.

```pycon
>>> has_check({'kind': 'check'}), has_check({'kind': 'from-the-future'})
(True, False)
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### whenthen.triggers.instant(text)

A stored instant back as an aware datetime (stored instants carry an offset).

* **Return type:**
  [`datetime`](https://docs.python.org/3/library/datetime.html#datetime.datetime)

### whenthen.triggers.is_event_name(text)

Whether `text` can name an event (`EVENT_NAME_RULE`).

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### whenthen.triggers.is_polled(trigger)

Whether the trigger is a condition the tick has to ask about.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### whenthen.triggers.key_of(when)

The occurrence key of a scheduled instant: UTC, to the second, safe in a file name.

```pycon
>>> key_of(datetime(2026, 12, 3, 7, 0, tzinfo=timezone(timedelta(hours=1))))
'20261203T060000Z'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.triggers.kind_of(trigger)

The [`Kind`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.Kind) that evaluates `trigger`; an unknown kind is an error that names it.

* **Return type:**
  [`Kind`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.Kind)

### whenthen.triggers.listens_for(trigger, event)

Whether a job with `trigger` runs for `event` (its CloudEvents attributes).

The type is matched exactly; the source and the subject, when the trigger names them,
as patterns with `*`.

```pycon
>>> t = {'kind': 'event', 'event': 'build.finished', 'source': 'ci/*'}
>>> listens_for(t, {'type': 'build.finished', 'source': 'ci/main'})
True
>>> listens_for(t, {'type': 'build.finished'})
False
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### whenthen.triggers.local_zone_name()

This machine’s IANA zone name (`Europe/Paris`), or `None` if it cannot be told.

Read from `$TZ` when it names a zone, else from where `/etc/localtime` points.
A job stores this name when it is added, so the process that later evaluates the
rule (started by cron, with another environment) reads the clock the same way.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.triggers.look_due(trigger, `*`, state, now)

Whether it is time to ask the trigger’s condition again (never, for one that has none).

```pycon
>>> t = {'kind': 'check', 'every_s': 300}
>>> at = lambda m: datetime(2026, 12, 2, 10, m, tzinfo=timezone.utc)
>>> asked = {'look_at': at(0).isoformat()}
>>> [look_due(t, state=s, now=at(m)) for s, m in (({}, 0), (asked, 4), (asked, 5))]
[True, False, True]
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### whenthen.triggers.min_gap_seconds(trigger, `*`, after, look=60)

The shortest time between two runs of the trigger, from its next `look` occurrences (`None`: fewer than two).

```pycon
>>> t = {'kind': 'every', 'seconds': 3600, 'anchor': '2026-12-02T10:00:00+00:00'}
>>> min_gap_seconds(t, after=datetime(2026, 12, 2, 10, 30, tzinfo=timezone.utc))
3600.0
```

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.triggers.needs_clock(trigger)

Whether the job depends on the tick (an event’s job runs without one).

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### whenthen.triggers.next_fire(trigger, after)

The first instant strictly after `after` at which `trigger` fires, if any.

`None` also for a trigger that cannot be forecast; ask [`can_forecast()`](_autosummary/whenthen.triggers.html.md#whenthen.triggers.can_forecast).

```pycon
>>> t = {'kind': 'every', 'seconds': 3600, 'anchor': '2026-12-02T10:00:00+00:00'}
>>> next_fire(t, datetime(2026, 12, 2, 10, 30, tzinfo=timezone.utc)).isoformat()
'2026-12-02T11:00:00+00:00'
```

* **Return type:**
  [`datetime`](https://docs.python.org/3/library/datetime.html#datetime.datetime) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.triggers.parse_cron(expression, `*`, tz=None)

A five-field cron expression as a calendar trigger (or an `every` hint refused).

Minute, hour, day of month, month, day of week; lists, ranges, steps and names.
Sunday is `0` or `7`. The result is the calendar form, never the string.

```pycon
>>> parse_cron('0 6 * * 1-6')['weekdays']
['mon', 'tue', 'wed', 'thu', 'fri', 'sat']
>>> parse_cron('*/30 8-9 * * *')['times']
['08:00', '08:30', '09:00', '09:30']
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.triggers.parse_duration(text)

A duration such as `90s`, `20m`, `3h`, `2d`, `1w` or `1h30m`.

```pycon
>>> parse_duration('1h30m')
datetime.timedelta(seconds=5400)
>>> parse_duration('10h').total_seconds()
36000.0
```

* **Return type:**
  [`timedelta`](https://docs.python.org/3/library/datetime.html#datetime.timedelta)

### whenthen.triggers.parse_instant(text, `*`, now, tz=None)

An instant from `2026-12-03T07:00` (no offset: read in `tz`) or `07:00`.

`HH:MM` alone means the next time the clock shows it: today, or tomorrow when
it has already passed. A date with no time is refused: a task needs a time.

```pycon
>>> now = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
>>> parse_instant('07:00', now=now, tz='UTC').isoformat()
'2026-12-03T07:00:00+00:00'
>>> parse_instant('2026-12-02T18:30', now=now, tz='UTC').isoformat()
'2026-12-02T18:30:00+00:00'
```

* **Return type:**
  [`datetime`](https://docs.python.org/3/library/datetime.html#datetime.datetime)

### whenthen.triggers.prev_fire(trigger, now)

The latest instant at or before `now` at which `trigger` fires, if any.

* **Return type:**
  [`datetime`](https://docs.python.org/3/library/datetime.html#datetime.datetime) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.triggers.read_instant(text)

A stored instant, or `None` for anything that is not one.

* **Return type:**
  [`datetime`](https://docs.python.org/3/library/datetime.html#datetime.datetime) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.triggers.seen_after(state, answer, `*`, now, detail='')

What to remember once a check answered: the last answer, and when it last became true.

Only a no followed by a yes is a change. The first answer is where the job starts
from, and an unknown one (`None`) is counted and leaves the last answer standing.

```pycon
>>> now = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
>>> first = seen_after({}, True, now=now)
>>> first["answer"], first["became_true"]
(True, None)
>>> no = seen_after({"seen": first}, False, now=now)
>>> unsure = seen_after({"seen": no}, None, now=now, detail="exit status 2")
>>> unsure["answer"], unsure["unknown"]["times"]
(False, 1)
>>> seen_after({"seen": unsure}, True, now=now)["became_true"]
'2026-12-02T10:00:00+00:00'
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.triggers.seen_of(state)

What the looks at a check left in the job’s state, less what cannot be read.

```pycon
>>> seen_of({'seen': {'answer': 'maybe', 'at': 'x', 'became_true': 7, 'unknown': [1]}})
{}
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.triggers.skip_to(trigger, state, now)

The state that forgets every occurrence before `now`.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.triggers.upcoming(trigger, `*`, after, count=3)

The next `count` instants `trigger` fires after `after` (fewer if it ends).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`datetime`](https://docs.python.org/3/library/datetime.html#datetime.datetime)]

### whenthen.triggers.zone_of(tz)

The `tzinfo` for an IANA name; `None` means this machine’s own zone.

* **Return type:**
  [`tzinfo`](https://docs.python.org/3/library/datetime.html#datetime.tzinfo) | [`None`](https://docs.python.org/3/builtins/constants.html#None)


# _autosummary/whenthen.vocabulary.html.md

# whenthen.vocabulary

The vocabulary: names for tasks that come back, each one a command template.

“Update correspondences” should not be re-derived into a command every time someone
says it. An intent records the mapping once: a key, the phrases people use for it,
and an argv template. The model matches what was said to a key; this module turns
the key and its parameters into the exact command.

An intent is a JSON document in the `intents` store:

```default
{"key": "update-correspondences",
 "phrases": ["update correspondences", "sync my channels"],
 "argv": ["{python}", "-m", "correspond", "sync", "{source?}"],
 "description": "Update the local copies of the subscribed sources.",
 "contributed_by": "correspond"}
```

Template rules, deliberately few: an argv element may contain `{name}`, filled
from the parameters given; an element that is exactly `{name?}` is dropped when
that parameter is absent; `{python}` is the interpreter running whenthen. A missing
required parameter is an error that names it.

Parameters are strings unless the intent declares them: `"params": {"days":
{"type": "int", "default": 7}}` (types `str`, `int`, `float`, `bool`) makes a
wrong value an error when the job is added, not at 3 a.m., and a default makes a
required parameter optional.

Any package can contribute an intent without whenthen importing it: it hands a
JSON document to `whenthen intent-add --from <file>`. Nothing is discovered by
import, so a tool in another language, or in another environment, can contribute.
A package can also *offer* its entries: it names a JSON file (a document, or a list of
them) in the entry-point group `whenthen.intents`, as a path inside its
distribution, written as the entry-point syntax `package.folder:file.json`:

```default
[project.entry-points."whenthen.intents"]
correspond = "correspond.data:intents.json"
```

`whenthen intents --discover` lists what the installed packages offer and whether
each entry is new, the same as the stored one, or differs; the file is read, never the
package imported. An entry joins the vocabulary only when a person adds it
(`whenthen intent-add --discovered KEY`).

### Module Attributes

| [`ENTRY_POINT_GROUP`](_autosummary/whenthen.vocabulary.html.md#whenthen.vocabulary.ENTRY_POINT_GROUP)   | The entry-point group in which a package offers a JSON file of intents.   |
|----------------------------------------------------------------------|---------------------------------------------------------------------------|
| [`PARAM_TYPES`](_autosummary/whenthen.vocabulary.html.md#whenthen.vocabulary.PARAM_TYPES)         | The types a parameter may declare, each the function that reads its text. |

### Functions

| [`discover`](_autosummary/whenthen.vocabulary.html.md#whenthen.vocabulary.discover)(\*[, root, group])                | What installed packages offer: each entry, with whether it is new, the same, or differs.   |
|---------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------|
| [`expand`](_autosummary/whenthen.vocabulary.html.md#whenthen.vocabulary.expand)(intent[, params])                   | The exact argv for `intent` with `params` filled in.                                       |
| [`get_intent`](_autosummary/whenthen.vocabulary.html.md#whenthen.vocabulary.get_intent)(key, \*[, root])                | The intent stored under `key`; an error naming the keys that exist otherwise.              |
| [`intents_store`](_autosummary/whenthen.vocabulary.html.md#whenthen.vocabulary.intents_store)([root])                      | Intents by key.                                                                            |
| [`make_intent`](_autosummary/whenthen.vocabulary.html.md#whenthen.vocabulary.make_intent)(key, \*, argv[, phrases, ...]) | A checked intent record.                                                                   |
| [`parameters`](_autosummary/whenthen.vocabulary.html.md#whenthen.vocabulary.parameters)(argv[, declared])               | The parameters an argv template takes, each with whether it is required.                   |

### Exceptions

| [`IntentError`](_autosummary/whenthen.vocabulary.html.md#whenthen.vocabulary.IntentError)   | An intent could not be read, stored or expanded.   |
|----------------------------------------------------------------|----------------------------------------------------|

### whenthen.vocabulary.ENTRY_POINT_GROUP *= 'whenthen.intents'*

The entry-point group in which a package offers a JSON file of intents.

### *exception* whenthen.vocabulary.IntentError

Bases: [`WhenthenError`](_autosummary/whenthen.errors.html.md#whenthen.errors.WhenthenError), [`ValueError`](https://docs.python.org/3/builtins/exceptions.html#ValueError)

An intent could not be read, stored or expanded.

### whenthen.vocabulary.PARAM_TYPES *: [dict](https://docs.python.org/3/builtins/stdtypes.html#dict)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [Callable](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[str](https://docs.python.org/3/builtins/stdtypes.html#str)], [Any](https://docs.python.org/3/library/typing.html#typing.Any)]]* *= {'bool': <function \_bool>, 'float': <function \_float>, 'int': <class 'int'>, 'str': <class 'str'>}*

The types a parameter may declare, each the function that reads its text.

### whenthen.vocabulary.discover(`*`, root=None, group='whenthen.intents')

What installed packages offer: each entry, with whether it is new, the same, or differs.

Reads the JSON file each entry point names (`package.folder:file.json`, inside the distribution) and
imports nothing. A file that cannot be read is reported as an `error` row, not
raised, so one broken package does not hide the others. Nothing is stored.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]]

### whenthen.vocabulary.expand(intent, params=None)

The exact argv for `intent` with `params` filled in.

```pycon
>>> it = make_intent('sync', argv=['{python}', '-m', 'correspond', 'sync', '{source?}'])
>>> expand(it, {'source': 'github:o/r'})[1:]
['-m', 'correspond', 'sync', 'github:o/r']
>>> expand(it)[1:]
['-m', 'correspond', 'sync']
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.vocabulary.get_intent(key, `*`, root=None)

The intent stored under `key`; an error naming the keys that exist otherwise.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.vocabulary.intents_store(root=None)

Intents by key.

* **Return type:**
  [`MutableMapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.MutableMapping)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.vocabulary.make_intent(key, `*`, argv, phrases=None, description='', cwd=None, contributed_by=None, params=None)

A checked intent record. `params` declares types and defaults (see the module’s docstring).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.vocabulary.parameters(argv, declared=None)

The parameters an argv template takes, each with whether it is required.

```pycon
>>> parameters(['{python}', '-m', 'correspond', 'sync', '{source?}'])
{'source': False}
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`bool`](https://docs.python.org/3/builtins/functions.html#bool)]


# ai-agents.html.md

# For AI agents

`whenthen` ships artifacts for coding agents alongside its code. This page lists
them, says where each lives in the repository, and points at the
machine-readable copies of this documentation.

## Skills

Skills are folders holding a `SKILL.md` (the [Agent Skills](https://agentskills.io) format): a description that tells an agent when to use it and a body with the procedure. Install one into your agent with `gh skill` (any host: `--agent claude-code`, `copilot`, `cursor`, `codex`, `gemini`), or use the copy bundled in the wheel.

### `whenthen`

Schedule a command to run later or on a recurring schedule with the `whenthen` command, so that it survives this session, a reboot and a sleeping laptop; and look after what is scheduled. Use when the owner says “do this in 10 hours”, “run X tomorrow at 7”, “every morning”, “every 30 minutes”, “every weekday at 6”, “on the 1st of the month”, “set up automatic updates”, “run the sync automatically”, “update correspondences every night”, “schedule this”, “make this recurring”, “add a cron job”, “what is scheduled”, “is my job still running”, “why didn’t X run”, “pause / stop / remove that job”. Turns the owner’s English into one exact command and one exact time rule, checks both before anything is stored, and reads the result back in one line. Not for a reminder to the owner (a push at a time: a reminder tool such as the openloops-remind skill, where installed), not for “tell me when this command finishes” (a notification, not a schedule), not for a wait or a poll inside this session that may die with it (/loop, ScheduleWakeup, CronCreate), and not for work on a GitHub repository that needs no local file (a cloud scheduled task).

```bash
gh skill install addaix/whenthen whenthen --agent claude-code
```

Source: [`whenthen/data/skills/whenthen`](https://github.com/addaix/whenthen/tree/HEAD/whenthen/data/skills/whenthen) (bundled with the pip package).

The bundled skills are also on disk after `pip install whenthen`, under the package’s `data/skills/` directory; link them into an agent without network access with `skill link-skills <that directory>`.

## Subagents

Subagents are Markdown files with a frontmatter (`name`, `description`, `tools`) and a system prompt as the body. Copy one into your project’s `.claude/agents/` (or your agent host’s equivalent) to delegate the task it describes.

### `whenthen-keeper`

Sets up and looks after scheduled jobs with the `whenthen` command, in a fresh context: turns the owner’s request into checked jobs (one-off, recurring), writes and stores the script when a task is more than one command, audits what is scheduled, and finds out why a job did not run or keeps failing. Returns a short JSON report with each job’s echo line, never raw logs. Invoke on “schedule this and that”, “set up automatic updates for X”, “write a script for this and run it every night”, “audit my scheduled jobs”, “why didn’t the nightly job run”, “is everything scheduled still working”, or when the calling session dispatches rather than works. The brief must quote the owner’s words and name the session he spoke to. It adds only harmless jobs within what the quote asks, and returns anything that changes things elsewhere, or runs an agent, as a proposal for the owner’s yes.

Source: [`whenthen/data/agents/whenthen-keeper.md`](https://github.com/addaix/whenthen/tree/HEAD/whenthen/data/agents/whenthen-keeper.md); tools: `Bash, Read, Grep, Glob, Write`.

## Machine-readable documentation

This site publishes the same documentation in forms that fit an agent’s context window:

- [`llms.txt`](https://addaix.github.io/whenthen/llms.txt): an index of every page with a one-line description ([llms.txt](https://llmstxt.org) format)
- [`whenthen.md`](https://addaix.github.io/whenthen/whenthen.md): the whole documentation as one Markdown file
- `<page>.html.md`: a rendered Markdown twin of every page, advertised from each page’s `<head>` with `<link rel="alternate" type="text/markdown">`
- [`objects.inv`](https://addaix.github.io/whenthen/objects.inv): the Sphinx inventory: a symbol-to-URL index (`sphobjinv convert plain objects.inv -`)


# about-this-build.html.md

# About this build

This documentation was built on **2026-12-26 04:12 UTC** from commit 08a76d1 on branch main, for **whenthen 0.0.87** (from pyproject.toml).

#### NOTE
Nothing suggests a mismatch: the tree was clean at the commit above, and the documented version is the one on PyPI.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 08a76d1618e091882397b758f79f1940ceaa0a9e |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/whenthen       |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/whenthen                                                               |
| Run          | 51894788683                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 08a76d1618e091882397b758f79f1940ceaa0a9e (in the history of the built commit) |

## Tools

|          |         |
|----------|---------|
| epythet  | 0.2.32  |
| Sphinx   | 9.1.1   |
| docutils | 0.22.4  |
| Python   | 3.12.16 |

## Configuration as resolved

|               |                                         |
|---------------|-----------------------------------------|
| theme         | auto (Sphinx theme sphinxawesome_theme) |
| accent        | #006c35                                 |
| api_generator | autosummary                             |
| ignore        | tests/, scrap/, examples/               |
| agent_outputs | true                                    |
| aggregates    | md                                      |
| ai_artifacts  | true                                    |

## Package on PyPI

Latest release: 0.0.87, the same as the documented version.

## Reproduce

```bash
git clone https://github.com/addaix/whenthen && cd whenthen
git checkout 08a76d1618e091882397b758f79f1940ceaa0a9e
pip install "epythet==0.2.32"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).


