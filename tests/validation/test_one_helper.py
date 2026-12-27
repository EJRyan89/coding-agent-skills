"""Fixture tests for tests/validation/one_helper.py.

The place-lookup rule fails on a handler on a path to a place lookup that treats a GitError's kinds apart, and on a
scope nothing calls that lets one escape, and passes on paths that treat every GitError as an unknown place. The
closing-reference rule fails on a module other than the helper that matches a closing keyword before an issue reference
itself, or reads a title or a body alone, and passes on one that reads both through the helper. The status rule fails
on a module other than git_worktrees.py that gives a call git arguments running `status`, and passes on one that reads
status through the helper. The pull-files rule fails on a module other than review_github.py that spells GitHub's files
endpoint of a pull request, or reads list_pull_files' listing without checking it is whole and at the head it asked
for, and passes on one that checks both. The snapshot-path rule fails on a module other than diff_paths.py that joins a
name it judged with unsafe_snapshot_name itself, and passes on one that judges it through snapshot_path. The
repository-name rule fails on a module other than github_remote.py that spells an owner/name pattern with its own
copy of the repository characters, and passes on one that builds the pattern on the helper's. The review-identity rule
fails on a module other than review_records.py that keys reviews by a record's head, and passes on one that keys them by
review_identity. The time rule fails on a module other than calendar_date.py that reads a written date or time itself,
and passes on one that reads it through the helper. The checkout-listing rule fails on a suite, or a module beside one,
that lists the checkout itself with a pattern a file macOS writes matches, and passes on one that lists it through
file_presence.
"""

from __future__ import annotations

import ast
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import closing_references
import github_remote
import markdown_literal
import one_helper
from one_helper import (
    CATCHING,
    DIFF_HELPER,
    HELPER,
    KIND_ATTRIBUTES,
    MARKDOWN_ESCAPE_HELPER,
    PATTERN_FUNCTIONS,
    POLICY,
    PULL_FILES_HELPER,
    REFERENCE_PATTERN,
    REPOSITORY_HELPER,
    REVIEW_IDENTITY_HELPER,
    SAMPLE_REFERENCES,
    SNAPSHOT_HELPER,
    STATUS_HELPER,
    TIME_HELPER,
    closing_reference_problems,
    diff_problems,
    error_attributes,
    index_file_problems,
    markdown_escape_problems,
    module_closing_problems,
    pattern_functions,
    place_lookup_problems,
    pull_files_problems,
    remote_url_problems,
    repository_problems,
    review_identity_problems,
    snapshot_path_problems,
    status_problems,
    time_problems,
)
from python_checks import formatted_modules
from validation_support import REPOSITORY_ROOT, repository_files, write_fixture_tree

TREES = "tools/trees.py"
GUARD = "tools/guard.py"
LOOKUPS = {TREES: frozenset({"find"}), GUARD: frozenset({"lookup"})}

# Two modules whose every path to a place lookup treats any GitError as an unknown place: a lookup that raises, one in
# the other module that calls it, an entry point that converts every kind to another error, a function that lets the
# error out to callers that catch it, a method chain reached through self and through a receiver one class alone
# defines a method for, and a catch-all that tests the error against GitError whole.
CONFORMING_TREES = """\
from git_client import GitError


class UsageError(Exception):
    pass


def find(path):
    raise GitError(f"cannot read {path}")


def current():
    try:
        return find(".")
    except GitError as exc:
        raise UsageError(str(exc)) from exc


def main():
    try:
        return current()
    except UsageError:
        return 1


if __name__ == "__main__":
    main()
"""
CONFORMING_GUARD = """\
import trees
from git_client import GitError


def lookup(path):
    return trees.find(path)


def reached(path):
    return lookup(path)


class Judge:
    def judge(self, path):
        return reached(path)

    def denied(self, path):
        return self.judge(path)


def guard(path):
    judge = Judge()
    try:
        return judge.denied(path)
    except Exception as exc:
        return isinstance(exc, (TimeoutError, GitError))


def view(path):
    try:
        return lookup(path)
    except (GitError, OSError):
        return None


if __name__ == "__main__":
    guard(view("."))
"""

# Each form the paragraph names that the rule refuses, as a replacement in one of the conforming modules, and what the
# refusal says.
REFUSED_PLACE_LOOKUPS: dict[str, tuple[str, str, str, str]] = {
    "a handler that reads the kind": (
        GUARD,
        "    except (GitError, OSError):\n        return None",
        "    except GitError as exc:\n        return None if exc.kind == 'not_repository' else path",
        "view catches the GitError of a place lookup that lookup raises and treats its kinds apart (reads exc.kind)",
    ),
    "a handler that reads whether git answered": (
        GUARD,
        "    except (GitError, OSError):\n        return None",
        "    except GitError as error:\n        return error.answered",
        "treats its kinds apart (reads error.answered)",
    ),
    "a handler that reads git's exit code": (
        GUARD,
        "    except (GitError, OSError):\n        return None",
        "    except GitError as exc:\n        return exc.returncode",
        "treats its kinds apart (reads exc.returncode)",
    ),
    "a catch-all that counts only another class": (
        GUARD,
        "isinstance(exc, (TimeoutError, GitError))",
        "isinstance(exc, TimeoutError)",
        "guard catches the GitError of a place lookup that Judge.denied raises and treats its kinds apart (tests exc "
        "with isinstance against TimeoutError)",
    ),
    "a handler that raises the error again": (
        GUARD,
        "    except (GitError, OSError):\n        return None",
        "    except GitError:\n        raise",
        "<module>, which nothing in tools/guard.py or tools/trees.py calls, lets the GitError of a place lookup that "
        "view raises escape",
    ),
    "a handler that raises the error again by its name": (
        GUARD,
        "    except (GitError, OSError):\n        return None",
        "    except GitError as exc:\n        raise exc",
        "lets the GitError of a place lookup that view raises escape",
    ),
    "a lookup in a try's else": (
        GUARD,
        "    try:\n        return lookup(path)\n    except (GitError, OSError):\n        return None",
        "    try:\n        found = None\n    except (GitError, OSError):\n        return None\n    else:\n"
        "        return lookup(path)",
        "lets the GitError of a place lookup that view raises escape",
    ),
    "a lookup in a try's finally": (
        GUARD,
        "    try:\n        return lookup(path)\n    except (GitError, OSError):\n        return None",
        "    try:\n        found = None\n    except (GitError, OSError):\n        return None\n    finally:\n"
        "        lookup(path)",
        "lets the GitError of a place lookup that view raises escape",
    ),
    "a handler for another class only": (
        GUARD,
        "    except (GitError, OSError):\n        return None",
        "    except OSError:\n        return None",
        "lets the GitError of a place lookup that view raises escape",
    ),
    "a lookup of the other module called through its name": (
        GUARD,
        "    try:\n        return lookup(path)\n    except (GitError, OSError):",
        "    try:\n        return trees.find(path)\n    except OSError:",
        "lets the GitError of a place lookup that view raises escape",
    ),
    "an entry point that catches nothing, through a method chain": (
        GUARD,
        "    try:\n        return judge.denied(path)\n    except Exception as exc:\n"
        "        return isinstance(exc, (TimeoutError, GitError))",
        "    return judge.denied(path)",
        "<module>, which nothing in tools/guard.py or tools/trees.py calls, lets the GitError of a place lookup that "
        "guard raises escape",
    ),
    "a module's own statements": (
        GUARD,
        "    guard(view('.'))".replace("'", '"'),
        '    guard(reached("."))',
        "<module>, which nothing in tools/guard.py or tools/trees.py calls, lets the GitError of a place lookup that "
        "reached raises escape",
    ),
    "a module-level assignment": (
        GUARD,
        "\n\nif __name__",
        "\n\nHUB = lookup('.')\n\nif __name__",
        "HUB, which nothing in tools/guard.py or tools/trees.py calls, lets the GitError of a place lookup that lookup "
        "raises escape",
    ),
    "an entry point in the other module": (
        TREES,
        '    try:\n        return find(".")\n    except GitError as exc:\n        raise UsageError(str(exc)) from exc',
        '    return find(".")',
        "tools/trees.py:24 <module>, which nothing in tools/guard.py or tools/trees.py calls, lets the GitError of a "
        "place lookup that main raises escape",
    ),
}


def _modules(changes: Mapping[str, tuple[str, str]] | None = None) -> dict[str, str]:
    texts = {TREES: CONFORMING_TREES, GUARD: CONFORMING_GUARD}
    for path, (old, new) in (changes or {}).items():
        if old not in texts[path]:
            raise AssertionError(f"{old!r} is not in the fixture {path}")
        texts[path] = texts[path].replace(old, new)
    return texts


class PlaceLookupCase(unittest.TestCase):
    def problems(
        self,
        files: Mapping[str, str],
        lookups: Mapping[str, frozenset[str]] = LOOKUPS,
        allowed: Mapping[str, Mapping[str, str]] | None = None,
    ) -> list[str]:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_fixture_tree(root, files)
            return place_lookup_problems(root, lookups, allowed or {})


class PlaceLookupTests(PlaceLookupCase):
    def test_paths_that_treat_every_git_error_as_an_unknown_place_pass(self) -> None:
        self.assertEqual([], self.problems(_modules()))

    def test_each_refused_form_fails(self) -> None:
        for name, (path, old, new, expected) in REFUSED_PLACE_LOOKUPS.items():
            with self.subTest(name):
                problems = self.problems(_modules({path: (old, new)}))
                self.assertEqual(1, len(problems), problems)
                self.assertIn(expected, problems[0])
                self.assertIn("PLACE_LOOKUP_SANCTIONS", problems[0])

    def test_a_handler_that_catches_a_class_git_error_derives_from_or_every_error_passes(self) -> None:
        handlers = (
            "except RuntimeError:",
            "except Exception:",
            "except BaseException:",
            "except:",
            "except (OSError, GitError):",
        )
        for handler in handlers:
            with self.subTest(handler):
                files = _modules({GUARD: ("    except (GitError, OSError):", f"    {handler}")})
                self.assertEqual([], self.problems(files))

    def test_a_handler_that_raises_another_error_converts_every_kind_alike_unless_it_reads_the_kind(self) -> None:
        # The conforming entry point in trees.py raises UsageError from the GitError, which main catches; a conversion
        # without `from`, or of a message of its own, converts every kind alike too.
        old = "        raise UsageError(str(exc)) from exc"
        for new in (old, "        raise UsageError(str(exc))", '        raise UsageError("an unknown place")'):
            with self.subTest(new):
                self.assertEqual([], self.problems(_modules({TREES: (old, new)})))
        # One that reads the kind to choose what it raises treats the kinds apart.
        reading = '        raise UsageError("gone" if exc.kind == "not_repository" else str(exc)) from exc'
        problems = self.problems(_modules({TREES: (old, reading)}))
        self.assertEqual(1, len(problems), problems)
        self.assertIn(
            "current catches the GitError of a place lookup that find raises and treats its kinds apart (reads "
            "exc.kind)",
            problems[0],
        )

    def test_a_function_nested_in_another_is_followed_and_a_nested_name_shadows_a_top_level_one(self) -> None:
        end = "\n\nif __name__"
        # A helper nested in a function calls the lookup; the function that calls the helper treats the kinds apart.
        apart = (
            "\n\ndef wrap(path):\n    def inner():\n        return lookup(path)\n\n    try:\n        return inner()\n"
            f"    except GitError as exc:\n        return exc.kind{end}"
        )
        problems = self.problems(_modules({GUARD: (end, apart)}))
        self.assertEqual(1, len(problems), problems)
        self.assertIn(
            "wrap catches the GitError of a place lookup that wrap.inner raises and treats its kinds apart (reads "
            "exc.kind)",
            problems[0],
        )
        # A function nothing calls lets out the GitError of the helper nested in it.
        escaping = f"\n\ndef outer(path):\n    def inner():\n        return lookup(path)\n\n    return inner(){end}"
        problems = self.problems(_modules({GUARD: (end, escaping)}))
        self.assertEqual(1, len(problems), problems)
        self.assertIn(
            "outer, which nothing in tools/guard.py or tools/trees.py calls, lets the GitError of a place lookup that "
            "outer.inner raises escape",
            problems[0],
        )
        # A nested function named as a top-level lookup is the one its enclosing function calls.
        shadowing = f"\n\ndef safe(path):\n    def lookup(p):\n        return p\n\n    return lookup(path){end}"
        self.assertEqual([], self.problems(_modules({GUARD: (end, shadowing)})))

    def test_a_lookup_module_the_policy_cannot_read_or_a_lookup_no_call_reaches_is_named(self) -> None:
        self.assertEqual(
            [f"{POLICY}: PLACE_LOOKUPS names {GUARD}, which is missing, so no path to its lookups can be measured"],
            self.problems({TREES: CONFORMING_TREES}),
        )
        problems = self.problems({TREES: CONFORMING_TREES, GUARD: "def lookup(:\n"})
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith(f"{GUARD} does not parse"), problems)
        unreached = {**LOOKUPS, GUARD: frozenset({"lookup", "unused"})}
        files = _modules({GUARD: ("\n\nif __name__", "\n\ndef unused(path):\n    return path\n\n\nif __name__")})
        self.assertEqual(
            [
                f"{POLICY}: PLACE_LOOKUPS names {GUARD} unused, which no call in tools/guard.py or tools/trees.py "
                "reaches, so no path to it is measured; remove it, or name the lookup its callers call"
            ],
            self.problems(files, unreached),
        )

    def test_a_scope_allowed_with_its_reason_passes_and_a_stale_or_bare_entry_fails(self) -> None:
        name = "a handler that reads whether git answered"
        path, old, new, _ = REFUSED_PLACE_LOOKUPS[name]
        files = _modules({path: (old, new)})
        self.assertEqual([], self.problems(files, allowed={GUARD: {"view": "git's answer decides"}}))
        self.assertEqual(
            [
                "tests/validation/one_helper.py: PLACE_LOOKUP_SANCTIONS gives tools/guard.py view no reason; state why "
                "it is held to neither rule"
            ],
            self.problems(files, allowed={GUARD: {"view": " "}}),
        )
        self.assertEqual(
            [
                "tests/validation/one_helper.py: PLACE_LOOKUP_SANCTIONS names tools/guard.py reached, which neither "
                "treats a place lookup's GitError kinds apart nor lets one escape; remove the entry"
            ],
            self.problems(_modules(), allowed={GUARD: {"reached": "no longer needed"}}),
        )

    def test_a_lookup_its_module_does_not_define_fails(self) -> None:
        lookups = {**LOOKUPS, GUARD: frozenset({"lookup", "gone"})}
        self.assertEqual(
            [
                "tests/validation/one_helper.py: PLACE_LOOKUPS names tools/guard.py gone, which its module does not "
                "define; remove it or name the lookup by its scope"
            ],
            self.problems(_modules(), lookups),
        )

    def test_the_attributes_and_classes_read_from_git_error_include_those_that_tell_its_kinds(self) -> None:
        # Pinned against independent literals: the attributes a handler would read to tell one GitError from another,
        # git's whole stderr among them, and the names it is caught by.
        self.assertEqual({"kind", "answered", "returncode", "origin_failed", "stderr"}, KIND_ATTRIBUTES)
        self.assertNotIn("args", KIND_ATTRIBUTES)
        self.assertLessEqual({"git_client.GitError", "RuntimeError", "Exception", "BaseException"}, CATCHING)

    def test_each_stated_limit_reads_as_its_docstring_says(self) -> None:
        limits: dict[str, tuple[str, str, list[str]]] = {
            # A lookup handed on as a value is not followed.
            "a lookup handed on as a value": (
                "def view(path):",
                "def many(paths):\n    return list(map(lookup, paths))\n\n\ndef view(path):",
                [],
            ),
            # A kind read through a function the handler hands the error to is not read.
            "a kind read through a function": (
                "    except (GitError, OSError):\n        return None",
                "    except GitError as exc:\n        return classify(exc)",
                [],
            ),
            # A class tested other than by isinstance is not read.
            "a class tested by type": (
                "isinstance(exc, (TimeoutError, GitError))",
                "type(exc) is GitError",
                [],
            ),
            # A kind read through an alias of the caught error is not read.
            "a kind read through an alias": (
                "    except (GitError, OSError):\n        return None",
                "    except GitError as exc:\n        error = exc\n        return error.kind",
                [],
            ),
            # A handler that raises a new GitError from the one it caught converts every kind alike.
            "a new GitError raised from the caught one": (
                "    except (GitError, OSError):\n        return None",
                "    except GitError as exc:\n        raise GitError('unknown place') from exc",
                [],
            ),
            # Whether a handler tells kinds apart is read, never what it makes of the place.
            "a place read as no hub": (
                "    except (GitError, OSError):\n        return None",
                "    except GitError:\n        hub = None\n        return hub",
                [],
            ),
            # A git call a scope makes itself, rather than through a lookup, is not followed.
            "a git call of a scope's own": (
                "def view(path):",
                "def own(path):\n    return CLIENT.output(path)\n\n\ndef view(path):",
                [],
            ),
            # A handler for a class derived from GitError alone is read as not catching, so the error is followed to the
            # next handler, here guard's catch-all.
            "a handler for a class derived from GitError": (
                "class Judge:\n    def judge(self, path):\n        return reached(path)",
                "class Gone(GitError):\n    pass\n\n\nclass Judge:\n    def judge(self, path):\n        try:\n"
                "            return reached(path)\n        except Gone:\n            return None",
                [],
            ),
            # An error kept and raised after its handler is read as caught.
            "an error raised after its handler": (
                "    except (GitError, OSError):\n        return None",
                "    except GitError as exc:\n        failure = exc\n    raise failure",
                [],
            ),
        }
        for name, (old, new, expected) in limits.items():
            with self.subTest(name):
                self.assertEqual(expected, self.problems(_modules({GUARD: (old, new)})))

    def test_a_suppressed_error_and_a_method_more_than_one_class_defines_are_not_followed(self) -> None:
        # contextlib.suppress is not read as catching, so the scope reads as letting the error out.
        suppressed = _modules(
            {
                GUARD: (
                    "    try:\n        return lookup(path)\n    except (GitError, OSError):\n        return None",
                    "    with contextlib.suppress(GitError):\n        return lookup(path)",
                )
            }
        )
        problems = self.problems(suppressed)
        self.assertEqual(1, len(problems), problems)
        self.assertIn("lets the GitError of a place lookup that view raises escape", problems[0])
        # A second class defining denied leaves judge.denied unfollowed, so Judge.denied reads as an entry point and
        # guard's handler is never reached.
        shared = _modules(
            {
                GUARD: (
                    "\n\ndef guard(path):",
                    "\n\nclass Other:\n    def denied(self, path):\n        return path\n\n\ndef guard(path):",
                )
            }
        )
        problems = self.problems(shared)
        self.assertEqual(1, len(problems), problems)
        self.assertIn("Judge.denied, which nothing in tools/guard.py or tools/trees.py calls", problems[0])

    def test_a_call_from_a_module_place_lookups_does_not_name_is_not_read(self) -> None:
        files = {**_modules(), "tools/other.py": "import guard\n\n\ndef run():\n    return guard.lookup('.')\n"}
        self.assertEqual([], self.problems(files))


# Each form the paragraph names that the closing-reference rule refuses, as a module's text, and what the refusal says.
OWN_PATTERN = "matches a closing keyword before an issue reference with its own pattern"
COMPARED = "compares text with a closing keyword before an issue reference"
ONE_TEXT = "reads one text's closing references"
NOT_BOTH = "no title or no body"
ONE_PATTERN_TEXT = "matches CLOSING_REFERENCE over one text"
READER_IMPORT = "from closing_references import pull_request_references\n\n\n"
REFUSED_CLOSING: dict[str, tuple[str, str]] = {
    "a compiled pattern": ('import re\nP = re.compile(r"(?i)\\bcloses?\\s+#(\\d+)")\n', OWN_PATTERN),
    "a search": (
        'import re\n\n\ndef f(body):\n    return re.search(r"fix(?:e[sd])?:?\\s*#(\\d+)", body)\n',
        OWN_PATTERN,
    ),
    "a pattern a module-level name holds": (
        'import re\nPATTERN = r"resolved #\\d+"\n\n\ndef f(text):\n    return re.findall(PATTERN, text)\n',
        OWN_PATTERN,
    ),
    "re imported under another name": ('import re as regex\nP = regex.compile(r"Closes #(\\d+)")\n', OWN_PATTERN),
    "a function imported from re": (
        'from re import finditer\n\n\ndef f(t):\n    return finditer(r"closes #(\\d+)", t)\n',
        OWN_PATTERN,
    ),
    "a reference in another repository": (
        'import re\nP = re.compile(r"closes [\\w.-]+/[\\w.-]+#(\\d+)")\n',
        OWN_PATTERN,
    ),
    "an autolinked reference": ('import re\nP = re.compile(r"fixes GH-(\\d+)")\n', OWN_PATTERN),
    "an issue's URL": ('import re\nP = re.compile(r"closes https://github\\.com/\\S+/issues/(\\d+)")\n', OWN_PATTERN),
    "a pull request's URL": (
        'import re\nP = re.compile(r"closes https://github\\.com/\\S+/pull/(\\d+)")\n',
        OWN_PATTERN,
    ),
    "a pattern re.escape reads": ('import re\nP = re.escape("Closes #")\n', OWN_PATTERN),
    # A Kelvin sign folds to an ASCII letter when case is ignored, and is no part of the keyword all the same.
    "a keyword beside a Kelvin sign": ('import re\nP = re.compile(r"closes\u212a? #(\\d+)")\n', OWN_PATTERN),
    "a str method": ('def f(line):\n    return line.startswith("Closes #")\n', COMPARED),
    "an in comparison": ('def f(text):\n    return "fixes #" in text.lower()\n', COMPARED),
    "an equality": ('def f(text):\n    return text == "Resolves #1"\n', COMPARED),
    "a member of a tuple compared": ('def f(text):\n    return text in ("closes #1", "other")\n', COMPARED),
    "a str method given a separator after the keyword": ('def f(text):\n    return text.find("closes: #")\n', COMPARED),
    "the one-text reader": (
        "from closing_references import closing_references\n\n\ndef f(body):\n    return closing_references(body)\n",
        ONE_TEXT,
    ),
    "the one-text reader through its module": (
        "import closing_references\n\n\ndef f(t):\n    return closing_references.closing_references(t)\n",
        ONE_TEXT,
    ),
    "a literal None for the title": (
        f"{READER_IMPORT}def f(b):\n    return pull_request_references(None, b)\n",
        NOT_BOTH,
    ),
    "a body alone": (
        f"{READER_IMPORT}def f(b):\n    return pull_request_references(b)\n",
        NOT_BOTH,
    ),
    "a title alone by name": (
        f"{READER_IMPORT}def f(t):\n    return pull_request_references(title=t)\n",
        NOT_BOTH,
    ),
    "unpacked parts": (
        f"{READER_IMPORT}def f(p):\n    return pull_request_references(*p)\n",
        NOT_BOTH,
    ),
    "a title beside unpacked parts": (
        f"{READER_IMPORT}def f(t, rest):\n    return pull_request_references(t, *rest)\n",
        NOT_BOTH,
    ),
    "a joined text with no body": (
        "from closing_references import pull_request_text\n\n\ndef f(t):\n    return pull_request_text(t, None)\n",
        NOT_BOTH,
    ),
    "the reference pattern over a body": (
        "from closing_references import CLOSING_REFERENCE\n\n\ndef f(b):\n    return CLOSING_REFERENCE.finditer(b)\n",
        ONE_PATTERN_TEXT,
    ),
    "the reference pattern over a title and a body joined by hand": (
        "from closing_references import CLOSING_REFERENCE\n\n\ndef f(t, b):\n"
        "    return CLOSING_REFERENCE.search(t + '\\n' + b)\n",
        ONE_PATTERN_TEXT,
    ),
}
# Modules the rule passes: readers through the helper, and text that names a keyword but reads no closing reference.
PASSED_CLOSING: dict[str, str] = {
    "both parts by position": "from closing_references import pull_request_references as r\n\n\ndef f(t, b):\n"
    "    return r(t, b)\n",
    "both parts by name": "import closing_references\n\n\ndef f(t, b):\n"
    "    return closing_references.pull_request_references(body=b, title=t)\n",
    "the reference pattern over a joined title and body": "from closing_references import CLOSING_REFERENCE, "
    "pull_request_text\n\n\ndef f(t, b):\n    return CLOSING_REFERENCE.finditer(pull_request_text(t, b))\n",
    "the helper's title and body checks": "from closing_references import stray_closing_lines, "
    "title_holds_closing_reference\n\n\ndef f(t, b, m):\n    return title_holds_closing_reference(t), "
    "stray_closing_lines(b, m)\n",
    "a writer of a closing line": 'def f(number):\n    return f"Closes #{number}\\n"\n',
    "a message naming a closing line": 'MESSAGE = "name the issue in a `Closes #<n>` line of its own"\n',
    "a title type": 'import re\nP = re.compile(r"fix(\\([^()]*\\))?: ")\n',
    "a keyword that stops before the reference": 'import re\nP = re.compile(r"resolve\\s+([\\"\']?)")\n',
    "a state compared": 'def f(state):\n    return state == "closed"\n',
    "a pattern that does not compile": 'import re\nP = re.compile(r"closes #(")\n',
    "a pattern that matches with the keyword replaced": 'import re\nP = re.compile(r"(?:closes|\\S+) #(\\d+)")\n',
}


class ClosingReferenceTests(unittest.TestCase):
    def test_each_refused_form_fails(self) -> None:
        for name, (text, expected) in REFUSED_CLOSING.items():
            with self.subTest(name):
                problems = module_closing_problems("m.py", ast.parse(text))
                self.assertEqual(1, len(problems), problems)
                self.assertIn(expected, problems[0])

    def test_each_passed_form_passes(self) -> None:
        for name, text in PASSED_CLOSING.items():
            with self.subTest(name):
                self.assertEqual([], module_closing_problems("m.py", ast.parse(text)))

    def test_a_refusal_names_the_module_line_and_scope(self) -> None:
        text = (
            'import re\n\n\nclass Reader:\n    def read(self, body):\n        return re.search(r"closes #(\\d+)", b)\n'
        )
        self.assertEqual(
            [f"m.py:6 Reader.read {OWN_PATTERN}; read closing references through {HELPER}"],
            module_closing_problems("m.py", ast.parse(text)),
        )

    def test_each_sample_reference_is_one_the_helper_reads_after_a_keyword(self) -> None:
        for reference in SAMPLE_REFERENCES:
            with self.subTest(reference):
                self.assertEqual(
                    [1], [found.number for found in closing_references.closing_references(f"Closes {reference}")]
                )

    def test_a_pattern_function_is_read_by_its_first_parameter_and_by_a_name_bound_to_one(self) -> None:
        source = (
            "def prefixmatch(pattern, string):\n    pass\n\n\nmatch = prefixmatch\nalias = other\n\n\n"
            "def purge():\n    pass\n\n\ndef other(text, pattern):\n    pass\n\n\ndef _hidden(pattern):\n    pass\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "module.py"
            path.write_text(source, encoding="utf-8")
            exported = ("prefixmatch", "match", "alias", "purge", "other")
            self.assertEqual({"prefixmatch", "match"}, pattern_functions(path, exported))

    def test_an_error_s_attributes_are_read_from_its_class_definition(self) -> None:
        source = (
            "class Other:\n    def kind(self):\n        pass\n\n\n"
            "class Failure(RuntimeError):\n    def __init__(self, message, kind):\n"
            "        super().__init__(message)\n        self.kind: str = kind\n        self.code = 1\n"
            "        other.ignored = 2\n\n    @property\n    def answered(self):\n        return self.kind\n\n"
            "    def _private(self):\n        pass\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "module.py"
            path.write_text(source, encoding="utf-8")
            self.assertEqual({"kind", "code", "answered"}, error_attributes(path, "Failure"))

    def test_the_reference_pattern_is_the_one_the_helper_binds(self) -> None:
        self.assertEqual("closing_references.CLOSING_REFERENCE", REFERENCE_PATTERN)
        self.assertIsInstance(closing_references.CLOSING_REFERENCE, re.Pattern)

    def test_the_functions_of_re_that_take_a_pattern_are_read_from_re(self) -> None:
        # Pinned against independent literals: the calls a module's own pattern is read at.
        self.assertLessEqual(
            {"re.compile", "re.search", "re.match", "re.fullmatch", "re.findall", "re.finditer", "re.sub"},
            PATTERN_FUNCTIONS,
            REFERENCE_PATTERN,
        )
        self.assertNotIn("re.purge", PATTERN_FUNCTIONS)

    def test_each_stated_limit_reads_as_its_docstring_says(self) -> None:
        limits = {
            # A pattern built from names or formatted values is not read.
            "a formatted pattern": 'import re\nK = "closes"\nP = re.compile(rf"{K}\\s+#(\\d+)")\n',
            # A pattern that needs text before the keyword is not read.
            "text before the keyword": 'import re\nP = re.compile(r"^- closes #(\\d+)")\n',
            # A keyword compared alone is not read.
            "a keyword compared alone": 'def f(word):\n    return word == "closes"\n',
            # A keyword written as a character class is not read.
            "a keyword as a character class": 'import re\nP = re.compile(r"[Cc]loses #(\\d+)")\n',
            # A pattern bound to a name inside a function, or given by keyword, is not read.
            "a pattern bound in a function": 'import re\n\n\ndef f(t):\n    p = r"closes #(\\d+)"\n'
            "    return re.search(p, t)\n",
            "a pattern given by keyword": 'import re\nP = re.compile(pattern=r"closes #(\\d+)")\n',
            # A pattern joined with + is not read.
            "a pattern joined with +": 'import re\nP = re.compile(r"closes " + r"#(\\d+)")\n',
            # A title or a body given as a literal empty string is read as given.
            "an empty literal for the body": f"{READER_IMPORT}def f(t):\n    return pull_request_references(t, '')\n",
            # The helper's own patterns are read through the helper.
            "the helper's own pattern": "from closing_references import BARE_CLOSING_LINE\n\n\ndef f(line):\n"
            "    return BARE_CLOSING_LINE.fullmatch(line)\n",
        }
        for name, text in limits.items():
            with self.subTest(name):
                self.assertEqual([], module_closing_problems("m.py", ast.parse(text)))

    def test_the_helper_suites_and_scripts_are_not_read(self) -> None:
        reader = 'import re\nP = re.compile(r"closes #(\\d+)")\n'
        files = {
            HELPER: reader,
            "skills/x/scripts/test_reader.py": reader,
            "skills/x/scripts/reader.sh": 'grep -i "closes #" "$1"\n',
            "docs/reader.md": f"```python\n{reader}```\n",
            "skills/x/scripts/reader.py": reader,
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_fixture_tree(root, files)
            problems = closing_reference_problems(root, [root / name for name in files])
        self.assertEqual(
            [f"skills/x/scripts/reader.py:2 P {OWN_PATTERN}; read closing references through {HELPER}"], problems
        )

    def test_a_module_that_does_not_parse_is_named(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_fixture_tree(root, {"tools/broken.py": textwrap.dedent("def f(:\n")})
            problems = closing_reference_problems(root, [root / "tools/broken.py"])
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("tools/broken.py"), problems)


# A module that runs git status itself, in each form the status rule refuses.
REFUSED_STATUS = {
    "a list given to a client method": 'def f(git, d):\n    return git.names(["status", "--porcelain"], directory=d)\n',
    "a tuple given to a wrapper": "def f(git, d):\n    return run(git, d, ('status', '-z'))\n",
    "after git's own options": 'def f(git, d):\n    return git.output(["-c", "x=y", "-C", d, "status"])\n',
    "a name bound to the subcommand": 'S = "status"\n\n\ndef f(git):\n    return git.output([S, "-z"])\n',
    "at module level": 'LISTED = git.output(["--no-optional-locks", "status"])\n',
    "one at a time to a wrapper": 'def f(services, root):\n    return git(services, root, "status", "--porcelain")\n',
    "one at a time to a method": 'class F:\n    def f(self):\n        return self.git("status", "--porcelain")\n',
    "one at a time after git's options": 'def f(fixture):\n    return fixture.git("-c", "x=y", "status", "-z")\n',
    "before a starred element": 'def f(git, o):\n    return git.output(["status", "-z", *o])\n',
}
# Modules that read status through the helper, or give a call arguments whose subcommand is not status.
PASSED_STATUS = {
    "through the helper": "import git_worktrees\n\n\ndef f(git, d):\n    return git_worktrees.changes(git, d)\n",
    "another subcommand": 'def f(git):\n    return git.output(["rev-parse", "HEAD"])\n',
    "status as an option's value": 'def f(git):\n    return git.output(["-c", "status", "log"])\n',
    "status after the subcommand": 'def f(git):\n    return git.output(["submodule", "status"])\n',
    "a value in the subcommand's place": 'def f(git, word):\n    return git.output([word, "status"])\n',
    "a field read by its name": 'def f(entry):\n    return entry.get("status")\n',
    "a word given alone before a value": 'def f(s, d, read):\n    return run(s, d, "status", read, "--ignored")\n',
    "another subcommand one at a time": 'def f(fixture):\n    return fixture.git("submodule", "status", "-q")\n',
}
SANCTIONED_READER = 'STATUS_READ_ALLOWED = {"f": "a reason"}\n\n\ndef f(git):\n    return git.output(["status"])\n'

# Each form of a working-tree diff the rule's paragraph names, which it refuses.
REFUSED_DIFF = {
    "against HEAD": 'def f(git, d):\n    return git.output(["diff", "--name-only", "HEAD"], directory=d)\n',
    "against a commit, paths after --": (
        'def f(git, d, c):\n    return git.names(["diff", "--name-only", c, "--", "x"])\n'
    ),
    "against the index": 'def f(git):\n    return git.output(["diff", "--name-only"])\n',
    "against a merge base": 'def f(git, c):\n    return git.output(["diff", "--merge-base", c, "--", ":(top)"])\n',
    "after git's own options": (
        'def f(git, d):\n    return git.output(["-C", d, "--no-optional-locks", "diff", "HEAD"])\n'
    ),
    "another config pair": 'def f(git):\n    return git.output(["-c", "color.ui=false", "diff", "HEAD"])\n',
    "a name bound to the subcommand": 'D = "diff"\n\n\ndef f(git):\n    return git.output([D, "-z", "HEAD"])\n',
    "a tuple to a wrapper": "def f(git, d):\n    return run(git, d, ('diff', '-z', 'HEAD'))\n",
    "one at a time to a wrapper": 'def f(s, root):\n    return git(s, root, "diff", "-z", "HEAD", "--", "*.cs")\n',
    "one at a time with a value": 'def f(s, root, base):\n    return git(s, root, "diff", "-z", base)\n',
    "a formatted string with no range": 'def f(git, c):\n    return git.output(["diff", "-z", f"{c}^"])\n',
    "bound to a name first": 'def f(git):\n    arguments = ["diff", "-z", "HEAD"]\n    return git.output(arguments)\n',
    "looped over": (
        'def f(git):\n    for arguments in (["log"], ["diff", "-z", "HEAD"]):\n        git.output(arguments)\n'
    ),
    "at module level": 'LISTED = git.output(["diff", "--name-only", "HEAD"])\n',
}
# Diffs that compare no working tree, that turn the refresh off, or that are no diff, which the rule passes.
PASSED_DIFF = {
    "through the helper": (
        "import working_tree_changes\n\n\n"
        "def f(git, d):\n    return working_tree_changes.changed_since(git, d, 'HEAD')\n"
    ),
    "a range in a formatted string": 'def f(git, b):\n    return git.output(["diff", "--name-only", f"{b}...HEAD"])\n',
    "two commits": 'def f(git, a, b):\n    return git.output(["diff", "--name-only", a, b, "--", "x"])\n',
    "two commits one at a time": 'def f(root, a, b):\n    return _git(root, "diff", "-z", "--raw", a, b)\n',
    "the index alone": 'def f(git):\n    return git.output(["diff", "--cached", "--name-only", "HEAD"])\n',
    "staged": 'def f(git):\n    return git.output(["diff", "--staged"])\n',
    "two files outside a repository": 'def f(git, a, b):\n    return git.output(["diff", "--no-index", a, b])\n',
    "the refresh off, spelled out": (
        'def f(git):\n    return git.output(["-c", "diff.autoRefreshIndex=false", "diff", "HEAD"])\n'
    ),
    "the refresh off, as NO_REFRESH": (
        "from working_tree_changes import NO_REFRESH\n\n\n"
        'def f(git, c):\n    return git.output([*NO_REFRESH, "diff", "--merge-base", c])\n'
    ),
    "the refresh off, one at a time": (
        "from working_tree_changes import NO_REFRESH\n\n\n"
        'def f(s, r):\n    return git(s, r, *NO_REFRESH, "diff", "HEAD")\n'
    ),
    "the refresh off, bound first": (
        "from working_tree_changes import NO_REFRESH\n\n\n"
        'def f(git):\n    arguments = [*NO_REFRESH, "diff", "-z", "HEAD"]\n    return git.output(arguments)\n'
    ),
    "another subcommand": 'def f(git):\n    return git.output(["diff-index", "--name-only", "HEAD"])\n',
    "diff as an option's value": 'def f(git):\n    return git.output(["-c", "diff", "log"])\n',
    "diff after the subcommand": 'def f(git):\n    return git.output(["difftool", "diff", "HEAD"])\n',
    "a field read by its name": 'def f(entry):\n    return entry.get("diff")\n',
    "a configuration key's parts": 'KEYS = (("diff", "command"), ("diff", "textconv"))\n',
    "an options-only prefix": (
        'PREFIX = ("diff", "-U0", "--no-color")\n\n\ndef f(git, c):\n    return git.output([*PREFIX, f"{c}^", c])\n'
    ),
}
SANCTIONED_DIFF = (
    'WORKING_TREE_DIFF_ALLOWED = {"f": "a reason"}\n\n\ndef f(git):\n    return git.output(["diff", "-z", "HEAD"])\n'
)


# Each form of a read of a remote's URL the rule's paragraph names, which it refuses.
REFUSED_REMOTE_URL = {
    "get-url in a list": 'def f(git, d):\n    return git.output(["remote", "get-url", "origin"], directory=d)\n',
    "get-url of a remote by value": 'def f(git, r):\n    return git.output(("remote", "get-url", r))\n',
    "get-url one at a time": 'def f(root):\n    return git_output(root, "remote", "get-url", "origin")\n',
    "get-url with an option": 'def f(git):\n    return git.output(["-C", "d", "remote", "-v", "get-url", "o"])\n',
    "get-url after a starred element": 'def f(git, o):\n    return git.output([*o, "remote", "get-url", "origin"])\n',
    "the arguments bound to a name first": (
        'def f(git):\n    arguments = ["remote", "get-url", "origin"]\n    return git.output(arguments)\n'
    ),
    "a setting by --get": 'def f(git):\n    return git.output(["config", "--get", "remote.origin.url"])\n',
    "a setting by --get-all": (
        'def f(s, r):\n    return quiet(s, r, "config", "-z", "--get-all", "remote.origin.url")\n'
    ),
    "a setting by get": 'def f(git):\n    return git.output(["config", "get", "remote.origin.url"])\n',
    "a setting named alone": 'def f(git):\n    return git.output(["config", "remote.origin.url"])\n',
    "a setting in another case": 'def f(git):\n    return git.output(["config", "--get", "Remote.origin.URL"])\n',
    "a formatted setting": 'def f(git, r):\n    return git.output(["config", "--get-all", f"remote.{r}.url"])\n',
    "a setting bound to a name": (
        'KEY = "remote.origin.url"\n\n\ndef f(git):\n    return git.output(["config", "--get", KEY])\n'
    ),
    "at module level": 'URL = git.output(["remote", "get-url", "origin"])\n',
}
# Reads through the helper, writes of a remote's URL, and arguments that read something else, which the rule passes.
PASSED_REMOTE_URL = {
    "through the helper": (
        "from github_remote import remote_repository\n\n\n"
        "def f(git, d):\n    return remote_repository(git, d).repository\n"
    ),
    "the remotes' names": 'def f(git):\n    return git.output(["remote"])\n',
    "another remote subcommand": 'def f(git, u):\n    return git.output(["remote", "set-url", "origin", u])\n',
    "a write of the setting": 'def f(git, u):\n    return git.output(["config", "remote.origin.url", u])\n',
    "an added value": 'def f(git, u):\n    return git.output(["config", "--add", "remote.origin.url", u])\n',
    "an unset": 'def f(git):\n    return git.output(["config", "--unset-all", "remote.origin.url"])\n',
    "another setting of a remote": 'def f(git):\n    return git.output(["config", "--get", "remote.origin.fetch"])\n',
    "a message naming the setting": 'def f(r):\n    return refuse(f"remote.{r}.url", "keep one")\n',
    "a pattern matched against arguments": (
        'def f(a):\n    match a:\n        case ["remote", "get-url", "origin"]:\n            return True\n'
    ),
}
SANCTIONED_REMOTE_URL = (
    'REMOTE_URL_READ_ALLOWED = {"f": "a reason"}\n\n\n'
    'def f(git):\n    return git.output(["remote", "get-url", "origin"])\n'
)


class RemoteUrlTests(unittest.TestCase):
    def problems(self, files: Mapping[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_fixture_tree(root, dict(files))
            return remote_url_problems(root, [root / name for name in files])

    def test_each_refused_form_fails(self) -> None:
        for name, text in REFUSED_REMOTE_URL.items():
            with self.subTest(name):
                problems = self.problems({"tools/reader.py": text})
                self.assertEqual(1, len(problems), problems)
                self.assertIn(
                    "reads a remote's URL itself; read the repository a remote names through "
                    "skills/ejryan89-skill-core/scripts/github_remote.py's remote_repository",
                    problems[0],
                )

    def test_each_passed_form_passes(self) -> None:
        for name, text in PASSED_REMOTE_URL.items():
            with self.subTest(name):
                self.assertEqual([], self.problems({"tools/reader.py": text}))

    def test_only_the_helper_suites_and_scripts_are_not_read(self) -> None:
        reader = 'def f(git):\n    return git.output(["remote", "get-url", "origin"])\n'
        files = {
            REPOSITORY_HELPER: reader,
            "skills/x/scripts/test_reader.py": reader,
            "skills/x/scripts/reader.sh": "git remote get-url origin\n",
            "docs/reader.md": f"```python\n{reader}```\n",
            "skills/x/scripts/reader.py": reader,
        }
        problems = self.problems(files)
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("skills/x/scripts/reader.py:2 f reads a remote's URL itself"), problems)

    def test_an_allowance_beside_the_code_sanctions_its_scope_and_one_that_holds_nothing_or_no_reason_fails(
        self,
    ) -> None:
        self.assertEqual([], self.problems({"tools/reader.py": SANCTIONED_REMOTE_URL}))
        stale = SANCTIONED_REMOTE_URL.replace('{"f": "a reason"}', '{"f": "a reason", "g": "a reason"}')
        empty = SANCTIONED_REMOTE_URL.replace('"a reason"', '" "')
        self.assertEqual(
            [
                "tools/stale.py: REMOTE_URL_READ_ALLOWED allows g, which holds nothing it sanctions; remove the entry",
                "tools/empty.py: REMOTE_URL_READ_ALLOWED must map each function, class, or assignment to its reason",
            ],
            [*self.problems({"tools/stale.py": stale}), *self.problems({"tools/empty.py": empty})[:1]],
        )

    def test_each_stated_limit_reads_as_its_docstring_says(self) -> None:
        limits = {
            "joined with +": 'def f(git, r):\n    return git.output(["remote"] + ["get-url", r])\n',
            "a setting joined with +": (
                'def f(git, r):\n    return git.output(["config", "--get", "remote." + r + ".url"])\n'
            ),
            "ls-remote --get-url": 'def f(git):\n    return git.output(["ls-remote", "--get-url", "origin"])\n',
            "remote -v": 'def f(git):\n    return git.output(["remote", "-v"])\n',
            "config --list": 'def f(git):\n    return git.output(["config", "--list"])\n',
            "config --get-regexp": (
                'def f(git):\n    return git.output(["config", "--get-regexp", "^remote[.].*[.]url$"])\n'
            ),
            "the program named first": 'def f(run):\n    return run(["git", "remote", "get-url", "origin"])\n',
        }
        for name, text in limits.items():
            with self.subTest(name):
                self.assertEqual([], self.problems({"tools/reader.py": text}))


class WorkingTreeDiffTests(unittest.TestCase):
    def problems(self, files: Mapping[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_fixture_tree(root, dict(files))
            return diff_problems(root, [root / name for name in files])

    def test_each_refused_form_fails(self) -> None:
        for name, text in REFUSED_DIFF.items():
            with self.subTest(name):
                problems = self.problems({"tools/reader.py": text})
                self.assertEqual(1, len(problems), problems)
                self.assertIn(
                    f"runs a working-tree git diff itself; list a checkout's changes through {DIFF_HELPER}", problems[0]
                )

    def test_each_passed_form_passes(self) -> None:
        for name, text in PASSED_DIFF.items():
            with self.subTest(name):
                self.assertEqual([], self.problems({"tools/reader.py": text}))

    def test_a_refusal_names_the_module_line_and_scope(self) -> None:
        text = 'class Gates:\n    def changed(self, git, base):\n        return git.names(["diff", "-z", base])\n'
        problems = self.problems({".claude/skills/x/scripts/gates.py": text})
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(
            problems[0].startswith(".claude/skills/x/scripts/gates.py:3 Gates.changed runs a working-tree git diff"),
            problems,
        )

    def test_the_helper_suites_and_scripts_are_not_read(self) -> None:
        reader = 'def f(git):\n    return git.output(["diff", "-z", "HEAD"])\n'
        files = {
            DIFF_HELPER: reader,
            "skills/x/scripts/test_reader.py": reader,
            "skills/x/scripts/reader.sh": "git diff --name-only HEAD\n",
            "docs/reader.md": f"```python\n{reader}```\n",
            "skills/x/scripts/reader.py": reader,
        }
        problems = self.problems(files)
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("skills/x/scripts/reader.py:2 f runs a working-tree git diff"), problems)

    def test_an_allowance_beside_the_code_sanctions_its_scope_and_one_that_holds_nothing_or_no_reason_fails(
        self,
    ) -> None:
        self.assertEqual([], self.problems({"tools/reader.py": SANCTIONED_DIFF}))
        stale = SANCTIONED_DIFF.replace('{"f": "a reason"}', '{"f": "a reason", "g": "a reason"}')
        empty = SANCTIONED_DIFF.replace('"a reason"', '" "')
        self.assertEqual(
            [
                "tools/stale.py: WORKING_TREE_DIFF_ALLOWED allows g, which holds nothing it sanctions; "
                "remove the entry",
                "tools/empty.py: WORKING_TREE_DIFF_ALLOWED must map each function, class, or assignment to its reason",
            ],
            [*self.problems({"tools/stale.py": stale}), *self.problems({"tools/empty.py": empty})[:1]],
        )

    def test_each_stated_limit_reads_as_its_docstring_says(self) -> None:
        passed = {
            # Arguments joined with +, given by keyword, or holding a starred element other than a leading
            # *NO_REFRESH: not read.
            "joined with +": 'def f(git):\n    return git.output(["diff"] + ["HEAD"])\n',
            "given by keyword": 'def f(git):\n    return git.output(arguments=["diff", "HEAD"])\n',
            "a starred element after diff": 'def f(git, o):\n    return git.output(["diff", *o, "HEAD"])\n',
            "led by another starred element": 'def f(git, o):\n    return git.output([*o, "diff", "HEAD"])\n',
            # A run with no option after diff is not read.
            "diff given alone one at a time": 'def f(fixture):\n    return fixture.git("diff", "HEAD")\n',
            # An options-only prefix completed later with no revision is not read either.
            "a prefix completed with no revision": (
                'PREFIX = ("diff", "--name-only")\n\n\ndef f(git):\n    return git.output([*PREFIX])\n'
            ),
        }
        for name, text in passed.items():
            with self.subTest(name):
                self.assertEqual([], self.problems({"tools/reader.py": text}))
        # A value naming two revisions without `..` in its literal text counts as one, so it is refused.
        bound = 'RANGE = "a...b"\n\n\ndef f(git):\n    return git.output(["diff", "-z", RANGE])\n'
        self.assertEqual(1, len(self.problems({"tools/reader.py": bound})))


class StatusTests(unittest.TestCase):
    def problems(self, files: Mapping[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_fixture_tree(root, dict(files))
            return status_problems(root, [root / name for name in files])

    def test_each_refused_form_fails(self) -> None:
        for name, text in REFUSED_STATUS.items():
            with self.subTest(name):
                problems = self.problems({"tools/reader.py": text})
                self.assertEqual(1, len(problems), problems)
                self.assertIn(f"runs git status itself; read a checkout's status through {STATUS_HELPER}", problems[0])

    def test_each_passed_form_passes(self) -> None:
        for name, text in PASSED_STATUS.items():
            with self.subTest(name):
                self.assertEqual([], self.problems({"tools/reader.py": text}))

    def test_a_refusal_names_the_module_line_and_scope(self) -> None:
        text = 'class Hub:\n    def clean(self, git):\n        return git.names(["status"])\n'
        problems = self.problems({".claude/skills/x/scripts/hub.py": text})
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith(".claude/skills/x/scripts/hub.py:3 Hub.clean runs git status"), problems)

    def test_the_helper_suites_and_scripts_are_not_read(self) -> None:
        reader = 'def f(git):\n    return git.output(["status"])\n'
        files = {
            STATUS_HELPER: reader,
            "skills/x/scripts/test_reader.py": reader,
            "skills/x/scripts/reader.sh": "git status --porcelain\n",
            "docs/reader.md": f"```python\n{reader}```\n",
            "skills/x/scripts/reader.py": reader,
        }
        problems = self.problems(files)
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("skills/x/scripts/reader.py:2 f runs git status"), problems)

    def test_an_allowance_beside_the_code_sanctions_its_scope_and_one_that_holds_nothing_or_no_reason_fails(
        self,
    ) -> None:
        self.assertEqual([], self.problems({"tools/reader.py": SANCTIONED_READER}))
        stale = SANCTIONED_READER.replace('{"f": "a reason"}', '{"f": "a reason", "g": "a reason"}')
        empty = SANCTIONED_READER.replace('"a reason"', '" "')
        self.assertEqual(
            [
                "tools/stale.py: STATUS_READ_ALLOWED allows g, which holds nothing it sanctions; remove the entry",
                "tools/empty.py: STATUS_READ_ALLOWED must map each function, class, or assignment to its reason",
            ],
            [*self.problems({"tools/stale.py": stale}), *self.problems({"tools/empty.py": empty})[:1]],
        )

    def test_each_stated_limit_reads_as_its_docstring_says(self) -> None:
        limits = {
            # Arguments bound to a name first, joined with +, given by keyword, or led by a starred element: not read.
            "bound to a name first": 'def f(git):\n    arguments = ["status"]\n    return git.output(arguments)\n',
            "joined with +": 'def f(git):\n    return git.output(["status"] + ["-z"])\n',
            "given by keyword": 'def f(git):\n    return git.output(arguments=["status"])\n',
            "led by a starred element": 'def f(git, o):\n    return git.output([*o, "status"])\n',
            # A run of strings given one at a time ends at the first argument that is not one.
            "a value inside the run": 'def f(fixture, path):\n    return fixture.git("-C", path, "status", "-z")\n',
            # A run with no option after status is not read.
            "status given alone": 'def f(fixture):\n    return fixture.git("status")\n',
            "alone after git's options": 'def f(fixture):\n    return fixture.git("--no-pager", "status")\n',
            # An argument list that names the program first reads it as its subcommand.
            "the program named first": 'def f(run):\n    return run(["git", "status"])\n',
            # One that names git's dashed program reads that program as its subcommand.
            "the dashed program": 'def f(run):\n    return run(["git-status", "--porcelain"])\n',
        }
        for name, text in limits.items():
            with self.subTest(name):
                self.assertEqual([], self.problems({"tools/reader.py": text}))

    def test_a_run_of_strings_given_to_another_call_is_refused_until_its_scope_states_why(self) -> None:
        # A stated limit: a call that is not git's, given `status` and then a word that starts with `-`, reads as git's.
        for name, call in {
            "a default": 'entry.get("status", "-")',
            "an option": 'parser.add_argument("status", "-s")',
        }.items():
            with self.subTest(name):
                text = f"def f(entry, parser):\n    return {call}\n"
                problems = self.problems({"tools/reader.py": text})
                self.assertEqual(1, len(problems), problems)
                self.assertIn("f runs git status itself", problems[0])
                sanctioned = 'STATUS_READ_ALLOWED = {"f": "not a git call"}\n\n\n' + text
                self.assertEqual([], self.problems({"tools/reader.py": sanctioned}))

    def test_the_subcommand_and_allowance_are_the_ones_the_rule_names(self) -> None:
        # Pinned against independent literals: the helper, the subcommand refused outside it, and the allowance.
        self.assertEqual("skills/ejryan89-skill-core/scripts/git_worktrees.py", STATUS_HELPER)
        self.assertEqual("status", one_helper.STATUS)
        self.assertEqual("STATUS_READ_ALLOWED", one_helper.STATUS_ALLOWANCE)

    def test_every_module_s_refusals_are_reported(self) -> None:
        reader = 'def f(git):\n    return git.output(["status"])\n'
        problems = self.problems({"tools/first.py": reader, "tools/second.py": reader})
        self.assertEqual(["tools/first.py:2", "tools/second.py:2"], sorted(problem.split()[0] for problem in problems))

    def test_with_no_files_given_the_rule_reads_what_a_commit_could_include(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            write_fixture_tree(root, {"tools/reader.py": 'def f(git):\n    return git.output(["status"])\n'})
            problems = status_problems(root)
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("tools/reader.py:2 f runs git status"), problems)

    def test_a_module_that_does_not_parse_is_named(self) -> None:
        problems = self.problems({"tools/broken.py": "def f(:\n"})
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("tools/broken.py"), problems)


# Modules that read a pull request's files only through the helper and check its listing as a caller must.
PASSED_PULL_FILES = {
    "both checks": (
        "def f(github, pull):\n"
        "    listing = github.list_pull_files(pull.repository, pull.number)\n"
        "    if listing.moved_from(pull.head) or listing.cut:\n"
        "        raise ValueError(pull)\n"
        "    return listing.files\n"
    ),
    "annotated binding": (
        "def f(github, head):\n"
        "    listing: object = github.list_pull_files('o/r', 1)\n"
        "    return listing.files if not listing.cut and not listing.moved_from(head) else None\n"
    ),
    "checked through an assignment expression": (
        "def f(github, head):\n"
        "    if (listing := github.list_pull_files('o/r', 1)).cut or listing.moved_from(head):\n"
        "        return None\n"
        "    return listing.files\n"
    ),
    "another endpoint": 'def f(github, n):\n    return github.api_json(f"repos/o/r/pulls/{n}/reviews")\n',
    "files of another kind": 'def f(github, n):\n    return github.api_json(f"repos/o/r/pulls/{n}/filesystem")\n',
}
# Modules that read a pull request's files themselves, or read the helper's listing without checking it.
REFUSED_PULL_FILES = {
    "f-string endpoint": (
        'def f(github, r, n):\n    return github.api_json(f"repos/{r}/pulls/{n}/files?per_page=100")\n',
        "spells GitHub's files endpoint of a pull request",
    ),
    "literal endpoint": (
        'ENDPOINT = "repos/o/r/pulls/7/files"\n',
        "spells GitHub's files endpoint of a pull request",
    ),
    "no head check": (
        "def f(github):\n"
        "    listing = github.list_pull_files('o/r', 1)\n"
        "    return [] if listing.cut else listing.files\n",
        "without checking moved_from",
    ),
    "no count check": (
        "def f(github, head):\n"
        "    listing = github.list_pull_files('o/r', 1)\n"
        "    return None if listing.moved_from(head) else listing.files\n",
        "without checking cut",
    ),
    "neither check": (
        "def f(github):\n    listing = github.list_pull_files('o/r', 1)\n    return listing.files\n",
        "without checking cut, moved_from",
    ),
    "handed on unbound": (
        "def f(github, read):\n    return read(github.list_pull_files('o/r', 1))\n",
        "without binding it to a name its checks read",
    ),
    "checks of another name": (
        "def f(github, other, head):\n"
        "    listing = github.list_pull_files('o/r', 1)\n"
        "    if other.cut or other.moved_from(head):\n"
        "        raise ValueError(head)\n"
        "    return listing.files\n",
        "without checking cut, moved_from",
    ),
    "checks in another scope": (
        "def check(listing, head):\n"
        "    return listing.cut or listing.moved_from(head)\n\n\n"
        "def f(github, head):\n"
        "    listing = github.list_pull_files('o/r', 1)\n"
        "    return None if check(listing, head) else listing.files\n",
        "without checking cut, moved_from",
    ),
}
SANCTIONED_PULL_FILES = 'def f(client, n):\n    return client.json(["api", f"repos/o/r/pulls/{n}/files"])\n'


class PullFilesTests(unittest.TestCase):
    def problems(self, files: Mapping[str, str], sanctions: Mapping[str, Mapping[str, str]] | None = None) -> list[str]:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_fixture_tree(root, dict(files))
            return pull_files_problems(root, [root / name for name in files], {} if sanctions is None else sanctions)

    def test_each_refused_form_fails(self) -> None:
        for name, (text, refusal) in REFUSED_PULL_FILES.items():
            with self.subTest(name):
                problems = self.problems({"skills/x/scripts/reader.py": text})
                self.assertEqual(1, len(problems), problems)
                self.assertIn(refusal, problems[0])
                self.assertIn(f"read a pull request's files through {PULL_FILES_HELPER}'s list_pull_files", problems[0])

    def test_each_passed_form_passes(self) -> None:
        for name, text in PASSED_PULL_FILES.items():
            with self.subTest(name):
                self.assertEqual([], self.problems({"skills/x/scripts/reader.py": text}))

    def test_a_refusal_names_the_module_line_and_scope(self) -> None:
        text = 'class Reader:\n    def files(self, n):\n        return self.get(f"repos/o/r/pulls/{n}/files")\n'
        problems = self.problems({".claude/skills/x/scripts/reader.py": text})
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(
            problems[0].startswith(".claude/skills/x/scripts/reader.py:3 Reader.files spells GitHub's files endpoint"),
            problems,
        )

    def test_the_helper_and_suites_are_not_read(self) -> None:
        reader = 'def f(github, n):\n    return github.api_json(f"repos/o/r/pulls/{n}/files")\n'
        files = {
            PULL_FILES_HELPER: reader,
            "skills/x/scripts/test_reader.py": reader,
            "skills/x/scripts/reader.sh": "gh api repos/o/r/pulls/1/files\n",
            "skills/x/scripts/reader.ps1": "gh api repos/o/r/pulls/1/files\n",
            ".github/workflows/reader.yml": (
                "on: push\njobs:\n  r:\n    steps:\n      - run: gh api repos/o/r/pulls/1/files\n"
            ),
            "docs/reader.md": f"```python\n{reader}```\n",
            "skills/x/scripts/reader.py": reader,
        }
        problems = self.problems(files)
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("skills/x/scripts/reader.py:2 f spells"), problems)

    def test_a_sanctioned_scope_passes_and_a_stale_or_bare_entry_fails(self) -> None:
        files = {"tools/reader.py": SANCTIONED_PULL_FILES}
        self.assertEqual([], self.problems(files, {"tools/reader.py": {"f": "a reason"}}))
        self.assertEqual(
            [
                f"{POLICY}: PULL_FILES_SANCTIONS names tools/reader.py g, which reads no pull request's files itself; "
                "remove the entry",
                f"{POLICY}: PULL_FILES_SANCTIONS names tools/gone.py f, which reads no pull request's files itself; "
                "remove the entry",
            ],
            self.problems(files, {"tools/reader.py": {"f": "a reason", "g": "a reason"}, "tools/gone.py": {"f": "x"}}),
        )
        self.assertEqual(
            [
                f"{POLICY}: PULL_FILES_SANCTIONS gives tools/reader.py f no reason; state why it reads a pull "
                "request's files itself"
            ],
            self.problems(files, {"tools/reader.py": {"f": " "}}),
        )

    def test_a_module_the_policy_cannot_read_has_no_sanction_reported_as_stale(self) -> None:
        files = {"tools/reader.py": f"{SANCTIONED_PULL_FILES}def broken(:\n", "tools/other.py": "VALUE = 1\n"}
        problems = self.problems(files, {"tools/reader.py": {"f": "a reason"}, "tools/other.py": {"g": "a reason"}})
        self.assertEqual(2, len(problems), problems)
        self.assertTrue(problems[0].startswith("tools/reader.py does not parse: "), problems)
        self.assertEqual(
            f"{POLICY}: PULL_FILES_SANCTIONS names tools/other.py g, which reads no pull request's files itself; "
            "remove the entry",
            problems[1],
        )

    def test_the_repository_s_sanctions_each_hold_a_scope_with_a_reason(self) -> None:
        # The shepherd's every_file pages the endpoint through ejryan89-skill-core's gh client and checks both the
        # count and the head; the whole-repository check holds that it still reads the endpoint.
        self.assertEqual(
            {".claude/skills/shepherd-pull-requests/scripts/shepherd_pull_requests.py": ["every_file"]},
            {name: sorted(scopes) for name, scopes in one_helper.PULL_FILES_SANCTIONS.items()},
        )

    def test_each_stated_limit_reads_as_its_docstring_says(self) -> None:
        limits = {
            # An endpoint joined with + or built by format() is not read.
            "joined with +": 'def f(n):\n    return "repos/o/r/pulls/" + str(n) + "/files"\n',
            "built by format": 'def f(n):\n    return "repos/o/r/pulls/{}/{}".format(n, "files")\n',
            # A check anywhere in the scope counts, before the read or in a branch that never runs.
            "checked before the read": (
                "def f(github, listing, head):\n"
                "    if listing.cut or listing.moved_from(head):\n"
                "        return None\n"
                "    listing = github.list_pull_files('o/r', 1)\n"
                "    return listing.files\n"
            ),
        }
        for name, text in limits.items():
            with self.subTest(name):
                self.assertEqual([], self.problems({"tools/reader.py": text}))
        bound = "def f(self, github):\n    self.listing = github.list_pull_files('o/r', 1)\n"
        self.assertEqual(1, len(self.problems({"tools/reader.py": bound})), "an attribute is no name its checks read")

    def test_the_checks_are_the_helper_s_own_and_the_names_are_the_ones_the_rule_names(self) -> None:
        # Pinned against independent literals: the helper, its reader, and the checks of its answer.
        self.assertEqual("skills/ejryan89-code-review-core/scripts/review_github.py", PULL_FILES_HELPER)
        self.assertEqual("list_pull_files", one_helper.PULL_FILES_READER)
        self.assertEqual(frozenset({"cut", "moved_from"}), one_helper.LISTING_CHECKS)

    def test_each_further_stated_limit_reads_as_its_docstring_says(self) -> None:
        limits = {
            # /files after a value that holds the rest, an endpoint built with % or str.join, and gh's and GraphQL's
            # own readers of a pull request's files are not read.
            "after a value": 'def f(pull):\n    return f"{pull}/files"\n',
            "built with %": 'def f(n):\n    return "repos/o/r/pulls/%d/files" % n\n',
            "built with str.join": 'def f(n):\n    return "/".join(["repos/o/r/pulls", str(n), "files"])\n',
            "gh's json field": 'ARGUMENTS = ["pr", "view", "1", "--json", "files"]\n',
            "graphql's connection": 'QUERY = "pullRequest(number: 1) { files(first: 100) { nodes { path } } }"\n',
        }
        for name, text in limits.items():
            with self.subTest(name):
                self.assertEqual([], self.problems({"tools/reader.py": text}))

    def test_a_reader_called_by_its_bare_name_or_after_another_call_is_read_as_its_callee_names_it(self) -> None:
        bare = "def f():\n    listing = list_pull_files('o/r', 1)\n    return listing.files\n"
        problems = self.problems({"tools/reader.py": bare})
        self.assertEqual(1, len(problems), problems)
        self.assertIn("f reads list_pull_files's listing without checking cut, moved_from", problems[0])
        called = "def f(make, head):\n    return make()(head)\n"
        self.assertEqual([], self.problems({"tools/reader.py": called}))

    def test_a_check_of_an_attribute_s_attribute_is_no_check_of_a_name(self) -> None:
        text = (
            "def f(self, github, head):\n"
            "    listing = github.list_pull_files('o/r', 1)\n"
            "    return self.listing.cut or self.listing.moved_from(head) or listing.files\n"
        )
        problems = self.problems({"tools/reader.py": text})
        self.assertEqual(1, len(problems), problems)
        self.assertIn("without checking cut, moved_from", problems[0])

    def test_every_unchecked_read_in_a_module_is_reported_after_a_checked_one(self) -> None:
        checked = PASSED_PULL_FILES["both checks"]
        unchecked = "\n\ndef g(github):\n    listing = github.list_pull_files('o/r', 1)\n    return listing.files\n"
        problems = self.problems({"tools/reader.py": checked + unchecked})
        self.assertEqual(1, len(problems), problems)
        self.assertIn("g reads list_pull_files's listing without checking", problems[0])

    def test_with_no_files_given_the_rule_reads_what_a_commit_could_include(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            write_fixture_tree(root, {"tools/reader.py": REFUSED_PULL_FILES["literal endpoint"][0]})
            problems = pull_files_problems(root, sanctions={})
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("tools/reader.py:1 ENDPOINT spells"), problems)

    def test_the_shepherd_s_suite_holds_the_test_its_sanction_names(self) -> None:
        # The sanction's reason rests on the shepherd's own test of a short listing and a moved head.
        suite, owner, test = one_helper.SHEPHERD_FILES_TEST.split("::")
        tree = ast.parse((REPOSITORY_ROOT / suite).read_text(encoding="utf-8"))
        defined = {
            (node.name, member.name)
            for node in tree.body
            if isinstance(node, ast.ClassDef)
            for member in node.body
            if isinstance(member, ast.FunctionDef)
        }
        self.assertIn((owner, test), defined)
        reason = one_helper.PULL_FILES_SANCTIONS[
            ".claude/skills/shepherd-pull-requests/scripts/shepherd_pull_requests.py"
        ]["every_file"]
        self.assertIn(one_helper.SHEPHERD_FILES_TEST, reason)

    def test_the_helper_spells_the_endpoint_the_rule_refuses_elsewhere(self) -> None:
        # The rule's endpoint is the one the helper reads: read alone, the helper's module would be refused.
        tree = ast.parse((REPOSITORY_ROOT / PULL_FILES_HELPER).read_text(encoding="utf-8"))
        problems = one_helper.module_pull_files_problems(tree)
        self.assertIn("GitHubClient.list_pull_files", [scope for _, scope, _ in problems])

    def test_a_module_that_does_not_parse_is_named(self) -> None:
        problems = self.problems({"tools/broken.py": "def f(:\n"})
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("tools/broken.py"), problems)


# Modules that read a snapshot's file by its repository path only through the helper.
PASSED_SNAPSHOT_PATHS = {
    "through the helper": (
        "from diff_paths import snapshot_path\n\n\n"
        "def f(root, relative):\n"
        "    if snapshot_path(root, relative) is None:\n"
        "        raise ValueError(relative)\n"
        "    return root.joinpath(relative)\n"
    ),
    "judged but never joined": (
        "from diff_paths import unsafe_snapshot_name\n\n\n"
        "def f(relative):\n    return not unsafe_snapshot_name(relative)\n"
    ),
    "another name joined": (
        "from diff_paths import unsafe_snapshot_name\n\n\n"
        "def f(root, relative, held):\n"
        "    if unsafe_snapshot_name(relative):\n"
        "        raise ValueError(relative)\n"
        "    return root / held\n"
    ),
    "another judge's name": (
        "from other import unsafe_snapshot_name\n\n\ndef f(root, relative):\n"
        "    return None if unsafe_snapshot_name(relative) else root / relative\n"
    ),
}
# Modules that judge a snapshot path and join it themselves.
REFUSED_SNAPSHOT_PATHS = {
    "joinpath": (
        "from pathlib import PurePosixPath\n\nfrom diff_paths import unsafe_snapshot_name\n\n\n"
        "def f(root, relative):\n"
        "    if unsafe_snapshot_name(relative):\n"
        "        raise ValueError(relative)\n"
        "    return root.joinpath(*PurePosixPath(relative).parts)\n"
    ),
    "slash": (
        "import diff_paths\n\n\ndef f(root, relative):\n"
        "    return None if diff_paths.unsafe_snapshot_name(relative) else root / relative\n"
    ),
    "os.path.join": (
        "import os\n\nfrom diff_paths import unsafe_snapshot_name as unsafe\n\n\n"
        "def f(root, relative):\n    return None if unsafe(relative) else os.path.join(root, relative)\n"
    ),
    "posixpath.join": (
        "import posixpath\n\nfrom diff_paths import unsafe_snapshot_name\n\n\n"
        "def f(root, relative):\n"
        "    return None if unsafe_snapshot_name(relative) else posixpath.join(root, relative)\n"
    ),
    "ntpath.join": (
        "import ntpath\n\nimport diff_paths\n\n\n"
        "def f(root, relative):\n"
        "    return None if diff_paths.unsafe_snapshot_name(relative) else ntpath.join(root, relative)\n"
    ),
}
SANCTIONED_SNAPSHOT_PATH = (
    'import diff_paths\n\nSNAPSHOT_PATH_READ_ALLOWED = {"f": "a reason"}\n\n\n'
    "def f(root, relative):\n"
    "    return None if diff_paths.unsafe_snapshot_name(relative) else root / relative\n"
)


class SnapshotPathTests(unittest.TestCase):
    def problems(self, files: Mapping[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_fixture_tree(root, dict(files))
            return snapshot_path_problems(root, [root / name for name in files])

    def test_each_refused_form_fails(self) -> None:
        for name, text in REFUSED_SNAPSHOT_PATHS.items():
            with self.subTest(name):
                problems = self.problems({"skills/x/scripts/reader.py": text})
                self.assertEqual(1, len(problems), problems)
                self.assertIn("f joins relative, a name it judges itself, onto a path", problems[0])
                self.assertIn("through diff_paths.snapshot_path", problems[0])

    def test_each_passed_form_passes(self) -> None:
        for name, text in PASSED_SNAPSHOT_PATHS.items():
            with self.subTest(name):
                self.assertEqual([], self.problems({"skills/x/scripts/reader.py": text}))

    def test_the_helper_and_suites_are_not_read(self) -> None:
        reader = REFUSED_SNAPSHOT_PATHS["slash"]
        files = {
            SNAPSHOT_HELPER: reader,
            "skills/x/scripts/test_reader.py": reader,
            "skills/x/scripts/reader.py": reader,
        }
        problems = self.problems(files)
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("skills/x/scripts/reader.py:5 f joins relative"), problems)

    def test_an_allowance_beside_the_code_sanctions_its_scope_and_one_that_holds_nothing_fails(self) -> None:
        self.assertEqual([], self.problems({"tools/reader.py": SANCTIONED_SNAPSHOT_PATH}))
        stale = SANCTIONED_SNAPSHOT_PATH.replace('{"f": "a reason"}', '{"f": "a reason", "g": "a reason"}')
        self.assertEqual(
            [
                "tools/reader.py: SNAPSHOT_PATH_READ_ALLOWED allows g, which holds nothing it sanctions; "
                "remove the entry"
            ],
            self.problems({"tools/reader.py": stale}),
        )
        blank = SANCTIONED_SNAPSHOT_PATH.replace('"a reason"', '" "')
        self.assertEqual(
            ["tools/reader.py: SNAPSHOT_PATH_READ_ALLOWED must map each function, class, or assignment to its reason"],
            self.problems({"tools/reader.py": blank})[:1],
        )

    def test_each_stated_limit_reads_as_its_docstring_says(self) -> None:
        limits = {
            # A name judged in one scope and joined in another, or joined under another name, is not followed.
            "joined in another scope": (
                "from diff_paths import unsafe_snapshot_name\n\n\n"
                "def judge(relative):\n    return not unsafe_snapshot_name(relative)\n\n\n"
                "def f(root, relative):\n    return root / relative if judge(relative) else None\n"
            ),
            "joined under another name": (
                "from diff_paths import unsafe_snapshot_name\n\n\n"
                "def f(root, relative):\n    path = relative\n"
                "    return None if unsafe_snapshot_name(relative) else root / path\n"
            ),
            # A judge given anything but a name, as an attribute, is not read.
            "an attribute judged": (
                "from diff_paths import unsafe_snapshot_name\n\n\n"
                "def f(root, entry):\n    return None if unsafe_snapshot_name(entry.path) else root / entry.path\n"
            ),
            # A join with no judge at all is not read.
            "a bare join": "def f(root, relative):\n    return root / relative\n",
        }
        for name, text in limits.items():
            with self.subTest(name):
                self.assertEqual([], self.problems({"tools/reader.py": text}))

    def test_the_names_are_the_ones_the_rule_names(self) -> None:
        # Pinned against independent literals: the helper, its judge and reader, and the allowance.
        self.assertEqual("skills/ejryan89-skill-core/scripts/diff_paths.py", SNAPSHOT_HELPER)
        self.assertEqual("diff_paths.unsafe_snapshot_name", one_helper.SNAPSHOT_JUDGE)
        self.assertEqual("diff_paths.snapshot_path", one_helper.SNAPSHOT_READER)
        self.assertEqual("SNAPSHOT_PATH_READ_ALLOWED", one_helper.SNAPSHOT_PATH_ALLOWANCE)

    def test_a_join_of_several_judged_names_names_each(self) -> None:
        text = (
            "from diff_paths import unsafe_snapshot_name\n\n\n"
            "def f(root, folder, name):\n"
            "    if unsafe_snapshot_name(folder) or unsafe_snapshot_name(name):\n"
            "        return None\n"
            "    return root.joinpath(folder, name)\n"
        )
        problems = self.problems({"tools/reader.py": text})
        self.assertEqual(1, len(problems), problems)
        self.assertIn("f joins folder, name, a name it judges itself", problems[0])

    def test_every_module_s_refusals_are_reported(self) -> None:
        reader = REFUSED_SNAPSHOT_PATHS["slash"]
        problems = self.problems({"tools/broken.py": "def f(:\n", "tools/first.py": reader, "tools/second.py": reader})
        self.assertEqual(
            ["tools/broken.py", "tools/first.py:5", "tools/second.py:5"],
            sorted(problem.split()[0] for problem in problems),
        )

    def test_with_no_files_given_the_rule_reads_what_a_commit_could_include(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            write_fixture_tree(root, {"tools/reader.py": REFUSED_SNAPSHOT_PATHS["slash"]})
            problems = snapshot_path_problems(root)
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("tools/reader.py:5 f joins relative"), problems)

    def test_each_further_stated_limit_reads_as_its_docstring_says(self) -> None:
        judged = "from pathlib import Path\n\nfrom diff_paths import unsafe_snapshot_name\n\n\ndef f(root, relative):\n"
        limits = {
            # A join by Path(), by /=, or in an f-string, and a judge given the name by keyword, are not read.
            "Path()": "    return None if unsafe_snapshot_name(relative) else Path(root, relative)\n",
            "/=": (
                "    if unsafe_snapshot_name(relative):\n        return None\n    root /= relative\n    return root\n"
            ),
            "an f-string": '    return None if unsafe_snapshot_name(relative) else f"{root}/{relative}"\n',
            "a keyword": "    return None if unsafe_snapshot_name(path=relative) else root / relative\n",
        }
        for name, body in limits.items():
            with self.subTest(name):
                self.assertEqual([], self.problems({"tools/reader.py": judged + body}))

    def test_a_module_that_does_not_parse_is_named(self) -> None:
        problems = self.problems({"tools/broken.py": "def f(:\n"})
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("tools/broken.py"), problems)


# Modules that build an owner/name pattern on the helper's class, or spell another pattern.
PASSED_REPOSITORIES = {
    "the helper's pattern": (
        "import re\n\nfrom github_remote import OWNER_AND_NAME\n\nPATTERN = re.compile(OWNER_AND_NAME)\n"
    ),
    "the helper's class": (
        'from github_remote import REPOSITORY_CHARACTERS as C\n\nPATTERN = rf"(?:[{C}]+)/[{C}]{{1,100}}"\n'
    ),
    "a name alone": 'NAME = r"[A-Za-z0-9][A-Za-z0-9_.-]*"\n',
    "an owner before other text": 'INTERNAL = r"github\\.com/[A-Za-z0-9_.-]+-internal"\n',
    "another class": 'PAIR = r"[A-Za-z0-9]+/[A-Za-z0-9]+"\n',
    "a negated class": 'PAIR = r"[^A-Za-z0-9_.-]+/[^A-Za-z0-9_.-]+"\n',
}
# Modules that spell an owner/name pattern with their own copy of the class.
REFUSED_REPOSITORIES = {
    "compiled at module level": 'import re\n\nPATTERN = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")\n',
    "spelled in another order": 'PATTERN = r"[-.0-9A-Z_a-z]+/[A-Za-z0-9_.-]{1,100}"\n',
    "an escaped slash and a lazy name": 'REMOTE = r"github\\.com/([A-Za-z0-9_.-]+\\/[A-Za-z0-9_.-]+?)(?:\\.git)?"\n',
    "matched in a function": (
        'import re\n\n\ndef f(text):\n    return re.fullmatch("[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", text)\n'
    ),
    "capturing groups": 'PATTERN = r"([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)"\n',
    "non-capturing groups": 'PATTERN = r"(?:[A-Za-z0-9_.-]+)/(?:[A-Za-z0-9_.-]+?)"\n',
    "named groups": 'PATTERN = r"(?P<owner>[A-Za-z0-9_.-]+)/(?P<name>[A-Za-z0-9_.-]+)"\n',
}
SANCTIONED_REPOSITORY = (
    'REPOSITORY_PATTERN_ALLOWED = {"PATTERN": "a reason"}\n\nPATTERN = r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+"\n'
)


class RepositoryTests(unittest.TestCase):
    def problems(self, files: Mapping[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_fixture_tree(root, dict(files))
            return repository_problems(root, [root / name for name in files])

    def test_each_refused_form_fails(self) -> None:
        for name, text in REFUSED_REPOSITORIES.items():
            with self.subTest(name):
                problems = self.problems({"skills/x/scripts/reader.py": text})
                self.assertEqual(1, len(problems), problems)
                self.assertIn("spells an owner/name pattern with its own character class", problems[0])
                self.assertIn(
                    f"build an owner/name pattern on {REPOSITORY_HELPER}'s REPOSITORY_CHARACTERS", problems[0]
                )

    def test_each_passed_form_passes(self) -> None:
        for name, text in PASSED_REPOSITORIES.items():
            with self.subTest(name):
                self.assertEqual([], self.problems({"skills/x/scripts/reader.py": text}))

    def test_a_refusal_names_the_module_line_and_scope(self) -> None:
        problems = self.problems({"tools/reader.py": REFUSED_REPOSITORIES["matched in a function"]})
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("tools/reader.py:5 f spells an owner/name pattern"), problems)

    def test_the_helper_and_suites_are_not_read(self) -> None:
        reader = REFUSED_REPOSITORIES["spelled in another order"]
        files = {
            REPOSITORY_HELPER: reader,
            "skills/x/scripts/test_reader.py": reader,
            "skills/x/scripts/reader.py": reader,
        }
        problems = self.problems(files)
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("skills/x/scripts/reader.py:1 PATTERN spells"), problems)

    def test_an_allowance_beside_the_code_sanctions_its_scope_and_one_that_holds_nothing_fails(self) -> None:
        self.assertEqual([], self.problems({"tools/reader.py": SANCTIONED_REPOSITORY}))
        stale = SANCTIONED_REPOSITORY.replace('{"PATTERN": "a reason"}', '{"PATTERN": "a reason", "g": "a reason"}')
        self.assertEqual(
            [
                "tools/reader.py: REPOSITORY_PATTERN_ALLOWED allows g, which holds nothing it sanctions; "
                "remove the entry"
            ],
            self.problems({"tools/reader.py": stale}),
        )
        blank = SANCTIONED_REPOSITORY.replace('"a reason"', '" "')
        self.assertEqual(
            ["tools/reader.py: REPOSITORY_PATTERN_ALLOWED must map each function, class, or assignment to its reason"],
            self.problems({"tools/reader.py": blank})[:1],
        )

    def test_each_stated_limit_reads_as_its_docstring_says(self) -> None:
        limits = {
            # A class that takes another set of characters, as \w takes letters outside ASCII, is another class.
            "a word class": 'PAIR = r"[\\w.-]+/[\\w.-]+"\n',
            # A pattern joined with +, or a class split across an f-string's values, is not read.
            "joined with +": 'PAIR = "[A-Za-z0-9_.-]+" + "/" + "[A-Za-z0-9_.-]+"\n',
            "split by a value": 'def f(name):\n    return rf"[A-Za-z0-9_.-]+/{name}"\n',
            # A class whose body holds what re reads as a set operation is not measured.
            "a set operation": 'PAIR = r"[A-Za-z0-9_.--]+/[A-Za-z0-9_.--]+"\n',
        }
        for name, text in limits.items():
            with self.subTest(name):
                self.assertEqual([], self.problems({"tools/reader.py": text}))

    def test_the_names_are_the_ones_the_rule_names(self) -> None:
        # Pinned against independent literals: the helper, its class, and the allowance.
        self.assertEqual("skills/ejryan89-skill-core/scripts/github_remote.py", REPOSITORY_HELPER)
        self.assertEqual("[A-Za-z0-9_.-]", one_helper.REPOSITORY_CLASS)
        self.assertEqual("REPOSITORY_PATTERN_ALLOWED", one_helper.REPOSITORY_ALLOWANCE)

    def test_a_class_that_adds_a_space_a_tab_or_a_control_character_is_another_class(self) -> None:
        for added in [" ", "\\t", "\\x00", "\\x7f"]:
            with self.subTest(repr(added)):
                pair = f"[A-Za-z0-9_.{added}-]+/[A-Za-z0-9_.{added}-]+"
                self.assertEqual([], self.problems({"tools/reader.py": f'PAIR = r"{pair}"\n'}))

    def test_a_class_holding_a_set_operation_anywhere_in_its_body_is_never_measured(self) -> None:
        for operation in ["[", "--", "&&", "~~", "||"]:
            for spelled in [f"[{operation}a]", f"[a{operation}b]", f"[a{operation}]"]:
                with self.subTest(spelled):
                    self.assertIsNone(one_helper.class_members(spelled))

    def test_every_module_s_refusals_are_reported(self) -> None:
        reader = REFUSED_REPOSITORIES["spelled in another order"]
        problems = self.problems({"tools/broken.py": "def f(:\n", "tools/first.py": reader, "tools/second.py": reader})
        self.assertEqual(
            ["tools/broken.py", "tools/first.py:1", "tools/second.py:1"],
            sorted(problem.split()[0] for problem in problems),
        )

    def test_with_no_files_given_the_rule_reads_what_a_commit_could_include(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            write_fixture_tree(root, {"tools/reader.py": REFUSED_REPOSITORIES["spelled in another order"]})
            problems = repository_problems(root)
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("tools/reader.py:1 PATTERN spells"), problems)

    def test_a_class_re_cannot_compile_is_never_read_as_the_helper_s(self) -> None:
        # A class re refuses, as `[\q]`, whose escape names no character, measures as nothing, so it neither raises
        # nor matches, on either side of a `|`.
        self.assertIsNone(one_helper.class_members(r"[\q]"))
        self.assertEqual([], self.problems({"tools/reader.py": 'PAIR = r"[\\q]+/[\\q]+|[A-Za-z0-9_.-]+/[\\q]+"\n'}))

    def test_each_further_stated_limit_reads_as_its_docstring_says(self) -> None:
        limits = {
            # A possessive quantifier, a verbose pattern's spaces around the /, and a bytes literal are not read.
            "possessive": 'PAIR = r"[A-Za-z0-9_.-]++/[A-Za-z0-9_.-]++"\n',
            "verbose": 'import re\n\nPAIR = re.compile(r"[A-Za-z0-9_.-]+ / [A-Za-z0-9_.-]+", re.VERBOSE)\n',
            "bytes": 'PAIR = rb"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+"\n',
            # The flags a pattern is compiled with are not read: each class is measured as written, with none.
            "ASCII": 'import re\n\nPAIR = re.compile(r"[\\w.-]+/[\\w.-]+", re.ASCII)\n',
            "IGNORECASE": 'import re\n\nPAIR = re.compile(r"[a-z0-9_.-]+/[a-z0-9_.-]+", re.IGNORECASE)\n',
        }
        for name, text in limits.items():
            with self.subTest(name):
                self.assertEqual([], self.problems({"tools/reader.py": text}))

    def test_a_script_a_workflow_and_a_markdown_fence_are_not_read(self) -> None:
        pair = "[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+"
        files = {
            "skills/x/scripts/reader.sh": f"grep -E '{pair}' \"$1\"\n",
            ".github/workflows/reader.yml": f"on: push\njobs:\n  r:\n    steps:\n      - run: grep -E '{pair}'\n",
            "docs/reader.md": f'```python\nPAIR = r"{pair}"\n```\n',
        }
        # No module is listed, so the policy says it read nothing rather than passing.
        self.assertEqual(
            ["no module this policy reads was read, so the repository name policy could not judge anything"],
            self.problems(files),
        )

    def test_the_helper_s_own_pattern_is_the_form_the_rule_refuses_elsewhere(self) -> None:
        self.assertTrue(one_helper.spells_owner_and_name(github_remote.OWNER_AND_NAME))
        self.assertTrue(one_helper.spells_owner_and_name(github_remote.GITHUB_REMOTE.pattern))

    def test_a_module_that_does_not_parse_is_named(self) -> None:
        problems = self.problems({"tools/broken.py": "def f(:\n"})
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("tools/broken.py"), problems)


# A record's head, as a reader of review records spells it.
HEAD = 'record["pull_request"]["head_sha"]'
# Modules that key reviews by a record's head themselves.
REFUSED_REVIEW_KEYS = {
    "setdefault": (
        "def f(records):\n    by_head = {}\n    for record in records:\n"
        f"        by_head.setdefault({HEAD}, []).append(record)\n    return by_head\n"
    ),
    "get": f"def f(seen, record):\n    return seen.get({HEAD})\n",
    "pop": f"def f(seen, record):\n    return seen.pop({HEAD}, None)\n",
    "a subscript": f"def f(seen, record):\n    seen[{HEAD}] = record\n",
    "a tuple key": f'def f(seen, record):\n    seen[(record["repository"], {HEAD})] = record\n',
    "a dictionary display": f"def f(record):\n    return {{{HEAD}: record}}\n",
    "a dictionary comprehension": f"def f(records):\n    return {{{HEAD}: record for record in records}}\n",
    "a set comprehension": f"def f(records):\n    return {{{HEAD} for record in records}}\n",
    "a set display": f"def f(record):\n    return {{{HEAD}}}\n",
    "a membership test": f"def f(seen, record):\n    return {HEAD} not in seen\n",
    "groupby": (
        f"import itertools\n\n\ndef f(records):\n    return itertools.groupby(records, key=lambda record: {HEAD})\n"
    ),
    "groupby's key by position": (
        f"import itertools\n\n\ndef f(records):\n    return itertools.groupby(records, lambda record: {HEAD})\n"
    ),
    "groupby imported by name": (
        f"from itertools import groupby\n\n\ndef f(records):\n    return groupby(records, key=lambda record: {HEAD})\n"
    ),
    "a key bound to a name first": (
        "def f(heads, records):\n    for record in records:\n"
        f'        key = (record["repository"], {HEAD})\n        heads.setdefault(key, []).append(record)\n'
    ),
}
# Modules that key reviews by their identity, or read a head as a value.
PASSED_REVIEW_KEYS = {
    "through the helper": (
        "from review_records import review_identity\n\n\ndef f(by_review, record):\n"
        "    by_review.setdefault(review_identity(record), []).append(record)\n"
    ),
    "a head as a value": f'def f(record):\n    return {{"head_sha": {HEAD}, "short": {HEAD}[:12]}}\n',
    "a head compared": f"def f(record, head):\n    return {HEAD} == head\n",
    "a head given to a call": f"def f(record, detector):\n    return detector.detect({HEAD})\n",
    "another field as a key": 'def f(seen, record):\n    seen[record["pull_request"]["number"]] = record\n',
    "a name bound to a head and used as a value": f"def f(seen, record):\n    head = {HEAD}\n    return head[:7]\n",
}
SANCTIONED_REVIEW_KEY = (
    f'REVIEW_IDENTITY_ALLOWED = {{"f": "a reason"}}\n\n\ndef f(seen, record):\n    seen[{HEAD}] = 1\n'
)


class ReviewIdentityTests(unittest.TestCase):
    def problems(self, files: Mapping[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_fixture_tree(root, dict(files))
            return review_identity_problems(root, [root / name for name in files])

    def test_each_refused_form_fails(self) -> None:
        for name, text in REFUSED_REVIEW_KEYS.items():
            with self.subTest(name):
                problems = self.problems({"skills/x/scripts/reader.py": text})
                self.assertEqual(1, len(problems), problems)
                self.assertIn("f keys reviews by a record's head", problems[0])
                # The remedy, pinned against a literal: key by the helper's identity, which has no subject, or say why.
                self.assertTrue(
                    problems[0].endswith(
                        "f keys reviews by a record's head; key a review by review_records.review_identity, its head, "
                        "base, and version, so a later review of the same head is another review, or state why in "
                        "REVIEW_IDENTITY_ALLOWED; see tests/validation/one_helper.py"
                    ),
                    problems[0],
                )

    def test_each_passed_form_passes(self) -> None:
        for name, text in PASSED_REVIEW_KEYS.items():
            with self.subTest(name):
                self.assertEqual([], self.problems({"skills/x/scripts/reader.py": text}))

    def test_the_helper_and_suites_are_not_read(self) -> None:
        reader = REFUSED_REVIEW_KEYS["a subscript"]
        files = {
            REVIEW_IDENTITY_HELPER: reader,
            "skills/x/scripts/test_reader.py": reader,
            "skills/x/scripts/reader.py": reader,
        }
        problems = self.problems(files)
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("skills/x/scripts/reader.py:2 f keys reviews"), problems)

    def test_an_allowance_beside_the_code_sanctions_its_scope_and_one_that_holds_nothing_fails(self) -> None:
        self.assertEqual([], self.problems({"tools/reader.py": SANCTIONED_REVIEW_KEY}))
        stale = SANCTIONED_REVIEW_KEY.replace('{"f": "a reason"}', '{"f": "a reason", "g": "a reason"}')
        self.assertEqual(
            ["tools/reader.py: REVIEW_IDENTITY_ALLOWED allows g, which holds nothing it sanctions; remove the entry"],
            self.problems({"tools/reader.py": stale}),
        )
        blank = SANCTIONED_REVIEW_KEY.replace('"a reason"', '" "')
        self.assertEqual(
            ["tools/reader.py: REVIEW_IDENTITY_ALLOWED must map each function, class, or assignment to its reason"],
            self.problems({"tools/reader.py": blank})[:1],
        )

    def test_each_stated_limit_reads_as_its_docstring_says(self) -> None:
        limits = {
            # A head read by `.get`, or through the pull request bound to a name first, is not read.
            "get": 'def f(seen, record):\n    seen[record["pull_request"].get("head_sha")] = record\n',
            "the pull request bound first": (
                'def f(seen, record):\n    pull = record["pull_request"]\n    seen[pull["head_sha"]] = record\n'
            ),
            # A name bound by unpacking, or bound in one scope and used as a key in another, is not followed.
            "unpacked": f'def f(seen, record):\n    number, head = record["number"], {HEAD}\n    seen[head] = number\n',
            "another scope": (
                f"def head(record):\n    return {HEAD}\n\n\ndef f(seen, record):\n    seen[head(record)] = record\n"
            ),
            # A head added to a set by a method, and a comparison of two heads, are not read as a key.
            "added": f"def f(seen, record):\n    seen.add({HEAD})\n",
            "two heads compared": "def f(since_sha, head_sha):\n    return since_sha == head_sha\n",
            # A head held as an attribute, as a dataclass holds one, is not read.
            "an attribute": "def f(seen, reviewed):\n    seen[reviewed.head] = reviewed\n",
            # A name bound by an annotated assignment, a for or comprehension target, or a match capture is not
            # followed.
            "annotated": f"def f(seen, record):\n    head: str = {HEAD}\n    seen[head] = record\n",
            "a for target": (
                f"def f(seen, records):\n    for head in [{HEAD} for record in records]:\n        seen[head] = 1\n"
            ),
            "a match capture": (
                f"def f(seen, record):\n    match {HEAD}:\n        case str(head):\n            seen[head] = 1\n"
            ),
            # A head counted or deduplicated by Counter or dict.fromkeys, or looked up by list.index, is not a key.
            "counted": (
                "import collections\n\n\ndef f(records):\n"
                f"    return collections.Counter({HEAD} for record in records)\n"
            ),
            "deduplicated": f"def f(records):\n    return dict.fromkeys({HEAD} for record in records)\n",
            "an index": f"def f(heads, record):\n    return heads.index({HEAD})\n",
        }
        for name, text in limits.items():
            with self.subTest(name):
                self.assertEqual([], self.problems({"tools/reader.py": text}))

    def test_a_script_a_workflow_and_a_markdown_fence_are_not_read(self) -> None:
        files = {
            "skills/x/scripts/reader.sh": "jq '.pull_request.head_sha' \"$1\"\n",
            ".github/workflows/reader.yml": (
                "on: push\njobs:\n  r:\n    steps:\n      - run: jq .pull_request.head_sha\n"
            ),
            "docs/reader.md": f"```python\nseen[{HEAD}] = record\n```\n",
        }
        # No module is listed, so the policy says it read nothing rather than passing.
        self.assertEqual(
            ["no module this policy reads was read, so the review identity policy could not judge anything"],
            self.problems(files),
        )

    def test_the_names_are_the_ones_the_rule_names(self) -> None:
        # Pinned against independent literals: the helper, its reader, the head it refuses as a key, and the allowance.
        self.assertEqual("skills/ejryan89-code-review-core/scripts/review_records.py", REVIEW_IDENTITY_HELPER)
        self.assertEqual("review_records.review_identity", one_helper.REVIEW_IDENTITY_READER)
        self.assertEqual(("pull_request", "head_sha"), one_helper.RECORD_HEAD)
        self.assertEqual("REVIEW_IDENTITY_ALLOWED", one_helper.REVIEW_IDENTITY_ALLOWANCE)

    def test_the_helper_defines_the_reader_and_the_record_holds_the_head_the_rule_names(self) -> None:
        tree = ast.parse((REPOSITORY_ROOT / REVIEW_IDENTITY_HELPER).read_text(encoding="utf-8"))
        functions = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
        self.assertIn(one_helper.REVIEW_IDENTITY_READER.rsplit(".", 1)[1], functions)
        fields = {
            node.name: {
                item.target.id
                for item in node.body
                if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name)
            }
            for node in tree.body
            if isinstance(node, ast.ClassDef)
        }
        self.assertIn(one_helper.RECORD_HEAD[0], fields["ReviewRecord"])
        self.assertIn(one_helper.RECORD_HEAD[1], fields["PullRequest"])

    def test_a_module_that_does_not_parse_is_named(self) -> None:
        problems = self.problems({"tools/broken.py": "def f(:\n"})
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("tools/broken.py"), problems)


# Each form of a hand-written Markdown escape the rule refuses: a replacement whose result holds a pipe escaped by a
# backslash or a numeric character reference.
REFUSED_ESCAPES = {
    "a pipe escaped by a backslash": 'def cell(text):\n    return text.replace("|", "\\\\|")\n',
    "a pipe as a decimal entity": "def cell(text):\n    return text.replace('|', '&#124;')\n",
    "a hexadecimal entity": 'def cell(text):\n    return text.replace("<", "&#x3C;")\n',
    "str.replace called unbound": 'def cell(text):\n    return str.replace(text, "|", "&#124;")\n',
    "an entity through a module's name": 'PIPE = "&#124;"\n\n\ndef cell(text):\n    return text.replace("|", PIPE)\n',
    "re.sub's replacement": 'import re\n\n\ndef cell(text):\n    return re.sub("[|]", "&#124;", text)\n',
    "re.sub's replacement by keyword": (
        'import re\n\n\ndef cell(text):\n    return re.sub("[|]", repl="&#124;", string=text)\n'
    ),
    "sub imported from re": 'from re import sub\n\n\ndef cell(text):\n    return sub("[|]", "&#124;", text)\n',
    "re.subn's replacement": 'import re\n\n\ndef cell(text):\n    return re.subn("[|]", "\\\\|", text)[0]\n',
    "a compiled pattern's subn": (
        'import re\n\nPIPE = re.compile("[|]")\n\n\ndef cell(text):\n    return PIPE.subn("&#124;", text)[0]\n'
    ),
    "a compiled pattern's sub by keyword": (
        'import re\n\nPIPE = re.compile("[|]")\n\n\ndef cell(text):\n    return PIPE.sub(repl="\\\\|", string=text)\n'
    ),
    "re.sub under an alias": 'import re as regex\n\n\ndef cell(text):\n    return regex.sub("[|]", "&#124;", text)\n',
    "a compiled pattern's sub": (
        'import re\n\nPIPE = re.compile("[|]")\n\n\ndef cell(text):\n    return PIPE.sub("&#124;", text)\n'
    ),
    "a lambda's f-string": (
        'import re\n\n\ndef cell(text):\n    return re.sub("[|<]", lambda m: f"&#{ord(m[0])};", text)\n'
    ),
    "a lambda returning a module's name": (
        'import re\n\nPIPE = "&#124;"\n\n\ndef cell(text):\n    return re.sub("[|]", lambda m: PIPE, text)\n'
    ),
    "a translation table": 'def cell(text):\n    return text.translate(str.maketrans({"|": "&#124;"}))\n',
    "a translation comprehension": (
        'def cell(text):\n    return text.translate({ord(c): f"&#{ord(c)};" for c in "|<"})\n'
    ),
}
# Each form the rule passes: a replacement whose result holds neither, and the helper's own call.
PASSED_ESCAPES = {
    "a pipe made a space": 'def cell(text):\n    return text.replace("|", " ")\n',
    "str.replace unbound of an entity's text": 'def cell(text):\n    return str.replace(text, "&#124;", "|")\n',
    "a backslash doubled": 'def quoted(text):\n    return text.replace("\\\\", "\\\\\\\\")\n',
    "re.sub's subject holding an escape": (
        'import re\n\n\ndef cell():\n    return re.sub("[;]", ",", "a \\\\| b; &#124;", 1)\n'
    ),
    "a compiled pattern's subject holding an escape": (
        'import re\n\nSEMICOLON = re.compile("[;]")\n\n\n'
        'def cell():\n    return SEMICOLON.sub(",", "a \\\\| b; &#124;")\n'
    ),
    "a pattern that matches a pipe": 'import re\n\n\ndef cell(text):\n    return re.sub(r"\\|", "", text)\n',
    "a compiled pattern's pipe": (
        'import re\n\nPIPE = re.compile(r"\\|")\n\n\ndef cell(text):\n    return PIPE.sub(" ", text)\n'
    ),
    "the helper's escape": (
        "from markdown_literal import markdown_line\n\n\ndef cell(text):\n    return markdown_line(text)\n"
    ),
    "an entity not written by a replacement": 'SEPARATOR = "&#124;"\n',
    "an f-string that fills in no entity": 'def cell(text):\n    return text.replace("|", f"{text}!")\n',
}
SANCTIONED_ESCAPE = (
    'MARKDOWN_ESCAPE_ALLOWED = {"cell": "a reason"}\n\n\ndef cell(text):\n    return text.replace("|", "\\\\|")\n'
)


class MarkdownEscapeTests(unittest.TestCase):
    def problems(self, files: Mapping[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_fixture_tree(root, dict(files))
            return markdown_escape_problems(root, [root / name for name in files])

    def test_each_refused_form_fails(self) -> None:
        for name, text in REFUSED_ESCAPES.items():
            with self.subTest(name):
                problems = self.problems({"skills/x/scripts/writer.py": text})
                self.assertEqual(1, len(problems), problems)
                self.assertIn("cell escapes Markdown by hand, writing ", problems[0])
                self.assertIn(
                    f"write the text through {MARKDOWN_ESCAPE_HELPER}'s markdown_literal or markdown_line", problems[0]
                )

    def test_each_passed_form_passes(self) -> None:
        for name, text in PASSED_ESCAPES.items():
            with self.subTest(name):
                self.assertEqual([], self.problems({"skills/x/scripts/writer.py": text}))

    def test_a_refusal_names_the_module_line_scope_and_what_it_writes(self) -> None:
        problems = self.problems({"tools/writer.py": REFUSED_ESCAPES["a pipe as a decimal entity"]})
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(
            problems[0].startswith("tools/writer.py:2 cell escapes Markdown by hand, writing &#124;;"), problems
        )
        problems = self.problems({"tools/writer.py": REFUSED_ESCAPES["a pipe escaped by a backslash"]})
        self.assertTrue(
            problems[0].startswith("tools/writer.py:2 cell escapes Markdown by hand, writing \\|;"), problems
        )

    def test_the_helper_and_suites_are_not_read(self) -> None:
        writer = REFUSED_ESCAPES["a translation comprehension"]
        files = {
            MARKDOWN_ESCAPE_HELPER: writer,
            "skills/x/scripts/test_writer.py": writer,
            "skills/x/scripts/writer.py": writer,
        }
        problems = self.problems(files)
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("skills/x/scripts/writer.py:2 cell escapes"), problems)

    def test_an_allowance_beside_the_code_sanctions_its_scope_and_one_that_holds_nothing_fails(self) -> None:
        self.assertEqual([], self.problems({"tools/writer.py": SANCTIONED_ESCAPE}))
        stale = SANCTIONED_ESCAPE.replace('{"cell": "a reason"}', '{"cell": "a reason", "g": "a reason"}')
        self.assertEqual(
            ["tools/writer.py: MARKDOWN_ESCAPE_ALLOWED allows g, which holds nothing it sanctions; remove the entry"],
            self.problems({"tools/writer.py": stale}),
        )
        blank = SANCTIONED_ESCAPE.replace('"a reason"', '" "')
        self.assertEqual(
            ["tools/writer.py: MARKDOWN_ESCAPE_ALLOWED must map each function, class, or assignment to its reason"],
            self.problems({"tools/writer.py": blank})[:1],
        )

    def test_each_stated_limit_reads_as_its_docstring_says(self) -> None:
        limits = {
            # A named character reference, which an HTML or XML writer writes too, is not read.
            "a named entity": 'def cell(text):\n    return text.replace("<", "&lt;")\n',
            # An escape built outside a replacement, as a join of per-character entities, is not read.
            "a join": 'def cell(text):\n    return "".join(f"&#{ord(c)};" for c in text)\n',
            # A replacement given through a local name or a call's result is not read.
            "a local name": 'def cell(text):\n    pipe = "&#124;"\n    return text.replace("|", pipe)\n',
            "a call's result": 'def cell(text):\n    return text.replace("|", "&#{};".format(124))\n',
            # A replacement built by an operator or an f-string's filled-in name is not read.
            "a % format": 'def cell(text):\n    return text.replace("|", "&#%d;" % 124)\n',
            "a + join": 'def cell(text):\n    return text.replace("|", "\\\\" + "|")\n',
            "an f-string's filled-in name": (
                'PIPE = "&#124;"\n\n\ndef cell(text):\n    return text.replace("|", f"{PIPE}")\n'
            ),
            # A mapping given to maketrans or translate through a name, a module-level one included, is not read.
            "a mapping through a module-level name": (
                'TABLE = {"|": "&#124;"}\n\n\ndef cell(text):\n    return text.translate(str.maketrans(TABLE))\n'
            ),
            # A function given as the replacement, other than a lambda, is not read.
            "a named function": (
                'import re\n\n\ndef entity(m):\n    return f"&#{ord(m[0])};"\n\n\n'
                'def cell(text):\n    return re.sub("[|]", entity, text)\n'
            ),
        }
        for name, text in limits.items():
            with self.subTest(name):
                self.assertEqual([], self.problems({"tools/writer.py": text}))

    def test_every_module_s_refusals_are_reported(self) -> None:
        writer = REFUSED_ESCAPES["a pipe as a decimal entity"]
        problems = self.problems({"tools/first.py": writer, "tools/second.py": writer})
        self.assertEqual(["tools/first.py:2", "tools/second.py:2"], sorted(problem.split()[0] for problem in problems))

    def test_the_names_are_the_ones_the_rule_names(self) -> None:
        # Pinned against independent literals: the helper and the allowance.
        self.assertEqual("skills/ejryan89-skill-core/scripts/markdown_literal.py", MARKDOWN_ESCAPE_HELPER)
        self.assertEqual("MARKDOWN_ESCAPE_ALLOWED", one_helper.MARKDOWN_ESCAPE_ALLOWANCE)

    def test_the_rule_refuses_what_the_helper_writes(self) -> None:
        # What the helper writes for a leading space and a pipe is the form the rule refuses written anywhere else.
        written = markdown_literal.markdown_literal(" a | b")
        self.assertEqual("&#32;a &#124; b", written)
        self.assertEqual(["&#32;", "&#124;"], one_helper.MARKDOWN_ESCAPE.findall(written))
        self.assertEqual(["\\|"], one_helper.MARKDOWN_ESCAPE.findall("a \\| b"))

    def test_a_module_that_does_not_parse_is_named(self) -> None:
        problems = self.problems({"tools/broken.py": "def f(:\n"})
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("tools/broken.py"), problems)


# Each form the time rule refuses, once in its scope `read`: a parser of datetime's classes or of time's, however the
# module imports it, called or handed on.
REFUSED_TIMES = {
    "a time": "from datetime import datetime\n\n\ndef read(text):\n    return datetime.fromisoformat(text)\n",
    "a date": "from datetime import date\n\n\ndef read(text):\n    return date.fromisoformat(text[:10])\n",
    "a time of day": "from datetime import time\n\n\ndef read(text):\n    return time.fromisoformat(text)\n",
    "through the module": "import datetime\n\n\ndef read(text):\n    return datetime.date.fromisoformat(text)\n",
    "under an alias": "import datetime as dt\n\n\ndef read(text):\n    return dt.datetime.fromisoformat(text)\n",
    "a class under an alias": (
        "from datetime import datetime as moment\n\n\ndef read(text):\n    return moment.fromisoformat(text)\n"
    ),
    "a format": 'from datetime import datetime\n\n\ndef read(text):\n    return datetime.strptime(text, "%Y")\n',
    "time's strptime": 'import time\n\n\ndef read(text):\n    return time.strptime(text, "%Y")\n',
    "strptime imported from time": 'from time import strptime\n\n\ndef read(text):\n    return strptime(text, "%Y")\n',
    "strptime imported under an alias": (
        'from time import strptime as parsed\n\n\ndef read(text):\n    return parsed(text, "%Y")\n'
    ),
    "imported in the scope": "def read(text):\n    import datetime\n\n    return datetime.date.fromisoformat(text)\n",
    "handed on": "from datetime import date\n\n\ndef read(texts):\n    return list(map(date.fromisoformat, texts))\n",
    "through an instance's class": "def read(now, text):\n    return type(now).fromisoformat(text)\n",
    "a class's own fromisoformat": (
        "class Week:\n    @classmethod\n    def fromisoformat(cls, text):\n        return cls()\n\n\n"
        "def read(text):\n    return Week.fromisoformat(text)\n"
    ),
    "a class's own strptime": (
        "class Week:\n    @classmethod\n    def strptime(cls, text, form):\n        return cls()\n\n\n"
        'def read(text):\n    return Week.strptime(text, "%Y")\n'
    ),
}
# Each form the rule passes: the helper's readers, and a date or a time built or written without reading text.
PASSED_TIMES = {
    "the helper's readers": (
        "import calendar_date\n\n\ndef read(text):\n"
        "    return calendar_date.parse(text), calendar_date.utc_moment(text), calendar_date.required_moment(text)\n"
    ),
    "a time written": (
        "from datetime import UTC, datetime\n\n\ndef stamp():\n    return datetime.now(UTC).isoformat()\n"
    ),
    "a time formatted": 'def label(moment):\n    return moment.strftime("%Y-%m")\n',
    "a time from seconds": (
        "from datetime import UTC, datetime\n\n\ndef read(seconds):\n    return datetime.fromtimestamp(seconds, UTC)\n"
    ),
    "a name spelled alike": "def read(strptime, text):\n    return strptime(text)\n",
}
SANCTIONED_TIME = (
    'TIME_READ_ALLOWED = {"read": "a reason"}\n\n\ndef read(kind, text):\n    return kind.fromisoformat(text)\n'
)


class IndexFileTests(unittest.TestCase):
    KNOWN = "def run(runner, index):\n    return runner([], index_file=index)\n"

    def problems(self, files: Mapping[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            tree = {"tools/known.py": self.KNOWN, **files}
            write_fixture_tree(root, tree)
            return index_file_problems(root, [root / name for name in tree], {"tools/known.py": frozenset({"run"})})

    def test_a_caller_the_table_names_passes_and_each_spelling_of_another_fails(self) -> None:
        self.assertEqual([], self.problems({}))
        for name, text in {
            "a keyword": "def third(runner, index):\n    return runner([], index_file=index)\n",
            "a keyword given None": "def third(runner):\n    return runner([], index_file=None)\n",
            "a partial": (
                "def third(runner, index):\n    return __import__('functools').partial(runner, index_file=index)\n"
            ),
            "a dictionary of keywords": "def third(runner, index):\n    return runner([], **{'index_file': index})\n",
            "a key set": "def third(options, index):\n    options['index_file'] = index\n",
        }.items():
            with self.subTest(name):
                problems = self.problems({"skills/x/scripts/third.py": text})
                self.assertEqual(1, len(problems), problems)
                self.assertTrue(
                    problems[0].startswith("skills/x/scripts/third.py:2 third gives git an index file; "), problems
                )

    def test_a_new_scope_of_a_module_the_table_names_fails(self) -> None:
        problems = self.problems({"tools/known.py": self.KNOWN + "\n\n" + self.KNOWN.replace("run(", "another(", 1)})
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("tools/known.py:6 another gives git an index file; "), problems)

    def test_an_entry_that_gives_no_index_file_fails(self) -> None:
        self.assertEqual(
            [
                "tests/validation/one_helper.py: INDEX_FILE_CALLERS names run in tools/known.py, which gives git no "
                "index file; remove the entry"
            ],
            self.problems({"tools/known.py": "def run(runner):\n    return runner([])\n"}),
        )

    def test_a_suite_a_shell_script_and_an_index_or_a_keyword_under_another_name_are_not_read(self) -> None:
        self.assertEqual(
            [],
            self.problems(
                {
                    "tools/test_known.py": self.KNOWN,
                    "tools/other.sh": "GIT_INDEX_FILE=index_file git status\n",
                    "tools/other.py": "def third(client, index):\n    return client(index)\n",
                    "tools/bound.py": "NAME = 'index_file'\n\n\ndef third(run, index):\n    run(**{NAME: index})\n",
                }
            ),
        )

    def test_the_callers_are_the_ones_decided_on(self) -> None:
        # Pinned against the row on index_file in docs/design.md: run_tool and subprocess_runner pass it on, deploy.py
        # --at and changed_since choose an index.
        self.assertEqual(
            {
                "deployer/platform_support.py": {"run_tool"},
                "deployer/source_ref.py": {"_run_git", "_git_runner"},
                "skills/ejryan89-skill-core/scripts/git_client.py": {"subprocess_runner"},
                "skills/ejryan89-skill-core/scripts/working_tree_changes.py": {"_client_on.run"},
            },
            one_helper.INDEX_FILE_CALLERS,
        )


class TimeTests(unittest.TestCase):
    def problems(self, files: Mapping[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_fixture_tree(root, dict(files))
            return time_problems(root, [root / name for name in files])

    def test_each_refused_form_fails(self) -> None:
        for name, text in REFUSED_TIMES.items():
            with self.subTest(name):
                problems = self.problems({"skills/x/scripts/reader.py": text})
                self.assertEqual(1, len(problems), problems)
                self.assertIn(" read reads a written date or time with ", problems[0])
                self.assertIn(f"read it through {TIME_HELPER}", problems[0])

    def test_each_passed_form_passes(self) -> None:
        for name, text in PASSED_TIMES.items():
            with self.subTest(name):
                self.assertEqual([], self.problems({"skills/x/scripts/reader.py": text}))

    def test_a_refusal_names_the_module_line_scope_and_parser(self) -> None:
        for form, parser in (("a time", "fromisoformat"), ("strptime imported under an alias", "strptime")):
            with self.subTest(form):
                problems = self.problems({"tools/reader.py": REFUSED_TIMES[form]})
                self.assertEqual(1, len(problems), problems)
                self.assertTrue(
                    problems[0].startswith(f"tools/reader.py:5 read reads a written date or time with {parser};"),
                    problems,
                )

    def test_the_helper_and_suites_are_not_read(self) -> None:
        reader = REFUSED_TIMES["a time"]
        problems = self.problems(
            {TIME_HELPER: reader, "skills/x/scripts/test_reader.py": reader, "skills/x/scripts/reader.py": reader}
        )
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("skills/x/scripts/reader.py:5 read reads"), problems)

    def test_an_allowance_beside_the_code_sanctions_its_scope_and_one_that_holds_nothing_fails(self) -> None:
        self.assertEqual([], self.problems({"tools/reader.py": SANCTIONED_TIME}))
        stale = SANCTIONED_TIME.replace('{"read": "a reason"}', '{"read": "a reason", "g": "a reason"}')
        self.assertEqual(
            ["tools/reader.py: TIME_READ_ALLOWED allows g, which holds nothing it sanctions; remove the entry"],
            self.problems({"tools/reader.py": stale}),
        )
        blank = SANCTIONED_TIME.replace('"a reason"', '" "')
        self.assertEqual(
            ["tools/reader.py: TIME_READ_ALLOWED must map each function, class, or assignment to its reason"],
            self.problems({"tools/reader.py": blank})[:1],
        )

    def test_each_stated_limit_reads_as_its_docstring_says(self) -> None:
        limits = {
            # A parser reached by its name as a string is not read.
            "getattr": (
                'from datetime import date\n\n\ndef read(text):\n    return getattr(date, "fromisoformat")(text)\n'
            ),
            # A date or a time read by hand, from a match's groups or a slice, is not read.
            "a match's groups": (
                "import re\nfrom datetime import date\n\n\ndef read(text):\n"
                '    return date(*map(int, re.findall("[0-9]+", text)))\n'
            ),
            "a slice": 'def read(record):\n    return record["reviewed_at"][:10]\n',
            # A name bound more than once stands for no one function.
            "a name bound twice": (
                "try:\n    from time import strptime\nexcept ImportError:\n    strptime = None\n\n\n"
                'def read(text):\n    return strptime(text, "%Y")\n'
            ),
        }
        for name, text in limits.items():
            with self.subTest(name):
                self.assertEqual([], self.problems({"tools/reader.py": text}))

    def test_a_script_a_workflow_and_a_markdown_fence_are_not_read(self) -> None:
        files = {
            "skills/x/scripts/reader.sh": "python3 -c \"import datetime; datetime.date.fromisoformat('$1')\"\n",
            ".github/workflows/reader.yml": "on: push\njobs:\n  r:\n    steps:\n      - run: date.fromisoformat\n",
            "docs/reader.md": "```python\ndate.fromisoformat(text)\n```\n",
        }
        # No module is listed, so the policy says it read nothing rather than passing.
        self.assertEqual(
            ["no module this policy reads was read, so the written time policy could not judge anything"],
            self.problems(files),
        )

    def test_every_module_s_refusals_are_reported(self) -> None:
        reader = REFUSED_TIMES["a time"]
        problems = self.problems({"tools/first.py": reader, "tools/second.py": reader})
        self.assertEqual(["tools/first.py:5", "tools/second.py:5"], sorted(problem.split()[0] for problem in problems))

    def test_the_names_are_the_ones_the_rule_names(self) -> None:
        # Pinned against independent literals: the helper and the allowance.
        self.assertEqual("skills/ejryan89-skill-core/scripts/calendar_date.py", TIME_HELPER)
        self.assertEqual("TIME_READ_ALLOWED", one_helper.TIME_ALLOWANCE)

    def test_a_module_that_does_not_parse_is_named(self) -> None:
        problems = self.problems({"tools/broken.py": "def f(:\n"})
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("tools/broken.py"), problems)


# Each form of a listing of the checkout the rule refuses, in a module at tests/x/test_listing.py.
FROM_FILE = "from pathlib import Path\n\nROOT = Path(__file__).resolve().parents[2]\n"
REFUSED_LISTINGS = {
    "a glob of the root": FROM_FILE + 'FILES = sorted(ROOT.glob("*.py"))\n',
    "an rglob of a joined folder": FROM_FILE + 'FILES = [path for path in (ROOT / "docs").rglob("*.md")]\n',
    "an iterdir of a constant built from the root": FROM_FILE + 'DOCS = ROOT / "docs"\nFILES = list(DOCS.iterdir())\n',
    "a joinpath": FROM_FILE + 'FILES = list(ROOT.joinpath("docs").iterdir())\n',
    "a walk of a path": FROM_FILE + "FILES = list(ROOT.walk())\n",
    "the file's own folder": "from pathlib import Path\n\nFILES = list(Path(__file__).parent.iterdir())\n",
    "a local name": FROM_FILE + 'def files():\n    docs = ROOT / "docs"\n    return list(docs.glob("*"))\n',
    "a loop over folders": (
        FROM_FILE + 'FILES = [path for top in (ROOT / "a", ROOT / "b") for path in top.glob("**/*.md")]\n'
    ),
    "a name stepped in a loop": (
        FROM_FILE + 'top = ROOT / "a"\nwhile not top.exists():\n    top = top.parent\nFILES = list(top.iterdir())\n'
    ),
    "a parameter's default": FROM_FILE + 'def files(root=ROOT):\n    return list(root.glob("*.py"))\n',
    "os.walk": FROM_FILE + "import os\n\nFILES = list(os.walk(ROOT))\n",
    "os.walk of its text": FROM_FILE + "import os\n\nFILES = list(os.walk(str(ROOT)))\n",
    "os.scandir": FROM_FILE + 'from os import scandir\n\nFILES = list(scandir(ROOT / "docs"))\n',
    "os.listdir by keyword": FROM_FILE + "import os\n\nFILES = os.listdir(path=ROOT)\n",
    "a root imported by name": (
        'from validation_support import REPOSITORY_ROOT\n\nFILES = list((REPOSITORY_ROOT / "docs").glob("*.md"))\n'
    ),
    "a root imported under another name": (
        'from reader_table import REPOSITORY as ROOT\n\nFILES = list(ROOT.glob("*.md"))\n'
    ),
    "a root read from its module": ('from tools import scenarios\n\nFILES = list(scenarios.SCENARIO_ROOT.glob("*"))\n'),
    "a pattern held in a name": FROM_FILE + 'PATTERN = "test_*.py"\nFILES = list(ROOT.glob(PATTERN))\n',
    "a pattern by keyword": FROM_FILE + 'FILES = list(ROOT.glob(pattern="*.md"))\n',
    "a pattern that starts with a dot": FROM_FILE + 'FILES = list(ROOT.glob("docs/.*"))\n',
    "a pattern of the sidecars": FROM_FILE + 'FILES = list(ROOT.glob("._*.md"))\n',
    "one sidecar's name": FROM_FILE + 'FILES = list(ROOT.rglob("._notes.md"))\n',
    "Finder's own name": FROM_FILE + 'FILES = list(ROOT.rglob(".DS_*"))\n',
    "an absolute path": FROM_FILE + "FILES = list(ROOT.absolute().iterdir())\n",
    "os.walk by keyword of its text": FROM_FILE + "import os\n\nFILES = list(os.walk(top=os.fspath(ROOT)))\n",
}
# Each form the rule passes: the helper's listings, a pattern no file macOS writes matches, and a throwaway folder's.
PASSED_LISTINGS = {
    "file_presence.matching": FROM_FILE + 'import file_presence\n\nFILES = file_presence.matching(ROOT, "*.py")\n',
    "file_presence.listed": FROM_FILE + 'import file_presence\n\nFILES = file_presence.listed(ROOT / "docs")\n',
    "a name that starts with a letter": FROM_FILE + 'FILES = list(ROOT.rglob("test_*.py"))\n',
    "a name that starts with a letter, by keyword": FROM_FILE + 'FILES = list(ROOT.rglob(pattern="test_*.py"))\n',
    "a whole last name": FROM_FILE + 'FILES = list((ROOT / "skills").glob("*/SKILL.md"))\n',
    "a name that starts with a dot and a letter": FROM_FILE + 'FILES = list(ROOT.glob(".git*"))\n',
    "a throwaway name stepped in a loop": (
        'def files(tmp_path):\n    top = tmp_path / "a"\n    while not top.exists():\n        top = top.parent\n'
        "    return list(top.iterdir())\n"
    ),
    "a suite's own folder of a name the rule reads": (
        "class Suite:\n    def files(self):\n        return list(self.REPOSITORY.iterdir())\n"
    ),
    "a throwaway folder": 'def files(tmp_path):\n    return list(tmp_path.glob("*.py")), list(tmp_path.iterdir())\n',
    "a throwaway folder named by a repository path": (
        FROM_FILE + "def files(tmp_path, path):\n    return list((tmp_path / path.relative_to(ROOT)).iterdir())\n"
    ),
    "a call that is no listing": FROM_FILE + 'TEXT = (ROOT / "README.md").read_text(encoding="utf-8")\n',
    "a tree's walk": "import ast\n\nNODES = list(ast.walk(ast.parse(__file__)))\n",
}


class CheckoutListingTests(unittest.TestCase):
    def problems(self, files: Mapping[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_fixture_tree(root, dict(files))
            return one_helper.checkout_listing_problems(root, [root / name for name in files])

    def test_each_refused_form_fails(self) -> None:
        for name, text in REFUSED_LISTINGS.items():
            with self.subTest(name):
                problems = self.problems({"tests/x/test_listing.py": text})
                self.assertEqual(1, len(problems), problems)
                self.assertIn(" lists the checkout with ", problems[0])

    def test_each_passed_form_passes(self) -> None:
        for name, text in PASSED_LISTINGS.items():
            with self.subTest(name):
                self.assertEqual([], self.problems({"tests/x/test_listing.py": text}))

    def test_a_refusal_names_the_module_line_scope_call_and_remedy(self) -> None:
        self.assertEqual(
            [
                "tests/x/test_listing.py:6 files lists the checkout with glob, which also gives the ._ sidecars and "
                ".DS_Store macOS writes there; list it with file_presence.matching or file_presence.listed; see "
                "tests/validation/one_helper.py"
            ],
            self.problems({"tests/x/test_listing.py": REFUSED_LISTINGS["a local name"]}),
        )

    def test_the_rule_reads_the_suites_and_the_modules_beside_them_and_no_other(self) -> None:
        listing = REFUSED_LISTINGS["a glob of the root"]
        read = [
            ".claude/skills/x/scripts/test_x.py",
            "conftest.py",
            "skills/x/scripts/test_x.py",
            "tests/deployer/harness.py",
            "tests/x/test_x.py",
        ]
        unread = ["skills/x/scripts/x.py", "tests/fixtures/x/test_x.py", "tests/x/README.md", "tools/x.py"]
        problems = self.problems(dict.fromkeys([*read, *unread], listing))
        self.assertEqual(read, sorted(problem.split(":")[0] for problem in problems))

    def test_each_stated_limit_reads_as_its_docstring_says(self) -> None:
        limits = {
            "a root through a parameter": 'def files(root):\n    return list(root.glob("*.py"))\n',
            "a root held in an attribute": (
                FROM_FILE + "class Suite:\n    def setUp(self):\n        self.root = ROOT\n\n"
                "    def files(self):\n        return list(self.root.iterdir())\n"
            ),
            "a folder a call gives": (
                FROM_FILE + 'def docs():\n    return ROOT / "docs"\n\n\nFILES = list(docs().iterdir())\n'
            ),
            "a folder looped over from a listing": (
                FROM_FILE + "import file_presence\n\n"
                "FILES = [path for folder in file_presence.listed(ROOT) for path in folder.iterdir()]\n"
            ),
            "another module's folder": 'from fixture import SAMPLES\n\nFILES = list(SAMPLES.glob("*.md"))\n',
            "the glob module": FROM_FILE + 'import glob\n\nFILES = glob.glob("*.md", root_dir=ROOT)\n',
            "a method called unbound": FROM_FILE + 'FILES = list(Path.glob(ROOT, "*.md"))\n',
        }
        for name, text in limits.items():
            with self.subTest(name):
                self.assertEqual([], self.problems({"tests/x/test_listing.py": text}))

    def test_each_folder_the_rule_reads_by_name_is_a_folder_of_the_checkout_where_it_is_defined(self) -> None:
        # Pinned against independent literals, each read in a module that defines it from its own file.
        names = {"FIXTURE_SOURCE", "REPOSITORY", "REPOSITORY_ROOT", "SCENARIO_ROOT", "SKILLS_ROOT"}
        self.assertEqual(names, one_helper.CHECKOUT_FOLDERS)
        modules = formatted_modules(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT))
        texts = [(REPOSITORY_ROOT / module).read_text(encoding="utf-8") for module in modules]
        for name in sorted(names):
            with self.subTest(name):
                defined = re.compile(rf"^{name} = .*(?:__file__|REPOSITORY_ROOT / )", re.MULTILINE)
                text = next(text for text in texts if "__file__" in text and defined.search(text))
                listing = f"{text}\n\nAPPENDED = list({name}.iterdir())\n"
                found = [
                    problem for problem in self.problems({"tests/x/test_listing.py": listing}) if "APPENDED" in problem
                ]
                self.assertEqual(1, len(found), found)

    def test_a_module_that_does_not_parse_is_named(self) -> None:
        problems = self.problems({"tests/x/test_broken.py": "def f(:\n"})
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("tests/x/test_broken.py"), problems)


IMPORTED = "import file_presence\nfrom file_presence import listed\n\n\n"
# Each form the listing-order rule refuses, all in a function `files`.
REFUSED_SORTS = {
    "matching": IMPORTED + 'def files(root):\n    return sorted(file_presence.matching(root, "*.md"))\n',
    "listed, imported by name": IMPORTED + "def files(root):\n    return sorted(listed(root))\n",
    "iterdir": "def files(root):\n    return sorted(root.iterdir())\n",
    "glob": 'def files(root):\n    return sorted(root.glob("*.md"))\n',
    "rglob": 'def files(root):\n    return sorted(root.rglob("*.md"))\n',
    "a tree reader's listing": "def files(reader, root):\n    return sorted(reader.listing(root))\n",
    "a key of None": "def files(root):\n    return sorted(root.iterdir(), key=None)\n",
    "reversed": "def files(root):\n    return sorted(root.iterdir(), reverse=True)\n",
    "a set of the listing": "def files(root):\n    return sorted(set(root.iterdir()))\n",
    "a tuple of the listing": "def files(root):\n    return sorted(tuple(root.iterdir()))\n",
    "a frozenset of the listing": "def files(root):\n    return sorted(frozenset(root.iterdir()))\n",
    "two listings united": "def files(a, b):\n    return sorted(set(a.iterdir()) | set(b.iterdir()))\n",
    "two listings unpacked": 'def files(root):\n    return sorted([*root.glob("a/*"), *root.glob("b/*")])\n',
    "two listings added": "def files(a, b):\n    return sorted(list(a.iterdir()) + list(b.iterdir()))\n",
    "a conditional listing": "def files(root):\n    return sorted(root.iterdir() if root.is_dir() else ())\n",
    "a listing in the else alone": "def files(root):\n    return sorted(() if root.is_file() else root.iterdir())\n",
    "a filtered listing": "def files(root):\n    return sorted(path for path in root.iterdir() if path.is_file())\n",
    "each listing of a loop": (
        'def files(roots):\n    return sorted(path for root in roots for path in root.glob("*.md"))\n'
    ),
    "a parent of each path": 'def files(root):\n    return sorted(path.parent for path in root.glob("*/SKILL.md"))\n',
}
# Each form it passes: a key, values that are no Path, and a listing left in its own order.
PASSED_SORTS = {
    "the one key": (
        "from path_keys import path_order\n\n\ndef files(root):\n    return sorted(root.iterdir(), key=path_order)\n"
    ),
    "another key": "def files(root):\n    return sorted(root.iterdir(), key=lambda path: path.name)\n",
    "the names": "def files(root):\n    return sorted(path.name for path in root.iterdir())\n",
    "no sort": IMPORTED + 'def files(root):\n    return file_presence.matching(root, "*.md")\n',
    "other values": "def files(names):\n    return sorted(names)\n",
    "a set of names": "def files(root):\n    return sorted({path.stem for path in root.iterdir()})\n",
    "a name spelled alike": "def files(sorted, root):\n    return sorted(root.iterdir())\n",
}


class ListingOrderTests(unittest.TestCase):
    def problems(self, files: Mapping[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_fixture_tree(root, dict(files))
            return one_helper.listing_order_problems(root, [root / name for name in files])

    def test_each_refused_form_fails(self) -> None:
        for name, text in REFUSED_SORTS.items():
            with self.subTest(name):
                problems = self.problems({"tools/lister.py": text})
                self.assertEqual(1, len(problems), problems)
                self.assertIn(" files sorts a listing's paths without a key", problems[0])

    def test_each_passed_form_passes(self) -> None:
        for name, text in PASSED_SORTS.items():
            with self.subTest(name):
                self.assertEqual([], self.problems({"tools/lister.py": text}))

    def test_a_refusal_names_the_module_line_scope_and_remedy(self) -> None:
        self.assertEqual(
            [
                "tools/lister.py:2 files sorts a listing's paths without a key, which orders them another way on "
                "Windows; sort it by path_keys.path_order, or leave out a sort file_presence already made; see "
                "tests/validation/one_helper.py"
            ],
            self.problems({"tools/lister.py": REFUSED_SORTS["iterdir"]}),
        )

    def test_the_rule_reads_every_module_but_the_suites(self) -> None:
        read = [
            ".claude/skills/x/scripts/x.py",
            "deployer/x.py",
            "skills/x/scripts/x.py",
            "tests/validation/x.py",
            "tools/x.py",
        ]
        problems = self.problems(dict.fromkeys([*read, "skills/x/scripts/test_x.py"], REFUSED_SORTS["iterdir"]))
        self.assertEqual(read, sorted(problem.split(":")[0] for problem in problems))

    def test_each_stated_limit_reads_as_its_docstring_says(self) -> None:
        limits = {
            "a listing bound first": "def files(root):\n    found = list(root.iterdir())\n    return sorted(found)\n",
            "a function of its own": (
                "def below(root):\n    return list(root.iterdir())\n\n\n"
                "def files(root):\n    return sorted(below(root))\n"
            ),
            "a list's sort": "def files(root):\n    found = list(root.iterdir())\n    found.sort()\n    return found\n",
            "min": "def files(root):\n    return min(root.iterdir())\n",
            "max": "def files(root):\n    return max(root.iterdir())\n",
            "a tuple holding the path": "def files(root):\n    return sorted((path, 1) for path in root.iterdir())\n",
            "os.listdir": "import os\n\n\ndef files(root):\n    return sorted(os.listdir(root))\n",
            "os.scandir": "import os\n\n\ndef files(root):\n    return sorted(os.scandir(root))\n",
            "os.walk": "import os\n\n\ndef files(root):\n    return sorted(os.walk(root))\n",
            "the glob module": 'import glob\n\n\ndef files(root):\n    return sorted(glob.glob("*", root_dir=root))\n',
        }
        for name, text in limits.items():
            with self.subTest(name):
                self.assertEqual([], self.problems({"tools/lister.py": text}))

    def test_a_module_that_does_not_parse_is_named(self) -> None:
        problems = self.problems({"tools/lister.py": "def f(:\n"})
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("tools/lister.py"), problems)


# A policy whose own filter keeps nothing of its listing says it could judge nothing, rather than passing as a clean
# listing does; the file each row lists is one its policy's filter leaves out, and None lists nothing.
@pytest.mark.parametrize(
    ("policy", "kept_out", "line"),
    [
        pytest.param(
            one_helper.checkout_listing_problems,
            "tools/x.py",
            "no suite was read, so the checkout listing policy could not judge anything",
            id="checkout listing",
        ),
        pytest.param(
            one_helper.closing_reference_problems,
            "README.md",
            "no module this policy reads was read, so the closing-reference policy could not judge anything",
            id="closing reference",
        ),
        pytest.param(
            one_helper.diff_problems,
            "README.md",
            "no module this policy reads was read, so the working-tree diff policy could not judge anything",
            id="working-tree diff",
        ),
        pytest.param(
            one_helper.listing_order_problems,
            "README.md",
            "no module this policy reads was read, so the listing order policy could not judge anything",
            id="listing order",
        ),
        pytest.param(
            one_helper.markdown_escape_problems,
            "README.md",
            "no module this policy reads was read, so the Markdown escape policy could not judge anything",
            id="markdown escape",
        ),
        pytest.param(
            one_helper.remote_url_problems,
            "README.md",
            "no module this policy reads was read, so the remote URL policy could not judge anything",
            id="remote URL",
        ),
        pytest.param(
            one_helper.index_file_problems,
            "README.md",
            "no module this policy reads was read, so the index file policy could not judge anything",
            id="index file",
        ),
        pytest.param(
            one_helper.repository_problems,
            "README.md",
            "no module this policy reads was read, so the repository name policy could not judge anything",
            id="repository",
        ),
        pytest.param(
            one_helper.review_identity_problems,
            "README.md",
            "no module this policy reads was read, so the review identity policy could not judge anything",
            id="review identity",
        ),
        pytest.param(
            one_helper.snapshot_path_problems,
            "README.md",
            "no module this policy reads was read, so the snapshot path policy could not judge anything",
            id="snapshot path",
        ),
        pytest.param(
            one_helper.status_problems,
            "README.md",
            "no module this policy reads was read, so the git status policy could not judge anything",
            id="status",
        ),
        pytest.param(
            one_helper.time_problems,
            "README.md",
            "no module this policy reads was read, so the written time policy could not judge anything",
            id="written time",
        ),
    ],
)
def test_a_policy_whose_filter_keeps_nothing_of_its_listing_says_so(
    policy: Callable[[Path, list[Path]], list[str]], kept_out: str | None, line: str, tmp_path: Path
) -> None:
    if kept_out is not None:
        write_fixture_tree(tmp_path, {kept_out: "x = 1\n"})
    assert policy(tmp_path, [] if kept_out is None else [tmp_path / kept_out]) == [line]
