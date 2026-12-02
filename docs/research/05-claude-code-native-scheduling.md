# Claude Code native scheduling: what the current documentation states

Date: 2026-12-02. Method: the vendor's documentation pages listed under References, read on this date; anything the pages do not state is said to be undocumented, not inferred.

## Summary

Claude Code has four documented scheduling surfaces: session-scoped tasks (`CronCreate`, `CronList`, `CronDelete`, `/loop`, `ScheduleWakeup`) [1], cloud scheduled tasks formerly called routines [2], Desktop local scheduled tasks [3], and GitHub Actions with a `schedule` trigger [13]. Session-scoped tasks die with the session, are restored only on `--resume` or `--continue`, and expire 30 days after creation (7 days before v2.1.330) [1]. Cloud scheduled tasks run without your machine, cannot reach local files, have a one-hour minimum interval, and are a research preview on Pro, Max, Ultra, Team and Enterprise plans [2]. Desktop tasks reach local files but run only while the app is open and the computer is awake, with one catch-up run after a missed window [3]. Headless `claude -p` from cron or launchd is not given a dedicated page; the documented building blocks are the flags and the authentication precedence in [4] and [12]. No hook fires on a timer, so hooks can check or repair a schedule only when a session starts, ends, stops or compacts [5]. The Agent SDK documents no scheduling facility [9].

## 1. Session-scoped scheduling (`CronCreate`, `CronList`, `CronDelete`, `/loop`, `ScheduleWakeup`)

**What it does.** `CronCreate` schedules a recurring or one-shot prompt inside the current session; it takes a 5-field cron expression, the prompt, and whether it recurs or fires once [1]. `CronList` lists tasks with their 8-character IDs and next run times; `CronDelete` cancels one by ID [1]. `/loop` is a bundled skill: with an interval (`/loop 5m check the deploy`) it creates a fixed-schedule cron job; with only a prompt, Claude picks a delay between one minute and one hour after each iteration; with neither, it runs a built-in maintenance prompt or the user's `loop.md` [1]. A natural-language request such as "remind me at 3pm" creates a one-shot task that deletes itself after it fires [1]. `ScheduleWakeup` is the tool Claude uses at the end of each self-paced `/loop` iteration to choose the next wakeup, between one minute and one hour; with `stop: true` it cancels the pending wakeup [10].

**Session-only.** All three tools are session-scoped: "Tasks are session-scoped" [1]. Closing the terminal or letting the session exit stops them firing [1]. Backgrounding the session (`/bg`) carries `/loop` tasks into a background session that keeps running without a terminal [1][7].

**Session exit and `--resume` / `--continue`.** On `--resume` or `--continue`, Claude Code restores `CronCreate` tasks, except expired recurring tasks and one-shot tasks whose time has passed [1]. Exiting between turns with the option `Exit and stop tasks` loses them [1]. A restored recurring task does not fire for the runs it missed; its next run is the first one due after resume [1]. Self-paced loops must be restarted by re-running the `/loop` command after resume [1]. The CLI reference says `--continue` skips sessions whose first prompt was `/loop`, while `claude -p --continue` includes `-p`, SDK and `/loop` sessions [11].

**Context compaction.** The compaction table in [14] lists what survives compaction (CLAUDE.md, auto memory, plan, skill bodies, background commands and background subagents) and does not mention session-scoped scheduled tasks. Whether `CronCreate` tasks survive compaction is not documented. The Stop hook input exposes pending wakeups as `session_crons` [10].

**Expiry.** Recurring tasks "automatically expire 30 days after creation"; the task fires one final time, then deletes itself [1]. Before v2.1.330 the limit was 7 days, and tasks created on those versions keep it [1]. The page's Limitations section links to a `#seven-day-expiry` anchor that no longer matches the 30-day text; treat the 30-day statement as current [1].

**Limits.** A session holds up to 50 scheduled tasks [1]. Minimum granularity is one minute because cron has minute granularity; seconds round up and intervals such as `7m` or `90m` are rounded to a clean step [1]. A per-account cap on session-scoped tasks is not documented.

**Busy sessions.** The scheduler checks every second and enqueues due tasks at low priority; a prompt "fires between your turns, not while Claude is mid-response" [1]. If Claude is busy, the prompt waits until the current turn ends [1]. Missed fires are not replayed: a fire whose time passed during a long request fires once when Claude becomes idle [1].

**Jitter.** Recurring tasks start late by up to half the gap to the next run, capped at 30 minutes; `*/5 * * * *` is not delayed; one-shot tasks at `:00` or `:30` can run up to 90 seconds early [1]. Cron expressions are in local time; the extended syntax (`L`, `W`, `?`, name aliases) is not supported [1].

**Disabling.** Setting `CLAUDE_CODE_DISABLE_CRON=1` disables the scheduler; `CronCreate` and `/loop` become unavailable, and existing tasks stop firing [1]. `CronList` and `CronDelete` stay available while `.claude/scheduled_tasks.json` holds tasks [1]. With feature-flag fetching off, tasks saved across sessions are stored in `.claude/scheduled_tasks.json`, and a symlinked `.claude` directory or file returns an error [1]. Agent view can be disabled with `disableAgentView` or `CLAUDE_CODE_DISABLE_AGENT_VIEW` [7].

**Self-paced loop stop conditions.** A self-paced loop also stops when an iteration ends without Claude scheduling the next one; `CLAUDE_CODE_LOOP_KEEPALIVE` gives one extra iteration about 20 minutes later [1].

## 2. Cloud scheduled tasks (formerly routines)

**Status.** Cloud scheduled tasks are "in research preview, including on Enterprise plans. Their behavior, limits, and API surface may change" [2]. They are available on Pro, Max, Ultra, Team and Enterprise plans [2]. On Team and Enterprise, the toggle at Organization settings > Capabilities > Remote sessions must be on; an Owner can turn them off for all members, after which existing tasks stop running [2]. The name "routines" still appears in the app, the `/routines` alias, the `/fire` endpoint and the web address [2].

**Creation.** Four routes, all writing to the same account: the web at claude.ai/code/routines, the Desktop app's Code tab (Scheduled, then New task), the CLI `/schedule` command (alias `/routines`), and the `RemoteTrigger` tool [2][10]. `/schedule` creates schedule triggers only; API and GitHub triggers must be added on the web, or GitHub triggers through the CLI in v2.1.225 or later [2]. `RemoteTrigger` creates, updates, runs and lists cloud scheduled tasks and backs `/schedule`; creating, changing or running a task needs permission on v2.1.317 or later; it is not available on Bedrock, Claude Platform on AWS, Agent Platform or Foundry [10]. The API trigger's token is created on the web; "You can't add an API trigger or manage its token from the CLI" [2].

**Trigger kinds.** Three trigger types can be combined on one task [2]. Schedule: a recurring preset (hourly, nightly, weekly) or a one-off run at a timestamp; custom cron via the edit dialog [2]. API: an HTTP POST to the task's `/fire` endpoint with a bearer token returns a session URL; each task has its own token [2]. GitHub: pull request, release or issue events, with filters on author, title, body, base and head branch, labels, draft and merged state [2]. A task with no schedule trigger has no next run time [2].

**Schedule details.** Presets run in local time; a five-field cron expression on its own is read as UTC unless it starts with `CRON_TZ=` [2]. Runs scheduled exactly on the hour can start several minutes late [2]. Expressions that run more often than once per hour are rejected [2]. One-off runs turn themselves off after running and are marked Completed [2].

**Where it runs and what it reaches.** Runs "execute on Anthropic-managed cloud infrastructure, or on your organization's self-hosted environment when routed there" [2]. Each run is a full Claude Code cloud session; it runs shell commands, uses skills committed to the cloned repository, and calls included connectors [2]. What a task can reach is determined by the selected repositories, the environment's network access and variables, and the connectors [2]. Each selected repository is cloned at the start of every run from its default branch, unless the prompt says otherwise or a pull request event sets the head commit [2]. Claude pushes to `claude/`-prefixed branches unless the prompt directs otherwise [2]. The Default environment has Limited network access with package managers allowed; connectors route through Anthropic's servers and need no allowlist entry [2]. All connected connectors are included by default; MCP servers added locally with `claude mcp add` do not appear in the connectors list [2]. Local files are not reachable: the session starts from a fresh clone [1][3].

**Permissions during a run.** The session starts in auto mode unless it is unavailable; a classifier allows or blocks actions [2]. A run still stops and waits when an action matches an ask rule or when repeated blocks reach the thresholds [2]. If auto mode is unavailable, the run keeps the permission mode it launched in [2]. The run's permission prompt appears in its session on the web [2].

**Limits.** Subscription usage is drawn the same way as interactive sessions [2]. Separate hourly limits: scheduled runs including one-off runs, 100 per hour per account; "Run now", API fires and re-running a one-off, 30 per hour per task (one count shared by the three actions); "Run now" and one-off re-runs, 100 per hour per account; API fires, 100 per hour per account, counted separately from Run now [2]. None of these has overage; when a subscription usage limit is reached, organizations with usage credits can keep running tasks on metered overage [2]. GitHub webhook events have per-task and per-account hourly caps, numbers not stated [2]. A minimum interval of one hour applies to cloud tasks [1][3]. A daily run count per plan is not documented beyond the hourly caps. If the GitHub connection is missing when a run is due, the task skips runs for up to 72 hours, then turns off [2]. A paused subscription holds tasks [2].

**Results and failures.** History on the task's detail page shows each run; a finished run shows Error, Cancelled, or neither (succeeded) [2]. Each run opens as a full session, and the session is where to see what Claude did [2]. The run's outcome says how the session ended, not whether the prompt's work was done [2]. The warnings under History cover environment, repository, usage limits and generic failures [2]. Push or email notifications of failures are not documented.

**Triggering from outside.** `POST` to `https://api.anthropic.com/v1/claude_code/routines/<id>/fire` with a bearer token, beta header `experimental-cc-routine-2026-04-01` and an optional JSON `text` body returns `claude_code_session_id` and `claude_code_session_url` [2]. The `text` arrives wrapped in a `<routine-fire-payload>` block marked as untrusted data, so the saved prompt must reference the payload to act on it [2]. The endpoint "is available to claude.ai users only and is not part of the Claude Platform API surface"; breaking changes ship behind new dated beta headers [2]. The full API reference is linked from [2] (platform.claude.com) and was not fetched for this note.

## 3. Desktop scheduled tasks

**What they are.** Local scheduled tasks start a new session at the chosen time on your machine, with access to local files and tools [3]. The Desktop Scheduled page also lists cloud tasks; a task is local when "Only on this computer" is on [3]. Local tasks require Claude Desktop 1.1.5368 or later [3].

**Where they run and when they fire.** Tasks "only run while the desktop app is running and your computer is awake" [3]. Desktop checks the schedule every minute while the app is open and starts a fresh session when a task is due, with a small deterministic per-task delay of a few minutes [3]. "Keep computer awake" in Settings prevents idle sleep; closing a laptop lid still sleeps it [3]. A run skipped because the computer slept shows in History with the reason [3].

**Catch-up.** When the app starts or the computer wakes, Desktop checks whether each task missed runs in the last seven days; it starts exactly one catch-up run for the most recently missed time and discards older ones [3]. A notification shows when a catch-up starts [3]. Whether this rule applies to one-off tasks is not stated explicitly [3].

**Schedule options and limits.** Local task presets are Hourly, Daily, Weekdays and Weekly in the form; Manual and Custom are available from the Edit form [3]. Custom uses a cron expression in local time and "rejects an expression that runs more often than once per hour" in the form [3]. Claude, asked in a session, is not held to the once-per-hour limit [3].

**Permissions and config.** Each task has its own permission mode; allow rules from `~/.claude/settings.json` also apply; a stalled run waits for an answer in its session [3]. MCP tools marked `requiresUserInteraction` prompt on every call [3]. Each task's prompt is a `SKILL.md` at `~/.claude/scheduled-tasks/<task-name>/` (or under `CLAUDE_CONFIG_DIR`); schedule and folder are not in that file [3]. Desktop can run a task in an isolated git worktree when the folder is a repository [3].

## 4. Headless runs from an external scheduler (`claude -p`)

**No scheduler-specific page.** The headless page covers `-p` usage, not cron, launchd or systemd [4]. The only scheduled-run example in the docs is the GitHub Actions `schedule` trigger [13]. Cron, launchd and systemd guidance is not documented.

**Exit codes.** Exit 0 on success and non-zero when the run fails [4]. Invalid flags are reported to stderr before the run starts; failures inside the run, such as missing authentication, are printed as the result on stdout [4]. A SIGTERM stop exits with code 143; SIGINT ends the turn cleanly [4]. Exit codes when `--max-turns` or `--max-budget-usd` is reached are not documented.

**Flags for unattended use.**
`--allowedTools` pre-approves tools, for example `"Bash,Read,Edit"` or scoped rules such as `"Bash(git diff *)"` [4][11]. `--permission-mode` sets a baseline: `auto` (classifier), `dontAsk` (deny anything that would prompt), `acceptEdits`, `plan`, `default` (also `manual`), `bypassPermissions` [4][11]. From v2.1.302, `-p` runs start in Manual mode when nothing sets a mode, and in Manual mode a call that needs approval is denied unless a `PermissionRequest` hook or `--permission-prompt-tool` approves it [4]. `--permission-prompts none` (v2.1.259 or later) denies anything that would wait on a permission host, so an unattended job does not stall [4][11]. `--max-turns N` limits agentic turns; no limit by default [11]. `--max-budget-usd` stops the run once the client-side cost estimate reaches the cap; spend can pass the cap, so leave headroom [11]. `--output-format json` returns `result`, `session_id`, `total_cost_usd` and per-model cost; `--json-schema` returns validated `structured_output` [4][11]. `--append-system-prompt` or `--append-system-prompt-file` adds instructions; `--system-prompt` replaces the default and also drops the git status snapshot [4][11]. `-n` / `--name` names the session; `--session-id <uuid>` sets its ID; `--no-session-persistence` makes it unresumable [11]. `--resume <id|name>` and `--continue` continue a session; `claude -p --continue` includes `-p` and `/loop` sessions [4][11]. `--bare` skips hooks, skills, plugins, MCP auto-discovery, auto memory and CLAUDE.md, and does not read subscription OAuth or the keychain; the docs call it "the recommended mode for scripted and SDK calls that don't need hooks" [4][11][12].

**Behaviours that can surprise a scheduled run.**
Without `--bare`, `-p` runs the project's `.claude/settings.json` hooks and connects `.mcp.json` servers "even in a folder you've never trusted" [4]. A `-p` run waits up to 10 minutes for background work it started, and for pending `/loop` wakeups in a text-prompt run, even past the cap; `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS` changes the cap [4]. A `-p` run with a Manual mode and no approver denies calls that need approval [4].

**Authentication under a near-empty environment.**
Precedence: cloud provider variables; `ANTHROPIC_AUTH_TOKEN`; `ANTHROPIC_API_KEY` (in `-p` mode "the key is always used when present"); `apiKeyHelper`; `CLAUDE_CODE_OAUTH_TOKEN` (one-year token from `claude setup-token`, documented "for CI pipelines and scripts where browser login isn't available"); Anthropic profiles; subscription OAuth from `/login` [12]. So an `ANTHROPIC_API_KEY` in a launchd or systemd environment silently overrides a subscription login [12]. A subscription login is stored in the macOS Keychain, or in `~/.claude/.credentials.json` with mode 0600 on Linux, and in the file when the Keychain rejects the write [12]. Whether launchd or systemd can read the Keychain entry is not documented. Bare mode never reads OAuth credentials or the keychain and needs `ANTHROPIC_API_KEY` or `apiKeyHelper` [4][12]. `CLAUDE_CODE_OAUTH_TOKEN` is not read in bare mode [12]. Logins expire: "Using Claude Code doesn't extend the login"; `claude auth status --text` shows a `Sign-in ends` line; a `-p` run with text output warns on stderr when the end is under 10 days away [12]. `/schedule` and claude.ai connectors require the claude.ai subscription login; an API key or a profile blocks `/schedule` [2][12].

**GitHub Actions.** The `schedule` trigger with `cron` runs the action in automation mode; plain-text prompts have no shell or GitHub API access until `--allowedTools` or a `permissions.allow` rule grants it [13]. Scheduled workflows run only from the default branch, and in public repositories GitHub disables them after 60 days without repository activity [13]. Scheduled runs are attributed to a repository user, usually the last editor of the cron line; a bot user must be listed in `allowed_bots` [13]. Authentication is `anthropic_api_key` or `claude_code_oauth_token` as a repository secret [13]. The docs say the subscription OAuth token is tied to the account of whoever ran `claude setup-token`, which matters for shared secrets [13]. The docs recommend `--max-turns` and workflow timeouts to limit spend [13].

## 5. Hooks relevant to scheduling

**Events that can check or repair a schedule.** The hook reference lists about 35 events [5]. The relevant ones: `SessionStart`, with matcher values `startup`, `resume`, `clear`, `compact`, `fork` [5]. `PreCompact` and `PostCompact`, matcher values `manual` and `auto`; `PreCompact` can block compaction [5]. `Stop`, when Claude finishes responding; exit code 2 or `decision: "block"` continues the conversation [5]. `SessionEnd`, matcher values `clear`, `resume`, `logout`, `prompt_input_exit`, `other`; its hooks share a 1.5-second budget by default, up to 60 seconds per hook timeout [5]. `Notification`, matcher types including `idle_prompt`, `agent_completed`, `agent_needs_input`, `quota_auto_resume_fired`, `quota_auto_resume_stale` and `quota_auto_resume_disabled`; exit code and stderr are ignored on this event [5]. `UserPromptSubmit` also fires on turns Claude Code starts on its own [5].

**Timer.** No event is documented as firing on a clock or schedule [5]. A hook can repair a schedule only when one of the events above happens, such as a `SessionStart` on resume.

**Injecting a prompt.** A hook can inject text through `hookSpecificOutput.additionalContext`; it is "wrapped in a system reminder" and read on the next model request, not shown as a chat message; capped at 10,000 characters [5]. Events accepting it include SessionStart, UserPromptSubmit, PreToolUse, PostToolUse, Stop and SubagentStop [5]. `asyncRewake` is a command-hook field that "runs in the background and wakes Claude on exit code 2"; the page describes it as waking Claude, but does not explicitly say it starts a turn in an idle session [5]. Hooks do not run in bare mode, including hooks passed with `--settings` [4].

**Compaction.** SessionStart hooks matching `compact` run after compaction and their output is added [14].

## 6. Session discovery and messaging for an external scheduler

**`claude agents --json`.** Prints active sessions as a JSON array; `--all` includes completed background sessions; `--cwd <path>` filters [7]. Fields: `cwd`, `kind` (`interactive` or `background`), `startedAt` always; `id`, `state` (`working`, `blocked`, `done`, `failed`, `stopped`) for background sessions; `pid` and `status` (`busy`, `waiting`, `idle`) while the process is alive; `waitingFor`; `sessionId` and `name` when set [7]. The page recommends `claude agents --json --all` for scripts and says files under `~/.claude/jobs/` are not a stable interface [7]. It names "a status bar, a scheduler, or another Claude session" as readers [7].

**Background sessions.** `claude --bg "<prompt>"` starts a session under a supervisor and returns immediately; `--bg` cannot combine with `-p` [7][11]. `claude --bg --exec 'pytest -x'` runs a shell command as a background job [7]. Background sessions survive closing the terminal and "are also preserved when your machine sleeps"; shutting down or restarting the machine stops them [7]. The supervisor stops a finished or waiting session's process after it has been unattached for about an hour [7]. A pending session-scoped `/loop` wakeup keeps the process alive [7]. Trust of the working directory is required; `--bg` fails with `Workspace not trusted` otherwise [7]. Commands: `claude logs <id>`, `claude stop <id>`, `claude respawn <id>`, `claude rm <id>`, `claude attach <id|name>` [7]. External scheduling of `--bg` launches is not documented [7].

**Cross-session messaging.** Requires Claude Code v2.1.224 or later on macOS and Linux, v2.1.234 or later on Windows [6]. Each session with messaging binds an inbox Unix socket; its path is exported as `CLAUDE_CODE_MESSAGING_SOCKET` and a per-session token as `CLAUDE_CODE_MESSAGING_TOKEN` [6]. A script can post to its own session's socket by sending `{"type":"auth","token":"<token>"}` as the first line, with the message after it; the line is optional on macOS and Linux and required on native Windows [6]. The docs say a session "binds an inbox socket for a `claude -p` session", so a long-running `-p` worker receives messages; bare-mode sessions bind no socket [6]. Delivery to a session on the same machine goes over the socket and never through Anthropic servers [6]. Messages are delivered, held, or refused under `crossSessionInbound` (`accept`, `hold`, `refuse`) [6]. When no setting applies, the default depends on the two sessions' permission-mode classes; a session that bypasses permission prompts holds messages for approval unless the sender identifies as also bypassing [6]. For unverifiable senders, the doc says the message is treated "like any other that asserts no permission class", so a bypassing session holds it [6]. Held messages in `-p` sessions expire after `dialogExpiry`, five minutes by default, unless set to `"never"` [6]. For an unattended worker that must receive messages, the docs recommend `crossSessionInbound` set to `accept` in the worker's `--settings` value [6]. A held-message dialog cannot appear in a `-p` session [6]. Limits: plain text only; same-machine message size is capped at about one million characters; rapid bursts are refused at the sender; at most 50 queued messages for a receiver; at most 100 held messages [6]. A message delivered to an idle session starts a new turn [6]. Whether an external cron job, not a child of the target, may post to the socket is implied by the socket's per-user restriction but is not stated as a supported use [6].

**Remote Control.** Connects claude.ai/code or the Claude mobile app to a session running on your machine; the process runs locally and "your computer has to stay on and the `claude` process has to keep running" [8]. Requirements: Pro, Max, Ultra, Team or Enterprise, with a claude.ai login; API keys are not supported; on Team and Enterprise an Owner enables the toggle [8]. `claude remote-control` starts a server that can run multiple sessions (`--capacity`, default 32; `--spawn same-dir|worktree|session`) [8]. Sessions survive laptop sleep and network drops: "Claude Code reconnects automatically when your machine comes back online" [8]. Stopping the server with Ctrl+C stops the sessions responding remotely; `--continue` or `--session-id` bring them back for about four hours afterwards [8]. Remote Control is not a scheduling primitive and does not document a route for an external program to send prompts; the documented route is cross-session messaging [6][8].

## 7. Agent SDK

**Scheduling.** The Agent SDK overview lists built-in tools, hooks, subagents, MCP, permissions, sessions, skills and plugins; it lists no scheduler, cron or timer facility [9]. The "run programmatically" page describes the SDK as "available as a CLI for scripts and CI/CD, or as Python and TypeScript packages", and says running `-p` is how to drive the loop from other languages [4][9]. The docs do not state "bring your own scheduler" in words; by omission, scheduling is left to the caller, and the Desktop, cloud and GitHub Actions pages are the documented unattended options [3][2][13].

**Authentication caveat.** "Unless previously approved, Anthropic does not allow third party developers to offer claude.ai login or rate limits for their products, including agents built on the Claude Agent SDK" [9]. A package that schedules Agent SDK agents for other people should therefore use API-key authentication, not a subscription login [9].

## 8. Decision table

| Need | Primitive | Main caveat |
| :- | :- | :- |
| Within this session, in N minutes | `CronCreate` one-shot, or a natural-language "remind me in N minutes" [1] | Fires only while the session is running and idle; lost if the session exits without `--resume`; restored on `--resume` if not yet passed [1] |
| Every morning, needs local files | Desktop local scheduled task [3], or `claude -p` from launchd or cron with `--permission-prompts none` and an explicit credential [4][12] | Desktop runs only while the app is open and the computer is awake; one catch-up within seven days [3]; for `-p`, a launchd or cron environment with `ANTHROPIC_API_KEY` overrides the subscription login [12] |
| Every morning, needs no local files | Cloud scheduled task on a schedule trigger [2] | Research preview; one-hour minimum; a fresh clone, not your files; runs count against subscription usage; hourly caps [2] |
| When a GitHub event happens | Cloud scheduled task with a GitHub trigger [2], or a GitHub Actions workflow with `on: pull_request` [13] | GitHub webhook events have hourly caps not stated numerically [2]; the Claude GitHub App must be installed on the repository [2]; Actions needs an API key or OAuth token secret [13] |
| One-off in 10 hours; the laptop may sleep | Cloud one-time schedule [2] | Cannot reach local files; alternatively a Desktop task, but it does not run while the machine sleeps at the time and the one-shot catch-up rule is not explicit for one-offs [3] |

## REFERENCES

[1] [Run prompts on a schedule](https://code.claude.com/docs/en/scheduled-tasks)

[2] [Automate work with scheduled tasks (cloud, formerly routines)](https://code.claude.com/docs/en/routines)

[3] [Schedule recurring tasks in Claude Code Desktop](https://code.claude.com/docs/en/desktop-scheduled-tasks)

[4] [Run Claude Code programmatically (headless)](https://code.claude.com/docs/en/headless)

[5] [Hooks reference](https://code.claude.com/docs/en/hooks)

[6] [Message your other Claude Code sessions](https://code.claude.com/docs/en/cross-session-messaging)

[7] [Agent view (claude agents, background sessions)](https://code.claude.com/docs/en/agent-view)

[8] [Remote Control](https://code.claude.com/docs/en/remote-control)

[9] [Agent SDK overview](https://code.claude.com/docs/en/agent-sdk/overview)

[10] [Tools reference](https://code.claude.com/docs/en/tools-reference)

[11] [CLI reference](https://code.claude.com/docs/en/cli-reference)

[12] [Authentication](https://code.claude.com/docs/en/authentication)

[13] [Claude Code GitHub Actions](https://code.claude.com/docs/en/github-actions)

[14] [Explore the context window (compaction)](https://code.claude.com/docs/en/context-window)
