"""The deterministic steps of change-skill: print one section of a contract document, and name the regenerations and
manual gates a change to a skill owes, so the agent reads only what a step cites and decides only what is judgment.

    section "<title>" [--document <path>]   print the section of a Markdown document in this checkout whose heading
                                            reads <title>, docs/adding-a-skill.md unless --document names another
    gates [--base <ref>]                    name what the files changed since the merge base with <ref> (origin/main
                                            unless given), committed, uncommitted, or untracked, owe before the pull
                                            request

A section runs from its heading to the next heading of any level, so "Files" stops at its first subsection as
"Granting tools" stops at the next. A heading-shaped line inside a code block is not a heading, and a heading inside a
list item or a blockquote is part of it, as GitHub renders them, so neither ends a section. A title matches a
heading's text as written, or with its backticks removed, as in `audit-skill`.

A skill is touched by a file in its folder or its metadata, and a shipped skill also by a change to an agent it
declares. The reference is regenerated after a shipped skill's frontmatter or metadata changes, the shims after a
repository skill's frontmatter changes, the runtime prompt samples after a file they are rendered from changes, the
copies of audit-skill's rules after a rule file or a copy changes, and the reader output records after a file that
decides what a recorded reader returns, or a record or its forms, changes.
The audit is owed for each touched skill still present: always when a file of it outside its scripts, Markdown among its
scripts, or an agent it declares changed; on a condition the agent judges when only its scripts did; and never for a
suite alone. The runtime canary is owed for each present shipped skill that is new, changes a frontmatter key its
runtime adapter or grants read, changes the `${CLAUDE_SKILL_DIR}` paths it names its own files by, changes the metadata
its agents, guidance, or declared runtime support come from or whether it is selectable, which decides whether it has a
runtime adapter, or declares a changed agent; the evaluation for each skill with a review scenario, any scenario but a
trigger one, whose skill_deps reach a touched skill; and the trigger evaluation for each present shipped skill the model
may start whose description is new or changed. Metadata that cannot be read, or whose skill_deps or agent_deps is not a
list of names, may declare anything, so a gate it could decide is owed: the canary of a skill whose metadata cannot be
read when an agent changed, and the evaluation of a skill whose reach holds one while any skill is touched.

Every line is one fact:

    SECTION "<document>" <first>-<last> <heading>   section: where the section is, then its lines as the document holds
                                                    them, the heading's own line left out
    HEADING <line> <heading>                        section: each heading of the document, printed before the FAILED
                                                    line that names a title it holds no section of, or more than one
    BASE <ref> <commit>                             gates: the merge base the change is read from
    CHANGED <count>                                 gates: the files changed since it
    REGENERATE <command>                            gates: a generated file the change may have left stale; run it
    GATE audit-skill <skill>                        gates: a skill, shipped or repository, whose instructions,
                                                    references, grants, or metadata the change touches
    GATE audit-skill <skill> if-output              gates: a skill of whose files the change touches only scripts, owed
                                                    only when a line they print, or a prompt they write, changed
    GATE runtime-canary <skill> ...                 gates: the shipped skills whose discovery the change touches
    GATE evaluate-skill <skill> if-prompt           gates: a skill with a review scenario the change reaches, owed only
                                                    when it touches a prompt, model guidance, or reviewer instructions
    GATE evaluate-skill <skill> trigger             gates: a shipped skill the model may start whose description is new
                                                    or changed, owed always: its trigger scenario runs before the pull
                                                    request
    OWED <count>                                    gates: the REGENERATE and GATE lines above

Exit status:
  0  the section or the gates were printed, "nothing owed" included
  1  a last line FAILED <reason>
  2  a usage error
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "skills" / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field

import file_presence
import frontmatter
import json_reader
from file_presence import NotAFile, is_directory, is_present, matching
from flat_text import document_line, flat_text, single_line
from git_client import GitClient, GitError, output_line
from markdown_sections import document_headings
from path_containment import resolved_path, within
from skill_menu import closure, is_metadata_file, name_list, read_source_file
from suite_names import is_suite_name
from text_lines import text_lines
from type_check_roots import REPOSITORY_SKILLS as REPOSITORY
from working_tree_changes import changed_since

# The paths and commands validation and the tools also name: this script runs from the checkout without the
# deployer, which tests/validation and tools/skill_shims.py import.
DUPLICATION_ALLOWED = {
    "CONTRACT": (
        "tests/validation/validation_support.py cites the skill contract in its problems, and this script "
        "cannot import it, which needs the deployer"
    ),
    "SKILL_SHIMS": (
        "tools/skill_shims.py names the command that writes the shims, and this script "
        "cannot import it, which needs the deployer"
    ),
    "AUDIT_RULES": (
        "tools/audit_rules.py names the command that writes the copies of audit-skill's rules, and this script "
        "cannot import it, which needs the deployer"
    ),
}

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
CONTRACT = "docs/adding-a-skill.md"
# Where a shipped skill names its own files, as Claude Code fills it in; a change to what it names moves a script.
SKILL_DIR_PATH = re.compile(r"\$\{CLAUDE_SKILL_DIR\}/[^\s\"'`)<>]*")

SHIPPED = "skills"
METADATA = "deploy-meta"
AGENTS = "agents"
SCENARIOS = "tests/fixtures/skill-evals"
# The mode of a scenario that judges whether a skill's description starts it rather than what the skill does.
TRIGGER_MODE = "trigger"
# The frontmatter keys the runtime adapter carries or a runtime grants by, and the metadata the deployer installs a
# skill's agents, guidance, and declared support from, and whether it is selectable, which decides whether the
# deployer writes its adapter: a change to any of them changes what a runtime finds.
CANARY_KEYS = ("name", "description", "disable-model-invocation", "allowed-tools")
CANARY_METADATA = ("agent_deps", "shared_deps", "runtime_support", "selectable")
# What tools/runtime_prompts.py renders its samples from: the skills whose scripts write the prompts, the repository
# reviewer whose files a sample of it places, the fixtures it renders them over, and the tools themselves, the
# skill-evals command line among them with the modules it reads a run's configuration from. The suite holds this list
# to that module's imports and renderers.
RUNTIME_PROMPT_SOURCES = (
    ".claude/skills/audit-repository/",
    ".claude/skills/review-repository/",
    "skills/ejryan89-code-review-core/",
    "skills/review-document/",
    "skills/review-insights/",
    "tests/fixtures/skill-evals/review-prs/",
    "tests/fixtures/skill-evals/review-repository/",
    "tools/runtime_prompts.py",
    "tools/skill_evals.py",
    "tools/skill_evals_records.py",
    "tools/skill_evals_runs.py",
    "tools/skill_evals_scenarios.py",
)
# What tools/audit_rules.py copies: audit-skill's rule files and the copies it writes of them. The suite holds this list
# to that module's COPIES.
AUDIT_RULE_SOURCES = (
    "skills/audit-skill/references/delegation-and-model.md",
    "skills/audit-skill/references/judgment.md",
    "skills/ejryan89-code-review-core/references/skill-audit/delegation-and-model.md",
    "skills/ejryan89-code-review-core/references/skill-audit/judgment.md",
    "tools/audit_rules.py",
)
# What tools/reader_outputs.py records each reader's output from: the files that decide what a recorded reader returns,
# and the records with their forms. The suite holds this list to that module's RECORDED.
READER_OUTPUT_SOURCES = (
    "skills/audit-ai-config/scripts/audit_ai_config.py",
    "skills/ejryan89-code-review-core/scripts/review_shared_paths.py",
    "skills/ejryan89-skill-core/scripts/catalogue_tests.py",
    "skills/ejryan89-skill-core/scripts/diff_paths.py",
    "skills/ejryan89-skill-core/scripts/frontmatter.py",
    "skills/ejryan89-skill-core/scripts/hidden_comments.py",
    "skills/ejryan89-skill-core/scripts/json_reader.py",
    "skills/ejryan89-skill-core/scripts/markdown_sections.py",
    "skills/ejryan89-skill-core/scripts/nesting_depth.py",
    "skills/ejryan89-skill-core/scripts/python_names.py",
    "skills/ejryan89-skill-core/scripts/python_reader.py",
    "skills/ejryan89-skill-core/scripts/remote_url.py",
    "skills/ejryan89-skill-core/scripts/text_lines.py",
    "skills/ejryan89-skill-core/scripts/whole_number.py",
    "tests/fixtures/reader-outputs/",
    "tools/reader_outputs.py",
)
SKILL_REFERENCE = "python tools/skill_reference.py --write"
SKILL_SHIMS = "python tools/skill_shims.py --write"
RUNTIME_PROMPTS = "python tools/runtime_prompts.py --write"
AUDIT_RULES = "python tools/audit_rules.py --write"
READER_OUTPUTS = "python tools/reader_outputs.py --write"
# Each regeneration a changed path owes by where it is, with the paths its output is written from: a path that ends in
# a slash is a folder, and any other one file.
SOURCES = {
    RUNTIME_PROMPTS: RUNTIME_PROMPT_SOURCES,
    AUDIT_RULES: AUDIT_RULE_SOURCES,
    READER_OUTPUTS: READER_OUTPUT_SOURCES,
}
# Every regeneration the gates can owe, in the order they print. The suite holds it to each one the instructions and
# the skill contract name.
REGENERATIONS = (SKILL_REFERENCE, SKILL_SHIMS, *SOURCES)
UNREADABLE = object()  # a frontmatter or metadata value that cannot be read, which equals no other value


class StepError(Exception):
    """A step the script refuses, with the reason its FAILED line gives."""


@dataclass(frozen=True)
class Heading:
    index: int  # the heading's line, counted from 0
    level: int
    text: str

    def matches(self, title: str) -> bool:
        return title in (self.text, self.text.replace("`", ""))

    def shown(self) -> str:
        return f"{'#' * self.level} {self.text}"


def headings(lines: list[str]) -> list[Heading]:
    """Every ATX heading at the document's top level, in document order: markdown_sections reads a heading-shaped line
    inside a code block as the block's text, and a heading inside a list item or a blockquote as part of it."""
    return [Heading(index, len(match.group("marks")), match.group("text")) for index, match in document_headings(lines)]


def section(lines: list[str], title: str) -> tuple[Heading, list[str]]:
    """The one heading that reads `title` and the lines under it up to the next heading, trailing blank lines left
    out; StepError when no heading or more than one reads it."""
    found = headings(lines)
    matching = [heading for heading in found if heading.matches(title)]
    if len(matching) != 1:
        where = "no heading" if not matching else f"{len(matching)} headings"
        raise StepError(f'{where} of the document reads "{flat_text(title)}"')
    heading = matching[0]
    end = next((later.index for later in found if later.index > heading.index), len(lines))
    body = lines[heading.index + 1 : end]
    while body and not body[-1].strip():
        body.pop()
    return heading, body


def document_path(root: Path, relative: str) -> Path:
    """The Markdown file in the checkout `relative` names; StepError for any other path, so the script reads nothing
    outside the checkout it ships in."""
    top = resolved_path(root)
    path = resolved_path(top / relative)
    refused = f"{flat_text(relative)} is not a Markdown file in this checkout"
    if path.suffix.lower() != ".md" or not within(path, top):
        raise StepError(refused)
    # A folder in the document's place, or one a stat cannot examine, is named so, never as no such document.
    reason = file_presence.refusal_reason(path)
    if reason is not None:
        raise StepError(refused if reason == file_presence.MISSING else f"{flat_text(relative)} {reason}")
    return path


def print_section(root: Path, document: str, title: str) -> int:
    path = document_path(root, document)
    lines = text_lines(path.read_text(encoding="utf-8-sig"))
    try:
        heading, body = section(lines, title)
    except StepError:
        for each in headings(lines):
            print(single_line(f"HEADING {each.index + 1} {each.shown()}"))
        raise
    shown = path.relative_to(resolved_path(root)).as_posix()
    print(single_line(f'SECTION "{shown}" {heading.index + 1}-{heading.index + 1 + len(body)} {heading.shown()}'))
    # A document's line ends only at CR or LF, so a line separator, a form feed, or another control character it holds
    # would start a line of its own for a reader that splits at each, and the section would run past its stated range.
    # Its tabs and trailing spaces, such as a Markdown hard break, are the document's own and print as they are.
    for line in body:
        print(document_line(line))
    return 0


@dataclass
class Tree:
    """The text of a file at the merge base and in the working tree, each base read once, None where it is absent."""

    root: Path
    commit: str
    client: GitClient
    _base: dict[str, str | None] = field(default_factory=dict, init=False)

    def base(self, path: str) -> str | None:
        if path not in self._base:
            listed = self.client.output(["ls-tree", "-z", self.commit, "--", path], directory=self.root)
            blob = f"{self.commit}:{path}"
            present = bool(listed.strip("\0"))
            self._base[path] = self.client.output(["cat-file", "blob", blob], directory=self.root) if present else None
        return self._base[path]

    def head(self, path: str) -> str | None:
        """The working tree's text, each byte that is not UTF-8 kept as git's output keeps it at the base, so a file
        no reader can read is compared rather than ending the run. None when no file is there, a folder in its place
        included, which compares as a change from a base that held the file; a stat that fails raises its OSError,
        which ends the run as FAILED rather than reading the file as removed."""
        file = self.root / path
        try:
            present = is_present(file)
        except NotAFile:
            return None
        return file.read_bytes().decode("utf-8-sig", "surrogateescape") if present else None


def frontmatter_block(text: str | None) -> list[str] | None:
    """A document's frontmatter lines, empty when it has none, all its lines when they cannot be read as one, and None
    when the document is absent."""
    if text is None:
        return None
    try:
        found = frontmatter.split(frontmatter.document_lines(text))
    except frontmatter.FrontmatterError:
        return text_lines(text)
    return found[0] if found else []


def frontmatter_value(text: str | None, key: str) -> object:
    """A frontmatter key's value, None when the document or the key is absent, UNREADABLE when it cannot be read."""
    if text is None:
        return None
    try:
        found = frontmatter.split(frontmatter.document_lines(text))
        return frontmatter.Frontmatter(found[0]).value(key) if found else None
    except frontmatter.FrontmatterError:
        return UNREADABLE


def user_only(text: str | None) -> bool:
    """Whether the document's frontmatter lets only the user start the skill, as the shared reader reads it; False when
    the document is absent or its frontmatter cannot be read."""
    try:
        return text is not None and frontmatter.parse(text).user_only()
    except frontmatter.FrontmatterError:
        return False


# The metadata keys whose names the gates read.
NAME_LISTS = ("skill_deps", "agent_deps")


def metadata(text: str | None) -> dict[str, object] | None:
    """A metadata file's object, empty when the file is absent, None when it is not a JSON object or a name list the
    gates read is not a list of names. A name list is read by skill_menu's name_list, as the deployer's loader reads it,
    so a null one is none, as an absent one is."""
    if text is None:
        return {}
    try:
        value = json_reader.loads(text)
    except ValueError:  # malformed, refused, or an integer past the digit limit
        return None
    return metadata_object(value)


def metadata_object(value: object) -> dict[str, object] | None:
    """A metadata value the gates can read: a JSON object whose name lists are lists of names; None for any other."""
    if not isinstance(value, dict):
        return None
    if any(name_list(value.get(key)) is None for key in NAME_LISTS):
        return None
    return value


def metadata_file(path: Path) -> dict[str, object] | None:
    """A metadata or scenario file's object, None when it cannot be read, is not UTF-8, or is not a JSON object. It is
    read as the deployer reads metadata, through skill_menu's read_source_file, which refuses anything but a regular
    file, such as a folder or a FIFO, before it opens it."""
    try:
        value = read_source_file(path)
    except (OSError, ValueError):  # unreadable, not a file, not UTF-8, malformed, or past the reader's limits
        return None
    return metadata_object(value)


def metadata_value(text: str | None, key: str) -> object:
    found = metadata(text)
    return UNREADABLE if found is None else found.get(key)


def skill_of(path: str) -> tuple[str, str] | None:
    """The kind of skill folder a changed path sits in and the skill's name, a shipped skill's metadata included."""
    parts = path.split("/")
    if parts[0] == SHIPPED and len(parts) > 2:
        return SHIPPED, parts[1]
    if "/".join(parts[:2]) == REPOSITORY and len(parts) > 3:
        return REPOSITORY, parts[2]
    if parts[0] == METADATA and len(parts) == 2 and parts[1].endswith(".json"):
        return SHIPPED, parts[1].removesuffix(".json")
    return None


def is_script(path: str) -> bool:
    """Whether a changed path of a skill lies in its scripts folder and is no Markdown, which an agent reads."""
    parts = path.split("/")
    if parts[0] == METADATA or parts[-1].casefold().endswith(".md"):
        return False
    return parts[2 if parts[0] == SHIPPED else 3] == "scripts"


def agent_of(path: str) -> str | None:
    """The agent a changed path defines, when it is an agent definition."""
    parts = path.split("/")
    if len(parts) == 2 and parts[0] == AGENTS and parts[1].endswith(".md"):
        return parts[1].removesuffix(".md")
    return None


def head_metadata(root: Path) -> dict[str, dict[str, object] | None]:
    """Every shipped skill's metadata in the working tree, by name, None for metadata that cannot be read. The files are
    chosen as the deployer chooses them, through skill_menu's is_metadata_file, so a folder or a FIFO named like a
    skill's metadata is passed over, and an entry whose stat fails raises its OSError."""
    files = [path for path in matching(root / METADATA, "*.json") if is_metadata_file(path)]
    return {path.stem: metadata_file(path) for path in files}


def _names(value: object) -> set[str]:
    return {item for item in value if isinstance(item, str)} if isinstance(value, list) else set()


def reach(name: str, meta: dict[str, dict[str, object] | None]) -> set[str]:
    """The skill and every skill its skill_deps reach, by the working tree's metadata, through skill_menu's one walk
    of skill dependencies."""
    return set(closure([name], lambda current: sorted(_names((meta.get(current) or {}).get("skill_deps")))))


def unreadable_in(names: Iterable[str], meta: dict[str, dict[str, object] | None]) -> bool:
    """Whether any of the skills has metadata that cannot be read, which may declare anything."""
    return any(name in meta and meta[name] is None for name in names)


@dataclass(frozen=True)
class Owed:
    regenerate: list[str]
    audit: list[str]
    audit_if_output: list[str]
    canary: list[str]
    evaluate: list[str]
    trigger: list[str]

    def lines(self) -> list[str]:
        found = [f"REGENERATE {command}" for command in self.regenerate]
        found += [f"GATE audit-skill {flat_text(name)}" for name in self.audit]
        found += [f"GATE audit-skill {flat_text(name)} if-output" for name in self.audit_if_output]
        if self.canary:
            found.append("GATE runtime-canary " + " ".join(flat_text(name) for name in self.canary))
        found += [f"GATE evaluate-skill {flat_text(name)} if-prompt" for name in self.evaluate]
        found += [f"GATE evaluate-skill {flat_text(name)} trigger" for name in self.trigger]
        return found


def _frontmatter_changed(tree: Tree, kind: str, names: Iterable[str], paths: set[str]) -> bool:
    files = [f"{kind}/{name}/SKILL.md" for name in names]
    return any(
        frontmatter_block(tree.base(file)) != frontmatter_block(tree.head(file)) for file in files if file in paths
    )


def regenerations(tree: Tree, touched: dict[str, str], paths: set[str]) -> list[str]:
    """The generators whose sources changed: a shipped skill's frontmatter or metadata feeds the reference, a
    repository skill's frontmatter its shim, and each path SOURCES names the output written from it."""
    shipped = [name for name, kind in touched.items() if kind == SHIPPED]
    repository = [name for name, kind in touched.items() if kind == REPOSITORY]
    found = []
    metadata_changed = any(f"{METADATA}/{name}.json" in paths for name in shipped)
    if metadata_changed or _frontmatter_changed(tree, SHIPPED, shipped, paths):
        found.append(SKILL_REFERENCE)
    if _frontmatter_changed(tree, REPOSITORY, repository, paths):
        found.append(SKILL_SHIMS)
    found += [command for command, sources in SOURCES.items() if any(_within(path, sources) for path in paths)]
    return found


def _within(path: str, sources: tuple[str, ...]) -> bool:
    """Whether the changed path is one of the sources, or lies in one that is a folder."""
    return any(path.startswith(source) if source.endswith("/") else path == source for source in sources)


def needs_canary(tree: Tree, name: str, paths: set[str]) -> bool:
    """Whether a change to the shipped skill can change what a runtime finds or runs: a new skill, a key its adapter
    or grants read, a path it names its own files by, or metadata its agents, guidance, or declared support come
    from or that decides whether it has an adapter."""
    skill_file, meta_file = f"{SHIPPED}/{name}/SKILL.md", f"{METADATA}/{name}.json"
    if skill_file in paths:
        base, head = tree.base(skill_file), tree.head(skill_file) or ""
        if base is None or any(frontmatter_value(base, key) != frontmatter_value(head, key) for key in CANARY_KEYS):
            return True
        if set(SKILL_DIR_PATH.findall(base)) != set(SKILL_DIR_PATH.findall(head)):
            return True
    if meta_file in paths:
        base_meta, head_meta = tree.base(meta_file), tree.head(meta_file)
        return any(metadata_value(base_meta, key) != metadata_value(head_meta, key) for key in CANARY_METADATA)
    return False


def reviews(root: Path, name: str) -> bool:
    """Whether the skill has a review scenario: one whose scenario.json is not a trigger scenario's, an unreadable one
    counted, so the gate is owed rather than lost."""
    for path in matching(root / SCENARIOS / name, "*/scenario.json"):
        found = metadata_file(path)
        if found is None or found.get("mode") != TRIGGER_MODE:
            return True
    return False


def needs_trigger(tree: Tree, name: str, paths: set[str]) -> bool:
    """Whether the shipped skill's description is new or changed while the model may start it, which only a trigger
    run judges; frontmatter that cannot be read counts as both."""
    skill_file = f"{SHIPPED}/{name}/SKILL.md"
    if skill_file not in paths:
        return False
    head = tree.head(skill_file)
    if user_only(head):
        return False
    return frontmatter_value(tree.base(skill_file), "description") != frontmatter_value(head, "description")


def owed(tree: Tree, changed: Iterable[str]) -> Owed:
    """What the changed paths owe, by the rules the module's docstring states."""
    paths = set(changed)
    meta = head_metadata(tree.root)
    touched: dict[str, str] = {}
    read, scripted = set[str](), set[str]()
    for path in sorted(paths):
        found = skill_of(path)
        if found is not None:
            touched.setdefault(found[1], found[0])
            if not is_script(path):
                read.add(found[1])
            elif not is_suite_name(path.rpartition("/")[2]):
                scripted.add(found[1])
    agents = {agent for agent in map(agent_of, paths) if agent is not None}
    declaring = {
        name
        for name, value in meta.items()
        if (value is None and agents) or _names((value or {}).get("agent_deps")) & agents
    }
    for name in declaring:
        touched.setdefault(name, SHIPPED)
    present = sorted(name for name, kind in touched.items() if tree.head(f"{kind}/{name}/SKILL.md") is not None)
    audit = [name for name in present if name in read | declaring]
    audit_if_output = [name for name in present if name in scripted - read - declaring]
    canary = [
        name for name in present if touched[name] == SHIPPED and (name in declaring or needs_canary(tree, name, paths))
    ]
    scenario_skills = sorted(
        path.name for path in matching(tree.root / SCENARIOS, "*") if is_directory(path, other_is_absent=True)
    )
    evaluate = [
        name
        for name in scenario_skills
        if (reach(name, meta) & set(touched) or (touched and unreadable_in(reach(name, meta), meta)))
        and reviews(tree.root, name)
    ]
    trigger = [name for name in present if touched[name] == SHIPPED and needs_trigger(tree, name, paths)]
    return Owed(regenerations(tree, touched, paths), audit, audit_if_output, canary, evaluate, trigger)


def print_gates(root: Path, base: str, client: GitClient) -> int:
    commit = output_line(client.output(["merge-base", base, "HEAD"], directory=root))
    changed = [change.path for change in changed_since(client, root, commit)]
    print(single_line(f"BASE {flat_text(base)} {commit}"))
    print(single_line(f"CHANGED {len(changed)}"))
    lines = owed(Tree(root, commit, client), changed).lines()
    for line in lines:
        print(single_line(line))
    print(single_line(f"OWED {len(lines)}"))
    return 0


def _ref(value: str) -> str:
    if not value or value.startswith("-"):
        raise argparse.ArgumentTypeError(f"{value!r} is not a ref")
    return value


def parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="The deterministic steps of change-skill.")
    commands = parser.add_subparsers(dest="command", required=True)
    reading = commands.add_parser("section", help="print one section of a Markdown document in this checkout")
    reading.add_argument("title")
    reading.add_argument("--document", default=CONTRACT)
    gating = commands.add_parser("gates", help="name the regenerations and manual gates the change owes")
    gating.add_argument("--base", type=_ref, default="origin/main")
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    root: Path = REPOSITORY_ROOT,
    client_factory: Callable[[], GitClient] = GitClient,
) -> int:
    arguments = parser().parse_args(argv)
    try:
        if arguments.command == "section":
            return print_section(root, arguments.document, arguments.title)
        return print_gates(root, arguments.base, client_factory())
    except (StepError, GitError, OSError, UnicodeDecodeError) as error:
        print(f"FAILED {flat_text(str(error))}")
        return 1


if __name__ == "__main__":
    run_main(main)
