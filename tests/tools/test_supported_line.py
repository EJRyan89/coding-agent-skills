"""Regression suite for the supported line: .github/SECURITY.md, the Updating section of docs/installation.md, and the
update skill's section of docs/skills.md must agree."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

from markdown_sections import markdown_section

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
SECURITY = REPOSITORY_ROOT / ".github/SECURITY.md"
INSTALLATION = REPOSITORY_ROOT / "docs" / "installation.md"
SKILLS = REPOSITORY_ROOT / "docs" / "skills.md"
UPDATE_SKILL = REPOSITORY_ROOT / "skills" / "update-coding-agent-skills" / "SKILL.md"
# The one phrase each document states the line with, pinned here as a literal rather than read from any of them: an
# installation follows releases, and following main is the opt-in. The update skill's own SKILL.md states no such line,
# since its script follows it and its agent acts on none of it; the skill's section of docs/skills.md tells the user.
SUPPORTED_LINE = "land on `main` and reach users at the next release tag"
# The line before installations followed releases, which no document may state any longer.
FORMER_LINE = "`main` is the supported line"


def section(text: str, heading: str) -> str:
    """The body of one second-level heading, or an empty string when the heading is absent, as markdown_sections'
    markdown_section reads it: a heading-shaped line a code block, a list item, or a blockquote holds is the
    section's text, never its heading or its end."""
    return markdown_section(text, f"## {heading}") or ""


class SupportedLineTest(unittest.TestCase):
    def test_security_policy_says_fixes_reach_users_at_the_next_release_tag(self) -> None:
        text = section(SECURITY.read_text(encoding="utf-8"), "Supported versions")
        self.assertIn(SUPPORTED_LINE, text)

    def test_security_policy_no_longer_supports_only_the_latest_release(self) -> None:
        self.assertNotIn("Only the latest release is supported", SECURITY.read_text(encoding="utf-8"))

    def test_installation_updating_section_names_the_same_line(self) -> None:
        text = section(INSTALLATION.read_text(encoding="utf-8"), "Updating")
        self.assertIn(SUPPORTED_LINE, text)

    def test_the_update_skills_reference_section_names_the_same_line(self) -> None:
        text = section(SKILLS.read_text(encoding="utf-8"), "`update-coding-agent-skills`")
        self.assertIn(SUPPORTED_LINE, text)

    def test_no_document_still_names_main_as_the_supported_line(self) -> None:
        for path in (SECURITY, INSTALLATION, SKILLS, UPDATE_SKILL):
            with self.subTest(path=path.name):
                self.assertNotIn(FORMER_LINE, path.read_text(encoding="utf-8"))

    def test_section_reads_only_the_named_heading(self) -> None:
        text = "# Title\n\n## Updating\n\nKept.\n\n## Uninstalling\n\nDropped.\n"
        # The body is the section's lines joined, as markdown_section gives them: it no longer carries the heading
        # line's break and the next heading's leading one, which no caller reads, since each asks whether it holds text.
        self.assertEqual("\nKept.\n", section(text, "Updating"))
        self.assertEqual("", section(text, "Missing"))


class SectionReadingTest(unittest.TestCase):
    def test_a_heading_shaped_line_in_a_code_block_neither_starts_nor_ends_a_section(self) -> None:
        text = "## Updating\n\n```bash\n## Other\n```\n\nland here\n\n## Next\n\nnot here\n"
        body = section(text, "Updating")
        self.assertIn("land here", body)
        self.assertNotIn("not here", body)
        self.assertEqual("", section("```\n## Updating\n```\n\nland here\n", "Updating"))
