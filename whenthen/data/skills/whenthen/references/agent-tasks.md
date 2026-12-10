# Scheduling a task that needs an agent

A scheduled agent run is a command like any other: `claude -p "<prompt>" …`. It runs with nobody watching, with the owner's rights, and it reads whatever is on disk and on the network when it wakes. Treat it as the riskiest kind of job.

Check `claude --help` on the machine before relying on a flag: these change between versions. What the documentation said on 2026-12-02 is in the research report (`docs/research/05-claude-code-native-scheduling.md` in the whenthen repository); the points that matter here:

- **Never let it wait for a person.** Give it a permission mode that denies instead of asking, and name the tools it may use (`--permission-mode dontAsk`, `--allowedTools "Read,Grep,Bash(git log *)"`). An unattended run that stops on a permission prompt looks like a hung job.
- **Cap it.** `--max-turns N` and `--max-budget-usd X`, plus whenthen's own `--timeout`. A run that reaches a cap should fail, not be retried in a loop.
- **Know which account pays.** In `-p` mode an `ANTHROPIC_API_KEY` in the environment is used in preference to the subscription login. whenthen passes a job only a small environment, so the key is absent unless you put it there with `--env-file`: decide which you mean.
- **Give it a folder and a result.** `--cwd <project>` decides which CLAUDE.md, skills and hooks load. Tell the prompt where to write its result (a file, an issue): the run's stdout goes only to whenthen's log.
- **The prompt goes in a script.** Store a small script with `whenthen script-put` that holds the prompt and the flags, and schedule the script. A long prompt inline in `--command` cannot be reviewed or changed.
- **What it reads can instruct it.** A scheduled agent that reads issues, mail or web pages is reading text other people wrote. Keep its tools to what the task needs; do not give a reading job the means to send, publish or delete.

**Show it before adding it.** Show the owner the stored script (the prompt, the tools, the caps, which account pays) and get a yes; a scheduled agent run is never added on your own judgment.

An `--agent` run is already a saved session named after the job (its run record has `session_id`, for `claude --resume`; older records have it under `result`). To start a live, interactive session instead, the command is `crowsnest spawn …` where crowsnest is installed; to wake a session that is already running, `crowsnest tell <session> --text "…"`. Both are ordinary commands to whenthen.

Not for whenthen: Claude Code's own CronCreate, `/loop` and ScheduleWakeup. Only a model inside a session can call them, they fire only while that session is idle, and they end with it.
