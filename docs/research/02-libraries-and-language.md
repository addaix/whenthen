# Scheduling libraries and the Python-versus-Rust question

Date: 2026-12-02. Facts were read from PyPI, crates.io and GitHub APIs on this date [2]-[40]. "Hard deps" means unconditional, non-extra entries in `requires_dist`, counted by script; it is a first-level count, not a transitive one.

## Summary and recommendation

- Build the v1 in pure Python with **zero third-party runtime dependencies**: `plistlib`, `subprocess`, `shlex`, `datetime`, `zoneinfo`, `argparse` and `json` cover writing a launchd plist, a systemd unit and timer, and a crontab line, and shelling out to `crontab`, `launchctl`, `systemctl` and `at`.
- The one piece worth not writing yourself is **cron-expression maths** (next fire time, validation). Put it behind a seam (`next_fire=`) whose default is a small in-package five-field matcher, with **`cronsim`** (BSD-3, zero deps, pure Python, released 2026-11-23, written for a monitoring service [20]) as the first optional extra. `croniter` is usable; it changed owner, shows a gap of about 15 months between two releases, and its 7.0 release of 2026-11-09 changes what some valid expressions mean [4][11][12].
- Do not depend on in-process schedulers (APScheduler, schedule, huey, Celery), nor on workflow engines. They need a resident process, which is the thing this package exists to avoid. Treat them as backends behind the same job record, not as dependencies. Study `just`, Taskfile, `poethepoet` and Kubernetes CronJob for vocabulary.
- Python, not Rust, for v1. The work is I/O and subprocess; measured interpreter start on this machine is roughly 60-80 ms with site-packages and 10-20 ms with `-S`, against under 10 ms for a Rust binary (my measurement, section 3). That gap matters only if an agent calls the CLI hundreds of times per minute, which it will not.
- What would flip it: a requirement to run on machines with no Python (containers, routers, fresh servers), or a measured per-call budget under about 20 ms. Then add a Rust CLI that reads the same job-record JSON, rather than porting the Python.
- Export and borrow field names from Kubernetes CronJob (`schedule`, `timeZone`, `concurrencyPolicy`, `startingDeadlineSeconds`, `suspend`) and systemd calendar events; offer RFC 5545 RRULE as an optional import/export, not as the core format.
- Missed from the brief: a dead-man's-switch (healthchecks.io style ping per run) is the right answer to "a job silently stopped", and the biggest hidden risks are the cron environment (minimal `PATH`), laptop sleep and missed runs, and DST.

## 1. Candidates

In-house findings on natural-language time parsing (dateparser, parsedatetime, recurrent, dateutil, its 20-phrase test) are in [1] section E and are not repeated here. Its conclusion that no library returns a recurrence, and that an LLM extracts the trigger which a deterministic parser then checks, applies unchanged.

### a. crontab editing and cron-expression maths

| Project | Licence | Latest (PyPI) | Weight | Health | Verdict |
|---|---|---|---|---|---|
| python-crontab [3] | LGPL-3.0 | 3.4.0, 2026-08-29 | pure, 0 hard deps | Hosted on GitLab [3]; not checked further | Study; avoid as a dependency (LGPL) |
| croniter [4][11][12] | MIT | 7.0.0, 2026-11-09 | pure, 1 dep (dateutil) | Moved to the Pallets community organisation [11]; 27 open issues; 7.0 silently changes the meaning of some expressions (e.g. `59/15`) [12] | Optional behind the seam, version-pinned |
| cronsim [5][20] | BSD-3-Clause | 2.9, 2026-11-23 | pure, 0 deps | 1 open issue; maintained by the healthchecks.io author [20] | Optional extra; first choice |
| cron-converter [6] | licence not shown in PyPI metadata (not verified) | 2.0.3, 2026-11-24 | pure, 1 dep | not checked | Avoid; no advantage over cronsim |
| cron-descriptor [7] | MIT | 2.3.8, 2026-12-01 | pure, 2 deps (babel, typing_extensions) | 2 open issues [21] | Optional extra, only for "cron to English" in listings |
| crontab (parse only) [8] | LGPL-2.1 | 1.0.5, 2025-07-09 | pure, 0 deps | not checked | Avoid |

Croniter history: the original repository is gone from the API under its old owner; the project now lives under `pallets-eco` [11]. PyPI shows 6.0.0 on 2024-12-17, then six releases between 2026-03-14 and 2026-07-10 and 7.0.0 on 2026-11-09 [4]. The changelog says 7.0 is a major release because several bug fixes change what valid expressions mean, and that two of the changes are silent [12]. I did not independently verify the reported earlier period of abandonment; the release list shows a gap of about 15 months between 6.0.0 and 6.1.0 [4].

### b. systemd and launchd helpers

| Project | Licence | Latest | Weight | Verdict |
|---|---|---|---|---|
| pystemd [9][22] | LGPL-2.1+ | 0.16.0, 2026-12-02 | 2 hard deps (lxml, psutil), needs libsystemd bindings, Linux only | Avoid; `systemctl` through `subprocess` is enough |
| systemd-python [10] | LGPL-2.1+ | 235, 2023-02-11 | C extension, Linux only | Avoid |
| python-launchd wrappers | none found | none verified | none | Avoid; `plistlib` (stdlib) writes the plist and `launchctl bootstrap`/`bootout` loads it [23][24] |
| `plistlib`, `subprocess`, `shlex`, `zoneinfo` (stdlib) | PSF | in Python | zero | Depend (they are the implementation) [25] |
| whenever (Ruby) [26] | MIT | pushed 2026-10-21 | Ruby DSL that writes a crontab | Study: closest "one DSL to cron" tool, cron only |

I searched GitHub for a tool that takes one spec and writes cron, systemd and launchd in any language; four queries returned no relevant repository (not exhaustive, since the GitHub search is weak). So this gap looks real, but absence of evidence is not proof [27].

### c. In-process schedulers (need a resident process)

| Project | Licence | Latest | Hard deps | Note | Verdict |
|---|---|---|---|---|---|
| APScheduler 3.x [13][28] | MIT | 3.11.3, 2026-06-28 | 1 (tzlocal) | 4.0 alpha series ran 2022-2025 (4.0.0a6 on 2025-04-27) and is not a stable release [13] | Optional backend ("run me in-process"), not a dependency |
| schedule [14] | MIT | 1.2.2, 2024-05-25 | 0 | 200 open issues, no release for 18 months [29] | Study only |
| rocketry [15] | MIT | 2.5.1, 2022-12-01 | 3 (incl. pydantic) | Last push 2023-11 [30] | Avoid |
| huey [16] | MIT-style (not verified) | 3.5.4, 2026-11-01 | 0 | Needs a worker and a broker | Optional backend |
| rq-scheduler [17] | MIT | 0.14.0, 2024-10-29 | 4 | Needs Redis | Avoid |
| Celery beat [18] | BSD-3 | 5.7.0, 2026-11-05 | 9 | Needs a broker | Avoid |
| Dramatiq + periodiq [19][31] | LGPL-3.0 (periodiq) | 2.2.1; 0.14.0 | 0; 2 | Needs a broker | Avoid |

### d. Task runners (vocabulary: name, command, working directory, environment)

`just` (CC0, [32]), Taskfile / go-task (MIT, [33]), Makefile, npm scripts, `invoke` (BSD-2, 0 deps, [34]), `doit` (MIT, 0 deps, [35]), `poethepoet` (MIT, 1 dep, [36]) all share one record shape: a name, a command or list of commands, an optional working directory and environment, optional dependencies between tasks. Verdict for all: study. A job record `{name, command, cwd, env}` should be shaped so that a `just` recipe or a `poe` task can be the command; do not depend on any. Taskfile and `just` are single static binaries (Go and Rust), which is relevant to section 3.

### e. Workflow and durable-execution engines (the heavy end of the seam)

| Project | Licence | Hard deps of the Python client | Verdict |
|---|---|---|---|
| Prefect [37] | Apache-2.0 | 57 | Backend behind the seam, never a dependency |
| Dagster [38] | Apache-2.0 | 25 | Same |
| Airflow [39] | Apache-2.0 | 2 meta-packages pinning a large tree | Same |
| Temporal (schedules) [40] | MIT | 4, native wheels | Same; a Schedule has a spec, an action and overlap and catch-up policies, close to the CronJob fields below |
| Hatchet, Inngest, Trigger.dev, Windmill, Kestra, Rundeck, Cronicle, dkron | mixed: MIT, Apache-2.0, LGPL-3.0 (dkron), non-SPDX or source-available for Windmill, Inngest and Cronicle in the GitHub metadata | licences read from GitHub metadata only, none verified against the licence files | Backend or study; all are servers |
| healthchecks.io [41] | BSD-3 | server | Dead-man's switch: each run pings a URL, and absence of a ping within period plus grace raises an alert. Offer it as a hook (`on_success`/`on_failure` URL) |

All of these are active (pushes on 2026-11-23 to 2026-12-02 for those I checked on GitHub) and none is a light dependency. All need a server or a heavy client.

### f. Rust

| Crate | Licence | Latest | Verdict |
|---|---|---|---|
| `cron` [42] | MIT/Apache-2.0 | 0.17.0, 2026-06-18; 33 M downloads | Depend (in a Rust variant) for cron maths |
| `croner` [43] | MIT | 5.0.1, 2026-11-25 | Alternative; supports extensions such as `L` and `#` (per its README, not tested) |
| `saffron` [44] | non-standard | 0.1.0, 2021-02-01 | Avoid; stale |
| `tokio-cron-scheduler` [45] | MIT/Apache-2.0 | 0.15.1, 2025-10-28 | In-process; not needed |
| `clokwerk` [46] | Apache-2.0 | 0.4.0, 2022-11-23 | Stale |
| `job_scheduler` [47] | MIT/Apache-2.0 | 1.2.1, 2020-04-01 | Stale |
| `zbus` [48] / `systemd` [49] | MIT / LGPL-2.1+ with exception | 6.6.0 / 0.11.1 | zbus talks D-Bus to systemd without `systemctl`; unnecessary for v1 |
| `plist` [50] / `launchctl` [51] | MIT / MIT | 1.10.5 / 0.3.2 (14 k downloads) | `plist` is solid; `launchctl` is small and little used |

I found no Rust CLI that manages OS timers from a spec (the GitHub queries returned nothing; not exhaustive).

## 2. What is a hard dependency in v1

None. The reasons, from the standard library up:

- **Writing job definitions.** `plistlib.dumps` produces a launchd plist [25]; a systemd `.service` and `.timer` and a crontab line are string templates; `shlex.quote` and `shlex.join` handle command escaping.
- **Acting on them.** `subprocess.run([...], check=True)` for `crontab -l`/`crontab -`, `launchctl bootstrap gui/<uid>`, `systemctl --user enable --now`, `at`. A dry-run mode is returning the definition text unwritten.
- **Time.** `datetime` plus `zoneinfo` handle zone-aware one-off times; one-off jobs map to `at`, `systemd-run --on-calendar`, or a launchd `StartCalendarInterval` plus a self-removing job.
- **Next-fire maths** is the only real algorithm (day-of-month plus day-of-week "or" semantics, ranges, steps, DST). Make it a seam: `next_fire: Callable[[str, datetime], datetime]`, default a small in-package implementation covering five-field cron, with extras `[cronsim]` (preferred: zero deps, one purpose) and `[croniter]`. The default must be tested against both.
- **Cron to English** (`cron-descriptor`) is cosmetic and pulls babel; make it an optional renderer. An agent can read the expression itself.
- **Natural language** is a front-end concern, per [1]: let the agent produce the structured trigger, and keep `dateparser` as an optional validator extra, not a dependency (its import alone took about 190 ms here, section 3).

## 3. Python, Rust, or both

Evidence gathered. I could not retrieve published, citable startup-time benchmarks in this pass (not verified). The figures below are my own, measured on 2026-12-02 on the machine that produced this report (macOS, Python 3.12.12, `time -p`, five runs, resolution 10 ms), so treat them as estimates of order of magnitude:

| Command | Measured |
|---|---|
| `python3 -c pass` | 60-80 ms (3 runs); the `site` import alone reported 57 ms, inflated by many editable-install `.pth` files on this machine |
| `python3 -S -c pass` (no site) | 10-20 ms |
| Import of stdlib set (`argparse json subprocess plistlib zoneinfo datetime shlex`) | not separately timed beyond a sub-millisecond `shlex`; small |
| `import click` / `import typer` | about 15 ms / 40 ms |
| `import dateparser` | about 190 ms |
| `rg --version` (a Rust binary) | under 10 ms (rounds to 0.00-0.01 s) |

The case for Python:

- The work is I/O and subprocess; the Rust speed advantage is not the bottleneck. A cost of 60-100 ms per call is invisible next to `launchctl` and `systemctl` themselves.
- The surrounding ecosystem, the keyword-argument seams, the agent surface (Python functions plus an MCP/CLI facade), the skills and PyPI publishing are all Python. A seam default is "the strongest implementation needing no new dependency"; in Python that is a stdlib function.
- Cron maths is small and well covered by `cronsim` (pure Python, one purpose) and by differential tests against it.
- One language means one test suite and one release path.

The case for Rust:

- Startup: under 10 ms against tens of milliseconds, a real advantage only if a loop calls the CLI very often (for example a status check from a prompt or a hook on every tool call).
- A static binary installs on machines with no Python environment (a server, a container, a freshly provisioned box), and does not break when a Python environment is upgraded or a `.pth` file is slow. `just` and `go-task` are examples of single-binary runners [32][33]; none of the tools I found that write OS timers is in Rust.
- Cron-expression correctness: the `cron` and `croner` crates are mature and fast [42][43], but correctness of the maths is a property of testing, not of the language; the same property-test corpus can verify either.
- Rust is the right tool where a hot path is measured; here there is none.

Cost of both: two build and release paths (maturin wheels and a cargo binary), two implementations of the cron matcher to keep identical, and the job-record schema duplicated. For a package whose time is in `systemctl`, this cost buys little.

Recommendation: Python only for v1, with the job record as plain JSON (a stable schema, section 4) so that a Rust binary can be added later as a second reader and writer of the same files, not as a port of the package. A clean option that adds no cost now is to keep the registry as a directory of JSON files that any process can read.

What would have to be true for this to flip:

1. A requirement to run on hosts without Python, or to ship as an installable single binary with no environment.
2. A measured per-invocation budget below about 20 ms in a hot loop (measure the stdlib-only import path with `-X importtime` first; lazy imports usually remove most of the cost).
3. The Python start cost proving unacceptable even with `-S`-style trimming, or a need to embed the matcher in a non-Python product.
4. A second consumer in another language that needs the cron maths and the record format.

## 4. Interop standards to borrow or export to

- **Kubernetes CronJob** [52]: fields `schedule` (cron), `timeZone` (IANA name), `concurrencyPolicy` (`Allow`, `Forbid`, `Replace`), `startingDeadlineSeconds` (how late a missed start may still run), `suspend`, plus `successfulJobsHistoryLimit` and `failedJobsHistoryLimit`. This is the best ready-made field vocabulary for a recurring job record and is widely known to agents. Its semantics for missed runs (a deadline after which the run is skipped) answer the laptop-sleep problem directly.
- **systemd calendar events** [53]: `OnCalendar=` (`Mon..Fri *-*-* 09:00:00 Europe/Paris`), `Persistent=true` (catch up after downtime), `RandomizedDelaySec=`, `OnBootSec=`, `OnUnitActiveSec=` (monotonic timers). `Persistent` and `RandomizedDelaySec` are worth mirroring as `catch_up` and `jitter`. Cron has no catch-up; launchd coalesces missed `StartCalendarInterval` runs after sleep [24].
- **iCalendar RRULE (RFC 5545)** [54]: `FREQ`, `INTERVAL`, `BYDAY`, `BYHOUR`, `UNTIL`, `COUNT`, `DTSTART`. Richer than cron (for example "second Tuesday", "every 3 weeks", an end date). `dateutil.rrule` implements it [1]. Offer as an optional input form that compiles to the native timer, and to a cron expression where it fits; say plainly when it does not fit (cron cannot express "every 3 weeks").
- **JSCalendar (RFC 8984)** [55]: a JSON representation of events and recurrence rules (`recurrenceRules`, `timeZone`, `start`). Relevant as a JSON-native sibling of RRULE; not needed for v1.
- **CloudEvents** [56]: a field vocabulary for an event (`id`, `source`, `type`, `time`, `subject`, `data`). Useful for the **run record** (a run is an event with an id, a source job and a time), and makes the run log exportable to event systems. OpenTelemetry (spans, `service.name`, exit status attributes) is relevant only if runs are traced; I did not verify a standard attribute set for batch jobs, so I do not recommend adopting it in v1.

## 5. Terminology, and what was not asked

Terms: job (a named command plus trigger), trigger or schedule, **one-shot** (at a time) versus **recurring**, cron expression, **calendar event** (systemd), **timer unit** and **service unit** (systemd), **launch agent** versus **launch daemon** (launchd; user versus system domain), `StartCalendarInterval` and `StartInterval`, **overlap** or **concurrency policy**, **catch-up** or **misfire** (APScheduler uses "misfire grace time"), **jitter**, **dead-man's switch** or heartbeat, **idempotency**, run record or run history.

Not asked but important:

- **Environment.** Cron runs with a minimal `PATH` and no login shell; launchd and systemd user units too. Record absolute paths and an explicit `env` in the definition. This is the most common cause of "works in my shell, fails scheduled".
- **Sleep and missed runs.** A laptop asleep at the fire time: cron skips, systemd `Persistent=true` catches up, launchd coalesces. The record needs a `catch_up` policy and a `startingDeadlineSeconds` equivalent.
- **Security.** An agent writes definitions that execute commands. Name an allowlist of working directories and a way to list and remove everything the package created; tag every entry with a marker (a comment in crontab, a label prefix in launchd, a unit-name prefix in systemd) so the registry and the OS agree, and so that reconciling drift is possible.
- **Reconciliation.** The registry and the OS can diverge (someone edits crontab). A `list` that diffs registry against OS state, and an idempotent `apply`, are the real design problem, not the writing.
- **DST and time zones.** Store an IANA zone with every job; cron itself has no zone (it uses the system's), so a zone other than local needs a wrapper or a systemd `OnCalendar` with a zone suffix.
- **Windows** (Task Scheduler) was not in scope; leave a backend seam.
- **Output and logs.** Redirect stdout and stderr to a per-run file; the run record needs the exit code, start and end times, and a log path.

## REFERENCES

[1] [Intelligent reminders: research report, section E (in-house)](https://github.com/thorwhalen/equerry/blob/main/docs/research/intelligent-reminders.md)
[2] [PyPI JSON API (queried 2026-12-02 for all PyPI figures)](https://pypi.org/pypi/croniter/json)
[3] [python-crontab on PyPI](https://pypi.org/project/python-crontab/)
[4] [croniter on PyPI, release history](https://pypi.org/project/croniter/)
[5] [cronsim on PyPI](https://pypi.org/project/cronsim/)
[6] [cron-converter on PyPI](https://pypi.org/project/cron-converter/)
[7] [cron-descriptor on PyPI](https://pypi.org/project/cron-descriptor/)
[8] [crontab on PyPI](https://pypi.org/project/crontab/)
[9] [pystemd on PyPI](https://pypi.org/project/pystemd/)
[10] [systemd-python on PyPI](https://pypi.org/project/systemd-python/)
[11] [pallets-eco/croniter repository](https://github.com/pallets-eco/croniter)
[12] [croniter CHANGELOG (7.0.0 upgrade notes)](https://github.com/pallets-eco/croniter/blob/master/CHANGELOG.rst)
[13] [APScheduler on PyPI](https://pypi.org/project/APScheduler/)
[14] [schedule on PyPI](https://pypi.org/project/schedule/)
[15] [rocketry on PyPI](https://pypi.org/project/rocketry/)
[16] [huey on PyPI](https://pypi.org/project/huey/)
[17] [rq-scheduler on PyPI](https://pypi.org/project/rq-scheduler/)
[18] [Celery on PyPI](https://pypi.org/project/celery/)
[19] [Dramatiq on PyPI](https://pypi.org/project/dramatiq/)
[20] [cronsim repository](https://github.com/cuu508/cronsim)
[21] [cron-descriptor repository](https://github.com/Salamek/cron-descriptor)
[22] [pystemd repository](https://github.com/facebookincubator/pystemd)
[23] [launchctl man page, bootstrap and bootout](https://ss64.com/mac/launchctl.html)
[24] [Apple, Creating Launch Daemons and Agents (launchd, StartCalendarInterval)](https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPSystemStartup/Chapters/CreatingLaunchdJobs.html)
[25] [Python docs, plistlib](https://docs.python.org/3/library/plistlib.html)
[26] [whenever repository](https://github.com/javan/whenever)
[27] [GitHub repository search API (queries run 2026-12-02, no relevant results)](https://docs.github.com/en/rest/search/search#search-repositories)
[28] [APScheduler repository](https://github.com/agronholm/apscheduler)
[29] [schedule repository](https://github.com/dbader/schedule)
[30] [rocketry repository](https://github.com/Miksus/rocketry)
[31] [periodiq on PyPI](https://pypi.org/project/periodiq/)
[32] [just repository](https://github.com/casey/just)
[33] [go-task repository](https://github.com/go-task/task)
[34] [invoke on PyPI](https://pypi.org/project/invoke/)
[35] [doit on PyPI](https://pypi.org/project/doit/)
[36] [poethepoet on PyPI](https://pypi.org/project/poethepoet/)
[37] [Prefect on PyPI](https://pypi.org/project/prefect/)
[38] [Dagster on PyPI](https://pypi.org/project/dagster/)
[39] [apache-airflow on PyPI](https://pypi.org/project/apache-airflow/)
[40] [Temporal, Schedules documentation](https://docs.temporal.io/schedule)
[41] [healthchecks repository (healthchecks.io)](https://github.com/healthchecks/healthchecks)
[42] [crates.io: cron](https://crates.io/crates/cron)
[43] [crates.io: croner](https://crates.io/crates/croner)
[44] [crates.io: saffron](https://crates.io/crates/saffron)
[45] [crates.io: tokio-cron-scheduler](https://crates.io/crates/tokio-cron-scheduler)
[46] [crates.io: clokwerk](https://crates.io/crates/clokwerk)
[47] [crates.io: job_scheduler](https://crates.io/crates/job_scheduler)
[48] [crates.io: zbus](https://crates.io/crates/zbus)
[49] [crates.io: systemd](https://crates.io/crates/systemd)
[50] [crates.io: plist](https://crates.io/crates/plist)
[51] [crates.io: launchctl](https://crates.io/crates/launchctl)
[52] [Kubernetes, CronJob](https://kubernetes.io/docs/concepts/workloads/controllers/cron-jobs/)
[53] [systemd.time(7) calendar events and systemd.timer(5)](https://www.freedesktop.org/software/systemd/man/latest/systemd.time.html)
[54] [RFC 5545, iCalendar](https://www.rfc-editor.org/rfc/rfc5545)
[55] [RFC 8984, JSCalendar](https://www.rfc-editor.org/rfc/rfc8984)
[56] [CloudEvents specification](https://cloudevents.io/)
