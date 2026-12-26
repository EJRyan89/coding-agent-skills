"""The one probe of whether a permission a suite sets can refuse the process running it, the one probe of whether it
can make a symbolic link to a file, and their own tests.

A file mode refuses neither a read nor a change in a folder to root on Linux and macOS, so a test that expects such a
refusal holds only for another user. `can_deny_access` is the condition such a test, or the case it leaves out, reads,
imported from this suite as the suites under skills/, `.claude/skills/`, and `tests/` import other suites' helpers, so
no suite reads the user it runs as itself: repository validation refuses that read anywhere else, and a permission a
suite sets that only another user is refused by, outside a skip on this probe.

`makes_file_links` is the condition a test that makes a symbolic link reads, imported the same way: Windows withholds
the privilege a link needs from an account outside Developer Mode and not elevated.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

import pytest

# Windows' ERROR_PRIVILEGE_NOT_HELD, which it gives an account that may make no symbolic link.
WINDOWS_PRIVILEGE_NOT_HELD = 1314


def can_deny_access() -> bool:
    """Whether a permission can refuse this process a file or a change in a folder: always on Windows, where a handle
    that shares nothing holds a file and a suite leaves a folder's permission out by its platform condition, and
    elsewhere for any user but root, whom no file mode stops, nor a folder's."""
    return sys.platform == "win32" or os.geteuid() != 0


def link_privilege_withheld(error: OSError) -> bool:
    """Whether Windows refused a symbolic link because the account may not make one."""
    return sys.platform == "win32" and getattr(error, "winerror", None) == WINDOWS_PRIVILEGE_NOT_HELD


def makes_file_links() -> bool:
    """Whether this process can make a symbolic link to a file: on every platform but Windows, and there where the
    account holds the privilege, as continuous integration's runners do. Any other failure to make one is raised."""
    with tempfile.TemporaryDirectory(prefix="link-probe ") as folder:
        try:
            (Path(folder) / "link").symlink_to(Path(folder) / "nothing")
        except OSError as error:
            if not link_privilege_withheld(error):
                raise
            return False
    return True


@pytest.mark.parametrize(("euid", "expected"), [(0, False), (1000, True)])
def test_a_mode_refuses_every_user_but_root_on_linux_and_macos(
    monkeypatch: pytest.MonkeyPatch, euid: int, expected: bool
) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(os, "geteuid", lambda: euid, raising=False)
    assert can_deny_access() is expected


def test_windows_can_deny_access_whoever_runs_it(monkeypatch: pytest.MonkeyPatch) -> None:
    def unread() -> int:
        raise AssertionError("the user was read on Windows")

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(os, "geteuid", unread, raising=False)
    assert can_deny_access() is True


@pytest.mark.skipif(sys.platform == "win32", reason="Windows keeps no permission bits but read-only")
def test_the_probe_says_whether_a_mode_refuses_this_process_a_read(tmp_path: Path) -> None:
    held = tmp_path / "held.txt"
    held.write_text("x", encoding="utf-8")
    held.chmod(0)
    try:
        try:
            held.read_bytes()
        except PermissionError:
            refused = True
        else:
            refused = False
    finally:
        held.chmod(0o600)
    assert can_deny_access() is refused


def refused_link(code: int) -> OSError:
    """What Windows raises for a link it refuses with the code, with its winerror on any platform."""
    error = OSError(22, "the link is refused", None, code)
    vars(error)["winerror"] = code
    return error


def test_the_link_probe_says_no_only_where_windows_withholds_the_privilege(monkeypatch: pytest.MonkeyPatch) -> None:
    withheld = refused_link(WINDOWS_PRIVILEGE_NOT_HELD)
    with mock.patch.object(Path, "symlink_to"):
        assert makes_file_links()
    monkeypatch.setattr(sys, "platform", "win32")
    with mock.patch.object(Path, "symlink_to", side_effect=withheld):
        assert not makes_file_links()
    # Any other refusal is a failure of its own, never read as a platform that makes no link.
    with mock.patch.object(Path, "symlink_to", side_effect=refused_link(5)), pytest.raises(OSError, match="refused"):
        makes_file_links()
    monkeypatch.setattr(sys, "platform", "linux")
    with mock.patch.object(Path, "symlink_to", side_effect=withheld), pytest.raises(OSError, match="refused"):
        makes_file_links()


def test_links_can_be_made_on_every_platform_but_windows_and_in_continuous_integration() -> None:
    # A skip fails nothing, so runners that lost the privilege would leave out every link test unseen.
    assert makes_file_links() or (sys.platform == "win32" and os.environ.get("GITHUB_ACTIONS") != "true")
