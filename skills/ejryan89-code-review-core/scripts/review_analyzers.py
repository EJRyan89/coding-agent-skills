"""Inventory the diagnostic analyzers a repository already has, from its hash-verified source snapshot.

A reviewer may mark a finding's analyzer coverage `available` only for a tool this inventory lists, so "the
repository already has this analyzer" is checked against the repository's own files, not a reviewer's memory.

Analyzers are recognized by their configuration files and, for .NET, by analyzer package references and SDK-style
projects (which carry the SDK's own analyzers). Where the format is one the standard library reads, the inventory
also lists the settings that decide which rules run and how severely: MSBuild analysis properties, .editorconfig and
.globalconfig diagnostic severities, ruff and flake8 rule selections, and ShellCheck directives. Nothing here runs an
analyzer or executes repository code. Each settings file is read whole, within the reader's size bound, and parsed in
memory, and one that cannot be read or parsed, for any reason its parser gives on its content, is listed as present but
unread, past the settings cap too, and names a tool only when its file name does. EditorConfig and global
AnalyzerConfig files are read line by line as the compiler reads them: `=` or `:` after a key, a `#` or `;` after a
value or a header starting a comment, and keys the compiler reads as the same, in any case, merged; the format has
no continuation lines, while setup.cfg and tox.ini keep configparser's, which are real there.

Beside the inventory, `inventory_with_rules` gives the rule IDs the .NET settings among those files configure, saying
when they may not be all, and the rule families whose analyzer a referenced test package may bring; `rule_owners` gives
the listed analyzer a rule belongs to by a family the platform fixes; and `in_dotnet_build` whether a file is one those
settings reach or one of the .NET build's own files. So the coverage check can tell a rule the repository already has
whatever tool name a reviewer gives it.
"""

from __future__ import annotations

import codecs
import configparser
import re
import sys
import tomllib
from collections.abc import Callable, Iterable
from pathlib import Path, PurePosixPath
from typing import Any, NamedTuple
from xml.etree.ElementTree import Element

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import json_reader
import json_writer
from analyzer_config import analyzer_config_lines, read_line, roslyn_lower
from dotnet_solution import read_bounded, read_text
from flat_text import flat_text
from msbuild_xml import is_sdk_style, local_name
from ordinal_case import ordinal_fold
from review_io import CONTENT_ERRORS
from review_records import ANALYZER_NAME_LENGTH
from xml_reader import read_xml

INVENTORY_SCHEMA_VERSION = 1
MAX_SETTINGS = 400
# The most of a section's name each setting under it is listed with: the head's author writes the name, and a long one
# would be cleaned and listed again for every setting.
SECTION_NAME_CHARACTERS = 200
# The configured rule IDs the coverage check keeps: past it, a head's settings could make a plan too large to read back.
MAX_RULES = 5000
MAX_FILES_PER_TOOL = 10
UNREAD = "(present, but could not be parsed; read the file for its settings)"
# What a parser here raises on content it cannot read: what json_reader and tomllib raise, `XmlRefused` among the
# ValueErrors, tomllib's RecursionError for nesting past the interpreter's recursion limit, since it recurses once per
# level, and configparser's own errors.
PARSE_ERRORS = (*CONTENT_ERRORS, RecursionError, configparser.Error)

SDK_ANALYZERS = "Microsoft.CodeAnalysis.NetAnalyzers"
CODE_STYLE_ANALYZERS = {
    ".csproj": "Microsoft.CodeAnalysis.CSharp.CodeStyle",
    ".vbproj": "Microsoft.CodeAnalysis.VisualBasic.CodeStyle",
}
MSBUILD_SUFFIXES = frozenset({".csproj", ".vbproj", ".fsproj", ".props", ".targets"})
# Items that put a package, or an analyzer, into every build they reach; a PackageVersion only pins a version centrally.
# MSBuild reads an item's or a property's name in any case, so each is matched as `ordinal_fold` folds it.
PACKAGE_ITEMS = frozenset({"packagereference", "globalpackagereference"})
ANALYZER_ITEMS = PACKAGE_ITEMS | {"analyzer"}
# A package that names an analyzer, and the analyzer packages that do not, each matched against the package's
# id as NuGet compares ids, `ordinal_fold`: .NET's ordinal comparison ignoring case, under which a letter beyond
# ASCII never equals an ASCII one, so an id spelling AsyncFixer with a long s names another package.
ANALYZER_PACKAGE = re.compile(r"analy[sz]er")
OTHER_ANALYZER_PACKAGES = frozenset({"asyncfixer"})
# The test packages, and the project SDK, that bring an analyzer without naming one, each by its id as NuGet compares
# ids, with the families of its analyzers' rules. Which versions bring it has changed from release to release, so no
# version is judged: the inventory does not list the analyzer, and the coverage check refuses to call its rules `known`.
# A package missing here is read as one that brings none. Every package of TUnit holds its analyzers or depends on one
# that does, so any of them may bring the rules of all: its own, its assertions', its mocks', and those that move tests
# over from other frameworks.
TEST_PACKAGE_FAMILIES = (
    (re.compile(r"mstest(?:\.testframework|\.sdk)?"), frozenset({"mstest"})),
    (re.compile(r"xunit(?:\.v3(?:\.mtp-(?:off|v1|v2))?)?"), frozenset({"xunit"})),
    (re.compile(r"tunit(?:\..+)?"), frozenset({"tm", "tums", "tunit", "tunitassertions", "tunu", "tuxu"})),
)
# The properties whose value names rules.
RULE_PROPERTIES = frozenset({"nowarn", "warningsaserrors", "warningsnotaserrors"})
MSBUILD_PROPERTIES = RULE_PROPERTIES | {
    "enablenetanalyzers",
    "enforcecodestyleinbuild",
    "treatwarningsaserrors",
    "codeanalysistreatwarningsaserrors",
    "codeanalysisruleset",
    "runanalyzers",
    "runanalyzersduringbuild",
    "targetframework",
    "targetframeworks",
}
MSBUILD_PROPERTY_PREFIXES = ("analysislevel", "analysismode")
# The MSBuild items and properties that name a settings or response file of the .NET build, and the names by which the
# inventory finds such a file by itself, wherever it is; it never looks for one under any other name.
RULE_FILE_ITEMS = frozenset({"globalanalyzerconfigfiles", "editorconfigfiles"})
RULE_FILE_PROPERTIES = frozenset({"codeanalysisruleset", "compilerresponsefile"})
RULE_FILE_NAME = re.compile(r"(?:(?i:\.ruleset|\.rsp)|\.globalconfig|(?:\A|[\\/)])\.editorconfig)\Z")
RESPONSE_FILE_SUFFIX = ".rsp"
# The characters that make a file's name in an MSBuild item or import a pattern.
WILDCARD = re.compile(r"[*?]")
# A rule property's reference to one of the three, whose rules are collected where each is set, and what else in its
# value only MSBuild could evaluate: a property, an item, an item's metadata, or an escaped character.
RULE_PROPERTY_REFERENCE = re.compile(rf"\$\((?:{'|'.join(sorted(RULE_PROPERTIES))})\)", re.ASCII | re.IGNORECASE)
MSBUILD_EXPRESSION = re.compile(r"[$@]\(|%")
# A diagnostic key and the key that sets one rule's severity, whose middle part is the rule ID it configures, each
# matched against the key as the compiler lowers it, `roslyn_lower`, and compares it, ordinally: Unicode
# case-insensitive matching would read a long s as `s` or a dotless i as `i`, which the compiler does not.
DIAGNOSTIC_KEY = re.compile(r"dotnet_(?:analyzer_)?diagnostic(?:\.[^\s=]+)?\.severity")
RULE_KEY = re.compile(r"dotnet_diagnostic\.([^\s=]+)\.severity")
# A diagnostic rule ID: ASCII letters, its family, then ASCII digits, as IDE0005, CA1801, or MSTEST0001.
RULE_ID = re.compile(r"([A-Za-z]+)[0-9]+")
# A configured ID the coverage check keeps: an ASCII identifier, as analyzers name rules (IDE0005, but also
# AsyncifyInvocation), no longer than the rule a finding may name, so it can match one.
CONFIGURED_RULE = re.compile(rf"[A-Za-z][A-Za-z0-9_]{{0,{ANALYZER_NAME_LENGTH - 1}}}")
# Rule families whose analyzer the platform fixes, by their letters as the compiler lowers them: the inventory adds
# these analyzers itself, so a rule of one belongs to the listed one whatever tool name a reviewer gives it.
RULE_FAMILIES = {"ide": frozenset(CODE_STYLE_ANALYZERS.values()), "ca": frozenset({SDK_ANALYZERS})}
# The suffixes of the files the .NET compiler reads, the only ones a `dotnet_diagnostic` setting reaches, and of
# the C# and Visual Basic build's own files, where its rules are configured: as by NoWarn in a project, a
# `.props` or `.targets` file, or the response file MSBuild reads itself (Directory.Build.rsp), and by a rule set.
DOTNET_BUILD_SUFFIXES = frozenset(
    {".cs", ".csx", ".vb", ".razor", ".cshtml", ".csproj", ".vbproj", ".props", ".targets", ".rsp", ".ruleset"}
)
GLOBAL_KEYS = frozenset({"is_global", "global_level"})
TOP_SECTION = "\x00top"
RULE_SELECTIONS = ("select", "extend-select", "ignore", "extend-ignore")
FLAKE8_SELECTIONS = ("select", "extend-select", "ignore", "extend-ignore", "extend_select", "extend_ignore")
PYPROJECT_TOOLS = {"pylint": "pylint", "mypy": "mypy", "pyright": "pyright", "flake8": "flake8", "bandit": "bandit"}
# Configuration files whose name alone says which tool reads them.
NAMED_BY_FILE = {
    "ruff.toml": "ruff",
    ".ruff.toml": "ruff",
    ".flake8": "flake8",
    ".shellcheckrc": "ShellCheck",
    "shellcheckrc": "ShellCheck",
}
# The section each tool looks up in a setup.cfg or tox.ini it reads, exactly as it is spelled: flake8 and mypy that one
# alone, and pylint, which takes its files from _cfg_or_ini_has_config, each one `pylint.` starts too. mypy reads a
# tox.ini only when it is given the file with --config-file.
SETUP_CFG_TOOLS = {"flake8": "flake8", "mypy": "mypy", "pylint": "pylint"}
PYLINT_SECTION_PREFIX = "pylint."
ESLINT_PLUGIN = re.compile(r"(?:@[^/]+/)?eslint-plugin(?:-.+)?")
# Configuration files that name their analyzer and whose settings this inventory does not read.
CONFIG_FILES = {
    ".pylintrc": "pylint",
    "pylintrc": "pylint",
    "mypy.ini": "mypy",
    ".mypy.ini": "mypy",
    "pyrightconfig.json": "pyright",
    "PSScriptAnalyzerSettings.psd1": "PSScriptAnalyzer",
    ".eslintrc": "eslint",
    ".eslintrc.json": "eslint",
    ".eslintrc.js": "eslint",
    ".eslintrc.cjs": "eslint",
    ".eslintrc.yaml": "eslint",
    ".eslintrc.yml": "eslint",
    "eslint.config.js": "eslint",
    "eslint.config.mjs": "eslint",
    "eslint.config.cjs": "eslint",
    "eslint.config.ts": "eslint",
    "eslint.config.mts": "eslint",
    "eslint.config.cts": "eslint",
    "biome.json": "Biome",
    "biome.jsonc": "Biome",
    ".stylelintrc": "stylelint",
    ".stylelintrc.json": "stylelint",
    "stylelint.config.js": "stylelint",
    ".golangci.yml": "golangci-lint",
    ".golangci.yaml": "golangci-lint",
    ".golangci.toml": "golangci-lint",
    ".golangci.json": "golangci-lint",
    ".rubocop.yml": "RuboCop",
    "clippy.toml": "Clippy",
    ".clippy.toml": "Clippy",
    ".swiftlint.yml": "SwiftLint",
    ".semgrep.yml": "Semgrep",
    ".semgrep.yaml": "Semgrep",
    ".hadolint.yaml": "hadolint",
    ".hadolint.yml": "hadolint",
    ".markdownlint.json": "markdownlint",
    ".markdownlint.yaml": "markdownlint",
    ".markdownlint.yml": "markdownlint",
    ".yamllint": "yamllint",
    ".yamllint.yaml": "yamllint",
    ".yamllint.yml": "yamllint",
    "checkstyle.xml": "Checkstyle",
}


class _Inventory:
    def __init__(self) -> None:
        self.tools: dict[str, tuple[str, set[str]]] = {}  # name as NuGet compares it -> (name as first seen, files)
        self.settings: list[dict[str, str]] = []
        self.truncated = False
        # The rule IDs the settings configure, as the compiler lowers them -> as last spelled, up to MAX_RULES. Past it,
        # or where a setting or a settings file was not read, `rules_truncated` says so, and the coverage check refuses
        # what a rule left out might have refused.
        self.rules: dict[str, str] = {}
        self.rules_truncated = False
        self.families: set[str] = set()
        # The last part of the path of each settings file an MSBuild file or a rule set names, which the repository may
        # not hold, and of each file a project imports that is not read as an MSBuild file, which it may.
        self.named: set[str] = set()
        self.imported: set[str] = set()

    def tool(self, name: str, path: str) -> None:
        """A tool the repository has, merged with one NuGet's ordinal comparison ignoring case finds the same: the
        inventory's own key for a tool whatever its ecosystem, matched against the tool a reviewer names, so a long-s
        spelling of a package is another tool, as it is another package."""
        self.tools.setdefault(tool_key(name), (name, set()))[1].add(path)

    def rule(self, rule: str) -> None:
        """A rule ID a settings file configures, kept as `configured_rule` keeps it: a key the compiler reads may hold
        any other text, which no finding could match."""
        kept = configured_rule(rule)
        if kept is None:
            return
        key = rule_key(kept)
        if key not in self.rules and len(self.rules) >= MAX_RULES:
            self.rules_truncated = True
            return
        self.rules[key] = kept

    def setting(self, path: str, text: str) -> None:
        if len(self.settings) >= MAX_SETTINGS:
            self.truncated = True
            return
        self.settings.append({"file": path, "setting": flat_text(text)})

    def unread(self, path: str) -> None:
        # Listed past the cap too: there a file left out reads as one parsed with no settings, not one never read.
        self.settings.append({"file": path, "setting": UNREAD})

    def result(self) -> dict[str, Any]:
        tools = []
        for name, files in sorted(self.tools.values(), key=lambda item: item[0].casefold()):
            ordered = sorted(files, key=str.casefold)
            entry: dict[str, Any] = {"tool": name, "files": ordered[:MAX_FILES_PER_TOOL]}
            if len(ordered) > MAX_FILES_PER_TOOL:
                entry["more_files"] = len(ordered) - MAX_FILES_PER_TOOL
            tools.append(entry)
        return {
            "schema_version": INVENTORY_SCHEMA_VERSION,
            "tools": tools,
            "settings": self.settings,
            "settings_truncated": self.truncated,
        }


def _suffix(path: str) -> str:
    """The suffix of a file's name, a name that is only one, such as `.ruleset`, included: pathlib gives that name none,
    where the .NET build, which finds the file by the name a project gives, takes it as any other."""
    name = PurePosixPath(path).name
    return name[name.rfind(".") :] if "." in name else ""


def _text(root: Path, path: str) -> str | None:
    """A file's text, or None when it cannot be read. An MSBuild file is read as the .NET skills read one, through
    ejryan89-skill-core's `read_text`, which decodes a UTF-16 file by its byte-order mark, as older Visual Studio
    projects are written, and replaces a byte that is not UTF-8. Every other file is decoded strictly, by the same
    byte-order marks, so one whose text is not valid is listed unread rather than read with its settings garbled."""
    file = root.joinpath(*PurePosixPath(path).parts)
    try:
        if _suffix(path).lower() in MSBUILD_SUFFIXES:
            return read_text(file)
        data = read_bounded(file)
        if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            return data.decode("utf-16")
        return data.decode("utf-8-sig")
    except (OSError, UnicodeError):
        return None


class _Unparsed(ValueError):
    """Content a reader here refuses although no parser raised on it."""


def _msbuild(found: _Inventory, path: str, text: str) -> None:
    project = read_xml(text)
    suffix = _suffix(path).lower()
    if is_sdk_style(project) and suffix in {".csproj", ".vbproj", ".fsproj"}:
        found.tool(SDK_ANALYZERS, path)
        if suffix in CODE_STYLE_ANALYZERS:
            found.tool(CODE_STYLE_ANALYZERS[suffix], path)
    for element in project.iter():
        _test_packages(found, element)
        _rule_files(found, element)
        name = ordinal_fold(local_name(element))
        if name in ANALYZER_ITEMS:
            _analyzer_items(found, path, name, element.get("Include") or "")
        elif (
            (name in MSBUILD_PROPERTIES or name.startswith(MSBUILD_PROPERTY_PREFIXES))
            and element.text
            and element.text.strip()
            and not len(element)
        ):
            found.setting(path, f"<{local_name(element)}>{element.text.strip()}</{local_name(element)}>")
            if name in RULE_PROPERTIES:
                _rule_property(found, element.text)


def _analyzer_items(found: _Inventory, path: str, name: str, include: str) -> None:
    """List each analyzer an `Analyzer` item's Include names, or each analyzer package a package item's does."""
    for package in filter(None, map(str.strip, include.split(";"))):
        if name == "analyzer":
            found.tool(PurePosixPath(package.replace("\\", "/")).stem, path)
        elif ANALYZER_PACKAGE.search(ordinal_fold(package)) or ordinal_fold(package) in OTHER_ANALYZER_PACKAGES:
            found.tool(package, path)


def _file_name(path: str) -> str:
    """The last part of a path an MSBuild file or a rule set names, as names are compared, without the expression it
    may start with, as `$(MSBuildThisFileDirectory)team.ruleset` does."""
    name = re.split(r"[\\/]", path)[-1]
    return ordinal_fold(name.rpartition(")")[2] if MSBUILD_EXPRESSION.search(path) else name)


def _rule_files(found: _Inventory, element: Element) -> None:
    """Judge the settings files an MSBuild item or property names, as `_names_rule_files` does, and the files an import
    names: one no reader takes as an MSBuild file is kept, to mark the rules when the repository holds it, and a pattern
    that may name such a file marks them."""
    name = ordinal_fold(local_name(element))
    if name in RULE_FILE_ITEMS:
        _names_rule_files(found, element.get("Include"))
    elif name in RULE_FILE_PROPERTIES:
        _names_rule_files(found, element.text)
    elif name == "import":
        for imported in map(_file_name, _listed(element.get("Project"))):
            if _suffix(imported) in MSBUILD_SUFFIXES:
                continue
            found.imported.add(imported)
            found.rules_truncated |= WILDCARD.search(imported) is not None


def _listed(value: str | None) -> list[str]:
    """The files a value separated by semicolons names."""
    return [file for file in map(str.strip, (value or "").split(";")) if file]


def _names_rule_files(found: _Inventory, named: str | None) -> None:
    """Mark the rules as not known to be all where `named` holds a settings file's name that no reader takes, and keep
    each other name, to mark them when the repository does not hold it. A pattern names only files that are read."""
    for file in _listed(named):
        if RULE_FILE_NAME.search(file) is None:
            found.rules_truncated = True
        elif not WILDCARD.search(name := _file_name(file)):
            found.named.add(name)


def _test_packages(found: _Inventory, element: Element) -> None:
    """Add the rule family of each test package or SDK the element names, whose analyzer the project may have."""
    name = local_name(element)
    if ordinal_fold(name) in PACKAGE_ITEMS:
        named = element.get("Include")
    elif name == "Sdk":
        named = element.get("Name")
    else:
        named = element.get("Sdk") if name in {"Project", "Import"} else None
    for package in (named or "").split(";"):
        # An SDK's name may carry its version, as `MSTest.Sdk/3.8.0` does; no package id holds a slash.
        name = ordinal_fold(package.split("/")[0].strip())
        for packages, families in TEST_PACKAGE_FAMILIES:
            if packages.fullmatch(name):
                found.families |= families


def _rule_property(found: _Inventory, value: str) -> None:
    """Add the rules a NoWarn, WarningsAsErrors, or WarningsNotAsErrors value names, whatever condition it is set under.
    A value holding an expression only MSBuild could evaluate names none, and leaves the rules not known to be all."""
    value = RULE_PROPERTY_REFERENCE.sub(";", value)
    if MSBUILD_EXPRESSION.search(value):
        found.rules_truncated = True
        return
    for rule in re.split("[;,]", value):
        rule = rule.strip()
        if rule.isascii() and rule.isdecimal():
            # A number alone is the compiler's own warning, which C# and Visual Basic each name with their own prefix.
            found.rule(f"CS{rule.zfill(4)}")
            found.rule(f"BC{rule.zfill(4)}")
        else:
            found.rule(rule)


def _ruleset(found: _Inventory, path: str, text: str) -> None:
    """Add the rules a rule set names, whatever action it gives each. They are not listed as settings: a rule set may
    name hundreds, which would leave no room for any other file's."""
    del path
    for element in read_xml(text).iter():
        if local_name(element) == "Rule":
            found.rule((element.get("Id") or "").strip())
        elif local_name(element) == "Include":
            _names_rule_files(found, element.get("Path"))


def _editorconfig(found: _Inventory, path: str, text: str) -> None:
    # Lines as the compiler reads them (`analyzer_config.read_line`): broken only where the compiler breaks a line,
    # `=` or `:` after a key, and a `#` or `;` after a value or a header starting a comment. There are no
    # continuation lines, so indentation means nothing. A repeated section merges into its first position, and a key
    # the compiler reads as the same, in any case, keeps its first position and its last spelling and value. A line
    # the compiler reads as setting nothing leaves the file unread here, so no setting is guessed past it.
    sections: dict[str, dict[str, tuple[str, str]]] = {TOP_SECTION: {}}
    current = sections[TOP_SECTION]
    for terminated in analyzer_config_lines(text):
        line = read_line(terminated)
        if line.kind == "section":
            current = sections.setdefault(line.name, {})
        elif line.kind == "property":
            current[roslyn_lower(line.name)] = (line.name, line.value)
        elif line.kind == "other":
            raise _Unparsed("a line that is neither a section nor a setting")
    for section, values in sections.items():
        shown = section if len(section) <= SECTION_NAME_CHARACTERS else section[:SECTION_NAME_CHARACTERS] + "..."
        for lowered, (key, value) in values.items():
            if DIAGNOSTIC_KEY.fullmatch(lowered) or lowered in GLOBAL_KEYS:
                prefix = "" if section == TOP_SECTION else f"[{shown}] "
                found.setting(path, f"{prefix}{key} = {value}")
            if rule := RULE_KEY.fullmatch(lowered):
                # `roslyn_lower` lowers one character for one, so the ID keeps its span in the key as written.
                found.rule(key[rule.start(1) : rule.end(1)])


def _selections(found: _Inventory, path: str, table: Any, prefix: str, keys: Iterable[str]) -> None:
    if not isinstance(table, dict):
        return
    for key in keys:
        if key in table:
            found.setting(path, f"{prefix}{key} = {json_writer.dumps(table[key], ensure_ascii=False)}")


def _ruff(found: _Inventory, path: str, table: dict[str, Any], prefix: str) -> None:
    found.tool("ruff", path)
    _selections(found, path, table, prefix, RULE_SELECTIONS)
    _selections(found, path, table.get("lint"), f"{prefix}lint.", RULE_SELECTIONS)


def _toml(found: _Inventory, path: str, text: str) -> None:
    name = PurePosixPath(path).name
    document = tomllib.loads(text)
    if name != "pyproject.toml":
        _ruff(found, path, document, "")
        return
    tools = document.get("tool")
    if not isinstance(tools, dict):
        return
    if isinstance(tools.get("ruff"), dict):
        _ruff(found, path, tools["ruff"], "tool.ruff.")
    for section, tool in PYPROJECT_TOOLS.items():
        if section in tools:
            found.tool(tool, path)
    _selections(found, path, tools.get("flake8"), "tool.flake8.", FLAKE8_SELECTIONS)


def _ini(found: _Inventory, path: str, text: str) -> None:
    name = PurePosixPath(path).name
    parser = configparser.ConfigParser(strict=False, interpolation=None)
    parser.read_string(text)
    if name == ".flake8":
        found.tool("flake8", path)
    else:
        for section in parser.sections():
            tool = "pylint" if section.startswith(PYLINT_SECTION_PREFIX) else SETUP_CFG_TOOLS.get(section)
            if tool is not None:
                found.tool(tool, path)
    if parser.has_section("flake8"):
        for key in FLAKE8_SELECTIONS:
            if parser.has_option("flake8", key):
                found.setting(path, f"[flake8] {key} = {parser.get('flake8', key, raw=True)}")


def _shellcheckrc(found: _Inventory, path: str, text: str) -> None:
    """ShellCheck's settings, a line each: ShellCheck ends a line of its rc file at LF alone, so a CR, a form feed, or
    U+2028 is part of the line that holds it, and stripping it from either end is all a CRLF file needs."""
    found.tool("ShellCheck", path)
    for line in text.split("\n"):
        if line.strip() and not line.lstrip().startswith("#"):
            found.setting(path, line.strip())


def _package_json(found: _Inventory, path: str, text: str) -> None:
    document = json_reader.loads(text)
    # JSON's \u escapes can spell a lone surrogate, which no UTF-8 file, analyzers.json included, can hold.
    json_writer.dumps(document, ensure_ascii=False).encode("utf-8")
    if not isinstance(document, dict):
        return
    if "eslintConfig" in document:
        found.tool("eslint", path)
    for group in ("dependencies", "devDependencies"):
        packages = document.get(group)
        for package in packages if isinstance(packages, dict) else ():
            if package == "eslint" or ESLINT_PLUGIN.fullmatch(package):
                found.tool(package, path)


def inventory(root: Path, paths: Iterable[str]) -> dict[str, Any]:
    """The analyzers and analyzer settings in a snapshot, given its repository-relative file paths."""
    return inventory_with_rules(root, paths)[0]


class ConfiguredRules(NamedTuple):
    """The rule IDs a snapshot's .NET settings configure; whether they may configure others, past MAX_RULES or where a
    settings file, a response file, an imported file, or an MSBuild expression was not read; and the rule families
    whose analyzer a test package or SDK the snapshot references may bring."""

    rules: list[str]
    truncated: bool
    families: tuple[str, ...] = ()


def inventory_with_rules(
    root: Path, paths: Iterable[str], *, left_out: Iterable[str] = ()
) -> tuple[dict[str, Any], ConfiguredRules]:
    """The inventory, and the rule IDs its EditorConfig and global AnalyzerConfig files configure with a
    `dotnet_diagnostic.<ID>.severity` key and its MSBuild files with a NoWarn, WarningsAsErrors, or WarningsNotAsErrors
    property, and that its rule sets name: each shaped as a rule ID, once, in the compiler's case, under its last
    spelling, the first MAX_RULES in path order. One of those files left unread, or named in `left_out`, the
    paths the snapshot holds no text of, configures none and leaves the rules not known to be all, as a response file
    does, which is never read. So do a settings file one of them names that neither `paths` nor `left_out` holds, and a
    file in either that an MSBuild file imports and no reader takes: both are matched by name alone, so a file outside
    the repository that shares its name with one inside counts as that one."""
    found = _Inventory()
    paths, left_out = sorted(paths, key=str.casefold), list(left_out)
    found.rules_truncated = any(_settings_handler(path) in RULE_HANDLERS for path in left_out) or any(
        _suffix(path).lower() == RESPONSE_FILE_SUFFIX for path in (*paths, *left_out)
    )
    for path in paths:
        posix = PurePosixPath(path)
        name = posix.name
        if name in CONFIG_FILES:
            found.tool(CONFIG_FILES[name], path)
            continue
        if _is_semgrep_rules(posix):
            found.tool("Semgrep", path)
            continue
        handler = _settings_handler(path)
        if handler is None:
            continue
        text = _text(root, path)
        if text is None or not _parsed(handler, found, path, text):
            # A file whose name names its tool still names it, so a reviewer can report that tool's coverage; an
            # MSBuild file, setup.cfg, tox.ini, pyproject.toml, or package.json may configure none, so it names none.
            if name in NAMED_BY_FILE:
                found.tool(NAMED_BY_FILE[name], path)
            found.unread(path)
            found.rules_truncated |= handler in RULE_HANDLERS
    held = {ordinal_fold(PurePosixPath(path).name) for path in (*paths, *left_out)}
    found.rules_truncated |= not (found.named <= held and found.imported.isdisjoint(held))
    return found.result(), ConfiguredRules(
        [found.rules[key] for key in sorted(found.rules)], found.rules_truncated, tuple(sorted(found.families))
    )


def _parsed(handler: Callable[[_Inventory, str, str], None], found: _Inventory, path: str, text: str) -> bool:
    """Whether `handler` read the file, listing what it found; False when its parser refused the content."""
    try:
        handler(found, path, text)
    except PARSE_ERRORS:
        return False
    return True


# The files whose text the inventory parses for settings, by name; MSBuild files and rule sets are read by their
# suffix and *.globalconfig files by their ending. The threat model's analyzer-inventory rows name each of them.
PARSED_BY_NAME: dict[str, Callable[[_Inventory, str, str], None]] = {
    ".editorconfig": _editorconfig,
    "ruff.toml": _toml,
    ".ruff.toml": _toml,
    "pyproject.toml": _toml,
    ".flake8": _ini,
    "setup.cfg": _ini,
    "tox.ini": _ini,
    ".shellcheckrc": _shellcheckrc,
    "shellcheckrc": _shellcheckrc,
    "package.json": _package_json,
}


# The readers of the files that configure .NET rules.
RULE_HANDLERS = frozenset({_msbuild, _ruleset, _editorconfig})


def _is_semgrep_rules(path: PurePosixPath) -> bool:
    """Whether a file is one of the repository's Semgrep rules. Semgrep takes a rule file by its pathlib suffixes, so
    one named only `.yml` is none."""
    return path.parts[:1] == (".semgrep",) and path.suffix.lower() in {".yml", ".yaml"}


def _settings_handler(path: str) -> Callable[[_Inventory, str, str], None] | None:
    """The reader of a file whose text the inventory parses for settings, by its name, or None."""
    posix = PurePosixPath(path)
    name, suffix = posix.name, _suffix(path).lower()
    if name in CONFIG_FILES or _is_semgrep_rules(posix):
        return None  # named by the file alone
    if suffix in MSBUILD_SUFFIXES:
        return _msbuild
    if suffix == ".ruleset":
        return _ruleset
    if name.endswith(".globalconfig"):
        return _editorconfig
    return PARSED_BY_NAME.get(name)


def reads_settings(path: str) -> bool:
    """Whether the inventory reads this snapshot file's text, so a lazy snapshot writes it before the inventory runs."""
    return _settings_handler(path) is not None


def tool_key(tool: str) -> str:
    """The one form two spellings of an analyzer's name share, whatever the tool's ecosystem: as NuGet compares package
    ids, so a spelling with a long s names another tool, as it names another package."""
    return ordinal_fold(tool)


def rule_key(rule: str) -> str:
    """The one form two spellings of an analyzer rule's ID share: as the .NET compiler lowers one."""
    return roslyn_lower(rule)


def tool_names(value: dict[str, Any]) -> list[str]:
    """The tool names an inventory lists."""
    return [entry["tool"] for entry in value["tools"]]


def configured_rule(rule: str) -> str | None:
    """A configured rule ID as the coverage check keeps it, an ASCII identifier no longer than the rule a finding may
    name: as spelled when it is one, else as the compiler lowers it when that is one, as `İDE0005` lowers to
    `ide0005`, which configures IDE0005; else None, a rule no finding could name."""
    if CONFIGURED_RULE.fullmatch(rule):
        return rule
    lowered = roslyn_lower(rule)
    return lowered if CONFIGURED_RULE.fullmatch(lowered) else None


def rule_family(rule: str) -> str | None:
    """A rule ID's family, its letters before its number as the compiler lowers them, or None for a rule that is not
    letters then digits."""
    match = RULE_ID.fullmatch(rule)
    return roslyn_lower(match[1]) if match else None


def rule_owners(rule: str, listed: Iterable[str]) -> list[str]:
    """The listed analyzers that a rule belongs to by a family the platform fixes, each as the platform spells it, never
    as the repository's files do; empty for a rule of any other family, or one whose analyzer is not listed. Names are
    matched without regard to case, as the inventory merges them, as NuGet compares them."""
    held = {tool_key(name) for name in listed}
    return sorted(name for name in RULE_FAMILIES.get(rule_family(rule) or "", ()) if tool_key(name) in held)


def platform_families(tool: str) -> list[str]:
    """The rule families an analyzer the platform fixes provides, which are the only ones it provides; empty for any
    other tool. The name is matched without regard to case, as the inventory merges names, as NuGet compares them."""
    key = tool_key(tool)
    return sorted(family for family, tools in RULE_FAMILIES.items() if key in {tool_key(name) for name in tools})


def in_dotnet_build(path: str) -> bool:
    """Whether a repository file is one the .NET compiler reads, whose analyzers `dotnet_diagnostic` keys configure
    (C# and Visual Basic source and script, and Razor pages, which compile to C#), or one of the build's own files
    that configure them (projects, `.props` and `.targets`, MSBuild response files, rule sets, `.editorconfig`, and
    global AnalyzerConfig files), by name in any case. Stated limit: a name is casefolded, so a crafted one whose
    suffix spells `.cs` with a long s counts as C# source too; that only lets the coverage check refuse a `known` rule
    on it that the settings configure, which fails closed."""
    name = PurePosixPath(path).name.casefold()
    return (
        _suffix(path).casefold() in DOTNET_BUILD_SUFFIXES or name == ".editorconfig" or name.endswith(".globalconfig")
    )
