"""The menu a source offers and the plugins it makes (skill_menu.py)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dotnet_solution
import file_presence
import json_reader
import skill_menu
from skill_menu import MenuEntry, SourceMenu
from test_permission_denial import makes_file_links

# Leaves out a test that makes a symbolic link where Windows lets the account make none.
LINKABLE = pytest.mark.skipif(not makes_file_links(), reason="Windows withholds the privilege a link needs")

SKIP_ALLOWED = {
    "<module>": "LINKABLE leaves out a test that makes a symbolic link where "
    "test_permission_denial.makes_file_links finds that Windows withholds the privilege it needs",
}

# Why no plugin carries an item needing SOURCE_ROOT, built so that no template token appears in a skill's files,
# where the deployer would render one.
LEFT_OUT = "rooted takes {" + "{SOURCE_ROOT}" + "}, which a plugin has no value for"


def read_menu(root: Path) -> SourceMenu:
    """The menu at `root`, each file read through audit-skill's bounded reader, as its script reads one."""
    return skill_menu.read_menu(root, dotnet_solution.read_bounded)


def read_examined(path: Path) -> object:
    """A source file read as audit-skill's read_metadata reads one, through the bounded reader."""
    return skill_menu.read_examined_file(path, dotnet_solution.read_bounded)


def menu() -> SourceMenu:
    """A source with a hidden core, a default skill, a default bundle, an opt-in bundle, an opt-in skill, and a skill
    whose dependency takes a value no plugin answers."""
    return SourceMenu(
        "owner/fixture-skills",
        skills={
            "core": MenuEntry(selectable=False),
            "alpha": MenuEntry(skill_deps=("core",)),
            "beta": MenuEntry(),
            "dotnet-one": MenuEntry(skill_deps=("core",)),
            "solo": MenuEntry(opt_in=True),
            "rooted": MenuEntry(selectable=False, required_vars=("SOURCE_ROOT",)),
            "cleanup": MenuEntry(skill_deps=("rooted",)),
            "orphan": MenuEntry(selectable=False),
        },
        bundles={"pair": ["beta"], "dotnet": ["dotnet-one"]},
        skill_bundle={"beta": "pair", "dotnet-one": "dotnet"},
        opt_in_bundles={"dotnet"},
    )


def test_the_menu_offers_bundles_and_root_skills_and_expands_through_dependencies() -> None:
    source = menu()
    assert skill_menu.root_names(source) == ["alpha", "cleanup", "solo"]
    assert skill_menu.expand(source, ["dotnet"], ["alpha", "cleanup"]) == [
        "dotnet-one",
        "core",
        "alpha",
        "cleanup",
        "rooted",
    ]
    assert skill_menu.is_opt_in(source, "dotnet")
    assert skill_menu.is_opt_in(source, "solo")
    assert not skill_menu.is_opt_in(source, "pair")
    assert skill_menu.members(source, "pair") == ["beta"]
    assert skill_menu.members(source, "alpha") == ["alpha"]


def test_the_plan_names_the_default_plugin_each_opt_in_plugin_and_each_item_left_out() -> None:
    # The answers are pinned against literals, never against the constant under test.
    assert skill_menu.PLUGIN_VALUES == {
        "PYTHON": "python",
        "REPOS_ROOT": "${user_config.repos_root}",
        "REPO_CLEANUP_REGENERABLE": "",
        "REPO_CLEANUP_REGENERABLE_FILES": "",
        "REPO_CLEANUP_PROTECTED": "",
    }
    closures, left_out = skill_menu.plugin_plan(menu())
    assert closures == {
        "fixture-skills": ["beta", "alpha", "core"],
        "fixture-skills-dotnet": ["dotnet-one", "core"],
        "fixture-skills-solo": ["solo"],
    }
    assert left_out == {"cleanup": LEFT_OUT}


@pytest.mark.parametrize(
    ("skill", "carried", "reasons"),
    [
        ("alpha", ["fixture-skills"], {}),
        ("core", ["fixture-skills", "fixture-skills-dotnet"], {}),
        ("cleanup", [], {"cleanup": LEFT_OUT}),
        ("rooted", [], {"cleanup": LEFT_OUT}),
        ("orphan", [], {"orphan": "no menu item needs it"}),
    ],
)
def test_carriers_name_the_plugins_that_carry_a_skill_or_why_none_does(
    skill: str, carried: list[str], reasons: dict[str, str]
) -> None:
    assert skill_menu.carriers(menu(), skill) == (carried, reasons)


def write_source(root: Path, document: object, metadata: dict[str, object]) -> Path:
    (root / "deploy-meta").mkdir(parents=True)
    (root / "source.json").write_text(json.dumps(document), encoding="utf-8")
    for name, value in metadata.items():
        (root / "deploy-meta" / f"{name}.json").write_text(json.dumps(value), encoding="utf-8")
    return root


def test_read_menu_reads_the_source_document_and_each_skills_metadata(tmp_path: Path) -> None:
    root = write_source(
        tmp_path / "Source With Spaces",
        {"id": "owner/fixture-skills", "bundles": {"dotnet": {"members": ["dotnet-one"], "opt_in": True}}},
        {
            "core": {"selectable": False, "required_vars": ["PYTHON"]},
            "alpha": {"skill_deps": ["core"], "opt_in": False},
            "dotnet-one": {"skill_deps": ["core"]},
        },
    )
    read = read_menu(root)
    assert read == SourceMenu(
        "owner/fixture-skills",
        skills={
            "alpha": MenuEntry(skill_deps=("core",)),
            "core": MenuEntry(required_vars=("PYTHON",), selectable=False),
            "dotnet-one": MenuEntry(skill_deps=("core",)),
        },
        bundles={"dotnet": ["dotnet-one"]},
        skill_bundle={"dotnet-one": "dotnet"},
        opt_in_bundles={"dotnet"},
    )
    assert skill_menu.carriers(read, "core") == (["fixture-skills", "fixture-skills-dotnet"], {})


# The first bytes macOS writes in an AppleDouble sidecar on a FAT, exFAT, or SMB volume: the header, written out so the
# menu is held to the bytes macOS writes, not to the constant it uses.
SIDECAR_BYTES = b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X        \x00\x02"


def test_read_menu_leaves_out_the_sidecar_beside_a_metadata_file_and_reads_any_other_dot_underscore_file(
    tmp_path: Path,
) -> None:
    # Holds on every platform: the sidecar is planted with the bytes macOS writes.
    root = write_source(tmp_path / "source", {"id": "owner/repo"}, {"alpha": {}, "beta": {}})
    (root / "deploy-meta" / "._alpha.json").write_bytes(SIDECAR_BYTES)
    # One with no header, beside its file, and one with the header and no sibling, are the source's own files.
    (root / "deploy-meta" / "._beta.json").write_text("{}", encoding="utf-8")
    (root / "deploy-meta" / "._gamma.json").write_bytes(SIDECAR_BYTES)
    with pytest.raises(skill_menu.MenuError, match=r"\._gamma\.json"):
        read_menu(root)
    (root / "deploy-meta" / "._gamma.json").unlink()
    assert sorted(read_menu(root).skills) == ["._beta", "alpha", "beta"]


@pytest.mark.parametrize(
    ("document", "metadata", "problem"),
    [
        (None, {}, "source.json cannot be read"),
        ([], {}, "source.json is not a JSON object"),
        ({"id": "no-slash"}, {}, "names no source ID"),
        ({"id": "Owner/Repo"}, {}, "names no source ID"),
        # An ID of the right form that is too long is refused by its length, as the deployer refuses it.
        ({"id": "o/" + "r" * 127}, {}, r"source\.json names a source ID that exceeds 128 characters$"),
        ({"id": "owner/repo"}, {"alpha": []}, "alpha.json is not a JSON object"),
        ({"id": "owner/repo"}, {"alpha": {"skill_deps": ["ghost"]}}, "has no metadata for: ghost"),
        (
            {"id": "owner/repo"},
            {"alpha": {"skill_deps": ["a, b", "ghost"]}},
            'has no metadata for: "a, b", ghost',
        ),
        ({"id": "owner/repo", "bundles": {"pair": {"members": ["ghost"]}}}, {}, "has no metadata for: ghost"),
        # A list of names of another kind is not none: the deployer refuses it, so the menu cannot be planned. A null
        # one is none, as the deployer reads it, and read_menu takes it, which the test below shows.
        ({"id": "owner/repo"}, {"alpha": {"skill_deps": "beta"}}, "alpha.json skill_deps is not a list of names"),
        ({"id": "owner/repo"}, {"alpha": {"skill_deps": [1]}}, "alpha.json skill_deps is not a list of names"),
        ({"id": "owner/repo"}, {"alpha": {"required_vars": "X"}}, "alpha.json required_vars is not a list of names"),
        ({"id": "owner/repo", "bundles": []}, {}, "source.json bundles is not a JSON object"),
        ({"id": "owner/repo", "bundles": {"pair": []}}, {}, "source.json bundle pair is not a JSON object"),
        (
            {"id": "owner/repo", "bundles": {"pair": {"members": "alpha"}}},
            {"alpha": {}},
            "pair members is not a non-empty",
        ),
        ({"id": "owner/repo", "bundles": {"pair": {}}}, {}, "source.json bundle pair members is not a non-empty list"),
        ({"id": "owner/repo", "bundles": {"pair": {"members": []}}}, {}, "bundle pair members is not a non-empty list"),
        # A setting that is not true or false is not its default: the deployer refuses it too.
        ({"id": "owner/repo"}, {"alpha": {"opt_in": "true"}}, "alpha.json opt_in is not true or false"),
        ({"id": "owner/repo"}, {"alpha": {"opt_in": 1}}, "alpha.json opt_in is not true or false"),
        ({"id": "owner/repo"}, {"alpha": {"selectable": "false"}}, "alpha.json selectable is not true or false"),
        ({"id": "owner/repo"}, {"alpha": {"selectable": None}}, "alpha.json selectable is not true or false"),
        (
            {"id": "owner/repo", "bundles": {"pair": {"members": ["alpha"], "opt_in": "true"}}},
            {"alpha": {}},
            "source.json bundle pair opt_in is not true or false",
        ),
    ],
)
def test_read_menu_refuses_a_source_it_cannot_read(
    tmp_path: Path, document: object, metadata: dict[str, object], problem: str
) -> None:
    root = write_source(tmp_path / "source", document, metadata)
    if document is None:
        (root / "source.json").unlink()
    with pytest.raises(skill_menu.MenuError, match=problem):
        read_menu(root)


def test_read_menu_takes_a_source_id_of_the_longest_length_the_deployer_takes(tmp_path: Path) -> None:
    # 128 characters is the longest ID the deployer takes; one more is refused, as the test above shows.
    longest = "o/" + "r" * 126
    assert read_menu(write_source(tmp_path / "source", {"id": longest}, {})).source_id == longest


@LINKABLE
def test_read_menu_refuses_a_metadata_entry_whose_stat_fails_with_its_own_error(tmp_path: Path) -> None:
    # A link to itself fails its stat with ELOOP, which is_metadata_file raises rather than pass the entry over.
    root = write_source(tmp_path / "source", {"id": "owner/repo"}, {"alpha": {}})
    (root / "deploy-meta" / "x.json").symlink_to("x.json")
    with pytest.raises(skill_menu.MenuError, match=r"deploy-meta/x\.json cannot be read: "):
        read_menu(root)


def test_read_menu_refuses_an_entry_whose_stat_fails_on_every_platform(tmp_path: Path) -> None:
    root = write_source(tmp_path / "source", {"id": "owner/repo"}, {"alpha": {}})
    denied = PermissionError(13, "Permission denied", str(root / "deploy-meta" / "alpha.json"))
    with (
        mock.patch.object(skill_menu, "is_metadata_file", side_effect=denied),
        pytest.raises(skill_menu.MenuError) as caught,
    ):
        read_menu(root)
    assert str(caught.value) == f"{(root / 'deploy-meta' / 'alpha.json').as_posix()} cannot be read: {denied.strerror}"


def test_read_menu_refuses_a_metadata_folder_it_cannot_list_with_its_own_error(tmp_path: Path) -> None:
    # A file where deploy-meta/ stands is no folder to list; nor is one whose listing fails.
    root = write_source(tmp_path / "source", {"id": "owner/repo"}, {})
    (root / "deploy-meta").rmdir()
    (root / "deploy-meta").write_text("{}", encoding="utf-8")
    with pytest.raises(skill_menu.MenuError, match=r"deploy-meta cannot be listed: "):
        read_menu(root)
    (root / "deploy-meta").unlink()
    (root / "deploy-meta").mkdir()
    denied = PermissionError(13, "Permission denied", str(root / "deploy-meta"))
    with (
        mock.patch.object(file_presence, "matching", side_effect=denied),
        pytest.raises(skill_menu.MenuError) as caught,
    ):
        read_menu(root)
    assert str(caught.value) == f"{(root / 'deploy-meta').as_posix()} cannot be listed: {denied.strerror}"


def test_read_menu_reads_null_names_and_null_bundles_as_none(tmp_path: Path) -> None:
    root = write_source(
        tmp_path / "source",
        {"id": "owner/repo", "bundles": None},
        {"alpha": {"skill_deps": None, "required_vars": None}},
    )
    assert read_menu(root) == SourceMenu("owner/repo", skills={"alpha": MenuEntry()})


def test_closure_walks_skill_deps_depth_first_once_each_past_a_cycle() -> None:
    deps = {"alpha": ["beta", "delta"], "beta": ["gamma", "alpha"], "gamma": [], "delta": ["gamma"]}
    assert skill_menu.closure(["alpha"], deps.__getitem__) == ["alpha", "beta", "gamma", "delta"]
    assert skill_menu.closure(["delta", "alpha"], deps.__getitem__) == ["delta", "gamma", "alpha", "beta"]


def test_closure_walks_a_chain_longer_than_the_recursion_limit() -> None:
    length = sys.getrecursionlimit() * 2
    chain = skill_menu.closure(["0"], lambda name: [str(int(name) + 1)] if int(name) < length else [])
    assert [str(number) for number in range(length + 1)] == chain


GUARD_ARGUMENTS = "-I -B -c \"import runpy; runpy.run_path('guard.py', run_name='__main__')\""


def test_a_plugin_hook_starts_python_in_sh_and_powershell_and_reads_back_its_arguments() -> None:
    # Pinned as written: sh joins each `set -- \` to the next line and runs the last, PowerShell runs each line.
    command = skill_menu.plugin_hook_command(GUARD_ARGUMENTS)
    assert command == (
        f"set -- \\\n$global:LASTEXITCODE = 1\nset -- \\\npython {GUARD_ARGUMENTS}\nset -- \\\nexit $LASTEXITCODE\n"
        f'p=$(command -v python); exec "${{p:-python3}}" {GUARD_ARGUMENTS}'
    )
    assert skill_menu.plugin_hook_arguments(command) == GUARD_ARGUMENTS
    # A word that does not start with - may hold a dot, as a module's name does.
    assert skill_menu.plugin_hook_command("-B -m guard.main").endswith('exec "${p:-python3}" -B -m guard.main')
    assert skill_menu.plugin_hook_command("-B -m guard").endswith('exec "${p:-python3}" -B -m guard')


@pytest.mark.parametrize(
    "arguments",
    [
        pytest.param("", id="none"),
        pytest.param("-c \"print('$HOME')\"", id="an expansion"),
        pytest.param("-c \"print('`date`')\"", id="a command substitution"),
        pytest.param("-c \"print('\\x41')\"", id="an escape only sh reads"),
        pytest.param('-c "print(1)\nprint(2)"', id="a line break"),
        pytest.param("-I; echo -c x", id="a separator outside quotes"),
        pytest.param('-X "a" -c "b"', id="two quoted strings"),
        pytest.param("-c 'print(1)'", id="a single-quoted string"),
        # PowerShell ends a string at a typographic double quote, and splits an option at a dot.
        *(pytest.param(f'-c "print({quote}x{quote})"', id=f"U+{ord(quote):04X}") for quote in "\u201c\u201d\u201e"),
        pytest.param('-c "print(\u00e9)"', id="past ASCII"),
        # Windows PowerShell 5.1 drops an empty argument to a native program, which sh passes.
        pytest.param('-c ""', id="an empty string"),
        pytest.param('-X.y -c "x"', id="a dot in an option"),
        pytest.param('-X=a.b -c "x"', id="a dot in an option's value"),
    ],
)
def test_a_plugin_hook_refuses_arguments_sh_and_powershell_could_read_differently(arguments: str) -> None:
    with pytest.raises(ValueError, match="Python arguments"):
        skill_menu.plugin_hook_command(arguments)


@pytest.mark.parametrize(
    "command",
    [
        pytest.param(f"python {GUARD_ARGUMENTS}", id="python alone"),
        pytest.param(f'p=python; exec "$p" {GUARD_ARGUMENTS}', id="another fallback"),
        # Each shell starting Python with other arguments.
        pytest.param(
            skill_menu.plugin_hook_command(GUARD_ARGUMENTS).replace("-I -B", "-B", 1), id="the shells disagreeing"
        ),
        pytest.param(skill_menu.plugin_hook_command(GUARD_ARGUMENTS) + "\necho done", id="a line after"),
    ],
)
def test_a_command_the_plugin_hook_did_not_make_has_no_arguments_read_back(command: str) -> None:
    assert skill_menu.plugin_hook_arguments(command) is None


@LINKABLE
def test_read_menu_refuses_a_link_at_source_json_wherever_it_leads(tmp_path: Path) -> None:
    # The examined repository's authors choose what a link reaches, so read_menu refuses one as the loader does, rather
    # than read a file out of the tree as the source's own.
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps({"id": "outside/secret"}), encoding="utf-8")
    root = write_source(tmp_path / "source", {"id": "owner/repo"}, {"alpha": {}})
    (root / "source.json").unlink()
    (root / "source.json").symlink_to(outside)
    with pytest.raises(skill_menu.MenuError, match=r"source\.json cannot be read: .*a link"):
        read_menu(root)


NOT_A_FILE = "not a file"
LINK_REFUSED = "a link, which the source's loader refuses, so it is not followed"


@LINKABLE
def test_read_menu_refuses_a_link_at_a_metadata_file_or_at_deploy_meta(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "alpha.json").write_text("{}", encoding="utf-8")
    root = write_source(tmp_path / "source", {"id": "owner/repo"}, {})
    # Each refusal names the link once, with the reader's reason: the entry, or the folder before it is listed.
    (root / "deploy-meta" / "alpha.json").symlink_to(outside / "alpha.json")
    with pytest.raises(skill_menu.MenuError) as caught:
        read_menu(root)
    assert str(caught.value) == f"{(root / 'deploy-meta' / 'alpha.json').as_posix()} cannot be read: {LINK_REFUSED}"
    (root / "deploy-meta" / "alpha.json").unlink()
    (root / "deploy-meta").rmdir()
    (root / "deploy-meta").symlink_to(outside)
    with pytest.raises(skill_menu.MenuError) as caught:
        read_menu(root)
    assert str(caught.value) == f"{(root / 'deploy-meta').as_posix()} cannot be listed: {LINK_REFUSED}"


@LINKABLE
def test_read_menu_refuses_a_linked_deploy_meta_that_holds_no_metadata(tmp_path: Path) -> None:
    # With no file in it to refuse, a linked deploy-meta/ would read as a source with no skills, where the deployer's
    # loader refuses the link, so the listing refuses it before it lists the folder.
    outside = tmp_path / "outside"
    outside.mkdir()
    root = write_source(tmp_path / "source", {"id": "owner/repo"}, {})
    (root / "deploy-meta").rmdir()
    (root / "deploy-meta").symlink_to(outside)
    with pytest.raises(skill_menu.MenuError) as caught:
        read_menu(root)
    assert str(caught.value) == f"{(root / 'deploy-meta').as_posix()} cannot be listed: {LINK_REFUSED}"


@LINKABLE
def test_read_examined_file_refuses_a_link_at_the_file_or_at_deploy_meta(tmp_path: Path) -> None:
    # audit-skill's read_metadata reads a metadata file through this alone, with no listing before it.
    target = tmp_path / "target.json"
    target.write_text("{}", encoding="utf-8")
    (tmp_path / "source.json").symlink_to(target)
    with pytest.raises(OSError, match="a link"):
        read_examined(tmp_path / "source.json")
    (tmp_path / "deploy-meta").symlink_to(tmp_path)
    with pytest.raises(OSError, match="a link"):
        read_examined(tmp_path / "deploy-meta" / "target.json")


def opening_refused(pipe: Path) -> Any:
    """Path.open with an open of `pipe` failing the test, so a refusal is seen to come before anything opens it."""
    real = Path.open

    def opened(path: Path, *args: Any, **kwargs: Any) -> Any:
        if path == pipe:
            raise AssertionError(f"{path} was opened")
        return real(path, *args, **kwargs)

    return mock.patch.object(Path, "open", opened)


@pytest.mark.skipif(sys.platform == "win32", reason="a named pipe is a POSIX file")
def test_read_menu_refuses_a_pipe_at_source_json_before_anything_opens_it(tmp_path: Path) -> None:
    # Opening a pipe waits for a writer, so the audit would hang on a source.json the authors made one.
    root = write_source(tmp_path / "source", {"id": "owner/repo"}, {})
    (root / "source.json").unlink()
    os.mkfifo(root / "source.json")  # type: ignore[attr-defined, unused-ignore]  # POSIX only: Windows has no os.mkfifo
    with opening_refused(root / "source.json"), pytest.raises(skill_menu.MenuError) as caught:
        read_menu(root)
    assert str(caught.value) == f"{(root / 'source.json').as_posix()} cannot be read: {NOT_A_FILE}"


@pytest.mark.skipif(sys.platform == "win32", reason="a named pipe is a POSIX file")
def test_a_pipe_at_a_metadata_file_is_never_opened(tmp_path: Path) -> None:
    # read_menu's listing passes it over, as the deployer's loader does, and audit-skill's read_metadata, which reads
    # the file by its name with no listing, is refused before anything opens it.
    root = write_source(tmp_path / "source", {"id": "owner/repo"}, {})
    metadata = root / "deploy-meta" / "alpha.json"
    os.mkfifo(metadata)  # type: ignore[attr-defined, unused-ignore]  # POSIX only: Windows has no os.mkfifo
    with opening_refused(metadata):
        assert "alpha" not in read_menu(root).skills
        with pytest.raises(file_presence.NotAFile) as caught:
            read_examined(metadata)
    assert caught.value.strerror == NOT_A_FILE


def test_read_menu_refuses_a_source_file_larger_than_the_read_bound(tmp_path: Path) -> None:
    root = write_source(tmp_path / "source", {"id": "owner/repo", "pad": "x" * 64}, {"alpha": {}})
    with (
        mock.patch.object(dotnet_solution, "READ_LIMIT_BYTES", 32),
        pytest.raises(skill_menu.MenuError, match=r"source\.json cannot be read: .*larger than the reader's bound"),
    ):
        read_menu(root)
    with mock.patch.object(dotnet_solution, "READ_LIMIT_BYTES", 32), pytest.raises(OSError, match="larger"):
        read_examined(root / "source.json")


def test_the_deployers_read_of_a_source_file_is_json_reader_s_and_never_the_examined_one(tmp_path: Path) -> None:
    # The deployer's loader reads through read_source_file, which keeps json_reader.read_file's own read and its waits
    # out another process's replace on Windows; only read_menu and read_metadata take the examined read's refusals.
    (tmp_path / "source.json").write_text('{"id": "owner/repo"}', encoding="utf-8")
    with (
        mock.patch.object(skill_menu, "read_examined_file", side_effect=AssertionError("the examined read")),
        mock.patch.object(json_reader, "read_file", wraps=json_reader.read_file) as read_file,
    ):
        assert skill_menu.read_source_file(tmp_path / "source.json") == {"id": "owner/repo"}
    read_file.assert_called_once_with(tmp_path / "source.json", byte_order_mark=True)
