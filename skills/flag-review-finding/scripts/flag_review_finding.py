"""Command-line interface for the structured code-review flag store.

Every command prints one fact per line:
  add       ADDED <id>. A pull request is named with its repository, and a review version with its finding; a flag
            that names a finding is refused unless that review of the pull request is archived and has that finding,
            and names that review by its record's payload hash.
            --finding takes the finding's report label, as findings prints it (v2 F003), or its ID (F003) beside
            --review-version; a --review-version beside a label must be the version the label names.
            A category or body past its length limit is refused, naming the limit, and so is a write that would take
            the store past the size it is read at.
  edit      EDITED <id>. Only an open flag is edited, and only its category and body change. --category and --body
            take no value of their own: each says that a new one follows the flag ID, in the order the options stand.
  resolve   RESOLVED <id>, or ALREADY_RESOLVED <id> when the flag was resolved earlier; it keeps that resolution
  list      FLAG <id> <category> <target> <body> per open flag, then COUNT <n>. The target is <owner/repo>,
            followed by #<pull>, v<version>, and the finding as far as the flag names them, or - when it names no
            repository or pull request. The body is collapsed to one line and cut to 160 characters.
  findings  FINDING v<version> <finding> <severity> <path>:<line> <headline> per open or unverified finding of a
            pull request, labelled as its review report labels it, then COUNT <n>. The headline is the finding's
            title, or its body cut like a flag's; the path is collapsed to one line.
A value that begins with - follows -- after the options. No command takes free text joined to an option, as in
--body="<rationale>": Claude Code reads braces such as {0,4} there as brace expansion, whatever is granted.
add, edit, and resolve refuse a category, body, or resolution holding a straight or curly double quote, a backtick, a
dollar sign, a backslash, or a control character or line separator, which the shell changes inside the double quotes
SKILL.md passes it in, before anything is read or stored.
add, edit, and resolve refuse a flag store inside a skills directory, the one these scripts run from or one the
deployer owns, one that is read-only, or anything but a file, before they change anything, the lock's folder beside the
store included.

Exit status:
  0  the command printed its facts
  1  a last line FAILED <reason>
  2  a usage error
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import re
from typing import Any, cast

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))

import file_presence
import json_writer
import whole_number
from double_quotes import UNSAFE_ARGUMENT, UNSAFE_TEXT
from executable_locator import RelativeEnvironmentPath
from flat_text import flat_text, single_line
from review_archive import ArchiveError, every_version, pull_directory, pull_records, record_paths
from review_config import ConfigurationError, load_config
from review_flags import (
    FlagAlreadyResolved,
    FlagError,
    add_flag,
    default_flags_path,
    edit_flag,
    load_store,
    resolve_flag,
    validate_target,
)
from review_io import PersistenceError
from review_records import (
    FINDING_ID,
    RecordError,
    carried_findings,
    ledger_display_id,
    payload_hash,
    validate_record_pair,
)

BODY_LIMIT = 160
# A finding's label in its review report and on a findings line: v<review version> <finding ID>.
REPORT_LABEL = re.compile(rf"v([1-9][0-9]*) ({FINDING_ID.pattern})")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--store",
        type=Path,
        help="defaults to CODE_REVIEW_FLAGS or the standard flag store",
    )
    parser.add_argument(
        "--config", type=Path, help="the code-review configuration naming the archive; defaults to CODE_REVIEW_CONFIG"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add")
    add.add_argument("category")
    add.add_argument("body")
    add.add_argument("--repository")
    add.add_argument("--pull", type=whole_number.argument(1))
    add.add_argument(
        "--review-version",
        type=whole_number.argument(1),
        help="the version of the review whose report gave the finding ID; required with a --finding ID",
    )
    add.add_argument("--finding", help="the finding's report label, such as v2 F003, or its ID, such as F003")
    commands.add_parser("list")
    findings = commands.add_parser("findings")
    findings.add_argument("--repository", required=True)
    findings.add_argument("--pull", type=whole_number.argument(1), required=True)
    edit = commands.add_parser("edit")
    edit.add_argument("--category", dest="fields", action="append_const", const="category", help="its value follows")
    edit.add_argument("--body", dest="fields", action="append_const", const="body", help="its value follows")
    edit.add_argument("flag_id")
    edit.add_argument("values", nargs="*", metavar="value", help="one for each option, in the options' order")
    resolve = commands.add_parser("resolve")
    resolve.add_argument("flag_id")
    resolve.add_argument("resolution")
    return parser


def target(flag: dict[str, Any]) -> str:
    """Where the flag points: owner/repo#pull, then the review version and finding it names, or -."""
    text = (flag["repository"] or "") + (f"#{flag['pull_number']}" if flag["pull_number"] is not None else "")
    if flag["review_version"] is not None:
        text += f" v{flag['review_version']}"
    if flag["finding_id"]:
        text += f" {flat_text(flag['finding_id'])}"
    return text.strip() or "-"


def cut(text: str) -> str:
    """Text on one line, cut to BODY_LIMIT characters."""
    text = flat_text(text)
    return text if len(text) <= BODY_LIMIT else text[: BODY_LIMIT - 1].rstrip() + "…"


def flag_line(flag: dict[str, Any]) -> str:
    return f"FLAG {flag['id']} {flat_text(flag['category'])} {target(flag)} {cut(flag['body'])}"


def named_finding(review_version: int | None, finding: str | None) -> tuple[int | None, str | None]:
    """The review version and finding ID that --finding names: a report label carries its review version, and
    anything else is a finding ID that --review-version gives the version of, left for validate_target to check."""
    match = REPORT_LABEL.fullmatch(finding) if finding is not None else None
    if match is None:
        return review_version, finding
    refused = FlagError(f"Report label {finding!r} names a review version too long to read")
    version = whole_number.read(match[1], refused)
    if review_version not in (None, version):
        raise FlagError(f"Report label {finding!r} names review version {version}, not {review_version}")
    return version, match[2]


def check_finding(config: Path | None, repository: str, pull: int, version: int, finding_id: str) -> str:
    """The payload hash of review `version` of the pull request, as archived; refuse a finding that review does not
    have."""
    directory = pull_directory(Path(load_config(config)["archive_root"]), repository, pull)
    json_path, markdown_path = record_paths(directory, version)
    try:
        present = file_presence.is_present(json_path)
    except OSError as exc:
        raise FlagError(f"Review v{version} of {repository}#{pull} could not be read: {exc}") from exc
    if not present:
        # A version missing below the latest is a record gone from the archive, which every_version names.
        every_version(directory)
        raise FlagError(f"{repository}#{pull} has no review v{version} in the archive")
    record = validate_record_pair(json_path, markdown_path)
    if finding_id not in {finding["id"] for finding in record["findings"]}:
        raise FlagError(f"Review v{version} of {repository}#{pull} has no finding {finding_id}")
    return payload_hash(record)


def finding_lines(config: Path | None, repository: str, pull: int) -> list[str]:
    """The open and unverified findings of a pull request's finding ledger, each under the label its report shows:
    the version and ID where it first appeared, and the place it was last reported."""
    records = pull_records(Path(load_config(config)["archive_root"]), repository, pull)
    if not records:
        raise FlagError(f"{repository}#{pull} has no review in the archive")
    lines = [
        f"FINDING {ledger_display_id(item['id'])} {item['severity']} {flat_text(item['path'])}:{item['line']} "
        f"{cut(item.get('title') or item['body'])}"
        for item in carried_findings(records)
    ]
    return [*lines, f"COUNT {len(lines)}"]


def refuse_unkept(**values: str | None) -> None:
    """Refuse, before anything is read or stored, a category, rationale, or resolution holding what a double-quoted
    argument does not keep: SKILL.md passes each inside double quotes, where the shell expands or ends them at such a
    character, so what reached the script may not be what the user said. A blank value is left to the store's own
    refusal, which names what is required."""
    for what, value in values.items():
        if value is not None and value.strip() and UNSAFE_ARGUMENT.search(value):
            raise FlagError(
                f"A flag {what} must hold no {UNSAFE_TEXT}, which the shell expands or ends its double quotes at or a "
                "line cannot carry; restate it without them"
            )


def edited_fields(fields: list[str], values: list[str]) -> dict[str, str]:
    """The new value of each field edit's options name, taken in the options' order."""
    if len(set(fields)) != len(fields) or len(values) != len(fields):
        raise FlagError(
            "edit takes --category, --body, or both, once each, and after the flag ID one value for each, in the same "
            "order"
        )
    return dict(zip(fields, values, strict=True))


def run(args: argparse.Namespace) -> list[str]:
    if args.command == "add":
        refuse_unkept(category=args.category, rationale=args.body)
    if args.command == "resolve":
        refuse_unkept(resolution=args.resolution)
    if args.command == "findings":
        return finding_lines(args.config, args.repository, args.pull)
    if args.command == "add":
        review_version, finding = named_finding(args.review_version, args.finding)
        review_sha256 = None
        if finding is not None:
            validate_target(args.repository, args.pull, review_version, finding)
            # validate_target refuses a finding without its review version.
            review_sha256 = check_finding(args.config, args.repository, args.pull, cast(int, review_version), finding)
        flag = add_flag(
            args.store,
            category=args.category,
            body=args.body,
            repository=args.repository,
            pull_number=args.pull,
            review_version=review_version,
            finding_id=finding,
            review_sha256=review_sha256,
        )
        return [f"ADDED {flag['id']}"]
    if args.command == "edit":
        edited = edited_fields(args.fields or [], args.values)
        category, body = edited.get("category"), edited.get("body")
        refuse_unkept(category=category, rationale=body)
        flag = edit_flag(args.store, args.flag_id, category=category, body=body)
        return [f"EDITED {flag['id']}"]
    if args.command == "resolve":
        try:
            flag = resolve_flag(args.store, args.flag_id, args.resolution)
        except FlagAlreadyResolved as exc:
            return [f"ALREADY_RESOLVED {exc.flag_id}"]
        return [f"RESOLVED {flag['id']}"]
    flags = [item for item in load_store(args.store)["flags"] if item["status"] == "open"]
    return [*(flag_line(flag) for flag in flags), f"COUNT {len(flags)}"]


def main(arguments: list[str] | None = None) -> int:
    args = build_parser().parse_args(arguments)
    try:
        # The standard store is found only when no --store names one, so a store given by path needs no home.
        if args.store is None:
            args.store = default_flags_path()
        lines = run(args)
    except (
        RelativeEnvironmentPath,
        FlagError,
        ConfigurationError,
        PersistenceError,
        RecordError,
        ArchiveError,
        OSError,
        json_writer.JsonWriteRefused,
    ) as exc:
        print(f"FAILED {flat_text(str(exc))}")
        return 1
    print("\n".join(single_line(line) for line in lines))
    return 0


if __name__ == "__main__":
    run_main(main)
