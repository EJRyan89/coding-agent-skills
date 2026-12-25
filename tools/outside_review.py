"""Build the command lines of docs/releasing.md's "Outside review", the read-only passes Codex and Copilot CLI make
over a throwaway clone of the repository.

The procedure shows what these functions build, and tests/tools/test_outside_review.py holds the two to each other,
so the documented lines are never hand copies. tools/runtime_command_lines.py builds them here too and starts them
signed out on the latest release of each runtime, so a release that drops or renames one of their flags shows on its
weekly run. The flags the review host and the runtime canary share with them come from those builders: Copilot CLI's
local-session flags from `copilot_local_session` in ejryan89-code-review-core, which follows the version the runtime
prints, and Codex's approval policy and Windows sandbox mode from tools/runtime_canary.py.

It starts nothing itself: the maintainer starts each line with the approved prompt on its standard input.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))
from review_hosts import copilot_local_session

from tools import runtime_canary

# The reasoning effort of the Codex pass, set on the command line since the user's configuration is ignored.
EFFORT = "high"
# The only tools the Copilot CLI pass's model sees, as --available-tools takes them: the built-in tools that read.
# No shell: any shell grant reaches past the clone, since Python runs anything, git can commit with hooks, push, or
# write a log with --output, and rg runs a --pre program, each with the user's own files and network.
COPILOT_AVAILABLE_TOOLS = ("view", "grep", "glob")
# What it may never use, denied as well in case a tool outside COPILOT_AVAILABLE_TOOLS reaches it: the shell, its
# write tool, fetches, and memory.
COPILOT_DENIED_TOOLS = ("shell", "write", "url", "memory")


def codex_command(executable: str, clone: Path, report: Path) -> list[str]:
    """The Codex pass over `clone`: read-only, with no approvals, the user's configuration and rules ignored, nothing
    kept after the session, its last message written to `report`, and the prompt read from stdin. On Windows it also
    passes the Windows sandbox mode the runtime canary passes, which a read-only sandbox needs there."""
    windows = [
        item
        for setting in runtime_canary.supplied("codex", runtime_canary.DEFAULT_CODEX_SANDBOX)
        for item in ("-c", setting)
    ]
    return [
        executable,
        "exec",
        "--ignore-user-config",
        "--ignore-rules",
        "--ephemeral",
        "--sandbox",
        "read-only",
        "-c",
        runtime_canary.CODEX_APPROVAL_POLICY,
        *windows,
        # The effort has no flag of its own, so it stays a -c override; runtime-command-lines.yml starts this command
        # line on Codex's latest release, so a release that refuses the key fails there.
        "-c",
        f"model_reasoning_effort={EFFORT}",
        "-C",
        str(clone),
        "-o",
        str(report),
        "-",
    ]


def copilot_command(executable: str, clone: Path, version: tuple[int, ...]) -> list[str]:
    """The Copilot CLI pass over `clone` on the Copilot CLI `version` names: asking nothing, kept local as the review
    host keeps its session on that version, with its built-in MCP servers and the bundled computer-use server off, as
    the review host turns them off, the temporary directory beside the clone out of reach, only COPILOT_AVAILABLE_TOOLS
    given to the model, COPILOT_DENIED_TOOLS denied, and nothing approved ahead of time, so it reads only inside
    `clone` and runs, writes, and fetches nothing. The prompt is read from stdin and the report is its stdout."""
    return [
        executable,
        "-C",
        str(clone),
        "--no-ask-user",
        *copilot_local_session(version),
        "--disable-builtin-mcps",
        "--disable-mcp-server=computer-use",
        "--disallow-temp-dir",
        "--stream=off",
        "--available-tools",
        *COPILOT_AVAILABLE_TOOLS,
        *(f"--deny-tool={tool}" for tool in COPILOT_DENIED_TOOLS),
    ]
