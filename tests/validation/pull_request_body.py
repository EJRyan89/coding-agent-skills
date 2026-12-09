"""The pull request body guards: the body names each issue it closes in a `Closes #<n>` line of its own, and a pull
request titled `fix` fills its body's `## Forms considered` section.

The closing-line check reads the body through ejryan89-skill-core's `closing_references`, the reader the
`implement-change` repository skill's body check shares, so a body its check passes is one this check passes: every
closing reference GitHub reads, on every line, code spans, code blocks, and comments the author wrote included, since
the squash commit carries the body into main as written and GitHub closes an issue a commit message on the default
branch names anywhere in it, and a line that opens with a closing keyword before the start of a reference that names
no issue, such as `Closes #abc`. A comment copied from the pull request template is the template's text, not the
author's, and is not read.

The forms-considered check holds the section's shape, never its judgment, as ejryan89-skill-core's `forms_considered`
reads it, the reader the `implement-change` repository skill's body check shares: a fix body has the heading, and
under it text of the author's own, not nothing and not the template's guidance left as it was.

The reader-output check holds a pull request of any type that changes a record tools/reader_outputs.py writes, under
tests/fixtures/reader-outputs/, against its merge base with main, to a line of the body's own for each, outside the
comments GitHub hides, `Reader output `<module.function>`: <why each move is right>`. Whether the reason is right is
review's judgment; the check holds only that each moved record is explained.
"""

from __future__ import annotations

import sys
from pathlib import Path

# forms_considered is imported before validation_support, which puts ejryan89-skill-core on sys.path too, so this
# module states the path itself.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

from closing_references import stray_closing_lines
from flat_text import flat_text
from forms_considered import FIX_TYPE, FORMS_HEADING, FormsFault, forms_fault, is_fix_title, placeholder_forms
from git_client import output_line
from hidden_comments import without_hidden_comments
from implementation_profile import PROFILE as PROFILE_DOC
from markdown_sections import code_block_lines, code_spans, list_item
from pull_request_title import head_branch
from text_lines import text_lines
from validation_support import REPOSITORY_ROOT, PullRequestChecks, markdown_section

from tools.reader_outputs import RECORD_SUFFIX, RECORDS
from tools.release_notes import RELEASE_BRANCH, ReleaseNotesError, git_output

TEMPLATE = ".github/pull_request_template.md"
PROFILE_HEADING = "## Pull requests"
# The folder of the records tools/reader_outputs.py writes, and the body line that explains a change to one.
READER_OUTPUTS = RECORDS.as_posix()
# What an explaining line starts with, before the reader's name in a code span, a colon, and the reason.
READER_OUTPUT_LEAD = "Reader output "
# Readers of one line's code spans, each on a line its caller's own walk read as prose, where markdown_sections'
# prose_code_spans, the one reader of a document's spans, gives no column.
LANGUAGE_READER_ALLOWED = {
    "explained_reader": "reads the span at the start of one line its caller's code_block_lines walk read as prose",
}


def is_fix(title: str | None, branch: str | None) -> bool:
    """Whether the pull request is a fix: by its title's type when there is a title, otherwise by its branch's kind,
    as in a local run given only --pr-body on a `fix/<name>` branch. Case is ignored, so `Fix: ...` is a fix here as
    well as a title the title check refuses."""
    if title is not None:
        return is_fix_title(title)
    return branch is not None and "/" in branch and branch.split("/", 1)[0].lower() == FIX_TYPE


def forms_problems(body: str, fix: bool, template: str) -> list[str]:
    """What is wrong with a fix body's `## Forms considered` section; a body that is not a fix's owes none."""
    if not fix:
        return []
    fault = forms_fault(body, template)
    guide = f'"Pull requests" in {PROFILE_DOC} says what it holds'
    if fault is FormsFault.MISSING:
        return [
            f"a pull request titled `{FIX_TYPE}` has no `{FORMS_HEADING}` section in its body; add one from "
            f"{TEMPLATE}, naming the construct, its catalogue with each entry's decision, the callers and skills "
            f"checked, and the regression test that fails with the fix reverted ({guide})"
        ]
    if fault is FormsFault.PLACEHOLDER:
        return [
            f"the `{FORMS_HEADING}` section of a pull request titled `{FIX_TYPE}` is still the placeholder from "
            f"{TEMPLATE}; replace it with this fix's own forms ({guide})"
        ]
    if fault is FormsFault.EMPTY:
        return [
            f"the `{FORMS_HEADING}` section of a pull request titled `{FIX_TYPE}` is empty; write the construct, its "
            f"catalogue with each entry's decision, the callers and skills checked, and the regression test that "
            f"fails with the fix reverted ({guide})"
        ]
    return []


def closing_line_problems(body: str, template: str) -> list[str]:
    """Each line of the body that closes an issue outside a `Closes #<n>` line of its own, and each such line the
    rendered body does not show, as closing_references reads them."""
    return [
        (
            f"line {line.number} of the pull request body is a `Closes #<number>` line hidden from the rendered body, "
            f"in a comment or a code block: {flat_text(line.text)!r}; it will close its issue on merge without GitHub "
            "linking it, so the project board never sees the close; move it where the body shows it, or delete it "
            f'("Pull requests" in {PROFILE_DOC})'
        )
        if line.hidden
        else (
            f"line {line.number} of the pull request body closes an issue outside a `Closes #<number>` line of its "
            f"own: {flat_text(line.text)!r}; GitHub reads a closing reference anywhere in the body, code and comments "
            "included, so name each issue the change resolves on a line of its own and reword any other reference "
            f'without a closing keyword ("Pull requests" in {PROFILE_DOC})'
        )
        for line in stray_closing_lines(body, template)
    ]


def changed_records(root: Path) -> list[str]:
    """The reader of each record the branch adds, changes, or removes against its merge base with main."""
    merge_base = output_line(git_output(root, "merge-base", "HEAD", RELEASE_BRANCH))
    listed = git_output(root, "diff", "-z", "--no-renames", "--name-only", merge_base, "HEAD", "--", READER_OUTPUTS)
    names = set()
    for path in listed.split("\0"):
        folder, _, name = path.rpartition("/")
        if folder == READER_OUTPUTS and name.endswith(RECORD_SUFFIX):
            names.add(name.removesuffix(RECORD_SUFFIX))
    return sorted(names)


def explained_reader(line: str) -> str | None:
    """The reader a line or list item explains, `Reader output `<name>`: <why>` with a reason after the colon, or
    None."""
    text = list_item(line) or line.strip()
    if not text.startswith(READER_OUTPUT_LEAD):
        return None
    spans = code_spans(text)
    if not spans or spans[0].start != len(READER_OUTPUT_LEAD):
        return None
    reason = text[spans[0].end :]
    return spans[0].text if reason.startswith(":") and reason[1:].strip(" \t") else None


def reader_output_problems(body: str, changed: list[str]) -> list[str]:
    """Each changed record the body explains on no `Reader output` line of its own, or list item, outside the
    comments GitHub hides and every code block, as markdown_sections' code_block_lines places one."""
    lines = text_lines(without_hidden_comments(body))
    code = code_block_lines(lines)
    explained = {name for index, line in enumerate(lines) if index not in code and (name := explained_reader(line))}
    return [
        f"the pull request changes {READER_OUTPUTS}/{name}{RECORD_SUFFIX}, the record of {name}'s output, and its body "
        f"has no line `Reader output `{name}`: <why each move is right>`; say why each output it moves is right "
        "(tools/reader_outputs.py)"
        for name in changed
        if name not in explained
    ]


class PullRequestBodyPolicies(PullRequestChecks):
    def test_the_body_names_each_issue_it_closes_in_a_closes_line_of_its_own(self) -> None:
        # Without a body there is nothing to judge, so a local run passes, as the title check does without a title.
        body = self.pull_request.body_text()
        if body is None:
            return
        template = (REPOSITORY_ROOT / TEMPLATE).read_text(encoding="utf-8")
        self.assertEqual([], closing_line_problems(body, template))

    def test_a_fix_body_fills_its_forms_considered_section(self) -> None:
        # Without a body there is nothing to judge, so a local run passes, as the title check does without a title.
        body = self.pull_request.body_text()
        if body is None:
            return
        title = self.pull_request.title_text()
        branch = None
        if title is None:
            try:
                branch = head_branch()
            except ReleaseNotesError as error:
                self.fail(f"the forms-considered check cannot read the checkout's branch: {error}")
        template = (REPOSITORY_ROOT / TEMPLATE).read_text(encoding="utf-8")
        self.assertEqual([], forms_problems(body, is_fix(title, branch), template))

    def test_the_template_and_the_profile_name_the_section(self) -> None:
        problems = []
        template = (REPOSITORY_ROOT / TEMPLATE).read_text(encoding="utf-8")
        if markdown_section(template, FORMS_HEADING) is None:
            problems.append(f"{TEMPLATE} has no `{FORMS_HEADING}` section for a fix to fill")
        elif not all(placeholder_forms(template)):
            problems.append(
                f"{TEMPLATE}'s `{FORMS_HEADING}` section holds no placeholder, or no guidance in a comment, for the "
                "author"
            )
        profile = markdown_section((REPOSITORY_ROOT / PROFILE_DOC).read_text(encoding="utf-8"), PROFILE_HEADING)
        if profile is None or f"`{FORMS_HEADING}`" not in profile:
            problems.append(f"{PROFILE_DOC} does not name `{FORMS_HEADING}` under {PROFILE_HEADING}")
        self.assertEqual([], problems)

    def test_the_body_explains_each_reader_output_record_the_pull_request_changes(self) -> None:
        # Without a body there is nothing to judge, so a local run passes, as the title check does without a title.
        body = self.pull_request.body_text()
        if body is None:
            return
        try:
            changed = changed_records(REPOSITORY_ROOT)
        except ReleaseNotesError as error:
            self.fail(f"the reader-output check cannot read the branch's changes: {error}")
        self.assertEqual([], reader_output_problems(body, changed))
