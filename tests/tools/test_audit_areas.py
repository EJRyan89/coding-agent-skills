"""Regression suite for tools/audit_areas.py, the loader of audit-repository's script for the tools."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools import audit_areas


def test_the_script_is_registered_under_its_own_name_while_it_runs(tmp_path: Path) -> None:
    # A dataclass looks its class's module up in sys.modules when an annotation is a string, so a script run before
    # it is registered fails at its first such dataclass.
    script = tmp_path / "audit_repository.py"
    script.write_text(
        "from __future__ import annotations\n"
        "import sys\n"
        "from dataclasses import dataclass\n"
        "REGISTERED = sys.modules.get(__name__)\n"
        "@dataclass(frozen=True)\n"
        "class Change:\n"
        "    status: str\n",
        encoding="utf-8",
    )
    with mock.patch.dict(sys.modules), mock.patch.object(audit_areas, "SCRIPT", script):
        module = audit_areas.load()
    assert module.__name__ == "_tools_audit_repository"
    assert module.REGISTERED is module
    assert module.Change("M").status == "M"


def test_a_moved_script_is_named_with_the_system_s_reason(tmp_path: Path) -> None:
    script = tmp_path / "moved.py"
    with pytest.raises(FileNotFoundError) as missing:
        script.read_bytes()
    with (
        mock.patch.dict(sys.modules),
        mock.patch.object(audit_areas, "SCRIPT", script),
        pytest.raises(ImportError) as no,
    ):
        audit_areas.load()
    assert str(no.value) == f"cannot load {script.as_posix()}: {missing.value.strerror}"


def test_a_script_no_import_spec_loads_is_named() -> None:
    # importlib gives no spec, or one with no loader, for a file whose name is not one a module has.
    for spec in (None, mock.Mock(loader=None)):
        with mock.patch("importlib.util.spec_from_file_location", return_value=spec), pytest.raises(ImportError) as no:
            audit_areas.load()
        assert str(no.value) == f"cannot load {audit_areas.SCRIPT.as_posix()}"
