# whenthen.agents

Agent tasks: a headless agent run described by what matters, not by a hand-built command line.

`whenthen add --agent "<prompt>"` builds the command for one agent program (a *runner*,
one entry in [`RUNNERS`](#whenthen.agents.RUNNERS); the first is `claude -p`) with defaults that are safe
unattended: a permission mode that denies instead of asking, an explicit read-only tool
allowlist, a spend cap and a time limit. The task is stored as the ordinary command it
builds (so the tick, the guards and the risk floor see what will run), marked with
`task["agent"]` so that a finished run’s result is read into its run record.

What a measured run does (Claude Code 2.1.x, one trivial prompt, 6 Dec 2026):

- `--output-format json` prints one JSON object on standard output with `type:
  "result"`, `is_error`, `subtype`, `terminal_reason`, `num_turns`,
  `total_cost_usd` and, when it finished, `result` (the final message).
- At the spend cap the run ends with `is_error: true`, `subtype:
  "error_max_budget_usd"` and exit status 1. The cap is checked after a turn, so a run
  can spend more than it (0.27 USD against a cap of 0.01, and 1.85 USD against a cap of 1 on another run): it is a brake, not a limit.
- `--allowedTools` only *adds* permissions: with an allow rule such as `Bash(**)` in
  the user’s settings, a run started with `--allowedTools Read` still ran a shell
  command (measured). What restricts the run is `--tools` (the built-in tools that
  exist at all) together with `--strict-mcp-config` (no connector servers): with both,
  the agent reported it had no shell and only `Read`. So both are always passed.
- `--allowedTools "Bash(git status)"` with `--tools Bash` still let a run use any
  shell command while the user’s settings held `Bash(**)`: the pattern does not narrow
  what a user rule allows. With `--setting-sources project` (user settings, their hooks
  and their rules are not read) the same run was refused `ls` and the refusal is in
  `permission_denials`. `--disable-slash-commands` drops skills. Settings of the
  job’s own working folder still apply, as they do for the owner there.
- A trivial prompt cost about 0.3 to 0.4 USD at list price, mostly the start-up context
  (on a subscription this is allowance, not a bill).

Which credential pays is not a field of the task: the `subscription_only` guard
([`whenthen.guards`](whenthen.guards.html.md#module-whenthen.guards)) is on for every agent job and refuses to start while an API key
could be used.

```pycon
>>> argv = claude_argv('summarise the inbox', tools=['Read'], budget_usd=0.5, program='claude')
>>> argv[:4], argv[argv.index('--allowedTools') + 1], argv[argv.index('--tools') + 1]
(['claude', '-p', 'summarise the inbox', '--output-format'], 'Read', 'Read')
>>> '--strict-mcp-config' in argv
True
>>> read_result('noise\n{"type": "result", "is_error": false, "result": "done", "total_cost_usd": 0.1, "num_turns": 2}')['message']
'done'
```

### Module Attributes

| [`DFLT_TOOLS`](#whenthen.agents.DFLT_TOOLS)        | read-only ones.                                                                               |
|--------------------------------------------------------------------|-----------------------------------------------------------------------------------------------|
| [`DFLT_BUDGET_USD`](#whenthen.agents.DFLT_BUDGET_USD)   | The spend cap of a job that names none, in dollars at list price.                             |
| [`DFLT_TIMEOUT_S`](#whenthen.agents.DFLT_TIMEOUT_S)    | The time limit of an agent job that names none, in seconds.                                   |
| [`MAX_MESSAGE_CHARS`](#whenthen.agents.MAX_MESSAGE_CHARS) | The longest final message kept in a run record, in characters.                                |
| [`UNATTENDED_MODES`](#whenthen.agents.UNATTENDED_MODES)  | `--permission-mode` values under which a tool that is not allowed is denied, not asked about. |
| [`RUNNERS`](#whenthen.agents.RUNNERS)           | The agent programs a task can name, by the name stored in `task["agent"]["runner"]`.          |

### Functions

| [`build`](#whenthen.agents.build)(prompt, \*[, runner, tools, ...])           | `(argv, marker)`: the command for a prompt, and what to put under `task["agent"]`.                            |
|----------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------|
| [`claude_argv`](#whenthen.agents.claude_argv)(prompt, \*[, tools, budget_usd, ...]) | The `claude -p` command for `prompt`: JSON output, deny-by-default, an allowlist and a cap.                   |
| [`claude_one_run`](#whenthen.agents.claude_one_run)(argv)                              | The command for one run, with a session id chosen before it starts.                                           |
| [`current`](#whenthen.agents.current)(task)                                     | The task with its command rebuilt to today's safe defaults (a task that is not an agent's is returned as is). |
| [`one_run`](#whenthen.agents.one_run)(task)                                     | `(task, facts)` for a single run of `task`; a task that is not an agent's is returned as is.                  |
| [`read_result`](#whenthen.agents.read_result)(text)                                 | The result object a run printed: its message (cut), cost, turns, and how it ended.                            |
| [`read_run`](#whenthen.agents.read_run)(task, log_text)                          | The result of a finished agent run, read from its log; `None` for a task that is not an agent's.              |
| [`split_tools`](#whenthen.agents.split_tools)(text)                                 | `Read,Bash(git log:*, x)` -> `['Read', 'Bash(git log:*, x)']`: commas inside parentheses stay.                |

### Classes

| [`Runner`](#whenthen.agents.Runner)(argv, result[, one_run])   | One agent program: how its command is built, and how its output is read.   |
|------------------------------------------------------------------------------------|----------------------------------------------------------------------------|

### Exceptions

| [`AgentError`](#whenthen.agents.AgentError)   | An agent task cannot be built.   |
|---------------------------------------------------------------|----------------------------------|

### *exception* whenthen.agents.AgentError

Bases: [`WhenthenError`](whenthen.errors.html.md#whenthen.errors.WhenthenError), [`ValueError`](https://docs.python.org/3/builtins/exceptions.html#ValueError)

An agent task cannot be built.

### whenthen.agents.DFLT_BUDGET_USD *= 2.0*

The spend cap of a job that names none, in dollars at list price.

### whenthen.agents.DFLT_TIMEOUT_S *= 1800*

The time limit of an agent job that names none, in seconds.

### whenthen.agents.DFLT_TOOLS *= ('Read', 'Grep', 'Glob')*

read-only ones.

* **Type:**
  Tools an agent job may use unless the job names others

### whenthen.agents.MAX_MESSAGE_CHARS *= 4000*

The longest final message kept in a run record, in characters.

### whenthen.agents.RUNNERS *: [dict](https://docs.python.org/3/builtins/stdtypes.html#dict)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [Runner](#whenthen.agents.Runner)]* *= {'claude': Runner(argv=<function claude_argv>, result=<function read_result>, one_run=<function claude_one_run>)}*

The agent programs a task can name, by the name stored in `task["agent"]["runner"]`.

### *class* whenthen.agents.Runner(argv, result, one_run=<function Runner.<lambda>>)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One agent program: how its command is built, and how its output is read.

`argv` builds the stored command (it is passed the job’s `name`); `one_run`
turns it into the command of a single run and says what to record before it starts.

### whenthen.agents.UNATTENDED_MODES *= ('dontAsk',)*

`--permission-mode` values under which a tool that is not allowed is denied, not asked about.

### whenthen.agents.build(prompt, `*`, runner='claude', tools=None, budget_usd=None, model=None, name=None)

`(argv, marker)`: the command for a prompt, and what to put under `task["agent"]`.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]]

### whenthen.agents.claude_argv(prompt, `*`, tools=('Read', 'Grep', 'Glob'), budget_usd=2.0, model=None, name=None, program=None)

The `claude -p` command for `prompt`: JSON output, deny-by-default, an allowlist and a cap.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.agents.claude_one_run(argv)

The command for one run, with a session id chosen before it starts.

A run stopped before it prints a result can then still be found and resumed.

```pycon
>>> argv, facts = claude_one_run(['claude', '-p', 'x'])
>>> argv[-2:] == ['--session-id', facts['session_id']]
True
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]]

### whenthen.agents.current(task)

The task with its command rebuilt to today’s safe defaults (a task that is not an agent’s is returned as is).

The prompt, tools, spend cap, model and session name are read back from the command stored when the job
was added, so a fix to the defaults reaches jobs added before it. The program’s path is kept.
A command that cannot be rebuilt (tools refused today) comes back with `refused`, the
reason [`whenthen.core.fire()`](whenthen.core.html.md#whenthen.core.fire) records instead of running it.

* **Return type:**
  [`Mapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Mapping)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.agents.one_run(task)

`(task, facts)` for a single run of `task`; a task that is not an agent’s is returned as is.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`Mapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Mapping)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)], [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]]

### whenthen.agents.read_result(text)

The result object a run printed: its message (cut), cost, turns, and how it ended.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.agents.read_run(task, log_text)

The result of a finished agent run, read from its log; `None` for a task that is not an agent’s.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.agents.split_tools(text)

`Read,Bash(git log:*, x)` -> `['Read', 'Bash(git log:*, x)']`: commas inside parentheses stay.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]
