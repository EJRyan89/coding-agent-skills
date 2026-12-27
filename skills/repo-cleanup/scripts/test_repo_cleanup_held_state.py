"""held_state, which keeps a worktree when Git cannot say what removing it would lose, against a Git that answers
from a table."""

from __future__ import annotations

import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import file_presence
import repo_cleanup as rc
from git_client import GitClient, GitResult
from test_repo_cleanup import GIT_CONFIG, CleanupTestCase, stat_failing_at
from tree_removal import remove_tree

# The settings conftest.py adds to the global configuration of every home this suite's git runs in.
git_config = GIT_CONFIG


class HeldStateTests(CleanupTestCase):
    """held_state keeps a worktree when Git cannot say what its removal would lose, as its docstring says."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.worktree = Path(tempfile.mkdtemp(prefix="repo cleanup held ")).resolve()
        self.addCleanup(remove_tree, self.worktree)
        (self.worktree / "marked.txt").write_text("edited\n", encoding="utf-8")

    def held(self, answers: Mapping[str, GitResult]) -> str:
        """held_state against a Git that answers each subcommand from `answers`, by its name."""

        def answering(command: Sequence[str], timeout: float, *, input_bytes: bytes | None = None) -> GitResult:
            return next(answer for name, answer in answers.items() if name in command)

        return rc.held_state(rc.Services(git=GitClient(answering, input_runner=answering)), str(self.worktree))

    def answers(self, **changed: GitResult) -> dict[str, GitResult]:
        """What a worktree with no operation under way, no refs of its own, and one marked file answers."""
        markers = "".join(f"{self.worktree / 'git' / marker}\n" for marker, _ in rc.OPERATION_MARKERS)
        listed = f"S 100644 {'a' * 40} 0\tmarked.txt\0"
        return {
            "rev-parse": GitResult(0, markers, ""),
            "for-each-ref": GitResult(0, "", ""),
            "ls-files": GitResult(0, listed, ""),
            "hash-object": GitResult(0, f"{'a' * 40}\n", ""),
            **{name.replace("_", "-"): answer for name, answer in changed.items()},
        }

    def test_however_many_and_long_the_marked_paths_no_command_outgrows_a_command_line_and_each_edit_is_named(
        self,
    ) -> None:
        for count in (1, 300):
            paths = [f"{'folder/' * 48}{number:04}.txt" for number in range(count)]
            # Each file's object is its number, and the last one's is not the index's.
            objects = [f"{number + 1:040x}" for number in range(count)]
            indexed = [*objects[:-1], "f" * 40]
            listed = "".join(f"S 100644 {held} 0\t{path}\0" for held, path in zip(indexed, paths, strict=True))
            answers = {
                "ls-files": listed,
                "--no-filters": f"{objects[-1]}\n",
                "hash-object": "".join(f"{name}\n" for name in objects),
            }
            hashed: list[str] = []

            def run(
                command: Sequence[str],
                timeout: float,
                *,
                input_bytes: bytes | None = None,
                answers: dict[str, str] = answers,
                hashed: list[str] = hashed,
            ) -> GitResult:
                self.assertLess(len(subprocess.list2cmdline(command)), 32_767)
                if input_bytes is not None:
                    hashed += [line.strip('"') for line in input_bytes.decode("utf-8").splitlines()]
                return GitResult(0, next(answer for word, answer in answers.items() if word in command), "")

            with (
                self.subTest(count),
                mock.patch.object(file_presence, "is_occupied", return_value=True),
                mock.patch.object(rc, "is_plain_file", return_value=True),
            ):
                services = rc.Services(git=GitClient(run, input_runner=run))
                self.assertEqual([paths[-1]], rc.hidden_edits(services, str(self.worktree)))
                # The one the first hash leaves in doubt is hashed again, by its own bytes.
                self.assertEqual([*paths, paths[-1]], hashed)

    def test_a_worktree_git_answers_for_in_full_holds_nothing(self) -> None:
        self.assertEqual("", self.held(self.answers()))

    def test_each_failure_of_git_to_say_keeps_the_worktree_with_why(self) -> None:
        lost = "cannot be read for what its removal would lose: "
        cases = {
            "a failing git": (
                {"rev_parse": GitResult(128, "", "fatal: not a git repository")},
                f"git rev-parse failed in {self.worktree}: fatal: not a git repository",
            ),
            "a marker left unnamed": (
                {"rev_parse": GitResult(0, f"{self.worktree / 'git' / 'BISECT_START'}\n", "")},
                f"git rev-parse did not name each operation marker of worktree {self.worktree}",
            ),
            "a marked file left unhashed": (
                {"hash_object": GitResult(0, "", "")},
                f"git hash-object did not hash each marked file of worktree {self.worktree}",
            ),
        }
        for name, (changed, why) in cases.items():
            with self.subTest(name):
                self.assertEqual(lost + why, self.held(self.answers(**changed)))

    def test_an_operation_marker_whose_stat_fails_keeps_the_worktree_with_why(self) -> None:
        lost = "cannot be read for what its removal would lose: "
        for marker, label in rc.OPERATION_MARKERS:
            with self.subTest(label, marker=marker):
                located = self.worktree / "git" / marker
                with stat_failing_at(located):
                    held = self.held(self.answers())
                self.assertEqual(
                    f"{lost}cannot tell whether the operation marker {located} of worktree {self.worktree} is there: "
                    f"[Errno 13] Permission denied: {str(located)!r}",
                    held,
                )
