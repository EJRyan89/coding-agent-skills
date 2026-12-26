"""The fault corpus's runs of a file a command reads, there but not readable: every driver's, judged by
fault_check.check. No file mode stops root on Linux and macOS, so these runs are skipped for root there.

fault_check.py describes a run and how it is judged; test_faults.py holds the coverage and the harness's own tests.
"""

from __future__ import annotations

import pytest
from fault_check import check, run_ids, runs_of
from fault_table import UNREADABLE, Driver
from test_permission_denial import can_deny_access

RUNS = runs_of(UNREADABLE)
# Leaves out a run whose fault refuses root nothing on Linux and macOS, where no mode stops root.
DENIABLE = pytest.mark.skipif(not can_deny_access(), reason="a mode refuses root nothing on Linux and macOS")

SKIP_ALLOWED = {
    "<module>": "DENIABLE leaves out, for root on Linux and macOS, a run whose fault refuses root nothing there, so "
    "that its outcome never depends on who runs it, as test_permission_denial.can_deny_access reads the user",
}


@DENIABLE
@pytest.mark.parametrize(("driver", "fault", "path"), RUNS, ids=run_ids(RUNS))
def test_each_command_refuses_a_file_it_reads_that_it_cannot_read(driver: Driver, fault: str, path: str | None) -> None:
    check(driver, fault, path)
