# Scheduler patterns and (condition, task) pairs: design input for a light, agent-facing scheduling package

Date: 2026-12-02. Scope: what mature schedulers and rule systems agree on, and the smallest v1 shape that makes a non-time condition an addition. Builds on the in-house reminders report [1] (prospective memory, reminder data model, stateless tick, terminology), which is not repeated here.

## Summary and recommendation

- Every scheduler separates four things: what to run (job/task), when (trigger), where records live (store) and who runs it (executor) [2][3]. For a façade with swappable OS backends the load-bearing separation is trigger versus task, with the occurrence (one firing of a job) as a third first-class noun. Systemd's timer-versus-service and Kubernetes' CronJob-versus-Job make the same cut [4][5].
- Model a job as `(trigger, task, policy)`, where `trigger` is a tagged union with a `kind` field, and every firing is an `occurrence` with a deterministic key `(job_id, occurrence_key)` that doubles as the idempotency key.
- v1 implements `kind: at` and `kind: recurrence` (RFC 5545 RRULE fields) rendered to OS backends. Any other kind is accepted by the schema, stored, and refused by backends that cannot render it ("unsupported trigger kind"), so phase 2 adds evaluators, not fields.
- Put one entry point under everything: `fire(job_id, occurrence_key, *, source, observed_at)`. The OS timer calls it; later a tick that polls a predicate or a webhook from a phone calls it. All policy (overlap, misfire, dedupe, run record) lives behind it, not in backends.
- Plain v1 policy fields: `misfire` (skip / run_once / run_all, with a grace period), `overlap` (skip / allow / replace), `jitter`, `retry` (max attempts, backoff), `timeout`, `paused`, `end` (count / until). All are named below from existing systems.
- Do not hard-wire: "trigger means a datetime", "occurrence means a clock instant", recurrence as the only way to repeat, a daemon, or one-shot-only reliability. Keep edge versus level an explicit trigger attribute from the start, since time triggers are edges and most non-time conditions are states.
- Dedupe by key at the entry point and make the run record the outbox; at-least-once plus key gives effectively once. Where a double run is worse than a skipped one, prefer skipping, as Google's cron does [7].

## 1. The canonical decomposition

| System | What | When | Where stored | Who runs |
|---|---|---|---|---|
| APScheduler | job (callable plus args) | trigger (`date`, `interval`, `cron`) | job store (memory default; persistent stores) | executor (thread pool default, 10 threads), tied together by a scheduler [8] |
| Quartz | Job | Trigger, which references its job by `jobKey` and carries priority, calendars, misfire instruction | JobStore | scheduler threads [2] |
| Temporal | Action (workflow type, task queue, timeouts) | Schedule spec (interval, calendar, jitter, bounds) | the schedule is itself a durable entity | workers via the action [3] |
| systemd | `.service` unit | `.timer` unit | unit files plus a stamp file for `Persistent=` | the service manager [4] |
| Kubernetes | Job (from a template) | CronJob `schedule` | API server | controller [5] |

Sources for the table: APScheduler's guide defines triggers (stateless after configuration), job stores, executors and schedulers [8]; the other rows are from [2]-[5], with Quartz's job/trigger split confirmed on its tutorial page [2]. Note the common cut: the trigger is the only part that knows about time, and it is stateless apart from its configuration [8].

Load-bearing separations for a façade (my judgement, labelled as such):

1. Trigger versus task: lets phase 2 replace what causes a firing without touching what runs. Quartz and systemd both enforce it structurally (a trigger points at a job; a timer activates a service of the same name by default) [2][4].
2. Definition versus occurrence: Kubernetes makes the occurrence a separate object (a Job created by the CronJob) and Temporal stamps each started execution with its scheduled time [3][5]. This is what carries the idempotency key and the run record.
3. Store versus executor: for this package the store is the key-value registry and the executor is the OS scheduler plus `fire`. A single shared job store between several schedulers is warned against in APScheduler's docs [8], which supports one writer per registry.
4. Schedule versus workflow (Temporal): the schedule only starts executions; what the execution does, including retries and long waits, is the workflow's business [3]. For this package the equivalent is: the scheduler fires an agent task and records the result; it does not orchestrate the task's internal steps.

## 2. Policies and their names

Values below were checked against the pages cited unless marked "unverified".

| Concern | APScheduler | Quartz | Kubernetes CronJob | Temporal Schedule | systemd timer | Airflow |
|---|---|---|---|---|---|---|
| Misfire / catch-up | `misfire_grace_time` (per job or scheduler); `coalesce` merges missed runs into one; the guide's example turns coalescing off by default [8] | misfire instruction per trigger; default is a "smart policy" depending on trigger type; specific instruction names not confirmed on the fetched page [2] | `startingDeadlineSeconds`: unset means no deadline; late beyond it counts as missed and is skipped [5]. The "more than 100 missed schedules stops the CronJob" rule is unverified (page truncated) | Catchup Window, default one year, minimum 10 s; manual triggers and backfills are exempt [3] | `Persistent=` default false; if true, a run missed while inactive fires on activation; only for `OnCalendar=`; several elapses while asleep run once [4] | `catchup` per DAG, config `catchup_by_default` False: false means one run for the latest tick, true one run per missed tick; separate `backfill` for historical ranges [6] |
| Overlap | `max_instances`, default 1 [8] | not verified | `concurrencyPolicy`: `Allow` (default), `Forbid`, `Replace` [5] | overlap policy: `Skip` (default), `BufferOne`, `BufferAll`, `CancelOther`, `TerminateOther`, `AllowAll` [3] | the service unit is not started again while active (unverified) | `max_active_runs` appears only as a backfill option on the page read [6] |
| Jitter | not on the page read [8] | not verified | none | optional random offset up to a maximum, bounded by next action; no default [3] | `RandomizedDelaySec=` default 0, `FixedRandomDelay=` default false; `AccuracySec=` default 1 min is a coalescing window [4] | none |
| Retries / timeouts | per-job via executor (not verified) | not verified | on the Job (`backoffLimit`, `activeDeadlineSeconds`; unverified here) | action carries timeouts; opt-in pause-on-failure policy [3] | service-level `Restart=`, `TimeoutSec=` (unverified) | task-level (not verified) |
| Pause | pause/resume job (unverified) | pause trigger (unverified) | `suspend` default false; schedule still tracked, running Jobs unaffected [5] | pause; `limited actions` and bounds (partly verified [3]) | stop the timer | pause DAG |
| End condition | `end_date` on triggers (unverified) | `endTime` [2] | none (delete the CronJob) | time bounds start/end [3] | `RemainAfterElapse=` for transient timers [4] | `end_date` (unverified) |

Observations that matter for design:

- Systems disagree on defaults for catch-up. Kubernetes and Temporal default to "catch up if inside a window" (one year for Temporal), Airflow and systemd default to "do not backfill" [3][4][5][6]. A new package should make the default explicit and conservative: `skip` with a short grace period for actions that notify a person, `run_once` for idempotent maintenance.
- "Coalesce" (many missed becomes one) is the common middle path in APScheduler, systemd and launchd-style behaviour [4][8]. Name it `run_once`.
- Overlap policy vocabularies converge on skip / allow / replace, with Temporal adding buffering [3][5]. Light v1: `skip | allow | replace`.
- Backfill is a separate verb from misfire handling, and is exempt from the catch-up window in Temporal [3][6]. Keep it out of the policy record; offer it as an operation later.
- Airflow's distinction between a run's logical date (the interval it represents) and the wall-clock time it ran is the reason occurrence keys must be derived from the schedule, not from "now" [6].

Plain fields for v1 (recommendation): `misfire: {policy, grace}`, `overlap`, `jitter`, `retry: {max_attempts, backoff}`, `timeout`, `paused`, `end: {count | until}`, plus `timezone` and `floating` for recurrence. Defer buffering overlap policies, pause-on-failure, exclusions and calendars.

## 3. Reliability: due exactly when due, at least once, never twice

- Derive "what is due" from the record, not from in-memory timers. Google's cron identifies each launch by job and scheduled start time, records the start synchronously before launching, and resolves "open launches" after failover by idempotent operations or by looking up state, suggesting names that embed the scheduled time so a new leader launches only the missing ones [7]. That is the stateless-tick idea in production form.
- Skip rather than double launch when unsure. The same chapter states a preference for skipping launches to avoid doubles and says some jobs (garbage collection) can run twice while others (payroll, newsletters) cannot, so no single policy fits [7]. This is the argument for per-job `misfire` and an `at_most_once` flag.
- At-least-once plus a key. The transactional outbox writes the message in the same transaction as the state change and relies on a relay that may publish twice, so consumers must be idempotent, for instance by tracking processed ids [9]. CloudEvents formalises the key: `source` plus `id` is unique per distinct event, and a resend may reuse the `id` so consumers can drop duplicates [10]. For this package: key = `(job_id, occurrence_key)`; the run record is the outbox (write `started`, run, write `finished`; a tick that sees `started` without `finished` past a timeout applies the retry policy with the same key). The in-house model already uses this shape [1].
- Kubernetes states that CronJob Jobs can occasionally run twice or not at all, so workloads should be idempotent; this sentence is from the truncated part of the page and is unverified [5].
- Leases and locks: needed only when several ticks can overlap (two OS timers, a manual fire). A single-host advisory lock (`flock` on a per-job file, or a lease row with an expiry) is enough for v1; `flock` semantics were not checked against a page here.
- Heartbeats and dead-man switches: a tick that writes a "last ran" row lets a reader report a dead scheduler; with no daemon, this is the only way to notice that the OS timer itself stopped. External dead-man services (a check-in URL per job) are a known pattern but were not researched here.
- Durable execution (Temporal and similar): the workflow's progress is persisted so that it resumes after a crash [3]. It is out of scope for a light v1; the lesson to keep is the separation of the schedule from the thing it starts.

## 4. (condition, task) as a general model

Lineage and vocabulary:

- ECA rules come from active databases: an event, a condition checked when the event occurs, and an action [11]. Dittrich, Gatziu and Geppert's manifesto is the standard feature catalogue; I could only confirm its bibliographic record and keywords, not its content [11].
- Trigger-action programming (IFTTT, Zapier) drops the C. Ur et al. analysed 200,000 IFTTT recipes [12]. Huang and Cakmak studied mental-model errors in how people read such rules [13]. Brackenbury et al. classify ten kinds of bugs under control flow, timing and inaccurate expectations, for example "Missing Reversal" (assuming an undo rule exists) and "Secure-Default Bias" [14]. I read abstracts and snippets only, not the full papers.
- Home Assistant keeps three roles: a trigger "reacts at a specific moment, not while something is true"; when it fires the conditions are checked; if they hold, the actions run; to act only while something is true, pair a change trigger with a state condition [15]. That is the cleanest statement of the event-versus-state split in a shipped system, and the reason trigger and condition are separate objects.
- Kubernetes controllers reconcile desired against current state in a loop [16]. The page does not use the words "level-triggered"; the characterisation as level-triggered is mine, consistent with the loop model.
- Not researched from primary sources here (named for completeness, treat as unverified): Apple Shortcuts personal automations, Tasker profiles (context plus task), Node-RED flows, GitHub Actions `on:` as a typed trigger vocabulary, Drools and Rete, complex event processing.

Design lessons for a scheduler that will gain conditions:

1. Edge versus level is an attribute of the trigger, not an implementation detail. "When it starts raining" is an edge (transition false to true); "while it is raining" is a level. Time triggers are edges by nature; a stored predicate is a level and needs a rule for what makes an edge from it [15].
2. A condition filter is a separate slot from the trigger, evaluated at fire time against current state [15]. Keep `when` (trigger) and `only_if` (guard) distinct from day one; v1 may leave `only_if` empty.
3. Polling a predicate versus subscribing: polling is simple, stateless and fits a tick, but costs a check per job per tick and is late by up to one period; a subscription is prompt but needs a live source. The tick design supports both, because a subscription is just a caller of `fire`.
4. Edge detection from a polled level needs remembered previous state (a field on the job: `last_value`/`last_edge_at`). Add noise control as plain fields: `for` (hold duration, as in debouncing), `hysteresis` or two thresholds, `cooldown` (minimum gap between fires). I did not find a primary source that fixes these names; they are common in rule engines and my proposal.
5. Rule conflicts and loops are the TAP bug families [14]; a scheduler that lets tasks create jobs should record a `parent` on occurrences and bound the depth.

## 5. Location as a condition

- Standards: RFC 9074 adds `PROXIMITY` to VALARM with `ARRIVE`, `DEPART`, `CONNECT` and `DISCONNECT`; each location is a `VLOCATION` component whose `URL` is a geo URI (RFC 5870) with an optional uncertainty `u=`; "vicinity" is left to the implementation; the alarm's `TRIGGER` is still required but ignored [17].
- Platform limits: Android allows 100 geofences per app per user, supports enter, exit and dwell transitions with a loitering delay, recommends a minimum radius of 100 to 150 m, reports typical latency under two minutes (2-3 minutes under background limits, up to six when stationary), and requires re-registration after reboot [18]. iOS region monitoring is commonly cited as about 20 regions per app with similar accuracy limits, but I could not read Apple's page, so that figure is unverified [19].
- Dwell is the standard hysteresis for location: Android recommends it specifically to reduce alert spam [18].
- Who observes: the phone has the position; a laptop or server scheduler cannot. Realistic path: a phone automation (a shortcut or an app geofence) sends a webhook when a named place is entered or left. The scheduler never sees coordinates, only a named event. This is also the privacy-preserving choice: store `place: "home"`, not latitude and longitude, in the registry.
- "When I get home" needs two resolutions: place name to region (on the phone) and event to jobs (on the scheduler).
- Minimal interface a location source must offer (my proposal): emit events `{source, subject: place_id, transition: enter | exit | dwell, time, id}` (a CloudEvents envelope fits [10]) and, optionally, answer `state(place_id) -> inside | outside | unknown` so a level-triggered check and a catch-up after downtime are possible. Delivery is at-least-once with an `id`, so duplicates collapse at `fire`.

## 6. Vocabulary to borrow

- iCalendar [20]: `DTSTART`, `RRULE`, `UNTIL`, `COUNT`, `EXDATE`, `UID`, VALARM `TRIGGER`, `ACTION`, `REPEAT`/`DURATION`; RFC 9074 adds `ACKNOWLEDGED` (UTC time the alarm was last sent or acknowledged), `RELATED-TO` with `RELTYPE=SNOOZE`, and `PROXIMITY` [17]. JSCalendar [21] is the JSON counterpart (alerts with offset and absolute triggers, per the in-house report [1]; the RFC itself was not re-read for this report).
- CloudEvents attributes: required `id`, `source`, `specversion`, `type`; optional `datacontenttype`, `dataschema`, `subject`, `time`; `source`+`id` unique [10].
- Kubernetes CronJob: `schedule`, `timeZone`, `startingDeadlineSeconds`, `concurrencyPolicy`, `suspend` [5]. Temporal: `overlap`, `catchup window`, `jitter`, `pause` [3].
- Proposed neutral vocabulary (mine, assembled from the above):
  - Job: `id`, `title`, `trigger`, `task`, `policy`, `state` (`active | paused | done`), `created`, `labels`.
  - Trigger: `kind` (`at | recurrence | event | state | place | ...`), `when` (for `at`: instant plus zone; for `recurrence`: `rrule`, `dtstart`, `timezone`, `until`, `count`), `match` (for event kinds: CloudEvents-style `source`, `type`, `subject` filters), `edge` (`rising | falling | any | level`), `only_if` (guard), `for`, `cooldown`.
  - Task: `kind` (`command | http | agent_prompt | ...`), `payload`, `timeout`, `idempotent` (bool).
  - Policy: `misfire`, `overlap`, `jitter`, `retry`, `end`.
  - Occurrence: `job_id`, `occurrence_key`, `scheduled_for`, `fired_at`, `status`, `attempt`, `source`, `result_ref`.

## 7. Recommendation for the v1 seam

Smallest shape that makes a non-time condition an addition:

1. Schema: `Job = (trigger, task, policy)`; `trigger` a tagged union keyed by `kind`. Validate unknown kinds as "stored but not renderable", not as a schema error.
2. Backend protocol: `render(job) -> backend_artifact | Unsupported`, `remove(job_id)`, `list()`. A backend declares the trigger kinds it can render. The OS artifact (a launchd plist, systemd timer, crontab line, `at` job) contains only a call to `fire(job_id, occurrence_key)`.
3. One entry point `fire(job_id, occurrence_key, ...)` that loads the job, applies dedupe, overlap, misfire and end rules, runs the task, and writes the occurrence record. No backend implements policy.
4. Occurrence keys are derived, not generated: for time triggers, the scheduled instant (as the logical date) [6][7]; for event triggers, the event `id` [10].
5. Phase 2 adds: (a) a `tick` command that evaluates `state`/`place`-kind jobs against a source's `state()` and calls `fire` on edges; (b) an inbound endpoint that turns a CloudEvents-shaped message into `fire` calls for matching jobs. Both reuse everything in v1.

What v1 must not hard-wire: trigger equals datetime; one trigger per job (allow a list so "at 9 or on arrival" works later, a TAP-style OR [12]); occurrence equals clock time; policy inside backends; coordinates in the registry; a resident process; run records that cannot represent "skipped", "coalesced" and "deduplicated" outcomes.

## Terminology and things not asked about

- Terms: misfire, coalesce, catch-up window, backfill, overlap policy, jitter, logical date versus run time (Airflow's data interval) [3][6][8]; edge-triggered versus level-triggered, debounce, hysteresis, dwell, cooldown (common usage; names not fixed by a standard); occurrence, outbox, idempotency key, lease [7][9][10].
- Time zones and DST: store the instant plus an IANA zone for recurrences, and distinguish floating times; Temporal's calendar specs default to UTC [3], Kubernetes' to the controller manager's zone [5] (the latter from unverified part of the page).
- Fail-closed policy: when state is uncertain after a crash, the scheduler needs a per-job answer to "skip or re-run" [7].
- Observability is a feature: the occurrence log is the product for agents, which need to ask "did it fire, when, what happened" cheaply.
- Security: a scheduler that runs agent tasks is a persistence mechanism; the registry should record who created each job and which task kinds are allowed (not researched from a source).
- Not verified here: Quartz misfire instruction names, APScheduler jitter, GitHub Actions `on:`, Tasker, Node-RED, Apple's region limits, `flock`.

## REFERENCES

[1] [Reminders with inferred timing and channel (in-house report)](https://github.com/thorwhalen/equerry/blob/main/docs/research/intelligent-reminders.md)
[2] [Quartz Scheduler 2.3.0, Lesson 4: More about triggers](https://www.quartz-scheduler.org/documentation/quartz-2.3.0/tutorials/tutorial-lesson-04.html)
[3] [Temporal documentation: Schedule](https://docs.temporal.io/schedule)
[4] [systemd.timer manual](https://www.freedesktop.org/software/systemd/man/latest/systemd.timer.html)
[5] [Kubernetes documentation: CronJob](https://kubernetes.io/docs/concepts/workloads/controllers/cron-jobs/)
[6] [Apache Airflow documentation: DAG runs](https://airflow.apache.org/docs/apache-airflow/stable/core-concepts/dag-run.html)
[7] [Site Reliability Engineering, chapter: Distributed Periodic Scheduling with Cron](https://sre.google/sre-book/distributed-periodic-scheduling/)
[8] [APScheduler 3.x user guide](https://apscheduler.readthedocs.io/en/3.x/userguide.html)
[9] [Transactional outbox pattern (microservices.io)](https://microservices.io/patterns/data/transactional-outbox.html)
[10] [CloudEvents specification](https://github.com/cloudevents/spec/blob/main/cloudevents/spec.md)
[11] [Dittrich, Gatziu, Geppert: The Active Database Management System Manifesto (RIDS 1995)](https://link.springer.com/chapter/10.1007/3-540-60365-4_116)
[12] [Ur et al.: Trigger-Action Programming in the Wild, CHI 2016](https://www.blaseur.com/papers/chi16-ifttt.pdf)
[13] [Huang and Cakmak: Supporting Mental Model Accuracy in Trigger-Action Programming, UbiComp 2015 (program entry)](https://ubicomp.org/ubicomp2015/program/accepted-papers.html)
[14] [Brackenbury et al.: How Users Interpret Bugs in Trigger-Action Programming, CHI 2019](https://dl.acm.org/doi/fullHtml/10.1145/3290605.3300782)
[15] [Home Assistant: Automation triggers](https://www.home-assistant.io/docs/automation/trigger/)
[16] [Kubernetes documentation: Controllers](https://kubernetes.io/docs/concepts/architecture/controller/)
[17] [RFC 9074: VALARM extensions for iCalendar](https://www.rfc-editor.org/rfc/rfc9074.html)
[18] [Android developers: Create and monitor geofences](https://developer.android.com/develop/sensors-and-location/location/geofencing)
[19] [Apple: Monitoring the user's proximity to geographic regions (page not readable; limits unverified)](https://developer.apple.com/documentation/corelocation/monitoring-the-user-s-proximity-to-geographic-regions)
[20] [RFC 5545: Internet Calendaring and Scheduling Core Object Specification](https://www.rfc-editor.org/rfc/rfc5545) (cited from knowledge, not re-fetched)
[21] [RFC 8984: JSCalendar](https://www.rfc-editor.org/rfc/rfc8984) (cited from knowledge, not re-fetched)
