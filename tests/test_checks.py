"""A job that runs when a command's answer becomes true: once per change, never on doubt."""

import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

from whenthen import alerts, checks, core, tools, triggers
from whenthen.store import file_lock, lock_path

UTC = timezone.utc
NOW = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
MINUTE = timedelta(minutes=1)


class World:
    """A job watching a file that holds the exit status its check ends with."""

    def __init__(self, root, tmp_path, spawn):
        self.root, self.spawn, self.now = root, spawn, NOW
        self.answer = tmp_path / "answer"
        self.looked = []
        self.say(1)

    def say(self, code):
        self.answer.write_text(str(code))

    def add(self, name="job", *, code="print('ran')", every="1m", **more):
        ask = f"import sys; sys.exit(int(open({str(self.answer)!r}).read()))"
        policy = {
            k: more.pop(k)
            for k in list(more)
            if k in ("overlap", "until", "count", "misfire_grace_s", "machine")
        }
        made = core.make_job(
            name,
            trigger=triggers.build(
                now=self.now, check=core.command_task([sys.executable, "-c", ask]),
                check_every=every, **more,
            ),
            task=core.command_task([sys.executable, "-c", code]), now=self.now, **policy,
        )  # fmt: skip
        return core.put_job(made, root=self.root)

    def look(self, name, *, root):
        self.looked.append(name)
        return checks.look(name, root=root, now=self.now)

    def tick(self, minutes=1, **seams):
        self.now += minutes * MINUTE
        seams = {"spawn": self.spawn, "look": self.look, **seams}
        return core.tick(root=self.root, now=self.now, **seams)

    def fired(self, *answers):
        """How many runs start over ticks a minute apart, the check answering these."""
        count = 0
        for answer in answers:
            self.say(answer)
            count += len(self.tick()["fired"])
        return count + len(self.tick(look=lambda *a, **k: None)["fired"])


@pytest.fixture
def world(root, tmp_path, spawn_inline):
    return World(root, tmp_path, spawn_inline)


@pytest.mark.parametrize(
    ("answers", "runs"),
    [
        ((1, 0), 1),
        ((1, 0, 0, 0), 1),  # once, not while it stays true
        ((0, 0), 0),  # true when first asked: nothing changed
        ((0, 1, 0), 1),
        ((1, 0, 1, 0), 2),
        ((1, 2, 0), 1),  # an unknown answer leaves the last one standing
        ((0, 2, 0), 0),
        ((2, 0), 0),
        ((1, 2, 2), 0),  # unknown is not yes
        ((0, 2, 1), 0),
    ],
)
def test_the_job_runs_once_per_change_from_no_to_yes(world, answers, runs):
    world.add()
    assert world.fired(*answers) == runs
    assert len(core.runs("job", root=world.root)) == runs


def test_the_run_is_keyed_and_dated_by_the_change(world):
    world.add()
    world.fired(1, 0)
    (record,) = core.runs("job", root=world.root)
    assert record["occurrence"] == "20261202T100200Z" and record["status"] == "ok"
    assert record["scheduled_for"] == "2026-12-02T10:02:00+00:00"


def test_it_is_asked_as_often_as_it_says(world):
    world.add(every="5m")
    for _ in range(11):
        world.tick()
    assert len(world.looked) == 3  # at 1, 6 and 11 minutes


def test_a_tick_a_few_seconds_early_still_asks(world):
    world.add(every="1m")
    world.tick()
    world.tick(minutes=55 / 60)
    assert len(world.looked) == 2


def test_a_clock_that_was_ahead_does_not_stop_the_asking(world):
    world.add()
    world.tick(minutes=60 * 24 * 365)
    world.now = NOW
    world.tick()
    assert len(world.looked) == 2


def test_a_change_waits_for_the_run_in_progress(world, monkeypatch):
    world.add()
    world.say(1), world.tick()
    world.say(0), world.tick()
    with monkeypatch.context() as busy:
        busy.setattr(core, "running", lambda name, **k: {"status": "started"})
        assert world.tick()["fired"] == []
    assert len(world.tick()["fired"]) == 1


def test_a_run_that_cannot_start_gives_the_change_back(world):
    world.add()
    world.say(1), world.tick()
    world.say(0), world.tick()

    def broken(occurrence, *, root):
        raise OSError("no processes left")

    assert world.tick(spawn=broken)["errors"][0]["job"] == "job"
    assert len(world.tick()["fired"]) == 1
    assert world.tick()["fired"] == []


def test_too_late_a_change_is_recorded_as_missed(world):
    world.add(misfire_grace_s=600)
    world.say(1), world.tick()
    world.say(0), world.tick()
    assert world.tick(minutes=30)["missed"] == [
        {"job": "job", "occurrence": "20261202T100200Z"}
    ]


def test_a_paused_job_is_not_asked_and_starts_afresh(world):
    world.add()
    world.say(1), world.tick()
    core.set_paused("job", True, root=world.root)
    world.say(0)
    assert world.fired(0, 0) == 0 and len(world.looked) == 1
    core.set_paused("job", False, root=world.root)
    assert world.fired(0, 0) == 0  # it became true while paused: not replayed
    assert world.fired(1, 0) == 1


def test_a_job_that_is_over_is_not_asked(world):
    world.add("counted", count=1)
    world.add("dated", until=core.iso(NOW + 10 * MINUTE))
    world.add("elsewhere", machine="another-machine")
    world.fired(1, 0)
    world.looked.clear()
    assert world.fired(1, 0) == 1 and set(world.looked) == {"dated"}
    world.tick(minutes=20)
    assert world.looked.count("dated") == 2
    states = {
        name: core.job_state(core.get_job(name, root=world.root), root=world.root, now=world.now)
        for name in ("counted", "dated")
    }  # fmt: skip
    assert states == {"counted": "done", "dated": "done"}


def test_a_check_past_its_limit_or_unable_to_start_is_unknown(world, tmp_path):
    slow = core.command_task([sys.executable, "-c", "import time; time.sleep(60)"])
    job = {"name": "job", "trigger": {"check": slow, "every_s": 60, "timeout_s": 0.5}}
    began = time.monotonic()
    answer, why = checks.ask(job)
    assert answer is None and "stopped after" in why and time.monotonic() - began < 20
    gone = {**slow, "argv": [str(tmp_path / "gone")]}
    assert (
        checks.ask({**job, "trigger": {"check": gone, "every_s": 60, "timeout_s": 5}})[
            0
        ]
        is None
    )
    no_env = {**slow, "env_file": str(tmp_path / "gone.env")}
    answer, why = checks.ask(
        {**job, "trigger": {"check": no_env, "every_s": 60, "timeout_s": 5}}
    )
    assert answer is None and "FileNotFoundError" in why
    says = core.command_task(
        [sys.executable, "-c", "print('no such host'); raise SystemExit(7)"]
    )
    assert checks.ask({**job, "trigger": {"check": says, "every_s": 60, "timeout_s": 5}}) == (
        None, "exit status 7: no such host",
    )  # fmt: skip


@pytest.mark.parametrize("change", ["replaced", "paused", "removed"])
def test_an_answer_to_what_the_job_no_longer_asks_is_dropped(
    world, monkeypatch, change
):
    world.add()

    def meanwhile(job):
        if change == "replaced":
            core.remove_job("job", root=world.root)
            world.now += MINUTE
            world.add(every="2m")
        elif change == "paused":
            core.set_paused("job", True, root=world.root)
        else:
            core.remove_job("job", root=world.root)
        return False, ""

    monkeypatch.setattr(checks, "ask", meanwhile)
    out = checks.look("job", root=world.root, now=world.now)
    assert out["recorded"] is False and "not recorded" in out["detail"]
    assert "seen" not in (core.state_store(world.root).get("job") or {})


def test_one_look_at_a_time(world):
    world.add()
    with file_lock(lock_path(world.root, "check.job")):
        out = checks.look("job", root=world.root)
    assert out["recorded"] is False and "another look" in out["detail"]


def test_a_look_that_fails_to_start_stops_no_other_job(world):
    world.add("a")
    world.add("b")

    def look(name, *, root):
        if name == "a":
            raise OSError("no processes left")
        world.look(name, root=root)

    result = world.tick(look=look)
    assert result["looking"] == ["b"] and result["errors"][0]["job"] == "a"
    assert result["errors"][0]["error"].startswith("its check: ")


def test_the_timed_jobs_start_before_any_condition_is_asked(world, spawn_inline):
    world.add("a-check")
    task = core.command_task([sys.executable, "-c", ""])
    made = core.make_job(
        "z-timed", trigger=triggers.build(now=NOW, every="1m"), task=task, now=NOW
    )
    core.put_job(made, root=world.root)
    order = []

    def spawn(occurrence, *, root):
        order.append(occurrence["job"])

    world.tick(spawn=spawn, look=lambda name, **k: order.append(name))
    assert order == ["z-timed", "a-check"]


def test_status_says_when_a_check_cannot_answer(world, monkeypatch, clock):
    clock.install()
    world.add()
    monkeypatch.setattr(tools, "_now", lambda: world.now)
    monkeypatch.setattr(
        core, "clock_heartbeat", lambda **k: {"stale": False, "last_tick": "now", "tick_errors": []}
    )  # fmt: skip

    def problems():
        return tools.status(root=world.root, clock=clock)["problems"]

    world.fired(2, 2)
    assert problems() == []  # a hiccup is not a problem
    world.fired(2)
    (said,) = problems()
    assert "no answer 3 times in a row" in said and "exit status 2" in said
    world.fired(1)
    assert problems() == []
    world.tick(minutes=1, look=lambda *a, **k: None)
    world.now += 10 * MINUTE
    (said,) = problems()
    assert "never reported" in said


@pytest.mark.parametrize("every", ["1m", "5m"])
def test_status_says_when_no_look_ever_reports(world, every):
    """However often it is asked: a new look does not hide that the last one was lost."""
    job = world.add(every=every)
    for _ in range(10):
        world.tick(look=lambda *a, **k: None)
    said = checks.problem(job, now=world.now, root=world.root)
    assert "since 2026-12-02T10:01:00" in said and "never reported" in said
    world.tick(minutes=5)
    assert checks.problem(job, now=world.now, root=world.root) is None
    world.tick(look=lambda *a, **k: None)  # one more, just started
    assert checks.problem(job, now=world.now, root=world.root) is None


@pytest.mark.parametrize("paused", [False, True])
@pytest.mark.parametrize(
    "damage",
    [
        {"every_s": None}, {"every_s": 0}, {"every_s": True}, {"check": None}, {"check": {"argv": "true"}},
        {"check": {"argv": []}}, {"check": {"argv": ["true", 1]}}, {"check": {"argv": ["true"], "env": [1]}},
        {"timeout_s": None}, {"timeout_s": "30"}, {"timeout_s": float("nan")}, {"timeout_s": 1e308},
    ],
)  # fmt: skip
def test_a_damaged_check_hides_no_other_job_and_never_runs(
    world, clock, damage, paused
):
    world.add("fine")
    broken = world.add("hurt")
    broken["trigger"].update(damage)
    core.jobs_store(world.root)["hurt"] = {**broken, "paused": paused}
    waiting = {
        "answer": True,
        "became_true": core.iso(NOW),
    }  # a change not acted on yet
    core.state_store(world.root)["hurt"] = {
        "asking_since": core.iso(NOW),
        "seen": waiting,
    }
    rows = {row["name"]: row["state"] for row in tools.ls(root=world.root)}
    assert rows == {"fine": "active", "hurt": "unreadable"}
    said = tools.status(root=world.root, clock=clock)["problems"]
    assert any("hurt" in line and "will not run" in line for line in said)
    looked = []
    got = world.tick(minutes=10, look=lambda name, **k: looked.append(name))
    assert (got["fired"], looked) == ([], ["fine"])
    assert [e["job"] for e in got["errors"]] == ([] if paused else ["hurt"])
    with pytest.raises(triggers.TriggerError):
        checks.look("hurt", root=world.root, now=world.now)


@pytest.mark.parametrize("damage", [{"fired": 1.5}, {"last_occurrence": "soon"}])
def test_a_job_whose_state_file_is_said_to_be_damaged_does_not_run(
    world, clock, damage
):
    world.add()
    waiting = {"seen": {"answer": True, "became_true": core.iso(NOW)}, **damage}
    core.state_store(world.root)["job"] = waiting
    (row,) = tools.ls(root=world.root)
    assert row["state"] == "unreadable" and row["state_file"] == "state/job.json"
    looked = []
    got = world.tick(minutes=10, look=lambda name, **k: looked.append(name))
    assert (got["fired"], looked, len(got["errors"])) == ([], [], 1)


@pytest.mark.parametrize("waits", ["retry", "lost claim"])
@pytest.mark.parametrize(
    "damage", [{"check": None}, {"timeout_s": None}, {"every_s": 0}]
)
def test_a_damaged_check_is_not_started_by_what_waits_either(world, damage, waits):
    broken = world.add("hurt")
    broken["trigger"].update(damage)
    core.jobs_store(world.root)["hurt"] = broken
    key, before = "20261202T095900Z", core.iso(NOW - timedelta(hours=1))
    state = {"last_key": key, "claimed_at": before, "last_occurrence": core.iso(NOW)}
    if waits == "retry":
        state = {"retry": {"key": key, "at": core.iso(NOW), "attempt": 2, "scheduled_for": core.iso(NOW)}}  # fmt: skip
        record = {"job": "hurt", "occurrence": key, "status": "retrying", "source": "tick", "attempt": 1, "started_at": before, "scheduled_for": core.iso(NOW)}  # fmt: skip
        core._write_record("hurt", key, record, root=world.root)
    core.state_store(world.root)["hurt"] = state
    assert tools.ls(root=world.root)[0]["state"] == "unreadable"
    got = world.tick(minutes=10, look=lambda name, **k: None)
    assert got["fired"] == [] and [e["job"] for e in got["errors"]] == ["hurt"]


@pytest.mark.parametrize("damage", [{"fired": 1.5}, {"last_occurrence": "soon"}, [1]])
def test_a_look_by_hand_leaves_a_damaged_state_file_as_it_is(world, damage):
    world.add()
    core.state_store(world.root)["job"] = damage
    with pytest.raises(core.StateFileError):
        checks.look("job", root=world.root, now=NOW)
    assert core.state_store(world.root)["job"] == damage


@pytest.mark.parametrize(
    "edge", ["0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-10:00"]
)
def test_a_change_at_the_edge_of_the_calendar_is_no_change(world, edge):
    world.add()
    core.state_store(world.root)["job"] = {
        "seen": {"answer": False, "became_true": edge}
    }
    assert tools.ls(root=world.root)[0]["state"] == "active"
    got = world.tick(look=lambda name, **k: None)
    assert (got["fired"], got["errors"]) == ([], [])


def test_a_job_that_cannot_be_resumed_stays_paused(world):
    later = world.add()
    later.update(trigger={"kind": "from-the-future"}, paused=True)
    core.jobs_store(world.root)["job"] = later
    with pytest.raises(triggers.TriggerError):
        core.set_paused("job", False, root=world.root)
    assert core.get_job("job", root=world.root)["paused"] is True


@pytest.mark.parametrize(
    "seen", [{"unknown": [1]}, {"unknown": {"times": "x"}}, {"answer": "maybe", "at": "x"}]
)  # fmt: skip
def test_a_damaged_memory_is_no_memory_to_the_listing_too(world, clock, seen):
    world.add("fine")
    world.add("hurt")
    core.state_store(world.root)["hurt"] = {"seen": seen}
    rows = {row["name"]: row["state"] for row in tools.ls(root=world.root)}
    assert rows == {"fine": "active", "hurt": "active"}  # as the tick reads it
    tools.status(root=world.root, clock=clock)


def test_a_paused_job_of_an_unknown_kind_is_listed(world, clock):
    world.add("fine")
    later = world.add("later")
    later.update(trigger={"kind": "from-the-future"}, paused=True)
    core.jobs_store(world.root)["later"] = later
    rows = {row["name"]: row["state"] for row in tools.ls(root=world.root)}
    assert rows == {"fine": "active", "later": "paused"}
    tools.status(root=world.root, clock=clock)


def test_a_check_the_tick_cannot_read_is_an_error_not_a_removed_job(world):
    broken = world.add()
    del broken["trigger"]["every_s"]
    core.jobs_store(world.root)["job"] = broken
    world.tick()
    (error,) = world.tick()["errors"]
    assert error["job"] == "job" and "every_s" in error["error"]


def test_a_grace_no_run_could_meet_is_refused(world):
    with pytest.raises(core.JobError, match="at least 2m"):
        world.add(misfire_grace_s=60)
    world.add(misfire_grace_s=120)
    assert world.fired(1, 0) == 1


@pytest.mark.parametrize("policy", [{"paused": True}, {"machine": "another-machine"}])
def test_a_job_that_is_not_ours_to_run_is_not_an_error(world, policy):
    job = world.add(machine=policy.get("machine"))
    job["trigger"] = {"kind": "from-the-future"}
    core.jobs_store(world.root)["job"] = {**job, "paused": policy.get("paused", False)}
    assert world.tick()["errors"] == []


def test_a_look_that_could_not_start_is_tried_at_the_next_tick(world):
    world.add(every="1d")

    def broken(name, *, root):
        raise OSError("no processes left")

    assert world.tick(look=broken)["errors"]
    assert core.state_store(world.root)["job"] == {}
    world.tick()
    assert world.looked == ["job"]


def test_a_check_leaves_nothing_running(tmp_path):
    marker = tmp_path / "pid"
    child = "import time; time.sleep(60)"
    code = (
        "import subprocess, sys; "
        f"p = subprocess.Popen([sys.executable, '-c', {child!r}]); "
        f"open({str(marker)!r}, 'w').write(str(p.pid)); sys.exit(1)"
    )
    asked = {
        "check": core.command_task([sys.executable, "-c", code]),
        "every_s": 60,
        "timeout_s": 20,
    }
    assert checks.ask({"name": "job", "trigger": asked}) == (False, "")
    pid = int(marker.read_text())
    for _ in range(100):  # an orphan is reaped by whoever adopted it
        if not core._alive(pid) or _is_zombie(pid):
            break
        time.sleep(0.05)
    assert not core._alive(pid) or _is_zombie(pid)


def _is_zombie(pid):
    said = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)  # fmt: skip
    return said.stdout.strip().startswith("Z")


def test_the_last_words_of_a_command_outlive_the_emptying(tmp_path):
    """It ended just before its log was found too long."""

    class Ended:
        looks = 0

        def wait(self, timeout):
            self.looks += 1
            if self.looks == 1:
                raise subprocess.TimeoutExpired("x", timeout)
            return 3

    path = tmp_path / "log"
    path.write_bytes(b"x" * 50_000 + b"\nthe end\n")
    with open(path, "r+b", buffering=0) as log:
        assert core._wait_emptying(Ended(), log, 20, max_bytes=20_000) == 3
    assert core.tail(path).endswith("the end") and path.stat().st_size <= 10_000


def test_what_a_check_prints_is_not_kept_whole(tmp_path):
    code = (
        "import sys, time\n"
        "for _ in range(40): print('x' * 100_000); sys.stdout.flush(); time.sleep(0.01)\n"
        "print('the end'); sys.exit(3)"
    )
    log = tmp_path / "log"
    task = core.command_task([sys.executable, "-c", code])
    ended = core.run_command(task, os.environ, log, 20, max_log_bytes=300_000)
    assert ended == ("failed", 3, "")
    assert log.stat().st_size < 3_000_000 and core.tail(log).endswith("the end")


def test_what_is_written_while_a_log_is_cut_stays_last(tmp_path, monkeypatch):
    log = tmp_path / "log"
    log.write_bytes(b"x" * 10_000)
    real, said = os.pwrite, []

    def pwrite(fd, data, at):  # the process says its last words just then
        if not said:
            said.append(1)
            with open(log, "ab") as f:
                f.write(b"\nthe end\n")
        return real(fd, data, at)

    monkeypatch.setattr(core.os, "pwrite", pwrite)
    with open(log, "r+b", buffering=0) as cut:
        core._keep_end(cut, 100)
    assert log.stat().st_size == 100 and core.tail(log) == "the end"


def test_a_check_that_takes_its_log_away_still_answers(tmp_path):
    """One that clears the temporary folder, say."""
    log = tmp_path / "log"
    code = (
        "import os, sys, time\n"
        f"os.remove({str(log)!r}); print('x' * 400_000); sys.stdout.flush(); time.sleep(0.6)"
    )
    task = core.command_task([sys.executable, "-c", code])
    ended = core.run_command(task, os.environ, log, 20, max_log_bytes=300_000)
    assert ended == ("ok", 0, "")


def test_whatever_goes_wrong_while_a_check_runs_it_is_stopped(tmp_path, monkeypatch):
    started = []

    def fails(process, *args, **kwargs):
        started.append(process)
        raise OSError("disk full")

    monkeypatch.setattr(core, "_wait_emptying", fails)
    task = core.command_task([sys.executable, "-c", "import time; time.sleep(60)"])
    with pytest.raises(OSError, match="disk full"):
        core.run_command(task, os.environ, tmp_path / "log", 20, max_log_bytes=10)
    assert started[0].poll() is not None


def test_an_environment_file_that_is_not_text_is_no_answer(tmp_path):
    env_file = tmp_path / "env"
    env_file.write_bytes(b"NAME=caf\xe9\n")
    task = {**core.command_task([sys.executable, "-c", ""]), "env_file": str(env_file)}
    answer, why = checks.ask(
        {"name": "job", "trigger": {"check": task, "every_s": 60, "timeout_s": 5}}
    )
    assert answer is None and "UnicodeDecodeError" in why


def test_a_run_started_again_keeps_its_date(world):
    world.add()
    world.say(1), world.tick()
    world.say(0), world.tick()
    assert world.tick(spawn=lambda *a, **k: None)["fired"]  # it never comes up
    world.tick(minutes=30)
    (record,) = core.runs("job", root=world.root)
    assert record["scheduled_for"] == "2026-12-02T10:02:00+00:00"


def test_a_change_acted_on_keeps_what_was_seen(world):
    """After a run, the memory still says when it was asked and what it answered."""
    world.add(every="5m")
    world.say(1), world.tick()
    world.say(0), world.tick(minutes=5)
    world.tick()
    state = core.state_store(world.root)["job"]
    assert state["seen"]["answer"] is True and state["look_at"] == "2026-12-02T10:06:00+00:00"  # fmt: skip


def test_a_job_whose_state_is_busy_is_not_asked_beside_its_error(world, monkeypatch):
    world.add()
    monkeypatch.setattr(triggers, "due", lambda *a, **k: 1 / 0)
    result = world.tick()
    assert len(result["errors"]) == 1 and world.looked == []


def test_a_look_writes_under_the_jobs_lock(world, monkeypatch):
    """Or a tick that claims a run meanwhile would have its claim erased."""
    world.add()
    real, said = triggers.seen_after, []

    def another_writer():
        try:
            with core.job_state_lock("job", root=world.root, wait=0):
                said.append("free")
        except core.StateLockTimeout:
            said.append("held")

    def seen_after(*a, **k):
        other = threading.Thread(target=another_writer)
        other.start()
        other.join()
        return real(*a, **k)

    monkeypatch.setattr(triggers, "seen_after", seen_after)
    checks.look("job", root=world.root, now=world.now)
    assert said == ["held"]


def test_a_damaged_memory_is_a_first_look(world):
    world.add()
    for seen in ("text", {"answer": False, "became_true": 7}, {"unknown": [1]}):
        core.state_store(world.root)["job"] = {"seen": seen, "look_at": "soon"}
        assert world.tick()["errors"] == []
    assert triggers.seen_after({"seen": {"unknown": {"times": "x"}}}, None, now=NOW)["unknown"]["times"] == 1  # fmt: skip


def test_two_changes_within_a_second_have_two_keys():
    state = {}
    edges = set()
    for answer in (False, True, False, True):
        state = {"seen": triggers.seen_after(state, answer, now=NOW)}
        edges.add(state["seen"]["became_true"])
    assert len(edges - {None}) == 2


# The verbs


def add(root, clock, *, dry_run=False, **more):
    given = {"command": "echo hi", "when": "test -e /nowhere", **more}
    return tools.add("job", root=root, clock=clock, dry_run=dry_run, **given)


def test_the_check_runs_as_the_job_does(root, clock, tmp_path):
    env_file = tmp_path / "job.env"
    env_file.write_text("FROM_FILE=yes\n")
    done = add(root, clock, when="printenv X | tee /nowhere", cwd=str(tmp_path),
               env=["X=1"], env_file=str(env_file))  # fmt: skip
    check = done["job"]["trigger"]["check"]
    assert check["cwd"] == str(tmp_path) and check["env_file"] == str(env_file)
    assert core.get_job("job", root=root)["trigger"]["check"]["env"]["X"] == "1"
    assert any("|" in w for w in done["warnings"])  # no shell reads it


def test_adding_a_condition(root, clock):
    done = add(root, clock, check_every="10m")
    assert done["clock"]["installed"] and done["next"] == []
    assert "turns from no to yes" in done["echo"] and "asked every 10m" in done["echo"]
    trigger = done["job"]["trigger"]
    assert (trigger["kind"], trigger["every_s"], trigger["timeout_s"]) == (
        "check",
        600,
        30,
    )
    assert trigger["check"]["argv"][0].startswith("/")
    (row,) = tools.ls(root=root)
    assert row["state"] == "active" and row["check"]["answer"] == "not asked yet"
    asked = tools.check("job", root=root)
    assert (asked["answer"], asked["recorded"], asked["became_true"]) == (
        "no",
        True,
        False,
    )
    assert tools.show("job", root=root)["check"]["answer"] == "no"


@pytest.mark.parametrize(
    ("given", "said"),
    [
        ({"every": "5m"}, "exactly one"),
        ({"when": None, "every": "5m", "check_every": "5m"}, "go with --when"),
        ({"check_every": "30s"}, "at least 60s"),
        ({"check_every": "1m", "check_timeout": "2m"}, "must fit"),
        ({"when": "no-such-program-at-all"}, "no-such-program-at-all"),
        ({"when": "env claude -p hello"}, "cannot run an agent"),
        ({"when": "rm -rf /nowhere"}, "its check: "),
    ],
)
def test_a_condition_that_is_refused(root, clock, given, said):
    with pytest.raises(tools.core.WhenthenError, match=said):
        add(root, clock, **given)
    assert tools.ls(root=root) == []


def test_only_a_job_with_a_condition_can_be_asked(root, clock):
    add(root, clock, when=None, every="5m")
    with pytest.raises(core.JobError, match="has no check"):
        tools.check("job", root=root)


def test_a_failure_report_never_holds_the_checks_command(root, clock):
    job = add(root, clock, when="test -e /private/place")["job"]
    assert "/private/place" not in triggers.describe(job["trigger"])
    alert = {"job": "job", "event": "failing", "status": "failed", "streak": 3}
    assert "/private/place" not in json.dumps(
        [alert, triggers.describe(job["trigger"])]
    )
    assert alerts.threshold(job, {"streak": 3}) == 3  # not a one-off


def test_the_default_look_really_asks(root, tmp_path):
    """No test double: the tick starts `python -m whenthen check` itself."""
    task = core.command_task([sys.executable, "-c", "raise SystemExit(1)"])
    made = core.make_job(
        "real", trigger=triggers.build(now=NOW, check=task), task=task, now=NOW
    )
    core.put_job(made, root=root)
    assert core.tick(root=root, now=NOW + MINUTE)["looking"] == ["real"]
    for _ in range(200):
        if checks.summary(made, root=root)["answer"] == "no":
            break
        time.sleep(0.1)
    assert checks.summary(made, root=root)["answer"] == "no"


def test_a_look_by_hand_keeps_a_state_file_that_is_not_json(world):
    world.add()
    path = core.data_dir(world.root) / "state" / "job.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"fired": 3, "seen": {"ans')
    assert checks.look("job", root=world.root, now=NOW)["recorded"]
    assert path.with_suffix(".damaged").read_text() == '{"fired": 3, "seen": {"ans'
    assert "seen" in core.state_store(world.root)["job"]
    assert list(core.state_store(world.root)) == ["job"]


def test_an_answer_is_not_written_over_a_count_lost_while_the_check_ran(world, monkeypatch):
    world.add(count=2)
    path = core.data_dir(world.root) / "state" / "job.json"
    path.parent.mkdir(parents=True, exist_ok=True)

    def ask(job):
        path.write_text("{")
        return True, ""

    monkeypatch.setattr(checks, "ask", ask)
    with pytest.raises(core.StateFileError):
        checks.look("job", root=world.root, now=NOW)
    assert path.read_text() == "{"


def test_the_end_of_a_log_shorter_than_what_is_kept_is_all_of_it(tmp_path):
    """Its size was read when it was longer, and something else cut it since."""
    path = tmp_path / "log"
    path.write_bytes(b"the end\n")
    with open(path, "r+b", buffering=0) as log:
        core._keep_end(log, 100)
    assert path.read_bytes() == b"the end\n"


def test_the_last_words_said_just_before_the_cut_are_kept(tmp_path, monkeypatch):
    """The task goes on, and ends, while its log is being cut (#152)."""
    go = tmp_path / "go"
    code = (
        "import os, sys, time\n"
        "print('x' * 50_000, flush=True)\n"
        f"while not os.path.exists({str(go)!r}): time.sleep(0.01)\n"
        "print('the end', flush=True); sys.exit(3)"
    )
    real = os.ftruncate

    def ftruncate(fd, size):
        if not go.exists():
            go.touch()
            time.sleep(0.5)
        return real(fd, size)

    monkeypatch.setattr(core.os, "ftruncate", ftruncate)
    log = tmp_path / "log"
    task = core.command_task([sys.executable, "-c", code])
    ended = core.run_command(task, os.environ, log, 20, max_log_bytes=10_000)
    assert ended == ("failed", 3, "") and core.tail(log) == "the end"


def test_a_check_that_closes_its_output_or_says_a_lot_ends_all_the_same(tmp_path):
    for code in ("import os, time; os.close(1); os.close(2); time.sleep(0.3)",
                 "import os\nfor _ in range(200): os.write(1, b'y' * 100_000)"):  # fmt: skip
        task = core.command_task([sys.executable, "-c", code])
        got = core.run_command(task, os.environ, tmp_path / "log", 20, max_log_bytes=1000)
        assert got == ("ok", 0, "")
    assert (tmp_path / "log").stat().st_size <= core.MAX_PIPE_BYTES + 1000


def test_a_check_that_says_a_lot_is_not_held_up_by_who_reads_it(tmp_path):
    code = "import os\nfor _ in range(40_000): os.write(1, b'y' * 4096)"
    task = core.command_task([sys.executable, "-c", code])
    got = core.run_command(task, os.environ, tmp_path / "log", 6, max_log_bytes=10_000)
    assert got == ("ok", 0, "")


def test_the_last_words_of_a_check_that_is_stopped_are_kept(tmp_path):
    code = (
        "import signal, sys, time\n"
        "signal.signal(signal.SIGTERM, lambda *a: (print('told to stop', flush=True), sys.exit(4)))\n"
        "print('ready', flush=True); time.sleep(60)"
    )
    log = tmp_path / "log"
    task = core.command_task([sys.executable, "-c", code])
    status, _, _ = core.run_command(task, os.environ, log, 1.5, max_log_bytes=10_000)
    assert status == "timeout" and core.tail(log) == "told to stop"


def test_a_check_that_says_a_lot_when_it_is_stopped_ends_in_its_own_way(tmp_path):
    """Its output goes to a pipe: read while whenthen waits for it to end, or it would block."""
    done = tmp_path / "done"
    code = (
        "import os, signal, sys, time\n"
        "def end(*a):\n"
        "    os.write(1, b'z' * 500_000); open(sys.argv[1], 'w').close(); os._exit(0)\n"
        "signal.signal(signal.SIGTERM, end)\n"
        "print('ready', flush=True); time.sleep(60)"
    )
    task = core.command_task([sys.executable, "-c", code, str(done)])
    began = time.monotonic()
    status, _, _ = core.run_command(task, os.environ, tmp_path / "log", 1.5, max_log_bytes=10_000)
    assert status == "timeout" and done.exists() and time.monotonic() - began < 5
