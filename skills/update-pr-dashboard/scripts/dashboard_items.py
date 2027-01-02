"""The items the user asks the dashboard to hold, each with a status: what their file holds, the changes the user asks
for, and the block of the dashboard's owned section that shows them.

The user's own list lives in a file of its own, since an update rewrites the tracker record from GitHub's answers. The
block sits between two marker lines of its own inside the owned section, so a change to an item replaces it and leaves
the pull request rows, which cannot be rendered again without GitHub's answers, as they are.

An item's text, its link, and its status may be copied from a page another party wrote. `dashboard_pipeline.py`'s `item`
command is the one way in. It refuses each character a shell would change inside double quotes that still reaches it,
but it cannot see what the shell ran or changed before it started. The block writes each value as literal text, so none
adds a line, a cell, or a marker. `update_pr_dashboard.py` puts the block in the dashboard and holds the lock a change
is made under.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import calendar_date
import whole_number
from atomic_file import replaced_file
from double_quotes import UNSAFE_ARGUMENT, UNSAFE_TEXT
from markdown_literal import markdown_line, navigation_url
from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))

from review_config import ConfigurationError, dashboard_status_heading, dashboard_status_key, validate_config
from review_io import read_json, record_present
from typed_fields import FieldError, FieldReader, describe

ITEMS_SCHEMA_VERSION = 1
# The lines the block lies between, each alone on its line inside the owned section.
ITEMS_START_MARKER = "<!-- code-review-pr-tracker:items:start -->"
ITEMS_END_MARKER = "<!-- code-review-pr-tracker:items:end -->"
STATUS_IN_PROGRESS = "in progress"
STATUS_TO_DO = "to do"
STATUS_FINISHED = "finished"
# The statuses an item has unless the user names one of their own, by the key a status is told apart by.
ITEM_STATUSES = {dashboard_status_key(status): status for status in (STATUS_IN_PROGRESS, STATUS_TO_DO, STATUS_FINISHED)}
# The most characters each field holds: one table row's worth, as GitHub holds a title, a short heading, and an address.
TEXT_LIMIT = 300
STATUS_LIMIT = 40
LINK_LIMIT = 2000
# What the user gives in a link's place to take the link away.
NO_LINK = "none"
# An item's ID, in any case where the user names one. Nine digits is more items than one file holds.
ITEM_ID = re.compile(r"T([1-9][0-9]{0,8})")
ITEM_FIELDS = frozenset({"id", "text", "link", "status", "added", "changed"})
ITEM_COLUMNS = ("Status", "Item", "ID", "Changed")
ITEMS_SUMMARY = "Items you asked to track. Ask to add, change, finish, or remove one."


class ItemError(ValueError):
    pass


class ItemFieldError(FieldError, ItemError):
    """An items file field of the wrong kind."""


READ = FieldReader(ItemFieldError)


def empty_items() -> dict[str, Any]:
    return {"schema_version": ITEMS_SCHEMA_VERSION, "next_id": 1, "items": []}


def validate_items_file(value: Any) -> dict[str, Any]:
    """The items file's value, its items in the order they were added, or an ItemError naming the field at fault."""
    held = READ.json_object(value, "items", required={"schema_version", "next_id", "items"})
    READ.one_of(held["schema_version"], "items.schema_version", (ITEMS_SCHEMA_VERSION,))
    next_id = READ.integer(held["next_id"], "items.next_id", minimum=1)
    given: set[int] = set()
    for index, item in enumerate(READ.array(held["items"], "items.items")):
        number = _validate_item(item, f"items.items[{index}]")
        if number in given:
            raise ItemError(f"Two items have the ID T{number}")
        if number >= next_id:
            raise ItemError(f"items.next_id must be greater than the ID of every item, T{number} among them")
        given.add(number)
    return held


def _validate_item(item: Any, path: str) -> int:
    """One item's fields; the number in its ID."""
    READ.json_object(item, path, required=ITEM_FIELDS)
    identifier = ITEM_ID.fullmatch(READ.string(item["id"], f"{path}.id"))
    refused = ItemFieldError(f"{path}.id", "an item's ID, such as T3", describe(item["id"]))
    if identifier is None:
        raise refused
    READ.string(item["text"], f"{path}.text", single_line=True, trimmed=True, maximum=TEXT_LIMIT)
    READ.string(item["status"], f"{path}.status", single_line=True, trimmed=True, maximum=STATUS_LIMIT)
    link = READ.optional(READ.string, item["link"], f"{path}.link", maximum=LINK_LIMIT)
    if link is not None and navigation_url(link) is None:
        raise ItemFieldError(f"{path}.link", "an https:// address or null", describe(link))
    for field in ("added", "changed"):
        if calendar_date.utc_moment(READ.string(item[field], f"{path}.{field}")) is None:
            raise ItemFieldError(f"{path}.{field}", calendar_date.MOMENT, describe(item[field]))
    return whole_number.read(identifier[1], refused)


def read_items(path: Path) -> dict[str, Any]:
    """The validated items file at `path`, or an empty one before the user has added an item. A file it cannot stat or
    read, anything else in its place, and a link to nothing, whose file may be back later, are refused, never taken for
    no items, and so is a code-review configuration there, by that cause. The check and the read are each marked
    `replaced`, since a change in another session replaces the file."""
    if not record_present(path, replaced=True):
        replaced_file(path)
        return empty_items()
    value = read_json(path, replaced=True)
    try:
        return validate_items_file(value)
    except ItemError:
        if not is_configuration(value):
            raise
    raise ItemError(
        f"{path} holds a code-review configuration, not tracked items: a configuration sits at the path of the tracked "
        "items; rename that configuration"
    )


def is_configuration(value: Any) -> bool:
    """Whether `value` is a valid code-review configuration, which neither an items file nor a tracker record is."""
    try:
        validate_config(value)
    except ConfigurationError:
        return False
    return True


def add_item(
    held: dict[str, Any], text: str, *, status: str, link: str | None, now: datetime
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The items with a new one last, and that item, whose ID no item has had."""
    moment = _moment(now)
    item = {
        "id": f"T{held['next_id']}",
        "text": _text(text),
        "link": None if link is None else _link(link),
        "status": _status(status),
        "added": moment,
        "changed": moment,
    }
    return {**held, "next_id": held["next_id"] + 1, "items": [*held["items"], item]}, item


def edit_item(
    held: dict[str, Any], item_id: str, *, text: str | None, status: str | None, link: str | None, now: datetime
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The items with one changed in each field that is not None, `NO_LINK` taking its link away, and that item. An
    edit that leaves it as it was keeps the time it last changed."""
    (item,) = _named(held, [item_id])
    changes: dict[str, Any] = {}
    if text is not None:
        changes["text"] = _text(text)
    if status is not None:
        changes["status"] = _status(status)
    if link is not None:
        changes["link"] = _link(link)
    if not changes:
        raise ItemError(f"Name a new text, link, or status for item {item['id']}")
    edited = {**item, **changes}
    if edited != item:
        edited["changed"] = _moment(now)
    return {**held, "items": [edited if kept is item else kept for kept in held["items"]]}, edited


def remove_items(held: dict[str, Any], item_ids: list[str]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The items without each one named, and those, in the order named. One ID no item has removes none."""
    removed = _named(held, item_ids)
    return {**held, "items": [item for item in held["items"] if item not in removed]}, removed


def _named(held: dict[str, Any], item_ids: Iterable[str]) -> list[dict[str, Any]]:
    """The item each ID names, in any case, or an ItemError for an ID of another form, one no item has, and one named
    twice."""
    items = {item["id"]: item for item in held["items"]}
    named: list[dict[str, Any]] = []
    for value in item_ids:
        identifier = value.upper()
        if not ITEM_ID.fullmatch(identifier):
            raise ItemError(f"{value!r} is not an item's ID, such as T3")
        if identifier not in items:
            raise ItemError(f"No item {identifier}; list the items for their IDs")
        if items[identifier] in named:
            raise ItemError(f"Item {identifier} is named more than once")
        named.append(items[identifier])
    return named


def _moment(now: datetime) -> str:
    return now.strftime("%Y-%m-%dT%H:%M:%SZ")


def _kept(value: str, field: str, limit: int) -> str:
    """`value` without the whitespace around it, or an ItemError when it is blank, past its limit, or holds what the
    double quotes SKILL.md passes it in do not keep, so that what arrived may not be what the user said."""
    if UNSAFE_ARGUMENT.search(value):
        raise ItemError(
            f"An item's {field} must hold no {UNSAFE_TEXT}, which the shell expands or ends its double quotes at or a "
            "line cannot carry; restate it without them"
        )
    value = value.strip()
    if not value:
        raise ItemError(f"An item's {field} must not be blank")
    if len(value) > limit:
        raise ItemError(f"An item's {field} holds {len(value)} characters; the most it holds is {limit}")
    return value


def _text(value: str) -> str:
    return _kept(value, "text", TEXT_LIMIT)


def _status(value: str) -> str:
    """A status of the user's own as they wrote it, or the one in `ITEM_STATUSES` it spells in any case or spacing."""
    value = _kept(value, "status", STATUS_LIMIT)
    return ITEM_STATUSES.get(dashboard_status_key(value), value)


def _link(value: str) -> str | None:
    if value == NO_LINK:
        return None
    if UNSAFE_ARGUMENT.search(value) is None and navigation_url(value) is None:
        raise ItemError(
            f"An item's link must be an https:// address, such as https://example.com/page, not {value!r}; anything "
            "else can go in the item's text"
        )
    return _kept(value, "link", LINK_LIMIT)


def table_row(cells: Iterable[str]) -> str:
    return "| " + " | ".join(cells) + " |"


def items_block(held: dict[str, Any]) -> str | None:
    """The lines from the items' start marker to their end marker, or None with no item, so a dashboard that holds none
    shows no section for them. Items are grouped by status: those in progress, those to do, each status of the user's
    own by name, then, folded away, the finished ones; oldest first within each."""
    items = sorted(held["items"], key=lambda item: (*_status_order(item["status"]), int(item["id"][1:])))
    if not items:
        return None
    finished = [item for item in items if dashboard_status_key(item["status"]) == STATUS_FINISHED]
    waiting = items[: len(items) - len(finished)]
    lines = [ITEMS_START_MARKER, "", f"### Tracked Items ({len(items)})", ""]
    if waiting:
        lines += ["<details open>", f"<summary>{ITEMS_SUMMARY}</summary>", "", *_table(waiting), "", "</details>", ""]
    if finished:
        summary = f"<summary>Finished ({len(finished)})</summary>"
        lines += ["<details>", summary, "", *_table(finished), "", "</details>", ""]
    return "\n".join([*lines, ITEMS_END_MARKER])


def _status_order(status: str) -> tuple[int, str]:
    """Where a status stands: the two built-in ones work is left in, the user's own by name, then finished."""
    key = dashboard_status_key(status)
    return {STATUS_IN_PROGRESS: 0, STATUS_TO_DO: 1, STATUS_FINISHED: 3}.get(key, 2), key


def _table(items: list[dict[str, Any]]) -> list[str]:
    """One row per item, a status shown once for the rows that share it, headed as the first of them writes it."""
    lines = [table_row(ITEM_COLUMNS), table_row([":---"] * len(ITEM_COLUMNS))]
    previous = None
    for item in items:
        key = dashboard_status_key(item["status"])
        status = "" if key == previous else markdown_line(dashboard_status_heading(item["status"]))
        previous = key
        text = markdown_line(item["text"])
        url = None if item["link"] is None else navigation_url(item["link"])
        changed = calendar_date.required_moment(item["changed"]).date().isoformat()
        lines.append(table_row([status, f"[{text}]({url})" if url else text, item["id"], changed]))
    return lines
