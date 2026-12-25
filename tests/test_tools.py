"""The verbs and the command line: the whole path, from words on a command line to a run record."""

import json
import plistlib
import subprocess
import sys
from pathlib import Path

import pytest

from whenthen import clocks as clock_module
from whenthen import core, store, tools, vocabulary
from whenthen.__main__ import main


def test_smoke_add_tick_run_status(root, clock, spawn_inline):
    """The one-command path with every seam on a test double: add, tick, read back."""
    added = tools.add(
        "hello",
        command=f"{sys.executable} -c \"print('made it')\"",
        every="1m",
        source="test",
        quote="say hello every minute",
        confirmed_by="test",
        root=root,
        clock=clock,
    )
    assert added["registered"] and clock.installed
    assert (
        added["echo"].startswith("hello: runs `") and "every 1m; next " in added["echo"]
    )
    assert len(added["next"]) == 3
    job = added["job"]
    assert job["task"]["argv"][0] == sys.executable and (
        job["source"],
        job["quote"],
    ) == ("test", "say hello every minute")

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
    result = tools.add(
        "later", command="echo hi", in_="10h", dry_run=True, root=root, clock=clock
    )
    assert (
        result["registered"] is False
        and "once, " in result["echo"]
        and "(in 10h)" in result["echo"].replace("9h 59m", "10h")
    )
    assert tools.ls(all=True, root=root) == [] and clock.installed is False


def test_what_and_when_must_each_be_said_once(root, clock):
    with pytest.raises(
        core.JobError, match="exactly one of: --command, --intent, --script, --call"
    ):
        tools.add("x", in_="1h", root=root, clock=clock)
    with pytest.raises(core.JobError, match="exactly one"):
        tools.add("x", command="echo a", script="b", in_="1h", root=root, clock=clock)
    with pytest.raises(ValueError, match="exactly one of: --at, --in"):
        tools.add("x", command="echo a", root=root, clock=clock)
    with pytest.raises(core.JobError, match="--param goes with"):
        tools.add(
            "x", command="echo a", param=["a=1"], in_="1h", root=root, clock=clock
        )


def test_a_clock_that_cannot_be_installed_is_a_loud_warning(root):
    class NoCron:
        def install(self):
            raise clock_module.ClockError("this machine has no `crontab` command")

    result = tools.add("x", command="echo a", in_="1h", root=root, clock=NoCron())
    assert result["registered"] and result["clock"]["installed"] is False
    assert "nothing will run it" in result["warnings"][0]


def test_status_names_what_is_wrong_and_what_to_do(root, clock):
    assert (
        tools.status(root=root, clock=clock)["ok"] is True
    )  # nothing scheduled, nothing wrong
    tools.add("x", command="echo a", in_="1h", root=root, clock=clock)
    clock.installed = False
    report = tools.status(root=root, clock=clock)
    assert (
        report["ok"] is False
        and "run `whenthen clock install`" in report["problems"][0]
    )
    clock.installed = True
    stale = tools.status(root=root, clock=clock)  # installed, never ticked
    assert "has not ticked" in stale["problems"][0]
    core.tick(root=root, spawn=lambda *a, **k: None)
    assert tools.status(root=root, clock=clock)["ok"] is True
    with pytest.raises(core.JobError, match="no clock named 'sundial'"):
        tools.status(root=root, clock="sundial")


def test_vocabulary_round_trip_and_expansion(root, clock, tmp_path):
    tools.intent_add(
        "update-correspondences",
        command="{python} -m correspond sync {source?}",
        phrase=["update correspondences", "update my channels"],
        description="Update the local copies of the subscribed sources.",
        contributed_by="correspond",
        root=root,
    )
    (row,) = tools.intents(root=root)
    assert (
        row["params"] == {"source": "optional"}
        and "update correspondences" in row["phrases"]
    )
    with pytest.raises(ValueError, match="exists"):
        tools.intent_add("update-correspondences", command="echo x", root=root)

    every = tools.add(
        "nightly",
        intent="update-correspondences",
        times="03:30",
        dry_run=True,
        root=root,
        clock=clock,
    )
    assert (
        every["job"]["task"]["argv"] == [sys.executable, "-m", "correspond", "sync"]
        and every["job"]["intent"] == "update-correspondences"
    )
    one = tools.add(
        "one",
        intent="update-correspondences",
        param=["source=github:o/r"],
        in_="1h",
        dry_run=True,
        root=root,
        clock=clock,
    )
    assert one["job"]["task"]["argv"][-1] == "github:o/r"
    with pytest.raises(ValueError, match="does not take nope"):
        tools.add(
            "bad",
            intent="update-correspondences",
            param=["nope=1"],
            in_="1h",
            dry_run=True,
            root=root,
            clock=clock,
        )
    with pytest.raises(ValueError, match="no intent with the key 'missing'"):
        tools.add(
            "bad", intent="missing", in_="1h", dry_run=True, root=root, clock=clock
        )

    # a package contributes its own entry as a JSON document, with no import either way
    doc = tmp_path / "intent.json"
    doc.write_text(
        json.dumps(
            {
                "key": "weekly-report",
                "argv": ["{python}", "-m", "reports", "{week}"],
                "phrases": ["the weekly report"],
            }
        )
    )
    assert tools.intent_add(from_=str(doc), root=root)["key"] == "weekly-report"
    with pytest.raises(ValueError, match="needs: week"):
        tools.add(
            "r", intent="weekly-report", in_="1h", dry_run=True, root=root, clock=clock
        )
    assert tools.intent_rm("weekly-report", root=root) == {"removed": "weekly-report"}


def test_a_script_is_stored_and_run(root, clock, tmp_path):
    source = tmp_path / "steps.sh"
    source.write_text('#!/bin/sh\necho step one && echo "arg: $1"\n')
    put = tools.script_put("two-steps", from_=str(source), root=root)
    assert put["path"].endswith("/scripts/two-steps")
    tools.add(
        "stepper", script="two-steps hello", every="1h", confirmed_by="owner", root=root, clock=clock
    )
    assert tools.run("stepper", root=root)["last_line"] == "arg: hello"
    source.write_text("echo no shebang\n")
    with pytest.raises(core.JobError, match="must start with a #! line"):
        tools.script_put("bad", from_=str(source), root=root)
    with pytest.raises(core.JobError, match="no script named 'nope'"):
        tools.add("x", script="nope", in_="1h", root=root, clock=clock)


def test_a_python_function_is_a_task(root, clock):
    added = tools.add(
        "named",
        call="os.path:basename",
        param=["p=/a/b"],
        in_="1h",
        dry_run=True,
        root=root,
        clock=clock,
    )
    assert added["job"]["task"]["argv"] == [
        sys.executable,
        "-m",
        "whenthen",
        "call",
        "os.path:basename",
        "--kwargs",
        '{"p": "/a/b"}',
    ]
    assert tools.call("os.path:basename", kwargs='{"p": "/a/b"}') == "b"
    with pytest.raises(core.JobError, match="cannot find 'os.path:nope'"):
        tools.add(
            "x", call="os.path:nope", in_="1h", dry_run=True, root=root, clock=clock
        )
    tools.add("pid", call="os:getpid", every="1h", confirmed_by="test", root=root, clock=clock)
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
    others = 'MAILTO=""\n0 1 * * * /usr/local/bin/backup --pct 50\\%\n'
    cron = FakeCrontab(others, python="/opt/py/bin/python", root="/data/wt")
    assert cron.status()["installed"] is False
    first = cron.install()
    assert first["action"] == "installed" and cron.install()["action"] == "unchanged"
    assert cron.text.startswith(others) and cron.text.count(clock_module.MARKER) == 1
    assert cron.marker.startswith(
        clock_module.MARKER + ":"
    )  # a pinned root has a marker of its own
    line = clock_module.find_line(cron.text, cron.marker)
    assert (
        line
        == f"* * * * * WHENTHEN_DATA_DIR=/data/wt /opt/py/bin/python -m whenthen tick > /dev/null 2>> /data/wt/clock.log {cron.marker}"
    )
    moved = FakeCrontab(cron.text, python="/new/python", root="/data/wt")
    assert "differs" in moved.status()["note"]
    assert (
        moved.install()["action"] == "installed"
        and moved.text.count(clock_module.MARKER) == 1
        and "/new/python" in moved.text
    )
    assert moved.remove()["action"] == "removed" and moved.text == others
    assert moved.remove()["action"] == "unchanged"


class FakeLaunchd(clock_module.LaunchdClock):
    """The launchd clock with launchctl replaced by a small model of launchd."""

    def __init__(
        self, *, loaded=False, missing=False, refuses=False, stuck=False, **kwargs
    ):
        super().__init__(**kwargs)
        self.loaded, self.missing, self.refuses, self.stuck, self.calls = (
            loaded,
            missing,
            refuses,
            stuck,
            [],
        )

    def launchctl(self, *args):
        self.calls.append(args[0])
        code = 0
        if self.missing:
            code = 127
        elif args[0] == "print":
            code = 0 if self.loaded else 113
        elif args[0] == "bootstrap":
            code = (
                5 if self.refuses or self.loaded else 0
            )  # launchd refuses an agent it already has
            self.loaded = self.loaded or not self.refuses
        elif args[0] == "bootout" and not self.stuck:
            self.loaded = False
        return subprocess.CompletedProcess(
            args, code, "", "Bootstrap failed: 5" if code == 5 else ""
        )


def test_launchd_clock_writes_one_agent_and_loads_it(tmp_path):
    agents, data = tmp_path / "agents", str(tmp_path / "wt")
    clock = FakeLaunchd(python="/py", root=data, agents_dir=agents)
    assert clock.status() == {"clock": "launchd", "installed": False, "unit": None}
    assert clock.install()["action"] == "installed" and clock.loaded
    agent = plistlib.loads(clock.path.read_bytes())
    assert (
        agent["ProgramArguments"] == ["/py", "-m", "whenthen", "tick"]
        and agent["StartCalendarInterval"] == {}
    )
    assert agent["EnvironmentVariables"] == {
        "WHENTHEN_DATA_DIR": data
    }  # the job reads the records the installer wrote
    assert (
        agent["AbandonProcessGroup"] is True
    )  # launchd must not end the runs when the tick exits
    assert (
        agent["StandardErrorPath"] == f"{data}/clock.log"
        and agent["StandardOutPath"] == "/dev/null"
    )
    assert (
        tmp_path / "wt"
    ).is_dir()  # launchd does not create the log's folder, and fails the tick without it
    assert agent["Label"] == clock.label and clock.label.startswith(
        clock_module.LAUNCHD_LABEL + "."
    )  # a pinned root has an agent of its own
    assert clock.status()["installed"] is True and "note" not in clock.status()
    clock.calls.clear()
    assert clock.install()["action"] == "unchanged" and "bootstrap" not in clock.calls
    # Another interpreter: the old agent is let go before the new file is loaded.
    moved = FakeLaunchd(python="/new/python", root=data, agents_dir=agents, loaded=True)
    assert "replaces it" in moved.status()["note"]
    assert moved.install()["action"] == "installed" and [
        c for c in moved.calls if c != "print"
    ] == ["bootout", "bootstrap"]
    assert (
        plistlib.loads(moved.path.read_bytes())["ProgramArguments"][0] == "/new/python"
    )
    assert (
        moved.remove()["action"] == "removed"
        and not moved.path.exists()
        and not moved.loaded
    )
    assert moved.remove()["action"] == "unchanged"
    assert (
        clock_module.LaunchdClock(agents_dir=agents).label == clock_module.LAUNCHD_LABEL
    )


def test_launchd_clock_says_what_is_wrong(tmp_path):
    agents, data = tmp_path / "agents", str(tmp_path / "wt")
    FakeLaunchd(python="/py", root=data, agents_dir=agents).install()
    unloaded = FakeLaunchd(
        python="/py", root=data, agents_dir=agents
    )  # the file is there, launchd does not have it
    assert (
        unloaded.status()["installed"] is False
        and "not loaded" in unloaded.status()["problem"]
    )
    assert (
        unloaded.install()["action"] == "installed" and unloaded.status()["installed"]
    )
    with pytest.raises(clock_module.ClockError, match="no `launchctl` command"):
        FakeLaunchd(root=data, agents_dir=tmp_path / "none", missing=True).install()
    # launchd refuses (no session at the screen): said, with the way out, and no file left to load at the next login
    refused = FakeLaunchd(root=data, agents_dir=tmp_path / "other", refuses=True)
    with pytest.raises(clock_module.ClockError, match="--clock cron"):
        refused.install()
    assert not refused.path.exists()


def test_launchd_clock_survives_hand_edits_and_a_stubborn_launchd(tmp_path):
    agents, data = tmp_path / "agents", str(tmp_path / "wt")
    clock = FakeLaunchd(python="/py", root=data, agents_dir=agents)
    clock.install()
    clock.path.write_text(
        "<plist><dict><key>Label</key><string>a & b</string></dict></plist>"
    )  # not XML any more
    assert "replaces it" in clock.status()["note"]  # no traceback from the XML parser
    assert (
        clock.install()["action"] == "installed"
        and plistlib.loads(clock.path.read_bytes())["Label"] == clock.label
    )
    # The file deleted by hand while launchd still runs the agent: seen, and really removed.
    clock.path.unlink()
    assert (
        clock.status()["installed"] is True
        and "its file is gone" in clock.status()["note"]
    )
    assert clock.remove()["action"] == "removed" and not clock.loaded
    # launchd keeps the old agent: nothing is overwritten, and the failure is said.
    clock.install()
    stubborn = FakeLaunchd(
        python="/other", root=data, agents_dir=agents, loaded=True, stuck=True
    )
    before = stubborn.path.read_bytes()
    with pytest.raises(clock_module.ClockError, match="did not let go"):
        stubborn.install()
    assert stubborn.path.read_bytes() == before
    with pytest.raises(clock_module.ClockError, match="still running"):
        stubborn.remove()
    # Two installs at once: the one launchd refuses finds the agent already as wanted, and that is success.
    racing = FakeLaunchd(python="/py", root=data, agents_dir=tmp_path / "race")
    racing.launchctl_real, racing.loaded = racing.launchctl, False

    def lost_the_race(*args):
        if args[0] == "bootstrap":
            racing.loaded = True  # the other install loaded it a moment ago
        return racing.launchctl_real(*args)

    racing.launchctl = lost_the_race
    assert racing.install()["action"] == "unchanged" and racing.path.exists()


class _Named:
    """A clock double with a name, which can be told to fail its removal."""

    def __init__(self, name, *, installed=False, fails=False):
        self.name, self.installed, self.fails = name, installed, fails

    def status(self):
        return {"clock": self.name, "installed": self.installed}

    def install(self):
        self.installed = True
        return {"clock": self.name, "installed": True, "action": "installed"}

    def remove(self):
        if self.fails:
            raise clock_module.ClockError("Operation not permitted")
        had, self.installed = self.installed, False
        return {
            "clock": self.name,
            "installed": False,
            "action": "removed" if had else "unchanged",
        }


def _two_clocks(monkeypatch, **cron_options):
    cron, launchd = _Named("cron", **cron_options), _Named("launchd")
    monkeypatch.setattr(
        clock_module,
        "CLOCKS",
        {"cron": lambda **kwargs: cron, "launchd": lambda **kwargs: launchd},
    )
    return cron, launchd


def test_installing_one_clock_removes_the_other(root, monkeypatch):
    cron, launchd = _two_clocks(monkeypatch)
    assert (
        tools.clock("install", root=root)["clock"] == "cron"
    )  # none installed: the machine's default (pinned to cron in this suite)
    assert tools.clock("status", root=root)["clock"] == "cron"
    switched = tools.clock("install", clock="launchd", root=root)
    assert switched["replaced"] == ["cron"] and launchd.installed and not cron.installed
    assert (
        tools.clock("status", root=root)["clock"] == "launchd"
    )  # with none named: the one installed
    added = tools.add("x", command="echo a", in_="1h", root=root)
    assert (
        added["clock"]["clock"] == "launchd" and not cron.installed
    )  # a new job keeps the installed clock
    # An object handed in is installed and nothing else is looked at.
    mine = _Named("mine")
    tools.clock("install", clock=mine, root=root)
    assert mine.installed and launchd.installed
    with pytest.raises(core.JobError, match="no clock named 'sundial'"):
        tools.clock("status", clock="sundial", root=root)
    assert tools.clock("remove", root=root) == {
        "installed": False,
        "action": "removed",
        "removed": ["launchd"],
    }
    assert tools.clock("remove", root=root)["action"] == "unchanged"


def test_two_clocks_at_once_are_said_and_resolved_towards_the_default(
    root, monkeypatch
):
    cron, launchd = _two_clocks(monkeypatch, installed=True)
    launchd.installed = True
    monkeypatch.setattr(clock_module, "default_name", lambda: "launchd")
    assert any("two clocks" in line for line in tools.status(root=root)["problems"])
    kept = tools.clock(
        "install", root=root
    )  # none named: the machine's default wins, not the first in the table
    assert (
        kept["clock"] == "launchd"
        and kept["replaced"] == ["cron"]
        and not cron.installed
    )


def test_a_clock_that_cannot_be_removed_is_a_warning_not_a_silence(root, monkeypatch):
    cron, launchd = _two_clocks(monkeypatch, installed=True, fails=True)
    monkeypatch.setattr(clock_module, "default_name", lambda: "launchd")  # as on a Mac
    switched = tools.clock("install", clock="launchd", root=root)
    assert launchd.installed and "replaced" not in switched
    assert (
        "cron clock is still installed" in switched["warnings"][0]
        and "Operation not permitted" in switched["warnings"][0]
    )
    added = tools.add("x", command="echo a", in_="1h", root=root)
    assert any(
        "still installed" in line for line in added["warnings"]
    )  # the agent adding a job sees it too
    assert (
        tools.clock("remove", root=root)["installed"] is True
    )  # and a removal that left one says so
    # A clock that cannot even be asked (its scheduler is not on this machine) is neither installed nor a warning.
    cron.installed = False
    assert "warnings" not in tools.clock("install", clock="launchd", root=root)


_REAL_DEFAULT_NAME = clock_module.default_name


def test_the_default_clock_suits_the_machine(monkeypatch):
    monkeypatch.setattr(
        clock_module, "default_name", _REAL_DEFAULT_NAME
    )  # the suite pins it to cron
    session = {"code": 0}
    monkeypatch.setattr(
        clock_module,
        "_run",
        lambda argv, **kwargs: subprocess.CompletedProcess(
            argv, session["code"], "", ""
        ),
    )
    monkeypatch.setattr(clock_module.sys, "platform", "darwin")
    assert clock_module.default_name() == "launchd"
    session["code"] = (
        113  # a Mac reached over ssh, nobody logged in at the screen: an agent cannot load
    )
    assert clock_module.default_name() == "cron"
    monkeypatch.setattr(clock_module.sys, "platform", "linux")
    assert clock_module.default_name() == "cron"


def test_a_scheduler_that_hangs_is_an_error_not_a_hang(monkeypatch):
    def hang(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

    monkeypatch.undo()  # this test is about the real _run; it reaches nothing, because subprocess.run is replaced
    monkeypatch.setattr(clock_module.subprocess, "run", hang)
    monkeypatch.setattr(clock_module.shutil, "which", lambda name: f"/bin/{name}")
    with pytest.raises(clock_module.ClockError, match="did not answer"):
        clock_module.CronClock().read()


def test_cron_line_quotes_paths_and_escapes_percent():
    line = clock_module.cron_line(python="/Users/a b/py%thon", root="/data dir")
    assert "'/Users/a b/py\\%thon'" in line and "WHENTHEN_DATA_DIR='/data dir'" in line


def test_command_line_end_to_end(root, clock, capsys, monkeypatch):
    monkeypatch.setenv("WHENTHEN_DATA_DIR", root)
    monkeypatch.setattr(clock_module, "CLOCKS", {"cron": lambda **kwargs: clock})
    assert (
        main(
            [
                "add",
                "cli-job",
                "--command",
                "echo from the cli",
                "--in",
                "10h",
                "--source",
                "me",
            ]
        )
        == 0
    )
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
    rows = tools.install_skills(home=[str(tmp_path)])
    assert {r["name"] for r in rows} >= {"whenthen", "whenthen-keeper"}
    assert all(r["action"] == "install" for r in rows)
    assert (tmp_path / "skills" / "whenthen" / "SKILL.md").is_file()
    assert (tmp_path / "agents" / "whenthen-keeper.md").is_file()
    assert all(r["action"] == "ok" for r in tools.install_skills(home=[str(tmp_path)]))


def test_a_job_runs_the_script_it_was_added_with_and_no_other(root, clock, tmp_path):
    source = tmp_path / "s.sh"
    source.write_text("#!/bin/sh\necho approved\n")
    tools.script_put("report", from_=str(source), root=root)
    added = tools.add(
        "weekly", script="report", every="1h", confirmed_by="owner", root=root, clock=clock
    )
    assert len(added["job"]["task"]["script_sha256"]) == 64
    assert tools.run("weekly", root=root)["last_line"] == "approved"

    source.write_text("#!/bin/sh\necho something else entirely\n")
    with pytest.raises(core.JobError, match="exists; pass --replace"):
        tools.script_put("report", from_=str(source), root=root)
    changed = tools.script_put("report", from_=str(source), replace=True, root=root)
    assert changed["needs_re_adding"] == ["weekly"]
    refused = tools.run("weekly", root=root)
    assert (
        refused["status"] == "error"
        and "script changed after the job was added" in refused["detail"]
    )
    assert tools.status(root=root, clock=clock)["failing"][0]["name"] == "weekly"

    tools.add(
        "weekly", script="report", every="1h", replace=True, confirmed_by="owner", root=root, clock=clock
    )  # accepted on purpose
    assert tools.run("weekly", root=root)["last_line"] == "something else entirely"


def test_nothing_that_changes_what_runs_is_allowed_inside_a_run(
    root, clock, tmp_path, monkeypatch
):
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
    core.jobs_store(root)["odd"] = {
        "name": "odd",
        "trigger": {"kind": "place"},
        "created_at": "2026-12-02T10:00:00+00:00",
        "policy": {},
        "task": {"argv": ["x"]},
    }
    rows = {row["name"]: row["state"] for row in tools.ls(root=root)}
    assert rows == {"good": "active", "junk": "unreadable", "odd": "unreadable"}
    report = tools.status(root=root, clock=clock)
    assert report["ok"] is False and report["jobs"]["unreadable"] == 2
    assert (
        sum("cannot be read or evaluated" in line for line in report["problems"]) == 2
    )


def test_an_event_job_from_the_verbs(root, clock):
    added = tools.add(
        "on-build",
        command="echo built",
        on_event="build-finished",
        root=root,
        clock=clock,
    )
    assert (
        added["registered"] and "clock" not in added and clock.installed is False
    )  # nothing for a clock to do
    echo = __import__("shutil").which(
        "echo"
    )  # /bin/echo on macOS, /usr/bin/echo on Linux
    assert (
        added["echo"]
        == f"on-build: runs `{echo} built` whenever the event 'build-finished' is fired from outside: `whenthen emit build-finished --id <unique id>`, or `whenthen fire on-build --occurrence <unique id>`."
    )
    (row,) = tools.ls(root=root)
    assert (row["state"], row["next"]) == ("waiting", None)
    report = tools.status(root=root, clock=clock)
    assert report["ok"] is True and report["jobs"]["waiting_for_an_event"] == 1
    assert (
        tools.fire("on-build", occurrence="Build #881", source="ci", root=root)[
            "last_line"
        ]
        == "built"
    )
    assert tools.show("on-build", root=root)["runs"][0]["occurrence"] == "Build #881"


def test_status_reports_a_run_that_never_started(root, clock, monkeypatch):
    tools.add("lost", command="echo hi", every="1m", root=root, clock=clock)
    from datetime import datetime, timedelta, timezone

    past = datetime.now(timezone.utc) - timedelta(minutes=10)
    core.state_store(root)["lost"] = {
        "last_occurrence": past.isoformat(timespec="seconds"),
        "last_key": "20200101T000000Z",
        "claimed_at": past.isoformat(timespec="seconds"),
    }
    core.tick(root=root, now=past, spawn=lambda *a, **k: None)
    problems = tools.status(root=root, clock=clock)["problems"]
    assert any("its run never started" in line for line in problems), problems


def test_text_can_be_given_directly_to_script_put_and_intent_add(root):
    assert (
        tools.script_put("inline", text="#!/bin/sh\necho inline\n", root=root)["script"]
        == "inline"
    )
    assert (
        tools.intent_add(text='{"key": "k", "argv": ["echo", "{what}"]}', root=root)[
            "key"
        ]
        == "k"
    )
    with pytest.raises(core.JobError, match="not both"):
        tools.script_put("both", text="#!/bin/sh\n", from_="x", root=root)
    with pytest.raises(ValueError, match="must be a JSON object"):
        tools.intent_add(text="[1, 2]", root=root)


def test_every_verb_is_importable_from_the_package_and_no_plumbing_is():
    import whenthen

    assert {f.__name__ for f in tools.verbs} == set(whenthen.__all__) - {
        "WhenthenError"
    }
    assert all(getattr(whenthen, f.__name__) is f for f in tools.verbs)
    assert not {f.__name__ for f in tools.machine_verbs} & set(whenthen.__all__)


def test_every_expected_error_shares_one_base():
    from whenthen import WhenthenError, store, triggers, vocabulary

    for error in (
        core.JobError,
        triggers.TriggerError,
        vocabulary.IntentError,
        store.BadName,
        clock_module.ClockError,
    ):
        assert issubclass(error, WhenthenError)


def test_crontab_handling_keeps_odd_lines_exactly():
    odd = "0 1 * * * printf 'a\x0cb\u2028c'\n# * * * * * old # whenthen:clock\n0 2 * * * caf\udce9\r\n"
    cron = FakeCrontab(odd, python="/py", root="/d")
    assert cron.status()["installed"] is False  # a commented-out copy is not ours
    cron.install()
    assert cron.text.startswith(odd) and cron.text.count("\n") == odd.count("\n") + 1
    cron.remove()
    assert cron.text == odd


def test_two_data_roots_each_keep_their_clock_line(monkeypatch):
    monkeypatch.delenv("WHENTHEN_DATA_DIR", raising=False)
    default = FakeCrontab("", python="/py")
    default.install()
    assert default.marker == clock_module.MARKER
    other = FakeCrontab(default.text, python="/py", root="/data/B")
    other.install()
    third = FakeCrontab(other.text, python="/py", root="/data/C")
    third.install()
    assert third.text.count("\n") == 3
    for clock_ in (
        FakeCrontab(third.text, python="/py"),
        FakeCrontab(third.text, python="/py", root="/data/B"),
    ):
        assert clock_.status()["installed"] is True
    other.text = third.text
    other.remove()
    assert (
        FakeCrontab(other.text, python="/py").status()["installed"]
        and "/data/C" in other.text
        and "/data/B" not in other.text
    )


def test_a_line_break_in_a_path_never_reaches_the_crontab():
    with pytest.raises(clock_module.ClockError, match="line break"):
        clock_module.cron_line(
            python="/py", root="/tmp/x\n* * * * * touch /tmp/pwned #"
        )


def test_a_repeated_flag_adds_to_the_list(root, capsys, monkeypatch):
    from whenthen.__main__ import main

    monkeypatch.setenv("WHENTHEN_DATA_DIR", str(root))
    main(
        [
            "add",
            "a",
            "--command",
            "echo hi",
            "--env",
            "A=1",
            "--env",
            "B=x=y",
            "--times",
            "06:00",
            "--tz",
            "UTC",
            "--dry-run",
        ]
    )
    env = json.loads(capsys.readouterr().out)["job"]["task"]["env"]
    assert (env["A"], env["B"]) == ("1", "x=y")
    main(
        [
            "intent-add",
            "k",
            "--command",
            "echo {a} {b}",
            "--phrase",
            "one two",
            "--phrase",
            "three",
        ]
    )
    assert json.loads(capsys.readouterr().out)["phrases"] == ["one two", "three"]
    main(
        [
            "add",
            "b",
            "--intent",
            "k",
            "--param",
            "a=1",
            "--param",
            "b=2",
            "--every",
            "1h",
            "--dry-run",
        ]
    )
    assert json.loads(capsys.readouterr().out)["job"]["task"]["argv"][-2:] == ["1", "2"]


def test_shell_syntax_in_a_command_is_pointed_out(root):
    added = tools.add(
        "piped", command="echo hi | wc -l", every="1h", dry_run=True, root=root
    )
    assert "without a shell" in added["warnings"][0] and "'|'" in added["warnings"][0]
    assert (
        tools.add("plain", command="echo hi", every="1h", dry_run=True, root=root)[
            "warnings"
        ]
        == []
    )


OPEN = "echo it's done"  # a quote that nothing closes


@pytest.mark.parametrize(
    "argv, flag",
    [
        (["add", "a", "--every", "1h", "--command", OPEN], "--command"),
        (["add", "a", "--every", "1h", "--script", OPEN], "--script"),
        (["add", "a", "--when", OPEN, "--command", "echo hi"], "--when"),
        (
            ["add", "a", "--every", "1h", "--command", "echo hi", "--on-failure-command", OPEN],
            "--on-failure-command",
        ),
        (["on-failure", "--command", OPEN], "--command"),
        (["intent-add", "k", "--command", OPEN], "--command"),
        (["intent-add", json.dumps({"key": "k", "command": OPEN})], '"command"'),
        (["intent-add", json.dumps({"key": "k", "command": None})], '"command"'),
    ],
)  # fmt: skip
def test_a_command_that_cannot_be_split_is_named_in_one_line(
    root, capsys, monkeypatch, argv, flag
):
    monkeypatch.setenv("WHENTHEN_DATA_DIR", str(root))
    if argv[0] == "intent-add" and len(argv) == 2:
        argv = ["intent-add", "--text", argv[1]]
    try:
        code = main(argv)
    except SystemExit as stopped:
        code = stopped.code
    said = capsys.readouterr().err
    assert code not in (0, None) and "Traceback" not in said
    assert flag in said and ("close the quote" in said or "must be text" in said)
    assert not list(core.jobs_store(root))


def test_what_is_wrong_with_the_words_is_said(root):
    with pytest.raises(core.JobError, match="the backslash at its end"):
        tools.add("a", command="echo hi \\", every="1h", root=root)
    with pytest.raises(store.BadName, match="script name"):
        tools.add("a", script="  ", every="1h", root=root)
    for given in ({"command": OPEN}, {"text": json.dumps({"command": OPEN})}):
        with pytest.raises(vocabulary.IntentError, match="close the quote"):
            tools.intent_add("k", **given, root=root)


def test_an_apostrophe_in_a_wrapped_argument_is_no_error(root):
    added = tools.add(
        "said", command="""env A=1 echo "it's done" """, every="1h", dry_run=True, root=root
    )
    assert added["job"]["task"]["argv"][1:] == ["A=1", "echo", "it's done"]


def test_a_function_is_checked_where_the_job_will_run(root, tmp_path, monkeypatch):
    (tmp_path / "only_here.py").write_text("def f():\n    return 1\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.syspath_prepend(str(tmp_path))
    with pytest.raises(core.JobError, match="not where the job will run"):
        tools.add("c", call="only_here:f", every="1h", dry_run=True, root=root)
    assert tools.add(
        "c", call="only_here:f", every="1h", cwd=str(tmp_path), dry_run=True, root=root
    )["job"]


def test_expected_failures_are_one_line_not_a_traceback(root, capsys, monkeypatch):
    from whenthen.__main__ import main

    monkeypatch.setenv("WHENTHEN_DATA_DIR", str(root))
    for argv in (
        ["add", "a", "--command", "echo hi", "--in", "99999999d"],
        ["add", "a", "--command", "echo hi", "--every", "600.5s"],
        ["add", "a", "--command", "echo hi", "--times", "07:00", "--weekdays", "1-5"],
        [
            "add",
            "a",
            "--command",
            "echo hi",
            "--times",
            "07:00",
            "--weekdays",
            "monkey",
        ],
        ["add", "a", "--command", "echo hi", "--at", "20261203"],
        ["script-put", "s", "--from", "/nonexistent/file"],
        ["intent-add", "--from", "/nonexistent.json"],
        ["call", "os.path:basename", "--kwargs", "[1]"],
    ):
        try:
            code = main(argv)
        except SystemExit as stopped:
            code = stopped.code
        assert code not in (0, None), argv
        said = capsys.readouterr().err
        assert "Traceback" not in said and said.strip(), argv


def test_log_shows_the_newest_run_that_has_a_log(root, clock):
    tools.add("g", command="echo logged", every="1h", root=root, clock=clock)
    tools.run("g", root=root)
    core._write_record(
        "g",
        "20300101T000000Z",
        {
            "job": "g",
            "occurrence": "20300101T000000Z",
            "status": "missed",
            "detail": "due 2h ago",
        },
        root=root,
    )
    assert tools.log("g", root=root)["lines"] == ["logged"]
    assert any(
        "was not run" in line
        for line in tools.status(root=root, clock=clock)["problems"]
    )


def test_a_pinned_clock_runs_a_copy_the_tree_cannot_break(tmp_path):
    data = str(tmp_path / "wt")
    copy = clock_module.pin_package(data)
    assert clock_module.pin_package(data) == copy  # the same code: one copy
    done = subprocess.run(
        [sys.executable, "-c", "import whenthen; print(whenthen.__file__)"],
        env={"PYTHONPATH": copy}, cwd=tmp_path, capture_output=True, text=True,
    )  # fmt: skip
    assert done.stdout.strip().startswith(copy), done


def test_a_pinned_cron_line_names_the_copy_and_status_does_not_call_it_stale(tmp_path):
    data = str(tmp_path / "wt")
    cron = FakeCrontab(python="/py", root=data, pythonpath=clock_module.pin_package(data))
    assert "PYTHONPATH=" in cron.install()["line"]
    fresh = FakeCrontab(cron.text, python="/py", root=data)  # an install without --pin
    status = fresh.status()
    assert status["pinned"] == cron.pythonpath and "note" not in status
    assert "PYTHONPATH" not in fresh.install()["line"]  # which unpins it


def test_a_pinned_launchd_agent_sets_pythonpath(tmp_path):
    data = str(tmp_path / "wt")
    copy = clock_module.pin_package(data)
    clock = FakeLaunchd(
        python="/py", root=data, agents_dir=tmp_path / "agents", pythonpath=copy
    )
    clock.install()
    agent = plistlib.loads(clock.path.read_bytes())
    assert agent["EnvironmentVariables"]["PYTHONPATH"] == copy
    plain = FakeLaunchd(
        python="/py", root=data, agents_dir=tmp_path / "agents", loaded=True
    )
    assert plain.status()["pinned"] == copy and "note" not in plain.status()


def test_adding_a_job_keeps_a_pinned_clock_pinned(tmp_path, monkeypatch):
    """Only `clock install` without --pin unpins; `add` keeps the clock as installed (#52)."""
    data, crontab = str(tmp_path / "wt"), {"text": ""}

    class Shared(FakeCrontab):
        def read(self):
            return crontab["text"]

        def write(self, text):
            crontab["text"] = text

    monkeypatch.setitem(clock_module.CLOCKS, "cron", Shared)
    monkeypatch.setattr(tools, "_remove_clocks", lambda root, but=None: ([], []))
    tools.clock("install", pin=True, root=data, clock="cron")
    pinned = Shared(root=data).status()["pinned"]
    tools.add("x", command="true", every="1h", root=data, clock="cron")
    assert Shared(root=data).status().get("pinned") == pinned
    tools.clock("install", root=data, clock="cron")
    assert "pinned" not in Shared(root=data).status()


def test_pin_goes_with_install_only(root, clock):
    with pytest.raises(core.JobError):
        tools.clock("status", pin=True, root=root, clock=clock)


def _offer(tmp_path, monkeypatch, documents, *, name="offerpkg"):
    """An installed distribution whose entry point names a JSON file of intents."""
    site = tmp_path / "site"
    info = site / f"{name}-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n")
    (info / "entry_points.txt").write_text(
        f"[whenthen.intents]\n{name} = {name}.data:intents.json\n"
    )
    (site / name / "data").mkdir(parents=True)
    (site / name / "data" / "intents.json").write_text(json.dumps(documents))
    monkeypatch.syspath_prepend(str(site))
    return site


DAYS = {
    "key": "prune",
    "argv": ["{python}", "-m", "pruner", "--days", "{days}"],
    "params": {"days": {"type": "int", "default": 7}},
}


def test_typed_parameters_are_checked_when_the_job_is_added(root, clock):
    tools.intent_add(text=json.dumps(DAYS), root=root)
    row = {r["key"]: r for r in tools.intents(root=root)}["prune"]
    assert row["params"] == {"days": "optional (int, default 7)"}
    echo = lambda **kw: tools.add(  # noqa: E731
        "p", intent="prune", every="1d", dry_run=True, root=root, clock=clock, **kw
    )
    assert echo()["job"]["task"]["argv"][-1] == "7"  # the default
    assert echo(param=["days=30"])["job"]["task"]["argv"][-1] == "30"
    with pytest.raises(Exception, match="days as int"):
        echo(param=["days=often"])
    with pytest.raises(Exception, match="does not take"):
        tools.intent_add(
            text=json.dumps({**DAYS, "key": "bad", "params": {"nope": {"type": "int"}}}),
            root=root,
        )
    with pytest.raises(Exception, match="the types are"):
        tools.intent_add(
            text=json.dumps({**DAYS, "key": "bad", "params": {"days": {"type": "date"}}}),
            root=root,
        )


def test_a_package_offers_its_entries_and_nothing_joins_until_added(
    root, tmp_path, monkeypatch
):
    _offer(tmp_path, monkeypatch, [DAYS, {"key": "other", "argv": ["{python}", "-V"]}])
    offered = {r["key"]: r for r in tools.intents(discover=True, root=root)}
    assert offered["prune"]["state"] == "new" and offered["prune"]["from"] == "offerpkg"
    assert tools.intents(root=root) == []  # offering stores nothing
    added = tools.intent_add(discovered="prune", root=root)
    assert added["contributed_by"] == "offerpkg"
    assert tools.intents(discover=True, root=root)[0]["state"] in ("same", "new")
    states = {r["key"]: r["state"] for r in tools.intents(discover=True, root=root)}
    assert states == {"prune": "same", "other": "new"}
    with pytest.raises(Exception, match="no installed package offers"):
        tools.intent_add(discovered="missing", root=root)


def test_a_broken_offer_is_a_row_not_an_error(root, tmp_path, monkeypatch):
    site = _offer(tmp_path, monkeypatch, [DAYS])
    (site / "offerpkg" / "data" / "intents.json").write_text("{not json")
    rows = tools.intents(discover=True, root=root)
    assert rows[0]["state"] == "error" and rows[0]["from"] == "offerpkg"


def test_a_marked_job_is_refused_until_a_person_confirms_it(root, clock, tmp_path):
    ask = lambda **kw: tools.add(  # noqa: E731
        "wipe", command="rm -rf /tmp/whenthen-never-run", every="1d", root=root, clock=clock, **kw
    )
    seen = ask(dry_run=True)["review"]  # a dry run reports the mark and stores nothing
    assert seen["marked"] and seen["needs"] and "deletes files (rm)" in seen["reasons"]
    with pytest.raises(core.JobError, match="needs a person's yes"):
        ask()
    assert tools.ls(root=root) == []
    with pytest.raises(core.JobError):
        ask(confirmed_by="   ")  # a blank yes is no yes
    done = ask(confirmed_by="the owner")
    assert "confirmed by the owner, as stated by the caller" in done["echo"]
    assert done["registered"] and done["job"]["confirmed_by"] == "the owner"
    assert done["job"]["review"] == seen["reasons"]


def test_an_unmarked_job_needs_no_confirmation(root, clock):
    done = tools.add("fine", command=f"{sys.executable} -V", every="1d", root=root, clock=clock)
    assert done["registered"] and done["review"]["marked"] is False


def test_the_persons_own_rules_and_a_replaceable_classifier(root, clock):
    (Path(root)).mkdir(parents=True)
    (Path(root) / "risk.json").write_text(json.dumps({"deny": ["echo"], "allow": ["rm"]}))
    with pytest.raises(core.JobError, match="denied by your risk.json"):
        tools.add("e", command="echo hi", every="1d", root=root, clock=clock)
    assert tools.add("r", command="rm /tmp/x", every="1d", root=root, clock=clock)["registered"]
    (Path(root) / "risk.json").write_text("{broken")
    with pytest.raises(Exception, match="not valid JSON"):
        tools.add("b", command="echo hi", every="1d", root=root, clock=clock)
    (Path(root) / "risk.json").write_text("{}")
    strict = tools.add(
        "s", command=f"{sys.executable} -V", every="1d", root=root, clock=clock,
        dry_run=True, reviewer=lambda task: ["a stricter reviewer said no"],
    )  # fmt: skip
    assert strict["review"]["reasons"] == ["a stricter reviewer said no"]


def test_typed_values_reach_argv_in_their_canonical_form():
    from whenthen import vocabulary as V

    it = V.make_intent("k", argv=["head", "-n", "{lines}", "--verbose={loud}"],
                       params={"lines": {"type": "int"}, "loud": {"type": "bool", "default": True}})
    assert V.expand(it, {"lines": " 7", "loud": "yes"})[2:] == ["7", "--verbose=true"]
    assert V.expand(it, {"lines": "1_000", "loud": "off"})[2:] == ["1000", "--verbose=false"]
    assert V.expand(it, {"lines": "٣"})[2:] == ["3", "--verbose=true"]  # a default is spelt the same way
    f = V.make_intent("f", argv=["prog", "{ratio}"], params={"ratio": {"type": "float"}})
    for bad in ("nan", "inf", "-inf"):
        with pytest.raises(V.IntentError, match="float"):
            V.expand(f, {"ratio": bad})
    assert V.expand(f, {"ratio": " 0.5"})[1] == "0.5"


def test_an_editable_install_is_discovered_too(root, tmp_path, monkeypatch):
    """The metadata is in one folder and the package's own files in another (PEP 660)."""
    meta, src = tmp_path / "meta", tmp_path / "src"
    info = meta / "demo_offer-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: demo-offer\nVersion: 1.0\n")
    (info / "entry_points.txt").write_text("[whenthen.intents]\ndemo = demo_offer.data:intents.json\n")
    (src / "demo_offer" / "data").mkdir(parents=True)
    (src / "demo_offer" / "__init__.py").write_text("")
    (src / "demo_offer" / "data" / "intents.json").write_text(json.dumps({"key": "demo-sync", "argv": ["echo", "hi"]}))
    monkeypatch.syspath_prepend(str(meta))
    monkeypatch.syspath_prepend(str(src))
    rows = tools.intents(discover=True, root=root)
    assert [(r["key"], r["state"]) for r in rows] == [("demo-sync", "new")]


def test_the_echo_says_how_a_failed_run_is_retried(root):
    # a wrong --retry-on must be visible before the job is trusted (whenthen#102)
    added = tools.add(
        "tell",
        command=f"{sys.executable} -c pass",
        every="1h",
        retry=2,
        retry_after="10m",
        retry_on="2",
        dry_run=True,
        root=root,
    )
    assert "a failed run retried up to 2 times (only on exit 2)" in added["echo"]


def test_intents_list_where_each_runs(root, tmp_path):
    """#130: a caller comparing a stored intent with its own file sees the folder it runs in."""
    tools.intent_add("here", command="echo hi", cwd=str(tmp_path), root=root)
    tools.intent_add("anywhere", command="echo hi", root=root)
    rows = {r["key"]: r for r in tools.intents(root=root)}
    assert rows["here"]["cwd"] == str(tmp_path) and rows["anywhere"]["cwd"] is None
