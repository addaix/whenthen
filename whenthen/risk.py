"""A risk floor: mark the commands that change things, so that no job is added unasked.

The skill tells an agent to show the person the exact command, and get a yes, before
scheduling anything that sends, publishes, spends, deploys or deletes. This is the part
of that rule code can enforce without the agent's goodwill: a deterministic classifier
over the command's argv. ``whenthen add`` refuses a marked job unless it is given
``--confirmed-by <who>``, and records who confirmed it and why it was marked. What is
recorded is what the caller said: it is a speed bump that makes the agent stop and ask,
not proof that a person did.

It is a **floor, not a verdict**: a command that is not marked is not thereby safe (a
program can do anything), and the skill's rule still applies. Marked always: a stored
script, a ``--call`` (it runs a Python function), an agent run, inline code (``bash -c``,
``python -c``, ``perl -e``), any shell given a file. A stronger reviewer (a model, say)
is *added* to the floor: ``add(reviewer=...)`` takes a function from a task to more
reasons, and cannot remove the built-in ones.

A person's own rules live in ``risk.json`` in the data root::

    {"deny": ["terraform", "gh issue"], "allow": ["rsync", "git push"]}

An entry is a program (``rsync``) or a program and the words that follow it
(``gh issue``). ``deny`` marks, ``allow`` unmarks what the built-in rules mark *for that
program*, and ``deny`` wins. A file that is there but is not valid is an error, never
silently no rules.

>>> classify({'argv': ['/usr/bin/rm', '-rf', 'x']})
['deletes files (rm)']
>>> classify({'argv': ['/usr/bin/env', '-u', 'HOME', 'git', '-C', 'x', 'push']})
['publishes or sends (git push)']
>>> classify({'argv': ['/usr/bin/python3', '-m', 'mypkg', 'sync']})
[]
"""

from __future__ import annotations

import json
import os
import re
import shlex
from collections.abc import Callable, Iterator, Mapping
from typing import Any

from . import guards
from .errors import WhenthenError
from .store import data_dir

#: The file in the data root that holds a person's own ``allow`` and ``deny`` rules.
RULES_FILE = "risk.json"


class RiskError(WhenthenError, ValueError):
    """The person's rules file cannot be read."""


#: Built-in rules: why a command is marked, and for each program the phrases that earn
#: it (words that follow the program; ``()`` means the program alone).
BUILTIN: dict[str, dict[str, tuple[str, ...]]] = {
    "runs commands elsewhere or as another user": {
        "ssh": (), "nc": (), "ncat": (), "telnet": (), "sudo": (), "doas": (), "su": (),
        "launchctl": (), "osascript": (),
    },
    "publishes or sends": {
        "twine": (), "sendmail": (), "mail": (), "mutt": (), "msmtp": (),
        "stripe": (), "vercel": (), "netlify": (), "flyctl": (), "fly": (),
        "git": ("push",),
        "npm": ("publish", "unpublish", "deprecate"),
        "pnpm": ("publish",), "yarn": ("publish",), "cargo": ("publish", "yank"),
        "uv": ("publish",), "hatch": ("publish",), "docker": ("push",),
        "gh": (
            "issue close", "issue comment", "issue create", "issue edit", "issue delete",
            "issue reopen", "pr merge", "pr create", "pr comment", "pr close", "pr edit",
            "pr review", "release create", "release delete", "release edit",
            "release upload", "repo create", "repo delete", "repo edit", "repo rename",
            "repo archive", "workflow run", "gist create", "gist delete", "secret",
            "variable", "label create", "label delete",
        ),
        "kubectl": ("apply", "delete", "replace", "patch", "scale", "rollout"),
        "terraform": ("apply", "destroy"), "tofu": ("apply", "destroy"),
        "aws": (), "gcloud": (), "az": (),
    },
    "deletes files": {
        "rm": (), "rmdir": (), "shred": (), "unlink": (), "dd": (), "mkfs": (),
        "truncate": (), "trash": (), "agent-trash": (),
        "git": ("clean",),
    },
}  # fmt: skip

#: Programs that run what they are given: marked when given a command line or a file.
SHELLS = ("sh", "bash", "zsh", "dash", "fish", "ksh", "csh", "tcsh")

#: Interpreters, with the flags that give them code inline.
INLINE: dict[str, tuple[str, ...]] = {
    "python": ("-c", "-"), "python3": ("-c", "-"), "pypy": ("-c", "-"),
    "perl": ("-e", "-E", "-"), "ruby": ("-e", "-"),
    "node": ("-e", "-p", "--eval", "--print", "-"), "deno": ("eval",),
    "bun": ("-e", "-p", "--eval", "--print"),
    "php": ("-r",), "lua": ("-e", "-"), "pwsh": ("-c", "-command", "-encodedcommand"),
    "nu": ("-c",), "osascript": ("-e",), "rscript": ("-e",),
}  # fmt: skip

#: Interpreters whose options are case-insensitive (the flags are compared in lower case).
_CASELESS = ("pwsh",)

#: Per interpreter, the option letters that take a value (attached, ``-dx=1``, or as the
#: next word): they end a bundle of letters, so what follows is a value, not more options.
_VALUE_LETTERS: dict[str, str] = {
    "python": "WXQm", "python3": "WXQm", "pypy": "WXQm", "perl": "IMmCxi",
    "ruby": "rIFCEKx", "node": "r", "php": "dcfz", "lua": "l",
}  # fmt: skip

#: Programs that run another program given after their own options: every part after
#: them is looked at as a possible start of the wrapped command.
WRAPPERS = (
    "env", "nice", "nohup", "timeout", "caffeinate", "command", "exec", "time", "xargs",
    "flock", "watch", "setsid", "stdbuf", "ionice", "sudo", "doas", "busybox", "uv",
    "uvx", "npx", "pipx", "arch", "chrt", "unbuffer", "script",
)  # fmt: skip

_WRITING_CURL = re.compile(
    r"^(-X.*|-[A-Za-z]*[dFT].*|--request(=.*)?|--data.*|--form.*|--upload-file(=.*)?"
    r"|--json(=.*)?|--post-data(=.*)?|--post-file(=.*)?|--method(=.*)?)$"
)
_HOST_PATH = re.compile(r"^[^/\s]+:|^[^/\s]*@")
_SHORT_C = re.compile(r"^-[A-Za-z]*c[A-Za-z]*$")


def _is_inline_flag(
    arg: str, flags: tuple[str, ...], *, value_letters: str = ""
) -> bool:
    """Is ``arg`` one of the inline-code ``flags``: alone, bundled (``-Sc``, ``-we``), with
    its code attached (``-cprint(1)``, ``-e1``, #88) or a long one given ``=`` (``--eval=x``)?

    >>> [_is_inline_flag(a, ("-c",)) for a in ("-c", "-Sc", "-cprint(1)", "-Bs", "--c")]
    [True, True, True, False, False]
    >>> _is_inline_flag("--eval=1", ("-e", "--eval")), _is_inline_flag("-pi.bak", ("-e",))
    (True, False)

    A letter that takes a value ends a bundle (``-dmemory_limit=-1`` is not ``-r``), and
    digits may sit among the letters (perl's ``-0777ne``):

    >>> _is_inline_flag("-dmemory_limit=-1", ("-r",), value_letters="d")
    False
    >>> _is_inline_flag("-0777ne", ("-e",)), _is_inline_flag("--print", ("--print",))
    (True, True)
    """
    if arg in flags:
        return True
    if any(f.startswith("--") and arg.startswith(f + "=") for f in flags):
        return True
    short = "".join(f[1] for f in flags if len(f) == 2 and f[0] == "-" and f[1] != "-")
    if not short:
        return False
    before = (
        "[A-Za-z0-9]" if not value_letters else f"[^\\W_{re.escape(value_letters)}]"
    )
    # option letters, then an inline flag's letter; whatever follows it is the code
    return bool(re.match(rf"-{before}*?[{re.escape(short)}]", arg))


_SCRIPT_FILE = re.compile(
    r"\.(py|pyw|rb|js|mjs|cjs|ts|pl|pm|php|lua|ps1|r|sh)$", re.IGNORECASE
)


def _inline_in(program: str, args: list[str]) -> str | None:
    """The argument that gives ``program`` code inline, looking only at its own options.

    A word that names a script file (``app.py``) ends the scan: what follows is the
    script's own arguments (``python3 app.py -config=x``). Any other word is looked past,
    since it may be the value of an option (``-W ignore``, ``--require x``): the floor
    errs towards marking.
    """
    base = re.sub(r"[\d.]+$", "", program)
    flags = INLINE.get(program) or INLINE.get(base, ())
    if not flags:
        return None
    letters = _VALUE_LETTERS.get(program) or _VALUE_LETTERS.get(base, "")
    caseless = program in _CASELESS or base in _CASELESS
    takes_value = (
        False  # the word before may take this one as its value (`-r ./x.js`, #93)
    )
    for arg in args:
        seen = arg.casefold() if caseless else arg
        if _is_inline_flag(seen, flags, value_letters=letters):
            return arg
        if arg == "-m" and base in ("python", "pypy"):
            return None  # a module runs: its arguments are its own
        if not arg.startswith("-") and _SCRIPT_FILE.search(arg) and not takes_value:
            return None
        takes_value = (arg.startswith("--") and arg != "--" and "=" not in arg) or bool(
            letters and re.fullmatch(rf"-[A-Za-z0-9]*[{re.escape(letters)}]", arg)
        )
    return None


def _program(argv: list[str]) -> str:
    return os.path.basename(argv[0]).casefold()


def _real_program(argv: list[str]) -> str:
    return os.path.basename(os.path.realpath(argv[0])).casefold()


def _words(argv: list[str]) -> list[str]:
    """The arguments that are not options, as far as the subcommand can be (the first six)."""
    return [a for a in argv[1:7] if not a.startswith("-")]


def _split(text: str) -> list[str]:
    """The words of ``text``; when it holds a quote nothing closes, at its spaces, without
    the quotes and backslashes."""
    try:
        return shlex.split(text)
    except ValueError:  # "it's done"
        return re.sub(r"""['"\\]""", "", text).split()


def _commands(argv: list[str]) -> Iterator[list[str]]:
    """The command, and each command it may be wrapping: every suffix after a wrapper.

    ``env -u HOME nice -n 5 rm x`` yields the whole line and then each part that
    could be where the wrapped program starts, so options with values need no table.
    ``env -S 'rm -rf x'`` is split into words; ``find ... -exec rm {} ;`` yields ``rm {}``.
    """
    yield argv
    program = _program(argv)
    if program in WRAPPERS:
        for i in range(1, len(argv)):
            yield ([*_split(argv[i]), *argv[i + 1 :]] if " " in argv[i] else argv[i:])
    if program == "find":
        for i, word in enumerate(argv):
            if word in ("-exec", "-execdir", "-ok", "-okdir"):
                end = next(
                    (
                        j
                        for j in range(i + 1, len(argv))
                        if argv[j] in (";", "+", r"\;")
                    ),
                    len(argv),
                )
                yield argv[i + 1 : end]


def _phrase_at_start(words: list[str], phrase: str) -> bool:
    parts = phrase.split()
    return any(
        words[i : i + len(parts)] == parts for i in range(min(3, len(words) + 1))
    )


def _matches(rule: str, argv: list[str]) -> bool:
    """Whether a person's rule (``rsync`` or ``gh issue``) names this command."""
    program, *words = rule.split()
    return _program(argv) == program.casefold() and (
        not words or _phrase_at_start(_words(argv), " ".join(words))
    )


def rules(root: str | os.PathLike[str] | None = None) -> dict[str, list[str]]:
    """The person's ``allow`` and ``deny`` lists; empty when there is no file, an error when it is not valid."""
    path = data_dir(root) / RULES_FILE
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {"allow": [], "deny": []}
    except OSError as e:
        raise RiskError(
            f"{path} cannot be read ({e.strerror or e}); fix or remove it"
        ) from e
    try:
        found = json.loads(text)
    except (ValueError, RecursionError) as e:
        raise RiskError(f"{path} is not valid JSON ({e}); fix or remove it") from e
    if not isinstance(found, dict) or not all(
        isinstance(found.get(k, []), list)
        and all(isinstance(r, str) and r.split() for r in found.get(k, []))
        for k in ("allow", "deny")
    ):
        raise RiskError(
            f'{path} must be {{"allow": ["program", "program word"], "deny": [...]}}: lists of non-empty text'
        )
    return {k: list(found.get(k, [])) for k in ("allow", "deny")}


def _builtin(argv: list[str]) -> list[str]:
    """Why this one command (not what it wraps) is marked."""
    program, found = _program(argv), []
    words = _words(argv)
    for reason, table in BUILTIN.items():
        for name in {program, _real_program(argv)}:
            phrases = table.get(name)
            if phrases is None:
                continue
            hit = next((p for p in phrases if _phrase_at_start(words, p)), None)
            if not phrases or hit:
                found.append(f"{reason} ({program}{' ' + hit if hit else ''})")
                break
    if program in ("rsync", "scp", "sftp") and any(
        _HOST_PATH.match(a) for a in argv[1:]
    ):
        found.append(f"copies to or from another machine ({program})")
    if program in SHELLS and any(
        _SHORT_C.match(a) or not a.startswith("-") for a in argv[1:]
    ):
        found.append(f"runs a shell command line or script ({program})")
    if inline := _inline_in(program, argv[1:]):
        found.append(f"runs inline code ({program} {inline})")
    if program in ("curl", "wget") and any(_WRITING_CURL.match(a) for a in argv[1:]):
        found.append(f"sends data ({program})")
    if program in ("http", "https", "xh") and any(
        w.upper() in ("POST", "PUT", "PATCH", "DELETE") for w in words
    ):
        found.append(f"sends data ({program})")
    if program == "find" and "-delete" in argv:
        found.append("deletes what it finds (find -delete)")
    if (
        program == "gh"
        and "api" in words
        and any(
            re.match(r"^(-X|--method|-f|-F|--field|--raw-field|--input)", a)
            for a in argv[1:]
        )
    ):
        found.append("sends data (gh api)")
    if "-m" in argv[1:] and program.startswith("python"):
        module = argv[argv.index("-m") + 1 : argv.index("-m") + 2]
        if module and module[0] in ("twine",):
            found.append(f"publishes or sends (python -m {module[0]})")
        if module and module[0] == "whenthen.github_issue":
            found.append("sends (opens and closes GitHub issues)")
        if (
            module
            and module[0] == "whenthen"
            and "call" in argv[argv.index("-m") + 2 : argv.index("-m") + 4]
        ):
            found.append("runs a Python function (--call), which can do anything")
    return found


def classify(
    task: Mapping[str, Any], *, rules_: Mapping[str, list[str]] | None = None
) -> list[str]:
    """Why this task needs a person's confirmation: a list of reasons, empty when it is unmarked.

    Marked: a command, or one it wraps (``env``, ``timeout``, ``sudo``, ``xargs``,
    ``find -exec``...), that deletes, publishes, sends, spends, runs code inline or runs
    elsewhere; a stored script; a ``--call``; an agent run. ``rules_`` is the person's
    ``allow``/``deny`` (see :func:`rules`).
    """
    given = rules_ or {}
    allow, deny = given.get("allow", []), given.get("deny", [])
    reasons = []
    for argv in _commands(list(task["argv"])):
        if not argv:
            continue
        reasons += [
            f"denied by your {RULES_FILE} ({r})" for r in deny if _matches(r, argv)
        ]
        if not any(_matches(r, argv) for r in allow):
            reasons += _builtin(argv)
    if task.get("script_sha256"):
        reasons.append("runs a stored script, which can do anything")
    if guards.is_agent(task):
        reasons.append("runs an agent")
    return list(dict.fromkeys(reasons))


def review(
    task: Mapping[str, Any],
    *,
    root: str | os.PathLike[str] | None = None,
    reviewer: Callable[[Mapping[str, Any]], list[str]] | None = None,
) -> list[str]:
    """The reasons for ``task``: the floor under the person's rules, plus ``reviewer``'s.

    ``reviewer`` (a function from the task to more reasons: the seam for a stronger,
    model-backed review) is added to the floor and cannot take any of it away.
    """
    reasons = classify(task, rules_=rules(root))
    if reviewer is not None:
        reasons += list(reviewer(task))
    return list(dict.fromkeys(reasons))
