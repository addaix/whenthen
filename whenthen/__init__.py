"""whenthen: when a condition holds, then run a task.

One light interface for scheduling commands, made to be driven by AI agents:

- a **job** is ``(trigger, task, policy)``, stored as a small JSON record;
- a **clock** (one line in the user's crontab) calls ``whenthen tick`` each minute;
- the tick derives what is due from the records, and ``fire`` runs it, once.

So a one-off ("in 10 hours"), an interval ("every 90 minutes") and a calendar rule
("07:00 on weekdays") all work the same way, and a machine that slept catches up
when it wakes.

>>> from whenthen import triggers
>>> from datetime import datetime, timezone
>>> now = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
>>> triggers.describe(triggers.build(now=now, times='07:00', weekdays='mon-fri', tz='UTC'))
'at 07:00 on mon, tue, wed, thu, fri (UTC)'

The verbs live in :mod:`whenthen.tools` (``add``, ``ls``, ``status``, ``run``, ...)
and on the command line as ``python -m whenthen <verb>``.
"""

from .core import JobError, fire, make_job, put_job, tick
from .tools import (
    add,
    intent_add,
    ls,
    pause,
    resume,
    rm,
    run,
    runs,
    script_put,
    show,
    status,
)
from .triggers import TriggerError

__all__ = [
    "JobError",
    "TriggerError",
    "add",
    "fire",
    "intent_add",
    "ls",
    "make_job",
    "pause",
    "put_job",
    "resume",
    "rm",
    "run",
    "runs",
    "script_put",
    "show",
    "status",
    "tick",
]
