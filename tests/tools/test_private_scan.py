"""Regression suite for tools/private_scan.py, the private-name scan of a commit, of a text file, and of a push.

Each scan of a commit runs real git in a throwaway repository, and each scan of a push reads what a clone made here
would send to a bare repository made here, some from the pre-push hook docs/releasing.md gives. Every list is made
here; no real private-term list is read.
"""

from __future__ import annotations

import re
import sys
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import override

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

from git_client import GitClient, GitError, GitResult, subcommand
from markdown_sections import find_fences, markdown_section

from deployer import platform_support
from tools import context_probe, private_scan

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
SCAN = REPOSITORY_ROOT / "tools" / "private_scan.py"
RELEASING = REPOSITORY_ROOT / "docs" / "releasing.md"
# What git names in place of an object that is not there, as for a ref the remote does not have.
ABSENT = "0" * 40
MARK = b"\xef\xbb\xbf"
# Fixture terms only: the tracked files hold the first and the third, and no list here is a real one.
TRACKED = {"f.txt": "alpha beta\ngamma\n", "dir name/g.txt": "nothing here\n-dash term\n"}
ALPHA = "HIT f.txt:1 term 1"
# The empty blob's name, for an entry git is given to print.
EMPTY_BLOB = "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"
# What a refusal says the scan leaves undone, written out rather than read from the module, so its wording is pinned.
UNSCANNED = "nothing is scanned without its terms"
BYTE_ORDER_MARK = (
    "starts with a byte-order mark, which the scan would read as part of its first term; save it without one"
)
LATER_MARK = (
    "holds a byte-order mark on line {line}, which the scan would read as part of that line's term; save it without one"
)
OUTSIDE_ASCII = (
    "holds a term with a character outside ASCII on line {line}, which a text can write as one character or as two;"
    " list the whole ASCII part beside that character instead"
)


class RecordingClient(GitClient):
    """A client that records each git command it runs, with its stdin, and runs it."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[list[str], bytes | None]] = []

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
        self.calls.append((list(arguments), input_bytes))
        return super().run(arguments, directory=directory, timeout=timeout, input_bytes=input_bytes, pattern=pattern)


class ShortClient(RecordingClient):
    """A client that cuts the end off git's answer to the request whose stdin names `cut`."""

    def __init__(self, cut: str) -> None:
        super().__init__()
        self.cut = cut.encode("ascii")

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
        answer = super().run(arguments, directory=directory, timeout=timeout, input_bytes=input_bytes, pattern=pattern)
        if input_bytes is None or self.cut not in input_bytes:
            return answer
        return GitResult(answer.returncode, answer.stdout[:-2], answer.stderr)


class StageClient(GitClient):
    """A client whose git answers each subcommand `answers` names, read past git's own options, with its result, or
    raises its error, and runs any other. An answer's text may name `{f.txt}`, the blob HEAD holds there."""

    def __init__(self, answers: dict[str, GitResult | GitError]) -> None:
        super().__init__()
        self.answers = answers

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
        answer = self.answers.get(subcommand(arguments) or "")
        if isinstance(answer, GitError):
            raise answer
        if answer is not None:
            stdout = answer.stdout
            if "{f.txt}" in stdout:
                blob = GitClient().output(["rev-parse", "HEAD:f.txt"], directory=directory).strip()
                stdout = stdout.replace("{f.txt}", blob)
            return GitResult(answer.returncode, stdout, answer.stderr)
        return super().run(arguments, directory=directory, timeout=timeout, input_bytes=input_bytes, pattern=pattern)


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    folder = tmp_path / "repository"
    folder.mkdir()
    for name, text in TRACKED.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(text.encode("utf-8"))
    GitClient().output(["init", "-q", "."], directory=folder)
    commit_all(folder)
    return folder


def commit_all(repository: Path) -> None:
    """Stage every change in `repository`'s working tree and commit what the index then holds."""
    client = GitClient()
    client.output(["add", "--all", "--", "."], directory=repository)
    commit_index(repository)


def commit_index(repository: Path) -> None:
    """Commit what `repository`'s index holds, as it stands, with no file of the working tree added."""
    GitClient().output(["commit", "-q", "--allow-empty", "-m", "fixture"], directory=repository)


def head(repository: Path) -> str:
    """The commit HEAD names in `repository`, as git prints it."""
    return GitClient().output(["rev-parse", "HEAD"], directory=repository).strip()


def track(repository: Path, mode: str, name: str, path: str) -> None:
    """A committed entry of `mode` at `path` naming the object `name`, made with no file in the working tree, so a
    link or a submodule is tracked on every platform."""
    GitClient().output(["update-index", "--add", "--cacheinfo", f"{mode},{name},{path}"], directory=repository)
    commit_index(repository)


def track_link(repository: Path, path: str, target: bytes) -> None:
    """A committed symbolic link at `path` whose target is `target`: its blob, as git holds a link."""
    name = GitClient().output(["hash-object", "-w", "--stdin"], directory=repository, input_bytes=target).strip()
    track(repository, "120000", name, path)


def write_list(folder: Path, content: bytes) -> Path:
    listed = folder / "terms.txt"
    listed.write_bytes(content)
    return listed


def run(
    listed: Path, repository: Path, capsys: pytest.CaptureFixture[str], client: GitClient | None = None
) -> tuple[int, list[str]]:
    """The scan's exit status and its lines, the first two left out when they are the COMMIT line naming the commit
    HEAD names and a SCANNED line, which `test_a_finished_scan_names_the_commit_and_what_it_read_first` holds; any
    other lines are kept."""
    code = private_scan.main(["--terms", str(listed)], repository, client or GitClient())
    lines = capsys.readouterr().out.splitlines()
    if lines[:1] == [f"COMMIT {head(repository)}"] and lines[1].startswith("SCANNED "):
        return code, lines[2:]
    return code, lines


def test_a_term_a_line_break_splits_is_a_hit_at_the_line_it_starts_on(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Prose wraps, so a term of two words is found across any whitespace, and still only as those whole words.
    (repository / "wrapped.md").write_bytes(b"one\nqzvfirst\r\n  second\nqzvfirst\tsecond\nqzvfirstsecond\n")
    commit_all(repository)
    found = run(write_list(tmp_path, b"qzvfirst second\n"), repository, capsys)
    assert found == (1, ["HIT wrapped.md:2 term 1", "HIT wrapped.md:4 term 1", "MATCHED"])


def test_each_term_a_line_holds_is_a_hit_once_and_named_by_its_line_of_the_list(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / "both.txt").write_text("qzvone qzvtwo qzvone\n", encoding="utf-8")
    commit_all(repository)
    found = run(write_list(tmp_path, b"qzvtwo\n\nqzvone\nqzvone qzvtwo\n"), repository, capsys)
    hits = ["HIT both.txt:1 term 1", "HIT both.txt:1 term 3", "HIT both.txt:1 term 4"]
    assert found == (1, [*hits, "MATCHED"])


def test_a_blob_at_two_paths_is_a_hit_at_each(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / "g.txt").write_bytes((repository / "f.txt").read_bytes())
    commit_all(repository)
    found = run(write_list(tmp_path, b"alpha\n"), repository, capsys)
    assert found == (1, [ALPHA, "HIT g.txt:1 term 1", "MATCHED"])


def test_no_line_prints_a_term(tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # A path holding two overlapping terms, a term that is a word of the mask, and git's own words naming a term.
    (repository / "qzvone qzvtwo qzvsix").mkdir()
    (repository / "qzvone qzvtwo qzvsix" / "TERM.txt").write_text("QZVONE\n", encoding="utf-8")
    commit_all(repository)
    listed = write_list(tmp_path, b"qzvone qzvtwo\nqzvtwo qzvsix\nterm\nqzvone\n")
    code, found = run(listed, repository, capsys)
    assert (code, found) == (
        1,
        [
            "HIT dir name/g.txt:2 term 3",
            "HIT [term 1]/[term 3].txt:1 term 4",
            "HIT [term 1]/[term 3].txt name term 1",
            "HIT [term 1]/[term 3].txt name term 2",
            "HIT [term 1]/[term 3].txt name term 3",
            "HIT [term 1]/[term 3].txt name term 4",
            "MATCHED",
        ],
    )


@pytest.mark.parametrize(
    ("answers", "reason"),
    [
        (
            {"rev-parse": GitResult(128, "", "fatal: cannot read qzvone\n")},
            "git rev-parse failed: fatal: cannot read [term 2]",
        ),
        (
            {"ls-tree": GitResult(128, "", "fatal: cannot read qzvone\n")},
            "git ls-tree failed: fatal: cannot read [term 2]",
        ),
        (
            {"ls-tree": GitResult(0, "100644 blob\tdocs/qzvone.txt\0", "")},
            "git ls-tree printed an entry this cannot read: 100644 blob docs/[term 2].txt",
        ),
        (
            {"cat-file": GitError("git did not answer for qzvone", kind="timeout")},
            "git cat-file failed: git did not answer for [term 2]",
        ),
        (
            {"cat-file": GitResult(0, "", "")},
            "git cat-file printed no blob for docs/[term 2].txt that this can read",
        ),
    ],
    ids=["rev-parse", "ls-tree", "unread-entry", "cat-file", "unread-blob"],
)
def test_no_refusal_of_a_commit_prints_a_term(
    tmp_path: Path,
    repository: Path,
    capsys: pytest.CaptureFixture[str],
    answers: dict[str, GitResult | GitError],
    reason: str,
) -> None:
    # The one file left is the one the scan names when git gives none of the blobs it asks for.
    GitClient().output(["rm", "-q", "-r", "--", "."], directory=repository)
    (repository / "docs").mkdir()
    (repository / "docs" / "qzvone.txt").write_text("nothing here\n", encoding="utf-8")
    commit_all(repository)
    found = run(write_list(tmp_path, b"alpha\nqzvone\n"), repository, capsys, StageClient(answers))
    assert found == (1, [f"FAILED not scanned: {reason}"])


def test_no_hit_in_a_binary_file_prints_the_term_its_path_holds(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / "qzvone.bin").write_bytes(b"\0qzvone\0")
    commit_all(repository)
    found = run(write_list(tmp_path, b"qzvone\n"), repository, capsys)
    assert found == (1, ["HIT [term 1].bin binary term 1", "HIT [term 1].bin name term 1", "MATCHED"])


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("a\x01qzvone\x01qzvtwo", "a [term 2]"),
        ("\u202eqzvone qzvtwo", "\\u202e[term 2]"),
        ("[term 2] qzvone\nqzvtwo", "[term 2] [term 2]"),
        ("TERM qzvone", "TERM qzvone"),
    ],
    ids=["control-character", "invisible-character", "a-mask-of-its-own", "no-term"],
)
def test_a_text_is_shown_without_a_term_its_one_line_would_hold(tmp_path: Path, text: str, shown: str) -> None:
    matcher = private_scan.read_matcher(write_list(tmp_path, b"\nqzvone qzvtwo\n"))
    assert matcher.shown(text) == shown


def scan_files(listed: Path, capsys: pytest.CaptureFixture[str], *files: Path) -> tuple[int, list[str]]:
    """The exit status and lines of a scan of `files`, whose client fails the test if git starts."""
    client = RecordingClient()
    given = [argument for file in files for argument in ("--file", str(file))]
    code = private_scan.main(["--terms", str(listed), *given], REPOSITORY_ROOT, client)
    assert client.calls == []
    return code, capsys.readouterr().out.splitlines()


def test_a_file_anywhere_is_scanned_and_no_other(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    body, title = tmp_path / "body.md", tmp_path / "title.txt"
    body.write_bytes("\ufeffQzvone here\nand a wrapped qzvtwo\nqzvsix.\n".encode())
    title.write_text("fix: a title\n", encoding="utf-8")
    listed = write_list(tmp_path, b"qzvone\nqzvtwo qzvsix\n")
    hits = [f"HIT {body}:1 term 1", f"HIT {body}:2 term 2"]
    assert scan_files(listed, capsys, title, body) == (1, ["SCANNED 2 files", *hits, "MATCHED"])
    assert scan_files(listed, capsys, title) == (0, ["SCANNED 1 files", "CLEAN"])


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (None, "there is no file at {file}"),
        (b"", "{file} holds no text to scan"),
        (b" \r\n\t\n", "{file} holds no text to scan"),
        (MARK, "{file} holds no text to scan"),
        (b"caf\xe9 qzvone\n", "{file} cannot be read: UnicodeDecodeError"),
        ("qzvone\n".encode("utf-16-le"), "{file} holds a NUL, as a text saved as UTF-16 does; save it as UTF-8"),
        ("qzvone\n".encode("utf-16"), "{file} cannot be read: UnicodeDecodeError"),
    ],
    ids=["missing", "empty", "blank", "mark-alone", "not-utf8", "utf-16-without-mark", "utf-16"],
)
def test_a_file_the_scan_would_not_read_whole_is_no_answer_for_any(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], content: bytes | None, reason: str
) -> None:
    held, refused = tmp_path / "held.md", tmp_path / "refused.md"
    held.write_text("qzvone\n", encoding="utf-8")
    if content is not None:
        refused.write_bytes(content)
    found = scan_files(write_list(tmp_path, b"qzvone\n"), capsys, held, refused)
    assert found == (1, [f"FAILED not scanned: {reason.format(file=refused)}"])


@pytest.mark.parametrize(
    ("content", "line"),
    [
        (b"one\nqzvone\n", "HIT {file}:2 term 1"),
        (None, "FAILED not scanned: there is no file at {file}"),
        (b"", "FAILED not scanned: {file} holds no text to scan"),
        (b"\xff", "FAILED not scanned: {file} cannot be read: UnicodeDecodeError"),
        (b"a\0b", "FAILED not scanned: {file} holds a NUL, as a text saved as UTF-16 does; save it as UTF-8"),
    ],
    ids=["hit", "missing", "empty", "not-utf8", "nul"],
)
def test_no_line_of_a_file_scan_prints_the_term_the_files_path_holds(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], content: bytes | None, line: str
) -> None:
    named = tmp_path / "Qzvone body.md"
    if content is not None:
        named.write_bytes(content)
    code, found = scan_files(write_list(tmp_path, b"qzvone\n"), capsys, named)
    assert code == 1
    assert line.format(file=tmp_path / "[term 1] body.md") in found
    assert "qzvone" not in "\n".join(found).lower()


def test_a_folder_whose_path_holds_a_term_is_refused_without_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "qzvone"
    folder.mkdir()
    found = scan_files(write_list(tmp_path, b"qzvone\n"), capsys, folder)
    assert found == (1, [f"FAILED not scanned: {tmp_path / '[term 1]'} is not a file"])


def test_a_folder_in_the_files_place_is_no_answer(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    found = scan_files(write_list(tmp_path, b"qzvone\n"), capsys, tmp_path)
    assert found == (1, [f"FAILED not scanned: {tmp_path} is not a file"])


@pytest.mark.parametrize("content", [None, b"", MARK + b"qzvone\n", b"caf\xc3\xa9\n"])
def test_a_file_scan_refuses_each_list_the_commit_scan_refuses(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str], content: bytes | None
) -> None:
    body, listed = tmp_path / "body.md", tmp_path / "terms.txt"
    body.write_text("qzvone\n", encoding="utf-8")
    if content is not None:
        listed.write_bytes(content)
    found = scan_files(listed, capsys, body)
    assert found == run(listed, repository, capsys)
    assert found[1][0].startswith("FAILED not scanned: ")


# Each document that asks for a text to be scanned before it is posted, with a phrase of the paragraph that asks.
FILE_SCANS = {
    "docs/context-probe.md": "Before the issue is filed",
    "docs/implementing-changes.md": "never posted on the pull request by the shepherd",
    "docs/parallel-sessions.md": "It posts nothing on the",
    "docs/releasing.md": "Then, from a worktree on `origin/main`, run `python tools/release_notes.py",
}


@pytest.mark.parametrize(("document", "phrase"), FILE_SCANS.items())
def test_each_document_that_asks_for_a_text_scan_names_its_command(document: str, phrase: str) -> None:
    text = (REPOSITORY_ROOT / document).read_text(encoding="utf-8")
    found = [" ".join(paragraph.split()) for paragraph in text.split("\n\n") if phrase in paragraph]
    assert len(found) == 1
    assert "`python -B tools/private_scan.py --terms '<list>' --file '<file>'`" in found[0]
    arguments = private_scan.parser().parse_args(["--terms", "<list>", "--file", "<file>"])
    assert arguments.file == [Path("<file>")]


@pytest.mark.parametrize(
    "content",
    [b"alpha\n", b"alpha\r\n", b"alpha\r", b"\nalpha\n\n", b"alpha", b"alpha \n", b"  alpha\n", b"\talpha\t\r\n"],
    ids=["lf", "crlf", "cr", "blank-lines", "no-newline", "trailing-space", "leading-spaces", "tabs"],
)
def test_a_list_read_whole_finds_its_term(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str], content: bytes
) -> None:
    number = 2 if content.startswith(b"\n") else 1
    assert run(write_list(tmp_path, content), repository, capsys) == (1, [f"HIT f.txt:1 term {number}", "MATCHED"])


def test_a_cr_only_list_reads_each_term(tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, found = run(write_list(tmp_path, b"alpha\rgamma\r"), repository, capsys)
    assert (code, found) == (1, [ALPHA, "HIT f.txt:2 term 2", "MATCHED"])


def test_a_term_is_matched_as_a_whole_word_ignoring_case_in_every_tracked_file(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, found = run(write_list(tmp_path, b"ALPH\nALPHA\n-dash\n"), repository, capsys)
    assert (code, sorted(found)) == (1, sorted(["HIT f.txt:1 term 2", "HIT dir name/g.txt:2 term 3", "MATCHED"]))


def test_a_term_in_a_tracked_binary_file_is_a_hit(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / "image.bin").write_bytes(b"\x00\x01private-word\x00")
    commit_all(repository)
    assert run(write_list(tmp_path, b"private-word\n"), repository, capsys) == (
        1,
        ["HIT image.bin binary term 1", "MATCHED"],
    )


def test_a_term_after_bytes_that_are_not_utf8_is_a_hit_at_its_own_line(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The file after it is read from where this one's bytes end, so a wrong length would misread both.
    (repository / "latin.txt").write_bytes(b"caf\xe9 \xff\xfe\ncaf\xc3\xa9\na qzvone here\n")
    (repository / "next.txt").write_text("one\nqzvone\n", encoding="utf-8")
    commit_all(repository)
    found = run(write_list(tmp_path, b"qzvone\n"), repository, capsys)
    assert found == (1, ["HIT latin.txt:3 term 1", "HIT next.txt:2 term 1", "MATCHED"])


@pytest.mark.parametrize(
    ("before", "hit"), [(7999, "binary term 1"), (8000, ":2 term 1")], ids=["just-inside", "just-past"]
)
def test_a_nul_makes_a_file_binary_only_within_the_probe(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str], before: int, hit: str
) -> None:
    (repository / "data").write_bytes(b"\n" + b"x" * (before - 1) + b"\0 qzvone\n")
    commit_all(repository)
    code, found = run(write_list(tmp_path, b"qzvone\n"), repository, capsys)
    assert (code, found) == (1, [f"HIT data{'' if hit.startswith(':') else ' '}{hit}", "MATCHED"])


def test_an_untracked_file_is_not_scanned(tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repository / "untracked.txt").write_text("delta\n", encoding="utf-8")
    assert run(write_list(tmp_path, b"delta\n"), repository, capsys) == (0, ["CLEAN"])


def test_no_term_reaches_git(tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    track_link(repository, "link", b"elsewhere")
    client = RecordingClient()
    assert run(write_list(tmp_path, b" alpha \r\nzeta\n"), repository, capsys, client)[0] == 1
    commit = head(repository)
    names = GitClient().output(["ls-tree", "-r", "--object-only", "HEAD"], directory=repository).split()
    assert client.calls == [
        (["rev-parse", "--verify", "--quiet", "--end-of-options", "HEAD^{commit}"], None),
        (["--no-replace-objects", "ls-tree", "-r", "-z", "--full-tree", commit], None),
        (
            ["--no-replace-objects", "cat-file", "--batch"],
            "".join(f"{name}\n" for name in names).encode("ascii"),
        ),
    ]


def test_a_term_in_a_tracked_folders_name_is_a_hit(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / "notes" / "qzvfixture").mkdir(parents=True)
    (repository / "notes" / "qzvfixture" / "readme.txt").write_text("nothing here\n", encoding="utf-8")
    commit_all(repository)
    found = run(write_list(tmp_path, b"qzvfixture\n"), repository, capsys)
    assert found == (1, ["HIT notes/[term 1]/readme.txt name term 1", "MATCHED"])


def test_a_term_in_a_tracked_files_name_is_a_hit_beside_its_contents(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / "QZVFIXTURE-notes.txt").write_text("a qzvfixture here\n", encoding="utf-8")
    commit_all(repository)
    found = run(write_list(tmp_path, b"qzvfixture\n"), repository, capsys)
    assert found == (
        1,
        ["HIT [term 1]-notes.txt:1 term 1", "HIT [term 1]-notes.txt name term 1", "MATCHED"],
    )


def test_a_term_in_a_tracked_links_target_is_a_hit(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    track_link(repository, "link", b"qzvfixture-target")
    track_link(repository, "other", b"f.txt")
    found = run(write_list(tmp_path, b"qzvfixture\n"), repository, capsys)
    assert found == (1, ["HIT link link term 1", "MATCHED"])


def test_a_link_named_for_a_term_is_a_name_hit_and_its_target_one_of_its_own(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    track_link(repository, "qzvfixture", b"../qzvfixture\nnext")
    found = run(write_list(tmp_path, b"qzvfixture\n"), repository, capsys)
    assert found == (1, ["HIT [term 1] name term 1", "HIT [term 1] link term 1", "MATCHED"])


@pytest.mark.parametrize(
    "target",
    [b"first line\nthen qzvfixture", b"before\x00qzvfixture\x00after", b"\n\nqzvfixture\n"],
    ids=["later-line", "nul", "blank-lines-first"],
)
def test_a_link_target_is_read_whole(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str], target: bytes
) -> None:
    track_link(repository, "link", target)
    assert run(write_list(tmp_path, b"qzvfixture\n"), repository, capsys) == (1, ["HIT link link term 1", "MATCHED"])


def test_the_scan_reads_the_commit_not_the_index_or_the_working_tree(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A link and a line staged but not committed are not read; a committed line edited away in the working tree is.
    (repository / "f.txt").write_text("nothing here\n", encoding="utf-8")
    name = GitClient().output(["hash-object", "-w", "--stdin"], directory=repository, input_bytes=b"qzvfixture")
    GitClient().output(["update-index", "--add", "--cacheinfo", f"120000,{name.strip()},link"], directory=repository)
    (repository / "staged.txt").write_text("qzvfixture\n", encoding="utf-8")
    GitClient().output(["add", "--", "staged.txt"], directory=repository)
    assert run(write_list(tmp_path, b"qzvfixture\nalpha\n"), repository, capsys) == (
        1,
        ["HIT f.txt:1 term 2", "MATCHED"],
    )


def test_a_finished_scan_names_the_commit_and_what_it_read_first(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    track_link(repository, "link", b"elsewhere")
    track(repository, "160000", "1" * 40, "vendor")
    first = [f"COMMIT {head(repository)}", "SCANNED 2 files, 4 paths, 1 link targets"]
    assert private_scan.main(["--terms", str(write_list(tmp_path, b"zeta\n"))], repository, GitClient()) == 0
    assert capsys.readouterr().out.splitlines() == [*first, "CLEAN"]
    assert private_scan.main(["--terms", str(write_list(tmp_path, b"alpha\n"))], repository, GitClient()) == 1
    assert capsys.readouterr().out.splitlines() == [*first, ALPHA, "MATCHED"]


def test_a_skip_worktree_file_is_read_as_committed(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    GitClient().output(["update-index", "--skip-worktree", "--", "f.txt"], directory=repository)
    (repository / "f.txt").write_text("nothing here\n", encoding="utf-8")
    assert run(write_list(tmp_path, b"alpha\n"), repository, capsys) == (1, [ALPHA, "MATCHED"])


def test_a_tracked_file_deleted_from_the_working_tree_is_read_as_committed(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / "f.txt").unlink()
    assert run(write_list(tmp_path, b"alpha\n"), repository, capsys) == (1, [ALPHA, "MATCHED"])


def test_a_repository_whose_index_is_gone_is_read_as_committed(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    track_link(repository, "link", b"qzvfixture")
    (repository / ".git" / "index").unlink()
    found = run(write_list(tmp_path, b"alpha\nqzvfixture\n"), repository, capsys)
    assert found == (1, [ALPHA, "HIT link link term 2", "MATCHED"])


def test_a_sparse_checkout_with_a_sparse_index_is_read_as_committed(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The cone holds only kept/, so the sparse index folds the folder outside it, with its file, its own name, and its
    # link, into one tree entry, and the working tree holds none of them.
    (repository / "kept").mkdir()
    (repository / "kept" / "k.txt").write_text("nothing here\n", encoding="utf-8")
    (repository / "away" / "qzvname").mkdir(parents=True)
    (repository / "away" / "qzvname" / "a.txt").write_text("a qzvfixture here\n", encoding="utf-8")
    commit_all(repository)
    track_link(repository, "away/link", b"qzvtarget")
    client = GitClient()
    client.output(["sparse-checkout", "init", "--cone", "--sparse-index"], directory=repository)
    client.output(["sparse-checkout", "set", "kept"], directory=repository)
    assert not (repository / "away").exists()
    assert "away/" in client.output(["ls-files", "--sparse"], directory=repository).splitlines()
    found = run(write_list(tmp_path, b"qzvfixture\nqzvname\nqzvtarget\n"), repository, capsys)
    assert found == (
        1,
        [
            "HIT away/[term 2]/a.txt:1 term 1",
            "HIT away/[term 2]/a.txt name term 2",
            "HIT away/link link term 3",
            "MATCHED",
        ],
    )


def test_a_term_in_a_tracked_submodules_path_is_a_hit(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    track(repository, "160000", "1" * 40, "vendor/qzvfixture")
    found = run(write_list(tmp_path, b"qzvfixture\n"), repository, capsys)
    assert found == (1, ["HIT vendor/[term 1] name term 1", "MATCHED"])


def test_a_path_holding_a_newline_is_read_whole_and_printed_on_one_line(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # git for Windows refuses to stage such a path, so its tree entry is given as git lists it elsewhere.
    answers: dict[str, GitResult | GitError] = {
        "ls-tree": GitResult(0, f"160000 commit {'1' * 40}\tfirst\nqzvfixture\0", "")
    }
    found = run(write_list(tmp_path, b"qzvfixture\n"), repository, capsys, StageClient(answers))
    assert found == (1, ["HIT first [term 1] name term 1", "MATCHED"])


def test_a_name_is_matched_as_a_whole_word(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for path in ("qzvfixturex/a.txt", "xqzvfixture.txt", "qzvfixture_b.txt", "1qzvfixture.txt", "qzvfixture9.txt"):
        (repository / path).parent.mkdir(parents=True, exist_ok=True)
        (repository / path).write_text("nothing here\n", encoding="utf-8")
    commit_all(repository)
    assert run(write_list(tmp_path, b"qzvfixture\n"), repository, capsys) == (0, ["CLEAN"])


def test_an_untracked_name_is_not_scanned(tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repository / "qzvfixture.txt").write_text("nothing here\n", encoding="utf-8")
    assert run(write_list(tmp_path, b"qzvfixture\n"), repository, capsys) == (0, ["CLEAN"])


# Each spelling of a term, with each text around it, which the scan must read exactly as git grep -i -w -F reads it on
# one line, the match a person checking a hit by hand runs.
# U+017F, U+212A, U+0131, and U+0130 fold to an ASCII letter, which git reads as no word's character all the same.
SURROUNDS = [
    "",
    " ",
    "a",
    "Z",
    "0",
    "_",
    "-",
    "/",
    ".",
    "\u00e9",
    "\u00c9",
    "\t",
    "\u017f",
    "\u212a",
    "\u0131",
    "\u0130",
]
SPELLINGS = ["qzvterm", "QZVTERM", "QzvTerm", "-dash", "-DASH", "a.b", "A.B", "a+b", "axb", "\u00e9t\u00e9"]
MATCHED_TERMS = ["qzvterm", "-dash", "a.b", "a+b", "\u00e9t\u00e9"]


def test_the_match_reads_a_word_as_git_grep_does(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = [f"{before}{word}{after}" for word in SPELLINGS for before in SURROUNDS for after in SURROUNDS]
    (repository / "corpus.txt").write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    commit_all(repository)
    patterns = "".join(f"{term}\n" for term in MATCHED_TERMS).encode("utf-8")
    grep = ["grep", "--no-color", "--no-column", "-z", "-n", "-i", "-w", "-F", "-f", "-", "HEAD", "--", "corpus.txt"]
    output = GitClient().quiet_output(grep, directory=repository, input_bytes=patterns)
    by_git = {int(record.split("\0")[1]) for record in (output or "").split("\n") if record}
    pattern = context_probe.term_pattern(MATCHED_TERMS)
    by_name = {number for number, line in enumerate(lines, start=1) if pattern.search(line)}
    assert by_git
    assert by_name == by_git


@pytest.mark.parametrize(
    ("answers", "line"),
    [
        (
            {"ls-tree": GitResult(128, "", "fatal: not a tree object\n")},
            "FAILED not scanned: git ls-tree failed: fatal: not a tree object",
        ),
        (
            {"ls-tree": GitError("git did not finish within 30 seconds", kind="timeout")},
            "FAILED not scanned: git ls-tree failed: git did not finish within 30 seconds",
        ),
        (
            {"ls-tree": GitResult(0, f"100644 {EMPTY_BLOB}\tf.txt\0", "")},
            f"FAILED not scanned: git ls-tree printed an entry this cannot read: 100644 {EMPTY_BLOB} f.txt",
        ),
        (
            {"ls-tree": GitResult(0, f"100644 blob {EMPTY_BLOB.upper()}\tf.txt\0", "")},
            "FAILED not scanned: git ls-tree printed an entry this cannot read: "
            f"100644 blob {EMPTY_BLOB.upper()} f.txt",
        ),
        (
            {"ls-tree": GitResult(0, f"100644 blob {EMPTY_BLOB}\t\0", "")},
            f"FAILED not scanned: git ls-tree printed an entry this cannot read: 100644 blob {EMPTY_BLOB}",
        ),
        (
            {"ls-tree": GitResult(0, f"040000 tree {EMPTY_BLOB}\tdir\0", "")},
            f"FAILED not scanned: git ls-tree printed an entry this cannot read: 040000 tree {EMPTY_BLOB} dir",
        ),
        (
            {"ls-tree": GitResult(0, f"100644 tag {EMPTY_BLOB}\tf.txt\0", "")},
            f"FAILED not scanned: git ls-tree printed an entry this cannot read: 100644 tag {EMPTY_BLOB} f.txt",
        ),
        (
            {"ls-tree": GitResult(0, "f.txt\0", "")},
            "FAILED not scanned: git ls-tree printed an entry this cannot read: f.txt",
        ),
        (
            {"ls-tree": GitResult(0, "x" * 300 + "\0", "")},
            "FAILED not scanned: git ls-tree printed an entry this cannot read: " + "x" * 200,
        ),
        (
            {"cat-file": GitResult(128, "", "fatal: Not a valid object name\n")},
            "FAILED not scanned: git cat-file failed: fatal: Not a valid object name",
        ),
        (
            {"cat-file": GitError("git did not finish within 30 seconds", kind="timeout")},
            "FAILED not scanned: git cat-file failed: git did not finish within 30 seconds",
        ),
        (
            {"cat-file": GitResult(0, "", "")},
            "FAILED not scanned: git cat-file printed no blob for f.txt that this can read",
        ),
        (
            {"cat-file": GitResult(0, f"{'2' * 40} missing\n", "")},
            "FAILED not scanned: git cat-file printed no blob for f.txt that this can read",
        ),
        (
            {"cat-file": GitResult(0, f"{'2' * 40} blob 1\nx\n", "")},
            "FAILED not scanned: git cat-file printed no blob for f.txt that this can read",
        ),
        (
            {"cat-file": GitResult(0, "{f.txt} blob 99\nalpha\n", "")},
            "FAILED not scanned: git cat-file printed no blob for f.txt that this can read",
        ),
        (
            {"cat-file": GitResult(0, "{f.txt} blob 2\nalpha\n", "")},
            "FAILED not scanned: git cat-file printed no blob for f.txt that this can read",
        ),
        (
            {"cat-file": GitResult(0, "{f.txt} blob 5\nalpha\nmore", "")},
            "FAILED not scanned: git cat-file printed more than it was asked for",
        ),
    ],
    ids=[
        "ls-tree-exit-128",
        "ls-tree-timeout",
        "entry-without-type",
        "entry-upper-case-name",
        "entry-without-path",
        "entry-tree-type",
        "entry-unknown-type",
        "entry-path-alone",
        "entry-long-record-cut",
        "cat-file-exit-128",
        "cat-file-timeout",
        "blob-unanswered",
        "blob-missing",
        "blob-of-another-name",
        "blob-cut-short",
        "blob-longer-than-its-size",
        "answers-after-the-last",
    ],
)
def test_an_entry_scan_that_cannot_finish_is_no_answer(
    tmp_path: Path,
    repository: Path,
    capsys: pytest.CaptureFixture[str],
    answers: dict[str, GitResult | GitError],
    line: str,
) -> None:
    # One file, so a stubbed answer to its blob is the whole answer.
    GitClient().output(["rm", "-q", "--", "dir name/g.txt"], directory=repository)
    commit_index(repository)
    assert run(write_list(tmp_path, b"alpha\n"), repository, capsys, StageClient(answers)) == (1, [line])


def test_an_entry_of_a_sha256_repository_is_read(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    answers: dict[str, GitResult | GitError] = {
        "ls-tree": GitResult(0, f"120000 blob {'a' * 64}\tqzvfixture\0", ""),
        "cat-file": GitResult(0, f"{'a' * 64} blob 10\nqzvfixture\n", ""),
    }
    found = run(write_list(tmp_path, b"qzvfixture\n"), repository, capsys, StageClient(answers))
    assert found == (1, ["HIT [term 1] name term 1", "HIT [term 1] link term 1", "MATCHED"])


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (MARK + b"alpha\n", BYTE_ORDER_MARK),
        (MARK, BYTE_ORDER_MARK),
        (MARK + b"\r\n", BYTE_ORDER_MARK),
        (b"nothing\n" + MARK + b"zeta\n", LATER_MARK.format(line=2)),
        (b"nothing\r\nze" + MARK + b"ta\r\n", LATER_MARK.format(line=2)),
        (b"alpha\rbeta\r" + MARK, LATER_MARK.format(line=3)),
        (b"", f"holds no term; {UNSCANNED}"),
        (b"\n\n", f"holds no term; {UNSCANNED}"),
        (b" \t\n", f"holds no term; {UNSCANNED}"),
        (b"\r\r", f"holds no term; {UNSCANNED}"),
        (b"\xff\xfe", "cannot be read: UnicodeDecodeError"),
    ],
    ids=[
        "mark-term",
        "mark",
        "mark-crlf",
        "later-mark",
        "mid-term-mark",
        "last-mark",
        "empty",
        "blank",
        "whitespace",
        "cr-only",
        "not-utf8",
    ],
)
def test_a_list_the_scan_would_not_read_whole_is_refused_before_git_starts(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str], content: bytes, reason: str
) -> None:
    listed = write_list(tmp_path, content)
    client = RecordingClient()
    assert run(listed, repository, capsys, client) == (
        1,
        [f"FAILED not scanned: the private-term list at {listed} {reason}"],
    )
    assert client.calls == []


@pytest.mark.parametrize(
    ("content", "line"),
    [
        (b"caf\xc3\xa9\n", 1),
        (b"alpha\n\n \ncaf\xc3\xa9 corp\ngamma\n", 4),
        (b"alpha\r\n\xc3\x89QZV\r\n", 2),
        (b"alpha\rgamma\r\xe2\x84\xaa", 3),
    ],
    ids=["only-term", "after-blank-lines", "crlf", "cr-only-last"],
)
def test_a_term_outside_ascii_is_refused_by_its_line_before_git_starts(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str], content: bytes, line: int
) -> None:
    listed = write_list(tmp_path, content)
    client = RecordingClient()
    refusal = f"FAILED not scanned: the private-term list at {listed} {OUTSIDE_ASCII.format(line=line)}"
    assert run(listed, repository, capsys, client) == (1, [refusal])
    assert client.calls == []


def test_whitespace_outside_ascii_around_a_term_is_no_part_of_it(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    listed = write_list(tmp_path, "\u00a0alpha\u3000\n".encode())
    assert run(listed, repository, capsys) == (1, [ALPHA, "MATCHED"])


@pytest.mark.parametrize("locale", ["C", "C.UTF-8", "en_US.UTF-8"])
def test_the_ascii_part_the_refusal_asks_for_finds_the_name_in_either_case_under_every_locale(
    tmp_path: Path,
    repository: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    locale: str,
) -> None:
    monkeypatch.setenv("LC_ALL", locale)
    (repository / "names.txt").write_text("Caf\u00e9 one\nCAF\u00c9 two\ncafe three\n", encoding="utf-8")
    commit_all(repository)
    code, found = run(write_list(tmp_path, b"caf\n"), repository, capsys)
    assert code == 1
    assert [line.split(" ")[1] for line in found[:-1]] == ["names.txt:1", "names.txt:2"]


def test_a_missing_list_is_refused_before_git_starts(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    listed = tmp_path / "missing.txt"
    client = RecordingClient()
    assert run(listed, repository, capsys, client) == (
        1,
        [f"FAILED not scanned: no private-term list at {listed}; {UNSCANNED}"],
    )
    assert client.calls == []


def test_a_folder_in_the_lists_place_is_refused_before_git_starts(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    listed = tmp_path / "folder"
    listed.mkdir()
    client = RecordingClient()
    assert run(listed, repository, capsys, client) == (
        1,
        [f"FAILED not scanned: the private-term list at {listed} is not a file"],
    )
    assert client.calls == []


def test_a_list_that_cannot_be_read_names_its_path_and_the_class_alone(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    listed = write_list(tmp_path, b"alpha\n")

    def failing(self: Path, *_arguments: object, **_options: object) -> str:
        raise PermissionError(13, "Permission denied", "/qzvprivate/qzvlock")

    monkeypatch.setattr(Path, "read_text", failing)
    code, found = run(listed, repository, capsys)
    assert (code, found) == (
        1,
        [f"FAILED not scanned: the private-term list at {listed} cannot be read: PermissionError"],
    )


def test_the_default_list_is_the_probes(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(context_probe, "DEFAULT_TERMS", write_list(tmp_path, b"gamma\n"))
    assert private_scan.main([], repository, GitClient()) == 1
    assert capsys.readouterr().out.splitlines()[2:] == ["HIT f.txt:2 term 1", "MATCHED"]


def test_each_refusal_is_the_probes_for_the_same_list_but_what_it_leaves_unscanned(tmp_path: Path) -> None:
    for content in (MARK + b"alpha\n", b"nothing\n" + MARK + b"zeta\n", b" \n"):
        listed = write_list(tmp_path, content)
        refusals = []
        for unscanned in (context_probe.PROFILE_UNSCANNED, UNSCANNED):
            with pytest.raises(context_probe.ProbeError) as raised:
                context_probe.read_terms(listed, unscanned)
            refusals.append(str(raised.value).removesuffix(unscanned))
        assert refusals[0] == refusals[1]


def test_a_head_that_names_no_commit_is_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    unborn = tmp_path / "unborn"
    unborn.mkdir()
    (unborn / "f.txt").write_text("alpha\n", encoding="utf-8")
    GitClient().output(["init", "-q", "."], directory=unborn)
    GitClient().output(["add", "--", "f.txt"], directory=unborn)
    code = private_scan.main(["--terms", str(write_list(tmp_path, b"alpha\n"))], unborn, GitClient())
    assert (code, capsys.readouterr().out.splitlines()) == (1, ["FAILED not scanned: HEAD names no commit to scan"])


@pytest.mark.parametrize(
    ("answer", "line"),
    [
        (
            GitResult(128, "", "fatal: bad object HEAD\n"),
            "FAILED not scanned: git rev-parse failed: fatal: bad object HEAD",
        ),
        (
            GitError("git did not finish within 30 seconds", kind="timeout"),
            "FAILED not scanned: git rev-parse failed: git did not finish within 30 seconds",
        ),
        (
            GitResult(0, "HEAD\n", ""),
            "FAILED not scanned: git rev-parse failed: git rev-parse --verify answered 'HEAD' for HEAD^{commit}, not"
            " one object name",
        ),
    ],
    ids=["exit-128", "timeout", "not-an-object-name"],
)
def test_a_head_git_cannot_resolve_is_no_answer(
    tmp_path: Path,
    repository: Path,
    capsys: pytest.CaptureFixture[str],
    answer: GitResult | GitError,
    line: str,
) -> None:
    client = StageClient({"rev-parse": answer})
    assert run(write_list(tmp_path, b"alpha\n"), repository, capsys, client) == (1, [line])


def test_a_commit_that_holds_no_file_is_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    GitClient().output(["init", "-q", "."], directory=empty)
    commit_index(empty)
    code = private_scan.main(["--terms", str(write_list(tmp_path, b"alpha\n"))], empty, GitClient())
    found = capsys.readouterr().out.splitlines()
    assert (code, found) == (1, [f"FAILED not scanned: the commit {head(empty)} holds no file to scan"])


def test_a_replace_ref_never_stands_in_for_an_object_the_commit_holds(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Replace the committed file's blob, the committed link's blob, and the commit's tree with objects that hold
    # nothing: the scan still reads what the commit holds, its link's target included.
    track_link(repository, "link", b"alpha-target")
    client = GitClient()
    other = client.output(["hash-object", "-w", "--stdin"], directory=repository, input_bytes=b"nothing\n").strip()
    for path in ("f.txt", "link"):
        blob = client.output(["rev-parse", f"HEAD:{path}"], directory=repository).strip()
        client.output(["replace", blob, other], directory=repository)
    tree = client.output(["rev-parse", "HEAD^{tree}"], directory=repository).strip()
    empty_tree = client.output(["mktree"], directory=repository, input_bytes=b"").strip()
    client.output(["replace", "-f", tree, empty_tree], directory=repository)
    found = run(write_list(tmp_path, b"alpha\n"), repository, capsys)
    assert found == (1, [ALPHA, "HIT link link term 1", "MATCHED"])


def test_the_scan_reads_the_checkout_it_lies_in_unless_told_otherwise() -> None:
    assert private_scan.REPOSITORY == REPOSITORY_ROOT


def test_a_usage_error_exits_2(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as raised:
        private_scan.main(["--unknown"])
    assert raised.value.code == 2


def test_the_entry_point_scans_its_own_checkout(tmp_path: Path) -> None:
    # A term made here, so no tracked file holds it: this test's source names only its prefix.
    term = f"qzv{uuid.uuid4().hex}"
    listed = write_list(tmp_path, f"{term}\n".encode())
    result = platform_support.run_tool(
        [sys.executable, "-B", str(REPOSITORY_ROOT / "tools" / "private_scan.py"), "--terms", str(listed)],
        timeout=120,
    )
    commit, scanned, verdict = result.output.splitlines()
    assert (result.returncode, commit, verdict) == (0, f"COMMIT {head(REPOSITORY_ROOT)}", "CLEAN")
    assert re.fullmatch(r"SCANNED [1-9]\d* files, [1-9]\d* paths, \d+ link targets", scanned)


def test_the_release_procedure_runs_the_scan_as_one_command_line() -> None:
    text = RELEASING.read_text(encoding="utf-8")
    before_tagging = markdown_section(text, "## Before tagging")
    assert before_tagging is not None
    step = before_tagging[before_tagging.index("**Private-name scan.**") :].split("\n4. ", 1)[0]
    lines = step.splitlines()
    fence = find_fences(lines)[0]
    assert fence.closer is not None
    assert [line.strip() for line in lines[fence.opener + 1 : fence.closer]] == [
        "python -B tools/private_scan.py --terms '<list>'"
    ]
    for word in ("`COMMIT`", "`SCANNED`", "`CLEAN`", "`HIT`", "`MATCHED`", "`FAILED not scanned:`", "context_probe.py"):
        assert word in step


def test_the_tag_is_cut_at_the_commit_the_scan_read_again() -> None:
    text = RELEASING.read_text(encoding="utf-8")
    tagging = markdown_section(text, "## Tagging")
    assert tagging is not None
    lines = tagging.splitlines()
    commands = [
        line.strip()
        for fence in find_fences(lines)
        if fence.closer is not None
        for line in lines[fence.opener + 1 : fence.closer]
    ]
    switch = commands.index("git switch --detach origin/main")
    scan = commands.index("python -B tools/private_scan.py --terms '<list>'")
    release = commands.index(
        "gh release create vX.Y.Z --target '<commit>' --prerelease --title \"vX.Y.Z\" --notes-file '<file>'"
    )
    assert switch < scan < release
    assert "--target main" not in tagging
    assert "`COMMIT`" in tagging
    assert "git rev-parse origin/main" in tagging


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


def test_a_header_that_goes_on_over_several_lines_is_read_whole(
    clone: Path, listed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    headers, _, message = git(clone, "cat-file", "commit", "HEAD").partition("\n\n")
    longer = "gpgsig one\n two\n qzvtwo\n qzvsix\nmergetag one\n two\n a qzvone"
    signed = f"{headers}\n{longer}\n\n{message}\n"
    name = git(clone, "hash-object", "-t", "commit", "-w", "--stdin", stdin=signed.encode("utf-8"))
    git(clone, "update-ref", "refs/heads/main", name)
    code, lines = scan(listed, clone, capsys, update(clone, "refs/heads/main"))
    assert (code, lines[1:]) == (
        1,
        [f"HIT {name[:12]} gpgsig term 2", f"HIT {name[:12]} mergetag term 1", "MATCHED"],
    )


def test_a_tag_whose_object_line_cannot_be_read_is_no_answer(
    clone: Path, listed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    name, text = "1" * 40, "object qzvone\ntype commit\n\na tag\n"
    client = StageClient({"cat-file": GitResult(0, f"{name} tag {len(text)}\n{text}\n", "")})
    found = scan(listed, clone, capsys, f"qzvone {name} refs/tags/qzvone {ABSENT}\n", client=client)
    assert found == (1, ["FAILED not scanned: git cat-file printed a tag this cannot read for refs/tags/[term 1]"])


def test_every_batch_of_objects_is_read_and_a_short_answer_to_a_later_one_is_no_answer(
    clone: Path, listed: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(private_scan, "BATCH_OBJECTS", 2)
    texts = {"a.txt": "one\n", "b.txt": "two\n", "c.txt": "three\n", "d.txt": "a qzvone\n"}
    head = commit(clone, dict(texts))[:12]
    main = update(clone, "refs/heads/main")
    names = [git(clone, "rev-parse", f"HEAD:{path}") for path in texts]
    client = RecordingClient()
    assert scan(listed, clone, capsys, main, client=client) == (
        1,
        [
            "SCANNED 1 commits, 4 file versions, 1 refs, 0 already published",
            f"HIT {head} d.txt:1 term 1",
            "MATCHED",
        ],
    )
    asked = [given for arguments, given in client.calls if subcommand(arguments) == "cat-file"]
    assert [f"{first}\n{second}\n".encode() for first, second in (names[:2], names[2:])] == asked[1:3]
    assert scan(listed, clone, capsys, main, client=ShortClient(names[3])) == (
        1,
        ["FAILED not scanned: git cat-file printed no blob for d.txt that this can read"],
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
    client = RecordingClient()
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
    found = scan(listed, clone, capsys, update(clone, "refs/heads/main"), client=StageClient({stubbed: answer}))
    assert found == (1, [f"FAILED not scanned: {reason}"])


def test_a_list_the_scan_refuses_stops_the_push(
    clone: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    client = RecordingClient()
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


def test_a_line_any_commit_the_push_leaves_the_remote_at_holds_is_left_out(
    clone: Path, listed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The topic leaves main where the file holds one line, then merges main where it holds the other in its place.
    published(clone, {"table.txt": "a first qzvone\n"})
    git(clone, "switch", "-q", "-c", "topic")
    commit(clone, {"topic.txt": "one\n"})
    git(clone, "switch", "-q", "main")
    published(clone, {"table.txt": "a second qzvone\n"})
    git(clone, "switch", "-q", "topic")
    git(clone, "merge", "-q", "-m", "a merge", "main")
    commit(clone, {"table.txt": "a first qzvone\na second qzvone\n"})
    first = "SCANNED 3 commits, 2 file versions, 1 refs, 2 already published"
    assert scan(listed, clone, capsys, update(clone, "refs/heads/topic")) == (0, [first, "CLEAN"])


def test_a_term_twice_on_one_line_is_one_hit_though_one_place_runs_over_the_line_break(
    clone: Path, listed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = "a qzvtwo qzvsix, then qzvtwo\nqzvsix\n"
    head = commit(clone, {"table.txt": text}, text)[:12]
    code, lines = scan(listed, clone, capsys, update(clone, "refs/heads/main"))
    assert (code, lines[1:]) == (
        1,
        [f"HIT {head} message:1 term 2", f"HIT {head} table.txt:1 term 2", "MATCHED"],
    )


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
    client = RecordingClient()
    assert scan(listed, clone, capsys, update(clone, "refs/heads/main"), client=client)[0] == 0
    assert "ls-tree" not in [subcommand(arguments) for arguments, _ in client.calls]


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
