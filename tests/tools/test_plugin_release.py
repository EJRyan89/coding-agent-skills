"""Regression suite for tools/plugin_release.py: building a release's plugin archives from its tag, pinning them in the
marketplace, and checking the pins, on a throwaway checkout."""

from __future__ import annotations

import hashlib
import io
import json
import re
import shlex
import subprocess
import sys
import tempfile
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import json_writer
from fixture_template import FixtureTemplate, repository_shape
from markdown_sections import markdown_section, prose_code_spans
from presence_denial import denied
from text_lines import text_lines

from deployer import source_ref
from deployer.errors import DEBUG_HINT, DeployError
from tools import plugin_canary, plugin_release

REPOSITORY = "https://github.com/owner/fixture-skills"


def git(root: Path, *arguments: str) -> None:
    subprocess.run(["git", "-C", str(root), *arguments], check=True, capture_output=True)


def write(root: Path, relative: str, text: str) -> None:
    (root / relative).parent.mkdir(parents=True, exist_ok=True)
    (root / relative).write_bytes(text.encode("utf-8"))


def marketplace(root: Path) -> dict[str, Any]:
    found: dict[str, Any] = json.loads((root / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    return found


def build_checkout(root: Path) -> None:
    """A checkout of a one-skill source, its release v1.2.3 tagged."""
    write(root, "source.json", json.dumps({"id": "test/fixture-skills"}))
    write(
        root, "skills/alpha/SKILL.md", "---\nname: alpha\ndescription: Does alpha. Use it when asked.\n---\n\nBody.\n"
    )
    write(root, "deploy-meta/alpha.json", json.dumps({"required_vars": [], "shared_deps": []}))
    write(root, ".claude/skills/.keep", "")
    write(root, ".claude-plugin/README.md", "# Fixture skills\n")
    old = {"source": "archive", "url": f"{REPOSITORY}/releases/download/v1.2.2/fixture-skills.zip"}
    entry = {"name": "fixture-skills", "description": "Fixture.", "repository": REPOSITORY, "source": old}
    write(root, ".claude-plugin/marketplace.json", json.dumps({"name": "fixture", "plugins": [entry]}, indent=2) + "\n")
    git(root, "init", "-q", "-b", "main")
    git(root, "add", "-A")
    git(root, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.com", "commit", "-q", "-m", "release")
    git(root, "tag", "v1.2.3")


# Building the checkout starts four git processes, so each process builds it once and each test gets a copy.
CHECKOUT = FixtureTemplate("Checkout With Spaces", build_checkout)


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    """A copy of the checkout under a folder whose name has spaces."""
    return CHECKOUT.copy(tmp_path / "Checkout With Spaces")


def test_a_copied_checkout_matches_a_freshly_built_one(tmp_path: Path) -> None:
    (tmp_path / "fresh" / "checkout").mkdir(parents=True)
    build_checkout(tmp_path / "fresh" / "checkout")
    CHECKOUT.copy(tmp_path / "copied" / "checkout")
    assert repository_shape(tmp_path / "fresh", ["checkout"]) == repository_shape(tmp_path / "copied", ["checkout"])


def run(arguments: list[str]) -> tuple[int, list[str]]:
    output = io.StringIO()
    with redirect_stdout(output):
        code = plugin_release.main(arguments)
    return code, output.getvalue().splitlines()


def test_build_writes_the_tags_archive_and_pins_the_marketplace_to_its_release_asset(
    checkout: Path, tmp_path: Path
) -> None:
    # The checkout moves on after the tag; the archive still holds what the tag holds.
    write(checkout, "skills/alpha/SKILL.md", "---\nname: alpha\ndescription: Changed.\n---\n\nLater.\n")
    code, lines = run(["build", "v1.2.3", "--root", str(checkout), "--output", str(tmp_path / "assets")])
    assert code == 0, lines
    archive = (tmp_path / "assets").resolve() / "fixture-skills.zip"
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    assert lines == [f'ARCHIVE fixture-skills "{archive}" {digest}', f"PINNED fixture-skills v1.2.3 {digest}"]
    with zipfile.ZipFile(archive) as opened:
        assert opened.read("skills/alpha/SKILL.md").endswith(b"\n\nBody.\n")
        assert json.loads(opened.read(".claude-plugin/plugin.json"))["version"] == "1.2.3"
        assert opened.read("README.md") == b"# Fixture skills\n"
    url = f"{REPOSITORY}/releases/download/v1.2.3/fixture-skills.zip"
    assert marketplace(checkout)["plugins"] == [
        {
            "name": "fixture-skills",
            "description": "Fixture.",
            "repository": REPOSITORY,
            "source": {"source": "archive", "url": url, "sha256": digest},
        }
    ]
    code, lines = run(["check", "--root", str(checkout)])
    assert (code, lines) == (0, ["PIN_MATCHES fixture-skills v1.2.3"])


def test_the_pinned_marketplace_is_written_as_committed_text_two_space_indented_with_text_past_ascii_kept(
    checkout: Path, tmp_path: Path
) -> None:
    # The marketplace is a committed file a diff reads, so its bytes are its format, and it stays readable by all.
    document = marketplace(checkout)
    document["plugins"][0]["description"] = "Fixture café."
    write(checkout, ".claude-plugin/marketplace.json", json.dumps(document) + "\n")
    code, lines = run(["build", "v1.2.3", "--root", str(checkout), "--output", str(tmp_path / "assets")])
    assert code == 0, lines
    digest = lines[-1].rsplit(" ", 1)[1]
    url = f"{REPOSITORY}/releases/download/v1.2.3/fixture-skills.zip"
    path = checkout / ".claude-plugin" / "marketplace.json"
    assert (
        path.read_bytes()
        == (
            '{\n  "name": "fixture",\n  "plugins": [\n    {\n      "name": "fixture-skills",\n'
            '      "description": "Fixture café.",\n'
            f'      "repository": "{REPOSITORY}",\n      "source": {{\n        "source": "archive",\n'
            f'        "url": "{url}",\n        "sha256": "{digest}"\n      }}\n    }}\n  ]\n}}\n'
        ).encode()
    )
    if sys.platform != "win32":  # Windows keeps no permission bits but read-only
        assert path.stat().st_mode & 0o777 == 0o644


def test_check_reports_a_pin_that_differs_from_the_rebuild_and_an_entry_with_no_pin(checkout: Path) -> None:
    document = marketplace(checkout)
    url = f"{REPOSITORY}/releases/download/v1.2.3/fixture-skills.zip"
    document["plugins"] = [
        {"name": "fixture-skills", "source": {"source": "archive", "url": url, "sha256": "0" * 64}},
        {"name": "other", "source": "./other"},
        {
            "name": "ghost",
            "source": {
                "source": "archive",
                "url": f"{REPOSITORY}/releases/download/v1.2.3/ghost.zip",
                "sha256": "1" * 64,
            },
        },
    ]
    write(checkout, ".claude-plugin/marketplace.json", json.dumps(document))
    code, lines = run(["check", "--root", str(checkout)])
    assert code == 1
    assert lines[0].startswith(f"PIN_DIFFERS fixture-skills v1.2.3 {'0' * 64} ")
    assert lines[1] == 'UNPINNED other "its source names no release asset with a sha256"'
    assert lines[2] == 'UNPINNED ghost "v1.2.3 makes no plugin of this name"'


@pytest.mark.parametrize(
    ("tag", "reason"),
    [
        ("v1.2.3-rc.1", "v1.2.3-rc.1 is not a release tag"),
        ("v9.9.9", "--at v9.9.9 names no commit"),
    ],
)
def test_build_refuses_a_tag_that_is_no_release_the_checkout_holds(
    checkout: Path, tmp_path: Path, tag: str, reason: str
) -> None:
    before = marketplace(checkout)
    code, lines = run(["build", tag, "--root", str(checkout), "--output", str(tmp_path / "assets")])
    assert code == 1
    assert lines[0].startswith("FAILED ")
    assert reason in lines[0]
    assert marketplace(checkout) == before
    assert not (tmp_path / "assets").exists()


def test_build_refuses_an_entry_with_no_repository_before_writing_anything(checkout: Path, tmp_path: Path) -> None:
    document = marketplace(checkout)
    del document["plugins"][0]["repository"]
    write(checkout, ".claude-plugin/marketplace.json", json.dumps(document))
    code, lines = run(["build", "v1.2.3", "--root", str(checkout), "--output", str(tmp_path / "assets")])
    assert code == 1
    assert lines == ["FAILED marketplace entry fixture-skills names no https repository its release assets live under"]
    assert "sha256" not in json.dumps(marketplace(checkout))
    assert not (tmp_path / "assets").exists()


def test_build_refuses_an_entry_after_an_earlier_one_before_writing_anything(checkout: Path, tmp_path: Path) -> None:
    # A release of two plugins, the second of whose entries names no repository.
    write(
        checkout,
        "skills/solo/SKILL.md",
        "---\nname: solo\ndescription: Does solo. Use it when asked.\n---\n\nBody.\n",
    )
    write(checkout, "deploy-meta/solo.json", json.dumps({"required_vars": [], "shared_deps": [], "opt_in": True}))
    document = marketplace(checkout)
    document["plugins"].append({"name": "fixture-skills-solo", "description": "Solo.", "source": "./solo"})
    write(checkout, ".claude-plugin/marketplace.json", json.dumps(document))
    git(checkout, "add", "-A")
    git(checkout, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.com", "commit", "-q", "-m", "solo")
    git(checkout, "tag", "v1.2.4")
    before = (checkout / ".claude-plugin" / "marketplace.json").read_bytes()
    code, lines = run(["build", "v1.2.4", "--root", str(checkout), "--output", str(tmp_path / "assets")])
    assert code == 1
    assert lines == [
        "FAILED marketplace entry fixture-skills-solo names no https repository its release assets live under"
    ]
    assert (checkout / ".claude-plugin" / "marketplace.json").read_bytes() == before
    assert not (tmp_path / "assets").exists()


def test_build_refuses_a_marketplace_no_json_file_can_hold_before_writing_anything(
    checkout: Path, tmp_path: Path
) -> None:
    # The pinned file could hold no lone surrogate, which json_reader refuses at the read, before anything is written.
    document = marketplace(checkout)
    document["owner"] = "\ud800"
    write(checkout, ".claude-plugin/marketplace.json", json.dumps(document))
    before = (checkout / ".claude-plugin" / "marketplace.json").read_bytes()
    code, lines = run(["build", "v1.2.3", "--root", str(checkout), "--output", str(tmp_path / "assets")])
    assert code == 1
    assert lines == [
        "FAILED .claude-plugin/marketplace.json cannot be read: the JSON holds a lone surrogate U+D800, which "
        "UTF-8 cannot encode"
    ]
    assert (checkout / ".claude-plugin" / "marketplace.json").read_bytes() == before
    assert not (tmp_path / "assets").exists()


@pytest.mark.parametrize("given", ["absent", "empty", "nested"])
def test_build_whose_marketplace_cannot_be_written_leaves_its_output_as_it_found_it(
    checkout: Path, tmp_path: Path, given: str
) -> None:
    # The pins are written after the archives, so a pin that fails takes the archives back out: an absent --output
    # stays absent, an empty one stays empty, and one two levels below the folder that exists leaves neither of the
    # folders above it that the build made.
    assets = tmp_path / "parent" / "child" / "assets" if given == "nested" else tmp_path / "assets"
    if given == "empty":
        assets.mkdir()
    before = (checkout / ".claude-plugin" / "marketplace.json").read_bytes()
    refused = PermissionError(13, "Permission denied", str(checkout / ".claude-plugin" / "marketplace.json"))
    with mock.patch.object(json_writer, "write", side_effect=refused):
        code, lines = run(["build", "v1.2.3", "--root", str(checkout), "--output", str(assets)])
    assert code == 1
    assert len(lines) == 1, lines
    assert lines[0].startswith("FAILED ")
    assert "marketplace.json" in lines[0]
    assert (checkout / ".claude-plugin" / "marketplace.json").read_bytes() == before
    assert (list(assets.iterdir()) == []) if given == "empty" else not assets.exists()
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "Checkout With Spaces",
        *(["assets"] * (given == "empty")),
    ]


def test_build_interrupted_once_the_marketplace_pins_the_archives_keeps_them(checkout: Path, tmp_path: Path) -> None:
    replace = Path.replace

    def interrupted(source: Path, target: Path) -> Path:
        replace(source, target)
        raise KeyboardInterrupt

    with mock.patch.object(Path, "replace", interrupted), pytest.raises(KeyboardInterrupt):
        run(["build", "v1.2.3", "--root", str(checkout), "--output", str(tmp_path / "assets")])
    archive = tmp_path / "assets" / "fixture-skills.zip"
    [entry] = marketplace(checkout)["plugins"]
    assert entry["source"]["sha256"] == hashlib.sha256(archive.read_bytes()).hexdigest()


def test_build_whose_marketplace_cannot_be_read_back_keeps_the_archives_it_may_pin(
    checkout: Path, tmp_path: Path
) -> None:
    def interrupted(path: Path, *_: Any, **__: Any) -> None:
        path.unlink()
        path.mkdir()
        raise KeyboardInterrupt

    with mock.patch.object(json_writer, "write", interrupted), pytest.raises(KeyboardInterrupt):
        run(["build", "v1.2.3", "--root", str(checkout), "--output", str(tmp_path / "assets")])
    assert (tmp_path / "assets" / "fixture-skills.zip").is_file()


def test_a_build_of_pins_the_marketplace_already_holds_leaves_no_archive_when_it_fails(
    checkout: Path, tmp_path: Path
) -> None:
    code, lines = run(["build", "v1.2.3", "--root", str(checkout), "--output", str(tmp_path / "first")])
    assert code == 0, lines
    with mock.patch.object(json_writer, "write", side_effect=PermissionError(13, "Permission denied")):
        code, lines = run(["build", "v1.2.3", "--root", str(checkout), "--output", str(tmp_path / "again")])
    assert code == 1, lines
    assert not (tmp_path / "again").exists()
    assert (tmp_path / "first" / "fixture-skills.zip").is_file()


def test_build_with_no_output_whose_marketplace_cannot_be_written_leaves_no_folder_in_the_temporary_directory(
    checkout: Path, tmp_path: Path
) -> None:
    # With no --output the archives go into a new folder under the temporary directory, which goes again with them.
    temporary = tmp_path / "temporary"
    temporary.mkdir()
    refused = PermissionError(13, "Permission denied", str(checkout / ".claude-plugin" / "marketplace.json"))
    with (
        mock.patch.object(tempfile, "tempdir", str(temporary)),
        mock.patch.object(json_writer, "write", side_effect=refused),
    ):
        code, lines = run(["build", "v1.2.3", "--root", str(checkout)])
    assert code == 1
    assert len(lines) == 1, lines
    assert lines[0].startswith("FAILED ")
    assert "marketplace.json" in lines[0]
    assert list(temporary.iterdir()) == []


def test_build_whose_tag_cannot_be_resolved_fails_with_the_error_and_its_remedy_and_no_debug_hint(
    checkout: Path, tmp_path: Path
) -> None:
    # The tool takes no --debug, so the deployer's hint to rerun with it is left out of the one line.
    before = (checkout / ".claude-plugin" / "marketplace.json").read_bytes()
    refused = DeployError("ERROR: x", "remedy", DEBUG_HINT)
    with mock.patch.object(source_ref, "resolve", side_effect=refused):
        code, lines = run(["build", "v1.2.3", "--root", str(checkout), "--output", str(tmp_path / "assets")])
    assert (code, lines) == (1, ["FAILED ERROR: x remedy"])
    assert (checkout / ".claude-plugin" / "marketplace.json").read_bytes() == before
    assert not (tmp_path / "assets").exists()


def test_build_whose_output_cannot_be_examined_fails_naming_it_before_writing_anything(
    checkout: Path, tmp_path: Path
) -> None:
    assets = tmp_path / "assets"
    before = (checkout / ".claude-plugin" / "marketplace.json").read_bytes()
    with denied(assets):
        code, lines = run(["build", "v1.2.3", "--root", str(checkout), "--output", str(assets)])
    reason = f"[Errno 13] Access is denied: {str(assets)!r}"
    assert (code, lines) == (1, [f"FAILED --output {assets} cannot be examined: {reason}"])
    assert (checkout / ".claude-plugin" / "marketplace.json").read_bytes() == before
    assert not assets.exists()


def test_check_of_a_marketplace_listing_no_plugin_fails_with_its_reason(checkout: Path) -> None:
    write(checkout, ".claude-plugin/marketplace.json", json.dumps({"name": "fixture", "plugins": []}))
    code, lines = run(["check", "--root", str(checkout)])
    assert (code, lines) == (1, ["FAILED .claude-plugin/marketplace.json lists no plugin, so there is no pin to check"])


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="a symbolic link needs a privilege there, and only work on this repository runs this",
)
@pytest.mark.parametrize("command", ["build", "check"])
@pytest.mark.parametrize("place", ["marketplace", "folder"])
def test_a_link_at_the_marketplace_or_its_folder_is_refused_before_anything_is_read_through_it_or_pinned(
    checkout: Path, tmp_path: Path, command: str, place: str
) -> None:
    # Pins read from an outside file would be written back as the checkout's marketplace, and judged by check.
    folder = checkout / ".claude-plugin"
    outside = tmp_path / "outside"
    folder.rename(outside)
    if place == "folder":
        linked = folder
        folder.symlink_to(outside, target_is_directory=True)
    else:
        folder.mkdir()
        linked = folder / "marketplace.json"
        linked.symlink_to(outside / "marketplace.json")
    before = (outside / "marketplace.json").read_bytes()
    assets = tmp_path / "assets"
    arguments = ["build", "v1.2.3", "--root", str(checkout), "--output", str(assets)]
    code, lines = run(arguments if command == "build" else ["check", "--root", str(checkout)])
    assert (code, lines) == (1, [f"FAILED {linked} is a link, which the build never reads through"])
    assert (outside / "marketplace.json").read_bytes() == before
    assert linked.is_symlink()
    assert not assets.exists()


@pytest.mark.parametrize("command", ["build", "check"])
@pytest.mark.parametrize("document", ["[]", '{"plugins": {}}', '{"plugins": [1]}'])
def test_a_marketplace_listing_no_plugins_as_objects_is_refused_before_anything_is_written(
    checkout: Path, tmp_path: Path, command: str, document: str
) -> None:
    # Not an object, a `plugins` that is no list, and an entry that is no object are each the same refusal.
    write(checkout, ".claude-plugin/marketplace.json", document)
    before = (checkout / ".claude-plugin" / "marketplace.json").read_bytes()
    assets = tmp_path / "assets"
    arguments = ["build", "v1.2.3", "--root", str(checkout), "--output", str(assets)]
    code, lines = run(arguments if command == "build" else ["check", "--root", str(checkout)])
    assert (code, lines) == (1, ["FAILED .claude-plugin/marketplace.json lists no plugins as objects"])
    assert (checkout / ".claude-plugin" / "marketplace.json").read_bytes() == before
    assert not assets.exists()


@pytest.mark.parametrize("command", ["build", "check"])
def test_a_missing_marketplace_is_refused_naming_it_missing(checkout: Path, tmp_path: Path, command: str) -> None:
    (checkout / ".claude-plugin" / "marketplace.json").unlink()
    arguments = ["build", "v1.2.3", "--root", str(checkout), "--output", str(tmp_path / "assets")]
    code, lines = run(arguments if command == "build" else ["check", "--root", str(checkout)])
    assert (code, lines) == (1, ["FAILED .claude-plugin/marketplace.json cannot be read: it is missing"])
    assert not (tmp_path / "assets").exists()


def test_each_usage_form_in_the_docstring_parses(checkout: Path, tmp_path: Path) -> None:
    forms = re.findall(r"^  python tools/plugin_release\.py (.+)$", plugin_release.__doc__ or "", re.MULTILINE)
    assert [form.split(" ", 1)[0] for form in forms] == ["build", "check"]
    values = {"--root": str(checkout), "--output": str(tmp_path / "assets")}
    for form in forms:
        words = [word.strip("[]") for word in form.split(" ")]
        arguments = [
            values[words[index - 1]] if word == "DIR" else "v1.2.3" if word == "vX.Y.Z" else word
            for index, word in enumerate(words)
        ]
        code, lines = run(arguments)
        assert code == 0, (form, lines)


def test_the_asset_url_is_the_repositorys_release_download() -> None:
    assert plugin_release.asset_url(f"{REPOSITORY}/", "v1.0.0", "suite") == (
        f"{REPOSITORY}/releases/download/v1.0.0/suite.zip"
    )


def published_commands(tmp_path: Path) -> tuple[list[str], list[str]]:
    """The command that adds the published marketplace and the one that installs from it the plugin whose options an
    install must give, as the plugin canary's builders build them, with each option's folder as `<folder>`, the
    placeholder the documents write."""
    marketplace = tmp_path / "marketplace"
    built = plugin_canary.build(marketplace, [plugin_release.REPOSITORY_ROOT])
    configured = next(item for item in built if plugin_canary.option_values(marketplace, item))
    options = [
        argument if argument == "--config" else f"{argument.split('=', 1)[0]}=<folder>"
        for argument in plugin_canary.option_values(marketplace, configured)
    ]
    published = json.loads(
        (plugin_release.REPOSITORY_ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8")
    )["name"]
    return (
        plugin_canary.marketplace_command("claude", "EJRyan89/coding-agent-skills"),
        plugin_canary.install_command("claude", f"{configured.name}@{published}", options),
    )


def test_the_procedures_install_from_the_published_marketplace_is_what_the_plugin_canarys_builders_build(
    tmp_path: Path,
) -> None:
    text = (plugin_release.REPOSITORY_ROOT / "docs" / "releasing.md").read_text(encoding="utf-8")
    after_tagging = markdown_section(text, "## After tagging")
    assert after_tagging is not None
    added, installed = (shlex.join(command) for command in published_commands(tmp_path))
    listed = shlex.join(plugin_canary.list_command("claude"))
    assert f"`CLAUDE_CONFIG_DIR='<folder>' {added}`" in after_tagging
    assert f"`{installed}`" in after_tagging
    assert f"`{listed}`" in after_tagging


# The `claude plugin` commands a user document gives that no function builds, since no run here starts one:
# each works on a plugin a user already has. `configure` comes with --json, since without it no saved value is printed.
UNBUILT_PLUGIN_COMMANDS = (("configure", "--json"), ("uninstall",), ("update",))


@pytest.mark.parametrize("document", ["docs/installation.md", ".claude-plugin/README.md"])
def test_a_user_documents_plugin_install_is_what_the_plugin_canarys_builders_build(
    document: str, tmp_path: Path
) -> None:
    lines = text_lines((plugin_release.REPOSITORY_ROOT / document).read_text(encoding="utf-8"))
    added, installed = published_commands(tmp_path)
    # Compared word by word: the documents quote the option in double quotes, which cmd.exe reads as every shell does,
    # where the single quotes shlex.join writes would reach the command there.
    given = [shlex.split(span) for _, span in prose_code_spans(lines) if span.startswith("claude plugin ")]
    assert added in given
    assert installed in given
    identifier = installed[3]
    unbuilt = [["claude", "plugin", command, identifier, *flags] for command, *flags in UNBUILT_PLUGIN_COMMANDS]
    assert [command for command in given if command not in (added, installed, *unbuilt)] == []
    # Claude Code's own command takes the same words, and asks for the option.
    assert f"/{' '.join(added[1:])}" in lines
    assert f"/{' '.join(installed[1:4])}" in lines


def test_the_release_procedure_builds_attaches_pins_and_checks_the_archives_after_the_tag() -> None:
    text = (plugin_release.REPOSITORY_ROOT / "docs" / "releasing.md").read_text(encoding="utf-8")
    before_tagging = markdown_section(text, "## Before tagging")
    after_tagging = markdown_section(text, "## After tagging")
    assert before_tagging is not None
    assert after_tagging is not None
    assert "python -B tools/plugin_canary.py" in before_tagging
    step = after_tagging[after_tagging.index("**Plugin archives.**") : after_tagging.index("**Security advisories.**")]
    for phrase in (
        "python -B tools/plugin_release.py build vX.Y.Z",
        "gh release upload vX.Y.Z",
        "PINNED",
        "pull request",
        "python -B tools/plugin_release.py check",
        "`PIN_MATCHES`",
        "never the hub",
    ):
        assert phrase in step


def test_each_command_works_on_this_checkout_unless_root_names_another(checkout: Path) -> None:
    roots: list[Path] = []

    def checked(root: Path) -> tuple[list[str], bool]:
        roots.append(root)
        return ["PIN_MATCHES fixture-skills v1.2.3"], True

    def built(root: Path, tag: str, output: Path | None) -> list[str]:
        roots.append(root)
        return []

    with (
        mock.patch.object(plugin_release, "check", side_effect=checked),
        mock.patch.object(plugin_release, "build", side_effect=built),
    ):
        assert run(["check"]) == (0, ["PIN_MATCHES fixture-skills v1.2.3"])
        assert run(["build", "v1.2.3"])[0] == 0
        assert run(["check", "--root", str(checkout)])[0] == 0
    assert roots == [plugin_release.REPOSITORY_ROOT, plugin_release.REPOSITORY_ROOT, checkout]


def test_the_help_names_each_command_and_option_with_what_it_does() -> None:
    for arguments, expected in (
        (
            ["--help"],
            [
                " build build the tag's archives and pin them in the marketplace"
                " check compare each pinned digest with a rebuild from its tag "
            ],
        ),
        (["build", "--help"], ["--root DIR", "a directory holding source.json and .claude/skills", "the release tag"]),
        (["check", "--help"], ["--root DIR", "work on this checkout of the repository instead"]),
    ):
        output = io.StringIO()
        with redirect_stdout(output), pytest.raises(SystemExit) as raised:
            plugin_release.main(arguments)
        assert raised.value.code == 0
        flat = f" {' '.join(output.getvalue().split())} "
        for text in expected:
            assert text in flat, (arguments, flat)
