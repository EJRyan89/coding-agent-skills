from __future__ import annotations

import errno
import json
import os
import re
import subprocess
import sys
import time
import unittest
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))

import dashboard_items
import dashboard_pipeline as tp
import json_reader
import update_pr_dashboard
from dashboard_items import (
    ITEMS_END_MARKER,
    ITEMS_START_MARKER,
    LINK_LIMIT,
    STATUS_LIMIT,
    TEXT_LIMIT,
    ItemError,
    empty_items,
    validate_items_file,
)
from github_client import GitHubError
from review_config import load_config
from review_io import ResourceLock
from test_dashboard_pipeline import END, LINKABLE, START, TrackerPipelineFixture, page, pull_node
from update_pr_dashboard import tracker_lock

SCRIPT_DIRECTORY = Path(__file__).resolve().parent
FIRST_DAY = datetime(2026, 12, 30, 9, 30, tzinfo=UTC)


class ItemsFixture(TrackerPipelineFixture):
    """A dashboard whose items are added a day apart, so a test can tell when each was added and last changed."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.days = 0
        self.services.now = self.now

    def now(self) -> datetime:
        return FIRST_DAY + timedelta(days=self.days)

    @property
    def store(self) -> Path:
        return self.config_path.parent / "items.json"

    def item(self, *arguments: str) -> list[str]:
        """The lines an item command that succeeds prints."""
        code, out, err = self.run_main("item", *arguments)
        self.assertEqual((0, ""), (code, err), out)
        return out.splitlines()

    def refused(self, *arguments: str) -> str:
        """The reason an item command that changes nothing gives, on its one line."""
        before = self.files()
        code, out, err = self.run_main("item", *arguments)
        self.assertEqual((1, "", 1), (code, err, len(out.splitlines())), out)
        self.assertEqual(before, self.files())
        return out.removeprefix("FAILED ").rstrip("\n")

    def files(self) -> dict[Path, bytes | None]:
        """Every file and folder under the root but the input the tests collect into."""
        return {
            path: path.read_bytes() if path.is_file() else None
            for path in self.root.rglob("*")
            if self.input.parent not in (path, *path.parents)
        }

    def items(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = json_reader.loads(self.store.read_text(encoding="utf-8"))["items"]
        return items

    def texts(self) -> list[str]:
        return [item["text"] for item in self.items()]

    def shown(self) -> str:
        """The owned section of the dashboard, its line endings read as line feeds."""
        content = self.dashboard.read_bytes().decode("utf-8").replace("\r\n", "\n")
        self.assertEqual((1, 1), (content.count(START), content.count(END)), content)
        return content[content.index(START) + len(START) : content.index(END)]

    def block(self) -> str:
        """What the items' two marker lines hold."""
        shown = self.shown()
        self.assertEqual((1, 1), (shown.count(ITEMS_START_MARKER), shown.count(ITEMS_END_MARKER)), shown)
        return shown[shown.index(ITEMS_START_MARKER) + len(ITEMS_START_MARKER) : shown.index(ITEMS_END_MARKER)]

    def collect(self, *scope: str) -> None:
        self.serve_default_pages()
        code, out, err = self.run_main("collect", *scope, "--output", str(self.input))
        self.assertEqual((0, ""), (code, err), out)

    def update(self, *arguments: str) -> tuple[int, str]:
        code, out, err = self.run_main("update", "--input", str(self.input), *arguments)
        self.assertEqual("", err)
        return code, out


class ItemCommandTests(ItemsFixture):
    """Each change the user asks for, and how it shows without a pull request collection."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.collect()
        self.assertEqual(0, self.update()[0])
        self.without_items = self.dashboard.read_bytes()
        self.github.calls.clear()

    def test_an_added_item_shows_above_the_pull_requests_with_nothing_asked_of_github(self) -> None:
        printed = self.item("add", "--link", "https://example.com/notes", "--", "Write the release notes")
        self.assertEqual(["ADDED_ITEM T1", f"WROTE {self.dashboard}"], printed)
        self.assertEqual(
            "\n\n### Tracked Items (1)\n"
            "\n"
            "<details open>\n"
            "<summary>Items you asked to track. Ask to add, change, finish, or remove one.</summary>\n"
            "\n"
            "| Status | Item | ID | Changed |\n"
            "| :--- | :--- | :--- | :--- |\n"
            "| To Do | [Write the release notes](https://example.com/notes) | T1 | 2026-12-30 |\n"
            "\n"
            "</details>\n"
            "\n",
            self.block(),
        )
        block = f"{ITEMS_START_MARKER}{self.block()}{ITEMS_END_MARKER}\n\n"
        written = self.dashboard.read_text(encoding="utf-8")
        self.assertIn(f"{START}\n\n{block}", written)
        self.assertEqual(self.without_items.decode(), written.replace(block, ""), "every other line stays")
        self.assertEqual([], self.github.calls)

    def test_an_update_writes_the_section_an_item_change_wrote(self) -> None:
        self.item("add", "--", "Write the release notes")
        changed = self.dashboard.read_bytes()
        self.assertEqual(0, self.update()[0])
        self.assertEqual(changed, self.dashboard.read_bytes())

    def test_items_are_grouped_by_status_with_finished_ones_folded_away(self) -> None:
        for status, text in (
            ("finished", "Done first"),
            ("waiting on Sam", "Ask Sam"),
            ("to do", "Read the design"),
            ("in progress", "Write notes"),
            ("blocked", "Move the server"),
            ("To  Do", "Call the vendor"),
        ):
            self.item("add", "--status", status, "--", text)
            self.days += 1
        rows = [line for line in self.block().splitlines() if re.search(r"\| T\d+ \|", line)]
        self.assertEqual(
            [
                "| In Progress | Write notes | T4 | 2027-01-02 |",
                "| To Do | Read the design | T3 | 2027-01-01 |",
                "|  | Call the vendor | T6 | 2027-01-04 |",
                "| Blocked | Move the server | T5 | 2027-01-03 |",
                "| Waiting On Sam | Ask Sam | T2 | 2026-12-31 |",
                "| Finished | Done first | T1 | 2026-12-30 |",
            ],
            rows,
        )
        self.assertIn("### Tracked Items (6)\n", self.block())
        self.assertIn(
            "</details>\n\n<details>\n<summary>Finished (1)</summary>\n\n| Status | Item | ID | Changed |\n",
            self.block(),
        )

    def test_with_every_item_finished_the_section_holds_only_the_folded_table(self) -> None:
        self.item("add", "--status", "finished", "--", "Done")
        self.assertNotIn("<details open>", self.block())
        self.assertIn("### Tracked Items (1)\n\n<details>\n<summary>Finished (1)</summary>\n", self.block())

    def test_the_list_gives_each_item_s_fields_and_asks_github_nothing(self) -> None:
        self.assertEqual(["ITEMS 0"], self.item("list"))
        self.item("add", "--link", "https://example.com/a", "--", "Write the release notes")
        self.days += 1
        self.item("add", "--status", "blocked", "--", "Move the server")
        self.item("edit", "--status", "in progress", "--", "T1")
        written = self.files()
        self.assertEqual(
            [
                "ITEM\tT1\tin progress\t2026-12-30T09:30:00Z\t2026-12-31T09:30:00Z\thttps://example.com/a\t"
                "Write the release notes",
                "ITEM\tT2\tblocked\t2026-12-31T09:30:00Z\t2026-12-31T09:30:00Z\t-\tMove the server",
                "ITEMS 2",
            ],
            self.item("list"),
        )
        self.assertEqual(written, self.files())
        self.assertEqual([], self.github.calls)

    def test_an_edit_changes_what_it_names_and_keeps_the_rest(self) -> None:
        self.item("add", "--link", "https://example.com/a", "--", "Write the notes")
        first = self.items()[0]
        for arguments, changes in (
            (("--status", "Finished", "--", "T1"), {"status": "finished"}),
            (("--", "t1", "Write the release notes"), {"text": "Write the release notes"}),
            (("--link", "https://example.com/b", "--", "T1"), {"link": "https://example.com/b"}),
            (("--link", "none", "--", "T1"), {"link": None}),
        ):
            self.days += 1
            with self.subTest(arguments=arguments):
                self.assertEqual(["EDITED_ITEM T1", f"WROTE {self.dashboard}"], self.item("edit", *arguments))
                first = {**first, **changes, "changed": self.now().strftime("%Y-%m-%dT%H:%M:%SZ")}
                self.assertEqual([first], self.items())
        self.assertIn(f"| Finished | Write the release notes | T1 | {self.now().date()} |", self.block())
        self.assertEqual([], self.github.calls)

    def test_an_edit_that_leaves_the_item_as_it_is_keeps_when_it_changed(self) -> None:
        self.item("add", "--", "Write the notes")
        before = self.items()
        self.days += 1
        self.item("edit", "--status", "to do", "--", "T1", "Write the notes")
        self.assertEqual(before, self.items())

    def test_removed_items_are_named_by_their_text_and_their_ids_are_never_given_again(self) -> None:
        for text in ("One", "Two", "Three"):
            self.item("add", "--", text)
        self.assertEqual(
            ["REMOVED_ITEM T3 Three", "REMOVED_ITEM T1 One", f"WROTE {self.dashboard}"],
            self.item("remove", "--", "T3", "T1"),
        )
        self.assertEqual(["Two"], self.texts())
        self.assertEqual("ADDED_ITEM T4", self.item("add", "--", "Four")[0])
        self.item("remove", "--", "T2", "T4")
        self.assertEqual(self.without_items, self.dashboard.read_bytes(), "no item leaves no section")
        self.assertEqual("ADDED_ITEM T5", self.item("add", "--", "Five")[0])
        self.assertEqual([], self.github.calls)

    def test_a_dashboard_no_update_has_written_takes_an_item_and_gives_it_back(self) -> None:
        empty = f"# Mine\n{START}\n{END}\nNotes stay.\n".encode()
        self.dashboard.write_bytes(empty)
        self.item("add", "--", "One")
        self.assertIn("| To Do | One | T1 | 2026-12-30 |", self.block())
        self.item("remove", "--", "T1")
        self.assertEqual(empty, self.dashboard.read_bytes())

    def test_the_last_item_is_removed_from_a_section_whose_blank_lines_the_user_deleted(self) -> None:
        self.item("add", "--", "Read the design")
        for around in ("", "A line of the user's own\n"):
            with self.subTest(around=around):
                block = f"{ITEMS_START_MARKER}{self.block()}{ITEMS_END_MARKER}"
                self.dashboard.write_text(f"{START}\n{around}{block}\n{around}{END}\n", encoding="utf-8")
                self.assertEqual("REMOVED_ITEM", self.item("remove", "--", self.items()[0]["id"])[0].split()[0])
                self.assertEqual(f"{START}\n{around}{around}{END}\n", self.dashboard.read_text(encoding="utf-8"))
                self.item("add", "--", "Read the design")

    def test_a_crlf_dashboard_stays_crlf_and_keeps_every_byte_outside_its_section(self) -> None:
        crlf = self.without_items.replace(b"\n", b"\r\n")
        self.dashboard.write_bytes(crlf)
        self.item("add", "--", "One")
        self.item("edit", "--status", "blocked", "--", "T1")
        written = self.dashboard.read_bytes()
        self.assertEqual(written.count(b"\n"), written.count(b"\r\n"))
        self.assertIn("| Blocked | One | T1 |", self.block())
        self.item("remove", "--", "T1")
        self.assertEqual(crlf, self.dashboard.read_bytes())

    def test_the_skill_names_every_line_the_command_prints(self) -> None:
        printed = {
            re.split(r"[ \t]", line)[0]
            for arguments in (("add", "--", "One"), ("list",), ("edit", "--", "T1", "Two"), ("remove", "--", "T1"))
            for line in self.item(*arguments)
        }
        self.assertEqual({"ADDED_ITEM", "ITEM", "ITEMS", "EDITED_ITEM", "REMOVED_ITEM", "WROTE"}, printed)
        skill = (SCRIPT_DIRECTORY.parent / "SKILL.md").read_text(encoding="utf-8")
        for word in sorted(printed):
            with self.subTest(line=word):
                self.assertTrue(f"`{word}`" in skill or f"`{word} <" in skill, word)


class ItemTextTests(ItemsFixture):
    """An item's text, its link, and its status are free text, some of it copied from a page: none of them adds a
    line, a cell, or a marker to the dashboard, or formats itself."""

    SHAPES: ClassVar[dict[str, str]] = {
        "end marker": f"Fix {END} parsing",
        "start marker": f"Fix {START} parsing",
        "items' end marker": f"{ITEMS_END_MARKER}",
        "items' start marker": f"{ITEMS_START_MARKER}",
        "comment opener": "Hide <!-- the rest",
        "pipe": "Split | cells",
        "closed details": "</details> <b>tag</b> &amp;",
        "link": "[click](https://e.com) ![i](x.png)",
        "emphasis": "*bold* _it_ ~~gone~~ # heading",
        "invisible": "One\u202eTwo\u200bThree",
        "leading hyphen": "--link",
    }

    def cells(self) -> list[str]:
        rows = [line for line in self.block().split("\n") if re.search(r"\| T\d+ \|", line)]
        self.assertEqual(1, len(rows), self.block())
        cells = rows[0].split("|")
        self.assertEqual(6, len(cells), rows[0])
        return [cell.strip() for cell in cells[1:-1]]

    def assert_literal(self, cell: str, text: str) -> None:
        self.assertEqual([], [character for character in cell if character in "<>[]()*_~`\\|!\u202e\u200b"], cell)
        for word in re.findall(r"[A-Za-z]{3,}", text):
            self.assertIn(word, cell)

    def test_an_item_s_text_cannot_change_the_dashboard_s_structure(self) -> None:
        for name, text in self.SHAPES.items():
            with self.subTest(name):
                added = self.item("add", "--", text)[0].split()[1]
                self.assertEqual(text, self.items()[0]["text"])
                _, cell, _, _ = self.cells()
                self.assert_literal(cell, text)
                self.item("edit", "--link", "https://example.com/a", "--", added)
                linked = self.cells()[1]
                self.assertEqual(f"[{cell}](https://example.com/a)", linked)
                self.item("remove", "--", added)

    def test_an_item_s_status_cannot_change_the_dashboard_s_structure(self) -> None:
        for name, status in self.SHAPES.items():
            status = status[:STATUS_LIMIT].strip()
            with self.subTest(name):
                added = self.item("add", f"--status={status}", "--", "One")[0].split()[1]
                cell = self.cells()[0]
                self.assert_literal(cell.casefold(), status.casefold())
                self.item("remove", "--", added)

    def test_a_link_s_delimiters_cannot_end_it(self) -> None:
        self.item("add", "--link", "https://example.com/a_(b)|c[d]<e>", "--", "One")
        self.assertEqual("[One](https://example.com/a_%28b%29%7Cc%5Bd%5D%3Ce%3E)", self.cells()[1])

    def test_an_apostrophe_and_other_plain_punctuation_are_kept(self) -> None:
        text = "Read Sam's design {0,4}, then ask: ready?"
        self.item("add", "--status", "waiting on Sam's reply", "--", text)
        self.assertEqual((text, "waiting on Sam's reply"), (self.items()[0]["text"], self.items()[0]["status"]))
        self.assertTrue(self.item("list")[0].endswith(f"\t{text}"))

    def test_the_most_each_field_holds_is_taken_and_one_more_is_refused(self) -> None:
        link = "https://example.com/"
        self.item(
            "add",
            "--status",
            "s" * STATUS_LIMIT,
            "--link",
            link + "a" * (LINK_LIMIT - len(link)),
            "--",
            "t" * TEXT_LIMIT,
        )
        self.assertEqual((300, 40, 2000), (TEXT_LIMIT, STATUS_LIMIT, LINK_LIMIT))
        for name, arguments, limit in (
            ("text", ("--", "t" * (TEXT_LIMIT + 1)), TEXT_LIMIT),
            ("status", ("--status", "s" * (STATUS_LIMIT + 1), "--", "One"), STATUS_LIMIT),
            ("link", ("--link", link + "a" * (LINK_LIMIT + 1 - len(link)), "--", "One"), LINK_LIMIT),
        ):
            with self.subTest(name):
                reason = self.refused("add", *arguments)
                self.assertIn(f"item's {name} holds {limit + 1} characters; the most it holds is {limit}", reason)

    def test_what_a_shell_changes_inside_double_quotes_is_refused_in_every_field(self) -> None:
        for character in ('"', "\u201c", "`", "$", "\\", "\n", "\t", "\u2028", "\x1b"):
            value = f"https://example.com/a{character}b"
            for name, arguments in (
                ("text", ("--", value)),
                ("status", ("--status", value, "--", "One")),
                ("link", ("--link", value, "--", "One")),
            ):
                with self.subTest(character=character, field=name):
                    self.assertIn(f"An item's {name} must hold no quotes", self.refused("add", *arguments))

    def test_a_blank_text_or_status_and_a_link_that_is_not_https_are_refused(self) -> None:
        for value in ("", "   "):
            with self.subTest(value=value):
                self.assertEqual("An item's text must not be blank", self.refused("add", "--", value))
                self.assertEqual(
                    "An item's status must not be blank", self.refused("add", "--status", value, "--", "One")
                )
        for link in (
            "http://example.com/a",
            "javascript:alert(1)",
            "vscode://file/a",
            "https://user@example.com/a",
            "https://example.com/a b",
            "example.com",
            "/a/b",
            "",
        ):
            with self.subTest(link=link):
                self.assertIn(
                    "An item's link must be an https:// address", self.refused("add", "--link", link, "--", "O")
                )


class RefusedItemChangeTests(ItemsFixture):
    """A change that is refused leaves the items, the dashboard, and the folder the lock would be made in as they
    were."""

    def test_an_id_no_item_has_is_refused_and_removes_none(self) -> None:
        self.item("add", "--", "One")
        for name, arguments, reason in (
            ("edit", ("edit", "--status", "finished", "--", "T2"), "No item T2; list the items for their IDs"),
            ("remove", ("remove", "--", "T1", "T2"), "No item T2; list the items for their IDs"),
            ("no ID", ("remove", "--", "owner/repo#42"), "'owner/repo#42' is not an item's ID, such as T3"),
            ("zero", ("remove", "--", "T0"), "'T0' is not an item's ID, such as T3"),
            ("twice", ("remove", "--", "T1", "t1"), "Item T1 is named more than once"),
            ("no change", ("edit", "--", "T1"), "Name a new text, link, or status for item T1"),
        ):
            with self.subTest(name):
                self.assertEqual(reason, self.refused(*arguments))

    def test_a_dashboard_or_store_the_change_cannot_write_is_refused_before_either_is_written(self) -> None:
        self.item("add", "--", "One")
        for path in (self.dashboard, self.store):
            with self.subTest(path.name):
                path.chmod(0o400)
                try:
                    self.assertEqual(
                        f"{path} is read-only; make it writable for the item change to replace it",
                        self.refused("add", "--", "Two"),
                    )
                finally:
                    path.chmod(0o600)

    def test_a_refused_first_change_leaves_no_file_or_folder(self) -> None:
        # A folder no other fixture wrote to, so the lock's folder is not there yet.
        (self.root / "asked").mkdir()
        self.config_path = self.config_path.replace(self.root / "asked" / "config.json")
        text = self.dashboard.read_text(encoding="utf-8")
        self.dashboard.write_text(text.replace(END, ""), encoding="utf-8")
        self.assertIn("exactly one marker pair", self.refused("add", "--", "One"))
        self.assertEqual([self.config_path], list(self.config_path.parent.iterdir()))

    def test_damaged_item_markers_are_refused_until_an_update_writes_the_section_again(self) -> None:
        self.collect()
        self.item("add", "--", "One")
        whole = self.dashboard.read_text(encoding="utf-8")
        for name, damaged in {
            "no end": whole.replace(f"{ITEMS_END_MARKER}\n", ""),
            "no start": whole.replace(f"{ITEMS_START_MARKER}\n", ""),
            "two starts": whole.replace(ITEMS_START_MARKER, f"{ITEMS_START_MARKER}\n{ITEMS_START_MARKER}"),
            "swapped": whole.replace(ITEMS_START_MARKER, "x")
            .replace(ITEMS_END_MARKER, ITEMS_START_MARKER)
            .replace("x\n", f"{ITEMS_END_MARKER}\n", 1),
        }.items():
            with self.subTest(name):
                self.assertNotEqual(whole, damaged)
                self.dashboard.write_text(damaged, encoding="utf-8")
                self.assertIn(
                    "run an update of the dashboard, which writes its whole section again, before changing an item",
                    self.refused("add", "--", "Two"),
                )
                self.assertEqual(0, self.update()[0])
                self.assertIn("| To Do | One | T1 | 2026-12-30 |", self.block())

    def test_a_marker_line_outside_the_owned_section_is_the_user_s_own(self) -> None:
        notes = f"\n{ITEMS_START_MARKER}\nmine\n"
        self.dashboard.write_text(self.dashboard.read_text(encoding="utf-8") + notes, encoding="utf-8")
        self.item("add", "--", "One")
        self.item("remove", "--", "T1")
        self.assertTrue(self.dashboard.read_text(encoding="utf-8").endswith(f"Notes stay.\n{notes}"))

    def test_an_items_file_that_cannot_be_read_stops_every_command_before_github_is_asked(self) -> None:
        self.collect()
        self.configure(login=None)
        self.github.calls.clear()
        configuration = self.config_path.read_bytes()
        for name, content, reason in (
            ("not JSON", b"{", f"Cannot read valid JSON from {self.store}"),
            ("another version", b'{"schema_version": 2, "next_id": 1, "items": []}', "items.schema_version"),
            (
                "a configuration",
                configuration,
                f"{self.store} holds a code-review configuration, not tracked items: a configuration sits at the "
                "path of the tracked items; rename that configuration",
            ),
        ):
            self.store.write_bytes(content)
            for arguments in (("add", "--", "One"), ("list",), ("remove", "--", "T1")):
                with self.subTest(name, arguments=arguments):
                    self.assertIn(reason, self.refused(*arguments))
            with self.subTest(name, arguments="update"):
                before = self.files()
                code, out = self.update()
                self.assertEqual(1, code)
                self.assertIn(reason, out)
                self.assertEqual(before, self.files())
        self.assertEqual([], self.github.calls)

    @LINKABLE
    def test_an_items_file_that_is_a_link_to_nothing_is_refused_never_taken_for_no_items(self) -> None:
        self.collect()
        self.github.calls.clear()
        target = self.root / "elsewhere" / "kept"
        self.store.symlink_to(target)
        reason = "a link to a file that is not there; bring the file back, or remove the link"
        for arguments in (("add", "--", "One"), ("list",)):
            with self.subTest(arguments=arguments):
                self.assertIn(reason, self.refused(*arguments))
        code, out = self.update()
        self.assertEqual(1, code)
        self.assertIn(reason, out)
        self.assertEqual(([], False), (self.github.calls, target.parent.exists()))

    @LINKABLE
    def test_an_items_file_reached_through_a_link_is_written_where_the_link_leads(self) -> None:
        self.item("add", "--", "One")
        target = self.root / "elsewhere" / "kept.json"
        target.parent.mkdir()
        self.store.replace(target)
        self.store.symlink_to(target)
        self.item("add", "--", "Two")
        self.assertTrue(self.store.is_symlink())
        self.assertEqual(["One", "Two"], self.texts())

    def test_a_missing_configuration_is_refused_never_read_as_no_items(self) -> None:
        self.item("add", "--", "One")
        self.config_path = self.root / "mistyped.json"
        for arguments in (("list",), ("add", "--", "Two")):
            with self.subTest(arguments=arguments):
                self.assertIn(str(self.config_path), self.refused(*arguments))

    def test_configurations_in_one_folder_keep_items_of_their_own(self) -> None:
        for name, items in (
            ("config.json", "items.json"),
            ("work.json", "work.items.json"),
            ("work.cfg", "work.cfg-items.json"),
            ("work", "work-items.json"),
        ):
            with self.subTest(name):
                self.assertEqual(self.root / items, tp.tracked_items_path(self.root / name))


class KeptItemsTests(ItemsFixture):
    """No update, of any scope and whether it finishes or fails, changes an item."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.item("add", "--link", "https://example.com/a", "--", "One")
        self.item("add", "--status", "finished", "--", "Two")
        self.held = self.store.read_bytes()

    def assert_kept(self) -> None:
        self.assertEqual(self.held, self.store.read_bytes())
        self.assertIn("| To Do | [One](https://example.com/a) | T1 | 2026-12-30 |", self.block())
        self.assertIn("| Finished | Two | T2 | 2026-12-30 |", self.block())

    def test_an_update_of_any_scope_leaves_every_item_as_it_was(self) -> None:
        for scope, excluded in (
            ((), ()),
            (("--repository", "example/two"), ()),
            (("--repository-set", "primary"), ()),
            ((), ("--exclude", "example/one#1")),
        ):
            with self.subTest(scope=scope, excluded=excluded):
                self.collect(*scope)
                self.assertEqual(0, self.update(*excluded)[0])
                self.assert_kept()

    def test_an_update_with_no_pull_request_keeps_the_items(self) -> None:
        self.github.pages = {"example/one": [page([])], "example/two": [page([])]}
        self.assertEqual(0, self.run_main("collect", "--output", str(self.input))[0])
        self.assertEqual(0, self.update()[0])
        self.assert_kept()
        self.assertIn("_No matching open pull requests_", self.shown())

    def test_an_update_whose_github_calls_fail_leaves_every_item_as_it_was(self) -> None:
        before = self.dashboard.read_bytes()
        self.github.failures["example/two"] = ("graphql", "HTTP 502: Bad Gateway")
        self.serve_default_pages()
        self.assertEqual(1, self.run_main("collect", "--output", str(self.input))[0])
        self.github.failures.clear()
        self.collect()
        self.github.change_failure = GitHubError("GitHub could not compare the commits", kind="api")
        code, out = self.update()
        self.assertEqual(1, code, out)
        self.assertIn("PULL_FAILED ", out)
        self.assertEqual(before, self.dashboard.read_bytes())
        self.assert_kept()


class ItemChangesAtOnceTests(ItemsFixture):
    """Two changes at once lose neither, and one that is stopped leaves the earlier items whole."""

    def test_items_added_by_several_processes_at_once_are_all_kept_under_their_own_ids(self) -> None:
        script = [
            sys.executable,
            "-B",
            str(SCRIPT_DIRECTORY / "dashboard_pipeline.py"),
            "--config",
            str(self.config_path),
        ]
        texts = [f"Item {number}" for number in range(4)]
        runs = [
            subprocess.Popen(
                [*script, "item", "add", "--", text],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
            )
            for text in texts
        ]
        for run in runs:
            with run:
                out, _ = run.communicate(timeout=120)
            self.assertEqual(0, run.returncode, out)
        self.assertEqual(texts, sorted(self.texts()))
        self.assertEqual(["T1", "T2", "T3", "T4"], [item["id"] for item in self.items()])
        for text in texts:
            self.assertIn(f" {text} |", self.block())

    def before_the_lock(self, other: Callable[[], object]) -> Any:
        """Runs `other` once, as another session would finish just before this command takes the lock."""
        pending = [other]

        def lock(record: Path) -> ResourceLock:
            taken = tracker_lock(record)
            enter = taken.__enter__

            def entered(_: ResourceLock) -> ResourceLock:
                if pending:
                    pending.pop()()
                return enter()

            self.enterContext(mock.patch.object(ResourceLock, "__enter__", entered))
            return taken

        return mock.patch.object(update_pr_dashboard, "tracker_lock", lock)

    def another_session(self, text: str) -> None:
        """Adds an item as another process would, outside this test's patches."""
        store = json_reader.loads(self.store.read_text(encoding="utf-8")) if self.store.exists() else empty_items()
        changed, _ = dashboard_items.add_item(store, text, status="to do", link=None, now=self.now())
        self.store.write_text(json.dumps(changed), encoding="utf-8")

    def test_a_change_made_before_the_lock_is_taken_is_kept(self) -> None:
        with self.before_the_lock(lambda: self.another_session("Theirs")):
            self.assertEqual("ADDED_ITEM T2", self.item("add", "--", "Mine")[0])
        self.assertEqual(["Theirs", "Mine"], self.texts())
        self.assertIn("| To Do | Theirs | T1 |", self.block())
        self.assertIn("|  | Mine | T2 |", self.block())

    def test_an_item_added_while_an_update_asks_github_shows_once_the_update_ends(self) -> None:
        self.collect()
        with self.before_the_lock(lambda: self.another_session("Theirs")):
            self.assertEqual(0, self.update()[0])
        self.assertIn("| To Do | Theirs | T1 |", self.block())

    def test_a_write_stopped_part_way_leaves_the_earlier_items_whole(self) -> None:
        self.item("add", "--", "One")
        before = self.store.read_bytes(), self.dashboard.read_bytes()
        real = os.fsync

        def stopped(descriptor: int) -> None:
            if any(self.root.glob(f".{self.store.name}.*.tmp")):
                raise KeyboardInterrupt
            real(descriptor)

        with mock.patch("atomic_file.os.fsync", stopped), self.assertRaises(KeyboardInterrupt):
            self.run_main("item", "add", "--", "Two")
        self.assertEqual(before, (self.store.read_bytes(), self.dashboard.read_bytes()))
        self.assertEqual("ADDED_ITEM T2", self.item("add", "--", "Two")[0])

    def test_a_dashboard_that_cannot_be_written_once_the_item_is_saved_says_so_and_the_next_update_shows_it(
        self,
    ) -> None:
        self.collect()
        real = Path.replace

        def refused(path: Path, target: Path) -> Path:
            if Path(target).name == self.dashboard.name:
                raise OSError(errno.EIO, "refused by the test", str(target))
            return real(path, target)

        before = self.dashboard.read_bytes()
        with mock.patch.object(Path, "replace", refused), mock.patch.object(time, "sleep"):
            code, out, _ = self.run_main("item", "add", "--", "One")
        self.assertEqual((1, 1), (code, len(out.splitlines())), out)
        self.assertIn("refused by the test", out)
        self.assertTrue(
            out.endswith(
                f"; the change to the tracked items is already saved in {self.store}, so do not make it again: the "
                "next update of the dashboard shows it\n"
            ),
            out,
        )
        self.assertEqual((before, ["One"]), (self.dashboard.read_bytes(), self.texts()))
        self.assertEqual(0, self.update()[0])
        self.assertIn("| To Do | One | T1 |", self.block())

    def test_an_editor_s_save_while_the_section_is_written_is_kept(self) -> None:
        saved = self.dashboard.read_bytes() + b"Typed meanwhile.\n"
        real, saves = os.fsync, list[int]()

        def staged(descriptor: int) -> None:
            real(descriptor)
            if not saves and any(self.root.glob(f".{self.dashboard.name}.*.tmp")):
                saves.append(self.dashboard.write_bytes(saved))

        with mock.patch("atomic_file.os.fsync", staged):
            self.item("add", "--", "One")
        self.assertEqual(1, len(saves))
        self.assertTrue(self.dashboard.read_bytes().endswith(b"Typed meanwhile.\n"))
        self.assertIn("| To Do | One | T1 |", self.block())

    def test_a_dashboard_saved_at_every_try_is_kept_and_the_change_is_said_to_be_saved_once(self) -> None:
        real, saves = os.fsync, list[bytes]()

        def staged(descriptor: int) -> None:
            real(descriptor)
            if any(self.root.glob(f".{self.dashboard.name}.*.tmp")):
                saves.append(self.dashboard.read_bytes() + b"Typed.\n")
                self.dashboard.write_bytes(saves[-1])

        with mock.patch("atomic_file.os.fsync", staged):
            code, out, _ = self.run_main("item", "add", "--", "One")
        self.assertEqual((1, 3), (code, len(saves)), out)
        self.assertEqual(
            f"FAILED Dashboard {self.dashboard} changed at each of 3 tries to write its section; the change to the "
            f"tracked items is already saved in {self.store}, so do not make it again: the next update of the "
            "dashboard shows it\n",
            out,
        )
        self.assertEqual((saves[-1], ["One"]), (self.dashboard.read_bytes(), self.texts()))


class ItemsFileModeTests(ItemsFixture):
    def test_a_new_items_file_is_its_owner_s_alone_and_a_changed_one_keeps_its_mode(self) -> None:
        self.item("add", "--", "One")
        modes = [self.store.stat().st_mode & 0o777]
        self.store.chmod(0o640)
        self.item("add", "--", "Two")
        modes.append(self.store.stat().st_mode & 0o777)
        if sys.platform != "win32":  # Windows keeps no permission bits but read-only
            self.assertEqual([0o600, 0o640], modes)


class ItemsFileTests(unittest.TestCase):
    """What an items file may hold, whoever wrote it."""

    ITEM: ClassVar[dict[str, Any]] = {
        "id": "T1",
        "text": "One",
        "link": None,
        "status": "to do",
        "added": "2026-12-30T09:30:00Z",
        "changed": "2026-12-31T09:30:00Z",
    }

    def file(self, *items: dict[str, Any], next_id: int = 3) -> dict[str, Any]:
        return {"schema_version": 1, "next_id": next_id, "items": list(items)}

    def test_a_valid_file_is_returned_as_it_is(self) -> None:
        for value in (empty_items(), self.file(self.ITEM, {**self.ITEM, "id": "T2", "link": "https://e.com/a"})):
            self.assertEqual(value, validate_items_file(value))

    def test_each_field_of_the_wrong_kind_is_refused(self) -> None:
        for name, change in {
            "an ID in another form": {"id": "RF-000001"},
            "an ID with a leading zero": {"id": "T01"},
            "a blank text": {"text": " "},
            "a text of two lines": {"text": "One\nTwo"},
            "a text too long": {"text": "t" * (TEXT_LIMIT + 1)},
            "a link that is not https": {"link": "http://example.com/a"},
            "a link too long": {"link": "https://example.com/" + "a" * LINK_LIMIT},
            "a blank status": {"status": ""},
            "a status too long": {"status": "s" * (STATUS_LIMIT + 1)},
            "a time in another form": {"added": "yesterday"},
            "a day the calendar lacks": {"changed": "2026-02-30T00:00:00Z"},
            "an unknown field": {"owner": "x"},
        }.items():
            with self.subTest(name), self.assertRaises(ItemError):
                validate_items_file(self.file({**self.ITEM, **change}))

    def test_an_id_twice_and_a_next_id_already_given_are_refused(self) -> None:
        with self.assertRaisesRegex(ItemError, "T1"):
            validate_items_file(self.file(self.ITEM, self.ITEM))
        with self.assertRaisesRegex(ItemError, "next_id"):
            validate_items_file(self.file({**self.ITEM, "id": "T3"}, next_id=3))


class ExcludeTests(ItemsFixture):
    """`--exclude` leaves a pull request out of one update; `--remove`, its earlier name, still does."""

    def test_either_name_leaves_the_same_row_out(self) -> None:
        self.collect()
        written = set[bytes]()
        for option in ("--exclude", "--remove"):
            with self.subTest(option):
                code, out = self.update(option, "Example/One#1")
                self.assertEqual(0, code, out)
                self.assertNotIn("example/one/pull/1)", self.shown())
                written.add(self.dashboard.read_bytes())
        self.assertEqual(1, len(written))
        self.assertEqual({}, load_config(self.config_path)["dashboard"]["status_overrides"])

    def test_both_names_in_one_update_leave_out_each_pull_request_named(self) -> None:
        self.collect()
        code, out = self.update("--exclude", "example/one#1", "--remove", "example/two#5")
        self.assertEqual((0, f"UPDATED {self.dashboard} rows=2"), (code, out.splitlines()[0]))

    def test_an_excluded_pull_request_the_input_does_not_hold_is_refused_by_that_name(self) -> None:
        self.collect()
        self.github.pages["example/two"] = [page([pull_node(5)])]
        for option in ("--exclude", "--remove"):
            with self.subTest(option):
                code, out = self.update(option, "example/one#4")
                self.assertEqual(1, code)
                self.assertTrue(
                    out.startswith("FAILED Excluded pull request example/one#4 names no collected pull request the "),
                    out,
                )

    def test_a_malformed_or_repeated_key_is_refused_by_the_option_s_name(self) -> None:
        self.collect()
        before = self.dashboard.read_bytes()
        for keys, reason in (
            (("example/one",), "Invalid excluded pull-request identity: 'example/one'"),
            (("example/one#1", "Example/One#1"), "Duplicate excluded pull-request identity: example/one#1"),
        ):
            with self.subTest(keys=keys):
                options = [word for key in keys for word in ("--exclude", key)]
                self.assertEqual((1, f"FAILED {reason}\n"), self.update(*options))
                self.assertEqual(before, self.dashboard.read_bytes())
