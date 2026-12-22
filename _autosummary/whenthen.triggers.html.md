# whenthen.triggers

Triggers: the “when” of a job, as plain data, and the maths that says when it is due.

A trigger is a JSON-ready dict with a `kind`. Three kinds are about time:

- `{"kind": "at", "at": "2026-12-03T07:00:00+01:00"}`: once, at an instant.
- `{"kind": "every", "seconds": 1800, "anchor": "<instant>"}`: at `anchor` plus
  each multiple of `seconds`.
- `{"kind": "calendar", "times": ["07:00"], "weekdays": ["mon", ...] | None,
  "days": [1, 15] | None, "months": [1, ...] | None, "tz": "Europe/Paris" | None}`:
  at those wall-clock times on the days that match.

and one is not: `{"kind": "event", "event": "build.finished"}` (with `source` and
`subject` patterns when it is choosy), due when something outside sent such an event
([`whenthen.core.emit()`](whenthen.core.html.md#whenthen.core.emit)), and run too when something outside calls `fire`.

The last kind is a condition whenthen asks about itself: `{"kind": "check", "check":
<a command task>, "every_s": 300, "timeout_s": 30}`. It is
due once each time the answer turns from no to yes, never again while it stays yes.

Everything here is pure: no clock is read, no file is touched. A caller passes the
instants and the remembered state in. That is what lets [`whenthen.core.tick()`](whenthen.core.html.md#whenthen.core.tick)
derive “what is due” from the records alone. The tick asks one question of a
trigger, [`due()`](#whenthen.triggers.due), and knows nothing about instants; each kind answers it through
its [`Kind`](#whenthen.triggers.Kind) in [`KINDS`](#whenthen.triggers.KINDS). A condition that is not a time is a new entry
there, with its own key and its own state.

The model never stores a cron string. A cron expression is accepted as input
([`parse_cron()`](#whenthen.triggers.parse_cron)) and turned into the calendar form, because the calendar form
can be read back to a person in plain words and checked.

### Module Attributes

| [`MIN_EVERY_SECONDS`](#whenthen.triggers.MIN_EVERY_SECONDS)    | The smallest interval an `every` trigger may have.                                   |
|-----------------------------------------------------------------------|--------------------------------------------------------------------------------------|
| [`MAX_CHECK_DAYS`](#whenthen.triggers.MAX_CHECK_DAYS)       | a hundred years.                                                                     |
| [`DFLT_CHECK_EVERY_S`](#whenthen.triggers.DFLT_CHECK_EVERY_S)   | How often a check is asked, and how long it may take, unless the job says otherwise. |
| [`LOOK_SLACK_S`](#whenthen.triggers.LOOK_SLACK_S)         | ticks are a minute apart, give or take a few seconds.                                |
| [`ANSWERS`](#whenthen.triggers.ANSWERS)              | A check's answer in words; `None` is "it could not say", which is not "no".          |
| [`MAX_DURATION_SECONDS`](#whenthen.triggers.MAX_DURATION_SECONDS) | beyond it the arithmetic is a typo, not a plan.                                      |
| [`MAX_YEARS_AWAY`](#whenthen.triggers.MAX_YEARS_AWAY)       | a typo in the year, not a plan.                                                      |
| [`KINDS`](#whenthen.triggers.KINDS)                | kind -> how it is evaluated.                                                         |

### Functions

| [`build`](#whenthen.triggers.build)(\*, now[, at, in_, every, cron, times, ...])   | One trigger from the flat fields a command line carries; exactly one form.                                                                                   |
|-------------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`calendar`](#whenthen.triggers.calendar)(\*, times[, weekdays, days, months, ...])   | A calendar trigger from plain fields, validated.                                                                                                             |
| [`can_forecast`](#whenthen.triggers.can_forecast)(trigger)                                | Whether the trigger's next fire time can be computed (false for an event or a check).                                                                        |
| [`check_settings`](#whenthen.triggers.check_settings)(trigger)                              | Raise a [`TriggerError`](#whenthen.triggers.TriggerError) unless a check's settings can be used as they are.                                     |
| [`describe`](#whenthen.triggers.describe)(trigger)                                    | A trigger in plain words, for the line a person checks.                                                                                                      |
| [`due`](#whenthen.triggers.due)(trigger, \*, state, since, now[, ...])           | The occurrence to fire now, or `None`.                                                                                                                       |
| [`events_waiting`](#whenthen.triggers.events_waiting)(state)                                | The events in a job's state that no run was started for, oldest first, each `{"key", "at"}`.                                                                 |
| [`finished`](#whenthen.triggers.finished)(trigger, \*, state, since[, now])           | Whether the trigger will never fire again.                                                                                                                   |
| [`first_unhandled`](#whenthen.triggers.first_unhandled)(trigger, \*, state, since[, now])    | The first occurrence not yet handled; `None` if finished or not forecastable.                                                                                |
| [`format_duration`](#whenthen.triggers.format_duration)(seconds)                             | Seconds as `2d 3h`, `9h 12m` or `45s`: the two largest units.                                                                                                |
| [`format_instant`](#whenthen.triggers.format_instant)(when[, tz])                           | An instant as a person reads it: `Thu 3 Dec 2026 07:00 CET`.                                                                                                 |
| [`has_check`](#whenthen.triggers.has_check)(trigger)                                   | [`is_polled()`](#whenthen.triggers.is_polled), and no for a kind this version does not know, which a paused job or a waiting retry may be of. |
| [`instant`](#whenthen.triggers.instant)(text)                                        | A stored instant back as an aware datetime (stored instants carry an offset).                                                                                |
| [`is_event_name`](#whenthen.triggers.is_event_name)(text)                                  | Whether `text` can name an event (`EVENT_NAME_RULE`).                                                                                                        |
| [`is_polled`](#whenthen.triggers.is_polled)(trigger)                                   | Whether the trigger is a condition the tick has to ask about.                                                                                                |
| [`key_of`](#whenthen.triggers.key_of)(when)                                         | The occurrence key of a scheduled instant: UTC, to the second, safe in a file name.                                                                          |
| [`kind_of`](#whenthen.triggers.kind_of)(trigger)                                     | The [`Kind`](#whenthen.triggers.Kind) that evaluates `trigger`; an unknown kind is an error that names it.                               |
| [`listens_for`](#whenthen.triggers.listens_for)(trigger, event)                          | Whether a job with `trigger` runs for `event` (its CloudEvents attributes).                                                                                  |
| [`local_zone_name`](#whenthen.triggers.local_zone_name)()                                    | This machine's IANA zone name (`Europe/Paris`), or `None` if it cannot be told.                                                                              |
| [`look_due`](#whenthen.triggers.look_due)(trigger, \*, state, now)                    | Whether it is time to ask the trigger's condition again (never, for one that has none).                                                                      |
| [`min_gap_seconds`](#whenthen.triggers.min_gap_seconds)(trigger, \*, after[, look])          | The shortest time between two runs of the trigger, from its next `look` occurrences (`None`: fewer than two).                                                |
| [`needs_clock`](#whenthen.triggers.needs_clock)(trigger)                                 | Whether the job depends on the tick (an event's job runs without one).                                                                                       |
| [`next_fire`](#whenthen.triggers.next_fire)(trigger, after)                            | The first instant strictly after `after` at which `trigger` fires, if any.                                                                                   |
| [`parse_cron`](#whenthen.triggers.parse_cron)(expression, \*[, tz])                     | A five-field cron expression as a calendar trigger (or an `every` hint refused).                                                                             |
| [`parse_duration`](#whenthen.triggers.parse_duration)(text)                                 | A duration such as `90s`, `20m`, `3h`, `2d`, `1w` or `1h30m`.                                                                                                |
| [`parse_instant`](#whenthen.triggers.parse_instant)(text, \*, now[, tz])                   | An instant from `2026-12-03T07:00` (no offset: read in `tz`) or `07:00`.                                                                                     |
| [`prev_fire`](#whenthen.triggers.prev_fire)(trigger, now)                              | The latest instant at or before `now` at which `trigger` fires, if any.                                                                                      |
| [`read_instant`](#whenthen.triggers.read_instant)(text)                                   | A stored instant, or `None` for anything that is not one.                                                                                                    |
| [`seen_after`](#whenthen.triggers.seen_after)(state, answer, \*, now[, detail])         | What to remember once a check answered: the last answer, and when it last became true.                                                                       |
| [`seen_of`](#whenthen.triggers.seen_of)(state)                                       | What the looks at a check left in the job's state, less what cannot be read.                                                                                 |
| [`skip_to`](#whenthen.triggers.skip_to)(trigger, state, now)                         | The state that forgets every occurrence before `now`.                                                                                                        |
| [`upcoming`](#whenthen.triggers.upcoming)(trigger, \*, after[, count])                | The next `count` instants `trigger` fires after `after` (fewer if it ends).                                                                                  |
| [`zone_of`](#whenthen.triggers.zone_of)(tz)                                          | The `tzinfo` for an IANA name; `None` means this machine's own zone.                                                                                         |

### Classes

| [`Due`](#whenthen.triggers.Due)(key, scheduled_for, coalesced, state)         | One occurrence that should fire now.                                              |
|----------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------|
| [`Kind`](#whenthen.triggers.Kind)(due[, recurring, next_after, previous, ...]) | How one kind of trigger is evaluated: the seam for conditions that are not times. |

### Exceptions

| [`TriggerError`](#whenthen.triggers.TriggerError)   | A trigger could not be read, or would never fire.   |
|-----------------------------------------------------------------|-----------------------------------------------------|

### whenthen.triggers.ANSWERS *= {False: 'no', None: 'unknown', True: 'yes'}*

A check’s answer in words; `None` is “it could not say”, which is not “no”.

### whenthen.triggers.DFLT_CHECK_EVERY_S *= 300*

How often a check is asked, and how long it may take, unless the job says otherwise.

### *class* whenthen.triggers.Due(key, scheduled_for, coalesced, state)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One occurrence that should fire now.

`key` identifies it (a run happens at most once per key); `scheduled_for` is
the instant it was meant for, when the kind has one; `coalesced` says earlier
occurrences were skipped in its favour; `state` is what the kind wants
remembered so that the same occurrence is not found again.

### whenthen.triggers.KINDS *: [dict](https://docs.python.org/3/builtins/stdtypes.html#dict)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [Kind](#whenthen.triggers.Kind)]* *= {'at': Kind(due=<function \_timed.<locals>.due>, recurring=False, next_after=<function \_at_next>, previous=<function \_at_prev>, cursor=<function \_timed.<locals>.cursor>, skip_to=<function \_timed.<locals>.skip_to>, look_due=None, queued=False), 'calendar': Kind(due=<function \_timed.<locals>.due>, recurring=True, next_after=<function \_calendar_next>, previous=<function \_calendar_prev>, cursor=<function \_timed.<locals>.cursor>, skip_to=<function \_timed.<locals>.skip_to>, look_due=None, queued=False), 'check': Kind(due=<function \_check_due>, recurring=False, next_after=None, previous=None, cursor=None, skip_to=<function \_forget_looks>, look_due=<function \_check_look_due>, queued=False), 'event': Kind(due=<function \_event_due>, recurring=False, next_after=None, previous=None, cursor=None, skip_to=<function \_forget_events>, look_due=None, queued=True), 'every': Kind(due=<function \_timed.<locals>.due>, recurring=True, next_after=<function \_every_next>, previous=<function \_every_prev>, cursor=<function \_timed.<locals>.cursor>, skip_to=<function \_timed.<locals>.skip_to>, look_due=None, queued=False)}*

kind -> how it is evaluated. A new kind of condition is an entry here, plus its
wording in [`describe()`](#whenthen.triggers.describe) and its flags in [`build()`](#whenthen.triggers.build). `event` is due when
something outside put an event in the job’s state ([`whenthen.core.emit()`](whenthen.core.html.md#whenthen.core.emit)); its job
also runs when something outside calls `fire` with a key of its own.

### *class* whenthen.triggers.Kind(due, recurring=True, next_after=None, previous=None, cursor=None, skip_to=<function \_keep_state>, look_due=None, queued=False)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

How one kind of trigger is evaluated: the seam for conditions that are not times.

`due(trigger, *, state, since, now)` is the only thing the tick asks of a kind:
is there an occurrence to fire now, under which key, and what must be remembered
so it is not found again. `state` is whatever this kind returned last time
(empty at first); `since` is when the job was made. The tick knows nothing
about instants: a kind that polls a condition returns its own key and state.

The rest is optional and only kinds that live on a timeline have it:
`next_after(trigger, instant)` and `previous(trigger, instant)` are pure
time maths, and `cursor(state, since)` is the instant up to which occurrences
are handled. A kind without `next_after` cannot be forecast: it is shown as
waiting, never as finished. `skip_to(trigger, state, now)` gives the state that
forgets everything before `now` (a paused job being resumed).

#### look_due *: [Optional](https://docs.python.org/3/library/typing.html#typing.Optional)[[Callable](https://docs.python.org/3/library/typing.html#typing.Callable)[[[Mapping](https://docs.python.org/3/library/typing.html#typing.Mapping)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [Any](https://docs.python.org/3/library/typing.html#typing.Any)], [Mapping](https://docs.python.org/3/library/typing.html#typing.Mapping)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [Any](https://docs.python.org/3/library/typing.html#typing.Any)], [datetime](https://docs.python.org/3/library/datetime.html#datetime.datetime)], [bool](https://docs.python.org/3/builtins/functions.html#bool)]]* *= None*

`(trigger, state, now)`, whether it is
time to ask again. The tick then starts a look, which records what `due` reads.

* **Type:**
  For a condition somebody must ask about

#### queued *: [bool](https://docs.python.org/3/builtins/functions.html#bool)* *= False*

Whether its occurrences are put in the job’s state from outside, one by one. Each
is run: a later one never replaces one whose run has not come up.

#### recurring *: [bool](https://docs.python.org/3/builtins/functions.html#bool)* *= True*

Whether another occurrence follows by itself. When false (a one-off, an event),
an occurrence that could not run because the job was busy is not used up.

### whenthen.triggers.LOOK_SLACK_S *= 10*

ticks are a minute apart, give or take a few seconds.

* **Type:**
  A look may start this much early

### whenthen.triggers.MAX_CHECK_DAYS *= 36500*

a hundred years.

* **Type:**
  The longest a check’s interval or time limit can be, in days

### whenthen.triggers.MAX_DURATION_SECONDS *= 316224000*

beyond it the arithmetic is a typo, not a plan.

* **Type:**
  The longest duration accepted (ten years)

### whenthen.triggers.MAX_YEARS_AWAY *= 100*

a typo in the year, not a plan.

* **Type:**
  A one-off further away than this is refused

### whenthen.triggers.MIN_EVERY_SECONDS *= 60*

The smallest interval an `every` trigger may have. The clock ticks once a minute,
so anything shorter could not be honoured.

### *exception* whenthen.triggers.TriggerError

Bases: [`WhenthenError`](whenthen.errors.html.md#whenthen.errors.WhenthenError), [`ValueError`](https://docs.python.org/3/builtins/exceptions.html#ValueError)

A trigger could not be read, or would never fire.

### whenthen.triggers.build(`*`, now, at=None, in_=None, every=None, cron=None, times=None, weekdays=None, days=None, months=None, tz=None, on_event=None, event_source=None, event_subject=None, nth=None, every_weeks=None, every_days=None, except_days=None, anchor=None, check=None, check_every=None, check_timeout=None)

One trigger from the flat fields a command line carries; exactly one form.

`at` or `in_` make a one-off, `every` an interval, `cron` or `times`
(with `weekdays`, `days`, `months`) a calendar rule, `on_event` a job
that runs only when something outside says so (`event_source` and `event_subject`
narrow whose event, and about what, with `*`). `check` (a command task) makes one
that runs when the command’s answer becomes true, asked every `check_every`.

```pycon
>>> now = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
>>> build(now=now, in_='10h')
{'kind': 'at', 'at': '2026-12-02T20:00:00+00:00'}
>>> build(now=now, every='30m')
{'kind': 'every', 'seconds': 1800, 'anchor': '2026-12-02T10:30:00+00:00'}
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.triggers.calendar(`*`, times, weekdays=None, days=None, months=None, tz=None, nth=None, every_weeks=None, every_days=None, except_days=None, anchor=None)

A calendar trigger from plain fields, validated.

`days` may include `last`, the last day of the month. `nth` (1 to 5, or
`last`) with `weekdays` picks which of them in the month: `weekdays='fri',
nth='last'` is the last Friday. `every_weeks` with `weekdays` keeps every Nth
week, and `every_days` every Nth day, counting from `anchor` (default: today
in `tz`). `except_days` skips `MM-DD` or `YYYY-MM-DD` days.

```pycon
>>> calendar(times='07:00', weekdays='mon-fri')
{'kind': 'calendar', 'times': ['07:00'], 'weekdays': ['mon', 'tue', 'wed', 'thu', 'fri'], 'days': None, 'months': None, 'tz': None}
>>> describe(calendar(times='09:00', weekdays='fri', every_weeks=2, anchor='2026-12-07', tz='UTC'))
'at 09:00 on fri, every 2nd week counting from the week of 2026-12-07 (UTC)'
>>> describe(calendar(times='09:00', weekdays='mon', nth='1', tz='UTC'))
'at 09:00 on mon, the 1st of the month (UTC)'
>>> describe(calendar(times='23:00', days='last', except_days='12-31', tz='UTC'))
'at 23:00 on the last day of the month, except 12-31 (UTC)'
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.triggers.can_forecast(trigger)

Whether the trigger’s next fire time can be computed (false for an event or a check).

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### whenthen.triggers.check_settings(trigger)

Raise a [`TriggerError`](#whenthen.triggers.TriggerError) unless a check’s settings can be used as they are.

The tick, the listing and the look all come through here, so a job that is listed as
one that will not run is one that does not.

```pycon
>>> check_settings({'kind': 'check', 'check': {'argv': ['true']}, 'every_s': 300, 'timeout_s': None})
Traceback (most recent call last):
...
whenthen.triggers.TriggerError: the check's timeout_s is not a time between 0 and 36500 days: None
```

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.triggers.describe(trigger)

A trigger in plain words, for the line a person checks.

```pycon
>>> describe(calendar(times='07:00', weekdays='mon-fri', tz='Europe/Paris'))
'at 07:00 on mon, tue, wed, thu, fri (Europe/Paris)'
>>> describe({'kind': 'every', 'seconds': 5400, 'anchor': '2026-12-02T10:00:00+00:00'})
'every 1h 30m'
>>> describe({'kind': 'check', 'every_s': 300})
'when its check becomes true (asked every 5m)'
```

A check’s command is left out on purpose: these words go into failure reports,
which promise not to hold a command line.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.triggers.due(trigger, `*`, state, since, now, all_missed=False, until=None)

The occurrence to fire now, or `None`. What the tick calls, whatever the kind.

For a kind on a timeline, occurrences missed since the last one handled (the
machine was asleep) are coalesced: only the latest is returned, marked so. With
`all_missed`, the earliest unhandled one is returned instead, and the next call
returns the one after it. With `until` (an ISO instant), “the latest” is the latest
at or before it.

```pycon
>>> t = {'kind': 'every', 'seconds': 3600, 'anchor': '2026-12-02T10:00:00+00:00'}
>>> at = lambda h, m=0: datetime(2026, 12, 2, h, m, tzinfo=timezone.utc)
>>> due(t, state={}, since=at(9), now=at(9, 30)) is None
True
>>> found = due(t, state={}, since=at(9), now=at(14, 5))
>>> found.key, found.coalesced, found.state
('20261202T140000Z', True, {'last_occurrence': '2026-12-02T14:00:00+00:00'})
>>> due(t, state=found.state, since=at(9), now=at(14, 6)) is None
True
>>> due({'kind': 'event', 'event': 'build-finished'}, state={}, since=at(9), now=at(14)) is None
True
```

* **Return type:**
  [`Due`](#whenthen.triggers.Due) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.triggers.events_waiting(state)

The events in a job’s state that no run was started for, oldest first, each
`{"key", "at"}`. What cannot be read is left out.

```pycon
>>> at = '2026-12-02T10:00:00+00:00'
>>> two = [{'key': 'a', 'at': at}, {'key': 'b', 'at': at}]
>>> [e['key'] for e in events_waiting({'events': two, 'handled': 'a'})]
['b']
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]]

### whenthen.triggers.finished(trigger, `*`, state, since, now=None)

Whether the trigger will never fire again. A trigger that cannot be forecast never finishes.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### whenthen.triggers.first_unhandled(trigger, `*`, state, since, now=None)

The first occurrence not yet handled; `None` if finished or not forecastable.

It can be in the past: an occurrence that came due while the machine slept.
Pass `now` to disregard a remembered instant that lies in the future.

* **Return type:**
  [`datetime`](https://docs.python.org/3/library/datetime.html#datetime.datetime) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.triggers.format_duration(seconds)

Seconds as `2d 3h`, `9h 12m` or `45s`: the two largest units.

```pycon
>>> format_duration(33120), format_duration(45), format_duration(90000)
('9h 12m', '45s', '1d 1h')
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.triggers.format_instant(when, tz=None)

An instant as a person reads it: `Thu 3 Dec 2026 07:00 CET`.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.triggers.has_check(trigger)

[`is_polled()`](#whenthen.triggers.is_polled), and no for a kind this version does not know, which a paused job
or a waiting retry may be of.

```pycon
>>> has_check({'kind': 'check'}), has_check({'kind': 'from-the-future'})
(True, False)
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### whenthen.triggers.instant(text)

A stored instant back as an aware datetime (stored instants carry an offset).

* **Return type:**
  [`datetime`](https://docs.python.org/3/library/datetime.html#datetime.datetime)

### whenthen.triggers.is_event_name(text)

Whether `text` can name an event (`EVENT_NAME_RULE`).

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### whenthen.triggers.is_polled(trigger)

Whether the trigger is a condition the tick has to ask about.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### whenthen.triggers.key_of(when)

The occurrence key of a scheduled instant: UTC, to the second, safe in a file name.

```pycon
>>> key_of(datetime(2026, 12, 3, 7, 0, tzinfo=timezone(timedelta(hours=1))))
'20261203T060000Z'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.triggers.kind_of(trigger)

The [`Kind`](#whenthen.triggers.Kind) that evaluates `trigger`; an unknown kind is an error that names it.

* **Return type:**
  [`Kind`](#whenthen.triggers.Kind)

### whenthen.triggers.listens_for(trigger, event)

Whether a job with `trigger` runs for `event` (its CloudEvents attributes).

The type is matched exactly; the source and the subject, when the trigger names them,
as patterns with `*`.

```pycon
>>> t = {'kind': 'event', 'event': 'build.finished', 'source': 'ci/*'}
>>> listens_for(t, {'type': 'build.finished', 'source': 'ci/main'})
True
>>> listens_for(t, {'type': 'build.finished'})
False
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### whenthen.triggers.local_zone_name()

This machine’s IANA zone name (`Europe/Paris`), or `None` if it cannot be told.

Read from `$TZ` when it names a zone, else from where `/etc/localtime` points.
A job stores this name when it is added, so the process that later evaluates the
rule (started by cron, with another environment) reads the clock the same way.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.triggers.look_due(trigger, `*`, state, now)

Whether it is time to ask the trigger’s condition again (never, for one that has none).

```pycon
>>> t = {'kind': 'check', 'every_s': 300}
>>> at = lambda m: datetime(2026, 12, 2, 10, m, tzinfo=timezone.utc)
>>> asked = {'look_at': at(0).isoformat()}
>>> [look_due(t, state=s, now=at(m)) for s, m in (({}, 0), (asked, 4), (asked, 5))]
[True, False, True]
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### whenthen.triggers.min_gap_seconds(trigger, `*`, after, look=60)

The shortest time between two runs of the trigger, from its next `look` occurrences (`None`: fewer than two).

```pycon
>>> t = {'kind': 'every', 'seconds': 3600, 'anchor': '2026-12-02T10:00:00+00:00'}
>>> min_gap_seconds(t, after=datetime(2026, 12, 2, 10, 30, tzinfo=timezone.utc))
3600.0
```

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.triggers.needs_clock(trigger)

Whether the job depends on the tick (an event’s job runs without one).

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### whenthen.triggers.next_fire(trigger, after)

The first instant strictly after `after` at which `trigger` fires, if any.

`None` also for a trigger that cannot be forecast; ask [`can_forecast()`](#whenthen.triggers.can_forecast).

```pycon
>>> t = {'kind': 'every', 'seconds': 3600, 'anchor': '2026-12-02T10:00:00+00:00'}
>>> next_fire(t, datetime(2026, 12, 2, 10, 30, tzinfo=timezone.utc)).isoformat()
'2026-12-02T11:00:00+00:00'
```

* **Return type:**
  [`datetime`](https://docs.python.org/3/library/datetime.html#datetime.datetime) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.triggers.parse_cron(expression, `*`, tz=None)

A five-field cron expression as a calendar trigger (or an `every` hint refused).

Minute, hour, day of month, month, day of week; lists, ranges, steps and names.
Sunday is `0` or `7`. The result is the calendar form, never the string.

```pycon
>>> parse_cron('0 6 * * 1-6')['weekdays']
['mon', 'tue', 'wed', 'thu', 'fri', 'sat']
>>> parse_cron('*/30 8-9 * * *')['times']
['08:00', '08:30', '09:00', '09:30']
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.triggers.parse_duration(text)

A duration such as `90s`, `20m`, `3h`, `2d`, `1w` or `1h30m`.

```pycon
>>> parse_duration('1h30m')
datetime.timedelta(seconds=5400)
>>> parse_duration('10h').total_seconds()
36000.0
```

* **Return type:**
  [`timedelta`](https://docs.python.org/3/library/datetime.html#datetime.timedelta)

### whenthen.triggers.parse_instant(text, `*`, now, tz=None)

An instant from `2026-12-03T07:00` (no offset: read in `tz`) or `07:00`.

`HH:MM` alone means the next time the clock shows it: today, or tomorrow when
it has already passed. A date with no time is refused: a task needs a time.

```pycon
>>> now = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
>>> parse_instant('07:00', now=now, tz='UTC').isoformat()
'2026-12-03T07:00:00+00:00'
>>> parse_instant('2026-12-02T18:30', now=now, tz='UTC').isoformat()
'2026-12-02T18:30:00+00:00'
```

* **Return type:**
  [`datetime`](https://docs.python.org/3/library/datetime.html#datetime.datetime)

### whenthen.triggers.prev_fire(trigger, now)

The latest instant at or before `now` at which `trigger` fires, if any.

* **Return type:**
  [`datetime`](https://docs.python.org/3/library/datetime.html#datetime.datetime) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.triggers.read_instant(text)

A stored instant, or `None` for anything that is not one.

* **Return type:**
  [`datetime`](https://docs.python.org/3/library/datetime.html#datetime.datetime) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.triggers.seen_after(state, answer, `*`, now, detail='')

What to remember once a check answered: the last answer, and when it last became true.

Only a no followed by a yes is a change. The first answer is where the job starts
from, and an unknown one (`None`) is counted and leaves the last answer standing.

```pycon
>>> now = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
>>> first = seen_after({}, True, now=now)
>>> first["answer"], first["became_true"]
(True, None)
>>> no = seen_after({"seen": first}, False, now=now)
>>> unsure = seen_after({"seen": no}, None, now=now, detail="exit status 2")
>>> unsure["answer"], unsure["unknown"]["times"]
(False, 1)
>>> seen_after({"seen": unsure}, True, now=now)["became_true"]
'2026-12-02T10:00:00+00:00'
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.triggers.seen_of(state)

What the looks at a check left in the job’s state, less what cannot be read.

```pycon
>>> seen_of({'seen': {'answer': 'maybe', 'at': 'x', 'became_true': 7, 'unknown': [1]}})
{}
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.triggers.skip_to(trigger, state, now)

The state that forgets every occurrence before `now`.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.triggers.upcoming(trigger, `*`, after, count=3)

The next `count` instants `trigger` fires after `after` (fewer if it ends).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`datetime`](https://docs.python.org/3/library/datetime.html#datetime.datetime)]

### whenthen.triggers.zone_of(tz)

The `tzinfo` for an IANA name; `None` means this machine’s own zone.

* **Return type:**
  [`tzinfo`](https://docs.python.org/3/library/datetime.html#datetime.tzinfo) | [`None`](https://docs.python.org/3/builtins/constants.html#None)
