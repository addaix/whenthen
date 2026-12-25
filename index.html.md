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
