"""The one redaction of a git remote's URL, and of a git setting's name that holds one, for a message that prints it, so
no credential it holds is printed, the one sentence that refuses a remote with more than one URL, and the one rule for
which settings' names a printed command may hold.

A remote's URL is the user's configuration and may hold a credential, as `https://user:token@host/owner/repo` or a token
alone before the `@`. Git drops the userinfo from a URL in its own messages, but `git config --get-all
remote.<name>.url` and `git remote get-url` answer it as configured, so a script that names the URL in a line an agent
reads prints `flat_text(redacted(url))`: redacted first, so userinfo holding a line break or a control character is gone
before the text is flattened. Git keys some settings by a URL, as `url.<base>.insteadOf`, `http.<url>.extraHeader`, and
`credential.<url>.helper`, so a script that names a setting whose name it read from a configuration prints
`flat_text(redacted_key(key))`.

`redacted` reads two forms. A URL, a scheme and `://`, with a remote helper's `<transport>::` before it or not, as
`persistent-https::https://...`: everything between `://` and the last `@` after it is the userinfo, and becomes
`<credentials>`, a raw `/`, `@`, or line break in it included; then a query becomes `?<redacted>` and a fragment
`#<redacted>`, since git sends a query to the server and a pasted URL may hold a token in either. Where a `?` or `#`
comes before that `@`, the `@` may be a query's or a password may hold the `?`, so all after `://` is `<redacted>`.
Only a `file:///` URL, whose path follows at once, holds no userinfo: git's HTTP transport skips a third slash, so
`https:///user:token@host/repo` sends the token to the host. Any other value, the scp-like `[user@]host:path` or a
path: everything before the last `@` becomes `<credentials>`, since a user name may itself be a token, unless the value
is an absolute path, beginning with `/`, which git reads as a path and never as a user and a host; its `?` and `#` are
its path's own.

`redacted_key` reads a setting's name as its section, its subsection, and the variable after the last dot, and gives
the subsection's URL as `redacted` does: from a scheme and `://` wherever they stand in it, in any section, and, in a
section of URL_SECTIONS, a subsection with no scheme whole, since git takes `credential.<token>@host.helper` too. Any
other name is returned as it is, so a remote or a branch named with an `@` stays legible. Two names that differ only in
what is redacted are given alike, so a caller compares the names as git gave them.

Each redacts the userinfo, the query, and the fragment, and prints the path as given, because the path names the
repository and nothing in it marks a credential.

Stated limit: the redaction may remove text that is no credential. Text before an `@` that is not userinfo, as in
`https://host/o/r@v`, `C:\\a@b\\repo`, or a relative path holding an `@`, is printed as `<credentials>`, and a `?` or
`#` in a URL's path, which a URL writes only percent-encoded, starts what is printed as its query or fragment.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from flat_text import flat_text

# A scheme and `://`, with a remote helper's `<transport>::` before it or not, after any leading whitespace.
URL_START = re.compile(r"\s*(?:[A-Za-z][A-Za-z0-9+.-]*::)?[A-Za-z][A-Za-z0-9+.-]*://")
# A scheme and `://` wherever they stand in a setting's subsection, as in `hasconfig:remote.*.url:https://...`.
KEYED_URL = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://")
# The sections whose every subsection git reads as a URL, with a scheme or without one.
URL_SECTIONS = frozenset({"credential", "http", "url"})
# A setting's name whose every character Bash and PowerShell both read as written in a word with no quotes.
PLAIN_SETTING = re.compile(r"[A-Za-z0-9._/-]+")
CREDENTIALS = "<credentials>"
REDACTED = "<redacted>"


def redacted(url: str) -> str:
    """`url` with its userinfo as `<credentials>` and, in the URL form, its query as `?<redacted>` and its fragment as
    `#<redacted>`, or all after `://` as `<redacted>` where they cannot be told apart; a value that holds none of them
    is returned as it is."""
    start = URL_START.match(url)
    if start is None:
        if url.startswith("/") or "@" not in url:
            return url
        return CREDENTIALS + url[url.rindex("@") :]
    prefix, rest = url[: start.end()], url[start.end() :]
    local = prefix.lower().endswith("file://") and rest.startswith("/")
    at = -1 if local else rest.rfind("@")
    cut = min((index for index in (rest.find("?"), rest.find("#")) if index >= 0), default=len(rest))
    if cut < at:
        return prefix + REDACTED
    shown = CREDENTIALS + rest[at:cut] if at >= 0 else rest[:cut]
    query = f"?{REDACTED}" if rest[cut : cut + 1] == "?" else ""
    fragment = f"#{REDACTED}" if "#" in rest[cut:] else ""
    return prefix + shown + query + fragment


def redacted_key(key: str) -> str:
    """The setting's name `key`, as git lists it, with the URL its subsection holds as `redacted` gives it; a name
    whose subsection holds none is returned as it is."""
    section, _, rest = key.partition(".")
    subsection, dot, variable = rest.rpartition(".")
    url = KEYED_URL.search(subsection)
    if url is None and section.lower() not in URL_SECTIONS:
        return key
    start = 0 if url is None else url.start()
    return f"{section}.{subsection[:start]}{redacted(subsection[start:])}{dot}{variable}" if dot else key


def setting_step(setting: str, step: str) -> str:
    """The step a refusal gives for a setting that holds more than one value: `step`, whose command names `setting`,
    when Bash and PowerShell both read that name as it is written, or else the step to edit the setting by hand, on
    one line, in which no command names it. A name is never quoted into a command instead, since no one quoting serves
    both: PowerShell ends a single-quoted string at a curly quote too, which git takes in a name.

    Stated limit: a step changes the repository's shared configuration alone, so a value set in the global, the system,
    or an included file, or in a worktree's `config.worktree`, stays, and the setting is refused again."""
    if PLAIN_SETTING.fullmatch(setting):
        return step
    return f"edit {flat_text(setting)} with git config --edit, keeping one value"


def several_urls(remote: str, urls: Sequence[str]) -> str:
    """The reason a script gives for refusing `remote`, whose `urls` are more than one, on one line: each URL redacted,
    and the step that keeps one, a command with `<url>` for the URL to keep where `setting_step` allows one, whose
    limit it has."""
    named = " and ".join(flat_text(redacted(url)) for url in urls)
    setting = f"remote.{remote}.url"
    # `git remote set-url` exits 128 on a remote with more than one URL, and its `--delete` on one URL held twice.
    step = setting_step(setting, f"keep one with git config --replace-all {setting} <url>")
    return f"{flat_text(remote)} has more than one URL, {named}, so which repository it names cannot be told; {step}"
