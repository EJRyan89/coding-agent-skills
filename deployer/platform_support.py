"""Operating-system specific behavior: Windows, and Linux and macOS in the deployer core."""

from __future__ import annotations

import errno
import os
import re
import signal
import stat
import struct
import sys
import sysconfig
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

import device_names
import executable_locator
import file_presence
import job_tree
import link_probe
import path_keys
import process_identity
import refusing_rename
import versions
from bounded_process import ProcessTree, run_bounded, without_repository_variables
from flat_text import flat_text
from git_client import output_line
from job_tree import JobRefused

from .errors import DeployError, os_error, see_recovery

# The presence reads here that read a path they cannot stat as nothing there, each with why that is the answer.
PRESENCE_ALLOWED = {
    "refused_write": "os.access answers whether this account may write, asked only of what file_presence just found "
    "there; False refuses, so a path it cannot stat is never read as one the run could write",
}
# The platforms the deployer runs on, by sys.platform.
SUPPORTED_PLATFORMS = {"win32": "Windows", "linux": "Linux", "darwin": "macOS"}
WINDOWS = sys.platform == "win32"
MACOS = sys.platform == "darwin"
# Whether a process's environment matches a variable's name in any case, as Windows does, so git there takes git_dir
# as GIT_DIR; elsewhere each spelling is a variable of its own and git reads only the upper-case one.
ENVIRONMENT_NAMES_FOLD_CASE = WINDOWS
# This platform's name as a person knows it, which a report names it by.
PLATFORM_NAME = SUPPORTED_PLATFORMS.get(sys.platform, sys.platform)
WINDOWS_ABSOLUTE = re.compile(r"^[A-Za-z]:/")
WINDOWS_ROOT = re.compile(r"^[A-Za-z]:/$")
# A POSIX absolute path: one leading slash, since POSIX leaves the meaning of a path that starts with two to the system.
POSIX_ABSOLUTE = re.compile(r"^/(?!/)")
POSIX_ROOT = re.compile(r"^/$")
GIT_BASH_DRIVE = re.compile(r"^/([A-Za-z])(?:/(.*))?$", re.DOTALL)
DRIVE_PATH = re.compile(r"^([A-Za-z]):(.*)$", re.DOTALL)
# The longest command line CreateProcess accepts, in characters. A tool given one path per file batches below it.
COMMAND_LINE_LIMIT = 32_767
# Seconds a tool the deployer runs, such as Git Bash, ShellCheck, PowerShell, or git, may take before it is ended with
# every process it started. Minutes, not seconds: ShellCheck and PowerShell over a large selection on a loaded machine
# take far longer than on an idle one and must still finish. The limit exists because a deployment holds its lock
# while it validates, so a tool that hangs would otherwise hold the lock, and stall every later run, until killed.
TOOL_DEADLINE_SECONDS = 600
# The recovery guide's section a refusal for a tool that ran out of time points at.
TOOL_DEADLINE_SECTION = "A tool that does not finish"
# What the Bash that checks rendered scripts is called here: Git for Windows' on Windows, and the system's elsewhere.
BASH_NAME = "Git Bash" if WINDOWS else "Bash"
# Why no Bash was found, as the validation runner says it.
BASH_MISSING = (
    "Git Bash was not found. Install Git for Windows or set GIT_BASH;" if WINDOWS else "No bash was found on PATH."
)
WINDOWS_INSTALL_HINTS = {
    "Git Bash": "winget install --id Git.Git",
    "ShellCheck": "winget install --id koalaman.shellcheck",
    # The MSI build: winget's default is the packaged one, whose pwsh is an app execution alias (see below).
    "PowerShell": "winget install --id Microsoft.PowerShell --installer-type wix",
    # A validation-only dependency, installed into the interpreter that runs validation, which is python here.
    "ruff": "python -m pip install --require-hashes --only-binary :all: -r requirements/requirements-dev.txt",
    "mypy": "python -m pip install --require-hashes --only-binary :all: -r requirements/requirements-dev.txt",
    "pytest": "python -m pip install --require-hashes --only-binary :all: -r requirements/requirements-dev.txt",
    # Validation-only too. -Force upgrades an older install and answers the untrusted-PSGallery prompt.
    "PSScriptAnalyzer": "pwsh -Command 'Install-Module PSScriptAnalyzer -Scope CurrentUser -Force'",
}


# Homebrew's, Debian's, and Ubuntu's Pythons refuse a pip install as an externally managed environment (PEP 668), so on
# macOS and Linux the validation-only dependencies go into a virtual environment outside the checkout, whose interpreter
# then runs validation, as the section of .github/CONTRIBUTING.md each platform's hint names installs them. Debian and
# Ubuntu ship Python's venv module apart, as python3-venv, so the Linux route installs it first. The environment is made
# on the floor's minor version, the one the local checks run on.
def _venv_development_install(section: str, venv_module: str = "") -> str:
    return (
        "install it into a virtual environment outside the checkout and run validation with its interpreter, as "
        f'"{section}" in .github/CONTRIBUTING.md says: {venv_module}python3.14 -m venv ~/.venvs/coding-agent-skills && '
        "~/.venvs/coding-agent-skills/bin/python -m pip install --require-hashes --only-binary :all: "
        "-r requirements/requirements-dev.txt"
    )


# Debian and Ubuntu's commands; PowerShell is not in their own archives, so its hint is the snap Microsoft publishes.
LINUX_INSTALL_HINTS = {
    "Bash": "sudo apt install bash",
    "ShellCheck": "sudo apt install shellcheck",
    "PowerShell": "sudo snap install powershell --classic",
    **dict.fromkeys(
        ("ruff", "mypy", "pytest"),
        _venv_development_install("Validating on Linux", "sudo apt-get install --yes python3-venv && "),
    ),
    "PSScriptAnalyzer": "pwsh -Command 'Install-Module PSScriptAnalyzer -Scope CurrentUser -Force'",
}
# Homebrew's commands. macOS's own /bin/bash is a Bash 3.2 that Apple no longer updates, so the hint installs a current
# one, which Homebrew puts ahead of it on PATH. Homebrew has no PowerShell cask, so PowerShell's hint is Microsoft's own
# package, the route its macOS install guide prefers.
MACOS_INSTALL_HINTS = {
    "Bash": "brew install bash",
    "ShellCheck": "brew install shellcheck",
    "PowerShell": "the .pkg for your Mac, osx-arm64 for Apple silicon or osx-x64 for Intel, from "
    "https://github.com/PowerShell/PowerShell/releases",
    **dict.fromkeys(("ruff", "mypy", "pytest"), _venv_development_install("Development environment")),
    "PSScriptAnalyzer": "pwsh -Command 'Install-Module PSScriptAnalyzer -Scope CurrentUser -Force'",
}
INSTALL_HINTS = WINDOWS_INSTALL_HINTS if WINDOWS else MACOS_INSTALL_HINTS if MACOS else LINUX_INSTALL_HINTS
WINDOWS_INSTALL_HELP = (
    'For Chocolatey, Scoop, or direct downloads, see "Installing the tools" in',
    "docs/installation.md. To use Git Bash from another location, set GIT_BASH",
    "to the absolute path of its bash.exe.",
    "After installing, open a new terminal. Applications that were already running,",
    "including ones minimized to the system tray, keep the old PATH until restarted.",
)
LINUX_INSTALL_HELP = (
    'For other distributions, Microsoft\'s package repository, or direct downloads, see "Installing the tools" in',
    "docs/installation.md.",
)
MACOS_INSTALL_HELP = (
    'For official downloads, see "Installing the tools" in docs/installation.md.',
    "After installing, open a new terminal, so the shell finds the programs Homebrew linked.",
)
INSTALL_HELP = WINDOWS_INSTALL_HELP if WINDOWS else MACOS_INSTALL_HELP if MACOS else LINUX_INSTALL_HELP
# The command that runs Python here, which every shipped skill's fences and grants render from {{PYTHON}}:
# ejryan89-skill-core's, which the skills' scripts write into the commands they hand an agent, so the two always agree.
PYTHON = executable_locator.PYTHON
# Commands this platform provides beyond the portable ones in tools.STANDARD_COMMANDS: Python by the name above, and on
# Windows Windows PowerShell and cygpath, which Git for Windows bundles.
STANDARD_COMMANDS = frozenset({"python", "powershell", "cygpath"}) if WINDOWS else frozenset({PYTHON})


def ensure_supported() -> None:
    if sys.platform not in SUPPORTED_PLATFORMS:
        *others, last = SUPPORTED_PLATFORMS.values()
        raise DeployError(
            f"ERROR: The deployer runs on {', '.join(others)}, and {last} only (detected platform: {sys.platform}).",
            "Deploy from a checkout on one of those.",
        )


# Each name an operating system gives a machine, folded to the one deployer/tools.py's TESTED_PLATFORMS uses; a name
# not here is kept as read, lowercased, and is no tested machine.
MACHINE_NAMES = {
    "amd64": "x86_64",
    "x86_64": "x86_64",
    "x64": "x86_64",
    "arm64": "arm64",
    "aarch64": "arm64",
    "x86": "x86",
    "i386": "x86",
    "i686": "x86",
}
# The IMAGE_FILE_MACHINE_* codes IsWow64Process2 names Windows' own machine by; another code is printed in hex.
WINDOWS_MACHINE_CODES = {0x8664: "x86_64", 0xAA64: "arm64", 0x014C: "x86"}
# What sysconfig.get_platform() names the running Python's build by on Windows, compiled into the interpreter.
WINDOWS_PYTHON_PLATFORMS = {"win-amd64": "x86_64", "win32": "x86", "win-arm64": "arm64"}
# The instruction set each machine runs: a Python built for another set than the machine's is emulated, while a
# 32-bit x86 Python on an x86_64 machine runs natively, its width the only difference.
INSTRUCTION_SETS = {"x86_64": "x86", "x86": "x86", "arm64": "arm"}
# What a reading may raise when this machine will not tell it, which leaves that fact unread rather than stopping check.
FACT_ERRORS = (OSError, ValueError, LookupError, TypeError, AttributeError)


@dataclass(frozen=True)
class MachineFacts:
    """What check reports of the machine: the operating system by its sys.platform, its build as read, the machine
    underneath any emulation, the machine the running Python executes as, its pointer width, and whether it is
    emulated. Each is None where it could not be read; on Linux, which shows no emulation to a process, emulated is
    always None."""

    platform: str
    build_text: str | None
    machine: str | None
    python_machine: str | None
    python_bits: int
    emulated: bool | None

    @property
    def build(self) -> tuple[int, ...] | None:
        """The build's leading numbers, as ejryan89-skill-core's versions reads them, or None."""
        return None if self.build_text is None else versions.find(self.build_text)


def machine_name(raw: str) -> str:
    """A machine's name as TESTED_PLATFORMS names it."""
    return MACHINE_NAMES.get(raw.lower(), raw.lower())


def _emulated(machine: str | None, python_machine: str | None) -> bool | None:
    native = INSTRUCTION_SETS.get(machine or "")
    running = INSTRUCTION_SETS.get(python_machine or "")
    return None if native is None or running is None else native != running


def facts_from_readings(
    platform: str,
    python_bits: int,
    build_text: str | None,
    *,
    uname_machine: str | None = None,
    native_code: int | None = None,
    python_platform: str | None = None,
    translated: bool | None = None,
) -> MachineFacts:
    """The facts from what each platform's readings gave, None for a reading that failed: on Windows the native
    machine's code and the Python's build platform; on macOS uname's machine, which is the translated one under
    Rosetta, and whether Rosetta translates the process; on Linux uname's machine alone."""
    if platform == "win32":
        machine = None if native_code is None else WINDOWS_MACHINE_CODES.get(native_code, hex(native_code))
        python_machine = (
            None if python_platform is None else WINDOWS_PYTHON_PLATFORMS.get(python_platform, python_platform)
        )
        emulated = _emulated(machine, python_machine)
        return MachineFacts(platform, build_text, machine, python_machine, python_bits, emulated)
    running = None if uname_machine is None else machine_name(uname_machine)
    if platform == "darwin":
        native = None if translated is None or running is None else "arm64" if translated else running
        return MachineFacts(platform, build_text, native, running, python_bits, translated)
    return MachineFacts(platform, build_text, running, running, python_bits, None)


def _read[T](reading: Callable[[], T]) -> T | None:
    """A reading's answer, or None when the machine will not give it; Ctrl+C still cancels."""
    try:
        return reading()
    except FACT_ERRORS:
        return None


def machine_facts() -> MachineFacts:
    """This machine's facts, read with the standard library and never raising for one that cannot be read: the Python's
    pointer width everywhere; on Windows its build, the native machine IsWow64Process2 names, and the Python's build
    platform; on macOS its version, uname's machine, and Rosetta's sysctl.proc_translated; on Linux uname's release and
    machine. No environment variable is read, since a user sets those."""
    bits = struct.calcsize("P") * 8
    if sys.platform == "win32":
        return facts_from_readings(
            "win32",
            bits,
            _read(_windows_build),
            native_code=_read(process_identity.native_machine_code),
            python_platform=_read(sysconfig.get_platform),
        )
    if sys.platform == "darwin":
        return facts_from_readings(
            "darwin",
            bits,
            _read(process_identity.os_product_version),
            uname_machine=_read(_uname_machine),
            translated=_read(process_identity.translated),
        )
    return facts_from_readings(sys.platform, bits, _read(_uname_release), uname_machine=_read(_uname_machine))


def _windows_build() -> str:
    """Windows' version and build, such as 10.0.26100, which python.exe's manifest lets Windows 11 report truly."""
    if sys.platform != "win32":
        raise OSError("Windows' build is read only on Windows")
    version = sys.getwindowsversion()
    return f"{version.major}.{version.minor}.{version.build}"


def _uname_machine() -> str:
    """uname's machine: the kernel's on Linux, and on macOS the one this process runs as, x86_64 under Rosetta."""
    if sys.platform == "win32":
        raise OSError("uname is read only on Linux and macOS")
    return os.uname().machine


def _uname_release() -> str:
    """The kernel's release, Linux's build."""
    if sys.platform == "win32":
        raise OSError("uname is read only on Linux and macOS")
    return os.uname().release


def normalize(path: str | os.PathLike[str]) -> str:
    """Render a path with forward slashes, the form used in config values and output. Only Windows separates with a
    backslash; elsewhere it is a character of the name, and is kept."""
    text = os.fspath(path)
    return text.replace("\\", "/") if WINDOWS else text


def normalize_path_input(value: str) -> str:
    """Accept a path as typed or pasted on Windows: backslashes, surrounding quotes, trailing separators."""
    stripped = value.strip()
    if len(stripped) >= 2 and stripped[0] == stripped[-1] == '"':
        stripped = stripped[1:-1]
    normalized = normalize(stripped)
    # Keep a root, C:/ or /, intact so it is still rejected as a filesystem root.
    root_length = 3 if WINDOWS else 1
    while len(normalized) > root_length and normalized.endswith("/"):
        normalized = normalized[:-1]
    return normalized


def from_shell_path(value: str) -> str:
    """Translate a Git Bash drive path such as /c/Tools into C:/Tools; leave every other path unchanged, and every
    path off Windows, where /c/Tools is a directory of its own."""
    match = GIT_BASH_DRIVE.match(value) if WINDOWS else None
    return f"{match.group(1).upper()}:/{match.group(2) or ''}" if match else value


def to_shell_path(value: str) -> str:
    """Translate a drive-letter path such as C:/Tools into Git Bash's /c/Tools; leave every other path unchanged, and
    every path off Windows, where the shell reads paths as they are."""
    normalized = normalize(value)
    match = DRIVE_PATH.match(normalized) if WINDOWS else None
    return f"/{match.group(1).lower()}{match.group(2)}" if match else normalized


# Where the runtimes read personal skills from, as named in the warning about an ignored HOME.
RUNTIME_HOME = "the Windows profile folder"


def home_directory(environment: Mapping[str, str] | None = None) -> Path:
    """The home the runtimes read skills from: on Windows the profile folder, whatever HOME says, and elsewhere HOME.

    Claude Code, Codex, and Copilot CLI all read the profile folder on Windows, while Git Bash may set HOME to
    another directory and MSYS2 does by default. Elsewhere every runtime reads HOME. Without the variable, the home is
    Python's, which on Unix is the user's entry in the password database.

    A home that is not an absolute path is refused, the variable's own value or Python's, never completed from the
    working directory, which would put the skills where no runtime reads them.
    """
    variable = "USERPROFILE" if WINDOWS else "HOME"
    remedy = f"Set {variable} to the absolute path of your home folder and run the command again."
    try:
        named = executable_locator.required_environment_path(variable, environment)
    except executable_locator.RelativeEnvironmentPath as error:
        raise DeployError(
            f"ERROR: {error}, so the folder the runtimes read skills from is not known.", remedy
        ) from None
    if named is not None:
        return named
    try:
        home = Path.home()
    except RuntimeError:
        home = None
    if home is None or not home.is_absolute():
        raise DeployError(f"ERROR: {variable} is not set, and Python finds no absolute home folder either.", remedy)
    return home


# The variables a program needs to start and find the system's own files, which a run that must hold no credential
# keeps from its environment; every other variable, a token or a provider's setting among them, is left out.
STARTING_VARIABLES = (
    frozenset(
        {
            "PATH",
            "PATHEXT",
            "SystemRoot",
            "SystemDrive",
            "WINDIR",
            "ComSpec",
            "TEMP",
            "TMP",
            "OS",
            "NUMBER_OF_PROCESSORS",
            "PROCESSOR_ARCHITECTURE",
            "ProgramFiles",
            "ProgramFiles(x86)",
            "ProgramW6432",
            "ProgramData",
            "CommonProgramFiles",
        }
    )
    if WINDOWS
    else frozenset({"PATH", "TMPDIR", "LANG", "LC_ALL"})
)


def signed_out_environment(base: Mapping[str, str], home: Path) -> dict[str, str]:
    """`base`'s STARTING_VARIABLES, matched as this platform matches a name, with HOME and every variable that names
    a per-user settings folder set inside `home`, so a program started with it finds no sign-in and no settings. The
    temporary-folder variables among STARTING_VARIABLES, TEMP and TMP on Windows and TMPDIR elsewhere, keep `base`'s
    value, which may still name a folder of the user's profile. The folders are named, not made; a program makes the
    ones it writes."""
    starting = {name.casefold() if ENVIRONMENT_NAMES_FOLD_CASE else name for name in STARTING_VARIABLES}
    kept = {
        name: value
        for name, value in base.items()
        if (name.casefold() if ENVIRONMENT_NAMES_FOLD_CASE else name) in starting
    }
    folders = (
        {"USERPROFILE": home, "APPDATA": home / "AppData" / "Roaming", "LOCALAPPDATA": home / "AppData" / "Local"}
        if WINDOWS
        else {
            "XDG_CONFIG_HOME": home / ".config",
            "XDG_DATA_HOME": home / ".local" / "share",
            "XDG_STATE_HOME": home / ".local" / "state",
            "XDG_CACHE_HOME": home / ".cache",
        }
    )
    return {**kept, "HOME": str(home), **{name: str(folder) for name, folder in folders.items()}}


def ignored_home_variable(home: Path, environment: Mapping[str, str] | None = None) -> str | None:
    """HOME as a drive-letter path, when this run's home is the profile folder and HOME names another directory.

    A home chosen explicitly, such as a --canary-home directory, is never compared with HOME.
    """
    environment = os.environ if environment is None else environment
    value = environment.get("HOME")
    if not value or not same_directory(home, home_directory(environment)):
        return None
    named = from_shell_path(normalize(value))
    # A HOME that is not an absolute path is never the profile folder, and is never completed from the working
    # directory to compare it.
    if not Path(named).is_absolute():
        return normalize(os.path.normpath(named))
    return None if same_directory(Path(named), home) else normalize(os.path.normpath(named))


# The form a path is compared in, which ejryan89-skill-core holds so that a skill script compares paths as the deployer
# does.
path_key = path_keys.path_key


def same_directory(first: Path, second: Path) -> bool:
    return path_key(first, resolve=True) == path_key(second, resolve=True)


# The form in which the file system compares a name in a directory, whether a name matches a pattern as a directory
# compares names, and whether a directory's file system folds case, which ejryan89-skill-core holds beside path_key,
# since a skill script and the deployer key names and paths alike: case sensitivity belongs to the file system, not the
# platform, so each directory is asked (see path_keys).
name_key = path_keys.name_key
name_matches = path_keys.name_matches
folds_case = path_keys.folds_case
path_order = path_keys.path_order


# The device names Windows reserves in every directory, alone or before an extension: con and con.md each open the
# console. Every platform refuses them, so a name deployed on one deploys on each. ejryan89-skill-core holds the one
# list, since a review snapshot refuses the same names.
is_reserved_device_name = device_names.is_reserved_device_name


# The name a program is called by, without the extension Windows lets its caller add. ejryan89-skill-core's locator
# holds it, since a skill's script that reads the commands a script runs names their programs the same way.
program_name = executable_locator.program_name


# A configured directory is an absolute path of this platform's form, which errors name: a drive-letter path on
# Windows and a POSIX path elsewhere. The character allowlist that applies to it is the configuration's own.
ABSOLUTE = WINDOWS_ABSOLUTE if WINDOWS else POSIX_ABSOLUTE
ROOT = WINDOWS_ROOT if WINDOWS else POSIX_ROOT
ABSOLUTE_PATH = "an absolute Windows path" if WINDOWS else "an absolute path"
# The directory a prompt for one gives as its example.
EXAMPLE_DIRECTORY = "C:/GitHub" if WINDOWS else "/Users/you/GitHub" if MACOS else "/home/you/GitHub"


def is_absolute(value: str) -> bool:
    return bool(ABSOLUTE.match(value))


def is_filesystem_root(value: str) -> bool:
    return bool(ROOT.fullmatch(value))


def canonical_directory(path: str | os.PathLike[str]) -> str:
    return normalize(os.path.realpath(path))


# Windows' rename refuses an existing destination; a POSIX rename replaces a file or an empty directory. Its one
# owner is ejryan89-skill-core's refusing_rename, which the review lock's move-back reads too.
RENAME_REPLACES = refusing_rename.RENAME_REPLACES


def refuse_existing_destination(destination: Path) -> None:
    """Raise FileExistsError for an existing destination where a rename onto it would replace it.

    `fsops.move` asks it only where the C library's no-replace rename cannot be made, for a file, and for a folder
    whose destination it could not reserve. Windows' rename refuses an existing destination itself, atomically, so
    nothing is checked there. Elsewhere any existing destination, a broken link included, is refused before the rename;
    a destination created between the check and the rename is still replaced, a known defect of the fallback, whose
    issue the move decisions in docs/design.md link. A destination whose stat fails raises that OSError, so the rename
    never replaces what it could not see.
    """
    if RENAME_REPLACES and file_presence.is_occupied(destination):
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), os.fspath(destination))


def refused_write(path: Path) -> PermissionError | None:
    """The refusal this account would meet writing the file at `path`, making an entry in the folder there, or making
    either where nothing is there, or None; it changes nothing. The refusal names `path`, or the first missing folder on
    the way to it, and always gives the reason as permission denied. A path in a folder this account cannot search
    raises its OSError. Its stated limit: on Windows only a read-only file is refused, since the operating system does
    not tell os.access of an access list."""
    missing, place = path, path
    while not file_presence.is_occupied(place):
        missing, place = place, place.parent
    needed = os.W_OK | os.X_OK if file_presence.is_directory(place, other_is_absent=True) else os.W_OK
    if os.access(place, needed, effective_ids=os.access in os.supports_effective_ids):
        return None
    return PermissionError(errno.EACCES, os.strerror(errno.EACCES), os.fspath(missing))


def is_link_or_junction(path: str | os.PathLike[str]) -> bool:
    """Whether a path is a symbolic link, a junction, or another reparse point, as ejryan89-skill-core's link_probe
    judges every link a skill must never follow. A missing path is none. A path whose metadata cannot be read raises its
    OSError, so a caller that would refuse a link refuses a path it cannot judge, rather than following it."""
    metadata = _own_metadata(path)
    return metadata is not None and link_probe.is_link_or_junction(path, metadata)


def is_junction(path: str | os.PathLike[str]) -> bool:
    """Whether a path is a link that is no symbolic link: a junction, a mount point, or another reparse point, which
    only Windows has. A missing path is none, and one whose metadata cannot be read raises its OSError."""
    metadata = _own_metadata(path)
    return (
        metadata is not None and link_probe.is_link_or_junction(path, metadata) and not stat.S_ISLNK(metadata.st_mode)
    )


def _own_metadata(path: str | os.PathLike[str]) -> os.stat_result | None:
    """A path's own lstat result, or None when nothing is there, a component that is a file included."""
    try:
        return os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None


# The machine settings a runtime needs here before it can run a skill's scripts, which `deploy.py check` reports: on
# Windows, Codex CLI uses a read-only sandbox until ~/.codex/config.toml sets [windows] sandbox, and no sandbox of
# Codex CLI can start a program that is an app execution alias. Linux and macOS have neither.
CODEX_NEEDS_SANDBOX_SETTING = WINDOWS
HAS_APP_EXECUTION_ALIASES = WINDOWS
APP_EXECUTION_ALIAS_REMEDY = (
    "turn off the python.exe and python3.exe aliases under Settings > Apps > Advanced app settings > "
    "App execution aliases"
)
# The packaged (MSIX) PowerShell, winget's default for Microsoft.PowerShell, puts pwsh on PATH only as an app
# execution alias, and Codex CLI runs every command through the pwsh it finds, so its MSI build replaces it.
POWERSHELL_ALIAS_REMEDY = (
    "replace the packaged PowerShell with its MSI build: winget uninstall --id Microsoft.PowerShell, then "
    "winget install --id Microsoft.PowerShell --installer-type wix"
)


# The mode for a throwaway folder a runtime's sandbox must read, such as the runtime canary's home. On Windows,
# os.mkdir applies a mode of 0o700, which tempfile.mkdtemp passes, as an access control list for the current user and
# administrators alone, with nothing inherited, so Codex CLI's unelevated sandbox, whose entries on the temporary
# directory that list drops, cannot read the folder; any other mode is ignored there and the folder inherits the
# temporary directory's entries, the user's own and the sandbox's. Elsewhere 0o700 keeps the folder the user's alone,
# and Codex's sandbox runs as that user.
SANDBOX_READABLE_DIRECTORY_MODE = 0o777 if WINDOWS else 0o700


def is_app_execution_alias(program: str | os.PathLike[str]) -> bool:
    """Whether a program is an app execution alias: a reparse point in the local application data's WindowsApps
    folder, as the python.exe stub every Windows install registers is. Never on another platform, and never when that
    folder is unset or relative, so nothing is judged relative to the working directory."""
    if not HAS_APP_EXECUTION_ALIASES:
        return False
    local = executable_locator.environment_path("LOCALAPPDATA")
    if local is None:
        return False
    path = Path(program)
    aliases = local / "Microsoft" / "WindowsApps"
    return path_key(path.parent) == path_key(aliases) and is_link_or_junction(path)


def find_executable(name: str) -> str | None:
    """The program `name` runs, by ejryan89-skill-core's locator, so a tool `check` finds is the one a skill's script
    finds."""
    return executable_locator.find_executable(name)


def find_executables(name: str) -> list[str]:
    """Every program `name` may run, in ejryan89-skill-core's locator's search order, for a tool whose probe passes over
    one it does not support, as the skills' own lookup does."""
    return executable_locator.find_executables(name)


def find_program(name: str) -> str | None:
    """The program `name` runs that is no shell script, by ejryan89-skill-core's locator, the one `located_command`
    starts: for git, gh, dotnet, and dotnet-format, which the skills start with arguments their callers do not control,
    so `check` reports the program a skill runs and the deployer's own git is never started through cmd.exe."""
    return executable_locator.find_program(name)


# A lookup found a program's name only as shell scripts; ejryan89-skill-core's locator raises it, naming each.
ShellScriptsOnly = executable_locator.ShellScriptsOnly


# Copilot CLI's name in a refusal, and what to install for it as a program, as the Copilot code-review host words them.
COPILOT_LABEL = executable_locator.COPILOT_LABEL
COPILOT_PROGRAM_INSTALL = executable_locator.COPILOT_PROGRAM_INSTALL


def find_only_program(name: str, label: str, install: str) -> str | None:
    """`name` as a skill that starts it with arguments it does not control finds it, by ejryan89-skill-core's
    `find_only_program`, that skill's own lookup, so `check` reports what the skill finds: a program that is no shell
    script, or None for none at all, and ShellScriptsOnly, raised, naming `label`, each script, and `install`, for a
    host whose only `name` is a shell script."""
    return executable_locator.find_only_program(name, label, install)


def find_bash() -> str | None:
    """Find the Bash that checks rendered scripts: on Windows Git for Windows' Bash, never another bash on PATH, such
    as WSL's, and elsewhere the system's, the first bash on PATH. On Windows GIT_BASH, then Git under the Program Files
    folder, each only when its variable names an absolute path, so no Bash is found relative to the working directory,
    then the Bash beside the git the locator finds. Nothing at a place, or something other than a file, passes to the
    next; one whose stat fails is refused, never passed over for another Bash."""
    if not WINDOWS:
        return find_executable("bash")
    configured = executable_locator.environment_path("GIT_BASH")
    if configured is not None and _is_bash(configured, "GIT_BASH"):
        return str(configured)
    program_files = executable_locator.environment_path("PROGRAMFILES")
    candidate = None if program_files is None else program_files / "Git" / "bin" / "bash.exe"
    if candidate is not None and _is_bash(candidate, "PROGRAMFILES"):
        return str(candidate)
    return _bash_beside_git()


def _is_bash(candidate: Path, named_by: str) -> bool:
    """Whether a file is at the place `named_by` names for Bash: False for nothing or something else there, and the
    deployer's refusal naming the path and the reason for a stat that fails."""
    try:
        return file_presence.is_present(candidate)
    except file_presence.NotAFile:
        return False
    except OSError as exc:
        raise os_error(exc, f"read the Bash {named_by} names") from exc


def _bash_beside_git() -> str | None:
    """Locate the Bash shipped with the git the locator finds, as Scoop and per-user Git installs place it. Something
    other than a file there is no Bash, and a path whose metadata cannot be read raises its OSError. A git that cannot
    name its exec path is refused with its reason, never read as no Bash beside it; only no git at all is none."""
    git = find_program("git")
    if git is None:
        return None
    # stderr apart, so a warning git prints is never read as the path, and a failure's reason is git's own.
    result = run_tool([git, "--exec-path"], separate_errors=True)
    if result.returncode != 0:
        reason = flat_text(result.errors) or "it printed no reason"
        raise DeployError(
            f"ERROR: Could not find the Bash beside {normalize(git)}: git --exec-path failed with exit status "
            f"{result.returncode}: {reason}",
            "Put right what Git reports, or set GIT_BASH to the absolute path of Git Bash, then retry.",
        )
    # Git for Windows reports <root>/mingw64/libexec/git-core; its Bash is <root>/bin/bash.exe.
    parents = Path(output_line(result.output)).parents
    if len(parents) < 3:
        return None
    candidate = parents[2] / "bin" / "bash.exe"
    try:
        found = file_presence.is_present(candidate)
    except file_presence.NotAFile:
        return None
    return str(candidate) if found else None


def find_powershell() -> str | None:
    """PowerShell 7, or on Windows Windows PowerShell when it is not installed, found by the locator."""
    if not WINDOWS:
        return find_executable("pwsh")
    return find_executable("pwsh") or find_executable("powershell")


def find_on_path(name: str, search_path: str) -> str | None:
    """The first program `name` runs on exactly this PATH value, by ejryan89-skill-core's walk of PATH: never the
    caller's own PATH, no link folder, and never the working directory, which `shutil.which` searches first on
    Windows."""
    return next(iter(executable_locator.path_programs(name, search_path)), None) if search_path else None


def find_pwsh(search_path: str) -> str | None:
    """Find PowerShell 7 on exactly this PATH value; never Windows PowerShell, and never the caller's own PATH."""
    return find_on_path("pwsh", search_path)


class HiddenWindow(TypedDict, total=False):
    """The subprocess.run keyword hidden_window gives, typed so that `**hidden_window()` checks as that keyword."""

    creationflags: int


def hidden_window() -> HiddenWindow:
    """Keyword arguments for subprocess.run that start a console program without a window of its own.

    A hook runs without a console on Windows, so a console program it starts would otherwise flash a window. Elsewhere
    a program opens no window by starting, so there are none.
    """
    return {"creationflags": job_tree.CREATE_NO_WINDOW} if WINDOWS else {}


def install_hint(tool: str) -> str:
    return INSTALL_HINTS[tool]


# Windows reports a process that an exception or another process ended, rather than the program itself, by an NTSTATUS
# whose severity bits put it at 0x80000000 or above, read unsigned as Python reads every exit code here. A program's
# own exit code stays below it, as Bash's, which is at most 255, does. Git Bash ended with 0x80000004 on the hosted
# runners before it printed anything.
TERMINATION_STATUS_FLOOR = 0x80000000


def termination_status(returncode: int) -> str | None:
    """How a process was ended by an exception or by another process rather than by the program, or None for a
    program's own exit code: on Windows the status in hexadecimal, and elsewhere the signal, which Python reports as
    the negated signal number, by its name."""
    if not WINDOWS:
        if returncode >= 0:
            return None
        try:
            return signal.Signals(-returncode).name
        except ValueError:
            return f"signal {-returncode}"
    return f"0x{returncode:08X}" if returncode >= TERMINATION_STATUS_FLOOR else None


@dataclass(frozen=True)
class ToolResult:
    """A tool's exit status and what it printed: stdout and stderr together in `output`, or, when run_tool was asked
    to keep them apart, stdout in `output` and stderr in `errors`."""

    returncode: int
    output: str
    errors: str = ""


def command_line_length(arguments: list[str]) -> int:
    """The characters these arguments take on a command line, quoting included, as run_tool passes them."""
    import subprocess

    return len(subprocess.list2cmdline(arguments))


def process_tree(*, memory_limit: int | None = None, own_group: bool = False) -> ProcessTree:
    """A tree for one command and every process it starts, which ends them all when it is left: ejryan89-skill-core's, a
    job object on Windows and a process group elsewhere. A caller that starts the command itself starts it with the
    tree's start_options.

    On Windows, `memory_limit` bounds the bytes each process of the job may commit, so an allocation past it is
    refused, which Python raises as MemoryError, and `own_group` starts the command in a process group of its own, so
    a Ctrl-C at the console reaches the caller and not the command or any process it starts. Elsewhere the tree bounds
    no memory, which memory_bounded's command does on Linux, and the command always leads a session of its own, which a
    Ctrl-C at the terminal does not reach, so both change nothing there."""
    if sys.platform == "win32":
        return job_tree.JobTree(memory_limit=memory_limit, own_group=own_group)
    return job_tree.process_tree()


# A program that lowers the data each process of the command after it may hold, RLIMIT_DATA, to the bytes its first
# argument gives, then becomes that command, keeping its process ID, so every process it starts inherits the bound.
# RLIMIT_DATA counts a process's heap and each private mapping it can write, and not address space reserved and never
# written, as .NET's runtime reserves, so pwsh starts under it where RLIMIT_AS ends it.
MEMORY_LAUNCHER = (
    "import os, resource, sys; "
    "limit = int(sys.argv[1]); "
    "resource.setrlimit(resource.RLIMIT_DATA, (limit, limit)); "
    "os.execvp(sys.argv[2], sys.argv[2:])"
)


def memory_bounded(command: Sequence[str], limit: int) -> list[str]:
    """`command`, started so that each of its processes may hold at most `limit` bytes of data where the command line
    bounds it: on Linux through MEMORY_LAUNCHER, where an allocation past the bound is refused, which Python raises as
    MemoryError. Windows has no limit a process's children inherit without a job object, so there the command runs as
    given, and `process_tree(memory_limit=limit)` bounds the memory each of its processes may commit. macOS refuses to
    lower RLIMIT_DATA and enforces no data limit, so there the command runs as given, bounded by its caller's time
    limit alone."""
    if sys.platform != "linux":
        return list(command)
    return [sys.executable, "-I", "-B", "-c", MEMORY_LAUNCHER, str(limit), *command]


class ToolTimedOut(DeployError):
    """A tool did not finish within its deadline, so it was ended with every process it started."""

    def __init__(self, program: str, seconds: float) -> None:
        name = Path(program).name
        super().__init__(
            f"ERROR: {name} did not finish within {seconds:g} seconds, the deadline TOOL_DEADLINE_SECONDS in "
            "deployer/platform_support.py sets, so it was ended with every process it started.",
            f"The tool was {normalize(program)}. Run it by itself to see whether it finishes, then retry.",
            see_recovery(TOOL_DEADLINE_SECTION),
        )
        self.program = program
        self.seconds = seconds


def run_tool(
    arguments: list[str],
    environment: dict[str, str] | None = None,
    *,
    timeout: float | None = None,
    separate_errors: bool = False,
    index_file: Path | None = None,
    cwd: Path | None = None,
) -> ToolResult:
    """Run a tool with stdout and stderr captured through files, never inherited pipes, within a deadline.

    Both streams share one file, so `output` holds them in the order printed, unless `separate_errors` asks for stderr
    in `errors` alone, for a caller whose answer is stdout and whose reason for a failure is stderr, such as git's.

    The tool and every process it starts are held in one process tree, which ends them all once it has finished: a
    Windows job object allows no breakaway, and a process group holds every process that does not start a session or
    group of its own. Its environment is this process's without git's repository-selecting variables, so a git it runs,
    such as the source commit's, reads the checkout it names, with `environment` added, and, as for every command
    bounded_process's `run_bounded` starts, without git's trace and stream-moving variables and with trace2's targets
    set to 0 (`command_environment`), so a trace never turns git's quiet no into a failure; with `index_file`, a git it
    runs reads and writes that index, as bounded_process's `run_bounded` sets it, and no `environment` can. With
    `cwd`, the tool runs in that directory.
    Raises ToolTimedOut when it has not finished within `timeout` seconds, TOOL_DEADLINE_SECONDS unless given, and
    DeployError when it cannot be held with the processes it starts.
    """
    import subprocess
    import tempfile

    seconds = TOOL_DEADLINE_SECONDS if timeout is None else timeout
    merged = without_repository_variables(os.environ)
    if environment:
        merged.update(environment)
    # MSYS tools can reject inherited anonymous pipes with a spurious text/binary mode error.
    with tempfile.TemporaryFile() as captured, tempfile.TemporaryFile() as errors:
        stderr = errors if separate_errors else captured
        try:
            finished = run_bounded(
                arguments,
                seconds,
                stdout=captured,
                stderr=stderr,
                env=merged,
                tree=process_tree(),
                index_file=index_file,
                cwd=cwd,
            )
        except subprocess.TimeoutExpired:
            raise ToolTimedOut(arguments[0], seconds) from None
        except JobRefused as exc:
            raise DeployError(
                f"ERROR: {Path(arguments[0]).name} could not be run with an end to every process it starts: {exc}.",
                f"The tool was {normalize(arguments[0])}. Check that it runs by itself, then retry.",
            ) from exc
        captured.seek(0)
        errors.seek(0)
        return ToolResult(
            finished.returncode, captured.read().decode("utf-8", "replace"), errors.read().decode("utf-8", "replace")
        )


# Whether a process is running and when it started, which the lock judges a holder by: ejryan89-skill-core's one probe,
# which the code-review pipeline also uses, and which reports a process it cannot read as running.
ProcessStatus = process_identity.ProcessStatus


def current_process_id() -> int:
    return os.getpid()


# Filesystem writes that tests/run_validation.py allows outside deployer/fsops.py, with the reason.
FSOPS_ALLOWED = {
    "tempfile.TemporaryFile": "run_tool captures a tool's output in an unnamed file under the system temporary "
    "directory, outside every managed root, which closing it deletes; it changes no deployed state",
}


def process_status(pid: int) -> ProcessStatus:
    """Report whether a process is running and, when readable, its start time."""
    return process_identity.process_status(pid)
