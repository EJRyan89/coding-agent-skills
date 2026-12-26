from __future__ import annotations

import io
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import override
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))

import audit_findings
import json_writer
import private_folder
import review_config
import skill_inventory
from git_client import GitClient, GitError
from review_records import validate_adapter_result
from test_pattern_shapes import THEMATIC_BREAK, assert_known_shapes, assert_matched_alike, short_texts
from test_permission_denial import makes_file_links

# Leaves out a test that makes a symbolic link where Windows lets the account make none.
LINKABLE = pytest.mark.skipif(not makes_file_links(), reason="Windows withholds the privilege a link needs")

SKIP_ALLOWED = {
    "<module>": "LINKABLE leaves out a test that makes a symbolic link where "
    "test_permission_denial.makes_file_links finds that Windows withholds the privilege it needs",
}

SKILLS = Path(__file__).resolve().parents[2]

TEMPLATE = """\
# Skill Audit: contract, grants, and cost — demo

## Scope
- Location: skills/demo/SKILL.md
- [SKILL.md:1] not a finding: the Scope is not read

---

## Token footprint
### MUST FIX
- [SKILL.md:3] The body restates Step 1 — remove the restatement.
### SUGGESTIONS
- [references/guide.md:2] The guide has no contents — add a table of contents.

## Tool-call efficiency
No issues found. ✓

## Agent delegation cost
No issues found. ✓

## Model, tools & listing
### MUST FIX
- [SKILL.md:2] `Bash` pre-approves every command — grant `Bash(python "x\\y.py" *)` instead.

---

## Overall verdict

## Top wins
- [SKILL.md:4] not a finding either — top wins are not read
"""

EMPTY = """\
# Skill Audit: contract, grants, and cost — demo

## Token footprint
No issues found. ✓

## Tool-call efficiency
No issues found. ✓

## Agent delegation cost
No issues found. ✓

## Model, tools & listing
No issues found. ✓

---

## Overall verdict
"""

SKILL_TEXT = "---\nname: demo\nallowed-tools: Bash\n---\n\nBody.\n"
GUIDE_TEXT = "# Guide\n\nText.\n"


def bucketed(model_section: str) -> str:
    """A report whose fourth bucket holds `model_section` and whose other buckets hold no finding."""
    return (
        "## Token footprint\nNo issues found. ✓\n\n## Tool-call efficiency\nNo issues found. ✓\n\n"
        f"## Agent delegation cost\nNo issues found. ✓\n\n## Model, tools & listing\n{model_section}\n"
    )


def git(directory: Path, *arguments: str) -> None:
    subprocess.run(["git", "-C", str(directory), *arguments], check=True, capture_output=True)


def committed_skill(root: Path) -> Path:
    """A repository at `root` whose commit holds the skill folder skills/demo, which this returns."""
    skill = root / "skills" / "demo"
    (skill / "references").mkdir(parents=True)
    (skill / "SKILL.md").write_text(SKILL_TEXT, encoding="utf-8")
    (skill / "references" / "guide.md").write_text(GUIDE_TEXT, encoding="utf-8")
    git(root, "init", "-q")
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "skill")
    return skill


def written_report(folder: Path, text: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    report = folder / "report.md"
    report.write_text(text, encoding="utf-8")
    return report


def run(*arguments: str) -> tuple[int, list[str]]:
    stdout, stderr = io.StringIO(), io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        code = skill_inventory.main(list(arguments))
    return code, stdout.getvalue().splitlines()


def head(root: Path) -> str:
    return subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"], check=True, capture_output=True, text=True, encoding="utf-8"
    ).stdout.strip()


# --- reading the report ---------------------------------------------------------------------------------------------


def test_the_report_template_reads_as_its_findings_with_bucket_severity_place_and_text() -> None:
    found = audit_findings.read_report(TEMPLATE)
    assert [(item.bucket, item.severity, item.file, item.line, item.report_line) for item in found] == [
        ("Token footprint", "MUST_FIX", "SKILL.md", 3, 11),
        ("Token footprint", "SUGGESTION", "references/guide.md", 2, 13),
        ("Model, tools & listing", "MUST_FIX", "SKILL.md", 2, 23),
    ]
    assert (found[2].description, found[2].recommendation) == (
        "`Bash` pre-approves every command",
        'grant `Bash(python "x\\y.py" *)` instead.',
    )


def test_a_report_with_no_finding_reads_as_none() -> None:
    assert audit_findings.read_report(EMPTY) == []


def test_a_recommendation_holding_the_separator_keeps_it() -> None:
    found = audit_findings.read_report(bucketed("### SUGGESTIONS\n- [SKILL.md:1] A — b — c."))
    assert (found[0].description, found[0].recommendation) == ("A", "b — c.")


def test_a_finding_bullet_may_use_any_list_marker() -> None:
    found = audit_findings.read_report(bucketed("### SUGGESTIONS\n* [SKILL.md:1] A — b.\n1. [SKILL.md:2] C — d."))
    assert [item.line for item in found] == [1, 2]


@pytest.mark.parametrize(
    ("section", "reason"),
    [
        ("### SUGGESTIONS\n- …", "report line 12 is not a finding of the form"),
        ("### SUGGESTIONS\n- SKILL.md:1 A — b.", "report line 12 is not a finding of the form"),
        ("### SUGGESTIONS\n- [SKILL.md] A — b.", "report line 12 is not a finding of the form"),
        ("### SUGGESTIONS\n- [SKILL.md:x] A — b.", "report line 12 is not a finding of the form"),
        ("### SUGGESTIONS\n- [SKILL.md:-1] A — b.", "report line 12 is not a finding of the form"),
        ("### SUGGESTIONS\n- [SKILL.md:1] A - b.", "report line 12 is not a finding of the form"),
        ("### SUGGESTIONS\n- [SKILL.md:1] A — ", "report line 12 is not a finding of the form"),
        ("### SUGGESTIONS\n- [SKILL.md:1]  — b.", "report line 12 is not a finding of the form"),
        ("### SUGGESTIONS\n- [SKILL.md:1]A — b.", "report line 12 is not a finding of the form"),
        ("### SUGGESTIONS\nSome prose — between findings.", "report line 12 is not a finding of the form"),
        ("### SUGGESTIONS\n- [SKILL.md:0] A — b.", "report line 12 anchors on SKILL.md:0"),
        ("### SUGGESTIONS\n- [../other/SKILL.md:1] A — b.", "report line 12 anchors on ../other/SKILL.md:1"),
        ("### SUGGESTIONS\n- [/etc/passwd:1] A — b.", "report line 12 anchors on /etc/passwd:1"),
        ("### SUGGESTIONS\n- [C:/x.md:1] A — b.", "report line 12 anchors on C:/x.md:1"),
        ("### SUGGESTIONS\n- [references\\a.md:1] A — b.", "report line 12 anchors on references\\a.md:1"),
        ("### SUGGESTIONS\n- [./SKILL.md:1] A — b.", "report line 12 anchors on ./SKILL.md:1"),
        ("### SUGGESTIONS\n- [references//a.md:1] A — b.", "report line 12 anchors on references//a.md:1"),
        ("- [SKILL.md:1] A — b.", "report line 11 under ## Model, tools & listing lies outside a ### MUST FIX"),
        ("No issues found.", "report line 11 under ## Model, tools & listing lies outside a ### MUST FIX"),
        ("### SUGGESTIONS\nNo issues found. ✓", "report line 12 is not a finding of the form"),
        ("### SHOULD FIX\n- [SKILL.md:1] A — b.", "report line 11 is a heading under ## Model, tools & listing"),
        ("### MUST FIX\n#### Detail\n- [SKILL.md:1] A — b.", "report line 12 is a heading under ## Model, tools"),
        ("### MUST FIX\n```\n## Scope\n```", "report line 12 is not a finding of the form"),
        ("---\n- [SKILL.md:1] A — b.", "report line 12 follows the --- that ends ## Model, tools & listing"),
        ("No issues found. ✓\n\n---\n\n### MUST FIX\n- [SKILL.md:1] A — b.", "report line 15 is a severity heading"),
        (
            "No issues found. ✓\n## Overall verdict\n### SUGGESTIONS\n- [SKILL.md:1] A — b.",
            "report line 13 is a severity",
        ),
        ("## MUST FIX\n- [SKILL.md:1] A — b.", "report line 11 is a severity heading that is not a ### heading"),
        ("#### SUGGESTIONS\n- [SKILL.md:1] A — b.", "report line 11 is a severity heading that is not a ### heading"),
    ],
)
def test_a_line_of_a_bucket_that_is_no_finding_is_refused_by_its_line(section: str, reason: str) -> None:
    with pytest.raises(audit_findings.ReportError, match="^" + reason.replace("\\", "\\\\").replace("(", r"\(")):
        audit_findings.read_report(bucketed(section))


@pytest.mark.parametrize(
    ("text", "number"),
    [
        ("# Skill Audit\n\n## Scope\n- [SKILL.md:1] A — b.\n\n" + bucketed("No issues found. ✓"), 4),
        (
            bucketed("No issues found. ✓").replace(
                "## Agent delegation cost", "## Notes\n* [SKILL.md:2] C — d.\n\n## Agent delegation cost"
            ),
            8,
        ),
    ],
)
def test_a_finding_outside_the_bucket_sections_before_the_last_of_them_is_refused(text: str, number: int) -> None:
    with pytest.raises(audit_findings.ReportError, match=f"^report line {number} is a finding outside the four bucket"):
        audit_findings.read_report(text)


def test_a_line_outside_the_buckets_that_is_not_of_a_findings_form_is_not_read() -> None:
    scope = "## Scope\n- [SKILL.md:1] names a file with no recommendation\n- Location: skills/demo/SKILL.md\n\n"
    assert audit_findings.read_report(scope + bucketed("No issues found. ✓")) == []


def test_text_before_the_first_heading_is_not_read() -> None:
    assert audit_findings.read_report("A line before any heading.\n\n" + bucketed("No issues found. ✓")) == []


def test_a_severity_heading_outside_a_bucket_is_named_whole() -> None:
    with pytest.raises(audit_findings.ReportError) as raised:
        audit_findings.read_report(bucketed("## MUST FIX\n- [SKILL.md:1] A — b."))
    assert str(raised.value) == (
        "report line 11 is a severity heading that is not a ### heading of a bucket section: ## MUST FIX"
    )


def test_each_bucket_names_its_category() -> None:
    names = ["Token footprint", "Tool-call efficiency", "Agent delegation cost", "Model, tools & listing"]
    text = "".join(
        f"## {name}\n### SUGGESTIONS\n- [SKILL.md:{line}] A — b.\n\n" for line, name in enumerate(names, start=1)
    )
    found = audit_findings.read_report(text)
    result = audit_findings.reviewer_result(found, ["x"] * len(found), "", "a" * 40, "demo")
    assert [item["category"] for item in result["findings"]] == [
        "token-footprint",
        "tool-call-efficiency",
        "agent-delegation-cost",
        "model-tools-listing",
    ]


def test_a_finding_without_its_anchored_line_is_refused() -> None:
    found = audit_findings.read_report(bucketed("### SUGGESTIONS\n- [SKILL.md:1] A — b."))
    with pytest.raises(ValueError, match="zip"):
        audit_findings.reviewer_result(found, [], "", "a" * 40, "demo")


def test_a_report_without_a_bucket_names_each_bucket_it_lacks() -> None:
    text = EMPTY.replace("## Tool-call efficiency\n", "## Tool calls\n").replace("## Agent delegation cost\n", "")
    with pytest.raises(audit_findings.ReportError) as raised:
        audit_findings.read_report(text)
    assert str(raised.value) == "the report has no ## Tool-call efficiency, ## Agent delegation cost section"


def test_a_report_that_repeats_a_bucket_is_refused() -> None:
    with pytest.raises(audit_findings.ReportError, match=r"^report line 19 repeats the ## Token footprint section$"):
        audit_findings.read_report(EMPTY + "\n## Token footprint\n### MUST FIX\n- [SKILL.md:1] A — b.\n")


def test_the_placeholder_identity_names_no_repository_and_the_first_pull_request() -> None:
    assert review_config.SKILL_AUDIT_REPOSITORY == "review-document.local/skill-audit"
    assert review_config.SKILL_AUDIT_PULL_NUMBER == 1


def test_validate_names_the_cores_reason_for_a_result_it_refuses() -> None:
    result = audit_findings.reviewer_result([], [], "", "a" * 40, "demo")
    with pytest.raises(audit_findings.ReportError, match=r"^the findings are not a valid reviewer result: .*head SHA"):
        audit_findings.validate(result, "b" * 40)


# --- writing the findings file --------------------------------------------------------------------------------------


def test_report_makes_an_owner_only_folder_under_the_temporary_directory() -> None:
    code, lines = run("report")
    assert code == 0
    assert len(lines) == 1
    assert lines[0].startswith("REPORT ")
    path = Path(lines[0].removeprefix("REPORT "))
    try:
        assert path.name == "report.md"
        assert not path.exists()
        assert path.parent.is_dir()
        assert path.parent.name.startswith("audit-skill-")
        assert path.parent.parent == private_folder.temporary_directory()
        if os.name != "nt":
            assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    finally:
        path.parent.rmdir()


def test_every_finding_of_the_report_is_in_the_file_with_its_path_line_and_severity(tmp_path: Path) -> None:
    skill = committed_skill(tmp_path / "repo")
    report = written_report(tmp_path / "out", TEMPLATE)
    code, lines = run("findings", str(report), str(skill))
    target = tmp_path / "out" / "report.findings.json"
    assert code == 0
    assert lines == [f"COMMIT {head(tmp_path / 'repo')}", f"FINDINGS {target.as_posix()} 3"]
    result = json.loads(target.read_text(encoding="utf-8"))
    assert [(item["path"], item["line"], item["severity"]) for item in result["findings"]] == [
        ("skills/demo/SKILL.md", 3, "MUST_FIX"),
        ("skills/demo/references/guide.md", 2, "SUGGESTION"),
        ("skills/demo/SKILL.md", 2, "MUST_FIX"),
    ]
    assert validate_adapter_result(
        result,
        expected_repository="review-document.local/skill-audit",
        expected_number=1,
        expected_head_sha=head(tmp_path / "repo"),
    )


def test_each_finding_carries_its_bucket_body_and_evidence(tmp_path: Path) -> None:
    skill = committed_skill(tmp_path / "repo")
    report = written_report(tmp_path / "out", TEMPLATE)
    run("findings", str(report), str(skill))
    result = json.loads((tmp_path / "out" / "report.findings.json").read_text(encoding="utf-8"))
    assert result["summary"] == "audit-skill demo: FIX BEFORE SHIPPING, 2 MUST FIX and 1 SUGGESTIONS"
    assert (result["reviewer"], result["status"], result["pull_number"]) == ("audit-skill", "complete", 1)
    assert result["findings"][2] == {
        "candidate_key": "A003",
        "severity": "MUST_FIX",
        "category": "model-tools-listing",
        "path": "skills/demo/SKILL.md",
        "line": 2,
        "body": '`Bash` pre-approves every command\n\nRecommendation: grant `Bash(python "x\\y.py" *)` instead.',
        "evidence": "skills/demo/SKILL.md:2: name: demo",
        "source": "audit-skill",
    }
    assert [item["category"] for item in result["findings"][:2]] == ["token-footprint", "token-footprint"]


def test_a_finding_on_a_blank_line_names_it_as_its_evidence(tmp_path: Path) -> None:
    skill = committed_skill(tmp_path / "repo")
    report = written_report(tmp_path / "out", bucketed("### SUGGESTIONS\n- [SKILL.md:5] A — b."))
    assert run("findings", str(report), str(skill))[0] == 0
    result = json.loads((tmp_path / "out" / "report.findings.json").read_text(encoding="utf-8"))
    assert result["findings"][0]["evidence"] == "skills/demo/SKILL.md:5: (blank line)"


def test_a_report_with_no_finding_writes_a_valid_result_with_none(tmp_path: Path) -> None:
    skill = committed_skill(tmp_path / "repo")
    report = written_report(tmp_path / "out", EMPTY)
    code, lines = run("findings", str(report), str(skill))
    target = tmp_path / "out" / "report.findings.json"
    assert code == 0
    assert lines[1] == f"FINDINGS {target.as_posix()} 0"
    result = json.loads(target.read_text(encoding="utf-8"))
    assert result["findings"] == []
    assert result["summary"] == "audit-skill demo: READY TO SHIP, 0 MUST FIX and 0 SUGGESTIONS"
    validate_adapter_result(
        result,
        expected_repository="review-document.local/skill-audit",
        expected_number=1,
        expected_head_sha=head(tmp_path / "repo"),
    )


def test_a_skill_at_the_top_of_its_repository_names_its_files_from_there(tmp_path: Path) -> None:
    skill = committed_skill(tmp_path / "repo")
    git(skill, "init", "-q")
    git(skill, "add", ".")
    git(skill, "commit", "-q", "-m", "own")
    report = written_report(tmp_path / "out", bucketed("### SUGGESTIONS\n- [references/guide.md:1] A — b."))
    assert run("findings", str(report), str(skill))[0] == 0
    result = json.loads((tmp_path / "out" / "report.findings.json").read_text(encoding="utf-8"))
    assert result["findings"][0]["path"] == "references/guide.md"


def test_a_findings_file_the_writer_cannot_write_is_named_as_that_never_as_a_read(tmp_path: Path) -> None:
    # A disk full or a refused open of the file or its temporary copy is a write that failed, named with its reason.
    skill = committed_skill(tmp_path / "repo")
    report = written_report(tmp_path / "out", TEMPLATE)
    refused = PermissionError(13, "refused for the test", str(tmp_path / "out" / "report.findings.json"))
    with mock.patch.object(json_writer, "write", side_effect=refused):
        code, lines = run("findings", str(report), str(skill))
    assert (code, lines[-1]) == (1, f"FAILED cannot write the findings file: {refused.strerror}")


def test_a_findings_file_the_writer_refuses_to_write_is_named_with_its_reason(tmp_path: Path) -> None:
    # The writer refuses content it cannot write as JSON, which is a write that failed too, never a traceback.
    skill = committed_skill(tmp_path / "repo")
    report = written_report(tmp_path / "out", TEMPLATE)
    refused = json_writer.JsonWriteRefused("refused for the test")
    with mock.patch.object(json_writer, "write", side_effect=refused):
        code, lines = run("findings", str(report), str(skill))
    assert (code, lines[-1]) == (1, "FAILED cannot write the findings file: refused for the test")


def test_a_report_folder_the_temporary_directory_cannot_hold_is_named_as_that_never_as_a_read() -> None:
    full = OSError(28, "no space for the test")
    with mock.patch.object(tempfile, "mkdtemp", side_effect=full):
        assert run("report") == (1, [f"FAILED cannot make the report's folder: {full.strerror}"])


def test_a_rerun_replaces_the_findings_file(tmp_path: Path) -> None:
    skill = committed_skill(tmp_path / "repo")
    report = written_report(tmp_path / "out", TEMPLATE)
    run("findings", str(report), str(skill))
    report.write_text(EMPTY, encoding="utf-8")
    assert run("findings", str(report), str(skill))[0] == 0
    result = json.loads((tmp_path / "out" / "report.findings.json").read_text(encoding="utf-8"))
    assert result["findings"] == []


def changed_folder(tmp_path: Path, skill: Path, report: Path) -> tuple[Path, Path]:
    (skill / "SKILL.md").write_text("changed\n", encoding="utf-8")
    report.write_text(EMPTY, encoding="utf-8")
    return report, skill


def finding_on_an_ignored_file(tmp_path: Path, skill: Path, report: Path) -> tuple[Path, Path]:
    (skill / "notes.md").write_text("ignored\n", encoding="utf-8")
    (tmp_path / "repo" / ".git" / "info" / "exclude").write_text("notes.md\n", encoding="utf-8")
    report.write_text(bucketed("### SUGGESTIONS\n- [notes.md:1] A — b."), encoding="utf-8")
    return report, skill


def folder_in_no_checkout(tmp_path: Path, skill: Path, report: Path) -> tuple[Path, Path]:
    other = tmp_path / "home" / "demo"
    other.mkdir(parents=True)
    (other / "SKILL.md").write_text(SKILL_TEXT, encoding="utf-8")
    report.write_text(EMPTY, encoding="utf-8")
    return report, other


def checkout_with_no_commit(tmp_path: Path, skill: Path, report: Path) -> tuple[Path, Path]:
    other = tmp_path / "empty" / "demo"
    other.mkdir(parents=True)
    (other / "SKILL.md").write_text(SKILL_TEXT, encoding="utf-8")
    git(tmp_path / "empty", "init", "-q")
    report.write_text(EMPTY, encoding="utf-8")
    return report, other


def unreadable_bullet(tmp_path: Path, skill: Path, report: Path) -> tuple[Path, Path]:
    report.write_text(bucketed("### MUST FIX\n- [SKILL.md] A — b."), encoding="utf-8")
    return report, skill


def finding_past_its_file(tmp_path: Path, skill: Path, report: Path) -> tuple[Path, Path]:
    report.write_text(bucketed("### MUST FIX\n- [SKILL.md:99] A — b."), encoding="utf-8")
    return report, skill


def report_removed(tmp_path: Path, skill: Path, report: Path) -> tuple[Path, Path]:
    report.unlink()
    return report, skill


@pytest.mark.parametrize(
    ("second", "outcome"),
    [
        (changed_folder, "NO_FINDINGS_FILE the skill folder differs from commit "),
        (finding_on_an_ignored_file, "NO_FINDINGS_FILE notes.md is not in commit "),
        (folder_in_no_checkout, "NO_FINDINGS_FILE "),
        (checkout_with_no_commit, "NO_FINDINGS_FILE the checkout at "),
        (unreadable_bullet, "FAILED "),
        (finding_past_its_file, "FAILED report line 12 anchors on SKILL.md:99, past "),
        (report_removed, "FAILED cannot read "),
    ],
    ids=["folder-changed", "finding-untracked", "no-checkout", "no-commit", "unread-bullet", "past-end", "no-report"],
)
def test_a_rerun_that_writes_no_file_leaves_no_earlier_one(
    tmp_path: Path, second: Callable[[Path, Path, Path], tuple[Path, Path]], outcome: str
) -> None:
    skill = committed_skill(tmp_path / "repo")
    report = written_report(tmp_path / "out", TEMPLATE)
    target = tmp_path / "out" / "report.findings.json"
    assert run("findings", str(report), str(skill))[1][-1] == f"FINDINGS {target.as_posix()} 3"
    report, folder = second(tmp_path, skill, report)
    lines = run("findings", str(report), str(folder))[1]
    assert lines[-1].startswith(outcome)
    assert not target.exists()


def test_a_rerun_the_core_refuses_leaves_no_earlier_file(tmp_path: Path) -> None:
    skill = committed_skill(tmp_path / "repo")
    report = written_report(tmp_path / "out", EMPTY)
    target = tmp_path / "out" / "report.findings.json"
    assert run("findings", str(report), str(skill))[0] == 0
    refused = audit_findings.ReportError("the findings are not a valid reviewer result: refused")
    with mock.patch.object(audit_findings, "validate", side_effect=refused):
        assert run("findings", str(report), str(skill)) == (1, [f"FAILED {refused}"])
    assert not target.exists()


def test_an_earlier_findings_file_that_cannot_be_removed_fails_naming_it(tmp_path: Path) -> None:
    skill = committed_skill(tmp_path / "repo")
    report = written_report(tmp_path / "out", EMPTY)
    target = tmp_path / "out" / "report.findings.json"
    target.mkdir()
    code, lines = run("findings", str(report), str(skill))
    assert code == 1
    assert lines[0].startswith(f"FAILED cannot remove the earlier findings file {target.as_posix()}: ")
    assert target.is_dir()


def test_a_report_inside_a_skills_directory_leaves_the_file_beside_it_untouched(tmp_path: Path) -> None:
    inside = SKILLS / "audit-skill" / "report.md"
    beside = SKILLS / "audit-skill" / "report.findings.json"
    with mock.patch.object(Path, "unlink") as unlink:
        code, _ = run("findings", str(inside), str(committed_skill(tmp_path / "repo")))
    assert code == 1
    assert not beside.exists()
    unlink.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [
        lambda skill: (skill / "SKILL.md").write_text("changed\n", encoding="utf-8"),
        lambda skill: (skill / "new.md").write_text("new\n", encoding="utf-8"),
        lambda skill: (skill / "references" / "guide.md").unlink(),
    ],
    ids=["modified", "untracked", "deleted"],
)
def test_a_skill_folder_that_differs_from_its_commit_writes_no_file(
    tmp_path: Path, change: Callable[[Path], object]
) -> None:
    skill = committed_skill(tmp_path / "repo")
    change(skill)
    report = written_report(tmp_path / "out", EMPTY)
    code, lines = run("findings", str(report), str(skill))
    assert code == 0
    assert lines[0] == f"COMMIT {head(tmp_path / 'repo')}"
    assert lines[1].startswith(f"NO_FINDINGS_FILE the skill folder differs from commit {head(tmp_path / 'repo')}: ")
    assert len(lines) == 2
    assert not (tmp_path / "out" / "report.findings.json").exists()


def test_a_finding_on_a_file_the_commit_lacks_writes_no_file(tmp_path: Path) -> None:
    skill = committed_skill(tmp_path / "repo")
    (tmp_path / "repo" / ".gitignore").write_text("notes.md\n", encoding="utf-8")
    git(tmp_path / "repo", "add", ".gitignore")
    git(tmp_path / "repo", "commit", "-q", "-m", "ignore")
    (skill / "notes.md").write_text("ignored\n", encoding="utf-8")
    report = written_report(tmp_path / "out", bucketed("### SUGGESTIONS\n- [notes.md:1] A — b."))
    code, lines = run("findings", str(report), str(skill))
    assert code == 0
    assert lines == [
        f"COMMIT {head(tmp_path / 'repo')}",
        f"NO_FINDINGS_FILE notes.md is not in commit {head(tmp_path / 'repo')}",
    ]
    assert not (tmp_path / "out" / "report.findings.json").exists()


def test_a_skill_in_no_checkout_writes_no_file(tmp_path: Path) -> None:
    skill = tmp_path / "home" / "demo"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(SKILL_TEXT, encoding="utf-8")
    report = written_report(tmp_path / "out", EMPTY)
    code, lines = run("findings", str(report), str(skill))
    assert code == 0
    assert lines == [f"NO_FINDINGS_FILE {skill.as_posix()} lies in no git checkout, so its lines are no commit's"]
    assert not (tmp_path / "out" / "report.findings.json").exists()


def test_a_checkout_with_no_commit_writes_no_file(tmp_path: Path) -> None:
    skill = tmp_path / "repo" / "demo"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(SKILL_TEXT, encoding="utf-8")
    git(tmp_path / "repo", "init", "-q")
    report = written_report(tmp_path / "out", EMPTY)
    code, lines = run("findings", str(report), str(skill))
    assert code == 0
    assert lines == [f"NO_FINDINGS_FILE the checkout at {skill.as_posix()} has no commit"]


def test_a_bullet_it_cannot_read_fails_before_the_checkout_is_read(tmp_path: Path) -> None:
    skill = tmp_path / "home" / "demo"
    skill.mkdir(parents=True)
    report = written_report(tmp_path / "out", bucketed("### MUST FIX\n- [SKILL.md] A — b."))
    code, lines = run("findings", str(report), str(skill))
    assert code == 1
    assert lines == [
        f"FAILED {report.as_posix()}: report line 12 is not a finding of the form "
        "- [<file>:<line>] <description> — <recommendation>: - [SKILL.md] A — b."
    ]


def test_a_finding_past_its_files_end_fails(tmp_path: Path) -> None:
    skill = committed_skill(tmp_path / "repo")
    report = written_report(tmp_path / "out", bucketed("### MUST FIX\n- [SKILL.md:7] A — b."))
    code, lines = run("findings", str(report), str(skill))
    assert code == 1
    assert lines == ["FAILED report line 12 anchors on SKILL.md:7, past the file's 6 lines"]
    assert not (tmp_path / "out" / "report.findings.json").exists()


def test_a_finding_on_a_file_the_folder_lacks_fails(tmp_path: Path) -> None:
    skill = committed_skill(tmp_path / "repo")
    report = written_report(tmp_path / "out", bucketed("### MUST FIX\n- [missing.md:1] A — b."))
    code, lines = run("findings", str(report), str(skill))
    assert code == 1
    assert lines[0].startswith(
        f"FAILED report line 12 anchors on missing.md:1, but cannot read {(skill / 'missing.md').as_posix()}: "
    )


@LINKABLE
def test_a_finding_on_a_link_out_of_the_folder_fails_unread(tmp_path: Path) -> None:
    skill = committed_skill(tmp_path / "repo")
    (tmp_path / "secret.md").write_text("classified\n", encoding="utf-8")
    (skill / "out.md").symlink_to(tmp_path / "secret.md")
    report = written_report(tmp_path / "out", bucketed("### MUST FIX\n- [out.md:1] A — b."))
    code, lines = run("findings", str(report), str(skill))
    assert code == 1
    assert lines[0].startswith(f"FAILED report line 12 anchors on out.md:1, but {(skill / 'out.md').as_posix()} ")
    assert "classified" not in lines[0]


@LINKABLE
def test_a_finding_in_a_folder_linked_out_of_the_skill_fails_unread(tmp_path: Path) -> None:
    # The anchored file is read through a reader bound to the skill folder, which follows no link out of it, never
    # through one bound to the folder holding the file, which is the link.
    skill = committed_skill(tmp_path / "repo")
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "x.md").write_text("classified\n", encoding="utf-8")
    (skill / "linked").symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    report = written_report(tmp_path / "out", bucketed("### MUST FIX\n- [linked/x.md:1] A — b."))
    code, lines = run("findings", str(report), str(skill))
    assert code == 1
    assert lines[0].startswith("FAILED report line 12 anchors on linked/x.md:1, but ")
    assert "classified" not in lines[0]


def test_a_missing_report_fails(tmp_path: Path) -> None:
    skill = committed_skill(tmp_path / "repo")
    code, lines = run("findings", str(tmp_path / "none.md"), str(skill))
    assert code == 1
    assert lines[0].startswith(f"FAILED cannot read {(tmp_path / 'none.md').as_posix()}: ")


def test_a_report_inside_a_skills_directory_is_refused_before_it_is_read(tmp_path: Path) -> None:
    skill = committed_skill(tmp_path / "repo")
    inside = SKILLS / "audit-skill" / "report.md"
    code, lines = run("findings", str(inside), str(skill))
    assert code == 1
    assert lines == [
        f"FAILED {inside.as_posix()} lies inside the skills directory {SKILLS.as_posix()}; write the report where "
        "REPORT names"
    ]


def test_a_git_failure_reading_the_checkout_fails(tmp_path: Path) -> None:
    skill = committed_skill(tmp_path / "repo")
    report = written_report(tmp_path / "out", EMPTY)

    class FailingGit(GitClient):
        @override
        def commit_of(self, reference: str, *, directory: str | Path) -> str | None:
            raise GitError("broken")

    with pytest.raises(skill_inventory.InputError, match=r"^git could not read the checkout at .*: broken$"):
        skill_inventory.findings(report, skill, FailingGit())


def test_a_result_the_core_refuses_fails_and_writes_nothing(tmp_path: Path) -> None:
    skill = committed_skill(tmp_path / "repo")
    report = written_report(tmp_path / "out", EMPTY)
    refused = audit_findings.ReportError("the findings are not a valid reviewer result: refused")
    with mock.patch.object(audit_findings, "validate", side_effect=refused):
        code, lines = run("findings", str(report), str(skill))
    assert code == 1
    assert lines == ["FAILED the findings are not a valid reviewer result: refused"]
    assert not (tmp_path / "out" / "report.findings.json").exists()


def test_no_pattern_reads_a_run_of_a_report_s_text_again() -> None:
    assert_known_shapes({"audit_findings.THEMATIC_BREAK": THEMATIC_BREAK}, audit_findings)


def test_a_finding_s_anchor_is_read_as_the_earlier_pattern_read_it() -> None:
    earlier = re.compile(r"\[(?P<file>[^\]\n]+):(?P<line>[^\]\n:]+)\][ \t]+(?P<text>.*\S)[ \t]*")
    texts = short_texts("a:] \t\n", 5, ("[", "[a:1]", "[a:1] "))
    assert_matched_alike(earlier, audit_findings.ANCHORED, "fullmatch", texts)
