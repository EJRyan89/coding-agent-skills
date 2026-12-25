"""Regression suite for CLAUDE.md: it stays within its size budget, and each pointer names a section.

CLAUDE.md states each rule once and points at the section that holds how the rule is enforced, written as the
section's heading in double quotes followed by `in` and the document's path in backticks. A pointer whose section
was renamed or removed would send a session nowhere, so every one must name a heading its document has.
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

from markdown_sections import document_headings
from text_lines import LINE_BREAK

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
INSTRUCTIONS = REPOSITORY_ROOT / "CLAUDE.md"
# Codex's default `project_doc_max_bytes`, 32 KiB, kept as CLAUDE.md's budget: Codex stops adding AGENTS.md files
# at that combined size and reads CLAUDE.md through the root AGENTS.md's redirect, which the limit does not govern,
# so the budget keeps the file one a session can read whole. Written out here rather than derived from the file, so
# the ceiling cannot move with what it holds.
CODEX_INSTRUCTION_LIMIT = 32768
# Every document CLAUDE.md points into, named here so that the runner selects this suite when one of them changes.
POINTED_DOCUMENTS = (
    ".claude/skills/change-skill/SKILL.md",
    ".github/CONTRIBUTING.md",
    "docs/adding-a-skill.md",
    "docs/design.md",
    "docs/implementing-changes.md",
    "docs/parallel-sessions.md",
    "docs/releasing.md",
    "docs/skill-evaluations.md",
)
# A section's heading in double quotes, its text captured; QUOTATION is the same form uncaptured.
QUOTED_HEADING = r'"([^"\n]+)"'
QUOTATION = r'"[^"\n]+"'
# What joins the headings of one pointer naming several sections of a document: a comma, `and`, or `or`, as in
# `"A", "B", and "C" in` or `"A" or "B" in`.
HEADING_JOIN = r"(?:,[ \t]+(?:(?:and|or)[ \t]+)?|[ \t]+(?:and|or)[ \t]+)"
# A run of quoted headings, each joined to the next as HEADING_JOIN reads it, then `in` and the document's path in
# backticks. A quotation joined to the run by any other word, such as `"checked on" date and "A" in`, is not read.
POINTER = re.compile(rf"(?P<headings>(?:{QUOTATION}{HEADING_JOIN})*{QUOTATION}) in `(?P<document>[^`\n]+\.md)`")


def pointers(text: str) -> list[tuple[str, str]]:
    """Each (section, document) pair the text points at, in the order it names them, every heading of a run read."""
    return [
        (section, pointer.group("document"))
        for pointer in POINTER.finditer(text)
        for section in re.findall(QUOTED_HEADING, pointer.group("headings"))
    ]


def has_section(document: str, section: str) -> bool:
    """Whether the document has a heading, at any level, whose text is exactly the section's, read as
    markdown_sections' document_headings reads a document's own headings: a heading-shaped line a code block, a list
    item, or a blockquote holds is its text, as GitHub renders it."""
    return any(heading.group("text") == section for _, heading in document_headings(LINE_BREAK.split(document)))


class ClaudeMdTests(unittest.TestCase):
    def test_the_file_fits_what_codex_reads(self) -> None:
        self.assertLess(len(INSTRUCTIONS.read_bytes()), CODEX_INSTRUCTION_LIMIT)

    def test_each_pointer_names_a_section_its_document_has(self) -> None:
        found = pointers(INSTRUCTIONS.read_text(encoding="utf-8"))
        self.assertTrue(found, "CLAUDE.md points at no section")
        for section, document in found:
            with self.subTest(section=section, document=document):
                path = REPOSITORY_ROOT / document
                self.assertTrue(path.is_file(), f"{document} does not exist")
                self.assertTrue(has_section(path.read_text(encoding="utf-8"), section))

    def test_the_pointed_documents_are_the_ones_named_here(self) -> None:
        named = {document for _, document in pointers(INSTRUCTIONS.read_text(encoding="utf-8"))}
        self.assertEqual(set(POINTED_DOCUMENTS), named)


class PointerReadingTests(unittest.TestCase):
    def test_a_quoted_heading_before_a_document_is_a_pointer(self) -> None:
        text = 'See "Template values" in `docs/adding-a-skill.md`, and "Python checks" in `.github/CONTRIBUTING.md`.'
        self.assertEqual(
            [("Template values", "docs/adding-a-skill.md"), ("Python checks", ".github/CONTRIBUTING.md")],
            pointers(text),
        )

    def test_a_quotation_without_a_document_is_no_pointer(self) -> None:
        self.assertEqual([], pointers('A "checked on" date, and the "Runtime support" table in `docs/skills.md`.'))

    def test_each_quoted_heading_of_a_run_before_a_document_is_a_pointer(self) -> None:
        self.assertEqual(
            [("No such heading", "docs/releasing.md"), ("After tagging", "docs/releasing.md")],
            pointers('"No such heading" and "After tagging" in `docs/releasing.md`'),
        )
        self.assertEqual(
            [("One", "docs/a b.md"), ("Two", "docs/a b.md"), ("Three", "docs/a b.md")],
            pointers('as "One", "Two", or "Three" in `docs/a b.md` says'),
        )
        self.assertEqual(
            [("One", "docs/a.md"), ("Two", "docs/a.md"), ("Three", "docs/a.md")],
            pointers('"One", "Two", and "Three" in `docs/a.md`'),
        )

    def test_a_quotation_the_run_does_not_join_is_no_pointer(self) -> None:
        self.assertEqual(
            [("Runtime support", "docs/skills.md")],
            pointers('A "checked on" date and the "Runtime support" in `docs/skills.md`.'),
        )

    def test_an_unknown_first_heading_of_a_run_is_reported(self) -> None:
        document = "# Releasing\n\n## Before tagging\n\n## After tagging\n"
        found = pointers('"No such heading" and "After tagging" in `docs/releasing.md`')
        self.assertEqual(
            [("No such heading", False), ("After tagging", True)],
            [(section, has_section(document, section)) for section, _ in found],
        )

    def test_a_heading_shaped_line_a_code_block_list_item_or_quote_holds_is_no_section(self) -> None:
        for document in (
            "```bash\n# Validation\n```\n",
            "~~~\n## Validation\n~~~\n",
            "Text.\n\n    # Validation\n",
            "- item\n\n  ## Validation\n",
            "> ## Validation\n",
        ):
            with self.subTest(document=document):
                self.assertFalse(has_section(document, "Validation"))
        self.assertTrue(has_section("```bash\n# Validation\n```\n\n### Validation ###\n", "Validation"))

    def test_a_heading_matches_at_any_level_and_only_whole(self) -> None:
        document = "# Title\n\n## Validation\n\n### The guard's contract\n\n## Validation on Linux\n"
        self.assertTrue(has_section(document, "Validation"))
        self.assertTrue(has_section(document, "The guard's contract"))
        self.assertFalse(has_section(document, "The guard"))
        self.assertFalse(has_section(document, "Linux"))
