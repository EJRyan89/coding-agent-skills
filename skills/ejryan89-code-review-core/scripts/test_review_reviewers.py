from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, override

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import link_destinations
import link_targets
import markdown_sections
import prose_paths
import review_analyzers
import review_reviewers
import text_lines
from git_client import GitResult
from review_reviewers import (
    Inspection,
    ResolvedReviewer,
    entrypoint_manifest,
    frontmatter_value,
    inspect_configured_skill,
    inspect_skill,
    manifest_location,
    repository_files,
    resolve_reviewer,
)
from review_runtime import RuntimeContractError
from test_pattern_shapes import assert_known_shapes, short_texts
from test_steps_in_proportion import assert_steps_alike, derived_bound
from test_text_reading import LINE_HELPERS, assert_reads_per_character

SCRIPT_DIRECTORY = Path(__file__).resolve().parent

FILES = {".claude/agents/review.md", ".claude/agents/db-review.md", "docs/rules.md", "src/A.cs"}
COMMIT = "a" * 40
CHECKOUT = Path("C:/fixture/checkout")
SKILL = ".claude/skills/review/SKILL.md"
UNCLEAR_END = (
    "a quoted or escaped parenthesis changes where the pattern of Bash ends; take it, or the quote, out of the pattern"
)


def inspect(text: str, skill: str = ".claude/agents/review.md") -> Inspection:
    return inspect_skill(skill, text, "a" * 40, FILES)


class FakeGit:
    """Answers the git commands the reviewer resolution runs, from an in-memory tree at COMMIT.

    A bytes value is a file that is not UTF-8: it is decoded with surrogateescape, as ejryan89-skill-core's git runner
    decodes what git prints, so each undecodable byte survives as a lone surrogate.
    """

    def __init__(self, files: Mapping[str, str | bytes], modes: dict[str, str] | None = None) -> None:
        self.files = files
        self.modes = modes or {}
        self.calls: list[list[str]] = []

    def content(self, path: str) -> bytes:
        value = self.files[path]
        return value if isinstance(value, bytes) else value.encode("utf-8")

    def blob(self, path: str) -> str:
        """The path's git blob id, which the reader holds its bytes to."""
        content = self.content(path)
        return hashlib.sha1(b"blob %d\0" % len(content) + content, usedforsecurity=False).hexdigest()

    def __call__(self, arguments: Sequence[str], timeout: float) -> GitResult:
        arguments = list(arguments)
        self.calls.append(arguments)
        if arguments[:3] != ["git", "-C", str(CHECKOUT)]:
            return GitResult(128, "", f"fatal: unexpected {arguments}")
        command = arguments[3:]
        if command == ["ls-tree", "-r", "--name-only", "-z", COMMIT]:
            return GitResult(0, "".join(f"{path}\0" for path in sorted(self.files)), "")
        if command[:4] == ["ls-tree", "-z", COMMIT, "--"] and len(command) == 5:
            path = command[4]
            if path not in self.files:
                return GitResult(0, "", "")
            return GitResult(0, f"{self.modes.get(path, '100644')} blob {self.blob(path)}\t{path}\0", "")
        blobs = {self.blob(path): path for path in self.files}
        if command[:2] == ["cat-file", "blob"] and len(command) == 3 and command[2] in blobs:
            return GitResult(0, self.content(blobs[command[2]]).decode("utf-8", "surrogateescape"), "")
        return GitResult(128, "", f"fatal: unexpected {command}")


class InspectionTests(unittest.TestCase):
    def test_tool_lists_in_every_frontmatter_form(self) -> None:
        for frontmatter, expected in (
            ("tools: Read, Grep, Glob", ["Read", "Grep", "Glob"]),
            ('allowed-tools: ["Bash", "Read"]', ["Bash", "Read"]),
            ("tools:\n  - Read\n  - 'Agent'", ["Read", "Agent"]),
            # A pattern ends at the parenthesis that closes its own, as audit-skill and validation read a grant.
            ("allowed-tools: Read, Bash(echo $(date) *)", ["Read", "Bash(echo $(date) *)"]),
            ("tools: Read, mcp__github__*", ["Read", "mcp__github__*"]),
        ):
            with self.subTest(frontmatter=frontmatter):
                self.assertEqual(expected, inspect(f"---\nname: x\n{frontmatter}\n---\nReview it.\n").tools)
        self.assertIsNone(inspect("---\nname: x\n---\nReview it.\n").tools, "no list inherits every tool")
        self.assertIsNone(inspect("No frontmatter at all.\n").tools)

    def test_a_null_tool_list_is_no_list_so_every_tool_is_inherited(self) -> None:
        for line in ("tools: null", "tools: ~", "tools: Null # all", "tools:\n  NULL", "allowed-tools: null"):
            with self.subTest(line=line):
                found = inspect(f"---\nname: x\n{line}\n---\nStart a subagent per area.\n")
                self.assertEqual((None, "yes"), (found.tools, found.delegates))
        # Quoted, it is text: one tool of that name, which grants neither Agent nor Task.
        found = inspect("---\nname: x\ntools: 'null'\n---\nStart a subagent per area.\n")
        self.assertEqual((["null"], "no"), (found.tools, found.delegates))

    def test_delegation_needs_both_the_tool_and_the_instruction(self) -> None:
        cases = {
            "yes": "---\nname: x\n---\nStart a subagent per area.\n",
            "no": "---\ntools: Read, Grep\n---\nSpawn a subagent per area.\n",  # the tools forbid it
            "unknown": "---\ntools: Read, Agent(general-purpose)\n---\nReview the change.\n",
        }
        for expected, text in cases.items():
            with self.subTest(expected=expected):
                self.assertEqual(expected, inspect(text).delegates)
        # A grant of one MCP server's tools is no grant of every tool, and so none of Agent.
        for tools, expected in (
            ("Read, mcp__github__*", "no"),
            ("['read', 'github/*']", "no"),
            ("[]", "no"),
            ('["*"]', "yes"),
        ):
            with self.subTest(tools=tools):
                text = f"---\ntools: {tools}\n---\nSpawn a subagent per area.\n"
                self.assertEqual(expected, inspect(text).delegates)
        self.assertEqual("no", inspect("---\nname: x\n---\nReview the change carefully.\n").delegates)
        self.assertEqual([], inspect(cases["no"]).evidence, "evidence is moot when the tools forbid delegation")

    def test_named_agents_count_as_delegation_and_as_references(self) -> None:
        result = inspect("---\nname: x\n---\nAsk db-review about SQL changes.\nSee `docs/rules.md`.\n")
        self.assertEqual("yes", result.delegates)
        self.assertEqual([(4, "Ask db-review about SQL changes.")], result.evidence, "line numbers count the file")
        self.assertEqual([".claude/agents/db-review.md", "docs/rules.md"], result.references)
        self.assertNotIn(".claude/agents/review.md", result.references, "the skill never references itself")

    def test_a_plain_agent_name_in_a_code_span_of_any_run_is_one_reference(self) -> None:
        # changed: the code span pattern this read before read two empty spans from ``review``, so the name
        # in it was prose and the line named no agent.
        for line in ("Hand it to `review` now.", "Hand it to ``review`` now."):
            with self.subTest(line=line):
                result = inspect(f"---\nname: x\n---\n{line}\n", ".claude/skills/x/SKILL.md")
                self.assertEqual(("yes", [(4, line)]), (result.delegates, result.evidence))
                self.assertEqual([".claude/agents/review.md"], result.references)
        result = inspect("---\nname: x\n---\nSee ``x`` review ``y``.\n", ".claude/skills/x/SKILL.md")
        self.assertEqual(("no", []), (result.delegates, result.evidence))

    def test_a_fenced_or_indented_examples_backticks_name_no_agent_and_no_path(self) -> None:
        # CommonMark reads a code block's backticks as text, never a span, so an example's `review` names no agent and
        # its `NOTES` no file; the same words in prose do.
        files = {".claude/agents/review.md", ".claude/skills/x/SKILL.md", "NOTES"}
        front = "---\nname: x\n---\n"
        for body in (
            "```text\nHand it to `review`, then read `NOTES`.\n```\n",
            "Steps:\n\n    Hand it to `review`, then read `NOTES`.\n",
        ):
            with self.subTest(body=body):
                result = inspect_skill(".claude/skills/x/SKILL.md", front + body, COMMIT, files)
                self.assertEqual(("no", [], []), (result.delegates, result.evidence, result.references))
        prose = inspect_skill(
            ".claude/skills/x/SKILL.md", front + "Hand it to `review`, then read `NOTES`.\n", COMMIT, files
        )
        self.assertEqual([".claude/agents/review.md", "NOTES"], prose.references)

    def test_a_code_path_is_a_code_span_read_whole_and_a_bare_path_is_read_outside_one(self) -> None:
        files = {"README.md", "docs/rules.md", "src/A.cs"}
        for line, expected in [
            ("Read `README.md` here.", ["README.md"]),
            # changed: the single-backtick pattern this read before took `README.md` between the closing backtick of
            # ``x`` and the opening one of `y` for a code span.
            ("see ``x``README.md`y` now", []),
            ("Run `python src/A.cs` now, then ``docs/rules.md``.", ["docs/rules.md", "src/A.cs"]),
            # A code path's fragment, from its first `#`, names no file.
            ("Read `docs/rules.md#a#b` here.", ["docs/rules.md"]),
        ]:
            with self.subTest(line=line):
                self.assertEqual(expected, inspect_skill(SKILL, f"{line}\n", COMMIT, files).references)

    def test_a_bare_path_is_read_whole_after_a_percent_or_a_backslash(self) -> None:
        # The bare-path pattern started a path after `%` or `\\`, so it named a file the prose never named.
        files = {"20x/guide.md", "docs%20x/guide.md", "b/c.md", "a\\b/c.md", "docs/review-guide.md"}
        for line, expected in [
            ("Read docs%20x/guide.md now.", ["docs%20x/guide.md"]),
            ("Read a\\b/c.md now.", ["a\\b/c.md"]),
            # `@path` is Claude Code's file mention: the path after the `@` is the one named.
            ("Follow @docs/review-guide.md for every change.", ["docs/review-guide.md"]),
        ]:
            with self.subTest(line=line):
                self.assertEqual(expected, inspect_skill(SKILL, f"{line}\n", COMMIT, files).references)

    def test_references_come_from_code_spans_links_and_bare_paths_that_exist(self) -> None:
        result = inspect("Read [the rules](../../docs/rules.md#style), then src/A.cs and `missing/file.md`.\n")
        self.assertEqual(["docs/rules.md", "src/A.cs"], result.references)

    def test_a_link_resolves_from_the_skills_folder_and_a_slash_from_the_root(self) -> None:
        # A link's destination was read from the repository root, so the sibling reference file of the usual skill
        # layout was never given to the entrypoint reviewer, and a root path written as a link was given instead.
        files = {SKILL, ".claude/skills/review/references/rules.md", "references/rules.md", "docs/rules.md", "x.md"}
        text = "Apply [the rules](references/rules.md) and [the style](docs/rules.md).\nSee [x](/x.md).\n"
        inspection = inspect_skill(SKILL, text, COMMIT, files)
        self.assertEqual([".claude/skills/review/references/rules.md", "x.md"], inspection.references)
        self.assertEqual(inspection.references, entrypoint_manifest("solo", inspection)["resources"])
        self.assertEqual(
            ["docs/rules.md"],
            inspect_skill(SKILL, "Apply `docs/rules.md` and docs/rules.md.\n", COMMIT, files).references,
            "a path in a code span or bare in prose is read from the repository root",
        )
        self.assertEqual(
            [],
            inspect_skill(SKILL, "[out](../../../../outside.md) [root](../../../)\n", COMMIT, files).references,
            "a link out of the repository, or to its root, names no file",
        )

    def test_a_link_is_read_only_through_its_destination_never_its_text(self) -> None:
        # A path the link's text repeats was read again as a bare path from the root, giving the reviewer the root
        # `docs/rules.md` and `references/rules.md` beside the files the destinations lead to.
        files = {SKILL, ".claude/skills/review/references/rules.md", "references/rules.md", "docs/rules.md"}
        text = (
            "Apply [references/rules.md](references/rules.md) and [docs/rules.md](docs/rules.md).\n"
            "See [`docs/rules.md`](references/rules.md 'docs/rules.md').\n"
            "[docs/rules.md]: references/rules.md\n"
        )
        self.assertEqual(
            [".claude/skills/review/references/rules.md"], inspect_skill(SKILL, text, COMMIT, files).references
        )
        # A link that does not close hides nothing: a path after its destination is still read, from the root.
        for broken in (
            '[a](references/rules.md "never closed docs/rules.md',
            '[a](references/rules.md "t" docs/rules.md',
        ):
            with self.subTest(broken=broken):
                self.assertEqual(
                    [".claude/skills/review/references/rules.md", "docs/rules.md"],
                    inspect_skill(SKILL, broken + "\n", COMMIT, files).references,
                )
        # Below frontmatter, the link's text is still passed over on the line the body holds it.
        self.assertEqual(
            [".claude/skills/review/references/rules.md"],
            inspect_skill(
                SKILL, "---\nname: review\ntools: Read\n---\n[docs/rules.md](references/rules.md)\n", COMMIT, files
            ).references,
        )
        # The stated limit: a reference link's text has no span, so its path is still read as prose from the root.
        for reference in ("See [docs/rules.md][r].", "See [docs/rules.md][].", "See [docs/rules.md]."):
            with self.subTest(reference=reference):
                self.assertEqual(["docs/rules.md"], inspect_skill(SKILL, reference + "\n", COMMIT, files).references)

    def test_an_entrypoint_carries_what_the_skill_names_and_needs_no_delegation(self) -> None:
        result = inspect("---\ntools: Read\n---\nApply `docs/rules.md`.\n")
        manifest = entrypoint_manifest("solo", result)
        self.assertEqual(".claude/agents/review.md", manifest["entrypoint"])
        self.assertEqual(["docs/rules.md"], manifest["resources"])
        self.assertNotIn("agent-delegation", manifest["required_capabilities"])

    def test_frontmatter_edge_forms(self) -> None:
        for text, expected in (
            ("---\ntools: []\n---\nBody.\n", []),
            ("---\r\ntools: Read\r\n---\r\nBody.\r\n", ["Read"]),
            ("---\nallowed-tools: Bash\ntools: Read\n---\nBody.\n", ["Read"]),
            ("---\ntools:\n  - Read\nmetadata:\n  - Agent\n---\nBody.\n", ["Read"]),
            ("\n---\ntools: Read\n---\n", None),
        ):
            with self.subTest(text=text):
                self.assertEqual(expected, inspect(text).tools)

    def test_malformed_frontmatter_fails_with_the_readers_message(self) -> None:
        # A grant the shared reader cannot read fails the review: guessing it once made a skill look unable to delegate.
        prefix = "The review skill .claude/agents/review.md has frontmatter that cannot be read: "
        for text, message in (
            ("---\ntools:\n  read: true\n---\nSpawn reviewers.\n", "tools: a nested mapping is not supported"),
            ("---\ntools: Read\ntools: Agent\n---\nReview it.\n", "tools appears more than once"),
            (
                "---\nname: x\njust prose\ntools: Read\n---\nSpawn reviewers.\n",
                "frontmatter line 2 is not a 'key: value' line",
            ),
            ("---\ntools: Read\nSpawn reviewers.\n", "frontmatter is not closed"),
            ("---\ntools: *\n---\nReview it.\n", "tools: an alias is not supported"),
            # The pattern's text would hold the Agent grant written after it.
            (
                "---\ntools: Read, Bash(a (b), Agent\n---\nReview it.\n",
                "leaves the pattern of Bash open; close its parenthesis",
            ),
            ('---\ntools: Read, Bash(grep "(" *), Agent\n---\nReview it.\n', UNCLEAR_END),
            ('---\ntools: Bash(grep "(" *), Agent, Bash(grep ")" *)\n---\nReview it.\n', UNCLEAR_END),
        ):
            with self.subTest(text=text), self.assertRaises(RuntimeContractError) as raised:
                inspect(text)
            self.assertEqual(prefix + message, str(raised.exception))

    def test_frontmatter_rows_the_shared_reader_reads(self) -> None:
        for text, tools, delegates in (
            ("---\nTools: Read\n---\nSpawn reviewers.\n", None, "yes"),  # `Tools` is not `tools`: all are inherited
            ("---\ntools: Read # note\n---\nSpawn reviewers.\n", ["Read"], "no"),
            ('---\ntools: ["Bash(a,b)", Read]\n---\nSpawn reviewers.\n', ["Bash(a,b)", "Read"], "no"),
            (" ---\ntools: Read\n---\nSpawn reviewers.\n", None, "yes"),  # not a delimiter, so no frontmatter
            ("---\nallowed-tools: Read Agent\n---\nSpawn reviewers.\n", ["Read", "Agent"], "yes"),
            ("---\nallowed-tools: Read, Bash(git log:*)\n---\nSpawn reviewers.\n", ["Read", "Bash(git log:*)"], "no"),
            ("---\ntools: Bash(a,b) Read\n---\nSpawn reviewers.\n", ["Bash(a,b)", "Read"], "no"),
        ):
            with self.subTest(text=text):
                result = inspect(text)
                self.assertEqual((tools, delegates), (result.tools, result.delegates))

    def test_every_delegation_branch_and_its_reason(self) -> None:
        for text, delegates, reason in (
            (
                "---\ntools: Read, Task\n---\nSpawn reviewers.\n",
                "yes",
                "it may start subagents and its text says it does",
            ),
            ("---\nname: x\n---\nSpawn reviewers.\n", "yes", "it may start subagents and its text says it does"),
            (
                '---\ntools: "*"\n---\nReview it.\n',
                "unknown",
                "its tool list grants Agent or Task, but its text never says it starts one",
            ),
            (
                "---\nallowed-tools: Agent\n---\nReview it.\n",
                "unknown",
                "its tool list grants Agent or Task, but its text never says it starts one",
            ),
            ("---\ntools: Read\n---\nSpawn reviewers.\n", "no", "its tool list grants neither Agent nor Task"),
            ("---\ntools: []\n---\nSpawn reviewers.\n", "no", "its tool list grants neither Agent nor Task"),
            ("---\nname: x\n---\nReview it.\n", "no", "its text never mentions starting subagents"),
        ):
            with self.subTest(text=text):
                result = inspect(text)
                self.assertEqual((delegates, reason), (result.delegates, result.reason))
                self.assertEqual("a" * 40, result.commit)
                self.assertEqual(".claude/agents/review.md", result.skill)

    def test_delegation_phrases(self) -> None:
        for line in (
            "Use a sub-agent.",
            "Two subagents run.",
            "Set subagent_type.",
            "Call the Agent tool.",
            "Use the task tool.",
            "It spawns reviewers.",
            "Spawned workers report.",
            "Keep spawning.",
        ):
            with self.subTest(line=line):
                self.assertEqual([(4, line)], inspect(f"---\nname: x\n---\n{line}\n").evidence)
        for line in ("Act as an agent.", "The spawner runs.", "Be subagentic.", "Track the task."):
            with self.subTest(line=line):
                self.assertEqual([], inspect(f"---\nname: x\n---\n{line}\n").evidence)

    def test_evidence_skips_the_frontmatter_and_is_normalized(self) -> None:
        long = "Spawn " + "x" * 200
        result = inspect(f"---\ndescription: uses subagents\n---\n  Start   a\tsubagent.  \n{long}\n")
        self.assertEqual([(4, "Start a subagent."), (5, long[:160])], result.evidence)
        without = inspect(" ---\ndescription: uses subagents\n---\n")
        self.assertEqual(
            [(2, "description: uses subagents")], without.evidence, "text with no frontmatter is body from line 1"
        )

    def test_named_agents_live_in_agent_directories_and_match_whole_names(self) -> None:
        files = {
            ".claude/agents/db-review.md",
            ".claude/agents/team/sec.md",
            ".claude/agents/notes.txt",
            "docs/style.md",
            SKILL,
        }

        def named(line: str) -> list[str]:
            return inspect_skill(SKILL, f"---\nname: x\n---\n{line}\n", COMMIT, files).references

        self.assertEqual([".claude/agents/db-review.md"], named("Ask db-review."))
        self.assertEqual([".claude/agents/team/sec.md"], named("Ask `sec` about secrets"))
        self.assertEqual([".claude/agents/team/sec.md"], named("Ask the sec agent about secrets"))
        for line in (
            "Ask my-db-review.",
            "Ask db-reviewer.",
            "Ask DB-REVIEW.",
            "Follow style.",
            "Read notes.",
            "Ask sec about secrets",
        ):
            with self.subTest(line=line):
                self.assertEqual([], named(line))
        forbidden = inspect_skill(SKILL, "---\ntools: Read\n---\nAsk db-review.\n", COMMIT, files)
        self.assertEqual(("no", []), (forbidden.delegates, forbidden.evidence))
        self.assertEqual(
            [".claude/agents/db-review.md"], forbidden.references, "a named agent is still a file the skill needs"
        )

    def test_a_common_word_agent_name_in_prose_is_not_delegation(self) -> None:
        files = {".claude/agents/review.md", ".claude/skills/x/SKILL.md"}
        result = inspect_skill(
            ".claude/skills/x/SKILL.md",
            "---\nname: x\n---\nRead the diff, then review it and report findings.\n",
            COMMIT,
            files,
        )
        self.assertEqual(
            ("no", "its text never mentions starting subagents", [], []),
            (result.delegates, result.reason, result.evidence, result.references),
        )
        self.assertEqual([], entrypoint_manifest("solo", result)["resources"], "no agent file is materialized")

    def test_a_common_word_agent_name_in_an_agent_context_is_delegation(self) -> None:
        files = {".claude/agents/review.md", ".claude/agents/SecReview.md", ".claude/skills/x/SKILL.md"}

        def inspected(line: str) -> Inspection:
            return inspect_skill(".claude/skills/x/SKILL.md", f"---\nname: x\n---\n{line}\n", COMMIT, files)

        result = inspected("Start the review agent.")
        self.assertEqual(
            ("yes", [(4, "Start the review agent.")], [".claude/agents/review.md"]),
            (result.delegates, result.evidence, result.references),
        )
        for line in (
            "Ask `review` about it.",
            "Hand it to the review subagent.",
            "Pass it to the review Agent.",
            "Delegate the diff to review.",
            "Run the agent named review.",
            "Spawn review for each area.",
        ):
            with self.subTest(line=line):
                self.assertEqual(
                    ("yes", [".claude/agents/review.md"]), (inspected(line).delegates, inspected(line).references)
                )
        for line in (
            "Start with the diff, then review it.",
            "Review the change.",
            "Run the tests and review them.",
            "Read `docs/review-notes.md`, then review it.",
            "Agents aside, review it.",
            "Ask Review about it.",
        ):
            with self.subTest(line=line):
                self.assertEqual(
                    ("no", [], []), (inspected(line).delegates, inspected(line).evidence, inspected(line).references)
                )
        self.assertEqual(
            [".claude/agents/SecReview.md"],
            inspected("Ask SecReview about secrets.").references,
            "a name that is not a plain word keeps the whole-word match",
        )

    def test_an_agent_named_in_both_agent_directories_references_both_files_in_every_process(self) -> None:
        # Agents were keyed by name, so one of the two files was dropped, and which one followed the set's
        # iteration order, which changes with PYTHONHASHSEED: the materialized reviewer differed run to run.
        files = [".github/agents/db-review.md", ".claude/agents/db-review.md", SKILL]
        script = (
            "import sys\n"
            f"sys.path.insert(0, {str(SCRIPT_DIRECTORY)!r})\n"
            "from review_reviewers import inspect_skill\n"
            f"print(inspect_skill({SKILL!r}, 'Ask db-review about SQL.\\n', {COMMIT!r}, set({files!r})).references)\n"
        )
        seen = set()
        for seed in ("0", "1", "2", "3", "4", "5", "6", "7"):
            result = subprocess.run(
                [sys.executable, "-B", "-c", script],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env={**os.environ, "PYTHONHASHSEED": seed},
                check=True,
            )
            seen.add(result.stdout.strip())
        self.assertEqual({"['.claude/agents/db-review.md', '.github/agents/db-review.md']"}, seen)

    def test_reference_paths_are_normalized_and_must_be_repository_files(self) -> None:
        # A link's leading `./` is the skill's folder, as GitHub reads it, and a code span's the repository root.
        result = inspect("[a](./docs/rules.md#x) `./src/A.cs` /src/A.cs rules.md `.claude/agents/review.md`\n")
        self.assertEqual(["src/A.cs"], result.references)
        nearby = inspect_skill(
            ".claude/agents/review.md", "[a](./x/rules.md#x)\n", COMMIT, FILES | {".claude/agents/x/rules.md"}
        )
        self.assertEqual([".claude/agents/x/rules.md"], nearby.references)
        self.assertEqual(
            [],
            inspect("Read /src/A.cs and rules.md.\n").references,
            "an absolute path or a bare file name is not a repository path",
        )

    def test_a_link_references_the_file_commonmark_reads_its_destination_as(self) -> None:
        # The pattern before link_destinations kept `%20` and a backslash escape, refused `<…>`, and read no definition.
        backslash = Path("docs\\rules.md").as_posix()
        files = {
            "docs/my rules.md",
            "docs/a(1).md",
            "docs/the defs.md",
            "docs/foot note.md",
            "docs/b-c.md",
            "docs/in code.md",
            "docs/rules.md",
            "docs/my doc.md",
            "docs/b(2).md",
            backslash,
        }
        text = (
            "[a](docs/my%20rules.md)\n"
            "[b](docs/a\\(1\\).md)\n"
            "[c]: <docs/the defs.md>\n"
            "[^1]: <docs/foot note.md>\n"
            "[Note]: see [d](docs/b%2Dc.md)\n"
            "`[e](<docs/in code.md>)`\n"
            "[f](docs\\rules.md)\n"
            "[g](<docs/my doc.md>) and [h](docs/b(2).md)\n"
        )
        # A skill at the root, so each destination resolves from the root.
        result = inspect_skill("review.md", text, COMMIT, files)
        # A backslash is read as the platform reads one in a path: a separator on Windows, part of the name elsewhere.
        expected = {"docs/my rules.md", "docs/a(1).md", "docs/the defs.md", "docs/b-c.md", backslash}
        expected |= {"docs/my doc.md", "docs/b(2).md"}
        self.assertEqual(sorted(expected), result.references)

    def test_frontmatter_value(self) -> None:
        text = (
            "---\nname: x\nModel: 'sonnet'\nmodel: opus # strong\neffort: \"high\"\nempty:\nquoted: ''\nnone: null\n"
            "text: 'null'\n---\n"
            "model: haiku\n"
        )
        self.assertEqual("opus", frontmatter_value("db.md", text, "model"), "`Model` is another key; # is a comment")
        self.assertEqual("high", frontmatter_value("db.md", text, "effort"))
        self.assertIsNone(frontmatter_value("db.md", text, "EFFORT"), "keys are matched exactly")
        self.assertIsNone(frontmatter_value("db.md", text, "empty"))
        self.assertIsNone(frontmatter_value("db.md", text, "quoted"))
        self.assertIsNone(frontmatter_value("db.md", text, "missing"))
        self.assertIsNone(frontmatter_value("db.md", text, "none"), "YAML's null is no value")
        self.assertEqual("null", frontmatter_value("db.md", text, "text"))
        self.assertIsNone(frontmatter_value("db.md", "---\nname: x\n---\nmodel: haiku\n", "model"), "body is not read")
        self.assertIsNone(frontmatter_value("db.md", "model: haiku\n", "model"))
        self.assertIsNone(frontmatter_value("db.md", "", "model"))
        for text, message in (
            ("---\nmodel: haiku\n", "frontmatter is not closed"),
            ("---\nmodel: [haiku]\n---\n", "model must be a single value, not a list"),
        ):
            with self.subTest(text=text), self.assertRaises(RuntimeContractError) as raised:
                frontmatter_value("Specialist profile db.md", text, "model")
            self.assertEqual(
                f"Specialist profile db.md has frontmatter that cannot be read: {message}", str(raised.exception)
            )

    def test_entrypoint_manifest_shape_and_validation(self) -> None:
        inspection = inspect("---\ntools: Read\n---\nApply `docs/rules.md` and `src/A.cs`.\n")
        self.assertEqual(
            {
                "schema_version": 1,
                "id": "solo",
                "protocol_version": 1,
                "supports": ["initial", "re-review"],
                "required_capabilities": ["read-diff", "write-result"],
                "entrypoint": ".claude/agents/review.md",
                "resources": ["docs/rules.md", "src/A.cs"],
                "agent_profiles": [],
            },
            entrypoint_manifest("solo", inspection),
        )
        with self.assertRaises(RuntimeContractError) as raised:
            entrypoint_manifest("Not A Slug", inspection)
        self.assertEqual("Adapter manifest id is invalid", str(raised.exception))


class RepositoryTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        self.config = self.root / "config.json"

    @override
    def tearDown(self) -> None:
        self.temporary.cleanup()

    def raises(self, message: str, call: Callable[..., object], *arguments: object, **keywords: object) -> None:
        with self.assertRaises(RuntimeContractError) as raised:
            call(*arguments, **keywords)
        self.assertEqual(message, str(raised.exception))

    def test_repository_files_lists_the_commit_tree(self) -> None:
        git = FakeGit({"a b/c.md": "", "src/A.cs": ""})
        self.assertEqual({"a b/c.md", "src/A.cs"}, repository_files(CHECKOUT, COMMIT, git))
        self.assertEqual([["git", "-C", str(CHECKOUT), "ls-tree", "-r", "--name-only", "-z", COMMIT]], git.calls)
        self.assertEqual(set(), repository_files(CHECKOUT, COMMIT, FakeGit({})))
        self.raises(
            "fatal: not a tree object",
            repository_files,
            CHECKOUT,
            COMMIT,
            lambda arguments, timeout: GitResult(128, "", "fatal: not a tree object\n"),
        )
        # A failure git explains on several lines is named on one; one it does not explain, by the command and code.
        self.raises(
            "fatal: one fatal: two",
            repository_files,
            CHECKOUT,
            COMMIT,
            lambda arguments, timeout: GitResult(128, "", "fatal: one\nfatal: two\n"),
        )
        self.raises(
            "git ls-tree failed with exit code 1",
            repository_files,
            CHECKOUT,
            COMMIT,
            lambda arguments, timeout: GitResult(1, "", ""),
        )

    def test_a_path_that_is_not_utf8_is_left_out_of_the_listing(self) -> None:
        # No configuration, manifest, or skill text can name such a path, so it can never be a reviewer file.
        self.assertEqual({"ok.md"}, repository_files(CHECKOUT, COMMIT, FakeGit({"caf\udce9.md": "", "ok.md": ""})))
        checkout = self.root / "checkout"
        checkout.mkdir()

        def git(*arguments: str, data: bytes | None = None) -> bytes:
            result = subprocess.run(
                ["git", "-C", str(checkout), *arguments], input=data, capture_output=True, check=False
            )
            self.assertEqual(0, result.returncode, result.stderr)
            return result.stdout.strip()

        git("init", "-q")
        blob = git("hash-object", "-w", "--stdin", data=b"Rules\n")
        tree = git(
            "mktree", "-z", data=b"100644 blob " + blob + b"\tcaf\xe9.md\x00100644 blob " + blob + b"\tok.md\x00"
        )
        commit = git(
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "commit-tree",
            tree.decode("ascii"),
            "-m",
            "names",
        ).decode("ascii")
        self.assertEqual({"ok.md"}, repository_files(checkout, commit))

    def test_inspect_configured_skill(self) -> None:
        files = {SKILL: "﻿---\ntools: Read\n---\nApply `docs/rules.md`.\n", "docs/rules.md": "Rules\n"}
        inspection = inspect_configured_skill(CHECKOUT, COMMIT, SKILL, FakeGit(files))
        self.assertEqual(
            (SKILL, COMMIT, ["Read"], "no", ["docs/rules.md"]),
            (inspection.skill, inspection.commit, inspection.tools, inspection.delegates, inspection.references),
            "a byte-order mark does not hide the frontmatter",
        )
        self.raises(
            f"The configured review skill .claude/skills/other/SKILL.md does not exist at {'a' * 12}",
            inspect_configured_skill,
            CHECKOUT,
            COMMIT,
            ".claude/skills/other/SKILL.md",
            FakeGit(files),
        )
        self.raises(
            f"The review skill {SKILL} is not UTF-8 text",
            inspect_configured_skill,
            CHECKOUT,
            COMMIT,
            SKILL,
            FakeGit({SKILL: b"caf\xe9\n"}),
        )
        # Read as git printed it, so a frontmatter line a lone CR ends reaches the frontmatter reader, which refuses it.
        self.raises(
            f"The review skill {SKILL} has frontmatter that cannot be read: frontmatter line 2 ends with a carriage "
            "return alone, which Codex does not read as a line break; end the line with LF or CRLF",
            inspect_configured_skill,
            CHECKOUT,
            COMMIT,
            SKILL,
            FakeGit({SKILL: "---\ntools: Read\r---\nApply `docs/rules.md`.\n", "docs/rules.md": "Rules\n"}),
        )
        self.raises(
            f"Declared reviewer file is not a regular file: {SKILL}",
            inspect_configured_skill,
            CHECKOUT,
            COMMIT,
            SKILL,
            FakeGit(files, {SKILL: "120000"}),
        )

    def test_manifest_location(self) -> None:
        location = manifest_location({"manifest": True}, self.config, "Octo/Repo")
        if location is None:
            self.fail("a manifest set to true has a default location")
        self.assertEqual(self.config.parent, location.parents[3])
        self.assertEqual(
            ("reviewers", "octo", "repo", "manifest.json"),
            location.parts[-4:],
            "the default sits beside the config under the lowercased repository",
        )
        explicit = self.root / "elsewhere" / "manifest.json"
        self.assertEqual(str(explicit), str(manifest_location({"manifest": str(explicit)}, self.config, "Octo/Repo")))
        for reviewer in ({}, {"manifest": None}, {"manifest": False}):
            with self.subTest(reviewer=reviewer):
                self.assertIsNone(manifest_location(reviewer, self.config, "Octo/Repo"))

    def manifest(self, entrypoint: str = SKILL) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "id": "repo-review",
            "protocol_version": 1,
            "supports": ["initial"],
            "required_capabilities": ["read-diff", "write-result"],
            "entrypoint": entrypoint,
            "resources": [],
            "agent_profiles": [],
        }

    def resolve(self, reviewer: dict[str, Any], git: FakeGit) -> ResolvedReviewer:
        return resolve_reviewer(
            reviewer, checkout=CHECKOUT, commit=COMMIT, config_path=self.config, repository="Octo/Repo", runner=git
        )

    def test_a_repository_manifest_is_read_from_the_commit_without_inspecting_a_skill(self) -> None:
        git = FakeGit({".review/manifest.json": json.dumps(self.manifest())})
        resolved = self.resolve({"id": "r", "manifest_path": ".review/manifest.json", "skill": "missing/SKILL.md"}, git)
        self.assertEqual(
            (self.manifest(), "repository-manifest", ".review/manifest.json", None, None),
            (resolved.manifest, resolved.source, resolved.location, resolved.local_root, resolved.inspection),
        )
        self.assertNotIn(["git", "-C", str(CHECKOUT), "ls-tree", "-r", "--name-only", "-z", COMMIT], git.calls)

    def test_a_local_manifest_runs_even_a_delegating_skill(self) -> None:
        git = FakeGit({SKILL: "---\nname: x\n---\nStart a subagent per area.\n"})
        default = self.root / "reviewers" / "octo" / "repo" / "manifest.json"
        explicit = self.root / "elsewhere" / "manifest.json"
        for path in (default, explicit):
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(self.manifest()), encoding="utf-8")
        for setting, path in ((True, default), (str(explicit), explicit)):
            with self.subTest(setting=setting):
                resolved = self.resolve({"id": "r", "skill": SKILL, "manifest": setting}, git)
                self.assertEqual(
                    (self.manifest(), "local-manifest", str(path), path.parent),
                    (resolved.manifest, resolved.source, resolved.location, resolved.local_root),
                )
                assert resolved.inspection is not None
                self.assertEqual("yes", resolved.inspection.delegates)

    def test_the_skill_must_exist_even_with_a_local_manifest(self) -> None:
        self.raises(
            f"The configured review skill {SKILL} does not exist at {'a' * 12}",
            self.resolve,
            {"id": "r", "skill": SKILL, "manifest": True},
            FakeGit({}),
        )

    def test_a_skill_that_starts_subagents_needs_a_manifest(self) -> None:
        git = FakeGit({SKILL: "---\nname: x\n---\nReview.\nStart   a subagent per area.\n"})
        self.raises(
            f"The review skill {SKILL} starts its own subagents (line 5: Start a subagent per area.), which fails "
            "when it runs as a reviewer subagent. Give it a specialists manifest (reviewer.manifest); see "
            "inspect-reviewer.",
            self.resolve,
            {"id": "r", "skill": SKILL},
            git,
        )

    def test_a_skill_that_may_not_delegate_runs_as_an_entrypoint(self) -> None:
        for text, delegates in (
            ("---\ntools: Read\n---\nApply `docs/rules.md`.\n", "no"),
            ("---\ntools: Read, Agent\n---\nApply `docs/rules.md`.\n", "unknown"),
        ):
            with self.subTest(delegates=delegates):
                git = FakeGit({SKILL: text, "docs/rules.md": "Rules\n"})
                resolved = self.resolve({"id": "solo", "skill": SKILL, "manifest": False}, git)
                assert resolved.inspection is not None
                self.assertEqual(
                    ("skill", SKILL, None, delegates),
                    (resolved.source, resolved.location, resolved.local_root, resolved.inspection.delegates),
                )
                self.assertEqual(
                    ("solo", SKILL, ["docs/rules.md"]),
                    (resolved.manifest["id"], resolved.manifest["entrypoint"], resolved.manifest["resources"]),
                )


# The characters str.splitlines breaks a line at and text_lines, as YAML 1.2 and CommonMark, does not.
TEXT_SEPARATORS = ("\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029")
# The characters of them YAML forbids in a stream, which the frontmatter reader refuses.
YAML_FORBIDDEN = ("\x0b", "\x0c", "\x1c", "\x1d", "\x1e")


class SeparatorTests(unittest.TestCase):
    def test_a_tool_list_is_read_from_the_frontmatter_lines_yaml_reads(self) -> None:
        for separator in TEXT_SEPARATORS:
            text = f"---\nname: x{separator}tools: Read\n---\nAsk db-review.\n"
            with self.subTest(separator=f"U+{ord(separator):04X}"):
                if separator in YAML_FORBIDDEN:
                    with self.assertRaisesRegex(RuntimeContractError, f"line 1 holds U\\+{ord(separator):04X}"):
                        inspect(text)
                    continue
                result = inspect(text)
                self.assertEqual((None, "yes"), (result.tools, result.delegates))

    def test_evidence_is_placed_on_the_body_line_commonmark_breaks(self) -> None:
        for separator in TEXT_SEPARATORS:
            with self.subTest(separator=f"U+{ord(separator):04X}"):
                result = inspect(f"---\nname: x\n---\nIntro{separator}Ask db-review.\n")
                self.assertEqual([(4, "Intro Ask db-review.")], result.evidence)


# The scaling test reads the same characters as eight lines and as one line eight times as long, each line a run of
# links whose text holds a code path, and counts the steps of each reading. A reader whose steps grow with the text's
# length takes about as many either way, a ratio of 1.000 here; with link_targets' Cover.overlaps put back to a check
# of each path against every link on its line, inspect_skill took 7.765 times the steps on one shape as on the
# other. The bound is the two ratios' geometric midpoint.
SCALING_LINES = 8
SCALING_LINKS = 1000
SCALING_BOUND = derived_bound(1.000, 7.765)
# A reading that masks the code spans of a line again for each link on it takes as many steps either way, since the
# masking runs in C, so the probe reads the long shape too: inspect_skill read 27.7 characters for each character at
# HEAD, and 23,528 with link_targets' spans masked again for each link. The bound is about twice the first.
SCALING_READ_PER_CHARACTER = 56
# The modules whose patterns and text the probe reads a skill's inspection through.
SCALING_PROBED = [review_reviewers, link_targets, link_destinations, markdown_sections, prose_paths, text_lines]


def _assert_scales_with_the_text(read: Callable[[str], object], unit: str) -> None:
    """Fail when `read` takes SCALING_BOUND times the steps on one shape of `unit` as on the other, or reads
    SCALING_READ_PER_CHARACTER times the characters of the long one."""
    short = "\n".join([unit * SCALING_LINKS] * SCALING_LINES) + "\n"
    long = unit * SCALING_LINKS * SCALING_LINES + "\n"
    assert_steps_alike(read, short, long, SCALING_LINKS * SCALING_LINES, SCALING_BOUND)
    assert_reads_per_character(read, long, SCALING_READ_PER_CHARACTER, SCALING_PROBED, LINE_HELPERS)


def test_inspecting_a_skill_takes_work_in_proportion_to_a_line_of_links_with_paths_in_their_text() -> None:
    # Each path was checked against every link on its line, so a line of 8000 links whose text held one took about 8
    # times as long as eight lines of 1000.
    files = {SKILL, "docs/a.md"}
    _assert_scales_with_the_text(
        lambda text: inspect_skill(SKILL, text, COMMIT, files), "[`docs/a.md` docs/a.md](d/b.md) "
    )


def test_no_pattern_reads_a_run_of_a_reviewed_repository_s_text_again() -> None:
    known = {
        "review_reviewers.re.compile in _names_agent": (
            ["UNKNOWN"],
            "an agent file's own name, each character as written, which repeats nothing",
        )
    }
    assert_known_shapes(known, review_reviewers)
    assert_known_shapes({}, review_analyzers)


def test_a_line_that_delegates_is_found_as_the_earlier_pattern_found_it() -> None:
    earlier = re.compile(
        r"\bdelegat(?:e|es|ed|ing|ion)\b|\b(?:start|launch|run|dispatch|invoke)\w*\b.*\bagents?\b", re.IGNORECASE
    )
    for text in short_texts(["run", "ning", "agent", "s", " ", "delegate", "a", "-"], 5):
        found = review_reviewers.DELEGATION_PHRASE.search(text)
        assert (found is None) == (earlier.search(text) is None), text


def test_a_bare_path_is_read_where_the_earlier_pattern_read_it() -> None:
    earlier = re.compile(r"(?<![\w%./\\-])[\w.%-][\w%+@~&./\\-]*/[\w%+@~&./\\-]*\.\w+")
    for text in short_texts("a/.+% \\", 6):
        found = [match.span(1) for match in review_reviewers.BARE_PATH.finditer(text)]
        assert found == [match.span() for match in earlier.finditer(text)], text
