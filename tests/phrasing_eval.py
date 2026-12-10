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
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from whenthen import triggers

CASES = Path(__file__).parent / "data" / "phrasing_cases.json"
SKILL = Path(__file__).parents[1] / "whenthen" / "data" / "skills" / "whenthen" / "SKILL.md"

#: Two schedules are the same when they fire at the same instants this far ahead
#: (more than a year, so a month, a season or a holiday cannot hide beyond it).
HORIZON = timedelta(days=400)

_FLAGS = ("at", "in", "every", "cron", "times", "weekdays", "days", "months", "tz",
          "on-event", "nth", "every-weeks", "every-days", "except-days", "anchor")  # fmt: skip
_KEYWORDS = {"in": "in_"}
_ALIASES = {"except-days": ("--except",)}  # `add` takes the short spelling too


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # an answer that does not parse is wrong, not fatal
        raise ValueError(message)


def schedule(answer: str, *, now: datetime, tz: str) -> Counter:
    """What ``answer`` would do: how often it runs at each instant (``event``: by event).

    >>> now = datetime.fromisoformat('2026-12-02T10:00:00+01:00')
    >>> a = schedule('--times 07:00 --weekdays mon-fri', now=now, tz='Europe/Paris')
    >>> a == schedule('--cron "0 7 * * 1-5"', now=now, tz='Europe/Paris')
    True
    """
    if answer.strip().lower() == "none":
        return Counter()
    parser = _Parser(add_help=False, allow_abbrev=False)
    for flag in _FLAGS:
        parser.add_argument(
            f"--{flag}",
            *_ALIASES.get(flag, ()),
            dest=_KEYWORDS.get(flag, flag.replace("-", "_")),
        )
    found: Counter = Counter()
    for job in answer.split(" ; "):
        given = vars(parser.parse_args(shlex.split(job)))
        given["tz"] = given["tz"] or tz
        trigger = triggers.build(now=now, **given)
        if trigger["kind"] == "event":  # the name is the caller's choice
            found["event"] += 1
            continue
        when = triggers.next_fire(trigger, now)
        while when is not None and when <= now + HORIZON:
            found[when] += 1
            when = triggers.next_fire(trigger, when)
    return found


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
            ok = isinstance(got, str) and schedule(got, now=now, tz=tz) == schedule(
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
