"""Operating-system-specific code stays in deployer/platform_support.py, and every deployer filesystem write goes
through deployer/fsops.py.
"""

from __future__ import annotations

import ast
import functools
import re
import unittest
from collections.abc import Callable
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

import file_presence
import path_containment
import python_reader
from call_tables import OTHER_OPENS, PLAIN_FILE_OPENERS, TEXT_METHODS, TEXT_OPENERS
from module_assignments import assigned_names, sole_assignment
from python_checks import (
    GLOB_FUNCTIONS,
    GLOB_METHODS,
    MODULE_WALKS,
    PRESENCE_FUNCTIONS,
    PRESENCE_PREDICATES,
    SKILL_CORE_SCRIPTS,
)
from python_names import TYPE_PARAMETERS, string_literal
from skill_roots import SKILL_CORE
from suite_names import is_suite_name
from validation_support import (
    COMPUTED_NAME,
    MODULE_LOADERS,
    MODULE_SCOPE,
    PATH_MODULES,
    REPOSITORY_ROOT,
    CallableResolver,
    attribute_lookups,
    call_argument,
    call_arguments,
    deployer_files,
    docstring_ids,
    import_aliases,
    literal_lookups,
    module_allowance,
    module_lookup,
    nothing_read,
    python_trees,
    qualified_name,
    scoped_nodes,
    scripts_put_on_path,
)

# What only deployer/platform_support.py may name, so that supporting another operating system changes one module.
PLATFORM_TOKENS: dict[str, tuple[str, ...]] = {
    "qualified": (
        "sys.platform",
        "sys.getwindowsversion",
        "sys.winver",
        "sys.dllhandle",
        "os.name",
        "os.startfile",
        "os.uname",
        "os.fork",
        "os.setsid",
        "os.killpg",
        "os.getuid",
        "os.geteuid",
        "os.getgid",
        "os.getegid",
        "os.setuid",
        "os.setgid",
        # The process groups, sessions, and child waits only POSIX defines; os.waitpid is portable.
        "os.getpgid",
        "os.setpgid",
        "os.getpgrp",
        "os.setpgrp",
        "os.getsid",
        "os.forkpty",
        "os.wait",
        "os.wait3",
        "os.wait4",
        "os.waitid",
        "os.WNOHANG",
        "os.WUNTRACED",
        "os.WCONTINUED",
        # The DLL search path only Windows has.
        "os.add_dll_directory",
        # The open flags only Windows defines.
        "os.O_BINARY",
        "os.O_TEXT",
        "os.O_NOINHERIT",
        # The open flags only POSIX defines.
        "os.O_CLOEXEC",
        "os.O_NOFOLLOW",
        "os.O_NONBLOCK",
        # The signals one platform defines and the other lacks; SIGINT, SIGTERM, SIGABRT, SIGFPE, SIGILL, and SIGSEGV
        # are defined on both.
        "signal.SIGKILL",
        "signal.SIGHUP",
        "signal.SIGQUIT",
        "signal.SIGALRM",
        "signal.SIGUSR1",
        "signal.SIGUSR2",
        "signal.SIGCHLD",
        "signal.SIGPIPE",
        "signal.SIGCONT",
        "signal.SIGSTOP",
        "signal.SIGTSTP",
        "signal.SIGTTIN",
        "signal.SIGTTOU",
        "signal.SIGWINCH",
        "signal.SIGBREAK",
        "signal.CTRL_C_EVENT",
        "signal.CTRL_BREAK_EVENT",
        # The signal functions only POSIX defines.
        "signal.alarm",
        "signal.setitimer",
        "signal.getitimer",
        "signal.pause",
        "signal.siginterrupt",
        "signal.sigwait",
        "signal.pthread_kill",
        "signal.pthread_sigmask",
        # What the platform module reports about the operating system and the machine; its python_* functions
        # describe the interpreter and are portable.
        "platform.system",
        "platform.machine",
        "platform.processor",
        "platform.release",
        "platform.version",
        "platform.uname",
        "platform.platform",
        "platform.win32_ver",
        "platform.win32_edition",
        "platform.win32_is_iot",
        "platform.mac_ver",
        "platform.libc_ver",
        "platform.freedesktop_os_release",
        "platform.android_ver",
        "platform.ios_ver",
        # The subprocess names only Windows defines, beside the families "qualified_prefix" holds.
        "subprocess.STARTUPINFO",
        "subprocess.DETACHED_PROCESS",
        "subprocess.SW_HIDE",
        "subprocess.ABOVE_NORMAL_PRIORITY_CLASS",
        "subprocess.BELOW_NORMAL_PRIORITY_CLASS",
        "subprocess.HIGH_PRIORITY_CLASS",
        "subprocess.IDLE_PRIORITY_CLASS",
        "subprocess.NORMAL_PRIORITY_CLASS",
        "subprocess.REALTIME_PRIORITY_CLASS",
        # The concrete paths each instantiate only on their own platform, and PureWindowsPath applies Windows path
        # rules on every platform, as ntpath does. PurePosixPath stays portable: it is how the repository writes its
        # own forward-slash relative paths, such as a manifest's keys.
        "pathlib.WindowsPath",
        "pathlib.PosixPath",
        "pathlib.PureWindowsPath",
    ),
    # Families of qualified names, each matched by its prefix: subprocess's Windows process creation flags, startup
    # flags, and standard handles.
    "qualified_prefix": ("subprocess.CREATE_", "subprocess.STARTF_", "subprocess.STD_"),
    "attribute": ("chmod", "fchmod", "lchmod", "st_file_attributes"),
    # subprocess keywords that only one platform accepts, matched as a keyword at the call and as a string literal,
    # which is how one is passed through a dict, as in subprocess.run(command, **{"creationflags": flags}).
    "keyword": ("creationflags", "startupinfo", "start_new_session", "process_group", "preexec_fn"),
    "module": (
        "ctypes",
        # The one module that loads a foreign library and declares its functions, each of one platform's library.
        "ctypes_bindings",
        "winreg",
        "msvcrt",
        "_winapi",
        "_overlapped",
        "winsound",
        "nt",
        "posix",
        "fcntl",
        "pwd",
        "grp",
        "termios",
        "tty",
        "pty",
        "resource",
        "syslog",
        # Windows path rules on every platform; os.path is the portable module.
        "ntpath",
    ),
    # Windows environment names, which Windows compares ignoring case, so each is matched in any case.
    "variable": (
        "LOCALAPPDATA",
        "USERPROFILE",
        "ProgramFiles",
        "APPDATA",
        "GIT_BASH",
        "PATHEXT",
        "SystemRoot",
        "ComSpec",
        "WINDIR",
        "ProgramFiles(x86)",
        "ProgramW6432",
        "ProgramData",
        "CommonProgramFiles",
        "SystemDrive",
        "HOMEDRIVE",
        "HOMEPATH",
    ),
    "command": ("cygpath", "taskkill", "tasklist"),
    # The filesystem paths only one platform has, matched where a path starts in a literal.
    "path": ("/proc",),
    # The extensions Windows finds a program by, matched in any case. Code that strips, appends, or compares one on a
    # program name assumes Windows. .ps1 is not one of them: it names a PowerShell script on every platform pwsh runs
    # on, so comparing a file's suffix with it tells a script's type, not the platform.
    "extension": (".exe", ".cmd", ".bat"),
}
# The string methods and the path method through which code strips, finds, or sets an extension.
EXTENSION_METHODS = frozenset({"endswith", "removesuffix", "rstrip", "replace", "with_suffix"})
# An extension at the start of the text joined after a program name, as in name + ".exe" or f"{name}.exe".
# The extension alone ignores case: its boundary is the class as written, since under IGNORECASE an ASCII letter class
# also takes the letters that fold to one, such as the Kelvin sign.
APPENDED_EXTENSION = re.compile(
    r"(" + "|".join(map(re.escape, PLATFORM_TOKENS["extension"])) + r")(?!(?-i:[A-Za-z0-9_]))", re.IGNORECASE
)
# A platform path where one starts in a literal: at its start, or after whitespace, a quote, an equals sign, an
# opening parenthesis, a comma, or a shell separator, as in "/proc", f"/proc/{pid}/stat", or "cat /proc/1/stat".
PLATFORM_PATH = re.compile(
    r"(?:^|(?<=[\s\"'=(,;|&]))(" + "|".join(map(re.escape, PLATFORM_TOKENS["path"])) + r")(?![A-Za-z0-9_.-])"
)
# What the platform policy cannot read: a token built at run time, such as an attribute, keyword, environment name,
# module, or path joined from parts, as in Path("/") / "proc", or held in a variable; a keyword dict another module
# builds, which is the intended route when that module is deployer/platform_support.py; and a module reached through a
# name the module does not bind by import.
# A module sanctions a use beside the code it excuses, as a module-level PLATFORM_ALLOWED = {token: reason}. An
# allowance the module no longer needs is reported.
PLATFORM_ALLOWANCE = "PLATFORM_ALLOWED"
# The module that defines PLATFORM_TOKENS, which names every token on purpose.
PLATFORM_POLICY_MODULE = "tests/validation/fsops_platform.py"
# ejryan89-skill-core's seam modules, the exceptions CLAUDE.md lists, which hold the operating-system behavior a
# skill's script needs too, some of it naming no platform token, as path_keys.py's case folding does: the policy leaves
# each whole, as it leaves platform_support. Every other module a skill's scripts folder holds, ejryan89-skill-core's,
# another shipped skill's, or a repository skill's, is held to its own PLATFORM_ALLOWED; no suite beside them is read,
# as tools/' suites under tests/tools/ are not.
SKILL_CORE_SEAM = frozenset(
    f"{SKILL_CORE_SCRIPTS}/{module}"
    for module in (
        "atomic_file.py",
        "ctypes_bindings.py",
        "device_names.py",
        "executable_locator.py",
        "file_lock.py",
        "job_tree.py",
        "link_probe.py",
        "path_keys.py",
        "pdf_tool.py",
        "private_folder.py",
        "process_identity.py",
        "refusing_rename.py",
    )
)
PLATFORM_SUPPORT = "deployer/platform_support.py"
# The folders whose skills' scripts the policy reads: the shipped skills and this repository's own.
SKILL_FOLDERS = ("skills", ".claude/skills")


def _platform_scanned_files(root: Path) -> list[Path]:
    """The code that runs on a user's machine or runs validation, other than platform_support itself and
    ejryan89-skill-core's seam modules: the validation programs directly under tests/, such as
    tests/run_validation.py, beside the policies, and every skill's scripts, but not the suites of either."""
    files = [root / "deploy.py", root / "conftest.py"]
    files += [path for path in file_presence.matching(root / "tests", "*.py") if not is_suite_name(path.name)]
    files += [*file_presence.matching(root / "tests" / "validation", "*.py")]
    files += [*file_presence.matching(root / "deployer", "**/*.py"), *file_presence.matching(root / "tools", "**/*.py")]
    files += [
        path
        for skills in SKILL_FOLDERS
        for path in file_presence.matching(root / skills, "*/scripts/**/*.py")
        if not is_suite_name(path.name)
    ]
    return [
        path
        for path in files
        if file_presence.is_present(path, other_is_absent=True)
        and path.relative_to(root).as_posix() not in {PLATFORM_SUPPORT, *SKILL_CORE_SEAM}
    ]


def _platform_remedy(name: str) -> str:
    """Where a module the policy holds moves a platform token: a skill's script, which runs without the deployer, into
    one of ejryan89-skill-core's seam modules; any other behind platform_support."""
    if any(path_containment.posix_within(name, skills, strict=True) for skills in SKILL_FOLDERS):
        return "move it into one of ejryan89-skill-core's seam modules, or state why in its PLATFORM_ALLOWED"
    return f"move it behind {PLATFORM_SUPPORT}"


def _platform_names(tree: ast.Module, skipped_tables: set[str]) -> list[tuple[int, str]]:
    """The platform tokens a module's code names, as (line, token), ignoring comments, docstrings, and test cases."""
    docstrings = docstring_ids(tree)
    aliases = import_aliases(tree)
    command = re.compile(r"\b(?:" + "|".join(map(re.escape, PLATFORM_TOKENS["command"])) + r")\b")
    found: list[tuple[int, str]] = []

    def visit(node: ast.AST) -> None:
        if _is_test_case(node):
            return  # A test names what it tests, and its fixtures name tokens on purpose.
        if _assigns_table(node, skipped_tables):
            return
        found.extend(_platform_node_names(node, docstrings, command, aliases))
        for child in ast.iter_child_nodes(node):
            visit(child)

    visit(tree)
    return found


def platform_tokens_named(tree: ast.Module) -> list[tuple[int, str]]:
    """The platform tokens a module's code names, of every kind PLATFORM_TOKENS catalogues, read as this policy reads
    them, with no sanction table left out, as (line, token)."""
    return _platform_names(tree, set())


# The base a test case derives from directly: unittest's, named alone or as an attribute of its module.
TEST_CASE_NAMES = frozenset({"TestCase"})


def _is_test_case(node: ast.AST) -> bool:
    return isinstance(node, ast.ClassDef) and any(
        (base.attr if isinstance(base, ast.Attribute) else getattr(base, "id", None)) in TEST_CASE_NAMES
        for base in node.bases
    )


def _assigns_table(node: ast.AST, skipped_tables: set[str]) -> bool:
    """Whether node assigns one of skipped_tables, by name, with or without an annotation."""
    if isinstance(node, (ast.Assign, ast.AnnAssign)):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if any(isinstance(target, ast.Name) and target.id in skipped_tables for target in targets):
            return True
    return False


def _platform_node_names(
    node: ast.AST, docstrings: set[int], command: re.Pattern[str], aliases: dict[str, str]
) -> list[tuple[int, str]]:
    """The platform tokens node itself names, without its children's."""
    if isinstance(node, ast.Attribute):
        return _platform_attribute_names(node, aliases)
    if isinstance(node, ast.Import):
        return [found for alias in node.names for found in _platform_module_name(node.lineno, alias.name)]
    if isinstance(node, ast.ImportFrom):
        return _platform_import_from_names(node)
    if isinstance(node, ast.keyword) and node.arg in PLATFORM_TOKENS["keyword"]:
        return [(node.lineno, node.arg)]
    if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
        return _platform_string_names(node.lineno, node.value, command)
    if isinstance(node, ast.Call):
        named = _platform_names_by_string(node, aliases)
        return named + [(node.lineno, extension) for extension in _assumed_extensions(node)]
    if isinstance(node, ast.Subscript):
        return _platform_names_by_string(node, aliases)
    if isinstance(node, (ast.Compare, ast.BinOp, ast.JoinedStr)):
        return [(node.lineno, extension) for extension in _assumed_extensions(node)]
    return []


def _platform_names_by_string(node: ast.Call | ast.Subscript, aliases: dict[str, str]) -> list[tuple[int, str]]:
    """The token a MODULE_LOADERS call names by its literal argument, or each a lookup literal_lookups reads names by
    a literal name, a hasattr test among them, as getattr(subprocess, "CREATE_NO_WINDOW", 0), hasattr(os, "fork"),
    and vars(os)["fork"] do."""
    if isinstance(node, ast.Call) and qualified_name(node.func, aliases) in MODULE_LOADERS:
        module = call_argument(node, 0, "name")
        if isinstance(module, ast.Constant) and isinstance(module.value, str):
            return _platform_module_name(node.lineno, module.value)
    return [
        found
        for lookup, literal in literal_lookups(node, lambda function: [qualified_name(function, aliases)], tests=True)
        if (owner := qualified_name(lookup.receiver, aliases))
        for found in _platform_qualified_names(node.lineno, f"{owner}.{literal}", literal.rpartition(".")[2])
    ]


def _extension_literals(node: ast.expr) -> list[str]:
    """The executable extensions that a string literal, or each literal of a tuple, list, or set or of a call's one
    argument, such as frozenset({...}), ends with, in any case."""
    if isinstance(node, ast.Call) and len(node.args) == 1 and not node.keywords:
        return _extension_literals(node.args[0])
    parts = node.elts if isinstance(node, (ast.Tuple, ast.List, ast.Set)) else [node]
    return [
        extension
        for part in parts
        if isinstance(part, ast.Constant) and isinstance(part.value, str)
        for extension in PLATFORM_TOKENS["extension"]
        if part.value.casefold().endswith(extension)
    ]


def _appended_extension(node: ast.expr) -> list[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        match = APPENDED_EXTENSION.match(node.value)
        return [match.group(1).casefold()] if match else []
    return []


def _assumed_extensions(node: ast.Call | ast.Compare | ast.BinOp | ast.JoinedStr) -> list[str]:
    """The executable extensions node strips, finds, sets, compares, or appends: a literal argument of one of
    EXTENSION_METHODS, a literal operand of a comparison, or one joined after a value by + or in an f-string. A string
    that only holds an extension, such as a pattern or a path, assumes nothing."""
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Attribute) and node.func.attr in EXTENSION_METHODS:
            return [extension for argument in node.args for extension in _extension_literals(argument)]
        return []
    if isinstance(node, ast.Compare):
        return [extension for operand in [node.left, *node.comparators] for extension in _extension_literals(operand)]
    if isinstance(node, ast.BinOp):
        return _appended_extension(node.right) if isinstance(node.op, ast.Add) else []
    return [
        extension
        for previous, part in pairwise(node.values)
        if isinstance(previous, ast.FormattedValue)
        for extension in _appended_extension(part)
    ]


def _platform_module_name(line: int, module: str) -> list[tuple[int, str]]:
    top = module.split(".")[0]
    return [(line, top)] if top in PLATFORM_TOKENS["module"] else []


def _platform_attribute_names(node: ast.Attribute, aliases: dict[str, str]) -> list[tuple[int, str]]:
    return _platform_qualified_names(node.lineno, qualified_name(node, aliases), node.attr)


def _platform_qualified_names(line: int, qualified: str, attribute: str) -> list[tuple[int, str]]:
    """The token an attribute names: its qualified name, one of a qualified family, or a platform attribute."""
    if qualified in PLATFORM_TOKENS["qualified"] or qualified.startswith(PLATFORM_TOKENS["qualified_prefix"]):
        return [(line, qualified)]
    if attribute in PLATFORM_TOKENS["attribute"]:
        return [(line, attribute)]
    return []


def _platform_import_from_names(node: ast.ImportFrom) -> list[tuple[int, str]]:
    """The module's token, or else each imported name that is a token. A relative import names a module of this
    repository, never a platform's."""
    if node.level:
        return []
    module = node.module or ""
    found = _platform_module_name(node.lineno, module)
    if found:
        return found
    for alias in node.names:
        found.extend(_platform_qualified_names(node.lineno, f"{module}.{alias.name}", alias.name))
    return found


def _platform_string_names(line: int, value: str, command: re.Pattern[str]) -> list[tuple[int, str]]:
    # Equality catches an environment lookup or entry, never prose that mentions the variable, and it ignores case
    # because Windows does: os.environ.get("PROGRAMFILES") reads ProgramFiles.
    variables = {variable.casefold() for variable in PLATFORM_TOKENS["variable"]}
    found = [(line, value)] if value.casefold() in variables else []
    found.extend((line, value) for keyword in PLATFORM_TOKENS["keyword"] if value == keyword)
    found.extend((line, name) for name in sorted(set(command.findall(value))))
    found.extend((line, path) for path in sorted(set(PLATFORM_PATH.findall(value))))
    return found


def platform_code_problems(root: Path) -> list[str]:
    """Report operating-system-specific code outside deployer/platform_support.py, and allowances no longer needed.

    CLAUDE.md keeps every operating-system-specific behavior in that one module, so a port changes only it.
    """
    found: set[tuple[str, int, str]] = set()
    problems: list[str] = []
    ordered = sorted(_platform_scanned_files(root), key=lambda path: path.relative_to(root).as_posix())
    if not ordered:
        return [nothing_read("module this policy reads", "platform code")]
    for _, name, tree in python_trees(ordered, root, problems):
        allowed = module_allowance(tree, PLATFORM_ALLOWANCE)
        if allowed is None:
            problems.append(f"{name}: {PLATFORM_ALLOWANCE} must map each token to the reason it is allowed")
            allowed = {}
        tables = {PLATFORM_ALLOWANCE, "PLATFORM_TOKENS"} if name == PLATFORM_POLICY_MODULE else {PLATFORM_ALLOWANCE}
        names = _platform_names(tree, tables)
        found |= {(name, line, token) for line, token in names if token not in allowed}
        problems += [
            f"{name}: {PLATFORM_ALLOWANCE} allows {token}, which it no longer names"
            for token in sorted(set(allowed) - {token for _, token in names})
        ]
    return [f"{name}:{line} names {token}; {_platform_remedy(name)}" for name, line, token in sorted(found)] + problems


# Calls that change the filesystem. CLAUDE.md routes every one the deployer makes through deployer/fsops.py, whose
# functions tests replace to inject failures. A method named here is flagged on any object, since the policy cannot
# tell a Path from another receiver; the names are chosen so that none is a common method of anything else. Path.replace
# shares its name with str.replace, so _filesystem_writes tells them apart by their arguments instead. A qualified name
# is matched through the module's imports, so `import shutil as sh` and `from os import replace` hide no write.
# The logging handlers that create or append to the file they are given.
LOGGING_FILE_HANDLERS = (
    "logging.FileHandler",
    "logging.handlers.RotatingFileHandler",
    "logging.handlers.TimedRotatingFileHandler",
    "logging.handlers.WatchedFileHandler",
)
FILESYSTEM_WRITES: dict[str, frozenset[str]] = {
    "method": frozenset(
        {
            "write_bytes",
            "write_text",
            "touch",
            "mkdir",
            "unlink",
            "rmdir",
            "rename",
            "chmod",
            "symlink_to",
            "hardlink_to",
            "lchmod",
            "copy_into",
            "move_into",
            # An archive's members, extracted from a tarfile.TarFile or a zipfile.ZipFile.
            "extractall",
            "extract",
            # The C library's renames that refuse an existing destination, called on the record
            # ejryan89-skill-core's ctypes_bindings.no_replace_rename hands out.
            "renamex_np",
            "renameat2",
        }
    ),
    "qualified": frozenset(
        {
            "os.remove",
            "os.unlink",
            "os.rename",
            "os.replace",
            "os.chmod",
            "os.chown",
            "os.lchown",
            "os.mkdir",
            "os.makedirs",
            "os.rmdir",
            "os.removedirs",
            "os.fdopen",
            "os.link",
            "os.symlink",
            "os.truncate",
            "os.utime",
            "os.renames",
            "os.mkfifo",
            "os.mknod",
            "os.lchmod",
            "os.chflags",
            "os.lchflags",
            "os.setxattr",
            "os.removexattr",
            "shutil.rmtree",
            "shutil.move",
            "shutil.copy",
            "shutil.copy2",
            "shutil.copyfile",
            "shutil.copymode",
            "shutil.copystat",
            "shutil.copytree",
            "shutil.chown",
            "shutil.unpack_archive",
            "shutil.make_archive",
            "sqlite3.connect",
            "tempfile.mkstemp",
            "tempfile.mkdtemp",
            "tempfile.TemporaryDirectory",
            "tempfile.NamedTemporaryFile",
            "tempfile.TemporaryFile",
            "tempfile.SpooledTemporaryFile",
            *LOGGING_FILE_HANDLERS,
            "urllib.request.urlretrieve",
            # A compiler writes the bytecode beside its source or where it is told.
            "py_compile.compile",
            "compileall.compile_dir",
            "compileall.compile_file",
            "compileall.compile_path",
            # The logging configurations, which create the files their handlers name, from a configuration the policy
            # cannot follow.
            "logging.config.dictConfig",
            "logging.config.fileConfig",
            # An application archive, and a virtual environment, which EnvBuilder exists to create.
            "zipapp.create_archive",
            "venv.create",
            "venv.EnvBuilder",
            # ejryan89-skill-core's atomic replace and create, which the skills' scripts share: the deployer's writes
            # are journaled, so none of them may bypass fsops through them.
            "atomic_file.create_bytes",
            "atomic_file.replace_bytes",
            "atomic_file.replace_text",
            "atomic_file.replace_tracked",
            # ejryan89-skill-core's JSON writer, which replaces the file it is given through atomic_file.
            "json_writer.write",
            # ejryan89-skill-core's rename that refuses an existing destination, which fsops.move and the review
            # lock's move-back share: the deployer reaches it only through fsops.move.
            "refusing_rename.rename_refusing_existing",
            "refusing_rename.rename_or_refuse",
            # ejryan89-skill-core's removal of a folder, and the retry that makes a read-only file writable to delete
            # it: the deployer reaches each only through fsops.
            "tree_removal.remove_tree",
            "tree_removal.retry_writable",
        }
    ),
}
# A module sanctions a write beside the code it excuses, as a module-level FSOPS_ALLOWED = {token: reason}.
FSOPS_ALLOWANCE = "FSOPS_ALLOWED"
WRITE_MODE_CHARACTERS = "wax+"
# Path.copy and Path.move, whose names a dict's or a list's copy() and a module's own move function share, so
# _path_copies tells them apart by their target argument and their receiver instead.
PATH_COPIES = frozenset({"copy", "move"})


def _mode_writes(mode: str) -> bool:
    return any(character in mode for character in WRITE_MODE_CHARACTERS)


def _tar_mode_writes(mode: str) -> bool:
    """A tarfile mode writes by what comes before its compression, so "r:xz" reads and "x:gz" writes."""
    return _mode_writes(re.split(r"[:|]", mode, maxsplit=1)[0])


def _flag_writes(flag: str) -> bool:
    """A dbm or shelve flag other than "r" may create or write the database."""
    return not flag.startswith("r")


@dataclass(frozen=True)
class ModeOpener:
    """A function that opens an archive, a compressed file, or a database by name with a mode that may write: the
    position and keyword of its mode, the keywords that name its file, whether it writes when given no mode, and which
    modes write."""

    position: int
    keyword: str
    files: frozenset[str]
    writes_by_default: bool
    writes: Callable[[str], bool]


_ARCHIVE = ModeOpener(1, "mode", frozenset({"file"}), False, _mode_writes)
_TAR = ModeOpener(1, "mode", frozenset({"name", "fileobj"}), False, _tar_mode_writes)
_COMPRESSED = ModeOpener(1, "mode", frozenset({"filename", "fileobj"}), False, _mode_writes)
MODE_OPENERS: dict[str, ModeOpener] = {
    "zipfile.ZipFile": _ARCHIVE,
    "zipfile.PyZipFile": _ARCHIVE,
    "tarfile.open": _TAR,
    "tarfile.TarFile": _TAR,
    "tarfile.TarFile.open": _TAR,
    "gzip.open": _COMPRESSED,
    "gzip.GzipFile": _COMPRESSED,
    "bz2.open": _COMPRESSED,
    "bz2.BZ2File": _COMPRESSED,
    "lzma.open": _COMPRESSED,
    "lzma.LZMAFile": _COMPRESSED,
    "shelve.open": ModeOpener(1, "flag", frozenset({"filename"}), True, _flag_writes),
    "dbm.open": ModeOpener(1, "flag", frozenset({"file"}), False, _flag_writes),
    "io.FileIO": ModeOpener(1, "mode", frozenset({"file"}), False, _mode_writes),
}
# logging.basicConfig writes only when given a file, which it takes by keyword alone.
BASIC_CONFIG = "logging.basicConfig"
# The fileinput readers write only in place, which their second argument or inplace keyword asks for.
IN_PLACE_READERS = frozenset({"fileinput.input", "fileinput.FileInput"})
# The os.open flags that only read. Any other flag, a nonzero number, or flags the policy cannot read count as a write.
READ_FLAGS = frozenset({"os.O_RDONLY", "os.O_BINARY", "os.O_TEXT", "os.O_NOINHERIT", "os.O_CLOEXEC", "os.O_NOFOLLOW"})


def _string_bindings(tree: ast.Module) -> dict[str, set[str] | None]:
    """The string constants each name is assigned anywhere in the module, or None for a name that is ever bound to
    anything else: another value, a parameter, a type parameter, a type statement, a loop or with target, or an
    augmented assignment."""
    bindings: dict[str, set[str] | None] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            constant = node.value.value if isinstance(node.value, ast.Constant) else None
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                for name in (part for part in ast.walk(target) if isinstance(part, ast.Name)):
                    known = bindings.get(name.id, set())
                    if isinstance(target, ast.Name) and isinstance(constant, str) and known is not None:
                        bindings[name.id] = known | {constant}
                    else:
                        bindings[name.id] = None
        elif isinstance(node, ast.arg):
            bindings[node.arg] = None
        elif isinstance(node, TYPE_PARAMETERS):
            bindings[node.name] = None
        elif isinstance(node, ast.TypeAlias):
            bindings[node.name.id] = None
        elif isinstance(node, (ast.AugAssign, ast.For, ast.AsyncFor, ast.comprehension, ast.NamedExpr, ast.withitem)):
            bound = node.optional_vars if isinstance(node, ast.withitem) else node.target
            for part in ast.walk(bound) if bound is not None else ():
                if isinstance(part, ast.Name):
                    bindings[part.id] = None
    return bindings


def _mode_argument(call: ast.Call, position: int, name: str = "mode") -> ast.expr | None:
    """The argument that gives a call's mode, or None when it gives none. An unpacking that may hold the mode is
    returned as the mode, which no mode reader takes for a literal."""
    return call_argument(call, position, name)


def _writes_with_mode(
    mode: ast.expr | None, bindings: dict[str, set[str] | None], writes: Callable[[str], bool] = _mode_writes
) -> bool:
    """Whether a mode may write. No mode reads, and a mode the policy cannot read, such as a parameter, writes."""
    if mode is None:
        return False
    values: set[str] | None = None
    if isinstance(mode, ast.Constant) and isinstance(mode.value, str):
        values = {mode.value}
    elif isinstance(mode, ast.Name):
        values = bindings.get(mode.id)
    return values is None or any(writes(value) for value in values)


def _os_open_writes(call: ast.Call, resolver: CallableResolver) -> bool:
    """Whether os.open is given flags that may write: any flag outside READ_FLAGS, a nonzero number, or flags held in
    anything but os.O_* names joined by |."""
    flags = call_argument(call, 1, "flags")
    if flags is None:
        return True
    pending: list[ast.expr] = [flags]
    while pending:
        part = pending.pop()
        if isinstance(part, ast.BinOp) and isinstance(part.op, ast.BitOr):
            pending += [part.left, part.right]
        elif isinstance(part, ast.Constant) and part.value == 0 and type(part.value) is int:
            continue
        elif resolver.name(part) not in READ_FLAGS:
            return True
    return False


def _replaces_a_path(call: ast.Call) -> bool:
    """Whether a .replace() call may be Path.replace(target): one argument, where str.replace takes two, or its target
    as a keyword, or a `**` unpacking that may hold it beside fewer than two positional arguments."""
    if not (isinstance(call.func, ast.Attribute) and call.func.attr == "replace"):
        return False
    if any(keyword.arg == "target" for keyword in call.keywords):
        return True
    positional = [argument for argument in call.args if not isinstance(argument, ast.Starred)]
    if any(keyword.arg is None for keyword in call.keywords):
        return len(positional) < 2
    return len(call.args) == 1 and len(positional) == 1 and not call.keywords


def _path_copies(call: ast.Call, resolver: CallableResolver) -> bool:
    """Whether a .copy() or .move() call may be Path.copy(target) or Path.move(target): it gives a target, which a
    dict's or a list's copy() never takes, and it is not a function of a module the module imports, such as
    `from . import fsops` then fsops.move(...), or copy.copy(value). A class named in CapWords, as pathlib.Path is,
    is not a module."""
    if not (isinstance(call.func, ast.Attribute) and call.func.attr in PATH_COPIES):
        return False
    if not (call.args or call.keywords):
        return False
    root = call.func.value
    while isinstance(root, ast.Attribute):
        root = root.value
    if isinstance(root, ast.Name):
        owner = resolver.scopes[id(root)].owner(root.id)
        module = resolver.name(call.func.value).removeprefix("<local>.")
        if owner is not None and root.id in owner.imports and module and module.islower():
            return False
    return True


def _rewrites_in_place(call: ast.Call) -> bool:
    """Whether a fileinput reader is given an inplace argument that is not a false constant."""
    inplace = _mode_argument(call, 1, "inplace")
    return inplace is not None and not (isinstance(inplace, ast.Constant) and not inplace.value)


def _call_writes(call: ast.Call, resolver: CallableResolver, bindings: dict[str, set[str] | None]) -> str | None:
    """The token naming the write a call makes, or None when it makes none."""
    target = resolver.name(call.func)
    if target in FILESYSTEM_WRITES["qualified"]:
        return target
    if target in METHOD_NAMERS:
        return _named_method_writes(call, target)
    if target == BASIC_CONFIG:
        return target if any(keyword.arg in {"filename", None} for keyword in call.keywords) else None
    if target in IN_PLACE_READERS:
        return target if _rewrites_in_place(call) else None
    if target == "os.open":
        return target if _os_open_writes(call, resolver) else None
    if target in PLAIN_FILE_OPENERS:
        return "open" if _writes_with_mode(_mode_argument(call, 1), bindings) else None
    if opener := MODE_OPENERS.get(target):
        mode = _mode_argument(call, opener.position, opener.keyword)
        writes = opener.writes_by_default if mode is None else _writes_with_mode(mode, bindings, opener.writes)
        return target if writes else None
    if isinstance(call.func, ast.Attribute):
        if call.func.attr in FILESYSTEM_WRITES["method"] or _replaces_a_path(call) or _path_copies(call, resolver):
            return call.func.attr
        if call.func.attr == "open" and _writes_with_mode(_mode_argument(call, 0), bindings):
            return "open"
    return None


# The method names a write callable passed as a value may have besides the write methods: a Path's open() and
# replace(), which a call tells from a read or a str.replace by its arguments, and a value reference has none.
REFERENCED_METHODS = FILESYSTEM_WRITES["method"] | {"open", "replace"}
# Path.copy and Path.move passed as values, which a reference names only through the class.
REFERENCED_PATH_COPIES = frozenset({"pathlib.Path.copy", "pathlib.Path.move"})
# The callables that make a callable of a method or an attribute named by a string: methodcaller("write_text", text)
# calls path.write_text(text) on the path it is given, and attrgetter("unlink") returns path.unlink.
METHOD_NAMERS = frozenset({"operator.methodcaller", "operator.attrgetter"})
WRITE_CALLABLES = FILESYSTEM_WRITES["qualified"] | MODE_OPENERS.keys() | IN_PLACE_READERS | {"os.open", BASIC_CONFIG}
# The modules that hold a write callable, each of them with every package above it: a module passed as a value, as in
# self.fs = shutil, is called through an attribute the policy cannot follow. A class, named in CapWords, as
# tarfile.TarFile is, is not a module; pathlib is left out, since a Path writes only through the methods the policy
# reads on any receiver.
WRITING_MODULES = frozenset(
    prefix
    for name in WRITE_CALLABLES | PLAIN_FILE_OPENERS
    for prefix in (".".join(name.split(".")[:end]) for end in range(1, name.count(".") + 1))
    if prefix.islower()
)


def _named_method_writes(call: ast.Call, maker: str) -> str | None:
    """The token naming the write a methodcaller or an attrgetter makes: the write method a literal names, or the
    maker itself when a name is not a literal. methodcaller names one method, and a copy() or move() only with the
    target a Path's takes; attrgetter names one attribute or more, any of them dotted."""
    names = call.args[:1] if maker == "operator.methodcaller" else call.args
    methods = REFERENCED_METHODS | (PATH_COPIES if len(call.args) > 1 and maker == "operator.methodcaller" else set())
    for name in names:
        literal = string_literal(name)
        if literal is None:
            return maker
        if literal.rsplit(".", 1)[-1] in methods:
            return literal.rsplit(".", 1)[-1]
    return None


def _reference_writes(node: ast.expr, resolver: CallableResolver) -> str | None:
    """The token naming the write a callable may make when it is passed as a value rather than called, such as
    map(Path.write_text, ...) or a callback=shutil.rmtree, or None when it names no write. Whoever calls it chooses
    its arguments, so a callable that writes with some mode or flag counts, and so does a module that holds one."""
    target = resolver.name(node)
    if target in PLAIN_FILE_OPENERS:
        return "open"
    if target in WRITE_CALLABLES | METHOD_NAMERS | WRITING_MODULES:
        return target
    if target in REFERENCED_PATH_COPIES:
        return target.rsplit(".", 1)[-1]
    if isinstance(node, ast.Attribute) and node.attr in REFERENCED_METHODS:
        return node.attr
    return None


def _lookup_names(function: ast.expr, resolver: CallableResolver) -> list[str]:
    """The qualified name a callable stands for, read through the resolver or, failing it, through _literal_callee, as
    getattr(builtins, "getattr") stands for getattr."""
    name = resolver.name(function)
    if not name and (named := _literal_callee(function, resolver)) is not None:
        name = resolver.name(named)
    return [name] if name else []


def _literal_attribute_owners(
    node: ast.expr, resolver: CallableResolver, *, tests: bool = False
) -> list[tuple[ast.expr, str, bool]]:
    """Each owner a lookup literal_lookups reads reads an attribute of by a literal name, with that name and whether
    the lookup's value is the attribute itself, as getattr(shutil, "rmtree"), vars(shutil)["rmtree"], and
    operator.attrgetter("rmtree")(shutil) read shutil.rmtree; with `tests`, a hasattr test's too. An attrgetter's
    dotted name is a path through more than one attribute."""
    return [
        (lookup.receiver, literal, lookup.alone)
        for lookup, literal in literal_lookups(node, lambda function: _lookup_names(function, resolver), tests=tests)
    ]


def _literal_callee(node: ast.expr, resolver: CallableResolver) -> ast.expr | None:
    """A callable read as the dotted name it names by a literal: a lookup literal_lookups reads, as getattr(owner,
    "name"), vars(owner)["name"], owner.__dict__["name"], or operator.attrgetter("name")(owner), as owner.name, and
    importlib.import_module("name"), __import__("name"), and sys.modules["name"] as the module, each
    also as the receiver of an attribute, as in importlib.import_module("shutil").rmtree, and each also when a literal
    lookup gives the loader, as in getattr(importlib, "import_module")("shutil"); None for any other expression. Each
    node it builds takes the scope of the expression it stands for, so the resolver reads it as it reads that
    expression."""
    scope = resolver.scopes[id(node)]

    def built(new: ast.expr) -> ast.expr:
        resolver.scopes[id(new)] = scope
        return ast.copy_location(new, node)

    def attribute_of(owner: ast.expr, attribute: str) -> ast.expr:
        read = _literal_callee(owner, resolver) or owner
        for part in attribute.split("."):
            read = built(ast.Attribute(value=read, attr=part, ctx=ast.Load()))
        return read

    def module_named(module: str) -> ast.expr:
        parts = module.split(".")
        name: ast.expr = built(ast.Name(id=parts[0], ctx=ast.Load()))
        for part in parts[1:]:
            name = built(ast.Attribute(value=name, attr=part, ctx=ast.Load()))
        return name

    if isinstance(node, ast.Attribute):
        receiver = _literal_callee(node.value, resolver)
        return built(ast.Attribute(value=receiver, attr=node.attr, ctx=ast.Load())) if receiver is not None else None
    if attribute_lookups(node, lambda function: _lookup_names(function, resolver)):
        reads = _literal_attribute_owners(node, resolver)
        if len(reads) == 1 and reads[0][2]:
            return attribute_of(reads[0][0], reads[0][1])
        return None
    if isinstance(node, ast.Subscript):
        looked_up = module_lookup(node, resolver)
        return module_named(looked_up) if looked_up and looked_up != COMPUTED_NAME else None
    if not isinstance(node, ast.Call):
        return None
    loader = next(iter(_lookup_names(node.func, resolver)), "")
    module = string_literal(call_argument(node, 0, "name")) if loader in MODULE_LOADERS else None
    if not module:
        return None
    # __import__ returns the top package of a dotted name; import_module returns the module itself.
    return module_named(module if loader.endswith("import_module") else module.partition(".")[0])


def _unread_lookup(node: ast.expr, resolver: CallableResolver) -> str | None:
    """What a callable reaches by a lookup _literal_callee cannot read, described for a report: a subscript, as in
    handlers[kind] or shutil.__dict__[name], or a module named by anything but one string literal, as in
    importlib.import_module(name) or sys.modules[name], each also as the receiver of an attribute; None for any other
    expression, which the resolver reads or reports itself."""
    root = node
    while isinstance(root, ast.Attribute):
        root = root.value
    if _literal_callee(node, resolver) is not None:
        return None
    if module_lookup(root, resolver) == COMPUTED_NAME:
        return f"the module {ast.unparse(root)} names"
    return f"the callable {ast.unparse(node)} looks up" if isinstance(node, ast.Subscript) else None


def _callable_references(tree: ast.Module, resolver: CallableResolver) -> set[int]:
    """The ids of the names, attributes, subscripts, and calls a module reads as values: neither a call's callable,
    which _call_writes reads, nor an attribute's receiver, nor a name or an attribute an alias is bound to, which the
    resolver follows to the calls it makes, nor the owner a lookup literal_lookups reads, a hasattr test among them,
    reads by a literal name, as shutil in vars(shutil)["rmtree"]. A call or a
    subscript bound to a name is read here, as in rm = getattr(shutil, "rmtree") or fs = sys.modules["shutil"], since
    the resolver does not follow it."""
    excluded = {
        id(value)
        for scope in resolver.scopes.values()
        for values in scope.bindings.values()
        for value in values
        if isinstance(value, (ast.Name, ast.Attribute))
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            excluded.add(id(node.func))
        elif isinstance(node, ast.Attribute):
            excluded.add(id(node.value))
        if isinstance(node, ast.Call | ast.Subscript):
            excluded |= {id(owner) for owner, _, _ in _literal_attribute_owners(node, resolver, tests=True)}
    return {
        id(node)
        for node in ast.walk(tree)
        if (
            isinstance(node, ast.Call)
            or (isinstance(node, (ast.Name, ast.Attribute, ast.Subscript)) and isinstance(node.ctx, ast.Load))
        )
        and id(node) not in excluded
    }


def write_nodes(tree: ast.Module, resolver: CallableResolver | None = None) -> list[tuple[ast.stmt | ast.expr, str]]:
    """The imports, calls, and callables passed as values through which a module's code writes to the filesystem,
    with each one's token, ignoring test cases. A callable the resolver cannot name is read through _literal_callee."""
    resolver = resolver or CallableResolver(tree)
    bindings = _string_bindings(tree)
    references = _callable_references(tree, resolver)
    found: list[tuple[ast.stmt | ast.expr, str]] = []

    def read(node: ast.expr) -> ast.expr:
        return node if resolver.name(node) else (_literal_callee(node, resolver) or node)

    def visit(node: ast.AST) -> None:
        if _is_test_case(node):
            return
        if isinstance(node, ast.ImportFrom):
            found.extend(
                (node, f"{node.module}.{alias.name}")
                for alias in node.names
                if f"{node.module}.{alias.name}" in FILESYSTEM_WRITES["qualified"]
            )
        elif isinstance(node, ast.Call) and not resolver.unresolved(node):
            function = read(resolver.function(node))
            call = ast.copy_location(ast.Call(func=function, args=node.args, keywords=node.keywords), node)
            if token := _call_writes(call, resolver, bindings):
                found.append((call, token))
        if isinstance(node, (ast.Name, ast.Attribute, ast.Subscript, ast.Call)) and id(node) in references:
            value = read(node)
            if token := _reference_writes(value, resolver):
                found.append((value, token))
        for child in ast.iter_child_nodes(node):
            visit(child)

    visit(tree)
    return found


def _returned_callee_problems(name: str, tree: ast.Module, resolver: CallableResolver, skipped: set[int]) -> list[str]:
    """Report each call of a callable another call returns that _literal_callee cannot read, as in factory()(path)
    or operator.methodcaller("unlink")(path), and each call of a callable reached by a lookup it cannot read, as
    _unread_lookup describes: the policy cannot tell what it calls, so it is never guessed. A getter's application,
    as operator.attrgetter("rmtree")(shutil), is a lookup by name rather than a call of what a call returns: a call of
    what it reads is read where it is called. A methodcaller's application calls the method it looks up, so it is
    such a call."""
    problems: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or id(node) in skipped:
            continue
        lookups = attribute_lookups(node, lambda function: _lookup_names(function, resolver))
        if lookups and not any(lookup.called for lookup in lookups):
            continue
        if isinstance(node.func, ast.Call):
            if _literal_callee(node.func, resolver) is None:
                problems.append(
                    f"{name}:{node.lineno} cannot resolve the callable {ast.unparse(node.func)} returns; "
                    "call a known callable instead"
                )
        elif (lookup := _unread_lookup(node.func, resolver)) is not None:
            problems.append(f"{name}:{node.lineno} cannot resolve {lookup}; call a known callable instead")
    return problems


def _filesystem_writes(tree: ast.Module) -> list[tuple[int, str]]:
    """The filesystem writes a module's code makes, as (line, token), ignoring test cases."""
    return [(node.lineno, token) for node, token in write_nodes(tree)]


TEMPORARY_DIRECTORY_CALL = "tempfile.mkdtemp"
# The calls whose one argument and result name the same path, resolved through the module's imports.
PATH_KEEPING_CALLS = frozenset({"pathlib.Path", "os.fspath", "str"})


# The tempfile keywords joined to the name of what it makes, which a path separator would carry out of the system
# temporary directory, as in prefix="../escape-".
NAME_PARTS = frozenset({"prefix", "suffix"})
PATH_SEPARATORS = ("/", "\\")


def _separator_free(value: ast.expr) -> bool:
    """Whether a prefix or suffix is None or a literal that holds no path separator."""
    if not isinstance(value, ast.Constant):
        return False
    if isinstance(value.value, str):
        return not any(separator in value.value for separator in PATH_SEPARATORS)
    if isinstance(value.value, bytes):
        return not any(separator.encode() in value.value for separator in PATH_SEPARATORS)
    return value.value is None


# The call that names the system temporary directory, judged first by ejryan89-skill-core so no other account can swap
# a folder made in it, which a tempfile call may take as its dir.
CHECKED_TEMPORARY_DIRECTORY = "private_folder.temporary_directory"


def _names_the_temporary_directory(keyword: ast.keyword, aliases: dict[str, str]) -> bool:
    """Whether a tempfile call's keyword is no dir, or a dir that is CHECKED_TEMPORARY_DIRECTORY called with nothing,
    reached through a name the module binds, so a module that never imports it does not pass by spelling its name."""
    if keyword.arg != "dir":
        return keyword.arg is not None
    value = keyword.value
    if not isinstance(value, ast.Call) or value.args or value.keywords:
        return False
    root = value.func
    while isinstance(root, ast.Attribute):
        root = root.value
    return (
        isinstance(root, ast.Name)
        and root.id in aliases
        and qualified_name(value.func, aliases) == CHECKED_TEMPORARY_DIRECTORY
    )


def _in_the_temporary_directory(call: ast.Call, aliases: dict[str, str]) -> bool:
    """Whether a tempfile call takes keyword arguments only, its dir none or the system temporary directory as
    CHECKED_TEMPORARY_DIRECTORY gives it, and a prefix or suffix only as a literal free of path separators, so it
    writes under the system temporary directory. A positional argument may be dir, so none is accepted."""
    return qualified_name(call.func, aliases).startswith("tempfile.") and (
        not call.args
        and all(_names_the_temporary_directory(keyword, aliases) for keyword in call.keywords)
        and all(_separator_free(keyword.value) for keyword in call.keywords if keyword.arg in NAME_PARTS)
    )


def _bound_names(node: ast.AST) -> list[str]:
    """The names node binds: a name stored to by any assignment, loop, with, assignment expression, or type statement,
    a parameter, a type parameter, a caught exception, an import, a function or class, or a pattern's capture."""
    if isinstance(node, TYPE_PARAMETERS):
        return [node.name]
    if isinstance(node, ast.Name):
        return [node.id] if isinstance(node.ctx, ast.Store) else []
    if isinstance(node, ast.arg):
        return [node.arg]
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return [alias.asname or alias.name.split(".")[0] for alias in node.names]
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return [node.name]
    if isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)):
        return [node.name] if node.name else []
    if isinstance(node, ast.MatchMapping):
        return [node.rest] if node.rest else []
    return []


def _temporary_directory_names(tree: ast.Module, resolver: CallableResolver) -> set[str]:
    """The names a module binds only to a directory tempfile.mkdtemp created under the system temporary directory,
    directly or through calls that keep the path, such as Path(...), and never by any other binding _bound_names reads,
    such as a parameter, a type parameter, a loop or with target, a caught exception, an import, a definition, a type
    statement, or a pattern's capture. Any other call around it, such as a function of the module's own, may return
    another path."""
    assigned = {
        id(target): node.value
        for node in ast.walk(tree)
        if isinstance(node, (ast.Assign, ast.AnnAssign))
        for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
        if isinstance(target, ast.Name)
    }
    values: dict[str, list[ast.expr | None]] = {}
    for node in ast.walk(tree):
        for name in _bound_names(node):
            values.setdefault(name, []).append(assigned.get(id(node)))

    def created(value: ast.expr | None) -> bool:
        if not isinstance(value, ast.Call):
            return False
        if resolver.name(value.func) == TEMPORARY_DIRECTORY_CALL:
            return _in_the_temporary_directory(value, resolver.aliases(value.func))
        return (
            resolver.name(value.func) in PATH_KEEPING_CALLS
            and len(value.args) == 1
            and not value.keywords
            and created(value.args[0])
        )

    return {name for name, bound in values.items() if all(created(value) for value in bound)}


# The path methods that take a second path, where the call writes besides its receiver.
TWO_PATH_METHODS = frozenset({"rename", "replace", "symlink_to", "hardlink_to"})


# The writes that name where they land in one argument, by its position, or None when only a keyword gives it, and
# the keywords that may give it: open() and os.open() write to their file, which codecs.open names filename, and
# os.open() also relative to its dir_fd; an archive, compressed file, or database opener to its file; unpack_archive to
# its extract_dir; make_archive to its base_name; a logging handler and basicConfig to their filename; fileinput to its
# files; and urlretrieve to its filename.
NAMED_DESTINATIONS: dict[str, tuple[int | None, frozenset[str]]] = {
    "os.open": (0, frozenset({"path", "dir_fd"})),
    **{name: (0, frozenset({"file", "filename"})) for name in PLAIN_FILE_OPENERS},
    **{name: (0, opener.files) for name, opener in MODE_OPENERS.items()},
    "shutil.unpack_archive": (1, frozenset({"extract_dir"})),
    "shutil.make_archive": (0, frozenset({"base_name"})),
    **dict.fromkeys(LOGGING_FILE_HANDLERS, (0, frozenset({"filename"}))),
    BASIC_CONFIG: (None, frozenset({"filename"})),
    **dict.fromkeys(IN_PLACE_READERS, (0, frozenset({"files"}))),
    "urllib.request.urlretrieve": (1, frozenset({"filename"})),
}
# The archive methods that write to their path argument, never to their receiver, which is the archive they read.
METHOD_DESTINATIONS: dict[str, tuple[int, frozenset[str]]] = {
    "extractall": (0, frozenset({"path"})),
    "extract": (1, frozenset({"path"})),
}


def write_destinations(call: ast.Call, aliases: dict[str, str]) -> list[ast.expr]:
    """The arguments that may name where a write lands. A write in NAMED_DESTINATIONS or METHOD_DESTINATIONS lands at
    the argument it names; a path method writes to its receiver and, for a rename or a link, to its target; any other
    function may write to every argument but a constant that is not a string, such as a mode or a flag."""
    target = qualified_name(call.func, aliases)
    if target in NAMED_DESTINATIONS:
        return call_arguments(call, *NAMED_DESTINATIONS[target])
    if isinstance(call.func, ast.Attribute) and call.func.attr in METHOD_DESTINATIONS:
        return call_arguments(call, *METHOD_DESTINATIONS[call.func.attr])
    if target not in FILESYSTEM_WRITES["qualified"] and isinstance(call.func, ast.Attribute):
        second = [*call.args, *call_arguments(call, None, {"target"})] if call.func.attr in TWO_PATH_METHODS else []
        return [call.func.value, *second]
    arguments = [*call.args, *(keyword.value for keyword in call.keywords)]
    return [
        argument
        for argument in arguments
        if not (isinstance(argument, ast.Constant) and not isinstance(argument.value, str))
    ]


def _temporary_write_problems(name: str, tree: ast.Module, allowed: dict[str, str]) -> list[str]:
    """Report each call an allowance sanctions that may write outside the system temporary directory: a tempfile call
    that is not keyword-only without dir, or any other write with a destination argument that is not a name bound only
    to a directory tempfile.mkdtemp created there. A destination built from such a name, unpacked, or held in anything
    else may be anywhere, and so may a sanctioned callable passed as a value, whose caller chooses its arguments."""
    resolver = CallableResolver(tree)
    directories = _temporary_directory_names(tree, resolver)
    problems: list[str] = []
    for node, token in write_nodes(tree, resolver):
        if isinstance(node, ast.ImportFrom) or token not in allowed:
            continue
        if not isinstance(node, ast.Call):
            problems.append(
                f"{name}:{node.lineno} {FSOPS_ALLOWANCE} allows {token} only under the system temporary directory, "
                "and a callable passed as a value may write anywhere"
            )
            continue
        aliases = resolver.aliases(node.func)
        if token.startswith("tempfile."):
            temporary = _in_the_temporary_directory(node, aliases)
        else:
            destinations = write_destinations(node, aliases)
            temporary = bool(destinations) and all(
                isinstance(destination, ast.Name) and destination.id in directories for destination in destinations
            )
        if not temporary:
            problems.append(
                f"{name}:{node.lineno} {FSOPS_ALLOWANCE} allows {token} only under the system temporary directory, "
                "and this call may write elsewhere"
            )
    return problems


def filesystem_write_problems(root: Path) -> list[str]:
    """Report filesystem writes in the deployer outside deployer/fsops.py, allowances no longer needed, and allowed
    writes that may land outside the system temporary directory."""
    found: set[tuple[str, int, str]] = set()
    problems: list[str] = []
    ordered = [path for path in deployer_files(root) if path != root / "deployer" / "fsops.py"]
    if not ordered:
        return [nothing_read("module this policy reads", "filesystem write")]
    for _, name, tree in python_trees(ordered, root, problems):
        allowed = module_allowance(tree, FSOPS_ALLOWANCE)
        if allowed is None:
            problems.append(f"{name}: {FSOPS_ALLOWANCE} must map each token to the reason it is allowed")
            allowed = {}
        writes = _filesystem_writes(tree)
        found |= {(name, line, token) for line, token in writes if token not in allowed}
        problems += [
            f"{name}: {FSOPS_ALLOWANCE} allows {token}, which it no longer names"
            for token in sorted(set(allowed) - {token for _, token in writes})
        ]
        problems += _temporary_write_problems(name, tree, allowed)
        skipped = {id(child) for node in ast.walk(tree) if _is_test_case(node) for child in ast.walk(node)}
        resolver = CallableResolver(tree)
        problems += resolver.problems(name, skipped) + _returned_callee_problems(name, tree, resolver, skipped)
    return [
        f"{name}:{line} writes with {token}; route it through deployer/fsops.py" for name, line, token in sorted(found)
    ] + problems


# The .NET skills promise to read only inside the tree they examine, audit-skill reads the skill folder it audits
# through a reader bound to that folder, and review-document reads the document it reviews, the checkout around it,
# and the working directory resolve searches through readers bound to the document's folder, that checkout, and that
# directory, audit-ai-config reads the repository it audits through a reader bound to it, curate-agent-memory the
# memory store and the repository through a reader bound to each, and
# review-insights a guidance file's working-tree copy through a reader bound to the configured checkout, the places
# outside each stated in TREE_READ_ALLOWED. Each keeps it through ejryan89-skill-core's
# tree_reader, a reader bound to that tree which judges each path by its text and its links before touching it. Every
# stat, open, read, listing, and walk of a path in the scripts of a skill TREE_READ_SKILLS names goes through it: a
# direct read there, or a read through a function that reads a path, of ejryan89-skill-core or of a sibling skill's
# scripts a policed module puts on sys.path, as through sibling_scripts, which core_reads derives from those modules'
# own reads, transitively, is refused, and one that must stay, such as of a file the skill itself wrote under the
# temporary directory or of the root a user names before any tree is bound, states why beside the code in a
# module-level TREE_READ_ALLOWED = {scope: reason}. A sanctioned function, class, or method that a scope of its module
# or of another module of its scripts folder calls, or passes as a value, names each such caller, so a new caller
# cannot hand it a path of the tree unseen: TREE_READ_ALLOWED = {scope: (reason, (caller, ...))}, a caller in the same
# module by its scope, as outside_lines or resolve.wanted, and one in another by its module and scope, as
# csharp_layout:main; a call from a scope the entry does not name is refused, and so is a named caller that no longer
# calls it. A scope nested in the sanctioned one is part of it, and a method called on self or cls is the enclosing
# class's. A module-level statement that assigns no one name has no scope an entry can name, so <module> is refused as
# an entry or a caller: move the read or the call into a function or a named assignment. The suites under a skill's
# scripts are not read. A call is read through the module's imports, and a callable passed as a value counts as a call
# of it. A path method is read on any receiver that is not an imported module, since a reader cannot tell a path from
# another value; the ones that take no positional argument count only when given none, so a method of another object
# sharing the name and taking one, such as an evaluation's exists(text), does not, none counts on Path(__file__), the
# script's own file, and none on self or cls naming a method the enclosing class defines, as an evaluation's own walk.
# A skill TREE_READ_SKILLS names whose scripts folder holds no script to read is a problem, and so is a sibling's
# scripts folder a policed module loads, so a renamed or emptied folder is never read as conforming. Stated limits:
# Path.group, which a regular expression's match shares by name, so it is not read; a read reached by a name computed at
# run time, as getattr(path, name); a path method a module's own function wraps under another name; a path method called
# unbound on its class with the path as its argument, as Path.exists(path); a call in a module that imports both os and
# os.path, which the shared resolver leaves unnamed; a module read DIRECT_TREE_READS does not list, such as
# zipfile.is_zipfile, zipfile.Path, shutil.disk_usage, shutil.unpack_archive, or os.pathconf; a module reached through
# importlib.import_module or __import__, even with a literal name; a read in a method of an ejryan89-skill-core or
# sibling class, reached through an instance or its class, as Store.static(path), which names no function core_reads
# derives; a core or sibling reader reached through another module that imports it, as tree_reader.read_bounded,
# dotnet_solution.path_key, or tree_reader.file_presence.is_present, which core_reads names only by the module that
# defines it; a sibling's scripts put on sys.path by a sibling_scripts call given anything but a literal skill name,
# which no sibling folder is derived from; a TREE_JUDGES function called with a tree other than the one the skill
# examines; a sanctioned method reached through an instance, as pairs.read(path), passed as a value through one, self
# included, as map(self.peek, paths) or f = self.peek, or inherited and called from a subclass, which names no class, so
# that caller is not read; a sanctioned named assignment holding a callable, a sanctioned nested function its parent
# returns, and a sanctioned __init__, __post_init__, or property, whose callers are not read; a named caller that hands
# a sanctioned function a path its own caller gave it, since only the direct caller is named; and a core or sibling
# function defined inside a module-level if or try, which core_reads never derives.
TREE_READ_SKILLS = (
    "skills/dotnet-format/scripts",
    "skills/dotnet-dependencies/scripts",
    "skills/audit-skill/scripts",
    "skills/review-document/scripts",
    "skills/audit-ai-config/scripts",
    "skills/curate-agent-memory/scripts",
    "skills/review-insights/scripts",
)
TREE_READ_ALLOWANCE = "TREE_READ_ALLOWED"
# What the resolver names a name the module binds to anything but an import, such as a parameter.
LOCAL_NAME = "<local>"
# The module functions that read a path directly: the presence functions and globs python_checks reads, the walks, the
# plain opens call_tables lists, os.open and the other opens that take a path, the compressed and archive files, the
# stats, listings, and link reads, and the copies, comparisons, and line caches that read a file by its path.
DIRECT_TREE_READS = (
    PRESENCE_FUNCTIONS
    | GLOB_FUNCTIONS
    | MODULE_WALKS - {"ast.walk"}
    | PLAIN_FILE_OPENERS
    | {"os.open", "io.FileIO"}
    | {name for name in OTHER_OPENS if name != "webbrowser.open"}
    | {name for name in TEXT_OPENERS if name.split(".")[0] in {"gzip", "bz2", "lzma"}}
    | {"gzip.GzipFile", "bz2.BZ2File", "lzma.LZMAFile", "zipfile.ZipFile"}
    | {f"os.{name}" for name in ("stat", "lstat", "scandir", "listdir", "readlink", "statvfs")}
    | {f"shutil.{name}" for name in ("copy", "copy2", "copyfile", "copytree", "copymode", "copystat", "move")}
    | {f"filecmp.{name}" for name in ("cmp", "cmpfiles", "dircmp")}
    | {f"linecache.{name}" for name in ("getline", "getlines", "updatecache", "checkcache")}
    | {
        f"{module}.{name}"
        for module in PATH_MODULES
        for name in ("islink", "isjunction", "getsize", "getmtime", "getatime", "getctime", "realpath", "samefile")
    }
)
# The module of the reader itself, the route the scripts take, which core_reads does not derive; the core modules are
# read from SKILL_CORE_SCRIPTS.
TREE_READER_MODULE = "tree_reader"
# The ejryan89-skill-core functions that read only to judge a path against the tree they are given, which the reader is
# built on, so a call of one is no read and a function calling one reads nothing by it.
TREE_JUDGES: dict[str, str] = {
    "folder_walk.followed_inside": (
        "follows a path's links inside the tree it is given, from each name's own metadata and each link's text"
    ),
    "folder_walk.outside_link_refusal": "followed_inside's refusal",
    "folder_walk.names_below": "the names a path holds below the tree, compared by within",
    "folder_walk.leaves": "outside_link_refusal of a listed entry, from the entry's own metadata",
    "file_presence.untracked_sidecars": (
        "judges the names git lists as untracked in the checkout it is given: lists each one's folder, which git "
        "reached as a folder of the checkout, and opens only an entry named ._<name> or .DS_Store that is a regular "
        "file by its own metadata, never a link, to read its header"
    ),
    "path_containment.within": (
        "compares a path with its tree, asking only the tree's own folders and those above them how they compare "
        "names, the reader's stated limit"
    ),
    "path_containment.relative_within": "within's comparison, giving the part below the tree",
    "dotnet_solution.refusal": "within and the path's own text",
    "dotnet_solution.entry_key": "keys a path by same_path only once refusal and outside_link_refusal keep it inside",
    "dotnet_solution.project_keys": "entry_key of each entry a solution's text lists",
}
# The ejryan89-skill-core functions, and those of a sibling skill's scripts a policed module loads, that read only a
# place other than a tree a skill examines, so a call of one is no tree read and a function calling one reads no tree
# by it.
OTHER_PLACE_READS: dict[str, str] = {
    "executable_locator.find_program": "looks a program up on the search path",
    "executable_locator.located_command": "find_program's lookup of the command's program",
    "private_folder.temporary_directory": "judges the system temporary directory a skill keeps its own files in",
    "atomic_file.replace_bytes": "reads the metadata of the file a skill replaces, which the skill judged first",
    "atomic_file.replace_text": "replace_bytes of encoded text",
    "working_tree_changes._copy_index": "copies the index git names for a checkout, in its git directory",
    "github_client.subprocess_runner": "starts gh in a folder the caller names",
    "skill_roots.skills_directory_holding": "finds the skills directory holding a path, to refuse writing inside it",
    "skill_roots.sibling_scripts": (
        "finds the scripts folder of the sibling skill it names, beside ejryan89-skill-core in the skills folder, and "
        "the plugin holding them when it is missing"
    ),
    "review_documents.extract": (
        "extracts a document's text from its bytes, already read: a package it opens in memory, or a PDF it copies "
        "for pdftotext into a folder of its own under the private temporary directory; it is given no path"
    ),
}


# The path methods that read the path they are called on, counted on any receiver: the ones call_tables names that read,
# with the presence tests and globs python_checks reads. Those that take no positional argument on a path count only
# when given none.
TREE_READ_METHODS = frozenset({"read_text", "open"} & TEXT_METHODS.keys()) | GLOB_METHODS | {"walk", "samefile"}
BARE_TREE_READ_METHODS = PRESENCE_PREDICATES | frozenset(
    {"read_bytes", "stat", "lstat", "is_symlink", "is_junction", "iterdir", "readlink", "owner", "resolve"}
)


def _receiver_is_module(node: ast.Attribute, resolver: CallableResolver) -> bool:
    """Whether a method call's receiver is a name the module imports, as ast in ast.walk, rather than a value."""
    root = node.value
    while isinstance(root, ast.Attribute):
        root = root.value
    bound = resolver.aliases(root).get(root.id, "") if isinstance(root, ast.Name) else ""
    return bool(bound) and not bound.startswith(LOCAL_NAME)


def _own_methods(tree: ast.Module) -> dict[str, frozenset[str]]:
    """The methods each module-level class defines, by the class's name."""
    return {
        node.name: frozenset(
            child.name for child in node.body if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
        )
        for node in tree.body
        if isinstance(node, ast.ClassDef)
    }


def _calls_own_method(node: ast.Call, scope: str, methods: dict[str, frozenset[str]]) -> bool:
    """Whether a call is a method the enclosing class defines, called on self or cls, as an evaluation's own walk."""
    function = node.func
    return (
        isinstance(function, ast.Attribute)
        and isinstance(function.value, ast.Name)
        and function.value.id in {"self", "cls"}
        and function.attr in methods.get(scope.split(".")[0], frozenset())
    )


def _of_this_script(node: ast.Attribute, resolver: CallableResolver) -> bool:
    """Whether a method is called on `Path(__file__)`, the script's own file, as the statement putting its sibling
    scripts on sys.path resolves it: no path of the tree."""
    receiver = node.value
    return (
        isinstance(receiver, ast.Call)
        and resolver.name(receiver.func) in {"Path", "pathlib.Path"}
        and [ast.unparse(argument) for argument in receiver.args] == ["__file__"]
    )


def _direct_tree_read(node: ast.AST, resolver: CallableResolver, references: set[int]) -> str | None:
    """The direct read a call, or a callable passed as a value, makes of a path, or None."""
    if isinstance(node, ast.Call):
        name = resolver.name(resolver.function(node))
        if name in DIRECT_TREE_READS:
            return name
        function = node.func
        if (
            isinstance(function, ast.Attribute)
            and not _receiver_is_module(function, resolver)
            and not _of_this_script(function, resolver)
            and (function.attr in TREE_READ_METHODS or (function.attr in BARE_TREE_READ_METHODS and not node.args))
        ):
            return f"Path.{function.attr}"
        return None
    if id(node) in references and isinstance(node, (ast.Name, ast.Attribute)):
        name = resolver.name(node)
        if name in DIRECT_TREE_READS:
            return name
        if (
            isinstance(node, ast.Attribute)
            and name.rsplit(".", 1)[0] in {"Path", "pathlib.Path"}
            and node.attr in TREE_READ_METHODS | BARE_TREE_READ_METHODS
        ):
            return f"Path.{node.attr}"
    return None


def _called_name(node: ast.AST, resolver: CallableResolver, references: set[int]) -> str:
    """The name a call calls, or a callable passed as a value names, through the module's imports, or empty."""
    if isinstance(node, ast.Call):
        return resolver.name(resolver.function(node))
    if id(node) in references and isinstance(node, (ast.Name, ast.Attribute)):
        return resolver.name(node)
    return ""


def _tree_read(node: ast.AST, resolver: CallableResolver, references: set[int], helpers: frozenset[str]) -> str | None:
    """The read a call, or a callable passed as a value, makes of a path outside the tree reader, or None: a direct
    read, or an ejryan89-skill-core function `helpers` names as reading one."""
    if (read := _direct_tree_read(node, resolver, references)) is not None:
        return read
    name = _called_name(node, resolver, references)
    return name if name in helpers else None


def _derived_paths(core: Path, siblings: tuple[Path, ...]) -> list[tuple[Path, Path]]:
    """Each module core_reads derives from, with its folder: the ejryan89-skill-core modules in `core` but the tree
    reader's, and the modules of each sibling skill's scripts folder in `siblings`, suites aside."""
    return [
        (folder, path)
        for folder in (core, *siblings)
        for path in file_presence.matching(folder, "*.py")
        if not is_suite_name(path.name) and not (folder == core and path.stem == TREE_READER_MODULE)
    ]


@functools.cache
def core_reads(core: Path, siblings: tuple[Path, ...] = ()) -> frozenset[str]:
    """Each module-level function of the ejryan89-skill-core modules in `core`, but the tree reader's, and of the
    sibling skills' scripts folders in `siblings`, that reads a path, as `<module>.<function>`: one that makes a direct
    read, or calls, or passes as a value, a function that does, through its module's imports, transitively, across
    every folder. A judge (TREE_JUDGES) and a read of another place (OTHER_PLACE_READS) neither count nor carry. A
    method of a class is not followed, since a call through an instance names no class."""
    exempt = TREE_JUDGES.keys() | OTHER_PLACE_READS.keys()
    reading: set[str] = set()
    calls: dict[str, set[str]] = {}
    for folder, path in _derived_paths(core, siblings):
        for _, _, tree in python_trees([path], folder, []):
            module = path.stem
            resolver = CallableResolver(tree)
            references = _value_references(tree)
            functions = {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
            for node, scope in scoped_nodes(tree.body):
                key = f"{module}.{scope.split('.')[0]}"
                if scope.split(".")[0] not in functions or key in exempt:
                    continue
                if _direct_tree_read(node, resolver, references) is not None:
                    reading.add(key)
                name = _called_name(node, resolver, references)
                if name.startswith(f"{LOCAL_NAME}."):
                    name = f"{module}.{name.split('.')[1]}"
                if name:
                    calls.setdefault(key, set()).add(name)
    while added := {key for key, called in calls.items() if key not in reading and called & reading}:
        reading |= added
    return frozenset(reading)


def core_table_problems(core: Path, siblings: tuple[Path, ...] = ()) -> list[str]:
    """Each TREE_JUDGES or OTHER_PLACE_READS entry naming a function neither the ejryan89-skill-core modules in `core`
    nor the sibling skills' scripts in `siblings` define, so a renamed function is never left exempt by its old
    name. A module that cannot be read is named, and none of its entries is."""
    problems: list[str] = []
    unread: set[str] = set()
    defined: set[str] = set()
    paths = [
        (folder, path)
        for folder in (core, *siblings)
        for path in file_presence.matching(folder, "*.py")
        if not is_suite_name(path.name)
    ]
    for folder, path in paths:
        trees = list(python_trees([path], folder.parents[1], problems))
        if not trees:
            unread.add(path.stem)
        for _, _, tree in trees:
            defined |= {
                f"{path.stem}.{node.name}"
                for node in tree.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
    return problems + [
        f"{PLATFORM_POLICY_MODULE}: {table} names {name}, which neither ejryan89-skill-core nor a sibling skill's "
        "scripts a policed module loads define; rename or remove the entry"
        for table, entries in (("TREE_JUDGES", TREE_JUDGES), ("OTHER_PLACE_READS", OTHER_PLACE_READS))
        for name in sorted(entries.keys() - defined)
        if name.partition(".")[0] not in unread
    ]


def sibling_folders(root: Path, trees: list[ast.Module]) -> tuple[Path, ...]:
    """The scripts folder of each sibling skill the modules in `trees` put on sys.path, as scripts_put_on_path reads
    them, and of each sibling those folders' own modules put there in turn, ejryan89-skill-core aside, under `root`."""
    pending = sorted({name for tree in trees for name in scripts_put_on_path(tree)} - {SKILL_CORE})
    found: dict[str, Path] = {}
    while pending:
        name = pending.pop()
        if name in found:
            continue
        found[name] = folder = root / "skills" / name / "scripts"
        paths = [path for path in file_presence.matching(folder, "*.py") if not is_suite_name(path.name)]
        for _, _, tree in python_trees(paths, folder, []):
            pending += [named for named in scripts_put_on_path(tree) if named not in found and named != SKILL_CORE]
    return tuple(found[name] for name in sorted(found))


def _value_references(tree: ast.Module) -> set[int]:
    """The ids of the names and attributes a module reads as values: neither a call's callable nor an attribute's
    receiver."""
    excluded: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            excluded.add(id(node.func))
        elif isinstance(node, ast.Attribute):
            excluded.add(id(node.value))
    return {
        id(node)
        for node in ast.walk(tree)
        if isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, ast.Load) and id(node) not in excluded
    }


def tree_reads(tree: ast.Module, helpers: frozenset[str] = frozenset()) -> list[tuple[int, str, str]]:
    """Each read a module makes outside the tree reader, as its line, the scope holding it, and the read, the
    ejryan89-skill-core functions `helpers` names counting as reads."""
    resolver = CallableResolver(tree)
    references = _value_references(tree)
    methods = _own_methods(tree)
    found: list[tuple[int, str, str]] = []
    for node, scope in scoped_nodes(tree.body):
        if isinstance(node, ast.ImportFrom | ast.Import):
            continue
        if isinstance(node, ast.Call) and _calls_own_method(node, scope, methods):
            continue
        if (read := _tree_read(node, resolver, references, helpers)) is not None:
            found.append((getattr(node, "lineno", 0), scope or MODULE_SCOPE, read))
    return found


def _tree_read_scanned_files(root: Path) -> list[Path]:
    """The scripts of each skill TREE_READ_SKILLS names, other than their suites."""
    return [
        path
        for folder in TREE_READ_SKILLS
        for path in file_presence.matching(root / folder, "*.py")
        if not is_suite_name(path.name)
    ]


# Why a skill TREE_READ_SKILLS names is a problem when its scripts folder holds nothing to read.
TREE_READ_SKILLS_PROBLEM = "TREE_READ_SKILLS names it, but it holds no script to read; name the skill's scripts folder"
# Why a sibling skill's scripts folder a policed module loads is a problem when it holds nothing to read: the policy
# derives no reader from it, so a call into it would pass unread.
SIBLING_SCRIPTS_PROBLEM = (
    "a policed module loads it through sibling_scripts, but it holds no script to read, so no reader of it is "
    "derived; name a sibling skill whose scripts are there"
)
# How a caller in another module of the scripts folder is named in a TREE_READ_ALLOWED entry: its module, then its
# scope.
CALLER_MODULE_SEPARATOR = ":"


@dataclass(frozen=True)
class TreeReadSanction:
    """A TREE_READ_ALLOWED entry: why its scope reads outside the tree, and the scopes allowed to call it."""

    reason: str
    callers: frozenset[str]


def _sanction(value: object) -> TreeReadSanction | None:
    """A TREE_READ_ALLOWED entry's value as a sanction: a non-empty reason, or a non-empty reason and a non-empty
    tuple of non-empty caller scopes; None for anything else."""
    reason: object = value
    callers: tuple[object, ...] = ()
    if isinstance(value, tuple):
        if len(value) != 2 or not isinstance(value[1], tuple) or not value[1]:
            return None
        reason, callers = value
    named = [caller for caller in callers if isinstance(caller, str) and caller.strip()]
    if not isinstance(reason, str) or not reason.strip() or len(named) != len(callers):
        return None
    return TreeReadSanction(reason, frozenset(named))


def tree_read_allowance(tree: ast.Module) -> dict[str, TreeReadSanction] | None:
    """A module's TREE_READ_ALLOWED, each entry a non-empty reason or a reason and a non-empty tuple of the scopes
    that call it; empty when the module has none, and None when it holds anything else or is bound in another form."""
    for node in tree.body:
        if TREE_READ_ALLOWANCE not in assigned_names(node):
            continue
        assigned = sole_assignment(node)
        if assigned is None:
            return None
        try:
            allowance = python_reader.literal(assigned[1])
        except python_reader.CONTENT_ERRORS:
            return None
        if not isinstance(allowance, dict):
            return None
        sanctions = {scope: _sanction(value) for scope, value in allowance.items()}
        if not all(isinstance(scope, str) for scope in sanctions):
            return None
        kept = {scope: sanction for scope, sanction in sanctions.items() if sanction is not None}
        return kept if len(kept) == len(sanctions) else None
    return {}


@dataclass(frozen=True)
class PolicedModule:
    """A script the tree read policy reads: its repository path, its module name, its tree, and its allowance, None
    when malformed."""

    name: str
    module: str
    tree: ast.Module
    allowed: dict[str, TreeReadSanction] | None


def _callable_scopes(tree: ast.Module) -> frozenset[str]:
    """The scopes a call can name: each module-level function and class, and each method of a module-level class, as
    `<class>.<method>`."""
    definitions = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    scopes = {node.name for node in tree.body if isinstance(node, definitions)}
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            scopes |= {f"{node.name}.{child.name}" for child in node.body if isinstance(child, definitions)}
    return frozenset(scopes)


def _called_scope(node: ast.AST, scope: str, resolver: CallableResolver, references: set[int]) -> tuple[str, str]:
    """The module and the scope a call, or a callable passed as a value, names: ("", scope) for one of its own module,
    a method on self or cls naming the enclosing class's, (module, scope) for one it imports, and ("", "") for none."""
    if isinstance(node, ast.Call):
        function = node.func
        if (
            isinstance(function, ast.Attribute)
            and isinstance(function.value, ast.Name)
            and function.value.id in {"self", "cls"}
            and "." in scope
        ):
            return "", f"{scope.split('.')[0]}.{function.attr}"
    name = _called_name(node, resolver, references)
    if name.startswith(f"{LOCAL_NAME}."):
        return "", name.removeprefix(f"{LOCAL_NAME}.")
    module, _, called = name.partition(".")
    return module, called


def _sanction_calls(modules: list[PolicedModule]) -> dict[tuple[str, str], list[tuple[str, int, str, str]]]:
    """Each call of a sanctioned scope of a module from another scope of a module in its scripts folder, keyed by the
    sanctioned module's path and scope, as the caller's path, line, scope, and the name an entry gives that caller."""
    by_module = {(Path(module.name).parent, module.module): module for module in modules}
    sanctioned = {
        (module.name, scope)
        for module in modules
        for scope in (module.allowed or {}).keys() & _callable_scopes(module.tree)
    }
    found: dict[tuple[str, str], list[tuple[str, int, str, str]]] = {}
    for caller in modules:
        resolver = CallableResolver(caller.tree)
        references = _value_references(caller.tree)
        for node, scope in scoped_nodes(caller.tree.body):
            if isinstance(node, ast.ImportFrom | ast.Import):
                continue
            module, called = _called_scope(node, scope, resolver, references)
            holder = by_module.get((Path(caller.name).parent, module)) if module else caller
            if holder is None or (holder.name, called) not in sanctioned:
                continue
            if holder is caller and (scope == called or scope.startswith(f"{called}.")):
                continue
            named = scope if holder is caller else f"{caller.module}{CALLER_MODULE_SEPARATOR}{scope}"
            found.setdefault((holder.name, called), []).append((caller.name, getattr(node, "lineno", 0), scope, named))
    return found


def _caller_problems(modules: list[PolicedModule], unread: set[tuple[str, str]]) -> dict[str, list[str]]:
    """Each call of a sanctioned scope from a scope its entry does not name, by the caller's path, and each named
    caller that does not call it, by the sanctioned module's path, but one in a module `unread` names by its folder
    and its module name, whose calls are not known."""
    calls = _sanction_calls(modules)
    problems: dict[str, list[str]] = {}
    for module in modules:
        for scope, sanction in sorted((module.allowed or {}).items()):
            made = calls.get((module.name, scope), [])
            for caller, line, caller_scope, named in made:
                if named in sanction.callers and caller_scope != MODULE_SCOPE:
                    continue
                step = (
                    "move the call into a function or a named assignment"
                    if caller_scope == MODULE_SCOPE
                    else f"name {named} among them"
                )
                holder = "this module's" if caller == module.name else f"{module.name}'s"
                problems.setdefault(caller, []).append(
                    f"{caller}:{line} calls {scope}, which {holder} {TREE_READ_ALLOWANCE} sanctions, from "
                    f"{caller_scope}, which its entry does not name among the callers; {step}, or read through "
                    "ejryan89-skill-core's tree_reader"
                )
            problems.setdefault(module.name, []).extend(
                f"{module.name}: {TREE_READ_ALLOWANCE} names {named} among the callers of {scope}, but it does not "
                "call it; remove it from the entry"
                for named in sorted(sanction.callers - {named for _, _, _, named in made})
                if (Path(module.name).parent.as_posix(), named.rpartition(CALLER_MODULE_SEPARATOR)[0]) not in unread
            )
    return problems


def _policed_problems(module: PolicedModule, helpers: frozenset[str]) -> list[str]:
    """Each read of a policed module that no TREE_READ_ALLOWED entry sanctions, each entry that sanctions nothing, an
    allowance of another shape, and a <module> entry, which names no one statement."""
    name = module.name
    problems: list[str] = []
    allowed = module.allowed
    if allowed is None:
        problems.append(
            f"{name}: {TREE_READ_ALLOWANCE} must map each function, class, or assignment to its reason, or to its "
            "reason and a tuple of the scopes that call it"
        )
        allowed = {}
    if MODULE_SCOPE in allowed:
        problems.append(
            f"{name}: {TREE_READ_ALLOWANCE} allows {MODULE_SCOPE}, which names no one statement; move the read into a "
            "function or a named assignment and allow that"
        )
        allowed = {scope: sanction for scope, sanction in allowed.items() if scope != MODULE_SCOPE}
    found = tree_reads(module.tree, helpers)
    problems += [
        f"{name}:{line} reads a path with {read}; read it through ejryan89-skill-core's tree_reader, or state why in "
        f"{TREE_READ_ALLOWANCE}"
        for line, scope, read in found
        if scope not in allowed
    ]
    problems += [
        f"{name}: {TREE_READ_ALLOWANCE} allows {scope}, which holds nothing it sanctions; remove the entry"
        for scope in sorted(set(allowed) - {scope for _, scope, _ in found})
    ]
    return problems


@functools.cache
def repository_siblings() -> tuple[Path, ...]:
    """The sibling skills' scripts folders the repository's own policed modules load, which the policy's tables are
    held to, as the core modules are, whatever tree a run reads."""
    paths = _tree_read_scanned_files(REPOSITORY_ROOT)
    return sibling_folders(REPOSITORY_ROOT, [tree for _, _, tree in python_trees(paths, REPOSITORY_ROOT, [])])


def tree_read_problems(root: Path) -> list[str]:
    """Report each read of a path in the scripts of the skills TREE_READ_SKILLS names, the .NET skills, audit-skill,
    review-document, audit-ai-config, curate-agent-memory, and review-insights, that does not go through
    ejryan89-skill-core's tree_reader and that no TREE_READ_ALLOWED entry sanctions, each entry that sanctions
    nothing, and each call of a sanctioned scope from a scope its entry does not name."""
    problems: list[str] = []
    scanned = _tree_read_scanned_files(root)
    problems += [
        f"{folder}: {TREE_READ_SKILLS_PROBLEM}"
        for folder in TREE_READ_SKILLS
        if not any(path.parent == root / folder for path in scanned)
    ]
    ordered = sorted(scanned, key=lambda path: path.relative_to(root).as_posix())
    modules = [
        PolicedModule(name, path.stem, tree, tree_read_allowance(tree))
        for path, name, tree in python_trees(ordered, root, problems)
    ]
    core = REPOSITORY_ROOT / SKILL_CORE_SCRIPTS
    siblings = sibling_folders(root, [module.tree for module in modules])
    problems += [
        f"{folder.relative_to(root).as_posix()}: {SIBLING_SCRIPTS_PROBLEM}"
        for folder in siblings
        if not any(not is_suite_name(path.name) for path in file_presence.matching(folder, "*.py"))
    ]
    helpers = core_reads(core, siblings)
    problems += core_table_problems(core, repository_siblings())
    unread = {(path.relative_to(root).parent.as_posix(), path.stem) for path in ordered}
    unread -= {(Path(module.name).parent.as_posix(), module.module) for module in modules}
    callers = _caller_problems(modules, unread)
    for module in modules:
        problems += _policed_problems(module, helpers) + callers.get(module.name, [])
    return problems


# The repository's tools and its own skills' scripts write a file the checkout tracks only through ejryan89-skill-core's
# atomic_file.replace_tracked, which refuses a link at a folder on the way and puts the file in the place of a link at
# its own path, so no committed link carries a write out of the checkout ("A link to nothing is missing to a reader and
# taken to a writer" in docs/lessons.md). A reader of the code cannot tell a tracked destination from a throwaway one,
# so the policy holds the two forms a tracked write takes in the non-test modules under tools/ and
# .claude/skills/<name>/scripts/: naming TRACKED_FILE_MODE, the mode a tracked file is written with, which only
# replace_tracked may give; and, in a module that calls replace_tracked and so writes the checkout, any other write
# write_nodes finds. A write that must stay, such as one under the temporary directory or to a path its caller names,
# states why beside the code as a module-level TRACKED_WRITES_ALLOWED = {token: reason}, and an entry the module no
# longer needs is refused. Stated limit: a module that writes a tracked file by another write, and neither calls
# replace_tracked nor names TRACKED_FILE_MODE, is not seen; no module under those folders does.
TRACKED_WRITE_ALLOWANCE = "TRACKED_WRITES_ALLOWED"
TRACKED_WRITE = "atomic_file.replace_tracked"
TRACKED_MODE = "atomic_file.TRACKED_FILE_MODE"


# The folders the tracked-write policy reads, each as its listing names it and the pattern below the root it reads.
TRACKED_WRITE_FOLDERS = (
    ("tools", Path("tools"), "**/*.py"),
    (".claude/skills/*/scripts", Path(".claude/skills"), "*/scripts/**/*.py"),
)


def _tracked_write_scanned_files(root: Path, problems: list[str]) -> list[Path]:
    """The non-test Python modules of the repository's tools and of its own skills' scripts. A folder that holds none
    is reported, since a policy that read nothing there has checked nothing."""
    found: list[Path] = []
    for shown, folder, pattern in TRACKED_WRITE_FOLDERS:
        modules = [
            path
            for path in file_presence.matching(root / folder, pattern)
            if file_presence.is_present(path, other_is_absent=True) and not is_suite_name(path.name)
        ]
        if not modules:
            problems.append(f"{shown}: holds no module the tracked-write policy reads, so none was checked")
        found += modules
    return found


def _tracked_mode_names(tree: ast.Module) -> list[int]:
    """The line of each name or attribute that resolves to TRACKED_FILE_MODE through the module's imports."""
    resolver = CallableResolver(tree)
    return sorted(
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, (ast.Name, ast.Attribute))
        and isinstance(node.ctx, ast.Load)
        and resolver.name(node) == TRACKED_MODE
    )


def tracked_write_problems(root: Path) -> list[str]:
    """Report each tracked-file write of a tool or a repository skill's script that bypasses replace_tracked, and each
    TRACKED_WRITES_ALLOWED entry no longer needed."""
    problems: list[str] = []
    ordered = sorted(_tracked_write_scanned_files(root, problems), key=lambda path: path.relative_to(root).as_posix())
    for _, name, tree in python_trees(ordered, root, problems):
        allowed = module_allowance(tree, TRACKED_WRITE_ALLOWANCE)
        if allowed is None:
            problems.append(f"{name}: {TRACKED_WRITE_ALLOWANCE} must map each token to the reason it is allowed")
            allowed = {}
        found = [(line, TRACKED_MODE) for line in _tracked_mode_names(tree)]
        writes = [(node.lineno, token) for node, token in write_nodes(tree) if not isinstance(node, ast.ImportFrom)]
        if any(token == TRACKED_WRITE for _, token in writes):
            found += [(line, token) for line, token in writes if token != TRACKED_WRITE]
        problems += [
            (
                f"{name}:{line} names {token}, which only {TRACKED_WRITE} gives"
                if token == TRACKED_MODE
                else f"{name}:{line} writes with {token} in a module that writes a tracked file"
            )
            + f"; write a tracked file through {TRACKED_WRITE}, or state why this is no tracked write in "
            f"{TRACKED_WRITE_ALLOWANCE}"
            for line, token in found
            if token not in allowed
        ]
        problems += [
            f"{name}: {TRACKED_WRITE_ALLOWANCE} allows {token}, which it no longer needs"
            for token in sorted(set(allowed) - {token for _, token in found})
        ]
    return problems


class FsopsPlatformPolicies(unittest.TestCase):
    def test_os_specific_code_stays_in_platform_support(self) -> None:
        # The macOS and Linux port then changes one module: deployer/platform_support.py.
        self.assertEqual([], platform_code_problems(REPOSITORY_ROOT))

    def test_deployer_filesystem_writes_go_through_fsops(self) -> None:
        # Tests inject failures by replacing deployer/fsops.py's functions, which reach only writes made through it.
        self.assertEqual([], filesystem_write_problems(REPOSITORY_ROOT))

    def test_tools_write_tracked_files_only_through_replace_tracked(self) -> None:
        # A committed link at a folder on the way to a tracked file would carry any other write out of the checkout.
        self.assertEqual([], tracked_write_problems(REPOSITORY_ROOT))

    def test_dotnet_skills_read_paths_only_through_the_tree_reader(self) -> None:
        # The skills promise to read only inside the tree they examine; a read that bypasses the reader breaks it.
        self.assertEqual([], tree_read_problems(REPOSITORY_ROOT))
