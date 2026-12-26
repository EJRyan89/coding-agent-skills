"""The fault corpus's runs of a symbolic link to nothing in the place of a file a command reads: every driver's,
judged by fault_check.check. A link to nothing reads as the file missing, so a command that refuses a missing file
refuses it alike, one that reads a missing file as absent reads it so, and no command writes through the link to
create the file it leads to. The runs are skipped where Windows lets the account make no link.

fault_check.py describes a run and how it is judged; test_faults.py holds the coverage and the harness's own tests.
"""

from __future__ import annotations

import pytest
from fault_check import check, run_ids, runs_of
from fault_table import LINK_TO_NOTHING, Driver
from test_permission_denial import makes_file_links

RUNS = runs_of(LINK_TO_NOTHING)
# Leaves out a run whose link Windows does not let this account make.
LINKABLE = pytest.mark.skipif(not makes_file_links(), reason="Windows withholds the privilege a link needs")

SKIP_ALLOWED = {
    "<module>": "LINKABLE leaves out the runs where test_permission_denial.makes_file_links finds that Windows "
    "withholds the privilege a symbolic link needs, as it does from an account outside Developer Mode and not elevated",
}


@LINKABLE
@pytest.mark.parametrize(("driver", "fault", "path"), RUNS, ids=run_ids(RUNS))
def test_each_command_reads_a_link_to_nothing_as_the_file_missing_and_never_writes_through_it(
    driver: Driver, fault: str, path: str | None
) -> None:
    check(driver, fault, path)
