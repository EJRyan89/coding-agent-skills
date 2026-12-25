"""The one runner the dotnet-format skill starts the .NET SDK and the dotnet-format global tool through, and the effects
its entry points take from it, replaceable in tests.

It names no program: an entry point that starts one builds the command and declares RUNS_REPOSITORY_CODE, since every
start of either program in a repository's folder runs what that repository names.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

from bounded_process import run_bounded
from executable_locator import find_program, located_command


@dataclass(frozen=True)
class Completed:
    returncode: int
    output: bytes
    timed_out: bool = False


Runner = Callable[[Sequence[str], Path, float], Completed]


# The functions that start a command whose program tests/run_validation.py cannot read here, with the reason.
COMMANDS_ALLOWED = {
    "subprocess_runner": "the default runner of Services, which runs the dotnet or dotnet-format command"
    " run_dotnet_format.command() builds, and the dotnet msbuild command msbuild_packages.evaluated_reference builds;"
    " the policy reads the programs there",
}


def subprocess_runner(arguments: Sequence[str], cwd: Path, timeout: float) -> Completed:
    """Run the command with no stdin and every prompt off, and return its exit code and output.

    Its stdout and stderr go together, in the order written, to a file rather than a pipe, so a build host it leaves
    running cannot hold the time limit, and what it wrote is kept when it does not finish. The program runs at the
    path ejryan89-skill-core's locator finds, the one `deploy.py check` reports and `Services.which` found.
    """
    with tempfile.TemporaryFile() as output:
        try:
            result = run_bounded(located_command(arguments), timeout, stdout=output, stderr=output, cwd=cwd)
        except subprocess.TimeoutExpired:
            output.seek(0)
            return Completed(-1, output.read(), timed_out=True)
        output.seek(0)
        return Completed(result.returncode, output.read())


@dataclass
class Services:
    """External effects, replaceable in tests."""

    run: Runner = subprocess_runner
    which: Callable[[str], str | None] = field(default=find_program)
    clock: Callable[[], float] = field(default=time.monotonic)
