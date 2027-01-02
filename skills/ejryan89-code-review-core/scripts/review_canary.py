"""A fixture canary's pull request, read from a local directory instead of GitHub.

A fixture directory holds a change as two trees and the pull request around them:

    base/       the tree the pull request starts from
    head/       the tree it proposes
    pull.json   the pull request, validated by `validate_fixture_pull`

The suite's generic reviewer reviews a fixture, unless pull.json names a `manifest_path`: a specialists manifest in
the base tree, which `prepare` reads from the base commit as it reads a configured repository's `manifest_path`.

A fixture is trusted input, as the configuration is: pull.json and the reviewer manifest it names, which names the
condition scripts a review runs. It is trusted because the user running the canary vouches for it as for the checkout
that holds it, not because of where it lives: a fixture another author proposes by pull request is that author's input
until the user has read it, as the pull request's code is, and a document copied into a fixture stays its author's
input whatever the fixture says. It still takes the real path from the commits on. `fixture_change` commits both trees,
byte for byte, to a throwaway repository whose origin names the fixture's repository, so `prepare` snapshots the head
from that repository's objects as it snapshots a checkout's, with the same exclusions, and reads the diff git computes
between the two commits as GitHub would serve it. Nothing here calls GitHub. The trees' files are committed but for the
AppleDouble `._<name>` sidecars macOS writes beside `<name>` on a FAT, exFAT, or SMB volume, which
ejryan89-skill-core's `apple_double` recognizes, and the `.DS_Store` Finder writes into each folder it opens, which its
`folder_walk.is_ds_store_entry` recognizes; `_tree_files` leaves both out.

A prior record is untrusted, whether the caller or pull.json names it: `read_prior_records` judges it, and every
version before it that it finds beside it, before anything is written. What a record that passes says of its findings
is not checked, and reaches a reviewer as untrusted data.
"""

from __future__ import annotations

import itertools
import os
import stat
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import apple_double
import file_presence
import folder_walk
import private_folder
from flat_text import reason_line
from git_client import GitClient, GitError, Runner, command_name, output_line, output_lines
from github_client import GitHubError, replace_undecodable
from link_probe import is_link_or_junction
from path_containment import resolved_path
from review_archive import record_paths
from review_config import ConfigurationError, validate_repository_identity
from review_github import CHECK_RUN_PAGE, read_annotations, read_check_runs
from review_io import PersistenceError, atomic_write_json, read_json
from review_records import READABLE_RECORD_VERSIONS, Comment, LedgerEntry, RecordError, ReviewRecord, validate_record
from review_runtime import (
    DOCUMENT_STAGES,
    GIT_DIFF_OPTIONS,
    GIT_DIFF_SETTINGS,
    RuntimeContractError,
    _safe_relative_path,
)
from typed_fields import FieldError, FieldReader

FIXTURE_SCHEMA_VERSION = 1
PULL_FILE = "pull.json"
PULL_FIELDS = frozenset({"schema_version", "repository", "number", "title", "base_ref", "head_ref", "threads"})
# A reviewer manifest in the base tree, so a fixture can exercise specialists as a configured repository does, and
# the pull request's description, which reviewers are given as they are a real one's, and the stage of a design
# document, one of review_runtime.DOCUMENT_STAGES, which the design-review specialist's prompt names, and the issues
# the pull request closes, which a specialist whose `inputs` name `closing-issues` is given as GitHub's would be, and
# the prior record a re-review follows, by its path in the fixture folder, so that each of several fixtures prepared
# together can follow its own.
OPTIONAL_PULL_FIELDS = frozenset(
    {"manifest_path", "body", "document_stage", "closing_issues", "check_runs", "prior_record"}
)
# A fixture's check runs at its head, as GitHub's checks API gives them: `total_count` and `check_runs`, as one page
# of a commit's runs, and `annotations`, each run's annotations by its ID. A fixture that names them gives every
# reviewer of specialists the CI results, as a review of GitHub's pull request does; one that does not gives none.
CHECK_RUNS_FIELDS = frozenset({"total_count", "check_runs"})
THREAD_FIELDS = frozenset({"author", "path", "line", "outdated", "body", "url"})
# A closing issue's `repository` defaults to the fixture's own, so a fixture names another only to show one.
CLOSING_ISSUE_FIELDS = frozenset({"number", "state", "title", "body"})
# Who commits the fixture's trees; nothing reads it.
IDENTITY = ("-c", "user.name=code-review fixture", "-c", "user.email=fixture@example.invalid")


# The presence reads and removals here that read a path they cannot stat, list, or remove as nothing there,
# each with why that is the answer it should give.
PRESENCE_ALLOWED = {
    "fixture_change": "a throwaway folder under the temporary directory, whose read-only git objects Windows may "
    "refuse to delete; nothing reads it after the fixture runs",
}


class FixtureError(ValueError):
    pass


class FixtureFieldError(FieldError, FixtureError):
    """A fixture pull request field of the wrong kind."""


READ = FieldReader(FixtureFieldError)


@dataclass(frozen=True)
class FixtureChange:
    """A fixture's pull request as `prepare` reads one from GitHub, and the repository its commits are in."""

    name: str  # the owner/repo the fixture names
    repository: Path
    pull: dict[str, Any]  # the fields review_operation.PULL_FIELDS names, and the description, `body`
    diff: str
    undecodable: int  # bytes of the diff that were not UTF-8 and became U+FFFD
    comments: list[Comment]  # as the request's github_comments
    manifest_path: str | None = None  # the reviewer manifest in the base tree, or None for the generic reviewer
    document_stage: str | None = None  # the stage pull.json names, or None
    closing_issues: list[dict[str, Any]] = field(default_factory=list)  # as the GitHub client lists them
    check_runs: dict[str, Any] | None = None  # as given_ci_results reads them, or None for a fixture without them


def _closing_issue(value: Any, path: str) -> dict[str, Any]:
    issue = READ.json_object(value, path, required=CLOSING_ISSUE_FIELDS, optional={"repository", "unreadable"})
    READ.integer(issue["number"], f"{path}.number", minimum=1)
    READ.one_of(issue["state"], f"{path}.state", ("OPEN", "CLOSED"))
    READ.string(issue["title"], f"{path}.title", empty=True)
    READ.string(issue["body"], f"{path}.body", empty=True)
    if "unreadable" in issue:
        # One whose text GitHub did not let the viewer read, as the GitHub client marks it.
        READ.one_of(issue["unreadable"], f"{path}.unreadable", (True,))
    if "repository" in issue:
        try:
            return {**issue, "repository": validate_repository_identity(READ.string(issue["repository"], path))}
        except ConfigurationError as exc:
            raise FixtureError(f"{PULL_FILE} {path}.repository: {exc}") from exc
    return issue


def _thread(value: Any, path: str) -> dict[str, Any]:
    thread = READ.json_object(value, path, required=THREAD_FIELDS)
    for name in ("author", "path", "body", "url"):
        # A thread's path is a repository path, a blank one included, as GitHub lists it.
        if name == "path":
            READ.repository_path(thread[name], f"{path}.{name}")
        else:
            READ.string(thread[name], f"{path}.{name}")
    READ.optional(READ.integer, thread["line"], f"{path}.line", minimum=1)
    READ.boolean(thread["outdated"], f"{path}.outdated")
    return thread


def validate_fixture_pull(value: Any) -> dict[str, Any]:
    """A fixture's pull.json, its repository normalized as a configured one is."""
    given = READ.json_object(value, "fixture-pull", required=PULL_FIELDS, optional=OPTIONAL_PULL_FIELDS)
    if READ.integer(given["schema_version"], "fixture-pull.schema_version") != FIXTURE_SCHEMA_VERSION:
        raise FixtureError(f"{PULL_FILE} schema_version must be {FIXTURE_SCHEMA_VERSION}")
    try:
        repository = validate_repository_identity(READ.string(given["repository"], "fixture-pull.repository"))
    except ConfigurationError as exc:
        raise FixtureError(f"{PULL_FILE} repository: {exc}") from exc
    READ.integer(given["number"], "fixture-pull.number", minimum=1)
    for name in ("title", "base_ref", "head_ref"):
        READ.string(given[name], f"fixture-pull.{name}")
    threads = READ.array(given["threads"], "fixture-pull.threads", _thread)
    READ.string(given.get("body", ""), "fixture-pull.body", empty=True)
    if "document_stage" in given:
        READ.one_of(given["document_stage"], "fixture-pull.document_stage", tuple(DOCUMENT_STAGES))
    pull = {**given, "repository": repository, "threads": threads}
    if "closing_issues" in given:
        issues = READ.array(given["closing_issues"], "fixture-pull.closing_issues", _closing_issue)
        pull["closing_issues"] = [{"repository": repository, **issue} for issue in issues]
    if "check_runs" in given:
        pull["check_runs"] = _check_runs(given["check_runs"])
    for name in ("manifest_path", "prior_record"):
        if name in given:
            try:
                pull[name] = _safe_relative_path(given[name], f"fixture-pull.{name}", READ)
            except RuntimeContractError as exc:
                raise FixtureError(str(exc)) from exc
    return pull


def _check_runs(value: Any) -> dict[str, Any]:
    """A fixture's check runs, read as a review reads GitHub's, into the form `given_ci_results` takes."""
    given = READ.json_object(value, "fixture-pull.check_runs", required=CHECK_RUNS_FIELDS, optional={"annotations"})
    listed = READ.json_object(given.get("annotations", {}), "fixture-pull.check_runs.annotations")
    try:
        runs, total = read_check_runs({name: given[name] for name in CHECK_RUNS_FIELDS})
        annotations = {str(key): read_annotations(entries, CHECK_RUN_PAGE) for key, entries in listed.items()}
    except GitHubError as exc:
        raise FixtureError(f"fixture-pull.check_runs is not GitHub's shape: {exc}") from exc
    return {"runs": runs, "total": total, "annotations": annotations}


def _read_prior_record(path: Path) -> ReviewRecord:
    """The review record at `path`, validated, or the FixtureError naming the file and why it is not one."""
    try:
        value = read_json(path)
    except (PersistenceError, OSError) as exc:
        raise FixtureError(f"The prior record cannot be read: {exc}") from exc
    written = value.get("schema_version") if isinstance(value, dict) else None
    if type(written) is int and written not in READABLE_RECORD_VERSIONS:
        raise FixtureError(
            f"The prior record {path} has record format version {written}, which this version of the review does not "
            f"read; it reads {READABLE_RECORD_VERSIONS[0]} to {READABLE_RECORD_VERSIONS[-1]}"
        )
    try:
        return validate_record(value)
    except (RecordError, ConfigurationError) as exc:
        raise FixtureError(f"The prior record {path} is invalid: {exc}") from exc


def _require_followed(path: Path, earlier: ReviewRecord, later: ReviewRecord) -> None:
    """Refuse `earlier`, the record at `path`, unless it is the review `later` was written after: each finding the later
    ledger says it raised is in it, and each entry the ledger says it opened has its finding's severity and category. A
    re-review reads a carried finding's text from the earlier record, so another review in its place would put another
    finding's words under that ID."""
    version, followed_by = earlier["review"]["version"], later["review"]["version"]
    findings = {finding["id"]: finding for finding in earlier["findings"]}

    def refusal(identifier: str) -> FixtureError:
        return FixtureError(
            f"The prior record {path} is not the review version {followed_by} follows: it has no finding {identifier} "
            "as that review's ledger names it"
        )

    for entry in later.get("ledger", []):
        for repeat in entry["repeats"]:
            if repeat["version"] == version and repeat["id"] not in findings:
                raise refusal(repeat["id"])
        if entry["version"] != version:
            continue
        opened = findings.get(entry["id"])
        if opened is None or (opened["severity"], opened["category"]) != (entry["severity"], entry["category"]):
            raise refusal(entry["id"])


def _require_continued(path: Path, earlier: ReviewRecord, following: ReviewRecord) -> None:
    """Refuse `earlier`, the record at `path`, unless the ledger of `following`, the next version, is its ledger with
    only that version's judgments, repeats, and findings added, as a re-review writes one. A fresh review starts its own
    ledger and a record written before ledgers holds none, so neither says what it follows."""
    if following["review"]["mode"] == "initial" or "ledger" not in earlier or "ledger" not in following:
        return
    version = following["review"]["version"]

    def held(ledger: list[LedgerEntry]) -> list[object]:
        return [
            (
                *(entry["version"], entry["id"], entry["severity"], entry["category"]),
                [item for item in entry["dispositions"] if item["version"] < version],
                [item for item in entry["repeats"] if item["version"] < version],
            )
            for entry in ledger
            if entry["version"] < version
        ]

    if held(following["ledger"]) != held(earlier["ledger"]):
        raise FixtureError(
            f"The prior record {path} is not the review version {version} follows: that review's ledger does not "
            "continue this one's"
        )


def read_prior_records(path: Path) -> list[ReviewRecord]:
    """The reviews a fixture re-review starts from, oldest first: the record at `path`, and, for a later version, every
    version before it, read from beside it under the name `finalize` gives it there. Refused, naming the file, when one
    cannot be read, is not a valid record, or is not the version of the same pull request the later one follows."""
    path = resolved_path(path)
    latest = _read_prior_record(path)
    version, selector = latest["review"]["version"], _selector(latest)
    records: list[ReviewRecord] = []
    for number in range(1, version):
        beside = record_paths(path.parent, number)[0]
        if not file_presence.is_occupied(beside):
            raise FixtureError(
                f"The prior record {path} is review version {version}, which needs every version before it beside it: "
                f"{beside} is missing"
            )
        earlier = _read_prior_record(beside)
        if _selector(earlier) != selector:
            raise FixtureError(f"The prior record {beside} reviews {_selector(earlier)}, not {selector}")
        if earlier["review"]["version"] != number:
            raise FixtureError(
                f"The prior record {beside} is review version {earlier['review']['version']}, not {number}"
            )
        _require_followed(beside, earlier, latest)
        records.append(earlier)
    for earlier, following in itertools.pairwise([*records, latest]):
        _require_continued(record_paths(path.parent, earlier["review"]["version"])[0], earlier, following)
    return [*records, latest]


def _selector(record: ReviewRecord) -> str:
    return f"{record['repository'].lower()}#{record['pull_request']['number']}"


def fixture_prior(directory: Path, pull: dict[str, Any], prior: Path | None) -> Path | None:
    """The prior record a fixture's review follows, or None for a first review: `prior`, which the caller was given, or
    the one the fixture's pull.json names, which takes no other beside it."""
    named = pull.get("prior_record")
    if named is None:
        return prior
    if prior is not None:
        raise FixtureError(f"{PULL_FILE} names its own prior record, {named}, so --prior is not taken with it")
    return resolved_path(directory) / str(named)


def require_prior_of(records: list[ReviewRecord], *, repository: str, number: int) -> None:
    """Refuse prior records of another pull request than the one reviewed, naming both."""
    if (reviewed := _selector(records[-1])) != f"{repository.lower()}#{number}":
        raise FixtureError(f"The prior record reviews {reviewed}, not {repository}#{number}")


def write_prior_records(folder: Path, records: list[ReviewRecord]) -> Path:
    """Write the records into `folder`, each under the name `read_prior_records` finds it by, and return the latest's
    path."""
    for record in records:
        atomic_write_json(record_paths(folder, record["review"]["version"])[0], record)
    return record_paths(folder, records[-1]["review"]["version"])[0]


def _tree_files(root: Path) -> list[tuple[str, Path]]:
    """Each file under `root` as (its POSIX path, its path), sorted. A link or another entry that is not a regular
    file or folder has no place in a fixture and is refused. An AppleDouble sidecar beside its file or folder, which
    macOS writes on a FAT, exFAT, or SMB volume on its own and the fixture's author never did, is left out, as
    ejryan89-skill-core's `apple_double.is_sidecar` judges it; any other `._` file, one it cannot read included, stays.
    So is the `.DS_Store` Finder writes into each folder it opens, as `folder_walk.is_ds_store_entry` judges it; any
    other `.DS_Store` stays.

    Each entry is judged from one stat of its own, without following a link, `DirEntry.stat`, reparse flag included:
    Windows answers it from the folder's listing, and Linux and macOS with one `lstat` per entry. The walk makes no
    other file-system call per entry, but for opening the header of a `._<name>` file beside `<name>` or of a regular
    file named `.DS_Store`, and the POSIX
    path is built as a string rather than through pathlib."""
    file_presence.require(
        root, FixtureError, f"The fixture has no {root.name}/ tree", f"The fixture's {root.name}/ tree", folder=True
    )
    if is_link_or_junction(root):
        raise FixtureError(f"The fixture's {root.name}/ tree is a link, which has no place in a fixture")
    files: list[tuple[str, Path]] = []
    folders = [("", str(root))]
    while folders:
        prefix, folder = folders.pop()
        with os.scandir(folder) as listing:
            entries = list(listing)
        names = {entry.name for entry in entries}
        for entry in entries:
            relative = prefix + entry.name
            path, metadata = Path(entry.path), entry.stat(follow_symlinks=False)
            if is_link_or_junction(path, metadata):
                raise FixtureError(f"The fixture holds a link or special file: {relative}")
            if stat.S_ISDIR(metadata.st_mode):
                folders.append((relative + "/", entry.path))
            elif stat.S_ISREG(metadata.st_mode):
                if not apple_double.is_sidecar(path, names) and not folder_walk.is_ds_store_entry(entry):
                    files.append((relative, path))
            else:
                raise FixtureError(f"The fixture holds a link or special file: {relative}")
    return sorted(files)


def _blob_stream(files: list[tuple[str, Path]]) -> bytes:
    """A fast-import stream of each file's bytes as a blob, asking for its id after each one."""
    blobs = [b"feature get-mark\n"]
    for number, (relative, path) in enumerate(files, start=1):
        try:
            content = path.read_bytes()
        except OSError as exc:
            raise FixtureError(f"Cannot read the fixture file {relative}: {exc}") from exc
        blobs.append(b"blob\nmark :%d\ndata %d\n%s\nget-mark :%d\n" % (number, len(content), content, number))
    return b"".join(blobs)


def _index_path(relative: str) -> bytes:
    """`relative` as update-index reads it on stdin, which carries only Unicode text."""
    try:
        return relative.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise FixtureError(f"The fixture holds a path that is not Unicode: {relative!r}") from exc


class _Repository:
    def __init__(self, path: Path, runner: Runner) -> None:
        self.path = path
        self.client = GitClient(runner)

    def git(self, *arguments: str, input_bytes: bytes | None = None) -> str:
        try:
            return self.client.output(arguments, directory=self.path, input_bytes=input_bytes)
        except GitError as exc:
            raise FixtureError(f"{command_name(arguments)} failed for the fixture: {reason_line(str(exc))}") from exc

    def commit(self, tree: Path, message: str, parent: str | None = None) -> str:
        """A commit of exactly the files under `tree`, each as its bytes on disk: fast-import stores a blob as given,
        with no attribute, line-ending setting, or filter. Every file is a regular, non-executable one.

        Two git commands take the whole tree on stdin. fast-import writes every blob into one pack, since thousands
        of loose objects take minutes to write and to remove on Windows. update-index --index-info then places each
        blob at its path; it skips a path git refuses, such as one inside `.git`, and still succeeds, so `--verbose`
        lists each path it adds and a path missing from that list is refused here."""
        files = _tree_files(tree)
        paths = [_index_path(relative) for relative, _ in files]
        stream = _blob_stream(files)
        self.git("read-tree", "--empty")
        blobs = output_lines(self.git("fast-import", "--quiet", "--cat-blob-fd=1", input_bytes=stream))
        if len(blobs) != len(files):
            raise FixtureError("git fast-import printed an unexpected listing")
        entries = b"".join(
            b"100644 blob %s\t%s\0" % (blob.encode("ascii"), path) for path, blob in zip(paths, blobs, strict=True)
        )
        added = self.git("update-index", "--verbose", "-z", "--add", "--index-info", input_bytes=entries)
        if added != "".join(f"add '{relative}'\n" for relative, _ in files):
            listed = set(output_lines(added))
            refused = next((relative for relative, _ in files if f"add '{relative}'" not in listed), None)
            if refused is None:
                raise FixtureError("git update-index printed an unexpected listing")
            raise FixtureError(f"git update-index refused the fixture path {refused}")
        tree_id = output_line(self.git("write-tree"))
        parents = ("-p", parent) if parent else ()
        return output_line(self.git(*IDENTITY, "commit-tree", "--no-gpg-sign", tree_id, *parents, "-m", message))


def _comments(threads: list[dict[str, Any]]) -> list[Comment]:
    """The threads as the request's review comments, numbered C1, C2, ... in order, as the GitHub client numbers
    the open threads a person started. Each thread is one `_thread` read from pull.json, with exactly THREAD_FIELDS,
    so the id makes it a Comment; the cast is where that JSON enters, keeping the fixture's key order."""
    return [cast(Comment, {"id": f"C{index}", **thread}) for index, thread in enumerate(threads, start=1)]


def read_fixture_pull(directory: Path) -> dict[str, Any]:
    """The fixture directory's pull.json, validated."""
    try:
        return validate_fixture_pull(read_json(resolved_path(directory) / PULL_FILE))
    except PersistenceError as exc:
        raise FixtureError(str(exc)) from exc


@contextmanager
def fixture_change(directory: Path, runner: Runner, pull: dict[str, Any] | None = None) -> Iterator[FixtureChange]:
    """The fixture's pull request, its commits in a throwaway repository that exists until the block ends, unless the
    caller moves it elsewhere first. `pull` is the fixture's pull.json as `read_fixture_pull` read it, which is read
    here when not given."""
    directory = resolved_path(directory)
    if pull is None:
        pull = read_fixture_pull(directory)
    # TemporaryDirectory's cleanup also removes the object files git leaves read-only, which Windows will not delete.
    with tempfile.TemporaryDirectory(
        prefix="code-review-fixture-", dir=private_folder.temporary_directory(), ignore_cleanup_errors=True
    ) as temporary:
        # A folder of its own, so prepare can move the repository into the run, where a lazy snapshot's reviewers
        # fetch from it until finalize removes the run.
        repository = resolved_path(temporary) / "repository"
        repository.mkdir()
        store = _Repository(repository, runner)
        store.git("init", "--quiet")
        store.git("remote", "add", "origin", f"https://github.com/{pull['repository']}.git")
        base = store.commit(directory / "base", "base")
        head = store.commit(directory / "head", "head", parent=base)
        raw = store.git(*GIT_DIFF_SETTINGS, "diff", *GIT_DIFF_OPTIONS, "--end-of-options", base, head, "--")
        diff, undecodable = replace_undecodable(raw)
        yield FixtureChange(
            name=pull["repository"],
            repository=repository,
            pull={
                "number": pull["number"],
                "title": pull["title"],
                "url": f"https://github.com/{pull['repository']}/pull/{pull['number']}",
                "state": "OPEN",
                "isDraft": False,
                "baseRefName": pull["base_ref"],
                "baseRefOid": base,
                "headRefOid": head,
                "headRefName": pull["head_ref"],
                "mergedAt": None,
                "body": pull.get("body", ""),
            },
            diff=diff,
            undecodable=undecodable,
            comments=_comments(pull["threads"]),
            manifest_path=pull.get("manifest_path"),
            document_stage=pull.get("document_stage"),
            closing_issues=pull.get("closing_issues", []),
            check_runs=pull.get("check_runs"),
        )
