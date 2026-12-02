"""Trigger maths: parsing, next and previous fire, coalescing, clock changes."""

from datetime import datetime, timedelta, timezone

import pytest

from whenthen import triggers as t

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
