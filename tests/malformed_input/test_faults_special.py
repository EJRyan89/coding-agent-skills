"""The fault corpus's runs of a FIFO with no writer in the place of a file a command reads: every driver's, judged by
fault_check.check. Opening one waits for a writer that never comes, so a command that opens the file before it checks
what the file is hangs, and the run fails at its time limit. A command that reads something other than a file there as
an answer, as its driver's `not_run` says of a directory, is held to ending alone. Windows has no FIFO, so the runs are
skipped there.

fault_check.py describes a run and how it is judged; test_faults.py holds the coverage and the harness's own tests.
"""

from __future__ import annotations

import sys

import pytest
from fault_check import check, run_ids, runs_of
from fault_table import FIFO, Driver

RUNS = runs_of(FIFO)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no FIFO to put in a file's place")
@pytest.mark.parametrize(("driver", "fault", "path"), RUNS, ids=run_ids(RUNS))
def test_each_command_refuses_a_fifo_in_a_file_s_place_without_opening_it(
    driver: Driver, fault: str, path: str | None
) -> None:
    check(driver, fault, path)
