# whenthen.alerts

Telling someone when a job keeps failing, and when it works again.

`whenthen status` says what is failing, to whoever asks. This module is for when
nobody asks: one command, set once for the installation (`whenthen on-failure`),
is run

- once when a job has failed `streak` runs in a row (event `failing`),
- once when a job reported as failing has a run that ends ok (`recovered`),
- once when a job reported as failing is removed (`removed`).

whenthen knows nothing about where the report goes. The command is any program: a
push tool, a mail command, a script; [`whenthen.github_issue`](whenthen.github_issue.html.md#module-whenthen.github_issue) is one that ships
with the package. It is told what happened through its environment
([`REPORT_ENV`](#whenthen.alerts.REPORT_ENV)).

How it works. After each run (and before the next one, which catches a run that was
killed), [`watch()`](#whenthen.alerts.watch) reads the job’s latest run records and, when the job has
crossed into failing or out of it, writes an **alert** record under `alerts/`. The
tick delivers what is pending ([`claim_due()`](#whenthen.alerts.claim_due), then `whenthen report <job>` in a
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

| [`DFLT_STREAK`](#whenthen.alerts.DFLT_STREAK)           | Failed runs in a row before a job is reported, unless the job or the setting says otherwise.   |
|------------------------------------------------------------------------|------------------------------------------------------------------------------------------------|
| [`DFLT_REPORT_TIMEOUT_S`](#whenthen.alerts.DFLT_REPORT_TIMEOUT_S) | The report command is stopped after this many seconds unless the setting gives a timeout.      |
| [`MAX_REPORT_TRIES`](#whenthen.alerts.MAX_REPORT_TRIES)      | A report whose command failed is tried again at most this many times in all.                   |
| [`REPORT_RETRY_SECONDS`](#whenthen.alerts.REPORT_RETRY_SECONDS)  | Seconds between two tries of the same report.                                                  |
| [`RETRY_MARGIN_SECONDS`](#whenthen.alerts.RETRY_MARGIN_SECONDS)  | A report is tried again no sooner than this many seconds after its command's timeout.          |
| [`LOCK_WAIT_S`](#whenthen.alerts.LOCK_WAIT_S)           | Seconds a watch or a delivery waits for a job's alert lock before giving up.                   |
| [`REPORT_ENV`](#whenthen.alerts.REPORT_ENV)            | What the report command finds in its environment, besides the setting's own.                   |

### Functions

| [`alerts_store`](#whenthen.alerts.alerts_store)([root])                            | Per job, the report that is pending or the failure that is still open.                                        |
|--------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------|
| [`claim_due`](#whenthen.alerts.claim_due)(\*[, root, now])                      | The jobs whose report should be sent now; each is claimed, so two ticks send it once.                         |
| [`deliver`](#whenthen.alerts.deliver)(name, \*[, root, alert, run])           | Run the report command for job `name`'s alert and record how it went.                                         |
| [`deliver_due`](#whenthen.alerts.deliver_due)(\*[, root, now, spawn])             | Start the reports that are due; return the jobs they are for.                                                 |
| [`health`](#whenthen.alerts.health)(records, \*[, since, enough])            | What a job's runs (newest first) say: `streak`, `since`, `recovered`.                                         |
| [`installation_id`](#whenthen.alerts.installation_id)([root])                         | A random id for this installation, made the first time it is asked for.                                       |
| [`installation_path`](#whenthen.alerts.installation_path)([root])                       | The file that holds this installation's random id.                                                            |
| [`make_alert`](#whenthen.alerts.make_alert)(event, job, found, now)              | The record of one thing to report about `job`: what happened, and what the report needs.                      |
| [`mark_removed`](#whenthen.alerts.mark_removed)(\*[, root, now])                   | Turn the open alert of a job that no longer exists into a `removed` report.                                   |
| [`on_failure_setting`](#whenthen.alerts.on_failure_setting)([root])                      | The `on_failure` section: `{"task", "streak", "timeout_s"}`, or `None` when unset.                            |
| [`read_settings`](#whenthen.alerts.read_settings)([root])                           | The installation's settings (`{}` when there are none, or the file cannot be read).                           |
| [`report_environment`](#whenthen.alerts.report_environment)(alert, task, \*[, root])     | The environment the report command runs with, for one alert.                                                  |
| [`report_log_path`](#whenthen.alerts.report_log_path)(name[, root])                   | Where the output of the latest report command for one job is kept.                                            |
| [`retry_seconds`](#whenthen.alerts.retry_seconds)(setting)                          | Seconds between two tries of a report: never sooner than its command can still be running.                    |
| [`set_on_failure`](#whenthen.alerts.set_on_failure)(task, \*[, review, streak, ...]) | Store the report command (a command task), or remove it with `task=None`.                                     |
| [`set_section`](#whenthen.alerts.set_section)(name, value, \*[, root])            | Store (or, with `None`, remove) one named section of the settings file.                                       |
| [`settings_path`](#whenthen.alerts.settings_path)([root])                           | The installation's settings file.                                                                             |
| [`spawn_report`](#whenthen.alerts.spawn_report)(name, \*[, root])                  | Start `whenthen report <name>` detached, so the tick does not wait for it.                                    |
| [`threshold`](#whenthen.alerts.threshold)(job, setting)                         | Failed runs in a row before `job` is reported; `0` means never.                                               |
| [`undelivered`](#whenthen.alerts.undelivered)([root])                             | Alerts whose report did not get through: what `status` shows as a problem.                                    |
| [`watch`](#whenthen.alerts.watch)(name, \*[, root, now, setting])           | Raise or clear the alert of job `name` if its latest runs call for it.                                        |
| [`watch_all`](#whenthen.alerts.watch_all)(\*[, root, now])                      | [`watch()`](#whenthen.alerts.watch) every job: for when the report command is first set. |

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
came back) at least [`retry_seconds()`](#whenthen.alerts.retry_seconds) ago, up to [`MAX_REPORT_TRIES`](#whenthen.alerts.MAX_REPORT_TRIES)
tries. Never raises.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.alerts.deliver(name, `*`, root=None, alert=None, run=None)

Run the report command for job `name`’s alert and record how it went.

`alert` sends that alert instead of the stored one and records nothing (a trial
by hand). `run(task, env, log_path, timeout_s)` runs the command
([`whenthen.core.run_command()`](whenthen.core.html.md#whenthen.core.run_command) by default). Whatever goes wrong while the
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

[`watch()`](#whenthen.alerts.watch) every job: for when the report command is first set.

A job that will never run again (a one-off that has run) is left out: its old
failure could be reported, but nothing would ever close the report.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]]
