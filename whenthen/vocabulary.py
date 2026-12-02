"""The vocabulary: names for tasks that come back, each one a command template.

"Update correspondences" should not be re-derived into a command every time someone
says it. An intent records the mapping once: a key, the phrases people use for it,
and an argv template. The model matches what was said to a key; this module turns
the key and its parameters into the exact command.

An intent is a JSON document in the ``intents`` store::

    {"key": "update-correspondences",
     "phrases": ["update correspondences", "sync my channels"],
     "argv": ["{python}", "-m", "correspond", "sync", "{source?}"],
     "description": "Update the local copies of the subscribed sources.",
     "contributed_by": "correspond"}

Template rules, deliberately few: an argv element may contain ``{name}``, filled
from the parameters given; an element that is exactly ``{name?}`` is dropped when
that parameter is absent; ``{python}`` is the interpreter running whenthen. A missing
required parameter is an error that names it.

Any package can contribute an intent without whenthen importing it: it hands a
JSON document to ``whenthen intent-add --from <file>``. Nothing is discovered by
import, so a tool in another language, or in another environment, can contribute.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Mapping, MutableMapping
from typing import Any

from .errors import WhenthenError
from .store import JsonFiles, check_name, data_dir

_FIELD = re.compile(r"\{([a-z_][a-z0-9_]*)(\?)?\}")


class IntentError(WhenthenError, ValueError):
    """An intent could not be read, stored or expanded."""


def intents_store(root: str | os.PathLike | None = None) -> MutableMapping:
    """Intents by key."""
    return JsonFiles(data_dir(root) / "intents")


def parameters(argv: list[str]) -> dict[str, bool]:
    """The parameters an argv template takes, each with whether it is required.

    >>> parameters(['{python}', '-m', 'correspond', 'sync', '{source?}'])
    {'source': False}
    """
    found: dict[str, bool] = {}
    for element in argv:
        for name, optional in _FIELD.findall(element):
            if name != "python":
                found[name] = found.get(name, False) or not optional
    return found


def make_intent(
    key: str,
    *,
    argv: list[str],
    phrases: list[str] | None = None,
    description: str = "",
    cwd: str | None = None,
    contributed_by: str | None = None,
) -> dict:
    """A checked intent record."""
    check_name(key, what="intent key")
    if (
        not isinstance(argv, (list, tuple))
        or not argv
        or not all(isinstance(a, str) and a for a in argv)
    ):
        raise IntentError(
            "an intent needs a non-empty argv: a list of non-empty strings"
        )
    if phrases is not None and (
        not isinstance(phrases, (list, tuple))
        or not all(isinstance(p, str) for p in phrases)
    ):
        raise IntentError("an intent's phrases are a list of strings")
    if [name for name, _ in _FIELD.findall(argv[0]) if name != "python"]:
        raise IntentError(
            f"the program of an intent cannot be a parameter (got {argv[0]!r}): a parameter value must not choose what runs"
        )
    for element in argv:
        for name, optional in _FIELD.findall(element):
            if optional and element != f"{{{name}?}}":
                raise IntentError(
                    f"the optional parameter {{{name}?}} must be a whole argv element, not part of {element!r}"
                )
    return {
        "key": key,
        "phrases": [p.strip() for p in (phrases or []) if p.strip()],
        "argv": list(argv),
        "description": description.strip(),
        "cwd": cwd,
        "contributed_by": contributed_by,
    }


def expand(
    intent: Mapping[str, Any], params: Mapping[str, str] | None = None
) -> list[str]:
    """The exact argv for ``intent`` with ``params`` filled in.

    >>> it = make_intent('sync', argv=['{python}', '-m', 'correspond', 'sync', '{source?}'])
    >>> expand(it, {'source': 'github:o/r'})[1:]
    ['-m', 'correspond', 'sync', 'github:o/r']
    >>> expand(it)[1:]
    ['-m', 'correspond', 'sync']
    """
    given = dict(params or {})
    known = parameters(intent["argv"])
    unknown = sorted(set(given) - set(known))
    if unknown:
        takes = ", ".join(sorted(known)) or "no parameters"
        raise IntentError(
            f"the intent {intent['key']!r} takes {takes}; it does not take {', '.join(unknown)}"
        )
    missing = sorted(
        name for name, required in known.items() if required and name not in given
    )
    if missing:
        raise IntentError(f"the intent {intent['key']!r} needs: {', '.join(missing)}")
    values = {**given, "python": sys.executable}
    argv = []
    for element in intent["argv"]:
        whole = _FIELD.fullmatch(element)
        if whole and whole[2] and whole[1] not in values:
            continue
        argv.append(_FIELD.sub(lambda m: values[m[1]], element))
    return argv


def get_intent(key: str, *, root: str | os.PathLike | None = None) -> dict:
    """The intent stored under ``key``; an error naming the keys that exist otherwise."""
    store = intents_store(root)
    try:
        return store[key]
    except KeyError:
        known = ", ".join(store) or "none yet"
        raise IntentError(
            f"no intent with the key {key!r} (intents: {known})"
        ) from None
