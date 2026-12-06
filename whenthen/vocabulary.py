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

Parameters are strings unless the intent declares them: ``"params": {"days":
{"type": "int", "default": 7}}`` (types ``str``, ``int``, ``float``, ``bool``) makes a
wrong value an error when the job is added, not at 3 a.m., and a default makes a
required parameter optional.

Any package can contribute an intent without whenthen importing it: it hands a
JSON document to ``whenthen intent-add --from <file>``. Nothing is discovered by
import, so a tool in another language, or in another environment, can contribute.
A package can also *offer* its entries: it names a JSON file (a document, or a list of
them) in the entry-point group ``whenthen.intents``, as a path inside its
distribution, written as the entry-point syntax ``package.folder:file.json``::

    [project.entry-points."whenthen.intents"]
    correspond = "correspond.data:intents.json"

``whenthen intents --discover`` lists what the installed packages offer and whether
each entry is new, the same as the stored one, or differs; the file is read, never the
package imported. An entry joins the vocabulary only when a person adds it
(``whenthen intent-add --discovered KEY``).
"""

from __future__ import annotations

import importlib.util
import json
import reprlib
import os
import re
import sys
from collections.abc import Callable, Mapping, MutableMapping
from importlib import metadata
from pathlib import Path
from typing import Any

from .errors import WhenthenError
from .store import JsonFiles, check_name, data_dir

#: The entry-point group in which a package offers a JSON file of intents.
ENTRY_POINT_GROUP = "whenthen.intents"


def _float(text: str) -> float:
    value = float(text)
    if value != value or value in (float("inf"), float("-inf")):
        raise ValueError(f"not a finite number: {text!r}")
    return value


def _bool(text: str) -> bool:
    lowered = text.strip().lower()
    if lowered in ("true", "yes", "on", "1"):
        return True
    if lowered in ("false", "no", "off", "0"):
        return False
    raise ValueError(f"not true or false: {text!r}")


#: The types a parameter may declare, each the function that reads its text.
PARAM_TYPES: dict[str, Callable[[str], Any]] = {
    "str": str,
    "int": int,
    "float": _float,
    "bool": _bool,
}

_FIELD = re.compile(r"\{([a-z_][a-z0-9_]*)(\?)?\}")


class IntentError(WhenthenError, ValueError):
    """An intent could not be read, stored or expanded."""


def intents_store(
    root: str | os.PathLike[str] | None = None,
) -> MutableMapping[str, Any]:
    """Intents by key."""
    return JsonFiles(data_dir(root) / "intents")


def parameters(
    argv: list[str], declared: Mapping[str, Mapping[str, Any]] | None = None
) -> dict[str, bool]:
    """The parameters an argv template takes, each with whether it is required.

    >>> parameters(['{python}', '-m', 'correspond', 'sync', '{source?}'])
    {'source': False}
    """
    found: dict[str, bool] = {}
    for element in argv:
        for name, optional in _FIELD.findall(element):
            if name != "python":
                found[name] = found.get(name, False) or not optional
    for name, spec in (declared or {}).items():
        if name in found and "default" in spec:
            found[name] = False  # a default makes it optional
    return found


def make_intent(
    key: str,
    *,
    argv: list[str],
    phrases: list[str] | None = None,
    description: str = "",
    cwd: str | None = None,
    contributed_by: str | None = None,
    params: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """A checked intent record. ``params`` declares types and defaults (see the module's docstring)."""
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
    record = {
        "key": key,
        "phrases": [p.strip() for p in (phrases or []) if p.strip()],
        "argv": list(argv),
        "description": description.strip(),
        "cwd": cwd,
        "contributed_by": contributed_by,
    }
    if params:
        record["params"] = _check_declared(key, argv, params)
    return record


def _check_declared(
    key: str, argv: list[str], declared: Mapping[str, Any]
) -> dict[str, Any]:
    """The declared parameters, checked: named in the template, a known type, a default of that type."""
    takes = parameters(list(argv))
    checked = {}
    for name, spec in declared.items():
        if name not in takes:
            raise IntentError(
                f"the intent {key!r} declares {name!r}, which its command does not take"
            )
        if not isinstance(spec, Mapping) or set(spec) - {"type", "default"}:
            raise IntentError(
                f"the declaration of {name!r} is {{'type': ..., 'default': ...}}; got {spec!r}"
            )
        kind = spec.get("type", "str")
        if kind not in PARAM_TYPES:
            raise IntentError(
                f"{name!r} has the type {kind!r}; the types are {', '.join(PARAM_TYPES)}"
            )
        entry: dict[str, Any] = {"type": kind}
        if "default" in spec:
            _convert(key, name, kind, str(spec["default"]))
            entry["default"] = spec["default"]
        checked[name] = entry
    return checked


def _convert(key: str, name: str, kind: str, text: str) -> Any:
    try:
        return PARAM_TYPES[kind](text)
    except ValueError:
        raise IntentError(
            f"the intent {key!r} takes {name} as {kind}; got {reprlib.repr(text)}"
        ) from None


def _canonical(kind: str, value: Any) -> str:
    """The one spelling of a converted value that goes into argv (``7``, ``1000``, ``true``): whatever was typed."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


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
    declared = intent.get("params") or {}
    known = parameters(intent["argv"], declared)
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

    def kind_of(name: str) -> str:
        return declared.get(name, {}).get("type", "str")

    # a wrong value is refused here, not when the job runs; what is stored is the converted one
    values = {
        **{
            n: _canonical(
                kind_of(n), _convert(intent["key"], n, kind_of(n), str(d["default"]))
            )
            for n, d in declared.items()
            if "default" in d
            and n not in given  # a default is read only when it is used
        },
        **{
            k: _canonical(kind_of(k), _convert(intent["key"], k, kind_of(k), str(v)))
            for k, v in given.items()
        },
        "python": sys.executable,
    }
    argv = []
    for element in intent["argv"]:
        whole = _FIELD.fullmatch(element)
        if whole and whole[2] and whole[1] not in values:
            continue
        argv.append(_FIELD.sub(lambda m: values[m[1]], element))
    return argv


def get_intent(
    key: str, *, root: str | os.PathLike[str] | None = None
) -> dict[str, Any]:
    """The intent stored under ``key``; an error naming the keys that exist otherwise."""
    store = intents_store(root)
    try:
        return store[key]
    except KeyError:
        known = ", ".join(store) or "none yet"
        raise IntentError(
            f"no intent with the key {key!r} (intents: {known})"
        ) from None


def _offered_file(point: Any) -> Path:
    """The file an entry point ``package.folder:file.json`` names, whether the package is installed or editable.

    Looks beside the distribution first, then where the top package's folder is (found without importing it),
    which is where an editable install keeps it.
    """
    relative = Path(*point.module.split(".")) / (point.attr or "intents.json")
    path = relative
    if point.dist is not None:
        path = point.dist.locate_file(relative)
        if path.is_file():
            return path
    top = importlib.util.find_spec(point.module.split(".")[0])
    for folder in (top.submodule_search_locations or []) if top else []:
        found = Path(folder).joinpath(
            *point.module.split(".")[1:], point.attr or "intents.json"
        )
        if found.is_file():
            return found
    return (
        path  # not found either way: the read fails with the path that was tried first
    )


def discover(
    *, root: str | os.PathLike[str] | None = None, group: str = ENTRY_POINT_GROUP
) -> list[dict[str, Any]]:
    """What installed packages offer: each entry, with whether it is new, the same, or differs.

    Reads the JSON file each entry point names (``package.folder:file.json``, inside the distribution) and
    imports nothing. A file that cannot be read is reported as an ``error`` row, not
    raised, so one broken package does not hide the others. Nothing is stored.
    """
    stored = intents_store(root)
    rows = []
    for point in metadata.entry_points(group=group):
        dist = point.dist.name if point.dist else point.name
        try:
            path = _offered_file(point)
            text = path.read_text(encoding="utf-8")
            documents = json.loads(text)
            documents = documents if isinstance(documents, list) else [documents]
            for document in documents:
                record = make_intent(
                    document.get("key", ""),
                    argv=document.get("argv") or [],
                    phrases=document.get("phrases"),
                    description=document.get("description", ""),
                    cwd=document.get("cwd"),
                    contributed_by=dist,
                    params=document.get("params"),
                )
                have = stored.get(record["key"])
                state = (
                    "new" if have is None else "same" if have == record else "differs"
                )
                rows.append(
                    {
                        "key": record["key"],
                        "state": state,
                        "from": dist,
                        "record": record,
                    }
                )
        except (OSError, ValueError, AttributeError, WhenthenError) as e:
            rows.append({"key": None, "state": "error", "from": dist, "error": str(e)})
    return rows
