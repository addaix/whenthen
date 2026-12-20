# whenthen.risk

A risk floor: mark the commands that change things, so that no job is added unasked.

The skill tells an agent to show the person the exact command, and get a yes, before
scheduling anything that sends, publishes, spends, deploys or deletes. This is the part
of that rule code can enforce without the agent’s goodwill: a deterministic classifier
over the command’s argv. `whenthen add` refuses a marked job unless it is given
`--confirmed-by <who>`, and records who confirmed it and why it was marked. What is
recorded is what the caller said: it is a speed bump that makes the agent stop and ask,
not proof that a person did.

It is a **floor, not a verdict**: a command that is not marked is not thereby safe (a
program can do anything), and the skill’s rule still applies. Marked always: a stored
script, a `--call` (it runs a Python function), an agent run, inline code (`bash -c`,
`python -c`, `perl -e`), any shell given a file. A stronger reviewer (a model, say)
is *added* to the floor: `add(reviewer=...)` takes a function from a task to more
reasons, and cannot remove the built-in ones.

A person’s own rules live in `risk.json` in the data root:

```default
{"deny": ["terraform", "gh issue"], "allow": ["rsync", "git push"]}
```

An entry is a program (`rsync`) or a program and the words that follow it
(`gh issue`). `deny` marks, `allow` unmarks what the built-in rules mark \*for that
program\*, and `deny` wins. A file that is there but is not valid is an error, never
silently no rules.

```pycon
>>> classify({'argv': ['/usr/bin/rm', '-rf', 'x']})
['deletes files (rm)']
>>> classify({'argv': ['/usr/bin/env', '-u', 'HOME', 'git', '-C', 'x', 'push']})
['publishes or sends (git push)']
>>> classify({'argv': ['/usr/bin/python3', '-m', 'mypkg', 'sync']})
[]
```

### Module Attributes

| [`RULES_FILE`](#whenthen.risk.RULES_FILE)   | The file in the data root that holds a person's own `allow` and `deny` rules.                                                         |
|---------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------|
| [`BUILTIN`](#whenthen.risk.BUILTIN)      | why a command is marked, and for each program the phrases that earn it (words that follow the program; `()` means the program alone). |
| [`SHELLS`](#whenthen.risk.SHELLS)       | marked when given a command line or a file.                                                                                           |
| [`INLINE`](#whenthen.risk.INLINE)       | Interpreters, with the flags that give them code inline.                                                                              |
| [`WRAPPERS`](#whenthen.risk.WRAPPERS)     | every part after them is looked at as a possible start of the wrapped command.                                                        |

### Functions

| [`classify`](#whenthen.risk.classify)(task, \*[, rules_])       | Why this task needs a person's confirmation: a list of reasons, empty when it is unmarked.         |
|-------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------|
| [`review`](#whenthen.risk.review)(task, \*[, root, reviewer]) | The reasons for `task`: the floor under the person's rules, plus `reviewer`'s.                     |
| [`rules`](#whenthen.risk.rules)([root])                      | The person's `allow` and `deny` lists; empty when there is no file, an error when it is not valid. |

### Exceptions

| [`RiskError`](#whenthen.risk.RiskError)   | The person's rules file cannot be read.   |
|--------------------------------------------------------------|-------------------------------------------|

### whenthen.risk.BUILTIN *: [dict](https://docs.python.org/3/builtins/stdtypes.html#dict)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [dict](https://docs.python.org/3/builtins/stdtypes.html#dict)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), ...]]]* *= {'deletes files': {'agent-trash': (), 'dd': (), 'git': ('clean',), 'mkfs': (), 'rm': (), 'rmdir': (), 'shred': (), 'trash': (), 'truncate': (), 'unlink': ()}, 'publishes or sends': {'aws': (), 'az': (), 'cargo': ('publish', 'yank'), 'docker': ('push',), 'fly': (), 'flyctl': (), 'gcloud': (), 'gh': ('issue close', 'issue comment', 'issue create', 'issue edit', 'issue delete', 'issue reopen', 'pr merge', 'pr create', 'pr comment', 'pr close', 'pr edit', 'pr review', 'release create', 'release delete', 'release edit', 'release upload', 'repo create', 'repo delete', 'repo edit', 'repo rename', 'repo archive', 'workflow run', 'gist create', 'gist delete', 'secret', 'variable', 'label create', 'label delete'), 'git': ('push',), 'hatch': ('publish',), 'kubectl': ('apply', 'delete', 'replace', 'patch', 'scale', 'rollout'), 'mail': (), 'msmtp': (), 'mutt': (), 'netlify': (), 'npm': ('publish', 'unpublish', 'deprecate'), 'pnpm': ('publish',), 'sendmail': (), 'stripe': (), 'terraform': ('apply', 'destroy'), 'tofu': ('apply', 'destroy'), 'twine': (), 'uv': ('publish',), 'vercel': (), 'yarn': ('publish',)}, 'runs commands elsewhere or as another user': {'doas': (), 'launchctl': (), 'nc': (), 'ncat': (), 'osascript': (), 'ssh': (), 'su': (), 'sudo': (), 'telnet': ()}}*

why a command is marked, and for each program the phrases that earn
it (words that follow the program; `()` means the program alone).

* **Type:**
  Built-in rules

### whenthen.risk.INLINE *: [dict](https://docs.python.org/3/builtins/stdtypes.html#dict)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), ...]]* *= {'bun': ('-e', '-p', '--eval', '--print'), 'deno': ('eval',), 'lua': ('-e', '-'), 'node': ('-e', '-p', '--eval', '--print', '-'), 'nu': ('-c',), 'osascript': ('-e',), 'perl': ('-e', '-E', '-'), 'php': ('-r',), 'pwsh': ('-c', '-command', '-encodedcommand'), 'pypy': ('-c', '-'), 'python': ('-c', '-'), 'python3': ('-c', '-'), 'rscript': ('-e',), 'ruby': ('-e', '-')}*

Interpreters, with the flags that give them code inline.

### whenthen.risk.RULES_FILE *= 'risk.json'*

The file in the data root that holds a person’s own `allow` and `deny` rules.

### *exception* whenthen.risk.RiskError

Bases: [`WhenthenError`](whenthen.errors.html.md#whenthen.errors.WhenthenError), [`ValueError`](https://docs.python.org/3/builtins/exceptions.html#ValueError)

The person’s rules file cannot be read.

### whenthen.risk.SHELLS *= ('sh', 'bash', 'zsh', 'dash', 'fish', 'ksh', 'csh', 'tcsh')*

marked when given a command line or a file.

* **Type:**
  Programs that run what they are given

### whenthen.risk.WRAPPERS *= ('env', 'nice', 'nohup', 'timeout', 'caffeinate', 'command', 'exec', 'time', 'xargs', 'flock', 'watch', 'setsid', 'stdbuf', 'ionice', 'sudo', 'doas', 'busybox', 'uv', 'uvx', 'npx', 'pipx', 'arch', 'chrt', 'unbuffer', 'script')*

every part after
them is looked at as a possible start of the wrapped command.

* **Type:**
  Programs that run another program given after their own options

### whenthen.risk.classify(task, `*`, rules_=None)

Why this task needs a person’s confirmation: a list of reasons, empty when it is unmarked.

Marked: a command, or one it wraps (`env`, `timeout`, `sudo`, `xargs`,
`find -exec`…), that deletes, publishes, sends, spends, runs code inline or runs
elsewhere; a stored script; a `--call`; an agent run. `rules_` is the person’s
`allow`/`deny` (see [`rules()`](#whenthen.risk.rules)).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.risk.review(task, `*`, root=None, reviewer=None)

The reasons for `task`: the floor under the person’s rules, plus `reviewer`’s.

`reviewer` (a function from the task to more reasons: the seam for a stronger,
model-backed review) is added to the floor and cannot take any of it away.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.risk.rules(root=None)

The person’s `allow` and `deny` lists; empty when there is no file, an error when it is not valid.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]]
