"""Review one document from its file path, or each document a pull request changes, as one-file fixture canaries of
ejryan89-code-review-core.

Every command prints one fact per line:
  build   Writes a fixture directory (see review_canary.py in ejryan89-code-review-core) that holds the document as
          one change, and prints DOCUMENT <path in the fixture>, BASE committed <commit> | BASE none <reason>,
          ROUTE design-review | ROUTE generic, FIXTURE <fixture directory>, and OUTPUT <output directory>. Given a
          pull request, it first prints PULL <owner/repo#number> base <commit> head <commit>, then that block for each
          document it reviews, each in its own fixture, and SKIPPED <path> <reason> for a changed document it cannot.
          Its last line is PREPARE_ARGUMENTS --canary --fixture "<fixture directory>" ..., one --fixture for each
          fixture in the order of the FIXTURE lines, each path in forward-slash form: the arguments
          ejryan89-code-review-core's prepare takes after --host, passed as printed. Given --prior, each block also
          holds, after its ROUTE line, PRIOR v<version> <record> for the earlier review the document follows, then
          RENAMED_FROM <old path> when that review read it under the path git lists it as renamed from, and
          SAME_DOCUMENT <earlier document> for each other place --same-document let a record have read it in, or PRIOR
          none <reason> for a document of the pull request no record given reviews.
  resolve Finds the document a user named by its file name alone, under the working directory, by the rule below, and
          prints FOUND <path> for the one file found, CANDIDATE <path> for each of several, or for the one found when a
          folder could not be searched, NOT_FOUND <name> for none, and before them UNSEARCHED <path> <reason> for each
          folder or entry that could not be searched, and for the folder its bound stopped it at. Each path is
          relative to the working directory. It exits 1 when
          it printed an UNSEARCHED line, since what it found may not be all there is.
  report  Given --runs and the run list prepare printed, copies the report `finalize` recorded of each recorded run
          into the output directory beside the fixture the run list names for it, once its record names the review of
          that fixture's document and the record and report read as a pair, as review_records.validate_record_pair
          reads one, the report the bytes the record's digest names, and prints REPORT <copy> and RECORD <the record
          JSON beside the original> for each, in the order prepare published the runs. For a listed run it cannot
          report, as one whose review failed or that is not finalized, or one whose fixture or report is not what the
          run list says, it prints UNREPORTED <selector> <run directory> <reason> in its place and goes on. Given
          --fixture and --report instead, it does the same for that one fixture and report, failing with the reason.
          A copy is never written over anything already there; a regular file it can read already holding the same
          bytes is the earlier copy, and is reported again, and anything else, a symbolic link or junction included
          whatever it leads to, is refused. A copy is
          made whole or not at all: one that fails part way leaves no report.md, so the next call makes it. It is put in
          place by a hard link, or, on a file system with none, such as FAT or exFAT, by an empty report.md reserved
          under its name and then replaced by the whole copy, so a reader may meet an empty report.md until the copy
          lands. A copy a kill stops there leaves that empty report.md, which the next call refuses, saying it is empty
          and to delete it and run report again. Once the copy is in place, report.md is whole: a temporary
          copy beside it that cannot then be removed fails with a reason saying report.md is made and naming the copy
          left, and the next call reports report.md as the earlier copy.

Exit status:
  0  the command printed its facts
  1  a last line FAILED <reason>, from resolve, an UNSEARCHED line for what it could not search, or, from report,
     an UNREPORTED line for a run it could not report
  2  a usage error
  130  interrupted, as by Ctrl+C: a last line FAILED interrupted, naming after it each folder a build left

For a path, the head is the file as it is on disk, refused over the MAX_CHANGED_FILE_BYTES the snapshot reads of a
changed file. The base is the version committed at HEAD when the file lies in a git checkout and is committed there,
under the name git tracks it by, a spelling differing only in case taken for it only where opening that spelling gives
this file's own entry, as a file system that folds case does, never a second hard link, so the review covers the
uncommitted change; otherwise, or with `--base none`, the base has no such file and the whole document is reviewed.
Where git tracks such a spelling and whether it is this file cannot be told, as for a file with a second hard link or a
folder on the way that cannot be listed, the BASE none reason says so, in place of the file not being committed. A
failure git reports reading the commit or the file fails the build with git's reason.

A pull request is named as owner/repo#number or by its URL, and validated as review-prs validates its --pull selectors.
It is read as review-prs reads one, so a pull request closed without being merged fails, with `FAILED Pull request is
closed without being merged`, and an open or merged one is reviewed. Its changed files are read from GitHub, through
ejryan89-code-review-core's GitHubClient and with no checkout, and those the design reviewer reviews
(`reviewed_by_design`) are kept, or the one `--document` names. The listing is the review core's, `list_pull_files`, and
is refused as `prepare` refuses it: when it is shorter than the files the pull request changes, as GitHub's files API
cuts it, and when the pull request's head moved while it was read, before its pages or after them, or its base was
retargeted by the end of them. Each kept document's head is its blob at the pull request's head commit, and its base its
blob at the merge base GitHub diffs the pull request against, under its old path when it was renamed; a document the
pull request adds has no base, and one GitHub answers as a symbolic link or a submodule is skipped. The fixture's
pull.json names the real pull request, so the record's URL is its URL, and the commits; the pull request's title,
description, branch names, and comments are never read into it, so the only text from GitHub a reviewer reads is the
documents' own. Nothing is written to GitHub.

`--prior` names the record of the document's earlier review, so this one follows it: it judges each finding still open,
and numbers its version after it. A record is untrusted, since it may come from anywhere, so build judges it before it
writes anything, by ejryan89-code-review-core's `read_prior_records`, which bounds its size and checks every field, and
reads each version before it from beside it, refusing one that is missing, malformed, or not the version the next one
continues. Build then holds each to the document under review, by the one path its patches name and the title and
repository a build records: a record of another document, a new draft file or a moved one included, or of a review that
is not of one document, is refused, naming both. With a pull request `--prior` is given once for each document, and a
document git lists as renamed also follows a record of its old path. `--same-document` is the user's word that a
record's document is the one under review though it has another path, or was in another checkout or outside any: it
lifts that check alone, for every version, and each place it let through is printed. A file's record is still never a
pull request's document's, nor one pull request's another's, and the chain of versions is checked all the same. The new
review is filed under the earlier record's repository name, so the chain stays one. When that is not the name for where
the document is now, its head branch, `working tree of <repository>`, gives that name. With a pull request it needs
`--document`, so it speaks of one document. Two files outside a checkout that share a name are recorded alike, and so
are two at one path in checkouts whose folders share a name, so a record of one is taken for the other; the PRIOR line
names the record followed. The judged records are written into the fixture, in the folder `prior`, which pull.json's
`prior_record` names, so prepare follows what build judged, whatever becomes of the file named. What a record's findings
say is not checked: it reaches the reviewer as untrusted data, as every prior finding does.

A Word document or a PDF, a format `review_documents.document_format` names, is written to the fixture as its exact
bytes, so the fixture canary's snapshot extracts its text as it does a pull request's; one whose text would not be
extracted, or whose lines of text the change leaves as they were, labels aside, is refused here first. A Markdown,
plain-text, Word, or PDF document goes to the suite's design-review specialist, through a specialists manifest in the
fixture's base tree, and pull.json records its `--stage`, one of ejryan89-code-review-core's DOCUMENT_STAGES and review
by default, whose fixed sentence prepare puts in that specialist's prompt; any other text file goes to the generic
reviewer, and a stage given for one is refused. The default output is a new temporary directory, so nothing is
written to a checkout unless `--output` names a folder inside one; `--output` must name a new or empty directory, so
nothing already there is mixed with the review's files or replaced. A build that fails removes the folders it made:
each folder it made in the output directory, by its own make, which refuses a name already taken, whole with what it
holds, and then the folders it made for the output directory, the folder itself and those above it, each by os.rmdir,
so a folder another program or build wrote in stays. Each is removed only while the entry at its path is no link and
has the device and file number it had when made, so a folder or link put in its place stays; the FAILED line names
each one left, after the build's own reason. On a FAT, exFAT, or SMB
volume, macOS writes an AppleDouble `._<name>` sidecar beside each file and folder written there, which the fixture
canary's walk of the two trees leaves out (ejryan89-skill-core's `apple_double.is_sidecar`), so it is never a document.

`resolve` takes a file name alone, with no folder, drive, or colon in it, and finds the files a program opens under that
name: a file of that name in the working directory itself is the one found, and only otherwise is the tree below it
searched, through ejryan89-skill-core's `folder_walk`, so its rule is the walk's. A version-control folder (`.git`,
`.hg`, `.svn`), a dependency folder or its cache (`node_modules`, `.venv`, `venv`, `.tox`, `.nox`, `__pycache__`), build
output (`bin`, `obj`), Visual Studio's `.vs`, another checkout below the working directory (a clone, submodule, or
worktree), and a linked folder are not searched; nor is a hidden folder, one whose name starts with a dot, which holds a
tool's state or cache, such as `.pytest_cache` or `.idea`, rather than a draft named by its file name: the walk prunes
it, so nothing inside it is listed. A matching entry that is a link, not a plain file, is passed over, since it may lead
out of the tree, and one whose own metadata cannot be read is printed as UNSEARCHED, never taken for no file there.
Names are compared as the folder holding each file compares them, so `Design.md` is found for `design.md` only where
that folder folds case. A `.gitignore` is not read: a folder it ignores is searched unless the rule above skips it, so a
draft kept in an ignored folder is still found. A folder or entry the walk could not list or examine is printed as
UNSEARCHED, and so is a folder that holds a match and whose name holds a line break, a control character, or an
invisible character, which a line shows only as a space or an escape and so names another folder, or what the double
quotes `build` takes the path in do not keep, which a shell would run or read as another name (ejryan89-skill-core's
`pass_back_refusal`); its line says that it holds a match, and what to do. A single match found beside an UNSEARCHED
line is printed as a CANDIDATE, since what the line names may hold another. So the folders of every FOUND and CANDIDATE
path print and pass back as they are; the file's own name is the one the user gave.

The walk is bounded: it lists at most 10000 folders (RESOLVE_FOLDER_LIMIT), the working directory included, so a search
started in a large folder, such as a home folder, ends. Past the bound it stops and prints UNSEARCHED for the next
folder it would have listed, which, with every folder after it in the walk's order, was not searched, and a single match
found before it is printed as a CANDIDATE.

Every read of a path goes through ejryan89-skill-core's `tree_reader`, bound to the tree it reads, which judges the
path by its text and its links before touching it: the document build names, once its path is resolved, through a
reader bound to the folder holding it, a document over the size a review reads refused by its status, unread; the
checkout around it through one bound to that checkout, so a tracked spelling of its name whose link leads out of the
checkout is never followed to compare it; a path in a fixture through one bound to that fixture's tree, so one that a
link on its way leads out of is refused, `<path> is not a path a fixture can hold: <reason>` with the reader's reason,
before anything is written; and the working directory resolve searches through one bound to it, so a linked folder or
file leading out of it is never followed, not even to learn what it is. Deciding whether a path lies in its tree asks
the tree's own folders and the folders above it how they compare names, which lists them, as the reader's limits state;
the walk's bound counts none of those listings. The reads outside those trees by design are each stated in
TREE_READ_ALLOWED with why: the document path the user names and the checkout git names around it, resolved before a
reader is bound, the --output folder and the temporary folder the skill writes its own files in, an earlier review's
record and the versions beside it, and the fixture and the run folder report copies a report from; the run list report
--runs reads through ejryan89-code-review-core, which the policy does not see, is stated in the comment above that
table.
"""

from __future__ import annotations

import sys
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))
from console import INTERRUPTED_EXIT, INTERRUPTED_LINE, failed_line, run_main

import argparse
import contextlib
import dataclasses
import filecmp
import io
import os
import re
import shutil
import stat
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, override

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))

import file_presence
import json_reader
import json_writer
import private_folder
from atomic_file import TRACKED_FILE_MODE, create_bytes
from dotnet_solution import FileTooLarge
from double_quotes import QUOTE_BREAKS, pass_back_refusal
from flat_text import flat_text, prints_as_is, single_line
from folder_walk import BOUNDED, UNEXAMINED, UNLISTABLE, Walk, is_hidden
from git_client import GitClient, GitError, output_line
from github_client import GitHubError
from link_probe import is_plain_file
from name_lists import listed_names
from path_containment import resolved_path, within
from path_keys import name_key
from review_archive import record_paths
from review_batches import LISTED_RUN_HASH, load_run_list
from review_canary import FixtureError, read_prior_records, write_prior_records
from review_config import (
    LOCAL_OWNER,
    ConfigurationError,
    refuse_pi,
    repository_folders,
    validate_repository_identity,
)
from review_documents import ExtractionRefused, document_format, extract, reviewed_by_design, unlabeled
from review_github import GitHubClient, NotOneFile
from review_io import PersistenceError, working_path
from review_operation import ReviewOperationError, parse_pull_selector, pull_selector
from review_records import (
    RecordError,
    ReviewRecord,
    another_review,
    artifact_hashes,
    sha256_text,
    validate_record_pair,
)
from review_run import PipelineError
from review_runtime import (
    DEFAULT_DOCUMENT_STAGE,
    DOCUMENT_STAGES,
    HELD_TEXT_FOLDER,
    MAX_CHANGED_FILE_BYTES,
    PathRoom,
    blob_matches,
    is_binary,
    path_room,
    unsafe_path_reason,
)
from review_specialists import reviewable_path
from tree_reader import TreeReader, TreeRefused

ROUTED_KINDS = "a Markdown, plain-text, Word, or PDF document"
# Where the fixture keeps its specialists manifest, in both trees, so the manifest is never part of the change.
MANIFEST_PATH = ".review-document/specialists.json"
FINDING_CATEGORIES = ["requirement-gap", "alternative-unstated", "risk", "open-question", "inconsistency", "rollout"]
# The fixture's repository for a file outside a checkout, under the local owner review_config owns.
LOOSE_REPOSITORY = f"{LOCAL_OWNER}/document"
# The number of a local review, whose pull.json needs one.
LOCAL_NUMBER = 1
REPORT_NAME = "report.md"
# The folder of a fixture that holds the earlier review's records, as read_prior_records reads them, which pull.json's
# `prior_record` names a file of.
PRIOR_FOLDER = "prior"
# What an UNSEARCHED line says of a folder no FOUND or CANDIDATE line can name, after why.
HELD_MATCH = "it holds a match, so rename it, or review a copy of the document in another folder"
# The most folders `resolve` lists, the working directory included, before it stops and says where.
RESOLVE_FOLDER_LIMIT = 10_000
# What a double-quoted argument does not keep as it is in Bash or PowerShell, so an output directory whose path holds
# one cannot be named in the PREPARE_ARGUMENTS line: each of skill-core's QUOTE_BREAKS, and a backslash, which Bash
# reads inside double quotes as an escape before some characters. A line break and every other control character
# are refused beside it in refuse_unquotable, by its line check and prints_as_is.
UNQUOTABLE = frozenset(QUOTE_BREAKS) | {"\\"}
# The fields of a fixture's pull.json a record keeps under its pull_request, which together name the reviewed document.
REVIEWED_FIELDS = ("number", "title", "base_ref", "head_ref")


LINE_SPLIT_ALLOWED = {
    "refuse_unquotable": (
        "refuses a folder name holding any character str.splitlines breaks at, which is stricter than either shell's "
        "line end: such a name would break the line that quotes it somewhere"
    ),
}

# The reads outside a tree a reader is bound to, each with why it lies outside: the module states which reads are
# bound to which tree.
TREE_READ_ALLOWED = {
    "report_runs": (
        "reads the run list prepare printed through ejryan89-code-review-core's review_batches.load_run_list: the "
        "pipeline's own state in the run folder, outside every tree the skill examines",
        ("report_command",),
    ),
    "given_path": (
        "resolves, its links followed, the document path the user names and the checkout git names around it, before "
        "a reader is bound to either, since each chooses the tree a reader is then bound to",
        ("build", "locate"),
    ),
    "read_prior": (
        "resolves and reads, through ejryan89-code-review-core's read_prior_records, the record of an earlier review "
        "the user names and the versions beside it: the pipeline's own output, wherever the user keeps it, outside "
        "every tree the skill examines, and judged whole before any of it is used",
        ("build", "read_pull_priors"),
    ),
    "_is_a_path": (
        "whether anything is at the path build is given, before it is read as a document's path or a pull request's "
        "selector, so before any tree is chosen",
        ("pull_reference",),
    ),
    "output_directory": (
        "judges the --output folder the user names for the skill's own files new or empty before anything is written: "
        "the skill's own output, wherever the user puts it",
        ("build", "build_pull"),
    ),
    "output_root": (
        "resolves the new temporary folder the skill makes for its own files under the private temporary directory: "
        "the skill's own output",
        ("build", "build_pull"),
    ),
    "report": (
        "the fixture build wrote, which --fixture or the run list names, and the report finalize recorded in the run "
        "folder under the home, each read where it is named, to copy the report beside the fixture: the skill's own "
        "output and the pipeline's, no tree the skill examines",
        ("listed_report", "report_command"),
    ),
    "_is_file": (
        "whether a fixture's pull.json, a recorded report, or its record is a file: the files report copies",
        ("report",),
    ),
    "json_object": (
        "a fixture's pull.json or a recorded report's record, which report compares: the files it copies",
        ("refuse_other_review",),
    ),
    "earlier_copy": (
        "compares a report.md beside the fixture with the recorded report it would copy there",
        ("report",),
    ),
    "is_empty_file": (
        "whether a report.md beside the fixture is the empty reservation a stopped copy left",
        ("report",),
    ),
    "folded": (
        "name_key given no folder folds a name as text, composed and case-folded fully, and asks no folder; the policy "
        "counts every call of it, since given a folder it asks that folder how it compares names",
        ("resolve", "resolve.wanted"),
    ),
}


class DocumentError(ValueError):
    pass


@dataclass(frozen=True)
class Base:
    """What the document is compared with: its committed bytes at `commit`, or nothing, for `reason`."""

    content: bytes | None
    commit: str | None
    reason: str


@dataclass(frozen=True)
class Location:
    """Where the document is: its path in the fixture, and the checkout holding it, if any, and why a spelling git
    tracks differing only in case could not be told to be this file, when one could not."""

    relative: str
    checkout: Path | None
    untold: str | None = None


@dataclass(frozen=True)
class Pull:
    """The pull request whose documents are reviewed, by the commits its documents are read at: the merge base GitHub
    diffs it against, and its head."""

    repository: str
    number: int
    base: str
    head: str


@dataclass(frozen=True)
class Change:
    """A file a pull request changes, as its file listing names it."""

    path: str
    status: str
    previous: str | None  # the path it had at the base, for a renamed or copied file


@dataclass(frozen=True)
class Document:
    """A document a fixture holds: its path, its head's bytes, its format, and its base."""

    relative: str
    content: bytes
    form: str | None
    base: Base


@dataclass(frozen=True)
class Reviewed:
    """The document a review is of: its path, and the repository and number it is reviewed under, a local one's own
    place even when its record is kept under the name of an earlier review's."""

    relative: str
    repository: str
    number: int

    @property
    def selector(self) -> str | None:
        """The pull request the document is of, or None for one reviewed from its path on disk."""
        return None if self.repository.split("/")[0] == LOCAL_OWNER else f"{self.repository}#{self.number}"

    def head_ref(self, filed: str) -> str:
        """The head branch a local review is recorded with, which names where the document is at this review when the
        record is filed under another name, `filed`."""
        return WORKING_TREE if self.repository == filed.lower() else f"{MOVED}{self.repository}"

    def title(self, *, whole: bool) -> str:
        """The title the review is recorded under, which `reviewed_document` knows its record by."""
        if self.selector is None:
            return f"Review of {self.relative}: " + ("the whole document" if whole else "the uncommitted change")
        return f"Review of {self.relative} in {self.selector}: " + ("the whole document" if whole else "its change")

    @override
    def __str__(self) -> str:
        if self.selector is not None:
            return f"{self.relative} in {self.selector}"
        if self.repository == LOOSE_REPOSITORY:
            return f"{self.relative} outside a checkout"
        return f"{self.relative} in the checkout {self.repository.split('/')[1]}"


# The head branch of a local review, and how it opens when the record is filed under another place than the document's.
WORKING_TREE = "working tree"
MOVED = f"{WORKING_TREE} of "

# What a refusal says of --same-document: whose it is to say, since its place is all that tells two documents apart.
SAME_DOCUMENT = "pass --same-document only when the user says they are the same document"
SAME_DOCUMENT_OF_PULL = (
    "pass --same-document, with --document, only when the user says the document it names is the one the record reviews"
)


@dataclass(frozen=True)
class Prior:
    """The earlier review a build was given: its record's path, its links followed, its records, oldest first, as
    `read_prior_records` reads them, and the document each of them reviewed."""

    path: Path
    records: list[ReviewRecord]
    documents: list[Reviewed]

    @property
    def latest(self) -> Reviewed:
        return self.documents[-1]

    def refuse_other(self, document: Reviewed, previous: str | None = None, *, same: bool = False) -> None:
        """Refuse the record, naming both documents, unless it and every version before it reviewed `document`, where
        it is or by `previous`, the path git lists it as renamed from, or, with `same`, anywhere of the same kind: a
        file on disk, or a document of the same pull request."""
        names = {document.relative, previous}
        for record, reviewed in zip(self.records, self.documents, strict=True):
            refused = f"The prior record {self.named(record)} reviews {reviewed}, not {document}"
            if reviewed.selector != document.selector:
                raise DocumentError(refused)
            if not same and (reviewed.relative not in names or reviewed.repository != document.repository):
                raise DocumentError(f"{refused}; {SAME_DOCUMENT}")

    def named(self, record: ReviewRecord) -> Path:
        """Where `record` was read from: the path given, or a version before it from beside that."""
        return self.path if record is self.records[-1] else beside(self.path, record)

    def lines(self, document: Reviewed, previous: str | None = None) -> list[str]:
        """The lines that say `document` follows this review, that it read `document` by `previous`, the path git lists
        it as renamed from, when it did, and each other place a version read it in, which the user vouched for."""
        lines = [f"PRIOR v{self.records[-1]['review']['version']} {self.path}"]
        if self.latest.relative == previous:
            lines.append(f"RENAMED_FROM {previous}")
        known = {document, dataclasses.replace(document, relative=previous or document.relative)}
        return [*lines, *(f"SAME_DOCUMENT {other}" for other in dict.fromkeys(self.documents) if other not in known)]


def beside(path: Path, record: ReviewRecord) -> Path:
    """Where `read_prior_records` reads `record`, a version before the one at `path`."""
    return record_paths(path.parent, record["review"]["version"])[0]


def reviewed_place(filed: str, pull: Mapping[str, Any]) -> str | None:
    """The repository of the document a record filed under `filed` reviewed: that one, or, when its head branch names
    another, the local one it names. None for a local record no build writes."""
    if filed.split("/")[0] != LOCAL_OWNER:
        return filed
    head = pull.get("head_ref") or ""
    place = filed if not head.startswith(MOVED) else validate_repository_identity(head.removeprefix(MOVED))
    return place if pull["number"] == LOCAL_NUMBER and place.split("/")[0] == LOCAL_OWNER else None


def reviewed_document(record: ReviewRecord, path: Path) -> Reviewed:
    """The document `record`, read from `path`, is the review of: the one file its patches name, once its title is the
    one a build gives that document's review. Refused for a record of any other review, such as review-prs makes."""
    patches = record["review"].get("patches")
    if patches is None:
        raise DocumentError(
            f"The prior record {path} does not say which document it reviewed: it was written before reviews recorded "
            "the files they read"
        )
    pull, filed = record["pull_request"], record["repository"].lower()
    try:
        # The new review is filed under the record's name, so one the archive could not hold is refused here.
        repository_folders(filed)
        place = reviewed_place(filed, pull)
    except ConfigurationError as exc:
        raise DocumentError(f"The prior record {path} cannot be followed: {exc}") from exc
    for relative in patches if len(patches) == 1 else ():
        if place is None or reviewable_path(relative) is None:
            break  # No build reviews such a path, and one holding a line break would forge a printed line.
        reviewed = Reviewed(relative, place, pull["number"])
        if pull["title"] in {reviewed.title(whole=True), reviewed.title(whole=False)}:
            return reviewed
    raise DocumentError(f"The prior record {path} is not a review of one document, as review-document records one")


def read_prior(path: Path) -> Prior:
    """The earlier review at `path`, a record the user names, with every version before it, each judged by the review
    core's own reader before any of it is used."""
    path = resolved_path(path)
    try:
        records = read_prior_records(path)
    except FixtureError as exc:
        raise DocumentError(str(exc)) from exc
    documents = [reviewed_document(record, beside(path, record)) for record in records[:-1]]
    return Prior(path, records, [*documents, reviewed_document(records[-1], path)])


def over_limit(name: str) -> DocumentError:
    """The refusal of a document over the size the snapshot reads of a changed file, which it would leave out."""
    return DocumentError(f"{name} is over the {MAX_CHANGED_FILE_BYTES // (1024 * 1024)} MiB a review reads")


def given_path(path: str | Path) -> Path:
    """`path`, a path the user names or the checkout git names, made absolute with its links followed, as
    TREE_READ_ALLOWED states, so a reader bound to the folder it names judges no link on its way again."""
    return resolved_path(path)


def document_bytes(path: Path, form: str | None) -> bytes:
    """The document's bytes at `path`, already resolved, as `checked_content` keeps them, read through a reader bound
    to the folder holding it. Refused when it is not a file or is over the size a review reads, which the read judges
    on its status before it opens the file and on the bytes it reads, at most one past that size. A path with nothing
    at it is refused as missing, something else as not a file, and one a stat cannot examine with the stat's reason."""
    reader = TreeReader(path.parent)
    if reason := reader.missing_reason(path):
        raise DocumentError(f"{path} {reason}")
    try:
        content = reader.contents(path, maximum_bytes=MAX_CHANGED_FILE_BYTES)
    except FileTooLarge:
        raise over_limit(str(path)) from None
    return checked_content(str(path), content, form)


def checked_content(name: str, content: bytes, form: str | None) -> bytes:
    """A document's bytes: a text file's with its line endings as LF, or a Word document's or a PDF's exactly, once
    its text extracts to something to review. Refused, naming the document as `name`, when it is empty, binary, or a
    document whose text is not extracted."""
    if not content.strip():
        raise DocumentError(f"{name} is empty")
    if form is not None:
        if not document_text(name, form, content).strip():
            raise DocumentError(f"{name} holds no text to review")
        return content
    if is_binary(content):
        raise DocumentError(f"{name} is not a text file, a Word document, or a PDF")
    return normalized(content)


def document_text(name: str, form: str, content: bytes) -> bytes:
    """A document's text as the snapshot extracts it, refused for the reason the snapshot would give."""
    try:
        return extract(form, content)
    except ExtractionRefused as exc:
        raise DocumentError(f"{name} is a document whose text could not be extracted: {exc}") from exc


def normalized(content: bytes) -> bytes:
    """Line endings as LF, so a checkout that converts them on checkout never makes every line a change."""
    return content.replace(b"\r\n", b"\n")


def locate(path: Path, git: GitClient) -> Location:
    """The document's path in its checkout, as git tracks it, or its file name with no checkout. A path through the
    checkout's `.git` folder is refused in any spelling the checkout's file system takes for it, so `.GIT` is refused
    where the checkout folds case. The checkout is read through a reader bound to it."""
    try:
        top = git.rev_parse_path("--show-toplevel", directory=path.parent)
    except GitError as exc:
        raise DocumentError(f"git could not read the checkout around {path}: {exc}") from exc
    if top is None:
        return Location(path.name, None)
    checkout = given_path(top)
    reader = TreeReader(checkout)
    relative = PurePosixPath(*path.relative_to(checkout).parts)
    if reader.key(checkout / relative.parts[0]) == reader.key(checkout / ".git"):
        raise DocumentError(f"{path} is inside the checkout's .git folder")
    name, untold = tracked_name(relative.as_posix(), reader, git)
    return Location(name, checkout, untold)


def untold_reason(reader: TreeReader, entry: Path, part: str, name: str) -> str | None:
    """Why opening `part`, a spelling of `entry`'s name in another case, cannot be told to give `entry`, once
    `reader.opens_as` has answered that it does not: the folder lists one entry for both spellings, and the file has
    a second hard link, which a folder that folds case shows under both spellings as a folder that keeps case shows
    two links. None when the folder lists each spelling as an entry of its own, or nothing is there under `part`:
    the tracked spelling is another file, or none. A listing or a status that fails raises its error."""
    listed = {item.name for item in reader.listing(entry.parent)}
    if part in listed and entry.name in listed:
        return None
    try:
        there = reader.status(entry.parent / part)
    except FileNotFoundError:
        return None
    here = reader.status(entry)
    if os.path.samestat(here, there) and not stat.S_ISDIR(here.st_mode) and here.st_nlink > 1:
        return f"git tracks {name}, and this file has a second hard link, so whether that is this file cannot be told"
    return None


def tracked_spelling(reader: TreeReader, relative: str, name: str) -> tuple[bool, str | None]:
    """Whether opening `name`, a tracked spelling of `relative` differing only in case, in the checkout gives the entry
    at `relative`, each folder on the way and the file asked through `reader.opens_as` how its file system compares
    names: a folder that folds case finds one entry under both spellings, while one that keeps case lists each as its
    own, so a second hard link spelled in another case is never taken for the tracked name. When it does not, the
    reason it cannot be told (`untold_reason`), or that a folder on the way cannot be listed or examined, as one the
    reader refuses; None for a spelling that is another entry, or of another depth."""
    given, tracked = PurePosixPath(relative).parts, PurePosixPath(name).parts
    if len(given) != len(tracked):
        return False, None
    try:
        for index, part in enumerate(tracked):
            entry = reader.tree.joinpath(*given[: index + 1])
            if not reader.opens_as(entry, part):
                return False, untold_reason(reader, entry, part, name)
    except OSError as exc:
        return False, f"git tracks {name}, and whether that is this file cannot be told: {exc.strerror or exc}"
    return True, None


def tracked_name(relative: str, reader: TreeReader, git: GitClient) -> tuple[str, str | None]:
    """The name git tracks the file at `relative` in the checkout by: `relative` itself, or the one spelling of it,
    differing only in case, that opens as the same entry where the checkout's file system folds case
    (`tracked_spelling`), as such a file system leaves a file renamed only by case. `relative` when git tracks neither,
    and where the file system keeps case, since there a tracked spelling in another case is another file, even a hard
    link to this one; with it, the reason a tracked spelling could not be told to be this file, when one could not,
    which the base then gives in place of the file not being committed. Each spelling is looked at through `reader`,
    bound to the checkout, so a tracked link leading out of it is never followed to compare it."""
    checkout = reader.tree
    listed = git.output(["ls-files", "-z", "--full-name", "--", f":(icase,literal){relative}"], directory=checkout)
    names = [name for name in listed.split("\0") if name]
    if relative in names:
        return relative, None
    same: list[str] = []
    untold: list[str] = []
    for name in names:
        found, reason = tracked_spelling(reader, relative, name)
        if found:
            same.append(name)
        elif reason is not None:
            untold.append(reason)
    if len(same) > 1:
        raise DocumentError(
            f"{relative} is tracked under several names that differ only in case: {listed_names(same, line=str)}"
        )
    if same:
        return same[0], None
    return relative, untold[0] if untold else None


def git_failure(exc: GitError, doing: str) -> GitError:
    """A git command's failure, keeping its class, exit code, and git's whole stderr, said as what could not be done."""
    return GitError(f"git could not {doing}: {exc}", kind=exc.kind, returncode=exc.returncode, stderr=exc.stderr)


def unborn(checkout: Path, git: GitClient) -> bool:
    """Whether HEAD names a branch that has no commit yet, as before a checkout's first commit. A detached HEAD is
    none; any git failure raises GitError."""
    branch = git.quiet_output(["symbolic-ref", "--quiet", "HEAD"], directory=checkout)
    return branch is not None and git.commit_of(output_line(branch), directory=checkout) is None


def committed_blob(commit: str, relative: str, checkout: Path, git: GitClient) -> str | None:
    """The id of the file `relative` names in `commit`, or None when the commit holds no file there."""
    listed = git.output(["ls-tree", "-z", commit, "--", f":(literal){relative}"], directory=checkout)
    for entry in listed.split("\0"):
        info, _, name = entry.partition("\t")
        fields = info.split()
        if name == relative and len(fields) == 3 and fields[1] == "blob":
            return fields[2]
    return None


def committed_base(
    relative: str, checkout: Path, git: GitClient, *, text: bool, missing: str = "the file is not committed"
) -> Base:
    """The document as committed at HEAD, a text file's with its line endings as LF, or no base when the checkout has
    no commit yet or HEAD holds no file at `relative`, for the reason `missing` gives. Any other failure to read either
    fails with git's reason."""
    try:
        commit = git.commit_of("HEAD", directory=checkout)
    except GitError as exc:
        raise git_failure(exc, "read the checkout's HEAD commit") from exc
    if commit is None:
        if unborn(checkout, git):
            return Base(None, None, "the checkout has no commit yet")
        raise GitError("git could not read the checkout's HEAD commit: HEAD names no commit the repository holds")
    blob_id = committed_blob(commit, relative, checkout, git)
    if blob_id is None:
        return Base(None, None, missing)
    try:
        content = git.file_at(commit, relative, directory=checkout)
    except GitError as exc:
        raise git_failure(exc, f"read {relative} as committed at {commit}") from exc
    if content is None:
        raise GitError(f"git could not read {relative} as committed at {commit}: it lists blob {blob_id} there")
    return Base(normalized(content) if text else content, commit, "committed")


def choose_base(requested: str | None, location: Location, git: GitClient, *, text: bool) -> Base:
    if requested == "none":
        return Base(None, None, "the whole document was asked for")
    if location.checkout is None:
        if requested == "committed":
            raise DocumentError("--base committed needs a file inside a git checkout")
        return Base(None, None, "the file is outside any git checkout")
    missing = location.untold or "the file is not committed"
    base = committed_base(location.relative, location.checkout, git, text=text, missing=missing)
    if requested == "committed" and base.content is None:
        raise DocumentError(f"--base committed has nothing to compare with: {base.reason}")
    return base


def repository_name(location: Location) -> str:
    """The fixture's owner/repo: the checkout's folder name, kept to the characters one allows."""
    if location.checkout is None:
        return LOOSE_REPOSITORY
    name = re.sub(r"[^A-Za-z0-9_.-]", "-", location.checkout.name).lstrip("_.-")[:100]
    return f"{LOCAL_OWNER}/{name}" if name else LOOSE_REPOSITORY


def specialists_manifest(relative: str) -> dict[str, Any]:
    """A manifest that routes exactly the document to the suite's design-review specialist. It asks for no
    agent-delegation, so a runtime whose reviewers stay inline reviews it inline."""
    return {
        "schema_version": 2,
        "id": "review-document",
        "protocol_version": 1,
        "kind": "specialists",
        "supports": ["initial", "re-review"],
        "required_capabilities": ["read-diff", "write-result"],
        "resources": [],
        "specialists": [
            {
                "id": "design-review",
                "category": "Design",
                "profile": "suite:design-review",
                "include": [f"^{re.escape(relative)}$"],
                "exclude": [],
                "resources": [],
                "when": None,
            }
        ],
        "conditions": {},
        "finding_categories": [*FINDING_CATEGORIES, "other"],
        "fallback_finding_category": "other",
    }


def same_text(form: str, base: bytes, head: bytes) -> bool:
    """Whether a document's committed version extracts to the lines of text its version on disk does, their labels
    aside, as the diff matches them: an edit that only renumbers the same lines, such as an inserted empty paragraph,
    leaves the diff no hunk to review. A base whose text is not extracted is never the same: the review then reads the
    whole head, and its report says why."""
    try:
        return unlabeled(extract(form, base).decode("utf-8")) == unlabeled(extract(form, head).decode("utf-8"))
    except ExtractionRefused:
        return False


def refuse_path(relative: str, room: PathRoom) -> None:
    """Refuse a path the snapshot's unsafe-path rules refuse in `room`, naming the rule, since the snapshot made from
    the fixture would leave the document out, and a name Windows reads as a drive or a device is never written."""
    reason = unsafe_path_reason(relative, room)
    if reason is not None:
        raise DocumentError(f"{relative} is not a path a fixture can hold: {reason}")


def fixture_target(root: Path, relative: str) -> Path:
    """Where the fixture tree at `root` holds `relative`, refused before anything is written when the snapshot's
    path rules refuse it in the room `root` leaves, or when a reader bound to `root` refuses it: as landing outside
    the fixture when its text leaves `root`, and with the reader's reason when a link on its way leads out of `root`
    or a name on its way cannot be examined, judged with nothing outside `root` followed."""
    refuse_path(relative, path_room(root))
    target = root.joinpath(*PurePosixPath(relative).parts)
    if not within(target, root):
        raise DocumentError(f"{relative} is not a path a fixture can hold: it lands outside the fixture")
    if (refused := TreeReader(root).refusal(target)) is not None:
        raise DocumentError(f"{relative} is not a path a fixture can hold: {refused}")
    return target


def write_file(root: Path, relative: str, content: bytes) -> None:
    target = fixture_target(root, relative)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)


def refuse_unquotable(directory: Path) -> None:
    """Refuse an output directory the PREPARE_ARGUMENTS line cannot name each fixture in as a double-quoted argument
    both shells keep as it is, printed as it is (`prints_as_is`)."""
    text = directory.as_posix()
    held = sorted({character for character in text if character in UNQUOTABLE})
    if held or len(text.splitlines()) != 1:
        named = " ".join(held) if held else "a line break"
        raise DocumentError(
            f"{flat_text(text)} holds {named}, which a quoted argument does not keep; name another --output"
        )
    if not prints_as_is(text):
        raise DocumentError(
            f"{flat_text(text)} holds a character a line shows only as a space or an escape, or ends in whitespace a "
            "line drops, so the PREPARE_ARGUMENTS line would name another folder; name another --output"
        )


def prepare_arguments(fixtures: list[Path]) -> str:
    """The line naming the arguments prepare takes after --host to review every fixture, as the skill passes them."""
    named = " ".join(f'--fixture "{fixture.as_posix()}"' for fixture in fixtures)
    return f"PREPARE_ARGUMENTS --canary {named}"


def output_directory(output: Path | None) -> Path | None:
    """The explicit output directory, checked before anything is read or written, or None for a new temporary one.
    One inside a skills directory is refused, since a file left there makes the deployer skip that skill, and so is one
    that exists and is not empty, as `file_presence.listed` reads it, so nothing the user keeps there is mixed with the
    review's files or replaced, and one whose path a quoted argument does not keep, or that cannot be looked at, so it
    is never taken for new."""
    if output is None:
        return None
    # The name as given is judged first: Windows refuses a stat of a name holding `"`, which the walk below would
    # report as a directory it cannot tell about rather than as the name the PREPARE_ARGUMENTS line cannot quote.
    refuse_unquotable(output)
    given = working_path(output, "review-document-", "")
    # Resolving takes a link to nothing on the path to the place it leads to, which the fixture's folders would make.
    try:
        linked = file_presence.link_to_nothing_on(given)
    except OSError as exc:
        raise DocumentError(f"cannot tell whether {given} is a new or empty directory: {exc.strerror or exc}") from exc
    if linked is not None:
        raise DocumentError(f"{given} goes through {linked}, a link to nothing; name a new or empty directory")
    directory = resolved_path(given)
    refuse_unquotable(directory)
    try:
        taken = file_presence.is_occupied(directory) and (
            not file_presence.is_directory(directory, other_is_absent=True) or file_presence.listed(directory)
        )
    except OSError as exc:
        raise DocumentError(
            f"cannot tell whether {directory} is a new or empty directory: {exc.strerror or exc}"
        ) from exc
    if taken:
        raise DocumentError(f"{directory} exists and is not an empty directory; name a new or empty directory")
    return directory


def refuse_unchanged(document: Document, change: str, where: str = "") -> None:
    """Refuse a document whose base is its head, or, for a Word document or a PDF, whose base extracts to the same
    lines of text. `change` names the change looked for, and `where` where it was looked for."""
    base, content, form = document.base.content, document.content, document.form
    if base == content:
        raise DocumentError(
            f"{document.relative} has no {change}{where}; pass --base none to review the whole document"
        )
    if form is not None and base is not None and same_text(form, base, content):
        raise DocumentError(
            f"{document.relative} has no {change} to its text{where}, only to formatting, layout, images, or parts "
            "whose text is not extracted; pass --base none to review the whole document"
        )


def refuse_unreviewable(relative: str) -> None:
    """Refuse a path the pipeline gives no reviewer, by its own rule: one holding a control character or any line
    break Python splits a line at, which would also break the printed DOCUMENT line, a backslash, or an absolute,
    empty, `.`, or `..` segment."""
    if reviewable_path(relative) is None:
        raise DocumentError(f"{relative} is not a path a fixture can hold")


def refuse_reserved(relative: str) -> None:
    """Refuse a path in a folder the review keeps for itself, in any case, since a case-insensitive file system
    merges the spellings: the fixture's manifest folder, and the folder where the snapshot holds a document's
    extracted text, which no repository path may be in."""
    folder = relative.split("/", 1)[0].casefold()
    if folder == MANIFEST_PATH.split("/")[0]:
        raise DocumentError(f"{relative} is where the fixture keeps its reviewer manifest")
    if folder == HELD_TEXT_FOLDER:
        raise DocumentError(f"{relative} is where the source snapshot keeps a document's extracted text")


def refuse_unwritable(fixture: Path, relative: str) -> None:
    """Refuse a document the fixture at `fixture` cannot hold, by its path in the room the fixture's folder leaves
    it and by the reviewer manifest's, before anything of the fixture is written."""
    fixture_target(fixture / "head", relative)
    if reviewed_by_design(relative):
        fixture_target(fixture / "head", MANIFEST_PATH)


def _json_file(value: object) -> bytes:
    """A fixture's JSON file as json_writer writes one, two-space indented with a newline."""
    return (json_writer.dumps(value, indent=2) + "\n").encode("utf-8")


def write_fixture(
    fixture: Path,
    document: Document,
    pull: dict[str, Any],
    stage: str | None,
    prior: Prior | None = None,
    followed: Sequence[str] = (),
) -> list[str]:
    """Write the one-file fixture of `document` at `fixture`, around the pull request `pull` describes, and return
    the lines that name it, the lines `followed` among them. A document the design reviewer reviews is recorded at
    `stage`, review by default. The records of `prior`, the review it follows, are written into the fixture as they
    were judged, so prepare never reads the file the user named, which may have changed since."""
    relative, base = document.relative, document.base
    design = reviewed_by_design(relative)
    refuse_unwritable(fixture, relative)
    pull = {"schema_version": 1, **pull, "threads": []}
    if design:
        pull["manifest_path"] = MANIFEST_PATH
        pull["document_stage"] = stage or DEFAULT_DOCUMENT_STAGE
    if prior is not None:
        latest = record_paths(Path(PRIOR_FOLDER), prior.records[-1]["review"]["version"])[0]
        pull["prior_record"] = latest.as_posix()
    # Each JSON file is made before anything of the fixture is written, so a value the JSON writer refuses, such as
    # a path holding a lone surrogate, leaves no fixture behind.
    try:
        manifest = _json_file(specialists_manifest(relative)) if design else None
        pull_file = _json_file(pull)
    except json_writer.JsonWriteRefused as exc:
        raise DocumentError(f"{relative} cannot be held in a fixture: {exc}") from exc
    for tree in ("base", "head"):
        (fixture / tree).mkdir(parents=True)
    if base.content is not None:
        write_file(fixture / "base", relative, base.content)
    write_file(fixture / "head", relative, document.content)
    if manifest is not None:
        for tree in ("base", "head"):
            write_file(fixture / tree, MANIFEST_PATH, manifest)
    if prior is not None:
        write_prior_records(fixture / PRIOR_FOLDER, prior.records)
    write_file(fixture, "pull.json", pull_file)
    return [
        f"DOCUMENT {relative}",
        f"BASE committed {base.commit}" if base.commit else f"BASE none {base.reason}",
        f"ROUTE {'design-review' if design else 'generic'}",
        *followed,
        f"FIXTURE {fixture}",
        f"OUTPUT {fixture.parent}",
    ]


@dataclass(frozen=True)
class Made:
    """A folder a build made, at `path`, and the device and file number it had when made, so a folder put in its
    place since, by a rename or a removal and a new make, is never taken for it."""

    path: Path
    identity: tuple[int, int] | None


def folder_number(path: Path) -> tuple[int, int] | None:
    """The device and file number of the folder at `path`, read through a tree reader bound to the folder holding it,
    or None when a link or junction stands there, which is never a folder a build made."""
    reader = TreeReader(path.parent)
    if reader.is_link(path):
        return None
    status = reader.status(path)
    return status.st_dev, status.st_ino


def made_now(path: Path) -> Made:
    """The folder at `path`, which a build has just made, as what it is (`folder_number`); one a link stands in for
    by then is never removed. When it cannot be examined, the error is raised naming it as left, since it cannot be
    told to be the folder made."""
    try:
        return Made(path, folder_number(path))
    except OSError as exc:
        exc.add_note(f"left {path}, which could not be examined once made: {exc.strerror or exc}")
        raise


def make_folder(path: Path) -> Made:
    """Make the folder `path`, refusing one already there, and record what it is (`made_now`)."""
    path.mkdir()
    return made_now(path)


def left_behind(made: Made, *, whole: bool) -> list[str]:
    """Remove `made`, a folder a build made, while the entry at its path is still that folder: `whole`, with all it
    holds, as one made by the build's own make in the output directory; otherwise by os.rmdir, which refuses one that
    holds anything. Name it as left behind, with the reason, when it is another entry now or could not be removed."""
    try:
        current = folder_number(made.path)
        if current is None or current != made.identity:
            return [f"left {made.path}, which is no longer the folder this build made"]
        if whole:
            shutil.rmtree(made.path)
        else:
            made.path.rmdir()
    except OSError as exc:
        return [f"left {made.path}, which could not be removed: {exc.strerror or exc}"]
    return []


def unmake(folders: list[Made]) -> list[str]:
    """Remove each of `folders`, which a build made, deepest first, by os.rmdir, which refuses a folder that holds
    anything, so a folder another program wrote in stays; each one left is named, with the reason."""
    return [line for folder in reversed(folders) for line in left_behind(folder, whole=False)]


def made_folders(directory: Path) -> list[Made]:
    """Make `directory` and each folder above it that is not there yet, and return the folders made, topmost first,
    or none when `directory` is there already. Each folder is asked by making it, so one that is there is never taken
    for one made. Any other error of a make is raised, as is a missing anchor, such as a drive no volume holds, once
    the folders made before it are removed again (`unmake`), each one left named on the error."""
    pending: list[Path] = []
    made: list[Made] = []
    folder = directory
    try:
        while True:
            try:
                made.append(make_folder(folder))
            except FileExistsError:
                if not pending:
                    return []
                break
            except FileNotFoundError:
                if folder.parent == folder:
                    raise
                pending.append(folder)
                folder = folder.parent
                continue
            break
        # extend appends each folder as it is made, so one made before a make that fails is in `made` to remove.
        made.extend(make_folder(below) for below in reversed(pending))
    except BaseException as exc:
        for line in unmake(made):
            exc.add_note(line)
        raise
    return made


@dataclass
class Output:
    """Where a build writes its fixtures: `root`, and each entry this build made there by its own make, which refuses
    a name already taken, so a failed build removes what it made and nothing another program or build put there."""

    root: Path
    entries: list[Made] = dataclasses.field(default_factory=list)

    def folder(self, name: str) -> Path:
        """Make the folder `name` in the root, as this build's own, refusing it when it is there already."""
        made = make_folder(self.root / name)
        self.entries.append(made)
        return made.path


@contextlib.contextmanager
def output_root(directory: Path | None) -> Iterator[Output]:
    """The output directory, or a new temporary one, left as the build found it when the build fails inside it: each
    entry the build made there (`Output.folder`) is removed whole, then each folder it made for the directory, the
    temporary one, or an --output folder and the folders above it (`made_folders`), deepest first, by os.rmdir, so a
    folder another program or build wrote in stays. Each is removed only while the entry at its path is the folder
    the build made (`left_behind`). Each one left is named on the build's failure, which is raised."""
    if directory is not None:
        made = made_folders(directory)
        root = directory
    else:
        root = resolved_path(tempfile.mkdtemp(prefix="review-document-", dir=private_folder.temporary_directory()))
        made = [made_now(root)]
    output = Output(root)
    try:
        if directory is None:
            refuse_unquotable(root)
        yield output
    except BaseException as exc:
        left = [line for entry in reversed(output.entries) for line in left_behind(entry, whole=True)]
        for line in [*left, *unmake(made)]:
            exc.add_note(line)
        raise


def refuse_stage(relative: str, stage: str | None) -> None:
    """Refuse a stage for a file the generic reviewer reviews, which has no document stage."""
    if stage is not None and not reviewed_by_design(relative):
        raise DocumentError(
            f"--stage applies to {ROUTED_KINDS}, which the design-review specialist reviews; {relative} goes to the "
            "generic reviewer"
        )


def build(
    path: Path,
    requested: str | None,
    output: Path | None,
    git: GitClient,
    stage: str | None = None,
    priors: Sequence[Path] = (),
    *,
    same: bool = False,
) -> list[str]:
    directory = output_directory(output)
    refuse_same_alone(priors, same=same)
    if len(priors) > 1:
        raise DocumentError("--prior is given once for a document, and once for each document of a pull request")
    prior = read_prior(priors[0]) if priors else None
    path = given_path(path)
    form = document_format(path.name)
    content = document_bytes(path, form)
    location = locate(path, git)
    refuse_unreviewable(location.relative)
    refuse_reserved(location.relative)
    reviewed = Reviewed(location.relative, repository_name(location).lower(), LOCAL_NUMBER)
    if prior is not None:
        prior.refuse_other(reviewed, same=same)
    base = choose_base(requested, location, git, text=form is None)
    document = Document(location.relative, content, form, base)
    refuse_unchanged(document, "uncommitted change")
    refuse_stage(location.relative, stage)
    # A review that follows another is filed under its name, so the versions stay one chain wherever the document is.
    repository = repository_name(location) if prior is None else prior.records[-1]["repository"]
    pull = {
        "repository": repository,
        "number": reviewed.number,
        "title": reviewed.title(whole=base.commit is None),
        "base_ref": f"committed {base.commit}" if base.commit else "none",
        "head_ref": reviewed.head_ref(repository),
    }
    with output_root(directory) as written:
        fixture = written.folder("fixture")
        followed = [] if prior is None else prior.lines(reviewed)
        return [*write_fixture(fixture, document, pull, stage, prior, followed), prepare_arguments([fixture])]


def _is_a_path(argument: str) -> bool:
    """Whether anything is at the path `argument` names; a DocumentError when that cannot be told, never read as no
    file there and so as a pull request."""
    try:
        return file_presence.is_occupied(Path(argument))
    except OSError as exc:
        raise DocumentError(f"cannot tell whether {argument} is a file: {exc.strerror or exc}") from exc


def pull_reference(argument: str) -> tuple[str, int] | None:
    """The pull request `argument` names, as owner/repo#number or its URL, or None for a path. A file that exists is
    always a path; any other argument holding a `#`, and any URL, must name a pull request."""
    try:
        selector = pull_selector(argument)
    except ReviewOperationError as exc:
        raise DocumentError(str(exc)) from exc
    if selector == argument and ("#" not in argument or _is_a_path(argument)):
        return None
    try:
        return parse_pull_selector(selector)
    except ValueError as exc:
        raise DocumentError(f"{argument} names no pull request: {exc}") from exc


def pull_changes(github: GitHubClient, pull: Pull, base_tip: str) -> list[Change]:
    """Every file the pull request changes at `pull.head`, as ejryan89-code-review-core's one listing reads them.
    Refused, as the review core refuses them, when the listing is cut short of the files GitHub counts, since a
    document past the cut would go unreviewed, and when the pull request's head is not the one the build began with,
    before the pages or after them, or its base, `base_tip` when the build began, was retargeted by the end of them,
    since the documents are read at that head and that base's merge base and the listing follows both."""
    selector = f"{pull.repository}#{pull.number}"
    listing = github.list_pull_files(pull.repository, pull.number)
    if listing.moved_from(pull.head):
        raise moved(selector, "head", pull.head, listing.head)
    if listing.cut:
        raise DocumentError(
            f"GitHub's files API lists {len(listing.files):,} of the {listing.changed:,} files {selector} changes, "
            "so a document past its cut would go unreviewed; review such a document by its path in a checkout of "
            "the pull request's head"
        )
    now = github.get_pull(pull.repository, pull.number)
    for name, was, key in (("head", pull.head, "headRefOid"), ("base", base_tip, "baseRefOid")):
        if now[key] != was:
            raise moved(selector, name, was, now[key])
    return [Change(file["filename"], file["status"], file["previous_filename"]) for file in listing.files]


def moved(selector: str, name: str, was: str, now: str) -> DocumentError:
    """The refusal of a pull request whose `name`, its head or its base, is now `now`, not the commit `was` the build
    began with."""
    return DocumentError(
        f"{selector} changed while its files were being read ({name} {was[:12]} is now {now[:12]}); run build again"
    )


def pull_blob(github: GitHubClient, repository: str, commit: str, path: str, at: str) -> bytes:
    """The bytes of the file at `path` in `commit`, which `at` describes, once they hash to the blob GitHub names;
    refused over the size a review reads, and for a path GitHub answers as a symbolic link or a submodule."""
    try:
        blob, content = github.get_file_blob(repository, commit, path, maximum=MAX_CHANGED_FILE_BYTES)
    except NotOneFile as exc:
        raise DocumentError(f"{path} is a {exc.entry} {at}, not a file a review reads") from exc
    if content is None:
        raise over_limit(path)
    if not blob_matches(blob, content):
        raise GitHubError(f"GitHub did not return blob {blob} for {path}", kind="malformed")
    return content


def pull_document(github: GitHubClient, pull: Pull, change: Change, requested: str | None, fixture: Path) -> Document:
    """A changed document of the pull request, read at its head and, unless the whole document was asked for, at the
    merge base. Refused, naming the document, when it cannot be reviewed, its path by every rule a fixture's path
    must meet, in the room the folder of its fixture, `fixture`, leaves it, before any of it is read."""
    relative = change.path
    refuse_unreviewable(relative)
    fixture_target(fixture / "head", relative)
    refuse_reserved(relative)
    if change.status == "removed":
        raise DocumentError(f"{relative} is removed in the pull request")
    form = document_format(relative)
    head = pull_blob(github, pull.repository, pull.head, relative, "at the pull request's head")
    content = checked_content(relative, head, form)
    if requested == "none":
        return Document(relative, content, form, Base(None, None, "the whole document was asked for"))
    if change.status == "added":
        return Document(relative, content, form, Base(None, None, "the document is added in the pull request"))
    base = pull_blob(github, pull.repository, pull.base, change.previous or relative, "at the merge base")
    document = Document(relative, content, form, Base(base if form else normalized(base), pull.base, "committed"))
    refuse_unchanged(document, "change", " in the pull request")
    return document


def routed_changes(changes: list[Change], selector: str, wanted: str | None) -> list[Change]:
    """The changes the design reviewer reviews, or the one `wanted` names."""
    routed = [change for change in changes if reviewed_by_design(change.path)]
    if not routed:
        raise DocumentError(
            f"{selector} changes no document review-document reviews: no changed file is {ROUTED_KINDS}"
        )
    if wanted is None:
        return routed
    # Git allows a backslash in a name, so one is a separator the user typed only where no document has that name.
    if all(change.path != wanted for change in routed):
        wanted = wanted.replace("\\", "/")
    chosen = [change for change in routed if change.path == wanted]
    if not chosen:
        named = listed_names(change.path for change in routed)
        raise DocumentError(f"{wanted} is not a document {selector} changes; name one of: {named}")
    return chosen


def fixture_folder(root: Path, index: int) -> Path:
    """The folder of a pull request's `index`-th fixture, counted from one, in the output directory `root`."""
    return root / str(index) / "fixture"


def refuse_crowded(root: Path, count: int) -> None:
    """Refuse an output directory that leaves the last of `count` fixtures no room for the reviewer manifest every
    fixture of a pull request's documents holds, before any document is read."""
    reason = unsafe_path_reason(MANIFEST_PATH, path_room(fixture_folder(root, count) / "head"))
    if reason is not None:
        raise DocumentError(
            f"{root} leaves a fixture no room for its reviewer manifest, {MANIFEST_PATH}: {reason}; "
            "name a shorter --output"
        )


def pull_documents(
    github: GitHubClient, pull: Pull, routed: list[Change], requested: str | None, wanted: str | None, root: Path
) -> tuple[list[Document], list[str]]:
    """The documents of `routed` that can be reviewed, each judged in the folder of the fixture it is given, and the
    reason each other one is skipped. With `wanted`, a document that cannot be reviewed fails the build, and so does
    a pull request with none left."""
    documents: list[Document] = []
    skipped: list[str] = []
    for change in routed:
        try:
            documents.append(pull_document(github, pull, change, requested, fixture_folder(root, len(documents) + 1)))
        except DocumentError as exc:
            if wanted is not None:
                raise
            skipped.append(flat_text(str(exc)))
    if not documents:
        selector = f"{pull.repository}#{pull.number}"
        raise DocumentError(f"{selector} changes no document that can be reviewed: {'; '.join(skipped)}")
    return documents, skipped


def read_pull_priors(paths: Sequence[Path], repository: str, number: int) -> list[Prior]:
    """The earlier reviews at `paths`, each refused unless it is of a document of the pull request, which every version
    before it, as `read_prior_records` holds them, then is too."""
    priors = [read_prior(path) for path in paths]
    for prior in priors:
        if (prior.latest.repository, prior.latest.number) != (repository, number):
            raise DocumentError(
                f"The prior record {prior.path} reviews {prior.latest}, not a document of {repository}#{number}"
            )
    return priors


def refuse_same_alone(priors: Sequence[Path], *, same: bool) -> None:
    """Refuse --same-document with no record for it to speak of."""
    if same and not priors:
        raise DocumentError(
            "--same-document says the record --prior names is of this document, so give it with --prior"
        )


def renamed_from(change: Change) -> str | None:
    """The path git lists the document as renamed from, if it does; a copy's source is still a document of its own."""
    return change.previous if change.status == "renamed" else None


def followed_priors(
    priors: list[Prior], routed: list[Change], repository: str, number: int, *, same: bool
) -> dict[str, Prior]:
    """The earlier review each document under review follows, by the document's path: the one of that path, or of the
    path git lists the document as renamed from, or, with `same`, which leaves one document under review, of any path.
    Refused when a record is of no document under review, or two are of one."""
    followed: dict[str, Prior] = {}
    renamed = {previous: change for change in routed if (previous := renamed_from(change))}
    named = {change.path: change for change in routed}
    for prior in priors:
        change = named.get(prior.latest.relative) or renamed.get(prior.latest.relative)
        if change is None and same:
            (change,) = routed
        if change is None:
            raise DocumentError(
                f"The prior record {prior.path} reviews {prior.latest}, which is not a document under review; those "
                f"are: {listed_names(change.path for change in routed)}; {SAME_DOCUMENT_OF_PULL}"
            )
        prior.refuse_other(Reviewed(change.path, repository, number), renamed_from(change), same=same)
        if change.path in followed:
            raise DocumentError(
                f"{followed[change.path].path} and {prior.path} both review {change.path}; give one record for each "
                "document"
            )
        followed[change.path] = prior
    return followed


def build_pull(
    reference: tuple[str, int],
    requested: str | None,
    wanted: str | None,
    output: Path | None,
    github: GitHubClient,
    stage: str | None = None,
    priors: Sequence[Path] = (),
    *,
    same: bool = False,
) -> list[str]:
    """One fixture for each document the pull request changes, or for the one `wanted` names, each in its own
    numbered folder of the output directory and each at `stage`. Without `wanted`, a document that cannot be reviewed
    is skipped, unless none can. With `priors`, each document follows the record that names it, and one no record names
    is reviewed as new and said to be. Every document is judged, its path in the room its fixture's folder leaves it
    among the rest, before any fixture is written."""
    directory = output_directory(output)
    repository, number = reference
    selector = f"{repository}#{number}"
    refuse_same_alone(priors, same=same)
    if same and wanted is None:
        raise DocumentError("--same-document speaks of one document; with a pull request, name it with --document")
    earlier = read_pull_priors(priors, repository, number)
    metadata = github.get_pull(repository, number)
    head = metadata["headRefOid"]
    pull = Pull(repository, number, github.get_merge_base(repository, metadata["baseRefOid"], head), head)
    routed = routed_changes(pull_changes(github, pull, metadata["baseRefOid"]), selector, wanted)
    if requested == "committed":
        added = next((change.path for change in routed if change.status == "added"), None)
        if added is not None:
            raise DocumentError(f"--base committed has nothing to compare with: {added} is added in the pull request")
    followed = followed_priors(earlier, routed, repository, number, same=same)
    previous = {change.path: renamed_from(change) for change in routed}
    lines = [f"PULL {selector} base {pull.base} head {pull.head}"]
    with output_root(directory) as written:
        root = written.root
        refuse_crowded(root, len(routed))
        documents, skipped = pull_documents(github, pull, routed, requested, wanted, root)
        for index, document in enumerate(documents, start=1):
            whole = document.base.commit is None
            prior = followed.get(document.relative)
            said = ["PRIOR none no record given reviews this document"]
            if prior is not None:
                said = prior.lines(Reviewed(document.relative, repository, number), previous[document.relative])
            written.folder(str(index))
            lines += write_fixture(
                fixture_folder(root, index),
                document,
                {
                    "repository": repository,
                    "number": number,
                    "title": Reviewed(document.relative, repository, number).title(whole=whole),
                    "base_ref": "none" if whole else f"committed {pull.base}",
                    "head_ref": f"head {pull.head}",
                },
                stage,
                prior,
                said if earlier else [],
            )
        fixtures = [fixture_folder(root, index) for index in range(1, len(documents) + 1)]
    return [*lines, *(f"SKIPPED {reason}" for reason in skipped), prepare_arguments(fixtures)]


def json_object(path: Path) -> dict[str, Any] | None:
    """The JSON object in the UTF-8 file at `path`, which the pipeline writes without a byte-order mark, or None when
    it holds none, as a byte-order mark or another encoding does not. A file it cannot read, a directory in its place
    included, is the read's OSError, which names it, never a file that holds no object."""
    try:
        value = json_reader.read_file(path)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def refuse_other_review(fixture: Path, recorded: Path, record: Path) -> None:
    """Refuse a recorded report whose record does not name the review of the fixture's document: its repository and
    the number, title, and refs the fixture's pull.json gives, the title naming the document."""
    pull = json_object(fixture / "pull.json")
    if pull is None:
        raise DocumentError(f"{fixture} is not a fixture review-document built: its pull.json holds no JSON object")
    saved = json_object(record)
    request = saved.get("pull_request") if saved is not None else None
    if saved is None or not isinstance(request, dict):
        raise DocumentError(f"{recorded} is not a report finalize recorded")
    named = {"repository": saved.get("repository"), **{field: request.get(field) for field in REVIEWED_FIELDS}}
    for field, value in named.items():
        if value != pull.get(field):
            raise DocumentError(
                f"{recorded} is not the review of the fixture {fixture}: its record's {field} is {value!r}, the "
                f"fixture's {pull.get(field)!r}"
            )


def _is_file(path: Path, refusal: str) -> bool:
    """Whether a regular file is at `path`: False when nothing is, and the DocumentError `refusal` when something else,
    such as a directory, is, which is never reported as no file."""
    try:
        return file_presence.is_present(path)
    except file_presence.NotAFile as exc:
        raise DocumentError(refusal) from exc


def report(fixture: Path, recorded: Path, record_sha256: str | None = None) -> list[str]:
    """Copy the recorded report beside the fixture, whole or not at all and never over a file already there, once
    its record names the review of the fixture's document and the two read as a pair, and name the record JSON
    finalize wrote beside it. A report or record changed since finalize wrote them is refused with the pair's reason,
    and the bytes copied are held to the digest the pair was read with, so a change made meanwhile is refused too.
    With `record_sha256`, the hash finalize kept of the record, another review of the same document is refused."""
    fixture = resolved_path(fixture)
    # A file it cannot stat is the stat's OSError, which names it, never one that is not there.
    built = f"{fixture} is not a fixture review-document built"
    if not _is_file(fixture / "pull.json", f"{built}: its pull.json is not a file"):
        raise DocumentError(f"{built}: it holds no pull.json file")
    directory = working_path(fixture.parent, "review-document-", "")
    recorded = resolved_path(recorded)
    record = recorded.with_suffix(".json")
    finalized = f"{recorded} is not a report finalize recorded"
    if recorded.suffix != ".md" or not _is_file(recorded, f"{finalized}: it is not a file"):
        raise DocumentError(finalized)
    if not _is_file(record, f"{finalized}: the {record.name} beside it is not a file"):
        raise DocumentError(f"{finalized}: no {record.name} file is beside it")
    refuse_other_review(fixture, recorded, record)
    try:
        # The pair as every reader of it reads it: a record of the review schema whose digests the Markdown holds.
        review = validate_record_pair(record, recorded)
        digest = artifact_hashes(review)["markdown_sha256"]
        moved = None if record_sha256 is None else another_review(record, review, record_sha256)
    except (RecordError, ConfigurationError, PersistenceError, json_writer.JsonWriteRefused) as exc:
        raise DocumentError(f"{finalized}: {exc}") from exc
    if moved is not None:
        raise DocumentError(f"{moved}. Restore the recorded review and its report there and run report again")
    target = directory / REPORT_NAME
    content = recorded.read_bytes()
    if not holds_digest(content, digest):
        # The bytes copied are read again after the pair was checked, so they are held to the digest it checked.
        raise DocumentError(f"{recorded} changed after its record was checked; run report again")
    try:
        # Made whole or not at all, so a copy that fails part way leaves no report.md for the next call to refuse. A
        # file system without hard links has the copy replace an empty report.md reserved under its name, which a
        # reader may meet meanwhile.
        create_bytes(target, content, mode=TRACKED_FILE_MODE, allow_empty_reservation=True)
    except FileExistsError as exc:
        # The copy an earlier call made holds the report's bytes, so a run list reported again names it again.
        if not earlier_copy(target, recorded):
            refused = f"{target} already exists, and is not replaced"
            if is_empty_file(target):
                # No recorded report is empty, so this is the reservation of a copy a kill stopped, or one under way.
                refused += (
                    ": it is empty, as a copy stopped between reserving report.md and filling it leaves it; once no "
                    "report runs, delete it and run report again"
                )
            raise DocumentError(f"{refused}; the report is at {recorded}") from exc
    return [f"REPORT {target}", f"RECORD {record}"]


def holds_digest(content: bytes, digest: str) -> bool:
    """Whether the recorded report's `content` is the Markdown whose digest its record holds, as
    `review_records.validate_record_pair` reads it: UTF-8 text, its line endings read as `Path.read_text` reads them."""
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return sha256_text(io.StringIO(text, newline=None).read()) == digest


def earlier_copy(target: Path, recorded: Path) -> bool:
    """Whether the entry at `target` is a copy `report` made of `recorded`: a regular file, never a link, which is
    never followed whatever it leads to, holding the same bytes. One that cannot be read is not shown to be it."""
    if not is_plain_file(target):
        return False
    try:
        return filecmp.cmp(recorded, target, shallow=False)
    except OSError:
        return False


def is_empty_file(target: Path) -> bool:
    """Whether the entry at `target` is an empty regular file, never a link, which is never followed, judged from one
    lstat of it. One that cannot be read, or is gone by then, raises its OSError, which names it."""
    metadata = target.lstat()
    return is_plain_file(target, metadata) and metadata.st_size == 0


# Why a listed run in each status but recorded has no report to copy.
UNRECORDED = {
    "published": "it is not finalized",
    "valid": "it is not finalized",
    "failed": "its review failed",
}


def listed_report(entry: dict[str, str]) -> list[str]:
    """The REPORT and RECORD lines of the run a run list's `entry` names, once its report is copied beside the fixture
    the entry names. Refused, with why, for a run finalize has not recorded, and for an entry naming no fixture or no
    report, as a run of a pull request rather than of a fixture, or one listed before prepare and finalize named them,
    does."""
    status = entry["status"]
    if status in UNRECORDED:
        raise DocumentError(UNRECORDED[status])
    fixture, recorded = entry.get("fixture"), entry.get("report")
    if fixture is None or recorded is None:
        missing = " and ".join(name for name, value in (("fixture", fixture), ("report", recorded)) if value is None)
        raise DocumentError(
            f"the run list names no {missing} for it, as one written before it named them does; run report with "
            "--fixture and --report"
        )
    return report(Path(fixture), Path(recorded), entry.get(LISTED_RUN_HASH))


def report_runs(run_list: Path) -> list[str]:
    """The REPORT and RECORD lines of every run the run list at `run_list` names, each once its report is copied
    beside its fixture, in the order prepare published them, or an UNREPORTED line in place of a run's, with why."""
    runs = load_run_list(run_list)
    if not runs["runs"]:
        raise DocumentError(f"{run_list} lists no prepared run")
    lines: list[str] = []
    for entry in runs["runs"]:
        try:
            lines += listed_report(entry)
        except (DocumentError, PersistenceError, OSError) as exc:
            lines.append(f"UNREPORTED {entry['selector']} {entry['run']} {flat_text(str(exc))}")
    return lines


def refuse_name(name: str) -> None:
    """Refuse a `name` that is not one file name in the working directory a line can print as it is. A colon is
    refused on every platform, since on Windows it makes `D:design.md` a path in drive D's current folder, outside
    the working directory, and `design.md:notes` a stream of `design.md`. With no separator and no colon, a name is
    its own last part as either platform parses it."""
    if (
        not name
        or name in {".", ".."}
        or any(separator in name for separator in "/\\:")
        or not prints_as_is(name)
        or name != name.strip()
    ):
        raise DocumentError(
            f"{name!r} is not a file name alone; give the document's path, or a name with no folder, drive, colon, "
            "line break, control character, invisible character, or space at either end"
        )


def unnamed_folder(relative: Path) -> tuple[Path, str] | None:
    """The shortest leading folder path of `relative` that no FOUND or CANDIDATE line can name for the `build "<path>"`
    the skill then runs, with why (`pass_back_refusal`), or None. Each folder is judged where the line prints it,
    after a space or a separator and before a separator, since a character such as a presentation selector shows or not
    by what is before it."""
    folders = relative.parts[:-1]
    for depth in range(1, len(folders) + 1):
        leading = Path(*folders[:depth])
        if (why := pass_back_refusal(f" {leading.as_posix()}/")) is not None:
            return leading, why
    return None


def unsearched_lines(walk: Walk, top: Path, wanted: Callable[[str], bool]) -> list[str]:
    """An UNSEARCHED line for each folder or entry the walk could not list or examine, and for the folder its bound
    stopped it at. An entry it could not examine whose name is hidden and not the one searched for is passed over,
    since as a folder the walk would have pruned it, and as a file it is not the document."""
    lines = []
    for skipped in walk.not_entered:
        if skipped.kind not in {UNLISTABLE, UNEXAMINED, BOUNDED}:
            continue
        if skipped.kind == UNEXAMINED and is_hidden(skipped.path) and not wanted(skipped.path.name):
            continue
        relative = skipped.path.relative_to(top)
        lines.append(f"UNSEARCHED {flat_text(str(relative))} {flat_text(skipped.reason)}")
    return lines


def folded(name: str) -> str:
    """`name` as a collision check compares it with no folder to ask (`path_keys.name_key`): composed and case-folded
    fully, so a walk gives every entry a folder may open under it."""
    return name_key(name)


def is_plain(reader: TreeReader, path: Path) -> bool:
    """Whether `path` is a regular file that is no link or reparse point, judged by `reader`: from its own metadata
    first, so a link is never followed, then its status. An `OSError` when either cannot be read, a reader refusal
    included."""
    return not reader.is_link(path) and stat.S_ISREG(reader.status(path).st_mode)


def examined_reason(error: OSError) -> str:
    """Why an entry could not be examined: a reader refusal's reason, or the operating system's."""
    return error.reason if isinstance(error, TreeRefused) else str(error.strerror or error)


def resolve(name: str, top: Path) -> list[str]:
    """The lines naming the files under `top` a program opens as `name`, by the rule the module states, each read
    through a reader bound to `top`."""
    refuse_name(name)
    reader = TreeReader(top)
    try:
        here = is_plain(reader, top / name)
    except OSError:
        here = False
    if here:
        return [f"FOUND {name}"]
    key = folded(name)

    def wanted(entry: str) -> bool:
        return folded(entry) == key

    walk = reader.search(top, wanted, prune=is_hidden, limit=RESOLVE_FOLDER_LIMIT)
    unsearched = unsearched_lines(walk, top, wanted)
    found: list[Path] = []
    for path in walk.files:
        relative = path.relative_to(top)
        try:
            if not reader.opens_as(path, name) or not is_plain(reader, path):
                continue
        except OSError as error:
            reason = flat_text(examined_reason(error))
            unsearched.append(f"UNSEARCHED {flat_text(str(relative))} the file cannot be examined: {reason}")
            continue
        unnamed = unnamed_folder(relative)
        if unnamed is None:
            found.append(relative)
            continue
        folder, why = unnamed
        line = f"UNSEARCHED {flat_text(str(folder))} the folder's name {why}; {HELD_MATCH}"
        if line not in unsearched:
            unsearched.append(line)
    if not found:
        return [*unsearched, f"NOT_FOUND {name}"]
    if len(found) == 1 and not unsearched:
        return [f"FOUND {found[0]}"]
    return [*unsearched, *(f"CANDIDATE {path}" for path in found)]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    build_command = commands.add_parser("build", help="write the one-file fixture for each document")
    build_command.add_argument(
        "path", help="the document's path, or a pull request as owner/repo#number or its URL, to review its documents"
    )
    build_command.add_argument("--base", choices=("none", "committed"))
    build_command.add_argument(
        "--stage", choices=tuple(DOCUMENT_STAGES), help=f"the document's stage; {DEFAULT_DOCUMENT_STAGE} by default"
    )
    build_command.add_argument(
        "--prior",
        type=Path,
        action="append",
        default=[],
        metavar="RECORD",
        help="the record of the document's earlier review, which this one follows; with a pull request, once for each "
        "document",
    )
    build_command.add_argument(
        "--same-document",
        action="store_true",
        help="the user says the document --prior's record reviewed under another path, or in another checkout, is "
        "this one; with a pull request, the one --document names",
    )
    build_command.add_argument("--document", help="with a pull request, the one changed document to review")
    build_command.add_argument(
        "--output", type=Path, help="the directory for the fixture and the report; a new temporary one by default"
    )
    resolve_command = commands.add_parser("resolve", help="find a document named by its file name alone")
    resolve_command.add_argument("name", help="the document's file name, with no folder")
    report_command = commands.add_parser("report", help="copy each recorded report beside its fixture")
    report_command.add_argument("--runs", type=Path, help="the run list prepare printed; every listed run is reported")
    report_command.add_argument("--fixture", type=Path, help="with --report, the one fixture to report")
    report_command.add_argument("--report", type=Path, help="with --fixture, the report finalize recorded of it")
    return parser


def report_command(parser: argparse.ArgumentParser, args: argparse.Namespace) -> list[str]:
    """Report the runs --runs lists, or the one --fixture and --report name; any other mix is a usage error."""
    one = (args.fixture is None) == (args.report is None) and (args.runs is None) != (args.fixture is None)
    if not one:
        parser.error("report takes --runs, or --fixture and --report together")
    return report_runs(args.runs) if args.runs is not None else report(args.fixture, args.report)


def build_command(args: argparse.Namespace, git: GitClient | None, github: GitHubClient | None) -> list[str]:
    reference = pull_reference(args.path)
    if reference is not None:
        client = github or GitHubClient()
        return build_pull(
            reference, args.base, args.document, args.output, client, args.stage, args.prior, same=args.same_document
        )
    if args.document is not None:
        raise DocumentError("--document names a document a pull request changes; name the pull request, not a path")
    return build(
        Path(args.path), args.base, args.output, git or GitClient(), args.stage, args.prior, same=args.same_document
    )


def left_notes(exc: BaseException) -> str:
    """The notes output_root added to a failure, each folder the build left, as the end of its FAILED line, or "" for
    none."""
    notes = getattr(exc, "__notes__", [])
    return f"; {flat_text('; '.join(notes))}" if notes else ""


def failed_with_notes(exc: BaseException) -> str:
    """The FAILED line run_main prints for an exception main does not expect, `console.failed_line`'s, followed by the
    folders the build left, which run_main's own line would not name."""
    return failed_line(exc) + left_notes(exc)


def main(
    arguments: list[str] | None = None,
    git: GitClient | None = None,
    github: GitHubClient | None = None,
    environ: Mapping[str, str] | None = None,
) -> int:
    parser = build_parser()
    args = parser.parse_args(arguments)
    try:
        # This script runs only reviews, so a Pi session is refused every command before it reads or writes anything.
        refuse_pi(os.environ if environ is None else environ, None)
        if args.command == "build":
            lines = build_command(args, git, github)
        elif args.command == "resolve":
            lines = resolve(args.name, Path.cwd())
        else:
            lines = report_command(parser, args)
    except (
        DocumentError,
        ConfigurationError,
        PipelineError,
        PersistenceError,
        GitError,
        GitHubError,
        json_writer.JsonWriteRefused,
        OSError,
    ) as exc:
        print(f"FAILED {flat_text('; '.join([str(exc), *getattr(exc, '__notes__', [])]))}")
        return 1
    except KeyboardInterrupt as exc:
        # run_main's own lines name nothing output_root notes on a build's failure: each folder the build left.
        print(flat_text(f"{INTERRUPTED_LINE}{left_notes(exc)}"))
        return INTERRUPTED_EXIT
    print("\n".join(single_line(line) for line in lines))
    return 1 if any(line.startswith(("UNSEARCHED ", "UNREPORTED ")) for line in lines) else 0


if __name__ == "__main__":
    run_main(main, failure=failed_with_notes)
