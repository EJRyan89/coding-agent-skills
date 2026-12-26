"""The fault corpus's runs of a regular file in the place of a folder a command reads, locks, or removes: every folder a
driver names, judged by fault_check.check. The command refuses it, naming it, and the file keeps its text: a store it
read through is never taken for one that is not there, and a lock's or a record's folder is never removed as one left
behind.

fault_check.py describes a run and how it is judged; test_faults.py holds the coverage and the harness's own tests.
"""

from __future__ import annotations

import pytest
from fault_check import check, run_ids, runs_of
from fault_table import FILE_FOR_FOLDER, Driver

RUNS = runs_of(FILE_FOR_FOLDER)


@pytest.mark.parametrize(("driver", "fault", "path"), RUNS, ids=run_ids(RUNS))
def test_each_command_refuses_a_file_in_a_folder_s_place_and_keeps_it(
    driver: Driver, fault: str, path: str | None
) -> None:
    check(driver, fault, path)
