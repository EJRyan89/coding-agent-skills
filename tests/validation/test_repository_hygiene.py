"""Fixture tests for tests/validation/repository_hygiene.py.

Each policy fails on a violating input and passes on a conforming one.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

from repository_hygiene import (
    hub_guard_failure_problems,
    hub_guard_matcher_problems,
    private_references,
    tracked_settings_problems,
)

# Pinned here as literals, not read back from the policy's constants.
SCHEMA = "https://json.schemastore.org/claude-code-settings.json"
ATTRIBUTION_OFF = {"commit": "", "pr": "", "sessionUrl": False}


class RepositoryHygieneFixtures(unittest.TestCase):
    def test_tracked_settings_policy_pins_the_keys_the_schema_and_no_attribution(self) -> None:
        self.assertEqual(
            [], tracked_settings_problems({"$schema": SCHEMA, "hooks": {}, "attribution": ATTRIBUTION_OFF})
        )
        self.assertEqual([], tracked_settings_problems({"attribution": ATTRIBUTION_OFF}))
        self.assertEqual(
            ["tracked settings may not set model", "tracked settings may not set permissions"],
            tracked_settings_problems(
                {"attribution": ATTRIBUTION_OFF, "permissions": {"allow": ["Bash"]}, "model": "opus"}
            ),
        )
        self.assertEqual(
            ["$schema is 'https://example.com/other.json', not " + SCHEMA],
            tracked_settings_problems({"$schema": "https://example.com/other.json", "attribution": ATTRIBUTION_OFF}),
        )

    def test_hub_guard_failure_policy_requires_the_hook_to_block_when_it_fails(self) -> None:
        command = 'python -B "$CLAUDE_PROJECT_DIR/tools/hub_guard.py"'

        def settings(**handler: object) -> dict[str, object]:
            group = {"matcher": "Bash", "hooks": [{"type": "command", "command": command, **handler}]}
            return {"hooks": {"PreToolUse": [group]}}

        self.assertEqual([], hub_guard_failure_problems(settings(onFailure="block")))
        self.assertEqual(
            ["the hub guard's hook declares onFailure None, not 'block'"], hub_guard_failure_problems(settings())
        )
        self.assertEqual(
            ["the hub guard's hook declares onFailure 'continue', not 'block'"],
            hub_guard_failure_problems(settings(onFailure="continue")),
        )
        # Settings that run no hub guard hook give the policy nothing to hold, which is a refusal, never a pass.
        missing = ["no PreToolUse hook runs tools/hub_guard.py"]
        self.assertEqual(missing, hub_guard_failure_problems({}))
        other: dict[str, object] = {
            "hooks": {"PreToolUse": [{"hooks": [{"type": "command", "command": "python -B other.py"}]}]}
        }
        self.assertEqual(missing, hub_guard_failure_problems(other))

    def test_hub_guard_matcher_policy_detects_a_missing_tool_or_hook(self) -> None:
        command = 'python -B "$CLAUDE_PROJECT_DIR/tools/hub_guard.py"'

        def settings(matcher: str, hook_command: str = command) -> dict[str, object]:
            group = {"matcher": matcher, "hooks": [{"type": "command", "command": hook_command}]}
            return {"hooks": {"PreToolUse": [group]}}

        every = "Edit|Write|NotebookEdit|Bash|PowerShell|Monitor"
        self.assertEqual([], hub_guard_matcher_problems(settings(every)))
        self.assertEqual([], hub_guard_matcher_problems(settings("*")))
        # A name no tool the guard reads carries, such as the retired MultiEdit, is dead weight in the matcher.
        self.assertEqual(
            ["the hub guard's hook names MultiEdit, which is no tool the guard reads"],
            hub_guard_matcher_problems(settings(f"{every}|MultiEdit")),
        )
        # The tracked command checks the opt-in before starting Python; the guard it runs is still the one matched.
        gated = '[ "$(git config --type=bool --get coding-agent-skills.hubGuard)" = true ] || exit 0; ' + command
        self.assertEqual([], hub_guard_matcher_problems(settings(every, gated)))
        self.assertEqual(
            ["the hub guard's hook does not match the PowerShell tool"],
            hub_guard_matcher_problems(settings("Edit|Write|NotebookEdit|Bash|Monitor")),
        )
        # Monitor runs a shell command, so a matcher naming every editing tool and both shells still misses one.
        self.assertEqual(
            ["the hub guard's hook does not match the Monitor tool"],
            hub_guard_matcher_problems(settings("Edit|Write|NotebookEdit|Bash|PowerShell")),
        )
        self.assertEqual(
            ["the hub guard's hook does not match the Bash tool", "the hub guard's hook does not match the Write tool"],
            hub_guard_matcher_problems(settings("Edit|NotebookEdit|PowerShell|Monitor")),
        )
        broken_settings: list[dict[str, object]] = [
            settings("Bash|PowerShell", "python -B tools/other.py guard"),
            # The command from before the guard moved into its own module.
            settings(every, 'python -B "$CLAUDE_PROJECT_DIR/tools/worktrees.py" guard'),
            {},
            {"hooks": {}},
        ]
        for broken in broken_settings:
            with self.subTest(settings=broken):
                self.assertEqual(["no PreToolUse hook runs tools/hub_guard.py"], hub_guard_matcher_problems(broken))

    def test_a_private_reference_scan_given_no_file_reports_that_it_measured_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            self.assertEqual(
                ["no file was scanned, so the scan could not measure anything"],
                private_references(Path(temporary), []),
            )

    def test_private_reference_scan_detects_each_pattern(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            # Each sample is split so this source file does not match the scan it tests.
            allowed = "C:/" + "Users/YourName/GitHub and C:\\" + "Users\\YourName\\scoop"
            user = "C:\\" + "Users\\someuser\\GitHub"
            forward = "c:/" + "users/Someuser/tools"
            synced = "One" + "Drive - Contoso"
            internal = "github.com/contoso" + "-internal/tools"
            samples = {
                "allowed.md": f"{allowed}\n",
                "user.md": f"Install to {user}\n",
                "forward.md": f"see {forward}\n",
                "synced.md": f"C:/Data/{synced}/notes\n",
                "internal.md": f"https://{internal}\n",
                "public.md": "https://github.com/contoso/tools-internal-docs\n",
            }
            for name, content in samples.items():
                (root / name).write_text(content, encoding="utf-8")
            self.assertEqual(
                [
                    f"forward.md:1: see {forward}",
                    f"internal.md:1: https://{internal}",
                    f"synced.md:1: C:/Data/{synced}/notes",
                    f"user.md:1: Install to {user}",
                ],
                private_references(root, [root / name for name in samples]),
            )

    def test_a_reference_is_reported_on_the_line_a_reader_numbers(self) -> None:
        # A line separator or a form feed ends no line, so the reference after one is on the line they sit in.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            user = "C:\\" + "Users\\someuser\\GitHub"
            (root / "notes.md").write_text(f"one\u2028two {user}\nthree\x0c{user}\rfour {user}\n", "utf-8")
            self.assertEqual(
                [
                    f"notes.md:1: one\u2028two {user}",
                    f"notes.md:2: three\x0c{user}",
                    f"notes.md:3: four {user}",
                ],
                private_references(root, [root / "notes.md"]),
            )


@pytest.mark.parametrize(
    "attribution",
    [
        pytest.param(None, id="missing"),
        pytest.param({"commit": "", "pr": ""}, id="no session link setting"),
        pytest.param({"commit": "Co-Authored-By: someone", "pr": "", "sessionUrl": False}, id="commit trailer"),
        pytest.param({"commit": "", "pr": "Generated", "sessionUrl": False}, id="pull request footer"),
        pytest.param({"commit": "", "pr": "", "sessionUrl": True}, id="session link"),
        pytest.param({"commit": "", "pr": "", "sessionUrl": False, "extra": 1}, id="extra key"),
    ],
)
def test_tracked_settings_with_any_other_attribution_fail(attribution: dict[str, object] | None) -> None:
    settings: dict[str, object] = {"hooks": {}}
    if attribution is not None:
        settings["attribution"] = attribution
    assert [f"attribution is {attribution!r}, not {ATTRIBUTION_OFF!r}"] == tracked_settings_problems(settings)


def joined(*parts: str) -> str:
    """One text joined from parts, so this source never holds a whole form the policy matches."""
    return "".join(parts)


def reported(text: str) -> list[str]:
    """What the private-reference policy reports for one file holding `text` as its one line."""
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        (root / "notes.md").write_text(f"{text}\n", encoding="utf-8")
        return private_references(root, [root / "notes.md"])


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(joined("/", "Users/someuser/GitHub"), id="macos-home"),
        pytest.param(joined("/", "Users/jürgen/x"), id="macos-home-past-ascii"),
        pytest.param(joined("/", "home/café/x"), id="linux-home-past-ascii"),
        pytest.param(joined("/", "home/dev/work"), id="linux-home-dev"),
        pytest.param(joined("/", "home/j/x"), id="linux-home-one-letter"),
        pytest.param(joined("/", "home/youth/x"), id="a-name-that-starts-with-a-placeholder"),
        pytest.param(joined("/", "Users/someone2/x"), id="a-name-that-starts-with-another"),
        pytest.param(joined("/", "home/someone-else/x"), id="a-placeholder-then-a-hyphen"),
        pytest.param(joined("/", "home/you.smith/x"), id="a-placeholder-then-a-dot"),
        pytest.param(joined("/", "Users/you@corp/x"), id="a-placeholder-then-an-at"),
        pytest.param(joined("/", "home/you\u0308rgen/x"), id="a-placeholder-then-a-combining-mark"),
        pytest.param(joined("C:", "\\Users\\you\u0301\\x"), id="windows-placeholder-then-a-combining-mark"),
        pytest.param(joined("C:", "\\Users\\Publicity\\x"), id="a-name-that-starts-with-public"),
        pytest.param(joined("/", "home//someuser/x"), id="repeated-separator-after-home"),
        pytest.param(joined("/", "Users//someuser/x"), id="repeated-separator-after-users"),
        pytest.param(joined("/", "System/Volumes/Data/Users/someuser/x"), id="macos-data-volume"),
        pytest.param(joined("/", "Volumes/Backup Disk/Users/someuser/x"), id="macos-other-disk"),
        pytest.param(joined("\\\\", "server\\c$\\Users\\someuser\\x"), id="administrative-share"),
        pytest.param(joined("\\\\\\\\", "server\\\\c$\\\\Users\\\\someuser"), id="escaped-administrative-share"),
        pytest.param(joined("/", "home/a@b/x"), id="linux-home-with-at"),
        pytest.param(joined("file:///", "Users/someuser/x"), id="file-url"),
        pytest.param(joined("cd '/", "home/someuser'"), id="quoted"),
        pytest.param(joined("/", "var/home/someuser/src"), id="fedora-atomic-home"),
        pytest.param(joined("D:", "\\Users\\someuser\\x"), id="another-drive"),
        pytest.param(joined('"C:', '\\\\Users\\\\someuser\\\\x"'), id="escaped-in-json"),
        pytest.param(joined("C:", "\\Documents and Settings\\someuser"), id="documents-and-settings"),
        pytest.param(joined("/", "c/Users/someuser/x"), id="git-bash"),
        pytest.param(joined("/", "cygdrive/c/Users/someuser/x"), id="cygwin"),
        pytest.param(joined("/", "mnt/c/Users/someuser/x"), id="wsl-drive"),
        pytest.param(joined("\\\\", "wsl.localhost\\Ubuntu\\home\\someuser"), id="wsl-home-from-windows"),
        pytest.param(joined("\\\\", "wsl$\\Ubuntu\\home\\someuser"), id="wsl-dollar-home-from-windows"),
        pytest.param(
            joined("~/Library/", "CloudStorage/", "One", "Drive-Fixture Org/notes"), id="macos-business-drive"
        ),
        pytest.param(joined("~/Library/", "CloudStorage/", "GoogleDrive-someuser@example.com/x"), id="google-drive"),
    ],
)
def test_a_profile_home_or_synced_folder_of_any_platform_is_reported(text: str) -> None:
    assert reported(text) == [f"notes.md:1: {text}"]


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(joined("/", "home/you/src"), id="linux-placeholder"),
        pytest.param(joined("/", "Users/you/GitHub"), id="macos-placeholder"),
        pytest.param(joined("/", "home/someone/x"), id="linux-someone"),
        pytest.param(joined("/", "Users/someone"), id="macos-someone-at-the-end"),
        pytest.param(joined("C:", "\\Users\\someone\\x"), id="windows-someone"),
        pytest.param(joined("/", "home/YOU/x"), id="a-placeholder-in-upper-case"),
        pytest.param(joined("C:", "\\Users\\Someone\\x"), id="a-placeholder-capitalized"),
        pytest.param(joined("/", "Volumes/Backup Disk/Users/you/x"), id="macos-other-disk-placeholder"),
        pytest.param(joined("\\\\", "server\\c$\\Users\\YourName"), id="administrative-share-placeholder"),
        pytest.param(joined("C:", "\\Users"), id="windows-profiles-folder"),
        pytest.param(joined("C:", "\\Users\\"), id="windows-profiles-folder-with-separator"),
        pytest.param(joined("C:", "\\Users\\<name>\\x"), id="windows-angle-placeholder"),
        pytest.param(joined("C:", "\\Users\\%USERNAME%\\x"), id="windows-variable"),
        pytest.param(joined("D:", "\\Users\\$env:USERNAME"), id="powershell-variable"),
        pytest.param(joined("C:", "\\Users\\Public\\Documents"), id="windows-public-folder"),
        pytest.param(joined("c:", "/users/PUBLIC"), id="windows-public-folder-in-upper-case"),
        pytest.param(joined("../", "home/someuser"), id="a-relative-parent"),
        pytest.param(joined('"C:', '\\\\Users\\\\YourName\\\\x"'), id="escaped-placeholder"),
        pytest.param(joined("/", "mnt/c/Users/YourName/x"), id="wsl-placeholder"),
        pytest.param(joined("https://github.com/", "users/someuser/projects/1"), id="github-users-url"),
        pytest.param(joined("https://example.com/", "home/someuser"), id="url-path"),
        pytest.param(joined("<temp>/", "home/.codex/skills"), id="fixture-home-folder"),
        pytest.param(joined("/", "home/.agents/skills"), id="dot-folder-under-home"),
        pytest.param(joined("/", "home/$USER/x"), id="shell-variable"),
        pytest.param(joined("/", "Users/<name>/x"), id="angle-placeholder"),
        pytest.param(joined("/", "users/someuser/x"), id="lower-case-unix-home"),
        pytest.param(joined("~/Library/", "CloudStorage/Dropbox/x"), id="dropbox"),
        pytest.param("~/.agents/skills", id="tilde"),
    ],
)
def test_a_placeholder_and_a_path_that_names_no_one_are_not_reported(text: str) -> None:
    assert reported(text) == []


def test_a_path_that_names_a_synced_folder_is_reported_whatever_its_contents() -> None:
    # A relative path never starts at a root, so of the forms only the drive-sync and CloudStorage ones reach one.
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        synced = root / joined("One", "Drive - Fixture Org") / "readme.md"
        cloud = root / "Library" / "CloudStorage" / joined("One", "Drive-Fixture") / "a.md"
        for path in (synced, cloud):
            path.parent.mkdir(parents=True)
            path.write_text("nothing here\n", encoding="utf-8")
        assert private_references(root, [synced, cloud]) == [
            joined("Library/CloudStorage/", "One", "Drive-Fixture/a.md: path"),
            joined("One", "Drive - Fixture Org/readme.md: path"),
        ]


def test_a_path_where_nothing_is_reports_its_name_alone() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        gone = root / joined("One", "Drive - Fixture Org") / "gone.md"
        assert private_references(root, [gone, root / "missing.md"]) == [
            joined("One", "Drive - Fixture Org/gone.md: path")
        ]


def test_a_path_under_a_file_reports_its_name_alone() -> None:
    # A tracked path whose parent the working tree holds as a file has nothing to read.
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        (root / joined("One", "Drive - Fixture Org")).write_text("a file\n", encoding="utf-8")
        under = root / joined("One", "Drive - Fixture Org") / "notes.md"
        assert private_references(root, [under]) == [joined("One", "Drive - Fixture Org/notes.md: path")]


class PrivateReferenceLinkTests(unittest.TestCase):
    @unittest.skipIf(sys.platform == "win32", "a symbolic link needs a privilege on Windows")
    def test_a_link_is_reported_by_its_target_and_never_read_through(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            private = joined("/", "home/someuser/tools")
            (root / "folder").mkdir()
            (root / "private.md").write_text(f"see {private}\n", encoding="utf-8")
            (root / "to-nothing").symlink_to(private)
            (root / "to-folder").symlink_to(root / "folder", target_is_directory=True)
            (root / "to-file").symlink_to("private.md")
            (root / "folder-link").symlink_to(private, target_is_directory=True)
            links = [root / name for name in ("to-nothing", "to-folder", "to-file", "folder-link")]
            self.assertEqual(
                [f"folder-link: link to {private}", f"to-nothing: link to {private}"],
                private_references(root, links),
            )


def test_a_path_that_cannot_be_examined_fails_the_policy_rather_than_passing() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        (root / "notes.md").write_text("nothing here\n", encoding="utf-8")

        def refused(self: Path) -> object:
            raise PermissionError(13, "Permission denied", str(self))

        with mock.patch.object(Path, "lstat", refused), pytest.raises(PermissionError):
            private_references(root, [root / "notes.md"])
