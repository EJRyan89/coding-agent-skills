"""Every recorded reader's output on its forms matches its record, beside the malformed-input harness.

The harness in this folder holds each reader to its refusals on malformed input; tools/reader_outputs.py records what
each reader it names returns on its forms, a grid of the reader's constructs and the reproductions of its past defects,
under tests/fixtures/reader-outputs/. This suite fails while a record differs from what its reader returns now, naming
the reader and the forms whose output moved, a past defect's reproduction first, up to NAMED_MOVES of them and then how
many more, so a change to a reader shows the outputs it moves, and the record's diff shows every one.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools import reader_outputs


class ReaderOutputTests(unittest.TestCase):
    def test_each_recorded_reader_returns_what_its_record_holds(self) -> None:
        self.assertEqual([], reader_outputs.problems(reader_outputs.REPOSITORY_ROOT))
