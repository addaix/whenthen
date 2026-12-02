# OS-level scheduler backends and their semantics, for a thin scheduling façade

Date: 2026-12-02. Method: primary man pages and vendor documentation fetched on this date; claims not confirmed in a fetched source are marked **unverified**; estimates are labelled. An existing installer in a sibling package ([`ir.schedule`](https://github.com/i2mint/ir/blob/master/ir/schedule.py): launchd plus crontab, one backend per keyword argument) and an earlier reminders study ([intelligent-reminders](https://github.com/thorwhalen/equerry/blob/main/docs/research/intelligent-reminders.md)) already cover "launchd coalesces a missed calendar job on wake" and "the plist holds an environment snapshot"; this report does not repeat their reasoning and only adds what they do not say.

## Summary and recommendation

- No OS scheduler offers the same semantics. A façade is only useful if it is a **capability-declaring** layer: each backend states what it can do, and a schedule it cannot honour is refused at registration, never degraded silently.
- Neutral model, three kinds: `once` (absolute instant, or "after delay" resolved to an instant at registration), `every` (fixed interval, anchored on registration or boot), `calendar` (a small structured rule, not a string).
- The **largest common subset** of calendar rules on cron, systemd and launchd is: lists of minute, hour, day-of-month, month and weekday, with ranges and steps expanded to explicit lists, and "day-of-month and weekday both restricted" disallowed (cron and launchd OR them, systemd ANDs them). "Last day of month", "every 90 minutes" and time zones are declared gaps on cron and launchd.
- Declare per backend, as a typed capability record: `one_shot`, `catch_up` (none / coalesce-on-wake / persistent), `overlap` (skip / allow / unspecified), `timezone` (local / named), `last_run_query`, `survives_logout`, `jitter`, `timeout`. The façade refuses a job whose requested guarantee (for example `catch_up="coalesce"`) exceeds the chosen backend.
- Cron is a fine first backend precisely because it is the weakest: its capability record is the floor, so every later backend only adds. The façade must not pretend cron can do one-shots, catch-up, overlap control, or report "last run"; the last two should be provided by a thin wrapper command the job runs (a stamp file and a lock), not by the OS.
- Backend order after cron, by expected value (estimate): launchd and systemd user timers (both give catch-up and queryable state), then `systemd-run` and `at` for one-shots; Windows only if a user appears.
- Job identity must be a stable, human-chosen name rendered into each backend's native identity slot (cron: marker comment; launchd: `Label`; systemd: unit name). Never derive identity from the command line.

## 1. Capability matrix

Legend: Y yes, N no, ~ partial or conditional (see note), ? unverified. "cron" means Vixie-lineage cron as documented for cronie [3][13].

| Capability | cron | anacron | at / batch | launchd LaunchAgent | systemd user timer / `systemd-run` | Windows Task Scheduler |
|---|---|---|---|---|---|---|
| Recurring by interval | ~ only as divisors of the field range (`*/5`); steps are not in POSIX [4] | N (days only) [5] | N | Y: `StartInterval` seconds [8] | Y: `OnUnitActiveSec=`, `OnBootSec=` [1] | Y (repetition on a trigger) ? |
| Recurring by calendar | Y, five fields [4] | ~ period in days [5] | N | Y: `StartCalendarInterval` dict(s) [8] | Y: `OnCalendar=` [1][2] | Y: daily/weekly/monthly triggers [12] |
| One-off at absolute time | N | N | Y: `at 17:30 tomorrow` [6] | N native; emulate (see 3.4) | Y: `systemd-run --on-calendar=` [10] | Y: time trigger [12] |
| One-off after delay | N | N | Y: `at now + 10 hours` [6] | N native | Y: `systemd-run --on-active=10h` [10] | ? |
| Machine off or asleep at fire time | Skipped [7] | Runs at next start, once per period [5] | Run late if `atd` is up (not verified) ? | Asleep: coalesced and run on wake; off: skipped [7][8]. `StartInterval`: missed [8] | `Persistent=true` runs once after downtime, `OnCalendar` only [1]; a sleep-elapsed timer fires once on resume [1] | `StartWhenAvailable` setting ? |
| Overlap when previous run alive | Not specified in [3][13]; in practice a new process starts (**unverified**, use a lock) | Locked, no overlap [5] | Separate jobs | `StartInterval` firing is skipped [8]; calendar case not stated | Not restarted, left running [1] | `MultipleInstancesPolicy` ? |
| Environment | `SHELL=/bin/sh`, `HOME`, `LOGNAME` set; minimal `PATH` [3] (POSIX requires HOME, LOGNAME, PATH, SHELL [4]) | root-oriented, spool dir [5] | Inherits the submitting shell's env and cwd [6] | Near-empty; set `EnvironmentVariables` [8] | Manager environment plus `Environment=`; no login shell | Task principal's |
| Working directory | User's home (not stated in [3]) | n/a | Submitting cwd [6] | `WorkingDirectory` [8] | `--working-directory` / `WorkingDirectory=` [10] | Action's "start in" ? |
| stdout / stderr | Mailed to owner or `MAILTO`; `-s` to syslog [13][3] | Mailed [5] | Mailed (not verified) ? | `StandardOutPath` / `StandardErrorPath` [8] | Journal | Not captured by default ? |
| Exit status, "when did it last run" | None from cron itself | Date stamp file only [5] | None after run | `launchctl print` shows last exit status, but "not API" [9] | `systemctl status` / `show` and journal (details **unverified**) | Task history ? |
| Time zone / DST | `CRON_TZ`; nonexistent times never match; ambiguous times run twice [3]; cronie smooths shifts under 3 h for fixed-time jobs [13] | n/a | `TZ` or a zone in the time spec [6] | Local time only (**unverified**: [8] is silent) | Zone name in the event, e.g. `Pacific/Auckland` [2]; DST edge cases not documented there | Per-trigger zone ? |
| Jitter | N | Delay in minutes, fixed [5] | N | N (only `ThrottleInterval`, 10 s default [8]) | `RandomizedDelaySec=`, `AccuracySec=` (default 1 min), `FixedRandomDelay=` [1] | Trigger "random delay" ? |
| Resource limits, timeout | N | N | N | `Nice`, `ResourceLimits`, `ProcessType`; the `TimeOut` key is no longer implemented [8] | `RuntimeMaxSec=` (no effect on `Type=oneshot`) [15] | `ExecutionTimeLimit` ? |
| Survives reboot / logout | Y (daemon) | Y | Y if `atd` runs | LaunchAgent runs in the user's `gui/<uid>` domain, so it needs a login session; a `LaunchDaemon` is a system domain [9] | User manager only exists while logged in unless `loginctl enable-linger` [11] | Y, with "run whether logged on or not" ? |
| List / disable / remove | `crontab -l`, edit | edit anacrontab | `atq`, `atrm` (`-l`, `-r` in POSIX [6]) | `launchctl bootstrap` / `bootout` / `enable` / `disable` / `print` [9] | `systemctl --user list-timers`, `disable`, `stop`; transient units vanish with `--collect` [10] | `schtasks`, API |
| Identity of a job | None native; marker comment by convention [20] | Job id in anacrontab | Numeric job id | `Label` (also file name) [7] | Unit name; `--unit=` to choose it [10] | Task path and name |

Windows column: only the trigger list and general model are from a fetched source [12]; every "?" cell there is from memory and must be checked before a Windows backend is written.

## 2. Known traps

1. **Cron `%`**: in the command field an unescaped `%` becomes a newline and the text after it is fed to the command as stdin [3][4]. Any command containing `date +%F` breaks. The façade must escape `%` as `\%` or, better, always render a command as a call to a script path or an argv-quoting wrapper.
2. **Cron expressiveness**: five fields have no "every 90 minutes" and no "last day of month" (those are `OnCalendar` `~` [2] or computed in the job). If both day-of-month and weekday are restricted, the job runs when **either** matches [3][4], which surprises people expecting AND.
3. **`launchctl load/unload`** are legacy; use `bootstrap`/`bootout`/`enable`/`disable` with an explicit domain such as `gui/<uid>` [9]. A disabled service cannot be loaded until re-enabled, and the setting survives reboot [9]; so "remove" on launchd is `bootout` plus deleting the plist, and "disable" is a separate durable state.
4. **launchd job throttling**: with no `ProcessType`, light CPU and I/O limits apply; `Background` jobs are throttled to avoid disturbing the user; `Interactive` jobs get none [8]. A batch agent's job is slow under the default.
5. **launchd sleep semantics differ by key**: `StartCalendarInterval` coalesces missed events on wake; `StartInterval` misses are dropped; the two keys are unaware of each other [8]. A machine that is off at fire time never catches up [7].
6. **macOS TCC / Full Disk Access**: cron and launchd jobs that touch protected folders (Desktop, Documents, Downloads, network volumes) can fail with "Operation not permitted" because the job's binary, not Terminal, is the subject of the check; the usual workaround is a Full Disk Access grant to `/usr/sbin/cron` and/or the interpreter [17]. Apple's own page did not mention this; the only primary-adjacent pointer is a note in Ansible's cron module [20], and the detailed claims rest on blog posts [17]. Treat as **partly unverified**: a façade should detect and report "Operation not permitted" in the job's log rather than promise a fix.
7. **`at` on macOS is off**: `atrun` ships with `Disabled=true` and needs root to enable [14]; Apple lists `at` as deprecated [7]. So a macOS `at` backend must be declared unavailable by default.
8. **systemd user timers need lingering** to run when the user has no session [11]; the façade must check and either enable it (privileged) or declare "only while logged in".
9. **DST**: cron skips a nonexistent local time and double-fires an ambiguous one for jobs it treats literally [3], with cronie adding a smoothing rule for shifts under three hours [13]; launchd and systemd DST behaviour is not documented in the pages read here (**unverified**). Promise only UTC or interval schedules as DST-safe.
10. **`Persistent=` is only for `OnCalendar`**, and `OnUnitActiveSec` timers do not catch up [1]. Timers that fire during suspend run once on resume [1] (a form of coalescing).
11. **systemd `RuntimeMaxSec` does nothing for `Type=oneshot`** [15], the type most timer-driven jobs use, so a "timeout" capability needs the command itself wrapped in `timeout(1)` on that backend (an estimate of the right remedy, not a documented recommendation).

## 3. Expression syntaxes and translation

- **cron five-field** [4][3]: minute, hour, day-of-month, month, weekday; lists, ranges; POSIX does not define steps [4]; `@reboot`, `@daily` are extensions [3]. `L`, `#`, `W` and a seconds field belong to Quartz-style schedulers, not to cron (not verified in a fetched source; flagged as common knowledge).
- **systemd calendar event** [2]: `[Weekday] [Date] [Time] [Timezone]`, `*`, lists, `..` ranges, `/` repetition, `~` for "from the end of the month", shorthands (`daily`, `weekly`, `monthly`, `quarterly`, ...), optional IANA zone. Day-of-month and weekday are ANDed (the page's example matches only if the date is a Thursday or Friday; read from [2]).
- **launchd `StartCalendarInterval`** [8]: a dict (or array of dicts) with `Minute`, `Hour`, `Day`, `Weekday`, `Month`; a missing key is a wildcard; there is no range or step syntax, so ranges are expanded into an array of dicts; if both Day and Weekday are given either one matches [8]; Sunday is 0 or 7 [8].
- **iCalendar RRULE** [16]: `FREQ`, `INTERVAL`, `BYDAY`, `BYMONTHDAY`, `BYSETPOS`, `COUNT`, `UNTIL`. It is the only one of the four that expresses "every second Tuesday" and "last weekday of the month" with `BYSETPOS`; I read only the grammar of [16] in this session, so those capabilities are from knowledge and unverified here.

Translatability:

| From to | Result |
|---|---|
| cron to systemd | Mechanical, and done in the wild: [21] translates crontabs into timers; [22] lists tools doing the same. Watch the OR-versus-AND difference on day fields. |
| cron to launchd | Expand lists and ranges into dicts; the count can explode (`*/5` minutes is 12 dicts, `*/1` is 60). Estimate: refuse beyond a few hundred dicts, or fall back to `StartInterval` when the rule is a pure interval. |
| systemd to cron | Only when it has no `~`, no zone, no seconds, and no both-day restriction. |
| any to RRULE | Possible for the common subset; RRULE adds `COUNT`/`UNTIL` that the OS backends lack, so it needs façade-side expiry. |

**Common subset a façade can promise on cron, systemd and launchd**: minute, hour, month, plus either a day-of-month list or a weekday list (never both), all as explicit lists; local time; no seconds. **Declared gaps**: "every N minutes where N does not divide 60" (use `every`, which needs a stamp-based wrapper on cron), last day of month (systemd only; elsewhere a wrapper that tests the date and exits), named time zone (systemd and cron via `CRON_TZ`, whose support is cron-implementation dependent; launchd none), seconds, `COUNT`/`UNTIL` (façade-side), jitter (systemd only).

## 4. How the façade should represent this

- **Schedule model** (data, not a string): `Once(at=datetime)`, `Every(seconds, anchor)`, `Calendar(minutes, hours, days_of_month, months, weekdays, tz)`. "After a delay" is converted to `Once` at registration, so the stored definition is auditable; a requested `tz` must be `None` (meaning "the machine's local time") unless the backend declares it.
- **Capability record per backend**, queried by `backend.can(schedule, requirements)`; result is `ok`, or `refused(reason)` with the nearest alternative named (for example "cron cannot do `Once`; use backend `at` or `systemd-run`"). This is the same discipline as an Ansible module that rejects incompatible options such as `special_time` combined with explicit fields [20].
- **Requirements are separate from the schedule**: `catch_up` (none / coalesce / persistent), `overlap` (skip / allow), `timeout`, `jitter`. The same schedule on cron plus `catch_up="coalesce"` is refused rather than silently accepted. This vocabulary exists in Kubernetes CronJob (`concurrencyPolicy` Allow/Forbid/Replace, `startingDeadlineSeconds` for missed runs) [18] and APScheduler (`misfire_grace_time`, `coalesce`, `max_instances`) [19]; both are in-process or controller schedulers and are the best model for the neutral requirement names.
- **Identity and state**: job name to native identity (cron marker comment `#<tool>: <name>`, which is exactly how Ansible does it, and renaming creates a new job [20]; `Label` on launchd; unit name on systemd). The façade keeps no separate registry; it reads the OS back (list), so drift is visible.
- **Status**: report only what the backend can truthfully give: `registered`, `enabled`, `next_run` (systemd `list-timers`, others: computed), `last_run` and `last_exit` (launchd `print` [9], systemd, not cron). Where the OS cannot say, offer the optional wrapper that writes a stamp file; mark such status as "wrapper-reported".
- **Prior art found**: crontab-to-systemd translators [21][22] and Ansible's cron module for marker-based identity [20]. I found no library rendering **one neutral spec to cron, systemd and launchd** with refusals; a web search for it returned none (not an exhaustive search). So the capability-record design is new ground, and the closest conceptual neighbours are the schedulers in [18][19].

## 5. Terminology

- **Tick**: one wake-up of a periodic driver that evaluates "what is due now"; cron's minute loop, a 60 s timer.
- **Misfire**: a run that could not start at its scheduled time (APScheduler's term [19]); Kubernetes says "missed its scheduled time" [18].
- **Catch-up**: running a missed run late. **Grace time** or **starting deadline**: how late is still acceptable (`misfire_grace_time` [19], `startingDeadlineSeconds` [18]).
- **Coalescing**: many missed runs become one (launchd on wake [8], APScheduler [19], systemd on resume [1]).
- **Overlap policy**: Allow / Forbid (skip) / Replace [18]; systemd leaves the running unit alone [1].
- **Persistent timer**: systemd timer whose last trigger time is stored on disk, enabling catch-up [1].
- **One-shot**: runs once. In systemd also `Type=oneshot`, a service that exits [15]: do not confuse the two.
- **Transient unit**: systemd unit created at runtime by `systemd-run`, not stored as a file [10].
- **Domain** (launchd): `system/`, `user/<uid>`, `gui/<uid>` [9].

## 6. What was not asked but matters

- **Cron `PATH` and shell**: cron's default `PATH` is not documented in [3][13] (the cronie page says only that `-P` inherits it); pin an absolute interpreter and script path, as `ir.schedule` does.
- **Idempotent writes**: crontab is one shared file per user, and Apple warns not to edit it programmatically; each launchd job is its own file [7]. A façade that edits crontab must read-modify-write atomically and only touch its own marked lines.
- **Mail on cron**: output goes to mail unless `MAILTO=""` [3]; on a box without sendmail it falls to syslog [13]. Decide logging per job up front.
- **Security**: crontab files must not be writable by others [13]; `at` is governed by `at.allow`/`at.deny` [6].
- **Overlap on cron** needs `flock` (not in the sources read), and a "last run" needs a wrapper; both are cheaper to ship in the façade than to leave to users.
- **Always-on versus laptop**: catch-up guarantees differ enough that the façade should expose "is this machine usually on" as a registration-time declaration and refuse `once` or `calendar` jobs with `catch_up="persistent"` on backends where the machine may be off (launchd: sleeping yes, off no [7]).
- **Not verified here**: Windows `StartWhenAvailable`, `MultipleInstancesPolicy`, `ExecutionTimeLimit`; systemd `LastTriggerUSec` and DST handling; launchd time-zone behaviour; RRULE `BYSETPOS` and negative `BYMONTHDAY` prose; `at` catch-up after downtime.

## REFERENCES

[1] [systemd.timer(5)](https://man7.org/linux/man-pages/man5/systemd.timer.5.html)
[2] [systemd.time(7)](https://man7.org/linux/man-pages/man7/systemd.time.7.html)
[3] [crontab(5), cronie](https://man7.org/linux/man-pages/man5/crontab.5.html)
[4] [POSIX crontab utility](https://pubs.opengroup.org/onlinepubs/9799919799/utilities/crontab.html)
[5] [anacron(8)](https://man7.org/linux/man-pages/man8/anacron.8.html)
[6] [POSIX at(1p)](https://man7.org/linux/man-pages/man1/at.1p.html)
[7] [Apple, Scheduling Timed Jobs (Daemons and Services Programming Guide, archive)](https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPSystemStartup/Chapters/ScheduledJobs.html)
[8] [launchd.plist(5) (rendered Xcode man page)](https://keith.github.io/xcode-man-pages/launchd.plist.5.html)
[9] [launchctl(1) (rendered Xcode man page)](https://keith.github.io/xcode-man-pages/launchctl.1.html)
[10] [systemd-run(1)](https://man7.org/linux/man-pages/man1/systemd-run.1.html)
[11] [loginctl(1)](https://man7.org/linux/man-pages/man1/loginctl.1.html)
[12] [Microsoft, Task Scheduler for developers](https://learn.microsoft.com/en-us/windows/win32/taskschd/task-scheduler-start-page)
[13] [cron(8), cronie](https://man7.org/linux/man-pages/man8/cron.8.html)
[14] [atrun(8) (rendered Xcode man page)](https://keith.github.io/xcode-man-pages/atrun.8.html)
[15] [systemd.service(5)](https://man7.org/linux/man-pages/man5/systemd.service.5.html)
[16] [RFC 5545, iCalendar, section 3.3.10 recurrence rule](https://datatracker.ietf.org/doc/html/rfc5545#section-3.3.10)
[17] [Cronevra, Cron Job on Mac: Fixing Permissions, Sleep and Silent Failures (secondary source)](https://cronevra.com/blog/cron-job-on-mac-fixing-permissions-sleep-silent-failures)
[18] [Kubernetes, CronJob](https://kubernetes.io/docs/concepts/workloads/controllers/cron-jobs/)
[19] [APScheduler 3.x user guide](https://apscheduler.readthedocs.io/en/3.x/userguide.html)
[20] [Ansible, ansible.builtin.cron module](https://docs.ansible.com/ansible/latest/collections/ansible/builtin/cron_module.html)
[21] [systemd-cron](https://github.com/systemd-cron/systemd-cron)
[22] [cron2timer](https://github.com/LetMeSleep8h/cron2timer)
