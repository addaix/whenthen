"""Triggers: the "when" of a job, as plain data, and the maths that says when it is due.

A trigger is a JSON-ready dict with a ``kind``. Three kinds are about time:

- ``{"kind": "at", "at": "2026-12-03T07:00:00+01:00"}``: once, at an instant.
- ``{"kind": "every", "seconds": 1800, "anchor": "<instant>"}``: at ``anchor`` plus
  each multiple of ``seconds``.
- ``{"kind": "calendar", "times": ["07:00"], "weekdays": ["mon", ...] | None,
  "days": [1, 15] | None, "months": [1, ...] | None, "tz": "Europe/Paris" | None}``:
  at those wall-clock times on the days that match.

and one is not: ``{"kind": "event", "event": "build.finished"}`` (with ``source`` and
``subject`` patterns when it is choosy), due when something outside sent such an event
(:func:`whenthen.core.emit`), and run too when something outside calls ``fire``.

The last kind is a condition whenthen asks about itself: ``{"kind": "check", "check":
<a command task>, "every_s": 300, "timeout_s": 30}``. It is
due once each time the answer turns from no to yes, never again while it stays yes.

Everything here is pure: no clock is read, no file is touched. A caller passes the
instants and the remembered state in. That is what lets :func:`whenthen.core.tick`
derive "what is due" from the records alone. The tick asks one question of a
trigger, :func:`due`, and knows nothing about instants; each kind answers it through
its :class:`Kind` in :data:`KINDS`. A condition that is not a time is a new entry
there, with its own key and its own state.

The model never stores a cron string. A cron expression is accepted as input
(:func:`parse_cron`) and turned into the calendar form, because the calendar form
can be read back to a person in plain words and checked.
"""

from __future__ import annotations

import calendar as calendar_module
import fnmatch
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone, tzinfo
from typing import Any, Callable, Iterable, Mapping
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .errors import WhenthenError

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

#: The longest a check's interval or time limit can be, in days: a hundred years.
MAX_CHECK_DAYS = 36500

#: How often a check is asked, and how long it may take, unless the job says otherwise.
DFLT_CHECK_EVERY_S = 300
DFLT_CHECK_TIMEOUT_S = 30

#: A look may start this much early: ticks are a minute apart, give or take a few seconds.
LOOK_SLACK_S = 10

#: A check's answer in words; ``None`` is "it could not say", which is not "no".
ANSWERS = {True: "yes", False: "no", None: "unknown"}

#: The longest duration accepted (ten years): beyond it the arithmetic is a typo, not a plan.
MAX_DURATION_SECONDS = 10 * 366 * 86400

#: A one-off further away than this is refused: a typo in the year, not a plan.
MAX_YEARS_AWAY = 100

_FULL_WEEKDAYS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)
_FULL_MONTHS = (
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
)  # fmt: skip
_INSTANT_SHAPE = re.compile(
    r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2})?(Z|[+-]\d{2}:\d{2})?"
)

_EVENT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,79}")
EVENT_NAME_RULE = "use letters, digits, '.', '_', '-' and ':' (up to 80)"


class TriggerError(WhenthenError, ValueError):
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
    seconds = sum(float(n) * _UNIT_SECONDS[u] for n, u in parts)
    if not 0 < seconds <= MAX_DURATION_SECONDS:
        raise TriggerError(
            f"the duration {text!r} is out of range: more than nothing, at most ten years"
        )
    return timedelta(seconds=seconds)


def zone_of(tz: str | None) -> tzinfo | None:
    """The ``tzinfo`` for an IANA name; ``None`` means this machine's own zone."""
    if tz is None:
        return None
    try:
        return ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise TriggerError(
            f"unknown time zone {tz!r}: use an IANA name such as Europe/Paris"
        ) from e


def local_zone_name() -> str | None:
    """This machine's IANA zone name (``Europe/Paris``), or ``None`` if it cannot be told.

    Read from ``$TZ`` when it names a zone, else from where ``/etc/localtime`` points.
    A job stores this name when it is added, so the process that later evaluates the
    rule (started by cron, with another environment) reads the clock the same way.
    """
    import os

    candidates = [os.environ.get("TZ", "").lstrip(":")]
    try:
        target = os.path.realpath("/etc/localtime")
        if "zoneinfo/" in target:
            candidates.append(target.split("zoneinfo/", 1)[1])
    except OSError:
        pass
    for name in candidates:
        if name and "/" in name or name == "UTC":
            try:
                ZoneInfo(name)
                return name
            except (ZoneInfoNotFoundError, ValueError):
                continue
    return None


def _aware(naive: datetime, zone, *, fold: int = 0) -> datetime:
    """``naive`` read as wall-clock time in ``zone`` (``None``: this machine's zone)."""
    naive = naive.replace(fold=fold)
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
        candidate = _aware(
            datetime(here.year, here.month, here.day, hour, minute), zone
        )
        if candidate <= now:
            nxt = here.date() + timedelta(days=1)
            candidate = _aware(
                datetime(nxt.year, nxt.month, nxt.day, hour, minute), zone
            )
        return candidate
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise TriggerError(
            f"{text!r} is a date with no time: write it as {text}T09:00 (or the time you mean)"
        )
    problem = TriggerError(
        f"cannot read the time {text!r}: write an ISO date-time such as "
        "2026-12-03T07:00 (optionally with seconds and an offset such as +01:00), "
        "or HH:MM for the next time the clock shows it"
    )
    if not _INSTANT_SHAPE.fullmatch(text):  # one accepted shape on every Python version
        raise problem
    try:
        when = datetime.fromisoformat(text.replace("Z", "+00:00").replace(" ", "T"))
    except ValueError as e:
        raise problem from e
    if (
        abs(when.year - now.year) > MAX_YEARS_AWAY
    ):  # also keeps zone arithmetic inside the calendar
        raise TriggerError(
            f"{text!r} is more than {MAX_YEARS_AWAY} years away: check the year"
        )
    return when if when.tzinfo is not None else _aware(when, zone)


def _clock_time(text: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", text.strip())
    if not match or not (0 <= int(match[1]) <= 23 and 0 <= int(match[2]) <= 59):
        raise TriggerError(
            f"cannot read the clock time {text!r}: write it as HH:MM, 00:00 to 23:59"
        )
    return int(match[1]), int(match[2])


def _as_list(value: str | Iterable[Any] | None) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [p for p in re.split(r"[,\s]+", value.strip()) if p]
    return [str(v) for v in value]


def _expand(
    spec: str | Iterable[Any] | None,
    *,
    low: int,
    high: int,
    names: tuple[str, ...] = (),
    full_names: tuple[str, ...] = (),
    numbers: bool = True,
    what: str,
) -> list[int] | None:
    """A field such as ``1,15``, ``mon-fri`` or ``*/15`` as a sorted list of numbers.

    ``None`` or ``*`` means "any", returned as ``None``. ``names`` (and their
    ``full_names``) map to numbers starting at ``low`` (``mon`` is ``low``); a name
    must match exactly. ``numbers=False`` refuses digits where a name is expected.
    """
    parts = _as_list(spec)
    if not parts or parts == ["*"]:
        return None
    index = {n: low + i for i, n in enumerate(names)}
    index.update({n: low + i for i, n in enumerate(full_names)})

    def digits(token: str) -> bool:
        return token.isascii() and token.isdigit()

    def number(token: str) -> int:
        token = token.lower()
        if token in index:
            return index[token]
        if not digits(token):
            raise TriggerError(f"cannot read {token!r} as {what}")
        if not numbers:
            raise TriggerError(
                f"write {what} by name ({names[0]}, {names[1]}, ...), not as the number {token}: "
                "tools disagree on which day a number means"
            )
        return int(token)

    found: set[int] = set()
    for part in parts:
        body, _, step_text = part.partition("/")
        step = int(step_text) if digits(step_text) and int(step_text) > 0 else None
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
            raise TriggerError(
                f"{part!r} runs backwards ({what}); write it as two ranges"
            )
        found.update(range(start, end + 1, step or 1))
    return sorted(found)


def _ordinal(n: int) -> str:
    return (
        "last"
        if n == -1
        else f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"
    )


def _nth_numbers(spec: str | Iterable[Any] | None) -> list[int] | None:
    """``1,3`` or ``last`` as occurrence numbers within a month: 1 to 5, and -1 for the last."""
    found = set()
    for token in _as_list(spec):
        token = token.lower()
        if token == "last":
            found.add(-1)
        elif token.isascii() and token.isdigit() and 1 <= int(token) <= 5:
            found.add(int(token))
        else:
            raise TriggerError(
                f"cannot read {token!r} as which one in the month: 1 to 5, or last"
            )
    return sorted(found) or None


def _except_days(spec: str | Iterable[Any] | None) -> list[str] | None:
    """Days to skip: ``MM-DD`` (every year) or ``YYYY-MM-DD``, checked to be real days."""
    found = set()
    for token in _as_list(spec):
        match = re.fullmatch(r"(?:(\d{4})-)?(\d{2})-(\d{2})", token)
        try:
            if not match:
                raise ValueError
            date(
                int(match[1] or 2000), int(match[2]), int(match[3])
            )  # 2000: Feb 29 is real
        except ValueError:
            raise TriggerError(
                f"cannot read {token!r} as a day to skip: write MM-DD (every year) or YYYY-MM-DD"
            ) from None
        found.add(token)
    return sorted(found) or None


def calendar(
    *,
    times: str | Iterable[str],
    weekdays: str | Iterable[str] | None = None,
    days: str | Iterable[Any] | None = None,
    months: str | Iterable[Any] | None = None,
    tz: str | None = None,
    nth: str | Iterable[Any] | None = None,
    every_weeks: int | str | None = None,
    every_days: int | str | None = None,
    except_days: str | Iterable[Any] | None = None,
    anchor: date | str | None = None,
) -> Trigger:
    """A calendar trigger from plain fields, validated.

    ``days`` may include ``last``, the last day of the month. ``nth`` (1 to 5, or
    ``last``) with ``weekdays`` picks which of them in the month: ``weekdays='fri',
    nth='last'`` is the last Friday. ``every_weeks`` with ``weekdays`` keeps every Nth
    week, and ``every_days`` every Nth day, counting from ``anchor`` (default: today
    in ``tz``). ``except_days`` skips ``MM-DD`` or ``YYYY-MM-DD`` days.

    >>> calendar(times='07:00', weekdays='mon-fri')
    {'kind': 'calendar', 'times': ['07:00'], 'weekdays': ['mon', 'tue', 'wed', 'thu', 'fri'], 'days': None, 'months': None, 'tz': None}
    >>> describe(calendar(times='09:00', weekdays='fri', every_weeks=2, anchor='2026-12-07', tz='UTC'))
    'at 09:00 on fri, every 2nd week counting from the week of 2026-12-07 (UTC)'
    >>> describe(calendar(times='09:00', weekdays='mon', nth='1', tz='UTC'))
    'at 09:00 on mon, the 1st of the month (UTC)'
    >>> describe(calendar(times='23:00', days='last', except_days='12-31', tz='UTC'))
    'at 23:00 on the last day of the month, except 12-31 (UTC)'
    """
    clock_times = sorted({"%02d:%02d" % _clock_time(t) for t in _as_list(times)})
    if not clock_times:
        raise TriggerError("a calendar trigger needs at least one time (HH:MM)")
    weekday_numbers = _expand(
        weekdays,
        low=0,
        high=6,
        names=WEEKDAYS,
        full_names=_FULL_WEEKDAYS,
        numbers=False,
        what="a weekday",
    )
    day_words = _as_list(days)
    last_day = "last" in [w.lower() for w in day_words]
    day_numbers = _expand(
        [w for w in day_words if w.lower() != "last"],
        low=1,
        high=31,
        what="a day of the month",
    )
    month_numbers = _expand(
        months, low=1, high=12, names=MONTHS, full_names=_FULL_MONTHS, what="a month"
    )
    if weekday_numbers and (day_numbers or last_day):
        raise TriggerError(
            "give weekdays or days of the month, not both: schedulers disagree on "
            "whether both must match or either, so the combination is refused"
        )
    nth_numbers = _nth_numbers(nth)
    if nth_numbers and not weekday_numbers:
        raise TriggerError(
            "--nth says which weekday of the month (the 1st Monday): give --weekdays too"
        )
    weeks, step_days = (
        _count(every_weeks, "every_weeks"),
        _count(every_days, "every_days"),
    )
    if weeks and step_days:
        raise TriggerError("give every_weeks or every_days, not both")
    if weeks and not weekday_numbers:
        raise TriggerError(
            "every other week needs the weekday: give --weekdays (every 2nd Friday)"
        )
    if step_days and (weekday_numbers or day_numbers or last_day or nth_numbers):
        raise TriggerError(
            "every Nth day counts days: it cannot also name weekdays or days of the month"
        )
    zone = zone_of(tz)
    trigger = {
        "kind": "calendar",
        "times": clock_times,
        "weekdays": [WEEKDAYS[n] for n in weekday_numbers] if weekday_numbers else None,
        "days": day_numbers,
        "months": month_numbers,
        "tz": tz,
    }
    if last_day:
        trigger["last_day"] = True
    if nth_numbers:
        trigger["nth"] = nth_numbers
    if weeks or step_days:
        start = _anchor_day(anchor, zone)
        if weeks:  # the week (Monday first) the anchor is in is week 0
            start -= timedelta(days=start.weekday())
        trigger["every"] = {
            "unit": "week" if weeks else "day",
            "n": weeks or step_days,
            "anchor": start.isoformat(),
        }
    if skipped := _except_days(except_days):
        trigger["except_days"] = skipped
    return trigger


def _count(value: int | str | None, what: str) -> int | None:
    """A whole number of weeks or days, 2 or more (every 1st is no rule at all)."""
    if value in (None, ""):
        return None
    text = str(value)
    if not (text.isascii() and text.isdigit()) or int(text) < 2:
        raise TriggerError(f"{what} is a whole number, 2 or more; got {value!r}")
    return int(text)


def _anchor_day(anchor: date | str | None, zone) -> date:
    if anchor is None:
        return datetime.now(timezone.utc).astimezone(zone).date()
    try:
        return anchor if isinstance(anchor, date) else date.fromisoformat(str(anchor))
    except ValueError:
        raise TriggerError(
            f"cannot read {anchor!r} as a date: write YYYY-MM-DD"
        ) from None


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
    cron_days = _expand(
        weekday, low=0, high=7, names=("sun",) + WEEKDAYS[:6], what="a weekday"
    )
    names = (
        sorted({WEEKDAYS[(d - 1) % 7] for d in cron_days}, key=WEEKDAYS.index)
        if cron_days
        else None
    )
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


def _at_next(trigger: Mapping[str, Any], after: datetime) -> datetime | None:
    when = instant(trigger["at"])
    return when if when > after else None


def _at_prev(trigger: Mapping[str, Any], now: datetime) -> datetime | None:
    when = instant(trigger["at"])
    return when if when <= now else None


def _every_next(trigger: Mapping[str, Any], after: datetime) -> datetime | None:
    anchor, step = instant(trigger["anchor"]), float(trigger["seconds"])
    if after < anchor:
        return anchor
    elapsed = (after - anchor).total_seconds()
    return anchor + timedelta(seconds=(int(elapsed // step) + 1) * step)


def _every_prev(trigger: Mapping[str, Any], now: datetime) -> datetime | None:
    anchor, step = instant(trigger["anchor"]), float(trigger["seconds"])
    if now < anchor:
        return None
    return anchor + timedelta(
        seconds=int((now - anchor).total_seconds() // step) * step
    )


def _is_last_day(day: date) -> bool:
    return (day + timedelta(days=1)).month != day.month


def _day_matches(trigger: Mapping[str, Any], day: date) -> bool:
    if trigger.get("months") and day.month not in trigger["months"]:
        return False
    if trigger.get("days") or trigger.get("last_day"):
        if not (
            day.day in (trigger.get("days") or ())
            or (trigger.get("last_day") and _is_last_day(day))
        ):
            return False
    if trigger.get("weekdays") and WEEKDAYS[day.weekday()] not in trigger["weekdays"]:
        return False
    if trigger.get("nth") and not (
        (day.day - 1) // 7 + 1 in trigger["nth"]
        or (
            -1 in trigger["nth"]
            and day.day + 7 > calendar_module.monthrange(day.year, day.month)[1]
        )
    ):
        return False
    if trigger.get("every"):
        every = trigger["every"]
        gap = (day - date.fromisoformat(every["anchor"])).days
        if gap % (every["n"] * (7 if every["unit"] == "week" else 1)) >= (
            7 if every["unit"] == "week" else 1
        ):
            return False
    if trigger.get("except_days") and (
        day.isoformat() in trigger["except_days"]
        or day.strftime("%m-%d") in trigger["except_days"]
    ):
        return False
    return True


def _day_instants(trigger: Mapping[str, Any], day: date, zone) -> list[datetime]:
    """The instants a calendar rule fires on ``day``, in order.

    A wall-clock time that does not exist that day (the hour skipped when clocks go
    forward) lands on the instant the old offset gives, an hour later by the new
    clock; a time that happens twice (clocks go back) fires the first time only. So a
    daily job runs exactly once on both days.
    """
    clock_times = [_clock_time(text) for text in trigger["times"]]
    hours_at: dict[int, set[int]] = {}
    for hour, minute in clock_times:
        hours_at.setdefault(minute, set()).add(hour)
    found = set()
    for hour, minute in clock_times:
        naive = datetime(day.year, day.month, day.day, hour, minute)
        found.add(_aware(naive, zone).astimezone(timezone.utc))
        if len(hours_at[minute]) == 24:
            # A rule that names every hour is about elapsed time, not about a wall-clock
            # time: the hour that happens twice fires both times, so there is no gap.
            found.add(_aware(naive, zone, fold=1).astimezone(timezone.utc))
    return sorted(found)


def _calendar_next(trigger: Mapping[str, Any], after: datetime) -> datetime | None:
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


def _calendar_prev(trigger: Mapping[str, Any], now: datetime) -> datetime | None:
    zone = zone_of(trigger.get("tz"))
    start = _local(now, zone).date() + timedelta(days=1)
    for offset in range(_SEARCH_DAYS):
        day = start - timedelta(days=offset)
        if _day_matches(trigger, day):
            for when in reversed(_day_instants(trigger, day, zone)):
                if when <= now:
                    return when
    return None


@dataclass(frozen=True)
class Due:
    """One occurrence that should fire now.

    ``key`` identifies it (a run happens at most once per key); ``scheduled_for`` is
    the instant it was meant for, when the kind has one; ``coalesced`` says earlier
    occurrences were skipped in its favour; ``state`` is what the kind wants
    remembered so that the same occurrence is not found again.
    """

    key: str
    scheduled_for: datetime | None
    coalesced: bool
    state: dict[str, Any]


def _keep_state(
    trigger: Mapping[str, Any], state: Mapping[str, Any], now: datetime
) -> dict[str, Any]:
    return dict(state)


@dataclass(frozen=True)
class Kind:
    """How one kind of trigger is evaluated: the seam for conditions that are not times.

    ``due(trigger, *, state, since, now)`` is the only thing the tick asks of a kind:
    is there an occurrence to fire now, under which key, and what must be remembered
    so it is not found again. ``state`` is whatever this kind returned last time
    (empty at first); ``since`` is when the job was made. The tick knows nothing
    about instants: a kind that polls a condition returns its own key and state.

    The rest is optional and only kinds that live on a timeline have it:
    ``next_after(trigger, instant)`` and ``previous(trigger, instant)`` are pure
    time maths, and ``cursor(state, since)`` is the instant up to which occurrences
    are handled. A kind without ``next_after`` cannot be forecast: it is shown as
    waiting, never as finished. ``skip_to(trigger, state, now)`` gives the state that
    forgets everything before ``now`` (a paused job being resumed).
    """

    due: Callable[..., "Due | None"]
    #: Whether another occurrence follows by itself. When false (a one-off, an event),
    #: an occurrence that could not run because the job was busy is not used up.
    recurring: bool = True
    next_after: Callable[[Mapping[str, Any], datetime], "datetime | None"] | None = None
    previous: Callable[[Mapping[str, Any], datetime], "datetime | None"] | None = None
    cursor: Callable[..., datetime] | None = None  # (state, since, now=None) -> instant
    skip_to: Callable[
        [Mapping[str, Any], Mapping[str, Any], datetime], dict[str, Any]
    ] = _keep_state
    #: For a condition somebody must ask about: ``(trigger, state, now)``, whether it is
    #: time to ask again. The tick then starts a look, which records what ``due`` reads.
    look_due: (
        Callable[[Mapping[str, Any], Mapping[str, Any], datetime], bool] | None
    ) = None
    #: Whether its occurrences are put in the job's state from outside, one by one. Each
    #: is run: a later one never replaces one whose run has not come up.
    queued: bool = False


def _stamp(when: datetime) -> str:
    return when.astimezone(timezone.utc).isoformat(timespec="seconds")


def _timed(
    next_after: Callable[..., Any],
    previous: Callable[..., Any],
    *,
    recurring: bool = True,
) -> Kind:
    """A kind that fires at computable instants; missed ones coalesce into the latest."""

    def cursor(
        state: Mapping[str, Any], since: datetime, now: datetime | None = None
    ) -> datetime:
        """The instant up to which occurrences are handled.

        A remembered instant later than ``now`` was written while the machine's clock
        was wrong: it is not believed, and the search starts over from ``since``
        (what really ran is still refused by its run record).
        """
        last = (
            instant(state["last_occurrence"]) if state.get("last_occurrence") else since
        )
        return since if now is not None and last > now else last

    def due(
        trigger: Mapping[str, Any],
        *,
        state: Mapping[str, Any],
        since: datetime,
        now: datetime,
        all_missed: bool = False,
        until: str | None = None,
    ) -> Due | None:
        first = next_after(trigger, cursor(state, since, now))
        if first is None or first > now:
            return None
        # a remembered instant ahead of now (the clock was put back): each occurrence before
        # it was handled in turn, so only the latest is looked at, not the whole history
        ahead = state.get("last_occurrence") and instant(state["last_occurrence"]) > now
        if all_missed and not ahead:  # each missed occurrence in turn, one per call
            return Due(key_of(first), first, False, {"last_occurrence": _stamp(first)})
        # "the latest" is the latest inside the job's life: not one after its `until`
        by = min(now, instant(until)) if until else now
        latest = previous(trigger, by if first <= by else now) or first
        return Due(
            key_of(latest), latest, latest > first, {"last_occurrence": _stamp(latest)}
        )

    def skip_to(
        trigger: Mapping[str, Any], state: Mapping[str, Any], now: datetime
    ) -> dict[str, Any]:
        # A one-off that has not run is not skipped: it is the whole job.
        return {"last_occurrence": _stamp(now)} if recurring else dict(state)

    return Kind(
        due=due,
        recurring=recurring,
        next_after=next_after,
        previous=previous,
        cursor=cursor,
        skip_to=skip_to,
    )


def is_event_name(text: str) -> bool:
    """Whether ``text`` can name an event (:data:`EVENT_NAME_RULE`)."""
    return _EVENT_NAME.fullmatch(text) is not None


def _only_stars(pattern: str) -> str:
    """``pattern`` for :mod:`fnmatch`, where ``*`` alone is special.

    >>> fnmatch.fnmatchcase("ci/[main]?", _only_stars("ci/[*]?"))
    True
    """
    return pattern.replace("[", "[[]").replace("?", "[?]")


def listens_for(trigger: Mapping[str, Any], event: Mapping[str, Any]) -> bool:
    """Whether a job with ``trigger`` runs for ``event`` (its CloudEvents attributes).

    The type is matched exactly; the source and the subject, when the trigger names them,
    as patterns with ``*``.

    >>> t = {'kind': 'event', 'event': 'build.finished', 'source': 'ci/*'}
    >>> listens_for(t, {'type': 'build.finished', 'source': 'ci/main'})
    True
    >>> listens_for(t, {'type': 'build.finished'})
    False
    """
    if trigger.get("kind") != "event" or trigger.get("event") != event.get("type"):
        return False
    return all(
        fnmatch.fnmatchcase(str(event.get(name) or ""), _only_stars(str(trigger[name])))
        for name in ("source", "subject")
        if trigger.get(name)
    )


def events_waiting(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The events in a job's state that no run was started for, oldest first, each
    ``{"key", "at"}``. What cannot be read is left out.

    >>> at = '2026-12-02T10:00:00+00:00'
    >>> two = [{'key': 'a', 'at': at}, {'key': 'b', 'at': at}]
    >>> [e['key'] for e in events_waiting({'events': two, 'handled': 'a'})]
    ['b']
    """
    found = state.get("events")
    events = [
        e
        for e in (found if isinstance(found, list) else ())
        if isinstance(e, dict)
        and isinstance(e.get("key"), str)
        and e["key"]
        and read_instant(e.get("at"))
    ]
    keys = [e["key"] for e in events]
    done = state.get("handled")
    return events[keys.index(done) + 1 :] if done in keys else events


def _event_due(
    trigger: Mapping[str, Any],
    *,
    state: Mapping[str, Any],
    since: datetime,
    now: datetime,
    **_,
) -> Due | None:
    """The oldest event not handled. It stays in the list until the next one is taken, so
    a claim that is given back finds it there, whatever was added meanwhile."""
    waiting = events_waiting(state)
    if not waiting:
        return None
    first = waiting[0]
    return Due(
        first["key"],
        read_instant(first["at"]),
        False,
        {"events": waiting, "handled": first["key"], "last_occurrence": first["at"]},
    )


def _forget_events(
    trigger: Mapping[str, Any], state: Mapping[str, Any], now: datetime
) -> dict[str, Any]:
    """Resumed: what was waiting is not replayed. A retry is of a run that did start."""
    return {"retry": state["retry"]} if state.get("retry") else {}


def check_settings(trigger: Mapping[str, Any]) -> None:
    """Raise a :class:`TriggerError` unless a check's settings can be used as they are.

    The tick, the listing and the look all come through here, so a job that is listed as
    one that will not run is one that does not.

    >>> check_settings({'kind': 'check', 'check': {'argv': ['true']}, 'every_s': 300, 'timeout_s': None})
    Traceback (most recent call last):
    ...
    whenthen.triggers.TriggerError: the check's timeout_s is not a time between 0 and 36500 days: None
    """
    task = trigger.get("check")
    argv = task.get("argv") if isinstance(task, dict) else None
    if not (isinstance(argv, list) and argv and all(isinstance(a, str) for a in argv)):
        raise TriggerError("the check's command is not a list of words")
    if not isinstance(task.get("env") or {}, dict):
        raise TriggerError("the check's environment is not one")
    for field in ("every_s", "timeout_s"):
        given = trigger.get(field)
        number = isinstance(given, (int, float)) and not isinstance(given, bool)
        if not number or not 0 < given <= MAX_CHECK_DAYS * 86400:  # nor NaN
            raise TriggerError(
                f"the check's {field} is not a time between 0 and {MAX_CHECK_DAYS} days: {given!r}"
            )


def seen_of(state: Mapping[str, Any]) -> dict[str, Any]:
    """What the looks at a check left in the job's state, less what cannot be read.

    >>> seen_of({'seen': {'answer': 'maybe', 'at': 'x', 'became_true': 7, 'unknown': [1]}})
    {}
    """
    seen = state.get("seen")
    seen = dict(seen) if isinstance(seen, dict) else {}
    unknown = seen.get("unknown")
    times = unknown.get("times") if isinstance(unknown, dict) else None
    fine = {
        "answer": seen.get("answer") in (True, False),
        "at": read_instant(seen.get("at")) is not None,
        "became_true": read_instant(seen.get("became_true")) is not None,
        "unknown": isinstance(times, int) and not isinstance(times, bool),
    }
    return {k: v for k, v in seen.items() if fine.get(k, True)}


def read_instant(text: Any) -> datetime | None:
    """A stored instant, or ``None`` for anything that is not one."""
    try:
        found = instant(text)
        found.astimezone(
            timezone.utc
        )  # one at the edge of the calendar has no UTC time
    except (TypeError, ValueError, AttributeError, OverflowError):
        return None
    return found


def seen_after(
    state: Mapping[str, Any], answer: bool | None, *, now: datetime, detail: str = ""
) -> dict[str, Any]:
    """What to remember once a check answered: the last answer, and when it last became true.

    Only a no followed by a yes is a change. The first answer is where the job starts
    from, and an unknown one (``None``) is counted and leaves the last answer standing.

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
    """
    seen = seen_of(state)
    before, edge = seen.get("answer"), seen.get("became_true")
    if answer is None:
        last = seen.get("unknown") or {}
        unknown = {
            "times": last.get("times", 0) + 1,
            "since": last.get("since") or _stamp(now),
            "detail": detail,
        }
        return {**seen, "at": _stamp(now), "unknown": unknown}
    if answer and before is False:
        # a key per change: two within one second are told apart
        again = read_instant(edge)
        at = _stamp(now)
        edge = (
            at if edge != at or again is None else _stamp(again + timedelta(seconds=1))
        )
    return {"at": _stamp(now), "answer": answer, "became_true": edge}


def _check_due(
    trigger: Mapping[str, Any],
    *,
    state: Mapping[str, Any],
    since: datetime,
    now: datetime,
    **_,
) -> Due | None:
    """The last change to true, once: a newer one replaces one not yet acted on."""
    check_settings(trigger)
    edge = seen_of(state).get("became_true")
    when = read_instant(edge)
    if when is None or edge == state.get("handled"):
        return None
    kept = {k: state[k] for k in ("seen", "look_at", "asking_since") if k in state}
    return Due(
        key_of(when), when, False, {**kept, "handled": edge, "last_occurrence": edge}
    )


def _check_look_due(
    trigger: Mapping[str, Any], state: Mapping[str, Any], now: datetime
) -> bool:
    last = read_instant(state.get("look_at"))
    if last is None or last > now:  # never asked, or the clock was ahead
        return True
    return (now - last).total_seconds() >= trigger["every_s"] - LOOK_SLACK_S


def _forget_looks(
    trigger: Mapping[str, Any], state: Mapping[str, Any], now: datetime
) -> dict[str, Any]:
    """Resumed: the next answer is where the job starts from, as when it was added."""
    return {}


#: kind -> how it is evaluated. A new kind of condition is an entry here, plus its
#: wording in :func:`describe` and its flags in :func:`build`. ``event`` is due when
#: something outside put an event in the job's state (:func:`whenthen.core.emit`); its job
#: also runs when something outside calls ``fire`` with a key of its own.
KINDS: dict[str, Kind] = {
    "at": _timed(_at_next, _at_prev, recurring=False),
    "every": _timed(_every_next, _every_prev),
    "calendar": _timed(_calendar_next, _calendar_prev),
    "event": Kind(due=_event_due, recurring=False, skip_to=_forget_events, queued=True),
    # not recurring: a change found while the job is busy waits for it, as an event does
    "check": Kind(
        due=_check_due,
        recurring=False,
        skip_to=_forget_looks,
        look_due=_check_look_due,
    ),
}


def kind_of(trigger: Mapping[str, Any]) -> Kind:
    """The :class:`Kind` that evaluates ``trigger``; an unknown kind is an error that names it."""
    kind = trigger.get("kind")
    if kind not in KINDS:
        raise TriggerError(
            f"no evaluator for the trigger kind {kind!r}; this version evaluates: "
            + ", ".join(sorted(KINDS))
        )
    return KINDS[kind]


def can_forecast(trigger: Mapping[str, Any]) -> bool:
    """Whether the trigger's next fire time can be computed (false for an event or a check)."""
    return kind_of(trigger).next_after is not None


def is_polled(trigger: Mapping[str, Any]) -> bool:
    """Whether the trigger is a condition the tick has to ask about."""
    return kind_of(trigger).look_due is not None


def has_check(trigger: Mapping[str, Any]) -> bool:
    """:func:`is_polled`, and no for a kind this version does not know, which a paused job
    or a waiting retry may be of.

    >>> has_check({'kind': 'check'}), has_check({'kind': 'from-the-future'})
    (True, False)
    """
    return trigger.get("kind") in KINDS and is_polled(trigger)


def needs_clock(trigger: Mapping[str, Any]) -> bool:
    """Whether the job depends on the tick (an event's job runs without one)."""
    return can_forecast(trigger) or is_polled(trigger)


def look_due(
    trigger: Mapping[str, Any], *, state: Mapping[str, Any], now: datetime
) -> bool:
    """Whether it is time to ask the trigger's condition again (never, for one that has none).

    >>> t = {'kind': 'check', 'every_s': 300}
    >>> at = lambda m: datetime(2026, 12, 2, 10, m, tzinfo=timezone.utc)
    >>> asked = {'look_at': at(0).isoformat()}
    >>> [look_due(t, state=s, now=at(m)) for s, m in (({}, 0), (asked, 4), (asked, 5))]
    [True, False, True]
    """
    ask = kind_of(trigger).look_due
    return ask is not None and ask(trigger, state, now)


def next_fire(trigger: Mapping[str, Any], after: datetime) -> datetime | None:
    """The first instant strictly after ``after`` at which ``trigger`` fires, if any.

    ``None`` also for a trigger that cannot be forecast; ask :func:`can_forecast`.

    >>> t = {'kind': 'every', 'seconds': 3600, 'anchor': '2026-12-02T10:00:00+00:00'}
    >>> next_fire(t, datetime(2026, 12, 2, 10, 30, tzinfo=timezone.utc)).isoformat()
    '2026-12-02T11:00:00+00:00'
    """
    kind = kind_of(trigger)
    return kind.next_after(trigger, after) if kind.next_after else None


def min_gap_seconds(
    trigger: Mapping[str, Any], *, after: datetime, look: int = 60
) -> float | None:
    """The shortest time between two runs of the trigger, from its next ``look`` occurrences (``None``: fewer than two).

    >>> t = {'kind': 'every', 'seconds': 3600, 'anchor': '2026-12-02T10:00:00+00:00'}
    >>> min_gap_seconds(t, after=datetime(2026, 12, 2, 10, 30, tzinfo=timezone.utc))
    3600.0
    """
    found = upcoming(trigger, after=after, count=look) if can_forecast(trigger) else []
    gaps = [(b - a).total_seconds() for a, b in zip(found, found[1:])]
    return min(gaps) if gaps else None


def prev_fire(trigger: Mapping[str, Any], now: datetime) -> datetime | None:
    """The latest instant at or before ``now`` at which ``trigger`` fires, if any."""
    kind = kind_of(trigger)
    return kind.previous(trigger, now) if kind.previous else None


def due(
    trigger: Mapping[str, Any],
    *,
    state: Mapping[str, Any],
    since: datetime,
    now: datetime,
    all_missed: bool = False,
    until: str | None = None,
) -> Due | None:
    """The occurrence to fire now, or ``None``. What the tick calls, whatever the kind.

    For a kind on a timeline, occurrences missed since the last one handled (the
    machine was asleep) are coalesced: only the latest is returned, marked so. With
    ``all_missed``, the earliest unhandled one is returned instead, and the next call
    returns the one after it. With ``until`` (an ISO instant), "the latest" is the latest
    at or before it.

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
    """
    kind = kind_of(trigger)
    extra: dict[str, Any] = (
        {"all_missed": True} if all_missed else {}
    )  # a kind that predates it is not asked
    if until:
        extra["until"] = until
    return kind.due(trigger, state=state, since=since, now=now, **extra)


def first_unhandled(
    trigger: Mapping[str, Any],
    *,
    state: Mapping[str, Any],
    since: datetime,
    now: datetime | None = None,
) -> datetime | None:
    """The first occurrence not yet handled; ``None`` if finished or not forecastable.

    It can be in the past: an occurrence that came due while the machine slept.
    Pass ``now`` to disregard a remembered instant that lies in the future.
    """
    kind = kind_of(trigger)
    if kind.next_after is None:
        return None
    return kind.next_after(trigger, kind.cursor(state, since, now))


def finished(
    trigger: Mapping[str, Any],
    *,
    state: Mapping[str, Any],
    since: datetime,
    now: datetime | None = None,
) -> bool:
    """Whether the trigger will never fire again. A trigger that cannot be forecast never finishes."""
    return (
        can_forecast(trigger)
        and first_unhandled(trigger, state=state, since=since, now=now) is None
    )


def skip_to(
    trigger: Mapping[str, Any], state: Mapping[str, Any], now: datetime
) -> dict[str, Any]:
    """The state that forgets every occurrence before ``now``."""
    return kind_of(trigger).skip_to(trigger, state, now)


def upcoming(
    trigger: Mapping[str, Any], *, after: datetime, count: int = 3
) -> list[datetime]:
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


def describe(trigger: Mapping[str, Any]) -> str:
    """A trigger in plain words, for the line a person checks.

    >>> describe(calendar(times='07:00', weekdays='mon-fri', tz='Europe/Paris'))
    'at 07:00 on mon, tue, wed, thu, fri (Europe/Paris)'
    >>> describe({'kind': 'every', 'seconds': 5400, 'anchor': '2026-12-02T10:00:00+00:00'})
    'every 1h 30m'
    >>> describe({'kind': 'check', 'every_s': 300})
    'when its check becomes true (asked every 5m)'

    A check's command is left out on purpose: these words go into failure reports,
    which promise not to hold a command line.
    """
    kind = trigger.get("kind")
    if kind == "at":
        return "once at " + format_instant(instant(trigger["at"]))
    if kind == "every":
        return "every " + format_duration(trigger["seconds"])
    if kind == "calendar":
        times = trigger["times"]
        shown = (
            ", ".join(times)
            if len(times) <= 6
            else f"{len(times)} times a day ({times[0]} to {times[-1]})"
        )
        text = "at " + shown
        if trigger.get("weekdays"):
            text += " on " + ", ".join(trigger["weekdays"])
            if trigger.get("nth"):
                text += (
                    ", the "
                    + " and ".join(_ordinal(n) for n in trigger["nth"])
                    + " of the month"
                )
        elif trigger.get("days") or trigger.get("last_day"):
            parts = (
                ["day " + ", ".join(str(d) for d in trigger["days"]) + " of the month"]
                if trigger.get("days")
                else []
            ) + (["the last day of the month"] if trigger.get("last_day") else [])
            text += " on " + ", ".join(parts)
        elif not trigger.get("every"):
            text += " every day"
        if trigger.get("every"):
            every = trigger["every"]
            text += (
                (" on" if not trigger.get("weekdays") else ",")
                + f" every {_ordinal(every['n'])} {every['unit']}"
                + (
                    " counting from the week of "
                    if every["unit"] == "week"
                    else " counting from "
                )
                + every["anchor"]
            )
        if trigger.get("except_days"):
            text_end = ", except " + ", ".join(trigger["except_days"])
        else:
            text_end = ""
        if trigger.get("months"):
            text += " in " + ", ".join(MONTHS[m - 1] for m in trigger["months"])
        return text + text_end + (f" ({trigger['tz']})" if trigger.get("tz") else "")
    if kind == "event":
        whose = f" from {trigger['source']!r}" if trigger.get("source") else ""
        whose += f" about {trigger['subject']!r}" if trigger.get("subject") else ""
        return (
            f"whenever the event {trigger.get('event')!r}{whose} is fired from outside"
        )
    if kind == "check":
        often = format_duration(trigger["every_s"])
        return f"when its check becomes true (asked every {often})"
    return f"when the {kind!r} trigger fires"


def _check_trigger(
    check: Mapping[str, Any], *, every: str | None, timeout: str | None
) -> Trigger:
    every_s = parse_duration(every).total_seconds() if every else DFLT_CHECK_EVERY_S
    timeout_s = (
        parse_duration(timeout).total_seconds() if timeout else DFLT_CHECK_TIMEOUT_S
    )
    if every_s < MIN_EVERY_SECONDS:
        raise TriggerError(
            f"--check-every is at least {MIN_EVERY_SECONDS}s: the clock ticks once a minute"
        )
    if timeout_s > every_s:
        raise TriggerError(
            f"--check-timeout ({format_duration(timeout_s)}) must fit in --check-every "
            f"({format_duration(every_s)}), or one look would still run when the next is due"
        )
    trigger = {
        "kind": "check",
        "check": dict(check),
        "every_s": every_s,
        "timeout_s": timeout_s,
    }
    check_settings(trigger)
    return trigger


def build(
    *,
    now: datetime,
    at: str | None = None,
    in_: str | None = None,
    every: str | None = None,
    cron: str | None = None,
    times: str | Iterable[str] | None = None,
    weekdays: str | Iterable[str] | None = None,
    days: str | Iterable[Any] | None = None,
    months: str | Iterable[Any] | None = None,
    tz: str | None = None,
    on_event: str | None = None,
    event_source: str | None = None,
    event_subject: str | None = None,
    nth: str | Iterable[Any] | None = None,
    every_weeks: int | str | None = None,
    every_days: int | str | None = None,
    except_days: str | Iterable[Any] | None = None,
    anchor: str | None = None,
    check: Mapping[str, Any] | None = None,
    check_every: str | None = None,
    check_timeout: str | None = None,
) -> Trigger:
    """One trigger from the flat fields a command line carries; exactly one form.

    ``at`` or ``in_`` make a one-off, ``every`` an interval, ``cron`` or ``times``
    (with ``weekdays``, ``days``, ``months``) a calendar rule, ``on_event`` a job
    that runs only when something outside says so (``event_source`` and ``event_subject``
    narrow whose event, and about what, with ``*``). ``check`` (a command task) makes one
    that runs when the command's answer becomes true, asked every ``check_every``.

    >>> now = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
    >>> build(now=now, in_='10h')
    {'kind': 'at', 'at': '2026-12-02T20:00:00+00:00'}
    >>> build(now=now, every='30m')
    {'kind': 'every', 'seconds': 1800, 'anchor': '2026-12-02T10:30:00+00:00'}
    """
    forms = {
        "at": at,
        "in": in_,
        "every": every,
        "cron": cron,
        "times": times,
        "on-event": on_event,
        "when": check,
    }
    given = [name for name, value in forms.items() if value]
    if len(given) != 1:
        raise TriggerError(
            "say when with exactly one of: --at, --in, --every, --cron, --times, --on-event, --when"
            + (
                f" (got {', '.join('--' + g for g in given)})"
                if given
                else " (got none)"
            )
        )
    extras = (weekdays, days, months, nth, every_weeks, every_days, except_days, anchor)
    if any(extras) and not times:
        raise TriggerError(
            "--weekdays, --days, --months, --nth, --every-weeks, --every-days, --except and --anchor go with --times"
        )
    if (check_every or check_timeout) and not check:
        raise TriggerError("--check-every and --check-timeout go with --when")
    if (event_source or event_subject) and not on_event:
        raise TriggerError("--event-source and --event-subject go with --on-event")
    if check:
        return _check_trigger(check, every=check_every, timeout=check_timeout)
    if on_event:
        if not is_event_name(on_event):
            raise TriggerError(
                f"{on_event!r} cannot be an event name: {EVENT_NAME_RULE}"
            )
        only = {"source": event_source, "subject": event_subject}
        return {
            "kind": "event",
            "event": on_event,
            **{name: wanted for name, wanted in only.items() if wanted},
        }
    if at:
        when = parse_instant(at, now=now, tz=tz)
        if when <= now:
            raise TriggerError(f"{format_instant(when, tz)} is already past")
        return {"kind": "at", "at": when.isoformat(timespec="seconds")}
    if in_:
        return {
            "kind": "at",
            "at": (now + parse_duration(in_)).isoformat(timespec="seconds"),
        }
    if every:
        seconds = parse_duration(every).total_seconds()
        if seconds < MIN_EVERY_SECONDS:
            raise TriggerError(
                f"the shortest interval is {MIN_EVERY_SECONDS}s: the clock ticks once a minute"
            )
        if seconds != int(seconds):
            raise TriggerError("an interval is a whole number of seconds")
        seconds = int(seconds)
        first = now + timedelta(seconds=seconds)
        return {
            "kind": "every",
            "seconds": seconds,
            "anchor": first.isoformat(timespec="seconds"),
        }
    tz = (
        tz or local_zone_name()
    )  # pinned now: the tick may run with another environment
    trigger = (
        parse_cron(cron, tz=tz)
        if cron
        else calendar(
            times=times,
            weekdays=weekdays,
            days=days,
            months=months,
            tz=tz,
            nth=nth,
            every_weeks=every_weeks,
            every_days=every_days,
            except_days=except_days,
            anchor=anchor or _local(now, zone_of(tz)).date(),
        )
    )
    if next_fire(trigger, now) is None:
        raise TriggerError(f"this rule never fires: {describe(trigger)}")
    return trigger
