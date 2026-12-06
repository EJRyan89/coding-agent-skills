"""Regression suite for the private-name scan in docs/releasing.md's "Before tagging": its documented command is run
with Bash, Git Bash on Windows, in a throwaway repository against fixture term lists, and must scan a list it reads
whole and refuse, with tools/context_probe.py's wording, one it would not: a missing list, one that starts with a
byte-order mark, and one that holds no term."""

from __future__ import annotations

import sys
import tempfile
import textwrap
from collections.abc import Iterator
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

from markdown_sections import find_fences

from deployer import platform_support
from tools import context_probe

RELEASING = Path(__file__).resolve().parents[2] / "docs" / "releasing.md"
PLACEHOLDER = "<list>"
# Fixture terms only: the tracked file holds the first, and no list here is a real one.
TRACKED = "alpha beta\ngamma\n"
HIT = "f.txt:1:alpha beta"
MARK = b"\xef\xbb\xbf"
BYTE_ORDER_MARK = (
    "starts with a byte-order mark, which the scan would read as part of its first term; save it without one"
)
NOT_A_FILE = "is not a file"
NO_TERM = "holds no term"


def scan_command() -> str:
    """The fenced command of "Before tagging"'s private-name scan step, as a reader copies it."""
    text = RELEASING.read_text(encoding="utf-8")
    before_tagging = text.split("\n## Before tagging\n", 1)[1].split("\n## ", 1)[0]
    step = before_tagging[before_tagging.index("**Private-name scan.**") :]
    lines = step.splitlines()
    fence = find_fences(lines)[0]
    assert fence.closer is not None
    return textwrap.dedent("\n".join(lines[fence.opener + 1 : fence.closer]))


@pytest.fixture
def workspace() -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix="releasing-scan.") as folder:
        root = Path(folder)
        repository = root / "repository"
        repository.mkdir()
        (repository / "f.txt").write_bytes(TRACKED.encode("utf-8"))
        result = platform_support.run_tool(["git", "-C", str(repository), "init", "-q", "."], separate_errors=True)
        assert result.returncode == 0, result.errors
        result = platform_support.run_tool(["git", "-C", str(repository), "add", "f.txt"], separate_errors=True)
        assert result.returncode == 0, result.errors
        yield root


def run_scan(root: Path, listed: Path) -> list[str]:
    """What the documented command prints, run from the repository with `listed` in place of its placeholder."""
    bash = platform_support.find_bash()
    assert bash is not None, f"{platform_support.BASH_MISSING} Bash runs the release procedure's scan"
    command = scan_command()
    assert f"'{PLACEHOLDER}'" in command
    script = 'cd "$1" || exit 2\n' + command.replace(f"'{PLACEHOLDER}'", '"$2"').replace(PLACEHOLDER, "$2")
    result = platform_support.run_tool(
        [
            bash,
            "-c",
            script,
            "scan",
            platform_support.normalize(root / "repository"),
            platform_support.normalize(listed),
        ]
    )
    return result.output.splitlines()


def refusal(listed: Path, reason: str) -> list[str]:
    return [f"FAILED the private-term list at {platform_support.normalize(listed)} {reason}"]


def write_list(root: Path, content: bytes) -> Path:
    listed = root / "terms.txt"
    listed.write_bytes(content)
    return listed


@pytest.mark.parametrize(
    "content", [b"alpha\n", b"alpha\r\n", b"\nalpha\n\n", b"alpha"], ids=["lf", "crlf", "blank-lines", "no-newline"]
)
def test_a_list_read_whole_is_scanned_and_its_term_found(workspace: Path, content: bytes) -> None:
    assert run_scan(workspace, write_list(workspace, content)) == [HIT]


def test_a_list_whose_term_the_tree_does_not_hold_finds_nothing(workspace: Path) -> None:
    assert run_scan(workspace, write_list(workspace, b"delta\n")) == []


@pytest.mark.parametrize(
    "content", [MARK + b"alpha\n", MARK, MARK + b"\r\n", MARK + b"\n"], ids=["term", "mark", "mark-crlf", "mark-lf"]
)
def test_a_list_that_starts_with_a_byte_order_mark_is_refused_and_not_scanned(workspace: Path, content: bytes) -> None:
    listed = write_list(workspace, content)
    assert run_scan(workspace, listed) == refusal(listed, BYTE_ORDER_MARK)


@pytest.mark.parametrize("content", [b"", b"\n", b" \t\r\n", b"\r\n\r\n"], ids=["empty", "lf", "spaces", "crlf"])
def test_a_list_that_holds_no_term_is_refused_and_not_scanned(workspace: Path, content: bytes) -> None:
    listed = write_list(workspace, content)
    assert run_scan(workspace, listed) == refusal(listed, NO_TERM)


def test_a_missing_list_is_refused_and_not_scanned(workspace: Path) -> None:
    listed = workspace / "missing.txt"
    assert run_scan(workspace, listed) == refusal(listed, NOT_A_FILE)


def test_a_folder_in_the_lists_place_is_refused_and_not_scanned(workspace: Path) -> None:
    listed = workspace / "folder"
    listed.mkdir()
    assert run_scan(workspace, listed) == refusal(listed, NOT_A_FILE)


@pytest.mark.parametrize(
    ("content", "reason"),
    [(MARK + b"alpha\n", BYTE_ORDER_MARK), (b" \n", NO_TERM), (None, NOT_A_FILE)],
    ids=["byte-order-mark", "no-term", "folder"],
)
def test_each_refusal_is_worded_as_the_context_probes_refusal_of_the_same_list(
    workspace: Path, content: bytes | None, reason: str
) -> None:
    listed = workspace / "terms"
    if content is None:
        listed.mkdir()
    else:
        listed.write_bytes(content)
    with pytest.raises(context_probe.ProbeError) as raised:
        context_probe.read_terms(listed)
    assert str(raised.value).startswith(f"the private-term list at {listed} {reason}")
    assert f'echo "FAILED the private-term list at {PLACEHOLDER} {reason}"' in scan_command()
