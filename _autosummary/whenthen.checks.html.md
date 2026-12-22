# whenthen.checks

Checks: asking a job’s condition, and remembering what it answered.

A job with `--when "<command>"` runs when that command’s answer turns from no to yes.
The tick only starts `whenthen check <job>` in a process of its own ([`look()`](#whenthen.checks.look)), so
a check that hangs holds up no other job. The look writes the answer in the job’s state,
and the next tick finds the change there, as it finds a time that has come
([`whenthen.triggers.due()`](whenthen.triggers.html.md#whenthen.triggers.due)).

The exit status is the answer, as for `test`, `grep -q` and `git diff --quiet`: 0
is yes, 1 is no. Anything else (another status, a program that cannot start, the time
limit) is *unknown*, which is neither: the last answer stands, nothing is run, and
`whenthen status` says so when it goes on.

```pycon
>>> answer_of("ok", 0), answer_of("failed", 1), answer_of("failed", 2), answer_of("timeout", None)
(True, False, None, None)
```

### Module Attributes

| [`UNKNOWN_IN_A_ROW`](#whenthen.checks.UNKNOWN_IN_A_ROW)   | Looks in a row without an answer before `status` calls it a problem.               |
|---------------------------------------------------------------------|------------------------------------------------------------------------------------|
| [`MAX_OUTPUT_BYTES`](#whenthen.checks.MAX_OUTPUT_BYTES)   | How much of a check's output is kept while it runs (only its end is ever shown).   |
| [`LOST_LOOK_S`](#whenthen.checks.LOST_LOOK_S)        | Seconds past its time limit after which a look that never reported is called lost. |

### Functions

| [`answer_of`](#whenthen.checks.answer_of)(status, code)       | Yes, no, or unknown (`None`), from how the check's command ended.                         |
|--------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------|
| [`ask`](#whenthen.checks.ask)(job)                      | Run the job's check once; its answer, and for an unknown one, why.                        |
| [`look`](#whenthen.checks.look)(name, \*[, root, now])   | Ask job `name`'s check once and remember the answer; one look at a time.                  |
| [`problem`](#whenthen.checks.problem)(job, \*, now[, root]) | What is wrong with the job's check, for `status`; `None` when it answers.                 |
| [`summary`](#whenthen.checks.summary)(job, \*[, root])      | What a person asks about a check: the command, its last answer and when, the last change. |

### whenthen.checks.LOST_LOOK_S *= 120*

Seconds past its time limit after which a look that never reported is called lost.

### whenthen.checks.MAX_OUTPUT_BYTES *= 1000000*

How much of a check’s output is kept while it runs (only its end is ever shown).

### whenthen.checks.UNKNOWN_IN_A_ROW *= 3*

Looks in a row without an answer before `status` calls it a problem.

### whenthen.checks.answer_of(status, code)

Yes, no, or unknown (`None`), from how the check’s command ended.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.checks.ask(job)

Run the job’s check once; its answer, and for an unknown one, why.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`bool`](https://docs.python.org/3/builtins/functions.html#bool) | [`None`](https://docs.python.org/3/builtins/constants.html#None), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.checks.look(name, `*`, root=None, now=None)

Ask job `name`’s check once and remember the answer; one look at a time.

The answer is dropped when the job was changed, paused or removed while the check
ran: it is not the answer to what the job asks now.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.checks.problem(job, `*`, now, root=None)

What is wrong with the job’s check, for `status`; `None` when it answers.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.checks.summary(job, `*`, root=None)

What a person asks about a check: the command, its last answer and when, the last change.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]
