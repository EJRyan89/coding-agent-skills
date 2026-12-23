"""Decide whether a pull request's contribution changed since an earlier head commit."""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterable
from functools import partial
from pathlib import Path
from typing import NamedTuple, TypeVar, cast
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

from flat_text import reason_line
from github_client import GitHubError
from review_github import READ, GitHubClient, read_merge_base_commit
from review_io import NETWORK_WORKERS, map_in_order

UNCHANGED = "unchanged"
CHANGED = "changed"
UNKNOWN = "unknown"

# GitHub's compare API lists at most this many changed files, so a list that long may be incomplete.
COMPARE_FILE_LIMIT = 300
# Failures that invalidate the whole run rather than one pull request's comparison: nothing can be asked of GitHub,
# or every later call would fail the same way. Any other failure but a missing commit fails the comparison that needed
# the call; only a missing commit, such as one a force-push removed, is evidence that cannot be obtained.
FATAL_ERROR_KINDS = {"prerequisite", "execution", "authentication", "rate_limit", "network", "timeout"}

Fingerprint = tuple[tuple[str, str, str, str, str], ...]
# A fingerprint without its modes: each changed file's path, status, previous path, and blob ID.
ChangedFiles = tuple[tuple[str, str, str, str], ...]
Key = TypeVar("Key")
Cached = TypeVar("Cached")


class Query(NamedTuple):
    """What `detect` is asked: a repository, its base branch, the earlier and later head commits, and the base the
    earlier head is compared with, the base branch itself when `since_base` is None."""

    repository: str
    base_ref: str
    since_sha: str
    head_sha: str
    since_base: str | None = None

    @property
    def earlier_base(self) -> str:
        return self.base_ref if self.since_base is None else self.since_base

    @property
    def one_comparison(self) -> bool:
        """Whether both comparisons are one: the same commit with the same base, which nothing can tell apart."""
        return self.since_sha == self.head_sha and self.earlier_base == self.base_ref

    @property
    def same_head(self) -> bool:
        """Whether the earlier head is the later one on another base, as after a retarget: its diff on each base is a
        function of that base's merge base with the head alone, so the merge bases decide."""
        return self.since_sha == self.head_sha and not self.one_comparison


class ComparisonError(RuntimeError):
    """A GitHub call that comparing one pull request's commits needed failed for a reason other than a missing
    commit, or answered with a field of the wrong kind, so the comparison has no answer, not even unknown: `pull` is
    its `owner/repo#number` and `reason` the call's error."""

    def __init__(self, pull: str, error: GitHubError) -> None:
        reason = reason_line(str(error))
        super().__init__(f"{pull} {reason}")
        self.pull = pull
        self.reason = reason


def tree_modes(tree: object) -> dict[str, str] | None:
    """Map every path in a recursive Git tree to its mode; None when GitHub has no such commit (`tree` is None) or
    says the tree is truncated, so it may be incomplete. A field of the wrong kind is a malformed response, not
    evidence, and raises `GitHubFieldError`."""
    if tree is None:
        return None
    listing = READ.json_object(tree, "tree")
    entries = READ.array(listing.get("tree"), "tree.tree", READ.json_object)
    modes = {
        READ.repository_path(entry.get("path"), f"tree.tree[{index}].path"): READ.string(
            entry.get("mode"), f"tree.tree[{index}].mode", empty=True
        )
        for index, entry in enumerate(entries)
    }
    return None if READ.boolean(listing.get("truncated"), "tree.truncated") else modes


def changed_files(comparison: object) -> ChangedFiles | None:
    """Every file a comparison changes, as its path, status, previous path, and blob ID, sorted.

    Returns None when GitHub has no such commit (`comparison` is None) or the listing may be truncated. A field of the
    wrong kind is a malformed response, not evidence, and raises `GitHubFieldError`.
    """
    if comparison is None:
        return None
    files = READ.array(READ.json_object(comparison, "comparison").get("files"), "comparison.files")
    if len(files) >= COMPARE_FILE_LIMIT:
        return None
    return tuple(sorted(_changed_file(entry, f"comparison.files[{index}]") for index, entry in enumerate(files)))


def _changed_file(value: object, path: str) -> tuple[str, str, str, str]:
    """One file a comparison changes: its path, status, previous path (empty when it was not renamed), and blob ID."""
    entry = READ.json_object(value, path)
    filename = READ.repository_path(entry.get("filename"), f"{path}.filename")
    status = READ.string(entry.get("status"), f"{path}.status")
    content = READ.string(entry.get("sha"), f"{path}.sha")
    previous = READ.optional(READ.repository_path, entry.get("previous_filename"), f"{path}.previous_filename") or ""
    return filename, status, previous, content


def with_modes(files: ChangedFiles | None, modes: dict[str, str] | None) -> Fingerprint | None:
    """The changed files with the tree mode each leaves behind, empty for a removed file; None when the files are
    unknown or the tree may be incomplete or lacks one of them.

    The blob ID covers a file's bytes and the tree mode its executable, symlink, or submodule type, so two commits
    with the same fingerprint leave every changed file identical and a review of one applies to the other."""
    if files is None or modes is None:
        return None
    entries: list[tuple[str, str, str, str, str]] = []
    for filename, status, previous, content in files:
        if status == "removed":
            mode = ""
        elif filename in modes:
            mode = modes[filename]
        else:
            return None
        entries.append((filename, status, previous, content, mode))
    return tuple(entries)


def needs_modes(before: ChangedFiles, after: ChangedFiles) -> bool:
    """Whether only the trees' modes can tell two commits' fingerprints apart.

    A fingerprint is the changed files with a mode appended to each, in the same order, so two commits whose changed
    files differ have different fingerprints whatever their modes are. Only matching files, at least one of them not
    removed, need the trees.
    """
    return before == after and any(status != "removed" for _, status, _, _ in before)


def merge_base(comparison: object) -> str | None:
    """The merge base a comparison names, or None when GitHub has no such commit (`comparison` is None) or names no
    merge base (`merge_base_commit` is null). Any other answer `read_merge_base_commit` refuses is a malformed
    response, not evidence, and raises its `GitHubFieldError`."""
    if comparison is None or (isinstance(comparison, dict) and comparison.get("merge_base_commit", ...) is None):
        return None
    return read_merge_base_commit(comparison)


def at_or_before(client: GitHubClient, repository: str, earlier: str, later: str) -> bool | None:
    """Whether commit `earlier` is `later` or one of its ancestors; None when GitHub cannot say, such as for a commit
    a force-push removed or a status it has not documented. Any other failure is raised, a status of the wrong kind
    as the `GitHubFieldError` of a malformed response."""
    comparison = client.api_json(f"repos/{repository}/compare/{earlier}...{later}?per_page=1", allow_absent=True)
    if comparison is None:
        return None
    status = READ.string(READ.json_object(comparison, "comparison").get("status"), "comparison.status")
    return {"identical": True, "ahead": True, "behind": False, "diverged": False}.get(status)


class ChangeDetector:
    """Answers `detect` from GitHub's comparison of each commit with its base, reading a commit's tree only when
    `needs_modes` says the comparisons alone cannot decide, and each comparison and tree at most once.

    The later head is compared with `base_ref`, the base branch as it is now or the base commit the caller listed,
    and the earlier head with the base it was compared with when it was reviewed, `since_base`, when the caller knows
    that commit. Comparing the earlier head with the base branch as it is now would count, once a lower branch of a
    stack is rewritten, the commits the rewrite dropped as the earlier head's own, so a rebase that left the pull
    request's diff as it was would read as changed. Limit: a file both the pull request and the rewritten base change
    is compared by the blob it leaves, so that pull request still reads as changed unless its version of the file
    already matches the earlier one; patches are never compared to relax this, since equal patches can leave different
    files.

    The same commit is unchanged without a call when both are compared with one base. On another base, as once a
    lower pull request of a stack is squash-merged and GitHub retargets the upper one with no new head, the files are
    not compared: every blob either comparison lists is the head's own, so a hunk the new base no longer holds, in a
    file the pull request changes too, would leave them equal. A commit's diff on a base is a function of their merge
    base alone, so the two merge bases decide instead (`same_head`): equal is unchanged, different is changed, and one
    GitHub cannot name is unknown. Each is one `?per_page=1` comparison, which no file limit can truncate. Limit: a
    criss-cross history has more than one merge base, and the rule relies on GitHub diffing from the one it reports;
    a different pick on either side reads as changed, which costs only a review.

    `prefetch` reads what a batch of queries needs, `workers` calls at a time, all through the one client, so its
    rate-limit backoff governs every call. `detect` reads anything still missing one call at a time. A failure in
    `FATAL_ERROR_KINDS` is raised at once; any other failed call is kept, never made again, and fails `detect` with
    a `ComparisonError` for each pull request that needs it.
    """

    def __init__(self, client: GitHubClient, *, workers: int = NETWORK_WORKERS) -> None:
        self.client = client
        self.workers = workers
        self._files: dict[tuple[str, str, str], ChangedFiles | GitHubError | None] = {}
        self._modes: dict[tuple[str, str], dict[str, str] | GitHubError | None] = {}
        self._merge_bases: dict[tuple[str, str, str], str | GitHubError | None] = {}

    def prefetch(self, queries: Iterable[Query]) -> None:
        """Read every comparison, and then every tree, that detecting `queries` needs."""
        queries = list(queries)
        self._gather(
            self._merge_bases,
            [key for query in queries if query.same_head for key in _comparisons(query)],
            self._read_merge_base,
        )
        pending = [query for query in queries if query.since_sha != query.head_sha]
        self._gather(
            self._files,
            [key for query in pending for key in _comparisons(query)],
            self._read_files,
        )
        self._gather(
            self._modes,
            [
                (query.repository, sha)
                for query in pending
                if self._comparable(query)
                for sha in (query.since_sha, query.head_sha)
            ],
            self._read_modes,
        )

    def detect(
        self,
        repository: str,
        number: int,
        base_ref: str,
        since_sha: str,
        head_sha: str,
        since_base: str | None = None,
    ) -> str:
        query = Query(repository, base_ref, since_sha, head_sha, since_base)
        if query.one_comparison:
            return UNCHANGED
        pull = f"{repository}#{number}"
        earlier, later = _comparisons(query)
        if query.same_head:
            first = _known(pull, self._cached(self._merge_bases, earlier, self._read_merge_base))
            second = _known(pull, self._cached(self._merge_bases, later, self._read_merge_base))
            if first is None or second is None:
                return UNKNOWN
            return UNCHANGED if first == second else CHANGED
        before = _known(pull, self._cached(self._files, earlier, self._read_files))
        after = _known(pull, self._cached(self._files, later, self._read_files))
        # Two empty contributions mean the commits already reached the base branch,
        # which proves nothing about whether the pull request changed.
        if before is None or after is None or (not before and not after):
            return UNKNOWN
        if not needs_modes(before, after):
            return UNCHANGED if before == after else CHANGED
        before_modes = with_modes(
            before, _known(pull, self._cached(self._modes, (repository, since_sha), self._read_modes))
        )
        after_modes = with_modes(
            after, _known(pull, self._cached(self._modes, (repository, head_sha), self._read_modes))
        )
        if before_modes is None or after_modes is None:
            return UNKNOWN
        return UNCHANGED if before_modes == after_modes else CHANGED

    def _comparable(self, query: Query) -> bool:
        before, after = (self._files[key] for key in _comparisons(query))
        return isinstance(before, tuple) and isinstance(after, tuple) and needs_modes(before, after)

    def _gather(self, cache: dict[Key, Cached | GitHubError], keys: list[Key], read: Callable[[Key], Cached]) -> None:
        missing = list(dict.fromkeys(key for key in keys if key not in cache))
        # Nothing is caught, so every outcome carries its value, a failed call included, and a fatal one is raised.
        outcomes = map_in_order(partial(_outcome, read), missing, workers=self.workers)
        cache.update(
            (key, cast("Cached | GitHubError", value)) for key, (value, _) in zip(missing, outcomes, strict=True)
        )

    @staticmethod
    def _cached(
        cache: dict[Key, Cached | GitHubError], key: Key, read: Callable[[Key], Cached]
    ) -> Cached | GitHubError:
        if key not in cache:
            cache[key] = _outcome(read, key)
        return cache[key]

    def _read_files(self, key: tuple[str, str, str]) -> ChangedFiles | None:
        repository, base_ref, sha = key
        return changed_files(self._evidence(f"repos/{repository}/compare/{quote(base_ref, safe='/')}...{sha}"))

    def _read_merge_base(self, key: tuple[str, str, str]) -> str | None:
        repository, base_ref, sha = key
        return merge_base(self._evidence(f"repos/{repository}/compare/{quote(base_ref, safe='/')}...{sha}?per_page=1"))

    def _read_modes(self, key: tuple[str, str]) -> dict[str, str] | None:
        repository, sha = key
        return tree_modes(self._evidence(f"repos/{repository}/git/trees/{sha}?recursive=1"))

    def _evidence(self, endpoint: str) -> object:
        """GitHub's answer, or None when it has no such commit or branch; any other failure is raised."""
        return self.client.api_json(endpoint, allow_absent=True)


def _comparisons(query: Query) -> tuple[tuple[str, str, str], tuple[str, str, str]]:
    """The comparisons a query needs, each as its repository, base, and commit: the earlier head with the base it was
    reviewed on, and the later head with the base branch."""
    return (query.repository, query.earlier_base, query.since_sha), (query.repository, query.base_ref, query.head_sha)


def _outcome[Key, Cached](read: Callable[[Key], Cached], key: Key) -> Cached | GitHubError:
    """What `read` returns for `key`, or the GitHub call that failed; a failure in `FATAL_ERROR_KINDS` is raised."""
    try:
        return read(key)
    except GitHubError as exc:
        if exc.kind in FATAL_ERROR_KINDS:
            raise
        return exc


def _known[Cached](pull: str, value: Cached | GitHubError) -> Cached:
    """A read's value, or the `ComparisonError` its failed call makes of the comparison of `pull` that needed it."""
    if isinstance(value, GitHubError):
        raise ComparisonError(pull, value)
    return value
