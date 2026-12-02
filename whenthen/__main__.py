"""The command line: ``python -m whenthen <verb>``, generated from :mod:`whenthen.tools`.

There is no hand-written parser. ``cw`` reads each function's signature from the one
list in ``tools`` and builds the commands; results are printed as JSON, because the
callers are agents. An expected failure (a bad time, an unknown job) is one line on
stderr and exit status 1, never a traceback.
"""

from __future__ import annotations

import functools
import inspect
import sys

import cw

from .clock import ClockError
from .tools import _dispatch_funcs

#: Errors that mean "what was asked cannot be done", as opposed to a bug.
_EXPECTED = (ValueError, ClockError)

#: Keyword arguments that are seams for Python callers, not options for a command line.
_HIDDEN = ("root", "clock")

#: Options whose Python name cannot be their flag.
_FLAGS = {"in_": ["--in"], "from_": ["--from"]}


def _plain_errors(func):
    """Turn an expected failure into the one-line error the command line prints."""

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except _EXPECTED as e:
            raise cw.CommandError(str(e)) from e

    return wrapper


def _config(funcs) -> dict:
    """Per command: hide the seam arguments, and name the flags Python could not."""
    config = {}
    for func in funcs:
        entry = {}
        for name, parameter in inspect.signature(func).parameters.items():
            if name in _HIDDEN and parameter.kind is parameter.KEYWORD_ONLY:
                entry[name] = cw.HIDE
            elif name in _FLAGS:
                entry[name] = {"flags": _FLAGS[name]}
        if entry:
            config[cw.command_name(func)] = entry
    return config


def main(argv: list[str] | None = None) -> int:
    """Run the command line and return its exit status."""
    return cw.dispatch(
        [_plain_errors(f) for f in _dispatch_funcs],
        argv,
        prog="whenthen",
        convention=cw.MODERN,
        egress=cw.json_egress,
        config=_config(_dispatch_funcs),
    )


if __name__ == "__main__":
    sys.exit(main())
