"""Triggers: the "when" of a job, as plain data, and the maths that says when it is due.

A trigger is a JSON-ready dict with a ``kind``. Three kinds are evaluated today, all
of them about time:

- ``{"kind": "at", "at": "2026-12-03T07:00:00+01:00"}``: once, at an instant.
- ``{"kind": "every", "seconds": 1800, "anchor": "<instant>"}``: at ``anchor`` plus
  each multiple of ``seconds``.
- ``{"kind": "calendar", "times": ["07:00"], "weekdays": ["mon", ...] | None,
  "days": [1, 15] | None, "months": [1, ...] | None, "tz": "Europe/Paris" | None}``:
  at those wall-clock times on the days that match.

Everything here is pure: no clock is read, no file is touched. A caller passes the
instants in. That is what lets :func:`whenthen.core.tick` derive "what is due" from
the record alone, and it is the seam for conditions that are not about time: a new
kind is one more entry in :data:`EVALUATORS` (or, for an event that arrives from
outside, no evaluator at all, only a call to ``fire``).

The model never stores a cron string. A cron expression is accepted as input
(:func:`parse_cron`) and turned into the calendar form, because the calendar form
can be read back to a person in plain words and checked.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Mapping
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

Trigger = dict[str, Any]

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
MONTHS = (
    "jan", "feb", "mar", "apr", "may", "jun",
    "jul", "aug", "sep", "oct", "nov", "dec",
)  # fmt: skip

_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
_DURATION_PART = re.compile(r"(\d+(?:\.\d+)?)([smhdw])")

#: How far ahead (or back) a calendar rule is searched before it is declared never
#: to fire. Eight years covers 29 February across a century year.
_SEARCH_DAYS = 366 * 8

#: The smallest interval an ``every`` trigger may have. The clock ticks once a minute,
#: so anything shorter could not be honoured.
MIN_EVERY_SECONDS = 60


class TriggerError(ValueError):
    """A trigger could not be read, or would never fire."""


# --------------------------------------------------------------------------- parsing


def parse_duration(text: str | int | float | timedelta) -> timedelta:
    """A duration such as ``90s``, ``20m``, ``3h``, ``2d``, ``1w`` or ``1h30m``.

    >>> parse_duration('1h30m')
    datetime.timedelta(seconds=5400)
    >>> parse_duration('10h').total_seconds()
    36000.0
    """
    if isinstance(text, timedelta):
        return text
    if isinstance(text, (int, float)):
        return timedelta(seconds=text)
    compact = text.strip().lower().replace(" ", "")
    parts = _DURATION_PART.findall(compact)
    if not parts or "".join(n + u for n, u in parts) != compact:
        raise TriggerError(
            f"cannot read the duration {text!r}: write it as 90s, 20m, 3h, 2d, 1w or 1h30m"
        )
    return timedelta(seconds=sum(float(n) * _UNIT_SECONDS[u] for n, u in parts))


def zone_of(tz: str | None):
    """The ``tzinfo`` for an IANA name; ``None`` means this machine's own zone."""
    if tz is None:
        return None
    try:
        return ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise TriggerError(
            f"unknown time zone {tz!r}: use an IANA name such as Europe/Paris"
        ) from e


def _aware(naive: datetime, zone) -> datetime:
    """``naive`` read as wall-clock time in ``zone`` (``None``: this machine's zone)."""
    return naive.replace(tzinfo=zone) if zone is not None else naive.astimezone()


def _local(when: datetime, zone) -> datetime:
    return when.astimezone(zone) if zone is not None else when.astimezone()


def parse_instant(text: str, *, now: datetime, tz: str | None = None) -> datetime:
    """An instant from ``2026-12-03T07:00`` (no offset: read in ``tz``) or ``07:00``.

    ``HH:MM`` alone means the next time the clock shows it: today, or tomorrow when
    it has already passed. A date with no time is refused: a task needs a time.

    >>> now = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
    >>> parse_instant('07:00', now=now, tz='UTC').isoformat()
    '2026-12-03T07:00:00+00:00'
    >>> parse_instant('2026-12-02T18:30', now=now, tz='UTC').isoformat()
    '2026-12-02T18:30:00+00:00'
    """
    zone = zone_of(tz)
    text = text.strip()
    if re.fullmatch(r"\d{1,2}:\d{2}", text):
        hour, minute = _clock_time(text)
        here = _local(now, zone)
        candidate = _aware(datetime(here.year, here.month, here.day, hour, minute), zone)
        if candidate <= now:
            nxt = here.date() + timedelta(days=1)
            candidate = _aware(datetime(nxt.year, nxt.month, nxt.day, hour, minute), zone)
        return candidate
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise TriggerError(
            f"{text!r} is a date with no time: write it as {text}T09:00 (or the time you mean)"
        )
    try:
        when = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as e:
        raise TriggerError(
            f"cannot read the time {text!r}: write an ISO date-time such as "
            "2026-12-03T07:00, or HH:MM for the next time the clock shows it"
        ) from e
    return when if when.tzinfo is not None else _aware(when, zone)


def _clock_time(text: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", text.strip())
    if not match or not (0 <= int(match[1]) <= 23 and 0 <= int(match[2]) <= 59):
        raise TriggerError(f"cannot read the clock time {text!r}: write it as HH:MM, 00:00 to 23:59")
    return int(match[1]), int(match[2])


def _as_list(value: str | Iterable | None) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [p for p in re.split(r"[,\s]+", value.strip()) if p]
    return [str(v) for v in value]


def _expand(spec: str | Iterable | None, *, low: int, high: int, names: tuple[str, ...] = (), what: str) -> list[int] | None:
    """A field such as ``1,15``, ``mon-fri`` or ``*/15`` as a sorted list of numbers.

    ``None`` or ``*`` means "any", returned as ``None``. ``names`` maps names to
    numbers starting at ``low`` (``mon`` is ``low``).
    """
    parts = _as_list(spec)
    if not parts or parts == ["*"]:
        return None
    index = {n: low + i for i, n in enumerate(names)}

    def number(token: str) -> int:
        token = token.lower()
        if token[:3] in index:
            return index[token[:3]]
        if not token.isdigit():
            raise TriggerError(f"cannot read {token!r} as {what}")
        return int(token)

    found: set[int] = set()
    for part in parts:
        body, _, step_text = part.partition("/")
        step = int(step_text) if step_text.isdigit() and int(step_text) > 0 else None
        if step_text and step is None:
            raise TriggerError(f"cannot read the step in {part!r} ({what})")
        if body == "*":
            start, end = low, high
        elif "-" in body:
            a, b = body.split("-", 1)
            start, end = number(a), number(b)
        else:
            start = number(body)
            end = high if step else start
        if not (low <= start <= high and low <= end <= high):
            raise TriggerError(f"{part!r} is out of range for {what} ({low} to {high})")
        if start > end:
            raise TriggerError(f"{part!r} runs backwards ({what}); write it as two ranges")
        found.update(range(start, end + 1, step or 1))
    return sorted(found)


def calendar(
    *,
    times: str | Iterable[str],
    weekdays: str | Iterable[str] | None = None,
    days: str | Iterable | None = None,
    months: str | Iterable | None = None,
    tz: str | None = None,
) -> Trigger:
    """A calendar trigger from plain fields, validated.

    >>> calendar(times='07:00', weekdays='mon-fri')
    {'kind': 'calendar', 'times': ['07:00'], 'weekdays': ['mon', 'tue', 'wed', 'thu', 'fri'], 'days': None, 'months': None, 'tz': None}
    """
    clock_times = sorted({"%02d:%02d" % _clock_time(t) for t in _as_list(times)})
    if not clock_times:
        raise TriggerError("a calendar trigger needs at least one time (HH:MM)")
    weekday_numbers = _expand(weekdays, low=0, high=6, names=WEEKDAYS, what="a weekday")
    day_numbers = _expand(days, low=1, high=31, what="a day of the month")
    month_numbers = _expand(months, low=1, high=12, names=MONTHS, what="a month")
    if weekday_numbers and day_numbers:
        raise TriggerError(
            "give weekdays or days of the month, not both: schedulers disagree on "
            "whether both must match or either, so the combination is refused"
        )
    zone_of(tz)
    return {
        "kind": "calendar",
        "times": clock_times,
        "weekdays": [WEEKDAYS[n] for n in weekday_numbers] if weekday_numbers else None,
        "days": day_numbers,
        "months": month_numbers,
        "tz": tz,
    }


def parse_cron(expression: str, *, tz: str | None = None) -> Trigger:
    """A five-field cron expression as a calendar trigger (or an ``every`` hint refused).

    Minute, hour, day of month, month, day of week; lists, ranges, steps and names.
    Sunday is ``0`` or ``7``. The result is the calendar form, never the string.

    >>> parse_cron('0 6 * * 1-6')['weekdays']
    ['mon', 'tue', 'wed', 'thu', 'fri', 'sat']
    >>> parse_cron('*/30 8-9 * * *')['times']
    ['08:00', '08:30', '09:00', '09:30']
    """
    fields = expression.split()
    if len(fields) != 5:
        raise TriggerError(
            f"a cron expression has five fields (minute hour day month weekday); got {len(fields)} in {expression!r}"
        )
    minute, hour, day, month, weekday = fields
    minutes = _expand(minute, low=0, high=59, what="a minute") or list(range(60))
    hours = _expand(hour, low=0, high=23, what="an hour") or list(range(24))
    # cron counts Sunday as 0 (or 7); the calendar form names the days instead.
    cron_days = _expand(weekday, low=0, high=7, names=("sun",) + WEEKDAYS[:6], what="a weekday")
    names = sorted({WEEKDAYS[(d - 1) % 7] for d in cron_days}, key=WEEKDAYS.index) if cron_days else None
    return calendar(
        times=[f"{h:02d}:{m:02d}" for h in hours for m in minutes],
        weekdays=names,
        days=None if day == "*" else day,
        months=None if month == "*" else month,
        tz=tz,
    )


def instant(text: str) -> datetime:
    """A stored instant back as an aware datetime (stored instants carry an offset)."""
    when = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if when.tzinfo is None:
        raise TriggerError(f"the stored instant {text!r} has no offset")
    return when


def key_of(when: datetime) -> str:
    """The occurrence key of a scheduled instant: UTC, to the second, safe in a file name.

    >>> key_of(datetime(2026, 12, 3, 7, 0, tzinfo=timezone(timedelta(hours=1))))
    '20261203T060000Z'
    """
    return when.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


# ------------------------------------------------------------------------ evaluating


def _at_next(trigger: Mapping, after: datetime) -> datetime | None:
    when = instant(trigger["at"])
    return when if when > after else None


def _at_prev(trigger: Mapping, now: datetime) -> datetime | None:
    when = instant(trigger["at"])
    return when if when <= now else None


def _every_next(trigger: Mapping, after: datetime) -> datetime | None:
    anchor, step = instant(trigger["anchor"]), float(trigger["seconds"])
    if after < anchor:
        return anchor
    elapsed = (after - anchor).total_seconds()
    return anchor + timedelta(seconds=(int(elapsed // step) + 1) * step)


def _every_prev(trigger: Mapping, now: datetime) -> datetime | None:
    anchor, step = instant(trigger["anchor"]), float(trigger["seconds"])
    if now < anchor:
        return None
    return anchor + timedelta(seconds=int((now - anchor).total_seconds() // step) * step)


def _day_matches(trigger: Mapping, day: date) -> bool:
    if trigger.get("months") and day.month not in trigger["months"]:
        return False
    if trigger.get("days") and day.day not in trigger["days"]:
        return False
    if trigger.get("weekdays") and WEEKDAYS[day.weekday()] not in trigger["weekdays"]:
        return False
    return True


def _day_instants(trigger: Mapping, day: date, zone) -> list[datetime]:
    """The instants a calendar rule fires on ``day``, in order.

    A wall-clock time that does not exist that day (the hour skipped when clocks go
    forward) lands on the instant the old offset gives, an hour later by the new
    clock; a time that happens twice (clocks go back) fires the first time only. So a
    daily job runs exactly once on both days.
    """
    found = set()
    for text in trigger["times"]:
        hour, minute = _clock_time(text)
        found.add(_aware(datetime(day.year, day.month, day.day, hour, minute), zone).astimezone(timezone.utc))
    return sorted(found)


def _calendar_next(trigger: Mapping, after: datetime) -> datetime | None:
    zone = zone_of(trigger.get("tz"))
    # Start a day early: an instant shifted by a clock change can belong to the
    # previous wall-clock day.
    start = _local(after, zone).date() - timedelta(days=1)
    for offset in range(_SEARCH_DAYS):
        day = start + timedelta(days=offset)
        if _day_matches(trigger, day):
            for when in _day_instants(trigger, day, zone):
                if when > after:
                    return when
    return None


def _calendar_prev(trigger: Mapping, now: datetime) -> datetime | None:
    zone = zone_of(trigger.get("tz"))
    start = _local(now, zone).date() + timedelta(days=1)
    for offset in range(_SEARCH_DAYS):
        day = start - timedelta(days=offset)
        if _day_matches(trigger, day):
            for when in reversed(_day_instants(trigger, day, zone)):
                if when <= now:
                    return when
    return None


#: kind -> (next instant strictly after a given one, latest instant at or before one).
#: The seam for new trigger kinds: a condition that a tick can evaluate adds a pair
#: here; an event that arrives from outside needs no pair, it calls ``fire``.
EVALUATORS: dict[str, tuple[Callable, Callable]] = {
    "at": (_at_next, _at_prev),
    "every": (_every_next, _every_prev),
    "calendar": (_calendar_next, _calendar_prev),
}


def _evaluators(trigger: Mapping) -> tuple[Callable, Callable]:
    kind = trigger.get("kind")
    if kind not in EVALUATORS:
        raise TriggerError(
            f"no evaluator for the trigger kind {kind!r}; this version evaluates: "
            + ", ".join(sorted(EVALUATORS))
        )
    return EVALUATORS[kind]


def next_fire(trigger: Mapping, after: datetime) -> datetime | None:
    """The first instant strictly after ``after`` at which ``trigger`` fires, if any.

    >>> t = {'kind': 'every', 'seconds': 3600, 'anchor': '2026-12-02T10:00:00+00:00'}
    >>> next_fire(t, datetime(2026, 12, 2, 10, 30, tzinfo=timezone.utc)).isoformat()
    '2026-12-02T11:00:00+00:00'
    """
    return _evaluators(trigger)[0](trigger, after)


def prev_fire(trigger: Mapping, now: datetime) -> datetime | None:
    """The latest instant at or before ``now`` at which ``trigger`` fires, if any."""
    return _evaluators(trigger)[1](trigger, now)


def due(trigger: Mapping, *, after: datetime, now: datetime) -> tuple[datetime, bool] | None:
    """The occurrence to fire now, or ``None`` when nothing is due.

    ``after`` is the last occurrence already handled (or the moment the job was made).
    When several occurrences were missed (the machine was asleep), they are
    coalesced: only the latest is returned, with ``True`` to say that others were
    skipped.

    >>> t = {'kind': 'every', 'seconds': 3600, 'anchor': '2026-12-02T10:00:00+00:00'}
    >>> at = lambda h, m=0: datetime(2026, 12, 2, h, m, tzinfo=timezone.utc)
    >>> due(t, after=at(10), now=at(10, 30)) is None
    True
    >>> when, coalesced = due(t, after=at(10), now=at(14, 5)); when.hour, coalesced
    (14, True)
    """
    first = next_fire(trigger, after)
    if first is None or first > now:
        return None
    latest = prev_fire(trigger, now) or first
    return latest, latest > first


def upcoming(trigger: Mapping, *, after: datetime, count: int = 3) -> list[datetime]:
    """The next ``count`` instants ``trigger`` fires after ``after`` (fewer if it ends)."""
    found: list[datetime] = []
    cursor = after
    while len(found) < count:
        cursor = next_fire(trigger, cursor)
        if cursor is None:
            break
        found.append(cursor)
    return found


# ------------------------------------------------------------------------ describing


def format_instant(when: datetime, tz: str | None = None) -> str:
    """An instant as a person reads it: ``Thu 3 Dec 2026 07:00 CET``."""
    here = _local(when, zone_of(tz))
    return f"{here:%a} {here.day} {here:%b %Y %H:%M} {here.tzname() or ''}".strip()


def format_duration(seconds: float) -> str:
    """Seconds as ``2d 3h``, ``9h 12m`` or ``45s``: the two largest units.

    >>> format_duration(33120), format_duration(45), format_duration(90000)
    ('9h 12m', '45s', '1d 1h')
    """
    seconds = int(abs(seconds))
    parts = []
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        amount, seconds = divmod(seconds, size)
        if amount:
            parts.append(f"{amount}{unit}")
    return " ".join(parts[:2]) or "0s"


def describe(trigger: Mapping) -> str:
    """A trigger in plain words, for the line a person checks.

    >>> describe(calendar(times='07:00', weekdays='mon-fri', tz='Europe/Paris'))
    'at 07:00 on mon, tue, wed, thu, fri (Europe/Paris)'
    >>> describe({'kind': 'every', 'seconds': 5400, 'anchor': '2026-12-02T10:00:00+00:00'})
    'every 1h 30m'
    """
    kind = trigger.get("kind")
    if kind == "at":
        return "once at " + format_instant(instant(trigger["at"]))
    if kind == "every":
        return "every " + format_duration(trigger["seconds"])
    if kind == "calendar":
        times = trigger["times"]
        shown = ", ".join(times) if len(times) <= 6 else f"{len(times)} times a day ({times[0]} to {times[-1]})"
        text = "at " + shown
        if trigger.get("weekdays"):
            text += " on " + ", ".join(trigger["weekdays"])
        elif trigger.get("days"):
            text += " on day " + ", ".join(str(d) for d in trigger["days"]) + " of the month"
        else:
            text += " every day"
        if trigger.get("months"):
            text += " in " + ", ".join(MONTHS[m - 1] for m in trigger["months"])
        return text + (f" ({trigger['tz']})" if trigger.get("tz") else "")
    return f"when the {kind!r} trigger fires"


def build(
    *,
    now: datetime,
    at: str | None = None,
    in_: str | None = None,
    every: str | None = None,
    cron: str | None = None,
    times: str | Iterable[str] | None = None,
    weekdays: str | Iterable[str] | None = None,
    days: str | Iterable | None = None,
    months: str | Iterable | None = None,
    tz: str | None = None,
) -> Trigger:
    """One trigger from the flat fields a command line carries; exactly one form.

    ``at`` or ``in_`` make a one-off, ``every`` an interval, ``cron`` or ``times``
    (with ``weekdays``, ``days``, ``months``) a calendar rule.

    >>> now = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
    >>> build(now=now, in_='10h')
    {'kind': 'at', 'at': '2026-12-02T20:00:00+00:00'}
    >>> build(now=now, every='30m')
    {'kind': 'every', 'seconds': 1800.0, 'anchor': '2026-12-02T10:30:00+00:00'}
    """
    forms = {"at": at, "in": in_, "every": every, "cron": cron, "times": times}
    given = [name for name, value in forms.items() if value]
    if len(given) != 1:
        raise TriggerError(
            "say when with exactly one of: --at, --in, --every, --cron, --times"
            + (f" (got {', '.join('--' + g for g in given)})" if given else " (got none)")
        )
    if (weekdays or days or months) and not times:
        raise TriggerError("--weekdays, --days and --months go with --times")
    if at:
        when = parse_instant(at, now=now, tz=tz)
        if when <= now:
            raise TriggerError(f"{format_instant(when, tz)} is already past")
        return {"kind": "at", "at": when.isoformat(timespec="seconds")}
    if in_:
        return {"kind": "at", "at": (now + parse_duration(in_)).isoformat(timespec="seconds")}
    if every:
        seconds = parse_duration(every).total_seconds()
        if seconds < MIN_EVERY_SECONDS:
            raise TriggerError(f"the shortest interval is {MIN_EVERY_SECONDS}s: the clock ticks once a minute")
        first = now + timedelta(seconds=seconds)
        return {"kind": "every", "seconds": seconds, "anchor": first.isoformat(timespec="seconds")}
    trigger = parse_cron(cron, tz=tz) if cron else calendar(times=times, weekdays=weekdays, days=days, months=months, tz=tz)
    if next_fire(trigger, now) is None:
        raise TriggerError(f"this rule never fires: {describe(trigger)}")
    return trigger
