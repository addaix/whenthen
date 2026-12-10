"""Measure how well an agent turns English into whenthen's "when" flags.

The cases are in ``data/phrasing_cases.json``: what the owner said, and the flags that
say it (``none``: nothing should be scheduled by time; `` ; `` joins two jobs). An answer
is right when it fires at the same instants as the expected flags, so another spelling
of the same schedule counts.

    python tests/phrasing_eval.py                  # the prompt to hand a fresh agent
    python tests/phrasing_eval.py answers.json     # score its {"1": "--in 10h", ...}

The agent is given the shipped skill and the sentences, never the expected flags.
"""

from __future__ import annotations

import argparse
import json
import shlex
import sys
from datetime import datetime
from pathlib import Path

from whenthen import triggers

CASES = Path(__file__).parent / "data" / "phrasing_cases.json"
SKILL = Path(__file__).parents[1] / "whenthen" / "data" / "skills" / "whenthen" / "SKILL.md"

#: How many coming occurrences two schedules must share to count as the same.
COMPARED_FIRES = 12

_FLAGS = ("at", "in", "every", "cron", "times", "weekdays", "days", "months", "tz",
          "on-event", "nth", "every-weeks", "every-days", "except", "anchor")  # fmt: skip
_KEYWORDS = {"in": "in_", "except": "except_days"}


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # an answer that does not parse is wrong, not fatal
        raise ValueError(message)


def schedule(answer: str, *, now: datetime, tz: str) -> frozenset:
    """What ``answer`` would do, as a set comparable between two spellings.

    >>> now = datetime.fromisoformat('2026-12-02T10:00:00+01:00')
    >>> a = schedule('--times 07:00 --weekdays mon-fri', now=now, tz='Europe/Paris')
    >>> a == schedule('--cron "0 7 * * 1-5"', now=now, tz='Europe/Paris')
    True
    """
    if answer.strip().lower() == "none":
        return frozenset()
    parser = _Parser(add_help=False, allow_abbrev=False)
    for flag in _FLAGS:
        parser.add_argument(f"--{flag}", dest=_KEYWORDS.get(flag, flag.replace("-", "_")))
    found = set()
    for job in answer.split(" ; "):
        given = vars(parser.parse_args(shlex.split(job)))
        given["tz"] = given["tz"] or tz
        trigger = triggers.build(now=now, **given)
        if trigger["kind"] == "event":  # the name is the caller's choice
            found.add("event")
        else:
            found.update(triggers.upcoming(trigger, after=now, count=COMPARED_FIRES))
    return frozenset(found)


def load() -> tuple[datetime, str, list[dict]]:
    """The reference instant, the zone and the cases."""
    doc = json.loads(CASES.read_text())
    return datetime.fromisoformat(doc["now"]), doc["tz"], doc["cases"]


def score(answers: dict) -> list[dict]:
    """The cases ``answers`` (id -> flags) got wrong; a missing answer is wrong."""
    now, tz, cases = load()
    wrong = []
    for case in cases:
        got = answers.get(str(case["id"]))
        try:
            ok = got is not None and schedule(got, now=now, tz=tz) == schedule(
                case["expect"], now=now, tz=tz
            )
        except ValueError:
            ok = False
        if not ok:
            wrong.append({**case, "got": got})
    return wrong


def prompt() -> str:
    """The brief for a fresh agent: the skill and the sentences, no expected flags."""
    now, tz, cases = load()
    said = "\n".join(f"{c['id']}. {c['said']}" for c in cases)
    return (
        f"Follow this skill:\n\n{SKILL.read_text()}\n\n"
        f"It is now {now:%A %d %B %Y, %H:%M} in {tz}, this machine's zone. For each "
        "request below, give only the flags that say WHEN, for `whenthen add` (two "
        "jobs: join them with ' ; '), or `none` when no job should be added for a time "
        'or an event. Run nothing. Answer with one JSON object, {"1": "--in 10h", ...}.'
        f"\n\n{said}\n"
    )


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(prompt())
    else:
        wrong = score(json.loads(Path(sys.argv[1]).read_text()))
        total = len(load()[2])
        print(json.dumps({"right": total - len(wrong), "of": total, "wrong": wrong}, indent=1))
