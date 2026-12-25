from __future__ import annotations

import errno
import os
import shutil
import stat
import struct
import sys
import sysconfig
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import job_tree
import path_keys
import process_identity
import refusing_rename
from harness import REPOSITORY_ROOT, DeployerTestCase, forward, make_directory_link
from test_presence_reads import stat_failing_at

from deployer import platform_support
from deployer.errors import DeployError

if platform_support.WINDOWS:

    class FindBashTests(DeployerTestCase):
        @override
        def setUp(self) -> None:
            super().setUp()
            self.program_files = self.root / "Program Files"
            self.program_files.mkdir()
            environment = {key: value for key, value in os.environ.items() if key != "GIT_BASH"}
            environment["ProgramFiles"] = str(self.program_files)
            patcher = mock.patch.dict(os.environ, environment, clear=True)
            patcher.start()
            self.addCleanup(patcher.stop)

        def make_bash(self, git_root: Path) -> Path:
            bash = git_root / "bin" / "bash.exe"
            bash.parent.mkdir(parents=True)
            bash.write_bytes(b"")
            return bash

        def which(self, git: str | None) -> Any:
            wsl_bash = r"C:\Windows\System32\bash.exe"
            found = {"git": git, "bash": wsl_bash}
            return mock.patch.multiple(
                "deployer.platform_support",
                find_executable=mock.Mock(side_effect=found.get),
                find_program=mock.Mock(side_effect=found.get),
            )

        def test_git_bash_variable_wins(self) -> None:
            configured = self.make_bash(self.root / "Custom Git")
            self.make_bash(self.program_files / "Git")
            with mock.patch.dict(os.environ, {"GIT_BASH": str(configured)}):
                self.assertEqual(str(configured), platform_support.find_bash())

        def test_program_files_install_is_found(self) -> None:
            bash = self.make_bash(self.program_files / "Git")
            with self.which(None):
                self.assertEqual(str(bash), platform_support.find_bash())

        def test_bash_beside_the_git_on_path_is_found_for_scoop_installs(self) -> None:
            git_root = self.root / "scoop" / "apps" / "git" / "2.56.0"
            bash = self.make_bash(git_root)
            exec_path = f"{platform_support.normalize(git_root)}/mingw64/libexec/git-core\n"
            with (
                self.which(r"C:\Profiles\YourName\scoop\shims\git.exe"),
                mock.patch(
                    "deployer.platform_support.run_tool", return_value=platform_support.ToolResult(0, exec_path)
                ) as run_tool,
            ):
                found = platform_support.find_bash()
            if found is None:
                self.fail("Git Bash beside the git on PATH is found")
            self.assertEqual(bash, Path(found))
            run_tool.assert_called_once_with(
                [r"C:\Profiles\YourName\scoop\shims\git.exe", "--exec-path"], separate_errors=True
            )

        def test_other_bash_on_path_is_never_used(self) -> None:
            with self.which(None):
                self.assertIsNone(platform_support.find_bash())

        def test_git_without_bash_beside_it_is_not_enough(self) -> None:
            exec_path = f"{platform_support.normalize(self.root / 'MinGit')}/mingw64/libexec/git-core\n"
            found = platform_support.ToolResult(0, exec_path)
            with self.which("git.exe"), mock.patch("deployer.platform_support.run_tool", return_value=found):
                self.assertIsNone(platform_support.find_bash())
            # A git that cannot name its exec path is refused with its reason (BashBesideGitTests), never read as none.
            failed = platform_support.ToolResult(1, "", "fatal: refused\n")
            with (
                self.which("git.exe"),
                mock.patch("deployer.platform_support.run_tool", return_value=failed),
                self.assertRaises(DeployError),
            ):
                platform_support.find_bash()

    class FindPwshTests(DeployerTestCase):
        def test_pwsh_is_found_only_on_the_path_given(self) -> None:
            install = self.root / "PowerShell 7"
            install.mkdir()
            (install / "pwsh.exe").write_bytes(b"")
            (self.root / "powershell.exe").write_bytes(b"")
            found = platform_support.find_pwsh(str(install))
            if found is None:
                self.fail("pwsh.exe on the search path is found")
            self.assertEqual(install / "pwsh.exe", Path(found))
            # Windows PowerShell is never a stand-in, and an empty or missing PATH does not fall back to this process's.
            for search_path in (str(self.root), str(self.root / "missing"), ""):
                with self.subTest(search_path=search_path):
                    self.assertIsNone(platform_support.find_pwsh(search_path))

    class FindExecutableTests(DeployerTestCase):
        """The deployer finds a program by ejryan89-skill-core's locator, the one the skills' scripts use."""

        @override
        def setUp(self) -> None:
            super().setUp()
            (self.root / "empty path").mkdir()
            self.links = self.root / "local app data" / "Microsoft" / "WinGet" / "Links"
            self.links.mkdir(parents=True)
            patcher = mock.patch.dict(
                os.environ, {"PATH": str(self.root / "empty path"), "LOCALAPPDATA": str(self.root / "local app data")}
            )
            patcher.start()
            self.addCleanup(patcher.stop)

        def test_a_program_only_in_wingets_links_folder_is_found_there(self) -> None:
            program = self.links / "fixture-deployer-tool.exe"
            program.write_bytes(b"")
            self.assertEqual(str(program), platform_support.find_executable("fixture-deployer-tool"))
            self.assertIsNone(platform_support.find_executable("fixture-absent-tool"))

else:

    def make_program(directory: Path, name: str) -> Path:
        """An executable file named `name`, as a package manager installs a program off Windows."""
        program = directory / name
        program.parent.mkdir(parents=True, exist_ok=True)
        program.write_bytes(b"#!/bin/sh\nexit 0\n")
        program.chmod(0o755)
        return program

    class UnixProgramTests(DeployerTestCase):
        """Off Windows, Bash, PowerShell, and every other program are the ones PATH names, with no link folder."""

        @override
        def setUp(self) -> None:
            super().setUp()
            self.bin = self.root / "usr bin"
            environment = {"PATH": str(self.bin), "GIT_BASH": str(self.root / "elsewhere" / "bash")}
            patcher = mock.patch.dict(os.environ, environment)
            patcher.start()
            self.addCleanup(patcher.stop)

        def test_the_system_bash_on_path_is_found_and_git_bash_is_not_asked_for(self) -> None:
            make_program(self.root / "elsewhere", "bash")
            bash = make_program(self.bin, "bash")
            self.assertEqual(str(bash), platform_support.find_bash())

        def test_without_bash_on_path_none_is_found(self) -> None:
            make_program(self.root / "elsewhere", "bash")
            self.assertIsNone(platform_support.find_bash())

        def test_pwsh_is_found_and_windows_powershell_never_stands_in(self) -> None:
            make_program(self.bin, "powershell")
            self.assertIsNone(platform_support.find_powershell())
            pwsh = make_program(self.bin, "pwsh")
            self.assertEqual(str(pwsh), platform_support.find_powershell())
            self.assertEqual(str(pwsh), platform_support.find_pwsh(str(self.bin)))

        def test_a_program_is_found_on_path_and_nowhere_else(self) -> None:
            program = make_program(self.bin, "fixture-deployer-tool")
            self.assertEqual(str(program), platform_support.find_executable("fixture-deployer-tool"))
            self.assertIsNone(platform_support.find_executable("fixture-absent-tool"))


class WorkingDirectoryTests(DeployerTestCase):
    """A program in the working directory is never the PowerShell, the git, or the program on a given PATH the
    deployer and the validation runner look up: `shutil.which` searches the working directory first on Windows, and
    PATH does not name it."""

    PROGRAMS = ("pwsh", "powershell", "git", "mypy")

    @override
    def setUp(self) -> None:
        super().setUp()
        self.planted = self.root / "working directory"
        self.planted.mkdir()
        self.empty = self.root / "empty path"
        self.empty.mkdir()
        for name in self.PROGRAMS:
            program = self.planted / (f"{name}.exe" if platform_support.WINDOWS else name)
            program.write_bytes(b"#!/bin/sh\nexit 0\n")
            program.chmod(0o755)
        # Without the variable that stops it, Windows' own search would find the planted programs on any Python.
        stop = "NoDefaultCurrentDirectoryInExePath".casefold()
        environment = {key: value for key, value in os.environ.items() if key.casefold() != stop}
        environment.update(PATH=str(self.empty), LOCALAPPDATA=str(self.root / "local app data"))
        if platform_support.WINDOWS:
            environment["PATHEXT"] = ".EXE"
        patcher = mock.patch.dict(os.environ, environment, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.started_in = Path.cwd()
        os.chdir(self.planted)

    @override
    def tearDown(self) -> None:
        # Leave the folder before the harness removes it, which Windows refuses while it is a working directory.
        os.chdir(self.started_in)
        super().tearDown()

    def test_powershell_is_not_found_in_the_working_directory(self) -> None:
        self.assertIsNone(platform_support.find_powershell())

    def test_pwsh_and_a_program_on_a_given_path_are_not_found_in_the_working_directory(self) -> None:
        self.assertIsNone(platform_support.find_pwsh(str(self.empty)))
        self.assertIsNone(platform_support.find_on_path("mypy", str(self.empty)))
        # The control: the planted programs are found where a search path names their folder.
        found = platform_support.find_on_path("mypy", str(self.planted))
        self.assertEqual(self.planted, Path(str(found)).parent, "the same folder named by the path is searched")
        self.assertEqual(self.planted, Path(str(platform_support.find_pwsh(str(self.planted)))).parent)

    def test_the_git_whose_bash_is_asked_for_is_not_found_in_the_working_directory(self) -> None:
        with mock.patch("deployer.platform_support.run_tool") as run_tool:
            self.assertIsNone(platform_support._bash_beside_git())
        run_tool.assert_not_called()


class GitBashVariableTests(DeployerTestCase):
    """Windows' Bash lookup, run on every platform: GIT_BASH and PROGRAMFILES name a Bash only by an absolute path,
    so a Bash in the working directory is never the one that checks rendered scripts."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.planted = self.root / "working directory"
        for bash in (self.planted / "bash.exe", self.planted / "Git" / "bin" / "bash.exe"):
            bash.parent.mkdir(parents=True, exist_ok=True)
            bash.write_bytes(b"")
        self.started_in = Path.cwd()
        os.chdir(self.planted)
        for patcher in (
            mock.patch.object(platform_support, "WINDOWS", True),
            mock.patch("deployer.platform_support.find_executable", return_value=None),
            mock.patch("deployer.platform_support.find_program", return_value=None),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    @override
    def tearDown(self) -> None:
        # Leave the folder before the harness removes it, which Windows refuses while it is a working directory.
        os.chdir(self.started_in)
        super().tearDown()

    def find(self, **variables: str) -> str | None:
        environment = {
            key: value for key, value in os.environ.items() if key.upper() not in {"GIT_BASH", "PROGRAMFILES"}
        }
        with mock.patch.dict(os.environ, {**environment, **variables}, clear=True):
            return platform_support.find_bash()

    def test_a_relative_git_bash_or_program_files_folder_finds_no_bash_in_the_working_directory(self) -> None:
        for variables in ({"GIT_BASH": "bash.exe"}, {"PROGRAMFILES": ""}, {"PROGRAMFILES": "."}, {}):
            with self.subTest(variables=variables):
                self.assertIsNone(self.find(**variables))

    def test_an_absolute_git_bash_or_program_files_folder_names_the_bash(self) -> None:
        self.assertEqual(str(self.planted / "bash.exe"), self.find(GIT_BASH=str(self.planted / "bash.exe")))
        self.assertEqual(str(self.planted / "Git" / "bin" / "bash.exe"), self.find(PROGRAMFILES=str(self.planted)))
        # A relative GIT_BASH is passed over for the next place, never refused there.
        self.assertEqual(
            str(self.planted / "Git" / "bin" / "bash.exe"),
            self.find(GIT_BASH="bash.exe", PROGRAMFILES=str(self.planted)),
        )

    def test_a_bash_it_cannot_stat_is_refused_never_passed_over_for_another(self) -> None:
        program_files = self.planted / "Git" / "bin" / "bash.exe"
        for variable, bash in (("GIT_BASH", self.planted / "bash.exe"), ("PROGRAMFILES", program_files)):
            named = str(self.planted) if variable == "PROGRAMFILES" else str(bash)
            # GIT_BASH falls through to the Program Files Bash, and that to none, were a failed stat passed over.
            with self.subTest(variable=variable):
                with stat_failing_at(bash), self.assertRaises(DeployError) as raised:
                    self.find(**{variable: named, "PROGRAMFILES": str(self.planted)})
                self.assertEqual(
                    f"ERROR: Could not read the Bash {variable} names: {forward(bash)}: Access is denied",
                    raised.exception.lines[0],
                )
        # Something other than a file there still passes to the next place.
        (self.planted / "folder.exe").mkdir()
        self.assertEqual(
            str(program_files), self.find(GIT_BASH=str(self.planted / "folder.exe"), PROGRAMFILES=str(self.planted))
        )


class BashBesideGitTests(DeployerTestCase):
    """The Bash beside the git the locator finds: a git that cannot name its exec path is refused with its reason,
    never read as no Bash beside it, and a warning it prints is never read as the path."""

    GIT = "C:/Program Files/Git/cmd/git.exe"

    def bash_beside(self, result: platform_support.ToolResult) -> str | None:
        with (
            mock.patch.object(platform_support, "find_program", return_value=self.GIT),
            mock.patch.object(platform_support, "run_tool", return_value=result) as run_tool,
        ):
            found = platform_support._bash_beside_git()
        run_tool.assert_called_once_with([self.GIT, "--exec-path"], separate_errors=True)
        return found

    def test_a_git_whose_exec_path_fails_is_refused_with_its_reason(self) -> None:
        for errors, reason in (
            ("fatal: bad config line 1\nin file .gitconfig\n", "fatal: bad config line 1 in file .gitconfig"),
            ("", "it printed no reason"),
        ):
            with self.subTest(reason=reason), self.assertRaises(DeployError) as raised:
                self.bash_beside(platform_support.ToolResult(128, "", errors))
            self.assertEqual(
                (
                    f"ERROR: Could not find the Bash beside {self.GIT}: git --exec-path failed with exit status 128: "
                    f"{reason}",
                    "Put right what Git reports, or set GIT_BASH to the absolute path of Git Bash, then retry.",
                ),
                raised.exception.lines,
            )

    def test_a_warning_git_prints_beside_its_exec_path_is_not_read_as_the_path(self) -> None:
        root = self.root / "Git"
        bash = root / "bin" / "bash.exe"
        bash.parent.mkdir(parents=True)
        bash.write_bytes(b"")
        exec_path = root / "mingw64" / "libexec" / "git-core"
        warned = platform_support.ToolResult(0, f"{exec_path}\n", "warning: unable to access '.gitconfig'\n")
        self.assertEqual(str(bash), self.bash_beside(warned))


class IndexFileTests(DeployerTestCase):
    """run_tool names a git's index through its index_file keyword alone, never through an environment."""

    PROGRAM = "import os; print(os.environ.get('GIT_INDEX_FILE', 'none'))"

    def test_the_keyword_names_the_index_and_an_environment_cannot(self) -> None:
        index = self.root / "a throwaway index"
        rows = {
            "the keyword": ({}, index, str(index)),
            "the keyword over a given one": ({"GIT_INDEX_FILE": "another"}, index, str(index)),
            "a given one alone": ({"GIT_INDEX_FILE": "another"}, None, "none"),
        }
        with mock.patch.dict(os.environ, {"GIT_INDEX_FILE": "an inherited index"}):
            for row, (environment, index_file, expected) in rows.items():
                with self.subTest(row=row):
                    result = platform_support.run_tool(
                        [sys.executable, "-c", self.PROGRAM], environment, index_file=index_file
                    )
                    self.assertEqual(expected, result.output.strip())


class RenameReplacesTests(unittest.TestCase):
    def test_the_deployer_and_the_review_lock_read_the_same_answer_to_whether_a_rename_replaces(self) -> None:
        # platform_support's value is refusing_rename's, bound at import, so the deployer's fallback and the review
        # lock's move-back judge the platform alike; the deployer's suites patch platform_support's, which no call of
        # refusing_rename reads, since the deployer reaches it only through rename_refusing_existing.
        self.assertIs(refusing_rename.RENAME_REPLACES, platform_support.RENAME_REPLACES)
        self.assertEqual(sys.platform != "win32", platform_support.RENAME_REPLACES)


class HiddenWindowTests(unittest.TestCase):
    def test_console_programs_start_without_a_window(self) -> None:
        # CREATE_NO_WINDOW on Windows; elsewhere a program opens no window by starting, so nothing is asked.
        expected = {"creationflags": 0x08000000} if platform_support.WINDOWS else {}
        self.assertEqual(expected, platform_support.hidden_window())


class ProcessTreeTests(unittest.TestCase):
    """The tree a command and every process it starts are held in, which bounds memory and keeps Ctrl-C from the
    command only on Windows and only when asked."""

    def test_windows_gives_a_job_tree_holding_what_it_was_asked_and_nothing_unasked(self) -> None:
        with mock.patch.object(sys, "platform", "win32"):
            plain = platform_support.process_tree()
            asked = platform_support.process_tree(memory_limit=5 << 20, own_group=True)
        assert isinstance(plain, job_tree.JobTree)
        assert isinstance(asked, job_tree.JobTree)
        self.assertEqual((None, False, False), (plain.memory_limit, plain.own_group, plain.hidden_window))
        self.assertEqual((5 << 20, True), (asked.memory_limit, asked.own_group))

    def test_every_other_platform_gives_a_process_group_whatever_it_is_asked(self) -> None:
        for name in ("linux", "darwin"):
            with self.subTest(name), mock.patch.object(sys, "platform", name):
                for tree in (
                    platform_support.process_tree(),
                    platform_support.process_tree(memory_limit=1, own_group=True),
                ):
                    self.assertIs(job_tree.GroupTree, type(tree))
                    self.assertEqual({"start_new_session": True}, tree.start_options())


class LocatorTests(unittest.TestCase):
    def test_it_is_skill_cores_lookup(self) -> None:
        with mock.patch("executable_locator.find_executable", return_value="C:/located.exe") as located:
            self.assertEqual("C:/located.exe", platform_support.find_executable("tool"))
        located.assert_called_once_with("tool")


class AppExecutionAliasTests(unittest.TestCase):
    """An app execution alias is a reparse point in the local application data's WindowsApps folder, on Windows."""

    @override
    def setUp(self) -> None:
        super().setUp()
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.local = Path(temporary.name) / "Local"
        self.aliases = self.local / "Microsoft" / "WindowsApps"
        self.aliases.mkdir(parents=True)
        for name in ("python.exe", "py.exe"):
            (self.aliases / name).write_bytes(b"")
        (self.local / "Python").mkdir()
        (self.local / "Python" / "python.exe").write_bytes(b"")

    def alias(self, program: Path, local: str, reparse: bool = True, platform: bool = True) -> bool:
        with (
            mock.patch.dict(os.environ, {"LOCALAPPDATA": local}),
            mock.patch.object(platform_support, "HAS_APP_EXECUTION_ALIASES", platform),
            mock.patch.object(platform_support, "is_link_or_junction", return_value=reparse) as reparse_point,
        ):
            found = platform_support.is_app_execution_alias(program)
        if found:
            reparse_point.assert_called_once_with(program)
        return found

    def test_a_reparse_point_in_the_windowsapps_folder_is_an_alias(self) -> None:
        self.assertTrue(self.alias(self.aliases / "python.exe", str(self.local)))
        self.assertTrue(self.alias(Path(str(self.aliases / "py.exe")), str(self.local)))

    def test_a_program_elsewhere_or_not_a_reparse_point_or_off_windows_is_not(self) -> None:
        self.assertFalse(self.alias(self.local / "Python" / "python.exe", str(self.local)))
        self.assertFalse(self.alias(self.aliases / "python.exe", str(self.local), reparse=False))
        self.assertFalse(self.alias(self.aliases / "python.exe", str(self.local), platform=False))

    def test_an_unset_or_relative_local_application_data_folder_judges_nothing_an_alias(self) -> None:
        for local in ("", "Local"):
            with self.subTest(local=local):
                self.assertFalse(self.alias(Path(local) / "Microsoft" / "WindowsApps" / "python.exe", local))

    def test_only_windows_has_the_settings_check_reports(self) -> None:
        expected = sys.platform == "win32"
        self.assertEqual(expected, platform_support.HAS_APP_EXECUTION_ALIASES)
        self.assertEqual(expected, platform_support.CODEX_NEEDS_SANDBOX_SETTING)


# The value Windows gives a reparse point's attribute, written out so the rule is held to it, not to a constant.
REPARSE_POINT = 0x400
# Ways a path's own metadata cannot be read: a folder that refuses its listing, and a link chain too long to follow.
UNREADABLE = (
    PermissionError(errno.EACCES, "Access is denied"),
    OSError(errno.ELOOP, "Too many levels of symbolic links"),
)


def own_metadata(path: Path, answer: object) -> Any:
    """Patch lstat so `path` reports `answer` as its own metadata, or raises it when it is an exception."""
    real = os.lstat

    def lstat(target: Any, *rest: Any, **options: Any) -> Any:
        if os.fspath(target) != os.fspath(path):
            return real(target, *rest, **options)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    return mock.patch.object(os, "lstat", side_effect=lstat)


class LinkJudgementTests(unittest.TestCase):
    """The deployer judges a link as ejryan89-skill-core's link_probe does, and refuses to judge a path it cannot
    read."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.folder = self.root / "folder"
        self.folder.mkdir()
        self.file = self.root / "file.txt"
        self.file.write_text("text\n", encoding="utf-8")

    def judged(self, path: Path) -> tuple[bool, bool]:
        return platform_support.is_link_or_junction(path), platform_support.is_junction(path)

    def test_a_plain_folder_a_file_and_a_missing_path_are_no_links(self) -> None:
        for path in (self.folder, self.file, self.root / "missing", self.file / "beneath-a-file"):
            with self.subTest(path=path.name):
                self.assertEqual((False, False), self.judged(path))

    def test_a_link_to_a_folder_this_platform_makes_is_a_link(self) -> None:
        link = self.root / "link"
        make_directory_link(link, self.folder)
        # A junction on Windows, which is no symbolic link; a symbolic link elsewhere.
        self.assertEqual((True, sys.platform == "win32"), self.judged(link))

    def test_a_symbolic_link_is_a_link_and_no_junction(self) -> None:
        link = self.root / "symbolic"
        attributes = REPARSE_POINT if sys.platform == "win32" else 0
        with own_metadata(link, SimpleNamespace(st_mode=stat.S_IFLNK, st_file_attributes=attributes)):
            self.assertEqual((True, False), self.judged(link))

    def test_a_junction_is_a_link_and_a_junction(self) -> None:
        link = self.root / "junction"
        with (
            mock.patch.object(stat, "FILE_ATTRIBUTE_REPARSE_POINT", REPARSE_POINT, create=True),
            own_metadata(link, SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=REPARSE_POINT)),
        ):
            self.assertEqual((True, True), self.judged(link))

    def test_a_path_whose_metadata_cannot_be_read_raises_rather_than_passing_as_no_link(self) -> None:
        for failure in UNREADABLE:
            for judge in (platform_support.is_link_or_junction, platform_support.is_junction):
                with (
                    self.subTest(failure=failure, judge=judge.__name__),
                    own_metadata(self.folder, failure),
                    self.assertRaises(OSError) as raised,
                ):
                    judge(self.folder)
                self.assertIs(failure, raised.exception)

    def test_it_is_skill_cores_link_probe(self) -> None:
        with mock.patch("link_probe.is_link_or_junction", return_value=True) as probed:
            self.assertTrue(platform_support.is_link_or_junction(self.folder))
        probed.assert_called_once()
        self.assertEqual(self.folder, probed.call_args.args[0])


class SameDirectoryTests(unittest.TestCase):
    """Two directories are one when both resolve to one, whichever of them is the link."""

    def test_a_link_and_its_target_are_one_directory_in_either_order(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        target, other = root / "target", root / "other"
        target.mkdir()
        other.mkdir()
        link = root / "link"
        make_directory_link(link, target)
        self.assertTrue(platform_support.same_directory(target, link))
        self.assertTrue(platform_support.same_directory(link, target))
        self.assertTrue(platform_support.same_directory(root / "other" / ".." / "target", target))
        self.assertFalse(platform_support.same_directory(link, other))
        self.assertFalse(platform_support.same_directory(other, link))


class SupportedPlatformTests(unittest.TestCase):
    def test_windows_linux_and_macos_are_supported_and_another_platform_is_refused_by_name(self) -> None:
        for platform in ("win32", "linux", "darwin"):
            with self.subTest(platform=platform), mock.patch.object(sys, "platform", platform):
                platform_support.ensure_supported()
        with (
            mock.patch.object(sys, "platform", "freebsd14"),
            self.assertRaises(DeployError) as raised,
        ):
            platform_support.ensure_supported()
        self.assertEqual(
            (
                "ERROR: The deployer runs on Windows, Linux, and macOS only (detected platform: freebsd14).",
                "Deploy from a checkout on one of those.",
            ),
            raised.exception.lines,
        )

    def test_this_platform_is_macos_only_on_macos(self) -> None:
        self.assertEqual(sys.platform == "darwin", platform_support.MACOS)

    def test_this_platform_is_windows_only_on_windows(self) -> None:
        self.assertEqual(sys.platform == "win32", platform_support.WINDOWS)


MachineFacts = platform_support.MachineFacts
facts_from_readings = platform_support.facts_from_readings


class MachineFactsTests(unittest.TestCase):
    """What each platform's readings make of the machine, from injected readings on every platform: no test reads the
    running machine's facts but to see that the reading never raises."""

    def test_windows_names_the_native_machine_by_its_code_and_the_python_by_its_build_platform(self) -> None:
        for native, python, machine, python_machine, emulated in (
            (0x8664, "win-amd64", "x86_64", "x86_64", False),
            # A 32-bit Python on x64 runs natively under WOW64, its width the only difference.
            (0x8664, "win32", "x86_64", "x86", False),
            (0xAA64, "win-arm64", "arm64", "arm64", False),
            # An x64 or an x86 Python on ARM64 is emulated.
            (0xAA64, "win-amd64", "arm64", "x86_64", True),
            (0xAA64, "win32", "arm64", "x86", True),
        ):
            with self.subTest(native=hex(native), python=python):
                self.assertEqual(
                    MachineFacts("win32", "10.0.26100", machine, python_machine, 64, emulated),
                    facts_from_readings("win32", 64, "10.0.26100", native_code=native, python_platform=python),
                )

    def test_windows_machine_unread_or_unknown_leaves_emulation_unread(self) -> None:
        self.assertEqual(
            MachineFacts("win32", None, None, "x86_64", 64, None),
            facts_from_readings("win32", 64, None, native_code=None, python_platform="win-amd64"),
        )
        self.assertEqual(
            MachineFacts("win32", "10.0.26100", "0x1c4", "x86_64", 64, None),
            facts_from_readings("win32", 64, "10.0.26100", native_code=0x1C4, python_platform="win-amd64"),
        )
        self.assertEqual(
            MachineFacts("win32", "10.0.26100", "x86_64", None, 64, None),
            facts_from_readings("win32", 64, "10.0.26100", native_code=0x8664, python_platform=None),
        )
        self.assertEqual(
            MachineFacts("win32", "10.0.26100", "x86_64", "win-mips", 64, None),
            facts_from_readings("win32", 64, "10.0.26100", native_code=0x8664, python_platform="win-mips"),
        )

    def test_macos_reads_rosetta_and_takes_the_machine_underneath_it(self) -> None:
        for uname, translated, machine, python_machine in (
            ("arm64", False, "arm64", "arm64"),
            ("x86_64", True, "arm64", "x86_64"),
            # An Intel Mac, whose sysctl has no proc_translated, runs every process natively.
            ("x86_64", False, "x86_64", "x86_64"),
            ("x86_64", None, None, "x86_64"),
            (None, False, None, None),
        ):
            with self.subTest(uname=uname, translated=translated):
                self.assertEqual(
                    MachineFacts("darwin", "15.2", machine, python_machine, 64, translated),
                    facts_from_readings("darwin", 64, "15.2", uname_machine=uname, translated=translated),
                )

    def test_linux_takes_the_kernel_s_machine_and_never_reads_emulation(self) -> None:
        for uname, machine in (("x86_64", "x86_64"), ("aarch64", "arm64"), ("riscv64", "riscv64"), (None, None)):
            with self.subTest(uname=uname):
                self.assertEqual(
                    MachineFacts("linux", "6.8.0-1017-azure", machine, machine, 64, None),
                    facts_from_readings("linux", 64, "6.8.0-1017-azure", uname_machine=uname),
                )
        # A 32-bit userland on a 64-bit kernel: the kernel's machine, and the Python's width.
        self.assertEqual(
            MachineFacts("linux", "6.8.0", "x86_64", "x86_64", 32, None),
            facts_from_readings("linux", 32, "6.8.0", uname_machine="x86_64"),
        )

    def test_a_build_is_its_leading_numbers(self) -> None:
        for text, build in (("10.0.26100", (10, 0, 26100)), ("15.2", (15, 2)), ("6.8.0-1017-azure", (6, 8, 0))):
            with self.subTest(text=text):
                self.assertEqual(build, MachineFacts("linux", text, None, None, 64, None).build)
        for unread in (None, "", "unreleased"):
            with self.subTest(text=unread):
                self.assertIsNone(MachineFacts("linux", unread, None, None, 64, None).build)

    def test_each_machine_name_folds_to_the_tested_platforms_name(self) -> None:
        for raw, name in (
            ("AMD64", "x86_64"),
            ("x86_64", "x86_64"),
            ("x64", "x86_64"),
            ("ARM64", "arm64"),
            ("aarch64", "arm64"),
            ("x86", "x86"),
            ("i386", "x86"),
            ("i686", "x86"),
            ("RISCV64", "riscv64"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(name, platform_support.machine_name(raw))

    def test_the_tables_hold_windows_own_codes_and_names(self) -> None:
        # IMAGE_FILE_MACHINE_AMD64, _ARM64, and _I386, and sysconfig's names for an x64, x86, and ARM64 build.
        self.assertEqual({34404: "x86_64", 43620: "arm64", 332: "x86"}, platform_support.WINDOWS_MACHINE_CODES)
        self.assertEqual(
            {"win-amd64": "x86_64", "win32": "x86", "win-arm64": "arm64"}, platform_support.WINDOWS_PYTHON_PLATFORMS
        )

    def test_each_platform_s_reading_is_asked_and_a_failed_one_is_unread(self) -> None:
        for error in (
            OSError("refused"),
            ValueError("bad"),
            KeyError("ProductVersion"),
            TypeError("x"),
            AttributeError,
        ):
            with self.subTest(error=type(error).__name__):
                failing = mock.Mock(side_effect=error)
                with (
                    mock.patch.object(sys, "platform", "darwin"),
                    mock.patch.object(process_identity, "os_product_version", failing),
                    mock.patch.object(process_identity, "translated", failing),
                    mock.patch.object(platform_support, "_uname_machine", failing),
                ):
                    facts = platform_support.machine_facts()
                self.assertEqual(MachineFacts("darwin", None, None, None, facts.python_bits, None), facts)
                with (
                    mock.patch.object(sys, "platform", "win32"),
                    mock.patch.object(platform_support, "_windows_build", failing),
                    mock.patch.object(process_identity, "native_machine_code", failing),
                    mock.patch.object(sysconfig, "get_platform", failing),
                ):
                    facts = platform_support.machine_facts()
                self.assertEqual(MachineFacts("win32", None, None, None, facts.python_bits, None), facts)
                with (
                    mock.patch.object(sys, "platform", "linux"),
                    mock.patch.object(platform_support, "_uname_release", failing),
                    mock.patch.object(platform_support, "_uname_machine", failing),
                ):
                    facts = platform_support.machine_facts()
                self.assertEqual(MachineFacts("linux", None, None, None, facts.python_bits, None), facts)

    def test_each_platform_reads_its_own_answers(self) -> None:
        with (
            mock.patch.object(sys, "platform", "win32"),
            mock.patch.object(platform_support, "_windows_build", return_value="10.0.26100"),
            mock.patch.object(process_identity, "native_machine_code", return_value=0xAA64),
            mock.patch.object(sysconfig, "get_platform", return_value="win-amd64"),
            mock.patch.object(struct, "calcsize", return_value=8),
        ):
            self.assertEqual(
                MachineFacts("win32", "10.0.26100", "arm64", "x86_64", 64, True), platform_support.machine_facts()
            )
        with (
            mock.patch.object(sys, "platform", "darwin"),
            mock.patch.object(process_identity, "os_product_version", return_value="15.2"),
            mock.patch.object(process_identity, "translated", return_value=True),
            mock.patch.object(platform_support, "_uname_machine", return_value="x86_64"),
            mock.patch.object(struct, "calcsize", return_value=8),
        ):
            self.assertEqual(
                MachineFacts("darwin", "15.2", "arm64", "x86_64", 64, True), platform_support.machine_facts()
            )
        with (
            mock.patch.object(sys, "platform", "linux"),
            mock.patch.object(platform_support, "_uname_release", return_value="6.8.0"),
            mock.patch.object(platform_support, "_uname_machine", return_value="i686"),
            mock.patch.object(struct, "calcsize", return_value=4),
        ):
            self.assertEqual(MachineFacts("linux", "6.8.0", "x86", "x86", 32, None), platform_support.machine_facts())

    def test_a_cancellation_while_reading_still_cancels(self) -> None:
        with (
            mock.patch.object(sys, "platform", "linux"),
            mock.patch.object(platform_support, "_uname_release", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            platform_support.machine_facts()

    def test_the_readers_of_another_platform_refuse_rather_than_answer(self) -> None:
        for reader, platform in (
            (platform_support._windows_build, "linux"),
            (platform_support._uname_machine, "win32"),
            (platform_support._uname_release, "win32"),
        ):
            with (
                self.subTest(reader=reader.__name__),
                mock.patch.object(sys, "platform", platform),
                self.assertRaises(OSError),
            ):
                reader()

    def test_this_machine_s_facts_are_read_without_raising(self) -> None:
        facts = platform_support.machine_facts()
        self.assertEqual(sys.platform, facts.platform)
        self.assertIn(facts.python_bits, {32, 64})


class AbsolutePathTests(unittest.TestCase):
    """Each platform's absolute-path forms, checked on every platform, and the one this platform configures."""

    POSIX_ABSOLUTE = ("/home/you/GitHub", "/srv/repos (dev)/a.b@c", "/a", "/")
    WINDOWS_ABSOLUTE = ("C:/GitHub", "d:/Work Trees (dev)", "C:/")
    NEITHER = ("home/you", "./repos", "", "~/GitHub", "C:GitHub", "C:\\GitHub")

    def test_a_posix_path_is_absolute_from_one_leading_slash(self) -> None:
        for value in self.POSIX_ABSOLUTE:
            with self.subTest(value=value):
                self.assertTrue(platform_support.POSIX_ABSOLUTE.match(value))
        # Two leading slashes name what POSIX leaves to the system, such as a network share.
        for value in (*self.WINDOWS_ABSOLUTE, *self.NEITHER, "//server/share", "//"):
            with self.subTest(value=value):
                self.assertIsNone(platform_support.POSIX_ABSOLUTE.match(value))

    def test_a_posix_root_is_the_slash_alone(self) -> None:
        self.assertTrue(platform_support.POSIX_ROOT.fullmatch("/"))
        for value in ("/home", "//", "/ ", "C:/", ""):
            with self.subTest(value=value):
                self.assertIsNone(platform_support.POSIX_ROOT.fullmatch(value))

    def test_a_windows_path_is_absolute_from_a_drive_letter(self) -> None:
        for value in self.WINDOWS_ABSOLUTE:
            with self.subTest(value=value):
                self.assertTrue(platform_support.WINDOWS_ABSOLUTE.match(value))
        for value in (*self.POSIX_ABSOLUTE, *self.NEITHER):
            with self.subTest(value=value):
                self.assertIsNone(platform_support.WINDOWS_ABSOLUTE.match(value))

    def test_this_platform_configures_its_own_form_only(self) -> None:
        native, foreign = (
            (self.WINDOWS_ABSOLUTE, self.POSIX_ABSOLUTE)
            if platform_support.WINDOWS
            else (self.POSIX_ABSOLUTE, self.WINDOWS_ABSOLUTE)
        )
        for value in native:
            with self.subTest(value=value):
                self.assertTrue(platform_support.is_absolute(value))
        for value in (*foreign, *self.NEITHER):
            with self.subTest(value=value):
                self.assertFalse(platform_support.is_absolute(value))
        roots = ("C:/", "d:/") if platform_support.WINDOWS else ("/",)
        for value in roots:
            with self.subTest(root=value):
                self.assertTrue(platform_support.is_filesystem_root(value))
        self.assertFalse(platform_support.is_filesystem_root("C:/GitHub" if platform_support.WINDOWS else "/home"))
        expected = {
            "win32": ("an absolute Windows path", "C:/GitHub"),
            "darwin": ("an absolute path", "/Users/you/GitHub"),
        }.get(sys.platform, ("an absolute path", "/home/you/GitHub"))
        self.assertEqual(expected, (platform_support.ABSOLUTE_PATH, platform_support.EXAMPLE_DIRECTORY))


class NormalizeTests(unittest.TestCase):
    def test_only_windows_separates_with_a_backslash(self) -> None:
        with mock.patch.object(platform_support, "WINDOWS", True):
            self.assertEqual("C:/Tools/a b", platform_support.normalize("C:\\Tools\\a b"))
        with mock.patch.object(platform_support, "WINDOWS", False):
            self.assertEqual("/home/you/a\\b", platform_support.normalize("/home/you/a\\b"))

    def test_a_typed_path_loses_its_quotes_and_trailing_slashes_but_keeps_a_root(self) -> None:
        for windows, value, expected in (
            (True, '"C:\\Work Trees\\"', "C:/Work Trees"),
            (True, "C:/", "C:/"),
            (True, " D:/repos/// ", "D:/repos"),
            (False, '"/home/you/Git Hub/"', "/home/you/Git Hub"),
            (False, "/srv/repos///", "/srv/repos"),
            (False, "/", "/"),
            (False, "/a/", "/a"),
        ):
            with self.subTest(value=value), mock.patch.object(platform_support, "WINDOWS", windows):
                self.assertEqual(expected, platform_support.normalize_path_input(value))


class ShellPathTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        super().setUp()
        patcher = mock.patch.object(platform_support, "WINDOWS", True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_git_bash_drive_paths_become_drive_letter_paths(self) -> None:
        for value, expected in (
            ("/c/Work Trees (dev)/repo", "C:/Work Trees (dev)/repo"),
            ("/d", "D:/"),
            ("/d/", "D:/"),
            ("C:/already/native", "C:/already/native"),
            ("relative/dir", "relative/dir"),
            ("/cd/not-a-drive", "/cd/not-a-drive"),
            ("/tmp/x", "/tmp/x"),  # noqa: S108 - a path string the converter must leave alone; nothing is created
        ):
            with self.subTest(value=value):
                self.assertEqual(expected, platform_support.from_shell_path(value))

    def test_drive_letter_paths_become_git_bash_drive_paths(self) -> None:
        for value, expected in (
            ("C:/Tools With Spaces (dev)", "/c/Tools With Spaces (dev)"),
            ("d:/lower", "/d/lower"),
            ("E:\\Back\\Slashes", "/e/Back/Slashes"),
            ("C:", "/c"),
            ("/c/already/shell", "/c/already/shell"),
            ("relative/dir", "relative/dir"),
        ):
            with self.subTest(value=value):
                self.assertEqual(expected, platform_support.to_shell_path(value))

    def test_shell_paths_round_trip(self) -> None:
        native = "C:/Work Trees (dev)/repo"
        self.assertEqual(native, platform_support.from_shell_path(platform_support.to_shell_path(native)))

    def test_off_windows_a_shell_path_is_the_path_itself(self) -> None:
        with mock.patch.object(platform_support, "WINDOWS", False):
            for value in ("/c/Work Trees/repo", "/d", "/home/you", "C:/Tools"):
                with self.subTest(value=value):
                    self.assertEqual(value, platform_support.from_shell_path(value))
                    self.assertEqual(value, platform_support.to_shell_path(value))


class StandardCommandTests(unittest.TestCase):
    def test_windows_adds_python_windows_powershell_and_cygpath_and_elsewhere_python3(self) -> None:
        expected = {"python", "powershell", "cygpath"} if platform_support.WINDOWS else {"python3"}
        self.assertEqual(frozenset(expected), platform_support.STANDARD_COMMANDS)

    def test_python_is_named_python_on_windows_and_python3_elsewhere(self) -> None:
        self.assertEqual("python" if platform_support.WINDOWS else "python3", platform_support.PYTHON)
        self.assertIn(platform_support.PYTHON, platform_support.STANDARD_COMMANDS)


class InstallHintTests(unittest.TestCase):
    def test_each_platform_names_its_bash_and_its_installer(self) -> None:
        self.assertEqual("winget install --id Git.Git", platform_support.WINDOWS_INSTALL_HINTS["Git Bash"])
        self.assertEqual(
            "winget install --id koalaman.shellcheck", platform_support.WINDOWS_INSTALL_HINTS["ShellCheck"]
        )
        # The development dependencies install from the lock as CI installs it: hashes checked, wheels only. Homebrew's,
        # Debian's, and Ubuntu's Pythons refuse that install (PEP 668), so elsewhere it goes into a virtual environment,
        # as the section of .github/CONTRIBUTING.md the hint names does, after the venv module Debian and Ubuntu ship
        # apart on Linux.

        def venv_install(section: str, venv_module: str = "") -> str:
            return (
                "install it into a virtual environment outside the checkout and run validation with its interpreter, "
                f'as "{section}" in .github/CONTRIBUTING.md says: {venv_module}python3.14 -m venv '
                "~/.venvs/coding-agent-skills && "
                "~/.venvs/coding-agent-skills/bin/python -m pip install --require-hashes --only-binary :all: -r "
                "requirements/requirements-dev.txt"
            )

        for package in ("ruff", "mypy", "pytest"):
            with self.subTest(package=package):
                self.assertEqual(
                    "python -m pip install --require-hashes --only-binary :all: -r requirements/requirements-dev.txt",
                    platform_support.WINDOWS_INSTALL_HINTS[package],
                )
        self.assertEqual(
            {
                "Bash": "sudo apt install bash",
                "ShellCheck": "sudo apt install shellcheck",
                "PowerShell": "sudo snap install powershell --classic",
                **dict.fromkeys(
                    ("ruff", "mypy", "pytest"),
                    venv_install("Validating on Linux", "sudo apt-get install --yes python3-venv && "),
                ),
                "PSScriptAnalyzer": "pwsh -Command 'Install-Module PSScriptAnalyzer -Scope CurrentUser -Force'",
            },
            platform_support.LINUX_INSTALL_HINTS,
        )
        self.assertEqual(
            {
                # macOS's own /bin/bash is a Bash 3.2, so the hint installs a current one.
                "Bash": "brew install bash",
                "ShellCheck": "brew install shellcheck",
                # Homebrew has no PowerShell cask, so the hint is Microsoft's own package.
                "PowerShell": "the .pkg for your Mac, osx-arm64 for Apple silicon or osx-x64 for Intel, from "
                "https://github.com/PowerShell/PowerShell/releases",
                **dict.fromkeys(("ruff", "mypy", "pytest"), venv_install("Development environment")),
                "PSScriptAnalyzer": "pwsh -Command 'Install-Module PSScriptAnalyzer -Scope CurrentUser -Force'",
            },
            platform_support.MACOS_INSTALL_HINTS,
        )
        # Every hint a caller asks for by a tool's label has an entry on every platform.
        for hints in (platform_support.LINUX_INSTALL_HINTS, platform_support.MACOS_INSTALL_HINTS):
            self.assertEqual(
                {label.replace("Git Bash", "Bash") for label in platform_support.WINDOWS_INSTALL_HINTS}, set(hints)
            )

    def test_this_platform_uses_its_own_names_and_hints(self) -> None:
        bash, hints, help_ = {
            "win32": ("Git Bash", "winget", platform_support.WINDOWS_INSTALL_HELP),
            "darwin": ("Bash", "brew", platform_support.MACOS_INSTALL_HELP),
        }.get(sys.platform, ("Bash", "sudo apt", platform_support.LINUX_INSTALL_HELP))
        self.assertEqual(bash, platform_support.BASH_NAME)
        self.assertTrue(platform_support.install_hint(bash).startswith(hints))
        self.assertIs(help_, platform_support.INSTALL_HELP)
        self.assertIn('"Installing the tools"', " ".join(platform_support.INSTALL_HELP))

    def test_each_platforms_help_names_only_routes_its_own_install_section_holds(self) -> None:
        # Each route a help line may name, and the words its platform's section of docs/installation.md holds it by.
        routes = {
            "Chocolatey": "Chocolatey",
            "Scoop": "Scoop",
            "MacPorts": "MacPorts",
            "Microsoft's package repository": "Microsoft's package repository",
            "other distributions": "Fedora",
            "direct downloads": "Official download",
            "official downloads": "Official download",
        }
        document = (REPOSITORY_ROOT / "docs" / "installation.md").read_text(encoding="utf-8")
        helps = {
            "On Windows": platform_support.WINDOWS_INSTALL_HELP,
            "On Linux": platform_support.LINUX_INSTALL_HELP,
            "On macOS": platform_support.MACOS_INSTALL_HELP,
        }
        for heading, help_ in helps.items():
            section = document.split(f"### {heading}\n", 1)[1].split("\n### ", 1)[0]
            text = " ".join(help_)
            named = [route for route in routes if route in text]
            with self.subTest(heading=heading):
                # Every help names a route, so a help that named none would not pass unread.
                self.assertTrue(named)
                for route in named:
                    self.assertIn(routes[route], section, route)

    def test_windows_help_names_git_bash_by_an_absolute_path(self) -> None:
        # find_bash passes over a relative GIT_BASH, so the help asks for an absolute one.
        self.assertIn(
            "To use Git Bash from another location, set GIT_BASH to the absolute path of its bash.exe.",
            " ".join(platform_support.WINDOWS_INSTALL_HELP),
        )


class HomeDirectoryTests(unittest.TestCase):
    PROFILE = r"D:\Profiles\Some One"
    # Absolute paths on the platform the suite runs on, which decides what an absolute path is, as the runtimes' own
    # platform does, while the tests choose which variable names the home.
    ANCHOR = Path(Path.cwd().anchor)
    ABSOLUTE_PROFILE = str(ANCHOR / "Profiles" / "Some One")
    ABSOLUTE_HOME = str(ANCHOR / "home" / "some one")
    FALLBACK = ANCHOR / "Fallback"
    # Each value that is set but is no absolute path: relative, and on Windows drive-relative or rooted on the
    # working directory's drive.
    RELATIVE = (
        ".",
        "home",
        "Profiles/Some One",
        *(("C:Profiles", r"\Users\Some One") if sys.platform == "win32" else ()),
    )

    def test_on_windows_the_profile_folder_is_the_home_whatever_home_says(self) -> None:
        with mock.patch.object(platform_support, "WINDOWS", True):
            for home in (None, "C:/Temp/other-home", "/c/Temp/other-home", "relative", self.ABSOLUTE_PROFILE):
                with self.subTest(home=home):
                    environment = {"USERPROFILE": self.ABSOLUTE_PROFILE, **({"HOME": home} if home else {})}
                    self.assertEqual(Path(self.ABSOLUTE_PROFILE), platform_support.home_directory(environment))

    def test_off_windows_home_is_the_home_whatever_a_profile_variable_says(self) -> None:
        with mock.patch.object(platform_support, "WINDOWS", False):
            for profile in (None, "relative", self.ABSOLUTE_PROFILE):
                with self.subTest(profile=profile):
                    environment = {"HOME": self.ABSOLUTE_HOME, **({"USERPROFILE": profile} if profile else {})}
                    self.assertEqual(Path(self.ABSOLUTE_HOME), platform_support.home_directory(environment))

    def test_without_the_variable_the_python_home_is_used(self) -> None:
        for windows, environment in (
            (True, {"HOME": "C:/Temp/other"}),
            (True, {"USERPROFILE": ""}),
            (False, {"USERPROFILE": self.PROFILE}),
            (False, {"HOME": ""}),
        ):
            with (
                self.subTest(windows=windows, environment=environment),
                mock.patch.object(platform_support, "WINDOWS", windows),
                mock.patch("deployer.platform_support.Path.home", return_value=self.FALLBACK),
            ):
                self.assertEqual(self.FALLBACK, platform_support.home_directory(environment))

    def test_a_home_variable_that_is_not_an_absolute_path_is_refused_by_name(self) -> None:
        # Before, the value was the home as given, which the deployer then completed from its working directory.
        for windows, variable in ((True, "USERPROFILE"), (False, "HOME")):
            for value in self.RELATIVE:
                with (
                    self.subTest(variable=variable, value=value),
                    mock.patch.object(platform_support, "WINDOWS", windows),
                    mock.patch("deployer.platform_support.Path.home", return_value=self.FALLBACK),
                    self.assertRaises(DeployError) as raised,
                ):
                    platform_support.home_directory({variable: value})
                self.assertEqual(
                    (
                        f"ERROR: {variable} is {value!r}, which is not an absolute path, so the folder the runtimes "
                        "read skills from is not known.",
                        f"Set {variable} to the absolute path of your home folder and run the command again.",
                    ),
                    raised.exception.lines,
                )

    def test_without_the_variable_a_python_home_that_is_missing_or_not_absolute_is_refused(self) -> None:
        for windows, variable in ((True, "USERPROFILE"), (False, "HOME")):
            for home in (mock.Mock(side_effect=RuntimeError("Could not determine home directory.")), Path("home")):
                found = home if isinstance(home, mock.Mock) else mock.Mock(return_value=home)
                with (
                    self.subTest(variable=variable, home=home),
                    mock.patch.object(platform_support, "WINDOWS", windows),
                    mock.patch("deployer.platform_support.Path.home", found),
                    self.assertRaises(DeployError) as raised,
                ):
                    platform_support.home_directory({})
                self.assertEqual(
                    (
                        f"ERROR: {variable} is not set, and Python finds no absolute home folder either.",
                        f"Set {variable} to the absolute path of your home folder and run the command again.",
                    ),
                    raised.exception.lines,
                )

    if platform_support.WINDOWS:

        def test_home_naming_another_directory_than_the_profile_is_reported(self) -> None:
            profile = Path(self.PROFILE)
            for home, expected in (
                (None, None),
                ("", None),
                ("C:/Temp/other-home", "C:/Temp/other-home"),
                ("/c/Temp/other-home", "C:/Temp/other-home"),
                (r"C:\Temp\other-home", "C:/Temp/other-home"),
                (self.PROFILE, None),
                ("d:/profiles/some one/", None),
                ("/d/Profiles/Some One", None),
                # A relative HOME is never the profile folder, wherever the deployer runs from.
                ("Some One", "Some One"),
                ("relative/home", "relative/home"),
            ):
                with self.subTest(home=home):
                    environment = {"USERPROFILE": self.PROFILE, **({"HOME": home} if home is not None else {})}
                    self.assertEqual(expected, platform_support.ignored_home_variable(profile, environment))

        def test_a_home_other_than_the_profile_is_never_reported(self) -> None:
            # A canary or fixture home is chosen explicitly, so HOME has no bearing on it.
            environment = {"USERPROFILE": self.PROFILE, "HOME": "C:/Temp/other-home"}
            self.assertIsNone(platform_support.ignored_home_variable(Path("C:/Temp/canary"), environment))

    else:

        def test_home_is_never_ignored_since_it_is_the_home(self) -> None:
            for home, profile in (("/home/you/some one", None), ("/home/you/some one", self.PROFILE)):
                with self.subTest(profile=profile):
                    environment = {"HOME": home, **({"USERPROFILE": profile} if profile else {})}
                    resolved = platform_support.home_directory(environment)
                    self.assertIsNone(platform_support.ignored_home_variable(resolved, environment))


class NameKeyTests(unittest.TestCase):
    """The probe and its tests live in ejryan89-skill-core's test_path_keys.py; the seam reaches the same keys."""

    def test_the_seam_keys_names_and_paths_as_skill_core_does(self) -> None:
        with tempfile.TemporaryDirectory(prefix="name-key-test.") as temporary:
            directory = Path(temporary).resolve()
            self.assertEqual(
                path_keys.name_key("Guide.MD", directory), platform_support.name_key("Guide.MD", directory)
            )
            self.assertEqual(path_keys.folds_case(directory), platform_support.folds_case(directory))
            self.assertEqual(path_keys.path_key(directory / "X"), platform_support.path_key(directory / "X"))
        self.assertEqual("guide.md", platform_support.name_key("GUIDE.MD"))


class ProgramNameTests(unittest.TestCase):
    def test_a_program_is_named_without_the_extension_windows_lets_its_caller_add(self) -> None:
        cases = {
            "git.exe": "git",
            "GIT.EXE": "GIT",
            "Pwsh.Exe": "Pwsh",
            "git": "git",
            # Only the extension Windows finds a program by is dropped, and only at the end.
            "codex.cmd": "codex.cmd",
            "git.exe.bak": "git.exe.bak",
            "notexe": "notexe",
            ".exe": "",
        }
        for name, expected in cases.items():
            with self.subTest(name=name):
                self.assertEqual(expected, platform_support.program_name(name))


class ProcessStatusTests(unittest.TestCase):
    def test_the_lock_judges_a_holder_by_skill_cores_probe(self) -> None:
        status = platform_support.process_status(os.getpid())
        self.assertTrue(status.alive)
        self.assertIsInstance(status.start_time, int)
        self.assertIs(platform_support.ProcessStatus, sys.modules["process_identity"].ProcessStatus)


class SignalTerminationTests(unittest.TestCase):
    """Off Windows, Python reports a process a signal ended by the negated signal number."""

    @override
    def setUp(self) -> None:
        super().setUp()
        patcher = mock.patch.object(platform_support, "WINDOWS", False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_signal_is_named(self) -> None:
        self.assertEqual("SIGTERM", platform_support.termination_status(-15))
        self.assertEqual("SIGINT", platform_support.termination_status(-2))
        self.assertEqual("signal 250", platform_support.termination_status(-250))

    def test_a_program_s_own_exit_code_is_not_a_termination(self) -> None:
        for returncode in (0, 1, 2, 127, 255, 2_147_483_652):
            with self.subTest(returncode=returncode):
                self.assertIsNone(platform_support.termination_status(returncode))


class TerminationStatusTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        super().setUp()
        patcher = mock.patch.object(platform_support, "WINDOWS", True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_floor_is_the_lowest_ntstatus_with_a_severity_bit(self) -> None:
        self.assertEqual(2_147_483_648, platform_support.TERMINATION_STATUS_FLOOR)

    def test_a_status_at_or_above_the_floor_is_named_in_hexadecimal(self) -> None:
        self.assertEqual("0x80000004", platform_support.termination_status(2_147_483_652))
        self.assertEqual("0x80000000", platform_support.termination_status(2_147_483_648))
        self.assertEqual("0xC0000005", platform_support.termination_status(3_221_225_477))

    def test_a_program_s_own_exit_code_is_not_a_termination(self) -> None:
        for returncode in (0, 1, 2, 127, 255, 2_147_483_647):
            with self.subTest(returncode=returncode):
                self.assertIsNone(platform_support.termination_status(returncode))


@unittest.skipUnless(sys.platform == "win32", "only Windows starts a .bat or .cmd file through cmd.exe")
class DeployerGitShellScriptTests(unittest.TestCase):
    """An echo-only `git.cmd` that leaves a mark when it runs, first on PATH before the real git: the deployer's own
    git, for `--at`, the deployed commit, and the Bash beside git, starts the real git and never the shell script."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="deployer git shim ")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.shims = root / "shims folder"
        self.shims.mkdir()
        self.mark = self.shims / "ran.txt"
        (self.shims / "git.cmd").write_text(
            '@echo off\r\necho SHIM-ARGS: %*\r\necho %~nx0>> "%~dp0ran.txt"\r\n', encoding="utf-8"
        )
        real = platform_support.find_program("git")
        self.assertIsNotNone(real, "validation needs Git")
        self.real_folder = Path(real or "").parent
        self.local = root / "local app data"
        self.local.mkdir()

    def on_path(self, *folders: Path) -> Any:
        path = os.pathsep.join(str(folder) for folder in folders)
        return mock.patch.dict(
            os.environ, {"PATH": path, "PATHEXT": ".BAT;.CMD;.COM;.EXE", "LOCALAPPDATA": str(self.local)}
        )

    def test_the_deployer_runs_the_git_after_a_shell_script_on_path(self) -> None:
        from deployer import source_commit, source_ref

        with self.on_path(self.real_folder):
            expected = (
                source_commit.head_commit(REPOSITORY_ROOT),
                platform_support._bash_beside_git(),
            )
        with self.on_path(self.shims, self.real_folder):
            self.assertEqual(str(self.shims / "git.cmd").casefold(), (shutil.which("git") or "").casefold())
            self.assertEqual(
                str(self.real_folder / "git.exe").casefold(), (platform_support.find_program("git") or "").casefold()
            )
            self.assertTrue(source_ref._run_git(["--version"]).output.startswith("git version"))
            self.assertEqual(
                expected, (source_commit.head_commit(REPOSITORY_ROOT), platform_support._bash_beside_git())
            )
        self.assertFalse(self.mark.exists(), "the shell script ran")

    def test_a_shell_script_alone_is_no_git(self) -> None:
        from deployer import source_ref

        with self.on_path(self.shims):
            self.assertIsNone(platform_support.find_program("git"))
            self.assertIsNone(platform_support._bash_beside_git())
            with self.assertRaises(DeployError) as refused:
                source_ref._run_git(["--version"])
            self.assertEqual("ERROR: --at needs Git, which was not found.", refused.exception.lines[0])
        self.assertFalse(self.mark.exists(), "the shell script ran")
