"""The one reader of the Claude Code policy the Windows registry holds, for a script that must find what it chooses.

An administrator deploys Claude Code's managed settings on Windows as JSON in a `REG_SZ` or `REG_EXPAND_SZ` value named
`Settings` under `SOFTWARE\\Policies\\ClaudeCode`, in `HKEY_LOCAL_MACHINE`, or, user-writable, in
`HKEY_CURRENT_USER` (https://code.claude.com/docs/en/managed-settings, "Where each mechanism stores the policy").
`policy_text` reads that value, in the 64-bit view, and nothing else in the registry; where the platform has no
registry, as Linux and macOS have none, there is no value to read. It parses nothing: the caller reads the JSON as it
reads a settings file.

On WSL, Claude Code may inherit the Windows managed settings instead, when `wslInheritsWindowsSettings` is on (the same
page, "How Claude Code combines managed sources"). Those live on the Windows side, which a Linux process does not read
here; `under_wsl` says only whether this process runs on WSL, so a caller can name that source as one it cannot read.
"""

from __future__ import annotations

import platform
import sys
from types import ModuleType

PLATFORM_ALLOWED = {
    "winreg": "Windows keeps Claude Code's managed policy in the registry, which only winreg reads; elsewhere the "
    "module is absent and there is no value to read",
    "sys.platform": "only Windows has the registry winreg reads, and only Linux runs under WSL",
    "platform.release": "WSL's Linux kernel names Microsoft in its release, which is how a process tells it runs on "
    "WSL, where Claude Code may inherit the Windows managed settings",
}
INDIRECTION_ALLOWED = {
    "registry": "hands back the winreg module as a value, so the suite stands in for it on every platform, where the "
    "module is absent",
}

POLICY_KEY = "SOFTWARE\\Policies\\ClaudeCode"
POLICY_VALUE = "Settings"


class NotAPolicyString(ValueError):
    """The policy value holds something other than a string, which no JSON settings object is."""


def registry() -> ModuleType | None:
    """The winreg module, or None where the platform has no registry."""
    if sys.platform != "win32":
        return None
    import winreg

    return winreg


def policy_text(hive: str) -> str | None:
    """The string the `Settings` value holds under POLICY_KEY in `hive`, `HKLM` or `HKCU`, or None where the key or
    the value is absent or the platform has no registry. Raises NotAPolicyString for a value of another type, and
    OSError for a key or value that cannot be read for another reason, such as one access is denied to."""
    winreg = registry()
    if winreg is None:
        return None
    try:
        root = winreg.HKEY_LOCAL_MACHINE if hive == "HKLM" else winreg.HKEY_CURRENT_USER
        with winreg.OpenKey(root, POLICY_KEY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            value, kind = winreg.QueryValueEx(key, POLICY_VALUE)
    except FileNotFoundError:
        return None
    if kind not in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) or not isinstance(value, str):
        raise NotAPolicyString(f"{hive}\\{POLICY_KEY} value {POLICY_VALUE} is not a string (registry type {kind})")
    return value


def under_wsl() -> bool:
    """Whether this process runs on Linux under WSL, whose kernel release names Microsoft: WSL 2's ends in
    `microsoft-standard-WSL2`, and WSL 1's in `Microsoft`."""
    return sys.platform == "linux" and "microsoft" in platform.release().lower()
