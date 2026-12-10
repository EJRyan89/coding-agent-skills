"""The one probe of whether a permission a suite sets can refuse the process running it, and its own tests.

A file mode refuses neither a read nor a change in a folder to root on Linux and macOS, so a test that expects such a
refusal holds only for another user. `can_deny_access` is the condition such a test, or the case it leaves out, reads,
imported from this suite as the suites under skills/, `.claude/skills/`, and `tests/` import other suites' helpers, so
no suite reads the user it runs as itself: repository validation refuses that read anywhere else, and a permission a
suite sets that only another user is refused by, outside a skip on this probe.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest


def can_deny_access() -> bool:
    """Whether a permission can refuse this process a file or a change in a folder: always on Windows, where a handle
    that shares nothing holds a file and a suite leaves a folder's permission out by its platform condition, and
    elsewhere for any user but root, whom no file mode stops, nor a folder's."""
    return sys.platform == "win32" or os.geteuid() != 0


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
