"""Checks: asking a job's condition, and remembering what it answered.

A job with ``--when "<command>"`` runs when that command's answer turns from no to yes.
The tick only starts ``whenthen check <job>`` in a process of its own (:func:`look`), so
a check that hangs holds up no other job. The look writes the answer in the job's state,
and the next tick finds the change there, as it finds a time that has come
(:func:`whenthen.triggers.due`).

The exit status is the answer, as for ``test``, ``grep -q`` and ``git diff --quiet``: 0
is yes, 1 is no. Anything else (another status, a program that cannot start, the time
limit) is *unknown*, which is neither: the last answer stands, nothing is run, and
``whenthen status`` says so when it goes on.

>>> answer_of("ok", 0), answer_of("failed", 1), answer_of("failed", 2), answer_of("timeout", None)
(True, False, None, None)
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Mapping
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from . import core, triggers
from .store import file_lock, lock_path

#: Looks in a row without an answer before ``status`` calls it a problem.
UNKNOWN_IN_A_ROW = 3

#: How much of a check's output is kept while it runs (only its end is ever shown).
MAX_OUTPUT_BYTES = 1_000_000

#: Seconds past its time limit after which a look that never reported is called lost.
LOST_LOOK_S = 120


def answer_of(status: str, code: int | None) -> bool | None:
    """Yes, no, or unknown (``None``), from how the check's command ended."""
    if status == "ok":
        return True
    return False if status == "failed" and code == 1 else None


def ask(job: Mapping[str, Any]) -> tuple[bool | None, str]:
    """Run the job's check once; its answer, and for an unknown one, why."""
    trigger = job["trigger"]
    triggers.check_settings(trigger)
    task = trigger["check"]
    with tempfile.TemporaryDirectory(prefix="whenthen-check-") as folder:
        log = Path(folder) / "log"
        try:
            env = core.task_environment(task, name=job["name"], occurrence="")
            with core._stoppable():
                status, code, detail = core.run_command(
                    task, env, log, trigger["timeout_s"],
                    max_log_bytes=MAX_OUTPUT_BYTES, leave_nothing=True,
                )  # fmt: skip
        except (OSError, ValueError) as e:  # its environment file is gone or unreadable
            return None, f"{type(e).__name__}: {e}"
        answer = answer_of(status, code)
        if answer is not None:
            return answer, ""
        said = core.tail(log)
        return None, ": ".join(p for p in (detail or f"exit status {code}", said) if p)


def look(
    name: str,
    *,
    root: str | os.PathLike[str] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Ask job ``name``'s check once and remember the answer; one look at a time.

    The answer is dropped when the job was changed, paused or removed while the check
    ran: it is not the answer to what the job asks now.
    """
    job = core.get_job(name, root=root)
    if not triggers.is_polled(job["trigger"]):
        raise core.JobError(
            f"{name!r} has no check: only a job added with --when has one"
        )
    if problem := core.stopped_by_state(
        job, root=root
    ):  # as the tick: it would not run
        raise core.StateFileError(f"{name!r}: its state file is damaged: {problem}")
    out: dict[str, Any] = {"job": name, "answer": "unknown", "recorded": False}
    with file_lock(lock_path(root, f"check.{name}")) as mine:
        if not mine:
            return {**out, "detail": "another look at it is going on"}
        answer, detail = ask(job)
        out["answer"] = triggers.ANSWERS[answer]
        if detail:
            out["detail"] = detail
        with core.job_state_lock(name, root=root):
            current = core.jobs_store(root).get(name)
            if (
                not isinstance(current, dict)
                or current.get("paused")
                or current.get("trigger") != job["trigger"]
                or current.get("created_at") != job["created_at"]
            ):
                why = "the job was changed, paused or removed: not recorded"
                return {**out, "detail": "; ".join(filter(None, (detail, why)))}
            core._refuse_lost_count(name, root=root)  # it was fine before the check ran
            states = core.state_store(root)
            state = core._state_of(states, name)
            seen = triggers.seen_after(
                state, answer, now=now or core.utcnow(), detail=detail
            )
            reported = {k: v for k, v in state.items() if k != "asking_since"}
            states[name] = {**reported, "seen": seen}
    changed = seen.get("became_true") != triggers.seen_of(state).get("became_true")
    return {**out, "recorded": True, "became_true": changed}


def summary(
    job: Mapping[str, Any], *, root: str | os.PathLike[str] | None = None
) -> dict[str, Any]:
    """What a person asks about a check: the command, its last answer and when, the last change."""
    triggers.check_settings(job["trigger"])
    seen = triggers.seen_of(core._state_of(core.state_store(root), job["name"]))
    unknown = seen.get("unknown")
    return {
        "command": core.describe_task(job["trigger"]["check"]),
        "answer": triggers.ANSWERS[seen.get("answer")]
        if seen.get("at")
        else "not asked yet",
        "asked_at": seen.get("at"),
        "became_true": seen.get("became_true"),
        **({"no_answer": unknown} if unknown else {}),
    }


def problem(
    job: Mapping[str, Any],
    *,
    now: datetime,
    root: str | os.PathLike[str] | None = None,
) -> str | None:
    """What is wrong with the job's check, for ``status``; ``None`` when it answers."""
    state = core._state_of(core.state_store(root), job["name"])
    seen, name = triggers.seen_of(state), job["name"]
    unknown = seen.get("unknown") or {}
    if unknown.get("times", 0) >= UNKNOWN_IN_A_ROW:
        return (
            f"{name}: its check gave no answer {unknown['times']} times in a row, since "
            f"{unknown.get('since')} ({unknown.get('detail')}), so the job will not run: "
            f"`whenthen check {name}` asks it now"
        )
    since = triggers.read_instant(state.get("asking_since"))
    limit = timedelta(seconds=job["trigger"]["timeout_s"] + LOST_LOOK_S)
    if since and now - since > limit:
        return (
            f"{name}: its check has been started since {core.iso(since)} and never reported, so the "
            f"job will not run: read the end of the clock log, then `whenthen check {name}`"
        )
    return None
