"""Fixture tests for tests/validation/entry_point_floor.py, and every entry point run under a stand-in for an older
Python.

The policy fails an entry point that runs anything before its console import but the statements that put
ejryan89-skill-core on the path, one that does not parse as the oldest grammar it refuses, a console module whose first
import is not the floor check, and a floor module that imports anything but sys or uses `|` at run time; it passes
entry points laid out as every entry point of the repository is.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

from entry_point_floor import CONSOLE, FLOOR, floor_problems
from exit_tables import entry_points
from validation_support import write_fixture_tree

CORE_LINE = 'sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))\n'
TOOL_CORE_LINE = (
    'sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))\n'
)
HEAD = '"""A script.\n\nExit status:\n  0  done\n  1  failed\n"""\n\nfrom __future__ import annotations\n\n'
MAIN = '\n\ndef main() -> int:\n    return 0\n\n\nif __name__ == "__main__":\n    run_main(main)\n'
GOOD_CONSOLE = (
    '"""Console."""\n\nfrom __future__ import annotations\n\nimport python_floor  # noqa: F401 - the check\n\n'
    "import sys\n\n\ndef run_main(main):\n    sys.exit(main())\n"
)
GOOD_FLOOR = (
    '"""Floor."""\n\nfrom __future__ import annotations\n\nimport sys\n\nMINIMUM_PYTHON = (3, 12, 0)\n\n\n'
    "def require(version_info: tuple[int, ...] | None = None) -> None:\n"
    "    if tuple(sys.version_info[:3] if version_info is None else version_info[:3]) < MINIMUM_PYTHON:\n"
    "        raise SystemExit(1)\n\n\nrequire()\n"
)


def script(body: str) -> str:
    """An entry point of a skill: the head, `body`, and a main block that calls run_main."""
    return HEAD + body + MAIN


def good_script(after: str = "") -> str:
    """A skill's entry point laid out as the policy asks: the skill-core statement, then console, then the rest."""
    return script("import sys\nfrom pathlib import Path\n\n" + CORE_LINE + "\nfrom console import run_main\n\n" + after)


class EntryPointFloorFixtures(unittest.TestCase):
    def problems(self, files: dict[str, str], *, core: bool = True) -> list[str]:
        """The policy's problems for `files`, with a conforming console and floor module unless `files` gives them."""
        tree = dict(files)
        if core:
            tree.setdefault(CONSOLE.as_posix(), GOOD_CONSOLE)
            tree.setdefault(FLOOR.as_posix(), GOOD_FLOOR)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, tree)
            return floor_problems(root, [root / name for name in tree])

    def test_entry_points_laid_out_as_the_repository_s_pass(self) -> None:
        sibling = (
            "from skill_roots import sibling_scripts\n\n"
            'sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))\n\n'
            "import argparse\n\nimport review_core\n"
        )
        files = {
            "skills/alpha/scripts/alpha.py": good_script("import argparse\nimport re\n\nimport json_reader\n"),
            "skills/beta/scripts/beta.py": good_script(sibling),
            "tools/gamma.py": script(
                "import sys\nfrom pathlib import Path\n\n"
                + TOOL_CORE_LINE
                + "\nfrom console import run_main\n\n"
                + "sys.path.insert(0, str(Path(__file__).resolve().parents[1]))\n\nimport argparse\n"
            ),
            # ejryan89-skill-core's own entry point puts nothing on the path.
            "skills/ejryan89-skill-core/scripts/delta.py": script("from console import run_main\n\nimport re\n"),
        }
        self.assertEqual([], self.problems(files))

    def test_an_import_before_the_console_import_fails_naming_its_line(self) -> None:
        files = {
            # A standard-library module, which may need a newer Python than the one that runs it.
            "skills/alpha/scripts/alpha.py": script(
                "import argparse\nimport sys\nfrom pathlib import Path\n\n"
                + CORE_LINE
                + "\nfrom console import run_main\n"
            ),
            # An ejryan89-skill-core module, whose body and imports run before console checks the floor.
            "skills/beta/scripts/beta.py": script(
                "import sys\nfrom pathlib import Path\n\n"
                + CORE_LINE
                + "from skill_roots import sibling_scripts\n\n"
                + 'sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))\n\n'
                + "from console import run_main\n"
            ),
            # A newer typing name, which raises ImportError on an older Python.
            "skills/gamma/scripts/gamma.py": script(
                "import sys\nfrom pathlib import Path\nfrom typing import override\n\n"
                + CORE_LINE
                + "\nfrom console import run_main\n"
            ),
        }
        self.assertEqual(
            [
                "skills/alpha/scripts/alpha.py:10: `import argparse` runs before `from console import run_main` checks "
                "the Python floor; move it below that import",
                "skills/beta/scripts/beta.py:14: `from skill_roots import sibling_scripts` runs before `from console "
                "import run_main` checks the Python floor; move it below that import",
                "skills/beta/scripts/beta.py:16: `sys.path.insert(0, str(sibling_scripts('ejryan89-code-review-core'"
                ")))` runs before `from console import run_main` checks the Python floor; move it below that import",
                "skills/gamma/scripts/gamma.py:12: `from typing import override` runs before `from console import "
                "run_main` checks the Python floor; move it below that import",
            ],
            self.problems(files),
        )

    def test_any_other_statement_before_the_console_import_fails(self) -> None:
        files = {
            # A second path statement, and an assignment: either runs before the check.
            "tools/alpha.py": script(
                "import sys\nfrom pathlib import Path\n\n"
                + "sys.path.insert(0, str(Path(__file__).resolve().parents[1]))\n"
                + TOOL_CORE_LINE
                + "ROOT = Path(__file__).resolve().parents[1]\n\nfrom console import run_main\n"
            ),
            # A path statement that names ejryan89-skill-core but builds the path with a call of its own.
            "skills/beta/scripts/beta.py": script(
                "import sys\nfrom pathlib import Path\n\n"
                + 'sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))\n'
                + 'sys.path.insert(0, str(Path(open("x").read()) / "ejryan89-skill-core" / "scripts"))\n'
                + "\nfrom console import run_main\n"
            ),
        }
        self.assertEqual(
            [
                "skills/beta/scripts/beta.py:14: `sys.path.insert(0, str(Path(open('x').read()) / 'ejryan89-skill-core'"
                " / 'scripts'))` runs before `from console import run_main` checks the Python floor; move it below "
                "that import",
                "tools/alpha.py:13: `sys.path.insert(0, str(Path(__file__).resolve().parents[1]))` runs before `from "
                "console import run_main` checks the Python floor; move it below that import",
                "tools/alpha.py:15: `ROOT = Path(__file__).resolve().parents[1]` runs before `from console import "
                "run_main` checks the Python floor; move it below that import",
            ],
            self.problems(files),
        )

    def test_an_entry_point_with_no_module_level_console_import_fails(self) -> None:
        files = {
            # run_main imported inside the main block, or under another name than console's: neither checks first.
            "skills/alpha/scripts/alpha.py": HEAD
            + 'import sys\n\n\ndef main() -> int:\n    return 0\n\n\nif __name__ == "__main__":\n'
            + "    from console import run_main\n\n    run_main(main)\n",
            "skills/beta/scripts/beta.py": script(
                "import sys\nfrom pathlib import Path\n\n"
                + CORE_LINE
                + "\nimport console\n\nrun_main = console.run_main\n"
            ).replace("    run_main(main)", "    console.run_main(main)"),
        }
        self.assertEqual(
            [
                "skills/alpha/scripts/alpha.py: imports no run_main from console at module level, so nothing checks "
                'the Python floor before it runs; start it as docs/adding-a-skill.md\'s "Script results" says',
                "skills/beta/scripts/beta.py: imports no run_main from console at module level, so nothing checks "
                'the Python floor before it runs; start it as docs/adding-a-skill.md\'s "Script results" says',
            ],
            self.problems(files),
        )

    def test_an_entry_point_that_does_not_parse_as_the_oldest_grammar_fails(self) -> None:
        files = {
            "skills/alpha/scripts/alpha.py": good_script("type Fact = tuple[str, ...]\n"),
            "skills/beta/scripts/beta.py": good_script("\n\ndef first[T](items: list[T]) -> T:\n    return items[0]\n"),
            "skills/gamma/scripts/gamma.py": good_script(
                "\n\ndef pick(x):\n    match x:\n        case _:\n            return x\n"
            ),
            # Walrus is 3.8 grammar, which the oldest refused parses.
            "skills/delta/scripts/delta.py": good_script("\n\ndef pick(x):\n    return (y := x)\n"),
        }
        problems = self.problems(files)
        self.assertEqual(
            [
                "skills/alpha/scripts/alpha.py:",
                "skills/beta/scripts/beta.py:",
                "skills/gamma/scripts/gamma.py:",
            ],
            [problem[: problem.index(":") + 1] for problem in problems],
        )
        for problem in problems:
            self.assertIn("does not parse as Python 3.8 grammar, the oldest whose interpreter an entry point", problem)

    def test_console_and_the_floor_module_are_held_to_the_oldest_grammar_and_their_imports(self) -> None:
        entry = {"skills/alpha/scripts/alpha.py": good_script()}
        console_first = GOOD_CONSOLE.replace(
            "import python_floor  # noqa: F401 - the check\n\nimport sys\n",
            "import sys\n\nimport python_floor  # noqa: F401 - the check\n",
        )
        floor_imports = GOOD_FLOOR.replace("import sys\n", "import sys\nfrom typing import Final\n")
        floor_union = GOOD_FLOOR.replace(
            "MINIMUM_PYTHON = (3, 12, 0)\n", "MINIMUM_PYTHON = (3, 12, 0)\nKIND = int | str\n"
        )
        floor_grammar = GOOD_FLOOR.replace("MINIMUM_PYTHON = (3, 12, 0)\n", "type Version = tuple[int, ...]\n")
        cases = [
            (
                {CONSOLE.as_posix(): console_first},
                f"{CONSOLE.as_posix()}:5: its first import after __future__ is not `import python_floor`, so its "
                "other imports run before the Python floor is checked",
            ),
            (
                {FLOOR.as_posix(): floor_imports},
                f"{FLOOR.as_posix()}:6: imports typing; it imports sys alone, so that it runs on the oldest Python it "
                "refuses",
            ),
            (
                {FLOOR.as_posix(): floor_union},
                f"{FLOOR.as_posix()}:8: `int | str` is a `|` outside an annotation, which an older Python cannot "
                "evaluate",
            ),
            (
                {FLOOR.as_posix(): floor_grammar},
                f"{FLOOR.as_posix()}:7: does not parse as Python 3.8 grammar",
            ),
        ]
        for files, expected in cases:
            with self.subTest(expected=expected):
                problems = self.problems({**entry, **files})
                self.assertEqual(1, len(problems), problems)
                self.assertTrue(problems[0].startswith(expected), problems[0])

    def test_a_missing_console_or_floor_module_fails(self) -> None:
        problems = self.problems({"skills/alpha/scripts/alpha.py": good_script()}, core=False)
        self.assertEqual(
            [
                f"{CONSOLE.as_posix()}: cannot be read, so the Python floor check cannot be held",
                f"{FLOOR.as_posix()}: cannot be read, so the Python floor check cannot be held",
            ],
            problems,
        )


# What a Python older than the floor runs: the entry point as its program, its folder first on sys.path as `python
# <entry point>` puts it, with sys.version_info set before it runs.
OLDER_PYTHON = r"""
import os, runpy, sys
path = sys.argv.pop(1)
sys.path.insert(0, os.path.dirname(path))
sys.version_info = (3, 9, 6, "final", 0)
sys.argv[0] = path
runpy.run_path(path, run_name="__main__")
"""
REFUSAL = (
    "\nERROR: Python 3.12.0 or newer is required; this is Python 3.9.6.\n"
    'See "Installing the tools" in docs/installation.md.\n\n'
)


class OlderPythonTests(unittest.TestCase):
    def test_every_entry_point_refuses_an_older_python_before_it_runs_anything(self) -> None:
        found = entry_points()
        self.assertGreater(len(found), 1)
        environment = {key: value for key, value in os.environ.items() if not key.startswith("PYTHON")}
        with tempfile.TemporaryDirectory() as temporary:
            for entry in found:
                with self.subTest(entry=entry.name):
                    # -I: the interpreter puts neither the working folder nor PYTHONPATH on sys.path, so the entry
                    # point imports only what its own statements reach.
                    result = subprocess.run(
                        [sys.executable, "-I", "-B", "-c", OLDER_PYTHON, str(entry.path), "--help"],
                        capture_output=True,
                        encoding="utf-8",
                        cwd=temporary,
                        env=environment,
                        timeout=60,
                        check=False,
                    )
                    self.assertEqual((1, "", REFUSAL), (result.returncode, result.stdout, result.stderr))
