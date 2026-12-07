"""A dead-man ping: the one thing that can report a clock that stopped.

Everything else whenthen says about a failure is said by the tick, so a tick that no
longer runs says nothing. The ping inverts that: after each tick, whenthen requests a
URL, and an outside monitor (any service that alerts when a request does not arrive in
time) notices the silence. Nothing about the jobs is sent: it is a plain ``GET`` with
no query and no body.

The URL is a secret of its own (a monitor's URL is usually its only credential), so it
is kept in the installation's settings file and shown only as ``scheme://host/…``.
The request has a short timeout and never breaks a tick; its outcome is remembered in
``ping.json`` in the data root and read by ``whenthen status``.

>>> masked('https://hc-ping.com/0a1b2c3d-secret')
'https://hc-ping.com/…'
"""

from __future__ import annotations

from typing import Any
import json
import os
from pathlib import Path
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import datetime
from urllib.parse import urlsplit

from . import alerts, core
from .store import data_dir, write_atomic

#: Seconds the request may take; a monitor that is slow must not slow the tick.
TIMEOUT_S = 5.0

#: How the request is made (a seam for tests): ``(url, timeout_s) -> None``, raising on failure.
Opener = Callable[[str, float], None]


def masked(url: str) -> str:
    """``scheme://host/…``: where the ping goes, without the part that is the credential."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.hostname}/…"


def check_url(url: str) -> str:
    """The URL when it is an http(s) address with a host; an error that says so otherwise."""
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise core.JobError(
            "the ping is an http or https address, such as https://hc-ping.com/<id>"
        )
    return url.strip()


def setting(root: str | os.PathLike[str] | None = None) -> str | None:
    """The ping URL, or ``None`` when there is none."""
    section = alerts.read_settings(root).get("ping")
    url = section.get("url") if isinstance(section, dict) else None
    return url if isinstance(url, str) and url else None


def last_path(root: str | os.PathLike[str] | None = None) -> Path:
    """Where the latest ping's outcome is kept: ``ping.json`` in the data directory of ``root``."""
    return data_dir(root) / "ping.json"


def last(root: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """The outcome of the latest ping: ``{"at", "ok", "error"}`` (empty when none was sent)."""
    try:
        found = json.loads(last_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _open(url: str, timeout_s: float) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": "whenthen-ping"})
    with urllib.request.urlopen(request, timeout=timeout_s) as response:  # noqa: S310 (http/https only, checked)
        response.read(1)


def request(
    url: str, *, now: datetime | None = None, opener: Opener | None = None
) -> dict[str, Any]:
    """Request ``url`` once; ``{"at", "ok", "error"}``, never raising (the error text hides the URL)."""
    at = core.iso(now or core.utcnow())
    try:
        (opener or _open)(url, TIMEOUT_S)
        return {"at": at, "ok": True, "error": None}
    except Exception as e:  # nothing about a monitor may break a run
        # the exception text can repeat the URL, which is the credential
        return {
            "at": at,
            "ok": False,
            "error": f"{type(e).__name__}: {str(e).replace(url, masked(url))}",
        }


def send(
    *,
    root: str | os.PathLike[str] | None = None,
    now: datetime | None = None,
    opener: Opener | None = None,
) -> dict[str, Any] | None:
    """Request the ping URL if one is set; remember and return the outcome (``None``: none is set)."""
    url = setting(root)
    if not url:
        return None
    outcome = request(url, now=now, opener=opener)
    write_atomic(last_path(root), json.dumps(outcome) + "\n")
    return outcome
