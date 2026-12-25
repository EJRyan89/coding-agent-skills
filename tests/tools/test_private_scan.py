"""Regression suite for tools/private_scan.py, the release procedure's private-name scan.

Each scan runs real git in a throwaway repository, every fixture committed since the scan reads the commit HEAD names,
against fixture term lists only; no real private-term list is read. A recording client shows git never starts for a
list the scan refuses, and a stub client gives git's failures.
"""

from __future__ import annotations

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
RELEASING = REPOSITORY_ROOT / "docs" / "releasing.md"
MARK = b"\xef\xbb\xbf"
# Fixture terms only: the tracked files hold the first and the third, and no list here is a real one.
TRACKED = {"f.txt": "alpha beta\ngamma\n", "dir name/g.txt": "nothing here\n-dash term\n"}
ALPHA = "HIT f.txt:1 alpha beta"
# The empty blob's name, which every repository of SHA-1 names knows without holding it.
EMPTY_BLOB = "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"
# What a refusal says the scan leaves undone, written out rather than read from the module, so its wording is pinned.
UNSCANNED = "the tree is never scanned without its terms"
BYTE_ORDER_MARK = (
    "starts with a byte-order mark, which the scan would read as part of its first term; save it without one"
)
LATER_MARK = (
    "holds a byte-order mark on line {line}, which the scan would read as part of that line's term; save it without one"
)
OUTSIDE_ASCII = (
    "holds a term with a character outside ASCII on line {line}, which git finds in its other case only under some"
    " locales; list the whole ASCII part beside that character instead"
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


class StageClient(GitClient):
    """A client whose git answers each subcommand `answers` names, read past git's own options, with its result, or
    raises its error, and runs any other. An answer's text may name `{commit}`, the commit HEAD names."""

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
            commit = head(Path(directory or "."))
            return GitResult(answer.returncode, answer.stdout.replace("{commit}", commit), answer.stderr)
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
    """The scan's exit status and its lines, the first left out when it is the COMMIT line naming the commit HEAD
    names, which `test_a_finished_scan_names_the_commit_it_read_first` holds; any other first line is kept."""
    code = private_scan.main(["--terms", str(listed)], repository, client or GitClient())
    lines = capsys.readouterr().out.splitlines()
    if lines[:1] == [f"COMMIT {head(repository)}"]:
        return code, lines[1:]
    return code, lines


@pytest.mark.parametrize(
    "content",
    [b"alpha\n", b"alpha\r\n", b"alpha\r", b"\nalpha\n\n", b"alpha", b"alpha \n", b"  alpha\n", b"\talpha\t\r\n"],
    ids=["lf", "crlf", "cr", "blank-lines", "no-newline", "trailing-space", "leading-spaces", "tabs"],
)
def test_a_list_read_whole_finds_its_term(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str], content: bytes
) -> None:
    assert run(write_list(tmp_path, content), repository, capsys) == (1, [ALPHA, "MATCHED"])


def test_a_cr_only_list_reads_each_term(tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, found = run(write_list(tmp_path, b"alpha\rgamma\r"), repository, capsys)
    assert (code, found) == (1, [ALPHA, "HIT f.txt:2 gamma", "MATCHED"])


def test_a_term_is_matched_as_a_whole_word_ignoring_case_in_every_tracked_file(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, found = run(write_list(tmp_path, b"ALPH\nALPHA\n-dash\n"), repository, capsys)
    assert (code, sorted(found)) == (1, sorted([ALPHA, "HIT dir name/g.txt:2 -dash term", "MATCHED"]))


def test_a_term_in_a_tracked_binary_file_is_a_hit(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / "image.bin").write_bytes(b"\x00\x01private-word\x00")
    commit_all(repository)
    assert run(write_list(tmp_path, b"private-word\n"), repository, capsys) == (1, ["HIT image.bin binary", "MATCHED"])


def test_an_untracked_file_is_not_scanned(tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repository / "untracked.txt").write_text("delta\n", encoding="utf-8")
    assert run(write_list(tmp_path, b"delta\n"), repository, capsys) == (0, ["CLEAN"])


def test_the_terms_reach_git_on_its_stdin_and_never_its_command_line(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    track_link(repository, "link", b"elsewhere")
    client = RecordingClient()
    assert run(write_list(tmp_path, b" alpha \r\nzeta\n"), repository, capsys, client)[0] == 1
    commit = head(repository)
    link = GitClient().output(["rev-parse", "HEAD:link"], directory=repository).strip()
    resolve, (arguments, stdin), *rest = client.calls
    assert resolve == (["rev-parse", "--verify", "--quiet", "--end-of-options", "HEAD^{commit}"], None)
    assert arguments == [*private_scan.GREP, commit, "--", "."]
    assert stdin == b"alpha\nzeta\n"
    assert [each[0] for each in rest] == [
        ["--no-replace-objects", "ls-tree", "-r", "-z", "--full-tree", commit],
        ["--no-replace-objects", "cat-file", "blob", link],
    ]
    assert all(stdin is None and not {"alpha", "zeta"} & set(arguments) for arguments, stdin in rest)


def test_a_term_in_a_tracked_folders_name_is_a_hit(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / "notes" / "qzvfixture").mkdir(parents=True)
    (repository / "notes" / "qzvfixture" / "readme.txt").write_text("nothing here\n", encoding="utf-8")
    commit_all(repository)
    found = run(write_list(tmp_path, b"qzvfixture\n"), repository, capsys)
    assert found == (1, ["HIT notes/qzvfixture/readme.txt name", "MATCHED"])


def test_a_term_in_a_tracked_files_name_is_a_hit_beside_its_contents(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / "QZVFIXTURE-notes.txt").write_text("a qzvfixture here\n", encoding="utf-8")
    commit_all(repository)
    found = run(write_list(tmp_path, b"qzvfixture\n"), repository, capsys)
    assert found == (
        1,
        ["HIT QZVFIXTURE-notes.txt:1 a qzvfixture here", "HIT QZVFIXTURE-notes.txt name", "MATCHED"],
    )


def test_a_term_in_a_tracked_links_target_is_a_hit(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    track_link(repository, "link", b"qzvfixture-target")
    track_link(repository, "other", b"f.txt")
    found = run(write_list(tmp_path, b"qzvfixture\n"), repository, capsys)
    assert found == (1, ["HIT link link qzvfixture-target", "MATCHED"])


def test_a_link_named_for_a_term_is_a_name_hit_and_its_target_one_of_its_own(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    track_link(repository, "qzvfixture", b"../qzvfixture\nnext")
    found = run(write_list(tmp_path, b"qzvfixture\n"), repository, capsys)
    assert found == (1, ["HIT qzvfixture name", "HIT qzvfixture link ../qzvfixture next", "MATCHED"])


@pytest.mark.parametrize(
    ("target", "line"),
    [
        (b"first line\nthen qzvfixture", "HIT link link first line then qzvfixture"),
        (b"before\x00qzvfixture\x00after", "HIT link link before qzvfixture after"),
        (b"\n\nqzvfixture\n", "HIT link link qzvfixture"),
    ],
    ids=["later-line", "nul", "blank-lines-first"],
)
def test_a_link_target_is_read_whole(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str], target: bytes, line: str
) -> None:
    track_link(repository, "link", target)
    assert run(write_list(tmp_path, b"qzvfixture\n"), repository, capsys) == (1, [line, "MATCHED"])


def test_the_scan_reads_the_commit_not_the_index_or_the_working_tree(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A link and a line staged but not committed are not read; a committed line edited away in the working tree is.
    (repository / "f.txt").write_text("nothing here\n", encoding="utf-8")
    name = GitClient().output(["hash-object", "-w", "--stdin"], directory=repository, input_bytes=b"qzvfixture")
    GitClient().output(["update-index", "--add", "--cacheinfo", f"120000,{name.strip()},link"], directory=repository)
    (repository / "staged.txt").write_text("qzvfixture\n", encoding="utf-8")
    GitClient().output(["add", "--", "staged.txt"], directory=repository)
    assert run(write_list(tmp_path, b"qzvfixture\nalpha\n"), repository, capsys) == (1, [ALPHA, "MATCHED"])


def test_a_finished_scan_names_the_commit_it_read_first(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit = head(repository)
    assert private_scan.main(["--terms", str(write_list(tmp_path, b"zeta\n"))], repository, GitClient()) == 0
    assert capsys.readouterr().out.splitlines() == [f"COMMIT {commit}", "CLEAN"]
    assert private_scan.main(["--terms", str(write_list(tmp_path, b"alpha\n"))], repository, GitClient()) == 1
    assert capsys.readouterr().out.splitlines() == [f"COMMIT {commit}", ALPHA, "MATCHED"]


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
    assert found == (1, [ALPHA, "HIT link link qzvfixture", "MATCHED"])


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
            "HIT away/qzvname/a.txt:1 a qzvfixture here",
            "HIT away/qzvname/a.txt name",
            "HIT away/link link qzvtarget",
            "MATCHED",
        ],
    )


def test_a_term_in_a_tracked_submodules_path_is_a_hit(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    track(repository, "160000", "1" * 40, "vendor/qzvfixture")
    found = run(write_list(tmp_path, b"qzvfixture\n"), repository, capsys)
    assert found == (1, ["HIT vendor/qzvfixture name", "MATCHED"])


def test_a_path_holding_a_newline_is_read_whole_and_printed_on_one_line(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # git for Windows refuses to stage such a path, so its tree entry is given as git lists it elsewhere.
    answers: dict[str, GitResult | GitError] = {
        "ls-tree": GitResult(0, f"100644 blob {EMPTY_BLOB}\tfirst\nqzvfixture\0", "")
    }
    found = run(write_list(tmp_path, b"qzvfixture\n"), repository, capsys, StageClient(answers))
    assert found == (1, ["HIT first qzvfixture name", "MATCHED"])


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


# Each spelling of a term, with each text around it, which the name match must read exactly as git grep -i -w -F
# reads it in a file, so a path or a link target is matched as a tracked line is.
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


def test_the_name_match_reads_a_word_as_git_grep_does(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = [f"{before}{word}{after}" for word in SPELLINGS for before in SURROUNDS for after in SURROUNDS]
    (repository / "corpus.txt").write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    commit_all(repository)
    patterns = "".join(f"{term}\n" for term in MATCHED_TERMS).encode("utf-8")
    grep = [*private_scan.GREP, head(repository), "--", "corpus.txt"]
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
            "FAILED git ls-tree failed: fatal: not a tree object",
        ),
        (
            {"ls-tree": GitError("git did not finish within 30 seconds", kind="timeout")},
            "FAILED git ls-tree failed: git did not finish within 30 seconds",
        ),
        (
            {"ls-tree": GitResult(0, f"100644 {EMPTY_BLOB}\tf.txt\0", "")},
            f"FAILED git ls-tree printed an entry this cannot read: 100644 {EMPTY_BLOB} f.txt",
        ),
        (
            {"ls-tree": GitResult(0, f"100644 blob {EMPTY_BLOB.upper()}\tf.txt\0", "")},
            f"FAILED git ls-tree printed an entry this cannot read: 100644 blob {EMPTY_BLOB.upper()} f.txt",
        ),
        (
            {"ls-tree": GitResult(0, f"100644 blob {EMPTY_BLOB}\t\0", "")},
            f"FAILED git ls-tree printed an entry this cannot read: 100644 blob {EMPTY_BLOB}",
        ),
        (
            {"ls-tree": GitResult(0, f"040000 tree {EMPTY_BLOB}\tdir\0", "")},
            f"FAILED git ls-tree printed an entry this cannot read: 040000 tree {EMPTY_BLOB} dir",
        ),
        (
            {"ls-tree": GitResult(0, f"100644 tag {EMPTY_BLOB}\tf.txt\0", "")},
            f"FAILED git ls-tree printed an entry this cannot read: 100644 tag {EMPTY_BLOB} f.txt",
        ),
        (
            {"ls-tree": GitResult(0, "f.txt\0", "")},
            "FAILED git ls-tree printed an entry this cannot read: f.txt",
        ),
        (
            {"ls-tree": GitResult(0, "x" * 300 + "\0", "")},
            "FAILED git ls-tree printed an entry this cannot read: " + "x" * 200,
        ),
        (
            {"cat-file": GitResult(128, "", "fatal: Not a valid object name\n")},
            "FAILED git cat-file failed for link: fatal: Not a valid object name",
        ),
        (
            {"cat-file": GitError("git did not finish within 30 seconds", kind="timeout")},
            "FAILED git cat-file failed for link: git did not finish within 30 seconds",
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
    ],
)
def test_an_entry_scan_that_cannot_finish_is_no_answer(
    tmp_path: Path,
    repository: Path,
    capsys: pytest.CaptureFixture[str],
    answers: dict[str, GitResult | GitError],
    line: str,
) -> None:
    track_link(repository, "link", b"elsewhere")
    assert run(write_list(tmp_path, b"alpha\n"), repository, capsys, StageClient(answers)) == (1, [line])


def test_an_entry_of_a_sha256_repository_is_read(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    answers: dict[str, GitResult | GitError] = {
        "ls-tree": GitResult(0, f"120000 blob {'a' * 64}\tqzvfixture\0", ""),
        "cat-file": GitResult(0, "qzvfixture", ""),
    }
    found = run(write_list(tmp_path, b"qzvfixture\n"), repository, capsys, StageClient(answers))
    assert found == (1, ["HIT qzvfixture name", "HIT qzvfixture link qzvfixture", "MATCHED"])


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
    assert run(listed, repository, capsys, client) == (1, [f"FAILED the private-term list at {listed} {reason}"])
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
    refusal = f"FAILED the private-term list at {listed} {OUTSIDE_ASCII.format(line=line)}"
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
    assert run(listed, repository, capsys, client) == (1, [f"FAILED no private-term list at {listed}; {UNSCANNED}"])
    assert client.calls == []


def test_a_folder_in_the_lists_place_is_refused_before_git_starts(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    listed = tmp_path / "folder"
    listed.mkdir()
    client = RecordingClient()
    assert run(listed, repository, capsys, client) == (1, [f"FAILED the private-term list at {listed} is not a file"])
    assert client.calls == []


def test_a_list_that_cannot_be_read_names_its_path_and_the_class_alone(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    listed = write_list(tmp_path, b"alpha\n")

    def failing(self: Path, *_arguments: object, **_options: object) -> str:
        raise PermissionError(13, "Permission denied", "/qzvprivate/qzvlock")

    monkeypatch.setattr(Path, "read_text", failing)
    code, found = run(listed, repository, capsys)
    assert (code, found) == (1, [f"FAILED the private-term list at {listed} cannot be read: PermissionError"])


def test_the_default_list_is_the_probes(
    tmp_path: Path, repository: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(context_probe, "DEFAULT_TERMS", write_list(tmp_path, b"gamma\n"))
    assert private_scan.main([], repository, GitClient()) == 1
    assert capsys.readouterr().out.splitlines() == [f"COMMIT {head(repository)}", "HIT f.txt:2 gamma", "MATCHED"]


def test_each_refusal_is_the_probes_for_the_same_list_but_what_it_leaves_unscanned(tmp_path: Path) -> None:
    for content in (MARK + b"alpha\n", b"nothing\n" + MARK + b"zeta\n", b" \n"):
        listed = write_list(tmp_path, content)
        refusals = []
        for unscanned in (context_probe.PROFILE_UNSCANNED, UNSCANNED):
            with pytest.raises(context_probe.ProbeError) as raised:
                context_probe.read_terms(listed, unscanned)
            refusals.append(str(raised.value).removesuffix(unscanned))
        assert refusals[0] == refusals[1]


@pytest.mark.parametrize(
    ("answer", "line"),
    [
        (GitResult(128, "", "fatal: not a git repository\n"), "FAILED git grep failed: fatal: not a git repository"),
        (GitResult(2, "", ""), "FAILED git grep failed: git grep failed with exit code 2"),
        (
            GitResult(1, "", "warning: unable to read a pattern\n"),
            "FAILED git grep failed: warning: unable to read a pattern",
        ),
        (
            GitError("git did not finish within 30 seconds", kind="timeout"),
            "FAILED git grep failed: git did not finish within 30 seconds",
        ),
        (
            GitResult(0, "{commit}:a path\nwith a break\x001\x00alpha\n", ""),
            "FAILED git grep printed a line this cannot read: {commit}:a path",
        ),
        (
            GitResult(0, "{commit}:f.txt\x00one\x00alpha\n", ""),
            "FAILED git grep printed a line this cannot read: {commit}:f.txt one alpha",
        ),
        (
            GitResult(0, "f.txt\x001\x00alpha\n", ""),
            "FAILED git grep printed a line this cannot read: f.txt 1 alpha",
        ),
        (
            GitResult(0, "HEAD:f.txt\x001\x00alpha\n", ""),
            "FAILED git grep printed a line this cannot read: HEAD:f.txt 1 alpha",
        ),
        (
            GitResult(0, "a record that matches\n", ""),
            "FAILED git grep printed a line this cannot read: a record that matches",
        ),
        (
            GitResult(0, "Binary file {commit}:f.bin matched\n", ""),
            "FAILED git grep printed a line this cannot read: Binary file {commit}:f.bin matched",
        ),
        (
            GitResult(0, "Binary file f.bin matches\n", ""),
            "FAILED git grep printed a line this cannot read: Binary file f.bin matches",
        ),
        (GitResult(0, "x" * 300 + "\n", ""), "FAILED git grep printed a line this cannot read: " + "x" * 200),
    ],
    ids=[
        "exit-128",
        "exit-2-silent",
        "exit-1-with-stderr",
        "timeout",
        "path-with-break",
        "unread-line-number",
        "path-without-the-commit",
        "path-under-another-name-for-it",
        "matches-without-binary-file",
        "binary-file-without-matches",
        "binary-file-without-the-commit",
        "long-record-cut",
    ],
)
def test_a_scan_that_cannot_finish_is_no_answer(
    tmp_path: Path,
    repository: Path,
    capsys: pytest.CaptureFixture[str],
    answer: GitResult | GitError,
    line: str,
) -> None:
    client = StageClient({"grep": answer})
    found = run(write_list(tmp_path, b"alpha\n"), repository, capsys, client)
    assert found == (1, [line.replace("{commit}", head(repository))])


def test_a_head_that_names_no_commit_is_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    unborn = tmp_path / "unborn"
    unborn.mkdir()
    (unborn / "f.txt").write_text("alpha\n", encoding="utf-8")
    GitClient().output(["init", "-q", "."], directory=unborn)
    GitClient().output(["add", "--", "f.txt"], directory=unborn)
    code = private_scan.main(["--terms", str(write_list(tmp_path, b"alpha\n"))], unborn, GitClient())
    assert (code, capsys.readouterr().out.splitlines()) == (1, ["FAILED HEAD names no commit to scan"])


@pytest.mark.parametrize(
    ("answer", "line"),
    [
        (
            GitResult(128, "", "fatal: bad object HEAD\n"),
            "FAILED git rev-parse failed: fatal: bad object HEAD",
        ),
        (
            GitError("git did not finish within 30 seconds", kind="timeout"),
            "FAILED git rev-parse failed: git did not finish within 30 seconds",
        ),
        (
            GitResult(0, "HEAD\n", ""),
            "FAILED git rev-parse failed: git rev-parse --verify answered 'HEAD' for HEAD^{commit}, not one "
            "object name",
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
    assert (code, found) == (1, [f"FAILED the commit {head(empty)} holds no file to scan"])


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
    assert found == (1, [ALPHA, "HIT link link alpha-target", "MATCHED"])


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
    assert (result.returncode, result.output.splitlines()) == (0, [f"COMMIT {head(REPOSITORY_ROOT)}", "CLEAN"])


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
    for word in ("`COMMIT`", "`CLEAN`", "`HIT`", "`MATCHED`", "`FAILED`", "context_probe.py"):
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
