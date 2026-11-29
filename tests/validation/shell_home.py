"""The shell's home, which the root conftest.py names while git runs in a temporary one, so the PowerShell that runs
PSScriptAnalyzer still finds the module the contributor installed for the current user.

The root conftest.py gives every suite's git a temporary home by setting HOME. On macOS and Linux, pwsh takes the folder
of the modules installed for the current user, where `Install-Module -Scope CurrentUser` puts PSScriptAnalyzer, from
XDG_DATA_HOME, or from `.local/share` under HOME when that is unset or empty, so under the temporary home it lists none.
The isolation therefore names the shell's HOME in SHELL_HOME_VARIABLE, a variable git never reads, and toolchain.py
starts each pwsh that looks for or loads the analyzer with `user_modules_environment`: the data folder the shell's pwsh
reads. Every other process a suite starts keeps the temporary home. pwsh on Windows takes that folder from the
Documents folder, which the isolation leaves alone, and reads no XDG_DATA_HOME there.
"""

from __future__ import annotations

from collections.abc import Mapping

import executable_locator

# The variable the root conftest.py names the shell's HOME in while HOME names git's temporary home.
SHELL_HOME_VARIABLE = "VALIDATION_SHELL_HOME"
# The variable pwsh on macOS and Linux reads its data folder from, the modules installed for the current user under it,
# before it falls back to `.local/share` under HOME.
DATA_FOLDER_VARIABLE = "XDG_DATA_HOME"


def user_modules_environment(environment: Mapping[str, str]) -> dict[str, str]:
    """What a pwsh started from `environment` needs added to find the modules installed for the shell's user.

    Nothing when `environment` names a data folder of its own, which pwsh reads as the shell's pwsh does, or names no
    shell home, as outside a suite, where HOME is the shell's own. Nothing, too, when the shell home is not an absolute
    path, which pwsh would read against the folder it starts in, so the analyzer is then reported as not found.
    """
    if environment.get(DATA_FOLDER_VARIABLE):
        return {}
    home = executable_locator.environment_path(SHELL_HOME_VARIABLE, environment)
    return {} if home is None else {DATA_FOLDER_VARIABLE: str(home / ".local" / "share")}
