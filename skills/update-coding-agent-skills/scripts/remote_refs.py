"""The update's two calls to the clone's `origin`: the tag check and the fetch, run through ejryan89-skill-core's
`GitClient` rather than from Bash.

A person starts the update, but the agent that runs it shows no terminal and answers no dialog, so a prompt would hold
it with no end. `GitClient` runs each command as every git command a skill's Python runs: with no stdin, no terminal
prompt, no askpass helper, whether `GIT_ASKPASS`, `core.askPass`, or `SSH_ASKPASS` names one, no Git Credential
Manager dialog, none of git's repository-selecting variables, and a time limit, so a remote that wants a credential
the helpers cannot give without asking, or that never answers, fails at once or within the limit, and the update
stops with `FETCH_FAILED` before anything is merged or deployed. `update.sh` runs this from the copy of the skill the
deployment installed, beside the ejryan89-skill-core it imports.

Usage:
  python remote_refs.py shadows <clone> [--seconds <seconds>]
  python remote_refs.py fetch <clone> [--seconds <seconds>]

`shadows` lists the tags on origin named like a branch the update reads, `refs/tags/main` and `refs/tags/origin/main`,
in any case, since a disk that compares names without case takes one for the other, printing `ON_ORIGIN <tag>` for
each, then `IN_CLONE <tag>` for each such tag the clone holds, then `CHECKED`. `fetch` fetches origin's main into
`refs/remotes/origin/main`, with origin's tags but those two by their exact names, then prints `IN_CLONE <tag>` for
each such tag the clone holds, as one in another case the fetch brought, then `FETCHED`. Either prints a last line
`ORIGIN_FAILED <reason>` instead when origin failed, as `GitError.origin_failed` tells it: git ran and failed with no
line of its own naming a fault in the clone, a path inside its git directory whatever that directory is called among
them, or ran out its time limit, git's error or the limit on one line. It prints `FAILED <reason>` for any other
failure, which `update.sh` must not report as origin's: git missing, unable to start, or leaving programs it started
that could not be ended, a clone that is no repository, a failure in the clone itself, such as a ref git could not lock
or an object it could not write, or `FAILED cannot read the clone's tags: <reason>` when git cannot list them, and a
failure of this script's own.
`--seconds` is each command's time limit, retries of a transient fault included; it defaults to the client's.

Exit status:
  0  CHECKED, after any ON_ORIGIN and IN_CLONE lines; or FETCHED, after any IN_CLONE lines
  1  a last line ORIGIN_FAILED <reason>: git could not reach origin, was refused, failed there, or ran out its time
     limit; or a last line FAILED <reason>: git is missing, could not start, or left programs it started that could
     not be ended, the clone is no repository, git failed in the clone itself or could not list its tags, or the
     script itself failed
  2  a usage error
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

from console import run_main

import argparse

from flat_text import flat_text
from git_client import DEFAULT_TIMEOUT_SECONDS, GitClient, GitError, output_lines
from seconds_option import positive_seconds

MAIN = "refs/heads/main"
ORIGIN_MAIN = "refs/remotes/origin/main"
# Tags git would resolve before the branches the update names by their short names, main and origin/main.
SHADOWING_TAGS = ("refs/tags/main", "refs/tags/origin/main")
# A disk that compares names without case takes one for the other: Windows compares their upper case, which also takes
# U+0131, a dotless i, for i, and for the letters these tags hold every pair macOS's case folding makes one has one
# upper case too. A name equal to a shadowing tag in upper case is read as that tag, whatever the disk it is on.
FETCH_HELP = "fetch origin's main and its tags but those named like main or origin/main"


class CloneTagsUnreadable(Exception):
    """The clone's tags could not be listed: a failure of the clone, never of origin."""


def shadows_branch(name: str) -> bool:
    """Whether a tag's full name would be taken for one of `SHADOWING_TAGS` on some disk."""
    return any(name.upper() == tag.upper() for tag in SHADOWING_TAGS)


def shadowing_tags(git: GitClient, clone: Path, seconds: float) -> list[str]:
    """The tags on origin that shadow a branch; raises GitError when git cannot list them. Every tag is listed, since
    git matches a pattern in its own case alone."""
    listed = git.output(["ls-remote", "--tags", "--refs", "origin"], directory=clone, timeout=seconds)
    names = (line.split("\t", 1)[-1] for line in output_lines(listed))
    return [name for name in names if shadows_branch(name)]


def clone_shadowing_tags(git: GitClient, clone: Path, seconds: float) -> list[str]:
    """The clone's tags that shadow a branch; raises CloneTagsUnreadable when git cannot list them, so tags that
    cannot be read never read as none."""
    try:
        listed = git.output(["for-each-ref", "--format=%(refname)", "refs/tags"], directory=clone, timeout=seconds)
    except GitError as error:
        raise CloneTagsUnreadable(str(error)) from error
    return [name for name in output_lines(listed) if shadows_branch(name)]


def fetch(git: GitClient, clone: Path, seconds: float) -> None:
    """Fetch origin's main and its tags, but a tag named exactly like a branch, which origin may have published since
    the check; raises GitError when the fetch fails. A refspec leaves a tag out by its exact name alone, so the caller
    lists the clone's shadowing tags after it."""
    refspecs = [f"+{MAIN}:{ORIGIN_MAIN}", *(f"^{tag}" for tag in SHADOWING_TAGS)]
    git.output(["fetch", "--quiet", "--tags", "origin", *refspecs], directory=clone, timeout=seconds)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Check origin for shadowing tags, or fetch origin's main.")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, purpose in (("shadows", "list the tags on origin named like main or origin/main"), ("fetch", FETCH_HELP)):
        command = commands.add_parser(name, help=purpose)
        command.add_argument("clone", type=Path, help="the coding-agent-skills clone")
        command.add_argument(
            "--seconds",
            type=positive_seconds,
            default=DEFAULT_TIMEOUT_SECONDS,
            help="the command's time limit in seconds",
        )
    options = parser.parse_args(argv)
    git = GitClient()
    try:
        if options.command == "shadows":
            for tag in shadowing_tags(git, options.clone, options.seconds):
                print(f"ON_ORIGIN {flat_text(tag)}")
        else:
            fetch(git, options.clone, options.seconds)
        for tag in clone_shadowing_tags(git, options.clone, options.seconds):
            print(f"IN_CLONE {flat_text(tag)}")
        print("CHECKED" if options.command == "shadows" else "FETCHED")
    except CloneTagsUnreadable as error:
        print(f"FAILED cannot read the clone's tags: {flat_text(str(error))}")
        return 1
    except GitError as error:
        # Only git's answer about origin, or its silence past the limit, is origin's failure; a git that could not
        # run, or that failed in the clone, says nothing of origin. For an answered failure alone, whose lines may
        # name a fault in the clone, the clone's git directory is asked for, within the same limit, so a fault git
        # names only by a path inside it is the clone's whatever that directory is called; no other failure has such
        # a line, so none starts another git.
        answered = error.kind == "git"
        git_directory = git.common_git_directory(directory=options.clone, timeout=options.seconds) if answered else None
        if error.origin_failed(git_directory):
            print(f"ORIGIN_FAILED {flat_text(str(error))}")
        else:
            print(f"FAILED {flat_text(str(error))}")
        return 1
    return 0


if __name__ == "__main__":
    run_main(lambda: main(sys.argv[1:]))
