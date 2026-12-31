"""Regression suite for tools/audit_rules.py: core's byte-for-byte copy of audit-skill's judgment rules."""

from __future__ import annotations

import contextlib
import io
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import override

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))

import review_runtime
from filling_disk import filling_disk
from presence_denial import denied as stat_denied
from text_lines import program_lines

from tools import audit_rules

JUDGMENT = "skills/audit-skill/references/judgment.md"
DELEGATION = "skills/audit-skill/references/delegation-and-model.md"
JUDGMENT_COPY = "skills/ejryan89-code-review-core/references/skill-audit/judgment.md"
DELEGATION_COPY = "skills/ejryan89-code-review-core/references/skill-audit/delegation-and-model.md"
# Bytes a transform could change: a byte order mark, a CRLF, a character outside ASCII, and no final newline.
RULES = b"\xef\xbb\xbf# Judgment\r\n\n- **MUST FIX** \xe2\x80\x94 a rule"
WRITE = "run python tools/audit_rules.py --write"
PROGRAM = Path(__file__).resolve().parents[2] / "tools" / "audit_rules.py"


def start(*argv: str, cwd: Path, encoding: str = "utf-8") -> subprocess.CompletedProcess[bytes]:
    """The program started as a user's shell starts it: no PYTHONPATH, from a folder outside the checkout, the console
    encoding `encoding`, and a terminal wide enough that argparse wraps no help line."""
    environment = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    environment.update(PYTHONIOENCODING=encoding, COLUMNS="200")
    return subprocess.run(
        [sys.executable, "-B", str(PROGRAM), *argv], cwd=cwd, env=environment, capture_output=True, check=False
    )


class AuditRulesTestCase(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="audit-rules-test.")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "Repo With Spaces"
        self.write("source.json", b"{}\n")
        (self.root / ".claude" / "skills").mkdir(parents=True)
        self.write(JUDGMENT, RULES)
        self.write(DELEGATION, RULES.replace(b"Judgment", b"Delegation"))

    def write(self, relative: str, data: bytes) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def read(self, relative: str) -> bytes:
        return (self.root / relative).read_bytes()

    def run_main(self, *argv: str) -> tuple[int, str]:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = audit_rules.main([*argv, "--root", str(self.root)])
        return code, output.getvalue()

    def test_the_copies_sit_where_the_skill_audit_profile_names_its_files(self) -> None:
        self.assertEqual({JUDGMENT: JUDGMENT_COPY, DELEGATION: DELEGATION_COPY}, audit_rules.COPIES)
        self.assertEqual(
            {"skill-audit": ("skill-audit/judgment.md", "skill-audit/delegation-and-model.md")},
            review_runtime.SUITE_PROFILE_FILES,
        )
        references = "skills/ejryan89-code-review-core/references/"
        self.assertEqual(
            [JUDGMENT_COPY, DELEGATION_COPY],
            [references + relative for relative in review_runtime.SUITE_PROFILE_FILES["skill-audit"]],
        )

    def test_write_copies_each_rule_file_byte_for_byte_and_check_then_passes(self) -> None:
        self.assertEqual((0, f"WROTE {JUDGMENT_COPY}\nWROTE {DELEGATION_COPY}\n"), self.run_main("--write"))
        self.assertEqual(RULES, self.read(JUDGMENT_COPY))
        self.assertEqual(self.read(DELEGATION), self.read(DELEGATION_COPY))
        self.assertEqual((0, ""), self.run_main())

    @unittest.skipIf(sys.platform == "win32", "Windows keeps no permission bits beyond the read-only flag")
    def test_a_written_copy_is_readable_by_everyone_as_a_tracked_file_never_owner_only(self) -> None:
        self.write(JUDGMENT_COPY, b"stale\n")
        self.run_main("--write")
        for copy in (JUDGMENT_COPY, DELEGATION_COPY):
            self.assertEqual(0o644, stat.S_IMODE((self.root / copy).stat().st_mode), copy)

    def test_a_current_copy_is_left_alone(self) -> None:
        self.run_main("--write")
        before = (self.root / JUDGMENT_COPY).stat().st_mtime_ns, (self.root / DELEGATION_COPY).stat().st_mtime_ns
        self.assertEqual((0, ""), self.run_main("--write"))
        after = (self.root / JUDGMENT_COPY).stat().st_mtime_ns, (self.root / DELEGATION_COPY).stat().st_mtime_ns
        self.assertEqual(before, after)

    def test_check_reports_a_missing_copy_and_writes_nothing(self) -> None:
        self.assertEqual(
            (1, f"STALE {JUDGMENT_COPY} is missing; {WRITE}\nSTALE {DELEGATION_COPY} is missing; {WRITE}\n"),
            self.run_main(),
        )
        self.assertFalse((self.root / JUDGMENT_COPY).exists())

    def test_an_edit_to_audit_skill_s_rules_makes_the_copy_stale_until_written(self) -> None:
        self.run_main("--write")
        self.write(JUDGMENT, RULES + b"\n- **SUGGESTION** \xe2\x80\x94 another rule\n")
        self.assertEqual(
            (1, f"STALE {JUDGMENT_COPY} differs from {JUDGMENT}; edit {JUDGMENT}, not the copy, then {WRITE}\n"),
            self.run_main(),
        )
        self.assertEqual((0, f"WROTE {JUDGMENT_COPY}\n"), self.run_main("--write"))
        self.assertEqual(self.read(JUDGMENT), self.read(JUDGMENT_COPY))

    def test_an_edit_to_the_copy_is_stale_and_written_over(self) -> None:
        self.run_main("--write")
        self.write(DELEGATION_COPY, self.read(DELEGATION).replace(b"\r\n", b"\n"))
        self.assertEqual(
            (1, f"STALE {DELEGATION_COPY} differs from {DELEGATION}; edit {DELEGATION}, not the copy, then {WRITE}\n"),
            self.run_main(),
        )
        self.assertEqual((0, f"WROTE {DELEGATION_COPY}\n"), self.run_main("--write"))
        self.assertEqual(self.read(DELEGATION), self.read(DELEGATION_COPY))

    def test_a_read_only_copy_is_refused_before_the_copy_ahead_of_it_is_written(self) -> None:
        for copy in (JUDGMENT_COPY, DELEGATION_COPY):
            self.write(copy, b"stale\n")
        locked = self.root / DELEGATION_COPY
        locked.chmod(0o444)
        self.addCleanup(locked.chmod, 0o644)
        with self.assertRaisesRegex(PermissionError, "read-only"):
            list(audit_rules.write(self.root))
        self.assertEqual((b"stale\n", b"stale\n"), (self.read(JUDGMENT_COPY), self.read(DELEGATION_COPY)))

    def test_a_write_that_fails_after_another_names_the_copy_already_written(self) -> None:

        errors = io.StringIO()
        with filling_disk(), contextlib.redirect_stderr(errors):
            result = self.run_main("--write")
        self.assertEqual((2, f"WROTE {JUDGMENT_COPY}\n"), result)
        self.assertEqual("FAILED the disk is full\n", errors.getvalue())
        self.assertFalse((self.root / DELEGATION_COPY).exists())

    def test_a_missing_source_is_reported_never_copied_as_an_empty_file(self) -> None:
        (self.root / JUDGMENT).unlink()
        self.assertEqual(
            (1, f"WROTE {DELEGATION_COPY}\nSTALE {JUDGMENT} is missing, so {JUDGMENT_COPY} has nothing to copy\n"),
            self.run_main("--write"),
        )
        self.assertFalse((self.root / JUDGMENT_COPY).exists())

    @unittest.skipIf(
        sys.platform == "win32", "a symbolic link needs a privilege there, and only work on this repository runs this"
    )
    def test_a_copy_that_is_a_link_to_nothing_is_written_in_the_link_s_place_never_through_it(self) -> None:
        target = self.root.parent / "elsewhere" / "judgment.md"
        target.parent.mkdir()
        (self.root / JUDGMENT_COPY).parent.mkdir(parents=True)
        (self.root / JUDGMENT_COPY).symlink_to(target)
        self.assertEqual((0, f"WROTE {JUDGMENT_COPY}\nWROTE {DELEGATION_COPY}\n"), self.run_main("--write"))
        self.assertFalse((self.root / JUDGMENT_COPY).is_symlink())
        self.assertEqual(RULES, self.read(JUDGMENT_COPY))
        self.assertFalse(target.exists())

    @unittest.skipIf(
        sys.platform == "win32", "a symbolic link needs a privilege there, and only work on this repository runs this"
    )
    def test_a_copy_that_is_a_link_to_a_file_is_written_in_the_link_s_place_never_through_it(self) -> None:
        # A link a branch commits at a copy's path, leading to a file outside the checkout, was written through, so
        # --write overwrote that file wherever it was.
        target = self.root.parent / "elsewhere" / "judgment.md"
        target.parent.mkdir()
        target.write_bytes(b"not the rules\n")
        (self.root / JUDGMENT_COPY).parent.mkdir(parents=True)
        (self.root / JUDGMENT_COPY).symlink_to(target)
        self.assertEqual((0, f"WROTE {JUDGMENT_COPY}\nWROTE {DELEGATION_COPY}\n"), self.run_main("--write"))
        self.assertFalse((self.root / JUDGMENT_COPY).is_symlink())
        self.assertEqual(RULES, self.read(JUDGMENT_COPY))
        self.assertEqual(b"not the rules\n", target.read_bytes())
        self.assertEqual((0, ""), self.run_main())

    @unittest.skipIf(
        sys.platform == "win32", "a symbolic link needs a privilege there, and only work on this repository runs this"
    )
    def test_a_link_at_a_folder_on_a_copy_s_path_fails_the_run_and_nothing_is_written_through_it(self) -> None:
        # A copy is written beside the others in its folder, so a link at that folder, or one above it, would put
        # every copy wherever it leads; --write names the link and writes nothing.
        elsewhere = self.root.parent / "elsewhere"
        elsewhere.mkdir()
        for linked in (
            "skills/ejryan89-code-review-core/references",
            "skills/ejryan89-code-review-core/references/skill-audit",
        ):
            with self.subTest(linked=linked):
                link = self.root / linked
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(elsewhere, target_is_directory=True)
                errors = io.StringIO()
                try:
                    with contextlib.redirect_stderr(errors):
                        self.assertEqual((2, ""), self.run_main("--write"))
                finally:
                    link.unlink()
                self.assertEqual(
                    f"FAILED {self.root / linked} is a link, which a write of a tracked file never goes through\n",
                    errors.getvalue(),
                )
                self.assertEqual([], list(elsewhere.rglob("*")))

    def test_a_file_a_stat_cannot_examine_fails_the_run_never_read_as_missing(self) -> None:
        self.run_main("--write")
        errors = io.StringIO()
        with stat_denied(self.root / JUDGMENT_COPY), contextlib.redirect_stderr(errors):
            code, printed = self.run_main()
        self.assertEqual((2, ""), (code, printed))
        self.assertTrue(errors.getvalue().startswith("FAILED "), errors.getvalue())

    def test_a_directory_that_is_no_checkout_is_a_usage_error(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            audit_rules.main(["--root", str(self.root.parent)])
        self.assertEqual(2, caught.exception.code)

    def test_the_program_starts_without_a_pythonpath_and_writes_the_copies(self) -> None:
        # Its own two sys.path entries are all it starts with: without the second, ejryan89-skill-core's scripts, the
        # program stops at `import atomic_file`, where the fault corpus's runner never sees it, since its own
        # sys.path already holds that folder.
        started = start("--write", "--root", str(self.root), cwd=self.root.parent)
        self.assertEqual(b"", started.stderr)
        self.assertEqual(
            (0, [f"WROTE {JUDGMENT_COPY}", f"WROTE {DELEGATION_COPY}"]),
            (started.returncode, program_lines(started.stdout.decode("utf-8"))),
        )
        self.assertEqual(RULES, self.read(JUDGMENT_COPY))

    def test_help_names_the_program_s_purpose_and_both_options(self) -> None:
        started = start("--help", cwd=self.root.parent)
        self.assertEqual((0, b""), (started.returncode, started.stderr))
        lines = program_lines(started.stdout.decode("utf-8"))
        self.assertEqual("usage: audit_rules.py [-h] [--write] [--root DIR]", lines[0])
        self.assertEqual(
            "Keep ejryan89-code-review-core's copy of audit-skill's judgment rules in step with audit-skill.", lines[2]
        )
        options = [line.split(maxsplit=1) for line in lines if line.startswith("  --")]
        self.assertEqual(
            [
                ["--write", "copy each missing or stale file from audit-skill"],
                [
                    "--root",
                    "DIR work on this checkout of the repository instead: a directory holding source.json and "
                    ".claude/skills, outside every skills directory",
                ],
            ],
            [[option, " ".join(rest.split())] for option, rest in options],
        )

    def test_a_refusal_naming_a_path_the_console_cannot_encode_is_written_as_utf_8(self) -> None:
        # run_main writes the program's output as UTF-8 whatever the console's encoding, so a usage error naming a
        # folder outside that encoding reads as the folder's name, never as Python's escape of it.
        elsewhere = self.root.parent / "caf\u00e9"
        elsewhere.mkdir()
        started = start("--root", str(elsewhere), cwd=self.root.parent, encoding="ascii")
        self.assertEqual((2, b""), (started.returncode, started.stdout))
        last = program_lines(started.stderr.decode("utf-8"))[-1]
        self.assertEqual(
            f"audit_rules.py: error: argument --root: {elsewhere} is not a checkout of this repository: it needs a "
            "source.json file and a .claude/skills directory",
            last,
        )
