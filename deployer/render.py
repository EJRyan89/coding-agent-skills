"""Render selected skills in memory and validate the rendered output."""

from __future__ import annotations

import re
import tempfile
import tomllib
import unicodedata
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import frontmatter
import json_reader
import json_writer
import private_folder
from agent_skills import CODEX_METADATA as CODEX_METADATA
from agent_skills import MAX_DESCRIPTION as MAX_DESCRIPTION
from bash_syntax import awaits_more
from double_quotes import QUOTE_BREAKS
from markdown_sections import DATA_FENCES, FENCE_LANGUAGES, TEXT_FENCES, Fence, find_fences, session_commands
from process_exit import stated_exit
from suite_names import is_suite_name
from text_lines import lines_and_breaks, program_lines, text_lines

from . import fsops, hashing, platform_support
from .arguments import CONFIGURE_COMMAND_LINE
from .config import DERIVED_SOURCES, DERIVED_VARIABLES, INTERPRETER_VARIABLES
from .errors import DeployError, SourceRefusal
from .source import AGENT_SKILLS_RULE, XML_TAG_REMEDY, Source, xml_tag

# What a token in a fence of a language the deployer knows no escaping for asks of the skill's author.
UNESCAPED_FENCE_REMEDY = "Write the example in a Bash, PowerShell, or Python fence."
# What a token in a fence under a label the deployer does not know asks of the skill's author.
UNKNOWN_FENCE_REMEDY = "Label the fence bash, powershell, or python if it holds commands, or text if it does not."
LONE_CR_REMEDY = "End each line of the source with LF or CRLF, not a lone CR, then retry."
# What a rendered JSON or TOML file that no longer parses asks of the skill's author.
RENDERED_PARSE_REMEDY = (
    'Correct that file in the source so it parses with its tokens substituted; see "Template values" in '
    "docs/adding-a-skill.md."
)
# What a token left unexpanded after rendering asks of the skill's author.
UNEXPANDED_REMEDY = (
    "Declare each token above in its skill's required_vars, or remove it from the source, where an agent may use only "
    'the interpreter token; see "Template values" in docs/adding-a-skill.md.'
)
# What a rendered Bash or PowerShell file or block that fails its syntax check or ShellCheck asks of the skill's author.
RENDERED_CHECK_REMEDY = "Correct the source the lines above name so its rendered form passes the check, then retry."
# What ShellCheck failing without a finding on any rendered file, such as on an error of its own, asks of the user.
SHELLCHECK_FAILED_REMEDY = "Check that ShellCheck runs, as 'shellcheck --version' shows, then retry."


def tool_failed_remedy(tool: str, program: str) -> str:
    """What a Bash syntax check or a PowerShell parse that failed without naming a rendered file asks of the user:
    printing nothing, or only lines of its own, it found nothing wrong with the source, so the step is the tool's,
    naming the program the deployer ran, which on Windows need not be the one on PATH."""
    return f"Check that the {tool} at {platform_support.normalize(program)} runs, then retry."


TOKEN = re.compile(r"\{\{([A-Z_][A-Z0-9_]*)\}\}")
SUFFIX_CONTEXT = {
    ".sh": "shell",
    ".bash": "shell",
    ".ps1": "powershell",
    ".py": "python",
    ".yml": "yaml",
    ".yaml": "yaml",
    ".json": "json",
    ".toml": "toml",
    ".md": "markdown",
    ".txt": "text",
}
# A fence's substitution context, by its label: the executable language or the data format ejryan89-skill-core's tables
# name it by, which are the tables validation reads fences by. A fence under one of its TEXT_FENCES labels is text, a
# token there rendering unchanged; any other label, and a fence with none, is UNKNOWN_FENCE, where a token is refused
# whatever its value, since the deployer cannot tell whether a reader runs that fence.
FENCE_CONTEXT = {
    **{label: language for language, labels in FENCE_LANGUAGES.items() for label in labels},
    **DATA_FENCES,
}
UNKNOWN_FENCE = "unknown"
# The executable languages whose quoting the renderer knows. A token in a fence of any other is refused whatever its
# value, since no escaping is known to keep the value literal there.
ESCAPED_LANGUAGES = frozenset({"shell", "powershell", "python"})
UNESCAPED_CONTEXTS = frozenset(FENCE_LANGUAGES) - ESCAPED_LANGUAGES
# PowerShell ends a double-quoted string at each quote of QUOTE_BREAKS, and a single-quoted one at each typographic
# single quote as at the ASCII one, which Bash, Python, and YAML keep.
UNSAFE_CHARACTERS = {
    "shell": "\"'$`\\\n\r",
    "powershell": "".join(QUOTE_BREAKS) + "'\u2018\u2019\u201a\u201b\n\r",
    "python": "\"'\\\n\r",
    "yaml": "\"'\\#\n\r",
}
SHELLCHECK_HEADER = "# shellcheck shell=bash\n# shellcheck disable=SC2034,SC2154\n"
# One ShellCheck command line's length, kept a margin below the platform's limit; more units run as further batches.
SHELLCHECK_COMMAND_BUDGET = platform_support.COMMAND_LINE_LIMIT - 1_024
# ShellCheck reads options from SHELLCHECK_OPTS and from a .shellcheckrc above each file it checks or in the home, so a
# setting outside the repository could turn its findings off. Every ShellCheck the repository runs is started by one of
# the runners tests/validation/skill_scripts.py's CHECKER_RUNNERS names, run_shellcheck here or validation's job, which
# builds it with shellcheck_command and starts it with SHELLCHECK_ENVIRONMENT over its environment.
SHELLCHECK_ENVIRONMENT = {"SHELLCHECK_OPTS": ""}
# Commands whose program the commands reader cannot read, by the scope that starts them, and why.
COMMANDS_ALLOWED = {
    "shellcheck_command": "builds the ShellCheck line for the runners, which start the program a caller located",
    "run_shellcheck": "the ShellCheck runner starts the program its caller located",
    "run_bash_syntax_check": "the Bash syntax runner starts the Bash its caller located",
    "validate_executables": "checks rendered content with the Bash, ShellCheck, and PowerShell _require_tools located",
}


def shellcheck_command(shellcheck: str, *arguments: str) -> list[str]:
    """A ShellCheck command line that reads no rc file, with `arguments` after it."""
    return [shellcheck, "--norc", *arguments]


def run_shellcheck(shellcheck: str, *arguments: str, cwd: Path | None = None) -> platform_support.ToolResult:
    """Run ShellCheck on `arguments`, reading no rc file and no SHELLCHECK_OPTS, in `cwd` when given."""
    return platform_support.run_tool(shellcheck_command(shellcheck, *arguments), SHELLCHECK_ENVIRONMENT, cwd=cwd)


def run_bash_syntax_check(bash: str, path: str, *, cwd: Path | None = None) -> platform_support.ToolResult:
    """Parse a Bash file with `bash -n`, running none of it, in `cwd` when given."""
    return platform_support.run_tool([bash, "-n", path], cwd=cwd)


# Filesystem writes that tests/run_validation.py allows outside deployer/fsops.py, with the reason.
FSOPS_ALLOWED = {
    "tempfile.TemporaryDirectory": "validate_executables checks rendered scripts in a throwaway directory under the "
    "system temporary directory, outside every managed root, and a failure there changes no deployed state",
}


ADAPTER_STAGING = ".agent-adapters"
AGENT_STAGING = ".claude-agents"


@dataclass
class Staged:
    skills: dict[str, dict[str, bytes]] = field(default_factory=dict)
    adapters: dict[str, dict[str, bytes]] = field(default_factory=dict)
    shared: dict[str, bytes] = field(default_factory=dict)
    agents: dict[str, bytes] = field(default_factory=dict)  # file name -> Claude Code subagent definition

    def skill_hash(self, name: str) -> str:
        return hashing.tree_hash(self.skills[name])

    def adapter_hash(self, name: str) -> str:
        return hashing.tree_hash(self.adapters[name])

    def shared_hash(self, name: str) -> str:
        return hashing.file_hash(self.shared[name])

    def agent_hash(self, name: str) -> str:
        return hashing.file_hash(self.agents[name])

    def logical_files(self) -> dict[str, bytes]:
        files: dict[str, bytes] = {}
        for name, tree in self.skills.items():
            files.update({f"{name}/{relative}": content for relative, content in tree.items()})
        for name, tree in self.adapters.items():
            files.update({f"{ADAPTER_STAGING}/{name}/{relative}": content for relative, content in tree.items()})
        files.update(self.shared)
        files.update({f"{AGENT_STAGING}/{name}": content for name, content in self.agents.items()})
        return files

    def write(self, staging_dir: Path) -> None:
        for logical, content in self.logical_files().items():
            _write(staging_dir / logical, content)
        fsops.make_directories(staging_dir / ADAPTER_STAGING)
        fsops.make_directories(staging_dir / AGENT_STAGING)


def _write(target: Path, content: bytes) -> None:
    fsops.make_directories(target.parent)
    fsops.write_file(target, content)


def _value_remedy(key: str) -> str:
    """What a value the renderer refuses asks of the user: a configured one is answered again, and a derived one is
    taken from where the deployer derives it."""
    if key in DERIVED_SOURCES:
        return DERIVED_SOURCES[key][1]
    return f"Run '{CONFIGURE_COMMAND_LINE}' to give {key} a value without it."


def _escape(key: str, value: str, context: str, logical: str) -> str:
    # An interpreter renders as a bare command word, so it is held to its fixed set in every context, never escaped.
    if key in INTERPRETER_VARIABLES and value not in INTERPRETER_VARIABLES[key]:
        raise DeployError(
            f"ERROR: Variable {key} cannot be substituted into {logical}: {value!r} is not one of "
            f"{', '.join(sorted(INTERPRETER_VARIABLES[key]))}",
            _value_remedy(key),
        )
    if context == UNKNOWN_FENCE:
        raise SourceRefusal(
            f"ERROR: Variable {key} cannot be substituted into {logical}: the deployer does not know its fence's "
            "label, so it cannot tell whether the fence is run",
            UNKNOWN_FENCE_REMEDY,
        )
    if context in UNESCAPED_CONTEXTS:
        raise SourceRefusal(
            f"ERROR: Variable {key} cannot be substituted into {logical}: the deployer knows no escaping for a "
            f"{context} fence",
            UNESCAPED_FENCE_REMEDY,
        )
    if context in ("json", "toml"):
        return json_writer.dumps(value, ensure_ascii=False)[1:-1]
    unsafe = UNSAFE_CHARACTERS.get(context, "")
    offending = next((char for char in value if char in unsafe), None)
    if offending is None and context == "yaml" and ": " in value:
        offending = ": "
    if offending is not None:
        raise DeployError(
            f"ERROR: Variable {key} cannot be safely substituted into {logical} "
            f"({context} context): value contains {offending!r}",
            _value_remedy(key),
        )
    return value


def _substitute(text: str, values: dict[str, str], context: str, logical: str) -> str:
    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            return match.group(0)
        return _escape(key, values[key], context, logical)

    return TOKEN.sub(replace, text)


def fence_context(fence: Fence) -> str:
    """A fence's substitution context, such as shell for ```bash, ~~~zsh, or ````console, text for a label of
    TEXT_FENCES, and UNKNOWN_FENCE for any other label and for none."""
    label = fence.language.casefold()
    if label in FENCE_CONTEXT:
        return FENCE_CONTEXT[label]
    return "text" if label in TEXT_FENCES else UNKNOWN_FENCE


def _body_start(text: str, logical: str) -> int:
    """The index of a Markdown file's first body line, as frontmatter's `document_lines` splits it: 0 when it has no
    frontmatter or one that is never closed. A frontmatter line a lone carriage return ends is refused, since Codex
    reads no frontmatter there, so the frontmatter's lines are the same whether a reader ends a line at CR, LF, and CRLF
    or at LF alone, and its body starts at the same index under both."""
    try:
        lines = frontmatter.document_lines(text)
    except frontmatter.FrontmatterError as exc:
        raise SourceRefusal(f"ERROR: {logical} cannot be read alike by every runtime: {exc}", LONE_CR_REMEDY) from None
    try:
        found = frontmatter.split(lines)
    except frontmatter.FrontmatterError:
        found = None  # An opening rule that is never closed is Markdown, not frontmatter.
    return found[1] if found is not None else 0


def _line_contexts(lines: list[str], start: int) -> list[str]:
    """Each line's substitution context: yaml in the frontmatter, the lines before `start`, its fence's context in a
    fence's body, and text for an opening or closing line and for prose."""
    # The frontmatter is YAML, and the deployer re-reads it to write the runtime adapters.
    contexts = ["yaml"] * start + ["text"] * (len(lines) - start)
    for fence in find_fences(lines[start:]):
        for index in fence.body():
            contexts[start + index] = fence_context(fence)
    return contexts


def _substitute_markdown(text: str, values: dict[str, str], logical: str) -> str:
    # Lines end where CommonMark and YAML end one, at CR, LF, and CRLF, so a fence or a frontmatter delimiter after a
    # lone CR is read on its own line; each line keeps the break it was written with. A reader that ends a line at LF
    # alone, such as a model reading the raw text or a runtime's frontmatter pattern, reads a lone CR as part of its
    # line, so a fence or frontmatter may open or close elsewhere for it. Each line therefore takes its context under
    # both readings, and a value either context refuses, or that the two render differently, is refused: a lone CR
    # never moves a line into a context that checks less.
    lines, breaks = lines_and_breaks(text)
    start = _body_start(text, logical)
    commonmark = _line_contexts(lines, start)
    # The LF reading splits at LF alone on purpose, keeping each CR in its line, as such a reader does.
    at_lf = _line_contexts(text.split("\n"), start)
    rendered: list[str] = []
    lf_index = 0
    for line, end, context in zip(lines, breaks, commonmark, strict=True):
        other = at_lf[lf_index]
        lf_index += "\n" in end
        renderings = {_substitute(line, values, reading, logical) for reading in dict.fromkeys((context, other))}
        if len(renderings) > 1:
            raise SourceRefusal(
                f"ERROR: A value cannot be substituted into {logical}: a lone carriage return puts its line in the "
                f"{context} context where a line feed ends a line, and in the {other} context where only a line feed "
                "does, and the two render it differently",
                LONE_CR_REMEDY,
            )
        rendered.append(renderings.pop() + end)
    return "".join(rendered)


def render_file(logical: str, content: bytes, values: dict[str, str]) -> bytes:
    context = SUFFIX_CONTEXT.get(Path(logical).suffix.casefold())
    if context is None or not values:
        return content
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        return content
    if not TOKEN.search(text):
        return content
    if context == "markdown":
        rendered = _substitute_markdown(text, values, logical)
    else:
        rendered = _substitute(text, values, context, logical)
    if rendered != text and context == "json":
        try:
            json_reader.loads(rendered)
        except ValueError as exc:  # a decoding error, the digit limit, or nesting json_reader refuses
            raise SourceRefusal(
                f"ERROR: Rendered JSON validation failed: {logical}: {exc}", RENDERED_PARSE_REMEDY
            ) from exc
    if rendered != text and context == "toml":
        try:
            tomllib.loads(rendered)
        except (ValueError, RecursionError) as exc:  # TOMLDecodeError is a ValueError; tomllib recurses per level
            raise SourceRefusal(
                f"ERROR: Rendered TOML validation failed: {logical}: {exc}", RENDERED_PARSE_REMEDY
            ) from exc
    return rendered.encode("utf-8")


# MAX_DESCRIPTION is the Agent Skills limit, and GitHub Copilot CLI refuses to load a longer description; Codex reads
# a skill's invocation policy from CODEX_METADATA beside SKILL.md, not from its frontmatter.
CODEX_USER_ONLY = b"policy:\n  allow_implicit_invocation: false\n"


def _adapter_frontmatter(skill: str, rendered: bytes) -> tuple[str, str | None, bool]:
    """The adapter's description, argument hint, and user-only flag, from the skill's rendered SKILL.md."""
    try:
        document = frontmatter.parse(rendered.decode("utf-8-sig"))
        description = document.string("description")
        hint = document.string("argument-hint")
        user_only = document.user_only()
    except (UnicodeError, frontmatter.FrontmatterError) as exc:
        raise SourceRefusal(
            f"ERROR: Skill '{skill}' frontmatter cannot be read: {exc}",
            f'Correct the frontmatter of skills/{skill}/SKILL.md; see "Files" in docs/adding-a-skill.md.',
        ) from exc
    if not description or not description.strip():
        raise SourceRefusal(
            f"ERROR: Skill '{skill}' has no description for its runtime adapter",
            f'Give skills/{skill}/SKILL.md a description; see "Description" in docs/adding-a-skill.md.',
        )
    if len(description) > MAX_DESCRIPTION:
        raise SourceRefusal(
            f"ERROR: Skill '{skill}' description is {len(description)} characters; "
            f"runtime adapters allow at most {MAX_DESCRIPTION}",
            f'Shorten the description in skills/{skill}/SKILL.md; see "Description" in docs/adding-a-skill.md.',
        )
    tag = xml_tag(description)
    if tag:
        raise SourceRefusal(
            f"ERROR: Skill '{skill}' description contains the XML tag '{tag}', {AGENT_SKILLS_RULE}", XML_TAG_REMEDY
        )
    return description, hint, user_only


def _adapter(skill: str, home: str, guidance: list[str], rendered: bytes) -> dict[str, bytes]:
    """The adapter another runtime loads. Claude reads the authoritative skill directly and never sees it.

    It carries the skill's description, which Copilot matches requests against, and Codex only with
    `omit_skill_descriptions = false`, since by default it offers the model each skill by its name and location
    ("Supported surfaces" in docs/codex-support.md), and which both show in their skill listings and pickers, and its
    `argument-hint`, which Copilot shows when the user starts the skill. A skill only the user may start keeps its
    description too, since each runtime's own switch for explicit-only invocation, which the adapter sets, keeps the
    model from selecting it. `allowed-tools` is not carried: Codex ignores it, and Copilot matches a shell grant by
    command name, so the closest grant to a skill's scripts would pre-approve every Python command ("Granting tools" in
    docs/adding-a-skill.md). Each runtime asks as it normally would.

    A shared Markdown asset the skill declares is runtime guidance (such as the Claude tool and model
    mapping), so only the adapter points to it; the skill itself does not spend a read on it under Claude.

    Skills name their own files through `${CLAUDE_SKILL_DIR}`, which Claude Code substitutes when it loads a
    skill. Other runtimes do not, and their base directory is this adapter's, so the adapter states the value.
    """
    description, hint, user_only = _adapter_frontmatter(skill, rendered)
    directory = f"{home}/.claude/skills/{skill}"
    authoritative = f"{directory}/SKILL.md"
    lines = [
        "---",
        f"name: {skill}",
        f"description: {json_writer.dumps(description, ensure_ascii=False)}",
        *([f"argument-hint: {json_writer.dumps(hint, ensure_ascii=False)}"] if hint else []),
        *(["disable-model-invocation: true"] if user_only else []),
        "---",
        "",
        "# Runtime skill adapter",
        "",
        *(
            f"Before anything else, read and apply `{home}/.claude/skills/{asset}`, which maps the skill's "
            "Claude tool, model, and path conventions to this runtime."
            for asset in guidance
        ),
        f"Read and follow `{authoritative}` as the authoritative skill instructions.",
        f"In that skill, `${{CLAUDE_SKILL_DIR}}` stands for `{directory}`, its own directory; "
        "substitute it in every path before running a command or reading a file.",
        "Use this runtime's native tools for equivalent operations. Do not copy, summarize, "
        "or independently extend the workflow in this adapter.",
    ]
    tree = {"SKILL.md": ("\n".join(lines) + "\n").encode("utf-8")}
    if user_only:
        tree[CODEX_METADATA] = CODEX_USER_ONLY
    return tree


def shipped_files(directory: Path) -> dict[str, bytes]:
    """A skill's files as a deployment holds them: every file under its directory but its regression suites.

    A suite runs in validation from the source tree, never where the skill is deployed, so it stays out of the staged
    tree, and the hash the manifest records, the dry run's comparison, and the uninstall all read the same files.
    """
    return {
        relative: content
        for relative, content in hashing.read_tree(directory, of_source=True).items()
        if not is_suite_name(PurePosixPath(relative).name)
    }


def render(
    source: Source,
    selected: list[str],
    adapters: list[str],
    owned_shared: list[str],
    config: dict[str, str],
    skills_src: Path,
    agents: Sequence[str] = (),
) -> Staged:
    staged = Staged()
    for name in selected:
        skill = source.skills[name]
        values = {key: config[key] for key in skill.required_vars if key in config}
        staged.skills[name] = {
            relative: render_file(f"{name}/{relative}", content, values)
            for relative, content in shipped_files(skill.directory).items()
        }
    for name in adapters:
        guidance = sorted(asset for asset in source.skills[name].shared_deps if asset.endswith(".md"))
        staged.adapters[name] = _adapter(name, config["HOME"], guidance, staged.skills[name]["SKILL.md"])
    derived = {key: config[key] for key in DERIVED_VARIABLES}
    for asset in owned_shared:
        staged.shared[asset] = render_file(asset, (skills_src / asset).read_bytes(), derived)
    # Agent definitions take no configured or path variables: their frontmatter (tools, model, hooks) is executable
    # configuration. They take the interpreter alone, a value from a fixed set, so a hook names Python as the platform
    # does; any other token is left for reject_unexpanded_tokens to refuse.
    interpreter = {key: config[key] for key in INTERPRETER_VARIABLES}
    for file_name in agents:
        content = source.agents[file_name[: -len(".md")]].read_bytes()
        staged.agents[file_name] = render_file(f"{AGENT_STAGING}/{file_name}", content, interpreter)
    return staged


def reject_unexpanded_tokens(staged: Staged) -> None:
    matches: list[str] = []
    for logical, content in sorted(staged.logical_files().items()):
        text = content.decode("utf-8", "replace")
        # Numbered as an editor and CommonMark number a line, so a token after a lone CR is reported on its own line.
        for number, line in enumerate(text_lines(text), start=1):
            if TOKEN.search(line):
                matches.append(f"{logical}:{number}:{line}")
    if matches:
        raise SourceRefusal("ERROR: Unexpanded tokens found in staged output:", *matches, UNEXPANDED_REMEDY)


@dataclass(frozen=True)
class ShellUnit:
    """A rendered file or block Bash and ShellCheck check: `name` is where it is written in the workspace, relative to
    it, and the name the tools are given and write back, in ASCII alone, so a finding names it whatever the encoding a
    tool writes in, such as a code page on Windows, does to a character outside ASCII in the workspace's own path.
    `origin` is what a finding reports in its place."""

    name: str
    origin: str
    is_block: bool


def _lone_cr_refusal(logical: str, text: str, opener: int) -> SourceRefusal:
    """The refusal of the Bash fence that a reader ending a line at LF alone opens at its line `opener` and never
    closes, where CommonMark's reading leaves no Bash fence open: CommonMark's opens there too and is closed at a line
    a lone CR ends, or opens no Bash fence there, since a lone CR hid or changed an opener."""
    lines, breaks = lines_and_breaks(text)
    starts = [0, *(index for index, end in enumerate(breaks, start=1) if "\n" in end)]
    if any(fence.opener == starts[opener] and fence_context(fence) == "shell" for fence in find_fences(lines)):
        return SourceRefusal(
            f"ERROR: A Bash code fence in {logical} is closed only where a lone carriage return ends a line: a reader "
            "that ends a line at a line feed alone reads it as never closed",
            LONE_CR_REMEDY,
        )
    return SourceRefusal(
        f"ERROR: A lone carriage return in {logical} hides or changes the line that opens a code fence: a reader that "
        "ends a line at a line feed alone reads a Bash code fence there as never closed",
        LONE_CR_REMEDY,
    )


def _shell_blocks(logical: str, text: str, *, lf_reading: bool = False) -> list[str]:
    """The body of each fence of `text` substituted as shell, in order, each line ending at LF and read as
    CommonMark gives it to the fence's content, without the indentation of the fence and of the list items that hold
    it, so an indented fence's here-document closes at its delimiter, as it does for a model given the fence. A
    console fence that holds a prompt is a session, whose body is the commands markdown_sections' session_commands
    reads, without their prompts, as audit-skill reads them; its output is no Bash, so it is not checked. A fence left
    unclosed is refused as one the author left open, or, in `lf_reading`, the reading that ends a line at LF alone,
    which runs after CommonMark's has passed every fence, by what a lone CR did, where a closer added to the source
    would open a new fence. The LF reading drops a CRLF's CR, as such a reader's copy would, and keeps a lone CR
    inside its line, which ShellCheck refuses."""
    lines = [line.removesuffix("\r") for line in text.split("\n")] if lf_reading else text_lines(text)
    blocks: list[str] = []
    for fence in find_fences(lines):
        if fence_context(fence) != "shell":
            continue
        if fence.closer is None and lf_reading:
            raise _lone_cr_refusal(logical, text, fence.opener)
        if fence.closer is None:
            raise SourceRefusal(
                f"ERROR: Unclosed Bash code fence in {logical}",
                "Close the fence with the characters that open it, then retry.",
            )
        session = session_commands(fence, lines, awaits_more)
        commands = (
            [command for _, command in session]
            if session is not None
            else [fence.content(lines[index]) for index in fence.body()]
        )
        blocks.append("".join(f"{command}\n" for command in commands))
    return blocks


def _extract_units(staged: Staged, workspace: Path) -> list[ShellUnit]:
    files = staged.logical_files()
    units: list[ShellUnit] = []
    for logical in sorted(files):
        suffix = Path(logical).suffix
        if suffix.casefold() in (".sh", ".bash"):
            # Named by its index, so two names a case-folding file system takes for one, such as `run.sh` and `Run.sh`,
            # are each checked, never one written over the other; the suffix tells ShellCheck the dialect. One outside
            # ASCII that folds to a shell suffix, as a long s does, is written as `.sh`, which names no dialect.
            name = f"files/{len(units)}{suffix if suffix.isascii() else '.sh'}"
            _write(workspace / name, files[logical])
            units.append(ShellUnit(name, logical, False))
    for logical in sorted(files):
        if Path(logical).suffix.casefold() != ".md":
            continue
        text = files[logical].decode("utf-8", "replace")
        # Validate every fence substituted as shell, whichever name its info string uses, as each reading finds it:
        # CommonMark's, and that of a reader that ends a line at LF alone, which may see a fence or a body CommonMark
        # does not and still runs it as code. A block the LF reading finds that CommonMark's also gives is checked once.
        blocks = _shell_blocks(logical, text)
        blocks += [block for block in _shell_blocks(logical, text, lf_reading=True) if block not in blocks]
        for block_number, body in enumerate(blocks, start=1):
            name = f"blocks/{len(units)}.sh"
            _write(workspace / name, (SHELLCHECK_HEADER + body).encode("utf-8"))
            units.append(ShellUnit(name, f"{logical} block {block_number}", True))
    return units


TOOL_PURPOSES = {
    platform_support.BASH_NAME: "checks rendered Bash syntax",
    "ShellCheck": "lints rendered Bash",
    "PowerShell": "parses rendered .ps1 files",
}


def _require_tools(units: list[ShellUnit], has_powershell: bool) -> dict[str, str]:
    """Locate every validation tool this content needs, reporting all missing tools at once."""
    found: dict[str, str | None] = {}
    if units:
        found[platform_support.BASH_NAME] = platform_support.find_bash()
        found["ShellCheck"] = platform_support.find_executable("shellcheck")
    if has_powershell:
        found["PowerShell"] = platform_support.find_powershell()
    missing = [tool for tool, path in found.items() if path is None]
    if missing:
        raise DeployError(
            "ERROR: Tools required to validate the rendered skills were not found:",
            *(f"  - {tool} ({TOOL_PURPOSES[tool]}): {platform_support.install_hint(tool)}" for tool in missing),
            *platform_support.INSTALL_HELP,
            "This run installed nothing.",
        )
    return {tool: path for tool, path in found.items() if path is not None}


def _check_bash_syntax(units: list[ShellUnit], bash: str, workspace: Path) -> None:
    with ThreadPoolExecutor(max_workers=min(8, len(units))) as pool:
        results = list(pool.map(lambda unit: run_bash_syntax_check(bash, unit.name, cwd=workspace), units))
    for unit, result in zip(units, results, strict=True):
        if result.returncode == 0:
            continue
        kind = "block syntax" if unit.is_block else "syntax"
        lines = program_lines(result.output.rstrip()) if result.output.strip() else []
        named = unit.name + ":"
        # Bash names the file it parsed on each syntax error, so its lines are the source's reason when one names it.
        if any(line.startswith(named) for line in lines):
            raise SourceRefusal(
                f"ERROR: Rendered Bash {kind} validation failed: {unit.origin}", *lines, RENDERED_CHECK_REMEDY
            )
        # Otherwise Bash failed on its own: lines that name no file, or nothing, which is named by its exit code.
        raise DeployError(
            f"ERROR: {platform_support.BASH_NAME} failed checking rendered Bash {kind}: {unit.origin}",
            *(lines or [f"bash exited with code {stated_exit(result.returncode)} and printed nothing"]),
            tool_failed_remedy(platform_support.BASH_NAME, bash),
        )


def _shellcheck_batches(command: list[str], paths: list[str]) -> list[list[str]]:
    """The paths in order, split so each command line stays within SHELLCHECK_COMMAND_BUDGET."""
    batches: list[list[str]] = []
    batch: list[str] = []
    length = platform_support.command_line_length(command)
    for path in paths:
        added = 1 + platform_support.command_line_length([path])
        if batch and length + added > SHELLCHECK_COMMAND_BUDGET:
            batches.append(batch)
            batch, length = [], platform_support.command_line_length(command)
        batch.append(path)
        length += added
    return [*batches, batch] if batch else batches


def _run_shellcheck(units: list[ShellUnit], shellcheck: str, workspace: Path) -> None:
    """Lint every unit in the workspace, in batches when one command line cannot hold them all, and report every
    finding once."""
    command = shellcheck_command(shellcheck, "--format=gcc")
    origins = {unit.name: unit for unit in units}
    reported: dict[str, list[str]] = {}
    unattributed: list[str] = []
    failed = False
    for batch in _shellcheck_batches(command, list(origins)):
        result = run_shellcheck(shellcheck, "--format=gcc", *batch, cwd=workspace)
        if result.returncode == 0:
            continue
        failed = True
        if not result.output.strip():
            # A batch that failed printing nothing is named by its exit code, never by an empty report.
            unattributed.append(f"ShellCheck exited with code {stated_exit(result.returncode)} and printed nothing")
            continue
        for line in program_lines(result.output):
            path = next((path for path in batch if line.startswith(path + ":")), None)
            if path is None:
                unattributed.append(line)
            else:
                reported.setdefault(path, []).append(origins[path].origin + line[len(path) :])
    failing = [unit for unit in units if unit.name in reported]
    if failing:
        first = failing[0]
        prefix = "ShellCheck failed for rendered " + ("Bash block" if first.is_block else "content")
        findings = (line for unit in failing for line in reported[unit.name])
        # A line that names no unit, such as ShellCheck's own error, is reported beside the findings, never dropped.
        raise SourceRefusal(f"ERROR: {prefix}: {first.origin}", *findings, *unattributed, RENDERED_CHECK_REMEDY)
    if failed:
        raise DeployError("ERROR: ShellCheck failed for rendered content", *unattributed, SHELLCHECK_FAILED_REMEDY)


# The line the parse prints before a file's errors, naming the file by its index in RENDERED_PS1_FILES. pwsh writes in
# the console's encoding, the OEM code page on Windows and the locale's elsewhere, which need not be the UTF-8 the
# deployer reads, so a path with a character outside ASCII would not read back as written; ASCII reads back in each.
POWERSHELL_FILE_MARK = "RENDERED_PS1_FILE "
POWERSHELL_PARSE = (
    "$ErrorActionPreference = 'Stop'; $index = 0; "
    "foreach ($file in (ConvertFrom-Json $env:RENDERED_PS1_FILES)) { "
    "$tokens = $null; $errors = $null; "
    "[System.Management.Automation.Language.Parser]::ParseFile($file, [ref]$tokens, [ref]$errors) | Out-Null; "
    f"if ($errors.Count -gt 0) {{ [Console]::Out.WriteLine('{POWERSHELL_FILE_MARK}' + $index); "
    "$errors | ForEach-Object { [Console]::Out.WriteLine($_.Message) }; exit 1 }; $index++ }"
)


def powershell_file_line(index: int) -> str:
    """The line the parse prints before the errors of the file at `index` in RENDERED_PS1_FILES."""
    return f"{POWERSHELL_FILE_MARK}{index}"


def _shared_name_refusal(paths: tuple[str, str], spellings: tuple[str, str]) -> SourceRefusal:
    """The refusal of two staged paths whose `spellings`, the paths or a folder on their way, may name one file or
    folder, naming what the two differ in. Spellings that differ in Unicode normalization print alike, so those are
    shown with each character outside ASCII escaped."""
    first, second = spellings
    case = unicodedata.normalize("NFC", first) != unicodedata.normalize("NFC", second)
    if case and first.casefold() == second.casefold():
        differ = "letter case"
        line = (
            f"{paths[0]} and {paths[1]} name one file where the deployer stages them, since {first} and {second} "
            f"differ only in {differ} and its file system compares names without it"
        )
    else:
        differ = "letter case or Unicode normalization" if case else "Unicode normalization"
        shown = [name.encode("ascii", "backslashreplace").decode("ascii") for name in (*paths, first, second)]
        line = (
            f"{shown[0]} and {shown[1]} can name one file, since {shown[2]} and {shown[3]} differ only in "
            f"{differ.replace(' or ', ' and ')}, which some file systems, macOS's among them, treat as one name"
        )
    return SourceRefusal(
        f"ERROR: {line}", f"Rename one of them in the source so that no two names differ only in {differ}, then rerun."
    )


def refuse_folded_paths(staged: Staged, staging_root: Path) -> None:
    """Refuse a staged tree two of whose paths differ only in letter case where the file system the deployer stages
    them on compares names without regard to it, such as a source checked out on a case-sensitive volume and deployed
    to a home on a folding one, or only in Unicode normalization on every file system, one that keeps the two apart
    included, so a source deploys alike everywhere. Refused here, before anything is written, it names both."""
    seen: dict[str, tuple[str, str]] = {}
    for logical in sorted(staged.logical_files()):
        parts = PurePosixPath(logical).parts
        for depth in range(1, len(parts) + 1):
            spelling = "/".join(parts[:depth])
            key = "/".join(platform_support.name_key(part, staging_root) for part in parts[:depth])
            first, first_logical = seen.setdefault(key, (spelling, logical))
            if first != spelling:
                raise _shared_name_refusal((first_logical, logical), (first, spelling))


def _powershell_files(staged: Staged) -> dict[str, bytes]:
    return {
        logical: content
        for logical, content in staged.logical_files().items()
        if Path(logical).suffix.casefold() == ".ps1"
    }


def _parse_powershell(files: dict[str, bytes], workspace: Path, powershell: str) -> None:
    targets: list[str] = []
    origins: dict[str, str] = {}
    for index, (logical, content) in enumerate(sorted(files.items())):
        # A folder of its own for each script, as _extract_units gives each shell file.
        target = workspace / "powershell" / str(index) / logical
        _write(target, content)
        targets.append(str(target))
        origins[powershell_file_line(index)] = logical
    result = platform_support.run_tool(
        [powershell, "-NoProfile", "-NonInteractive", "-Command", POWERSHELL_PARSE],
        {"RENDERED_PS1_FILES": json_writer.dumps(targets)},
    )
    if result.returncode == 0:
        return
    lines = program_lines(result.output.strip()) if result.output.strip() else []
    # The parse prints a file's line before that file's errors, so the first line naming a file names the source's
    # reason, and any line before it is kept after the reason, never dropped.
    named = next((index for index, line in enumerate(lines) if line.strip() in origins), None)
    if named is not None:
        raise SourceRefusal(
            f"ERROR: Rendered PowerShell syntax validation failed: {origins[lines[named].strip()]}",
            *lines[named + 1 :],
            *lines[:named],
            RENDERED_CHECK_REMEDY,
        )
    # Otherwise pwsh failed on its own: lines that name no file, or nothing, which is named by its exit code.
    raise DeployError(
        "ERROR: PowerShell failed parsing rendered .ps1 files",
        *(lines or [f"pwsh exited with code {stated_exit(result.returncode)} and printed nothing"]),
        tool_failed_remedy("PowerShell", powershell),
    )


def validate_executables(staged: Staged) -> None:
    with tempfile.TemporaryDirectory(prefix="deploy-render-", dir=private_folder.temporary_directory()) as temporary:
        workspace = Path(temporary)
        units = _extract_units(staged, workspace)
        powershell_files = _powershell_files(staged)
        tools = _require_tools(units, bool(powershell_files))
        if units:
            _check_bash_syntax(units, tools[platform_support.BASH_NAME], workspace)
            _run_shellcheck(units, tools["ShellCheck"], workspace)
        if powershell_files:
            _parse_powershell(powershell_files, workspace, tools["PowerShell"])
