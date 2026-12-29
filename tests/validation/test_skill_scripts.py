"""Fixture tests for tests/validation/skill_scripts.py.

Each policy fails on a violating input and passes on a conforming one. The console policy's entry points are also
run as written, each with its main failing, to show the runner each block starts with keeps the FAILED-line promise.
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import command_wrappers
import skill_scripts
from bash_syntax import simple_commands
from call_tables import EVENT_LOOP
from command_wrappers import UNREAD_PROGRAM
from skill_scripts import (
    CLIENT_CLASSES,
    COMMAND_RUNNERS,
    CommandReader,
    _parameter_awk_programs,
    client_command_problems,
    command_reader,
    console_entry_points,
    console_setup_problems,
    gh_filter_problems,
    main_blocks,
    optional_tool_placement_problems,
    print_choke_point_problems,
    reading_words,
    script_contract_problems,
    secret_named_function_problems,
    shell_commands,
    skill_client_classes,
    skill_command_problems,
    temporary_folder_problems,
)
from validation_support import REPOSITORY_ROOT, write_fixture_tree

from deployer import platform_support


def mark_skills(root: Path) -> Path:
    """Give each skills/<name> folder with a scripts/ directory the SKILL.md that makes it a skill, and return root."""
    for scripts in (root / "skills").glob("*/scripts"):
        (scripts.parent / "SKILL.md").write_text(f"# {scripts.parent.name}\n", encoding="utf-8")
    return root


COMMANDS_DOC = '"Commands skills may run" in docs/adding-a-skill.md'


def unreadable(path: str, line: int, description: str) -> str:
    """The finding the command policies report for a command whose program they cannot read."""
    return (
        f"{path}:{line} cannot read {description}; name the program with a literal or a lookup, or state why in "
        f"COMMANDS_ALLOWED; see {COMMANDS_DOC}"
    )


class SkillScriptsFixtures(unittest.TestCase):
    def test_client_command_policy_reads_f_string_prefixes_through_runners_and_bound_names(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "skills/alpha/SKILL.md": "# alpha\n",
                    "skills/alpha/scripts/tool.py": "import subprocess as sp\n"
                    "from subprocess import check_output\n"
                    "from bounded_process import run_bounded\n"
                    "runner = sp.run\n"
                    "alias = runner\n"
                    'alias(f"gh api {endpoint}", check=True, timeout=30)\n'
                    'check_output(args=f"git log {revision}")\n'
                    'COMMAND = f"gh auth {action}"\n'
                    "sp.Popen(COMMAND)\n"
                    'run_bounded([f"git {suffix}", "status"], 5)\n'
                    'sp.call((f"gh {suffix}", "api"))\n'
                    'sp.check_call(f"git status " + revision)\n'
                    'BASE = [f"gh api {endpoint}"]\n'
                    "sp.run([*BASE])\n"
                    'sp.run(f"git status")\n'
                    'sp.run(f"echo {message} gh")\n'
                    'print(f"gh api {endpoint}")\n',
                },
            )
            doc = '"Script results" in docs/adding-a-skill.md'
            git = (
                "run it through ejryan89-skill-core's git_client.py's GitClient, which bounds it and turns prompts off"
            )
            gh = (
                "run it through ejryan89-skill-core's github_client.py's GitHubClient, which bounds it and turns "
                "prompts off"
            )
            self.assertEqual(
                [
                    f"skills/alpha/scripts/tool.py:{line} runs {command} itself; {client}; see {doc}"
                    for line, command, client in (
                        (6, "gh", gh),
                        (7, "git", git),
                        (8, "gh", gh),
                        (10, "git", git),
                        (11, "gh", gh),
                        (12, "git", git),
                        (13, "gh", gh),
                        (15, "git", git),
                    )
                ],
                client_command_problems(root),
            )

    def test_skill_command_policy_reads_f_string_prefixes_and_honors_declared_and_standard_tools(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            script = root / "skills" / "alpha" / "scripts" / "tool.py"
            write_fixture_tree(
                root,
                {
                    "deploy-meta/alpha.json": "{}",
                    "skills/alpha/SKILL.md": "# alpha\n",
                    "skills/alpha/scripts/tool.py": "import subprocess\n"
                    "runner = subprocess.run\n"
                    'runner(f"gh api {endpoint}")\n'
                    'COMMAND = f"copilot {arguments}"\n'
                    "runner(args=COMMAND)\n"
                    'runner([f"jq {filter}", filename])\n'
                    'runner(f"git status {path}")\n'
                    'runner(f"python {script}")\n'
                    'runner(f"echo {message} yq")\n'
                    'print(f"rg {pattern}")\n',
                },
            )
            doc = '"Commands skills may run" in docs/adding-a-skill.md'
            self.assertEqual(
                [
                    "skill alpha runs copilot without declaring it in tools",
                    "skill alpha runs gh without declaring it in tools",
                    f"skill alpha runs jq, which a standard install lacks; see {doc}",
                ],
                skill_command_problems(root, {"copilot", "gh"}, {"git", "python"}),
            )
            (root / "deploy-meta" / "alpha.json").write_text(
                json.dumps({"tools": ["gh"], "optional_tools": ["copilot"]}), encoding="utf-8"
            )
            script.write_text(script.read_text(encoding="utf-8").replace("jq ", "python "), encoding="utf-8")
            self.assertEqual([], skill_command_problems(root, {"copilot", "gh"}, {"git", "python"}))
            (root / "deploy-meta" / "alpha.json").unlink()
            self.assertEqual(
                ["no deploy-meta file was read, so the skill command policy could not judge anything"],
                skill_command_problems(root, {"copilot", "gh"}, {"git", "python"}),
            )

    def test_command_policies_read_format_join_and_split_commands_and_report_one_without_a_program(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deploy-meta/alpha.json": "{}",
                    "skills/alpha/SKILL.md": "# alpha\n",
                    "skills/alpha/scripts/tool.py": "import shlex\n"
                    "import subprocess\n"
                    'subprocess.run("gh api %s" % endpoint)\n'  # 3
                    'subprocess.run("gh api {}".format(endpoint))\n'  # 4
                    'TEMPLATE = "git log {revision}"\n'  # 5
                    "subprocess.run(TEMPLATE.format(revision=revision), shell=True)\n"
                    'subprocess.run(" ".join(("gh", "auth", "status")), shell=True)\n'  # 7
                    'subprocess.run(shlex.split("git status --short"))\n'  # 8
                    'subprocess.run(shlex.join(("jq", ".")), shell=True)\n'  # 9
                    'subprocess.run("%s api" % program)\n'  # 10
                    'subprocess.run("{} api".format(program))\n'  # 11
                    'subprocess.run(" ".join(parts))\n',  # 12
                },
            )
            unread = [
                unreadable("skills/alpha/scripts/tool.py", line, description)
                for line, description in (
                    (10, "%-format command without a literal program prefix"),
                    (11, ".format() command without a literal program prefix"),
                    (12, "the program in `parts`, which the module binds to nothing it reads"),
                )
            ]
            doc = '"Script results" in docs/adding-a-skill.md'
            git = (
                "run it through ejryan89-skill-core's git_client.py's GitClient, which bounds it and turns prompts off"
            )
            gh = (
                "run it through ejryan89-skill-core's github_client.py's GitHubClient, which bounds it and turns "
                "prompts off"
            )
            self.assertEqual(
                [
                    *unread,
                    *(
                        f"skills/alpha/scripts/tool.py:{line} runs {command} itself; {client}; see {doc}"
                        for line, command, client in (
                            (3, "gh", gh),
                            (4, "gh", gh),
                            (5, "git", git),
                            (7, "gh", gh),
                            (8, "git", git),
                        )
                    ),
                ],
                client_command_problems(root),
            )
            self.assertEqual(
                [
                    *unread,
                    "skill alpha runs gh without declaring it in tools",
                    f"skill alpha runs jq, which a standard install lacks; see {COMMANDS_DOC}",
                ],
                skill_command_problems(root, {"gh"}, {"git", "python"}),
            )

    def test_command_policies_follow_a_parameter_to_the_calls_that_pass_it(self) -> None:
        script = (
            "import subprocess\n"
            "from bounded_process import streaming\n"
            "def _run(command):\n"
            "    return subprocess.run(command, check=False)\n"
            '_run(["yq", "."])\n'
            '_run(command=["rg", "x"])\n'
            'def _probe(path, arguments=("-v",)):\n'
            "    with streaming([path, *arguments]) as running:\n"
            "        return running\n"
            "def probe_tool(path):\n"  # 10: the pdf_tool shape, whose callers are in other modules
            "    return _probe(path)\n"
            "def checked(program):\n"  # 12: a public function another module may call too
            '    return subprocess.run([program, "--version"])\n'
            'checked("perl")\n'
            "def handed(command):\n"  # 15: a function handed on, so not every call is in view
            "    subprocess.run(command)\n"
            "RUNNERS = [handed]\n"
            'handed(["ruby"])\n'
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deploy-meta/alpha.json": "{}",
                    "skills/alpha/SKILL.md": "# alpha\n",
                    "skills/alpha/scripts/tool.py": script,
                },
            )
            unread = [
                unreadable("skills/alpha/scripts/tool.py", line, f"the program in parameter {name}, {reason}")
                for line, name, reason in (
                    (10, "path", "which no call in this module passes"),
                    (12, "program", "which other modules may pass"),
                    (15, "command", "whose function is passed on"),
                )
            ]
            self.assertEqual(unread, client_command_problems(root))
            self.assertEqual(
                [
                    *unread,
                    *(
                        f"skill alpha runs {name}, which a standard install lacks; see {COMMANDS_DOC}"
                        for name in ("perl", "rg", "ruby", "yq")
                    ),
                ],
                skill_command_problems(root, {"gh"}, {"git", "python"}),
            )

    def test_command_policies_hold_commands_allowed_to_its_shape_and_to_what_it_excuses(self) -> None:
        script = (
            "import subprocess\n"
            "def probe_tool(path):\n"
            '    return subprocess.run([path, "-v"])\n'
            "def checked(program):\n"
            "    return subprocess.run(program)\n"
        )
        for allowance, expected in (
            # Each function the module states a reason for passes, and a stated function that starts no unread
            # command is reported, so an allowance cannot outlive the code it excuses.
            (
                '{"probe_tool": "runs the tool its caller found", "stale": "no longer needed"}',
                [
                    unreadable(
                        "skills/alpha/scripts/tool.py",
                        4,
                        "the program in parameter program, which no call in this module passes",
                    ),
                    "skills/alpha/scripts/tool.py: COMMANDS_ALLOWED allows stale, which starts no command whose "
                    "program is unread",
                ],
            ),
            # A reason that says nothing, or an allowance that is not a literal dictionary, sanctions nothing.
            (
                '{"probe_tool": " "}',
                [
                    "skills/alpha/scripts/tool.py: COMMANDS_ALLOWED must map each scope to the reason its program "
                    "is unread",
                    unreadable(
                        "skills/alpha/scripts/tool.py",
                        2,
                        "the program in parameter path, which no call in this module passes",
                    ),
                    unreadable(
                        "skills/alpha/scripts/tool.py",
                        4,
                        "the program in parameter program, which no call in this module passes",
                    ),
                ],
            ),
        ):
            with self.subTest(allowance=allowance), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                write_fixture_tree(
                    root,
                    {
                        "deploy-meta/alpha.json": "{}",
                        "skills/alpha/SKILL.md": "# alpha\n",
                        "skills/alpha/scripts/tool.py": f"{script}COMMANDS_ALLOWED = {allowance}\n",
                    },
                )
                self.assertEqual(expected, client_command_problems(root))
                self.assertEqual(expected, skill_command_problems(root, {"gh"}, {"git", "python"}))

    def test_command_policies_read_a_runner_the_table_names_at_its_callers_instead(self) -> None:
        # bounded_process.run_bounded is a COMMAND_RUNNERS entry, so its command parameter is read where each caller
        # passes it; the same parameter in another module, or another function of the module, is unread.
        runner = "import subprocess\ndef run_bounded(command, timeout):\n    return subprocess.Popen(command)\n"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "skills/alpha/SKILL.md": "# alpha\n",
                    "skills/alpha/scripts/bounded_process.py": f"{runner}def other(command):\n"
                    "    return subprocess.Popen(command)\n",
                    "skills/alpha/scripts/elsewhere.py": runner,
                },
            )
            self.assertEqual(
                [
                    unreadable(
                        "skills/alpha/scripts/bounded_process.py",
                        4,
                        "the program in parameter command, which no call in this module passes",
                    ),
                    unreadable(
                        "skills/alpha/scripts/elsewhere.py",
                        2,
                        "the program in parameter command, which no call in this module passes",
                    ),
                ],
                client_command_problems(root),
            )

    def test_command_policies_read_os_exec_and_spawn_through_aliases_and_keywords(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deploy-meta/alpha.json": "{}",
                    "skills/alpha/SKILL.md": "# alpha\n",
                    "skills/alpha/scripts/tool.py": "import os\n"
                    "import os as system\n"
                    "from os import execvp as replace, spawnv\n"
                    'os.execv("git", ["status"])\n'  # 4
                    'system.execlp("gh", "gh", "api")\n'  # 5
                    'replace(file="git", args=["log"])\n'  # 6
                    'spawnv(os.P_WAIT, "gh", ["api"])\n'  # 7
                    'system.spawnlp(mode, file="git")\n'  # 8
                    'os.posix_spawn("gh", ["api"], {})\n'  # 9
                    "os.execvp(program, [program])\n"  # 10
                    'system.spawnve(mode, "jq", ["."], {})\n',  # 11
                },
            )
            doc = '"Script results" in docs/adding-a-skill.md'
            git = (
                "run it through ejryan89-skill-core's git_client.py's GitClient, which bounds it and turns prompts off"
            )
            gh = (
                "run it through ejryan89-skill-core's github_client.py's GitHubClient, which bounds it and turns "
                "prompts off"
            )
            unread = unreadable(
                "skills/alpha/scripts/tool.py",
                10,
                "the program in `program`, which the module binds to nothing it reads",
            )
            self.assertEqual(
                [
                    unread,
                    *(
                        f"skills/alpha/scripts/tool.py:{line} runs {command} itself; {client}; see {doc}"
                        for line, command, client in (
                            (4, "git", git),
                            (5, "gh", gh),
                            (6, "git", git),
                            (7, "gh", gh),
                            (8, "git", git),
                            (9, "gh", gh),
                        )
                    ),
                ],
                client_command_problems(root),
            )
            self.assertEqual(
                [
                    unread,
                    "skill alpha runs gh without declaring it in tools",
                    f"skill alpha runs jq, which a standard install lacks; see {COMMANDS_DOC}",
                ],
                skill_command_problems(root, {"gh"}, {"git", "python"}),
            )

    def test_command_policies_read_each_other_way_a_program_reaches_a_runner(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deploy-meta/alpha.json": "{}",
                    "skills/alpha/SKILL.md": "# alpha\n",
                    "skills/alpha/scripts/tool.py": "import subprocess\n"
                    "import sys\n"
                    'subprocess.run([sys.executable, "-B", "x.py"])\n'  # the interpreter is python
                    'subprocess.run(["status"], executable="perl")\n'  # executable= replaces the program
                    'COMMANDS = (["node", "x"], ["ruby", "y"])\n'
                    "for command in COMMANDS:\n"
                    "    subprocess.run(command)\n"
                    'subprocess.run(["rg", "x"] if flag else ["jq", "y"])\n'
                    "class Runner:\n"
                    "    def __init__(self):\n"
                    '        self.program = "yq"\n'
                    "    def go(self):\n"
                    '        subprocess.run([self.program, "api"])\n'
                    "subprocess.run(**options)\n"  # 14
                    "later = []\n"  # 15: filled in by a call the reader does not follow
                    'later.append("git")\n'
                    "subprocess.run(later)\n"
                    "subprocess.run(sys.argv[1:])\n"  # 18
                    'with open("x") as handle:\n'
                    "    subprocess.run(handle)\n",  # 20
                },
            )
            path = "skills/alpha/scripts/tool.py"
            self.assertEqual(
                [
                    unreadable(path, 14, "the program in `subprocess.run(**options)`, which unpacks its arguments"),
                    unreadable(path, 15, "the program in `[]`, which the module fills in elsewhere"),
                    unreadable(path, 18, "the program in `sys.argv[1:]`"),
                    unreadable(path, 20, "the program in `handle`, which the module binds to nothing it reads"),
                    *(
                        f"skill alpha runs {name}, which a standard install lacks; see {COMMANDS_DOC}"
                        # sys.executable is the platform's Python command.
                        for name in (
                            "jq",
                            "node",
                            "perl",
                            "python" if platform_support.WINDOWS else "python3",
                            "rg",
                            "ruby",
                            "yq",
                        )
                    ),
                ],
                skill_command_problems(root, {"gh"}, {"git"}),
            )

    def test_command_policies_read_a_literal_path_by_its_base_name_or_report_one_they_cannot(self) -> None:
        windows = "C:\\Tools\\yq.exe"
        spaced = "C:\\Program Files\\Tool\\tool.exe"
        argued = "/usr/bin/perl -e 1"
        script = (
            "import subprocess\n"
            'subprocess.run(["/usr/bin/ruby", "-e", "1"])\n'  # absolute
            'subprocess.run(["./custom-tool"])\n'  # relative
            f"subprocess.run({windows!r})\n"  # Windows-style, with its .exe suffix
            'subprocess.run(["../bin/jq.EXE", "."])\n'
            "def spaced():\n"
            f"    subprocess.run([{spaced!r}])\n"  # 7: a space may be part of the path or start its arguments
            "def argued():\n"
            f"    subprocess.run({argued!r}, shell=True)\n"  # 9
            "def directory():\n"
            '    subprocess.run(["/usr/local/bin/"])\n'  # 11
            "def empty():\n"
            '    subprocess.run([""])\n'  # 13
        )
        path = "skills/alpha/scripts/tool.py"
        unread = [
            unreadable(path, 7, f"the program in `{spaced!r}`, a path that a space may be part of"),
            unreadable(path, 9, f"the program in `{argued!r}`, a path that a space may be part of"),
            unreadable(path, 11, "the program in `'/usr/local/bin/'`, a path that names none"),
            unreadable(path, 13, "the program in `''`, which names none"),
        ]
        reasons = {
            "spaced": "runs the tool its installer placed",
            "argued": "runs perl by its path",
            "directory": "runs what the folder holds",
            "empty": "runs what its caller fills in",
        }
        sanction = f"COMMANDS_ALLOWED = {reasons!r}\n"
        tools = ["custom-tool", "jq", "ruby", "yq"]
        for allowance, declared, expected in (
            # Unsanctioned, each unread path is reported and each path read by its base name is an undeclared tool.
            (
                "",
                [],
                [
                    *unread,
                    *(f"skill alpha runs {name} without declaring it in tools" for name in tools),
                ],
            ),
            # Declared tools and a stated reason for each unread path pass.
            (sanction, tools, []),
        ):
            with self.subTest(allowance=allowance), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                write_fixture_tree(
                    root,
                    {
                        "deploy-meta/alpha.json": json.dumps({"tools": declared}),
                        "skills/alpha/SKILL.md": "# alpha\n",
                        "skills/alpha/scripts/tool.py": script + allowance,
                    },
                )
                self.assertEqual(expected, skill_command_problems(root, {"gh", *tools}, {"git", "python"}))
                self.assertEqual(expected[: len(unread)] if not allowance else [], client_command_problems(root))

    def test_command_policies_report_a_runner_handed_on_as_a_value_or_taken_by_getattr(self) -> None:
        script = (
            "import functools\n"
            "import os\n"
            "import subprocess\n"
            "import threading\n"
            "from subprocess import run\n"
            "def partial():\n"
            '    return functools.partial(subprocess.run, ["git"])\n'  # 7
            "def named():\n"
            '    return getattr(subprocess, "run")(["git"])\n'  # 9
            "def dynamic(name):\n"
            "    return getattr(os, name)\n"  # 11
            'RUNNERS = {"run": subprocess.run}\n'  # 12
            "def mapped(commands):\n"
            "    return list(map(run, commands))\n"  # 14
            "def threaded():\n"
            '    return threading.Thread(target=subprocess.Popen, args=(["git"],))\n'  # 16
            "def rebound(flag):\n"
            "    start = subprocess.call\n"
            "    if flag:\n"
            "        start = subprocess.check_call\n"
            "    return threading.Thread(target=start)\n"  # 21: a name bound twice still names a runner
            # A class used as a type, a getattr of what starts nothing, and a call through an alias start nothing
            # unread.
            "def typed(process: subprocess.Popen[bytes]) -> subprocess.Popen[bytes]:\n"
            '    return process if isinstance(process, subprocess.Popen) else getattr(subprocess, "DEVNULL")\n'
            "def called():\n"
            "    start = subprocess.run\n"
            '    return start(["git", "status"])\n'
        )
        path = "skills/alpha/scripts/tool.py"
        handed = "which the module hands on as a value"
        expected = [
            unreadable(path, 7, f"the program `subprocess.run` runs, {handed}"),
            unreadable(path, 9, "the program `getattr(subprocess, 'run')` runs, which a lookup by name takes"),
            unreadable(path, 11, "the program `getattr(os, name)` runs, which a lookup by name takes"),
            unreadable(path, 12, f"the program `subprocess.run` runs, {handed}"),
            unreadable(path, 14, f"the program `run` runs, {handed}"),
            unreadable(path, 16, f"the program `subprocess.Popen` runs, {handed}"),
            unreadable(path, 21, f"the program `start` runs, {handed}"),
        ]
        reader = CommandReader(ast.parse(script))
        self.assertEqual(expected, reader.problems(path))
        self.assertEqual({"git"}, reader.commands(set()))
        scopes = ("partial", "named", "dynamic", "RUNNERS", "mapped", "threaded", "rebound")
        sanctioned = f"{script}COMMANDS_ALLOWED = {dict.fromkeys(scopes, 'starts what its caller gives it')!r}\n"
        self.assertEqual([], CommandReader(ast.parse(sanctioned)).problems(path))
        # A module that only hands a runner on starts a process all the same.
        self.assertTrue(CommandReader(ast.parse("import subprocess\nRUNNERS = [subprocess.run]\n")).starts_process())

    def test_command_policies_report_a_runner_taken_by_either_spelling_of_getattr(self) -> None:
        script = (
            "import builtins\n"
            "import os\n"
            "import subprocess\n"
            "from builtins import getattr as lookup\n"
            "def named():\n"
            '    return builtins.getattr(subprocess, "run")(["git"])\n'  # 6
            "def aliased():\n"
            '    return lookup(subprocess, "Popen")\n'  # 8
            "def dynamic(name):\n"
            "    return builtins.getattr(os, name)\n"  # 10
            # A lookup of what starts nothing, and a getattr given no name, are no runner.
            "def constant():\n"
            '    return builtins.getattr(subprocess, "DEVNULL")\n'
            "def unnamed():\n"
            "    return getattr(subprocess)\n"
        )
        path = "skills/alpha/scripts/tool.py"
        self.assertEqual(
            [
                unreadable(
                    path, 6, "the program `builtins.getattr(subprocess, 'run')` runs, which a lookup by name takes"
                ),
                unreadable(path, 8, "the program `lookup(subprocess, 'Popen')` runs, which a lookup by name takes"),
                unreadable(path, 10, "the program `builtins.getattr(os, name)` runs, which a lookup by name takes"),
            ],
            CommandReader(ast.parse(script)).problems(path),
        )
        self.assertFalse(
            CommandReader(ast.parse("import subprocess\ndef f(p: subprocess.Popen[str]): ...\n")).starts_process()
        )

    def test_command_policies_report_a_runner_taken_by_every_lookup_by_name(self) -> None:
        # Each form of the one catalogue of lookups by name, given the runner's name and given a computed one.
        script = (
            "import builtins\n"
            "import inspect\n"
            "import operator\n"
            "import os\n"
            "import subprocess\n"
            "def named(name):\n"
            '    inspect.getattr_static(subprocess, "run")(["git"])\n'  # 7
            '    object.__getattribute__(subprocess, "run")(["git"])\n'  # 8
            '    builtins.object.__getattribute__(subprocess, "Popen")\n'  # 9
            '    subprocess.__getattribute__("call")\n'  # 10
            '    operator.attrgetter("run")(subprocess)(["git"])\n'  # 11
            '    operator.attrgetter("DEVNULL", "run")(subprocess)\n'  # 12
            '    vars(subprocess)["run"](["git"])\n'  # 13
            '    subprocess.__dict__["run"](["git"])\n'  # 14
            '    inspect.getattr_static(subprocess, attr="run")\n'  # 15
            "    inspect.getattr_static(os, name)\n"  # 16
            "    operator.attrgetter(name)(subprocess)\n"  # 17
            "    vars(os)[name]\n"  # 18
            # A lookup of what starts nothing, on a module with no runner, or given no object, takes no runner.
            '    inspect.getattr_static(subprocess, "DEVNULL")\n'
            '    vars(subprocess)["PIPE"]\n'
            '    subprocess.__dict__["STDOUT"]\n'
            '    operator.attrgetter("DEVNULL")(subprocess)\n'
            "    vars(builtins)[name]\n"
            "    operator.attrgetter(name)()\n"
            "    vars()[name]\n"
        )
        path = "skills/alpha/scripts/tool.py"

        def taken(line: int, text: str) -> str:
            return unreadable(path, line, f"the program `{text}` runs, which a lookup by name takes")

        self.assertEqual(
            [
                taken(7, "inspect.getattr_static(subprocess, 'run')"),
                taken(8, "object.__getattribute__(subprocess, 'run')"),
                taken(9, "builtins.object.__getattribute__(subprocess, 'Popen')"),
                taken(10, "subprocess.__getattribute__('call')"),
                taken(11, "operator.attrgetter('run')(subprocess)"),
                taken(12, "operator.attrgetter('DEVNULL', 'run')(subprocess)"),
                taken(13, "vars(subprocess)['run']"),
                taken(14, "subprocess.__dict__['run']"),
                taken(15, "inspect.getattr_static(subprocess, attr='run')"),
                taken(16, "inspect.getattr_static(os, name)"),
                taken(17, "operator.attrgetter(name)(subprocess)"),
                taken(18, "vars(os)[name]"),
            ],
            CommandReader(ast.parse(script)).problems(path),
        )

    def test_a_lookup_by_name_takes_a_runner_only_where_its_module_and_name_may_give_one(self) -> None:
        script = (
            "import builtins\n"
            "import importlib\n"
            "import operator\n"
            "import os\n"
            "import subprocess\n"
            "def taken(name):\n"
            '    builtins.vars(subprocess)["run"](["git"])\n'  # 7
            # A dotted path on a module looked up by a computed name starts at a runner's name.
            '    operator.attrgetter("run.__call__")(importlib.import_module(name))\n'  # 8
            # A runner's attribute name on a module with no runner, a module looked up by a computed name given
            # what is no runner's name, and a receiver that reaches no name take no runner.
            "def quiet(name, make):\n"
            '    vars(os)["run"]\n'
            '    getattr(importlib.import_module(name), "DEVNULL")\n'
            '    operator.attrgetter("DEVNULL.run")(importlib.import_module(name))\n'
            '    getattr(make(), "run")\n'
            "    getattr(make(), name)\n"
        )
        path = "skills/alpha/scripts/tool.py"
        self.assertEqual(
            [
                unreadable(
                    path, 7, "the program `builtins.vars(subprocess)['run']` runs, which a lookup by name takes"
                ),
                unreadable(
                    path,
                    8,
                    "the program `operator.attrgetter('run.__call__')(importlib.import_module(name))` runs, which a "
                    "lookup by name takes",
                ),
            ],
            CommandReader(ast.parse(script)).problems(path),
        )

    def test_command_policies_report_a_runner_in_a_collection_indexed_where_it_is_written(self) -> None:
        script = (
            "import os\n"
            "import subprocess\n"
            "def mapping():\n"
            '    return {"run": subprocess.run}["run"](["ruby"])\n'  # 4
            "def pair():\n"
            '    return (subprocess.run, os.system)[0](["ruby"])\n'  # 6
            # A subscripted generic outside an annotation, an annotation, and an isinstance check start nothing.
            "GENERIC = subprocess.Popen[bytes]\n"
            "def typed(process: subprocess.Popen[bytes]) -> bool:\n"
            "    return isinstance(process, subprocess.Popen)\n"
        )
        path = "skills/alpha/scripts/tool.py"
        handed = "which the module hands on as a value"
        reader = CommandReader(ast.parse(script))
        self.assertEqual(
            [
                unreadable(path, 4, f"the program `subprocess.run` runs, {handed}"),
                unreadable(path, 6, f"the program `os.system` runs, {handed}"),
                unreadable(path, 6, f"the program `subprocess.run` runs, {handed}"),
            ],
            reader.problems(path),
        )
        types_only = "GENERIC = subprocess.Popen[bytes]\ndef typed(process: subprocess.Popen[bytes]) -> bool:\n"
        typed = f"import subprocess\n{types_only}    return isinstance(process, subprocess.Popen)\n"
        self.assertFalse(CommandReader(ast.parse(typed)).starts_process())
        self.assertEqual([], CommandReader(ast.parse(typed)).problems(path))
        # A type statement and a type parameter bind a name to nothing the reader reads.
        script = (
            "import subprocess\n"
            'COMMAND = ["ruby", "x"]\n'
            "type COMMAND = list[str]\n"
            "subprocess.run(COMMAND)\n"  # 4
            'PROGRAM = ["ruby", "y"]\n'
            "def run[PROGRAM]():\n"
            "    subprocess.run(PROGRAM)\n"  # 7
            "class Runner[*PROGRAM]:\n"
            "    subprocess.run(PROGRAM)\n"  # 9
            "def specified[**PROGRAM]():\n"
            "    subprocess.run(PROGRAM)\n"  # 11
            # A type statement's value and a type parameter's bound use a runner as a type, which starts nothing.
            "type Started = subprocess.Popen\n"
            "def typed[P: subprocess.Popen](process: P) -> Started:\n"
            "    return process\n"
        )
        self.assertEqual(
            [
                unreadable(path, line, f"the program in `{name}`, which the module binds to nothing it reads")
                for line, name in ((4, "COMMAND"), (7, "PROGRAM"), (9, "PROGRAM"), (11, "PROGRAM"))
            ],
            CommandReader(ast.parse(script)).problems(path),
        )

    def test_command_policies_read_a_runner_from_a_module_looked_up_by_name(self) -> None:
        computed = (
            "import importlib\n"
            "import sys\n"
            "def by_name(name):\n"
            "    importlib.import_module(name).run(['ruby'])\n"  # 4
            "    getattr(sys.modules[name], 'run')(['ruby'])\n"  # 5
            "    getattr(__import__(name), name)\n"  # 6
        )
        reader = CommandReader(ast.parse(computed))
        self.assertTrue(reader.starts_process())
        self.assertEqual(
            [
                unreadable(
                    "tool.py",
                    4,
                    "the program `importlib.import_module(name).run` runs, from a module looked up by a computed name",
                ),
                unreadable(
                    "tool.py", 5, "the program `getattr(sys.modules[name], 'run')` runs, which a lookup by name takes"
                ),
                unreadable(
                    "tool.py", 6, "the program `getattr(__import__(name), name)` runs, which a lookup by name takes"
                ),
            ],
            reader.problems("tool.py"),
        )
        # A module looked up by name whose attribute starts nothing, or one that is no runner's module, is read alike.
        quiet = (
            "import importlib\n"
            "import sys\n"
            "def f(name):\n"
            "    importlib.import_module('subprocess').DEVNULL\n"
            "    sys.modules['json'].run\n"
            "    importlib.import_module(name).loads('{}')\n"
        )
        self.assertFalse(CommandReader(ast.parse(quiet)).starts_process())
        self.assertEqual([], CommandReader(ast.parse(quiet)).problems("tool.py"))

    def test_command_reader_is_built_once_per_content_and_again_when_a_file_changes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deploy-meta/core.json": json.dumps({"tools": ["gh"], "selectable": False}),
                    "deploy-meta/alpha.json": json.dumps({"tools": ["gh"], "skill_deps": ["core"]}),
                    "deploy-meta/beta.json": json.dumps({"tools": ["gh"], "skill_deps": ["core"]}),
                    "skills/core/SKILL.md": "# core\n",
                    "skills/core/scripts/github.py": 'import subprocess\nsubprocess.run(["gh", "api"])\n',
                    "skills/alpha/SKILL.md": "# alpha\n",
                    "skills/alpha/scripts/run.py": "import github\n",
                    "skills/beta/SKILL.md": "# beta\n",
                    "skills/beta/scripts/run.py": "import github  # beta\n",
                },
            )
            skill_scripts._read_commands.cache_clear()
            with mock.patch.object(
                skill_scripts.CommandReader, "__init__", autospec=True, side_effect=skill_scripts.CommandReader.__init__
            ) as built:
                # The policies read core's github.py for each skill that reaches it, and the client policy reads every
                # script again, yet each content is read once in the run.
                self.assertEqual([], skill_command_problems(root, {"copilot", "gh"}, {"git", platform_support.PYTHON}))
                client_command_problems(root)
                self.assertEqual(3, built.call_count)
                github = root / "skills" / "core" / "scripts" / "github.py"
                github.write_text('import subprocess\nsubprocess.run(["copilot", "api"])\n', encoding="utf-8")
                self.assertEqual(
                    [
                        "skill alpha runs copilot through skills/core/scripts/github.py without declaring it in tools",
                        "skill alpha declares tool gh but never runs it",
                        "skill beta runs copilot through skills/core/scripts/github.py without declaring it in tools",
                        "skill beta declares tool gh but never runs it",
                        "skill core runs copilot without declaring it in tools",
                        "skill core declares tool gh but never runs it",
                    ],
                    skill_command_problems(root, {"copilot", "gh"}, {"git", "python"}),
                )
                self.assertEqual(4, built.call_count)

    def test_client_command_policy_resolves_assigned_runners_and_lookups_in_each_scope(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "skills/alpha/SKILL.md": "# alpha\n",
                    "skills/alpha/scripts/tool.py": "import subprocess as sp\n"
                    "import shutil\n"
                    "from bounded_process import run_bounded\n"
                    "run = sp.run\n"
                    "alias = run\n"
                    'alias("git status")\n'
                    "def first():\n"
                    "    run = sp.check_output\n"
                    '    run("gh auth status")\n'
                    "def second():\n"
                    "    run = run_bounded\n"
                    "    lookup = shutil.which\n"
                    '    command = lookup("git")\n'
                    "    run(command, 5)\n",
                },
            )
            doc = '"Script results" in docs/adding-a-skill.md'
            git = (
                "run it through ejryan89-skill-core's git_client.py's GitClient, which bounds it and turns prompts off"
            )
            gh = (
                "run it through ejryan89-skill-core's github_client.py's GitHubClient, which bounds it and turns "
                "prompts off"
            )
            self.assertEqual(
                [
                    f"skills/alpha/scripts/tool.py:6 runs git itself; {git}; see {doc}",
                    f"skills/alpha/scripts/tool.py:9 runs gh itself; {gh}; see {doc}",
                    f"skills/alpha/scripts/tool.py:13 runs git itself; {git}; see {doc}",
                ],
                client_command_problems(root),
            )

    def test_command_reader_reports_a_runner_bound_to_several_callables_by_a_loop(self) -> None:
        reader = CommandReader(
            ast.parse('import os, subprocess\nfor runner in (subprocess.run, os.system):\n    runner("git status")\n')
        )
        self.assertEqual(
            ["tool.py:3 cannot resolve callable alias runner; use a single binding to a known callable"],
            reader.problems("tool.py"),
        )

    def test_command_policies_report_ambiguous_assigned_runners(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deploy-meta/alpha.json": "{}",
                    "skills/alpha/SKILL.md": "# alpha\n",
                    "skills/alpha/scripts/tool.py": "import subprocess\n"
                    "runner = subprocess.run\n"
                    "runner = None\n"
                    'runner("git status")\n',
                },
            )
            expected = [
                "skills/alpha/scripts/tool.py:4 cannot resolve callable alias runner; "
                "use a single binding to a known callable"
            ]
            self.assertEqual(expected, client_command_problems(root))
            self.assertEqual(expected, skill_command_problems(root, set(), {"git"}))

    def test_skill_command_policy_resolves_assigned_runners_clients_and_lookups(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deploy-meta/alpha.json": "{}",
                    "skills/alpha/SKILL.md": "# alpha\n",
                    "skills/alpha/scripts/tool.py": "import subprocess\n"
                    "from github_client import GitHubClient\n"
                    "import shutil\n"
                    "runner = subprocess.run\n"
                    'runner("jq .")\n'
                    "client = GitHubClient\n"
                    "client()\n"
                    "lookup = shutil.which\n"
                    'lookup("copilot")\n',
                },
            )
            doc = '"Commands skills may run" in docs/adding-a-skill.md'
            self.assertEqual(
                [
                    "skill alpha runs copilot without declaring it in tools",
                    "skill alpha runs gh without declaring it in tools",
                    f"skill alpha runs jq, which a standard install lacks; see {doc}",
                ],
                skill_command_problems(root, {"copilot", "gh"}, {"git"}),
            )

    def test_script_contract_policy_detects_each_breach_and_honors_a_stated_exemption(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            scripts = root / "skills" / "alpha" / "scripts"
            scripts.mkdir(parents=True)
            (scripts / "run.py").write_text(
                "import json, sys\n"
                "def main(parser, value):\n"
                "    try:\n"
                "        value()\n"
                "    except OSError as exc:\n"
                "        parser.error(str(exc))\n"
                "    print(f'FAILED {value}', file=sys.stderr)\n"
                "    print(json.dumps(value))\n"
                "    if value:\n"
                "        return 3\n"
                "    parser.error('usage before any work is fine')\n"
                "    print('FAILED on stdout is fine')\n"
                "    return 2\n"
                "if __name__ == '__main__':\n"
                "    sys.exit(4)\n",
                encoding="utf-8",
            )
            (scripts / "hook.py").write_text(
                "import json\nEXIT_CONTRACT_EXEMPT = 'A hook protocol answers in JSON'\nprint(json.dumps({}))\n",
                encoding="utf-8",
            )
            (scripts / "vague.py").write_text("EXIT_CONTRACT_EXEMPT = ' '\n", encoding="utf-8")
            (scripts / "test_run.py").write_text("import sys\nsys.exit(5)\n", encoding="utf-8")
            # An Arabic-Indic one, which int() reads as 1, and a code past the digit limit are outside the contract.
            unreadable = (chr(0x0661), "1" + "0" * 5000)
            (scripts / "tool.sh").write_text(
                'set -e\n[ -n "$1" ] || exit 3\nexit 0  # exit 6 in a comment\n'
                + "".join(f"exit {code}\n" for code in unreadable),
                encoding="utf-8",
            )
            (scripts / "test_tool.sh").write_text("exit 7\n", encoding="utf-8")
            # Bash's own words decide what an exit is: a # inside a word opens no comment, a quoted or continued code is
            # the code, and text an argument or a here-document holds runs nothing.
            (scripts / "words.sh").write_text(
                '[ "$#" -ge 2 ] || exit 64\necho "#"; exit 3\nexit "4"\ncommand exit 5\nexit \\\n  6\n'
                'echo "would exit 7 now"\ncat <<\'TEXT\'\nthen exit 8 here\nTEXT\nexit "$CODE"\n',
                encoding="utf-8",
                newline="\n",
            )
            (scripts / "unread.sh").write_text("if then\n  exit 3\n", encoding="utf-8")
            doc = '"Script results" in docs/adding-a-skill.md'
            self.assertEqual(
                [
                    f"skills/alpha/scripts/run.py:6 reports a failure through parser.error; print FAILED <reason> and "
                    f"exit 1; see {doc}",
                    f"skills/alpha/scripts/run.py:7 prints FAILED on stderr; print it on stdout; see {doc}",
                    f"skills/alpha/scripts/run.py:8 prints JSON; print one fact per line; see {doc}",
                    f"skills/alpha/scripts/run.py:10 exits 3; scripts exit only 0, 1, or 2; see {doc}",
                    f"skills/alpha/scripts/run.py:15 exits 4; scripts exit only 0, 1, or 2; see {doc}",
                    f"skills/alpha/scripts/tool.sh:2 exits 3; scripts exit only 0, 1, or 2; see {doc}",
                    *(
                        f"skills/alpha/scripts/tool.sh:{line} exits {code}; scripts exit only 0, 1, or 2; see {doc}"
                        for line, code in enumerate(unreadable, 4)
                    ),
                    skill_scripts.refused_bash_problem("skills/alpha/scripts/unread.sh", "expected `fi`", doc),
                    "skills/alpha/scripts/vague.py: EXIT_CONTRACT_EXEMPT must be a non-empty string saying why",
                    *(
                        f"skills/alpha/scripts/words.sh:{line} exits {code}; scripts exit only 0, 1, or 2; see {doc}"
                        for line, code in ((1, 64), (2, 3), (3, 4), (4, 5), (5, 6))
                    ),
                ],
                script_contract_problems(mark_skills(root)),
            )

    def test_an_exit_contract_exemption_is_read_in_each_form_an_assignment_takes(self) -> None:
        # An annotated assignment binds the reason as a plain one does, Final or not.
        for binding in ("EXIT_CONTRACT_EXEMPT", "EXIT_CONTRACT_EXEMPT: str", "EXIT_CONTRACT_EXEMPT: Final[str]"):
            with self.subTest(binding=binding), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                hook = f"import json\n{binding} = 'A hook protocol answers in JSON'\nprint(json.dumps({{}}))\n"
                write_fixture_tree(root, {"skills/alpha/SKILL.md": "", "skills/alpha/scripts/hook.py": hook})
                self.assertEqual([], script_contract_problems(mark_skills(root)))

    def test_an_exit_contract_exemption_bound_in_any_other_form_is_no_reason(self) -> None:
        # A chained or an unpacking assignment gives the name no reason of its own, so the module names it as one
        # without a reason, never as exempt.
        for binding in ("EXIT_CONTRACT_EXEMPT = OTHER = 'why'", "EXIT_CONTRACT_EXEMPT, OTHER = 'why', ''"):
            with self.subTest(binding=binding), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                write_fixture_tree(root, {"skills/alpha/SKILL.md": "", "skills/alpha/scripts/hook.py": binding + "\n"})
                self.assertEqual(
                    ["skills/alpha/scripts/hook.py: EXIT_CONTRACT_EXEMPT must be a non-empty string saying why"],
                    script_contract_problems(mark_skills(root)),
                )

    def test_an_exit_contract_exemption_a_module_level_block_holds_exempts_nothing(self) -> None:
        # An exemption is the module's whole answer to the contract, so it is read only at the module's top, never
        # one a branch, a try, or a with may or may not bind: the module is held to the contract, as one with none.
        for block in ("if True:", "try:", "with open(__file__):"):
            handler = "except OSError:\n    pass\n" if block == "try:" else ""
            hook = f"import json\n{block}\n    EXIT_CONTRACT_EXEMPT = 'why'\n{handler}print(json.dumps({{}}))\n"
            with self.subTest(block=block), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                write_fixture_tree(root, {"skills/alpha/SKILL.md": "", "skills/alpha/scripts/hook.py": hook})
                problems = script_contract_problems(mark_skills(root))
                self.assertEqual(1, len(problems), problems)
                self.assertIn("prints JSON; print one fact per line", problems[0])

    def test_script_contract_policy_reads_system_exit_under_the_name_builtins_gives_it(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "skills/alpha/scripts/run.py": "import builtins\n"
                    "from builtins import SystemExit as Stop\n"
                    "def main(value):\n"
                    "    if value:\n"
                    "        raise builtins.SystemExit(4)\n"
                    "    raise Stop(5)\n",
                },
            )
            doc = '"Script results" in docs/adding-a-skill.md'
            self.assertEqual(
                [
                    f"skills/alpha/scripts/run.py:5 exits 4; scripts exit only 0, 1, or 2; see {doc}",
                    f"skills/alpha/scripts/run.py:6 exits 5; scripts exit only 0, 1, or 2; see {doc}",
                ],
                script_contract_problems(mark_skills(root)),
            )

    def test_script_contract_policy_reads_print_under_the_name_builtins_gives_it(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "skills/alpha/scripts/run.py": "import builtins, json, sys\n"
                    "from builtins import print as emit\n"
                    "def main():\n"
                    "    builtins.print(json.dumps({}))\n"
                    "    emit('FAILED x', file=sys.stderr)\n",
                },
            )
            doc = '"Script results" in docs/adding-a-skill.md'
            self.assertEqual(
                [
                    f"skills/alpha/scripts/run.py:4 prints JSON; print one fact per line; see {doc}",
                    f"skills/alpha/scripts/run.py:5 prints FAILED on stderr; print it on stdout; see {doc}",
                ],
                script_contract_problems(mark_skills(root)),
            )

    def test_script_contract_policy_allows_a_report_to_a_file_and_a_failed_line_on_stdout(self) -> None:
        # Writing to a file, a FAILED line on stdout, and JSON written to a file are each allowed.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "skills/alpha/scripts/run.py": "import json, sys\ndef main(handle):\n"
                    "    sys.stdout.write('FAILED x')\n    json.dump({}, handle)\n"
                    "    print(json.dumps({}), file=handle)\n    exit(1)\n"
                },
            )
            self.assertEqual([], script_contract_problems(mark_skills(root)))

    def test_print_choke_point_policy_refuses_a_stdout_line_that_may_hold_a_break(self) -> None:
        # Each print here carries a value that may hold a line break straight to stdout, in a shipped skill's script
        # and in a repository skill's alike, print passed as an argument included: into a parameter by keyword or by
        # position, passed on again or bound to another name, into another module's function, and into an attribute
        # of self that __init__ binds. A module a call imports by its stem is its own skill's, else
        # ejryan89-skill-core's, else a declared dependency's, and another skill's of the same stem is not read as it;
        # where none of those holds the stem, each module of it is read as the one imported, which fails closed.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "skills/alpha/scripts/run.py": "import sys\n"
                    "from flat_text import flat_text\n"
                    "def main(exc, line, lines, count, separator):\n"
                    "    print(f'FAILED {exc}')\n"
                    "    print(line)\n"
                    "    sys.stdout.write(line)\n"
                    "    print('KEY', line)\n"
                    "    print(f'COUNT {len(lines)} {flat_text(line)}')\n"
                    "    print('\\n'.join(lines))\n"
                    "    print('A\\nB')\n"
                    "    print(flat_text(line), sep=separator)\n"
                    "    print(f'KEY {line}', file=sys.stdout)\n"
                    "    print(f'KEY {flat_text(line)}' if count else line)\n"
                    "    sys.__stdout__.writelines(lines)\n",
                    "skills/alpha/scripts/passed.py": "from sink import report\n"
                    "class Out:\n"
                    "    def __init__(self, write):\n"
                    "        self.write = write\n"
                    "    def line(self, value):\n"
                    "        self.write(f'KEY {value}')\n"
                    "def tick(value, emit):\n"
                    "    emit(f'KEY {value}')\n"
                    "    relay(value, emit)\n"
                    "def relay(value, out):\n"
                    "    again = out\n"
                    "    again(value)\n"
                    "def main(value):\n"
                    "    tick(value, emit=print)\n"
                    "    Out(print).line(value)\n"
                    "    report(value, print)\n",
                    "skills/alpha/scripts/sink.py": "def report(value, sink):\n    sink(value)\n",
                    "skills/gamma/scripts/sink.py": "def report(value, sink):\n    sink(value)\n",
                    "skills/delta/scripts/caller.py": "from sink import report\n"
                    "def main(value):\n    report(value, print)\n",
                    "deploy-meta/delta.json": '{"skill_deps": ["epsilon"]}\n',
                    "skills/epsilon/scripts/sink.py": "def report(value, sink):\n    sink(value)\n",
                    "skills/ejryan89-skill-core/scripts/note.py": "def tell(value, out):\n    out(value)\n",
                    "skills/lambda/scripts/plain.py": "from note import tell\n"
                    "def main(value):\n    tell(value, print)\n",
                    "skills/iota/scripts/uses.py": "from note import tell\ndef main(value):\n    tell(value, print)\n",
                    "deploy-meta/iota.json": '{"skill_deps": ["kappa"]}\n',
                    "skills/kappa/scripts/note.py": "def tell(value, out):\n    out(value)\n",
                    "skills/zeta/scripts/caller.py": "from relay import pass_on\n"
                    "def main(value):\n    pass_on(value, print)\n",
                    "skills/eta/scripts/relay.py": "def pass_on(value, out):\n    out(value)\n",
                    "skills/theta/scripts/relay.py": "def pass_on(value, out):\n    out(value)\n",
                    ".claude/skills/beta/SKILL.md": "# beta\n",
                    ".claude/skills/beta/scripts/run.py": "def main(line):\n    print(f'KEY {line}')\n",
                },
            )
            refusal = (
                "prints text that may hold a line break; pass each outside value through flat_text, fact_line, or "
                'single_line, or state why in PRINT_ALLOWED; see "Script results" in docs/adding-a-skill.md'
            )
            self.assertEqual(
                [
                    f".claude/skills/beta/scripts/run.py:2 {refusal}",
                    *(f"skills/alpha/scripts/passed.py:{line} {refusal}" for line in (6, 8, 12)),
                    *(f"skills/alpha/scripts/run.py:{line} {refusal}" for line in range(4, 15)),
                    f"skills/alpha/scripts/sink.py:2 {refusal}",
                    f"skills/ejryan89-skill-core/scripts/note.py:2 {refusal}",
                    f"skills/epsilon/scripts/sink.py:2 {refusal}",
                    f"skills/eta/scripts/relay.py:2 {refusal}",
                    f"skills/theta/scripts/relay.py:2 {refusal}",
                ],
                skill_scripts.print_choke_point_problems(mark_skills(root)),
            )

    def test_print_choke_point_policy_reads_print_by_every_name_its_end_and_a_constant_only_while_bound_once(
        self,
    ) -> None:
        # print reached through builtins, a value given as end, and a constant the module binds again or a parameter
        # or local hides each carry a value that may hold a line break.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "skills/alpha/scripts/run.py": "import builtins\n"
                    "from builtins import print as emit\n"
                    "DONE = 'DONE all'\n"
                    "AGAIN = 'AGAIN once'\n"
                    "AGAIN = 'AGAIN twice'\n"
                    "def main(exc, line, ONCE='x'):\n"
                    "    builtins.print(f'FAILED {exc}')\n"
                    "    emit(f'FAILED {exc}')\n"
                    "    print('KEY', end=line)\n"
                    "    print(AGAIN)\n"
                    "    print(ONCE)\n"
                    "    DONE = line\n"
                    "    print(DONE)\n",
                },
            )
            refusal = (
                "prints text that may hold a line break; pass each outside value through flat_text, fact_line, or "
                'single_line, or state why in PRINT_ALLOWED; see "Script results" in docs/adding-a-skill.md'
            )
            self.assertEqual(
                [f"skills/alpha/scripts/run.py:{line} {refusal}" for line in (7, 8, 9, 10, 11, 13)],
                skill_scripts.print_choke_point_problems(mark_skills(root)),
            )

    def test_print_choke_point_policy_accepts_each_choke_point_and_what_is_no_fact_line(self) -> None:
        # Literals, a module's one-line constant, each choke point under any name its import gives it, an f-string or
        # either-or of them, and a join of flattened lines pass, in a shipped skill's script and in a repository skill's
        # alike, print passed as an argument and called with them included; stderr, a file, a test, a module under
        # another protocol, and a parameter or an attribute no call passes print are not read, nor are the stated
        # limits in unfollowed.py: an __init__ a class's own body does not define, a dataclass's or a base class's,
        # sys.stdout.write passed as a value, **kwargs, a nested function's parameter, and a conditional binding.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "skills/alpha/scripts/run.py": "import sys\n"
                    "import flat_text\n"
                    "from flat_text import fact_line, single_line as one\n"
                    "from console import failed_line\n"
                    "DONE = 'DONE all'\n"
                    "def main(exc, line, lines, count, handle):\n"
                    "    print()\n"
                    "    print('VALID', 3)\n"
                    "    print(DONE)\n"
                    "    print(f'FAILED {flat_text.flat_text(str(exc))}')\n"
                    "    print(fact_line('KEY', line, count))\n"
                    "    print(one(f'COUNT {len(lines)} {line}'), end='')\n"
                    "    print(failed_line(exc), flush=True)\n"
                    "    print(f'KEY {one(line)}' if count else 'NONE')\n"
                    "    print('\\n'.join(one(item) for item in lines))\n"
                    "    sys.stdout.write(one(line))\n"
                    "    print(line, file=sys.stderr)\n"
                    "    print(line, file=handle)\n"
                    "    sys.stderr.write(line)\n",
                    "skills/alpha/scripts/test_run.py": "def test(line):\n    print(line)\n",
                    "skills/alpha/scripts/passed.py": "import sys\n"
                    "from flat_text import fact_line\n"
                    "from sink import report\n"
                    "class Out:\n"
                    "    def __init__(self, write):\n"
                    "        self.write = write\n"
                    "    def line(self, value):\n"
                    "        self.write(fact_line('KEY', value))\n"
                    "        self.raw(value)\n"
                    "def tick(value, emit, keep):\n"
                    "    emit(fact_line('KEY', value))\n"
                    "    emit(value, file=sys.stderr)\n"
                    "    keep(value)\n"
                    "def main(value, lines):\n"
                    "    tick(value, print, keep=lines.append)\n"
                    "    Out(print).line(value)\n"
                    "    report(value, print)\n",
                    "skills/alpha/scripts/unfollowed.py": "import sys\n"
                    "from collections.abc import Callable\n"
                    "from dataclasses import dataclass\n"
                    "@dataclass\n"
                    "class Sink:\n"
                    "    emit: Callable[[str], None]\n"
                    "    def line(self, value):\n"
                    "        self.emit(value)\n"
                    "class Base:\n"
                    "    def __init__(self, emit):\n"
                    "        self.emit = emit\n"
                    "class Derived(Base):\n"
                    "    def line(self, value):\n"
                    "        self.emit(value)\n"
                    "def stream(value, write):\n"
                    "    write(value)\n"
                    "def spread(value, **options):\n"
                    "    options['emit'](value)\n"
                    "def either(value, emit=None):\n"
                    "    emit = emit or print\n"
                    "    emit(value)\n"
                    "def main(value):\n"
                    "    Sink(print).line(value)\n"
                    "    Derived(print).line(value)\n"
                    "    stream(value, sys.stdout.write)\n"
                    "    spread(value, emit=print)\n"
                    "    either(value)\n"
                    "    def inner(emit):\n"
                    "        emit(value)\n"
                    "    inner(print)\n",
                    "skills/alpha/scripts/sink.py": "from flat_text import flat_text\n"
                    "def report(value, sink):\n    sink(f'KEY {flat_text(value)}')\n",
                    "skills/ejryan89-skill-core/scripts/console.py": "from flat_text import flat_text\n"
                    "def failed_line(error):\n    return f'FAILED {flat_text(str(error))}'\n"
                    "def report(error):\n    print(failed_line(error), end='')\n",
                    "skills/alpha/scripts/hook.py": "EXIT_CONTRACT_EXEMPT = 'answers a hook protocol'\n"
                    "def main(line):\n    print(line)\n",
                    ".claude/skills/beta/SKILL.md": "# beta\n",
                    ".claude/skills/beta/scripts/run.py": "from flat_text import document_line, single_line\n"
                    "def main(line):\n    print(single_line(f'KEY {line}'))\n    print(document_line(line))\n",
                },
            )
            self.assertEqual([], skill_scripts.print_choke_point_problems(mark_skills(root)))

    def test_print_choke_point_policy_takes_a_reason_beside_the_code_and_reports_one_no_longer_needed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "skills/alpha/scripts/run.py": "PRINT_ALLOWED = {\n"
                    "    'print_report': 'prints the Markdown report as it is',\n"
                    "    'gone': 'printed once',\n"
                    "}\n"
                    "def print_report(report):\n    print(report, end='')\n",
                    "skills/alpha/scripts/vague.py": "PRINT_ALLOWED = {'main': ''}\ndef main(line):\n    print(line)\n",
                },
            )
            self.assertEqual(
                [
                    "skills/alpha/scripts/run.py: PRINT_ALLOWED allows gone, which holds nothing it sanctions; remove "
                    "the entry",
                    "skills/alpha/scripts/vague.py: PRINT_ALLOWED must map each function, class, or assignment to its "
                    "reason",
                    "skills/alpha/scripts/vague.py:3 prints text that may hold a line break; pass each outside value "
                    'through flat_text, fact_line, or single_line, or state why in PRINT_ALLOWED; see "Script '
                    'results" in docs/adding-a-skill.md',
                ],
                skill_scripts.print_choke_point_problems(mark_skills(root)),
            )

    def test_secret_named_function_policy_flags_trusted_but_not_untrusted_or_tests(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            scripts = root / "skills" / "example" / "scripts"
            scripts.mkdir(parents=True)
            (root / "deployer").mkdir()
            (scripts / "runtime.py").write_text(
                "def resolve_trusted_commit():\n    pass\n\n\n"
                "class Reader:\n    def _trusted_files(self):\n        pass\n\n\n"
                "def is_trusted():\n    pass\n\n\ndef untrusted_text():\n    pass\n",
                encoding="utf-8",
            )
            (scripts / "test_runtime.py").write_text("def test_trusted_commit():\n    pass\n", encoding="utf-8")
            (root / "deployer" / "check.py").write_text("def trusted_paths():\n    pass\n", encoding="utf-8")
            self.assertEqual(
                [
                    "deployer/check.py:1: function trusted_paths",
                    "skills/example/scripts/runtime.py:1: function resolve_trusted_commit",
                    "skills/example/scripts/runtime.py:6: function _trusted_files",
                ],
                [problem.split(" is named", 1)[0] for problem in secret_named_function_problems(mark_skills(root))],
            )

    def test_a_temporary_folder_or_named_file_left_to_tmpdir_is_refused_and_one_given_its_folder_passes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "skills/example/scripts/runs.py": (
                        "import tempfile\n"
                        "from tempfile import NamedTemporaryFile as Named, mkdtemp\n"
                        "import private_folder\n"
                        "def runs(held):\n"
                        "    tempfile.mkdtemp(prefix='a-')\n"
                        "    mkdtemp()\n"
                        "    tempfile.mkstemp(dir=None)\n"
                        "    tempfile.TemporaryDirectory(None, 'b-', None)\n"
                        "    Named('w')\n"
                        "    tempfile.mktemp()\n"
                        "    tempfile.mkdtemp(dir=private_folder.temporary_directory())\n"
                        "    tempfile.mkstemp(None, 'c-', held)\n"
                        "    tempfile.TemporaryDirectory(dir=held)\n"
                        "    Named('w', -1, None, None, None, None, held)\n"
                        "    tempfile.TemporaryFile()\n"
                        "    tempfile.SpooledTemporaryFile()\n"
                    ),
                    "skills/example/scripts/test_runs.py": "import tempfile\ntempfile.mkdtemp()\n",
                    ".claude/skills/local/SKILL.md": "# local\n",
                    ".claude/skills/local/scripts/brief.py": "import tempfile\ntempfile.mkdtemp()\n",
                },
            )
            remedy = (
                "leaves its folder to TMPDIR; pass dir=private_folder.temporary_directory(), or a folder the script "
                'already holds; see "Working files" in docs/adding-a-skill.md'
            )
            self.assertEqual(
                [
                    f".claude/skills/local/scripts/brief.py:2: tempfile.mkdtemp {remedy}",
                    *(
                        f"skills/example/scripts/runs.py:{line}: tempfile.{called} {remedy}"
                        for line, called in (
                            (5, "mkdtemp"),
                            (6, "mkdtemp"),
                            (7, "mkstemp"),
                            (8, "TemporaryDirectory"),
                            (9, "NamedTemporaryFile"),
                            (10, "mktemp"),
                        )
                    ),
                ],
                skill_scripts.temporary_folder_problems(mark_skills(root)),
            )

    def test_a_folder_farther_above_a_held_one_passes_as_its_parent_does_and_one_above_the_unjudged_is_refused(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "skills/example/scripts/farther.py": (
                        "import tempfile\n"
                        "from pathlib import Path\n"
                        "\n"
                        "\n"
                        "def farther(held, count):\n"
                        "    tempfile.mkstemp(dir=held.parents[0])\n"
                        "    tempfile.mkstemp(dir=held.parents[count])\n"
                        "    base = Path(tempfile.gettempdir())\n"
                        "    tempfile.mkstemp(dir=base.parents[0])\n"  # 9
                    ),
                },
            )
            self.assertEqual(
                [
                    "skills/example/scripts/farther.py:9: tempfile.mkstemp is given a dir validation cannot trace to "
                    "private_folder.temporary_directory() or a folder the script already holds; pass one of those; "
                    'see "Working files" in docs/adding-a-skill.md'
                ],
                skill_scripts.temporary_folder_problems(mark_skills(root)),
            )

    def test_a_dir_or_a_write_traced_to_the_temporary_directory_unjudged_is_refused_and_a_held_folder_passes(
        self,
    ) -> None:
        # Each refused form made its folder wherever TMPDIR pointed, with no check that no other account could rename
        # a folder above it, yet passed the policy while it read only whether a dir was given.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "skills/example/scripts/forms.py": (
                        "import os\n"
                        "import tempfile\n"
                        "from pathlib import Path\n"
                        "\n"
                        "import private_folder\n"
                        "\n"
                        "\n"
                        "def forms(name, held, flag, chosen=None):\n"
                        "    tempfile.mkdtemp(dir=tempfile.gettempdir())\n"  # 9
                        "    tempfile.mkdtemp(dir=os.environ['TMPDIR'])\n"  # 10
                        "    tempfile.mkdtemp(dir=held if flag else tempfile.gettempdir())\n"  # 11
                        "    (Path(tempfile.gettempdir()) / name).mkdir()\n"  # 12
                        "    base = Path(tempfile.gettempdir())\n"
                        "    os.makedirs(base / name)\n"  # 14
                        "    tempfile.mkdtemp(dir=private_folder.temporary_directory(name))\n"  # 15
                        "    tempfile.mkstemp(dir=chosen)\n"  # 16: a parameter whose default is None
                        "    open(os.path.join(os.getenv('TMPDIR'), name), 'w')\n"  # 17
                        "    open(os.path.expandvars('$TMPDIR/x'), 'w')\n"  # 18
                        "    open(os.environ.copy()['TMPDIR'] + '/x', 'w')\n"  # 19
                        "    open(Path(tempfile.tempdir) / name, 'w')\n"  # 20
                        "    run = Path(tempfile.mkdtemp(dir=private_folder.temporary_directory()))\n"
                        "    tempfile.mkstemp(dir=run / 'inner')\n"
                        "    tempfile.mkdtemp(dir=held if flag else private_folder.temporary_directory())\n"
                        "    tempfile.NamedTemporaryFile(dir=Path(held).resolve())\n"
                        "    tempfile.mkdtemp(dir=path_containment.resolved_path(held))\n"
                        "    tempfile.mkstemp(dir=path_containment.strictly_resolved_path(held))\n"
                        "    checked = private_folder.temporary_directory()\n"
                        "    tempfile.TemporaryDirectory(dir=checked)\n"
                        "    tempfile.mkstemp(dir=held.parent)\n"
                        "    return Path(tempfile.gettempdir()) == Path(name)\n"
                    ),
                    # A parameter is followed into what every call of its function in the module passes it.
                    "skills/example/scripts/params.py": (
                        "import tempfile\n"
                        "from pathlib import Path\n"
                        "from tempfile import tempdir\n"
                        "\n"
                        "import private_folder\n"
                        "\n"
                        "\n"
                        "def make(folder):\n"
                        "    return tempfile.mkdtemp(dir=folder)\n"  # 9
                        "\n"
                        "\n"
                        "def write(folder):\n"
                        "    (Path(folder) / 'x').write_text('a')\n"  # 13
                        "\n"
                        "\n"
                        "def held(folder):\n"
                        "    return tempfile.mkdtemp(dir=folder)\n"
                        "\n"
                        "\n"
                        "class Maker:\n"
                        "    def create(self, folder):\n"
                        "        return tempfile.mkstemp(dir=folder)\n"  # 22
                        "\n"
                        "\n"
                        "make(tempfile.gettempdir())\n"
                        "write(tempfile.gettempdir())\n"
                        "held(private_folder.temporary_directory())\n"
                        "held(folder=private_folder.temporary_directory())\n"
                        "Maker().create(tempfile.gettempdir())\n"
                        "open(Path(tempdir) / 'y', 'w')\n"  # 30
                    ),
                    # A function handed on as a value, whose calls the module does not show; `/` and a name or an
                    # absolute literal; and TMPDIR read by bytes, through a getter's alias, or by a key's variable.
                    "skills/example/scripts/values.py": (
                        "import functools\n"
                        "import os\n"
                        "import tempfile\n"
                        "import threading\n"
                        "from pathlib import Path\n"
                        "\n"
                        "import private_folder\n"
                        "\n"
                        "\n"
                        "def make(folder):\n"
                        "    return tempfile.mkdtemp(dir=folder)\n"  # 11
                        "\n"
                        "\n"
                        "def note(folder):\n"
                        "    (Path(folder) / 'x').write_text('a')\n"  # 15
                        "\n"
                        "\n"
                        "g = make\n"
                        "functools.partial(make, tempfile.gettempdir())()\n"
                        "threading.Thread(target=note, args=(tempfile.gettempdir(),)).start()\n"
                        "checked = Path(private_folder.temporary_directory())\n"
                        "tempfile.mkdtemp(dir=checked / tempfile.gettempdir())\n"  # 22
                        "tempfile.mkdtemp(dir=checked / '/tmp/shared')\n"  # 23
                        "tempfile.mkdtemp(dir=checked / 'inner')\n"
                        "open(os.getenvb(b'TMPDIR') + b'/x', 'wb')\n"  # 25
                        "get = os.environ.get\n"
                        "open(get('TMPDIR') + '/x', 'w')\n"  # 27
                        "key = 'TMPDIR'\n"
                        "open(os.environ[key] + '/x', 'w')\n"  # 29
                    ),
                    # The checked call's module, named but never imported, which may be any object of that name.
                    "skills/example/scripts/unimported.py": (
                        "import tempfile\ntempfile.mkdtemp(dir=private_folder.temporary_directory())\n"
                    ),
                    "deployer/work.py": "import tempfile\ntempfile.mkdtemp()\n",
                    "tools/tool.py": "import tempfile\nwith tempfile.TemporaryDirectory() as folder:\n    pass\n",
                    "deploy.py": "import tempfile\ntempfile.mkstemp()\n",
                    # The judge's words given to a program that only prints them.
                    "skills/example/scripts/echoed.sh": (
                        '#!/bin/bash\nJUDGED="$(echo private_folder.py temporary-directory)"\n'
                        'X=$(mktemp "$JUDGED/x.XXXXXX")\n'
                    ),
                    # The judge named in a comment only, which runs nothing.
                    "skills/example/scripts/commented.sh": (
                        '#!/bin/bash\nT="${TMPDIR:-/tmp}/x.XXXXXX"\n'
                        'X=$(mktemp "$T") # private_folder.py temporary-directory\n'
                    ),
                    # A template in a variable, but no run of the judge that would put a judged folder in it.
                    "skills/other/scripts/unjudged.sh": '#!/bin/bash\nX=$(mktemp "$TEMPLATE")\n',
                    "skills/example/scripts/make.ps1": (
                        "# New-TemporaryFile in a comment is not read\n"
                        "$judged = python private_folder.py temporary-directory\n"
                        "$file = New-TemporaryFile\n"  # 3
                        "$folder = [System.IO.Path]::GetTempPath()\n"  # 4
                        "$other = $env:TMPDIR\n"  # 5
                        "$braced = ${env:TEMP}\n"  # 6
                        "$read = [Environment]::GetEnvironmentVariable('TEMP')\n"  # 7
                        "$item = (Get-Item Env:TEMP).Value\n"  # 8
                        "$f = New-TemporaryFile # temporary-directory\n"  # 9: the judge named in a comment only
                        "<# GetTempPath in a block comment\n"
                        "is not read #>\n"
                        "$named = python private_folder.py temporary-directory $env:TEMP\n"  # 12
                        "$a = (Get-Item Env:/TEMP).Value\n"  # 13
                        "$b = (Get-Item Microsoft.PowerShell.Core\\Environment::TEMP).Value\n"  # 14
                        "$c = [Environment]::ExpandEnvironmentVariables('%TEMP%')\n"  # 15
                        "$d = [Environment]::GetEnvironmentVariables()['TEMP']\n"  # 16
                    ),
                },
            )
            # Bash continues a line only where the backslash stands before a LF.
            make = (
                "#!/bin/bash\n"
                "# mktemp in a comment is not read\n"
                'JUDGED=$(python private_folder.py temporary-directory "${TMPDIR:-/tmp}")\n'
                'TEMPLATE="${JUDGED#TEMPORARY_DIRECTORY }/x.XXXXXX"\n'
                'A=$(mktemp "$TEMPLATE" 2>&1)\n'
                'B=$(mktemp -d "$TEMPLATE")\n'
                'C=$(mktemp "${TMPDIR:-/tmp}/x.XXXXXX")\n'  # 7
                "D=$(mktemp)\n"  # 8
                "E=$(mktemp -t x)\n"  # 9
                "F=$(mktemp /tmp/x.XXXXXX)\n"  # 10
                'G=$(mktemp "$TEMPLATE" \\\n'  # 11: a template past the line
                '  "$TEMPLATE")\n'
                'H=$(/usr/bin/mktemp "$TEMPLATE")\n'
                "I=$(/usr/bin/mktemp)\n"  # 14
                "J=$(mktemp.exe)\n"  # 15
                "PLAIN=/tmp/x.XXXXXX\n"
                'K=$(mktemp "$PLAIN")\n'  # 17: a variable no judge's output reaches
                "echo ok # mktemp in a trailing comment is not read\n"
            )
            write_fixture_tree(root, {"skills/example/scripts/make.sh": make}, newline="\n")
            # A script that is not UTF-8 is named, never read as some other text.
            (root / "skills/other/scripts/latin.sh").write_bytes(b"#!/bin/bash\nX=\xff\n")
            doc = '"Working files" in docs/adding-a-skill.md'
            left = (
                "leaves its folder to TMPDIR; pass dir=private_folder.temporary_directory(), or a folder the script "
                f"already holds; see {doc}"
            )
            untraced = (
                "is given a dir validation cannot trace to private_folder.temporary_directory() or a folder the "
                f"script already holds; pass one of those; see {doc}"
            )
            unjudged = (
                "writes in the temporary directory as tempfile finds it, unjudged; make the folder with "
                f"tempfile.mkdtemp(dir=private_folder.temporary_directory()); see {doc}"
            )
            mktemp = (
                "mktemp makes a file validation cannot trace to the folder `python private_folder.py "
                "temporary-directory` prints; give it one template in a variable assigned from that folder, as "
                f"update-coding-agent-skills' update.sh does; see {doc}"
            )
            powershell = (
                "names the temporary directory unjudged; make the file in the folder `python private_folder.py "
                f"temporary-directory` prints; see {doc}"
            )
            bash = (
                "names the temporary directory unjudged; work in the folder `python private_folder.py "
                f"temporary-directory` prints, as update-coding-agent-skills' update.sh does; see {doc}"
            )
            forms = "skills/example/scripts/forms.py"
            params = "skills/example/scripts/params.py"
            make = "skills/example/scripts/make.sh"
            values = "skills/example/scripts/values.py"
            self.assertEqual(
                [
                    f"deploy.py:2: tempfile.mkstemp {left}",
                    f"deployer/work.py:2: tempfile.mkdtemp {left}",
                    *(f"{forms}:{line}: tempfile.mkdtemp {untraced}" for line in (9, 10, 11, 15)),
                    f"{forms}:16: tempfile.mkstemp {untraced}",
                    f"{forms}:12: mkdir {unjudged}",
                    f"{forms}:14: os.makedirs {unjudged}",
                    *(f"{forms}:{line}: open {unjudged}" for line in (17, 18, 19, 20)),
                    f"{params}:9: tempfile.mkdtemp {untraced}",
                    f"{params}:22: tempfile.mkstemp {untraced}",
                    f"{params}:13: write_text {unjudged}",
                    f"{params}:30: open {unjudged}",
                    f"skills/example/scripts/unimported.py:2: tempfile.mkdtemp {untraced}",
                    *(f"{values}:{line}: tempfile.mkdtemp {untraced}" for line in (22, 23, 11)),
                    f"{values}:15: write_text {unjudged}",
                    *(f"{values}:{line}: open {unjudged}" for line in (25, 27, 29)),
                    f"tools/tool.py:2: tempfile.TemporaryDirectory {left}",
                    f"skills/example/scripts/commented.sh:3: {mktemp}",
                    f"skills/example/scripts/commented.sh:3: $T {bash}",
                    f"skills/example/scripts/echoed.sh:3: {mktemp}",
                    f"{make}:7: {mktemp}",
                    f"{make}:7: ${{TMPDIR {bash}",
                    *(f"{make}:{line}: {mktemp}" for line in (8, 9, 10)),
                    f"{make}:10: /tmp {bash}",
                    *(f"{make}:{line}: {mktemp}" for line in (11, 14, 15, 17)),
                    f"{make}:17: $PLAIN {bash}",
                    "skills/other/scripts/latin.sh holds a byte that is not UTF-8 at offset 14; save it as UTF-8",
                    f"skills/other/scripts/unjudged.sh:2: {mktemp}",
                    *(
                        f"skills/example/scripts/make.ps1:{line}: {found} {powershell}"
                        for line, found in (
                            (3, "New-TemporaryFile"),
                            (4, "GetTempPath"),
                            (5, "env:TMPDIR"),
                            (6, "env:TEMP"),
                            (7, "GetEnvironmentVariable('TEMP'"),
                            (8, "Env:TEMP"),
                            (9, "New-TemporaryFile"),
                            (12, "env:TEMP"),
                            (13, "Env:/TEMP"),
                            (14, "Environment::TEMP"),
                            (15, "%TEMP%"),
                            (16, "GetEnvironmentVariables()['TEMP"),
                        )
                    ),
                ],
                skill_scripts.temporary_folder_problems(mark_skills(root)),
            )

    def test_each_spelling_the_temporary_folder_policy_reads_reaches_its_own_verdict(self) -> None:
        # One row for each form the policy reads, so a change to how it reads that one form changes a verdict here:
        # each was a surviving mutant of the mutation gate on the policy's first form.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "skills/example/scripts/spellings.py": (
                        "import os\n"
                        "import tempfile\n"
                        "from pathlib import Path\n"
                        "\n"
                        "import private_folder\n"
                        "\n"
                        "\n"
                        "def kept(held, name):\n"
                        "    tempfile.mkdtemp(dir=Path(held).absolute())\n"
                        "    tempfile.mkdtemp(dir=os.path.abspath(held))\n"
                        "    tempfile.mkdtemp(dir=os.path.realpath(held))\n"
                        "    tempfile.mkdtemp(dir=Path(tempfile.gettempdir()).resolve())\n"  # 12
                        "    tempfile.mkdtemp(dir=Path(private_folder.temporary_directory()).expanduser())\n"  # 13
                        "    rel = tempfile.gettempdir()\n"
                        "    tempfile.mkdtemp(dir=Path(held) / rel)\n"  # 15
                        "    tempfile.mkdtemp(dir=Path(held) / '\\\\shared')\n"  # 16
                        "    open(os.path.join(tempfile.gettempdirb(), b'x'), 'wb')\n"  # 17
                        "    open(b'\\xff$TMPDIR/x', 'wb')\n"  # 18
                        "    open(os.environ['WORKDIR'] + '/x', 'w')\n"
                        "    open(str(Path(name)), 'w')\n"
                        "    p = Path(name)\n"
                        "    p = p / 'b'\n"
                        "    open(p, 'w')\n"
                        "\n"
                        "\n"
                        "def outer(folder):\n"
                        "    def inner(folder):\n"
                        "        return tempfile.mkdtemp(dir=folder)\n"  # 28
                        "    return inner(tempfile.gettempdir())\n"
                        "\n"
                        "\n"
                        "def first(folder):\n"
                        "    return tempfile.mkdtemp(dir=folder)\n"  # 33
                        "\n"
                        "\n"
                        "def second(folder):\n"
                        "    return tempfile.mkdtemp(dir=folder)\n"  # 37
                        "\n"
                        "\n"
                        "def make2(folder):\n"
                        "    return tempfile.mkdtemp(dir=folder)\n"  # 41
                        "\n"
                        "\n"
                        "def write(**options):\n"
                        "    open(base / 'x', 'w')\n"
                        "\n"
                        "\n"
                        "class Static:\n"
                        "    @staticmethod\n"
                        "    def make(folder):\n"
                        "        return tempfile.mkdtemp(dir=folder)\n"  # 51
                        "\n"
                        "\n"
                        "class Maker:\n"
                        "    def create(self, folder):\n"
                        "        return tempfile.mkstemp(dir=folder)\n"  # 56
                        "\n"
                        "\n"
                        "class Other:\n"
                        "    def other(self, folder):\n"
                        "        pass\n"
                        "\n"
                        "\n"
                        "base = Path('work')\n"
                        "outer(private_folder.temporary_directory())\n"
                        "first(folder=private_folder.temporary_directory())\n"
                        "first(tempfile.gettempdir())\n"
                        "second(tempfile.gettempdir())\n"
                        "second(folder=private_folder.temporary_directory())\n"
                        "holder.make2(tempfile.gettempdir())\n"
                        "write(base=tempfile.gettempdir())\n"
                        "Static.make(tempfile.gettempdir())\n"
                        "Maker().create(tempfile.gettempdir())\n"
                    ),
                    # The scripts' order is their paths' as text, where a.py comes before a/b.py.
                    "tools/a.py": "import tempfile\ntempfile.mkdtemp()\n",
                    "tools/a/b.py": "import tempfile\ntempfile.mkdtemp()\n",
                    "skills/example/scripts/spellings.sh": (
                        "#!/bin/bash\n"
                        'PF="$SCRIPTS/private_folder.py"\n'
                        'JUDGED=$(python -B "$PF" temporary-directory "${TMPDIR:-/tmp}")\n'
                        'DIR="${JUDGED#TEMPORARY_DIRECTORY }"\n'
                        'TEMPLATE="$DIR/x.XXXXXX"\n'
                        'A=$(mktemp -q "$TEMPLATE")\n'
                        'B=$(mktemp --directory --quiet "$TEMPLATE")\n'
                        'C=$(mktemp -t "$TEMPLATE")\n'  # 8
                        'D=$(mktemp "$TEMPLATE$TMPDIR")\n'  # 9
                        "E=$(MKTEMP)\n"  # 10
                        "OTHER=$(python other.py temporary-directory)\n"
                        'F=$(mktemp "$OTHER/x.XXXXXX")\n'  # 12
                        "WRONG=$(python private_folder.py other-command)\n"
                        'G=$(mktemp "$WRONG/x.XXXXXX")\n'  # 14
                        'UNSET=$(python "$NOWHERE" temporary-directory)\n'
                        'H=$(mktemp "$UNSET/x.XXXXXX")\n'  # 16
                        'echo "a b # c"; I=$(mktemp)\n'  # 17
                        "echo ok #mktemp\n"
                    ),
                    "skills/example/scripts/spellings.ps1": (
                        "<# $env:TEMP in a block comment that opens the file #>\n"
                        "$x = 1\n"
                        "<#> $env:TEMP #>\n"
                        "<# a #> $env:TEMP\n"  # 4
                        "$c = $env:TEMP<# one #> <# two #>\n"  # 5
                    ),
                },
            )
            doc = '"Working files" in docs/adding-a-skill.md'
            left = (
                "leaves its folder to TMPDIR; pass dir=private_folder.temporary_directory(), or a folder the script "
                f"already holds; see {doc}"
            )
            untraced = (
                "is given a dir validation cannot trace to private_folder.temporary_directory() or a folder the "
                f"script already holds; pass one of those; see {doc}"
            )
            unjudged = (
                "writes in the temporary directory as tempfile finds it, unjudged; make the folder with "
                f"tempfile.mkdtemp(dir=private_folder.temporary_directory()); see {doc}"
            )
            mktemp = (
                "mktemp makes a file validation cannot trace to the folder `python private_folder.py "
                "temporary-directory` prints; give it one template in a variable assigned from that folder, as "
                f"update-coding-agent-skills' update.sh does; see {doc}"
            )
            powershell = (
                "names the temporary directory unjudged; make the file in the folder `python private_folder.py "
                f"temporary-directory` prints; see {doc}"
            )
            spellings = "skills/example/scripts/spellings"
            self.assertEqual(
                [
                    *(
                        f"{spellings}.py:{line}: tempfile.mkdtemp {untraced}"
                        for line in (12, 13, 15, 16, 33, 37, 41, 28, 51)
                    ),
                    f"{spellings}.py:56: tempfile.mkstemp {untraced}",
                    *(f"{spellings}.py:{line}: open {unjudged}" for line in (17, 18)),
                    f"tools/a.py:2: tempfile.mkdtemp {left}",
                    f"tools/a/b.py:2: tempfile.mkdtemp {left}",
                    *(f"{spellings}.sh:{line}: {mktemp}" for line in (8, 9)),
                    f"{spellings}.sh:9: $TMPDIR names the temporary directory unjudged; work in the folder `python "
                    "private_folder.py temporary-directory` prints, as update-coding-agent-skills' update.sh does; see "
                    f"{doc}",
                    *(f"{spellings}.sh:{line}: {mktemp}" for line in (10, 12, 14, 16, 17)),
                    *(f"{spellings}.ps1:{line}: env:TEMP {powershell}" for line in (4, 5)),
                ],
                skill_scripts.temporary_folder_problems(mark_skills(root)),
            )

    def test_a_write_or_a_judged_variable_that_reaches_the_temporary_directory_unjudged_is_refused(self) -> None:
        # Each refused script wrote in the temporary directory, or made its file from a variable that no longer held
        # the judged folder, yet passed the policy while it read only mktemp in Bash, only the variables' literal names
        # in PowerShell, and in Python only a write traced to tempfile's lookup or a variable of the environment.
        judge = "python3 private_folder.py temporary-directory"
        refused = {
            "mkdir.sh": ('mkdir -p "${TMPDIR:-/tmp}/work"', ["2: ${TMPDIR"]),
            "redirection.sh": ("echo x > /tmp/out", ["2: /tmp"]),
            "appended.sh": ("echo x >>/var/tmp/out", ["2: /var/tmp"]),
            "private.sh": ('cp a "/private/tmp/b"', ["2: /private/tmp"]),
            "held.sh": ('D="${TMPDIR:-/tmp}"\ntouch "$D/x"', ["3: $D"]),
            "fallback.sh": (
                f'JUDGED="$({judge} || echo /tmp)"\nX=$(mktemp "$JUDGED/x.XXXXXX")',
                ["2: /tmp", "3: mktemp"],
            ),
            "list.sh": (f'JUDGED=$({judge}; echo x)\nX=$(mktemp "$JUDGED/x.XXXXXX")', ["3: mktemp"]),
            "default.sh": (f'JUDGED=$({judge})\nX=$(mktemp "${{JUDGED:-/tmp}}/x.XXXXXX")', ["3: mktemp", "3: /tmp"]),
            "replaced.sh": (f'JUDGED=$({judge})\nX=$(mktemp "${{JUDGED/a/b}}/x.XXXXXX")', ["3: mktemp"]),
            "length.sh": (f'JUDGED=$({judge})\nX=$(mktemp "${{#JUDGED}}/x.XXXXXX")', ["3: mktemp"]),
            "reassigned.sh": (
                f'JUDGED=$({judge})\nJUDGED=/tmp\nX=$(mktemp "$JUDGED/x.XXXXXX")',
                ["4: mktemp", "4: $JUDGED"],
            ),
            "replaced_later.sh": (f'JUDGED=$({judge})\nJUDGED=$(other)\nX=$(mktemp "$JUDGED/x.XXXXXX")', ["4: mktemp"]),
            "derived_later.sh": (
                f'JUDGED=$({judge})\nJUDGED=$(other)\nT="$JUDGED/x.XXXXXX"\nX=$(mktemp "$T")',
                ["5: mktemp"],
            ),
            "appends.sh": (f'JUDGED=$({judge})\nJUDGED+=/..\nX=$(mktemp "$JUDGED/x.XXXXXX")', ["4: mktemp"]),
            "escaped.sh": ('echo "a\\" # " ; X=$(mktemp)', ["2: mktemp"]),
            # An expansion left open is Bash the grammar refuses, so the script is named as unread at its first line.
            "unclosed.sh": ("V=${A /tmp", ["1: validation"]),
            # A here-document body's substitution the grammar cannot read is refused with the script, never read as
            # running nothing, so the mktemp in it, which the line reader reported, is not passed unjudged.
            "unreadable_body.sh": ("cat <<EOF\n$(mktemp /tmp/x\nEOF", ["1: validation"]),
            # A declaration builtin's argument assigns as an assignment before a command does, so the variable holds
            # the temporary directory and the value itself only gives it that.
            "exported.sh": ("export T=$TMPDIR/tmp\nX=$(mktemp $T/x)", ["3: mktemp", "3: $T"]),
            # A `#` after an escaped blank continues the word, so Bash runs what follows it.
            "escaped_blank.sh": ("echo foo\\ #; X=$(mktemp)", ["2: mktemp"]),
            # A backtick substitution in a value is read as a command, never as the value's own text.
            "backticked.sh": ("T=`echo /tmp`", ["2: /tmp"]),
            "literal.ps1": ("New-Item -ItemType Directory /tmp/fixed", ["1: /tmp"]),
            "held.ps1": ("$n = 'TEMP'; [Environment]::GetEnvironmentVariable($n)", ["1: GetEnvironmentVariable("]),
            "built.ps1": ("[Environment]::GetEnvironmentVariable('TE' + 'MP')", ["1: GetEnvironmentVariable("]),
            "joined.ps1": ("(Get-Item (Join-Path Env: TEMP)).Value", ["1: Env:"]),
            "expanded.ps1": ('Get-Item "Env:\\$n"', ["1: Env:"]),
            "indexed.ps1": ("[Environment]::GetEnvironmentVariables()[$n]", ["1: GetEnvironmentVariables()["]),
            "escaped.ps1": ('Write-Output "a`" # $env:TEMP"', ["1: env:TEMP"]),
            "escaped_blank.ps1": ("Write-Output foo` #; $env:TEMP", ["1: env:TEMP"]),
            "literal.py": ("open('/tmp/fixed', 'w')", ["1: open"]),
            "started.py": (
                "import subprocess, tempfile\nsubprocess.run(['mkdir', tempfile.gettempdir() + '/x'])",
                ["2: subprocess.run"],
            ),
            "started_literal.py": ("import os\nos.execv('/bin/mkdir', ['mkdir', '/tmp/y'])", ["2: os.execv"]),
            "started_in.py": (
                "import os, subprocess\nsubprocess.run(['touch', 'x'], cwd=os.environ['TMPDIR'])",
                ["2: subprocess.run"],
            ),
            # An event loop's runner, on any receiver.
            "looped.py": (
                "async def run(loop):\n    await loop.subprocess_exec(object, 'mkdir', '/tmp/y')",
                ["2: <event"],
            ),
            # The last positional argument is the environment, and the one before it is the command's.
            "environment_last.py": ("import os\nos.execle('/bin/mkdir', 'mkdir', '/tmp/y', {})", ["2: os.execle"]),
        }
        passing = {
            "judged.sh": (
                f'T="${{TMPDIR:-/tmp}}"\nJUDGED=$({judge} "$T" 2>&1)\nT="${{JUDGED#TEMPORARY_DIRECTORY }}"\n'
                'X=$(mktemp "${T%/}/x.XXXXXX")\necho x > "$X"'
            ),
            "nested.sh": (
                'J=$(python3 "$(dirname "$0")/private_folder.py" temporary-directory)\nX=$(mktemp -d "$J/x.XX")'
            ),
            "comment.sh": 'echo "a\\" b" # mktemp /tmp',
            "elsewhere.sh": 'echo x > "$HOME/tmp/x"\nmkdir ./tmp "$OUT"/tmp "${A}"/tmp',
            "literal.ps1": "[Environment]::GetEnvironmentVariable('HOME', 'User')\n$env:HOME\nGet-Item Env:PATH",
            "comment.ps1": "Write-Output 'x' # $env:TEMP /tmp",
            # A name that starts outside ASCII is a literal name too.
            "named.ps1": "$env:\u00d6DEME\n$env:\u0130PTAL",
            "relative.py": "open('tmp/x', 'w')",
            "environment.py": "import subprocess\nsubprocess.run(['echo'], env={'TMPDIR': '/tmp'})",
            "looped.py": "async def run(loop):\n    await loop.subprocess_exec(object, 'echo', 'hi')",
            "environment_last.py": "import os\nos.execle('/bin/echo', 'echo', 'hi', {'TMPDIR': '/tmp'})",
            # A value runs to its word's end, through a quoted blank, so the path in it only gives the variable what it
            # holds; a backtick substitution running the judge is judged.
            "quoted_value.sh": "T='a /tmp/b'\nU=$'a /tmp/b'",
            "backticked_judge.sh": f'J=`{judge}`\nX=$(mktemp "$J/x.XXXXXX")',
            # A declaration builtin's argument assigns the judged folder as an assignment before a command does.
            "declared_judge.sh": f'declare J=$({judge})\nX=$(mktemp "$J/x.XXXXXX")',
            # An escaped blank goes on with the value's word, so the path after it only gives the variable its value.
            "escaped_value.sh": "T=a\\ /tmp/b",
            # Limit rows, passing on purpose: the script is read in text order, so what a branch, a loop, or a function
            # call does at run time is not followed ("Working files" in docs/adding-a-skill.md names each limit).
            # The judged assignment written last before the mktemp counts, though the branch may not run it.
            "limit_branch.sh": f'J=/tmp\nif c; then J=$({judge}); fi\nX=$(mktemp "$J/x.XXXXXX")',
            # The assignment written after the mktemp is not read, though the loop's next pass runs the mktemp after it.
            "limit_loop.sh": f'J=$({judge})\nfor i in 1 2; do X=$(mktemp "$J/x.XXXXXX"); J=/tmp; done',
            # A function's body is read where it is written, not where it is called after a later assignment.
            "limit_function.sh": f'J=$({judge})\nmake() {{ X=$(mktemp "$J/x.XXXXXX"); }}\nJ=/tmp\nmake',
        }
        for verdict, rows in (("refused", refused), ("passing", passing)):
            for file, row in rows.items():
                source, expected = row if isinstance(row, tuple) else (row, [])
                with self.subTest(verdict=verdict, file=file), tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    shebang = "#!/bin/bash\n" if file.endswith(".sh") else ""
                    write_fixture_tree(root, {f"skills/example/scripts/{file}": f"{shebang}{source}\n"})
                    found = skill_scripts.temporary_folder_problems(mark_skills(root))
                    self.assertEqual(
                        [f"skills/example/scripts/{file}:{line}" for line in expected],
                        [problem.split(" ", 2)[0] + " " + problem.split(" ", 2)[1] for problem in found],
                    )

    def test_shell_command_extraction_marks_a_program_it_cannot_read(self) -> None:
        self.assertIn(f"{UNREAD_PROGRAM}$tool", shell_commands('xargs "$tool" foo'))
        self.assertEqual({"tar", f"{UNREAD_PROGRAM}tar -I"}, shell_commands("tar -I zstd -xf a"))
        self.assertEqual(
            {"sort", f"{UNREAD_PROGRAM}sort --compress-program"}, shell_commands("sort --compress-program=x")
        )
        for script, program, why in (
            ("tar --use-compress-program=x -xf a", "tar", "--use-compress-program"),
            ("tar -xf a --to-command=x", "tar", "--to-command"),
            ("awk 'BEGIN { system(\"x\") }'", "awk", "may start a program through system()"),
            ("awk '{ print | \"x\" }'", "awk", "may start a program through a pipe"),
            ("awk -f run.awk f", "awk", "-f"),
            # A program already refused is not read again with its parameter unsettled.
            ('awk "BEGIN { system(1); $body }"', "awk", "may start a program through system()"),
        ):
            with self.subTest(script=script):
                self.assertEqual({program, f"{UNREAD_PROGRAM}{program} {why}"}, shell_commands(script))

    def test_an_awk_program_a_parameter_holds_is_one_no_reader_reads(self) -> None:
        # Bash hands awk the parameter's value, which may call system(), so the reader takes no literal from its name.
        unread = f"{UNREAD_PROGRAM}awk runs a program only running settles"
        for script, programs in (
            ('prog=\'BEGIN{system("git push")}\'; awk "$prog"', {"awk"}),
            ('awk "${prog}" f', {"awk"}),
            ('awk "$1" f', {"awk"}),
            ("awk $prog f", {"awk"}),
            ('awk "BEGIN { $body }"', {"awk"}),
            ('awk -F : -v "x=$y" "$prog" f', {"awk"}),
            ('env awk "$prog"', {"env", "awk"}),
            ("eval 'awk \"$prog\"'", {"eval", "awk"}),
            ("bash -c \"awk '$prog' f\"", {"bash", "awk"}),
        ):
            with self.subTest(script=script):
                self.assertEqual({*programs, unread}, shell_commands(script))
        # awk's own field in single quotes or behind a backslash, and a parameter that is a value or a file, are read,
        # and so is another command that holds a parameter.
        for script, programs in (
            ("awk '{ print $1 }' f", {"awk"}),
            ('awk "{ print \\$1 }" f', {"awk"}),
            ('awk -F "$sep" -v x="$y" \'{ print $1, x }\' "$file"', {"awk"}),
            ('sort "$file"', {"sort"}),
            ('eval "$setup"', {"eval"}),
        ):
            with self.subTest(script=script):
                self.assertEqual(programs, shell_commands(script))
        # The second reading adds awk's refusal alone, never another program the first reading already judged.
        (command,) = simple_commands('xargs "$tool" awk')
        self.assertEqual(set(), _parameter_awk_programs(command, reading_words(command)[0]))

    def test_the_running_bash_s_own_variable_as_the_program_word_is_read_as_bash(self) -> None:
        # Bash sets BASH itself to the bash that runs the script, whatever the environment holds, so the word alone,
        # braced or not, in double quotes, names Bash; unquoted, word splitting, IFS, and globbing may make it other
        # words, so it stays unread, as does any other variable, an operator, or a word built around it.
        for program in ('"$BASH"', '"${BASH}"'):
            with self.subTest(program):
                self.assertEqual({"exec", "bash"}, shell_commands(f'exec {program} "$copy" "$@"'))
                self.assertEqual({"xargs", "bash"}, shell_commands(f"xargs {program} run.sh"))
                self.assertEqual({"bash", "git"}, shell_commands(f"{program} -c 'git push'"))
        refused = {
            "$SHELL": "$SHELL",
            "$BASH_ENV": "$BASH_ENV",
            "${BASH:-x}": "${BASH:-x}",
            '"$BASH"x': "$BASHx",
            '"$BASH/x"': "$BASH/x",
            '"$BASH$BASH"': "$BASH$BASH",
            "$BASH": "$BASH",
            "${BASH}": "$BASH",
        }
        for program, read in refused.items():
            with self.subTest(program):
                self.assertEqual({"exec", f"{UNREAD_PROGRAM}{read}"}, shell_commands(f'exec {program} "$copy"'))

    def test_the_running_bash_s_own_variable_a_script_may_rebind_stays_unread(self) -> None:
        # BASH names the running bash only while the script never binds it: any binder, anywhere Bash runs one, a
        # function's body, a subshell, or a substitution included, or any word a binder reads only running settles.
        binders = [
            "BASH=./planted",
            "BASH=./planted true",
            "BASH+=x",
            "read BASH",
            "read -r a BASH",
            "declare BASH=./planted",
            "declare -n name=BASH",
            'declare -n name="$other"',
            "printf -vBASH %s ./planted",
            "f() { local BASH=./planted; }",
            "export BASH=./planted",
            "typeset BASH",
            "readonly BASH=./planted",
            "unset BASH",
            "unset -v BASH",
            "( BASH=./planted )",
            "x=$(BASH=./planted)",
            ': "${BASH:=./planted}"',
            "for BASH in ./planted; do :; done",
            "printf -v BASH %s ./planted",
            "mapfile BASH",
            "readarray -t BASH",
            "getopts ab BASH",
            "builtin read BASH",
            'read "$name"',
            "eval 'BASH=./planted'",
            "declare -n r\nr=BASH",
            "f() { local -n r; r=BASH; }",
            "declare -gn r\nr=BASH",
            "typeset -n r=other",
            "declare -rn r",
            "cat <<EOF\n${BASH:=./planted}\nEOF",
            ': "${!name:=./planted}"',
            "printf -v x -v BASH %s ./planted",
            "trap 'BASH=./planted' EXIT",
            'echo "${!name}"',
            'x=SH; read "BA$x"',
            ". ./settings.sh",
            "source ./settings.sh",
            "exec {BASH}>/dev/null",
            "MYBASH=x",
            "# BASH named in a comment",
            'echo "$BASH"',
            'export "$name"',
            'readonly "$name"',
            'printf -v "$name" %s ./planted',
            'printf -v"$name" %s ./planted',
            'printf "-v$name" %s ./planted',
            'let "BA$x=./planted"',
            "(( BA$x = 1 ))",
            ': "$(( BA$x = 1 ))"',
            ": $[ BA$x = 1 ]",
            "for (( i = BA$x = 1; i < 1; i++ )); do :; done",
            'wait -p "BA$x"',
            'wait -np"$name"',
            "declare 'BA'SH=./planted",
            'export BA""SH=./planted',
            "read 'BA'SH",
            "unset BA\\SH",
            "declare $'BA'SH=./planted",
            "cat <<EOF\n$(( BA$x = 1 ))\nEOF",
            "cat <<EOF\n${BA\\\nSH:=./planted}\nEOF",
            'b=read\n$b "BA$x"',
            "b=source\n$b ./settings.sh",
            'local b=declare\n"$b" "BA$x=./planted"',
            'b=printf\n${b} -v "BA$x" %s ./planted',
            'b=builtin\n$b read "BA$x"',
        ]
        for binder in binders:
            with self.subTest(binder):
                found = shell_commands(f'{binder}\nexec "$BASH" "$copy"')
                self.assertIn(f"{UNREAD_PROGRAM}$BASH", found)
                self.assertNotIn("bash", found)
        # Unquoted, a cleared or split BASH names no program the policy can read.
        for script in ('x=SH; unset "BA$x"; exec $BASH ./planted', "IFS=/; exec $BASH x"):
            with self.subTest(script):
                self.assertNotIn("bash", shell_commands(script))
                self.assertIn(f"{UNREAD_PROGRAM}$BASH", shell_commands(script))
        # A script a trap or eval runs holds BASH as text the outer script does not read as a program word.
        for script in ("trap 'exec \"$BASH\" x' EXIT", "eval 'exec \"$BASH\" x'"):
            with self.subTest(script):
                self.assertIn(f"{UNREAD_PROGRAM}$BASH", shell_commands(script))
                self.assertNotIn("bash", shell_commands(script))
        # A script eval runs reads BASH as the script that runs it binds it.
        self.assertIn(f"{UNREAD_PROGRAM}$BASH", shell_commands("BASH=./planted\neval 'exec \"$BASH\" x'"))
        # A binder of another name, or BASH read and never bound, leaves it the running bash.
        # So does a binder that cannot reach it: printf with no -v, a declaration whose names are its own, and an unset
        # only running names, which leaves "$BASH" empty at most, so it runs no other program.
        kept = (
            "BASHFUL=x",
            "# BASH_SOURCE in a comment",
            'echo "$BASH_VERSION"',
            "read -r line",
            "printf -v out %s x",
            "let i=1",
            "(( i = 1 ))",
            ": $(( 1 + 2 ))",
            'wait -p job "$pid"',
            'PYTHON=python3\n"$PYTHON" -B x',
            'b=read\n"$b"x',
            'printf "%s" "$text"',
            'local mode=${entry%% *} kind="$other"',
            # A name only running settles can make unset clear BASH, which leaves "$BASH" one empty word, a command
            # name Bash refuses, so it runs nothing else; unquoted, the empty value would leave no word, and the next
            # one runs.
            'unset "$name"',
            'x=SH; unset "BA$x"',
        )
        for script in (f'{binder}\nexec "$BASH" x' for binder in kept):
            with self.subTest(script):
                self.assertIn("bash", shell_commands(script))

    def test_a_mktemp_the_running_bash_runs_is_judged_as_one_bash_runs(self) -> None:
        # The temporary-folder policy reads a shell's -c script through the same reading of the running bash.
        bare = skill_scripts._bash_temporary_problems("s.sh", "bash -c 'mktemp'")
        self.assertEqual(1, len(bare), bare)
        for program in ('"$BASH"', '"${BASH}"', 'exec "$BASH"'):
            with self.subTest(program):
                self.assertEqual(bare, skill_scripts._bash_temporary_problems("s.sh", f"{program} -c 'mktemp'"))
        # Rebound, it is a program the policy cannot read, which the commands policy refuses.
        self.assertEqual([], skill_scripts._bash_temporary_problems("s.sh", "BASH=./x\n\"$BASH\" -c 'mktemp'"))

    def test_the_running_bash_s_own_variable_as_an_argument_stays_unread(self) -> None:
        # Only a word read as a program names Bash; the same word as an argument is recorded as the script writes it,
        # and leaves the program word unread too, as any other occurrence of BASH does.
        unread = f"{UNREAD_PROGRAM}$BASH"
        for script, programs in (('rm -f "$BASH"', {"rm"}), ('exec "$BASH" "$BASH"', {"exec", unread})):
            with self.subTest(script):
                commands: list[list[str]] = []
                self.assertEqual(programs, shell_commands(script, commands))
                self.assertEqual("$BASH", commands[0][-1])
                self.assertNotIn("bash", [word for words in commands for word in words[1:]])

    def test_powershell_and_python_shell_readers_read_the_program_each_way_runs(self) -> None:
        sources = [
            "Start-Process rg -ArgumentList foo",
            'Start-Process -Wait -FilePath "rg"',
            'Invoke-Expression "rg foo"',
            "& (Get-Command rg) foo",
            '$p = "rg"; & $p foo',
            '. "$PSScriptRoot/helper.ps1"',
        ]
        self.assertEqual(
            [{"rg"}, {"rg"}, {"rg"}, {"rg"}, {f"{UNREAD_PROGRAM}$p"}, set()], skill_scripts.powershell_commands(sources)
        )
        for source in (
            'import subprocess\nsubprocess.run("cd x && rg foo", shell=True)\n',
            'import os\nos.system("git log | rg foo")\n',
            'import subprocess\nsubprocess.run(["bash", "-c", "rg foo"])\n',
        ):
            with self.subTest(source=source):
                self.assertIn("rg", CommandReader(ast.parse(source)).commands(set()))
        # Without a shell, the command's first word is its program, and the rest are its arguments.
        self.assertEqual(
            {"git"},
            CommandReader(ast.parse('import subprocess\nsubprocess.run("git log rg", shell=False)\n')).commands(set()),
        )

    def test_shell_command_extraction_ignores_keywords_patterns_and_functions(self) -> None:
        script = (
            "set -euo pipefail\n"
            'BASE=$(git rev-parse HEAD | tr -d "\\r") && echo "$BASE" >/dev/null\n'
            'case "$1" in\n'
            '  main|release/*) grep -q "x|jq" file ;;\n'
            '  *) helper "rg" ;;\n'
            "esac\n"
            'for name in alpha beta; do basename "$name"; done\n'
            'helper() { if [ -n "$1" ]; then sed -n 1p "$1"; fi; }\n'
            'while read -r line; do printf "%s\\n" "$line" | jq .; done < list\n'
            '"$SCRIPT" --flag; ./local.sh\n'
        )
        self.assertEqual(
            {"basename", "echo", "git", "grep", "jq", "printf", "read", "sed", "set", "tr"}, shell_commands(script)
        )

    def test_shell_command_extraction_runs_a_program_a_quoted_function_name_never_defined(self) -> None:
        # Bash refuses a quoted or escaped function name as not a valid identifier and defines no function, so the
        # later command of that name runs a program; an unquoted name still defines one, in each header form.
        for script, expected in (
            ("'f' () { jq .; }; f", {"f", "jq"}),
            ('"f" () { jq .; }; f', {"f", "jq"}),
            ("\\f () { jq .; }; f", {"f", "jq"}),
            ("function 'g' { jq .; }; g", {"g", "jq"}),
            ("function 'g' () { jq .; }; g", {"g", "jq"}),
            ('function "g" { jq .; }; g', {"g", "jq"}),
            ("function \\g { jq .; }; g", {"g", "jq"}),
            ("f () { jq .; }; f", {"jq"}),
            ("function g { jq .; }; g", {"jq"}),
            ("function g () { jq .; }; g", {"jq"}),
        ):
            with self.subTest(script=script):
                self.assertEqual(expected, shell_commands(script))

    def test_skill_command_policy_reads_the_commands_of_an_unclosed_fence(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deploy-meta/alpha.json": '{"tools": []}',
                    "skills/alpha/SKILL.md": "# alpha\n\n```bash\nrg foo\n",
                },
            )
            self.assertEqual(
                [f"skill alpha runs rg, which a standard install lacks; see {COMMANDS_DOC}"],
                skill_command_problems(root, set(), set()),
            )

    def test_command_policies_read_a_bytes_command_and_a_subclass_of_a_client(self) -> None:
        reader = CommandReader(
            ast.parse('import subprocess\nsubprocess.run(b"git status", shell=True)\nsubprocess.run([b"gh", b"api"])\n')
        )
        self.assertEqual({"git", "gh"}, reader.commands(set()))
        subclass = CommandReader(
            ast.parse(
                "from github_client import GitHubClient\n\n\nclass Mine(GitHubClient):\n    pass\n\n\n"
                "class Deeper(Mine):\n    pass\n\n\nDeeper().run(['api'])\n"
            )
        )
        self.assertTrue(subclass.starts_process())
        self.assertEqual({"gh"}, subclass.commands(set()))
        # A class that derives from no client starts nothing.
        self.assertFalse(CommandReader(ast.parse("class Mine(object):\n    pass\n\n\nMine()\n")).starts_process())
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {"skills/alpha/scripts/run.py": 'import subprocess\nsubprocess.run([b"git", b"status"])\n'},
            )
            self.assertEqual(
                [
                    "skills/alpha/scripts/run.py:2 runs git itself; run it through ejryan89-skill-core's "
                    "git_client.py's "
                    'GitClient, which bounds it and turns prompts off; see "Script results" in docs/adding-a-skill.md'
                ],
                client_command_problems(mark_skills(root)),
            )

    def test_client_command_policy_detects_git_and_gh_a_script_runs_itself(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            scripts = root / "skills" / "alpha" / "scripts"
            (scripts / "nested").mkdir(parents=True)
            (scripts / "tool.py").write_text(
                "import subprocess\n"
                'subprocess.run(["git", "fetch", "--all"], capture_output=True)\n'
                'runner(("gh", "api", "user"))\n'
                'subprocess.run("git status", shell=True)\n'
                'subprocess.check_output("gh")\n'
                'client.run(["fetch", "--all"])\n'
                'which("gh")\n'
                'print(["github", "gitlab"])\n'
                'subprocess.run(["git-fetch", "--all"])\n'
                'subprocess.run("git-status --short", shell=True)\n'
                'print(["git-", "gitk"])\n'
                'subprocess.run(["Git", "fetch"])\n',
                encoding="utf-8",
            )
            (scripts / "nested" / "helper.py").write_text('run(["git", "status"])\n', encoding="utf-8")
            (scripts / "test_tool.py").write_text('run(["git", "init"])\n', encoding="utf-8")
            (scripts / "tool.sh").write_text("git fetch --all\n", encoding="utf-8")
            core = root / "skills" / "ejryan89-skill-core" / "scripts"
            core.mkdir(parents=True)
            (core / "git_client.py").write_text('command = ["git", *arguments]\n', encoding="utf-8")
            doc = '"Script results" in docs/adding-a-skill.md'
            git = (
                "run it through ejryan89-skill-core's git_client.py's GitClient, which bounds it and turns prompts off"
            )
            gh = (
                "run it through ejryan89-skill-core's github_client.py's GitHubClient, which bounds it and turns "
                "prompts off"
            )
            self.assertEqual(
                [
                    f"skills/alpha/scripts/nested/helper.py:1 runs git itself; {git}; see {doc}",
                    f"skills/alpha/scripts/tool.py:2 runs git itself; {git}; see {doc}",
                    f"skills/alpha/scripts/tool.py:3 runs gh itself; {gh}; see {doc}",
                    f"skills/alpha/scripts/tool.py:4 runs git itself; {git}; see {doc}",
                    f"skills/alpha/scripts/tool.py:5 runs gh itself; {gh}; see {doc}",
                    # git runs its dashed program, git-<name>, as `git <name>`.
                    f"skills/alpha/scripts/tool.py:9 runs git itself; {git}; see {doc}",
                    f"skills/alpha/scripts/tool.py:10 runs git itself; {git}; see {doc}",
                ],
                client_command_problems(mark_skills(root)),
            )
            # A stated limit: git in another case, as `Git` on line 12, is not read as git here; it is no declared
            # tool, so the command policy refuses it.
            (root / "deploy-meta").mkdir()
            (root / "deploy-meta" / "alpha.json").write_text(json.dumps({"tools": ["git", "gh"]}), encoding="utf-8")
            self.assertIn(
                f"skill alpha runs Git, which a standard install lacks; see {COMMANDS_DOC}",
                skill_command_problems(root, {"git", "gh"}, set()),
            )

    def test_client_command_policy_resolves_aliases_imported_runners_and_bound_names(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            scripts = root / "skills" / "alpha" / "scripts"
            scripts.mkdir(parents=True)
            (scripts / "tool.py").write_text(
                "import shutil\n"
                "import subprocess as sp\n"
                "from subprocess import Popen\n"
                "\n"
                "from bounded_process import run_bounded\n"
                "\n"
                'SHELL = "gh auth status"\n'  # 7
                'GIT = shutil.which("git")\n'  # 8
                "sp.run(SHELL, shell=True)\n"
                'Popen("git log")\n'  # 10
                'run_bounded([GIT, "status"], 5)\n'
                'sp.run("echo git")\n',
                encoding="utf-8",
            )
            doc = '"Script results" in docs/adding-a-skill.md'
            git = (
                "run it through ejryan89-skill-core's git_client.py's GitClient, which bounds it and turns prompts off"
            )
            gh = (
                "run it through ejryan89-skill-core's github_client.py's GitHubClient, which bounds it and turns "
                "prompts off"
            )
            self.assertEqual(
                [
                    f"skills/alpha/scripts/tool.py:7 runs gh itself; {gh}; see {doc}",
                    f"skills/alpha/scripts/tool.py:8 runs git itself; {git}; see {doc}",
                    f"skills/alpha/scripts/tool.py:10 runs git itself; {git}; see {doc}",
                ],
                client_command_problems(mark_skills(root)),
            )

    def test_gh_filter_policy_detects_jq_template_and_json_query_flags(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            scripts = root / "skills" / "alpha" / "scripts"
            scripts.mkdir(parents=True)
            (scripts / "tool.py").write_text(
                'run(["gh", "api", "repos/o/r/pulls", "--jq", ".[].number"])\n'
                'run(["pr", "view", "--json", "baseRefName", "-q", ".baseRefName"])\n'
                'run(["gh", "api", "x", "--template", "{{.}}"])\n'
                'run(["git", "fetch", "-q"])\n'
                'run(["gh", "pr", "view", "--json", "baseRefName"])\n',
                encoding="utf-8",
            )
            (scripts / "tool.sh").write_text(
                "gh pr view --json baseRefName -q .baseRefName\n"
                "BASE=$(gh api repos/o/r --jq=.default_branch)\n"
                "git fetch -q origin\n"
                "gh api repos/o/r --paginate --slurp\n",
                encoding="utf-8",
            )
            (scripts / "tool.ps1").write_text("gh api repos/o/r --template '{{.name}}'\n", encoding="utf-8")
            (scripts / "test_tool.py").write_text('self.assertNotIn("--jq", calls)\n', encoding="utf-8")
            doc = '"Commands skills may run" in docs/adding-a-skill.md'
            self.assertEqual(
                [
                    f"skills/alpha/scripts/tool.ps1:1 filters gh output with --template; parse its JSON in Python "
                    f"instead; see {doc}",
                    f"skills/alpha/scripts/tool.py:1 filters gh output with --jq; parse its JSON in Python instead; "
                    f"see {doc}",
                    f"skills/alpha/scripts/tool.py:2 filters gh output with -q; parse its JSON in Python instead; "
                    f"see {doc}",
                    f"skills/alpha/scripts/tool.py:3 filters gh output with --template; parse its JSON in Python "
                    f"instead; see {doc}",
                    f"skills/alpha/scripts/tool.sh:1 filters gh output with -q; parse its JSON in Python instead; "
                    f"see {doc}",
                    f"skills/alpha/scripts/tool.sh:2 filters gh output with --jq; parse its JSON in Python instead; "
                    f"see {doc}",
                ],
                gh_filter_problems(root),
            )

    def test_the_python_and_the_shell_readers_refuse_each_filter_form_alike(self) -> None:
        # One corpus of the forms gh's flag parser reads, held to both readers, so neither misses one the other sees.
        forms = {
            "--jq": ["--jq", ".x"],
            "--jq=": ["--jq=.x"],
            "--template": ["--template", "{{.}}"],
            "--template=": ["--template={{.}}"],
            "-q": ["-q", ".x"],
            "-q<filter>": ["-q.x"],
            "-t": ["-t", "{{.}}"],
            "-t<filter>": ["-t{{.}}"],
        }
        doc = '"Commands skills may run" in docs/adding-a-skill.md'
        for name, words in forms.items():
            flag = name.rstrip("=").replace("<filter>", "")
            arguments = ["gh", "pr", "view", "--json", "title", *words]
            for script, text in (
                ("tool.py", f"run({arguments!r})\n"),
                ("tool.sh", " ".join(arguments) + "\n"),
                ("tool.ps1", f"$title = {' '.join(arguments)}\n"),
            ):
                with self.subTest(form=name, script=script), tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    write_fixture_tree(root, {f"skills/alpha/scripts/{script}": text})
                    self.assertEqual(
                        [
                            f"skills/alpha/scripts/{script}:1 filters gh output with {flag}; parse its JSON in Python "
                            f"instead; see {doc}"
                        ],
                        gh_filter_problems(root),
                    )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            # git's -q, with no --json beside it or no gh on its line, and a word that only starts like a flag.
            write_fixture_tree(
                root,
                {
                    "skills/alpha/scripts/tool.py": 'run(["git", "fetch", "-q"])\n'
                    'run(["gh", "pr", "view", "--jquery"])\n'
                    # gh's -t is a title where the command writes no JSON.
                    'run(["pr", "create", "-t", "Title"])\n'
                    'run(["gh", "issue", "create", "-tTitle"])\n',
                    "skills/alpha/scripts/tool.sh": "git fetch -q origin\ngh pr view --jquery x\n"
                    'gh pr create -t "Title" --body x\n',
                    "skills/alpha/scripts/tool.ps1": "gh issue create -t Title `\n  --body x\n",
                },
            )
            self.assertEqual([], gh_filter_problems(root))

    def test_a_gh_filter_shorthand_is_read_after_shorthands_that_take_no_value(self) -> None:
        # gh's flag parser reads a cluster of shorthands letter by letter until one that takes a value.
        doc = '"Commands skills may run" in docs/adding-a-skill.md'
        refused = {
            "-iq": ["gh", "api", "repos/o/r", "-iq", ".name"],
            "-iq<filter>": ["gh", "api", "repos/o/r", "-iq.name"],
            "-it": ["gh", "api", "repos/o/r", "-it", "{{.name}}"],
            "-cq": ["gh", "pr", "view", "1", "--json", "comments", "-cq", ".comments"],
            "-wcq": ["gh", "pr", "view", "1", "--json", "comments", "-wcq.comments"],
            "-ct": ["gh", "issue", "view", "1", "--json", "comments", "-ct{{.}}"],
            # A letter no filter-taking command lists, as one a later gh may add, is read as taking no value.
            "-xq": ["gh", "run", "view", "1", "--json", "status", "-xq", ".status"],
            "-hxq": ["gh", "run", "view", "1", "--json", "status", "-hxq.status"],
        }
        for name, arguments in refused.items():
            flag = "-" + name.replace("<filter>", "")[-1]
            for script, text in (
                ("tool.py", f"run({arguments!r})\n"),
                ("tool.sh", " ".join(arguments) + "\n"),
                ("tool.ps1", f"$out = {' '.join(arguments)}\n"),
            ):
                with self.subTest(form=name, script=script), tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    write_fixture_tree(root, {f"skills/alpha/scripts/{script}": text})
                    self.assertEqual(
                        [
                            f"skills/alpha/scripts/{script}:1 filters gh output with {flag}; parse its JSON in Python "
                            f"instead; see {doc}"
                        ],
                        gh_filter_problems(root),
                    )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            # A shorthand that takes a value takes the rest of the word, a q or a t in it included, and a word of
            # letters that holds no filter shorthand is none.
            write_fixture_tree(
                root,
                {
                    "skills/alpha/scripts/tool.py": 'run(["gh", "api", "repos/o/r", "-ftitle=q"])\n'
                    'run(["gh", "api", "repos/o/r", "-Xquery"])\n'
                    'run(["gh", "pr", "list", "--json", "title", "-Lq"])\n'
                    'run(["gh", "pr", "list", "--json", "title", "-lq"])\n'
                    'run(["gh", "pr", "list", "--json", "title", "-R", "o/r", "-Rqo/r"])\n'
                    'run(["gh", "pr", "view", "--json", "title", "-cw"])\n'
                    # A `=` ends a cluster as a letter that takes a value does: the rest is the value of the letter
                    # before it, so no filter shorthand follows.
                    'run(["gh", "pr", "view", "--json", "title", "-c=qt"])\n'
                    # A long flag is no cluster, whatever letters follow its dashes.
                    'run(["gh", "pr", "view", "--json", "title", "--quiet", "--iq"])\n',
                    "skills/alpha/scripts/tool.sh": "gh api repos/o/r -ftitle=q -Hquery:x -i\n"
                    "gh pr view --json title --quiet --iq\n",
                },
            )
            self.assertEqual([], gh_filter_problems(root))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            # A long filter flag's attached filter may run onto further lines.
            write_fixture_tree(
                root, {"skills/alpha/scripts/tool.py": 'run(["gh", "pr", "view", "--json", "title", "--jq=.a\\n.b"])\n'}
            )
            self.assertEqual(
                [
                    "skills/alpha/scripts/tool.py:1 filters gh output with --jq; parse its JSON in Python instead; "
                    f"see {doc}"
                ],
                gh_filter_problems(root),
            )

    def test_the_gh_filter_shorthands_are_read_on_gh_api_and_on_a_continued_command(self) -> None:
        doc = '"Commands skills may run" in docs/adding-a-skill.md'

        def refusal(script: str, line: int, flag: str) -> str:
            return f"{script}:{line} filters gh output with {flag}; parse its JSON in Python instead; see {doc}"

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    # gh api writes JSON with no --json, so its shorthands filter it, with or without gh first.
                    "skills/alpha/scripts/tool.py": 'run(["api", "repos/o/r", "-q", ".name"])\n'
                    'run(["gh", "api", "repos/o/r", "-t{{.name}}"])\n'
                    # gh with words it unpacks, which may ask for JSON, and a command joined from lists by `+`; a
                    # joined title is no filter.
                    'run(["gh", *base, "-t", "{{.}}"])\n'  # 3
                    'run(["gh", "pr", "list", "--json", "title"] + ["-t", "{{.}}"])\n'  # 4
                    'run(base + ["--json", "title", "-q", ".x"])\n'  # 5
                    'run(["gh", "pr", "create"] + ["-t", "Title"])\n'
                    # A `+` whose left side joins a list to words it does not write, and a gh list given more words.
                    'run(base + ["--json", "title"] + ["-t", "{{.}}"])\n'  # 7
                    'run(["gh", "pr", "view", "1"] + extra + ["-t", "{{.}}"])\n'  # 8
                    'run(["gh", "pr", "list", "-t", "{{.}}"] + extra)\n'  # 9
                    # --json with its fields after `=`, and a filter that runs onto a second line.
                    'run(["gh", "pr", "view", "--json=title", "-q", ".title"])\n'  # 10
                    'run(["gh", "pr", "view", "--json", "title", "-q.title\\n.x"])\n'  # 11
                    # A word a name holds, a list a name starts, another program's list that unpacks words, and an
                    # empty list are no gh filter.
                    'run(["gh", "pr", "create", "-t", title])\n'
                    'run([program, "pr", "list", "-t", "x"])\n'
                    'run(["git", *options, "-q"])\n'
                    "run([])\n",
                    "skills/alpha/scripts/tool.sh": "name=$(gh api repos/o/r -t '{{.name}}')\n"
                    # A command continued by a backslash is read whole, by its first line.
                    "gh pr view --json title \\\n  --jq .title\n"
                    "gh pr list --json title \\\n  -t '{{.}}'\n"
                    # A backtick that ends a Bash line continues nothing.
                    "gh pr view --json title # the `title`\n"
                    "echo -t done\n",
                    "skills/alpha/scripts/tool.ps1": "gh pr view --json title `\n  -q .title\n",
                    "skills/Zeta/scripts/tool.bash": "gh pr view --json title -q .title\n",
                    # A repository skill's script is a skill script too.
                    ".claude/skills/beta/scripts/tool.sh": "gh api repos/o/r --jq .name\n",
                },
                # LF-ended as a checkout holds them, since the policy reads the scripts' bytes, where Bash ends a line.
                newline="\n",
            )
            # In the order the paths' text sorts in on every platform, where Windows would sort Zeta after alpha.
            self.assertEqual(
                [
                    refusal(".claude/skills/beta/scripts/tool.sh", 1, "--jq"),
                    refusal("skills/Zeta/scripts/tool.bash", 1, "-q"),
                    refusal("skills/alpha/scripts/tool.ps1", 1, "-q"),
                    refusal("skills/alpha/scripts/tool.py", 1, "-q"),
                    refusal("skills/alpha/scripts/tool.py", 2, "-t"),
                    refusal("skills/alpha/scripts/tool.py", 3, "-t"),
                    refusal("skills/alpha/scripts/tool.py", 4, "-t"),
                    refusal("skills/alpha/scripts/tool.py", 5, "-q"),
                    refusal("skills/alpha/scripts/tool.py", 7, "-t"),
                    refusal("skills/alpha/scripts/tool.py", 8, "-t"),
                    refusal("skills/alpha/scripts/tool.py", 9, "-t"),
                    refusal("skills/alpha/scripts/tool.py", 10, "-q"),
                    refusal("skills/alpha/scripts/tool.py", 11, "-q"),
                    refusal("skills/alpha/scripts/tool.sh", 1, "-t"),
                    refusal("skills/alpha/scripts/tool.sh", 2, "--jq"),
                    refusal("skills/alpha/scripts/tool.sh", 4, "-t"),
                ],
                gh_filter_problems(root),
            )

    def test_skill_command_policy_detects_undeclared_unused_and_nonstandard_commands(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "deploy-meta").mkdir()
            for skill, metadata in {
                "alpha": {"tools": ["copilot"]},
                "beta": {},
                "gamma": {"tools": ["gh"]},
            }.items():
                (root / "deploy-meta" / f"{skill}.json").write_text(json.dumps(metadata), encoding="utf-8")
                (root / "skills" / skill / "scripts").mkdir(parents=True)
            (root / "skills" / "alpha" / "SKILL.md").write_text("Prose that mentions `gh` only.\n", encoding="utf-8")
            (root / "skills" / "alpha" / "scripts" / "run.py").write_text(
                'run(["gh", "pr", "list"])\n', encoding="utf-8"
            )
            (root / "skills" / "alpha" / "scripts" / "test_run.py").write_text('which("copilot")\n', encoding="utf-8")
            (root / "skills" / "beta" / "SKILL.md").write_text(
                "```bash\ngit status && dotnet-format --version\n```\n", encoding="utf-8"
            )
            (root / "skills" / "gamma" / "SKILL.md").write_text("Gamma\n", encoding="utf-8")
            (root / "skills" / "gamma" / "scripts" / "run.sh").write_text(
                "  gh pr view | jq .title\nrg -n TODO .\n", encoding="utf-8"
            )
            (root / "skills" / "gamma" / "scripts" / "fetch.py").write_text(
                'subprocess.run(["yq", "."])\nshutil.which("curl")\n', encoding="utf-8"
            )
            doc = '"Commands skills may run" in docs/adding-a-skill.md'
            self.assertEqual(
                [
                    "skill alpha runs gh without declaring it in tools",
                    "skill alpha declares tool copilot but never runs it",
                    "skill beta runs dotnet-format without declaring it in tools",
                    f"skill gamma runs jq, which a standard install lacks; see {doc}",
                    f"skill gamma runs rg, which a standard install lacks; see {doc}",
                    f"skill gamma runs yq, which a standard install lacks; see {doc}",
                ],
                skill_command_problems(root, {"copilot", "dotnet-format", "gh"}, {"curl", "git"}),
            )

    def test_skill_command_policy_reads_python_commands_through_imports_names_and_skill_core(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            files = {
                "deploy-meta/alpha.json": "{}",
                "skills/alpha/SKILL.md": "# alpha\n",
                # A runner reached through an alias or a from-import, or a keyword argument.
                "skills/alpha/scripts/aliased.py": 'import subprocess as sp\n\nsp.run(["yq", "."])\n',
                "skills/alpha/scripts/imported.py": "from subprocess import check_output\n\n"
                'check_output(["rg", "x"])\n',
                "skills/alpha/scripts/keyword.py": 'import subprocess\n\nsubprocess.run(args=["perl", "-e", "1"])\n',
                "skills/alpha/scripts/shell.py": 'import os\n\nos.system("node --version")\n',
                # ejryan89-skill-core's bounded runner, given a command held in a name or built from one.
                "skills/alpha/scripts/bounded.py": 'from bounded_process import run_bounded\n\nCOMMAND = ["jq", "."]\n'
                "run_bounded(COMMAND, 5)\n",
                "skills/alpha/scripts/built.py": 'import bounded_process\n\nBASE = ["dotnet-format"]\n'
                'bounded_process.run_bounded([*BASE, "--version"], timeout=5)\n',
                # ejryan89-skill-core's clients run their command, and a program looked up is one the script runs.
                "skills/alpha/scripts/client.py": "from github_client import GitHubClient\n\n"
                'GitHubClient().run(["api"])\n',
                "skills/alpha/scripts/git.py": 'import git_client\n\ngit_client.GitClient().run(["status"])\n',
                "skills/alpha/scripts/lookup.py": 'import shutil as sh\n\nPROGRAM = sh.which("copilot")\n',
                # ejryan89-skill-core's locator looks a program up as shutil.which does, and so do its lists of every
                # match.
                "skills/alpha/scripts/walked.py": "from executable_locator import path_programs\n\n"
                'PROGRAMS = path_programs("ruby")\n',
                "skills/alpha/scripts/candidates.py": "import executable_locator\n\n"
                'FOUND = executable_locator.find_executables("lua")\n',
                # Its lookup that passes over a shell script finds the program the script runs too.
                "skills/alpha/scripts/program.py": "from executable_locator import find_program\n\n"
                'PROGRAM = find_program("tcl")\n',
                # And so does its lookup that refuses a host whose only match is a shell script.
                "skills/alpha/scripts/only.py": "from executable_locator import find_only_program\n\n"
                'PROGRAM = find_only_program("elixir", "Elixir", "install it")\n',
                # A command whose program the locator names by its path runs the program the command names.
                "skills/alpha/scripts/located.py": "from bounded_process import run_bounded\n"
                "from executable_locator import located_command\n\n"
                'run_bounded(located_command(["swift", "--version"]), 5)\n',
                # path_containment's resolutions name the program the path they resolve names.
                "skills/alpha/scripts/resolved.py": "import subprocess\n\n"
                "from path_containment import resolved_path, strictly_resolved_path\n\n"
                'subprocess.run([str(resolved_path("zig")), "version"])\n'
                'subprocess.run([strictly_resolved_path("ocaml"), "-version"])\n',
                # Neither a string that reads like a call nor a list of other words is a command.
                "skills/alpha/scripts/quiet.py": 'TEXT = "subprocess.run([\\"zsh\\"])"\nLABELS = ["zip", "unzip"]\n'
                'print(["python", "-B"])\n',
            }
            write_fixture_tree(root, files)
            doc = '"Commands skills may run" in docs/adding-a-skill.md'
            self.assertEqual(
                [
                    "skill alpha runs copilot without declaring it in tools",
                    "skill alpha runs dotnet-format without declaring it in tools",
                    "skill alpha runs gh without declaring it in tools",
                    *(
                        f"skill alpha runs {name}, which a standard install lacks; see {doc}"
                        for name in (
                            "elixir",
                            "jq",
                            "lua",
                            "node",
                            "ocaml",
                            "perl",
                            "rg",
                            "ruby",
                            "swift",
                            "tcl",
                            "yq",
                            "zig",
                        )
                    ),
                ],
                skill_command_problems(root, {"copilot", "dotnet-format", "gh"}, {"git", "python"}),
            )

    def test_skill_command_policy_reads_powershell_scripts_and_fences_through_powershell(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            files = {
                "deploy-meta/beta.json": json.dumps({"tools": ["gh"]}),
                "skills/beta/SKILL.md": "# beta\n\n```powershell\njq . data.json\n```\n\n"
                "```pwsh\ncopilot --version\n```\n",
                # A function the script defines, a cmdlet or alias PowerShell ships, and a path are not programs it
                # names; a cmdlet of a module PowerShell does not ship is one, and a command held in a variable is one
                # the policy cannot read.
                "skills/beta/scripts/run.ps1": "function Invoke-Helper { param($Value) $Value }\n"
                "Get-ChildItem | ForEach-Object { $_.Name }\n"
                "git status\n"
                "& 'gh' api user\n"
                "dotnet-format.exe --version\n"
                "Invoke-Helper 1\n"
                "gci\n"
                ".\\local.ps1\n"
                "& $env:TOOL\n"
                "nonesuch --flag\n"
                "Invoke-ScriptAnalyzer -Path run.ps1\n",
            }
            write_fixture_tree(root, files)
            doc = '"Commands skills may run" in docs/adding-a-skill.md'
            self.assertEqual(
                [
                    "skill beta runs a program it names by `$env:TOOL`, which the policy cannot read; name the "
                    "program with a literal, or, where an option or an awk program starts it, declare it and run it "
                    f"as a command of its own, or move the work to a tested script; see {doc}",
                    "skill beta runs copilot without declaring it in tools",
                    "skill beta runs dotnet-format without declaring it in tools",
                    f"skill beta runs Invoke-ScriptAnalyzer, which a standard install lacks; see {doc}",
                    f"skill beta runs jq, which a standard install lacks; see {doc}",
                    f"skill beta runs nonesuch, which a standard install lacks; see {doc}",
                ],
                skill_command_problems(root, {"copilot", "dotnet-format", "gh"}, {"git", "python"}),
            )

    def test_skill_command_policy_reaches_a_dependency_by_its_imports_not_by_a_string(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            files = {
                "deploy-meta/core.json": json.dumps({"tools": ["gh"], "selectable": False}),
                "deploy-meta/aliased.json": json.dumps({"skill_deps": ["core"]}),
                "deploy-meta/quoted.json": json.dumps({"skill_deps": ["core"]}),
                "skills/core/SKILL.md": "# core\n",
                "skills/core/scripts/github.py": 'run(["gh", "api"])\n',
                "skills/aliased/SKILL.md": "# aliased\n",
                "skills/aliased/scripts/run.py": "import json, github as api\n",
                # Text that reads like an import is not one.
                "skills/quoted/SKILL.md": "# quoted\n",
                "skills/quoted/scripts/run.py": 'HELP = """\nimport github\nfrom github import Client\n"""\n',
                # A sanction's reason names a file that holds a copy, which the module does not run.
                "deploy-meta/sanctioned.json": json.dumps({"skill_deps": ["core"]}),
                "skills/core/scripts/store.py": (
                    'DUPLICATION_ALLOWED = {\n    "LIMIT": "skills/core/scripts/github.py holds a copy",\n}\n'
                ),
                "skills/sanctioned/SKILL.md": "# sanctioned\n",
                "skills/sanctioned/scripts/run.py": "import store\n",
            }
            write_fixture_tree(root, files)
            self.assertEqual(
                ["skill aliased runs gh through skills/core/scripts/github.py without declaring it in tools"],
                skill_command_problems(root, {"gh"}, {"git", "python"}),
            )

    def test_skill_command_policy_counts_the_dependency_scripts_a_skill_reaches(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "deploy-meta").mkdir()
            for skill, metadata in {
                "core": {"tools": ["copilot", "gh"], "selectable": False},
                "named": {"tools": ["copilot", "gh"], "skill_deps": ["core"]},
                "imports": {"optional_tools": ["gh"], "skill_deps": ["core"]},
                "unused": {"optional_tools": ["dotnet-format"], "skill_deps": ["core"]},
                "inherits": {"skill_deps": ["core"]},
                "silent": {"skill_deps": ["core"]},
            }.items():
                (root / "deploy-meta" / f"{skill}.json").write_text(json.dumps(metadata), encoding="utf-8")
                (root / "skills" / skill / "scripts").mkdir(parents=True)
                (root / "skills" / skill / "SKILL.md").write_text(f"# {skill}\n", encoding="utf-8")
            core = root / "skills" / "core" / "scripts"
            (core / "pipeline.py").write_text("from github import Client\nimport store\n", encoding="utf-8")
            (core / "github.py").write_text('run(["gh", "api"])\n', encoding="utf-8")
            (core / "store.py").write_text("import json\n", encoding="utf-8")
            (core / "hosts.py").write_text('shutil.which("copilot")\n', encoding="utf-8")
            (core / "test_hosts.py").write_text("import pipeline\n", encoding="utf-8")
            # A skill reaches pipeline.py by naming its path, and github.py through pipeline.py's import, but never
            # hosts.py, so copilot is declared without being run.
            (root / "skills" / "named" / "SKILL.md").write_text(
                '```bash\npython -B "${CLAUDE_SKILL_DIR}/../core/scripts/pipeline.py" run\n```\n', encoding="utf-8"
            )
            (root / "skills" / "imports" / "scripts" / "run.py").write_text(
                "sys.path.insert(0, str(CORE))\nfrom store import load\nimport github\n", encoding="utf-8"
            )
            (root / "skills" / "unused" / "scripts" / "run.py").write_text("import store\n", encoding="utf-8")
            (root / "skills" / "inherits" / "scripts" / "run.py").write_text("import store\n", encoding="utf-8")
            # silent reaches github.py, so gh is its tool too: a skill that reaches the shared client declares gh,
            # and one that reaches only store.py, like inherits, declares nothing.
            (root / "skills" / "silent" / "scripts" / "run.py").write_text("import github\n", encoding="utf-8")
            self.assertEqual(
                [
                    "skill named declares tool copilot but never runs it",
                    "skill silent runs gh through skills/core/scripts/github.py without declaring it in tools",
                    "skill unused declares tool dotnet-format but never runs it",
                ],
                skill_command_problems(root, {"copilot", "dotnet-format", "gh"}, {"git", "python"}),
            )

    def test_command_policies_read_a_client_subclass_another_module_defines(self) -> None:
        # A subclass of a client in one script, re-exported by a second and called in a third, runs the client's
        # command where it is called, as one the calling module defines does.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "deploy-meta").mkdir()
            (root / "deploy-meta" / "alpha.json").write_text(json.dumps({}), encoding="utf-8")
            write_fixture_tree(
                root,
                {
                    "skills/alpha/SKILL.md": "# alpha\n",
                    "skills/alpha/scripts/clients.py": (
                        "from github_client import GitHubClient\n\n\nclass Mine(GitHubClient):\n    pass\n"
                    ),
                    "skills/alpha/scripts/again.py": "from clients import Mine\n\nAgain = Mine\n",
                    "skills/alpha/scripts/run.py": "from again import Again\n\nAgain().json(['api', 'user'])\n",
                },
            )
            self.assertEqual(
                ["skill alpha runs gh without declaring it in tools"],
                skill_command_problems(root, {"gh"}, {"python"}),
            )
            reader = command_reader(root / "skills" / "alpha" / "scripts" / "run.py", skill_client_classes(root))
            self.assertTrue(reader.starts_process())
            # Without the other modules' subclasses, the call reads as no client's.
            self.assertFalse(command_reader(root / "skills" / "alpha" / "scripts" / "run.py").starts_process())

    def test_skill_command_policy_follows_dependencies_of_dependencies(self) -> None:
        # ejryan89-code-review-core depends on ejryan89-skill-core, so a skill that reaches ejryan89-code-review-core
        # reaches ejryan89-skill-core too.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "deploy-meta").mkdir()
            for skill, metadata in {
                "base": {"tools": ["gh"], "selectable": False},
                "middle": {"tools": ["gh"], "skill_deps": ["base"], "selectable": False},
                "top": {"tools": ["gh"], "skill_deps": ["middle"]},
                "idle": {"tools": ["gh"], "skill_deps": ["middle"]},
            }.items():
                (root / "deploy-meta" / f"{skill}.json").write_text(json.dumps(metadata), encoding="utf-8")
                (root / "skills" / skill / "scripts").mkdir(parents=True)
                (root / "skills" / skill / "SKILL.md").write_text(f"# {skill}\n", encoding="utf-8")
            (root / "skills" / "base" / "scripts" / "client.py").write_text('run(["gh", "api"])\n', encoding="utf-8")
            middle = root / "skills" / "middle" / "scripts"
            (middle / "pipeline.py").write_text("import client\n", encoding="utf-8")
            (middle / "store.py").write_text("import json\n", encoding="utf-8")
            # top reaches base's client.py through middle's pipeline.py; idle reaches only middle's store.py.
            (root / "skills" / "top" / "scripts" / "run.py").write_text("import pipeline\n", encoding="utf-8")
            (root / "skills" / "idle" / "scripts" / "run.py").write_text("import store\n", encoding="utf-8")
            self.assertEqual(
                ["skill idle declares tool gh but never runs it"],
                skill_command_problems(root, {"gh"}, {"git", "python"}),
            )

    def test_console_setup_policy_detects_a_missing_late_unresolved_or_bypassed_runner(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            main = 'if __name__ == "__main__":\n'
            imported = "from console import run_main\n\n"
            files = {
                "skills/alpha/scripts/good.py": f"{imported}{main}    run_main(main)\n",
                "skills/alpha/scripts/aliased.py": "import console as c\n\n"
                f"{main}    c.run_main(main, errors='replace')\n",
                "skills/alpha/scripts/arguments.py": f"{imported}{main}    run_main(lambda: main(sys.argv[1:]))\n",
                "skills/alpha/scripts/late.py": f"{imported}{main}    parse()\n    run_main(main)\n",
                "skills/alpha/scripts/missing.py": f"{main}    raise SystemExit(main())\n",
                # The console setup alone leaves an unhandled exception to print a traceback.
                "skills/alpha/scripts/setup_only.py": "from console import use_utf8_output\n\n"
                f"{main}    use_utf8_output()\n    raise SystemExit(main())\n",
                # A function of the same name that is not ejryan89-skill-core's is a second runner.
                "skills/alpha/scripts/local.py": f"def run_main(main):\n    main()\n\n\n{main}    run_main(main)\n",
                "skills/alpha/scripts/copied.py": 'def main():\n    sys.stdout.reconfigure(encoding="utf-8")\n\n\n'
                f"{imported}{main}    run_main(main)\n",
                "skills/alpha/scripts/library.py": "def helper():\n    return 1\n",
                # Suites are not entry points.
                "skills/alpha/scripts/test_good.py": f"{main}    unittest.main()\n",
                "skills/ejryan89-skill-core/scripts/console.py": 'sys.stdout.reconfigure(encoding="utf-8")\n',
                # deploy.py, the deployer, and tools/ are held as skill scripts are.
                "deploy.py": f"{imported}{main}    raise SystemExit(main())\n",
                "deployer/platform_support.py": "def setup():\n    reconfigure = sys.stdout.reconfigure\n"
                '    reconfigure(encoding="utf-8")\n',
                "deployer/cli.py": "def main():\n    return 0\n",
                "tools/good_tool.py": f"{imported}{main}    run_main(main, errors='backslashreplace')\n",
                "tools/late_tool.py": f"{imported}{main}    options = parse()\n    run_main(main)\n",
                "tools/test_tool.py": f"{main}    unittest.main()\n",
            }
            write_fixture_tree(root, files)
            mark_skills(root)
            doc = '"Script results" in docs/adding-a-skill.md'
            late = f"does not call ejryan89-skill-core's run_main() first in its __main__ block; see {doc}"
            copied = f"reconfigures a stream itself; call run_main() from ejryan89-skill-core instead; see {doc}"
            self.assertEqual(
                [
                    f"deploy.py:3 {late}",
                    f"deployer/platform_support.py:3 {copied}",
                    f"skills/alpha/scripts/copied.py:2 {copied}",
                    f"skills/alpha/scripts/late.py:3 {late}",
                    f"skills/alpha/scripts/local.py:5 {late}",
                    f"skills/alpha/scripts/missing.py:1 {late}",
                    f"skills/alpha/scripts/setup_only.py:3 {late}",
                    f"tools/late_tool.py:3 {late}",
                ],
                console_setup_problems(root),
            )

    def test_console_setup_policy_reads_every_main_guard_and_a_main_run_without_one(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            body = "def main():\n    return 0\n\n\n"
            files = {
                "skills/demo/scripts/reversed.py": f'{body}if "__main__" == __name__:\n    main()\n',
                "skills/demo/scripts/in_try.py": f"{body}try:\n"
                '    if __name__ == "__main__":\n        main()\nexcept ImportError:\n    pass\n',
                "skills/demo/scripts/unguarded.py": f"import sys\n\n\n{body}sys.exit(main())\n",
                # Any exit call runs main as what it is given, by position or by its keyword.
                "skills/demo/scripts/quit.py": f"{body}quit(main())\n",
                "skills/demo/scripts/keyword.py": f"import sys\n\n\n{body}sys.exit(code=main())\n",
                "skills/demo/scripts/os_exit.py": f"import os\n\n\n{body}os._exit(status=main())\n",
                # Python runs an argument before it refuses a keyword the call does not take, so main runs here too.
                "skills/demo/scripts/refused.py": f"{body}exit(status=main())\n",
                # builtins.SystemExit is SystemExit, which runs main as its argument before it is raised.
                "skills/demo/scripts/builtin_raise.py": (
                    f"import builtins\n\n\n{body}raise builtins.SystemExit(main())\n"
                ),
                "skills/demo/scripts/control.py": f'{body}if __name__ == "__main__":\n    main()\n',
                "skills/demo/scripts/good.py": f"from console import run_main\n\n\n{body}"
                'if "__main__" == __name__:\n    run_main(main)\n',
            }
            write_fixture_tree(root, files)
            mark_skills(root)
            doc = '"Script results" in docs/adding-a-skill.md'
            late = f"does not call ejryan89-skill-core's run_main() first in its __main__ block; see {doc}"
            unguarded = (
                'runs main outside an `if __name__ == "__main__":` block, so importing it runs it; run '
                f"ejryan89-skill-core's run_main(main) first in that block instead; see {doc}"
            )
            self.assertEqual(
                [
                    f"skills/demo/scripts/builtin_raise.py:8 {unguarded}",
                    f"skills/demo/scripts/control.py:5 {late}",
                    f"skills/demo/scripts/in_try.py:6 {late}",
                    f"skills/demo/scripts/keyword.py:8 {unguarded}",
                    f"skills/demo/scripts/os_exit.py:8 {unguarded}",
                    f"skills/demo/scripts/quit.py:5 {unguarded}",
                    f"skills/demo/scripts/refused.py:5 {unguarded}",
                    f"skills/demo/scripts/reversed.py:5 {late}",
                    f"skills/demo/scripts/unguarded.py:8 {unguarded}",
                ],
                sorted(console_setup_problems(root)),
            )
            self.assertEqual(
                [8], [block.lineno for block in main_blocks(ast.parse(files["skills/demo/scripts/good.py"]))]
            )

    def test_console_setup_policy_detects_a_stream_replaced_wrapped_or_reconfigured_through_an_alias(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            files = {
                "deployer/replaced.py": "import io\nimport sys\n\n\ndef setup():\n"
                '    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")\n',  # 6
                "deployer/renamed.py": "import codecs\nimport sys as system\n\n"
                'system.stderr = codecs.getwriter("utf-8")(system.stderr.buffer)\n',  # 4
                "deployer/set.py": 'import sys\n\nsetattr(sys, "stdout", open(1, "w", encoding="utf-8"))\n',  # 3
                "tools/wrapped.py": "import io\nimport sys\n\n"
                'OUT = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")\n',  # 4
                "tools/bound.py": 'import sys\n\nfix = sys.stderr.reconfigure\nfix(encoding="utf-8")\n',  # 4
                "tools/fetched.py": 'import sys\n\ngetattr(sys.stdout, "reconfigure")(encoding="utf-8")\n'  # 3
                "sys.stdout.reconfigure(**OPTIONS)\n",  # 4: the options may hold an encoding
                # Wrapping a file that is not a standard stream, writing to a stream, or naming one changes no stream.
                "tools/plain.py": "import io\nimport sys\n\n\ndef read(raw):\n"
                '    text = io.TextIOWrapper(raw, encoding="utf-8")\n'
                "    out = sys.stdout\n"
                "    out.write(text.read())\n"
                "    sys.stderr.reconfigure(line_buffering=True)\n",
            }
            write_fixture_tree(root, files)
            mark_skills(root)
            doc = '"Script results" in docs/adding-a-skill.md'
            copied = f"reconfigures a stream itself; call run_main() from ejryan89-skill-core instead; see {doc}"
            self.assertEqual(
                [
                    f"deployer/renamed.py:4 {copied}",
                    f"deployer/replaced.py:6 {copied}",
                    f"deployer/set.py:3 {copied}",
                    f"tools/bound.py:4 {copied}",
                    f"tools/fetched.py:3 {copied}",
                    f"tools/fetched.py:4 {copied}",
                    f"tools/wrapped.py:4 {copied}",
                ],
                console_setup_problems(root),
            )


@pytest.mark.parametrize("callable_name", [*COMMAND_RUNNERS, *CLIENT_CLASSES])
def test_process_detection_uses_every_command_runner_and_client_with_dynamic_arguments(callable_name: str) -> None:
    module, _, function = callable_name.rpartition(".")
    # An event loop's runner is a method of the loop a call returns.
    loop = module == EVENT_LOOP
    header = "import asyncio\nprocess = asyncio.new_event_loop()\n" if loop else f"import {module} as process\n"
    # The command goes where the runner takes it: os's spawn calls take a mode first, and an event loop's runners a
    # protocol factory.
    position = COMMAND_RUNNERS[callable_name][0] if callable_name in COMMAND_RUNNERS else 0
    arguments = ", ".join([*(["mode"] * position), "command"])
    tree = ast.parse(f"{header}start = process.{function}\nstart({arguments})\n")
    reader = CommandReader(tree)
    assert reader.starts_process()
    # A runner given a command the module never binds reports it; a client's argument is not a command.
    line = header.count("\n") + 2
    expected = (
        [unreadable("start.py", line, "the program in `command`, which the module binds to nothing it reads")]
        if callable_name in COMMAND_RUNNERS
        else []
    )
    assert expected == reader.problems("start.py")
    if not loop:
        assert not CommandReader(ast.parse(f"from {module} import {function}\n")).starts_process()


@pytest.mark.parametrize(
    ("expression", "prefix"),
    [
        ('f"gh api {endpoint} --template {template}"', "gh api "),
        ('f"gh " "api " f"{endpoint} copilot"', "gh api "),
        ('f"gh.exe api {endpoint}"', "gh.exe api "),
        ('f"gh"', "gh"),
    ],
)
def test_command_reader_keeps_only_the_f_strings_initial_literal_arguments(expression: str, prefix: str) -> None:
    tree = ast.parse(expression)
    statement = tree.body[0]
    if not isinstance(statement, ast.Expr):
        raise AssertionError("Expected an f-string expression")
    literals = CommandReader(tree).program_literals(statement.value)
    constants = [node for node in literals if isinstance(node, ast.Constant)]
    assert literals == constants
    assert [prefix] == [node.value for node in constants]
    assert [node.lineno for node in constants] == [1]


def test_optional_tool_placement_policy_reports_a_tool_optional_for_every_skill_listed_as_required(
    tmp_path: Path,
) -> None:
    (tmp_path / "deploy-meta").mkdir()
    metadata = tmp_path / "deploy-meta" / "review.json"
    metadata.write_text(json.dumps({"tools": ["copilot", "gh"], "optional_tools": ["pdftotext"]}), encoding="utf-8")
    assert optional_tool_placement_problems(tmp_path, {"copilot"}) == [
        "skill review lists copilot under tools, which the catalogue makes optional for every skill; declare it "
        'in optional_tools; see "Commands skills may run" in docs/adding-a-skill.md'
    ]
    metadata.write_text(json.dumps({"tools": ["gh"], "optional_tools": ["copilot", "pdftotext"]}), encoding="utf-8")
    assert optional_tool_placement_problems(tmp_path, {"copilot"}) == []


@pytest.mark.parametrize(
    "expression",
    [
        'f"{program} api gh"',
        'f"   {program} api"',
        'f"{program=}"',
        '[f"{program}", "api"]',
        '(f"{program}", "api")',
        'f"{program}" + " gh api"',
    ],
)
def test_command_policies_report_f_strings_without_a_readable_literal_prefix(tmp_path: Path, expression: str) -> None:
    write_fixture_tree(
        tmp_path,
        {
            "deploy-meta/alpha.json": "{}",
            "skills/alpha/SKILL.md": "# alpha\n",
            "skills/alpha/scripts/tool.py": "import subprocess\n"
            "runner = subprocess.run\n"
            f"COMMAND = {expression}\n"
            "runner(args=COMMAND)\n"
            "runner(COMMAND)\n"
            'print(f"{label}")\n',
        },
    )
    expected = [unreadable("skills/alpha/scripts/tool.py", 3, "f-string command without a literal program prefix")]
    assert expected == client_command_problems(tmp_path)
    assert expected == skill_command_problems(tmp_path, {"gh"}, {"git", "python"})


@pytest.mark.parametrize(
    ("label", "source"),
    [
        pytest.param("pty", "import pty\npty.spawn(['ruby', '-e'])\n", id="pty"),
        pytest.param("startfile", "import os\nos.startfile('ruby')\n", id="startfile"),
        pytest.param("startfile", "import os\nos.startfile(filepath='ruby')\n", id="startfile by keyword"),
        pytest.param(
            "loop",
            "import asyncio\n"
            "async def start():\n"
            "    loop = asyncio.get_running_loop()\n"
            "    await loop.subprocess_exec(asyncio.SubprocessProtocol, 'ruby', '-e')\n"
            "    run = loop.subprocess_shell\n"
            "    await run(asyncio.SubprocessProtocol, 'jq . | ruby -e 1')\n",
            id="loop",
        ),
        pytest.param(
            "asyncio.subprocess",
            "import asyncio.subprocess\n"
            "asyncio.subprocess.create_subprocess_exec('ruby', '-e')\n"
            "asyncio.subprocess.create_subprocess_shell('ruby -e 1')\n",
            id="asyncio.subprocess",
        ),
    ],
)
def test_command_policies_read_pty_startfile_an_event_loop_and_asyncio_subprocess_runners(
    label: str, source: str
) -> None:
    reader = CommandReader(ast.parse(source))
    assert reader.starts_process()
    assert ({"ruby", "jq"} if label == "loop" else {"ruby"}) == reader.commands(set())
    assert reader.problems("tool.py") == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "import importlib\nimportlib.import_module('subprocess').run(['ruby', '.'])\n", id="import_module"
        ),
        pytest.param("__import__('subprocess').run('ruby .', shell=True)\n", id="__import__"),
        pytest.param("import sys\nsys.modules['subprocess'].run(['ruby', '.'])\n", id="sys.modules"),
        pytest.param(
            "import importlib\nmodule = importlib.import_module('subprocess')\nmodule.run(['ruby'])\n",
            id="bound module",
        ),
        pytest.param(
            "import importlib\nrun = importlib.import_module('subprocess').run\nrun(['ruby'])\n", id="bound runner"
        ),
        pytest.param(
            "import importlib\nimportlib.import_module('asyncio.subprocess').create_subprocess_exec('ruby')\n",
            id="dotted",
        ),
    ],
)
def test_command_policies_read_a_runner_from_a_module_looked_up_by_a_literal_name(source: str) -> None:
    reader = CommandReader(ast.parse(source))
    assert reader.starts_process()
    assert {"ruby"} == reader.commands(set())
    assert reader.problems("tool.py") == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            'import subprocess\nif (runner := subprocess.run):\n    runner(["git", "status"])\n',
            id="an assignment expression",
        ),
        pytest.param(
            'import subprocess\nrunner, other = subprocess.run, print\nrunner(["git", "status"])\n', id="unpacking"
        ),
        pytest.param(
            'import subprocess\ndef status(runner=subprocess.run):\n    runner(["git", "status"])\n', id="a default"
        ),
        pytest.param(
            'import subprocess\nstatus = lambda runner=subprocess.run: runner(["git", "status"])\n',
            id="a lambda default",
        ),
    ],
)
def test_command_reader_follows_runners_bound_by_assignment_expressions_unpacking_and_defaults(source: str) -> None:
    reader = CommandReader(ast.parse(source))
    assert reader.starts_process()
    assert {"git"} == reader.commands(set())
    assert reader.problems("tool.py") == []


SCRIPT_RESULTS_DOC = '"Script results" in docs/adding-a-skill.md'
FAILED_ON_STDERR = f"prints FAILED on stderr; print it on stdout; see {SCRIPT_RESULTS_DOC}"
PRINTS_JSON = f"prints JSON; print one fact per line; see {SCRIPT_RESULTS_DOC}"


def handled(receiver: str, body: str = "", bases: str = "") -> str:
    """A class Tool whose body opens with body and whose method reports a failure through receiver's error."""
    return (
        f"class Tool{bases}:\n{body}    def run(self):\n        try:\n            pass\n        except OSError as e:\n"
        f"            {receiver}.error(str(e))\n"
    )


def handled_in_main(receiver: str, bound: str = "") -> str:
    """A module-level main that reports a failure through receiver's error, after binding receiver to bound if given."""
    binding = f"    {receiver} = {bound}\n" if bound else ""
    return f"def main():\n{binding}    try:\n        pass\n    except OSError as e:\n        {receiver}.error(str(e))\n"


# What binds a parser in a class: its body, a property, a method that returns one, and one of its methods on its
# receiver.
ANNOTATED = "    cli: argparse.ArgumentParser\n"
PROPERTY = "    @property\n    def cli(self) -> argparse.ArgumentParser:\n        return argparse.ArgumentParser()\n"
BUILDER = "    def build(self) -> argparse.ArgumentParser:\n        return argparse.ArgumentParser()\n"
INSTANCE = "    def __init__(self):\n        self.cli = argparse.ArgumentParser()\n"
# Each receiver of a class's parser the script-results policy reads, by its id: the source that binds it and reports
# through it.
CLASS_PARSERS = [
    ("a class body's parser", handled("self.cli", ANNOTATED)),
    ("a property's parser", handled("self.cli", PROPERTY)),
    ("a class-level parser through the class's name", handled("Tool.cli", ANNOTATED)),
    ("a class-level parser through type(self)", handled("type(self).cli", ANNOTATED)),
    ("a class-level parser through self.__class__", handled("self.__class__.cli", ANNOTATED)),
    ("a class-level parser outside its class", f"class Tool:\n{ANNOTATED}{handled_in_main('Tool.cli')}"),
    ("a base class's parser", f"class Base:\n{ANNOTATED}{handled('self.cli', bases='(Base)')}"),
    ("a base class's instance parser", f"class Base:\n{INSTANCE}{handled('self.cli', bases='(Base)')}"),
    ("a method's parser", handled("self.build()", BUILDER)),
    ("a local bound to a method's parser", handled("made = self.build()\n            made", BUILDER)),
    ("an instance parser", handled("self.cli", INSTANCE)),
    ("an optional parser", handled("self.cli", "    cli: typing.Optional[argparse.ArgumentParser]\n")),
    ("a parser or None", handled("self.cli", "    cli: argparse.ArgumentParser | None\n")),
]
# Each receiver the script-results policy reads as no parser, beside a class that binds one, by its id.
CLASS_NON_PARSERS = [
    ("another class's body", f"class Holder:\n{ANNOTATED}{handled('self.cli')}"),
    ("another class's instance", f"class Holder:\n{INSTANCE}{handled('self.cli')}"),
    ("another class's base", f"class Holder:\n{ANNOTATED}class Base:\n    pass\n{handled('self.cli', bases='(Base)')}"),
    ("a class body's bare name", f"class Holder:\n{ANNOTATED}{handled_in_main('cli', 'logging.getLogger()')}"),
    ("a method called by its bare name", f"class Holder:\n{BUILDER}{handled_in_main('made', 'build()')}"),
    ("another method's result", handled("self.other()", BUILDER)),
    ("a logger property", handled("self.cli", PROPERTY.replace("argparse.ArgumentParser:", "logging.Logger:"))),
    ("an optional logger", handled("self.cli", "    cli: typing.Optional[logging.Logger]\n")),
]


@pytest.mark.parametrize(
    ("source", "breach"),
    [
        pytest.param(
            "import sys\ndef main():\n    sys.stderr.write('FAILED x')\n", FAILED_ON_STDERR, id="stderr.write"
        ),
        pytest.param(
            "from sys import stderr\ndef main():\n    print('FAILED x', file=stderr)\n",
            FAILED_ON_STDERR,
            id="print to an imported stderr",
        ),
        pytest.param(
            "import sys\ndef main(reason):\n    print('FAILED ' + reason, file=sys.stderr)\n",
            FAILED_ON_STDERR,
            id="a joined line",
        ),
        pytest.param(
            "import sys\ndef main(reason):\n    print('FAILED {}'.format(reason), file=sys.stderr)\n",
            FAILED_ON_STDERR,
            id="a formatted line",
        ),
        pytest.param(
            "from sys import exit\ndef main():\n    exit(3)\n",
            f"exits 3; scripts exit only 0, 1, or 2; see {SCRIPT_RESULTS_DOC}",
            id="an imported exit",
        ),
        pytest.param(
            "import os\ndef main():\n    os._exit(3)\n",
            f"exits 3; scripts exit only 0, 1, or 2; see {SCRIPT_RESULTS_DOC}",
            id="os._exit",
        ),
        pytest.param(
            "import os\ndef main():\n    os._exit(status=3)\n",
            f"exits 3; scripts exit only 0, 1, or 2; see {SCRIPT_RESULTS_DOC}",
            id="os._exit by its status keyword",
        ),
        pytest.param(
            "def main():\n    exit(4)\n",
            f"exits 4; scripts exit only 0, 1, or 2; see {SCRIPT_RESULTS_DOC}",
            id="the builtin exit",
        ),
        pytest.param(
            "from json import dumps\ndef main():\n    print(dumps({}))\n", PRINTS_JSON, id="an imported dumps"
        ),
        pytest.param(
            "import json, sys\ndef main():\n    json.dump({}, sys.stdout)\n", PRINTS_JSON, id="json.dump to stdout"
        ),
        pytest.param(
            "import argparse\ndef main():\n    ap = argparse.ArgumentParser()\n    try:\n        pass\n"
            "    except OSError as e:\n        ap.error(str(e))\n",
            f"reports a failure through parser.error; print FAILED <reason> and exit 1; see {SCRIPT_RESULTS_DOC}",
            id="parser.error",
        ),
        pytest.param(
            "import argparse\ndef main(self):\n    self.cli = argparse.ArgumentParser()\n    try:\n        pass\n"
            "    except OSError as e:\n        self.cli.error(str(e))\n",
            f"reports a failure through parser.error; print FAILED <reason> and exit 1; see {SCRIPT_RESULTS_DOC}",
            id="parser.error on an attribute bound to a parser",
        ),
        # The policy read only a name assigned argparse.ArgumentParser(...), so each parser below escaped it, which the
        # exit tables read: a builder annotated to return one, a subcommand's add_parser(...), and an annotated name.
        pytest.param(
            "import argparse\ndef build() -> argparse.ArgumentParser:\n    return argparse.ArgumentParser()\n"
            "def main():\n    cli = build()\n    try:\n        pass\n    except OSError as e:\n"
            "        cli.error(str(e))\n",
            f"reports a failure through parser.error; print FAILED <reason> and exit 1; see {SCRIPT_RESULTS_DOC}",
            id="parser.error on a builder's parser",
        ),
        pytest.param(
            "import argparse\ndef main():\n    commands = argparse.ArgumentParser().add_subparsers()\n"
            "    cli = commands.add_parser('run')\n    try:\n        pass\n    except OSError as e:\n"
            "        cli.error(str(e))\n",
            f"reports a failure through parser.error; print FAILED <reason> and exit 1; see {SCRIPT_RESULTS_DOC}",
            id="parser.error on a subcommand's parser",
        ),
        pytest.param(
            "import argparse\ndef main(cli: 'argparse.ArgumentParser'):\n    try:\n        pass\n"
            "    except OSError as e:\n        cli.error(str(e))\n",
            f"reports a failure through parser.error; print FAILED <reason> and exit 1; see {SCRIPT_RESULTS_DOC}",
            id="parser.error on a parameter annotated as a parser",
        ),
        pytest.param(
            "import argparse\nArgs = argparse.ArgumentParser\ndef main():\n    cli = Args()\n    try:\n        pass\n"
            "    except OSError as e:\n        cli.error(str(e))\n",
            f"reports a failure through parser.error; print FAILED <reason> and exit 1; see {SCRIPT_RESULTS_DOC}",
            id="parser.error on a parser built through a module-level alias",
        ),
        # A receiver a class binds a parser on, in its body, a property, a method that returns one, a base class, or
        # one of its methods, read in that class's methods, and a class-level one through the class's own name.
        *(
            pytest.param(
                f"import argparse, typing\n{source}",
                f"reports a failure through parser.error; print FAILED <reason> and exit 1; see {SCRIPT_RESULTS_DOC}",
                id=name,
            )
            for name, source in CLASS_PARSERS
        ),
    ],
)
def test_script_contract_policy_reads_each_report_through_the_module_s_names(
    tmp_path: Path, source: str, breach: str
) -> None:
    write_fixture_tree(tmp_path, {"skills/alpha/scripts/run.py": source})
    problems = script_contract_problems(mark_skills(tmp_path))
    assert [breach] == [problem.split(" ", 1)[1] for problem in problems]


@pytest.mark.parametrize(
    "source",
    [
        # Another attribute chain than the one bound to a parser is no parser.
        "import argparse\ndef main(self):\n    self.cli = argparse.ArgumentParser()\n    try:\n        pass\n"
        "    except OSError as e:\n        self.log.error(str(e))\n",
        # A name bound to a parser does not make an attribute of the same last name one.
        "import argparse\ndef main(self):\n    cli = argparse.ArgumentParser()\n    try:\n        pass\n"
        "    except OSError as e:\n        self.cli.error(str(e))\n",
        # A subscript binds no spelling, so a receiver that has none, such as a call's result, is no parser.
        "import argparse\ndef main(holder):\n    holder[0] = argparse.ArgumentParser()\n    try:\n        pass\n"
        "    except OSError as e:\n        made().error(str(e))\n",
        # A class's parser is none in another class, by its bare name, or through a method called by its bare name.
        *(f"import argparse, logging, typing\n{source}" for _, source in CLASS_NON_PARSERS),
    ],
    ids=[
        "another attribute",
        "an attribute named as a parser's name",
        "a subscript target",
        *(name for name, _ in CLASS_NON_PARSERS),
    ],
)
def test_script_contract_policy_reads_no_other_receiver_as_a_parser(tmp_path: Path, source: str) -> None:
    write_fixture_tree(tmp_path, {"skills/alpha/scripts/run.py": source})
    assert script_contract_problems(mark_skills(tmp_path)) == []


@pytest.mark.parametrize("label", ["zsh", "console", "dash", "fish", "cmd", "bat"])
def test_skill_command_policy_reads_every_command_shell_fence(tmp_path: Path, label: str) -> None:
    write_fixture_tree(
        tmp_path,
        {
            "deploy-meta/alpha.json": '{"tools": []}',
            "skills/alpha/SKILL.md": f"# alpha\n\n```{label}\nrg foo\n```\n",
        },
    )
    assert [f"skill alpha runs rg, which a standard install lacks; see {COMMANDS_DOC}"] == skill_command_problems(
        tmp_path, set(), set()
    )


# Run in a child Python for one entry point: import it under another name, so its __main__ block does not run, replace
# its main with a stub that raises each failure in turn, then execute the block as written, and print each outcome.
ENTRY_POINT_PROBE = r"""
import ast, contextlib, importlib.util, io, json, sys
from pathlib import Path

path = Path(sys.argv[1])
sys.path.insert(0, str(path.parent))
specification = importlib.util.spec_from_file_location("entry_point_under_test", path)
module = importlib.util.module_from_spec(specification)
sys.modules[specification.name] = module
specification.loader.exec_module(module)
tree = ast.parse(path.read_text(encoding="utf-8"))
line = int(sys.argv[2])
block = next(node for node in ast.walk(tree) if isinstance(node, ast.If) and node.lineno == line)
code = compile(ast.Module(body=block.body, type_ignores=[]), str(path), "exec")
outcomes = []
for failure in (LookupError("injected" + chr(10) + "failure"), KeyboardInterrupt()):
    def stub(*arguments, failure=failure, **keywords):
        raise failure
    for name in ("main", "_main"):
        if hasattr(module, name):
            setattr(module, name, stub)
    output, errors = io.StringIO(), io.StringIO()
    status = "returned"
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
        try:
            exec(code, vars(module))
        except SystemExit as exited:
            status = exited.code
    outcomes.append([status, output.getvalue(), errors.getvalue()])
sys.__stdout__.write(json.dumps(outcomes))
"""


def entry_points_with_a_main_block() -> list[tuple[Path, int]]:
    """The entry points the console policy covers that run as programs, each with the line of each __main__ block the
    policy reads in it."""
    return [
        (path, block.lineno)
        for path in console_entry_points(REPOSITORY_ROOT)
        for block in main_blocks(ast.parse(path.read_text(encoding="utf-8")))
    ]


# A shell, wrapper, or find named by a path or with .exe runs what its bare name runs, so the tool behind it is held to
# the skill's declaration: by its file name, in any case in Bash and in PowerShell.
@pytest.mark.parametrize(
    ("script", "text"),
    [
        pytest.param("run.sh", "/bin/bash -c 'curl x'\n", id="a shell named by a path"),
        pytest.param("run.sh", "bash.exe -c 'curl x'\n", id="a shell named with .exe"),
        pytest.param("run.sh", "/usr/bin/env curl x\n", id="a wrapper named by a path"),
        pytest.param("run.sh", "/usr/bin/find . -exec curl {} ';'\n", id="find named by a path"),
        pytest.param("run.sh", "/bin/Bash -c 'curl x'\n", id="a shell named in another case"),
        pytest.param("run.sh", "/usr/bin/Env curl x\n", id="a wrapper named in another case"),
        pytest.param("run.sh", "/usr/bin/Find . -exec curl {} ';'\n", id="find named in another case"),
        pytest.param("run.ps1", "C:/Git/bin/bash.exe -c 'curl x'\n", id="a shell named by a path in PowerShell"),
        pytest.param("run.ps1", "BASH.EXE -c 'curl x'\n", id="a shell named in another case in PowerShell"),
    ],
)
def test_skill_command_policy_reads_the_tool_a_path_named_shell_wrapper_or_find_runs(
    tmp_path: Path, script: str, text: str
) -> None:
    write_fixture_tree(
        tmp_path,
        {"deploy-meta/beta.json": "{}", "skills/beta/SKILL.md": "Beta\n", f"skills/beta/scripts/{script}": text},
    )
    # The command word itself is read as the policy reads one today, so each spelling of the shell is standard here.
    assert skill_command_problems(tmp_path, {"curl"}, {"bash", "bash.exe", "BASH", "env", "find"}) == [
        "skill beta runs curl without declaring it in tools"
    ]


# A tool's own name, or the shell a Python list starts, in another case is in no catalogue, so it fails whether or not
# the skill declares the tool; client_command_problems, which reads no `Git` as git, rests on that.
@pytest.mark.parametrize("declared", ["{}", '{"tools": ["curl"]}'], ids=["undeclared", "declared"])
@pytest.mark.parametrize(
    ("script", "text", "spelled"),
    [
        pytest.param("run.sh", "Curl x\n", "Curl", id="a Bash script"),
        pytest.param("run.sh", "xargs Curl\n", "Curl", id="a wrapper's program"),
        pytest.param("run.ps1", "Curl x\n", "Curl", id="a PowerShell script"),
        pytest.param("run.py", 'import subprocess\n\nsubprocess.run(["Curl", "x"])\n', "Curl", id="a Python runner"),
        pytest.param(
            "run.py",
            'import subprocess\n\nsubprocess.run(["/bin/Bash", "-c", "curl x"])\n',
            "Bash",
            id="a shell a Python list starts by its path",
        ),
        pytest.param(
            "run.py",
            'import subprocess\n\nsubprocess.run(["Bash", "-c", "curl x"])\n',
            "Bash",
            id="a shell a Python list starts by its name",
        ),
    ],
)
def test_skill_command_policy_refuses_a_program_spelled_in_another_case_than_the_catalogue(
    tmp_path: Path, script: str, text: str, spelled: str, declared: str
) -> None:
    write_fixture_tree(
        tmp_path,
        {"deploy-meta/beta.json": declared, "skills/beta/SKILL.md": "Beta\n", f"skills/beta/scripts/{script}": text},
    )
    refused = f"skill beta runs {spelled}, which a standard install lacks; see {COMMANDS_DOC}"
    assert refused in skill_command_problems(tmp_path, {"curl"}, {"bash", "xargs"})


# The FAILED line the probe's injected LookupError ends in: run_main's default, which carries the message, or the one
# `failure=failed_kind` writes, which names the kind alone for an entry point whose failure text may quote a private
# repository it read. review-document's `failure=failed_with_notes` writes the default's line followed by the folders a
# build left, which an error with no notes, as the injected one is, leaves as the default's; its own suite holds the
# notes.
FAILED_WITH_MESSAGE = "FAILED LookupError: injected failure\n"
FAILED_KIND_ONLY = "FAILED LookupError\n"


def runner_failure_line(block: ast.If) -> str:
    """The FAILED line a `__main__` block's run_main call ends the injected failure with: kind-only when it passes
    `failure=failed_kind`, by that name or as an attribute, the default when it passes `failure=failed_with_notes` or
    nothing. A `failure` given anything else is refused, so a new formatter is named here before an entry point uses
    it."""
    for node in ast.walk(block):
        if not (
            isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", None)) == "run_main"
        ):
            continue
        for keyword in node.keywords:
            if keyword.arg != "failure":
                continue
            value = keyword.value
            formatter = getattr(value, "id", getattr(value, "attr", None))
            if formatter == "failed_kind":
                return FAILED_KIND_ONLY
            if formatter == "failed_with_notes":
                return FAILED_WITH_MESSAGE
            raise AssertionError(f"run_main is given failure={ast.unparse(value)}, which this test does not know")
    return FAILED_WITH_MESSAGE


# Each spelling of a __main__ block's run_main call, and the line the injected failure ends in, or None for a formatter
# runner_failure_line refuses.
RUNNER_SPELLINGS: tuple[tuple[str, str | None], ...] = (
    ("run_main(main)", FAILED_WITH_MESSAGE),
    ("run_main(lambda: main(sys.argv[1:]))", FAILED_WITH_MESSAGE),
    ("run_main(main, failure=failed_kind)", FAILED_KIND_ONLY),
    ("console.run_main(main, failure=console.failed_kind)", FAILED_KIND_ONLY),
    ("run_main(main, failure=failed_with_notes)", FAILED_WITH_MESSAGE),
    ("run_main(main, failure=print)", None),
)


class EntryPointRunnerTests(unittest.TestCase):
    def test_every_entry_point_turns_a_failure_into_a_failed_line_and_ctrl_c_into_exit_130(self) -> None:
        # The policy proves each block starts with the runner; this runs each block as written with its main failing.
        # The line each spelling of the call ends in, read as the entry points below are; these share the test, since
        # the suite's shards are full and a test of their own would deal this one beside others.
        for spelling, expected_line in RUNNER_SPELLINGS:
            with self.subTest(spelling=spelling):
                block = main_blocks(ast.parse(f"if __name__ == '__main__':\n    {spelling}\n"))[0]
                if expected_line is None:
                    with self.assertRaisesRegex(AssertionError, "failure=print"):
                        runner_failure_line(block)
                else:
                    self.assertEqual(expected_line, runner_failure_line(block))
        entry_points = entry_points_with_a_main_block()
        self.assertIn(REPOSITORY_ROOT / "deploy.py", [path for path, _ in entry_points])
        blocks = {
            (path, line): next(
                block for block in main_blocks(ast.parse(path.read_text(encoding="utf-8"))) if block.lineno == line
            )
            for path, line in entry_points
        }
        expected = {place: runner_failure_line(block) for place, block in blocks.items()}
        # Both lines are held: deploy.py ends with the message, and the context probe with the kind alone.
        lines_of = {
            entry: sorted(line_ for (path, _), line_ in expected.items() if path == REPOSITORY_ROOT / entry)
            for entry in ("deploy.py", "tools/context_probe.py")
        }
        self.assertEqual({"deploy.py": [FAILED_WITH_MESSAGE], "tools/context_probe.py": [FAILED_KIND_ONLY]}, lines_of)
        for path, line in entry_points:
            name = path.relative_to(REPOSITORY_ROOT).as_posix()
            with self.subTest(entry_point=name):
                result = subprocess.run(
                    [sys.executable, "-B", "-c", ENTRY_POINT_PROBE, str(path), str(line)],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    stdin=subprocess.DEVNULL,
                    cwd=REPOSITORY_ROOT,
                    timeout=120,
                    check=False,
                )
                self.assertEqual(0, result.returncode, result.stderr)
                self.assertEqual(
                    [[1, expected[(path, line)], ""], [130, "FAILED interrupted\n", ""]],
                    json.loads(result.stdout),
                )


STARTS_OUTSIDE = "outside its runner"
UNREAD = "cannot read the program"
NO_MODULE_READ = "no Python module was read, so the checker command policy could not judge anything"

# Each module that starts a checker some way the policy must see, the problem it must report, and the forms it passes.
CHECKER_ROWS: dict[str, tuple[str, str | None]] = {
    "tools/shell_string.py": (
        "import subprocess\n\ndef run(p):\n    subprocess.run(f'shellcheck {p}', shell=True)\n",
        f"starts shellcheck {STARTS_OUTSIDE}",
    ),
    "tools/split_string.py": (
        "import shlex\nimport subprocess\n\ndef run(p):\n    subprocess.run(shlex.split('shellcheck -x') + [p])\n",
        f"starts shellcheck {STARTS_OUTSIDE}",
    ),
    "tools/bash_c_fstring.py": (
        "import subprocess\n\ndef run(p):\n    subprocess.run(['bash', '-c', f'shellcheck {p}'])\n",
        f"starts shellcheck {STARTS_OUTSIDE}",
    ),
    "tools/neutral_program.py": (
        "import subprocess\n\ndef run(program, p):\n    subprocess.run([program, '--format=gcc', p])\n",
        UNREAD,
    ),
    "tools/attribute_program.py": (
        "import subprocess\n\ndef run(lint, p):\n    subprocess.run([lint.binary, p])\n",
        UNREAD,
    ),
    # The known-failure job's program, and any other program directly under tests/, runs in Validation as the runner
    # does, so a checker it starts, or a program it names in a form the reader cannot read, is refused the same way.
    "tests/known_failure_issues.py": (
        "import subprocess\n\nsubprocess.run(['ruff', 'check', '.'])\n",
        f"starts ruff {STARTS_OUTSIDE}",
    ),
    "tests/new_program.py": ("import subprocess\n\ndef run(program):\n    subprocess.run([program])\n", UNREAD),
    "tools/environment_unpassed.py": (
        "from deployer import platform_support, render\n\n"
        "def run(p):\n    environment = render.SHELLCHECK_ENVIRONMENT\n    platform_support.run_tool(['git', p])\n",
        "names SHELLCHECK_ENVIRONMENT outside the shellcheck runner",
    ),
    "tools/module_level_builder.py": (
        "from subprocess import run\n\nfrom deployer import render\n\n"
        "run(render.shellcheck_command('shellcheck', 'x.sh'))\n",
        UNREAD,
    ),
    "tools/run_tool_literal.py": (
        "from deployer import platform_support\n\ndef run(p):\n    platform_support.run_tool(['shellcheck', p])\n",
        f"starts shellcheck {STARTS_OUTSIDE}",
    ),
    "tools/located_shellcheck.py": (
        "import shutil\nimport subprocess\n\ndef run(p):\n    subprocess.run([shutil.which('shellcheck'), p])\n",
        f"starts shellcheck {STARTS_OUTSIDE}",
    ),
    "tests/validation/ruff_job.py": (
        "from job_pool import run_process\n\ndef run():\n    run_process(['ruff', 'check', '.'])\n",
        f"starts ruff {STARTS_OUTSIDE}",
    ),
    "tests/validation/ruff_module.py": (
        "import subprocess\nimport sys\n\ndef run():\n    subprocess.run([sys.executable, '-m', 'ruff', 'check'])\n",
        f"starts ruff {STARTS_OUTSIDE}",
    ),
    "tests/validation/ruff_options.py": (
        "from toolchain import RUFF_OPTIONS\n\ndef options():\n    return [*RUFF_OPTIONS]\n",
        "names RUFF_OPTIONS outside the ruff runner",
    ),
    "deployer/mypy_program.py": (
        "import subprocess\n\ndef run():\n    subprocess.run(['mypy', '.'])\n",
        f"starts mypy {STARTS_OUTSIDE}",
    ),
    "deployer/mypy_module.py": (
        "import subprocess\nimport sys\n\ndef run():\n    subprocess.run([sys.executable, '-m', 'mypy', '.'])\n",
        f"starts mypy {STARTS_OUTSIDE}",
    ),
    "tools/mypy_environment.py": (
        "import os\n\nfrom toolchain import MYPY_ENVIRONMENT\n\n"
        "def run():\n    return {**os.environ, **MYPY_ENVIRONMENT}\n",
        "names MYPY_ENVIRONMENT outside the mypy runner",
    ),
    "tools/mypy_api.py": (
        "from mypy import api\n\ndef run():\n    api.run(['.'])\n",
        "imports mypy, which would run it in this process",
    ),
    "tools/mypy_module.py": (
        "import mypy.api\n\ndef run():\n    mypy.api.run(['.'])\n",
        "imports mypy, which would run it in this process",
    ),
    "tools/mypy_importlib.py": (
        "import importlib\n\ndef run():\n    importlib.import_module('mypy.api').run(['.'])\n",
        "imports mypy, which would run it in this process",
    ),
    "tools/mypy_importlib_name.py": (
        "import importlib\n\ndef run():\n    importlib.import_module(name='mypy.api').run(['.'])\n",
        "imports mypy, which would run it in this process",
    ),
    "tools/ruff_dunder.py": (
        "def run():\n    return __import__('ruff')\n",
        "imports ruff, which would run it in this process",
    ),
    "tools/ruff_from_main.py": (
        "from ruff.__main__ import find_ruff_bin\n\nPROGRAM = find_ruff_bin()\n",
        "imports ruff, which would run it in this process",
    ),
    "tools/bash_syntax.py": (
        "import subprocess\n\ndef run(p):\n    subprocess.run(['bash', '-n', p])\n",
        f"starts bash -n {STARTS_OUTSIDE}",
    ),
    "tools/script_analyzer.py": (
        "SCRIPT = 'Invoke-ScriptAnalyzer -Path $env:TARGET -Severity Warning'\n",
        "runs PSScriptAnalyzer outside tests/validation/shell_targets.py:SCRIPT_ANALYZER_RUN",
    ),
    "skills/alpha/scripts/lint.py": (
        "import subprocess\n\ndef run(p):\n    subprocess.run(['shellcheck', p])\n",
        f"starts shellcheck {STARTS_OUTSIDE}",
    ),
    # The forms the policy passes: each checker's own runner, a command it reads that runs no checker, a command it
    # cannot read whose module says why, the command's name alone, and a regression suite's expected command lines.
    "deployer/render.py": (
        "from . import platform_support\n\n"
        "SHELLCHECK_ENVIRONMENT = {'SHELLCHECK_OPTS': ''}\n"
        "COMMANDS_ALLOWED = {\n"
        "    'shellcheck_command': 'builds the line for the runner',\n"
        "    'run_shellcheck': 'starts the ShellCheck its caller located',\n"
        "    'run_bash_syntax_check': 'starts the Bash its caller located',\n"
        "}\n\n"
        "def shellcheck_command(shellcheck, *arguments):\n    return [shellcheck, '--norc', *arguments]\n\n"
        "def run_shellcheck(shellcheck, *arguments):\n"
        "    return platform_support.run_tool(shellcheck_command(shellcheck, *arguments), SHELLCHECK_ENVIRONMENT)\n\n"
        "def run_bash_syntax_check(bash, path):\n    return platform_support.run_tool([bash, '-n', path])\n",
        None,
    ),
    "tests/validation/toolchain.py": (
        "from job_pool import run_process\n\nfrom deployer import render\n\n"
        "RUFF_OPTIONS = ('--no-respect-gitignore',)\nMYPY_ENVIRONMENT = {'MYPYPATH': ''}\n"
        "COMMANDS_ALLOWED = {\n"
        "    'shellcheck_job': 'starts the ShellCheck its caller located',\n"
        "    'bash_syntax_job': 'starts the Bash its caller located',\n"
        "    'ruff_job': 'starts the ruff its caller located',\n"
        "    'mypy_job': 'starts the mypy its caller located',\n"
        "}\n\n"
        "def shellcheck_job(shellcheck, *arguments):\n"
        "    run_process(render.shellcheck_command(shellcheck, *arguments), render.SHELLCHECK_ENVIRONMENT)\n\n"
        "def bash_syntax_job(bash, path):\n    run_process([bash, '-n', path])\n\n"
        "def ruff_job(ruff, subcommand, targets, cwd):\n"
        "    run_process([ruff, *subcommand, *RUFF_OPTIONS, *targets], cwd=cwd)\n\n"
        "def find_ruff():\n    from ruff.__main__ import find_ruff_bin\n\n    return find_ruff_bin()\n\n"
        "def mypy_job(mypy, configuration, arguments, cwd):\n"
        "    run_process([mypy, '--config-file', str(configuration), *arguments], MYPY_ENVIRONMENT, cwd=cwd)\n",
        None,
    ),
    "tests/validation/shell_targets.py": (
        "SCRIPT_ANALYZER_RUN = (\n    'foreach ($t in $targets) { '\n"
        "    'Invoke-ScriptAnalyzer -Path $t -Settings @{} -Severity Warning, Error }'\n)\n",
        None,
    ),
    "tools/readable.py": (
        "import subprocess\n\nCOMMANDS_ALLOWED = {'run_located': 'starts the program its caller located'}\n\n"
        "def run(p):\n    subprocess.run(['git', 'status', p])\n\n"
        "def run_located(program):\n    subprocess.run([program, '--version'])\n\n"
        "NAME = 'Invoke-ScriptAnalyzer'\n",
        None,
    ),
    # A suite, a suite's helper below tests/, and a fixture are not programs Validation runs, so the policy reads
    # none of them, and a listing of one alone says it read nothing.
    "tests/validation/test_expected.py": (
        "import subprocess\n\ndef test_it():\n    subprocess.run(['shellcheck', 'x.sh'])\n",
        NO_MODULE_READ,
    ),
    "tests/test_program.py": (
        "import subprocess\n\nsubprocess.run(['ruff', 'check', '.'])\n\n"
        "def run(program):\n    subprocess.run([program])\n",
        NO_MODULE_READ,
    ),
    "tests/support/helper.py": (
        "import subprocess\n\nsubprocess.run(['ruff', 'check', '.'])\n\n"
        "def run(program):\n    subprocess.run([program])\n",
        NO_MODULE_READ,
    ),
    "tests/fixtures/sample/program.py": (
        "import subprocess\n\nsubprocess.run(['ruff', 'check', '.'])\n\n"
        "def run(program):\n    subprocess.run([program])\n",
        NO_MODULE_READ,
    ),
}


class CheckerCommandFixtures(unittest.TestCase):
    def problems(self, files: dict[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_fixture_tree(root, files)
            return skill_scripts.checker_command_problems(root, [root / name for name in files])

    def test_each_way_of_starting_a_checker_outside_its_runner_is_refused_and_each_runner_passes(self) -> None:
        for name, (source, expected) in CHECKER_ROWS.items():
            with self.subTest(module=name):
                problems = self.problems({name: source})
                if expected is None:
                    self.assertEqual([], problems)
                elif expected == NO_MODULE_READ:
                    self.assertEqual([expected], problems)
                else:
                    self.assertTrue(problems, "the policy reported nothing")
                    self.assertTrue(all(problem.startswith(f"{name}:") for problem in problems), problems)
                    self.assertIn(expected, " ".join(problems))

    def test_a_script_analyzer_run_without_its_settings_is_refused(self) -> None:
        # PowerShell takes a parameter's name in any case, but the policy reads the runner's settings as written, so
        # they written in another case are refused, which fails closed, and the exact settings pass.
        for settings, refused in (
            ("", True),
            ("-Settings @{} ", False),
            ("-settings @{} ", True),
            ("-SETTINGS @{} ", True),
        ):
            with self.subTest(settings=settings):
                runner = f"SCRIPT_ANALYZER_RUN = 'Invoke-ScriptAnalyzer -Path $t {settings}-Severity Warning, Error'\n"
                self.assertEqual(
                    [
                        "tests/validation/shell_targets.py: SCRIPT_ANALYZER_RUN runs PSScriptAnalyzer without "
                        "-Settings @{}, so a settings file beside a target or in the working folder is read"
                    ]
                    if refused
                    else [],
                    self.problems({"tests/validation/shell_targets.py": runner}),
                )

    def test_a_runner_reached_through_an_alias_the_reader_cannot_resolve_is_refused(self) -> None:
        source = "import subprocess\n\nrunner = subprocess.run if True else None\n\ndef go():\n    runner(['git'])\n"
        problems = self.problems({"tools/alias.py": source})
        self.assertTrue(problems)
        self.assertTrue(all(problem.startswith("tools/alias.py:") for problem in problems), problems)


def test_bash_s_options_are_its_manual_s_invocation_letters() -> None:
    # bash's manual, Invocation: the set builtin's single-letter options and -c, -i, -l, -r, -s, and -D, and -o and -O,
    # which take an option's name; its syntax check is -n or -o noexec.
    assert frozenset("abefhkmnptuvxBCEHPT") | frozenset("cilrsD") == skill_scripts.BASH_SHORT_FLAGS
    assert frozenset({"o", "O"}) == command_wrappers.SHELL_ARGUMENT_LETTERS
    assert (skill_scripts.BASH_SYNTAX_CHECK, skill_scripts.BASH_SYNTAX_CHECK_OPTION) == ("n", ("o", "noexec"))
    assert skill_scripts.MYPY_PROGRAMS == ("mypy", "dmypy")


# A checker start is read as the program that starts it reads its words: Python's -m joined to its module or behind
# short flags, bash's -n in a bundle of its own letters or as -o noexec, mypy by its package, and PSScriptAnalyzer's
# command in any case, as PowerShell resolves it. A program known only at run time is read as either, which fails
# closed.
@pytest.mark.parametrize(
    ("command", "expected"),
    [
        pytest.param("[sys.executable, '-mruff', 'check']", "starts ruff", id="-mruff"),
        pytest.param("[sys.executable, '-Im', 'ruff', 'check']", "starts ruff", id="-Im ruff"),
        pytest.param("[sys.executable, '-Bmruff', 'check']", "starts ruff", id="-Bmruff"),
        pytest.param("[sys.executable, '-I', '-mmypy', '.']", "starts mypy", id="-I -mmypy"),
        pytest.param("[sys.executable, '-m', 'mypy.dmypy', 'run']", "starts mypy", id="-m mypy.dmypy"),
        pytest.param("[sys.executable, '-m', 'ruff.__main__', 'check']", "starts ruff", id="-m ruff.__main__"),
        pytest.param("['dmypy', 'run', '--', '.']", "starts mypy", id="dmypy"),
        pytest.param("['Ruff', 'check']", "starts ruff", id="Ruff in another case"),
        pytest.param("['bash', '-en', 'x.sh']", "starts bash -n", id="bash -en"),
        pytest.param("['bash', '-xn', 'x.sh']", "starts bash -n", id="bash -xn"),
        pytest.param("['sh', '-ne', 'x.sh']", "starts bash -n", id="sh -ne"),
        pytest.param("['bash', '-o', 'noexec', 'x.sh']", "starts bash -n", id="bash -o noexec"),
        pytest.param("['bash', '-eo', 'noexec', 'x.sh']", "starts bash -n", id="bash -eo noexec"),
        # Each -o or -O in a bundle takes the next word in turn as its name.
        pytest.param("['bash', '-Oo', 'extglob', 'noexec', 'x.sh']", "starts bash -n", id="bash -Oo extglob noexec"),
        pytest.param("['BASH', '-n', 'x.sh']", "starts bash -n", id="BASH in another case"),
        # bash's -c is read in a bundle of its letters or after other options, the script its first argument.
        pytest.param("['bash', '-ec', 'ruff check .']", "starts ruff", id="bash -ec"),
        pytest.param("['bash', '-e', '-c', 'ruff check .']", "starts ruff", id="bash -e -c"),
        pytest.param("['bash', '-xc', 'ruff check .']", "starts ruff", id="bash -xc"),
        pytest.param("['bash', '-o', 'pipefail', '-c', 'mypy .']", "starts mypy", id="bash -o pipefail -c"),
        pytest.param("['sh', '-ce', 'shellcheck x.sh']", "starts shellcheck", id="sh -ce"),
        pytest.param("[program, '-ec', 'ruff check .']", "starts ruff", id="unknown program -ec"),
        pytest.param("['bash', '-ec', 'echo ruff']", None, id="bash -ec naming no checker"),
        # A program known only at run time may be Python or bash, so its words are read as either's.
        pytest.param("[program, '-mruff', 'check']", "starts ruff", id="unknown program -mruff"),
        pytest.param("[program, '-en', 'x.sh']", "starts bash -n", id="unknown program -en"),
        pytest.param(
            "['pwsh', '-NoProfile', '-Command', 'invoke-scriptanalyzer -Path x.ps1']",
            "runs PSScriptAnalyzer outside",
            id="invoke-scriptanalyzer",
        ),
        pytest.param(
            "['pwsh', '-Command', 'INVOKE-SCRIPTANALYZER -Path x.ps1']",
            "runs PSScriptAnalyzer outside",
            id="INVOKE-SCRIPTANALYZER",
        ),
        # Words the starting program does not read as a checker start pass.
        pytest.param("['git', 'commit', '-am', 'ruff']", None, id="git commit -am ruff"),
        pytest.param("[sys.executable, '-W', 'mypy', 'x.py']", None, id="-W takes mypy as its value"),
        pytest.param("['bash', '+n', 'x.sh']", None, id="bash +n"),
        # bash refuses -onoexec, since -o takes the next word as its name, but the bundle holds n, read as -n.
        pytest.param("['bash', '-onoexec', 'x.sh']", "starts bash -n", id="bash -onoexec holds n"),
        pytest.param("['bash', '-e', '-o', 'pipefail', 'x.sh']", None, id="bash -o pipefail"),
        pytest.param("['bash', '-O', 'noexec', 'x.sh']", None, id="bash -O names a shopt option"),
        pytest.param("[program, '-NoProfile', '-NonInteractive', '-File', 'x.ps1']", None, id="-NonInteractive"),
        pytest.param("['mypyc', 'x.py']", "starts mypy", id="mypyc is read as mypy, which fails closed"),
    ],
)
def test_a_checker_start_is_read_as_its_program_reads_its_words(command: str, expected: str | None) -> None:
    source = f"import subprocess\nimport sys\n\ndef run(program):\n    subprocess.run({command})\n"
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        write_fixture_tree(root, {"tools/start.py": source})
        problems = skill_scripts.checker_command_problems(root, [root / "tools/start.py"])
    if expected is None:
        assert [problem for problem in problems if "cannot read the program" not in problem] == []
    else:
        assert any(problem.startswith("tools/start.py:5 ") and expected in problem for problem in problems), problems


# The declared-tool policy reads the program Bash's time keyword times past the keyword's options, so a tool a skill
# runs under `time -p` is held to its declaration as one it runs directly is.
@pytest.mark.parametrize("script", ["time -p jq .", "time -p -- jq .", "! time -p jq ."])
def test_the_command_policy_holds_the_program_the_time_keyword_times_to_its_declaration(script: str) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(
            root,
            {
                "deploy-meta/alpha.json": "{}",
                "skills/alpha/SKILL.md": "# alpha\n",
                "skills/alpha/scripts/tool.sh": f"{script}\n",
            },
        )
        doc = '"Commands skills may run" in docs/adding-a-skill.md'
        assert skill_command_problems(root, {"gh"}, {"git"}) == [
            f"skill alpha runs jq, which a standard install lacks; see {doc}"
        ]


def test_command_policies_name_a_tools_list_of_another_kind_and_read_a_null_one_as_none(tmp_path: Path) -> None:
    write_fixture_tree(
        tmp_path,
        {
            "deploy-meta/alpha.json": json.dumps({"tools": "gh", "optional_tools": [1]}),
            "deploy-meta/beta.json": json.dumps({"tools": None, "optional_tools": None}),
            "skills/alpha/SKILL.md": "# alpha\n",
            "skills/beta/SKILL.md": "# beta\n",
        },
    )
    assert skill_command_problems(tmp_path, {"gh"}, {"git", "python"}) == [
        "deploy-meta/alpha.json tools is not a list of names, which the deployer refuses",
        "deploy-meta/alpha.json optional_tools is not a list of names, which the deployer refuses",
    ]
    assert optional_tool_placement_problems(tmp_path, {"gh"}) == [
        "deploy-meta/alpha.json tools is not a list of names, which the deployer refuses"
    ]


@pytest.mark.parametrize(
    ("policy", "what", "name"),
    [
        pytest.param(client_command_problems, "skill script", "client command", id="client command"),
        pytest.param(console_setup_problems, "program", "console setup", id="console setup"),
        pytest.param(gh_filter_problems, "skill script", "gh filter", id="gh filter"),
        pytest.param(print_choke_point_problems, "skill script", "print choke point", id="print choke point"),
        pytest.param(script_contract_problems, "skill script", "script contract", id="script contract"),
        pytest.param(
            secret_named_function_problems, "module this policy reads", "secret-named function", id="secret name"
        ),
        pytest.param(
            temporary_folder_problems, "script or module this policy reads", "temporary folder", id="temporary folder"
        ),
    ],
)
def test_a_script_policy_whose_filter_keeps_no_script_says_so(
    policy: Callable[[Path], list[str]], what: str, name: str, tmp_path: Path
) -> None:
    left_out = {"skills/demo/scripts/test_run.py": "def test_a():\n    pass\n", "skills/demo/scripts/table.json": "{}"}
    write_fixture_tree(tmp_path, {"skills/demo/SKILL.md": "# demo\n", **left_out})
    assert policy(tmp_path) == [f"no {what} was read, so the {name} policy could not judge anything"]
