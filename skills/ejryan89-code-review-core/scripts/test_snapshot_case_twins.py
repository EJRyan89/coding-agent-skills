"""A lazy snapshot judges two paths a case-insensitive file system would merge as a snapshot written whole does: each
path once, in git's order, by the path it is written at, and a binary file, written nowhere, takes no name. A file it
sets aside to fetch that has such a twin is read for the binary test alone, so the two snapshots of a commit keep and
leave out the same paths, and each path read takes the next blob of the size the tree lists. It drives the snapshot on
test_adversarial_inputs' scratch repositories.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator, Sequence
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import review_run
import review_runtime
from review_runtime import git_blob_reader, materialize_source_snapshot
from test_adversarial_inputs import REPOSITORY, AdversarialFixture, files, write_commit


class CaseTwinTests(AdversarialFixture):
    def test_a_lazy_snapshot_keeps_and_leaves_out_the_case_twins_a_whole_one_does(self) -> None:
        # A case twin is judged by the path the snapshot writes it at, and only once it is read: a changed PDF's text
        # is held in source-snapshot-text, never at the PDF's own path, and a binary file is written nowhere. A lazy
        # snapshot, which sets unchanged files aside to fetch, used to claim every path by its own name before reading
        # any, so it left out a twin the whole snapshot of the same commit keeps.
        pdf = b"%PDF-1.7 fixture\n"
        cases = {
            "an unchanged PDF before a changed twin": (
                {"Doc.pdf": pdf, "doc.pdf": pdf},
                ["doc.pdf"],
                {},
                {"Doc.pdf", "source-snapshot-text/doc.pdf.txt"},
            ),
            "a changed PDF before an unchanged twin": (
                {"Doc.pdf": pdf, "doc.pdf": pdf},
                ["Doc.pdf"],
                {},
                {"doc.pdf", "source-snapshot-text/Doc.pdf.txt"},
            ),
            "an unchanged binary file before a changed text twin": (
                {"Data.bin": b"\0binary", "data.bin": b"text\n"},
                ["data.bin"],
                {"Data.bin": "binary"},
                {"data.bin"},
            ),
            "a changed binary file before an unchanged text twin": (
                {"Data.bin": b"\0binary", "data.bin": b"text\n"},
                ["Data.bin"],
                {"Data.bin": "binary"},
                {"data.bin"},
            ),
            "two text twins": (
                {"Data.txt": b"one\n", "data.txt": b"two\n"},
                ["data.txt"],
                {"data.txt": "name-collision"},
                {"Data.txt"},
            ),
            "an unchanged binary file before a changed file in a folder twin": (
                {"Src/a.png": b"\0binary", "src/b.py": b"b = 1\n"},
                ["src/b.py"],
                {"Src/a.png": "binary"},
                {"src/b.py"},
            ),
            "an unchanged text file before a changed file in a folder twin": (
                {"Src/a.py": b"a = 1\n", "src/b.py": b"b = 1\n"},
                ["src/b.py"],
                {"src/b.py": "name-collision"},
                {"Src/a.py"},
            ),
        }
        for name, (tree, changed, excluded, kept) in cases.items():
            commit = write_commit(self.checkout, files(tree))
            for upfront in (None, lambda _path: False):
                with self.subTest(name, lazy=upfront is not None):
                    destination = self.root / f"{name} {upfront is None}"
                    with mock.patch.object(review_runtime, "extract", return_value=b"[p1 l1] text\n"):
                        snapshot = materialize_source_snapshot(
                            self.checkout, REPOSITORY, commit, destination, changed_paths=changed, upfront=upfront
                        )
                    self.assertEqual(excluded, snapshot["excluded_paths"])
                    self.assertEqual(kept, {*snapshot["source_hashes"], *snapshot.get("fetchable", {})})
                    # A twin is read for its binary test alone, never written, so it adds nothing to the snapshot's
                    # size: an unchanged one kept is fetched when asked for.
                    if upfront is not None:
                        self.assertFalse(set(snapshot["source_hashes"]) & (set(tree) - set(changed)))
                    documents = [path for path in changed if path.endswith(".pdf")]
                    self.assertEqual(dict.fromkeys(documents, "pdf"), snapshot.get("extracted", {}))

    def test_a_lazy_snapshot_of_every_kind_of_twin_holds_what_a_whole_one_holds(self) -> None:
        # One commit mixing every form a twin takes, each changed and unchanged: the lazy snapshot differs from the
        # whole one only in listing as fetchable a file the whole one writes.
        pdf = b"%PDF-1.7 fixture\n"
        tree = {
            "Doc.pdf": pdf,
            "doc.pdf": pdf,
            "Spec.PDF": pdf,
            "spec.pdf": pdf,
            "Data.bin": b"\0binary",
            "data.bin": b"text\n",
            "Blob.dat": b"text\n",
            "blob.dat": b"\0binary",
            "app/Service.py": b"one\n",
            "app/service.py": b"two\n",
            "Foo.IX.Test/.editorconfig": b"root = true\n",
            "Foo.iX.Test/Other.cs": b"class Other {}\n",
            "Lib": b"a file\n",
            "lib/inner.py": b"a folder's file\n",
            "Z/dot-claude/a.py/b.pdf": pdf,
            "z/.claude/a.py": b"A = 1\n",
            ".Claude/a.py": b"A = 1\n",  # two code files held in one folder in two spellings, neither changed
            ".claude/b.py": b"B = 2\n",
            "plain.py": b"x = 1\n",
        }
        changed = ["doc.pdf", "Spec.PDF", "data.bin", "blob.dat", "app/service.py", "Z/dot-claude/a.py/b.pdf"]
        commit = write_commit(self.checkout, files(tree))
        manifests = {}
        for upfront in (None, lambda _path: False):
            destination = self.root / f"every twin {upfront is None}"
            with mock.patch.object(review_runtime, "extract", return_value=b"[p1 l1] text\n"):
                manifests[upfront is None] = materialize_source_snapshot(
                    self.checkout, REPOSITORY, commit, destination, changed_paths=changed, upfront=upfront
                )
        whole, lazy = manifests[True], manifests[False]
        for field in ("excluded_paths", "extracted", "held"):
            with self.subTest(field=field):
                self.assertEqual(whole.get(field), lazy.get(field))
        self.assertEqual(set(whole["source_hashes"]), {*lazy["source_hashes"], *lazy["fetchable"]})
        unchanged = {review_runtime.held_code_path(path) or path for path in set(tree) - set(changed)}
        self.assertFalse(set(lazy["source_hashes"]) & unchanged, "an unchanged twin is read, never written")

    def test_a_path_set_aside_unread_whose_name_is_taken_refuses_the_snapshot(self) -> None:
        # Only a path no other can merge with is set aside unread, so its claim cannot fail; were the twins misjudged,
        # the lazy snapshot is not made, rather than leaving out a file the whole one holds.
        commit = write_commit(self.checkout, files({"App/a.py": b"a = 1\n", "app/b.py": b"b = 1\n"}))
        destination = self.root / "misjudged"
        with (
            mock.patch.object(review_runtime, "_case_twins", return_value=set()),
            self.assertRaises(review_runtime.RuntimeContractError) as raised,
        ):
            materialize_source_snapshot(
                self.checkout, REPOSITORY, commit, destination, changed_paths=["App/a.py"], upfront=lambda _path: False
            )
        self.assertEqual(
            "Source snapshot path app/b.py was set aside to fetch, but a case-insensitive file system merges it with a "
            "path the snapshot holds",
            str(raised.exception),
        )
        self.assertIsInstance(raised.exception, review_run.EXPECTED_ERRORS, "prepare prints it as one FAILED line")
        self.assertFalse(destination.exists())


class BlobAnswerTests(AdversarialFixture):
    def test_a_blob_reader_that_answers_short_or_in_another_size_refuses_the_snapshot(self) -> None:
        # Each path the snapshot reads takes the next blob, on either route: one missing, or one of another size than
        # the tree lists, refuses the snapshot rather than hold the wrong bytes under a path.
        commit = write_commit(self.checkout, files({"a.py": b"a = 1\n", "b.py": b"b = 2\n"}))

        def short(checkout: Path, blobs: Sequence[str]) -> Iterator[bytes]:
            yield from git_blob_reader(checkout, blobs[:-1])

        def resized(checkout: Path, blobs: Sequence[str]) -> Iterator[bytes]:
            for content in git_blob_reader(checkout, blobs):
                yield content + b"#"

        for reader, message in (
            (short, "git cat-file returned fewer blobs than the commit's tree lists"),
            (resized, "Source blob size changed: a.py"),
        ):
            for upfront in (None, lambda _path: False):
                destination = self.root / f"{reader.__name__} {upfront is None}"
                with (
                    self.subTest(message, lazy=upfront is not None),
                    self.assertRaises(review_runtime.RuntimeContractError) as raised,
                ):
                    materialize_source_snapshot(
                        self.checkout,
                        REPOSITORY,
                        commit,
                        destination,
                        changed_paths=["a.py", "b.py"],
                        upfront=upfront,
                        blob_reader=reader,
                    )
                self.assertEqual(message, str(raised.exception))
