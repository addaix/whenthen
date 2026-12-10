"""The subscription-only guard: no run starts while an API-key route is reachable."""

import json
import stat
import sys
from datetime import datetime, timezone

import pytest

from whenthen import core, guards, triggers

NOW = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
SUBSCRIBED = {"authMethod": "claude.ai", "subscriptionType": "max"}


@pytest.fixture(autouse=True)
def no_managed_settings(monkeypatch):
    """This machine's own managed settings must not decide a test."""
    monkeypatch.setattr(guards, "_MANAGED_SETTINGS", ())


@pytest.mark.parametrize("name", [*guards.ROUTE_VARS, "ANTHROPIC_FOO_KEY", "AWS_BEARER_TOKEN_BEDROCK"])
def test_a_route_variable_is_refused(name):
    assert guards.check_env({"HOME": "/h", name: "x"}) == [f"{name} is set"]


def test_an_empty_or_ordinary_variable_is_not_a_route():
    env = {"HOME": "/h", "ANTHROPIC_API_KEY": "", "FOO": "1", "OPENAI_API_KEY": "k"}
    assert guards.check_env({**env, "ANTHROPIC_MODEL": "m"}) == []


def test_the_worker_env_is_an_allowlist():
    env = {"HOME": "/h", "PATH": "/b", "NEW_KEY_VARIABLE": "x", "WHENTHEN_JOB": "j"}
    assert guards.worker_env(env) == {"HOME": "/h", "PATH": "/b", "WHENTHEN_JOB": "j"}


def test_the_allowlist_keeps_what_the_job_asked_for_but_never_a_route():
    env = {"HOME": "/h", "SSH_AUTH_SOCK": "s", "OTHER": "o", "ANTHROPIC_API_KEY": "k"}
    kept = guards.worker_env(env, extra={"SSH_AUTH_SOCK", "ANTHROPIC_API_KEY"})
    assert kept == {"HOME": "/h", "SSH_AUTH_SOCK": "s"}


def test_the_login_must_be_the_subscription():
    assert guards.auth_verdict(SUBSCRIBED, {}) is None
    assert "no subscription" in guards.auth_verdict({"authMethod": "claude.ai"}, {})
    assert guards.auth_verdict(
        {"authMethod": "oauth_token"}, {"CLAUDE_CODE_OAUTH_TOKEN": "t"}
    ) is None
    assert guards.auth_verdict({"authMethod": "oauth_token"}, {})
    assert guards.auth_verdict({"authMethod": "api_key"}, {})
    assert guards.auth_verdict({}, {})  # an unreadable status fails closed


def test_files_that_configure_a_route_are_found(tmp_path):
    home, project = tmp_path / "home", tmp_path / "proj"
    (home / ".claude").mkdir(parents=True)
    (project / ".claude").mkdir(parents=True)
    (home / ".claude" / "settings.json").write_text(json.dumps({"apiKeyHelper": "x"}))
    (project / ".claude" / "settings.local.json").write_text(
        json.dumps({"env": {"ANTHROPIC_BASE_URL": "u", "OK": "1"}})
    )
    (home / ".claude.json").write_text(json.dumps({"primaryApiKey": "k"}))
    found = guards.check_files({"HOME": str(home)}, str(project))
    assert len(found) == 3
    assert any("apiKeyHelper" in r for r in found)
    assert any("ANTHROPIC_BASE_URL" in r for r in found)
    assert any("primaryApiKey" in r for r in found)
    assert guards.check_files({"HOME": str(tmp_path / "none")}, None) == []
    # the job's own folder is $HOME when it has none, and CLAUDE_CONFIG_DIR moves the user's
    (home / ".claude" / "settings.local.json").write_text(json.dumps({"apiKeyHelper": "y"}))
    assert any("settings.local.json" in r for r in guards.check_files({"HOME": str(home)}, None))
    other = tmp_path / "other"
    other.mkdir()
    (other / ".claude.json").write_text(json.dumps({"primaryApiKey": "k"}))
    (other / "settings.json").write_text("{not json")
    found = guards.check_files({"HOME": str(home), "CLAUDE_CONFIG_DIR": str(other)}, str(tmp_path / "none"))
    assert len(found) == 2 and any("not valid JSON" in r for r in found)
    (home / ".claude" / "settings.json").write_text(json.dumps({"forceLoginMethod": "console"}))
    assert any("forceLoginMethod" in r for r in guards.check_files({"HOME": str(home)}, str(project)))


def fake_claude(tmp_path):
    """A program named claude that leaves a mark when it runs."""
    mark = tmp_path / "ran.json"
    program = tmp_path / "claude"
    program.write_text(
        f"#!{sys.executable}\nimport json, os\n"
        f"open({str(mark)!r}, 'w').write(json.dumps(sorted(os.environ)))\n"
    )
    program.chmod(program.stat().st_mode | stat.S_IEXEC)
    return program, mark


def agent_job(root, program, *, env=None, **policy):
    task = core.command_task([str(program)], env=env)
    made = core.make_job(
        "agent", trigger=triggers.build(now=NOW, every="1h"), task=task, now=NOW, **policy
    )
    return core.put_job(made, root=root)


@pytest.fixture
def home(tmp_path, monkeypatch):
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return tmp_path / "home"


def test_a_claude_job_refused_on_a_route_runs_nothing(root, tmp_path, home, monkeypatch):
    program, mark = fake_claude(tmp_path)
    monkeypatch.setattr(guards, "claude_status", lambda env, cwd, **kw: SUBSCRIBED)
    agent_job(root, program, env={"ANTHROPIC_API_KEY": "sk-secret"})
    record = core.fire("agent", root=root)
    assert record["status"] == "error" and not mark.exists()
    assert "ANTHROPIC_API_KEY is set" in record["detail"]
    assert "sk-secret" not in json.dumps(record)


def test_a_claude_job_refused_when_the_login_is_not_the_subscription(
    root, tmp_path, home, monkeypatch
):
    program, mark = fake_claude(tmp_path)
    monkeypatch.setattr(
        guards, "claude_status", lambda env, cwd, **kw: {"authMethod": "api_key"}
    )
    agent_job(root, program)
    record = core.fire("agent", root=root)
    assert record["status"] == "error" and not mark.exists()
    assert "authMethod" in record["detail"]


def test_a_subscribed_claude_job_runs_with_the_allowlisted_env(
    root, tmp_path, home, monkeypatch
):
    program, mark = fake_claude(tmp_path)
    seen = {}

    def status(env, cwd, **kw):
        seen.update(env=dict(env))
        return SUBSCRIBED

    monkeypatch.setattr(guards, "claude_status", status)
    agent_job(root, program, env={"ASKED_FOR": "1"})
    monkeypatch.setenv("SHELL", "/bin/sh")
    record = core.fire("agent", root=root)
    assert record["status"] == "ok", record
    assert "ASKED_FOR" in json.loads(mark.read_text())  # what the job asked for stays
    assert "ASKED_FOR" in seen["env"]


def test_the_guard_is_off_for_other_programs_and_when_asked(
    root, tmp_path, home, monkeypatch
):
    monkeypatch.setattr(guards, "claude_status", lambda *a, **k: pytest.fail("asked"))
    task = core.command_task([sys.executable, "-c", "pass"], env={"ANTHROPIC_API_KEY": "x"})
    other = core.make_job(
        "o", trigger=triggers.build(now=NOW, every="1h"), task=task, now=NOW
    )
    core.put_job(other, root=root)
    assert core.fire("o", root=root)["status"] == "ok"
    program, _ = fake_claude(tmp_path)
    agent_job(root, program, env={"ANTHROPIC_API_KEY": "x"}, subscription_only=False)
    assert core.fire("agent", root=root)["status"] == "ok"


def test_a_job_can_ask_for_the_guard_on_any_program(root, home, monkeypatch):
    monkeypatch.setattr(guards, "claude_status", lambda *a, **k: SUBSCRIBED)
    task = core.command_task([sys.executable, "-c", "pass"], env={"ANTHROPIC_API_KEY": "x"})
    made = core.make_job(
        "s", trigger=triggers.build(now=NOW, every="1h"), task=task, now=NOW,
        subscription_only=True,
    )  # fmt: skip
    core.put_job(made, root=root)
    assert "ANTHROPIC_API_KEY" in core.fire("s", root=root)["detail"]


def test_the_option_reads_the_text_a_command_line_gives():
    from whenthen import tools

    assert [tools._truth(v, what="x") for v in (None, True, "false", "No", "1")] == [
        None, True, False, False, True,
    ]  # fmt: skip
    with pytest.raises(core.JobError):
        tools._truth("maybe", what="x")


@pytest.mark.parametrize(
    "argv",
    [["claude", "-p"], ["/usr/bin/env", "claude", "-p"], ["timeout", "9", "Claude"],
     ["/x/claude-code", "-p"]],
)  # fmt: skip
def test_an_agent_is_found_anywhere_in_the_command(argv):
    assert guards.is_agent({"argv": argv})
    assert not guards.is_agent({"argv": ["/usr/bin/python3", "-c", "pass"]})


def test_the_status_check_never_runs_the_jobs_own_program(root, tmp_path, home, monkeypatch):
    """A job that is a script, with the guard asked for, must not be run to find the login."""
    ran = tmp_path / "script-ran"
    script = tmp_path / "script.sh"
    script.write_text(f"#!/bin/sh\ntouch {ran}\n")
    script.chmod(0o755)
    empty = tmp_path / "bin"
    empty.mkdir()
    task = core.command_task([str(script)], env={"PATH": str(empty)})
    made = core.make_job(
        "s", trigger=triggers.build(now=NOW, every="1h"), task=task, now=NOW,
        subscription_only=True,
    )  # fmt: skip
    core.put_job(made, root=root)
    record = core.fire("s", root=root)
    assert record["status"] == "error" and not ran.exists()


def status_program(tmp_path, body):
    program = tmp_path / "bin" / "claude"
    program.parent.mkdir(exist_ok=True)
    program.write_text(f"#!{sys.executable}\n{body}\n")
    program.chmod(0o755)
    return str(program.parent)


def test_claude_status_reads_json_and_fails_closed(tmp_path, home):
    ok = status_program(tmp_path, "print('{\"authMethod\": \"claude.ai\"}')")
    assert guards.claude_status({"PATH": ok}, None) == {"authMethod": "claude.ai"}
    assert guards.claude_status({"PATH": str(tmp_path / "nothing")}, None) == {}
    junk = status_program(tmp_path, "print('not json')")
    assert guards.claude_status({"PATH": junk}, None) == {}
    failing = status_program(tmp_path, "import sys; sys.exit(1)")
    assert guards.claude_status({"PATH": failing}, None) == {}


def test_claude_status_that_hangs_fails_closed(tmp_path, home, monkeypatch):
    slow = status_program(tmp_path, "import time; time.sleep(30)")
    monkeypatch.setattr(guards, "STATUS_TIMEOUT_S", 0.5)
    assert guards.claude_status({"PATH": slow}, None) == {}


# ------------------------------------------------------------------ agent tasks (#5)


@pytest.fixture
def fake_agent(tmp_path, home, monkeypatch):
    """A `claude` on the PATH that prints a result object; its status check says subscribed."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    out = tmp_path / "result.json"
    out.write_text(json.dumps({"type": "result", "is_error": False, "result": "all done",
                               "total_cost_usd": 0.12, "num_turns": 3, "subtype": "success"}))
    program = bin_ / "claude"
    program.write_text(f"#!{sys.executable}\nimport sys\nprint(open({str(out)!r}).read())\n")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_}:{__import__('os').environ['PATH']}")
    monkeypatch.setattr(guards, "claude_status", lambda *a, **k: SUBSCRIBED)
    return out


def test_an_agent_job_is_built_safe_and_its_result_lands_in_the_run_record(root, clock, fake_agent):
    from whenthen import tools

    plan = tools.add(
        "digest", agent="summarise the inbox", agent_budget=0.5, every="1d",
        dry_run=True, root=root, clock=clock,
    )  # fmt: skip
    argv = plan["job"]["task"]["argv"]
    assert argv[1:3] == ["-p", "summarise the inbox"]
    assert argv[argv.index("--permission-mode") + 1] == "dontAsk"
    assert argv[argv.index("--allowedTools") + 1] == "Read,Grep,Glob"
    assert argv[argv.index("--max-budget-usd") + 1] == "0.5"
    assert plan["job"]["policy"]["timeout_s"] == 1800
    assert plan["review"]["marked"]  # an agent run needs a person's yes
    with pytest.raises(core.JobError, match="needs a person's yes"):
        tools.add("digest", agent="x", every="1d", root=root, clock=clock)
    tools.add("digest", agent="summarise the inbox", every="1d", confirmed_by="owner", root=root, clock=clock)
    record = core.fire("digest", root=root)
    assert record["status"] == "ok"
    assert record["result"] == {
        "message": "all done", "is_error": False, "subtype": "success",
        "terminal_reason": None, "turns": 3, "cost_usd": 0.12, "errors": [],
    }  # fmt: skip


def test_an_agent_that_reports_an_error_is_a_failed_run_even_at_exit_zero(root, clock, fake_agent):
    from whenthen import tools

    fake_agent.write_text(json.dumps({"type": "result", "is_error": True, "subtype": "error_max_budget_usd"}))
    tools.add("cap", agent="x", every="1d", confirmed_by="owner", root=root, clock=clock)
    record = core.fire("cap", root=root)
    assert record["status"] == "failed" and "error_max_budget_usd" in record["detail"]


def test_what_goes_with_agent_is_checked(root, clock, fake_agent, tmp_path):
    from whenthen import tools

    with pytest.raises(core.JobError, match="exactly one"):
        tools.add("x", agent="p", command="echo a", every="1d", root=root, clock=clock)
    with pytest.raises(core.JobError, match="go with --agent"):
        tools.add("x", command="echo a", agent_budget=1, every="1d", root=root, clock=clock)
    prompt = tmp_path / "prompt.md"
    prompt.write_text("do the thing\n")
    plan = tools.add("x", agent_from=str(prompt), agent_tools="Read, Bash(git status)", every="1d",
                     dry_run=True, root=root, clock=clock)  # fmt: skip
    assert plan["job"]["task"]["argv"][2] == "do the thing\n"
    assert "Read,Bash(git status)" in plan["job"]["task"]["argv"]


def test_an_agent_run_has_only_the_named_tools_and_no_connectors():
    from whenthen import agents

    argv = agents.claude_argv("x", tools=["Read", "Bash(git log:*)", "Bash(git diff:*)"], program="claude")
    assert argv[argv.index("--tools") + 1] == "Read,Bash"  # the tools that exist at all
    assert argv[argv.index("--allowedTools") + 1] == "Read,Bash(git log:*),Bash(git diff:*)"
    assert "--strict-mcp-config" in argv  # the owner's connectors are not the job's business


def test_a_tool_entry_cannot_widen_the_run():
    from whenthen import agents

    for bad in ("default", "*", "mcp__x__y", "Read;rm"):
        with pytest.raises(agents.AgentError):
            agents.claude_argv("x", tools=[bad], program="claude")
    assert agents.split_tools("Read, Bash(x --f=%h,%s), Grep") == ["Read", "Bash(x --f=%h,%s)", "Grep"]
    argv = agents.claude_argv("x", program="claude")
    assert argv[argv.index("--setting-sources") + 1] == "project" and "--disable-slash-commands" in argv


def test_an_agent_job_added_with_old_flags_runs_with_todays(root, clock, fake_agent, tmp_path):
    from whenthen import agents, tools

    tools.add("old", agent="summarise", agent_tools="Read", agent_budget=0.5, every="1d", confirmed_by="owner", root=root, clock=clock)
    job = core.get_job("old", root=root)
    old = [a for a in job["task"]["argv"] if a not in ("--strict-mcp-config", "--disable-slash-commands")]
    i = old.index("--setting-sources")
    del old[i : i + 2], old[old.index("--tools") : old.index("--tools") + 2]
    core.put_job({**job, "task": {**job["task"], "argv": old}}, replace=True, root=root)
    now = agents.current(core.get_job("old", root=root)["task"])["argv"]
    assert "--tools" in now and "--strict-mcp-config" in now and now[now.index("--setting-sources") + 1] == "project"
    assert now[now.index("-p") + 1] == "summarise" and now[now.index("--max-budget-usd") + 1] == "0.5"
    record = core.fire("old", occurrence="a", root=root)
    assert "--strict-mcp-config" in record["argv"]


def test_an_agent_run_is_a_named_session_the_record_can_resume(root, clock, fake_agent):
    from whenthen import agents, tools

    fake_agent.write_text(json.dumps({"type": "result", "is_error": False, "result": "ok", "session_id": "abc-123"}))
    tools.add("digest", agent="summarise", every="1d", confirmed_by="owner", root=root, clock=clock)
    argv = agents.current(core.get_job("digest", root=root)["task"])["argv"]  # the name survives the rebuild
    assert argv[argv.index("--name") + 1] == "digest"
    record = core.fire("digest", occurrence="a", root=root)
    assert record["argv"][record["argv"].index("--name") + 1] == "digest"
    assert record["result"]["session_id"] == "abc-123"


def test_each_agent_run_has_its_session_id_even_when_it_prints_nothing(root, clock, fake_agent):
    from whenthen import tools

    fake_agent.write_text("killed before it could say anything")
    tools.add("digest", agent="summarise", every="1d", confirmed_by="owner", root=root, clock=clock)
    first = core.fire("digest", occurrence="a", root=root)
    second = core.fire("digest", occurrence="b", root=root)
    assert "result" not in first and first["session_id"] != second["session_id"]
    assert first["argv"][first["argv"].index("--session-id") + 1] == first["session_id"]
    assert "--session-id" not in core.get_job("digest", root=root)["task"]["argv"]  # per run, never stored


def test_a_retry_does_not_take_the_earlier_attempts_result(root, clock, fake_agent, tmp_path):
    from whenthen import tools

    # the stand-in answers on its first run only, then says whether its id was already on disk
    (tmp_path / "bin" / "claude").write_text(f"""#!{sys.executable}
import json, pathlib, sys
sid = sys.argv[sys.argv.index("--session-id") + 1]
on_disk = any(sid in p.read_text() for p in pathlib.Path({str(root)!r}).rglob("*.json"))
seen = pathlib.Path({str(tmp_path / "seen")!r})
if not seen.exists():
    seen.write_text("x")
    print(json.dumps({{"type": "result", "is_error": True, "subtype": "boom", "session_id": sid}}))
    sys.exit(1)
print("on disk" if on_disk else "missing")
""")
    tools.add("digest", agent="summarise", every="1d", retry=1, confirmed_by="owner", root=root, clock=clock)
    first = core.fire("digest", occurrence="a", root=root)
    assert first["status"] == "retrying" and first["result"]["session_id"] == first["session_id"]
    earlier = first["session_id"]
    second = core.fire("digest", occurrence="a", attempt=2, root=root)
    assert second["status"] == "ok" and "result" not in second  # not attempt 1's error
    assert second["last_line"] == "on disk"  # the id was written before the start
    assert second["session_id"] != earlier
    assert [a["session_id"] for a in second["attempts"]] == [earlier, second["session_id"]]


def test_an_agent_job_whose_command_cannot_be_rebuilt_does_not_run(root, clock, fake_agent):
    """A job stored before a tool was refused must not run its old, unrestricted command (#50)."""
    from whenthen import tools

    tools.add("old", agent="summarise", every="1d", confirmed_by="owner", root=root, clock=clock)
    job = core.get_job("old", root=root)
    argv = list(job["task"]["argv"])
    argv[argv.index("--allowedTools") + 1] = "default"  # what an early version stored, unchecked
    core.put_job({**job, "task": {**job["task"], "argv": argv}}, replace=True, root=root)
    record = core.fire("old", occurrence="a", root=root)
    assert record["status"] == "error" and "could not be rebuilt" in record["detail"]
    assert "result" not in record  # the agent never started
