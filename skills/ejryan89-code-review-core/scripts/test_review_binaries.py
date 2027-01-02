"""The facts the pipeline gathers about each changed binary file the review does not read."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import review_binaries
from git_client import GitResult
from review_binaries import Deletion
from test_git_client import signed_commit

ADDED = (
    "diff --git a/native/Foo.Interop.dll b/native/Foo.Interop.dll\nnew file mode 100644\nindex 0000000..1111111\n"
    "Binary files /dev/null and b/native/Foo.Interop.dll differ\n"
)
MODIFIED = (
    "diff --git a/img/logo.png b/img/logo.png\nindex 1111111..2222222 100644\n"
    "Binary files a/img/logo.png and b/img/logo.png differ\n"
)
DELETED = (
    "diff --git a/lib/old.so b/lib/old.so\ndeleted file mode 100644\nindex 1111111..0000000\n"
    "Binary files a/lib/old.so and /dev/null differ\n"
)
RENAMED = (
    "diff --git a/lib/a.dll b/lib/b.dll\nsimilarity 90%\nrename from lib/a.dll\nrename to lib/b.dll\n"
    "index 1111111..2222222 100644\nBinary files a/lib/a.dll and b/lib/b.dll differ\n"
)


def test_a_block_shows_no_line_when_it_holds_no_hunk_whether_or_not_it_names_a_binary() -> None:
    new = "diff --git a/a.dll b/a.dll\nnew file mode 100644\nindex 0000000..1234567\n"
    assert review_binaries.shows_no_line(new + "Binary files /dev/null and b/a.dll differ\n")
    assert review_binaries.shows_no_line(new + "GIT binary patch\nliteral 3\nKcmZ?wbP4~V0Q3O(\n")
    assert review_binaries.shows_no_line("diff --git a/a.dll b/a.dll\nold mode 100644\nnew mode 100755\n")
    text = "diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-x\n"
    assert not review_binaries.shows_no_line(text + "+y\n")


def test_change_kind_reads_each_binary_block_s_header() -> None:
    assert review_binaries.change_kind(ADDED) == ("added", None)
    assert review_binaries.change_kind(MODIFIED) == ("modified", None)
    assert review_binaries.change_kind(DELETED) == ("deleted", None)
    assert review_binaries.change_kind(RENAMED) == ("renamed", "lib/a.dll")


@pytest.mark.parametrize(
    "path",
    [
        "src/App.csproj",
        "src/App.VBPROJ",
        "Directory.Build.props",
        "build/common.targets",
        "All.sln",
        "pkg/Foo.nuspec",
        "setup/Product.wxs",
        "setup/installer.iss",
        "packages.config",
        "CMakeLists.txt",
        "cmake/deps.cmake",
        "Makefile",
        "rules.mk",
        "web/package.json",
        "pyproject.toml",
        "setup.py",
        "setup.cfg",
        "MANIFEST.in",
        "Cargo.toml",
        "app/build.gradle",
        "app/build.gradle.kts",
        "pom.xml",
        "rpm/foo.spec",
        "docker/Dockerfile",
    ],
)
def test_a_build_or_installer_file_is_one_the_reference_search_reads(path: str) -> None:
    assert review_binaries.is_build_file(path)


@pytest.mark.parametrize("path", ["src/Service.cs", "README.md", "docs/build.txt", "Makefile.bak", "app.py"])
def test_a_source_or_document_file_is_not_a_build_file(path: str) -> None:
    assert not review_binaries.is_build_file(path)


def test_the_search_pattern_matches_the_file_s_own_name_and_nothing_its_dots_would_let_through() -> None:

    pattern = review_binaries.search_pattern("native/x64/Foo.Interop.dll")
    assert re.search(pattern, '<None Include="native\\x64\\Foo.Interop.dll" />')
    assert not re.search(pattern, "FooXInteropXdll")


def test_references_keep_build_files_other_than_the_binary_and_say_when_the_search_was_cut() -> None:
    matches = [
        ("src/App.csproj", "3", "<Content Include=Foo.Interop.dll>"),
        ("src/App.csproj", "9", "Foo.Interop.dll again"),
        ("src/Loader.cs", "12", 'Load("Foo.Interop.dll")'),
        ("setup/Product.wxs", "40", "Foo.Interop.dll"),
    ]
    assert review_binaries.references(matches, more=False) == (["setup/Product.wxs", "src/App.csproj"], True)
    assert review_binaries.references(matches, more=True) == (["setup/Product.wxs", "src/App.csproj"], False)


def test_references_name_at_most_the_cap_and_count_the_rest() -> None:
    matches = [(f"p{index:02}/x.csproj", "1", "Foo.dll") for index in range(review_binaries.MAX_REFERENCES_NAMED + 3)]
    named, complete = review_binaries.references(matches, more=False)
    assert complete
    assert len(named) == review_binaries.MAX_REFERENCES_NAMED + 3
    facts = review_binaries.gather(
        {"native/Foo.dll": ".dll"},
        {"native/Foo.dll": ADDED.replace("native/Foo.Interop.dll", "native/Foo.dll")},
        search=lambda pattern: (matches, False),
        deletions=lambda paths: {path: Deletion("no", "") for path in paths},
    )
    entry = facts["native/Foo.dll"]
    assert entry is not None
    assert len(entry["references"]) == review_binaries.MAX_REFERENCES_NAMED
    assert entry["references_unnamed"] == 3


def test_gather_gives_each_binary_its_change_references_and_earlier_deletion() -> None:
    searched: list[str] = []
    asked: list[list[str]] = []

    def search(pattern: str) -> tuple[list[tuple[str, str, str]], bool]:
        searched.append(pattern)
        return ([("src/App.csproj", "3", "logo.png")], False) if re.search(pattern, "logo.png") else ([], False)

    def deletions(paths: list[str]) -> dict[str, Deletion]:
        asked.append(paths)
        return {"native/Foo.Interop.dll": Deletion("yes", "a" * 40)}

    facts = review_binaries.gather(
        {"native/Foo.Interop.dll": ".dll", "img/logo.png": ".png", "lib/old.so": ".so", "lib/b.dll": ".dll"},
        {"native/Foo.Interop.dll": ADDED, "img/logo.png": MODIFIED, "lib/old.so": DELETED, "lib/b.dll": RENAMED},
        search=search,
        deletions=deletions,
    )
    assert asked == [["native/Foo.Interop.dll"]], "only an added file can have been deleted earlier on the branch"
    assert facts == {
        "img/logo.png": {
            "change": "modified",
            "references": ["src/App.csproj"],
            "references_unnamed": 0,
            "references_complete": True,
        },
        "lib/b.dll": {
            "change": "renamed",
            "renamed_from": "lib/a.dll",
            "references": [],
            "references_unnamed": 0,
            "references_complete": True,
        },
        "lib/old.so": {"change": "deleted"},
        "native/Foo.Interop.dll": {
            "change": "added",
            "references": [],
            "references_unnamed": 0,
            "references_complete": True,
            "deleted_earlier": {"state": "yes", "detail": "a" * 40},
        },
    }
    assert len(searched) == 3, "a deleted file is not searched for"


def test_an_added_binary_whose_deletion_was_not_answered_is_unknown_never_no() -> None:
    facts = review_binaries.gather(
        {"native/Foo.Interop.dll": ".dll"},
        {"native/Foo.Interop.dll": ADDED},
        search=lambda pattern: ([], False),
        deletions=lambda paths: {},
    )
    entry = facts["native/Foo.Interop.dll"]
    assert entry is not None
    assert entry["deleted_earlier"] == {"state": "unknown", "detail": "not answered"}


def test_binaries_past_the_cap_are_listed_without_facts() -> None:
    count = review_binaries.MAX_BINARY_FACTS + 2
    paths = {f"bin/{index:02}.dll": ".dll" for index in range(count)}
    blocks = {path: ADDED.replace("native/Foo.Interop.dll", path) for path in paths}
    searched: list[str] = []

    def search(pattern: str) -> tuple[list[tuple[str, str, str]], bool]:
        searched.append(pattern)
        return [], False

    facts = review_binaries.gather(
        paths, blocks, search=search, deletions=lambda asked: {path: Deletion("no", "") for path in asked}
    )
    assert list(facts) == sorted(paths)
    assert [path for path, entry in facts.items() if entry is None] == sorted(paths)[review_binaries.MAX_BINARY_FACTS :]
    assert len(searched) == review_binaries.MAX_BINARY_FACTS


def git(directory: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", *arguments],
        cwd=directory,
        check=True,
        capture_output=True,
        encoding="utf-8",
    ).stdout.strip()


def test_the_checkout_route_finds_a_binary_the_branch_deleted_and_later_added_again(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "README.md").write_text("base\n", encoding="utf-8")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "base")
    base = git(tmp_path, "rev-parse", "HEAD")
    native = tmp_path / "native"
    native.mkdir()
    (native / "Foo.dll").write_bytes(b"MZ\0\1")
    (native / "Bar.dll").write_bytes(b"MZ\0\2")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "add both")
    (native / "Foo.dll").unlink()
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "remove Foo, added by accident")
    removed = git(tmp_path, "rev-parse", "HEAD")
    (native / "Foo.dll").write_bytes(b"MZ\0\1")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "Foo again")
    head = git(tmp_path, "rev-parse", "HEAD")
    answers = review_binaries.checkout_deletions(tmp_path, base, head, ["native/Bar.dll", "native/Foo.dll"])
    assert answers == {"native/Bar.dll": Deletion("no", ""), "native/Foo.dll": Deletion("yes", removed)}


def branched(directory: Path) -> str:
    """A repository on a branch `topic` cut from its one commit, which holds no binary, and that commit."""
    git(directory, "init", "-q", "-b", "main")
    git(directory, "commit", "-q", "--allow-empty", "-m", "base")
    git(directory, "switch", "-q", "-c", "topic")
    return git(directory, "rev-parse", "HEAD")


def add_tool(directory: Path) -> None:
    (directory / "tool.dll").write_bytes(b"MZ\0\1")
    git(directory, "add", "tool.dll")
    git(directory, "commit", "-q", "-m", "add the tool")


def remove_tool(directory: Path) -> str:
    git(directory, "rm", "-q", "tool.dll")
    git(directory, "commit", "-q", "-m", "remove the tool")
    return git(directory, "rev-parse", "HEAD")


def test_the_checkout_route_finds_a_deletion_a_later_merge_undid(tmp_path: Path) -> None:
    base = branched(tmp_path)
    git(tmp_path, "switch", "-q", "-c", "other")
    add_tool(tmp_path)
    git(tmp_path, "switch", "-q", "topic")
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "the branch goes its own way")
    add_tool(tmp_path)
    removed = remove_tool(tmp_path)
    git(tmp_path, "merge", "-q", "--no-ff", "-m", "merge other", "other")
    assert (tmp_path / "tool.dll").is_file(), "the merge brought the file back"
    answers = review_binaries.checkout_deletions(tmp_path, base, "HEAD", ["tool.dll"])
    assert answers == {"tool.dll": Deletion("yes", removed)}


@pytest.mark.parametrize("dropped_from", ["the branch", "the branch it merges"])
def test_the_checkout_route_finds_a_deletion_the_merge_commit_itself_makes(tmp_path: Path, dropped_from: str) -> None:
    base = branched(tmp_path)
    git(tmp_path, "switch", "-q", "-c", "other")
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "the other branch goes its own way")
    if dropped_from == "the branch it merges":
        add_tool(tmp_path)
    git(tmp_path, "switch", "-q", "topic")
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "the branch goes its own way")
    if dropped_from == "the branch":
        add_tool(tmp_path)
    git(tmp_path, "merge", "-q", "--no-ff", "--no-commit", "other")
    git(tmp_path, "rm", "-q", "-f", "tool.dll")
    git(tmp_path, "commit", "-q", "-m", "merge other without the tool")
    merge = git(tmp_path, "rev-parse", "HEAD")
    assert len(git(tmp_path, "rev-list", "--parents", "-1", merge).split()) == 3, "a merge commit"
    add_tool(tmp_path)
    answers = review_binaries.checkout_deletions(tmp_path, base, "HEAD", ["tool.dll"])
    assert answers == {"tool.dll": Deletion("yes", merge)}


def test_the_checkout_route_answers_no_when_the_branch_merges_its_base_and_keeps_the_file(tmp_path: Path) -> None:
    branched(tmp_path)
    add_tool(tmp_path)
    git(tmp_path, "switch", "-q", "main")
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "the base moves on")
    git(tmp_path, "switch", "-q", "topic")
    git(tmp_path, "merge", "-q", "--no-ff", "-m", "merge the base in", "main")
    answers = review_binaries.checkout_deletions(tmp_path, "main", "HEAD", ["tool.dll"])
    assert answers == {"tool.dll": Deletion("no", "")}


def test_the_checkout_route_names_the_merge_that_took_the_base_s_deletion_in(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q", "-b", "main")
    add_tool(tmp_path)
    git(tmp_path, "switch", "-q", "-c", "topic")
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "the branch goes its own way")
    git(tmp_path, "switch", "-q", "main")
    remove_tool(tmp_path)
    git(tmp_path, "switch", "-q", "topic")
    git(tmp_path, "merge", "-q", "--no-ff", "-m", "merge the base in", "main")
    merge = git(tmp_path, "rev-parse", "HEAD")
    add_tool(tmp_path)
    answers = review_binaries.checkout_deletions(tmp_path, "main", "HEAD", ["tool.dll"])
    assert answers == {"tool.dll": Deletion("yes", merge)}, "the branch's merge deleted the file it holds again"


def test_the_checkout_route_finds_a_merge_that_drops_the_base_s_file_which_the_base_then_deletes(
    tmp_path: Path,
) -> None:
    branched(tmp_path)
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "the branch goes its own way")
    git(tmp_path, "switch", "-q", "main")
    add_tool(tmp_path)
    git(tmp_path, "switch", "-q", "topic")
    git(tmp_path, "merge", "-q", "--no-ff", "--no-commit", "main")
    git(tmp_path, "rm", "-q", "-f", "tool.dll")
    git(tmp_path, "commit", "-q", "-m", "merge the base in without the tool")
    merge = git(tmp_path, "rev-parse", "HEAD")
    git(tmp_path, "switch", "-q", "main")
    remove_tool(tmp_path)
    git(tmp_path, "switch", "-q", "topic")
    git(tmp_path, "merge", "-q", "--no-ff", "-m", "merge the base in again", "main")
    add_tool(tmp_path)
    # No parent inside the range differs from the first merge at the path, so git finds that merge uninteresting.
    answers = review_binaries.checkout_deletions(tmp_path, "main", "HEAD", ["tool.dll", "never.dll"])
    assert answers == {"tool.dll": Deletion("yes", merge), "never.dll": Deletion("no", "")}


def test_the_checkout_route_runs_no_text_converter_on_a_deleted_file(tmp_path: Path) -> None:
    base = branched(tmp_path)
    add_tool(tmp_path)
    removed = remove_tool(tmp_path)
    add_tool(tmp_path)
    mark = tmp_path / "converted"
    converter = tmp_path / "convert.py"
    converter.write_text(f"open({str(mark)!r}, 'w').close()\n", encoding="utf-8")
    command = f'"{Path(sys.executable).as_posix()}" "{converter.as_posix()}"'
    git(tmp_path, "config", "diff.tool.textconv", command)
    (tmp_path / ".git" / "info").mkdir(exist_ok=True)
    (tmp_path / ".git" / "info" / "attributes").write_text("*.dll diff=tool\n", encoding="utf-8")
    git(tmp_path, "show", removed)
    assert mark.is_file(), "a patch of the deletion runs the converter"
    mark.unlink()
    answers = review_binaries.checkout_deletions(tmp_path, base, "HEAD", ["tool.dll"])
    assert answers == {"tool.dll": Deletion("yes", removed)}
    assert not mark.exists(), "the answer reads no patch"


@pytest.mark.parametrize(
    ("setting", "value"),
    [("log.follow", "true"), ("log.diffMerges", "off"), ("log.diffMerges", "remerge"), ("diff.renames", "copies")],
)
def test_the_checkout_route_answers_the_same_whatever_the_user_s_log_settings(
    tmp_path: Path, setting: str, value: str
) -> None:
    base = branched(tmp_path)
    git(tmp_path, "config", setting, value)
    git(tmp_path, "switch", "-q", "-c", "other")
    add_tool(tmp_path)
    git(tmp_path, "mv", "tool.dll", "moved.dll")
    git(tmp_path, "commit", "-q", "-m", "move the tool aside")
    moved = git(tmp_path, "rev-parse", "HEAD")
    git(tmp_path, "switch", "-q", "topic")
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "the branch goes its own way")
    add_tool(tmp_path)
    git(tmp_path, "merge", "-q", "--no-ff", "-m", "merge other", "other")
    answers = review_binaries.checkout_deletions(tmp_path, base, "HEAD", ["tool.dll", "moved.dll"])
    assert answers == {"tool.dll": Deletion("yes", moved), "moved.dll": Deletion("no", "")}


def test_the_checkout_route_answers_no_when_merges_only_carry_the_file(tmp_path: Path) -> None:
    base = branched(tmp_path)
    git(tmp_path, "switch", "-q", "-c", "other")
    add_tool(tmp_path)
    git(tmp_path, "switch", "-q", "topic")
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "the branch goes its own way")
    git(tmp_path, "merge", "-q", "--no-ff", "-m", "merge other", "other")
    answers = review_binaries.checkout_deletions(tmp_path, base, "HEAD", ["tool.dll"])
    assert answers == {"tool.dll": Deletion("no", "")}


def deleted_then_added(directory: Path, deleted: str, added: str) -> tuple[str, str]:
    """A repository whose branch deletes `deleted` and then adds `added`, and the branch's base and head."""
    git(directory, "init", "-q", "-b", "main")
    (directory / deleted).parent.mkdir(parents=True, exist_ok=True)
    (directory / deleted).write_bytes(b"MZ\0\1")
    git(directory, "add", "-A")
    git(directory, "commit", "-q", "-m", "base")
    base = git(directory, "rev-parse", "HEAD")
    (directory / deleted).unlink()
    git(directory, "add", "-A")
    git(directory, "commit", "-q", "-m", "remove one")
    (directory / added).parent.mkdir(parents=True, exist_ok=True)
    (directory / added).write_bytes(b"MZ\0\2")
    git(directory, "add", "-A")
    git(directory, "commit", "-q", "-m", "add another")
    return base, git(directory, "rev-parse", "HEAD")


def test_the_checkout_route_matches_a_name_holding_wildcard_characters_literally(tmp_path: Path) -> None:
    base, head = deleted_then_added(tmp_path, "lib/a.dll", "lib/[ab].dll")
    answers = review_binaries.checkout_deletions(tmp_path, base, head, ["lib/[ab].dll"])
    assert answers == {"lib/[ab].dll": Deletion("no", "")}, "the deletion of lib/a.dll is another file's"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows refuses a colon in a file's name")
def test_the_checkout_route_reads_a_name_beginning_with_a_colon_as_its_name_never_as_pathspec_magic(
    tmp_path: Path,
) -> None:
    base, head = deleted_then_added(tmp_path, "lib/a.dll", ":(top)lib/a.dll")
    answers = review_binaries.checkout_deletions(tmp_path, base, head, [":(top)lib/a.dll"])
    assert answers == {":(top)lib/a.dll": Deletion("no", "")}, "the deletion of lib/a.dll is another file's"


def test_the_checkout_route_names_a_signed_deletion_by_its_commit_where_the_log_shows_signatures(
    tmp_path: Path,
) -> None:
    # The repository's own configuration, never the user's: log.showSignature makes git print the signature check's
    # lines before each commit of a log, and the SSH program named here does not exist, so none runs.
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "log.showSignature", "true")
    git(tmp_path, "config", "gpg.ssh.program", str(tmp_path / "no program here"))
    (tmp_path / "Foo.dll").write_bytes(b"MZ\0\1")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "base")
    base = git(tmp_path, "rev-parse", "HEAD")
    git(tmp_path, "rm", "-q", "Foo.dll")
    tree = git(tmp_path, "write-tree")
    removed = signed_commit(tmp_path, tree, base, "remove Foo")
    assert "No signature" in git(tmp_path, "log", "-1", "--format=%H", removed), "the setting shows signatures"
    answers = review_binaries.checkout_deletions(tmp_path, base, removed, ["Foo.dll"])
    assert answers == {"Foo.dll": Deletion("yes", removed)}


def test_the_checkout_route_answers_unknown_when_git_cannot_read_the_range(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q", "-b", "main")
    answers = review_binaries.checkout_deletions(tmp_path, "a" * 40, "b" * 40, ["native/Foo.dll"])
    assert answers["native/Foo.dll"].state == "unknown"
    assert answers["native/Foo.dll"].detail


def shallow_clone(origin: Path, directory: Path, depth: int) -> Path:
    """A clone of every branch of `origin`, each cut `depth` commits below its tip. The address is a URL, since git
    ignores the depth when it copies a path."""
    git(origin, "clone", "-q", "--depth", str(depth), "--no-single-branch", origin.as_uri(), str(directory))
    return directory


def test_a_shallow_checkout_that_lacks_the_deletion_answers_unknown_and_never_no(tmp_path: Path) -> None:
    origin = tmp_path / "origin"
    origin.mkdir()
    base = branched(origin)
    add_tool(origin)
    removed = remove_tool(origin)
    (origin / "other.dll").write_bytes(b"MZ\0\2")
    git(origin, "add", "other.dll")
    add_tool(origin)
    head = git(origin, "rev-parse", "HEAD")
    whole = review_binaries.checkout_deletions(origin, base, head, ["other.dll", "tool.dll"])
    assert whole == {"other.dll": Deletion("no", ""), "tool.dll": Deletion("yes", removed)}
    checkout = shallow_clone(origin, tmp_path / "checkout", depth=1)
    assert git(checkout, "log", "--format=%H", f"{base}..{head}") == head, "the clone holds the range's last commit"
    answers = review_binaries.checkout_deletions(checkout, base, head, ["other.dll", "tool.dll"])
    assert {path: deletion.state for path, deletion in answers.items()} == {
        "other.dll": "unknown",
        "tool.dll": "unknown",
    }
    assert all("shallow" in deletion.detail for deletion in answers.values())


def test_a_shallow_checkout_that_takes_a_base_commit_for_the_branch_s_answers_unknown_and_never_yes(
    tmp_path: Path,
) -> None:
    # The base branch deleted the tool before the branch was cut. The clone's history of the base stops above that
    # commit, so git no longer knows that the base reaches it and lists it among the pull request's own.
    origin = tmp_path / "origin"
    origin.mkdir()
    git(origin, "init", "-q", "-b", "main")
    add_tool(origin)
    remove_tool(origin)
    git(origin, "switch", "-q", "-c", "topic")
    add_tool(origin)
    head = git(origin, "rev-parse", "HEAD")
    git(origin, "switch", "-q", "main")
    for later in ("one", "two", "three"):
        git(origin, "commit", "-q", "--allow-empty", "-m", later)
    base = git(origin, "rev-parse", "HEAD")
    whole = review_binaries.checkout_deletions(origin, base, head, ["tool.dll"])
    assert whole == {"tool.dll": Deletion("no", "")}
    checkout = shallow_clone(origin, tmp_path / "checkout", depth=3)
    answers = review_binaries.checkout_deletions(checkout, base, head, ["tool.dll"])
    assert answers["tool.dll"].state == "unknown"
    assert "shallow" in answers["tool.dll"].detail


def test_a_shallow_checkout_answers_once_its_history_is_fetched(tmp_path: Path) -> None:
    origin = tmp_path / "origin"
    origin.mkdir()
    base = branched(origin)
    add_tool(origin)
    head = git(origin, "rev-parse", "HEAD")
    checkout = shallow_clone(origin, tmp_path / "checkout", depth=1)
    git(checkout, "fetch", "-q", "--unshallow")
    answers = review_binaries.checkout_deletions(checkout, base, head, ["tool.dll"])
    assert answers == {"tool.dll": Deletion("no", "")}


@pytest.mark.parametrize("answer", ["", "--is-shallow-repository\n"])
def test_the_checkout_route_answers_unknown_when_git_does_not_say_whether_it_is_shallow(
    tmp_path: Path, answer: str
) -> None:
    # A git older than the option prints it back and exits 0.
    calls: list[list[str]] = []

    def runner(arguments: Sequence[str], timeout: float) -> GitResult:
        calls.append(list(arguments))
        return GitResult(0, answer, "")

    paths = ["native/Bar.dll", "native/Foo.dll"]
    answers = review_binaries.checkout_deletions(tmp_path, "a" * 40, "b" * 40, paths, runner=runner)
    assert list(answers) == paths
    assert {deletion.state for deletion in answers.values()} == {"unknown"}
    assert all(repr(answer.strip()) in deletion.detail for deletion in answers.values())
    assert len(calls) == 1, "no history is read"


def test_the_checkout_route_answers_unknown_for_every_path_when_git_cannot_say_whether_it_is_shallow(
    tmp_path: Path,
) -> None:
    calls: list[list[str]] = []

    def runner(arguments: Sequence[str], timeout: float) -> GitResult:
        calls.append(list(arguments))
        return GitResult(128, "", "fatal: not a git repository\n")

    paths = ["native/Bar.dll", "native/Foo.dll"]
    answers = review_binaries.checkout_deletions(tmp_path, "a" * 40, "b" * 40, paths, runner=runner)
    assert list(answers) == paths
    assert {deletion.state for deletion in answers.values()} == {"unknown"}
    assert all("not a git repository" in deletion.detail for deletion in answers.values())
    assert ["log" in call for call in calls] == [False], "no history is read"


def test_the_checkout_route_reads_past_a_replacement_that_hides_the_deletion(tmp_path: Path) -> None:
    base = branched(tmp_path)
    add_tool(tmp_path)
    removed = remove_tool(tmp_path)
    add_tool(tmp_path)
    head = git(tmp_path, "rev-parse", "HEAD")
    git(tmp_path, "replace", "--graft", head, base)
    assert git(tmp_path, "rev-list", f"{base}..{head}") == head, "git passes over the deletion"
    answers = review_binaries.checkout_deletions(tmp_path, base, head, ["tool.dll"])
    assert answers == {"tool.dll": Deletion("yes", removed)}


def test_the_checkout_route_reads_past_a_replacement_that_cuts_the_base_s_history(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q", "-b", "main")
    add_tool(tmp_path)
    removed = remove_tool(tmp_path)
    git(tmp_path, "switch", "-q", "-c", "topic")
    add_tool(tmp_path)
    head = git(tmp_path, "rev-parse", "HEAD")
    git(tmp_path, "switch", "-q", "main")
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "later")
    base = git(tmp_path, "rev-parse", "HEAD")
    git(tmp_path, "replace", "--graft", base)
    listed = git(tmp_path, "rev-list", f"{base}..{head}").splitlines()
    assert removed in listed, "git takes the base's commit for the branch's"
    answers = review_binaries.checkout_deletions(tmp_path, base, head, ["tool.dll"])
    assert answers == {"tool.dll": Deletion("no", "")}


def test_the_checkout_route_reads_past_a_grafts_file_that_hides_the_deletion(tmp_path: Path) -> None:
    # A grafts file gives a commit other parents as a replace ref does, and git's option against one leaves the other.
    base = branched(tmp_path)
    add_tool(tmp_path)
    removed = remove_tool(tmp_path)
    add_tool(tmp_path)
    head = git(tmp_path, "rev-parse", "HEAD")
    grafts = tmp_path / ".git" / "info" / "grafts"
    grafts.parent.mkdir(exist_ok=True)
    grafts.write_text(f"{head} {base}\n", encoding="ascii")
    assert git(tmp_path, "rev-list", f"{base}..{head}") == head, "git passes over the deletion"
    answers = review_binaries.checkout_deletions(tmp_path, base, head, ["tool.dll"])
    assert answers == {"tool.dll": Deletion("yes", removed)}


def test_the_github_route_finds_a_deletion_among_the_pull_request_s_own_commits() -> None:
    pull_commits = ["c1", "c2", "c3"]
    path_commits = {"native/Foo.dll": ["c3", "c2", "c1", "old-base-commit"], "native/Bar.dll": ["c1"]}
    removed = {"c2": {"native/Foo.dll"}, "c1": set(), "c3": set()}
    reads: list[str] = []

    def removed_in(commit: str) -> set[str]:
        reads.append(commit)
        return removed[commit]

    answers = review_binaries.github_deletions(
        ["native/Bar.dll", "native/Foo.dll"],
        head="c3",
        pull_commits=lambda: (dict.fromkeys(pull_commits, False), True),
        path_commits=lambda path: (path_commits[path], True),
        removed_in=removed_in,
    )
    assert answers == {"native/Bar.dll": Deletion("no", ""), "native/Foo.dll": Deletion("yes", "c2")}
    assert "old-base-commit" not in reads, "a commit the pull request does not hold is never read"


def test_the_github_route_reads_a_rename_as_a_deletion_and_an_incomplete_file_list_as_unknown() -> None:
    import json

    from github_client import CommandResult
    from review_github import GitHubClient

    sha = "a" * 40

    def deleted(page: object) -> Deletion:
        client = GitHubClient(lambda arguments: CommandResult(0, json.dumps([page]), ""))
        return review_binaries.github_deletions(
            ["a.dll"],
            head=sha,
            pull_commits=lambda: ({sha: False}, True),
            path_commits=lambda path: ([sha], True),
            removed_in=lambda commit: client.removed_paths("o/r", commit),
        )["a.dll"]

    renamed = {"status": "renamed", "filename": "b.dll", "previous_filename": "a.dll"}
    assert deleted({"files": [renamed]}) == Deletion("yes", sha), "the checkout route reads a rename aside as deleted"
    assert deleted({"files": [{"status": "removed", "filename": "a.dll"}]}) == Deletion("yes", sha)
    assert deleted({}).state == "unknown"
    assert "files" in deleted({}).detail
    many = {"files": [{"status": "added", "filename": f"f{index}.dll"} for index in range(3000)]}
    assert deleted(many).state == "unknown"


def test_the_github_route_answers_unknown_when_github_lists_none_of_the_pull_request_s_commits() -> None:
    import json

    from github_client import CommandResult
    from review_github import GitHubClient

    client = GitHubClient(lambda arguments: CommandResult(0, json.dumps([]), ""))
    answers = review_binaries.github_deletions(
        ["a.dll"],
        head="a" * 40,
        pull_commits=lambda: client.list_pull_commit_ids("o/r", 7),
        path_commits=lambda path: (["a" * 40], True),
        removed_in=lambda commit: set(),
    )
    assert answers["a.dll"] == Deletion("unknown", "GitHub lists only part of the pull request's commits")


def test_the_github_route_answers_unknown_when_github_lists_only_part_of_a_path_s_commits() -> None:
    answers = review_binaries.github_deletions(
        ["native/Foo.dll", "native/Bar.dll"],
        head="c2",
        pull_commits=lambda: ({"c1": False, "c2": False}, True),
        path_commits=lambda path: (["c2", "c1"], False),
        removed_in=lambda commit: {"native/Bar.dll"} if commit == "c1" else set(),
    )
    assert answers["native/Bar.dll"] == Deletion("yes", "c1"), "a deletion found on a cut list is still found"
    assert answers["native/Foo.dll"] == Deletion(
        "unknown", "GitHub lists only part of the commits that touched the file"
    )


def test_the_github_route_answers_unknown_past_its_read_cap_or_on_an_incomplete_commit_list() -> None:
    many = [f"c{index}" for index in range(review_binaries.MAX_COMMIT_READS + 5)]
    answers = review_binaries.github_deletions(
        ["native/Foo.dll"],
        head="c0",
        pull_commits=lambda: (dict.fromkeys(many, False), True),
        path_commits=lambda path: (many, True),
        removed_in=lambda commit: set(),
    )
    assert answers["native/Foo.dll"].state == "unknown"
    assert "cap" in answers["native/Foo.dll"].detail
    answers = review_binaries.github_deletions(
        ["native/Foo.dll"],
        head="c1",
        pull_commits=lambda: ({"c1": False}, False),
        path_commits=lambda path: (["c1"], True),
        removed_in=lambda commit: set(),
    )
    assert answers["native/Foo.dll"] == Deletion("unknown", "GitHub lists only part of the pull request's commits")


@pytest.mark.parametrize(("commits", "state"), [(-1, "no"), (0, "no"), (1, "unknown")])
def test_the_github_route_answers_unknown_only_when_a_commit_was_left_unread_at_the_cap(
    commits: int, state: str
) -> None:
    touching = [f"c{index}" for index in range(review_binaries.MAX_COMMIT_READS + commits)]
    read: list[str] = []

    def removed_in(commit: str) -> set[str]:
        read.append(commit)
        return set()

    answers = review_binaries.github_deletions(
        ["a.dll", "b.dll", "c.dll"],
        head="late",
        pull_commits=lambda: (dict.fromkeys([*touching, "late"], False), True),
        path_commits=lambda path: ({"a.dll": touching, "b.dll": [], "c.dll": ["late"]}[path], True),
        removed_in=removed_in,
    )
    assert answers["a.dll"].state == state
    assert answers["b.dll"] == Deletion("no", ""), "no commit touched it, so none was left unread"
    assert answers["c.dll"].state == ("no" if commits < 0 else "unknown"), "the cap holds over every path of a run"
    assert len(read) == review_binaries.MAX_COMMIT_READS


def test_the_github_route_answers_no_only_where_no_merge_can_hide_a_deletion() -> None:
    def answers(merge: bool, deleting: str | None) -> dict[str, Deletion]:
        return review_binaries.github_deletions(
            ["a.dll", "untouched.dll"],
            head="c2",
            pull_commits=lambda: ({"c1": False, "c2": merge}, True),
            path_commits=lambda path: (["c1"] if path == "a.dll" else [], True),
            removed_in=lambda commit: {"a.dll"} if commit == deleting else set(),
        )

    assert answers(False, None) == {"a.dll": Deletion("no", ""), "untouched.dll": Deletion("no", "")}
    hidden = answers(True, None)
    assert {answer.state for answer in hidden.values()} == {"unknown"}
    assert all("holds a merge" in answer.detail for answer in hidden.values())
    assert answers(True, "c1")["a.dll"] == Deletion("yes", "c1"), "a deletion GitHub lists is still found"


@pytest.mark.parametrize("touching", [["h"], ["c2", "h"], []])
def test_the_github_route_answers_unknown_when_a_push_replaced_the_reviewed_commits(touching: list[str]) -> None:
    def answer(listed: Mapping[str, bool], whole: bool = True) -> Deletion:
        return review_binaries.github_deletions(
            ["a.dll"],
            head="h",
            pull_commits=lambda: (listed, whole),
            path_commits=lambda path: (touching, True),
            removed_in=lambda commit: {"a.dll"} if commit == "c2" else set(),
        )["a.dll"]

    replaced = Deletion("unknown", review_binaries.HEAD_NOT_LISTED)
    assert answer({"squashed": False}) == replaced
    assert answer({"squashed": True}) == replaced, "the merge the new commits hold is not the reviewed commits'"
    assert answer({}) == replaced
    assert answer({"squashed": False}, whole=False).detail == "GitHub lists only part of the pull request's commits"
    kept = answer({"c2": False, "amended": False})
    assert kept == (Deletion("yes", "c2") if "c2" in touching else replaced), "a deletion found is still found"
    assert answer({"h": False}) == Deletion("no", "")


def test_the_github_route_answers_unknown_when_a_read_fails() -> None:
    from github_client import GitHubError

    def fails(path: str) -> tuple[list[str], bool]:
        raise GitHubError("rate limited")

    answers = review_binaries.github_deletions(
        ["native/Foo.dll"],
        head="c1",
        pull_commits=lambda: ({"c1": False}, True),
        path_commits=fails,
        removed_in=lambda commit: set(),
    )
    assert answers["native/Foo.dll"].state == "unknown"
    assert "rate limited" in answers["native/Foo.dll"].detail


def test_the_search_pattern_matches_the_name_in_any_case_as_windows_build_files_write_it() -> None:

    pattern = review_binaries.search_pattern("native/Foo.Interop.dll")
    assert re.search(pattern, '<Content Include="native\\FOO.interop.DLL" />')


@pytest.mark.parametrize(
    ("name", "same", "other"),
    [
        # A letter whose upper or lower case is several letters keeps only its one-letter forms, as Windows compares a
        # file's name ignoring case one character for one: ß is not SS, ﬁ is not FI, İ is not i.
        ("ß.dll", ["ß.dll", "ß.DLL"], ["S.dll", "SS.dll", "ss.dll"]),
        ("ﬁ.dll", ["ﬁ.dll"], ["F.dll", "I.dll", "FI.dll", "fi.dll"]),
        ("İ.dll", ["İ.dll"], ["i.dll", "I.dll"]),
        ("café.dll", ["café.dll", "CAFÉ.DLL", "Café.Dll"], ["cafe.dll", "caf.dll"]),
        ("ǅ.dll", ["ǅ.dll", "ǆ.dll", "Ǆ.dll"], ["d.dll", "DŽ.dll"]),
        # Windows' upper-case table maps a Greek letter with a subscript iota onto its title case, one character, though
        # Unicode's upper case of it is two: so ᾀ and ᾈ name one file.
        ("\u1f80.dll", ["\u1f80.dll", "\u1f88.dll"], ["\u1f00.dll", "\u1f08\u0399.dll"]),
        ("\u1f88.dll", ["\u1f88.dll", "\u1f80.dll"], ["\u1f08.dll"]),
        ("\u1ff3.dll", ["\u1ff3.dll", "\u1ffc.dll"], ["\u03c9.dll"]),
    ],
)
def test_the_search_pattern_matches_a_name_by_its_one_character_case_forms_only(
    name: str, same: list[str], other: list[str]
) -> None:
    pattern = review_binaries.search_pattern(f"native/{name}")
    for spelling in same:
        assert re.fullmatch(pattern, spelling), spelling
    for spelling in other:
        assert not re.fullmatch(pattern, spelling), spelling


@pytest.mark.parametrize(
    ("name", "same", "other"),
    [
        ("\u017f.dll", ["\u017f.dll", "S.dll"], ["s.dll"]),
        ("s.dll", ["s.dll", "S.dll"], ["\u017f.dll"]),
        ("\u0131.dll", ["\u0131.dll", "I.dll"], ["i.dll"]),
        ("i.dll", ["i.dll", "I.dll"], ["\u0131.dll", "\u0130.dll"]),
    ],
)
def test_the_search_pattern_matches_more_than_windows_equates_for_the_long_s_and_the_dotless_i(
    name: str, same: list[str], other: list[str]
) -> None:
    # Windows' upper-case table maps neither the long s nor the dotless i, so it keeps each apart from S and from I,
    # while Unicode upper-cases them to S and I. The search matches those too: a match it need not make only names
    # one more build file for the reviewer to read, while one it missed would say no build file names the binary.
    pattern = review_binaries.search_pattern(f"native/{name}")
    for spelling in same:
        assert re.fullmatch(pattern, spelling), spelling
    for spelling in other:
        assert not re.fullmatch(pattern, spelling), spelling


def test_the_search_pattern_finds_a_name_with_a_letter_outside_ascii_in_any_locale_git_grep_runs_in(
    tmp_path: Path,
) -> None:
    # In the C locale, a bracket expression is a set of bytes, so a bracket of two letters outside ASCII matches
    # neither: the name must be spelled so each case form is matched whole.
    (tmp_path / "App.csproj").write_text('<Content Include="native\\CAFÉ.dll" />\n', encoding="utf-8")
    found = subprocess.run(
        ["git", "grep", "--no-index", "-n", "-E", "-e", review_binaries.search_pattern("native/café.dll"), "--"],
        cwd=tmp_path,
        env={**os.environ, "LC_ALL": "C"},
        capture_output=True,
        encoding="utf-8",
        check=False,
    )
    assert found.returncode == 0, found.stderr
    assert found.stdout.startswith("App.csproj:1:")


# Lines a build file writes `Core.dll` in, each naming that file.
NAMING = (
    "Core.dll",
    "Core.dll\r",
    "  Core.dll  ",
    "\tCore.dll\t\\",
    '<None Include="lib\\x64\\Core.dll" />',
    "<None Include='lib/Core.dll' />",
    "<HintPath>Core.dll</HintPath>",
    "<HintPath>$(OutDir)Core.dll</HintPath>",
    "<Libraries>Other.dll;Core.dll;Last.dll</Libraries>",
    "Assembly=Core.dll",
    '"files": ["lib/Core.dll", "readme.md"]',
    '"command": "copy \\"Core.dll\\" out"',
    '"command": "copy \\u0022Core.dll\\u0022 out"',
    '<Exec Command="copy &quot;Core.dll&quot; out" />',
    "COPY lib\\CORE.DLL C:\\app\\",
    "install(FILES ${LIBS}/Core.dll DESTINATION bin)",
    "out/Core.dll: core.c",
    "csc /r:Core.dll,Other.dll",
    'Source: "{app}\\Core.dll"; DestDir: "{app}"',
    "copy %~dp0Core.dll out",
    "copy %LIB%Core.dll out",
    "https://example.invalid/get?path=lib%2FCore.dll%3Bx",
    "/p:Files=Other.dll%3BCore.dll",
    '<None Include="lib\\*Core.dll" />',
    '<None Include="lib\\Core.dll*" />',
    "<!--Core.dll-->",
    '<Error Text="Build first: it needs Core.dll." />',
    '<Reference Include="Core.dll, Version=1.0.0.0" />',
)
# Lines naming only a file whose name holds `Core.dll`, or none.
NAMING_ANOTHER = (
    "<HintPath>lib\\MyApp.Core.dll</HintPath>",
    "<HintPath>lib\\MyCore.dll</HintPath>",
    "MyApp-Core.dll",
    "MyApp_Core.dll",
    "x64Core.dll",
    "$(AssemblyName).Core.dll",
    '<None Include="*.Core.dll" />',
    '<None Include="lib\\Core.dll.config" />',
    "Core.dll-old",
    "Core.dll_old",
    "Core.dll2",
    "Core.dllx",
    "\u00e9Core.dll",
    "Core.dll\u00e9",
    '<None Include="lib\\*.dll" />',
    '<None Include="lib\\Core.*" />',
    "Core%2Edll",
)


@pytest.mark.parametrize("line", NAMING)
def test_a_line_that_writes_the_file_s_own_name_names_it(line: str) -> None:
    assert re.search(review_binaries.search_pattern("lib/Core.dll"), line)


@pytest.mark.parametrize("line", NAMING_ANOTHER)
def test_a_line_that_writes_only_a_longer_name_or_a_wildcard_does_not_name_the_file(line: str) -> None:
    assert not re.search(review_binaries.search_pattern("lib/Core.dll"), line)


@pytest.mark.parametrize("tree", [True, False], ids=["a commit's tree", "files no repository holds"])
def test_git_grep_finds_the_lines_that_name_the_file_and_no_other_in_the_c_locale(tmp_path: Path, tree: bool) -> None:
    # A name at the start of a file is after its byte order mark, where the file has one.
    lines = ("\ufeffCore.dll", *NAMING, *NAMING_ANOTHER, "Core.dll")
    (tmp_path / "App.csproj").write_bytes("\n".join(lines).encode("utf-8"))
    arguments = ["git", "grep", "--line-number", "-h", "-a", "-E", "-e", review_binaries.search_pattern("lib/Core.dll")]
    if tree:
        git(tmp_path, "init", "-q", "-b", "main")
        git(tmp_path, "config", "core.autocrlf", "false")
        git(tmp_path, "add", "-A")
        git(tmp_path, "commit", "-q", "-m", "base")
        arguments += ["HEAD", "--"]
    else:
        arguments += ["--no-index", "--"]
    found = subprocess.run(
        arguments, cwd=tmp_path, env={**os.environ, "LC_ALL": "C"}, capture_output=True, encoding="utf-8", check=False
    )
    assert found.returncode == 0, found.stderr
    numbers = [int(line.partition(":")[0]) for line in found.stdout.split("\n") if line]
    assert [lines[number - 1] for number in numbers] == ["\ufeffCore.dll", *NAMING, "Core.dll"]


@pytest.mark.parametrize("name", ["App Logo.png", "_a-b.c.dll", "a+b (1).dll", "[x]{y}$^.so", "-.dll", "caf\u00e9.dll"])
def test_a_name_holding_a_character_the_search_reads_as_an_edge_or_a_pattern_is_found_as_itself(name: str) -> None:
    pattern = review_binaries.search_pattern(f"lib/{name}")
    assert re.search(pattern, f'<None Include="lib\\{name}" />')
    assert not re.search(pattern, f'<None Include="lib\\x{name}" />')
    assert not re.search(pattern, f'<None Include="lib\\{name}.config" />')


def test_a_search_that_fails_leaves_the_references_unknown_naming_why_never_none() -> None:
    def search(pattern: str) -> tuple[list[tuple[str, str, str]], bool]:
        raise review_binaries.SearchError("git grep could not search every file: error: unable to read 1234")

    facts = review_binaries.gather(
        {"img/logo.png": ".png"}, {"img/logo.png": MODIFIED}, search=search, deletions=lambda paths: {}
    )
    assert facts == {
        "img/logo.png": {
            "change": "modified",
            "references_unknown": "git grep could not search every file: error: unable to read 1234",
        }
    }


def test_a_repository_s_own_globs_add_build_files_to_the_suite_s() -> None:
    assert not review_binaries.is_build_file("deploy/release.manifest")
    assert review_binaries.is_build_file("deploy/release.manifest", ("*.manifest",))
    named, _ = review_binaries.references(
        [("deploy/release.manifest", "1", "Foo.dll")], more=False, globs=("*.manifest",)
    )
    assert named == ["deploy/release.manifest"]
    facts = review_binaries.gather(
        {"img/logo.png": ".png"},
        {"img/logo.png": MODIFIED},
        search=lambda pattern: ([("deploy/release.manifest", "1", "logo.png")], False),
        deletions=lambda paths: {},
        globs=("*.MANIFEST",),
    )
    entry = facts["img/logo.png"]
    assert entry is not None
    assert entry["references"] == ["deploy/release.manifest"]


def test_the_checkout_route_runs_git_through_the_runner_it_is_given(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    def runner(arguments: Sequence[str], timeout: float) -> GitResult:
        calls.append(list(arguments))
        return GitResult(0, "false\n" if "--is-shallow-repository" in arguments else "", "")

    answers = review_binaries.checkout_deletions(tmp_path, "a" * 40, "b" * 40, ["native/Foo.dll"], runner=runner)
    assert answers == {"native/Foo.dll": Deletion("no", "")}
    assert len(calls) == 2
    assert calls[1][-3:] == [f"{'a' * 40}..{'b' * 40}", "--", ":(literal)native/Foo.dll"]
