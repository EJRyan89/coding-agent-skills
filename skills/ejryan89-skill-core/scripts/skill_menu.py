"""The menu a skill source offers, and the Claude Code plugins it makes from that menu.

A source's menu items are its bundles, from source.json, and each selectable skill outside a bundle. An item is opt-in
when its bundle or its skill's metadata says so, and selecting it brings its members and every skill their skill_deps
reach. The deployer selects from the menu through expand, root_names, and is_opt_in; tools/plugin_build.py assembles
the plugins plugin_plan names, and tools/skill_reference.py prints their membership in docs/skills.md. It lives in
ejryan89-skill-core because audit-skill's script says, for a skill audited in its source tree, which plugins carry it or
why none does, and a skill's script imports nothing from the deployer or tools/.

A plugin has no deployer, so each template value a skill takes has the fixed text PLUGIN_VALUES gives it, and a menu
item is left out of every plugin when a skill it needs takes a value with no plugin answer: a plugin carries nothing it
cannot run as the deployer would. The source's default selection, every menu item but the opt-in ones, is the plugin
named for the source's repository, the part of its ID after the slash; each opt-in item is a plugin of its own,
`<plugin>-<item>`, so it stays opt-in.

The deployer reads a source through its own loader, which refuses a malformed menu. read_menu is the reader for code
that cannot import the deployer: it reads source.json and deploy-meta/ as that loader does, through the same readers of
a file, the folder's entries, a source ID, a list of names, and bundles, which the loader imports from here, takes what
a well-formed source says, and fails on what names no skill or cannot be read at all, a list of names of another kind
included. A null list of names or null bundles is none to both, as an absent one is, a byte-order mark before a file's
JSON is passed over, and an entry of deploy-meta/ that is no file, such as a folder named like a skill's metadata, is
passed over. read_menu and audit-skill's read_metadata read a repository the skill examines, whose authors choose
what a link reaches and how much a file holds, so they read through read_examined_file: a link at source.json, at
deploy-meta/, or at a file in it is refused as the loader refuses one, and each file is read by the byte reader the
caller passes, audit-skill's bounded one. The deployer's loader reads through read_source_file, and this module imports
no bounded reader of its own, since every process that loads the deployer's source reader loads this module too.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import file_presence
import json_reader
import link_probe
from name_lists import listed_names

# What each template value becomes in a plugin, which has no deployer to render it. A plugin is one tree for every
# platform, so the interpreter is the command the deployer renders on Windows, and the plugin's README states that it
# must start Python. The repositories root is the plugin option the user sets at install, which Claude Code
# substitutes as typed, and repo-cleanup's optional additions are none, as a deployment's are by default. A value
# missing here has no plugin answer, and a skill that takes one stays out of every plugin.
# The Python a plugin starts, by the name Windows gives it.
PLUGIN_PYTHON = "python"
PLUGIN_VALUES: dict[str, str] = {
    "PYTHON": PLUGIN_PYTHON,
    "REPOS_ROOT": "${user_config.repos_root}",
    "REPO_CLEANUP_REGENERABLE": "",
    "REPO_CLEANUP_REGENERABLE_FILES": "",
    "REPO_CLEANUP_PROTECTED": "",
}
# How a plugin hook starts Python. Claude Code runs a hook's command with sh on macOS and Linux, where an install may
# name Python python3 alone, and on Windows in Git Bash, or in PowerShell where Git Bash is not installed, where
# Windows names Python python. Every shell reads the whole command, so each line is one sh and PowerShell both read:
# sh joins each `set -- \` to the line after it, so it sets its arguments from the PowerShell lines, `--` keeping an
# inherited variable such as $global from reading as options, and then starts python, or python3 where no python is
# found. PowerShell sets a variable named `\` at each and runs its lines: it sets the exit status to 1, which a missing
# python leaves in place, starts python, and exits with its status, with no preference that would turn what python
# writes to stderr into a failure. The arguments are written so both shells read them alike: options of plain
# characters, with no `.` in one that starts with `-`, which PowerShell splits there, then at most one double-quoted
# string of printable ASCII, not empty, since Windows PowerShell 5.1 drops an empty argument, holding no $, backtick,
# backslash, or double quote, inside which sh's operators are text to both; PowerShell also ends a string at a
# typographic double quote.
PLUGIN_HOOK_PYTHON = (
    "set -- \\\n$global:LASTEXITCODE = 1\nset -- \\\npython {arguments}\nset -- \\\nexit $LASTEXITCODE\n"
    'p=$(command -v python); exec "${{p:-python3}}" {arguments}'
)
PLUGIN_HOOK_WORD = r"(?:-[A-Za-z0-9_=:+-]*|[A-Za-z0-9_./=:+][A-Za-z0-9_./=:+-]*)"
PLUGIN_HOOK_ARGUMENTS = re.compile(
    rf"{PLUGIN_HOOK_WORD}(?: {PLUGIN_HOOK_WORD})*(?: \"[\x20\x21\x23\x25-\x5b\x5d-\x5f\x61-\x7e]+\")?"
)


def plugin_hook_command(arguments: str) -> str:
    """The command a plugin hook runs to start Python with `arguments`, or ValueError for arguments sh and PowerShell
    could read differently."""
    if not PLUGIN_HOOK_ARGUMENTS.fullmatch(arguments):
        raise ValueError(
            "a plugin hook's Python arguments are not options of plain characters, none starting with - holding a "
            "dot, and one double-quoted string of printable ASCII without a $, backtick, or backslash"
        )
    return PLUGIN_HOOK_PYTHON.format(arguments=arguments)


def plugin_hook_arguments(command: str) -> str | None:
    """The arguments a command plugin_hook_command made starts Python with, or None for any other command."""
    arguments = command.rpartition('"${p:-python3}" ')[2]
    if PLUGIN_HOOK_ARGUMENTS.fullmatch(arguments) and PLUGIN_HOOK_PYTHON.format(arguments=arguments) == command:
        return arguments
    return None


# Each plugin option a plugin value reads, as the manifest's userConfig of a plugin whose skills take it declares it.
PLUGIN_OPTIONS: dict[str, dict[str, object]] = {
    "repos_root": {
        "type": "directory",
        "title": "Repositories root",
        "description": "The absolute path of the folder holding your git repositories, which repo-cleanup sweeps. "
        "It is used as typed.",
        "required": True,
    },
}
# Claude Code substitutes a plugin option in a skill's body but not in its frontmatter, where the model would read
# the placeholder itself, so a value there that is a plugin option takes these words instead.
PLUGIN_FRONTMATTER_VALUES: dict[str, str] = {"REPOS_ROOT": "your repositories root"}
NO_VALUE = "{skill} takes {{{{{variable}}}}}, which a plugin has no value for"
# Why no plugin carries a skill that no menu item needs, such as a hidden skill nothing depends on.
NO_ITEM = "no menu item needs it"
SOURCE_FILE = "source.json"
# Where a plugin keeps its manifest and the hooks it runs in every session while it is enabled, as Claude Code reads a
# plugin's root: tools/plugin_build.py writes them, and audit-skill's script finds a plugin and its hooks by them. A
# source that makes plugins lists them in its marketplace file.
PLUGIN_MANIFEST = ".claude-plugin/plugin.json"
PLUGIN_HOOKS = "hooks/hooks.json"
PLUGIN_MARKETPLACE = ".claude-plugin/marketplace.json"
METADATA_FOLDER = "deploy-meta"
# A source's ID as the deployer's loader and read_menu take it from source.json: <owner>/<repository>, each part
# lowercase letters, digits, dots, underscores, and hyphens starting with a letter or digit, the whole at most
# SOURCE_ID_MAX_LENGTH characters.
SOURCE_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]*/[a-z0-9][a-z0-9._-]*$")
SOURCE_ID_MAX_LENGTH = 128


class MenuError(ValueError):
    """A source tree whose menu cannot be read."""


class MenuSkill(Protocol):
    """What the menu needs of a skill: its dependencies, its template values, and how the menu offers it."""

    @property
    def skill_deps(self) -> Sequence[str]: ...

    @property
    def required_vars(self) -> Sequence[str]: ...

    @property
    def selectable(self) -> bool: ...

    @property
    def opt_in(self) -> bool: ...


class Menu(Protocol):
    """What the menu needs of a source: its ID, its skills, and its bundles."""

    @property
    def source_id(self) -> str: ...

    @property
    def skills(self) -> Mapping[str, MenuSkill]: ...

    @property
    def bundles(self) -> Mapping[str, Sequence[str]]: ...

    @property
    def skill_bundle(self) -> Mapping[str, str]: ...

    @property
    def opt_in_bundles(self) -> AbstractSet[str]: ...


@dataclass(frozen=True)
class MenuEntry:
    """A skill as read_menu reads its metadata."""

    skill_deps: tuple[str, ...] = ()
    required_vars: tuple[str, ...] = ()
    selectable: bool = True
    opt_in: bool = False


@dataclass
class SourceMenu:
    """A source's menu as read_menu reads it."""

    source_id: str
    skills: dict[str, MenuEntry] = field(default_factory=dict)
    bundles: dict[str, list[str]] = field(default_factory=dict)
    skill_bundle: dict[str, str] = field(default_factory=dict)
    opt_in_bundles: set[str] = field(default_factory=set)


def closure(roots: Iterable[str], skill_deps: Callable[[str], Iterable[str]]) -> list[str]:
    """The roots and every skill their skill_deps reach, in depth-first preorder: each skill once, where it is first
    reached. It is the one walk of skill dependencies, which the deployer's selection, audit-skill's declared
    dependencies, and change-skill's owed gates share; `skill_deps` gives a skill's dependencies however its caller
    reads them. The walk keeps its own stack, so a long chain of dependencies cannot exhaust Python's recursion."""
    ordered: list[str] = []
    seen: set[str] = set()
    stack = list(reversed(list(roots)))
    while stack:
        name = stack.pop()
        if name in seen:
            continue
        seen.add(name)
        ordered.append(name)
        stack.extend(reversed(list(skill_deps(name))))
    return ordered


def expand(menu: Menu, bundles: Sequence[str], skills: Sequence[str]) -> list[str]:
    """Depth-first preorder expansion of bundle members, then skills, through dependencies."""
    roots = [*(member for bundle in bundles for member in menu.bundles[bundle]), *skills]
    return closure(roots, lambda name: menu.skills[name].skill_deps)


def root_names(menu: Menu) -> list[str]:
    """Selectable skills that are not part of a bundle, which the menu offers on their own."""
    return sorted(name for name, skill in menu.skills.items() if skill.selectable and name not in menu.skill_bundle)


def is_opt_in(menu: Menu, root: str) -> bool:
    """Whether a menu item, a bundle or a root skill, is left out of --all unless chosen."""
    return root in menu.opt_in_bundles or (root in menu.skills and menu.skills[root].opt_in)


def members(menu: Menu, item: str) -> list[str]:
    """A menu item's members: a bundle's, or the root skill itself."""
    return list(menu.bundles.get(item, [item]))


def plugin_name(source_id: str) -> str:
    """The default plugin's name: the repository part of the source's ID, which every component is namespaced under."""
    return source_id.split("/", 1)[1]


def blocker(menu: Menu, closure: Sequence[str]) -> str | None:
    """Why a plugin cannot carry a menu item with this closure, or None when it can."""
    for name in closure:
        for variable in menu.skills[name].required_vars:
            if variable not in PLUGIN_VALUES:
                return NO_VALUE.format(skill=name, variable=variable)
    return None


def plugin_plan(menu: Menu) -> tuple[dict[str, list[str]], dict[str, str]]:
    """Each plugin a source makes, with the skills it carries, in the order they are assembled: the default
    selection's, then one per opt-in menu item; and each menu item no plugin carries, with why."""
    left_out: dict[str, str] = {}
    default: list[str] = []
    opt_in: list[str] = []
    for item in [*sorted(menu.bundles), *root_names(menu)]:
        closure = expand(menu, [], members(menu, item))
        reason = blocker(menu, closure)
        if reason is not None:
            left_out[item] = reason
        elif is_opt_in(menu, item):
            opt_in.append(item)
        else:
            default.extend(name for name in closure if name not in default)
    name = plugin_name(menu.source_id)
    closures = {name: default} if default else {}
    closures.update({f"{name}-{item}": expand(menu, [], members(menu, item)) for item in opt_in})
    return closures, left_out


def carriers(menu: Menu, skill: str) -> tuple[list[str], dict[str, str]]:
    """The plugins that carry a skill; when none does, each menu item that needs it with why no plugin carries that
    item, or the skill itself with NO_ITEM when no menu item needs it."""
    closures, left_out = plugin_plan(menu)
    carried = [plugin for plugin, closure in closures.items() if skill in closure]
    if carried:
        return carried, {}
    reasons = {item: reason for item, reason in left_out.items() if skill in expand(menu, [], members(menu, item))}
    return [], reasons or {skill: NO_ITEM}


# Reads a file's bytes for read_examined_file, raising an OSError for one it refuses.
ReadBytes = Callable[[Path], bytes]
LINK_REFUSED = "a link, which the source's loader refuses, so it is not followed"


class LinkRefused(OSError):
    """A link or junction read_examined_file and read_menu do not follow: `path`, the link, and `reason`, which the
    message joins as `<path> cannot be read: <reason>`, as a refusal of audit-skill's bounded reader does."""

    def __init__(self, path: Path) -> None:
        super().__init__(f"{path} cannot be read: {LINK_REFUSED}")
        self.path = path
        self.reason = LINK_REFUSED


def _refuse_links(path: Path) -> None:
    """Refuse a link or junction at a source file or, for a metadata file, at the deploy-meta/ folder holding it, as
    LinkRefused: the places the deployer's loader refuses one."""
    places = (path, path.parent) if path.parent.name == METADATA_FOLDER else (path,)
    for place in places:
        if link_probe.is_link_or_junction(place):
            raise LinkRefused(place)


def _refusal(exc: OSError) -> str:
    """Why a read was refused, without the path a refusal's own message holds: the `reason` a refusal states, as
    LinkRefused and audit-skill's bounded reader do, or else the system's error text."""
    reason = getattr(exc, "reason", None)
    return reason if isinstance(reason, str) else exc.strerror or str(exc)


def read_source_file(path: Path) -> object:
    """The JSON value source.json or a deploy-meta/ file holds, as the deployer's loader reads one: UTF-8 with or
    without a leading byte-order mark, since a person edits these files and an editor may save one with it. It raises
    as json_reader.read_file does, and follows a link: the deployer's loader refuses a link before it calls this, and
    read_menu and audit-skill's read_metadata read through read_examined_file instead."""
    return json_reader.read_file(path, byte_order_mark=True)


def read_examined_file(path: Path, read_bytes: ReadBytes) -> object:
    """The JSON value source.json or a deploy-meta/ file holds in a repository the caller examines, read as
    read_source_file reads it, with a leading byte-order mark passed over, but refusing what that repository's authors
    choose: a link at the file or at its deploy-meta/ folder raises LinkRefused, something other than a regular file
    raises file_presence.NotAFile before anything opens it, and `read_bytes` reads the file, raising as it refuses one,
    such as audit-skill's bounded reader for a file past its bound; other content raises as json_reader.loads does,
    and text that is not UTF-8 a UnicodeDecodeError."""
    _refuse_links(path)
    file_presence.is_present(path)  # NotAFile for a FIFO, socket, device, or folder, before anything opens it
    return json_reader.loads(read_bytes(path).decode("utf-8-sig"))


def is_metadata_file(entry: Path) -> bool:
    """Whether an entry of deploy-meta/ that a listing found is a metadata file, as the deployer's loader and read_menu
    both choose them: a regular file, followed through a link. Anything else, such as a folder named like a skill's
    metadata, is passed over, and a stat that fails raises its OSError, so a metadata file is never dropped unread.
    The deployer refuses a link at deploy-meta/ or anywhere in it before it asks, and read_menu refuses a link at the
    entry or at deploy-meta/ before it asks."""
    return file_presence.is_present(entry, other_is_absent=True)


def _json_object(path: Path, read_bytes: ReadBytes) -> dict[str, object]:
    try:
        document = read_examined_file(path, read_bytes)
    except OSError as exc:
        raise MenuError(f"{path.as_posix()} cannot be read: {_refusal(exc)}") from exc
    # ValueError covers a decode error, UnicodeError, and what json_reader refuses
    except ValueError as exc:
        raise MenuError(f"{path.as_posix()} cannot be read: {exc}") from exc
    if not isinstance(document, dict):
        raise MenuError(f"{path.as_posix()} is not a JSON object")
    return document


def name_list(value: object) -> list[str] | None:
    """A list of names as source.json and deploy-meta/ hold one, which the deployer's loader and read_menu both read
    through this: null, like an absent key, is none, and None stands for any other kind, or a list holding anything
    but strings, which both refuse."""
    if value is None:
        return []
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return list(value)
    return None


def declared_names(metadata: Mapping[str, object], key: str, where: str) -> list[str]:
    """The names a metadata key lists, read by name_list: none for an absent or null key, and a MenuError naming
    `where` for any other kind, since the names it was meant to hold cannot be known and reading it as none would plan
    what the deployer refuses."""
    names = name_list(metadata.get(key))
    if names is None:
        raise MenuError(f"{where} {key} is not a list of names")
    return names


def bundle_definitions(value: object) -> dict[str, object] | None:
    """source.json's bundles as the deployer's loader and read_menu both read them: null, like an absent key, is none,
    and None stands for any other kind than an object, which both refuse."""
    if value is None:
        return {}
    return value if isinstance(value, dict) else None


def bundle_members(definition: object) -> list[str] | None:
    """A bundle's members as the deployer's loader and read_menu both read them: a non-empty list of names in the
    bundle's object, or None for anything else, a definition that is no object, null members, and none included,
    which both refuse."""
    members = definition.get("members") if isinstance(definition, dict) else None
    if not isinstance(members, list) or not members or not all(isinstance(member, str) for member in members):
        return None
    return list(members)


def _flag(value: object, where: str) -> bool:
    """A true-or-false setting as the deployer's loader takes one; any other value, such as the text "true", is a
    MenuError, since read as its default it would plan a selection the deployer refuses."""
    if not isinstance(value, bool):
        raise MenuError(f"{where} is not true or false")
    return value


def _entry(path: Path, metadata: dict[str, object]) -> MenuEntry:
    where = path.as_posix()
    return MenuEntry(
        skill_deps=tuple(declared_names(metadata, "skill_deps", where)),
        required_vars=tuple(declared_names(metadata, "required_vars", where)),
        selectable=_flag(metadata.get("selectable", True), f"{where} selectable"),
        opt_in=_flag(metadata.get("opt_in", False), f"{where} opt_in"),
    )


def _read_bundles(menu: SourceMenu, path: Path, value: object) -> None:
    bundles = bundle_definitions(value)
    if bundles is None:
        raise MenuError(f"{path.as_posix()} bundles is not a JSON object")
    for bundle, definition in sorted(bundles.items()):
        if not isinstance(definition, dict):
            raise MenuError(f"{path.as_posix()} bundle {bundle} is not a JSON object")
        found = bundle_members(definition)
        if found is None:
            raise MenuError(f"{path.as_posix()} bundle {bundle} members is not a non-empty list of names")
        menu.bundles[bundle] = found
        menu.skill_bundle.update(dict.fromkeys(found, bundle))
        if _flag(definition.get("opt_in", False), f"{path.as_posix()} bundle {bundle} opt_in"):
            menu.opt_in_bundles.add(bundle)


def _metadata_files(folder: Path) -> list[Path]:
    """The metadata files of deploy-meta/ at `folder`, as is_metadata_file chooses them, in path order. A link or
    junction at the folder, refused before it is listed, so one holding no metadata never reads as a source with no
    skills, a folder it cannot list, something other than a folder there included, and an entry whose stat fails,
    such as a link to itself, are each a MenuError naming that path, as _json_object refuses a file it cannot read, so
    MenuError is the one refusal read_menu raises. Nothing at `folder` lists as nothing, as the deployer's loader
    reads it."""
    try:
        if file_presence.is_occupied(folder) and link_probe.is_link_or_junction(folder):
            raise LinkRefused(folder)
        found = file_presence.matching(folder, "*.json")
    except OSError as exc:
        raise MenuError(f"{folder.as_posix()} cannot be listed: {_refusal(exc)}") from exc
    files = []
    for path in found:
        try:
            _refuse_links(path)
            chosen = is_metadata_file(path)
        except OSError as exc:
            raise MenuError(f"{path.as_posix()} cannot be read: {_refusal(exc)}") from exc
        if chosen:
            files.append(path)
    return files


def read_menu(root: Path, read_bytes: ReadBytes) -> SourceMenu:
    """The menu of the source tree at root: its ID and bundles from source.json, and each skill's from its metadata,
    each file read by read_examined_file through `read_bytes`."""
    document = _json_object(root / SOURCE_FILE, read_bytes)
    source_id = document.get("id")
    if not isinstance(source_id, str) or not SOURCE_ID_PATTERN.fullmatch(source_id):
        raise MenuError(f"{(root / SOURCE_FILE).as_posix()} names no source ID of the form <owner>/<repository>")
    if len(source_id) > SOURCE_ID_MAX_LENGTH:
        raise MenuError(
            f"{(root / SOURCE_FILE).as_posix()} names a source ID that exceeds {SOURCE_ID_MAX_LENGTH} characters"
        )
    menu = SourceMenu(source_id)
    for path in _metadata_files(root / METADATA_FOLDER):
        menu.skills[path.stem] = _entry(path, _json_object(path, read_bytes))
    _read_bundles(menu, root / SOURCE_FILE, document.get("bundles"))
    named = [*(name for entry in menu.skills.values() for name in entry.skill_deps), *menu.skill_bundle]
    unknown = sorted({name for name in named if name not in menu.skills})
    if unknown:
        raise MenuError(f"{root.as_posix()} names skills it has no metadata for: {listed_names(unknown, line=str)}")
    return menu
