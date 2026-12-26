"""Fixture tests for tests/validation/entry_point_floor.py, and every entry point run under a stand-in for an older
Python.

The policy fails an entry point that runs anything before its console import but the statements that put
ejryan89-skill-core on the path, one that does not parse as the oldest grammar it refuses, a console module whose first
import is not the floor check, and a floor module that imports anything but sys or uses `|` at run time; it passes
entry points laid out as every entry point of the repository is. It fails an f-string only Python 3.12 parses, and a
tree with no entry point.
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

    def test_an_f_string_only_a_newer_python_parses_fails_naming_its_line(self) -> None:
        # Each form Python 3.12 parses and every older one refuses, which ast.parse accepts whatever feature_version is.
        backslash = "holds a backslash inside a replacement field"
        quote = "reuses its own quote inside a replacement field"
        line_break = "breaks its line inside a replacement field though it is single-quoted"
        conversion = "holds something between a conversion and what ends it"
        forms = {
            "a backslash in a string": ("f\"{x.replace('\\\\', y)}\"", backslash),
            "a backslash in a raw f-string": ("rf\"{x.replace('\\n', y)}\"", backslash),
            "a continued line": ('f"""{x + \\\n1}"""', backslash),
            "a backslash in an inner f-string": ("f\"{f'\\n{x}'}\"", backslash),
            "a backslash in a format's field": ("f\"{x:{y.get('\\n')}}\"", backslash),
            "its own quote": ('f"{x["a"]}"', quote),
            "its own quote in a format's field": ('f"{x:{y["a"]}}"', quote),
            "its own quote in an inner f-string": ('f"{f\'{x["a"]}\'}"', quote),
            "its own triple quote": ('f"""{x["""a"""]}"""', quote),
            "a comment": ('f"""{x  # why\n}"""', "holds a comment inside a replacement field"),
            "a line break": ('f"{\nx}"', line_break),
            "a space past a conversion": ('f"{x!r }"', conversion),
            "a space between a conversion and a format": ('f"{x!r :>3}"', conversion),
            "a line break past a triple-quoted conversion": ('f"""{x!r\n}"""', conversion),
            "a format in a format": ('f"{x:{y:{z}}}"', "nests a replacement field three deep"),
        }
        name = "skills/alpha/scripts/alpha.py"
        for form, (literal, what) in forms.items():
            for place, files in (
                (name, {name: good_script(f"\n\ndef pick(x, y, z):\n    return {literal}\n")}),
                (
                    CONSOLE.as_posix(),
                    {name: good_script(), CONSOLE.as_posix(): f"{GOOD_CONSOLE}\n\nTEXT = {literal}\n"},
                ),
                (FLOOR.as_posix(), {name: good_script(), FLOOR.as_posix(): f"{GOOD_FLOOR}\n\nTEXT = {literal}\n"}),
            ):
                with self.subTest(form=form, place=place):
                    line = files[place][: files[place].index(literal)].count("\n") + 1
                    self.assertEqual(
                        [f"{place}:{line}: an f-string {what}, which no Python before 3.12 parses"],
                        [problem.split(", so ")[0] for problem in self.problems(files)],
                    )

    def test_an_f_string_every_python_parses_passes(self) -> None:
        forms = (
            "f\"{x['a']}\"",
            'f"""{x["a"]}"""',
            'f"""{\nx}"""',
            "f\"{'#'}{'}'}\"",
            'f"# {x}"',
            'f"\\n{x}\\\\"',
            'f"{x:\\t>3}"',
            'f"{x!r:>{y}}{{{z}}}"',
            'f"{x = !r}{x !s:>3}"',
            'f"""{f\'{x["a"]}\'}"""',
            'f"{ {1: x}[1] }"',
            'f"a\\\n{x}"',
            '"\\n" + f"{x}"',
        )
        body = "".join(f"\n\ndef pick_{index}(x, y, z):\n    return {form}\n" for index, form in enumerate(forms))
        self.assertEqual([], self.problems({"skills/alpha/scripts/alpha.py": good_script(body)}))

    def test_a_union_in_the_floor_module_s_return_or_variable_annotation_passes(self) -> None:
        annotated = "\n\ndef newest() -> int | None:\n    return None\n\n\nX: int | None = None\n"
        self.assertEqual(
            [],
            self.problems(
                {"skills/alpha/scripts/alpha.py": good_script(), FLOOR.as_posix(): f"{GOOD_FLOOR}{annotated}"}
            ),
        )

    def test_no_entry_point_fails(self) -> None:
        self.assertEqual(
            ["no entry point was found, so nothing shows that one checks the Python floor"], self.problems({})
        )

    def test_a_file_that_cannot_be_read_is_reported(self) -> None:
        name = "skills/beta/scripts/beta.py"
        problems = self.problems({"skills/alpha/scripts/alpha.py": good_script(), name: "def broken(:\n"})
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith(f"{name} "), problems[0])

    def test_each_statement_that_only_resembles_an_allowed_one_before_the_console_import_fails(self) -> None:
        core = "Path(__file__).resolve().parents[2]"
        full = f'str({core} / "ejryan89-skill-core" / "scripts")'
        statements = (
            # A string that is no docstring, since a statement stands before it.
            "'a note'",
            "import sys as system",
            "import sys, os",
            "from pathlib import Path as Folder",
            "from pathlib import *",
            "from .pathlib import Path",
            # A path statement that differs from the one allowed: its call, its place, its folders, or its value.
            f"sys.path.append({full})",
            f"sys.path.insert(1, {full})",
            f"sys.path.insert(index=0, object={full})",
            f'sys.path.insert(0, str({core} / "ejryan89-skill-core"))',
            f'sys.path.insert(0, str({core} / "scripts"))',
            f'sys.path.insert(0, str({core}.absolute() / "ejryan89-skill-core" / "scripts"))',
            f'sys.path.insert(0, str({core}.name / "ejryan89-skill-core" / "scripts"))',
            'sys.path.insert(0, str(ROOT / "ejryan89-skill-core" / "scripts"))',
            'sys.path.insert(0, (lambda: 0)() / "ejryan89-skill-core" / "scripts")',
            # A second statement for ejryan89-skill-core, though each alone is allowed.
            CORE_LINE.strip(),
        )
        for statement in statements:
            with self.subTest(statement=statement):
                body = (
                    "import sys\nfrom pathlib import Path\n\n"
                    + CORE_LINE
                    + statement
                    + "\nfrom console import run_main\n"
                )
                problems = self.problems({"skills/alpha/scripts/alpha.py": script(body)})
                self.assertEqual(1, len(problems), problems)
                self.assertRegex(
                    problems[0], r"^skills/alpha/scripts/alpha\.py:14: `.*` runs before `from console import "
                )

    def test_an_import_that_is_not_consoles_run_main_is_no_check(self) -> None:
        # exit_tables reads each as an entry point still, through the import inside the main block.
        for statement in ("from .console import run_main", "from console import use_utf8_output"):
            with self.subTest(statement=statement):
                files = {
                    "skills/alpha/scripts/alpha.py": script(statement + "\n").replace(
                        "    run_main(main)", "    from console import run_main\n\n    run_main(main)"
                    )
                }
                self.assertIn(
                    "skills/alpha/scripts/alpha.py: imports no run_main from console at module level, so nothing "
                    "checks the Python floor before it runs; start it as docs/adding-a-skill.md's "
                    '"Script results" says',
                    self.problems(files),
                )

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
        check = "import python_floor  # noqa: F401 - the check\n"
        not_first = (
            "its first statement after its docstring and __future__ is not `import python_floor`, so what it runs "
            "before that runs before the Python floor is checked"
        )
        future = "from __future__ import annotations\n"
        cases = [
            ({CONSOLE.as_posix(): console_first}, f"{CONSOLE.as_posix()}:5: {not_first}"),
            # A leading statement that is no docstring runs, whatever it calls.
            ({CONSOLE.as_posix(): f"print()\n{check}"}, f"{CONSOLE.as_posix()}:1: {not_first}"),
            ({CONSOLE.as_posix(): f"0\n{check}"}, f"{CONSOLE.as_posix()}:1: {not_first}"),
            (
                {CONSOLE.as_posix(): GOOD_CONSOLE.replace(check, "import python_floor, io\n")},
                f"{CONSOLE.as_posix()}:5: {not_first}",
            ),
            (
                {CONSOLE.as_posix(): '"""Console."""\n'},
                f"{CONSOLE.as_posix()}: never imports python_floor, so nothing it runs checks the Python floor",
            ),
            (
                {CONSOLE.as_posix(): GOOD_CONSOLE + "\n\ntype Version = int\n"},
                f"{CONSOLE.as_posix()}:14: does not parse as Python 3.8 grammar",
            ),
            (
                {FLOOR.as_posix(): GOOD_FLOOR.replace("import sys\n", "import os\nimport sys\n")},
                f"{FLOOR.as_posix()}:5: imports os; it imports sys alone",
            ),
            (
                {FLOOR.as_posix(): GOOD_FLOOR.replace("import sys\n", "import sys\nfrom . import flat_text\n")},
                f"{FLOOR.as_posix()}:6: imports .; it imports sys alone",
            ),
            # Without the __future__ import an older Python evaluates the annotations, whose `|` it cannot.
            (
                {FLOOR.as_posix(): GOOD_FLOOR.replace(future, "")},
                f"{FLOOR.as_posix()}: has no `from __future__ import annotations`, so an older Python evaluates its "
                "annotations, which may hold a `|` it cannot",
            ),
            (
                {FLOOR.as_posix(): GOOD_FLOOR + "\n\ndef both(a, b):\n    a |= b\n    return a\n"},
                f"{FLOOR.as_posix()}:19: `a |= b` is a `|` outside an annotation",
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

    def test_the_floor_s_refusal_is_made_an_exception_only_in_the_one_shape_with_a_reasoned_sanction(self) -> None:
        name = "skills/alpha/scripts/alpha.py"
        head = "import sys\nfrom pathlib import Path\n\n" + CORE_LINE
        shape = (
            "\ntry:\n    from console import run_main\nexcept SystemExit as refusal:\n"
            '    raise RuntimeError("refused") from refusal\n'
        )
        sanction = '\nFLOOR_ALLOWED = {"SystemExit": "a hook\'s wrapper answers exceptions alone"}\n'
        self.assertEqual([], self.problems({name: script(head + shape + sanction)}))

        needs_reason = (
            f"{name}:15: makes the Python floor's refusal an exception without a reason in FLOOR_ALLOWED under "
            "SystemExit"
        )
        for unreasoned in ("", '\nFLOOR_ALLOWED = {"SystemExit": ""}\n', '\nFLOOR_ALLOWED = {"Exit": "why"}\n'):
            with self.subTest(unreasoned=unreasoned):
                self.assertIn(needs_reason, self.problems({name: script(head + shape + unreasoned)}))

        self.assertEqual(
            [f"{name}: FLOOR_ALLOWED sanctions nothing: the console import stands in no try, so delete it"],
            self.problems({name: script(head + "\nfrom console import run_main\n" + sanction)}),
        )

        others = {
            "another import in the try": shape.replace("run_main\n", "run_main\n    import json_reader\n"),
            "a wider catch": shape.replace("SystemExit", "BaseException"),
            "a bare catch": shape.replace("SystemExit as refusal", "")
            .replace("except ", "except")
            .replace(" from refusal", ""),
            "a second handler": shape + "except ImportError:\n    raise\n",
            "a refusal let through": shape.replace('raise RuntimeError("refused") from refusal', "pass"),
            "another exception": shape.replace("RuntimeError", "SystemExit"),
            "a refusal dropped": shape.replace(" from refusal", ""),
            "a refusal raised from another": shape.replace(" from refusal", " from other"),
            "an else": shape + "else:\n    pass\n",
            "a finally": shape + "finally:\n    pass\n",
        }
        for form, other in others.items():
            with self.subTest(form=form):
                self.assertIn(
                    f"{name}: imports no run_main from console at module level, so nothing checks the Python floor "
                    'before it runs; start it as docs/adding-a-skill.md\'s "Script results" says',
                    self.problems({name: script(head + other + sanction)}),
                )

    def test_a_try_of_that_shape_around_another_import_is_not_the_check(self) -> None:
        name = "skills/alpha/scripts/alpha.py"
        other = (
            "\ntry:\n    import json_reader\nexcept SystemExit as refusal:\n"
            '    raise RuntimeError("refused") from refusal\n\nfrom console import run_main\n'
        )
        self.assertEqual(
            [
                f"{name}:15: `try:` runs before `from console import run_main` checks the Python floor; move it below "
                "that import"
            ],
            self.problems({name: script("import sys\nfrom pathlib import Path\n\n" + CORE_LINE + other)}),
        )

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
sys.version_info = (3, 13, 18, "final", 0)
sys.argv[0] = path
runpy.run_path(path, run_name="__main__")
"""
REVIEW_GUARD = "skills/ejryan89-code-review-core/scripts/review_guard.py"
REFUSAL = (
    "\nERROR: Python 3.14.0 or newer is required; this is Python 3.13.18.\n"
    'See "Installing the tools" in docs/installation.md.\n\n'
)


class OlderPythonTests(unittest.TestCase):
    def test_every_entry_point_refuses_an_older_python_before_it_runs_anything(self) -> None:
        found = entry_points()
        self.assertGreater(len(found), 1)
        self.assertIn(REVIEW_GUARD, [entry.name for entry in found])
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
                    refused, left = result.stderr[: len(REFUSAL)], result.stderr[len(REFUSAL) :]
                    self.assertEqual((1, "", REFUSAL), (result.returncode, result.stdout, refused))
                    # The one entry point that makes the refusal an exception, for the wrapper its hooks run it under.
                    if entry.name == REVIEW_GUARD:
                        self.assertTrue(
                            left.endswith("\nRuntimeError: the Python floor refused this interpreter\n"), left
                        )
                    else:
                        self.assertEqual("", left)
