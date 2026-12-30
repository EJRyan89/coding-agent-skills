"""Post findings the user chose to a pull request as a pending review, or edit a comment of their pending review.

The one command of the suite that writes to GitHub, and only to a review the user has not submitted: GitHub shows a
pending review to its author alone until they submit it in its own interface. It never sends a review `event`, so it
never approves, requests changes, comments, or submits. Without --post it writes nothing to GitHub: it checks
everything, writes the request it would send to a new folder under the temporary directory, and prints it. --post
takes the DIGEST line that run printed; the command builds the request again, checks everything again against
GitHub's state now, and sends it only when the SHA-256 of its destination and its text is that digest, so what it
sends, and where, is what was read. With --post the configuration is the one CODE_REVIEW_CONFIG names, or the default
path, never --config. A command that sets CODE_REVIEW_CONFIG itself does not match the form review-prs grants, so
Claude Code asks before running it.

  review  A pending review of the pull request holding one comment per chosen finding, on the line the finding names,
          on the side the pull request adds. --version V takes findings of archived review vV of the pull request by
          ID, such as F003, or by their report label, such as v2 F003, whose version must be V. --findings-file takes
          findings of a reviewer result, such as the report.findings.json audit-skill writes, by candidate key, such
          as A001; a file naming the placeholder pair audit-skill writes, review-document.local/skill-audit and pull
          request 1, is taken as one for the pull request --repository and --pull name, and any other file must name
          that pull request itself. A comment's body is the finding's title, a blank line, and its body, or its body
          alone for a finding with no title, each with one leading severity label removed, then, for a finding whose
          `cited` names other code than its line, a blank line and `Cited: <path:line>` in a code span.
          Prints PAYLOAD <owner/repo#number> <path>, then COMMENT <finding> <path>:<line> <body> for each comment,
          the body on one line, each character of it that renders as nothing, such as U+202E or U+034F, shown as
          its escape, such as \\u202e, then DIGEST <sha256>; with --post, then PENDING <review id> <address>, then
          POSTED <finding> <path>:<line> <node id> for each comment, read back from the pending review and matched to
          its finding by path, line, and body exactly, the node ID edit takes. A finding no comment matches, or a read
          that fails after the post, is named on a line UNLISTED <reason> instead: the review was created, and edit
          then needs the comment's node ID from elsewhere. The request holds the body as it is.
  edit    The body of comment --comment, a GraphQL node ID, of the user's pending review of the pull request, set to
          the text of --body-file (UTF-8), with one leading severity label removed. It reads no record, so it adds or
          removes no Cited line: the body is the file's text.
          Prints PAYLOAD <owner/repo#number> <path>, EDIT <node id> <path>:<line>, whose line is an outdated comment's
          original one, or - when GitHub gives neither, BODY <body on one line, as COMMENT shows one>, then
          DIGEST <sha256>; with --post, then EDITED <node id>.

Before anything is written to GitHub, each command refuses a repository the code-review configuration does not name
and a pull request that is not open. review also refuses a finding the record or the file does not hold, a record or
file whose head is not the pull request's head now (after a push, review again and post from the new review), a head
that moved while its diff was read, and a finding on a line the pull request does not add or change at that head,
naming each. A finding on a binary file the change touches, which a review names at its line 1 though the diff shows
it no line, is refused as one no review comment can be placed on, with its remedy: post it by hand as a comment on the
file. That is a stated limit: GitHub places a pending review's comment only on a line its diff shows, and this command
sends no other kind of write. edit also refuses a comment that is not one of the user's pending review of the pull
request. --post refuses a digest that is not the request's. A refusal sends nothing.

A FAILED line after the request went out says so: a write whose answer was lost fails as one whose outcome is
unknown, and an answer that is not a pending review, or names another comment, fails naming what GitHub answered.
Either may have been applied, so check the pull request before running --post again.

Exit status:
  0  the command printed its facts, a post among them whose comments' node IDs it names, in part or not at all, on
     an UNLISTED line
  1  a last line FAILED <reason>
  2  a usage error
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import hashlib
import re
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, NamedTuple

import file_presence
import json_reader
import private_folder
import whole_number
from flat_text import flat_text, single_line
from git_client import GitError
from github_client import GitHubError, Runner, subprocess_runner
from name_lists import listed_names
from review_archive import ArchiveError, every_version, pull_directory, record_paths
from review_binaries import shows_no_line
from review_config import (
    SKILL_AUDIT_PULL_NUMBER,
    SKILL_AUDIT_REPOSITORY,
    load_config,
    validate_repository_identity,
)
from review_github import (
    GitHubClient,
    comment_update_request,
    pending_review_endpoint,
    pending_review_payload,
    request_text,
    write_request,
)
from review_io import PersistenceError, content_reason
from review_records import (
    FINDING_ID,
    cited_place,
    cites_elsewhere,
    code_span,
    validate_adapter_result,
    validate_record_pair,
)
from review_run import Services, failure_reason
from review_snapshot import read_pull_diff
from review_specialists import parse_unified_diff
from review_vocabularies import SEVERITIES, SEVERITY_SECTIONS

# A finding's label in its review report: v<review version> <finding ID>.
REPORT_LABEL = re.compile(rf"v([1-9][0-9]*) ({FINDING_ID.pattern})")
# The severity words a record and its report write, and audit-skill's report headings: a record's value, such as
# MUST_FIX, the report's label of it, such as MUST FIX, and its section's title, such as SUGGESTIONS. Longest first, so
# SUGGESTIONS is not read as SUGGESTION.
SEVERITY_WORDS = sorted(
    {*SEVERITIES, *(severity.replace("_", " ") for severity in SEVERITIES), *(title for _, title in SEVERITY_SECTIONS)},
    key=len,
    reverse=True,
)
_WORDS = "|".join(re.escape(word) for word in SEVERITY_WORDS)
# One leading severity label, in capitals as those write it, marked as a label: bold, bracketed, or followed by a
# colon. A word that only begins the prose, such as "Suggestions for naming", is not one.
LEADING_LABEL = re.compile(rf"(?:\*\*(?:{_WORDS}):?\*\*|\[(?:{_WORDS})\]|(?:{_WORDS}):)(?::|[ \t]+[-—:])?[ \t]*")
# The most characters GitHub takes in a review comment's body.
BODY_LIMIT = 65536
FOLDER_PREFIX = "code-review-post-"


class PostError(ValueError):
    """A refusal before anything is written to GitHub; the message says why."""


@dataclass(frozen=True)
class Chosen:
    """A chosen finding: the name the user gave it, its path and line, and its comment's body."""

    name: str
    path: str
    line: int
    body: str


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--config", type=Path, help="the code-review configuration naming the repositories and the archive"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    review = commands.add_parser("review")
    edit = commands.add_parser("edit")
    for command in (review, edit):
        command.add_argument("--repository", required=True)
        command.add_argument("--pull", type=whole_number.argument(1), required=True)
        command.add_argument(
            "--post", metavar="DIGEST", help="send the request whose SHA-256 the run without it printed"
        )
    source = review.add_mutually_exclusive_group(required=True)
    source.add_argument("--version", type=whole_number.argument(1), help="the archived review version")
    source.add_argument("--findings-file", type=Path, help="a reviewer result, such as audit-skill's findings file")
    review.add_argument("findings", nargs="+", metavar="FINDING")
    edit.add_argument("--comment", required=True, help="the GraphQL node ID of a comment of your pending review")
    edit.add_argument("--body-file", type=Path, required=True)
    return parser


def without_label(text: str) -> str:
    """`text` with one severity label at its start, and the separator after it, removed; a label anywhere else is
    the text's own."""
    label = LEADING_LABEL.match(text)
    return text if label is None else text[label.end() :]


def comment_body(name: str, title: str | None, body: str, finding: Mapping[str, Any] | None = None) -> str:
    """A comment's text: the title, a blank line, and the body, each without a leading severity label, or the body
    alone without a title; then, for a `finding` whose `cited` names other code than the line the comment sits on, a
    last paragraph `Cited: <path:line>` in a code span, so GitHub, which places a comment only on a line the pull
    request changes, still points at the code, and a path can neither end the span nor mention anyone. Refused when
    it holds no text or is longer than GitHub takes, the Cited line counted."""
    parts = [part for part in (without_label(title) if title else "", without_label(body)) if part.strip()]
    if not parts:
        raise PostError(f"{name} has no text but its severity label")
    if finding is not None and cites_elsewhere(finding):
        parts.append(f"Cited: {code_span(cited_place(finding['cited']))}")
    text = "\n\n".join(parts)
    if len(text) > BODY_LIMIT:
        raise PostError(f"{name}'s comment is {len(text)} characters, more than the {BODY_LIMIT} GitHub takes")
    return text


def configured(config: dict[str, Any], repository: str) -> str:
    """The repository's identity when the configuration names it; refused otherwise."""
    identity = validate_repository_identity(repository)
    if identity not in config["repositories"]:
        raise PostError(f"{identity} is not a configured repository; name one the code-review configuration names")
    return identity


def unique(names: list[str], identifiers: list[str] | None = None) -> list[str]:
    """`names`, refused when two of them name one finding, by `identifiers`, the finding each names, or by the names
    themselves."""
    keys = names if identifiers is None else identifiers
    repeated = sorted({name for name, key in zip(names, keys, strict=True) if keys.count(key) > 1})
    if repeated:
        raise PostError(f"each finding is chosen once; {listed_names(repeated)} name one finding more than once")
    return names


def record_ids(version: int, names: list[str]) -> list[tuple[str, str]]:
    """Each chosen finding of review `version` as the name given and its finding ID; a report label must name that
    version, and anything else must be a finding ID."""
    chosen = []
    for name in names:
        label = REPORT_LABEL.fullmatch(name)
        if label is not None:
            named = whole_number.read(label[1], PostError(f"{name!r} names a review version too long to read"))
            if named != version:
                raise PostError(f"{name!r} names review v{named}, not v{version}")
            chosen.append((name, label[2]))
        elif FINDING_ID.fullmatch(name):
            chosen.append((name, name))
        else:
            raise PostError(f"{name!r} is not a finding ID, such as F001, or a report label, such as v{version} F001")
    unique([name for name, _ in chosen], [identifier for _, identifier in chosen])
    return chosen


def record_findings(root: Path, repository: str, pull: int, version: int, names: list[str]) -> tuple[str, list[Chosen]]:
    """The head review `version` of the pull request reviewed, and each chosen finding of it."""
    chosen = record_ids(version, names)
    directory = pull_directory(root, repository, pull)
    json_path, markdown_path = record_paths(directory, version)
    if not file_presence.is_present(json_path):
        # A version missing below the latest is a record gone from the archive, which every_version names.
        every_version(directory)
        raise PostError(f"{repository}#{pull} has no review v{version} in the archive: no {json_path}")
    record = validate_record_pair(json_path, markdown_path)
    if validate_repository_identity(record["repository"]) != repository or record["pull_request"]["number"] != pull:
        raise PostError(f"review v{version} in {repository}#{pull}'s folder is a review of another pull request")
    findings = {finding["id"]: finding for finding in record["findings"]}
    missing = [name for name, identifier in chosen if identifier not in findings]
    if missing:
        raise PostError(f"review v{version} of {repository}#{pull} has no finding {', '.join(missing)}")
    picked = [findings[identifier] for _, identifier in chosen]
    return record["pull_request"]["head_sha"], [
        Chosen(name, item["path"], item["line"], comment_body(name, item.get("title"), item["body"], item))
        for (name, _), item in zip(chosen, picked, strict=True)
    ]


def file_request(value: Any, repository: str, pull: int) -> tuple[str, int]:
    """The repository and pull request a findings file is validated against: the placeholder pair audit-skill writes,
    or the pull request the arguments name; a file naming any other pair is refused."""
    named = value.get("repository") if isinstance(value, dict) else None
    number = value.get("pull_number") if isinstance(value, dict) else None
    if not isinstance(named, str) or not isinstance(number, int) or isinstance(number, bool):
        return repository, pull
    if (named.lower(), number) == (SKILL_AUDIT_REPOSITORY, SKILL_AUDIT_PULL_NUMBER):
        return SKILL_AUDIT_REPOSITORY, SKILL_AUDIT_PULL_NUMBER
    if (named.lower(), number) != (repository, pull):
        raise PostError(
            f"the findings file names {flat_text(named)}#{number}, neither {repository}#{pull} nor the placeholder "
            f"{SKILL_AUDIT_REPOSITORY}#{SKILL_AUDIT_PULL_NUMBER} audit-skill writes"
        )
    return repository, pull


def file_findings(path: Path, repository: str, pull: int, names: list[str]) -> tuple[str, list[Chosen]]:
    """The head a reviewer result was measured at, and each chosen finding of it by candidate key."""
    try:
        value = json_reader.read_file(path)
    except json_reader.CONTENT_ERRORS as exc:
        raise PostError(f"the findings file {path} is not valid JSON: {content_reason(exc)}") from exc
    expected_repository, expected_pull = file_request(value, repository, pull)
    head = value.get("head_sha") if isinstance(value, dict) else None
    result = validate_adapter_result(
        value,
        expected_repository=expected_repository,
        expected_number=expected_pull,
        expected_head_sha=head if isinstance(head, str) else "",
    )
    findings = {finding["candidate_key"]: finding for finding in result["findings"]}
    missing = [name for name in unique(names) if name not in findings]
    if missing:
        raise PostError(f"the findings file has no finding {listed_names(missing)}")
    return result["head_sha"], [
        Chosen(
            name,
            findings[name]["path"],
            findings[name]["line"],
            comment_body(name, None, findings[name]["body"], findings[name]),
        )
        for name in names
    ]


def open_pull(client: GitHubClient, repository: str, pull: int) -> dict[str, Any]:
    """The pull request as GitHub gives it; refused unless it is open."""
    state = client.get_pull(repository, pull)
    if state["state"] != "OPEN":
        raise PostError(f"{repository}#{pull} is {state['state'].lower()}, not open")
    return state


def open_head(client: GitHubClient, repository: str, pull: int) -> str:
    """The pull request's head; refused unless it is open."""
    head: str = open_pull(client, repository, pull)["headRefOid"]
    return head


class DiffLines(NamedTuple):
    """The lines a pull request adds or changes at its head, by path, and the paths whose diff shows no line."""

    added: dict[str, set[int]]
    unshown: set[str]


def added_lines(
    client: GitHubClient, config: dict[str, Any], repository: str, number: int, pull: dict[str, Any]
) -> DiffLines:
    """The lines the pull request adds or changes at its head, by path, from its diff as prepare read it for the
    review (`read_pull_diff`): GitHub's diff endpoint, or, for a pull request over one of its limits, git in the
    repository's configured checkout, else GitHub's files API. Refused when its head moves while its diff is read."""
    head = pull["headRefOid"]
    entry = config["repositories"][repository]
    checkout = Path(entry["checkout_path"]) if entry.get("checkout_path") else None
    diff = read_pull_diff(repository, number, pull, checkout, Services(github=client)).text
    after = open_head(client, repository, number)
    if after != head:
        raise PostError(f"{repository}#{number}'s head moved from {head} to {after} while its diff was read; run again")
    parsed = parse_unified_diff(diff)
    return DiffLines(
        {path: set(entry["added"]) for path, entry in parsed.items()},
        {path for path, entry in parsed.items() if shows_no_line(entry["block"])},
    )


def check_lines(chosen: list[Chosen], lines: DiffLines, repository: str, pull: int, head: str) -> None:
    """Refuse every finding no review comment can be placed on, naming each: one on a file whose diff shows no
    line, such as a binary, with the remedy of commenting on the file by hand, and any other on a line the pull request
    does not add or change."""
    unshown = [item for item in chosen if item.path in lines.unshown]
    off = [
        item for item in chosen if item.path not in lines.unshown and item.line not in lines.added.get(item.path, set())
    ]
    reasons = [
        f"{flat_text(item.name)} is on {flat_text(item.path)}:{item.line}, a file whose diff shows no line, such "
        "as a binary, which a review comment cannot be placed on: post it by hand as a comment on the file"
        for item in unshown
    ]
    if off:
        places = "; ".join(f"{flat_text(item.name)} is on {flat_text(item.path)}:{item.line}" for item in off)
        reasons.append(f"{places}: a line {repository}#{pull} does not add or change at {head}")
    if reasons:
        raise PostError("; ".join(reasons))


def digest_of(destination: str, value: dict[str, Any]) -> str:
    """The SHA-256 of where a request goes, a line, and the request file's text: a digest drafted for one pull request
    is no other's, even for an identical request."""
    return hashlib.sha256(f"{destination}\n{request_text(value)}".encode()).hexdigest()


def edit_destination(repository: str, pull: int) -> str:
    """Where an edit goes: GraphQL's mutation, for a comment of the pull request's pending review."""
    return f"graphql repos/{repository}/pulls/{pull}"


def check_digest(destination: str, value: dict[str, Any], expected: str | None) -> str:
    digest = digest_of(destination, value)
    if expected is not None and expected != digest:
        raise PostError(
            f"the request's digest is {digest}, not {flat_text(expected)}: something changed since it was read; run "
            "without --post and read the drafts again"
        )
    return digest


def new_folder() -> Path:
    return Path(tempfile.mkdtemp(prefix=FOLDER_PREFIX, dir=private_folder.temporary_directory()))


def review(args: argparse.Namespace, config: dict[str, Any], client: GitHubClient) -> list[str]:
    repository = configured(config, args.repository)
    if args.version is not None:
        root = Path(config["archive_root"])
        reviewed, chosen = record_findings(root, repository, args.pull, args.version, args.findings)
        source = f"review v{args.version} reviewed"
    else:
        reviewed, chosen = file_findings(args.findings_file, repository, args.pull, args.findings)
        source = "the findings file was measured at"
    pull = open_pull(client, repository, args.pull)
    head: str = pull["headRefOid"]
    if reviewed != head:
        raise PostError(
            f"{source} {reviewed}, but {repository}#{args.pull}'s head is now {head}; review it again at its head "
            "and post from that review"
        )
    check_lines(chosen, added_lines(client, config, repository, args.pull, pull), repository, args.pull, head)
    payload = pending_review_payload(head, [{"path": c.path, "line": c.line, "body": c.body} for c in chosen])
    digest = check_digest(pending_review_endpoint(repository, args.pull), payload, args.post)
    folder = new_folder()
    lines = [f"COMMENT {flat_text(c.name)} {flat_text(c.path)}:{c.line} {flat_text(c.body)}" for c in chosen]
    target = f"{repository}#{args.pull}"
    if args.post is None:
        path = write_request(folder, "review.json", payload)
        return [f"PAYLOAD {target} {path}", *lines, f"DIGEST {digest}"]
    identifier, address, path = client.create_pending_review(repository, args.pull, payload, folder)
    pending = f"PENDING {identifier} {flat_text(address)}"
    return [
        f"PAYLOAD {target} {path}",
        *lines,
        f"DIGEST {digest}",
        pending,
        *posted(client, repository, args.pull, identifier, chosen),
    ]


def posted(client: GitHubClient, repository: str, pull: int, review: int, chosen: list[Chosen]) -> list[str]:
    """A POSTED line naming the node ID of each chosen finding's comment in the pending review just created, read back
    from GitHub, and an UNLISTED line naming what could not be read or matched. The post is done, so neither fails the
    run.

    A finding is matched only to a comment with its path, line, and body exactly, never by a guess: comments that
    agree in all three are alike, so they pair in order, and a finding whose comment GitHub holds otherwise, such as
    with its line breaks rewritten, is named unlisted."""
    try:
        held = client.posted_review_comments(repository, pull, review)
    except GitHubError as exc:
        return [
            "UNLISTED the pending review was created, but its comments' node IDs were not read: " + failure_reason(exc)
        ]
    lines = []
    unmatched = []
    for item in chosen:
        match = next(
            (
                comment
                for comment in held
                if (comment["path"], comment["line"], comment["body"]) == (item.path, item.line, item.body)
            ),
            None,
        )
        if match is None:
            unmatched.append(item.name)
            continue
        held.remove(match)
        lines.append(f"POSTED {flat_text(item.name)} {flat_text(item.path)}:{item.line} {flat_text(match['node_id'])}")
    if unmatched:
        lines.append(
            f"UNLISTED {listed_names(unmatched)} {'matches' if len(unmatched) == 1 else 'match'} no comment of pending "
            f"review {review} by path, line, and body; give edit its node ID"
        )
    return lines


def read_body(path: Path) -> str:
    """The body file's text, decoded as UTF-8 with an optional byte-order mark, as an editor on Windows may save one,
    which is no part of the body, and without a leading severity label; refused when it is not UTF-8, holds a NUL
    character, holds nothing, or is longer than GitHub takes. Anything but a regular file in its place, such as a FIFO,
    whose open would wait for a writer, or a folder, is `file_presence.NotAFile`, raised before anything opens it."""
    file_presence.is_present(path)  # NotAFile for a FIFO, socket, device, or folder, before anything opens it
    try:
        text = path.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise PostError(f"the body file {path} is not UTF-8 text: {exc}") from exc
    if "\x00" in text:
        raise PostError(f"the body file {path} holds a NUL character, which no comment body holds")
    return comment_body(f"the body file {path}", None, text)


def edit(args: argparse.Namespace, config: dict[str, Any], client: GitHubClient) -> list[str]:
    repository = configured(config, args.repository)
    body = read_body(args.body_file)
    open_head(client, repository, args.pull)
    comment = client.pending_review_comment(repository, args.pull, args.comment)
    request = comment_update_request(comment.node_id, body)
    digest = check_digest(edit_destination(repository, args.pull), request, args.post)
    folder = new_folder()
    place = f"{flat_text(comment.path)}:{comment.line if comment.line is not None else '-'}"
    lines = [f"EDIT {comment.node_id} {place}", f"BODY {flat_text(body)}", f"DIGEST {digest}"]
    target = f"{repository}#{args.pull}"
    if args.post is None:
        return [f"PAYLOAD {target} {write_request(folder, 'edit.json', request)}", *lines]
    written = client.update_pending_comment(comment, body, folder)
    return [f"PAYLOAD {target} {written}", *lines, f"EDITED {comment.node_id}"]


def main(arguments: list[str] | None = None, runner: Runner = subprocess_runner) -> int:
    parser = build_parser()
    args = parser.parse_args(arguments)
    if args.post is not None and args.config is not None:
        parser.error(
            "--post reads the configuration CODE_REVIEW_CONFIG names, or the default path, never --config; "
            "run without --config"
        )
    try:
        config = load_config(args.config)
        client = GitHubClient(runner)
        lines = review(args, config, client) if args.command == "review" else edit(args, config, client)
    except (
        GitHubError,
        GitError,
        ArchiveError,
        PersistenceError,
        private_folder.UnsafeFolderError,
        OSError,
        ValueError,
    ) as exc:
        print(f"FAILED {flat_text(failure_reason(exc))}")
        return 1
    print("\n".join(single_line(line) for line in lines))
    return 0


if __name__ == "__main__":
    run_main(main)
