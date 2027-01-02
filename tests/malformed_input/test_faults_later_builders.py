"""The fault corpus's runs of one later git command that fails, and of a disk that fills before one of a command's later
changes, for the tools whose every run builds repositories or plugins, judged by later_faults.check.

later_faults.py describes the runs, how each is judged, and the groups of entry points, one to a suite;
test_later_faults.py holds the harness's own tests.
"""

from __future__ import annotations

import pytest
from fault_check import run_ids
from fault_table import Driver
from later_faults import BUILDERS, check, runs

RUNS = runs(BUILDERS)


@pytest.mark.parametrize(("driver", "fault", "path"), RUNS, ids=run_ids(RUNS))
def test_each_command_says_what_failed_and_what_it_had_changed(driver: Driver, fault: str, path: str | None) -> None:
    check(driver, fault, path)
