# Scheduling for agents: what exists, and what whenthen takes from it

Date: 2026-12-02. This is the synthesis of five research reports in this folder; each carries its own full reference list, and the numbers here are this page's own. The decisions drawn from it are in `../adr/0001-home-language-seams-and-v1.md`.

## The question

How should an AI agent schedule work for a person: a command to run once later or on a recurring rule, stated in English, on the person's own machine, in a way that outlives the agent's session? And how should that grow into "when a condition holds, run a task", where the condition may be a place or an event rather than a time?

## The research plan, and what was run

| Theme | Why it was needed | Report |
|---|---|---|
| OS schedulers (cron, anacron, `at`, launchd, systemd timers, Windows Task Scheduler) and their exact semantics | the package is a façade over these, so their differences decide its shape | [1] |
| Libraries, in Python and Rust; the language question | not to rewrite what exists; to choose a language on evidence | [2] |
| How agent products schedule, and how well models turn English into a schedule | the user of this package is an agent | [3] |
| Design patterns of mature schedulers; (condition, task) systems; location | to place the seams for the second phase before the first is built | [4] |
| What the coding agent offers natively | to wrap or route to it rather than duplicate it | [5] |

Each report states which sources were read directly and marks what could not be verified.

## Findings that decided the design

**1. The OS schedulers do not agree, and cron is the floor.** cron fires on a calendar pattern and does nothing else: no one-off, no run after a missed time, no protection against overlap, no "every 90 minutes", output sent by mail unless redirected, and a near-empty environment [6][7]. `at` gives one-offs but is disabled by default on macOS [8]. launchd coalesces calendar times missed during sleep into one run on wake, drops missed fixed intervals, and has no one-off key [9][10]. systemd timers add persistence across downtime, randomised delay and transient one-off units [11][12]. cron and launchd treat "day of month and weekday both set" as either-or, systemd as both [1]. A façade that hid these differences would be lying about one of them; the honest choices are to declare capabilities per backend or to ask the backends for almost nothing. whenthen takes the second: it asks its clock only to run one command each minute, and provides one-offs, intervals, catch-up and overlap control itself.

**2. Mature schedulers share one decomposition.** Quartz, APScheduler, Kubernetes CronJob, Temporal and systemd all separate the trigger, the job, the store and the executor, and name the same policies: what to do with a missed time (with a deadline or grace period), what to do when the previous run is still going (skip, allow, replace), suspension, time limits, retries [13][14][15][16][11]. Periodic scheduling at scale adds two lessons that hold at any size: decide per job whether a missed run should be skipped or made up, and make launching idempotent, because "exactly once" is not available [17]. whenthen uses those names (`overlap`, `grace`, `timeout`, `paused`) and gives every firing a key that makes a second launch a no-op.

**3. A resident process is the wrong dependency.** In-process schedulers (APScheduler, `schedule`, task queues) need something that stays running; workflow engines need a server [2]. On a personal machine the thing that reliably stays running is the OS scheduler. The standard library is enough to talk to it, so the package depends on no scheduling library; `cronsim` (pure Python, no dependencies) is the candidate if fuller cron syntax is ever needed [18].

**4. Python, not Rust.** The work is file reads, date arithmetic and one process start per minute. Interpreter start measured at tens of milliseconds, against under ten for a native binary [2]: a difference with no effect at one call a minute. The ecosystem the package serves, its skills and its command-line adapter are Python. If a machine without Python has to run jobs, the JSON records are the contract a second implementation would read.

**5. Models misread schedules often enough to design around it.** The one evaluation found for English-to-cron is self-published and not peer-reviewed, and the models it tested are no longer the newest; on it, models reached about 79% semantic accuracy overall and between 24% and 55% on edge cases such as "every other Friday" [19]. The figures are indicative, not a measurement of today's models; time-expression normalisation remains an open research problem [20]. Products that work well keep the model away from the final string: it fills typed fields, deterministic code validates them, and the person sees the result in plain words before it counts [3]. whenthen does the same: typed flags in, a plain reading and the next three fire times out, and no stored cron expression.

**6. Every agent product converges on the same job record.** A stored record of schedule, prompt or command, target and delivery, fired by a clock outside the model into a fresh run; the differences are where the clock lives (a vendor's cloud, a local daemon, an app that must stay open) [21][22][23][3]. Two patterns worth keeping: a job whose payload is a plain command, with the model optional [23]; and treating a periodic "wake and read a checklist" as an ordinary recurring job rather than a second mechanism [3].

**7. The agent's own scheduling does not outlive it.** Session-scoped scheduled prompts fire only while the session is running and idle, are restored only on resume, and recurring ones expire after 30 days [24]. Cloud scheduled tasks run without the machine but cannot reach local files and have a one-hour minimum interval [25]. Desktop scheduled tasks reach local files but run only while the app is open and the computer is awake [26]. No hook fires on a timer [27]. A headless run from an external scheduler is the documented building block, with two traps: permission prompts that nobody will answer, and an API key in the environment silently taking precedence over a subscription login [28][29]. So the skill routes "within this session" requests to the native tools and everything that must survive to whenthen, and the guidance for scheduling an agent run is explicit about limits and credentials.

**8. Unattended commands are an authority problem.** Excessive agency (an agent able to do more than the task needs, unreviewed) is a named risk class [30]. A schedule is authority that persists after the conversation that granted it. Hence: only the person's own words create a job, the words are stored with it, a scheduled run cannot create further jobs, secrets stay out of the record, and commands that change things beyond their own data are shown before they are added. Cron-style jobs also fail silently by default; a check that reports a clock that stopped or a job that keeps failing is the minimum, and a ping to an outside monitor is the known next step [31].

**9. Conditions other than time fit the same record, if two things are settled early.** Active-database research gave the form event, condition, action [32]. Studies of trigger-action programming catalogue how people misread such rules and the bugs they write: timing, control flow, and wrong expectations such as assuming a rule that undoes another [33][34] (read from abstracts only; see report [4]). Home-automation systems state the distinction that matters most, between an *event* (it becomes true) and a *state* (it is true): a trigger "reacts at a specific moment, not while something is true" [35]. So a trigger must say which it is, and a firing must have an identity that is not a clock time. whenthen's occurrence key and its single `fire` entry point exist for that: a time trigger computes the key from the instant, an outside event supplies its own. For location, the calendar standards already define a proximity trigger (arriving at or leaving a place) [36], and phone platforms deliver geofence transitions as events with tight limits on how many can be watched [37]; the design consequence is that a place arrives as a named event from the phone, and coordinates never enter the job store.

## What whenthen uses, and why

| Decision | Because |
|---|---|
| one cron line running a stateless tick each minute | finding 1: the only thing every scheduler can do; everything else is computed |
| job = (trigger, task, policy); one `fire(job, occurrence)` | findings 2 and 9 |
| structured triggers (`at`, `every`, `calendar`), cron accepted only as input | findings 1 and 5 |
| typed flags, validation, plain echo with next fire times | finding 5 |
| commands with a pinned program path and a small fixed environment; scripts for anything longer | findings 1 and 6 |
| no scheduling dependency; Python | findings 3 and 4 |
| a skill that routes to the agent's native tools when the request is session-scoped | finding 7 |
| owner's-words rule, stored quote, no scheduling from a scheduled run, secrets by file | finding 8 |
| `status` reporting a stopped clock, failing and overdue jobs | finding 8 |

## What the research recommended that version 1 does not do

- **Declared capabilities per backend, and rendering each job to the OS scheduler** [1]. Not needed while the only thing asked of a backend is a once-a-minute wake. It returns when a job needs what the tick cannot give: exact-second timing, or waking a sleeping machine.
- **RFC 5545 recurrence rules as the recurring form** [4][38]. The calendar form covers the common rules with three small lists; recurrence rules are the named extension for "every other" and "last day".
- **Retries, jitter, end conditions, "replace" on overlap** [4]. Named in the policy vocabulary, not built.
- **A dead-man ping and unprompted failure reports** [3][31].

Each is filed as an issue on the repository.

## REFERENCES

[1] [OS-level scheduler backends and their semantics (this folder)](01-os-scheduler-backends.md)

[2] [Scheduling libraries and the Python-versus-Rust question (this folder)](02-libraries-and-language.md)

[3] [How agents and agent products schedule work, and how English becomes a scheduled command (this folder)](03-agent-scheduling-practice.md)

[4] [Scheduler patterns and (condition, task) pairs (this folder)](04-scheduler-patterns-and-conditions.md)

[5] [Claude Code native scheduling: what the current documentation states (this folder)](05-claude-code-native-scheduling.md)

[6] [crontab(5), cronie](https://man7.org/linux/man-pages/man5/crontab.5.html)

[7] [POSIX crontab utility](https://pubs.opengroup.org/onlinepubs/9799919799/utilities/crontab.html)

[8] [atrun(8) (rendered Xcode man page)](https://keith.github.io/xcode-man-pages/atrun.8.html)

[9] [Apple, Scheduling Timed Jobs (Daemons and Services Programming Guide, archive)](https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPSystemStartup/Chapters/ScheduledJobs.html)

[10] [launchd.plist(5) (rendered Xcode man page)](https://keith.github.io/xcode-man-pages/launchd.plist.5.html)

[11] [systemd.timer(5)](https://man7.org/linux/man-pages/man5/systemd.timer.5.html)

[12] [systemd-run(1)](https://man7.org/linux/man-pages/man1/systemd-run.1.html)

[13] [Quartz Scheduler 2.3.0, Lesson 4: More about triggers](https://www.quartz-scheduler.org/documentation/quartz-2.3.0/tutorials/tutorial-lesson-04.html)

[14] [APScheduler 3.x user guide](https://apscheduler.readthedocs.io/en/3.x/userguide.html)

[15] [Kubernetes documentation: CronJob](https://kubernetes.io/docs/concepts/workloads/controllers/cron-jobs/)

[16] [Temporal documentation: Schedule](https://docs.temporal.io/schedule)

[17] [Site Reliability Engineering, chapter: Distributed Periodic Scheduling with Cron](https://sre.google/sre-book/distributed-periodic-scheduling/)

[18] [cronsim repository](https://github.com/cuu508/cronsim)

[19] [CronGen benchmark and results (dbish/crongpt)](https://github.com/dbish/crongpt)

[20] [A Semantic Parsing Framework for End-to-End Time Normalization (arXiv 2507.06450)](https://arxiv.org/abs/2507.06450)

[21] [Scheduled tasks in ChatGPT (OpenAI Help Center)](https://help.openai.com/en/articles/10291617-scheduled-tasks-in-chatgpt)

[22] [Automations (Cursor documentation)](https://cursor.com/docs/automations)

[23] [Scheduled Tasks (Cron), Hermes Agent documentation](https://hermes-agent.nousresearch.com/docs/user-guide/features/cron)

[24] [Claude Code: Run prompts on a schedule](https://code.claude.com/docs/en/scheduled-tasks)

[25] [Claude Code: Automate work with scheduled tasks (cloud)](https://code.claude.com/docs/en/routines)

[26] [Claude Code: Schedule recurring tasks in Claude Code Desktop](https://code.claude.com/docs/en/desktop-scheduled-tasks)

[27] [Claude Code: Hooks reference](https://code.claude.com/docs/en/hooks)

[28] [Claude Code: Run Claude Code programmatically (headless)](https://code.claude.com/docs/en/headless)

[29] [Claude Code: Authentication](https://code.claude.com/docs/en/authentication)

[30] [OWASP LLM06:2025 Excessive Agency](https://genai.owasp.org/llmrisk/llm062025-excessive-agency/)

[31] [Healthchecks.io documentation](https://healthchecks.io/docs/)

[32] [Dittrich, Gatziu, Geppert: The Active Database Management System Manifesto (RIDS 1995)](https://link.springer.com/chapter/10.1007/3-540-60365-4_116)

[33] [Huang and Cakmak: Supporting Mental Model Accuracy in Trigger-Action Programming, UbiComp 2015 (program entry)](https://ubicomp.org/ubicomp2015/program/accepted-papers.html)

[34] [Brackenbury et al.: How Users Interpret Bugs in Trigger-Action Programming, CHI 2019](https://dl.acm.org/doi/fullHtml/10.1145/3290605.3300782)

[35] [Home Assistant: Automation triggers](https://www.home-assistant.io/docs/automation/trigger/)

[36] [RFC 9074: VALARM extensions for iCalendar](https://www.rfc-editor.org/rfc/rfc9074.html)

[37] [Android developers: Create and monitor geofences](https://developer.android.com/develop/sensors-and-location/location/geofencing)

[38] [RFC 5545: Internet Calendaring and Scheduling Core Object Specification](https://www.rfc-editor.org/rfc/rfc5545)
