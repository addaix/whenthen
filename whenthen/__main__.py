"""The command line: ``python -m whenthen <verb>``, generated from :mod:`whenthen.tools`.

There is no hand-written parser. ``cw`` reads each function's signature from the one
list in ``tools`` and builds the commands; results are printed as JSON, because the
callers are agents. An expected failure (a bad time, an unknown job) is one line on
stderr and exit status 1, never a traceback.
"""

from __future__ import annotations

from typing import Any
import functools
import inspect
import sys

import cw

from .errors import WhenthenError
from .tools import _dispatch_funcs

#: Errors that mean "what was asked cannot be done", as opposed to a bug.
_EXPECTED = (WhenthenError,)

#: Keyword arguments that are seams for Python callers, not options for a command line.
_HIDDEN = ("root", "clock", "reviewer")

#: The one place a seam is also a command-line option: which clock `whenthen clock` means.
_SHOWN = {("clock", "clock")}

#: Options whose Python name cannot be their flag.
_FLAGS = {"in_": ["--in"], "from_": ["--from"]}


#: How a list option is read from the command line.
_REPEATABLE = {"action": "extend", "nargs": "+", "default": None}


def _plain_errors(func):
    """Turn an expected failure into the one-line error the command line prints."""

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except _EXPECTED as e:
            raise cw.CommandError(str(e)) from e

    return wrapper


def _config(funcs) -> dict[str, Any]:
    """Per command: hide the seam arguments, and name the flags Python could not."""
    config = {}
    for func in funcs:
        entry = {}
        for name, parameter in inspect.signature(func).parameters.items():
            if (
                name in _HIDDEN
                and parameter.kind is parameter.KEYWORD_ONLY
                and (name, func.__name__) not in _SHOWN
            ):
                entry[name] = cw.HIDE
            elif name in _FLAGS:
                entry[name] = {"flags": _FLAGS[name]}
            elif str(parameter.annotation).startswith("list["):
                # `--env A=1 --env B=2` and `--env A=1 B=2` both give two values: a
                # repeated flag adds to the list instead of replacing it.
                entry[name] = dict(_REPEATABLE)
        if entry:
            config[cw.command_name(func)] = entry
    return config


def _egress(result, **streams) -> int:
    """Print the result as JSON; exit as the result asks (``exit_status``), else as ``cw`` says."""
    code = cw.json_egress(result, **streams)
    return getattr(result, "exit_status", 0) or code or 0


def main(argv: list[str] | None = None) -> int:
    """Run the command line and return its exit status."""
    return cw.dispatch(
        [_plain_errors(f) for f in _dispatch_funcs],
        argv,
        prog="whenthen",
        convention=cw.MODERN,
        egress=_egress,
        config=_config(_dispatch_funcs),
    )


if __name__ == "__main__":
    sys.exit(main())
