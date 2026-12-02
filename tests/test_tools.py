"""The verbs and the command line: the whole path, from words on a command line to a run record."""

import json
import sys

import pytest

from whenthen import clock as clock_module
from whenthen import core, tools
from whenthen.__main__ import main


def test_smoke_add_tick_run_status(root, clock, spawn_inline):
    """The one-command path with every seam on a test double: add, tick, read back."""
    added = tools.add("hello", command=f"{sys.executable} -c \"print('made it')\"", every="1m", source="test", quote="say hello every minute", root=root, clock=clock)
    assert added["registered"] and clock.installed
    assert added["echo"].startswith("hello: runs `") and "every 1m; next " in added["echo"]
    assert len(added["next"]) == 3
    job = added["job"]
    assert job["task"]["argv"][0] == sys.executable and (job["source"], job["quote"]) == ("test", "say hello every minute")

    from datetime import timedelta
    from whenthen import triggers

    later = triggers.instant(job["created_at"]) + timedelta(minutes=1, seconds=30)
    assert len(core.tick(root=root, now=later, spawn=spawn_inline)["fired"]) == 1
    (record,) = tools.runs("hello", root=root)
    assert record["status"] == "ok" and record["last_line"] == "made it"
    assert tools.log("hello", root=root)["lines"] == ["made it"]
    (row,) = tools.ls(root=root)
    assert row["state"] == "active" and row["last"].startswith("ok at ")
    shown = tools.show("hello", root=root)
    assert shown["runs"][0]["occurrence"] == record["occurrence"]


def test_dry_run_stores_nothing_and_touches_no_clock(root, clock):
    result = tools.add("later", command="echo hi", in_="10h", dry_run=True, root=root, clock=clock)
    assert result["registered"] is False and "once, " in result["echo"] and "(in 10h)" in result["echo"].replace("9h 59m", "10h")
    assert tools.ls(all=True, root=root) == [] and clock.installed is False


def test_what_and_when_must_each_be_said_once(root, clock):
    with pytest.raises(core.JobError, match="exactly one of: --command, --intent, --script, --call"):
        tools.add("x", in_="1h", root=root, clock=clock)
    with pytest.raises(core.JobError, match="exactly one"):
        tools.add("x", command="echo a", script="b", in_="1h", root=root, clock=clock)
    with pytest.raises(ValueError, match="exactly one of: --at, --in"):
        tools.add("x", command="echo a", root=root, clock=clock)
    with pytest.raises(core.JobError, match="--param goes with"):
        tools.add("x", command="echo a", param=["a=1"], in_="1h", root=root, clock=clock)


def test_a_clock_that_cannot_be_installed_is_a_loud_warning(root):
    class NoCron:
        def install(self):
            raise clock_module.ClockError("this machine has no `crontab` command")

    result = tools.add("x", command="echo a", in_="1h", root=root, clock=NoCron())
    assert result["registered"] and result["clock"]["installed"] is False
    assert "nothing will run it" in result["warnings"][0]


def test_status_names_what_is_wrong_and_what_to_do(root, clock):
    assert tools.status(root=root, clock=clock)["ok"] is True  # nothing scheduled, nothing wrong
    tools.add("x", command="echo a", in_="1h", root=root, clock=clock)
    clock.installed = False
    report = tools.status(root=root, clock=clock)
    assert report["ok"] is False and "run `whenthen clock install`" in report["problems"][0]
    clock.installed = True
    stale = tools.status(root=root, clock=clock)  # installed, never ticked
    assert "has not ticked" in stale["problems"][0]
    core.tick(root=root, spawn=lambda *a, **k: None)
    assert tools.status(root=root, clock=clock)["ok"] is True


def test_vocabulary_round_trip_and_expansion(root, clock, tmp_path):
    tools.intent_add("update-correspondences", command="{python} -m correspond sync {source?}",
                     phrase=["update correspondences", "update my channels"],
                     description="Update the local copies of the subscribed sources.", contributed_by="correspond", root=root)
    (row,) = tools.intents(root=root)
    assert row["params"] == {"source": "optional"} and "update correspondences" in row["phrases"]
    with pytest.raises(ValueError, match="exists"):
        tools.intent_add("update-correspondences", command="echo x", root=root)

    every = tools.add("nightly", intent="update-correspondences", times="03:30", dry_run=True, root=root, clock=clock)
    assert every["job"]["task"]["argv"] == [sys.executable, "-m", "correspond", "sync"] and every["job"]["intent"] == "update-correspondences"
    one = tools.add("one", intent="update-correspondences", param=["source=github:o/r"], in_="1h", dry_run=True, root=root, clock=clock)
    assert one["job"]["task"]["argv"][-1] == "github:o/r"
    with pytest.raises(ValueError, match="does not take nope"):
        tools.add("bad", intent="update-correspondences", param=["nope=1"], in_="1h", dry_run=True, root=root, clock=clock)
    with pytest.raises(ValueError, match="no intent with the key 'missing'"):
        tools.add("bad", intent="missing", in_="1h", dry_run=True, root=root, clock=clock)

    # a package contributes its own entry as a JSON document, with no import either way
    doc = tmp_path / "intent.json"
    doc.write_text(json.dumps({"key": "weekly-report", "argv": ["{python}", "-m", "reports", "{week}"], "phrases": ["the weekly report"]}))
    assert tools.intent_add(from_=str(doc), root=root)["key"] == "weekly-report"
    with pytest.raises(ValueError, match="needs: week"):
        tools.add("r", intent="weekly-report", in_="1h", dry_run=True, root=root, clock=clock)
    assert tools.intent_rm("weekly-report", root=root) == {"removed": "weekly-report"}


def test_a_script_is_stored_and_run(root, clock, tmp_path):
    source = tmp_path / "steps.sh"
    source.write_text("#!/bin/sh\necho step one && echo \"arg: $1\"\n")
    put = tools.script_put("two-steps", from_=str(source), root=root)
    assert put["path"].endswith("/scripts/two-steps")
    tools.add("stepper", script="two-steps hello", every="1h", root=root, clock=clock)
    assert tools.run("stepper", root=root)["last_line"] == "arg: hello"
    source.write_text("echo no shebang\n")
    with pytest.raises(core.JobError, match="must start with a #! line"):
        tools.script_put("bad", from_=str(source), root=root)
    with pytest.raises(core.JobError, match="no script named 'nope'"):
        tools.add("x", script="nope", in_="1h", root=root, clock=clock)


def test_a_python_function_is_a_task(root, clock):
    added = tools.add("named", call="os.path:basename", param=["p=/a/b"], in_="1h", dry_run=True, root=root, clock=clock)
    assert added["job"]["task"]["argv"] == [sys.executable, "-m", "whenthen", "call", "os.path:basename", "--kwargs", '{"p": "/a/b"}']
    assert tools.call("os.path:basename", kwargs='{"p": "/a/b"}') == "b"
    with pytest.raises(core.JobError, match="cannot find 'os.path:nope'"):
        tools.add("x", call="os.path:nope", in_="1h", dry_run=True, root=root, clock=clock)
    tools.add("pid", call="os:getpid", every="1h", root=root, clock=clock)
    assert tools.run("pid", root=root)["status"] == "ok"


class FakeCrontab(clock_module.CronClock):
    """The cron clock with the two OS calls replaced by a string."""

    def __init__(self, text="", **kwargs):
        super().__init__(**kwargs)
        self.text = text

    def read(self):
        return self.text

    def write(self, text):
        self.text = text


def test_cron_clock_owns_exactly_one_marked_line():
    others = "MAILTO=\"\"\n0 1 * * * /usr/local/bin/backup --pct 50\\%\n"
    cron = FakeCrontab(others, python="/opt/py/bin/python", root="/data/wt")
    assert cron.status()["installed"] is False
    first = cron.install()
    assert first["action"] == "installed" and cron.install()["action"] == "unchanged"
    assert cron.text.startswith(others) and cron.text.count(clock_module.MARKER) == 1
    line = clock_module.find_line(cron.text)
    assert line == "* * * * * WHENTHEN_DATA_DIR=/data/wt /opt/py/bin/python -m whenthen tick > /dev/null 2>> /data/wt/clock.log # whenthen:clock"
    moved = FakeCrontab(cron.text, python="/new/python", root="/data/wt")
    assert "differs" in moved.status()["note"]
    assert moved.install()["action"] == "installed" and moved.text.count(clock_module.MARKER) == 1 and "/new/python" in moved.text
    assert moved.remove()["action"] == "removed" and moved.text == others
    assert moved.remove()["action"] == "unchanged"


def test_cron_line_quotes_paths_and_escapes_percent():
    line = clock_module.cron_line(python="/Users/a b/py%thon", root="/data dir")
    assert "'/Users/a b/py\\%thon'" in line and "WHENTHEN_DATA_DIR='/data dir'" in line


def test_command_line_end_to_end(root, clock, capsys, monkeypatch):
    monkeypatch.setenv("WHENTHEN_DATA_DIR", root)
    monkeypatch.setattr(tools, "CronClock", lambda **kwargs: clock)
    assert main(["add", "cli-job", "--command", "echo from the cli", "--in", "10h", "--source", "me"]) == 0
    added = json.loads(capsys.readouterr().out)
    assert added["registered"] and added["clock"]["installed"]
    assert main(["run", "cli-job"]) == 0
    assert json.loads(capsys.readouterr().out)["last_line"] == "from the cli"
    assert main(["ls"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["name"] == "cli-job"
    assert main(["status"]) == 0
    # an expected failure is one line and exit 1, never a traceback
    assert main(["add", "x", "--command", "echo a", "--at", "25:99"]) == 1
    err = capsys.readouterr().err
    assert "cannot read the clock time '25:99'" in err and "Traceback" not in err
    assert main(["show", "nope"]) == 1


def test_bundled_skill_and_agent_install_as_links(tmp_path):
    rows = tools.install_skills(home=str(tmp_path))
    assert {r["name"] for r in rows} >= {"whenthen", "whenthen-keeper.md"}
    assert all(r["action"] == "install" for r in rows)
    assert (tmp_path / "skills" / "whenthen" / "SKILL.md").is_file()
    assert (tmp_path / "agents" / "whenthen-keeper.md").is_file()
    assert all(r["action"] == "ok" for r in tools.install_skills(home=str(tmp_path)))


def test_a_job_runs_the_script_it_was_added_with_and_no_other(root, clock, tmp_path):
    source = tmp_path / "s.sh"
    source.write_text("#!/bin/sh\necho approved\n")
    tools.script_put("report", from_=str(source), root=root)
    added = tools.add("weekly", script="report", every="1h", root=root, clock=clock)
    assert len(added["job"]["task"]["script_sha256"]) == 64
    assert tools.run("weekly", root=root)["last_line"] == "approved"

    source.write_text("#!/bin/sh\necho something else entirely\n")
    with pytest.raises(core.JobError, match="exists; pass --replace"):
        tools.script_put("report", from_=str(source), root=root)
    changed = tools.script_put("report", from_=str(source), replace=True, root=root)
    assert changed["needs_re_adding"] == ["weekly"]
    refused = tools.run("weekly", root=root)
    assert refused["status"] == "error" and "script changed after the job was added" in refused["detail"]
    assert tools.status(root=root, clock=clock)["failing"][0]["name"] == "weekly"

    tools.add("weekly", script="report", every="1h", replace=True, root=root, clock=clock)  # accepted on purpose
    assert tools.run("weekly", root=root)["last_line"] == "something else entirely"


def test_nothing_that_changes_what_runs_is_allowed_inside_a_run(root, clock, tmp_path, monkeypatch):
    source = tmp_path / "s.sh"
    source.write_text("#!/bin/sh\necho hi\n")
    tools.script_put("s", from_=str(source), root=root)
    tools.intent_add("i", command="echo hi", root=root)
    tools.add("j", command="echo hi", every="1h", root=root, clock=clock)
    monkeypatch.setenv(core.FIRE_ENV, "1")
    attempts = [
        lambda: tools.add("k", command="echo hi", every="1h", root=root, clock=clock),
        lambda: tools.rm("j", root=root),
        lambda: tools.pause("j", root=root),
        lambda: tools.resume("j", root=root),
        lambda: tools.script_put("s", from_=str(source), replace=True, root=root),
        lambda: tools.intent_add("i", command="echo other", replace=True, root=root),
        lambda: tools.intent_rm("i", root=root),
        lambda: tools.clock("remove", root=root, clock=clock),
        lambda: tools.clock("install", root=root, clock=clock),
    ]
    for attempt in attempts:
        with pytest.raises(core.JobError, match="a scheduled run may not"):
            attempt()
    assert tools.ls(root=root)[0]["name"] == "j"  # reading is fine
    assert tools.clock("status", root=root, clock=clock)["installed"]


def test_a_damaged_job_record_is_reported_and_hides_nothing(root, clock):
    from whenthen.store import data_dir

    tools.add("good", command="echo hi", every="1h", root=root, clock=clock)
    core.tick(root=root, spawn=lambda *a, **k: None)
    (data_dir(root) / "jobs" / "junk.json").write_text("{not json")
    core.jobs_store(root)["odd"] = {"name": "odd", "trigger": {"kind": "place"}, "created_at": "2026-12-02T10:00:00+00:00", "policy": {}, "task": {"argv": ["x"]}}
    rows = {row["name"]: row["state"] for row in tools.ls(root=root)}
    assert rows == {"good": "active", "junk": "unreadable", "odd": "unreadable"}
    report = tools.status(root=root, clock=clock)
    assert report["ok"] is False and report["jobs"]["unreadable"] == 2
    assert sum("cannot be read or evaluated" in line for line in report["problems"]) == 2
