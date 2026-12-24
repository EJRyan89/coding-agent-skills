"""Regression suite for tools/outside_review.py, the builders of the outside review's command lines, and for the
command lines docs/releasing.md's "Outside review" shows, which must be what those builders build."""

from __future__ import annotations

import shlex
import sys
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

from markdown_sections import find_fences, markdown_section
from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))
from review_hosts import COPILOT_SYNC_SESSION_VERSION, copilot_local_session

from tools import outside_review, runtime_canary

RELEASING = Path(__file__).resolve().parents[2] / "docs" / "releasing.md"
# The version just below the one that renamed Copilot CLI's session flags, which the repository's floor still admits.
BEFORE_SYNC_SESSION = (*COPILOT_SYNC_SESSION_VERSION[:-1], COPILOT_SYNC_SESSION_VERSION[-1] - 1)


def outside_review_section() -> str:
    text = RELEASING.read_text(encoding="utf-8")
    section = markdown_section(text, "## Outside review")
    assert section is not None
    return section


def fenced_lines(section: str) -> list[str]:
    """The one command line in each fenced block of `section`, in order, as a reader copies it."""
    lines = section.splitlines()
    found = []
    for fence in find_fences(lines):
        assert fence.closer is not None, f"an open fence in Outside review at line {fence.opener}"
        body = [line.strip() for line in lines[fence.opener + 1 : fence.closer] if line.strip()]
        assert len(body) == 1, body
        found.append(body[0])
    return found


def without_windows_sandbox() -> AbstractContextManager[Any]:
    return mock.patch.object(runtime_canary, "CODEX_HAS_WINDOWS_SANDBOX", False)


def test_the_codex_line_is_read_only_with_no_approvals_and_the_users_configuration_and_rules_ignored() -> None:
    with without_windows_sandbox():
        built = outside_review.codex_command("codex", Path("clone"), Path("report"))
    assert built[:2] == ["codex", "exec"]
    for flag in ("--ignore-user-config", "--ignore-rules", "--ephemeral"):
        assert flag in built
    assert built[built.index("--sandbox") + 1] == "read-only"
    settings = [built[index + 1] for index, word in enumerate(built) if word == "-c"]
    assert settings == [runtime_canary.CODEX_APPROVAL_POLICY, f"model_reasoning_effort={outside_review.EFFORT}"]
    assert built[built.index("-C") + 1] == "clone"
    assert built[built.index("-o") + 1] == "report"
    assert built[-1] == "-", "the prompt is read from stdin"


def test_the_codex_line_on_windows_passes_the_sandbox_mode_the_canary_passes() -> None:
    with mock.patch.object(runtime_canary, "CODEX_HAS_WINDOWS_SANDBOX", True):
        built = outside_review.codex_command("codex", Path("clone"), Path("report"))
    settings = [built[index + 1] for index, word in enumerate(built) if word == "-c"]
    assert f"windows.sandbox={runtime_canary.DEFAULT_CODEX_SANDBOX}" in settings


def test_the_copilot_line_keeps_the_session_local_on_each_side_of_the_renamed_flags() -> None:
    after = outside_review.copilot_command("copilot", Path("clone"), COPILOT_SYNC_SESSION_VERSION)
    before = outside_review.copilot_command("copilot", Path("clone"), BEFORE_SYNC_SESSION)
    assert "--sync-session=off" in after
    assert "--no-remote" not in after
    assert {"--no-remote", "--no-remote-export"} <= set(before)
    assert not any(word.startswith("--sync-session") for word in before)
    assert after[:3] == ["copilot", "-C", "clone"]


def test_the_copilot_line_gives_the_model_only_its_read_tools_and_pre_approves_nothing() -> None:
    # Any shell grant reaches past the clone: Python runs anything, git can commit with hooks, push, or write a log
    # with --output, and rg runs a --pre program, each with the user's own files and network. So the model sees only
    # the built-in tools that read, the shell is denied too, and no request is approved ahead of time, which keeps
    # every read inside the working directory.
    built = outside_review.copilot_command("copilot", Path("clone"), COPILOT_SYNC_SESSION_VERSION)
    start = built.index("--available-tools") + 1
    end = next(index for index in range(start, len(built)) if built[index].startswith("-"))
    assert built[start:end] == ["view", "grep", "glob"]
    assert not [word for word in built if word.startswith(("--allow-tool", "--allow-all", "--add-dir", "--yolo"))]
    denied = [word.split("=", 1)[1] for word in built if word.startswith("--deny-tool=")]
    assert denied == ["shell", "write", "url", "memory"]
    assert "--no-ask-user" in built
    assert "-p" not in built, "the prompt is read from stdin"


def test_the_copilot_line_keeps_the_model_out_of_the_temporary_directory_beside_its_clone() -> None:
    # The clones sit in a folder under the system temporary directory, which Copilot CLI reads without asking unless
    # told not to, and which holds other programs' files; the working directory stays readable.
    built = outside_review.copilot_command("copilot", Path("clone"), COPILOT_SYNC_SESSION_VERSION)
    assert "--disallow-temp-dir" in built


def test_the_copilot_line_turns_off_the_built_in_mcp_servers_and_the_computer_use_server() -> None:
    # --disable-builtin-mcps leaves the bundled computer-use server on, which a saved /computer on in the real
    # ~/.copilot the pass runs on would start; Copilot CLI's command reference turns it off by name.
    built = outside_review.copilot_command("copilot", Path("clone"), COPILOT_SYNC_SESSION_VERSION)
    assert "--disable-builtin-mcps" in built
    assert "--disable-mcp-server=computer-use" in built


def test_the_documented_command_lines_are_the_ones_the_builders_build() -> None:
    with without_windows_sandbox():
        codex = outside_review.codex_command("codex", Path("<clone>"), Path("<report>"))
    copilot = outside_review.copilot_command("copilot", Path("<clone>"), COPILOT_SYNC_SESSION_VERSION)
    assert fenced_lines(outside_review_section()) == [
        f"{shlex.join(codex)} < '<prompt>'",
        f"{shlex.join(copilot)} < '<prompt>' > '<report>'",
    ]


def test_the_procedure_names_the_flags_the_builders_add_on_windows_and_on_an_older_copilot() -> None:
    section = outside_review_section()
    with mock.patch.object(runtime_canary, "CODEX_HAS_WINDOWS_SANDBOX", True):
        windows = runtime_canary.supplied("codex", runtime_canary.DEFAULT_CODEX_SANDBOX)
    assert f"`-c {windows[0]}`" in section
    older = " ".join(copilot_local_session(BEFORE_SYNC_SESSION))
    newer = copilot_local_session(COPILOT_SYNC_SESSION_VERSION)
    flag = newer[0].split("=", 1)[0]
    assert f"a Copilot CLI that does not yet know `{flag}`, pass `{older}` in place of `{' '.join(newer)}`" in section
    assert "tools/outside_review.py" in section
