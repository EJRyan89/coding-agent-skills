"""Fixture tests for tests/validation/repository_hygiene.py.

Each policy fails on a violating input and passes on a conforming one.
"""

from __future__ import annotations

import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

from repository_hygiene import (
    dated_row_references,
    private_references,
    release_versions,
    tracked_settings_problems,
)

# Pinned here as literals, not read back from the policy's constants.
SCHEMA = "https://json.schemastore.org/claude-code-settings.json"
ATTRIBUTION_OFF = {"commit": "", "pr": "", "sessionUrl": False}


class RepositoryHygieneFixtures(unittest.TestCase):
    def test_tracked_settings_policy_pins_the_keys_the_schema_and_no_attribution(self) -> None:
        self.assertEqual([], tracked_settings_problems({"$schema": SCHEMA, "attribution": ATTRIBUTION_OFF}))
        # The tracked settings hold no hook.
        self.assertEqual(
            ["tracked settings may not set hooks"],
            tracked_settings_problems({"$schema": SCHEMA, "hooks": {}, "attribution": ATTRIBUTION_OFF}),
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

    def test_a_private_reference_scan_given_no_file_reports_that_it_measured_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            self.assertEqual(
                ["no file was read, so the hygiene scan policy could not judge anything"],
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
                # A Kelvin sign, which is no drive's letter and which no organization's name holds.
                "drive.md": "\u212a:\\" + "Users\\someuser\\tools\n",
                "kelvin.md": f"https://github.com/\u212a{'-internal'}/tools\n",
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
    settings: dict[str, object] = {"$schema": SCHEMA}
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
    @staticmethod
    def link_folder(target: Path, link: Path) -> None:
        """A real link to a folder: a junction on Windows, which needs no privilege, else a symbolic link."""
        if sys.platform == "win32":
            import _winapi

            _winapi.CreateJunction(str(target), str(link))
        else:
            link.symlink_to(target, target_is_directory=True)

    @unittest.skipIf(
        sys.platform == "win32", "a symbolic link needs a privilege there, and only work on this repository runs this"
    )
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

    def test_a_link_whose_target_windows_cannot_read_is_named_rather_than_raising(self) -> None:
        # Windows's os.readlink reads only a symbolic link or a junction and raises ValueError for another reparse
        # point, such as an app execution alias, so the policy names the path rather than ending in a traceback.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "folder").mkdir()
            self.link_folder(root / "folder", root / "alias")
            with mock.patch("os.readlink", side_effect=ValueError("not a symbolic link")):
                found = private_references(root, [root / "alias"])
            self.assertEqual(["alias: a link whose target cannot be read: not a symbolic link"], found)


def test_a_path_that_cannot_be_examined_fails_the_policy_rather_than_passing() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        (root / "notes.md").write_text("nothing here\n", encoding="utf-8")

        def refused(self: Path) -> object:
            raise PermissionError(13, "Permission denied", str(self))

        with mock.patch.object(Path, "lstat", refused), pytest.raises(PermissionError):
            private_references(root, [root / "notes.md"])


# A day built at run time, so this suite's own text names no row by a date and the policy reading it passes.
DAY = "-".join(("2026", "11", "15"))


@pytest.mark.parametrize(
    "line",
    [
        f"This narrows the {DAY} row on the guard and the check.",
        f"(Retired by the {DAY} rows on the program allow-list, below.)",
        f"The {DAY} decision below says so.",
        f"as a {DAY} ruling records",
        f"# Pinned contract values of its {DAY} refinement of that row.",
        f"the {DAY} entry",
        f"the maintainer's decision of {DAY}",
        f"[#6](url) and its design comment of {DAY}",
        f"the maintainer's design positions of {DAY}",
        f"the user's amendment of {DAY}",
        f"the approved scope of {DAY}",
        f"the rows of {DAY}",
        f"its ruling on {DAY}",
    ],
)
def test_a_row_or_decision_named_by_its_date_is_reported(line: str, tmp_path: Path) -> None:
    (tmp_path / "doc.md").write_text(f"First line.\n{line}\n", encoding="utf-8")
    assert dated_row_references(tmp_path, [tmp_path / "doc.md"]) == [f"doc.md:2: {line}"]


@pytest.mark.parametrize(
    "line",
    [
        "This narrows the row on the guard and the check.",
        f"Measured on {DAY} on a machine.",
        f'entry = {{"merged_since": "{DAY}"}}',
        f'rows["{DAY[:7]},octo"]',
        f"the {DAY}T08:00:00Z watermark",
        f"Revised {DAY}: a plugin ships beside the deployer.",
    ],
)
def test_a_date_that_names_no_row_or_decision_is_not_reported(line: str, tmp_path: Path) -> None:
    (tmp_path / "doc.md").write_text(line + "\n", encoding="utf-8")
    assert dated_row_references(tmp_path, [tmp_path / "doc.md"]) == []


def test_a_dated_row_reference_is_read_in_python_markdown_and_yaml_alone(tmp_path: Path) -> None:
    line = f"the {DAY} row on scripts"
    names = ["a.py", "b.md", "c.yml", "d.yaml", "e.txt", "f.json", "g.ps1"]
    for name in names:
        (tmp_path / name).write_text(line + "\n", encoding="utf-8")
    found = dated_row_references(tmp_path, [tmp_path / name for name in names])
    assert found == [f"{name}:1: {line}" for name in ("a.py", "b.md", "c.yml", "d.yaml")]


def test_the_upgrade_notes_and_the_fixtures_may_name_a_row_by_its_date(tmp_path: Path) -> None:
    line = f"the {DAY} row on scripts"
    names = ["docs/upgrade-notes.md", "tests/fixtures/skill-evals/a.md", "docs/design.md", "tests/validation/x.py"]
    for name in names:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(line + "\n", encoding="utf-8")
    found = dated_row_references(tmp_path, [tmp_path / name for name in names])
    assert found == [f"docs/design.md:1: {line}", f"tests/validation/x.py:1: {line}"]


def test_a_dated_row_reference_scan_given_no_file_reports_that_it_measured_nothing(tmp_path: Path) -> None:
    assert dated_row_references(tmp_path, []) == [
        "no file was read, so the hygiene scan policy could not judge anything"
    ]


def test_a_tracked_file_missing_from_the_working_tree_is_skipped(tmp_path: Path) -> None:
    assert dated_row_references(tmp_path, [tmp_path / "gone.md"]) == []


def write_release_documents(root: Path, design: str, releases: list[str]) -> None:
    (root / "docs").mkdir()
    (root / "docs" / "design.md").write_text(f"# Design\n\n{design}\n", encoding="utf-8")
    headings = "".join(f"## {release}\n\n### A note\n\n" for release in releases)
    (root / "docs" / "upgrade-notes.md").write_text(f"# Upgrade notes\n\n{headings}", encoding="utf-8")


@pytest.mark.parametrize(
    "line",
    [
        "| A row | The large change then stopped being rare: in the v0.13.0 fixes every gate stopped. | #1 | x |",
        "The skill was retired, and removed in v0.2.0.",
        "every v0.9.0 installation whose clone already held v0.10.0 stopped",
        "the first release, v0.1.0, had no notes",
        "so the fix lands in v0.17.0",
        "the v0.14 audit",
    ],
)
def test_a_release_of_this_repository_named_in_the_design_document_is_reported(line: str, tmp_path: Path) -> None:
    write_release_documents(tmp_path, line, ["v0.16.0", "v0.2.0"])
    assert release_versions(tmp_path) == [f"docs/design.md:3: {line}"]


@pytest.mark.parametrize(
    "line",
    [
        "written from marked v15.0.0's published source; v15.0.12, the latest v15 release checked",
        "against marked 17.0.5 with Claude Code's walk",
        "the supported runtime is Claude Code 2.1.332",
        "every release before `1.0.0` is a pre-release",
        "the release after it was refused",
        "[#4356](https://github.com/EJRyan89/coding-agent-skills/issues/4356)",
    ],
)
def test_a_version_that_is_no_release_of_this_repository_is_not_reported(line: str, tmp_path: Path) -> None:
    write_release_documents(tmp_path, line, ["v0.16.0", "v0.2.0"])
    assert release_versions(tmp_path) == []


def test_a_release_of_a_later_major_series_is_read_from_the_upgrade_notes(tmp_path: Path) -> None:
    write_release_documents(tmp_path, "v1.0.0 and v0.13.0 and marked v15.0.0", ["v1.2.0", "v1.0.0", "v0.16.0"])
    assert release_versions(tmp_path) == ["docs/design.md:3: v1.0.0 and v0.13.0 and marked v15.0.0"]


def test_upgrade_notes_that_record_no_release_fail_the_version_scan(tmp_path: Path) -> None:
    write_release_documents(tmp_path, "removed in v0.2.0", [])
    assert release_versions(tmp_path) == [
        "docs/upgrade-notes.md records no release, so no version in docs/design.md can be told from a release"
    ]


def test_a_missing_design_document_or_upgrade_notes_fails_the_version_scan(tmp_path: Path) -> None:
    write_release_documents(tmp_path, "removed in v0.2.0", ["v0.2.0"])
    (tmp_path / "docs" / "design.md").unlink()
    assert release_versions(tmp_path) == ["docs/design.md is missing, so the version scan read nothing"]
    (tmp_path / "docs" / "upgrade-notes.md").unlink()
    assert release_versions(tmp_path) == ["docs/upgrade-notes.md is missing, so the version scan read nothing"]


def test_a_release_heading_whose_major_is_past_the_digit_limit_is_refused_naming_the_notes(tmp_path: Path) -> None:
    write_release_documents(tmp_path, "removed in v0.2.0", ["v" + "1" * 4301 + ".0.0", "v0.2.0"])
    refusal = "docs/upgrade-notes.md: a release heading's major is no whole number"
    with pytest.raises(ValueError, match=f"^{re.escape(refusal)}$"):
        release_versions(tmp_path)
