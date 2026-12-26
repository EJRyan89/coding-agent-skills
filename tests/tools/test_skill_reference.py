"""Regression suite for tools/skill_reference.py: generating docs/skills.md and reporting where it drifts."""

from __future__ import annotations

import contextlib
import errno
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, override
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))


from tools import skill_reference

INITIAL_REFERENCE = (
    "# Skills\n\nIntro.\n\n<!-- generated:summary -->\n<!-- /generated:summary -->\n\n## Runtime support\n\n"
    "<!-- generated:runtime-support -->\n<!-- /generated:runtime-support -->\n"
)
README = (
    "# Fixture\n\n## Included skills\n\n| Skill | What it does |\n|---|---|\n"
    "| [`alpha`](docs/skills.md#alpha) | Sweeps. |\n| `suite` | A bundle: [`beta`](docs/skills.md#beta). |\n\n"
    "See [Skills](docs/skills.md) and [Runtime support](docs/skills.md#runtime-support).\n\n## Other\n"
)


def stat_denied(target: Path) -> contextlib.AbstractContextManager[object]:
    """Path.stat refuses `target` alone, as a file system does a path the tool may not examine."""
    real = Path.stat

    def stat(path: Path, *args: Any, **kwargs: Any) -> os.stat_result:
        if path == target:
            raise PermissionError(errno.EACCES, "Access is denied", str(path))
        return real(path, *args, **kwargs)

    return mock.patch.object(Path, "stat", stat)


class SkillReferenceTestCase(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory(prefix="skill-reference-test.")
        self.root = Path(self._temporary.name).resolve() / "Repo With Spaces"
        (self.root / "docs").mkdir(parents=True)
        (self.root / ".claude" / "skills").mkdir(parents=True)
        self.write_json("source.json", {"id": "test/skills", "bundles": {"suite": {"members": ["beta"]}}})
        self.add_skill(
            "alpha",
            'description: "Sweeps every repository on {{UPDATE_CHANNEL}}, '
            '\\"carefully\\". Use it when asked to sweep."\nargument-hint: "[--flag X]"',
            {
                "required_vars": ["UPDATE_CHANNEL"],
                "opt_in": True,
                "tools": ["copilot"],
                "runtime_support": {
                    "claude-code": "full",
                    "codex": {"level": "none", "reason": "Not tried."},
                    "copilot-cli": {
                        "level": "partial",
                        "needs": ["user-only-start", "agent-delegation"],
                        "reason": "Start it interactively.",
                    },
                },
            },
        )
        self.add_skill(
            "beta",
            "description: 'Beta''s plain description.'\ndisable-model-invocation: true",
            {"skill_deps": ["gamma"], "tools": ["gh"], "optional_tools": ["dotnet-format"]},
        )
        self.add_skill("gamma", "description: Internal support.", {"selectable": False, "tools": ["copilot"]})
        (self.root / "README.md").write_text(README, encoding="utf-8")
        self.reference = self.root / "docs" / "skills.md"
        self.reference.write_text(INITIAL_REFERENCE, encoding="utf-8")

    @override
    def tearDown(self) -> None:
        self._temporary.cleanup()

    def write_json(self, relative: str, document: object) -> None:
        (self.root / relative).write_text(json.dumps(document), encoding="utf-8")

    def add_skill(self, name: str, frontmatter: str, metadata: dict[str, object], body: str = "Body.\n") -> None:
        directory = self.root / "skills" / name
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "SKILL.md").write_text(f"---\nname: {name}\n{frontmatter}\n---\n\n{body}", encoding="utf-8")
        (self.root / "deploy-meta").mkdir(exist_ok=True)
        self.write_json(f"deploy-meta/{name}.json", {"required_vars": [], "shared_deps": [], **metadata})

    def text(self) -> str:
        return self.reference.read_text(encoding="utf-8")

    def add_prose(self, name: str, prose: str) -> None:
        marker = f"<!-- /generated:{name} -->"
        self.reference.write_text(self.text().replace(marker, f"{marker}\n\n{prose}"), encoding="utf-8")

    def written_and_explained(self) -> None:
        skill_reference.write(self.root)
        self.add_prose("alpha", "Alpha's flag explained.")
        self.add_prose("beta", "Beta explained.")

    def test_an_optional_setting_is_named_as_optional(self) -> None:
        metadata = json.loads((self.root / "deploy-meta" / "alpha.json").read_text(encoding="utf-8"))
        metadata["required_vars"] = ["UPDATE_CHANNEL", "REPO_CLEANUP_PROTECTED"]
        self.write_json("deploy-meta/alpha.json", metadata)
        skill_reference.write(self.root)
        self.assertIn(
            "Needs `copilot` (optional), the `REPO_CLEANUP_PROTECTED` setting (optional), and the `UPDATE_CHANNEL` "
            "setting.",
            self.text(),
        )

    @unittest.skipIf(
        sys.platform == "win32", "a symbolic link needs a privilege there, and only work on this repository runs this"
    )
    def test_write_replaces_a_link_at_the_reference_and_refuses_one_at_its_folder_never_writing_through(
        self,
    ) -> None:
        elsewhere = self.root.parent / "elsewhere"
        elsewhere.mkdir()
        outside = elsewhere / "skills.md"
        outside.write_text(INITIAL_REFERENCE, encoding="utf-8")
        self.reference.unlink()
        self.reference.symlink_to(outside)
        skill_reference.write(self.root)
        self.assertFalse(self.reference.is_symlink())
        self.assertIn("## `alpha`", self.text())
        self.assertEqual(INITIAL_REFERENCE, outside.read_text(encoding="utf-8"))
        shutil.rmtree(self.root / "docs")
        (self.root / "docs").symlink_to(elsewhere, target_is_directory=True)
        with self.assertRaisesRegex(OSError, "docs is a link, which a write of a tracked file never goes through"):
            skill_reference.write(self.root)
        self.assertEqual(INITIAL_REFERENCE, outside.read_text(encoding="utf-8"))

    def test_write_adds_a_generated_section_for_each_selectable_skill(self) -> None:
        skill_reference.write(self.root)
        text = self.text()

        self.assertLess(text.index("## `alpha`"), text.index("## `beta`"))
        self.assertNotIn("gamma", text)
        self.assertIn(
            "| [`alpha`](#alpha) | You or the agent | Opt-in | Deployer only | `copilot` (optional), "
            "the `UPDATE_CHANNEL` setting |",
            text,
        )
        # beta takes no value a plugin cannot answer, so the default plugin, named for the source's repository,
        # carries it; alpha takes UPDATE_CHANNEL, so only the deployer installs it.
        self.assertIn("| [`beta`](#beta) | You | `suite` bundle | `skills` | `dotnet-format` (optional), `gh` |", text)
        self.assertIn('Sweeps every repository on `UPDATE_CHANNEL`, "carefully".', text)
        self.assertIn("```text\n/alpha [--flag X]\n```", text)
        self.assertIn(
            "Opt-in: deploy it with `--include alpha`. Needs `copilot` (optional) and the `UPDATE_CHANNEL` setting.",
            text,
        )
        self.assertIn("Beta's plain description.", text)
        self.assertIn("```text\n/beta\n```", text)
        self.assertIn(
            "Started by you. Installed with the `suite` bundle. Needs `dotnet-format` (optional) and `gh`. "
            "Takes no arguments.",
            text,
        )
        # A skill lists only the tools it declares: beta does not run gamma's copilot through its dependency.
        self.assertNotIn("copilot", text[text.index("## `beta`") :])

    def test_write_generates_the_runtime_support_table_and_explains_each_partial_or_none(self) -> None:
        skill_reference.write(self.root)
        text = self.text()
        start, end = text.index("<!-- generated:runtime-support -->"), text.index("<!-- /generated:runtime-support -->")

        self.assertEqual(
            "<!-- generated:runtime-support -->\n"
            "| Skill | Claude Code | Codex CLI | Copilot CLI |\n"
            "|---|---|---|---|\n"
            "| [`alpha`](#alpha) | Full | None | Partial |\n"
            "| [`beta`](#beta) | Not declared | Not declared | Not declared |\n"
            "\n"
            "- `alpha` on Codex CLI: none. Not tried.\n"
            "- `alpha` on Copilot CLI: partial, lacking `user-only-start` and `agent-delegation`. "
            "Start it interactively.\n",
            text[start:end],
        )

    def test_a_section_without_hand_written_prose_is_reported(self) -> None:
        skill_reference.write(self.root)
        self.add_prose("alpha", "Alpha's flag explained.")

        self.assertEqual(
            ["docs/skills.md: section `beta` has no hand-written explanation after its generated block"],
            skill_reference.problems(self.root),
        )

    def test_a_current_reference_has_no_problems_and_write_leaves_it_unchanged(self) -> None:
        self.written_and_explained()
        before = self.reference.read_bytes()

        self.assertEqual([], skill_reference.problems(self.root))
        skill_reference.write(self.root)
        self.assertEqual(before, self.reference.read_bytes())

    def test_a_skill_heading_inside_a_fence_of_the_prose_is_the_fences_text(self) -> None:
        skill_reference.write(self.root)
        self.add_prose("alpha", "Alpha's flag explained, as in:\n\n```markdown\n## `beta`\n\nA quoted section.\n```")
        self.add_prose("beta", "Beta explained.")
        before = self.reference.read_bytes()

        self.assertEqual([], skill_reference.problems(self.root))
        skill_reference.write(self.root)
        self.assertEqual(before, self.reference.read_bytes())

    def test_a_skill_heading_after_a_lone_cr_starts_its_section(self) -> None:
        # CommonMark ends a line at a lone CR, so each skill's heading starts its section; read at LF alone, the
        # sections run together and the reference lacks one.
        skill_reference.write(self.root)
        self.add_prose("alpha", "Alpha explained.")
        self.add_prose("beta", "Beta explained.")
        # add_prose writes with the platform's line end, so the reference is CRLF-ended on Windows: end each line at a
        # lone CR from the text's own lines.
        lone = self.text().replace("\n", "\r").encode()
        self.reference.write_bytes(lone)

        stale = "docs/skills.md: generated content is stale; run python tools/skill_reference.py --write"
        self.assertEqual([stale], skill_reference.problems(self.root))
        skill_reference.write(self.root)
        self.assertEqual(lone.replace(b"\r", b"\n"), self.reference.read_bytes())

    def test_write_keeps_the_reference_s_dominant_line_ending_on_every_line(self) -> None:
        # A reference saved with CRLF, as an editor on Windows may, is regenerated with CRLF, its prose included, as a
        # mixed one is with the ending most of its lines have. Each is written as bytes, so the test is the same on
        # every platform.
        self.written_and_explained()
        text = self.reference.read_bytes().decode("utf-8").replace("\r\n", "\n")
        skill_md = self.root / "skills" / "alpha" / "SKILL.md"
        skill_md.write_bytes(skill_md.read_bytes().replace(b"[--flag X]", b"[--other Y]"))
        self.reference.write_bytes(text.encode("utf-8"))
        skill_reference.write(self.root)
        regenerated = self.reference.read_bytes().decode("utf-8")
        self.assertNotEqual(text, regenerated)
        self.assertNotIn("\r", regenerated)
        crlf = text.replace("\n", "\r\n")
        first = text.index("\n") + 1
        for name, stored, ending in (
            ("crlf", crlf, "\r\n"),
            ("mostly crlf", text[:first] + crlf[first + 1 :], "\r\n"),
            ("mostly lf", text.replace("\n", "\r\n", 1), "\n"),
        ):
            with self.subTest(name):
                self.reference.write_bytes(stored.encode("utf-8"))
                skill_reference.write(self.root)
                written = self.reference.read_bytes().decode("utf-8")
                self.assertEqual(regenerated.replace("\n", ending), written)

    def test_a_frontmatter_change_makes_the_reference_stale_until_written(self) -> None:
        self.written_and_explained()
        skill_md = self.root / "skills" / "alpha" / "SKILL.md"
        skill_md.write_text(skill_md.read_text(encoding="utf-8").replace("[--flag X]", "[--other Y]"), encoding="utf-8")

        self.assertEqual(
            ["docs/skills.md: generated content is stale; run python tools/skill_reference.py --write"],
            skill_reference.problems(self.root),
        )
        skill_reference.write(self.root)
        self.assertEqual([], skill_reference.problems(self.root))
        self.assertIn("/alpha [--other Y]", self.text())
        self.assertIn("Alpha's flag explained.", self.text())

    def test_a_new_skill_is_reported_and_write_adds_its_section_in_order(self) -> None:
        self.written_and_explained()
        self.add_skill("aardvark", "description: First. Use it when testing.", {})
        (self.root / "README.md").write_text(
            README.replace("| [`alpha`]", "| `aardvark` | First. |\n| [`alpha`]"), encoding="utf-8"
        )

        found = skill_reference.problems(self.root)
        self.assertIn("docs/skills.md: no section for `aardvark`", found)
        skill_reference.write(self.root)
        text = self.text()
        self.assertLess(text.index("## `aardvark`"), text.index("## `alpha`"))
        self.assertEqual(
            ["docs/skills.md: section `aardvark` has no hand-written explanation after its generated block"],
            skill_reference.problems(self.root),
        )

    def test_a_section_for_a_removed_skill_is_reported_and_kept(self) -> None:
        self.written_and_explained()
        self.reference.write_text(self.text() + "\n## `retired`\n\nGone.\n", encoding="utf-8")

        self.assertIn(
            "docs/skills.md: section `retired` names no selectable skill; remove it",
            skill_reference.problems(self.root),
        )
        skill_reference.write(self.root)
        self.assertIn("## `retired`\n\nGone.", self.text())

    def test_reading_arguments_requires_an_argument_hint(self) -> None:
        self.add_skill(
            "beta",
            "description: Beta. Use it when testing.",
            {"skill_deps": ["gamma"], "tools": ["gh"]},
            body="Use $ARGUMENTS.\n",
        )
        self.written_and_explained()

        self.assertEqual(
            ["skills/beta/SKILL.md reads $ARGUMENTS but declares no argument-hint"],
            skill_reference.problems(self.root),
        )

    def test_a_model_invocable_description_must_say_when_to_use_the_skill(self) -> None:
        # The description is all the model has when deciding to start a skill on its own; a user-only skill's
        # description never triggers anything, so beta needs no such clause.
        self.add_skill("alpha", "description: Sweeps every repository.", {"required_vars": ["UPDATE_CHANNEL"]})
        self.written_and_explained()

        self.assertEqual(
            [
                "skills/alpha/SKILL.md: the model may start it, so its description must say what it does, then when to "
                'use it ("Use it when ..."); see "Description" in docs/adding-a-skill.md'
            ],
            skill_reference.problems(self.root),
        )

    def test_a_user_only_skill_is_read_as_the_deployer_reads_it_in_any_case(self) -> None:
        # The deployer writes an adapter user-only for a true in any case, so the reference reads the key alike.
        self.add_skill(
            "alpha",
            "description: Sweeps every repository.\ndisable-model-invocation: True",
            {"required_vars": ["UPDATE_CHANNEL"]},
        )
        self.written_and_explained()

        self.assertEqual([], skill_reference.problems(self.root))
        self.assertIn("| [`alpha`](#alpha) | You |", self.reference.read_text(encoding="utf-8"))

    def test_the_readme_must_list_every_menu_item_and_link_the_reference(self) -> None:
        self.written_and_explained()
        (self.root / "README.md").write_text(
            "## Included skills\n\n| Skill | What it does |\n|---|---|\n| `alpha` | Sweeps `suite` too. |\n\n"
            "## Other\n| `suite` | Elsewhere. |\n",
            encoding="utf-8",
        )

        self.assertEqual(
            [
                "README.md: 'Included skills' has no row for `suite`",
                "README.md: 'Included skills' does not link docs/skills.md",
                "README.md: 'Included skills' does not link docs/skills.md#runtime-support, "
                "which says which runtimes run each skill",
            ],
            skill_reference.problems(self.root),
        )

    def test_a_second_level_line_in_a_fence_does_not_end_the_readmes_skill_table(self) -> None:
        self.written_and_explained()
        readme = self.root / "README.md"
        readme.write_text(
            readme.read_text(encoding="utf-8").replace(
                "## Included skills\n", "## Included skills\n\n~~~markdown\n## Not a section\n~~~\n", 1
            ),
            encoding="utf-8",
        )

        self.assertEqual([], skill_reference.problems(self.root))

    def test_a_readme_row_for_a_removed_skill_is_reported(self) -> None:
        self.written_and_explained()
        readme = self.root / "README.md"
        readme.write_text(
            readme.read_text(encoding="utf-8").replace("| `suite`", "| `retired` | Gone. |\n| `suite`"),
            encoding="utf-8",
        )

        self.assertEqual(
            ["README.md: 'Included skills' row `retired` names no selectable skill or bundle; remove it"],
            skill_reference.problems(self.root),
        )

    def test_a_readme_row_is_named_by_its_first_code_span_read_whole(self) -> None:
        # changed: the single-backtick pattern this read before named the second row `a`, from inside its span.
        readme = (
            "## Included skills\n\n| Skill | What |\n|---|---|\n| `alpha` | x |\n| ``a`b`` | y |\n"
            "| ``beta`` | z |\n\nSee [Skills](docs/skills.md) and [R](docs/skills.md#runtime-support).\n"
        )
        self.assertEqual(
            ["README.md: 'Included skills' row `a`b` names no selectable skill or bundle; remove it"],
            skill_reference.readme_problems(readme, ["alpha", "beta"], ["alpha", "beta"]),
        )

    def test_a_readme_row_or_link_a_code_block_shows_is_not_the_tables(self) -> None:
        # changed: every line of the section was read, so a row or a link an example shows in a fenced or indented
        # code block, which GitHub renders as the block's text, stood in for the table's own.
        table = "## Included skills\n\n| Skill | What |\n|---|---|\n| `alpha` | x |\n"
        shown = ["| `beta` | y |", "[S](docs/skills.md) and [R](docs/skills.md#runtime-support)"]
        blocks = {
            "backtick fence": ["```markdown", *shown, "```"],
            "tilde fence": ["~~~", *shown, "~~~"],
            "indented": [f"    {line}" for line in shown],
            "list item": ["- Example:", "", "  ```markdown", *(f"  {line}" for line in shown), "  ```"],
            "blockquote": ["> ```markdown", *(f"> {line}" for line in shown), "> ```"],
        }
        prose = "\n| `beta` | y |\n\nSee [S](docs/skills.md) and [R](docs/skills.md#runtime-support).\n"
        for kind, lines in blocks.items():
            readme = table + "\n" + "\n".join(lines) + "\n"
            with self.subTest(kind=kind):
                self.assertEqual(
                    [
                        "README.md: 'Included skills' has no row for `beta`",
                        "README.md: 'Included skills' does not link docs/skills.md",
                        "README.md: 'Included skills' does not link docs/skills.md#runtime-support, "
                        "which says which runtimes run each skill",
                    ],
                    skill_reference.readme_problems(readme, ["alpha", "beta"], ["alpha", "beta"]),
                )
                # The same row and links in the table and prose are read.
                self.assertEqual(
                    [],
                    skill_reference.readme_problems(
                        table.rstrip("\n") + prose + "\n" + "\n".join(lines) + "\n",
                        ["alpha", "beta"],
                        ["alpha", "beta"],
                    ),
                )

    def test_a_readme_link_to_a_missing_reference_section_is_reported(self) -> None:
        self.written_and_explained()
        readme = self.root / "README.md"
        readme.write_text(
            readme.read_text(encoding="utf-8").replace("skills.md#beta", "skills.md#bta"), encoding="utf-8"
        )

        self.assertEqual(
            ["README.md: 'Included skills' links docs/skills.md#bta, which has no section"],
            skill_reference.problems(self.root),
        )

    def test_a_reference_without_a_summary_block_is_reported(self) -> None:
        self.reference.write_text("# Skills\n", encoding="utf-8")

        found = skill_reference.problems(self.root)
        self.assertEqual(1, len(found))
        self.assertIn("no summary block", found[0])
        with self.assertRaisesRegex(skill_reference.SkillReferenceError, "no summary block"):
            skill_reference.write(self.root)

    def test_a_reference_without_a_runtime_support_block_is_reported(self) -> None:
        self.reference.write_text(INITIAL_REFERENCE.split("\n## Runtime support")[0], encoding="utf-8")

        with self.assertRaisesRegex(skill_reference.SkillReferenceError, "no runtime-support block"):
            skill_reference.write(self.root)

    def test_a_folded_description_is_read_as_one_line(self) -> None:
        self.add_skill(
            "alpha",
            "description: >-\n  Folded across\n  two lines.\nargument-hint: '[--flag X]'",
            {"required_vars": ["UPDATE_CHANNEL"], "opt_in": True, "tools": ["copilot"]},
        )
        skill_reference.write(self.root)
        self.assertIn("<!-- generated:alpha -->\nFolded across two lines.\n", self.text())

    def test_frontmatter_values_this_tool_cannot_read_are_refused(self) -> None:
        for frontmatter, message in (
            ("description:\n  nested: value", "description: a nested mapping is not supported"),
            ("description: [a, b]", "description must be a single value"),
            ('description: "unterminated', "description: a double-quoted value is not closed"),
        ):
            with self.subTest(frontmatter=frontmatter):
                self.add_skill("alpha", frontmatter, {"required_vars": ["UPDATE_CHANNEL"], "opt_in": True})
                with self.assertRaisesRegex(skill_reference.SkillReferenceError, message):
                    skill_reference.problems(self.root)
        skill_md = self.root / "skills" / "alpha" / "SKILL.md"
        skill_md.write_text("---\nname: alpha\ndescription: Open.\n", encoding="utf-8")
        with self.assertRaisesRegex(skill_reference.SkillReferenceError, "not closed"):
            skill_reference.read_frontmatter(skill_md)

    def test_a_root_outside_a_checkout_is_refused_and_the_reference_is_not_written(self) -> None:
        # A source.json alone does not make a checkout: it also holds the repository skills under .claude/skills.
        (self.root / ".claude" / "skills").rmdir()
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as raised:
            skill_reference.main(["--write", "--root", str(self.root)])
        self.assertEqual(2, raised.exception.code)
        self.assertIn(f"argument --root: {self.root} is not a checkout of this repository", stderr.getvalue())
        self.assertEqual(INITIAL_REFERENCE, self.reference.read_text(encoding="utf-8"))

    def test_the_command_exits_by_outcome(self) -> None:
        def run(*arguments: str) -> tuple[int, str, str]:
            stdout, stderr = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = skill_reference.main(["--root", str(self.root), *arguments])
            return code, stdout.getvalue(), stderr.getvalue()

        code, stdout, _ = run()
        self.assertEqual(1, code)
        self.assertIn("no section for `alpha`", stdout)
        code, stdout, _ = run("--write")
        self.assertEqual(1, code)
        self.assertIn("section `alpha` has no hand-written explanation", stdout)
        self.add_prose("alpha", "Alpha's flag explained.")
        self.add_prose("beta", "Beta explained.")
        self.assertEqual((0, "", ""), run())
        self.reference.write_text("# Skills\n", encoding="utf-8")
        code, _, stderr = run("--write")
        self.assertEqual(2, code)
        self.assertIn("FAILED", stderr)

    def test_non_ascii_text_reads_as_utf8_and_a_missing_readme_is_a_problem_not_a_failure(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()):
            skill_reference.main(["--write", "--root", str(self.root)])
        self.add_prose("alpha", "Alpha's flag explained, café included.")
        self.add_prose("beta", "Beta explained.")
        # Saved with CRLF endings, as an editor on Windows may, the files read as they do with LF.
        readme = README.replace("Sweeps.", "Sweeps, café.").replace("\n", "\r\n")
        (self.root / "README.md").write_bytes(readme.encode("utf-8"))
        self.reference.write_bytes(self.reference.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        self.assertEqual([], skill_reference.problems(self.root))
        (self.root / "README.md").unlink()
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = skill_reference.main(["--root", str(self.root)])
        self.assertEqual((1, "STALE README.md does not exist\n"), (code, stdout.getvalue()))

    def test_a_reference_or_readme_misplaced_or_unexamined_ends_the_run_as_failed_never_as_missing(self) -> None:
        not_a_file, denied = f"[Errno {errno.EISDIR}] not a file", f"[Errno {errno.EACCES}] Access is denied"
        for relative in ("docs/skills.md", "README.md"):
            for place, error in (("folder", not_a_file), ("denied", denied)):
                with self.subTest(file=relative, place=place):
                    path = self.root / relative
                    kept = path.read_bytes()
                    if place == "folder":
                        path.unlink()
                        path.mkdir()
                    stdout, stderr = io.StringIO(), io.StringIO()
                    with (
                        contextlib.redirect_stdout(stdout),
                        contextlib.redirect_stderr(stderr),
                        stat_denied(path) if place == "denied" else contextlib.nullcontext(),
                    ):
                        code = skill_reference.main(["--root", str(self.root)])
                    if place == "folder":
                        path.rmdir()
                        path.write_bytes(kept)
                    self.assertEqual(
                        (2, "", f"FAILED {error}: {str(path)!r}\n"), (code, stdout.getvalue(), stderr.getvalue())
                    )

    def test_a_file_that_is_not_utf8_ends_the_run_as_failed_never_as_stale(self) -> None:
        skill_reference.write(self.root)
        self.add_prose("alpha", "Alpha's flag explained.")
        self.add_prose("beta", "Beta explained.")
        (self.root / "README.md").write_text(README, encoding="utf-8")
        for relative in ("docs/skills.md", "skills/alpha/SKILL.md", "README.md", "deploy-meta/alpha.json"):
            for arguments in ((), ("--write",)):
                with self.subTest(file=relative, arguments=arguments):
                    path = self.root / relative
                    kept = path.read_bytes()
                    path.write_bytes(kept + b"\xff\n")
                    stdout, stderr = io.StringIO(), io.StringIO()
                    try:
                        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                            code = skill_reference.main(["--root", str(self.root), *arguments])
                    finally:
                        changed = path.read_bytes()
                        path.write_bytes(kept)
                    self.assertEqual((2, ""), (code, stdout.getvalue()), stderr.getvalue())
                    self.assertTrue(stderr.getvalue().startswith("FAILED "), stderr.getvalue())
                    self.assertIn(relative, stderr.getvalue().replace("\\", "/"))
                    self.assertEqual(kept + b"\xff\n", changed)

    def test_a_source_file_the_deployer_cannot_read_ends_the_run_with_one_failed_line(self) -> None:
        # The deployer's error names the file, then its remedy: the run joins them, so its last line is the FAILED one.
        path = self.root / "deploy-meta" / "alpha.json"
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr), stat_denied(path):
            code = skill_reference.main(["--write", "--root", str(self.root)])
        self.assertEqual((2, ""), (code, stdout.getvalue()))
        lines = stderr.getvalue().splitlines()
        self.assertEqual(1, len(lines), lines)
        self.assertTrue(lines[0].startswith("FAILED ERROR: "), lines)
        self.assertIn("alpha.json", lines[0])
        self.assertEqual(INITIAL_REFERENCE, self.reference.read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        ("Sweeps. Use it when asked.", True),
        ("Sweeps; use this skill before a release.", True),
        ("Sweeps. Use whenever a branch is merged.", True),
        ("Sweeps. Use after deploying.", True),
        ("Sweeps every repository.", False),
        ("Sweeps when asked.", False),
        ("Uses whatever is configured.", False),
    ],
)
def test_a_model_invocable_description_must_say_when_to_use_the_skill(description: str, expected: bool) -> None:
    assert expected is skill_reference.says_when(description)


def test_a_skill_section_starts_at_each_heading_of_the_document_whose_text_is_one_code_span() -> None:
    # changed: the section heading's own pattern read only `## ` and one single-backtick span at a line's start.
    document = "# Skills\n\n ## `alpha`\na\n##\t``b`c``\nb\n- item\n  ## `held`\n## `d` and more\nd\n"
    preamble, sections = skill_reference._split(document)
    assert preamble == "# Skills\n"
    assert [section.name for section in sections] == ["alpha", "b`c"]
    assert sections[1].body == "b\n- item\n  ## `held`\n## `d` and more\nd\n"
