"""Keep docs/skills.md, the skill reference, in step with each skill's frontmatter and deploy metadata.

Usage:
  python tools/skill_reference.py           report every stale or missing part, each on a STALE <part> line
  python tools/skill_reference.py --write   regenerate the generated blocks and add a section for each new skill

docs/skills.md holds a generated summary table, a generated runtime support table, and one section per selectable
skill, headed `` ## `<name>` ``.
Each section starts with a generated block, built from the skill's SKILL.md frontmatter and deploy-meta, and
continues with hand-written prose that explains its arguments. --write rewrites only the generated blocks and
adds missing sections; it never changes the prose or removes a section. It writes every line with the ending most of
the reference's lines have, CRLF or LF, so a reference saved with CRLF stays CRLF. Skill sections end the file.

--root DIR works on another checkout of this repository, as the regression suite does. It refuses, as a usage
error, a directory that does not hold source.json and .claude/skills, or that lies in a skills directory.

Exit status:
  0  the reference is current, with or without --write
  1  a STALE line for a stale or missing part, --write's for one still not current after it wrote, such as a section
     that names no selectable skill or a new section with no hand-written explanation, or a last line FAILED <reason>
  2  a usage error, or a FAILED line when a skill or the reference cannot be read or written
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import re
from dataclasses import dataclass

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import atomic_file
import file_presence
import frontmatter
import json_writer
import runtime_support
import skill_menu
from markdown_sections import code_block_lines, code_spans, document_headings, markdown_section
from text_lines import LINE_BREAK, text_lines

from deployer import source as deploy_source
from deployer.config import CONFIGURED_VARIABLES, OPTIONAL_VARIABLES
from deployer.errors import DeployError
from deployer.paths import Paths
from deployer.tools import SKILL_TOOLS
from tools.checkout import ROOT_HELP, checkout_root
from tools.stale_lines import report

# Readers of one line's code spans, each on a unit read alone or a line its own walk read as prose, where
# markdown_sections' prose_code_spans, the one reader of a document's spans, gives no column or masked line.
LANGUAGE_READER_ALLOWED = {
    "sole_span": "reads one heading's text",
    "readme_problems": "reads the first cell of one table row, the section's code-block lines dropped first",
}

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]

REFERENCE = Path("docs") / "skills.md"
README = Path("README.md")
SUMMARY = "summary"
RUNTIME_SUPPORT = "runtime-support"
TOKEN = re.compile(r"\{\{([A-Z_]+)\}\}")
# Frontmatter keys this tool reads as values; the shared reader never parses the others, and reads whether only the
# user starts the skill itself.
READ_KEYS = ("name", "description", "argument-hint")
# The clause that tells the model when to start a skill, as "Description" in docs/adding-a-skill.md asks.
WHEN_CLAUSE = re.compile(r"(?i)\buse (?:it |this skill )?(?:when|whenever|before|after)\b")
WHEN_RULE = 'say what it does, then when to use it ("Use it when ..."); see "Description" in docs/adding-a-skill.md'


def says_when(description: str) -> bool:
    return WHEN_CLAUSE.search(description) is not None


class SkillReferenceError(Exception):
    """The reference or a skill's frontmatter cannot be read in the shape this tool maintains."""


@dataclass(frozen=True)
class Entry:
    name: str
    description: str
    argument_hint: str | None
    user_only: bool
    bundle: str | None
    opt_in: bool
    needs: list[str]
    support: dict[str, runtime_support.Support] | None = None
    # The Claude Code plugins that carry the skill, as skill_menu plans them for tools/plugin_build.py; none for a skill
    # only the deployer installs.
    plugins: tuple[str, ...] = ()


def begin_marker(block: str) -> str:
    return f"<!-- generated:{block} -->"


def end_marker(block: str) -> str:
    return f"<!-- /generated:{block} -->"


def read_frontmatter(skill_md: Path) -> tuple[dict[str, str], bool]:
    """The values of READ_KEYS that the skill declares, each of which must be a single value, and whether only the user
    starts the skill, as the shared reader reads it."""
    try:
        document = frontmatter.read(skill_md)
        values = {key: document.string(key) for key in READ_KEYS}
        user_only = document.user_only()
    except frontmatter.FrontmatterError as exc:
        raise SkillReferenceError(f"{skill_md}: {exc}") from exc
    return {key: value for key, value in values.items() if value is not None}, user_only


def _needs(source: deploy_source.Source, name: str) -> list[str]:
    # Only the skill's own tools: validation holds that list to what the skill runs, including through the
    # dependency scripts it reaches, while a dependency's other tools are not the skill's to need.
    skills = deploy_source.expand(source, [], [name])
    own = source.skills[name]
    optional = set(own.optional_tools) | {tool for tool in own.tools if SKILL_TOOLS[tool].optional}
    needs = [f"`{tool}` (optional)" if tool in optional else f"`{tool}`" for tool in sorted({*own.tools, *optional})]
    settings = sorted(
        {var for skill in skills for var in source.skills[skill].required_vars if var in CONFIGURED_VARIABLES}
    )
    needs.extend(f"the `{var}` setting{' (optional)' if var in OPTIONAL_VARIABLES else ''}" for var in settings)
    return needs


def _stored(root: Path, path: Path) -> str:
    """A file the reference is made from or checked against, decoded with its line endings as they are; one that is
    not UTF-8 is a SkillReferenceError naming it, which ends the run as FAILED rather than as a stale reference."""
    try:
        return file_presence.read_regular(path).decode("utf-8")
    except UnicodeError as exc:
        raise SkillReferenceError(f"{path.relative_to(root).as_posix()} is not UTF-8: {exc}") from exc


def _read(root: Path, path: Path) -> str:
    """A file as _stored decodes it, saved with CRLF endings reading as one saved with LF, as read_text read it."""
    return _stored(root, path).replace("\r\n", "\n")


def load_source(root: Path) -> deploy_source.Source:
    paths = Paths(root, root)
    try:
        return deploy_source.discover(paths, deploy_source.load_source_id(paths))
    except DeployError as exc:
        # The deployer's lines joined, so the run ends with one FAILED line, never with the remedy after it.
        raise SkillReferenceError(exc.one_line()) from exc


def entries(source: deploy_source.Source) -> list[Entry]:
    """One entry per selectable skill, in name order."""
    result = []
    closures, _ = skill_menu.plugin_plan(source)
    for name in sorted(source.skills):
        skill = source.skills[name]
        if not skill.selectable:
            continue
        frontmatter, user_only = read_frontmatter(skill.directory / "SKILL.md")
        description = frontmatter.get("description", "").strip()
        if not description:
            raise SkillReferenceError(f"skills/{name}/SKILL.md: no description")
        hint = frontmatter.get("argument-hint", "").strip() or None
        bundle = source.skill_bundle.get(name)
        result.append(
            Entry(
                name=name,
                description=TOKEN.sub(r"`\1`", description),
                argument_hint=hint,
                user_only=user_only,
                bundle=bundle,
                opt_in=deploy_source.is_opt_in(source, bundle or name),
                needs=_needs(source, name),
                support=skill.runtime_support,
                plugins=tuple(plugin for plugin, carried in closures.items() if name in carried),
            )
        )
    return result


def _started_by(entry: Entry) -> str:
    return "you" if entry.user_only else "you or the agent"


def _installed_cell(entry: Entry) -> str:
    if entry.bundle is None:
        return "Opt-in" if entry.opt_in else "By default"
    return f"{'Opt-in, ' if entry.opt_in else ''}`{entry.bundle}` bundle"


def _installed_sentence(entry: Entry) -> str:
    root = entry.bundle or entry.name
    if entry.opt_in:
        within = f" with the `{entry.bundle}` bundle" if entry.bundle else ""
        return f"Opt-in{within}: deploy it with `--include {root}`."
    if entry.bundle:
        return f"Installed with the `{entry.bundle}` bundle."
    return "Installed by default."


def _plugin_cell(entry: Entry) -> str:
    return ", ".join(f"`{plugin}`" for plugin in entry.plugins) or "Deployer only"


def _join(items: list[str]) -> str:
    if len(items) <= 2:
        return " and ".join(items)
    return ", ".join(items[:-1]) + ", and " + items[-1]


def summary_block(skills: list[Entry]) -> str:
    rows = [
        "| Skill | Started by | Installed | Plugin | Needs |",
        "|---|---|---|---|---|",
        *(
            f"| [`{entry.name}`](#{entry.name}) | {_started_by(entry).capitalize()} | "
            f"{_installed_cell(entry)} | {_plugin_cell(entry)} | {', '.join(entry.needs) or 'Nothing extra'} |"
            for entry in skills
        ),
    ]
    return "\n".join(rows)


def runtime_support_block(skills: list[Entry]) -> str:
    """One row per skill and one column per runtime, then each partial or none with what it lacks and why."""
    runtimes = runtime_support.RUNTIMES
    titles = " | ".join(runtime_support.RUNTIME_TITLES[runtime] for runtime in runtimes)
    rows = [f"| Skill | {titles} |", "|---" * (len(runtimes) + 1) + "|"]
    notes = []
    for entry in skills:
        link = f"[`{entry.name}`](#{entry.name})"
        if entry.support is None:
            rows.append(f"| {link} |" + " Not declared |" * len(runtimes))
            continue
        rows.append(
            f"| {link} | " + " | ".join(entry.support[runtime].level.capitalize() for runtime in runtimes) + " |"
        )
        for runtime in runtimes:
            support = entry.support[runtime]
            if support.level != runtime_support.FULL:
                lacks = f", lacking {_join([f'`{need}`' for need in support.needs])}" if support.needs else ""
                title = runtime_support.RUNTIME_TITLES[runtime]
                notes.append(f"- `{entry.name}` on {title}: {support.level}{lacks}. {support.reason}")
    return "\n".join([*rows, *(["", *notes] if notes else [])])


def section_block(entry: Entry) -> str:
    invocation = f"/{entry.name} {entry.argument_hint}" if entry.argument_hint else f"/{entry.name}"
    facts = [f"Started by {_started_by(entry)}.", _installed_sentence(entry)]
    if entry.needs:
        facts.append(f"Needs {_join(entry.needs)}.")
    if entry.argument_hint is None:
        facts.append("Takes no arguments.")
    return "\n".join([entry.description, "", "```text", invocation, "```", "", " ".join(facts)])


@dataclass
class Section:
    name: str
    body: str  # everything after the heading line, up to the next skill heading


def _wrap(block: str, content: str) -> str:
    return f"{begin_marker(block)}\n{content}\n{end_marker(block)}"


def _replace_block(text: str, block: str, content: str) -> str | None:
    """`text` with the named block's content replaced, or None when the block is missing."""
    begin, end = begin_marker(block), end_marker(block)
    start = text.find(begin)
    stop = text.find(end, start + len(begin)) if start >= 0 else -1
    if start < 0 or stop < 0:
        return None
    return text[:start] + _wrap(block, content) + text[stop + len(end) :]


def _split(document: str) -> tuple[str, list[Section]]:
    """The reference's preamble and its skill sections, each cut at a skill's heading: a `## ` heading whose whole text
    is one code span, the skill's name, as markdown_sections reads the document's own headings and their spans. A
    heading-shaped line a code block, a list item, or a blockquote holds is its text, as GitHub renders it, such as an
    example in a section's hand-written prose."""
    lines = LINE_BREAK.split(document)
    headings = [
        (index, name)
        for index, heading in document_headings(lines)
        if heading.group("marks") == "##" and (name := sole_span(heading.group("text"))) is not None
    ]
    preamble = "\n".join(lines[: headings[0][0]] if headings else lines)
    sections = []
    for position, (start, name) in enumerate(headings):
        stop = headings[position + 1][0] if position + 1 < len(headings) else len(lines)
        sections.append(Section(name, "\n".join(lines[start + 1 : stop])))
    return preamble, sections


def sole_span(text: str) -> str | None:
    """The text of the one code span that is the whole of `text`, as markdown_sections' code_spans reads it; None for
    any other text."""
    spans = code_spans(text)
    if len(spans) == 1 and spans[0].start == 0 and spans[0].end == len(text):
        return spans[0].text
    return None


def _prose(section: Section) -> str:
    end = end_marker(section.name)
    index = section.body.find(end)
    return section.body[index + len(end) :] if index >= 0 else section.body


def regenerate(document: str, skills: list[Entry]) -> str:
    """The document with every generated block current and a section for every skill."""
    preamble, sections = _split(document)
    for block, content in ((SUMMARY, summary_block(skills)), (RUNTIME_SUPPORT, runtime_support_block(skills))):
        replaced = _replace_block(preamble, block, content)
        if replaced is None:
            raise SkillReferenceError(
                f"{REFERENCE.as_posix()}: no {block} block; add {begin_marker(block)} and {end_marker(block)}"
            )
        preamble = replaced
    known = {section.name for section in sections}
    for entry in skills:
        if entry.name not in known:
            sections.append(Section(entry.name, ""))
    by_name = {entry.name: entry for entry in skills}
    # Sections for unknown skills keep their text and sort last, where problems() reports them.
    ordered = sorted(sections, key=lambda section: (section.name not in by_name, section.name))
    parts = [preamble.rstrip("\n")]
    for section in ordered:
        known_entry = by_name.get(section.name)
        body = section.body
        if known_entry is not None:
            replaced = _replace_block(body, known_entry.name, section_block(known_entry))
            body = (
                replaced
                if replaced is not None
                else "\n" + _wrap(known_entry.name, section_block(known_entry)) + "\n" + body.lstrip("\n")
            )
        parts.append(f"\n\n## `{section.name}`\n" + body.rstrip("\n"))
    return "".join(parts) + "\n"


def readme_problems(readme: str, roots: list[str], skills: list[str]) -> list[str]:
    """What keeps the README's 'Included skills' table from having one row per menu item, linked to live sections.

    Limit: a link shown inside a code span counts as the table's link, and so does a row or a link an HTML comment
    hides, which the README holds none of."""
    # markdown_section reads a fenced `## ` line as the fence's text, never as the section's end.
    section = markdown_section(readme, "## Included skills")
    if section is None:
        return [f"{README.as_posix()}: no 'Included skills' section"]
    # A line a code block, fenced or indented, shows is the block's text, as GitHub renders it, so neither a row nor a
    # link there stands in for the table's own.
    lines = text_lines(section)
    code = code_block_lines(lines)
    section = "\n".join(line for index, line in enumerate(lines) if index not in code)
    # A row is named by the first code span in its first cell; the header and separator rows have none.
    rows = [
        found[0].text
        for line in text_lines(section)
        if line.startswith("|")
        if (found := code_spans(line.split("|")[1]))
    ]
    problems = [f"{README.as_posix()}: 'Included skills' has no row for `{root}`" for root in roots if root not in rows]
    problems += [
        f"{README.as_posix()}: 'Included skills' row `{row}` names no selectable skill or bundle; remove it"
        for row in rows
        if row not in roots
    ]
    anchors = re.findall(rf"\({re.escape(REFERENCE.as_posix())}#([^)]+)\)", section)
    for anchor in anchors:
        if anchor not in skills and anchor != RUNTIME_SUPPORT:
            problems.append(
                f"{README.as_posix()}: 'Included skills' links {REFERENCE.as_posix()}#{anchor}, which has no section"
            )
    if f"({REFERENCE.as_posix()})" not in section:
        problems.append(f"{README.as_posix()}: 'Included skills' does not link {REFERENCE.as_posix()}")
    if RUNTIME_SUPPORT not in anchors:
        problems.append(
            f"{README.as_posix()}: 'Included skills' does not link {REFERENCE.as_posix()}#{RUNTIME_SUPPORT}, "
            "which says which runtimes run each skill"
        )
    return problems


def problems(root: Path) -> list[str]:
    """Everything that keeps the reference from matching the skills; empty when it is current."""
    source = load_source(root)
    skills = entries(source)
    reference = root / REFERENCE
    # A reference or README whose stat fails, or a folder in its place, raises OSError, ending the run as FAILED.
    if not file_presence.is_present(reference):
        return [f"{REFERENCE.as_posix()} does not exist"]
    document = _read(root, reference)
    found: list[str] = []
    for entry in skills:
        skill_md = source.skills[entry.name].directory / "SKILL.md"
        name = skill_md.relative_to(root).as_posix()
        # entries() has read this file whole as UTF-8 already, refusing it otherwise.
        if entry.argument_hint is None and "$ARGUMENTS" in skill_md.read_bytes().decode("utf-8"):
            found.append(f"{name} reads $ARGUMENTS but declares no argument-hint")
        if not entry.user_only and not says_when(entry.description):
            found.append(f"{name}: the model may start it, so its description must {WHEN_RULE}")
    try:
        current = regenerate(document, skills)
    except SkillReferenceError as exc:
        return [*found, str(exc)]
    names = {entry.name for entry in skills}
    _, sections = _split(document)
    found.extend(
        f"{REFERENCE.as_posix()}: section `{section.name}` names no selectable skill; remove it"
        for section in sections
        if section.name not in names
    )
    present = {section.name for section in sections}
    found.extend(
        f"{REFERENCE.as_posix()}: no section for `{entry.name}`" for entry in skills if entry.name not in present
    )
    found.extend(
        f"{REFERENCE.as_posix()}: section `{section.name}` has no hand-written explanation after its generated block"
        for section in sections
        if section.name in names and not _prose(section).strip()
    )
    if current != document:
        found.append(f"{REFERENCE.as_posix()}: generated content is stale; run python tools/skill_reference.py --write")
    roots = sorted([*deploy_source.root_names(source), *source.bundles])
    readme = root / README
    if not file_presence.is_present(readme):
        return [*found, f"{README.as_posix()} does not exist"]
    found.extend(readme_problems(_read(root, readme), roots, sorted(names)))
    return found


def write(root: Path) -> None:
    """Regenerate the reference's generated blocks through atomic_file.replace_tracked, which puts it in the place of a
    link at its path and refuses a link at a folder on the way, raising OSError before it writes."""
    stored = _stored(root, root / REFERENCE)
    document = stored.replace("\r\n", "\n")
    updated = regenerate(document, entries(load_source(root)))
    if updated != document:
        # In the ending most of its lines have, so a reference saved with CRLF keeps it on the lines left as they were.
        crlf = stored.count("\r\n")
        if crlf > stored.count("\n") - crlf:
            updated = updated.replace("\n", "\r\n")
        atomic_file.replace_tracked(root, REFERENCE, updated)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--write", action="store_true", help="regenerate the generated blocks and add missing sections")
    parser.add_argument("--root", type=checkout_root, default=REPOSITORY_ROOT, metavar="DIR", help=ROOT_HELP)
    arguments = parser.parse_args(argv)
    try:
        if arguments.write:
            write(arguments.root)
        found = problems(arguments.root)
    except (OSError, json_writer.JsonWriteRefused, SkillReferenceError) as exc:
        print(f"FAILED {exc}", file=sys.stderr)
        return 2
    return report(found)


if __name__ == "__main__":
    run_main(main, errors="backslashreplace")
