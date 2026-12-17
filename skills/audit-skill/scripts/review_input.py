"""The skill-audit route's condition: measure each skill folder a pull request changes, held to the review's source
snapshot, and write the measurements that lie on a line the change adds, for the skill-audit reviewer to judge.

    python -B review_input.py --source-root <snapshot>

A review runs it as review-prs' suite condition. Its environment names the pull request's unified diff in
CODE_REVIEW_DIFF_FILE and the file to write in CODE_REVIEW_CONDITION_OUTPUT. It reads the diff, the snapshot's
manifest for the paths it lists but holds no file at, and, through skill_inventory under its review confinement, the
snapshot alone: it follows no link out of it, reads no path the manifest leaves unread, and starts no process.

A changed path belongs to the deepest folder above it named `skills/<name>` whose SKILL.md the snapshot holds; a path
in no such folder is no skill's, and a path git's quoting makes unsafe to place in the snapshot is left out, as
unified_diff refuses it. A skill in an agent folder, such as `.claude/skills/<name>`, is not audited: the snapshot
leaves agent configuration out. Each skill is measured with skill_inventory's `inventory`, `tools`, and `scan` without
the status-line comparison, in diff order, and a skill is started only while TIME_BUDGET_SECONDS have not passed since
the run began, within the review's condition timeout.

Each measurement line is kept by its word's anchor form in ANCHORS: a line naming a file and a line of it is kept when
the change adds that line; one about the frontmatter when the change adds a line of it, and a runtime overclaim also
when it adds a line of the skill's metadata; one about a whole file when the change adds any line of it. A context
line, such as ALLOWED or TOTAL, is kept only beside a kept line of the same skill, and FILE never. A word ANCHORS does
not name ends that skill's measurement as unaudited, so a new word is never kept or dropped unread.

It writes, for each skill with a kept or an unaudited line, `SKILL <folder> added|changed`, `added` when the change
adds its SKILL.md, then its kept lines as skill_inventory prints them, each path the repository's, then its context
lines, then an `UNAUDITED <folder> <reason>` line for each part the measurement left out: `<bucket>: <path> <reason>`
for a bucket of lines skill_inventory withholds, `<command>: <reason>` for a command a refusal or a failure ended, a
path the snapshot leaves unread for its SKILL.md, `agent-configuration: ...` for a skill in an agent folder, and `time
budget: ...` for one the budget left unstarted. The file holds at most OUTPUT_BYTES: whole lines in order while they
fit, then `OMITTED <folder> <count> lines: <WORD>=<n>,...` for each skill whose lines it leaves out while those fit,
and `OMITTED <n> more skills` for the rest.

The skill's text is the pull request author's: skill_inventory writes each line it quotes on one line, so no text of
theirs starts a line of its own, and every line begins with a word of its own.

Prints `SKILLS <found> kept=<skills with a kept line> unaudited=<skills with an unaudited line>`.

Exit status:
  0  it wrote at least one kept measurement line, which opens the route
  1  it wrote one line `CLOSED <reason>`: no skill folder changed, no measured line lies on an added line, or every
     skill it found is unaudited, which closes the route
  2  a usage error or a last line FAILED <reason>, which fails the review
"""

from __future__ import annotations

import argparse
import os
import posixpath
import sys
import time
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))

import frontmatter
import skill_inventory
import snapshot_manifest
from agent_configuration import is_agent_instruction_path
from console import failed_line, run_main
from flat_text import single_line
from removed_statements import added_lines
from text_lines import text_lines
from unified_diff import FileDiff, read_files

# The variables a review sets for a condition, as ejryan89-code-review-core's review_specialists names them.
DIFF_VARIABLE = "CODE_REVIEW_DIFF_FILE"
OUTPUT_VARIABLE = "CODE_REVIEW_CONDITION_OUTPUT"
# The most the condition writes: the bytes core keeps of a condition's file, CONDITION_FILE_BYTES in
# ejryan89-code-review-core's review_specialists, which a test pins.
OUTPUT_BYTES = 32 * 1024
# The longest `CLOSED <reason>` line a review takes as a deliberate close, its line end included.
CLOSED_LINE_BYTES = 4 * 1024
# How long the input measures before it starts no further skill, within the review's 120-second condition timeout.
TIME_BUDGET_SECONDS = 80
# The exit statuses: the route opened, closed with a CLOSED line, or the review failed.
OPENED, CLOSED, FAILURE_STATUS = 0, 1, 2

# The anchor forms, each read by its fields from the left, so free text after them never shifts an anchor.
PATH_LINE = "path-line"  # WORD <path> <line> ...
SCRIPT_LINE = "script-line"  # WORD <script> <line> ...
SKILL_RELATIVE_LINE = "path:line"  # WORD <path below the skill>:<line> ...
SKILL_FILE_LINE = "skill-file-line"  # WORD <line> ..., a line of the skill's SKILL.md
TOOL_LINE = "tool-line"  # WORD <tool> <line> ..., a line of the skill's SKILL.md
FRONTMATTER = "frontmatter"  # the skill's frontmatter
FRONTMATTER_OR_METADATA = "frontmatter-or-metadata"  # the frontmatter, or deploy-meta/<name>.json
SKILL_FILE = "skill-file"  # the skill's SKILL.md, whole
DOCUMENT = "document"  # WORD <count> <path below the skill>, that file whole
CONTEXT = "context"  # kept beside a kept line of the same skill
DROPPED = "dropped"  # never kept
WITHHELD = "withheld"  # WITHHELD <bucket> <path> <reason>: lines the confinement withheld, reported unaudited
UNMEASURED = "unmeasured"  # a line saying a file or the skill could not be measured, reported unaudited
ANCHORED_FORMS = frozenset(
    {
        PATH_LINE,
        SCRIPT_LINE,
        SKILL_RELATIVE_LINE,
        SKILL_FILE_LINE,
        TOOL_LINE,
        FRONTMATTER,
        FRONTMATTER_OR_METADATA,
        SKILL_FILE,
        DOCUMENT,
    }
)
FORMS = (*sorted(ANCHORED_FORMS), CONTEXT, DROPPED, WITHHELD, UNMEASURED)


# Each word skill_inventory prints, with the form its anchor is read by. A test holds it to every word skill_inventory
# prints, so a new word is classified before a review meets it. The status-line words (UNPRINTED, EXIT_*, UNEXPLAINED,
# UNREAD_EXIT, SCRIPT_*) come only from the comparison this input does not run yet; their rows hold their forms for it.
ANCHORS: Mapping[str, str] = {
    **dict.fromkeys(
        (
            "CUE",
            "UNPRINTED",
            "EXIT_MISMATCH",
            "EXIT_UNREAD",
            "SCRIPT_MISSING",
            "SCRIPT_UNREAD",
            "BASH_UNREADABLE",
            "AGENT_UNDEFINED",
            "AGENT_UNDECLARED",
            "UNGUARDED_SUBAGENT",
            "RUNTIME_PROMPT",
            "RUNTIME_PROMPT_UNSAMPLED",
            "SUBAGENT_MODEL",
            "SUBAGENT_EFFORT",
            "PINNED_SUBAGENT",
        ),
        PATH_LINE,
    ),
    **dict.fromkeys(("UNEXPLAINED", "UNREAD_EXIT"), SCRIPT_LINE),
    **dict.fromkeys(
        (
            "NESTED_REFERENCE",
            "DUPLICATE_BLOCK",
            "INLINED_HELPER",
            "OUTSIDE_READ",
            "OUTSIDE_MISSING",
            "OUTSIDE_UNREAD",
        ),
        SKILL_RELATIVE_LINE,
    ),
    "EXPANDS": SKILL_FILE_LINE,
    **dict.fromkeys(("UNGRANTED", "GRANTED_REPOSITORY_CODE", "MISSING_ALLOWED"), TOOL_LINE),
    **dict.fromkeys(
        (
            "UNSCOPED_ALLOWED",
            "UNPAIRED_ALLOWED",
            "SIBLING_FOLDER_ALLOWED",
            "OPEN_PATH_ALLOWED",
            "NO_SCRIPT_ALLOWED",
            "IDLE_ALLOWED",
            "UNUSED_ALLOWED",
            "HIDDEN_ALLOWED",
            "INTERNAL_LISTED",
            "DESCRIPTION",
            "DESCRIPTION_LEAD",
            "INVOCATION",
            "MODEL",
            "NO_TRIGGER_SCENARIO",
        ),
        FRONTMATTER,
    ),
    "RUNTIME_OVERCLAIMED": FRONTMATTER_OR_METADATA,
    "BODY_OVER_500_LINES": SKILL_FILE,
    "DOC_NO_TOC": DOCUMENT,
    **dict.fromkeys(
        (
            # The measurement's own context.
            "TOTAL",
            "DECLARED",
            "DECLARED_UNREADABLE",
            "CARRIED_BY",
            "LEFT_OUT",
            "PLUGIN_CARRIES",
            "PLUGINS_UNREADABLE",
            "ALLOWED",
            "NO_ALLOWED_TOOLS",
            "USED",
            "IMPLIED",
            "REPOSITORY_CODE",
            "RUNTIME",
            "RUNTIME_NEEDS",
            "RUNTIME_UNDECLARED",
            "RUNTIME_UNREADABLE",
            "AGENT",
            "AGENT_TOOLS",
            "AGENT_MODEL",
            "AGENT_CLAUDE_MD",
            "AGENT_HOOK",
            "AGENT_UNREADABLE",
            "PLUGIN_HOOK",
            "PINNED_UNREADABLE",
            "RUNTIME_PROMPT_SAMPLE",
            "RUNTIME_PROMPT_READ",
            "REPLY_BOUNDED",
            "TRIGGER_SCENARIO",
            "TRIGGER_SCENARIO_UNREADABLE",
            # The words of the commands the input does not run: locate's, report's, findings', and provenance's.
            "REPO",
            "SKILL_FILE",
            "SKILL_DIR",
            "SCOPE",
            "PLUGIN",
            "NOT_FOUND",
            "AVAILABLE",
            "AMBIGUOUS",
            "STOP",
            "REPORT",
            "COMMIT",
            "FINDINGS",
            "NO_FINDINGS_FILE",
            "NOT_A_CHECK",
        ),
        CONTEXT,
    ),
    "FILE": DROPPED,
    "WITHHELD": WITHHELD,
    **dict.fromkeys(("UNREADABLE", "NO_MAIN", "FAILED"), UNMEASURED),
}

# Every line of a file the change adds whole, as a copy, with no line read.
EVERY_LINE = range(1, sys.maxsize)
# Why a skill is not measured.
AGENT_FOLDER = "agent-configuration: a review does not audit a skill in an agent folder, which its snapshot leaves out"
OUT_OF_TIME = f"time budget: the input measured for {TIME_BUDGET_SECONDS} seconds before it reached this skill"
NO_SKILL = "no skill folder changed"
NOTHING_ADDED = "no measured line lies on an added line of a changed skill"


@dataclass(frozen=True)
class Target:
    """A skill folder the change reaches, by its path in the repository: `added` when the change adds its SKILL.md,
    else `changed`, and why it is not measured, or empty when it is."""

    folder: str
    state: str
    unaudited: str = ""


@dataclass(frozen=True)
class Change:
    """What the change adds that a skill's lines are anchored on: the skill's folder, the lines added to each file by
    its path in the repository, EVERY_LINE for a file it copies, and its SKILL.md's frontmatter lines, numbered from
    1."""

    folder: str
    added: Mapping[str, Collection[int]]
    frontmatter: range

    @property
    def main(self) -> str:
        return f"{self.folder}/SKILL.md"

    @property
    def metadata(self) -> str:
        """The skill's deploy metadata, which skill_inventory reads two folders above the skill."""
        return posixpath.normpath(
            posixpath.join(self.folder, "..", "..", "deploy-meta", f"{posixpath.basename(self.folder)}.json")
        )

    def has(self, path: str, line: int | None = None) -> bool:
        lines = self.added.get(path, ())
        return bool(lines) if line is None else line in lines


@dataclass(frozen=True)
class Entry:
    """One line the input writes, with the skill folder it belongs to and its first word."""

    folder: str
    word: str
    line: str


def read_diff(text: str, root: Path) -> list[FileDiff]:
    """The files the diff changes that the snapshot can hold; a path unified_diff refuses is no file a reader opens."""
    files, _ = read_files(text, root)
    return files


def _number(text: str) -> int | None:
    return int(text) if text.isascii() and text.isdigit() else None


def _path_and_line(paths: Iterable[str], rest: str, separator: str) -> tuple[str, int] | None:
    """The longest of `paths` that `rest` opens with, followed by `separator` and a line number that ends at a space or
    at the end, with that number; None when none does."""
    for path in sorted(paths, key=len, reverse=True):
        if not rest.startswith(path + separator):
            continue
        number = _number(rest[len(path) + len(separator) :].partition(" ")[0])
        if number is not None:
            return path, number
    return None


def _on_added_line(change: Change, form: str, rest: str) -> bool:
    fields = rest.split(" ")
    if form in (PATH_LINE, SCRIPT_LINE):
        found = _path_and_line(change.added, rest, " ")
        return found is not None and change.has(*found)
    if form == SKILL_RELATIVE_LINE:
        below = {
            path.removeprefix(change.folder + "/"): path
            for path in change.added
            if path.startswith(change.folder + "/")
        }
        found = _path_and_line(below, rest, ":")
        return found is not None and change.has(below[found[0]], found[1])
    if form == SKILL_FILE_LINE:
        number = _number(fields[0])
        return number is not None and change.has(change.main, number)
    if form == TOOL_LINE:
        number = _number(fields[1]) if len(fields) > 1 else None
        return number is not None and change.has(change.main, number)
    in_frontmatter = any(change.has(change.main, line) for line in change.frontmatter)
    if form == FRONTMATTER:
        return in_frontmatter
    if form == FRONTMATTER_OR_METADATA:
        return in_frontmatter or change.has(change.metadata)
    if form == SKILL_FILE:
        return change.has(change.main)
    # DOCUMENT: the count, then the file below the skill, whole.
    return len(fields) > 1 and change.has(f"{change.folder}/{rest.partition(' ')[2]}")


def kept(change: Change, lines: Iterable[str]) -> list[str]:
    """The lines on a line the change adds, in order, then the context lines when any is; ValueError for a word ANCHORS
    does not name, so no line is kept or dropped by a form it was never given."""
    anchored: list[str] = []
    context: list[str] = []
    for line in lines:
        word, _, rest = line.partition(" ")
        form = ANCHORS.get(word)
        if form is None:
            raise ValueError(f"skill_inventory printed {word}, a word review_input.ANCHORS gives no anchor form")
        if form in ANCHORED_FORMS and _on_added_line(change, form, rest):
            anchored.append(line)
        elif form == CONTEXT:
            context.append(line)
    return [*anchored, *context] if anchored else []


def added_in(file: FileDiff) -> Collection[int]:
    """The lines the change adds to a file: those its hunks add, or every line of a copy, whose hunks hold only its
    changes against its source although the change adds it whole."""
    return EVERY_LINE if file.copied_from is not None else frozenset(added_lines(file))


def _candidates(path: str) -> list[str]:
    """Each `.../skills/<name>` folder above `path`, deepest first."""
    parts = path.split("/")
    return ["/".join(parts[: index + 2]) for index in range(len(parts) - 2, -1, -1) if parts[index] == "skills"]


def changed_folders(files: list[FileDiff], root: Path) -> list[Target]:
    """Each skill folder a changed path lies in, in diff order, under the confinement the caller holds."""
    reader = skill_inventory.SnapshotReader(root)
    added = {file.path for file in files if file.old is None}
    found: dict[str, Target] = {}
    for file in files:
        candidates = _candidates(file.path)
        if not candidates:
            continue
        if is_agent_instruction_path(file.path):
            folder = candidates[0]
            found.setdefault(folder, Target(folder, _state(folder, added), AGENT_FOLDER))
            continue
        for folder in candidates:
            if folder in found:
                break
            try:
                present = reader.present(root / folder / "SKILL.md", other_is_absent=True)
            except skill_inventory.Withheld as refused:
                found[folder] = Target(folder, _state(folder, added), refused.stated)
                break
            if present:
                found[folder] = Target(folder, _state(folder, added))
                break
    return list(found.values())


def _state(folder: str, added: set[str]) -> str:
    return "added" if f"{folder}/SKILL.md" in added else "changed"


def _frontmatter_lines(root: Path, folder: str) -> range:
    """The frontmatter's lines of the skill's SKILL.md, its delimiters included, or none."""
    text = skill_inventory.require_text(root / folder / "SKILL.md", skill_inventory.SnapshotReader(root / folder))
    found = frontmatter.split(text_lines(text))
    return range(1, found[1] + 1) if found is not None else range(0)


class Repository:
    """Writes a line skill_inventory printed with the snapshot's place on this machine taken out, so each path in it is
    the repository's."""

    def __init__(self, root: Path) -> None:
        self.prefixes = tuple(dict.fromkeys((f"{root.as_posix().rstrip('/')}/", f"{str(root).rstrip(os.sep)}{os.sep}")))

    def __call__(self, text: str) -> str:
        for prefix in self.prefixes:
            text = text.replace(prefix, "")
        return single_line(text)


def _commands(directory: Path) -> tuple[tuple[str, Callable[[], list[str]]], ...]:
    return (
        ("inventory", lambda: skill_inventory.inventory(directory)),
        ("tools", lambda: skill_inventory.tools(directory / "SKILL.md")),
        ("scan", lambda: skill_inventory.scan([directory], compare_status=False)),
    )


def _reason(error: Exception) -> str:
    return error.stated if isinstance(error, skill_inventory.Withheld) else failed_line(error).removeprefix("FAILED ")


def measure(root: Path, target: Target, files: Mapping[str, Collection[int]]) -> tuple[list[str], list[str]]:
    """The kept lines of one skill and why any part of it went unmeasured, under the confinement the caller holds. Any
    exception a measurement raises leaves that part unaudited, never the review failed."""
    repository = Repository(root)
    unaudited: list[str] = []
    printed: list[str] = []
    for name, command in _commands(root / target.folder):
        try:
            lines = [repository(line) for line in command()]
        except Exception as error:  # noqa: BLE001 - any failure of a measurement leaves it unaudited, named
            unaudited.append(f"{name}: {repository(_reason(error))}")
            continue
        for line in lines:
            word, _, rest = line.partition(" ")
            form = ANCHORS.get(word)
            if form == WITHHELD:
                bucket, _, stated = rest.partition(" ")
                unaudited.append(f"{bucket}: {stated}")
            elif form == UNMEASURED:
                unaudited.append(f"{name}: {line}")
            else:
                printed.append(line)
    try:
        change = Change(target.folder, files, _frontmatter_lines(root, target.folder))
    except Exception as error:  # noqa: BLE001 - a SKILL.md whose frontmatter cannot be placed anchors nothing
        return [], [*unaudited, f"frontmatter: {repository(_reason(error))}"]
    try:
        return kept(change, printed), unaudited
    except ValueError as error:
        return [], [*unaudited, f"anchors: {repository(_reason(error))}"]


def gather(root: Path, text: str, clock: Callable[[], float]) -> tuple[list[Target], list[Entry]]:
    """The skill folders the diff reaches and the entries the input writes for them, under the snapshot's
    confinement; RuntimeContractError for a manifest that cannot be read."""
    start = clock()
    unread = snapshot_manifest.unread_paths(root)
    entries: list[Entry] = []
    with skill_inventory.confined(root, unread):
        files = read_diff(text, root)
        targets = changed_folders(files, root)
        added = {file.path: added_in(file) for file in files if file.new is not None}
        for target in targets:
            lines: list[str] = []
            unaudited = [target.unaudited] if target.unaudited else []
            if not unaudited and clock() - start >= TIME_BUDGET_SECONDS:
                unaudited = [OUT_OF_TIME]
            if not unaudited:
                lines, unaudited = measure(root, target, added)
            if not lines and not unaudited:
                continue
            entries.append(Entry(target.folder, "SKILL", f"SKILL {target.folder} {target.state}"))
            entries += [Entry(target.folder, line.partition(" ")[0], line) for line in lines]
            entries += [
                Entry(target.folder, "UNAUDITED", single_line(f"UNAUDITED {target.folder} {reason}"))
                for reason in unaudited
            ]
    return targets, entries


def _size(lines: Iterable[str]) -> int:
    return sum(len(line.encode("utf-8")) + 1 for line in lines)


def _trailer(cut: list[Entry], budget: int, *, whole: bool) -> list[str] | None:
    """The OMITTED lines that account for `cut` within `budget`: one for each skill, or with `whole` false, each
    skill's while they fit and then one for the skills left; None when they do not fit."""
    counts: dict[str, Counter[str]] = {}
    for entry in cut:
        counts.setdefault(entry.folder, Counter())
        if entry.word != "SKILL":
            counts[entry.folder][entry.word] += 1
    lines = [
        f"OMITTED {folder} {words.total()} lines: {','.join(f'{word}={n}' for word, n in words.items())}"
        for folder, words in counts.items()
        if words
    ]
    for shown in range(len(lines), len(lines) - 1 if whole else -1, -1):
        trailer = lines[:shown] + ([f"OMITTED {len(lines) - shown} more skills"] if shown < len(lines) else [])
        if _size(trailer) <= budget:
            return trailer
    return None


def render(entries: list[Entry], limit: int) -> str:
    """The file the input writes: every entry's line while the whole fits in `limit` bytes; else the longest run of
    them from the start beside an OMITTED line for each skill it leaves lines of out, or, when no run leaves room for
    those, the longest beside as many of them as fit and one OMITTED line for the skills left."""
    lines = [entry.line for entry in entries]
    sizes = [0]
    for line in lines:
        sizes.append(sizes[-1] + _size((line,)))
    for whole in (True, False):
        for count in range(len(lines), -1, -1):
            if sizes[count] > limit:
                continue
            trailer = _trailer(entries[count:], limit - sizes[count], whole=whole)
            if trailer is not None:
                return "".join(f"{line}\n" for line in [*lines[:count], *trailer])
    raise ValueError(f"no OMITTED line fits in {limit} bytes")


def closed_line(reasons: list[str]) -> str:
    """The `CLOSED unaudited: <reasons>` line, cut to CLOSED_LINE_BYTES with its line end."""
    return closed(f"unaudited: {'; '.join(reasons)}")


def closed(reason: str) -> str:
    line = single_line(f"CLOSED {reason}").encode("utf-8")[: CLOSED_LINE_BYTES - 1].decode("utf-8", errors="ignore")
    return f"{line}\n"


def run(root: Path, text: str, output: Path, *, clock: Callable[[], float]) -> int:
    """Measure the skills the diff `text` changes in the snapshot at `root`, write `output`, and give the exit
    status."""
    targets, entries = gather(root, text, clock)
    kept_folders = {entry.folder for entry in entries if entry.word not in ("SKILL", "UNAUDITED")}
    unaudited = [entry.line.removeprefix("UNAUDITED ") for entry in entries if entry.word == "UNAUDITED"]
    if kept_folders:
        written, status = render(entries, OUTPUT_BYTES), OPENED
    elif unaudited:
        written, status = closed_line(unaudited), CLOSED
    else:
        written, status = closed(NOTHING_ADDED if targets else NO_SKILL), CLOSED
    output.write_bytes(written.encode("utf-8"))
    unaudited_folders = {entry.folder for entry in entries if entry.word == "UNAUDITED"}
    print(f"SKILLS {len(targets)} kept={len(kept_folders)} unaudited={len(unaudited_folders)}")
    return status


def _run(arguments: list[str] | None) -> int:
    parser = argparse.ArgumentParser(description="Measure the skill folders a pull request changes.")
    parser.add_argument("--source-root", required=True, type=Path)
    given = parser.parse_args(arguments)
    missing = [variable for variable in (DIFF_VARIABLE, OUTPUT_VARIABLE) if not os.environ.get(variable)]
    if missing:
        print(f"FAILED {' and '.join(missing)} not set; a review sets them for a condition")
        return FAILURE_STATUS
    text = Path(os.environ[DIFF_VARIABLE]).read_bytes().decode("utf-8", errors="replace")
    root = Path(given.source_root).absolute()
    return run(root, text, Path(os.environ[OUTPUT_VARIABLE]), clock=time.monotonic)


def main(arguments: list[str] | None = None) -> int:
    """The exit status, a failure printed as its FAILED line with FAILURE_STATUS, since the 1 run_main would give it
    closes the route rather than failing the review."""
    try:
        return _run(arguments)
    except Exception as error:  # noqa: BLE001 - a condition reports any failure as its FAILED line and FAILURE_STATUS
        print(failed_line(error))
        return FAILURE_STATUS


if __name__ == "__main__":
    run_main(main, newline="\n")
