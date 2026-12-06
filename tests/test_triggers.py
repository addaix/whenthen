"""Trigger maths: parsing, next and previous fire, coalescing, clock changes."""

from datetime import datetime, timedelta, timezone

import pytest

from whenthen import triggers as t
from whenthen import triggers

UTC = timezone.utc


def at(*args):
    return datetime(*args, tzinfo=UTC)


NOW = at(2026, 12, 2, 10, 0)


def test_duration_forms():
    assert t.parse_duration("90s") == timedelta(seconds=90)
    assert t.parse_duration("1h30m") == timedelta(minutes=90)
    assert t.parse_duration("2d") == timedelta(days=2)
    for bad in ("", "soon", "10", "h3", "3h later"):
        with pytest.raises(t.TriggerError):
            t.parse_duration(bad)


def test_build_takes_exactly_one_form():
    with pytest.raises(t.TriggerError, match="exactly one"):
        t.build(now=NOW)
    with pytest.raises(t.TriggerError, match="exactly one"):
        t.build(now=NOW, in_="1h", every="1h")
    with pytest.raises(t.TriggerError, match="go with --times"):
        t.build(now=NOW, every="1h", weekdays="mon")


def test_one_off_in_and_at():
    assert t.build(now=NOW, in_="10h") == {
        "kind": "at",
        "at": "2026-12-02T20:00:00+00:00",
    }
    assert (
        t.build(now=NOW, at="2026-12-03T07:00", tz="UTC")["at"]
        == "2026-12-03T07:00:00+00:00"
    )
    # HH:MM already past today means tomorrow
    assert t.build(now=NOW, at="09:00", tz="UTC")["at"] == "2026-12-03T09:00:00+00:00"
    with pytest.raises(t.TriggerError, match="already past"):
        t.build(now=NOW, at="2026-12-01T07:00", tz="UTC")
    with pytest.raises(t.TriggerError, match="no time"):
        t.build(now=NOW, at="2026-12-03")


def test_one_off_fires_once():
    trig = t.build(now=NOW, in_="10h")
    assert t.next_fire(trig, NOW) == at(2026, 12, 2, 20, 0)
    assert t.next_fire(trig, at(2026, 12, 2, 20, 0)) is None
    assert t.due(trig, state={}, since=NOW, now=at(2026, 12, 2, 19, 59)) is None
    # two days late (the machine slept): still due, once, not coalesced
    late = t.due(trig, state={}, since=NOW, now=at(2026, 12, 4, 8, 0))
    assert (late.scheduled_for, late.coalesced, late.key) == (
        at(2026, 12, 2, 20, 0),
        False,
        "20261202T200000Z",
    )
    assert t.due(trig, state=late.state, since=NOW, now=at(2026, 12, 4, 8, 1)) is None
    assert t.finished(trig, state=late.state, since=NOW) and not t.finished(
        trig, state={}, since=NOW
    )


def test_every_any_interval_and_coalescing():
    trig = t.build(now=NOW, every="90m")  # no cron expression can say this
    assert [w.strftime("%H:%M") for w in t.upcoming(trig, after=NOW, count=3)] == [
        "11:30",
        "13:00",
        "14:30",
    ]
    found = t.due(trig, state={}, since=NOW, now=at(2026, 12, 2, 16, 10))
    assert (found.scheduled_for, found.coalesced) == (at(2026, 12, 2, 16, 0), True)
    assert (
        t.due(trig, state=found.state, since=NOW, now=at(2026, 12, 2, 16, 10)) is None
    )
    with pytest.raises(t.TriggerError, match="shortest interval"):
        t.build(now=NOW, every="10s")


def test_calendar_weekdays_and_days():
    trig = t.build(now=NOW, times="07:00,19:00", weekdays="mon-fri", tz="UTC")
    fires = t.upcoming(trig, after=NOW, count=4)  # 2 Dec 2026 is a Wednesday
    assert [f"{w:%a %H}" for w in fires] == ["Wed 19", "Thu 07", "Thu 19", "Fri 07"]
    monthly = t.build(now=NOW, times="06:00", days="1,15", tz="UTC")
    assert [w.day for w in t.upcoming(monthly, after=NOW, count=3)] == [15, 1, 15]
    assert t.prev_fire(monthly, NOW) == at(2026, 12, 1, 6, 0)


def test_calendar_refuses_ambiguous_and_impossible_rules():
    with pytest.raises(t.TriggerError, match="not both"):
        t.build(now=NOW, times="07:00", weekdays="mon", days="1")
    with pytest.raises(t.TriggerError, match="never fires"):
        t.build(now=NOW, times="07:00", days="31", months="feb")
    with pytest.raises(t.TriggerError, match="unknown time zone"):
        t.build(now=NOW, times="07:00", tz="Mars/Olympus")


def test_cron_is_input_only_and_becomes_the_calendar_form():
    trig = t.build(now=NOW, cron="0 6 * * 1-6", tz="UTC")
    assert trig == t.calendar(times="06:00", weekdays="mon-sat", tz="UTC")
    assert t.parse_cron("0 9 * * 0")["weekdays"] == ["sun"]
    assert t.parse_cron("0 9 * * 7")["weekdays"] == ["sun"]
    assert t.parse_cron("*/30 8-9 1 jan *") == t.calendar(
        times="08:00,08:30,09:00,09:30", days="1", months="1"
    )
    with pytest.raises(t.TriggerError, match="five fields"):
        t.parse_cron("0 6 * *")
    with pytest.raises(t.TriggerError, match="not both"):
        t.parse_cron("0 6 1 * 1")


def test_daily_job_runs_once_on_both_clock_change_days():
    # Europe/Paris 2026: clocks go forward on 29 March (02:00 -> 03:00), back on 25 October.
    trig = t.calendar(times="02:30", tz="Europe/Paris")
    spring = t.upcoming(trig, after=at(2026, 3, 28, 12, 0), count=2)
    assert spring == [
        at(2026, 3, 29, 1, 30),
        at(2026, 3, 30, 0, 30),
    ]  # 03:30 CEST, then 02:30 CEST
    autumn = t.upcoming(trig, after=at(2026, 10, 24, 12, 0), count=2)
    assert autumn == [
        at(2026, 10, 25, 0, 30),
        at(2026, 10, 26, 1, 30),
    ]  # first 02:30 only


def test_next_and_prev_agree():
    trig = t.calendar(times="07:00,19:00", weekdays="mon,thu", tz="Europe/Paris")
    cursor = NOW
    for _ in range(20):
        nxt = t.next_fire(trig, cursor)
        assert nxt > cursor
        assert t.prev_fire(trig, nxt) == nxt
        assert (
            t.prev_fire(trig, nxt - timedelta(seconds=1)) <= cursor
            or t.prev_fire(trig, nxt - timedelta(seconds=1)) < nxt
        )
        cursor = nxt


def test_unknown_kind_is_named():
    with pytest.raises(
        t.TriggerError, match="no evaluator for the trigger kind 'place'"
    ):
        t.next_fire({"kind": "place", "place": "home"}, NOW)


def test_describe_reads_as_a_sentence():
    assert t.describe(t.calendar(times="07:00")) == "at 07:00 every day"
    assert (
        t.describe(t.calendar(times="06:00", days="1,15"))
        == "at 06:00 on day 1, 15 of the month"
    )
    assert t.describe(t.build(now=NOW, every="1d")) == "every 1d"
    assert t.key_of(at(2026, 12, 3, 6, 0)) == "20261203T060000Z"


def test_an_event_trigger_is_never_due_never_finished_and_not_forecast():
    trig = t.build(now=NOW, on_event="build-finished")
    assert trig == {"kind": "event", "event": "build-finished"}
    assert t.due(trig, state={}, since=NOW, now=at(2030, 1, 1)) is None
    assert not t.can_forecast(trig) and not t.finished(trig, state={}, since=NOW)
    assert t.next_fire(trig, NOW) is None and t.upcoming(trig, after=NOW) == []
    assert (
        t.describe(trig) == "whenever the event 'build-finished' is fired from outside"
    )
    with pytest.raises(t.TriggerError, match="cannot be an event name"):
        t.build(now=NOW, on_event="two words")


def test_a_new_kind_is_one_entry_and_the_tick_question_is_the_same(monkeypatch):
    """A polled condition: its own key, its own state, no instants involved."""

    def due(trigger, *, state, since, now):
        level = trigger["level"]
        if level <= trigger["above"] or state.get("was_above"):
            return None if level > trigger["above"] else None
        return t.Due(
            key=f"above-{now:%Y%m%dT%H%M}",
            scheduled_for=None,
            coalesced=False,
            state={"was_above": True},
        )

    monkeypatch.setitem(t.KINDS, "level", t.Kind(due=due))
    trig = {"kind": "level", "level": 9, "above": 5}
    found = t.due(trig, state={}, since=NOW, now=NOW)
    assert found.key == "above-20261202T1000" and found.scheduled_for is None
    assert (
        t.due(trig, state=found.state, since=NOW, now=NOW) is None
    )  # an edge fires once
    assert not t.can_forecast(trig) and not t.finished(trig, state={}, since=NOW)


def test_inputs_that_used_to_be_guessed_are_refused():
    for bad in (
        {"weekdays": "1-5"},
        {"weekdays": "monkey,thunder"},
        {"months": "marmalade"},
        {"days": "\u00b2"},
        {"days": "\uff11"},
    ):
        with pytest.raises(t.TriggerError):
            t.calendar(times="07:00", **bad)
    assert t.calendar(times="07:00", weekdays="Monday,thu", months="March")[
        "weekdays"
    ] == ["mon", "thu"]
    for bad in (
        "20261203",
        "20261203T0700",
        "2026-12-03T07:00+0100",
        "2026-12-03T07:00:00.5",
    ):
        with pytest.raises(t.TriggerError):
            t.parse_instant(bad, now=NOW, tz="UTC")
    assert (
        t.parse_instant("2026-12-03 07:00:30+01:00", now=NOW).isoformat()
        == "2026-12-03T07:00:30+01:00"
    )
    for far in ("9999-12-31T23:59", "0001-01-01T00:00+00:00"):
        with pytest.raises(t.TriggerError, match="years away"):
            t.parse_instant(far, now=NOW, tz="Pacific/Kiritimati")
    with pytest.raises(t.TriggerError, match="whole number of seconds"):
        t.build(now=NOW, every="600.5s")
    with pytest.raises(t.TriggerError, match="out of range"):
        t.parse_duration("99999999999d")


def test_a_calendar_rule_stores_the_zone_it_was_added_in(monkeypatch):
    monkeypatch.setenv("TZ", "America/Los_Angeles")
    assert t.build(now=NOW, times="07:00")["tz"] == "America/Los_Angeles"
    assert t.build(now=NOW, times="07:00", tz="Europe/Paris")["tz"] == "Europe/Paris"


def test_an_every_hour_rule_has_no_hole_when_clocks_go_back():
    trig = t.parse_cron("0 * * * *", tz="Europe/Paris")
    when, seen = at(2026, 10, 24, 22, 30), []
    for _ in range(6):
        when = t.next_fire(trig, when)
        seen.append(when.hour)
    assert seen == [23, 0, 1, 2, 3, 4]  # UTC hours: none skipped on 25 October 2026
    daily = t.calendar(times="02:30", tz="Europe/Paris")
    first = t.next_fire(daily, at(2026, 10, 24, 22, 30))
    assert (t.next_fire(daily, first) - first) > timedelta(
        hours=23
    )  # a daily job still runs once


def _fires(trigger, start, count):
    out, after = [], start
    for _ in range(count):
        after = triggers.next_fire(trigger, after)
        out.append(after.date().isoformat())
    return out


def test_the_last_day_of_the_month_including_february():
    rule = triggers.calendar(times="23:00", days="last", tz="UTC")
    start = datetime(2027, 1, 15, tzinfo=timezone.utc)
    assert _fires(rule, start, 3) == ["2027-01-31", "2027-02-28", "2027-03-31"]
    assert _fires(rule, datetime(2028, 2, 1, tzinfo=timezone.utc), 1) == ["2028-02-29"]
    mixed = triggers.calendar(times="09:00", days="1,last", tz="UTC")
    assert _fires(mixed, datetime(2027, 1, 2, tzinfo=timezone.utc), 3) == [
        "2027-01-31", "2027-02-01", "2027-02-28",
    ]  # fmt: skip


def test_the_nth_weekday_of_the_month():
    first_monday = triggers.calendar(times="09:00", weekdays="mon", nth="1", tz="UTC")
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    assert _fires(first_monday, start, 3) == ["2026-12-07", "2027-01-04", "2027-02-01"]
    last_friday = triggers.calendar(times="09:00", weekdays="fri", nth="last", tz="UTC")
    assert _fires(last_friday, start, 3) == ["2026-12-25", "2027-01-29", "2027-02-26"]
    both = triggers.calendar(times="09:00", weekdays="tue", nth="2,4", tz="UTC")
    assert _fires(both, start, 3) == ["2026-12-08", "2026-12-22", "2027-01-12"]


def test_every_other_week_and_every_third_day_count_from_the_anchor():
    other_friday = triggers.calendar(
        times="09:00", weekdays="fri", every_weeks=2, anchor="2026-12-02", tz="UTC"
    )  # the week of Mon 30 Nov is week 0, so Fri 4 Dec fires
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    assert _fires(other_friday, start, 3) == ["2026-12-04", "2026-12-18", "2027-01-01"]
    third_day = triggers.calendar(times="09:00", every_days=3, anchor="2026-12-01", tz="UTC")
    assert _fires(third_day, datetime(2026, 12, 1, 10, tzinfo=timezone.utc), 3) == [
        "2026-12-04", "2026-12-07", "2026-12-10",
    ]  # fmt: skip
    before = datetime(2026, 11, 1, tzinfo=timezone.utc)  # it counts backwards as well
    assert _fires(third_day, before, 1) == ["2026-11-01"]


def test_days_can_be_skipped():
    rule = triggers.calendar(times="09:00", days="24,25,26", months="dec", except_days="12-25,2026-12-26", tz="UTC")
    assert _fires(rule, datetime(2026, 12, 1, tzinfo=timezone.utc), 2) == ["2026-12-24", "2027-12-24"]
    triggers.calendar(times="09:00", except_days="02-29", tz="UTC")


def test_what_cannot_be_said_is_refused_with_the_reason():
    bad = [
        dict(nth="1"),  # which weekday?
        dict(weekdays="mon", nth="6"),
        dict(weekdays="mon", nth="second"),
        dict(every_weeks=2),
        dict(weekdays="mon", every_weeks=1),
        dict(weekdays="mon", every_weeks=2, every_days=3),
        dict(weekdays="mon", every_days=3),
        dict(days="1", weekdays="mon"),
        dict(days="last", weekdays="mon"),
        dict(except_days="13-45"),
        dict(except_days="christmas"),
        dict(every_days=2, anchor="soon"),
    ]
    for extra in bad:
        with pytest.raises(triggers.TriggerError):
            triggers.calendar(times="09:00", tz="UTC", **extra)


def test_build_anchors_every_other_friday_on_the_day_it_was_asked():
    now = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)  # a Wednesday
    rule = triggers.build(now=now, times="09:00", weekdays="fri", every_weeks="2", tz="UTC")
    assert rule["every"] == {"unit": "week", "n": 2, "anchor": "2026-11-30"}
    assert triggers.describe(rule) == "at 09:00 on fri, every 2nd week counting from the week of 2026-11-30 (UTC)"
    assert _fires(rule, now, 2) == ["2026-12-04", "2026-12-18"]
    with pytest.raises(triggers.TriggerError, match="go with --times"):
        triggers.build(now=now, every="1h", nth="1")
