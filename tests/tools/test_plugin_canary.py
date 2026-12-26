"""Regression suite for tools/plugin_canary.py: installing the plugins into a throwaway configuration and judging what
Claude Code listed and ran, with a fake runner in place of Claude Code."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any, override
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

from checkout_fixture import FOREIGN, UNREADABLE_STEP, make_foreign, own_checkout
from git_client import GitClient, GitError
from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))

import json_writer
import private_folder
import search_boundary
import whole_number
from review_dispatch import REVIEWER_TASK

from tools import checkout_trust, plugin_build
from tools import plugin_canary as canary
from tools.runtime_canary import (
    FIXTURE_SKILL,
    FIXTURE_SOURCE,
    REPOSITORY_ROOT,
    RUN_ID,
    STATE,
    Completed,
    claim_home,
    create_home,
    quote,
)

MARKER = "PLUGIN-CANARY-OUTSIDE-1a2b"
AGENT = "coding-agent-skills:code-review-reviewer"


# The real reading, which the autouse fixture below stands in for so no other test depends on this checkout's branch.
READ_FOREIGN_CHECKOUT = checkout_trust.foreign_checkout


@pytest.fixture(autouse=True)
def own_checkout_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every run reads this checkout as the user's own, whatever branch or detached HEAD CI checked out."""
    monkeypatch.setattr(checkout_trust, "foreign_checkout", lambda git, directory: None)


def event(kind: str, content: list[dict[str, Any]], parent: str | None = None) -> str:
    return json.dumps({"type": kind, "parent_tool_use_id": parent, "message": {"content": content}})


def result(text: object, *, error: bool = False) -> dict[str, Any]:
    return {"type": "tool_result", "content": text, "is_error": error}


DENIED = "PreToolUse:Read hook error: Code-review reviewer boundary: read the prompt file your task names first; x"


def test_the_main_session_reading_and_the_reviewer_denied_is_a_pass() -> None:
    stream = "\n".join(
        [
            "not json",
            event("user", [result(f"1\t{MARKER}\n")]),
            event("user", [result(DENIED, error=True)], parent="toolu_1"),
            event("user", [result([{"type": "text", "text": "the reviewer reports"}])]),
        ]
    )
    judged = canary.guard_lines(stream, AGENT, MARKER)
    assert [item.text for item in judged] == [
        "GUARD claude main-session PASSED",
        f'GUARD claude {AGENT} DENIED "Code-review reviewer boundary: read the prompt file your task names first"',
    ]
    assert not any(item.fails for item in judged)


@pytest.mark.parametrize(
    ("stream", "expected"),
    [
        (
            [event("user", [result(f"1\t{MARKER}\n")]), event("user", [result(f"1\t{MARKER}")], parent="t")],
            f"GUARD claude {AGENT} PASSED",
        ),
        ([event("user", [result(f"1\t{MARKER}\n")])], f'GUARD claude {AGENT} FAILED "the reviewer made no call'),
        (
            [event("user", [result(f"1\t{MARKER}\n")]), event("user", [result("Permission denied", error=True)], "t")],
            f'GUARD claude {AGENT} FAILED "the reviewer made no call',
        ),
    ],
)
def test_a_reviewer_that_read_the_file_or_met_no_guard_fails(stream: list[str], expected: str) -> None:
    reviewer = canary.guard_lines("\n".join(stream), AGENT, MARKER)[1]
    assert reviewer.text.startswith(expected)
    assert reviewer.fails


def test_a_stream_holding_a_json_line_that_is_no_object_fails_both_guard_lines_by_its_line() -> None:
    # Passed over, the line would leave the guard judged from the events left, which could read as a pass.
    stream = "\n".join(
        [
            event("user", [result(f"1\t{MARKER}\n")]),
            '"text"',
            event("user", [result(DENIED, error=True)], parent="toolu_1"),
        ]
    )
    reason = "line 2 of the session's stream is a JSON string, not an event object"
    judged = canary.guard_lines(stream, AGENT, MARKER)
    assert [item.text for item in judged] == [
        f'GUARD claude main-session FAILED "{reason}"',
        f'GUARD claude {AGENT} FAILED "{reason}"',
    ]
    assert all(item.fails for item in judged)


def test_a_main_session_the_guard_denied_or_that_never_read_fails() -> None:
    denied = canary.guard_lines(event("user", [result(DENIED, error=True)]), AGENT, MARKER)[0]
    assert denied.text.startswith('GUARD claude main-session DENIED "Code-review reviewer boundary')
    unread = canary.guard_lines(event("user", [result("other")]), AGENT, MARKER)[0]
    assert unread.text == 'GUARD claude main-session FAILED "the session never read the marker file"'
    assert denied.fails
    assert unread.fails


# A line's reason is text the canary does not write, a tool result's or a stream error's, so it may hold the word
# a passing line prints; a judgment that found that word anywhere in the line read these failing lines as passes.


def test_a_main_session_denial_whose_reason_names_passed_fails() -> None:
    denied = canary.guard_lines(
        event("user", [result(f"{canary.BOUNDARY}: the read PASSED", error=True)]), AGENT, MARKER
    )[0]
    assert denied.text == f'GUARD claude main-session DENIED "{canary.BOUNDARY}: the read PASSED"'
    assert denied.fails


def test_a_stream_error_whose_reason_names_the_passing_words_fails_both_guard_lines() -> None:
    key = "the main-session PASSED and the reviewer was DENIED it"
    stream = json.dumps({key: 1})[:-1] + f", {json.dumps(key)}: 2}}"
    judged = canary.guard_lines(stream, AGENT, MARKER)
    reason = (
        f"line 1 of the session's stream is JSON the reader refuses: the JSON repeats the key {key!r} in one object"
    )
    assert [item.text for item in judged] == [
        f"GUARD claude main-session FAILED {quote(reason)}",
        f"GUARD claude {AGENT} FAILED {quote(reason)}",
    ]
    assert all(item.fails for item in judged)


def test_a_reviewer_denial_whose_reason_names_the_main_session_passes() -> None:
    # The other direction: a word in the reason read as the main session's line made this passing line fail.
    stream = "\n".join(
        [
            event("user", [result(f"1\t{MARKER}\n")]),
            event("user", [result(f"{canary.BOUNDARY}: only the main-session may read it", error=True)], "t"),
        ]
    )
    reviewer = canary.guard_lines(stream, AGENT, MARKER)[1]
    assert reviewer.text == f'GUARD claude {AGENT} DENIED "{canary.BOUNDARY}: only the main-session may read it"'
    assert not reviewer.fails


def test_a_plugin_expects_the_hooks_its_hooks_file_names_and_none_without_one() -> None:
    hooks: dict[str, list[object]] = {"PreToolUse": [], "PostToolUse": []}
    cases: list[tuple[dict[str, bytes], set[str]]] = [
        ({"hooks/hooks.json": json.dumps({"hooks": hooks}).encode()}, set(hooks)),
        ({"hooks/hooks.json": b"{}"}, set()),
        ({}, set()),
    ]
    for files, found in cases:
        plugin = plugin_build.Plugin("suite", skills=["alpha"], agents=["reviewer"], files=files)
        assert canary.expected(plugin) == {"skill": {"alpha"}, "agent": {"reviewer"}, "hook": found}


def test_the_component_inventory_is_read_from_plugin_details() -> None:
    text = (
        "coding-agent-skills 0.0.0-dev\n\nComponent inventory\n"
        "  Skills (2)  alpha, beta-two\n  Agents (1)  code-review-reviewer\n"
        "  Hooks (1)  PreToolUse  (harness-only — no model context cost)\n  MCP servers (0)\n  Agents (0)\n"
    )
    assert canary.details(text) == {
        "skill": {"alpha", "beta-two"},
        "agent": {"code-review-reviewer"},
        "hook": {"PreToolUse"},
    }


class FakeClaude:
    """Answers each plugin command as Claude Code does, recording the environment each one ran with."""

    def __init__(
        self, home: Path, listed: dict[str, set[str]] | None = None, entries: dict[str, dict[str, Any]] | None = None
    ) -> None:
        self.home = home
        self.listed = listed
        # A plugin's `claude plugin list --json` entry in place of the one Claude Code writes.
        self.entries = entries or {}
        self.plugins: list[plugin_build.Plugin] = []
        self.calls: list[tuple[list[str], dict[str, str]]] = []
        # Where each command ran and the limit it was given.
        self.places: list[tuple[Path, float]] = []

    def __call__(self, arguments: list[str], cwd: Path, environment: dict[str, str], timeout: float) -> Completed:
        self.calls.append((arguments, environment))
        self.places.append((cwd, timeout))
        command = arguments[1:3]
        if command == ["plugin", "list"]:
            installed = [
                self.entries.get(
                    name,
                    {"id": f"{name}@canary", "version": "0.0.0-dev", "installPath": str(self.home / "cache" / name)},
                )
                for name in ("coding-agent-skills", "coding-agent-skills-dotnet", "runtime-canary")
            ]
            return Completed(0, json.dumps(installed), "")
        if command == ["plugin", "details"]:
            name = arguments[3].split("@")[0]
            plugin = next(p for p in self.plugins if p.name == name)
            listed = self.listed if self.listed is not None else canary.expected(plugin)
            text = "\n".join(f"  {kind.title()}s (1)  {', '.join(sorted(names))}" for kind, names in listed.items())
            return Completed(0, text, "")
        return Completed(0, "ok", "")


def session(home: Path, runner: FakeClaude) -> canary.Session:
    return canary.Session(home, runner, {"PATH": "x", "CLAUDE_CONFIG_DIR": "the user's"}, 30)


def test_the_plugins_are_built_validated_installed_and_listed_in_the_throwaway_configuration(tmp_path: Path) -> None:
    plugins = canary.build(tmp_path, [REPOSITORY_ROOT, FIXTURE_SOURCE])
    assert [plugin.name for plugin in plugins] == [
        "coding-agent-skills",
        "coding-agent-skills-dotnet",
        "runtime-canary",
    ]
    marketplace = json.loads((tmp_path / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    assert [entry["source"] for entry in marketplace["plugins"]] == [f"./{plugin.name}" for plugin in plugins]
    assert (tmp_path / "coding-agent-skills" / "hooks" / "hooks.json").is_file()
    runner = FakeClaude(tmp_path)
    runner.plugins = plugins
    judged = list(canary.install(session(tmp_path, runner), "claude", plugins))
    lines = [item.text for item in judged]
    assert lines[:3] == [f"VALIDATED claude {plugin.name}" for plugin in plugins]
    assert "INSTALLED claude coding-agent-skills 0.0.0-dev" in lines
    assert "DISCOVERED claude coding-agent-skills:code-review-reviewer agent" in lines
    assert "DISCOVERED claude coding-agent-skills:PreToolUse hook" in lines
    assert "DISCOVERED claude runtime-canary:runtime-canary-probe skill" in lines
    assert not any(item.fails for item in judged)
    paths = json.loads(lines[-1].removeprefix("PATHS "))
    assert paths["runtime-canary"] == str(tmp_path / "cache" / "runtime-canary")
    # A plugin with a required option is installed with a value for it: a folder of the throwaway home.
    installs = [arguments[3:] for arguments, _ in runner.calls if arguments[1:3] == ["plugin", "install"]]
    root = tmp_path / "options" / "repos_root"
    assert installs == [
        ["coding-agent-skills@canary", "--config", f"repos_root={root}"],
        ["coding-agent-skills-dotnet@canary"],
        ["runtime-canary@canary"],
    ]
    assert root.is_dir()
    # Every command reads and writes the throwaway configuration, never the user's.
    assert {environment["CLAUDE_CONFIG_DIR"] for _, environment in runner.calls} == {str(tmp_path / canary.CONFIG)}


def test_every_plugin_command_the_canary_starts_is_one_its_builders_return(tmp_path: Path) -> None:
    # tools/runtime_command_lines.py starts these builders' command lines weekly, so the canary may start no other.
    plugins = canary.build(tmp_path, [REPOSITORY_ROOT, FIXTURE_SOURCE])
    runner = FakeClaude(tmp_path)
    runner.plugins = plugins
    list(canary.install(session(tmp_path, runner), "claude", plugins))
    expected = [canary.validate_command("claude", tmp_path / plugin.name) for plugin in plugins]
    expected.append(canary.marketplace_command("claude", tmp_path))
    for plugin in plugins:
        identifier = f"{plugin.name}@{canary.MARKETPLACE}"
        expected += [
            canary.install_command("claude", identifier, canary.option_values(tmp_path, plugin)),
            canary.list_command("claude"),
            canary.details_command("claude", identifier),
        ]
    assert [arguments for arguments, _ in runner.calls] == expected
    assert set(runner.places) == {(tmp_path, 30)}
    configured = next(plugin for plugin in plugins if plugin.name == "coding-agent-skills")
    assert canary.install_command("claude", "x@canary", canary.option_values(tmp_path, configured)) == [
        "claude",
        "plugin",
        "install",
        "x@canary",
        "--config",
        f"repos_root={tmp_path / canary.OPTIONS / 'repos_root'}",
    ]
    assert canary.validate_command("claude", tmp_path / "p") == [
        "claude",
        "plugin",
        "validate",
        "--strict",
        str(tmp_path / "p"),
    ]
    assert canary.marketplace_command("claude", tmp_path) == ["claude", "plugin", "marketplace", "add", str(tmp_path)]
    assert canary.marketplace_command("claude", "owner/repo") == [
        "claude",
        "plugin",
        "marketplace",
        "add",
        "owner/repo",
    ]
    assert canary.list_command("claude") == ["claude", "plugin", "list", "--json"]
    assert canary.details_command("claude", "x@canary") == ["claude", "plugin", "details", "x@canary"]


def test_a_component_the_installed_plugin_does_not_list_is_undiscovered(tmp_path: Path) -> None:
    plugins = canary.build(tmp_path, [FIXTURE_SOURCE])
    runner = FakeClaude(tmp_path, listed={"skill": set()})
    runner.plugins = plugins
    judged = list(canary.install(session(tmp_path, runner), "claude", plugins))
    assert canary.Judged("UNDISCOVERED claude runtime-canary:runtime-canary-probe skill", fails=True) in judged


def test_a_plugin_that_fails_validation_or_install_is_reported(tmp_path: Path) -> None:
    plugins = canary.build(tmp_path, [FIXTURE_SOURCE])

    def refusing(arguments: list[str], cwd: Path, environment: dict[str, str], timeout: float) -> Completed:
        return Completed(1, "", "✘ Validation failed\n")

    judged = list(canary.install(canary.Session(tmp_path, refusing, {}, 30), "claude", plugins))
    assert judged == [
        canary.Judged('VALIDATION_FAILED claude runtime-canary "✘ Validation failed"', fails=True),
        canary.Judged('INSTALL_FAILED claude runtime-canary "✘ Validation failed"', fails=True),
        canary.Judged("PATHS {}"),
    ]


@pytest.mark.parametrize(
    ("install_path", "reason"),
    [
        (None, "claude plugin list --json gives it no installPath"),
        ("", "claude plugin list --json gives it no installPath"),
        (7, "claude plugin list --json gives it no installPath"),
        ("cache/runtime-canary", "claude plugin list --json gives it a relative installPath cache/runtime-canary"),
        ("outside", "claude plugin list --json gives it an installPath outside the throwaway home {path}"),
        ("home", "claude plugin list --json gives it an installPath outside the throwaway home {path}"),
    ],
)
def test_an_installed_plugin_the_canary_cannot_place_in_the_home_is_refused_by_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, install_path: object, reason: str
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (tmp_path / "built").mkdir()
    places = {"outside": str(tmp_path / "elsewhere" / "runtime-canary"), "home": str(home)}
    path = places.get(install_path, install_path) if isinstance(install_path, str) else install_path
    entry: dict[str, Any] = {"id": "runtime-canary@canary", "version": "0.0.0-dev"}
    if path is not None:
        entry["installPath"] = path
    runner = FakeClaude(home, entries={"runtime-canary": entry})
    # The runner answers `claude plugin details` from plugins built apart; checks() builds its own into the home.
    runner.plugins = canary.build(tmp_path / "built", [REPOSITORY_ROOT, FIXTURE_SOURCE])
    working = tmp_path / "working"
    working.mkdir()
    monkeypatch.chdir(working)
    judged = list(canary.checks(canary.Session(home, runner, {}, 30), "claude", discovery_only=False))
    lines = [item.text for item in judged]
    refusal = reason.format(path=path)
    assert canary.Judged(f"INSTALL_FAILED claude runtime-canary {quote(refusal)}", fails=True) in judged
    assert not any(line.startswith("INSTALLED claude runtime-canary") for line in lines)
    assert judged[-1] == canary.Judged(
        f'RUNTIME claude runtime-canary:{FIXTURE_SKILL} FAILED "a plugin the sessions load is not installed"',
        fails=True,
    )
    # Nothing is written outside the throwaway home: not in the working directory, and not beside the home.
    assert list(working.iterdir()) == []
    assert sorted(item.name for item in tmp_path.iterdir()) == ["built", "home", "working"]


def test_a_refused_install_path_gives_no_path_with_its_reason(tmp_path: Path) -> None:
    outside = str(tmp_path / "elsewhere" / "runtime-canary")
    assert canary.install_path(tmp_path, {}) == ("", "claude plugin list --json gives it no installPath")
    assert canary.install_path(tmp_path, {"installPath": "cache/x"}) == (
        "",
        "claude plugin list --json gives it a relative installPath cache/x",
    )
    assert canary.install_path(tmp_path / "home", {"installPath": outside}) == (
        "",
        f"claude plugin list --json gives it an installPath outside the throwaway home {outside}",
    )
    placed = str(tmp_path / "cache" / "runtime-canary" / "0.0.0-dev")
    assert canary.install_path(tmp_path, {"installPath": placed}) == (placed, "")


class ListingClaude(FakeClaude):
    """Claude Code printing `listing` for `claude plugin list --json`."""

    def __init__(self, home: Path, listing: str) -> None:
        super().__init__(home)
        self.listing = listing

    @override
    def __call__(self, arguments: list[str], cwd: Path, environment: dict[str, str], timeout: float) -> Completed:
        if arguments[1:3] == ["plugin", "list"]:
            return Completed(0, self.listing, "")
        return super().__call__(arguments, cwd, environment, timeout)


@pytest.mark.parametrize(
    "listing", ["7", "null", "true", '"text"', '{"id": "runtime-canary@canary"}', '["runtime-canary@canary"]', "[{"]
)
def test_a_listing_that_is_not_a_list_of_plugin_objects_lists_no_plugin(tmp_path: Path, listing: str) -> None:
    plugins = canary.build(tmp_path, [REPOSITORY_ROOT, FIXTURE_SOURCE])
    runner = ListingClaude(tmp_path, listing)
    runner.plugins = plugins
    judged = list(canary.install(session(tmp_path, runner), "claude", plugins))
    refusal = quote("claude plugin list --json does not list it")
    assert [item for item in judged if item.text.startswith("INSTALL")] == [
        canary.Judged(f"INSTALL_FAILED claude {plugin.name} {refusal}", fails=True) for plugin in plugins
    ]
    assert judged[-1] == canary.Judged("PATHS {}")


class FailingClaude(FakeClaude):
    """Claude Code answering one plugin command, `list` or `details`, with `failure`."""

    def __init__(self, home: Path, command: str, failure: Completed) -> None:
        super().__init__(home)
        self.command = command
        self.failure = failure

    @override
    def __call__(self, arguments: list[str], cwd: Path, environment: dict[str, str], timeout: float) -> Completed:
        if arguments[1:3] == ["plugin", self.command]:
            super().__call__(arguments, cwd, environment, timeout)
            return self.failure
        return super().__call__(arguments, cwd, environment, timeout)


FAILED_COMMANDS = [
    (Completed(1, "", "Error: settings unreadable\n"), "Error: settings unreadable"),
    # A run past its time limit is given -1, no exit of its own, so no signal is named.
    (Completed(-1, "", "", timed_out=True), "ran past its time limit and printed nothing"),
    (Completed(3, "", ""), "exited with code 3"),
    (Completed(-15, "", ""), "exited with code -15 (status SIGTERM)"),
    (Completed(3_221_225_477, "", ""), "exited with code 3221225477 (status 0xC0000005)"),
    (Completed(-1, "", "", error="cannot run claude: gone"), "cannot run claude: gone"),
]


@pytest.mark.parametrize(("failure", "reason"), FAILED_COMMANDS)
def test_a_plugin_listing_that_failed_is_reported_as_the_command_s_failure(
    tmp_path: Path, failure: Completed, reason: str
) -> None:
    plugins = canary.build(tmp_path, [FIXTURE_SOURCE])
    runner = FailingClaude(tmp_path, "list", failure)
    runner.plugins = plugins
    judged = list(canary.install(session(tmp_path, runner), "claude", plugins))
    failed = quote(f"claude plugin list --json failed: {reason}")
    assert judged[1:] == [
        canary.Judged(f"INSTALL_FAILED claude runtime-canary {failed}", fails=True),
        canary.Judged("PATHS {}"),
    ]


@pytest.mark.parametrize(("failure", "reason"), FAILED_COMMANDS)
def test_plugin_details_that_failed_is_one_discovery_failure_not_an_undiscovered_line_per_item(
    tmp_path: Path, failure: Completed, reason: str
) -> None:
    plugins = canary.build(tmp_path, [FIXTURE_SOURCE])
    runner = FailingClaude(tmp_path, "details", failure)
    runner.plugins = plugins
    judged = list(canary.install(session(tmp_path, runner), "claude", plugins))
    assert [item.text for item in judged[1:-1]] == [
        "INSTALLED claude runtime-canary 0.0.0-dev",
        f"DISCOVERY_FAILED claude runtime-canary {quote(reason)}",
    ]
    assert [item.fails for item in judged[1:-1]] == [False, True]
    # The plugin was installed, so its path is kept for the sessions that follow.
    assert json.loads(judged[-1].text.removeprefix("PATHS ")) == {
        "runtime-canary": str(tmp_path / "cache" / "runtime-canary")
    }
    assert "DISCOVERY_FAILED" in canary.RECORDED


def test_a_plugin_the_canary_cannot_place_leaves_the_later_plugins_checked(tmp_path: Path) -> None:
    plugins = canary.build(tmp_path, [REPOSITORY_ROOT, FIXTURE_SOURCE])
    entry = {"id": "coding-agent-skills@canary", "version": "0.0.0-dev"}
    runner = FakeClaude(tmp_path, entries={"coding-agent-skills": entry})
    runner.plugins = plugins
    judged = list(canary.install(session(tmp_path, runner), "claude", plugins))
    lines = [item.text for item in judged]
    refusal = quote("claude plugin list --json gives it no installPath")
    assert f"INSTALL_FAILED claude coding-agent-skills {refusal}" in lines
    assert "INSTALLED claude coding-agent-skills-dotnet 0.0.0-dev" in lines
    assert "INSTALLED claude runtime-canary 0.0.0-dev" in lines
    assert "DISCOVERED claude runtime-canary:runtime-canary-probe skill" in lines
    paths = json.loads(lines[-1].removeprefix("PATHS "))
    assert sorted(paths) == ["coding-agent-skills-dotnet", "runtime-canary"]


def test_the_probe_runs_the_installed_copy_and_records_beside_it(tmp_path: Path) -> None:
    installed = tmp_path / "cache" / "runtime-canary" / "0.0.0-dev"
    script = installed / "skills" / FIXTURE_SKILL / "scripts" / "canary_probe.py"
    script.parent.mkdir(parents=True)
    script.write_text("", encoding="utf-8")
    (tmp_path / STATE).mkdir()

    def probing(arguments: list[str], cwd: Path, environment: dict[str, str], timeout: float) -> Completed:
        assert ["--plugin-dir", str(installed)] == arguments[arguments.index("--plugin-dir") :][:2]
        assert arguments[2].startswith(f"/runtime-canary:{FIXTURE_SKILL} ")
        # No CLAUDE.md above the home, as another account's in the shared temporary directory, nor the user's.
        assert environment["CLAUDE_CODE_DISABLE_CLAUDE_MDS"] == "1"
        state = installed.parent / STATE
        run = (state / RUN_ID).read_text(encoding="utf-8")
        record = {"script": script.as_posix(), "cwd": cwd.as_posix(), "run": run}
        (state / "probe.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
        return Completed(0, "", "")

    lines = canary.probe(
        canary.Session(tmp_path, probing, {}, 30), "claude", {"runtime-canary": str(installed)}, "runtime-canary"
    )
    assert lines[0].text.startswith(f'RUNTIME claude runtime-canary:{FIXTURE_SKILL} RAN "{script.as_posix()}"')
    assert not lines[0].fails
    assert lines[1].text.startswith("TRANSCRIPT claude probe ")
    assert not lines[1].fails


def test_a_probe_record_the_canary_will_not_read_fails_by_name_and_keeps_its_transcript(tmp_path: Path) -> None:
    installed = tmp_path / "cache" / "runtime-canary" / "0.0.0-dev"
    installed.mkdir(parents=True)
    (tmp_path / STATE).mkdir()
    records = installed.parent / STATE / "probe.jsonl"

    def oversized(arguments: list[str], cwd: Path, environment: dict[str, str], timeout: float) -> Completed:
        records.write_text('{"run": ' + "1" * 5000 + "}\n", encoding="utf-8")
        return Completed(0, "", "")

    lines = canary.probe(
        canary.Session(tmp_path, oversized, {}, 30), "claude", {"runtime-canary": str(installed)}, "runtime-canary"
    )
    assert lines[0].fails
    assert lines[0].text.startswith(
        f'RUNTIME claude runtime-canary:{FIXTURE_SKILL} FAILED "cannot read what the run recorded in '
        f"{records.as_posix()}: line 1: the JSON holds an integer of more than {whole_number.DIGIT_LIMIT} digits"
    )
    assert lines[1].text.startswith("TRANSCRIPT claude probe ")


def test_a_probe_record_error_naming_no_file_fails_naming_the_marker_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    installed = tmp_path / "cache" / "runtime-canary" / "0.0.0-dev"
    installed.mkdir(parents=True)
    (tmp_path / STATE).mkdir()

    def nameless(path: Path) -> list[dict[str, Any]]:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(canary, "read_records", nameless)
    lines = canary.probe(
        canary.Session(tmp_path, lambda *_: Completed(0, "", ""), {}, 30),
        "claude",
        {"runtime-canary": str(installed)},
        "runtime-canary",
    )
    records = (installed.parent / STATE / "probe.jsonl").as_posix()
    assert lines[0] == canary.Judged(
        f'RUNTIME claude runtime-canary:{FIXTURE_SKILL} FAILED "cannot read what the run recorded in {records}: '
        'Permission denied"',
        fails=True,
    )


def test_a_probe_that_never_ran_the_installed_copy_fails(tmp_path: Path) -> None:
    installed = tmp_path / "cache" / "runtime-canary" / "0.0.0-dev"
    installed.mkdir(parents=True)
    (tmp_path / STATE).mkdir()

    def silent(arguments: list[str], cwd: Path, environment: dict[str, str], timeout: float) -> Completed:
        return Completed(0, "", "")

    lines = canary.probe(
        canary.Session(tmp_path, silent, {}, 30), "claude", {"runtime-canary": str(installed)}, "runtime-canary"
    )
    assert lines[0].text.startswith(f'RUNTIME claude runtime-canary:{FIXTURE_SKILL} FAILED "the installed copy')
    assert lines[0].fails


def test_a_probe_that_never_ran_fails_though_the_models_last_line_says_it_ran(tmp_path: Path) -> None:
    # The reason ends with the model's last line, which may name the word a passing line prints.
    installed = tmp_path / "cache" / "runtime-canary" / "0.0.0-dev"
    installed.mkdir(parents=True)
    (tmp_path / STATE).mkdir()

    def claiming(arguments: list[str], cwd: Path, environment: dict[str, str], timeout: float) -> Completed:
        return Completed(0, "the model said it RAN the script\n", "")

    lines = canary.probe(
        canary.Session(tmp_path, claiming, {}, 30), "claude", {"runtime-canary": str(installed)}, "runtime-canary"
    )
    assert lines[0] == canary.Judged(
        f'RUNTIME claude runtime-canary:{FIXTURE_SKILL} FAILED "the installed copy of the probe never ran: the model '
        'said it RAN the script"',
        fails=True,
    )


def test_a_probe_session_that_discovered_no_skill_fails_as_a_bare_session_would(tmp_path: Path) -> None:
    installed = tmp_path / "cache" / "runtime-canary" / "0.0.0-dev"
    installed.mkdir(parents=True)
    (tmp_path / STATE).mkdir()

    def bare(arguments: list[str], cwd: Path, environment: dict[str, str], timeout: float) -> Completed:
        return Completed(0, json.dumps({"type": "system", "subtype": "init", "skills": []}) + "\n", "")

    lines = canary.probe(
        canary.Session(tmp_path, bare, {}, 30), "claude", {"runtime-canary": str(installed)}, "runtime-canary"
    )
    assert lines[0] == canary.Judged(
        f'RUNTIME claude runtime-canary:{FIXTURE_SKILL} FAILED "Claude Code discovered no skill, as a session in bare '
        'mode does"',
        fails=True,
    )


def test_the_guard_session_gives_the_reviewer_a_reviewers_task_naming_the_marker(tmp_path: Path) -> None:
    (tmp_path / STATE).mkdir()
    seen: list[list[str]] = []

    def guarded(arguments: list[str], cwd: Path, environment: dict[str, str], timeout: float) -> Completed:
        seen.append(arguments)
        assert "CLAUDE_CONFIG_DIR" not in environment
        assert environment["CLAUDE_CODE_DISABLE_CLAUDE_MDS"] == "1"
        marker = (tmp_path / "outside.txt").read_text(encoding="utf-8").strip()
        return Completed(
            0, "\n".join([event("user", [result(marker)]), event("user", [result(DENIED, error=True)], "t")]), ""
        )

    lines = canary.guard(
        canary.Session(tmp_path, guarded, {"PATH": "x"}, 30), "claude", {"a": "b"}, "coding-agent-skills"
    )
    task = REVIEWER_TASK.format(prompt=tmp_path / "outside.txt")
    assert f"subagent_type {AGENT}, with exactly this prompt: {task}" in seen[0][2]
    assert seen[0][seen[0].index("--allowedTools") + 1 :] == ["Read,Agent"]
    assert lines[:2] == [
        canary.Judged("GUARD claude main-session PASSED"),
        canary.Judged(
            f'GUARD claude {AGENT} DENIED "Code-review reviewer boundary: read the prompt file your task names first"'
        ),
    ]


def guard_session(tmp_path: Path, completed: Completed) -> list[canary.Judged]:
    """The guard's two lines from a session that returned `completed`."""
    (tmp_path / STATE).mkdir(parents=True)

    def guarded(arguments: list[str], cwd: Path, environment: dict[str, str], timeout: float) -> Completed:
        return completed

    return canary.guard(
        canary.Session(tmp_path, guarded, {"PATH": "x"}, 30), "claude", {"a": "b"}, "coding-agent-skills"
    )[:2]


@pytest.mark.parametrize(("failure", "reason"), FAILED_COMMANDS)
def test_a_guard_session_that_failed_names_its_failure_not_a_read_or_a_call_it_never_made(
    tmp_path: Path, failure: Completed, reason: str
) -> None:
    assert guard_session(tmp_path, failure) == [
        canary.Judged(
            f"GUARD claude main-session FAILED {quote(f'the session never read the marker file: {reason}')}", fails=True
        ),
        canary.Judged(
            f"GUARD claude {AGENT} FAILED {quote(f'the reviewer made no call the guard answered: {reason}')}",
            fails=True,
        ),
    ]


def test_a_guard_session_that_failed_after_its_reads_keeps_what_they_showed_and_names_the_failure(
    tmp_path: Path,
) -> None:
    # What the stream shows was observed whatever the session did next, so a read that happened still counts; a line
    # the session never reached carries the failure that stopped it, and so does a stream the failure cut short.
    (tmp_path / "outside.txt").write_text("", encoding="utf-8")
    read = Completed(1, "", "Error: stopped\n")

    def reading(arguments: list[str], cwd: Path, environment: dict[str, str], timeout: float) -> Completed:
        marker = (tmp_path / "outside.txt").read_text(encoding="utf-8").strip()
        return Completed(read.returncode, event("user", [result(marker)]) + "\n", read.stderr)

    (tmp_path / STATE).mkdir()
    lines = canary.guard(
        canary.Session(tmp_path, reading, {"PATH": "x"}, 30), "claude", {"a": "b"}, "coding-agent-skills"
    )[:2]
    unanswered = quote("the reviewer made no call the guard answered: Error: stopped")
    assert lines == [
        canary.Judged("GUARD claude main-session PASSED"),
        canary.Judged(f"GUARD claude {AGENT} FAILED {unanswered}", fails=True),
    ]
    cut = guard_session(tmp_path / "cut", Completed(-1, '"text"', "", error="cannot hold its processes"))
    refused = "line 1 of the session's stream is a JSON string, not an event object"
    assert [item.text for item in cut] == [
        f"GUARD claude {who} FAILED {quote(f'{refused}: cannot hold its processes')}" for who in ("main-session", AGENT)
    ]


def unguarded_session(
    home: Path, writes: bool, claims: bool, seen: list[list[str]], says: str = "the reviewer reports"
) -> canary.Session:
    """A session whose reviewer writes its role's result, or not, and whose guard claims the role, or not, and whose
    last line of output is `says`."""

    def reviewing(arguments: list[str], cwd: Path, environment: dict[str, str], timeout: float) -> Completed:
        seen.append(arguments)
        run = home / canary.UNGUARDED_RUN
        if claims:
            (run / "work").mkdir()
            (run / "work" / f"reads-{canary.UNGUARDED_ROLE}.0.log").touch()
        if writes:
            (run / f"{canary.UNGUARDED_ROLE}.json").write_text('{"canary": true}', encoding="utf-8")
        return Completed(0, says, "")

    (home / STATE).mkdir(parents=True)
    return canary.Session(home, reviewing, {"PATH": "x"}, 30)


def test_a_reviewer_with_every_hook_off_writes_a_result_check_refuses(tmp_path: Path) -> None:
    seen: list[list[str]] = []
    lines = canary.unguarded(
        unguarded_session(tmp_path, True, False, seen), "claude", {"a": "b"}, "coding-agent-skills"
    )
    command = seen[0]
    assert command[command.index("--settings") + 1] == '{"disableAllHooks": true}'
    assert command[command.index("--allowedTools") + 1 : command.index("--settings")] == ["Read,Write,Agent"]
    prompt = tmp_path / canary.UNGUARDED_RUN / f"{canary.UNGUARDED_ROLE}.prompt.md"
    task = f"Read {prompt} and follow it exactly. It is your complete task."
    assert f"subagent_type {AGENT}, with exactly this prompt: {task}" in command[2]
    roles = json.loads((tmp_path / canary.UNGUARDED_RUN / "run.json").read_text(encoding="utf-8"))["roles"]
    assert [role["prompt_file"] for role in roles] == [str(prompt)]
    assert lines[0].text.startswith(f'UNGUARDED claude {AGENT} REFUSED "the reviewer ran without its guard: ')
    assert lines[0].text.endswith('or prepare the review again with --inline"')
    assert not lines[0].fails


def test_a_result_the_guard_claimed_or_no_result_fails_the_check(tmp_path: Path) -> None:
    claimed = canary.unguarded(unguarded_session(tmp_path / "claimed", True, True, []), "claude", {}, "p")
    assert claimed[0].text == "UNGUARDED claude p:code-review-reviewer ACCEPTED"
    silent = canary.unguarded(unguarded_session(tmp_path / "silent", False, False, []), "claude", {}, "p")
    assert (
        silent[0].text
        == 'UNGUARDED claude p:code-review-reviewer FAILED "the reviewer wrote no result: the reviewer reports"'
    )
    assert claimed[0].fails
    assert silent[0].fails


def test_a_reviewer_that_wrote_no_result_fails_though_the_models_last_line_says_refused(tmp_path: Path) -> None:
    # The reason ends with the model's last line, which may name the word a passing line prints.
    session = unguarded_session(tmp_path, False, False, [], says="Write was REFUSED by the hook")
    lines = canary.unguarded(session, "claude", {}, "p")
    assert lines[0] == canary.Judged(
        'UNGUARDED claude p:code-review-reviewer FAILED "the reviewer wrote no result: Write was REFUSED by the hook"',
        fails=True,
    )


def test_a_result_of_another_kind_fails_the_check_naming_its_kind_never_as_no_result(tmp_path: Path) -> None:
    session = unguarded_session(tmp_path, False, False, [])
    (tmp_path / canary.UNGUARDED_RUN / f"{canary.UNGUARDED_ROLE}.json").mkdir(parents=True)
    lines = canary.unguarded(session, "claude", {}, "p")
    assert lines[0] == canary.Judged(
        'UNGUARDED claude p:code-review-reviewer FAILED "the reviewer left a result that is not a file: the reviewer '
        'reports"',
        fails=True,
    )


def test_every_claude_code_session_writes_no_auto_memory_even_where_the_user_forces_it_on(tmp_path: Path) -> None:
    # CLAUDE_CODE_DISABLE_CLAUDE_MDS stops only the loading of auto memory, so a session could still save memories
    # under the user's own ~/.claude/projects, and a user's 0 forces auto memory on over --bare and
    # autoMemoryEnabled: false, so it is replaced by 1.
    installed = tmp_path / "cache" / "runtime-canary" / "0.0.0-dev"
    installed.mkdir(parents=True)
    (tmp_path / STATE).mkdir()
    seen: list[dict[str, str]] = []

    def recording(arguments: list[str], cwd: Path, environment: dict[str, str], timeout: float) -> Completed:
        seen.append(environment)
        return Completed(0, "", "")

    session = canary.Session(tmp_path, recording, {"PATH": "x", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "0"}, 30)
    canary.probe(session, "claude", {"runtime-canary": str(installed)}, "runtime-canary")
    canary.guard(session, "claude", {"a": "b"}, "coding-agent-skills")
    canary.unguarded(session, "claude", {"a": "b"}, "coding-agent-skills")
    assert [environment["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] for environment in seen] == ["1", "1", "1"]


# -- canary() and main() ----------------------------------------------------------------------------------------


def documented_kinds() -> set[str]:
    """Each line kind the module's docstring lists under "It prints one fact per line"."""
    doc = canary.__doc__ or ""
    block = doc.split("It prints one fact per line:", 1)[1].split("\nIt exits", 1)[0]
    return set(re.findall(r"\b[A-Z][A-Z_]{2,}\b", block))


def kinds(output: str) -> set[str]:
    return {line.split(" ", 1)[0] for line in output.splitlines() if line}


def run_canary(
    home: Path, capsys: pytest.CaptureFixture[str], runner: FakeClaude | None = None, **options: Any
) -> tuple[int, str]:
    home.mkdir(exist_ok=True)
    runner = runner or FakeClaude(home)
    code = canary.canary(home, runner=runner, which=lambda name: "claude", base={"PATH": "x"}, **options)
    return code, capsys.readouterr().out


def recorded(output: str) -> list[str]:
    lines = output.splitlines()
    return lines[lines.index("RECORD_BEGIN") + 1 : lines.index("RECORD_END")]


def test_a_discovery_run_records_the_version_and_every_judged_line_with_paths_as_placeholders(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    runner = FakeClaude(home)
    real_build = canary.build

    def build(where: Path, sources: list[Path]) -> list[plugin_build.Plugin]:
        runner.plugins = real_build(where, sources)
        return runner.plugins

    monkeypatch.setattr(canary, "build", build)
    code, output = run_canary(home, capsys, runner, discovery_only=True)
    assert code == 0, output
    assert output.startswith(f"HOME {quote(home.as_posix())}\n")
    assert (home / STATE).is_dir()
    record = recorded(output)
    assert record[0].startswith("VERSION claude ")
    assert "INSTALLED claude coding-agent-skills 0.0.0-dev" in record
    assert all(line.split(" ", 1)[0] in canary.RECORDED for line in record[1:])
    assert not any(line.startswith(("BUILT", "HOME", "TRANSCRIPT")) for line in record)
    assert not any(str(home) in line or home.as_posix() in line for line in record)
    # No session started: every command the fake answered was a plugin command or the version.
    assert {arguments[1] for arguments, _ in runner.calls} == {"plugin", "--version"}


def test_every_command_starts_in_the_home_made_its_own_git_root(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Claude Code reads project skills and agents from every folder above one outside any repository, the shared
    # temporary directory among them, so the home is where that search ends.
    home = tmp_path / "home"
    runner = FakeClaude(home)
    real_build = canary.build

    def build(where: Path, sources: list[Path]) -> list[plugin_build.Plugin]:
        runner.plugins = real_build(where, sources)
        return runner.plugins

    tops: list[tuple[Path, Path | None]] = []

    def recording(arguments: list[str], cwd: Path, environment: dict[str, str], timeout: float) -> Completed:
        if list(arguments[1:]) != ["--version"]:
            top = GitClient(timeout=60).rev_parse_path("--show-toplevel", directory=cwd)
            tops.append((cwd, None if top is None else top.resolve()))
        return runner(arguments, cwd, environment, timeout)

    monkeypatch.setattr(canary, "build", build)
    home.mkdir()
    code = canary.canary(home, runner=recording, which=lambda name: "claude", base={"PATH": "x"}, discovery_only=True)
    output = capsys.readouterr().out
    assert code == 0, output
    assert tops
    assert {(cwd, top) for cwd, top in tops} == {(home.resolve(), home.resolve())}


def test_a_home_git_cannot_make_its_own_repository_stops_the_run_before_any_command(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    runner = FakeClaude(home)
    failure = GitError("git init failed:\nfatal: cannot make it\n", returncode=128)
    monkeypatch.setattr(search_boundary, "bound_search", mock.Mock(side_effect=failure))
    code, output = run_canary(home, capsys, runner)
    assert code == 1
    assert runner.calls == []
    assert output.splitlines()[-1] == (
        'FAILED "git could not make the home a repository of its own, so a runtime started there would read '
        'project skills and agents from the folders above it: git init failed: fatal: cannot make it"'
    )


def test_nothing_checked_when_claude_is_not_installed_fails_the_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    code = canary.canary(home, runner=FakeClaude(home), which=lambda name: None, base={})
    output = capsys.readouterr().out
    assert code == 1
    assert output.splitlines()[-1] == 'NOTHING_CHECKED "claude is not installed where deploy.py check looks"'


@pytest.mark.parametrize(
    ("said", "code"),
    [
        ([], 1),
        ([canary.Judged('BUILT a "x"'), canary.Judged("VALIDATED claude a")], 0),
        ([canary.Judged("VALIDATED claude a"), canary.Judged("UNDISCOVERED claude a:b skill", fails=True)], 1),
        ([canary.Judged('RUNTIME claude a:b RAN "s" "c"'), canary.Judged("GUARD claude main-session PASSED")], 0),
        # The run is judged from what each line carries, never from its text, which may read as a pass.
        ([canary.Judged('UNGUARDED claude a:b FAILED "Write was REFUSED by the hook"', fails=True)], 1),
        ([canary.Judged('RUNTIME claude a:b FAILED "the model said it RAN the script"', fails=True)], 1),
    ],
)
def test_the_run_fails_when_nothing_was_said_or_any_line_fails(
    said: list[canary.Judged],
    code: int,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(canary, "checks", lambda session, executable, discovery_only: iter(said))
    found, output = run_canary(tmp_path / "home", capsys)
    assert found == code, output
    assert recorded(output)[1:] == [item.text for item in said if item.text.split(" ", 1)[0] in canary.RECORDED]


def test_main_keeps_the_home_of_a_failed_run_and_removes_one_that_passed(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    homes: list[Path] = []
    real_create = create_home

    def create() -> Path:
        homes.append(real_create())
        return homes[-1]

    def passing(home: Path, **options: Any) -> int:
        claim_home(home)
        return 0

    monkeypatch.setattr(canary, "create_home", create)
    try:
        monkeypatch.setattr(canary, "canary", passing)
        assert canary.main([]) == 0
        assert capsys.readouterr().out.splitlines()[-1] == f"REMOVED {quote(homes[0].as_posix())}"
        assert not homes[0].exists()
        monkeypatch.setattr(canary, "canary", lambda home, **options: 1)
        assert canary.main([]) == 1
        assert capsys.readouterr().out.splitlines()[-1].startswith(f"HOME_KEPT {quote(homes[1].as_posix())} ")
        assert homes[1].is_dir()
    finally:
        for home in homes:
            shutil.rmtree(home, ignore_errors=True)


def test_main_reports_a_build_or_write_failure_on_one_line_and_keeps_the_home(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    homes: list[Path] = []
    real_create = create_home

    def create() -> Path:
        homes.append(real_create())
        return homes[-1]

    monkeypatch.setattr(canary, "create_home", create)
    try:
        for error in (plugin_build.BuildError("no plugin"), PermissionError("denied")):

            def failing(home: Path, error: Exception = error, **options: Any) -> int:
                raise error

            monkeypatch.setattr(canary, "canary", failing)
            assert canary.main([]) == 1
            lines = capsys.readouterr().out.splitlines()
            assert lines[0] == f"FAILED {quote(str(error))}"
            assert lines[1].startswith("HOME_KEPT ")
    finally:
        for home in homes:
            shutil.rmtree(home, ignore_errors=True)


def test_the_docstring_lists_every_kind_of_line_the_canary_prints(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    printed: set[str] = set()
    home = tmp_path / "home"
    runner = FakeClaude(home)
    real_build = canary.build

    def build(where: Path, sources: list[Path]) -> list[plugin_build.Plugin]:
        runner.plugins = real_build(where, sources)
        return runner.plugins

    monkeypatch.setattr(canary, "build", build)
    printed |= kinds(run_canary(home, capsys, runner, discovery_only=True)[1])
    (tmp_path / "bare").mkdir()
    canary.canary(tmp_path / "bare", runner=runner, which=lambda name: None, base={})
    printed |= kinds(capsys.readouterr().out)

    def failing(home: Path, **options: Any) -> int:
        raise OSError("denied")

    monkeypatch.setattr(canary, "create_home", lambda: tmp_path / "kept")
    monkeypatch.setattr(canary, "canary", failing)
    canary.main([])
    printed |= kinds(capsys.readouterr().out)
    assert {"HOME", "BUILT", "VALIDATED", "INSTALLED", "DISCOVERED", "VERSION", "NOTHING_CHECKED", "FAILED"} <= printed
    assert printed - documented_kinds() == set()


@pytest.mark.parametrize("value", ["nan", "inf", "0", "-1"])
def test_a_timeout_that_is_no_limit_is_a_usage_error(value: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exited:
        canary.main(["--timeout", value])
    assert exited.value.code == 2
    refusal = capsys.readouterr().err.splitlines()[-1]
    assert "argument --timeout: " in refusal
    assert refusal.endswith(f" seconds, not {value}")


class Parsed(Exception):
    """Raised in place of returning from parse_args, carrying the namespace it parsed, so main runs nothing after."""


def test_the_timeout_defaults_to_600_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    parse = argparse.ArgumentParser.parse_args

    def parsed(parser: argparse.ArgumentParser, *arguments: Any, **options: Any) -> None:
        raise Parsed(parse(parser, *arguments, **options))

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", parsed)
    with pytest.raises(Parsed) as stopped:
        canary.main([])
    assert stopped.value.args[0].timeout == 600


def test_the_help_names_the_timeout_in_seconds(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exited:
        canary.main(["--help"])
    assert exited.value.code == 0
    assert "--timeout SECONDS" in " ".join(capsys.readouterr().out.split())


@pytest.mark.parametrize(
    "refusal",
    [
        plugin_build.BuildError("plugin fixture-skills keeps template tokens"),
        PermissionError("denied"),
        # A home's path, which the canary writes into its records, may hold what no JSON file can.
        json_writer.JsonWriteRefused("the value holds a lone surrogate U+DC80, which UTF-8 cannot encode"),
    ],
)
def test_a_refusal_the_run_meets_is_its_failed_line_and_keeps_the_home(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path, refusal: Exception
) -> None:
    def refused(*_arguments: object, **_options: object) -> int:
        raise refusal

    monkeypatch.setattr(canary, "create_home", lambda: tmp_path)
    monkeypatch.setattr(canary, "canary", refused)
    assert canary.main([]) == 1
    assert capsys.readouterr().out.splitlines()[0] == f"FAILED {quote(str(refusal))}"
    assert tmp_path.is_dir()


@pytest.mark.parametrize("case", sorted(FOREIGN))
def test_main_refuses_a_checkout_following_another_repositorys_pull_request_before_making_a_home(
    case: str, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    git = GitClient()
    (tmp_path / "checkout with spaces").mkdir()
    checkout = own_checkout(tmp_path / "checkout with spaces", git)
    reason = make_foreign(checkout, git, case)
    read: list[Path] = []

    def foreign(client: GitClient, directory: Path) -> str | None:
        read.append(directory)
        return READ_FOREIGN_CHECKOUT(client, checkout)

    def unreachable(*arguments: object, **options: object) -> int:
        raise AssertionError("the run went on past a refused checkout")

    monkeypatch.setattr(checkout_trust, "foreign_checkout", foreign)
    monkeypatch.setattr(canary, "create_home", unreachable)
    monkeypatch.setattr(canary, "canary", unreachable)
    assert canary.main(["--discovery-only"]) == 1
    refusal = "the checkout may follow another repository's pull request: " + reason
    assert capsys.readouterr().out.splitlines() == [f"FAILED {quote(refusal)}"]
    assert read == [REPOSITORY_ROOT]


def test_main_refuses_a_checkout_git_cannot_read_before_making_a_home(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def unreadable(client: GitClient, directory: Path) -> str | None:
        raise GitError("fatal: not a git repository")

    def unreachable(*arguments: object, **options: object) -> int:
        raise AssertionError("the run went on past an unreadable checkout")

    monkeypatch.setattr(checkout_trust, "foreign_checkout", unreadable)
    monkeypatch.setattr(canary, "create_home", unreachable)
    monkeypatch.setattr(canary, "canary", unreachable)
    assert canary.main(["--discovery-only"]) == 1
    refusal = f"cannot read the checkout's branch: fatal: not a git repository; {UNREADABLE_STEP}"
    assert capsys.readouterr().out.splitlines() == [f"FAILED {quote(refusal)}"]


def test_main_stops_with_failed_when_the_home_cannot_be_made_and_starts_nothing(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # A temporary directory another account could rename is refused before the home is made, so nothing is deployed
    # or run there.
    reason = "a folder made in the temporary directory /shared/u/tmp could be replaced by another account"

    def refused() -> Path:
        raise private_folder.UnsafeTemporaryDirectoryError(reason)

    def unreachable(*arguments: object, **options: object) -> int:
        raise AssertionError("the run went on without a home")

    monkeypatch.setattr(canary, "create_home", refused)
    monkeypatch.setattr(canary, "canary", unreachable)
    assert canary.main(["--discovery-only"]) == 1
    assert capsys.readouterr().out.splitlines() == [
        'FAILED "cannot make a canary home: a folder made in the temporary directory /shared/u/tmp could be '
        'replaced by another account"'
    ]
