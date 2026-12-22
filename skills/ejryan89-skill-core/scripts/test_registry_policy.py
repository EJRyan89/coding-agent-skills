"""Regression tests for the one reader of the Claude Code policy the Windows registry holds, run on every platform
through a stand-in for winreg."""

from __future__ import annotations

import platform
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace, TracebackType
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import registry_policy

KEY_READ = 0x20019
KEY_WOW64_64KEY = 0x0100
REG_SZ, REG_EXPAND_SZ, REG_DWORD = 1, 2, 4


class FakeKey:
    def __init__(self, values: dict[str, tuple[object, int]]) -> None:
        self.values = values

    def __enter__(self) -> FakeKey:
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        return None


def fake_winreg(
    keys: dict[tuple[str, str], dict[str, tuple[object, int]] | OSError],
) -> tuple[Any, list[tuple[str, str, int, int]]]:
    """A winreg stand-in holding `keys`, each a (hive, path) pair's values or the error opening it raises, and the
    list each OpenKey call is recorded in."""
    opened: list[tuple[str, str, int, int]] = []

    def open_key(hive: str, path: str, reserved: int, access: int) -> FakeKey:
        opened.append((hive, path, reserved, access))
        found = keys.get((hive, path))
        if found is None:
            raise FileNotFoundError(2, "The system cannot find the file specified")
        if isinstance(found, OSError):
            raise found
        return FakeKey(found)

    def query_value(key: FakeKey, name: str) -> tuple[object, int]:
        if name not in key.values:
            raise FileNotFoundError(2, "The system cannot find the file specified")
        return key.values[name]

    module = SimpleNamespace(
        HKEY_LOCAL_MACHINE="HKLM-handle",
        HKEY_CURRENT_USER="HKCU-handle",
        KEY_READ=KEY_READ,
        KEY_WOW64_64KEY=KEY_WOW64_64KEY,
        REG_SZ=REG_SZ,
        REG_EXPAND_SZ=REG_EXPAND_SZ,
        OpenKey=open_key,
        QueryValueEx=query_value,
    )
    return module, opened


POLICY = "SOFTWARE\\Policies\\ClaudeCode"


class PolicyTextTests(unittest.TestCase):
    def read(self, hive: str, keys: dict[tuple[str, str], dict[str, tuple[object, int]] | OSError]) -> str | None:
        module, _ = fake_winreg(keys)
        with mock.patch.object(registry_policy, "registry", return_value=module):
            return registry_policy.policy_text(hive)

    def test_each_hive_gives_the_string_its_settings_value_holds(self) -> None:
        keys: dict[tuple[str, str], dict[str, tuple[object, int]] | OSError] = {
            ("HKLM-handle", POLICY): {"Settings": ('{"a": 1}', REG_SZ)},
            ("HKCU-handle", POLICY): {"Settings": ('{"b": 2}', REG_EXPAND_SZ)},
        }
        self.assertEqual(('{"a": 1}', '{"b": 2}'), (self.read("HKLM", keys), self.read("HKCU", keys)))

    def test_the_key_is_opened_to_read_in_the_64_bit_view(self) -> None:
        module, opened = fake_winreg({("HKLM-handle", POLICY): {"Settings": ("{}", REG_SZ)}})
        with mock.patch.object(registry_policy, "registry", return_value=module):
            registry_policy.policy_text("HKLM")
        self.assertEqual([("HKLM-handle", POLICY, 0, KEY_READ | KEY_WOW64_64KEY)], opened)

    def test_a_missing_key_or_value_gives_none(self) -> None:
        self.assertIsNone(self.read("HKLM", {}))
        self.assertIsNone(self.read("HKLM", {("HKLM-handle", POLICY): {"Other": ("{}", REG_SZ)}}))

    def test_a_value_that_is_no_string_is_refused(self) -> None:
        keys: dict[tuple[str, str], dict[str, tuple[object, int]] | OSError] = {
            ("HKLM-handle", POLICY): {"Settings": (1, REG_DWORD)}
        }
        with self.assertRaises(registry_policy.NotAPolicyString) as context:
            self.read("HKLM", keys)
        self.assertEqual(f"HKLM\\{POLICY} value Settings is not a string (registry type 4)", str(context.exception))

    def test_a_key_that_cannot_be_opened_for_another_reason_raises(self) -> None:
        denied = PermissionError(13, "Access is denied")
        with self.assertRaises(PermissionError):
            self.read("HKLM", {("HKLM-handle", POLICY): denied})

    def test_without_a_registry_there_is_no_value(self) -> None:
        with mock.patch.object(registry_policy, "registry", return_value=None):
            self.assertIsNone(registry_policy.policy_text("HKLM"))

    def test_the_registry_is_winreg_where_the_platform_has_one(self) -> None:
        if sys.platform == "win32":
            import winreg

            self.assertIs(winreg, registry_policy.registry())
        else:
            self.assertIsNone(registry_policy.registry())


class UnderWslTests(unittest.TestCase):
    def test_linux_whose_kernel_release_names_microsoft_is_wsl(self) -> None:
        # WSL 2's kernel release ends in microsoft-standard-WSL2 and WSL 1's in Microsoft.
        for system, release, expected in (
            ("linux", "5.15.167.4-microsoft-standard-WSL2", True),
            ("linux", "4.4.0-19041-Microsoft", True),
            ("linux", "6.8.0-45-generic", False),
            ("darwin", "24.1.0-microsoft", False),
            ("win32", "10", False),
        ):
            with (
                self.subTest(system=system, release=release),
                mock.patch.object(sys, "platform", system),
                mock.patch.object(platform, "release", return_value=release),
            ):
                self.assertIs(expected, registry_policy.under_wsl())
