"""Grant and description policies: allowed-tools grants, descriptions a runtime adapter accepts, and the
.agents/skills shims of repository skills.
"""

from __future__ import annotations

import ast
import functools
import re
import shutil
import sys
import tempfile
import unittest
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from itertools import dropwhile
from pathlib import Path, PurePosixPath

import file_presence
import frontmatter
from executable_locator import program_name
from markdown_sections import prose_code_spans
from module_closure import imported_names
from python_command_line import (
    INTERPRETER_JOINED_VALUES,
    INTERPRETER_SHORT_FLAGS,
    INTERPRETER_VALUE_OPTIONS,
    MODULE_OPTION,
    interpreter_flag,
)
from skill_layout import embedded_program_problems, output_placeholder_problems, page_sentences
from skill_roots import sibling_scripts
from skill_scripts import (
    PYTHON_PROGRAM,
    RESULTS_DOC,
    command_reader,
    import_folders,
    main_blocks,
    powershell_program_names,
    prime,
    shell_program_names,
)
from text_lines import text_lines
from validation_support import (
    REPOSITORY_ROOT,
    REPOSITORY_SKILLS,
    VALIDATION_DOC,
    UnreadablePython,
    import_aliases,
    nothing_read,
    parse_python,
    parse_source,
    python_source,
    python_trees,
    qualified_name,
    repository_skill_directories,
    skills_by_name,
)

from deployer import render, tools

# The audit-skill inventory owns the grant rules, so the audit and this policy cannot disagree. It stays in that
# skill rather than ejryan89-skill-core because it is the audit program the deployed skill runs, and the rules are its
# subject; the path is set once here, at import, so no policy changes sys.path while another policy module is importing.
sys.path.insert(0, str(sibling_scripts("audit-skill")))
sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))
import review_runtime
import skill_inventory
from module_assignments import assigned_names
from path_containment import relative_within
from path_keys import path_order
from review_records import SUITE_PROFILE_PREFIX

GRANTS_DOC = '"Granting tools" in docs/adding-a-skill.md'
# Each tool deployer/tools.py marks as running code the target repository names wherever it starts, with why.
REPOSITORY_CODE_TOOLS = {
    name: tool.runs_repository_code for name, tool in tools.SKILL_TOOLS.items() if tool.runs_repository_code
}
CORE_REFERENCES = "skills/ejryan89-code-review-core/references"
# The sanctioned exception to status_line_problems' UNPRINTED check: each file of a suite profile whose suite condition
# another skill owns, by its path, with that owner and the profile. Such a file names the owner's status words as the
# lines the owner's script writes for the reviewer, which no script of ejryan89-code-review-core prints, so
# status_line_problems leaves the words it names as output to suite_profile_word_problems, which holds each to the
# scripts the owner reaches, read as if the file were the owner's own Markdown.
STATUS_WORDS_ELSEWHERE: dict[str, tuple[str, str]] = {
    f"{CORE_REFERENCES}/{name}": (condition.owner, f"{SUITE_PROFILE_PREFIX}{profile}")
    for profile, condition in review_runtime.SUITE_CONDITIONS.items()
    for name in (review_runtime.SUITE_PROFILES[profile], *review_runtime.SUITE_PROFILE_FILES.get(profile, ()))
}
# The kinds of line the audit-skill inventory's status_lines gives that status_line_problems reads, each a finding
# but UNREAD_EXIT, which names what an EXIT_UNREAD rests on. SCRIPT_UNREAD and WITHHELD are given only under a review's
# confinement, which validation never sets, so they are not read and would fail as unknown.
STATUS_LINE_KINDS = frozenset({"SCRIPT_MISSING", "UNEXPLAINED", "UNPRINTED", "EXIT_MISMATCH", "EXIT_UNREAD"})
# Where a suite profile's files are placed among a copy of their owner's references, so no name of the owner's own
# collides with one of theirs.
SUITE_PROFILE_COPIES = "references/suite-profile"
# A fence command that runs the skill's own scripts, which its grants must cover: a shipped skill names them through
# its directory, and a repository skill runs the repository's tools and tests from the working tree.
OWN_SCRIPT_COMMAND = re.compile(r"\$\{CLAUDE_SKILL_DIR\}")
# The folder whose scripts a grant names one by one, each as tools/<name>.py.
TOOLS_FOLDER = "tools"
# The top folders whose Python a repository skill runs as the repository's own, by its path or as a module: the tools,
# the tests, the shipped skills' scripts, and, under .claude, the repository skills' own.
REPOSITORY_SCRIPT_FOLDERS = (TOOLS_FOLDER, "tests", "skills", ".claude")
# The Windows launcher, which takes a version selector, as -3 or -3.11-64, before Python's own options.
LAUNCHER = "py"
# A repository tool a grant runs, and the option that points the tool at another directory than the checkout it runs
# from: a grant whose * covers it may only when the tool parses it with the check that refuses all but a checkout.
GRANTED_TOOL = re.compile(r"tools/[\w-]+\.py")
# A character Claude Code's permission matching or the shell may read as standing for others.
WILDCARD = re.compile(r"[*?\[]")
PYTHON_SUFFIX = ".py"
UNDER_TOOLS = f"a path under {TOOLS_FOLDER}/ that names no one tool"
UNPLAIN = "a spelling no plain repository path is, as a wildcard, a .. step, or a segment normalising drops makes it"
ROOT_OPTION = "--root"
CHECKOUT_PARSER = "tools.checkout.checkout_root"
# The option a repository tool grants a Claude Code session tools with, and the text of one whole grant: a tool's
# name, and the pattern its parentheses hold.
ALLOWED_TOOLS_OPTION = "--allowedTools"
# Each spelling claude --help lists for an option that takes a list of tools, by what its one value holds: the grants a
# session runs unasked, the tools it may not use, and the built-in tools it has. Each takes its list the same way, so
# each takes one value; only the grants are held to the pattern rules, since naming a tool to deny or to have approves
# nothing.
TOOL_OPTIONS = {
    ALLOWED_TOOLS_OPTION: "grants",
    "--allowed-tools": "grants",
    "--disallowedTools": "tools",
    "--disallowed-tools": "tools",
    "--tools": "tools",
}
GRANT_TEXT = re.compile(r"[A-Za-z_][\w-]*(?:\(.*\))?", re.DOTALL)
# The one function that joins a session's grants into the one --allowedTools value Claude Code advises, since it stops
# a launch on some lists given as several values.
GRANT_LIST = "tools.claude_grants.grant_list"


def shipped_skill_files(root: Path) -> list[Path]:
    """Each shipped skill's SKILL.md: a skill directory with deploy-meta."""
    skills = skills_by_name(root)
    found = (
        skills[metadata.stem]
        for metadata in file_presence.matching(root / "deploy-meta", "*.json")
        if metadata.stem in skills
    )
    return sorted((directory / "SKILL.md" for directory in found), key=lambda path: path.parent.name)


def repository_skill_files(root: Path) -> list[Path]:
    """Each repository skill's SKILL.md under .claude/skills, which the shipped-skill policies hold too."""
    return sorted(file_presence.matching(root / REPOSITORY_SKILLS, "*/SKILL.md"), key=lambda path: path.parent.name)


def skill_grant_problems(
    root: Path, skill_files: list[Path] | None = None, own: Callable[[str], object] = OWN_SCRIPT_COMMAND.search
) -> list[str]:
    """Report shell grants that cover every command or one shell only, a sibling's folder rather than its scripts,
    a path a * continues, such as the skill's own scripts/*, rather than a script by name, or a program with no
    script, such as python *, grants no step uses, own-script commands left ungranted, grants that pre-approve a
    script that starts code from the target repository, shell patterns that match no command the skill shows, and any
    grant in a hidden skill, which no turn starts. A grant counts as used only where a step names its tool: prose that
    only implies it, such as "read the file" for Read, names an action a script may take as well as the agent. A
    shell grant is used by the commands its pattern matches, which the idle check holds. A command is read from every
    fence Markdown allows and from each code span outside one that runs a script.

    The rules are the audit-skill inventory's, so the audit and this policy cannot disagree. A shipped skill's
    own scripts run through ${CLAUDE_SKILL_DIR}; a repository skill's are the repository's tools and tests, which
    `own` tells from a command, as runs_repository_script does.
    """
    skills = shipped_skill_files(root) if skill_files is None else skill_files
    if not skills:
        return [nothing_read("skill's SKILL.md", "skill grant")]
    problems: list[str] = []
    for skill_md in skills:
        name = skill_md.relative_to(root).as_posix()
        found = skill_inventory.tools(skill_md)
        for line in found:
            kind, _, detail = line.partition(" ")
            if kind == "HIDDEN_ALLOWED":
                problems.append(
                    f"{name} is hidden, so no turn starts it and its allowed-tools approve nothing; see {GRANTS_DOC}"
                )
            elif kind == "IDLE_ALLOWED":
                problems.append(
                    f"{name} grants {detail}, which matches no command in its fences or code spans; see {GRANTS_DOC}"
                )
            elif (problem := pattern_problem(name, kind, detail)) is not None:
                problems.append(problem)
            elif kind == "UNUSED_ALLOWED":
                problems.append(f"{name} grants {detail}, which no step uses; see {GRANTS_DOC}")
            elif kind == "IMPLIED" and (tool_line := detail.split(" "))[0] not in skill_inventory.SHELL_TOOLS:
                tool, number = tool_line
                problems.append(
                    f"{name}:{number} implies {tool}, which it grants, but no step names it; name the tool in the "
                    f"step that uses it, or drop the grant; see {GRANTS_DOC}"
                )
            elif kind == "MISSING_ALLOWED" and detail.split(" ")[0] == "Bash":
                problems.append(f"{name}:{detail.split(' ')[1]} runs a command without a shell grant; see {GRANTS_DOC}")
            elif kind == "UNGRANTED" and own(detail.split(" ", 2)[2]):
                tool, number, command = detail.split(" ", 2)
                problems.append(f"{name}:{number} no {tool} grant covers {command}; see {GRANTS_DOC}")
            elif kind == "GRANTED_REPOSITORY_CODE":
                tool, number, command = detail.split(" ", 2)
                problems.append(
                    f"{name}:{number} a {tool} grant pre-approves {command}, which runs code from the target "
                    f"repository; see {GRANTS_DOC}"
                )
            elif kind == "EXPANDS":
                number, command = detail.split(" ", 1)
                problems.append(
                    f"{name}:{number} expands a shell variable, so it always prompts: {command}; see {GRANTS_DOC}"
                )
    return problems


def status_line_problems(root: Path, skill_files: list[Path] | None = None) -> list[str]:
    """Report each status line a skill's Markdown and its scripts disagree on: a line a script the skill runs prints
    whose first word the Markdown never names, a status word the Markdown names as output that none of the scripts
    the skill reaches prints, an exit code it states that none of them uses, or none uses as far as the inventory
    reads when one of them exits with a code the inventory cannot read, and a command naming a script that does not
    exist, which fails on every run and whose lines go uncompared.

    The comparison is the audit-skill inventory's status_lines, so the audit and this policy cannot disagree: a kind
    of line the policy does not read, which STATUS_LINE_KINDS names, fails by its line rather than passing unread. A
    line the agent need not act on is named as such in the Markdown, which is how a reader learns it needs nothing.
    An UNREAD_EXIT line has no finding of its own, as audit-skill's SKILL.md says: it names an exit an EXIT_UNREAD
    rests on by its expression as written, which may hold spaces, so it is passed over before a line is split.
    """
    tops = (root, root.resolve())

    def shown(text: str) -> str:
        """A path the inventory printed, from the repository root when it lies under the root as given or resolved."""
        path = Path(text)
        found = (relative_within(path, top) for top in tops)
        return next((relative.as_posix() for relative in found if relative is not None), text)

    files = [*shipped_skill_files(root), *repository_skill_files(root)] if skill_files is None else skill_files
    if not files:
        return [nothing_read("skill's SKILL.md", "status line")]
    problems: list[str] = []
    readings = skill_inventory.ScriptReadings()  # this run's own, so no reading outlives the files it was made from
    for skill_md in files:
        for line in skill_inventory.status_lines(skill_md.parent, readings):
            kind, _, detail = line.partition(" ")
            if kind == "UNREAD_EXIT":
                continue
            if kind not in STATUS_LINE_KINDS:
                problems.append(
                    f"{shown(skill_md.as_posix())}: the audit-skill inventory reports {line!r}, a kind of status line "
                    "this policy does not read, so the audit and validation would disagree on it; read it in "
                    "status_line_problems as audit-skill's SKILL.md reads it"
                )
                continue
            # Each kind read here ends in a path, a line number, and a word or a script, none of which holds a space,
            # so the detail splits from the right and a path holding one stays whole.
            path, number, word = detail.rsplit(" ", 2)
            where = f"{shown(path)}:{number}"
            if kind == "SCRIPT_MISSING":
                problems.append(
                    f"{where} runs {word}, which does not exist, so the command fails on every run; correct the path "
                    f"or add the script; see {RESULTS_DOC}"
                )
            elif kind == "UNEXPLAINED":
                problems.append(
                    f"{where} prints a line starting {word}, which {shown(skill_md.as_posix())} never names; name it "
                    f"where the agent acts on it, or say why the agent need not; see {RESULTS_DOC}"
                )
            elif kind == "UNPRINTED" and shown(path) not in STATUS_WORDS_ELSEWHERE:
                problems.append(
                    f"{where} names {word} as output, which no script the skill reaches prints; see {RESULTS_DOC}"
                )
            elif kind == "EXIT_MISMATCH":
                problems.append(
                    f"{where} states exit code {word}, which no script the skill reaches exits with; see {RESULTS_DOC}"
                )
            elif kind == "EXIT_UNREAD":
                problems.append(
                    f"{where} states exit code {word}, which no exit the inventory reads gives, and a script the "
                    f"skill reaches exits with a code the inventory cannot read; give that exit an int literal, or a "
                    f"constant bound to one in the script, a script beside it, or ejryan89-skill-core's, and end a "
                    f"Bash script on an exit given digits, without errexit, a bare exit, or an exec; see "
                    f"{RESULTS_DOC}"
                )
    return problems


def suite_profile_word_problems(root: Path) -> list[str]:
    """Report each status word a file of STATUS_WORDS_ELSEWHERE names as output that no script its owner reaches prints,
    and each such file that is missing. The inventory reads the words as it reads the owner's own Markdown: from a
    copy, under a temporary folder, of the owner's folder and ejryan89-skill-core's scripts, with each file among the
    copy's references, so a word the owner stops printing fails here as it would in the owner's SKILL.md."""
    problems: list[str] = []
    owners: dict[str, list[str]] = {}
    for relative, (owner, profile) in STATUS_WORDS_ELSEWHERE.items():
        if file_presence.is_present(root / relative):
            owners.setdefault(owner, []).append(relative)
        else:
            problems.append(
                f"{relative} is a file of the suite profile {profile} and is missing, so the words it names cannot be "
                f"held to {owner}'s scripts"
            )
    ignored = shutil.ignore_patterns("__pycache__")
    for owner, files in owners.items():
        with tempfile.TemporaryDirectory() as temporary:
            skills = Path(temporary) / "skills"
            shutil.copytree(root / "skills" / owner, skills / owner, ignore=ignored)
            core = Path("ejryan89-skill-core") / "scripts"
            shutil.copytree(root / "skills" / core, skills / core, ignore=ignored)
            copies: dict[str, str] = {}
            for index, relative in enumerate(files):
                copy = skills / owner / SUITE_PROFILE_COPIES / f"{index}-{Path(relative).name}"
                copy.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(root / relative, copy)
                copies[copy.resolve().as_posix()] = relative
            for line in skill_inventory.status_lines(skills / owner):
                kind, _, detail = line.partition(" ")
                if kind != "UNPRINTED":
                    continue
                path, number, word = detail.rsplit(" ", 2)
                original = copies.get(Path(path).resolve().as_posix())
                if original is not None:
                    problems.append(
                        f"{original}:{number} names {word} as output, which no script {owner} reaches prints; see "
                        f"{RESULTS_DOC}"
                    )
    return problems


def pattern_problem(name: str, kind: str, detail: str) -> str | None:
    """The problem an inventory line reports about one grant's own pattern, whoever grants it, or None for a line of
    another kind."""
    if kind == "UNSCOPED_ALLOWED":
        return f"{name} grants {detail} for every command; see {GRANTS_DOC}"
    if kind == "UNPAIRED_ALLOWED":
        return f"{name} grants {detail} in one shell only; see {GRANTS_DOC}"
    if kind == "SIBLING_FOLDER_ALLOWED":
        return f"{name} grants {detail}, a sibling skill's folder rather than one script by name; see {GRANTS_DOC}"
    if kind == "OPEN_PATH_ALLOWED":
        return (
            f"{name} grants {detail}, whose * continues a path, so it reaches every skill's scripts through "
            f"..; grant each script by name; see {GRANTS_DOC}"
        )
    if kind == "NO_SCRIPT_ALLOWED":
        return (
            f"{name} grants {detail}, whose text before its * runs no script and names no git or gh subcommand, so it "
            f"pre-approves any code the * supplies; grant each script by name; see {GRANTS_DOC}"
        )
    return None


def _strings(node: ast.AST) -> list[ast.Constant | ast.JoinedStr]:
    """Each string a node holds, an f-string whole rather than its parts."""
    if isinstance(node, ast.JoinedStr) or (isinstance(node, ast.Constant) and isinstance(node.value, str)):
        return [node]
    return [string for child in ast.iter_child_nodes(node) for string in _strings(child)]


def _text(node: ast.AST) -> str | None:
    """A string's text, each value an f-string fills in read as its name in braces, or None for anything else."""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if not isinstance(node, ast.JoinedStr):
        return None
    parts = []
    for part in node.values:
        if isinstance(part, ast.FormattedValue):
            value = part.value
            parts.append(f"{{{ast.unparse(value) if isinstance(value, ast.Name | ast.Attribute) else 'value'}}}")
        else:
            parts.append(str(part.value) if isinstance(part, ast.Constant) else "")
    return "".join(parts)


def _function_grants(function: ast.FunctionDef) -> list[str] | None:
    """The grants a module function builds, each string in its body but its docstring, or None when one is not a
    whole grant, so the policy cannot read what it returns."""
    body = function.body[1:] if ast.get_docstring(function) is not None else function.body
    texts = [_text(string) for statement in body for string in _strings(statement)]
    grants = [text for text in texts if text is not None and GRANT_TEXT.fullmatch(text)]
    return grants if grants and len(grants) == len(texts) else None


def _passed_grants(values: list[ast.expr], functions: dict[str, ast.FunctionDef]) -> tuple[list[str], list[str]]:
    """The grants the values after --allowedTools pass, up to the next option, and the source of each value this
    policy cannot read as grants: a string or f-string that is one whole grant, or a starred call of a module function
    each string of which is one."""
    grants: list[str] = []
    unreadable: list[str] = []
    for value in values:
        text = _text(value)
        if text is not None and text.startswith("--"):
            break
        if text is not None and GRANT_TEXT.fullmatch(text):
            grants.append(text)
            continue
        called = value.value if isinstance(value, ast.Starred) else None
        if isinstance(called, ast.Call) and isinstance(called.func, ast.Name) and called.func.id in functions:
            built = _function_grants(functions[called.func.id])
            if built is not None:
                grants += built
                continue
        unreadable.append(ast.unparse(value))
    return grants, unreadable


def _option_values(values: list[ast.expr]) -> list[ast.expr]:
    """The values a command line gives an option: those before the next option."""
    taken: list[ast.expr] = []
    for value in values:
        text = _text(value)
        if text is not None and text.startswith("--"):
            break
        taken.append(value)
    return taken


def _joined_grants(argument: ast.expr, functions: dict[str, ast.FunctionDef]) -> tuple[list[str], list[str]]:
    """The grants grant_list joins: a list or a tuple of them, each read as a value after --allowedTools is, or a call
    of a module function each string of which is one, with the source of what this policy cannot read as grants."""
    if isinstance(argument, ast.List | ast.Tuple):
        return _passed_grants(argument.elts, functions)
    if isinstance(argument, ast.Call) and isinstance(argument.func, ast.Name) and argument.func.id in functions:
        built = _function_grants(functions[argument.func.id])
        if built is not None:
            return built, []
    return [], [ast.unparse(argument)]


# The constants a tools/ module names Python by, as its imports resolve them, which run the interpreter every shipped
# skill's grant names by the {{PYTHON}} token; and a grant whose program an f-string fills in, read as the hole's name.
PYTHON_CONSTANTS = frozenset({"deployer.platform_support.PYTHON", "executable_locator.PYTHON"})
PROGRAM_HOLE = re.compile(r"\A(?:Bash|PowerShell)\(\{([A-Za-z_][\w.]*)\}")


def _as_skill_grant(grant: str, aliases: dict[str, str]) -> str:
    """The grant as a skill writes it: a program filled in from one of PYTHON_CONSTANTS, through the module's imports,
    read as the {{PYTHON}} token, so the grant rules read the script after it as the one Python runs. A program filled
    in from any other value names no interpreter the rules know, so they read it as running no script."""
    hole = PROGRAM_HOLE.match(grant)
    if hole is None:
        return grant
    first, dot, rest = hole.group(1).partition(".")
    if f"{aliases.get(first, first)}{dot}{rest}" not in PYTHON_CONSTANTS:
        return grant
    return f"{grant[: hole.start(1) - 1]}{{{{PYTHON}}}}{grant[hole.end(1) + 1 :]}"


def tool_grant_problems(root: Path) -> list[str]:
    """Report each grant a tools/ module passes to a Claude Code session with --allowedTools that the skill grant
    rules refuse, each value after the option this policy cannot read as grants, and each of TOOL_OPTIONS given other
    than one value.

    A session started with these grants runs them without asking, as a skill's allowed-tools do, so they are held to
    the same rules: each script by its path, never a * that continues one, in both shells. Each option of TOOL_OPTIONS
    takes one value, since Claude Code stops a launch on some lists given as several, so none, more than one, a
    starred call that spreads into several, or the option fused to its value by =, which this does not read, is
    refused. A grant option's value is one whole grant, a string or an f-string, or a call of GRANT_LIST, through the
    module's imports, on a list or a tuple of such strings or on a call of a function the module defines, each string
    of which, but its docstring, is one; a value an f-string fills in is read as its name, so the module fills in no
    text that holds a *, and a program filled in from one of PYTHON_CONSTANTS as the {{PYTHON}} token
    (_as_skill_grant). Not read, a stated limit no module here writes: a command built by appending or extending,
    as `command.append("--allowedTools")`, since the option and its value are then no list or tuple's items.
    """
    problems: list[str] = []
    modules = file_presence.matching(root / "tools", "**/*.py")
    if not modules:
        return [nothing_read("module under tools/", "tool grant")]
    for _, name, tree in python_trees(modules, root, problems):
        functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
        aliases = import_aliases(tree)
        for display in ast.walk(tree):
            if not isinstance(display, ast.List | ast.Tuple):
                continue
            for index, item in enumerate(display.elts):
                text = _text(item)
                where = f"{name}:{item.lineno}"
                fused = next((option for option in TOOL_OPTIONS if text and text.startswith(f"{option}=")), None)
                if fused is not None:
                    problems.append(
                        f"{where} passes {text!r} to Claude Code, {fused} fused to its value by =, which this policy "
                        f"cannot read; give {fused} its one value as the item after it; see {GRANTS_DOC}"
                    )
                elif text in TOOL_OPTIONS:
                    problems += _tool_option_problems(where, text, display.elts[index + 1 :], functions, aliases)
    return problems


def _tool_option_problems(
    where: str, option: str, after: list[ast.expr], functions: dict[str, ast.FunctionDef], aliases: dict[str, str]
) -> list[str]:
    """What tool_grant_problems refuses in the one value `option`, at `where`, takes from the items `after` it."""
    noun = TOOL_OPTIONS[option]
    values = _option_values(after)
    if not values:
        return [
            f"{where} passes no value to {option}; give it the {noun} as one value with {GRANT_LIST}; see {GRANTS_DOC}"
        ]
    if len(values) > 1 or isinstance(values[0], ast.Starred):
        sources = ", ".join(ast.unparse(value) for value in values)
        return [
            f"{where} passes {sources} to {option} as separate values, which Claude Code stops a launch on for some "
            f"lists; join the {noun} into one value with {GRANT_LIST}; see {GRANTS_DOC}"
        ]
    if noun != "grants":
        return []
    value = values[0]
    joined = (
        isinstance(value, ast.Call)
        and qualified_name(value.func, aliases) == GRANT_LIST
        and len(value.args) == 1
        and not value.keywords
    )
    grants, unreadable = (
        _joined_grants(value.args[0], functions)
        if joined and isinstance(value, ast.Call)
        else _passed_grants([value], functions)
    )
    problems = [
        f"{where} passes {source} to {option}, which this policy cannot read as grants; write each grant as a string "
        f"or an f-string, in a list grant_list joins or returned from a function of the module; see {GRANTS_DOC}"
        for source in unreadable
    ]
    written = {_as_skill_grant(grant, aliases): grant for grant in grants}
    try:
        entries = frontmatter.allowed_entries(list(written))
        started = frontmatter.allowed_entries(grants)
    except frontmatter.FrontmatterError as error:
        return [*problems, f"{where} passes {option} grants that cannot be read: {error}; see {GRANTS_DOC}"]
    for line in skill_inventory.grant_findings(entries, []):
        kind, _, detail = line.partition(" ")
        problem = pattern_problem(where, kind, written.get(detail, detail))
        if problem is not None:
            problems.append(problem)
    return problems + prime(lambda: started_tool_problems(where, started))


def _skill_entries(
    root: Path, skill_files: list[Path], problems: list[str]
) -> Iterator[tuple[str, list[tuple[str, str | None]]]]:
    """Each skill's file name and its allowed-tools entries, with a problem added for one whose frontmatter or
    allowed-tools cannot be read, which is not given."""
    for skill_md in skill_files:
        name = skill_md.relative_to(root).as_posix()
        try:
            found = frontmatter.split(frontmatter.document_lines(frontmatter.document_text(skill_md)))
            document = frontmatter.Frontmatter(found[0] if found else [])
        except frontmatter.FrontmatterError as error:
            problems.append(f"{name}: its frontmatter cannot be read: {error}")
            continue
        try:
            entries = frontmatter.allowed_entries(document.value(frontmatter.ALLOWED_TOOLS_KEY))
        except frontmatter.FrontmatterError as error:
            problems.append(f"{name}: its allowed-tools cannot be read: {error}")
            continue
        yield name, entries


@dataclass(frozen=True)
class PythonStart:
    """What a command's words start Python on, as its interpreter reads them: the script, or the file of the module
    -m names, as the repository writes its path, `-` for standard input, empty for a program -c holds or for
    nothing; or the option the reading stopped at, one Python's catalogue in python_command_line does not name."""

    script: str
    stopped: str | None = None


def repository_path(word: str) -> str:
    """A path word as either shell reads it, in the repository's form: its quotes off, each backslash a slash, and
    each ./ that leads it taken off, so tools\\x.py and ./tools/x.py are tools/x.py."""
    path = word.strip("\"'").replace("\\", "/")
    while path.startswith("./"):
        path = path[len("./") :]
    return path


def python_start(words: Sequence[str]) -> PythonStart | None:
    """What a command's words start Python on, or None when its program is not Python by any name the interpreter
    answers to, in any case, with a path after either separator or .exe, as skill_scripts' PYTHON_PROGRAM reads one.
    The launcher's version selector, as -3, comes before Python's options; each flag, an option and the value it
    takes, and the flags behind one dash, the last of them -W or -X with its value joined or as the next word, are
    passed over as python_command_line reads them, until --, -m, -c, -, or the first other word ends them."""
    program = program_name(repository_path(words[0]).rpartition("/")[2]) if words else ""
    if not PYTHON_PROGRAM.fullmatch(program):
        return None
    rest = [word.strip("\"'") for word in words[1:]]
    if program.casefold() == LAUNCHER:
        rest = list(dropwhile(skill_inventory.LAUNCHER_VERSION.fullmatch, rest))
    index = 0
    while index < len(rest):
        word = rest[index]
        if word == "--":
            return PythonStart(repository_path(rest[index + 1]) if index + 1 < len(rest) else "")
        if word == "-" or not word.startswith("-"):
            return PythonStart(repository_path(word))
        if word in INTERPRETER_VALUE_OPTIONS or interpreter_flag(word):
            index += 2 if word in INTERPRETER_VALUE_OPTIONS else 1
            continue
        letters = word[1:].lstrip("".join(INTERPRETER_SHORT_FLAGS)) if not word.startswith("--") else ""
        if f"-{letters[:1]}" in INTERPRETER_JOINED_VALUES:
            index += 1 if letters[1:] else 2
            continue
        if letters[:1] == MODULE_OPTION:
            module = letters[1:] or (rest[index + 1] if index + 1 < len(rest) else "")
            return PythonStart(f"{module.replace('.', '/')}.py" if module else "")
        if letters[:1] == "c":
            return PythonStart("")
        return PythonStart("", word)
    return PythonStart("")


def plain_path(path: str) -> bool:
    """Whether a repository path spells the one path it names as written: no wildcard, no .. step, and nothing
    normalising drops, such as a dot segment, a doubled slash, or a trailing slash. Standing input, -, and the empty
    script of -c or of nothing are plain, as is a lone *, which stands for any script at all and is left to the
    grant check's NO_SCRIPT_ALLOWED."""
    if path in ("", "-", "*"):
        return True
    return not WILDCARD.search(path) and ".." not in path.split("/") and PurePosixPath(path).as_posix() == path


def _may_run_repository_script(path: str, folders: Sequence[str]) -> bool:
    """Whether a path may run a script of the repository's folders: one under them, or one whose spelling is no
    plain repository path, which may lead under them however it starts."""
    return _in_folders(path, folders) or not plain_path(path)


def _in_folders(path: str, folders: Sequence[str]) -> bool:
    """Whether a repository path is one of the repository's top folders or below one, as a folder Python runs by its
    __main__.py is."""
    return path.partition("/")[0] in folders


def runs_repository_script(command: str) -> bool:
    """Whether a repository skill's command runs the repository's own Python, a script or a module below a folder
    REPOSITORY_SCRIPT_FOLDERS names, its own scripts among them, as python_start reads its words, or a path no plain
    repository path is, which may lead there; one whose
    options python_start stops at runs it when a later word names such a path, which fails closed. A stated limit no
    skill's Markdown writes: a command whose program is not Python, as env python -B tools/x.py or uv run python
    tools/x.py, is not read as running the repository's Python, so it gets no UNGRANTED line; the session then asks
    before running it, since no grant covers it, which fails safe."""
    words = command.split()
    start = python_start(words)
    if start is None:
        return False
    if start.stopped is not None:
        return any(_may_run_repository_script(repository_path(word), REPOSITORY_SCRIPT_FOLDERS) for word in words[1:])
    return _may_run_repository_script(start.script, REPOSITORY_SCRIPT_FOLDERS)


def root_option_problems(root: Path, skill_files: list[Path]) -> list[str]:
    """Report each grant whose * covers a tools/ script's --root option that the script does not parse with
    tools/checkout.py's checkout_root, so the grant would pre-approve the tool writing into any directory, the
    deployer's skills directories included. The script is the one python_start reads the grant running; a grant that
    names a present tools/ script but whose start this does not read, one whose options python_start stops at, one
    that runs the script as its program, or one whose program is not Python, as env, uv run, or nice before it, is
    refused, since that script may be what it runs, and so is one whose start this does not read that names a .py
    file by a path no plain repository path is (a stated limit: another word there, as t* or repos/*/pulls, is not
    read as a path, since a wrapper's arguments need not be paths); so is one that starts a path under tools/ other
    than one tool by name, as a subfolder's script, or a path no plain repository path is, as t*/x.py, */x.py,
    tools/./x.py, tools//x.py, or scripts/../tools/x.py, which Claude Code may match to a tool whose --root the *
    covers. A lone * is left to the grant check's NO_SCRIPT_ALLOWED."""
    if not skill_files:
        return [nothing_read("repository skill's SKILL.md", "--root grant")]
    problems: list[str] = []
    for name, entries in _skill_entries(root, skill_files, problems):
        for tool, pattern in entries:
            words = pattern.split() if pattern is not None and "*" in pattern else []
            start = python_start(words)
            if start is None or start.stopped is not None:
                named = next(
                    (
                        path
                        for word in words
                        if (
                            GRANTED_TOOL.fullmatch(path := repository_path(word))
                            and file_presence.is_present(root / path)
                        )
                        or (path.endswith(PYTHON_SUFFIX) and not plain_path(path))
                    ),
                    None,
                )
                if named is not None:
                    grant = named if GRANTED_TOOL.fullmatch(named) else f"{TOOLS_FOLDER}/<name>.py"
                    problems.append(
                        f"{name} grants {tool}({pattern}), whose * may cover {named} {ROOT_OPTION}: it "
                        f"{_unread_start(words, named, start)}, so which script it runs is not known; grant the tool "
                        f"as python -B {grant}; see {GRANTS_DOC}"
                    )
            elif not plain_path(start.script) or (
                _in_folders(start.script, (TOOLS_FOLDER,)) and not GRANTED_TOOL.fullmatch(start.script)
            ):
                reason = UNDER_TOOLS if plain_path(start.script) else UNPLAIN
                problems.append(
                    f"{name} grants {tool}({pattern}), whose * may cover {start.script} {ROOT_OPTION}: it runs "
                    f"{start.script}, {reason}, so which script it runs is not known; grant the tool as "
                    f"python -B {TOOLS_FOLDER}/<name>.py; see {GRANTS_DOC}"
                )
            elif (
                GRANTED_TOOL.fullmatch(start.script)
                and file_presence.is_present(root / start.script)
                and unbounded_root_option(root / start.script)
            ):
                problems.append(
                    f"{name} grants {tool}({pattern}), whose * covers {start.script} {ROOT_OPTION}, which it does not "
                    f"parse with {CHECKOUT_PARSER}; bound the option or grant the forms the skill runs; "
                    f"see {GRANTS_DOC}"
                )
    return problems


def _unread_start(words: Sequence[str], named: str, start: PythonStart | None) -> str:
    """Why a grant that names a tools/ script is not read as starting Python on it: an option of Python's the reading
    stops at, the script run as the program itself, by the interpreter its first line names, or another program
    before it, such as env, uv, or nice, which may run it as Python by any route."""
    if start is not None:
        return f"names {named} after {start.stopped!r}, an option of Python's this cannot read"
    if repository_path(words[0]) == named:
        return f"runs {named} itself, by the interpreter its first line names, not as this reads Python"
    return f"names {named} after {words[0]!r}, a program this does not read as Python"


def unbounded_root_option(script: Path) -> bool:
    """Whether a script declares the --root option with a type other than the checkout check, or with none, or cannot
    be read to tell."""
    try:
        tree = parse_python(script)
    except UnreadablePython:
        return True
    aliases = import_aliases(tree)
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "add_argument"
            and any(isinstance(argument, ast.Constant) and argument.value == ROOT_OPTION for argument in node.args)
        ):
            continue
        parser = next((keyword.value for keyword in node.keywords if keyword.arg == "type"), None)
        if parser is None or qualified_name(parser, aliases) != CHECKOUT_PARSER:
            return True
    return False


def repository_code_declaration_problems(root: Path) -> list[str]:
    """Report each RUNS_REPOSITORY_CODE declaration the inventory would not read, and each in a script that starts
    no process.

    The inventory leaves a command ungranted only for a script whose module-level declaration is a non-empty string,
    so a declaration of another shape would fail silently, and one in a script that starts nothing is stale.
    """
    declaration = skill_inventory.REPOSITORY_CODE_DECLARATION
    problems: list[str] = []
    scripts = sorted(
        [
            *file_presence.matching(root / "skills", "**/*.py"),
            *file_presence.matching(root / REPOSITORY_SKILLS, "**/*.py"),
        ],
        key=path_order,
    )
    if not scripts:
        return [nothing_read("skill script", "repository code declaration")]
    for script, name, tree in python_trees(scripts, root, problems):
        # Every statement that binds the name in any form, as module_assignments reads one: a chained, unpacking,
        # or augmented assignment the inventory reads as no declaration is refused, not passed unseen.
        assigned = [
            node for node in ast.walk(tree) if isinstance(node, ast.stmt) and declaration in assigned_names(node)
        ]
        if not assigned:
            continue
        if len(assigned) != 1 or assigned[0] not in tree.body or not skill_inventory.runs_repository_code(script):
            problems.append(f"{name}: {declaration} must be one module-level assignment of a non-empty reason")
        problems += command_reader(script).problems(name)
        if not any(may_start_a_process(module) for module in run_with(root, script)):
            problems.append(f"{name}: declares {declaration} but starts no process; remove the declaration")
    return problems


@functools.cache
def _imports(source: str) -> frozenset[str]:
    """The modules Python source imports, read once for each content in a validation run, or UnreadablePython."""
    parse_source(source, "<imports>")
    return frozenset(imported_names(source))


def run_with(root: Path, script: Path) -> list[Path]:
    """The modules a skill's script runs with: itself and each module it imports by its bare name, directly or through
    another, from the first of the folders `import_folders` gives that holds it, in the order found. A module no
    policy can read is given with its imports unread; the callers read every skill's scripts, so they report it."""
    folders = [
        root / folder for folder in import_folders(root, PurePosixPath(script.parent.relative_to(root).as_posix()))
    ]
    found: list[Path] = []
    pending = [script]
    while pending:
        module = pending.pop(0)
        if module in found:
            continue
        found.append(module)
        try:
            names = _imports(python_source(module))
        except UnreadablePython:
            continue
        for imported in sorted(names):
            held = next(
                (
                    each / f"{imported}.py"
                    for each in folders
                    if file_presence.is_present(each / f"{imported}.py", other_is_absent=True)
                ),
                None,
            )
            if held is not None:
                pending.append(held)
    return found


def may_start_a_process(module: Path) -> bool:
    """Whether a module starts a process, or is one no policy can read, which cannot be shown to start none."""
    try:
        return command_reader(module).starts_process()
    except UnreadablePython:
        return True


def repository_tool_problems(root: Path, marked: Mapping[str, str] = REPOSITORY_CODE_TOOLS) -> list[str]:
    """Report each skill's entry point, a script with a `__main__` block, that starts a program and runs with a module
    naming a tool `marked` holds, and does not declare RUNS_REPOSITORY_CODE.

    Such a tool runs code the target repository names wherever it starts, so an entry point that may start it is one
    no grant may cover, which the declaration lets the grant policy hold. The start and the name are read across the
    modules the entry point runs with, since a skill builds a command in one module and starts it through another.
    A program the command reader cannot read is client_command_problems' to refuse, in every skill's scripts.

    A stated limit: what a script under tools/ that a repository skill grants starts is not read, since run_with
    follows no import from the tools or deployer packages; no module under tools/ names such a tool.
    """
    declaration = skill_inventory.REPOSITORY_CODE_DECLARATION
    problems: list[str] = []
    scripts = sorted(
        [
            *file_presence.matching(root / "skills", "**/*.py"),
            *file_presence.matching(root / REPOSITORY_SKILLS, "**/*.py"),
        ],
        key=path_order,
    )
    if not scripts:
        return [nothing_read("skill script", "repository code tool")]
    for script, name, tree in python_trees(scripts, root, problems):
        if not main_blocks(tree) or skill_inventory.runs_repository_code(script):
            continue
        modules = run_with(root, script)
        if not any(may_start_a_process(module) for module in modules):
            continue
        for module in modules:
            try:
                named = command_reader(module).named(marked)
            except UnreadablePython:
                continue
            for tool in sorted(named):
                where = module.relative_to(root).as_posix()
                problems.append(
                    f"{name}: starts a program, and {where} names {tool}, whose start runs code the target repository"
                    f" names ({marked[tool]}); declare {declaration} so no grant covers it"
                )
    return problems


def started_tool_problems(
    where: str, entries: list[tuple[str, str | None]], marked: Mapping[str, str] = REPOSITORY_CODE_TOOLS
) -> list[str]:
    """Report each shell grant given at `where` whose command starts a tool `marked` holds, by its name or a path."""
    readers = {"Bash": shell_program_names, "PowerShell": powershell_program_names}
    grants = [(shell, pattern) for shell, pattern in entries if shell in readers and pattern is not None]
    return [
        f"{where} grants {shell}({pattern}), which starts {tool}, whose start runs code the target repository"
        f" names ({marked[tool]}); leave the command to prompt; see {GRANTS_DOC}"
        for shell, pattern in grants
        for tool in sorted(readers[shell](pattern) & set(marked))
    ]


def repository_tool_grant_problems(
    root: Path, skill_files: list[Path], marked: Mapping[str, str] = REPOSITORY_CODE_TOOLS
) -> list[str]:
    """Report each grant of a skill whose command starts a tool `marked` holds.

    A stated limit: a granted `.sh` or `.ps1` script that starts such a tool is not read, since only a Python script
    can state RUNS_REPOSITORY_CODE; no skill holds a shell script that starts one."""
    if not skill_files:
        return [nothing_read("skill's SKILL.md", "repository tool grant")]
    problems: list[str] = []
    grants = list(_skill_entries(root, skill_files, problems))
    # Every skill's PowerShell grants are read in one pwsh start.
    return problems + prime(
        lambda: [problem for name, entries in grants for problem in started_tool_problems(name, entries, marked)]
    )


def repository_skill_problems(root: Path) -> list[str]:
    """Report each repository skill under .claude/skills whose .agents/skills shim is missing or differs from what
    tools/skill_shims.py writes, each file in a shim folder the tool does not write, and each stray shim.

    Codex and Copilot CLI read .agents/skills, so a shim must carry the skill's own frontmatter, which they read before
    choosing it, point to the skill as the authoritative workflow, and, for a skill only the user starts, hold the
    agents/openai.yaml policy Codex reads instead of the frontmatter; the tool is the one writer of all three.
    """
    from tools import skill_shims

    problems = skill_shims.problems(root)
    if not problems and not repository_skill_directories(root):
        return [nothing_read("repository skill", "skill shim")]
    return problems


def description_problems(root: Path, skill_files: list[Path]) -> list[str]:
    """Report descriptions a runtime adapter would refuse, and model-invocable ones that never say when to start.

    The rules are the renderer's and the skill reference's, which hold every shipped skill as it deploys.
    """
    from deployer.errors import DeployError
    from tools import skill_reference

    if not skill_files:
        return [nothing_read("skill's SKILL.md", "description")]
    problems: list[str] = []
    for skill_md in skill_files:
        name = skill_md.relative_to(root).as_posix()
        try:
            description, _, user_only = render._adapter_frontmatter(skill_md.parent.name, skill_md.read_bytes())
        except DeployError as exc:
            problems.append(f"{name}: {exc.lines[0].removeprefix('ERROR: ')}")
            continue
        if not user_only and not skill_reference.says_when(description):
            problems.append(f"{name}: the model may start it, so its description must {skill_reference.WHEN_RULE}")
    return problems


# A code span that starts a skill as a user types it in Claude Code and Copilot CLI, and Claude Code's tool for it as a
# code span writes it.
TYPED_START = re.compile(r"/([\w-]+)(?:\s|$)")
SKILL_TOOL = "`Skill`"
SKILL_TOOL_RUNTIME = "Claude Code"


def runtime_wording_problems(root: Path) -> list[str]:
    """Report each start of a skill in a repository skill's Markdown in a form some runtimes do not read: a code span
    `/<name>` for a skill this source holds, which Codex does not read, and a sentence that names the `Skill` tool in a
    code span without naming Claude Code, the one runtime that has it. A step may name the tool beside its runtime, as
    in "start `<name>`, in Claude Code through the `Skill` tool", which the grant policy needs to count a `Skill` grant
    as used. A sentence is read as skill_layout's page_sentences gives it, and reported at its block's first line.

    Limits: a `/<name>` that describes what a Claude Code session did, rather than telling the agent what to do, is
    refused too, since the text alone does not say which it is; name the skill without the slash there. A sentence
    that names Claude Code passes whatever it says of the tool, so one that sends every runtime to Claude Code's tool
    is not refused; no repository skill writes one. A code block, such as a quoted transcript, is not read, nor is text
    outside a code span. User documentation, which gives each runtime's own form, is not read."""
    files = sorted(
        file_presence.matching(root / REPOSITORY_SKILLS, "*/**/*.md"),
        key=lambda path: path.relative_to(root).as_posix(),
    )
    if not files:
        return [nothing_read("repository skill's Markdown", "code span")]
    held = {*skills_by_name(root), *(path.parent.name for path in repository_skill_files(root))}
    problems: list[str] = []
    for path in files:
        name = path.relative_to(root).as_posix()
        text = path.read_text(encoding="utf-8")
        for index, span in prose_code_spans(text_lines(text)):
            typed = TYPED_START.match(span)
            if typed is not None and typed[1] in held:
                problems.append(
                    f'{name}:{index + 1} starts {typed[1]} as `/{typed[1]}`; write "start `{typed[1]}`", which every '
                    f"runtime can follow; see {VALIDATION_DOC}"
                )
        problems += [
            f"{name}:{block.start + 1} names the {SKILL_TOOL} tool in a sentence that does not name "
            f'{SKILL_TOOL_RUNTIME}, the one runtime that has it; write "start `<name>`", which every runtime can '
            f"follow; see {VALIDATION_DOC}"
            for block, sentence in page_sentences(text)
            if SKILL_TOOL in sentence and SKILL_TOOL_RUNTIME not in sentence
        ]
    return problems


class SkillGrantsPolicies(unittest.TestCase):
    def test_skill_reference_matches_the_skills(self) -> None:
        # docs/skills.md is generated from each skill's frontmatter and metadata, so a skill change that does not
        # rerun tools/skill_reference.py --write leaves the reference describing a skill that no longer exists.
        from tools import skill_reference

        self.assertEqual([], skill_reference.problems(REPOSITORY_ROOT))

    def test_runtime_prompt_samples_match_what_the_skills_render(self) -> None:
        # audit-skill measures the prompt a skill's script writes for a subagent from its rendered sample, so a
        # prompt change that does not rerun tools/runtime_prompts.py --write has the audit measure a prompt no run sees.
        from tools import runtime_prompts

        self.assertEqual([], runtime_prompts.problems(REPOSITORY_ROOT))

    def test_the_skill_audit_reviewer_s_rules_match_audit_skill_s(self) -> None:
        # review-prs' skill-audit reviewer judges by core's copy of audit-skill's rules, so a rule change that does not
        # rerun tools/audit_rules.py --write has the reviewer judge by rules the audit no longer applies.
        from tools import audit_rules

        self.assertEqual([], audit_rules.problems(REPOSITORY_ROOT))

    def test_repository_skills_have_matching_shims(self) -> None:
        self.assertEqual([], repository_skill_problems(REPOSITORY_ROOT))

    def test_repository_skills_meet_the_shipped_skill_policies(self) -> None:
        # A repository skill loads into every session here as a shipped one does, so the same rules hold it.
        skills = repository_skill_files(REPOSITORY_ROOT)
        self.assertTrue(skills)
        self.assertEqual([], embedded_program_problems(REPOSITORY_ROOT, REPOSITORY_SKILLS))
        self.assertEqual([], output_placeholder_problems(REPOSITORY_ROOT, REPOSITORY_SKILLS))
        self.assertEqual([], skill_grant_problems(REPOSITORY_ROOT, skills, runs_repository_script))
        self.assertEqual([], description_problems(REPOSITORY_ROOT, skills))

    def test_repository_skills_start_a_skill_in_words_every_runtime_can_follow(self) -> None:
        # Codex and Copilot CLI follow these files through the shims, and neither has Claude Code's Skill tool.
        self.assertEqual([], runtime_wording_problems(REPOSITORY_ROOT))

    def test_repository_tool_grants_cover_no_root_option_outside_a_checkout(self) -> None:
        # A tool's --root redirects every write it makes, so a grant whose * covers it must find the tool refusing a
        # directory that is not a checkout of this repository, such as a home whose .agents/skills the deployer owns.
        self.assertEqual([], root_option_problems(REPOSITORY_ROOT, repository_skill_files(REPOSITORY_ROOT)))

    def test_no_skill_grants_a_command_that_starts_a_tool_running_repository_code(self) -> None:
        # Such a tool runs what the target repository names wherever it starts, so each start waits for the user.
        skills = [*shipped_skill_files(REPOSITORY_ROOT), *repository_skill_files(REPOSITORY_ROOT)]
        self.assertEqual([], repository_tool_grant_problems(REPOSITORY_ROOT, skills))

    def test_repository_tools_grant_their_sessions_by_the_skill_grant_rules(self) -> None:
        # A tool that starts Claude Code with --allowedTools pre-approves those commands for the whole session, so a
        # * that continues a script's path there matches any file named like it, as it would in a skill's grants.
        self.assertEqual([], tool_grant_problems(REPOSITORY_ROOT))

    def test_skills_grant_only_scoped_twin_shell_patterns_that_cover_their_own_scripts(self) -> None:
        # allowed-tools pre-approves; a bare Bash would pre-approve every command in the turn that starts the skill.
        self.assertEqual([], skill_grant_problems(REPOSITORY_ROOT))

    def test_suite_profiles_name_only_the_words_their_owner_prints(self) -> None:
        self.assertEqual([], suite_profile_word_problems(REPOSITORY_ROOT))

    def test_skill_markdown_names_every_status_line_its_scripts_print(self) -> None:
        # The agent acts on a script's lines through its Markdown, so a line the Markdown never names is one the
        # agent meets unexplained, and a word or exit code it names that no script gives is one it waits for in vain.
        self.assertEqual([], status_line_problems(REPOSITORY_ROOT))

    def test_repository_code_declarations_are_read_and_current(self) -> None:
        # A script that starts code the target repository configures declares it, so the grant policy above can
        # hold its command ungranted; a declaration the inventory cannot read would let a grant cover it unnoticed.
        self.assertEqual([], repository_code_declaration_problems(REPOSITORY_ROOT))

    def test_entry_points_that_may_start_a_tool_running_repository_code_declare_it(self) -> None:
        # dotnet and dotnet-format run what the repository's global.json, project files, and packages name wherever
        # they start, so an entry point that may start one must be left ungranted, which its declaration holds.
        self.assertEqual([], repository_tool_problems(REPOSITORY_ROOT))
