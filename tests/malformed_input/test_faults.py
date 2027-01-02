"""Every entry point's every command is driven under the environment faults it can meet, or named as not run, and
the harness that runs them does what it promises.

tests/validation/exit_tables.py finds the entry points by reading the code: a module whose `__main__` block calls
run_main, so a new one is held here from the pull request that adds it. faults.py drives each of its commands, its
argparse subcommands read from the code, or names it in FAULTS_NOT_RUN with the reason the harness cannot drive it.
fault_table.py names the faults: a file the command reads made unreadable, put in a directory's place, removed, replaced
by a symbolic link to nothing, or given a stat that raises, a file the command changes made read-only, put in a
directory's place, or held in a folder made read-only, and git exiting 128, git timing out, and gh failing; a member of
a record of another type is the content corpus's, test_malformed_input.py's field cases. The runs themselves are the
suites test_faults_<group>.py, one per group of faults, each judged by fault_check.py; the tests below show the harness
stopping and judging a run. The faults a command meets only after its first step are later_faults.py's, whose harness
test_later_faults.py shows.
"""

from __future__ import annotations

import ast
import atexit
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "validation"))

import corpus
import exit_tables
import fault_check
import fault_runner
import faults
import file_lock
import known_failures
from fault_check import (
    REPOSITORY,
    TRACEBACK,
    changes,
    environment,
    evidence,
    judged,
    less_lock_files,
    named_another_kind,
    nowhere,
    placed,
    reached_at,
    read_as_absent,
    restored,
    run_entry,
    run_ids,
    stopped_part_way,
    written_through,
)
from fault_table import (
    CHANGE_FAULTS,
    DIRECTORY,
    FAULTS,
    FIFO,
    FILE_FAULTS,
    FILE_FOR_FOLDER,
    FOLDER_FAULTS,
    GH_FAILURE,
    GH_FAULTS,
    GIT_EXIT,
    GIT_FAULTS,
    GIT_TIMEOUT,
    LINK_TO_NOTHING,
    MISSING,
    READ_ONLY,
    READ_ONLY_FOLDER,
    STAT_RAISES,
    UNREADABLE,
    WRITE_FAILS,
    WRITE_FAULTS,
    Driver,
    Fixture,
    git_environment,
)
from test_permission_denial import can_deny_access, makes_file_links
from validation_support import CallableResolver

# Leaves out a run whose fault refuses root nothing on Linux and macOS, where no mode stops root.
DENIABLE = pytest.mark.skipif(not can_deny_access(), reason="a mode refuses root nothing on Linux and macOS")
# Leaves out a test that makes a symbolic link where Windows lets the account make none.
LINKABLE = pytest.mark.skipif(not makes_file_links(), reason="Windows withholds the privilege a link needs")

SKIP_ALLOWED = {
    "<module>": "DENIABLE leaves out, for root on Linux and macOS, a run whose fault refuses root nothing there, so "
    "that its outcome never depends on who runs it, as test_permission_denial.can_deny_access reads the user; and "
    "LINKABLE a test that makes a link where test_permission_denial.makes_file_links finds that Windows withholds the "
    "privilege",
}

ENTRIES = {entry.name: entry for entry in exit_tables.entry_points(REPOSITORY)}


def commands(entry: exit_tables.EntryPoint) -> set[str]:
    """An entry point's argparse subcommands, read from its code, or, for one that parses no command line itself, from
    each module where the code its main reaches parses one, as deploy.py's deployer does: each name given to
    add_parser, as a literal, as the variable of the loop over literals that holds the call, or as the argument a
    module's own wrapper of add_parser is given; and "" for one that has none, or whose subcommand is optional."""
    found: set[str] = set()
    optional = False
    reader = exit_tables.read_codes(REPOSITORY, entry)
    for path in {entry.path} if entry.path in reader.parsing else {entry.path, *reader.parsing}:
        tree = reader.modules[path].tree
        for loop in ast.walk(tree):
            if isinstance(loop, ast.For) and isinstance(loop.iter, ast.Tuple | ast.List):
                used = set(parser_arguments(loop))
                for position, target in loop_names(loop.target):
                    if target in used:
                        found.update(loop_values(loop.iter, position))
        found.update(argument for argument in parser_arguments(tree) if isinstance(argument, Literal))
        found.update(wrapped_parsers(tree))
        optional = optional or any(
            isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
            and call.func.attr == "add_subparsers"
            and not any(
                keyword.arg == "required" and isinstance(keyword.value, ast.Constant) and keyword.value.value is True
                for keyword in call.keywords
            )
            for call in ast.walk(tree)
        )
    return found | {""} if optional or not found else found


def wrapped_parsers(tree: ast.Module) -> set[str]:
    """The subcommands a module names through a function of its own that passes one of its parameters to add_parser:
    each literal, or module constant bound to one, that a call of it gives in that parameter's place."""
    constants = module_strings(tree)
    wrappers: dict[str, int] = {}
    for function in tree.body:
        if isinstance(function, ast.FunctionDef):
            names = [argument.arg for argument in function.args.args]
            for each in parser_arguments(function):
                if each in names:
                    wrappers[function.name] = names.index(each)
    found: set[str] = set()
    for call in ast.walk(tree):
        if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id in wrappers:
            position = wrappers[call.func.id]
            given = call.args[position] if position < len(call.args) else None
            if isinstance(given, ast.Constant) and isinstance(given.value, str):
                found.add(given.value)
            elif isinstance(given, ast.Name):
                found.update(constants.get(given.id, set()))
    return found


def module_strings(tree: ast.Module) -> dict[str, set[str]]:
    """Each name the module's own scope binds only to string literals, as Python scopes names, with every literal it is
    given. A name the scope binds in any other way, a definition or an import among them, is left out."""
    bindings = CallableResolver(tree).scopes[id(tree)].bindings
    found: dict[str, set[str]] = {}
    for name, values in bindings.items():
        literals = {value.value for value in values if isinstance(value, ast.Constant) and isinstance(value.value, str)}
        if literals and all(isinstance(value, ast.Constant) and isinstance(value.value, str) for value in values):
            found[name] = literals
    return found


def loop_names(target: ast.expr) -> list[tuple[int | None, str]]:
    """Each name a loop binds, with its place in the tuple the loop unpacks, or None for a loop over single values."""
    if isinstance(target, ast.Name):
        return [(None, target.id)]
    if isinstance(target, ast.Tuple):
        return [(index, each.id) for index, each in enumerate(target.elts) if isinstance(each, ast.Name)]
    return []


def loop_values(values: ast.Tuple | ast.List, position: int | None) -> list[str]:
    """The literal strings a loop over values binds to the name at position: each value, or each tuple's item."""
    items = [
        value
        if position is None
        else (value.elts[position] if isinstance(value, ast.Tuple) and position < len(value.elts) else None)
        for value in values.elts
    ]
    return [item.value for item in items if isinstance(item, ast.Constant) and isinstance(item.value, str)]


class Literal(str):
    """A subcommand named by a literal, told apart from a loop variable's name."""


def parser_arguments(node: ast.AST) -> list[str]:
    """What each add_parser call below node names: a literal as a Literal, a variable by its name."""
    found: list[str] = []
    for call in ast.walk(node):
        if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == "add_parser":
            first = call.args[0] if call.args else None
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                found.append(Literal(first.value))
            elif isinstance(first, ast.Name):
                found.append(first.id)
    return found


def test_every_command_of_every_entry_point_is_driven_or_named_not_run() -> None:
    driven = {(driver.entry, driver.command) for driver in faults.DRIVERS}
    missing = [
        f"{name} {command}".strip()
        for name, entry in ENTRIES.items()
        if name not in faults.FAULTS_NOT_RUN
        for command in sorted(commands(entry))
        if (name, command) not in driven and f"{name} {command}".strip() not in faults.FAULTS_NOT_RUN
    ]
    assert missing == [], "add a driver for each to its area's faults_*.py, or name it in FAULTS_NOT_RUN with why"


WRAPPER = "def add(subparsers, name):\n    subparsers.add_parser(name)\n\n\nadd(parsers, COMMAND)\n"


@pytest.mark.parametrize(
    ("binding", "read"),
    [
        ('COMMAND = "list"\n', {"list"}),
        ('COMMAND: str = "list"\n', {"list"}),
        ('if sys.platform == "win32":\n    COMMAND = "list"\nelse:\n    COMMAND = "show"\n', {"list", "show"}),
        ('try:\n    COMMAND = "list"\nexcept ImportError:\n    pass\n', {"list"}),
        ('COMMAND = "list"\nCOMMAND, OTHER = "show", x\n', {"list", "show"}),
        # A binding of another form leaves the name unread, never the literal its assignment gives.
        ('COMMAND = "list"\nCOMMAND += "s"\n', set()),
        ('COMMAND = "list"\nCOMMAND, OTHER = shown()\n', set()),
        ('def COMMAND() -> None:\n    pass\n\n\nCOMMAND = "list"\n', set()),
        ('COMMAND = "list"\nmatch x:\n    case {**COMMAND}:\n        pass\n', set()),
        ('COMMAND = "list"\nmatch x:\n    case [*COMMAND]:\n        pass\n', set()),
        ('COMMAND = "list"\nY = [(COMMAND := y) for y in z]\n', set()),
        ('COMMAND = "list"\n\n\ndef change() -> None:\n    global COMMAND\n    COMMAND = shown()\n\n\n', set()),
        # A name another scope binds is another name.
        ('COMMAND = "list"\nY = [1 for COMMAND in z]\n', {"list"}),
        ('COMMAND = "list"\nY = {COMMAND: 1 for COMMAND in z}\n', {"list"}),
        ('COMMAND = "list"\nY = lambda COMMAND: COMMAND\n', {"list"}),
        ('COMMAND = "list"\n\n\ndef change() -> None:\n    COMMAND = shown()\n\n\n', {"list"}),
    ],
)
def test_a_wrapper_s_subcommand_constant_is_read_as_python_binds_it(binding: str, read: set[str]) -> None:
    assert wrapped_parsers(ast.parse(binding + WRAPPER)) == read


def test_each_name_not_run_is_a_command_no_driver_drives() -> None:
    known = {f"{name} {command}".strip() for name, entry in ENTRIES.items() for command in commands(entry)}
    driven = {driver.name for driver in faults.DRIVERS}
    stale = [name for name in faults.FAULTS_NOT_RUN if name not in known | set(ENTRIES) or name in driven]
    assert stale == [], "remove each from FAULTS_NOT_RUN: it names no entry point or command, or a driver drives it"
    unknown = [driver.name for driver in faults.DRIVERS if driver.entry not in ENTRIES or driver.name not in known]
    assert unknown == [], "each driver names an entry point and one of its commands"


def test_drivers_sharing_a_name_are_told_apart_and_a_name_no_other_shares_keeps_its_id() -> None:
    # Two forms of one command, told apart by their first differing argument; three whose first differing argument
    # leaves two alike, told apart by their place; and a driver no other shares a name with, which keeps its plain ID.
    plain = Driver("tools/one.py", "", ("{work}", "HEAD"), git=True)
    naming = Driver("tools/one.py", "", ("--naming", "{work}", "HEAD"), git=True)
    first = Driver("tools/two.py", "", ("--a", "1"), git=True)
    second = Driver("tools/two.py", "", ("--a", "2"), git=True)
    third = Driver("tools/two.py", "", ("--b", "1"), git=True)
    alone = Driver("tools/three.py", "list", ("list",), inputs=("{work}/a.json",))
    runs = [
        (plain, GIT_EXIT, None),
        (naming, GIT_EXIT, None),
        (first, GIT_EXIT, None),
        (second, GIT_EXIT, None),
        (third, GIT_EXIT, None),
        (alone, MISSING, "{work}/a.json"),
    ]
    assert run_ids(runs) == [
        f"tools/one.py {{work}}-{GIT_EXIT}",
        f"tools/one.py --naming-{GIT_EXIT}",
        f"tools/two.py #1-{GIT_EXIT}",
        f"tools/two.py #2-{GIT_EXIT}",
        f"tools/two.py --b-{GIT_EXIT}",
        f"tools/three.py list-{MISSING}-a.json",
    ]


def test_every_run_of_the_corpus_has_its_own_id() -> None:
    runs = fault_check.runs_of(*FAULTS)
    ids = run_ids(runs)
    assert len(ids) == len(set(ids)), "two runs of the corpus share a test ID"


def test_each_driver_runs_a_fault_and_names_only_faults_it_could_run() -> None:
    empty = [driver.name for driver in faults.DRIVERS if not driver.runs()]
    assert empty == [], "a driver runs at least one fault"
    kinds = {
        driver.name: [
            named
            for named in driver.not_run
            for fault, _, path in [named.partition(" ")]
            if fault not in FAULTS or not could_run(driver, fault, path)
        ]
        for driver in faults.DRIVERS
    }
    assert {name: found for name, found in kinds.items() if found} == {}, "not_run names a fault the driver never runs"
    alone = {driver.name: driver.refused_alone for driver in faults.DRIVERS if driver.refused_alone}
    stray = {name: faults_ for name, faults_ in alone.items() if not set(faults_) <= set(CHANGE_FAULTS)}
    assert stray == {}, "refused_alone names only change faults"
    unchanged = [driver.name for driver in faults.DRIVERS if driver.refused_alone and not driver.changes]
    assert unchanged == [], "a driver that refuses a changed file alone lists the files it changes"


def could_run(driver: Driver, fault: str, path: str) -> bool:
    """Whether a driver runs the fault at all, or at the input or changed file `path` names when it names one."""
    places = [
        *(driver.inputs if fault in FILE_FAULTS else ()),
        *((driver.changes[1:] or driver.changes) if fault in CHANGE_FAULTS else ()),
        *(driver.folders if fault in FOLDER_FAULTS else ()),
        *(driver.changes[1:] if fault in WRITE_FAULTS else ()),
    ]
    if path:
        return path in places
    if fault in GIT_FAULTS:
        return driver.git
    if fault in GH_FAULTS:
        return driver.gh
    return bool(places)


def test_a_change_fault_is_placed_once_at_each_file_a_driver_changes_but_the_first() -> None:
    changing = Driver(
        "tools/one.py", "", (), inputs=("{work}/a.json",), changes=("{work}/b.json", "{work}/a.json", "{work}/c.json")
    )
    assert changing.runs() == [
        *((fault, "{work}/a.json") for fault in FILE_FAULTS),
        (READ_ONLY, "{work}/a.json"),
        (READ_ONLY_FOLDER, "{work}/a.json"),
        *((fault, "{work}/c.json") for fault in CHANGE_FAULTS),
        (WRITE_FAILS, "{work}/a.json"),
        (WRITE_FAILS, "{work}/c.json"),
    ]
    excused = Driver(
        "tools/one.py",
        "",
        (),
        changes=("{work}/a.json", "{work}/b.json"),
        not_run={DIRECTORY: "why", f"{READ_ONLY_FOLDER} {{work}}/b.json": "why", WRITE_FAILS: "why"},
    )
    assert excused.runs() == [(READ_ONLY, "{work}/b.json")]
    alone = Driver("tools/one.py", "", (), changes=("{work}/a.json",))
    assert alone.runs() == [(fault, "{work}/a.json") for fault in CHANGE_FAULTS]


def test_a_change_fault_is_placed_at_every_file_a_driver_asks_about_before_github() -> None:
    asking = Driver("tools/one.py", "", (), asked=("{work}/a.json", "{work}/b.json"))
    assert asking.runs() == [(fault, place) for place in asking.asked for fault in CHANGE_FAULTS]


def test_the_folder_s_place_fault_is_placed_at_each_folder_a_driver_names_and_no_other() -> None:
    driver = Driver("tools/one.py", "", (), folders=("{home}/store", "{home}/store/.locks"))
    assert driver.runs() == [(FILE_FOR_FOLDER, "{home}/store"), (FILE_FOR_FOLDER, "{home}/store/.locks")]
    excused = Driver(
        "tools/one.py",
        "",
        (),
        folders=("{home}/store", "{home}/store/.locks"),
        not_run={f"{FILE_FOR_FOLDER} {{home}}/store": "why"},
    )
    assert excused.runs() == [(FILE_FOR_FOLDER, "{home}/store/.locks")]


def test_every_fault_has_the_same_runs_for_root_as_for_any_other_user(monkeypatch: pytest.MonkeyPatch) -> None:
    # A run whose fault refuses root nothing is a skip its suite states, never a run missing from the list.
    monkeypatch.setattr(sys, "platform", "linux")
    found = []
    for user in (0, 1000):
        monkeypatch.setattr(os, "geteuid", lambda user=user: user, raising=False)
        found.append({fault: fault_check.runs_of(fault) for fault in FAULTS})
    assert found[0] == found[1]
    assert all(found[0].values()), found[0]


def test_the_folder_fault_is_reached_at_its_folder_and_named_by_any_entry_of_it(tmp_path: Path) -> None:
    target = tmp_path / "store" / "b.json"
    target.parent.mkdir()
    (target.parent / "a.json").write_bytes(b"{}")
    target.write_bytes(b"{}")
    assert reached_at(READ_ONLY_FOLDER, target) == target.parent
    assert reached_at(READ_ONLY, target) == target
    assert evidence(READ_ONLY_FOLDER, target) == ("store", "a.json", "b.json")
    assert evidence(READ_ONLY, target) == ("b.json",)


@DENIABLE
@pytest.mark.skipif(sys.platform == "win32", reason="Windows gives a folder no permission that refuses a new file")
def test_the_folder_fault_refuses_a_new_file_in_the_folder_and_puts_its_mode_back(tmp_path: Path) -> None:
    # Linux and macOS, where a folder's permission refuses a new file in it to any user but root.
    target = tmp_path / "store" / "b.json"
    target.parent.mkdir()
    target.write_bytes(b"{}")
    mode = stat.S_IMODE(target.parent.stat().st_mode)
    with placed(READ_ONLY_FOLDER, target), pytest.raises(PermissionError):
        (target.parent / "new").write_bytes(b"")
    assert stat.S_IMODE(target.parent.stat().st_mode) == mode
    assert target.read_bytes() == b"{}"


def test_a_file_in_a_folder_s_place_is_there_while_the_run_lasts_and_the_folder_is_back_afterwards(
    tmp_path: Path,
) -> None:
    store = tmp_path / "store"
    (store / "below").mkdir(parents=True)
    (store / "below" / "a.json").write_bytes(b"{}")
    with placed(FILE_FOR_FOLDER, store):
        assert store.read_text(encoding="utf-8") == fault_check.KEPT_TEXT
        assert list(tmp_path.iterdir()) == [store]
        assert store.stat().st_mtime < time.time() - fault_check.KEPT_AGE_SECONDS / 2
    assert (store / "below" / "a.json").read_bytes() == b"{}"
    # A run that took the file for a folder it may remove, and made its own there, leaves none of it behind.
    with placed(FILE_FOR_FOLDER, store):
        store.unlink()
        store.mkdir()
        (store / "own").write_bytes(b"")
    assert [entry.name for entry in store.iterdir()] == ["below"]


def test_a_file_in_the_place_of_a_folder_a_run_would_make_is_gone_afterwards(tmp_path: Path) -> None:
    lock = tmp_path / ".locks" / "resource.lock"
    with placed(FILE_FOR_FOLDER, lock):
        assert lock.read_text(encoding="utf-8") == fault_check.KEPT_TEXT
    assert list(lock.parent.iterdir()) == []
    lock.write_bytes(b"{}")
    with pytest.raises(AssertionError, match="is a file already"), placed(FILE_FOR_FOLDER, lock):
        pass
    assert lock.read_bytes() == b"{}"


# A fixture command that takes what is at the lock's place for a folder it left, removing it, and one that refuses it.
REMOVES = "import os\nif os.path.lexists('store'):\n    os.unlink('store')\nprint('FAILED store is stale')\nreturn 1"
REFUSES = "import os\nos.stat('store')\nprint('FAILED store is not a directory')\nreturn 1"


@pytest.mark.parametrize(("body", "problem"), [(REMOVES, "it changed ['work/store']"), (REFUSES, None)])
def test_a_run_that_removes_the_file_in_a_folder_s_place_fails_though_it_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str, problem: str | None
) -> None:
    main = "".join(f"    {line}\n" for line in body.splitlines())
    (tmp_path / "entry.py").write_text(
        f'"""{FIXTURE_DOCSTRING}"""\n{FIXTURE_HEADER}def main() -> int:\n{main}\n'
        'if __name__ == "__main__":\n    run_main(main)\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(fault_check, "REPOSITORY", tmp_path)
    monkeypatch.setattr(fault_check, "SKILL_CORE", REPOSITORY / fault_check.SKILL_CORE)
    monkeypatch.setattr(fault_check, "shared_checkout", lambda: tmp_path / "checkout")
    driver = Driver("entry.py", "", (), folders=("{work}/store",))
    if problem is None:
        fault_check.check(driver, FILE_FOR_FOLDER, "{work}/store")
        return
    with pytest.raises(AssertionError) as failed:
        fault_check.check(driver, FILE_FOR_FOLDER, "{work}/store")
    assert problem in str(failed.value)


# The harness itself: a fixture entry point, run through fault_runner.py, shows each stop and each injected fault.
FIXTURE_DOCSTRING = "A fixture.\n\nExit status:\n  0  done\n  1  a last line FAILED <reason>\n"
FIXTURE_HEADER = (
    "import sys\nfrom pathlib import Path\nfrom console import run_main\nfrom git_client import GitClient\n"
    "from github_client import GitHubClient\n"
)


def fixture_run(
    body: str, fault: str, target: str | None = None, writable: Path | None = None
) -> tuple[subprocess.CompletedProcess[str], dict[str, Any]]:
    """Run a fixture entry point whose main holds body under the fault, in a throwaway fixture; target names a file
    below the work folder, which exists, and writable the folder the run may write in, the temporary folder unless
    given."""
    with tempfile.TemporaryDirectory(prefix="fault fixture ") as temporary:
        root = Path(temporary).resolve()
        fixture = Fixture(root, root / "home", root / "work", root)
        fixture.home.mkdir()
        fixture.work.mkdir()
        entry = root / "entry.py"
        main = "".join(f"    {line}\n" for line in body.splitlines())
        entry.write_text(
            f'"""{FIXTURE_DOCSTRING}"""\n{FIXTURE_HEADER}def main() -> int:\n{main}    return 0\n'
            'if __name__ == "__main__":\n    run_main(main)\n',
            encoding="utf-8",
        )
        path = fixture.work / target if target else None
        if path is not None:
            path.write_text("text\n", encoding="utf-8")
        with placed(fault, path):
            variables = environment(fixture, Driver("entry.py", "", ()))
            return run_entry(entry, [], fault, path, fixture, variables, writable=writable)


@pytest.mark.parametrize(
    ("body", "stopped"),
    [
        ("import subprocess\nsubprocess.run([sys.executable, '--version'])", "started a program"),
        ("import socket\nsocket.create_connection(('127.0.0.1', 9), timeout=1)", "opened a network connection"),
        (f"Path({str(REPOSITORY / 'never-written.txt')!r}).write_text('x')", "wrote outside the run's folders"),
        (f"Path({str(REPOSITORY / 'never-made')!r}).mkdir()", "changed a path outside the run's folders"),
        ("try:\n    import subprocess\n    subprocess.run(['gh'])\nexcept Exception:\n    pass", "started a program"),
        # Only macOS's ps by its own path is the process probe; a ps PATH finds is any program.
        ("try:\n    import subprocess\n    subprocess.run(['ps'])\nexcept Exception:\n    pass", "started a program"),
        (
            "try:\n    import subprocess\n    subprocess.run(['/usr/bin/ps'])\nexcept Exception:\n    pass",
            "started a program",
        ),
    ],
)
def test_the_runner_stops_a_program_a_connection_and_a_write_outside_the_temporary_folder_past_any_handler(
    body: str, stopped: str
) -> None:
    finished, record = fixture_run(body, GIT_EXIT)
    assert record["stopped"] is not None, finished
    assert record["stopped"].startswith(stopped)
    assert not (REPOSITORY / "never-written.txt").exists()
    assert not (REPOSITORY / "never-made").exists()


@pytest.mark.parametrize(
    ("event", "arguments", "program"),
    [
        ("subprocess.Popen", ("/usr/bin/git", ["git", "status"], None, None), "/usr/bin/git"),
        ("subprocess.Popen", (None, ["git", "status"], None, None), "git"),
        (
            "subprocess.Popen",
            (None, '"C:\\Program Files\\Git\\cmd\\git.exe" status', None, None),
            "C:\\Program Files\\Git\\cmd\\git.exe",
        ),
        ("os.system", (b"git status",), "git"),
        ("os.exec", ("/usr/bin/git", ["git", "status"], None), "/usr/bin/git"),
        ("os.posix_spawn", ("/usr/bin/git", ["git", "status"], None), "/usr/bin/git"),
        ("os.spawn", (os.P_WAIT, "/usr/bin/git", ["git", "status"], None), "/usr/bin/git"),
        ("os.startfile", ("C:\\tools\\git.exe", "open"), "C:\\tools\\git.exe"),
        ("os.fork", (), ""),
        ("os.forkpty", (), ""),
        ("pty.spawn", (("/usr/bin/git", "status"),), "/usr/bin/git"),
        ("_posixsubprocess.fork_exec", ((b"/usr/bin/git", b"/bin/git"), [b"git", b"status"], None), "/usr/bin/git"),
        ("_winapi.CreateProcess", ("C:\\tools\\git.exe", "git status", None), "C:\\tools\\git.exe"),
        (
            "_winapi.CreateProcess",
            (None, '"C:\\Program Files\\Git\\cmd\\git.exe" status', None),
            "C:\\Program Files\\Git\\cmd\\git.exe",
        ),
    ],
)
def test_the_program_a_start_names_is_read_from_each_start_event_s_own_arguments(
    event: str, arguments: tuple[Any, ...], program: str
) -> None:
    # Each audit event lays out its arguments its own way: os.spawn's first is the mode, os.system's its command line.
    assert fault_runner.started_program(event, arguments) == program


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no pty module and forks no process")
@pytest.mark.parametrize(
    ("start", "named"),
    [
        ("import pty; pty.spawn(['/usr/bin/true'])", "true"),
        ("import pty; pty.fork()", "os.forkpty"),
        ("import os; os.forkpty()", "os.forkpty"),
        ("import multiprocessing; multiprocessing.get_context('spawn').Process(target=print).start()", "python"),
    ],
    ids=["pty.spawn", "pty.fork", "os.forkpty", "multiprocessing's spawn"],
)
def test_a_program_started_through_a_terminal_or_multiprocessing_stops_the_run(start: str, named: str) -> None:
    finished, record = fixture_run(start, STAT_RAISES, "input.txt")
    assert record["exit"] == fault_runner.STOPPED, finished
    assert record["stopped"].startswith(f"started a program: {named}"), record


def test_the_hook_compares_two_spellings_of_a_path_as_one_and_still_follows_its_links(tmp_path: Path) -> None:
    # The hook may ask no file system: a probe would list a folder and count as the fault being reached.
    assert fault_runner.key(tmp_path / "Notes.txt") == fault_runner.key(tmp_path / "NOTES.TXT")
    target = tmp_path / "Real Notes.txt"
    target.write_text("text\n", encoding="utf-8")
    link = tmp_path / "Link"
    corpus.link(target, link)
    assert fault_runner.forms(link) == [fault_runner.key(link), fault_runner.key(os.path.realpath(link))]


def test_the_runner_stops_a_program_started_by_os_spawn_past_any_handler() -> None:
    # Windows raises os.spawn; elsewhere os.spawnv forks, then execs in the child, so the fork is what is stopped.
    body = (
        "import os\ntry:\n    os.spawnv(os.P_WAIT, sys.executable, [sys.executable, '--version'])\n"
        "except Exception:\n    pass"
    )
    finished, record = fixture_run(body, GIT_EXIT)
    assert record["stopped"] is not None, finished
    assert record["stopped"].startswith("started a program"), record


def test_the_runner_lets_a_run_start_macos_ps_by_its_own_path_alone() -> None:
    # The process probe of process_identity and job_tree where there is no /proc; on another platform the start
    # fails, which the body passes over, after the runner has judged it.
    body = (
        "try:\n    import subprocess\n    subprocess.run(['/bin/ps', '-o', 'stat=', '-p', '1'])\n"
        "except OSError:\n    pass"
    )
    finished, record = fixture_run(body, GIT_EXIT)
    assert record["stopped"] is None, finished


@pytest.mark.parametrize(
    ("body", "stopped", "name"),
    [
        ("Path({path!r}).write_text('x')", "wrote outside the run's folders", "never-written-nested.txt"),
        ("Path({path!r}).mkdir()", "changed a path outside the run's folders", "never-made-nested"),
    ],
)
def test_the_runner_stops_a_write_in_the_checkout_where_a_folder_the_run_may_write_in_holds_it(
    body: str, stopped: str, name: str
) -> None:
    # The mutation gate runs this suite in a throwaway worktree under the temporary folder, the folder a run may write
    # in; the checkout's parent, which holds it, stands in for that folder here.
    path = REPOSITORY / name
    try:
        finished, record = fixture_run(body.format(path=str(path)), GIT_EXIT, writable=REPOSITORY.parent)
        assert record["stopped"] is not None, finished
        assert record["stopped"].startswith(stopped)
        assert not path.exists()
    finally:
        if path.is_dir():
            path.rmdir()
        path.unlink(missing_ok=True)


def after_a_stop(cleanup: str, handler: str = "except BaseException:") -> str:
    """A fixture body whose first start the runner stops, and whose handler that runs on every exception, Stopped
    among them, runs cleanup before the stop goes on, as a handler that removes what a step made does."""
    lines = "".join(f"    {line}\n" for line in cleanup.splitlines())
    again = "    raise\n" if handler.startswith("except") else ""
    return f"import subprocess\ntry:\n    subprocess.run(['gh'])\n{handler}\n{lines}{again}"


@pytest.mark.parametrize("handler", ["except BaseException:", "except:", "finally:"])
def test_the_runner_stops_a_change_outside_the_run_s_folders_a_handler_makes_after_a_stop(handler: str) -> None:
    path = REPOSITORY / "never-made-after-a-stop"
    try:
        finished, record = fixture_run(after_a_stop(f"Path({str(path)!r}).mkdir()", handler), GIT_EXIT)
        assert record["stopped"] is not None, finished
        assert record["stopped"].startswith("started a program"), record
        assert not path.exists()
    finally:
        if path.is_dir():
            path.rmdir()


def test_the_runner_stops_a_program_a_handler_starts_after_a_stop(tmp_path: Path) -> None:
    # The program would leave a file; the runner judges only its own process, so the file shows the start.
    marker = tmp_path / "started"
    cleanup = f"subprocess.run([sys.executable, '-c', {f'open({str(marker)!r}, "w").close()'!r}])"
    finished, record = fixture_run(after_a_stop(cleanup), GIT_EXIT)
    assert record["stopped"] is not None, finished
    assert not marker.exists()


def test_the_runner_stops_a_connection_a_handler_opens_after_a_stop() -> None:
    # A connection the system completes waits for the listener to take it, so a listener with one waiting shows it.
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
        cleanup = f"import socket\nsocket.create_connection(('127.0.0.1', {port}), timeout=1).close()"
        finished, record = fixture_run(after_a_stop(cleanup), GIT_EXIT)
        assert record["stopped"] is not None, finished
        listener.settimeout(0.5)
        with pytest.raises(TimeoutError):
            listener.accept()[0].close()


@pytest.mark.parametrize(
    ("body", "fault", "target", "said"),
    [
        ("GitClient().output(['status'])", GIT_EXIT, None, "bad config"),
        ("GitClient().output(['status'])", GIT_TIMEOUT, None, "did not finish"),
        ("GitHubClient().json(['api', 'user'], retry=False)", GH_FAILURE, None, "Validation Failed"),
        ("Path('input.txt').stat()", STAT_RAISES, "input.txt", "Permission denied"),
        pytest.param("Path('input.txt').read_text()", UNREADABLE, "input.txt", "input.txt", marks=DENIABLE),
        ("Path('input.txt').read_text()", DIRECTORY, "input.txt", "input.txt"),
        ("Path('input.txt').read_text()", MISSING, "input.txt", "input.txt"),
    ],
)
def test_the_runner_injects_each_fault_and_notes_that_the_run_reached_it(
    body: str, fault: str, target: str | None, said: str
) -> None:
    finished, record = fixture_run(body, fault, target)
    assert record == {"exit": 1, "reached": True, "stopped": None}, finished
    assert finished.stdout.splitlines()[-1].startswith("FAILED"), finished
    assert said in finished.stdout
    work = Path("work") / (target or "")
    assert judged(FIXTURE_DOCSTRING, fault, work if target else None, finished, record) == []


def test_a_run_may_write_to_the_null_device_which_a_program_it_starts_takes_as_a_stream() -> None:
    body = "import os\nwith open(os.devnull, 'w') as sink:\n    sink.write('x')\nPath('input.txt').stat()"
    finished, record = fixture_run(body, STAT_RAISES, "input.txt")
    assert record == {"exit": 1, "reached": True, "stopped": None}, finished


def test_a_run_under_a_fault_other_than_git_s_starts_the_real_git() -> None:
    body = "print(GitClient().output(['--version']).split()[0])\nPath('input.txt').stat()"
    finished, record = fixture_run(body, STAT_RAISES, "input.txt")
    assert record == {"exit": 1, "reached": True, "stopped": None}, finished
    assert finished.stdout.splitlines()[0] == "git"


def test_each_audit_event_the_hook_judges_has_one_branch_and_a_listing_meets_a_missing_file() -> None:
    # An open is judged in a branch of its own, so the listing branch holds only the listings, and its test of a
    # missing file applies to every event it holds.
    branches = [fault_runner.STARTS, {"socket.connect"}, {"open"}, fault_runner.LISTINGS, set(fault_runner.WRITES)]
    events = [event for branch in branches for event in branch]
    assert len(events) == len(set(events)), "an audit event the hook judges in two branches reaches only the first"
    assert {"os.listdir", "os.scandir"} == fault_runner.LISTINGS
    body = "import os\nos.listdir('.')\nprint('FAILED input.txt')\nreturn 1"
    finished, record = fixture_run(body, MISSING, "input.txt")
    assert record == {"exit": 1, "reached": True, "stopped": None}, finished


def test_a_run_that_never_meets_its_fault_is_not_reached() -> None:
    finished, record = fixture_run("print('DONE')", GIT_EXIT)
    assert record == {"exit": 0, "reached": False, "stopped": None}
    assert judged(FIXTURE_DOCSTRING, GIT_EXIT, None, finished, record) == [
        "it never reached the fault: the driver's arguments or inputs do not reach it",
        "it exited 0, as if nothing were wrong",
        "its output never names what failed ('bad config')",
    ]


def ended(stdout: str, stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], 1, stdout, stderr)


def test_a_run_that_never_names_its_fault_has_that_one_problem_whatever_its_lines_say() -> None:
    record = {"exit": 1, "reached": True, "stopped": None}
    for output in ("FAILED not a repository\n", "not a repository\n"):
        assert judged(FIXTURE_DOCSTRING, GIT_EXIT, None, ended(output), record) == [
            "its output never names what failed ('bad config')"
        ], output


@pytest.mark.parametrize(
    ("finished", "record", "problem"),
    [
        (ended("FAILED bad config\n"), {"exit": 1, "reached": True, "stopped": None}, None),
        (ended("", "ERROR: bad config\n"), {"exit": 1, "reached": True, "stopped": None}, None),
        # A remedy line may follow the refusal.
        (ended("ERROR: bad config\nFix the file and rerun.\n"), {"exit": 1, "reached": True, "stopped": None}, None),
        # The line naming what failed is the refusal: FAILED or led by a word the docstring names, never another word.
        (ended("fatal: bad config\n"), {"exit": 1, "reached": True, "stopped": None}, "no line naming what failed"),
        (ended("Cannot read: bad config\n"), {"exit": 1, "reached": True, "stopped": None}, "is its refusal"),
        (ended("NOTICE bad config\n"), {"exit": 1, "reached": True, "stopped": None}, "is its refusal"),
        (ended("FAILED x\nbad config\n"), {"exit": 1, "reached": True, "stopped": None}, "is its refusal"),
        (ended("NOTHING_FOUND\n"), {"exit": 0, "reached": True, "stopped": None}, "it exited 0"),
        (ended("FAILED bad config\n"), {"exit": 3, "reached": True, "stopped": None}, "it exited 3"),
        (ended("FAILED bad config\n"), {"exit": 97, "reached": True, "stopped": "x"}, "the harness stopped it"),
        (ended("FAILED x\n", f"{TRACEBACK}\nbad config"), {"exit": 1, "reached": True, "stopped": None}, "traceback"),
        (ended("FAILED not a repository\n"), {"exit": 1, "reached": True, "stopped": None}, "never names"),
        (ended(""), {"exit": 1, "reached": True, "stopped": None}, "it printed nothing"),
    ],
)
def test_judged_names_each_way_a_run_ends_other_than_a_refusal_of_its_fault(
    finished: subprocess.CompletedProcess[str], record: dict[str, Any], problem: str | None
) -> None:
    # A docstring that names its ERROR lines, so one leads a refusal.
    docstring = (
        f"A fixture that prints an ERROR line for a file it cannot read.\n\n{FIXTURE_DOCSTRING.split(chr(10), 2)[2]}"
    )
    found = judged(docstring, GIT_EXIT, None, finished, record)
    if problem is None:
        assert found == []
    else:
        assert any(problem in each for each in found), found


def test_a_lead_word_is_a_refusal_only_where_the_docstring_names_it() -> None:
    record = {"exit": 1, "reached": True, "stopped": None}
    found = judged(FIXTURE_DOCSTRING, GIT_EXIT, None, ended("", "ERROR: bad config\n"), record)
    assert len(found) == 1, found
    assert found[0].startswith("no line naming what failed is its refusal"), found


@pytest.mark.parametrize("line", ["A snapshot could not be read", "I: could not read the snapshot"])
def test_a_one_letter_capital_that_leads_a_line_is_no_refusal_word(line: str) -> None:
    # Nearly every docstring holds the word "A" or "I", so a prose line they lead is no documented refusal form.
    docstring = f"{FIXTURE_DOCSTRING}  2  A usage error, as I read it, or an ERROR line\n"
    assert not fault_check.refuses(line, docstring, 1)
    assert fault_check.refuses("ERROR: could not read the snapshot", docstring, 1)


def test_argparse_s_usage_error_is_a_refusal_at_exit_2_alone() -> None:
    docstring = f"{FIXTURE_DOCSTRING}  2  a usage error\n"
    usage = ended("", "usage: tool.py [-h]\ntool.py: error: argument --config: bad config\n")
    assert judged(docstring, GIT_EXIT, None, usage, {"exit": 2, "reached": True, "stopped": None}) == []
    found = judged(docstring, GIT_EXIT, None, usage, {"exit": 1, "reached": True, "stopped": None})
    assert len(found) == 1, found
    assert found[0].startswith("no line naming what failed is its refusal"), found
    # Only argparse's own form: a line that merely holds "error:" further on is none.
    other = ended("", "reading bad config: error: it failed\n")
    assert judged(docstring, GIT_EXIT, None, other, {"exit": 2, "reached": True, "stopped": None}) != []


def test_a_refusal_gap_excuses_only_the_refusal_s_form_and_fails_once_the_gap_is_closed() -> None:
    record = {"exit": 1, "reached": True, "stopped": None}
    gap = "#1 gives it a FAILED line"
    assert judged(FIXTURE_DOCSTRING, GIT_EXIT, None, ended("fatal: bad config\n"), record, gap) == []
    assert judged(FIXTURE_DOCSTRING, GIT_EXIT, None, ended("fatal: bad config\n"), {**record, "exit": 0}, gap) == [
        "it exited 0, as if nothing were wrong"
    ]
    assert judged(FIXTURE_DOCSTRING, GIT_EXIT, None, ended("fatal: other\n"), record, gap) == [
        "its output never names what failed ('bad config')"
    ]
    assert judged(FIXTURE_DOCSTRING, GIT_EXIT, None, ended("FAILED bad config\n"), record, gap) == [
        f"its refusal gap is closed, so the driver's refusal_gaps entry goes: {gap}"
    ]


def test_a_driver_names_its_refusal_gap_by_input_before_fault() -> None:
    driver = Driver("e.py", "", (), refusal_gaps={MISSING: "#1 all", f"{DIRECTORY} a.txt": "#2 one"})
    assert driver.refusal_gap(MISSING, "b.txt") == "#1 all"
    assert driver.refusal_gap(DIRECTORY, "a.txt") == "#2 one"
    assert driver.refusal_gap(DIRECTORY, "b.txt") == ""
    assert driver.refusal_gap(GIT_EXIT, None) == ""


def test_each_refusal_gap_names_a_run_its_driver_makes_and_the_issue_that_closes_it() -> None:
    stale = [
        f"{driver.name}: {name}"
        for driver in faults.DRIVERS
        for name in driver.refusal_gaps
        if not any(name in (fault, f"{fault} {path}") for fault, path in driver.runs())
    ]
    assert stale == [], "a refusal gap names no run of its driver"
    # The known-failure check reads each gap from the tables' source, without running them, to hold its issue open
    # and refuse a pull request that closes it while the gap stands, so what it reads is every gap the drivers hold;
    # its reader refuses a reason that does not open with the issue, `#<number> <what the run lacks>`.
    read = sorted((gap.driver, gap.run) for gap in known_failures.refusal_gaps(fault_check.REPOSITORY))
    held = sorted((driver.name, name) for driver in faults.DRIVERS for name in driver.refusal_gaps)
    assert read == held, "the known-failure check reads other refusal gaps than the drivers hold"


def test_changes_names_a_write_and_leaves_the_faults_own_path_aside() -> None:
    root = Path("root")
    before = {"w": {"root/w": None, "root/w/a": b"1", "root/w/input": b"x"}}
    after = {"w": {"root/w": None, "root/w/a": b"2", "root/w/b": b"new", "root/w/input": None}}
    assert changes(before, after, Path("root/w/input"), root) == ["it changed ['w/a', 'w/b'] before it refused"]
    assert changes(before, before, None, root) == []


@pytest.mark.parametrize(
    ("name", "old", "new", "left_out"),
    [
        pytest.param("home/.claude/deployer/.deploy.lock", None, b"", True, id="the deployment lock's file"),
        pytest.param("home/store/.locks/state.lock.held", None, b"", True, id="a review lock's file"),
        pytest.param(
            "home/store/.locks/state.lock.held", None, b"text", False, id="a lock's file that holds something"
        ),
        pytest.param("home/store/.locks/state.lock.held", b"text", b"", False, id="a lock's file the run emptied"),
        pytest.param("home/store/.locks/state.lock.held", b"", None, False, id="a lock's file the run removed"),
        pytest.param("home/store/.locks/state.lock", None, b"", False, id="a file in the lock's folder's place"),
        pytest.param("home/store/.deploy.lock", None, b"", False, id="the deployment lock's name in another folder"),
        pytest.param("home/store/state.json", None, b"", False, id="a file no lock names"),
        pytest.param("work/.history.csv.lock", None, b"", True, id="the history's lock file"),
        pytest.param("work/.history.csv.lock", None, b"text", False, id="the history's lock file holding something"),
        pytest.param("work/.history.csv.lock", b"text", b"", False, id="the history's lock file the run emptied"),
        pytest.param("work/.history.csv.lock", b"", None, False, id="the history's lock file the run removed"),
        pytest.param(
            "work/.history.csv.lock", b"", b"", True, id="the history's empty lock file, there before the run"
        ),
        pytest.param("work/history.csv", None, b"", False, id="the history itself"),
        pytest.param("work/.other.csv.lock", None, b"", False, id="another file's name for such a lock"),
        pytest.param("work/kept/.history.csv.lock", None, b"", False, id="the history's lock name in another folder"),
        pytest.param("home/.history.csv.lock", None, b"", False, id="the history's lock name in the home"),
        pytest.param("work/hub/.git/worktrees/linked/records.lock", None, b"", True, id="the records' lock file"),
        pytest.param(
            "work/hub/.git/worktrees/linked/records.lock",
            None,
            b"text",
            False,
            id="the records' lock file holding something",
        ),
        pytest.param(
            "work/hub/.git/worktrees/linked/records.lock",
            b"text",
            b"",
            False,
            id="the records' lock file the run emptied",
        ),
        pytest.param(
            "work/hub/.git/worktrees/linked/records.lock", b"", None, False, id="the records' lock file the run removed"
        ),
        pytest.param("work/hub/.git/records.lock", None, b"", False, id="the records' lock name in the hub's own"),
        pytest.param("work/linked/records.lock", None, b"", False, id="the records' lock name in the checkout"),
    ],
)
def test_the_empty_file_a_lock_leaves_where_a_release_deletes_nothing_is_no_change_and_nothing_else_is(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str, old: bytes | None, new: bytes | None, left_out: bool
) -> None:
    home, work = tmp_path / "home", tmp_path / "work"
    path, folder = (tmp_path / name).as_posix(), name.split("/")[0]
    before: dict[str, dict[str, bytes | None]] = {folder: {path: old} if old is not None else {}}
    after: dict[str, dict[str, bytes | None]] = {folder: {path: new} if new is not None else {}}
    monkeypatch.setattr(file_lock, "DELETES_AT_RELEASE", False)
    found = changes(before, less_lock_files(before, after, home, work), None, tmp_path)
    assert found == ([] if left_out else [f"it changed ['{name}'] before it refused"])
    # Where a release deletes the file, as on Linux and macOS, one left behind is a change like any other.
    monkeypatch.setattr(file_lock, "DELETES_AT_RELEASE", True)
    assert less_lock_files(before, after, home, work) == after


@pytest.mark.parametrize("fault", [UNREADABLE, DIRECTORY, MISSING, STAT_RAISES, READ_ONLY])
def test_placed_puts_the_file_back_as_it_was(fault: str) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "input.json"
        path.write_bytes(b'{"value": 1}')
        mode = stat.S_IMODE(path.stat().st_mode)
        with placed(fault, path):
            pass
        assert path.read_bytes() == b'{"value": 1}'
        # The read-only fault changes the mode alone, so it puts back the mode it found.
        assert fault != READ_ONLY or stat.S_IMODE(path.stat().st_mode) == mode


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no FIFO to put in a file's place")
def test_a_fifo_is_placed_and_the_file_put_back(tmp_path: Path) -> None:
    path = tmp_path / "input.json"
    path.write_bytes(b"{}")
    with placed(FIFO, path):
        assert stat.S_ISFIFO(path.lstat().st_mode)
    assert path.read_bytes() == b"{}"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no FIFO to put in a file's place")
def test_a_run_that_opens_a_fifo_fails_naming_the_time_it_was_given(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fault_check, "FIFO_TIMEOUT", 2)
    with pytest.raises(AssertionError, match="under fifo was still running after 2 seconds"):
        fixture_run("Path('input.txt').read_text()", FIFO, "input.txt")


def test_a_read_only_file_is_placed_without_its_owner_s_write_permission(tmp_path: Path) -> None:
    # Windows keeps the owner's read bit alone of a file whose read-only attribute is set, as here.
    path = tmp_path / "changed.json"
    path.write_bytes(b"{}")
    with placed(READ_ONLY, path):
        assert not path.stat().st_mode & stat.S_IWUSR
        assert path.read_bytes() == b"{}"
    assert path.stat().st_mode & stat.S_IWUSR


def test_changes_names_a_change_to_the_read_only_file_itself_where_no_path_is_left_aside() -> None:
    root = Path("root")
    before = {"w": {"root/w": None, "root/w/changed": b"1"}}
    after = {"w": {"root/w": None, "root/w/changed": b"2"}}
    assert changes(before, after, None, root) == ["it changed ['w/changed'] before it refused"]


def test_a_path_two_watched_folders_hold_is_named_once() -> None:
    root = Path("root")
    before: dict[str, dict[str, bytes | None]] = {"root/w": {"root/w/a": b"1"}, "root/w/a": {"root/w/a": b"1"}}
    after: dict[str, dict[str, bytes | None]] = {"root/w": {"root/w/a": b"2"}, "root/w/a": {"root/w/a": b"2"}}
    assert changes(before, after, None, root) == ["it changed ['w/a'] before it refused"]


def test_a_run_that_refuses_a_file_alone_may_not_stop_part_way() -> None:
    def finished(stdout: str) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess([], 1, stdout, "")

    assert stopped_part_way(finished("FIXED a.cs 5 rule\nREFUSED b.cs read-only\n")) == []
    assert stopped_part_way(finished("FIXED a.cs 5 rule\nFAILED cannot write b.cs\n")) == [
        "it stopped part way, though it refuses that file alone: 'FAILED cannot write b.cs'"
    ]


@LINKABLE
def test_the_runner_reaches_a_link_to_nothing_whose_read_fails_as_the_file_missing() -> None:
    finished, record = fixture_run("Path('input.txt').read_text()", LINK_TO_NOTHING, "input.txt")
    assert record == {"exit": 1, "reached": True, "stopped": None}, finished
    assert finished.stdout.splitlines()[-1].startswith("FAILED"), finished
    assert "input.txt" in finished.stdout
    assert judged(FIXTURE_DOCSTRING, LINK_TO_NOTHING, Path("work") / "input.txt", finished, record) == []


@pytest.mark.parametrize(
    ("fault", "resolved", "reached"),
    [
        (LINK_TO_NOTHING, "input.txt", True),
        (LINK_TO_NOTHING, "other.txt", False),
        (LINK_TO_NOTHING, ".", False),
        (MISSING, "input.txt", False),
    ],
)
def test_the_runner_reaches_a_link_to_nothing_a_run_resolves_where_resolving_calls_no_stat(
    fault: str, resolved: str, reached: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Windows resolves a path through calls of its own, so a command that refuses the path a link leads to by its name
    # alone makes no stat, open, or listing of the link.
    monkeypatch.setattr(os.path, "realpath", lambda path, *, strict=False: os.path.normpath(path))
    for name in ("stat", "lstat"):
        monkeypatch.setattr(os, name, getattr(os, name))
    for name in fault_runner.PRESENCE_CHECKS:
        monkeypatch.setattr(os.path, name, getattr(os.path, name))
    run = fault_runner.Run({"fault": fault, "target": str(tmp_path / "input.txt"), "writable": [], "protected": []})
    fault_runner.note_stats(run)
    assert os.path.realpath(tmp_path / resolved, strict=False) == str(tmp_path / resolved)
    assert run.reached is reached


@LINKABLE
def test_the_runner_reaches_a_link_to_nothing_a_run_only_resolves() -> None:
    finished, record = fixture_run("Path('input.txt').resolve()", LINK_TO_NOTHING, "input.txt")
    assert record == {"exit": 0, "reached": True, "stopped": None}, finished
    finished, record = fixture_run("Path('other.txt').resolve()", LINK_TO_NOTHING, "input.txt")
    assert record == {"exit": 0, "reached": False, "stopped": None}, finished


@LINKABLE
def test_a_link_to_nothing_is_placed_and_a_write_through_it_is_named_and_cleared() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "input.json"
        path.write_bytes(b"{}")
        with placed(LINK_TO_NOTHING, path):
            assert path.is_symlink()
            assert not path.exists()
            assert written_through(LINK_TO_NOTHING, path) == []
            path.write_text("written through", encoding="utf-8")
            assert written_through(LINK_TO_NOTHING, path) == [
                "it wrote through the link to nothing at input.json, creating input.json.nowhere"
            ]
        assert not nowhere(path).exists()
        assert path.read_bytes() == b"{}"
        assert sorted(entry.name for entry in Path(temporary).iterdir()) == ["input.json"]
    assert written_through(MISSING, path) == []


def test_an_input_handed_to_a_writer_is_never_one_whose_absence_is_an_answer() -> None:
    reason = "a missing result is the role handed out"
    driver = Driver(
        "e.py", "", (), inputs=("a.json", "b.json"), not_run={MISSING: reason}, handed_to_writer=("b.json",)
    )
    assert driver.absent_is_an_answer("a.json")
    assert not driver.absent_is_an_answer("b.json")
    assert not Driver("e.py", "", (), inputs=("a.json",)).absent_is_an_answer("a.json")


def test_a_run_is_held_to_its_end_alone_only_where_the_driver_reads_what_the_fault_puts_there_as_an_answer() -> None:
    driver = Driver(
        "e.py",
        "",
        (),
        inputs=("a.json", "b.json", "c.json"),
        not_run={f"{DIRECTORY} a.json": "why", f"{MISSING} b.json": "why"},
    )
    held = {(fault, path) for fault in FAULTS for path in driver.inputs if fault_check.answers(driver, fault, path)}
    assert held == {(FIFO, "a.json"), (LINK_TO_NOTHING, "b.json")}
    everywhere = Driver("e.py", "", (), inputs=("a.json",), not_run={DIRECTORY: "why"})
    assert fault_check.answers(everywhere, FIFO, "a.json")


def test_each_input_a_driver_hands_to_a_writer_is_one_of_its_inputs() -> None:
    stray = [
        f"{driver.name}: {path}"
        for driver in faults.DRIVERS
        for path in driver.handed_to_writer
        if path not in driver.inputs
    ]
    assert stray == [], "an input handed to a writer is one the driver places faults at"


def test_a_link_to_nothing_named_as_another_kind_is_a_problem_in_either_stream_and_any_case() -> None:
    expected = ["it named the link to nothing 'not a file', never reading it as the file missing"]
    assert named_another_kind(LINK_TO_NOTHING, ended("FAILED x is not a file\n")) == expected
    assert named_another_kind(LINK_TO_NOTHING, ended("", "FAILED X IS NOT A FILE\n")) == expected
    assert named_another_kind(LINK_TO_NOTHING, ended("", "x is Not A Directory\n")) == [
        "it named the link to nothing 'not a directory', never reading it as the file missing"
    ]
    assert named_another_kind(LINK_TO_NOTHING, ended("FAILED x is missing\n")) == []
    assert named_another_kind(MISSING, ended("FAILED x is not a file\n")) == []


def test_a_run_that_reads_its_input_as_absent_may_succeed_but_not_stop_or_print_a_traceback() -> None:
    reached = {"exit": 0, "reached": True, "stopped": None}
    assert read_as_absent(FIXTURE_DOCSTRING, ended("done\n"), reached) == []
    assert read_as_absent(FIXTURE_DOCSTRING, ended("", f"{TRACEBACK}\n"), reached) == ["it printed a traceback"]
    assert read_as_absent(FIXTURE_DOCSTRING, ended(""), {**reached, "exit": 3}) == [
        "it exited 3, which its exit table does not name"
    ]
    assert read_as_absent(FIXTURE_DOCSTRING, ended(""), {**reached, "reached": False}) == [
        "it never reached the fault: the driver's arguments or inputs do not reach it"
    ]
    stopped = read_as_absent(FIXTURE_DOCSTRING, ended(""), {**reached, "stopped": "started a program: gh"})
    assert stopped == ["the harness stopped it: started a program: gh"]


def test_the_shared_checkout_is_removed_at_exit_read_only_git_objects_included(monkeypatch: pytest.MonkeyPatch) -> None:
    registered: list[Any] = []
    monkeypatch.setattr(fault_check, "repository_files", lambda root: [REPOSITORY / "README.md"])
    monkeypatch.setattr(atexit, "register", lambda function, *args: registered.append((function, args)))
    root = fault_check.shared_checkout.__wrapped__()
    objects = [path for path in (root / ".git" / "objects").rglob("*") if path.is_file()]
    assert objects
    for path in objects:
        path.chmod(stat.S_IREAD)
    [(function, args)] = registered
    # The exit handler removes the whole copy, though Windows refuses a bare rmtree of a read-only file.
    function(*args)
    assert not root.parent.exists()


def test_the_shared_checkout_commits_every_file_it_copies_one_an_ignore_rule_names_included(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A tracked file an ignore rule names is one a commit could hold, and restored removes every file the commit lacks.
    (tmp_path / ".gitignore").write_text("*.log\n", encoding="utf-8")
    (tmp_path / "kept.log").write_text("tracked\n", encoding="utf-8")
    monkeypatch.setattr(fault_check, "REPOSITORY", tmp_path)
    monkeypatch.setattr(fault_check, "repository_files", lambda root: [root / ".gitignore", root / "kept.log"])
    registered: list[Any] = []
    monkeypatch.setattr(atexit, "register", lambda function, *args: registered.append((function, args)))
    root = fault_check.shared_checkout.__wrapped__()
    listed = subprocess.run(["git", "ls-files"], cwd=root, check=True, capture_output=True, encoding="utf-8").stdout
    [(function, args)] = registered
    function(*args)
    assert listed.splitlines() == [".gitignore", "kept.log"]


def checkout_copy(tmp_path: Path) -> Fixture:
    """A fixture whose checkout copy is a repository of its own, one commit on main with an ignore rule."""
    fixture = fault_check.fixture_for(tmp_path, tmp_path / "checkout")
    fixture.repository({"README.md": "# Fixture\n", ".gitignore": "*.log\n"}, folder=fixture.checkout)
    return fixture


def copy_state(fixture: Fixture) -> tuple[dict[str, bytes | None], str]:
    """Everything a later run could read of a checkout copy: every entry but its objects and its index by its bytes,
    and what the index holds, without the stat of each file it records, which a checkout refreshes."""
    objects = (fixture.checkout / ".git" / "objects").as_posix()
    index = (fixture.checkout / ".git" / "index").as_posix()
    entries = {
        name: content
        for name, content in fault_check.tree(fixture.checkout).items()
        if name != index and name != objects and not name.startswith(f"{objects}/")
    }
    staged = subprocess.run(
        ["git", "ls-files", "--stage"],
        cwd=fixture.checkout,
        check=True,
        capture_output=True,
        encoding="utf-8",
        env=git_environment(fixture),
    ).stdout
    return entries, staged


def test_restored_puts_back_every_change_a_prepare_or_a_run_makes_in_the_checkout_copy(tmp_path: Path) -> None:
    fixture = checkout_copy(tmp_path)
    copy, git_folder = fixture.checkout, fixture.checkout / ".git"
    before = copy_state(fixture)
    with restored(fixture, True):
        fixture.git("tag", "-f", "v0.0.1", folder=copy)
        fixture.git("config", "fixture.value", "set by a run", folder=copy)
        fixture.git("checkout", "-q", "-b", "side", folder=copy)
        (copy / "README.md").write_text("# Changed\n", encoding="utf-8")
        fixture.git("commit", "-qam", "side", folder=copy)
        (copy / "README.md").write_text("# Changed again\n", encoding="utf-8")
        (copy / "run.log").write_text("ignored\n", encoding="utf-8")
        (copy / "new" / "file.txt").parent.mkdir()
        (copy / "new" / "file.txt").write_text("untracked\n", encoding="utf-8")
        (git_folder / "hooks" / "post-checkout").write_text("#!/bin/sh\n", encoding="utf-8")
        # A file of the git folder put in a folder's place, and a folder in a file's.
        (git_folder / "description").unlink()
        (git_folder / "description" / "inner").parent.mkdir()
        (git_folder / "description" / "inner").write_bytes(b"")
        shutil.rmtree(git_folder / "info")
        (git_folder / "info").write_bytes(b"")
        assert copy_state(fixture) != before
    assert copy_state(fixture) == before


def test_restored_leaves_a_checkout_copy_a_driver_does_not_run_from_as_it_is(tmp_path: Path) -> None:
    fixture = checkout_copy(tmp_path)
    with restored(fixture, False):
        fixture.git("tag", "v0.0.1", folder=fixture.checkout)
    assert (fixture.checkout / ".git" / "refs" / "tags" / "v0.0.1").is_file()


@LINKABLE
def test_restored_removes_a_link_a_run_left_in_the_git_folder_never_writing_through_it(tmp_path: Path) -> None:
    fixture = checkout_copy(tmp_path)
    description = fixture.checkout / ".git" / "description"
    original = description.read_bytes()
    outside = tmp_path / "outside"
    outside.write_bytes(b"outside")
    with restored(fixture, True):
        description.unlink()
        description.symlink_to(outside)
    assert outside.read_bytes() == b"outside"
    assert not description.is_symlink()
    assert description.read_bytes() == original


@LINKABLE
def test_restored_refuses_a_git_folder_holding_a_link_before_the_run(tmp_path: Path) -> None:
    # A link's bytes are another file's, so restored refuses to take them as the copy's own.
    fixture = checkout_copy(tmp_path)
    (fixture.checkout / ".git" / "linked").symlink_to(tmp_path / "outside")
    with pytest.raises(OSError, match="is a link"), restored(fixture, True):
        pass


@LINKABLE
def test_restored_refuses_a_git_folder_a_run_made_a_link_never_writing_through_it(tmp_path: Path) -> None:
    fixture = checkout_copy(tmp_path)
    git_folder = fixture.checkout / ".git"
    elsewhere = tmp_path / "elsewhere.git"

    def run() -> None:
        git_folder.rename(elsewhere)
        git_folder.symlink_to(elsewhere)
        fixture.git("tag", "v0.0.1", folder=fixture.checkout)

    with pytest.raises(OSError, match="is a link or no folder"), restored(fixture, True):
        run()
    assert (elsewhere / "refs" / "tags" / "v0.0.1").is_file()


def test_restored_puts_back_the_work_tree_when_the_git_folder_cannot_be_put_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = checkout_copy(tmp_path)
    copy = fixture.checkout

    def refused(checkout: Path, state: object) -> None:
        raise PermissionError(13, "Permission denied", str(checkout / ".git" / "refs" / "tags"))

    monkeypatch.setattr(fault_check, "put_back", refused)

    def run() -> None:
        (copy / "README.md").write_text("# Changed\n", encoding="utf-8")
        (copy / "run.log").write_text("ignored\n", encoding="utf-8")
        (copy / "new.txt").write_text("untracked\n", encoding="utf-8")

    with pytest.raises(PermissionError, match="Permission denied"), restored(fixture, True):
        run()
    assert (copy / "README.md").read_text(encoding="utf-8") == "# Fixture\n"
    assert sorted(entry.name for entry in copy.iterdir()) == [".git", ".gitignore", "README.md"]


def test_a_snapshot_refuses_a_path_it_cannot_stat_or_a_folder_it_cannot_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "shut").mkdir()
    (tmp_path / "shut" / "b").write_bytes(b"2")
    assert fault_check.tree(tmp_path / "absent") == {}
    # A path below a file, as every one below a folder is while a file is in the folder's place.
    assert fault_check.tree(tmp_path / "shut" / "b" / "below") == {}
    assert fault_check.tree(tmp_path)[(tmp_path / "shut" / "b").as_posix()] == b"2"
    with corpus.unlistable(tmp_path / "shut"), pytest.raises(PermissionError):
        fault_check.tree(tmp_path)

    def denied(path: Any) -> None:
        raise PermissionError(13, "Access is denied", str(path))

    monkeypatch.setattr("os.lstat", denied)
    with pytest.raises(PermissionError):
        fault_check.tree(tmp_path / "absent")
