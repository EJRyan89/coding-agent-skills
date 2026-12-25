"""Regression suite for docs/implementing-changes.md: the profile must carry every section implement-change names."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import frontmatter
from markdown_sections import document_headings, markdown_section, top_level_sections
from text_lines import LINE_BREAK

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
PROFILE = REPOSITORY_ROOT / "docs" / "implementing-changes.md"
SKILL = REPOSITORY_ROOT / ".claude" / "skills" / "implement-change" / "SKILL.md"
SCRIPT = ".claude/skills/implement-change/scripts/pull_request.py"
REQUIRED_HEADINGS = (
    "Size gate",
    "Worktree",
    "Validation",
    "Contract files",
    "Documentation",
    "Model guidance",
    "Pull requests",
)
# A step's heading text in implement-change's SKILL.md: its number, a full stop, and its name.
STEP_HEADING = re.compile(r"\d+\. (.+)")
# Sections the profile holds for this repository's own work, which the implement-change skill does not read.
REPOSITORY_HEADINGS = ("Shared code",)
ISSUE_TEMPLATES = REPOSITORY_ROOT / ".github" / "ISSUE_TEMPLATE"


def headings(text: str) -> dict[str, str]:
    """Map each second-level heading to its body, as markdown_sections' top_level_sections reads the document's own
    sections: a heading-shaped line a code block, a list item, or a blockquote holds is its section's text."""
    lines = LINE_BREAK.split(text)
    return {
        heading.group("text"): "\n".join(lines[index + 1 : end]).strip()
        for index, heading, end in top_level_sections(lines, 2)
    }


def skill_steps(text: str) -> list[str]:
    """The name of each step heading, a second-level heading STEP_HEADING matches, in order, as markdown_sections'
    document_headings reads the document's own headings: a heading-shaped line a code block, a list item, or a
    blockquote holds is its text."""
    lines = LINE_BREAK.split(text)
    names = (heading.group("text") for _, heading in document_headings(lines) if heading.group("marks") == "##")
    return [step.group(1) for name in names if (step := STEP_HEADING.fullmatch(name))]


class ImplementingChangesProfileTest(unittest.TestCase):
    def test_profile_has_every_required_heading_with_content(self) -> None:
        found = headings(PROFILE.read_text(encoding="utf-8"))
        for name in REQUIRED_HEADINGS + REPOSITORY_HEADINGS:
            with self.subTest(heading=name):
                self.assertIn(name, found, f"docs/implementing-changes.md lacks a '## {name}' section")
                self.assertTrue(found[name], f"'## {name}' is empty")
        self.assertEqual(set(REQUIRED_HEADINGS + REPOSITORY_HEADINGS), set(found), "a section this suite does not hold")

    def test_a_heading_shaped_line_in_a_code_block_is_its_section_s_text(self) -> None:
        found = headings("# Title\n\n## Size gate\n\n```bash\n## Worktree\n```\n\n> ## Validation\n")
        self.assertEqual({"Size gate": "```bash\n## Worktree\n```\n\n> ## Validation"}, found)

    def test_a_step_heading_is_read_only_where_the_document_holds_it(self) -> None:
        text = "# Skill\n\n## 1. Worktree\n\n```bash\n## 2. Fenced\n```\n\n- ## 3. Listed\n\n### 4. Deeper\n\n"
        text += "## 5. Plan\n"
        self.assertEqual(["Worktree", "Plan"], skill_steps(text))

    def test_headings_detector_reports_a_missing_section(self) -> None:
        found = headings("# Title\n\n## Size gate\n\nText.\n\n## Worktree\n\n")
        self.assertEqual({"Size gate": "Text.", "Worktree": ""}, found)
        self.assertNotIn("Validation", found)

    def test_skill_names_each_required_heading(self) -> None:
        text = SKILL.read_text(encoding="utf-8")
        for name in REQUIRED_HEADINGS:
            with self.subTest(heading=name):
                self.assertIn(f"*{name}*", text)

    def test_skill_finds_the_bug_class_before_the_fix(self) -> None:
        steps = skill_steps(SKILL.read_text(encoding="utf-8"))
        self.assertIn("Bug class", steps)
        self.assertLess(steps.index("Bug class"), steps.index("Implement"))

    def test_step_8_drafts_brings_current_checks_pushes_then_opens(self) -> None:
        section = markdown_section(SKILL.read_text(encoding="utf-8"), "## 8. Pull request")
        assert section is not None
        steps = [
            "1. Draft the body",
            "pull_request.py draft --closes",
            "Write the title",
            "2. Bring the branch up to date",
            "3. Check both files",
            "*Validation*'s title and body checks",
            "pull_request.py check --title-file",
            "4. Push the branch",
            "5. Open the pull request",
            "pull_request.py open --title-file",
        ]
        found = [section.find(step) for step in steps]
        self.assertNotIn(-1, found, dict(zip(steps, found, strict=True)))
        self.assertEqual(sorted(found), found)
        self.assertIn("upgrade note", section)

    def test_skill_hands_over_the_title_and_the_upgrade_note_with_the_plan(self) -> None:
        plan = markdown_section(SKILL.read_text(encoding="utf-8"), "## 5. Plan")
        assert plan is not None
        self.assertIn("- the pull request's title, and whether the change owes an upgrade note", plan)

    def test_profile_states_both_starts_and_the_base_rules(self) -> None:
        found = headings(PROFILE.read_text(encoding="utf-8"))
        self.assertIn("**In the hub.**", found["Worktree"])
        self.assertIn("**In a worktree a runtime already made**", found["Worktree"])
        self.assertIn("create no second tree", found["Worktree"])
        for rule in ("`git rebase origin/main`", "never rebase or force-push it", "If a push is rejected"):
            with self.subTest(rule=rule):
                self.assertIn(rule, found["Pull requests"])
        self.assertIn("`## Upgrade note`", found["Pull requests"])

    def test_profile_asks_for_a_design_before_a_new_mechanism_as_the_size_gate_s_one_exception(self) -> None:
        # A mechanism coded without a design left its unlisted cases to the next issues, so the gate
        # itself names what a mechanism is, who reads the design, and where it is recorded.
        gate = headings(PROFILE.read_text(encoding="utf-8"))["Size gate"]
        self.assertIn("**Design first for a new mechanism.**", gate)
        for kind in (
            "a refusal",
            "a `FAILED`",
            "an exit code",
            "a reader of outside",
            "a validation policy",
            "persists",
        ):
            with self.subTest(kind=kind):
                self.assertIn(kind, gate)
        for rule in ("before any code", "One review", "`Design` paragraph", "one exception", "plain fix", "escaped"):
            with self.subTest(rule=rule):
                self.assertIn(rule, gate)

    def test_profile_reverts_an_unreleased_merged_fix_instead_of_patching_on_top(self) -> None:
        # A regression patched on top of the fix that caused it broke something else, so the
        # profile asks for the redo to start from before that fix.
        rules = headings(PROFILE.read_text(encoding="utf-8"))["Pull requests"]
        self.assertIn("**Revert, don't stack.**", rules)
        for rule in ("`## Introduced`", "no release tag holds", "git revert -n", "later commits", "squash-merged"):
            with self.subTest(rule=rule):
                self.assertIn(rule, rules)
        self.assertIn("``Reverts `<path>` to its state before <commit>`` line is written only for a file", rules)

    def test_skill_checks_each_fact_of_a_revert_by_its_command_and_asks_for_the_design(self) -> None:
        text = SKILL.read_text(encoding="utf-8")
        bug_class = markdown_section(text, "## 3. Bug class")
        assert bug_class is not None
        for command in (
            "git merge-base --is-ancestor '<commit>' '<base>'",
            "git tag --contains '<commit>'",
            "git show --stat '<commit>'",
            "git log --oneline '<commit>..<base>' -- '<file>'",
            "git revert -n '<commit>'",
        ):
            with self.subTest(command=command):
                self.assertIn(f"`{command}`", bug_class)
        gate = markdown_section(text, "## 4. Size gate and lessons")
        assert gate is not None
        self.assertIn("A change that adds a mechanism, as *Size gate* defines one", gate)
        self.assertIn("write no code until the review is back", gate)

    def test_bug_and_enhancement_templates_ask_for_known_siblings(self) -> None:
        for name in ("bug.md", "enhancement.md"):
            with self.subTest(template=name):
                self.assertIn("known siblings", (ISSUE_TEMPLATES / name).read_text(encoding="utf-8"))

    def test_bug_template_asks_when_the_defect_was_introduced(self) -> None:
        # A milestone records when a defect was found; this section records when it was made, so a release's bugs
        # tell a regression a change made from a latent defect found later.
        text = (ISSUE_TEMPLATES / "bug.md").read_text(encoding="utf-8")
        order = [line for line in text.splitlines() if line.startswith("## ")]
        self.assertEqual(
            ["## Reproduction", "## Expected", "## Actual", "## Introduced", "## Commit and environment"], order
        )
        section = headings(text)["Introduced"]
        for asked in ("pull request", "git log -S", "git blame", "release tag", "was itself a fix", "upstream change"):
            with self.subTest(asked=asked):
                self.assertIn(asked, section)
        for answer in ("predates <tag>", "unknown", "name what you searched"):
            with self.subTest(answer=answer):
                self.assertIn(answer, section)
        # A release's notes count its closed bugs by origin label, so the comment names each label and when it applies.
        for label in ("apply one origin label", "hardening when", "regression when", "latent when", "apply none"):
            with self.subTest(label=label):
                self.assertIn(label, section)

    def test_each_procedure_that_files_a_bug_fills_its_introduced_section(self) -> None:
        for path in (
            ".github/CONTRIBUTING.md",
            "docs/implementing-changes.md",
            ".claude/skills/audit-repository/SKILL.md",
            ".claude/skills/implement-change/references/brief.md",
            ".claude/skills/evaluate-skill/SKILL.md",
        ):
            with self.subTest(path=path):
                self.assertIn("`## Introduced`", (REPOSITORY_ROOT / path).read_text(encoding="utf-8"))

    def test_each_route_that_files_a_bug_from_a_body_file_applies_its_labels(self) -> None:
        # gh issue create --body-file applies none of the template's labels, and a release's notes count its fixed
        # issues by the kind and origin labels, so every route that files a bug names both.
        for path in (
            "docs/releasing.md",
            "docs/implementing-changes.md",
            ".github/CONTRIBUTING.md",
            "CLAUDE.md",
            ".claude/skills/implement-change/references/brief.md",
            ".claude/skills/evaluate-skill/SKILL.md",
        ):
            text = " ".join((REPOSITORY_ROOT / path).read_text(encoding="utf-8").split())
            with self.subTest(path=path):
                self.assertRegex(text, r"--label bug|pass (its|the template's) kind label with `--label`")
                self.assertIn("origin label", text)
                self.assertRegex(text, "applies none of (a|the) template's labels")

    def test_each_procedure_that_rules_on_a_surviving_mutant_copies_no_result_into_the_pull_request(self) -> None:
        # The Mutation gate job's step summary is the record for the head it names, as CLAUDE.md says, so no
        # procedure asks for a ruling on a mutant anywhere on GitHub.
        for path in (".github/pull_request_template.md", "docs/implementing-changes.md"):
            text = " ".join((REPOSITORY_ROOT / path).read_text(encoding="utf-8").split())
            with self.subTest(path=path):
                self.assertIn("copy no result into the pull request", text)
                self.assertNotIn("Mutation survivors", text)
        for path in (
            "docs/lessons.md",
            "CLAUDE.md",
            ".github/CONTRIBUTING.md",
            ".claude/skills/implement-change/SKILL.md",
        ):
            with self.subTest(path=path):
                self.assertNotIn("Mutation survivors", (REPOSITORY_ROOT / path).read_text(encoding="utf-8"))

    def test_step_8_pastes_no_title_into_a_command(self) -> None:
        section = markdown_section(SKILL.read_text(encoding="utf-8"), "## 8. Pull request")
        assert section is not None
        commands = re.findall(r"^ *```bash\n *(.+)\n *```$", section, flags=re.MULTILINE)
        self.assertEqual(3, len(commands), commands)
        for command in commands:
            with self.subTest(command=command):
                self.assertTrue(command.startswith(f"python -B {SCRIPT} "))
                self.assertNotIn("--title ", command)
        self.assertNotIn("gh pr create", section)

    def test_skill_body_names_no_repository_command(self) -> None:
        lines = frontmatter.document_lines(frontmatter.document_text(SKILL))
        found = frontmatter.split(lines)
        if found is None:
            self.fail("implement-change has no frontmatter")
        body = "\n".join(lines[found[1] :])
        for literal in ("tools/worktrees.py", "run_validation", "deploy.py", "change-skill", "releasing.md"):
            with self.subTest(literal=literal):
                self.assertNotIn(literal, body)
