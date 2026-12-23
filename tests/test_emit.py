"""An event sent from outside: every job that listens runs once for it, in turn."""

import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import pytest

from whenthen import core, tools, triggers

NOW = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
MINUTE = timedelta(minutes=1)
SAY = "import json, os; e = json.load(open(os.environ['WHENTHEN_EVENT_FILE'])); print(e['id'], e.get('data'))"


@pytest.fixture
def started():
    return []


@pytest.fixture
def world(root, spawn_inline, started):
    """``emit`` and ``tick`` on one fake clock; runs happen in this process."""

    class World:
        now = NOW

        def add(self, name="job", *, on="build.done", code=SAY, source=None, subject=None, **policy):  # fmt: skip
            trigger = triggers.build(
                now=NOW, on_event=on, event_source=source, event_subject=subject
            )
            task = core.command_task([sys.executable, "-c", code])
            made = core.make_job(name, trigger=trigger, task=task, now=NOW, **policy)
            return core.put_job(made, root=root)

        def spawn(self, occurrence, *, root):
            started.append((occurrence["job"], occurrence["key"]))
            spawn_inline(occurrence, root=root)

        def emit(self, type="build.done", *, spawn=None, **event):
            return core.emit(
                type, root=root, now=self.now, spawn=spawn or self.spawn, **event
            )

        def tick(self, minutes=1, **seams):
            self.now += minutes * MINUTE
            return core.tick(root=root, now=self.now, **{"spawn": self.spawn, **seams})

        def statuses(self, *a, **k):
            return {j["job"]: j["status"] for j in self.emit(*a, **k)["jobs"]}

        def busy(self, monkeypatch):
            context = monkeypatch.context()
            patched = context.__enter__()
            patched.setattr(core, "running", lambda name, **k: {"status": "started"})
            return lambda: context.__exit__(None, None, None)

    return World()


def test_the_task_reads_the_event_and_its_data(world, root):
    world.add()
    out = world.emit(id="7", source="ci/main", subject="docs", data={"commit": "3f2"})
    assert out["jobs"] == [{"job": "job", "occurrence": "ci/main 7", "status": "started"}]  # fmt: skip
    assert "data" not in out["event"] and out["event"]["subject"] == "docs"
    (record,) = core.runs("job", root=root)
    assert record["status"] == "ok" and record["scheduled_for"] == core.iso(NOW)
    path = core.event_path("job", "ci/main 7", root)
    assert core.tail(core.runs_dir("job", root) / record["log"]) == "7 {'commit': '3f2'}"  # fmt: skip
    kept = json.loads(path.read_text())
    assert (kept["specversion"], kept["type"], kept["source"]) == ("1.0", "build.done", "ci/main")  # fmt: skip
    if os.name != "nt":
        assert path.stat().st_mode & 0o077 == 0


@pytest.mark.parametrize(
    ("wants", "event", "runs"),
    [
        ({}, {}, True),
        ({"on": "build.failed"}, {}, False),
        ({"source": "ci/*"}, {"source": "ci/main"}, True),
        ({"source": "ci/*"}, {"source": "other"}, False),
        ({"source": "ci/*"}, {}, False),
        ({"subject": "docs"}, {"subject": "docs"}, True),
        ({"subject": "docs"}, {"subject": "Docs"}, False),
        ({"source": "ci/*", "subject": "docs"}, {"source": "ci/main"}, False),
    ],
)
def test_a_job_runs_for_the_events_it_listens_to(world, wants, event, runs):
    world.add(**wants)
    assert bool(world.emit(**event)["jobs"]) is runs


def test_the_same_event_runs_a_job_once_and_another_runs_it_again(world, started):
    world.add("a")
    world.add("b")
    assert world.statuses(id="1") == {"a": "started", "b": "started"}
    assert world.statuses(id="1") == {"a": "duplicate", "b": "duplicate"}
    assert world.statuses(id="1", source="ci") == {"a": "started", "b": "started"}
    assert world.statuses() == {"a": "started", "b": "started"}  # no id: a new event
    assert len(started) == 6


def test_an_event_is_known_before_it_has_a_record_and_long_after(world, started):
    world.add()
    lost = lambda occurrence, *, root: None  # noqa: E731
    assert world.statuses(id="1", spawn=lost) == {"job": "started"}
    assert world.statuses(id="1") == {"job": "duplicate"}  # started, no record yet
    world.tick(minutes=3)
    assert world.statuses(id="2") == {"job": "started"}
    assert world.statuses(id="1") == {"job": "duplicate"}  # not the last one any more
    assert [key for _, key in started] == ["1", "2"]


def test_a_busy_job_gets_each_event_in_turn(world, started, monkeypatch):
    world.add()
    free = world.busy(monkeypatch)
    assert [world.statuses(id=i)["job"] for i in ("1", "2", "3", "2")] == [
        "queued", "queued", "queued", "duplicate",
    ]  # fmt: skip
    assert started == [] and world.tick()["fired"] == []
    free()
    for _ in range(4):
        world.tick()
    assert [key for _, key in started] == ["1", "2", "3"]


def test_an_event_never_replaces_one_whose_run_has_not_come_up(world, started):
    world.add()
    lost = lambda occurrence, *, root: None  # noqa: E731
    assert world.statuses(id="1", spawn=lost) == {"job": "started"}
    assert world.statuses(id="2") == {"job": "queued"}
    assert world.tick()["fired"] == []  # "1" was started a minute ago
    world.tick(minutes=3)  # called lost: started again
    world.tick()
    assert [key for _, key in started] == ["1", "2"]


def test_an_event_whose_run_never_comes_up_is_given_up_with_a_record(world, root):
    world.add()
    lost = lambda occurrence, *, root: None  # noqa: E731
    world.emit(id="1", spawn=lost)
    world.emit(id="2", spawn=lost)
    for _ in range(core.MAX_RESPAWNS + 2):
        world.tick(minutes=5, spawn=lost)
    statuses = {r["occurrence"]: r["status"] for r in core.runs("job", root=root)}
    assert statuses == {"1": "error"}
    assert core._state_of(core.state_store(root), "job")["last_key"] == "2"


def test_a_start_that_fails_keeps_the_event_and_what_came_meanwhile(world, started):
    world.add()

    def broken(occurrence, *, root):
        if not started:
            started.append("x")
            assert world.statuses(id="2", spawn=lambda *a, **k: None) == {"job": "queued"}  # fmt: skip
        raise OSError("no processes left")

    assert world.statuses(id="1", spawn=broken) == {"job": "queued"}
    started.clear()
    for _ in range(3):
        world.tick()
    assert [key for _, key in started] == ["1", "2"]


def test_an_event_waits_for_the_retry_of_the_one_before(world, started, tmp_path):
    code = f"import os, sys, pathlib; p = pathlib.Path({str(tmp_path / 'n')!r}); first = not p.exists(); p.write_text('x'); sys.exit(int(first))"
    world.now = core.utcnow()
    world.add(code=code, retry=1, retry_after_s=60)
    assert world.statuses(id="1") == {"job": "started"}
    assert world.statuses(id="2") == {"job": "queued"}
    for _ in range(4):
        world.tick()
    assert [key for _, key in started] == ["1", "1", "2"]


def test_an_old_event_respects_the_grace(world, root):
    world.add(misfire_grace_s=600)
    world.emit(id="old", at=NOW - 20 * MINUTE)
    world.emit(id="new", at=NOW - 5 * MINUTE)
    world.tick()
    assert {r["occurrence"]: r["status"] for r in core.runs("job", root=root)} == {"old": "missed", "new": "ok"}  # fmt: skip
    ahead = world.emit(id="ahead", at=NOW + 60 * MINUTE)
    assert ahead["event"]["time"] == core.iso(world.now)


def test_paused_ended_and_other_machines_jobs(world, root, monkeypatch):
    world.add("paused")
    world.add("once", count=1)
    world.add("elsewhere", machine="another-machine")
    core.set_paused("paused", True, root=root)
    assert world.statuses(id="1") == {"paused": "paused", "once": "started"}
    assert world.statuses(id="2") == {"paused": "paused", "once": "done"}
    core.set_paused("paused", False, root=root)
    assert world.statuses(id="1") == {"paused": "started", "once": "done"}


@pytest.mark.parametrize("then", ["paused and resumed", "replaced", "removed"])
def test_what_waited_is_forgotten_with_its_file(world, root, monkeypatch, then):
    job = world.add()
    free = world.busy(monkeypatch)
    world.emit(id="1")
    assert core.events_waiting("job", root=root) == 1
    if then == "replaced":
        core.put_job(job, replace=True, root=root)
    elif then == "removed":
        core.remove_job("job", root=root)
    else:
        core.set_paused("job", True, root=root)
        assert world.tick()["fired"] == []
        core.set_paused("job", False, root=root)
    free()
    assert core.events_waiting("job", root=root) == 0
    assert not core.event_path("job", "1", root).exists()
    assert world.tick()["fired"] == []


def test_the_events_file_goes_with_its_record(world, root, monkeypatch):
    monkeypatch.setitem(core._fire.__kwdefaults__, "keep_runs", 2)
    monkeypatch.setitem(core.fire.__kwdefaults__, "keep_runs", 2)
    world.add()
    for n in range(4):
        world.emit(id=str(n))
    left = {p.name for p in core.runs_dir("job", root).glob("*.event")}
    assert left == {"2.event", "3.event"}


def test_the_file_of_an_event_that_never_ran_goes_after_a_day(world, root):
    lost = lambda occurrence, *, root: None  # noqa: E731
    world.add()
    world.emit(id="lost", spawn=lost)
    core.set_paused("job", True, root=root)
    core.set_paused("job", False, root=root)  # what was claimed is forgotten
    left = core.event_path("job", "lost", root)
    world.emit(id="1")
    assert left.exists()  # its run may be starting
    os.utime(left, (time.time() - 90_000,) * 2)
    world.emit(id="2", spawn=lost)
    os.utime(core.event_path("job", "2", root), (time.time() - 90_000,) * 2)
    core.fire("job", occurrence="by-hand", root=root)
    assert not left.exists()
    assert core.event_path("job", "2", root).exists()  # claimed: its run may still come


def test_a_job_is_not_run_by_its_own_event_and_a_chain_ends(world, root, monkeypatch):
    world.add("a", on="ping")
    world.add("b", on="ping")
    monkeypatch.setenv(core.FIRE_ENV, "1")
    monkeypatch.setenv("WHENTHEN_JOB", "a")
    assert world.statuses("ping") == {"a": "itself", "b": "started"}
    sent = 0
    with pytest.raises(core.JobError, match="answer each other"):
        for sent in range(100):
            out = world.emit("ping", id=str(sent))
            path = core.event_path("b", out["event"]["id"], root)
            monkeypatch.setenv(core.EVENT_FILE_ENV, str(path))
    assert sent == core.MAX_EVENT_HOPS


def test_an_event_leaves_the_clocks_heartbeat_and_other_jobs_alone(world, root):
    world.add()
    task = core.command_task([sys.executable, "-c", ""])
    timed = core.make_job("timed", trigger=triggers.build(now=NOW, every="1m"), task=task, now=NOW)  # fmt: skip
    core.put_job(timed, root=root)
    world.now += 5 * MINUTE
    assert world.statuses() == {"job": "started"}
    assert not core.heartbeat_path(root).exists()
    assert core.runs("timed", root=root) == []


def test_an_event_never_costs_the_clock_a_tick(world, root):
    from whenthen.store import file_lock, lock_path

    world.add()
    with file_lock(lock_path(root, "tick")):
        assert world.statuses() == {"job": "started"}


def test_too_many_waiting_is_refused_and_a_damaged_state_is_none(world, root, monkeypatch):  # fmt: skip
    monkeypatch.setattr(core, "MAX_EVENTS_WAITING", 2)
    world.add()
    free = world.busy(monkeypatch)
    assert [world.statuses(id=str(n))["job"] for n in range(3)] == ["queued", "queued", "refused"]  # fmt: skip
    free()
    for damaged in ({"events": "x"}, {"events": [1, {"key": 3}, {"key": "k", "at": "soon"}]}):  # fmt: skip
        core.state_store(root)["job"] = damaged
        assert world.tick()["errors"] == [] and core.events_waiting("job", root=root) == 0  # fmt: skip
    assert world.statuses(id="after") == {"job": "started"}


@pytest.mark.parametrize(
    "event",
    [
        {"type": "no spaces"}, {"type": ""}, {"source": "a b"}, {"id": "a b"}, {"id": "x" * 201},
        {"type": "place.entered"}, {"type": "place.left", "subject": "home", "data": {"lat": 1}},
        {"subject": "two\nlines"}, {"subject": " "}, {"data": "x" * 70_000},
    ],
)  # fmt: skip
def test_what_cannot_be_an_event_is_refused(world, event):
    world.add()
    with pytest.raises(core.WhenthenError):
        world.emit(**event)


def test_an_event_waits_for_a_run_that_took_the_job_first(world, root, started, monkeypatch):  # fmt: skip
    """Claimed, and another run holds the job when its start comes: it waits, however long."""
    world.add()
    lost = lambda occurrence, *, root: None  # noqa: E731
    assert world.statuses(id="1", spawn=lost) == {"job": "started"}
    free = world.busy(monkeypatch)
    for _ in range(10):
        done = world.tick(minutes=5)
        assert (done["fired"], done["given_up"]) == ([], [])
    free()
    world.tick()
    assert started == [("job", "1")]
    assert [r["status"] for r in core.runs("job", root=root)] == ["ok"]


def test_a_pause_keeps_the_retry_of_a_run_that_did_start(world, root):
    world.now = core.utcnow()
    world.add(code="raise SystemExit(1)", retry=1, retry_after_s=60)
    assert world.statuses(id="1") == {"job": "started"}
    core.set_paused("job", True, root=root)
    core.set_paused("job", False, root=root)
    fired = [f for _ in range(4) for f in world.tick()["fired"]]
    assert [f.get("retry") for f in fired] == [2]
    assert core.runs("job", root=root)[0]["status"] == "failed"


def test_what_becomes_of_an_event_is_said_as_it_is(world, root, monkeypatch):
    world.add("late", misfire_grace_s=600)
    assert world.statuses(id="1", at=NOW - 20 * MINUTE) == {"late": "missed"}
    core.remove_job("late", root=root)

    def broken(occurrence, *, root):
        raise OSError("no processes left")

    world.add("job")
    (said,) = world.emit(id="1", spawn=broken)["jobs"]
    assert said["status"] == "queued" and "no processes left" in said["detail"]


def test_no_more_events_wait_than_a_job_has_runs_left(world, root, monkeypatch):
    world.add(count=2)
    free = world.busy(monkeypatch)
    assert [world.statuses(id=i)["job"] for i in "123"] == ["queued", "queued", "refused"]
    free()
    for _ in range(3):
        world.tick()
    assert [r["status"] for r in core.runs("job", root=root)] == ["ok", "ok"]


def test_the_last_run_of_a_count_is_not_promised_while_an_event_waits(world, root, started, monkeypatch):  # fmt: skip
    world.add(count=1, misfire_grace_s=60)
    free = world.busy(monkeypatch)
    assert [world.statuses(id=i)["job"] for i in "12"] == ["queued", "refused"]
    world.now += 5 * MINUTE
    free()
    world.tick()  # the first is missed: it used up no run
    assert [r["status"] for r in core.runs("job", root=root)] == ["missed"]
    assert [world.statuses(id=i)["job"] for i in "23"] == ["started", "done"]
    assert started == [("job", "2")]
    assert core.job_state(core.get_job("job", root=root), root=root) == "done"


def test_a_missed_event_does_not_begin_the_count_again(world, root, started):
    world.add(count=2, misfire_grace_s=60)
    world.emit(id="1")
    assert world.statuses(id="2", at=world.now - 10 * MINUTE) == {"job": "missed"}
    assert [world.statuses(id=i)["job"] for i in "345"] == ["started", "done", "done"]


def test_an_event_does_not_run_again_once_its_record_is_dropped(world, root, started, monkeypatch):  # fmt: skip
    monkeypatch.setitem(core._fire.__kwdefaults__, "keep_runs", 5)
    monkeypatch.setitem(core.fire.__kwdefaults__, "keep_runs", 5)
    world.now = core.utcnow()
    world.add(code="print(1)")
    world.emit(id="1")
    for n in range(8):  # each its own record, and none moves the last event
        core.fire("job", occurrence=f"hand-{n}", root=root)
    world.tick(minutes=5)
    assert started == [("job", "1")]
    assert len(core.runs("job", root=root)) == 6  # the five kept, and that one
    world.emit(id="2")
    core.fire("job", occurrence="hand-9", root=root)
    assert not core.event_path("job", "1", root).exists()  # and only while it is the last


def test_an_event_whose_start_is_lost_waits_for_a_retry(world, root, started, tmp_path):
    """Started, it would end the retry of the run that held the job."""
    ready = tmp_path / "ready"
    world.now = core.utcnow()
    code = f"import os, sys; sys.exit(not os.path.exists({str(ready)!r}))"
    world.add(code=code, retry=1, retry_after_s=60)
    world.emit(id="1", spawn=lambda occurrence, *, root: None)
    core.fire("job", occurrence="by-hand", root=root)
    ready.write_text("")
    for _ in range(4):
        world.tick(minutes=2)
    assert started == [("job", "by-hand"), ("job", "1")]
    assert {r["occurrence"]: r["status"] for r in core.runs("job", root=root)} == {"by-hand": "ok", "1": "ok"}  # fmt: skip


def test_a_relative_data_folder_is_the_same_one_for_the_run(world, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    job = {"task": core.command_task(["true"])}
    env = core.task_environment(job["task"], name="job", occurrence="1", root="data")
    assert env["WHENTHEN_DATA_DIR"] == str(tmp_path / "data")
    code = f"import os; os.chdir({str(tmp_path.parent)!r}); {SAY}"
    task = core.command_task([sys.executable, "-c", code])
    core.put_job(core.make_job("rel", trigger=triggers.build(now=NOW, on_event="e"), task=task, now=NOW), root="data")  # fmt: skip
    core.emit("e", id="1", root="data", now=NOW, spawn=lambda o, *, root: core.fire(o["job"], occurrence=o["key"], root=root))  # fmt: skip
    assert core.runs("rel", root="data")[0]["last_line"] == "1 None"


@pytest.mark.parametrize("bad", [5, ["x"], {"a": 1}, ""])
def test_a_damaged_last_occurrence_stops_no_run(world, root, bad):
    world.add(code="print(1)")
    core.state_store(root)["job"] = {"last_key": bad, "retry": {"key": "", "at": core.iso(NOW)}}  # fmt: skip
    assert world.tick()["errors"] == []
    assert core.fire("job", root=root)["status"] == "ok"
    assert world.tick()["errors"] == []
    assert world.statuses(id="1") == {"job": "started"}


def test_a_paused_job_is_run_by_hand_detached_or_not(world, root):
    world.add(code="print(1)")
    core.set_paused("job", True, root=root)
    assert core.fire("job", root=root)["status"] == "ok"
    said = core.fire_detached("job", root=root, spawn=lambda occurrence, *, root: None)
    assert said["status"] == "started"


def test_a_job_without_its_policy_is_said(world, root):
    path = core.data_dir(root) / "jobs" / "job.json"
    world.add()
    path.write_text(json.dumps({k: v for k, v in json.loads(path.read_text()).items() if k != "policy"}))  # fmt: skip
    assert [u["job"] for u in world.emit(id="1")["unreadable"]] == ["job"]


def test_a_damaged_job_is_said_apart_and_stops_no_event(world, root):
    world.add()
    for text in ("{not json", '{"name": "broken"}'):
        (core.data_dir(root) / "jobs" / "broken.json").write_text(text)
        out = world.emit(id=text[:6].strip().replace(" ", ""))
        assert [j["status"] for j in out["jobs"]] == ["started"]
        assert [u["job"] for u in out["unreadable"]] == ["broken"]
    out = tools.emit("nobody.listens", root=root)
    assert out.exit_status == 0 and "no job here listens" in out["note"]


def test_a_refused_event_ends_with_one(world, root, monkeypatch):
    monkeypatch.setattr(core, "MAX_EVENTS_WAITING", 0)
    world.add()
    assert tools.emit("build.done", root=root).exit_status == 1


def test_events_sent_at_the_same_time_are_all_kept(world, root, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    world.add()
    free = world.busy(monkeypatch)  # kept: the job is free again once this is dropped
    real = core.write_atomic

    def slow(path, text):
        time.sleep(0.02)  # between reading the job's state and writing it back
        return real(path, text)

    monkeypatch.setattr(core, "write_atomic", slow)
    with ThreadPoolExecutor(8) as pool:
        said = list(pool.map(lambda n: world.statuses(id=str(n))["job"], range(8)))
    assert said == ["queued"] * 8
    assert core.events_waiting("job", root=root) == 8
    free()


@pytest.mark.parametrize(
    ("pattern", "source", "runs"),
    [
        ("ci/[main]", "ci/[main]", True), ("ci/[main]", "ci/m", False),
        ("a?c", "abc", False), ("a?c", "a?c", True), ("[*]", "[x]", True), ("*", "", True),
    ],
)  # fmt: skip
def test_only_a_star_is_a_pattern(pattern, source, runs):
    trigger = {"kind": "event", "event": "e", "source": pattern}
    assert triggers.listens_for(trigger, {"type": "e", "source": source}) is runs


@pytest.mark.parametrize(
    "event",
    [
        {"subject": "48.8566,2.3522"}, {"subject": "-33.85 151.21"}, {"subject": "home", "source": "geo:48.85,2.35"},
        {"subject": "home", "id": "48.85;2.35"}, {"type": "Place.entered", "subject": "home", "data": {"lat": 1}},
        {"type": "place:entered", "subject": "home", "data": {"lat": 1}},
        *({"subject": s} for s in (
            "48.8584° N, 2.2945° E", "lat 48.8584 / lon 2.2945", "lat=48", "48,8584 2,2945", "+48.8584+002.2945/",
            "48°51'30\"N 2°17'40\"E", "N48.8584 E2.2945", "(48.8584),(2.2945)", "8FW4V75V+8Q",
            "https://maps.example/@48.8584,2.2945,17z", "https://maps.example/?q=48.8584&ll=2.2945",
            "51.5,-0.1278", "48.9,2.4", "48.85:2.35", "48.85N,2.35E", "48.9 N 2.4 E", "N48.85 E2.35", "48.8584,2",
            "48,2.2945", "https://maps.example/?q=48.85%2C2.35", "lat=minus 33.92", "latitude:approx.48.85", "lat: about 48.8", "lat=(home)48.85", "x?u=https%3A%2F%2Fm.example%2F%3Fq%3D48.85%252C2.35",
            "lat: 48", "long=-2", "lat=N48", "lat=\u221233.92 lon=\u221270.71", "\u221233.92,\u221270.71",
            "lat:[48.9] lon:[2.4]", "lat={48.85}", "lat=<48.85>", "lat==48.9", "latitude: ~48.85", "lat=south 33.9",
            "lat 48.9 lon 2.4", "48.9\u00b0, 2.4\u00b0", "48.9\u00ba 2.4\u00ba", "48.85\uff0c2.35", "48,85;2,35",
            "48.85      ,      2.35", "48.85|2.35", "48.85+2.35", "ll=48.85&2.35",
        )),
    ],
)  # fmt: skip
def test_a_place_says_no_position(world, event):
    with pytest.raises(core.JobError, match="no position"):
        world.emit(**{"type": "place.entered", **event})


def test_a_number_in_another_event_is_no_position(world):
    world.add()
    assert world.statuses(subject="v1.2 1.3") == {"job": "started"}
    assert world.statuses("place.entered", subject="Platform 2.5") == {}


@pytest.mark.parametrize(
    "given",
    [
        {"source": "192.168.1.20"}, {"source": "100.101.102.3"}, {"source": "phone/18.10.2"}, {"id": "2026.12.22"},
        {"source": "shortcuts/3.14.15"}, {"id": "1766400000.123456"}, {"id": "2026-12-22T10:00:00.123+01:00"},
        {"subject": "long:term"}, {"source": "lat=home"}, {"subject": "Room 12, 3"}, {"subject": "Gate 12.5 S"},
        {"source": "10.0.0.7:8080"}, {"source": "http://192.168.1.20:8080/a%20b"}, {"id": "10:00:01.25"},
        {"subject": "Long 5 pier"}, {"subject": "Lat floor 3"},
        {"subject": "100% open"}, {"source": "phone/18.10.2,iOS"}, {"subject": "Room 1.2-1.4"}, {"subject": "Gate 12.5 B 3.1"}, {"subject": "Doors 09.30-10.15"},
    ],
)  # fmt: skip
def test_a_name_with_numbers_is_no_position(world, given):
    world.emit("place.entered", **{"subject": "home", **given})


# The verbs


@pytest.mark.parametrize(
    "given",
    [
        {"at": "tomorrow"}, {"at": "0001-01-01T00:00:00+14:00"}, {"data": '"\\ud800"'},
        {"data": "[" * 20_000 + "]" * 20_000}, {"data": "NaN"}, {"data": "1e999"},
    ],
)  # fmt: skip
def test_what_cannot_be_sent_is_one_line(root, given):
    with pytest.raises(core.WhenthenError):
        tools.emit("e", root=root, **given)


def finished(name, root, *, count=1):
    for _ in range(200):
        found = core.runs(name, root=root)
        if len(found) >= count and all(r["status"] != "started" for r in found):
            return found
        time.sleep(0.1)
    raise AssertionError(f"{name} did not end: {core.runs(name, root=root)}")


def test_an_id_may_start_with_a_dash(root):
    tools.add("job", command=f'{sys.executable} -c ""', on_event="e", confirmed_by="a test", root=root)  # fmt: skip
    assert tools.emit("e", id="-abc", root=root)["jobs"][0]["status"] == "started"
    (record,) = finished("job", root)
    assert (record["occurrence"], record["status"]) == ("-abc", "ok")


def test_a_run_that_emits_is_heard_in_its_own_installation(root, monkeypatch, tmp_path):
    monkeypatch.setenv("WHENTHEN_DATA_DIR", str(tmp_path / "the-default-one"))
    here = os.pathsep.join(sys.path)
    tools.add("a", command=f"{sys.executable} -m whenthen emit b.go", env=[f"PYTHONPATH={here}"], on_event="a.go", confirmed_by="a test", root=root)  # fmt: skip
    tools.add("b", command=f'{sys.executable} -c ""', on_event="b.go", confirmed_by="a test", root=root)  # fmt: skip
    tools.emit("a.go", root=root)
    assert finished("a", root)[0]["status"] == "ok"
    assert finished("b", root)[0]["status"] == "ok"


def test_a_detached_fire_says_that_the_job_is_busy(root, monkeypatch):
    tools.add("job", command="echo hi", on_event="e", root=root)
    monkeypatch.setattr(core, "running", lambda name, **k: {"status": "started"})
    assert tools.fire("job", occurrence="k", detach=True, root=root)["status"] == "busy"


def test_the_verb_takes_json_and_says_when_nobody_listens(root, tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(core, "_spawn_fire", lambda occurrence, **k: sent.append(occurrence["key"]))  # fmt: skip
    out = tools.emit("nobody.cares", root=root)
    assert out["jobs"] == [] and "no job here listens" in out["note"]
    tools.add("job", command="echo hi", on_event="build.done", event_source="ci/*", root=root)  # fmt: skip
    (tmp_path / "data.json").write_text('{"n": 1}')
    out = tools.emit("build.done", source="ci/x", id="1", from_=str(tmp_path / "data.json"), root=root)  # fmt: skip
    assert out["jobs"][0]["status"] == "started" and out.exit_status == 0
    kept = json.loads(core.event_path("job", "ci/x 1", root).read_text())
    assert kept["data"] == {"n": 1} and sent == ["ci/x 1"]
    out = tools.emit("build.done", source="ci/x", id="2", root=root)
    assert out["jobs"][0]["status"] == "queued" and "no clock ticks here" in out["note"]
    (row,) = tools.ls(root=root)
    assert row["state"] == "waiting" and row["events_waiting"] == 1
    assert "from 'ci/*'" in row["when"]
    with pytest.raises(core.JobError, match="is JSON"):
        tools.emit("build.done", data="{not json", root=root)


def test_a_place_is_a_name(world):
    world.add(on="place.entered", subject="home", code="")
    assert world.statuses("place.entered", subject="home") == {"job": "started"}
    assert world.statuses("place.entered", subject="office") == {}


def test_a_source_needs_an_event(root):
    with pytest.raises(core.WhenthenError, match="go with --on-event"):
        tools.add("job", command="echo hi", every="5m", event_source="x", root=root)


def test_fire_can_return_at_once(root, tmp_path):
    """No test double: the run happens in a process of its own, and is run once."""
    marker = tmp_path / "ran"
    tools.add("job", command=f"{sys.executable} -c \"import time; time.sleep(1); open('{marker.as_posix()}', 'a').write('x')\"", on_event="e", confirmed_by="a test", root=root)  # fmt: skip
    began = time.monotonic()
    assert tools.fire("job", occurrence="k", detach=True, root=root)["status"] == "started"  # fmt: skip
    assert time.monotonic() - began < 1
    for _ in range(200):
        found = core.runs("job", root=root)
        if found and found[0]["status"] == "ok":
            break
        time.sleep(0.1)
    assert marker.read_text() == "x" and found[0]["source"] == "manual"
    assert tools.fire("job", occurrence="k", detach=True, root=root)["status"] == "duplicate"  # fmt: skip


def test_emit_starts_a_real_run(root):
    tools.add("job", command=f'{sys.executable} -c "{SAY}"', on_event="e", confirmed_by="a test", root=root)  # fmt: skip
    assert tools.emit("e", id="1", data='"hello"', root=root)["jobs"][0]["status"] == "started"  # fmt: skip
    for _ in range(200):
        found = core.runs("job", root=root)
        if found and found[0]["status"] == "ok":
            break
        time.sleep(0.1)
    assert core.tail(core.runs_dir("job", root) / found[0]["log"]) == "1 hello"


def test_a_long_text_of_spaces_is_read_at_once(world):
    began = time.process_time()
    for made in ("1.25" + " " * 190 + "kg", "1.25 " * 40, "lat=" + " " * 190 + "x", "1.234" + "-" * 190,
                 "1.2" + " \u00b0" * 90, "%25" * 60, "lat " * 50, "1,2;" * 50):  # fmt: skip
        core._says_position(made)
    assert time.process_time() - began < 1
