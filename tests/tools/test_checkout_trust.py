"""tools/checkout_trust.py: which checkouts follow another repository's pull request, read from the checkout's git, and
that every tool deploying into a canary home refuses one before it starts anything."""

from __future__ import annotations

import ast
import functools
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import override

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests" / "validation"))

import file_presence
from checkout_fixture import (
    AUTHOR,
    BRANCHES_REFSPEC,
    DETACHED_STEP,
    FOREIGN,
    NOT_A_BRANCH_STEP,
    PULL_REQUEST_STEP,
    PULL_REQUESTS_REFSPEC,
    UNREADABLE_STEP,
    UPSTREAM_STEP,
    another_remote,
    follow,
    make_foreign,
    own_checkout,
    push_to_own_fork,
    repeated_setting_step,
)
from git_client import GitClient, GitError, GitResult, subprocess_runner
from validation_support import CallableResolver

from conftest import GitHome
from tools import checkout_trust

REPOSITORY = Path(__file__).resolve().parents[2]

# What reaches a canary home: the deployer's option, and the runtime canary's functions that make a home or deploy.
CANARY_OPTION = "--canary-home"
CANARY_FUNCTIONS = frozenset({"create_home", "start_home", "deploy"})
# A tool imports the runtime canary from the tools package, or by its bare name when tools/ is on sys.path, as running
# a tool's file puts it; the shared refusal likewise.
CANARY_MODULES = ("tools.runtime_canary", "runtime_canary")
CANARY_NAMES = frozenset(f"{module}.{function}" for module in CANARY_MODULES for function in CANARY_FUNCTIONS)
REFUSALS = frozenset({"tools.checkout_trust.refusal", "checkout_trust.refusal"})
DEFINED_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
Function = ast.Module | ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda


def temporary_root(test: unittest.TestCase) -> Path:
    temporary = tempfile.TemporaryDirectory()
    test.addCleanup(temporary.cleanup)
    root = Path(temporary.name).resolve() / "checkout with spaces"
    root.mkdir()
    return root


class CheckoutTests(unittest.TestCase):
    """A checkout follows another repository's pull request, read from the checkout's git."""

    # The home conftest.py's git_home fixture gives the running test's git.
    git_home: GitHome

    @override
    def setUp(self) -> None:
        self.git = GitClient()
        self.root = own_checkout(temporary_root(self), self.git)

    def foreign(self) -> str | None:
        return checkout_trust.foreign_checkout(self.git, self.root)

    def test_a_branch_of_the_user_s_own_is_accepted(self) -> None:
        self.assertIsNone(self.foreign())
        for remote, merge in (("origin", "refs/heads/main"), (".", "refs/heads/other")):
            with self.subTest(remote=remote):
                follow(self.root, self.git, remote, merge)
                self.assertIsNone(self.foreign())

    def test_a_branch_following_a_pull_request_s_ref_on_any_remote_is_refused(self) -> None:
        for remote in ("origin", "someone", "https://github.com/someone/fork.git", "."):
            with self.subTest(remote=remote):
                follow(self.root, self.git, remote, "refs/pull/7/head")
                self.assertEqual(
                    f"its branch main follows refs/pull/7/head, a pull request's ref; {PULL_REQUEST_STEP}",
                    self.foreign(),
                )

    def test_a_branch_following_a_branch_of_another_remote_is_refused_naming_the_cause_and_the_way_out(self) -> None:
        # gh pr checkout tracks a fork's pull request as a branch of the fork: under its remote's name when the fork is
        # a configured remote, and under its URL when maintainers may edit the pull request.
        cases = {
            "someone": (
                "its branch main follows someone, a remote other than origin, as gh pr checkout sets for a fork's pull"
                " request; if the branch is your own, run git branch --unset-upstream, and push it to your fork"
                " without -u from then on"
            ),
            "https://github.com/someone/fork.git": (
                "its branch main follows https://github.com/someone/fork.git, a remote other than origin, as gh pr"
                " checkout sets for a fork's pull request; if the branch is your own, run git branch"
                " --unset-upstream, and push it to your fork without -u from then on"
            ),
        }
        for remote, reason in cases.items():
            with self.subTest(remote=remote):
                follow(self.root, self.git, remote, "refs/heads/topic")
                self.assertEqual(reason, self.foreign())

    def test_a_branch_following_a_url_holding_a_token_is_refused_with_it_redacted(self) -> None:
        shown = "https://<credentials>@github.com/someone/fork.git"
        follow(self.root, self.git, "https://someone:SECRETTOK@github.com/someone/fork.git", "refs/heads/topic")
        self.assertEqual(another_remote("main", shown), self.foreign())
        # Set more than once, each remote is named the same way, and a merge ref holding an @ as it is.
        self.add("branch.main.remote", "origin")
        self.assertEqual(
            f"its branch main sets branch.main.remote more than once: {shown}, origin; "
            + repeated_setting_step("main", "remote"),
            self.foreign(),
        )
        self.unset_upstream()
        follow(self.root, self.git, "origin", "refs/heads/main")
        self.add("branch.main.merge", "refs/heads/me@topic")
        self.assertEqual(
            "its branch main sets branch.main.merge more than once: refs/heads/main, refs/heads/me@topic; "
            + repeated_setting_step("main", "merge"),
            self.foreign(),
        )

    def test_a_remote_holding_the_separator_reads_as_one_remote(self) -> None:
        follow(self.root, self.git, "https://github.com/someone/a, b.git", "refs/heads/topic")
        self.add("branch.main.remote", "origin")
        self.assertEqual(
            'its branch main sets branch.main.remote more than once: "https://github.com/someone/a, b.git", origin; '
            + repeated_setting_step("main", "remote"),
            self.foreign(),
        )

    def test_a_branch_following_a_remote_that_holds_a_line_break_is_refused_on_one_line(self) -> None:
        # The line after the break would read as a fact of its own in the FAILED line a tool prints.
        follow(self.root, self.git, "https://github.com/someone\nREADY/fork.git", "refs/heads/topic")
        shown = "https://github.com/someone READY/fork.git"
        with self.subTest(refusal="another remote"):
            self.assertEqual(another_remote("main", shown), self.foreign())
        self.add("branch.main.remote", "origin")
        with self.subTest(refusal="more than one remote"):
            self.assertEqual(
                f"its branch main sets branch.main.remote more than once: {shown}, origin; "
                + repeated_setting_step("main", "remote"),
                self.foreign(),
            )

    def on_branch(self, name: str) -> None:
        self.git.output(["switch", "-q", "-c", name], directory=self.root)

    def test_the_command_a_repeated_setting_names_clears_it(self) -> None:
        # The command is run as printed.
        self.on_branch("fix/a-b_c.1")
        for remote in ("origin", "someone"):
            self.add("branch.fix/a-b_c.1.remote", remote)
        _, _, step = (self.foreign() or "").partition("; keep one value: run ")
        command, _, _ = step.partition(", then set the one you mean")
        self.assertEqual("git config --unset-all branch.fix/a-b_c.1.remote", command)
        self.assertEqual(0, self.run_unguarded(*command.split()[1:]))
        self.assertIsNone(self.foreign())

    def run_unguarded(self, *arguments: str) -> int:
        """Run git without the client, which refuses to change a setting that may name a transport's program and to
        start a rebase's commands, and return its exit code."""
        return subprocess_runner(["git", "-C", str(self.root), *arguments], 60).returncode

    def test_the_step_a_refused_upstream_names_clears_it_whichever_settings_the_branch_holds(self) -> None:
        # git branch --unset-upstream exits 128 on a branch that holds one of the two settings alone, and crashes on an
        # empty remote, so only a branch that holds a value for both is told to run it.
        command = "run git branch --unset-upstream"
        both = "remove branch.main.remote and branch.main.merge with git config --edit"
        for remote, merge, step in (
            ("someone", "refs/heads/topic", command),
            ("origin", "refs/tags/v1", command),
            ("someone", None, "remove branch.main.remote with git config --edit"),
            (None, "refs/tags/v1", "remove branch.main.merge with git config --edit"),
            ("", "refs/tags/v1", both),
            ("someone", "", both),
            ("origin", "", both),
        ):
            with self.subTest(remote=remote, merge=merge):
                root = own_checkout(temporary_root(self), self.git)
                self.root = root
                for key, value in (("remote", remote), ("merge", merge)):
                    if value is not None:
                        self.git.output(["config", f"branch.main.{key}", value], directory=root)
                _, _, printed = (self.foreign() or "").partition("; if the branch is your own, ")
                printed = printed.removesuffix(", and push it to your fork without -u from then on")
                if printed.startswith("run "):
                    self.assertEqual(0, self.run_unguarded(*printed.split()[2:]), printed)
                else:
                    # The edit is made here as an editor would make it.
                    for setting in printed.removeprefix("remove ").partition(" with ")[0].split(" and "):
                        self.assertEqual(0, self.run_unguarded("config", "--unset-all", setting), printed)
                self.assertIsNone(self.foreign())
                self.assertEqual(step, printed)

    def test_the_step_a_detached_head_names_works_in_a_rebase_once_it_is_finished(self) -> None:
        # git refuses to switch branches while a rebase, which detaches HEAD, is under way.
        self.assertNotEqual(0, self.run_unguarded(*AUTHOR, "rebase", "-q", "--exec", "exit 1", "HEAD~1"))
        self.assertEqual(
            "its HEAD is detached at a commit no branch of origin holds; if the commit is your own, finish what git has"
            " under way there, such as a rebase, then run git switch -c <branch> to put it on a branch of your own, or"
            " push it to a branch of origin",
            self.foreign(),
        )
        self.assertEqual(128, self.run_unguarded("switch", "-q", "-c", "mine"))
        self.assertEqual(0, self.run_unguarded("rebase", "--quit"))
        self.assertEqual(0, self.run_unguarded("switch", "-q", "-c", "mine"))
        self.assertIsNone(self.foreign())

    def test_git_s_own_reason_is_printed_on_one_line(self) -> None:
        # A timeout's reason holds the command git ran, and so the branch's name.
        self.on_branch("a\u2028READY")

        def run(command: Sequence[str], timeout: float) -> GitResult:
            if "branch.a\u2028READY.remote" in command:
                raise GitError(f"git {' '.join(command[-3:])} did not finish within 20 seconds", kind="timeout")
            return subprocess_runner(command, timeout)

        self.assertEqual(
            "cannot read the checkout's branch: git -z --get-all branch.a READY.remote did not finish within 20"
            f" seconds; {UNREADABLE_STEP}",
            checkout_trust.refusal(functools.partial(checkout_trust.foreign_checkout, GitClient(run), self.root)),
        )

    def test_a_branch_name_a_shell_may_read_otherwise_is_in_no_command_and_on_one_line(self) -> None:
        # A fork's author chooses the name gh pr checkout gives the branch. Bash runs what the first holds, and
        # PowerShell what the second does, since it ends a quoted string at a curly quote too; the others would split
        # or reorder the FAILED line.
        for name, shown in (
            ("a;b$(id)", "a;b$(id)"),
            ("x\u2019;calc;\u2019", "x\u2019;calc;\u2019"),
            ("a\u2028READY", "a READY"),
            ("a\u202eb", "a\\u202eb"),
        ):
            with self.subTest(name=name):
                self.on_branch(name)
                for remote in ("origin", "someone"):
                    self.add(f"branch.{name}.remote", remote)
                self.assertEqual(
                    f"its branch {shown} sets branch.{shown}.remote more than once: origin, someone; edit"
                    f" branch.{shown}.remote with git config --edit, keeping one value",
                    self.foreign(),
                )

    def test_every_ref_a_refusal_names_is_printed_on_one_line(self) -> None:
        self.on_branch("a\u2028b")
        for merge, reason in (
            ("refs/pull/7/head\u2028READY", f"refs/pull/7/head READY, a pull request's ref; {PULL_REQUEST_STEP}"),
            ("refs/tags/a\u2028READY", f"refs/tags/a READY, not a branch; {UPSTREAM_STEP}"),
        ):
            with self.subTest(merge=merge):
                self.git.output(["config", "branch.a\u2028b.remote", "origin"], directory=self.root)
                self.git.output(["config", "branch.a\u2028b.merge", merge], directory=self.root)
                self.assertEqual(f"its branch a b follows {reason}", self.foreign())
        self.add("branch.a\u2028b.merge", "refs/heads/c\u202ed")
        self.assertEqual(
            "its branch a b sets branch.a b.merge more than once: refs/tags/a READY, refs/heads/c\\u202ed; edit"
            " branch.a b.merge with git config --edit, keeping one value",
            self.foreign(),
        )
        self.git.output(["symbolic-ref", "HEAD", "refs/other/a\u2028READY"], directory=self.root)
        self.assertEqual(f"its HEAD names refs/other/a READY, not a branch; {NOT_A_BRANCH_STEP}", self.foreign())

    def test_a_branch_pushed_to_the_user_s_own_fork_with_u_is_refused_until_its_upstream_is_unset(self) -> None:
        push_to_own_fork(self.root, self.git, "-u")
        self.assertEqual(another_remote("main", "fork"), self.foreign())
        # A later push without -u leaves the upstream -u set, so it is no way out on its own.
        self.git.output([*AUTHOR, "commit", "-q", "--allow-empty", "-m", "three"], directory=self.root)
        self.git.output(["push", "-q", "fork", "main"], directory=self.root)
        self.assertEqual(another_remote("main", "fork"), self.foreign())
        self.git.output(["branch", "--unset-upstream"], directory=self.root)
        self.assertIsNone(self.foreign())
        self.git.output([*AUTHOR, "commit", "-q", "--allow-empty", "-m", "four"], directory=self.root)
        self.git.output(["push", "-q", "fork", "main"], directory=self.root)
        self.assertIsNone(self.foreign())

    def test_a_branch_pushed_to_the_user_s_own_fork_without_u_is_accepted(self) -> None:
        push_to_own_fork(self.root, self.git)
        self.assertIsNone(self.foreign())

    def test_each_fixture_case_is_refused_with_its_reason(self) -> None:
        for case, reason in FOREIGN.items():
            with self.subTest(case=case):
                root = own_checkout(temporary_root(self), self.git)
                self.assertEqual(reason, make_foreign(root, self.git, case))
                self.assertEqual(reason, checkout_trust.foreign_checkout(self.git, root))

    def test_a_branch_whose_name_ends_in_a_character_strip_drops_is_read_whole(self) -> None:
        # A name read without its last character would find none of the branch's settings, and so refuse nothing.
        name = "topic\u00a0"
        self.git.output(["checkout", "-q", "-b", name], directory=self.root)
        self.git.output(["config", f"branch.{name}.remote", "someone"], directory=self.root)
        self.git.output(["config", f"branch.{name}.merge", "refs/heads/topic"], directory=self.root)
        self.assertEqual(another_remote("topic", "someone"), self.foreign())

    def test_a_tag_named_like_the_branch_never_renames_the_branch_whose_settings_are_read(self) -> None:
        # git symbolic-ref --short names the branch heads/main beside a tag main, whose settings are none.
        self.git.output(["tag", "main"], directory=self.root)
        # A branch with no upstream is the user's own, as docs/design.md's row on fixture trust states.
        self.assertIsNone(self.foreign())
        follow(self.root, self.git, "origin", "refs/heads/main")
        self.assertIsNone(self.foreign())
        follow(self.root, self.git, "someone", "refs/heads/topic")
        self.assertEqual(another_remote("main", "someone"), self.foreign())

    def test_the_branch_s_own_upstream_setting_git_cannot_read_is_refused_beside_a_tag_of_its_name(self) -> None:
        # The settings read are the branch's own, branch.main.*, never a name --short gives, whose absence would read
        # as no upstream; one git cannot read refuses the checkout.
        self.git.output(["tag", "main"], directory=self.root)
        refused = GitResult(1, "", "error: could not lock config file .git/config\n")
        for word in ("branch.main.remote", "branch.main.merge"):

            def run(command: Sequence[str], timeout: float, word: str = word) -> GitResult:
                return refused if word in command else subprocess_runner(command, timeout)

            with self.subTest(word=word):
                reason = checkout_trust.refusal(
                    functools.partial(checkout_trust.foreign_checkout, GitClient(run), self.root)
                )
                self.assertIsNotNone(reason)
                self.assertIn("cannot read the checkout's branch", reason or "")
                self.assertIn("could not lock config file", reason or "")
                self.assertTrue((reason or "").endswith(f"; {UNREADABLE_STEP}"), reason)

    def test_a_head_naming_a_ref_that_is_no_branch_is_refused(self) -> None:
        self.git.output(["tag", "v1"], directory=self.root)
        self.git.output(["symbolic-ref", "HEAD", "refs/tags/v1"], directory=self.root)
        self.assertEqual(f"its HEAD names refs/tags/v1, not a branch; {NOT_A_BRANCH_STEP}", self.foreign())

    def test_a_detached_head_is_accepted_only_at_a_commit_a_branch_of_origin_holds(self) -> None:
        self.git.output(["checkout", "-q", "--detach", "HEAD"], directory=self.root)
        self.assertEqual(f"its HEAD is detached at a commit no branch of origin holds; {DETACHED_STEP}", self.foreign())
        # The step it names clears it: the commit put on a branch of the user's own, which follows nothing.
        self.git.output(["switch", "-q", "-c", "mine"], directory=self.root)
        self.assertIsNone(self.foreign())
        self.git.output(["checkout", "-q", "--detach", "refs/remotes/origin/main"], directory=self.root)
        self.assertIsNone(self.foreign())

    def test_the_branches_holding_head_are_origin_s_alone_by_their_full_names(self) -> None:
        # origin/topic holds the second commit, origin/main only the first; another remote's branch never counts.
        self.git.output(["update-ref", "refs/remotes/origin/topic", "HEAD"], directory=self.root)
        self.git.output(["update-ref", "refs/remotes/someone/topic", "HEAD"], directory=self.root)
        self.assertEqual(
            ["refs/remotes/origin/topic"], checkout_trust.origin_branches_holding_head(self.git, self.root)
        )
        self.git.output(["checkout", "-q", "--detach", "refs/remotes/origin/main"], directory=self.root)
        self.assertEqual(
            ["refs/remotes/origin/main", "refs/remotes/origin/topic"],
            checkout_trust.origin_branches_holding_head(self.git, self.root),
        )

    def test_a_detached_head_at_a_mirrored_pull_request_s_head_in_a_clone_is_refused(self) -> None:
        # A fork's pull request reaches origin as refs/pull/7/head; a clone that mirrors pull requests' heads fetches
        # it to refs/remotes/origin/pr/7, which is not a branch of origin however its name reads.
        origin = temporary_root(self)
        self.git.output(["clone", "-q", "--bare", str(self.root), str(origin)])
        self.git.output(["update-ref", "refs/pull/7/head", "refs/heads/main"], directory=origin)
        self.git.output(["update-ref", "refs/heads/main", "refs/heads/main~1"], directory=origin)
        clone = temporary_root(self)
        self.git.output(["clone", "-q", str(origin), str(clone)])
        self.git.output(["config", "--add", "remote.origin.fetch", PULL_REQUESTS_REFSPEC], directory=clone)
        self.git.output(["fetch", "-q", "origin"], directory=clone)
        self.git.output(["checkout", "-q", "--detach", "refs/remotes/origin/pr/7"], directory=clone)
        self.assertEqual([], checkout_trust.origin_branches_holding_head(self.git, clone))
        self.assertEqual(
            f"its HEAD is detached at a commit no branch of origin holds; {DETACHED_STEP}",
            checkout_trust.foreign_checkout(self.git, clone),
        )
        self.git.output(["checkout", "-q", "--detach", "refs/remotes/origin/main"], directory=clone)
        self.assertIsNone(checkout_trust.foreign_checkout(self.git, clone))

    def test_a_ref_counts_only_when_origin_s_refspecs_write_it_from_a_branch_alone(self) -> None:
        self.git.output(["update-ref", "refs/remotes/origin/pr/7", "HEAD"], directory=self.root)
        self.git.output(["update-ref", "refs/remotes/origin/topic", "HEAD"], directory=self.root)
        self.git.output(["update-ref", "refs/mirror/heads/side", "HEAD"], directory=self.root)
        cases: dict[tuple[str, ...], list[str]] = {
            # No fetch refspec: nothing is a branch of origin, its name under refs/remotes/origin notwithstanding.
            (): [],
            # The clone's refspec alone writes origin/pr/7 from a branch named pr/7.
            (BRANCHES_REFSPEC,): ["refs/remotes/origin/pr/7", "refs/remotes/origin/topic"],
            # A pull request's refspec may write origin/pr/7 too, so it is never read as a branch.
            (BRANCHES_REFSPEC, PULL_REQUESTS_REFSPEC): ["refs/remotes/origin/topic"],
            (PULL_REQUESTS_REFSPEC,): [],
            # A negative refspec leaves the branch it names out.
            (BRANCHES_REFSPEC, "^refs/heads/topic"): ["refs/remotes/origin/pr/7"],
            # A refspec with no star, and one that writes a branch outside refs/remotes/origin.
            ("refs/heads/topic:refs/remotes/origin/topic", "+refs/heads/*:refs/mirror/heads/*"): [
                "refs/mirror/heads/side",
                "refs/remotes/origin/topic",
            ],
            # A mirror clone's refspec writes every ref from its own name, and only refs/heads/ is a branch.
            ("+refs/*:refs/*",): ["refs/heads/main"],
            # A refspec with no destination writes no local ref.
            ("refs/heads/topic",): [],
        }
        for refspecs, held in cases.items():
            with self.subTest(refspecs=refspecs):
                if self.git.quiet_output(["config", "--get-all", "remote.origin.fetch"], directory=self.root):
                    self.git.output(["config", "--unset-all", "remote.origin.fetch"], directory=self.root)
                for refspec in refspecs:
                    self.git.output(["config", "--add", "remote.origin.fetch", refspec], directory=self.root)
                self.assertEqual(held, checkout_trust.origin_branches_holding_head(self.git, self.root))

    def test_a_branch_following_origin_at_a_ref_that_is_not_a_branch_is_refused(self) -> None:
        for merge in ("refs/merge-requests/7/head", "refs/remotes/origin/pr/7", "refs/tags/v1"):
            with self.subTest(merge=merge):
                follow(self.root, self.git, "origin", merge)
                self.assertEqual(f"its branch main follows {merge}, not a branch; {UPSTREAM_STEP}", self.foreign())

    def add(self, key: str, value: str) -> None:
        self.git.output(["config", "--add", key, value], directory=self.root)

    def unset_upstream(self) -> None:
        """Remove every value of the branch's upstream settings, which `follow` cannot overwrite once one holds two: git
        branch --unset-upstream unsets every value of both."""
        if self.git.quiet_output(["config", "--get-all", "branch.main.merge"], directory=self.root) is not None:
            self.git.output(["branch", "--unset-upstream"], directory=self.root)
        self.assertIsNone(self.git.quiet_output(["config", "--get-regexp", "^branch\\.main\\."], directory=self.root))

    def test_a_pull_request_s_ref_is_refused_before_or_after_another_merge_value(self) -> None:
        # git takes a branch's upstream from its first merge value, and git pull merges every one, so a pull request's
        # ref is refused wherever it stands, through the check each tool runs first.
        for values in (["refs/pull/7/head", "refs/heads/main"], ["refs/heads/main", "refs/pull/7/head"]):
            with self.subTest(values=values):
                self.unset_upstream()
                follow(self.root, self.git, "origin", values[0])
                self.add("branch.main.merge", values[1])
                self.assertEqual(
                    "the checkout may follow another repository's pull request: its branch main follows"
                    f" refs/pull/7/head, a pull request's ref; {PULL_REQUEST_STEP}",
                    checkout_trust.refusal(checkout_trust.reader(self.root)),
                )

    def test_a_branch_setting_merge_or_remote_more_than_once_is_refused_naming_every_value(self) -> None:
        # git reads remote's last value and takes the upstream from merge's first, so neither is read as one value.
        cases = {
            ("branch.main.merge", "refs/heads/topic"): (
                "its branch main sets branch.main.merge more than once: refs/heads/main, refs/heads/topic; "
                + repeated_setting_step("main", "merge")
            ),
            ("branch.main.remote", "someone"): (
                "its branch main sets branch.main.remote more than once: origin, someone; "
                + repeated_setting_step("main", "remote")
            ),
        }
        for (key, value), reason in cases.items():
            with self.subTest(key=key):
                self.unset_upstream()
                follow(self.root, self.git, "origin", "refs/heads/main")
                self.add(key, value)
                self.assertEqual(reason, self.foreign())
        # A fork's remote set first, which git's last value hides, is refused too.
        self.unset_upstream()
        follow(self.root, self.git, "someone", "refs/heads/main")
        self.add("branch.main.remote", "origin")
        self.assertEqual(
            "its branch main sets branch.main.remote more than once: someone, origin; "
            + repeated_setting_step("main", "remote"),
            self.foreign(),
        )

    def test_an_empty_or_valueless_merge_setting_is_refused_never_read_as_no_upstream(self) -> None:
        # git takes an empty merge value as an upstream named '', and refuses a valueless one; neither is unset.
        reason = (
            "its branch main follows an empty name, not a branch; if the branch is your own, remove branch.main.remote"
            " and branch.main.merge with git config --edit"
        )
        follow(self.root, self.git, "origin", "")
        self.assertEqual(reason, self.foreign())
        self.unset_upstream()
        with (self.root / ".git" / "config").open("a", encoding="utf-8") as config:
            config.write('[branch "main"]\n\tremote = origin\n\tmerge\n')
        self.assertEqual(reason, self.foreign())
        # The step names no git branch --unset-upstream, which git refuses beside a merge setting with no value.
        self.assertEqual(128, self.run_unguarded("branch", "--unset-upstream"))

    def test_a_setting_holding_a_newline_is_read_as_the_one_value_git_reads(self) -> None:
        # One fetch refspec holding a newline is one refspec to git, which writes no ref from it, never two refspecs
        # whose second maps a ref another remote wrote under refs/remotes/origin as a branch of origin.
        self.git.output(["config", "--unset-all", "remote.origin.fetch"], directory=self.root)
        self.add("remote.origin.fetch", f"refs/heads/none:refs/heads/none\n{BRANCHES_REFSPEC}")
        self.git.output(["update-ref", "refs/remotes/origin/topic", "HEAD"], directory=self.root)
        self.assertEqual([], checkout_trust.origin_branches_holding_head(self.git, self.root))
        self.git.output(["checkout", "-q", "--detach", "refs/remotes/origin/topic"], directory=self.root)
        self.assertEqual(f"its HEAD is detached at a commit no branch of origin holds; {DETACHED_STEP}", self.foreign())

    def test_a_setting_or_head_git_cannot_read_raises_never_read_as_unset(self) -> None:
        refused = GitResult(1, "", "error: could not lock config file .git/config\n")
        for word in ("branch.main.remote", "branch.main.merge", "symbolic-ref"):

            def run(command: Sequence[str], timeout: float, word: str = word) -> GitResult:
                return refused if word in command else subprocess_runner(command, timeout)

            with self.subTest(word=word), self.assertRaises(GitError) as raised:
                checkout_trust.foreign_checkout(GitClient(run), self.root)
            self.assertIn("could not lock config file", str(raised.exception))

    def test_origin_s_refspecs_git_cannot_read_raise_never_read_as_unset(self) -> None:
        self.git.output(["checkout", "-q", "--detach", "refs/remotes/origin/main"], directory=self.root)

        def run(command: Sequence[str], timeout: float) -> GitResult:
            if "remote.origin.fetch" in command:
                return GitResult(1, "", "error: could not lock config file .git/config\n")
            return subprocess_runner(command, timeout)

        with self.assertRaises(GitError) as raised:
            checkout_trust.foreign_checkout(GitClient(run), self.root)
        self.assertIn("could not lock config file", str(raised.exception))

    def test_a_folder_git_cannot_read_raises(self) -> None:
        outside = self.root.parent / "not a checkout"
        outside.mkdir()
        with self.assertRaises(GitError):
            checkout_trust.foreign_checkout(self.git, outside)

    def test_the_reader_reads_the_checkout_it_names_when_called(self) -> None:
        read = checkout_trust.reader(self.root)
        self.assertIsNone(read())
        follow(self.root, self.git, "origin", "refs/pull/7/head")
        self.assertEqual(f"its branch main follows refs/pull/7/head, a pull request's ref; {PULL_REQUEST_STEP}", read())


class RefusalTests(unittest.TestCase):
    def test_a_checkout_of_the_user_s_own_is_not_refused(self) -> None:
        self.assertIsNone(checkout_trust.refusal(lambda: None))

    def test_a_foreign_checkout_is_refused_naming_why(self) -> None:
        self.assertEqual(
            "the checkout may follow another repository's pull request: its branch main follows refs/pull/7/head, a"
            " pull request's ref",
            checkout_trust.refusal(lambda: "its branch main follows refs/pull/7/head, a pull request's ref"),
        )

    def test_a_checkout_git_cannot_read_is_refused_never_read_as_the_user_s_own(self) -> None:
        def unreadable() -> str | None:
            raise GitError("fatal: not a git repository")

        self.assertEqual(
            f"cannot read the checkout's branch: fatal: not a git repository; {UNREADABLE_STEP}",
            checkout_trust.refusal(unreadable),
        )


def module_of(name: str) -> str:
    """The dotted module a file stands for, by its path from the repository root, such as tools.runtime_canary."""
    return name.removesuffix(".py").replace("/", ".")


def is_canary_option(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and node.value == CANARY_OPTION


class DeployerReader:
    """Where a module reaches a canary home, and whether a checkout_trust.refusal call comes before each place.

    Names resolve in their lexical scopes through the module's imports and simple assignments, as validation's
    CallableResolver reads them, and the runtime canary's own functions stand for themselves inside it."""

    def __init__(self, tree: ast.Module, module: str) -> None:
        self.tree = tree
        self.module = module
        self.resolver = CallableResolver(tree)
        self.functions: dict[int, Function] = {}
        self._enclose(tree, tree)
        self.refusals = [
            node for node in ast.walk(tree) if isinstance(node, ast.Call) and self.name(node.func) in REFUSALS
        ]

    def _enclose(self, node: ast.AST, function: Function) -> None:
        """Record the innermost function or lambda each node runs in, or the module itself."""
        for child in ast.iter_child_nodes(node):
            self.functions[id(child)] = function
            self._enclose(child, child if isinstance(child, (*DEFINED_FUNCTIONS, ast.Lambda)) else function)

    def name(self, node: ast.AST) -> str:
        """The dotted name an expression stands for, with a function the runtime canary defines at its top level
        standing for itself there."""
        name = self.resolver.name(node)
        local = name.removeprefix("<local>.")
        if local != name and self.module in CANARY_MODULES and self.binds_at_top(node, local):
            return f"{self.module}.{local}"
        return name

    def binds_at_top(self, node: ast.AST, name: str) -> bool:
        return (
            isinstance(node, ast.Name)
            and self.resolver.scopes[id(node)].owner(name) is self.resolver.scopes[id(self.tree)]
        )

    def names_a_canary_function(self, node: ast.AST) -> bool:
        """Whether an expression reads, never binds, the runtime canary's function that makes a home or deploys."""
        return (
            isinstance(node, (ast.Name, ast.Attribute))
            and isinstance(node.ctx, ast.Load)
            and self.name(node) in CANARY_NAMES
        )

    def reaches(self) -> bool:
        """Whether the module passes --canary-home or uses the runtime canary's function that makes a home or
        deploys."""
        return any(is_canary_option(node) or self.names_a_canary_function(node) for node in ast.walk(self.tree))

    def uses(self, function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.Name]:
        """Each place the module reads the name a function's definition binds, in the scope that binds it."""
        scopes = self.resolver.scopes
        owner = scopes[id(function)].owner(function.name)
        return [
            node
            for node in ast.walk(self.tree)
            if isinstance(node, ast.Name)
            and node.id == function.name
            and isinstance(node.ctx, ast.Load)
            and scopes[id(node)].owner(node.id) is owner
        ]

    def guarded(self, node: ast.AST, followed: frozenset[int] = frozenset()) -> bool:
        """Whether a refusal comes before a place in its own function or, failing that, before every place the module
        names that function; a place at the top of the module, in a lambda, or in a function never named is not."""
        function = self.functions[id(node)]
        if any(self.functions[id(call)] is function and position(call) < position(node) for call in self.refusals):
            return True
        if not isinstance(function, DEFINED_FUNCTIONS) or id(function) in followed:
            return False
        uses = self.uses(function)
        return bool(uses) and all(self.guarded(use, followed | {id(function)}) for use in uses)

    def unguarded_lines(self) -> list[int]:
        """The lines of each call of the runtime canary's function that makes a home or deploys, and each
        --canary-home option, that no refusal comes before."""
        places = [
            node
            for node in ast.walk(self.tree)
            if is_canary_option(node) or (isinstance(node, ast.Call) and self.names_a_canary_function(node.func))
        ]
        return sorted({getattr(node, "lineno", 0) for node in places if not self.guarded(node)})


def position(node: ast.AST) -> tuple[int, int]:
    return (getattr(node, "lineno", 0), getattr(node, "col_offset", 0))


def unguarded_deployers(sources: dict[str, str]) -> list[str]:
    """The modules, by their paths, that reach a canary home and never call checkout_trust.refusal, or reach one at a
    place no refusal comes before."""
    unguarded: list[str] = []
    for name, text in sorted(sources.items()):
        reader = DeployerReader(ast.parse(text), module_of(name))
        if reader.reaches() and (not reader.refusals or reader.unguarded_lines()):
            unguarded.append(name)
    return unguarded


class EveryDeployerRefusesTests(unittest.TestCase):
    """Every tool that deploys into a canary home refuses a foreign checkout first, through the one shared refusal.

    The reader resolves each name in its lexical scope through the module's imports and simple assignments, as
    validation's CallableResolver reads them, and follows a function the module defines through each place it names the
    function in the scope that binds it. It does not follow:
    - control flow: a refusal counts before a deployment written below it, on whichever branch, and whatever the
      module does with the refusal's result;
    - when a call runs rather than where it starts: a refusal and a deployment are compared by the place each call
      begins, so a deployment among the refusal's own arguments counts as after it, and a function counts as guarded
      once each place naming it comes after the refusal, so a hook registered after the refusal but run before it
      passes;
    - a canary function the module reaches by a string, as getattr(runtime_canary, "deploy") does, or the option
      written with its value in one string, as f"--canary-home={home}" writes it;
    - a function of the runtime canary that deploys through its own helpers, such as canary or checked, called from
      another module: only create_home, start_home, and deploy mark a canary home there;
    - a canary function passed as a value, such as tools/skill_evals.py's Seams default, and called through another
      name: the module only has to call the refusal somewhere;
    - a method, or a function the module calls through an attribute, which has no place the module names it, so a
      deployment there is read as unguarded, as one in a function that calls itself is;
    - the --canary-home option where it is used rather than written: in a constant at the top of a module it is read
      at the top, where no function's refusal comes before it;
    - an import through importlib or __import__, a star import, or a name bound more than once in its scope, which
      CallableResolver leaves unresolved rather than guess which binding a read sees.
    """

    def test_every_tool_reaching_a_canary_home_calls_the_shared_refusal_first(self) -> None:
        sources = {
            path.relative_to(REPOSITORY).as_posix(): path.read_text(encoding="utf-8")
            for path in file_presence.matching(REPOSITORY / "tools", "*.py")
        }
        self.assertEqual([], unguarded_deployers(sources))
        reaching = {
            name for name, text in sources.items() if DeployerReader(ast.parse(text), module_of(name)).reaches()
        }
        self.assertTrue(
            {"tools/runtime_canary.py", "tools/plugin_canary.py", "tools/skill_evals.py"} <= reaching, reaching
        )

    def test_a_module_reaching_a_canary_home_without_the_refusal_is_named(self) -> None:
        violating = {
            "option.py": 'ARGUMENTS = ["--canary-home", "home"]\n',
            "imported.py": "from tools.runtime_canary import create_home\n\nhome = create_home()\n",
            "renamed.py": "from tools.runtime_canary import deploy as put\n\nput(home, source)\n",
            "attribute.py": "from tools import runtime_canary\n\nruntime_canary.deploy(home, source)\n",
            "aliased.py": "from tools import runtime_canary as rc\n\nrc.deploy(home, source)\n",
            "qualified.py": "import tools.runtime_canary\n\ntools.runtime_canary.deploy(home, source)\n",
            "bare.py": "import runtime_canary as canary\n\ncanary.start_home()\n",
        }
        self.assertEqual(sorted(violating), unguarded_deployers(violating))

    def test_a_module_reaching_a_canary_home_before_its_refusal_is_named(self) -> None:
        head = "from tools import checkout_trust\nfrom tools import runtime_canary as rc\n\n\n"
        refuse = "    if checkout_trust.refusal(checkout_trust.reader(root)) is not None:\n        return 1\n"
        violating = {
            "late.py": f"def main():\n    rc.deploy(home, source)\n{refuse}",
            "helper.py": f"def run():\n    rc.deploy(home, source)\n\n\ndef main():\n    run()\n{refuse}    run()\n",
            "other_function.py": f"def main():\n{refuse}    return 0\n\n\ndef other():\n    rc.deploy(home, source)\n",
            "top.py": f"def main():\n{refuse}    return 0\n\n\nrc.deploy(home, source)\n",
            "unnamed.py": f"def main():\n{refuse}    return 0\n\n\ndef entry():\n    rc.create_home()\n",
            "option_first.py": f"def main():\n    arguments = ['--canary-home', home]\n{refuse}",
            "elsewhere.py": f"def check():\n{refuse}\n\ndef main():\n    rc.deploy(home, source)\n    check()\n",
            "assigned.py": f"put = rc.deploy\n\n\ndef main():\n    put(home, source)\n{refuse}",
        }
        violating = {name: head + body for name, body in violating.items()}
        self.assertEqual(sorted(violating), unguarded_deployers(violating))

    def test_a_module_that_refuses_first_or_reaches_no_home_is_not_named(self) -> None:
        conforming = {
            "guarded.py": (
                "from tools import checkout_trust, runtime_canary\n\n"
                "if checkout_trust.refusal(checkout_trust.reader(root)) is None:\n"
                "    runtime_canary.deploy(home, source)\n"
            ),
            "through_helpers.py": (
                "import tools.checkout_trust as trust\n"
                "from tools import runtime_canary as rc\n\n\n"
                "def deploy_home(home):\n"
                "    def put():\n"
                "        return rc.deploy(home, source)\n\n"
                "    return put()\n\n\n"
                "def run(home):\n"
                "    return deploy_home(home), ['--canary-home', str(home)]\n\n\n"
                "def main():\n"
                "    if trust.refusal(trust.reader(root)) is not None:\n"
                "        return 1\n"
                "    home = rc.start_home(rc.create_home)\n"
                "    return run(home)\n"
            ),
            "passed_as_a_value.py": (
                "from tools import checkout_trust, runtime_canary\n\n\n"
                "class Seams:\n"
                "    deploy = runtime_canary.deploy\n\n\n"
                "def main(seams):\n"
                "    if checkout_trust.refusal(seams.checkout) is None:\n"
                "        seams.deploy(home, source)\n"
            ),
            "unrelated.py": "from tools.runtime_canary import quote\n\ndeploy = quote\n\nprint('--canary-homes')\n",
            "own_deploy.py": "def deploy(home):\n    return home\n\n\ndeploy(home)\n",
            # Another function's local variable of the same name is no place the module names the function.
            "shadowed.py": (
                "from tools import checkout_trust, runtime_canary\n\n\n"
                "def run():\n"
                "    runtime_canary.deploy(home, source)\n\n\n"
                "def listed():\n"
                "    run = []\n"
                "    return run\n\n\n"
                "def main():\n"
                "    if checkout_trust.refusal(checkout_trust.reader(root)) is None:\n"
                "        run()\n"
            ),
        }
        self.assertEqual([], unguarded_deployers(conforming))
