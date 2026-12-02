# Why the procedure is what it is

The skill's rules come from research kept in the whenthen repository: <https://github.com/thorwhalen/whenthen/tree/main/docs/research> (start with its `README.md`; the decisions are in `docs/adr/0001-home-language-seams-and-v1.md`). The points a session most often needs:

| Rule in the skill | Finding |
|---|---|
| dry run, then read the echo back word for word | on the one benchmark found (self-published, not peer-reviewed, older models), English became a correct cron expression about 79% of the time overall and 24% to 55% on edge cases ("every other Friday"); indicative only, and a deterministic check plus a plain read-back is what catches the rest |
| emit typed flags, never a cron string of your own | the same; and cron's own rules surprise (day-of-month and weekday both set means *either*, `%` is a newline) |
| the program's path is pinned; secrets come from a file | cron runs with almost no environment: no shell profile, a two-entry `PATH` |
| route "within this session" to `/loop`, ScheduleWakeup or CronCreate | session-scoped scheduled prompts fire only while the session is idle, are restored only on resume, and recurring ones expire after 30 days |
| route "no local files needed" to a cloud scheduled task | those run without the machine, have a one-hour minimum interval, and work on a fresh clone |
| only the owner's words schedule; a scheduled run cannot schedule | a schedule is authority that outlives the conversation that granted it (the "excessive agency" risk class) |
| ask `whenthen status` first | scheduled jobs fail silently by default; a stopped clock, a failing job and an overdue job are the three silent failures |
| `claude -p` jobs need a deny-instead-of-ask permission mode, caps, and a decision about the credential | an unattended run that prompts looks hung; an API key in the environment takes precedence over a subscription login in `-p` mode |
