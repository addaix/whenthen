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
