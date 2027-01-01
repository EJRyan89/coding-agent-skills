"""Collision-safe review archive paths and version allocation."""

from __future__ import annotations

import fnmatch
import re
import stat
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import file_presence
from atomic_file import refuse_unwritable
from link_probe import is_link_or_junction
from path_keys import path_order
from review_config import repository_folders
from review_io import (
    InsideSkillsDirectory,
    PersistenceError,
    ResourceLock,
    in_the_way,
    refuse_inside_skills_directory,
    require_folder_above,
)
from review_records import (
    LedgerEntry,
    ReviewRecord,
    canonical_json,
    ledger_history,
    sha256_text,
    validate_record_pair,
    write_record_pair,
)
from typed_fields import FieldError, FieldReader


class ArchiveError(RuntimeError):
    pass


class ArchiveFieldError(FieldError, ArchiveError):
    """An archive argument of the wrong kind."""


READ = FieldReader(ArchiveFieldError)
# What a refused archive lock tells the user to keep on a local disk, and one, or a record, that leads into a skills
# directory outside it.
ARCHIVE_PLACE = "the review archive"


def pulls_directory(root: Path, repository: str) -> Path:
    owner, name = repository_folders(repository, root)
    return root / owner / name / "pulls"


def pull_directory(root: Path, repository: str, pull_number: int) -> Path:
    pulls = pulls_directory(root, repository)
    return pulls / str(READ.integer(pull_number, "pull number", minimum=1))


def record_files(root: Path, repository: str) -> list[Path]:
    """The JSON file of every review record pair of a repository's pull requests, sorted: each pull request's version
    chain and any pair beside it, such as one converted from another tool, which list_versions leaves out. Empty when
    the repository has no pulls folder; anything else in its place, what require_folder_above refuses, or a folder it
    cannot stat or list, is the OSError file_presence or the listing raises. Each folder is listed with iterdir, which
    raises where glob would match nothing in a folder it cannot list. A record's name is matched as the pipeline
    writes it, in its case on every platform."""
    pulls = pulls_directory(root, repository)
    if not file_presence.is_directory(pulls):
        require_folder_above(pulls)
        return []
    pull_folders = [entry for entry in pulls.iterdir() if file_presence.is_directory(entry, other_is_absent=True)]
    records = (
        path for folder in pull_folders for path in folder.iterdir() if fnmatch.fnmatchcase(path.name, "review*.json")
    )
    return sorted(records, key=path_order)


INT_PARSE_ALLOWED = {
    "_version_from_name": "the digits lie in a file name, which a file system holds far below the digit limit",
}


def _version_from_name(path: Path) -> int | None:
    if path.name == "review.json":
        return 1
    match = re.fullmatch(r"review-v([1-9][0-9]*)\.json", path.name)
    if not match:
        return None
    version = int(match.group(1))
    return version if version >= 2 else None


def list_versions(directory: Path) -> list[int]:
    """A pull request folder's review versions, oldest first: none when the folder is not there, and the OSError
    file_presence or iterdir raises when something else is in its place, require_folder_above refuses what is above
    it, or it cannot be stat'ed or listed, where glob
    would match nothing. A record's file is read as file_presence reads it, so one that is a link to nothing is no
    version, as a missing one is, and something else in a record's place is the NotAFile it raises."""
    if not file_presence.is_directory(directory):
        require_folder_above(directory)
        return []
    versions = [
        version
        for path in directory.iterdir()
        if (version := _version_from_name(path)) and file_presence.is_present(path)
    ]
    return sorted(set(versions))


def every_version(directory: Path) -> list[int]:
    """A pull request folder's review versions, as list_versions lists them, for a reader of every record: versions
    are archived one after another from 1, so a version missing below the latest is a record gone from the archive,
    the ArchiveError naming its file, never an archive that starts later."""
    versions = list_versions(directory)
    missing = [version for version in range(1, len(versions) + 1) if version not in versions]
    if missing:
        name = record_paths(directory, missing[0])[0].name
        raise ArchiveError(f"{directory} holds review version {versions[-1]} but no {name}: a review record is missing")
    return versions


def record_paths(directory: Path, version: int) -> tuple[Path, Path]:
    if version == 1:
        return directory / "review.json", directory / "review.md"
    if version < 2:
        raise ArchiveError("Review version must be positive")
    return directory / f"review-v{version}.json", directory / f"review-v{version}.md"


def latest_record(root: Path, repository: str, pull_number: int) -> ReviewRecord | None:
    directory = pull_directory(root, repository, pull_number)
    versions = list_versions(directory)
    if not versions:
        return None
    json_path, markdown_path = record_paths(directory, versions[-1])
    return validate_record_pair(json_path, markdown_path)


def pull_records(root: Path, repository: str, pull_number: int) -> list[ReviewRecord]:
    """Every validated review record of a pull request, oldest first; the ArchiveError every_version raises when one
    is missing below the latest."""
    directory = pull_directory(root, repository, pull_number)
    return [validate_record_pair(*record_paths(directory, version)) for version in every_version(directory)]


def archive_head(
    root: Path, repository: str, pull_number: int, *, below: int | None = None
) -> tuple[int | None, list[LedgerEntry]]:
    """A pull request's latest review version (None without one) and that version's finding ledger, from one read, or
    the latest version under `below` and its ledger, as they were before that version was archived.

    The ledger is computed from the earlier records when the latest was written before ledgers, and is empty when the
    pull request has no review, and a record missing below the latest is the ArchiveError every_version raises.
    """
    directory = pull_directory(root, repository, pull_number)
    versions = [version for version in every_version(directory) if below is None or version < below]
    history = ledger_history(validate_record_pair(*record_paths(directory, version)) for version in versions)
    return (versions[-1] if versions else None), (history[max(history)] if history else [])


def current_ledger(root: Path, repository: str, pull_number: int) -> list[LedgerEntry]:
    """The latest record's finding ledger; empty when the pull request has no review."""
    return archive_head(root, repository, pull_number)[1]


def ledger_digest(ledger: list[LedgerEntry]) -> str:
    """The SHA-256 of a ledger's canonical JSON, which prepare records so finalize can tell that it changed."""
    return sha256_text(canonical_json(ledger))


def _refuse_taken(json_path: Path, markdown_path: Path) -> None:
    """Refuse a version's paths when a link below the archive leads them into a skills directory, or when something the
    archive did not leave there unfinished holds either: anything in the record's place, or anything but a regular file
    in the report's. A pair's report is written before its record, so a regular file alone in the report's place is a
    write that ended between the two, which the next write replaces."""
    refuse_inside_skills_directory(json_path, ARCHIVE_PLACE)
    if file_presence.is_occupied(json_path):
        raise PersistenceError(f"Review destination already exists: {json_path}")
    report = file_presence.own_entry(markdown_path)
    if report is not None and is_link_or_junction(markdown_path, report):
        raise PersistenceError(f"Review destination already exists: {markdown_path}")
    if report is not None and not stat.S_ISREG(report.st_mode):
        raise file_presence.NotAFile(markdown_path, directory=stat.S_ISDIR(report.st_mode))


def _archive_lock(root: Path, repository: str, pull_number: int) -> ResourceLock:
    """The lock a write of a pull request's records holds, named from the folders the records live in, so every
    spelling of one identity takes one lock."""
    lock_key = "__".join(repository_folders(repository)) + f"#{pull_number}.lock"
    return ResourceLock(root / ".locks" / lock_key, place=ARCHIVE_PLACE, work="save of this pull request's review")


def version_name(version: Any) -> str:
    return "no review" if version is None else f"version {version}"


def refuse_unrecordable(
    root: Path, repository: str, pull_number: int, latest: int | None, *, mirror: Path | None = None
) -> None:
    """Refuse, before a pull request is reviewed, what would keep the review after `latest`, the archive's version as
    the caller read it, from being recorded: a taken or read-only place, one that leads into a skills directory, a
    folder that takes no new file, or a lock that cannot be made, in the archive or in its `mirror`, or a mirror at
    another version than the archive's.

    An ArchiveError names the archive or mirror and the reason. It writes nothing but refuse_unwritable's probes, made
    and removed. A report left with no record is no refusal, since commit_record replaces it, and neither is a review
    another run recorded since `latest` was read, which the version check of the write judges. Its stated limit is
    refuse_unwritable's: what no probe can foresee, such as a full disk, is still the write's to refuse."""
    selector = f"{repository}#{pull_number}"
    version = 1 if latest is None else latest + 1
    recorded, _ = record_paths(pull_directory(root, repository, pull_number), version)
    try:
        if mirror is not None:
            versions = every_version(pull_directory(mirror, repository, pull_number))
            held = versions[-1] if versions else None
            if held != latest:
                # The mirror is written first, so an interruption leaves it one version ahead, for that run to finish.
                finish = "finalize the run that wrote the mirror's, or " if held == version else ""
                raise ArchiveError(
                    f"The local mirror {mirror} holds {version_name(held)} of {selector} and the review archive "
                    f"{root} holds {version_name(latest)}: {finish}reconcile the two, then prepare it again"
                )
        for name, place in (("review archive", root), ("local mirror", mirror)):
            if place is None:
                continue
            json_path, markdown_path = record_paths(pull_directory(place, repository, pull_number), version)
            try:
                _refuse_taken(json_path, markdown_path)
                for path in (markdown_path, _archive_lock(place, repository, pull_number).file_lock_path):
                    refuse_unwritable(path)
            except InsideSkillsDirectory as exc:  # whose own words end with the step to take
                raise ArchiveError(f"The {name} {place} cannot take the next review of {selector}: {exc}") from exc
            except (OSError, PersistenceError) as exc:
                taken = isinstance(exc, PersistenceError) or in_the_way(exc)
                step = "move what stands in the way" if taken else "make it writable"
                raise ArchiveError(
                    f"The {name} {place} cannot take the next review of {selector}: {exc}; {step}, or name another in "
                    "the configuration"
                ) from exc
    except ArchiveError:
        if not file_presence.is_present(recorded, other_is_absent=True):
            raise


def commit_record(
    root: Path,
    repository: str,
    pull_number: int,
    record: ReviewRecord,
    *,
    expected_latest_version: int | None,
    model_names: dict[str, str] | None = None,
    flags: Iterable[dict[str, Any]] = (),
    unread_source_lines: int | None = None,
) -> tuple[Path, Path, ReviewRecord]:
    """Archive the next review version. A re-review's report shows findings raised by earlier versions, so it is
    rendered from the records already archived here. A report an interrupted call left with no record is replaced, and
    a version that has its record never is."""
    directory = pull_directory(root, repository, pull_number)
    with _archive_lock(root, repository, pull_number):
        versions = every_version(directory)
        current = versions[-1] if versions else None
        if current != expected_latest_version:
            raise ArchiveError(
                f"Review version changed concurrently: expected {expected_latest_version}, found {current}"
            )
        version = 1 if current is None else current + 1
        if record["review"]["version"] != version:
            raise ArchiveError(f"Record version must be {version}")
        json_path, markdown_path = record_paths(directory, version)
        _refuse_taken(json_path, markdown_path)
        prior_records = (
            [validate_record_pair(*record_paths(directory, item)) for item in versions]
            if record["review"]["mode"] == "re-review"
            else []
        )
        directory.mkdir(parents=True, exist_ok=True)
        persisted = write_record_pair(
            json_path,
            markdown_path,
            record,
            prior_records=prior_records,
            model_names=model_names,
            flags=flags,
            unread_source_lines=unread_source_lines,
        )
        return json_path, markdown_path, persisted
