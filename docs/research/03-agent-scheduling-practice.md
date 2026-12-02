# How agents and agent products schedule work, and how English becomes a scheduled command

Date: 2026-12-02. Scope: products and frameworks other than Claude Code; the earlier reminder research ([intelligent-reminders](https://github.com/thorwhalen/equerry/blob/main/docs/research/intelligent-reminders.md): how people phrase reminders, time-parsing libraries in Python, a reminder data model) is not repeated here. Every claim carries a reference; where a feature could not be found in primary documentation it is said so. Several pages were read through a search summary or a fetch tool rather than in full, and this is flagged where it matters.

## Summary and recommendation

- Every product examined converges on the same shape: a job is a stored record of (schedule, prompt or command, target, delivery), fired by a host-side clock that starts a fresh, isolated agent run. Differences are in where the clock lives (vendor cloud, a local daemon, the app being open) and what the run can touch [1][2][3][9].
- The one pattern worth copying beyond that is the cheap pre-check: Hermes lets a script decide whether to wake the model at all, and can run a job with no model at all [9]. For this package that means a job whose payload is a command, with an agent step optional.
- Treat "heartbeat" (a periodic wake that reads a checklist) as a different primitive from a schedule. OpenClaw documented both, then in its 2026.6 line folded heartbeats into ordinary jobs [6][7]. Recommendation: ship schedules only in v1; model a heartbeat as an ordinary recurring job whose prompt reads a checklist file.
- English to schedule is mostly solved for simple phrases and unreliable for the rest: on one self-published 2,710-example benchmark, frontier models scored about 79 percent semantic accuracy and 24 to 55 percent on edge cases such as "every other Friday" [16]. So the model should never emit a cron string as the source of truth.
- Recommended step: the agent emits a typed schedule structure (kind, local time, IANA zone, recurrence fields), a deterministic library validates it and computes the next N fire times, and the skill makes the agent echo those times plus a plain-English rendering for confirmation before registering.
- For the command side: register a wrapper script with absolute paths, no inline one-liners, secrets by name, and test it under an empty environment first, because cron supplies almost nothing by default [19][21].
- Safety: unattended runs read untrusted data on wake, so the registry should store an allowlist of tools and a budget per job, bar scheduled runs from creating schedules (Hermes does exactly this [9]), and log every creation [23][24].
- Silent failure is the commonest real-world failure. Record last-run, last-success and consecutive failures per job, and offer an optional dead-man-switch ping [22]; Hermes tracks a failure streak and separates execution failure from delivery failure [9].

## 1. Scheduling primitives in other agent products

Table. "Description" is how the job is specified.

| Product | Primitive; where it runs | Description | Limits and notes | Failure reporting |
|---|---|---|---|---|
| ChatGPT scheduled tasks | Cloud, tied to a chat; one-off or recurring | A prompt, in English | Active-task caps by plan: 3 (Free, Go), 5 (Plus), 10 (Business, Edu), 15 (Pro, Enterprise) per the current help page; older cached copies differ. Tasks may pause after inactivity; deleting the chat pauses the task [1] | Not found in the help page as read |
| Codex app automations | Local project or a background git worktree; app must be running and project on disk. Standalone runs and "thread automations" (heartbeat-style wake-ups of one thread) | Prompt plus a preset or cron syntax | Runs with findings go to a triage inbox, empty runs are auto-archived; frequent schedules pile up worktrees; docs advise testing the prompt manually first [2] | Inbox, unread filter |
| Cursor automations | Cloud agents, announced 2026-03-05 [3] | Prompt with a preset interval or cron; several triggers per automation | Scheduled runs "can start late but never early"; cron automations default to no repository; billed as cloud agent usage [3] | Poll agent and run endpoints for API runs [3] |
| GitHub Agentic Workflows (gh-aw) | GitHub Actions; markdown workflow compiled to a lock file | `on: daily` or fuzzy keywords or cron in the markdown front matter | Fuzzy schedules scatter the time to avoid load spikes; changing a schedule requires recompiling; the fuzzy spec is marked draft [4] | Actions run status (not read in detail) |
| Gemini scheduled actions | Cloud, in the Gemini app | A prompt in English | Up to 10 active; paid tiers only; separate "Spark" schedules have a limit of 50 [5] | Not found |
| OpenClaw | Local gateway daemon; cron jobs plus heartbeat | `at` (ISO timestamp), `every` (ms), `cron` (5 fields, optional IANA zone); payload is a system event for the main session or an agent turn in an isolated `cron:<jobId>` session [6][8] | Jobs in a JSON file; run history as one JSONL file per job; unzoned ISO timestamps are UTC; one-shot jobs delete after success by default [8] | A missing delivery target fails the job unless best-effort [8]; missed-run and retry behaviour not covered by the page read |
| Hermes Agent | Gateway daemon ticking every 60 s; fresh isolated session per run | Relative ("in 30m"), interval, natural phrases ("weekdays at 9am"), cron, ISO; per-job timezone; prompt jobs, pre-run script gate, or `no_agent` script jobs [9] | Missed runs catch up once within half the period (clamped 2 min to 2 h); file lock against overlap; cron runs cannot create jobs unless `allow_agent_scheduling`; scripts confined to one directory, provider credentials stripped from script environments [9] | `failure_streak`, `delivery_failed` status, alert-once-then-cooldown, retries at 5, 15, 30 min for transient errors, `hermes cron doctor` [9] |
| Letta | Not a clock: "sleep-time agents" run in the background every Nth turn to update shared memory; documented as experimental [10] | Configuration flag | I found no wall-clock scheduler in Letta's docs; I cannot confirm one exists | n/a |
| LangGraph (now LangSmith Deployment) | Cloud or self-hosted server; cron jobs create runs | Cron expression through the SDK | Stateless crons make a new thread per run, `on_run_completed` is `delete` (default) or `keep`; docs warn to delete unused crons to avoid LLM charges [11] | Not found in the pages read |
| Devin | Cloud sessions; scheduled sessions now superseded by "Automations" with a schedule trigger [12] | Cron in UTC for recurring, ISO `scheduled_at` for one-time; API needs a service user with a schedule-management permission [12] | Legacy list shows name, frequency, last run, status [12] | Last-run and status columns |
| n8n, Zapier (Schedule by Zapier driving Agents) | Workflow hosts; schedule trigger starts an agent step | Form fields or cron | n8n uses the instance or workflow timezone and the docs point to timezone as the usual cause of wrong fire times [13]; Zapier uses the account timezone, not the Zap's, and runs can be a few minutes off [14]. I found no official statement on DST handling for either | Execution logs (not read) |
| Make | Not researched | | Could not verify | |
| CrewAI, AutoGen | I did not search these and make no claim | | Could not verify | |
| MCP scheduler servers | Local server exposing create/list/delete tools to a client. Example: mcp-cron (Go; shell commands and AI-prompt tasks; cron with seconds; SQLite persistence). Others exist (claudecron, a Python scheduler MCP, a cron-scheduler MCP) [15] | Cron expression passed by the calling model | Licence of mcp-cron is reported inconsistently by third-party listings [15] | Not examined |

Not verified: GitHub Copilot coding agent has no scheduler that I found documented; gh-aw is the scheduled route [4]. Make's scheduling and any CrewAI or AutoGen scheduler were not examined.

## 2. Recurring patterns

- Cron versus heartbeat versus event. Cron fires at a time. A heartbeat is a periodic turn in the main session that reads a short checklist file and says nothing if nothing needs attention; OpenClaw's older docs advise batching several periodic checks into one heartbeat and keeping the file small [6]. In newer OpenClaw releases the docs state heartbeat monitoring "now uses ordinary automation jobs" and that the runtime no longer reads the checklist file [7]. Codex has a heartbeat-style thread automation next to standalone ones [2]. Event triggers (Cursor, Devin automations, gh-aw) are the "when condition C" case [3][4][12].
- Isolated run versus main session. Hermes, OpenClaw and Codex default to fresh isolated runs with no memory of earlier runs; continuity is opt-in [9][8][2]. Isolation is also the safer default (section 5).
- The job is a prompt versus a command. ChatGPT, Gemini and Cursor jobs are prompts only [1][5][3]. OpenClaw and Hermes offer both, and Hermes's `no_agent` jobs deliver script output with no model [8][9]. mcp-cron offers shell commands and AI tasks [15].
- Where the list lives. A JSON file beside a daemon (OpenClaw, Hermes) [8][9]; a database (mcp-cron's SQLite, LangGraph's server) [15][11]; vendor cloud (ChatGPT, Gemini, Devin) [1][5][12]; the repository as compiled source (gh-aw) [4]. OpenClaw's docs say hand-editing the job file is safe only while the daemon is stopped [8], a hint that a file the agent edits needs one writer.
- Delivery. A chat message or announcement (OpenClaw, Hermes), an inbox with auto-archive of empty runs (Codex), a silent token to suppress delivery (Hermes `[SILENT]`) [8][9][2]. Hermes separates "ran" from "delivered" [9].
- Catch-up and overlap. Explicit only in Hermes (catch-up window, lock, refusal to start a running job) [9]. For OS timers, systemd offers `Persistent=` to run a missed calendar event once on activation and `RandomizedDelaySec=` to spread load; its default timer accuracy is one minute [20]. Cursor states runs start late, never early [3].
- Expiry and cleanup. OpenClaw deletes one-shot jobs after success [8]; ChatGPT pauses after inactivity [1]; LangGraph warns about forgotten crons accruing cost [11]; ChatGPT, Gemini and Devin cap or pause [1][5][12]. Caps on active jobs are the norm in consumer products.

## 3. English to schedule as a checkable step

Evidence. The only evaluation I found for text-to-cron is a self-published, non-peer-reviewed benchmark of 2,710 examples (410 test), scored by exact string match and by "semantic" match (same next ten run times). Results on the test set: Claude Sonnet 4 79.5 percent semantic (74.6 exact), GPT-4o 78.8, GPT-4o-mini 76.3, Claude 3 Haiku 72.4, a fine-tuned 7B model 87.8; all models at or above 97 percent on basic patterns; edge cases 24 to 55 percent; date-based patterns 41.7 percent for the API models; few-shot prompting did not help GPT-4o [16]. Treat the figures as indicative: models are older than the current ones, and I did not audit the data. A Hugging Face dataset of text-to-cron pairs that also asks for an INVALID answer exists [17]. I found no peer-reviewed text-to-cron study.

Time-expression normalisation is a mature neighbouring field: SUTime, HeidelTime and the ISO-TimeML standard are the classic tools, and a 2025 paper frames normalisation as semantic parsing into typed structures and compares against LLMs [18]. I could only read its metadata and reference list, not its results.

Failure classes, each with a source or marked as my inference:
- Wrong field value: "noon" as hour 0, Sunday as 0 or 7 [16].
- Not expressible in cron: "every other Friday", "biweekly" [16].
- Day-of-month with day-of-week: when both are restricted, cron runs when either matches, not both [19].
- Time zone: unzoned inputs are interpreted differently per host (OpenClaw treats unzoned ISO as UTC but unzoned cron as host-local [8]; Devin's cron is UTC [12]; n8n and Zapier have an instance or account zone whose mismatch is a common support topic [13][14]).
- DST: the crontab page read says nonexistent local times never match and repeated times run jobs twice [19]; systemd and the hosted tools document no more than that in the pages read [20].
- "Next Friday", "end of month", "in 10 hours", "tonight": no source found with failure rates; these are relative-to-now or calendar-semantics cases where the agent needs the current time and zone in its context (my inference).

Mitigations that practice supports:
1. Typed structure, not a string. gh-aw and Hermes both let the person state a human-level schedule and compile or normalise it deterministically [4][9]; OpenClaw's three typed kinds (`at`, `every`, `cron`) separate one-shot from recurring cleanly [8].
2. Deterministic validation and next-N computation, which is exactly how the benchmark defines "semantic" correctness [16], reused as a runtime check.
3. Echo-back: next N fire times in the person's zone, plus an English rendering produced from the typed structure, not by the model.
4. Dry run of the payload before registering; Codex's own guidance is to test the prompt manually first [2].
5. Refuse and ask on ambiguity (zone absent, "every other" without an anchor date) rather than guess (my recommendation).

## 4. English to command

- Cron's environment is minimal: the crontab page documents `SHELL`, `LOGNAME` and `HOME` defaults and says nothing about `PATH`; unescaped `%` in a command becomes a newline and everything after it standard input; `MAILTO` controls where output goes [19]. Hence: absolute paths for interpreter and script, no inline one-liners with `%`, set the working directory explicitly (my inference from [19]).
- Run the job in the same environment and release as the rest of the app, and ship admin code with the app: the twelve-factor rule for admin processes [21].
- Secrets: job definition stores names only; the runner injects values. Hermes strips provider credentials from script environments and confines scripts to one directory [9]; the OWASP excessive-agency guidance asks for the narrowest credential scope [23].
- Idempotency, exit codes and logs: non-zero exit means failure, and a catch-up run can fire twice or late, so the command must tolerate a repeat [9][19][20]. Capture stdout and stderr into the run record (the core's responsibility, not the command's).
- Test under the scheduler's environment: run the registered command with an empty environment (`env -i`) before saving. This is my recommendation derived from [19]; I found no agent-specific guide that says it.
- I did not find a dedicated agent-writing guide on turning "run the weekly report" into a command line; this section synthesises the sources above.

## 5. Safety of unattended runs

- A scheduled agent reads data on wake (mail, issues, web pages) and acts without a person present, so goal hijack through that data is the central risk. The OWASP agentic list (December 2025) names agent goal hijack, tool misuse and identity and privilege abuse as its first three risks [24] (descriptions read secondhand through a search summary; the full framework text was not read).
- OWASP's excessive-agency entry names the root causes as excessive functionality, permissions and autonomy, and recommends narrow tools over open-ended shell or URL fetch, minimal downstream permissions, human approval for high-impact actions, and authorisation enforced downstream rather than by the model; logging and rate limiting only limit damage [23].
- Confused deputy and agent-created schedules: Hermes disables job creation inside cron runs by default, forbids pointing a job at a different model, and allows toolset restrictions per job [9]. Devin gates schedule creation behind a service-user permission [12]. A schedule created by one agent for another inherits the creator's authority unless the registry records the creator and the allowed tools (my inference).
- Budget: LangGraph's docs warn about LLM charges from forgotten crons [11]; Cursor bills scheduled runs as API usage [3]. Per-job caps on time and spend are my recommendation; I did not find a product documenting a hard per-run spend cap.
- Audit: record who or what created, changed or ran each job; Hermes keeps an execution ledger [9].

## 6. "A job silently stopped"

- Dead-man switch: the job pings a URL on success; a missed ping past period plus grace time raises an alert. Healthchecks.io supports start, fail and exit-code signals, run-duration measurement, and cron-schedule checks; ping URLs are secrets [22].
- Product practice: Hermes tracks consecutive failures, alerts once then reminds on a cooldown, and a doctor command reports fleet health [9]; Devin lists last run and status per schedule [12]; Codex routes findings to an inbox [2]. ChatGPT and Gemini pages as read do not document failure notification [1][5].
- Minimal design: per job, store next-due, last-start, last-end, last-exit, streak; the skill's "what is scheduled" answer shows these. An overdue check (now past next-due plus grace with no run record) catches the case where the scheduler itself is dead, which no in-process counter can.

## Terminology

Cron expression; one-shot (at) versus recurring (every, cron); heartbeat; wake; isolated session; catch-up or misfire grace time; overlap policy; jitter or scattered ("fuzzy") time; dead-man switch (check-in monitor); grace period; TIMEX3 and ISO-TimeML for normalised time expressions [18]; OnCalendar for systemd calendar events [20].

## Things not asked

- Anchor ambiguity: "every other Friday" needs a start date; cron cannot express it [16]. The typed schema should carry an interval plus anchor.
- Stagger load: gh-aw and systemd both scatter fire times deliberately [4][20]; irrelevant at one user's scale, but a seam worth leaving.
- The primitive often lives behind the vendor's app being open (Codex) or the gateway running (Hermes, OpenClaw) [2][9]; "the laptop was asleep" is the realistic miss. systemd catches up once on wake for calendar timers [20].
- Product churn: OpenClaw reworked heartbeats within months and Devin moved scheduled sessions into automations [7][12]; keep the core independent of any one product's vocabulary.

## REFERENCES

[1] [Scheduled tasks in ChatGPT (OpenAI Help Center)](https://help.openai.com/en/articles/10291617-scheduled-tasks-in-chatgpt)
[2] [Automations, Codex app (OpenAI developers)](https://developers.openai.com/codex/app/automations)
[3] [Automations (Cursor documentation)](https://cursor.com/docs/automations)
[4] [Schedule Syntax (GitHub Agentic Workflows)](https://github.github.com/gh-aw/reference/schedule-syntax)
[5] [Schedule actions in Gemini Apps (Google Help)](https://support.google.com/gemini/answer/16316416?hl=en-GB)
[6] [OpenClaw, cron vs heartbeat (docs, 2026.2.20 package copy)](https://unpkg.com/@gguf/claw@2026.2.20/docs/automation/cron-vs-heartbeat.md)
[7] [OpenClaw, heartbeat and automation pages (current docs; read via search summary)](https://docs.openclaw.ai/heartbeat)
[8] [OpenClaw, cron jobs (docs, 2026.2.5 package copy)](https://unpkg.com/@gguf/claw@2026.2.5/docs/automation/cron-jobs.md)
[9] [Scheduled Tasks (Cron), Hermes Agent documentation](https://hermes-agent.nousresearch.com/docs/user-guide/features/cron)
[10] [Sleep-time agents (Letta documentation)](https://docs.letta.com/guides/agents/architectures/sleeptime/index.md)
[11] [Cron jobs (LangChain / LangSmith Deployment documentation)](https://docs.langchain.com/langsmith/cron-jobs.md)
[12] [Scheduled sessions (Devin documentation)](https://docs.devin.ai/product-guides/scheduled-sessions)
[13] [Schedule Trigger common issues (n8n documentation)](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.scheduletrigger/common-issues/)
[14] [Schedule Zap workflows to run at specific intervals (Zapier Help)](https://help.zapier.com/hc/en-us/articles/8496288648461)
[15] [mcp-cron README (jolks/mcp-cron)](https://raw.githubusercontent.com/jolks/mcp-cron/HEAD/README.md)
[16] [CronGen benchmark and results (dbish/crongpt)](https://github.com/dbish/crongpt)
[17] [leom21/cron dataset (Hugging Face)](https://huggingface.co/datasets/leom21/cron)
[18] [A Semantic Parsing Framework for End-to-End Time Normalization (arXiv 2507.06450)](https://arxiv.org/abs/2507.06450)
[19] [crontab(5) manual page](https://man7.org/linux/man-pages/man5/crontab.5.html)
[20] [systemd.timer manual page](https://www.freedesktop.org/software/systemd/man/latest/systemd.timer.html)
[21] [The Twelve-Factor App, XII Admin processes](https://12factor.net/admin-processes)
[22] [Healthchecks.io documentation](https://healthchecks.io/docs/)
[23] [OWASP LLM06:2025 Excessive Agency](https://genai.owasp.org/llmrisk/llm062025-excessive-agency/)
[24] [OWASP Top 10 for Agentic Applications (announcement, 2025-12-09)](https://genai.owasp.org/2025/12/09/owasp-top-10-for-agentic-applications-the-benchmark-for-agentic-security-in-the-age-of-autonomous-ai/)
