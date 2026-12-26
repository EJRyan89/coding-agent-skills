"""The one reader of a GitHub repository from a git remote's URL, the one reader of a checkout's remote, and the one
spelling of the characters a repository's owner and name hold.

A checkout's origin names its GitHub repository in one of the forms git writes for github.com: HTTPS
(`https://github.com/<owner>/<repo>`, with a user before the host or not), scp-like SSH
(`git@github.com:<owner>/<repo>`), or an SSH URL (`ssh://git@github.com/<owner>/<repo>`, with a port or not), each
with or without `.git` and a trailing `/`. The whole URL must be one of them, so a URL on another host that holds
`github.com/<owner>/<repo>` in its path is not a GitHub remote. A user before the host holds no `/`, `?`, or `#`,
since each ends a URL's authority as git and `urllib.parse.urlsplit` read it: in `https://example.com#@github.com/o/r`
the host is `example.com`, and what follows the `#` is its fragment, never a user and a host.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from git_client import GitClient, output_line
from remote_url import several_urls

# The characters a repository's owner and name are made of: letters, digits, `_`, `.`, and `-`, as a character class's
# body. Every reader of an `owner/name` here builds on it, so the readers accept one set of characters; a reader with a
# narrower rule, as the review core's repository identity reads the owner by GitHub's login rule and refuses a name
# made only of dots, builds that rule on this class.
REPOSITORY_CHARACTERS = "A-Za-z0-9_.-"
# An owner and a name, each a run of REPOSITORY_CHARACTERS, as a pattern another may embed.
OWNER_AND_NAME = rf"[{REPOSITORY_CHARACTERS}]+/[{REPOSITORY_CHARACTERS}]+"
# ASCII: ignoring case without it, a dotless i reads as the i of `github`, though it spells another host.
GITHUB_REMOTE = re.compile(
    r"(?:https?://(?:[^@/?#]+@)?github\.com/|ssh://git@github\.com(?::\d+)?/|git@github\.com:)"
    # The name's run is lazy, so a `.git` the URL ends with is left to the suffix after it.
    rf"({OWNER_AND_NAME}?)(?:\.git)?/?",
    re.IGNORECASE | re.ASCII,
)


def github_repository(url: str) -> str | None:
    """`owner/name` as the remote's URL writes it, or None when the URL, its surrounding whitespace aside, is not one
    of the github.com forms."""
    match = GITHUB_REMOTE.fullmatch(url.strip())
    return match.group(1) if match else None


class SeveralUrls(Exception):
    """A remote with more than one URL, whose message is `several_urls`' reason. git fetches from the first, an empty
    one resetting the list, while `config --get` answers the last, so which repository the remote names cannot be
    told."""


@dataclass(frozen=True)
class Remote:
    """A remote as `remote_repository` reads it: its URL as configured, None when it has none, which may hold a
    credential, and the GitHub repository it names, `owner/name`, None when it names none."""

    url: str | None
    repository: str | None


def remote_repository(client: GitClient, directory: str | Path, remote: str = "origin") -> Remote:
    """The remote of the checkout at `directory`, and the GitHub repository git fetches it from: the one the URL names
    with `insteadOf` applied, or, when that URL is not a github.com one, as a rewrite to a mirror or a path is not, the
    one the URL names as configured. Where git pushes, by `pushurl` or `pushInsteadOf`, is not read.

    Raises SeveralUrls for a remote with more than one URL, and GitError when git cannot answer.
    """
    # Read with -z, which ends each value with NUL, a byte no value holds, so a value holding a newline is one value.
    values = client.quiet_output(["config", "-z", "--get-all", f"remote.{remote}.url"], directory=directory)
    if values is None:
        return Remote(None, None)
    urls = values.removesuffix("\0").split("\0")
    if len(urls) > 1:
        raise SeveralUrls(several_urls(remote, urls))
    fetched = github_repository(output_line(client.output(["remote", "get-url", remote], directory=directory)))
    return Remote(urls[0], fetched or github_repository(urls[0]))
