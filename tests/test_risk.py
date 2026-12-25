"""The risk floor: what is marked, and what it is not."""

import json
import sys

import pytest

from whenthen import risk

NONE = {"allow": [], "deny": []}


def marked(*argv, **kw):
    return bool(risk.classify({"argv": list(argv), **kw}, rules_=NONE))


@pytest.mark.parametrize(
    "argv",
    [
        ["rm", "-rf", "x"], ["/bin/RM", "x"], ["/usr/bin/ssh", "host", "ls"],
        ["rsync", "-a", "a", "h:b"], ["scp", "a", "me@h:b"], ["git", "push"],
        ["git", "-C", "x", "-c", "k=v", "push"], ["twine", "upload", "d"],
        ["python3", "-m", "twine", "upload", "d"], ["npm", "--prefix", "x", "publish"],
        ["gh", "release", "create", "v1"], ["gh", "-R", "o/r", "issue", "close", "3"],
        ["gh", "api", "-X", "POST", "x"], ["kubectl", "--context", "c", "delete", "pod", "x"],
        ["terraform", "apply"], ["aws", "s3", "rm", "x"], ["sudo", "ls"], ["launchctl", "load", "x"],
        ["bash", "-c", "echo hi"], ["bash", "-e", "-x", "-c", "rm x"], ["sh", "-lc", "echo hi"],
        ["bash", "deploy.sh"], ["python3", "-c", "print(1)"], ["perl", "-e", "1"],
        ["node", "-e", "1"], ["osascript", "-e", "x"],
        ["python3", "-Sc", "print(1)"], ["node", "--print", "1"], ["bun", "--print", "1"],
        ["pwsh", "-Command", "x"], ["pwsh", "-C", "x"], ["pwsh", "-command", "x"], ["perl", "-0777ne", "1"],
        ["pypy3", "-c", "1"], ["Rscript", "-e", "1"], ["python3", "-", "x"], ["python3", "-W", "ignore", "-c", "1"],
        ["php", "-n", "-r", "1"], ["php", "-nr", "1"], ["perl", "-i", "-pe", "1", "f"], ["perl", "-C", "-e", "1"],
        ["python3", "-IW", "ignore", "-c", "1"], ["ruby", "-wI", "lib", "-e", "1"], ["node", "--require", "x", "-e", "1"],
        ["node", "--import", "tsx", "-e", "1"], ["python3", "--check-hash-based-pycs", "always", "-c", "1"],
        ["pwsh", "-WindowStyle", "Hidden", "-Command", "x"], ["timeout", "5", "perl", "-i", "-pe", "1", "f"], ["perl", "-we", "1"], ["perl", "-lne", "1"], ["python", "-Ic", "1"],
        ["python3", "-cprint(1)"], ["python3", "-Scprint(1)"], ["perl", "-e1"], ["perl", "-Mstrict", "-e1"],
        ["ruby", "-e1"], ["php", "-r1"], ["node", "-pprocess.exit()"], ["node", "--eval=require('fs')"],
        ["node", "-r", "./preload.js", "-e", "1"], ["node", "--require", "./preload.js", "-e", "1"],
        ["ruby", "-r", "./x.rb", "-e", "1"], ["lua", "-l", "mod.lua", "-e", "1"], ["bun", "--preload", "./p.ts", "-e", "1"],
        ["curl", "-X", "POST", "u"], ["curl", "-XPOST", "u"], ["curl", "-sSd", "@f", "u"],
        ["curl", "--data-binary", "@f", "u"], ["wget", "--post-data=a", "u"], ["http", "POST", "u"],
        ["find", ".", "-delete"], ["find", ".", "-exec", "rm", "{}", ";"],
        ["sendmail", "a@b"], ["git", "clean", "-fd"],
        ["env", "A=1", "nice", "-n", "5", "rm", "x"], ["env", "-u", "HOME", "rm", "x"],
        ["env", "-C", "/x", "rm", "x"], ["env", "-S", "rm -rf x"],
        ["timeout", "-s", "KILL", "5", "rm", "x"], ["caffeinate", "-i", "git", "push"],
        ["xargs", "rm"], ["uv", "run", "twine", "upload"], ["sudo", "rm", "-rf", "/"],
        ["python3", "-m", "whenthen", "call", "pkg:func"],
    ],
)  # fmt: skip
def test_consequential_commands_are_marked(argv):
    assert marked(*argv), argv


@pytest.mark.parametrize(
    "argv",
    [
        ["python3", "-m", "mypkg", "sync"], ["git", "pull"], ["git", "status"], ["ls", "-l"],
        ["curl", "-s", "-L", "https://example.org"], ["curl", "-fsSL", "u"], ["gh", "auth", "status"],
        ["gh", "pr", "list"], ["gh", "issue", "list"], ["gh", "api", "repos/o/r"],
        ["echo", "hi"], ["timeout", "30", "python3", "-V"], ["npm", "test"], ["cargo", "build"],
        ["rsync", "-a", "/a/", "/b/"], ["find", ".", "-name", "x"], ["find", ".", "-exec", "grep", "x", "{}", ";"],
        ["env", "FOO=1", "python3", "-V"], ["python3", "-Bs", "-m", "pytest"], ["php", "-dmemory_limit=-1", "artisan", "x"],
        ["ruby", "-rbundler/setup", "s.rb"], ["python3", "-Xpycache_prefix=/t", "s.py"],
        ["python3", "app.py", "-config=x"], ["python3", "-u", "app.py", "-config=x"], ["node", "-r", "./x.js", "app.js", "-e"], ["python3", "-m", "pytest", "-c", "x.ini"], ["perl", "-pi.bak", "x"],
    ],
)  # fmt: skip
def test_ordinary_commands_are_not_marked(argv):
    assert not marked(*argv), argv


def test_a_script_and_an_agent_are_always_marked():
    assert risk.classify({"argv": ["/s/run.sh"], "script_sha256": "abc"}, rules_=NONE) == [
        "runs a stored script, which can do anything"
    ]
    assert risk.classify({"argv": ["/usr/local/bin/claude", "-p", "x"]}, rules_=NONE) == [
        "runs an agent"
    ]


def test_a_symlink_to_a_marked_program_is_marked(tmp_path):
    real = tmp_path / "rm"  # not the system's: on some systems rm is itself a link
    real.write_text("#!/bin/sh\n")
    link = tmp_path / "del"
    link.symlink_to(real)
    assert marked(str(link), "x")


def test_deny_wins_and_allow_unmarks_only_that_program():
    rules = {"allow": ["rsync", "git push"], "deny": ["git push"]}
    assert risk.classify({"argv": ["rsync", "a", "h:b"]}, rules_=rules) == []
    assert risk.classify({"argv": ["git", "push"]}, rules_=rules) == [
        "denied by your risk.json (git push)"
    ]
    assert risk.classify({"argv": ["gh", "pr", "list"]}, rules_={"deny": ["gh pr"]})
    # allowing sudo unmarks sudo, not what it runs
    assert risk.classify({"argv": ["sudo", "rm", "x"]}, rules_={"allow": ["sudo"]}) == [
        "deletes files (rm)"
    ]
    allowed = {"allow": ["rm"]}  # a partial rules dict is fine
    task = {"argv": ["rm", "x"], "script_sha256": "a"}
    assert risk.classify(task, rules_=allowed) == ["runs a stored script, which can do anything"]


@pytest.mark.parametrize("text", ["{nope", '{"deny": "terraform"}', "[1]", '{"deny": null}', '{"allow": [""]}'])
def test_a_rules_file_that_is_not_valid_is_an_error_never_no_rules(tmp_path, text):
    (tmp_path / "risk.json").write_text(text)
    with pytest.raises(risk.RiskError):
        risk.rules(tmp_path)


def test_a_missing_rules_file_means_no_rules(tmp_path):
    assert risk.rules(tmp_path) == NONE
    (tmp_path / "risk.json").write_text(json.dumps({"deny": ["x y"]}))
    assert risk.rules(tmp_path) == {"allow": [], "deny": ["x y"]}


def test_a_reviewer_adds_to_the_floor_and_cannot_remove_it(tmp_path):
    task = {"argv": ["rm", "x"]}
    assert risk.review(task, root=tmp_path, reviewer=lambda t: []) == ["deletes files (rm)"]
    assert risk.review(task, root=tmp_path, reviewer=lambda t: ["no"]) == ["deletes files (rm)", "no"]
    assert sys.executable  # the interpreter itself is not marked
    assert risk.review({"argv": [sys.executable, "-m", "mypkg"]}, root=tmp_path) == []


def test_a_quote_that_nothing_closes_is_a_word_like_another():
    for wrapper in (["env"], ["timeout", "60"], ["nice", "-n", "5"]):
        assert not marked(*wrapper, "echo", "it's done")
        assert marked(*wrapper, "rm", "it's done")
    for text in ("rm -rf it's", "'rm' -rf x # it's", "r'm' x # \"", '"/bin/rm" x \''):
        assert marked("env", "-S", text), text


def test_rules_nested_too_deep_are_an_error_in_words(tmp_path):
    (tmp_path / risk.RULES_FILE).write_text("[" * 200_000)
    with pytest.raises(risk.RiskError, match="fix or remove it"):
        risk.rules(tmp_path)
