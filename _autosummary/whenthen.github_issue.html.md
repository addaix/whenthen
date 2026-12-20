# whenthen.github_issue

A report command: one GitHub issue per failing job, closed when the job works again.

Set it as the installation’s `on-failure` command:

```default
whenthen on-failure --command "{python} -m whenthen.github_issue" --confirmed-by me
```

It reads what happened from the environment [`whenthen.alerts`](whenthen.alerts.html.md#module-whenthen.alerts) gives it and talks
to GitHub through the `gh` command, which must be signed in for the user the clock
runs as.

- `failing`: opens an issue in the job’s repository (`--owner-repo` on the job,
  else `--repo` here), or adds a comment when the job’s issue is already open.
- `recovered`, `removed`: comments on that issue and closes it.

The issue is found again by a hidden marker in its body, made of the job’s name and
the installation’s random id, so running the command twice for the same event changes
nothing the second time, and two machines with a job of the same name keep two issues.

**What is written.** The job’s name, its schedule, the status and the number of failed
runs. Never the command line, a path or the machine’s name. The last line of the
job’s log (and why a run was refused, when there is no log) is included only when the repository is private (`--last-line`), and
`--if-public owner/name` sends the report for a public repository to another one
instead, with the declared repository named in the title.

A trial (`WHENTHEN_TRIAL=1`, from `whenthen report <job> --event ...`) reads and
writes nothing on GitHub beyond looking up the repository and the job’s issue: it
prints what it would do.

Exit status: 0 when done or when there was nothing to do, 1 when `gh` failed (the
tick tries again later), 2 when it was not started by whenthen.

```pycon
>>> marker('nightly', installation='ab12cd34ef')
'<!-- whenthen: job=nightly installation=ab12cd34ef -->'
```

### Module Attributes

| [`GH_TIMEOUT_S`](#whenthen.github_issue.GH_TIMEOUT_S)    | Seconds one `gh` call may take.                               |
|------------------------------------------------------------------|---------------------------------------------------------------|
| [`MAX_ISSUES_READ`](#whenthen.github_issue.MAX_ISSUES_READ) | Open issues by the signed-in user read to find a job's issue. |

### Functions

| [`event_from_environment`](#whenthen.github_issue.event_from_environment)(env)               | The event the report command was started for, read from `WHENTHEN_*`.     |
|--------------------------------------------------------------------------------------------|---------------------------------------------------------------------------|
| [`find_issue`](#whenthen.github_issue.find_issue)(repo, mark, \*, gh)            | The open issue in `repo` whose body carries `mark`, with its comments.    |
| [`main`](#whenthen.github_issue.main)([argv, env, gh])                     | The command: read the event from the environment, write it to GitHub.     |
| [`marker`](#whenthen.github_issue.marker)(job, \*, installation)             | The hidden line that marks a job's issue.                                 |
| [`report`](#whenthen.github_issue.report)(event, \*[, repo, if_public, ...]) | Bring GitHub in line with `event`; return one line saying what was done.  |
| [`run_gh`](#whenthen.github_issue.run_gh)(\*args[, input])                   | Run `gh` and return `(exit status, stdout or the error text)`.            |
| [`streak_marker`](#whenthen.github_issue.streak_marker)(since)                      | The hidden line that marks what was written about one streak of failures. |
| [`visibility`](#whenthen.github_issue.visibility)(repo, \*, gh)                  | `PUBLIC`, `PRIVATE` or `INTERNAL`; `None` when GitHub did not say.        |

### Exceptions

| [`GhError`](#whenthen.github_issue.GhError)   | `gh` could not do what was asked.   |
|------------------------------------------------------------|-------------------------------------|

### whenthen.github_issue.GH_TIMEOUT_S *= 20*

Seconds one `gh` call may take. A report makes five calls at most, which must
fit in the report’s own timeout (two minutes unless set otherwise).

### *exception* whenthen.github_issue.GhError

Bases: [`RuntimeError`](https://docs.python.org/3/builtins/exceptions.html#RuntimeError)

`gh` could not do what was asked.

### whenthen.github_issue.MAX_ISSUES_READ *= 300*

Open issues by the signed-in user read to find a job’s issue.

### whenthen.github_issue.event_from_environment(env)

The event the report command was started for, read from `WHENTHEN_*`.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.github_issue.find_issue(repo, mark, `*`, gh)

The open issue in `repo` whose body carries `mark`, with its comments.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.github_issue.main(argv=None, \*, env=None, gh=<function run_gh>)

The command: read the event from the environment, write it to GitHub.

* **Return type:**
  [`int`](https://docs.python.org/3/builtins/functions.html#int)

### whenthen.github_issue.marker(job, `*`, installation)

The hidden line that marks a job’s issue.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.github_issue.report(event, \*, repo=None, if_public=None, last_line='private', gh=<function run_gh>)

Bring GitHub in line with `event`; return one line saying what was done.

`event` has `event`, `job`, `status`, `streak`, `since`, `last_line`,
`when`, `owner_repo`, `installation` and `trial` (see
[`event_from_environment()`](#whenthen.github_issue.event_from_environment)). With `trial` set, nothing is written: the line
says what would be.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.github_issue.run_gh(\*args, input=None)

Run `gh` and return `(exit status, stdout or the error text)`. The one outside contact.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`int`](https://docs.python.org/3/builtins/functions.html#int), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.github_issue.streak_marker(since)

The hidden line that marks what was written about one streak of failures.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.github_issue.visibility(repo, `*`, gh)

`PUBLIC`, `PRIVATE` or `INTERNAL`; `None` when GitHub did not say.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)
