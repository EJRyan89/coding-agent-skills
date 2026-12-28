"""The GitHub Actions workflows: their triggers, permissions, secrets, and action pins."""

from __future__ import annotations

import re
import shlex
import tomllib
import unicodedata
import unittest
from collections.abc import Collection, Iterable, Mapping
from pathlib import Path

import file_presence
import whole_number
from bash_syntax import simple_commands
from flat_text import invisible
from markdown_sections import blocks, find_fences
from python_checks import MYPY_CACHE_VARIABLE
from runtime_support import RUNTIME_NAMES, RUNTIME_TITLES, RUNTIMES, RuntimeTable
from text_lines import LINE_BREAK, text_lines
from toolchain import VALIDATION_FLOORS, removed_install_problems
from validation_support import REPOSITORY_ROOT, repository_files

from deployer import config, platform_support
from tools.branch_protection import TEXT_CHECK


def required_match(pattern: str, text: str) -> re.Match[str]:
    """re.search for a check that fails, naming the pattern, when the text does not match it."""
    match = re.search(pattern, text)
    if match is None:
        raise AssertionError(f"nothing matches {pattern!r}")
    return match


class WorkflowSyntaxError(ValueError):
    """The workflow uses YAML outside the subset read_workflow reads, or is not valid YAML."""


Node = dict[str, "Node"] | list["Node"] | str | None
KEY_LINE = re.compile(r"([A-Za-z0-9_][A-Za-z0-9_.-]*):(?: +(.*))?")
# What a plain scalar may not start with: YAML flow mappings, anchors, aliases, tags, directives, and reserved signs.
UNSUPPORTED_START = tuple("{&*!%@`")


class _WorkflowReader:
    """A strict reader for the YAML the repository's workflows use: block mappings with plain keys, block sequences,
    flow sequences of scalars, plain and quoted scalars, `|` and `>` block scalars, and comments. Every scalar stays a
    string, so `on` is a key and `3.11` is text. Anything else, a tab, or a repeated key is a WorkflowSyntaxError.
    A stated limit: a `#` after a blank other than a space or a tab, such as U+00A0, after a quoted scalar, flow
    sequence, or pinned action is read as a comment, which YAML reads as text, and `_job_comment` reads a line whose
    `#` follows such a blank directly above a job as that job's comment."""

    def __init__(self, text: str) -> None:
        if "\t" in text:
            raise WorkflowSyntaxError("a tab is outside the subset; indent with spaces")
        self.lines = LINE_BREAK.split(text)
        self.index = 0

    def fail(self, reason: str) -> WorkflowSyntaxError:
        return WorkflowSyntaxError(f"line {self.index + 1}: {reason}")

    def peek(self) -> tuple[int, str] | None:
        """The indent and content of the next line that is neither blank nor a comment, or None at the end."""
        while self.index < len(self.lines):
            line = self.lines[self.index]
            content = line.lstrip(" ")
            if content and not content.startswith("#"):
                return len(line) - len(content), content.rstrip(" ")
            self.index += 1
        return None

    def document(self) -> Node:
        first = self.peek()
        if first is None:
            return None
        if first[0] != 0:
            raise self.fail("the document must start at column 0")
        node = self.node(0)
        if self.peek() is not None:
            raise self.fail("unexpected indentation")
        return node

    def node(self, indent: int) -> Node:
        found = self.peek()
        if found is None:
            raise self.fail("the document ends where a value was expected")
        content = found[1]
        return self.sequence(indent) if content == "-" or content.startswith("- ") else self.mapping(indent)

    def mapping(self, indent: int) -> dict[str, Node]:
        result: dict[str, Node] = {}
        while (found := self.peek()) is not None and found[0] >= indent:
            if found[0] > indent:
                raise self.fail("unexpected indentation")
            match = KEY_LINE.fullmatch(found[1])
            if match is None:
                raise self.fail(f"expected `key: value`, found {found[1]!r}")
            key, rest = match.group(1), match.group(2) or ""
            if key in result:
                raise self.fail(f"the key {key!r} is repeated")
            self.index += 1
            result[key] = self.value(rest, indent)
        return result

    def sequence(self, indent: int) -> list[Node]:
        items: list[Node] = []
        while (found := self.peek()) is not None and found[0] == indent and (found[1] == "-" or found[1][:2] == "- "):
            rest = found[1][1:].lstrip(" ")
            if not rest:
                self.index += 1
                following = self.peek()
                items.append(self.node(following[0]) if following and following[0] > indent else None)
            elif KEY_LINE.fullmatch(rest):
                # A mapping that starts on the dash's line continues at the column its first key starts in.
                column = indent + len(found[1]) - len(rest)
                self.lines[self.index] = " " * column + rest
                items.append(self.mapping(column))
            else:
                self.index += 1
                items.append(self.scalar(rest))
        if found is not None and found[0] > indent:
            raise self.fail("unexpected indentation")
        return items

    def value(self, rest: str, indent: int) -> Node:
        text = self.without_comment(rest) if not rest.startswith(("'", '"', "[")) else rest
        if not text:
            following = self.peek()
            return self.node(following[0]) if following and following[0] > indent else None
        if text in ("|", "|-", ">", ">-"):
            return self.block(indent, folded=text.startswith(">"), keep_end=not text.endswith("-"))
        return self.scalar(rest)

    def block(self, indent: int, *, folded: bool, keep_end: bool) -> str:
        lines: list[str] = []
        while self.index < len(self.lines):
            line = self.lines[self.index]
            if line.strip() and len(line) - len(line.lstrip(" ")) <= indent:
                break
            lines.append(line)
            self.index += 1
        while lines and not lines[-1].strip():
            lines.pop()
        body = [line for line in lines if line.strip()]
        margin = min((len(line) - len(line.lstrip(" ")) for line in body), default=0)
        text = ("\n" if not folded else " ").join(line[margin:] for line in lines)
        return text + "\n" if keep_end and text else text

    def scalar(self, text: str) -> str | list[Node]:
        if text.startswith("'"):
            end = 1
            while (end := text.find("'", end)) >= 0 and text[end + 1 : end + 2] == "'":
                end += 2
            if end < 0:
                raise self.fail("an unclosed single-quoted scalar")
            self.only_comment(text[end + 1 :])
            return text[1:end].replace("''", "'")
        if text.startswith('"'):
            match = re.match(r'"((?:[^"\\]|\\["\\/nt])*)"', text)
            if match is None:
                raise self.fail("an unclosed double-quoted scalar, or an escape outside the subset")
            self.only_comment(text[match.end() :])
            escapes = {'"': '"', "\\": "\\", "/": "/", "n": "\n", "t": "\t"}
            return re.sub(r"\\(.)", lambda escape: escapes[escape.group(1)], match.group(1))
        if text.startswith("["):
            end = text.find("]")
            if end < 0 or "[" in text[1:end]:
                raise self.fail("a flow sequence outside the subset")
            self.only_comment(text[end + 1 :])
            inner = text[1:end].strip()
            return [self.scalar(item.strip()) for item in inner.split(",")] if inner else []
        plain = self.without_comment(text)
        if plain.startswith(UNSUPPORTED_START) or plain.startswith(("- ", "? ", "---")) or ": " in plain:
            raise self.fail(f"the scalar {plain!r} is outside the subset")
        return plain

    @staticmethod
    def without_comment(text: str) -> str:
        """A plain value without its comment, which starts at a # after a space."""
        match = re.search(r"(?:^| )#", text)
        return (text[: match.start()] if match else text).rstrip(" ")

    def only_comment(self, rest: str) -> None:
        if rest.strip() and not rest.strip().startswith("#"):
            raise self.fail(f"text after a quoted scalar or flow sequence: {rest.strip()!r}")


def read_workflow(text: str) -> Node:
    """A workflow's YAML as dictionaries, lists, strings, and None; see _WorkflowReader for the subset it reads."""
    return _WorkflowReader(text).document()


def _strings(node: Node, path: str = "") -> list[tuple[str, str, bool]]:
    """Every key and scalar in a parsed workflow, as (its path, its text, whether it is a key)."""
    found: list[tuple[str, str, bool]] = []
    if isinstance(node, dict):
        for key, item in node.items():
            here = f"{path}.{key}" if path else key
            found.append((here, key, True))
            found += _strings(item, here)
    elif isinstance(node, list):
        for index, item in enumerate(node):
            found += _strings(item, f"{path}[{index}]")
    elif isinstance(node, str):
        found.append((path, node, False))
    return found


def action_pins(workflow: str) -> list[tuple[str, str, str]]:
    """Each `uses:` in a workflow as (action, reference, the rest of the line)."""
    return re.findall(r"(?m)^\s*-?\s*uses:\s*(\S+)@(\S+)(.*)$", workflow)


def shared_pin_problems(reviewed: str, workflow: str) -> list[str]:
    """Report each action of a workflow that validate.yml's text `reviewed` also uses, or that comes from the
    repository of one it uses, such as actions/cache/restore beside actions/cache, pinned to another commit and version
    than validate.yml's, which Dependabot reviews, and a workflow that shares no action with it."""
    reviewed_actions = set(re.findall(r"uses:\s*(\S+)@", reviewed))
    shared = sorted(
        {
            (action, repository)
            for action, _, _ in action_pins(workflow)
            if (repository := "/".join(action.split("/")[:2])) in reviewed_actions
        }
    )
    if not shared:
        return ["the workflow shares no action with validate.yml, whose pins it is held to"]
    problems = []
    for action, repository in shared:
        wanted = required_match(rf"{re.escape(repository)}@(\S+ +# v\S+)", reviewed).group(1)
        found = required_match(rf"{re.escape(action)}@(\S+ +# v\S+)", workflow).group(1)
        if found != wanted:
            problems.append(f"{action} is pinned to {found}, not to validate.yml's pin of {repository}, {wanted}")
    return problems


EXPRESSION = re.compile(r"\$\{\{(.*?)\}\}", re.DOTALL)
# Context names are case-insensitive in an expression, so SECRETS.X reads a secret as secrets.x does.
SECRET_REFERENCE = re.compile(r"\bsecrets\b", re.IGNORECASE)
# The fields of the github context an expression may read, none of which holds text a pull request's author writes:
# event_name and workflow are fixed by the event and the workflow file, and ref, for the triggers the workflows take,
# is refs/heads/main, refs/pull/<number>/merge, or the branch a writer dispatched on. The rest of the context carries
# the token and the event payload, which an expression would paste into the step, so a step reads the payload from the
# file GITHUB_EVENT_PATH names instead, as mutation.yml's select step reads a pull request's head branch.
GITHUB_FIELDS = frozenset({"event_name", "ref", "workflow"})
# The paths below the event payload an expression may read, each whole, with nothing below it. A pull request's `draft`
# is a boolean, so it carries no text into a step: its author can set it, and mutation.yml reads it only to skip a
# draft's opening. An event's `action` is the activity GitHub names, such as `opened` or `closed`, from a set GitHub
# fixes, so it holds no text a pull request's author writes, and mutation.yml reads it to keep a close's run to its
# one job. A pull request's `number` is an integer GitHub assigns, and mutation.yml names its concurrency group by it.
GITHUB_EVENT_PATHS = frozenset(
    {("event", "pull_request", "draft"), ("event", "pull_request", "number"), ("event", "action")}
)
# One token of an expression: a string literal, a name, a number, or an operator. Anything else is unreadable.
EXPRESSION_TOKEN = re.compile(
    r"\s*(?:'(?:[^']|'')*'|(?P<name>[A-Za-z_][A-Za-z0-9_-]*)|\d+(?:\.\d+)?|==|!=|<=|>=|&&|\|\||[.()\[\],!<>*])\s*"
)
# What a job may grant its token: nothing beyond reading.
READ_ONLY_SCOPES = frozenset({"read", "none"})
# The one form in which a sanctioned step is given the token, for gh, and the permissions of a job that holds one:
# reading the checkout and the issues, so the known-failure check can ask whether each entry's issue is open. A pinned
# contract value of docs/design.md's decision on what validation may reach.
CREDENTIAL_VARIABLE = "GH_TOKEN"
CREDENTIAL_VALUE = "${{ github.token }}"
TOKEN_JOB_PERMISSIONS = {"contents": "read", "issues": "read"}
# How a step given the token is written: its name, its env holding the token alone, and its one command, so no key
# changes how or where that command runs, such as `shell`, `working-directory`, or another variable like BASH_ENV.
TOKEN_STEP_KEYS = frozenset({"name", "env", "run"})
# The keys a job holding the token may have: none that changes how or where its steps run, such as `defaults`, an
# `env`, a `container`, `services`, or a matrix, and it runs on a runner GitHub hosts, never one a label could place
# elsewhere.
TOKEN_JOB_KEYS = frozenset({"name", "runs-on", "timeout-minutes", "permissions", "steps", "if", "needs"})
HOSTED_RUNNER = re.compile(r"(?:ubuntu|windows|macos)-(?:latest|\d+(?:\.\d+)?)(?:-arm)?")
# What a workflow that gives the token may set for every job: no `defaults`, and only env variables that pin a tool's
# version or a download's digest, whose names no shell or interpreter reads.
TOKEN_WORKFLOW_ENV = re.compile(r"[A-Z][A-Z0-9_]*_(?:VERSION|SHA256)")
# The inputs every actions/checkout step gives, whatever else it gives: the action otherwise writes the job's token into
# the checkout's git configuration, where every later step of the job, and every process one starts, can read it.
NO_STORED_CREDENTIAL = {"persist-credentials": "false"}


def _expression_tokens(expression: str) -> list[tuple[str, bool]] | None:
    """An expression's tokens, each with whether it is a name, or None when some of it reads as no token."""
    tokens: list[tuple[str, bool]] = []
    position = 0
    while position < len(expression):
        match = EXPRESSION_TOKEN.match(expression, position)
        if match is None or match.end() == position:
            return None
        tokens.append((match.group().strip(), match.group("name") is not None))
        position = match.end()
    return tokens


def _dotted_names(tokens: list[tuple[str, bool]], start: int) -> tuple[tuple[str, ...], int]:
    """The names a dotted read from `start` takes, casefolded, and the index of the token after them."""
    names: list[str] = []
    position = start
    while position + 1 < len(tokens) and tokens[position] == (".", False) and tokens[position + 1][1]:
        names.append(tokens[position + 1][0].casefold())
        position += 2
    return tuple(names), position


def github_context_problem(expression: str) -> str | None:
    """Why an expression may reach the github context beyond GITHUB_FIELDS and GITHUB_EVENT_PATHS, or None when it
    cannot.

    Each reference to the context must be a dotted read of one allowed field, or of one allowed event path whole, and
    nothing after it, so the whole context, toJSON or fromJSON of it, a bracketed or computed field, a field below an
    allowed one, and a path above, below, or beside an allowed event path all fail, and so does an expression this
    reader cannot split into tokens."""
    tokens = _expression_tokens(expression)
    if tokens is None:
        return "the policy cannot read it, so it may reach the token or event data"
    for index, (text, is_name) in enumerate(tokens):
        if not is_name or text.casefold() != "github" or (index and tokens[index - 1][0] == "."):
            continue
        names, end = _dotted_names(tokens, index + 1)
        allowed = (len(names) == 1 and names[0] in GITHUB_FIELDS) or names in GITHUB_EVENT_PATHS
        if not allowed or tokens[end : end + 1] in ([(".", False)], [("[", False)]):
            fields = [f"github.{name}" for name in sorted(GITHUB_FIELDS)]
            paths = ["github." + ".".join(path) for path in sorted(GITHUB_EVENT_PATHS)]
            beyond = ", ".join(fields + paths)
            return f"it reads the github context, which carries the token and event data, beyond {beyond}"
    return None


def _triggers(on: Node) -> list[str]:
    if isinstance(on, dict):
        return list(on)
    if isinstance(on, list):
        return [str(item) for item in on]
    return [on] if isinstance(on, str) else []


def _crons(on: Node) -> list[str]:
    schedule = on.get("schedule") if isinstance(on, dict) else None
    if not isinstance(schedule, list):
        return []
    return [str(item.get("cron")) if isinstance(item, dict) else str(item) for item in schedule]


def _job_permission_problems(
    jobs: Node, token_jobs: Collection[str] = (), token_permissions: Mapping[str, str] = TOKEN_JOB_PERMISSIONS
) -> list[str]:
    if not isinstance(jobs, dict) or not jobs:
        return ["the workflow has no jobs"]
    problems: list[str] = []
    for name, job in jobs.items():
        permissions = job.get("permissions") if isinstance(job, dict) else None
        if name in token_jobs:
            if permissions != dict(token_permissions):
                problems.append(
                    f"job {name} hands a step the token, so its permissions are exactly {dict(token_permissions)}, "
                    f"not {permissions}"
                )
            continue
        read_only = (
            permissions is None
            or permissions == "read-all"
            or (isinstance(permissions, dict) and all(scope in READ_ONLY_SCOPES for scope in permissions.values()))
        )
        if not isinstance(job, dict) or not read_only:
            problems.append(f"job {name} grants permissions beyond read: {permissions}")
    return problems


def _expressions(path: str, text: str, is_key: bool) -> list[str]:
    """The expressions GitHub evaluates in a key or value: each `${{ }}` in it, or for an `if:` value with none, the
    whole value, which GitHub evaluates as an expression without the wrapping."""
    wrapped = EXPRESSION.findall(text)
    if not is_key and not wrapped and path.rsplit(".", 1)[-1] == "if":
        return [text]
    return wrapped


def _token_paths(tree: Node, token_steps: Mapping[tuple[str, str], str]) -> tuple[set[str], list[str]]:
    """The path of the one GH_TOKEN env entry each sanctioned (job, step name) holds, and a problem for each such step
    the workflow lacks, that gives the token as anything but CREDENTIAL_VALUE, or that runs anything but its command,
    and for each other step of its job that runs a command, which would start in a job holding the token."""
    paths: set[str] = set()
    problems: list[str] = []
    for (job, step_name), command in sorted(token_steps.items()):
        steps = _steps(_mapping(tree, "jobs", job))
        index = next((index for index, step in enumerate(steps) if step.get("name") == step_name), None)
        env = _mapping(steps[index], "env") if index is not None else {}
        if index is None or env.get(CREDENTIAL_VARIABLE) != CREDENTIAL_VALUE:
            problems.append(f"job {job}'s step {step_name!r} does not give {CREDENTIAL_VARIABLE}: {CREDENTIAL_VALUE}")
            continue
        paths.add(f"jobs.{job}.steps[{index}].env.{CREDENTIAL_VARIABLE}")
        if steps[index].get("run") != command:
            problems.append(f"job {job}'s step {step_name!r} runs {steps[index].get('run')!r}, not {command!r}")
        if extra := sorted(set(steps[index]) - TOKEN_STEP_KEYS):
            problems.append(
                f"job {job}'s step {step_name!r} holds the token, so it has only {sorted(TOKEN_STEP_KEYS)}, "
                f"not {extra}, which change how or where its command runs"
            )
        if others := sorted(set(env) - {CREDENTIAL_VARIABLE}):
            problems.append(
                f"job {job}'s step {step_name!r} holds the token, so its env gives {CREDENTIAL_VARIABLE} alone, "
                f"not {others}"
            )
        problems += [
            f"job {job} holds the token, so no step but {step_name!r} runs a command, yet {step.get('name')!r} runs one"
            for other, step in enumerate(steps)
            if other != index and "run" in step
        ]
    return paths, problems


def _token_job_problems(tree: Node, token_jobs: Collection[str]) -> list[str]:
    """Each key of a job holding the token, or of its workflow, that changes how or where the job's steps run: a job
    key outside TOKEN_JOB_KEYS, a runner GitHub does not host, the workflow's `defaults`, and a workflow env variable
    TOKEN_WORKFLOW_ENV does not name."""
    if not token_jobs:
        return []
    problems: list[str] = []
    for job in sorted(token_jobs):
        keys = _mapping(tree, "jobs", job)
        if extra := sorted(set(keys) - TOKEN_JOB_KEYS):
            problems.append(
                f"job {job} holds the token, so it has only {sorted(TOKEN_JOB_KEYS)}, not {extra}, which change how "
                "or where its steps run"
            )
        runner = keys.get("runs-on")
        if not isinstance(runner, str) or not HOSTED_RUNNER.fullmatch(runner):
            problems.append(f"job {job} holds the token, so it runs on a runner GitHub hosts, not {runner!r}")
    if isinstance(tree, dict) and "defaults" in tree:
        problems.append("the workflow gives a step the token, so it sets no defaults for how its jobs' steps run")
    problems += [
        f"the workflow gives a step the token, so its env sets only a version or a digest, not {name}"
        for name in sorted(_mapping(tree, "env"))
        if not TOKEN_WORKFLOW_ENV.fullmatch(name)
    ]
    return problems


def _checkout_problems(tree: Node) -> list[str]:
    """Each actions/checkout step whose inputs do not include NO_STORED_CREDENTIAL."""
    return [
        f"job {job}'s step {step.get('name')!r} checks out without persist-credentials: false, so the job's token is "
        "stored where every later step can read it"
        for job in _mapping(tree, "jobs")
        for step in _steps(_mapping(tree, "jobs", job))
        if str(step.get("uses", "")).startswith("actions/checkout@")
        and any(_mapping(step, "with").get(key) != value for key, value in NO_STORED_CREDENTIAL.items())
    ]


def _string_problems(tree: Node, token_paths: Collection[str] = ()) -> list[str]:
    """Secrets, the token, and author-written event data, in any expression anywhere, any key, and any value, run
    blocks included, and any expression the policy cannot read; the token is allowed only at `token_paths`, each a
    sanctioned step's GH_TOKEN entry holding exactly CREDENTIAL_VALUE."""
    problems: list[str] = []
    for path, text, is_key in _strings(tree):
        if not is_key and path in token_paths and text == CREDENTIAL_VALUE:
            continue
        if is_key and text == "secrets":
            problems.append(f"{path} passes the workflow's secrets on")
        for expression in _expressions(path, text, is_key):
            if SECRET_REFERENCE.search(expression):
                problems.append(f"{path} reads a secret: ${{{{{expression}}}}}")
            reason = github_context_problem(expression)
            if reason:
                problems.append(f"{path} has an expression the policy refuses, because {reason}: ${{{{{expression}}}}}")
        if "GITHUB_TOKEN" in text:
            problems.append(f"{path} names GITHUB_TOKEN, which passes the token to a step")
    return problems


def workflow_guard_problems(
    workflow: str,
    triggers: list[str],
    actions: set[str],
    crons: tuple[str, ...] = (),
    token_steps: Mapping[tuple[str, str], str] | None = None,
    token_permissions: Mapping[str, str] = TOKEN_JOB_PERMISSIONS,
) -> list[str]:
    """Report how a workflow departs from its expected triggers, crons, and actions, a read-only token, and no secrets.

    The workflow is parsed, so every trigger, every job's permissions, and every `${{ }}` expression, key, and value
    are checked wherever they sit. Every action is pinned to a full commit SHA with its version in a comment, which
    docs/dependency-updates.md states and Dependabot reviews. The token reaches a step only as one of `token_steps`
    names, a (job, step name), whose env gives GH_TOKEN exactly CREDENTIAL_VALUE and nothing else, whose command is the
    one it maps to, and which has no key but TOKEN_STEP_KEYS, in a job whose permissions are exactly
    `token_permissions`, TOKEN_JOB_PERMISSIONS unless the workflow's entry in TOKEN_STEP_PERMISSIONS names others,
    whose keys are TOKEN_JOB_KEYS on a runner GitHub hosts, and whose other steps run no command,
    in a workflow with no defaults and no env but TOKEN_WORKFLOW_ENV's. Every checkout stores no credential. The pinned
    actions that run before the token step in its job, such as actions/setup-python, which puts Python on its PATH,
    may set its environment, the checkout's post step runs after it, and every job's pinned actions take the token as
    the default of their `token` input; they are trusted at their pins.
    """
    try:
        tree = read_workflow(workflow)
    except WorkflowSyntaxError as exc:
        return [f"the workflow is outside the YAML the policy reads, so nothing else is checked: {exc}"]
    if not isinstance(tree, dict):
        return ["the workflow is not a mapping"]
    problems: list[str] = []
    found = _triggers(tree.get("on"))
    if found != triggers:
        problems.append(f"the triggers are {found}, expected {triggers}")
    scheduled = _crons(tree.get("on"))
    if scheduled != list(crons):
        problems.append(f"the schedule's crons are {scheduled}, expected {list(crons)}")
    if tree.get("permissions") != {"contents": "read"}:
        problems.append(f"the top-level permissions are {tree.get('permissions')}, not exactly `contents: read`")
    token_steps = token_steps or {}
    token_paths, token_problems = _token_paths(tree, token_steps)
    problems += token_problems
    problems += _job_permission_problems(tree.get("jobs"), {job for job, _ in token_steps}, token_permissions)
    problems += _token_job_problems(tree, {job for job, _ in token_steps})
    problems += _checkout_problems(tree)
    problems += _string_problems(tree, token_paths)
    pins = action_pins(workflow)
    for action, reference, rest in pins:
        if not re.fullmatch(r"[0-9a-f]{40}", reference) or not re.fullmatch(r"\s+# v\d+(?:\.\d+)*", rest):
            problems.append(f"{action}@{reference} is not pinned to a commit SHA with its version in a comment")
    parsed = sorted(text for path, text, is_key in _strings(tree) if not is_key and path.endswith(".uses"))
    if parsed != sorted(f"{action}@{reference}" for action, reference, _ in pins):
        problems.append(f"the actions used are {parsed}, and not every one is a `uses:` line whose pin can be read")
    used = {text.split("@")[0] for text in parsed}
    if used != actions:
        problems.append(f"the actions used are {sorted(used)}, expected {sorted(actions)}")
    return problems


WORKFLOWS_DIRECTORY = ".github/workflows"
# The workflow that judges a pull request's title and body; text_workflow_problems holds it.
TEXT_WORKFLOW = "pull-request-text.yml"
# Every file under .github/workflows, by name, with the triggers, actions, and crons workflow_guard_problems holds it
# to. A file not named here fails validation, so a new workflow is added here in the pull request that adds the file.
# validate.yml takes no pull_request_target, so a pull request's code never runs with the base repository's token or
# secrets. deployable.yml takes only dispatch and a weekly schedule, so it can never be a required status check or run
# on a pull request, and its schedule is Tuesday's, the day after validate.yml's Monday run. runtime-command-lines.yml
# likewise takes only dispatch and a weekly schedule, Wednesday's, the day after deployable.yml's, and
# runtime-changelogs.yml Thursday's, the day after that, and python-diagnostics.yml Friday's, the day after that.
# mutation.yml runs on pull requests only, also without pull_request_target, and its job is not the required check;
# mutation_job_problems holds it to running once a pull request is ready, never on a push to one. TEXT_WORKFLOW runs
# on pull requests only, also without pull_request_target; TOKEN_STEPS names its base job's one step, and its
# title-and-body job, which needs that job and which text_workflow_problems holds with it, is the second required
# check.
WORKFLOW_GUARDS: dict[str, tuple[list[str], set[str], tuple[str, ...]]] = {
    "deployable.yml": (
        ["workflow_dispatch", "schedule"],
        {"actions/checkout", "actions/setup-python", "actions/setup-node", "actions/upload-artifact"},
        ("23 6 * * 2",),
    ),
    "mutation.yml": (
        ["pull_request"],
        {
            "actions/checkout",
            "actions/setup-python",
            "actions/upload-artifact",
            "actions/download-artifact",
            "actions/cache/restore",
            "actions/cache/save",
        },
        (),
    ),
    "runtime-command-lines.yml": (
        ["workflow_dispatch", "schedule"],
        {"actions/checkout", "actions/setup-python", "actions/setup-node"},
        ("23 6 * * 3",),
    ),
    "runtime-changelogs.yml": (
        ["workflow_dispatch", "schedule"],
        {"actions/checkout", "actions/setup-python"},
        ("23 6 * * 4",),
    ),
    "python-diagnostics.yml": (
        ["workflow_dispatch", "schedule"],
        {"actions/checkout", "actions/setup-python"},
        ("23 6 * * 5",),
    ),
    "validate.yml": (
        ["pull_request", "push", "schedule", "workflow_dispatch"],
        {"actions/checkout", "actions/setup-python", "actions/cache"},
        ("23 6 * * 1",),
    ),
    TEXT_WORKFLOW: (["pull_request"], {"actions/checkout", "actions/setup-python"}, ()),
}


# The changelog watch's one command, which CHANGELOG_JOB runs and TOKEN_STEPS gives the token.
CHANGELOG_WATCH = 'python3 tools/runtime_changelogs.py --summary "$GITHUB_STEP_SUMMARY"'


# Each step, by its job and its name, that is given the token, with the one command it runs: validate.yml's open-issue
# query, which asks GitHub whether each issue a malformed-input known failure names is open, from a program that
# imports none of the policy checks and starts no suite; runtime-changelogs.yml's watch, which sends it to
# api.github.com alone, so the releases API answers under the token's limit rather than a hosted runner address's
# shared one; and TEXT_WORKFLOW's base check, which asks GitHub whether the pull request's base changed after its newest
# Validation run started, from a program that imports ejryan89-skill-core alone. No other step of any workflow is given
# it, and no other step of its job runs a command.
TOKEN_STEPS: dict[str, dict[tuple[str, str], str]] = {
    "validate.yml": {
        ("known-failures", "Ask whether each known failure's issue is open"): "python -B tests/known_failure_issues.py",
    },
    "runtime-changelogs.yml": {
        ("changelogs", "Watch the changelogs and the guidance pages"): CHANGELOG_WATCH,
    },
    TEXT_WORKFLOW: {
        ("base", "Ask whether the base changed since Validation started"): "python -B tests/pull_request_base.py",
    },
}
# A token step's job permissions where they are not TOKEN_JOB_PERMISSIONS: the watch reads the checkout and GitHub's
# public releases, and no issue, so its job reads `contents` alone; the base check reads the pull request's timeline,
# which `issues` grants, and validate.yml's runs on its head, which `actions` grants.
TOKEN_STEP_PERMISSIONS: dict[str, dict[str, str]] = {
    "runtime-changelogs.yml": {"contents": "read"},
    TEXT_WORKFLOW: {"contents": "read", "issues": "read", "actions": "read"},
}


# What a token step's job runs when the workflow runs on a pull request and the job's checkout takes no input but
# NO_STORED_CREDENTIAL's: the pull request's merge commit, from which GitHub also reads the workflow, so the program the
# step starts, every module it imports, and the job itself are the pull request's own, and only a fork's pull request is
# held to a read-only token. docs/design.md's row on what validation may reach and the comment directly above the job
# each state both, in these words. Pinned contract values of that row.
PULL_REQUEST_CODE_STATEMENT = (
    "on a pull request, the token reaches the code the pull request's merge commit holds at those paths"
)
SAME_REPOSITORY_STATEMENT = (
    "a pull request from a branch of this repository can change the job itself, its permissions included"
)
REACH_STATEMENTS = (PULL_REQUEST_CODE_STATEMENT, SAME_REPOSITORY_STATEMENT)
# What every job's pinned actions do with the run's token, which docs/design.md's row states in these words:
# actions/checkout and actions/setup-python take it as the default of their `token` input, so "no step is given the
# token" is true only of the steps that run a command.
ACTION_INPUT_STATEMENT = "the pinned actions take the run's token as the default of their `token` input"
# The words the retired claims below are written in, matched in text _claim_text has folded. The token by any of its
# names, an expression that reads it included, singular, plural, or possessive, after any of the words that qualify
# it: any possessive, as "the workflow's token" and "the legs' token" are, and "read-only" spelled with a hyphen,
# a space, or neither.
_CREDENTIAL = (
    r"(?:(?:(?:[\w.-]+'s?|read(?:-| )?only|workflow|github|actions|repository|repo|default|own|automatic|built-in) )*"
    r"(?:tokens?|github_token|gh_token)(?:'s?)?(?!\w)"
    r"|\$\{\{ ?(?:secrets\.github_token|github\.token) ?\}\}|(?:secrets\.github_token|github\.token)(?!\w))"
)
# A noun that stands for the token's use before it, as "access to the token" and "use of the token" do.
_ACCESS = r"(?:(?:any |read |write |full )?access to |(?:any |the )?use of )"
_CREDENTIAL_PHRASE = rf"{_ACCESS}?(?:(?:the|a|an|any|its|their|this|that) )?{_CREDENTIAL}"
# An adverb that may stand between a verb's words, as "is ever given" does.
_ADVERB = r"(?:(?:ever|also|then|otherwise|yet|still|now|\w+ly) )?"
# What may hold the token: a step, job, leg, or workflow, after up to two words that qualify it, as "no other job"
# does, and in a pair with any other noun, as "no command or step" does.
_HOLDER_NOUN = r"(?:steps?|jobs?|legs?|workflows?)"
_QUALIFIERS = r"(?:(?:other|single|one|more|further|additional|such|later|individual|remaining|separate) ){0,2}"
_HOLDER = (
    rf"{_QUALIFIERS}(?:[\w-]+ (?:or|nor|and) {_QUALIFIERS})?{_HOLDER_NOUN}(?: (?:or|nor|and) [\w-]+)?"
    r"(?: here| (?:of|in|within|inside|from) (?:(?:this|the|its|that|each|every|any|a) )?(?:[\w.-]+ )?[\w.-]+)?"
)
# The words that say none: "no", "none of the", "not one", "not a single", "zero", "neither".
_NONE = r"(?:no|none(?: of(?: the| its| these)?)?|not (?:one|a single|any)(?: of(?: the| its| these)?)?|zero|neither)"
# Each verb that gives the token to a holder, and each that withholds it, after any auxiliary: "is given", "has been
# given", "will be given", "is being given"; "holds", "should hold", "has held"; and each negated.
_GIVE = r"(?:given|passed|handed|granted|sent)"
_MODALS = r"(?:will|would|shall|should|can|could|may|might|must)"
_PASSIVE = (
    rf"(?:(?:is|are|was|were)(?: being)?|gets?|got|(?:has|have|had) been|{_MODALS} (?:be|get)|(?:does|do|did) get)"
)
_ACTIVE = r"(?:holds?|has|have|receives?|gets?|sees?|uses?|runs? with|read|reach|access)"
# Each of those verbs bare, as a modal, a negation, or "to" writes it.
_BARE = r"(?:hold|have|receive|get|see|use|read|reach|access|run with)"
# Each participle of a verb that holds the token, which the perfect and the passive with "by" write.
_HELD = r"(?:held|had|received|got|gotten|seen|used|read|reached|accessed)"
_PERFECT = rf"(?:has|have|had) (?:{_HELD}|run with)"
_GIVEN = (
    rf"(?:{_PASSIVE} {_ADVERB}{_GIVE}|{_ADVERB}(?:(?:{_MODALS}|does|do|did) {_ADVERB})?{_ACTIVE}|{_ADVERB}{_PERFECT})"
)
_NOT = r"(?: not|n't| never)"
_NEGATED_PASSIVE = (
    rf"(?:(?:is|are|was|were){_NOT}(?: being)?|(?:has|have|had){_NOT} been|{_MODALS}{_NOT} (?:be|get)"
    rf"|(?:won't|can't|cannot|shan't) (?:be|get)|(?:does|do|did){_NOT} get)"
)
_NEGATED_ACTIVE = rf"(?:(?:do|does|did|{_MODALS}){_NOT}|won't|can't|cannot|shan't|never)"
_NOT_GIVEN = (
    rf"(?:{_NEGATED_PASSIVE} {_ADVERB}{_GIVE}"
    rf"|{_NEGATED_ACTIVE} {_ADVERB}{_BARE}"
    rf"|(?:has|have|had){_NOT} (?:{_HELD}|run with)"
    r"|never (?:holds?|has|receives?|gets?|sees?|uses?)|runs? without)"
)
# The token named first: "the token is given to", "has been passed to", "reaches", "will reach", "goes to", "is
# available to", or "is held by".
_OPEN = r"(?:available|accessible|visible)"
_TO_HOLDER = rf"(?:(?:{_GIVE}|{_OPEN}) to|{_HELD} by)"
_TOKEN_GOES = (
    rf"(?:{_PASSIVE} {_ADVERB}{_TO_HOLDER}|(?:(?:{_MODALS}|does|do|did) )?(?:reach|go to)"
    r"|reaches|goes to|(?:has|have|had) (?:reached|gone to))"
)
# The token named first with its verb negated: "is not given to", "has never been passed to", "is not held by", "does
# not reach", "will not go to", before "any", "a", or "the" and the holder.
_TOKEN_KEPT = (
    rf"(?:{_NEGATED_PASSIVE} {_ADVERB}{_TO_HOLDER}|{_NEGATED_ACTIVE} (?:reach|go to)"
    rf"|(?:has|have|had){_NOT} (?:reached|gone to)|never (?:reaches|goes to))"
    r"(?: (?:any|a|an|the|one)(?: single)?)?"
)
# The end of a holder named after the token: no letter or apostrophe follows, so "no step's command", whose
# holder owns what the token reaches, is not read as the holder.
_HOLDER_END = r"(?![\w'])"
# "Alone" or "only" closing a holder, and not opening a condition, as "only as", "only through", or "only when" does.
_ALONE = r"(?:alone|only)(?! (?:as|through|by|via|when|if|where|while|in|from|with|under|after|before|because)\b)"
# "Only" and its synonyms before a sole holder, as "is given only to the query job" and "is held by only one job" do.
_SOLELY = r"(?:only|solely|exclusively)"
# A participle that holds the token after the sole holder, as "the only job receiving the token" does.
_HOLDING = r"(?:holding|having|receiving|getting|using|seeing|reading|accessing)"
# Claims a workflow comment, the row, or the runner's docstring made before the actions' default input was counted,
# each false while ACTION_INPUT_STATEMENT holds, by the meaning each is named for: that a step, job, leg, or workflow
# is given no token, or that one job alone is given it. A true statement about a step's command names the command, as
# "no command a step runs is given the token" and "the only job whose command is given the run's token" do, so no
# pattern reads it. The patterns read the verbs above and no others: a sentence in other words is the review's to judge.
# They do not read, among others: a noun before the token other than _ACCESS's, as "a copy of the token" is; a verb that
# withholds, as "lacks", "is kept from", "is withheld from", "stays out of", or "never leaves" does; two verbs joined,
# as "can see or use" are; "nothing" or "the only one" for the holder; the claim split across sentences, as "Steps:
# none is given the token." splits it; the token named only as a credential or a secret; "only" or another adverb
# before the verb, as "is only given to", "is only held by", and "the only job ever given" write it; or a contraction,
# as "the only job that's given" writes it.
RETIRED_TOKEN_CLAIMS: dict[str, re.Pattern[str]] = {
    "no step is given the token": re.compile(
        rf"\b{_NONE} {_HOLDER} (?:(?:that|which) )?{_GIVEN} {_CREDENTIAL_PHRASE}"
        rf"|\b{_HOLDER} {_NOT_GIVEN} {_CREDENTIAL_PHRASE}"
        rf"|(?<!\w){_CREDENTIAL_PHRASE} (?:{_TOKEN_GOES}|{_PASSIVE} {_ADVERB}{_GIVE}) {_NONE} "
        rf"{_HOLDER}{_HOLDER_END}"
        rf"|(?<!\w){_CREDENTIAL_PHRASE} {_TOKEN_KEPT} {_HOLDER}{_HOLDER_END}"
    ),
    "the legs hold no token": re.compile(
        rf"\b(?:holds?|held|holding|{_HOLDER} {_GIVEN}) no (?:{_ACCESS}(?:(?:the|a|an|any|its|their) )?)?{_CREDENTIAL}"
    ),
    "the only job given the run's token": re.compile(
        rf"\bthe (?:only|one|sole|single) {_HOLDER} "
        rf"(?:(?:that|which) {_GIVEN}|{_GIVE}|{_HOLDING}|with|to (?:(?:be|get) {_GIVE}|{_BARE})) "
        rf"{_CREDENTIAL_PHRASE}"
        rf"|\bonly (?:the |one |this |that )?(?:[\w-]+ )?{_HOLDER} {_GIVEN} {_CREDENTIAL_PHRASE}"
        rf"|(?<!\w){_CREDENTIAL_PHRASE} {_TOKEN_GOES} (?:the |this |that |one |a )?(?:[\w-]+ )?"
        rf"{_HOLDER_NOUN} {_ALONE}"
        rf"|(?<!\w){_CREDENTIAL_PHRASE} (?:{_PASSIVE} {_ADVERB}(?:{_GIVE}|{_HELD}|{_OPEN}) |reaches |goes )?{_SOLELY} "
        rf"(?:to |by )?(?:the |this |that |one )?(?:[\w-]+ )?{_HOLDER_NOUN}{_HOLDER_END}"
        rf"|(?<!\w){_CREDENTIAL_PHRASE} {_TOKEN_GOES} {_SOLELY} (?:the |this |that |one )?(?:[\w-]+ )?"
        rf"{_HOLDER_NOUN}{_HOLDER_END}"
    ),
}
# The parts of the repository token_claim_texts leaves out, by path or folder, each with why no claim about this
# repository's workflows is read there. Every other file a commit could include is read whole.
TOKEN_CLAIM_OMISSIONS = {
    "tests/validation/test_workflows.py": "its fixture rows write each retired claim",
    "skills/": "a shipped skill speaks of the user's repository, its jobs and steps, and the user's own gh token",
    "agents/": "a shipped agent speaks of the user's repository, as a shipped skill does",
    "tests/fixtures/": "a fixture stands for another repository, not this one's workflows",
}
# The part of a file token_claim_texts blanks rather than reads, by the openings of its first line and of the line
# after its last, with why: the rest of the file, its docstrings among them, is read.
TOKEN_CLAIM_SPANS = {
    "tests/validation/workflows.py": (
        "# What every job's pinned actions do with the run's token",
        "# The parts of the repository token_claim_texts leaves out",
        "the claim list and the patterns that spell each claim, which quote the claims they refuse",
    ),
}
# The files besides the workflows where a retired claim was made, which token_claim_read_problems requires read.
TOKEN_CLAIM_REQUIRED = (
    "tests/run_validation.py",
    "tests/known_failure_issues.py",
    "tests/validation/credentials.py",
    "docs/implementing-changes.md",
    ".github/CONTRIBUTING.md",
)
# How far either side of a mention of the token a claim can reach: each pattern's words stand within it, so
# token_claim_problems matches only the stretches of a text around a mention.
_CLAIM_REACH = 300
# A comment or quotation marker opening a line, which _claim_text drops so a claim wrapped across such lines reads
# whole.
_LINE_MARKER = re.compile(r"^\s*[#>]+")
# What _claim_text folds after NFKC: each hyphen and dash variant and the minus sign to a hyphen, the non-breaking
# hyphen among them, which NFKC makes U+2010; each typographic apostrophe to a straight one; and Markdown's backtick
# and asterisk markers dropped. The characters that render as nothing are dropped before NFKC, by flat_text's
# `invisible`.
_CLAIM_FOLD: dict[int, str | None] = {
    **dict.fromkeys((0x2010, 0x2012, 0x2013, 0x2014, 0x2015, 0x2212), "-"),
    **dict.fromkeys((0x2018, 0x2019, 0x02BC, 0x2032), "'"),
    **dict.fromkeys((ord("`"), ord("*")), None),
}
# An underscore that opens or closes a word, as Markdown's emphasis writes one; `GITHUB_TOKEN`'s stays.
_EMPHASIS_UNDERSCORE = re.compile(r"(?<!\w)_+|_+(?!\w)")
# The row of docs/design.md that states what the token reaches, found by the words it opens with.
CREDENTIALS_ROW = "| Development and CI gates need no model and no credentials:"


def _job_comment(workflow: str, job: str) -> str:
    """The comment lines directly above a job's key in the workflow's text, with each `#` and indentation removed,
    joined by spaces, so a statement wrapped across them reads as one sentence; empty when the job has none."""
    lines = text_lines(workflow)
    key = next((index for index, line in enumerate(lines) if line.startswith(" ") and line.strip() == f"{job}:"), None)
    if key is None:
        return ""
    comment: list[str] = []
    for line in reversed(lines[:key]):
        if not line.strip().startswith("#"):
            break
        comment.insert(0, line.strip().removeprefix("#").strip())
    return " ".join(comment)


def _claim_text(text: str) -> str:
    """`text` as one case-folded line for RETIRED_TOKEN_CLAIMS: each line's opening `#` or `>` markers dropped; each
    character that renders as nothing, as flat_text's `invisible` names one, such as a soft hyphen, a zero-width space,
    a variation selector, or the combining grapheme joiner, dropped; the text in Unicode's compatibility form, NFKC, so
    a no-break or thin space is a space; each _CLAIM_FOLD character
    replaced or dropped; an underscore that opens or closes a word dropped, as Markdown's emphasis writes it; and every
    run of whitespace, line breaks included, one space. A claim capitalized, emphasized, or wrapped across comment lines
    reads as one sentence."""
    joined = " ".join(_LINE_MARKER.sub("", line) for line in text_lines(text))
    shown = "".join(character for character in joined if not invisible(character))
    folded = _EMPHASIS_UNDERSCORE.sub("", unicodedata.normalize("NFKC", shown).translate(_CLAIM_FOLD))
    return " ".join(folded.casefold().split())


def token_reach_problems(workflow: str, token_steps: Mapping[tuple[str, str], str], design: str) -> list[str]:
    """Report a token step, of a workflow that runs on pull requests, whose job runs code the pull request can change
    without docs/design.md's CREDENTIALS_ROW and the comment directly above the job each stating REACH_STATEMENTS in
    their words. A token job's checkout may take only NO_STORED_CREDENTIAL's input, so it checks out the event's own
    commit, the pull request's merge commit, into the workspace; any other input, such as `ref`, `repository`, `path`,
    or `sparse-checkout`, is a form this policy does not read, so a job that starts from another tree is described here
    before it is sanctioned."""
    tree = read_workflow(workflow)
    if "pull_request" not in _triggers(tree.get("on") if isinstance(tree, dict) else None) or not token_steps:
        return []
    rows = [line for line in text_lines(design) if line.startswith(CREDENTIALS_ROW)]
    problems: list[str] = []
    for job in sorted({job for job, _ in token_steps}):
        checkouts = [
            step
            for step in _steps(_mapping(tree, "jobs", job))
            if str(step.get("uses", "")).startswith("actions/checkout@")
        ]
        problems += [
            f"job {job}'s step {step.get('name')!r} checks out with `{key}`, a form the token-reach policy does not "
            "read; state what the token reaches from that tree before sanctioning it"
            for step in checkouts
            for key in sorted(set(_mapping(step, "with")) - set(NO_STORED_CREDENTIAL))
        ]
        if not checkouts:
            continue
        comment = _job_comment(workflow, job)
        for statement in REACH_STATEMENTS:
            if len(rows) != 1 or statement not in rows[0].casefold():
                problems.append(
                    f"job {job} runs the pull request's own code with the token, and docs/design.md's row "
                    f"{CREDENTIALS_ROW!r} does not say {statement!r}"
                )
            if statement not in comment.casefold():
                problems.append(
                    f"job {job} runs the pull request's own code with the token, and the comment directly above it "
                    f"does not say {statement!r}"
                )
    return problems


def token_claim_problems(texts: Mapping[str, str], design: str) -> list[str]:
    """Report docs/design.md's CREDENTIALS_ROW not stating ACTION_INPUT_STATEMENT, and each sentence, in `design` or in
    any of `texts`, a name mapped to a text such as a workflow or a module, that makes one of RETIRED_TOKEN_CLAIMS in
    any spelling the patterns read, folded by _claim_text."""
    rows = [line for line in text_lines(design) if line.startswith(CREDENTIALS_ROW)]
    problems = []
    if len(rows) != 1 or ACTION_INPUT_STATEMENT not in rows[0]:
        problems.append(f"docs/design.md's row {CREDENTIALS_ROW!r} does not say {ACTION_INPUT_STATEMENT!r}")
    for name, text in {**texts, "docs/design.md": design}.items():
        problems += [
            f"{name} says {match.group(0)!r}, the retired claim {claim!r}, which the pinned actions' default `token` "
            "input makes untrue"
            for window in _claim_windows(_claim_text(text))
            for claim, pattern in RETIRED_TOKEN_CLAIMS.items()
            for match in pattern.finditer(window)
        ]
    return problems


def _claim_windows(folded: str) -> list[str]:
    """The stretches of a folded text within _CLAIM_REACH of a mention of the token, each name of which says "token",
    with stretches that meet joined, so no match is found twice and none is cut."""
    spans: list[list[int]] = []
    for mention in re.finditer("token", folded):
        start, end = max(0, mention.start() - _CLAIM_REACH), mention.end() + _CLAIM_REACH
        if spans and start <= spans[-1][1]:
            spans[-1][1] = end
        else:
            spans.append([start, end])
    return [folded[start:end] for start, end in spans]


def token_claim_read_problems(texts: Mapping[str, str]) -> list[str]:
    """Each of the places a retired token claim was once made, every workflow WORKFLOW_GUARDS names among them, that
    `texts` lacks: a read that found nothing finds no claim, so it fails here rather than passing."""
    required = sorted({f"{WORKFLOWS_DIRECTORY}/{name}" for name in WORKFLOW_GUARDS} | set(TOKEN_CLAIM_REQUIRED))
    return [
        f"the token-claim policy read no {name}, where a retired claim was made"
        for name in required
        if name not in texts
    ]


def token_claim_texts(root: Path, files: Iterable[Path]) -> dict[str, str]:
    """Each of `files` under `root` that token_claim_problems reads, by its path from `root`, mapped to its text: every
    one but docs/design.md, which it is given apart, and those TOKEN_CLAIM_OMISSIONS names. A byte that is not UTF-8
    is read as a replacement character, so no file is passed over for its encoding."""
    texts = {}
    for path in files:
        name = path.relative_to(root).as_posix()
        if name != "docs/design.md" and not any(
            name == omitted or (omitted.endswith("/") and name.startswith(omitted)) for omitted in TOKEN_CLAIM_OMISSIONS
        ):
            texts[name] = _outside_claim_span(name, path.read_bytes().decode("utf-8", errors="replace"))
    return texts


def _outside_claim_span(name: str, text: str) -> str:
    """`text` with the lines of its TOKEN_CLAIM_SPANS entry blanked, from the line opening with its first marker to the
    line before the one opening with its second; the whole text when `name` has no entry or a marker is missing, so a
    moved marker reads the claims and fails rather than leaving the file unread."""
    if name not in TOKEN_CLAIM_SPANS:
        return text
    first, after = TOKEN_CLAIM_SPANS[name][:2]
    lines = LINE_BREAK.split(text)
    start = next((index for index, line in enumerate(lines) if line.startswith(first)), None)
    end = next((index for index, line in enumerate(lines) if line.startswith(after)), None)
    if start is None or end is None or end <= start:
        return text
    return "\n".join(lines[:start] + [""] * (end - start) + lines[end:])


def unknown_workflow_problems(directory: Path, known: Collection[str]) -> list[str]:
    """Every entry of the workflows directory the policy does not know by name, which GitHub may run unguarded, and
    every known workflow the directory lacks. The AppleDouble sidecars macOS writes beside each workflow on a FAT,
    exFAT, or SMB volume are no workflow, and `file_presence.listed` leaves them out."""
    entries = (
        {entry.name for entry in file_presence.listed(directory)} if file_presence.is_directory(directory) else set()
    )
    problems = [
        f"{WORKFLOWS_DIRECTORY}/{name} is not a workflow the policy knows; add it to WORKFLOW_GUARDS with its triggers,"
        " actions, and crons"
        for name in sorted(entries - set(known))
    ]
    problems += [f"{WORKFLOWS_DIRECTORY}/{name} is missing" for name in sorted(set(known) - entries)]
    return problems


def _mapping(node: Node, *keys: str) -> dict[str, Node]:
    """The mapping at `keys` below `node`, or an empty one when any step of the way is not a mapping."""
    for key in keys:
        node = node.get(key) if isinstance(node, dict) else None
    return node if isinstance(node, dict) else {}


def _steps(job: dict[str, Node]) -> list[dict[str, Node]]:
    steps = job.get("steps")
    return [step for step in steps if isinstance(step, dict)] if isinstance(steps, list) else []


# The legs' name, which says their platform beside the Linux job's and from which tools/record_job_seconds.py reads
# each leg's shard index and count.
LEG_NAME = "Windows shard ${{ matrix.shard }}, Python ${{ matrix.python-version }}"


def leg_problems(workflow: str, legs: int) -> list[str]:
    """Report how validate.yml's `suite` job departs from `legs` legs on windows-latest named as Windows legs, each
    running its own shard of the validation run."""
    tree = read_workflow(workflow)
    suite = _mapping(tree, "jobs", "suite")
    problems: list[str] = []
    if suite.get("name") != LEG_NAME:
        problems.append(f"the suite's legs are named {suite.get('name')!r}, not {LEG_NAME!r}")
    expected = [f"{index}/{legs}" for index in range(1, legs + 1)]
    shards = _mapping(suite, "strategy", "matrix").get("shard")
    if shards != expected:
        problems.append(f"the suite matrix's shards are {shards}, expected {expected}")
    if suite.get("runs-on") != "windows-latest":
        problems.append(f"the suite runs on {suite.get('runs-on')}, not windows-latest")
    runs = [step for step in _steps(suite) if "tests/run_validation.py" in str(step.get("run", ""))]
    if not runs:
        problems.append("no step runs tests/run_validation.py")
    problems.extend(
        f"the step {step.get('name')} does not run its leg's --shard from matrix.shard"
        for step in runs
        if _mapping(step, "env").get("SHARD") != "${{ matrix.shard }}" or "$env:SHARD" not in str(step.get("run"))
    )
    return problems


# validate.yml's job that says which legs a run is to have, and on which every leg it may skip waits: one script that
# reads the event payload from the file GITHUB_EVENT_PATH names, never through an expression, since a pull request's
# head branch is text its author writes; it only compares that branch, and its one output is `macos`, true or false.
# The macOS legs are not to run, `macos=false`, only on a pull request's own run: a pull_request event whose head branch
# is named and does not begin `chore/merge-train-`. A pull request's macOS coverage is its merge train's run, and a push
# to main, the weekly schedule, and a dispatch keep it. Any other payload, one jq cannot read or whose head branch is
# missing, empty, or not text, leaves `macos=true`, so a run the script cannot tell apart runs macOS; a branch of any
# repository named as a train's only gains coverage, so the name is not checked further.
SCOPE_JOB = "scope"
SCOPE_SCRIPT = [
    "macos=true",
    'if [ "$GITHUB_EVENT_NAME" = pull_request ] && jq -e \'.pull_request.head.ref | type == "string" and . != "" '
    'and (startswith("chore/merge-train-") | not)\' "$GITHUB_EVENT_PATH" > /dev/null; then',
    "macos=false",
    "fi",
    'echo "macos=$macos" >> "$GITHUB_OUTPUT"',
]
# The scope job as `_mutation_job_shape` reads it: on Linux, with no checkout, no Python, and no env, and one step,
# SCOPE_SCRIPT, whose id names its output; its token holds no permission, as `scope_job_problems` holds.
SCOPE_JOB_SHAPE: dict[str, object] = {
    "name": "Legs to run",
    "needs": None,
    "if": None,
    "strategy": None,
    "runs-on": "ubuntu-latest",
    "timeout-minutes": "5",
    "checkout": [],
    "python": [],
    "scripts": [SCOPE_SCRIPT],
    "shells": [None],
    "envs": [None],
    "ids": [SCOPE_JOB],
    "order": ["run"],
    "artifacts": [],
    "caches": [],
}
SCOPE_OUTPUTS = {"macos": f"${{{{ steps.{SCOPE_JOB}.outputs.macos }}}}"}
# The jobs the required check lets skip, each by the job whose output of the skipping job's name says whether it is to
# run: the job waits on it and runs unless the output reads false, so a scope job that failed, was cancelled, or wrote
# anything else runs it, and the check lets its result be skipped only where the scope job succeeded and wrote false.
REQUIRED_SKIPS = {"macos": SCOPE_JOB}


def skip_condition(job: str, scope: str) -> str:
    """The condition `job` runs under: unless the scope job's output of its name reads false, even when the scope job
    failed, since a status function in a job's `if` runs it whatever its needs did."""
    return f"${{{{ !cancelled() && needs.{scope}.outputs.{job} != 'false' }}}}"


def skip_line(job: str, scope: str, runs: str, result: str) -> str:
    """The line of the required check's script that lets `job` skip where the env `scope`, the scope job's result, is
    success and the env `runs`, its output, reads false, and otherwise requires the env `result`, the job's result, to
    be success: a scope job that did not succeed, or any other reading of its output, an empty one included, requires
    success."""
    return (
        f'if [ "${scope}" = success ] && [ "${runs}" = false ] && [ "${result}" = skipped ]; then echo "The {job} '
        f'legs skipped, as a pull request\'s own run skips them"; else test "${result}" = success; fi'
    )


def scope_job_problems(workflow: str) -> list[str]:
    """Report how validate.yml's scope job departs from SCOPE_JOB_SHAPE and SCOPE_OUTPUTS: it holds no checkout, its
    token holds no permission, since naming `contents: none` sets every scope it does not name to none, it gives no
    step the token or any env, and it never skips a step or goes on after an error."""
    jobs = _mapping(read_workflow(workflow), "jobs")
    if SCOPE_JOB not in jobs:
        return [f"validate.yml has no {SCOPE_JOB} job, which says whether the macOS legs run"]
    job = _mapping(jobs, SCOPE_JOB)
    found = _mutation_job_shape(job)
    problems = [
        f"the {SCOPE_JOB} job's {key} is {found[key]!r}, not {value!r}"
        for key, value in SCOPE_JOB_SHAPE.items()
        if found[key] != value
    ]
    if job.get("permissions") != {"contents": "none"}:
        problems.append(f"the {SCOPE_JOB} job's permissions are {job.get('permissions')}, not exactly `contents: none`")
    if job.get("outputs") != SCOPE_OUTPUTS:
        problems.append(f"the {SCOPE_JOB} job's outputs are {job.get('outputs')}, not {SCOPE_OUTPUTS}")
    if (
        "env" in job
        or "continue-on-error" in job
        or any("continue-on-error" in step or "if" in step for step in _steps(job))
    ):
        problems.append(f"the {SCOPE_JOB} job sets an env, skips a step, or goes on after an error")
    return problems


def required_check_problems(workflow: str, jobs: tuple[str, ...], skips: Mapping[str, str] | None = None) -> list[str]:
    """Report how validate.yml's `validate` job departs from the required check over `jobs`: named `Validation`,
    as branch protection requires it, needing each of them, running when one fails, since a skipped required check
    counts as passing, and failing unless each one's result is success. None of them, nor the validate job, goes on
    after an error, at the job or at any step, since a job that does keeps the run's conclusion when one of its legs
    fails, and a step that does, such as the one that runs the validation, ends its job in success whatever it
    found.

    A job of `skips` waits on its scope job and runs under `skip_condition`, and the check needs the scope job too,
    reads its result and that output in a step's env, and lets the job's result be skipped only by `skip_line`; every
    other job of `jobs` runs with no condition, so nothing else can skip and pass."""
    skips = {} if skips is None else skips
    tree = read_workflow(workflow)
    validate = _mapping(tree, "jobs", "validate")
    problems: list[str] = []
    problems += _skip_problems(tree, jobs, skips)
    if validate.get("name") != "Validation":
        problems.append(f"the validate job is named {validate.get('name')!r}, not the required check 'Validation'")
    if validate.get("if") != "${{ !cancelled() }}":
        problems.append("the validate job does not run when a job it needs fails, so a red job would skip the check")
    needs = validate.get("needs")
    needed = [needs] if isinstance(needs, str) else needs if isinstance(needs, list) else []
    steps = _steps(validate)
    for job in jobs:
        if job not in needed:
            problems.append(f"the validate job does not need the {job} job, so it could fail without failing the check")
        result = f"${{{{ needs.{job}.result }}}}"
        names = [name for step in steps for name, value in _mapping(step, "env").items() if value == result]
        if not any(f'test "${name}" = success' in str(step.get("run", "")) for step in steps for name in names):
            problems.append(f"no step of the validate job fails unless the {job} job's result is success")
    for job in [*jobs, "validate"]:
        settings = _mapping(tree, "jobs", job)
        if "continue-on-error" in settings:
            problems.append(f"the {job} job sets continue-on-error, so a red leg would not fail the run")
        problems += [
            f"the {job} job's step {step.get('name', index)!r} sets continue-on-error, so its failure would not fail "
            "the job"
            for index, step in enumerate(_steps(settings), start=1)
            if "continue-on-error" in step
        ]
    return problems


def _skip_problems(tree: Node, jobs: tuple[str, ...], skips: Mapping[str, str]) -> list[str]:
    """How the jobs of `jobs` and the validate job depart from `skips`, as `required_check_problems` says."""
    problems: list[str] = []
    validate = _mapping(tree, "jobs", "validate")
    steps = _steps(validate)
    needs = validate.get("needs")
    needed = [needs] if isinstance(needs, str) else needs if isinstance(needs, list) else []
    workflow_jobs = _mapping(tree, "jobs")
    for job, scope in skips.items():
        if job not in jobs:
            problems.append(f"a skip is named for the {job} job, which is not one of the jobs the check needs")
        elif job not in workflow_jobs:
            problems.append(f"the workflow has no {job} job, so a skip is named for nothing")
        if scope not in workflow_jobs:
            problems.append(f"the workflow has no {scope} job, which says whether the {job} legs run")
    for job in jobs:
        settings = _mapping(tree, "jobs", job)
        found = settings.get("if")
        if job not in skips:
            if found is not None:
                problems.append(f"the {job} job runs only if {found}, so it could skip and pass the check")
            continue
        scope = skips[job]
        if settings.get("needs") not in (scope, [scope]):
            problems.append(f"the {job} job needs {settings.get('needs')}, not the {scope} job alone")
        if scope not in needed:
            problems.append(f"the validate job does not need the {scope} job, so it cannot tell where {job} may skip")
        condition = skip_condition(job, scope)
        if found != condition:
            runs = "with no condition" if found is None else f"if {found}"
            problems.append(
                f"the {job} job runs {runs}, not if {condition}, so it could skip where it is to run, or run where "
                "it is not"
            )
        wanted = {
            "scope": f"${{{{ needs.{scope}.result }}}}",
            "runs": f"${{{{ needs.{scope}.outputs.{job} }}}}",
            "result": f"${{{{ needs.{job}.result }}}}",
        }
        lines = []
        for step in steps:
            env = _mapping(step, "env")
            names = {role: [name for name, value in env.items() if value == read] for role, read in wanted.items()}
            lines += [
                (step, skip_line(job, scope_name, runs, result))
                for scope_name in names["scope"]
                for runs in names["runs"]
                for result in names["result"]
            ]
        if not lines:
            problems.append(
                f"no step of the validate job reads the {job} job's result with the {scope} job's result and output"
            )
        elif not any(line in _script_lines(step) for step, line in lines):
            problems.append(
                f"no step of the validate job lets the {job} job skip only where the {scope} job succeeded and wrote "
                "false, and requires its success elsewhere"
            )
    return problems


# The Linux legs' name, shaped as the Windows legs' is, from which tools/record_job_seconds.py reads each Linux leg's
# shard index and count. Its Python is the matrix's, which setup-python installs, so the name says what runs.
LINUX_LEG_NAME = "Linux shard ${{ matrix.shard }}, Python ${{ matrix.python-version }}"
# The Linux legs' Python, as the Windows legs': the floor on every run, and the latest stable
# release beside it on the weekly schedule only, so the Linux-only branches meet a new interpreter without it blocking
# a pull request through the required check.
LINUX_PYTHON = "${{ github.event_name == 'schedule' && fromJSON('[\"3.14\", \"3.x\"]') || fromJSON('[\"3.14\"]') }}"
# What every leg's validation step runs, its whole script but its comments, on Windows, Linux, and macOS alike: its own
# shard, every suite outside a pull request, and on a pull request none of the checks that judge its title and body,
# which TEXT_WORKFLOW runs on each edit, so an edit of the text never touches the legs.
LEG_VALIDATION_LINES = (
    "$arguments = @('-B', 'tests/run_validation.py', '-v', '--shard', $env:SHARD)",
    "if ($env:GITHUB_EVENT_NAME -ne 'pull_request') { $arguments += '--full' }",
    "else { $arguments += '--no-pr-checks' }",
    "python @arguments",
    "if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }",
)


# The Linux legs check ShellCheck's release archive against the workflow's pinned digest before extracting it, and
# the macOS legs theirs with the tool macOS has for it.
LINUX_SHELLCHECK_DIGEST_CHECK = 'echo "$SHELLCHECK_LINUX_SHA256  $archive" | sha256sum --check --strict'
MACOS_SHELLCHECK_DIGEST_CHECK = 'echo "$SHELLCHECK_MACOS_SHA256  $archive" | shasum --algorithm 256 --check --strict'
# The macOS legs' name, shaped as the Linux legs' is, from which tools/record_job_seconds.py reads each macOS leg's
# shard index and count.
MACOS_LEG_NAME = "macOS shard ${{ matrix.shard }}, Python ${{ matrix.python-version }}"
# The lines a macOS job runs, before validation or the deployer, to put Homebrew's Bash ahead of the image's /bin/bash,
# a Bash 3.2 older than validation's Bash floor, on PATH, as docs/installation.md tells a Mac to. They put Homebrew's
# Bash folder alone ahead: the whole of Homebrew's bin also holds Homebrew's python3 and node, which would then run in
# place of the ones the job set up, and a skill's Python command is python3 on macOS. The Linux image's own Bash meets
# the floor.
MACOS_BASH_INSTALL = ("brew install bash", 'echo "$(brew --prefix bash)/bin" >> "$GITHUB_PATH"')
# The one other folder a POSIX validation job puts ahead on PATH: the pinned ShellCheck's own.
SHELLCHECK_PATH_ENTRY = 'echo "$shellcheck" >> "$GITHUB_PATH"'
# validate.yml's jobs that run the whole validation on a POSIX platform, by job: the runner, the legs' name, the check
# of ShellCheck's release archive against its pinned digest, and the lines that install the Bash validation runs.
POSIX_VALIDATION_JOBS: dict[str, tuple[str, str, str, tuple[str, ...]]] = {
    "linux": ("ubuntu-latest", LINUX_LEG_NAME, LINUX_SHELLCHECK_DIGEST_CHECK, ()),
    "macos": ("macos-latest", MACOS_LEG_NAME, MACOS_SHELLCHECK_DIGEST_CHECK, MACOS_BASH_INSTALL),
}


# The pull request events validate.yml runs on: not `edited`, since a pull request's title and body are TEXT_WORKFLOW's,
# so an edit of either starts no leg and leaves Validation's result as it was.
VALIDATE_PULL_REQUEST_TRIGGERS = ["opened", "synchronize", "reopened"]
# The jobs of validate.yml whose step VALIDATION_STEP runs the legs' validation.
LEG_JOBS = ("suite", "linux", "macos")
VALIDATION_STEP = "Run repository validation"
# What a step reads or passes that is a pull request's title or body.
PULL_REQUEST_TEXT = ("--pr-title", "--pr-body", "pull_request.title", "pull_request.body")


def validate_text_problems(workflow: str) -> list[str]:
    """Report how validate.yml departs from leaving the pull request's title and body to TEXT_WORKFLOW: it runs on no
    `edited` event, each leg's VALIDATION_STEP runs LEG_VALIDATION_LINES whole, and nothing reads or passes the title
    or the body, in a step's commands, its env, or its with, or in a job's or the workflow's env; a comment in a step's
    script is not read."""
    tree = read_workflow(workflow)
    problems: list[str] = []
    types = _mapping(tree, "on", "pull_request").get("types")
    if types != VALIDATE_PULL_REQUEST_TRIGGERS:
        problems.append(f"validation runs on pull request events {types}, not {VALIDATE_PULL_REQUEST_TRIGGERS}")
    jobs = _mapping(tree, "jobs")
    for name in LEG_JOBS:
        steps = [step for step in _steps(_mapping(jobs, name)) if step.get("name") == VALIDATION_STEP]
        if [_script_lines(step) for step in steps] != [list(LEG_VALIDATION_LINES)]:
            problems.append(f"the {name} job's step {VALIDATION_STEP!r} does not run LEG_VALIDATION_LINES whole")
    # A list, not a mapping: two steps of a job may share a name, or have none.
    readers = [("the workflow's env", _values(tree, "env"))]
    for name in jobs:
        job = _mapping(jobs, name)
        readers.append((f"the {name} job's env", _values(job, "env")))
        for step in _steps(job):
            texts = [*_script_lines(step), *_values(step, "env"), *_values(step, "with")]
            readers.append((f"the {name} job's step {step.get('name')!r}", texts))
    problems += [
        f"{reader} reads the pull request's text, {text!r}"
        for reader, texts in readers
        for text in PULL_REQUEST_TEXT
        if any(text in found for found in texts)
    ]
    return problems


def _values(node: Node, key: str) -> list[str]:
    """The values of a mapping a workflow, job, or step holds under `key`, such as its env or with, as text."""
    return [str(value) for value in _mapping(node, key).values()]


# The workflow that judges a pull request's title and body, the required check TEXT_CHECK beside Validation. It runs on
# every event that changes either, and on every push, since the checks also read the branch; each run reads the text
# its own event carries in the payload, so the newest run is the newest text's verdict. A newer event cancels the older
# run, whose text it replaces.
TEXT_TRIGGERS = ["opened", "synchronize", "reopened", "edited"]
TEXT_CONCURRENCY = {"group": "${{ github.workflow }}-${{ github.ref }}", "cancel-in-progress": "true"}
# The title-and-body job's first step's script: it fails unless the base job succeeded. The job runs whatever the base
# job did, since a required check skipped with it would count as passing.
TEXT_BASE_GATE = [
    'if [ "$BASE" != success ]; then',
    'echo "::error::The base check did not pass: $BASE."',
    # The runner's rule and FAILED line, from which the shepherd names a failing check, so its DEFECT line names this.
    'echo "======================================================================"',
    'echo "FAILED Pull request base"',
    "exit 1",
    "fi",
]
# The base job's one command, which TOKEN_STEPS gives the token: tests/pull_request_base.py fails while the newest
# Validation run on the head started before the pull request's newest base change.
TEXT_BASE_CHECK = "python -B tests/pull_request_base.py"
# The title-and-body job's checking step's script but its comments: a base change, which does not rerun Validation,
# fails the check at once on the event that made it; then the title and the body go from the payload to files, never
# through an expression, and the runner runs the checks that judge them alone.
TEXT_SCRIPT = [
    'if jq -e \'.action == "edited" and .changes.base != null\' "$GITHUB_EVENT_PATH" > /dev/null; then',
    'echo "::error::The base changed, which reruns no Validation: push, or close and reopen the pull request."',
    # The runner's rule and FAILED line, as TEXT_BASE_GATE prints them, so the shepherd's DEFECT line names the check.
    'echo "======================================================================"',
    'echo "FAILED Pull request base"',
    "exit 1",
    "fi",
    'jq -j \'.pull_request.title // ""\' "$GITHUB_EVENT_PATH" > "$RUNNER_TEMP/pull-request-title.txt"',
    'jq -j \'.pull_request.body // ""\' "$GITHUB_EVENT_PATH" > "$RUNNER_TEMP/pull-request-body.md"',
    'python -B tests/run_validation.py -v --pr-title "$RUNNER_TEMP/pull-request-title.txt" --pr-body '
    '"$RUNNER_TEMP/pull-request-body.md"',
]
TEXT_JOBS: dict[str, dict[str, object]] = {
    "base": {
        "name": "Pull request base",
        "needs": None,
        "if": None,
        "runs-on": "ubuntu-latest",
        "strategy": None,
        "timeout-minutes": "5",
        "checkout": dict(NO_STORED_CREDENTIAL),
        "python": {"python-version": "3.14"},
        "scripts": [[TEXT_BASE_CHECK]],
        "shells": [None],
        "envs": [{"GH_TOKEN": "${{ github.token }}"}],
        "ids": [],
        "order": ["checkout", "setup-python", "run"],
        "artifacts": [],
        "caches": [],
    },
    "title-and-body": {
        "name": TEXT_CHECK,
        "needs": "base",
        "if": "${{ !cancelled() }}",
        "runs-on": "ubuntu-latest",
        "strategy": None,
        "timeout-minutes": "10",
        "checkout": {"fetch-depth": "0", **NO_STORED_CREDENTIAL},
        "python": {"python-version": "3.14"},
        "scripts": [TEXT_BASE_GATE, TEXT_SCRIPT],
        "shells": [None, None],
        "envs": [{"BASE": "${{ needs.base.result }}"}, None],
        "ids": [],
        "order": ["run", "checkout", "setup-python", "run"],
        "artifacts": [],
        "caches": [],
    },
}
# Each job's permissions: the base job's are its token step's, and the title-and-body job reads `contents` alone.
TEXT_PERMISSIONS: dict[str, dict[str, str]] = {
    "base": {"contents": "read", "issues": "read", "actions": "read"},
    "title-and-body": {"contents": "read"},
}


def text_workflow_problems(workflow: str) -> list[str]:
    """Report how TEXT_WORKFLOW departs from judging each event's title and body and the pull request's base: named
    TEXT_CHECK, on TEXT_TRIGGERS, one run per pull request at a time as TEXT_CONCURRENCY says, and the jobs TEXT_JOBS
    gives, the base job asking whether the base changed after the newest Validation run started and the title-and-body
    job, the required check, needing it and failing unless it succeeded, each with the permissions TEXT_PERMISSIONS
    gives it, never told to go on after an error."""
    tree = read_workflow(workflow)
    problems: list[str] = []
    if not isinstance(tree, dict) or tree.get("name") != TEXT_CHECK:
        problems.append(f"the workflow's name is not {TEXT_CHECK!r}")
    types = _mapping(tree, "on", "pull_request").get("types")
    if types != TEXT_TRIGGERS:
        problems.append(f"the check runs on pull request events {types}, not {TEXT_TRIGGERS}")
    if _mapping(tree, "concurrency") != TEXT_CONCURRENCY:
        problems.append(f"the workflow's concurrency is {_mapping(tree, 'concurrency')}, not {TEXT_CONCURRENCY}")
    jobs = _mapping(tree, "jobs")
    if list(jobs) != list(TEXT_JOBS):
        return [*problems, f"the workflow's jobs are {list(jobs)}, not {list(TEXT_JOBS)}"]
    for name, expected in TEXT_JOBS.items():
        job = _mapping(jobs, name)
        found = _mutation_job_shape(job)
        problems += [
            f"the {name} job's {key} is {found[key]!r}, not {value!r}"
            for key, value in expected.items()
            if found[key] != value
        ]
        if job.get("permissions") != TEXT_PERMISSIONS[name]:
            problems.append(f"the {name} job's permissions are {job.get('permissions')}, not {TEXT_PERMISSIONS[name]}")
        if "continue-on-error" in job or any("continue-on-error" in step or "if" in step for step in _steps(job)):
            problems.append(f"the {name} job skips a step or goes on after an error")
    return problems


def posix_job_problems(workflow: str, legs: int, job: str = "linux") -> list[str]:
    """Report how validate.yml's `job`, one of POSIX_VALIDATION_JOBS, departs from one validation run on its runner
    dealt across `legs` legs named as its platform's legs, each running its own shard, every leg reporting rather than
    the first failure cancelling the rest: the checkout's whole history, the matrix's Pythons as LINUX_PYTHON gives
    them, the floor and, on the weekly schedule, the latest stable release beside it, each leg's own read by its name
    and installed by setup-python, with pip's cache keyed on requirements/requirements-dev.txt, ShellCheck from the
    pinned release's archive checked against its pinned digest, PSScriptAnalyzer at the workflow's pin, the Bash its
    platform's image lacks installed in one step before validation runs, no folder put ahead on PATH but that Bash's and
    the pinned ShellCheck's, and the Windows legs' validation step. A PATH written through GITHUB_ENV before the verify
    step is not read; no POSIX leg writes one. `required_check_problems` holds it inside the required check,
    `tool_cache_problems` its tool caches, and `pinned_tool_problems` its verify step."""
    runner, leg_name, digest_check, bash_install = POSIX_VALIDATION_JOBS[job]
    tree = read_workflow(workflow)
    linux = _mapping(tree, "jobs", job)
    if not linux:
        return [f"there is no {job} job"]
    problems: list[str] = []
    if linux.get("runs-on") != runner:
        problems.append(f"the {job} job runs on {linux.get('runs-on')}, not {runner}")
    if linux.get("name") != leg_name:
        problems.append(f"the {job} job's legs are named {linux.get('name')!r}, not {leg_name!r}")
    strategy = _mapping(linux, "strategy")
    expected = [f"{index}/{legs}" for index in range(1, legs + 1)]
    shards = _mapping(strategy, "matrix").get("shard")
    if shards != expected:
        problems.append(f"the {job} matrix's shards are {shards}, expected {expected}")
    pythons = _mapping(strategy, "matrix").get("python-version")
    if pythons != LINUX_PYTHON:
        problems.append(f"the {job} matrix's Python is {pythons}, expected {LINUX_PYTHON}")
    if strategy.get("fail-fast") != "false":
        problems.append(f"the {job} matrix does not set fail-fast: false, so one red leg would cancel the other")
    steps = _steps(linux)
    checkouts = [_mapping(step, "with") for step in steps if str(step.get("uses", "")).startswith("actions/checkout@")]
    if checkouts != [{"fetch-depth": "0", **NO_STORED_CREDENTIAL}]:
        problems.append(
            f"the {job} job checks out {checkouts}, not the whole history with fetch-depth 0 and no stored credential"
        )
    python = [_mapping(step, "with") for step in steps if str(step.get("uses", "")).startswith("actions/setup-python@")]
    setup = {
        "python-version": "${{ matrix.python-version }}",
        "cache": "pip",
        "cache-dependency-path": "requirements/requirements-dev.txt",
    }
    if python != [setup]:
        problems.append(
            f"the {job} job sets up Python as {python}, not the matrix's with pip's cache on "
            "requirements/requirements-dev.txt"
        )
    scripts = [str(step.get("run", "")) for step in steps]
    problems.extend(
        f"no step of the {job} job runs {install!r}"
        for install in (
            digest_check,
            "Install-Module PSScriptAnalyzer -RequiredVersion $env:PSSCRIPTANALYZER_VERSION ",
            "python -m pip install --require-hashes --only-binary :all: -r requirements/requirements-dev.txt",
        )
        if not any(install in script for script in scripts)
    )
    if bash_install:
        before = [
            {line.strip() for line in text_lines(str(step.get("run", "")))}
            for step in steps[: _validation_index(steps)]
        ]
        if not any(set(bash_install) <= lines for lines in before):
            problems.append(f"no step of the {job} job runs {list(bash_install)} before validation runs")
    entries = {SHELLCHECK_PATH_ENTRY, *(line for line in bash_install if "GITHUB_PATH" in line)}
    problems.extend(
        f"the {job} job puts another folder ahead on PATH, {line!r}, so validation may run a program other than "
        "the one its job set up"
        for step in steps
        for line in _script_lines(step)
        if "GITHUB_PATH" in line and line not in entries
    )
    runs = [step for step in steps if "tests/run_validation.py" in str(step.get("run", ""))]
    if len(runs) != 1:
        problems.append(f"the {job} job has {len(runs)} steps that run tests/run_validation.py, not one")
    return [*problems, *(problem for step in runs for problem in _leg_step_problems(step))]


def _leg_step_problems(step: dict[str, Node]) -> list[str]:
    """How a POSIX leg's validation step departs from the Windows legs': its shell, its shard, and its whole script."""
    problems = []
    if step.get("shell") != "pwsh":
        problems.append(f"the step {step.get('name')} runs in {step.get('shell')}, not pwsh as the legs' does")
    if _mapping(step, "env").get("SHARD") != "${{ matrix.shard }}":
        problems.append(f"the step {step.get('name')} does not run its leg's --shard from matrix.shard")
    if _script_lines(step) != list(LEG_VALIDATION_LINES):
        problems.append(f"the step {step.get('name')} does not run LEG_VALIDATION_LINES, whole and in order")
    return problems


def tool_cache_problems(workflow: str, caches: dict[str, str], job: str = "suite") -> list[str]:
    """Report how validate.yml's tool caches in `job` depart from `caches`: each `actions/cache` key, mapped to the
    install command that runs when it misses. Every version a key names is a workflow-level `env` pin, so the install
    and the key read one declaration, and pip's cache is keyed on requirements/requirements-dev.txt."""
    tree = read_workflow(workflow)
    steps = _steps(_mapping(tree, "jobs", job))
    keys = [
        str(_mapping(step, "with").get("key"))
        for step in steps
        if str(step.get("uses", "")).startswith("actions/cache@")
        and not str(_mapping(step, "with").get("key")).startswith(MYPY_CACHE_PREFIX)
    ]
    problems: list[str] = []
    if sorted(keys) != sorted(caches):
        problems.append(f"the cache keys are {keys}, expected {sorted(caches)}")
    pins = _mapping(tree, "env")
    scripts = "\n".join(str(step.get("run", "")) for step in steps)
    for key, command in caches.items():
        problems.extend(
            f"the cache key {key} reads {name}, which the workflow's env does not pin"
            for name in re.findall(r"\$\{\{ env\.(\w+) \}\}", key)
            if name not in pins
        )
        if command not in scripts:
            problems.append(f"no step runs {command!r} when the cache keyed {key} misses")
    python = [_mapping(step, "with") for step in steps if str(step.get("uses", "")).startswith("actions/setup-python@")]
    if [{"cache": item.get("cache"), "path": item.get("cache-dependency-path")} for item in python] != [
        {"cache": "pip", "path": "requirements/requirements-dev.txt"}
    ]:
        problems.append("setup-python does not cache pip keyed on requirements/requirements-dev.txt")
    return problems


# mypy's cache, which tool_cache_problems leaves to mypy_cache_problems: a folder the type checks write under, each in a
# folder of its own, restored for the leg, since each leg's deal runs its own type checks, on the runner's platform and
# the Python setup-python installed, which mypy writes its cache for, and requirements/requirements-dev.txt, which pins
# mypy. A key is saved once, so the standard library's stubs, most of what mypy parses, stay cached until one of them
# changes, while the repository's own modules are checked again as they change.
MYPY_CACHE_PREFIX = "mypy-"
MYPY_CACHE_KEY = (
    f"{MYPY_CACHE_PREFIX}${{{{ runner.os }}}}-${{{{ steps.python.outputs.python-version }}}}-"
    "${{ strategy.job-index }}-${{ hashFiles('requirements/requirements-dev.txt') }}"
)
MYPY_CACHE_PATH = "${{ runner.temp }}/mypy-cache"


def mypy_cache_problems(workflow: str, job: str) -> list[str]:
    """Report how validate.yml's `job` departs from restoring mypy's cache, keyed by MYPY_CACHE_KEY, before validation
    runs, and from naming its folder in MYPY_CACHE_VARIABLE to every step that runs validation."""
    steps = _steps(_mapping(read_workflow(workflow), "jobs", job))
    caches = [
        (index, _mapping(step, "with"))
        for index, step in enumerate(steps)
        if str(step.get("uses", "")).startswith("actions/cache@")
        and str(_mapping(step, "with").get("key")).startswith(MYPY_CACHE_PREFIX)
    ]
    expected = {"path": MYPY_CACHE_PATH, "key": MYPY_CACHE_KEY}
    problems: list[str] = []
    if [settings for _, settings in caches] != [expected]:
        problems.append(
            f"the {job} job restores mypy's cache as {[settings for _, settings in caches]}, not {expected}"
        )
    elif caches[0][0] > _validation_index(steps):
        problems.append(f"the {job} job restores mypy's cache after validation runs")
    if [step.get("id") for step in steps if str(step.get("uses", "")).startswith("actions/setup-python@")] != [
        "python"
    ]:
        problems.append(f"the {job} job's setup-python step is not the step `python` the cache key reads")
    runs = [step for step in steps if "tests/run_validation.py" in str(step.get("run", ""))]
    problems.extend(
        f"the step {step.get('name')} does not name {MYPY_CACHE_PATH} in {MYPY_CACHE_VARIABLE}"
        for step in runs
        if _mapping(step, "env").get(MYPY_CACHE_VARIABLE) != MYPY_CACHE_PATH
    )
    return problems


# What each job's verify step runs before validation: the ShellCheck validation runs and the PSScriptAnalyzer it loads
# are the workflow's pins, or the step fails.
PINNED_TOOL_LINES = (
    "$shellcheck = [string]((shellcheck --version) -match '^version: ' -replace '^version: ')",
    "if ($shellcheck -ne $env:SHELLCHECK_VERSION) { throw \"ShellCheck is '$shellcheck', not the pin "
    '$env:SHELLCHECK_VERSION" }',
    "$analyzer = [string](Get-Module -ListAvailable PSScriptAnalyzer | Sort-Object Version -Descending | "
    "Select-Object -First 1).Version",
    "if ($analyzer -ne $env:PSSCRIPTANALYZER_VERSION) { throw \"PSScriptAnalyzer is '$analyzer', not the pin "
    '$env:PSSCRIPTANALYZER_VERSION" }',
)
# The verify step's loop over the tools, which starts at Python and prints the version each resolves to, so a leg whose
# matrix names `3.x` logs the release it ran.
RESOLVED_PYTHON_LOOP = "foreach ($command in @('python', "
RESOLVED_VERSION_LINE = "& $resolved.Source --version"
# The informational lookup of the gallery's latest PSScriptAnalyzer, which only the weekly run waits on.
GALLERY_LOOKUP = "Find-Module PSScriptAnalyzer"
SCHEDULE_ONLY = "github.event_name == 'schedule'"


def _validation_index(steps: list[dict[str, Node]]) -> int:
    """The index of the first step that runs tests/run_validation.py, or the step count when none does."""
    runs = [index for index, step in enumerate(steps) if "tests/run_validation.py" in str(step.get("run", ""))]
    return runs[0] if runs else len(steps)


def pinned_tool_problems(workflow: str, job: str) -> list[str]:
    """Report how validate.yml's `job` departs from verifying, in a pwsh step before validation runs, that its
    ShellCheck and newest PSScriptAnalyzer are the workflow's pins and printing the Python it resolves, and from
    querying the gallery for the latest PSScriptAnalyzer anywhere but in a step the weekly schedule alone runs."""
    steps = _steps(_mapping(read_workflow(workflow), "jobs", job))
    before = steps[: _validation_index(steps)]
    verifies = [
        step
        for step in before
        if step.get("shell") == "pwsh"
        and all(line in {raw.strip() for raw in text_lines(str(step.get("run", "")))} for line in PINNED_TOOL_LINES)
    ]
    problems: list[str] = []
    if not verifies:
        problems.append(f"no pwsh step of the {job} job verifies the pinned tools before validation runs")
    for step in verifies:
        lines = [raw.strip() for raw in text_lines(str(step.get("run", "")))]
        if not any(line.startswith(RESOLVED_PYTHON_LOOP) for line in lines) or RESOLVED_VERSION_LINE not in lines:
            problems.append(f"the step {step.get('name')} of the {job} job does not print the Python it resolves")
    problems.extend(
        f"the step {step.get('name')} of the {job} job queries the gallery on every event, not on the schedule only"
        for step in steps
        if GALLERY_LOOKUP in str(step.get("run", "")) and step.get("if") != SCHEDULE_ONLY
    )
    return problems


# The Windows legs' real-time protection reading. It read off on every leg, so no exclusion applies, and the reading
# costs seconds, so only the weekly run waits on it.
DEFENDER_LINES = (
    "$enabled = (Get-MpComputerStatus -ErrorAction Stop).RealTimeProtectionEnabled",
    'Write-Host "Defender real-time protection enabled: $enabled"',
)
DEFENDER_READ = "Get-MpComputerStatus"
DEFENDER_EXCLUSION = "Add-MpPreference"


def defender_problems(workflow: str) -> list[str]:
    """Report how validate.yml's Windows legs depart from printing Defender's real-time protection state in a pwsh
    step the weekly schedule alone runs, reading it in no other step, and adding no exclusion."""
    steps = _steps(_mapping(read_workflow(workflow), "jobs", "suite"))
    problems: list[str] = []
    if not any(
        step.get("shell") == "pwsh"
        and step.get("if") == SCHEDULE_ONLY
        and all(line in {raw.strip() for raw in text_lines(str(step.get("run", "")))} for line in DEFENDER_LINES)
        for step in steps
    ):
        problems.append("no pwsh step of the suite job prints Defender's real-time protection state on the schedule")
    problems.extend(
        f"the step {step.get('name')} of the suite job reads Defender's real-time protection on every event"
        for step in steps
        if DEFENDER_READ in str(step.get("run", "")) and step.get("if") != SCHEDULE_ONLY
    )
    problems.extend(
        f"the step {step.get('name')} of the suite job adds a Defender exclusion, which never applied"
        for step in steps
        if DEFENDER_EXCLUSION in str(step.get("run", ""))
    )
    return problems


# The Linux legs' reading of the image's PSScriptAnalyzer: the step of this id records whether the pinned version is
# installed, and the module's cache and its install run only when it is not.
IMAGE_MODULE_STEP = "psscriptanalyzer-image"
IMAGE_MODULE_LINES = (
    "$found = @(Get-Module -ListAvailable PSScriptAnalyzer | Where-Object { [string]$_.Version -eq "
    "$env:PSSCRIPTANALYZER_VERSION })",
    'Add-Content -LiteralPath $env:GITHUB_OUTPUT -Value "installed=$(([string]($found.Count -gt 0))'
    '.ToLowerInvariant())"',
)
NOT_ON_IMAGE = f"steps.{IMAGE_MODULE_STEP}.outputs.installed != 'true'"
MODULE_CACHE_KEY = "psscriptanalyzer-${{ runner.os }}-${{ env.PSSCRIPTANALYZER_VERSION }}"
MODULE_INSTALL = "Install-Module PSScriptAnalyzer -RequiredVersion $env:PSSCRIPTANALYZER_VERSION "


def image_module_problems(workflow: str, job: str) -> list[str]:
    """Report how validate.yml's `job` departs from restoring and installing PSScriptAnalyzer only when the image lacks
    the pin: one pwsh step with id IMAGE_MODULE_STEP records on every event, before validation runs, whether the
    pinned version is installed; the module's cache, after it, runs only when it is not; and each install, after it,
    only when it is not and the cache missed. `pinned_tool_problems` holds the verify step that checks the result
    either way, and `tool_cache_problems` the cache's key and install."""
    steps = _steps(_mapping(read_workflow(workflow), "jobs", job))
    probes = [index for index, step in enumerate(steps) if step.get("id") == IMAGE_MODULE_STEP]
    if len(probes) != 1:
        return [f"the {job} job has {len(probes)} steps with id {IMAGE_MODULE_STEP}, not one"]
    first = probes[0]
    probe = steps[first]
    problems: list[str] = []
    if first > _validation_index(steps):
        problems.append(f"the step {probe.get('name')} of the {job} job reads the image after validation runs")
    lines = {raw.strip() for raw in text_lines(str(probe.get("run", "")))}
    if probe.get("shell") != "pwsh" or "if" in probe or not all(line in lines for line in IMAGE_MODULE_LINES):
        problems.append(
            f"the step {probe.get('name')} of the {job} job does not record, on every event, whether the image has "
            "the pinned PSScriptAnalyzer"
        )
    caches = [
        (index, step) for index, step in enumerate(steps) if _mapping(step, "with").get("key") == MODULE_CACHE_KEY
    ]
    problems.extend(
        f"the step {step.get('name')} of the {job} job restores PSScriptAnalyzer's cache whether or not the image has "
        "the pin"
        for index, step in caches
        if index < first or step.get("if") != NOT_ON_IMAGE
    )
    hits = " && ".join(f"steps.{step.get('id')}.outputs.cache-hit != 'true'" for _, step in caches)
    expected = f"{NOT_ON_IMAGE} && {hits}" if hits else NOT_ON_IMAGE
    problems.extend(
        f"the step {step.get('name')} of the {job} job installs PSScriptAnalyzer whether or not the image has the pin, "
        f"or over a cache hit: its condition is {step.get('if')!r}, not {expected!r}"
        for index, step in enumerate(steps)
        if MODULE_INSTALL in str(step.get("run", "")) and (index < first or step.get("if") != expected)
    )
    return problems


def _verify_commands(script: str) -> list[list[str]]:
    """Read the verify invocations as command data, not executable PowerShell. The pinned syntax uses literal
    arguments and parenthesized Join-Path calls; quoted labels stay one argument and comments supply no command."""
    commands = []
    for line in text_lines(script):
        if not re.match(r"^\s*python\s+(?:deploy\.py|tools/deployable_report\.py)\s+verify(?:\s|$)", line):
            continue
        lexer = shlex.shlex(line, posix=False, punctuation_chars="|()")
        lexer.whitespace_split = True
        commands.append(list(lexer))
    return commands


def _verify_pair_problems(commands: list[list[str]], filename: str) -> list[str]:
    saved = [["(", "Join-Path", "$env:LOGS", f"{quote}{filename}{quote}", ")"] for quote in ("'", '"')]
    producers = [command for command in commands if command[:3] == ["python", "deploy.py", "verify"]]
    expected = [["python", "deploy.py", "verify", "2>&1", "|", "Tee-Object", "-FilePath", *path] for path in saved]
    problems = []
    if len(commands) != 2 or len(producers) != 1 or commands[0] not in expected:
        problems.append(f"deploy.py verify must save exactly {filename} through Tee-Object -FilePath before its report")
    reports = [command for command in commands if command[:3] == ["python", "tools/deployable_report.py", "verify"]]
    option = "--deploy-verify-log"
    if len(reports) != 1 or reports[0].count(option) != 1:
        problems.append(f"exactly one deployable_report.py verify must pass {option} for {filename} in this step")
    else:
        offset = reports[0].index(option) + 1
        if reports[0][offset : offset + 5] not in saved:
            problems.append(f"deployable_report.py verify must read {filename} with {option} (Join-Path $env:LOGS)")
    return problems


def verify_log_problems(workflow: str) -> list[str]:
    """Hold deployable.yml's first and second verify reports to the exact log their own step writes, in order."""
    steps = _steps(_mapping(read_workflow(workflow), "jobs", "deployable"))
    pairs: list[tuple[str, list[list[str]]]] = []
    problems: list[str] = []
    for index, step in enumerate(steps):
        name = str(step.get("name", f"step {index + 1}"))
        try:
            commands = _verify_commands(str(step.get("run", "")))
        except ValueError as error:
            problems.append(f"{name}: verify command arguments cannot be read: {error}")
            continue
        if commands:
            pairs.append((name, commands))
    if len(pairs) != 2:
        problems.append(f"expected first and second verify steps, found {len(pairs)}")
    for filename, (name, commands) in zip(("verify-first.log", "verify-second.log"), pairs, strict=False):
        problems += [f"{name}: {problem}" for problem in _verify_pair_problems(commands, filename)]
    return problems


# The step of deployable.yml's Windows job that its Linux and macOS jobs have no counterpart for: Codex CLI's machine
# settings exist only on Windows (docs/codex-support.md).
CODEX_SETTINGS_STEP = "Make the Codex sandbox settings and record the Python aliases"
WINDOWS_ONLY_DEPLOYABLE_STEPS = (CODEX_SETTINGS_STEP,)


# deployable.yml's jobs that deploy onto a fresh POSIX runner, by job: the runner.
DEPLOYABLE_POSIX_JOBS = {"deployable-linux": "ubuntu-latest", "deployable-macos": "macos-latest"}


def deployable_posix_problems(workflow: str, job: str = "deployable-linux") -> list[str]:
    """Report how deployable.yml's `job`, one of DEPLOYABLE_POSIX_JOBS, departs from its Windows job run on a fresh
    runner of its own in Bash: the same matrix, runtime versions, and time limit, and the same steps in the same order,
    but the Windows-only ones."""
    runner = DEPLOYABLE_POSIX_JOBS[job]
    tree = read_workflow(workflow)
    windows = _mapping(tree, "jobs", "deployable")
    posix = _mapping(tree, "jobs", job)
    if not posix:
        return [f"there is no {job} job"]
    problems: list[str] = []
    if windows.get("runs-on") != "windows-latest":
        problems.append(f"the deployable job runs on {windows.get('runs-on')}, not windows-latest")
    if posix.get("runs-on") != runner:
        problems.append(f"the {job} job runs on {posix.get('runs-on')}, not {runner}")
    if _mapping(posix, "defaults", "run").get("shell") != "bash":
        problems.append(f"the {job} job's steps do not run in bash")
    problems.extend(
        f"the {job} job's {key} is not the deployable job's"
        for key in ("strategy", "env", "timeout-minutes")
        if posix.get(key) != windows.get(key)
    )
    expected = [
        str(step.get("name")) for step in _steps(windows) if step.get("name") not in WINDOWS_ONLY_DEPLOYABLE_STEPS
    ]
    found = [str(step.get("name")) for step in _steps(posix)]
    if found != expected:
        problems.append(f"the {job} job's steps are {found}, expected {expected}")
    limits = {str(step.get("name")): step.get("timeout-minutes") for step in _steps(windows)}
    problems.extend(
        f"the {job} job's step {name!r} has timeout-minutes {limit!r}, not the deployable job's {limits[name]!r}"
        for step in _steps(posix)
        if (name := str(step.get("name"))) in limits and (limit := step.get("timeout-minutes")) != limits[name]
    )
    return problems


# The step of deployable.yml's macOS job that installs PowerShell where the image lacks pwsh. Homebrew has no PowerShell
# cask, so the step installs Microsoft's package of the pinned release: these lines, in this order, choose the package
# for the runner's architecture with its pinned digest, download it, refuse it unless its SHA-256 is that digest, and
# only then install it.
POWERSHELL_PACKAGE_STEP = "Install the prerequisites"
POWERSHELL_PACKAGE_LINES = (
    'arm64) architecture=arm64 digest="$POWERSHELL_MACOS_ARM64_SHA256" ;;',
    'x86_64) architecture=x64 digest="$POWERSHELL_MACOS_X64_SHA256" ;;',
    'release="https://github.com/PowerShell/PowerShell/releases/download/v$POWERSHELL_VERSION"',
    'package="$RUNNER_TEMP/powershell.pkg"',
    'curl --fail --silent --show-error --location --retry 3 --output "$package" '
    '"$release/powershell-$POWERSHELL_VERSION-osx-$architecture.pkg"',
    'echo "$digest  $package" | shasum --algorithm 256 --check --strict',
    'sudo installer -pkg "$package" -target /',
)
# The pins the step's env holds, by name: the pattern each value must match.
POWERSHELL_PACKAGE_PINS = {
    "POWERSHELL_VERSION": re.compile(r"\d+\.\d+\.\d+"),
    "POWERSHELL_MACOS_ARM64_SHA256": re.compile(r"[0-9a-f]{64}"),
    "POWERSHELL_MACOS_X64_SHA256": re.compile(r"[0-9a-f]{64}"),
}


def powershell_package_problems(workflow: str, job: str = "deployable-macos") -> list[str]:
    """Report how deployable.yml's `job` departs from installing PowerShell, where the image lacks pwsh, from
    Microsoft's package of the release its prerequisite step pins, checked against the pinned digest for the runner's
    architecture before `installer` runs: the pins in the step's env, and POWERSHELL_PACKAGE_LINES in order."""
    steps = [step for step in _steps(_mapping(read_workflow(workflow), "jobs", job)) if step.get("name")]
    found = [step for step in steps if step.get("name") == POWERSHELL_PACKAGE_STEP]
    if len(found) != 1:
        return [f"the {job} job has {len(found)} steps named {POWERSHELL_PACKAGE_STEP!r}, not one"]
    step = found[0]
    env = _mapping(step, "env")
    problems = [
        f"the step {POWERSHELL_PACKAGE_STEP!r} pins {name} as {env.get(name)!r}, not a value matching {pattern.pattern}"
        for name, pattern in POWERSHELL_PACKAGE_PINS.items()
        if not (isinstance(env.get(name), str) and pattern.fullmatch(str(env.get(name))))
    ]
    lines = _script_lines(step)
    positions = [lines.index(line) if line in lines else -1 for line in POWERSHELL_PACKAGE_LINES]
    problems.extend(
        f"the step {POWERSHELL_PACKAGE_STEP!r} does not run {line!r}"
        for line, position in zip(POWERSHELL_PACKAGE_LINES, positions, strict=True)
        if position < 0
    )
    if all(position >= 0 for position in positions) and positions != sorted(positions):
        problems.append(
            f"the step {POWERSHELL_PACKAGE_STEP!r} does not run {list(POWERSHELL_PACKAGE_LINES)} in that order, so "
            "the package could be installed before its digest is checked"
        )
    return problems


# The environment of a step that installs with Homebrew, as validate.yml's macOS legs set it: no self-update and no
# cleanup on each run.
HOMEBREW_STEP_ENV = {"HOMEBREW_NO_AUTO_UPDATE": "1", "HOMEBREW_NO_INSTALL_CLEANUP": "1"}
# The lines deployable.yml's macOS job runs in its prerequisites step to install the Bash the deployer is to find: the
# ones validate.yml's macOS legs run, putting Homebrew's Bash folder alone ahead of /bin/bash on PATH.
DEPLOYABLE_MACOS_BASH_INSTALL = MACOS_BASH_INSTALL
# Each deployable.yml job, by job: the lines its prerequisites step runs to install the Bash the deployer is to find.
# The Windows and Linux images' own Bash is found.
DEPLOYABLE_BASH_INSTALLS: dict[str, tuple[str, ...]] = {
    "deployable": (),
    "deployable-linux": (),
    "deployable-macos": DEPLOYABLE_MACOS_BASH_INSTALL,
}
# The step of each deployable job that checks the Bash the deployer finds, and the step it follows, which installs
# nothing. By job, the shell the step runs in, its job's default, and its whole script for a floor: the command that
# finds Bash as the deployer does and fails one older than the floor, alone, and on Windows the line that fails the
# step on that command's exit status, since PowerShell goes on past a native command's failure. Holding the step to
# exactly that script, in that shell, with no key but these, refuses every way to let the check fail without failing
# the run, such as errexit turned off, a shell started without -e, an `if:`, or `continue-on-error`, without listing
# them.
DEPLOYABLE_BASH_STEP = "Check the Bash the deployer finds"
DEPLOYABLE_TOOLS_STEP = "Verify the tools in a fresh shell"
DEPLOYABLE_BASH_STEP_KEYS = frozenset({"name", "run", "shell", "timeout-minutes"})
DEPLOYABLE_BASH_STEP_SHELLS = {"deployable": "pwsh", "deployable-linux": "bash", "deployable-macos": "bash"}
DEPLOYABLE_PWSH_EXIT = "if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }"


def deployable_bash_script(job: str, floor: str) -> list[str]:
    """The whole script, line by line, of `job`'s DEPLOYABLE_BASH_STEP at `floor`."""
    if DEPLOYABLE_BASH_STEP_SHELLS[job] == "pwsh":
        return [f"python tools/deployable_report.py bash --at-least {floor}", DEPLOYABLE_PWSH_EXIT]
    return [f"python3 tools/deployable_report.py bash --at-least {floor}"]


def deployable_bash_problems(workflow: str, floor: tuple[int, ...]) -> list[str]:
    """Report each deployable.yml job that could deploy on a Bash older than `floor`, validation's Bash floor, and
    pass: a prerequisites step that does not run the lines DEPLOYABLE_BASH_INSTALLS gives its job, with Homebrew's
    HOMEBREW_STEP_ENV where it installs with Homebrew, or a DEPLOYABLE_BASH_STEP off its exact form. A later step that
    changes PATH before the deployer runs is outside what it reads."""
    tree = read_workflow(workflow)
    expected = ".".join(str(part) for part in floor)
    problems: list[str] = []
    for job, install in DEPLOYABLE_BASH_INSTALLS.items():
        settings = _mapping(tree, "jobs", job)
        steps = _steps(settings)
        if not steps:
            problems.append(f"there is no {job} job")
            continue
        prerequisites = [step for step in steps if step.get("name") == POWERSHELL_PACKAGE_STEP]
        if install and not any(set(install) <= set(_script_lines(step)) for step in prerequisites):
            problems.append(
                f"the {job} job's step {POWERSHELL_PACKAGE_STEP!r} does not run {list(install)}, so it deploys on "
                "the image's own Bash"
            )
        problems.extend(
            f"the {job} job's step {POWERSHELL_PACKAGE_STEP!r} does not set {name}: '{value}', so Homebrew "
            "updates itself on each run"
            for name, value in HOMEBREW_STEP_ENV.items()
            if install and not any(_mapping(step, "env").get(name) == value for step in prerequisites)
        )
        problems.extend(_bash_step_problems(job, settings, steps, expected))
    return problems


def _bash_step_problems(job: str, settings: dict[str, Node], steps: list[dict[str, Node]], floor: str) -> list[str]:
    """How `job`'s DEPLOYABLE_BASH_STEP departs from its one exact form: once, right after DEPLOYABLE_TOOLS_STEP, in a
    job that neither changes its default shell nor sets continue-on-error, with no key but DEPLOYABLE_BASH_STEP_KEYS,
    no shell but its job's, and a script of exactly `deployable_bash_script`'s lines."""
    shell = DEPLOYABLE_BASH_STEP_SHELLS[job]
    step_name = f"the {job} job's step {DEPLOYABLE_BASH_STEP!r}"
    problems: list[str] = []
    if "continue-on-error" in settings:
        problems.append(f"the {job} job sets continue-on-error, so a failed Bash check would not fail the run")
    default = _mapping(settings, "defaults", "run").get("shell")
    if default != shell:
        problems.append(f"the {job} job's default shell is {default!r}, not {shell!r}")
    names = [str(step.get("name")) for step in steps]
    if names.count(DEPLOYABLE_BASH_STEP) != 1:
        return [
            *problems,
            f"the {job} job has {names.count(DEPLOYABLE_BASH_STEP)} steps named {DEPLOYABLE_BASH_STEP!r}",
        ]
    index = names.index(DEPLOYABLE_BASH_STEP)
    if names[index - 1 : index] != [DEPLOYABLE_TOOLS_STEP]:
        problems.append(f"{step_name} does not follow {DEPLOYABLE_TOOLS_STEP!r}, after the installs")
    step = steps[index]
    extra = sorted(set(step) - DEPLOYABLE_BASH_STEP_KEYS)
    if extra:
        problems.append(f"{step_name} sets {extra}, so its check may not run or may not fail the run")
    if "shell" in step and step["shell"] != shell:
        problems.append(f"{step_name} runs in {step['shell']!r}, not its job's {shell!r}")
    lines = [line.strip() for line in text_lines(str(step.get("run", ""))) if line.strip()]
    script = deployable_bash_script(job, floor)
    if lines != script:
        problems.append(f"{step_name} runs {lines}, not exactly {script}")
    return problems


# A script line that changes the PATH of its own step or of the steps after it: a write to the files a step hands the
# next steps their PATH and environment through, Bash's PATH variable by name, PowerShell's env:PATH however its case
# is written, or the variable named as text to a call that sets it, as [Environment]::SetEnvironmentVariable('Path',
# ...) is. A PowerShell parameter such as Join-Path's -Path is none of these.
PATH_CHANGES = re.compile(r"GITHUB_PATH|GITHUB_ENV|(?<![\w-])PATH(?![\w-])|(?i:env:path)(?![\w-])|(?i:['\"]path['\"])")


def _path_change_problems(job: str, steps: list[dict[str, Node]], verify_step: str, last_step: str | None) -> list[str]:
    """How `job` could run a program other than the one its `verify_step` found: a change to PATH from that step to
    `last_step`, or to the job's end when it is None, as a script line PATH_CHANGES matches after the verify step, a
    write to GITHUB_PATH or GITHUB_ENV in it, a step's own `env` naming PATH in any case, or an action, which may write
    GITHUB_PATH, run after the verify step and before a script the window holds. The job's and the workflow's own
    `env` reach the verify step as they reach the rest."""
    names = [str(step.get("name")) for step in steps]
    for name in (verify_step, last_step):
        if name is not None and names.count(name) != 1:
            return [f"the {job} job has {names.count(name)} steps named {name!r}"]
    verify = names.index(verify_step)
    end = len(steps) if last_step is None else names.index(last_step) + 1
    if end <= verify:
        return [f"the {job} job's step {last_step!r} runs before {verify_step!r}"]
    problems: list[str] = []
    for index, step in enumerate(steps[verify:end], start=verify):
        label = f"the {job} job's step {names[index]!r}"
        # The verify step itself names PATH in its messages, and a change within it ends with it, so there only a write
        # handing later steps a PATH counts.
        changes = [
            line
            for line in _script_lines(step)
            if any(index > verify or match.group(0).startswith("GITHUB_") for match in PATH_CHANGES.finditer(line))
        ]
        problems.extend(f"{label} changes PATH after the tools are verified: {line!r}" for line in changes)
        problems.extend(
            f"{label} sets {name} after the tools are verified"
            for name in _mapping(step, "env")
            if index > verify and name.casefold() == "path"
        )
        if "uses" in step and any("run" in later for later in steps[index + 1 : end]):
            problems.append(f"{label} runs an action, which may change PATH, before a later step's script")
    return problems


# The folders each POSIX deployable job puts ahead on PATH before its verify step, as the lines that write them: npm's
# global folder, where the runtimes install, and on macOS Homebrew's Bash folder alone. The whole of Homebrew's bin
# would put Homebrew's python3 and node ahead of the ones the job set up, and the verify step finds a python3 either
# way. The Windows job hands on each folder its installers added, which it does not name ahead of time.
NPM_PATH_ENTRY = 'echo "$(npm prefix --global)/bin" >> "$GITHUB_PATH"'
DEPLOYABLE_PATH_ENTRIES: dict[str, tuple[str, ...]] = {
    "deployable-linux": (NPM_PATH_ENTRY,),
    "deployable-macos": (DEPLOYABLE_MACOS_BASH_INSTALL[1], NPM_PATH_ENTRY),
}


def deployable_path_problems(workflow: str) -> list[str]:
    """Report each deployable.yml job that could run a program other than the one its DEPLOYABLE_TOOLS_STEP found and
    pinned, and DEPLOYABLE_BASH_STEP checked, through a change to PATH from that step to the job's end, as
    `_path_change_problems` reads one, or, in a POSIX job, a folder put ahead on PATH before it that
    DEPLOYABLE_PATH_ENTRIES does not give.

    Limit: a program started to change the environment for what it runs, such as `env -i` or a script that a step
    sources, is not read, and neither are a step's `shell` (a login shell such as `bash -l {0}` reorders PATH), a step
    `env` naming BASH_ENV or ENV, the deprecated `::add-path::` command, PowerShell's `Env:\\Path` and cmd's `set Path=`
    spellings, and a PATH the verify step sets for its own checks; no job writes any of them. Before a POSIX job's
    verify step, a PATH written through GITHUB_ENV, or an action other than the setup actions the job runs, is not
    read; no job writes either. `validation_path_problems` shares this limit."""
    tree = read_workflow(workflow)
    problems: list[str] = []
    for job in DEPLOYABLE_BASH_STEP_SHELLS:
        steps = _steps(_mapping(tree, "jobs", job))
        problems.extend(_path_change_problems(job, steps, DEPLOYABLE_TOOLS_STEP, None))
        names = [str(step.get("name")) for step in steps]
        if job not in DEPLOYABLE_PATH_ENTRIES or DEPLOYABLE_TOOLS_STEP not in names:
            continue
        problems.extend(
            f"the {job} job puts another folder ahead on PATH, {line!r}, so it may deploy with a program other than "
            "the one its job set up"
            for step in steps[: names.index(DEPLOYABLE_TOOLS_STEP)]
            for line in _script_lines(step)
            if "GITHUB_PATH" in line and line not in DEPLOYABLE_PATH_ENTRIES[job]
        )
    return problems


# validate.yml's jobs that run the whole validation, the step each verifies its pinned tools in, and the step that runs
# validation on them. A step after that one, such as the scheduled run with the latest ShellCheck, sets its own tools.
VALIDATION_TOOLS_STEP = "Verify validation tools"
VALIDATION_RUN_STEP = "Run repository validation"
VALIDATION_JOBS = ("suite", *POSIX_VALIDATION_JOBS)


def validation_path_problems(workflow: str) -> list[str]:
    """Report each of validate.yml's VALIDATION_JOBS that could run validation on a program other than the one its
    VALIDATION_TOOLS_STEP verified, through a change to PATH from that step to its VALIDATION_RUN_STEP, as
    `_path_change_problems` reads one. The limit `deployable_path_problems` states holds here too; no leg writes any
    of what it names."""
    tree = read_workflow(workflow)
    problems: list[str] = []
    for job in VALIDATION_JOBS:
        steps = _steps(_mapping(tree, "jobs", job))
        problems.extend(_path_change_problems(job, steps, VALIDATION_TOOLS_STEP, VALIDATION_RUN_STEP))
    return problems


# The file docs/codex-support.md tells a user to write the settings to, ~/.codex/config.toml, as the parts the Codex
# step's $config is joined from: the runner's profile folder, then each folder and the file under it.
CODEX_CONFIG_PARTS = ("$env:USERPROFILE", ".codex", "config.toml")
ASSIGNMENT = re.compile(r"^\$(?P<name>\w+)\s*=\s*(?P<value>.*?)\s*$", re.MULTILINE)
JOIN_PATH = re.compile(r"Join-Path (?P<parent>\$[\w:]+) '(?P<child>[^']+)'")


def _joined_path(script: str, name: str) -> tuple[str, ...] | None:
    """The parts of the path the script's variable `name` holds, followed back through each
    `$name = Join-Path $parent '<child>'` to an environment variable, or None when a variable on the way is assigned
    otherwise, more than once, or in a cycle."""
    values: dict[str, list[str]] = {}
    for match in ASSIGNMENT.finditer(script):
        values.setdefault(match["name"], []).append(match["value"])
    parts: list[str] = []
    seen: set[str] = set()
    while name not in seen:
        seen.add(name)
        assigned = values.get(name, [])
        joined = JOIN_PATH.fullmatch(assigned[0]) if len(assigned) == 1 else None
        if joined is None:
            return None
        parts[:0] = joined["child"].split("/")
        if joined["parent"].startswith("$env:"):
            return (joined["parent"], *parts)
        name = joined["parent"][1:]
    return None


def _toml_problem(text: str | None, where: str) -> tuple[dict[str, object] | None, str | None]:
    """The TOML text as a table, or the problem that keeps it from being read."""
    if text is None:
        return None, f"{where} has no Codex settings block"
    try:
        return tomllib.loads(text), None
    except tomllib.TOMLDecodeError as error:
        return None, f"{where}'s Codex settings are not TOML: {error}"


def _guide_toml(guide: str) -> str | None:
    """The body of the TOML fence docs/codex-support.md gives one blank line after the paragraph that starts "For MXC
    with the elevated fallback", read as markdown_sections.find_fences reads fences, or None when it gives none."""
    lines = LINE_BREAK.split(guide)
    for start, line in enumerate(lines):
        if not line.startswith("For MXC with the elevated fallback"):
            continue
        for fence in find_fences(lines):
            if (
                fence.opener == start + 2
                and not lines[start + 1]
                and fence.language == "toml"
                and fence.closer is not None
            ):
                return "\n".join(lines[index] for index in fence.body())
    return None


def codex_settings_problems(workflow: str, guide: str) -> list[str]:
    """Hold the Codex settings deployable.yml's Windows job writes, the `$settings` here-string its Codex step passes
    to Set-Content, to the TOML block docs/codex-support.md gives after "For MXC with the elevated fallback", and its
    `$config` to ~/.codex/config.toml under the runner's profile, so the runner is configured as that page tells a user
    to configure a machine."""
    steps = [
        step
        for step in _steps(_mapping(read_workflow(workflow), "jobs", "deployable"))
        if step.get("name") == CODEX_SETTINGS_STEP
    ]
    if len(steps) != 1:
        return [f"the deployable job has {len(steps)} steps named {CODEX_SETTINGS_STEP!r}, expected one"]
    script = str(steps[0].get("run", ""))
    written = re.search(r"^\$settings = @'\n(?P<toml>.*?)\n'@$", script, re.MULTILINE | re.DOTALL)
    problems: list[str] = []
    if not re.search(r"^Set-Content -LiteralPath \$config -Value \$settings ", script, re.MULTILINE):
        problems.append(f"{CODEX_SETTINGS_STEP!r} does not write $settings to $config")
    if _joined_path(script, "config") != CODEX_CONFIG_PARTS:
        problems.append(f"{CODEX_SETTINGS_STEP!r} does not set $config to .codex/config.toml under $env:USERPROFILE")
    workflow_table, problem = _toml_problem(written.group("toml") if written else None, CODEX_SETTINGS_STEP)
    problems += [problem] if problem else []
    guide_table, problem = _toml_problem(_guide_toml(guide), "docs/codex-support.md")
    problems += [problem] if problem else []
    if workflow_table is not None and guide_table is not None and workflow_table != guide_table:
        problems.append(
            f"{CODEX_SETTINGS_STEP!r} writes {workflow_table}, but docs/codex-support.md gives {guide_table}"
        )
    return problems


# Each deployable job's Configure step pipes its answers into configure, one line per prompt, in the job's shell: the
# repositories directory, then an empty line for each later prompt, which keeps that variable's default.
CONFIGURE_STEP = "Configure"
CONFIGURE_PIPES = {
    "deployable": re.compile(r"(?P<answers>.+?)\s*\|\s*python deploy\.py configure(?:\s|$)"),
    "deployable-linux": re.compile(r"printf '%s\\n' (?P<answers>.+?)\s*\|\s*python3 deploy\.py configure(?:\s|$)"),
    "deployable-macos": re.compile(r"printf '%s\\n' (?P<answers>.+?)\s*\|\s*python3 deploy\.py configure(?:\s|$)"),
}
# The first answer as each job's shell must write it: a single-quoted one is the text $repositories in either shell, and
# Bash splits an unquoted one into words.
REPOSITORIES_ANSWER = {
    "deployable": "$repositories",
    "deployable-linux": '"$repositories"',
    "deployable-macos": '"$repositories"',
}
EMPTY_ANSWERS = frozenset({"''", '""'})


def _configure_answers(job: str, line: str) -> list[str] | None:
    """The answers a line pipes into configure, each as written, quotes included, or None when it pipes none in its
    job's form, or, in a Bash job, when the Bash grammar refuses them or they run a command of their own."""
    match = CONFIGURE_PIPES[job].match(line)
    if match is None:
        return None
    if job == "deployable":
        return [item.strip() for item in match["answers"].split(",")]
    try:
        # Read as printf's words, so none is taken for an assignment. The grammar's refusal is a ValueError, as is the
        # unpacking's of answers that run a command of their own.
        (command,) = simple_commands(f"printf {match['answers']}")
    except ValueError:
        return None
    return [word.raw for word in command.words[1:]]


def configure_answer_problems(workflow: str, prompts: Collection[str], defaulted: Collection[str]) -> list[str]:
    """Hold each deployable job's Configure step to configure's prompts, in order: one answer per prompt, the
    repositories directory for the first, and an empty line, which keeps the default, only for a variable that has one.

    configure takes its answers from standard input and stops at the first it is not given, so a prompt added without
    an answer here would fail the workflow on the runner rather than validation.
    """
    tree = read_workflow(workflow)
    problems: list[str] = []
    for job in CONFIGURE_PIPES:
        steps = [step for step in _steps(_mapping(tree, "jobs", job)) if step.get("name") == CONFIGURE_STEP]
        pipes = [line for step in steps for line in _script_lines(step) if " configure" in line]
        found = [_configure_answers(job, line) for line in pipes]
        if len(steps) != 1 or len(found) != 1 or found[0] is None:
            problems.append(f"{job}: expected one {CONFIGURE_STEP!r} step whose one line pipes answers into configure")
            continue
        answers = found[0]
        keys = list(prompts)
        if len(answers) != len(keys):
            problems.append(
                f"{job}: the {CONFIGURE_STEP!r} step pipes {len(answers)} answers, but configure asks for "
                f"{len(keys)}: {', '.join(keys)}"
            )
        if answers[:1] != [REPOSITORIES_ANSWER[job]]:
            problems.append(f"{job}: the first answer, to {keys[0]}, must be {REPOSITORIES_ANSWER[job]}")
        problems.extend(
            f"{job}: the {CONFIGURE_STEP!r} step answers {key} with an empty line, but {key} has no default"
            for key, answer in zip(keys[1:], answers[1:], strict=False)
            if answer in EMPTY_ANSWERS and key not in defaulted
        )
    return problems


def copilot_auto_update_problems(workflow: str) -> list[str]:
    """Report each deployable.yml job whose env does not set COPILOT_AUTO_UPDATE to false, and each of the Windows job
    and DEPLOYABLE_POSIX_JOBS the workflow does not hold, so a job removed or renamed fails rather than drops out.

    Copilot CLI otherwise runs the newest package it has downloaded rather than the one the job installed, so a later
    step could run a version other than the one the job checked and the README's fresh-runner column records.
    """
    jobs = _mapping(read_workflow(workflow), "jobs")
    missing = [f"there is no {job} job" for job in ("deployable", *DEPLOYABLE_POSIX_JOBS) if job not in jobs]
    return missing + [
        f"the {job} job's env does not set COPILOT_AUTO_UPDATE: 'false'"
        for job in jobs
        if _mapping(jobs, job, "env").get("COPILOT_AUTO_UPDATE") != "false"
    ]


# The npm package each runtime is installed from on a workflow's runner.
RUNTIME_PACKAGES: RuntimeTable[str] = {
    "claude-code": "@anthropic-ai/claude-code",
    "codex": "@openai/codex",
    "copilot-cli": "@github/copilot",
}


def _deployable_runtime_lines(job: str) -> tuple[str, str]:
    """The line of deployable.yml's `job` that installs every runtime at its version, and the line that opens the loop
    checking each installed one, in the job's shell."""
    windows = job == "deployable"
    names = [RUNTIME_NAMES[runtime] for runtime in RUNTIME_PACKAGES]
    versions = [f"{'$env:' if windows else '$'}{name.upper()}_VERSION" for name in names]
    packages = " ".join(
        f'"{package}@{version}"' for package, version in zip(RUNTIME_PACKAGES.values(), versions, strict=True)
    )
    if windows:
        pairs = ", ".join(f"@('{name}', {version})" for name, version in zip(names, versions, strict=True))
        return f"npm install --global {packages}", f"foreach ($pin in @({pairs})) {{"
    pins = " ".join(f'"{name} {version}"' for name, version in zip(names, versions, strict=True))
    return f"npm install --global {packages}", f"for pin in {pins}; do"


def deployable_runtime_problems(workflow: str, readme: str) -> list[str]:
    """Report each catalogued runtime that deployable.yml does not install and check, in each of its jobs, at the
    version the README's supported-runtimes table gives the fresh runner: the table's row, the dispatch input's
    default, each job's version, which a scheduled run takes from its fallback, and each job's install and check."""
    tree = read_workflow(workflow)
    inputs = _mapping(tree, "on", "workflow_dispatch", "inputs")
    # A job the workflow lacks is one problem, named below, not one for each runtime too.
    jobs = {job: _mapping(tree, "jobs", job) for job in ("deployable", *DEPLOYABLE_POSIX_JOBS)}
    problems: list[str] = []
    for runtime in RUNTIMES:
        title, name = RUNTIME_TITLES[runtime], RUNTIME_NAMES[runtime]
        # The third column: the maintainer's machines come first and may be ahead of the runner.
        row = re.search(rf"(?m)^\| (?:GitHub )?{re.escape(title)} \| \S+ \| (\d+(?:\.\d+)+) \|", readme)
        if row is None:
            problems.append(f"the README's supported-runtimes table gives no fresh-runner version of {title}")
            continue
        tested = row.group(1)
        default = _mapping(inputs, f"{name}-version").get("default")
        if default != tested:
            problems.append(
                f"the {name}-version input's default is {default!r}, not the README's fresh-runner version {tested}"
            )
        variable = f"{name.upper()}_VERSION"
        value = f"${{{{ matrix.runtimes == 'latest' && 'latest' || inputs.{name}-version || '{tested}' }}}}"
        problems.extend(
            f"the {job} job's {variable} must be {value!r}"
            for job, settings in jobs.items()
            if settings and _mapping(settings, "env").get(variable) != value
        )
    for job, settings in jobs.items():
        if not settings:
            problems.append(f"there is no {job} job")
            continue
        install, pins = _deployable_runtime_lines(job)
        lines = [line for step in _steps(settings) for line in _script_lines(step)]
        if lines.count(install) != 1 or lines.count(pins) != 1 or lines.index(install) > lines.index(pins):
            problems.append(f"the {job} job must run {install!r} once and then {pins!r} once")
    return problems


# What runtime-command-lines.yml's two jobs run, by job: the runner, and the check, whose facts go to the step summary
# and whose failure fails the job, after the latest release of every runtime is installed.
COMMAND_LINE_JOBS = {
    "command-lines": ("windows-latest", "python tools/runtime_command_lines.py --summary $env:GITHUB_STEP_SUMMARY"),
    "command-lines-linux": ("ubuntu-latest", 'python3 tools/runtime_command_lines.py --summary "$GITHUB_STEP_SUMMARY"'),
}
LATEST_RUNTIMES = "npm install --global " + " ".join(f"'{package}@latest'" for package in RUNTIME_PACKAGES.values())


def command_line_job_problems(workflow: str) -> list[str]:
    """Report how runtime-command-lines.yml departs from its check: each job on its runner, with Copilot CLI's
    auto-update off, installing the latest release of every runtime and then running the check once."""
    jobs = _mapping(read_workflow(workflow), "jobs")
    problems = (
        [] if set(jobs) == set(COMMAND_LINE_JOBS) else [f"the jobs are {sorted(jobs)}, not {sorted(COMMAND_LINE_JOBS)}"]
    )
    for name, (runner, check) in COMMAND_LINE_JOBS.items():
        job = _mapping(jobs, name)
        if not job:
            continue
        if job.get("runs-on") != runner:
            problems.append(f"the {name} job runs on {job.get('runs-on')}, not {runner}")
        if _mapping(job, "env").get("COPILOT_AUTO_UPDATE") != "false":
            problems.append(f"the {name} job's env does not set COPILOT_AUTO_UPDATE: 'false'")
        scripts = [_script_lines(step) for step in _steps(job) if "run" in step]
        installs = [index for index, lines in enumerate(scripts) if LATEST_RUNTIMES in lines]
        checks = [index for index, lines in enumerate(scripts) if check in lines]
        if len(installs) != 1 or len(checks) != 1 or installs[0] > checks[0]:
            problems.append(f"the {name} job must run {LATEST_RUNTIMES!r} once and then {check!r} once")
    return problems


# What runtime-changelogs.yml's one job runs: the watch, on Ubuntu, whose findings go to the step summary and whose
# own failure alone fails the job. It installs no runtime, since it reads changelogs and pages, not programs.
CHANGELOG_JOB = ("changelogs", "ubuntu-latest", CHANGELOG_WATCH)


def changelog_job_problems(workflow: str) -> list[str]:
    """Report how runtime-changelogs.yml departs from its watch: one job on its runner, running the watch once as the
    last line of its step, so its exit status is the step's, installing no runtime, and never told to go on after an
    error."""
    name, runner, watch = CHANGELOG_JOB
    jobs = _mapping(read_workflow(workflow), "jobs")
    if set(jobs) != {name}:
        return [f"the jobs are {sorted(jobs)}, not [{name!r}]"]
    job = _mapping(jobs, name)
    problems = [] if job.get("runs-on") == runner else [f"the {name} job runs on {job.get('runs-on')}, not {runner}"]
    steps = _steps(job)
    scripts = [_script_lines(step) for step in steps if "run" in step]
    if [lines[-1] for lines in scripts if watch in lines] != [watch] or sum(
        lines.count(watch) for lines in scripts
    ) != 1:
        problems.append(f"the {name} job must run {watch!r} once, as the last line of its step")
    if any("npm install" in line for lines in scripts for line in lines):
        problems.append(f"the {name} job installs a runtime, which the watch never starts")
    if "continue-on-error" in job or any("continue-on-error" in step for step in steps):
        problems.append(f"the {name} job goes on after an error, so a watch that cannot run would not fail it")
    return problems


# What python-diagnostics.yml's one job runs: the diagnostic run on Ubuntu, on the floor and the
# latest stable release, as the last and only line of a step whose own env holds the settings every Python process it
# starts inherits. The settings are the step's alone, so the install before it runs without them.
DIAGNOSTICS_JOB = (
    "diagnostics",
    "ubuntu-latest",
    'python -B tools/python_diagnostics.py --summary "$GITHUB_STEP_SUMMARY"',
)
DIAGNOSTIC_SETTINGS = {"PYTHONDEVMODE": "1", "PYTHONWARNINGS": "error"}
DIAGNOSTIC_PYTHONS = ["3.14", "3.x"]
# What the job's one actions/setup-python step is given: the leg's own interpreter, so a leg never runs another.
DIAGNOSTIC_SETUP = {"python-version": "${{ matrix.python-version }}"}


def diagnostics_job_problems(workflow: str) -> list[str]:
    """Report how python-diagnostics.yml departs from its run: one job on its runner and interpreters, each leg
    setting up its own interpreter before it runs the diagnostic run once, alone in a step whose env sets exactly its
    settings and that no other env shares, and never told to go on after an error."""
    name, runner, command = DIAGNOSTICS_JOB
    tree = read_workflow(workflow)
    jobs = _mapping(tree, "jobs")
    if set(jobs) != {name}:
        return [f"the jobs are {sorted(jobs)}, not [{name!r}]"]
    job = _mapping(jobs, name)
    problems = [] if job.get("runs-on") == runner else [f"the {name} job runs on {job.get('runs-on')}, not {runner}"]
    pythons = _mapping(job, "strategy", "matrix").get("python-version")
    if pythons != DIAGNOSTIC_PYTHONS:
        problems.append(f"the {name} job runs Python {pythons}, not {DIAGNOSTIC_PYTHONS}")
    steps = _steps(job)
    setups = [
        index for index, step in enumerate(steps) if str(step.get("uses", "")).startswith("actions/setup-python@")
    ]
    runs = [step for step in steps if command in _script_lines(step)]
    if [_mapping(steps[index], "with") for index in setups] != [DIAGNOSTIC_SETUP]:
        problems.append(f"the {name} job must set up Python once, as {DIAGNOSTIC_SETUP}, so each leg runs its own")
    elif runs and setups[0] > steps.index(runs[0]):
        problems.append(f"the {name} job sets up Python after it runs {command!r}")
    if len(runs) != 1 or _script_lines(runs[0]) != [command]:
        problems.append(f"the {name} job must run {command!r} once, alone in its step")
    elif _mapping(runs[0], "env") != DIAGNOSTIC_SETTINGS:
        problems.append(f"the step that runs {command!r} must set exactly {DIAGNOSTIC_SETTINGS} in its env")
    others = [
        _mapping(tree, "env"),
        _mapping(job, "env"),
        *(_mapping(step, "env") for step in steps if step not in runs),
    ]
    if any(setting in other for other in others for setting in DIAGNOSTIC_SETTINGS):
        problems.append(f"an env other than the run's own step sets {sorted(DIAGNOSTIC_SETTINGS)}")
    if "continue-on-error" in job or any("continue-on-error" in step for step in steps):
        problems.append(f"the {name} job goes on after an error, so a diagnostic would not fail it")
    return problems


# What a `python-version` may be beside the floor's minor version: in a step, the matrix's own; in a matrix, the latest
# stable release, or the choice that adds it to the floor on the schedule alone.
MATRIX_PYTHON = "${{ matrix.python-version }}"
LATEST_PYTHON = "3.x"
SCHEDULED_PYTHON = (
    "${{{{ github.event_name == 'schedule' && fromJSON('[\"{floor}\", \"3.x\"]') || fromJSON('[\"{floor}\"]') }}}}"
)


def workflow_python_problems(workflow: str, floor: tuple[int, ...]) -> list[str]:
    """Report a workflow that holds no job, each job that sets up Python without naming a version or from a matrix that
    names none, each matrix that names a Python but never the floor's minor version, and each `python-version` that is
    anything but that version, the matrix's, or, in a matrix, the latest stable release or the scheduled choice."""
    tree = read_workflow(workflow)
    jobs = _mapping(tree, "jobs")
    if not jobs:
        return ["the workflow holds no job, so no Python was read"]
    minor = ".".join(map(str, floor[:2]))
    scheduled = SCHEDULED_PYTHON.format(floor=minor)
    problems: list[str] = []
    for name, job in jobs.items():
        matrix = _mapping(job, "strategy", "matrix")
        for step in _steps(_mapping(job)):
            version = _mapping(step, "with").get("python-version")
            if _uses(step, "setup-python") and version is None:
                problems.append(f"the {name} job sets up Python without naming its version")
            elif version == MATRIX_PYTHON and "python-version" not in matrix:
                problems.append(f"the {name} job sets up the Python of a matrix that names none")
        named = {text for _, text, is_key in _strings(matrix.get("python-version")) if not is_key}
        if "python-version" in matrix and not named & {minor, scheduled}:
            problems.append(f"the {name} job's matrix never names the floor {minor}")
    for path, text, is_key in _strings(tree):
        if is_key or not re.search(r"\.python-version(?:\[\d+\])?$", path):
            continue
        beside = {LATEST_PYTHON, scheduled} if ".strategy.matrix." in path else {MATRIX_PYTHON}
        if text not in {minor, *beside}:
            problems.append(f"{path} is {text!r}, not the floor {minor}")
    return problems


POSIX_VERIFY = re.compile(r"python3\s+(?:deploy\.py|tools/deployable_report\.py)\s+verify(?:\s|$)")


def _posix_verify_pair_problems(lines: list[str], filename: str) -> list[str]:
    producer = f'python3 deploy.py verify 2>&1 | tee "$LOGS/{filename}" || deploy_verify=$?'
    problems: list[str] = []
    reports = [line for line in lines if line.startswith("python3 tools/deployable_report.py verify")]
    if lines.count("deploy_verify=0") != 1 or lines.count(producer) != 1 or len(reports) != 1:
        return [f"the step must set deploy_verify=0, then run {producer!r}, then one deployable_report.py verify"]
    if not lines.index("deploy_verify=0") < lines.index(producer) < lines.index(reports[0]):
        problems.append(f"deploy_verify=0, the verify that saves {filename}, and its report must come in that order")
    try:
        words = shlex.split(reports[0])
    except ValueError as error:
        return [f"the report's arguments cannot be read: {error}"]
    for option, value, written in (
        ("--deploy-verify-log", f"$LOGS/{filename}", f'--deploy-verify-log "$LOGS/{filename}"'),
        ("--deploy-verify-exit", "$deploy_verify", '--deploy-verify-exit "$deploy_verify"'),
    ):
        if words.count(option) != 1 or words[words.index(option) + 1 : words.index(option) + 2] != [value]:
            problems.append(f"deployable_report.py verify must pass {option} {value} once")
        elif written not in reports[0]:
            problems.append(f"deployable_report.py verify must quote {value} as {written!r}")
    return problems


def posix_verify_log_problems(workflow: str, job: str = "deployable-linux") -> list[str]:
    """Hold the verify reports of deployable.yml's POSIX `job` to the exact log their own step's verify writes, in
    order, with that verify's exit status, which a failing pipeline would otherwise end the step on before its
    report."""
    steps = _steps(_mapping(read_workflow(workflow), "jobs", job))
    pairs: list[tuple[str, list[str]]] = []
    for index, step in enumerate(steps):
        lines = [line.strip() for line in text_lines(str(step.get("run", "")))]
        lines = [line for line in lines if line and not line.startswith("#")]
        if any(POSIX_VERIFY.search(line) for line in lines):
            pairs.append((str(step.get("name", f"step {index + 1}")), lines))
    problems: list[str] = []
    if len(pairs) != 2:
        problems.append(f"expected first and second verify steps, found {len(pairs)}")
    for filename, (name, lines) in zip(("verify-first.log", "verify-second.log"), pairs, strict=False):
        problems += [f"{name}: {problem}" for problem in _posix_verify_pair_problems(lines, filename)]
    return problems


# The uninstall check in each deployable job, in its own shell: the step before the uninstall checks the first
# deployment's file layout, which refuses a profile with nothing deployed, the uninstall previews and then makes the
# removal with deploy.py's --uninstall, saving each log, and the step after it names what is left, files included,
# through tools/deployable_report.py, which tests/tools/test_deployable_report.py covers. A listing the step wrote for
# itself looked only at directories, so a shared file left behind passed, and an answer piped into the selection prompt
# relied on its wording. Every path the deployment owns is an entry of a directory the report lists after the
# uninstall, so nothing is saved before it.
FIRST_LAYOUT_STEP = "Check the Claude Code file layout after the first deployment"
UNINSTALL_STEP = "Uninstall"
CONFIRM_UNINSTALL_STEP = "Confirm the profile holds nothing from the suite"
UNINSTALL_CHECKS = {
    "deployable": (
        [
            "python tools/deployable_report.py layout --label 'first deploy' --results $env:RESULTS",
            "if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }",
        ],
        [
            "python deploy.py --uninstall --dry-run 2>&1 | Tee-Object -FilePath "
            "(Join-Path $env:LOGS 'uninstall-dry-run.log')",
            "if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }",
            "python deploy.py --uninstall 2>&1 | Tee-Object -FilePath (Join-Path $env:LOGS 'uninstall.log')",
            "if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }",
        ],
        [
            "python tools/deployable_report.py leftovers --results $env:RESULTS",
            "if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }",
        ],
    ),
    "deployable-linux": (
        ["python3 tools/deployable_report.py layout --label 'first deploy' --results \"$RESULTS\""],
        [
            'python3 deploy.py --uninstall --dry-run 2>&1 | tee "$LOGS/uninstall-dry-run.log"',
            'python3 deploy.py --uninstall 2>&1 | tee "$LOGS/uninstall.log"',
        ],
        ['python3 tools/deployable_report.py leftovers --results "$RESULTS"'],
    ),
    "deployable-macos": (
        ["python3 tools/deployable_report.py layout --label 'first deploy' --results \"$RESULTS\""],
        [
            'python3 deploy.py --uninstall --dry-run 2>&1 | tee "$LOGS/uninstall-dry-run.log"',
            'python3 deploy.py --uninstall 2>&1 | tee "$LOGS/uninstall.log"',
        ],
        ['python3 tools/deployable_report.py leftovers --results "$RESULTS"'],
    ),
}


# The keys each of the uninstall check's steps may set: its time limit beside its name and script, which
# step_limit_problems requires of every deployable step.
UNINSTALL_STEP_KEYS = frozenset({"name", "run", "timeout-minutes"})


def _script_lines(step: dict[str, Node]) -> list[str]:
    """A step's run script as its lines, stripped, without blank lines and comments."""
    lines = [line.strip() for line in text_lines(str(step.get("run", "")))]
    return [line for line in lines if line and not line.startswith("#")]


def uninstall_check_problems(workflow: str) -> list[str]:
    """Hold each deployable job's uninstall, run by --uninstall, between the first deployment's layout check and the
    step that names what the uninstall left, each running exactly its commands and nothing else."""
    tree = read_workflow(workflow)
    problems: list[str] = []
    for job, (layout, uninstall, confirm) in UNINSTALL_CHECKS.items():
        steps = _steps(_mapping(tree, "jobs", job))
        names = [step.get("name") for step in steps]
        if names.count(UNINSTALL_STEP) != 1:
            problems.append(f"{job}: expected one {UNINSTALL_STEP!r} step, found {names.count(UNINSTALL_STEP)}")
            continue
        index = names.index(UNINSTALL_STEP)
        for position, where, name, lines in (
            (index - 1, "before", FIRST_LAYOUT_STEP, layout),
            (index, "as", UNINSTALL_STEP, uninstall),
            (index + 1, "after", CONFIRM_UNINSTALL_STEP, confirm),
        ):
            step = steps[position] if 0 <= position < len(steps) else {}
            if step.get("name") != name:
                problems.append(f"{job}: the step {where} {UNINSTALL_STEP!r} is not {name!r}")
            elif extra := sorted(set(step) - UNINSTALL_STEP_KEYS):
                problems.append(f"{job}: {name!r} must set only its name, run, and timeout-minutes, not {extra}")
            elif _script_lines(step) != lines:
                problems.append(f"{job}: {name!r} must run exactly {lines}")
    return problems


# A step's `if` that runs it once an earlier step failed, or whatever the earlier steps did: a status function's call in
# a GitHub Actions expression, whose parentheses an expression may write with blanks inside. The runner's expression
# parser finds a function by its name with StringComparer.OrdinalIgnoreCase, which takes the name in any case and
# folds no letter outside ASCII onto it, as a long s or a dotless i, so the pattern ignores case in ASCII alone.
AFTER_FAILURE = re.compile(r"\b(?:always|cancelled|failure)\(\s*\)", re.IGNORECASE | re.ASCII)
DUPLICATION_ALLOWED = {
    "OBJECT_NAME": "an action is pinned to a commit on GitHub, whose names are SHA-1, where "
    "skills/ejryan89-skill-core/scripts/git_client.py takes a SHA-256 one too",
}
LANGUAGE_READER_ALLOWED = {
    "AFTER_FAILURE": "reads a status function's call in a GitHub Actions expression, such as always(), not a Bash "
    "function header",
}
# Minutes of a job's limit that no step's own limit may take: the runner's job setup and post steps run inside the
# job's limit and under no step's.
RUNNER_MARGIN_MINUTES = 5
WHOLE_MINUTES = re.compile(r"[1-9][0-9]*")
# The jobs with a step that runs after a failure that step_limit_problems does not hold, by workflow and job: why a
# step the job's own limit keeps from running loses nothing a later run needs.
UNBOUNDED_RECORD_JOBS: dict[tuple[str, str], str] = {
    ("mutation.yml", "reach-linux"): (
        "a reach shard that left no record reads as having measured nothing, so the deal takes its suites as the "
        "leg's, as an unmeasured suite is, and every run measures its reach afresh"
    ),
    ("mutation.yml", "reach-windows"): (
        "a reach shard that left no record reads as having measured nothing, so the deal takes its suites as the "
        "leg's, as an unmeasured suite is, and every run measures its reach afresh"
    ),
    ("mutation.yml", "linux"): (
        "the join reads a shard that left no record as stopped before its first mutant, its mutants not run, and "
        "names the stopped step, and every run makes and runs its mutants afresh"
    ),
    ("mutation.yml", "windows"): (
        "the join reads a shard that left no record as stopped before its first mutant, its mutants not run, and "
        "names the stopped step, and every run makes and runs its mutants afresh"
    ),
}


def _runs_after_failure(job: dict[str, Node]) -> bool:
    return any(AFTER_FAILURE.search(str(step.get("if", ""))) for step in _steps(job))


def step_limit_problems(
    workflows: Mapping[str, str], unbounded: Mapping[tuple[str, str], str] = UNBOUNDED_RECORD_JOBS
) -> list[str]:
    """Hold each job of `workflows`, by file name: its text, that has a step run after a failure, unless `unbounded`
    names it with its reason: every step sets a whole number of minutes as its own `timeout-minutes`, those included,
    and the limits add up to at most the job's less RUNNER_MARGIN_MINUTES. A job past its own limit runs no later
    step, so a step that hangs with no limit of its own, or after earlier steps took the rest of the job's time,
    leaves the steps after a failure, such as a run record's upload, unrun. A job's own `if` is not read: a job the
    limit stops ends as failed, and a later job that runs after a failure still runs. An `unbounded` entry that names
    no such job is refused, so none outlives its job. Not held, a stated limit no workflow here writes: a job that
    calls a reusable workflow, which has no steps of its own to read, and work after a failure that only an action's
    own post step does, which no step's `if` names."""
    problems: list[str] = []
    held: set[tuple[str, str]] = set()
    for workflow, text in workflows.items():
        for job, settings in _mapping(read_workflow(text), "jobs").items():
            if isinstance(settings, dict) and _runs_after_failure(settings):
                held.add((workflow, job))
                if (workflow, job) not in unbounded:
                    problems.extend(_step_limit_problems(f"{workflow}: the {job} job", settings))
    problems.extend(
        f"{workflow}: the {job} job, named in UNBOUNDED_RECORD_JOBS, has no step that runs after a failure, so its "
        "entry excuses nothing; remove it"
        for workflow, job in sorted(set(unbounded) - held)
    )
    return problems


def _whole_minutes(value: Node) -> int | None:
    """The minutes a `timeout-minutes` value sets, a whole number from one up, or None for any other value."""
    if not isinstance(value, str) or not WHOLE_MINUTES.fullmatch(value):
        return None
    return whole_number.parse(value)


def _step_limit_problems(where: str, job: dict[str, Node]) -> list[str]:
    limit = job.get("timeout-minutes")
    job_minutes = _whole_minutes(limit)
    if job_minutes is None:
        return [f"{where} sets no whole-number timeout-minutes, so its steps' limits have no budget to fit"]
    problems: list[str] = []
    total = 0
    for index, step in enumerate(_steps(job)):
        name = str(step.get("name", f"step {index + 1}"))
        minutes = step.get("timeout-minutes")
        if minutes is None:
            problems.append(
                f"{where}'s step {name!r} sets no timeout-minutes of its own, so a step that hangs there runs the "
                "job past its limit and the steps after a failure never run"
            )
        elif (step_minutes := _whole_minutes(minutes)) is None:
            problems.append(f"{where}'s step {name!r} has timeout-minutes {minutes!r}, not a whole number of minutes")
        else:
            total += step_minutes
    budget = job_minutes - RUNNER_MARGIN_MINUTES
    if not problems and total > budget:
        problems.append(
            f"{where}'s steps' limits add up to {total} minutes, more than its {limit} less {RUNNER_MARGIN_MINUTES} "
            "for the runner's own setup and cleanup, so the steps before the last can use up the job's limit"
        )
    return problems


# What mutation.yml's jobs run, once a pull request is ready. mutmut refuses Windows, so the select job, on Linux,
# installs the lock, which holds the development dependencies and the mutation tools, with hash checking and wheels
# only, restores the newest verdict a finished run of the pull request cached under its ref, makes the mutants,
# carrying that verdict when the gate finds nothing against it, and hands them on as an artifact, with step outputs
# listing the shards each leg's reaching suites are dealt into. Each job that runs suites, a leg's reach shard or its
# shard of mutants, runs one job for each shard, none stopping another, checks out what its platform's validation job
# does, since a suite run unmutated there reads main's history and tags, installs the same lock, and ShellCheck at
# validate.yml's pin, which the deployer's suites run: the Linux leg from the release's archive checked against its
# pinned digest, the Windows leg as the Windows validation legs do, from their cache, through Chocolatey only on a
# miss, each refusing another version on PATH, and hands on its record under its shard's name whatever its step did.
# A reach shard measures its suites' reach for at most REACH_MINUTES in tools/mutation_gate.py. The deal job, whatever
# the reach shards did, once the select job made a selection, reads their records and names each leg's shards of
# mutants as its outputs, and hands the deal on. Each shard of mutants then runs, whatever a reach shard did, once the
# deal succeeded, its share of the deal on its leg's recorded reach, never mutmut, within its own cap
# (DEFAULT_MINUTES), which sits well inside the job's time limit. The join, named as the gate and never as the required
# check, runs whatever the legs did, reads the files, the standard library, and git alone, fails an unfinished run,
# and caches a finished run's verdict under the key its `verdict` output names.
MUTATION_INSTALL = (
    "python -m pip install --require-hashes --only-binary :all: -r requirements/requirements-mutation.txt"
)
MUTATION_GATE = "python -B tools/mutation_gate.py"
# The pins mutation.yml's env repeats from validate.yml's, since a workflow cannot read another's.
MUTATION_PINS = ("SHELLCHECK_VERSION", "SHELLCHECK_LINUX_SHA256")
MUTATION_LINUX_SHELLCHECK = [
    'shellcheck="$RUNNER_TEMP/shellcheck"',
    'release="https://github.com/koalaman/shellcheck/releases/download/v$SHELLCHECK_VERSION"',
    'archive="$RUNNER_TEMP/shellcheck.tar.xz"',
    'curl --fail --silent --show-error --location --retry 3 --output "$archive" '
    '"$release/shellcheck-v$SHELLCHECK_VERSION.linux.x86_64.tar.xz"',
    LINUX_SHELLCHECK_DIGEST_CHECK,
    'mkdir -p "$shellcheck"',
    'tar --extract --xz --file "$archive" --directory "$shellcheck" --strip-components 1 '
    '"shellcheck-v$SHELLCHECK_VERSION/shellcheck"',
    SHELLCHECK_PATH_ENTRY,
]
MUTATION_WINDOWS_SHELLCHECK = [
    "$shellcheck = Join-Path $env:RUNNER_TEMP 'shellcheck'",
    "if ($env:SHELLCHECK_CACHED -ne 'true') {",
    "choco install shellcheck --version $env:SHELLCHECK_VERSION --yes --no-progress",
    "if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }",
    "$installed = Get-ChildItem (Join-Path $env:ChocolateyInstall 'lib\\shellcheck') -Recurse -Filter shellcheck.exe",
    "New-Item -ItemType Directory -Path $shellcheck -Force | Out-Null",
    "Copy-Item -LiteralPath ($installed | Select-Object -First 1).FullName -Destination $shellcheck -ErrorAction Stop",
    "}",
    "Add-Content -LiteralPath $env:GITHUB_PATH -Value $shellcheck",
]
# The Windows leg restores, and never saves, the ShellCheck the Windows validation legs cache, under their key, and
# tells its install step whether the restore hit, as theirs does.
MUTATION_WINDOWS_SHELLCHECK_CACHE = {
    "path": "${{ runner.temp }}\\shellcheck",
    "key": "shellcheck-${{ runner.os }}-${{ env.SHELLCHECK_VERSION }}",
}
MUTATION_WINDOWS_SHELLCHECK_ENV = {"SHELLCHECK_CACHED": "${{ steps.shellcheck.outputs.cache-hit }}"}
# The verify step's ShellCheck lines, which the validation legs' verify step runs too.
MUTATION_SHELLCHECK_VERIFY = list(PINNED_TOOL_LINES[:2])
MUTATION_LOCKED_PYTHON = {
    "python-version": "3.14",
    "cache": "pip",
    "cache-dependency-path": "requirements/requirements-mutation.txt",
}
MUTATION_MUTANTS = {"name": "mutation-mutants", "path": "mutation"}
MUTATION_DEAL = {"name": "mutation-deal", "path": "mutation"}
# The select job names each leg's reach shards, and the deal job each leg's shards of mutants.
MUTATION_OUTPUTS = {
    "select": {
        **{f"{leg}_reach": f"${{{{ steps.select.outputs.{leg}_reach }}}}" for leg in ("linux", "windows")},
        "merge_train": "${{ steps.select.outputs.merge_train }}",
    },
    "deal": {leg: f"${{{{ steps.deal.outputs.{leg} }}}}" for leg in ("linux", "windows")},
}


MUTATION_SHARD = "${{ matrix.shard }}"
# The gate runs once a pull request is ready: when it opens or reopens ready, or a draft is marked ready, and never on
# a push to it, which Validation alone runs on. A draft opens and reopens without it, so the select job skips one, and
# the legs, which need that job, skip with it. Closing or merging a pull request starts a run too, whose concurrency
# group, the pull request's, cancels the earlier run, which nobody reads once the pull request is closed. The group is
# named by the pull request's number, since the run a merge starts has the base branch as its github.ref, as
# https://docs.github.com/en/actions/reference/workflows-and-actions/variables says, and would join another group by it.
# The select job and the join skip a close, and its one job, the closed job, does nothing and is not named as the gate,
# so it reports no verdict. A merge train's select job selects nothing, since its members each had their own gate and it
# adds no lines of its own, and names it in its merge_train output, on which the deal and the join skip; it reads the
# train's branch, and the repository the branch is in, from the event payload, never through an expression, as
# GITHUB_FIELDS says, and counts only a branch of this repository as a train's.
MUTATION_TRIGGERS = ["opened", "reopened", "ready_for_review", "closed"]
MUTATION_SELECT_IF = "${{ !github.event.pull_request.draft && github.event.action != 'closed' }}"
MUTATION_NOT_TRAIN = "needs.select.outputs.merge_train != 'true'"
MUTATION_CONCURRENCY = {
    "group": "${{ github.workflow }}-${{ github.event.pull_request.number }}",
    "cancel-in-progress": "true",
}
MUTATION_VERDICT_PATH = "mutation/verdict"
# The order of a job's steps that runs suites, before its own downloads: each action by its name after actions/, and
# each script as `run`.
MUTATION_SUITES_ORDER = ["checkout", "setup-python", "run", "run", "run", "download-artifact"]


def _mutation_suites_job(
    platform: str,
    runner: str,
    shellcheck: tuple[str, list[str]],
    cache: dict[str, str] | None,
    *,
    reach: bool,
) -> dict[str, object]:
    """The job of one leg that runs its suites, one job for each shard its matrix lists, none cancelling another, on
    the platform's runner, installing ShellCheck in the shell `shellcheck` names, after restoring it from `cache` when
    one is given, and verifying it in pwsh before the lock, and running its own shard and handing on its record
    whatever its step did. With `reach`, it is the leg's reach job: after the select job, only when it dealt the leg's
    suites a reach shard, measuring them for at most an hour. Otherwise it is the leg's mutant job: after the deal,
    whatever a reach shard did, only when the deal succeeded and dealt the leg a shard, running its share of the
    mutants on the deal and its leg's reach records."""
    leg = platform.casefold()
    shell, install = shellcheck
    restore = ["cache/restore"] if cache else []
    step, record = ("reach", f"reach-{leg}") if reach else ("leg", f"outcomes-{leg}")
    shards = f"needs.select.outputs.{leg}_reach" if reach else f"needs.deal.outputs.{leg}"
    downloads: list[list[object]] = (
        []
        if reach
        else [
            ["download-artifact", MUTATION_DEAL, None],
            [
                "download-artifact",
                {"pattern": f"mutation-reach-{leg}-*", "path": "mutation", "merge-multiple": "true"},
                None,
            ],
        ]
    )
    return {
        "name": f"Mutation gate reach on {platform}" if reach else f"Mutation gate on {platform}",
        "needs": "select" if reach else "deal",
        "if": (
            f"{shards} != '[]'"
            if reach
            else f"${{{{ !cancelled() && needs.deal.result == 'success' && {shards} != '[]' }}}}"
        ),
        "strategy": {"fail-fast": "false", "matrix": {"shard": f"${{{{ fromJSON({shards}) }}}}"}},
        "runs-on": runner,
        # The reach job's hour, or the mutant job's cap and stop, with room past it for the setup and the upload.
        "timeout-minutes": "80" if reach else "60",
        "checkout": {"fetch-depth": "0", **NO_STORED_CREDENTIAL},
        "python": MUTATION_LOCKED_PYTHON,
        "scripts": [
            install,
            MUTATION_SHELLCHECK_VERIFY,
            [MUTATION_INSTALL],
            [f"{MUTATION_GATE} {step} mutation --shard {MUTATION_SHARD}"],
        ],
        "shells": [shell, "pwsh", None, None],
        "envs": [MUTATION_WINDOWS_SHELLCHECK_ENV if cache else None, None, None, None],
        "ids": ["shellcheck"] if cache else [],
        "order": [
            *MUTATION_SUITES_ORDER[:2],
            *restore,
            *MUTATION_SUITES_ORDER[2:],
            *(["download-artifact"] * len(downloads)),
            "run",
            "upload-artifact",
        ],
        # The record is uploaded whatever the step did, so a step stopped partway hands on what it reached.
        "artifacts": [
            ["download-artifact", MUTATION_MUTANTS, None],
            *downloads,
            [
                "upload-artifact",
                {
                    "name": f"mutation-{'reach-' if reach else ''}{leg}-{MUTATION_SHARD}",
                    "path": f"mutation/{record}-{MUTATION_SHARD}.json",
                    "if-no-files-found": "error",
                },
                "always()",
            ],
        ],
        "caches": [["cache/restore", cache, None]] if cache else [],
    }


# Each leg's job, platform, runner, ShellCheck install with the shell it runs in, and the cache the install restores.
MUTATION_PLATFORMS: tuple[tuple[str, str, str, tuple[str, list[str]], dict[str, str] | None], ...] = (
    ("linux", "Linux", "ubuntu-latest", ("bash", MUTATION_LINUX_SHELLCHECK), None),
    ("windows", "Windows", "windows-latest", ("pwsh", MUTATION_WINDOWS_SHELLCHECK), MUTATION_WINDOWS_SHELLCHECK_CACHE),
)


# Each job of mutation.yml, in order, with what mutation_job_problems holds it to.
MUTATION_JOBS: dict[str, dict[str, object]] = {
    "select": {
        "name": "Mutation gate mutants",
        "needs": None,
        "if": MUTATION_SELECT_IF,
        "runs-on": "ubuntu-latest",
        "strategy": None,
        "timeout-minutes": "15",
        "checkout": {"fetch-depth": "0", **NO_STORED_CREDENTIAL},
        "python": MUTATION_LOCKED_PYTHON,
        "scripts": [[MUTATION_INSTALL], [f"{MUTATION_GATE} select mutation"]],
        "shells": [None, None],
        "envs": [None, None],
        "ids": ["select"],
        # The verdict is restored before the select step reads it.
        "order": ["checkout", "setup-python", "run", "cache/restore", "run", "upload-artifact"],
        "artifacts": [
            [
                "upload-artifact",
                {"name": "mutation-mutants", "path": "mutation/mutants.json", "if-no-files-found": "error"},
                None,
            ]
        ],
        "caches": [
            [
                "cache/restore",
                {
                    "path": MUTATION_VERDICT_PATH,
                    "key": "mutation-verdict-${{ github.ref }}",
                    "restore-keys": "mutation-verdict-${{ github.ref }}-",
                },
                None,
            ]
        ],
    },
    **{
        f"reach-{leg}": _mutation_suites_job(platform, runner, shellcheck, cache, reach=True)
        for leg, platform, runner, shellcheck, cache in MUTATION_PLATFORMS
    },
    "deal": {
        "name": "Mutation gate deal",
        "needs": ["select", "reach-linux", "reach-windows"],
        # It runs whatever the reach shards did, but only once the select job made a selection, which a draft's and a
        # close's did not, and never for a merge train, whose selection is empty.
        "if": f"${{{{ !cancelled() && needs.select.result == 'success' && {MUTATION_NOT_TRAIN} }}}}",
        "strategy": None,
        "runs-on": "ubuntu-latest",
        "timeout-minutes": "15",
        "checkout": NO_STORED_CREDENTIAL,
        "python": {"python-version": "3.14"},
        "scripts": [[f"{MUTATION_GATE} deal mutation"]],
        "shells": [None],
        "envs": [None],
        "ids": ["deal"],
        "order": ["checkout", "setup-python", "download-artifact", "download-artifact", "run", "upload-artifact"],
        "artifacts": [
            ["download-artifact", MUTATION_MUTANTS, None],
            ["download-artifact", {"pattern": "mutation-reach-*", "path": "mutation", "merge-multiple": "true"}, None],
            [
                "upload-artifact",
                {"name": "mutation-deal", "path": "mutation/deal.json", "if-no-files-found": "error"},
                None,
            ],
        ],
        "caches": [],
    },
    **{
        leg: _mutation_suites_job(platform, runner, shellcheck, cache, reach=False)
        for leg, platform, runner, shellcheck, cache in MUTATION_PLATFORMS
    },
    "mutation": {
        "name": "Mutation gate",
        "needs": ["select", "deal", "linux", "windows"],
        # It runs whatever the legs did, but never for a draft or a close, whose select job and legs skipped, nor for a
        # merge train, which has nothing to judge.
        "if": (
            "${{ !cancelled() && !github.event.pull_request.draft && github.event.action != 'closed' "
            f"&& {MUTATION_NOT_TRAIN} }}}}"
        ),
        "strategy": None,
        "runs-on": "ubuntu-latest",
        "timeout-minutes": "15",
        "checkout": NO_STORED_CREDENTIAL,
        "python": {"python-version": "3.14"},
        "scripts": [[f"{MUTATION_GATE} join mutation"]],
        "shells": [None],
        "envs": [None],
        "ids": ["join"],
        # The verdict is saved after the join writes it, and only when the join names its key.
        "order": ["checkout", "setup-python", "download-artifact", "run", "cache/save"],
        "artifacts": [
            ["download-artifact", {"pattern": "mutation-*", "path": "mutation", "merge-multiple": "true"}, None]
        ],
        "caches": [
            [
                "cache/save",
                {"path": MUTATION_VERDICT_PATH, "key": "${{ steps.join.outputs.verdict }}"},
                "steps.join.outputs.verdict != ''",
            ]
        ],
    },
    "closed": {
        "name": "Mutation run closed",
        "needs": None,
        "if": "${{ github.event.action == 'closed' }}",
        "strategy": None,
        "runs-on": "ubuntu-latest",
        "timeout-minutes": "5",
        "checkout": [],
        "python": [],
        "scripts": [["echo \"This run's group cancels the pull request's earlier run.\""]],
        "shells": [None],
        "envs": [None],
        "ids": [],
        "order": ["run"],
        "artifacts": [],
        "caches": [],
    },
}


def _uses(step: dict[str, Node], action: str) -> bool:
    return str(step.get("uses", "")).startswith(f"actions/{action}@")


def _mutation_job_shape(job: dict[str, Node]) -> dict[str, object]:
    """A job of mutation.yml read into the fields MUTATION_JOBS gives each: its matrix, its checkout's and Python's
    inputs, its scripts, the shell each names, and the ids they take, the order of its steps, each artifact step and
    each cache step with its inputs and condition, and each script's own `env`."""
    steps = _steps(job)
    checkouts: list[object] = [_mapping(step, "with") for step in steps if _uses(step, "checkout")]
    pythons: list[object] = [_mapping(step, "with") for step in steps if _uses(step, "setup-python")]
    artifacts: list[object] = [
        [action, _mapping(step, "with"), step.get("if")]
        for step in steps
        for action in ("upload-artifact", "download-artifact")
        if _uses(step, action)
    ]
    caches: list[object] = [
        [action, _mapping(step, "with"), step.get("if")]
        for step in steps
        for action in ("cache/restore", "cache/save")
        if _uses(step, action)
    ]
    return {
        **{key: job.get(key) for key in ("name", "needs", "if", "strategy", "runs-on", "timeout-minutes")},
        "checkout": checkouts[0] if len(checkouts) == 1 else checkouts,
        "python": pythons[0] if len(pythons) == 1 else pythons,
        "scripts": [_script_lines(step) for step in steps if "run" in step],
        "shells": [step.get("shell") for step in steps if "run" in step],
        "envs": [step.get("env") for step in steps if "run" in step],
        "ids": [step.get("id") for step in steps if "id" in step],
        "order": [
            "run" if "run" in step else str(step.get("uses", "")).split("@")[0].removeprefix("actions/")
            for step in steps
        ],
        "artifacts": artifacts,
        "caches": caches,
    }


def mutation_job_problems(workflow: str) -> list[str]:
    """Report how mutation.yml departs from the mutation gate: run once a pull request is ready, on its opening or
    reopening when it is not a draft and when a draft is marked ready, but not on a push or an edit of its text, and on
    its close in the pull request's concurrency group, MUTATION_CONCURRENCY, which cancels the earlier run, as the
    jobs MUTATION_JOBS gives, in its order, each with its name, none the required check's, its dependencies and
    condition, matrix, runner, time limit, checkout, Python, scripts, step ids, the order of its steps, its artifact and
    cache steps, and each script's own `env`, and the select job's and the deal job's outputs listing each leg's reach
    shards and shards of mutants. A script step's own `if`, `timeout-minutes`, or `continue-on-error` is not read, so a
    step that is skipped, whose limit moved, or whose failure is ignored, passes; no job sets the first or the last,
    and the step-level `if`s the workflow holds, on each shard's upload of its record and on the verdict's save, are
    read with their artifact and cache steps."""
    tree = read_workflow(workflow)
    problems: list[str] = []
    types = _mapping(tree, "on", "pull_request").get("types")
    if types != MUTATION_TRIGGERS:
        problems.append(f"the gate runs on pull request events {types}, not {', '.join(MUTATION_TRIGGERS)}")
    concurrency = _mapping(tree, "concurrency")
    if concurrency != MUTATION_CONCURRENCY:
        problems.append(f"the workflow's concurrency is {concurrency}, not {MUTATION_CONCURRENCY}")
    jobs = _mapping(tree, "jobs")
    if list(jobs) != list(MUTATION_JOBS):
        return [*problems, f"the workflow's jobs are {list(jobs)}, not {list(MUTATION_JOBS)}"]
    for name, expected in MUTATION_JOBS.items():
        found = _mutation_job_shape(_mapping(jobs, name))
        problems += [
            f"the {name} job's {key} is {found[key]!r}, not {value!r}"
            for key, value in expected.items()
            if found[key] != value
        ]
    for name, expected_outputs in MUTATION_OUTPUTS.items():
        outputs = _mapping(jobs, name).get("outputs")
        if outputs != expected_outputs:
            problems.append(f"the {name} job's outputs are {outputs}, not {expected_outputs}")
    return problems


def mutation_pin_problems(workflow: str, validate: str) -> list[str]:
    """Report how mutation.yml's env departs from holding exactly MUTATION_PINS, each at validate.yml's value, so the
    legs install and verify the ShellCheck the validation legs do."""
    pins = _mapping(read_workflow(workflow), "env")
    reviewed = _mapping(read_workflow(validate), "env")
    problems = (
        [f"the workflow's env is {sorted(pins)}, not {sorted(MUTATION_PINS)}"]
        if set(pins) != set(MUTATION_PINS)
        else []
    )
    problems += [
        f"the workflow's {name} is {pins.get(name)!r}, not validate.yml's {reviewed.get(name)!r}"
        for name in MUTATION_PINS
        if name in pins and pins.get(name) != reviewed.get(name)
    ]
    return problems


def mutation_windows_shellcheck_problems(validate: str) -> list[str]:
    """Report how validate.yml's Windows legs depart from the ShellCheck cache and install the mutation gate's Windows
    leg copies, MUTATION_WINDOWS_SHELLCHECK_CACHE and MUTATION_WINDOWS_SHELLCHECK under MUTATION_WINDOWS_SHELLCHECK_ENV,
    so the two keep restoring one cache and installing the same way: the restore step `shellcheck` with those inputs,
    and one script given that env whose lines hold the install's, in order and together. Lines that script runs
    before or after that block, such as its PSScriptAnalyzer install, are not compared, so a ShellCheck line
    validate.yml adds there passes without a copy in mutation.yml; no ShellCheck line sits outside the block."""
    steps = _steps(_mapping(read_workflow(validate), "jobs", "suite"))
    problems: list[str] = []
    restores = [_mapping(step, "with") for step in steps if step.get("id") == "shellcheck" and _uses(step, "cache")]
    if restores != [MUTATION_WINDOWS_SHELLCHECK_CACHE]:
        problems.append(f"the suite job restores ShellCheck as {restores}, not {MUTATION_WINDOWS_SHELLCHECK_CACHE}")
    installs = [
        _script_lines(step)
        for step in steps
        if "run" in step
        and _mapping(step, "env").get("SHELLCHECK_CACHED") == MUTATION_WINDOWS_SHELLCHECK_ENV["SHELLCHECK_CACHED"]
    ]
    size = len(MUTATION_WINDOWS_SHELLCHECK)
    if len(installs) != 1 or not any(
        installs[0][start : start + size] == MUTATION_WINDOWS_SHELLCHECK for start in range(len(installs[0]))
    ):
        problems.append(
            "the suite job has no one script given SHELLCHECK_CACHED that runs the mutation gate's ShellCheck install"
        )
    return problems


# Each job of mutation.yml that runs suites, a leg's reach or its mutants, and the job of validate.yml that runs the
# suites on the same platform.
MUTATION_LEG_VALIDATION_JOBS = {"reach-linux": "linux", "reach-windows": "suite", "linux": "linux", "windows": "suite"}


def _checkout_inputs(tree: Node, job: str) -> list[dict[str, Node]]:
    return [_mapping(step, "with") for step in _steps(_mapping(tree, "jobs", job)) if _uses(step, "checkout")]


def mutation_checkout_problems(workflow: str, validate: str) -> list[str]:
    """Report each mutation leg whose checkout's inputs differ from those of the validate.yml job that runs the suites
    on its platform, so a suite the leg runs unmutated reads the history, branches, and tags it passes with there."""
    legs = read_workflow(workflow)
    reviewed = read_workflow(validate)
    return [
        f"the {leg} job's checkout is {found!r}, not validate.yml's {job} job's {expected!r}"
        for leg, job in MUTATION_LEG_VALIDATION_JOBS.items()
        if (found := _checkout_inputs(legs, leg)) != (expected := _checkout_inputs(reviewed, job))
    ]


class WorkflowsPolicies(unittest.TestCase):
    def test_deployable_verify_reports_read_the_logs_saved_by_their_own_steps(self) -> None:
        workflow = (REPOSITORY_ROOT / ".github/workflows/deployable.yml").read_text(encoding="utf-8")
        self.assertEqual([], verify_log_problems(workflow))
        for job in DEPLOYABLE_POSIX_JOBS:
            with self.subTest(job=job):
                self.assertEqual([], posix_verify_log_problems(workflow, job))

    def test_deployable_workflow_checks_what_the_uninstall_left_through_the_report_in_every_job(self) -> None:
        workflow = (REPOSITORY_ROOT / ".github/workflows/deployable.yml").read_text(encoding="utf-8")
        self.assertEqual([], uninstall_check_problems(workflow))

    def test_deployable_workflow_runs_the_windows_job_again_on_fresh_linux_and_macos_runners(self) -> None:
        workflow = (REPOSITORY_ROOT / ".github/workflows/deployable.yml").read_text(encoding="utf-8")
        for job in DEPLOYABLE_POSIX_JOBS:
            with self.subTest(job=job):
                self.assertEqual([], deployable_posix_problems(workflow, job))

    def test_the_deployable_macos_job_installs_powershell_from_microsofts_pinned_and_checked_package(self) -> None:
        workflow = (REPOSITORY_ROOT / ".github/workflows/deployable.yml").read_text(encoding="utf-8")
        self.assertEqual([], powershell_package_problems(workflow))

    def test_every_deployable_job_deploys_on_a_bash_it_proves_meets_validations_bash_floor(self) -> None:
        workflow = (REPOSITORY_ROOT / ".github/workflows/deployable.yml").read_text(encoding="utf-8")
        self.assertEqual([], deployable_bash_problems(workflow, VALIDATION_FLOORS[platform_support.BASH_NAME]))

    def test_every_job_with_a_step_run_after_a_failure_bounds_every_step_within_its_own_limit(self) -> None:
        directory = REPOSITORY_ROOT / WORKFLOWS_DIRECTORY
        texts = {name: (directory / name).read_text(encoding="utf-8") for name in WORKFLOW_GUARDS}
        self.assertEqual([], step_limit_problems(texts))

    def test_every_deployable_job_runs_the_programs_its_verify_step_found_with_no_later_change_to_path(self) -> None:
        workflow = (REPOSITORY_ROOT / ".github/workflows/deployable.yml").read_text(encoding="utf-8")
        self.assertEqual([], deployable_path_problems(workflow))

    def test_every_validation_leg_runs_validation_on_the_tools_its_verify_step_found(self) -> None:
        workflow = (REPOSITORY_ROOT / ".github/workflows/validate.yml").read_text(encoding="utf-8")
        self.assertEqual([], validation_path_problems(workflow))

    def test_no_workflow_installs_a_package_homebrew_removed(self) -> None:
        workflows = file_presence.matching(REPOSITORY_ROOT / WORKFLOWS_DIRECTORY, "*.y*ml")
        self.assertIn("deployable.yml", {workflow.name for workflow in workflows})
        for workflow in workflows:
            with self.subTest(workflow=workflow.name):
                self.assertEqual([], removed_install_problems(workflow.read_text(encoding="utf-8")))

    def test_deployable_workflow_writes_the_codex_settings_the_codex_guide_gives(self) -> None:
        workflow = (REPOSITORY_ROOT / ".github/workflows/deployable.yml").read_text(encoding="utf-8")
        guide = (REPOSITORY_ROOT / "docs/codex-support.md").read_text(encoding="utf-8")
        self.assertEqual([], codex_settings_problems(workflow, guide))

    def test_deployable_workflow_answers_every_prompt_configure_declares_in_every_job(self) -> None:
        workflow = (REPOSITORY_ROOT / ".github/workflows/deployable.yml").read_text(encoding="utf-8")
        self.assertEqual([], configure_answer_problems(workflow, config.PROMPTS, config.DEFAULTS))

    def test_deployable_workflow_keeps_copilot_on_the_version_it_installed_in_every_job(self) -> None:
        workflow = (REPOSITORY_ROOT / ".github/workflows/deployable.yml").read_text(encoding="utf-8")
        self.assertEqual([], copilot_auto_update_problems(workflow))

    def test_every_workflow_file_is_known_pinned_read_only_and_runs_on_its_own_events(self) -> None:
        workflows = REPOSITORY_ROOT / WORKFLOWS_DIRECTORY
        self.assertEqual([], unknown_workflow_problems(workflows, WORKFLOW_GUARDS))
        for name, (triggers, actions, crons) in WORKFLOW_GUARDS.items():
            with self.subTest(workflow=name):
                workflow = (workflows / name).read_text(encoding="utf-8")
                tokens = TOKEN_STEPS.get(name, {})
                permissions = TOKEN_STEP_PERMISSIONS.get(name, TOKEN_JOB_PERMISSIONS)
                self.assertEqual([], workflow_guard_problems(workflow, triggers, actions, crons, tokens, permissions))

    def test_a_token_step_that_runs_the_pull_requests_own_code_is_described_as_doing_so(self) -> None:
        design = (REPOSITORY_ROOT / "docs" / "design.md").read_text(encoding="utf-8")
        for name in WORKFLOW_GUARDS:
            with self.subTest(workflow=name):
                workflow = (REPOSITORY_ROOT / WORKFLOWS_DIRECTORY / name).read_text(encoding="utf-8")
                self.assertEqual([], token_reach_problems(workflow, TOKEN_STEPS.get(name, {}), design))

    def test_no_document_says_a_job_holds_no_token_while_its_actions_take_it_by_default(self) -> None:
        design = (REPOSITORY_ROOT / "docs" / "design.md").read_text(encoding="utf-8")
        texts = token_claim_texts(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT))
        self.assertEqual([], token_claim_read_problems(texts))
        self.assertEqual([], token_claim_problems(texts, design))

    def test_deployable_and_mutation_workflows_share_validates_action_pins(self) -> None:
        workflows = REPOSITORY_ROOT / WORKFLOWS_DIRECTORY
        reviewed = (workflows / "validate.yml").read_text(encoding="utf-8")
        for name in sorted(set(WORKFLOW_GUARDS) - {"validate.yml"}):
            with self.subTest(workflow=name):
                workflow = (workflows / name).read_text(encoding="utf-8")
                self.assertEqual([], shared_pin_problems(reviewed, workflow))

    def test_the_dependency_document_names_every_workflow_that_shares_validates_action_pins(self) -> None:
        document = (REPOSITORY_ROOT / "docs" / "dependency-updates.md").read_text(encoding="utf-8")
        texts = (block.text() for block in blocks(text_lines(document)))
        paragraph = next(text for text in texts if "pin their actions the same way" in text)
        named = re.findall(r"`\.github/workflows/([^`]+)`", paragraph)
        self.assertEqual(sorted(set(WORKFLOW_GUARDS) - {"validate.yml"}), sorted(named))

    def test_runtime_command_lines_workflow_checks_the_latest_runtimes_on_both_platforms(self) -> None:
        workflow = (REPOSITORY_ROOT / WORKFLOWS_DIRECTORY / "runtime-command-lines.yml").read_text(encoding="utf-8")
        self.assertEqual([], command_line_job_problems(workflow))

    def test_runtime_changelogs_workflow_runs_the_watch_whose_own_failure_alone_fails_it(self) -> None:
        workflow = (REPOSITORY_ROOT / WORKFLOWS_DIRECTORY / "runtime-changelogs.yml").read_text(encoding="utf-8")
        self.assertEqual([], changelog_job_problems(workflow))

    def test_every_workflow_sets_up_the_python_floor(self) -> None:
        found = file_presence.matching(REPOSITORY_ROOT / WORKFLOWS_DIRECTORY, "*.y*ml")
        self.assertIn("deployable.yml", [path.name for path in found])
        for path in found:
            with self.subTest(workflow=path.name):
                text = path.read_text(encoding="utf-8")
                self.assertEqual([], workflow_python_problems(text, VALIDATION_FLOORS["Python"]))

    def test_python_diagnostics_workflow_runs_its_suites_with_the_settings_in_their_step_alone(self) -> None:
        workflow = (REPOSITORY_ROOT / WORKFLOWS_DIRECTORY / "python-diagnostics.yml").read_text(encoding="utf-8")
        self.assertEqual([], diagnostics_job_problems(workflow))

    def test_mutation_workflow_runs_the_gate_on_pull_requests_outside_the_required_check(self) -> None:
        workflow = (REPOSITORY_ROOT / WORKFLOWS_DIRECTORY / "mutation.yml").read_text(encoding="utf-8")
        self.assertEqual([], mutation_job_problems(workflow))
        validate = (REPOSITORY_ROOT / WORKFLOWS_DIRECTORY / "validate.yml").read_text(encoding="utf-8")
        self.assertEqual([], mutation_pin_problems(workflow, validate))
        self.assertEqual([], mutation_checkout_problems(workflow, validate))
        self.assertEqual([], mutation_windows_shellcheck_problems(validate))

    def test_validate_workflow_leaves_the_pull_requests_title_and_body_to_their_own_workflow(self) -> None:
        workflow = (REPOSITORY_ROOT / WORKFLOWS_DIRECTORY / "validate.yml").read_text(encoding="utf-8")
        self.assertEqual([], validate_text_problems(workflow))

    def test_the_title_and_body_workflow_judges_each_events_text_in_its_one_job(self) -> None:
        workflow = (REPOSITORY_ROOT / WORKFLOWS_DIRECTORY / TEXT_WORKFLOW).read_text(encoding="utf-8")
        self.assertEqual([], text_workflow_problems(workflow))

    def test_validate_workflow_runs_every_windows_leg_and_restores_the_pinned_tools_from_caches(self) -> None:
        workflow = (REPOSITORY_ROOT / ".github/workflows/validate.yml").read_text(encoding="utf-8")
        # Keep the leg count here and in the workflow synchronized.
        self.assertEqual([], leg_problems(workflow, 8))
        self.assertEqual(
            [],
            tool_cache_problems(
                workflow,
                {
                    "shellcheck-${{ runner.os }}-${{ env.SHELLCHECK_VERSION }}": (
                        "choco install shellcheck --version $env:SHELLCHECK_VERSION "
                    ),
                    "psscriptanalyzer-${{ runner.os }}-${{ env.PSSCRIPTANALYZER_VERSION }}": (
                        "Install-Module PSScriptAnalyzer -RequiredVersion $env:PSSCRIPTANALYZER_VERSION "
                    ),
                },
            ),
        )
        self.assertEqual([], pinned_tool_problems(workflow, "suite"))
        self.assertEqual([], mypy_cache_problems(workflow, "suite"))
        # Real-time protection read off on every leg, so only the weekly run prints it, and nothing is excluded.
        self.assertEqual([], defender_problems(workflow))

    def test_validate_workflow_runs_the_whole_run_on_linux_inside_the_required_check(self) -> None:
        workflow = (REPOSITORY_ROOT / ".github/workflows/validate.yml").read_text(encoding="utf-8")
        # Keep the Linux leg count here and in the workflow synchronized.
        self.assertEqual([], posix_job_problems(workflow, 4))
        # The Linux legs restore the same pinned tools as the Windows legs, and install them from the network only on
        # a miss: ShellCheck from its release archive, so the Linux pin is exact.
        self.assertEqual(
            [],
            tool_cache_problems(
                workflow,
                {
                    "shellcheck-${{ runner.os }}-${{ env.SHELLCHECK_VERSION }}": LINUX_SHELLCHECK_DIGEST_CHECK,
                    "psscriptanalyzer-${{ runner.os }}-${{ env.PSSCRIPTANALYZER_VERSION }}": (
                        "Install-Module PSScriptAnalyzer -RequiredVersion $env:PSSCRIPTANALYZER_VERSION "
                    ),
                },
                job="linux",
            ),
        )
        self.assertEqual([], pinned_tool_problems(workflow, "linux"))
        self.assertEqual([], mypy_cache_problems(workflow, "linux"))
        # The image ships the pinned analyzer, so the cache and the install run only on an image that lacks it.
        self.assertEqual([], image_module_problems(workflow, "linux"))
        # Every supported platform gates a merge through the one check branch protection requires.
        self.assertEqual(
            [], required_check_problems(workflow, ("suite", "linux", "macos", "known-failures"), REQUIRED_SKIPS)
        )
        # Only the scope job says the macOS legs may skip, from the payload, with no checkout, a token that holds no
        # permission, and no token in its command's environment.
        self.assertEqual([], scope_job_problems(workflow))

    def test_validate_workflow_runs_the_whole_run_on_macos(self) -> None:
        workflow = (REPOSITORY_ROOT / ".github/workflows/validate.yml").read_text(encoding="utf-8")
        # Keep the macOS leg count here and in the workflow synchronized.
        self.assertEqual([], posix_job_problems(workflow, 4, "macos"))
        # The macOS legs restore the same pinned tools as the Linux legs: ShellCheck from its release archive.
        self.assertEqual(
            [],
            tool_cache_problems(
                workflow,
                {
                    "shellcheck-${{ runner.os }}-${{ env.SHELLCHECK_VERSION }}": MACOS_SHELLCHECK_DIGEST_CHECK,
                    "psscriptanalyzer-${{ runner.os }}-${{ env.PSSCRIPTANALYZER_VERSION }}": (
                        "Install-Module PSScriptAnalyzer -RequiredVersion $env:PSSCRIPTANALYZER_VERSION "
                    ),
                },
                job="macos",
            ),
        )
        self.assertEqual([], pinned_tool_problems(workflow, "macos"))
        self.assertEqual([], mypy_cache_problems(workflow, "macos"))
        self.assertEqual([], image_module_problems(workflow, "macos"))

    def test_deployable_workflow_installs_the_runtime_versions_the_readme_lists_for_the_fresh_runner(self) -> None:
        workflow = (REPOSITORY_ROOT / ".github/workflows/deployable.yml").read_text(encoding="utf-8")
        readme = (REPOSITORY_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertEqual([], deployable_runtime_problems(workflow, readme))
