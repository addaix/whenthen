# whenthen.guards

Guards: checks a job must pass before its task starts, failing closed.

A guard looks at the job and the environment the task would get, and returns the
reason the run must not start (or `None`). `fire()` records a refusal as a
failed run with that reason and starts nothing, so a refused run spends nothing.

The one guard today is `subscription_only`, for jobs that run an agent
(`claude -p`) unwatched. Claude Code uses an API-key route, when one is reachable,
before the subscription login, and each run is then billed per token. The guard
refuses to start while any such route exists, confirms the login with
`claude auth status --json` run under the job’s own environment, and hands the task
an allowlisted environment, so that a key variable invented tomorrow cannot slip
through. It is on by default for a job whose program is `claude`.

```pycon
>>> check_env({'HOME': '/h', 'ANTHROPIC_API_KEY': 'x', 'OPENAI_API_KEY': 'y'})
['ANTHROPIC_API_KEY is set']
>>> sorted(worker_env({'HOME': '/h', 'PATH': '/bin', 'FOO': '1', 'CLAUDE_CODE_OAUTH_TOKEN': 't'}))
['CLAUDE_CODE_OAUTH_TOKEN', 'HOME', 'PATH']
>>> auth_verdict({'authMethod': 'claude.ai', 'subscriptionType': 'max'}, {})
>>> auth_verdict({'authMethod': 'oauth_token'}, {})
'the login is a token (oauth_token) but CLAUDE_CODE_OAUTH_TOKEN is not set: it is not the subscription'
```

### Module Attributes

| [`ROUTE_VARS`](#whenthen.guards.ROUTE_VARS)       | Environment variables that make Claude Code bill an API key or another provider.      |
|-------------------------------------------------------------------|---------------------------------------------------------------------------------------|
| [`ROUTE_PATTERN`](#whenthen.guards.ROUTE_PATTERN)    | A variable named like one Claude Code reads to reach a provider, listed above or not. |
| [`ALLOWED_ENV`](#whenthen.guards.ALLOWED_ENV)      | What a guarded task is allowed to see; everything else is dropped.                    |
| [`ALLOWED_PREFIXES`](#whenthen.guards.ALLOWED_PREFIXES) | whenthen's own variables and the XDG folders.                                         |
| [`AGENT_PROGRAMS`](#whenthen.guards.AGENT_PROGRAMS)   | any of its parts named so.                                                            |
| [`STATUS_TIMEOUT_S`](#whenthen.guards.STATUS_TIMEOUT_S) | Seconds `claude auth status` may take.                                                |

### Functions

| [`auth_verdict`](#whenthen.guards.auth_verdict)(status, env)                         | Why `claude auth status --json` does not show the subscription (`None`: it does).                          |
|----------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------|
| [`check_env`](#whenthen.guards.check_env)(env)                                    | The route variables set in `env`, as reasons (empty when there are none).                                  |
| [`check_files`](#whenthen.guards.check_files)(env, cwd, \*[, managed])              | Routes configured in Claude Code's own files: settings (user, managed, project) and the stored key.        |
| [`claude_status`](#whenthen.guards.claude_status)(env, cwd, \*[, program])            | `claude auth status --json` run under `env`; `{}` when it cannot be read.                                  |
| [`is_agent`](#whenthen.guards.is_agent)(task)                                    | Whether the command runs an agent: any part of it is named `claude` (`env claude -p`, `timeout 9 claude`). |
| [`is_route`](#whenthen.guards.is_route)(name)                                    | Whether an environment variable name is an API-key (or other provider) route.                              |
| [`job_env`](#whenthen.guards.job_env)(job, env)                                 | The environment the job's task gets: `env`, cut to the allowlist when the guard is on.                     |
| [`refusal`](#whenthen.guards.refusal)(job, env, \*[, status])                   | The reason the job may not start, or `None` (also when the job has no such policy).                        |
| [`require_subscription`](#whenthen.guards.require_subscription)(env, \*[, cwd, status, ...]) | Why this `env` may not run an agent on the subscription, or `None` when it may.                            |
| [`wants_subscription_only`](#whenthen.guards.wants_subscription_only)(job)                      | The job's `subscription_only` policy: its own value, else on for an agent.                                 |
| [`worker_env`](#whenthen.guards.worker_env)(env, \*[, extra])                      | `env` cut down to the allowlist: a variable not named there never reaches the task.                        |

### whenthen.guards.AGENT_PROGRAMS *= ('claude', 'claude-code')*

any of its parts named so.

* **Type:**
  The words that make a command an agent run, for the default

### whenthen.guards.ALLOWED_ENV *= ('HOME', 'USER', 'LOGNAME', 'SHELL', 'LANG', 'LC_ALL', 'TMPDIR', 'PATH', 'TERM', 'CLAUDE_CODE_OAUTH_TOKEN', 'CLAUDE_CONFIG_DIR', 'GH_TOKEN', 'GITHUB_TOKEN')*

What a guarded task is allowed to see; everything else is dropped.

### whenthen.guards.ALLOWED_PREFIXES *= ('WHENTHEN_', 'XDG_')*

whenthen’s own variables and the XDG folders.

* **Type:**
  Allowed by prefix

### whenthen.guards.ROUTE_PATTERN *= re.compile('^(ANTHROPIC_.\*(KEY|TOKEN|URL|BEARER|FOUNDRY).\*|CLAUDE_CODE_USE_.\*|AWS_BEARER_TOKEN_BEDROCK)$')*

A variable named like one Claude Code reads to reach a provider, listed above or not.
Other keys (an MCP server’s, another provider’s) are not routes: the allowlist drops them.

### whenthen.guards.ROUTE_VARS *= ('ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_BASE_URL', 'CLAUDE_CODE_USE_BEDROCK', 'CLAUDE_CODE_USE_VERTEX', 'CLAUDE_CODE_USE_FOUNDRY')*

Environment variables that make Claude Code bill an API key or another provider.

### whenthen.guards.STATUS_TIMEOUT_S *= 30*

Seconds `claude auth status` may take.

### whenthen.guards.auth_verdict(status, env)

Why `claude auth status --json` does not show the subscription (`None`: it does).

`ANTHROPIC_AUTH_TOKEN` and `CLAUDE_CODE_OAUTH_TOKEN` both report
`oauth_token`, so a token login counts only when the environment holds the
latter (the former is refused by [`check_env()`](#whenthen.guards.check_env)).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.guards.check_env(env)

The route variables set in `env`, as reasons (empty when there are none).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.guards.check_files(env, cwd, `*`, managed=None)

Routes configured in Claude Code’s own files: settings (user, managed, project) and the stored key.

The folder is `CLAUDE_CONFIG_DIR` when the job sets it, else `~/.claude`; a
project is the job’s folder, which is `$HOME` when it has none (as `run_command`).
A file that is there but unreadable is a reason too: what it sets is unknown.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.guards.claude_status(env, cwd, `*`, program=None)

`claude auth status --json` run under `env`; `{}` when it cannot be read.

`program` is the `claude` to ask; by default the one on the job’s `PATH`. It is
never the job’s own program, which may be a script that does something else.

* **Return type:**
  [`Mapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Mapping)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.guards.is_agent(task)

Whether the command runs an agent: any part of it is named `claude` (`env claude -p`, `timeout 9 claude`).

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### whenthen.guards.is_route(name)

Whether an environment variable name is an API-key (or other provider) route.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### whenthen.guards.job_env(job, env)

The environment the job’s task gets: `env`, cut to the allowlist when the guard is on.

What the job was configured with on purpose (its `env` and `env_file`) is kept.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.guards.refusal(job, env, `*`, status=None)

The reason the job may not start, or `None` (also when the job has no such policy).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.guards.require_subscription(env, \*, cwd=None, status=<function claude_status>, managed=None)

Why this `env` may not run an agent on the subscription, or `None` when it may.

`status` (default: run `claude auth status --json`) is the seam for tests and
for another agent’s login check; `managed` the places managed settings live.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.guards.wants_subscription_only(job)

The job’s `subscription_only` policy: its own value, else on for an agent.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### whenthen.guards.worker_env(env, `*`, extra=())

`env` cut down to the allowlist: a variable not named there never reaches the task.

`extra` names variables the job was configured with on purpose; a route is never
kept, whoever asked.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]
