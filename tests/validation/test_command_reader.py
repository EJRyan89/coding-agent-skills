"""Fixture tests for CommandReader.program_literals in tests/validation/skill_scripts.py: a run of rebindings, each one
statement that hands the program on to the next, is read to the program it names at any length, never recursing once
per link. They sit apart from test_skill_scripts.py so that suite's recorded tests keep a shard of their own.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import skill_scripts
from skill_scripts import CommandReader, Unreadable
from validation_support import write_fixture_tree

# Three times the interpreter's limit, so a walk that took even one frame per link would pass it.
HOPS = 3 * sys.getrecursionlimit()

# One link of each kind that hands its value on unchanged but for a cut, as a statement binding x{i} from x{p}.
LINKS = {
    "a conversion": "x{i} = str(x{p})",
    "a plain rebinding": "x{i} = x{p}",
    "os.fspath": "x{i} = os.fspath(x{p})",
    "a lookup": "x{i} = shutil.which(x{p})",
    "a list's first item": "x{i} = [x{p}]",
    "the left side of a +": "x{i} = x{p} + ['status']",
    "the right side of a + after an empty list": "x{i} = [] + x{p}",
    "the right side of a + after an empty tuple": "x{i} = () + x{p}",
    "an unpacking": "x{i} = [*x{p}]",
    "a walrus": "x{i} = (y{i} := x{p})",
    "a path method": "x{i} = pathlib.Path(x{p}).resolve()",
    "a join": "x{i} = ' '.join(x{p})",
    "a %": "x{i} = x{p} % ()",
    "a .format()": "x{i} = x{p}.format()",
}
MIXED = ["x{i} = str(x{p})", "x{i} = x{p} % ()", "x{i} = [x{p}]", "x{i} = x{p}.format()", "x{i} = x{p}"]


def _run(link: str | None, seed: str) -> str:
    lines = ["import os, pathlib, shutil, subprocess", f"x0 = {seed}"]
    lines += [(link or MIXED[i % len(MIXED)]).format(i=i, p=i - 1) for i in range(1, HOPS + 1)]
    return "\n".join(lines) + f"\nsubprocess.run([x{HOPS}, 'status'], check=False)\n"


def _program_literals(source: str) -> list[str]:
    tree = ast.parse(source)
    statement = tree.body[-1]
    if not (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call)):
        raise AssertionError("Expected the run's command as its last statement")
    command = statement.value.args[0]
    if not isinstance(command, ast.List):
        raise AssertionError("Expected the command as a list")
    found = CommandReader(tree).program_literals(command)
    return [f"unreadable: {item.description}" if isinstance(item, Unreadable) else str(item.value) for item in found]


@pytest.mark.parametrize("link", LINKS.values(), ids=LINKS.keys())
def test_a_run_of_links_of_any_length_names_its_program(link: str) -> None:
    assert _program_literals(_run(link, "'git status'")) == ["git status"]


@pytest.mark.parametrize(
    ("link", "seed", "expected"),
    [
        pytest.param(LINKS["a %"], "'git %s status {}'", ["git "], id="a % cuts at its placeholder"),
        pytest.param(
            LINKS["a .format()"], "'git %s status {}'", ["git %s status "], id="a .format() cuts at its placeholder"
        ),
        pytest.param(None, "'git %s status {}'", ["git "], id="cuts and other links in turn"),
        pytest.param(
            None,
            "f'{program} status'",
            ["unreadable: f-string command without a literal program prefix"],
            id="an f-string with no literal program prefix",
        ),
        pytest.param(
            LINKS["a plain rebinding"],
            "missing",
            ["unreadable: the program in `missing`, which the module binds to nothing it reads"],
            id="a name bound to nothing",
        ),
    ],
)
def test_a_run_of_links_of_any_length_keeps_what_its_cuts_and_its_start_give(
    link: str | None, seed: str, expected: list[str]
) -> None:
    assert _program_literals(_run(link, seed)) == expected


def test_the_checker_command_policy_reads_a_run_of_conversions_of_any_length(tmp_path: Path) -> None:
    write_fixture_tree(tmp_path, {"skills/probe/scripts/chain.py": _run(LINKS["a conversion"], "'ruff'")})
    assert skill_scripts.checker_command_problems(tmp_path, [tmp_path / "skills/probe/scripts/chain.py"]) == [
        f"skills/probe/scripts/chain.py:{HOPS + 3} starts ruff outside its runner; call "
        "tests/validation/toolchain.py:ruff_job, which keeps settings outside the repository from turning its findings "
        'off; see "Validation" in docs/adding-a-skill.md'
    ]


# What a link does on the way back, a key's finish and a cut's restored question, is done in reverse once the run's end
# is read, so a question that reaches a key again by another way gives what the recursive walk gave: once under one
# cut, again under another, through a parameter's calls, and with the cuts applied in the order they run.
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param("x = 'git'\nrun = x if flag else x", ["git"], id="a name two branches reach"),
        pytest.param(
            "x = 'git status'\nrun = (x % ()) if flag else x",
            ["git status", "git status"],
            id="a name reached under two cuts",
        ),
        pytest.param(
            "x = 'git status'\nrun = ((x % ()) % ()) if flag else (x % ())", ["git status"], id="a cut applied twice"
        ),
        pytest.param(
            "x0 = '%s{}'\nx1 = x0 % ()\nrun = x1.format()",
            ["unreadable: %-format command without a literal program prefix"],
            id="cuts in the order they run",
        ),
        pytest.param(
            "def f(program):\n    program = program\n    run = program\nf('git')",
            ["git", "unreadable: the program in parameter program, which other modules may pass"],
            id="a parameter rebound to itself",
        ),
    ],
)
def test_a_run_s_way_back_gives_what_a_key_reached_again_gave(source: str, expected: list[str]) -> None:
    tree = ast.parse("flag = True\n" + source)
    target = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and node.targets[0].id == "run"
    )
    found = CommandReader(tree).program_literals(target.value)
    assert sorted(
        f"unreadable: {item.description}" if isinstance(item, Unreadable) else str(item.value) for item in found
    ) == sorted(expected)
