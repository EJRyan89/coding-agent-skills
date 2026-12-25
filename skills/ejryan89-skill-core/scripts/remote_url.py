"""The one redaction of a git remote's URL for a message that prints it, so no credential it holds is printed.

A remote's URL is the user's configuration and may hold a credential, as `https://user:token@host/owner/repo` or a token
alone before the `@`. Git anonymizes a URL in its own messages, but `git config --get-all remote.<name>.url` and
`git remote get-url` answer it as configured, so a script that names the URL in a line an agent reads prints
`flat_text(redacted(url))`: redacted first, so userinfo holding a line break or a control character is gone before the
text is flattened.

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

It redacts the userinfo, the query, and the fragment, and prints the path as given, because the path names the
repository and nothing in it marks a credential.

Stated limit: the redaction may remove text that is no credential. Text before an `@` that is not userinfo, as in
`https://host/o/r@v`, `C:\\a@b\\repo`, or a relative path holding an `@`, is printed as `<credentials>`, and a `?` or
`#` in a URL's path, which a URL writes only percent-encoded, starts what is printed as its query or fragment.
"""

from __future__ import annotations

import re

# A scheme and `://`, with a remote helper's `<transport>::` before it or not, after any leading whitespace.
URL_START = re.compile(r"\s*(?:[A-Za-z][A-Za-z0-9+.-]*::)?[A-Za-z][A-Za-z0-9+.-]*://")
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
