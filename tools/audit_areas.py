"""audit-repository's script as a module, for the tools that work on its areas or write its briefs.

A repository skill is no sibling ejryan89-skill-core's sibling_scripts reaches, so the script is loaded from its file,
and its folder never goes on sys.path.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

SCRIPT = Path(__file__).resolve().parents[1] / ".claude" / "skills" / "audit-repository" / "scripts"
SCRIPT /= "audit_repository.py"
# The name the module is registered under, which no import of the script or anything else uses.
MODULE = "_tools_audit_repository"

INDIRECTION_ALLOWED = {
    "load": (
        "loads audit-repository's script from its file, since a repository skill is no sibling sibling_scripts "
        "reaches and validation's mypy_path names only a skills/<name>/scripts directory on sys.path; the file is "
        "named by SCRIPT, a literal path"
    ),
}


def load() -> ModuleType:
    """The script's module, registered in sys.modules before it runs: a dataclass looks its class's module up there
    when an annotation is a string, as the script's are. ImportError names a script that is not there or cannot be
    read. Each call loads it again, with exception classes of its own, so a tool loads it once."""
    spec = importlib.util.spec_from_file_location(MODULE, SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {SCRIPT.as_posix()}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    # importlib gives a spec with a loader for a .py path that is not there, and only running it reads the file.
    except OSError as exc:
        raise ImportError(f"cannot load {SCRIPT.as_posix()}: {exc.strerror or exc}") from exc
    return module
