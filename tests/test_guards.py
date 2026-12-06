"""The subscription-only guard: no run starts while an API-key route is reachable."""

import json
import stat
import sys
from datetime import datetime, timezone

import pytest

from whenthen import core, guards, triggers

NOW = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
SUBSCRIBED = {"authMethod": "claude.ai", "subscriptionType": "max"}


@pytest.mark.parametrize("name", [*guards.ROUTE_VARS, "OPENAI_API_KEY", "FOO_API_KEY"])
def test_a_route_variable_is_refused(name):
    assert guards.check_env({"HOME": "/h", name: "x"}) == [f"{name} is set"]


def test_an_empty_or_ordinary_variable_is_not_a_route():
    assert guards.check_env({"HOME": "/h", "ANTHROPIC_API_KEY": "", "FOO": "1"}) == []


def test_the_worker_env_is_an_allowlist():
    env = {"HOME": "/h", "PATH": "/b", "NEW_KEY_VARIABLE": "x", "WHENTHEN_JOB": "j"}
    assert guards.worker_env(env) == {"HOME": "/h", "PATH": "/b", "WHENTHEN_JOB": "j"}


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
        seen.update(env=dict(env), program=kw.get("program"))
        return SUBSCRIBED

    monkeypatch.setattr(guards, "claude_status", status)
    agent_job(root, program, env={"SOME_NEW_VARIABLE": "1"})
    record = core.fire("agent", root=root)
    assert record["status"] == "ok", record
    assert "SOME_NEW_VARIABLE" not in json.loads(mark.read_text())
    assert "SOME_NEW_VARIABLE" not in seen["env"] and seen["program"] == str(program)


def test_the_guard_is_off_for_other_programs_and_when_asked(
    root, tmp_path, home, monkeypatch
):
    monkeypatch.setattr(guards, "claude_status", lambda *a, **k: pytest.fail("asked"))
    task = core.command_task([sys.executable, "-c", "pass"], env={"FOO_API_KEY": "x"})
    other = core.make_job(
        "o", trigger=triggers.build(now=NOW, every="1h"), task=task, now=NOW
    )
    core.put_job(other, root=root)
    assert core.fire("o", root=root)["status"] == "ok"
    program, _ = fake_claude(tmp_path)
    agent_job(root, program, env={"FOO_API_KEY": "x"}, subscription_only=False)
    assert core.fire("agent", root=root)["status"] == "ok"


def test_a_job_can_ask_for_the_guard_on_any_program(root, home, monkeypatch):
    monkeypatch.setattr(guards, "claude_status", lambda *a, **k: SUBSCRIBED)
    task = core.command_task([sys.executable, "-c", "pass"], env={"FOO_API_KEY": "x"})
    made = core.make_job(
        "s", trigger=triggers.build(now=NOW, every="1h"), task=task, now=NOW,
        subscription_only=True,
    )  # fmt: skip
    core.put_job(made, root=root)
    assert "FOO_API_KEY" in core.fire("s", root=root)["detail"]


def test_the_option_reads_the_text_a_command_line_gives():
    from whenthen import tools

    assert [tools._truth(v, what="x") for v in (None, True, "false", "No", "1")] == [
        None, True, False, False, True,
    ]  # fmt: skip
    with pytest.raises(core.JobError):
        tools._truth("maybe", what="x")
