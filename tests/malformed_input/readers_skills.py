"""The shipped skills' readers, other than the two cores': the files a skill reads from the repository it works on, and
the records an earlier run of it wrote.

A reader that reports a file it cannot read as a finding, an empty result, or None is called through an adapter that
raises Refused for that report; a sealed record is read with the seal its own save writes, so the case reaches the
parser rather than the seal check.
"""

from __future__ import annotations

import hashlib
import io
import json
import sys
import tempfile
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast, override
from unittest import mock

from reader_table import REPOSITORY, NotText, Reader, Refused, text_of

sys.path.insert(0, str(REPOSITORY / "skills" / "ejryan89-skill-core" / "scripts"))

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))
sys.path.insert(0, str(sibling_scripts("audit-ai-config")))
sys.path.insert(0, str(sibling_scripts("audit-skill")))
sys.path.insert(0, str(sibling_scripts("curate-agent-memory")))
sys.path.insert(0, str(sibling_scripts("dotnet-dependencies")))
sys.path.insert(0, str(sibling_scripts("dotnet-format")))
sys.path.insert(0, str(sibling_scripts("flag-review-finding")))
sys.path.insert(0, str(sibling_scripts("repo-cleanup")))
sys.path.insert(0, str(sibling_scripts("review-document")))
sys.path.insert(0, str(sibling_scripts("review-insights")))
sys.path.insert(0, str(sibling_scripts("update-pr-dashboard")))
sys.path.insert(0, str(sibling_scripts("github-activity-report")))

import audit_ai_config
import cleanup_policy
import csharp_layout
import dashboard_pipeline
import dotnet_format_targets
import dotnet_process
import flag_review_finding
import frontmatter
import github_activity_report
import mcp_handshake
import memory_audit
import msbuild_conditions
import msbuild_packages
import msbuild_reader
import registry_policy
import repo_cleanup
import review_document
import review_guard
import review_input
import review_insights
import review_synthesis
import skill_inventory
import update_pr_dashboard
from github_client import CommandResult
from pr_change import CHANGED, UNCHANGED, Query
from review_config import DASHBOARD_END_MARKER, DASHBOARD_START_MARKER
from review_flags import FlagError
from review_io import PersistenceError
from tree_reader import TreeReader

UTF8_SIG = "the file is decoded as UTF-8 with an optional byte-order mark"
TEXT = "the reader's contract is the file's text, and this is text"


def _errors(findings: Iterable[audit_ai_config.Finding]) -> None:
    errors = [finding.message for finding in findings if finding.severity == "ERROR"]
    if errors:
        raise Refused("; ".join(errors))


def _mcp_json(path: Path) -> object:
    servers, findings = audit_ai_config.read_mcp_json(path.parent, ".mcp.json")
    _errors(findings)
    return servers


def _claude_settings(path: Path) -> object:
    findings = audit_ai_config._claude_settings(path.parents[1])
    _errors(findings)
    return findings


def _codex_config(path: Path) -> object:
    config = audit_ai_config._codex_config(path.parents[1])
    if not config:
        raise Refused("the config read as nothing, which is what it returns for one it cannot read")
    return config


def _codex_mcp(path: Path) -> object:
    servers, findings = audit_ai_config._read_codex_mcp(path.parents[1])
    _errors(findings)
    return servers


def _metadata(path: Path) -> object:
    metadata = skill_inventory.read_metadata(path.parents[1], "example")
    if metadata is None:
        raise Refused("the metadata is missing or not a JSON object")
    return metadata


def _plugin_manifest(path: Path) -> None:
    manifest = path.parents[1] / ".claude-plugin" / "plugin.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text('{"name": "example"}', encoding="utf-8")


# A plugin hooks file of one event with one matcher group and one handler, so each member below hooks has its cases.
PLUGIN_HOOKS = {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "check"}]}]}}


def _plugin_hooks(path: Path) -> object:
    return skill_inventory.plugin_hooks(path.parents[1] / "skills" / "example")


def _memory_settings(path: Path) -> object:
    """The settings as the audit reads them, through blocking_scope, the use that reads their permissions by kind."""
    settings = memory_audit.read_settings(path)
    memory_audit.blocking_scope((("project", path),))
    return settings


def _registry_policy(path: Path) -> object:
    """The HKLM registry policy as the audit reads it, the file's text standing for the string Windows holds, through
    blocking_scope, the use that reads its permissions by kind."""
    with (
        mock.patch.object(memory_audit, "MANAGED_FROM_REGISTRY", True),
        mock.patch.object(
            registry_policy,
            "policy_text",
            side_effect=lambda hive: path.read_bytes().decode("utf-8", errors="replace"),
        ),
    ):
        origin, settings = memory_audit.registry_settings("HKLM")
        memory_audit.blocks_reads(origin, settings)
    return settings


def _policy(path: Path) -> object:
    cleanup_policy._read.cache_clear()
    return cleanup_policy._read(path)


@contextmanager
def _sealed(path: Path) -> Iterator[None]:
    """SEALS in a folder of its own, outside the case's folder the suite holds unwritten, holding the seal
    repo_cleanup.save_plan writes for the bytes at path, where they can be read."""
    with tempfile.TemporaryDirectory() as seals, mock.patch.object(repo_cleanup, "SEALS", Path(seals)):
        try:
            content = path.read_bytes()
        except OSError:
            content = None
        if content is not None:
            seal = repo_cleanup.seal_file(path)
            seal.parent.mkdir(parents=True, exist_ok=True)
            seal.write_text(hashlib.sha256(content).hexdigest() + "\n", encoding="utf-8")
        yield


def _record(path: Path) -> object:
    with _sealed(path):
        return repo_cleanup.read_record(path.parent)


def _plan(path: Path) -> object:
    with _sealed(path):
        return repo_cleanup.load_plan(path)


PLAN = {
    "schema_version": 1,
    "repo_root": "/repos/example",
    "repo_name": "example",
    "worktree_area": "/repos/Worktrees",
    "orphan_areas": ["/repos/Worktrees/example", "/repos/example/.claude/worktrees"],
    "default": {"name": "main", "status": "up to date"},
    "branches": [],
    "worktrees": [],
    "fastforward": [],
    "fastforward_skipped": [],
    "diverged": [],
    "policy": {"regenerable": "", "protected": ""},
    "applied": True,
    "events": [],
}


def _document_json(path: Path) -> object:
    value = review_document.json_object(path)
    if value is None:
        raise Refused("the file holds no JSON object")
    return value


SYNTHESIS_CONTEXT = "{}"
SYNTHESIS_SEAL = hashlib.sha256(f"\0{SYNTHESIS_CONTEXT}".encode()).hexdigest()


def _synthesis_companion(path: Path) -> None:
    (path.parent / review_synthesis.CONTEXT_NAME).write_text(SYNTHESIS_CONTEXT, encoding="utf-8")


def _synthesis_context(path: Path) -> object:
    return review_synthesis.load_context({"input": str(path), "input_sha256": SYNTHESIS_SEAL})


class _Detector:
    """A change detector that asks GitHub nothing: a head unchanged since the review, on the base the review read, is
    unchanged, and anything else, the same head on another base included, changed."""

    def detect(
        self,
        repository: str,
        number: int,
        base_ref: str,
        since_sha: str,
        head_sha: str,
        since_base: str | None = None,
    ) -> str:
        return UNCHANGED if Query(repository, base_ref, since_sha, head_sha, since_base).one_comparison else CHANGED

    def prefetch(self, queries: Iterable[Query]) -> None:
        pass


def _dashboard(path: Path) -> None:
    dashboard = path.parent / "dashboard.md"
    dashboard.write_text(f"{DASHBOARD_START_MARKER}\n{DASHBOARD_END_MARKER}\n", encoding="utf-8")


def _dashboard_input(path: Path) -> object:
    return update_pr_dashboard.update_dashboard_rows(
        path, path.parent / "dashboard.md", "reviewer", detector=_Detector()
    )


DASHBOARD_ITEM = {
    "repository": "owner/repo",
    "number": 1,
    "url": "https://github.com/owner/repo/pull/1",
    "title": "Example",
    "author": "someone",
    "requested_reviewers": ["reviewer"],
    "draft": False,
    "base_ref": "main",
    "head_sha": "a" * 40,
    "updated_at": "2026-01-02T00:00:00Z",
    "reviewed_head_sha": "a" * 40,
    "user_review_state": None,
    "user_review_sha": None,
}

# A file system that answers every question, so a condition or a property function is settled by its text alone.
FILES = msbuild_conditions.FileSystem("/repo", lambda path: True, lambda name, start: "/repo")
GLOB = "every section name is a glob, matched as written"
NOT_A_LABEL = "text that is not a report label is a finding ID, which validate_target checks against the archive"
PYTHON_TEXT = "the case is still a valid Python module, whose facts are measured"
NO_STATED_CODE = "a line that states no exit code states none a script must exit with"


def _section_glob(path: Path) -> object:
    return csharp_layout.section_glob(text_of(path))


def _condition(path: Path) -> object:
    value = msbuild_conditions.condition_value(text_of(path), lambda name: ("Debug",), FILES)
    if value is None:
        raise Refused("the condition is malformed or cannot be settled, which the evaluation reports as UNREADABLE")
    return value


def _expanded(path: Path) -> object:
    value = msbuild_conditions.expanded(text_of(path), lambda name: ("Debug",), FILES)
    if value == msbuild_conditions.UNKNOWN:
        raise Refused("the text cannot be expanded, which the evaluation reports as UNREADABLE")
    return value


def _named_finding(path: Path) -> object:
    return flag_review_finding.named_finding(None, text_of(path))


def _stated_codes(path: Path) -> object:
    mismatches = skill_inventory.stated_codes(path, text_of(path).splitlines(), {1})
    if mismatches:
        raise Refused(" ".join(mismatches))
    return mismatches


def _script_facts(path: Path) -> object:
    return skill_inventory.script_facts(path)


HISTORY = (
    ",".join(github_activity_report.HISTORY_COLUMNS) + "\n2026-03,mona,0,0,0,0,0,false,2026-05-20T08:00:00Z,\n"
).encode()


# A skill an audit reads: its frontmatter and a body that names nothing the audit looks for.
FRONTMATTER_DOCUMENT = b"---\nname: example\ndescription: An example. Use it when an example is wanted.\n---\n\nBody.\n"


def _review_frontmatter(path: Path) -> object:
    """The frontmatter lines the review input anchors on, of a snapshot's skill."""
    return review_input.frontmatter_lines(path.parents[2], "skills/example")


def _copilot_frontmatter(path: Path) -> object:
    values, findings = audit_ai_config._frontmatter(path.parents[3], path)
    _errors(findings)
    return values


def _rule_paths(path: Path) -> object:
    """What the audit reports of a rule's scope: a paths value it cannot read, or that names no glob, is a WARNING."""
    findings = audit_ai_config._claude_rules(path.parents[2])
    _errors(findings)
    unread = [finding.message for finding in findings if finding.severity == "WARNING"]
    if unread:
        raise Refused("; ".join(unread))
    return findings


def _codex_metadata(path: Path) -> object:
    """What Codex refuses of an audited SKILL.md's metadata: nothing for a file it cannot read, which _validate_skill
    reports."""
    problem = audit_ai_config._codex_metadata_problem(path.parents[3], path)
    if problem is None:
        raise Refused("no metadata read, so nothing to report")
    return problem


def _skill_body(path: Path) -> object:
    """The body of an audited SKILL.md: none for a frontmatter that never closes, which _validate_skill reports."""
    text = text_of(path, "utf-8-sig")
    body = audit_ai_config._skill_body(text)
    if text.strip() and not body:
        raise Refused("the frontmatter never closes")
    return body


def _manifest_signal(path: Path) -> object:
    signal, data, findings = audit_ai_config._manifest_signal(path.parents[1])
    if any(finding.severity != "INFO" for finding in findings):
        raise Refused("; ".join(finding.message for finding in findings))
    return signal, data


def _codex_policy(path: Path) -> object:
    """Whether Codex may invoke a user-only skill on its own, as the audit reads the skill's agents/openai.yaml."""
    implicit, problem = audit_ai_config._codex_implicit_invocation(path.parents[4], path)
    if problem:
        raise Refused(problem)
    return implicit


def _codex_hooks(path: Path) -> object:
    findings = audit_ai_config._codex_hooks(path.parents[1])
    _errors(findings)
    return findings


def _copilot_hook_file(path: Path) -> object:
    findings = audit_ai_config._copilot_hook_file(path.parents[2], path)
    _errors(findings)
    return findings


def _copilot_settings_hooks(path: Path) -> object:
    findings = audit_ai_config._copilot_settings_hooks(path.parents[2])
    _errors(findings)
    if unchecked := [finding.message for finding in findings if finding.severity == "WARNING"]:
        raise Refused("; ".join(unchecked))
    return findings


class _ServerOutput:
    """An MCP server's stdout as the session reads it, a line at a time, from the case's bytes; an exited server."""

    def __init__(self, output: bytes) -> None:
        self.output = io.BytesIO(output)

    def readline(self, limit: int | None = None) -> bytes:
        return self.output.readline(-1 if limit is None else limit)

    def wait(self) -> int:
        return 0

    def errors(self, limit: int, *, end: bool = False) -> bytes:
        return b""


def _mcp_response(path: Path) -> object:
    try:
        output = path.read_bytes()
    except OSError as error:
        raise NotText(f"{type(error).__name__}: {error}") from error
    return mcp_handshake.Session(cast(Any, _ServerOutput(output))).response(1, "initialize")


def _skill_tools(path: Path) -> object:
    return skill_inventory.tools(path)


def _deployed_skill_files(path: Path) -> object:
    return memory_audit.manifest_skill_files(path.parents[2], "example")


# MSBuild's evaluation of a project with -getItem, as `dotnet msbuild` prints it.
MSBUILD_ITEMS = json.dumps(
    {"Items": {"PackageReference": [{"Identity": msbuild_packages.PACKAGE, "Version": "4.0.0"}]}}
)


def _evaluated_reference(path: Path) -> object:
    try:
        output = path.read_bytes()
    except OSError as error:
        raise NotText(f"{type(error).__name__}: {error}") from error
    services = dotnet_process.Services(run=lambda arguments, cwd, timeout: dotnet_process.Completed(0, output))
    found = msbuild_packages.evaluated_reference(path.parent, path.parent / "Example.csproj", services)
    if isinstance(found, str):
        raise Refused(found)
    return found


def _pull_request_base(path: Path) -> object:
    output = text_of(path)
    services = dotnet_format_targets.Services(gh=lambda directory: lambda arguments: CommandResult(0, output, ""))
    found = dotnet_format_targets.pull_request_base(services, path.parent)
    if found is None:
        raise Refused("gh reports no base")
    return found


def _sdk_style(path: Path) -> object:
    if not dotnet_format_targets.is_sdk_style(TreeReader(path.parent), path):
        raise Refused("the project does not read as SDK-style")
    return True


class _SynthesisPrompt(str):
    """The synthesis's prompt path, equal also to SYNTHESIS_PROMPT, which stands in the run's record for it, since no
    fixed document can name the case's folder."""

    __hash__ = str.__hash__

    @override
    def __eq__(self, other: object) -> bool:
        return other == SYNTHESIS_PROMPT or str.__eq__(self, other)


SYNTHESIS_PROMPT = "<the synthesis prompt>"
# The fields of a synthesis run.json that remove_run never reads: it judges the run by its one role's ID and prompt.
SYNTHESIS_RUN_UNREAD = "remove_run judges the run by its one role's ID and prompt file, and never reads this field"


def _synthesis_run(path: Path) -> object:
    """Whether remove_run removed the run the case's run.json describes; a run it leaves is its refusal."""
    run = path.parent
    with mock.patch.object(tempfile, "gettempdir", return_value=str(run.parent)):
        review_synthesis.remove_run({"prompt": _SynthesisPrompt(run / "prompt.md")})
    if run.exists():
        raise Refused("the run is not one stage_run made")
    return True


READERS = [
    Reader(
        "audit_ai_config._claude_settings",
        "json",
        b'{"permissions": {}}',
        _claude_settings,
        (Refused,),
        filename=".claude/settings.json",
        accepts={"bom": UTF8_SIG},
    ),
    Reader(
        "audit_ai_config._codex_config",
        "toml",
        b"value = 1\n",
        _codex_config,
        (Refused,),
        filename=".codex/config.toml",
        accepts={"wrong_field_types": "it returns the table whatever keys it holds, and each check reads its own"},
    ),
    Reader(
        "audit_ai_config._read_codex_mcp",
        "toml",
        b"[mcp_servers.example]\ncommand = 'run'\n",
        _codex_mcp,
        (Refused,),
        filename=".codex/config.toml",
        accepts={
            "empty": "a configuration with no mcp_servers table declares no servers",
            "wrong_field_types": "it reads only the mcp_servers table, and one with no such table declares no servers",
        },
    ),
    Reader(
        "audit_ai_config.read_mcp_json",
        "json",
        b'{"mcpServers": {}}',
        _mcp_json,
        (Refused,),
        filename=".mcp.json",
        accepts={"bom": UTF8_SIG},
    ),
    Reader(
        "cleanup_policy._read",
        "json",
        cleanup_policy.POLICY_FILE.read_bytes(),
        _policy,
        (cleanup_policy.PolicyError,),
        filename="cleanup-policy.json",
    ),
    Reader(
        "csharp_layout.section_glob",
        "text",
        b"*.{cs,csx}",
        _section_glob,
        (csharp_layout.Failed,),
        accepts=dict.fromkeys(("empty", "bom", "nul_bytes", "truncated", "long_line"), GLOB),
        nesting=lambda levels: b"{a," * levels + b"b" + b"}" * levels,
        number=lambda digits: b"*.{1.." + digits + b"}",
    ),
    Reader(
        "flag_review_finding.named_finding",
        "text",
        b"v1 F001",
        _named_finding,
        (FlagError,),
        accepts=dict.fromkeys(("empty", "bom", "nul_bytes", "truncated", "long_line"), NOT_A_LABEL),
        number=lambda digits: b"v" + digits + b" F001",
    ),
    Reader(
        "msbuild_conditions.condition_value",
        "text",
        b"'$(Configuration)' == 'Debug'",
        _condition,
        (Refused,),
        nesting=lambda levels: b"!(" * levels + b"'a' == 'a'" + b")" * levels,
    ),
    Reader(
        "msbuild_conditions.expanded",
        "text",
        b"$([MSBuild]::GetPathOfFileAbove('Directory.Build.props', '/repo'))",
        _expanded,
        (Refused,),
        accepts=dict.fromkeys(
            ("empty", "bom", "nul_bytes", "long_line"), "text that names no property expands to itself"
        ),
        nesting=lambda levels: b"$([MSBuild]::GetPathOfFileAbove('a', " * levels + b"'/repo'" + b"))" * levels,
    ),
    Reader(
        "skill_inventory.script_facts",
        "text",
        b"import sys\n\nsys.exit(1)\n",
        _script_facts,
        (skill_inventory.InputError,),
        filename="scripts/example.py",
        accepts={
            "empty": "an empty script prints nothing and exits 0",
            "bom": UTF8_SIG,
            "truncated": PYTHON_TEXT,
            "long_line": PYTHON_TEXT,
        },
        # A call through an attribute chain the parser reads but a recursive walk over the tree, as qualified_name's
        # over an attribute, cannot recurse through, which python_reader refuses as nested past TREE_DEPTH_LIMIT.
        nesting=lambda levels: b"import sys\n\nsys" + b".a" * levels + b"()\n",
    ),
    Reader(
        "skill_inventory.stated_codes",
        "text",
        b"It exits with code 1.\n",
        _stated_codes,
        (Refused,),
        filename="SKILL.md",
        accepts=dict.fromkeys(("empty", "bom", "nul_bytes", "truncated", "long_line"), NO_STATED_CODE),
        number=lambda digits: b"It exits with code " + digits + b".\n",
    ),
    Reader(
        "csharp_layout.read_source",
        "text",
        b"class Example\n{\n}\n",
        lambda path: csharp_layout.read_source(TreeReader(path.parent), path),
        (csharp_layout.Unreadable,),
        filename="Example.cs",
        accepts={
            "empty": "a file without a byte-order mark is decoded as UTF-8, else Latin-1, to be written back unchanged",
            "not_utf8": "a file without a byte-order mark that is not UTF-8 is decoded as Latin-1, to be written back "
            "unchanged",
            "bom": "a file with a byte-order mark is decoded in the encoding the mark names, and the mark is kept",
            "nul_bytes": "a file without a byte-order mark is decoded as UTF-8, else Latin-1, to be written back "
            "unchanged",
            "truncated": TEXT,
            "long_line": TEXT,
        },
    ),
    Reader(
        "dashboard_pipeline.read_tracker_record",
        "json",
        b'{"schema_version": 1, "pulls": []}',
        dashboard_pipeline.read_tracker_record,
        (PersistenceError, update_pr_dashboard.TrackerError),
        filename="tracker.json",
        accepts={"bom": UTF8_SIG},
    ),
    Reader(
        "dotnet_format_targets.read_file_list",
        "text",
        b"src/Example.cs\0src/Other.cs\0",
        dotnet_format_targets.read_file_list,
        (ValueError, OSError),
        filename="files.txt",
        accepts={"bom": "a byte-order mark begins the first name, as it may begin a name git lists"},
    ),
    Reader(
        "github_activity_report.read_history",
        "text",
        HISTORY,
        github_activity_report.read_history,
        (github_activity_report.ReportFailure,),
        filename="history.csv",
        accepts={"empty": "an empty history file holds no rows"},
    ),
    Reader(
        "memory_audit.read_settings",
        "json",
        b'{"permissions": {"blockReadsOutsideWorkingDirectories": false}}',
        _memory_settings,
        # A file it cannot read, or anything else in the file's place, is the read's OSError naming it, a FAILED line.
        (memory_audit.UnreadableSettings, OSError),
        filename="settings.json",
        accepts={
            "bom": UTF8_SIG,
            "top_level_list": "a settings file holding another value than an object reads as empty",
            "top_level_string": "a settings file holding another value than an object reads as empty",
            "top_level_null": "a settings file holding another value than an object reads as empty",
            "wrong_type:permissions.blockReadsOutsideWorkingDirectories": "only a literal true blocks reads, so a "
            "value of another kind blocks none",
        },
    ),
    Reader(
        "memory_audit.registry_settings",
        "json",
        b'{"permissions": {"blockReadsOutsideWorkingDirectories": false}}',
        _registry_policy,
        # A value it cannot read is the read's OSError naming the policy, a FAILED line.
        (memory_audit.UnreadableSettings, OSError),
        filename="settings.json",
        accepts={
            "wrong_type:permissions.blockReadsOutsideWorkingDirectories": "only a literal true blocks reads, so a "
            "value of another kind blocks none",
        },
    ),
    Reader(
        "msbuild_reader.read_assets",
        "json",
        b'{"version": 3, "targets": {"net8.0": {}}, "project": {"frameworks": {"net8.0": {}}}}',
        lambda path: msbuild_reader.read_assets(path, TreeReader(path.parent)),
        (msbuild_reader.Unreadable,),
        filename="project.assets.json",
        accepts={
            "bom": UTF8_SIG,
            "wrong_type:version": "the reader reads the targets and the project section, never the version",
        },
    ),
    Reader(
        "msbuild_reader.read_packages_config",
        "xml",
        b'<?xml version="1.0" encoding="utf-8"?><packages><package id="Example" version="1.0.0" /></packages>',
        lambda path: msbuild_reader.read_packages_config(path, TreeReader(path.parent)),
        (msbuild_reader.Unreadable,),
        filename="packages.config",
        accepts={
            "bom": "an MSBuild file is decoded as UTF-16 by its byte-order mark, else as UTF-8 with an optional one",
        },
    ),
    Reader(
        "repo_cleanup.load_plan",
        "json",
        json.dumps(PLAN).encode(),
        _plan,
        (repo_cleanup.CleanupError,),
        filename="example.plan.json",
    ),
    Reader(
        "repo_cleanup.read_record",
        "json",
        b'{"schema_version": 1, "repositories": [], "policy": []}',
        _record,
        (repo_cleanup.CleanupError,),
        filename=repo_cleanup.SWEEP_RECORD,
    ),
    Reader(
        "review_document.json_object",
        "json",
        b'{"number": 1}',
        _document_json,
        # A file it cannot read, a directory in its place included, is the read's OSError, which names it.
        (Refused, OSError),
        filename="pull.json",
        open_fields="it returns the object whole, and its caller compares each field with the record's, so a field of "
        "another type fails as the review of another fixture",
    ),
    Reader(
        "review_insights.load_report",
        "json",
        json.dumps(
            {
                "schema_version": 6,
                "repository_set": "primary",
                "repositories": ["owner/repo"],
                "start_date": "2026-01-01",
                "end_date": "2026-01-31",
                "record_count": 0,
                "finding_count": 1,
                "severity_counts": {},
                "category_counts": {},
                # An analyzer recommendation, whose evidence entries the report renders field by field.
                "recommendations": [
                    {
                        "id": "REC-001",
                        "kind": "analyzer",
                        "coverage": "available",
                        "tool": "ruff",
                        "rule": "E501",
                        "repositories": ["owner/repo"],
                        "evidence": [
                            {
                                "repository": "owner/repo",
                                "pull_number": 1,
                                "review_version": 1,
                                "finding_id": "F001",
                                "path": "a.py",
                                "line": 1,
                                "title": "Long line",
                            }
                        ],
                        "finding_count": 1,
                        "recommendation": "Enable the rule.",
                        "decision": "deferred",
                        "decision_history": [],
                        "linked_flags": [],
                        "reviewers": [],
                    }
                ],
                "records": [],
            }
        ).encode(),
        review_insights.load_report,
        (review_insights.InsightError,),
        filename="insights.json",
        accepts={"bom": UTF8_SIG},
    ),
    Reader(
        "review_synthesis.load_context",
        "json-lines",
        json.dumps({"input_sha256": SYNTHESIS_SEAL}).encode() + b"\n",
        _synthesis_context,
        (review_synthesis.SynthesisError,),
        filename=review_synthesis.INPUT_NAME,
        prepare=_synthesis_companion,
    ),
    Reader(
        "skill_inventory.plugin_hooks",
        "json",
        json.dumps(PLUGIN_HOOKS).encode(),
        _plugin_hooks,
        (skill_inventory.InputError,),
        filename="plugin/hooks/hooks.json",
        accepts={"bom": UTF8_SIG},
        prepare=_plugin_manifest,
    ),
    Reader(
        "skill_inventory.read_metadata",
        "json",
        b'{"skill_deps": ["ejryan89-skill-core"]}',
        _metadata,
        (Refused,),
        filename="deploy-meta/example.json",
        accepts={
            "bom": "the metadata is read by skill_menu.read_examined_file, as the deployer's loader reads it, "
            "with an optional byte-order mark"
        },
    ),
    Reader(
        "skill_inventory.require_text",
        "text",
        b"line one\nline two\n",
        skill_inventory.require_text,
        (skill_inventory.InputError,),
        filename="SKILL.md",
        accepts={"empty": TEXT, "bom": UTF8_SIG, "truncated": TEXT, "long_line": TEXT},
    ),
    Reader(
        "update_pr_dashboard.update_dashboard_rows",
        "json",
        json.dumps([DASHBOARD_ITEM]).encode(),
        _dashboard_input,
        (update_pr_dashboard.TrackerError,),
        filename="input.json",
        accepts={
            "bom": UTF8_SIG,
            "top_level_list": "the input is a list of pull requests, and an empty one holds none",
        },
        prepare=_dashboard,
    ),
    Reader(
        "review_input.frontmatter_lines",
        "frontmatter",
        FRONTMATTER_DOCUMENT,
        _review_frontmatter,
        (skill_inventory.InputError, frontmatter.FrontmatterError),
        filename="skills/example/SKILL.md",
        accepts={
            "bom": UTF8_SIG,
            "empty": "an empty SKILL.md has no frontmatter, so no line of it anchors a frontmatter word",
            "no_frontmatter": "a SKILL.md with no frontmatter has no line a frontmatter word anchors on",
            **dict.fromkeys(
                ("top_level_list", "deep_nesting", "duplicate_keys"),
                "it places the frontmatter's delimiters and never reads its entries, which tools reads on its own",
            ),
        },
    ),
    Reader(
        "audit_ai_config._frontmatter",
        "frontmatter",
        b"---\nname: example\ndescription: >-\n  An example.\nallowed-tools: [Read, Grep]\n---\n\nBody.\n",
        _copilot_frontmatter,
        (Refused,),
        filename=".github/skills/example/SKILL.md",
        accepts={
            "bom": UTF8_SIG,
            "nul_bytes": "the body after the frontmatter's closing line is never read",
            "deep_nesting": "a nested mapping is accepted without reading its entries, as the audit reads one",
        },
    ),
    Reader(
        "audit_ai_config._paths_scope",
        "frontmatter",
        b"---\npaths: src/*.ts, docs/*.md\n---\n\nBody.\n",
        _rule_paths,
        (Refused,),
        filename=".claude/rules/example.md",
        accepts={
            "bom": UTF8_SIG,
            "empty": "an empty rule has no paths, so it loads at launch",
            "no_frontmatter": "a rule with no frontmatter loads at launch",
            "nul_bytes": "the body after the frontmatter's closing line is never read for paths",
            "deep_nesting": "a nested mapping under another key is accepted without reading its entries, and the rule "
            "has no paths",
            "directory": "a folder is no rule, whatever its name; the rules are the Markdown files below it",
        },
    ),
    Reader(
        "audit_ai_config._codex_metadata_problem",
        "frontmatter",
        b"---\nname: example\ndescription: An example.\nmetadata:\n  short-description: [a]\n---\n\nBody.\n",
        _codex_metadata,
        (Refused,),
        filename=".agents/skills/example/SKILL.md",
        accepts={
            "bom": UTF8_SIG,
            "nul_bytes": "the body after the frontmatter's closing line is never read",
        },
    ),
    Reader(
        "audit_ai_config._skill_body",
        "frontmatter",
        FRONTMATTER_DOCUMENT,
        _skill_body,
        (Refused, NotText),
        accepts={
            "bom": UTF8_SIG,
            "empty": "an empty skill has no body",
            "no_frontmatter": "a skill with no frontmatter is all body",
            "nul_bytes": "NUL bytes after the closing line are body text, searched as the rest is",
        },
    ),
    Reader(
        "audit_ai_config._manifest_signal",
        "json",
        b'{"generatedBy": "example", "canonicalSource": "AGENTS.md"}',
        _manifest_signal,
        (Refused,),
        filename=".github/ai-config-manifest.json",
        accepts={"bom": UTF8_SIG},
    ),
    Reader(
        "audit_ai_config._codex_implicit_invocation",
        "text",
        b"policy:\n  allow_implicit_invocation: false\n",
        _codex_policy,
        (Refused,),
        filename=".agents/skills/example/agents/openai.yaml",
        accepts={
            "bom": UTF8_SIG,
            "empty": "a file that settles no policy reads as unset, Codex's default, so the user-only warning stands",
            "nul_bytes": "a line it cannot read leaves the key unsettled, Codex's default, so the warning stands",
            "truncated": "a key cut short is not the policy's key, so it reads as unset and the warning stands",
            "long_line": "a line that is no key leaves the policy unsettled, Codex's default, so the warning stands",
        },
    ),
    Reader(
        "audit_ai_config._codex_hooks",
        "json",
        json.dumps(PLUGIN_HOOKS).encode(),
        _codex_hooks,
        (Refused,),
        filename=".codex/hooks.json",
        accepts={"bom": UTF8_SIG},
    ),
    Reader(
        "audit_ai_config._copilot_hook_file",
        "json",
        b'{"version": 1, "hooks": {"preToolUse": [{"type": "command", "bash": "./check.sh"}]}}',
        _copilot_hook_file,
        (Refused,),
        filename=".github/hooks/guard.json",
        accepts={"bom": UTF8_SIG},
    ),
    Reader(
        "audit_ai_config._copilot_settings_hooks",
        "json",
        b'{"hooks": {"preToolUse": [{"type": "command", "bash": "./check.sh"}]}}',
        _copilot_settings_hooks,
        (Refused,),
        filename=".github/copilot/settings.json",
        accepts={"bom": UTF8_SIG},
    ),
    Reader(
        "mcp_handshake.Session.response",
        "json-lines",
        b'{"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-06-18"}}\n',
        _mcp_response,
        (RuntimeError,),
        accepts={
            "torn_line": "a line cut off part way is no message, and the response is read from the complete line "
            "before it",
            "blank_lines": "a blank line holds no message and is passed over",
        },
        open_fields="it reads a message's id, error, and result alone and returns the result whole, which "
        "initialize_result and each listing's reader read by kind",
    ),
    Reader(
        "skill_inventory.tools",
        "frontmatter",
        FRONTMATTER_DOCUMENT,
        _skill_tools,
        (skill_inventory.InputError,),
        filename="skills/example/SKILL.md",
        accepts={
            "bom": UTF8_SIG,
            **dict.fromkeys(
                ("empty", "no_frontmatter"),
                "a skill with no frontmatter grants nothing and names no model, which the inventory reports",
            ),
            **dict.fromkeys(
                ("deep_nesting", "duplicate_keys"),
                "the shared reader refuses a key nested or given twice when that key is read, and the inventory reads "
                "the model, the grants, and the listing's keys, never name",
            ),
        },
    ),
    Reader(
        "memory_audit.manifest_skill_files",
        "json",
        json.dumps({"sources": {"example/source": {"source_dir": "/source", "skills": {"example": {}}}}}).encode(),
        _deployed_skill_files,
        (OSError, ValueError),
        filename=".claude/skills/.deploy-manifest.json",
        accepts={"wrong_type:sources.example/source.skills.example": "a skill's entry is looked up by its name alone"},
    ),
    Reader(
        "msbuild_packages.evaluated_reference",
        "json",
        MSBUILD_ITEMS.encode(),
        _evaluated_reference,
        (Refused,),
        accepts={
            "not_utf8": "MSBuild's output is decoded with each byte that is not UTF-8 replaced, and the items are read "
            "from its first brace",
            "bom": "the items are read from the output's first brace, past anything MSBuild printed before them",
            "nul_bytes": "the items end at their closing brace, and anything MSBuild printed after them is passed over",
            "wrong_type:Items.PackageReference.0.Version": "it reads each item's Identity or Filename alone",
        },
    ),
    Reader(
        "dotnet_format_targets.pull_request_base",
        "json",
        b'{"baseRefName": "main"}',
        _pull_request_base,
        (Refused,),
    ),
    Reader(
        "dotnet_format_targets.is_sdk_style",
        "xml",
        b'<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup /></Project>',
        _sdk_style,
        (Refused,),
        filename="Example.csproj",
        accepts={"bom": "a project file is decoded by its byte-order mark, as MSBuild reads one"},
    ),
    Reader(
        "review_synthesis.remove_run",
        "json",
        json.dumps(
            {
                "schema_version": 2,
                "roles": [
                    {
                        "id": review_synthesis.SYNTHESIS_ROLE,
                        "prompt_file": SYNTHESIS_PROMPT,
                        "result_file": "<the synthesis result>",
                        "self_check": "<the synthesis self-check>",
                    }
                ],
                "attempts": {review_synthesis.SYNTHESIS_ROLE: 0},
            }
        ).encode(),
        _synthesis_run,
        (Refused,),
        filename=f"{review_guard.RUN_PREFIX}example/{review_guard.RUN_FILE}",
        accepts={
            f"wrong_type:{field}": SYNTHESIS_RUN_UNREAD
            for field in (
                "schema_version",
                "roles.0.result_file",
                "roles.0.self_check",
                "attempts",
                f"attempts.{review_synthesis.SYNTHESIS_ROLE}",
            )
        },
    ),
]
