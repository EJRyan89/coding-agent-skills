"""Regression tests for platform_siblings.py, which lists the branches and sentences that cover every platform but
Windows and name Linux alone. Every test writes its own files under a temporary folder, so it holds on every
platform."""

from __future__ import annotations

import errno
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import NoReturn

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "skills" / "ejryan89-skill-core" / "scripts"))

import file_presence
import platform_siblings
from git_client import GitClient, GitError


def facts(root: Path, files: dict[str, str | bytes], names: Sequence[str] | None = None) -> list[tuple[str, ...]]:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
            path.write_text(text, encoding="utf-8", newline="\n")
    return platform_siblings.listing(root, list(files) if names is None else names, lambda: list(files))


BRANCHES = """\
import sys

import platform_support

if sys.platform == "win32":
    HINT = "winget install poppler"
else:
    HINT = "install the distribution's package"

if sys.platform != "win32":
    # Linux keeps it under /proc/.
    SOURCE = "/proc/self/status"

TOOL = "explorer" if platform_support.WINDOWS else "xdg-open"

if not platform_support.WINDOWS:
    START = "systemctl --user start agent"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX only")
def test_listing():
    assert run(["apt-get", "install"])
"""

EXEMPT = """\
import os
import sys

if sys.platform == "win32":
    NOTE = "Linux readers take the other branch"
elif sys.platform == "darwin":
    NOTE = "brew install poppler"
else:
    NOTE = "apt install poppler-utils"

if os.name != "nt":
    NOTE = "on macOS and Linux run python3"

if sys.platform == "linux":
    NOTE = "Linux alone"

if VERBOSE:
    NOTE = "the distribution's package"


@pytest.mark.skipUnless(sys.platform == "win32", reason="Windows only")
def test_windows():
    assert "Linux" not in run()
"""


def test_each_branch_that_covers_every_platform_but_windows_and_names_linux_alone_is_listed(tmp_path: Path) -> None:
    assert facts(tmp_path, {"tool.py": BRANCHES}) == [
        ("LINUX_ONLY", "tool.py:8-8", "branch", "else of sys.platform == 'win32'", "distribution's"),
        ("LINUX_ONLY", "tool.py:11-12", "branch", "sys.platform != 'win32'", "Linux, /proc/"),
        ("LINUX_ONLY", "tool.py:14-14", "branch", "else of platform_support.WINDOWS", "xdg-open"),
        ("LINUX_ONLY", "tool.py:17-17", "branch", "not platform_support.WINDOWS", "systemctl"),
        ("LINUX_ONLY", "tool.py:20-22", "branch", "skipif sys.platform == 'win32'", "apt-get"),
    ]


def test_a_macos_arm_a_branch_naming_macos_a_linux_test_and_a_windows_branch_are_left(tmp_path: Path) -> None:
    assert facts(tmp_path, {"tool.py": EXEMPT}) == [("NOTHING_PAIRED",)]


STARTSWITH = """\
import sys

if sys.platform.startswith("win"):
    OPEN = "start"
else:
    OPEN = "xdg-open"

if sys.platform.startswith("lin"):
    OPEN = "xdg-open"
else:
    OPEN = "the Linux fallback"
"""


def test_a_platform_prefix_windows_holds_is_a_windows_test_and_one_it_does_not_hold_is_none(tmp_path: Path) -> None:
    assert facts(tmp_path, {"tool.py": STARTSWITH}) == [
        ("LINUX_ONLY", "tool.py:6-6", "branch", "else of sys.platform.startswith('win')", "xdg-open"),
    ]


CHAINED = """\
import sys

if sys.platform == "win32":
    HOME = "USERPROFILE"
elif VERBOSE:
    HOME = "the Linux home"
else:
    HOME = "HOME"
"""


def test_an_elif_that_tests_no_platform_opens_the_else_of_a_windows_test(tmp_path: Path) -> None:
    assert facts(tmp_path, {"tool.py": CHAINED}) == [
        ("LINUX_ONLY", "tool.py:5-8", "branch", "else of sys.platform == 'win32'", "Linux"),
    ]


EXPRESSION = """\
import sys

OPEN = (
    "xdg-open"
    if sys.platform != "win32"
    else "explorer"
)

if sys.platform == "win32":
    NOTE = "Linux readers never get here"
"""


def test_a_conditional_expression_holding_off_windows_is_its_body_and_a_windows_if_with_no_else_is_none(
    tmp_path: Path,
) -> None:
    assert facts(tmp_path, {"tool.py": EXPRESSION}) == [
        ("LINUX_ONLY", "tool.py:4-4", "branch", "sys.platform != 'win32'", "xdg-open"),
    ]


MACOS_ELIF = """\
import sys

import platform_support

if sys.platform == "win32":
    NOTE = "winget"
elif sys.platform == "darwin":
    NOTE = "x"
else:
    NOTE = "apt install y"

if WINDOWS:
    NOTE = "winget"
elif MACOS:
    NOTE = "x"
else:
    NOTE = "apt install y"

if platform_support.WINDOWS:
    NOTE = "winget"
elif platform_support.MACOS:
    NOTE = "x"
else:
    NOTE = "apt install y"
"""


def test_an_elif_testing_macos_exempts_its_else_even_where_no_arm_names_macos(tmp_path: Path) -> None:
    assert facts(tmp_path, {"tool.py": MACOS_ELIF}) == [("NOTHING_PAIRED",)]


DECORATED = """\
import os
import sys
import unittest

import pytest


@pytest.mark.skipUnless(sys.platform != "win32", reason="POSIX only")
def test_status():
    assert read("/proc/self/status")


@unittest.skipIf(os.name == "nt", "POSIX only")
class ServiceTest(unittest.TestCase):
    def test_start(self):
        assert run(["systemctl", "start"])


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX only")
async def test_open():
    await run(["xdg-open"])
"""


def test_a_skip_unless_off_windows_a_skipped_class_and_a_skipped_coroutine_are_listed(tmp_path: Path) -> None:
    assert facts(tmp_path, {"test_tool.py": DECORATED}) == [
        ("LINUX_ONLY", "test_tool.py:8-10", "branch", "skipUnless sys.platform != 'win32'", "/proc/"),
        ("LINUX_ONLY", "test_tool.py:13-16", "branch", "skipIf os.name == 'nt'", "systemctl"),
        ("LINUX_ONLY", "test_tool.py:19-21", "branch", "skipif sys.platform == 'win32'", "xdg-open"),
    ]


def test_a_named_file_that_is_neither_python_nor_markdown_pairs_nothing(tmp_path: Path) -> None:
    files: dict[str, str | bytes] = {"tools/run.sh": "echo on Linux, with Windows aside, run python3\n"}
    assert facts(tmp_path, files, names=["tools/run.sh"]) == [("NOTHING_PAIRED",)]


MARKDOWN = """\
# Guide

On Windows, run `python`; on Linux, run this and the other commands as `python3`.

On Linux the temporary directory is /tmp when TMPDIR is unset.

On Windows the hint names WinGet, and on Linux it names the Xpdf tools. On macOS it names Homebrew.

- Install it (on Linux, the interpreter is `~/.venvs/x/bin/python`).

```bash
# on Linux, with Windows aside, run python3
```

<!-- on Linux, unlike Windows, run python3 -->

For Linux, read /proc/ where Windows has none.

The `Validation on Linux` job runs beside the Windows legs.

On Linux it reads HOME. On Windows it reads USERPROFILE.
"""


def test_a_sentence_naming_linux_alone_where_its_paragraph_names_windows_or_a_command_is_listed(
    tmp_path: Path,
) -> None:
    assert facts(tmp_path, {"guide.md": MARKDOWN}) == [
        (
            "LINUX_ONLY",
            "guide.md:3",
            "sentence",
            "on Linux",
            "on Linux, run this and the other commands as `python3`.",
        ),
        (
            "LINUX_ONLY",
            "guide.md:9",
            "sentence",
            "on Linux",
            "Install it (on Linux, the interpreter is `~/.venvs/x/bin/python`).",
        ),
        (
            "LINUX_ONLY",
            "guide.md:17",
            "sentence",
            "For Linux, /proc/",
            "For Linux, read /proc/ where Windows has none.",
        ),
    ]


def test_with_no_path_every_tracked_python_and_markdown_file_is_read_but_the_fixtures_and_the_release_record(
    tmp_path: Path,
) -> None:
    files: dict[str, str | bytes] = {
        "tools/run.py": BRANCHES.split("\nif sys.platform != ")[0] + "\n",
        "tests/fixtures/scenario/run.py": BRANCHES,
        "docs/upgrade-notes.md": MARKDOWN,
        "docs/guide.md": "On Windows use `python`, on Linux `python3`.\n",
        "tools/run.sh": "echo on Linux, with Windows aside, run python3\n",
    }
    assert [fact[1] for fact in facts(tmp_path, files, names=[])] == ["docs/guide.md:1", "tools/run.py:8-8"]
    assert [fact[1] for fact in facts(tmp_path, files, names=["tests/fixtures/scenario/run.py"])][:1] == [
        "tests/fixtures/scenario/run.py:8-8"
    ]


def test_with_no_path_and_no_listing_given_the_files_git_tracks_at_the_root_are_read(tmp_path: Path) -> None:
    # The untracked note names Linux as the tracked ones do, so a listing of more than git's tracked files shows.
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "run.py").write_text(BRANCHES.split("\nif sys.platform != ")[0] + "\n", encoding="utf-8")
    (tmp_path / "guide.md").write_text("On Windows use `python`, on Linux `python3`.\n", encoding="utf-8")
    git = GitClient()
    git.output(["init", "--quiet"], directory=tmp_path)
    git.output(["add", "--all"], directory=tmp_path)
    (tmp_path / "untracked.md").write_text("On Windows use `python`, on Linux `python3`.\n", encoding="utf-8")
    assert [fact[1] for fact in platform_siblings.listing(tmp_path, [])] == ["guide.md:1", "tools/run.py:8-8"]


def test_a_file_that_is_not_utf_8_or_python_that_does_not_parse_is_named_unread(tmp_path: Path) -> None:
    found = facts(tmp_path, {"latin.md": b"on Linux \xe9\n", "broken.py": "if :\n"})
    assert [fact[:2] for fact in found] == [("UNREAD", "latin.md"), ("UNREAD", "broken.py")]


def test_main_prints_one_tab_separated_fact_a_line_and_exits_0(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "tool.py").write_text(BRANCHES, encoding="utf-8")
    assert platform_siblings.main(["tool.py"], tmp_path, lambda: ["tool.py"]) == 0
    printed = capsys.readouterr().out.splitlines()
    assert printed[0] == "LINUX_ONLY\ttool.py:8-8\tbranch\telse of sys.platform == 'win32'\tdistribution's"
    assert len(printed) == 5


def test_a_refused_path_or_one_that_is_not_a_file_ends_with_failed_and_exit_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "folder").mkdir()
    assert platform_siblings.main(["../outside.py"], tmp_path, list) == 1
    assert capsys.readouterr().out.startswith("FAILED\t../outside.py is refused")
    assert platform_siblings.main(["folder"], tmp_path, list) == 1
    assert capsys.readouterr().out == "FAILED\tfolder is not a file\n"


def test_a_path_not_there_is_failed_since_nothing_is_written_to_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert platform_siblings.main(["new.py"], tmp_path, list) == 1
    assert capsys.readouterr().out == "FAILED\tnew.py is not there\n"


def test_a_path_that_cannot_be_examined_or_read_ends_with_failed_and_exit_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "tool.py").write_text("x = 1\n", encoding="utf-8")
    error = PermissionError(errno.EACCES, "refused by the test")

    def refuse(*_args: object, **_kwargs: object) -> NoReturn:
        raise error

    with monkeypatch.context() as patch:
        patch.setattr(file_presence, "is_present", refuse)
        assert platform_siblings.main(["tool.py"], tmp_path, lambda: ["tool.py"]) == 1
    assert capsys.readouterr().out == f"FAILED\ttool.py cannot be examined: {error.strerror}\n"
    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_text", refuse)
        assert platform_siblings.main(["tool.py"], tmp_path, lambda: ["tool.py"]) == 1
    assert capsys.readouterr().out == f"FAILED\ttool.py cannot be read: {error.strerror}\n"


def test_a_tracked_file_gone_from_the_working_tree_is_skipped_by_the_sweep_and_failed_when_named(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "guide.md").write_text("On Windows use `python`, on Linux `python3`.\n", encoding="utf-8")
    tracked = ["docs/gone.md", "docs/guide.md", "tools/gone.py"]
    assert [fact[1] for fact in platform_siblings.listing(tmp_path, [], lambda: tracked)] == ["docs/guide.md:1"]
    assert platform_siblings.main(["docs/gone.md"], tmp_path, lambda: tracked) == 1
    assert capsys.readouterr().out == "FAILED\tdocs/gone.md is not there\n"


def test_a_path_naming_a_tracked_file_in_another_unicode_form_is_failed_as_the_patterns_lister_refuses_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    composed = "docs/caf\u00e9.md"
    (tmp_path / "docs").mkdir()
    (tmp_path / composed).write_text("On Linux, run it.\n", encoding="utf-8")
    decomposed = "docs/cafe\u0301.md"
    assert platform_siblings.main([decomposed], tmp_path, lambda: [composed]) == 1
    assert capsys.readouterr().out == (
        f"FAILED\t{decomposed} is refused: it names the tracked file {composed} in another case or Unicode form;"
        " give that\n"
    )


def test_the_tracked_files_are_listed_once_however_many_paths_are_given(tmp_path: Path) -> None:
    calls: list[int] = []

    def tracked() -> list[str]:
        calls.append(1)
        return ["a.md", "b.md"]

    for name in ("a.md", "b.md"):
        (tmp_path / name).write_text("Nothing here.\n", encoding="utf-8")
    assert platform_siblings.listing(tmp_path, ["a.md", "b.md"], tracked) == [("NOTHING_PAIRED",)]
    assert calls == [1]


def test_git_s_failure_to_list_the_files_ends_with_failed(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def refuse() -> list[str]:
        raise GitError("not a git repository")

    assert platform_siblings.main([], tmp_path, refuse) == 1
    assert capsys.readouterr().out == "FAILED\tgit cannot list the repository's files: not a git repository\n"


def test_a_sentence_after_a_comment_over_several_lines_keeps_its_line_and_nothing_inside_the_comment_is_listed(
    tmp_path: Path,
) -> None:
    # The comment is kept as the line ends it holds, so a fact after it names the line the file has.
    guide = (
        "# Guide\n\n<!--\nFor Linux, read /sys/ where Windows has none.\n-->\n\n"
        "For Linux, read /proc/ where Windows has none.\n"
    )
    assert facts(tmp_path, {"guide.md": guide}) == [
        (
            "LINUX_ONLY",
            "guide.md:7",
            "sentence",
            "For Linux, /proc/",
            "For Linux, read /proc/ where Windows has none.",
        ),
    ]


def test_a_comment_opener_and_closer_that_code_spans_show_hide_nothing_between_them(tmp_path: Path) -> None:
    # GitHub shows a `<!--` in a code span as text, so the sentence after it is read, as hidden_comments reads one.
    guide = "Open a comment with `<!--`.\n\nFor Linux, read /proc/ where Windows has none.\n\nClose it with `-->`.\n"
    assert facts(tmp_path, {"guide.md": guide}) == [
        (
            "LINUX_ONLY",
            "guide.md:3",
            "sentence",
            "For Linux, /proc/",
            "For Linux, read /proc/ where Windows has none.",
        ),
    ]
