"""The dead-man ping: set, sent after each tick, never leaking its URL, never breaking a tick."""

import json

import pytest

from whenthen import core, ping, tools

URL = "https://monitor.example/ping/secret-token-123"


@pytest.fixture
def sent(monkeypatch):
    calls = []
    monkeypatch.setattr(ping, "_open", lambda url, timeout: calls.append((url, timeout)))
    return calls


def test_set_show_and_remove_without_showing_the_credential(root):
    assert tools.ping(root=root) == {"set": False, "url": None, "last": None}
    shown = tools.ping(url=URL, root=root)
    assert shown["set"] and shown["url"] == "https://monitor.example/…"
    assert "secret-token" not in json.dumps(shown)
    assert tools.ping(off=True, root=root)["set"] is False
    with pytest.raises(core.JobError, match="http or https"):
        tools.ping(url="ftp://x/y", root=root)
    with pytest.raises(core.JobError, match="nothing else"):
        tools.ping(off=True, test=True, root=root)


def test_the_tick_requests_the_url_after_it_ran(root, sent):
    tools.tick(root=root)
    assert sent == []  # nothing set, nothing sent
    tools.ping(url=URL, root=root)
    result = tools.tick(root=root)
    assert sent == [(URL, ping.TIMEOUT_S)] and result["ping"]["ok"]
    assert "secret-token" not in json.dumps(result)
    assert ping.last(root)["ok"]


def test_a_failing_monitor_is_remembered_and_never_breaks_the_tick(root, monkeypatch, clock):
    def refuse(url, timeout):
        raise OSError(f"could not reach {url}")

    monkeypatch.setattr(ping, "_open", refuse)
    tools.ping(url=URL, root=root)
    result = tools.tick(root=root)
    assert result["ping"]["ok"] is False and "secret-token" not in json.dumps(result)
    report = tools.status(root=root, clock=clock)
    assert any("dead-man ping failed" in p for p in report["problems"])
    assert "secret-token" not in json.dumps(report)
    assert report["ping"] == "https://monitor.example/…"


def test_the_test_option_sends_one_request_now(root, sent):
    with pytest.raises(core.JobError, match="no ping is set"):
        tools.ping(test=True, root=root)
    out = tools.ping(url=URL, test=True, root=root)
    assert out["tested"]["ok"] and len(sent) == 1


def test_a_scheduled_run_cannot_change_the_ping(root, monkeypatch):
    monkeypatch.setenv(core.FIRE_ENV, "1")
    with pytest.raises(core.JobError):
        tools.ping(url=URL, root=root)
