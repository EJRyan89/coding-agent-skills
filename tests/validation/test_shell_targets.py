"""Fixture tests for tests/validation/shell_targets.py.

Each policy fails on a violating input and passes on a conforming one.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any, ClassVar, override
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import job_pool
import shell_targets
import toolchain
from bounded_process import Finished, run_bounded
from credentials import without_credentials
from job_pool import Terminated
from shell_targets import (
    PowerShellTarget,
    interpreter_problems,
    markdown_shell_check,
    markdown_shell_targets,
    powershell_targets,
    script_analyzer_check,
    shell_portability_problems,
    shell_presence_problems,
    shell_script_targets,
    shell_token_problems,
    unclosed_fence_problems,
    unknown_fence_label_problems,
)
from test_steps_in_proportion import assert_steps_in_proportion, derived_bound
from test_text_reading import LINE_HELPERS, assert_reads_per_character
from toolchain import PREREQUISITES, find_psscriptanalyzer, missing_prerequisites, outdated_prerequisites
from validation_support import REPOSITORY_ROOT, write_fixture_tree

from deployer import platform_support


class SkillScriptTargetFixtures(unittest.TestCase):
    FILES: ClassVar[dict[str, str]] = {
        "skills/alpha/SKILL.md": "",
        "skills/alpha/scripts/run.sh": "",
        "skills/group/inner/SKILL.md": "",
        "skills/group/inner/scripts/tool.bash": "",
        ".claude/skills/local/SKILL.md": "",
        ".claude/skills/local/scripts/local.sh": "",
        ".claude/skills/local/scripts/local.ps1": "",
        # Shell outside a repository skill's scripts/ is not a skill script; tools/ and tests/ hold no skill.
        ".claude/hooks/hook.sh": "",
        "tools/run.sh": "",
    }

    def test_shellcheck_reads_every_shipped_and_repository_skill_script(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, self.FILES)
            self.assertEqual(
                [
                    ".claude/skills/local/scripts/local.sh",
                    "skills/alpha/scripts/run.sh",
                    "skills/group/inner/scripts/tool.bash",
                ],
                [path.relative_to(root).as_posix() for path in shell_script_targets(root)],
            )

    def test_psscriptanalyzer_reads_a_repository_skills_powershell(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, {**self.FILES, ".claude/hooks/hook.ps1": ""})
            targets = powershell_targets(root, sorted(path for path in root.rglob("*") if path.is_file()))
        self.assertEqual([".claude/skills/local/scripts/local.ps1"], [target.name for target in targets])


class ShellTargetsFixtures(unittest.TestCase):
    @override
    def setUp(self) -> None:
        super().setUp()
        # The fixtures name Windows' install commands on every platform; test_platform_support pins each platform's.
        patcher = mock.patch.object(platform_support, "INSTALL_HINTS", platform_support.WINDOWS_INSTALL_HINTS)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_markdown_bash_fences_outside_skills_and_tests_are_shellcheck_targets(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            files = {
                "docs/guide.md": (
                    "# Guide\n\n```bash\necho one\n```\n\n```python\nprint()\n```\n\n```sh\necho two\n```\n"
                ),
                ".claude/skills/a/SKILL.md": "```shell\necho three\n```\n",
                "docs/empty.md": "```bash\n\n```\n",
                "docs/unclosed.md": "```bash\necho never\n",
                # A list item's fence is read as CommonMark gives its content, so its here-document closes.
                "docs/list.md": "1. Run:\n\n   ```bash\n   cat <<EOF\n     body\n   EOF\n   echo after\n   ```\n",
                "skills/a/SKILL.md": "```bash\necho {{TOKEN}}\n```\n",
                "tests/fixture.md": "```bash\ncd x\n```\n",
                "tools/run.sh": "echo script\n",
            }
            for name, text in files.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(text, encoding="utf-8")
            targets = markdown_shell_targets(root, [root / name for name in files])
        # A fence left open runs to the end of the file, so ShellCheck reads it as GitHub shows it.
        self.assertEqual(
            [
                (".claude/skills/a/SKILL.md", 2, "echo three"),
                ("docs/guide.md", 4, "echo one"),
                ("docs/guide.md", 12, "echo two"),
                ("docs/list.md", 4, "cat <<EOF\n  body\nEOF\necho after"),
                ("docs/unclosed.md", 2, "echo never\n"),
            ],
            [(target.name, target.first_line, target.text) for target in targets],
        )

    def test_an_unclosed_fence_is_reported_by_file_and_line_and_its_commands_reach_every_check(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            files = {
                "docs/guide.md": "# Guide\n\n```bash\n# shell" + "check disable=SC2086\nrm -rf $DIR/*\n",
                "docs/ps.md": "```powershell\nGet-Item x\n",
                "docs/closed.md": "```bash\necho closed\n```\n",
                "README.md": "~~~\nplain\n",
                "tests/fixtures/review/notes.md": "```bash\nleft open on purpose\n",
            }
            write_fixture_tree(root, files)
            paths = [root / name for name in files]
            self.assertEqual(
                [
                    "README.md:1 opens a plain fence it never closes; close it",
                    "docs/guide.md:3 opens a bash fence it never closes; close it",
                    "docs/ps.md:1 opens a powershell fence it never closes; close it",
                ],
                unclosed_fence_problems(root, paths),
            )
            # The suppression in the unclosed fence is read, as the rest of the fence is.
            self.assertEqual(
                ["docs/guide.md:4"],
                [problem.split(" ", 1)[0] for problem in shell_targets.shell_suppression_problems(root, paths)],
            )
            self.assertEqual(["docs/ps.md"], [target.name for target in powershell_targets(root, paths)])

    def test_a_fence_under_a_label_the_deployer_does_not_know_is_reported_by_file_and_line(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            known = "".join(
                f"```{label}\nx\n```\n"
                for label in ("bash", "Console", "pwsh", "python", "json", "yaml", "toml", "text", "markdown", "md")
            )
            files = {
                "docs/guide.md": "# Guide\n\n```posh\nGet-Item x\n```\n\n```text\nplain\n```\n",
                "skills/a/SKILL.md": "```\nuntagged\n```\n~~~Shell-Script\necho\n~~~\n",
                "docs/known.md": known,
                "tests/fixtures/review/notes.md": "```posh\nan other tree's fence\n```\n",
                "docs/notes.txt": "```posh\nnot Markdown\n```\n",
            }
            write_fixture_tree(root, files)
            self.assertEqual(
                [
                    "docs/guide.md:3 opens a posh fence, a label the deployer reads as neither a language nor text; "
                    "label it with the language it holds, or text",
                    "skills/a/SKILL.md:1 opens a fence with no label, which the deployer reads as neither a language "
                    "nor text; label it with the language it holds, or text",
                    "skills/a/SKILL.md:4 opens a Shell-Script fence, a label the deployer reads as neither a language "
                    "nor text; label it with the language it holds, or text",
                ],
                unknown_fence_label_problems(root, [root / name for name in files]),
            )

    def test_missing_shellcheck_fails_the_markdown_shell_check_with_the_install_command(self) -> None:
        with (
            mock.patch.object(shell_targets, "find_shellcheck", return_value=None),
            self.assertRaises(AssertionError) as raised,
        ):
            markdown_shell_check(REPOSITORY_ROOT, [])
        self.assertIn("ShellCheck was not found: winget install --id koalaman.shellcheck", str(raised.exception))

    def test_each_shell_check_that_finds_nothing_to_check_fails(self) -> None:
        with (
            tempfile.TemporaryDirectory() as directory,
            mock.patch.object(shell_targets, "find_psscriptanalyzer", return_value="PSScriptAnalyzer.psd1"),
            mock.patch.object(shell_targets, "find_shellcheck", return_value="shellcheck"),
        ):
            root = Path(directory)
            write_fixture_tree(root, {"docs/guide.md": "No fence.\n"})
            for check, line in (
                (
                    script_analyzer_check,
                    "no PowerShell script or fence was read, so the PSScriptAnalyzer policy could not judge anything",
                ),
                (
                    markdown_shell_check,
                    "no Bash fence in Markdown was read, so the Markdown ShellCheck policy could not judge anything",
                ),
            ):
                for files in ([], [root / "docs" / "guide.md"]):
                    with self.subTest(line=line, files=files), self.assertRaises(AssertionError) as raised:
                        check(root, files)
                    self.assertEqual(line, str(raised.exception))

    def test_a_token_that_may_render_empty_joins_its_option_rather_than_standing_as_an_argument(self) -> None:
        # Windows PowerShell 5.1 drops an empty argument, so --protected "" lets --protected take the next word.
        lone = '--protected "{{REPO_CLEANUP_PROTECTED}}" "t"'
        joined = '--protected="{{REPO_CLEANUP_PROTECTED}}" --regenerable "x{{REPO_CLEANUP_REGENERABLE}}" "t"'
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "skills/alpha/SKILL.md": f"```bash\nrun {lone}\n```\n\n```powershell\nrun {joined}\n"
                    f"run {lone}\n```\n",
                    "skills/alpha/scripts/run.ps1": "run '{{REPO_CLEANUP_REGENERABLE}}'\n",
                },
            )
            problems = [problem for problem in shell_token_problems(root) if "*with_spaces*" not in problem]
            self.assertEqual(
                [
                    f"skills/alpha/SKILL.md:{line} passes {{{{{token}}}}} as an argument of its own in {label}, which "
                    "Windows PowerShell drops when the value is empty; join it to its option, as "
                    f'--name="{{{{{token}}}}}"'
                    for line, token, label in (
                        (2, "REPO_CLEANUP_PROTECTED", "Bash"),
                        (7, "REPO_CLEANUP_PROTECTED", "PowerShell"),
                    )
                ]
                + [
                    "skills/alpha/scripts/run.ps1:1 passes {{REPO_CLEANUP_REGENERABLE}} as an argument of its own in "
                    "PowerShell, which Windows PowerShell drops when the value is empty; join it to its option, as "
                    '--name="{{REPO_CLEANUP_REGENERABLE}}"'
                ],
                problems,
            )

    def test_an_interpreter_token_stands_unquoted_as_a_command_word_but_still_needs_its_fixture(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {"skills/alpha/SKILL.md": "```bash\n{{PYTHON}} -V\n```\n\n```pwsh\n{{PYTHON}} -V\n```\n"},
            )
            self.assertEqual(
                [
                    "skills/alpha/SKILL.md:2 carries {{PYTHON}} in Bash, but no tests/deployer test named "
                    "*with_spaces* renders and executes it there",
                    "skills/alpha/SKILL.md:6 carries {{PYTHON}} in PowerShell, but no tests/deployer test named "
                    "*with_spaces* renders and executes it there",
                ],
                shell_token_problems(root),
            )

    def test_python_named_by_hand_in_shipped_markdown_shell_or_a_shell_grant_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "skills/alpha/SKILL.md": "---\nname: alpha\n"
                    'allowed-tools: ["Bash(python -B \\"${CLAUDE_SKILL_DIR}/scripts/*)", '
                    '"PowerShell({{PYTHON}} -B \\"${CLAUDE_SKILL_DIR}/scripts/*)", "Read"]\n'
                    "---\n"
                    "\n"
                    "Prose may name `python`, `python3`, or `python -c` in a span.\n"
                    "\n"
                    "```bash\n"
                    "python -B x.py\n"
                    '{{PYTHON}} -B "x.py"\n'
                    "python3 -c pass\n"
                    "echo pythonic ./python python.exe.bak\n"
                    "```\n"
                    "\n"
                    "```pwsh\n"
                    "& python script.py\n"
                    "```\n"
                    "\n"
                    "```text\n"
                    "python x.py\n"
                    "```\n",
                    "skills/alpha/references/guide.md": "```bash\npython3 x.py\n```\n",
                    # A script runs from the checkout in its suite, unrendered, so it names the interpreter itself.
                    "skills/alpha/scripts/run.sh": "#!/usr/bin/env bash\npython x.py\n",
                },
            )
            doc = '"Template values" in docs/adding-a-skill.md'
            self.assertEqual(
                [
                    f"skills/alpha/SKILL.md:9 names Python by hand in Bash; write {{{{PYTHON}}}}; see {doc}",
                    f"skills/alpha/SKILL.md:11 names Python by hand in Bash; write {{{{PYTHON}}}}; see {doc}",
                    f"skills/alpha/SKILL.md:16 names Python by hand in PowerShell; write {{{{PYTHON}}}}; see {doc}",
                    'skills/alpha/SKILL.md grants Bash(python -B "${CLAUDE_SKILL_DIR}/scripts/*), which names Python '
                    f"by hand; write {{{{PYTHON}}}}; see {doc}",
                    f"skills/alpha/references/guide.md:2 names Python by hand in Bash; write {{{{PYTHON}}}}; see {doc}",
                ],
                interpreter_problems(root),
            )

    def test_a_prose_code_span_that_runs_python_named_by_hand_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "skills/alpha/SKILL.md": "---\nname: alpha\n---\n"
                    "\n"
                    "1. Run `python -B .github/scripts/gen.py --check` from the root, then `python3 -m pip list`.\n"
                    '2. Run `{{PYTHON}} -B "x.py"`, which renders per platform.\n'
                    "3. Recommend no `python -c`, `python`, `pythonic x`, `py -3`, or `python.exe.bak x.py`.\n"
                    "\n"
                    "```text\n"
                    "`python x.py` in a fence is no code span\n"
                    "```\n",
                    "skills/alpha/references/guide.md": "Then run ` python x.py `.\n",
                },
            )
            doc = '"Template values" in docs/adding-a-skill.md'
            self.assertEqual(
                [
                    "skills/alpha/SKILL.md:5 names Python by hand in the code span "
                    f"`python -B .github/scripts/gen.py --check`; write {{{{PYTHON}}}}; see {doc}",
                    "skills/alpha/SKILL.md:5 names Python by hand in the code span "
                    f"`python3 -m pip list`; write {{{{PYTHON}}}}; see {doc}",
                    "skills/alpha/references/guide.md:1 names Python by hand in the code span "
                    f"` python x.py `; write {{{{PYTHON}}}}; see {doc}",
                ],
                interpreter_problems(root),
            )

    def test_interpreter_policy_names_a_skill_whose_frontmatter_line_a_lone_cr_ends_rather_than_skip_it(self) -> None:
        # Its grants cannot be read, so the policy names the refusal, never passes a grant it did not check.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            skill = root / "skills" / "alpha" / "SKILL.md"
            skill.parent.mkdir(parents=True)
            skill.write_bytes(b'---\nname: alpha\rallowed-tools: ["Bash(python x.py)"]\n---\nBody.\n')
            self.assertEqual(
                [
                    "skills/alpha/SKILL.md: its allowed-tools cannot be checked for Python named by hand: frontmatter "
                    "line 2 ends with a carriage return alone, which Codex does not read as a line break; end the line "
                    "with LF or CRLF"
                ],
                interpreter_problems(root),
            )

    def test_interpreter_policy_names_a_skill_whose_grants_leave_a_pattern_open_rather_than_skip_it(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {"skills/alpha/SKILL.md": "---\nname: alpha\nallowed-tools: Bash(a (b), Bash(python x.py)\n---\n"},
            )
            self.assertEqual(
                [
                    "skills/alpha/SKILL.md: its allowed-tools cannot be checked for Python named by hand: leaves the "
                    "pattern of Bash open; close its parenthesis"
                ],
                interpreter_problems(root),
            )

    def test_every_spelling_of_python_named_by_hand_is_reported(self) -> None:
        # Python is read by any name an interpreter answers to, in any case and with .exe: python, python3, python3.N,
        # and py, since a command written with one runs on some machines and not others.
        spellings = ["python3.12", "Python3", "PYTHON", "python.exe", "Python3.13.EXE", "py -3", "py.exe -3"]
        fences = "".join(f"```bash\n{spelling} scripts/a.py\n```\n\n" for spelling in spellings)
        spans = "".join(f"Run `{spelling} scripts/a.py`.\n" for spelling in spellings)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "skills/alpha/SKILL.md": "---\nname: alpha\n"
                    'allowed-tools: ["Bash(python3.12 -B \\"${CLAUDE_SKILL_DIR}/scripts/*)", '
                    '"PowerShell(py -3 -B \\"${CLAUDE_SKILL_DIR}/scripts/*)"]\n'
                    "---\n\n" + fences,
                    "skills/alpha/references/guide.md": spans,
                    # Neither a word that only holds a spelling nor a file named after one is the interpreter.
                    "skills/alpha/references/clean.md": "```bash\nls *.py pyproject.toml happy python.exe.bak\n```\n"
                    "Run `pyright x` and `pythonw.bak`.\n",
                },
            )
            doc = '"Template values" in docs/adding-a-skill.md'
            self.assertEqual(
                [
                    *(
                        f"skills/alpha/SKILL.md:{7 + 4 * index} names Python by hand in Bash; write {{{{PYTHON}}}}; "
                        f"see {doc}"
                        for index in range(len(spellings))
                    ),
                    'skills/alpha/SKILL.md grants Bash(python3.12 -B "${CLAUDE_SKILL_DIR}/scripts/*), which names '
                    f"Python by hand; write {{{{PYTHON}}}}; see {doc}",
                    'skills/alpha/SKILL.md grants PowerShell(py -3 -B "${CLAUDE_SKILL_DIR}/scripts/*), which names '
                    f"Python by hand; write {{{{PYTHON}}}}; see {doc}",
                    *(
                        f"skills/alpha/references/guide.md:{index + 1} names Python by hand in the code span "
                        f"`{spelling} scripts/a.py`; write {{{{PYTHON}}}}; see {doc}"
                        for index, spelling in enumerate(spellings)
                    ),
                ],
                interpreter_problems(root),
            )

    def test_a_grant_naming_python_by_hand_is_reported_whichever_form_allowed_tools_is_written_in(self) -> None:
        # Claude Code reads a comma-separated allowed-tools as the same grants as a list, so both are read alike.
        doc = '"Template values" in docs/adding-a-skill.md'
        for allowed in (
            '["Read", "Bash(python3 -B \\"${CLAUDE_SKILL_DIR}/scripts/a.py\\")"]',
            'Read, Bash(python3 -B "${CLAUDE_SKILL_DIR}/scripts/a.py")',
            "|\n  Read\n  Bash(python3 -B scripts/a.py)",
        ):
            with self.subTest(allowed=allowed), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                write_fixture_tree(
                    root, {"skills/alpha/SKILL.md": f"---\nname: alpha\nallowed-tools: {allowed}\n---\n"}
                )
                self.assertEqual(
                    ["skills/alpha/SKILL.md grants Bash(python3 -B "],
                    [problem.split('"')[0].split("scripts/a.py")[0] for problem in interpreter_problems(root)],
                )
                self.assertTrue(
                    interpreter_problems(root)[0].endswith(
                        f"which names Python by hand; write {{{{PYTHON}}}}; see {doc}"
                    )
                )

    def test_shell_token_policy_detects_unquoted_and_unexecuted_tokens(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)

            def write(relative_path: str, text: str) -> None:
                (root / relative_path).parent.mkdir(parents=True, exist_ok=True)
                (root / relative_path).write_text(text, encoding="utf-8")

            write(
                "skills/alpha/SKILL.md",
                "Prose may say {{BARE}}.\n"
                "\n"
                "```bash\n"
                'python -B run.py "{{QUOTED}}" \'{{SINGLE}}\' "a \\" {{STILL_QUOTED}}"\n'
                "cd {{UNQUOTED}}/x  # but a comment may say {{IN_COMMENT}}\n"
                "```\n"
                "\n"
                "```text\n"
                "{{NOT_SHELL}}\n"
                "```\n"
                "\n"
                "```pwsh\n"
                'Set-Location "{{QUOTED}}"; Write-Output `{{ESCAPED}}\n'
                "```\n",
            )
            write("skills/alpha/scripts/run.sh", '#!/usr/bin/env bash\necho "{{QUOTED}}"\necho {{SCRIPT}}\n')
            write("skills/alpha/scripts/run.ps1", "Write-Output '{{PS_ONLY}}'\n")
            write("skills/alpha/scripts/tool.py", "ROOT = {{PYTHON}}\n")
            write(
                "tests/deployer/test_rendering.py",
                "class Fixtures:\n"
                # Renders each Bash token, runs it with Git Bash, and compares the output with the spaced value.
                "    def test_quoted_executes_with_spaces(self):\n"
                '        self.make_skill("alpha", "```bash\\nprintf \\"{{QUOTED}}\\"\\n```")\n'
                '        self.write("run.sh", "{{SINGLE}} {{STILL_QUOTED}} {{UNQUOTED}} {{SCRIPT}}")\n'
                '        repos = self.root / "Repos With Spaces"\n'
                "        self.make_config(repos_root=repos)\n"
                "        bash = platform_support.find_bash()\n"
                "        result = platform_support.run_tool([bash, 'run.sh'])\n"
                "        self.assertEqual(forward(repos), result.output.strip())\n"
                "\n"
                # The name does not say with_spaces.
                "    def test_powershell_executes(self):\n"
                '        self.make_skill("alpha", "{{PS_ONLY}}")\n'
                '        repos = self.root / "Repos With Spaces"\n'
                "        result = platform_support.run_tool([platform_support.find_pwsh(path), 'run.ps1'])\n"
                "        self.assertEqual(repos, result.output)\n"
                "\n"
                # The token sits only in a comment.
                "    def test_ps_only_in_a_comment_with_spaces(self):\n"
                "        # Renders {{PS_ONLY}}.\n"
                '        self.make_skill("alpha", "Write-Output \'x\'")\n'
                '        repos = self.root / "Repos With Spaces"\n'
                "        result = platform_support.run_tool([platform_support.find_pwsh(path), 'run.ps1'])\n"
                "        self.assertEqual(repos, result.output)\n"
                "\n"
                # The output is compared with a value without a space.
                "    def test_escaped_compared_with_a_plain_value_with_spaces(self):\n"
                '        self.make_skill("alpha", "{{ESCAPED}} {{QUOTED}}")\n'
                '        repos = self.root / "Repos With Spaces"\n'
                "        pwsh = platform_support.find_pwsh(path)\n"
                "        result = platform_support.run_tool([pwsh, 'run.ps1'])\n"
                '        self.assertEqual("plain", result.output)\n'
                "\n"
                # PowerShell is found but nothing runs.
                "    def test_quoted_renders_in_powershell_with_spaces(self):\n"
                '        self.make_skill("alpha", "{{QUOTED}}")\n'
                '        repos = self.root / "Repos With Spaces"\n'
                "        platform_support.find_pwsh(path)\n"
                "        self.assertEqual(repos, self.rendered())\n",
            )
            self.assertEqual(
                [
                    "skills/alpha/SKILL.md:5 has {{UNQUOTED}} outside quotes in Bash",
                    "skills/alpha/SKILL.md:13 has {{ESCAPED}} outside quotes in PowerShell",
                    "skills/alpha/scripts/run.sh:3 has {{SCRIPT}} outside quotes in Bash",
                    "skills/alpha/SKILL.md:13 carries {{ESCAPED}} in PowerShell, but no tests/deployer test named "
                    "*with_spaces* renders and executes it there",
                    "skills/alpha/SKILL.md:13 carries {{QUOTED}} in PowerShell, but no tests/deployer test named "
                    "*with_spaces* renders and executes it there",
                    "skills/alpha/scripts/run.ps1:1 carries {{PS_ONLY}} in PowerShell, but no tests/deployer test "
                    "named *with_spaces* renders and executes it there",
                ],
                shell_token_problems(root),
            )

    def test_a_bash_token_is_quoted_where_bash_keeps_its_rendered_value_whole(self) -> None:
        # Each form is read through the grammar, then rendered with a spaced value and run by Bash, which prints the
        # value in angle brackets whole only where the reader calls it quoted: inside a substitution's own quotes,
        # not the quotes around the substitution, and in a here-document's body, which Bash never splits.
        forms = {
            "printf '<%s>' \"{{X}}\"": True,
            "printf '<%s>' {{X}}": False,
            "printf '<%s>' \\{{X}}": False,
            "printf '<%s>' \"a\"{{X}}": False,
            'printf \'<%s>\' "$(printf %s "{{X}}")"': True,
            "printf '<%s>' \"$(printf %s {{X}})\"": False,
            "printf '<%s>' \"${UNSET_NAME:-{{X}}}\"": True,
            "cat <<EOF\n<{{X}}>\nEOF": True,
            "cat <<'EOF'\n<{{X}}> \"\nEOF": True,
        }
        bash = platform_support.find_bash()
        assert bash is not None
        for form, quoted in forms.items():
            with self.subTest(form=form):
                self.assertEqual(
                    [(form.count("\n", 0, form.index("{{")), "X", quoted)], shell_targets._bash_tokens(form)
                )
                result = run_bounded([bash, "-c", form.replace("{{X}}", "a b")], timeout=30)
                self.assertEqual(quoted, "<a b>" in result.stdout.decode())

    def test_a_token_s_line_offset_counts_lf_alone(self) -> None:
        # A CR alone and the CR of a CRLF start no line, as Bash reads the script.
        self.assertEqual(
            [(0, "X", False), (1, "Y", True), (3, "Z", False)],
            shell_targets._bash_tokens('a\r{{X}}\necho "{{Y}}"\r\n\n{{Z}}'),
        )
        protected, regenerable = "{{REPO_CLEANUP_PROTECTED}}", "{{REPO_CLEANUP_REGENERABLE}}"
        self.assertEqual(
            [(0, "REPO_CLEANUP_PROTECTED"), (2, "REPO_CLEANUP_REGENERABLE"), (3, "REPO_CLEANUP_PROTECTED")],
            shell_targets._lone_optional_tokens(f'f "{protected}"\n\r\ng \'{regenerable}\' x\rh\n"{protected}"'),
        )

    def test_the_bash_tokens_of_a_text_eight_times_as_long_are_read_in_about_eight_times_the_time(self) -> None:
        # The tokens stand in a here-document's body, which the grammar reads quickly, so the numbering is not lost
        # beside the grammar's own work. Counting each token's line from the text's start, by `str.count`, is quadratic
        # in C: the probe reads about 17 characters for each of the text's, and the numbering before it read the line
        # starts once read 514 at this size and 4,015 at eight times it. Walking the line starts from the first at each
        # token is quadratic in Python: its steps grew 52.1 times for eight times the text, against 8.1 for this
        # reading.
        def document(count: int) -> str:
            return "cat <<'EOF'\n" + f"{{{{X}}}}{' x' * 20}\n" * count + "EOF\n"

        read, large = shell_targets._bash_tokens, document(8000)
        assert_steps_in_proportion(read, document(1000), large, 8, derived_bound(8.090, 52.128))
        assert_reads_per_character(read, large, 34, [shell_targets], LINE_HELPERS)

    def test_lone_optional_tokens_eight_times_as_many_are_read_in_about_eight_times_the_time(self) -> None:
        # Counting each token's line from the text's start is quadratic. By `str.count` in C, the probe sees it: this
        # reading reads three characters for each of the text's, the numbering before it read the line starts once about
        # 500 at the smaller size and 4,000 at the larger. By a walk of the line starts in Python, its steps grew 63.6
        # times for eight times the tokens, against 8.0 for this reading.
        lone = 'f "{{REPO_CLEANUP_PROTECTED}}"\n'
        read = shell_targets._lone_optional_tokens
        assert_steps_in_proportion(read, lone * 1000, lone * 8000, 8, derived_bound(7.993, 63.610))
        assert_reads_per_character(read, lone * 8000, 6, [shell_targets], LINE_HELPERS)

    def test_a_bash_token_validation_cannot_place_or_bash_it_cannot_read_fails_closed(self) -> None:
        # A token in a comment is not read; where the grammar keeps no text of the token's own, validation cannot say
        # whether Bash quotes it, so it names the token rather than passing it.
        self.assertEqual([], shell_targets._bash_tokens("echo x  # {{X}}\n# {{Y}}"))
        for form in (
            "a=({{X}})",
            "echo $(( {{X}} ))",
            "echo $'\\n{{X}}'",
            'echo ${Y:-"{{X}}"}',
            "echo $Y{{X}}",
            # Joined to a `$NAME` inside quotes, the rendered value is part of the name Bash expands.
            'echo "$Y{{X}}"',
            'cd "$HOME{{X}}"',
            # A function named by the token alone.
            "{{X}}() { :; }",
            "function {{X}} { :; }",
        ):
            with self.subTest(form=form):
                self.assertEqual([(0, "X", None)], shell_targets._bash_tokens(form))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "skills/alpha/SKILL.md": '```bash\na=("{{X}}")\n```\n\n```bash\necho "{{Y}}" )\n```\n',
                    "skills/alpha/scripts/run.sh": 'echo TEMPLATE_TOKEN_0_ "{{Z}}"\n',
                },
                newline="\n",
            )
            problems = shell_token_problems(root)
        self.assertEqual(
            [
                "skills/alpha/SKILL.md:2 has {{X}} where validation cannot read whether Bash quotes it; write it in "
                "a quoted word of a command",
                "skills/alpha/SKILL.md:6 holds Bash validation cannot read (a `)` or `;;` closes nothing), so its "
                "tokens cannot be judged; write it as Bash reads it",
                "skills/alpha/scripts/run.sh:1 holds Bash validation cannot read (it holds text of the form "
                "validation marks each token with), so its tokens cannot be judged; write it as Bash reads it",
            ],
            problems[:3],
        )

    def test_script_analyzer_names_each_file_fence_and_rule_it_finds(self) -> None:
        unused = "function Get-Answer {\n    $unused = 1\n    'answer'\n}\n"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "tools").mkdir()
            (root / "tools" / "clean.ps1").write_text("function Get-Answer {\n    'answer'\n}\n", encoding="utf-8")
            (root / "docs").mkdir()
            (root / "docs" / "clean.md").write_text("# Clean\n\n```powershell\nGet-Date\n```\n", encoding="utf-8")
            clean = [root / "tools" / "clean.ps1", root / "docs" / "clean.md"]
            script_analyzer_check(root, clean)
            (root / "tools" / "bad file.ps1").write_text(unused, encoding="utf-8")
            (root / "docs" / "bad.md").write_text(f"# Bad\n\nProse.\n\n```pwsh\n{unused}```\n", encoding="utf-8")
            with self.assertRaises(AssertionError) as raised:
                script_analyzer_check(root, [*clean, root / "tools" / "bad file.ps1", root / "docs" / "bad.md"])
        message = str(raised.exception)
        self.assertIn("tools/bad file.ps1:2: PSUseDeclaredVarsMoreThanAssignments (Warning)", message)
        # The fence opens on line 5, so the fragment's second line is the file's seventh.
        self.assertIn("docs/bad.md:7: PSUseDeclaredVarsMoreThanAssignments (Warning)", message)
        self.assertNotIn("clean", message)
        self.assertIn("never suppress", message)

    def test_markdown_shell_check_reads_no_shellcheck_setting_from_outside_the_repository(self) -> None:
        # Each place ShellCheck reads its settings from on its own: an rc file above the folder the fragments are
        # written to, one in the user's configuration folder, and SHELLCHECK_OPTS. Each turns the finding off when read.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "repository"
            write_fixture_tree(root, {"docs/guide.md": "```bash\ncd somewhere\n```\n"})
            above = Path(directory) / "rc-above"
            configuration = Path(directory) / "rc-configuration"
            (above / "temporary").mkdir(parents=True)
            configuration.mkdir()
            # ShellCheck refuses an rc file with a carriage return rather than reading it, so each is written with LF.
            for rc in (above / ".shellcheckrc", configuration / "shellcheckrc"):
                rc.write_text("disable=all\n", encoding="utf-8", newline="\n")
            cases = {
                "rc file above": (str(above / "temporary"), {}),
                "configuration folder": (tempfile.gettempdir(), {"XDG_CONFIG_HOME": str(configuration)}),
                "SHELLCHECK_OPTS": (tempfile.gettempdir(), {"SHELLCHECK_OPTS": "--exclude=SC2164"}),
            }
            for case, (temporary, environment) in cases.items():
                with self.subTest(case=case):
                    with (
                        mock.patch.object(tempfile, "tempdir", temporary),
                        mock.patch.dict(os.environ, environment),
                        self.assertRaises(AssertionError) as raised,
                    ):
                        markdown_shell_check(root, [root / "docs" / "guide.md"])
                    self.assertIn("docs/guide.md:2:1: warning:", str(raised.exception))
                    self.assertIn("[SC2164]", str(raised.exception))

    def test_the_shell_checks_start_every_program_with_no_token(self) -> None:
        # Each check starts its programs as every job does, from this process's environment less every credential
        # variable, so neither pwsh, with the PSScriptAnalyzer it loads, nor ShellCheck is given one.
        started: list[dict[str, str]] = []
        real = subprocess.Popen

        def recording(*arguments: Any, **options: Any) -> subprocess.Popen[bytes]:
            started.append(dict(options.get("env") or os.environ))
            return real(*arguments, **options)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "repository"
            write_fixture_tree(root, {"docs/guide.md": "```bash\nls\n```\n\n```powershell\nGet-Date\n```\n"})
            guide = [root / "docs" / "guide.md"]
            with (
                mock.patch.dict(os.environ, {"GH_TOKEN": "marker", "GITHUB_TOKEN": "marker"}),
                mock.patch.object(subprocess, "Popen", side_effect=recording),
            ):
                markdown_shell_check(root, guide)
                script_analyzer_check(root, guide)
        self.assertTrue(started)
        self.assertEqual([without_credentials(held) for held in started], started)
        self.assertFalse([held for held in started if {"GH_TOKEN", "GITHUB_TOKEN"} & set(held)])

    def test_script_analyzer_reads_no_settings_file_beside_a_target_or_in_the_working_folder(self) -> None:
        # Given no settings, PSScriptAnalyzer reads PSScriptAnalyzerSettings.psd1 beside a file and, for a fence's
        # text, in the folder it runs in; either turns the rule off when it is read.
        unused = "function Get-Answer {\n    $unused = 1\n    'answer'\n}\n"
        settings = "@{ ExcludeRules = @('PSUseDeclaredVarsMoreThanAssignments') }\n"
        real = run_bounded
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "repository"
            working = Path(directory) / "working"
            write_fixture_tree(
                root, {"tools/bad.ps1": unused, "tools/PSScriptAnalyzerSettings.psd1": settings, "docs/bad.md": ""}
            )
            (root / "docs" / "bad.md").write_text(f"```powershell\n{unused}```\n", encoding="utf-8")
            write_fixture_tree(working, {"PSScriptAnalyzerSettings.psd1": settings})

            def in_working(*arguments: Any, **options: Any) -> Finished:
                return real(*arguments, **{**options, "cwd": working})

            for target, line in (("tools/bad.ps1", 2), ("docs/bad.md", 3)):
                with self.subTest(target=target):
                    with (
                        mock.patch.object(job_pool, "run_bounded", side_effect=in_working),
                        self.assertRaises(AssertionError) as raised,
                    ):
                        script_analyzer_check(root, [root / target])
                    self.assertIn(f"{target}:{line}: PSUseDeclaredVarsMoreThanAssignments", str(raised.exception))

    def test_script_analyzer_targets_scripts_and_powershell_fences(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            files = {
                "tools/reader.ps1": "Get-Date\n",
                "tests/fixtures/run.ps1": "Get-Date\n",
                "skills/alpha/scripts/run.ps1": "Get-Location\n",
                "elsewhere/ignored.ps1": "Get-Date\n",
                "skills/alpha/SKILL.md": "# Alpha\n\n```bash\nls\n```\n\n```PowerShell\nGet-Item '{{X}}'\n```\n",
                "docs/guide.md": "```ps1\nGet-Date\n```\n\n```pwsh\n\n```\n",
                "tests/fixtures/notes.md": "```powershell\nGet-Date\n```\n",
                "notes.txt": "```powershell\nGet-Date\n```\n",
            }
            for name, text in files.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(text, encoding="utf-8")
            targets = powershell_targets(root, [root / name for name in files])
        self.assertEqual(
            [
                PowerShellTarget("docs/guide.md", 2, None, "Get-Date"),
                PowerShellTarget("skills/alpha/SKILL.md", 8, None, "Get-Item '{{X}}'"),
                PowerShellTarget("skills/alpha/scripts/run.ps1", 1, root / "skills/alpha/scripts/run.ps1", None),
                PowerShellTarget("tests/fixtures/run.ps1", 1, root / "tests/fixtures/run.ps1", None),
                PowerShellTarget("tools/reader.ps1", 1, root / "tools/reader.ps1", None),
            ],
            targets,
        )

    def test_the_analyzer_runs_with_the_shell_homes_data_folder_beside_its_floor(self) -> None:
        shell_home = Path(tempfile.gettempdir()).resolve() / "shell home"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "tools").mkdir()
            (root / "tools" / "run.ps1").write_text("Get-Date\n", encoding="utf-8")
            with (
                mock.patch.dict(os.environ, {"VALIDATION_SHELL_HOME": str(shell_home)}),
                mock.patch.object(shell_targets, "find_psscriptanalyzer", return_value="C:/m/PSScriptAnalyzer.psd1"),
                mock.patch.object(shell_targets, "powershell_json", return_value=[]) as analyzer,
            ):
                os.environ.pop("XDG_DATA_HOME", None)
                script_analyzer_check(root, [root / "tools" / "run.ps1"])
        self.assertEqual(
            {"PSSA_FLOOR": "1.25.0", "XDG_DATA_HOME": str(shell_home / ".local" / "share")},
            analyzer.call_args.args[4],
        )

    def test_missing_script_analyzer_is_reported_with_the_install_command(self) -> None:
        self.assertIn(("PSScriptAnalyzer", "PSScriptAnalyzer", find_psscriptanalyzer), PREREQUISITES)
        install = "pwsh -Command 'Install-Module PSScriptAnalyzer -Scope CurrentUser -Force'"
        # pwsh answers but lists no module: None, not an error.
        with (
            mock.patch.object(toolchain, "find_powershell", return_value="C:/tools/pwsh.exe"),
            mock.patch.object(toolchain, "program_output", return_value=platform_support.ToolResult(0, "\n")),
        ):
            self.assertIsNone(find_psscriptanalyzer())
        with mock.patch.object(shell_targets, "find_psscriptanalyzer", return_value=None) as missing:
            self.assertIn(
                f"  - PSScriptAnalyzer: {install}",
                missing_prerequisites((("PSScriptAnalyzer", "PSScriptAnalyzer", missing),)),
            )
            with self.assertRaises(AssertionError) as raised:
                script_analyzer_check(REPOSITORY_ROOT, [])
        self.assertIn(f"PSScriptAnalyzer was not found: {install}", str(raised.exception))
        self.assertEqual(
            [f"  - PSScriptAnalyzer 1.24.0 is older than the floor 1.25.0 in docs/dependency-updates.md: {install}"],
            outdated_prerequisites({"PSScriptAnalyzer": (1, 24, 0)}, (3, 14, 0)),
        )
        self.assertEqual([], outdated_prerequisites({"PSScriptAnalyzer": (1, 25, 0)}, (3, 14, 0)))

    def test_suppression_scan_finds_directives_attributes_and_configuration_files(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directive = "# shellcheck disable=SC2086"
            files = {
                "skills/alpha/scripts/run.sh": f"#!/usr/bin/env bash\n\n{directive}\necho $1\n",
                "skills/alpha/scripts/combined.bash": "# shellcheck source=lib.sh disable=SC1091\n. lib.sh\n",
                # Selecting a shell, or following a source, turns no check off.
                "skills/alpha/scripts/clean.sh": "# shellcheck shell=bash\n# shellcheck source=lib.sh\n. lib.sh\n",
                "skills/alpha/scripts/run.ps1": "function Get-It {\n"
                "    [Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidUsingWriteHost', '')]\n"
                "    param()\n}\n",
                "skills/alpha/scripts/short.ps1": "[SuppressMessage('PSAvoidGlobalVars', '')]\nparam()\n",
                # An attribute list holds the attribute after another one, on the same line or the next.
                "skills/alpha/scripts/listed.ps1": "[CmdletBinding(), "
                "Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidUsingWriteHost', '')]\nparam()\n",
                "skills/alpha/scripts/wrapped.ps1": "[CmdletBinding(SupportsShouldProcess),\n"
                " SuppressMessage('PSAvoidGlobalVars', '')]\nparam()\n",
                "skills/alpha/scripts/plain.ps1": "[CmdletBinding(), OutputType([string])]\nparam()\n",
                "docs/guide.md": f"Text naming {directive} in prose.\n\n```bash\n\n{directive}\necho $1\n```\n\n"
                "```powershell\n[System.Diagnostics.CodeAnalysis.SuppressMessage('X', '')]\nparam()\n```\n\n"
                "```powershell\n[CmdletBinding(), SuppressMessageAttribute('X', '')]\nparam()\n```\n",
                "docs/clean.md": '```bash\necho "$1"\n```\n',
                ".shellcheckrc": "disable=SC2086\n",
                "tools/PSScriptAnalyzerSettings.psd1": "@{ ExcludeRules = @('PSAvoidUsingWriteHost') }\n",
                # deployer/render.py holds the one sanctioned header, in Python.
                "deployer/render.py": f'HEADER = "{directive}"\n',
            }
            write_fixture_tree(root, files)
            fix = "; fix the cause instead"
            self.assertEqual(
                [
                    f".shellcheckrc configures ShellCheck{fix}",
                    f"docs/guide.md:5 suppresses a rule with a ShellCheck disable directive{fix}",
                    f"docs/guide.md:10 suppresses a rule with SuppressMessageAttribute{fix}",
                    f"docs/guide.md:15 suppresses a rule with SuppressMessageAttribute{fix}",
                    f"skills/alpha/scripts/combined.bash:1 suppresses a rule with a ShellCheck disable directive{fix}",
                    f"skills/alpha/scripts/listed.ps1:1 suppresses a rule with SuppressMessageAttribute{fix}",
                    f"skills/alpha/scripts/run.ps1:2 suppresses a rule with SuppressMessageAttribute{fix}",
                    f"skills/alpha/scripts/run.sh:3 suppresses a rule with a ShellCheck disable directive{fix}",
                    f"skills/alpha/scripts/short.ps1:1 suppresses a rule with SuppressMessageAttribute{fix}",
                    f"skills/alpha/scripts/wrapped.ps1:2 suppresses a rule with SuppressMessageAttribute{fix}",
                    f"tools/PSScriptAnalyzerSettings.psd1 configures PSScriptAnalyzer{fix}",
                ],
                shell_targets.shell_suppression_problems(root, [root / name for name in files]),
            )

    def test_a_directive_after_code_on_its_line_is_found(self) -> None:
        # ShellCheck reads a directive after `{`, `then`, or `(` on its line as the next command's.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directive = "# shellcheck disable=SC2086"
            files = {
                "skills/alpha/scripts/brace.sh": f"f() {{ {directive}\n  echo $1\n}}\n",
                "skills/alpha/scripts/then.sh": f"if true; then {directive}\n  echo $1\nfi\n",
                "skills/alpha/scripts/subshell.sh": f"( {directive}\n  echo $1\n)\n",
                "skills/alpha/scripts/tight.sh": "(#shellcheck disable=SC2086\n  echo $1\n)\n",
                "docs/guide.md": f"```bash\nif true; then {directive}\n  echo $1\nfi\n```\n",
                # A `#` inside a quoted word opens no comment, but is refused alike, which fails closed.
                "skills/alpha/scripts/quoted.sh": f'echo "{directive}"\n',
                "skills/alpha/scripts/clean.sh": 'f() { # shellcheck shell=bash\n  echo "$1"\n}\n',
            }
            write_fixture_tree(root, files)
            fix = "; fix the cause instead"
            self.assertEqual(
                [
                    f"{name} suppresses a rule with a ShellCheck disable directive{fix}"
                    for name in (
                        "docs/guide.md:2",
                        "skills/alpha/scripts/brace.sh:1",
                        "skills/alpha/scripts/quoted.sh:1",
                        "skills/alpha/scripts/subshell.sh:1",
                        "skills/alpha/scripts/then.sh:1",
                        "skills/alpha/scripts/tight.sh:1",
                    )
                ],
                shell_targets.shell_suppression_problems(root, [root / name for name in files]),
            )

    def test_each_suppression_in_one_text_is_numbered_on_its_own_line(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            files = {
                "skills/alpha/scripts/run.sh": "#!/usr/bin/env bash\n# shellcheck disable=SC2086\necho $1\n\n"
                "# shellcheck disable=SC2034\nx=1\n",
                "docs/guide.md": "Text.\n\n```bash\n# shellcheck disable=SC2086\necho $1\n"
                "# shellcheck disable=SC2034\n```\n",
            }
            write_fixture_tree(root, files)
            fix = "; fix the cause instead"
            self.assertEqual(
                [
                    f"docs/guide.md:4 suppresses a rule with a ShellCheck disable directive{fix}",
                    f"docs/guide.md:6 suppresses a rule with a ShellCheck disable directive{fix}",
                    f"skills/alpha/scripts/run.sh:2 suppresses a rule with a ShellCheck disable directive{fix}",
                    f"skills/alpha/scripts/run.sh:5 suppresses a rule with a ShellCheck disable directive{fix}",
                ],
                shell_targets.shell_suppression_problems(root, [root / name for name in files]),
            )

    def test_the_suppressions_of_a_script_eight_times_as_long_are_found_in_about_eight_times_the_time(self) -> None:
        # Counting each suppression's line from the script's start is quadratic. By `str.count` in C, the probe sees it:
        # this scan reads three characters for each of the script's, the numbering before it read the line starts once
        # about 500 at the smaller size and 4,000 at the larger. By a walk of the line starts in Python, its steps grew
        # 63.5 times for eight times the script, against 7.8 for this scan. The probe reads the script's text as the
        # scan's own reader gives it.
        line = f"# shellcheck disable=SC2086 {'x' * 40}\n"

        def scan(text: str) -> list[str]:
            with mock.patch.object(shell_targets, "_shell_units", return_value=[("shell", 1, text)]):
                return shell_targets.shell_suppression_problems(Path("/r"), [Path("/r/large.sh")])

        assert_steps_in_proportion(scan, line * 1000, line * 8000, 8, derived_bound(7.811, 63.487))
        assert_reads_per_character(scan, line * 8000, 6, [shell_targets], LINE_HELPERS)


# update.sh's three tests as they stood before the presence function, each a FAILED line after a `[ ! -f ]` test.
PRESENCE_REFUSED = """\
#!/usr/bin/env bash
if [ ! -f "$PRIVATE_FOLDER" ]; then
  echo "FAILED no ejryan89-skill-core private_folder.py deployed beside update.sh: $PRIVATE_FOLDER"
  exit 1
fi
if test ! -d "$CLONE"; then
  printf 'FAILED %s\\n' "no clone"
  exit 1
elif [[ ! -e "$CLONE/deploy.py" ]]; then
  { echo "FAILED no deploy.py in $CLONE"; exit 1; }
fi
if [ -s "$LOG" ]; then
  :
else
  echo FAILED
fi
[ -f "$A" ] || { echo "FAILED no $A"; exit 1; }
! [ -L "$B" ] && echo "FAILED no link $B"
f() {
  [ ! -e "$C" ] && echo "FAILED no $C"
}
"""
# The same places read through a presence function, and tests whose False reaches no FAILED line.
PRESENCE_PASSED = """\
#!/usr/bin/env bash
file_presence() {
  [ -f "$1" ] && return 0
  if [ -e "$1" ]; then
    echo "is not a file"
    return 2
  fi
  return 1
}
if ! REASON=$(file_presence "$A"); then
  echo "FAILED $A $REASON"
fi
if [ ! -f "$B" ]; then
  echo "B_MISSING"
fi
if [ -f "$C" ]; then
  echo "FAILED found $C"
fi
[ ! -f "$D" ] || echo "FAILED found $D"
if [ ! -f "$E" -a -d "$F" ]; then
  echo "FAILED compound"
fi
if [ ! -r "$G" ]; then
  echo "FAILED cannot read $G"
fi
echo "CHECKOUT_FAILED"
"""


class ShellPresenceFixtures(unittest.TestCase):
    def problems(self, files: dict[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, files)
            return shell_presence_problems(root, sorted(path for path in root.rglob("*") if path.is_file()))

    def test_a_presence_test_whose_false_reaches_a_failed_line_is_refused(self) -> None:
        script = "skills/alpha/scripts/update.sh"
        found = self.problems({script: PRESENCE_REFUSED})
        self.assertEqual(
            [
                f"{script}:{line} reads a {operator} test's False"
                for line, operator in ((2, "-f"), (6, "-d"), (9, "-e"), (12, "-s"), (17, "-f"), (18, "-L"), (20, "-e"))
            ],
            [problem.split(" as missing")[0] for problem in found],
        )
        self.assertTrue(all("name what is there through one presence function" in problem for problem in found))

    def test_a_presence_function_and_a_test_reaching_no_failed_line_pass(self) -> None:
        self.assertEqual([], self.problems({"skills/alpha/scripts/update.sh": PRESENCE_PASSED}))

    def test_a_presence_test_however_its_program_is_reached_is_refused(self) -> None:
        # Bash runs the same test through each wrapper, by a path, and after assignments, so each is read as the test.
        for command in (
            "builtin test -f x",
            "builtin -- test -f x",
            "builtin [ -f x ]",
            "command test -f x",
            "command -p test -f x",
            "/bin/test -f x",
            "/usr/bin/[ -f x ]",
            "test.exe -f x",
            "env test -f x",
            "env -i FOO=1 test -f x",
            "FOO=1 test -f x",
            "exec test -f x",
            "nice -n 5 timeout 5 test -f x",
            "sudo -u someone test -d x",
            "test ! ! -f x",
            "/usr/bin/env test -f x",
            "/usr/bin/sudo test -f x",
            "env.exe FOO=1 test -f x",
        ):
            with self.subTest(command=command):
                found = self.problems({"skills/alpha/scripts/run.sh": f"{command} || echo FAILED missing\n"})
                self.assertEqual(
                    [f"skills/alpha/scripts/run.sh:1 reads a {'-d' if '-d' in command else '-f'} test's False"],
                    [problem.split(" as missing")[0] for problem in found],
                )

    def test_a_presence_test_whose_program_cannot_be_read_is_refused_never_passed(self) -> None:
        # Each `!` before the operator, and the pipeline's own, turns which of `&&` and `||` the test's False reaches.
        for command, why in (
            ('"$t" -f x ||', "its program is no literal"),
            ("$(command -v test) -f x ] ||", "its program is no literal"),
            ("t*st -f x ||", "its program is no literal"),
            ("env --frobnicate test -f x ||", "env --frobnicate"),
            ("env --frobnicate test ! -f x &&", "env --frobnicate"),
            ('! "$t" -f x &&', "its program is no literal"),
            ("eval test -f x ||", "eval runs its words as a script"),
        ):
            with self.subTest(command=command):
                found = self.problems({"skills/alpha/scripts/run.sh": f"{command} echo FAILED missing\n"})
                self.assertEqual(1, len(found), found)
                self.assertTrue(
                    found[0].startswith(
                        "skills/alpha/scripts/run.sh:1 runs what may be a -f test through a program "
                        "validation cannot read"
                    ),
                    found[0],
                )
                self.assertIn(why, found[0])

    def test_a_command_that_is_no_presence_test_however_it_is_spelled_passes(self) -> None:
        for command in (
            "command -v test",
            "env FOO=1 git status",
            '"$t" --version',
            "env --frobnicate git status",
            "xtest -f x",
            "builtin printf -f x",
        ):
            with self.subTest(command=command):
                self.assertEqual(
                    [], self.problems({"skills/alpha/scripts/run.sh": f"{command} || echo FAILED missing\n"})
                )

    def test_only_a_skill_s_shipped_scripts_are_read(self) -> None:
        self.assertEqual(
            [".claude/skills/local/scripts/run.sh:2", "skills/alpha/scripts/run.bash:2"],
            [
                problem.split(" ")[0]
                for problem in self.problems(
                    {
                        "skills/alpha/scripts/run.bash": PRESENCE_REFUSED,
                        ".claude/skills/local/scripts/run.sh": PRESENCE_REFUSED,
                        "skills/alpha/scripts/test_run.sh": PRESENCE_REFUSED,
                        "tools/run.sh": PRESENCE_REFUSED,
                        "skills/alpha/SKILL.md": f"```bash\n{PRESENCE_REFUSED}```\n",
                    }
                )
                if problem.split(" ")[0].endswith(":2")
            ],
        )

    def test_a_script_that_cannot_be_read_or_is_not_utf_8_is_named_never_passed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, {"skills/alpha/scripts/run.sh": PRESENCE_REFUSED})
            (root / "skills/alpha/scripts/latin.sh").write_bytes(b"echo \xe9\n")
            (root / "skills/alpha/scripts/folder.sh").mkdir()
            found = shell_presence_problems(root, sorted(path for path in root.rglob("*.sh")))
        self.assertEqual(
            [
                "skills/alpha/scripts/folder.sh cannot be read",
                "skills/alpha/scripts/latin.sh is not UTF-8 text, so its presence tests cannot be judged",
            ],
            [problem.split(" (")[0] for problem in found if not problem.startswith("skills/alpha/scripts/run.sh")],
        )

    def test_no_script_to_read_is_a_failure_never_a_pass(self) -> None:
        self.assertEqual(
            ["no skill's Bash script was read, so the shell presence policy could not judge anything"],
            self.problems({"skills/alpha/SKILL.md": "", "tools/run.sh": PRESENCE_REFUSED}),
        )

    def test_a_script_validation_cannot_read_is_named(self) -> None:
        self.assertEqual(
            ["skills/alpha/scripts/run.sh holds Bash validation cannot read"],
            [problem.split(" (")[0] for problem in self.problems({"skills/alpha/scripts/run.sh": "if then\n"})],
        )


# Each Bash 4 form on its own line, numbered as the policy names it.
BASH_4_REFUSED = """\
#!/usr/bin/env bash
upper="${name^^}"
lower=${name,,}
first="${name^}"
quoted="${name@Q}"
declare -A table
local -n target=name
typeset -gl folded
mapfile -t lines < file
builtin readarray rows < file
coproc worker { cat; }
make |& tee log
make &>> log
case "$x" in a) echo a ;& b) echo b ;;& esac
cat <<EOF
${name^^}
EOF
out="$(printf '%s' "${name,,}")"
IFS= mapfile -t lines < file
echo "${!name^^}"
echo "${arr[@]^^}"
echo "${arr[0],,}"
echo "${1^^}"
echo "${@,,}"
echo "${10^^}"
echo "${10@Q}"
"""

# Each GNU-only option on its own line, through a path, a wrapper, and find's action.
GNU_REFUSED = """\
sed -i 's/a/b/' file
sed -Ei '' 's/a/b/' file
sed --in-place 's/a/b/' file
date -d @0
date --date=@0
stat -c %s file
stat --format=%s file
grep -P '\\d' file
grep -oP '\\d' file
xargs -a list echo
cp --preserve=mode a b
mv --no-clobber a b
find . -printf '%p\\n'
find . -fprintf out '%p\\n'
/usr/bin/sed -i 's/a/b/' file
env LC_ALL=C sed -i 's/a/b/' file
xargs sed -i 's/a/b/'
find . -name '*.txt' -exec sed -i 's/a/b/' {} +
xargs -I {} sed -i s/a/b/
sed.exe -i 's/a/b/' file
/usr/bin/env LC_ALL=C sed -i 's/a/b/' file
/usr/bin/sudo -u someone sed -i 's/a/b/' file
stat -c%s file
date -d@0
xargs -a/tmp/list echo
xargs -I{} -a list echo {}
"""

# The same words where Bash reads them as text, and the forms macOS's tools read.
PORTABLE_PASSED = """\
#!/usr/bin/env bash
echo '${name^^}' "|&" "&>>" ';;&'
grep 'x |& y' file
# upper="${name^^}"; sed -i 's/a/b/' file
cat <<'EOF'
${name^^}
coproc worker
EOF
echo coproc
declare -a list
local -r fixed=1
upper=$(printf '%s' "$name" | tr '[:lower:]' '[:upper:]')
sed -i.bak 's/a/b/' file
sed -e 's/i/j/' -n file
gsed -i 's/a/b/' file
date +%s
date -r 0
stat -f %z file
grep -E 'a|b' file
grep -e -P file
xargs -0 echo
cp -p -- a b
mv -f -- a b
find . -name '*.txt' -print
readlink -f file
case "$x" in a) echo a ;; esac
make 2>&1 | tee log
make >> log 2>&1
echo "${#name}" "${name:-,,}"
xargs echo -a x
sed -e -i file
xargs -I {} echo {}
xargs -I{} echo -a {}
stat -f%m file
grep -e^P file
sed -es/i/j/ file
xargs - -a x
echo "${10}" "${#10}" "${10:-,,}"
env --unknown sed -i 's/a/b/' file
"""


class ShellPortabilityFixtures(unittest.TestCase):
    SCRIPT = "skills/alpha/scripts/run.sh"

    def problems(self, files: dict[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, files)
            return shell_portability_problems(root, sorted(path for path in root.rglob("*") if path.is_file()))

    def forms(self, text: str) -> list[str]:
        return [problem.split(", ")[0] for problem in self.problems({self.SCRIPT: text})]

    def test_each_bash_4_form_bash_reads_is_refused_with_its_line(self) -> None:
        self.assertEqual(
            [
                f"{self.SCRIPT}:{line} uses {form}"
                for line, form in (
                    (2, "${name^^}"),
                    (3, "${name,,}"),
                    (4, "${name^}"),
                    (5, "${name@Q}"),
                    (6, "declare -A"),
                    (7, "local -n"),
                    (8, "typeset -gl"),
                    (9, "mapfile"),
                    (10, "readarray"),
                    (11, "coproc"),
                    (12, "|&"),
                    (13, "&>>"),
                    (14, ";&"),
                    (14, ";;&"),
                    (15, "${name^^}"),
                    (18, "${name,,}"),
                    (19, "mapfile"),
                    (20, "${!name^^}"),
                    (21, "${arr[@]^^}"),
                    (22, "${arr[0],,}"),
                    (23, "${1^^}"),
                    (24, "${@,,}"),
                    (25, "${10^^}"),
                    (26, "${10@Q}"),
                )
            ],
            self.forms(BASH_4_REFUSED),
        )
        self.assertTrue(
            all("macOS's /bin/bash 3.2" in problem for problem in self.problems({self.SCRIPT: BASH_4_REFUSED}))
        )

    def test_a_form_in_a_here_document_is_named_at_the_line_of_the_redirection_that_opens_it(self) -> None:
        for feeds, script, line in (
            ("a simple command", "cat <<EOF", 2),
            ("a simple command over two lines", "cat \\\n  <<EOF", 3),
            ("a while loop", "while read -r x; do :; done <<EOF", 2),
            ("a while loop over three lines", "while read -r x; do\n  :\ndone <<EOF", 4),
            ("a for loop", "for x in 1; do cat; done <<EOF", 2),
            ("a group", "{ cat; } <<EOF", 2),
            ("a subshell", "( cat ) <<EOF", 2),
            ("an if", "if true; then\n  cat\nfi <<EOF", 4),
            ("a case", "case x in\n  x) cat ;;\nesac <<EOF", 4),
            ("a function's body", "f() {\n  cat\n} <<EOF", 4),
            ("a loop in a substitution", "y=$(\nwhile read -r x; do :; done <<EOF", 3),
        ):
            closing = "\n)" if script.startswith("y=$(") else ""
            with self.subTest(feeds=feeds):
                self.assertEqual(
                    [f"{self.SCRIPT}:{line} uses ${{name^^}}"],
                    self.forms(f"true\n{script}\n${{name^^}}\nEOF{closing}\n"),
                )

    def test_a_bash_4_operator_in_a_substitution_is_named_at_its_script_line(self) -> None:
        for held, script, line in (
            ("a command substitution", "x=$(make |& tee log)", 3),
            ("one over two lines", "x=$(\nmake |& tee log\n)", 4),
            ("one inside another", "x=$(\ny=$(\nmake |& tee log\n)\n)", 5),
            ("backquotes", "x=`make |& tee log`", 3),
            ("a here-document", "cat <<EOF\n$(make |& tee log)\nEOF", 4),
        ):
            with self.subTest(held=held):
                self.assertEqual([f"{self.SCRIPT}:{line} uses |&"], self.forms(f"true\ntrue\n{script}\n"))

    def test_each_option_only_gnu_s_utilities_read_is_refused_through_a_path_a_wrapper_or_find(self) -> None:
        self.assertEqual(
            [
                f"{self.SCRIPT}:{line} runs {form}"
                for line, form in enumerate(
                    (
                        "sed -i",
                        "sed -Ei",
                        "sed --in-place",
                        "date -d",
                        "date --date",
                        "stat -c",
                        "stat --format",
                        "grep -P",
                        "grep -oP",
                        "xargs -a",
                        "cp --preserve",
                        "mv --no-clobber",
                        "find -printf",
                        "find -fprintf",
                        "sed -i",
                        "sed -i",
                        "sed -i",
                        "sed -i",
                        "sed -i",
                        "sed -i",
                        "sed -i",
                        "sed -i",
                        "stat -c",
                        "date -d",
                        "xargs -a",
                        "xargs -a",
                    ),
                    start=1,
                )
            ],
            self.forms(GNU_REFUSED),
        )
        self.assertTrue(all("macOS's" in problem for problem in self.problems({self.SCRIPT: GNU_REFUSED})))

    def test_quoted_text_comments_a_quoted_here_document_and_forms_macos_reads_pass(self) -> None:
        self.assertEqual([], self.problems({self.SCRIPT: PORTABLE_PASSED}))

    def test_a_script_whose_path_holds_a_space_is_named_with_its_forms_in_line_order(self) -> None:
        script = "skills/alpha/scripts/my run.sh"
        self.assertEqual(
            [f"{script}:1 runs sed -i", f"{script}:2 uses |&", f"{script}:2 uses ${{name^^}}"],
            [
                problem.split(", ")[0]
                for problem in self.problems({script: 'sed -i s/a/b/ file\necho "${name^^}" |& tee log\n'})
            ],
        )

    def test_every_shell_script_but_the_fixtures_is_read_and_no_markdown_fence(self) -> None:
        refused = "make |& tee log\n"
        self.assertEqual(
            [".claude/skills/local/scripts/run.sh:1", "skills/alpha/scripts/test_run.sh:1", "tools/run.bash:1"],
            [
                problem.split(" ")[0]
                for problem in self.problems(
                    {
                        "skills/alpha/scripts/test_run.sh": refused,
                        ".claude/skills/local/scripts/run.sh": refused,
                        "tools/run.bash": refused,
                        "tests/fixtures/scenario/tools/run.sh": refused,
                        "skills/alpha/SKILL.md": f"```bash\n{refused}```\n",
                    }
                )
            ],
        )

    def test_a_script_that_cannot_be_read_is_not_utf_8_or_does_not_parse_is_named_never_passed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, {"skills/alpha/scripts/broken.sh": "if then\n"})
            (root / "skills/alpha/scripts/latin.sh").write_bytes(b"echo \xe9\n")
            (root / "skills/alpha/scripts/folder.sh").mkdir()
            found = shell_portability_problems(root, sorted(root.rglob("*.sh")))
        self.assertEqual(
            [
                "skills/alpha/scripts/broken.sh holds Bash validation cannot read",
                "skills/alpha/scripts/folder.sh cannot be read",
                "skills/alpha/scripts/latin.sh is not UTF-8 text, so its Bash cannot be judged",
            ],
            [problem.split(" (")[0] for problem in found],
        )

    def test_no_script_to_read_is_a_failure_never_a_pass(self) -> None:
        self.assertEqual(
            ["no shell script was read, so the macOS shell portability policy could not judge anything"],
            self.problems({"skills/alpha/SKILL.md": "", "tests/fixtures/run.sh": "make |& tee log\n"}),
        )


class ProgramEndingFixtures(unittest.TestCase):
    """Each program a shell or analyzer job starts is recognized when it is ended before its first line of output."""

    BASH = "C:/Program Files/Git/bin/bash.exe"
    SHELLCHECK = "C:/tools/shell check/shellcheck.exe"
    SCRIPTS = ("skills/alpha/scripts/a.sh", "skills/alpha/scripts/b.sh", "skills/alpha/scripts/c.sh")

    def static_shell_check(self, statuses: dict[int, Finished], shellcheck: str | None = SHELLCHECK) -> list[list[str]]:
        """Run the static shell checks over SCRIPTS, each start ending as statuses gives by its index, else with 0."""
        started: list[list[str]] = []
        self.environments: list[Any] = []

        def run(arguments: list[str], *_: object, **options: object) -> Finished:
            started.append(arguments)
            self.environments.append(options.get("env"))
            return statuses.get(len(started) - 1, Finished(0, b"", b""))

        with (
            mock.patch.object(
                shell_targets, "shell_script_targets", return_value=[REPOSITORY_ROOT / name for name in self.SCRIPTS]
            ),
            mock.patch.object(shell_targets, "find_git_bash", return_value=self.BASH),
            mock.patch.object(shell_targets, "find_shellcheck", return_value=shellcheck),
            mock.patch.object(job_pool, "run_bounded", side_effect=run),
        ):
            shell_targets.static_shell_check()
        return started

    def test_each_syntax_check_and_shellcheck_start_as_their_own_programs(self) -> None:
        self.assertEqual(
            [
                *([self.BASH, "-n", name] for name in self.SCRIPTS),
                [self.SHELLCHECK, "--norc", "--severity=warning", *self.SCRIPTS],
            ],
            self.static_shell_check({}),
            "no shell above a check, whose status a Bash above it would read as exit 0 when Windows ends it",
        )

    def test_shellcheck_reads_no_rc_file_and_no_shellcheck_opts(self) -> None:
        with mock.patch.dict(os.environ, {"SHELLCHECK_OPTS": "--exclude=SC2086"}):
            started = self.static_shell_check({})
        self.assertEqual("--norc", started[-1][1])
        self.assertEqual("", self.environments[-1]["SHELLCHECK_OPTS"])

    # The status is the one Windows set on a Git Bash before it printed anything; the fixtures read it as Windows does,
    # on every platform, and test_platform_support holds how a signal ends a process elsewhere. A Bash above the check
    # read that end as exit 0 and `set -e` went on, so the script was never parsed and the checks passed.
    @mock.patch.object(platform_support, "WINDOWS", True)
    def test_a_syntax_check_windows_ends_fails_the_checks_and_names_the_status_and_the_script(self) -> None:
        with self.assertRaises(Terminated) as raised:
            self.static_shell_check({1: Finished(2_147_483_652, b"", b"")})
        self.assertEqual(
            "bash.exe was ended with status 0x80000004 before its first line of output: "
            f"{self.BASH} -n {self.SCRIPTS[1]}",
            str(raised.exception),
        )

    @mock.patch.object(platform_support, "WINDOWS", True)
    def test_a_check_ended_after_its_output_began_or_shellcheck_ended_fails_the_checks(self) -> None:
        with self.assertRaises(AssertionError) as raised:
            self.static_shell_check({0: Finished(2_147_483_652, b"", b"partial\n")})
        self.assertIn(
            f"(status 0x80000004, ended after its output began): {self.BASH} -n {self.SCRIPTS[0]}",
            str(raised.exception),
        )
        with self.assertRaises(Terminated) as ended:
            self.static_shell_check({len(self.SCRIPTS): Finished(2_147_483_652, b"", b"")})
        self.assertTrue(str(ended.exception).startswith("shellcheck.exe was ended with status 0x80000004"))

    def test_a_failed_syntax_check_stops_the_checks_and_shellcheck_missing_fails_before_any_start(self) -> None:
        with self.assertRaises(AssertionError) as raised:
            self.static_shell_check({1: Finished(2, b"", b"syntax error near unexpected token\n")})
        self.assertIn(f"Command failed with exit code 2: {self.BASH} -n {self.SCRIPTS[1]}", str(raised.exception))
        self.assertIn("syntax error near unexpected token", str(raised.exception))
        with self.assertRaises(AssertionError) as missing:
            self.assertEqual([], self.static_shell_check({}, shellcheck=None))
        self.assertTrue(str(missing.exception).startswith("ShellCheck was not found: "))

    # A Bash suite is Git Bash's own program, so the status Windows ended it with is the one the runner reads.
    @mock.patch.object(platform_support, "WINDOWS", True)
    def test_a_bash_suite_starts_with_no_shell_above_it_and_its_ending_names_the_status(self) -> None:
        bash = "C:/Program Files/Git/bin/bash.exe"
        started: list[list[str]] = []

        def ended(arguments: list[str], *_: object, **__: object) -> Finished:
            started.append(arguments)
            return Finished(2_147_483_652, b"START suite.sh 7\n", b"")

        with (
            mock.patch.object(shell_targets, "find_git_bash", return_value=bash),
            mock.patch.object(job_pool, "run_bounded", side_effect=ended),
            self.assertRaises(AssertionError) as raised,
        ):
            shell_targets.run_bash_suite("skills/alpha/scripts/test_alpha.sh")
        self.assertEqual([[bash, "skills/alpha/scripts/test_alpha.sh"]], started)
        self.assertIn("(status 0x80000004, ended after its output began)", str(raised.exception))

    # A Git Bash that Windows ends reaches a Bash above it as exit 0 or as the status's low byte, 4, which hid the
    # endings CI legs met; this suite ends its own bash through Windows with the status a CI runner ended one with.
    @unittest.skipUnless(sys.platform == "win32", "only Windows ends a process with a status of its choosing")
    def test_a_bash_suite_that_windows_ends_is_named_with_the_status_windows_set(self) -> None:
        python = platform_support.to_shell_path(sys.executable)
        ending = (
            "import ctypes, sys; k = ctypes.windll.kernel32; k.OpenProcess.restype = ctypes.c_void_p; "
            "k.TerminateProcess(ctypes.c_void_p(k.OpenProcess(1, False, int(sys.argv[1]))), ctypes.c_uint(0x80000004))"
        )
        with tempfile.TemporaryDirectory() as temporary:
            suite = Path(temporary) / "test_ended.sh"
            suite.write_text(
                f"echo started\n'{python}' -c '{ending}' \"$(</proc/$$/winpid)\"\nsleep 5\necho 'not ended'\n",
                encoding="utf-8",
            )
            with self.assertRaises(AssertionError) as raised:
                shell_targets.run_bash_suite(platform_support.to_shell_path(str(suite)))
        self.assertIn("(status 0x80000004, ended after its output began)", str(raised.exception))
        self.assertIn("started", str(raised.exception))
        self.assertNotIn("not ended", str(raised.exception))

    # The status is the one Windows set on Git Bash before it printed anything; the fixtures read it as Windows does, on
    # every platform, and test_platform_support holds how a signal ends a process elsewhere.
    @mock.patch.object(platform_support, "WINDOWS", True)
    def test_the_analyzer_and_markdown_shellcheck_report_an_ending_before_output(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "tools").mkdir()
            (root / "tools" / "run.ps1").write_text("Get-Date\n", encoding="utf-8")
            (root / "docs").mkdir()
            (root / "docs" / "guide.md").write_text("```bash\necho 'hello'\n```\n", encoding="utf-8")
            files = [root / "tools" / "run.ps1", root / "docs" / "guide.md"]
            with (
                mock.patch.object(shell_targets, "find_psscriptanalyzer", return_value="C:/m/PSScriptAnalyzer.psd1"),
                mock.patch.object(toolchain, "find_powershell", return_value="C:/tools/pwsh.exe"),
                mock.patch.object(shell_targets, "find_shellcheck", return_value="C:/tools/shellcheck.exe"),
                mock.patch.object(
                    toolchain, "program_output", return_value=platform_support.ToolResult(2_147_483_652, "")
                ),
            ):
                for check, program in ((script_analyzer_check, "pwsh.exe"), (markdown_shell_check, "shellcheck.exe")):
                    with self.subTest(program=program), self.assertRaises(Terminated) as raised:
                        check(root, files)
                    self.assertTrue(
                        str(raised.exception).startswith(
                            f"{program} was ended with status 0x80000004 before its first line of output: C:/tools/"
                        )
                    )
            # Output before the ending is the program's own report, a failed check as before.
            with (
                mock.patch.object(shell_targets, "find_shellcheck", return_value="C:/tools/shellcheck.exe"),
                mock.patch.object(
                    toolchain, "program_output", return_value=platform_support.ToolResult(2_147_483_652, "partial\n")
                ),
                self.assertRaises(AssertionError),
            ):
                markdown_shell_check(root, files)


# A policy whose own filter keeps nothing of its listing says it could judge nothing, rather than passing as a clean
# listing does; the file each row lists is one its policy's filter leaves out, and None lists nothing.
@pytest.mark.parametrize(
    ("policy", "kept_out", "line"),
    [
        pytest.param(
            shell_targets.unclosed_fence_problems,
            "tests/fixtures/notes.md",
            "no Markdown file outside tests/fixtures was read, so the unclosed fence policy could not judge anything",
            id="unclosed fence",
        ),
        pytest.param(
            shell_targets.unknown_fence_label_problems,
            "tests/fixtures/notes.md",
            "no Markdown file outside tests/fixtures was read, so the unknown fence label policy could not judge "
            "anything",
            id="unknown fence label",
        ),
        pytest.param(
            shell_targets.shell_suppression_problems,
            "tools/tool.py",
            "no shell, PowerShell, or Markdown file or shell check configuration was read, so the shell suppression "
            "policy could not judge anything",
            id="shell suppression",
        ),
    ],
)
def test_a_policy_whose_filter_keeps_nothing_of_its_listing_says_so(
    policy: Callable[[Path, list[Path]], list[str]], kept_out: str | None, line: str, tmp_path: Path
) -> None:
    if kept_out is not None:
        write_fixture_tree(tmp_path, {kept_out: "x = 1\n"})
    assert policy(tmp_path, [] if kept_out is None else [tmp_path / kept_out]) == [line]


# Each file a row writes is one its policy's own filter leaves out.
@pytest.mark.parametrize(
    ("policy", "left_out", "line"),
    [
        pytest.param(
            shell_token_problems,
            ("skills/alpha/scripts/run.py", "skills/alpha/table.json", "docs/guide.md"),
            "no shipped shell script or Markdown was read, so the shell token policy could not judge anything",
            id="shell token",
        ),
        pytest.param(
            interpreter_problems,
            ("skills/alpha/scripts/run.py", "docs/guide.md"),
            "no shipped skill's Markdown was read, so the interpreter policy could not judge anything",
            id="interpreter",
        ),
    ],
)
def test_a_policy_that_walks_the_repository_and_keeps_none_of_its_files_says_so(
    policy: Callable[[Path], list[str]], left_out: tuple[str, ...], line: str, tmp_path: Path
) -> None:
    write_fixture_tree(tmp_path, dict.fromkeys(left_out, "x = 1\n"))
    assert policy(tmp_path) == [line]
