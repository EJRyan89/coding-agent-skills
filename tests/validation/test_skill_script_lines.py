"""Fixture tests for where tests/validation/skill_scripts.py's readers end a line: each splits a file as the program
that reads it does, Bash at LF alone, PowerShell, CommonMark, and Python at CR, LF, and CRLF, and none at a line
separator or a form feed."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import skill_scripts
from skill_scripts import gh_filter_problems, script_contract_problems
from test_steps_in_proportion import assert_steps_in_proportion, derived_bound
from test_text_reading import LINE_HELPERS, assert_reads_per_character
from validation_support import write_fixture_tree


def test_a_bash_script_s_exit_is_numbered_where_bash_ends_its_line(tmp_path: Path) -> None:
    # Bash ends a line at LF alone, so a line separator inside a quoted word leaves the exit on line 2.
    write_fixture_tree(
        tmp_path,
        {"skills/alpha/SKILL.md": "# alpha\n", "skills/alpha/scripts/tool.sh": "echo 'a\u2028b'\nexit 3\n"},
        newline="\n",
    )
    doc = '"Script results" in docs/adding-a-skill.md'
    assert script_contract_problems(tmp_path) == [
        f"skills/alpha/scripts/tool.sh:2 exits 3; scripts exit only 0, 1, or 2; see {doc}"
    ]


def test_a_script_s_lines_end_where_its_shell_ends_one() -> None:
    # Bash ends a line at LF alone, as the grammar counts it; PowerShell at CR, LF, or CRLF; neither at U+2028.
    problems = skill_scripts._bash_temporary_problems("make.sh", "echo 'a\u2028b\rc'\r\nD=$(mktemp)\n")
    assert [problem.partition(" ")[0] for problem in problems] == ["make.sh:2:"]
    assert skill_scripts._code_lines("a\u2028b\rc\r\nd\n") == [(1, "a\u2028b"), (2, "c"), (3, "d")]


def test_a_fence_is_found_where_commonmark_ends_a_line() -> None:
    # A line separator ends no line, so the text before it and the opener after it are one line of prose.
    assert skill_scripts._fences("intro\u2028```bash\necho no\n", "shell") == []
    assert skill_scripts._fences("intro\r```bash\recho yes\r```\r", "shell") == ["echo yes"]


def test_a_fence_s_lines_are_its_content_as_commonmark_gives_it() -> None:
    # A list item's fence loses the item's indentation, so its here-document closes at its delimiter.
    markdown = "1. Run:\n\n   ```bash\n   cat <<EOF\n     body\n   EOF\n   git push\n   ```\n"
    assert skill_scripts._fences(markdown, "shell") == ["cat <<EOF\n  body\nEOF\ngit push"]


def test_a_sanction_s_lines_are_numbered_as_python_numbers_them() -> None:
    # Python ends no line at a form feed, so the sanction is line 2 and its reason names no script that runs.
    source = 'X = "\x0c"\nDUPLICATION_ALLOWED = {"a": "see /beta/scripts/other.py"}\nUSED = "/beta/scripts/used.py"\n'
    assert skill_scripts._references(source, True) == frozenset({"used"})


def test_a_bash_script_s_lone_cr_ends_no_line(tmp_path: Path) -> None:
    # Bash reads a CR as part of its line, so the exit after it is in the comment, and the backslash before a CRLF
    # continues nothing, so the --jq after it is a command of its own, not gh's.
    write_fixture_tree(
        tmp_path,
        {
            "skills/alpha/SKILL.md": "# alpha\n",
            "skills/alpha/scripts/tool.sh": "#!/usr/bin/env bash\n# a note\rexit 3\nexit 0\n",
            "skills/alpha/scripts/query.sh": "gh pr list \\\r\n  --jq .x\n",
        },
        # Written as each byte stands, as a checkout holds an LF-ended script, so each CR is the test's own.
        newline="\n",
    )
    assert script_contract_problems(tmp_path) == []
    assert gh_filter_problems(tmp_path) == []


def test_a_text_naming_the_temporary_directory_is_noted_on_each_line_counting_lf_alone() -> None:
    # The text starts on line 5; a CR alone starts no line, as Bash reads the script, and each line keeps the first
    # text on it that names the temporary directory.
    bash = skill_scripts._TemporaryBash("")
    bash.name("a\r$TMPDIR\n\n${TMP}/x /tmp\r\nb $TEMP", 5)
    assert bash.named == {5: "$TMPDIR", 7: "${TMP", 8: "$TEMP"}


def test_a_text_naming_the_temporary_directory_eight_times_as_long_is_noted_in_about_eight_times_the_time() -> None:
    # Counting each place's line from the text's start is quadratic: by `str.count` in C, which the probe sees at five
    # characters read for each of the text's here, and the numbering before it read the line starts once at 503 and
    # 4,003; by a walk of the line starts in Python, whose steps grew 63.2 times for eight times the text, against 8.0
    # for this reading.
    def name(text: str) -> None:
        skill_scripts._TemporaryBash("").name(text, 1)

    line = f"echo {'x' * 40} $TMPDIR\n"
    assert_steps_in_proportion(name, line * 1000, line * 8000, 8, derived_bound(7.959, 63.167))
    assert_reads_per_character(name, line * 8000, 10, [skill_scripts], LINE_HELPERS)
