"""Regression tests for the one reader of how a process ended."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from process_exit import stated_exit, termination_status

# Every platform's Python names these two signals, so no expected value here depends on the platform the suite runs on.
SIGNALS = {-15: "SIGTERM", -2: "SIGINT", -250: "signal 250"}
WINDOWS_STATUSES = {2_147_483_648: "0x80000000", 2_147_483_652: "0x80000004", 3_221_225_477: "0xC0000005"}
# 137 is a shell's own exit after its child was ended by a signal, and 2147483647 the last code below the floor.
OWN_EXITS = (0, 1, 2, 127, 137, 255, 2_147_483_647)


@pytest.mark.parametrize(("returncode", "status"), [*SIGNALS.items(), *WINDOWS_STATUSES.items()])
def test_a_signal_and_a_windows_status_are_named_beside_the_code_on_every_platform(
    returncode: int, status: str
) -> None:
    assert termination_status(returncode) == status
    assert stated_exit(returncode) == f"{returncode} (status {status})"


@pytest.mark.parametrize("returncode", OWN_EXITS)
def test_a_program_s_own_exit_is_the_number_alone(returncode: int) -> None:
    assert termination_status(returncode) is None
    assert stated_exit(returncode) == str(returncode)


def test_a_process_a_signal_or_a_status_ended_is_named_from_the_code_python_reports() -> None:
    # os._exit(-1073741819) gives 0xC0000005 on Windows, where terminate() gives an exit of 1.
    ending, status = (
        ("os._exit(-1073741819)", "0xC0000005")
        if sys.platform == "win32"
        else ("os.kill(os.getpid(), signal.SIGTERM)", "SIGTERM")
    )
    finished = subprocess.run([sys.executable, "-I", "-c", f"import os, signal; {ending}"], check=False)
    assert termination_status(finished.returncode) == status
