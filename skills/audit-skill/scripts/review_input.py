"""The skill-audit route's condition: measure each skill folder a pull request changes, held to the review's source
snapshot, and write the measurements that lie on a line the change adds, with their context, and a skill's context
alone when the change adds a line to its Markdown, for the skill-audit reviewer to judge.

    python -B review_input.py --source-root <snapshot>

A review runs it as review-prs' suite condition. Its environment names the pull request's unified diff in
CODE_REVIEW_DIFF_FILE and the file to write in CODE_REVIEW_CONDITION_OUTPUT. It reads the diff, the snapshot's manifest
for the paths it lists but holds no file at, and, through skill_inventory under its review confinement, the snapshot
alone: it follows no link out of it, reads no path the manifest leaves unread, and starts no process.

A changed path belongs to the deepest folder above it named `skills/<name>` whose SKILL.md the snapshot holds, and a
skill's deploy metadata `deploy-meta/<name>.json` to the folder `skills/<name>` beside it; a path in no such folder is
no skill's. A file with a path unified_diff refuses, as one that could land outside the snapshot, is measured in no
skill. Its refusal opens the route wherever the path lies: the author chose it, and it may be one side of a rename whose
other side is a skill's. `skills` and `deploy-meta` are matched as git names them, letter case included, as the deployer
reads a source tree. A skill whose folder lies in an agent folder, such as `.claude/skills/<name>`, is out of scope,
judged by its folder: the snapshot leaves agent configuration out, so it is left out of the file, and a change that
reaches only such skills closes the route naming the first, quoted. A path in an agent folder inside a skill's folder,
as `skills/<name>/.claude/skills/<other>` is, is that skill's: only a path whose outermost skill folder lies in an agent
folder is out of scope. An instruction file inside a skill's folder, such as its AGENTS.md, is that skill's like any
other file. Each skill is measured with skill_inventory's `inventory`, `tools`, and `scan` without the status-line
comparison, in diff order, and a skill is started only while TIME_BUDGET_SECONDS have not passed since the run began,
within the review's condition timeout.

Each measurement line is kept by its word's anchor form in ANCHORS: a line naming a file and a line of it is kept when
the change adds that line, under any of the changed paths the line may open with; one about the frontmatter when the
change adds a line of it, and a runtime overclaim also when it adds a line of the skill's metadata; one about a whole
file when the change adds any line of it. A file the change copies or renames counts as added whole, and
so does one whose changed lines GitHub gives no patch for, since any of its lines may be an added one. A context line,
such as ALLOWED or TOTAL, is kept beside a kept line of the same skill, and also when the change adds a line to a file
skill_inventory's FILE line names as the skill's `main` or a `doc`, its Markdown, whose text the reviewer judges from
the text though no measurement names it; FILE itself is never kept. A word ANCHORS does not name ends that skill's
measurement as unaudited, so a new word is never kept or dropped unread.

It first names each refused path, `REFUSED "<path>": <reason>; judge it from the diff`, quoted as JSON, at most
unified_diff.UNREAD_BYTES of them with an `OMITTED <n> more files not read` line for the rest. It then writes, for each
skill with a kept or an unaudited line, `SKILL <folder> added|changed`, `added` when the change adds, copies, or renames
its SKILL.md, then its kept lines as skill_inventory prints them, each path the repository's, then its context lines,
then an `UNAUDITED <folder> <reason>` line for each part the measurement left out: `<bucket>: <path> <reason>` for a
bucket of lines skill_inventory withholds, `<command>: <reason>` for a command a refusal or a failure ended or a line it
printed saying a part could not be read, a path the snapshot leaves unread for its SKILL.md, and `time budget: ...` for
one the budget left unstarted. The file holds at most OUTPUT_BYTES: whole lines in order while they fit, then `OMITTED
<folder> <count> lines: <WORD>=<n>,...` for each skill whose lines it leaves out while those fit, and `OMITTED <n> more
skills` for the rest.

The skill's text and its folder's name are the pull request author's: each line is written flattened to one line, so no
text of theirs starts a line of its own, and every line begins with a word of its own. A path the confinement refuses as
outside the snapshot is named from the snapshot, as `../<path>`, or not at all when it shares no folder with it, so no
place on this machine is written.

Prints `SKILLS <found> kept=<skills with a kept line> unaudited=<skills with an unaudited line>`.

A measurement that fails as skill_inventory's command line states a failure, that the confinement refuses, or that
prints a line saying a part could not be read, leaves its part of the skill unaudited. An unaudited part never closes
the route: the author controls what makes a part unaudited, so the reviewer is started to report it. The one exception
is the `listing` bucket skill_inventory withholds whole when the confinement refuses the read of the skill's trigger
scenario, whatever refused it, a path the snapshot leaves out or one leading out of it: the words that bucket holds
anchor on the frontmatter, so it is unaudited only when the change adds a line of the skill's frontmatter, as every
word anchored there needs, and a change that only removes a frontmatter line adds none. A frontmatter the input cannot
read keeps it unaudited, so the route stays open when the input cannot tell. A scenario the snapshot holds but
skill_inventory cannot use is a TRIGGER_SCENARIO_UNREADABLE line, unaudited on any change as every unread part is. Any
other exception is a defect, which ends the run with its FAILED line at exit 1 and no CLOSED line written, a close
the review refuses, so it fails.

Exit status:
  0  it wrote at least one kept measurement or context line, UNAUDITED line, or line naming a refused path, which opens
     the route
  1  it wrote one line `CLOSED <reason>`: no path was refused, and no skill folder changed, every skill it reaches lies
     in an agent folder, or no changed skill has a measured line on an added line or an added line of its Markdown, and
     none of it is unaudited, which closes the route; or a last line FAILED <reason> for a defect, with no CLOSED line
     written, which fails the review
  2  a usage error or a last line FAILED <reason> for a diff, output, snapshot, or manifest it cannot read or write,
     which fails the review
"""

from __future__ import annotations

import sys
from pathlib import Path, PurePath

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))
from console import failed_line, run_main

import argparse
import os
import posixpath
import time
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))

import file_presence
import frontmatter
import json_writer
import skill_inventory
import snapshot_manifest
import whole_number
from agent_configuration import is_agent_instruction_path
from diff_paths import DiffPathError
from dotnet_solution import FileRefused
from flat_text import single_line
from path_containment import posix_within
from removed_statements import added_lines
from unified_diff import FileDiff, read_files, refusal_line, unread_lines

# The variables a review sets for a condition.
CONDITION_DIFF_VARIABLE = "CODE_REVIEW_DIFF_FILE"
CONDITION_OUTPUT_VARIABLE = "CODE_REVIEW_CONDITION_OUTPUT"
DUPLICATION_ALLOWED = {
    "CONDITION_DIFF_VARIABLE": (
        "skills/ejryan89-code-review-core/scripts/review_specialists.py sets it for a condition, and "
        ".claude/skills/review-repository/scripts/conditions.py reads it too; importing review_specialists would "
        "reach, through its imports, the gh and pdftotext calls of ejryan89-code-review-core, which a condition "
        "that starts no process must not reach, so each side of the protocol names it"
    ),
    "CONDITION_OUTPUT_VARIABLE": (
        "skills/ejryan89-code-review-core/scripts/review_specialists.py sets it for a condition, and "
        ".claude/skills/review-repository/scripts/conditions.py reads it too; importing review_specialists would "
        "reach, through its imports, the gh and pdftotext calls of ejryan89-code-review-core, which a condition "
        "that starts no process must not reach, so each side of the protocol names it"
    ),
}
# The most the condition writes: the bytes a review keeps of a condition's file, review_specialists'
# CONDITION_FILE_BYTES, which a test pins.
OUTPUT_BYTES = 32 * 1024
# How long the input measures before it starts no further skill, within the review's 120-second condition timeout.
TIME_BUDGET_SECONDS = 80
# The exit statuses: the route opened, closed with a CLOSED line, or the review failed.
OPENED = 0
CLOSED = 1
FAILURE_STATUS = 2
# The failures a measurement states, as skill_inventory's command line reports each, and the confinement's refusal:
# each leaves that part of the skill unaudited. Any other exception is a defect, which fails the review.
MEASUREMENT_ERRORS = (skill_inventory.Withheld, skill_inventory.InputError, FileRefused, OSError)
# The failures the input states of its own: its diff, its output, the snapshot, or the snapshot's manifest it cannot
# read or write. A measurement's own OSError is a MEASUREMENT_ERRORS one, caught before it reaches here.
INPUT_ERRORS = (OSError, snapshot_manifest.RuntimeContractError, DiffPathError)
# main catches the input's own failures alone: json_writer.dumps writes only a folder or a path of the diff, in run,
# which _run decodes with errors="replace", so it holds no lone surrogate, all dumps refuses in a string.
CONTENT_ERRORS_ALLOWED = {
    "main": (
        "json_writer.dumps quotes a folder or a path of a diff decoded with errors='replace', which holds no lone "
        "surrogate, so a refusal is a defect, which run_main writes as FAILED with exit 1 and no CLOSED line"
    ),
}
# The reads outside a reader bound to the snapshot: the review's own files, and the diff's paths placed in it.
TREE_READ_ALLOWED = {
    "gather": (
        "unified_diff.read_files reads no file: it resolves each path the diff names against the snapshot, through "
        "diff_paths.snapshot_path, only to refuse one that could land outside it, under the review's confinement; "
        "snapshot_manifest.unread_paths reads the snapshot's manifest, a file the review wrote beside the snapshot's "
        "files, before the confinement it names the unread paths for begins",
        ("run",),
    ),
    "_run": (
        "reads the diff the review wrote and names in CODE_REVIEW_DIFF_FILE, outside the snapshot, before any read "
        "of it",
        ("main",),
    ),
}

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
CONTEXT = "context"  # kept beside a kept line of the same skill, or when the change adds a line to its main or a doc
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
            "CARRIED_BY",
            "LEFT_OUT",
            "PLUGIN_CARRIES",
            "ALLOWED",
            "NO_ALLOWED_TOOLS",
            "USED",
            "IMPLIED",
            "REPOSITORY_CODE",
            "RUNTIME",
            "RUNTIME_NEEDS",
            "RUNTIME_UNDECLARED",
            "AGENT",
            "AGENT_TOOLS",
            "AGENT_MODEL",
            "AGENT_CLAUDE_MD",
            "AGENT_HOOK",
            "PLUGIN_HOOK",
            "RUNTIME_PROMPT_SAMPLE",
            "RUNTIME_PROMPT_READ",
            "REPLY_BOUNDED",
            "TRIGGER_SCENARIO",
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
    # A part of the skill the measurement could not read, so nothing it would have found there is printed.
    **dict.fromkeys(
        (
            "UNREADABLE",
            "NO_MAIN",
            "FAILED",
            "DECLARED_UNREADABLE",
            "PLUGINS_UNREADABLE",
            "RUNTIME_UNREADABLE",
            "AGENT_UNREADABLE",
            "PINNED_UNREADABLE",
            "TRIGGER_SCENARIO_UNREADABLE",
        ),
        UNMEASURED,
    ),
}

# Every line of a file the change adds whole, as a copy or a rename, with no line read.
EVERY_LINE = range(1, sys.maxsize)
# The longest `CLOSED <reason>` line a review takes as a deliberate close, its line end included.
CLOSED_LINE_BYTES = 4 * 1024
# Why a skill is not measured, and why the route closes on a change that reaches only skills in agent folders.
AGENT_FOLDER = "agent-configuration: a review does not audit a skill in an agent folder, which its snapshot leaves out"
OUT_OF_TIME = f"time budget: the input measured for {TIME_BUDGET_SECONDS} seconds before it reached this skill"
NO_SKILL = "no skill folder changed"
NOTHING_ADDED = "no measured line lies on an added line of a changed skill, and none adds a line to its Markdown"
# The kinds of file, as skill_inventory's FILE line names them, whose text the reviewer judges from the text: a line the
# change adds to one keeps the skill's context lines though no measured line lies on it.
TEXT_KINDS = frozenset({"main", "doc"})
# The bucket skill_inventory withholds whole when the confinement refuses the read of the skill's trigger scenario,
# whatever refused it. Its words anchor on the frontmatter, so it is unaudited only when the change adds a frontmatter
# line.
LISTING_BUCKET = "listing"


@dataclass(frozen=True)
class Target:
    """A skill folder the change reaches, by its path in the repository: `added` when the change adds its SKILL.md,
    else `changed`, why it is not measured, or empty when it is, and whether it lies in an agent folder, out of
    scope."""

    folder: str
    state: str
    unaudited: str = ""
    agent: bool = False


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

    @property
    def touches_frontmatter(self) -> bool:
        """Whether the change adds a line of the skill's frontmatter, which every word anchored on it needs."""
        return any(self.has(self.main, line) for line in self.frontmatter)


@dataclass(frozen=True)
class Entry:
    """One line the input writes, with the skill folder it belongs to and its first word."""

    folder: str
    word: str
    line: str


def _number(text: str) -> int | None:
    return whole_number.parse(text)


def _readings(paths: Iterable[str], rest: str, separator: str) -> list[tuple[str, int]]:
    """Each of `paths` that `rest` opens with, followed by `separator` and a line number that ends at a space or at the
    end, with that number: two changed paths, one the other followed by a space and a number, give a line two."""
    found = []
    for path in paths:
        if rest.startswith(path + separator):
            number = _number(rest[len(path) + len(separator) :].partition(" ")[0])
            if number is not None:
                found.append((path, number))
    return found


def _on_added_line(change: Change, form: str, rest: str) -> bool:
    fields = rest.split(" ")
    if form in (PATH_LINE, SCRIPT_LINE):
        return any(change.has(path, line) for path, line in _readings(change.added, rest, " "))
    if form == SKILL_RELATIVE_LINE:
        below = {
            path.removeprefix(change.folder + "/"): path
            for path in change.added
            if posix_within(path, change.folder, strict=True)
        }
        return any(change.has(below[path], line) for path, line in _readings(below, rest, ":"))
    if form == SKILL_FILE_LINE:
        number = _number(fields[0])
        return number is not None and change.has(change.main, number)
    if form == TOOL_LINE:
        number = _number(fields[1]) if len(fields) > 1 else None
        return number is not None and change.has(change.main, number)
    in_frontmatter = change.touches_frontmatter
    if form == FRONTMATTER:
        return in_frontmatter
    if form == FRONTMATTER_OR_METADATA:
        return in_frontmatter or change.has(change.metadata)
    if form == SKILL_FILE:
        return change.has(change.main)
    # DOCUMENT: the count, then the file below the skill, whole.
    return len(fields) > 1 and change.has(f"{change.folder}/{rest.partition(' ')[2]}")


def _adds_text(change: Change, rest: str) -> bool:
    """Whether the change adds a line to the file a FILE line names, `<kind> <size> <tokens> <path below the skill>`,
    when its kind is one of TEXT_KINDS."""
    kind, _, rest = rest.partition(" ")
    fields = rest.split(" ", 2)
    return kind in TEXT_KINDS and len(fields) == 3 and change.has(f"{change.folder}/{fields[2]}")


def kept(change: Change, lines: Iterable[str]) -> list[str]:
    """The lines on a line the change adds, in order, then the context lines when any is or when the change adds a
    line to the skill's Markdown; ValueError for a word ANCHORS does not name, so no line is kept or dropped by a form
    it was never given."""
    anchored: list[str] = []
    context: list[str] = []
    text = False
    for line in lines:
        word, _, rest = line.partition(" ")
        form = ANCHORS.get(word)
        if form is None:
            raise ValueError(f"skill_inventory printed {word}, a word review_input.ANCHORS gives no anchor form")
        if form in ANCHORED_FORMS and _on_added_line(change, form, rest):
            anchored.append(line)
        elif form == CONTEXT:
            context.append(line)
        elif word == "FILE":
            text = text or _adds_text(change, rest)
    return [*anchored, *context] if anchored or text else []


def _whole(file: FileDiff) -> bool:
    """Whether the change brings the file in whole at its path: a copy, or a rename, whose hunks hold only its changes
    against its source although nothing was there before."""
    return file.copied_from is not None or (file.old is not None and file.new is not None and file.old != file.new)


def added_in(file: FileDiff) -> Collection[int]:
    """The lines the change adds to a file: those its hunks add, or every line of one it brings in whole, or whose
    changed lines GitHub gives no patch for, any of which may be one the change adds."""
    return EVERY_LINE if _whole(file) or file.left_out else frozenset(added_lines(file))


def _candidates(path: str) -> list[str]:
    """Each `.../skills/<name>` folder above `path`, deepest first, or, for a skill's deploy metadata
    `.../deploy-meta/<name>.json`, the folder `.../skills/<name>` beside it."""
    parts = path.split("/")
    if len(parts) >= 2 and parts[-2] == "deploy-meta" and parts[-1].endswith(".json"):
        name = parts[-1].removesuffix(".json")
        return [] if name in ("", ".", "..") else ["/".join([*parts[:-2], "skills", name])]
    return ["/".join(parts[: index + 2]) for index in range(len(parts) - 2, -1, -1) if parts[index] == "skills"]


def changed_folders(files: list[FileDiff], root: Path) -> list[Target]:
    """Each skill folder a changed path lies in, in diff order, under the confinement the caller holds."""
    reader = skill_inventory.SnapshotReader(root)
    added = {file.path for file in files if file.old is None or _whole(file)}
    found: dict[str, Target] = {}
    for file in files:
        agent = None
        for folder in _candidates(file.path):
            if folder in found:
                break
            # The folder is judged, never the changed file's own name: an AGENTS.md in a skill is the skill's. A folder
            # in an agent folder gives way to a skill folder above it, whose file it then is.
            if is_agent_instruction_path(f"{folder}/SKILL.md"):
                agent = folder
                continue
            try:
                present = reader.present(root / folder / "SKILL.md", other_is_absent=True)
            except skill_inventory.Withheld as refused:
                found[folder] = Target(folder, _state(folder, added), refused.stated)
                break
            if present:
                found[folder] = Target(folder, _state(folder, added))
                break
        else:
            if agent is not None:
                found.setdefault(agent, Target(agent, _state(agent, added), agent=True))
    return list(found.values())


def _state(folder: str, added: set[str]) -> str:
    return "added" if f"{folder}/SKILL.md" in added else "changed"


def frontmatter_lines(root: Path, folder: str) -> range:
    """The frontmatter's lines of the skill's SKILL.md, its delimiters included, or none."""
    text = skill_inventory.require_text(root / folder / "SKILL.md", skill_inventory.SnapshotReader(root / folder))
    found = frontmatter.split(frontmatter.document_lines(text))
    return range(1, found[1] + 1) if found is not None else range(0)


class Repository:
    """Writes a line skill_inventory printed with the snapshot's place on this machine taken out, as named or as the
    system resolves it, each with `/` and with `\\`, so each path in it is the repository's, and a path the
    confinement refuses as outside the snapshot named from it."""

    def __init__(self, root: PurePath, resolved: PurePath) -> None:
        self.places = tuple(dict.fromkeys(place.as_posix().rstrip("/") for place in (root, resolved)))
        self.prefixes = tuple(
            dict.fromkeys(prefix for place in self.places for prefix in (f"{place}/", place.replace("/", "\\") + "\\"))
        )

    def __call__(self, text: str) -> str:
        for prefix in self.prefixes:
            text = text.replace(prefix, "")
        return single_line(text)

    def outside(self, path: str) -> str:
        """`path`, which lies outside the snapshot, as `../` steps up from the place it shares the most folders with,
        or empty when it shares none, so no place on this machine is written."""
        parts = path.replace("\\", "/").split("/")
        best = ""
        shared = 1
        for place in self.places:
            above = place.split("/")
            common = 0
            while common < min(len(parts), len(above)) and parts[common] == above[common]:
                common += 1
            if common > shared:
                shared = common
                best = "/".join([".."] * (len(above) - common) + parts[common:])
        return best

    def stated(self, text: str) -> str:
        """A refusal as stated, `<path> <reason>`, with a path outside the snapshot named from it."""
        suffix = f" {skill_inventory.OUTSIDE_SNAPSHOT}"
        if text.endswith(suffix):
            named = self.outside(text.removesuffix(suffix))
            text = f"{named} {skill_inventory.OUTSIDE_SNAPSHOT}" if named else skill_inventory.OUTSIDE_SNAPSHOT
        return self(text)


def _commands(directory: Path) -> tuple[tuple[str, Callable[[], list[str]]], ...]:
    return (
        ("inventory", lambda: skill_inventory.inventory(directory)),
        ("tools", lambda: skill_inventory.tools(directory / "SKILL.md")),
        ("scan", lambda: skill_inventory.scan([directory], compare_status=False)),
    )


def _reason(error: Exception, repository: Repository) -> str:
    if isinstance(error, skill_inventory.Withheld):
        return repository.stated(error.stated)
    return repository(failed_line(error).removeprefix("FAILED "))


def measure(
    confinement: skill_inventory.Confinement, target: Target, files: Mapping[str, Collection[int]]
) -> tuple[list[str], list[str]]:
    """The kept lines of one skill and why any part of it went unmeasured, under the confinement the caller holds. A
    failure a measurement states leaves that part unaudited; any other exception is a defect, which passes on."""
    root = confinement.root
    repository = Repository(root, confinement.resolved)
    unaudited: list[str] = []
    listing: list[str] = []
    printed: list[str] = []
    for name, command in _commands(root / target.folder):
        try:
            lines = [repository(line) for line in command()]
        except MEASUREMENT_ERRORS as error:
            unaudited.append(f"{name}: {_reason(error, repository)}")
            continue
        for line in lines:
            word, _, rest = line.partition(" ")
            form = ANCHORS.get(word)
            if form == WITHHELD:
                bucket, _, stated = rest.partition(" ")
                (listing if bucket == LISTING_BUCKET else unaudited).append(f"{bucket}: {repository.stated(stated)}")
            elif form == UNMEASURED:
                unaudited.append(f"{name}: {line}")
            else:
                printed.append(line)
    try:
        change = Change(target.folder, files, frontmatter_lines(root, target.folder))
    except (*MEASUREMENT_ERRORS, frontmatter.FrontmatterError) as error:
        return [], [*unaudited, *listing, f"frontmatter: {_reason(error, repository)}"]
    if listing and change.touches_frontmatter:
        unaudited += listing
    try:
        return kept(change, printed), unaudited
    except ValueError as error:
        return [], [*unaudited, f"anchors: {_reason(error, repository)}"]


def gather(root: Path, text: str, clock: Callable[[], float]) -> tuple[list[Target], list[Entry], list[str]]:
    """The skill folders the diff reaches, the entries the input writes for them, and each path the diff reader
    refused, under the snapshot's confinement; RuntimeContractError for a manifest that cannot be read."""
    start = clock()
    unread = snapshot_manifest.unread_paths(root)
    entries: list[Entry] = []
    with skill_inventory.confined(root, unread) as confinement:
        files, refused = read_files(text, root)
        targets = changed_folders(files, root)
        added = {file.path: added_in(file) for file in files if file.new is not None}
        for target in (target for target in targets if not target.agent):
            lines: list[str] = []
            unaudited = [target.unaudited] if target.unaudited else []
            if not unaudited and clock() - start >= TIME_BUDGET_SECONDS:
                unaudited = [OUT_OF_TIME]
            if not unaudited:
                lines, unaudited = measure(confinement, target, added)
            if not lines and not unaudited:
                continue
            field = folder_field(target.folder)
            entries.append(Entry(target.folder, "SKILL", single_line(f"SKILL {field} {target.state}")))
            entries += [Entry(target.folder, line.partition(" ")[0], line) for line in lines]
            entries += [
                Entry(target.folder, "UNAUDITED", single_line(f"UNAUDITED {field} {reason}")) for reason in unaudited
            ]
    return targets, entries, refused


def folder_field(folder: str) -> str:
    """A skill folder as one field of a line: as it is, or, when it holds a blank or a double quote, in double quotes
    with JSON's escapes, so a name such as `skills/x 0 lines: none; real` never reads as a folder and more fields."""
    if any(character.isspace() for character in folder) or '"' in folder:
        return json_writer.dumps(folder, ensure_ascii=False)
    return folder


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
        single_line(
            f"OMITTED {folder_field(folder)} {words.total()} lines: "
            f"{','.join(f'{word}={n}' for word, n in words.items())}"
        )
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


def closed(reason: str) -> str:
    """The `CLOSED <reason>` line on one line, cut to CLOSED_LINE_BYTES with its line end."""
    line = single_line(f"CLOSED {reason}").encode("utf-8")[: CLOSED_LINE_BYTES - 1].decode("utf-8", errors="ignore")
    return f"{line}\n"


def close_reason(targets: list[Target]) -> str:
    """Why the route closes on a change whose skills wrote nothing: NO_SKILL for none, NOTHING_ADDED when one lies
    outside an agent folder, else AGENT_FOLDER with the count of those skills when there are several, then the first's
    folder quoted, so nothing its name holds reads as a count or a reason, and a cut line keeps the count."""
    if not targets:
        return NO_SKILL
    agent = [target.folder for target in targets if target.agent]
    if len(agent) < len(targets):
        return NOTHING_ADDED
    first = json_writer.dumps(agent[0], ensure_ascii=False)
    return f"{AGENT_FOLDER}: " + (f"{len(agent)} skills, the first {first}" if len(agent) > 1 else first)


def run(root: Path, text: str, output: Path, *, clock: Callable[[], float]) -> int:
    """Measure the skills the diff `text` changes in the snapshot at `root`, write `output`, and give the exit
    status."""
    targets, entries, refused = gather(root, text, clock)
    unread = unread_lines([refusal_line(path, "no skill it belongs to was measured") for path in refused])
    kept_folders = {entry.folder for entry in entries if entry.word not in ("SKILL", "UNAUDITED")}
    if entries or refused:
        written, status = unread + render(entries, OUTPUT_BYTES - len(unread.encode("utf-8"))), OPENED
    else:
        written, status = closed(close_reason(targets)), CLOSED
    output.write_bytes(written.encode("utf-8"))
    unaudited_folders = {entry.folder for entry in entries if entry.word == "UNAUDITED"}
    print(single_line(f"SKILLS {len(targets)} kept={len(kept_folders)} unaudited={len(unaudited_folders)}"))
    return status


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Measure the skill folders a pull request changes.")
    parser.add_argument("--source-root", required=True, type=Path)
    return parser


# Built once, as the module is imported: building a parser asks gettext for its titles, which under any locale but C
# looks for the interpreter's message catalogue, a file outside the snapshot, while parsing arguments it takes asks
# nothing, so a run reads no path outside the snapshot whatever the machine's locale.
PARSER = _parser()


def _run(arguments: list[str] | None) -> int:
    given = PARSER.parse_args(arguments)
    missing = [name for name in (CONDITION_DIFF_VARIABLE, CONDITION_OUTPUT_VARIABLE) if not os.environ.get(name)]
    if missing:
        print(single_line(f"FAILED {' and '.join(missing)} not set; a review sets them for a condition"))
        return FAILURE_STATUS
    text = file_presence.read_regular(Path(os.environ[CONDITION_DIFF_VARIABLE])).decode("utf-8", errors="replace")
    root = Path(given.source_root).absolute()
    return run(root, text, Path(os.environ[CONDITION_OUTPUT_VARIABLE]), clock=time.monotonic)


def main(arguments: list[str] | None = None) -> int:
    """The exit status, a failure the input states printed as its FAILED line with FAILURE_STATUS. Any other exception
    ends the run through run_main with its FAILED line and exit 1 and writes no CLOSED line, which the review takes as
    no close and fails."""
    try:
        return _run(arguments)
    except INPUT_ERRORS as error:
        print(failed_line(error))
        return FAILURE_STATUS


if __name__ == "__main__":
    run_main(main, newline="\n")
