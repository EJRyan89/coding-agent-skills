"""A reviewer's way to search the head commit's source, and to the rest of it when its run's snapshot is lazy.

On the checkout route, `prepare` writes only the changed files, the analyzer settings, and every path holding one of
review_snapshot's UPFRONT_CHARACTERS, a `$` or a character of the reviewer guard's VALUE_BREAKS, into the snapshot and
lists every other path the snapshot can hold, with its blob id, in the snapshot's manifest. A reviewer whose prompt
names these commands reads any other file, and searches the commit, through them. A snapshot that holds every file
already has only the search, over the snapshot's own files, which serves a reviewer the runtime gives no Grep or Glob,
as Claude Code does not give a subagent that lists Bash on macOS, Linux, and WSL:

  python -B "<this script>" source-file --run "<run>" --role "<role>" --path='<path>'
      Writes the head file at <path> into the snapshot from the commit, by the blob id the manifest lists, and
      prints `SOURCE_FILE <absolute path>` to Read; `EXCLUDED <path> <reason>` when the snapshot leaves it out; or
      `FAILED <reason>`, as for a path the commit does not hold. Nothing here counts the fetch: the reviewer
      guard counts the Read of the file it prints, which is how the reviewer reaches the file's content.
  python -B "<this script>" source-search --run "<run>" --role "<role>" --pattern='<pattern>'
      Prints `MATCH <path>:<line>: <text>` for each line of the commit's files that matches the extended regular
      expression, in the paths the snapshot can hold, then `MATCHES <n>`, or `MATCHES more than <n>` when it stopped.
      The reviewer guard counts the search as one search by the role when it allows the command, so this script
      writes no read log: it cannot tell which attempt at the role started it.

The reviewer fills in <path> or <pattern> inside the single quotes, where neither Bash nor PowerShell expands
anything, and writes each single quote of its own as review_guard's QUOTE_IN_VALUE, `'"'"'`, which both shells read
as one quote. `filled` fills one in so, and the guard allows that spelling alone. Claude Code still asks before a
granted command in which a `$` stands before a letter, as in `'a$b'`, even inside single quotes, though a backtick,
`$(`, `${`, and a double quote there run unasked, so the prompt tells a reviewer to write a dollar sign in a pattern
as `[$]` and the guard denies a pattern that does not. A path holding one is asked about, so `prepare` writes every
path holding a `$` into a lazy snapshot from the start, where the reviewer reads it without this command. The guard
denies in every review a path holding one of its VALUE_BREAKS (a line break, NUL, or a PowerShell smart single quote),
so `prepare` writes such a path up front too.

The reviewer guard allows exactly these two commands for a reviewer's own run and role (see review_guard.py). The
blob is read from the repository the run names in `run.json` as `source_repository`: the configured checkout, or the
copy of a fixture's repository in the run; a run that names none has a whole snapshot. Each command prints one fact
per line.

Exit status:
  0  SOURCE_FILE, EXCLUDED, or the MATCH lines and MATCHES were printed
  1  a last line FAILED <reason>
  2  a usage error
"""

from __future__ import annotations

import argparse
import errno
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import file_presence
import json_writer
from atomic_file import read_refusals, while_refused
from console import run_main
from executable_locator import PYTHON
from flat_text import single_line
from path_containment import resolved_path
from review_guard import QUOTE_IN_VALUE, ROLE_ID, RUN_FILE, RUN_PREFIX, run_version_refusal, unquotable_command_path
from review_io import PersistenceError, read_json
from review_runtime import RuntimeContractError, fetch_source_file, search_source
from typed_fields import FieldError, FieldReader

SCRIPT = Path(__file__).resolve()
# Python named as review-prs's rendered grant names it, by the platform's command.
FILE_COMMAND = PYTHON + ' -B "{script}" source-file --run "{run}" --role "{role}" --path=\'<path>\''
SEARCH_COMMAND = PYTHON + ' -B "{script}" source-search --run "{run}" --role "{role}" --pattern=\'<pattern>\''
PLACEHOLDERS = ("<path>", "<pattern>")


class SourceError(ValueError):
    pass


class SourceFieldError(FieldError, SourceError):
    """A run or request field of the wrong kind."""


READ = FieldReader(SourceFieldError)


def source_commands(run: Path, role: str, *, script: Path | str = SCRIPT) -> tuple[str, str]:
    """The two commands a role's prompt names, with <path> and <pattern> for the reviewer to fill in. `script` is this
    file, spelled as the prompt should give it. A run or script path the commands' double quotes cannot keep, as
    review_guard's `unquotable_command_path` judges it, raises RuntimeContractError naming it and the remedy, so
    prepare refuses the run before any reviewer starts rather than give it commands the guard denies or a shell runs
    with another path."""
    for which, path in (("run", run), ("script", script)):
        refusal = unquotable_command_path(which, path)
        if refusal is not None:
            raise RuntimeContractError(refusal)
    return (
        FILE_COMMAND.format(script=script, run=run, role=role),
        SEARCH_COMMAND.format(script=script, run=run, role=role),
    )


def filled(command: str, value: str) -> str:
    """A command source_commands gives with its <path> or <pattern> filled in as a reviewer's prompt says: the value
    inside the single quotes, each single quote of its own written as review_guard's QUOTE_IN_VALUE."""
    for placeholder in PLACEHOLDERS:
        head, found, tail = command.rpartition(placeholder)
        if found:
            return head + value.replace("'", QUOTE_IN_VALUE) + tail
    raise ValueError(f"the command holds neither {' nor '.join(PLACEHOLDERS)}: {command}")


def _require_run_file(run: Path) -> None:
    """Return once run.json is a file in `run`; otherwise raise a SourceError naming why: a run.json it cannot stat, or
    a folder in its place, named so, never as a folder that holds no run, and one that is not there as a folder that
    holds no run.

    The check is tried again after `atomic_file.while_refused`'s waits while it finds no run.json, the waits a read
    marked `replaced` gets, since on Windows `check`'s replace of the file may hide its name for a moment, so a run that
    holds run.json throughout is never refused as one that holds none. A run.json missing throughout is refused once
    the waits are spent, and anything else at once."""
    path = run / RUN_FILE

    def reason() -> str | None:
        found = file_presence.refusal_reason(path)
        if found == file_presence.MISSING:
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(path))
        return found

    try:
        found = while_refused(reason, read_refusals(replaced=True))
    except FileNotFoundError:
        raise SourceError(f"{run} is not a review run: it holds no {RUN_FILE} file") from None
    if found is not None:
        raise SourceError(f"{run}'s {RUN_FILE} {found}")


def _run(run: Path, role: str) -> tuple[Path | None, str, str]:
    """The run's source repository, None for a whole snapshot, and its request's repository and head, once the run is
    a prepared review run of this release's schema version and the role is one of its roles. Its check and read of
    run.json are each marked `replaced`, since `check` replaces the file while a reviewer's source command reads it."""
    run = resolved_path(run)
    if not run.name.startswith(RUN_PREFIX):
        raise SourceError(f"{run} is not a review run")
    _require_run_file(run)
    try:
        state = READ.json_object(read_json(run / RUN_FILE, replaced=True), "run")
        refusal = run_version_refusal(run, READ.integer(state.get("schema_version"), "run.schema_version"))
        if refusal is not None:
            raise SourceError(f"the review run {run} could not be read: {refusal}")
        request = READ.json_object(
            read_json(Path(READ.string(state.get("request_path"), "run.request_path")), reviewer_written=True),
            "request",
        )
        name = READ.string(request.get("repository"), "request.repository")
        pull = READ.json_object(request.get("pull_request"), "request.pull_request")
        head = READ.hex_digest(pull.get("head_sha"), "request.pull_request.head_sha", 40, 64)
        roles = READ.array(state.get("roles", []), "run.roles", READ.json_object)
        repository = READ.optional(READ.string, state.get("source_repository"), "run.source_repository")
    except (PersistenceError, FieldError) as exc:
        raise SourceError(f"the review run {run} could not be read: {exc}") from exc
    if not ROLE_ID.fullmatch(role) or role not in {item.get("id") for item in roles}:
        raise SourceError(f"the review run has no role {role}")
    if repository is not None:
        # A repository it cannot stat is the stat's OSError, never a folder that is not there.
        try:
            present = file_presence.is_directory(Path(repository))
        except file_presence.NotADirectory:
            raise SourceError(f"the run's source repository {repository} is not a directory") from None
        if not present:
            raise SourceError(f"the run's source repository {repository} does not exist")
    return (None if repository is None else Path(repository)), name, head


def source_file(run: Path, role: str, relative: str) -> list[str]:
    """The file a reviewer asked for, by the snapshot path it prints for the reviewer to Read, which the guard counts:
    a document held as its extracted text, as a PDF is, is held beside the path the reviewer named."""
    repository, name, head = _run(run, role)
    if repository is None:
        raise SourceError("this run's snapshot holds every file already; read it under SOURCE_ROOT")
    source = resolved_path(run) / "source"
    found = fetch_source_file(repository, source, relative, repository=name, commit=head, staging=resolved_path(run))
    if isinstance(found, str):
        return [f"EXCLUDED {json_writer.dumps(relative)} {found}"]
    return [f"SOURCE_FILE {found}"]


def source_search(run: Path, role: str, pattern: str) -> list[str]:
    if not pattern or "\n" in pattern or "\r" in pattern:
        raise SourceError("the pattern must be one non-empty line")
    repository, name, head = _run(run, role)
    matches, more = search_source(repository, resolved_path(run) / "source", pattern, repository=name, commit=head)
    lines = [f"MATCH {path}:{number}: {text}" for path, number, text in matches]
    return [*lines, f"MATCHES more than {len(lines)}; narrow the pattern" if more else f"MATCHES {len(lines)}"]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0] if __doc__ else None)
    commands = parser.add_subparsers(dest="command", required=True)
    source_file = commands.add_parser("source-file")
    source_search = commands.add_parser("source-search")
    for command in (source_file, source_search):
        command.add_argument("--run", type=Path, required=True)
        command.add_argument("--role", required=True)
    source_file.add_argument("--path", required=True)
    source_search.add_argument("--pattern", required=True)
    return parser


def main(arguments: list[str] | None = None) -> int:
    args = _parser().parse_args(arguments)
    try:
        if args.command == "source-file":
            lines = source_file(args.run, args.role, args.path)
        else:
            lines = source_search(args.run, args.role, args.pattern)
    except (SourceError, RuntimeContractError, OSError, json_writer.JsonWriteRefused) as exc:
        print(single_line(f"FAILED {exc}"))
        return 1
    for line in lines:
        print(single_line(line))
    return 0


if __name__ == "__main__":
    run_main(main)
