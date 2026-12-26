"""Fixture tests for tests/validation/fsops_platform.py.

Each policy fails on a violating input and passes on a conforming one.
"""

from __future__ import annotations

import ast
import importlib
import inspect
import re
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

from fsops_platform import (
    APPENDED_EXTENSION,
    NAMED_DESTINATIONS,
    OTHER_PLACE_READS,
    SKILL_CORE_SEAM,
    TREE_JUDGES,
    TREE_READ_SKILLS,
    TREE_READ_SKILLS_PROBLEM,
    _platform_names,
    core_reads,
    core_table_problems,
    filesystem_write_problems,
    platform_code_problems,
    sibling_folders,
    tracked_write_problems,
    tree_read_problems,
)
from python_checks import indirection_problems
from validation_support import write_fixture_tree

REPOSITORY = Path(__file__).resolve().parents[2]


class FsopsPlatformFixtures(unittest.TestCase):
    def test_filesystem_write_policy_resolves_assigned_callables_in_their_own_scopes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deployer/assigned.py": "import shutil as sh\n"
                    "import os as o\n"
                    "from io import open as io_open\n"
                    "writer = open\n"
                    "copy = sh.copyfile\n"
                    "alias = copy\n"
                    'writer("x", "w").close()\n'
                    'alias("x", "y")\n'
                    "def write(path):\n"
                    "    writer = io_open\n"
                    '    writer(path, mode="a")\n'
                    "    descriptor = o.open\n"
                    "    descriptor(path, o.O_WRONLY)\n"
                    "def read(path):\n"
                    "    writer = io_open\n"
                    '    writer(path, "rb")\n'
                    "    descriptor = o.open\n"
                    "    descriptor(path, o.O_RDONLY | o.O_BINARY)\n"
                    "def methods(path, text):\n"
                    "    writer = path.open\n"
                    '    writer("w")\n'
                    "    rename = path.replace\n"
                    "    rename(target=path)\n"
                    "    replace = text.replace\n"
                    '    replace("x", "y")\n'
                    "descriptor = o.open\n"
                    "def local_flags(path):\n"
                    "    from os import O_RDONLY as read_flag\n"
                    "    descriptor(path, read_flag)\n",
                },
            )
            route = "; route it through deployer/fsops.py"
            self.assertEqual(
                [
                    f"deployer/assigned.py:7 writes with open{route}",
                    f"deployer/assigned.py:8 writes with shutil.copyfile{route}",
                    f"deployer/assigned.py:11 writes with open{route}",
                    f"deployer/assigned.py:13 writes with os.open{route}",
                    f"deployer/assigned.py:21 writes with open{route}",
                    f"deployer/assigned.py:23 writes with replace{route}",
                ],
                filesystem_write_problems(root),
            )

    def test_filesystem_write_policy_reads_writes_through_assignment_expressions_unpacking_and_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deployer/bound.py": "import os, shutil\n"  # 1
                    "if (writer := open):\n"  # 2
                    '    writer("x", "w")\n'  # 3
                    "remove, other = shutil.rmtree, print\n"  # 4
                    'remove("x")\n'  # 5
                    "def copy(source, copier=shutil.copyfile):\n"  # 6
                    '    copier(source, "y")\n'  # 7
                    "for unlink in (os.unlink,):\n"  # 8
                    '    unlink("x")\n'  # 9
                    "for either in (open, print):\n"  # 10
                    '    either("x", "w")\n',  # 11
                },
            )
            route = "; route it through deployer/fsops.py"
            self.assertEqual(
                [
                    f"deployer/bound.py:3 writes with open{route}",
                    f"deployer/bound.py:5 writes with shutil.rmtree{route}",
                    f"deployer/bound.py:7 writes with shutil.copyfile{route}",
                    f"deployer/bound.py:9 writes with os.unlink{route}",
                    "deployer/bound.py:11 cannot resolve callable alias either; "
                    "use a single binding to a known callable",
                ],
                filesystem_write_problems(root),
            )

    def test_assigned_path_open_preserves_read_only_modes_on_constructed_and_loop_receivers(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deployer/paths.py": "from pathlib import Path\n"
                    'path = Path("x")\n'
                    "reader = path.open\n"
                    'reader("r")\n'
                    'reader("w")\n'
                    "def read(paths):\n"
                    "    for path in paths:\n"
                    "        reader = path.open\n"
                    '        reader("rb")\n'
                    '        reader("ab")\n',
                },
            )
            route = "; route it through deployer/fsops.py"
            self.assertEqual(
                [
                    f"deployer/paths.py:5 writes with open{route}",
                    f"deployer/paths.py:10 writes with open{route}",
                ],
                filesystem_write_problems(root),
            )

    def test_assigned_temporary_write_allowances_check_the_original_callable_and_destinations(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            prefix = (
                'FSOPS_ALLOWED = {"tempfile.mkdtemp": "a temporary directory", "open": "temporary output", '
                '"shutil.copyfile": "temporary copies"}\n'
                "import tempfile\n"
                "import shutil\n"
                "scratch = tempfile.mkdtemp\n"
                "writer = open\n"
                "copy = shutil.copyfile\n"
                "work = scratch()\n"
            )
            write_fixture_tree(
                root,
                {
                    "deployer/kept.py": prefix + 'writer(work, "w")\ncopy(work, work)\n',
                    "deployer/strayed.py": prefix
                    + 'writer("elsewhere", "w")\ncopy(work, "elsewhere")\nscratch(dir="elsewhere")\n',
                },
            )
            message = (
                "FSOPS_ALLOWED allows {} only under the system temporary directory, and this call may write elsewhere"
            )
            self.assertEqual(
                [
                    "deployer/strayed.py:8 " + message.format("open"),
                    "deployer/strayed.py:9 " + message.format("shutil.copyfile"),
                    "deployer/strayed.py:10 " + message.format("tempfile.mkdtemp"),
                ],
                filesystem_write_problems(root),
            )

    def test_an_allowed_write_must_land_under_the_system_temporary_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            allowance = (
                "FSOPS_ALLOWED = {\n"
                '    "tempfile.mkdtemp": "a working directory under the system temporary directory",\n'
                '    "tempfile.TemporaryFile": "captured output under the system temporary directory",\n'
                '    "shutil.rmtree": "removes only the directory mkdtemp made",\n'
                "}\n"
                "import shutil\n"
                "import tempfile\n"
                "from pathlib import Path\n"
                "\n"
                "import private_folder\n"
                "\n"
                "\n"
            )
            files = {
                # The temporary directory private_folder judges is the system temporary directory, by its one call.
                "deployer/kept.py": allowance + "def run():\n"
                '    work = Path(tempfile.mkdtemp(prefix="run-"))\n'
                "    with tempfile.TemporaryFile() as captured:\n"
                "        captured.write(b'x')\n"
                "    shutil.rmtree(work, ignore_errors=True)\n"
                "    checked = Path(tempfile.mkdtemp(dir=private_folder.temporary_directory()))\n"
                "    shutil.rmtree(checked)\n",
                "deployer/strayed.py": allowance + "def run(target):\n"
                '    work = tempfile.mkdtemp(dir="C:/managed")\n'  # 14: dir names another directory
                '    tempfile.TemporaryFile("w+b")\n'  # 15: a positional argument may reach dir
                "    shutil.rmtree(target)\n"  # 16: a parameter, not a directory mkdtemp made
                "    shutil.rmtree(work)\n"  # 17: bound to a call whose dir is elsewhere
                '    other = Path("C:/managed")\n'
                "    other = Path(tempfile.mkdtemp())\n"
                "    shutil.rmtree(other)\n"  # 20: bound to something else as well
                "    tempfile.mkdtemp(dir=private_folder.temporary_directory(target))\n"  # 21: given an argument
                "    tempfile.mkdtemp(dir=private_folder.base())\n"  # 22: another of its folders
                "    tempfile.mkdtemp(dir=temporary_directory())\n",  # 23: a name the module never imports
                # The checked call's module, named but never imported, which may be any object of that name.
                "deployer/unimported.py": 'FSOPS_ALLOWED = {"tempfile.mkdtemp": "a working directory"}\n'
                "import tempfile\n"
                "\n"
                "\n"
                "def run():\n"
                "    tempfile.mkdtemp(dir=private_folder.temporary_directory())\n",  # 6
            }
            write_fixture_tree(root, files)
            message = (
                "FSOPS_ALLOWED allows {} only under the system temporary directory, and this call may write elsewhere"
            )
            self.assertEqual(
                [
                    "deployer/strayed.py:14 " + message.format("tempfile.mkdtemp"),
                    "deployer/strayed.py:15 " + message.format("tempfile.TemporaryFile"),
                    "deployer/strayed.py:16 " + message.format("shutil.rmtree"),
                    "deployer/strayed.py:17 " + message.format("shutil.rmtree"),
                    "deployer/strayed.py:20 " + message.format("shutil.rmtree"),
                    *(f"deployer/strayed.py:{line} " + message.format("tempfile.mkdtemp") for line in (21, 22, 23)),
                    "deployer/unimported.py:6 " + message.format("tempfile.mkdtemp"),
                ],
                filesystem_write_problems(root),
            )

    def test_a_type_parameter_or_a_type_statement_binds_a_temporary_directory_name_to_something_else(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            allowance = (
                "FSOPS_ALLOWED = {\n"
                '    "tempfile.mkdtemp": "a working directory under the system temporary directory",\n'
                '    "shutil.rmtree": "removes only the directory mkdtemp made",\n'
                "}\n"
                "import shutil\n"
                "import tempfile\n"
                "work = tempfile.mkdtemp()\n"
            )
            files = {
                "deployer/kept.py": allowance + "shutil.rmtree(work)\n",
                # Inside each generic definition `work` is its type parameter, never the directory mkdtemp made.
                "deployer/function.py": allowance + "def run[work]():\n    shutil.rmtree(work)\n",  # 9
                "deployer/variadic.py": allowance + "class Run[*work]:\n    shutil.rmtree(work)\n",  # 9
                "deployer/specification.py": allowance + "def run[**work]():\n    shutil.rmtree(work)\n",  # 9
                "deployer/alias.py": allowance + "type work = str\nshutil.rmtree(work)\n",  # 9
            }
            write_fixture_tree(root, files)
            message = (
                "FSOPS_ALLOWED allows shutil.rmtree only under the system temporary directory, and this call may "
                "write elsewhere"
            )
            self.assertEqual(
                [f"deployer/{module}.py:9 {message}" for module in ("alias", "function", "specification", "variadic")],
                filesystem_write_problems(root),
            )
        # A mode a type parameter or a type statement also binds is no string constant the policy reads.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deployer/kept.py": 'MODE = "r"\n\n\ndef read(p):\n    open(p, MODE)\n',
                    "deployer/parameter.py": 'MODE = "r"\n\n\ndef read[MODE](p):\n    open(p, MODE)\n',  # 5
                    "deployer/variadic.py": 'MODE = "r"\n\n\ndef read[*MODE](p):\n    open(p, MODE)\n',  # 5
                    "deployer/specification.py": 'MODE = "r"\n\n\ndef read[**MODE](p):\n    open(p, MODE)\n',  # 5
                    "deployer/alias.py": 'MODE = "r"\ntype MODE = str\n\n\ndef read(p):\n    open(p, MODE)\n',  # 6
                },
            )
            route = "writes with open; route it through deployer/fsops.py"
            self.assertEqual(
                [
                    f"deployer/alias.py:6 {route}",
                    *(f"deployer/{module}.py:5 {route}" for module in ("parameter", "specification", "variadic")),
                ],
                filesystem_write_problems(root),
            )

    def test_every_destination_of_an_allowed_write_must_be_under_the_system_temporary_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            allowance = (
                "FSOPS_ALLOWED = {\n"
                '    "tempfile.mkdtemp": "a working directory under the system temporary directory",\n'
                '    "shutil.copy": "copies only within the directory mkdtemp made",\n'
                '    "os.chmod": "changes only the directory mkdtemp made",\n'
                '    "open": "writes only inside the directory mkdtemp made",\n'
                '    "write_text": "writes only inside the directory mkdtemp made",\n'
                '    "rename": "renames only within the directory mkdtemp made",\n'
                "}\n"
                "import os\n"
                "import shutil\n"
                "import tempfile\n"
                "from pathlib import Path\n"
                "\n"
                "\n"
            )
            files = {
                # Flags, modes, and the text written name no destination.
                "deployer/kept.py": allowance + "def run():\n"
                "    work = Path(tempfile.mkdtemp())\n"
                "    copy = Path(tempfile.mkdtemp())\n"
                "    shutil.copy(work, copy, follow_symlinks=False)\n"
                "    os.chmod(work, 0o700)\n"
                '    with open(work, "w", encoding="utf-8") as handle:\n'
                '        handle.write("x")\n'
                '    work.write_text("x", encoding="utf-8")\n'
                "    work.rename(copy)\n",
                "deployer/strayed.py": allowance + "def run(elsewhere):\n"
                "    work = Path(tempfile.mkdtemp())\n"
                '    shutil.copy(work / "a", elsewhere)\n'  # 17: the source is not a name mkdtemp bound
                "    shutil.copy(work, elsewhere)\n"  # 18: the destination is second
                "    shutil.copy(work, dst=elsewhere)\n"  # 19: the destination is a keyword
                "    shutil.copy(work, *elsewhere)\n"  # 20: an unpacked argument may be anywhere
                '    with open(elsewhere, "w") as handle:\n'  # 21: the file is a parameter
                '        handle.write("x")\n'
                '    elsewhere.write_text("x")\n'  # 23: the receiver is the destination
                "    work.rename(elsewhere)\n"  # 24: the argument is the destination
                "    os.chmod(elsewhere, 0o700)\n",  # 25: the mode is no destination, but the path is
            }
            write_fixture_tree(root, files)
            message = (
                "FSOPS_ALLOWED allows {} only under the system temporary directory, and this call may write elsewhere"
            )
            self.assertEqual(
                [
                    "deployer/strayed.py:17 " + message.format("shutil.copy"),
                    "deployer/strayed.py:18 " + message.format("shutil.copy"),
                    "deployer/strayed.py:19 " + message.format("shutil.copy"),
                    "deployer/strayed.py:20 " + message.format("shutil.copy"),
                    "deployer/strayed.py:21 " + message.format("open"),
                    "deployer/strayed.py:23 " + message.format("write_text"),
                    "deployer/strayed.py:24 " + message.format("rename"),
                    "deployer/strayed.py:25 " + message.format("os.chmod"),
                ],
                filesystem_write_problems(root),
            )

    def test_filesystem_write_policy_detects_each_write_and_a_stale_allowance(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)

            def write(relative_path: str, text: str) -> None:
                (root / relative_path).parent.mkdir(parents=True, exist_ok=True)
                (root / relative_path).write_text(text, encoding="utf-8")

            write("deploy.py", "from pathlib import Path\nPath('x').write_text('y')\n")
            write("deployer/fsops.py", "import os\nos.mkdir('x')\n")
            write(
                "deployer/writes.py",
                '"""Docstrings may say os.remove or shutil.rmtree."""\n'
                "import os\n"
                "import shutil\n"
                "import tempfile\n"
                "from os import replace\n"
                "\n"
                "\n"
                "def write(path, text):\n"
                "    # Comments may say path.unlink().\n"
                "    path.touch()\n"
                "    os.makedirs(path)\n"
                "    shutil.rmtree(path)\n"
                "    tempfile.mkstemp()\n"
                "    replace(path, path)\n"
                '    open(path, "w").close()\n'
                '    open(path, mode="ab").close()\n'
                '    path.open("x").close()\n'
                "    open(path).read()\n"
                '    open(path, "rb").read()\n'
                '    path.open(encoding="utf-8").read()\n'
                '    text.replace("a", "b")\n'
                "    os.path.exists(path)\n"
                "    path.replace(path)\n"
                "    path.chmod(0o600)\n"
                "    os.chmod(path, 0o600)\n"
                '    text.replace("a", "b", 1)\n'
                "    moment.replace(year=1)\n"
                "    return path.mkdir(parents=True)\n",
            )
            write(
                "deployer/allowed.py",
                'FSOPS_ALLOWED = {"tempfile.mkdtemp": "a throwaway working directory outside every managed root"}\n'
                "import tempfile\n"
                "WORK = tempfile.mkdtemp()\n",
            )
            write("deployer/gone.py", 'FSOPS_ALLOWED = {"shutil.rmtree": "the module no longer calls it"}\n')
            write("deployer/unexplained.py", 'FSOPS_ALLOWED = {"touch": ""}\nPATH.touch()\n')
            write(
                "deployer/tested.py",
                "import unittest\n\n\nclass Fixtures(unittest.TestCase):\n    def test_x(self):\n"
                '        PATH.write_bytes(b"")\n',
            )
            write("tools/elsewhere.py", "from pathlib import Path\nPath('x').write_text('y')\n")
            route = "; route it through deployer/fsops.py"
            self.assertEqual(
                [
                    f"deploy.py:2 writes with write_text{route}",
                    f"deployer/unexplained.py:2 writes with touch{route}",
                    f"deployer/writes.py:5 writes with os.replace{route}",
                    f"deployer/writes.py:10 writes with touch{route}",
                    f"deployer/writes.py:11 writes with os.makedirs{route}",
                    f"deployer/writes.py:12 writes with shutil.rmtree{route}",
                    f"deployer/writes.py:13 writes with tempfile.mkstemp{route}",
                    f"deployer/writes.py:14 writes with os.replace{route}",
                    f"deployer/writes.py:15 writes with open{route}",
                    f"deployer/writes.py:16 writes with open{route}",
                    f"deployer/writes.py:17 writes with open{route}",
                    f"deployer/writes.py:23 writes with replace{route}",
                    f"deployer/writes.py:24 writes with chmod{route}",
                    f"deployer/writes.py:25 writes with os.chmod{route}",
                    f"deployer/writes.py:28 writes with mkdir{route}",
                    "deployer/gone.py: FSOPS_ALLOWED allows shutil.rmtree, which it no longer names",
                    "deployer/unexplained.py: FSOPS_ALLOWED must map each token to the reason it is allowed",
                ],
                filesystem_write_problems(root),
            )

    def test_filesystem_write_policy_counts_the_no_replace_renames_outside_fsops(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            renames = (
                "import ctypes_bindings\n"
                "renaming = ctypes_bindings.no_replace_rename()\n"
                'renaming.renamex_np(b"a", b"b", 4)\n'
                'renaming.renameat2(-100, b"a", -100, b"b", 1)\n'
            )
            for relative in ("deployer/fsops.py", "deployer/journal.py"):
                (root / relative).parent.mkdir(parents=True, exist_ok=True)
                (root / relative).write_text(renames, encoding="utf-8")
            route = "; route it through deployer/fsops.py"
            self.assertEqual(
                [
                    f"deployer/journal.py:3 writes with renamex_np{route}",
                    f"deployer/journal.py:4 writes with renameat2{route}",
                ],
                filesystem_write_problems(root),
            )

    def test_filesystem_write_policy_resolves_imports_temporary_files_os_open_flags_and_held_modes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deployer/aliased.py": "import shutil as sh\n"  # 1
                    "import os as o\n"  # 2
                    "import tempfile\n"  # 3
                    "from tempfile import TemporaryFile as Scratch\n"  # 4
                    "from os import unlink as remove_file\n"  # 5
                    "\n"  # 6
                    "\n"  # 7
                    "def clean(path, kind, flags):\n"  # 8
                    "    sh.rmtree(path)\n"  # 9
                    "    o.replace(path, path)\n"  # 10
                    "    remove_file(path)\n"  # 11
                    "    tempfile.TemporaryFile()\n"  # 12
                    "    tempfile.SpooledTemporaryFile()\n"  # 13
                    "    Scratch()\n"  # 14
                    "    o.utime(path)\n",  # 15
                    "deployer/opened.py": "import io\n"  # 1
                    "import os\n"  # 2
                    "from os import O_CREAT, O_RDONLY\n"  # 3
                    'APPEND = "a"\n'  # 4
                    'READ = "rb"\n'  # 5
                    'EITHER = "r"\n'  # 6
                    'EITHER = "w"\n'  # 7
                    "\n"  # 8
                    "\n"  # 9
                    "def opened(path, mode, flags):\n"  # 10
                    "    os.open(path, os.O_WRONLY | os.O_TRUNC)\n"  # 11
                    "    os.open(path, flags)\n"  # 12
                    "    os.open(path, O_RDONLY | O_CREAT)\n"  # 13
                    "    os.open(path, 0o1)\n"  # 14
                    "    os.open(path, flags=os.O_RDWR)\n"  # 15
                    "    open(path, mode)\n"  # 16
                    "    open(path, APPEND)\n"  # 17
                    "    io.open(path, mode=EITHER)\n"  # 18
                    "    path.open(mode)\n"  # 19
                    '    path.open(f"{mode}b")\n'  # 20
                    "    os.open(path, os.O_RDONLY | os.O_BINARY)\n"  # 21
                    "    os.open(path, O_RDONLY)\n"  # 22
                    "    os.open(path, 0)\n"  # 23
                    "    open(path, READ)\n"  # 24
                    "    open(path)\n"  # 25
                    '    path.open("r", encoding="utf-8")\n'  # 26
                    "    shutil.which(path)\n",  # 27
                    "deployer/allowed.py": 'FSOPS_ALLOWED = {"tempfile.TemporaryFile": "a throwaway capture"}\n'
                    "from tempfile import TemporaryFile\n"
                    "with TemporaryFile() as captured:\n"
                    "    pass\n",
                },
            )
            route = "; route it through deployer/fsops.py"
            self.assertEqual(
                [
                    f"deployer/aliased.py:4 writes with tempfile.TemporaryFile{route}",
                    f"deployer/aliased.py:5 writes with os.unlink{route}",
                    f"deployer/aliased.py:9 writes with shutil.rmtree{route}",
                    f"deployer/aliased.py:10 writes with os.replace{route}",
                    f"deployer/aliased.py:11 writes with os.unlink{route}",
                    f"deployer/aliased.py:12 writes with tempfile.TemporaryFile{route}",
                    f"deployer/aliased.py:13 writes with tempfile.SpooledTemporaryFile{route}",
                    f"deployer/aliased.py:14 writes with tempfile.TemporaryFile{route}",
                    f"deployer/aliased.py:15 writes with os.utime{route}",
                    f"deployer/opened.py:11 writes with os.open{route}",
                    f"deployer/opened.py:12 writes with os.open{route}",
                    f"deployer/opened.py:13 writes with os.open{route}",
                    f"deployer/opened.py:14 writes with os.open{route}",
                    f"deployer/opened.py:15 writes with os.open{route}",
                    f"deployer/opened.py:16 writes with open{route}",
                    f"deployer/opened.py:17 writes with open{route}",
                    f"deployer/opened.py:18 writes with open{route}",
                    f"deployer/opened.py:19 writes with open{route}",
                    f"deployer/opened.py:20 writes with open{route}",
                ],
                filesystem_write_problems(root),
            )

    def test_filesystem_write_policy_reads_a_keyword_target_and_counts_an_unpacked_mode(self) -> None:
        # A keyword spelling of a write is the same write, and a mode the policy cannot read may be a writing one.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deployer/spelled.py": "import io\n"  # 1
                    "\n"  # 2
                    "\n"  # 3
                    "def spelled(path, other, options, arguments):\n"  # 4
                    "    path.replace(target=other)\n"  # 5
                    "    path.replace(**options)\n"  # 6
                    '    open(path, **{"mode": "w"})\n'  # 7
                    "    open(path, **options)\n"  # 8
                    "    io.open(*arguments)\n"  # 9
                    "    path.open(**options)\n"  # 10
                    '    open(path, "r", **options)\n'  # 11
                    '    open(path, mode="r", **options)\n'  # 12
                    '    text.replace("a", "b", **options)\n'  # 13
                    '    text.replace("a", "b", count=1)\n'  # 14
                    "    moment.replace(year=1)\n"  # 15
                    '    path.open("rb", **options)\n',  # 16
                },
            )
            route = "; route it through deployer/fsops.py"
            self.assertEqual(
                [
                    f"deployer/spelled.py:5 writes with replace{route}",
                    f"deployer/spelled.py:6 writes with replace{route}",
                    f"deployer/spelled.py:7 writes with open{route}",
                    f"deployer/spelled.py:8 writes with open{route}",
                    f"deployer/spelled.py:9 writes with open{route}",
                    f"deployer/spelled.py:10 writes with open{route}",
                ],
                filesystem_write_problems(root),
            )

    def test_an_allowed_rename_with_a_keyword_or_unpacked_target_must_stay_in_the_temporary_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            allowance = (
                "FSOPS_ALLOWED = {\n"
                '    "tempfile.mkdtemp": "a working directory under the system temporary directory",\n'
                '    "replace": "replaces only within the directory mkdtemp made",\n'
                '    "rename": "renames only within the directory mkdtemp made",\n'
                "}\n"
                "import tempfile\n"
                "from pathlib import Path\n"
                "\n"
                "\n"
            )
            write_fixture_tree(
                root,
                {
                    "deployer/kept.py": allowance + "def run():\n"
                    "    work = Path(tempfile.mkdtemp())\n"
                    "    copy = Path(tempfile.mkdtemp())\n"
                    "    work.replace(target=copy)\n"
                    "    work.rename(target=copy)\n",
                    "deployer/strayed.py": allowance + "def run(elsewhere, options):\n"
                    "    work = Path(tempfile.mkdtemp())\n"
                    "    work.replace(target=elsewhere)\n"  # 12: the keyword names the destination
                    "    work.rename(target=elsewhere)\n"  # 13
                    "    work.rename(**options)\n",  # 14: an unpacking may hold any destination
                },
            )
            message = (
                "FSOPS_ALLOWED allows {} only under the system temporary directory, and this call may write elsewhere"
            )
            self.assertEqual(
                [
                    "deployer/strayed.py:12 " + message.format("replace"),
                    "deployer/strayed.py:13 " + message.format("rename"),
                    "deployer/strayed.py:14 " + message.format("rename"),
                ],
                filesystem_write_problems(root),
            )

    def test_platform_policy_refuses_ctypes_bindings_outside_the_seam_unless_sanctioned(self) -> None:
        # ctypes_bindings is the one module that loads a foreign library, so a module importing it reaches the platform.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deployer/strayed.py": "import ctypes_bindings\n\nRENAMING = ctypes_bindings.no_replace_rename\n",
                    "deployer/named.py": "from ctypes_bindings import no_replace_rename\n",
                    "deployer/sanctioned.py": (
                        'import ctypes_bindings\n\nPLATFORM_ALLOWED = {"ctypes_bindings": "a write"}\n'
                    ),
                },
            )
            move = "; move it behind deployer/platform_support.py"
            self.assertEqual(
                [
                    f"deployer/named.py:1 names ctypes_bindings{move}",
                    f"deployer/strayed.py:1 names ctypes_bindings{move}",
                ],
                platform_code_problems(root),
            )

    def test_platform_policy_resolves_aliased_modules(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deployer/aliased.py": "import sys as system\nimport os as o\n\n"
                    "WINDOWS = system.platform == 'win32'\nNAME = o.name\nSEPARATOR = o.sep\n",
                    "deployer/plain.py": "import sys\n\nVERSION = sys.version_info\n",
                },
            )
            move = "; move it behind deployer/platform_support.py"
            self.assertEqual(
                [f"deployer/aliased.py:4 names sys.platform{move}", f"deployer/aliased.py:5 names os.name{move}"],
                platform_code_problems(root),
            )

    def test_platform_names_lists_each_token_a_module_names_in_visit_order(self) -> None:
        """_platform_names on its own, before platform_code_problems drops duplicates and sorts: every node kind, the
        skipped tables, docstrings, and test cases."""
        source = (
            '"""Module docstring: sys.platform, LOCALAPPDATA, cygpath."""\n'  # 1
            "import os, ctypes.wintypes\n"  # 2
            "import msvcrt as m\n"  # 3
            "from winreg import HKEY\n"  # 4
            "from os import name, chmod, path\n"  # 5
            "from sys import platform\n"  # 6
            "from . import helper\n"  # 7
            "from ctypes import windll, chmod\n"  # 8
            "\n"  # 9
            'PLATFORM_ALLOWED = {"cygpath": "a reason"}\n'  # 10
            'TABLE: dict = {"USERPROFILE": "cygpath"}\n'  # 11
            'holder.TABLE = "USERPROFILE"\n'  # 12
            'OTHER, TABLE2 = "APPDATA", "cygpath"\n'  # 13
            "\n"  # 14
            "\n"  # 15
            "class Plain(Base):\n"  # 16
            '    """Class docstring: os.name, USERPROFILE."""\n'  # 17
            "\n"  # 18
            "    def method(self):\n"  # 19
            '        """USERPROFILE"""\n'  # 20
            "        return sys.platform, os.name, os.startfile, os.sep\n"  # 21
            "\n"  # 22
            "\n"  # 23
            "async def run():\n"  # 24
            '    """cygpath"""\n'  # 25
            '    subprocess.run(["cygpath", "-w"], creationflags=1, text=True)\n'  # 26
            "    p.chmod(1), st.st_file_attributes, x.y.fchmod, os.lchmod, os.environ\n"  # 27
            '    "cygpath -u and cygpath -w, not cygpaths"\n'  # 28
            '    ("LOCALAPPDATA", "ProgramFiles", "localappdata", "%USERPROFILE%", "cygpathx")\n'  # 29
            '    "APPDATA"\n'  # 30
            "\n"  # 31
            "\n"  # 32
            "class Tests(unittest.TestCase):\n"  # 33
            "    def test(self):\n"  # 34
            '        return sys.platform, "USERPROFILE"\n'  # 35
            "\n"  # 36
            "\n"  # 37
            "class MoreTests(TestCase):\n"  # 38
            "    value = os.name\n"  # 39
            "class GitTests(unittest.TestCase): value = os.name\n"  # 40
            "\n"  # 41
            "class Generic(Base[int]):\n"  # 42
            '    value = "cygpath"\n'  # 43
        )
        common_head = [
            (2, "ctypes"),
            (3, "msvcrt"),
            (4, "winreg"),
            (5, "os.name"),
            (5, "chmod"),
            (6, "sys.platform"),
            (8, "ctypes"),
        ]
        common_tail = [
            (12, "USERPROFILE"),
            (13, "APPDATA"),
            (13, "cygpath"),
            (21, "sys.platform"),
            (21, "os.name"),
            (21, "os.startfile"),
            (26, "cygpath"),
            (26, "creationflags"),
            (27, "chmod"),
            (27, "st_file_attributes"),
            (27, "fchmod"),
            (27, "lchmod"),
            (28, "cygpath"),
            (29, "LOCALAPPDATA"),
            (29, "ProgramFiles"),
            (29, "localappdata"),
            (30, "APPDATA"),
            (43, "cygpath"),
        ]
        self.assertEqual(
            [*common_head, *common_tail],
            _platform_names(ast.parse(source), {"PLATFORM_ALLOWED", "TABLE"}),
        )
        self.assertEqual(
            [*common_head, (10, "cygpath"), (11, "USERPROFILE"), (11, "cygpath"), *common_tail],
            _platform_names(ast.parse(source), set()),
        )

    def test_platform_policy_matches_environment_names_in_any_case(self) -> None:
        # Windows compares environment names ignoring case, so each spelling reads the same variable.
        reads = (
            "import os\n"
            "\n"
            "\n"
            "def locations():\n"
            '    return os.environ.get("PROGRAMFILES"), os.environ["git_bash"], os.getenv("UserProfile")\n'
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, {"deployer/strayed.py": reads, "deployer/platform_support.py": reads})
            move = "; move it behind deployer/platform_support.py"
            self.assertEqual(
                [
                    f"deployer/strayed.py:5 names PROGRAMFILES{move}",
                    f"deployer/strayed.py:5 names UserProfile{move}",
                    f"deployer/strayed.py:5 names git_bash{move}",
                ],
                platform_code_problems(root),
            )

    def test_platform_code_policy_detects_each_token_and_a_stale_allowance(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)

            def write(relative_path: str, text: str) -> None:
                (root / relative_path).parent.mkdir(parents=True, exist_ok=True)
                (root / relative_path).write_text(text, encoding="utf-8")

            write("deploy.py", "import sys\n\nif sys.platform == 'win32':\n    pass\n")
            write(
                "deployer/files.py",
                '"""Docstrings may say os.chmod, USERPROFILE, or cygpath."""\n'
                "import os\n"
                "from os import name\n"
                "import ctypes.wintypes\n"
                "from msvcrt import getch\n"
                "\n"
                "\n"
                "def private(path, environment):\n"
                '    """So may a function\'s: LOCALAPPDATA."""\n'
                "    # And comments: sys.platform, os.chmod, cygpath.\n"
                "    path.chmod(0o600)\n"
                '    return environment.get("LOCALAPPDATA"), {"ProgramFiles": os.name}\n',
            )
            write("deployer/platform_support.py", "import sys\nPLATFORM = sys.platform\n")
            write(
                "tools/shell.py",
                "import subprocess\n"
                'SNIPPET = "path=$(cygpath -m \\"$0\\")"\n'
                'OTHER = "cygpathology is not a command"\n'
                'subprocess.run(["x"], creationflags=0, check=False)\n',
            )
            write(
                "tools/allowed.py",
                'PLATFORM_ALLOWED = {"cygpath": "it falls back when cygpath is absent"}\n'
                'SNIPPET = "command -v cygpath && cygpath -m x"\n'
                'HOME = "USERPROFILE"\n',
            )
            write("tools/gone.py", 'PLATFORM_ALLOWED = {"cygpath": "the module no longer names it"}\n')
            write("tools/unexplained.py", 'PLATFORM_ALLOWED = {"cygpath": " "}\nSNIPPET = "cygpath -m x"\n')
            # The runner, every other validation program directly under tests/, and every module of the validation
            # package are scanned; the policy module's own table is not, nor is a suite or a fixture under tests/.
            write("tests/run_validation.py", 'HOME = "APPDATA"\n')
            write("tests/known_failure_issues.py", 'HOME = "LOCALAPPDATA"\n')
            write("tests/test_known_failure_issues.py", "import sys\nPLATFORM = sys.platform\n")
            write("tests/fixtures/sample/module.py", "import sys\nPLATFORM = sys.platform\n")
            write("tests/validation/job_pool.py", "import sys\nPLATFORM = sys.platform\n")
            write(
                "tests/validation/fsops_platform.py",
                'PLATFORM_TOKENS = {"variable": ("USERPROFILE",), "command": ("cygpath",)}\n'
                "import unittest\n"
                "\n"
                "\n"
                "class Fixtures(unittest.TestCase):\n"
                "    def test_names_tokens(self):\n"
                '        self.assertEqual("USERPROFILE", "USERPROFILE")\n'
                "\n"
                "\n"
                'HOME = "USERPROFILE"\n',
            )
            write("tests/deployer/test_platform.py", "import sys\nPLATFORM = sys.platform\n")
            write("skills/alpha/scripts/tool.py", "import sys\nPLATFORM = sys.platform\n")
            move = "; move it behind deployer/platform_support.py"
            self.assertEqual(
                [
                    f"deploy.py:3 names sys.platform{move}",
                    f"deployer/files.py:3 names os.name{move}",
                    f"deployer/files.py:4 names ctypes{move}",
                    f"deployer/files.py:5 names msvcrt{move}",
                    f"deployer/files.py:11 names chmod{move}",
                    f"deployer/files.py:12 names LOCALAPPDATA{move}",
                    f"deployer/files.py:12 names ProgramFiles{move}",
                    f"deployer/files.py:12 names os.name{move}",
                    "skills/alpha/scripts/tool.py:2 names sys.platform; move it into one of ejryan89-skill-core's seam "
                    "modules, or state why in its PLATFORM_ALLOWED",
                    f"tests/known_failure_issues.py:1 names LOCALAPPDATA{move}",
                    f"tests/run_validation.py:1 names APPDATA{move}",
                    f"tests/validation/fsops_platform.py:10 names USERPROFILE{move}",
                    f"tests/validation/job_pool.py:2 names sys.platform{move}",
                    f"tools/allowed.py:3 names USERPROFILE{move}",
                    f"tools/shell.py:2 names cygpath{move}",
                    f"tools/shell.py:4 names creationflags{move}",
                    f"tools/unexplained.py:2 names cygpath{move}",
                    "tools/gone.py: PLATFORM_ALLOWED allows cygpath, which it no longer names",
                    "tools/unexplained.py: PLATFORM_ALLOWED must map each token to the reason it is allowed",
                ],
                platform_code_problems(root),
            )

    def test_platform_policy_finds_unix_modules_os_queries_signals_and_process_keywords_through_aliases(self) -> None:
        source = (
            "import fcntl\n"  # 1
            "import pwd as passwords\n"  # 2
            "import grp, termios, tty, pty, posix, nt\n"  # 3
            "from resource import getrlimit\n"  # 4
            "from platform import system as os_name\n"  # 5
            "from os import uname\n"  # 6
            "import platform as p\n"  # 7
            "import os as o\n"  # 8
            "import sys\n"  # 9
            "import signal\n"  # 10
            "import subprocess\n"  # 11
            "from .resource import local\n"  # 12: a module of this repository, not the platform's
            "from . import pwd\n"  # 13
            "\n"  # 14
            "\n"  # 15
            "def describe(command, pid):\n"  # 16
            "    p.system(), p.machine(), p.release(), p.python_version()\n"  # 17
            "    o.uname(), sys.getwindowsversion(), o.getuid()\n"  # 18
            "    o.kill(pid, signal.SIGKILL), o.kill(pid, signal.SIGTERM)\n"  # 19
            "    subprocess.run(command, start_new_session=True, check=False)\n"  # 20
            "    subprocess.run(command, preexec_fn=None, process_group=0, startupinfo=None)\n"  # 21
            "    return o.open(command, o.O_RDONLY | o.O_BINARY)\n"  # 22
        )
        sanctioned = (
            'PLATFORM_ALLOWED = {"platform.system": "reports the platform a run was made on"}\n'
            "import platform\n"
            "SYSTEM = platform.system()\n"
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deployer/strayed.py": source,
                    "deployer/platform_support.py": source,
                    "tools/sanctioned.py": sanctioned,
                },
            )
            move = "; move it behind deployer/platform_support.py"
            expected = [
                (1, "fcntl"),
                (2, "pwd"),
                (3, "grp"),
                (3, "nt"),
                (3, "posix"),
                (3, "pty"),
                (3, "termios"),
                (3, "tty"),
                (4, "resource"),
                (5, "platform.system"),
                (6, "os.uname"),
                (17, "platform.machine"),
                (17, "platform.release"),
                (17, "platform.system"),
                (18, "os.getuid"),
                (18, "os.uname"),
                (18, "sys.getwindowsversion"),
                (19, "signal.SIGKILL"),
                (20, "start_new_session"),
                (21, "preexec_fn"),
                (21, "process_group"),
                (21, "startupinfo"),
                (22, "os.O_BINARY"),
            ]
            self.assertEqual(
                [f"deployer/strayed.py:{line} names {token}{move}" for line, token in expected],
                platform_code_problems(root),
            )

    def test_platform_policy_finds_executable_extensions_stripped_appended_or_compared(self) -> None:
        assumed = (
            "import os\n"  # 1
            "from pathlib import Path\n"  # 2
            "\n"  # 3
            "\n"  # 4
            "def program(name, path):\n"  # 5
            '    name.removesuffix(".exe")\n'  # 6
            '    name.lower().endswith((".cmd", ".BAT"))\n'  # 7
            '    Path(name).with_suffix(".exe")\n'  # 8
            '    path.suffix == ".exe"\n'  # 9
            '    os.path.splitext(name)[1].casefold() in frozenset({".bat", ".py"})\n'  # 10
            '    name + ".exe"\n'  # 11
            '    f"{name}.cmd --version"\n'  # 12
            '    name.replace(".exe", "")\n'  # 13
            '    name.rstrip(".exe")\n'  # 14
            '    path.name == "bash.exe"\n'  # 15
        )
        # Strings that only hold an extension, and scripts compared by type, assume no platform.
        innocent = (
            "from pathlib import Path\n"
            'READER = Path(__file__).with_name("worktrees-powershell.ps1")\n'
            'PATTERN = "*.exe"\n'
            'HINT = "set GIT_BASH to its bash.exe"\n'
            'CASES = "bash | bash.exe | sh | sh.exe"\n'
            "\n"
            "\n"
            "def kind(path, name):\n"
            '    path.suffix == ".ps1"\n'
            '    name.endswith(".py")\n'
            '    name + ".executable"\n'
            '    f"{name}.exec"\n'
            '    f"{name} is not bash.exe"\n'
            '    "bash.exe" + name\n'
        )
        sanctioned = (
            'PLATFORM_ALLOWED = {".exe": "names the program the Windows installer lays down"}\n'
            'PROGRAM = "git" + ".exe"\n'
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "tools/assumed.py": assumed,
                    "deployer/platform_support.py": assumed,
                    "tools/innocent.py": innocent,
                    "tools/sanctioned.py": sanctioned,
                },
            )
            move = "; move it behind deployer/platform_support.py"
            expected = [
                (6, ".exe"),
                (7, ".bat"),
                (7, ".cmd"),
                (8, ".exe"),
                (9, ".exe"),
                (10, ".bat"),
                (11, ".exe"),
                (12, ".cmd"),
                (13, ".exe"),
                (14, ".exe"),
                (15, ".exe"),
            ]
            self.assertEqual(
                [f"tools/assumed.py:{line} names {token}{move}" for line, token in expected],
                platform_code_problems(root),
            )

    def test_an_appended_extension_ends_at_an_ascii_word_character_alone(self) -> None:
        # Under IGNORECASE, [A-Za-z] would also take the letters that fold to ASCII: the long s, the Kelvin sign, the
        # dotless i, and the dotted capital I. Those are no word character of the class as written.
        for after in ("", " --version", "\u017f", "\u212a", "\u0131", "\u0130"):
            with self.subTest(after=after):
                match = APPENDED_EXTENSION.match(f".EXE{after}")
                self.assertIsNotNone(match)
                assert match is not None
                self.assertEqual(".EXE", match.group(1))
        for after in ("s", "K", "_", "1", "cutable"):
            with self.subTest(after=after):
                self.assertIsNone(APPENDED_EXTENSION.match(f".exe{after}"))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, {"tools/kelvin.py": 'def program(name):\n    return name + ".exe\u212a"\n'})
            self.assertEqual(
                ["tools/kelvin.py:2 names .exe; move it behind deployer/platform_support.py"],
                platform_code_problems(root),
            )

    def test_platform_policy_reads_every_skills_scripts_but_the_suites_and_skill_cores_seam_modules(self) -> None:
        # ejryan89-skill-core holds platform behavior a skill's script needs too, in the seam modules CLAUDE.md names,
        # which the policy leaves whole as it leaves platform_support, whether or not one names a token; any other of
        # its modules, and every other skill's, shipped or this repository's own, is held to its own PLATFORM_ALLOWED.
        # Suites, like tools/' suites under tests/tools/, are not read.
        core = "skills/ejryan89-skill-core/scripts"
        platform = "import sys\n\nWINDOWS = sys.platform == 'win32'\n"
        allowed = 'PLATFORM_ALLOWED = {"sys.platform": "a reason"}\n'
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    f"{core}/held.py": "from pathlib import PureWindowsPath\n\nNAME = PureWindowsPath('a').name\n",
                    f"{core}/sanctioned.py": (
                        'import sys\n\nPLATFORM_ALLOWED = {"sys.platform": "a reason"}\nWINDOWS = sys.platform == "w"\n'
                    ),
                    f"{core}/stale.py": 'PLATFORM_ALLOWED = {"sys.platform": "a reason"}\n',
                    f"{core}/job_tree.py": "import ctypes\nimport sys\n\nWINDOWS = sys.platform == 'win32'\n",
                    f"{core}/path_keys.py": "VALUE = 1\n",
                    f"{core}/test_held.py": "import sys\n\nWINDOWS = sys.platform == 'win32'\n",
                    "skills/other/scripts/tool.py": platform,
                    "skills/other/scripts/parts/nested.py": platform,
                    "skills/other/scripts/sanctioned.py": platform + allowed,
                    "skills/other/scripts/stale.py": allowed,
                    "skills/other/scripts/job_tree.py": platform,
                    "skills/other/scripts/test_tool.py": platform,
                    ".claude/skills/own/scripts/tool.py": platform,
                    ".claude/skills/own/scripts/test_tool.py": platform,
                },
            )
            remedy = "move it into one of ejryan89-skill-core's seam modules, or state why in its PLATFORM_ALLOWED"
            self.assertEqual(
                [
                    f".claude/skills/own/scripts/tool.py:3 names sys.platform; {remedy}",
                    f"{core}/held.py:1 names pathlib.PureWindowsPath; {remedy}",
                    f"skills/other/scripts/job_tree.py:3 names sys.platform; {remedy}",
                    f"skills/other/scripts/parts/nested.py:3 names sys.platform; {remedy}",
                    f"skills/other/scripts/tool.py:3 names sys.platform; {remedy}",
                    f"{core}/stale.py: PLATFORM_ALLOWED allows sys.platform, which it no longer names",
                    "skills/other/scripts/stale.py: PLATFORM_ALLOWED allows sys.platform, which it no longer names",
                ],
                platform_code_problems(root),
            )

    def test_the_skill_core_seam_is_the_exception_list_claude_md_gives(self) -> None:
        # CLAUDE.md names each ejryan89-skill-core module that holds operating-system behavior a skill's script needs,
        # such as path_keys.py's case folding, which names no platform token; the policy leaves exactly those whole.
        text = (REPOSITORY / "CLAUDE.md").read_text(encoding="utf-8")
        start = text.index("The exceptions are what ejryan89-skill-core holds")
        end = text.index("A module states a sanctioned exception", start)
        listed = re.findall(r"`([a-z_]+\.py)`", text[start:end])
        self.assertTrue(listed)
        self.assertEqual(sorted(listed), sorted(module.rsplit("/", 1)[1] for module in SKILL_CORE_SEAM))

    def test_the_skill_core_seam_names_modules_that_exist(self) -> None:
        for module in SKILL_CORE_SEAM:
            with self.subTest(module=module):
                self.assertTrue((REPOSITORY / module).is_file(), module)

    def test_platform_policy_finds_windows_process_names_variables_ntpath_taskkill_proc_and_dict_keywords(
        self,
    ) -> None:
        strayed = (
            "import importlib\n"  # 1
            "import ntpath\n"  # 2
            "import os\n"  # 3
            "import subprocess as sp\n"  # 4
            "from ntpath import join\n"  # 5
            "from subprocess import CREATE_NO_WINDOW, STARTUPINFO, run\n"  # 6
            "\n"  # 7
            "\n"  # 8
            "def start(command, pid):\n"  # 9
            "    sp.CREATE_NEW_PROCESS_GROUP | sp.DETACHED_PROCESS | sp.HIGH_PRIORITY_CLASS\n"  # 10
            "    sp.STARTF_USESHOWWINDOW, sp.SW_HIDE, sp.STD_OUTPUT_HANDLE\n"  # 11
            '    os.environ["PATHEXT"], os.environ.get("SystemRoot"), os.getenv("COMSPEC")\n'  # 12
            '    run(["taskkill", "/F", "/T", "/PID", str(pid)], check=False)\n'  # 13
            '    open("/proc/self/stat"), f"/proc/{pid}/stat", "cat /proc/1/cmdline", "/proc"\n'  # 14
            '    sp.run(command, **{"creationflags": 0, "start_new_session": True})\n'  # 15
            "    options = {}\n"  # 16
            '    options["startupinfo"] = None\n'  # 17
            '    options.setdefault("preexec_fn", None)\n'  # 18
            '    getattr(sp, "CREATE_NO_WINDOW", 0), hasattr(os, "fork"), getattr(os, "getuid")()\n'  # 19
            '    importlib.import_module("ntpath"), __import__("winreg")\n'  # 20
            '    importlib.import_module(name="msvcrt")\n'  # 21
        )
        # Portable subprocess names, other strings, and a keyword dict platform_support builds assume no platform.
        innocent = (
            "import importlib\n"
            "import os\n"
            "import subprocess\n"
            "\n"
            "from deployer import platform_support\n"
            "\n"
            "\n"
            "def start(command, holder):\n"
            "    subprocess.run(command, stdout=subprocess.STDOUT, stderr=subprocess.DEVNULL, check=False)\n"
            "    subprocess.run(command, **platform_support.process_options())\n"
            '    subprocess.run(command, **{"check": False, "text": True})\n'
            '    os.environ["PATH"], os.environ.get("SYSTEMROOTS"), "PATHEXT is a Windows variable"\n'
            '    "taskkills", "ntpath", "/process", "lib/proc/x", "~proc", "/procfs"\n'
            '    "creationflag", "the creationflags keyword"\n'
            '    getattr(holder, "CREATE_NO_WINDOW"), getattr(subprocess, "run"), hasattr(os, "sep")\n'
            '    importlib.import_module("json"), getattr(subprocess, command)\n'
        )
        sanctioned = (
            "PLATFORM_ALLOWED = {\n"
            '    "/proc": "reads the Linux process table the canary checks",\n'
            '    "subprocess.CREATE_NO_WINDOW": "starts the Windows runner without a console",\n'
            '    "COMSPEC": "names the shell the runner reports",\n'
            "}\n"
            "import subprocess\n"
            'STAT = "/proc/self/stat"\n'
            "FLAGS = subprocess.CREATE_NO_WINDOW\n"
            'SHELL = "COMSPEC"\n'
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "tools/strayed.py": strayed,
                    "deployer/platform_support.py": strayed,
                    "tools/innocent.py": innocent,
                    "tools/sanctioned.py": sanctioned,
                },
            )
            move = "; move it behind deployer/platform_support.py"
            expected = [
                (2, "ntpath"),
                (5, "ntpath"),
                (6, "subprocess.CREATE_NO_WINDOW"),
                (6, "subprocess.STARTUPINFO"),
                (10, "subprocess.CREATE_NEW_PROCESS_GROUP"),
                (10, "subprocess.DETACHED_PROCESS"),
                (10, "subprocess.HIGH_PRIORITY_CLASS"),
                (11, "subprocess.STARTF_USESHOWWINDOW"),
                (11, "subprocess.STD_OUTPUT_HANDLE"),
                (11, "subprocess.SW_HIDE"),
                (12, "COMSPEC"),
                (12, "PATHEXT"),
                (12, "SystemRoot"),
                (13, "taskkill"),
                (14, "/proc"),
                (15, "creationflags"),
                (15, "start_new_session"),
                (17, "startupinfo"),
                (18, "preexec_fn"),
                (19, "os.fork"),
                (19, "os.getuid"),
                (19, "subprocess.CREATE_NO_WINDOW"),
                (20, "ntpath"),
                (20, "winreg"),
                (21, "msvcrt"),
            ]
            self.assertEqual(
                [f"tools/strayed.py:{line} names {token}{move}" for line, token in expected],
                platform_code_problems(root),
            )

    def test_filesystem_write_policy_counts_archive_extraction_creation_and_writable_archives(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deployer/archives.py": "import bz2\n"  # 1
                    "import dbm\n"  # 2
                    "import gzip\n"  # 3
                    "import lzma\n"  # 4
                    "import shelve\n"  # 5
                    "import shutil\n"  # 6
                    "import sqlite3\n"  # 7
                    "import tarfile\n"  # 8
                    "import zipfile as zf\n"  # 9
                    "from shutil import unpack_archive as unpack\n"  # 10
                    "from zipfile import ZipFile\n"  # 11
                    "from . import fsops\n"  # 12
                    "\n"  # 13
                    "\n"  # 14
                    "def run(archive, target, mode, options):\n"  # 15
                    "    with tarfile.open(archive) as handle:\n"  # 16: reads
                    '        handle.extractall(target, filter="data")\n'  # 17
                    '        handle.extract("member", target)\n'  # 18
                    '        handle.extractfile("member")\n'  # 19: reads
                    "    shutil.unpack_archive(archive, target)\n"  # 20
                    "    unpack(archive, extract_dir=target)\n"  # 21
                    '    shutil.make_archive(target, "zip", archive)\n'  # 22
                    '    ZipFile(archive, "w")\n'  # 23
                    '    zf.ZipFile(archive, mode="a")\n'  # 24
                    '    ZipFile(archive, "x")\n'  # 25
                    "    ZipFile(archive, mode)\n"  # 26: a mode the policy cannot read
                    "    ZipFile(archive, **options)\n"  # 27
                    "    ZipFile(archive)\n"  # 28: reads
                    '    zf.ZipFile(archive, mode="r").namelist()\n'  # 29: reads
                    '    tarfile.open(archive, "w:gz")\n'  # 30
                    '    tarfile.open(archive, "x|xz")\n'  # 31
                    '    tarfile.open(archive, "r:xz")\n'  # 32: reads, though its compression says x
                    '    tarfile.open(name=archive, mode="r|gz")\n'  # 33: reads
                    '    gzip.open(archive, "wb")\n'  # 34
                    "    gzip.open(archive)\n"  # 35: reads
                    '    bz2.open(archive, "rt")\n'  # 36: reads
                    '    lzma.LZMAFile(archive, mode="x")\n'  # 37
                    "    shelve.open(archive)\n"  # 38: creates the database by default
                    '    shelve.open(archive, "r")\n'  # 39: reads
                    "    dbm.open(archive)\n"  # 40: reads by default
                    '    dbm.open(archive, flag="c")\n'  # 41
                    "    sqlite3.connect(archive)\n"  # 42
                    "    fsops.extract_archive(archive, target)\n"  # 43: the sanctioned extraction
                    "\n"  # 44
                    "\n"  # 45
                    "def aliased(handle, target):\n"  # 46
                    "    extract = handle.extractall\n"  # 47
                    "    extract(target)\n",  # 48
                },
            )
            route = "; route it through deployer/fsops.py"
            expected = [
                (10, "shutil.unpack_archive"),
                (17, "extractall"),
                (18, "extract"),
                (20, "shutil.unpack_archive"),
                (21, "shutil.unpack_archive"),
                (22, "shutil.make_archive"),
                (23, "zipfile.ZipFile"),
                (24, "zipfile.ZipFile"),
                (25, "zipfile.ZipFile"),
                (26, "zipfile.ZipFile"),
                (27, "zipfile.ZipFile"),
                (30, "tarfile.open"),
                (31, "tarfile.open"),
                (34, "gzip.open"),
                (37, "lzma.LZMAFile"),
                (38, "shelve.open"),
                (41, "dbm.open"),
                (42, "sqlite3.connect"),
                (48, "extractall"),
            ]
            self.assertEqual(
                [f"deployer/archives.py:{line} writes with {token}{route}" for line, token in expected],
                filesystem_write_problems(root),
            )

    def test_an_allowed_archive_write_must_land_under_the_system_temporary_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            allowance = (
                "FSOPS_ALLOWED = {\n"
                '    "tempfile.mkdtemp": "a working directory under the system temporary directory",\n'
                '    "extractall": "extracts only into the directory mkdtemp made",\n'
                '    "extract": "extracts only into the directory mkdtemp made",\n'
                '    "shutil.unpack_archive": "unpacks only into the directory mkdtemp made",\n'
                '    "shutil.make_archive": "archives only into the directory mkdtemp made",\n'
                '    "zipfile.ZipFile": "writes only an archive in the directory mkdtemp made",\n'
                "}\n"
                "import shutil\n"
                "import tempfile\n"
                "import zipfile\n"
                "from pathlib import Path\n"
                "\n"
                "\n"
            )
            write_fixture_tree(
                root,
                {
                    # The archive read, the format, and the directory archived name no destination.
                    "deployer/kept.py": allowance + "def run(handle, archive):\n"
                    "    work = Path(tempfile.mkdtemp())\n"
                    '    handle.extractall(work, filter="data")\n'
                    "    handle.extractall(path=work)\n"
                    '    handle.extract("member", work)\n'
                    "    shutil.unpack_archive(archive, work)\n"
                    '    shutil.make_archive(work, "zip", archive)\n'
                    '    zipfile.ZipFile(work, "w")\n',
                    "deployer/strayed.py": allowance + "def run(handle, archive, elsewhere, options):\n"
                    "    work = Path(tempfile.mkdtemp())\n"
                    "    handle.extractall()\n"  # 17: the working directory
                    "    handle.extractall(elsewhere)\n"  # 18
                    "    handle.extractall(**options)\n"  # 19: an unpacking may hold any path
                    '    handle.extract("member")\n'  # 20: the working directory
                    '    handle.extract("member", path=elsewhere)\n'  # 21
                    "    shutil.unpack_archive(work)\n"  # 22: the working directory
                    "    shutil.unpack_archive(work, elsewhere)\n"  # 23
                    '    shutil.make_archive(elsewhere, "zip", work)\n'  # 24
                    '    zipfile.ZipFile(elsewhere, "w")\n',  # 25
                },
            )
            message = (
                "FSOPS_ALLOWED allows {} only under the system temporary directory, and this call may write elsewhere"
            )
            self.assertEqual(
                [
                    "deployer/strayed.py:17 " + message.format("extractall"),
                    "deployer/strayed.py:18 " + message.format("extractall"),
                    "deployer/strayed.py:19 " + message.format("extractall"),
                    "deployer/strayed.py:20 " + message.format("extract"),
                    "deployer/strayed.py:21 " + message.format("extract"),
                    "deployer/strayed.py:22 " + message.format("shutil.unpack_archive"),
                    "deployer/strayed.py:23 " + message.format("shutil.unpack_archive"),
                    "deployer/strayed.py:24 " + message.format("shutil.make_archive"),
                    "deployer/strayed.py:25 " + message.format("zipfile.ZipFile"),
                ],
                filesystem_write_problems(root),
            )

    def test_a_temporary_directory_is_kept_only_through_calls_that_keep_its_path(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            allowance = (
                "FSOPS_ALLOWED = {\n"
                '    "tempfile.mkdtemp": "a working directory under the system temporary directory",\n'
                '    "shutil.rmtree": "removes only the directory mkdtemp made",\n'
                "}\n"
                "import os\n"
                "import shutil\n"
                "import tempfile\n"
                "from pathlib import Path as P\n"
                "\n"
                "\n"
            )
            files = {
                "deployer/kept.py": allowance + "def run():\n"
                "    work = P(tempfile.mkdtemp())\n"
                "    named = os.fspath(P(tempfile.mkdtemp()))\n"
                "    text = str(tempfile.mkdtemp())\n"
                "    shutil.rmtree(work)\n"
                "    shutil.rmtree(named)\n"
                "    shutil.rmtree(text)\n",
                "deployer/strayed.py": allowance + "def unrelated_path(_):\n"
                '    return "/some/non-temporary/directory"\n'
                "def run():\n"
                "    path = unrelated_path(tempfile.mkdtemp())\n"
                "    shutil.rmtree(path)\n"  # 15: a function of the module's own may return any path
                "    joined = os.path.join(tempfile.mkdtemp())\n"
                "    shutil.rmtree(joined)\n"  # 17: a call that is not one that keeps the path
                "    wrapped = P(tempfile.mkdtemp(), 'x')\n"
                "    shutil.rmtree(wrapped)\n",  # 19: a second argument changes the path
                # A local function named Path is not pathlib's.
                "deployer/shadowed.py": allowance.replace("from pathlib import Path as P\n", "") + "def P(_):\n"
                '    return "/some/non-temporary/directory"\n'
                "def run():\n"
                "    work = P(tempfile.mkdtemp())\n"
                "    shutil.rmtree(work)\n",  # 14
            }
            write_fixture_tree(root, files)
            message = (
                "FSOPS_ALLOWED allows {} only under the system temporary directory, and this call may write elsewhere"
            )
            self.assertEqual(
                [
                    "deployer/shadowed.py:14 " + message.format("shutil.rmtree"),
                    "deployer/strayed.py:15 " + message.format("shutil.rmtree"),
                    "deployer/strayed.py:17 " + message.format("shutil.rmtree"),
                    "deployer/strayed.py:19 " + message.format("shutil.rmtree"),
                ],
                filesystem_write_problems(root),
            )

    def test_filesystem_write_policy_counts_file_io_logging_files_downloads_in_place_input_and_bytecode(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deployer/writes.py": "import compileall\n"
                    "import fileinput\n"
                    "import io\n"
                    "import logging\n"
                    "import py_compile\n"
                    "import urllib.request\n"
                    "from io import FileIO\n"
                    "from logging import handlers\n"
                    "\n"
                    "\n"
                    "def write(path, url, level, mode):\n"
                    '    io.FileIO(path, "w")\n'  # 12
                    '    FileIO(path, mode="ab")\n'  # 13
                    "    io.FileIO(path, mode)\n"  # 14: a mode the policy cannot read
                    "    logging.FileHandler(path)\n"  # 15
                    "    handlers.RotatingFileHandler(path)\n"  # 16
                    "    handlers.TimedRotatingFileHandler(path)\n"  # 17
                    "    handlers.WatchedFileHandler(path)\n"  # 18
                    "    logging.basicConfig(filename=path)\n"  # 19
                    "    urllib.request.urlretrieve(url, path)\n"  # 20
                    "    fileinput.input(path, True)\n"  # 21
                    "    fileinput.FileInput(path, inplace=level)\n"  # 22
                    "    py_compile.compile(path)\n"  # 23
                    "    compileall.compile_dir(path)\n"  # 24
                    "\n"
                    "\n"
                    "def read(path, level):\n"
                    "    io.FileIO(path)\n"
                    '    FileIO(path, "rb")\n'
                    "    logging.basicConfig(level=level)\n"
                    "    logging.getLogger(path)\n"
                    "    fileinput.input(path)\n"
                    "    fileinput.input(path, inplace=False)\n"
                    "    urllib.request.urlopen(path)\n",
                },
            )
            route = "; route it through deployer/fsops.py"
            self.assertEqual(
                [
                    f"deployer/writes.py:12 writes with io.FileIO{route}",
                    f"deployer/writes.py:13 writes with io.FileIO{route}",
                    f"deployer/writes.py:14 writes with io.FileIO{route}",
                    f"deployer/writes.py:15 writes with logging.FileHandler{route}",
                    f"deployer/writes.py:16 writes with logging.handlers.RotatingFileHandler{route}",
                    f"deployer/writes.py:17 writes with logging.handlers.TimedRotatingFileHandler{route}",
                    f"deployer/writes.py:18 writes with logging.handlers.WatchedFileHandler{route}",
                    f"deployer/writes.py:19 writes with logging.basicConfig{route}",
                    f"deployer/writes.py:20 writes with urllib.request.urlretrieve{route}",
                    f"deployer/writes.py:21 writes with fileinput.input{route}",
                    f"deployer/writes.py:22 writes with fileinput.FileInput{route}",
                    f"deployer/writes.py:23 writes with py_compile.compile{route}",
                    f"deployer/writes.py:24 writes with compileall.compile_dir{route}",
                ],
                filesystem_write_problems(root),
            )

    def test_an_allowed_logging_file_download_or_in_place_input_must_land_in_the_temporary_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            allowance = (
                "FSOPS_ALLOWED = {\n"
                '    "tempfile.mkdtemp": "a working directory under the system temporary directory",\n'
                '    "logging.FileHandler": "logs only inside the directory mkdtemp made",\n'
                '    "logging.basicConfig": "logs only inside the directory mkdtemp made",\n'
                '    "urllib.request.urlretrieve": "downloads only into the directory mkdtemp made",\n'
                '    "fileinput.input": "rewrites only inside the directory mkdtemp made",\n'
                "}\n"
                "import fileinput\n"
                "import logging\n"
                "import tempfile\n"
                "import urllib.request\n"
                "\n"
                "\n"
            )
            files = {
                # The mode, the level, and the address name no destination.
                "deployer/kept.py": allowance + "def run(url):\n"
                "    work = tempfile.mkdtemp()\n"
                '    logging.FileHandler(work, "w")\n'
                "    logging.basicConfig(filename=work, level=logging.INFO)\n"
                "    urllib.request.urlretrieve(url, work)\n"
                "    fileinput.input(work, inplace=True)\n",
                "deployer/strayed.py": allowance + "def run(url, elsewhere):\n"
                "    work = tempfile.mkdtemp()\n"
                "    logging.FileHandler(elsewhere)\n"  # 16
                "    logging.basicConfig(filename=elsewhere)\n"  # 17
                "    urllib.request.urlretrieve(url, filename=elsewhere)\n"  # 18
                "    urllib.request.urlretrieve(work)\n"  # 19: with no file it picks one itself
                "    fileinput.input(elsewhere, inplace=True)\n",  # 20
            }
            write_fixture_tree(root, files)
            message = (
                "FSOPS_ALLOWED allows {} only under the system temporary directory, and this call may write elsewhere"
            )
            self.assertEqual(
                [
                    "deployer/strayed.py:16 " + message.format("logging.FileHandler"),
                    "deployer/strayed.py:17 " + message.format("logging.basicConfig"),
                    "deployer/strayed.py:18 " + message.format("urllib.request.urlretrieve"),
                    "deployer/strayed.py:19 " + message.format("urllib.request.urlretrieve"),
                    "deployer/strayed.py:20 " + message.format("fileinput.input"),
                ],
                filesystem_write_problems(root),
            )

    def test_filesystem_write_policy_counts_a_write_callable_passed_as_a_value(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deployer/passed.py": "import functools\n"
                    "import os\n"
                    "import shutil\n"
                    "from pathlib import Path\n"
                    "\n"
                    "\n"
                    "def run(paths, texts, path, work):\n"
                    "    list(map(Path.write_text, paths, texts))\n"  # 8
                    "    sorted(paths, key=os.remove)\n"  # 9
                    "    work(callback=shutil.rmtree)\n"  # 10
                    '    handlers = {"remove": os.remove}\n'  # 11
                    "    remove = os.unlink\n"
                    "    list(map(remove, paths))\n"  # 13: an alias passed on
                    "    functools.partial(path.mkdir, parents=True)\n"  # 14
                    "    list(map(open, paths))\n"  # 15: the caller may pass a writing mode
                    "    work(opener=path.open)\n"  # 16
                    "    return handlers\n"
                    "\n"
                    "\n"
                    "def read(paths, path, work):\n"
                    "    list(map(Path.read_text, paths))\n"
                    "    sorted(paths, key=os.path.getsize)\n"
                    "    work(callback=shutil.which)\n"
                    '    readers = {"read": path.read_bytes}\n'
                    "    writer = open\n"
                    '    writer(path, "rb")\n'
                    "    return readers, path.name, os.sep\n",
                },
            )
            route = "; route it through deployer/fsops.py"
            self.assertEqual(
                [
                    f"deployer/passed.py:8 writes with write_text{route}",
                    f"deployer/passed.py:9 writes with os.remove{route}",
                    f"deployer/passed.py:10 writes with shutil.rmtree{route}",
                    f"deployer/passed.py:11 writes with os.remove{route}",
                    f"deployer/passed.py:13 writes with os.unlink{route}",
                    f"deployer/passed.py:14 writes with mkdir{route}",
                    f"deployer/passed.py:15 writes with open{route}",
                    f"deployer/passed.py:16 writes with open{route}",
                ],
                filesystem_write_problems(root),
            )

    def test_filesystem_write_policy_counts_skill_cores_atomic_replace(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deployer/replaced.py": "import atomic_file\n"
                    "from atomic_file import replace_text\n"  # 2
                    "import json_writer\n"
                    "\n"
                    "def run(path):\n"
                    '    atomic_file.replace_bytes(path, b"")\n'  # 6
                    '    replace_text(path, "")\n'  # 7
                    '    atomic_file.create_bytes(path, b"")\n'  # 8
                    '    atomic_file.replace_tracked(path, NAME, "")\n'  # 9
                    "    json_writer.write(path, {})\n"  # 10
                    "    return atomic_file.UnfinishedCopyError\n",
                    "deployer/writer.py": "import atomic_file\n\n\ndef run(work):\n    work(atomic_file)\n",  # 5
                    "tools/elsewhere.py": 'from atomic_file import replace_text\nreplace_text(PATH, "")\n',
                },
            )
            route = "; route it through deployer/fsops.py"
            self.assertEqual(
                [
                    f"deployer/replaced.py:2 writes with atomic_file.replace_text{route}",
                    f"deployer/replaced.py:6 writes with atomic_file.replace_bytes{route}",
                    f"deployer/replaced.py:7 writes with atomic_file.replace_text{route}",
                    f"deployer/replaced.py:8 writes with atomic_file.create_bytes{route}",
                    f"deployer/replaced.py:9 writes with atomic_file.replace_tracked{route}",
                    f"deployer/replaced.py:10 writes with json_writer.write{route}",
                    f"deployer/writer.py:5 writes with atomic_file{route}",
                ],
                filesystem_write_problems(root),
            )

    def test_tracked_write_policy_holds_each_tracked_write_of_a_tool_or_a_repository_script_to_replace_tracked(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            tracked = "import atomic_file\n"
            write_fixture_tree(
                root,
                {
                    # The stated limit: a module that neither calls replace_tracked nor names its mode is not read.
                    "tools/plain.py": 'from pathlib import Path\nPath("x").write_text("")\n',
                    "tools/moded.py": "import atomic_file\n"
                    "import json_writer\n"
                    "from atomic_file import TRACKED_FILE_MODE as MODE\n"
                    "json_writer.write(PATH, {}, mode=atomic_file.TRACKED_FILE_MODE)\n"  # 4
                    "LATER = MODE\n",  # 5
                    "tools/sanctioned.py": "import atomic_file\n"
                    'TRACKED_WRITES_ALLOWED = {"atomic_file.TRACKED_FILE_MODE": "a path the caller names"}\n'
                    "MODE = atomic_file.TRACKED_FILE_MODE\n",
                    "tools/nested/tracked.py": tracked + "import json_writer\n"
                    "import shutil\n"
                    'TRACKED_WRITES_ALLOWED = {"unlink": "a stale record", "shutil.rmtree": "a folder it made"}\n'
                    "def run(root, path):\n"
                    '    atomic_file.replace_tracked(root, NAME, "")\n'
                    '    path.write_text("")\n'  # 7
                    "    json_writer.write(path, {})\n"  # 8
                    "    path.unlink()\n",
                    ".claude/skills/x/scripts/script.py": tracked + "import shutil\n"
                    "def run(root, path):\n"
                    '    atomic_file.replace_tracked(root, NAME, "")\n'
                    '    shutil.copyfile(path, "y")\n',  # 5
                    ".claude/skills/x/scripts/test_script.py": tracked + 'atomic_file.replace_tracked(ROOT, NAME, "")\n'
                    'PATH.write_text("")\n',
                    "tools/malformed.py": 'TRACKED_WRITES_ALLOWED = {"unlink": ""}\n',
                    # The from-import and aliased forms of the tracked write, of the JSON writer, and of the mode.
                    "tools/imported.py": "from atomic_file import replace_tracked as put\n"
                    "import json_writer as jw\n"
                    "def run(root, path):\n"
                    '    put(root, NAME, "")\n'
                    "    jw.write(path, {})\n",  # 5
                    "tools/from_json.py": "import atomic_file as af\n"
                    "from json_writer import write as dump\n"
                    "def run(root, path):\n"
                    '    af.replace_tracked(root, NAME, "")\n'
                    "    dump(path, {}, mode=af.TRACKED_FILE_MODE)\n",  # 5
                },
            )
            fix = (
                "; write a tracked file through atomic_file.replace_tracked, or state why this is no tracked write in "
                "TRACKED_WRITES_ALLOWED"
            )
            beside = "in a module that writes a tracked file"
            self.assertEqual(
                [
                    f".claude/skills/x/scripts/script.py:5 writes with shutil.copyfile {beside}{fix}",
                    f"tools/from_json.py:5 names atomic_file.TRACKED_FILE_MODE, which only atomic_file.replace_tracked "
                    f"gives{fix}",
                    f"tools/from_json.py:5 writes with json_writer.write {beside}{fix}",
                    f"tools/imported.py:5 writes with json_writer.write {beside}{fix}",
                    "tools/malformed.py: TRACKED_WRITES_ALLOWED must map each token to the reason it is allowed",
                    f"tools/moded.py:4 names atomic_file.TRACKED_FILE_MODE, which only atomic_file.replace_tracked "
                    f"gives{fix}",
                    f"tools/moded.py:5 names atomic_file.TRACKED_FILE_MODE, which only atomic_file.replace_tracked "
                    f"gives{fix}",
                    f"tools/nested/tracked.py:7 writes with write_text {beside}{fix}",
                    f"tools/nested/tracked.py:8 writes with json_writer.write {beside}{fix}",
                    "tools/nested/tracked.py: TRACKED_WRITES_ALLOWED allows shutil.rmtree, which it no longer needs",
                ],
                tracked_write_problems(root),
            )

    def test_tracked_write_policy_names_a_folder_it_cannot_read_rather_than_passing_having_checked_nothing(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            nothing = "holds no module the tracked-write policy reads, so none was checked"
            self.assertEqual(
                [f"tools: {nothing}", f".claude/skills/*/scripts: {nothing}"], tracked_write_problems(root)
            )
            write_fixture_tree(
                root,
                {
                    "tools/broken.py": "def (:\n",
                    ".claude/skills/x/scripts/test_only.py": 'PATH.write_text("")\n',
                },
            )
            [unread, unreadable] = tracked_write_problems(root)
            self.assertEqual(f".claude/skills/*/scripts: {nothing}", unread)
            self.assertTrue(unreadable.startswith("tools/broken.py "), unreadable)

    def test_filesystem_write_policy_counts_skill_cores_refusing_rename_outside_fsops(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deployer/renamed.py": "import refusing_rename\n"
                    "from refusing_rename import rename_or_refuse\n"  # 2
                    "\n"
                    "\n"
                    "def run(source, destination):\n"
                    "    refusing_rename.rename_refusing_existing(source, destination)\n"  # 6
                    "    rename_or_refuse(source, destination)\n"  # 7
                    "    return refusing_rename.RENAME_REPLACES\n",
                    "deployer/fsops.py": "import refusing_rename\n\n\n"
                    "def move(source, destination):\n"
                    "    return refusing_rename.rename_refusing_existing(source, destination)\n",
                },
            )
            route = "; route it through deployer/fsops.py"
            self.assertEqual(
                [
                    f"deployer/renamed.py:2 writes with refusing_rename.rename_or_refuse{route}",
                    f"deployer/renamed.py:6 writes with refusing_rename.rename_refusing_existing{route}",
                    f"deployer/renamed.py:7 writes with refusing_rename.rename_or_refuse{route}",
                ],
                filesystem_write_problems(root),
            )

    def test_filesystem_write_policy_counts_skill_cores_tree_removal_outside_fsops(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deployer/removed.py": "import shutil\n"
                    "\n"
                    "import tree_removal\n"
                    "\n"
                    "\n"
                    "def run(path):\n"
                    "    tree_removal.remove_tree(path)\n"  # 7
                    "    shutil.rmtree(path, onexc=tree_removal.retry_writable)\n",  # 8, each call and value of it
                    "deployer/fsops.py": "import tree_removal\n\n\n"
                    "def remove(path):\n"
                    "    tree_removal.remove_tree(path)\n",
                },
            )
            route = "; route it through deployer/fsops.py"
            self.assertEqual(
                [
                    f"deployer/removed.py:7 writes with tree_removal.remove_tree{route}",
                    f"deployer/removed.py:8 writes with shutil.rmtree{route}",
                    f"deployer/removed.py:8 writes with tree_removal.retry_writable{route}",
                ],
                filesystem_write_problems(root),
            )

    def test_an_allowed_write_callable_passed_as_a_value_may_write_anywhere(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deployer/kept.py": 'FSOPS_ALLOWED = {"shutil.rmtree": "removes only the directory mkdtemp made",'
                    ' "tempfile.mkdtemp": "a working directory under the system temporary directory"}\n'
                    "import shutil\n"
                    "import tempfile\n"
                    "work = tempfile.mkdtemp()\n"
                    "shutil.rmtree(work)\n",
                    "deployer/passed.py": 'FSOPS_ALLOWED = {"shutil.rmtree": "removes only a temporary directory"}\n'
                    "import shutil\n"
                    "def run(paths):\n"
                    "    list(map(shutil.rmtree, paths))\n",
                },
            )
            self.assertEqual(
                [
                    "deployer/passed.py:4 FSOPS_ALLOWED allows shutil.rmtree only under the system temporary "
                    "directory, and a callable passed as a value may write anywhere"
                ],
                filesystem_write_problems(root),
            )

    def test_an_allowed_tempfile_call_must_name_its_prefix_and_suffix_by_literals_free_of_separators(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            allowance = (
                "FSOPS_ALLOWED = {\n"
                '    "tempfile.mkdtemp": "a working directory under the system temporary directory",\n'
                '    "tempfile.NamedTemporaryFile": "captured output under the system temporary directory",\n'
                "}\n"
                "import tempfile\n"
                "\n"
                "\n"
            )
            files = {
                "deployer/kept.py": allowance + "def run():\n"
                '    tempfile.mkdtemp(prefix="run-", suffix=None)\n'
                '    tempfile.mkdtemp(prefix=b"run-", suffix="..tmp")\n'
                '    tempfile.NamedTemporaryFile(suffix=".log")\n',
                "deployer/strayed.py": allowance + "def run(name):\n"
                '    tempfile.mkdtemp(prefix="../escape-")\n'  # 9: a separator leaves the temporary directory
                '    tempfile.mkdtemp(suffix="\\\\..\\\\escape")\n'  # 10: so does a Windows separator
                '    tempfile.mkdtemp(prefix=b"../escape-")\n'  # 11
                "    tempfile.mkdtemp(prefix=name)\n"  # 12: a prefix the policy cannot read
                '    tempfile.NamedTemporaryFile(suffix="/escape.log")\n',  # 13
            }
            write_fixture_tree(root, files)
            message = (
                "FSOPS_ALLOWED allows {} only under the system temporary directory, and this call may write elsewhere"
            )
            self.assertEqual(
                [
                    "deployer/strayed.py:9 " + message.format("tempfile.mkdtemp"),
                    "deployer/strayed.py:10 " + message.format("tempfile.mkdtemp"),
                    "deployer/strayed.py:11 " + message.format("tempfile.mkdtemp"),
                    "deployer/strayed.py:12 " + message.format("tempfile.mkdtemp"),
                    "deployer/strayed.py:13 " + message.format("tempfile.NamedTemporaryFile"),
                ],
                filesystem_write_problems(root),
            )

    def test_a_temporary_directory_name_rebound_by_any_binding_is_not_kept(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            allowance = (
                "FSOPS_ALLOWED = {\n"
                '    "tempfile.mkdtemp": "a working directory under the system temporary directory",\n'
                '    "shutil.rmtree": "removes only the directory mkdtemp made",\n'
                "}\n"
                "import shutil\n"
                "import tempfile\n"
                "\n"
                "\n"
                "def run(subject):\n"
                "    work = tempfile.mkdtemp()\n"
            )
            removal = "    shutil.rmtree(work)\n"  # 11 in every module
            rebindings = {
                "caught": "try:\n    pass\nexcept OSError as work:\n    pass\n",
                "imported": "import os.path as work\n",
                "defined": "def work():\n    pass\n",
                "classed": "class work:\n    pass\n",
                "captured": "def capture(subject):\n    match subject:\n        case [work]:\n            pass\n",
                "starred": "def capture(subject):\n    match subject:\n        case [*work]:\n            pass\n",
                "rest": "def capture(subject):\n    match subject:\n        case {**work}:\n            pass\n",
            }
            files = {"deployer/kept.py": allowance + removal}
            files |= {f"deployer/{name}.py": allowance + removal + rebound for name, rebound in rebindings.items()}
            write_fixture_tree(root, files)
            message = (
                "FSOPS_ALLOWED allows shutil.rmtree only under the system temporary directory, and this call may write "
                "elsewhere"
            )
            self.assertEqual(
                [f"deployer/{name}.py:11 {message}" for name in sorted(rebindings)],
                filesystem_write_problems(root),
            )

    def test_filesystem_write_policy_reads_a_callable_named_by_a_literal_and_a_module_passed_as_a_value(self) -> None:
        dynamic = (
            "import importlib\n"  # 1
            "import operator\n"  # 2
            "import shutil\n"  # 3
            "from operator import methodcaller\n"  # 4
            "from pathlib import Path\n"  # 5
            "\n"  # 6
            "\n"  # 7
            "class Holder:\n"  # 8
            "    def __init__(self, fs=shutil):\n"  # 9
            "        self.fs = fs\n"  # 10: the module is called later through an attribute
            "        self.other = shutil\n"  # 11
            "\n"  # 12
            "    def go(self, path, text, name, factory, paths):\n"  # 13
            "        self.fs.rmtree(path)\n"  # 14
            '        getattr(shutil, "rmtree")(path)\n'  # 15
            '        importlib.import_module("shutil").rmtree(path)\n'  # 16
            '        __import__("os").remove(path)\n'  # 17
            '        operator.methodcaller("write_text", text)(path)\n'  # 18: counted, and its call unresolved
            "        list(map(methodcaller(name), paths))\n"  # 19: a method name the policy cannot read
            '        list(map(operator.attrgetter("unlink"), paths))\n'  # 20
            "        factory()(path)\n"  # 21: unresolved
            '        remove = getattr(shutil, "rmtree")\n'  # 22
            '        module = importlib.import_module("shutil")\n'  # 23
            '        getattr(path, "write_text")(text)\n'  # 24
            '        list(map(getattr(shutil, "rmtree"), paths))\n'  # 25
            "        return remove, module, Path\n"  # 26
        )
        # Reads named by literals, a copy that is not a Path's, and a module's own move function write nothing.
        reads = (
            "import copy\n"
            "import importlib\n"
            "import operator\n"
            "import os\n"
            "import shutil\n"
            "from . import fsops\n"
            "\n"
            "\n"
            "class Holder:\n"
            "    def __init__(self, root):\n"
            "        self.root = root\n"
            "\n"
            "    def go(self, path, values, paths):\n"
            '        getattr(path, "read_text")()\n'
            '        importlib.import_module("json").dumps(values)\n'
            '        list(map(operator.methodcaller("read_text"), paths))\n'
            '        list(map(operator.attrgetter("name"), paths))\n'
            '        list(map(operator.methodcaller("copy"), paths))\n'
            '        hasattr(os, "remove"), getattr(shutil, "which")("git")\n'
            "        values.copy(), copy.copy(values), fsops.move(path, path)\n"
            "        return self.root\n"
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, {"deployer/dynamic.py": dynamic, "deployer/reads.py": reads})
            route = "; route it through deployer/fsops.py"
            written = [
                (10, "shutil"),
                (11, "shutil"),
                (15, "shutil.rmtree"),
                (16, "shutil.rmtree"),
                (17, "os.remove"),
                (18, "write_text"),
                (19, "operator.methodcaller"),
                (20, "unlink"),
                (22, "shutil.rmtree"),
                (23, "shutil"),
                (24, "write_text"),
                (25, "shutil.rmtree"),
            ]
            self.assertEqual(
                [f"deployer/dynamic.py:{line} writes with {token}{route}" for line, token in written]
                + [
                    "deployer/dynamic.py:18 cannot resolve the callable operator.methodcaller('write_text', text) "
                    "returns; call a known callable instead",
                    "deployer/dynamic.py:21 cannot resolve the callable factory() returns; "
                    "call a known callable instead",
                ],
                filesystem_write_problems(root),
            )

    def test_filesystem_write_policy_reads_a_module_lookup_and_a_chained_literal_lookup_or_reports_it(self) -> None:
        lookups = (
            "import importlib\n"  # 1
            "import shutil\n"  # 2
            "import sys\n"  # 3
            "\n"  # 4
            "\n"  # 5
            "def go(path, name, handlers, kind):\n"  # 6
            '    sys.modules["shutil"].rmtree(path)\n'  # 7
            '    getattr(importlib, "import_module")("shutil").rmtree(path)\n'  # 8
            '    shutil.__dict__["rmtree"](path)\n'  # 9
            '    module = sys.modules["shutil"]\n'  # 10: the module is called later through the name
            "    handlers[kind](path)\n"  # 11: unresolved
            "    shutil.__dict__[name](path)\n"  # 12: unresolved
            "    importlib.import_module(name).rmtree(path)\n"  # 13: unresolved
            "    sys.modules[name].rmtree(path)\n"  # 14: unresolved
            '    __import__("os").__dict__["remove"](path)\n'  # 15
            "    return module\n"  # 16
        )
        # Reads reached through the same lookups, and a call through an item's attribute, write nothing.
        reads = (
            "import importlib\n"
            "import sys\n"
            "\n"
            "\n"
            "def go(path, values, handlers):\n"
            '    sys.modules["json"].dumps(values)\n'
            '    getattr(importlib, "import_module")("json").dumps(values)\n'
            '    sys.modules["shutil"].which("git"), sys.modules["os"].__dict__["getcwd"]()\n'
            '    handlers["x"].run(path), values[0].strip()\n'
            '    return sys.modules["json"]\n'
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, {"deployer/lookups.py": lookups, "deployer/reads.py": reads})
            route = "; route it through deployer/fsops.py"
            written = [
                (7, "shutil.rmtree"),
                (8, "shutil.rmtree"),
                (9, "shutil.rmtree"),
                (10, "shutil"),
                (15, "os.remove"),
            ]
            unresolved = [
                (11, "the callable handlers[kind] looks up"),
                (12, "the callable shutil.__dict__[name] looks up"),
                (13, "the module importlib.import_module(name) names"),
                (14, "the module sys.modules[name] names"),
            ]
            self.assertEqual(
                [f"deployer/lookups.py:{line} writes with {token}{route}" for line, token in written]
                + [
                    f"deployer/lookups.py:{line} cannot resolve {lookup}; call a known callable instead"
                    for line, lookup in unresolved
                ],
                filesystem_write_problems(root),
            )

    def test_an_allowed_write_named_by_a_literal_must_land_in_the_temporary_directory(self) -> None:
        allowance = (
            "FSOPS_ALLOWED = {\n"
            '    "tempfile.mkdtemp": "a working directory under the system temporary directory",\n'
            '    "shutil.rmtree": "removes only the directory mkdtemp made",\n'
            "}\n"
            "import importlib\n"
            "import shutil\n"
            "import tempfile\n"
            "\n"
            "\n"
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deployer/kept.py": allowance + "def run():\n"
                    "    work = tempfile.mkdtemp()\n"
                    '    getattr(shutil, "rmtree")(work)\n'
                    '    importlib.import_module("shutil").rmtree(work)\n',
                    "deployer/strayed.py": allowance + "def run(elsewhere):\n"
                    "    tempfile.mkdtemp()\n"
                    '    getattr(shutil, "rmtree")(elsewhere)\n'  # 12
                    '    importlib.import_module("shutil").rmtree(elsewhere)\n',  # 13
                },
            )
            message = (
                "FSOPS_ALLOWED allows shutil.rmtree only under the system temporary directory, and this call may write "
                "elsewhere"
            )
            self.assertEqual(
                [f"deployer/strayed.py:12 {message}", f"deployer/strayed.py:13 {message}"],
                filesystem_write_problems(root),
            )

    def test_filesystem_write_policy_counts_logging_configurations_app_archives_environments_and_path_copies(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deployer/writes.py": "import logging.config\n"  # 1
                    "import venv\n"  # 2
                    "import zipapp\n"  # 3
                    "from logging.config import dictConfig\n"  # 4
                    "from pathlib import Path\n"  # 5
                    "\n"  # 6
                    "\n"  # 7
                    "def write(config, path, target, paths):\n"  # 8
                    "    logging.config.dictConfig(config)\n"  # 9
                    "    logging.config.fileConfig(path)\n"  # 10
                    "    zipapp.create_archive(path)\n"  # 11
                    "    venv.create(path)\n"  # 12
                    "    venv.EnvBuilder(with_pip=False)\n"  # 13
                    "    Path(path).copy(target)\n"  # 14
                    "    path.move(target=target)\n"  # 15
                    "    list(map(Path.copy, paths))\n"  # 16
                    "    return dictConfig\n",
                    "deployer/reads.py": "import copy\n"
                    "import logging\n"
                    "from . import fsops\n"
                    "\n"
                    "\n"
                    "def read(values, path):\n"
                    "    logging.getLogger(path)\n"
                    "    values.copy(), copy.copy(values), fsops.move(path, path)\n",
                },
            )
            route = "; route it through deployer/fsops.py"
            written = [
                (4, "logging.config.dictConfig"),
                (9, "logging.config.dictConfig"),
                (10, "logging.config.fileConfig"),
                (11, "zipapp.create_archive"),
                (12, "venv.create"),
                (13, "venv.EnvBuilder"),
                (14, "copy"),
                (15, "move"),
                (16, "copy"),
                (17, "logging.config.dictConfig"),
            ]
            self.assertEqual(
                [f"deployer/writes.py:{line} writes with {token}{route}" for line, token in written],
                filesystem_write_problems(root),
            )

    def test_platform_policy_finds_posix_signals_and_process_calls_windows_only_names_tasklist_and_windows_paths(
        self,
    ) -> None:
        strayed = (
            "import os\n"  # 1
            "import signal\n"  # 2
            "import subprocess\n"  # 3
            "import sys\n"  # 4
            "import winsound\n"  # 5
            "import syslog, _overlapped\n"  # 6
            "from pathlib import PureWindowsPath, WindowsPath\n"  # 7
            "import pathlib\n"  # 8
            "\n"  # 9
            "\n"  # 10
            "def stop(pid, path):\n"  # 11
            "    signal.SIGHUP, signal.SIGQUIT, signal.SIGALRM, signal.SIGUSR1, signal.SIGCHLD, signal.SIGPIPE\n"  # 12
            "    signal.alarm(1), signal.setitimer(signal.ITIMER_REAL, 1)\n"  # 13
            "    os.wait(), os.waitpid(pid, os.WNOHANG), os.getpgid(pid), os.setpgrp()\n"  # 14
            "    os.open(path, os.O_RDONLY | os.O_CLOEXEC)\n"  # 15
            "    os.add_dll_directory(path), sys.winver\n"  # 16
            '    subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], check=False)\n'  # 17
            '    os.environ.get("WINDIR"), os.environ["ProgramFiles(x86)"], os.getenv("programdata")\n'  # 18
            "    pathlib.PosixPath(path), pathlib.PureWindowsPath(path).anchor\n"  # 19
        )
        # Signals both platforms define, portable process calls, and POSIX path rules assume no platform.
        innocent = (
            "import os\n"
            "import signal\n"
            "from pathlib import PurePosixPath\n"
            "\n"
            "\n"
            "def stop(pid, path):\n"
            "    signal.SIGINT, signal.SIGTERM, signal.SIGABRT\n"
            "    os.waitpid(pid, 0), os.kill(pid, signal.SIGTERM)\n"
            "    os.open(path, os.O_RDONLY)\n"
            '    PurePosixPath(path).suffix, "tasklists", os.environ.get("WINDIRS")\n'
        )
        sanctioned = (
            'PLATFORM_ALLOWED = {"pathlib.PureWindowsPath": "refuses a drive on every platform"}\n'
            "from pathlib import PureWindowsPath\n"
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "tools/strayed.py": strayed,
                    "deployer/platform_support.py": strayed,
                    "tools/innocent.py": innocent,
                    "tools/sanctioned.py": sanctioned,
                },
            )
            move = "; move it behind deployer/platform_support.py"
            expected = [
                (5, "winsound"),
                (6, "_overlapped"),
                (6, "syslog"),
                (7, "pathlib.PureWindowsPath"),
                (7, "pathlib.WindowsPath"),
                (12, "signal.SIGALRM"),
                (12, "signal.SIGCHLD"),
                (12, "signal.SIGHUP"),
                (12, "signal.SIGPIPE"),
                (12, "signal.SIGQUIT"),
                (12, "signal.SIGUSR1"),
                (13, "signal.alarm"),
                (13, "signal.setitimer"),
                (14, "os.WNOHANG"),
                (14, "os.getpgid"),
                (14, "os.setpgrp"),
                (14, "os.wait"),
                (15, "os.O_CLOEXEC"),
                (16, "os.add_dll_directory"),
                (16, "sys.winver"),
                (17, "tasklist"),
                (18, "ProgramFiles(x86)"),
                (18, "WINDIR"),
                (18, "programdata"),
                (19, "pathlib.PosixPath"),
                (19, "pathlib.PureWindowsPath"),
            ]
            self.assertEqual(
                [f"tools/strayed.py:{line} names {token}{move}" for line, token in expected],
                platform_code_problems(root),
            )


@pytest.mark.parametrize(
    "prefix",
    [
        pytest.param("writer = open\nwriter = open\n", id="bound twice"),
        pytest.param("writer = open\nwriter = None\n", id="rebound to a value"),
        pytest.param("writer = missing\n", id="bound to an unknown name"),
        pytest.param("writer = other\nother = writer\n", id="cyclic"),
        pytest.param("writer = open\nfor writer in callbacks:\n    pass\n", id="rebound by a loop"),
        pytest.param("writer = open\nwith callback as writer:\n    pass\n", id="rebound by a with"),
        pytest.param("import builtins as writer\nwriter = None\n", id="rebound module"),
    ],
)
def test_filesystem_write_policy_reports_ambiguous_assigned_callables(tmp_path: Path, prefix: str) -> None:
    function = "writer.open" if prefix.startswith("import ") else "writer"
    source = prefix + f'{function}("x", "w")\n'
    write_fixture_tree(tmp_path, {"deployer/ambiguous.py": source})
    assert [
        f"deployer/ambiguous.py:{len(source.splitlines())} cannot resolve callable alias "
        f"{function}; use a single binding to a known callable"
    ] == filesystem_write_problems(tmp_path)


# Each form of the one catalogue of lookups by name that attribute_lookups reads beyond getattr and __dict__, as the
# import it needs and the expression that reads `{owner}`'s attribute `{name}`.
LOOKUP_FORMS = [
    pytest.param("import inspect", "inspect.getattr_static({owner}, '{name}')", id="inspect.getattr_static"),
    pytest.param("", "object.__getattribute__({owner}, '{name}')", id="object.__getattribute__"),
    pytest.param("", "{owner}.__getattribute__('{name}')", id="a bound __getattribute__"),
    pytest.param("import operator", "operator.attrgetter('{name}')({owner})", id="operator.attrgetter"),
    pytest.param("", "vars({owner})['{name}']", id="vars"),
]


@pytest.mark.parametrize(("imports", "lookup"), LOOKUP_FORMS)
def test_platform_policy_reads_a_token_named_by_any_lookup_by_name(imports: str, lookup: str) -> None:
    source = f"import os\n{imports}\nVALUE = {lookup.format(owner='os', name='fork')}\n"
    assert (3, "os.fork") in _platform_names(ast.parse(source), set())


@pytest.mark.parametrize(("imports", "lookup"), LOOKUP_FORMS)
def test_filesystem_write_policy_reads_a_write_called_through_any_lookup_by_name(
    tmp_path: Path, imports: str, lookup: str
) -> None:
    called = lookup.format(owner="shutil", name="rmtree")
    source = f"import shutil\n{imports}\n\n\ndef go(path):\n    {called}(path)\n    return {called}\n"
    write_fixture_tree(tmp_path, {"deployer/lookups.py": source})
    route = "; route it through deployer/fsops.py"
    # The call and the callable handed on as a value are both read, and the module the lookup reads on is not.
    assert [f"deployer/lookups.py:{line} writes with shutil.rmtree{route}" for line in (6, 7)] == (
        filesystem_write_problems(tmp_path)
    )


# Each callee form that chooses a write by a value, which the write policy reads only as far as a callable passed as a
# value: the indirection policy refuses every one at the source in the deployer, as in every module the claim policies
# read, so no write reaches the filesystem through one unread.
CHOSEN_CALLEE_FORMS = [
    pytest.param("(shutil.rmtree or print)", id="an or"),
    pytest.param("(print if quiet else shutil.rmtree)", id="an if-expression"),
    pytest.param("(remove := shutil.rmtree)", id="an assignment expression"),
    pytest.param("(remove := (other := shutil.rmtree))", id="a nested assignment expression"),
    pytest.param("[shutil.rmtree][0]", id="a subscripted literal"),
]


@pytest.mark.parametrize("callee", CHOSEN_CALLEE_FORMS)
def test_a_write_each_callee_form_chooses_is_refused_at_the_source_in_the_deployer(tmp_path: Path, callee: str) -> None:
    write_fixture_tree(
        tmp_path, {"deployer/chosen.py": f"import shutil\n\n\ndef go(path, quiet):\n    {callee}(path)\n"}
    )
    found = indirection_problems(tmp_path, sorted(tmp_path.rglob("*.py")))
    assert [problem.split(" ", 1)[0] for problem in found] == ["deployer/chosen.py:5"]


SCRIPTS = TREE_READ_SKILLS[0]
TREE_READ_ADVICE = "read it through ejryan89-skill-core's tree_reader, or state why in TREE_READ_ALLOWED"


def tree_read_findings(files: dict[str, str], *, filled: bool = True) -> list[str]:
    """The tree read policy's problems for a fixture tree of `files`; `filled` gives every other folder
    TREE_READ_SKILLS names a module that reads nothing, so a fixture speaks only of the folder it writes."""
    placeholders = {f"{folder}/placeholder.py": "VALUE = 1\n" for folder in TREE_READ_SKILLS[1:]} if filled else {}
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {**placeholders, **files})
        return tree_read_problems(root)


def test_tree_read_policy_refuses_each_direct_read_and_each_helper_the_reader_stands_in_for() -> None:
    source = (
        "import filecmp\n"
        "import glob\n"
        "import gzip\n"
        "import io\n"
        "import linecache\n"
        "import os\n"
        "import shutil\n"
        "import zipfile\n"
        "import os.path as osp\n"
        "from pathlib import Path\n"
        "import file_presence\n"
        "from dotnet_solution import same_path as key\n"
        "from folder_walk import walk_files\n"
        "def read(path, folder):\n"
        "    os.stat(path)\n"
        "    os.scandir(folder)\n"
        "    os.walk(folder)\n"
        "    osp.isfile(path)\n"
        "    glob.glob('*.cs')\n"
        "    open(path)\n"
        "    path.read_text(encoding='utf-8')\n"
        "    path.read_bytes()\n"
        "    path.stat()\n"
        "    path.exists()\n"
        "    path.is_file()\n"
        "    Path(folder).iterdir()\n"
        "    folder.rglob('*.cs')\n"
        "    file_presence.is_present(path)\n"
        "    walk_files(folder, bool)\n"
        "    shutil.copyfile(path, folder)\n"
        "    filecmp.cmp(path, folder)\n"
        "    linecache.getline(path, 1)\n"
        "    zipfile.ZipFile(path)\n"
        "    gzip.open(path)\n"
        "    io.FileIO(path)\n"
        "    os.statvfs(folder)\n"
        "    return sorted([path], key=key)\n"
    )
    found = tree_read_findings({f"{SCRIPTS}/reads.py": source})
    reads = [
        (15, "os.stat"),
        (16, "os.scandir"),
        (17, "os.walk"),
        (18, "os.path.isfile"),
        (19, "glob.glob"),
        (20, "open"),
        (21, "Path.read_text"),
        (22, "Path.read_bytes"),
        (23, "Path.stat"),
        (24, "Path.exists"),
        (25, "Path.is_file"),
        (26, "Path.iterdir"),
        (27, "Path.rglob"),
        (28, "file_presence.is_present"),
        (29, "folder_walk.walk_files"),
        (30, "shutil.copyfile"),
        (31, "filecmp.cmp"),
        (32, "linecache.getline"),
        (33, "zipfile.ZipFile"),
        (34, "gzip.open"),
        (35, "io.FileIO"),
        (36, "os.statvfs"),
        (37, "dotnet_solution.same_path"),
    ]
    assert found == [f"{SCRIPTS}/reads.py:{line} reads a path with {read}; {TREE_READ_ADVICE}" for line, read in reads]


def test_tree_read_policy_passes_the_reader_another_objects_method_a_module_function_and_the_suites() -> None:
    # The reader's own calls, an evaluation's exists(text), which takes an argument no path's exists takes, ast.walk,
    # the script's own Path(__file__), and a suite under the scripts, which is not read.
    source = (
        "import ast\n"
        "import sys\n"
        "from pathlib import Path\n"
        "sys.path.insert(0, str(Path(__file__).resolve().parent))\n"
        "from tree_reader import TreeReader\n"
        "def read(root, files, tree):\n"
        "    reader = TreeReader(root)\n"
        "    reader.present(root / 'a.cs')\n"
        "    reader.contents(root / 'a.cs')\n"
        "    reader.search(root, bool)\n"
        "    files.exists('$(Path)')\n"
        "    return list(ast.walk(tree))\n"
    )
    suite = "from pathlib import Path\ndef test_read(tmp_path):\n    assert not (tmp_path / 'x').exists()\n"
    # A class's own method named as a path's, called on self, is the class's: an evaluation's walk of its elements.
    own = (
        "class Evaluation:\n"
        "    def walk(self, element):\n"
        "        return element\n"
        "    def run(self, root):\n"
        "        return self.walk(root)\n"
    )
    files = {f"{SCRIPTS}/conforming.py": source, f"{SCRIPTS}/test_conforming.py": suite, f"{SCRIPTS}/own.py": own}
    assert tree_read_findings(files) == []


def test_tree_read_policy_takes_a_scoped_allowance_and_refuses_a_stale_or_malformed_one() -> None:
    allowed = (
        "TREE_READ_ALLOWED = {'own_file': 'the skill wrote it under the temporary directory', 'gone': 'stale'}\n"
        "def own_file(path):\n"
        "    return path.read_bytes()\n"
        "def other(path):\n"
        "    return path.read_bytes()\n"
    )
    malformed = "TREE_READ_ALLOWED = {'own_file': ''}\ndef own_file(path):\n    return path.read_bytes()\n"
    found = tree_read_findings({f"{SCRIPTS}/allowed.py": allowed, f"{SCRIPTS}/malformed.py": malformed})
    assert found == [
        f"{SCRIPTS}/allowed.py:5 reads a path with Path.read_bytes; {TREE_READ_ADVICE}",
        f"{SCRIPTS}/allowed.py: TREE_READ_ALLOWED allows gone, which holds nothing it sanctions; remove the entry",
        f"{SCRIPTS}/malformed.py: {TREE_READ_MALFORMED}",
        f"{SCRIPTS}/malformed.py:3 reads a path with Path.read_bytes; {TREE_READ_ADVICE}",
    ]


TREE_READ_MALFORMED = (
    "TREE_READ_ALLOWED must map each function, class, or assignment to its reason, or to its reason and a tuple of the "
    "scopes that call it"
)


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("('a path the user names',)", id="a reason alone in a tuple"),
        pytest.param("('a path the user names', ())", id="no callers"),
        pytest.param("('a path the user names', 'main')", id="callers that are no tuple"),
        pytest.param("('a path the user names', ('main', ''))", id="an empty caller"),
        pytest.param("('', ('main',))", id="an empty reason"),
        pytest.param("('a path the user names', ('main',), 'more')", id="a third member"),
    ],
)
def test_tree_read_policy_refuses_an_entry_of_another_shape(value: str) -> None:
    # An entry is its reason, or its reason and a non-empty tuple of the scopes that call it, nothing else.
    source = f"TREE_READ_ALLOWED = {{'given': {value}}}\ndef given(path):\n    return path.resolve()\n"
    assert tree_read_findings({f"{SCRIPTS}/shaped.py": source}) == [
        f"{SCRIPTS}/shaped.py: {TREE_READ_MALFORMED}",
        f"{SCRIPTS}/shaped.py:3 reads a path with Path.resolve; {TREE_READ_ADVICE}",
    ]


def called_from(scope: str, holder: str = "this module's", name: str = "") -> str:
    """The refusal of a call of the sanctioned `given` from a scope its entry does not name."""
    return (
        f"calls given, which {holder} TREE_READ_ALLOWED sanctions, from {scope}, which its entry does not name among "
        f"the callers; name {name or scope} among them, or read through ejryan89-skill-core's tree_reader"
    )


def test_tree_read_policy_refuses_a_call_of_a_sanctioned_scope_from_a_caller_its_entry_does_not_name() -> None:
    # A sanctioned reader that takes its path from its caller is no general escape: each scope that calls it, or
    # passes it as a value, is named in its entry, and a call from any other fails.
    reader = "def given(path):\n    return path.resolve()\n"
    unnamed = (
        "TREE_READ_ALLOWED = {'given': 'a path the user names'}\n"
        f"{reader}"
        "def main(path):\n    return given(path)\n"
        "def each(paths):\n    return list(map(given, paths))\n"
    )
    named = (
        "TREE_READ_ALLOWED = {'given': ('a path the user names', ('main',))}\n"
        f"{reader}"
        "def main(path):\n    return given(path)\n"
        "def stray(path):\n    return given(path)\n"
    )
    found = tree_read_findings({f"{SCRIPTS}/named.py": named, f"{SCRIPTS}/unnamed.py": unnamed})
    assert found == [
        f"{SCRIPTS}/named.py:7 {called_from('stray')}",
        f"{SCRIPTS}/unnamed.py:5 {called_from('main')}",
        f"{SCRIPTS}/unnamed.py:7 {called_from('each')}",
    ]


def test_tree_read_policy_passes_each_caller_its_entry_names_and_the_scope_itself() -> None:
    # A named caller in the module, one in another module of the scripts folder named by its module and scope, a
    # method called on self within its class, and a scope nested in the sanctioned one, which is part of it.
    sanctioned = (
        "TREE_READ_ALLOWED = {\n"
        "    'given': ('a path the user names', ('main', 'Walker.run', 'caller:other')),\n"
        "    'Walker.peek': ('a path the user names', ('Walker.run',)),\n"
        "}\n"
        "def given(path):\n"
        "    def again(inner):\n"
        "        return given(inner)\n"
        "    return path.resolve()\n"
        "def main(path):\n    return given(path)\n"
        "class Walker:\n"
        "    def peek(self, path):\n        return path.exists()\n"
        "    def run(self, path):\n        return self.peek(given(path))\n"
    )
    caller = "import sanctioned\ndef other(path):\n    return sanctioned.given(path)\n"
    files = {f"{SCRIPTS}/sanctioned.py": sanctioned, f"{SCRIPTS}/caller.py": caller}
    assert tree_read_findings(files) == []


def test_tree_read_policy_refuses_a_call_from_another_module_and_a_method_called_on_self_unnamed() -> None:
    sanctioned = (
        "TREE_READ_ALLOWED = {'given': 'a path the user names', 'Walker.peek': 'a path the user names'}\n"
        "def given(path):\n    return path.resolve()\n"
        "class Walker:\n"
        "    def peek(self, path):\n        return path.exists()\n"
        "    def run(self, path):\n        return self.peek(path)\n"
    )
    caller = "from sanctioned import given\ndef other(path):\n    return given(path)\n"
    found = tree_read_findings({f"{SCRIPTS}/sanctioned.py": sanctioned, f"{SCRIPTS}/caller.py": caller})
    assert found == [
        f"{SCRIPTS}/caller.py:3 {called_from('other', f'{SCRIPTS}/sanctioned.py' + chr(39) + 's', 'caller:other')}",
        f"{SCRIPTS}/sanctioned.py:8 calls Walker.peek, which this module's TREE_READ_ALLOWED sanctions, from "
        "Walker.run, which its entry does not name among the callers; name Walker.run among them, or read through "
        "ejryan89-skill-core's tree_reader",
    ]


def test_tree_read_policy_refuses_a_named_caller_that_no_longer_calls_and_a_module_level_entry_or_call() -> None:
    # A caller named but gone is stale; <module> names no one statement, as an entry or as the scope of a call, so
    # the read or the call moves into a function or a named assignment.
    stale = (
        "TREE_READ_ALLOWED = {'given': ('a path the user names', ('main', 'gone'))}\n"
        "def given(path):\n    return path.resolve()\n"
        "def main(path):\n    return given(path)\n"
    )
    module_level = (
        "import sys\n"
        "from pathlib import Path\n"
        "TREE_READ_ALLOWED = {'<module>': 'the module setup', 'given': ('a path the user names', ('<module>',))}\n"
        "Path('x').resolve()\n"
        "def given(path):\n    return path.resolve()\n"
        "sys.path.insert(0, str(given(Path('y'))))\n"
    )
    found = tree_read_findings({f"{SCRIPTS}/module_level.py": module_level, f"{SCRIPTS}/stale.py": stale})
    assert found == [
        f"{SCRIPTS}/module_level.py: TREE_READ_ALLOWED allows <module>, which names no one statement; move the read "
        "into a function or a named assignment and allow that",
        f"{SCRIPTS}/module_level.py:4 reads a path with Path.resolve; {TREE_READ_ADVICE}",
        f"{SCRIPTS}/module_level.py:7 calls given, which this module's TREE_READ_ALLOWED sanctions, from <module>, "
        "which its entry does not name among the callers; move the call into a function or a named assignment, or "
        "read through ejryan89-skill-core's tree_reader",
        f"{SCRIPTS}/stale.py: TREE_READ_ALLOWED names gone among the callers of given, but it does not call it; remove "
        "it from the entry",
    ]


def test_tree_read_policy_reports_no_named_caller_in_a_module_it_cannot_read_as_stale() -> None:
    # The callers of a module that is read, the entry's own among them, are still held to their calls.
    sanctioned = (
        "TREE_READ_ALLOWED = {'given': ('a path the user names', ('caller:other', 'gone', 'read:gone'))}\n"
        "def given(path):\n    return path.resolve()\n"
    )
    caller = "import sanctioned\ndef other(path):\n    return sanctioned.given(path)\n"
    files = {
        f"{SCRIPTS}/caller.py": f"{caller}def broken(:\n",
        f"{SCRIPTS}/read.py": "VALUE = 1\n",
        f"{SCRIPTS}/sanctioned.py": sanctioned,
    }
    found = tree_read_findings(files)
    assert len(found) == 3, found
    assert found[0].startswith(f"{SCRIPTS}/caller.py does not parse: ")
    assert found[1:] == [
        f"{SCRIPTS}/sanctioned.py: TREE_READ_ALLOWED names {named} among the callers of given, but it does not call "
        "it; remove it from the entry"
        for named in ("gone", "read:gone")
    ]


def test_core_table_problems_names_an_unread_module_and_none_of_its_entries() -> None:
    judge = sorted(TREE_JUDGES)[0].split(".")[0]
    with tempfile.TemporaryDirectory() as temporary:
        core = Path(temporary) / "core" / "scripts"
        write_fixture_tree(core, {f"{judge}.py": "def broken(:\n"})
        problems = core_table_problems(core)
    assert problems[0].startswith(f"core/scripts/{judge}.py does not parse: ")
    named = [problem.split(" names ")[1].split(",")[0] for problem in problems[1:]]
    assert named == [
        name for table in (TREE_JUDGES, OTHER_PLACE_READS) for name in sorted(table) if name.split(".")[0] != judge
    ]


def test_tree_read_policy_states_what_it_does_not_read() -> None:
    # Stated limits, each passing: a path method called unbound on its class, a module importing both os and os.path,
    # which the shared resolver leaves unnamed, a read in a skill-core class's method reached through an instance, and
    # a module read the policy does not list.
    unbound = "from pathlib import Path\ndef read(path):\n    return Path.exists(path)\n"
    both = "import os\nimport os.path\ndef read(path):\n    return os.stat(path)\n"
    helper = (
        "from git_client import GitClient\ndef read(root):\n    return GitClient().run(['status'], directory=root)\n"
    )
    unlisted = "import zipfile\ndef read(path):\n    return zipfile.is_zipfile(path)\n"
    # Path.group shares its name with a regular expression match's group(), which no reader can tell apart.
    group = "def read(path):\n    return path.group()\n"
    # A core reader reached through another core module that imports it, and a judge given another tree.
    through = (
        "import dotnet_solution\nimport tree_reader\nfrom tree_reader import read_bounded\n"
        "def read(path):\n"
        "    read_bounded(path)\n"
        "    dotnet_solution.path_key(path)\n"
        "    return tree_reader.file_presence.is_present(path)\n"
    )
    judge = "from folder_walk import followed_inside\ndef read(path, other):\n    return followed_inside(path, other)\n"
    # A sanctioned method called through an instance, which names no class, and a named caller handing on a path its
    # own caller gave it, since only the direct caller is named.
    instance = (
        "TREE_READ_ALLOWED = {'Walker.peek': 'a path the user names', 'main': ('a path the user names', ('use',))}\n"
        "class Walker:\n    def peek(self, path):\n        return path.exists()\n"
        "def use(path):\n    return Walker().peek(main(path))\n"
        "def main(path):\n    return path.resolve()\n"
        "def further(path):\n    return use(path)\n"
    )
    files = {
        f"{SCRIPTS}/unbound.py": unbound,
        f"{SCRIPTS}/both.py": both,
        f"{SCRIPTS}/helper.py": helper,
        f"{SCRIPTS}/unlisted.py": unlisted,
        f"{SCRIPTS}/group.py": group,
        f"{SCRIPTS}/through.py": through,
        f"{SCRIPTS}/judge.py": judge,
        f"{SCRIPTS}/instance.py": instance,
    }
    assert tree_read_findings(files) == []


def test_tree_read_policy_refuses_a_named_skill_folder_that_holds_no_script() -> None:
    # A renamed, emptied, or missing scripts folder is a problem, never read as one that reads nothing outside the
    # reader; a folder holding only its suites is one too.
    expected = [f"{folder}: {TREE_READ_SKILLS_PROBLEM}" for folder in TREE_READ_SKILLS]
    assert tree_read_findings({"README.md": "no scripts\n"}, filled=False) == expected
    assert tree_read_findings({f"{SCRIPTS}/test_only.py": "def test_x():\n    pass\n"}, filled=False) == expected


@pytest.mark.parametrize(
    ("folder", "module"),
    [
        pytest.param("skills/audit-skill/scripts", "skill_inventory.py", id="audit-skill"),
        pytest.param("skills/review-document/scripts", "review_document.py", id="review-document"),
        pytest.param("skills/audit-ai-config/scripts", "audit_ai_config.py", id="audit-ai-config"),
        pytest.param("skills/curate-agent-memory/scripts", "memory_audit.py", id="curate-agent-memory"),
        pytest.param("skills/review-insights/scripts", "review_guidance.py", id="review-insights"),
    ],
)
def test_tree_read_policy_reads_audit_skills_and_review_documents_scripts(folder: str, module: str) -> None:
    # audit-skill's inventory reads the skill folder it examines through the reader, review-document the document,
    # the checkout around it, and the working directory resolve searches, audit-ai-config the repository,
    # curate-agent-memory the memory store and the repository, and review-insights a guidance file's working-tree copy,
    # so a direct read in any one's scripts fails, and one stated in TREE_READ_ALLOWED passes; a suite is not read.
    direct = "def size(path):\n    return path.read_bytes()\n"
    allowed = f"TREE_READ_ALLOWED = {{'size': 'a place outside the examined folder'}}\n{direct}"
    placeholder = {f"{SCRIPTS}/placeholder.py": "VALUE = 1\n"}
    assert tree_read_findings({**placeholder, f"{folder}/{module}": direct}) == [
        f"{folder}/{module}:2 reads a path with Path.read_bytes; {TREE_READ_ADVICE}"
    ]
    files = {**placeholder, f"{folder}/{module}": allowed, f"{folder}/test_x.py": direct}
    assert tree_read_findings(files) == []


# Every path method that reads, named as literals rather than taken from the policy's tables, so a change to those
# tables or to call_tables' TEXT_METHODS that drops one fails here. Those taking an argument are called with one.
READING_PATH_METHODS_WITH_ARGUMENT = ("read_text", "open", "glob", "rglob", "walk", "samefile")
READING_PATH_METHODS_BARE = (
    "open",
    "read_text",
    "read_bytes",
    "stat",
    "lstat",
    "exists",
    "is_file",
    "is_dir",
    "is_mount",
    "is_symlink",
    "is_junction",
    "is_socket",
    "is_fifo",
    "is_block_device",
    "is_char_device",
    "iterdir",
    "readlink",
    "owner",
    "resolve",
)


def test_tree_read_policy_refuses_each_path_method_that_reads_on_any_receiver() -> None:
    calls = [f"    path.{method}('x')\n" for method in READING_PATH_METHODS_WITH_ARGUMENT]
    calls += [f"    path.{method}()\n" for method in READING_PATH_METHODS_BARE]
    # A path built from anything but __file__ is no exemption, so its resolve() is a read.
    calls.append("    Path(folder).resolve()\n")
    source = "from pathlib import Path\ndef read(path, folder):\n" + "".join(calls)
    found = tree_read_findings({f"{SCRIPTS}/methods.py": source})
    methods = [*READING_PATH_METHODS_WITH_ARGUMENT, *READING_PATH_METHODS_BARE, "resolve"]
    assert found == [
        f"{SCRIPTS}/methods.py:{line} reads a path with Path.{method}; {TREE_READ_ADVICE}"
        for line, method in enumerate(methods, start=3)
    ]


def test_tree_read_policy_refuses_a_read_passed_as_a_value_and_passes_another_callable() -> None:
    # A read handed to another call reads each path it is given: a module function, one imported by name, and a path
    # method named unbound on its class. A callable that reads no path, passed the same way, passes.
    source = (
        "import os\n"
        "from os import stat\n"
        "from pathlib import Path\n"
        "def read(paths):\n"
        "    list(map(os.stat, paths))\n"
        "    sorted(paths, key=stat)\n"
        "    list(map(Path.exists, paths))\n"
        "    return sorted(map(str, paths), key=len)\n"
    )
    found = tree_read_findings({f"{SCRIPTS}/values.py": source})
    assert found == [
        f"{SCRIPTS}/values.py:{line} reads a path with {read}; {TREE_READ_ADVICE}"
        for line, read in ((5, "os.stat"), (6, "os.stat"), (7, "Path.exists"))
    ]


def test_core_reads_derives_each_reading_function_transitively_but_judges_other_places_and_methods() -> None:
    # paths.read reads directly; wrap.carry reads through it, by call and by value; a judge and another-place read,
    # named by the policy's own tables, neither count nor carry; a class's method is not followed; and the tree
    # reader's module is the route, never derived.
    judge = next(iter(TREE_JUDGES))
    other = next(iter(OTHER_PLACE_READS))
    judge_module, judge_name = judge.split(".")
    other_module, other_name = other.split(".")
    files = {
        "paths.py": "def read(path):\n    return path.read_bytes()\n",
        "wrap.py": "from paths import read\ndef carry(path):\n    return read(path)\n"
        "def hand(paths):\n    return list(map(read, paths))\n",
        f"{judge_module}.py": f"def {judge_name}(path):\n    return path.stat()\n",
        f"{other_module}.py": f"def {other_name}(path):\n    return path.stat()\n",
        "users.py": f"from {judge_module} import {judge_name}\nfrom {other_module} import {other_name}\n"
        f"def judged(path):\n    return {judge_name}(path)\ndef elsewhere(path):\n    return {other_name}(path)\n",
        "holder.py": "class Holder:\n    def read(self, path):\n        return path.read_bytes()\n",
        # A function defined inside a module-level try, which the derivation never reads: a stated limit.
        "guarded.py": "try:\n    def hidden(path):\n        return path.read_bytes()\nexcept ImportError:\n    pass\n",
        "tree_reader.py": "def present(path):\n    return path.exists()\n",
        "test_paths.py": "def test_read(tmp_path):\n    assert not (tmp_path / 'x').exists()\n",
    }
    with tempfile.TemporaryDirectory() as temporary:
        core = Path(temporary)
        write_fixture_tree(core, files)
        assert core_reads(core) == frozenset({"paths.read", "wrap.carry", "wrap.hand"})
        assert core_table_problems(core) == [
            f"tests/validation/fsops_platform.py: {table} names {name}, which neither ejryan89-skill-core nor a "
            "sibling skill's scripts a policed module loads define; rename or remove the entry"
            for table, entries in (("TREE_JUDGES", TREE_JUDGES), ("OTHER_PLACE_READS", OTHER_PLACE_READS))
            for name in sorted(entries.keys() - {judge, other})
        ]


def test_core_reads_marks_the_helpers_the_reader_stands_in_for_in_the_real_core() -> None:
    # The derivation over the repository's own ejryan89-skill-core finds the readers the skills used before the tree
    # reader, named here as literals, and none of the tables' judges or other-place reads.
    found = core_reads(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts")
    expected = {
        "file_presence.is_present",
        "file_presence.is_directory",
        "file_presence.is_occupied",
        "file_presence.matching",
        "dotnet_solution.read_text",
        "dotnet_solution.same_path",
        "link_probe.is_link_or_junction",
        "folder_walk.walk_files",
        "folders_up.folders_up",
        "path_containment.resolved_path",
        "path_containment.refusal",
        "json_reader.read_file",
        "atomic_file.is_read_only",
    }
    assert expected <= found
    assert not (TREE_JUDGES.keys() | OTHER_PLACE_READS.keys()) & found


def test_core_reads_leaves_out_the_untracked_sidecar_judge_and_the_git_listings_built_on_it() -> None:
    # Named as literals: file_presence.untracked_sidecars opens only a regular file's header, by its own metadata,
    # among the names git lists as untracked, so it judges those names and reads no tree; git_worktrees' listings,
    # which audit-skill and the .NET skills read a checkout's changes through, read nothing by calling it.
    found = core_reads(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts")
    assert "file_presence.untracked_sidecars" in TREE_JUDGES
    assert (
        not {
            "file_presence.untracked_sidecars",
            "git_worktrees.changed_paths",
            "git_worktrees.changes",
            "git_worktrees.untracked_files",
            "git_worktrees._sidecars",
        }
        & found
    )


def test_core_reads_derives_a_sibling_skills_readers_through_the_core_and_its_own_modules() -> None:
    # A sibling's function reads through a core reader it imports and through another of its own modules, and one
    # calling neither reads nothing; the derivation runs across both folders.
    with tempfile.TemporaryDirectory() as temporary:
        core, sibling = Path(temporary) / "core", Path(temporary) / "sibling"
        write_fixture_tree(core, {"paths.py": "def read(path):\n    return path.read_bytes()\n"})
        write_fixture_tree(
            sibling,
            {
                "sib_io.py": "from paths import read\ndef load(path):\n    return read(path)\n",
                "sib_batch.py": "from sib_io import load\ndef run_list(path):\n    return load(path)\n"
                "def count(items):\n    return len(items)\n",
            },
        )
        assert core_reads(core) == frozenset({"paths.read"})
        assert core_reads(core, (sibling,)) == frozenset({"paths.read", "sib_io.load", "sib_batch.run_list"})


def test_core_table_problems_accepts_a_sibling_defined_entry_and_reports_it_once_the_sibling_drops_it() -> None:
    # review_documents.extract, an OTHER_PLACE_READS entry ejryan89-code-review-core defines, is accepted when a
    # sibling folder defines it, and reported as stale when no folder read does.
    entry = "review_documents.extract"
    assert entry in OTHER_PLACE_READS
    stale = (
        f"tests/validation/fsops_platform.py: OTHER_PLACE_READS names {entry}, which neither ejryan89-skill-core nor "
        "a sibling skill's scripts a policed module loads define; rename or remove the entry"
    )
    with tempfile.TemporaryDirectory() as temporary:
        core, sibling, dropped = (Path(temporary) / name for name in ("core", "sibling", "dropped"))
        write_fixture_tree(core, {"paths.py": "def read(path):\n    return path.read_bytes()\n"})
        write_fixture_tree(sibling, {"review_documents.py": "def extract(form, content):\n    return content\n"})
        write_fixture_tree(dropped, {"review_documents.py": "def extracted(form, content):\n    return content\n"})
        assert stale not in core_table_problems(core, (sibling,))
        assert stale in core_table_problems(core, (dropped,))
        assert stale in core_table_problems(core)


def test_core_reads_marks_the_code_review_cores_run_list_and_json_readers_in_the_real_repository() -> None:
    # Named as literals: review-document's report_runs reads the run list through these, which the policy now sees.
    repository = Path(__file__).resolve().parents[2]
    found = core_reads(
        repository / "skills" / "ejryan89-skill-core" / "scripts",
        (repository / "skills" / "ejryan89-code-review-core" / "scripts",),
    )
    assert {"review_io.read_json", "review_batches.load_run_list", "review_config.load_config"} <= found
    assert not (TREE_JUDGES.keys() | OTHER_PLACE_READS.keys()) & found


SIBLING_HEADER = (
    "import sys\nfrom skill_roots import sibling_scripts\nsys.path.insert(0, str(sibling_scripts('fixture-sibling')))\n"
)
SIBLING_FILES = {
    "skills/fixture-sibling/scripts/sib_io.py": "def load(path):\n    return path.read_bytes()\n",
    "skills/fixture-sibling/scripts/sib_batch.py": "import sys\n"
    "from skill_roots import sibling_scripts\n"
    "sys.path.insert(0, str(sibling_scripts('fixture-farther')))\n"
    "from sib_io import load\n"
    "def run_list(path):\n    return load(path)\n",
    "skills/fixture-farther/scripts/far_io.py": "def scan(path):\n    return list(path.iterdir())\n",
}


def test_tree_read_policy_refuses_a_call_into_a_reader_of_a_sibling_skills_scripts_it_loads() -> None:
    # The policed module loads fixture-sibling through sibling_scripts, and fixture-sibling loads fixture-farther, so
    # a call into either sibling's reader, directly or through the sibling's own module, is a read; one sanctioned in
    # TREE_READ_ALLOWED passes.
    source = (
        f"{SIBLING_HEADER}"
        "import sib_batch\n"
        "from far_io import scan\n"
        "def report(path):\n    return sib_batch.run_list(path)\n"
        "def listing(path):\n    return scan(path)\n"
    )
    sanctioned = (
        f"TREE_READ_ALLOWED = {{'report': 'the pipeline run list', 'listing': 'the skill own folder'}}\n{source}"
    )
    found = tree_read_findings({**SIBLING_FILES, f"{SCRIPTS}/loads.py": source})
    assert found == [
        f"{SCRIPTS}/loads.py:7 reads a path with sib_batch.run_list; {TREE_READ_ADVICE}",
        f"{SCRIPTS}/loads.py:9 reads a path with far_io.scan; {TREE_READ_ADVICE}",
    ]
    assert tree_read_findings({**SIBLING_FILES, f"{SCRIPTS}/loads.py": sanctioned}) == []


SIBLING_PROBLEM = (
    "a policed module loads it through sibling_scripts, but it holds no script to read, so no reader of it is "
    "derived; name a sibling skill whose scripts are there"
)


def loader(*names: str) -> str:
    """A policed module that puts each named sibling's scripts on sys.path and calls into fixture-sibling's reader."""
    lines = "".join(f"sys.path.insert(0, str(sibling_scripts('{name}')))\n" for name in names)
    return (
        f"import sys\nfrom skill_roots import sibling_scripts\n{lines}"
        "import sib_batch\ndef report(path):\n    return sib_batch.run_list(path)\n"
    )


def test_tree_read_policy_refuses_a_loaded_sibling_whose_scripts_folder_holds_no_script() -> None:
    # A sibling whose scripts folder is missing, or holds only its suites, gives no reader to derive, so a call into it
    # would pass unread: the folder is a problem, as a policed skill's own empty folder is.
    files = {
        f"{SCRIPTS}/loads.py": loader("fixture-missing", "fixture-suites"),
        "skills/fixture-suites/scripts/test_only.py": "def test_x():\n    pass\n",
    }
    assert tree_read_findings(files) == [
        f"skills/fixture-missing/scripts: {SIBLING_PROBLEM}",
        f"skills/fixture-suites/scripts: {SIBLING_PROBLEM}",
    ]
    present = {**SIBLING_FILES, f"{SCRIPTS}/loads.py": loader("fixture-sibling")}
    assert tree_read_findings(present) == [
        f"{SCRIPTS}/loads.py:6 reads a path with sib_batch.run_list; {TREE_READ_ADVICE}"
    ]


def test_tree_read_policy_derives_siblings_that_load_each_other_and_leaves_the_core_to_itself() -> None:
    # Two siblings that put each other on sys.path end the derivation with each read once, and a module naming
    # ejryan89-skill-core through sibling_scripts adds no sibling folder: the findings are the plain load's.
    looped = {
        **SIBLING_FILES,
        "skills/fixture-farther/scripts/far_back.py": "import sys\n"
        "from skill_roots import sibling_scripts\n"
        "sys.path.insert(0, str(sibling_scripts('fixture-sibling')))\n"
        "VALUE = 1\n",
    }
    expected = [f"{SCRIPTS}/loads.py:7 reads a path with sib_batch.run_list; {TREE_READ_ADVICE}"]
    files = {**looped, f"{SCRIPTS}/loads.py": loader("fixture-sibling", "ejryan89-skill-core")}
    assert tree_read_findings(files) == expected
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, files)
        trees = [ast.parse((root / f"{SCRIPTS}/loads.py").read_text(encoding="utf-8"))]
        assert sibling_folders(root, trees) == (
            root / "skills" / "fixture-farther" / "scripts",
            root / "skills" / "fixture-sibling" / "scripts",
        )


def test_tree_read_policy_reads_no_sibling_a_module_does_not_load() -> None:
    # The same calls in a module whose scripts folder loads no sibling name no reader the policy derived, so they pass.
    source = "import sib_batch\ndef report(path):\n    return sib_batch.run_list(path)\n"
    assert tree_read_findings({**SIBLING_FILES, f"{SCRIPTS}/plain.py": source}) == []


def test_tree_read_policy_counts_a_path_method_on_self_its_class_does_not_define() -> None:
    # Only a method the enclosing class defines, called on self or cls, is the class's own: one it does not define, a
    # call on another receiver, and a method another class defines are each read as a path's.
    source = (
        "class Evaluation:\n"
        "    def walk(self, element):\n"
        "        return element\n"
        "    def check(self, other):\n"
        "        self.exists()\n"
        "        other.walk(1)\n"
        "        return None\n"
        "class Other:\n"
        "    def stat(self):\n"
        "        return 1\n"
        "    def run(self):\n"
        "        return self.walk(1)\n"
    )
    found = tree_read_findings({f"{SCRIPTS}/own.py": source})
    assert found == [
        f"{SCRIPTS}/own.py:{line} reads a path with {read}; {TREE_READ_ADVICE}"
        for line, read in ((5, "Path.exists"), (6, "Path.walk"), (12, "Path.walk"))
    ]


def test_core_reads_and_the_sibling_check_leave_out_every_suite_suite_names_names() -> None:
    # A suite is told from a module by suite_names' rule, in every form it allows and any case, not by a test_ prefix:
    # a reader in a suite derives nothing, and a sibling holding only suites holds no script.
    suite = "def load(path):\n    return path.read_bytes()\n"
    with tempfile.TemporaryDirectory() as temporary:
        core, sibling = Path(temporary) / "core", Path(temporary) / "sibling"
        write_fixture_tree(
            core, {"paths.py": "def read(path):\n    return path.read_bytes()\n", "Test_paths.py": suite}
        )
        write_fixture_tree(sibling, {"sib_test.py": suite, "sib-test.py": suite, "sib.test.py": suite})
        assert core_reads(core, (sibling,)) == frozenset({"paths.read"})
    files = {
        f"{SCRIPTS}/loads.py": loader("fixture-suites"),
        "skills/fixture-suites/scripts/only_test.py": "def test_x():\n    pass\n",
    }
    assert tree_read_findings(files) == [f"skills/fixture-suites/scripts: {SIBLING_PROBLEM}"]


SUITE_NAMES = ("Test_x.py", "x_test.py", "x-test.py", "x.test.py")


def test_core_table_problems_counts_no_function_a_suite_defines() -> None:
    # A table entry named after a suite's function is still stale: what a suite defines, in any form suite_names
    # allows, never stands in for a module the entry names.
    entries = {f"{name.removesuffix('.py')}.read": "a judge only a suite defines" for name in SUITE_NAMES}
    with tempfile.TemporaryDirectory() as temporary, mock.patch.dict(TREE_JUDGES, entries):
        core = Path(temporary) / "core"
        write_fixture_tree(core, dict.fromkeys(SUITE_NAMES, "def read(path):\n    return path.read_bytes()\n"))
        problems = core_table_problems(core)
    assert [problem for problem in problems if any(entry in problem for entry in entries)] == [
        f"tests/validation/fsops_platform.py: TREE_JUDGES names {entry}, which neither ejryan89-skill-core nor a "
        "sibling skill's scripts a policed module loads define; rename or remove the entry"
        for entry in sorted(entries)
    ]


def test_sibling_folders_follows_no_sibling_a_suite_puts_on_the_path() -> None:
    # A sibling's suite, in any form suite_names allows, that puts another skill's scripts on sys.path adds no folder:
    # only the sibling's modules are followed.
    loads_farther = (
        "import sys\nfrom skill_roots import sibling_scripts\nsys.path.insert(0, str(sibling_scripts('farther')))\n"
    )
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(
            root,
            {
                "skills/sibling/scripts/sib_io.py": "VALUE = 1\n",
                **{f"skills/sibling/scripts/{name}": loads_farther for name in SUITE_NAMES},
                "skills/farther/scripts/far_io.py": "VALUE = 1\n",
            },
        )
        loader = ast.parse(
            "import sys\nfrom skill_roots import sibling_scripts\nsys.path.insert(0, str(sibling_scripts('sibling')))\n"
        )
        assert sibling_folders(root, [loader]) == (root / "skills" / "sibling" / "scripts",)


def test_tree_read_policy_reads_no_suite_in_a_policed_folder() -> None:
    # A tree read in a suite of a folder TREE_READ_SKILLS names, in any form suite_names allows, is the suite's own
    # business, not a script's read.
    reads = "def listing(path):\n    return list(path.iterdir())\n"
    files = {f"{SCRIPTS}/placeholder.py": "VALUE = 1\n", **{f"{SCRIPTS}/{name}": reads for name in SUITE_NAMES}}
    assert tree_read_findings(files) == []


# Each file a row writes is one its policy's own filter leaves out.
@pytest.mark.parametrize(
    ("policy", "left_out", "line"),
    [
        pytest.param(
            platform_code_problems,
            (
                "deployer/platform_support.py",
                "skills/ejryan89-skill-core/scripts/job_tree.py",
                "tests/test_tool.py",
                "skills/alpha/scripts/test_run.py",
                "skills/alpha/run.py",
            ),
            "no module this policy reads was read, so the platform code policy could not judge anything",
            id="platform code",
        ),
        pytest.param(
            filesystem_write_problems,
            ("deployer/fsops.py", "tools/tool.py"),
            "no module this policy reads was read, so the filesystem write policy could not judge anything",
            id="filesystem write",
        ),
    ],
)
def test_a_policy_that_walks_the_repository_and_keeps_none_of_its_files_says_so(
    policy: Callable[[Path], list[str]], left_out: tuple[str, ...], line: str, tmp_path: Path
) -> None:
    write_fixture_tree(tmp_path, dict.fromkeys(left_out, "x = 1\n"))
    assert policy(tmp_path) == [line]


def _library_parameters(name: str) -> list[str]:
    """The parameters of the standard library function, class, or class's method a table names."""
    owner, _, attribute = name.rpartition(".")
    try:
        holder: object = importlib.import_module(owner or "builtins")
    except ModuleNotFoundError:
        module, _, class_name = owner.rpartition(".")
        holder = getattr(importlib.import_module(module), class_name)
    return list(inspect.signature(getattr(holder, attribute)).parameters)


@pytest.mark.parametrize(
    ("name", "position"),
    [(name, position) for name, (position, _) in NAMED_DESTINATIONS.items() if position is not None],
)
def test_each_destination_a_position_names_is_read_by_its_keyword_too(name: str, position: int) -> None:
    assert _library_parameters(name)[position] in NAMED_DESTINATIONS[name][1]
