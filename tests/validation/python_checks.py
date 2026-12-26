"""The Python static checks: ruff format and lint, mypy and its mypy_path, the noqa and type: ignore rules, the rule
against issue numbers in comments and docstrings, and the policies that hold the code's universal claims: every process
starts without git's repository-selecting variables, link_probe is the one link test, every ctypes foreign function a
module calls or hands out is declared, and only ctypes_bindings declares one or lays out a structure, no process
runner's result is discarded unchecked, a handler around a shared reader
catches the whole family of errors the reader raises on content, and no name is reached by a value: no dynamic lookup,
no owner-only callable referenced outside its owners, and no policed call given an argument its readers cannot
follow; no command-line option takes "" as its default or const; and no walk carries its visited set down its
recursion per path."""

from __future__ import annotations

import ast
import builtins
import contextlib
import functools
import hashlib
import importlib
import io
import os
import re
import sys
import tempfile
import tokenize
import tomllib
import unittest
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence, Set
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import Any, NamedTuple, TypeGuard

import file_presence
import python_reader
import type_check_roots
from bounded_process import REPOSITORY_VARIABLES
from call_tables import (
    EVENT_LOOP,
    EVENT_LOOP_STARTS,
    LAST,
    OTHER_OPENS,
    PATH_METHODS,
    PLAIN_FILE_OPENERS,
    PROCESS_STARTS,
    TEXT_METHODS,
    TEXT_OPENERS,
    ProcessStart,
    TextOpener,
)
from gh_shorthands import GH_VALUE_SHORTHANDS, shorthands
from git_client import (
    GLOBAL_VALUE_OPTIONS,
    GREP_VALUED_LONG,
    GREP_VALUED_SHORT,
    dashed_subcommand,
)
from github_client import LIMIT_OPTIONS
from job_pool import UNSPLIT_SUITE_WEIGHT, Job
from memoized_walk import MemoizedWalk
from path_containment import posix_within, relative_within
from python_names import TYPE_PARAMETERS, chosen_callee
from runtime_support import names_git
from text_lines import text_lines
from toolchain import find_mypy, find_ruff, mypy_job, ruff_job
from type_check_roots import (
    MYPY_PATH_PREFIX,
    PLATFORM_VARIABLE,
    PYPROJECT,
    TYPE_CHECK_ROOTS,
    MypyPathRefused,
    mypy_path_folders,
    shared_job_name,
    skill_job_name,
    strict_job_name,
    strict_type_check_areas,
    type_check_root,
)
from validation_support import (
    BUILTIN_NAMES,
    COMMON_PATH_FUNCTIONS,
    DEFINITIONS,
    INDIRECTION_ATTRIBUTES,
    INDIRECTION_CALLABLES,
    LOOKUP_HOOKS,
    MODULE_SCOPE,
    NAME_LOOKUPS,
    PARTIAL_CALLS,
    PATH_MODULES,
    REPOSITORY_ROOT,
    CallableResolver,
    ResolvedCall,
    UnreadablePython,
    attribute_lookups,
    bound_values,
    call_argument,
    docstring_ids,
    import_aliases,
    is_test_script,
    listed,
    literal_lookups,
    module_allowance,
    module_imports,
    nothing_read,
    parse_source,
    path_order,
    place_key,
    python_source,
    python_trees,
    qualified_name,
    relative,
    relative_import_aliases,
    repository_files,
    resolved_calls,
    resolved_references,
    scope_problems,
    scoped_nodes,
    scripts_put_on_path,
    skill_script_directories,
    under,
)

from deployer import platform_support

# Commands whose program the commands reader cannot read, by the scope that starts them, and why.
COMMANDS_ALLOWED = {
    "_standard_class": "looks a standard-library class up by its name for the policy reading it, and starts nothing",
}
INDIRECTION_ALLOWED = {
    "_standard_class": "looks the built-in or standard-library class a policy reads up by the qualified name the code "
    "under check gives it, and imports only a standard-library module",
}
# The strings that spell gh's --limit, by the scope that holds them, and why each is no gh listing.
GH_LIMIT_ALLOWED = {
    "LOG_VALUED": "holds git log's -L, the line range option, which takes a value; no gh call reads it",
}


DUPLICATION_ALLOWED = {
    "SUITE_NAME_PATTERNS": (
        "the lint policy pins pyproject.toml's ruff per-file-ignores as ruff reads them, globs in a TOML file that "
        "cannot import skills/ejryan89-skill-core/scripts/suite_names.py"
    ),
}
# The folder each type check keeps mypy's cache under, in a folder of its own, so no two mypy processes of a run share
# one. CI names a folder actions/cache restores between runs, so mypy reparses no standard-library stubs; unset, each
# check caches in a temporary folder removed when it ends, so a run writes nothing into the tree.
MYPY_CACHE_VARIABLE = "VALIDATION_MYPY_CACHE"
# Every Python file under these is checked with `ruff format --check` and `ruff check`; none is excluded, since
# pyproject.toml empties ruff's default exclusions.
FORMAT_ROOTS = ("deployer", "tools", "tests", "skills", ".claude/skills", "deploy.py", "conftest.py")
# A noqa comment names the codes it suppresses and says why after a dash, as in `noqa: F401 - <reason>`.
NOQA = re.compile(r"#\s*noqa\b", re.IGNORECASE)
NOQA_WITH_REASON = re.compile(r"#\s*noqa:\s*[A-Z]+[0-9]+(?:\s*,\s*[A-Z]+[0-9]+)*\s+-\s+\S")
# The codes a noqa comment names, separated by commas or spaces as ruff reads them.
NOQA_CODES = re.compile(r"#\s*noqa:\s*((?:(?a:[A-Z]+)[0-9]+[\s,]*)+)", re.IGNORECASE)
# Function complexity and length take no noqa: a function over either ceiling is split instead.
CEILING_CODES = frozenset({"C901", "PLR0915"})
# The areas mypy checks in strict mode, which pyproject.toml's [tool.validation] mypy-strict lists. Every type-check
# root is one, and none leaves, so each one here must stay listed there; a pull request that adds a root, such as a new
# skill's scripts, lists it there and here.
STRICT_TYPE_CHECK_AREAS = (
    "skills/ejryan89-skill-core/scripts",
    "deployer",
    "deploy.py",
    "tools",
    "tests",
    "conftest.py",
    "skills/audit-ai-config/scripts",
    "skills/audit-skill/scripts",
    "skills/curate-agent-memory/scripts",
    "skills/dotnet-dependencies/scripts",
    "skills/dotnet-format/scripts",
    "skills/ejryan89-code-review-core/scripts",
    "skills/flag-review-finding/scripts",
    "skills/github-activity-report/scripts",
    "skills/repo-cleanup/scripts",
    "skills/review-document/scripts",
    "skills/review-insights/scripts",
    "skills/update-pr-dashboard/scripts",
    ".claude/skills/audit-repository/scripts",
    ".claude/skills/change-skill/scripts",
    ".claude/skills/implement-change/scripts",
    ".claude/skills/review-repository/scripts",
    ".claude/skills/shepherd-pull-requests/scripts",
)
# The folders mypy passes over when it collects the files under a root it is given, by their names, which no setting
# changes: a file in one is type-checked by nothing.
MYPY_SKIPPED_FOLDERS = frozenset({"__pycache__", "site-packages", "node_modules"})
# A type: ignore names its error codes and states its reason in a comment after it: `# type: ignore[code]  # <why>`.
TYPE_IGNORE = re.compile(r"#\s*type:\s*ignore\b")
TYPE_IGNORE_WITH_REASON = re.compile(r"#\s*type:\s*ignore\[[a-z-]+(?:\s*,\s*[a-z-]+)*\]\s*#\s*\S")
# A comment or docstring states its reason in words, never as an issue number: a number after a hash sign, alone, in
# parentheses, or possessive, or after the word issue. A hash sign after a word or a slash, as in a fixture's
# owner/repo pull selector, is not one. It holds the Python under FORMAT_ROOTS except the fixture trees under
# tests/fixtures, which are review inputs, not this code.
ISSUE_REFERENCE = re.compile(r"(?<![\w/&#])#\d+\b|\bissues?\s+#?\d+\b", re.IGNORECASE)
ISSUE_REFERENCE_EXCLUDED = ("tests/fixtures",)


def comments(source: str) -> list[tokenize.TokenInfo]:
    """Each comment in the Python source, as tokenize reads it, so text in a string never counts as one."""
    return [token for token in tokenize.generate_tokens(io.StringIO(source).readline) if token.type == tokenize.COMMENT]


def file_comments(root: Path, path: Path, found: list[str]) -> list[tokenize.TokenInfo]:
    """Each comment in a Python file, or none when no policy can read it, which found then names."""
    try:
        return comments(python_source(path))
    except UnreadablePython as error:
        found.append(f"{path.relative_to(root).as_posix()} {error}")
    except (SyntaxError, tokenize.TokenError) as error:
        found.append(f"{path.relative_to(root).as_posix()} does not tokenize: {error}")
    return []


def noqa_without_reason(root: Path, files: list[Path]) -> list[str]:
    """Each `# noqa` comment that does not name its codes and state its reason after ` - `, as path:line."""
    if not any(path.suffix == ".py" for path in files):
        return [nothing_read("Python file", "noqa reason")]
    found: list[str] = []
    for path in sorted(files):
        if path.suffix != ".py":
            continue
        found.extend(
            f"{path.relative_to(root).as_posix()}:{token.start[0]}"
            for token in file_comments(root, path, found)
            if NOQA.search(token.string) and not NOQA_WITH_REASON.search(token.string)
        )
    return found


def ceiling_noqa(root: Path, files: list[Path]) -> list[str]:
    """Each noqa comment that suppresses the complexity or length ceiling, as path:line and the codes it names."""
    if not any(path.suffix == ".py" for path in files):
        return [nothing_read("Python file", "ceiling noqa")]
    found: list[str] = []
    for path in sorted(files):
        if path.suffix != ".py":
            continue
        for token in file_comments(root, path, found):
            named = sorted(noqa_codes(token.string) & CEILING_CODES)
            if named:
                found.append(
                    f"{path.relative_to(root).as_posix()}:{token.start[0]} suppresses {' and '.join(named)}; "
                    "split the function instead"
                )
    return found


def noqa_codes(comment: str) -> set[str]:
    """The codes the noqa comments in a comment name, in upper case."""
    return {
        code.upper() for match in NOQA_CODES.finditer(comment) for code in re.split(r"[\s,]+", match.group(1)) if code
    }


# A ratchet only goes down. The ceilings pyproject.toml sets on a function's complexity, statements, arguments, and
# positional arguments, and the number of blind excepts kept with a noqa, may fall as the code improves and never rise;
# a pull request that lowers one lowers its literal here in the same change.
CEILINGS = {
    "mccabe": {"max-complexity": 15},
    "pylint": {"max-statements": 50, "max-args": 17, "max-positional-args": 14},
}
# What a contributor does instead of raising each ceiling, named in the refusal.
CEILING_REMEDIES = {
    "max-complexity": "split the function instead",
    "max-statements": "split the function instead",
    "max-args": "group the arguments that travel together into a dataclass or an options object instead",
    "max-positional-args": "make the later parameters keyword-only instead",
}
BLIND_EXCEPT_CEILING = 13
BLIND_EXCEPT = "BLE001"


def blind_except_noqa(root: Path, files: list[Path]) -> list[str]:
    """Each noqa comment that keeps a blind except, as path:line."""
    found: list[str] = []
    for path in sorted(files):
        if path.suffix != ".py":
            continue
        found.extend(
            f"{path.relative_to(root).as_posix()}:{token.start[0]}"
            for token in file_comments(root, path, found)
            if BLIND_EXCEPT in noqa_codes(token.string)
        )
    return found


def ratchet_problems(lint: dict[str, Any], blind_excepts: list[str]) -> list[str]:
    """Each ceiling of the lint configuration missing, raised past its literal, or lowered below it, and the blind
    excepts kept with a noqa when there are more or fewer of them than theirs: a value below its literal could rise
    back to it unrefused, so the literal is lowered in the same change."""
    found: list[str] = []
    for table, ceilings in CEILINGS.items():
        for key, ceiling in ceilings.items():
            value = lint.get(table, {}).get(key)
            if not isinstance(value, int) or isinstance(value, bool) or value > ceiling:
                found.append(
                    f"[tool.ruff.lint.{table}] {key} is {value!r}; the ratchet holds it at {ceiling} or lower, so "
                    f"{CEILING_REMEDIES[key]}"
                )
            elif value < ceiling:
                found.append(
                    f"[tool.ruff.lint.{table}] {key} is {value}, below the ratchet's {ceiling}; lower its literal in "
                    f"CEILINGS to {value} in the same change"
                )
    if len(blind_excepts) > BLIND_EXCEPT_CEILING:
        found.append(
            f"{len(blind_excepts)} noqa comments keep a blind except, past the ratchet's {BLIND_EXCEPT_CEILING}; "
            f"catch the exceptions the code expects instead: {', '.join(blind_excepts)}"
        )
    elif len(blind_excepts) < BLIND_EXCEPT_CEILING:
        found.append(
            f"{len(blind_excepts)} noqa comments keep a blind except, below the ratchet's {BLIND_EXCEPT_CEILING}; "
            f"lower BLIND_EXCEPT_CEILING to {len(blind_excepts)} in the same change"
        )
    return found


# A comment that turns a check off for a file or a region instead of one finding on its line: mypy's inline
# configuration, such as ignore-errors; ruff's file-level noqa, which it also reads in flake8's spelling; ruff's range
# suppression, which turns the codes it names off until the comment that turns them on again, the complexity and
# length ceilings included; an isort skip, which ruff's import rules honor; and the formatter's off and skip markers.
# Each is refused with any spacing around its colons, since ruff reads a space before a colon as well as after it,
# which fails closed for the tools that read only one spacing.
PYTHON_SUPPRESSION = re.compile(
    r"#\s*(?:mypy\s*:|(?:ruff|flake8)\s*:\s*noqa\b|ruff\s*:\s*disable\b|(?:ruff\s*:\s*)?isort\s*:\s*(?:skip_file|off)\b"
    r"|fmt\s*:\s*(?:off|skip)\b|yapf\s*:\s*disable\b)",
    re.IGNORECASE,
)
# ruff reads its configuration from the nearest of these to each file, so one anywhere but the root's pyproject.toml
# would replace the rule set validation pins for every file beneath it.
RUFF_CONFIGURATION_FILES = frozenset({"ruff.toml", ".ruff.toml", "pyproject.toml"})


def python_suppression_problems(root: Path, files: list[Path]) -> list[str]:
    """Each comment that turns a Python check off beyond one finding on its line, and each ruff configuration file
    other than the root's pyproject.toml."""
    if not any(path.suffix == ".py" or path.name in RUFF_CONFIGURATION_FILES for path in files):
        return [nothing_read("Python file or ruff configuration", "Python suppression")]
    found: list[str] = []
    for path in sorted(files, key=lambda path: path.relative_to(root).as_posix()):
        name = path.relative_to(root).as_posix()
        if path.name in RUFF_CONFIGURATION_FILES and name != "pyproject.toml":
            found.append(f"{name} configures ruff; pyproject.toml at the repository root is its one configuration")
        if path.suffix != ".py":
            continue
        found += [
            f"{name}:{token.start[0]} turns a check off with {match.group(0)!r}; fix each finding at its cause"
            for token in file_comments(root, path, found)
            if (match := PYTHON_SUPPRESSION.search(token.string))
        ]
    return found


def type_ignore_without_reason(root: Path, files: list[Path]) -> list[str]:
    """Each `# type: ignore` comment that does not name its codes and state its reason after them, as path:line."""
    if not any(path.suffix == ".py" for path in files):
        return [nothing_read("Python file", "type-ignore reason")]
    found: list[str] = []
    for path in sorted(files):
        if path.suffix != ".py":
            continue
        found.extend(
            f"{path.relative_to(root).as_posix()}:{token.start[0]}"
            for token in file_comments(root, path, found)
            if TYPE_IGNORE.search(token.string) and not TYPE_IGNORE_WITH_REASON.search(token.string)
        )
    return found


def docstring_lines(source: str) -> list[tuple[int, str]]:
    """Each line of the module's, every class's, and every function's docstring, with its line number in the source."""
    lines: list[tuple[int, str]] = []
    for node in ast.walk(parse_source(source, "<docstrings>")):
        if not isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) or not node.body:
            continue
        first = node.body[0]
        if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
            segment = ast.get_source_segment(source, first.value) or ""
            lines += [(first.lineno + offset, line) for offset, line in enumerate(text_lines(segment))]
    return lines


def issue_numbers_in_comments(root: Path, files: list[Path]) -> list[str]:
    """Each comment or docstring line under the checked roots that cites an issue number, as path:line."""
    read = [
        path
        for path in sorted(files)
        if path.suffix == ".py"
        and any(posix_within(path.relative_to(root).as_posix(), prefix) for prefix in FORMAT_ROOTS)
        and not any(
            posix_within(path.relative_to(root).as_posix(), prefix, strict=True) for prefix in ISSUE_REFERENCE_EXCLUDED
        )
    ]
    if not read:
        return [nothing_read("Python file under the format roots", "issue-number comment")]
    found: list[str] = []
    for path in sorted(files):
        name = path.relative_to(root).as_posix()
        if (
            path.suffix != ".py"
            or not any(posix_within(name, prefix) for prefix in FORMAT_ROOTS)
            or any(posix_within(name, prefix, strict=True) for prefix in ISSUE_REFERENCE_EXCLUDED)
        ):
            continue
        try:
            source = python_source(path)
            lines = {number for number, line in docstring_lines(source) if ISSUE_REFERENCE.search(line)}
        except UnreadablePython as error:
            found.append(f"{name} {error}")
            continue
        lines |= {
            token.start[0]
            for token in comments(source)
            # The comment's own leading hash sign is not a citation, so the search starts after it.
            if ISSUE_REFERENCE.search(token.string[1:])
        }
        found += [f"{name}:{number}" for number in sorted(lines)]
    return found


def type_check_skipped_problems(root: Path, files: list[Path]) -> list[str]:
    """Each Python file under a root mypy checks that it would pass over: one in a folder named like a cache, an
    installed package, or a Node module, or in a folder whose name starts with a dot, which mypy never reads."""
    skill_scripts = skill_script_directories(root)
    checked = [
        (path, checked_from)
        for path in sorted(files, key=lambda path: path.relative_to(root).as_posix())
        if path.suffix == ".py" and (checked_from := type_check_root(root, path, skill_scripts)) is not None
    ]
    if not checked:
        return [nothing_read("Python file under a root mypy checks", "type-check-skipped")]
    problems: list[str] = []
    for path, checked_from in checked:
        if path == checked_from:
            continue
        relative = relative_within(path.parent, checked_from)
        skipped = [
            part
            for part in (() if relative is None else relative.parts)
            if part in MYPY_SKIPPED_FOLDERS or part.startswith(".")
        ]
        if skipped:
            problems.append(
                f"{path.relative_to(root).as_posix()} is in a folder named {skipped[0]}, which mypy passes over, so "
                "no type check reads it; move it"
            )
    return problems


def imports_a_sibling(path: Path, tree: ast.Module) -> bool:
    """Whether the module imports, by its bare name, another module in its own directory."""
    return any(
        file_presence.is_present(path.parent / f"{found.module.split('.')[0]}.py", other_is_absent=True)
        for found in module_imports(tree)
    )


# mypy_path_problems reads pyproject.toml by its name before its listing, so the empty-listing probe gives it a copy.
EMPTY_LISTING_SEEDS = {"mypy_path_problems": ("pyproject.toml",)}
# Readings over a listing whose empty answer is right, each because what reads them refuses it.
EMPTY_LISTING_ALLOWED = {
    "blind_except_noqa": "gives each kept blind-except noqa's place, which ratchet_problems counts against "
    "BLIND_EXCEPT_CEILING, so an empty reading is refused there as a count below the ratchet",
    "formatted_modules": "selects the modules ruff formats by their names for the policies that read them, each of "
    "which refuses when it selects none",
}


def mypy_path_problems(root: Path, files: list[Path]) -> list[str]:
    """mypy_path must name exactly the directories that modules reach outside mypy's own module resolution.

    Those are the skills' scripts directories a module or suite puts on sys.path, as a skill reaches a skill_deps
    sibling and the repository's tools reach audit-skill's inventory, and each directory outside a skill's
    scripts/ whose modules import a module beside them by its bare name, as the deployer suites import harness. A
    skill's scripts/ is checked from inside it, where such imports already resolve.
    """
    try:
        folders = mypy_path_folders(root / PYPROJECT)
    except MypyPathRefused as refused:
        return [f"{PYPROJECT}: {refused}"]
    configured = [f"{MYPY_PATH_PREFIX}{folder}" for folder in folders or []]
    expected: dict[str, str] = {}
    unreadable: list[str] = []
    skill_scripts = set(skill_script_directories(root))
    for path, _, tree in python_trees(sorted(path for path in files if path.suffix == ".py"), root, unreadable):
        relative_path = path.relative_to(root)
        for name in scripts_put_on_path(tree):
            expected.setdefault(
                f"$MYPY_CONFIG_FILE_DIR/skills/{name}/scripts", f"{relative_path.as_posix()} puts on sys.path"
            )
        if len(relative_path.parts) > 1 and path.parent not in skill_scripts and imports_a_sibling(path, tree):
            expected.setdefault(
                f"$MYPY_CONFIG_FILE_DIR/{relative_path.parent.as_posix()}",
                f"{relative_path.as_posix()} imports a module from by its bare name",
            )
    problems = unreadable + [
        f"pyproject.toml: [tool.mypy] mypy_path lacks {entry}, which {expected[entry]}"
        for entry in sorted(set(expected) - set(configured))
    ]
    problems += [
        f"pyproject.toml: [tool.mypy] mypy_path names {entry}, which no module puts on sys.path"
        for entry in sorted(set(configured) - set(expected))
    ]
    return problems


def strict_area_problems(root: Path, pinned: tuple[str, ...] = STRICT_TYPE_CHECK_AREAS) -> list[str]:
    """The strict list must be a list of type-check roots, each a skill's scripts/ directory or one of
    TYPE_CHECK_ROOTS, holding every pinned area, since an area never leaves it, and every root the tree has, since
    every root is checked in strict mode."""
    areas = strict_type_check_areas(root / PYPROJECT)
    if areas is None:
        return ["pyproject.toml: [tool.validation] mypy-strict must be a list of paths from the repository root"]
    skill_roots = {scripts.relative_to(root).as_posix() for scripts in type_check_skill_roots(root)}
    roots = skill_roots | set(TYPE_CHECK_ROOTS)
    problems = [
        f"pyproject.toml: [tool.validation] mypy-strict lacks {area}, which is checked in strict mode; an area "
        "joins the list and never leaves it, so fix the errors strict mode reports instead"
        for area in pinned
        if area not in areas
    ]
    present = skill_roots | {top for top in TYPE_CHECK_ROOTS if file_presence.is_there(root / top)}
    problems += [
        f"pyproject.toml: [tool.validation] mypy-strict lacks {area}, a type-check root; every root is checked in "
        "strict mode, so list it and fix the errors strict mode reports there"
        for area in sorted(present - set(areas) - set(pinned))
    ]
    problems += [
        f"pyproject.toml: [tool.validation] mypy-strict names {area}, which is no root validation type-checks"
        for area in areas
        if area not in roots
    ]
    problems += [
        f"pyproject.toml: [tool.validation] mypy-strict names {area} more than once"
        for area in sorted({area for area in areas if areas.count(area) > 1})
    ]
    return problems


# The Python whose universal claims the policies below hold: every non-test module under these folders and these files,
# the policies among them, and each validation program directly under VALIDATION_PROGRAMS, such as the runner, which
# claim_roots adds. claim_omissions states why the rest of the formatted Python is left out.
CLAIM_ROOTS = (
    "skills",
    "deployer",
    "deploy.py",
    "tools",
    ".claude/skills",
    "tests/validation",
    "conftest.py",
)
# The folder whose own modules, not those below it, are the programs Validation runs, tests/run_validation.py and the
# known-failure job's among them.
VALIDATION_PROGRAMS = "tests"


def is_validation_program(name: str) -> bool:
    """Whether the repository path `name` is a program Validation runs: a non-test Python module directly under
    VALIDATION_PROGRAMS."""
    path = PurePosixPath(name)
    return path.suffix == ".py" and path.parent.as_posix() == VALIDATION_PROGRAMS and not is_test_script(path)


def claim_roots(root: Path, files: list[Path]) -> tuple[str, ...]:
    """CLAIM_ROOTS and each validation program among files."""
    names = [path.relative_to(root).as_posix() for path in files]
    return (*CLAIM_ROOTS, *sorted(name for name in names if is_validation_program(name)))


def claim_files(root: Path, files: list[Path]) -> list[Path]:
    """The non-test Python modules claim_roots names among files, in path order."""
    roots = claim_roots(root, files)
    found = [
        path
        for path in files
        if path.suffix == ".py" and not is_test_script(path) and under(path.relative_to(root).as_posix(), roots)
    ]
    return sorted(found, key=lambda path: path_order(path.relative_to(root)))


def formatted_modules(root: Path, files: list[Path]) -> list[str]:
    """The repository path of each non-test Python module ruff checks: the Python a policy whose rule speaks of the
    repository's Python is held to."""
    names = [path.relative_to(root).as_posix() for path in files if path.suffix == ".py" and not is_test_script(path)]
    return [name for name in names if under(name, FORMAT_ROOTS)]


def claim_omissions() -> dict[str, str]:
    """The parts of the formatted Python the claim policies leave out, each with its reason."""
    return {
        "tests": "the suites' support and fixture trees start processes, make links, and parse the input the code "
        "under test refuses, to test that it refuses them",
    }


def sanctioned_problems(name: str, tree: ast.Module, allowance: str, found: list[tuple[int, str, str]]) -> list[str]:
    """Each finding, as its line, the scope holding it, and its refusal, that the module's allowance does not
    sanction, then each entry that sanctions nothing, and an allowance that is no dictionary of reasons."""
    allowed = module_allowance(tree, allowance)
    problems: list[str] = []
    if allowed is None:
        problems.append(f"{name}: {allowance} must map each function, class, or assignment to its reason")
        allowed = {}
    problems += [f"{name}:{line} {refusal}" for line, scope, refusal in found if scope not in allowed]
    problems += [
        f"{name}: {allowance} allows {scope}, which holds nothing it sanctions; remove the entry"
        for scope in sorted(set(allowed) - {scope for _, scope, _ in found})
    ]
    return problems


def resolves_to(qualified: str, name: str) -> bool:
    """Whether a qualified name is `name`, reached as itself or through the package a module imports it from."""
    return qualified == name or qualified.endswith(f".{name}")


# Every process the repository starts runs without git's repository-selecting variables. ejryan89-skill-core's
# bounded_process starts it so; a start anywhere else passes an environment that module's without_repository_variables
# built, or states why in a module-level PROCESS_ENV_ALLOWED = {scope: reason}. The starts are call_tables'
# PROCESS_STARTS: one that takes no environment inherits this process's, and one that clears it itself needs none. A
# name holds a cleared environment only while every read of it in the module, a closure's included, leaves the
# mapping with no key from elsewhere; a reach through globals() or vars() is not read.
CLEARED_ENVIRONMENT = "bounded_process.without_repository_variables"
PROCESS_RUNNER = "skills/ejryan89-skill-core/scripts/bounded_process.py"
PROCESS_ENV_ALLOWANCE = "PROCESS_ENV_ALLOWED"
# The methods a cleared environment may be called by on its own name, which read it, copy it, or remove keys, and so
# add none.
ENVIRONMENT_READS = frozenset({"clear", "copy", "get", "items", "keys", "pop", "popitem", "values"})


def _clears(value: ast.expr | None, resolver: CallableResolver) -> bool:
    """Whether an expression is a call of without_repository_variables."""
    return isinstance(value, ast.Call) and resolves_to(resolver.name(value.func), CLEARED_ENVIRONMENT)


def _clear_key(key: ast.expr | None) -> bool:
    """Whether a key is a constant that names none of git's repository-selecting variables, in any case."""
    return (
        isinstance(key, ast.Constant) and isinstance(key.value, str) and key.value.upper() not in REPOSITORY_VARIABLES
    )


def _clear_mapping(value: ast.expr) -> bool:
    """Whether an expression is a dict literal whose every key is clear, so adding it to an environment adds none of
    git's repository-selecting variables; a `**` unpacking in it adds keys no one can read."""
    return isinstance(value, ast.Dict) and all(_clear_key(key) for key in value.keys)


def _updated_name(node: ast.AST) -> tuple[ast.Name, bool] | None:
    """The name a statement or call changes in place, with whether the change is proven to add no repository variable:
    an `update` of clear dict literals and clear keywords, a `setdefault` or a subscript assignment of a clear key, or
    `|=` a clear dict literal. None for a node that changes no name in place."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
        if node.func.attr == "update":
            proven = all(_clear_mapping(argument) for argument in node.args) and all(
                keyword.arg is not None and keyword.arg.upper() not in REPOSITORY_VARIABLES for keyword in node.keywords
            )
            return node.func.value, proven
        if node.func.attr == "setdefault":
            return node.func.value, bool(node.args) and _clear_key(node.args[0])
    if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store) and isinstance(node.value, ast.Name):
        return node.value, _clear_key(node.slice)
    if isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name):
        return node.target, isinstance(node.op, ast.BitOr) and _clear_mapping(node.value)
    return None


def _keeps_clear(node: ast.Name, parents: dict[int, ast.AST], given: set[int]) -> bool:
    """Whether a read of a name leaves the mapping bound to it without a key it did not hold, or with only clear ones:
    the environment a process start is given, a subscript that reads, deletes, or assigns a clear key, a membership
    test, an ENVIRONMENT_READS method called on it, or an update or a setdefault proven clear. Any other read hands the
    mapping on, to another name, a call, a container, or a stored or unbound method, which may change it unseen."""
    if id(node) in given:
        return True
    parent = parents.get(id(node))
    if isinstance(parent, ast.Subscript) and parent.value is node:
        updated = _updated_name(parent)
        return updated is None or updated[1]
    if isinstance(parent, ast.Compare):
        return any(
            item is node and isinstance(operator, ast.In | ast.NotIn)
            for operator, item in zip(parent.ops, parent.comparators, strict=True)
        )
    if not (isinstance(parent, ast.Attribute) and isinstance(call := parents.get(id(parent)), ast.Call)):
        return False
    if call.func is not parent:
        return False
    if parent.attr in ENVIRONMENT_READS:
        return True
    updated = _updated_name(call)
    return updated is not None and updated[1]


def _cleared_names(tree: ast.Module, resolver: CallableResolver, given: set[int]) -> set[tuple[int, str]]:
    """Each name, by the scope that binds it, bound only to an environment without_repository_variables builds and
    changed in place, if at all, only by keys that name none of git's repository-selecting variables, wherever in the
    module the name is read, closures included. A parameter is bound by the caller, and a type parameter to a type, so
    neither is one. An update in place, such as `env.update(...)`, `env[key] = ...`, or `env |= ...`, keeps the name
    cleared only when every key it can add is such a constant, as `env.update({"LC_ALL": "C"})`; one that adds keys from
    elsewhere, such as `env.update(os.environ)`, does not, and neither does a read that hands the mapping on
    (_keeps_clear)."""
    assigned: dict[int, ast.expr] = {}
    augmented: dict[int, ast.AugAssign] = {}
    parents: dict[int, ast.AST] = {}
    for node in ast.walk(tree):
        parents |= {id(child): node for child in ast.iter_child_nodes(node)}
        if isinstance(node, ast.Assign):
            assigned |= {id(target): node.value for target in node.targets if isinstance(target, ast.Name)}
        elif isinstance(node, ast.AnnAssign | ast.NamedExpr) and node.value is not None:
            assigned[id(node.target)] = node.value
        elif isinstance(node, ast.AugAssign):
            augmented[id(node.target)] = node
    bound: dict[tuple[int, str], list[bool]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.arg):
            name, cleared = node.arg, False
        elif isinstance(node, TYPE_PARAMETERS):
            name, cleared = node.name, False
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            # A proven augmented union leaves the name as its bindings make it; an unproven one makes it not cleared.
            change = _updated_name(augmented[id(node)]) if id(node) in augmented else None
            name = node.id
            cleared = change[1] if change is not None else _clears(assigned.get(id(node)), resolver)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            name, cleared = node.id, _keeps_clear(node, parents, given)
        else:
            continue
        scope = resolver.scopes.get(id(node))
        if scope is not None and (owner := scope.owner(name)) is not None:
            bound.setdefault((id(owner), name), []).append(cleared)
    return {key for key, values in bound.items() if all(values)}


def _cleared_here(env: ast.expr | None, resolver: CallableResolver, cleared: set[tuple[int, str]]) -> bool:
    """Whether a start's environment is a name cleared by the scope the start runs in, a comprehension's enclosing
    one for a start inside a comprehension, rather than by an enclosing function or the module."""
    if not isinstance(env, ast.Name) or (scope := resolver.scopes.get(id(env))) is None:
        return False
    while scope.is_comprehension and scope.parent is not None:
        scope = scope.parent
    return scope.owner(env.id) is scope and (id(scope), env.id) in cleared


def _process_start(call: ast.Call, resolver: CallableResolver) -> tuple[str, ProcessStart] | None:
    """The PROCESS_STARTS entry a call names, through the module's imports or, for an event loop's runner, by its
    method on any receiver, with its name, or None."""
    named = resolver.name(call.func)
    if named in PROCESS_STARTS:
        return named, PROCESS_STARTS[named]
    if isinstance(call.func, ast.Attribute) and call.func.attr in EVENT_LOOP_STARTS:
        method = f"{EVENT_LOOP}.{call.func.attr}"
        return method, PROCESS_STARTS[method]
    return None


def _environment_argument(call: ast.Call, start: ProcessStart) -> ast.expr | None:
    """The environment a process start is given, or None when it is given none or can take none."""
    if start.environment is None:
        return None
    position, keyword = start.environment
    if position != LAST:
        return call_argument(call, position, keyword)
    last = call.args[-1] if call.args and not isinstance(call.args[-1], ast.Starred) else None
    return call_argument(call, None, keyword) or last


def process_environment_problems(root: Path, files: list[Path]) -> list[str]:
    """Each process start outside bounded_process whose environment may keep git's repository-selecting variables,
    that no PROCESS_ENV_ALLOWED entry sanctions: one given no env, which inherits this process's, or an env that is
    neither a without_repository_variables call nor a name its function binds only to one."""
    problems: list[str] = []
    paths = [path for path in claim_files(root, files) if path.relative_to(root).as_posix() != PROCESS_RUNNER]
    if not paths:
        return [nothing_read("non-test Python module under the claim roots", "process environment")]
    for _, name, tree in python_trees(paths, root, problems):
        resolver = CallableResolver(tree)
        starts = [
            (node, scope, named, _environment_argument(node, named[1]))
            for node, scope in scoped_nodes(tree.body)
            if isinstance(node, ast.Call) and (named := _process_start(node, resolver)) is not None
        ]
        cleared = _cleared_names(tree, resolver, {id(env) for *_, env in starts if isinstance(env, ast.Name)})
        found: list[tuple[int, str, str]] = []
        for node, scope, (start, table), env in starts:
            if table.clears or _clears(env, resolver) or _cleared_here(env, resolver, cleared):
                continue
            given = "no env, so it keeps" if env is None else "an env that may keep"
            found.append(
                (
                    node.lineno,
                    scope,
                    f"starts {start} with {given} git's repository-selecting variables; run it through "
                    "ejryan89-skill-core's bounded_process, pass env=without_repository_variables(...), or state why "
                    f"in {PROCESS_ENV_ALLOWANCE}",
                )
            )
        problems += sanctioned_problems(name, tree, PROCESS_ENV_ALLOWANCE, found)
    return problems


# ejryan89-skill-core's link_probe is the one test of whether a path is a link, and reads a symbolic link and a Windows
# junction alike, where is_symlink and islink see no junction. deployer/platform_support.py's is_junction delegates to
# it, so a call of that wrapper is no other test. Any other test states why in a module-level
# LINK_TEST_ALLOWED = {scope: reason}, as where a symbolic link and a junction must be told apart.
LINK_TESTS = frozenset({"is_symlink", "islink", "is_junction", "isjunction", "st_file_attributes"})
LINK_PROBE = "skills/ejryan89-skill-core/scripts/link_probe.py"
LINK_WRAPPER = "platform_support.is_junction"
LINK_TEST_ALLOWANCE = "LINK_TEST_ALLOWED"


def _link_test(node: ast.expr, aliases: dict[str, str]) -> str | None:
    """The link test a node names, as an attribute, an imported name, or a literal name a lookup literal_lookups
    reads, a hasattr test among them, gives, as `vars(os.path)["islink"]` names os.path.islink; or None."""
    if isinstance(node, ast.Attribute):
        named = [qualified_name(node, aliases) or node.attr]
    elif isinstance(node, ast.Name) and node.id in aliases:
        named = [aliases[node.id]]
    else:
        named = [
            f"{owner}.{literal}" if (owner := qualified_name(lookup.receiver, aliases)) else literal
            for lookup, literal in literal_lookups(
                node, lambda function: [qualified_name(function, aliases)], tests=True
            )
        ]
    for name in named:
        test = name.rpartition(".")[2]
        if test in LINK_TESTS and not resolves_to(name, LINK_WRAPPER):
            return test
    return None


def link_test_problems(root: Path, files: list[Path]) -> list[str]:
    """Each link test outside link_probe that no LINK_TEST_ALLOWED entry sanctions: an is_symlink, islink,
    is_junction, or isjunction, or a read of st_file_attributes, which holds the reparse-point half of the test."""
    problems: list[str] = []
    paths = [path for path in claim_files(root, files) if path.relative_to(root).as_posix() != LINK_PROBE]
    if not paths:
        return [nothing_read("non-test Python module under the claim roots", "link test")]
    for _, name, tree in python_trees(paths, root, problems):
        aliases = import_aliases(tree)
        found = [
            (
                node.lineno,
                scope,
                f"tests for a link with {test}; call ejryan89-skill-core's link_probe, the one link test, which reads "
                f"a symbolic link and a junction alike, or state why in {LINK_TEST_ALLOWANCE}",
            )
            for node, scope in scoped_nodes(tree.body)
            if isinstance(node, ast.expr) and (test := _link_test(node, aliases))
        ]
        problems += sanctioned_problems(name, tree, LINK_TEST_ALLOWANCE, found)
    return problems


# A command-line value is never "": an option whose default is "" reads the same given an empty value as left out, so
# `--canary-home ""` from a caller whose variable was unset deployed into the real home, and one whose const is "" reads
# the same given an empty value as given bare. The policy refuses a literal "", however quoted or joined, or an f-string
# that fills in nothing, given as the default or const keyword of any add_argument call, on any receiver: a parser's, a
# group's, or a subcommand's. A site that must keep one states
# why in a module-level OPTION_DEFAULT_ALLOWED = {option: reason}, keyed by the call's first name as written, such as
# "--protected" or a positional's "name"; a call whose first name is no string literal cannot be sanctioned.
#
# Stated limits, which a syntactic read does not settle: a default given through a name or a call, as `default=EMPTY`
# or `default=str()`, one given by set_defaults, an empty default given to every option at once by
# `ArgumentParser(argument_default="")`, a blank default such as " ", and a None default read by truthiness, as
# `if options.x:` or `options.x or fallback`, which reads an empty value as left out too. An add_argument reached
# through an alias, as `add = parser.add_argument`, and one given its arguments by a * or ** unpacking are no gap:
# policed_call_problems refuses both.
OPTION_DEFAULT_ALLOWANCE = "OPTION_DEFAULT_ALLOWED"
EMPTY_OPTION_VALUES = {
    "default": "so the option given an empty value reads as the option left out; default to None and test it with "
    "`is not None`",
    "const": "so the option given an empty value reads as the option given bare; give the bare form a value no "
    "command line can type",
}


def _empty_option_values(tree: ast.Module) -> list[tuple[int, str | None, str]]:
    """Each add_argument keyword that gives an option an empty default or const, as its line, the call's first name
    when it is a string literal, and the keyword, in line order."""
    found: list[tuple[int, str | None, str]] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        if node.func.attr != "add_argument":
            continue
        first = node.args[0] if node.args else None
        option = first.value if isinstance(first, ast.Constant) and isinstance(first.value, str) else None
        found += [
            (node.lineno, option, keyword.arg)
            for keyword in node.keywords
            if keyword.arg in EMPTY_OPTION_VALUES and _empty_string(keyword.value)
        ]
    return sorted(found, key=lambda item: item[0])


def _empty_string(node: ast.expr) -> bool:
    """Whether a node is a literal empty string: "", however quoted or joined, or an f-string that fills in nothing."""
    if isinstance(node, ast.JoinedStr):
        return not node.values
    return isinstance(node, ast.Constant) and isinstance(node.value, str) and not node.value


def option_default_problems(root: Path, files: list[Path]) -> list[str]:
    """Each add_argument that gives an option the default "" or the const "" and no OPTION_DEFAULT_ALLOWED entry
    sanctions, then each entry that sanctions nothing, and an allowance that is no dictionary of reasons."""
    claimed = claim_files(root, files)
    if not claimed:
        return [nothing_read("non-test Python module under the claim roots", "option default")]
    problems: list[str] = []
    for _, name, tree in python_trees(claimed, root, problems):
        allowed = module_allowance(tree, OPTION_DEFAULT_ALLOWANCE)
        if allowed is None:
            problems.append(f"{name}: {OPTION_DEFAULT_ALLOWANCE} must map each option to its reason")
            allowed = {}
        sanctioned: set[str] = set()
        for line, option, keyword in _empty_option_values(tree):
            if option is None:
                problems.append(
                    f'{name}:{line} gives an option whose first name is no string literal the {keyword} "", which '
                    f"{OPTION_DEFAULT_ALLOWANCE} cannot name; name the option with a string literal first"
                )
            elif option in allowed:
                sanctioned.add(option)
            else:
                problems.append(
                    f'{name}:{line} gives {option} the {keyword} "", {EMPTY_OPTION_VALUES[keyword]}, or state why in '
                    f"{OPTION_DEFAULT_ALLOWANCE}"
                )
        problems += [
            f"{name}: {OPTION_DEFAULT_ALLOWANCE} allows {option}, which holds nothing it sanctions; remove the entry"
            for option in sorted(set(allowed) - sanctioned)
        ]
    return problems


# ejryan89-skill-core's path_containment.resolved_path is the one resolution of a path taken from input or the
# environment, and strictly_resolved_path the one strict resolution: Python 3.12's Path.resolve raises RuntimeError on
# a symbolic link loop, strict or not, which no handler of OSError catches, so the run ends in a traceback's place with
# `FAILED RuntimeError`, where from 3.13 on the loop is left unresolved, or raises OSError when strict. The policy
# refuses a path's resolve, as a method on any receiver or as pathlib's Path.resolve named, called or not, in a module
# under RESOLVE_ROOTS, except on a receiver built from `__file__`, which names a script's own file, on self or cls,
# whose class may define a resolve of its own, and on a name an import binds to a module, a module's function such as
# `source_ref.resolve`: a name `import x` binds, one `from . import x` binds, and one `from package import x` binds
# where the files the policy is given hold that module, as `deployer/source_ref.py` is for
# `from deployer import source_ref`. A name any other from-import binds, as `from cfg import ROOT` does, may be a path,
# so its resolve is refused. A listing that holds no module under RESOLVE_ROOTS is refused too, since a policy that
# read nothing checked nothing. Any other site states why in a module-level RESOLVE_ALLOWED = {scope: reason}.
#
# A resolve named to be called through a name, as `r = p.resolve` or `(lambda r=Path.resolve: r(p))()`, is refused
# where it is named.
#
# Stated limits, which no reading of a module's syntax tree settles: a resolve looked up by name, as
# `getattr(p, "resolve")` or `operator.methodcaller("resolve")`, and a receiver that merely contains `__file__`, as
# `(Path(__file__).parent / name).resolve()` or `Path(os.environ.get("X", __file__)).resolve()`, which is read as the
# script's own file.
RESOLVE_ROOTS = ("skills", ".claude/skills", "deployer", "tools")
PATH_CONTAINMENT = "skills/ejryan89-skill-core/scripts/path_containment.py"
PATH_CLASSES = frozenset({"pathlib.Path", "pathlib.PurePath", "pathlib.PosixPath", "pathlib.WindowsPath"})
RESOLVE_ALLOWANCE = "RESOLVE_ALLOWED"


def _names_bound_to_modules(tree: ast.Module, path: Path, root: Path, held: frozenset[str]) -> frozenset[str]:
    """Each name an import of the module binds to a module, anywhere in it: every name `import x` binds, every name
    `from . import x` binds, and a name `from package import x` binds where `held`, the files the policy is given
    relative to `root`, holds `x` as a module of that package, from the repository's root or the module's own folder
    for an absolute import, or from the package a relative one names. A relative import is read through
    validation_support's relative_import_aliases, so one in a module of no package, or one that climbs past the top of
    its package, binds nothing, as Python refuses both."""
    found: set[str] = set()
    package = _module_name(root, path).rpartition(".")[0]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.asname or alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level:
            bound = relative_import_aliases(ast.Module(body=[node], type_ignores=[]), package)
            for name, dotted in bound.items():
                folder = dotted.replace(".", "/")
                if node.module is None or f"{folder}.py" in held or f"{folder}/__init__.py" in held:
                    found.add(name)
        elif isinstance(node, ast.ImportFrom):
            package_folder = (node.module or "").replace(".", "/")
            for alias in node.names:
                folders = [
                    (base / package_folder / alias.name).relative_to(root).as_posix() for base in (root, path.parent)
                ]
                if any(f"{folder}.py" in held or f"{folder}/__init__.py" in held for folder in folders):
                    found.add(alias.asname or alias.name)
    return frozenset(found)


def _resolves_a_path(node: ast.expr, aliases: dict[str, str], imported: frozenset[str]) -> bool:
    """Whether a node is a path's resolve: pathlib's Path.resolve, called or named, or a resolve method on a receiver
    that is neither built from `__file__`, nor self or cls, nor a name an import binds to a module other than a
    pathlib class, a module's function, which `_names_bound_to_modules` reads."""
    if not (isinstance(node, ast.Attribute) and node.attr == "resolve"):
        return False
    receiver = node.value
    if qualified_name(receiver, aliases) in PATH_CLASSES:
        return True
    if any(isinstance(part, ast.Name) and part.id == "__file__" for part in ast.walk(receiver)):
        return False
    return not (isinstance(receiver, ast.Name) and (receiver.id in ("self", "cls") or receiver.id in imported))


def resolve_problems(root: Path, files: list[Path]) -> list[str]:
    """Each resolve of a path under RESOLVE_ROOTS outside path_containment that no RESOLVE_ALLOWED entry sanctions."""
    problems: list[str] = []
    paths = [
        path
        for path in claim_files(root, files)
        if under(path.relative_to(root).as_posix(), RESOLVE_ROOTS)
        and path.relative_to(root).as_posix() != PATH_CONTAINMENT
    ]
    if not paths:
        # No module read is no evidence that none resolves a path outside path_containment.
        return [nothing_read("module under the roots it reads", "resolve")]
    held = frozenset(path.relative_to(root).as_posix() for path in files)
    for path, name, tree in python_trees(paths, root, problems):
        aliases, imported = import_aliases(tree), _names_bound_to_modules(tree, path, root, held)
        found = [
            (
                node.lineno,
                scope,
                "resolves a path with Path.resolve, which raises RuntimeError on a symbolic link loop on Python 3.12, "
                "past every handler of OSError; call ejryan89-skill-core's path_containment.resolved_path, or "
                f"strictly_resolved_path for a strict resolve, or state why in {RESOLVE_ALLOWANCE}",
            )
            for node, scope in scoped_nodes(tree.body)
            if isinstance(node, ast.expr) and _resolves_a_path(node, aliases, imported)
        ]
        problems += sanctioned_problems(name, tree, RESOLVE_ALLOWANCE, found)
    return problems


# ejryan89-skill-core's file_presence is the one reader of whether a path a reader may find absent is there, and of what
# a folder holds, and lets a stat or a listing that fails through, where every presence predicate returns False on an
# OSError from Python 3.14 on and Path.glob matches nothing in a folder it cannot list from 3.15 on. A predicate's False
# reaches an answer by more spellings than any list holds, so the policy pins the one form it accepts: it refuses every
# presence predicate outside file_presence and link_probe however its answer is used, as the link-test policy refuses
# each link test, called or named uncalled, as `map(os.path.exists, ps)` or `check = Path.exists` hands one on, or
# looked up by a literal name, as `getattr(p, "exists")` or `operator.methodcaller("exists")(p)` is. A presence
# predicate is a method of that name on any receiver, or a path module's function or os.access through the module's
# imports.
#
# tree_reader.TreeReader's present, folder, there, and occupied, on any receiver, and atomic_file's
# present_when_replaced, through the module's imports, are read as the file_presence tests they wrap, is_present,
# is_directory, is_there, is_occupied, and is_present, in each rule below.
#
# file_presence's is_present and is_directory given other_is_absent=True, or given it through a `**` that may hold it,
# read something of another kind as nothing there, which a reader that passes over other kinds asks for, and a refusal
# on their False names that kind as missing, where file_presence.refusal_reason and require name each cause. So the
# policy follows such a test's answer to each refusal it reaches: through `not`, `and`, `or`, a conditional expression,
# a comparison with True, False, None, zero, or an empty value, `len` or `bool` of it, a comparison of two answers as
# either answer, a comprehension, a filter, `any`, `all`, or `next` of one, a call that keeps a collection's items, and
# every name its scope binds to any of them, where a name its scope also binds to an empty value is, when true, true
# under the tests that guard its other bindings. A reading that finds no path, as a search that found none, or more than
# one, refuses, names no path as missing. A refusal is a branch that raises an error of its own, or that returns or
# yields a message of more than one word, the yield anywhere in a simple statement's expressions, as
# `print((yield msg))`, or
# records one, as a call's argument, the call a statement of its own, awaited as one or as any assignment's value or a
# return's, or, unless it builds a value, a built-in's, a str method's, a path's, or a class's by a capitalized name,
# assigned or returned as it is, by an augmented assignment, or by a store into an attribute or into an item keyed by
# anything but a string literal, as `problems.extend([...])`, `await report(...)`, `done = await report(...)`,
# `done = report(...)`, `return await report(...)`, `problems += [...]`, or `problems[p] = "..."` do, but
# `path = Path("Program Files")` does not, the message given
# as the value itself, an arm of a conditional expression, a value of an `and` or an `or`, a method called on it, a
# string literal's `join` of messages, or an element, a starred element, a dictionary's key or value, a comprehension's
# element, key, or value, or what a subscript takes from one, at any depth;
# taken by an if, its else, a conditional expression, a comprehension's filter, or a match's case that leaves one truth
# of its subject, or of an item of a tuple or list it matches, at any depth, or that a name its scope binds once to
# one spells, when the truths it may match lose those earlier unguarded cases took: True or one, False, None, or zero,
# signed or not, `bool(...)` or `int(...)` of one, by any name the imports give it, an `|` of them, a capture of one by
# `as`, or of a tuple item a sequence pattern's item at the same place, counted from the front before a star and from
# the back after it, and anything after a case that took the other truth, an empty string, which no answer equals,
# matching neither,
# a guard read as an `and` and so as a test of its own; an assert given a message, as a refusal's message is read; a
# while whose body, or whose else, refuses; an if with no else whose branch leaves, and a match whose every case leaves,
# whose False goes on, through the rest of its block and any loop or block around it, to such a raise or returned
# message, returning no other value but under an if or in a loop of its own. A refusal whose test also needs
# file_presence.is_occupied or is_there to find something at the same path names another kind there, never nothing, so
# it passes.
#
# It also refuses a glob, an os.walk or a path's walk that ignores the folders it cannot list, a removal that discards
# its errors, a walk or removal whose error callback is a lambda that calls nothing, a log named uncalled, as `print` or
# `logger.warning`, or a function of the module that only logs, and an except clause or a contextlib.suppress, naming
# its exceptions directly or through a name the module binds to a literal tuple of them, that answers a failed stat,
# listing, or read with nothing: a branch that only logs, or binds local names, by an assignment, an augmented one, or a
# tuple or list target, to a value that calls nothing, before its empty answer, a warn imported from warnings read as
# the log it is, or a return of a name whose last binding before the try is an empty value; before a continue or a
# break, which a binding outlives, only names its function never reads. A suppress takes the errors of the items a
# `with` enters after it, as `with suppress(OSError), open(p) as h:` does, as well as its body's, and one an ExitStack's
# enter_context enters or push pushes, called on the stack, on a name bound to it, or unbound on the class with the
# stack first, those of the rest of the `with` that holds the stack, by its target or as its item, and of the whole
# body of each loop around the call, which its next pass runs; a suppress is read where it is called, its errors given
# starred included, in either arm of a conditional expression, or through a name any binding of which may give one, an
# item of a literal tuple or list unpacked and a parameter's default included, in the innermost of its scope and the
# functions around it that binds the name, an import there binding one of another module, or at the module's level
# where none does, in a function that declares it global included. Any such site outside
# file_presence and link_probe states why in a module-level PRESENCE_ALLOWED = {scope: reason}, as where the caller just
# made the path.
#
# Stated limits, which no reading of a module's syntax tree settles: a predicate looked up by a name computed at run
# time, as `getattr(p, name)`; a test's answer held in an attribute or another scope, as a collection one function keeps
# by it and its caller refuses on, or returned by a function the refusal calls; a message built in a name before the
# branch that records it, and a message of one word, which reads as a value; a message nested in another call's
# arguments, which reads as that call's value, and one stored under a key spelled as a string literal, which reads as a
# field's, as `cfg["title"] = "Untitled document"` does; an error callback that calls anything, which may raise; a
# handler's exceptions named through a name the module does not bind to one literal tuple; a returned name bound to an
# empty value inside the try; a suppress held in an attribute, returned by a function, imported from another module,
# bound through `nonlocal`, or unpacked from anything but a literal tuple or list of the same length, one entered on an
# ExitStack that a `with` in another scope holds, one given to enter_context or push by keyword, and a stat after the
# statement that enters it in a loop's else or in a try's handler or finally; a message nested in a call that builds a
# value, assigned or returned, which reads as that value, a method of any receiver whose name is a built-in's, a str
# method's, or a path's among them, as `parser.exit(2, msg)`, and the built-ins that record, `exit`, `quit`, and
# `input`, assigned or returned; a yield in an `assert` or in a compound statement's test, as `if (yield msg):` or
# `assert (yield msg)`; a `case None:`, read as taking every false answer, as it takes a search that found nothing,
# though it never matches a False; and a match on
# a tuple holding a starred item, on a name bound to a tuple more than once or at the module's top level, or a case
# whose pattern is an `|` of sequence patterns, which reads no item's truth. A parameter's default is read in its own
# function's scope, where Python evaluates it in the scope around, so a suppress given as `def g(quiet=quiet):` leads
# back to its own name and is not read. A suppress the module binds to a name a class's type parameter hides in the
# class's methods is read as the module's, so the policy refuses there what it should pass. The link tests are no
# presence predicates here: LINK_TESTS refuses each outside link_probe however its answer is used, and link_probe lets a
# failed stat through.
PRESENCE_PREDICATES = frozenset(
    {"exists", "is_file", "is_dir", "is_mount", "is_socket", "is_fifo", "is_block_device", "is_char_device"}
)
# The path modules' functions of these names read presence, as os.path's do on every platform.
PRESENCE_FUNCTIONS = frozenset(
    {f"{module}.{name}" for module in PATH_MODULES for name in ("exists", "lexists", "isfile", "isdir", "ismount")}
    | {"os.access"}
)
# The file_presence tests that read something of another kind as nothing there when given other_is_absent=True, which
# a refusal on their False reports as missing.
OTHER_IS_ABSENT_TESTS = frozenset({"file_presence.is_present", "file_presence.is_directory"})
# The file_presence tests that find something at a path when true, so a refusal that also needs one to be true
# reaches no path with nothing there.
THERE_TESTS = frozenset({"file_presence.is_occupied", "file_presence.is_there"})
# tree_reader.TreeReader's presence tests, each read as the file_presence test it wraps on a judged path, on any
# receiver: a reader is handed from module to module, so neither the receiver's name nor the module's imports say what
# it is, and another object's method of one of these names is read as a presence test, which fails closed.
# missing_reason and require name each cause, as file_presence.refusal_reason and require do, so neither is one.
READER_PRESENCE_TESTS = {
    "present": "file_presence.is_present",
    "folder": "file_presence.is_directory",
    "there": "file_presence.is_there",
    "occupied": "file_presence.is_occupied",
}
# atomic_file's present_when_replaced is file_presence.is_present, other_is_absent included, of a path another process
# replaces, which waits out only a name the replace hides for a moment and raises as is_present raises, so it is read as
# that test in each rule below.
WRAPPED_PRESENCE_TESTS = {"atomic_file.present_when_replaced": "file_presence.is_present"}
PRESENCE_HOMES = frozenset({"skills/ejryan89-skill-core/scripts/file_presence.py", LINK_PROBE})
PRESENCE_ALLOWANCE = "PRESENCE_ALLOWED"
# The listings that match nothing in a folder they cannot list: a path's glob and rglob, and the glob module's.
GLOB_METHODS = frozenset({"glob", "rglob"})
GLOB_FUNCTIONS = frozenset({"glob.glob", "glob.iglob"})
# The walks whose onerror, at this position or by keyword, is None unless given, so a folder they cannot list is passed
# by.
WALKS = {"os.walk": 2, "os.fwalk": 2}
# A path's walk, from Python 3.12, whose on_error is the first argument after its top_down: any `walk` method but a
# module's function, as ast.walk is, or a class's own method, called on self or cls.
PATH_WALK_ERROR = (1, "on_error")
MODULE_WALKS = frozenset({"ast.walk", "os.walk", "os.fwalk"})
# The removals that discard every error when given this flag, at this position or by keyword.
DISCARDING_REMOVALS = {
    "shutil.rmtree": (1, "ignore_errors"),
    "tempfile.TemporaryDirectory": (3, "ignore_cleanup_errors"),
}
# The removals whose error callbacks, at these positions or by these keywords, take each error the removal meets.
REMOVAL_CALLBACKS: dict[str, tuple[tuple[int | None, str], ...]] = {"shutil.rmtree": ((2, "onerror"), (None, "onexc"))}
# The calls that hand each item of an iterable to a predicate they are given, the second keeping the items it finds
# false.
FILTERS = frozenset({"filter", "itertools.filterfalse"})
EMPTY_CALLS = frozenset({"set", "frozenset", "dict", "list", "tuple", "str"})
# The calls whose answer holds what their first argument holds, so its truth is the argument's: a collection made of
# the argument's items, its length, or its truth.
KEEPING_CALLS = frozenset({"list", "tuple", "set", "frozenset", "sorted", "reversed", "iter", "len", "bool"})
# The methods that add to the collection they are called on, which a name bound to an empty one is then true after.
ADDING_METHODS = frozenset(
    {"append", "add", "extend", "update", "insert", "setdefault", "appendleft", "extendleft", "__setitem__"}
)
# The comprehensions a search reads: each keeps one item, or one key, per path its filters keep.
COMPREHENSIONS = (ast.GeneratorExp, ast.ListComp, ast.SetComp, ast.DictComp)
Comprehension = ast.GeneratorExp | ast.ListComp | ast.SetComp | ast.DictComp
# The nodes whose bodies are a scope of their own, where a branch's guards stop.
SCOPE_NODES = (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)


def presence_test_name(function: ast.expr, aliases: dict[str, str]) -> str:
    """The name the presence policy reads a called function by: a TreeReader presence test's method, on any receiver,
    and a function of WRAPPED_PRESENCE_TESTS through the module's imports, as the file_presence test it wraps, and any
    other function by its qualified name."""
    if isinstance(function, ast.Attribute) and function.attr in READER_PRESENCE_TESTS:
        return READER_PRESENCE_TESTS[function.attr]
    named = qualified_name(function, aliases)
    return WRAPPED_PRESENCE_TESTS.get(named, named)


def _presence_predicate(node: ast.expr, aliases: dict[str, str]) -> str | None:
    """The presence predicate a node names, called or not: a method of a predicate's name on any receiver, a path
    module's function or os.access through the module's imports, or either by a literal name a lookup gives, as
    `getattr(p, "exists")` does; or None."""
    if isinstance(node, ast.Attribute):
        named = qualified_name(node, aliases)
        if named in PRESENCE_FUNCTIONS:
            return named
        return node.attr if node.attr in PRESENCE_PREDICATES else None
    if isinstance(node, ast.Name):
        return aliases[node.id] if aliases.get(node.id) in PRESENCE_FUNCTIONS else None
    for lookup, literal in literal_lookups(node, lambda function: [qualified_name(function, aliases)]):
        owner = qualified_name(lookup.receiver, aliases)
        if f"{owner}.{literal}" in PRESENCE_FUNCTIONS:
            return f"{owner}.{literal}"
        if literal in PRESENCE_PREDICATES:
            return literal
    return None


@dataclass(frozen=True)
class _Binding:
    """One binding of a name in its scope: the value it binds, or None for one the policy cannot read, such as a
    parameter, a loop's target, or an import; the tests that guard it, each with the answer it must give; where it is;
    and, for a parameter, its default, which a call that passes none binds."""

    value: ast.expr | None
    guards: tuple[tuple[ast.expr, bool], ...]
    line: int
    default: ast.expr | None = None


def _guards(node: ast.AST, parents: dict[int, ast.AST]) -> tuple[tuple[ast.expr, bool], ...]:
    """The tests of each if, while, and conditional expression around a node in its scope, with the answer each gives
    for the node to run: True in the branch, False in the else."""
    guards: list[tuple[ast.expr, bool]] = []
    child, parent = node, parents.get(id(node))
    while parent is not None and not isinstance(parent, SCOPE_NODES):
        if isinstance(parent, (ast.If, ast.IfExp, ast.While)) and child is not parent.test:
            body = parent.body if isinstance(parent.body, list) else [parent.body]
            guards.append((parent.test, any(child is statement for statement in body)))
        child, parent = parent, parents.get(id(parent))
    return tuple(guards)


def _bound_value(node: ast.AST, parent: ast.AST | None, parents: Mapping[int, ast.AST]) -> ast.expr | None:
    """The value a name stored at `node` is bound to: an assignment's, an annotated assignment's, an augmented
    assignment's, or an assignment expression's, or for an item of a tuple or list target, as `quiet, other =
    suppress(OSError), None` binds, the item at the same place of a literal tuple or list of the same length, neither
    unpacking anything; or None for any other binding."""
    places: list[int] = []
    while isinstance(parent, (ast.Tuple, ast.List)) and isinstance(parent.ctx, ast.Store):
        places.append(next(index for index, item in enumerate(parent.elts) if item is node))
        node, parent = parent, parents.get(id(parent))
    value: ast.expr | None = None
    if (isinstance(parent, ast.Assign) and any(node is target for target in parent.targets)) or (
        isinstance(parent, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)) and parent.target is node
    ):
        value = parent.value
    for place in reversed(places):
        items = value.elts if isinstance(value, (ast.Tuple, ast.List)) else []
        if any(isinstance(item, ast.Starred) for item in items) or len(items) <= place:
            return None
        target = node.elts if isinstance(node, (ast.Tuple, ast.List)) else []
        if len(items) != len(target) or any(isinstance(item, ast.Starred) for item in target):
            return None
        value, node = items[place], target[place]
    return value


def _parameter_default(node: ast.arg, parent: ast.AST | None) -> ast.expr | None:
    """The default a parameter takes when a call passes none: the default at its place, counted from the end of the
    positional parameters, or its keyword-only default; None for one with no default."""
    if not isinstance(parent, ast.arguments):
        return None
    positional = [*parent.posonlyargs, *parent.args]
    if (place := next((index for index, item in enumerate(positional) if item is node), None)) is not None:
        offset = place - (len(positional) - len(parent.defaults))
        return parent.defaults[offset] if offset >= 0 else None
    place = next((index for index, item in enumerate(parent.kwonlyargs) if item is node), None)
    return None if place is None else parent.kw_defaults[place]


def _scope_bindings(tree: ast.Module, parents: dict[int, ast.AST]) -> dict[str, dict[str, list[_Binding]]]:
    """Each scope's bindings of each name: a store of the name, a parameter, with its default, a type parameter, an
    import, which binds a value of another module, an item stored into it, and a call of a method that adds to it, as
    `found.append(p)` is, each with the value it binds and its guards."""
    found: dict[str, dict[str, list[_Binding]]] = {}
    for node, scope in scoped_nodes(tree.body):
        names: list[str] = []
        value: ast.expr | None = None
        default: ast.expr | None = None
        parent = parents.get(id(node))
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names, value = [node.id], _bound_value(node, parent, parents)
        elif isinstance(node, ast.arg):
            names, default = [node.arg], _parameter_default(node, parent)
        elif isinstance(node, TYPE_PARAMETERS):
            names = [node.name]
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [alias.asname or alias.name.split(".")[0] for alias in node.names]
        elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store) and isinstance(node.value, ast.Name):
            names, value = [node.value.id], _bound_value(node, parent, parents) or node
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in ADDING_METHODS
            and isinstance(node.func.value, ast.Name)
        ):
            names, value = [node.func.value.id], node
        for name in names:
            binding = _Binding(value, _guards(node, parents), getattr(node, "lineno", 0), default)
            found.setdefault(scope, {}).setdefault(name, []).append(binding)
    return found


def _comparison(test: ast.Compare) -> tuple[ast.expr, bool] | None:
    """The operand a comparison with one constant reads the truth of, with whether the comparison is true when the
    operand is: `x is not None`, `x != []`, `len(x) > 0`, and `x == True` are true when x is, and `x is None`,
    `x == False`, and `len(x) < 1` when it is not; None for any other comparison."""
    if len(test.ops) != 1:
        return None
    left, op, right = test.left, test.ops[0], test.comparators[0]
    mirrored = {ast.Lt: ast.Gt, ast.Gt: ast.Lt, ast.LtE: ast.GtE, ast.GtE: ast.LtE}
    if isinstance(left, ast.Constant) and not isinstance(right, ast.Constant):
        left, right = right, left
        op = mirrored.get(type(op), type(op))()
    if not isinstance(right, ast.Constant | ast.List | ast.Tuple | ast.Set | ast.Dict | ast.Call):
        return None
    if isinstance(right, ast.Constant) and right.value is True:
        truth = {ast.Eq: True, ast.Is: True, ast.NotEq: False, ast.IsNot: False}
    elif isinstance(right, ast.Constant) and type(right.value) is int and right.value == 1:
        truth = {ast.GtE: True, ast.Lt: False}
    elif _empty(right):
        truth = {ast.Eq: False, ast.Is: False, ast.NotEq: True, ast.IsNot: True, ast.Gt: True, ast.LtE: False}
    else:
        return None
    return (left, truth[type(op)]) if type(op) in truth else None


class _NameReading(NamedTuple):
    """One reading of a name the presence reader follows: the name, the truth asked of it, and what is asked, "value"
    for the name's own truth, or the `_items` mode for what it holds."""

    name: str
    truth: bool
    mode: str


@dataclass(frozen=True)
class _PresenceReader:
    """How one scope of a module reaches a refusal from a file_presence test given other_is_absent=True: through the
    module's imports, the scope's bindings, and the ifs whose False goes on to a refusal."""

    aliases: dict[str, str]
    bindings: Mapping[str, list[_Binding]]
    # The ifs with no else whose branch leaves and whose False goes on to a raise of a new error or a returned message.
    raising: frozenset[int] = frozenset()
    # The matches whose every case leaves, with each truth of the subject, or of an item of a tuple it matches, that
    # goes on past them to a refusal.
    falling: Mapping[int, tuple[tuple[ast.expr, bool], ...]] = field(default_factory=dict)
    # Each match's subject as its cases test it, as `_match_subjects` reads one.
    subjects: Mapping[int, ast.expr] = field(default_factory=dict)

    def other_is_absent(self, node: ast.expr) -> str | None:
        """The file_presence test a call is when it is given other_is_absent as anything but False, or None."""
        if not isinstance(node, ast.Call):
            return None
        named = presence_test_name(node.func, self.aliases)
        if named in OTHER_IS_ABSENT_TESTS and _flag_given(call_argument(node, None, "other_is_absent")):
            return f"{named}(other_is_absent=True)"
        return None

    def polarities(
        self, node: ast.expr, truth: bool = True, read: set[_NameReading] | None = None
    ) -> Iterator[tuple[ast.Call, bool]]:
        """Each call of such a test whose answer an expression's truth may turn on, with the answer the test gives when
        the expression's truth is `truth`. A name's bindings are read once per question for each truth, and for each
        reading of what it holds, in `read`: what they give depends only on the name and that truth, so a name reached
        again by another path, or one that leads back to itself, adds nothing the first reading did not give."""
        read = set() if read is None else read
        if isinstance(node, ast.Call) and self.other_is_absent(node):
            yield node, truth
        elif isinstance(node, ast.NamedExpr):
            yield from self.polarities(node.value, truth, read)
        elif isinstance(node, ast.Name) and (reading := _NameReading(node.id, truth, "value")) not in read:
            read.add(reading)
            yield from self._name_polarities(node.id, truth, read)
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            yield from self.polarities(node.operand, not truth, read)
        elif isinstance(node, ast.BoolOp):
            for value in node.values:
                yield from self.polarities(value, truth, read)
        elif isinstance(node, ast.IfExp):
            for branch in (node.body, node.orelse):
                yield from self.polarities(branch, truth, read)
            for answer in (True, False):
                yield from self.polarities(node.test, answer, read)
        elif isinstance(node, ast.Compare):
            yield from self._compared(node, truth, read)
        elif isinstance(node, ast.Call):
            yield from self._called(node, truth, read)
        elif isinstance(node, COMPREHENSIONS):
            yield from self._items(node, truth, "nonempty", read)

    def _name_polarities(self, name: str, truth: bool, read: set[_NameReading]) -> Iterator[tuple[ast.Call, bool]]:
        """A name's: each value its scope binds it to, and, when the scope also binds it to an empty value and the name
        is true, the tests that guard its other bindings, one of which then ran. A false name tells nothing of them: it
        may be one no guard let through, as a search that found nothing is."""
        bindings = self.bindings.get(name, [])
        guarded = truth and any(binding.value is not None and _empty(binding.value) for binding in bindings)
        for binding in bindings:
            if binding.value is None or _empty(binding.value):
                continue
            yield from self.polarities(binding.value, truth, read)
            if guarded:
                for test, answer in binding.guards:
                    yield from self.polarities(test, answer, read)

    def _answer(self, node: ast.expr) -> ast.Call | None:
        """The call of such a test an expression is the answer of: called there, bound by an assignment expression, or
        bound to a name its scope binds only to such answers; or None."""
        if isinstance(node, ast.NamedExpr):
            return self._answer(node.value)
        if isinstance(node, ast.Name):
            values = [binding.value for binding in self.bindings.get(node.id, []) if binding.value is not None]
            answers = [value for value in values if isinstance(value, ast.Call) and self.other_is_absent(value)]
            return answers[0] if answers and len(answers) == len(values) else None
        return node if isinstance(node, ast.Call) and self.other_is_absent(node) else None

    def _compared(self, node: ast.Compare, truth: bool, read: set[_NameReading]) -> Iterator[tuple[ast.Call, bool]]:
        """A comparison's: its operand's when it compares one with a constant, or either answer of each operand that is
        a test's answer, as `is_present(a, ...) != is_present(b, ...)` compares two; a comparison of anything else, as
        `len(found) > 1` or `name in found` is, turns on what a collection holds, not on whether it is empty."""
        if compared := _comparison(node):
            operand, same = compared
            yield from self.polarities(operand, truth == same, read)
            return
        for operand in (node.left, *node.comparators):
            if (found := self._answer(operand)) is not None:
                yield found, True
                yield found, False

    def _called(self, node: ast.Call, truth: bool, read: set[_NameReading]) -> Iterator[tuple[ast.Call, bool]]:
        """A call's: its argument's, for a call that keeps it; the items `any`, `all`, or `next` reads; a filter's."""
        named = qualified_name(node.func, self.aliases)
        if not node.args:
            return
        if named in ("len", "bool", *KEEPING_CALLS):
            yield from self.polarities(node.args[0], truth, read)
        elif named in ("any", "next"):
            yield from self._items(node.args[0], truth, "any", read)
        elif named == "all":
            yield from self._items(node.args[0], truth, "every", read)
        elif named in FILTERS:
            yield from self._items(node, truth, "nonempty", read)

    def _items(
        self, node: ast.expr, truth: bool, mode: str, read: set[_NameReading]
    ) -> Iterator[tuple[ast.Call, bool]]:
        """The tests what an iterable holds turns on when a reading of it finds one item: a collection that is not
        empty (`nonempty`), an `any` or `next` that is true (`any`), or an `all` that is false (`every`), each item a
        comprehension keeps or yields, a filter keeps, or a literal holds, through a call that keeps its items or a name
        bound to any of them. A reading that finds none, or finds every item true, names no one path, as a refusal of a
        search that found nothing does, so it turns on no test."""
        if truth == (mode == "every"):
            return
        if isinstance(node, ast.Name) and (reading := _NameReading(node.id, truth, mode)) not in read:
            read.add(reading)
            for binding in self.bindings.get(node.id, []):
                if binding.value is not None:
                    yield from self._items(binding.value, truth, mode, read)
        elif isinstance(node, ast.Call) and qualified_name(node.func, self.aliases) in KEEPING_CALLS and node.args:
            yield from self._items(node.args[0], truth, mode, read)
        elif isinstance(node, ast.Call) and (named := qualified_name(node.func, self.aliases)) in FILTERS:
            if node.args and isinstance(predicate := node.args[0], ast.Lambda):
                yield from self.polarities(predicate.body, named == "filter", read)
            if len(node.args) > 1:
                yield from self._items(node.args[1], truth, mode, read)
        elif isinstance(node, COMPREHENSIONS):
            for generator in node.generators:
                for test in generator.ifs:
                    yield from self.polarities(test, True, read)
            if mode != "nonempty":
                yield from self.polarities(
                    node.key if isinstance(node, ast.DictComp) else node.elt, mode == "any", read
                )
        elif isinstance(node, (ast.List, ast.Tuple, ast.Set)) and mode != "nonempty":
            for element in node.elts:
                yield from self.polarities(element, mode == "any", read)

    def _there(self, test: ast.expr, truth: bool, read: set[tuple[str, bool]] | None = None) -> set[str]:
        """The paths, by their syntax, a file_presence is_occupied or is_there must find something at for a test's truth
        to be `truth`, as `is_occupied(p) and not is_directory(p, other_is_absent=True)` does when true. A name is read
        once per question for each truth, in `read`, since the paths it gives depend only on the name and that truth."""
        read = set() if read is None else read
        if isinstance(test, ast.NamedExpr):
            return self._there(test.value, truth, read)
        if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
            return self._there(test.operand, not truth, read)
        if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And if truth else ast.Or):
            return {path for value in test.values for path in self._there(value, truth, read)}
        if isinstance(test, ast.Name) and (test.id, truth) not in read:
            read.add((test.id, truth))
            values = [binding.value for binding in self.bindings.get(test.id, [])]
            if len(values) == 1 and values[0] is not None:
                return self._there(values[0], truth, read)
        if (
            truth
            and isinstance(test, ast.Call)
            and presence_test_name(test.func, self.aliases) in THERE_TESTS
            and (path := call_argument(test, 0, "path")) is not None
        ):
            return {ast.dump(path)}
        return set()

    def reading(self, test: ast.expr, truth: bool) -> str | None:
        """The first such test that answers False when `test`'s truth is `truth`, unless the same truth needs something
        at its path, so its False names another kind there, never nothing."""
        there = self._there(test, truth)
        for call, answer in self.polarities(test, truth):
            path = call_argument(call, 0, "path")
            if not answer and (path is None or ast.dump(path) not in there):
                return self.other_is_absent(call)
        return None

    def refusal(self, node: ast.AST) -> str | None:
        """The test whose False reaches a refusal: an if's branch or else that refuses, as `_refuses` reads one, a
        conditional expression's message, a comprehension that keeps a message for each path its filter finds absent,
        an if in `raising` whose False goes on to a refusal, an assert given a message as `_gives_message` reads one, a
        while whose body or else refuses, a match's case that takes one truth of its subject, or of an item of a tuple
        it matches, and refuses, its guard read as an `and`, or a match in `falling` whose uncaught truth goes on to a
        refusal."""
        if isinstance(node, ast.If):
            if _refuses(node.body) and (found := self.reading(node.test, True)):
                return found
            if (_refuses(node.orelse) or id(node) in self.raising) and (found := self.reading(node.test, False)):
                return found
        if isinstance(node, ast.Assert) and _gives_message(node.msg) and (found := self.reading(node.test, False)):
            return found
        if isinstance(node, ast.While):
            if _refuses(node.body) and (found := self.reading(node.test, True)):
                return found
            if _refuses(node.orelse) and (found := self.reading(node.test, False)):
                return found
        if isinstance(node, ast.Match):
            truths = [
                (subject, truth)
                for case, subject, truth in _case_truths(node, self.aliases, self.subjects)
                if _refuses(case.body)
            ]
            truths += self.falling.get(id(node), ())
            if found := next((found for subject, truth in truths if (found := self.reading(subject, truth))), None):
                return found
            # A guard is the `and` of its case, so a refusing case's guard is read as an if's test is.
            guards = [case.guard for case in node.cases if case.guard is not None and _refuses(case.body)]
            return next((found for guard in guards if (found := self.reading(guard, True))), None)
        if isinstance(node, ast.IfExp):
            if _gives_message(node.body) and (found := self.reading(node.test, True)):
                return found
            if _gives_message(node.orelse) and (found := self.reading(node.test, False)):
                return found
        if isinstance(node, COMPREHENSIONS) and _gives_message(node):
            tests = [test for generator in node.generators for test in generator.ifs]
            return next((found for test in tests if (found := self.reading(test, True))), None)
        return None


BOTH = frozenset({True, False})


# The classes whose class pattern given one positional pattern matches the subject itself against it, and given none
# matches every answer, a True and a False being instances of each.
ANSWER_CLASSES = frozenset({"bool", "int"})


def _pattern_number(node: ast.expr) -> object:
    """The value a value pattern's literal spells, a signed number's included, as `-0` is; None for any other."""
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        value = _pattern_number(node.operand)
        if isinstance(value, (int, float, complex)) and not isinstance(value, bool):
            return -value if isinstance(node.op, ast.USub) else value
        return None
    return node.value if isinstance(node, ast.Constant) else None


def _pattern_truths(pattern: ast.pattern, aliases: dict[str, str]) -> tuple[frozenset[bool], frozenset[bool]]:
    """The truths of the subjects a case's pattern may match, and the truths it takes every subject of: `True` and a
    value pattern of one, as `case 1:`, which a True answer matches since `True == 1`, match and take the true answer;
    `False`, `None`, and a value pattern of zero, signed or not, as `case 0:` or `case -0:`, the false one, a `None`
    read as taking every false answer as it takes a search that found nothing; a value pattern of an empty string or
    bytes, which no answer equals, matches neither; `bool(...)` or `int(...)`, by any name the module's imports give
    it, `builtins.bool` included, given one pattern what that pattern does, and given none, or `_` or a bare capture,
    every answer; an `|` what any of its options does; a capture by `as` what its pattern does. Any other pattern may
    match either truth and takes neither."""
    if isinstance(pattern, ast.MatchOr):
        options = [_pattern_truths(option, aliases) for option in pattern.patterns]
        matched = frozenset[bool]().union(*(option[0] for option in options))
        return matched, frozenset[bool]().union(*(option[1] for option in options))
    if isinstance(pattern, ast.MatchSingleton):
        truth = frozenset({pattern.value is True})
        return truth, truth
    if isinstance(pattern, ast.MatchValue):
        value = _pattern_number(pattern.value)
        if isinstance(value, (str, bytes)) and not value:
            return frozenset(), frozenset()
        if isinstance(value, (int, float, complex)) and value in (0, 1):
            truth = frozenset({value == 1})
            return truth, truth
    if isinstance(pattern, ast.MatchAs):
        return _pattern_truths(pattern.pattern, aliases) if pattern.pattern is not None else (BOTH, BOTH)
    if (
        isinstance(pattern, ast.MatchClass)
        and qualified_name(pattern.cls, aliases).removeprefix("builtins.") in ANSWER_CLASSES
        and not pattern.kwd_patterns
        and len(pattern.patterns) <= 1
    ):
        return _pattern_truths(pattern.patterns[0], aliases) if pattern.patterns else (BOTH, BOTH)
    return BOTH, frozenset()


def _spelled_sequence(subject: ast.expr) -> bool:
    """Whether a subject is a tuple or a list it spells, with no starred item, whose items a match's cases test."""
    return isinstance(subject, (ast.Tuple, ast.List)) and not any(
        isinstance(item, ast.Starred) for item in subject.elts
    )


def _match_subjects(tree: ast.Module, bindings: Mapping[str, Mapping[str, list[_Binding]]]) -> dict[int, ast.expr]:
    """Each match's subject as its cases test it: a name its scope binds once, to a tuple or a list it spells, as
    `pair = (P, q)` before `match pair:`, read as that tuple; any other as it is written."""
    found: dict[int, ast.expr] = {}
    for node, scope in scoped_nodes(tree.body):
        if not isinstance(node, ast.Match):
            continue
        subject = node.subject
        if isinstance(subject, ast.Name):
            held = bindings.get(scope, {}).get(subject.id, [])
            if len(held) == 1 and held[0].value is not None and _spelled_sequence(held[0].value):
                subject = held[0].value
        found[id(node)] = subject
    return found


def _subject_leaves(subject: ast.expr) -> list[ast.expr]:
    """What a match's cases test the truth of: each item of a tuple or list it matches, unless one is starred, and of
    each such tuple or list one of them is, at any depth, as `match ((P, q), r):` holds; or else its subject."""
    if not isinstance(subject, (ast.Tuple, ast.List)) or not _spelled_sequence(subject):
        return [subject]
    return [leaf for item in subject.elts for leaf in _subject_leaves(item)]


def _leaf_patterns(subject: ast.expr, pattern: ast.pattern) -> list[ast.pattern | None]:
    """The pattern a case gives each item `_subject_leaves` names, as `_item_patterns` gives it at each depth, or None
    for each item of a tuple or list the pattern gives no items of its own."""
    if not isinstance(subject, (ast.Tuple, ast.List)) or not _spelled_sequence(subject):
        return [pattern]
    items = _item_patterns(pattern, len(subject.elts))
    if items is None:
        return [None] * len(_subject_leaves(subject))
    return [leaf for item, given in zip(subject.elts, items, strict=True) for leaf in _leaf_patterns(item, given)]


def _item_patterns(pattern: ast.pattern, count: int) -> list[ast.pattern] | None:
    """The pattern a case gives each of `count` items a match tests: a sequence pattern's item at the same place, the
    items before a star from the front and those after it from the back, with `_` for each item a star takes, through a
    capture by `as`, or `_` for each from a pattern that matches anything; None for any other, or for a sequence
    pattern of more items than the subject holds, which never matches."""
    while isinstance(pattern, ast.MatchAs) and pattern.pattern is not None:
        pattern = pattern.pattern
    anything = ast.MatchAs(pattern=None, name=None)
    if isinstance(pattern, ast.MatchAs):
        return [pattern] * count
    if not isinstance(pattern, ast.MatchSequence):
        return None
    stars = [index for index, item in enumerate(pattern.patterns) if isinstance(item, ast.MatchStar)]
    if not stars:
        return list(pattern.patterns) if len(pattern.patterns) == count else None
    before, after = pattern.patterns[: stars[0]], pattern.patterns[stars[0] + 1 :]
    if len(before) + len(after) > count:
        return None
    return [*before, *[anything] * (count - len(before) - len(after)), *after]


def _case_items(
    node: ast.Match, aliases: dict[str, str], subject: ast.expr
) -> Iterator[tuple[ast.match_case, list[tuple[frozenset[bool], frozenset[bool]]]]]:
    """Each case of a match with what its pattern matches and takes of each item `_subject_leaves` names of its
    subject; one that gives an item no pattern of its own, as a class pattern of a tuple, matches either truth of it
    and takes neither."""
    for case in node.cases:
        yield (
            case,
            [
                (BOTH, frozenset()) if pattern is None else _pattern_truths(pattern, aliases)
                for pattern in _leaf_patterns(subject, case.pattern)
            ],
        )


def _taken(truths: list[tuple[frozenset[bool], frozenset[bool]]], index: int) -> frozenset[bool]:
    """The truths of one item an unguarded case takes every subject of: its own, when the case takes every answer of
    each other item, so nothing else it tests turns it away."""
    if all(taken == BOTH for position, (_, taken) in enumerate(truths) if position != index):
        return truths[index][1]
    return frozenset()


def _case_truths(
    node: ast.Match, aliases: dict[str, str], subjects: Mapping[int, ast.expr]
) -> list[tuple[ast.match_case, ast.expr, bool]]:
    """Each case of a match that runs on one truth of an item it tests only, with the item and that truth: what the
    case's pattern may match of the item, less what unguarded cases before it took, when that leaves one truth, as
    `case False:`, `case bool(False):`, `case (False, _):` of `match (P, q):`, or `case _:` after a case that took
    the other truth do. A guard narrows a case as an `and` does, so a guarded case still runs on its pattern's truth
    alone, but takes no truth from a later case."""
    subject = subjects.get(id(node), node.subject)
    items = _subject_leaves(subject)
    taken: list[set[bool]] = [set() for _ in items]
    found: list[tuple[ast.match_case, ast.expr, bool]] = []
    for case, truths in _case_items(node, aliases, subject):
        for index, (matched, _) in enumerate(truths):
            if len(left := matched - taken[index]) == 1:
                found.append((case, items[index], next(iter(left))))
        if case.guard is None:
            for index in range(len(items)):
                taken[index] |= _taken(truths, index)
    return found


def _irrefutable(pattern: ast.pattern) -> bool:
    """Whether a case's pattern matches anything: `_` or a bare capture."""
    return isinstance(pattern, ast.MatchAs) and pattern.pattern is None


def _leaves(block: list[ast.stmt]) -> bool:
    """Whether a block ends by leaving: a return, a raise, a continue, or a break."""
    return bool(block) and isinstance(block[-1], (ast.Return, ast.Raise, ast.Continue, ast.Break))


def _falling_matches(
    tree: ast.Module, parents: dict[int, ast.AST], aliases: dict[str, str], subjects: Mapping[int, ast.expr]
) -> dict[int, tuple[tuple[ast.expr, bool], ...]]:
    """Each match whose every case leaves, as an if's branch does in `_raising_ifs`, with each item it tests and each
    truth of the item no unguarded case takes, which goes on past the match, when the statements after it refuse, as
    `_refusing_rest` reads them: `match P: case True: return p`, then a raise."""
    found: dict[int, tuple[tuple[ast.expr, bool], ...]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Match) or not all(_leaves(case.body) for case in node.cases):
            continue
        if any(case.guard is None and _irrefutable(case.pattern) for case in node.cases):
            continue
        subject = subjects.get(id(node), node.subject)
        items = _subject_leaves(subject)
        taken: list[set[bool]] = [set() for _ in items]
        for case, truths in _case_items(node, aliases, subject):
            if case.guard is None:
                for index in range(len(items)):
                    taken[index] |= _taken(truths, index)
        falling = tuple(
            (item, truth) for index, item in enumerate(items) for truth in (True, False) if truth not in taken[index]
        )
        if falling and _refusing_rest(_continuation(node, parents)):
            found[id(node)] = falling
    return found


def _raises_anew(block: list[ast.stmt]) -> bool:
    """Whether a block ends by raising an error of its own, not a bare `raise` of the one being handled."""
    return bool(block) and isinstance(block[-1], ast.Raise) and block[-1].exc is not None


def rendered_text(node: ast.expr) -> str | None:
    """The text a string expression renders, each part it formats in read as one word, "x": a string literal, an
    f-string, a `%` or `+` of one, or a `format` of one; None for any other expression. _message reads through it
    whether an expression is a message, and tree_readers the GitHub endpoints a module writes."""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.JoinedStr):
        return "".join(
            value.value if isinstance(value, ast.Constant) and isinstance(value.value, str) else "x"
            for value in node.values
        )
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Mod, ast.Add)):
        left, right = rendered_text(node.left), rendered_text(node.right)
        return None if left is None and right is None else (left or "x") + (right or "x")
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format":
        return rendered_text(node.func.value)
    return None


def _message(node: ast.expr | None) -> bool:
    """Whether an expression is a message: a string it renders holds more than one word, one of its own text, as
    `f"{p} is missing"` does, where a lone word, as `"default"` or `f"{p}.json"` is, reads as a value; or a tuple
    holds one."""
    if isinstance(node, ast.Tuple):
        return any(_message(element) for element in node.elts)
    if node is None or (text := rendered_text(node)) is None:
        return False
    constants = [part.value for part in ast.walk(node) if isinstance(part, ast.Constant)]
    own = "".join(value for value in constants if isinstance(value, str))
    return any(character.isalpha() for character in own) and len(text.split()) > 1


def _gives_message(node: ast.expr | None) -> bool:
    """Whether an expression gives a message as its value or as an item of it: a message, either arm of a conditional
    expression, any value of an `and` or an `or`, a method called on a message, as `f"{p} is missing".strip()`, a
    string literal's `join` of messages, as `", ".join(f"{x} is missing" for x in ps)`, an element of a list, set, or
    tuple, a starred one, a dictionary's key or value, a comprehension's element, key, or value, or what a subscript
    takes from one, at any depth, as `[[p, "the file is missing"]]` gives one. A string in another call's arguments,
    as `Path("Program Files")` holds, is that call's value, not a message."""
    if node is None:
        return False
    if _message(node):
        return True
    if isinstance(node, ast.IfExp):
        return _gives_message(node.body) or _gives_message(node.orelse)
    if isinstance(node, ast.BoolOp):
        return any(_gives_message(value) for value in node.values)
    if isinstance(node, (ast.Starred, ast.NamedExpr)):
        return _gives_message(node.value)
    if isinstance(node, (ast.List, ast.Set, ast.Tuple)):
        return any(_gives_message(element) for element in node.elts)
    if isinstance(node, ast.Dict):
        return any(_gives_message(item) for item in [*node.keys, *node.values] if item is not None)
    if isinstance(node, ast.DictComp):
        return _gives_message(node.key) or _gives_message(node.value)
    if isinstance(node, (ast.GeneratorExp, ast.ListComp, ast.SetComp)):
        return _gives_message(node.elt)
    if isinstance(node, ast.Subscript):
        return _gives_message(node.value)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        joined = (
            node.func.attr == "join"
            and isinstance(node.func.value, ast.Constant)
            and isinstance(node.func.value.value, str)
            and any(_gives_message(argument) for argument in node.args)
        )
        return joined or _gives_message(node.func.value)
    return False


# The calls that build a value of what they are given, so a message given to one, its value assigned or returned, is
# that value, not a record: a built-in but print, as `str` or `sorted` is, and a str method or a path's, as
# `os.path.join`, `", ".join`, and `p.with_name` are. A class, by a capitalized name, as `Path("Program Files")` is,
# builds one too.
VALUE_CALLS = frozenset(
    {name for name in BUILTIN_NAMES if not name.startswith("_") and name != "print"}
    | {name for name in dir(str) if not name.startswith("_")}
    | {name for name in dir(PurePosixPath) if not name.startswith("_")}
)
SIMPLE_STATEMENTS = (ast.Expr, ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Return)


def _given_message(call: ast.Call) -> bool:
    """Whether a call is given a message as an argument, by position or by keyword."""
    return any(_gives_message(argument) for argument in [*call.args, *(keyword.value for keyword in call.keywords)])


def _builds_value(call: ast.Call) -> bool:
    """Whether a call builds a value of what it is given: one of VALUE_CALLS, by the last part of its name, or a class,
    by a capitalized name."""
    called = call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")
    return called in VALUE_CALLS or called[:1].isupper()


def _yields_message(statement: ast.stmt) -> bool:
    """Whether a statement yields a message anywhere in its expressions, outside a lambda, as `print((yield msg))`,
    `x = await (yield msg)`, or `(sent := (yield msg))` does, which sends the message out as a bare yield does."""
    pending: list[ast.AST] = list(ast.iter_child_nodes(statement))
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Lambda):
            continue
        if isinstance(node, (ast.Yield, ast.YieldFrom)) and _gives_message(node.value):
            return True
        pending.extend(ast.iter_child_nodes(node))
    return False


def _records(statement: ast.stmt) -> bool:
    """Whether a statement returns or records a message as it is, as `_gives_message` reads one: a return or a yield of
    one, as `return None, "not found here"` is, the yield anywhere in a simple statement's expressions, as
    `sent = yield f"{p} is missing"` or `print((yield f"{p} is missing"))` is, a call given one as an argument, a
    statement of its own, or awaited as one, as an assignment's value, or as a return's, as
    `problems.append(f"{p} is missing")`, `problems.extend([...])`, `print(...)`, `await fail(...)`,
    `done = await report(...)`, `total += await report(...)`, or `return await report(...)` is, or, unless it builds
    a value as `_builds_value` reads one, assigned or returned as it is, as `done = report(...)` is, an augmented
    assignment adding one, as `problems += [...]`, or a store of one into an attribute or into an item keyed by
    anything but a string literal, as `problems[p] = "..."`; a store under a literal key, as
    `cfg["title"] = "Untitled document"`, sets a field."""
    if isinstance(statement, SIMPLE_STATEMENTS) and _yields_message(statement):
        return True
    value = getattr(statement, "value", None)
    awaited = isinstance(value, ast.Await) and isinstance(statement, SIMPLE_STATEMENTS)
    if awaited and isinstance(value, ast.Await):
        value = value.value
    if isinstance(call := value, ast.Call) and _given_message(call):
        if isinstance(statement, ast.Expr) or awaited:
            return True
        if isinstance(statement, SIMPLE_STATEMENTS) and not _builds_value(call):
            return True
    if isinstance(statement, ast.Return):
        return _gives_message(statement.value)
    if isinstance(statement, ast.AugAssign):
        return _gives_message(statement.value)
    if isinstance(statement, (ast.Assign, ast.AnnAssign)):
        targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
        stored = any(
            isinstance(target, ast.Attribute)
            or (
                isinstance(target, ast.Subscript)
                and not (isinstance(target.slice, ast.Constant) and isinstance(target.slice.value, str))
            )
            for target in targets
        )
        return stored and _gives_message(statement.value)
    return False


def _refuses(block: list[ast.stmt]) -> bool:
    """Whether a block refuses: it ends by raising an error of its own, or a statement of it, outside a block it holds,
    returns or records a message, as `_records` reads one."""
    return _raises_anew(block) or any(_records(statement) for statement in block)


def _empty(node: ast.expr | None) -> bool:
    """Whether an expression is an empty answer: nothing, None, False, zero, an empty string, an empty container, or a
    tuple, list, or set holding only empty answers, as `None, None` is."""
    if node is None:
        return True
    if isinstance(node, ast.Constant):
        return (
            node.value is None
            or node.value is False
            or node.value in ("", b"")
            or (type(node.value) is int and node.value == 0)
        )
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return all(_empty(element) for element in node.elts)
    if isinstance(node, ast.Dict):
        return not node.keys
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in EMPTY_CALLS
        and not node.args
        and not node.keywords
    )


# The calls that only log a case, which a branch may make before its empty answer and still answer nothing: a log
# names no file or package to the caller, where a branch that records the case, as `problems.append(...)` or a
# report of its own does, answers with it.
LOG_FUNCTIONS = frozenset({"print", "warnings.warn", "sys.stderr.write", "sys.stdout.write"})
LOG_METHODS = frozenset({"debug", "info", "warning", "warn", "error", "exception", "critical", "log"})


def _only_logs(statement: ast.stmt, aliases: dict[str, str]) -> bool:
    """Whether a statement only logs: `pass`, or a call of print, warnings.warn through the module's imports, a write
    to sys.stderr or sys.stdout, or a logging method, as `logger.warning(...)` or `logging.info(...)`."""
    if isinstance(statement, ast.Pass):
        return True
    if not (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call)):
        return False
    func = statement.value.func
    named = qualified_name(func, aliases)
    return named in LOG_FUNCTIONS or (isinstance(func, ast.Attribute) and func.attr in LOG_METHODS)


def _local_target(target: ast.expr, declared: frozenset[str]) -> bool:
    """Whether a binding's target holds only names local to its function: a name, or a tuple, list, or starred target
    of them."""
    if isinstance(target, (ast.Tuple, ast.List)):
        return all(_local_target(element, declared) for element in target.elts)
    if isinstance(target, ast.Starred):
        return _local_target(target.value, declared)
    return isinstance(target, ast.Name) and target.id not in declared


def _inert(statement: ast.stmt, aliases: dict[str, str], declared: frozenset[str]) -> bool:
    """Whether a statement before a return changes nothing the return leaves behind: it only logs, or binds names local
    to its function, by an assignment, an annotated or augmented assignment, or a tuple or list target, to a value that
    calls nothing."""
    if _only_logs(statement, aliases):
        return True
    targets: list[ast.expr]
    if isinstance(statement, ast.Assign):
        targets, value = statement.targets, statement.value
    elif isinstance(statement, (ast.AnnAssign, ast.AugAssign)) and statement.value is not None:
        targets, value = [statement.target], statement.value
    else:
        return False
    return all(_local_target(target, declared) for target in targets) and not any(
        isinstance(node, (ast.Call, ast.Await, ast.Yield, ast.YieldFrom)) for node in ast.walk(value)
    )


def _bound_names(statement: ast.stmt) -> set[str]:
    """The names a statement stores."""
    return {node.id for node in ast.walk(statement) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)}


def _empty_branch(
    body: list[ast.stmt],
    aliases: dict[str, str],
    declared: frozenset[str],
    empty_names: frozenset[str] = frozenset(),
    read: frozenset[str] | None = None,
) -> bool:
    """Whether a branch answers nothing: it ends in a return of an empty value or of a name in `empty_names`, a continue
    past the item at hand, or a break out of the search, and every statement before that only logs, or binds a local
    name to a value that calls nothing: before a return, any such name, which the return leaves behind; before a
    continue or a break, which the binding outlives, only a name its function never reads, given as the names `read`
    holds, as `failed = True` is when nothing reads `failed`."""
    if not body:
        return False
    last = body[-1]
    if isinstance(last, ast.Return):
        empty = _empty(last.value) or (isinstance(last.value, ast.Name) and last.value.id in empty_names)
        return empty and all(_inert(statement, aliases, declared) for statement in body[:-1])
    return isinstance(last, (ast.Continue, ast.Break)) and all(
        _only_logs(statement, aliases)
        or (read is not None and _inert(statement, aliases, declared) and not _bound_names(statement) & read)
        for statement in body[:-1]
    )


def _returns_a_value(block: list[ast.stmt]) -> bool:
    """Whether a block returns a value that is not empty anywhere in it, outside a function or class it defines."""
    pending: list[ast.AST] = list(block)
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        if isinstance(node, ast.Return) and not _empty(node.value):
            return True
        pending.extend(ast.iter_child_nodes(node))
    return False


def _falling_tries(tree: ast.Module) -> frozenset[int]:
    """Each try that returns a value that is not empty, and goes on to an empty return or the end of its function when
    a handler takes its error, so a handler that only passes or logs answers nothing: the statement after it, or after
    the block, loop, `with`, or `try` that holds it."""
    found: set[int] = set()

    def visit(block: list[ast.stmt], ends_empty: bool) -> None:
        for index, statement in enumerate(block):
            after = block[index + 1] if index + 1 < len(block) else None
            empty_after = ends_empty if after is None else isinstance(after, ast.Return) and _empty(after.value)
            if isinstance(statement, ast.If):
                visit(statement.body, empty_after)
                visit(statement.orelse, empty_after)
            elif isinstance(statement, (ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith)):
                visit(statement.body, empty_after)
                visit(getattr(statement, "orelse", []), empty_after)
            elif isinstance(statement, (ast.Try, ast.TryStar)):
                if empty_after and _returns_a_value(statement.body):
                    found.add(id(statement))
                visit(statement.body, empty_after and not statement.orelse)
                for handler in statement.handlers:
                    visit(handler.body, empty_after)
                visit(statement.orelse, empty_after)

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            visit(node.body, True)
    return frozenset(found)


def _statement_blocks(node: ast.AST) -> list[list[ast.stmt]]:
    """Each block of statements a node holds: its body, its else, and a try's finally."""
    blocks: list[list[ast.stmt]] = []
    if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.With, ast.AsyncWith)):
        blocks.append(node.body)
    if isinstance(node, (ast.ExceptHandler, ast.match_case)):
        blocks.append(node.body)
    if isinstance(node, (ast.For, ast.AsyncFor, ast.While, ast.If)):
        blocks += [node.body, node.orelse]
    if isinstance(node, (ast.Try, ast.TryStar)):
        blocks += [node.body, node.orelse, node.finalbody]
    return blocks


def _continuation(statement: ast.stmt, parents: dict[int, ast.AST]) -> list[ast.stmt]:
    """The statements that run after one that does not leave, up to the first return or raise among them: the rest of
    its block, then, out of a loop's body, the loop's else, and so on out through each block around it to its
    function's end. A `continue` in the rest ends the loop's body there, and a `break` leaves the loop past its else."""
    after: list[ast.stmt] = []
    node: ast.AST = statement
    while (parent := parents.get(id(node))) is not None:
        block = next((block for block in _statement_blocks(parent) if any(node is item for item in block)), None)
        if block is None:
            node = parent
            continue
        index = next(position for position, item in enumerate(block) if item is node)
        broke = False
        for item in block[index + 1 :]:
            if isinstance(item, (ast.Continue, ast.Break)):
                broke = isinstance(item, ast.Break)
                break
            after.append(item)
            if isinstance(item, (ast.Return, ast.Raise)):
                return after
        if isinstance(parent, SCOPE_NODES):
            return after
        if isinstance(parent, (ast.For, ast.AsyncFor, ast.While)) and block is parent.body and not broke:
            after += parent.orelse
        node = parent
    return after


def _refusing_rest(after: list[ast.stmt]) -> bool:
    """Whether the statements an if's False goes on to end in a refusal and return no other value but under a test of
    their own: they end by raising an error of their own or returning a message, and each statement before that which
    returns a value is an if with no else or a loop, whose return a test or an empty iterable passes by."""
    if not after:
        return False
    last = after[-1]
    if not (_raises_anew([last]) or (isinstance(last, ast.Return) and _gives_message(last.value))):
        return False
    return all(
        not _returns_a_value([item])
        or (isinstance(item, ast.If) and not item.orelse)
        or isinstance(item, (ast.For, ast.AsyncFor, ast.While))
        for item in after[:-1]
    )


def _raising_ifs(tree: ast.Module, parents: dict[int, ast.AST]) -> frozenset[int]:
    """Each if with no else whose branch leaves, by a return, a raise, a continue, or a break, and whose False goes on
    to a refusal, as `_refusing_rest` reads the statements after it: a lookup that returns what it found and otherwise
    refuses, one that tries each place in turn, in a loop or one after another, before it refuses, or one that refuses
    each case in turn."""
    return frozenset(
        id(node)
        for node in ast.walk(tree)
        if isinstance(node, ast.If)
        and not node.orelse
        and isinstance(node.body[-1], (ast.Return, ast.Raise, ast.Continue, ast.Break))
        and _refusing_rest(_continuation(node, parents))
    )


# The calls that stat, list, or read a path, whose OSError a handler may read as nothing there: a path's stat, lstat,
# listings, and reads, os's, call_tables' plain file openers, file_presence's own readers, and tree_reader.TreeReader's
# reads and the methods that judge a path, which raise TreeRefused, an OSError, for one it refuses, on any receiver as
# its presence tests are, and its search on a receiver the module binds to a TreeReader, besides the presence
# predicates. A read fails for a path it cannot stat as a stat does, so a handler that answers its failure with nothing
# reads that path as empty. A stated limit: a call is read only where the try or the suppress makes it, so a method
# handed on uncalled, as `map(reader.text, ps)`, or looked up by name, as `getattr(reader, "text")(p)`, is not read; no
# repository code writes either around a handler.
STATTING_METHODS = frozenset(
    {"stat", "lstat", "iterdir", "scandir", "listdir", "glob", "rglob", "read_text", "read_bytes", "open"}
)
STATTING_FUNCTIONS = frozenset(
    {
        "os.stat",
        "os.lstat",
        "os.scandir",
        "os.listdir",
        "os.walk",
        "os.fwalk",
        "os.path.getsize",
        "os.path.getmtime",
        "os.path.getatime",
        "os.path.getctime",
        "os.open",
    }
    | PLAIN_FILE_OPENERS
)
FILE_PRESENCE_READERS = frozenset({"is_present", "is_directory", "is_there", "is_occupied", "matching", "listed"})
READER_READS = frozenset(
    {"status", "read_only", "contents", "text", "listing", "is_link", "opens_as", "judged", "climb"}
)
# TreeReader's search, which raises TreeRefused, an OSError, for a top it refuses, is read only on a receiver the module
# binds to a TreeReader, as `_TreeReaders` reads one, since a compiled pattern's search shares its name.
READER_SEARCH = "search"
TREE_READER_CLASS = "tree_reader.TreeReader"
# The exceptions whose handler takes a failed stat or listing, beyond "not found": OSError, its aliases and the
# subclass a denied stat raises, and the classes above it.
SWALLOWING_ERRORS = frozenset(
    {"OSError", "EnvironmentError", "IOError", "PermissionError", "Exception", "BaseException"}
)


@dataclass(frozen=True)
class _TreeReaders:
    """What a module binds to a tree_reader.TreeReader, through its imports: each name assigned a call of one, annotated
    as one, or a parameter annotated as one, and each attribute name an instance is assigned one or a class annotates
    as one. A stated limit: a receiver bound otherwise, as a function's result or an element of a container, is not
    read, so a search on it is passed by; no repository code calls search on one."""

    aliases: dict[str, str] = field(default_factory=dict)
    names: frozenset[str] = frozenset()
    attributes: frozenset[str] = frozenset()

    @classmethod
    def of(cls, tree: ast.Module, aliases: dict[str, str]) -> _TreeReaders:
        made = cls(aliases)
        names: set[str] = set()
        attributes: set[str] = set()
        for node in ast.walk(tree):
            targets: list[ast.expr] = []
            if isinstance(node, ast.Assign) and made.constructed(node.value):
                targets = node.targets
            elif isinstance(node, ast.AnnAssign) and (made.annotated(node.annotation) or made.constructed(node.value)):
                targets = [node.target]
            elif isinstance(node, ast.arg) and node.annotation is not None and made.annotated(node.annotation):
                names.add(node.arg)
            for target in targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
                elif isinstance(target, ast.Attribute):
                    attributes.add(target.attr)
        # A name a class body annotates or assigns so, such as a dataclass field, is an attribute of its instances.
        attributes |= {
            statement.target.id
            for node in ast.walk(tree)
            if isinstance(node, ast.ClassDef)
            for statement in node.body
            if isinstance(statement, ast.AnnAssign)
            and isinstance(statement.target, ast.Name)
            and (made.annotated(statement.annotation) or made.constructed(statement.value))
        }
        return cls(aliases, frozenset(names), frozenset(attributes))

    def constructed(self, node: ast.expr | None) -> bool:
        """Whether an expression is a call of TreeReader."""
        return isinstance(node, ast.Call) and qualified_name(node.func, self.aliases) == TREE_READER_CLASS

    def annotated(self, annotation: ast.expr) -> bool:
        """Whether an annotation names TreeReader, alone, in a union, or in a subscript, by name or in quotes."""
        for part in ast.walk(annotation):
            if isinstance(part, ast.Constant) and isinstance(part.value, str):
                try:
                    quoted = python_reader.parse_expression(part.value.strip()).body
                except python_reader.CONTENT_ERRORS:
                    continue
                if self.annotated(quoted):
                    return True
            elif isinstance(part, ast.Name | ast.Attribute) and qualified_name(part, self.aliases) == TREE_READER_CLASS:
                return True
        return False

    def holds(self, node: ast.expr) -> bool:
        """Whether a receiver is a TreeReader: one made in place, or a name or an attribute bound to one."""
        if isinstance(node, ast.Name):
            return node.id in self.names
        if isinstance(node, ast.Attribute):
            return node.attr in self.attributes
        return self.constructed(node)


def _stats_or_lists(body: Sequence[ast.AST], aliases: dict[str, str], readers: _TreeReaders) -> str | None:
    """The first call in a block, or in the expressions given, outside a function it defines, that stats, lists, or
    reads a path, by its name, or None."""
    pending: list[ast.AST] = list(body)
    while pending:
        node = pending.pop(0)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        if isinstance(node, ast.Call):
            named = presence_test_name(node.func, aliases)
            method = node.func.attr if isinstance(node.func, ast.Attribute) else ""
            if method in STATTING_METHODS | PRESENCE_PREDICATES | READER_READS:
                return method
            if isinstance(node.func, ast.Attribute) and method == READER_SEARCH and readers.holds(node.func.value):
                return method
            if named in STATTING_FUNCTIONS | PRESENCE_FUNCTIONS:
                return named
            if named.rpartition(".")[2] in FILE_PRESENCE_READERS and named.startswith("file_presence."):
                return named
        pending.extend(ast.iter_child_nodes(node))
    return None


def _swallows(types: ast.expr | None, aliases: dict[str, str], tuples: Mapping[str, ast.Tuple]) -> bool:
    """Whether an except clause, or a suppress, takes a failed stat's OSError: a bare except, or one of
    SWALLOWING_ERRORS or `os.error`, OSError's alias, alone, in a tuple, or in a tuple a name is bound only to."""
    if types is None:
        return True
    if isinstance(types, ast.Name) and types.id in tuples:
        types = tuples[types.id]
    names = types.elts if isinstance(types, ast.Tuple) else [types]
    return any(
        (name.attr if isinstance(name, ast.Attribute) else getattr(name, "id", "")) in SWALLOWING_ERRORS
        or qualified_name(name, aliases) == "os.error"
        for name in names
    )


def _empty_assignment(body: list[ast.stmt], aliases: dict[str, str]) -> str | None:
    """The name a handler binds to an empty value, when it does that and otherwise only logs: `st = None`."""
    assignments = [statement for statement in body if not _only_logs(statement, aliases)]
    if len(assignments) != 1:
        return None
    statement = assignments[0]
    if (
        isinstance(statement, ast.Assign)
        and len(statement.targets) == 1
        and isinstance(statement.targets[0], ast.Name)
        and _empty(statement.value)
    ):
        return statement.targets[0].id
    return None


def _read_names(tree: ast.Module) -> dict[int, frozenset[str]]:
    """For each try, every name the innermost function holding it reads anywhere in it, a function it defines
    included; a try outside any function has none, so no binding of its handler is read as unread."""
    found: dict[int, frozenset[str]] = {}
    for function in ast.walk(tree):
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        read = frozenset(
            node.id for node in ast.walk(function) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
        )
        for node in ast.walk(function):
            if isinstance(node, (ast.Try, ast.TryStar)):
                found[id(node)] = read
    return found


def _returned_names(tree: ast.Module) -> dict[int, frozenset[str]]:
    """For each try, the names its function returns as they are, `return name`, outside a function it defines."""
    found: dict[int, frozenset[str]] = {}
    for function in ast.walk(tree):
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        names: set[str] = set()
        tries: list[ast.AST] = []
        pending: list[ast.AST] = list(function.body)
        while pending:
            node = pending.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                continue
            if isinstance(node, ast.Return) and isinstance(node.value, ast.Name):
                names.add(node.value.id)
            if isinstance(node, (ast.Try, ast.TryStar)):
                tries.append(node)
            pending.extend(ast.iter_child_nodes(node))
        for node in tries:
            found[id(node)] = frozenset(names)
    return found


@dataclass(frozen=True)
class _Handlers:
    """What a module's handlers are read with: its imports, the global names it declares, the module's names bound
    only to a tuple, the tries whose handler that only logs answers nothing, the names each function returns, the
    names each try's function reads, each node's parent, the module's top-level bindings of each name, and what it binds
    to a TreeReader."""

    aliases: dict[str, str]
    declared: frozenset[str]
    tuples: Mapping[str, ast.Tuple]
    falling: frozenset[int]
    returned: Mapping[int, frozenset[str]]
    read: Mapping[int, frozenset[str]]
    parents: Mapping[int, ast.AST] = field(default_factory=dict)
    module_values: Mapping[str, list[ast.expr | None]] = field(default_factory=dict)
    readers: _TreeReaders = field(default_factory=_TreeReaders)

    def suppress(
        self,
        node: ast.expr,
        scopes: Sequence[Mapping[str, list[_Binding]]],
        read: set[tuple[str, int]] | None = None,
    ) -> bool:
        """Whether an expression may be a contextlib.suppress of an error that takes a failed stat: one called there,
        either arm of a conditional expression, or a name any binding of which may give one, a parameter's default
        included, in the innermost of `scopes`, its own scope then each function around it, that binds it, or at the
        module's level where none does, as `quiet = suppress(OSError)` before `with quiet:`, in the function itself or
        in one around it, or in a function that declares it global. A name is read once per question for the scopes it
        is looked up in, in `read`, since what it may give depends only on them: a name read again gave no suppress, or
        the question would have ended."""
        read = set() if read is None else read
        if isinstance(node, ast.IfExp):
            return self.suppress(node.body, scopes, read) or self.suppress(node.orelse, scopes, read)
        if isinstance(node, ast.Name) and (node.id, len(scopes)) not in read:
            read.add((node.id, len(scopes)))
            place = next((index for index, bindings in enumerate(scopes) if node.id in bindings), None)
            values = (
                self.module_values.get(node.id, [])
                if place is None
                else [binding.value or binding.default for binding in scopes[place][node.id]]
            )
            outer = () if place is None else scopes[place:]
            return any(value is not None and self.suppress(value, outer, read) for value in values)
        return (
            isinstance(node, ast.Call)
            and qualified_name(node.func, self.aliases) == "contextlib.suppress"
            # A starred argument hands on the errors its tuple holds, as `suppress(*ERRORS)` does.
            and any(
                _swallows(argument.value if isinstance(argument, ast.Starred) else argument, self.aliases, self.tuples)
                for argument in node.args
            )
        )


def _empty_before(node: ast.AST, bindings: Mapping[str, list[_Binding]]) -> frozenset[str]:
    """The names whose last binding in the scope before a statement, by line, binds an empty value."""
    line = getattr(node, "lineno", 0)
    found: set[str] = set()
    for name, all_bindings in bindings.items():
        earlier = [binding for binding in all_bindings if binding.line < line]
        if (
            earlier
            and (last := max(earlier, key=lambda binding: binding.line)).value is not None
            and _empty(last.value)
        ):
            found.add(name)
    return frozenset(found)


def _handled_answer(
    node: ast.AST,
    handlers: _Handlers,
    bindings: Mapping[str, list[_Binding]],
    enclosing: Sequence[Mapping[str, list[_Binding]]] = (),
) -> str | None:
    """How a handler around a stat, listing, or read reads its OSError as nothing there: an except clause that answers
    nothing, as `_empty_branch` reads a branch, a name bound to an empty value before the try among them, one that only
    passes or logs where the try goes on to an empty return or its function's end, one that binds an empty value to a
    name its function returns, or a contextlib.suppress of it."""
    aliases = handlers.aliases
    if isinstance(node, (ast.Try, ast.TryStar)) and (call := _stats_or_lists(node.body, aliases, handlers.readers)):
        empty_names = _empty_before(node, bindings)
        for handler in node.handlers:
            if not _swallows(handler.type, aliases, handlers.tuples):
                continue
            falls = id(node) in handlers.falling and all(_only_logs(statement, aliases) for statement in handler.body)
            empty = _empty_assignment(handler.body, aliases)
            if (
                _empty_branch(handler.body, aliases, handlers.declared, empty_names, handlers.read.get(id(node)))
                or falls
                or (empty is not None and empty in handlers.returned.get(id(node), ()))
            ):
                return (
                    f"answers nothing from a handler of {call}'s OSError, which reads a path it cannot stat, list, or "
                    "read as nothing there; let the error through, or report the path"
                )
    if isinstance(node, (ast.With, ast.AsyncWith)):
        for index, item in enumerate(node.items):
            # A suppress takes the errors of the items entered after it, as `with suppress(OSError), open(p) as h:`
            # does, as well as its body's.
            later = [later.context_expr for later in node.items[index + 1 :]]
            if handlers.suppress(item.context_expr, [bindings, *enclosing]) and (
                call := _stats_or_lists([*later, *node.body], aliases, handlers.readers)
            ):
                return (
                    f"suppresses {call}'s OSError, which reads a path it cannot stat, list, or read as nothing there; "
                    "let the error through, or report the path"
                )
    # A suppress an ExitStack enters, or pushes, whose exit is called as the enter_context's is, takes the errors of
    # the rest of the with that holds the stack.
    if (
        (entered := _stack_entry(node, aliases)) is not None
        and handlers.suppress(entered[1], [bindings, *enclosing])
        and (rest := _rest_of_holding_with(node, _stack_spellings(entered[0], bindings), handlers.parents)) is not None
        and (call := _stats_or_lists(rest, aliases, handlers.readers))
    ):
        return (
            f"suppresses {call}'s OSError through an ExitStack, which reads a path it cannot stat, list, or read as "
            "nothing there; let the error through, or report the path"
        )
    return None


# The ExitStack classes whose enter_context and push may be called unbound, the stack given first.
EXIT_STACKS = frozenset({"contextlib.ExitStack", "contextlib.AsyncExitStack"})


def _stack_entry(node: ast.AST, aliases: dict[str, str]) -> tuple[ast.expr, ast.expr] | None:
    """The stack and the context manager a call of an ExitStack's enter_context or push gives it: called on the
    stack, as `stack.enter_context(cm)`, or unbound on the class, as `ExitStack.enter_context(stack, cm)`; or None."""
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
        return None
    if node.func.attr not in ("enter_context", "push"):
        return None
    if qualified_name(node.func.value, aliases) in EXIT_STACKS:
        return (node.args[0], node.args[1]) if len(node.args) > 1 else None
    return (node.func.value, node.args[0]) if node.args else None


def _stack_spellings(stack: ast.expr, bindings: Mapping[str, list[_Binding]]) -> frozenset[str]:
    """The texts a stack goes by in its scope: its own, and each name bound to it or it is bound to, through any chain
    of such names, as `s = stack` before `s.enter_context(...)`."""
    spellings = {ast.unparse(stack)}
    pairs = [
        {name, binding.value.id}
        for name, held in bindings.items()
        for binding in held
        if isinstance(binding.value, ast.Name)
    ]
    while joined := next((pair for pair in pairs if pair & spellings and not pair <= spellings), None):
        spellings |= joined
    return frozenset(spellings)


def _rest_of_holding_with(
    node: ast.AST, spellings: frozenset[str], parents: Mapping[int, ast.AST]
) -> list[ast.AST] | None:
    """The statements after the one holding `node`, out through each block around it, and the whole body of each loop
    around it, which its next pass runs, with a while's test, up to the end of the `with` that holds the stack, by one
    of its `spellings`, as its item's target, `with ExitStack() as stack:`, or as its item, `with stack:`, in the same
    scope; None when no such `with` holds it, as an ExitStack its function closes itself does."""
    rest: list[ast.AST] = []
    child: ast.AST = node
    while (parent := parents.get(id(child))) is not None and not isinstance(parent, SCOPE_NODES):
        for block in _statement_blocks(parent):
            if (index := next((place for place, item in enumerate(block) if item is child), None)) is not None:
                rest += block[index + 1 :]
        if isinstance(parent, (ast.For, ast.AsyncFor, ast.While)) and any(child is item for item in parent.body):
            rest += [*parent.body, *([parent.test] if isinstance(parent, ast.While) else [])]
        # By its text, so the target a with stores to and the name the call loads read alike.
        if isinstance(parent, (ast.With, ast.AsyncWith)) and any(
            {ast.unparse(item.context_expr), ast.unparse(item.optional_vars) if item.optional_vars else ""} & spellings
            for item in parent.items
        ):
            return rest
        child = parent
    return None


def _enclosing_scopes(
    scope: str, classes: set[str], bindings: Mapping[str, Mapping[str, list[_Binding]]]
) -> list[Mapping[str, list[_Binding]]]:
    """The bindings of each function around a scope, innermost first, whose names its body reads as free names; a
    class's body is passed by, as Python passes it by."""
    parts = scope.split(".")
    around = [".".join(parts[:end]) for end in range(len(parts) - 1, 0, -1)]
    return [bindings.get(name, {}) for name in around if name not in classes]


def _flag_given(node: ast.expr | None) -> bool:
    """Whether an argument may be true: given, and not the constant False, None, or zero."""
    return node is not None and not (isinstance(node, ast.Constant) and not node.value)


def _inert_functions(tree: ast.Module, aliases: dict[str, str]) -> frozenset[str]:
    """The names of the module's functions, at any depth, whose body only logs, passes, or returns nothing, which an
    error callback of that name swallows the error with."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and all(
            _only_logs(statement, aliases)
            or (isinstance(statement, ast.Return) and _empty(statement.value))
            or (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant))
            for statement in node.body
        ):
            found.add(node.name)
    return frozenset(found)


def _swallowing_callback(callback: ast.expr | None, inert: frozenset[str], aliases: dict[str, str]) -> bool:
    """Whether an error callback swallows each error it is handed: None, a lambda that calls and raises nothing, a log
    call named uncalled, as `print` or `logger.warning` is, or a function of the module, by its name or as a method,
    whose body only logs."""
    if callback is None or (isinstance(callback, ast.Constant) and callback.value is None):
        return True
    if isinstance(callback, ast.Lambda):
        return not any(isinstance(node, ast.Call) for node in ast.walk(callback.body))
    if _only_logs(ast.Expr(ast.Call(callback, [], [])), aliases):
        return True
    name = (
        callback.id if isinstance(callback, ast.Name) else callback.attr if isinstance(callback, ast.Attribute) else ""
    )
    return name in inert


def _listing_answer(node: ast.AST, aliases: dict[str, str], inert: frozenset[str]) -> str | None:
    """How a call lists or removes a folder so that one it cannot list or remove reads as empty or gone, or None."""
    if not isinstance(node, ast.Call):
        return None
    named = qualified_name(node.func, aliases)
    method = node.func.attr if isinstance(node.func, ast.Attribute) else ""
    if named in GLOB_FUNCTIONS or method in GLOB_METHODS:
        return (
            f"lists a folder with {named if named in GLOB_FUNCTIONS else method}, which matches nothing in a folder it "
            "cannot list; call ejryan89-skill-core's file_presence.matching, which raises there, or list it with "
            "iterdir or an os.walk whose onerror raises"
        )
    path_walk = (
        method == "walk"
        and named not in MODULE_WALKS
        and not (
            isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in ("self", "cls")
        )
    )
    if named in WALKS or path_walk:
        onerror = call_argument(node, *PATH_WALK_ERROR) if path_walk else call_argument(node, WALKS[named], "onerror")
        # An unpacking may not hold one, so it shows no onerror.
        if isinstance(onerror, ast.Starred) or _swallowing_callback(onerror, inert, aliases):
            walk = "a path's walk" if path_walk else named
            keyword = "on_error" if path_walk else "onerror"
            return (
                f"walks a folder with {walk} and no {keyword} that raises, which passes by a folder it cannot list; "
                f"give it an {keyword} that raises"
            )
    if named in DISCARDING_REMOVALS:
        position, keyword = DISCARDING_REMOVALS[named]
        if _flag_given(call_argument(node, position, keyword)):
            return (
                f"removes a folder with {named} given {keyword}, which reads one it could not remove as gone; let "
                "the error through"
            )
    for place, name in REMOVAL_CALLBACKS.get(named, ()):
        callback = call_argument(node, place, name)
        if callback is not None and _swallowing_callback(callback, inert, aliases):
            return (
                f"removes a folder with {named} given an {name} that swallows the error, which reads one it could "
                "not remove as gone; let the error through"
            )
    return None


def _declared_names(tree: ast.Module) -> frozenset[str]:
    """Each name a `global` or `nonlocal` statement of the module declares, whose binding outlives its function."""
    return frozenset(
        name for node in ast.walk(tree) if isinstance(node, (ast.Global, ast.Nonlocal)) for name in node.names
    )


def _presence_module_values(
    tree: ast.Module, parents: Mapping[int, ast.AST], bindings: Mapping[str, Mapping[str, list[_Binding]]]
) -> dict[str, list[ast.expr | None]]:
    """Each value the module binds each name to: at its top level, an item of a tuple or list target included, as
    `_bound_value` reads one, and in a function that declares the name global."""
    found = {name: list(values) for name, values in _module_values(tree).items()}
    for node in _module_level_nodes(tree):
        parent = parents.get(id(node))
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store) and isinstance(parent, (ast.Tuple, ast.List)):
            found.setdefault(node.id, []).append(_bound_value(node, parent, parents))
    for node, scope in scoped_nodes(tree.body):
        if isinstance(node, ast.Global):
            for name in node.names:
                found.setdefault(name, []).extend(binding.value for binding in bindings.get(scope, {}).get(name, []))
    return found


def _presence_answers(tree: ast.Module, aliases: dict[str, str]) -> Iterator[tuple[ast.AST, str, str]]:
    """Each node where a failed stat, listing, read, or removal is read as nothing there, or a refusal names something
    of another kind as missing, with its scope and its refusal."""
    parents = _parents(tree)
    bindings = _scope_bindings(tree, parents)
    raising = _raising_ifs(tree, parents)
    subjects = _match_subjects(tree, bindings)
    falling = _falling_matches(tree, parents, aliases, subjects)
    inert = _inert_functions(tree, aliases)
    handlers = _Handlers(
        aliases,
        _declared_names(tree),
        _module_tuples(tree),
        _falling_tries(tree),
        _returned_names(tree),
        _read_names(tree),
        parents,
        _presence_module_values(tree, parents, bindings),
        _TreeReaders.of(tree, aliases),
    )
    readers: dict[str, _PresenceReader] = {}
    classes = {scope for node, scope in scoped_nodes(tree.body) if isinstance(node, ast.ClassDef)}
    for node, scope in scoped_nodes(tree.body):
        reader = readers.setdefault(
            scope, _PresenceReader(aliases, bindings.get(scope, {}), raising, falling, subjects)
        )
        if isinstance(node, ast.expr) and (predicate := _presence_predicate(node, aliases)):
            yield (
                node,
                scope,
                f"reads presence with {predicate}, which answers False for a path it cannot stat as for one that is "
                "not there; call ejryan89-skill-core's file_presence (is_present, is_directory, or is_there, whether "
                "what a reader meets is there; is_occupied, whether anything takes the place, a link to nothing "
                "included), which lets a failed stat through",
            )
        elif refused := reader.refusal(node):
            yield (
                node,
                scope,
                f"refuses on {refused}'s False, which it also answers for a path of another kind, so the refusal names "
                "it as missing; call ejryan89-skill-core's file_presence.refusal_reason, which names each cause",
            )
        elif listing := _listing_answer(node, aliases, inert):
            yield node, scope, listing
        elif handled := _handled_answer(
            node, handlers, bindings.get(scope, {}), _enclosing_scopes(scope, classes, bindings)
        ):
            yield node, scope, handled


def presence_problems(root: Path, files: list[Path]) -> list[str]:
    """Each presence predicate, glob, walk, or removal outside file_presence and link_probe that reads a path it
    cannot stat, list, read, or remove as nothing there, and each refusal that names something of another kind as
    missing, that no PRESENCE_ALLOWED entry sanctions."""
    problems: list[str] = []
    paths = [path for path in claim_files(root, files) if path.relative_to(root).as_posix() not in PRESENCE_HOMES]
    if not paths:
        return [nothing_read("non-test Python module under the claim roots", "presence")]
    for _, name, tree in python_trees(paths, root, problems):
        aliases = import_aliases(tree)
        found = [
            (getattr(node, "lineno", 0), scope, f"{refusal}, or state why in {PRESENCE_ALLOWANCE}")
            for node, scope, refusal in _presence_answers(tree, aliases)
        ]
        problems += sanctioned_problems(name, tree, PRESENCE_ALLOWANCE, found)
    return problems


# A failure is reported as itself. A formatted string that names the exit status a command ended with, a `returncode`
# read on any receiver or through a name its function binds to one, names the reason the command gave in the same
# message too: its output, a `stdout`, `stderr`, or `output` read, `flat_text` or `flat_text.reason_line` of it, a
# name its function binds to one of those, or the result itself handed to a call, in the formatted string or in a
# string concatenated to it. A status named alone is read as the fallback for a command that printed nothing where the
# formatted string is a later value of an `or` after a value that reads the output, as
# `reason_line(result.stderr) or f"git exited {result.returncode}"` is, the branch of an `if` or a conditional
# expression its test takes when the output is empty, a message kept in a name the function joins to the output in
# another formatted string, as `stated` in f"{stated}: {reason}", or one that says the command printed nothing. An
# `except` clause that takes a failed read's OSError, as `_swallows` reads that family, and answers with a message of
# its own, a string of more than one word anywhere in its body, without reading the error it binds, other than as a
# `raise ... from` cause, which the line a failure prints leaves out, drops the error's reason; one that takes a
# decode's UnicodeError alone says the text is not UTF-8, which is its reason. Any such site states why in a
# module-level REASON_ALLOWED = {scope: reason}, its reason naming where the command's output does reach the reader.
#
# Stated limits: a status read through an attribute or a name bound outside the message's own function, or through a
# getattr of a constant name; output read through a name bound in another function, as a helper's parameter; a reason
# held in a name the message's function binds only after a branch, which reads as bound; a message kept in a name the
# function joins to the output in any one formatted string, though another may return it alone; a status formatted by
# `%`, `.format`, `+ str()`, or a join; a handler of an error outside the OSError family, such as CalledProcessError; a
# message held in a module constant or a single word; a handler that reads the error only for its type's name; and a
# handler that hands its message to a function that reads the error from sys.exc_info().
REASON_ALLOWANCE = "REASON_ALLOWED"
EXIT_STATUS = "returncode"
# What a command printed, as a finished run holds it: subprocess's and bounded_process's results, git_client's
# GitResult, and a CalledProcessError.
OUTPUT_FIELDS = frozenset({"stdout", "stderr", "output"})
# The readers that make a command's output one bounded line of reason, flat_text's.
REASON_READERS = frozenset({"reason_line", "flat_text"})
# What a message says of a command whose status is all it gave.
PRINTED_NOTHING = "printed nothing"


def _own_nodes(body: Sequence[ast.AST]) -> Iterator[ast.AST]:
    """Each node of a block or expressions, outside a function or class it defines, at its first level or below: a
    lambda's body is its own."""

    def own(nodes: Iterable[ast.AST]) -> list[ast.AST]:
        return [node for node in nodes if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]

    pending = own(body)
    while pending:
        node = pending.pop()
        yield node
        pending.extend(own(ast.iter_child_nodes(node)))


def _is_status(node: ast.AST) -> TypeGuard[ast.Attribute]:
    return isinstance(node, ast.Attribute) and node.attr == EXIT_STATUS


def _is_output(node: ast.AST) -> bool:
    if isinstance(node, ast.Attribute):
        return node.attr in OUTPUT_FIELDS
    if isinstance(node, ast.Call):
        callee = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        return callee in REASON_READERS
    return False


def _outside_messages(node: ast.AST) -> Iterator[ast.AST]:
    """Each node of an expression outside the formatted strings it holds."""
    pending: list[ast.AST] = [node]
    while pending:
        found = pending.pop()
        if isinstance(found, ast.JoinedStr):
            continue
        yield found
        pending.extend(ast.iter_child_nodes(found))


class _FunctionReads:
    """What one function, or a module's top level, reads a command's exit status and output through: the names it
    binds, by an assignment, an annotated assignment, or an assignment expression, a tuple's or a list's names to the
    whole value, to a value that reads an exit status outside a message, or that reads output, itself or through another
    such name, each found once for the function, and its formatted strings."""

    def __init__(self, scope: ast.AST) -> None:
        self.values: dict[str, list[ast.expr]] = {}
        self.messages: list[ast.JoinedStr] = []
        for node in _own_nodes(getattr(scope, "body", [])):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    for name in _names(target):
                        self.values.setdefault(name.id, []).append(node.value)
            elif isinstance(node, ast.AnnAssign | ast.NamedExpr) and isinstance(node.target, ast.Name) and node.value:
                self.values.setdefault(node.target.id, []).append(node.value)
            elif isinstance(node, ast.JoinedStr):
                self.messages.append(node)
        self.status_names = self._closure(self.reads_status)
        self.output_names = self._closure(self.reads_output)
        self._name_receivers = MemoizedWalk(self._receivers_of_name, frozenset[str]())

    def _closure(self, reads: Callable[[ast.AST, Set[str]], bool]) -> frozenset[str]:
        names: set[str] = set()
        changed = True
        while changed:
            changed = False
            for name, values in self.values.items():
                if name not in names and any(reads(value, names) for value in values):
                    names.add(name)
                    changed = True
        return frozenset(names)

    @staticmethod
    def reads_status(node: ast.AST, names: Set[str]) -> bool:
        """Whether an expression reads an exit status outside the messages it holds, itself or through `names`."""
        return any(
            _is_status(found) or (isinstance(found, ast.Name) and found.id in names)
            for found in _outside_messages(node)
        )

    @staticmethod
    def reads_output(node: ast.AST, names: Set[str]) -> bool:
        """Whether an expression reads a command's output, itself or through `names`."""
        return any(_is_output(found) or (isinstance(found, ast.Name) and found.id in names) for found in ast.walk(node))

    def receivers(self, node: ast.AST) -> set[str]:
        """The results whose exit status an expression reads, by their spelling, through the names it reads too."""
        found: set[str] = set()
        for part in ast.walk(node):
            if _is_status(part):
                found.add(ast.dump(part.value))
            elif isinstance(part, ast.Name) and part.id in self.status_names:
                found |= self._name_receivers(part.id)
        return found

    def _receivers_of_name(self, name: str, walk: MemoizedWalk[str, frozenset[str]]) -> frozenset[str]:
        """The results whose exit status a name's values read, each name answered once through `walk`."""
        return frozenset().union(*(self.receivers(value) for value in self.values[name]))

    def status(self, node: ast.AST) -> bool:
        return self.reads_status(node, self.status_names) or any(_is_status(found) for found in ast.walk(node))

    def output(self, node: ast.AST, receivers: Set[str] = frozenset()) -> bool:
        """Whether an expression reads a command's output, or one of `receivers`, the results whose status a message
        names, other than through that status."""
        statuses = {id(found.value) for found in ast.walk(node) if _is_status(found)}
        return self.reads_output(node, self.output_names) or any(
            ast.dump(found) in receivers and id(found) not in statuses
            for found in ast.walk(node)
            if isinstance(found, ast.expr)
        )


def _negated(test: ast.expr) -> ast.expr | None:
    return test.operand if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not) else None


def _fallback(child: ast.AST, parent: ast.AST, reads: _FunctionReads) -> bool:
    """Whether a message under `parent` names a status alone only where its command printed nothing: a later value of an
    `or` after its output, or the branch of an `if` or a conditional expression taken when the output is empty."""
    if isinstance(parent, ast.BoolOp) and isinstance(parent.op, ast.Or) and child in parent.values:
        return any(reads.output(value) for value in parent.values[: parent.values.index(child)])
    if isinstance(parent, ast.IfExp | ast.If):
        negated = _negated(parent.test)
        if child in parent.body if isinstance(parent.body, list) else child is parent.body:
            return negated is not None and reads.output(negated)
        return negated is None and reads.output(parent.test)
    return False


def _status_message(formatted: ast.JoinedStr, reads: _FunctionReads, parents: Mapping[int, ast.AST]) -> bool:
    """Whether a formatted string names an exit status without the reason its command gave: see REASON_ALLOWANCE."""
    statuses = [
        part.value for part in formatted.values if isinstance(part, ast.FormattedValue) and reads.status(part.value)
    ]
    if not statuses:
        return False
    receivers = {receiver for status in statuses for receiver in reads.receivers(status)}
    message: ast.AST = formatted
    while isinstance(parent := parents.get(id(message)), ast.BinOp) and isinstance(parent.op, ast.Add):
        message = parent
    if reads.output(message, receivers) or any(
        isinstance(part, ast.Constant) and isinstance(part.value, str) and PRINTED_NOTHING in part.value
        for part in ast.walk(message)
    ):
        return False
    child: ast.AST = message
    while (parent := parents.get(id(child))) is not None and not isinstance(
        parent, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)
    ):
        if _fallback(child, parent, reads):
            return False
        # A message kept in a name, read where it is joined to the output or the result, as `stated` before
        # f"{stated}: {reason}", is named with its reason there.
        if isinstance(parent, ast.Assign) and child is parent.value:
            names = {name.id for target in parent.targets for name in _names(target)}
            return not any(
                reads.output(joined, receivers)
                for joined in reads.messages
                if any(isinstance(found, ast.Name) and found.id in names for found in ast.walk(joined))
            )
        child = parent
    return True


def _reasonless_handler(handler: ast.ExceptHandler) -> bool:
    """Whether a handler answers with a message of its own, a string of more than one word, without reading the error it
    binds other than as a `raise ... from` cause."""
    causes = {
        id(node.cause) for node in _own_nodes(handler.body) if isinstance(node, ast.Raise) and node.cause is not None
    }
    if handler.name and any(
        isinstance(node, ast.Name) and node.id == handler.name and id(node) not in causes
        for node in _own_nodes(handler.body)
    ):
        return False
    return any(
        isinstance(node, ast.JoinedStr)
        or (isinstance(node, ast.Constant) and isinstance(node.value, str) and len(node.value.split()) > 1)
        for node in _own_nodes(handler.body)
    )


def _reasonless_failures(tree: ast.Module, aliases: dict[str, str]) -> Iterator[tuple[ast.AST, str, str]]:
    """Each message that names an exit status alone, and each handler of a failed read that drops the error's reason,
    with its scope and its refusal."""
    parents: dict[int, ast.AST] = {}
    owners: dict[int, ast.AST] = {}
    pending: list[tuple[ast.AST, ast.AST]] = [(tree, tree)]
    while pending:
        node, owner = pending.pop()
        owners[id(node)] = owner
        inner = node if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) else owner
        for child in ast.iter_child_nodes(node):
            parents[id(child)] = node
            pending.append((child, inner))
    tuples = _module_tuples(tree)
    reads: dict[int, _FunctionReads] = {}
    for node, scope in scoped_nodes(tree.body):
        if isinstance(node, ast.JoinedStr):
            owner = owners[id(node)]
            if id(owner) not in reads:
                reads[id(owner)] = _FunctionReads(owner)
            if _status_message(node, reads[id(owner)], parents):
                yield (
                    node,
                    scope,
                    "names a command's exit status without the reason it gave; name its output through "
                    "flat_text.reason_line, or name the status alone only where it printed nothing",
                )
        if isinstance(node, (ast.Try, ast.TryStar)):
            for handler in node.handlers:
                if _swallows(handler.type, aliases, tuples) and _reasonless_handler(handler):
                    yield (
                        handler,
                        scope,
                        "answers an OSError with a message of its own that drops the error's reason; name the error's "
                        "text in it",
                    )


def reason_problems(root: Path, files: list[Path]) -> list[str]:
    """Each message that names a command's exit status without the reason it gave, and each handler of a failed read
    that answers with a message dropping the error's reason, that no REASON_ALLOWED entry sanctions."""
    claimed = claim_files(root, files)
    if not claimed:
        return [nothing_read("non-test Python module under the claim roots", "reason")]
    problems: list[str] = []
    for _, name, tree in python_trees(claimed, root, problems):
        aliases = import_aliases(tree)
        found = [
            (getattr(node, "lineno", 0), scope, f"{refusal}, or state why in {REASON_ALLOWANCE}")
            for node, scope, refusal in _reasonless_failures(tree, aliases)
        ]
        problems += sanctioned_problems(name, tree, REASON_ALLOWANCE, found)
    return problems


# ejryan89-skill-core's json_reader is the one parse of JSON, refusing a repeated key, a bare NaN or Infinity, a number
# too large for a float, and nesting past the recursion limit, where the json module's own readers keep a repeated
# key's last value and read NaN as a float. Any other parse states why in a module-level
# JSON_PARSE_ALLOWED = {scope: reason}, as where a function parses the text it just serialized.
JSON_PARSERS = frozenset({"json.loads", "json.load", "json.JSONDecoder", "json.decoder.JSONDecoder"})
JSON_READER = "skills/ejryan89-skill-core/scripts/json_reader.py"
JSON_PARSE_ALLOWANCE = "JSON_PARSE_ALLOWED"
# ejryan89-skill-core's python_reader is the one parse of Python source and of a Python literal, raising what the
# parser raises on bad content, a SyntaxError, a MemoryError or RecursionError past its limits, a ValueError, or a
# TypeError, as one family; the owner-only rule refuses either parser anywhere else.
PYTHON_PARSERS = frozenset({"ast.parse", "ast.literal_eval"})
PYTHON_READER = "skills/ejryan89-skill-core/scripts/python_reader.py"
# Python's home lookups read the profile folder's variable as given, so a relative one names a folder under the working
# directory. ejryan89-skill-core's executable_locator.absolute_home refuses one by name, and the deployer's platform
# seam reads the home its own way; the owner-only rule refuses either lookup anywhere else.
HOME_LOOKUPS = frozenset({"pathlib.Path.home", "os.path.expanduser", "pathlib.Path.expanduser"})
HOME_READERS = frozenset({"skills/ejryan89-skill-core/scripts/executable_locator.py", "deployer/platform_support.py"})


def _looked_up(node: ast.AST, aliases: dict[str, str]) -> list[str]:
    """Each qualified name a node reads: a name or an attribute it loads, or what a lookup literal_lookups reads on one
    reads, as `getattr(json, "loads")` and `vars(json)["loads"]` read json.loads; empty for anything else."""
    if isinstance(node, ast.Attribute | ast.Name) and isinstance(node.ctx, ast.Load):
        return [name] if (name := qualified_name(node, aliases)) else []
    return [
        f"{owner}.{literal}"
        for lookup, literal in literal_lookups(node, lambda function: [qualified_name(function, aliases)])
        if (owner := qualified_name(lookup.receiver, aliases))
    ]


def json_parse_problems(root: Path, files: list[Path]) -> list[str]:
    """Each use of the json module's own parsers outside json_reader, as an attribute or an imported name, that no
    JSON_PARSE_ALLOWED entry sanctions."""
    problems: list[str] = []
    paths = [path for path in claim_files(root, files) if path.relative_to(root).as_posix() != JSON_READER]
    if not paths:
        return [nothing_read("non-test Python module under the claim roots", "json parse")]
    for _, name, tree in python_trees(paths, root, problems):
        aliases = import_aliases(tree)
        found = [
            (
                node.lineno,
                scope,
                f"parses JSON with {parser}, which keeps a repeated key's last value and reads NaN; call "
                f"ejryan89-skill-core's json_reader, the one parse of JSON, or state why in {JSON_PARSE_ALLOWANCE}",
            )
            for node, scope in scoped_nodes(tree.body)
            if isinstance(node, ast.expr)
            for parser in _looked_up(node, aliases)
            if parser in JSON_PARSERS
        ]
        problems += sanctioned_problems(name, tree, JSON_PARSE_ALLOWANCE, found)
    return problems


# ejryan89-skill-core's whole_number is the one reader of a whole number from text, taking ASCII digits alone up to a
# cap and raising its caller's named error, where int() reads every Unicode digit, a sign, spaces, and underscores, and
# past the interpreter's digit limit raises a ValueError that names no input. So neither int() nor float(), which
# reads the same and nan and inf too and gives an infinity past a float's range, converts a regular-expression group,
# an item of a findall() list or of one of its tuples among them, or a value an isdigit(), isdecimal(), or isnumeric()
# test admitted, which passes a digit such as a superscript two that either then refuses.
# Nor does an argparse option read its number with int() or float(): an add_argument's type is never int or float,
# through an alias, a getattr, a functools.partial, or a `**` literal (resolved_calls), and a function or lambda the
# module gives an add_argument as its type never converts its own parameter's text, through a method call on it, an
# index, or a local name bound to one, with int() or float(); the option takes
# whole_number.argument, or seconds_option.positive_seconds for a time. Any other conversion states why in a
# module-level INT_PARSE_ALLOWED = {scope: reason}, as where the pattern itself bounds the digits. A type built by a
# call, as a factory's inner function, and one another module defines, are read only by what they resolve to.
WHOLE_NUMBER_READER = "skills/ejryan89-skill-core/scripts/whole_number.py"
INT_PARSE_ALLOWANCE = "INT_PARSE_ALLOWED"
# What each number type an argparse option may name reads beyond a number's ASCII digits.
ARGUMENT_NUMBER_TYPES = {
    "int": "a sign, spaces, underscores, and every Unicode decimal digit",
    "float": "a sign, spaces, underscores, every Unicode decimal digit, nan, and inf",
}


# The objects whose functions and methods a call may name through the re module: a call on either names its pattern or
# its match first, as re.fullmatch(pattern, text) and re.Pattern.fullmatch(pattern, text) do.
REGEX_OWNERS = frozenset({"re", "re.Pattern", "re.Match"})
# The callables int() and float() are reached by, through the module's imports, each by the builtin it is.
INT_CALLABLES = frozenset({"int", "builtins.int"})
CONVERSION_CALLABLES = {**dict.fromkeys(INT_CALLABLES, "int"), "float": "float", "builtins.float": "float"}
# What each conversion does with text that is no bounded run of ASCII digits, as the policy words it.
CONVERSION_FAULTS = {
    "int": "reads more than ASCII digits and past the digit limit raises a ValueError naming no input",
    "float": "reads more than ASCII digits, nan and inf among them, and gives an infinity past a float's range",
}
MAP_CALLABLES = frozenset({"map", "builtins.map"})


def _names(target: ast.expr) -> list[ast.Name]:
    """The names an assignment target binds, through tuples, lists, and a starred name."""
    if isinstance(target, ast.Name):
        return [target]
    if isinstance(target, ast.Starred):
        return _names(target.value)
    if isinstance(target, ast.Tuple | ast.List):
        return [name for element in target.elts for name in _names(element)]
    return []


def _branches(node: ast.expr) -> list[ast.expr]:
    """The values an expression may take: each branch of a conditional expression and each operand of `and` or `or`,
    through any nesting, or the expression itself."""
    if isinstance(node, ast.IfExp):
        return [*_branches(node.body), *_branches(node.orelse)]
    if isinstance(node, ast.BoolOp):
        return [branch for value in node.values for branch in _branches(value)]
    return [node]


def _bindings(node: ast.AST) -> list[tuple[ast.AST, list[ast.Name], ast.expr]]:
    """Each name list an assignment, a walrus, a for loop, or a comprehension binds, with the node whose scope reads
    the names and the value or iterable it binds them from. A walrus's target is read from the walrus itself, whose
    scope finds the one the name is bound in."""
    if isinstance(node, ast.Assign):
        return [(node, _names(target), node.value) for target in node.targets]
    if isinstance(node, ast.NamedExpr):
        return [(node, _names(node.target), node.value)]
    if isinstance(node, ast.AnnAssign) and node.value is not None:
        return [(node.target, _names(node.target), node.value)]
    if isinstance(node, ast.For | ast.AsyncFor | ast.comprehension):
        return [(node.target, _names(node.target), node.iter)]
    return []


def _unstripped(node: ast.expr) -> ast.expr:
    """An expression with each strip(), lstrip(), or rstrip() call on its end taken off."""
    while (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in ("strip", "lstrip", "rstrip")
    ):
        node = node.func.value
    return node


class _ModuleNumbers:
    """What a module binds that int() must not convert, each name by the scope that binds it, wherever in the module it
    is read: the names bound to a regular-expression match, the names bound to a group of one or to a list of them, and
    each expression a digit test admitted, by the scope of the name it reads and its dump with any strip() calls taken
    off. A function or method of re counts by the name the module's imports resolve it to, a bare import and an alias
    included, and a method of a compiled pattern or a match by its name on any receiver."""

    def __init__(self, tree: ast.Module, resolver: CallableResolver) -> None:
        self.resolver = resolver
        self.matches: set[tuple[int, str]] = set()
        self.groups: set[tuple[int, str]] = set()
        self.tested: dict[tuple[int, str], str] = {}
        nodes = list(ast.walk(tree))
        # A binding may read a name another binds later in the walk, so they are read until they add no name.
        while True:
            known = len(self.matches) + len(self.groups)
            for node in nodes:
                self.bind(node)
            if len(self.matches) + len(self.groups) == known:
                break
        for node in nodes:
            self.test(node)

    def _key(self, node: ast.AST, name: str) -> tuple[int, str]:
        """The scope that binds a name where a node reads or binds it, with the name."""
        scope = self.resolver.scopes.get(id(node))
        owner = scope.owner(name) if scope is not None else None
        return (id(owner) if owner is not None else 0, name)

    def regex_call(self, node: ast.AST, *methods: str) -> tuple[str, bool] | None:
        """The method a call of one of `methods` makes, and whether it is given the pattern or the match first, or None
        for any other call: re's function or a method named on re.Pattern or re.Match, through the module's imports
        or a lookup of a constant name attribute_lookups reads on one of them, as getattr(re, "match") or
        vars(re)["match"], or a method by its name on any other receiver."""
        if not isinstance(node, ast.Call):
            return None
        function = node.func

        def names(called: ast.expr) -> list[str]:
            return [self.resolver.name(called)]

        if attribute_lookups(function, names):
            for lookup, literal in literal_lookups(function, names):
                if lookup.alone and literal in methods:
                    return literal, self.resolver.name(lookup.receiver) in REGEX_OWNERS
            return None
        owner, _, method = self.resolver.name(function).rpartition(".")
        if owner in REGEX_OWNERS and method in methods:
            return method, True
        if isinstance(function, ast.Attribute) and function.attr in methods:
            return function.attr, False
        return None

    def is_group(self, node: ast.expr) -> bool:
        """Whether an expression is a group of a match: a group() call, an index of groups(), groupdict(), or
        findall() or of a match, an index of a group, as of a findall tuple, or a name bound to one, or a conditional
        expression or a boolean operation one of whose values is."""
        return any(self._group(branch) for branch in _branches(node))

    def _group(self, node: ast.expr) -> bool:
        if self.regex_call(node, "group") is not None:
            return True
        if isinstance(node, ast.Subscript):
            value = node.value
            return (
                self.regex_call(value, "groups", "groupdict", "findall") is not None
                or (isinstance(value, ast.Name) and self._key(value, value.id) in self.matches)
                or self.is_group(_unstripped(value))
            )
        return isinstance(node, ast.Name) and self._key(node, node.id) in self.groups

    def _lists_groups(self, node: ast.expr) -> bool:
        """Whether an expression's items are groups: a groups() or findall() call, through a zip(), enumerate(),
        sorted(), or reversed() over one, or a name bound to one."""
        if isinstance(node, ast.Call) and self.resolver.name(node.func) in ("zip", "enumerate", "sorted", "reversed"):
            return any(self._lists_groups(argument) for argument in node.args)
        return self.regex_call(node, "groups", "findall") is not None or self.is_group(node)

    def bind(self, node: ast.AST) -> None:
        """Record what one node binds to a match or a group."""
        for place, names, value in _bindings(node):
            branches = _branches(value)
            if any(self.regex_call(branch, "match", "fullmatch", "search", "finditer") for branch in branches):
                self.matches.update(self._key(place, name.id) for name in names)
            elif any(self._lists_groups(branch) for branch in branches):
                self.groups.update(self._key(place, name.id) for name in names)

    def _place(self, node: ast.expr) -> tuple[int, str]:
        """Where a tested expression is read: the scope binding the name it reads, through its attributes, indexes,
        and calls, with its dump with any strip() calls taken off."""
        root: ast.expr = node
        while isinstance(root, ast.Attribute | ast.Subscript | ast.Call):
            root = root.func if isinstance(root, ast.Call) else root.value
        scope = self._key(root, root.id)[0] if isinstance(root, ast.Name) else id(self.resolver.scopes.get(id(node)))
        return scope, ast.dump(_unstripped(node))

    def test(self, node: ast.AST) -> None:
        """Record the expression a digit test or a regular-expression test on this node admits, with how to name the
        test."""
        if not isinstance(node, ast.Call):
            return
        if isinstance(node.func, ast.Attribute) and node.func.attr in ("isdigit", "isdecimal", "isnumeric"):
            self.tested.setdefault(self._place(_unstripped(node.func.value)), f"an {node.func.attr}() test")
            return
        found = self.regex_call(node, "match", "fullmatch", "search")
        if found is None:
            return
        method, pattern_first = found
        # re.fullmatch(pattern, text) tests its second argument, and a compiled pattern's fullmatch(text) its first.
        index = 1 if pattern_first else 0
        if len(node.args) > index:
            self.tested.setdefault(self._place(node.args[index]), f"a regular-expression {method}()")

    def refusal(self, call: ast.Call) -> tuple[str, str] | None:
        """What a one-argument int() or float() call converts that it must not, or a map(int, ...) or map(float, ...)
        over groups, with the builtin, or None. A strip() leaves a group's digits as they were, so a stripped group is
        one too."""
        called = self.resolver.name(call.func)
        if called in MAP_CALLABLES and len(call.args) >= 2:
            mapped = CONVERSION_CALLABLES.get(self.resolver.name(call.args[0]))
            if mapped and any(self._lists_groups(item) for item in call.args[1:]):
                return "regular-expression groups", mapped
            return None
        builtin = CONVERSION_CALLABLES.get(called)
        if builtin is None or len(call.args) != 1 or call.keywords:
            return None
        argument = call.args[0]
        if self.is_group(_unstripped(argument)):
            return "a regular-expression group", builtin
        test = self.tested.get(self._place(argument))
        return (f"a value {test} admitted", builtin) if test else None


def _number_types(given: ast.expr, resolver: CallableResolver, seen: set[int] | None = None) -> set[str]:
    """The number types of ARGUMENT_NUMBER_TYPES an add_argument's type may be: one it names, through the module's
    imports and bindings, a getattr of builtins included, or the function a functools.partial of one binds.

    Each partial is read once for the type asked about, in `seen`: one that leads back to itself, as
    `kind = functools.partial(kind, base=0)` in a loop, adds no type its first read has not, since the types are their
    union."""
    seen = set() if seen is None else seen
    kinds = {reference.name.removeprefix("builtins.") for reference in resolved_references(given, resolver)}
    for value in bound_values(given, resolver):
        if (
            isinstance(value, ast.Call)
            and id(value) not in seen
            and value.args
            and any(reference.name in PARTIAL_CALLS for reference in resolved_references(value.func, resolver))
        ):
            seen.add(id(value))
            kinds |= _number_types(value.args[0], resolver, seen)
    return kinds & set(ARGUMENT_NUMBER_TYPES)


def _type_functions(
    given: ast.expr, resolver: CallableResolver, functions: list[ast.FunctionDef | ast.AsyncFunctionDef]
) -> list[ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda]:
    """The functions and lambdas of this module an add_argument's type may be: a lambda given or bound to a name, and a
    function the module defines in the scope that owns the name the type reads."""
    found: list[ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda] = []
    for value in bound_values(given, resolver):
        if isinstance(value, ast.Lambda):
            found.append(value)
        elif isinstance(value, ast.Name) and (scope := resolver.scopes.get(id(value))) is not None:
            owner = scope.owner(value.id)
            found += [
                function
                for function in functions
                if function.name == value.id and owner is not None and resolver.scopes.get(id(function)) is owner
            ]
    return found


def _argument_conversions(
    tree: ast.Module, resolver: CallableResolver
) -> tuple[dict[int, str], dict[int, tuple[str, str, str]]]:
    """Each add_argument call whose type is a number type, by the call, with the type; and each int() or float() call
    in a function or lambda the module gives an add_argument as its type that converts one of that function's own
    parameters, stripped or not, by the call, with the builtin, the parameter, and the function's name."""
    functions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)]
    typed: dict[int, str] = {}
    converted: dict[int, tuple[str, str, str]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        for read in resolved_calls(node, resolver):
            if read.attribute != "add_argument":
                continue
            for given in read.keywords.get("type", []):
                if kinds := _number_types(given, resolver):
                    typed.setdefault(id(node), sorted(kinds)[-1])
                for function in _type_functions(given, resolver, functions):
                    converted |= _parameter_conversions(function, resolver)
    return typed, converted


def _text_source(node: ast.expr) -> ast.Name | None:
    """The name an expression takes its text from through method calls on it, its attributes, and indexes into it, as
    `value.replace(",", "").strip()` and `value[1:]` take `value`'s, or None for any other expression: a function
    given the name, as `len(value)`, computes something else from it."""
    while isinstance(node, ast.Attribute | ast.Subscript | ast.Call):
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Attribute):
                return None
            node = node.func.value
        else:
            node = node.value
    return node if isinstance(node, ast.Name) else None


def _parameter_conversions(
    function: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda, resolver: CallableResolver
) -> dict[int, tuple[str, str, str]]:
    """Each int() or float() call in a function that converts the text of one of its own parameters, by the call, with
    the builtin, the name it converts, and the function's name. The text is the parameter's, and that of a method call
    on it, an attribute or an index of it, or a name the function binds to one of these, as
    `text = value.lower()` binds `text`, each name by the scope that binds it."""
    arguments = function.args

    def key(name: ast.Name) -> tuple[int, str] | None:
        scope = resolver.scopes.get(id(name))
        owner = scope.owner(name.id) if scope is not None else None
        return (id(owner), name.id) if owner is not None else None

    received = {
        (id(scope), argument.arg)
        for argument in [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]
        if (scope := resolver.scopes.get(id(argument))) is not None
    }
    bindings = [
        (target, value) for node in ast.walk(function) for _place, names, value in _bindings(node) for target in names
    ]
    # A binding may read a name another binds later in the walk, so they are read until they add no name.
    while True:
        known = len(received)
        for target, value in bindings:
            source = _text_source(value)
            if source is not None and key(source) in received and (bound := key(target)) is not None:
                received.add(bound)
        if len(received) == known:
            break
    label = function.name if not isinstance(function, ast.Lambda) else "a lambda"
    found: dict[int, tuple[str, str, str]] = {}
    for call in ast.walk(function):
        if not isinstance(call, ast.Call) or not call.args:
            continue
        builtin = resolver.name(call.func).removeprefix("builtins.")
        source = _text_source(call.args[0])
        if builtin in ARGUMENT_NUMBER_TYPES and source is not None and key(source) in received:
            found[id(call)] = (builtin, source.id, label)
    return found


def int_parse_problems(root: Path, files: list[Path]) -> list[str]:
    """Each one-argument int() call outside whole_number that converts a regular-expression group or a value a digit
    test admitted, each add_argument whose type is int or float, and each int() or float() of its own parameter in a
    function the module gives an add_argument as its type, that no INT_PARSE_ALLOWED entry sanctions."""
    problems: list[str] = []
    paths = [path for path in claim_files(root, files) if path.relative_to(root).as_posix() != WHOLE_NUMBER_READER]
    if not paths:
        return [nothing_read("non-test Python module under the claim roots", "int parse")]
    use = (
        "call ejryan89-skill-core's whole_number.argument, or seconds_option.positive_seconds for a time, as the "
        f"option's type, or state why in {INT_PARSE_ALLOWANCE}"
    )
    for _, name, tree in python_trees(paths, root, problems):
        resolver = CallableResolver(tree)
        numbers = _ModuleNumbers(tree, resolver)
        typed, converted = _argument_conversions(tree, resolver)
        found = [
            (
                node.lineno,
                scope,
                f"converts {what} with {builtin}(), which {CONVERSION_FAULTS[builtin]}; call ejryan89-skill-core's "
                "whole_number.read, the one reader of a whole number from text, or state why in "
                f"{INT_PARSE_ALLOWANCE}",
            )
            for node, scope in scoped_nodes(tree.body)
            if isinstance(node, ast.Call) and id(node) not in converted and (refused := numbers.refusal(node))
            for what, builtin in [refused]
        ]
        found += [
            (
                node.lineno,
                scope,
                f"reads an option with type={typed[id(node)]}, which reads "
                f"{ARGUMENT_NUMBER_TYPES[typed[id(node)]]}; {use}",
            )
            for node, scope in scoped_nodes(tree.body)
            if isinstance(node, ast.Call) and id(node) in typed
        ]
        found += [
            (
                node.lineno,
                scope,
                f"converts {parameter} with {builtin}() in {function}, an option's argparse type, which reads "
                f"{ARGUMENT_NUMBER_TYPES[builtin]}; {use}",
            )
            for node, scope in scoped_nodes(tree.body)
            if isinstance(node, ast.Call) and id(node) in converted
            for builtin, parameter, function in [converted[id(node)]]
        ]
        problems += sanctioned_problems(name, tree, INT_PARSE_ALLOWANCE, sorted(found, key=lambda item: item[0]))
    return problems


# ejryan89-skill-core's json_writer is the one writer of JSON for a file, refusing at the write a non-finite number,
# a lone surrogate, and what json_reader would refuse on reading the text back, where the json module's own writer
# writes NaN and a lone surrogate a later strict read refuses. A use of json.dump, or json.dumps text, or a
# JSONEncoder's encode or iterencode, that a write call takes, as its argument or through a name its function binds
# to it, states why in a module-level JSON_WRITE_ALLOWED = {scope: reason}, as where a function writes a message to
# a pipe. Each is read by its name, a name its scope binds once to it, or a getattr of a constant name, as the parse
# policy reads json.loads.
JSON_DUMP = "json.dump"
JSON_DUMPS = "json.dumps"
JSON_ENCODERS = frozenset({"json.JSONEncoder", "json.encoder.JSONEncoder"})
JSON_ENCODE_METHODS = frozenset({"encode", "iterencode"})
JSON_WRITER = "skills/ejryan89-skill-core/scripts/json_writer.py"
# The methods that write to a file or a stream, and the functions that replace or append to a file.
WRITE_METHODS = frozenset({"write", "write_text", "write_bytes", "writelines"})
FILE_WRITERS = frozenset(
    {
        "replace_text",
        "replace_bytes",
        "create_bytes",
        "atomic_write_text",
        "atomic_write_bytes",
        "write_atomic",
        "append_line",
    }
)
JSON_WRITE_ALLOWANCE = "JSON_WRITE_ALLOWED"
PRINTS = frozenset({"print", "builtins.print"})


def _writes(call: ResolvedCall) -> bool:
    """Whether a call writes what it is given to a file or a stream: a write method, a file writer, or a print given a
    file= other than None, which prints to that stream."""
    if call.attribute in WRITE_METHODS:
        return True
    if call.name in PRINTS:
        return any(
            not (isinstance(stream, ast.Constant) and stream.value is None) for stream in call.keywords.get("file", [])
        )
    return call.name.rpartition(".")[2] in FILE_WRITERS


# The places a binding writes to: a name, an attribute such as self.text, or a subscript, each keyed by place_key.
JSON_PLACES = (ast.Name, ast.Attribute, ast.Subscript)
# The bucket a module-level binding, and an attribute or a subscript, go in, which every scope of the module reads.
MODULE_WIDE = "<module-wide>"


@dataclass
class _JsonNames:
    """A scope's places bound to JSON text, and to a JSONEncoder, to the fixed point, by place_key."""

    text: set[str]
    encoders: set[str]


class _JsonEncoders:
    """The JSONEncoder subclasses the modules read define, at any depth, with each base followed across modules by
    _ClassBases, a re-export and a package's `__init__.py` included, so a module that subclasses an encoder another
    module defines, or calls one, writes through a JSONEncoder as one that subclasses JSONEncoder itself does. A class
    a function or another class defines is also reached by its own name, as `<local>.<name>`, from its module."""

    def __init__(self, models: list[tuple[str, ast.Module, CallableResolver]]) -> None:
        self.classes = _ClassBases(models)
        self.defined: set[tuple[str, str]] = set()
        self.local: dict[str, set[str]] = {}
        definitions = [
            (name, scope, node, resolver)
            for name, tree, resolver in models
            for node, scope in scoped_nodes(tree.body)
            if isinstance(node, ast.ClassDef)
        ]
        while added := {
            (name, scope, node.name)
            for name, scope, node, resolver in definitions
            if (name, scope) not in self.defined
            and any(
                self.encoder(name, reference.name)
                for base in node.bases
                for reference in resolved_references(base, resolver)
            )
        }:
            for name, scope, own in added:
                self.defined.add((name, scope))
                self.local.setdefault(name, set()).add(f"<local>.{own}")

    def encoder(self, module: str, dotted: str) -> bool:
        """Whether a dotted name `module` reads may be a JSONEncoder class: JSONEncoder itself, or a subclass of it a
        module read defines, reached through imports and re-exports."""
        return any(
            (reached.module, reached.name) in self.defined
            if reached.defined
            else reached.name in JSON_ENCODERS or reached.name in self.local.get(reached.module, set())
            for reached in self.classes.reached(module, dotted)
        )


class _JsonModel:
    """What a module binds to JSON text or a JSONEncoder, scope by scope, with a module-level binding, and an attribute
    or a subscript, read in every scope; a JSONEncoder class is any _JsonEncoders finds, this module's or another's."""

    def __init__(
        self,
        tree: ast.Module,
        nodes: list[tuple[ast.AST, str]],
        resolver: CallableResolver,
        encoders: _JsonEncoders,
        module: str,
    ) -> None:
        self.resolver = resolver
        self.scopes = {id(node): scope for node, scope in nodes}
        self.class_names = {scope for node, scope in nodes if isinstance(node, ast.ClassDef)}
        self.encoders = encoders
        self.module = module
        module_level = {id(node) for node in _module_level_nodes(tree)}
        self.augmented: set[tuple[str, str]] = set()
        bindings = []
        for node, scope in nodes:
            for target, value in _bound_values(node):
                if isinstance(target, ast.Name) and isinstance(node, ast.AugAssign):
                    # An augmented assignment adds to a name's value, which bound_values cannot follow.
                    self.augmented.add((scope, target.id))
                key = place_key(target, scope, self.class_names)
                wide = id(node) in module_level or not isinstance(target, ast.Name) or scope in self.class_names
                bindings.append((MODULE_WIDE if wide else scope, key, value, scope))
        self.bound: dict[str, _JsonNames] = {}
        while True:
            added_any = False
            for bucket, key, value, scope in bindings:
                names = self.names(scope)
                own = self.bound.setdefault(bucket, _JsonNames(set(), set()))
                if key not in names.text and self.text(value, scope):
                    own.text.add(key)
                    added_any = True
                if key not in names.encoders and self.encoder(value, scope):
                    own.encoders.add(key)
                    added_any = True
            if not added_any:
                return

    def names(self, scope: str) -> _JsonNames:
        """A scope's places with the module's own, which every scope reads."""
        own = self.bound.get(scope, _JsonNames(set(), set()))
        wide = self.bound.get(MODULE_WIDE, _JsonNames(set(), set()))
        return _JsonNames(own.text | wide.text, own.encoders | wide.encoders)

    def held(self, node: ast.AST, scope: str, kind: str) -> bool:
        """Whether a place an expression reads is bound to JSON text ("text") or to a JSONEncoder ("encoders"). A
        name is read so only where an augmented assignment adds to it; any other is followed through bound_values,
        which keeps only the bindings that may reach it."""
        if not isinstance(node, JSON_PLACES) or not isinstance(node.ctx, ast.Load):
            return False
        if isinstance(node, ast.Name) and (scope, node.id) not in self.augmented:
            return False
        names = self.names(scope)
        return place_key(node, scope, self.class_names) in (names.text if kind == "text" else names.encoders)

    def encoder(self, node: ast.AST, scope: str) -> bool:
        """Whether an expression may be a JSONEncoder: a call of one, or of a subclass the module defines, or a place
        its scope binds to one."""
        if isinstance(node, ast.Call):
            return any(self.encoders.encoder(self.module, read.name) for read in resolved_calls(node, self.resolver))
        if isinstance(node, ast.expr):
            return any(
                self.held(value, scope, "encoders")
                or (isinstance(value, ast.Call) and self.encoder(value, scope) and value is not node)
                for value in bound_values(node, self.resolver)
            )
        return False

    def call(self, node: ast.AST, scope: str) -> bool:
        """Whether a node is a call that may return JSON text: json.dumps, or a JSONEncoder's encode or iterencode,
        bound or called on the class with the encoder first."""
        if not isinstance(node, ast.Call):
            return False
        for read in resolved_calls(node, self.resolver):
            if read.name == JSON_DUMPS:
                return True
            if (
                read.attribute in JSON_ENCODE_METHODS
                and read.receiver is not None
                and (
                    self.encoder(read.receiver, scope)
                    or any(
                        self.encoders.encoder(self.module, reference.name)
                        for reference in resolved_references(read.receiver, self.resolver)
                    )
                )
            ):
                return True
        return False

    def text(self, node: ast.AST, scope: str) -> bool:
        """Whether an expression may hold JSON text: a call that returns it, or a place its scope binds to an
        expression that holds it, followed through each binding that may reach it. Each binding is read once per
        question, whatever path reaches it, since a path walk revisits a binding once per path, and a loop that
        rebinds a name in many branches has exponentially many."""
        pending: list[tuple[ast.AST, str]] = [(node, scope)]
        reached: set[tuple[int, str]] = set()
        while pending:
            current, where = pending.pop()
            for inner in ast.walk(current):
                if self.call(inner, where) or self.held(inner, where, "text"):
                    return True
                if isinstance(inner, ast.Name) and isinstance(inner.ctx, ast.Load):
                    for value in bound_values(inner, self.resolver):
                        key = (id(value), self.scopes.get(id(value), where))
                        if value is not inner and key not in reached:
                            reached.add(key)
                            pending.append((value, key[1]))
        return False


def _module_level_nodes(tree: ast.Module) -> Iterator[ast.AST]:
    """Each node the module's top level runs, never one inside a function, a class, or a lambda."""

    def walk(node: ast.AST) -> Iterator[ast.AST]:
        yield node
        for child in ast.iter_child_nodes(node):
            if not isinstance(child, (*DEFINITIONS, ast.Lambda)):
                yield from walk(child)

    for statement in tree.body:
        if not isinstance(statement, DEFINITIONS):
            yield from walk(statement)


def _target_values(target: ast.expr, value: ast.expr) -> Iterator[tuple[ast.expr, ast.expr]]:
    """Each place a binding target binds, with the expression it may take its value from: the matching item of a
    literal tuple or list of the same length that unpacks nothing, else the whole value, for a tuple, list, or starred
    target."""
    if isinstance(target, JSON_PLACES):
        yield target, value
    elif isinstance(target, ast.Starred):
        yield from _target_values(target.value, value)
    elif isinstance(target, ast.Tuple | ast.List):
        items = value.elts if isinstance(value, ast.Tuple | ast.List) else []
        paired = len(items) == len(target.elts) and not any(
            isinstance(item, ast.Starred) for item in [*items, *target.elts]
        )
        for index, element in enumerate(target.elts):
            yield from _target_values(element, items[index] if paired else value)


def _bound_values(node: ast.AST) -> Iterator[tuple[ast.expr, ast.expr]]:
    """Each place a node binds, with the expression its value comes from: an assignment, an annotated or augmented
    one, an assignment expression, a for loop or a comprehension's target from what it loops over, and a with item's
    target from its context expression."""
    if isinstance(node, ast.Assign):
        for target in node.targets:
            yield from _target_values(target, node.value)
    elif isinstance(node, ast.AnnAssign | ast.AugAssign | ast.NamedExpr) and node.value is not None:
        yield from _target_values(node.target, node.value)
    elif isinstance(node, ast.For | ast.AsyncFor | ast.comprehension):
        yield from _target_values(node.target, node.iter)
    elif isinstance(node, ast.With | ast.AsyncWith):
        for item in node.items:
            if item.optional_vars is not None:
                yield from _target_values(item.optional_vars, item.context_expr)


def json_write_problems(root: Path, files: list[Path]) -> list[str]:
    """Each use of json.dump, and each write call that takes JSON text, outside json_writer that no JSON_WRITE_ALLOWED
    entry sanctions."""
    problems: list[str] = []
    paths = [path for path in claim_files(root, files) if path.relative_to(root).as_posix() != JSON_WRITER]
    if not paths:
        # No module read is no evidence that none writes JSON outside the writer.
        return [nothing_read("module the claims read", f"{JSON_DUMPS} write")]
    remedy = (
        "; call ejryan89-skill-core's json_writer, the one writer of JSON, which refuses NaN and a lone surrogate at "
        f"the write, or state why in {JSON_WRITE_ALLOWANCE}"
    )
    models = [(name, tree, CallableResolver(tree)) for _, name, tree in python_trees(paths, root, problems)]
    encoders = _JsonEncoders(models)
    for name, tree, resolver in models:
        nodes = list(scoped_nodes(tree.body))
        model = _JsonModel(tree, nodes, resolver, encoders, name)
        found: list[tuple[int, str, str]] = []
        for node, scope in nodes:
            if not isinstance(node, ast.expr):
                continue
            loads = isinstance(node, ast.Call) or (
                isinstance(node, ast.Name | ast.Attribute) and isinstance(node.ctx, ast.Load)
            )
            if loads and any(reference.name == JSON_DUMP for reference in resolved_references(node, resolver)):
                found.append((node.lineno, scope, f"writes JSON with {JSON_DUMP}{remedy}"))
            elif isinstance(node, ast.Call) and any(
                _writes(read)
                and any(
                    model.text(argument, scope)
                    for argument in [*read.args, *(value for values in read.keywords.values() for value in values)]
                )
                for read in resolved_calls(node, resolver)
            ):
                found.append((node.lineno, scope, f"writes JSON text to a file or a stream{remedy}"))
        problems += sanctioned_problems(name, tree, JSON_WRITE_ALLOWANCE, found)
    return problems


# Python 3.15 made UTF-8 the default text encoding where earlier releases read the locale's, so text I/O that names no
# encoding reads and writes one way on the supported floor and another on the latest release. Every call that opens,
# reads, or writes text in the repository's Python, suites included, passes encoding=, as "locale" where the locale's
# is meant; any other exception states why in a module-level ENCODING_ALLOWED = {scope: reason}.
ENCODING_ALLOWANCE = "ENCODING_ALLOWED"


# The opens and process starts come from call_tables: TEXT_OPENERS, PATH_METHODS, TEXT_METHODS, and OTHER_OPENS, and
# each PROCESS_STARTS entry that decodes its output as text, always or when one of TEXT_PROCESS_OPTIONS asks: subprocess
# opens its pipes in text when given text=, universal_newlines=, or errors=, in the locale's encoding unless given one.
TEXT_PROCESS_OPTIONS = ("text", "universal_newlines", "errors")


def _openers(call: ast.Call, aliases: dict[str, str]) -> tuple[TextOpener, ...]:
    """Each reading of where a call takes its mode and encoding when it may open text, or none for any other call: a
    module's opener, the method of the path class it names unbound, as in `Path.read_text(path)`, which takes the path
    first, so each of its other arguments sits one slot later, or, on any other receiver, the method of every path
    class that defines it."""
    qualified = qualified_name(call.func, aliases)
    if qualified in TEXT_OPENERS:
        return (TEXT_OPENERS[qualified],)
    if not isinstance(call.func, ast.Attribute) or qualified in OTHER_OPENS:
        return ()
    methods = PATH_METHODS.get(qualified_name(call.func.value, aliases))
    if methods is None:
        return TEXT_METHODS.get(call.func.attr, ())
    opener = methods.get(call.func.attr)
    if opener is None:
        return ()
    return (
        replace(
            opener,
            mode=None if opener.mode is None else opener.mode + 1,
            encoding=None if opener.encoding is None else opener.encoding + 1,
        ),
    )


def _opens_text(call: ast.Call, opener: TextOpener, method: bool) -> bool:
    """Whether a call opens text by its mode: a mode it cannot read counts as text for a module's opener, and as some
    other object's open, such as an archive member's, for a method."""
    if opener.mode is None and not opener.default_mode:
        return True
    given = call_argument(call, opener.mode, "mode")
    if given is None:
        return "b" not in opener.default_mode
    if isinstance(given, ast.Constant) and isinstance(given.value, str):
        return "b" not in given.value
    return not method


def _names_encoding(call: ast.Call, position: int | None, keywords: Sequence[str] = ("encoding",)) -> bool:
    """Whether a call passes an encoding, at its position or by one of its keywords, or an unpacking that may hold one:
    any value but a constant that is no string, as None, or a buffering size given where another class takes the
    encoding."""
    given = call_argument(call, position, *keywords)
    if isinstance(given, ast.UnaryOp) and isinstance(given.operand, ast.Constant):
        given = given.operand
    return given is not None and not (isinstance(given, ast.Constant) and not isinstance(given.value, str))


def _starts_text_process(call: ast.Call, aliases: dict[str, str]) -> bool:
    """Whether a call starts a process whose output it decodes as text: always, as os.popen and subprocess.getoutput
    do, or because its text=, universal_newlines=, or errors= asks."""
    start = PROCESS_STARTS.get(qualified_name(call.func, aliases))
    if start is None or start.text == "never":
        return False
    return start.text == "always" or any(
        not (isinstance(keyword.value, ast.Constant) and not keyword.value.value)
        for keyword in call.keywords
        if keyword.arg in TEXT_PROCESS_OPTIONS
    )


def _encoding_refusal(call: ast.Call, aliases: dict[str, str]) -> str | None:
    """What a text open, read, write, or process start that names no encoding is refused for, or None. A method whose
    receiver may be a path of more than one class is refused only when no class's reading of it names an encoding."""
    if _starts_text_process(call, aliases):
        if _names_encoding(call, None):
            return None
        return f"decodes {qualified_name(call.func, aliases)}'s output as text"
    qualified = qualified_name(call.func, aliases)
    method = qualified not in TEXT_OPENERS
    openers = _openers(call, aliases)
    if not openers or not all(
        _opens_text(call, opener, method) and not _names_encoding(call, opener.encoding, opener.encoding_keywords)
        for opener in openers
    ):
        return None
    what = call.func.attr if method and isinstance(call.func, ast.Attribute) else qualified
    return f"opens text with {what}()"


def encoding_problems(root: Path, files: list[Path]) -> list[str]:
    """Each call in the repository's Python, suites included, that opens, reads, or writes text or decodes a process's
    output without an encoding, that no ENCODING_ALLOWED entry sanctions."""
    problems: list[str] = []
    paths = [path for path in files if path.suffix == ".py" and under(path.relative_to(root).as_posix(), FORMAT_ROOTS)]
    if not paths:
        # No module read is no evidence that every text open names its encoding.
        return [nothing_read("Python file under the format roots", "encoding")]
    remedy = (
        " without an encoding, which reads the locale's before Python 3.15 and UTF-8 from it; pass encoding=, "
        f'"locale" where the locale\'s is meant, or state why in {ENCODING_ALLOWANCE}'
    )
    for _, name, tree in python_trees(
        sorted(paths, key=lambda path: path_order(path.relative_to(root))), root, problems
    ):
        aliases = import_aliases(tree)
        found = [
            (node.lineno, scope, f"{refusal}{remedy}")
            for node, scope in scoped_nodes(tree.body)
            if isinstance(node, ast.Call) and (refusal := _encoding_refusal(node, aliases))
        ]
        problems += sanctioned_problems(name, tree, ENCODING_ALLOWANCE, found)
    return problems


# ctypes passes an undeclared foreign function's arguments and its result as C ints, which cuts a pointer-sized handle
# short, so every function a module calls through a library it loads has its argtypes and restype assigned in that
# module. A function every call gives no arguments needs no argtypes; one the module hands out other than by calling it,
# as ctypes_bindings's records hold each, needs both, since a caller anywhere may give it arguments. Any other exception
# states why in a module-level CTYPES_ALLOWED = {scope: reason}.
LIBRARY_LOADERS = frozenset(
    {
        "ctypes.WinDLL",
        "ctypes.CDLL",
        "ctypes.OleDLL",
        "ctypes.PyDLL",
        "ctypes.windll.LoadLibrary",
        "ctypes.cdll.LoadLibrary",
        "ctypes.oledll.LoadLibrary",
        "ctypes.pydll.LoadLibrary",
    }
)
LIBRARY_NAMESPACES = frozenset({"ctypes.windll", "ctypes.cdll", "ctypes.oledll", "ctypes.pydll"})
# The libraries ctypes loads itself, which a module reaches by name.
LIBRARY_OBJECTS = frozenset({"ctypes.pythonapi"})
# What a library or a foreign function holds that is no foreign function.
FOREIGN_MEMBERS = frozenset({"LoadLibrary", "argtypes", "restype", "errcheck", "_handle", "_name"})
FOREIGN_DECLARATIONS = ("argtypes", "restype")
CTYPES_ALLOWANCE = "CTYPES_ALLOWED"


# A foreign function is keyed by its library and its name, so a declaration on one library's function is none for
# another's of the same name. A library is keyed by where it is loaded: the call that loads it, by its position, so
# `lib` bound to one library in one function and to another in the next are two, or the name a library ctypes keeps
# for every caller is reached by, as ctypes.windll.kernel32.
ForeignFunction = tuple[str, str]
# The places an assignment binds a library or a function to beyond a name the resolver follows: an attribute such as
# self.kernel32, or a subscript such as libraries["k"], each keyed by place_key, and a name a class body binds.
HELD_PLACES = (ast.Attribute, ast.Subscript)


class _ForeignLibraries:
    """What a module binds to a library ctypes loads, through the shared resolution of names, getattr, and
    functools.partial (bound_values, resolved_references, resolved_calls): each binding of a name that may reach its
    read, an attribute, a subscript, or a class-level name an assignment binds to one, and the module's functions that
    return one. Every library an expression may be counts."""

    def __init__(self, tree: ast.Module, resolver: CallableResolver) -> None:
        self.resolver = resolver
        nodes = list(scoped_nodes(tree.body))
        self.scopes = {id(node): scope for node, scope in nodes}
        self.class_names = {scope for node, scope in nodes if isinstance(node, ast.ClassDef)}
        self.bases = {scope: node.bases for node, scope in nodes if isinstance(node, ast.ClassDef)}
        self.places: dict[str, list[str]] = {}
        self.loaders: dict[str, list[str]] = {}
        self.functions: dict[str, list[ForeignFunction]] = {}
        held = [
            (place_key(target, scope, self.class_names), node.value)
            for node, scope in nodes
            if isinstance(node, ast.Assign | ast.AnnAssign) and node.value is not None
            for target in _assignment_targets(node)
            if isinstance(target, HELD_PLACES) or (isinstance(target, ast.Name) and scope in self.class_names)
        ]
        returns = [
            (f"<local>.{function.name}", node.value)
            for function in _top_level(tree.body)
            if isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef)
            for node in ast.walk(function)
            if isinstance(node, ast.Return) and node.value is not None
        ]
        # A place bound to a loader's result is a library, and so is a place bound to that place, to the fixed point.
        while True:
            added = False
            for table, pairs in ((self.places, held), (self.loaders, returns)):
                for key, value in pairs:
                    for library in self.libraries(value):
                        if library not in table.setdefault(key, []):
                            table[key].append(library)
                            added = True
            if not added:
                break
        for key, value in held:
            self.functions.setdefault(key, []).extend(self.foreign(value))

    def scope(self, node: ast.AST) -> str:
        return self.scopes.get(id(node), MODULE_SCOPE)

    def libraries(self, node: ast.expr) -> list[str]:
        """The key of each library ctypes loads that an expression may be."""
        found: list[str] = []
        for value in bound_values(node, self.resolver):
            found.extend(
                reference.name
                for reference in resolved_references(value, self.resolver)
                if reference.name in LIBRARY_OBJECTS
                or (
                    reference.attribute
                    and reference.attribute not in FOREIGN_MEMBERS
                    and reference.receiver is not None
                    and any(
                        owner.name in LIBRARY_NAMESPACES
                        for owner in resolved_references(reference.receiver, self.resolver)
                    )
                )
            )
            if isinstance(value, ast.Call):
                for read in resolved_calls(value, self.resolver):
                    if read.name in LIBRARY_LOADERS:
                        found.append(f"{read.name}@{value.lineno}:{value.col_offset}")
                    found += self.loaders.get(read.name, [])
            elif isinstance(value, HELD_PLACES):
                found += self.places.get(place_key(value, self.scope(value), self.class_names), [])
        return list(dict.fromkeys(found))

    def foreign(self, node: ast.expr) -> list[ForeignFunction]:
        """The library and the name of each foreign function an expression may be: an attribute of a library, a getattr
        of a constant name on one, or a place bound to either."""
        found: list[ForeignFunction] = []
        for value in bound_values(node, self.resolver):
            for reference in resolved_references(value, self.resolver):
                if (
                    reference.attribute
                    and reference.attribute not in FOREIGN_MEMBERS
                    and reference.receiver is not None
                ):
                    found += [(library, reference.attribute) for library in self.libraries(reference.receiver)]
            if isinstance(value, HELD_PLACES):
                found += self.functions.get(place_key(value, self.scope(value), self.class_names), [])
        return list(dict.fromkeys(found))

    def called(self, call: ast.Call) -> dict[ForeignFunction, bool]:
        """Each foreign function a call may run, through its function or a functools.partial, a getattr, or an
        operator.attrgetter of one (resolved_calls), with whether any way of making it gives arguments."""
        found = dict.fromkeys(self.foreign(call.func), bool(call.args or call.keywords))
        for read in resolved_calls(call, self.resolver):
            if read.attribute and read.attribute not in FOREIGN_MEMBERS and read.receiver is not None:
                given = bool(read.args or read.keywords or read.unread)
                for library in self.libraries(read.receiver):
                    found[library, read.attribute] = found.get((library, read.attribute), False) or given
        return found

    def declarations(self, node: ast.AST) -> Iterator[tuple[ForeignFunction, str]]:
        """Each foreign function and declaration, argtypes or restype, a node assigns: by every target of an
        assignment, chained or unpacked, by an annotated assignment, or by a setattr of a constant name."""
        if isinstance(node, ast.Assign | ast.AnnAssign) and node.value is not None:
            for target in _assignment_targets(node):
                if isinstance(target, ast.Attribute) and target.attr in FOREIGN_DECLARATIONS:
                    for function in self.foreign(target.value):
                        yield function, target.attr
        if isinstance(node, ast.Call):
            for read in resolved_calls(node, self.resolver):
                declared = read.args[1] if read.name == "setattr" and len(read.args) == 3 else None
                if isinstance(declared, ast.Constant) and declared.value in FOREIGN_DECLARATIONS:
                    for function in self.foreign(read.args[0]):
                        yield function, str(declared.value)


def _assignment_targets(node: ast.Assign | ast.AnnAssign) -> Iterator[ast.expr]:
    """Each place an assignment stores to: every target of a chained assignment, and each item of an unpacked one."""
    pending: list[ast.expr] = list(node.targets) if isinstance(node, ast.Assign) else [node.target]
    while pending:
        target = pending.pop(0)
        if isinstance(target, ast.Tuple | ast.List):
            pending += target.elts
        elif isinstance(target, ast.Starred):
            pending.append(target.value)
        else:
            yield target


def _read_where_bound(node: ast.Attribute, scope: str, libraries: _ForeignLibraries) -> bool:
    """Whether an attribute read names the library its own class binds: a plain `self`, `cls`, or class name as the
    receiver, and that class's binding of the attribute. A read off ctypes's own namespaces, as
    `ctypes.windll.kernel32`, loads the library by its name, which the policy keys itself, so it is no class's read."""
    receiver = node.value
    if any(reference.name in LIBRARY_NAMESPACES for reference in resolved_references(receiver, libraries.resolver)):
        return True
    plain = isinstance(receiver, ast.Name) and (receiver.id in ("self", "cls") or receiver.id in libraries.class_names)
    return plain and place_key(node, scope, libraries.class_names) in libraries.places


class _Reached(NamedTuple):
    """What a dotted name a module reads may be: a class a module read defines, by its qualified name there
    (`defined`), or the name as that module reads it, one a policy may know, as json.JSONEncoder."""

    module: str
    name: str
    defined: bool


class _ClassBases:
    """The classes and top-level bindings of the modules a policy reads, so a base class's dotted name, as a module's
    resolver gives it, is followed through the modules' imports into the module that defines it. A module is reached by
    the last part of the name its import gives, among the modules read, a package's `__init__.py` by its directory's
    name; every module of that name counts. A name a module only binds at its top level, as a re-export does, is
    followed to what it binds. Every policy that follows a class's bases across modules by name reads them here."""

    def __init__(self, models: list[tuple[str, ast.Module, CallableResolver]]) -> None:
        self.classes: dict[str, set[str]] = {}
        self.bindings: dict[str, dict[str, str]] = {}
        self.modules: dict[str, list[str]] = {}
        for name, tree, resolver in models:
            path = PurePosixPath(name)
            self.modules.setdefault(path.parent.name if path.stem == "__init__" else path.stem, []).append(name)
            self.classes[name] = {scope for node, scope in scoped_nodes(tree.body) if isinstance(node, ast.ClassDef)}
            self.bindings[name] = dict(_module_bindings(tree, resolver))

    def reached(self, module: str, dotted: str, seen: set[tuple[str, str]] | None = None) -> list[_Reached]:
        """Each thing a dotted name `module` reads may be: the name itself, and each class of this module, named after
        `<local>`, or of a module read, named after the part that names that module, a nested class's qualified name
        included, or what a name that module binds without defining it, as a re-export, is, followed until a module
        defines it. `seen` holds each name the question has read, once: what a name may be depends only on the name
        and its module, and the answer is a union, so a name read again, by another route or a cycle of re-exports,
        is nothing more."""
        seen = set() if seen is None else seen
        key = (module, dotted)
        if key in seen:
            return []
        seen.add(key)
        found = [_Reached(module, dotted, defined=False)]
        parts = dotted.split(".")
        for index in range(1, len(parts)):
            prefix, name = parts[:index], parts[index:]
            for owner in [module] if prefix == ["<local>"] else self.modules.get(prefix[-1], []):
                bound = self.bindings[owner].get(name[0])
                if ".".join(name) in self.classes[owner]:
                    found.append(_Reached(owner, ".".join(name), defined=True))
                elif bound is not None:
                    found += self.reached(owner, ".".join([bound, *name[1:]]), seen)
        return found


class _InheritedLibraries:
    """The attributes each class binds to a ctypes library, in its own module and through every base it has, followed
    across modules by _ClassBases, so a class that reads a library its base binds in another module is found."""

    def __init__(self, models: list[tuple[str, ast.Module, _ForeignLibraries]]) -> None:
        self.classes = _ClassBases([(name, tree, libraries.resolver) for name, tree, libraries in models])
        self.libraries = {name: libraries for name, _, libraries in models}

    def bound(self, module: str, class_name: str, seen: set[tuple[str, str]] | None = None) -> set[str]:
        """The attributes a class of `module`, and each of its bases, binds to a library. `seen` holds each class the
        question has read, once: what a class binds depends only on the class, and the answer is a union, so a class
        read again, a base two of its bases share or one a cycle of bases reaches, adds none."""
        seen = set() if seen is None else seen
        key = (module, class_name)
        if key in seen:
            return set()
        seen.add(key)
        libraries = self.libraries[module]
        found = {
            attribute
            for place in libraries.places
            for owner, _, attribute in [place.rpartition(".")]
            if owner == class_name
        }
        for base in libraries.bases[class_name]:
            for reached in self.classes.reached(module, libraries.resolver.name(base)):
                if reached.defined:
                    found |= self.bound(reached.module, reached.name, seen)
        return found

    def held(self, module: str) -> set[str]:
        """The attributes the module's classes bind to a library or inherit as one from a base, this module's or
        another's."""
        return {
            attribute
            for class_name in self.libraries[module].class_names
            for attribute in self.bound(module, class_name)
        }


def _held_foreign(
    node: ast.AST, parents: dict[int, ast.AST], resolver: CallableResolver, aliases: dict[str, str]
) -> TypeGuard[ast.Attribute | ast.Call]:
    """Whether a node may hand out a foreign function rather than call it or reach its declaration: an attribute
    read, or a call, that is no call's function, no receiver of a FOREIGN_MEMBERS attribute, and not the first
    argument of a NAME_LOOKUPS call, the builtin getattr, setattr, delattr, or hasattr read through the module's
    imports, naming a FOREIGN_MEMBERS member by a string literal; a declaration set or read so hands nothing out."""
    if isinstance(node, ast.Attribute):
        if not isinstance(node.ctx, ast.Load) or node.attr in FOREIGN_MEMBERS:
            return False
    elif not isinstance(node, ast.Call):
        return False
    parent = parents.get(id(node))
    if isinstance(parent, ast.Attribute) and parent.attr in FOREIGN_MEMBERS:
        return False
    if isinstance(parent, ast.Call):
        if parent.func is node:
            return False
        if (
            parent.args[:1] == [node]
            and _literal_lookup(parent) in FOREIGN_MEMBERS
            and _reference(parent.func, resolver, aliases) in NAME_LOOKUPS
        ):
            return False
    return True


def _referenced_undeclared(
    tree: ast.Module,
    libraries: _ForeignLibraries,
    declared: dict[ForeignFunction, set[str]],
    reported: set[ForeignFunction],
) -> list[tuple[int, str, str]]:
    """Each foreign function a module binds, passes, returns, or stores, which a caller anywhere may call with
    arguments, with no argtypes or no restype assigned; one a refused call names is reported at that call alone."""
    parents = _parents(tree)
    aliases = import_aliases(tree)
    found: list[tuple[int, str, str]] = []
    for node, scope in scoped_nodes(tree.body):
        if not _held_foreign(node, parents, libraries.resolver, aliases):
            continue
        for function in libraries.foreign(node):
            missing = [name for name in FOREIGN_DECLARATIONS if name not in declared.get(function, set())]
            if missing and function not in reported:
                found.append(
                    (
                        getattr(node, "lineno", 0),
                        scope,
                        f"hands out {function[1]} through ctypes, which any caller may call with arguments, with no "
                        f"{' or '.join(missing)} assigned in the module; assign both, or state why in "
                        f"{CTYPES_ALLOWANCE}",
                    )
                )
    return found


def ctypes_declaration_problems(root: Path, files: list[Path]) -> list[str]:
    """Each call of a ctypes foreign function whose module does not assign that library's function both argtypes and
    restype, argtypes excepted for a function every call gives no arguments, and each foreign function the module hands
    out other than by calling it without both, that no CTYPES_ALLOWED entry sanctions."""
    claimed = claim_files(root, files)
    if not claimed:
        return [nothing_read("non-test Python module under the claim roots", "ctypes declaration")]
    problems: list[str] = []
    models = [
        (name, tree, _ForeignLibraries(tree, CallableResolver(tree)))
        for _, name, tree in python_trees(claimed, root, problems)
    ]
    inherited = _InheritedLibraries(models)
    for name, tree, libraries in models:
        declared: dict[ForeignFunction, set[str]] = {}
        calls: list[tuple[ast.Call, str, ForeignFunction]] = []
        given: set[ForeignFunction] = set()
        for node, scope in scoped_nodes(tree.body):
            for declared_function, declaration in libraries.declarations(node):
                declared.setdefault(declared_function, set()).add(declaration)
            if isinstance(node, ast.Call):
                for function, arguments in libraries.called(node).items():
                    calls.append((node, scope, function))
                    if arguments:
                        given.add(function)
        # A library also hands out a foreign function by item lookup, which reads its name as a value; it is refused,
        # so every foreign function a module calls is an attribute this reader keys and checks.
        found: list[tuple[int, str, str]] = [
            (
                node.lineno,
                scope,
                f"reaches a foreign function of a ctypes library by subscript; name it as an attribute of the library, "
                f"or state why in {CTYPES_ALLOWANCE}",
            )
            for node, scope in scoped_nodes(tree.body)
            if isinstance(node, ast.Subscript) and libraries.libraries(node.value)
        ]
        # A library a class binds to `self.x`, or in its body, is read only through that class. A read of the
        # attribute is accepted only when its receiver is a plain `self`, `cls`, or a class's name and that class
        # binds it; any other read, through a subclass, `super()`, `type(self)`, `self.__class__`, or any other
        # receiver, is refused rather than followed through the class's bases. A base another module defines counts:
        # an attribute it binds to a library is held here too, so a subclass's read of it is refused.
        held = inherited.held(name)
        found += [
            (
                node.lineno,
                scope,
                f"reads the ctypes library {ast.unparse(node)} other than through the class that binds it; read it "
                f"as self, cls, or that class's name in the class that binds it, or state why in {CTYPES_ALLOWANCE}",
            )
            for node, scope in scoped_nodes(tree.body)
            if isinstance(node, ast.Attribute)
            and isinstance(node.ctx, ast.Load)
            and node.attr in held
            and not _read_where_bound(node, scope, libraries)
        ]
        reported: set[ForeignFunction] = set()
        for call, scope, function in calls:
            missing = [
                declaration
                for declaration in FOREIGN_DECLARATIONS
                if declaration not in declared.get(function, set()) and (declaration == "restype" or function in given)
            ]
            if missing:
                reported.add(function)
                found.append(
                    (
                        call.lineno,
                        scope,
                        f"calls {function[1]} through ctypes with no {' or '.join(missing)} assigned in the module, "
                        f"so ctypes passes it C ints; assign both, or state why in {CTYPES_ALLOWANCE}",
                    )
                )
        found += _referenced_undeclared(tree, libraries, declared, reported)
        problems += sanctioned_problems(name, tree, CTYPES_ALLOWANCE, found)
    return problems


# A process runner returns a result whose exit status its caller must judge, so a call of one is never a bare
# expression statement, which would read a failure as success. The runners are ejryan89-skill-core's run_bounded, the
# deployer's run_tool, validation's program_output, and GitClient.run; GitClient.output and every GitHubClient
# method raise on a failure, so they are not among them. A diff reader returns the files it read and the paths it
# refused, which the pull request's author chose, so a caller that drops the second reads a refused change as none. A
# result deliberately dropped states why in a module-level RESULT_DISCARD_ALLOWED = {scope: reason}. A stated limit: the
# drops read are a bare call, a tuple of two names whose second opens with `_`, and index 0 of the call. A list target,
# a starred name, a chained assignment, a result held whole under one name, and refused paths bound to a name nothing
# reads are not.
RESULT_RUNNERS = (
    "bounded_process.run_bounded",
    "platform_support.run_tool",
    "job_pool.program_output",
)
DIFF_READERS = ("unified_diff.read_files", "conditions.read_files")
RESULT_CLIENT = "git_client.GitClient"
RESULT_CLIENT_METHOD = "run"
RESULT_DISCARD_ALLOWANCE = "RESULT_DISCARD_ALLOWED"


def _client_bases(node: ast.ClassDef, resolver: CallableResolver) -> list[str]:
    """The qualified name of each base a class names, through the module's imports."""
    return [name for base in node.bases if (name := resolver.name(base))]


def git_client_classes(trees: list[tuple[str, ast.Module]], client: str = RESULT_CLIENT) -> set[str]:
    """GitClient, or another client class by its qualified name, and each class that subclasses it, at any depth, by
    the qualified name a caller reaches it by, and each name a module's top level binds to one, as a re-export does,
    followed through every module that binds it again; a class a module defines inside a function or another class is
    read by _GitClients alone. The commands policy reads GitHubClient's subclasses through it too."""
    classes = {client}
    bases: list[tuple[str, list[str]]] = []
    bindings: list[tuple[str, str]] = []
    for name, tree in trees:
        resolver = CallableResolver(tree)
        key = _module_key(name)
        # A base the module defines itself is reached by its module's name, as a caller elsewhere reaches it.
        bases += [
            (
                f"{key}.{node.name}",
                [
                    f"{key}.{base.removeprefix('<local>.')}" if base.startswith("<local>.") else base
                    for base in _client_bases(node, resolver)
                ],
            )
            for node in _top_level(tree.body)
            if isinstance(node, ast.ClassDef)
        ]
        bindings += [(f"{_module_key(name)}.{bound}", target) for bound, target in _module_bindings(tree, resolver)]
    while found := {
        bound
        for bound, targets in [*bases, *((bound, [target]) for bound, target in bindings)]
        if bound not in classes and any(reaches(target, known) for target in targets for known in classes)
    }:
        classes |= found
    return classes


class _GitClients:
    """What a module binds to a GitClient or a subclass of it, through its imports: each name assigned a call of one or
    annotated as one, a parameter's included, each attribute name a class or an instance assigns or annotates so, and
    `self` or `cls` in the methods of a subclass the module defines."""

    def __init__(self, tree: ast.Module, resolver: CallableResolver, classes: set[str] | None = None) -> None:
        self.resolver = resolver
        self.classes = {RESULT_CLIENT} if classes is None else classes
        self._read_subclasses(tree)
        self.names: set[str] = set()
        self.attributes: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if self.constructed(node.value):
                        self._bind(target)
            elif isinstance(node, ast.AnnAssign) and (self.annotated(node.annotation) or self.constructed(node.value)):
                self._bind(node.target)
            elif isinstance(node, ast.arg) and node.annotation is not None and self.annotated(node.annotation):
                self.names.add(node.arg)
        # A name a class body binds, such as a dataclass field, is an attribute of its instances.
        self.attributes |= {
            target.id
            for node in ast.walk(tree)
            if isinstance(node, ast.ClassDef)
            for statement in node.body
            if isinstance(statement, ast.AnnAssign)
            and (self.annotated(statement.annotation) or self.constructed(statement.value))
            and isinstance(target := statement.target, ast.Name)
        }

    def _read_subclasses(self, tree: ast.Module) -> None:
        """Add each class of the module that subclasses a client class, by the name the resolver gives it, and record
        the first parameter of each of its methods but a static one, which is an instance of it or the class."""
        definitions = [node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)]
        self.instances: set[tuple[int, str]] = set()
        subclasses: list[ast.ClassDef] = []
        while found := [
            node
            for node in definitions
            if node not in subclasses and any(self._is_class(base) for base in _client_bases(node, self.resolver))
        ]:
            subclasses += found
            self.classes |= {f"<local>.{node.name}" for node in found}
        for node in subclasses:
            for function in node.body:
                if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
                    continue
                given = function.args.posonlyargs + function.args.args
                static = any(self.resolver.name(decorator) == "staticmethod" for decorator in function.decorator_list)
                owner = self.resolver.scopes[id(given[0])].owner(given[0].arg) if given and not static else None
                if owner is not None:
                    self.instances.add((id(owner), given[0].arg))

    def _is_class(self, name: str) -> bool:
        """Whether a qualified name is a client class: GitClient through its package, or a subclass of it."""
        return any(resolves_to(name, known) or reaches(name, known) for known in self.classes)

    def _bind(self, target: ast.expr) -> None:
        if isinstance(target, ast.Name):
            self.names.add(target.id)
        elif isinstance(target, ast.Attribute):
            self.attributes.add(target.attr)

    def constructed(self, node: ast.expr | None) -> bool:
        """Whether an expression is a call of GitClient or a subclass of it."""
        return isinstance(node, ast.Call) and self._is_class(self.resolver.name(node.func))

    def annotated(self, annotation: ast.expr) -> bool:
        """Whether an annotation names GitClient or a subclass of it, alone or in a union or a subscript, by name or in
        quotes."""
        return any(self._is_class(name) for name in _annotation_names(annotation, self.resolver))

    def holds(self, node: ast.expr) -> bool:
        """Whether an expression is a client: one constructed in place, a name, or an attribute bound to one, or
        `self` or `cls` in a method of a subclass."""
        if isinstance(node, ast.Name):
            scope = self.resolver.scopes.get(id(node))
            owner = scope.owner(node.id) if scope is not None else None
            return node.id in self.names or (owner is not None and (id(owner), node.id) in self.instances)
        if isinstance(node, ast.Attribute):
            return node.attr in self.attributes
        return self.constructed(node)


def _discarded_runner(call: ast.Call, resolver: CallableResolver, clients: _GitClients) -> str | None:
    """The runner a call discards the result of, or None for a call of no runner."""
    called = resolver.name(call.func)
    runner = next((runner for runner in RESULT_RUNNERS if resolves_to(called, runner)), None)
    if runner is not None:
        return runner
    function = call.func
    if isinstance(function, ast.Attribute) and function.attr == RESULT_CLIENT_METHOD and clients.holds(function.value):
        return f"GitClient.{RESULT_CLIENT_METHOD}"
    return None


def _dropped_refusals(node: ast.AST, resolver: CallableResolver) -> str | None:
    """The diff reader whose refused paths `node` drops: called bare, unpacked into a second name that opens with `_`,
    or read at index 0; None for any other node."""
    match node:
        case ast.Assign(targets=[ast.Tuple(elts=[_, ast.Name(id=second)])], value=ast.Call() as call):
            dropped = second.startswith("_")
        case ast.Expr(value=ast.Call() as call) | ast.Subscript(value=ast.Call() as call, slice=ast.Constant(value=0)):
            dropped = True
        case _:
            return None
    called = resolver.name(call.func)
    return next((reader for reader in DIFF_READERS if dropped and resolves_to(called, reader)), None)


def discarded_result_problems(root: Path, files: list[Path]) -> list[str]:
    """Each expression statement that discards a process runner's result, and each drop of a diff reader's refused
    paths, which no RESULT_DISCARD_ALLOWED entry sanctions."""
    claimed = claim_files(root, files)
    if not claimed:
        return [nothing_read("non-test Python module under the claim roots", "discarded result")]
    problems: list[str] = []
    trees = [(name, tree) for _, name, tree in python_trees(claimed, root, problems)]
    classes = git_client_classes(trees)
    for name, tree in trees:
        resolver = CallableResolver(tree)
        clients = _GitClients(tree, resolver, set(classes))
        found = [
            (
                node.lineno,
                scope,
                f"discards the result of {runner}, whose exit status the caller must judge; check it, or state why "
                f"in {RESULT_DISCARD_ALLOWANCE}",
            )
            for node, scope in scoped_nodes(tree.body)
            if isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Call)
            and (runner := _discarded_runner(node.value, resolver, clients))
        ]
        found += [
            (
                node.lineno,
                scope,
                f"drops the paths {reader} refused, which the caller must report; read them, or state why in "
                f"{RESULT_DISCARD_ALLOWANCE}",
            )
            for node, scope in scoped_nodes(tree.body)
            if isinstance(node, ast.stmt | ast.expr) and (reader := _dropped_refusals(node, resolver))
        ]
        problems += sanctioned_problems(name, tree, RESULT_DISCARD_ALLOWANCE, found)
    return problems


# A git command's exit status read outside ejryan89-skill-core's git_client.py is where a failure turns into absence:
# a nonzero exit taken for "not there". The client's forms give the three answers, found, absent as git reports it,
# and could not tell, so a module reads them instead. A git result is what GitClient.run returns on a client the
# module holds, a GitClient or a subclass's instance, what a function annotated to return git_client.GitResult
# returns, awaited or not, in any module the repository's Python reads, what a method so annotated returns on an
# instance of its class in the module defining it, and a name annotated as one. A read that must stay, such as a status
# reported with git's reason or one whose failure is refused, states why in a module-level
# GIT_STATUS_ALLOWED = {scope: reason}. A stated limit: a quoted annotation that does not parse or nests past
# nesting_depth's TREE_DEPTH_LIMIT is read as naming nothing.
GIT_STATUS_OWNER = "skills/ejryan89-skill-core/scripts/git_client.py"
GIT_RESULT = "git_client.GitResult"
GIT_STATUS_ALLOWANCE = "GIT_STATUS_ALLOWED"
# The calls and the attributes that reach a dataclass instance's fields as a whole, returncode among them.
RESULT_FIELD_READERS = frozenset({"vars", "builtins.vars", "dataclasses.asdict", "dataclasses.astuple"})
RESULT_FIELD_ATTRIBUTES = frozenset({"__dict__", "__getstate__"})


def _module_key(name: str) -> str:
    """The name a module is imported by: a skill script's bare name, or the dotted path from the repository root."""
    path = PurePosixPath(name).with_suffix("")
    return path.name if "scripts" in path.parts else ".".join(path.parts)


def _annotation_names(annotation: ast.expr, resolver: CallableResolver) -> Iterator[str]:
    """The qualified name of each name and attribute an annotation holds, a quoted one's read from its text."""
    for part in ast.walk(annotation):
        if isinstance(part, ast.Name | ast.Attribute):
            yield resolver.name(part)
        elif isinstance(part, ast.Constant) and isinstance(part.value, str):
            try:
                quoted = python_reader.parse_expression(part.value.strip())
            except python_reader.CONTENT_ERRORS:
                continue
            aliases = resolver.aliases(part)
            yield from (
                qualified_name(name, aliases) for name in ast.walk(quoted) if isinstance(name, ast.Name | ast.Attribute)
            )


def _annotated_git_result(annotation: ast.expr | None, resolver: CallableResolver) -> bool:
    return annotation is not None and any(
        resolves_to(name, GIT_RESULT) for name in _annotation_names(annotation, resolver)
    )


def _returns_git_result(function: ast.FunctionDef | ast.AsyncFunctionDef, resolver: CallableResolver) -> bool:
    return _annotated_git_result(function.returns, resolver)


def _top_level(body: Sequence[ast.stmt]) -> Iterator[ast.stmt]:
    """Each statement a module's top level runs, through the blocks of an if, a try, a with, and a loop, whose bindings
    are the module's as an unindented statement's are; never into a function or a class."""
    for node in body:
        yield node
        if isinstance(node, ast.If | ast.For | ast.AsyncFor | ast.While):
            yield from _top_level([*node.body, *node.orelse])
        elif isinstance(node, ast.Try | ast.TryStar):
            handlers = [statement for handler in node.handlers for statement in handler.body]
            yield from _top_level([*node.body, *handlers, *node.orelse, *node.finalbody])
        elif isinstance(node, ast.With | ast.AsyncWith):
            yield from _top_level(node.body)


def _assigned(target: ast.expr, value: ast.expr) -> Iterator[tuple[ast.Name, ast.expr]]:
    """Each name an assignment target binds with the value it binds it to, pairing a tuple or a list target with a
    literal tuple or list of as many values, as `r, _ = client.run(...), 1` does."""
    if isinstance(target, ast.Name):
        yield target, value
    elif (
        isinstance(target, ast.Tuple | ast.List)
        and isinstance(value, ast.Tuple | ast.List)
        and len(target.elts) == len(value.elts)
        and not any(isinstance(element, ast.Starred) for element in (*target.elts, *value.elts))
    ):
        for element, item in zip(target.elts, value.elts, strict=True):
            yield from _assigned(element, item)


def reaches(called: str, producer: str) -> bool:
    """Whether a call's qualified name reaches a producer's: the same name, or either one the other's dotted tail, as a
    module imported by its bare name reaches one keyed by its path from the repository root."""
    return "." in called and (called == producer or producer.endswith(f".{called}") or called.endswith(f".{producer}"))


def _module_bindings(tree: ast.Module, resolver: CallableResolver) -> list[tuple[str, str]]:
    """Each name a module's top level binds to another, with what it resolves to: an import, or a simple assignment of
    a name or an attribute, unindented or under an if, a try, a with, or a loop."""
    bindings: list[tuple[str, str]] = []
    for node in _top_level(tree.body):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            bindings += [(alias.asname or alias.name, f"{node.module}.{alias.name}") for alias in node.names]
        elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Name | ast.Attribute):
            bindings += [
                (target.id, resolver.name(node.value)) for target in node.targets if isinstance(target, ast.Name)
            ]
    return bindings


def git_result_producers(trees: list[tuple[str, ast.Module]]) -> set[str]:
    """Each function, by the qualified name a caller reaches it by, that is annotated to return a GitResult, and each
    name a module's top level binds to one, as a re-export does, followed through every module that binds it again."""
    producers: set[str] = set()
    bindings: list[tuple[str, str]] = []
    for name, tree in trees:
        resolver = CallableResolver(tree)
        producers |= {
            f"{_module_key(name)}.{node.name}"
            for node in _top_level(tree.body)
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and _returns_git_result(node, resolver)
        }
        bindings += [(f"{_module_key(name)}.{bound}", target) for bound, target in _module_bindings(tree, resolver)]
    while found := {
        bound
        for bound, target in bindings
        if bound not in producers and any(reaches(target, producer) for producer in producers)
    }:
        producers |= found
    return producers


class _GitResults:
    """What a module holds as a git result: a call that returns one, awaited or not, and each name a scope binds to such
    a call, by an assignment or an assignment expression, or annotates as a GitResult, held for that scope alone. A
    call returns one when it reaches a producer, or calls a method that a class of the module annotates to return one
    on that class's instance: `self` or `cls` in its methods, a call of the class, or a name annotated as or bound to
    one."""

    def __init__(
        self, tree: ast.Module, resolver: CallableResolver, producers: set[str], classes: set[str] | None = None
    ) -> None:
        self.resolver = resolver
        self.clients = _GitClients(tree, resolver, None if classes is None else set(classes))
        self.local = {
            f"<local>.{node.name}"
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and _returns_git_result(node, resolver)
        }
        self.producers = producers
        # Each class of the module, by the name the resolver gives it, with its methods annotated to return a result.
        self.methods: dict[str, set[str]] = {}
        # Each name bound to an instance of one of those classes, by the scope that binds it, with the class.
        self.instances: dict[tuple[int, str], str] = {}
        self._read_classes(tree)
        # Each name by the scope that binds it, so a name another function binds to a result is not one here.
        self.names: set[tuple[int, str]] = set()
        nodes = list(ast.walk(tree))
        # A name bound to one a scope holds is held too, so the bindings are read until they add no name.
        while True:
            held = len(self.names)
            for node in nodes:
                self._read_binding(node)
            if len(self.names) == held:
                break
        # Each class pattern, by its node, that reads returncode on a held subject.
        self.patterns = {id(pattern) for node in nodes if isinstance(node, ast.Match) for pattern in self._reads(node)}

    def _read_binding(self, node: ast.AST) -> None:
        """Record each name one node binds to a result: by an assignment, an assignment expression, an annotation, or
        a case that captures a held subject whole."""
        if isinstance(node, ast.Assign):
            for target in node.targets:
                for name, value in _assigned(target, node.value):
                    if self.holds(value):
                        self._bind(name, name.id)
        elif isinstance(node, ast.NamedExpr) and self.holds(node.value):
            # The scope reader visits a walrus but not its target, and binds the name where the walrus sits.
            self._bind(node, node.target.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if self.annotated(node.annotation) or (node.value is not None and self.holds(node.value)):
                self._bind(node.target, node.target.id)
        elif isinstance(node, ast.arg) and node.annotation is not None and self.annotated(node.annotation):
            self._bind(node, node.arg)
        elif isinstance(node, ast.Match) and self.holds(node.subject):
            for case in node.cases:
                for pattern in _case_patterns(case.pattern):
                    if isinstance(pattern, ast.MatchAs) and pattern.name is not None:
                        self._bind(node, pattern.name)

    def _reads(self, node: ast.Match) -> Iterator[ast.MatchClass]:
        """Each class pattern of a match on a held subject that reads returncode: by its keyword, or by position on
        GitResult, whose first match argument it is."""
        if not self.holds(node.subject):
            return
        for case in node.cases:
            for pattern in _case_patterns(case.pattern):
                if not isinstance(pattern, ast.MatchClass):
                    continue
                positional = bool(pattern.patterns) and resolves_to(self.resolver.name(pattern.cls), GIT_RESULT)
                if "returncode" in pattern.kwd_attrs or positional:
                    yield pattern

    def _key(self, node: ast.AST, name: str) -> tuple[int, str] | None:
        """The scope that binds a name where the node reads or binds it, with the name, or None when none does."""
        scope = self.resolver.scopes.get(id(node))
        owner = scope.owner(name) if scope is not None else None
        return (id(owner), name) if owner is not None else None

    def _bind(self, node: ast.AST, name: str) -> None:
        if (key := self._key(node, name)) is not None:
            self.names.add(key)

    def _read_classes(self, tree: ast.Module) -> None:
        """Record each class whose methods return a result, and each name bound to an instance of one."""
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            functions = [item for item in node.body if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef)]
            returning = {function.name for function in functions if _returns_git_result(function, self.resolver)}
            if not returning:
                continue
            # The resolver names a class the module defines, bound once, as <local>.<name>.
            owner = f"<local>.{node.name}"
            self.methods[owner] = returning
            for function in functions:
                given = function.args.posonlyargs + function.args.args
                static = any(self.resolver.name(decorator) == "staticmethod" for decorator in function.decorator_list)
                if given and not static and (key := self._key(given[0], given[0].arg)) is not None:
                    self.instances[key] = owner
        for node in ast.walk(tree):
            bound: ast.arg | ast.Name | None = node if isinstance(node, ast.arg) else None
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                bound = node.target
            annotation = getattr(node, "annotation", None)
            if bound is not None and annotation is not None:
                classes = set(_annotation_names(annotation, self.resolver)) & set(self.methods)
                label = bound.arg if isinstance(bound, ast.arg) else bound.id
                if classes and (key := self._key(bound, label)) is not None:
                    self.instances[key] = min(classes)
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    for assigned, value in _assigned(target, node.value):
                        constructed = self._constructed(value)
                        if constructed and (key := self._key(assigned, assigned.id)) is not None:
                            self.instances[key] = constructed

    def _constructed(self, node: ast.expr | None) -> str | None:
        """The class of the module a call constructs, when its methods return a result, or None."""
        if isinstance(node, ast.Call) and (called := self.resolver.name(node.func)) in self.methods:
            return called
        return None

    def _instance_of(self, node: ast.expr) -> str | None:
        if isinstance(node, ast.Name):
            key = self._key(node, node.id)
            return self.instances.get(key) if key is not None else None
        return self._constructed(node)

    def annotated(self, annotation: ast.expr) -> bool:
        return _annotated_git_result(annotation, self.resolver)

    def is_result(self, node: ast.expr | None) -> bool:
        """Whether an expression is a call that returns a git result, awaited or not."""
        if isinstance(node, ast.Await):
            node = node.value
        if not isinstance(node, ast.Call):
            return False
        function = node.func
        if isinstance(function, ast.Attribute) and function.attr == "run" and self.clients.holds(function.value):
            return True
        if isinstance(function, ast.Attribute) and (owner := self._instance_of(function.value)) is not None:
            return function.attr in self.methods[owner]
        called = self.resolver.name(function)
        return bool(called) and (called in self.local or any(reaches(called, name) for name in self.producers))

    def holds(self, node: ast.expr) -> bool:
        if isinstance(node, ast.NamedExpr):
            return self.holds(node.value)
        if isinstance(node, ast.Name):
            return self._key(node, node.id) in self.names
        return self.is_result(node)

    def status_read(self, node: ast.AST) -> bool:
        """Whether a node reads a held result's returncode: as an attribute, through any lookup by name
        attribute_lookups reads given any name but a constant that names another attribute, by a class pattern, or by
        reaching the result's fields as a whole, which hold it."""
        if isinstance(node, ast.pattern):
            return id(node) in self.patterns
        if isinstance(node, ast.Attribute):
            if node.attr in RESULT_FIELD_ATTRIBUTES:
                return self.holds(node.value)
            return node.attr == "returncode" and isinstance(node.ctx, ast.Load) and self.holds(node.value)
        if not isinstance(node, ast.Call):
            return False
        # A subscript of the result's namespace is read where the namespace is: vars(r) and r.__dict__ reach every
        # field, so only the call forms of a lookup by name are read here.
        lookups = attribute_lookups(node, lambda function: [self.resolver.name(function)])
        if lookups:
            return any(_may_name_status(lookup.name) and self.holds(lookup.receiver) for lookup in lookups)
        return self.resolver.name(node.func) in RESULT_FIELD_READERS and bool(node.args) and self.holds(node.args[0])


def _case_patterns(pattern: ast.pattern) -> Iterator[ast.pattern]:
    """A case's pattern and each one it matches the whole subject with: an `as` pattern's own and each alternative of
    an `|` pattern, through any nesting."""
    yield pattern
    if isinstance(pattern, ast.MatchAs) and pattern.pattern is not None:
        yield from _case_patterns(pattern.pattern)
    elif isinstance(pattern, ast.MatchOr):
        for alternative in pattern.patterns:
            yield from _case_patterns(alternative)


def _may_name_status(name: ast.expr) -> bool:
    """Whether an attribute name a lookup is given may be returncode: that constant, a dotted path that starts with
    it, or anything that is not a constant."""
    if not isinstance(name, ast.Constant):
        return True
    return isinstance(name.value, str) and name.value.split(".", 1)[0] == "returncode"


def git_status_problems(root: Path, files: list[Path]) -> list[str]:
    """Each read of a git result's exit status outside git_client.py that no GIT_STATUS_ALLOWED entry sanctions."""
    claimed = claim_files(root, files)
    if not claimed:
        return [nothing_read("non-test Python module under the claim roots", "git status")]
    problems: list[str] = []
    trees = [(name, tree) for _, name, tree in python_trees(claimed, root, problems)]
    producers = git_result_producers(trees)
    classes = git_client_classes(trees)
    for name, tree in trees:
        if name == GIT_STATUS_OWNER:
            continue
        results = _GitResults(tree, CallableResolver(tree), producers, classes)
        found = [
            (
                node.lineno,
                scope,
                "reads a git command's exit status, where a failure can read as absence; use git_client's "
                f"quiet_output, commit_of, file_at, or rev_parse_paths, or state why in {GIT_STATUS_ALLOWANCE}",
            )
            for node, scope in scoped_nodes(tree.body)
            if isinstance(node, ast.expr | ast.pattern) and results.status_read(node)
        ]
        problems += sanctioned_problems(name, tree, GIT_STATUS_ALLOWANCE, found)
    return problems


# A gh listing cut at its --limit reads as complete, so a listing asks github_client's capped_list for one more than
# it keeps and says when GitHub held more. A --limit any other way is refused outside github_client.py, and one that
# must stay states why in a module-level GH_LIMIT_ALLOWED = {scope: reason}.
GH_LIMIT_OWNER = "skills/ejryan89-skill-core/scripts/github_client.py"
GH_LIMIT_ALLOWANCE = "GH_LIMIT_ALLOWED"


def names_gh_limit(word: str) -> bool:
    """Whether a word passes gh its limit in a spelling gh reads: `--limit` alone or with its value after `=`, or `-L`
    alone, with its value attached or after `=`, or inside a shorthand cluster, as `-wL5`; an f-string's `-L{n}` holds
    the `-L` alone. ejryan89-skill-core's gh_shorthands reads the cluster as gh's flag parser does, as github_client
    reads a listing's limit. A word holding whitespace is text, such as a Markdown item or a list of another program's
    options, and no word a listing passes gh."""
    if word.startswith("--"):
        return word.partition("=")[0] in LIMIT_OPTIONS
    return not any(character.isspace() for character in word) and any(
        flag.flag in LIMIT_OPTIONS for flag in shorthands(word, GH_VALUE_SHORTHANDS)
    )


def gh_limit_problems(root: Path, files: list[Path]) -> list[str]:
    """Each `--limit` a module passes gh outside github_client.py that no GH_LIMIT_ALLOWED entry sanctions."""
    claimed = claim_files(root, files)
    if not claimed:
        return [nothing_read("non-test Python module under the claim roots", "gh limit")]
    problems: list[str] = []
    for _, name, tree in python_trees(claimed, root, problems):
        if name == GH_LIMIT_OWNER:
            continue
        found = [
            (
                node.lineno,
                scope,
                f"passes gh a --limit by hand, which reads a cut listing as complete; use github_client's capped_list, "
                f"or state why in {GH_LIMIT_ALLOWANCE}",
            )
            for node, scope in scoped_nodes(tree.body)
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and names_gh_limit(node.value)
        ]
        problems += sanctioned_problems(name, tree, GH_LIMIT_ALLOWANCE, found)
    return problems


# git quotes a name holding a non-ASCII byte or a newline in a listing it prints without -z, and a byte a ref name, a
# path, or a message can hold joins a format's fields, so a reader that splits on lines or on that byte misreads the
# name. NUL is the one byte git refuses in them. The arguments that start a name listing, a call's positional ones or
# a list's or tuple's items, pass -z or go to GitClient.names, which adds it, and a for-each-ref or log format joins
# its fields with NUL. Nor is git's output, a call's result, its stdout, or a name a scope binds to either, trimmed or
# split by strip(), lstrip(), rstrip(), split(), or rsplit() given no separator or characters, or None for them, which
# drop or break on U+00A0, U+2028, and the other whitespace such a name can hold, bound or unbound as
# str.strip(out), nor after what keeps its text: a string method, a str() or a bytes(), a slice, a formatted string, a
# format(), a %, a concatenation, or a join. git_client.output_line takes off the one "\n" that ends a line git
# wrote, and the program-output split check below refuses a splitlines() of git's output as of any program's. Every
# subcommand's output counts for a call whose first element, the arguments read in order with each list among them
# read as its items, is the literal "git" or a name that says git, as subprocess.run(["git", ...]) or
# run_tool([git, "--exec-path"]), or whose function's name says git, one whose subcommand its arguments name only at
# run time included, whatever their shape. A method of a git call's result other than its stdout or output, as
# git.run([...]).output_bytes().decode().strip(), is not read as git's output. A listing, a format, or a trim that
# must stay states why in a module-level GIT_SEPARATOR_ALLOWED = {scope: reason}.
GIT_SEPARATOR_OWNER = "skills/ejryan89-skill-core/scripts/git_client.py"
GIT_SEPARATOR_ALLOWANCE = "GIT_SEPARATOR_ALLOWED"
# The options that make a diff, or a log or a show of a commit's changes, list the paths it touches.
DIFF_NAME_OPTIONS = frozenset({"--name-only", "--name-status", "--raw", "--numstat"})
# Each subcommand that lists names, with the options that make it list them; none means it always does, as the
# plumbing diffs print raw output unless told otherwise, and grep, check-ignore, and check-attr print each path they
# match. An option counts alone or with a value after =, as --porcelain=v2, and so does a long option that abbreviates
# it, as --porc, and a bundle of short options that holds it, as -sb, since git reads each as the option. An option
# known only at run time, as a starred value, is not read as one that lists names, a stated limit no repository code
# meets.
GIT_NAME_LISTINGS: dict[str, frozenset[str]] = {
    "check-attr": frozenset(),
    "check-ignore": frozenset(),
    "diff": DIFF_NAME_OPTIONS,
    "diff-files": frozenset(),
    "diff-index": frozenset(),
    "diff-tree": frozenset(),
    "grep": frozenset(),
    "log": DIFF_NAME_OPTIONS,
    "ls-files": frozenset(),
    "ls-tree": frozenset(),
    "show": DIFF_NAME_OPTIONS,
    "status": frozenset({"--porcelain", "--short", "-s"}),
    "worktree": frozenset({"--porcelain"}),
}
# The options that end each name a listing prints with NUL: -z, and grep's own spelling of it.
GIT_NUL_OPTIONS = frozenset({"-z", "--null"})
# The options that make a listing print no name, as `check-ignore -q` and `diff-index --quiet` answer by their status.
GIT_SILENT_OPTIONS = frozenset({"-q", "--quiet"})
# The options that cancel each: a later --no-null makes a listing end names with newlines again, and a later
# --no-quiet makes it print them; git reads the last of each pair.
GIT_NUL_CANCELS = frozenset({"--no-null"})
GIT_SILENT_CANCELS = frozenset({"--no-quiet"})
GIT_NEGATION = "--no-"


# What each listing's options are, so its words are read as git reads them and an option's value is never read as
# -z, --null, -q, or --quiet: `valued`, each option that takes the next word, or a short one the rest of its bundle,
# as its value, and `flags`, each option that takes none. Each entry is spelled as `git <subcommand> -h` lists it. A
# valued table is the whole list -h gives, except for the diff and log family, whose -h shows only the common diff
# options (and log's own): the rest of their valued options, such as --author, --grep, -n, -G, and --output, are
# unknown here. A flags table holds only the flags the repository's listings put before -z, -q, or
# --no-show-signature. An option neither table knows, before -z, stops the reading, so the call is refused rather than
# read as NUL-separated: a git that adds a valued option makes the policy refuse more, never miss, and so does a short
# option that takes only the rest of its bundle, as grep's -O, or grep's ( and ), which end its options as its pattern
# would. -z, --null, -q, and --quiet are flags of every listing.
@dataclass(frozen=True)
class ListingOptions:
    valued: frozenset[str]
    flags: frozenset[str]


# The diff family's names-listing options, as DIFF_NAME_OPTIONS, and the valued options `git diff -h` shows.
DIFF_FLAGS = DIFF_NAME_OPTIONS | {"--no-renames"}
DIFF_VALUED = frozenset({"-l", "-O", "-S"})
LOG_VALUED = DIFF_VALUED | {"-L", "--decorate-refs", "--decorate-refs-exclude"}
GIT_LISTING_OPTIONS: dict[str, ListingOptions] = {
    "check-attr": ListingOptions(frozenset({"--source"}), frozenset()),
    "check-ignore": ListingOptions(frozenset(), frozenset({"--no-index"})),
    "diff": ListingOptions(DIFF_VALUED, DIFF_FLAGS),
    "diff-files": ListingOptions(DIFF_VALUED, DIFF_FLAGS),
    "diff-index": ListingOptions(DIFF_VALUED, DIFF_FLAGS),
    "diff-tree": ListingOptions(DIFF_VALUED, DIFF_FLAGS | {"-r"}),
    # git grep's valued options are git_client's, held there once for every reader of a grep's words.
    "grep": ListingOptions(
        GREP_VALUED_LONG | {f"-{letter}" for letter in GREP_VALUED_SHORT},
        frozenset({"--no-color", "--no-column", "-F", "-I", "-l", "-n"}),
    ),
    "log": ListingOptions(LOG_VALUED, DIFF_FLAGS | {"--first-parent", "--no-merges", "--reverse"}),
    "ls-files": ListingOptions(
        frozenset({"-x", "--exclude", "-X", "--exclude-from", "--exclude-per-directory", "--with-tree", "--format"}),
        frozenset({"--cached", "--exclude-standard", "--others", "-s", "-v"}),
    ),
    "ls-tree": ListingOptions(frozenset({"--format"}), frozenset({"--name-only", "-r"})),
    "show": ListingOptions(LOG_VALUED, DIFF_FLAGS),
    "status": ListingOptions(frozenset(), frozenset({"--porcelain"})),
    "worktree": ListingOptions(frozenset({"--expire"}), frozenset({"--porcelain"})),
}
GIT_LISTING_TABLE = "GIT_LISTING_OPTIONS"
# The listings whose options end at the first word that is none, as git grep's end at its pattern; the others read an
# option after a revision or a path, as parse-options and setup_revisions do.
GIT_OPTIONS_END_AT_ARGUMENT = frozenset({"grep"})
# The listings that do nothing without an argument after the subcommand, so a sequence that gives none, as a label
# beside an error does, is no such command.
GIT_ARGUMENT_LISTINGS = frozenset({"check-attr", "check-ignore", "grep"})
GIT_FORMAT_COMMANDS = frozenset({"for-each-ref", "log"})
# The commands that print a commit's signature check before it where log.showSignature is set, and the option that
# turns that off; a format given to one is read as fields, so the check's lines would land inside the first. reflog and
# whatchanged read log.showSignature too, and are not held, since no module runs either.
GIT_SIGNATURE_COMMANDS = frozenset({"log", "show"})
GIT_NO_SIGNATURE = "--no-show-signature"
GIT_SIGNATURE_OPTIONS = frozenset({GIT_NO_SIGNATURE, "--show-signature"})
# The str methods that, given no separator or characters, or None for them, drop or split on any whitespace,
# U+00A0 and U+2028 among it, with the keyword each takes its separator or characters by.
GIT_WHITESPACE_TRIMS = {"lstrip": "chars", "rstrip": "chars", "strip": "chars", "split": "sep", "rsplit": "sep"}
# What a git call whose subcommand only its arguments name at run time is reported as.
ANY_SUBCOMMAND = "<any subcommand>"
# The options a format follows, after = or as the next argument, and the prefixes --pretty's form may give it.
GIT_FORMAT_OPTIONS = frozenset({"--format", "--pretty"})
GIT_FORMAT_PREFIXES = ("format:", "tformat:")
# A format's placeholders: an atom such as %(refname), a log field such as %H or %an, NUL as for-each-ref (%00) and
# log (%x00) write it, and the escapes that print a byte, which join fields as literal text does.
GIT_FORMAT_TOKEN = re.compile(r"%%|%x00|%00|%x[0-9a-fA-F]{2}|%n|%\([^)]*\)|%[a-zA-Z][a-zA-Z?]?")
GIT_FORMAT_NUL = frozenset({"%00", "%x00"})
# The str and bytes methods whose result still holds the text they are given, so a split of it splits git's output.
TEXT_KEEPING_METHODS = frozenset(
    {
        "casefold",
        "decode",
        "expandtabs",
        "lower",
        "lstrip",
        "removeprefix",
        "removesuffix",
        "replace",
        "rstrip",
        "strip",
        "upper",
    }
)
# The git subcommands whose output names a ref, a path, an object, or a commit, which a split or a trim of that output
# reads when the call that runs them is not named for git, as a wrapper such as quiet(services, root, ...) is not. A
# call whose function's name has the word git in it, as runtime_support.names_git reads it, counts whatever its
# subcommand.
GIT_OUTPUT_COMMANDS = frozenset(
    {
        "branch",
        "cat-file",
        "check-attr",
        "check-ignore",
        "check-ref-format",
        "commit-tree",
        "config",
        "describe",
        "diff",
        "diff-files",
        "diff-index",
        "diff-tree",
        "fast-import",
        "for-each-ref",
        "grep",
        "hash-object",
        "log",
        "ls-files",
        "ls-remote",
        "ls-tree",
        "merge-base",
        "mktree",
        "name-rev",
        "remote",
        "rev-list",
        "rev-parse",
        "show",
        "show-ref",
        "status",
        "symbolic-ref",
        "tag",
        "update-index",
        "worktree",
        "write-tree",
    }
)
GIT_FORMAT_ESCAPES = re.compile(r"%%|%x[0-9a-fA-F]{2}|%n")
# The types whose call of a value holds its text, given an encoding or not, by the names they are reached by, and
# on which a string method may be named unbound, as in `str.strip(out)`.
TEXT_TYPES = frozenset({"str", "bytes", "builtins.str", "builtins.bytes"})
# The str and bytes methods whose result holds the text of its receiver and of each argument it is given, through the
# items of a literal sequence or mapping, as `"{}".format(out)` and `"".join([out])` hold out's.
TEXT_JOINING_METHODS = frozenset({"format", "format_map", "join"})


def _literal(node: ast.expr) -> object:
    """A constant's value, or None for anything else."""
    return node.value if isinstance(node, ast.Constant) else None


def _git_words(elements: Sequence[ast.expr]) -> tuple[str, list[str | None]] | None:
    """The git subcommand a sequence of arguments starts, and every word after it, None for one known only at run
    time, or None when it starts none: the first string that is not git itself, an option of git's own, or that
    option's value; or, for a first string that names git's dashed program, as git-ls-files, the subcommand git runs
    it as, with none of git's own options before it. Both are read only as written, a stated limit no repository
    code meets: a path to either or a name ending .exe, as /usr/bin/git or git-ls-files.exe, is taken for the
    subcommand, a dashed one as its name with .exe, so it names no listing."""
    strings = [(element.value if isinstance(element, ast.Constant) else None) for element in elements]
    first = next((place for place, value in enumerate(strings) if isinstance(value, str)), None)
    index = 0
    while index < len(strings):
        value = strings[index]
        if isinstance(value, str) and value in GLOBAL_VALUE_OPTIONS:
            index += 2
            continue
        if isinstance(value, str) and value != "git" and not value.startswith("-"):
            dashed = dashed_subcommand(value) if index == first else None
            return dashed or value, [later if isinstance(later, str) else None for later in strings[index + 1 :]]
        index += 1
    return None


class _ListingRead(NamedTuple):
    """The options git reads in a listing's words: whether the last of -z and its cancelling --no-null leaves each
    name ended with NUL, whether the last of -q and --no-quiet leaves it printing none, each format a --format or
    --pretty gives (None for one known only at run time), where the reading stopped at a word neither of the
    listing's tables knows, that word as a message names it, and whether the last of --no-show-signature and
    --show-signature git reads as an option is the first."""

    nul: bool
    silent: bool
    formats: list[str | None]
    unknown: str | None
    unsigned: bool = False


def _short_bundle(word: str, table: ListingOptions, nul: bool, silent: bool) -> tuple[bool, bool, bool, bool]:
    """How git reads a bundle of short options, as `-rz` or `-xz`, after `nul` and `silent`: whether -z is then in
    force, whether -q is, whether a valued letter ends it with nothing after, so the next word is its value, and
    whether a letter the table does not know stops the reading. A valued letter takes the rest of the bundle as its
    value, so `-xz` is -x given z."""
    for place, letter in enumerate(word[1:], start=1):
        option = f"-{letter}"
        if option in table.valued:
            return nul, silent, place == len(word) - 1, False
        if option in GIT_NUL_OPTIONS:
            nul = True
        elif option in GIT_SILENT_OPTIONS:
            silent = True
        elif option not in table.flags:
            return nul, silent, False, True
    return nul, silent, False, False


def _may_cancel(word: str, option: str) -> bool:
    """Whether git may read `word` as `--no-<option>`, which cancels it: that spelling or any abbreviation of it, as
    parse-options takes an unambiguous prefix, `--no-` alone included."""
    name = word.partition("=")[0]
    return name.startswith(GIT_NEGATION) and option.startswith(name.removeprefix(GIT_NEGATION))


def _format_word(word: str) -> tuple[str, str | None] | None:
    """The format option a word names, and the format after its `=`, if any; None for any other word."""
    name, equals, value = word.partition("=")
    if name not in GIT_FORMAT_OPTIONS:
        return None
    return name, value if equals else None


def _tail_formats(words: Sequence[str | None]) -> list[str | None]:
    """Each format among the words after the reading stopped, up to `--`, read as any of them may be one: a format
    option's value after its `=`, or the word after it, which is None when only run time knows it."""
    formats: list[str | None] = []
    for index, word in enumerate(words):
        if word == "--":
            break
        if word is not None and (named := _format_word(word)) is not None:
            formats.append(named[1] if named[1] is not None else next(iter(words[index + 1 :]), None))
    return formats


def _read_listing(command: str, words: Sequence[str | None]) -> _ListingRead:
    """The options git reads in a listing's words, left to right, to `--`, to the first argument of a listing whose
    options end at one, or to the end, the last of -z and --no-null and of -q and --no-quiet deciding each. The reading
    stops at the first word GIT_LISTING_OPTIONS does not know as an option, a word known only at run time among them,
    as _stopped_reading reads the rest."""
    table = GIT_LISTING_OPTIONS.get(command, ListingOptions(frozenset(), frozenset()))
    nul = silent = unsigned = False
    formats: list[str | None] = []
    index = 0
    while index < len(words):
        word = words[index]
        if word == "--":
            break
        if word is not None and (not word.startswith("-") or word == "-"):
            if command in GIT_OPTIONS_END_AT_ARGUMENT:
                break
        elif word is None:
            return _stopped_reading(nul, silent, formats, words[index:], unsigned)
        elif word in GIT_NUL_OPTIONS or word in GIT_NUL_CANCELS:
            nul = word in GIT_NUL_OPTIONS
        elif word in GIT_SILENT_OPTIONS or word in GIT_SILENT_CANCELS:
            silent = word in GIT_SILENT_OPTIONS
        elif command in GIT_SIGNATURE_COMMANDS and word in GIT_SIGNATURE_OPTIONS:
            unsigned = word == GIT_NO_SIGNATURE
        elif word.startswith("--"):
            taken = _long_option(word, words[index + 1 : index + 2], table, formats)
            if taken is None:
                return _stopped_reading(nul, silent, formats, words[index:], unsigned)
            index += taken
        elif word not in table.flags:
            nul, silent, takes_next, unknown = _short_bundle(word, table, nul, silent)
            if unknown:
                return _stopped_reading(nul, silent, formats, words[index:], unsigned)
            index += takes_next
        index += 1
    return _ListingRead(nul, silent, formats, None, unsigned)


def _long_option(
    word: str, following: Sequence[str | None], table: ListingOptions, formats: list[str | None]
) -> int | None:
    """How many words after a long option git takes as its value, 0 or 1, adding to `formats` the format a --format or
    --pretty gives, or None for an option the table does not know: a value after `=` is the word's own, and an option
    the table knows as valued takes the next word."""
    named = _format_word(word)
    if "=" in word:
        if named is not None:
            formats.append(named[1])
        return 0
    if word in table.valued:
        if named is not None:
            formats.append(next(iter(following), None))
        return 1
    return 0 if word in table.flags else None


def _stopped_reading(
    nul: bool, silent: bool, formats: list[str | None], rest: Sequence[str | None], unsigned: bool = False
) -> _ListingRead:
    """The reading of a listing stopped at `rest`'s first word: no option after it is read as given, since that word
    may take the next as its value; a word from it to `--` that git may read as --no-null or --no-quiet leaves -z or
    -q as not given, since it may be the option; and each --format or --pretty there is read as a format. A
    --no-show-signature there is not read as given, and one before it stands unless a word from it to `--` is
    --show-signature, which git may read as the option."""
    literal = [word for word in rest if word is not None]
    ending = literal.index("--") if "--" in literal else len(literal)
    nul = nul and not any(_may_cancel(word, "null") for word in literal[:ending])
    silent = silent and not any(_may_cancel(word, "quiet") for word in literal[:ending])
    first = rest[0]
    unknown = "a word known only at run time" if first is None else repr(first)
    unsigned = unsigned and "--show-signature" not in literal[:ending]
    return _ListingRead(nul, silent, formats + _tail_formats(rest), unknown, unsigned)


def _lists_names(command: str, options: list[str], silent: bool) -> bool:
    """Whether a git command with these options lists names, given whether git reads one that makes it print none."""
    listing = GIT_NAME_LISTINGS.get(command)
    if listing is None or silent or (command in GIT_ARGUMENT_LISTINGS and not options):
        return False
    return not listing or any(_may_name_listing(option, listing) for option in options)


def _may_name_listing(option: str, listing: frozenset[str]) -> bool:
    """Whether git may read a word as one of a listing's options: the option, alone or with a value after =, a long
    option that abbreviates one, as `--porc` does `--porcelain`, or a bundle of short options that holds one, as `-sb`
    holds `-s`. An option known only at run time is not read as one; in a call that lists names, _read_listing stops
    at it."""
    name = option.split("=", 1)[0]
    if name in listing:
        return True
    if name.startswith("--"):
        return len(name) > len("--") and any(known.startswith(name) for known in listing)
    return (
        name.startswith("-")
        and len(name) > len("-s")
        and any(len(known) == len("-s") and known[1] in name[1:] for known in listing)
    )


def _format_joint(text: str) -> str | None:
    """The first text that joins two fields of a git format, when it is anything but NUL."""
    end: int | None = None
    for token in GIT_FORMAT_TOKEN.finditer(text):
        if GIT_FORMAT_ESCAPES.fullmatch(token.group()) or token.group() in GIT_FORMAT_NUL:
            continue
        if end is not None and text[end : token.start()] not in GIT_FORMAT_NUL:
            return text[end : token.start()]
        end = token.end()
    return None


def _separator_refusal(elements: Sequence[ast.expr]) -> str | None:
    """Why a sequence of arguments reads git output split on a byte the data can hold, or None when it does not."""
    started = _git_words(elements)
    if started is None:
        return None
    command, words = started
    options = [word for word in words if word is not None]
    read = _read_listing(command, words)
    if _lists_names(command, options, read.silent) and not read.nul:
        if read.unknown is not None:
            return (
                f"lists names with git {command} after {read.unknown}, which {GIT_LISTING_TABLE} does not know as "
                f"an option, so whether git reads a later -z or -q, or --no-null or --no-quiet cancelling one, is "
                f"unknown; add it to "
                f"{GIT_LISTING_TABLE}[{command!r}] in tests/validation/python_checks.py as `git {command} -h` lists "
                f"it, or use GitClient.names, or pass -z before it, or state why in {GIT_SEPARATOR_ALLOWANCE}"
            )
        return (
            f"lists names with git {command} without -z, so git quotes one holding a non-ASCII byte or a newline; "
            f"use GitClient.names, or pass -z and split on NUL, or state why in {GIT_SEPARATOR_ALLOWANCE}"
        )
    if command in GIT_FORMAT_COMMANDS:
        for text in read.formats:
            if text is None:
                continue
            text = text.removeprefix(GIT_FORMAT_PREFIXES[0]).removeprefix(GIT_FORMAT_PREFIXES[1])
            if (joint := _format_joint(text)) is not None:
                return (
                    f"joins the fields of a git {command} format with {joint!r}, which a name or a message can hold; "
                    f"join them with NUL, %00 for for-each-ref or %x00 for log, or state why in "
                    f"{GIT_SEPARATOR_ALLOWANCE}"
                )
    return _signature_refusal(command, read)


def _signature_refusal(command: str, read: _ListingRead) -> str | None:
    """Why a git command given a format reads a signature check's lines as a field, or None when it is given no format
    or the last of --no-show-signature and --show-signature git reads as an option, before any `--`, is the first."""
    if command not in GIT_SIGNATURE_COMMANDS or not read.formats or read.unsigned:
        return None
    return (
        f"formats a git {command} that git may read without {GIT_NO_SIGNATURE}, so where log.showSignature is set "
        f"git prints a signature check's lines before each commit, inside its first field; pass {GIT_NO_SIGNATURE} as "
        f"an option git reads, after any --show-signature and before any --, or state why in "
        f"{GIT_SEPARATOR_ALLOWANCE}"
    )


def _items(node: ast.expr) -> list[ast.expr]:
    """The values a literal tuple, list, set, or dict holds, or the expression itself for anything else."""
    if isinstance(node, ast.Tuple | ast.List | ast.Set):
        return [item.value if isinstance(item, ast.Starred) else item for item in node.elts]
    if isinstance(node, ast.Dict):
        return list(node.values)
    return [node]


class _GitOutputs:
    """What a module holds as git's output, each name by the scope that binds it, wherever in the module it is read:
    the arguments a name is bound to as a literal list or tuple, and the git subcommand whose output a name holds. A
    name holds it when an assignment, an annotated assignment, an assignment expression, or an augmented one binds
    it to an expression whose text holds that output."""

    def __init__(self, tree: ast.Module, resolver: CallableResolver) -> None:
        self.resolver = resolver
        self.lists: dict[tuple[int, str], Sequence[ast.expr]] = {}
        self.outputs: dict[tuple[int, str], str] = {}
        nodes = list(ast.walk(tree))
        # A binding may read a name another binds later in the walk, so they are read until they add no name.
        while True:
            known = len(self.lists) + len(self.outputs)
            for node in nodes:
                for place, name, value in self._bindings(node):
                    key = self._key(place, name)
                    if isinstance(value, ast.List | ast.Tuple):
                        self.lists.setdefault(key, value.elts)
                    if key not in self.outputs and (command := self.command(value)) is not None:
                        self.outputs[key] = command
            if len(self.lists) + len(self.outputs) == known:
                break

    @staticmethod
    def _bindings(node: ast.AST) -> Iterator[tuple[ast.AST, str, ast.expr]]:
        """Each name a node binds, with the node whose scope reads it and the value it binds the name to."""
        if isinstance(node, ast.Assign):
            for target in node.targets:
                yield from ((name, name.id, value) for name, value in _assigned(target, node.value))
        elif isinstance(node, ast.AnnAssign | ast.AugAssign) and isinstance(node.target, ast.Name):
            if node.value is not None:
                yield node.target, node.target.id, node.value
        elif isinstance(node, ast.NamedExpr):
            yield node, node.target.id, node.value

    def _key(self, node: ast.AST, name: str) -> tuple[int, str]:
        scope = self.resolver.scopes.get(id(node))
        owner = scope.owner(name) if scope is not None else None
        return (id(owner) if owner is not None else 0, name)

    def _unbound(self, method: ast.Attribute) -> bool:
        """Whether a method is named on str or bytes rather than on a value, as in `str.strip(out)`."""
        return self.resolver.name(method.value) in TEXT_TYPES

    def texts(self, node: ast.expr) -> list[ast.expr]:
        """Each expression whose text an expression still holds: through a string method's result, bound as
        `out.strip()` or unbound as `str.strip(out)`, a str() or a bytes() of it, given an encoding or not, a slice, a
        formatted string, a format() or a %, a concatenation or a repetition, a join of a literal sequence, and each
        branch of a conditional expression or of `and` or `or`; the expression itself when it is none of them."""
        found: list[ast.expr] = []
        pending = [node]
        while pending:
            current = pending.pop()
            beneath = self._beneath(current)
            if beneath is None:
                found.append(current)
            else:
                pending += beneath
        return found

    def _beneath(self, node: ast.expr) -> list[ast.expr] | None:
        """The expressions whose text one expression holds, a step down, or None when it holds no other's."""
        if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Slice):
            return [node.value]
        if isinstance(node, ast.IfExp | ast.BoolOp):
            return _branches(node)
        if isinstance(node, ast.JoinedStr):
            return [part.value for part in node.values if isinstance(part, ast.FormattedValue)]
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add | ast.Mult):
            return [node.left, node.right]
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
            return [node.left, *_items(node.right)]
        if not isinstance(node, ast.Call):
            return None
        if self.resolver.name(node.func) in TEXT_TYPES:
            given = call_argument(node, 0, "object")
            return [given] if given is not None and not isinstance(given, ast.Starred) else None
        method = node.func
        if not isinstance(method, ast.Attribute) or method.attr not in TEXT_JOINING_METHODS | TEXT_KEEPING_METHODS:
            return None
        arguments = node.args[1:] if self._unbound(method) else node.args
        receiver = node.args[:1] if self._unbound(method) else [method.value]
        if method.attr in TEXT_KEEPING_METHODS:
            return receiver or None
        extras = [*arguments, *(keyword.value for keyword in node.keywords)]
        return [*receiver, *(item for argument in extras for item in _items(argument))]

    def command(self, node: ast.expr) -> str | None:
        """The git subcommand whose output an expression's text holds, or None: a call whose arguments start it, a
        list or tuple among them, or a name bound to one, read in place; that call's stdout, or output as the
        deployer's run_tool gives it; or a name bound to either."""
        for text in self.texts(node):
            command = self._command(text)
            if command is not None:
                return command
        return None

    def _command(self, node: ast.expr) -> str | None:
        if isinstance(node, ast.Attribute) and node.attr in ("stdout", "output"):
            return self.command(node.value)
        if isinstance(node, ast.Name):
            return self.outputs.get(self._key(node, node.id))
        if not isinstance(node, ast.Call):
            return None
        elements: list[ast.expr] = []
        for argument in node.args:
            if isinstance(argument, ast.List | ast.Tuple):
                elements += argument.elts
            elif isinstance(argument, ast.Name) and (bound := self.lists.get(self._key(argument, argument.id))):
                elements += bound
            else:
                elements.append(argument)
        started = _git_words(elements)
        # A call names git by its function, or by its first argument: the literal "git", only as written, or a string
        # that opens with git's dashed prefix, as "git-ls-files", whatever follows it, as "git-update-ref.exe", or a
        # name or attribute that says git, such as `run_tool([git, "--exec-path"])` given the path the locator found. A
        # path to git or to a dashed program, or "git.exe", is a stated limit no repository code meets: it names git
        # only through the call's function.
        first = elements[0] if elements else None
        literal = _literal(first) if first is not None else None
        named = names_git(node.func) or (
            first is not None
            and (
                literal == "git"
                or (isinstance(literal, str) and dashed_subcommand(literal) is not None)
                or (isinstance(first, ast.Name | ast.Attribute) and names_git(first))
            )
        )
        if started is None:
            # A git call whose subcommand its arguments name only at run time, whatever their shape, as
            # `git_in(checkout, runner, *arguments)`, `git_in(checkout, runner, command)`, or `run(["git", name])`,
            # counts for any subcommand.
            return ANY_SUBCOMMAND if named else None
        return started[0] if named or started[0] in GIT_OUTPUT_COMMANDS else None

    def trim(self, node: ast.AST) -> str | None:
        """The git subcommand whose output a strip(), lstrip(), rstrip(), split(), or rsplit() trims or splits on
        whitespace, given no separator or characters or None for them, positionally or by keyword, beside a maxsplit or
        not, bound or unbound as `str.strip(out)`, or None."""
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            return None
        keyword = GIT_WHITESPACE_TRIMS.get(node.func.attr)
        if keyword is None:
            return None
        unbound = self._unbound(node.func)
        given = node.args[1:] if unbound else node.args
        separator = given[0] if given else next((item.value for item in node.keywords if item.arg == keyword), None)
        if separator is not None and not (isinstance(separator, ast.Constant) and separator.value is None):
            return None
        receiver = (node.args[0] if node.args else None) if unbound else node.func.value
        if receiver is None or isinstance(receiver, ast.Constant):
            return None
        return self.command(receiver)


def _git_output_trims(tree: ast.Module) -> list[tuple[int, str, str]]:
    """Each strip(), lstrip(), rstrip(), or split() of git's output given no argument, by its line, its scope, and its
    refusal."""
    outputs = _GitOutputs(tree, CallableResolver(tree))
    return [
        (
            node.lineno,
            scope,
            f"trims or splits the output of git {command} on any whitespace, which also takes U+00A0, U+2028, and "
            'other characters a ref name or a path can hold; take off its last "\\n" with git_client.output_line, '
            f'split on "\\n" or NUL, or state why in {GIT_SEPARATOR_ALLOWANCE}',
        )
        for node, scope in scoped_nodes(tree.body)
        if isinstance(node, ast.Call) and (command := outputs.trim(node)) is not None
    ]


def git_separator_problems(root: Path, files: list[Path]) -> list[str]:
    """Each name listing without -z, each git format whose fields a byte other than NUL joins, and each trim or split
    of git's output on any whitespace, outside git_client.py, that no GIT_SEPARATOR_ALLOWED entry sanctions."""
    claimed = claim_files(root, files)
    if not claimed:
        return [nothing_read("non-test Python module under the claim roots", "git separator")]
    problems: list[str] = []
    for _, name, tree in python_trees(claimed, root, problems):
        if name == GIT_SEPARATOR_OWNER:
            continue
        # GitClient.names adds -z itself, so neither its call nor a list it is given is read.
        named = {
            id(part)
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "names"
            for part in (node, *node.args)
        }
        found = [
            (node.lineno, scope, refusal)
            for node, scope in scoped_nodes(tree.body)
            if isinstance(node, ast.Call | ast.List | ast.Tuple)
            and id(node) not in named
            and (refusal := _separator_refusal(node.args if isinstance(node, ast.Call) else node.elts)) is not None
        ]
        found += _git_output_trims(tree)
        problems += sanctioned_problems(name, tree, GIT_SEPARATOR_ALLOWANCE, sorted(found))
    return problems


# A checkout's untracked files are read through git_worktrees' changes or untracked_files, or validation_support's
# untracked_paths in validation, each of which leaves out the AppleDouble sidecars macOS writes beside each file on a
# FAT, exFAT, or SMB volume, and the .DS_Store Finder writes into each folder it opens, which no ignore rule names, as
# ejryan89-skill-core's file_presence.untracked_sidecars finds them. So no other module runs an `ls-files` holding
# --others or -o, alone or in a bundle of short flags, or a `status` that lists names (--porcelain,
# --porcelain=<version>, --short, or -s, alone or in a bundle such as -sz)
# with untracked files shown: the last of -u<mode>, --untracked-files=<mode>, and a bundle ending -u<mode> leaves them
# shown unless its mode is no. A call is read as the separator policy reads one, its sequence of literal words from
# the git subcommand on. A function that itself calls file_presence.untracked_sidecars, as a reader that runs git
# through a runner of its own does, may list them; that the listing's names reach the filter is not read, a stated
# limit no module of the repository writes the other side of. A call whose subcommand only run time names lists
# nothing this reads. A listing that must keep sidecars states why in a module-level UNTRACKED_ALLOWED = {scope:
# reason}.
UNTRACKED_HOMES = frozenset(
    {"skills/ejryan89-skill-core/scripts/git_worktrees.py", "tests/validation/validation_support.py"}
)
UNTRACKED_FILTER = "file_presence.untracked_sidecars"
UNTRACKED_ALLOWANCE = "UNTRACKED_ALLOWED"
# ls-files' short options that take the rest of their bundle as their value, so a later letter is no flag.
LS_FILES_VALUED_SHORT = frozenset("xX")
# status's names-listing options, as GIT_NAME_LISTINGS names them, and the untracked-files option, short and long.
# The status options that make it list names, each read as git reads a long option, by an abbreviation too: the two
# formats, and --null (-z), which implies --porcelain=v1 where no other format is given; the default long format lists
# untracked names only inside text written for people, so a status with none of them is read as listing none.
STATUS_LISTING_LONG = ("--porcelain", "--short", "--null")
STATUS_LISTING_SHORT = frozenset("sz")
# The status short options whose value is the rest of their bundle, as -uno and -M50.
STATUS_VALUED_SHORT = "uM"
STATUS_UNTRACKED_LONG = "--untracked-files"


def _literal_options(words: Sequence[str | None]) -> list[str]:
    """The literal words before `--`, which git may read as options."""
    literal = [word for word in words if word is not None]
    return literal[: literal.index("--")] if "--" in literal else literal


def _lists_others(words: Sequence[str | None]) -> bool:
    """Whether an ls-files' words hold --others, by its name or an unambiguous abbreviation, or -o in a bundle."""
    for word in _literal_options(words):
        if word.startswith("--"):
            if len(word) > len("--") and "--others".startswith(word):
                return True
        elif word.startswith("-"):
            for letter in word[1:]:
                if letter in LS_FILES_VALUED_SHORT:
                    break
                if letter == "o":
                    return True
    return False


def _status_shows_untracked(words: Sequence[str | None]) -> bool:
    """Whether a status' words list names with untracked files shown: a names-listing option given (STATUS_LISTING_LONG
    or STATUS_LISTING_SHORT, in any bundle before a STATUS_VALUED_SHORT option), and the last untracked-files mode,
    given, anything but no."""
    listing = False
    mode = "normal"
    for word in _literal_options(words):
        if word.startswith("--"):
            name, equals, value = word.partition("=")
            if any(len(name) > 2 and option.startswith(name) for option in STATUS_LISTING_LONG):
                listing = True
            elif len(name) > 2 and STATUS_UNTRACKED_LONG.startswith(name):
                mode = value if equals else "all"
        elif word.startswith("-"):
            bundle = word[1:]
            valued = next((place for place, letter in enumerate(bundle) if letter in STATUS_VALUED_SHORT), len(bundle))
            listing = listing or bool(STATUS_LISTING_SHORT & set(bundle[:valued]))
            if valued < len(bundle) and bundle[valued] == "u":
                mode = bundle[valued + 1 :] or "all"
    return listing and mode != "no"


def _untracked_refusal(elements: Sequence[ast.expr]) -> str | None:
    """Why a sequence of arguments lists a checkout's untracked files outside the readings that leave out sidecars."""
    started = _git_words(elements)
    if started is None:
        return None
    command, words = started
    if command == "ls-files" and _lists_others(words):
        listing = "an ls-files --others"
    elif command == "status" and _status_shows_untracked(words):
        listing = "a status that lists untracked names"
    else:
        return None
    return (
        f"lists a checkout's untracked files with {listing}, which names each AppleDouble sidecar macOS writes on a "
        "FAT, exFAT, or SMB volume as a file; call git_worktrees.changes or git_worktrees.untracked_files, or "
        f"validation_support.untracked_paths in validation, or {UNTRACKED_FILTER} on the names in the same function, "
        f"or state why in {UNTRACKED_ALLOWANCE}"
    )


def untracked_listing_problems(root: Path, files: list[Path]) -> list[str]:
    """Each listing of a checkout's untracked files outside git_worktrees.py and validation_support.py, in a function
    that does not call file_presence.untracked_sidecars, that no UNTRACKED_ALLOWED entry sanctions."""
    problems: list[str] = []
    paths = [path for path in claim_files(root, files) if path.relative_to(root).as_posix() not in UNTRACKED_HOMES]
    if not paths:
        return [nothing_read("non-test Python module under the claim roots", "untracked listing")]
    for _, name, tree in python_trees(paths, root, problems):
        aliases = import_aliases(tree)
        nodes = list(scoped_nodes(tree.body))
        filtered = {
            scope
            for node, scope in nodes
            if isinstance(node, ast.Call) and resolves_to(qualified_name(node.func, aliases), UNTRACKED_FILTER)
        }
        found = [
            (node.lineno, scope, refusal)
            for node, scope in nodes
            if isinstance(node, ast.Call | ast.List | ast.Tuple)
            and scope not in filtered
            and (refusal := _untracked_refusal(node.args if isinstance(node, ast.Call) else node.elts)) is not None
        ]
        problems += sanctioned_problems(name, tree, UNTRACKED_ALLOWANCE, sorted(set(found)))
    return problems


# A file an author writes breaks its lines where the program that loads it does: YAML 1.2, CommonMark, and .NET's
# TextReader.ReadLine at CR, LF, and CRLF alone, where text_lines.text_lines splits it, and Bash and ShellCheck at LF
# alone. str.splitlines() also breaks at U+0085, U+2028, U+2029, the vertical tab, the form feed, and the file, group,
# and record separators, so a reader that splits with it reads a key, a command, or a line its program never reads,
# and a program's output holds those characters in a name or a path. So no module splits text with splitlines(),
# bound or unbound as str.splitlines(text): a file an author writes is split with text_lines, and a program's output
# where that program ends a line, as git_client.output_lines splits git's. Bytes, which splitlines() breaks at CR, LF,
# and CRLF alone, are split with it where the receiver is plainly bytes: a bytes literal, a read_bytes(), an encode(),
# or a bytes() call. Nor is a file an author writes split at "\n" alone where it is read with its CRs kept, which
# misses a lone CR, a line end to each of those programs other than Bash and ShellCheck. read_text() reads with
# universal newlines, which turn a lone CR and a CRLF into a line feed, so a split of it at "\n" splits where they do;
# the forms that keep a lone CR are a read_bytes().decode(), a read_text() given a newline other than None, and a
# replace("\r\n", "\n"), which turns a CRLF into a line feed and leaves a lone CR. A split() or rsplit() at "\n", bound
# or unbound, positional or by sep=, of one of them, or of a name the same scope binds to one, with a strip(), an
# lstrip(), an rstrip(), a removeprefix(), or a removesuffix() between or not, is refused. Text a parameter, an
# attribute, or any other call gives is not traced to a file, so a split of it at "\n" is not read, nor is a name bound
# from a traced name through a further assignment, as body = text.strip() binds one; a split at LF alone through
# io.StringIO(text).readline or readlines(), given no newline=None, which the two modules that tokenize decoded
# Python, mutation_gate and review-repository's untested_functions, pass so a lone CR ends a line there as the parser
# ends one; str.splitlines passed as a value, as map(str.splitlines, texts) or operator.methodcaller("splitlines") pass
# it; or a re.split on a line-feed pattern, which no module of the repository writes. A program's output keeps its
# CRs too, and is split where that program ends a line. A split that must stay, as a Bash script's and a
# .shellcheckrc's at LF alone, states why in a module-level LINE_SPLIT_ALLOWED = {scope: reason}.
LINE_SPLIT_OWNER = "skills/ejryan89-skill-core/scripts/text_lines.py"
LINE_SPLIT_ALLOWANCE = "LINE_SPLIT_ALLOWED"
# The methods whose result is plainly bytes, and the str methods that keep a text's line ends where they were.
BYTES_RESULTS = frozenset({"encode", "read_bytes"})
LINE_KEEPING_METHODS = frozenset({"lstrip", "removeprefix", "removesuffix", "rstrip", "strip"})


def _method_receiver(call: ast.Call, method: str) -> tuple[ast.expr, list[ast.expr]] | None:
    """The receiver of a call of the str or bytes method `method`, bound or unbound as `str.split(text, ...)`, and the
    arguments after it, or None for any other call."""
    func = call.func
    if not (isinstance(func, ast.Attribute) and func.attr == method):
        return None
    if isinstance(func.value, ast.Name) and func.value.id in ("str", "bytes"):
        return (call.args[0], call.args[1:]) if call.args else None
    return func.value, list(call.args)


def _plainly_bytes(receiver: ast.expr) -> bool:
    """Whether an expression is plainly bytes: a bytes literal, a read_bytes() or an encode(), or a bytes() call."""
    if isinstance(receiver, ast.Constant):
        return isinstance(receiver.value, bytes)
    if not isinstance(receiver, ast.Call):
        return False
    func = receiver.func
    return (isinstance(func, ast.Attribute) and func.attr in BYTES_RESULTS) or (
        isinstance(func, ast.Name) and func.id == "bytes"
    )


def _authored_text(node: ast.expr, bound: frozenset[str]) -> bool:
    """Whether an expression is text an author writes read with its CRs kept, as the line-split policy reads it: a
    read_bytes().decode(), a read_text() given a newline other than None, a replace("\\r\\n", "\\n"), or a name in
    `bound`, through any line-keeping method."""
    while (
        isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in LINE_KEEPING_METHODS
    ):
        node = node.func.value
    if isinstance(node, ast.Name):
        return node.id in bound
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
        return False
    if node.func.attr == "read_text":
        newline = next((item.value for item in node.keywords if item.arg == "newline"), None)
        return newline is not None and not (isinstance(newline, ast.Constant) and newline.value is None)
    if node.func.attr == "decode":
        read = node.func.value
        return isinstance(read, ast.Call) and isinstance(read.func, ast.Attribute) and read.func.attr == "read_bytes"
    given = [_literal(argument) for argument in node.args]
    return node.func.attr == "replace" and given[:2] == ["\r\n", "\n"]


def _authored_names(tree: ast.Module) -> dict[str, frozenset[str]]:
    """Each scope's names that an assignment, an annotated assignment, or an assignment expression in it binds to text
    an author writes."""
    found: dict[str, set[str]] = {}
    for node, scope in scoped_nodes(tree.body):
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign | ast.NamedExpr) and node.value is not None:
            targets, value = [node.target], node.value
        else:
            continue
        if _authored_text(value, frozenset()):
            found.setdefault(scope, set()).update(target.id for target in targets if isinstance(target, ast.Name))
    return {scope: frozenset(names) for scope, names in found.items()}


def _line_split(node: ast.Call, bound: frozenset[str]) -> str | None:
    """The refusal of a splitlines() of anything but plain bytes, or of a split() or rsplit() of text an author writes
    at "\\n", or None."""
    lines = _method_receiver(node, "splitlines")
    if lines is not None and not _plainly_bytes(lines[0]):
        return (
            "splits with splitlines(), which also breaks at U+0085, U+2028, U+2029, a vertical tab, a form feed, and "
            "the file, group, and record separators; split a file an author writes with text_lines.text_lines and a "
            "program's output where that program ends a line, with text_lines.program_lines or "
            f"git_client.output_lines, or state why in {LINE_SPLIT_ALLOWANCE}"
        )
    split = _method_receiver(node, "split") or _method_receiver(node, "rsplit")
    if split is None:
        return None
    receiver, given = split
    separator = given[0] if given else next((item.value for item in node.keywords if item.arg == "sep"), None)
    if separator is None or _literal(separator) != "\n" or not _authored_text(receiver, bound):
        return None
    return (
        'splits a file an author writes, read with its CRs kept, at "\\n" alone, which misses a lone CR that YAML, '
        f"CommonMark, and .NET end a line at; split it with text_lines.text_lines, or state why in "
        f"{LINE_SPLIT_ALLOWANCE}, as for a Bash script, which Bash ends at LF alone"
    )


def line_split_problems(root: Path, files: list[Path]) -> list[str]:
    """Each splitlines() of anything but plain bytes, and each split at "\\n" of text an author writes, outside
    text_lines.py, that no LINE_SPLIT_ALLOWED entry sanctions."""
    claimed = claim_files(root, files)
    if not claimed:
        return [nothing_read("non-test Python module under the claim roots", "line split")]
    problems: list[str] = []
    for _, name, tree in python_trees(claimed, root, problems):
        if name == LINE_SPLIT_OWNER:
            continue
        authored = _authored_names(tree)
        found = [
            (node.lineno, scope, refusal)
            for node, scope in scoped_nodes(tree.body)
            if isinstance(node, ast.Call)
            and (refusal := _line_split(node, authored.get(scope, frozenset()))) is not None
        ]
        problems += sanctioned_problems(name, tree, LINE_SPLIT_ALLOWANCE, found)
    return problems


# A Markdown file's frontmatter is read from its text as written. frontmatter.document_lines refuses a frontmatter line
# a lone CR ends, which Codex reads as no frontmatter, and frontmatter.parse reads through it, so text read with
# universal newlines, which turn that CR into a line feed first, would pass a file Codex cannot load. So no module
# hands either a read_text() given no newline or newline=None, or a name the same scope binds to one, through any
# line-keeping method; it reads the file with frontmatter.document_text, which frontmatter.read reads it through. The
# reader is resolved through the module's imports and aliases, as frontmatter or under another name. Text a
# parameter, an attribute, or any other call gives is not traced to a file, as the line-split policy does not trace
# it, nor is a name bound from a traced name through a further assignment, nor a helper of the module's own that reads
# a file with universal newlines or normalizes its line ends, such as audit-ai-config's read_text: the forms the
# repository wrote where it reads a frontmatter file's text, each moved onto document_text, are a read_text() handed
# straight over, one bound to a name first, a helper of a module's own, and a parameter its caller read so. Nor are a
# file's read_text lines that reach a delimiter walk of the module's own, which calls no reader for the policy to key
# on, as audit-ai-config's expected shim walked text_lines(read_text(...)); their text_lines cannot reach split, which
# takes only the DocumentLines document_lines returns, so mypy refuses that form, and text_lines of read_text is
# otherwise a body's or a document's read, which a lone CR and a line feed break alike.
FRONTMATTER_TEXT_READERS = frozenset({"frontmatter.document_lines", "frontmatter.parse"})


def _universal_text(node: ast.expr) -> bool:
    """Whether an expression is a read_text() that reads with universal newlines, given no newline or newline=None,
    through any line-keeping method."""
    while (
        isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in LINE_KEEPING_METHODS
    ):
        node = node.func.value
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "read_text"):
        return False
    newline = next((item.value for item in node.keywords if item.arg == "newline"), None)
    return newline is None or (isinstance(newline, ast.Constant) and newline.value is None)


def _universal_names(tree: ast.Module) -> dict[str, frozenset[str]]:
    """Each scope's names that an assignment, an annotated assignment, or an assignment expression in it binds to a
    read_text() that reads with universal newlines."""
    found: dict[str, set[str]] = {}
    for node, scope in scoped_nodes(tree.body):
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign | ast.NamedExpr) and node.value is not None:
            targets, value = [node.target], node.value
        else:
            continue
        if _universal_text(value):
            found.setdefault(scope, set()).update(target.id for target in targets if isinstance(target, ast.Name))
    return {scope: frozenset(names) for scope, names in found.items()}


def frontmatter_text_problems(root: Path, files: list[Path]) -> list[str]:
    """Each call of frontmatter.document_lines or frontmatter.parse given text read with universal newlines: a
    read_text() given no newline or newline=None, or a name the same scope binds to one."""
    claimed = claim_files(root, files)
    if not claimed:
        return [nothing_read("non-test Python module under the claim roots", "frontmatter text")]
    problems: list[str] = []
    for _, name, tree in python_trees(claimed, root, problems):
        resolver = CallableResolver(tree)
        universal = _universal_names(tree)
        for node, scope in scoped_nodes(tree.body):
            if not isinstance(node, ast.Call):
                continue
            for read in resolved_calls(node, resolver):
                if read.name not in FRONTMATTER_TEXT_READERS or not read.args:
                    continue
                given = read.args[0]
                bound = universal.get(scope, frozenset())
                if _universal_text(given) or (isinstance(given, ast.Name) and given.id in bound):
                    problems.append(
                        f"{name}:{node.lineno} hands {read.name} text read_text() read with universal newlines, which "
                        "turn a lone CR into a line feed before the reader can refuse it; read the file with "
                        "frontmatter.document_text"
                    )
                    break
    return problems


# A program's output is split into lines where that program ends one, as text_lines.program_lines and
# git_client.output_lines split it, at a line feed and nowhere else: every other character, U+0085, U+2028, U+2029, a
# vertical tab, a form feed, a lone CR, and the file, group, and record separators among them, is part of a line, since
# a name or a path the program prints can hold it. str.splitlines() breaks at all of them, and bytes.splitlines() and
# text_lines.text_lines, lines_and_breaks, and line_starts given no breaks of their own or LINE_BREAK at a lone CR, so
# no module splits a program's output with them, whatever the line-split policy allows it. A program's output is what a
# process writes, as the module receives it: a run result's stdout, stderr, or output, on any receiver, as
# subprocess.run, bounded_process.run_bounded, GitClient.run, GitHubClient.run, the deployer's run_tool, and a skill's
# Completed give them, a check_output() or a getoutput(), a communicate(), an output() or a quiet_output() as GitClient
# and GitHubClient give it, a read() of what is already a program's output, as process.stdout.read(), git's output as
# the git separator policy reads a call of git, a read(), read_bytes(), read_text(), or readline() of a file a process
# start is handed as its stdout or stderr, by any name the module names that file by, as discovery's _close reads back
# the temporary file a runtime's stderr goes to, a read(), readline(), or errors() of a bounded_process.streaming
# handle, a field of a class the module defines with annotated fields that a call of the class fills with output, by
# position or by keyword, read by its name on any receiver in the module, so an unrelated attribute of that name reads
# as output too, as sdk_why's Completed.text, and the return of a function a module-level OUTPUT_SOURCES = {function:
# reason} declares, for a function that gathers a program's output where no reading can follow it, as discovery's
# converse does through a reader thread and a queue. A file a program writes is its output: where a process start the
# module makes is handed the file it is followed, and where another process writes it, as the reviewer guard's hook
# writes its read log and the canary's recorders their records, no reading can tell from the path which program wrote
# it, so an entry `function.parameter` of the same declaration names the parameter its reader is given the path by. An
# entry naming no function the module defines at its top level, or no parameter of one, one whose return no call reads,
# or one whose file no read in the module reads, is refused. A name names the same file as each name an assignment, an
# assignment expression, a with target, or a parameter a call in the module fills binds it to, through each branch of a
# conditional expression or of `and` or `or`, the path an open(), an io.open(), or a Path() is given, resolved through
# the module's imports, and otherwise the receiver of an open() method, as `with listing.open('wb') as output` names
# listing's file. A handle is a streaming() call, a name a scope binds to one, a parameter annotated Streaming, or an
# attribute of self a method of the class binds to one. Output is followed through a name a scope binds to it, through
# what keeps its text as that policy reads it, a decode() among it, through an index, a get(), or a part of a split or a
# partition, through a JSON parse by json.loads or json_reader.loads, through a regular expression's sub(), subn(), or
# split() of it, by re or by a pattern an re.compile() call gives or a name a scope binds to one, through a line
# program_lines or output_lines gives, through a loop or a comprehension over any of them and a literal sequence of them
# looped over, through the return of a function the module defines once by its name, whichever call reads it, through a
# parameter of such a function a call in the module fills by position or by keyword, and through a parameter of a
# function another module defines at its top level that a call fills, the call naming it through the module's imports by
# a qualified name that ends in that module's stem and the function's name. A call through a parameter calls the
# function the parameter's scope binds it to in exactly the form `name = name or function`, and through no other. A
# file's or a document's own text is not a program's output, even where a program prints or carries it: a file read from
# disk that no process start of the module is handed and no declaration names is not traced, a call whose function's
# name has the word file among its words, as GitClient.file_at and a reader of a file at a commit have, gives a file's
# text, and a document a program carries, as gh's JSON carries a release's or a pull request's body or git log a commit
# message, is split where its own program ends a line, which the module states. Stated limits, not traced: a value a
# callable the module is given returns, but through the or form; the return of a function another module defines, but a
# declared source's; a call through the or form of a function another module defines, a declared source's included,
# which leaves that source's declaration unread and so refused; a call of any other function, GitHubClient.json among
# them; a method's parameter a call through self fills; a parameter an argument after a starred one fills; a file a
# process start in another module or in a callable the module is given writes, or one a process is handed as its stdin
# or by a path among its arguments, but a declared log; a file an attribute holds, as stdout=self.log, and one named
# again by an expression rather than a name, as (folder / 'out.log').read_text(); a streaming handle a function returns,
# one an attribute of anything but self holds, one an attribute of self holds in another class than the one that binds
# it, one an annotated assignment binds to an attribute of self, and one a parameter annotated other than Streaming
# alone holds, as Streaming | None; a field of a class another module defines, but stdout, stderr, or output, one a
# class does not annotate in its body, and one a call fills through a starred argument or a mapping unpacked; a pattern
# a parameter or an attribute holds, and one another module compiles, imported by name; the replacement an re.sub() is
# given; and a regular expression's match(), search(), findall(), or finditer() of output, and a group of its match. A
# split that must stay states why in a module-level OUTPUT_SPLIT_ALLOWED = {scope: reason}.
OUTPUT_SPLIT_OWNERS = frozenset({LINE_SPLIT_OWNER, GIT_SEPARATOR_OWNER})
OUTPUT_SPLIT_ALLOWANCE = "OUTPUT_SPLIT_ALLOWED"
# A run result's streams, by any name of its type, and the output the deployer's run_tool and a skill's Completed give.
PROCESS_STREAMS = frozenset({"stdout", "stderr", "output"})
# The calls whose result is a program's output itself.
PROGRAM_OUTPUT_CALLS = frozenset({"subprocess.check_output", "subprocess.getoutput"})
# The methods whose result is a program's output, given any receiver: a Popen's communicate(), and GitClient's and
# GitHubClient's output() and quiet_output(); and read(), whose result is a program's output when its stream is.
PROGRAM_OUTPUT_METHODS = frozenset({"communicate", "output", "quiet_output"})
STREAM_READS = frozenset({"read"})
# The JSON parsers whose result holds the text of what they are given.
OUTPUT_PARSERS = frozenset({"json.loads", "json_reader.loads"})
# The methods whose result holds the text of a program's output they are called on: a parsed value's get(), items(),
# and values(), and a split's or a partition's parts.
OUTPUT_HOLDING_METHODS = frozenset({"get", "items", "partition", "rpartition", "rsplit", "split", "values"})
# The splitters whose lines hold the text of the output they split.
OUTPUT_SPLITTERS = frozenset({"text_lines.program_lines", "text_lines.output_lines", "git_client.output_lines"})
# The module-level declaration naming each function of the module whose return is a program's output, with why.
OUTPUT_SOURCE_DECLARATION = "OUTPUT_SOURCES"
# The splitters that break a line at a lone CR, and the keyword line_starts takes its own breaks by.
CR_SPLITTERS = frozenset({"text_lines.text_lines", "text_lines.lines_and_breaks", "text_lines.line_starts"})
LINE_STARTS = "text_lines.line_starts"
TEXT_LINES_BREAK = "text_lines.LINE_BREAK"
# The word a function that gives a file's text, a file at a commit among them, has in its name.
FILE_WORD = "file"
# The keywords a process start is handed a file by that the program writes its output to.
OUTPUT_FILE_KEYWORDS = frozenset({"stdout", "stderr"})
# The reads whose result is what a file holds, on the file object or on its path.
FILE_READS = frozenset({"read", "read_bytes", "read_text", "readline"})
# The calls that name a file by their first argument, call_tables' plain file openers and a Path(), and the method that
# opens the file its receiver names.
FILE_OPENERS = PLAIN_FILE_OPENERS | {"pathlib.Path"}
FILE_OPEN_METHOD = "open"
# bounded_process's streaming start, the type of the handle it gives, and the handle's reads of the program's output.
STREAMING_START = "bounded_process.streaming"
STREAMING_HANDLE = "bounded_process.Streaming"
HANDLE_READS = frozenset({"read", "readline", "errors"})
# The re functions whose result holds the text of the string they are given, by its position, and a compiled
# pattern's methods, by the string's position after the receiver.
REGEX_TRANSFORMS = {"re.sub": 2, "re.subn": 2, "re.split": 1}
PATTERN_TRANSFORMS = {"sub": 1, "subn": 1, "split": 0}
REGEX_COMPILE = "re.compile"
# The name a method's receiver has, whose attributes a method of the class binds and reads.
SELF = "self"


# One function of a module, by the module's stem and the function's name, as another module's call names it.
FunctionKey = tuple[str, str]


def _arguments_by_parameter(
    function: ast.FunctionDef | ast.AsyncFunctionDef, call: ast.Call
) -> Iterator[tuple[ast.arg, ast.expr]]:
    """Each parameter of `function` a call fills, with the argument it fills it with: by position up to the first
    starred argument, past which no position is known, and by keyword."""
    arguments = function.args
    for parameter, given in zip([*arguments.posonlyargs, *arguments.args], call.args, strict=False):
        if isinstance(given, ast.Starred):
            break
        yield parameter, given
    named = {parameter.arg: parameter for parameter in [*arguments.args, *arguments.kwonlyargs]}
    for keyword in call.keywords:
        if keyword.arg in named:
            yield named[keyword.arg], keyword.value


def _own_returns(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[ast.expr]:
    """The value of each return statement of a function's own body, outside the functions and classes it defines."""
    pending: list[ast.AST] = list(function.body)
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Return) and node.value is not None:
            yield node.value
        if not isinstance(node, (*DEFINITIONS, ast.Lambda)):
            pending += ast.iter_child_nodes(node)


def _called_key(name: str) -> FunctionKey | None:
    """The module stem and the function name a call's qualified name ends in, or None for a name of one part or a
    function of the calling module's own."""
    parts = name.split(".")
    return (parts[-2], parts[-1]) if len(parts) > 1 and parts[-2] != "<local>" else None


class _ProgramOutputs:
    """What a module holds as a program's output, each name by the scope that binds it, each parameter of a function
    the module defines once by its name that a call passes one, and each such function whose return is one, with
    what it is: git's output by its subcommand, or another program's. `seeds` names the parameters calls in other
    modules fill with output, `sources` the functions other modules declare a source, by module stem and name."""

    def __init__(
        self,
        tree: ast.Module,
        resolver: CallableResolver,
        seeds: Mapping[tuple[str, str], str] | None = None,
        sources: Mapping[FunctionKey, str] | None = None,
    ) -> None:
        self.resolver = resolver
        self.git = _GitOutputs(tree, resolver)
        self.names: dict[tuple[int, str], str] = {}
        self.sources = dict(sources or {})
        self.read: set[str] = set()
        defined: dict[str, list[ast.FunctionDef | ast.AsyncFunctionDef]] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                defined.setdefault(node.name, []).append(node)
        self.functions = {name: found[0] for name, found in defined.items() if len(found) == 1}
        declared = module_allowance(tree, OUTPUT_SOURCE_DECLARATION) or {}
        self.returns: dict[str, str] = {name: "a program" for name in declared if name in self.functions}
        for (seeded, parameter), given in (seeds or {}).items():
            for argument in self._parameters(seeded):
                if argument.arg == parameter:
                    self.names.setdefault(self.git._key(argument, parameter), given)
        nodes = list(ast.walk(tree))
        # Each binding a node makes, with the name it binds by the scope that binds it, read once.
        self.bound = [
            (node, self.git._key(place, name), value) for node in nodes for place, name, value in self._bindings(node)
        ]
        self.enclosing, self.classes = _class_shapes(nodes)
        self.patterns = {key for _, key, value in self.bound if self._compiles(value)}
        self.handles: set[tuple[int, str]] = set()
        self.handle_attributes: set[tuple[int, str]] = set()
        self._find_handles(nodes)
        self.files = _OutputFiles(self, tree, declared)
        self.fields: set[str] = set()
        self._follow(nodes)

    def _follow(self, nodes: list[ast.AST]) -> None:
        """Read each name a binding binds to a program's output, each field of a class the module defines that a call
        of the class fills with one, and each function whose return is one."""
        built = [
            (node, self.classes[node.func.id])
            for node in nodes
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in self.classes
        ]
        # A binding may read a name another binds later in the walk, so they are read until they add no name.
        while True:
            known = len(self.names) + len(self.returns) + len(self.fields)
            for _, key, value in self.bound:
                if key not in self.names and (program := self.program(value)) is not None:
                    self.names[key] = program
            for call, fields in built:
                self.fields.update(
                    field_name
                    for field_name, given in _fields_filled(fields, call)
                    if field_name not in self.fields and self.program(given) is not None
                )
            for defined_name, definition in self.functions.items():
                if defined_name not in self.returns:
                    found = next(filter(None, map(self.program, _own_returns(definition))), None)
                    if found is not None:
                        self.returns[defined_name] = found
            if len(self.names) + len(self.returns) + len(self.fields) == known:
                break

    def _find_handles(self, nodes: list[ast.AST]) -> None:
        """Each name bound to a streaming handle, a parameter annotated as one among them, and each attribute of self an
        assignment in a class binds to one, read until they add no name."""
        self.handles.update(
            self.git._key(node, node.arg)
            for node in nodes
            if isinstance(node, ast.arg)
            and node.annotation is not None
            and resolves_to(self.resolver.name(node.annotation), STREAMING_HANDLE)
        )
        held = [
            (node, target.attr)
            for node in nodes
            if isinstance(node, ast.Assign)
            for target in node.targets
            if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == SELF
        ]
        while True:
            known = len(self.handles) + len(self.handle_attributes)
            self.handles.update(key for _, key, value in self.bound if self._handle(value))
            self.handle_attributes.update(
                (self.enclosing.get(id(node), 0), attribute) for node, attribute in held if self._handle(node.value)
            )
            if len(self.handles) + len(self.handle_attributes) == known:
                break

    def _compiles(self, node: ast.expr) -> bool:
        """Whether an expression is an re.compile() call."""
        return isinstance(node, ast.Call) and resolves_to(self.resolver.name(node.func), REGEX_COMPILE)

    def _handle(self, node: ast.expr) -> bool:
        """Whether an expression is a bounded_process.streaming handle: a streaming() call, a name bound to one, or an
        attribute of self a method of the class binds to one."""
        if isinstance(node, ast.Call):
            return resolves_to(self.resolver.name(node.func), STREAMING_START)
        if isinstance(node, ast.Name):
            return self.git._key(node, node.id) in self.handles
        return (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == SELF
            and (self.enclosing.get(id(node), 0), node.attr) in self.handle_attributes
        )

    def _pattern(self, node: ast.expr) -> bool:
        """Whether an expression is a compiled regular expression: an re.compile() call or a name bound to one."""
        return self._compiles(node) or (isinstance(node, ast.Name) and self.git._key(node, node.id) in self.patterns)

    def _parameters(self, name: str) -> list[ast.arg]:
        function = self.functions.get(name)
        if function is None:
            return []
        arguments = function.args
        return [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]

    def _bindings(self, node: ast.AST) -> Iterator[tuple[ast.AST, str, ast.expr]]:
        """Each name a node binds, with the node whose scope reads it and the value whose output it holds: an
        assignment's, each name of a tuple it unpacks taking the whole value, a loop's or a comprehension's over the
        value, and a parameter a call of a function the module defines once passes the value."""
        if isinstance(node, ast.Assign | ast.AnnAssign | ast.AugAssign | ast.NamedExpr):
            yield from _GitOutputs._bindings(node)
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Tuple | ast.List) and not isinstance(node.value, ast.Tuple | ast.List):
                        yield from ((name, name.id, node.value) for name in _target_names(target))
        elif isinstance(node, ast.For | ast.AsyncFor | ast.comprehension):
            yield from ((name, name.id, node.iter) for name in _target_names(node.target))
        elif isinstance(node, ast.withitem) and isinstance(node.optional_vars, ast.Name):
            yield node.optional_vars, node.optional_vars.id, node.context_expr
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in self.functions:
            for parameter, given in _arguments_by_parameter(self.functions[node.func.id], node):
                yield parameter, parameter.arg, given

    def called_function(self, call: ast.Call) -> str | None:
        """The function of the module a call calls by its name: one the module defines once, or the one a parameter
        holds where the scope binds the parameter in exactly the form `name = name or function`."""
        if not isinstance(call.func, ast.Name):
            return None
        if call.func.id in self.functions:
            return call.func.id
        owner = self.resolver.scopes[id(call.func)].owner(call.func.id)
        for value in owner.bindings.get(call.func.id, []) if owner is not None else []:
            if (
                isinstance(value, ast.BoolOp)
                and isinstance(value.op, ast.Or)
                and len(value.values) == 2
                and isinstance(value.values[0], ast.Name)
                and value.values[0].id == call.func.id
                and isinstance(value.values[1], ast.Name)
                and value.values[1].id in self.functions
            ):
                return value.values[1].id
        return None

    def program(self, node: ast.expr) -> str | None:
        """What program's output an expression's text holds, as a refusal names it, or None."""
        for text in self.git.texts(node):
            program = self._program(text)
            if program is not None:
                return program
        return None

    def _program(self, node: ast.expr) -> str | None:
        if isinstance(node, ast.Call) and _reads_a_file(node.func):
            return None
        # A call is git's by the git separator policy's reading; a name, a stream, or an output is read here, so a
        # name bound to a file's text is never git's output.
        command = self.git._command(node) if isinstance(node, ast.Call) else None
        if command is not None:
            return "git" if command == ANY_SUBCOMMAND else f"git {command}"
        if isinstance(node, ast.Name):
            return self.names.get(self.git._key(node, node.id))
        if isinstance(node, ast.Attribute) and (node.attr in PROCESS_STREAMS or node.attr in self.fields):
            return self.program(node.value) or "a program"
        if isinstance(node, ast.Subscript):
            return self.program(node.value)
        if isinstance(node, ast.Tuple | ast.List | ast.Set):
            # A loop over a literal sequence of outputs, as `for stream in (completed.stderr, completed.stdout)`.
            return next(filter(None, (self.program(item) for item in _items(node))), None)
        if isinstance(node, ast.ListComp | ast.SetComp | ast.GeneratorExp):
            return self.program(node.elt)
        if not isinstance(node, ast.Call):
            return None
        return self._called_program(node)

    def _called_program(self, node: ast.Call) -> str | None:
        called = self.resolver.name(node.func)
        if called in PROGRAM_OUTPUT_CALLS:
            return "a program"
        if called in OUTPUT_PARSERS:
            given = call_argument(node, 0, "s", "text")
            return self.program(given) if given is not None else None
        if any(resolves_to(called, splitter) for splitter in OUTPUT_SPLITTERS):
            given = call_argument(node, 0, "output")
            return self.program(given) if given is not None else None
        if called in REGEX_TRANSFORMS:
            given = call_argument(node, REGEX_TRANSFORMS[called], "string")
            return self.program(given) if given is not None else None
        if isinstance(node.func, ast.Attribute):
            method, receiver = node.func.attr, node.func.value
            if method in PROGRAM_OUTPUT_METHODS:
                return "a program"
            if method in PATTERN_TRANSFORMS and self._pattern(receiver):
                given = call_argument(node, PATTERN_TRANSFORMS[method], "string")
                return self.program(given) if given is not None else None
            if (method in HANDLE_READS and self._handle(receiver)) or (
                method in FILE_READS and self.files.read(receiver)
            ):
                return "a program"
            if method in STREAM_READS | OUTPUT_HOLDING_METHODS:
                return self.program(receiver)
        function = self.called_function(node)
        if function is not None and function in self.returns:
            self.read.add(function)
            return self.returns[function]
        key = _called_key(called)
        if key is not None and key in self.sources:
            self.read.add(".".join(key))
            return self.sources[key]
        return None

    def split(self, node: ast.Call) -> str | None:
        """What program's output a call splits at a character other than a line feed, or None: a splitlines(), bound
        or unbound, of it, or a text_lines, lines_and_breaks, or line_starts given no breaks of its own."""
        lines = _method_receiver(node, "splitlines")
        if lines is not None:
            return self.program(lines[0])
        called = self.resolver.name(node.func)
        if not any(resolves_to(called, splitter) for splitter in CR_SPLITTERS):
            return None
        if resolves_to(called, LINE_STARTS):
            breaks = call_argument(node, 1, "breaks")
            if breaks is not None and not resolves_to(self.resolver.name(breaks), TEXT_LINES_BREAK):
                return None
        given = call_argument(node, 0, "text")
        return self.program(given) if given is not None else None

    def seeded(
        self, stems: Mapping[str, Mapping[str, ast.FunctionDef | ast.AsyncFunctionDef]]
    ) -> Iterator[tuple[str, str, str, str]]:
        """Each parameter of a function another module defines at its top level that a call here fills with a
        program's output, as the other module's stem, the function, the parameter, and the program; a call names the
        function through the module's imports, by a qualified name ending in the module's stem and the function's
        name."""
        for node in ast.walk(self.resolver.tree):
            if not isinstance(node, ast.Call):
                continue
            key = _called_key(self.resolver.name(node.func))
            function = stems.get(key[0], {}).get(key[1]) if key is not None else None
            if key is None or function is None:
                continue
            for parameter, given in _arguments_by_parameter(function, node):
                program = self.program(given)
                if program is not None:
                    yield key[0], key[1], parameter.arg, program


class _OutputFiles:
    """The files a module's processes write their output to: each file a process start is handed as its stdout or
    stderr, and each file an OUTPUT_SOURCES entry `function.parameter` declares a program's log, by every name the
    module names the same file by. An assignment, an annotated assignment, an assignment expression, a with target,
    and a parameter a call in the module fills join a name to the names its value names a file by: a name, each branch
    of a conditional expression or of `and` or `or`, the path an opener is given, and otherwise the receiver of an
    open() method, as `with listing.open("wb") as output` joins output to listing."""

    def __init__(self, outputs: _ProgramOutputs, tree: ast.Module, declared: Mapping[str, str]) -> None:
        self.outputs = outputs
        self.parent: dict[tuple[int, str], tuple[int, str]] = {}
        self.logs: dict[str, tuple[int, str]] = {}
        top = _top_functions(tree)
        for entry in declared:
            name, dot, parameter = entry.partition(".")
            function = top.get(name) if dot else None
            arguments = function.args if function is not None else None
            every = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs] if arguments is not None else []
            self.logs.update(
                (entry, outputs.git._key(argument, parameter)) for argument in every if argument.arg == parameter
            )
        seeds = list(self.logs.values())
        for node, key, value in outputs.bound:
            if not isinstance(node, ast.For | ast.AsyncFor | ast.comprehension | ast.AugAssign):
                for named in self._named(value):
                    self._join(key, named)
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
        for node in calls:
            if _process_start(node, outputs.resolver) is not None:
                seeds += [
                    named
                    for keyword in node.keywords
                    if keyword.arg in OUTPUT_FILE_KEYWORDS
                    for named in self._named(keyword.value)
                ]
        self.written = {self._root(seed) for seed in seeds}
        self.reads = {
            root
            for node in calls
            if isinstance(node.func, ast.Attribute) and node.func.attr in FILE_READS
            for root in self._roots(node.func.value)
        }

    def _named(self, node: ast.expr) -> list[tuple[int, str]]:
        """Each name an expression names a file by: a name, each branch of a conditional expression or of `and` or
        `or`, the path an opener such as open(), io.open(), or a Path() is given, resolved through the module's imports
        first, and otherwise the receiver of an open() method."""
        found: list[tuple[int, str]] = []
        for branch in _branches(node):
            if isinstance(branch, ast.Name):
                found.append(self.outputs.git._key(branch, branch.id))
            elif not isinstance(branch, ast.Call):
                continue
            elif self.outputs.resolver.name(branch.func) in FILE_OPENERS:
                found += self._named(branch.args[0]) if branch.args else []
            elif isinstance(branch.func, ast.Attribute) and branch.func.attr == FILE_OPEN_METHOD:
                found += self._named(branch.func.value)
        return found

    def _root(self, key: tuple[int, str]) -> tuple[int, str]:
        while (parent := self.parent.get(key, key)) != key:
            key = parent
        return key

    def _join(self, one: tuple[int, str], other: tuple[int, str]) -> None:
        first, second = self._root(one), self._root(other)
        if first != second:
            self.parent[first] = second

    def _roots(self, receiver: ast.expr) -> set[tuple[int, str]]:
        """The file a process writes its output to that an expression names, as the name each file is known by."""
        return {self._root(named) for named in self._named(receiver)} & self.written

    def read(self, receiver: ast.expr) -> bool:
        """Whether a read of `receiver` reads a file a process writes its output to."""
        return bool(self._roots(receiver))

    def unread_logs(self) -> list[str]:
        """Each OUTPUT_SOURCES entry declaring a parameter's file a program's log that no read in the module reads."""
        return sorted(entry for entry, key in self.logs.items() if self._root(key) not in self.reads)


def _class_shapes(nodes: list[ast.AST]) -> tuple[dict[int, int], dict[str, list[str]]]:
    """The innermost class each node of a module lies in, by the nodes' ids, and the fields each class the module
    defines annotates in its body, in order, by the class's name."""
    enclosing: dict[int, int] = {}
    classes: dict[str, list[str]] = {}
    for node in nodes:
        if isinstance(node, ast.ClassDef):
            # The walk reaches an outer class first, so a nested class's nodes are its own.
            enclosing.update((id(inner), id(node)) for inner in ast.walk(node))
            classes[node.name] = [
                item.target.id
                for item in node.body
                if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name)
            ]
    return enclosing, classes


def _fields_filled(fields: Sequence[str], call: ast.Call) -> Iterator[tuple[str, ast.expr]]:
    """Each field of a class a call of it fills, in the order the class annotates them, by position up to the first
    starred argument and by keyword."""
    for field_name, given in zip(fields, call.args, strict=False):
        if isinstance(given, ast.Starred):
            break
        yield field_name, given
    for keyword in call.keywords:
        if keyword.arg is not None and keyword.arg in fields:
            yield keyword.arg, keyword.value


def _top_functions(tree: ast.Module) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    """The functions a module defines at its top level, by name."""
    return {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)}


def _module_outputs(
    modules: Mapping[str, tuple[ast.Module, CallableResolver]],
) -> dict[str, _ProgramOutputs]:
    """Each module's program outputs, each parameter a call in another module fills with output seeded, read again
    until no module seeds another's parameter it had not."""
    stems: dict[str, dict[str, ast.FunctionDef | ast.AsyncFunctionDef]] = {}
    sources: dict[FunctionKey, str] = {}
    for name, (tree, _) in modules.items():
        stem = PurePosixPath(name).stem
        functions = _top_functions(tree)
        stems.setdefault(stem, {}).update(functions)
        for source in module_allowance(tree, OUTPUT_SOURCE_DECLARATION) or {}:
            if source in functions:
                sources[(stem, source)] = "a program"
    seeds: dict[str, dict[tuple[str, str], str]] = {}
    outputs: dict[str, _ProgramOutputs] = {}
    pending = sorted(modules)
    while pending:
        stale: set[str] = set()
        for name in pending:
            tree, resolver = modules[name]
            outputs[name] = _ProgramOutputs(tree, resolver, seeds.get(PurePosixPath(name).stem), sources)
            for stem, function, parameter, program in outputs[name].seeded(stems):
                held = seeds.setdefault(stem, {})
                if (function, parameter) not in held:
                    held[(function, parameter)] = program
                    stale.update(other for other in modules if PurePosixPath(other).stem == stem)
        pending = sorted(stale)
    return outputs


def _source_problems(name: str, tree: ast.Module, outputs: Mapping[str, _ProgramOutputs]) -> list[str]:
    """Each OUTPUT_SOURCES entry of a module that names no function it defines at its top level, or one whose return
    no call in the repository reads, and a declaration that is no dictionary of reasons."""
    if not any(
        isinstance(target, ast.Name) and target.id == OUTPUT_SOURCE_DECLARATION
        for node in tree.body
        if isinstance(node, ast.Assign | ast.AnnAssign)
        for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
    ):
        return []
    declared = module_allowance(tree, OUTPUT_SOURCE_DECLARATION)
    if declared is None:
        return [
            f"{name}: {OUTPUT_SOURCE_DECLARATION} must map each function whose return is a program's output to its "
            "reason"
        ]
    functions = _top_functions(tree)
    stem = PurePosixPath(name).stem
    read = {function for held in outputs.values() for function in held.read}
    logs = outputs[name].files.logs
    problems: list[str] = [
        f"{name}: {OUTPUT_SOURCE_DECLARATION} names {entry}, whose file no read in the module reads as a program's "
        "log; remove the entry"
        for entry in outputs[name].files.unread_logs()
    ]
    for source in sorted(declared):
        if "." in source:
            if source not in logs:
                problems.append(
                    f"{name}: {OUTPUT_SOURCE_DECLARATION} names {source}, which names no parameter of a function the "
                    "module defines at its top level"
                )
        elif source not in functions:
            problems.append(
                f"{name}: {OUTPUT_SOURCE_DECLARATION} names {source}, which the module defines no function by"
            )
        elif source not in outputs[name].read and f"{stem}.{source}" not in read:
            problems.append(
                f"{name}: {OUTPUT_SOURCE_DECLARATION} names {source}, whose return no call reads as a program's "
                "output; remove the entry"
            )
    return problems


def output_split_problems(root: Path, files: list[Path]) -> list[str]:
    """Each split of a program's output at a character other than a line feed, outside text_lines.py and
    git_client.py, that no OUTPUT_SPLIT_ALLOWED entry sanctions, and each OUTPUT_SOURCES entry that names no function
    or one no call reads."""
    claimed = claim_files(root, files)
    if not claimed:
        return [nothing_read("non-test Python module under the claim roots", "output split")]
    problems: list[str] = []
    modules = {
        name: (tree, CallableResolver(tree))
        for _, name, tree in python_trees(claimed, root, problems)
        if name not in OUTPUT_SPLIT_OWNERS
    }
    outputs = _module_outputs(modules)
    for name, (tree, _) in modules.items():
        found = [
            (
                node.lineno,
                scope,
                f"splits the output of {program} where a line feed does not end its line: splitlines() also breaks "
                "at U+0085, U+2028, U+2029, a vertical tab, a form feed, and the file, group, and record separators, "
                "and splitlines() of bytes and text_lines at a lone CR, any of which a name or a path the program "
                "prints can hold; split it with text_lines.program_lines, or git_client.output_lines for git's, or "
                f"state why in {OUTPUT_SPLIT_ALLOWANCE}, as for a document the program carries",
            )
            for node, scope in scoped_nodes(tree.body)
            if isinstance(node, ast.Call) and (program := outputs[name].split(node)) is not None
        ]
        problems += sanctioned_problems(name, tree, OUTPUT_SPLIT_ALLOWANCE, found)
        problems += _source_problems(name, tree, outputs)
    return problems


def _reads_a_file(function: ast.expr) -> bool:
    """Whether a called function's name, the last part of its dotted name, has the word file in it among its words
    split at underscores, as GitClient.file_at and a reader of a file at a commit, as _read_git_file, do."""
    name = (
        function.attr if isinstance(function, ast.Attribute) else function.id if isinstance(function, ast.Name) else ""
    )
    return FILE_WORD in name.lower().split("_")


def _target_names(target: ast.expr) -> list[ast.Name]:
    """Each name an assignment or loop target binds, through a tuple, a list, or a starred name."""
    if isinstance(target, ast.Name):
        return [target]
    if isinstance(target, ast.Starred):
        return _target_names(target.value)
    if isinstance(target, ast.Tuple | ast.List):
        return [name for element in target.elts for name in _target_names(element)]
    return []


# A module that prints a fact line, an upper-case word, a space, and then its fields, as `INVOCATION <invocation>`,
# takes each value it needs from where it built the line, never by splitting the line back into fields: a value that
# holds a space, as a path may, moves every later field. So validation fails on a split(), rsplit(), partition(), or
# rpartition() of a name, bound or unbound as str.split(line), or of a method call's result or a subscript on the name,
# as line.strip().split() and line[4:].split(), inside the branch of an `if` or a conditional expression whose test,
# alone or as an operand of an `and` or an `or` and outside a `not`, calls the name's startswith() with a fact word and
# a space, given as a literal, a tuple of literals, or a name the module's top level binds once to either, and in the
# result, a later `if` clause, or a later `for` clause's iterable of a comprehension one of whose `if` clauses does,
# where the module builds a string that starts with that word and a space: a string literal, or a formatted string whose
# first text does. A tested string, a startswith() argument or a comparison's operand, builds none, nor does a docstring
# or the module's own FACT_SPLIT_ALLOWED value, so neither a test nor an allowance's reason can keep an entry alive. A
# name rebound inside the branch is still read as the tested line. Stated limits, not read: a split after a test that
# guards it by an early `continue`, `return`, or `raise` rather than a branch; a split no startswith() test guards, as
# of a line whose word the split itself reads; a line another module builds; a string whose literal holds the word
# without its space, as " ".join(("WORD", value)) builds; a test or a split of an attribute, as self.line, rather than a
# name; a test through a `match` statement or a `while` loop; a split by re.split() or another function given the line;
# a startswith() argument built by a `+` or a formatted string, as startswith(FACT + " ") or startswith(f"{FACT} "), and
# a line built from a name holding the word, as f"{FACT}{value}"; and a split in the `else` branch of a `not` test, or
# in the test itself, as line.startswith("FACT ") and (parts := line.split()). A split that must stay states why in a
# module-level FACT_SPLIT_ALLOWED = {scope: reason}.
FACT_SPLIT_ALLOWANCE = "FACT_SPLIT_ALLOWED"
# A fact line's word, its letters, digits, and underscores, and the space that ends it, at the start of a string.
FACT_WORD = re.compile(r"([A-Z][A-Z0-9_]*) ")
FIELD_SPLITS = frozenset({"split", "rsplit", "partition", "rpartition"})
FACT_TEST = "startswith"


def _string_constants(node: ast.expr | None, constants: Mapping[str, ast.expr]) -> list[ast.Constant]:
    """Each string literal a startswith() argument tests: itself, a tuple's items, or what a module-level name binds."""
    if isinstance(node, ast.Name) and node.id in constants:
        node = constants[node.id]
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node]
    if isinstance(node, ast.Tuple):
        return [item for item in node.elts if isinstance(item, ast.Constant) and isinstance(item.value, str)]
    return []


def _fact_tests(test: ast.expr, constants: Mapping[str, ast.expr]) -> list[tuple[str, str]]:
    """Each name and fact word a test asserts the name starts with: a startswith() call on a name, alone or as an
    operand of an `and` or an `or`, never under a `not`."""
    if isinstance(test, ast.BoolOp):
        return [found for operand in test.values for found in _fact_tests(operand, constants)]
    if not (
        isinstance(test, ast.Call)
        and isinstance(test.func, ast.Attribute)
        and test.func.attr == FACT_TEST
        and isinstance(test.func.value, ast.Name)
        and test.args
    ):
        return []
    name = test.func.value.id
    return [
        (name, match.group(1))
        for constant in _string_constants(test.args[0], constants)
        if (match := FACT_WORD.match(str(constant.value)))
    ]


def _split_name(call: ast.Call) -> tuple[str, str] | None:
    """The name a split(), rsplit(), partition(), or rpartition() call splits, through a method call's result or a
    subscript on it, with the method, or None for any other call."""
    function = call.func
    if not isinstance(function, ast.Attribute) or function.attr not in FIELD_SPLITS:
        return None
    unbound = isinstance(function.value, ast.Name) and function.value.id == "str"
    receiver: ast.expr | None = (call.args[0] if call.args else None) if unbound else function.value
    while receiver is not None and not isinstance(receiver, ast.Name):
        if isinstance(receiver, ast.Call) and isinstance(receiver.func, ast.Attribute):
            receiver = receiver.func.value
        elif isinstance(receiver, ast.Subscript):
            receiver = receiver.value
        else:
            receiver = None
    return (receiver.id, function.attr) if receiver is not None else None


def _guarded_regions(tree: ast.Module, constants: Mapping[str, ast.expr]) -> Iterator[tuple[list[ast.AST], str, str]]:
    """Each region a startswith() test guards, with the name and the fact word it tests: an `if` statement's body, a
    conditional expression's, and a comprehension's result, `if` clauses, and later `for` clauses' iterables."""
    for node in ast.walk(tree):
        if isinstance(node, ast.If | ast.IfExp):
            region: list[ast.AST] = list(node.body) if isinstance(node, ast.If) else [node.body]
            for name, word in _fact_tests(node.test, constants):
                yield region, name, word
        elif isinstance(node, COMPREHENSIONS):
            results: list[ast.AST] = [node.key, node.value] if isinstance(node, ast.DictComp) else [node.elt]
            for index, generator in enumerate(node.generators):
                later = [later.iter for later in node.generators[index + 1 :]]
                region = [*results, *(test for other in node.generators for test in other.ifs), *later]
                for test in generator.ifs:
                    for name, word in _fact_tests(test, constants):
                        yield region, name, word


def _built_fact_words(tree: ast.Module, constants: Mapping[str, ast.expr]) -> set[str]:
    """The fact word of each string the module builds, a string literal or a formatted string whose first text starts
    with it and a space. A startswith() argument, a comparison's operand, a docstring, and the module's own
    FACT_SPLIT_ALLOWED assignment build none."""
    unread = docstring_ids(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == FACT_TEST:
            unread.update(id(part) for argument in node.args for part in ast.walk(argument))
            unread.update(id(constant) for argument in node.args for constant in _string_constants(argument, constants))
        elif isinstance(node, ast.Compare):
            unread.update(id(part) for operand in (node.left, *node.comparators) for part in ast.walk(operand))
    for value in _module_values(tree).get(FACT_SPLIT_ALLOWANCE, []):
        if value is not None:
            unread.update(id(part) for part in ast.walk(value))
    words: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            # The parts after the first are text inside the string, not its start.
            unread.update(id(part) for part in node.values)
            if id(node) in unread:
                continue
            first = node.values[0] if node.values else None
            text = first.value if isinstance(first, ast.Constant) and isinstance(first.value, str) else ""
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in unread:
            text = node.value
        else:
            continue
        if match := FACT_WORD.match(text):
            words.add(match.group(1))
    return words


def fact_split_problems(root: Path, files: list[Path]) -> list[str]:
    """Each split of a fact line the module builds, read back into fields after a startswith() test of its word, that
    no FACT_SPLIT_ALLOWED entry sanctions."""
    claimed = claim_files(root, files)
    if not claimed:
        return [nothing_read("non-test Python module under the claim roots", "fact split")]
    problems: list[str] = []
    for _, name, tree in python_trees(claimed, root, problems):
        # The value of each name the module's top level binds once, which a startswith() given the name tests.
        constants = {
            bound: values[0] for bound, values in _module_values(tree).items() if len(values) == 1 and values[0]
        }
        built = _built_fact_words(tree, constants)
        if not built:
            problems += sanctioned_problems(name, tree, FACT_SPLIT_ALLOWANCE, [])
            continue
        scopes = {id(node): scope for node, scope in scoped_nodes(tree.body)}
        found: dict[tuple[int, str, str], None] = {}
        for region, tested, word in _guarded_regions(tree, constants):
            if word not in built:
                continue
            for node in (part for top in region for part in ast.walk(top)):
                if isinstance(node, ast.Call) and (split := _split_name(node)) is not None and split[0] == tested:
                    refusal = (
                        f"splits its own {word} line back into fields with {split[1]}() of {tested}: a value that "
                        "holds a space moves every later field; carry each value beside the line where it is built, "
                        f"or state why in {FACT_SPLIT_ALLOWANCE}"
                    )
                    found[(node.lineno, scopes[id(node)], refusal)] = None
        problems += sanctioned_problems(name, tree, FACT_SPLIT_ALLOWANCE, sorted(found))
    return problems


# A GitError whose returncode is None is not one git could not run: git_client raises it, with no exit code, for an
# answer git gave in the wrong shape, such as a rev-parse that printed no object name. Whether git ran and finished is
# GitError.answered, so a handler of a GitError, or a function given one, reads that, never `returncode is None`,
# `returncode in (None, ...)`, `not returncode`, or the returncode read as true, directly, through getattr, or through
# a name bound to it. A read that must stay states why in a module-level GIT_ANSWERED_ALLOWED = {scope: reason}. A
# stated limit: a quoted annotation that does not parse or nests past nesting_depth's TREE_DEPTH_LIMIT is read as
# naming nothing.
GIT_ERROR = "git_client.GitError"
GIT_ANSWERED_ALLOWANCE = "GIT_ANSWERED_ALLOWED"
# The typing forms a parameter's annotation may hold a GitError in beside None.
GIT_ERROR_WRAPPERS = ("typing.Optional", "typing.Union")


def _annotates_git_error(annotation: ast.expr | None, aliases: dict[str, str]) -> bool:
    """Whether a parameter's annotation is GitError, alone, beside None as `GitError | None`, `Optional[GitError]`, or
    `Union[GitError, None]`, or any of these in quotes."""
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        try:
            annotation = python_reader.parse_expression(annotation.value).body
        except python_reader.CONTENT_ERRORS:
            return False
    if isinstance(annotation, ast.BinOp) and isinstance(annotation.op, ast.BitOr):
        return _annotates_git_error(annotation.left, aliases) or _annotates_git_error(annotation.right, aliases)
    if isinstance(annotation, ast.Subscript) and any(
        resolves_to(qualified_name(annotation.value, aliases), wrapper) for wrapper in GIT_ERROR_WRAPPERS
    ):
        members = annotation.slice.elts if isinstance(annotation.slice, ast.Tuple) else [annotation.slice]
        return any(_annotates_git_error(member, aliases) for member in members)
    return annotation is not None and resolves_to(qualified_name(annotation, aliases), GIT_ERROR)


def _git_error_bodies(tree: ast.Module, aliases: dict[str, str]) -> Iterator[tuple[set[str], list[ast.stmt]]]:
    """Each body that holds a GitError, with the names it holds it by: an `except` clause that catches one, alone or
    among others, or a function, async or not, given one as a parameter of any kind its annotation names."""
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler) and node.name is not None:
            kinds = node.type.elts if isinstance(node.type, ast.Tuple) else [node.type] if node.type else []
            if any(resolves_to(qualified_name(kind, aliases), GIT_ERROR) for kind in kinds):
                yield {node.name}, node.body
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            parameters = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
            names = {argument.arg for argument in parameters if _annotates_git_error(argument.annotation, aliases)}
            if names:
                yield names, node.body


def _returncode_names(body: list[ast.stmt], errors: set[str], aliases: dict[str, str]) -> set[str]:
    """The names a body binds to a GitError's returncode, by an assignment, an annotated assignment, or an assignment
    expression, of the returncode or of a name an earlier statement bound to it."""
    bound: set[str] = set()
    targets: list[ast.expr]
    value: ast.expr | None
    for statement in body:
        for node in ast.walk(statement):
            if isinstance(node, ast.Assign):
                targets, value = node.targets, node.value
            elif isinstance(node, ast.AnnAssign | ast.NamedExpr):
                targets, value = [node.target], node.value
            else:
                continue
            if _returncode_read(value, errors, bound, aliases) is not None:
                bound |= {target.id for target in targets if isinstance(target, ast.Name)}
    return bound


def _returncode_read(
    value: ast.expr | None, errors: set[str], bound: set[str], aliases: dict[str, str]
) -> ast.expr | None:
    """The node that reads a GitError's returncode, when `value` is one: `error.returncode`, a lookup of it by the
    name as a constant in any form literal_lookups reads, as getattr(error, "returncode"), with a default or not, or
    vars(error)["returncode"], a name bound to it, or an assignment expression of any of these."""
    if isinstance(value, ast.NamedExpr):
        return _returncode_read(value.value, errors, bound, aliases)
    if isinstance(value, ast.Name) and value.id in bound:
        return value
    if isinstance(value, ast.Attribute):
        held = value.value
        return value if value.attr == "returncode" and isinstance(held, ast.Name) and held.id in errors else None
    if value is not None and any(
        lookup.alone
        and literal == "returncode"
        and isinstance(lookup.receiver, ast.Name)
        and lookup.receiver.id in errors
        for lookup, literal in literal_lookups(value, lambda function: [qualified_name(function, aliases)])
    ):
        return value
    return None


def _truth_tested(body: list[ast.stmt]) -> Iterator[ast.expr]:
    """Each expression a body reads as true or false: the test of an `if`, a `while`, an `assert`, a conditional
    expression, a comprehension's filter, or a `case` guard, the operand of `not`, the one argument of `bool()`, every
    operand of an `and` or an `or` that is one of these, and every operand of an `and` or an `or` but its last."""

    def operands(value: ast.expr) -> Iterator[ast.expr]:
        yield value
        if isinstance(value, ast.BoolOp):
            for operand in value.values:
                yield from operands(operand)

    for statement in body:
        for node in ast.walk(statement):
            tests: list[ast.expr] = []
            if isinstance(node, ast.If | ast.While | ast.IfExp | ast.Assert):
                tests.append(node.test)
            elif isinstance(node, ast.match_case) and node.guard is not None:
                tests.append(node.guard)
            elif isinstance(node, ast.comprehension):
                tests += node.ifs
            elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
                tests.append(node.operand)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "bool":
                tests += node.args[:1]
            elif isinstance(node, ast.BoolOp):
                tests += node.values[:-1]
            for test in tests:
                yield from operands(test)


def _none_returncode_reads(tree: ast.Module, aliases: dict[str, str]) -> set[int]:
    """The reads, by id, of a GitError's returncode that take no exit code for git not running: one set beside None in
    a comparison or by a `match` one of whose cases holds a `None` pattern, or read as true or false, inside the body of
    an `except` clause or a function that holds the error."""
    found: set[int] = set()
    for errors, body in _git_error_bodies(tree, aliases):
        bound = _returncode_names(body, errors, aliases)
        for statement in body:
            for compared in ast.walk(statement):
                if isinstance(compared, ast.Compare):
                    found |= _returncode_beside_none(compared, errors, bound, aliases)
                elif (
                    isinstance(compared, ast.Match)
                    and (read := _returncode_read(compared.subject, errors, bound, aliases)) is not None
                    and any(
                        isinstance(pattern, ast.MatchSingleton) and pattern.value is None
                        for case in compared.cases
                        for pattern in ast.walk(case.pattern)
                    )
                ):
                    found.add(id(read))
        for test in _truth_tested(body):
            if (read := _returncode_read(test, errors, bound, aliases)) is not None:
                found.add(id(read))
    return found


def _returncode_beside_none(node: ast.Compare, errors: set[str], bound: set[str], aliases: dict[str, str]) -> set[int]:
    """The reads, by id, of a GitError's returncode that a comparison sets beside None, as a side or as a member of a
    literal tuple, list, or set it tests membership in."""
    sides = [node.left, *node.comparators]
    reads = {id(read) for side in sides if (read := _returncode_read(side, errors, bound, aliases)) is not None}

    def none(value: ast.expr) -> bool:
        if isinstance(value, ast.Tuple | ast.List | ast.Set):
            return any(map(none, value.elts))
        return isinstance(value, ast.Constant) and value.value is None

    return reads if any(map(none, sides)) else set()


def git_answered_problems(root: Path, files: list[Path]) -> list[str]:
    """Each read of a GitError's returncode that takes no exit code for git not running, outside git_client.py, that
    no GIT_ANSWERED_ALLOWED entry sanctions."""
    claimed = claim_files(root, files)
    if not claimed:
        return [nothing_read("non-test Python module under the claim roots", "git answered")]
    problems: list[str] = []
    for _, name, tree in python_trees(claimed, root, problems):
        if name == GIT_STATUS_OWNER:
            continue
        reads = _none_returncode_reads(tree, import_aliases(tree))
        found = [
            (
                node.lineno,
                scope,
                "reads a GitError's returncode is None as git not running, though git_client raises one without an "
                f"exit code for an answer in the wrong shape; read GitError.answered, or state why in "
                f"{GIT_ANSWERED_ALLOWANCE}",
            )
            for node, scope in scoped_nodes(tree.body)
            if isinstance(node, ast.expr) and id(node) in reads
        ]
        problems += sanctioned_problems(name, tree, GIT_ANSWERED_ALLOWANCE, found)
    return problems


# A time limit read with type=float accepts nan, inf, zero, and a negative number, and one read with type=int accepts
# zero and a negative number, and none of them is a limit, so an option that names a time takes ejryan89-skill-core's
# seconds_option.positive_seconds as its type. Any other states why in a module-level
# TIME_OPTION_ALLOWED = {scope: reason}.
TIME_OPTION_ALLOWANCE = "TIME_OPTION_ALLOWED"
# The words, split from an option string, dest, or metavar at each hyphen, underscore, or space, that name a time: a
# limit's own words and its units. A bare "limit" or "min" names a count or a minimum as often as a time, and a "day",
# "week", or "month" a calendar span rather than a wait, so none of them is one; "--time-limit" is one by "time".
TIME_WORDS = frozenset(
    {
        "time",
        "timeout",
        "timeouts",
        "deadline",
        "wait",
        "delay",
        "interval",
        "ttl",
        "duration",
        "sleep",
        "backoff",
        "seconds",
        "second",
        "secs",
        "sec",
        "ms",
        "msec",
        "msecs",
        "millis",
        "millisecond",
        "milliseconds",
        "usec",
        "usecs",
        "microsecond",
        "microseconds",
        "minutes",
        "minute",
        "mins",
        "hours",
        "hour",
        "hrs",
    }
)
# What each type that reads a time option as no limit accepts that is none.
UNBOUNDED_TIME_TYPES = {"float": "nan, inf, 0, and a negative number", "int": "0 and a negative number"}


# The time words long enough to name a time inside a word written together, as `--sleeptime` and `--waitseconds` do,
# where a short unit such as "ms" or "sec" would match inside unrelated words.
TIME_WORD_STEMS = tuple(sorted((word for word in TIME_WORDS if len(word) >= 4), key=len, reverse=True))
# The words that start or end with a time word but name no time limit, as `--times` counts repetitions.
UNTIMED_COMPOUNDS = frozenset({"times", "timestamp", "timestamps", "timezone", "timezones", "runtime", "runtimes"})


def _time_words(text: str) -> set[str]:
    """The words of an option string, dest, or metavar, split at each hyphen, underscore, space, and lower-to-upper
    case change, lowered, with each word written together that starts or ends with a time word, as `sleeptime`,
    counted as that time word too."""
    words = {word.lower() for word in re.split(r"[-_\s]+|(?<=[a-z0-9])(?=[A-Z])", text) if word}
    for word in words - TIME_WORDS - UNTIMED_COMPOUNDS:
        words |= {stem for stem in TIME_WORD_STEMS if word.startswith(stem) or word.endswith(stem)}
    return words


def _unbounded_time_option(call: ast.Call, resolver: CallableResolver) -> tuple[str, str] | None:
    """The name of the time an add_argument call may read with type=float or type=int, among its option strings, dest,
    and metavar, with that type, or None when it reads no time so. The call is read each way it may run, through a
    name, a getattr, a functools.partial, and a `**` literal (resolved_calls), and any one that does is enough."""
    for read in resolved_calls(call, resolver):
        if read.attribute != "add_argument":
            continue
        kinds = {
            reference.name
            for given in read.keywords.get("type", [])
            for reference in resolved_references(given, resolver)
        }
        kind = next((name for name in UNBOUNDED_TIME_TYPES if name in kinds), None)
        if kind is None:
            continue
        names = [*read.args, *read.keywords.get("dest", []), *read.keywords.get("metavar", [])]
        for name in names:
            if isinstance(name, ast.Constant) and isinstance(name.value, str) and TIME_WORDS & _time_words(name.value):
                return name.value, kind
    return None


def time_option_problems(root: Path, files: list[Path]) -> list[str]:
    """Each add_argument that reads an option naming a time with type=float or type=int, which no TIME_OPTION_ALLOWED
    entry sanctions."""
    claimed = claim_files(root, files)
    if not claimed:
        return [nothing_read("non-test Python module under the claim roots", "time option")]
    problems: list[str] = []
    for _, name, tree in python_trees(claimed, root, problems):
        resolver = CallableResolver(tree)
        found = [
            (
                node.lineno,
                scope,
                f"reads {option} with type={kind}, which accepts {UNBOUNDED_TIME_TYPES[kind]}; use "
                f"ejryan89-skill-core's seconds_option.positive_seconds, or state why in {TIME_OPTION_ALLOWANCE}",
            )
            for node, scope in scoped_nodes(tree.body)
            if isinstance(node, ast.Call) and (read := _unbounded_time_option(node, resolver))
            for option, kind in [read]
        ]
        problems += sanctioned_problems(name, tree, TIME_OPTION_ALLOWANCE, found)
    return problems


# A caller catches the whole error family a shared reader raises on content. Each ejryan89-skill-core module that
# exports CONTENT_ERRORS, what its readers raise on bad content, names those readers in CONTENT_READERS, and
# core_reader_families names each reader of either core whose family is a class of its own, as review_io's read_json
# raises PersistenceError. A handler around a call of one, directly or through a repository function that lets part
# of the family escape, that catches part of the family or the call's OSError catches all of it, or the scope states
# why in a module-level CONTENT_ERRORS_ALLOWED = {scope: reason}; a function the allowance names lets no family
# escape, for one that cannot meet bad content. A stated limit: a module tuple that names another tuple more than once
# is read once per mention, so tuples nested that way many levels deep cost exponentially.
CONTENT_ERRORS = "CONTENT_ERRORS"
CONTENT_READERS = "CONTENT_READERS"
CONTENT_ERRORS_ALLOWANCE = "CONTENT_ERRORS_ALLOWED"
SKILL_CORE_SCRIPTS = "skills/ejryan89-skill-core/scripts"
READER_ROOTS = (SKILL_CORE_SCRIPTS, "skills/ejryan89-code-review-core/scripts")
CONTENT_POLICY = "tests/validation/python_checks.py"
SUPPRESS = "contextlib.suppress"
# A class the policy compares: a repository class by its qualified name, or a standard-library class itself.
ClassKey = str | type


def _module_name(root: Path, path: Path) -> str:
    """The name a module is imported by: a package's as dotted from the root, every other script by its file name."""
    relative = path.relative_to(root)
    if relative.parts[0] in ("deployer", "tools") and len(relative.parts) == 2:
        return relative.parts[0] if relative.stem == "__init__" else f"{relative.parts[0]}.{relative.stem}"
    return relative.stem


def _content_aliases(tree: ast.Module, module: str) -> dict[str, str]:
    """import_aliases, with what a package module's relative imports bind, each name the module defines itself, a
    lambda its top level binds among them, and each name its top level binds once to another name or an attribute, as
    `READ = json_reader.read_file` does, which stands for what that one does."""
    aliases = {
        node.name: f"{module}.{node.name}"
        for node in _top_level(tree.body)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
    }
    aliases |= {name: f"{module}.{name}" for name in [*_module_tuples(tree), *_module_lambdas(tree)]}
    aliases |= relative_import_aliases(tree, module.rpartition(".")[0])
    aliases |= import_aliases(tree)
    bound = [_module_binding(node) for node in _top_level(tree.body)]
    counts = Counter(name for name, _ in filter(None, bound))
    for name, value in filter(None, bound):
        if counts[name] == 1 and (target := qualified_name(value, aliases)):
            aliases[name] = target
    return aliases


def _module_binding(node: ast.stmt) -> tuple[str, ast.expr] | None:
    """The name a top-level statement binds to a name or an attribute, with that value, or None."""
    if (
        isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(target := node.targets[0], ast.Name)
        and isinstance(node.value, ast.Name | ast.Attribute)
    ):
        return target.id, node.value
    return None


def _module_lambdas(tree: ast.Module) -> dict[str, ast.Lambda]:
    """Each top-level name assigned a lambda, which a call of the name runs as a function."""
    return {
        target.id: node.value
        for node in _top_level(tree.body)
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Lambda)
        for target in node.targets
        if isinstance(target, ast.Name)
    }


def _module_values(tree: ast.Module) -> dict[str, list[ast.expr | None]]:
    """Each value the module's top level binds each name to, by an assignment or an annotated one, at any depth of
    its blocks; None for any other binding, as an import or a loop's target."""
    found: dict[str, list[ast.expr | None]] = {}
    for node in _top_level(tree.body):
        targets = (
            node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        )
        valued = {target.id for target in targets if isinstance(target, ast.Name)}
        for name, _ in _top_level_bindings(node):
            value = node.value if name in valued and isinstance(node, (ast.Assign, ast.AnnAssign)) else None
            found.setdefault(name, []).append(value)
    return found


def _module_tuples(tree: ast.Module) -> dict[str, ast.Tuple]:
    """Each module-level name assigned a literal tuple, such as a family of exception classes."""
    found: dict[str, ast.Tuple] = {}
    for node in _top_level(tree.body):
        target: ast.expr
        value: ast.expr | None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign):
            target, value = node.target, node.value
        else:
            continue
        if isinstance(target, ast.Name) and isinstance(value, ast.Tuple):
            found[target.id] = value
    return found


def _content_readers(tree: ast.Module) -> list[str] | None:
    """The function names a module's CONTENT_READERS tuple holds, or None when it is no tuple of names."""
    value = _module_tuples(tree).get(CONTENT_READERS)
    if value is None:
        return None
    names = [item.value for item in value.elts if isinstance(item, ast.Constant) and isinstance(item.value, str)]
    return names if len(names) == len(value.elts) else None


def core_reader_families() -> dict[str, str]:
    """Each reader of either core whose family on content is a class, or a tuple of classes, of its own rather than
    its module's CONTENT_ERRORS, by the name it is imported as, with that family's: review_io's read_json turns what it
    cannot read as JSON, a file past its size limit included, into PersistenceError. The table is this policy's alone,
    so it is kept here rather than in the core module every review suite imports."""
    return {"review_io.read_json": "review_io.PersistenceError"}


def _defined_functions(tree: ast.Module) -> set[str]:
    """The name of each function a module's top level defines."""
    return {node.name for node in _top_level(tree.body) if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)}


def _standard_class(qualified: str) -> type | None:
    """The built-in or standard-library class a qualified name stands for, or None."""
    module, _, attribute = qualified.rpartition(".")
    if not module:
        found = getattr(builtins, qualified, None)
        return found if isinstance(found, type) else None
    top = module.split(".")[0]
    if top not in sys.stdlib_module_names:
        return None
    try:
        found = getattr(importlib.import_module(module), attribute, None)
    except ImportError:
        return None
    return found if isinstance(found, type) else None


RepositoryFunctions = dict[str, tuple[str, str, Sequence[ast.AST]]]


def _repository_functions(
    trees: dict[str, tuple[str, ast.Module]],
) -> tuple[RepositoryFunctions, dict[str, dict[str, list[str]]]]:
    """Each repository function a call may run, by its qualified name, with its module, the scope an allowance names
    it by, and its body: a module-level function, a lambda the top level binds, and a class's method. And each method
    name a module's classes define, with the methods by that name, which a call of the name on any receiver may run,
    since the reader cannot tell which object a receiver is."""
    functions: RepositoryFunctions = {}
    methods: dict[str, dict[str, list[str]]] = {}
    for module, (_, tree) in trees.items():
        for node in _top_level(tree.body):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                functions[f"{module}.{node.name}"] = (module, node.name, node.body)
            elif isinstance(node, ast.ClassDef):
                for method in node.body:
                    if isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef):
                        scope = f"{node.name}.{method.name}"
                        functions[f"{module}.{scope}"] = (module, scope, method.body)
                        methods.setdefault(module, {}).setdefault(method.name, []).append(f"{module}.{scope}")
        for name, function in _module_lambdas(tree).items():
            functions[f"{module}.{name}"] = (module, name, [function.body])
    return functions, methods


class _ContentModel:
    """The repository's modules as the content-errors policy reads them: its classes, its tuples of classes, its
    module-level functions, and each skill-core reader's family."""

    def __init__(self, root: Path, files: list[Path], problems: list[str], families: Mapping[str, str]) -> None:
        self.trees: dict[str, tuple[str, ast.Module]] = {}
        self.aliases: dict[str, dict[str, str]] = {}
        for path, name, tree in python_trees(claim_files(root, files), root, problems):
            module = _module_name(root, path)
            if module in self.trees:
                # A module the model held under the same name would go unread, so the claim would not reach it.
                problems.append(
                    f"{name}: {self.trees[module][0]} is imported as {module} too, so the content-errors policy, "
                    "which reads modules by the name they are imported as, cannot read both; rename one"
                )
                continue
            self.trees[module] = (name, tree)
            self.aliases[module] = _content_aliases(tree, module)
        self.bases = {
            f"{module}.{node.name}": [qualified_name(base, self.aliases[module]) for base in node.bases]
            for module, (_, tree) in self.trees.items()
            for node in _top_level(tree.body)
            if isinstance(node, ast.ClassDef)
        }
        self.tuples = {
            f"{module}.{name}": (module, value)
            for module, (_, tree) in self.trees.items()
            for name, value in _module_tuples(tree).items()
        }
        self.functions, self.methods = _repository_functions(self.trees)
        self.families: dict[str, dict[ClassKey, str]] = {}
        for module, (name, tree) in self.trees.items():
            if posix_within(name, SKILL_CORE_SCRIPTS) and f"{module}.{CONTENT_ERRORS}" in self.tuples:
                self.read_content_errors(module, name, tree, problems)
        for reader, family in families.items():
            self.read_content_family(reader, family, problems)
        if not self.families:
            # With no reader every handler passes, which would hold nothing; say so instead.
            problems.append(
                f"{SKILL_CORE_SCRIPTS} names no reader in a {CONTENT_READERS} beside its {CONTENT_ERRORS}, so the "
                "content-errors policy could check no handler"
            )
        self._ancestors: dict[ClassKey, frozenset[ClassKey]] = {}

    def read_content_errors(self, module: str, name: str, tree: ast.Module, problems: list[str]) -> None:
        """Give each reader a skill-core module names in its CONTENT_READERS the family its CONTENT_ERRORS names."""
        family = self.classes(f"{module}.{CONTENT_ERRORS}")
        if not family:
            problems.append(f"{name}: {CONTENT_ERRORS} must be a tuple of exception classes its imports name")
            return
        readers = _content_readers(tree)
        if readers is None or not readers or not set(readers) <= _defined_functions(tree):
            problems.append(
                f"{name}: {CONTENT_READERS} must be a tuple naming each function the module defines that raises "
                f"its {CONTENT_ERRORS} on content"
            )
            return
        for reader in readers:
            self.families[f"{module}.{reader}"] = dict.fromkeys(family, f"{module}.{CONTENT_ERRORS}")

    def read_content_family(self, reader: str, family: str, problems: list[str]) -> None:
        """Give a reader core_reader_families names the class, or the tuple of classes, it names for it."""
        module = reader.rpartition(".")[0]
        classes = self.classes(family)
        place = self.trees[module][0] if module in self.trees else ""
        if reader not in self.functions or not any(posix_within(place, root) for root in READER_ROOTS) or not classes:
            problems.append(
                f"{CONTENT_POLICY}: core_reader_families names {reader} with {family}, but each must name a "
                "module-level function of either core and the class, or the tuple of classes, it raises"
            )
            return
        if reader in self.families:
            # Its module's CONTENT_READERS gave it that module's CONTENT_ERRORS, which this entry would replace, so a
            # handler catching this family but part of that one would pass.
            problems.append(
                f"{CONTENT_POLICY}: core_reader_families names {reader}, which its module's {CONTENT_READERS} "
                f"already gives that module's {CONTENT_ERRORS}; name it in one of the two"
            )
            return
        self.families[reader] = dict.fromkeys(classes, family)

    def ancestors(self, key: ClassKey) -> frozenset[ClassKey]:
        """A class and every class it derives from, as far as the repository and the standard library name them."""
        if key not in self._ancestors:
            found: set[ClassKey] = set(key.__mro__) if isinstance(key, type) else {key}
            for base in [] if isinstance(key, type) else self.bases.get(key, []):
                resolved = base if base in self.bases else _standard_class(base)
                if resolved is not None:
                    found |= self.ancestors(resolved)
            self._ancestors[key] = frozenset(found)
        return self._ancestors[key]

    def classes(self, qualified: str, depth: int = 0) -> list[ClassKey] | None:
        """The classes a qualified name stands for: a class, or each class a tuple of them holds; None for a name it
        cannot resolve."""
        if qualified in self.bases:
            return [qualified]
        if qualified in self.tuples and depth < len(self.tuples):
            module, value = self.tuples[qualified]
            return self.expression_classes(value, module, depth + 1)
        standard = _standard_class(qualified)
        return None if standard is None else [standard]

    def expression_classes(self, node: ast.expr | None, module: str, depth: int = 0) -> list[ClassKey] | None:
        """The classes an except clause or suppress argument names, through the module's imports, or None."""
        if node is None:
            return [BaseException]
        if isinstance(node, ast.Tuple):
            found: list[ClassKey] = []
            for element in node.elts:
                classes = self.expression_classes(
                    element.value if isinstance(element, ast.Starred) else element, module, depth
                )
                if classes is None:
                    return None
                found += classes
            return found
        qualified = qualified_name(node, self.aliases[module])
        return self.classes(qualified, depth) if qualified else None

    def callees(self, call: ast.Call, module: str) -> list[str]:
        """The reader or repository function a call names, by its qualified name, or for a method call on a receiver
        the policy cannot resolve, each method of the module's classes by that name; none for any other call."""
        qualified = qualified_name(call.func, self.aliases[module])
        if qualified in self.families or qualified in self.functions:
            return [qualified]
        if isinstance(call.func, ast.Attribute):
            return list(self.methods.get(module, {}).get(call.func.attr, []))
        return []


def class_text(key: ClassKey) -> str:
    """A class as a finding names it: a repository class by its qualified name, a built-in one bare."""
    if isinstance(key, str):
        return key
    return key.__qualname__ if key.__module__ == "builtins" else f"{key.__module__}.{key.__qualname__}"


@dataclass(frozen=True)
class _Guard:
    """A handler, an except clause's or a suppress's, by its line and the classes it catches, None for one the policy
    cannot resolve, around what its body calls; what its handlers and other blocks call runs outside it."""

    line: int
    caught: tuple[ClassKey, ...] | None
    inner: tuple[_Guard | str, ...]


class _ContentEscapes:
    """What each repository function lets escape of the readers' families, and each handler that misses part of one.
    Each function is read once into the readers and functions it calls and the handlers around them, its shape, and
    what escapes is then derived from the shapes until no function's escapes grow."""

    def __init__(self, model: _ContentModel) -> None:
        self.model = model
        self.allowed = {
            module: module_allowance(tree, CONTENT_ERRORS_ALLOWANCE) or {} for module, (_, tree) in model.trees.items()
        }
        # Every function and method of each module, by the scope scoped_nodes names it, with its shape.
        self.scoped = {
            module: [
                (scope, node, self.shape(node.body, module))
                for node, scope in scoped_nodes(tree.body)
                if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
            ]
            for module, (_, tree) in model.trees.items()
        }
        # Every function a call may run, a top-level lambda's included, with its shape.
        self.shapes = {qualified: self.shape(body, module) for qualified, (module, _, body) in model.functions.items()}
        self.escapes: dict[str, dict[ClassKey, str]] = {qualified: {} for qualified in model.functions}
        changed = True
        while changed:
            changed = False
            for qualified, (module, scope, _) in model.functions.items():
                found = {} if scope in self.allowed[module] else self.escaping(self.shapes[qualified], None, "")
                if found != self.escapes[qualified]:
                    self.escapes[qualified], changed = found, True

    def shape(self, body: Sequence[ast.AST], module: str) -> tuple[_Guard | str, ...]:
        """The calls of readers and repository functions in `body`, outside any nested definition, and the handlers
        around them, as `escaping` reads them."""
        found: list[_Guard | str] = []
        pending = list(body)
        while pending:
            node = pending.pop()
            if isinstance(node, ast.Try | ast.TryStar | ast.With | ast.AsyncWith):
                found += self.guard_shape(node, module)
                continue
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda | ast.ClassDef):
                continue
            if isinstance(node, ast.Call):
                found += self.model.callees(node, module)
            pending += ast.iter_child_nodes(node)
        return tuple(found)

    def guard_shape(self, node: ast.Try | ast.TryStar | ast.With | ast.AsyncWith, module: str) -> list[_Guard | str]:
        """The shape of a try statement or a with statement, whose suppress, if it enters one, is a handler."""
        if isinstance(node, ast.Try | ast.TryStar):
            inner = self.shape(node.body, module)
            outside = self.shape([*(s for h in node.handlers for s in h.body), *node.orelse, *node.finalbody], module)
            if not node.handlers:
                return [*inner, *outside]
            caught: list[ClassKey] | None = []
            for handler in node.handlers:
                classes = self.model.expression_classes(handler.type, module)
                reraised = len(handler.body) == 1 and isinstance(handler.body[0], ast.Raise) and not handler.body[0].exc
                if classes is None or caught is None:
                    caught = None
                elif not reraised:
                    caught += classes
            if not inner:
                return list(outside)
            return [_Guard(node.lineno, None if caught is None else tuple(caught), inner), *outside]
        entered = self.shape([item.context_expr for item in node.items], module)
        suppressed: list[ClassKey] | None = []
        for item in node.items:
            call = item.context_expr
            if isinstance(call, ast.Call) and qualified_name(call.func, self.model.aliases[module]) == SUPPRESS:
                classes = self.model.expression_classes(ast.Tuple(elts=list(call.args)), module)
                suppressed = None if classes is None or suppressed is None else suppressed + classes
        inner = self.shape(node.body, module)
        if suppressed == [] or not inner:
            return [*entered, *inner]
        return [*entered, _Guard(node.lineno, None if suppressed is None else tuple(suppressed), inner)]

    def handled(self, caught: tuple[ClassKey, ...] | None, inner: dict[ClassKey, str]) -> dict[ClassKey, str]:
        """The members of `inner` no class of `caught` catches; an unresolved handler is taken to catch them all."""
        if caught is None:
            return {}
        return {key: origin for key, origin in inner.items() if not set(caught) & self.model.ancestors(key)}

    def touches(self, caught: tuple[ClassKey, ...], inner: dict[ClassKey, str]) -> bool:
        """Whether a handler names part of a family that escapes into it, or the reader's OSError."""
        return any(
            OSError in self.model.ancestors(handler)
            or any(handler in self.model.ancestors(key) or key in self.model.ancestors(handler) for key in inner)
            for handler in caught
        )

    def escaping(
        self, shape: tuple[_Guard | str, ...], sites: list[tuple[int, str, str]] | None, scope: str
    ) -> dict[ClassKey, str]:
        """What escapes a shape, recording in `sites` each handler that catches part of a family or the OSError of a
        reader whose family it misses."""
        found: dict[ClassKey, str] = {}
        for item in shape:
            if isinstance(item, str):
                found |= self.model.families.get(item) or self.escapes.get(item, {})
                continue
            inner = self.escaping(item.inner, sites, scope)
            left = self.handled(item.caught, inner)
            if sites is not None and item.caught is not None and left and self.touches(item.caught, inner):
                missing = ", ".join(sorted(class_text(key) for key in left))
                families = ", ".join(sorted(set(left.values())))
                sites.append(
                    (
                        item.line,
                        scope,
                        f"catches part of what a reader it calls raises, or its OSError, but not {missing}; catch the "
                        f"whole family, {families}, or state why in {CONTENT_ERRORS_ALLOWANCE}",
                    )
                )
            found |= left
        return found


# The standard-library calls that recurse in Python once per level of the text or value they are given, so nesting
# past the interpreter's recursion limit ends them in a RecursionError on every version: tomllib's parser, `re`'s
# compile of a pattern's nested groups, which each function taking a pattern makes, `copy.deepcopy`, `pprint`'s
# formatters, and `ast`'s walks of a tree, `ast.literal_eval`'s conversion among them. A reader
# of either core bounds its own nesting and raises its family instead, so a handler naming RecursionError around such
# a reader alone catches nothing. The list is closed for a call an import resolves: any other such call is read as
# one that does not recurse, and a scope that holds one that does states it in CONTENT_ERRORS_ALLOWED.
RECURSIVE_CALLS = frozenset(
    {
        "ast.dump",
        "ast.literal_eval",
        "ast.unparse",
        "copy.deepcopy",
        "pprint.pformat",
        "pprint.pprint",
        "re.compile",
        "re.findall",
        "re.finditer",
        "re.fullmatch",
        "re.match",
        "re.search",
        "re.split",
        "re.sub",
        "re.subn",
        "tomllib.load",
        "tomllib.loads",
    }
)
# The standard-library calls that recurse in C once per level of the value they write or the text they read: the json
# module's reader and writer, pickle, marshal, the repr of a container, and the parser and compiler behind `ast.parse`,
# `compile`, `eval`, and `exec`. The interpreter's recursion limit is not what stops them, and from Python 3.14 the
# stack is, so the depth at which one stops, and with what, varies by version and platform: Python 3.15's json.dumps
# writes a list nested 100,000 deep that 3.12 refuses, and its compiler stops a sum of 100,000 terms with a
# RecursionError however high the limit is set. A
# handler naming RecursionError around one is therefore no bound on its depth, and one whose only call that recurses
# is such a call is refused unless its function also judges the depth with nesting_depth.nests_past, which measures a
# value before a writer is given it or after a reader gives it, the same on every version, as
# json_writer.nests_too_deep, json_reader.loads, and python_reader's readers do. Depth is judged per function, not
# per value: a function that calls nests_past on any value, directly or through a repository function such as
# json_reader's or json_writer's, passes every handler of a call in C it holds. A call in C reached through an
# instance method, as json.JSONEncoder().encode, json.JSONDecoder().raw_decode, or pickle.Pickler(file).dump reach
# one, or through str(), format(), print(), or a formatted string of a container, is not read as one.
C_RECURSIVE_CALLS = frozenset(
    {
        "ast.parse",
        "compile",
        "eval",
        "exec",
        "json.dump",
        "json.dumps",
        "json.load",
        "json.loads",
        "marshal.dump",
        "marshal.dumps",
        "marshal.load",
        "marshal.loads",
        "pickle.dump",
        "pickle.dumps",
        "pickle.load",
        "pickle.loads",
        "repr",
    }
)
# The one check of a value's depth that holds on every version, by its qualified name.
DEPTH_JUDGE = "nesting_depth.nests_past"
# The methods of text, bytes, a path, a file, a mapping, a list, or a set that never recurse into what they hold, the
# encode and the reads and writes of a file among them; decode is not one, since json.JSONDecoder's parses. A method
# called on a receiver no import resolves, such as a parameter or a value a call returned, is read as a callable the
# policy cannot read unless it names one of these, since the receiver may be a parser.
PLAIN_METHODS = frozenset(
    {
        "add",
        "append",
        "as_posix",
        "casefold",
        "close",
        "count",
        "encode",
        "endswith",
        "exists",
        "extend",
        "find",
        "flush",
        "get",
        "is_dir",
        "is_file",
        "items",
        "join",
        "joinpath",
        "keys",
        "lower",
        "lstrip",
        "open",
        "partition",
        "pop",
        "read",
        "read_bytes",
        "read_text",
        "relative_to",
        "removeprefix",
        "removesuffix",
        "replace",
        "rfind",
        "rpartition",
        "rsplit",
        "rstrip",
        "setdefault",
        "split",
        "splitlines",
        "startswith",
        "stat",
        "strip",
        "unlink",
        "upper",
        "values",
        "write",
        "write_bytes",
        "write_text",
    }
)
UNREAD_CALL = "<a call the policy cannot read>"
C_CALL = "<a call that recurses in C>"
JUDGED = "<a check of a value's depth>"


def _closure(calls: Mapping[str, set[str]], marker: str, excluded: frozenset[str] = frozenset()) -> frozenset[str]:
    """Each function whose calls hold `marker`, or a function already found, however many calls away, leaving out
    `excluded`."""
    found = {qualified for qualified, called in calls.items() if marker in called} - excluded
    # Each pass that changes the set adds a function, so there are never more passes than functions.
    for _ in calls:
        grown = {qualified for qualified, called in calls.items() if called & found} - excluded
        if grown <= found:
            break
        found |= grown
    return frozenset(found)


class _Recursion:
    """Which repository functions may end in a RecursionError, and each handler naming RecursionError that holds no
    bound. A function may when it calls one of RECURSIVE_CALLS, a callable the policy cannot read, such as a parameter
    or a method other than PLAIN_METHODS of a value no import resolves, itself, or another function that may; a reader
    with a family raises that family alone. A function judges the depth when it calls DEPTH_JUDGE, or a function that
    does, and one that does neither but calls one of C_RECURSIVE_CALLS, or a function that does, may end in one at a
    depth that varies by version."""

    def __init__(self, model: _ContentModel, escapes: _ContentEscapes) -> None:
        self.model = model
        self.escapes = escapes
        calls = {qualified: self.calls(body, module) for qualified, (module, _, body) in model.functions.items()}
        unread = {qualified: called for qualified, called in calls.items() if qualified not in model.families}
        self.recursing = _closure(
            {
                qualified: called | ({UNREAD_CALL} if qualified in called else set())
                for qualified, called in unread.items()
            },
            UNREAD_CALL,
        )
        self.judging = _closure(calls, JUDGED)
        # A function that judges the depth before or after its call in C bounds it, so a call of it holds no such call.
        self.c_recursing = _closure(unread, C_CALL, self.recursing | self.judging)

    def calls(self, body: Sequence[ast.AST], module: str) -> set[str]:
        """The repository functions and readers `body` calls outside any nested definition, with UNREAD_CALL for one
        of RECURSIVE_CALLS or a callable the policy cannot read, C_CALL for one of C_RECURSIVE_CALLS, and JUDGED for
        DEPTH_JUDGE."""
        found: set[str] = set()
        pending = list(body)
        while pending:
            node = pending.pop()
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda | ast.ClassDef):
                continue
            if isinstance(node, ast.Call):
                found |= self.called(node, module)
            pending += ast.iter_child_nodes(node)
        return found

    def called(self, call: ast.Call, module: str) -> set[str]:
        qualified = qualified_name(call.func, self.model.aliases[module])
        if qualified in RECURSIVE_CALLS:
            return {UNREAD_CALL}
        if qualified in C_RECURSIVE_CALLS:
            return {C_CALL}
        callees = self.model.callees(call, module)
        if qualified == DEPTH_JUDGE:
            return {JUDGED, *callees}
        if callees:
            return set(callees)
        func = call.func
        if isinstance(func, ast.Name):
            unread = qualified == func.id and qualified not in BUILTIN_NAMES
        elif isinstance(func, ast.Attribute):
            unread = not self.imported(func.value, module) and func.attr not in PLAIN_METHODS
        else:
            unread = True  # a call of what another call or a subscript gave
        return {UNREAD_CALL} if unread else set()

    def imported(self, receiver: ast.expr, module: str) -> bool:
        """Whether a method's receiver is a name the module's imports or top level bind, or an attribute of one."""
        while isinstance(receiver, ast.Attribute):
            receiver = receiver.value
        return isinstance(receiver, ast.Name) and receiver.id in self.model.aliases[module]

    def catches_recursion(self, classes: list[ClassKey] | None) -> bool:
        return classes is not None and any(RecursionError in self.model.ancestors(key) for key in classes)

    def dead_handlers(self, function: ast.AST, module: str, scope: str) -> list[tuple[int, str, str]]:
        """Each handler in `function`, outside a nested definition, that names RecursionError around a call of a reader
        and calls nothing that may raise one, or around a call that recurses in C and nothing that recurses in Python,
        in a function that never judges the depth."""
        found: list[tuple[int, str, str]] = []
        judged: bool | None = None
        pending = list(ast.iter_child_nodes(function))
        while pending:
            node = pending.pop()
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda | ast.ClassDef):
                continue
            pending += ast.iter_child_nodes(node)
            if isinstance(node, ast.Try | ast.TryStar):
                guarded = [
                    (handler.lineno, self.model.expression_classes(handler.type, module)) for handler in node.handlers
                ]
            elif isinstance(node, ast.With | ast.AsyncWith):
                guarded = [
                    (node.lineno, self.model.expression_classes(ast.Tuple(elts=list(item.args)), module))
                    for item in (item.context_expr for item in node.items)
                    if isinstance(item, ast.Call) and qualified_name(item.func, self.model.aliases[module]) == SUPPRESS
                ]
            else:
                continue
            lines = [line for line, classes in guarded if self.catches_recursion(classes)]
            if not lines:
                continue
            called = self.calls(node.body, module)
            if UNREAD_CALL in called or called & self.recursing:
                continue
            if C_CALL in called or called & self.c_recursing:
                if judged is None:
                    reached = self.calls(list(ast.iter_child_nodes(function)), module)
                    judged = JUDGED in reached or bool(reached & self.judging)
                if not judged:
                    found += [(line, scope, C_RECURSION_REMEDY) for line in lines]
            elif any(callee in self.model.families or self.escapes.escapes.get(callee) for callee in called):
                found += [(line, scope, RECURSION_REMEDY) for line in lines]
        return found


RECURSION_REMEDY = (
    "catches RecursionError around readers that refuse nesting as their own family, and calls nothing that recurses; "
    f"remove RecursionError, or state which call raises it in {CONTENT_ERRORS_ALLOWANCE}"
)
C_RECURSION_REMEDY = (
    "catches RecursionError around a call that recurses in C, which stops at a depth that varies by Python version; "
    f"judge the depth first with {DEPTH_JUDGE}, as json_writer.nests_too_deep does, or state why in "
    f"{CONTENT_ERRORS_ALLOWANCE}"
)


def content_error_problems(root: Path, files: list[Path], families: Mapping[str, str] | None = None) -> list[str]:
    """Each handler around a reader that exports CONTENT_ERRORS, called directly or through a repository function,
    that catches part of the reader's family, or the call's OSError, without the rest, or that catches RecursionError
    though nothing it calls raises one, and no CONTENT_ERRORS_ALLOWED entry sanctions; then each entry that sanctions
    nothing."""
    problems: list[str] = []
    model = _ContentModel(root, files, problems, core_reader_families() if families is None else families)
    escapes = _ContentEscapes(model)
    recursion = _Recursion(model, escapes)
    for module, (name, tree) in model.trees.items():
        sites: list[tuple[int, str, str]] = []
        for scope, node, shape in escapes.scoped[module]:
            held = recursion.dead_handlers(node, module, scope)
            if scope not in escapes.allowed[module]:
                escapes.escaping(shape, sites, scope)
                sites += held
                continue
            # A sanctioned function is used when it holds a handler the policy would report or lets a family escape.
            if escapes.escaping(shape, held, scope) or held:
                sites.append((node.lineno, scope, "is sanctioned"))
        problems += sanctioned_problems(name, tree, CONTENT_ERRORS_ALLOWANCE, sites)
    return problems


def ruff_format_check(root: Path, targets: list[str]) -> None:
    """Fail, naming each file, when ruff format would change any Python file under the targets in root."""
    ruff = find_ruff()
    if ruff is None:
        raise AssertionError(f"ruff was not found: {platform_support.install_hint('ruff')}")
    try:
        ruff_job(ruff, ["format", "--check"], targets, root)
    except AssertionError as exc:
        raise AssertionError(
            f"{exc}\nRun `python -m ruff format` on the files named above, using "
            "requirements/requirements-dev.txt's ruff."
        ) from exc


def ruff_lint_check(root: Path, targets: list[str]) -> None:
    """Fail, naming each finding, when ruff check finds a violation of root's rule set under the targets."""
    ruff = find_ruff()
    if ruff is None:
        raise AssertionError(f"ruff was not found: {platform_support.install_hint('ruff')}")
    try:
        ruff_job(ruff, ["check"], targets, root)
    except AssertionError as exc:
        raise AssertionError(
            f"{exc}\nFix the findings named above; `python -m ruff check --fix` applies the ones ruff marks safe."
        ) from exc


def mypy_type_check(cwd: Path, targets: list[str], configuration: Path, *, strict: bool = False) -> None:
    """Fail, naming each error, when mypy finds a type error under the targets, checked from cwd, in strict mode when
    `strict` is set."""
    mypy = find_mypy()
    if mypy is None:
        raise AssertionError(f"mypy was not found: {platform_support.install_hint('mypy')}")
    platform = mypy_platform(os.environ)
    options = [*(["--strict"] if strict else []), *(["--platform", platform] if platform else [])]
    with contextlib.ExitStack() as stack:
        root = mypy_cache_root(os.environ)
        if root is None:
            cache = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="mypy-cache-")))
        else:
            cache = mypy_cache_directory(root, cwd, targets, strict=strict, platform=platform)
        try:
            mypy_job(mypy, configuration, ["--cache-dir", str(cache), *options, *targets], cwd)
        except AssertionError as exc:
            checked = f" (checked as on {platform}, as {PLATFORM_VARIABLE} names it)" if platform else ""
            raise AssertionError(
                f"{exc}\nFix each error named above{checked}; a `# type: ignore[<code>]` that must stay states its "
                "reason in a comment after it."
            ) from exc


def mypy_platform(environment: Mapping[str, str]) -> str | None:
    """The platform PLATFORM_VARIABLE names in `environment`, which each type check gives mypy as `--platform`, or None
    when it is unset or empty, for a check of the platform it runs on. Raises AssertionError, naming the variable, for
    any value but a platform validation supports, as sys.platform spells it, so a typo never checks for a platform
    that does not exist."""
    value = environment.get(PLATFORM_VARIABLE, "")
    if not value:
        return None
    supported = sorted(platform_support.SUPPORTED_PLATFORMS)
    if value not in supported:
        raise AssertionError(f"{PLATFORM_VARIABLE} must name one of {', '.join(supported)}, not {value!r}")
    return value


def mypy_cache_root(environment: Mapping[str, str]) -> Path | None:
    """The folder MYPY_CACHE_VARIABLE names in `environment`, or None when it is unset or empty. Raises AssertionError,
    naming the variable, for a relative path, which each check would read from its own working folder."""
    value = environment.get(MYPY_CACHE_VARIABLE, "")
    if not value:
        return None
    if not Path(value).is_absolute():
        raise AssertionError(f"{MYPY_CACHE_VARIABLE} must be an absolute path, not {value!r}")
    return Path(value)


def mypy_cache_directory(
    root: Path, cwd: Path, targets: list[str], *, strict: bool, platform: str | None = None
) -> Path:
    """The cache folder under `root` of the type check run from `cwd` on `targets`, for `platform` when one is named:
    one per check, since each check differs in one of them, and the same at every run, so a restored cache is found
    again. A check of the platform it runs on keeps the folder it had before a platform could be named."""
    relative = relative_within(cwd, REPOSITORY_ROOT)
    place = cwd.as_posix() if relative is None else relative.as_posix()
    check = "\0".join([place, *targets, "strict" if strict else "default", *([platform] if platform else [])])
    return root / hashlib.sha256(check.encode("utf-8")).hexdigest()[:16]


def type_check_skill_roots(root: Path = REPOSITORY_ROOT) -> list[Path]:
    """The scripts directory of each shipped or repository skill that holds a Python module or regression suite, by
    ejryan89-skill-core's type_check_roots, which the implement-change script reads too."""
    return type_check_roots.type_check_skill_roots(root)


def type_check_jobs() -> list[Job]:
    configuration = REPOSITORY_ROOT / "pyproject.toml"
    # A list strict_area_problems refuses checks no area in strict mode until it is fixed.
    strict = set(strict_type_check_areas(REPOSITORY_ROOT / PYPROJECT) or ())
    core = shared_job_name()
    jobs = [
        Job(
            core,
            core,
            UNSPLIT_SUITE_WEIGHT,
            functools.partial(mypy_type_check, REPOSITORY_ROOT, list(TYPE_CHECK_ROOTS), configuration, strict=False),
        )
    ]
    # The roots checked together stay in that run, which reads a strict one's modules anyway through the imports of
    # the others; a strict one also gets a run of its own, which adds --strict.
    for top in TYPE_CHECK_ROOTS:
        if top in strict:
            name = strict_job_name(top)
            check = functools.partial(mypy_type_check, REPOSITORY_ROOT, [top], configuration, strict=True)
            jobs.append(Job(name, name, UNSPLIT_SUITE_WEIGHT, check))
    # A skill's job keeps its name in strict mode, so the seconds recorded for it still weigh it.
    for root in type_check_skill_roots():
        name = skill_job_name(relative(root))
        check = functools.partial(mypy_type_check, root, ["."], configuration, strict=relative(root) in strict)
        jobs.append(Job(name, name, UNSPLIT_SUITE_WEIGHT, check))
    return jobs


# Restrict indirection rather than model it. A policy that reads a call by its name holds only while the source spells
# the name, and Python reaches a name by a value in an open set of ways: a lookup by a computed name, a namespace, a
# rebinding, a parameter's default, a class attribute, or a `**` of a mapping. A policy widened to each spelling an
# issue named left the next one open, so the policies below refuse the ways at the source, in every module the
# claim policies read, and the policies that read a call read only its direct forms. Each names a module it cannot
# read, and refuses a listing that holds no module, rather than pass having checked nothing.
#
# 1. No dynamic name lookup. A NAME_LOOKUPS call is read only given a string literal for the name, and any other
#    reference to one is refused; so is a reference to any INDIRECTION_CALLABLES entry, an INDIRECTION_ATTRIBUTES
#    attribute on any receiver, a definition of a LOOKUP_HOOKS method, and a module an import statement binds held as a
#    value rather than as the receiver of an attribute or of a literal lookup. A class pattern's keyword is a binding
#    form (class_pattern_reads): one that binds such an attribute or callable from a match's subject is refused as
#    well. A site that must stay states why in a module-level INDIRECTION_ALLOWED = {scope: reason}.
# 2. Owner-only names. Each OWNER_ONLY_NAMES callable is referenced at all, called, bound, passed, defaulted, returned,
#    stored, bound by a class pattern's keyword, or reached by a literal lookup, only in the modules that own it, so a
#    rebinding, a default, a dictionary
#    value, or a class attribute holding one is refused without being followed. JSON is written by json_writer and
#    read by json_reader alone, so a direct call of json.dumps or json.loads elsewhere is refused too. An event loop's
#    process start is matched by its method's name on any receiver. A reference that must stay states why in a
#    module-level OWNER_ONLY_ALLOWED.
# 3. Policed calls spell their arguments. An add_argument, a json.dump or json.dumps, and a process start unpack
#    nothing into their arguments with `*` or `**`; an add_argument's option strings, `dest`, and `metavar` are string
#    literals; and its `type`, the `default` of one that names a time, and a JSON write's `cls` and `default` spell
#    their value where it is read (_direct): a literal, a builtin, a name the top level binds only by imports, only by
#    definitions, or once to a literal, an attribute of an imported module, or a call of such a callable given such
#    arguments. Nothing is followed: a parameter, a local, `self.x`, a class attribute, a module-level name bound any
#    other way, a lambda, and a lookup by name are refused. An add_argument is only called, never bound or passed. A
#    call that must stay states why in a module-level POLICED_CALL_ALLOWED.
INDIRECTION_ALLOWANCE = "INDIRECTION_ALLOWED"
OWNER_ONLY_ALLOWANCE = "OWNER_ONLY_ALLOWED"
POLICED_CALL_ALLOWANCE = "POLICED_CALL_ALLOWED"
# The one module that loads a foreign library with ctypes, declares each foreign function's types and the convention
# its errors are read by, and lays out each structure, for both pointer widths; every other module reads them there.
CTYPES_OWNERS = frozenset({"skills/ejryan89-skill-core/scripts/ctypes_bindings.py"})
# What only a ctypes owner refers to, beside the loaders, each by the name the module's imports resolve it to.
CTYPES_OWNER_ONLY = frozenset(
    {
        # A structure's, a union's, or an array's type, whose subclass or call lays out memory a foreign function
        # reads, so its layout is pinned for both pointer widths in one place.
        "ctypes.Structure",
        "ctypes.Union",
        "ctypes.BigEndianStructure",
        "ctypes.LittleEndianStructure",
        "ctypes.BigEndianUnion",
        "ctypes.LittleEndianUnion",
        "ctypes.Array",
        "ctypes.ARRAY",
        # A buffer a foreign function writes into, an array of characters made by its size or from its text.
        "ctypes.create_string_buffer",
        "ctypes.create_unicode_buffer",
        # A function prototype, which makes a foreign function or a callback with its own declaration, and the
        # completion of an incomplete pointer type, which lays one out.
        "ctypes.CFUNCTYPE",
        "ctypes.WINFUNCTYPE",
        "ctypes.PYFUNCTYPE",
        "ctypes.SetPointerType",
        # The readers of a foreign call's error, which only the convention declared beside each function names.
        "ctypes.get_last_error",
        "ctypes.set_last_error",
        "ctypes.get_errno",
        "ctypes.set_errno",
        "ctypes.FormatError",
        "ctypes.WinError",
        "ctypes.GetLastError",
        # ctypes's own ways to load a library or make a foreign function's type, beside its public loaders, the flags
        # a prototype is made with, and the caches POINTER and the prototypes answer from, a write to which redirects
        # them for the whole process.
        "ctypes._dlopen",
        "ctypes._CFuncPtr",
        "ctypes.LibraryLoader",
        "ctypes._FUNCFLAG_CDECL",
        "ctypes._FUNCFLAG_PYTHONAPI",
        "ctypes._FUNCFLAG_USE_ERRNO",
        "ctypes._FUNCFLAG_USE_LASTERROR",
        "ctypes._FUNCFLAG_STDCALL",
        "ctypes._pointer_type_cache",
        "ctypes._pointer_type_cache_fallback",
        "ctypes._PointerTypeCache",
        "ctypes._c_functype_cache",
        "ctypes._win_functype_cache",
        "ctypes._reset_cache",
    }
)
# The structures ctypes.wintypes lays out, and the pointers to them it defines, each referred to as
# ctypes.wintypes.<name>: a structure from there is one ctypes_bindings does not pin.
WINTYPES_LAYOUTS = frozenset(
    {
        "FILETIME",
        "_FILETIME",
        "MSG",
        "tagMSG",
        "POINT",
        "POINTL",
        "_POINTL",
        "tagPOINT",
        "RECT",
        "RECTL",
        "_RECTL",
        "tagRECT",
        "SIZE",
        "SIZEL",
        "tagSIZE",
        "SMALL_RECT",
        "_SMALL_RECT",
        "_COORD",
        "WIN32_FIND_DATAA",
        "WIN32_FIND_DATAW",
        "LPFILETIME",
        "LPMSG",
        "LPPOINT",
        "LPRECT",
        "LPRECTL",
        "LPSIZE",
        "LPSIZEL",
        "LPWIN32_FIND_DATAA",
        "LPWIN32_FIND_DATAW",
        "PFILETIME",
        "PMSG",
        "PPOINT",
        "PPOINTL",
        "PRECT",
        "PRECTL",
        "PSIZE",
        "PSIZEL",
        "PSMALL_RECT",
        "PWIN32_FIND_DATAA",
        "PWIN32_FIND_DATAW",
    }
)
# Each name the private _ctypes module holds, each referred to as _ctypes.<name>, judged once: owner-only, a name that
# loads or frees a library, calls or makes a foreign function or its type, lays out memory, or reads a call's error;
# or inert, one that measures, addresses, or converts a value, or, as dllist does, names the libraries already loaded
# and loads none. Every name a supported Python's _ctypes holds is one or the other, so a name a release adds fails the
# fixture that reads dir(_ctypes) until it is judged here.
CTYPES_PRIVATE_OWNER_ONLY = frozenset(
    {
        "Structure",
        "Union",
        "Array",
        "CFuncPtr",
        "dlopen",
        "dlclose",
        "dlsym",
        "LoadLibrary",
        "FreeLibrary",
        "call_function",
        "call_cdeclfunction",
        "FUNCFLAG_CDECL",
        "FUNCFLAG_PYTHONAPI",
        "FUNCFLAG_USE_ERRNO",
        "FUNCFLAG_USE_LASTERROR",
        "FUNCFLAG_STDCALL",
        "FUNCFLAG_HRESULT",
        "get_errno",
        "set_errno",
        "get_last_error",
        "set_last_error",
        "FormatError",
        "COMError",
        "CopyComPointer",
        "_check_HRESULT",
        "_pointer_type_cache",
    }
)
CTYPES_PRIVATE_INERT = frozenset(
    {
        "byref",
        "sizeof",
        "alignment",
        "addressof",
        "resize",
        "buffer_info",
        "POINTER",
        "pointer",
        "_Pointer",
        "_SimpleCData",
        "ArgumentError",
        "CField",
        "RTLD_GLOBAL",
        "RTLD_LOCAL",
        "SIZEOF_TIME_T",
        "CTYPES_MAX_ARGCOUNT",
        "PyObj_FromPtr",
        "Py_INCREF",
        "Py_DECREF",
        "_unpickle",
        "_dyld_shared_cache_contains_path",
        "dllist",
        "_cast_addr",
        "_memmove_addr",
        "_memset_addr",
        "_string_at_addr",
        "_wstring_at_addr",
        "_memoryview_at_addr",
    }
)
# Each owner-only callable, by the name the module's imports resolve it to, with the modules that own it.
OWNER_ONLY_NAMES: dict[str, frozenset[str]] = {
    **{name: frozenset({JSON_WRITER}) for name in (JSON_DUMP, JSON_DUMPS, *JSON_ENCODERS)},
    **dict.fromkeys(JSON_PARSERS, frozenset({JSON_READER})),
    **dict.fromkeys(PYTHON_PARSERS, frozenset({PYTHON_READER})),
    **dict.fromkeys(HOME_LOOKUPS, HOME_READERS),
    **dict.fromkeys(
        LIBRARY_LOADERS
        | LIBRARY_NAMESPACES
        | LIBRARY_OBJECTS
        | CTYPES_OWNER_ONLY
        | {f"ctypes.wintypes.{name}" for name in WINTYPES_LAYOUTS}
        | {f"_ctypes.{name}" for name in CTYPES_PRIVATE_OWNER_ONLY},
        CTYPES_OWNERS,
    ),
    **{name: frozenset({"skills/ejryan89-skill-core/scripts/path_containment.py"}) for name in COMMON_PATH_FUNCTIONS},
    # bounded_process's own runners are the way every other module starts a process, so they are no owner's alone;
    # an event loop's starts are matched by their method's name, on any receiver (_event_loop_start).
    **{name: frozenset({PROCESS_RUNNER}) for name in PROCESS_STARTS if not name.startswith("bounded_process.")},
}
# The method each add_argument call is, on any receiver, and the functions whose calls rule 3 polices.
ADD_ARGUMENT = "add_argument"
POLICED_FUNCTIONS = frozenset({JSON_DUMP, JSON_DUMPS, *PROCESS_STARTS})
# The keywords of a policed call that take a string literal, and those that take a value spelled where it is read
# (_direct); an add_argument that names a time takes its default so too.
LITERAL_KEYWORDS = {ADD_ARGUMENT: frozenset({"dest", "metavar"})}
DIRECT_KEYWORDS = {
    ADD_ARGUMENT: frozenset({"type"}),
    JSON_DUMP: frozenset({"cls", "default"}),
    JSON_DUMPS: frozenset({"cls", "default"}),
}


def _parents(tree: ast.AST) -> dict[int, ast.AST]:
    """Each node's parent, by the child's id."""
    return {id(child): node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}


def _annotation_ids(tree: ast.AST) -> set[int]:
    """The id of every node inside an annotation: a parameter's, a return's, or an annotated assignment's."""
    roots: list[ast.expr] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.arg) and node.annotation is not None:
            roots.append(node.annotation)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.returns is not None:
            roots.append(node.returns)
        elif isinstance(node, ast.AnnAssign):
            roots.append(node.annotation)
    return {id(part) for root in roots for part in ast.walk(root)}


def _called(node: ast.AST, parents: dict[int, ast.AST]) -> bool:
    """Whether a node is the function of the call that holds it."""
    parent = parents.get(id(node))
    return isinstance(parent, ast.Call) and parent.func is node


def _literal_lookup(call: ast.Call) -> str | None:
    """The attribute a NAME_LOOKUPS call names by a string literal second argument, unpacking nothing, or None."""
    if len(call.args) < 2 or call.keywords or any(isinstance(argument, ast.Starred) for argument in call.args):
        return None
    name = call.args[1]
    return name.value if isinstance(name, ast.Constant) and isinstance(name.value, str) else None


def _reference(node: ast.AST, resolver: CallableResolver, aliases: dict[str, str]) -> str:
    """The dotted name a node refers to through the module's imports: a name or an attribute read, or a lookup of a
    literal name in any form literal_lookups reads or by a NAME_LOOKUPS call, as getattr(json, "dumps") and
    vars(json)["dumps"] refer to json.dumps; "" for any other node. A name the resolver cannot
    settle, as one two import statements bind, is read through the module's imports, and a name no scope binds is
    the builtin of that name."""
    if isinstance(node, ast.Name | ast.Attribute) and isinstance(node.ctx, ast.Load):
        if name := resolver.name(node):
            return name
        root: ast.expr = node
        while isinstance(root, ast.Attribute):
            root = root.value
        if not isinstance(root, ast.Name):
            return ""
        if root.id in aliases:
            return qualified_name(node, aliases)
        return root.id if node is root and resolver.scopes[id(root)].owner(root.id) is None else ""
    for lookup, literal in literal_lookups(node, lambda function: [_reference(function, resolver, aliases)]):
        if lookup.alone and (owner := _reference(lookup.receiver, resolver, aliases)):
            return f"{owner}.{literal}"
    if isinstance(node, ast.Call) and _reference(node.func, resolver, aliases) in NAME_LOOKUPS and node.args:
        attribute = _literal_lookup(node)
        owner = _reference(node.args[0], resolver, aliases)
        return f"{owner}.{attribute}" if owner and attribute else ""
    return ""


def _imported_modules(tree: ast.AST) -> set[str]:
    """The module each import statement binds a name to, as `import a.b` binds a and `import a.b as c` binds a.b."""
    return {
        target
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for found in module_imports(node)
        for _, target in found.bindings
    }


def _receives(node: ast.Name, parents: dict[int, ast.AST], resolver: CallableResolver, aliases: dict[str, str]) -> bool:
    """Whether a name is read as a receiver: of an attribute, or of a lookup of a literal name."""
    parent = parents.get(id(node))
    if isinstance(parent, ast.Attribute) and parent.value is node:
        return True
    return (
        isinstance(parent, ast.Call)
        and _reference(parent.func, resolver, aliases) in NAME_LOOKUPS
        and bool(parent.args)
        and parent.args[0] is node
        and _literal_lookup(parent) is not None
    )


def _indirection(
    node: ast.AST, parents: dict[int, ast.AST], resolver: CallableResolver, aliases: dict[str, str], modules: set[str]
) -> str:
    """Why a node looks a name up dynamically, or ""."""
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name in LOOKUP_HOOKS:
        return f"defines {node.name}, which answers an attribute read by a name it is given"
    if isinstance(node, ast.Attribute) and node.attr in INDIRECTION_ATTRIBUTES:
        return f"reaches {node.attr}, which reads a namespace or a lookup by a name it is given"
    if isinstance(node, ast.Call) and (chosen := chosen_callee(node.func)):
        return f"{chosen}, which chooses a callable by a value"
    name = _reference(node, resolver, aliases) if isinstance(node, ast.Name | ast.Attribute) else ""
    if name in INDIRECTION_CALLABLES:
        return f"refers to {name}, which reaches a name, a namespace, or a module by a value"
    if name in NAME_LOOKUPS:
        call = parents.get(id(node))
        if not isinstance(call, ast.Call) or call.func is not node:
            return f"refers to {name} other than calling it"
        if _literal_lookup(call) is None:
            return f"calls {name} with a name that is not one string literal"
    if isinstance(node, ast.Name) and name in modules and not _receives(node, parents, resolver, aliases):
        return f"holds the module {name} as a value; name what it uses from it as an attribute instead"
    return ""


def _pattern_reads(pattern: ast.pattern, base: str) -> Iterator[tuple[ast.MatchClass, str, str]]:
    """Each keyword of a class pattern below `pattern`, with the dotted name it reads, the attribute of what `base`
    names, "" when the base names nothing, and the attribute's name. A keyword's own pattern reads that attribute's
    attributes in turn; an alternative or a capture keeps its subject, and a sequence's or a mapping's items do not."""
    if isinstance(pattern, ast.MatchClass):
        for attribute, inner in zip(pattern.kwd_attrs, pattern.kwd_patterns, strict=True):
            name = f"{base}.{attribute}" if base else ""
            yield pattern, name, attribute
            yield from _pattern_reads(inner, name)
        for inner in pattern.patterns:
            yield from _pattern_reads(inner, "")
    elif isinstance(pattern, ast.MatchAs) and pattern.pattern is not None:
        yield from _pattern_reads(pattern.pattern, base)
    elif isinstance(pattern, ast.MatchOr):
        for inner in pattern.patterns:
            yield from _pattern_reads(inner, base)
    elif isinstance(pattern, ast.MatchSequence | ast.MatchMapping):
        for inner in pattern.patterns:
            yield from _pattern_reads(inner, "")


def class_pattern_reads(
    tree: ast.Module, resolver: CallableResolver, aliases: dict[str, str]
) -> Iterator[tuple[ast.MatchClass, str, str]]:
    """Each attribute a class pattern's keyword reads from a match's subject and binds, as `case object(commonpath=c)`
    on `os.path` reads and binds os.path.commonpath, with the dotted name it reads through the module's imports ("" for
    a subject that names nothing) and the attribute's name: a binding form, as `c = os.path.commonpath` is."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Match):
            subject = _reference(node.subject, resolver, aliases)
            for case in node.cases:
                yield from _pattern_reads(case.pattern, subject)


def _reads_by_pattern(
    tree: ast.Module, resolver: CallableResolver, aliases: dict[str, str]
) -> dict[int, list[tuple[str, str]]]:
    """Each class pattern's keyword reads (class_pattern_reads), by the pattern's id."""
    reads: dict[int, list[tuple[str, str]]] = {}
    for pattern, read, attribute in class_pattern_reads(tree, resolver, aliases):
        reads.setdefault(id(pattern), []).append((read, attribute))
    return reads


def _policy_trees(root: Path, files: list[Path], problems: list[str], policy: str) -> Iterator[tuple[str, ast.Module]]:
    """Each module the claim policies read, as its repository path and its tree. A module that is not valid Python or
    not UTF-8 is reported by its name, and a listing that holds no module to read is reported too, by the policy's
    name, since a policy that read nothing has checked nothing."""
    claimed = claim_files(root, files)
    if not claimed:
        problems.append(nothing_read("non-test Python module under the claim roots", policy))
    for _, name, tree in python_trees(claimed, root, problems):
        yield name, tree


def indirection_problems(root: Path, files: list[Path]) -> list[str]:
    """Each dynamic name lookup in a module the claim policies read that no INDIRECTION_ALLOWED entry sanctions."""
    problems: list[str] = []
    for name, tree in _policy_trees(root, files, problems, "indirection"):
        resolver = CallableResolver(tree)
        parents = _parents(tree)
        modules = _imported_modules(tree)
        aliases = import_aliases(tree)
        reads = _reads_by_pattern(tree, resolver, aliases)
        found: list[tuple[int, str, str]] = []
        for node, scope in scoped_nodes(tree.body):
            refusals = [_indirection(node, parents, resolver, aliases, modules)]
            refusals += [
                f"binds {read or attribute} by a class pattern's keyword, which reaches a namespace or a name by a "
                "value"
                for read, attribute in reads.get(id(node), [])
                if attribute in INDIRECTION_ATTRIBUTES or read in INDIRECTION_CALLABLES | NAME_LOOKUPS
            ]
            found += [
                (
                    getattr(node, "lineno", 0),
                    scope,
                    f"{refusal}, which no policy reading the code can follow; spell the name, or state why in "
                    f"{INDIRECTION_ALLOWANCE}",
                )
                for refusal in refusals
                if refusal
            ]
        problems += sanctioned_problems(name, tree, INDIRECTION_ALLOWANCE, found)
    return problems


# Only a ctypes owner sets what a foreign function's declaration or a structure's layout reads, or builds an array
# type with `*`, so no module declares a function, lays out memory, or sizes an array apart from the one that pins
# them for both pointer widths. Each is refused as a form, on any receiver: an attribute stored to or deleted, or
# named as a literal to setattr, delattr, __setattr__, or __delattr__, called or passed to the call, read through its
# imports and bindings (_set_names); for a layout name, also a name a class body or any scope stores to or deletes, a
# dict display's literal key, and a keyword argument's name, the ways a call that makes a class is given one; and a
# `*` whose operand may be a ctypes type. The other ways to build an array type or a foreign function's type are
# refused too: `__mul__` or `__rmul__` read on a ctypes type, `operator.mul` or `imul` given one, and `type()` or
# `__class__` taken of anything read from ctypes, _ctypes, or ctypes_bindings, as `type(ctypes.memmove)(address)`
# makes a foreign function at any address; `math.prod` given a ctypes type, and `type` or any of these operators
# passed to a call beside a ctypes value, as to map, functools.reduce, or functools.partial, likewise, a call's
# function and operands read through _alternatives. `__pointer_type__`, the type POINTER gives for a class from Python
# 3.14, is a setting of its own.
FOREIGN_SETTINGS = frozenset({"argtypes", "restype", "errcheck"})
POINTER_SETTINGS = frozenset({"__pointer_type__"})
ARRAY_METHODS = frozenset({"__mul__", "__rmul__", "__imul__"})
ARRAY_OPERATORS = frozenset({"operator.mul", "operator.imul", "operator.__mul__", "operator.__imul__", "math.prod"})
TYPE_OF = frozenset({"type", "builtins.type"})
CLASS_READS = frozenset({"__class__"})
LAYOUT_NAMES = frozenset({"_fields_", "_pack_", "_align_", "_layout_", "_anonymous_", "_swappedbytes_"})
ATTRIBUTE_SETTERS = frozenset({"setattr", "delattr", "__setattr__", "__delattr__"})
# An operand of `*` that may be a ctypes type: anything ctypes, _ctypes, or ctypes_bindings holds, or a call of POINTER
# or of anything ctypes_bindings holds, which makes one.
CTYPES_TYPE_SOURCES = ("ctypes.", "_ctypes.", "ctypes_bindings.")
CTYPES_TYPE_MAKERS = frozenset({"ctypes.POINTER", "_ctypes.POINTER"})


def _literal_text(node: ast.AST | None) -> str | None:
    """The text of a string literal, or None."""
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _set_names(node: ast.AST, resolver: CallableResolver, aliases: dict[str, str]) -> Iterator[tuple[str, bool]]:
    """Each name a node sets or deletes by its name, with whether it is an object's attribute: an attribute stored to
    or deleted, or a name a call given as a literal when the call's function is an ATTRIBUTE_SETTERS function or
    method, by its spelling or through its imports and bindings (_callees), or when one is passed to it, as to
    functools.partial or map, beside the name; or a name stored to or deleted, a dict display's literal key, or a
    keyword argument's name."""
    if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store | ast.Del):
        yield node.attr, True
    elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store | ast.Del):
        yield node.id, False
    elif isinstance(node, ast.Call):
        spelled = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        given = _operands(node, resolver)
        callees = {spelled} | _callees(node.func, resolver, aliases)
        callees |= {_reference(operand, resolver, aliases) for operand in given}
        if {callee.rpartition(".")[2] for callee in callees} & ATTRIBUTE_SETTERS:
            yield from ((text, True) for argument in given if (text := _literal_text(argument)) is not None)
    elif isinstance(node, ast.Dict):
        yield from ((text, False) for key in node.keys if (text := _literal_text(key)) is not None)
    elif isinstance(node, ast.keyword) and node.arg is not None:
        yield node.arg, False


def _ctypes_type(node: ast.expr, resolver: CallableResolver, aliases: dict[str, str]) -> bool:
    """Whether an operand may be a ctypes type, through every binding of a name that reaches it (bound_values)."""
    for value in bound_values(node, resolver):
        if isinstance(value, ast.Call):
            maker = _reference(value.func, resolver, aliases)
            if maker in CTYPES_TYPE_MAKERS or maker.startswith(CTYPES_TYPE_SOURCES[2]):
                return True
        elif _reference(value, resolver, aliases).startswith(CTYPES_TYPE_SOURCES):
            return True
    return False


def _ctypes_value(
    node: ast.expr, resolver: CallableResolver, aliases: dict[str, str], seen: set[int] | None = None
) -> bool:
    """Whether a value may be read from ctypes, _ctypes, or ctypes_bindings: a name under one, or an attribute, call,
    or subscript whose innermost value is one, through every binding of a name (bound_values)."""
    seen = set() if seen is None else seen
    for value in bound_values(node, resolver):
        current: ast.expr = value
        while id(current) not in seen:
            seen.add(id(current))
            if _reference(current, resolver, aliases).startswith(CTYPES_TYPE_SOURCES):
                return True
            if isinstance(current, ast.Call):
                current = current.func
            elif isinstance(current, ast.Attribute | ast.Subscript):
                current = current.value
            else:
                # A name inside a chain stands for each value bound to it, as the chain's own value does.
                if (
                    current is not value
                    and isinstance(current, ast.Name)
                    and _ctypes_value(current, resolver, aliases, seen)
                ):
                    return True
                break
    return False


def _alternatives(nodes: list[ast.expr], resolver: CallableResolver, *, items: bool) -> list[ast.expr]:
    """Each expression `nodes` may stand for: itself, each value a name's bindings give it (bound_values), and each
    value a conditional or a boolean operation may take; with `items`, also what a starred value, a display, a dict's
    keys and values, or a comprehension's element (a dict comprehension's key and value) and iterables hold, each
    followed the same way."""
    found: list[ast.expr] = []
    pending = list(nodes)
    seen: set[int] = set()
    while pending:
        node = pending.pop(0)
        if id(node) in seen:
            continue
        seen.add(id(node))
        found.append(node)
        pending.extend(value for value in bound_values(node, resolver) if value is not node)
        if isinstance(node, ast.IfExp):
            pending += [node.body, node.orelse]
        elif isinstance(node, ast.BoolOp):
            pending += node.values
        elif not items:
            continue
        elif isinstance(node, ast.Starred):
            pending.append(node.value)
        elif isinstance(node, ast.Tuple | ast.List | ast.Set):
            pending += node.elts
        elif isinstance(node, ast.Dict):
            pending += [key for key in node.keys if key is not None] + node.values
        elif isinstance(node, ast.GeneratorExp | ast.ListComp | ast.SetComp):
            pending += [node.elt, *(generator.iter for generator in node.generators)]
        elif isinstance(node, ast.DictComp):
            pending += [node.key, node.value, *(generator.iter for generator in node.generators)]
    return found


def _callees(function: ast.expr, resolver: CallableResolver, aliases: dict[str, str]) -> set[str]:
    """What a call's function may be, through each binding of a name and each branch of a condition (_alternatives)."""
    return {_reference(value, resolver, aliases) for value in _alternatives([function], resolver, items=False)}


def _operands(call: ast.Call, resolver: CallableResolver) -> list[ast.expr]:
    """What a call's arguments and keyword values may stand for or hold (_alternatives), so a display reached through a
    name, a starred value, or a generator is read as one written in the call is."""
    return _alternatives([*call.args, *(keyword.value for keyword in call.keywords)], resolver, items=True)


def _member_read(node: ast.AST, resolver: CallableResolver, aliases: dict[str, str]) -> tuple[str, ast.expr] | None:
    """The member a node reads and its receiver: an attribute read, or a getattr of a literal name, either spelling of
    the NAME_LOOKUPS getattr."""
    if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
        return node.attr, node.value
    if isinstance(node, ast.Call) and (name := _literal_lookup(node)):
        callee = _reference(node.func, resolver, aliases)
        if callee in NAME_LOOKUPS and callee.rpartition(".")[2] == "getattr":
            return name, node.args[0]
    return None


def _augmented_operands(target: ast.expr, resolver: CallableResolver) -> list[ast.expr]:
    """What an augmented assignment's target may hold before it: every value its scope binds the name to by an
    assignment; any other target stands for itself."""
    if not isinstance(target, ast.Name):
        return [target]
    scope = resolver.scopes.get(id(target))
    owner = scope.owner(target.id) if scope is not None else None
    return [value for value in owner.bindings[target.id] if isinstance(value, ast.expr)] if owner else []


TYPE_TAKEN = "takes the type of a ctypes value, which makes a foreign function or an array of its own,"


def _ctypes_call_form(call: ast.Call, resolver: CallableResolver, aliases: dict[str, str]) -> str:
    """What a call does that only a ctypes owner may: take a ctypes value's type, pass type beside one, or build an
    array type by operator.mul or its kin; or ""."""
    callees = _callees(call.func, resolver, aliases)
    given = _operands(call, resolver)
    if callees & TYPE_OF and len(call.args) == 1 and _ctypes_value(call.args[0], resolver, aliases):
        return TYPE_TAKEN
    # type passed rather than called, as to map or functools.partial, beside a ctypes value it may be given.
    if any(_reference(operand, resolver, aliases) in TYPE_OF for operand in given) and any(
        _ctypes_value(operand, resolver, aliases) for operand in given
    ):
        return "passes type beside a ctypes value, which makes a foreign function or an array of its own,"
    # operator.mul or its kin called, or passed as to functools.reduce, map, or functools.partial, beside a ctypes type.
    passed = {_reference(operand, resolver, aliases) for operand in given}
    if (operators := (callees | passed) & ARRAY_OPERATORS) and any(
        _ctypes_type(operand, resolver, aliases) for operand in given
    ):
        return f"builds a ctypes array type with {min(operators)}"
    return ""


def _ctypes_product_form(node: ast.AST, resolver: CallableResolver, aliases: dict[str, str]) -> str:
    """What a `*`, a `*=`, or a member read does that only a ctypes owner may: build an array type, or take a ctypes
    value's type by __class__; or ""."""
    if member := _member_read(node, resolver, aliases):
        name, receiver = member
        if name in CLASS_READS and _ctypes_value(receiver, resolver, aliases):
            return TYPE_TAKEN
        if name in ARRAY_METHODS and _ctypes_type(receiver, resolver, aliases):
            return f"builds a ctypes array type with {name}"
    operands: tuple[ast.expr, ...] = ()
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mult):
        operands = (node.left, node.right)
    elif isinstance(node, ast.AugAssign) and isinstance(node.op, ast.Mult):
        operands = (*_augmented_operands(node.target, resolver), node.value)
        # A name an import binds holds what it imports.
        if isinstance(node.target, ast.Name) and aliases.get(node.target.id, "").startswith(CTYPES_TYPE_SOURCES):
            return "builds a ctypes array type with *"
    if any(_ctypes_type(operand, resolver, aliases) for operand in operands):
        return "builds a ctypes array type with *"
    return ""


def _ctypes_owner_form(node: ast.AST, resolver: CallableResolver, aliases: dict[str, str]) -> str:
    """What a node does that only a ctypes owner may, as the start of its refusal, or ""."""
    for name, attribute in _set_names(node, resolver, aliases):
        if name in LAYOUT_NAMES:
            return f"sets {name}, a ctypes structure's layout,"
        if attribute and name in FOREIGN_SETTINGS:
            return f"sets {name}, a ctypes foreign function's declaration,"
        if attribute and name in POINTER_SETTINGS:
            return f"sets {name}, the type ctypes.POINTER gives,"
    if isinstance(node, ast.Call) and (form := _ctypes_call_form(node, resolver, aliases)):
        return form
    return _ctypes_product_form(node, resolver, aliases)


def _ctypes_owner_forms(
    tree: ast.Module, resolver: CallableResolver, aliases: dict[str, str]
) -> list[tuple[int, str, str]]:
    """Each form only a ctypes owner may hold, in a module that is none."""
    owners = listed(sorted(CTYPES_OWNERS), "and")
    return [
        (
            getattr(node, "lineno", 0),
            scope,
            f"{form} outside {owners}, which declares every foreign function and lays out every structure and array "
            f"for both pointer widths; add it there, or state why in {OWNER_ONLY_ALLOWANCE}",
        )
        for node, scope in scoped_nodes(tree.body)
        if (form := _ctypes_owner_form(node, resolver, aliases))
    ]


def owner_only_problems(root: Path, files: list[Path]) -> list[str]:
    """Each reference to an OWNER_ONLY_NAMES callable outside its owners, and each form only a ctypes owner may hold
    outside them, that no OWNER_ONLY_ALLOWED entry sanctions."""
    problems: list[str] = []
    for name, tree in _policy_trees(root, files, problems, "owner-only"):
        resolver = CallableResolver(tree)
        annotations = _annotation_ids(tree)
        aliases = import_aliases(tree)
        reads = _reads_by_pattern(tree, resolver, aliases)
        found: list[tuple[int, str, str]] = []
        for node, scope in scoped_nodes(tree.body):
            reference = (
                "" if id(node) in annotations else _event_loop_start(node) or _reference(node, resolver, aliases)
            )
            # A class pattern's keyword binds the subject's attribute it names, as an assignment would.
            for candidate in [reference, *(read for read, _ in reads.get(id(node), []))]:
                owners = OWNER_ONLY_NAMES.get(candidate)
                if owners is None or name in owners:
                    continue
                refusal = f"refers to {candidate} outside {listed(sorted(owners), 'and')}, which own it"
                found.append(
                    (
                        getattr(node, "lineno", 0),
                        scope,
                        f"{refusal}; reach it through its owner, or state why in {OWNER_ONLY_ALLOWANCE}",
                    )
                )
        if name not in CTYPES_OWNERS:
            found += _ctypes_owner_forms(tree, resolver, aliases)
        problems += sanctioned_problems(name, tree, OWNER_ONLY_ALLOWANCE, found)
    return problems


def _is_literal(node: ast.expr) -> bool:
    """Whether an expression is a literal: a constant, a sign or an operation on literals, or a tuple, list, set, or
    dict of them."""
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.UnaryOp):
        return _is_literal(node.operand)
    if isinstance(node, ast.BinOp):
        return _is_literal(node.left) and _is_literal(node.right)
    if isinstance(node, ast.Tuple | ast.List | ast.Set):
        return all(not isinstance(item, ast.Starred) and _is_literal(item) for item in node.elts)
    if isinstance(node, ast.Dict):
        return all(key is not None and _is_literal(key) for key in node.keys) and all(map(_is_literal, node.values))
    return False


# How a module's top level binds a name a policed argument reads: by an import, by a def or a class, or once to a
# literal. A name bound any other way, or more than once to a literal, is neither.
IMPORTED, DEFINED, CONSTANT = "import", "definition", "constant"


def _stored_names(target: ast.expr | None) -> list[str]:
    """Each name an assignment target stores to, through a tuple, a list, or a starred item."""
    if target is None:
        return []
    return [node.id for node in ast.walk(target) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)]


def _top_level_bindings(node: ast.stmt) -> list[tuple[str, str]]:
    """Each name one top-level statement binds, with how: IMPORTED, DEFINED, CONSTANT, or "" for any other way."""
    if isinstance(node, ast.Import | ast.ImportFrom):
        return [(alias.asname or alias.name.split(".")[0], IMPORTED) for alias in node.names]
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        return [(node.name, DEFINED)]
    if isinstance(node, ast.Assign | ast.AnnAssign):
        kind = CONSTANT if node.value is not None and _is_literal(node.value) else ""
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        return [(name, kind) for target in targets for name in _stored_names(target)]
    if isinstance(node, ast.AugAssign | ast.For | ast.AsyncFor):
        return [(name, "") for name in _stored_names(node.target)]
    if isinstance(node, ast.TypeAlias):
        return [(node.name.id, "")]
    if isinstance(node, ast.With | ast.AsyncWith):
        return [(name, "") for item in node.items for name in _stored_names(item.optional_vars)]
    return []


def _spelled_names(tree: ast.Module) -> dict[str, str]:
    """Each name the module's top level binds only by imports, only by definitions, or once to a literal, with how;
    a name a function rebinds through `global`, or an assignment expression binds, is none of them."""
    kinds: dict[str, list[str]] = {}
    for node in _top_level(tree.body):
        for name, kind in _top_level_bindings(node):
            kinds.setdefault(name, []).append(kind)
    for walked in ast.walk(tree):
        names = list(walked.names) if isinstance(walked, ast.Global) else []
        names += _stored_names(walked.target) if isinstance(walked, ast.NamedExpr) else []
        for name in names:
            kinds.setdefault(name, []).append("")
    spelled: dict[str, str] = {}
    for name, found in kinds.items():
        if found == [CONSTANT]:
            spelled[name] = CONSTANT
        elif len(set(found)) == 1 and found[0] in (IMPORTED, DEFINED):
            spelled[name] = found[0]
    return spelled


@dataclass(frozen=True)
class _ModuleNames:
    """What rule 3 reads a module's names by: its resolver, its import aliases, which _reference falls back to,
    and the names its top level spells (_spelled_names)."""

    resolver: CallableResolver
    aliases: dict[str, str]
    spelled: dict[str, str]


def _direct(node: ast.expr, names: _ModuleNames) -> bool:
    """Whether an expression spells its value where it is read: a literal, a builtin, a name the module's top level
    binds by an import or a definition or once to a literal, an attribute of an imported module, an operation on such
    values, or a call of an imported, defined, or builtin callable given such arguments. A parameter, a local, a class
    attribute, a module-level name bound to anything else, a lambda, and a lookup by name are refused, never
    followed. A callee is named through _reference, the lookup rules 1 and 2 use, so a name two import statements
    bind is read through the module's imports here too."""
    resolver, spelled = names.resolver, names.spelled
    if _is_literal(node):
        return True
    if isinstance(node, ast.Name):
        owner = resolver.scopes[id(node)].owner(node.id)
        if owner is None:
            return node.id in BUILTIN_NAMES
        return owner.parent is None and node.id in spelled
    if isinstance(node, ast.Attribute):
        root: ast.expr = node
        while isinstance(root, ast.Attribute):
            root = root.value
        if not isinstance(root, ast.Name):
            return False
        held = resolver.scopes[id(root)].owner(root.id)
        return held is not None and held.parent is None and spelled.get(root.id) == IMPORTED
    if isinstance(node, ast.UnaryOp):
        return _direct(node.operand, names)
    if isinstance(node, ast.BinOp):
        return _direct(node.left, names) and _direct(node.right, names)
    if isinstance(node, ast.Tuple | ast.List | ast.Set):
        return all(not isinstance(item, ast.Starred) and _direct(item, names) for item in node.elts)
    if isinstance(node, ast.Call):
        callee = node.func
        constant = isinstance(callee, ast.Name) and spelled.get(callee.id) == CONSTANT
        return (
            _reference(callee, resolver, names.aliases) not in NAME_LOOKUPS | INDIRECTION_CALLABLES
            and not constant
            and _direct(callee, names)
            and all(not isinstance(item, ast.Starred) and _direct(item, names) for item in node.args)
            and all(keyword.arg is not None and _direct(keyword.value, names) for keyword in node.keywords)
        )
    return False


def _names_add_argument(node: ast.AST, resolver: CallableResolver, aliases: dict[str, str]) -> bool:
    """Whether a node reads an add_argument: as an attribute, or by a lookup of its literal name."""
    if isinstance(node, ast.Attribute):
        return node.attr == ADD_ARGUMENT and isinstance(node.ctx, ast.Load)
    return (
        isinstance(node, ast.Call)
        and _reference(node.func, resolver, aliases) in NAME_LOOKUPS
        and _literal_lookup(node) == ADD_ARGUMENT
    )


def _event_loop_start(node: ast.AST) -> str:
    """The event loop's process start a node reads as an attribute, on any receiver, as PROCESS_STARTS names it, or
    "": no receiver names the loop, so the method's name is what marks it."""
    if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load) and node.attr in EVENT_LOOP_STARTS:
        return f"{EVENT_LOOP}.{node.attr}"
    return ""


def _policed(call: ast.Call, resolver: CallableResolver, aliases: dict[str, str]) -> str:
    """The policed call a call is, ADD_ARGUMENT on any receiver, an event loop's process start on any receiver, or a
    POLICED_FUNCTIONS name, or ""."""
    if _names_add_argument(call.func, resolver, aliases):
        return ADD_ARGUMENT
    if started := _event_loop_start(call.func):
        return started
    name = _reference(call.func, resolver, aliases)
    return name if name in POLICED_FUNCTIONS else ""


def _names_a_time(call: ast.Call) -> bool:
    """Whether an add_argument names a time, by one of TIME_WORDS, in an option string, its dest, or its metavar."""
    names = [*call.args, *(keyword.value for keyword in call.keywords if keyword.arg in ("dest", "metavar"))]
    return any(
        isinstance(name, ast.Constant) and isinstance(name.value, str) and TIME_WORDS & _time_words(name.value)
        for name in names
    )


def _policed_refusals(call: ast.Call, policed: str, names: _ModuleNames) -> Iterator[str]:
    """Why a policed call does not spell its arguments as rule 3 asks."""
    if any(isinstance(item, ast.Starred) for item in call.args) or any(item.arg is None for item in call.keywords):
        yield f"unpacks arguments into {policed} with * or **"
    if policed == ADD_ARGUMENT and not all(
        isinstance(item, ast.Constant) and isinstance(item.value, str) for item in call.args
    ):
        yield f"gives {ADD_ARGUMENT} an option string that is not a string literal"
    direct = set(DIRECT_KEYWORDS.get(policed, ()))
    if policed == ADD_ARGUMENT and _names_a_time(call):
        direct.add("default")
    for keyword in call.keywords:
        value = keyword.value
        if keyword.arg in LITERAL_KEYWORDS.get(policed, ()):
            if not (isinstance(value, ast.Constant) and isinstance(value.value, str)):
                yield f"gives {policed} a {keyword.arg}= that is not a string literal"
        elif keyword.arg in direct and not _direct(value, names):
            yield (
                f"gives {policed} a {keyword.arg}= that is neither a literal nor an imported, defined, builtin, or "
                "literal-bound name"
            )


def policed_call_problems(root: Path, files: list[Path]) -> list[str]:
    """Each policed call, an add_argument, a json.dump or json.dumps, or a process start, that unpacks its arguments or
    gives a policed argument anything but a literal or a module-bound name, and each add_argument read other than as
    the function of a call, that no POLICED_CALL_ALLOWED entry sanctions."""
    problems: list[str] = []
    for name, tree in _policy_trees(root, files, problems, "policed-call"):
        resolver = CallableResolver(tree)
        parents = _parents(tree)
        aliases = import_aliases(tree)
        names = _ModuleNames(resolver, aliases, _spelled_names(tree))
        found: list[tuple[int, str, str]] = []
        for node, scope in scoped_nodes(tree.body):
            if _names_add_argument(node, resolver, aliases) and not _called(node, parents):
                found.append((getattr(node, "lineno", 0), scope, f"refers to {ADD_ARGUMENT} other than calling it"))
            elif isinstance(node, ast.Call) and (policed := _policed(node, resolver, aliases)):
                refusals = _policed_refusals(node, policed, names)
                found += [(node.lineno, scope, refusal) for refusal in refusals]
        found = [
            (
                line,
                scope,
                f"{refusal}, which the policies reading it cannot follow; spell it, or state why in "
                f"{POLICED_CALL_ALLOWANCE}",
            )
            for line, scope, refusal in found
        ]
        problems += sanctioned_problems(name, tree, POLICED_CALL_ALLOWANCE, found)
    return problems


# A walk reads each node once per question: a recursion never carries the nodes on its path down as a new set per
# call, which reads a node reached by many paths once on each. In each function, a recursive call is one of the
# function itself or of a function of the same module that calls it, however many calls away: a function by its name,
# a method as a method of `self` or `cls`, or as a method of a new instance of its own class, written in place or held
# in a name the function binds to one. Such a call is refused when it is given a set built from one of the calling
# function's parameters: a `|` with the parameter as an operand, the parameter's `.union(...)` or `.copy()`, a `set`
# or `frozenset` of it or of such a set, a set display that unpacks it, or an assignment expression of one, given by
# position or by keyword, or a name the function binds to one of these by an assignment, an annotated assignment, an
# assignment expression, or a tuple or list target given as many values. So is a `try` whose body makes a recursive
# call and whose `finally` discards or removes from a set what the function adds to it, which keeps the path on an
# object instead. ejryan89-skill-core's memoized_walk is the walk that reads each node once; a walk whose state must
# be per path, as a path finder's paths are, states why, and what bounds it, in a module-level
# WALK_ALLOWED = {scope: reason}.
#
# Stated limits, forms no module of the repository writes: a recursion through a function of another module, through
# a callable passed as an argument or held in a name, or through a method of any other receiver; a path carried as a
# tuple or a list, as `path + (node,)`, or as a dict; a set built from a parameter by a comprehension or any other
# call; a set the function adds to and removes from outside a `finally`; a set built from a parameter of an enclosing
# function inside a nested function or a lambda, which the walk reads as that function's own, and a recursion through
# `type(self)`; a frozenset parameter rebound by `|=` before it is passed on; and a name bound to such a set by a tuple
# or list target that is starred, nested, or given a different number of values, or by a `for` or `with` target.
WALK_ALLOWANCE = "WALK_ALLOWED"
WALK_REFUSAL = (
    "carries a walk's visited set per path, so a node reached by many paths is read once on each; keep one answer "
    "per node for the question with memoized_walk.MemoizedWalk, or state why the state is per path, and what bounds "
    f"the walk, in {WALK_ALLOWANCE}"
)
PATH_SET_REFUSAL = (
    "adds to a set before a recursive call and takes it out in a finally after, so a node reached by many paths is "
    "read once on each; keep one answer per node for the question with memoized_walk.MemoizedWalk, or state why the "
    f"state is per path, and what bounds the walk, in {WALK_ALLOWANCE}"
)
SET_BUILDERS = frozenset({"set", "frozenset"})
SET_COPIES = frozenset({"union", "copy"})
SET_TAKERS = frozenset({"discard", "remove"})


@dataclass(frozen=True)
class _Walker:
    """A function of a module, as its scope, its own class's scope or None, its name, and its node."""

    scope: str
    owner: str | None
    name: str
    node: ast.FunctionDef | ast.AsyncFunctionDef


def _walkers(tree: ast.Module) -> list[_Walker]:
    """Each function of a module, at any depth, scoped as scoped_nodes scopes it."""
    found: list[_Walker] = []

    def visit(node: ast.AST, scope: str, owner: str | None) -> None:
        for child in ast.iter_child_nodes(node):
            if not isinstance(child, DEFINITIONS):
                visit(child, scope, owner)
                continue
            inner = f"{scope}.{child.name}" if scope else child.name
            if isinstance(child, ast.ClassDef):
                visit(child, inner, inner)
            else:
                found.append(_Walker(inner, owner, child.name, child))
                visit(child, inner, None)

    visit(tree, "", None)
    return found


def _own_walk_nodes(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[ast.AST]:
    """The nodes of a function's own statements, outside any definition or lambda nested in it."""
    pending: list[ast.AST] = list(function.body)
    while pending:
        node = pending.pop()
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda):
            continue
        yield node
        pending += ast.iter_child_nodes(node)


def _parameter_names(function: ast.FunctionDef | ast.AsyncFunctionDef) -> frozenset[str]:
    arguments = function.args
    every = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs, arguments.vararg, arguments.kwarg]
    return frozenset(argument.arg for argument in every if argument is not None)


class _Walks:
    """The recursive calls of one module's functions, keyed by (class scope or None, name)."""

    def __init__(self, tree: ast.Module) -> None:
        self.walkers = _walkers(tree)
        self.keys = {(walker.owner, walker.name) for walker in self.walkers}
        self.calls: dict[tuple[str | None, str], set[tuple[str | None, str]]] = {}
        for walker in self.walkers:
            key = (walker.owner, walker.name)
            for node in _own_walk_nodes(walker.node):
                if isinstance(node, ast.Call) and (called := self.callee(node, walker)) is not None:
                    self.calls.setdefault(key, set()).add(called)

    def callee(self, call: ast.Call, walker: _Walker) -> tuple[str | None, str] | None:
        """The function of the module a call runs: one by its name, or a method of the walker's own class called on
        `self`, `cls`, or a new instance of the class."""
        func = call.func
        if isinstance(func, ast.Name):
            return (None, func.id) if (None, func.id) in self.keys else None
        if walker.owner is None or not isinstance(func, ast.Attribute) or (walker.owner, func.attr) not in self.keys:
            return None
        if self._instance(func.value, walker):
            return walker.owner, func.attr
        return None

    def _instance(self, receiver: ast.expr, walker: _Walker) -> bool:
        """Whether a receiver is `self`, `cls`, or a new instance of the walker's class, in place or in a local."""
        own_class = (walker.owner or "").rsplit(".", 1)[-1]

        def constructs(value: ast.expr | None) -> bool:
            return isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == own_class

        if isinstance(receiver, ast.Name) and receiver.id in {"self", "cls"}:
            return True
        if constructs(receiver):
            return True
        return isinstance(receiver, ast.Name) and any(
            isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == receiver.id for target in node.targets)
            and constructs(node.value)
            for node in _own_walk_nodes(walker.node)
        )

    def recursive(self, call: ast.Call, walker: _Walker) -> bool:
        """Whether a call runs the walker again, itself or through functions of the module that lead back to it."""
        called = self.callee(call, walker)
        if called is None:
            return False
        start = (walker.owner, walker.name)
        reached: set[tuple[str | None, str]] = set()
        pending = [called]
        while pending:
            key = pending.pop()
            if key == start:
                return True
            if key not in reached:
                reached.add(key)
                pending += self.calls.get(key, set())
        return False


def _built_from(node: ast.expr, parameters: frozenset[str], derived: set[str]) -> bool:
    """Whether an expression is a new set built from a parameter, or from a name bound to one."""

    def held(value: ast.expr) -> bool:
        return (isinstance(value, ast.Name) and value.id in parameters | derived) or _built_from(
            value, parameters, derived
        )

    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return held(node.left) or held(node.right)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in SET_BUILDERS:
        return bool(node.args) and held(node.args[0])
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in SET_COPIES:
        return held(node.func.value)
    if isinstance(node, ast.Set):
        return any(isinstance(item, ast.Starred) and held(item.value) for item in node.elts)
    if isinstance(node, ast.NamedExpr):
        return held(node.value)
    return isinstance(node, ast.Name) and node.id in derived


def _bound_pairs(node: ast.AST) -> list[tuple[str, ast.expr]]:
    """Each name a statement or an expression binds with the value it binds it to: an assignment's name, each name of
    a tuple or list target given a tuple or list of as many values with none unpacked, an annotated assignment's name
    given a value, and an assignment expression's name."""
    if isinstance(node, ast.NamedExpr):
        return [(node.target.id, node.value)]
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
        return [(node.target.id, node.value)]
    if not isinstance(node, ast.Assign):
        return []
    pairs: list[tuple[str, ast.expr]] = []
    for target in node.targets:
        if isinstance(target, ast.Name):
            pairs.append((target.id, node.value))
        elif (
            isinstance(target, ast.Tuple | ast.List)
            and isinstance(node.value, ast.Tuple | ast.List)
            and len(target.elts) == len(node.value.elts)
            and not any(isinstance(item, ast.Starred) for item in [*target.elts, *node.value.elts])
        ):
            pairs += [
                (name.id, value)
                for name, value in zip(target.elts, node.value.elts, strict=True)
                if isinstance(name, ast.Name)
            ]
    return pairs


def _per_path_sets(walker: _Walker) -> set[str]:
    """The names the walker binds to a set built from one of its parameters, however many bindings away."""
    parameters = _parameter_names(walker.node) - {"self", "cls"}
    derived: set[str] = set()
    assignments = [pair for node in _own_walk_nodes(walker.node) for pair in _bound_pairs(node)]
    # Each pass that changes the set adds a name, so there are never more passes than assignments.
    for _ in range(len(assignments) + 1):
        grown = {name for name, value in assignments if _built_from(value, parameters, derived)}
        if grown <= derived:
            break
        derived |= grown
    return derived


def _walk_findings(tree: ast.Module) -> Iterator[tuple[int, str, str]]:
    """Each recursive call given a set built from a parameter, and each finally that takes out of a set what the
    function added before a recursive call, as its line, its scope, and its refusal."""
    walks = _Walks(tree)
    for walker in walks.walkers:
        parameters = _parameter_names(walker.node) - {"self", "cls"}
        derived = _per_path_sets(walker)
        nodes = list(_own_walk_nodes(walker.node))
        for node in nodes:
            if not (isinstance(node, ast.Call) and walks.recursive(node, walker)):
                continue
            given = [*node.args, *(keyword.value for keyword in node.keywords)]
            if any(_built_from(value, parameters, derived) for value in given):
                yield node.lineno, walker.scope, WALK_REFUSAL
        added = {
            ast.dump(node.func.value)
            for node in nodes
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "add"
        }
        for node in nodes:
            if not (isinstance(node, ast.Try | ast.TryStar) and node.finalbody):
                continue
            body = [inner for statement in node.body for inner in ast.walk(statement)]
            if not any(isinstance(inner, ast.Call) and walks.recursive(inner, walker) for inner in body):
                continue
            for inner in (inner for statement in node.finalbody for inner in ast.walk(statement)):
                if (
                    isinstance(inner, ast.Call)
                    and isinstance(inner.func, ast.Attribute)
                    and inner.func.attr in SET_TAKERS
                    and ast.dump(inner.func.value) in added
                ):
                    yield inner.lineno, walker.scope, PATH_SET_REFUSAL


def walk_problems(root: Path, files: list[Path]) -> list[str]:
    """Each recursion in a module the claim policies read that carries its visited set per path, that no WALK_ALLOWED
    entry sanctions."""
    problems: list[str] = []
    for name, tree in _policy_trees(root, files, problems, "walk"):
        problems += sanctioned_problems(name, tree, WALK_ALLOWANCE, sorted(set(_walk_findings(tree))))
    return problems


def static_format_check() -> None:
    ruff_format_check(REPOSITORY_ROOT, list(FORMAT_ROOTS))


def static_lint_check() -> None:
    ruff_lint_check(REPOSITORY_ROOT, list(FORMAT_ROOTS))


class PythonChecksPolicies(unittest.TestCase):
    def test_lint_rule_set_is_pinned_and_exempts_only_assert_in_the_suites(self) -> None:
        configuration = tomllib.loads((REPOSITORY_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["ruff"]
        self.assertEqual(120, configuration["line-length"])
        lint = configuration["lint"]
        self.assertEqual(
            [
                *("E", "F", "W", "I", "UP", "B", "SIM", "C901", "PLR0915", "PLR0913", "PLR0917", "BLE001", "PTH"),
                "RUF",
                *("S1", "S2", "S3", "S5", "S601", "S602", "S604", "S605", "S606", "S608", "S609", "S61", "S7"),
                *("PT001", "PT002", "PT003", "PT006", "PT007", "PT008", "PT01", "PT020", "PT021", "PT022"),
                *("PT023", "PT024", "PT025", "PT026", "PT028", "PT03"),
                *("RET", "PIE", "C4", "PERF", "A"),
            ],
            lint["select"],
        )
        # Every bandit rule but S603 and S607, and every stable pytest-style rule but PT009 and PT027, is selected;
        # "Python checks" in .github/CONTRIBUTING.md says why.
        for unselected in ("S603", "S607", "PT009", "PT027"):
            self.assertEqual([], [prefix for prefix in lint["select"] if unselected.startswith(prefix)], unselected)
        for selected in (
            *("PT001", "PT002", "PT003", "PT006", "PT007", "PT008", "PT010", "PT011", "PT012", "PT013"),
            *("PT014", "PT015", "PT016", "PT017", "PT018", "PT019", "PT020", "PT021", "PT022", "PT023"),
            *("PT024", "PT025", "PT026", "PT028", "PT030", "PT031"),
        ):
            self.assertTrue(any(selected.startswith(prefix) for prefix in lint["select"]), selected)
        # A finding is fixed, or suppressed on its line with the reason beside it; no rule or file is exempt but S101
        # in the regression suites, which pytest runs and never under -O, and which no deployment ships.
        self.assertEqual(["isort", "mccabe", "per-file-ignores", "pylint", "select"], sorted(lint))
        # The one isort setting: a section above the standard library for ejryan89-skill-core's console and
        # python_floor, so an entry point imports console, which checks the Python floor, before anything else;
        # tests/validation/entry_point_floor.py holds the order.
        self.assertEqual(
            {
                "section-order": ["future", "floor", "standard-library", "third-party", "first-party", "local-folder"],
                "sections": {"floor": ["console", "python_floor"]},
            },
            lint["isort"],
        )
        self.assertEqual(
            {
                "tests/**/*.py": ["S101"],
                "skills/*/scripts/test_*.py": ["S101"],
                ".claude/skills/*/scripts/test_*.py": ["S101"],
            },
            lint["per-file-ignores"],
        )
        self.assertEqual(["max-complexity"], sorted(lint["mccabe"]))
        self.assertEqual(["max-args", "max-positional-args", "max-statements"], sorted(lint["pylint"]))
        self.assertEqual(["exclude", "format", "line-length", "lint", "target-version"], sorted(configuration))
        # Behind the floor: from py314 the formatter writes `except A, B:`, which an older Python cannot compile, so an
        # entry point would end there in a SyntaxError and never name the floor.
        self.assertEqual("py313", configuration["target-version"])
        # ruff's default exclusions are emptied, so every Python file under the roots is formatted and linted.
        self.assertEqual([], configuration["exclude"])

    def test_type_check_configuration_is_pinned(self) -> None:
        configuration = tomllib.loads((REPOSITORY_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["mypy"]
        self.assertEqual("3.14", configuration["python_version"])
        self.assertIs(True, configuration["explicit_package_bases"])
        # Default strictness, and no module, suite, or import is exempt; every root is also checked with --strict, as
        # [tool.validation] lists them. No platform: each host checks the code as it runs there, so every platform's
        # branches are checked on the platform that runs them.
        # The optional error codes beyond --strict, each a check every root passes.
        self.assertEqual(
            [
                "deprecated",
                "exhaustive-match",
                "explicit-override",
                "ignore-without-code",
                "possibly-undefined",
                "redundant-expr",
                "redundant-self",
                "truthy-bool",
                "truthy-iterable",
                "unimported-reveal",
                "unused-awaitable",
            ],
            configuration["enable_error_code"],
        )
        # no-any-unimported is on in mypy's table but reported only under this flag. warn_unreachable and
        # disallow_any_explicit, the flags of unreachable and explicit-any, are declined, so the keys below omit them.
        self.assertIs(True, configuration["disallow_any_unimported"])
        self.assertEqual(
            [
                "disallow_any_unimported",
                "enable_error_code",
                "explicit_package_bases",
                "mypy_path",
                "python_version",
            ],
            sorted(configuration),
        )

    def test_strict_type_check_areas_only_grow(self) -> None:
        # A pull request that makes an area strict adds it to STRICT_TYPE_CHECK_AREAS and to pyproject.toml together.
        configuration = tomllib.loads((REPOSITORY_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]
        self.assertEqual(["mypy-strict"], sorted(configuration["validation"]))
        self.assertEqual([], strict_area_problems(REPOSITORY_ROOT))

    def test_mypy_reads_every_python_file_under_its_roots(self) -> None:
        self.assertEqual([], type_check_skipped_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_mypy_path_names_each_scripts_directory_put_on_sys_path(self) -> None:
        self.assertEqual([], mypy_path_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_repository_has_no_type_ignore_without_a_reason(self) -> None:
        self.assertEqual([], type_ignore_without_reason(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_ratchets_only_go_down(self) -> None:
        # A pull request may lower a ceiling with its literal in CEILINGS or BLIND_EXCEPT_CEILING, never raise it.
        lint = tomllib.loads((REPOSITORY_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["ruff"]["lint"]
        blind_excepts = blind_except_noqa(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT))
        self.assertEqual([], ratchet_problems(lint, blind_excepts))

    def test_repository_has_no_noqa_without_a_reason(self) -> None:
        self.assertEqual([], noqa_without_reason(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_repository_turns_no_python_check_off(self) -> None:
        self.assertEqual([], python_suppression_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_repository_suppresses_neither_ceiling(self) -> None:
        self.assertEqual([], ceiling_noqa(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_repository_comments_state_reasons_instead_of_issue_numbers(self) -> None:
        self.assertEqual([], issue_numbers_in_comments(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_every_process_starts_without_git_repository_variables(self) -> None:
        self.assertEqual([], process_environment_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_path_containment_is_the_one_resolution_of_a_path(self) -> None:
        self.assertEqual([], resolve_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_link_probe_is_the_one_link_test(self) -> None:
        self.assertEqual([], link_test_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_no_option_reads_an_empty_value_as_left_out_or_bare(self) -> None:
        self.assertEqual([], option_default_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_file_presence_is_the_one_reader_of_absence(self) -> None:
        self.assertEqual([], presence_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_every_failure_names_the_reason_it_gave(self) -> None:
        self.assertEqual([], reason_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_claim_policies_read_every_module_their_rules_speak_of(self) -> None:
        modules = formatted_modules(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT))
        roots = claim_roots(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT))
        self.assertEqual([], scope_problems("the claim policies", modules, roots, claim_omissions()))

    def test_json_reader_is_the_one_parse_of_json(self) -> None:
        self.assertEqual([], json_parse_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_each_handler_around_a_reader_catches_its_whole_content_family(self) -> None:
        self.assertEqual([], content_error_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_whole_number_is_the_one_reader_of_a_number_from_text(self) -> None:
        self.assertEqual([], int_parse_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_json_writer_is_the_one_writer_of_json(self) -> None:
        self.assertEqual([], json_write_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_every_text_open_names_its_encoding(self) -> None:
        self.assertEqual([], encoding_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_every_ctypes_foreign_function_called_is_declared(self) -> None:
        self.assertEqual([], ctypes_declaration_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_no_git_exit_status_is_read_outside_the_client(self) -> None:
        self.assertEqual([], git_status_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_no_gh_listing_is_capped_outside_the_client(self) -> None:
        self.assertEqual([], gh_limit_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_no_process_runner_result_is_discarded_unchecked(self) -> None:
        self.assertEqual([], discarded_result_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_every_git_listing_and_format_separates_on_nul(self) -> None:
        self.assertEqual([], git_separator_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_every_untracked_listing_leaves_out_the_sidecars_macos_writes(self) -> None:
        self.assertEqual([], untracked_listing_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_text_is_split_into_lines_where_its_program_ends_one(self) -> None:
        self.assertEqual([], line_split_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_frontmatter_is_read_from_text_as_written(self) -> None:
        self.assertEqual([], frontmatter_text_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_every_program_output_is_split_at_its_line_feeds_alone(self) -> None:
        self.assertEqual([], output_split_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_no_module_splits_a_fact_line_it_builds_back_into_fields(self) -> None:
        self.assertEqual([], fact_split_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_whether_git_answered_is_read_through_git_error_answered(self) -> None:
        self.assertEqual([], git_answered_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_no_name_is_looked_up_dynamically(self) -> None:
        self.assertEqual([], indirection_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_owner_only_names_are_referenced_only_by_their_owners(self) -> None:
        self.assertEqual([], owner_only_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_policed_calls_take_literal_arguments(self) -> None:
        self.assertEqual([], policed_call_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_every_time_option_refuses_what_is_no_limit(self) -> None:
        self.assertEqual([], time_option_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_no_walk_carries_its_visited_set_per_path(self) -> None:
        self.assertEqual([], walk_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))
