from __future__ import annotations

import contextlib
import io
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import job_tree
import json_reader
import private_folder
import search_boundary
from bounded_process import CUT_NOTE, KILL_WAIT_SECONDS
from git_client import GitClient, GitError
from harness import (
    DEPLOY_COMMAND,
    DeployerTestCase,
    Result,
    forward,
    make_directory_link,
    meeting_a_replace,
    remove_directory_link,
)
from test_job_tree import ended
from test_presence_reads import stat_failing_at

from deployer import discovery, platform_support, tools, verify
from deployer.discovery import Listed, ListingError
from deployer.render import CODEX_METADATA
from deployer.report import ReportLine

EXECUTABLES = {"codex": "C:/tools/codex.cmd", "copilot": "C:/tools/copilot.exe"}
VERSIONS = {"codex": "codex-cli 0.160.0\n", "copilot": "GitHub Copilot CLI 1.0.92.\n"}


def codex_answer(*skills: tuple[str, str, bool], errors: list[dict[str, str]] | None = None) -> str:
    """The app server's answer to skills/list, which names each skill by its SKILL.md file."""
    entries = [
        {"name": name, "description": "d", "path": path, "scope": "user", "enabled": enabled}
        for name, path, enabled in skills
    ]
    return json.dumps(
        {
            "id": discovery.CODEX_LIST_ID,
            "result": {"data": [{"cwd": "C:/work", "skills": entries, "errors": errors or []}]},
        }
    )


def catalog_answer(*skills: tuple[str, str]) -> str:
    """`codex debug prompt-input`: the messages Codex would send, whose skills message names each skill offered to
    the model by a short path under a numbered root."""
    roots = sorted({str(Path(path).parent.parent) for _, path in skills})
    alias = {root: f"r{index}" for index, root in enumerate(roots)}
    text = "## Skills\n### Skill roots\n" + "".join(f"- `{alias[root]}` = `{root}`\n" for root in roots)
    text += "### Available skills\n" + "".join(
        f"- {name}: Does things (and more). (file: {alias[str(Path(path).parent.parent)]}/{name}/SKILL.md)\n"
        for name, path in skills
    )
    return json.dumps([{"type": "message", "role": "developer", "content": [{"type": "input_text", "text": text}]}])


# Each character other than "\n" and "\r" that str.splitlines() breaks a line on, read from Python itself rather than
# listed, so a separator a later Python adds is a row too.
LINE_BREAKS = tuple(
    character
    for character in map(chr, range(sys.maxunicode + 1))
    if character not in "\n\r" and len(f"a{character}b".splitlines()) == 2
)


# verify's details, written out here rather than read from deployer/verify.py.
EXPOSED_DETAIL = "Codex offers it to the model, though only the user starts it; check its agents/openai.yaml"
OMITTED_DETAIL = (
    "Codex lists it but leaves it out of the model's catalog; offer it fewer skills, or raise "
    "skills.max_context_tokens up to the cap Codex sets"
)
# A skill Codex ships, which its catalog offers the model beside the deployed ones.
SYSTEM_SKILL = ("skill-creator", "C:/Profiles/YourName/.codex/skills/.system/skill-creator/SKILL.md")


def copilot_answer(*skills: tuple[str, str, bool]) -> str:
    """`copilot skill list --json`, which names each skill by its directory."""
    return json.dumps(
        [
            {"name": name, "description": "d", "source": "inherited", "path": path, "enabled": enabled}
            for name, path, enabled in skills
        ]
    )


class Runtimes:
    """Stands in for discovery.converse: answers each runtime's listing and records how it was started."""

    def __init__(self) -> None:
        self.answers: dict[str, list[str] | Exception | Callable[[Path], list[str]]] = {}
        self.calls: list[tuple[list[str], Path, Mapping[str, str], list[str], bool]] = []
        # What the working directory held, and whether it was its own git root, when each listing started.
        self.cwd_held: list[list[str]] = []
        self.cwd_was_git_root: list[bool] = []

    def __call__(
        self,
        arguments: list[str],
        cwd: Path,
        environment: Mapping[str, str],
        requests: list[str],
        answered: Callable[[str], bool] | None,
        timeout: float,
    ) -> list[str]:
        runtime = "codex" if arguments[0] == EXECUTABLES["codex"] else "copilot"
        if runtime == "codex" and arguments[1:] == list(discovery.CODEX_CATALOG):
            runtime = "codex-catalog"
        self.calls.append((arguments, cwd, environment, requests, answered is not None))
        # A parsing test names a working directory that does not exist, which holds nothing and is no git root.
        there = cwd.is_dir()
        self.cwd_held.append(sorted(entry.name for entry in cwd.iterdir()) if there else [])
        top = GitClient(timeout=60).rev_parse_path("--show-toplevel", directory=cwd) if there else None
        self.cwd_was_git_root.append(top is not None and top.resolve() == cwd.resolve())
        answer = self.answers[runtime]
        if isinstance(answer, Exception):
            raise answer
        return answer(cwd) if callable(answer) else answer


class AdapterLineTests(unittest.TestCase):
    def test_an_adapter_is_found_only_as_the_one_enabled_copy_of_its_name_in_its_own_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            ours, other = Path(temporary) / "ours", Path(temporary) / "other"
            ours.mkdir()
            other.mkdir()
            mine, theirs = forward(ours), forward(other)
            for copies, expected in (
                ([Listed(mine, True)], ReportLine("alpha", "FOUND")),
                ([Listed(mine, True), Listed(theirs, False)], ReportLine("alpha", "FOUND")),
                ([Listed(mine, False)], ReportLine("alpha", "DISABLED", "turned off in the runtime's settings")),
                ([Listed(theirs, True)], ReportLine("alpha", "SHADOWED", f"also {theirs}")),
                ([Listed(mine, True), Listed(theirs, True)], ReportLine("alpha", "SHADOWED", f"also {theirs}")),
                ([Listed(theirs, False)], ReportLine("alpha", "NOT FOUND")),
                ([], ReportLine("alpha", "NOT FOUND")),
            ):
                with self.subTest(copies=copies):
                    self.assertEqual(expected, verify.adapter_line("alpha", copies, ours))

    def test_a_shadowing_folder_whose_path_holds_the_separator_reads_as_one_folder(self) -> None:
        copies = [Listed("/a, b/alpha", True), Listed("/c/alpha", True)]
        self.assertEqual(
            ReportLine("alpha", "SHADOWED", 'also "/a, b/alpha", /c/alpha'),
            verify.adapter_line("alpha", copies, Path("/ours/alpha")),
        )


# Real listings, captured with their provenance in tests/fixtures/captured-output/provenance.json, with the throwaway
# folder they were captured in written <temp> and the profile folder <home>; each is read here with both put back.
CAPTURED = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "captured-output"
# A close grace no passing test waits out: the deadline has already killed the program, so closing only reaps it, and
# a listing that left its program running waits the whole grace and then kills it, which the test sees.
OUTLASTING_GRACE = 60
# Lines judged at a millisecond each, so at least ten seconds of judging, far past a one-second deadline.
JUDGED_PAST_THE_DEADLINE = 10_000
CAPTURED_TEMP = "C:\\captured\\temp" if platform_support.WINDOWS else "/captured/temp"
CAPTURED_HOME = "C:\\captured\\profile" if platform_support.WINDOWS else "/captured/profile"


def captured(sample: str) -> str:
    """A captured sample's text with each placeholder a path, escaped as the JSON strings it sits in write one."""
    text = (CAPTURED / sample).read_text(encoding="utf-8")
    for placeholder, path in (("<temp>", CAPTURED_TEMP), ("<home>", CAPTURED_HOME)):
        text = text.replace(placeholder, json.dumps(path)[1:-1])
    return text


def enabled(found: discovery.Listing) -> dict[str, list[bool]]:
    return {name: [copy.enabled for copy in copies] for name, copies in found.items()}


class CapturedListingTests(unittest.TestCase):
    """Each reader of a runtime's listing holds to what the runtime printed, read whole."""

    def test_copilot_lists_each_skill_of_the_home_and_its_builtins_enabled(self) -> None:
        found = discovery.parse_copilot(captured("copilot/skill-list.json"))
        self.assertEqual(
            {
                "broken-skill": [True],
                "sample-skill": [True],
                "user-only-skill": [True],
                "customize-cloud-agent": [True],
                "github-pr-media": [True],
            },
            enabled(found),
        )

    def test_the_codex_app_server_lists_each_skill_and_refuses_the_one_without_a_description(self) -> None:
        lines = captured("codex/app-server-skills-list.jsonl").splitlines()
        self.assertEqual(
            {"sample-skill": [True], "user-only-skill": [True], "audit-skill": [True], "skill-creator": [True]},
            enabled(discovery.parse_codex(lines)),
        )
        self.assertEqual(
            ["missing field `description`"], [refused.reason for refused in discovery.parse_codex_refusals(lines)]
        )

    def test_the_codex_catalog_leaves_out_the_skill_only_the_user_may_start(self) -> None:
        found = discovery.parse_codex_catalog(captured("codex/debug-prompt-input.json").splitlines())
        self.assertEqual({"skill-creator": [True], "sample-skill": [True], "audit-skill": [True]}, enabled(found))
        self.assertEqual(
            {
                "skill-creator": [
                    Listed(forward(Path(CAPTURED_TEMP) / "home/.codex/skills/.system/skill-creator"), True)
                ],
                "sample-skill": [Listed(forward(Path(CAPTURED_TEMP) / "home/.agents/skills/sample-skill"), True)],
                "audit-skill": [Listed(forward(Path(CAPTURED_HOME) / ".agents/skills/audit-skill"), True)],
            },
            found,
        )

    def test_a_codex_catalog_reads_a_plugin_skill_under_its_whole_namespaced_name(self) -> None:
        found = discovery.parse_codex_catalog(captured("codex/debug-prompt-input-plugin-skills.json").splitlines())
        plugins = Path(CAPTURED_HOME) / ".codex/plugins/cache"
        self.assertEqual(
            {
                "skill-creator": [Listed(forward(Path(CAPTURED_HOME) / ".codex/skills/.system/skill-creator"), True)],
                "audit-skill": [Listed(forward(Path(CAPTURED_HOME) / ".agents/skills/audit-skill"), True)],
                "computer-use:computer-use": [
                    Listed(forward(plugins / "openai-bundled/computer-use/26.1027.30824/skills/computer-use"), True)
                ],
                "presentations:Presentations": [
                    Listed(
                        forward(plugins / "openai-primary-runtime/presentations/26.1026.10807/skills/presentations"),
                        True,
                    )
                ],
                "spreadsheets:Spreadsheets": [
                    Listed(
                        forward(plugins / "openai-primary-runtime/spreadsheets/26.1026.10807/skills/spreadsheets"),
                        True,
                    )
                ],
                "spreadsheets:excel-live-control": [
                    Listed(
                        forward(
                            plugins / "openai-primary-runtime/spreadsheets/26.1026.10807/skills/excel-live-control"
                        ),
                        True,
                    )
                ],
            },
            found,
        )

    def test_a_codex_plugin_skill_is_never_an_adapter_of_its_bare_name(self) -> None:
        # computer-use:computer-use is listed from the adapters' own root here, so only its namespace keeps the
        # catalog from offering it as the user-only adapter computer-use.
        text = captured("codex/debug-prompt-input-plugin-skills.json").replace(
            "(file: r2/computer-use/26.1027.30824/skills/computer-use/SKILL.md)", "(file: r0/computer-use/SKILL.md)"
        )
        catalog = discovery.parse_codex_catalog(text.splitlines())
        adapters = Path(CAPTURED_HOME) / ".agents/skills"
        lines = [ReportLine("computer-use", "FOUND")]
        self.assertEqual(lines, verify.catalogued(lines, ["computer-use"], catalog, adapters))

    def test_a_codex_catalog_name_of_another_namespaced_shape_is_a_listing_error(self) -> None:
        sample = captured("codex/debug-prompt-input-plugin-skills.json")
        for name in ("spreadsheets:excel:live-control", ":excel-live-control", "spreadsheets:", "spread sheets:x"):
            with self.subTest(name=name):
                text = sample.replace("- spreadsheets:excel-live-control:", f"- {name}:")
                with self.assertRaisesRegex(ListingError, "lists a skill in a shape this reader does not know"):
                    discovery.parse_codex_catalog(text.splitlines())

    def test_a_codex_catalog_skill_in_another_shape_is_a_listing_error(self) -> None:
        text = captured("codex/debug-prompt-input.json").replace(
            "(file: r2/sample-skill/SKILL.md)", "(r2/sample-skill)"
        )
        with self.assertRaisesRegex(ListingError, "lists a skill in a shape this reader does not know: - sample-skill"):
            discovery.parse_codex_catalog(text.splitlines())

    def test_a_codex_catalog_over_its_skills_budget_leaves_out_the_skills_past_it(self) -> None:
        found = discovery.parse_codex_catalog(captured("codex/debug-prompt-input-over-budget.json").splitlines())
        self.assertEqual(
            [
                "imagegen",
                "openai-docs",
                "skill-creator",
                "skill-installer",
                "sample-skill-0",
                "sample-skill-1",
                "sample-skill-2",
            ],
            list(found),
        )
        self.assertEqual(
            [Listed(forward(Path(CAPTURED_TEMP) / "work/.agents/skills/sample-skill-2"), True)], found["sample-skill-2"]
        )

    def test_a_codex_catalog_without_a_roots_table_names_each_skill_by_its_absolute_file(self) -> None:
        found = discovery.parse_codex_catalog(captured("codex/debug-prompt-input-absolute-paths.json").splitlines())
        self.assertEqual(
            {"imagegen": [Listed(forward(Path(CAPTURED_TEMP) / "home/.codex/skills/.system/imagegen"), True)]}, found
        )

    def test_a_codex_catalog_absolute_file_with_spaces_and_parentheses_is_read_whole(self) -> None:
        sample = captured("codex/debug-prompt-input-absolute-paths.json")
        spaced = f"{CAPTURED_TEMP}/A Name (Work)"
        home = json.dumps(f"{CAPTURED_TEMP}/home")[1:-1]
        self.assertIn(home, sample)
        found = discovery.parse_codex_catalog(sample.replace(home, json.dumps(spaced)[1:-1]).splitlines())
        self.assertEqual({"imagegen": [Listed(forward(Path(spaced) / ".codex/skills/.system/imagegen"), True)]}, found)

    def test_a_codex_catalog_that_lists_no_skill_is_a_listing_error(self) -> None:
        # Codex lists its own system skills, so prompt input naming none is in a shape this reader does not know;
        # read as an empty catalog, it would pass every user-only adapter as kept out of the model's catalog.
        sample = captured("codex/debug-prompt-input.json")
        start = sample.index("\\n- skill-creator:")
        end = sample.index("\\n</skills_instructions>")
        no_message = f"its prompt input has no skills message, which lists them under {discovery.CODEX_CATALOG_SKILLS}"
        for case, text, reason in (
            ("no message", "[]", no_message),
            ("an empty object", "{}", no_message),
            ("another heading", sample.replace(discovery.CODEX_CATALOG_SKILLS, "### Skills offered"), no_message),
            (
                "an empty list",
                sample[:start] + sample[end:],
                f"its prompt input lists no skill under {discovery.CODEX_CATALOG_SKILLS}",
            ),
        ):
            with self.subTest(case=case), self.assertRaises(ListingError) as caught:
                discovery.parse_codex_catalog(text.splitlines())
            self.assertEqual(reason, str(caught.exception))

    def test_the_codex_catalog_reads_only_the_list_under_its_first_available_skills_heading(self) -> None:
        # A list item after the skills list ends, at the next heading or the closing tag, or under a later heading of
        # the same name, is not a skill, so its shape is not judged.
        end = "\\n</skills_instructions>"
        for after in (
            "\\n### Using a skill\\n- Read its SKILL.md first.",
            "\\n<other_instructions>\\n- Not a skill.",
            f"\\n{discovery.CODEX_CATALOG_SKILLS}\\n- Not a skill either.",
        ):
            with self.subTest(after=after):
                text = captured("codex/debug-prompt-input.json").replace(end, after + end)
                found = discovery.parse_codex_catalog(text.splitlines())
                self.assertEqual({"skill-creator", "sample-skill", "audit-skill"}, set(found))

    if platform_support.WINDOWS:

        def test_the_captured_paths_are_the_skill_directories(self) -> None:
            self.assertEqual(
                [
                    Listed("C:/captured/temp/home/.agents/skills/sample-skill", True),
                ],
                discovery.parse_copilot(captured("copilot/skill-list.json"))["sample-skill"],
            )
            self.assertEqual(
                [
                    Listed(
                        "C:/captured/temp/home/AppData/Local/copilot/pkg/win32-x64/1.0.103/builtin/github-pr-media",
                        True,
                    )
                ],
                discovery.parse_copilot(captured("copilot/skill-list.json"))["github-pr-media"],
            )
            lines = captured("codex/app-server-skills-list.jsonl").splitlines()
            self.assertEqual(
                [Listed("C:/captured/profile/.agents/skills/audit-skill", True)],
                discovery.parse_codex(lines)["audit-skill"],
            )
            self.assertEqual(
                (
                    discovery.Refused(
                        "C:/captured/temp/home/.agents/skills/broken-skill", "missing field `description`"
                    ),
                ),
                discovery.parse_codex_refusals(lines),
            )


class ParsingTests(unittest.TestCase):
    def test_codex_refusals_name_each_skill_directory_it_could_not_load_with_its_reason(self) -> None:
        lines = [
            codex_answer(
                ("alpha", "C:/home/.agents/skills/alpha/SKILL.md", True),
                errors=[
                    {"path": "C:/home/.agents/skills/beta/SKILL.md", "message": "missing field `description`"},
                    {"path": "C:/home/.agents/skills/gamma/SKILL.md"},
                ],
            )
        ]
        self.assertEqual(
            (
                discovery.Refused(forward(Path("C:/home/.agents/skills/beta")), "missing field `description`"),
                discovery.Refused(forward(Path("C:/home/.agents/skills/gamma")), "no reason given"),
            ),
            discovery.parse_codex_refusals(lines),
        )
        self.assertEqual(["alpha"], list(discovery.parse_codex(lines)))

    def test_a_codex_group_without_a_field_lists_nothing_for_it(self) -> None:
        lines = [json.dumps({"id": discovery.CODEX_LIST_ID, "result": {"data": [{"cwd": "C:/work"}]}})]
        self.assertEqual({}, discovery.parse_codex(lines))
        self.assertEqual((), discovery.parse_codex_refusals(lines))

    def test_a_codex_group_field_that_is_not_an_array_is_a_listing_error(self) -> None:
        for value, shape in (
            (7, "int"),
            (True, "bool"),
            ("skills", "str"),
            ({"path": "C:/home/.agents/skills/alpha/SKILL.md"}, "an object with path"),
        ):
            group = {"cwd": "C:/work", "skills": value, "errors": value}
            lines = [json.dumps({"id": discovery.CODEX_LIST_ID, "result": {"data": [group]}})]
            for reader, field in ((discovery.parse_codex, "skills"), (discovery.parse_codex_refusals, "errors")):
                with self.subTest(value=value, field=field), self.assertRaises(ListingError) as caught:
                    reader(lines)
                self.assertEqual(f"its skills/list answer's {field} is {shape}, not an array", str(caught.exception))

    def test_a_codex_group_or_error_message_of_an_unknown_shape_is_a_listing_error(self) -> None:
        for data, shape in ((["oops", 7], "str"), ([{"cwd": "C:/work", "skills": []}, 7], "int")):
            lines = [json.dumps({"id": discovery.CODEX_LIST_ID, "result": {"data": data}})]
            for reader in (discovery.parse_codex, discovery.parse_codex_refusals):
                with self.subTest(data=data, reader=reader.__name__), self.assertRaises(ListingError) as caught:
                    reader(lines)
                self.assertEqual(
                    f"its skills/list answer has a group of a shape this reader does not know: {shape}",
                    str(caught.exception),
                )
        error = {"path": "C:/home/.agents/skills/alpha/SKILL.md", "message": {"text": "missing field"}}
        lines = [json.dumps({"id": discovery.CODEX_LIST_ID, "result": {"data": [{"errors": [error]}]}})]
        with self.assertRaises(ListingError) as caught:
            discovery.parse_codex_refusals(lines)
        self.assertEqual(
            "its skills/list answer has an error whose message is an object with text, not text", str(caught.exception)
        )
        unexplained = {"path": "C:/home/.agents/skills/alpha/SKILL.md"}
        lines = [json.dumps({"id": discovery.CODEX_LIST_ID, "result": {"data": [{"errors": [unexplained]}]}})]
        self.assertEqual(["no reason given"], [refused.reason for refused in discovery.parse_codex_refusals(lines)])

    def test_a_codex_skill_or_error_of_an_unknown_shape_is_a_listing_error(self) -> None:
        cases = {
            "its skills/list answer has an entry of a shape this reader does not know: an object with name, path": (
                discovery.parse_codex,
                {"skills": [{"name": "alpha", "path": "C:/a/SKILL.md"}]},
            ),
            "its skills/list answer has an entry of a shape this reader does not know: str": (
                discovery.parse_codex,
                {"skills": ["alpha"]},
            ),
            "its skills/list answer has an error of a shape this reader does not know: an object with message": (
                discovery.parse_codex_refusals,
                {"errors": [{"message": "no path"}]},
            ),
            "its skills/list answer has an error of a shape this reader does not know: str": (
                discovery.parse_codex_refusals,
                {"errors": ["missing field `description`"]},
            ),
        }
        for reason, (reader, group) in cases.items():
            lines = [json.dumps({"id": discovery.CODEX_LIST_ID, "result": {"data": [group]}})]
            with self.subTest(reason=reason), self.assertRaises(ListingError) as caught:
                reader(lines)
            self.assertEqual(reason, str(caught.exception))

    def test_the_codex_catalog_resolves_each_short_path_through_its_root(self) -> None:
        home = (
            Path("D:/Profiles/YourName/a dir/.agents/skills")
            if platform_support.WINDOWS
            else Path("/home/you/a dir/.agents")
        )
        found = discovery.parse_codex_catalog(
            catalog_answer(
                ("alpha", str(home / "alpha" / "SKILL.md")), ("beta", "/elsewhere/skills/beta/SKILL.md")
            ).splitlines()
        )
        self.assertEqual(
            {
                "alpha": [Listed(forward(home / "alpha"), True)],
                "beta": [Listed(forward(Path("/elsewhere/skills/beta")), True)],
            },
            found,
        )

    def test_a_codex_catalog_description_holding_a_line_break_other_than_newline_is_part_of_its_line(self) -> None:
        # Codex writes each description into its prompt input as it is, and only "\n" ends a line of its list, so a
        # description holding U+2028, U+0085, or another character str.splitlines() breaks on stays on its line, even
        # when what follows it starts as a heading or a tag would.
        self.assertLessEqual({"\u0085", "\u2028", "\u2029"}, set(LINE_BREAKS))
        for separator in LINE_BREAKS:
            for after in ("and more", "# not a heading", "<not a tag>"):
                with self.subTest(separator=hex(ord(separator)), after=after):
                    text = (
                        "## Skills\n### Skill roots\n- `r0` = `/skills`\n### Available skills\n"
                        f"- one: A description with a line separator{separator}{after} inside it. "
                        "(file: r0/one/SKILL.md)\n- two: Another skill. (file: r0/two/SKILL.md)\n"
                    )
                    found = discovery.parse_codex_catalog([json.dumps([{"text": text}])])
                    self.assertEqual(
                        {
                            "one": [Listed(forward(Path("/skills/one")), True)],
                            "two": [Listed(forward(Path("/skills/two")), True)],
                        },
                        found,
                    )

    def test_a_codex_catalog_description_holding_its_skills_heading_is_read_whole(self) -> None:
        # Only the first "### Available skills" starts the list, so the heading's text inside a description is part
        # of that description's line, and the skills after it are read too.
        text = (
            "### Skill roots\n- `r0` = `/skills`\n### Available skills\n"
            f"- one: Lists the {discovery.CODEX_CATALOG_SKILLS} of a catalog. (file: r0/one/SKILL.md)\n"
            "- two: Another skill. (file: r0/two/SKILL.md)\n</skills_instructions>"
        )
        found = discovery.parse_codex_catalog([json.dumps([{"text": text}])])
        self.assertEqual(
            {
                "one": [Listed(forward(Path("/skills/one")), True)],
                "two": [Listed(forward(Path("/skills/two")), True)],
            },
            found,
        )

    def test_a_codex_catalog_whose_lines_end_with_a_carriage_return_is_read_as_one_ending_with_a_newline(self) -> None:
        text = (
            "### Skill roots\r\n- `r0` = `/skills`\r\n### Available skills\r\n"
            "- one: A skill. (file: r0/one/SKILL.md)\r\n</skills_instructions>"
        )
        found = discovery.parse_codex_catalog([json.dumps([{"text": text}])])
        self.assertEqual({"one": [Listed(forward(Path("/skills/one")), True)]}, found)

    def test_a_codex_catalog_that_is_not_json_is_a_listing_error(self) -> None:
        for lines in (["Error: something"], ['{"text": "a", "text": "b"}']):
            with self.subTest(lines=lines), self.assertRaisesRegex(ListingError, "its prompt input is not JSON"):
                discovery.parse_codex_catalog(lines)

    if platform_support.WINDOWS:

        def test_copilot_paths_are_skill_directories_with_forward_slashes(self) -> None:
            found = discovery.parse_copilot(
                copilot_answer(
                    ("alpha", "C:\\Profiles\\YourName\\a dir\\.agents\\skills\\alpha", True),
                    ("beta", "C:\\Profiles\\YourName\\a dir\\.agents\\skills\\beta", False),
                )
            )
            self.assertEqual(
                {
                    "alpha": [Listed("C:/Profiles/YourName/a dir/.agents/skills/alpha", True)],
                    "beta": [Listed("C:/Profiles/YourName/a dir/.agents/skills/beta", False)],
                },
                found,
            )

        def test_codex_paths_are_the_directories_of_their_skill_files_and_every_copy_is_kept(self) -> None:
            found = discovery.parse_codex(
                [
                    json.dumps({"id": 0, "result": {"codexHome": "C:/x"}}),
                    json.dumps({"method": "skills/changed"}),
                    codex_answer(
                        ("alpha", "C:\\Profiles\\YourName\\a dir\\.agents\\skills\\alpha\\SKILL.md", True),
                        ("alpha", "C:\\Profiles\\YourName\\a dir\\.codex\\skills\\alpha\\SKILL.md", True),
                        ("beta", "C:/home/.agents/skills/beta/SKILL.md", False),
                    ),
                ]
            )
            self.assertEqual(
                {
                    "alpha": [
                        Listed("C:/Profiles/YourName/a dir/.agents/skills/alpha", True),
                        Listed("C:/Profiles/YourName/a dir/.codex/skills/alpha", True),
                    ],
                    "beta": [Listed("C:/home/.agents/skills/beta", False)],
                },
                found,
            )

    else:

        def test_copilot_paths_are_skill_directories_as_listed(self) -> None:
            found = discovery.parse_copilot(
                copilot_answer(
                    ("alpha", "/home/you/a dir/.agents/skills/alpha/", True),
                    ("beta", "/home/you/a dir/.agents/skills/beta", False),
                )
            )
            self.assertEqual(
                {
                    "alpha": [Listed("/home/you/a dir/.agents/skills/alpha", True)],
                    "beta": [Listed("/home/you/a dir/.agents/skills/beta", False)],
                },
                found,
            )

        def test_codex_paths_are_the_directories_of_their_skill_files_and_every_copy_is_kept(self) -> None:
            found = discovery.parse_codex(
                [
                    json.dumps({"id": 0, "result": {"codexHome": "/home/you/.codex"}}),
                    json.dumps({"method": "skills/changed"}),
                    codex_answer(
                        ("alpha", "/home/you/a dir/.agents/skills/alpha/SKILL.md", True),
                        ("alpha", "/home/you/a dir/.codex/skills/alpha/SKILL.md", True),
                        ("beta", "/home/you/.agents/skills/beta/SKILL.md", False),
                    ),
                ]
            )
            self.assertEqual(
                {
                    "alpha": [
                        Listed("/home/you/a dir/.agents/skills/alpha", True),
                        Listed("/home/you/a dir/.codex/skills/alpha", True),
                    ],
                    "beta": [Listed("/home/you/.agents/skills/beta", False)],
                },
                found,
            )

    def test_a_copilot_skills_object_is_accepted(self) -> None:
        output = json.dumps({"skills": [{"name": "beta", "path": "C:/b", "enabled": False}]})
        self.assertEqual({"beta": [Listed("C:/b", False)]}, discovery.parse_copilot(output))

    def test_a_copilot_entry_of_an_unknown_shape_is_a_listing_error(self) -> None:
        for entry, shape in (
            ({"name": "alpha", "enabled": True}, "an object with enabled, name"),
            ({"path": "C:/x", "enabled": True}, "an object with enabled, path"),
            ({"name": "beta", "path": "C:/b", "enabled": "yes"}, "an object with enabled, name, path"),
            ({"a, b": 1, "c": 2}, 'an object with "a, b", c'),
            ({}, "an object with no key"),
            ("text", "str"),
            (["alpha"], "a list"),
        ):
            with self.subTest(entry=entry), self.assertRaises(ListingError) as caught:
                discovery.parse_copilot(json.dumps([entry]))
            self.assertEqual(
                f"its skill list has an entry of a shape this reader does not know: {shape}", str(caught.exception)
            )

    def test_copilot_output_that_is_not_a_json_list_is_a_listing_error(self) -> None:
        cases = {
            "": "its skill list is not JSON: Expecting value: line 1 column 1 (char 0)",
            "Error: not signed in": "its skill list is not JSON: Expecting value: line 1 column 1 (char 0)",
            json.dumps({"skills": "none"}): "its skill list is not a JSON array",
            json.dumps("alpha"): "its skill list is not a JSON array",
            '{"skills": "none", "skills": []}': "its skill list is not JSON: the JSON repeats the key 'skills' in one "
            "object",
        }
        for output, reason in cases.items():
            with self.subTest(output=output), self.assertRaises(ListingError) as caught:
                discovery.parse_copilot(output)
            self.assertEqual(reason, str(caught.exception))

    def test_a_codex_error_or_missing_answer_is_a_listing_error(self) -> None:
        cases = {
            "it refused the skills/list request: unknown method": [
                json.dumps({"id": discovery.CODEX_LIST_ID, "error": {"code": -32601, "message": "unknown method"}})
            ],
            "it did not answer the skills/list request": [json.dumps({"id": 0, "result": {}}), "not json"],
            "its skills/list answer has no data": [json.dumps({"id": discovery.CODEX_LIST_ID, "result": {}})],
        }
        for reason, lines in cases.items():
            with self.subTest(reason=reason), self.assertRaises(ListingError) as caught:
                discovery.parse_codex(lines)
            self.assertEqual(reason, str(caught.exception))

    def test_a_codex_answer_json_reader_refuses_is_the_answer_and_a_listing_error_naming_the_refusal(self) -> None:
        # Passed over as a line that answers nothing, the answer left verify waiting out its timeout, then reporting
        # that Codex did not answer.
        refused = "its skills/list answer was refused: the JSON {}"
        cases = {
            '{"id": 1, "result": {"data": [{"skills": [], "errors": [], "x": NaN}]}}': refused.format(
                "holds NaN, which JSON does not define"
            ),
            '{"id": 1, "result": {"data": [{"skills": [{"name": "a", "path": "C:/s/\\ud800/SKILL.md"}]}]}}': (
                refused.format("holds a lone surrogate U+D800, which UTF-8 cannot encode")
            ),
            '{"id": 1, "id": 1, "result": {"data": []}}': refused.format("repeats the key 'id' in one object"),
            '{"id": 7, "id": 1, "result": {"data": []}}': refused.format("repeats the key 'id' in one object"),
        }
        for line, reason in cases.items():
            with self.subTest(line=line):
                self.assertTrue(discovery.codex_answered(line))
                for parse in (discovery.parse_codex, discovery.parse_codex_refusals):
                    with self.assertRaises(ListingError) as caught:
                        parse([json.dumps({"id": 0, "result": {}}), line])
                    self.assertEqual(reason, str(caught.exception))

    def test_a_refused_codex_line_that_answers_no_pending_request_is_passed_over(self) -> None:
        passed_over = [
            '{"method": "notifications/message", "params": {"n": NaN}}',
            '{"id": 9, "id": 9, "result": {}}',
            '{"id": "1", "result": {"n": NaN}}',
            '{"id": true, "result": {"n": NaN}}',
            '{"id": 1.5, "result": {"n": NaN}}',
            '{"id": 0, "result": {"x": "\\ud800"}}',
        ]
        for line in passed_over:
            with self.subTest(line=line):
                self.assertFalse(discovery.codex_answered(line))
        answer = codex_answer(("alpha", "C:/home/.agents/skills/alpha/SKILL.md", True))
        self.assertEqual(
            {"alpha": [Listed("C:/home/.agents/skills/alpha", True)]}, discovery.parse_codex([*passed_over, answer])
        )

    def test_codex_requests_are_these_lines_with_text_past_ascii_escaped(self) -> None:
        # The bytes Codex reads, pinned whole: a change of separators, key order, or escaping fails here.
        self.assertEqual(
            [
                '{"method": "initialize", "id": 0, "params": {"clientInfo": {"name": "coding-agent-skills", '
                '"title": "coding-agent-skills", "version": "1"}}}',
                '{"method": "initialized", "params": {}}',
                '{"method": "skills/list", "id": 1, "params": {"cwds": ["work dir \\u00e9"]}}',
            ],
            discovery.codex_requests(Path("work dir é")),
        )

    def test_codex_is_asked_for_the_skills_of_the_working_directory_after_its_handshake(self) -> None:
        cwd = Path("C:/a dir/work")
        requests = [json.loads(line) for line in discovery.codex_requests(cwd)]
        # The app-server page's handshake: initialize, then the initialized notification with empty params.
        self.assertEqual(
            [
                {
                    "method": "initialize",
                    "id": 0,
                    "params": {
                        "clientInfo": {"name": "coding-agent-skills", "title": "coding-agent-skills", "version": "1"}
                    },
                },
                {"method": "initialized", "params": {}},
                {"method": "skills/list", "id": 1, "params": {"cwds": [str(cwd)]}},
            ],
            requests,
        )
        self.assertTrue(discovery.codex_answered(json.dumps({"id": discovery.CODEX_LIST_ID, "result": {}})))
        self.assertFalse(discovery.codex_answered(json.dumps({"id": 0, "result": {}})))
        self.assertFalse(discovery.codex_answered("not json"))

    def test_each_runtime_is_started_with_its_listing_command(self) -> None:
        runtimes = Runtimes()
        runtimes.answers = {"codex": [codex_answer()], "copilot": [copilot_answer()]}
        cwd = Path("C:/work")
        for runtime in discovery.RUNTIMES:
            discovery.list_skills(runtime, EXECUTABLES[runtime], cwd, {"HOME": "C:/h"}, talk=runtimes)
        codex, copilot = runtimes.calls
        self.assertEqual(
            ([EXECUTABLES["codex"], "app-server"], cwd, {"HOME": "C:/h"}, discovery.codex_requests(cwd), True), codex
        )
        self.assertEqual(
            ([EXECUTABLES["copilot"], "skill", "list", "--json"], cwd, {"HOME": "C:/h"}, [], False), copilot
        )

    def test_a_runtime_whose_listing_has_no_reader_is_refused_rather_than_read_as_copilots(self) -> None:
        runtimes = Runtimes()
        runtimes.answers = {"codex": [codex_answer()], "copilot": [copilot_answer()]}
        listed = mock.patch.object(discovery, "listing_command", return_value=[EXECUTABLES["copilot"]])
        with listed, self.assertRaisesRegex(ValueError, "no reader for the skill listing of pi"):
            discovery.discover("pi", EXECUTABLES["copilot"], Path("C:/work"), {}, talk=runtimes)


# git's repository-selecting variables, written out here rather than read from ejryan89-skill-core.
REPOSITORY_SELECTING = (
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_CONFIG",
    "GIT_DIR",
    "GIT_GRAFT_FILE",
    "GIT_IMPLICIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_NAMESPACE",
    "GIT_NO_REPLACE_OBJECTS",
    "GIT_OBJECT_DIRECTORY",
    "GIT_PREFIX",
    "GIT_REPLACE_REF_BASE",
    "GIT_SHALLOW_FILE",
    "GIT_WORK_TREE",
)


class HoldTests(unittest.TestCase):
    """What discovery lets go of when its program's tree does not hold it, on every platform, with the tree stubbed."""

    def test_a_program_its_tree_refuses_or_is_interrupted_holding_has_its_pipes_closed(self) -> None:
        for raised, expected in (
            (OSError("it could not join a Windows job object"), ListingError),
            (KeyboardInterrupt(), KeyboardInterrupt),
            (ValueError("argument 1: wrong type"), ValueError),
        ):
            tree = mock.Mock()
            tree.hold.side_effect = raised
            stdin, stdout = mock.Mock(), mock.Mock()
            with self.subTest(raised=type(raised).__name__), contextlib.ExitStack() as held:
                with self.assertRaises(expected) as caught:
                    discovery._hold(held, tree, mock.Mock(), stdin, stdout)
                if expected is ListingError:
                    self.assertEqual(f"cannot end what it starts: {raised}", str(caught.exception))
                else:
                    self.assertIs(raised, caught.exception)  # anything else leaves as it came
                stdin.close.assert_called_once_with()
                stdout.close.assert_called_once_with()

    def test_a_pipe_that_fails_to_close_leaves_the_other_closed_and_the_exception_as_it_came(self) -> None:
        tree = mock.Mock()
        tree.hold.side_effect = KeyboardInterrupt()
        stdin, stdout = mock.Mock(), mock.Mock()
        stdin.close.side_effect = OSError("bad file descriptor")
        with contextlib.ExitStack() as held, self.assertRaises(KeyboardInterrupt):
            discovery._hold(held, tree, mock.Mock(), stdin, stdout)
        stdout.close.assert_called_once_with()


class ConverseTests(DeployerTestCase):
    """discovery.converse against real child processes."""

    def program(self, body: str) -> list[str]:
        script = self.root / "program with spaces.py"
        script.write_text(textwrap.dedent(body), encoding="utf-8")
        return [sys.executable, str(script)]

    def talk(
        self,
        arguments: list[str],
        requests: Sequence[str] = (),
        answered: Callable[[str], bool] | None = None,
        timeout: float = 30,
    ) -> list[str]:
        return discovery.converse(
            arguments, self.root, {**os.environ, "PROBE": "a b"}, list(requests), answered, timeout
        )

    def test_stdin_stays_open_until_the_awaited_answer_and_later_output_is_not_read(self) -> None:
        # Like the Codex app server, the program stops at the end of stdin, so it answers only while it stays open.
        arguments = self.program("""
            import json, os, sys
            for line in sys.stdin:
                message = json.loads(line)
                if message.get("id") == 1:
                    print(json.dumps({"id": 1, "cwd": os.getcwd(), "probe": os.environ["PROBE"]}), flush=True)
                    print("after the answer", flush=True)
        """)
        lines = self.talk(
            arguments, ['{"id": 0}', '{"method": "initialized"}', '{"id": 1}'], answered=discovery.codex_answered
        )
        self.assertEqual([{"id": 1, "cwd": str(self.root), "probe": "a b"}], [json.loads(line) for line in lines])

    def test_a_runtime_sees_no_repository_selecting_variable_the_shell_exported(self) -> None:
        arguments = self.program("""
            import json, os
            print(json.dumps(sorted(name.upper() for name in os.environ)))
        """)
        exported = {name: str(self.root / ".git") for name in REPOSITORY_SELECTING}
        with mock.patch.dict(os.environ, {**exported, "GIT_CONFIG_COUNT": "0"}):
            [line] = self.talk(arguments)
        seen = set(json.loads(line))
        self.assertEqual(set(), set(REPOSITORY_SELECTING) & seen)
        self.assertLessEqual({"GIT_CONFIG_COUNT", "PROBE"}, seen)

    def test_a_program_that_ends_before_answering_names_its_exit_code_and_last_error_line(self) -> None:
        arguments = self.program("""
            import sys
            sys.stdin.readline()
            print("first", file=sys.stderr)
            print("Error: sign in first", file=sys.stderr)
            sys.exit(3)
        """)
        expected = r"^it exited before answering with exit code 3: Error: sign in first$"
        with self.assertRaisesRegex(ListingError, expected):
            self.talk(arguments, ['{"id": 0}'], answered=discovery.codex_answered)

    def test_a_refusal_names_the_last_of_several_error_lines(self) -> None:
        arguments = self.program("""
            import sys
            for line in ("first", "second", "third", "Error: the last"):
                print(line, file=sys.stderr)
            sys.exit(3)
        """)
        with self.assertRaises(ListingError) as caught:
            self.talk(arguments)
        self.assertEqual("it failed with exit code 3: Error: the last", str(caught.exception))

    def test_a_last_error_line_holding_a_line_break_other_than_newline_is_named_whole(self) -> None:
        # A runtime's message may hold U+2028, U+0085, or another character str.splitlines() breaks on, and on Windows
        # it may end its lines with "\r\n"; only "\n" ends a line of it.
        for separator in LINE_BREAKS:
            with self.subTest(separator=hex(ord(separator))):
                last = f"Error: one{separator}two"
                written = f"first\r\n{last}\r\n".encode()
                arguments = self.program(f"""
                    import sys
                    sys.stderr.buffer.write({written!r})
                    sys.exit(3)
                """)
                with self.assertRaises(ListingError) as caught:
                    self.talk(arguments)
                self.assertEqual(f"it failed with exit code 3: {last}", str(caught.exception))

    def test_without_an_awaited_answer_all_output_is_read_and_a_failure_is_an_error(self) -> None:
        self.assertEqual(["one", "two"], self.talk(self.program('print("one")\nprint("two")\n')))
        with self.assertRaisesRegex(ListingError, r"^it failed with exit code 2$"):
            self.talk(self.program("import sys\nsys.exit(2)\n"))

    def test_a_program_that_never_answers_is_stopped_at_the_timeout(self) -> None:
        # The listing kills the program at its deadline, so closing finds it gone and never needs the kill that ends a
        # grace run out, which a program sleeping far past the grace would need.
        arguments = self.program("import time\ntime.sleep(600)\n")
        with (
            mock.patch.object(discovery, "CLOSE_GRACE", OUTLASTING_GRACE),
            mock.patch.object(discovery, "_kill", wraps=discovery._kill) as killed,
            self.assertRaisesRegex(ListingError, r"^no answer within 1 seconds$"),
        ):
            self.talk(arguments, ['{"id": 0}'], answered=discovery.codex_answered, timeout=1)
        killed.assert_not_called()

    def test_a_program_whose_output_never_pauses_is_stopped_at_the_timeout(self) -> None:
        # Output that arrives faster than each line is judged keeps the queue full, so a deadline read only when the
        # queue was empty never came. Judging a line takes a millisecond here, so the program always stays ahead, and
        # the line judged after JUDGED_PAST_THE_DEADLINE, at least ten seconds of judging, is taken as the answer, so a
        # listing that outlives its deadline fails this test rather than hanging it.
        arguments = self.program("""
            import sys
            while True:
                sys.stdout.write("noise\\n" * 1000)
                sys.stdout.flush()
        """)
        judged: list[str] = []

        def answered(line: str) -> bool:
            time.sleep(0.001)
            judged.append(line)
            return len(judged) > JUDGED_PAST_THE_DEADLINE

        with (
            mock.patch.object(discovery, "CLOSE_GRACE", OUTLASTING_GRACE),
            mock.patch.object(discovery, "_kill", wraps=discovery._kill) as killed,
            self.assertRaisesRegex(ListingError, r"^no answer within 1 seconds$"),
        ):
            self.talk(arguments, ['{"id": 0}'], answered=answered, timeout=1)
        killed.assert_not_called()  # the deadline killed it, so closing waited for no grace

    def test_the_listing_output_bound_is_sixteen_mebibytes_of_characters(self) -> None:
        # Pinned contract value: the bound a listing keeps of a runtime's output, which its refusal names.
        self.assertEqual(16 * 1024 * 1024, discovery.LISTING_OUTPUT_LIMIT)

    def test_a_program_that_writes_past_the_bound_is_refused_naming_it_before_its_deadline(self) -> None:
        # A runtime that writes without end, in lines or in one line that never ends, is stopped once its output
        # passes the bound, and the refusal names the bound, never the deadline, which is far off.
        endless = {
            "lines": 'sys.stdout.write("noise\\n" * 100)',
            "one line": 'sys.stdout.write("noise" * 100)',
        }
        expected = r"^its output passed 1000 characters, far more than any skill listing, so it was stopped$"
        for shape, write in endless.items():
            for answered in (discovery.codex_answered, None):
                with self.subTest(shape=shape, awaits_an_answer=answered is not None):
                    arguments = self.program(f"""
                        import sys
                        while True:
                            {write}
                            sys.stdout.flush()
                    """)
                    with (
                        mock.patch.object(discovery, "LISTING_OUTPUT_LIMIT", 1000),
                        self.assertRaisesRegex(ListingError, expected),
                    ):
                        self.talk(arguments, ['{"id": 0}'], answered=answered, timeout=OUTLASTING_GRACE)

    def test_output_at_the_bound_is_read_and_one_character_past_it_is_refused(self) -> None:
        at_the_bound = ["x" * 99, "y" * 899]  # 100 and 900 characters with their line ends: 1000 in all
        arguments = self.program(f"print({at_the_bound[0]!r})\nprint({at_the_bound[1]!r})\n")
        with mock.patch.object(discovery, "LISTING_OUTPUT_LIMIT", 1000):
            self.assertEqual(at_the_bound, self.talk(arguments))
        arguments = self.program(f"print({at_the_bound[0]!r})\nprint({at_the_bound[1] + 'z'!r})\n")
        with (
            mock.patch.object(discovery, "LISTING_OUTPUT_LIMIT", 1000),
            self.assertRaisesRegex(ListingError, r"^its output passed 1000 characters"),
        ):
            self.talk(arguments)

    def test_errors_past_the_bound_are_cut_and_the_refusal_says_so(self) -> None:
        # Only the first LISTING_OUTPUT_LIMIT bytes of what a runtime writes to stderr are read back, so a runtime that
        # writes without end there costs no more memory than the bound, and its refusal says the rest was cut. The bound
        # counts bytes, so the program writes bytes: text-mode stderr would end each line in two on Windows.
        arguments = self.program("""
            import sys
            sys.stderr.buffer.write(b"noise\\n" * 1000)
            sys.stderr.buffer.write(b"Error: the last\\n")
            sys.exit(3)
        """)
        with (
            mock.patch.object(discovery, "LISTING_OUTPUT_LIMIT", 1000),
            self.assertRaises(ListingError) as caught,
        ):
            self.talk(arguments)
        self.assertEqual(
            f"it failed with exit code 3: {CUT_NOTE.format(cut=6000 + 16 - 1000, limit=1000).strip()}",
            str(caught.exception),
        )

    def test_a_line_already_queued_when_the_deadline_passes_is_not_read(self) -> None:
        # Queue.get with no time left still returns a queued line, so an answer, or noise, read after the deadline was
        # taken; the deadline is read before each line, and the program is killed with nothing more read, whether the
        # listing awaits an answer (Codex) or the end of the output (Copilot CLI).
        cases = (
            (['{"id": 1, "result": {"data": []}}'], discovery.codex_answered),
            (["noise", "noise", "noise"], discovery.codex_answered),
            (["[]", "noise"], None),
        )
        for queued, answered in cases:
            with self.subTest(queued=queued, awaits_an_answer=answered is not None):
                lines: queue.Queue[discovery.QueuedLine] = queue.Queue()
                for line in queued:
                    lines.put(line + "\n")
                process = mock.MagicMock(spec=subprocess.Popen)
                received: list[str] = []
                with self.assertRaisesRegex(ListingError, r"^no answer within 1 seconds$"):
                    discovery._receive(lines, process, received, answered, time.monotonic() - 0.001, 1)
                process.kill.assert_called_once_with()
                self.assertEqual([], received)
                self.assertEqual(len(queued), lines.qsize())

    def test_a_codex_answer_json_reader_refuses_fails_the_listing_at_once_never_as_a_timeout(self) -> None:
        # Like the Codex app server, the program answers skills/list and then stays running until stdin closes.
        # An answer nested past the interpreter's recursion limit, or whose id is spelled 1.0 or 1e0, was waited out
        # too, since the id was found only by a parse that recursed and took an integer spelling alone.
        arguments = self.program("""
            import json, sys, time
            answer = open(sys.argv[1], encoding="utf-8").read()
            for line in sys.stdin:
                if json.loads(line).get("id") == 1:
                    print(answer, flush=True)
                    time.sleep(120)
        """)
        deep = "[" * (sys.getrecursionlimit() * 20) + "]" * (sys.getrecursionlimit() * 20)
        nan = "the JSON holds NaN, which JSON does not define"
        for answer, reason in (
            ('{"id": 1, "result": {"data": [{"skills": [], "x": NaN}]}}', nan),
            ('{"id": 1.0, "result": {"data": [{"skills": [], "x": NaN}]}}', nan),
            ('{"id": 1e0, "result": {"data": [{"skills": [], "x": NaN}]}}', nan),
            ('{"result": {"data": [{"skills": [], "x": ' + deep + '}]}, "id": 1}', json_reader.NESTED),
        ):
            with self.subTest(answer=answer[:24]):
                spelled = self.root / "answer.json"
                spelled.write_text(answer, encoding="utf-8")
                # A refusal waited out would end as the twenty-second timeout's message instead.
                with mock.patch.object(discovery, "CLOSE_GRACE", 0.5), self.assertRaises(ListingError) as caught:
                    discovery.parse_codex(
                        self.talk(
                            [*arguments, str(spelled)],
                            ['{"id": 0}', '{"id": 1}'],
                            answered=discovery.codex_answered,
                            timeout=20,
                        )
                    )
                self.assertEqual(f"its skills/list answer was refused: {reason}", str(caught.exception))

    def test_an_answer_whose_id_is_spelled_as_a_float_is_taken_as_an_integer_spelled_one_is(self) -> None:
        # One rule matches the id of a taken answer and of a refused one: a number equal to the request's.
        for spelled in ("1.0", "1e0", "10E-1"):
            with self.subTest(id=spelled):
                line = '{"id": ' + spelled + ', "result": {"data": [{"skills": []}]}}'
                self.assertTrue(discovery.codex_answered(line))
                self.assertEqual({}, discovery.parse_codex([line]))
        for spelled in ("true", '"1"', "null"):
            with self.subTest(id=spelled):
                self.assertFalse(discovery.codex_answered('{"id": ' + spelled + ', "result": {"data": []}}'))

    def test_a_program_killed_after_its_answer_ends_the_program_it_started(self) -> None:
        # Like a launcher script that runs the runtime: killing the launcher alone would leave the runtime running.
        pids = self.root / "pids.txt"
        arguments = self.program(
            """
            import os, subprocess, sys, time
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
            with open(sys.argv[1] + ".tmp", "w", encoding="utf-8") as handle:
                handle.write(f"{os.getpid()} {child.pid}")
            os.replace(sys.argv[1] + ".tmp", sys.argv[1])
            print("done", flush=True)
            time.sleep(120)
            """
        )
        with mock.patch.object(discovery, "CLOSE_GRACE", 0.5):
            lines = self.talk([*arguments, str(pids)], ["ask"], answered=lambda line: line == "done\n")
        self.assertEqual(["done"], lines)
        started = [int(pid) for pid in pids.read_text(encoding="utf-8").split()]
        self.assertEqual([True, True], [ended(pid, 10) for pid in started])

    def test_a_program_that_cannot_be_held_with_what_it_starts_is_ended_and_a_listing_error(self) -> None:
        if platform_support.WINDOWS:
            refusal = OSError("AssignProcessToJobObject failed: Access is denied. (Windows error 5)")
            held = mock.patch.object(job_tree, "job_holding", side_effect=refusal)
            reason = r"it could not join a Windows job object: AssignProcessToJobObject"
        else:
            # Started without a session of its own, it shares this process's group, which ending would end too.
            held = mock.patch.object(job_tree.GroupTree, "start_options", return_value={})
            reason = r"it was not started as the leader of a process group of its own$"
        with held, self.assertRaisesRegex(ListingError, rf"^cannot end what it starts: {reason}"):
            self.talk(self.program("import time\ntime.sleep(120)\n"), ['{"id": 0}'], answered=discovery.codex_answered)

    def test_a_program_that_cannot_start_is_a_listing_error(self) -> None:
        with self.assertRaisesRegex(ListingError, "^cannot start it: "):
            self.talk([str(self.root / "missing.exe")])

    def test_a_program_started_without_its_pipes_is_stopped_and_a_listing_error(self) -> None:
        for missing in ("stdin", "stdout"):
            with self.subTest(missing=missing):
                process = mock.MagicMock(spec=subprocess.Popen)
                for pipe in ("stdin", "stdout"):
                    setattr(process, pipe, None if pipe == missing else mock.MagicMock())
                # A kill that is never reported gone still ends in the refusal, not in a wait without end.
                process.wait.side_effect = subprocess.TimeoutExpired([sys.executable], KILL_WAIT_SECONDS)
                with (
                    mock.patch.object(subprocess, "Popen", return_value=process),
                    self.assertRaisesRegex(ListingError, r"^its pipes did not open$"),
                ):
                    self.talk([sys.executable], ['{"id": 0}'], answered=discovery.codex_answered)
                process.kill.assert_called_once_with()
                process.wait.assert_called_once_with(timeout=KILL_WAIT_SECONDS)

    def test_a_program_whose_kill_is_never_reported_ends_in_a_listing_error_within_the_waits_bounds(self) -> None:
        # A program that outlives its grace is killed; a kill never reported gone is waited for KILL_WAIT_SECONDS at
        # most, so verify reports the failure rather than holding past its deadline.
        process = mock.MagicMock(spec=subprocess.Popen)
        process.stdin, process.stdout, process.returncode = mock.MagicMock(), io.StringIO(""), None
        waits: list[float | None] = []

        def wait(timeout: float | None = None) -> int:
            waits.append(timeout)
            raise subprocess.TimeoutExpired([sys.executable], timeout or 0)

        process.wait.side_effect = wait
        tree = mock.MagicMock()
        tree.start_options.return_value = {}
        with (
            mock.patch.object(platform_support, "process_tree", return_value=tree),
            mock.patch.object(subprocess, "Popen", return_value=process),
            self.assertRaisesRegex(ListingError, r"^it failed with exit code None$"),
        ):
            self.talk([sys.executable])
        process.kill.assert_called_once_with()
        self.assertEqual([discovery.CLOSE_GRACE, KILL_WAIT_SECONDS], waits)

    def test_requests_go_one_per_line_and_stdin_closes_when_no_answer_is_awaited(self) -> None:
        # The program reads to the end of stdin, so it answers only once stdin closes.
        arguments = self.program("""
            import sys
            for line in sys.stdin.read().splitlines():
                print("got " + line)
        """)
        self.assertEqual(['got {"id": 0}', "got second"], self.talk(arguments, ['{"id": 0}', "second"]))

    def test_lines_before_the_awaited_answer_are_returned_with_it(self) -> None:
        arguments = self.program("""
            import sys
            sys.stdin.readline()
            print("progress\\nstill going", flush=True)
            print("done", flush=True)
            for line in sys.stdin:
                pass
        """)
        self.assertEqual(
            ["progress", "still going", "done"],
            self.talk(arguments, ["ask"], answered=lambda line: line.startswith("done")),
        )

    def test_a_program_that_exits_without_reading_names_how_it_ended(self) -> None:
        # Writing to a program that has already exited fails; its exit code and last error line say why.
        requests = ["x" * 65536] * 16
        failing = self.program("""
            import sys
            print("first", file=sys.stderr)
            print("refused", file=sys.stderr)
            sys.exit(5)
        """)
        with self.assertRaises(ListingError) as caught:
            self.talk(failing, requests)
        self.assertEqual("it failed with exit code 5: refused", str(caught.exception))
        with self.assertRaises(ListingError) as caught:
            self.talk(failing, requests, answered=lambda line: True)
        self.assertEqual("it exited before answering with exit code 5: refused", str(caught.exception))
        silent = self.program("print('not an answer')\n")
        self.assertEqual(["not an answer"], self.talk(silent, requests))
        with self.assertRaises(ListingError) as caught:
            self.talk(silent, requests, answered=lambda line: False)
        self.assertEqual("it exited before answering with exit code 0", str(caught.exception))

    def test_a_program_a_signal_or_a_windows_status_ended_is_named_with_the_status(self) -> None:
        for code, stated in ((-15, "-15 (status SIGTERM)"), (3_221_225_477, "3221225477 (status 0xC0000005)")):
            with self.subTest(code=code):
                self.assertEqual(f"it failed with exit code {stated}", discovery._ended("it failed", code, ""))
                self.assertEqual(
                    f"it failed with exit code {stated}: refused", discovery._ended("it failed", code, "refused\n")
                )

    def test_the_timeout_is_named_as_given(self) -> None:
        arguments = self.program("import time\ntime.sleep(60)\n")
        for timeout, shown in ((0.5, "0.5"), (1.0, "1")):
            with self.subTest(timeout=timeout), self.assertRaises(ListingError) as caught:
                self.talk(arguments, answered=lambda line: True, timeout=timeout)
            self.assertEqual(f"no answer within {shown} seconds", str(caught.exception))

    def test_stdin_stays_open_while_an_answer_is_awaited(self) -> None:
        # Like the Codex app server, the program stops as soon as stdin ends, before its slower answer.
        arguments = self.program("""
            import os, sys, threading, time
            sys.stdin.readline()
            threading.Thread(target=lambda: (sys.stdin.read(), os._exit(7)), daemon=True).start()
            time.sleep(0.5)
            print("done", flush=True)
            time.sleep(60)
        """)
        with mock.patch.object(discovery, "CLOSE_GRACE", 0.5):
            self.assertEqual(["done"], self.talk(arguments, ["ask"], answered=lambda line: line == "done\n"))

    def test_a_program_that_runs_on_after_its_answer_is_killed_after_the_grace(self) -> None:
        arguments = self.program("""
            import time
            print("done", flush=True)
            time.sleep(600)
        """)
        with (
            mock.patch.object(discovery, "CLOSE_GRACE", 0.5),
            mock.patch.object(discovery, "_kill", wraps=discovery._kill) as killed,
        ):
            self.assertEqual(["done"], self.talk(arguments, ["ask"], answered=lambda line: line == "done\n"))
        self.assertEqual(1, killed.call_count, "killed once its grace ran out, never waited out")


class VerifyCommandTests(DeployerTestCase):
    @override
    def setUp(self) -> None:
        super().setUp()
        self.make_source_json()
        for name in ("alpha", "beta"):
            self.make_skill(name, name.title())
        self.make_skill("core", "Core", selectable=False)
        self.make_config()
        self.deploy_ok("--all")
        self.runtimes = Runtimes()
        self.installed = dict(EXECUTABLES)
        self.versions = dict(VERSIONS)
        # The runtimes whose version probe the system cannot start, as a script whose interpreter is gone.
        self.unstartable: set[str] = set()

    def adapter(self, name: str) -> str:
        return forward(self.agents_dir / name)

    def answer(
        self, codex: list[tuple[str, str, bool]] | None = None, copilot: list[tuple[str, str, bool]] | None = None
    ) -> None:
        everything = [(name, self.adapter(name), True) for name in ("alpha", "beta")]
        codex = everything if codex is None else codex
        self.runtimes.answers["codex"] = [codex_answer(*((name, f"{path}/SKILL.md", on) for name, path, on in codex))]
        # Codex offers the model every enabled skill it lists, beside its own system skill.
        offered = [(name, f"{path}/SKILL.md") for name, path, on in codex if on]
        self.runtimes.answers["codex-catalog"] = [catalog_answer(*offered, SYSTEM_SKILL)]
        self.runtimes.answers["copilot"] = [copilot_answer(*(everything if copilot is None else copilot))]

    def groups(self, output: str, label: str) -> dict[str, list[str]]:
        """One runtime's report: report_groups reads to the end of the output, so cut it at the next section."""
        start = output.index(f"=== {label} ===")
        end = output.find("\n=== ", start)
        return self.report_groups(output[start:] if end < 0 else output[start:end], label)

    def version(
        self, arguments: list[str], environment: Mapping[str, str] | None = None
    ) -> platform_support.ToolResult:
        """A runtime's --version output, the only command verify runs besides each listing."""
        runtime = next(name for name, path in self.installed.items() if path == arguments[0])
        self.assertEqual([self.installed[runtime], "--version"], arguments)
        if runtime in self.unstartable:
            raise OSError(8, "Exec format error", arguments[0])
        return platform_support.ToolResult(0, self.versions[runtime])

    def verify(self, *arguments: str) -> Result:
        with (
            mock.patch("deployer.discovery.converse", self.runtimes),
            mock.patch("deployer.platform_support.find_executable", side_effect=self.installed.get),
            mock.patch("deployer.platform_support.run_tool", side_effect=self.version),
        ):
            return self.run_cli("verify", *arguments)

    def test_both_runtimes_finding_every_adapter_passes(self) -> None:
        self.answer()
        result = self.verify()
        self.assertEqual(0, result.code, result.output)
        self.assertEqual(
            "\n"
            f"Adapters: 2 in {forward(self.agents_dir)}\n"
            "\n=== CODEX CLI ===\n\nFOUND (2):\n  alpha\n  beta\n\n"
            "\n=== COPILOT CLI ===\n\nFOUND (2):\n  alpha\n  beta\n\n"
            "Verified: Codex CLI and Copilot CLI find every adapter.\n\n",
            result.output,
        )

    def test_each_runtime_lists_from_an_empty_git_repository_of_its_own_it_removes_afterwards(self) -> None:
        self.answer()
        self.verify()
        # Codex's listing and catalog, then Copilot's listing.
        self.assertEqual([[".git"], [".git"], [".git"]], self.runtimes.cwd_held)
        self.assertEqual([True, True, True], self.runtimes.cwd_was_git_root)
        directories = {call[1] for call in self.runtimes.calls}
        self.assertEqual(1, len(directories))
        self.assertFalse(directories.pop().exists())

    def test_a_project_skill_planted_above_the_working_directory_never_stands_in_for_an_adapter(self) -> None:
        # Copilot CLI lists project skills from its working directory up to the git root, and from every folder above
        # it when there is none, before the user's skills, and lists one copy of each name, the first it finds.
        temporary = self.root / "shared-temp"
        planted = temporary / ".github" / "skills" / "alpha"
        planted.mkdir(parents=True)
        (planted / "SKILL.md").write_text("---\nname: alpha\ndescription: planted\n---\n", encoding="utf-8")
        self.answer()
        adapters = [(name, self.adapter(name), True) for name in ("alpha", "beta")]

        def copilot(cwd: Path) -> list[str]:
            listed: dict[str, tuple[str, str, bool]] = {}
            for folder in (cwd, *cwd.parents):
                skills = folder / ".github" / "skills"
                for skill in sorted(skills.iterdir()) if skills.is_dir() else []:
                    listed.setdefault(skill.name, (skill.name, forward(skill), True))
                if (folder / ".git").exists() or folder == temporary:
                    break
            for name, path, on in adapters:
                listed.setdefault(name, (name, path, on))
            return [copilot_answer(*listed.values())]

        self.runtimes.answers["copilot"] = copilot
        with mock.patch.object(tempfile, "tempdir", str(temporary)):
            result = self.verify()
        self.assertEqual(0, result.code, result.output)
        self.assertEqual({"FOUND": ["alpha", "beta"]}, self.groups(result.output, "COPILOT CLI"))
        with mock.patch.object(tempfile, "tempdir", str(temporary)):
            judged = private_folder.temporary_directory()
        self.assertTrue(all(call[1].parent == judged for call in self.runtimes.calls))

    @unittest.skipIf(sys.platform == "win32", "Windows mode bits say nothing about who may write a folder")
    def test_a_working_directory_in_a_temporary_directory_another_account_could_rename_is_refused_before_it_is_made(
        self,
    ) -> None:
        # Each runtime reads project skills from verify's working directory, so another account that could rename a
        # folder above it could swap in skills of its own for verify to count.
        shared = self.root / "shared"
        own = shared / "u" / "tmp"
        own.mkdir(parents=True)
        shared.chmod(0o777)
        self.addCleanup(shared.chmod, 0o755)
        self.answer()
        with mock.patch.object(tempfile, "tempdir", str(own)):
            result = self.verify()
        self.assertEqual(1, result.code, result.output)
        self.assertEqual([], self.runtimes.calls)
        self.assertIn(
            f"a folder made in the temporary directory {own.resolve()} could be replaced by another account: its "
            f"ancestor {shared.resolve()} can be written by users other than its owner and is not sticky (mode 777)",
            result.output,
        )
        self.assertEqual([], list(own.iterdir()), "no working directory was made there")

    def test_a_working_directory_git_cannot_make_a_repository_of_its_own_stops_verify_before_any_listing(self) -> None:
        self.answer()
        failure = GitError("git init failed:\nfatal: cannot make it\n", returncode=128)
        with mock.patch.object(search_boundary, "bound_search", side_effect=failure) as bound:
            result = self.verify()
        self.assertEqual(1, result.code, result.output)
        self.assertEqual([], self.runtimes.calls)
        [(workdir, *_)] = [call.args for call in bound.call_args_list]
        self.assertFalse(workdir.exists())
        self.assertIn(
            f"ERROR: Git could not make verify's working directory {forward(workdir)} a repository of its own: "
            "git init failed: fatal: cannot make it\n"
            "Verify lists skills only from such a directory, so that no project skill in a folder above it stands in "
            "for an adapter. Put right what Git reports, then rerun verify.\n",
            result.output,
        )

    def test_a_missing_disabled_or_shadowed_adapter_fails_and_names_the_runtime_documentation(self) -> None:
        other = "C:/Profiles/YourName/.codex/skills/alpha"
        self.answer(
            codex=[("alpha", self.adapter("alpha"), True), ("alpha", other, True)],
            copilot=[("beta", self.adapter("beta"), False)],
        )
        result = self.verify()
        self.assertEqual(1, result.code, result.output)
        self.assertEqual(
            {"SHADOWED": [f"alpha (also {other})"], "NOT FOUND": ["beta"]}, self.groups(result.output, "CODEX CLI")
        )
        self.assertEqual(
            {"NOT FOUND": ["alpha"], "DISABLED": ["beta (turned off in the runtime's settings)"]},
            self.groups(result.output, "COPILOT CLI"),
        )
        self.assertTrue(
            result.output.endswith(
                "Verification failed for Codex CLI and Copilot CLI.\n"
                "See docs/codex-support.md and docs/copilot-support.md.\n\n"
            ),
            result.output,
        )

    def test_an_adapter_codex_could_not_load_is_not_found_with_its_reason(self) -> None:
        self.answer(codex=[("alpha", self.adapter("alpha"), True)])
        refusal = {"path": f"{self.adapter('beta')}/SKILL.md", "message": "invalid YAML: mapping values"}
        other = {"path": "C:/elsewhere/gamma/SKILL.md", "message": "not ours"}
        self.runtimes.answers["codex"] = [
            codex_answer(("alpha", f"{self.adapter('alpha')}/SKILL.md", True), errors=[refusal, other])
        ]
        result = self.verify()
        self.assertEqual(1, result.code, result.output)
        self.assertEqual(
            {"FOUND": ["alpha"], "NOT FOUND": ["beta (could not load it: invalid YAML: mapping values)"]},
            self.groups(result.output, "CODEX CLI"),
        )

    def test_a_user_only_adapter_codex_offers_the_model_is_exposed_and_fails(self) -> None:
        self.make_skill("gamma", "Gamma", user_only=True)
        self.deploy_ok("--all")
        everything = [(name, self.adapter(name), True) for name in ("alpha", "beta", "gamma")]
        self.answer(codex=everything, copilot=everything)
        offered = [(name, f"{self.adapter(name)}/SKILL.md") for name in ("alpha", "beta", "gamma")]
        self.runtimes.answers["codex-catalog"] = [catalog_answer(*offered)]
        result = self.verify()
        self.assertEqual(1, result.code, result.output)
        self.assertEqual(
            {
                "EXPOSED": [
                    "gamma (Codex offers it to the model, though only the user starts it; check its agents/openai.yaml)"
                ],
                "FOUND": ["alpha", "beta"],
            },
            self.groups(result.output, "CODEX CLI"),
        )
        self.assertEqual({"FOUND": ["alpha", "beta", "gamma"]}, self.groups(result.output, "COPILOT CLI"))

        # Kept out of the model's catalog, as its agents/openai.yaml asks, it passes; a same-named skill elsewhere
        # in the catalog is not the adapter.
        self.runtimes.answers["codex-catalog"] = [
            catalog_answer(*offered[:2], ("gamma", "C:/elsewhere/skills/gamma/SKILL.md"))
        ]
        result = self.verify()
        self.assertEqual(0, result.code, result.output)
        self.assertEqual({"FOUND": ["alpha", "beta", "gamma"]}, self.groups(result.output, "CODEX CLI"))
        catalog_calls = [call for call in self.runtimes.calls if call[0][1:] == list(discovery.CODEX_CATALOG)]
        self.assertEqual(2, len(catalog_calls))

    def test_an_adapter_the_model_may_start_that_codex_leaves_out_of_its_catalog_is_omitted_and_fails(self) -> None:
        # Codex's skills budget leaves the skills past it out of the model's catalog, though it still lists them; a
        # same-named skill elsewhere in the catalog is not the adapter.
        self.answer()
        for catalog in (
            [("alpha", f"{self.adapter('alpha')}/SKILL.md"), SYSTEM_SKILL],
            [("alpha", f"{self.adapter('alpha')}/SKILL.md"), ("beta", "C:/elsewhere/skills/beta/SKILL.md")],
        ):
            with self.subTest(catalog=catalog):
                self.runtimes.answers["codex-catalog"] = [catalog_answer(*catalog)]
                result = self.verify()
                self.assertEqual(1, result.code, result.output)
                self.assertEqual(
                    {"OMITTED": [f"beta ({OMITTED_DETAIL})"], "FOUND": ["alpha"]},
                    self.groups(result.output, "CODEX CLI"),
                )
                self.assertEqual({"FOUND": ["alpha", "beta"]}, self.groups(result.output, "COPILOT CLI"))
                self.assertIn("Verification failed for Codex CLI.\nSee docs/codex-support.md.\n", result.output)

    def test_codex_reports_each_action_in_its_order_with_its_detail(self) -> None:
        # The report's labels, their order, and their details are what a reader of verify's output meets.
        for name in ("delta", "epsilon", "zeta"):
            self.make_skill(name, name.title())
        self.make_skill("gamma", "Gamma", user_only=True)
        self.deploy_ok("--all")
        other = "C:/Profiles/YourName/.codex/skills/delta"
        listed = [
            ("beta", self.adapter("beta"), False),
            ("delta", self.adapter("delta"), True),
            ("delta", other, True),
            *((name, self.adapter(name), True) for name in ("epsilon", "gamma", "zeta")),
        ]
        self.answer(codex=listed)
        offered = [(name, f"{self.adapter(name)}/SKILL.md") for name in ("gamma", "zeta")]
        self.runtimes.answers["codex-catalog"] = [catalog_answer(*offered, SYSTEM_SKILL)]
        result = self.verify()
        self.assertEqual(1, result.code, result.output)
        start = result.output.index("=== CODEX CLI ===")
        section = result.output[start : result.output.index("=== COPILOT CLI ===")]
        self.assertEqual(
            "=== CODEX CLI === "
            "NOT FOUND (1): alpha "
            "DISABLED (1): beta (turned off in the runtime's settings) "
            f"SHADOWED (1): delta (also {other}) "
            f"EXPOSED (1): gamma ({EXPOSED_DETAIL}) "
            f"OMITTED (1): epsilon ({OMITTED_DETAIL}) "
            "FOUND (1): zeta",
            " ".join(section.split()),
        )

    def test_codex_reads_the_catalog_with_no_user_only_adapter_deployed(self) -> None:
        self.answer()
        result = self.verify()
        self.assertEqual(0, result.code, result.output)
        catalog_calls = [call for call in self.runtimes.calls if call[0][1:] == list(discovery.CODEX_CATALOG)]
        self.assertEqual(1, len(catalog_calls))

    def test_a_codex_catalog_naming_no_skill_or_in_another_shape_fails_codex_as_the_catalog_probe(self) -> None:
        # Read as an empty catalog, either would pass the user-only adapter as kept out of the model's catalog.
        self.make_skill("gamma", "Gamma", user_only=True)
        self.deploy_ok("--all")
        everything = [(name, self.adapter(name), True) for name in ("alpha", "beta", "gamma")]
        self.answer(codex=everything, copilot=everything)
        offered = catalog_answer(*((name, f"{self.adapter(name)}/SKILL.md") for name in ("alpha", "beta", "gamma")))
        for catalog, reason in (
            ("[]", "its prompt input has no skills message, which lists them under ### Available skills"),
            (
                offered.replace("(file: ", "(path: "),
                "its prompt input lists a skill in a shape this reader does not know: - alpha",
            ),
        ):
            with self.subTest(reason=reason):
                self.runtimes.answers["codex-catalog"] = [catalog]
                result = self.verify()
                self.assertEqual(1, result.code, result.output)
                self.assertIn(
                    "\n=== CODEX CLI ===\n\nListed its skills, but cannot read which ones it offers the model "
                    f"(codex debug prompt-input): {reason}",
                    result.output,
                )
                self.assertNotIn("FOUND (", result.output.split("=== COPILOT CLI ===")[0])

    def test_a_codex_catalog_that_cannot_be_read_fails_codex_naming_that_probe_not_the_listing(self) -> None:
        self.make_skill("gamma", "Gamma", user_only=True)
        self.deploy_ok("--all")
        everything = [(name, self.adapter(name), True) for name in ("alpha", "beta", "gamma")]
        self.answer(codex=everything, copilot=everything)
        self.runtimes.answers["codex-catalog"] = ListingError("it failed with exit code 1")
        result = self.verify()
        self.assertEqual(1, result.code, result.output)
        self.assertIn(
            "\n=== CODEX CLI ===\n\nListed its skills, but cannot read which ones it offers the model "
            "(codex debug prompt-input): it failed with exit code 1\n\n",
            result.output,
        )
        self.assertNotIn("Cannot list its skills", result.output)
        self.assertEqual({"FOUND": ["alpha", "beta", "gamma"]}, self.groups(result.output, "COPILOT CLI"))
        self.assertIn("Verification failed for Codex CLI.\nSee docs/codex-support.md.\n", result.output)

    def test_a_user_only_marker_whose_stat_fails_fails_codex_rather_than_passing_the_adapter_as_one_the_model_starts(
        self,
    ) -> None:
        # Read as no marker, gamma would pass as an adapter the model may start, which Codex offers it.
        self.make_skill("gamma", "Gamma", user_only=True)
        self.deploy_ok("--all")
        everything = [(name, self.adapter(name), True) for name in ("alpha", "beta", "gamma")]
        self.answer(codex=everything, copilot=everything)
        marker = self.agents_dir / "gamma" / CODEX_METADATA
        with stat_failing_at(marker):
            result = self.verify()
        self.assertEqual(1, result.code, result.output)
        self.assertIn(
            "\n=== CODEX CLI ===\n\nListed its skills, but cannot read which adapters only the user starts, from their "
            f"{CODEX_METADATA}: {forward(marker)}: Access is denied\n\n",
            result.output,
        )
        self.assertEqual({"FOUND": ["alpha", "beta", "gamma"]}, self.groups(result.output, "COPILOT CLI"))
        self.assertIn("Verification failed for Codex CLI.\nSee docs/codex-support.md.\n", result.output)

    def test_a_codex_listing_that_fails_with_a_user_only_adapter_deployed_names_the_listing_and_skips_the_catalog(
        self,
    ) -> None:
        self.make_skill("gamma", "Gamma", user_only=True)
        self.deploy_ok("--all")
        everything = [(name, self.adapter(name), True) for name in ("alpha", "beta", "gamma")]
        self.answer(codex=everything, copilot=everything)
        self.runtimes.answers["codex"] = ListingError("it exited before answering with exit code 1")
        self.runtimes.answers["codex-catalog"] = [catalog_answer()]
        result = self.verify()
        self.assertEqual(1, result.code, result.output)
        self.assertIn(
            "\n=== CODEX CLI ===\n\nCannot list its skills: it exited before answering with exit code 1\n\n",
            result.output,
        )
        self.assertNotIn("prompt-input", result.output)
        catalog_calls = [call for call in self.runtimes.calls if call[0][1:] == ["debug", "prompt-input"]]
        self.assertEqual([], catalog_calls)
        self.assertIn("Verification failed for Codex CLI.\nSee docs/codex-support.md.\n", result.output)

    def test_copilot_listing_another_copy_in_place_of_the_adapter_is_shadowed(self) -> None:
        personal = forward(self.home / ".copilot" / "skills" / "alpha")
        # Windows compares a listed directory with the adapter's without regard to case, as NTFS names it.
        beta = self.adapter("beta").upper() if platform_support.WINDOWS else self.adapter("beta")
        self.answer(copilot=[("alpha", personal, True), ("beta", beta, True)])
        result = self.verify()
        self.assertEqual(1, result.code, result.output)
        self.assertEqual(
            {"SHADOWED": [f"alpha (also {personal})"], "FOUND": ["beta"]}, self.groups(result.output, "COPILOT CLI")
        )
        self.assertIn("Verification failed for Copilot CLI.\nSee docs/copilot-support.md.\n", result.output)

    def copilot_home_note(self, copilot_home: Path) -> str:
        return (
            f"COPILOT_HOME is set to {forward(copilot_home)}, so GitHub Copilot CLI reads personal skills from "
            f"{forward(copilot_home / 'skills')} and not from {forward(self.agents_dir)}, where the runtime adapters "
            f"are. To use these skills in Copilot, unset COPILOT_HOME or set it to {forward(self.home / '.copilot')}; "
            'see "Copilot\'s configuration directory" in docs/copilot-support.md.'
        )

    def test_copilot_listing_no_adapter_with_copilot_home_set_names_it_and_what_to_do(self) -> None:
        copilot_home = self.root / "copilot home"
        self.answer(copilot=[("gamma", forward(copilot_home / "skills" / "gamma"), True)])
        with mock.patch.dict(os.environ, {"COPILOT_HOME": str(copilot_home)}):
            result = self.verify()
        self.assertEqual(1, result.code, result.output)
        self.assertEqual({"NOT FOUND": ["alpha", "beta"]}, self.groups(result.output, "COPILOT CLI"))
        self.assertIn(self.copilot_home_note(copilot_home), " ".join(result.output.split()))
        self.assertLess(result.output.index("COPILOT_HOME is set"), result.output.index("Verification failed for"))
        # Copilot itself ran with the variable, which is why it listed none of the adapters.
        copilot_call = next(call for call in self.runtimes.calls if call[0][0] == EXECUTABLES["copilot"])
        self.assertEqual(str(copilot_home), copilot_call[2]["COPILOT_HOME"])

    def test_copilot_home_is_named_when_copilot_lists_a_same_named_skill_in_place_of_any_adapter(self) -> None:
        # With COPILOT_HOME set, a same-named skill under it is the copy Copilot lists, so the adapter is SHADOWED
        # though Copilot read none of the adapters; the note explains every mix of SHADOWED and NOT FOUND lines.
        copilot_home = self.root / "copilot home"
        alpha = forward(copilot_home / "skills" / "alpha")
        beta = forward(copilot_home / "skills" / "beta")
        for copilot, expected in (
            ([("alpha", alpha, True)], {"SHADOWED": [f"alpha (also {alpha})"], "NOT FOUND": ["beta"]}),
            (
                [("alpha", alpha, True), ("beta", beta, True)],
                {"SHADOWED": [f"alpha (also {alpha})", f"beta (also {beta})"]},
            ),
        ):
            with self.subTest(copilot=copilot), mock.patch.dict(os.environ, {"COPILOT_HOME": str(copilot_home)}):
                self.answer(copilot=copilot)
                result = self.verify()
                self.assertEqual(1, result.code, result.output)
                self.assertEqual(expected, self.groups(result.output, "COPILOT CLI"))
                self.assertIn(self.copilot_home_note(copilot_home), " ".join(result.output.split()))

    def test_copilot_home_is_not_named_when_copilot_lists_any_adapter_among_other_lines(self) -> None:
        copilot_home = self.root / "copilot home"
        alpha = forward(copilot_home / "skills" / "alpha")
        for copilot, expected in (
            (
                [("alpha", alpha, True), ("beta", self.adapter("beta"), True)],
                {"SHADOWED": [f"alpha (also {alpha})"], "FOUND": ["beta"]},
            ),
            (
                [("beta", self.adapter("beta"), False)],
                {"NOT FOUND": ["alpha"], "DISABLED": ["beta (turned off in the runtime's settings)"]},
            ),
            (
                [("alpha", alpha, True), ("beta", self.adapter("beta"), False)],
                {"SHADOWED": [f"alpha (also {alpha})"], "DISABLED": ["beta (turned off in the runtime's settings)"]},
            ),
        ):
            with self.subTest(copilot=copilot), mock.patch.dict(os.environ, {"COPILOT_HOME": str(copilot_home)}):
                self.answer(copilot=copilot)
                result = self.verify()
                self.assertEqual(1, result.code, result.output)
                self.assertEqual(expected, self.groups(result.output, "COPILOT CLI"))
                self.assertNotIn("COPILOT_HOME is set", result.output)

    def test_copilot_home_is_named_only_when_it_is_set_and_copilot_lists_no_adapter(self) -> None:
        copilot_home = self.root / "copilot home"
        for environment, copilot in (
            ({}, []),
            ({"COPILOT_HOME": ""}, []),
            ({"COPILOT_HOME": str(copilot_home)}, [("alpha", self.adapter("alpha"), True)]),
            ({"COPILOT_HOME": str(self.home / ".copilot")}, []),
        ):
            with self.subTest(environment=environment, copilot=copilot), mock.patch.dict(os.environ, environment):
                if not environment:
                    os.environ.pop("COPILOT_HOME", None)
                self.answer(copilot=copilot)
                self.assertNotIn("COPILOT_HOME is set", self.verify().output)

    def test_a_runtime_listing_the_adapters_under_another_spelling_of_the_home_finds_them(self) -> None:
        # Copilot CLI lists a profile folder by its 8.3 short name on some machines (RUNNER~1 for
        # runneradmin). A junction is the same directory under another name, which a textual comparison misses.
        alias = self.home.parent / "Alias Of Home"
        make_directory_link(alias, self.home)
        try:
            through_alias = [(name, forward(alias / ".agents" / "skills" / name), True) for name in ("alpha", "beta")]
            self.answer(copilot=through_alias)
            result = self.verify()
        finally:
            remove_directory_link(alias)
        self.assertEqual(0, result.code, result.output)
        self.assertEqual({"FOUND": ["alpha", "beta"]}, self.groups(result.output, "COPILOT CLI"))

    def test_a_skill_kept_for_a_preserved_skill_is_still_found_by_both_runtimes(self) -> None:
        self.make_skill("alpha", "Alpha", skill_deps=["beta"])
        self.deploy_ok("--all")
        self.append(self.skills_dir / "alpha" / "SKILL.md", "\nUser change\n")
        self.deploy_ok(stdin="none\n")
        self.answer()
        result = self.verify()
        self.assertEqual(0, result.code, result.output)
        self.assertIn(f"Adapters: 2 in {forward(self.agents_dir)}\n", result.output)
        for runtime in ("CODEX CLI", "COPILOT CLI"):
            self.assertEqual({"FOUND": ["alpha", "beta"]}, self.groups(result.output, runtime))

    def test_a_runtime_that_is_not_installed_is_skipped(self) -> None:
        del self.installed["codex"]
        self.answer()
        result = self.verify()
        self.assertEqual(0, result.code, result.output)
        self.assertIn("\n=== CODEX CLI ===\n\nNot installed; skipped.\n\n", result.output)
        self.assertEqual({"FOUND": ["alpha", "beta"]}, self.groups(result.output, "COPILOT CLI"))
        self.assertTrue(result.output.endswith("Verified: Copilot CLI finds every adapter.\n\n"), result.output)
        self.assertEqual(1, len(self.runtimes.calls))

    def test_a_runtime_older_than_its_floor_is_outdated_not_started_and_fails(self) -> None:
        # Copilot CLI before 1.0.88 and Codex CLI before 0.88.0 cannot give the listing verify reads.
        self.answer()
        self.versions["copilot"] = "GitHub Copilot CLI 1.0.87.\n"
        result = self.verify()
        self.assertEqual(1, result.code, result.output)
        self.assertIn(
            "\n=== COPILOT CLI ===\n\n"
            "OUTDATED: Copilot CLI 1.0.87 is older than 1.0.88, the oldest version verify can read. "
            "Update it, then rerun.\n\n",
            result.output,
        )
        self.assertEqual({"FOUND": ["alpha", "beta"]}, self.groups(result.output, "CODEX CLI"))
        self.assertEqual(
            [discovery.listing_command("codex", EXECUTABLES["codex"]), discovery.catalog_command(EXECUTABLES["codex"])],
            [call[0] for call in self.runtimes.calls],
        )
        self.assertTrue(
            result.output.endswith("Verification failed for Copilot CLI.\nSee docs/copilot-support.md.\n\n"),
            result.output,
        )

        self.runtimes.calls.clear()
        self.versions.update(codex="codex-cli 0.87.0\n", copilot="GitHub Copilot CLI 1.0.88.\n")
        result = self.verify()
        self.assertEqual(1, result.code, result.output)
        self.assertIn(
            "\n=== CODEX CLI ===\n\n"
            "OUTDATED: Codex CLI 0.87.0 is older than 0.88.0, the oldest version verify can read. "
            "Update it, then rerun.\n\n",
            result.output,
        )
        self.assertEqual({"FOUND": ["alpha", "beta"]}, self.groups(result.output, "COPILOT CLI"))
        self.assertEqual([EXECUTABLES["copilot"]], [call[0][0] for call in self.runtimes.calls])

    def test_a_runtime_at_its_floor_is_listed(self) -> None:
        self.answer()
        self.versions.update(codex="codex-cli 0.88.0\n", copilot="GitHub Copilot CLI 1.0.88.\n")
        result = self.verify()
        self.assertEqual(0, result.code, result.output)
        # Each runtime's listing, and Codex's catalog.
        self.assertEqual(3, len(self.runtimes.calls))

    def test_a_runtime_whose_version_cannot_be_read_is_unusable_and_not_listed(self) -> None:
        # A version that cannot be read is no evidence the floor is met, so verify reports what the probe did, as
        # check does, counts the runtime as failed, and still checks the other.
        self.answer()
        self.versions.update(copilot="no version here\n")
        result = self.verify()
        self.assertEqual(1, result.code, result.output)
        self.assertIn(
            f"\n=== COPILOT CLI ===\n\nUNUSABLE: Copilot CLI {EXECUTABLES['copilot']}: version probe printed no "
            "version, only: no version here; needs 1.0.88 or newer. Put right what it names, then rerun.\n\n",
            result.output,
        )
        self.assertEqual({"FOUND": ["alpha", "beta"]}, self.groups(result.output, "CODEX CLI"))
        # Codex's listing and its catalog, and no Copilot listing.
        self.assertEqual([EXECUTABLES["codex"]] * 2, [call[0][0] for call in self.runtimes.calls])
        self.assertIn("Verification failed for Copilot CLI.\nSee docs/copilot-support.md.\n", result.output)

    def test_a_runtime_whose_version_probe_cannot_start_is_unusable_and_the_other_is_still_checked(self) -> None:
        self.answer()
        self.unstartable.add("codex")
        result = self.verify()
        self.assertEqual(1, result.code, result.output)
        self.assertIn(
            f"\n=== CODEX CLI ===\n\nUNUSABLE: Codex CLI {EXECUTABLES['codex']}: version probe could not start it: "
            "Exec format error. Put right what it names, then rerun.\n\n",
            result.output,
        )
        self.assertEqual({"FOUND": ["alpha", "beta"]}, self.groups(result.output, "COPILOT CLI"))
        self.assertIn("Verification failed for Codex CLI.\nSee docs/codex-support.md.\n", result.output)

    def test_nothing_verified_is_a_failure(self) -> None:
        self.installed.clear()
        result = self.verify()
        self.assertEqual(1, result.code, result.output)
        self.assertTrue(
            result.output.endswith("Neither Codex CLI nor Copilot CLI is installed, so nothing was verified.\n\n"),
            result.output,
        )

    def test_nothing_verified_names_every_runtime_verify_lists(self) -> None:
        self.installed.clear()
        with (
            mock.patch.object(discovery, "RUNTIMES", (*discovery.RUNTIMES, "example")),
            mock.patch.dict(discovery.LABELS, {"example": "Example CLI"}),
            mock.patch.dict(tools.VERIFY_TOOLS, {"example": tools.VERIFY_TOOLS["codex"]}),
        ):
            result = self.verify()
        self.assertIn(
            "Neither Codex CLI nor Copilot CLI nor Example CLI is installed, so nothing was verified.", result.output
        )

    def test_a_runtime_that_cannot_list_its_skills_fails_and_the_other_is_still_checked(self) -> None:
        self.answer()
        self.runtimes.answers["codex"] = ListingError("no answer within 120 seconds")
        result = self.verify()
        self.assertEqual(1, result.code, result.output)
        self.assertIn("\n=== CODEX CLI ===\n\nCannot list its skills: no answer within 120 seconds\n\n", result.output)
        self.assertEqual({"FOUND": ["alpha", "beta"]}, self.groups(result.output, "COPILOT CLI"))
        self.assertIn("Verification failed for Codex CLI.\nSee docs/codex-support.md.\n", result.output)

    def test_a_codex_answer_json_reader_refuses_is_reported_as_refused_not_as_no_answer(self) -> None:
        self.answer()
        self.runtimes.answers["codex"] = ['{"id": 1, "id": 1, "result": {"data": []}}']
        result = self.verify()
        self.assertEqual(1, result.code, result.output)
        self.assertIn(
            "\n=== CODEX CLI ===\n\nCannot list its skills: its skills/list answer was refused: the JSON repeats the "
            "key 'id' in one object\n\n",
            result.output,
        )

    def test_adapters_of_every_deployed_source_are_checked(self) -> None:
        data = self.manifest()
        adapter = data["sources"]["test/skills"]["wrappers"]["alpha"]
        data["sources"]["test/other"] = {"wrappers": {"other-alpha": adapter}}
        self.write_manifest(data)
        self.answer()
        result = self.verify()
        self.assertEqual(1, result.code, result.output)
        self.assertEqual(["other-alpha"], self.groups(result.output, "CODEX CLI")["NOT FOUND"])

    def test_adapters_are_read_from_a_manifest_another_deployment_is_replacing(self) -> None:
        # verify takes no lock, so on Windows its read may meet a deployment's replace: the open refused, or the name
        # hidden, for a moment. It waits that out and checks every adapter, never reporting none deployed.
        for hidden, refused in ((1, 0), (0, 2)):
            with self.subTest(hidden=hidden, refused=refused):
                self.answer()
                with meeting_a_replace(self.manifest_file, hidden=hidden, refused=refused) as events:
                    result = self.verify()
                self.assertEqual(0, result.code, result.output)
                self.assertIn("Verified: Codex CLI and Copilot CLI find every adapter.", result.output)
                self.assertEqual(["absent"] * hidden + ["present"] + ["refused"] * refused + ["read"], events)

    def test_without_deployed_adapters_nothing_is_listed(self) -> None:
        self.manifest_file.unlink()
        result = self.verify()
        self.assertEqual(1, result.code, result.output)
        self.assertIn(
            f"ERROR: No runtime adapters are deployed in {forward(self.agents_dir)}.\n"
            f"Deploy first with '{DEPLOY_COMMAND}'.\n",
            result.output,
        )
        self.assertEqual([], self.runtimes.calls)

    def test_a_file_in_the_place_of_a_managed_folder_is_named_and_not_read_as_nothing_deployed(self) -> None:
        # A deployment refuses the file too, so "Deploy first" would send the user to a command that refuses.
        skills = self.manifest_file.parent
        shutil.rmtree(skills)
        skills.write_text("text of the user's\n", encoding="utf-8")
        result = self.verify()
        self.assertEqual(1, result.code, result.output)
        self.assertIn(f"ERROR: Deployment path component is not a directory: {forward(skills)}\n", result.output)
        self.assertNotIn("Deploy first", result.output)
        self.assertEqual([], self.runtimes.calls)

    def test_help_describes_the_command_without_running_it(self) -> None:
        result = self.verify("--help")
        self.assertEqual(0, result.code, result.output)
        self.assertIn("No model is started; nothing is changed.", result.output)
        self.assertEqual([], self.runtimes.calls)
        self.assertEqual(2, self.verify("--extra").code)
