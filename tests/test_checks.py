"""A job that runs when a command's answer becomes true: once per change, never on doubt."""

import json
import sys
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
    job = {"name": "job", "trigger": {"check": slow, "timeout_s": 0.5}}
    began = time.monotonic()
    answer, why = checks.ask(job)
    assert answer is None and "stopped after" in why and time.monotonic() - began < 20
    gone = {**slow, "argv": [str(tmp_path / "gone")]}
    assert checks.ask({**job, "trigger": {"check": gone, "timeout_s": 5}})[0] is None
    no_env = {**slow, "env_file": str(tmp_path / "gone.env")}
    answer, why = checks.ask({**job, "trigger": {"check": no_env, "timeout_s": 5}})
    assert answer is None and "FileNotFoundError" in why
    says = core.command_task(
        [sys.executable, "-c", "print('no such host'); raise SystemExit(7)"]
    )
    assert checks.ask({**job, "trigger": {"check": says, "timeout_s": 5}}) == (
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
