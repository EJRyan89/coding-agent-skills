"""A prepared run's run.json, read field by field: a run as prepare writes it loads unchanged, one prepared before an
optional field was recorded loads without it, and the first field missing, unknown, or of the wrong kind or shape is
refused by name, by load_run and in the FAILED line of every step that reads the run."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import io
import json
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

import github_client
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import review_pipeline
import review_run
from executable_locator import PYTHON
from test_review_archive import unlistable, unstatable
from test_review_runtime_validation import directory_link


def prepared_state(**fields: Any) -> dict[str, Any]:
    """A run.json as prepare writes it for an inline re-review by specialists, every optional field there, with
    `fields` in place of its own."""
    state: dict[str, Any] = {
        "schema_version": 3,
        "selector": "example/one#12",
        "mode": "re-review",
        "canary": False,
        "fixture": None,
        "config_path": "/config/code-review.json",
        "host": "copilot-cli",
        "runtime": "copilot-cli",
        "dispatch": "inline",
        "kind": "specialists",
        "request_path": "/run/request.json",
        "reviewer_root": "/run/reviewer",
        "result_path": "/run/result.json",
        "adapter": {
            "name": "example-review",
            "scope": "repository",
            "source": "base",
            "source_commit": "f" * 40,
            "source_hashes": {"review/SKILL.md": "a" * 64},
        },
        "roles": [
            {"id": "generic-review", "prompt_file": "/run/work/generic.md", "result_file": "/run/work/generic.json"},
            {
                "id": "python-reviewer",
                "prompt_file": "/run/work/python.md",
                "result_file": "/run/work/python.json",
                "model": None,
                "effort": "high",
            },
        ],
        "attempts": {"generic-review": 1, "python-reviewer": 0},
        "dispatched_at": {"generic-review": 10_000.5},
        "offered": {"generic-review": {"attempt": 1, "at": 10_300.5}, "python-reviewer": {"attempt": 0, "at": 10_000}},
        "taken": {"generic-review": 1},
        "rehanded": {"python-reviewer": 0},
        "snapshot": {"source": "checkout", "files": 3},
        "source_repository": None,
        "snapshot_stamp": None,
        "notes": ["Scope full, could not compare with v1 (requested auto: first re-review)."],
        "patches": {"app.py": {"sha256": "c" * 64, "lines": [1, 2]}},
        "scope": {
            "requested": "auto",
            "used": "full",
            "reason": "first re-review",
            "since_version": 1,
            "files_changed": None,
            "files_total": 3,
            "lines_changed": None,
            "lines_total": 40,
        },
        "uncovered_files": ["assets/logo.png"],
        "documents_without_reviewer": ["docs/plan.md"],
        "archive_base": {"version": 1, "ledger_sha256": "d" * 64},
        "documents": {"docs/spec.pdf": ["page 1, line 1", ""]},
        "restricted": {"/runs/one/closing-issues.json": ["completeness"]},
        "language_guidance": {"suite:language/python": "/suite/references/languages/python.md"},
        "seal": {
            "files": {"request.json": "a" * 64, "work/plan.json": "b" * 64},
            "results": {"generic-review": "e" * 64},
        },
        "accepted": {"generic-review": "f" * 64},
        "prepared": {"request.json": "a" * 64, "work/generic.md": "d" * 64},
    }
    state.update(fields)
    return state


def write_run(run: Path, state: dict[str, Any]) -> None:
    (run / review_run.RUN_FILE).write_text(json.dumps(state), encoding="utf-8")


def changed(change: Callable[[dict[str, Any]], object]) -> dict[str, Any]:
    """A prepared run.json with `change` applied to it."""
    state = prepared_state()
    change(state)
    return state


def test_a_run_as_prepare_writes_it_loads_unchanged(tmp_path: Path) -> None:
    state = prepared_state()
    write_run(tmp_path, state)
    loaded = review_run.load_run(tmp_path)
    assert state == loaded
    assert json.dumps(state, sort_keys=True) == json.dumps(loaded, sort_keys=True)


def test_a_run_json_whose_name_is_absent_for_a_moment_loads_after_short_waits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Holds on every platform, by injected refusals: dispatch and the host replace run.json while other steps load it,
    # and on Windows the replace may hide the name for a moment, in bursts under load, so load_run waits it out.
    state = prepared_state()
    write_run(tmp_path, state)
    run_file = tmp_path / review_run.RUN_FILE
    real_open = Path.open
    absent: list[Path] = []
    waits: list[float] = []

    def open_(path: Path, *args: Any, **kwargs: Any) -> Any:
        if path == run_file and len(absent) < 2:
            absent.append(path)
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(path))
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_)
    monkeypatch.setattr(time, "sleep", waits.append)
    assert state == review_run.load_run(tmp_path)
    assert (waits, len(absent)) == ([0.01, 0.02], 2)


def test_the_inline_seal_passes_over_only_folders_so_a_file_it_cannot_stat_is_still_sealed(tmp_path: Path) -> None:
    run = tmp_path.resolve()
    work = run / "work"
    (work / "nested").mkdir(parents=True)
    (run / "source").mkdir()
    for path in (run / "request.json", work / "plan.json", work / "generic.json", run / "source" / "app.py"):
        path.write_text(path.name, encoding="utf-8")
    role = {"id": "generic-review", "prompt_file": str(work / "generic.md"), "result_file": str(work / "generic.json")}
    state: Any = prepared_state(roles=[role], result_path=str(run / "result.json"))
    # A role's result and the run's own, with whatever is kept beside one, are the reviewers' and check's to write.
    for path in (work / "generic.json", run / "result.json"):
        for name in (path.name, f"{path.name}.accepted", f"{path.name}.rejected-1"):
            path.with_name(name).write_text(name, encoding="utf-8")
    with unstatable(work / "plan.json"):
        sealed = review_run.sealed_files(run, state)
    digest = hashlib.sha256(b"plan.json").hexdigest()
    assert {"request.json": hashlib.sha256(b"request.json").hexdigest(), "work/plan.json": digest} == sealed


def test_the_inline_seal_refuses_a_folder_it_cannot_list_rather_than_leave_its_files_out(tmp_path: Path) -> None:
    # rglob matches nothing in a folder it cannot list, so a seal from it would leave that folder's files unsealed.
    run = tmp_path.resolve()
    work = run / "work"
    work.mkdir()
    (work / "plan.json").write_text("plan", encoding="utf-8")
    state: Any = prepared_state(roles=[], result_path=str(run / "result.json"))
    with unlistable(work), pytest.raises(PermissionError) as raised:
        review_run.sealed_files(run, state)
    assert str(work) == raised.value.filename


def test_the_copy_check_accepts_lies_beside_the_result_under_its_name(tmp_path: Path) -> None:
    role = {"result_file": str(tmp_path / "work" / "sql-review.retry-1.result.json")}
    assert review_run.accepted_result(role) == tmp_path / "work" / "sql-review.retry-1.result.json.accepted"


@pytest.mark.parametrize("name", ["source", review_run.SOURCE_REPOSITORY])
def test_the_inline_seal_never_lists_the_snapshot_or_the_fixture_repository(tmp_path: Path, name: str) -> None:
    # Their own manifest and blob ids hold them, so the seal prunes them unlisted and a refused listing there is moot.
    run = tmp_path.resolve()
    (run / name).mkdir()
    (run / name / "app.py").write_text("app", encoding="utf-8")
    (run / "request.json").write_text("request", encoding="utf-8")
    state: Any = prepared_state(roles=[], result_path=str(run / "result.json"))
    with unlistable(run / name):
        sealed = review_run.sealed_files(run, state)
    assert {"request.json": hashlib.sha256(b"request").hexdigest()} == sealed


# Every field a run prepared before it was recorded may lack, named here apart from the shape the reader takes them
# from, and a role's model and effort, which an entrypoint's role never has.
OPTIONAL_FIELDS = (
    "dispatch",
    "dispatched_at",
    "offered",
    "taken",
    "rehanded",
    "snapshot",
    "source_repository",
    "snapshot_stamp",
    "archive_base",
    "documents",
    "documents_without_reviewer",
    "restricted",
    "seal",
    "language_guidance",
    "accepted",
    "prepared",
)


@pytest.mark.parametrize("name", OPTIONAL_FIELDS)
def test_a_run_prepared_before_an_optional_field_loads_without_it(tmp_path: Path, name: str) -> None:
    state = prepared_state()
    del state[name]
    write_run(tmp_path, state)
    assert state == review_run.load_run(tmp_path)


@pytest.mark.parametrize("value", [[], "python.md", {"suite:language/python": 5}, {"suite:language/python": ""}])
def test_language_guidance_of_another_shape_is_refused(tmp_path: Path, value: Any) -> None:
    # Each reference names the file a later step holds to its recorded hash, so a run naming no file for it is refused.
    state = prepared_state()
    state["language_guidance"] = value
    write_run(tmp_path, state)
    with pytest.raises(review_run.PipelineFieldError) as raised:
        review_run.load_run(tmp_path)
    assert "run.language_guidance" in str(raised.value)


@pytest.mark.parametrize("path", [" ", "\u00a0", "folder/ "])
def test_an_uncovered_file_git_names_by_whitespace_alone_loads(tmp_path: Path, path: str) -> None:
    state = prepared_state(uncovered_files=[path])
    write_run(tmp_path, state)
    assert review_run.load_run(tmp_path)["uncovered_files"] == [path]


def test_a_role_s_retry_files_load_and_a_malformed_list_is_refused(tmp_path: Path) -> None:
    state = prepared_state()
    retries = [{"prompt_file": "/run/work/a.retry-1.prompt.md", "result_file": "/run/work/a.retry-1.result.json"}]
    state["roles"][0]["retries"] = retries
    write_run(tmp_path, state)
    assert retries == review_run.load_run(tmp_path)["roles"][0].get("retries")
    for value, refused in (
        (None, r"run\.roles\[0\]\.retries must be an array"),
        ([{"prompt_file": "p.md"}], r"run\.roles\[0\]\.retries\[0\] must be an object with field result_file"),
        ([{**retries[0], "attempt": 1}], r"run\.roles\[0\]\.retries\[0\] must be an object of known fields"),
        ([{**retries[0], "result_file": ""}], r"run\.roles\[0\]\.retries\[0\]\.result_file must be a non-empty"),
        ([{**retries[0], "prompt_file": 5}], r"run\.roles\[0\]\.retries\[0\]\.prompt_file must be a non-empty"),
    ):
        state["roles"][0]["retries"] = value
        write_run(tmp_path, state)
        with pytest.raises(ValueError, match=refused):
            review_run.load_run(tmp_path)


def test_a_withheld_role_s_reads_load_and_an_empty_or_malformed_list_is_refused(tmp_path: Path) -> None:
    state = prepared_state()
    reads = [str(tmp_path / "work" / "a.diff"), str(tmp_path / "source")]
    state["roles"][0]["reads"] = reads
    write_run(tmp_path, state)
    assert reads == review_run.load_run(tmp_path)["roles"][0].get("reads")
    for value in ([], None, "source", [5], [""]):
        state["roles"][0]["reads"] = value
        write_run(tmp_path, state)
        with pytest.raises(ValueError, match=r"run\.roles\[0\]\.reads"):
            review_run.load_run(tmp_path)


def test_a_role_s_diff_loads_and_one_that_is_not_text_is_refused_naming_the_field(tmp_path: Path) -> None:
    state = prepared_state()
    state["roles"][0]["diff_file"] = str(tmp_path / "work" / "a.diff")
    write_run(tmp_path, state)
    assert str(tmp_path / "work" / "a.diff") == review_run.load_run(tmp_path)["roles"][0].get("diff_file")
    for value in (5, "", None):
        state["roles"][0]["diff_file"] = value
        write_run(tmp_path, state)
        with pytest.raises(ValueError, match=r"run\.roles\[0\]\.diff_file must be a non-empty string"):
            review_run.load_run(tmp_path)


def test_a_run_prepared_before_every_optional_field_loads_without_them(tmp_path: Path) -> None:
    state = {name: value for name, value in prepared_state().items() if name not in OPTIONAL_FIELDS}
    state["roles"] = [{key: role[key] for key in ("id", "prompt_file", "result_file")} for role in state["roles"]]
    state["adapter"] = {"name": "example-review", "scope": "repository"}
    write_run(tmp_path, state)
    assert state == review_run.load_run(tmp_path)
    assert set(OPTIONAL_FIELDS) == review_run.RUN_OPTIONAL_FIELDS
    assert {"model", "effort", "reads", "retries", "diff_file"} == review_run.ROLE_OPTIONAL_FIELDS
    assert {"source", "source_root", "source_commit", "source_hashes"} == review_run.ADAPTER_OPTIONAL_FIELDS
    assert {"prior_record"} == review_run.FIXTURE_OPTIONAL_FIELDS


# A fixture canary's paths as prepare writes them for a re-review, and as a run prepared before the copy of the prior
# record was kept has them.
FIXTURE = {"directory": "/fixtures/one", "prior": "/records/v1.json", "prior_record": "/run/prior-record.json"}


def test_a_reviewer_read_from_another_checkout_loads_with_its_root(tmp_path: Path) -> None:
    state = prepared_state()
    state["adapter"] = {**state["adapter"], "source": "reviewer-root", "source_root": "C:\\src\\conventions repo"}
    write_run(tmp_path, state)
    assert state == review_run.load_run(tmp_path)


@pytest.mark.parametrize(
    "fixture",
    [FIXTURE, {**FIXTURE, "prior": None, "prior_record": None}, {"directory": "/fixtures/one", "prior": None}],
    ids=["re-review", "initial", "before-the-copy"],
)
def test_a_fixture_canarys_run_loads_unchanged(tmp_path: Path, fixture: dict[str, Any]) -> None:
    state = prepared_state(canary=True, fixture=fixture)
    write_run(tmp_path, state)
    assert state == review_run.load_run(tmp_path)


def _role(index: int, **fields: Any) -> Callable[[dict[str, Any]], object]:
    return lambda state: state["roles"][index].update(fields)


def _drop(*path: str | int) -> Callable[[dict[str, Any]], object]:
    def change(state: dict[str, Any]) -> None:
        *parents, last = path
        target: Any = state
        for key in parents:
            target = target[key]
        del target[last]

    return change


def _set(*path: str | int, value: object) -> Callable[[dict[str, Any]], object]:
    def change(state: dict[str, Any]) -> None:
        *parents, last = path
        target: Any = state
        for key in parents:
            target = target[key]
        target[last] = value

    return change


DIGEST = "a lowercase hexadecimal digest of 64 characters"
AT_LEAST_ZERO = "an integer of at least 0"

# Each damaged run: what is done to a prepared run.json, and the refusal, which names the field.
DAMAGED = [
    pytest.param(
        _drop("selector"), "run must be an object with field selector, found an object without it", id="missing"
    ),
    pytest.param(
        _set("added", value=1), 'run must be an object of known fields, found unknown field "added"', id="unknown-field"
    ),
    pytest.param(
        _set("selector", value=None), "run.selector must be a non-empty single-line string, found null", id="selector"
    ),
    pytest.param(
        _set("mode", value="later"), 'run.mode must be one of "initial", "re-review", found string "later"', id="mode"
    ),
    pytest.param(_set("canary", value="yes"), 'run.canary must be a boolean, found string "yes"', id="canary"),
    pytest.param(_set("fixture", value=[]), "run.fixture must be an object or null, found an array", id="fixture"),
    pytest.param(
        _set("config_path", value=None), "run.config_path must be a non-empty string, found null", id="config-path"
    ),
    pytest.param(_set("host", value=5), "run.host must be a non-empty string or null, found integer 5", id="host"),
    pytest.param(
        _set("dispatch", value="remote"),
        'run.dispatch must be one of "subagents", "copilot-host", "inline", found string "remote"',
        id="dispatch",
    ),
    pytest.param(
        _set("runtime", value="example-cli"),
        'run.runtime must be one of "claude-code", "codex", "copilot-cli", found string "example-cli"',
        id="runtime",
    ),
    pytest.param(
        _set("kind", value="plugin"),
        'run.kind must be one of "entrypoint", "generic", "specialists", found string "plugin"',
        id="kind",
    ),
    pytest.param(
        _set("result_path", value=""), "run.result_path must be a non-empty string, found an empty string", id="result"
    ),
    pytest.param(_set("adapter", value=None), "run.adapter must be an object, found null", id="adapter"),
    pytest.param(
        _drop("adapter", "name"),
        "run.adapter must be an object with field name, found an object without it",
        id="adapter-missing-name",
    ),
    pytest.param(
        _set("adapter", "scope", value="team"),
        'run.adapter.scope must be one of "generic", "repository", found string "team"',
        id="adapter-scope",
    ),
    pytest.param(
        _set("adapter", "source", value="head"),
        'run.adapter.source must be one of "generic", "trusted-ref", "reviewer-root", "base", "default-branch", '
        '"generic-fallback", found string "head"',
        id="adapter-source",
    ),
    pytest.param(
        _set("adapter", "source_root", value="C:\\a\nb"),
        "run.adapter.source_root must be a non-empty trimmed single-line string, found a string of more than one line",
        id="adapter-root",
    ),
    pytest.param(
        _set("adapter", "source_commit", value="F" * 40),
        "run.adapter.source_commit must be a lowercase hexadecimal digest of 40 or 64 characters or null, found a "
        "string with a character that is not a lowercase hexadecimal digit",
        id="adapter-commit",
    ),
    pytest.param(
        _set("adapter", "source_hashes", "review/SKILL.md", value="abc"),
        f"run.adapter.source_hashes.review/SKILL.md must be {DIGEST}, found a string of 3 characters",
        id="adapter-hash",
    ),
    pytest.param(
        _set("adapter", "id", value="example-review"),
        'run.adapter must be an object of known fields, found unknown field "id"',
        id="adapter-unknown-field",
    ),
    pytest.param(
        _set("fixture", value={"prior": None}),
        "run.fixture must be an object with field directory, found an object without it",
        id="fixture-missing-directory",
    ),
    pytest.param(
        _set("fixture", value={**FIXTURE, "prior_record": 5}),
        "run.fixture.prior_record must be a non-empty string or null, found integer 5",
        id="fixture-prior-record",
    ),
    pytest.param(
        _set("fixture", value={**FIXTURE, "prior": ""}),
        "run.fixture.prior must be a non-empty string or null, found an empty string",
        id="fixture-prior",
    ),
    pytest.param(_set("roles", value={}), "run.roles must be an array, found an object", id="roles"),
    pytest.param(
        _drop("roles", 1, "result_file"),
        "run.roles[1] must be an object with field result_file, found an object without it",
        id="role-missing-field",
    ),
    pytest.param(
        _role(1, id="generic-review"),
        'run.roles[1].id must be a role id no earlier role has, found string "generic-review"',
        id="role-repeated",
    ),
    pytest.param(
        _role(1, model=5), "run.roles[1].model must be a non-empty string or null, found integer 5", id="role-model"
    ),
    pytest.param(
        _role(0, state="running"),
        'run.roles[0] must be an object of known fields, found unknown field "state"',
        id="role-unknown-field",
    ),
    pytest.param(
        _set("attempts", "ghost", value=0),
        'run.attempts must be an object of known fields, found unknown field "ghost"',
        id="attempts-unknown-role",
    ),
    pytest.param(
        _drop("attempts", "python-reviewer"),
        "run.attempts must be an object with field python-reviewer, found an object without it",
        id="attempts-missing-role",
    ),
    pytest.param(
        _set("attempts", "generic-review", value=-1),
        f"run.attempts.generic-review must be {AT_LEAST_ZERO}, found integer -1",
        id="attempts-below-zero",
    ),
    pytest.param(
        _set("dispatched_at", "ghost", value=1.0),
        'run.dispatched_at must be an object of known fields, found unknown field "ghost"',
        id="dispatched-unknown-role",
    ),
    pytest.param(
        _set("dispatched_at", "generic-review", value="soon"),
        'run.dispatched_at.generic-review must be a finite number, found string "soon"',
        id="dispatched-at",
    ),
    pytest.param(
        _set("offered", "ghost", value={"attempt": 0, "at": 1.0}),
        'run.offered must be an object of known fields, found unknown field "ghost"',
        id="offered-unknown-role",
    ),
    pytest.param(
        _set("offered", "generic-review", value=10_000.5),
        "run.offered.generic-review must be an object, found number 10000.5",
        id="offered-kind",
    ),
    pytest.param(
        _drop("offered", "generic-review", "at"),
        "run.offered.generic-review must be an object with field at, found an object without it",
        id="offered-missing-at",
    ),
    pytest.param(
        _set("offered", "generic-review", "by", value="check"),
        'run.offered.generic-review must be an object of known fields, found unknown field "by"',
        id="offered-unknown-field",
    ),
    pytest.param(
        _set("offered", "generic-review", "attempt", value=-1),
        f"run.offered.generic-review.attempt must be {AT_LEAST_ZERO}, found integer -1",
        id="offered-attempt",
    ),
    pytest.param(
        _set("offered", "generic-review", "at", value="soon"),
        'run.offered.generic-review.at must be a finite number, found string "soon"',
        id="offered-at",
    ),
    pytest.param(
        _set("taken", "ghost", value=0),
        'run.taken must be an object of known fields, found unknown field "ghost"',
        id="taken-unknown-role",
    ),
    pytest.param(
        _set("taken", "generic-review", value=1.5),
        f"run.taken.generic-review must be {AT_LEAST_ZERO}, found number 1.5",
        id="taken-attempt",
    ),
    pytest.param(
        _set("rehanded", "ghost", value=0),
        'run.rehanded must be an object of known fields, found unknown field "ghost"',
        id="rehanded-unknown-role",
    ),
    pytest.param(
        _set("rehanded", "python-reviewer", value=True),
        f"run.rehanded.python-reviewer must be {AT_LEAST_ZERO}, found boolean true",
        id="rehanded-attempt",
    ),
    pytest.param(_set("seal", value=[]), "run.seal must be an object, found an array", id="seal"),
    pytest.param(
        _drop("seal", "results"),
        "run.seal must be an object with field results, found an object without it",
        id="seal-missing-results",
    ),
    pytest.param(
        _set("seal", "files", "request.json", value="abc"),
        f"run.seal.files.request.json must be {DIGEST}, found a string of 3 characters",
        id="seal-digest",
    ),
    pytest.param(
        _set("seal", "results", "ghost", value="e" * 64),
        'run.seal.results must be an object of known fields, found unknown field "ghost"',
        id="seal-unknown-role",
    ),
    pytest.param(
        _set("accepted", "generic-review", value="abc"),
        f"run.accepted.generic-review must be {DIGEST}, found a string of 3 characters",
        id="accepted-digest",
    ),
    pytest.param(
        _set("accepted", "ghost", value="f" * 64),
        'run.accepted must be an object of known fields, found unknown field "ghost"',
        id="accepted-unknown-role",
    ),
    pytest.param(
        _set("prepared", "request.json", value="abc"),
        f"run.prepared.request.json must be {DIGEST}, found a string of 3 characters",
        id="prepared-digest",
    ),
    pytest.param(
        _set("prepared", value=["request.json"]), "run.prepared must be an object, found an array", id="prepared-kind"
    ),
    pytest.param(
        _set("notes", 0, value=""), "run.notes[0] must be a non-empty string, found an empty string", id="note"
    ),
    pytest.param(
        _set("patches", "app.py", value=[]), "run.patches.app.py must be an object, found an array", id="patch"
    ),
    pytest.param(
        _set("scope", "used", value="partial"),
        'run.scope.used must be one of "full", "incremental", found string "partial"',
        id="scope-used",
    ),
    pytest.param(
        _set("scope", "files_changed", value=-1),
        f"run.scope.files_changed must be {AT_LEAST_ZERO} or null, found integer -1",
        id="scope-count",
    ),
    pytest.param(
        _drop("scope", "reason"),
        "run.scope must be an object with field reason, found an object without it",
        id="scope-missing-field",
    ),
    pytest.param(
        _set("uncovered_files", value="assets/logo.png"),
        'run.uncovered_files must be an array, found string "assets/logo.png"',
        id="uncovered-files",
    ),
    pytest.param(
        _set("uncovered_files", 0, value=""),
        "run.uncovered_files[0] must be a non-empty string, found an empty string",
        id="uncovered-file-empty",
    ),
    pytest.param(_set("archive_base", value=1), "run.archive_base must be an object, found integer 1", id="archive"),
    pytest.param(
        _set("documents", "docs/spec.pdf", 0, value=3),
        "run.documents.docs/spec.pdf[0] must be a string, found integer 3",
        id="document-place",
    ),
]


@pytest.mark.parametrize(("change", "message"), DAMAGED)
def test_a_damaged_field_is_refused_by_name(
    tmp_path: Path, change: Callable[[dict[str, Any]], object], message: str
) -> None:
    write_run(tmp_path, changed(change))
    with pytest.raises(review_run.PipelineFieldError) as raised:
        review_run.load_run(tmp_path)
    assert isinstance(raised.value, review_run.PipelineError)
    assert message == str(raised.value)


def test_the_first_damaged_field_is_the_one_named(tmp_path: Path) -> None:
    state = prepared_state(canary="yes", notes=[3])
    write_run(tmp_path, state)
    with pytest.raises(review_run.PipelineFieldError, match=r"^run\.canary must be a boolean"):
        review_run.load_run(tmp_path)


def _pipeline(*arguments: str) -> tuple[int, str, str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = review_pipeline.main(list(arguments))
    return code, stdout.getvalue(), stderr.getvalue()


# Every step after prepare that reads a run, with the arguments it needs beside --run.
STEPS = [
    ["check"],
    ["finalize"],
    ["unfinalized"],
    ["next-role"],
    ["dispatch"],
    ["wait", "--timeout", "1"],
    ["workflow"],
    ["wait-reviewers", "--timeout", "1"],
    ["validate-result", "--role", "generic-review"],
]

# A damaged field of a role, of the adapter, and of a fixture canary's paths, each with its refusal.
STEP_DAMAGE = [
    pytest.param(
        _role(1, model=5), "run.roles[1].model must be a non-empty string or null, found integer 5", id="role-model"
    ),
    pytest.param(
        _drop("adapter", "name"),
        "run.adapter must be an object with field name, found an object without it",
        id="adapter-name",
    ),
    pytest.param(
        _set("fixture", value={**FIXTURE, "prior_record": 5}),
        "run.fixture.prior_record must be a non-empty string or null, found integer 5",
        id="fixture-prior-record",
    ),
]


@pytest.mark.parametrize("arguments", STEPS, ids=lambda a: a[0])
@pytest.mark.parametrize(("change", "message"), STEP_DAMAGE)
def test_every_step_that_reads_a_damaged_run_names_the_field_in_its_failed_line(
    tmp_path: Path, arguments: list[str], change: Callable[[dict[str, Any]], object], message: str
) -> None:
    run = tmp_path.resolve()
    command, *rest = arguments
    state = prepared_state(canary=True, dispatch="copilot-host" if command in {"dispatch", "wait"} else "inline")
    change(state)
    write_run(run, state)
    before = (run / review_run.RUN_FILE).read_bytes()
    # A step that can take several runs names the run each line is for; a step given one run names only the reason.
    several = {"check", "finalize", "unfinalized", "wait-reviewers"}
    expected = f"FAILED {run} {message}\n" if command in several else f"FAILED {message}\n"
    assert (1, expected, "") == _pipeline(command, "--run", str(run), *rest)
    assert before == (run / review_run.RUN_FILE).read_bytes()


def _sealed_run(root: Path) -> tuple[Path, dict[str, Any]]:
    """A run holding two sealed files and a sealed result, with the state that seals them."""
    run = root / "run"
    (run / "work").mkdir(parents=True)
    files = {"plan.json": b"plan", "work/request.json": b"request"}
    for relative, content in files.items():
        (run / relative).write_bytes(content)
    result = run / "work" / "result.json"
    result.write_bytes(b"result")
    state = {
        "selector": "owner/repo#1",
        "roles": [{"id": "alpha", "result_file": str(result)}],
        "seal": {
            "files": {relative: hashlib.sha256(content).hexdigest() for relative, content in files.items()},
            "results": {"alpha": hashlib.sha256(b"result").hexdigest()},
        },
    }
    return run, state


def test_the_seal_holds_for_unchanged_files_and_names_one_gone_or_replaced_by_a_folder(tmp_path: Path) -> None:
    run, state = _sealed_run(tmp_path)
    review_run.verify_seal(run, state)  # type: ignore[arg-type]  # the fields verify_seal reads
    (run / "plan.json").unlink()
    (run / "work" / "request.json").unlink()
    (run / "work" / "request.json").mkdir()
    with pytest.raises(review_run.PipelineError) as raised:
        review_run.verify_seal(run, state)  # type: ignore[arg-type]  # the fields verify_seal reads
    assert str(raised.value) == (
        "owner/repo#1: run files changed during the inline review: plan.json, work/request.json"
    )


@pytest.mark.parametrize(
    ("check", "field", "when"),
    [
        (review_run.verify_seal, "seal", "during the inline review"),
        (review_run.verify_prepared, "prepared", "after prepare"),
    ],
    ids=["seal", "prepared"],
)
def test_a_changed_run_file_whose_path_holds_the_separator_reads_as_one_file(
    check: Callable[[Path, Any], None], field: str, when: str, tmp_path: Path
) -> None:
    digests = {"work/a, b.md": "0" * 64, "work/c.md": "0" * 64}
    sealed: object = {"files": digests, "results": {}} if field == "seal" else digests
    state = {"selector": "owner/repo#1", "dispatch": "subagents", "roles": [], field: sealed}
    with pytest.raises(review_run.PipelineError) as raised:
        check(tmp_path, state)
    assert str(raised.value) == f'owner/repo#1: run files changed {when}: "work/a, b.md", work/c.md'


def test_the_seal_refuses_a_sealed_file_it_cannot_stat_rather_than_read_it_as_changed(tmp_path: Path) -> None:
    run, state = _sealed_run(tmp_path)
    with unstatable(run / "plan.json"), pytest.raises(PermissionError) as raised:
        review_run.verify_seal(run, state)  # type: ignore[arg-type]  # the fields verify_seal reads
    assert raised.value.filename == str(run / "plan.json")


def test_a_self_check_whose_run_or_script_its_double_quotes_cannot_keep_is_refused_naming_it(tmp_path: Path) -> None:
    # The self-check names the script and the run in double quotes, inside which Bash and PowerShell expand a
    # dollar sign and a backtick, so a reviewer could not run it; prepare refuses the run before any reviewer starts.
    odd = tmp_path / "svc$x" / "code-review-run-1"
    with pytest.raises(review_run.PipelineError, match=r"^the review run path .* holds a dollar sign, which a command"):
        review_run.self_check_command(odd, "python-review")
    with (
        mock.patch.object(review_run, "command_script", return_value=str(tmp_path / "a`b" / "review_pipeline.py")),
        pytest.raises(review_run.PipelineError, match=r"^the review script path .* holds a backtick, which a command"),
    ):
        review_run.self_check_command(tmp_path / "code-review-run-1", "python-review")
    kept = tmp_path / "it's (a) run" / "code-review-run-1"
    assert f'--run "{kept}"' in review_run.self_check_command(kept, "python-review")


def test_a_retry_s_self_check_names_its_attempt_and_a_first_attempt_s_names_none(tmp_path: Path) -> None:
    run = tmp_path / "code-review-run-1"
    script = tmp_path / "scripts" / "review_pipeline.py"
    with mock.patch.object(review_run, "command_script", return_value=str(script)):
        first = review_run.self_check_command(run, "python-review")
        retry = review_run.self_check_command(run, "python-review", 1)
        assert first == review_run.self_check_command(run, "python-review", 0)
    assert first == f'{PYTHON} -B "{script}" validate-result --run "{run}" --role "python-review"'
    assert retry == f"{first} --attempt 1"


def test_a_run_on_a_network_share_is_refused_by_its_two_leading_backslashes() -> None:
    # Inside double quotes Bash reads two backslashes as one, so a run named by its network share's path, as Windows
    # writes it, is refused before any reviewer starts; a command a reviewer writes naming one is the guard's to deny.
    run = "\\\\unreachable.invalid\\share\\code-review-run-1"
    with pytest.raises(review_run.PipelineError) as raised:
        review_run.self_check_command(Path(run), "python-review")
    assert str(raised.value).startswith(f"the review run path '{run}' holds two backslashes in a row, which a command")


def test_a_start_holding_a_curly_double_quote_falls_back_to_the_resolved_script(tmp_path: Path) -> None:
    # The start's spelling is kept only where the commands can quote it, as the reviewer guard judges a quoted value:
    # PowerShell ends a double-quoted value at a curly double quote, which Bash keeps.
    scripts = Path(review_run.__file__).resolve().parent
    link = tmp_path / "linked “scripts”"
    directory_link(link, scripts)
    with mock.patch.object(sys, "argv", [str(link / "review_pipeline.py"), "prepare"]):
        assert review_run.command_script("review_source.py") == str(scripts / "review_source.py")


def test_a_relative_start_falls_back_to_the_resolved_script(monkeypatch: pytest.MonkeyPatch) -> None:
    # A start named relative to the folder prepare ran in names the pipeline, but a reviewer runs its commands from
    # another folder, so the prompt gives the resolved path, not the relative spelling.
    scripts = Path(review_run.__file__).resolve().parent
    monkeypatch.chdir(scripts)
    with mock.patch.object(sys, "argv", ["review_pipeline.py", "prepare"]):
        assert review_run.command_script("review_source.py") == str(scripts / "review_source.py")


# gh's stderr as a gateway that fails every call states it, and the line it gives cut after 500 characters.
GATEWAY = "HTTP 502: Bad Gateway\n" * 30
GATEWAY_CUT = ("HTTP 502: Bad Gateway " * 30)[:500].rstrip() + "..."


def failing_gh(arguments: list[str]) -> github_client.GitHubError:
    """The error the GitHub client raises for `gh <arguments>` when every call fails with GATEWAY."""
    client = github_client.GitHubClient(
        lambda command: github_client.CommandResult(1, "", GATEWAY), sleeper=lambda seconds: None
    )
    with pytest.raises(github_client.GitHubError) as raised:
        client.json(arguments)
    return raised.value


def test_a_gh_failure_s_reason_cuts_its_stderr_and_keeps_the_notes_after_it_whole() -> None:
    # The notes the client adds after gh's stderr say what to do next, so a long stderr never cuts them away.
    read = failing_gh(["api", "repos/o/r/pulls/1"])
    assert review_run.failure_reason(read) == f"{GATEWAY_CUT} (gave up after 2 retries)"
    post = failing_gh(["api", "-X", "POST", "repos/o/r/pulls/1/reviews", "--input", "-"])
    assert review_run.failure_reason(post) == (
        f"{GATEWAY_CUT} (the outcome of this POST request is unknown: GitHub may have applied it, so check before "
        "repeating it)"
    )


def test_a_gh_failure_whose_stderr_only_resembles_a_note_is_cut_whole() -> None:
    error = github_client.GitHubError(GATEWAY + "(gave up after many retries)")
    assert review_run.failure_reason(error) == GATEWAY_CUT


def test_a_script_s_own_error_is_its_reason_whole_however_long() -> None:
    own = "x " * 400
    assert review_run.failure_reason(review_run.PipelineError(own)) == own
