"""Regression suite for tools/private_scan.py's scan of a push, run by itself and from the pre-push hook that
docs/releasing.md gives a clone's owner.

Each test pushes from a clone made here to a bare repository made here, against a list made here; no real private-term
list is read.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path
from typing import override

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

from git_client import GitClient, GitError, GitResult, subcommand
from markdown_sections import find_fences, markdown_section

from tools import private_scan

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
SCAN = REPOSITORY_ROOT / "tools" / "private_scan.py"
RELEASING = REPOSITORY_ROOT / "docs" / "releasing.md"
ABSENT = "0" * 40


class CountingClient(GitClient):
    """A client that records each git command's words."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[list[str]] = []

    @override
    def run(
        self,
        arguments: Sequence[str],
        *,
        directory: str | Path | None = None,
        timeout: float | None = None,
        input_bytes: bytes | None = None,
        pattern: str | None = None,
    ) -> GitResult:
        self.calls.append(list(arguments))
        return super().run(arguments, directory=directory, timeout=timeout, input_bytes=input_bytes, pattern=pattern)


class StubClient(CountingClient):
    """A client whose git answers one subcommand with a result or an error, and runs any other."""

    def __init__(self, stubbed: str, answer: GitResult | GitError) -> None:
        super().__init__()
        self.stubbed = stubbed
        self.answer = answer

    @override
    def run(
        self,
        arguments: Sequence[str],
        *,
        directory: str | Path | None = None,
        timeout: float | None = None,
        input_bytes: bytes | None = None,
        pattern: str | None = None,
    ) -> GitResult:
        if subcommand(arguments) != self.stubbed:
            return super().run(
                arguments, directory=directory, timeout=timeout, input_bytes=input_bytes, pattern=pattern
            )
        if isinstance(self.answer, GitError):
            raise self.answer
        return self.answer


def git(folder: Path, *arguments: str, stdin: bytes | None = None) -> str:
    return GitClient().output(list(arguments), directory=folder, input_bytes=stdin).strip()


def commit(folder: Path, files: dict[str, str | None], message: str = "a change", *options: str) -> str:
    """The commit that writes each of `files`, or deletes one given None, in `folder`'s working tree."""
    for name, text in files.items():
        path = folder / name
        if text is None:
            path.unlink()
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode("utf-8"))
    git(folder, "add", "--all", "--", ".")
    git(folder, "commit", "-q", "--allow-empty", "-m", message, *options)
    return git(folder, "rev-parse", "HEAD")


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """A clone on `main`, whose remote `origin` holds its one commit."""
    remote, folder = tmp_path / "remote.git", tmp_path / "hub"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    git(tmp_path, "init", "-q", "-b", "main", str(folder))
    git(folder, "remote", "add", "origin", str(remote))
    commit(folder, {"f.txt": "nothing here\n"})
    git(folder, "push", "-q", "origin", "main")
    return folder


@pytest.fixture
def listed(tmp_path: Path) -> Path:
    path = tmp_path / "terms.txt"
    path.write_text("qzvone\nqzvtwo qzvsix\n", encoding="utf-8")
    return path


def update(folder: Path, ref: str, *, held: str = ABSENT) -> str:
    """The line git gives the hook for a push of `ref`, where the remote holds the object `held` for it."""
    return f"{ref} {git(folder, 'rev-parse', ref)} {ref} {held}\n"


def scan(
    listed: Path,
    folder: Path,
    capsys: pytest.CaptureFixture[str],
    *updates: str,
    remote: str = "origin",
    client: GitClient | None = None,
) -> tuple[int, list[str]]:
    code = private_scan.main(
        ["--terms", str(listed), "--push", remote], folder, client or GitClient(), "".join(updates).encode("utf-8")
    )
    return code, capsys.readouterr().out.splitlines()


def test_a_clean_push_says_what_it_read(clone: Path, listed: Path, capsys: pytest.CaptureFixture[str]) -> None:
    commit(clone, {"a.txt": "one\n", "b.txt": "two\n"})
    commit(clone, {"a.txt": "three\n"})
    found = scan(listed, clone, capsys, update(clone, "refs/heads/main", held=git(clone, "rev-parse", "origin/main")))
    assert found == (0, ["SCANNED 2 commits, 3 file versions, 1 refs, 0 already published", "CLEAN"])


def test_each_commit_is_read_whole_message_and_people(
    clone: Path, listed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first = commit(clone, {}, "a subject\n\na body with qzvtwo\nqzvsix in it")
    second = commit(clone, {}, "a change", "--author", "Qzvone Name <someone@example.invalid>")
    git(clone, "config", "user.email", "me@qzvone.invalid")
    third = commit(clone, {}, "a change", "--author", "Someone <someone@example.invalid>")
    found = scan(listed, clone, capsys, update(clone, "refs/heads/main"))
    assert found == (
        1,
        [
            "SCANNED 3 commits, 0 file versions, 1 refs, 0 already published",
            f"HIT {first[:12]} message:3 term 2",
            f"HIT {second[:12]} author term 1",
            f"HIT {third[:12]} committer term 1",
            "MATCHED",
        ],
    )


def test_a_file_version_a_later_commit_cleans_is_a_hit_at_the_commit_that_adds_it(
    clone: Path, listed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    added = commit(clone, {"notes.txt": "one\na qzvone here\n", "image.bin": "\0qzvone\0"})
    commit(clone, {"notes.txt": "one\n", "image.bin": None})
    found = scan(listed, clone, capsys, update(clone, "refs/heads/main"))
    assert found == (
        1,
        [
            "SCANNED 2 commits, 3 file versions, 1 refs, 0 already published",
            f"HIT {added[:12]} image.bin binary term 1",
            f"HIT {added[:12]} notes.txt:2 term 1",
            "MATCHED",
        ],
    )


def test_a_path_a_push_adds_or_renames_to_is_a_hit_and_one_already_published_is_not(
    clone: Path, listed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(clone, {"qzvone/old.txt": "text\n", "qzvone/gone.txt": "more\n"})
    git(clone, "push", "-q", "origin", "main")
    commit(clone, {"qzvone/gone.txt": None})
    (clone / "docs").mkdir()
    git(clone, "mv", "qzvone/old.txt", "docs/new.txt")
    commit(clone, {})
    main = update(clone, "refs/heads/main")
    assert scan(listed, clone, capsys, main) == (
        0,
        ["SCANNED 2 commits, 1 file versions, 1 refs, 0 already published", "CLEAN"],
    )
    git(clone, "mv", "docs/new.txt", "docs/QZVONE.txt")
    renamed = commit(clone, {})
    code, lines = scan(listed, clone, capsys, update(clone, "refs/heads/main"))
    assert (code, lines[1:]) == (1, [f"HIT {renamed[:12]} docs/[term 1].txt name term 1", "MATCHED"])


def test_a_link_target_and_a_submodule_path_are_read(
    clone: Path, listed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = git(clone, "hash-object", "-w", "--stdin", stdin=b"../qzvone")
    git(clone, "update-index", "--add", "--cacheinfo", f"120000,{target},link")
    git(clone, "update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},vendor/qzvone")
    git(clone, "config", "diff.ignoreSubmodules", "all")
    git(clone, "commit", "-q", "-m", "a change")
    head = git(clone, "rev-parse", "HEAD")[:12]
    code, lines = scan(listed, clone, capsys, update(clone, "refs/heads/main"))
    assert (code, lines) == (
        1,
        [
            "SCANNED 1 commits, 1 file versions, 1 refs, 0 already published",
            f"HIT {head} link link term 1",
            f"HIT {head} vendor/[term 1] name term 1",
            "MATCHED",
        ],
    )


def test_a_merge_is_read_for_what_no_parent_holds(
    clone: Path, listed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    git(clone, "switch", "-q", "-c", "topic")
    commit(clone, {"topic.txt": "one\n"})
    git(clone, "switch", "-q", "main")
    commit(clone, {"published.txt": "qzvone\n"}, "qzvone")
    git(clone, "push", "-q", "origin", "main")
    git(clone, "switch", "-q", "topic")
    git(clone, "merge", "-q", "--no-commit", "main")
    merge = commit(clone, {"topic.txt": "one\nqzvone\n", "evil.txt": "qzvtwo qzvsix\n"}, "a merge")
    # A second root, as a merge of another history brings in.
    git(clone, "switch", "-q", "--orphan", "other")
    root = commit(clone, {"root.txt": "a qzvone here\n"})
    git(clone, "switch", "-q", "topic")
    git(clone, "merge", "-q", "--allow-unrelated-histories", "-m", "both", "other")
    code, lines = scan(listed, clone, capsys, update(clone, "refs/heads/topic"))
    assert (code, lines[0], sorted(lines[1:-1])) == (
        1,
        "SCANNED 4 commits, 4 file versions, 1 refs, 0 already published",
        sorted(
            [
                f"HIT {merge[:12]} evil.txt:1 term 2",
                f"HIT {merge[:12]} topic.txt:2 term 1",
                f"HIT {root[:12]} root.txt:1 term 1",
            ]
        ),
    )


def test_the_name_of_a_new_ref_is_read_and_a_published_one_is_not(
    clone: Path, listed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    git(clone, "branch", "fix/qzvone-setup")
    ref = "refs/heads/fix/qzvone-setup"
    first = "SCANNED 0 commits, 0 file versions, 1 refs, 0 already published"
    found = scan(listed, clone, capsys, update(clone, ref))
    assert found == (1, [first, "HIT refs/heads/fix/[term 1]-setup name term 1", "MATCHED"])
    held = git(clone, "rev-parse", "main")
    assert scan(listed, clone, capsys, update(clone, ref, held=held)) == (0, [first, "CLEAN"])


def test_an_annotated_tag_is_read_through_every_tag_it_names(
    clone: Path, listed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    git(clone, "tag", "-a", "inner", "-m", "a subject\n\nqzvone")
    git(clone, "-c", "user.name=Qzvone", "tag", "-a", "outer", "-m", "a tag", "inner")
    inner, outer = (git(clone, "rev-parse", name)[:12] for name in ("inner", "outer"))
    found = scan(listed, clone, capsys, update(clone, "refs/tags/outer"))
    assert found == (
        1,
        [
            "SCANNED 0 commits, 0 file versions, 1 refs, 0 already published",
            f"HIT {outer} tagger term 1",
            f"HIT {inner} message:3 term 1",
            "MATCHED",
        ],
    )


def test_a_commit_a_merge_brings_in_is_read_until_a_tracking_ref_holds_it(
    clone: Path, listed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = git(clone, "rev-parse", "origin/main")
    published = commit(clone, {}, "qzvone")
    git(clone, "push", "-q", "origin", "main")
    git(clone, "update-ref", "refs/remotes/origin/main", before)
    main = update(clone, "refs/heads/main")
    code, lines = scan(listed, clone, capsys, main)
    assert (code, lines[1:]) == (1, [f"HIT {published[:12]} message:1 term 1", "MATCHED"])
    git(clone, "fetch", "-q", "origin")
    assert scan(listed, clone, capsys, main)[0] == 0


@pytest.mark.parametrize("remote", ["https://example.invalid/repository.git", "*", "other"])
def test_a_push_to_no_named_remote_or_one_never_fetched_reads_every_commit(
    clone: Path, listed: Path, capsys: pytest.CaptureFixture[str], remote: str
) -> None:
    git(clone, "remote", "add", "other", "nowhere")
    found = scan(listed, clone, capsys, update(clone, "refs/heads/main"), remote=remote)
    assert found == (0, ["SCANNED 1 commits, 1 file versions, 1 refs, 0 already published", "CLEAN"])


@pytest.mark.parametrize("updates", [(), (f"(delete) {ABSENT} refs/heads/qzvone {'1' * 40}\n",)])
def test_a_push_that_publishes_nothing_needs_no_list_and_starts_no_git(
    clone: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], updates: tuple[str, ...]
) -> None:
    client = CountingClient()
    assert scan(tmp_path / "missing.txt", clone, capsys, *updates, client=client) == (0, ["NOTHING_PUBLISHED"])
    assert client.calls == []


def test_a_local_name_that_holds_a_space_is_read(clone: Path, listed: Path, capsys: pytest.CaptureFixture[str]) -> None:
    line = f"HEAD@{{1 day ago}} {git(clone, 'rev-parse', 'HEAD')} refs/heads/old {ABSENT}\n"
    assert scan(listed, clone, capsys, line) == (
        0,
        ["SCANNED 0 commits, 0 file versions, 1 refs, 0 already published", "CLEAN"],
    )


@pytest.mark.parametrize(
    ("line", "reason"),
    [
        ("refs/heads/main\n", "git gave the hook a line this cannot read: refs/heads/main"),
        (
            f"main {'g' * 40} refs/heads/qzvone {ABSENT}\n",
            f"git gave the hook a line this cannot read: main {'g' * 40} refs/heads/[term 1] {ABSENT}",
        ),
        (
            f"main {'1' * 40} refs/heads/main {ABSENT}\n",
            "git cat-file printed no commit or tag for refs/heads/main that this can read",
        ),
        (
            f"main {{blob}} refs/heads/main {ABSENT}\n",
            "git cat-file printed no commit or tag for refs/heads/main that this can read",
        ),
    ],
    ids=["one-field", "no-object-name", "absent-object", "blob"],
)
def test_an_update_the_scan_cannot_read_is_no_answer(
    clone: Path, listed: Path, capsys: pytest.CaptureFixture[str], line: str, reason: str
) -> None:
    given = line.replace("{blob}", git(clone, "rev-parse", "HEAD:f.txt"))
    assert scan(listed, clone, capsys, given) == (1, [f"FAILED not scanned: {reason}"])


@pytest.mark.parametrize(
    ("stubbed", "answer", "reason"),
    [
        ("remote", GitResult(128, "", "fatal: no\n"), "git remote failed: fatal: no"),
        ("rev-list", GitError("git did not finish", kind="timeout"), "git rev-list failed: git did not finish"),
        ("rev-list", GitResult(0, "HEAD\n", ""), "git rev-list printed a commit this cannot read: HEAD"),
        ("diff-tree", GitResult(128, "", "fatal: at qzvone\n"), "git diff-tree failed: fatal: at [term 1]"),
        ("diff-tree", GitResult(0, "", ""), "git diff-tree did not answer for every commit"),
        ("diff-tree", GitResult(0, "x\0", ""), "git diff-tree printed an entry this cannot read: x"),
        ("diff-tree", GitResult(0, "x", ""), "git diff-tree printed an entry this cannot read: x"),
        ("diff-tree", GitResult(0, ":1 2 A\0f\0", ""), "git diff-tree printed an entry this cannot read: :1 2 A"),
    ],
    ids=[
        "remote-exit-128",
        "rev-list-timeout",
        "rev-list-no-name",
        "diff-tree-exit-128",
        "diff-tree-silent",
        "diff-tree-unread",
        "diff-tree-cut",
        "diff-tree-record",
    ],
)
def test_a_push_scan_that_cannot_finish_is_no_answer(
    clone: Path,
    listed: Path,
    capsys: pytest.CaptureFixture[str],
    stubbed: str,
    answer: GitResult | GitError,
    reason: str,
) -> None:
    commit(clone, {"a.txt": "one\n"})
    found = scan(listed, clone, capsys, update(clone, "refs/heads/main"), client=StubClient(stubbed, answer))
    assert found == (1, [f"FAILED not scanned: {reason}"])


def test_a_list_the_scan_refuses_stops_the_push(
    clone: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    client = CountingClient()
    code, lines = scan(tmp_path / "missing.txt", clone, capsys, update(clone, "refs/heads/main"), client=client)
    assert (code, len(lines), client.calls) == (1, 1, [])
    assert lines[0].startswith("FAILED not scanned: no private-term list at ")


def test_a_push_scan_and_a_file_scan_are_two_runs(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as raised:
        private_scan.main(["--push", "origin", "--file", "body.md"])
    assert raised.value.code == 2


def published(folder: Path, files: dict[str, str | None]) -> str:
    """The commit of `files` on `main`, which the remote then holds."""
    name = commit(folder, files)
    git(folder, "push", "-q", "origin", "main")
    return name


def test_a_line_the_remote_already_holds_at_that_path_is_counted_and_not_reported(
    clone: Path, listed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    published(clone, {"table.txt": "a\nan ordinary qzvone\nqzvtwo\nqzvsix\n"})
    commit(clone, {"table.txt": "a changed line\nan ordinary qzvone\nqzvtwo\nqzvsix"})
    first = "SCANNED 1 commits, 1 file versions, 1 refs, 2 already published"
    assert scan(listed, clone, capsys, update(clone, "refs/heads/main")) == (0, [first, "CLEAN"])


@pytest.mark.parametrize(
    ("text", "hit"),
    [
        ("an ordinary qzvone\nqzvtwo\nqzvsix\na real qzvone\n", "4 term 1"),
        ("  an ordinary qzvone\nqzvtwo\nqzvsix\n", "1 term 1"),
        ("an ordinary qzvone\nqzvtwo\nqzvsix and more\n", "2 term 2"),
        ("an ordinary qzvone\nqzvtwo\n\nqzvsix\n", "2 term 2"),
    ],
    ids=["new-line", "indented", "second-line-of-a-term-changed", "term-spread-further"],
)
def test_a_line_the_remote_does_not_hold_is_reported_in_a_file_that_holds_the_term(
    clone: Path, listed: Path, capsys: pytest.CaptureFixture[str], text: str, hit: str
) -> None:
    published(clone, {"table.txt": "an ordinary qzvone\nqzvtwo\nqzvsix\n"})
    head = commit(clone, {"table.txt": text})[:12]
    code, lines = scan(listed, clone, capsys, update(clone, "refs/heads/main"))
    assert (code, lines[1:]) == (1, [f"HIT {head} table.txt:{hit}", "MATCHED"])
    assert lines[0].endswith(f", {2 if hit.startswith('4') else 1} already published")


def test_a_published_line_is_reported_at_another_path(
    clone: Path, listed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    published(clone, {"table.txt": "an ordinary qzvone\n"})
    head = commit(clone, {"other.txt": "an ordinary qzvone\nand more\n"})[:12]
    code, lines = scan(listed, clone, capsys, update(clone, "refs/heads/main"))
    assert (code, lines[1:]) == (1, [f"HIT {head} other.txt:1 term 1", "MATCHED"])


def test_a_moved_file_is_read_again_only_when_the_move_changes_it(
    clone: Path, listed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    published(clone, {"table.txt": "an ordinary qzvone\n"})
    commit(clone, {"table.txt": None, "moved.txt": "an ordinary qzvone\n"})
    first = "SCANNED 1 commits, 1 file versions, 1 refs, 1 already published"
    assert scan(listed, clone, capsys, update(clone, "refs/heads/main")) == (0, [first, "CLEAN"])
    git(clone, "reset", "-q", "--hard", "HEAD~1")
    head = commit(clone, {"table.txt": None, "moved.txt": "an ordinary qzvone\nand more\n"})[:12]
    code, lines = scan(listed, clone, capsys, update(clone, "refs/heads/main"))
    assert (code, lines[1:]) == (1, [f"HIT {head} moved.txt:1 term 1", "MATCHED"])


def test_a_changed_binary_or_link_that_holds_a_term_asks_again(
    clone: Path, listed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def link(target: bytes) -> None:
        name = git(clone, "hash-object", "-w", "--stdin", stdin=target)
        git(clone, "update-index", "--add", "--cacheinfo", f"120000,{name},link")

    (clone / "image.bin").write_bytes(b"\0qzvone\0")
    git(clone, "add", "--", "image.bin")
    link(b"../qzvone")
    git(clone, "commit", "-q", "-m", "a change")
    git(clone, "push", "-q", "origin", "main")
    (clone / "image.bin").write_bytes(b"\0qzvone\0\0")
    git(clone, "add", "--", "image.bin")
    link(b"../../qzvone")
    git(clone, "commit", "-q", "-m", "a change")
    head = git(clone, "rev-parse", "HEAD")[:12]
    code, lines = scan(listed, clone, capsys, update(clone, "refs/heads/main"))
    assert (code, lines[1:]) == (1, [f"HIT {head} image.bin binary term 1", f"HIT {head} link link term 1", "MATCHED"])


def test_the_name_of_a_published_path_is_not_reported_when_its_file_changes(
    clone: Path, listed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    published(clone, {"qzvone/a.txt": "one\n"})
    head = commit(clone, {"qzvone/a.txt": "two\n", "qzvone/b.txt": "three\n"})[:12]
    code, lines = scan(listed, clone, capsys, update(clone, "refs/heads/main"))
    assert (code, lines) == (
        1,
        [
            "SCANNED 1 commits, 2 file versions, 1 refs, 1 already published",
            f"HIT {head} [term 1]/b.txt name term 1",
            "MATCHED",
        ],
    )


def test_a_branch_that_merged_main_is_held_to_what_main_publishes(
    clone: Path, listed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    git(clone, "switch", "-q", "-c", "topic")
    commit(clone, {"topic.txt": "one\n"})
    git(clone, "switch", "-q", "main")
    published(clone, {"table.txt": "an ordinary qzvone\n"})
    git(clone, "switch", "-q", "topic")
    git(clone, "merge", "-q", "-m", "a merge", "main")
    commit(clone, {"table.txt": "an ordinary qzvone\nand more\n"})
    first = "SCANNED 3 commits, 2 file versions, 1 refs, 1 already published"
    assert scan(listed, clone, capsys, update(clone, "refs/heads/topic")) == (0, [first, "CLEAN"])


def test_with_no_tracking_ref_nothing_counts_as_published(
    clone: Path, listed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    head = published(clone, {"table.txt": "an ordinary qzvone\n"})[:12]
    git(clone, "update-ref", "-d", "refs/remotes/origin/main")
    code, lines = scan(listed, clone, capsys, update(clone, "refs/heads/main"))
    assert (code, lines) == (
        1,
        [
            "SCANNED 2 commits, 2 file versions, 1 refs, 0 already published",
            f"HIT {head} table.txt:1 term 1",
            "MATCHED",
        ],
    )


def test_a_remote_whose_last_commit_holds_no_file_publishes_no_line(
    clone: Path, listed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    published(clone, {"f.txt": None})
    head = commit(clone, {"table.txt": "qzvone\n"})[:12]
    code, lines = scan(listed, clone, capsys, update(clone, "refs/heads/main"))
    assert (code, lines[1:]) == (1, [f"HIT {head} table.txt:1 term 1", "MATCHED"])


def test_a_clean_push_never_reads_what_the_remote_holds(
    clone: Path, listed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    published(clone, {"table.txt": "an ordinary qzvone\n"})
    commit(clone, {"a.txt": "one\n"}, "a change")
    client = CountingClient()
    assert scan(listed, clone, capsys, update(clone, "refs/heads/main"), client=client)[0] == 0
    assert "ls-tree" not in [subcommand(call) for call in client.calls]


def documented_hook() -> list[str]:
    """The lines of the pre-push hook docs/releasing.md gives a clone's owner."""
    section = markdown_section(RELEASING.read_text(encoding="utf-8"), "## Before a push")
    assert section is not None
    lines = section.splitlines()
    fence = find_fences(lines)[0]
    assert fence.closer == fence.opener + 2
    # The first line is given in words, since a shell check of the document's fences takes none that opens with it.
    assert "`#!/bin/sh`" in "".join(lines[: fence.opener])
    return ["#!/bin/sh", lines[fence.opener + 1]]


@pytest.fixture
def hooked(clone: Path, listed: Path) -> Path:
    """The clone with the documented hook installed, its own `tools/private_scan.py` running this checkout's scan with
    the list made here, so the hook's words are the document's and no default list is read."""
    tool = clone / "tools" / "private_scan.py"
    tool.parent.mkdir()
    tool.write_text(
        "import runpy\nimport sys\n"
        f"sys.argv = [{str(SCAN)!r}, '--terms', {str(listed)!r}, *sys.argv[1:]]\n"
        f"runpy.run_path({str(SCAN)!r}, run_name='__main__')\n",
        encoding="utf-8",
    )
    (clone / ".git" / "info" / "exclude").write_text("tools/\n", encoding="utf-8")
    shebang, command = documented_hook()
    assert command.startswith("exec python -B ")
    command = command.replace("python", f"'{Path(sys.executable).as_posix()}'", 1)
    hook = clone / ".git" / "hooks" / "pre-push"
    hook.parent.mkdir(exist_ok=True)
    hook.write_bytes(f"{shebang}\n{command}\n".encode())
    hook.chmod(0o755)
    # The suites' git runs no hook unless a repository names its own folder of them.
    with (clone / ".git" / "config").open("a", encoding="utf-8") as config:
        config.write(f'[core]\n\thooksPath = "{hook.parent.as_posix()}"\n')
    return clone


def push(folder: Path, *arguments: str) -> tuple[int, list[str]]:
    """git's exit status and the scan's lines for `git push origin <arguments>`, which shows a hook's output."""
    result = GitClient().run(["push", "-q", "origin", *arguments], directory=folder)
    words = ("SCANNED ", "HIT ", "MATCHED", "CLEAN", "FAILED ", "NOTHING_PUBLISHED")
    shown = [*result.stdout.splitlines(), *result.stderr.splitlines()]
    return result.returncode, [line for line in shown if line.startswith(words)]


def worktree(hub: Path, name: str, start: str = "main") -> Path:
    folder = hub.parent / name
    git(hub, "worktree", "add", "-q", "-b", name, str(folder), start)
    return folder


def test_the_documented_hook_stops_a_push_from_a_linked_worktree(hooked: Path) -> None:
    folder = worktree(hooked, "lane")
    held = commit(folder, {"notes.txt": "qzvone\n"})
    code, lines = push(folder, "lane")
    assert (code != 0, lines) == (
        True,
        [
            "SCANNED 1 commits, 1 file versions, 1 refs, 0 already published",
            f"HIT {held[:12]} notes.txt:1 term 1",
            "MATCHED",
        ],
    )
    assert git(hooked, "ls-remote", "origin", "lane") == ""
    git(folder, "reset", "-q", "--hard", "HEAD~1")
    commit(folder, {"notes.txt": "nothing here\n"})
    assert push(folder, "lane") == (0, ["SCANNED 1 commits, 1 file versions, 1 refs, 0 already published", "CLEAN"])
    assert push(folder, "--delete", "lane") == (0, ["NOTHING_PUBLISHED"])


def test_a_push_leaves_out_what_another_worktree_has_just_pushed(hooked: Path) -> None:
    first = worktree(hooked, "first")
    commit(first, {"first.txt": "one\n"})
    second = worktree(hooked, "second", "first")
    commit(second, {"second.txt": "two\n"})
    assert push(first, "first") == (0, ["SCANNED 1 commits, 1 file versions, 1 refs, 0 already published", "CLEAN"])
    assert push(second, "second") == (0, ["SCANNED 1 commits, 1 file versions, 1 refs, 0 already published", "CLEAN"])


def test_the_hook_s_documentation_says_what_a_hit_asks_of_a_session() -> None:
    section = markdown_section(RELEASING.read_text(encoding="utf-8"), "## Before a push")
    assert section is not None
    for words in ("stops and reports the line", "never looks up the term", "`--no-verify`", "`NOTHING_PUBLISHED`"):
        assert words in section
