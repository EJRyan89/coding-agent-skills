#!/usr/bin/env python3
"""Fixture tests for the AI agent configuration audit engine."""

from __future__ import annotations

import ast
import contextlib
import dataclasses
import errno
import hashlib
import io
import itertools
import json
import ntpath
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from collections import Counter
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, ClassVar, override
from unittest import mock

import audit_ai_config as audit
import check_provenance
import dotnet_solution
import file_presence
import flat_text
import folder_walk
import link_probe
import markdown_literal
import path_keys
import pytest
from folder_walk import SKIPPED_FOLDERS
from markdown_sections import document_headings, markdown_section
from test_pattern_shapes import assert_known_shapes, assert_matched_alike, short_texts
from test_permission_denial import makes_file_links
from text_lines import LINE_BREAK

# Leaves out a test that makes a symbolic link where Windows lets the account make none.
LINKABLE = unittest.skipUnless(makes_file_links(), "Windows withholds the privilege a link needs")

SKIP_ALLOWED = {
    "<module>": "LINKABLE leaves out a test that makes a symbolic link where "
    "test_permission_denial.makes_file_links finds that Windows withholds the privilege it needs",
}

OWNERSHIP = audit.OWNERSHIP_MARKER


def _content_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _setup_conforming_repo(root: Path) -> None:
    """Create a minimal conforming repo with manifest."""
    (root / ".github").mkdir(parents=True)
    (root / ".claude/skills/demo").mkdir(parents=True)
    (root / ".agents/skills/demo").mkdir(parents=True)

    claude_content = (
        "# CLAUDE.md\n\n"
        "## Overview\n\nA test repo.\n\n"
        "## Build and Test Commands\n\n```bash\nmake test\n```\n\n"
        "## Formatting Rules\n\nUse tabs.\n\n"
        "## Maintaining AI Agent Config\n\n"
        "Run `python .github/scripts/ai_config.py --write`\n\n"
        "## CI / Quality Gates\n\n"
        "80% coverage required. Never disable linting rules.\n"
    )
    (root / "CLAUDE.md").write_text(claude_content, encoding="utf-8")

    repo_name = root.name

    copilot_content = (
        f"# {repo_name} — AI Coding Instructions\n\n"
        f"> {OWNERSHIP}. Do not edit directly"
        " — update CLAUDE.md instead.\n\n"
        "## Overview\n\nA test repo.\n\n"
        "## Build and Test Commands\n\n```bash\nmake test\n```\n\n"
        "## Formatting Rules\n\nUse tabs.\n\n"
        "## CI / Quality Gates\n\n"
        "80% coverage required. Never disable linting rules.\n"
    )
    (root / ".github/copilot-instructions.md").write_text(copilot_content, encoding="utf-8")
    agents_content = (
        f"<!-- {OWNERSHIP}. Do not edit directly"
        " — update CLAUDE.md instead. -->\n\n"
        f"# {repo_name}\n\n"
        "Read and follow `CLAUDE.md` as the authoritative source for all "
        "repository instructions, conventions, and workflows.\n\n"
        "All build commands, formatting rules, test conventions, architecture "
        "guidance, and behavioral constraints are maintained in `CLAUDE.md`. "
        "Do not duplicate or contradict its content here.\n"
    )
    (root / "AGENTS.md").write_text(agents_content, encoding="utf-8")

    shim_content = (
        "---\nname: demo\ndescription: Test skill.\n---\n\n"
        f"<!-- {OWNERSHIP}. Do not edit directly"
        " — update the canonical skill at .claude/skills/demo/SKILL.md"
        " and regenerate. -->\n\n"
        "Read and follow `../../../.claude/skills/demo/SKILL.md`"
        " as the authoritative workflow.\n"
        "Resolve all relative paths and supporting resources"
        " from `../../../.claude/skills/demo/`.\n"
    )
    (root / ".agents/skills/demo/SKILL.md").write_text(shim_content, encoding="utf-8")

    (root / ".claude/skills/demo/SKILL.md").write_text(
        "---\nname: demo\ndescription: Test skill.\n---\n\nCanonical workflow.\n",
        encoding="utf-8",
    )

    copilot_hash = _content_hash(copilot_content)
    manifest = {
        "generatedBy": "ai_config.py",
        "schemaVersion": 1,
        "canonicalSource": "CLAUDE.md",
        "runtimes": ["claude", "codex"],
        "surfaces": ["copilot_cli"],
        "features": [],
        "mcp_servers": [],
        "artifacts": [
            {"path": ".github/copilot-instructions.md", "hash": copilot_hash},
            {"path": "AGENTS.md"},
            {"path": ".agents/skills/demo/SKILL.md"},
        ],
    }
    (root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def _assert_scope_status(test: unittest.TestCase, result: audit.AuditResult, expected: str) -> None:
    test.assertIn(result.scope_status, audit.SCOPE_STATUSES)
    test.assertEqual(expected, result.scope_status)
    test.assertEqual(expected, json.loads(audit.format_json(result))["scopeStatus"])
    test.assertIn(f"Scope: **{expected}**", audit.format_markdown(result).splitlines())


# ---------------------------------------------------------------------------
# Authority classification tests
# ---------------------------------------------------------------------------


class AuthorityClassificationTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_conforming_with_manifest(self) -> None:
        _setup_conforming_repo(self.root)
        cls, _, _ = audit.classify_authority(self.root)
        self.assertEqual("conforming", cls)

    def test_a_manifest_naming_its_generator_or_source_in_no_text_is_a_warning_never_an_alternative(self) -> None:
        manifest = self.root / ".github/ai-config-manifest.json"
        manifest.parent.mkdir(parents=True)
        for document in (
            {"generatedBy": "x", "canonicalSource": {"path": "AGENTS.md"}},
            {"generatedBy": ["x"], "canonicalSource": "AGENTS.md"},
        ):
            with self.subTest(document=document):
                manifest.write_text(json.dumps(document), encoding="utf-8")
                cls, data, findings = audit.classify_authority(self.root)
                self.assertEqual("unconfigured", cls)
                self.assertEqual({}, data)
                self.assertEqual(
                    [("WARNING", "Manifest names its generator or source in no text")],
                    [(finding.severity, finding.message) for finding in findings if finding.severity != "INFO"],
                )

    def test_conforming_without_manifest_two_signals(self) -> None:
        (self.root / ".github/scripts").mkdir(parents=True)
        (self.root / "CLAUDE.md").write_text(
            "# CLAUDE.md\n\n## Maintaining AI Agent Config\n\nRun the generator.\n",
            encoding="utf-8",
        )
        (self.root / ".github/scripts/ai_config.py").write_text("# Reads CLAUDE.md\n", encoding="utf-8")
        cls, _, _ = audit.classify_authority(self.root)
        self.assertEqual("conforming", cls)

    def test_ambiguous_one_signal(self) -> None:
        (self.root / "CLAUDE.md").write_text("# CLAUDE.md\n", encoding="utf-8")
        cls, _, _ = audit.classify_authority(self.root)
        self.assertEqual("ambiguous", cls)

    def test_unconfigured_no_signals(self) -> None:
        cls, _, _ = audit.classify_authority(self.root)
        self.assertEqual("unconfigured", cls)

    def test_alternative_authority(self) -> None:
        (self.root / ".github").mkdir(parents=True)
        manifest = {
            "generatedBy": "custom_gen.py",
            "canonicalSource": "AGENTS.md",
        }
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        cls, _, _ = audit.classify_authority(self.root)
        self.assertEqual("alternative", cls)

    def test_ambiguous_no_false_drift(self) -> None:
        """Ambiguous repo should not produce drift findings."""
        (self.root / "CLAUDE.md").write_text("# CLAUDE.md\n", encoding="utf-8")
        (self.root / "AGENTS.md").write_text("# Custom AGENTS.md\n", encoding="utf-8")
        result = audit.audit(self.root)
        self.assertEqual("ambiguous", result.authority)
        self.assertFalse(
            any(f.check == "parity" for f in result.findings),
            "Ambiguous repo should not have parity findings",
        )

    def test_alternative_no_false_drift(self) -> None:
        """Alternative authority repo should not produce drift findings."""
        (self.root / ".github").mkdir(parents=True)
        manifest = {
            "generatedBy": "gen.py",
            "canonicalSource": "AGENTS.md",
        }
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        result = audit.audit(self.root)
        self.assertEqual("alternative", result.authority)
        self.assertFalse(
            any(f.check == "parity" for f in result.findings),
            "Alternative authority repo should not have parity findings",
        )


# ---------------------------------------------------------------------------
# Exit code tests
# ---------------------------------------------------------------------------


class ExitCodeTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_conforming_passes_exit_0(self) -> None:
        _setup_conforming_repo(self.root)
        result = audit.audit(self.root)
        self.assertEqual(0, result.exit_code)
        self.assertEqual("COMPLIANT", result.result)

    def test_unconfigured_is_inconclusive_with_exit_1(self) -> None:
        result = audit.audit(self.root)
        _assert_scope_status(self, result, "not-applicable")
        self.assertEqual(1, result.exit_code)
        self.assertEqual("INCONCLUSIVE", result.result)

    def test_ambiguous_gets_the_support_checks_and_a_definite_result(self) -> None:
        # A lone CLAUDE.md is one signal of the generator scheme, which selects only the scheme's own checks: every
        # agent-support check runs, over the scope the repository's files show.
        (self.root / "CLAUDE.md").write_text("# CLAUDE.md\n", encoding="utf-8")
        result = audit.audit(self.root)
        self.assertEqual("ambiguous", result.authority)
        _assert_scope_status(self, result, "file-derived")
        self.assertEqual((0, "COMPLIANT"), (result.exit_code, result.result))

    def test_alternative_without_errors_is_inconclusive_with_exit_1(self) -> None:
        # Its generated files' drift from the source it names is not something the audit can judge, so a run whose
        # support checks find no ERROR is put to the user, never passed.
        _write_fixture(
            self.root,
            {
                ".github/ai-config-manifest.json": json.dumps(
                    {"generatedBy": "custom_gen.py", "canonicalSource": "AGENTS.md"}
                ),
                "AGENTS.md": "# Instructions\n\nRun the tests.\n",
            },
        )
        result = audit.audit(self.root)
        self.assertEqual("alternative", result.authority)
        _assert_scope_status(self, result, "file-derived")
        self.assertEqual([], [f for f in result.findings if f.severity == "ERROR"])
        self.assertEqual((1, "INCONCLUSIVE"), (result.exit_code, result.result))

    def test_error_finding_exit_1(self) -> None:
        _setup_conforming_repo(self.root)
        # Remove a generated artifact to trigger ERROR
        (self.root / ".github/copilot-instructions.md").unlink()
        result = audit.audit(self.root)
        self.assertEqual(1, result.exit_code)
        self.assertEqual("ERRORS", result.result)

    def test_error_findings_win_over_inconclusive(self) -> None:
        # The checks ran, so their errors are definite, whatever left the rest of the run inconclusive.
        for authority, scope in (
            ("alternative", "file-derived"),
            ("unconfigured", "no-declared-scope"),
            ("unconfigured", "not-applicable"),
        ):
            with self.subTest(authority=authority, scope=scope):
                result = audit.AuditResult(
                    authority=authority, scope_status=scope, findings=[audit.Finding(severity="ERROR", check="mcp")]
                )
                self.assertEqual(("ERRORS", 1), (result.result, result.exit_code))
                result.findings = [audit.Finding(severity="WARNING", check="mcp")]
                self.assertEqual(("INCONCLUSIVE", 1), (result.result, result.exit_code))

    def test_only_the_scheme_passes_a_repository_whose_files_show_no_runtime(self) -> None:
        for authority, expected in (
            ("conforming", "COMPLIANT"),
            ("ambiguous", "INCONCLUSIVE"),
            ("unconfigured", "INCONCLUSIVE"),
        ):
            with self.subTest(authority=authority):
                result = audit.AuditResult(authority=authority, scope_status="no-declared-scope")
                self.assertEqual(expected, result.result)
        for scope in ("file-derived", "independently-derived", "manifest-declared-only"):
            with self.subTest(scope=scope):
                self.assertEqual("COMPLIANT", audit.AuditResult(authority="ambiguous", scope_status=scope).result)


# ---------------------------------------------------------------------------
# Layouts outside the generator scheme
# ---------------------------------------------------------------------------

# A Claude Code settings file and a Codex hooks file whose one hook names an event neither runtime's hooks page lists.
UNKNOWN_HOOK_EVENT = '{"hooks": {"NoSuchEvent": [{"hooks": [{"type": "command", "command": "true", "timeout": 5}]}]}}\n'
AGENTS_TEXT = "# Instructions\n\nRun the tests before a pull request.\n"


# What a surface's effective sources add beside a root AGENTS.md that only redirects to a CLAUDE.md that is not there.
REDIRECT_TO_NOTHING = " — AGENTS.md redirects to CLAUDE.md, which is missing, so it adds none"


CODEX_FALLBACK = "project_doc_fallback_filenames"
CODEX_NESTED = "only a session started in or below the folder of a nested file loads that file"


def _nested_expected(at_root: str, severity: str, named: list[str | None]) -> set[tuple[str, str | None, str]]:
    """The severity, path, and message for Codex, Copilot CLI, and the cloud agent, where the finding names the nested
    files in `named`, one listing for each, or None for no nested source."""
    codex, cli, cloud = named
    applies = "nested files apply only to work in their part of the repository"
    redirect = "AGENTS.md redirects to CLAUDE.md, which is missing"
    if at_root == "nothing":
        no_file = "Codex: no AGENTS.override.md, AGENTS.md, or CLAUDE.md"
        codex_says = f"{CODEX_NESTED}: {codex}" if codex else "no instructions available"
        copilot = "{}: no instruction sources at the root — " + applies + ": {}"
        return {
            (severity, None, f"{no_file} at the root — {codex_says}"),
            ("INFO", None, copilot.format("Copilot CLI/app", cli))
            if cli
            else (severity, None, "Copilot CLI/app: no instruction sources available"),
            ("INFO", None, copilot.format("Cloud agent", cloud))
            if cloud
            else (
                severity,
                None,
                "Cloud agent: no AGENTS.md, CLAUDE.md, GEMINI.md, or Copilot instructions at the root — no "
                "instructions available",
            ),
        }
    gemini = at_root == "redirect and GEMINI.md"
    unknown = ", and GitHub's pages do not say whether it or the GEMINI.md beside it is read" if gemini else ""
    all_loaded = f"the redirect {'may be' if gemini else 'is'} all Cloud agent loads"
    codex_tail = f"{CODEX_NESTED}: {codex}" if codex else "the redirect is all Codex loads"
    cli_tail = f"{applies}: {cli}" if cli else "the redirect is all Copilot CLI/app loads"
    return {
        (severity, "AGENTS.md", f"Codex: {redirect} — {codex_tail}"),
        ("INFO", None, f"Copilot CLI/app: effective sources: GEMINI.md — {redirect}, so it adds none")
        if gemini
        else (severity, "AGENTS.md", f"Copilot CLI/app: {redirect} — {cli_tail}"),
        (severity, "AGENTS.md", f"Cloud agent: {redirect}{unknown} — {f'{applies}: {cloud}' if cloud else all_loaded}"),
    }


class LayoutsOutsideTheSchemeTests(unittest.TestCase):
    """The generator scheme's classification selects only the scheme's own checks: every agent-support check runs on
    any repository with configuration to read, whatever its layout."""

    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def _audit(self, files: dict[str, str | bytes]) -> audit.AuditResult:
        _write_fixture(self.root, files)
        return audit.audit(self.root)

    @staticmethod
    def _checks(result: audit.AuditResult, severity: str) -> list[str]:
        return sorted(f.check for f in result.findings if f.severity == severity)

    def test_an_agents_md_only_repository_gets_the_support_checks_and_a_definite_result(self) -> None:
        result = self._audit({"AGENTS.md": AGENTS_TEXT})
        self.assertEqual("unconfigured", result.authority)
        _assert_scope_status(self, result, "file-derived")
        self.assertIn(
            ("INFO", "layering", "AGENTS.md", "Codex: effective root source: AGENTS.md"),
            [(f.severity, f.check, f.path, f.message) for f in result.findings],
        )
        self.assertEqual(([], []), (self._checks(result, "ERROR"), self._checks(result, "WARNING")))
        self.assertEqual((0, "COMPLIANT"), (result.exit_code, result.result))

    def test_an_agents_md_or_claude_md_alone_shows_codex_and_not_copilot_outside_the_scheme(self) -> None:
        # The maintainer's decision: outside the generator scheme only a file of Copilot's own starts the Copilot
        # CLI/app checks, which on an AGENTS.md or a CLAUDE.md alone would mostly repeat Codex's findings on it.
        cases: tuple[tuple[dict[str, str | bytes], str], ...] = (
            ({"AGENTS.md": AGENTS_TEXT}, "Codex: effective root source: AGENTS.md"),
            ({"CLAUDE.md": AGENTS_TEXT}, "Codex: loads none of CLAUDE.md's instructions"),
        )
        for files, codex in cases:
            with self.subTest(files=files), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                _write_fixture(root, files)
                result = audit.audit(root)
                layering = [f.message for f in result.findings if f.check == "layering"]
                self.assertTrue(any(message.startswith(codex) for message in layering), layering)
                self.assertEqual([], [message for message in layering if "Copilot" in message])

    def test_the_scope_finding_outside_the_scheme_names_only_what_the_layering_checks_cover(self) -> None:
        # Outside the scheme a .github folder of workflows shows no Copilot surface, so the scope finding names the
        # runtimes the layering checks cover and no Copilot surface they skip.
        _write_fixture(self.root, {"AGENTS.md": AGENTS_TEXT, ".github/workflows/ci.yml": "on: push\n"})
        result = audit.audit(self.root)
        scope = [f.message for f in result.findings if f.check == "scope" and f.path is None]
        self.assertEqual(("unconfigured", "file-derived"), (result.authority, result.scope_status))
        self.assertEqual(1, len(scope), scope)
        self.assertTrue(scope[0].endswith("what the repository's files show it serves: runtimes claude, codex"), scope)

    def test_the_cloud_agents_effective_root_source_is_a_layering_finding(self) -> None:
        _write_fixture(
            self.root,
            {"AGENTS.md": AGENTS_TEXT, ".github/workflows/copilot-setup-steps.yml": "on: workflow_dispatch\n"},
        )
        self.assertIn(
            audit.Finding("INFO", "layering", "AGENTS.md", message="Cloud agent: effective root source: AGENTS.md"),
            audit.audit(self.root).findings,
        )

    def test_an_agents_md_only_repository_has_its_codex_hooks_checked(self) -> None:
        result = self._audit({"AGENTS.md": AGENTS_TEXT, ".codex/hooks.json": UNKNOWN_HOOK_EVENT})
        self.assertEqual(["codex-hook"], self._checks(result, "ERROR"))
        self.assertEqual((1, "ERRORS"), (result.exit_code, result.result))

    def test_a_claude_md_only_repository_gets_a_definite_result_and_no_house_rule_warning(self) -> None:
        # Its CLAUDE.md states no validation rule, which the behavioral check, a rule of the generator scheme's own
        # repository, would warn about: outside the scheme it does not run.
        result = self._audit({"CLAUDE.md": "# Instructions\n\nBe brief.\n"})
        self.assertEqual("ambiguous", result.authority)
        _assert_scope_status(self, result, "file-derived")
        self.assertNotIn("behavioral", [f.check for f in result.findings])
        self.assertEqual(([], []), (self._checks(result, "ERROR"), self._checks(result, "WARNING")))
        self.assertEqual((0, "COMPLIANT"), (result.exit_code, result.result))

    def test_a_claude_md_only_repository_is_told_codex_loads_none_of_it_and_its_result_is_unchanged(self) -> None:
        # The maintainer's decision: a fact about what Codex loads, an INFO that changes no result, and only where no
        # file shows Codex, whose root selection otherwise reports it, a .codex/config.toml naming CLAUDE.md among them.
        note = (
            "INFO",
            "layering",
            "CLAUDE.md",
            "Codex: loads none of CLAUDE.md's instructions — it reads AGENTS.override.md or AGENTS.md, and CLAUDE.md"
            " only where .codex/config.toml names it in project_doc_fallback_filenames, and the root has none of them",
        )
        result = self._audit({"CLAUDE.md": AGENTS_TEXT})
        self.assertIn(note, [(f.severity, f.check, f.path, f.message) for f in result.findings])
        self.assertEqual((0, "COMPLIANT"), (result.exit_code, result.result))
        # The decision names the root CLAUDE.md, the one a Codex setting can load: a .claude/CLAUDE.md alone draws no
        # note (check 7 of references/audit-policy.md).
        with tempfile.TemporaryDirectory() as folder:
            dot_claude = Path(folder)
            _write_fixture(dot_claude, {".claude/CLAUDE.md": AGENTS_TEXT})
            alone = audit.audit(dot_claude)
            self.assertEqual([], [f.message for f in alone.findings if f.message.startswith("Codex: loads none")])
            self.assertEqual((0, "COMPLIANT"), (alone.exit_code, alone.result))
        named = self._audit({".codex/config.toml": 'project_doc_fallback_filenames = ["CLAUDE.md"]\n'})
        self.assertNotIn(note[3], [f.message for f in named.findings])
        self.assertIn(
            "Codex: no AGENTS.md at the root, CLAUDE.md loaded as a project_doc_fallback_filenames entry in "
            ".codex/config.toml",
            [f.message for f in named.findings],
        )
        self.assertNotIn(note[3], [f.message for f in audit.check_instruction_layering(self.root, {}, scheme=True)])

    def test_a_claude_md_only_repository_has_its_claude_code_settings_checked(self) -> None:
        result = self._audit({"CLAUDE.md": AGENTS_TEXT, ".claude/settings.json": UNKNOWN_HOOK_EVENT})
        self.assertEqual(["claude-hook"], self._checks(result, "ERROR"))
        self.assertEqual((1, "ERRORS"), (result.exit_code, result.result))

    def test_a_repository_with_only_copilot_instruction_files_gets_copilot_layering_and_agent_rules(self) -> None:
        files: dict[str, str | bytes] = {
            ".github/copilot-instructions.md": AGENTS_TEXT,
            ".github/instructions/python.instructions.md": '---\napplyTo: "**/*.py"\n---\nUse type hints.\n',
        }
        result = self._audit(files)
        self.assertEqual("unconfigured", result.authority)
        self.assertIn(
            "Copilot CLI/app: effective sources: .github/copilot-instructions.md, .github/instructions",
            [f.message for f in result.findings if f.check == "layering"],
        )
        self.assertEqual([], self._checks(result, "ERROR"))
        self.assertEqual((0, "COMPLIANT"), (result.exit_code, result.result))
        _write_fixture(self.root, {".github/agents/reviewer.md": "---\nname: reviewer\n---\nReview.\n"})
        result = audit.audit(self.root)
        self.assertIn("copilot-agent", self._checks(result, "ERROR"))
        self.assertEqual("ERRORS", result.result)

    def test_skills_kept_only_under_agents_skills_get_their_runtime_rules_and_no_orphan_warning(self) -> None:
        # The orphan check reads an .agents/skills skill as a shim of the scheme's .claude/skills skill; outside the
        # scheme, .agents/skills is where Codex reads a skill, so only the runtimes' own rules hold it.
        result = self._audit(
            {
                "AGENTS.md": AGENTS_TEXT,
                ".agents/skills/demo/SKILL.md": "---\nname: other\ndescription: A demo skill.\n---\nDo it.\n",
            }
        )
        self.assertNotIn("orphan", [f.check for f in result.findings])
        self.assertEqual(["codex-skill"], self._checks(result, "ERROR"))
        self.assertEqual("ERRORS", result.result)

    def test_a_nested_override_is_reported_in_an_agents_md_only_repository(self) -> None:
        result = self._audit({"AGENTS.md": AGENTS_TEXT, "pkg/AGENTS.override.md": "# Package\n"})
        self.assertIn(
            ("WARNING", "layering", "pkg/AGENTS.override.md"),
            [(f.severity, f.check, f.path) for f in result.findings],
        )
        self.assertEqual("COMPLIANT", result.result)

    def test_mcp_configuration_is_checked_outside_the_scheme(self) -> None:
        result = self._audit(
            {"CLAUDE.md": AGENTS_TEXT, ".mcp.json": '{"mcpServers": {"remote": {"url": "https://example.invalid"}}}\n'}
        )
        self.assertEqual(["mcp"], self._checks(result, "ERROR"))
        self.assertEqual("ERRORS", result.result)

    def test_a_repository_outside_the_scheme_takes_its_scope_from_its_files(self) -> None:
        # Neither a manifest the authority check does not accept nor a lone generator's TARGET_ values may narrow the
        # scope: they are the scheme's declarations, and the scheme is not the authority here.
        generator = '"""Reads CLAUDE.md."""\nTARGET_RUNTIMES = []\nTARGET_SURFACES = []\nTARGET_FEATURES = []\n'
        for name, files in (
            ("malformed manifest", {".github/ai-config-manifest.json": "{"}),
            ("lone generator", {"scripts/ai_config.py": generator}),
        ):
            with self.subTest(name=name):
                with tempfile.TemporaryDirectory() as folder:
                    root = Path(folder)
                    _write_fixture(root, {"AGENTS.md": AGENTS_TEXT, **files})
                    result = audit.audit(root)
                self.assertEqual("ambiguous" if "generator" in name else "unconfigured", result.authority)
                _assert_scope_status(self, result, "file-derived")
                self.assertIn(
                    "Codex: effective root source: AGENTS.md",
                    [f.message for f in result.findings if f.check == "layering"],
                )

    def test_an_alternative_authority_gets_the_support_checks(self) -> None:
        result = self._audit(
            {
                ".github/ai-config-manifest.json": json.dumps(
                    {"generatedBy": "gen.py", "canonicalSource": "AGENTS.md"}
                ),
                "AGENTS.md": AGENTS_TEXT,
                ".claude/settings.json": UNKNOWN_HOOK_EVENT,
            }
        )
        self.assertEqual("alternative", result.authority)
        _assert_scope_status(self, result, "file-derived")
        self.assertEqual(["claude-hook"], self._checks(result, "ERROR"))
        self.assertEqual("ERRORS", result.result)

    def test_an_alternative_manifest_is_never_read_as_the_schemes(self) -> None:
        # classify_authority returns an alternative manifest unvalidated; a check that read its mcp_servers as the
        # scheme's would fail on a value that is no list.
        result = self._audit(
            {
                ".github/ai-config-manifest.json": json.dumps(
                    {
                        "generatedBy": "gen.py",
                        "canonicalSource": "AGENTS.md",
                        "mcp_servers": "x",
                        "runtimes": "codex",
                        "surfaces": 1,
                        "artifacts": "AGENTS.md",
                    }
                ),
                "AGENTS.md": AGENTS_TEXT,
            }
        )
        self.assertEqual(("alternative", "INCONCLUSIVE"), (result.authority, result.result))
        self.assertEqual([], self._checks(result, "ERROR"))

    def test_codex_findings_that_presume_a_claude_md_fire_only_where_one_is(self) -> None:
        fallback = 'project_doc_fallback_filenames = ["GUIDE.md"]\n'
        for files, name, with_claude in (
            ({"AGENTS.md": AGENTS_TEXT}, "AGENTS.md", ("WARNING", "Codex: non-redirecting AGENTS.md")),
            (
                {"AGENTS.override.md": AGENTS_TEXT},
                "AGENTS.override.md",
                ("INFO", "Codex: effective root source: AGENTS.override.md, which Codex loads in place of CLAUDE.md"),
            ),
            (
                {".codex/config.toml": fallback, "GUIDE.md": AGENTS_TEXT},
                "GUIDE.md",
                ("WARNING", "Codex: no AGENTS.md at the root, GUIDE.md loaded as a"),
            ),
        ):
            for claude in (False, True):
                with self.subTest(name=name, claude=claude), tempfile.TemporaryDirectory() as folder:
                    root = Path(folder)
                    _write_fixture(root, {**files, **({"CLAUDE.md": AGENTS_TEXT} if claude else {})})
                    codex = [
                        (f.severity, f.path, f.message)
                        for f in audit.audit(root).findings
                        if f.check == "layering" and (f.message.startswith(("Codex", "AGENTS.override")))
                    ]
                    if claude:
                        self.assertEqual(1, len(codex), codex)
                        self.assertEqual(with_claude[0], codex[0][0])
                        self.assertTrue(codex[0][2].startswith(with_claude[1]), codex)
                    else:
                        self.assertEqual([("INFO", name, f"Codex: effective root source: {name}")], codex)

    def test_provenance_and_its_limitation_note_keep_to_the_scheme(self) -> None:
        # A marker-bearing projection the manifest does not own is the generator scheme's fact, as an orphan is.
        skill = f"---\nname: demo\ndescription: A demo.\n---\n<!-- {OWNERSHIP} -->\nDo it.\n"
        agent = f"---\ndescription: Reviews.\n---\n<!-- {OWNERSHIP} -->\nReview.\n"
        projections = {".github/skills/demo/SKILL.md": skill, ".github/agents/reviewer.md": agent}
        note = "Generated Copilot projection is provenance-checked only, not reconstructed"
        result = self._audit({"CLAUDE.md": AGENTS_TEXT, **projections})
        self.assertEqual("ambiguous", result.authority)
        self.assertEqual([], [f for f in result.findings if f.check == "provenance" or f.message == note])
        _write_fixture(self.root, {"CLAUDE.md": AGENTS_TEXT + "\n## Maintaining AI Agent Config\n\nBy hand.\n"})
        result = audit.audit(self.root)
        self.assertEqual("conforming", result.authority)
        for path in projections:
            with self.subTest(path=path):
                self.assertIn(
                    ("ERROR", "provenance"), [(f.severity, f.check) for f in result.findings if f.path == path]
                )
                self.assertIn(("INFO", note), [(f.severity, f.message) for f in result.findings if f.path == path])

    def test_a_repository_whose_files_show_no_runtime_is_inconclusive_outside_the_scheme(self) -> None:
        # Only nested instruction files, or only a link that leads out: the inventory finds something, but no file
        # shows a runtime or surface, so no target-specific check ran and the result is never COMPLIANT.
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)

        def nested_only(root: Path) -> None:
            _write_fixture(root, {"pkg/AGENTS.md": AGENTS_TEXT})

        def link_out_only(root: Path) -> None:
            _link_directory(Path(outside.name), root / "shared")

        preparations: tuple[tuple[str, Callable[[Path], None]], ...] = (
            ("nested only", nested_only),
            ("link out only", link_out_only),
        )
        for name, prepare in preparations:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                prepare(root)
                result = audit.audit(root)
                self.assertTrue(any(f.check == "inventory" for f in result.findings), result.findings)
                _assert_scope_status(self, result, "no-declared-scope")
                self.assertEqual((1, "INCONCLUSIVE"), (result.exit_code, result.result))

    # The maintainer's decision: outside the generator scheme a .github folder alone shows no Copilot
    # surface, code review is out of scope, and a runtime or surface with no instruction source is a WARNING.

    def test_a_github_folder_holding_only_workflows_shows_no_copilot_surface_outside_the_scheme(self) -> None:
        for instructions in ("AGENTS.md", "CLAUDE.md"):
            with self.subTest(instructions=instructions), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                _write_fixture(root, {instructions: AGENTS_TEXT, ".github/workflows/ci.yml": "on: push\n"})
                result = audit.audit(root)
                self.assertNotEqual("conforming", result.authority)
                self.assertEqual([], [f.message for f in result.findings if "Copilot" in f.message])
                self.assertEqual([], [f.message for f in result.findings if "Code review" in f.message])
                self.assertEqual("COMPLIANT", result.result)

    def test_code_review_is_checked_only_inside_the_scheme(self) -> None:
        files: dict[str, str | bytes] = {"CLAUDE.md": AGENTS_TEXT, ".github/copilot-instructions.md": AGENTS_TEXT}
        result = self._audit(files)
        self.assertEqual("ambiguous", result.authority)
        self.assertEqual([], [f for f in result.findings if f.message.startswith(("Code review", "Code-review"))])
        self.assertNotIn("trust-boundary", [f.check for f in result.findings])
        _write_fixture(self.root, {"CLAUDE.md": AGENTS_TEXT + "\n## Maintaining AI Agent Config\n\nBy hand.\n"})
        result = audit.audit(self.root)
        self.assertEqual("conforming", result.authority)
        self.assertIn(
            "Code review: effective sources: CLAUDE.md, .github/copilot-instructions.md",
            [f.message for f in result.findings],
        )

    def test_each_file_of_copilot_s_own_shows_its_cli_outside_the_scheme(self) -> None:
        for rel, content in (
            (".github/copilot-instructions.md", AGENTS_TEXT),
            (".github/mcp.json", '{"mcpServers": {}}\n'),
            (".github/workflows/copilot-setup-steps.yml", "on: workflow_dispatch\n"),
            (".github/agents/reviewer.agent.md", "---\ndescription: Reviews.\n---\nReview.\n"),
            (".github/skills/demo/SKILL.md", "---\nname: demo\ndescription: A demo.\n---\nDo it.\n"),
            (".github/instructions/python.instructions.md", '---\napplyTo: "**/*.py"\n---\nUse type hints.\n'),
            # The project configuration Copilot CLI's pages say it loads besides.
            (".github/hooks/a.json", '{"version": 1, "hooks": {}}\n'),
            (".github/copilot/settings.json", "{}\n"),
            (".copilot/skills/demo/SKILL.md", "---\nname: demo\ndescription: A demo.\n---\nDo it.\n"),
            (".copilot/mcp-config.json", '{"mcpServers": {}}\n'),
            (".github/lsp.json", '{"lspServers": {}}\n'),
            (".github/extensions/e/extension.mjs", "export {};\n"),
        ):
            with self.subTest(rel=rel), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                _write_fixture(root, {rel: content, ".github/workflows/ci.yml": "on: push\n"})
                self.assertTrue(audit.configures_copilot(root))
                self.assertIn("copilot_cli", audit.derive_file_scope(root, scheme=False)["surfaces"])
                self.assertNotIn("code_review", audit.derive_file_scope(root, scheme=False)["surfaces"])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            _write_fixture(root, {".github/workflows/ci.yml": "on: push\n", ".github/instructions/notes.md": "x\n"})
            self.assertFalse(audit.configures_copilot(root))
            # A git hook kept in .github/hooks is no hook file of Copilot's, and a personal settings file, inventoried
            # as CLAUDE.local.md is, shows no Copilot surface on its own, as CLAUDE.local.md shows no Claude Code.
            for rel in (
                ".github/hooks/pre-commit",
                ".github/copilot/settings.local.json",
                ".claude/settings.local.json",
            ):
                with self.subTest(rel=rel):
                    _write_fixture(root, {rel: "{}\n"})
                    self.assertFalse(audit.configures_copilot(root))
                    (root / rel).unlink()
            self.assertEqual({}, audit.derive_file_scope(root, scheme=False))
            self.assertEqual(
                {"runtimes": [], "surfaces": ["copilot_cli", "code_review"]}, audit.derive_file_scope(root)
            )

    def test_a_repository_configuring_copilot_cli_only_by_its_other_project_files_is_audited_for_it(self) -> None:
        # Each of these is project configuration Copilot CLI's pages say it loads, and none is one the generator
        # scheme signals, so the authority stays unconfigured; the scope the files show is Copilot CLI's, where the
        # audit had found nothing to check.
        hook = '{"version": 1, "hooks": {"preToolUse": [{"type": "command", "bash": "./check.sh"}]}}\n'
        result = self._audit(
            {
                ".github/hooks/a.json": hook,
                ".github/copilot/settings.json": "{}\n",
                ".copilot/skills/x/SKILL.md": "---\nname: x\ndescription: A demo.\n---\nDo it.\n",
                ".github/lsp.json": '{"lspServers": {}}\n',
                ".github/extensions/e/extension.mjs": "export {};\n",
                "README.md": "# Demo\n",
            }
        )
        self.assertEqual("unconfigured", result.authority)
        _assert_scope_status(self, result, "file-derived")
        self.assertEqual(
            {"runtimes": [], "surfaces": ["copilot_cli"]}, audit.derive_file_scope(self.root, scheme=False)
        )
        self.assertEqual(
            [
                ".github/lsp.json",
                ".github/copilot/settings.json",
                ".copilot/skills",
                ".github/hooks",
                ".github/extensions",
            ],
            [f.path for f in result.findings if f.check == "inventory" and f.severity == "INFO"],
        )

    def test_a_runtime_with_no_instruction_source_is_a_warning_outside_the_scheme(self) -> None:
        skill = "---\nname: demo\ndescription: A demo skill.\n---\nDo it.\n"
        result = self._audit({".agents/skills/demo/SKILL.md": skill})
        self.assertEqual("unconfigured", result.authority)
        self.assertIn(
            (
                "WARNING",
                "Codex: no AGENTS.override.md, AGENTS.md, or CLAUDE.md at the root — no instructions available",
            ),
            [(f.severity, f.message) for f in result.findings if f.check == "layering"],
        )
        self.assertEqual([], self._checks(result, "ERROR"))
        self.assertEqual("COMPLIANT", result.result)

    def test_nested_files_alone_are_named_with_where_they_apply(self) -> None:
        # Each row: what the nested files hold, and the ones the finding names for Codex, Copilot CLI, and the cloud
        # agent. Each is tried with no root file, with a root redirect to nothing, and with a GEMINI.md beside that.
        text, blank, redirect = AGENTS_TEXT, " \n\t\n", REDIRECTING_AGENTS
        agents, override, claude = "api/AGENTS.md", "api/AGENTS.override.md", "api/CLAUDE.md"
        config, deep = ".codex/config.toml", "api/v1/AGENTS.md"
        both, quoted = f"{agents}, web/AGENTS.md", f'"a, b/AGENTS.md", {agents}'
        many = [f"p{number}/AGENTS.md" for number in range(7)]
        first = ", ".join(many[:5]) + ", and 2 more"
        rows: list[tuple[dict[str, str | bytes], str | None, str | None, str | None]] = [
            ({agents: text, "web/AGENTS.md": text}, both, both, both),
            ({"a, b/AGENTS.md": text, agents: text}, quoted, quoted, quoted),
            ({override: text, agents: text}, override, agents, agents),
            ({override: text}, override, None, None),
            ({claude: text}, None, claude, None),
            ({"api/GEMINI.md": text}, None, "api/GEMINI.md", None),
            ({"api/.github/copilot-instructions.md": text}, None, "api/.github/copilot-instructions.md", None),
            ({"api/copilot-instructions.md": text}, None, None, None),
            ({"node_modules/api/AGENTS.md": text}, None, None, None),
            ({}, None, None, None),
            (dict.fromkeys(many, text), first, first, first),
            # The names .codex/config.toml gives Codex, after its own two in each folder.
            ({config: f'{CODEX_FALLBACK} = ["TEAM.md"]\n', "api/TEAM.md": text}, "api/TEAM.md", None, None),
            ({config: f'{CODEX_FALLBACK} = ["CLAUDE.md"]\n', claude: text}, claude, claude, None),
            ({config: f'{CODEX_FALLBACK} = ["TEAM.md"]\n', "api/TEAM.md": text, agents: text}, agents, agents, agents),
            ({config: f'{CODEX_FALLBACK} = ["TEAM.md"]\n', "api/TEAM.md": blank}, None, None, None),
            # Whitespace gives no instructions, and Codex tries no other name after it.
            ({agents: blank}, None, None, None),
            ({claude: blank}, None, None, None),
            ({override: blank, agents: text}, None, agents, agents),
            # A redirect is a source only while the CLAUDE.md it names is beside it or in a folder above.
            ({agents: redirect}, None, None, None),
            ({agents: redirect, "web/CLAUDE.md": text}, None, "web/CLAUDE.md", None),
            ({agents: redirect, claude: text}, agents, f"{agents}, {claude}", agents),
            ({agents: redirect, "api/.claude/CLAUDE.md": text}, agents, f"api/.claude/CLAUDE.md, {agents}", agents),
            ({deep: redirect, claude: text}, deep, f"{claude}, {deep}", deep),
            # As at the root, a file the audit cannot decode counts as one that holds text.
            ({agents: b"\xff\xfe"}, agents, agents, agents),
        ]
        for files, *named in rows:
            for at_root in ("nothing", "redirect", "redirect and GEMINI.md"):
                for scheme, severity in ((False, "WARNING"), (True, "ERROR")):
                    with self.subTest(files=files, at_root=at_root, scheme=scheme):
                        self._assert_nested_named(files, at_root, scheme, _nested_expected(at_root, severity, named))

    def _assert_nested_named(
        self, files: dict[str, str | bytes], at_root: str, scheme: bool, expected: set[tuple[str, str | None, str]]
    ) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            _write_fixture(root, files)
            if at_root != "nothing":
                _write_fixture(root, {"AGENTS.md": REDIRECTING_AGENTS})
            if at_root == "redirect and GEMINI.md":
                _write_fixture(root, {"GEMINI.md": AGENTS_TEXT})
            scope = {"runtimes": ["codex"], "surfaces": ["copilot_cli", "cloud_agent"]}
            found = audit.check_instruction_layering(root, scope, scheme=scheme)
        agents = ("Codex:", "Copilot CLI/app:", "Cloud agent:")
        self.assertEqual(expected, {(f.severity, f.path, f.message) for f in found if f.message.startswith(agents)})

    # A repository whose files show Copilot CLI and hold no instruction source at the root.
    COPILOT_AGENT: ClassVar[dict[str, str | bytes]] = {
        ".github/agents/helper.md": "---\nname: helper\ndescription: Helps with the tests.\n---\n\nHelp.\n"
    }

    def _unread(self, files: dict[str, str | bytes], denied: str | None = None) -> tuple[str, list[str | None]]:
        """The audit's result over `files`, and each path the inventory says it could not read, with `denied`, a file
        of them, refusing every open."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            _write_fixture(root, files)
            with open_denied(root / denied) if denied else contextlib.nullcontext():
                result = audit.audit(root)
        return result.result, [
            f.path for f in result.findings if f.severity == "ERROR" and f.message.startswith(UNREAD)
        ]

    def test_a_nested_file_a_copilot_surface_reads_and_cannot_is_an_inventory_error(self) -> None:
        utf_16 = AGENTS_TEXT.encode("utf-16")
        for name in (
            "api/AGENTS.md",
            "api/CLAUDE.md",
            "api/GEMINI.md",
            "api/.claude/CLAUDE.md",
            "api/.github/copilot-instructions.md",
        ):
            with self.subTest(name=name, how="undecodable"):
                self.assertEqual(("ERRORS", [name]), self._unread({**self.COPILOT_AGENT, name: utf_16}))
            with self.subTest(name=name, how="denied"):
                files: dict[str, str | bytes] = {**self.COPILOT_AGENT, name: AGENTS_TEXT}
                self.assertEqual(("ERRORS", [name]), self._unread(files, denied=name))
            with self.subTest(name=name, how="readable"):
                self.assertEqual(("COMPLIANT", []), self._unread({**self.COPILOT_AGENT, name: AGENTS_TEXT}))

    def test_a_nested_file_read_in_place_of_a_root_file_that_gives_nothing_is_an_inventory_error_too(self) -> None:
        rows: tuple[tuple[dict[str, str | bytes], str], ...] = (
            ({**self.COPILOT_AGENT, "AGENTS.md": REDIRECTING_AGENTS}, "api/GEMINI.md"),
            ({"AGENTS.md": REDIRECTING_AGENTS}, "api/AGENTS.override.md"),
            ({"AGENTS.md": " \n"}, "api/AGENTS.override.md"),
        )
        for files, name in rows:
            with self.subTest(files=files, name=name):
                self.assertEqual(("ERRORS", [name]), self._unread({**files, name: AGENTS_TEXT}, denied=name))
                self.assertEqual(("COMPLIANT", []), self._unread({**files, name: AGENTS_TEXT}))

    def test_a_nested_file_no_check_reads_is_no_inventory_error(self) -> None:
        # Where the root has a source, or no file shows a Copilot surface, no check opens the nested file; nor does
        # one open a copilot-instructions.md outside a .github folder, which no surface reads.
        utf_16 = AGENTS_TEXT.encode("utf-16")
        rows: tuple[dict[str, str | bytes], ...] = (
            {**self.COPILOT_AGENT, "CLAUDE.md": AGENTS_TEXT, "api/CLAUDE.md": utf_16},
            {"CLAUDE.md": AGENTS_TEXT, "api/GEMINI.md": utf_16},
            {**self.COPILOT_AGENT, "api/AGENTS.md": AGENTS_TEXT, "docs/copilot-instructions.md": utf_16},
        )
        for files in rows:
            with self.subTest(files=files):
                self.assertEqual(("COMPLIANT", []), self._unread(files))
        # A root AGENTS.md that redirects to the project's CLAUDE.md is Codex's source, wherever that CLAUDE.md is.
        adapter: dict[str, str | bytes] = {
            "AGENTS.md": REDIRECTING_AGENTS,
            ".codex/config.toml": f'{CODEX_FALLBACK} = ["TEAM.md"]\n',
        }
        for claude_md in ("CLAUDE.md", ".claude/CLAUDE.md"):
            for name in ("api/AGENTS.override.md", "api/TEAM.md"):
                with self.subTest(claude_md=claude_md, name=name):
                    files = {**adapter, claude_md: AGENTS_TEXT, name: AGENTS_TEXT}
                    self.assertEqual(("COMPLIANT", []), self._unread(files, denied=name))

    def test_an_unreadable_file_in_another_case_is_reported_once_as_its_folder_spells_it(self) -> None:
        # Where a folder folds case, Codex opens agents.md by the name AGENTS.md; where it keeps case, the file is one
        # no runtime opens, so nothing reads it. Each row denies the name Codex opens as well as the one on disk.
        codex: dict[str, str | bytes] = {".codex/config.toml": f'{CODEX_FALLBACK} = ["TEAM.md"]\n'}
        rows: tuple[tuple[dict[str, str | bytes], str, str], ...] = (
            *(
                (codex, folder, name)
                for folder in ("", "api/")
                for name in ("AGENTS.md", "AGENTS.override.md", "TEAM.md")
            ),
            *((self.COPILOT_AGENT, "api/", name) for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md")),
        )
        for files, folder, name in rows:
            on_disk = folder + name.lower()
            with self.subTest(files=list(files), on_disk=on_disk), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary).resolve()
                _write_fixture(root, {**files, on_disk: AGENTS_TEXT})
                folds = opens_in_another_case(root)
                with open_denied(root / on_disk), open_denied(root / folder / name):
                    unread = [f for f in audit.audit(root).findings if f.message.startswith(UNREAD)]
                self.assertEqual([on_disk] if folds else [], [f.path for f in unread])
                self.assertEqual([], [f.message for f in unread if name in f.message])

    def test_the_cloud_agent_reports_a_nested_agents_md_it_cannot_read_only_where_its_finding_uses_it(self) -> None:
        nested = "api/AGENTS.md"
        for root_files, reported in (
            ({}, True),
            ({"AGENTS.md": REDIRECTING_AGENTS}, True),
            ({"AGENTS.md": REDIRECTING_AGENTS, "GEMINI.md": AGENTS_TEXT}, True),
            ({"AGENTS.md": REDIRECTING_AGENTS, "CLAUDE.md": AGENTS_TEXT}, False),
            ({"AGENTS.md": AGENTS_TEXT}, False),
            ({"CLAUDE.md": AGENTS_TEXT}, False),
            ({"GEMINI.md": AGENTS_TEXT}, False),
        ):
            with self.subTest(root_files=list(root_files)), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                _write_fixture(root, {**root_files, nested: AGENTS_TEXT.encode("utf-16")})
                found = audit.check_instruction_layering(root, {"surfaces": ["cloud_agent"]}, scheme=False)
                self.assertEqual(
                    [("inventory", nested)] if reported else [],
                    [(f.check, f.path) for f in found if f.severity == "ERROR"],
                )

    def test_a_file_codex_chooses_and_the_audit_cannot_read_is_an_inventory_error(self) -> None:
        fallback: dict[str, str | bytes] = {".codex/config.toml": f'{CODEX_FALLBACK} = ["TEAM.md"]\n'}
        for name, files in (
            ("AGENTS.override.md", {}),
            ("api/AGENTS.override.md", {".codex/config.toml": ""}),
            ("TEAM.md", fallback),
            ("api/TEAM.md", fallback),
            ("api/AGENTS.md", fallback),
        ):
            with self.subTest(name=name):
                self.assertEqual(("ERRORS", [name]), self._unread({**files, name: AGENTS_TEXT}, denied=name))
                self.assertEqual(("COMPLIANT", []), self._unread({**files, name: AGENTS_TEXT}))
        # Codex reads bytes, so no file is undecodable to it, and it opens no nested file where the root has a source.
        self.assertEqual(("COMPLIANT", []), self._unread({"AGENTS.override.md": AGENTS_TEXT.encode("utf-16")}))
        self.assertEqual(
            ("COMPLIANT", []),
            self._unread({**fallback, "AGENTS.md": AGENTS_TEXT, "api/TEAM.md": AGENTS_TEXT}, denied="api/TEAM.md"),
        )

    def test_an_empty_root_file_codex_skips_names_the_nested_files_too(self) -> None:
        skipped = "Codex: the root AGENTS.md is empty — Codex chooses it, skips it, and loads no root instructions"
        for files, tail in (
            ({"api/AGENTS.md": AGENTS_TEXT}, f"; {CODEX_NESTED}: api/AGENTS.md"),
            ({"api/AGENTS.md": " \n"}, ""),
        ):
            with self.subTest(files=files), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                _write_fixture(root, {"AGENTS.md": " \n", **files})
                found = audit.check_instruction_layering(root, {"runtimes": ["codex"]}, scheme=False)
                self.assertEqual(
                    [("WARNING", "AGENTS.md", skipped + tail)], [(f.severity, f.path, f.message) for f in found]
                )

    def test_a_nested_file_beside_a_root_one_changes_no_root_finding(self) -> None:
        scope = {"runtimes": ["codex"], "surfaces": ["copilot_cli", "cloud_agent"]}
        for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md", ".github/copilot-instructions.md"):
            for nested in ("api/AGENTS.md", "api/CLAUDE.md"):
                with self.subTest(name=name, nested=nested), tempfile.TemporaryDirectory() as folder:
                    root = Path(folder)
                    _write_fixture(root, {name: AGENTS_TEXT})
                    before = audit.check_instruction_layering(root, scope, scheme=False)
                    _write_fixture(root, {nested: AGENTS_TEXT})
                    after = audit.check_instruction_layering(root, scope, scheme=False)
                    if name != "AGENTS.md" and nested == "api/AGENTS.md":
                        # Codex reads no other of these at the root, so the nested file is all it can load.
                        before = [f for f in before if not f.message.startswith("Codex")]
                        after = [f for f in after if not f.message.startswith("Codex")]
                    self.assertEqual(before, after)

    def test_codex_names_the_nested_files_beside_a_root_claude_md_it_does_not_load(self) -> None:
        # Each row: what stands beside a root CLAUDE.md, and the nested files Codex loads for a session started there.
        rows: tuple[tuple[dict[str, str | bytes], str | None], ...] = (
            ({}, None),
            ({"api/AGENTS.md": AGENTS_TEXT}, "api/AGENTS.md"),
            (
                {"api/AGENTS.override.md": AGENTS_TEXT, "web/AGENTS.md": AGENTS_TEXT},
                "api/AGENTS.override.md, web/AGENTS.md",
            ),
            # It redirects to the root's CLAUDE.md, so it gives Codex instructions.
            ({"api/AGENTS.md": REDIRECTING_AGENTS}, "api/AGENTS.md"),
            ({"api/AGENTS.md": " \n"}, None),
            ({"api/CLAUDE.md": AGENTS_TEXT}, None),
        )
        none = (
            "INFO",
            "Codex: loads none of CLAUDE.md's instructions — it reads AGENTS.override.md or AGENTS.md, and CLAUDE.md "
            f"only where .codex/config.toml names it in {CODEX_FALLBACK}, and the root has none of them",
        )
        unnamed = (
            "WARNING",
            f"Codex: no AGENTS.md at the root, and .codex/config.toml does not name CLAUDE.md in {CODEX_FALLBACK} — "
            "Codex loads CLAUDE.md only when a user's own configuration names it",
        )
        for files, named in rows:
            for config, (severity, message) in (({}, none), ({".codex/config.toml": ""}, unnamed)):
                with self.subTest(files=files, config=config), tempfile.TemporaryDirectory() as folder:
                    _write_fixture(Path(folder), {"CLAUDE.md": AGENTS_TEXT, **config, **files})
                    found = audit.audit(Path(folder)).findings
                    self.assertEqual(
                        [(severity, f"{message}; {CODEX_NESTED}: {named}" if named else message)],
                        [(f.severity, f.message) for f in found if f.message.startswith("Codex:")],
                    )

    def test_a_nested_file_codex_loads_beside_a_root_claude_md_and_cannot_be_read_is_an_inventory_error(self) -> None:
        for config in ({}, {".codex/config.toml": ""}):
            files: dict[str, str | bytes] = {"CLAUDE.md": AGENTS_TEXT, **config, "api/AGENTS.override.md": AGENTS_TEXT}
            with self.subTest(config=config):
                self.assertEqual(
                    ("ERRORS", ["api/AGENTS.override.md"]), self._unread(files, denied="api/AGENTS.override.md")
                )

    # A message that says an instruction file is not there: one named after "no", a list of them called none, or absent.
    NO_FILE = re.compile(r"\bno (?:file\b|[A-Za-z./]*[A-Z]+[A-Za-z.]*\.md)|\bnone of them\b|\bis absent\b")

    def test_a_message_that_says_a_runtime_has_no_file_speaks_for_the_root_alone(self) -> None:
        # Every root layout by every nested file: a message that says an instruction file is not there is read of the
        # whole repository unless it says it speaks of the root, and a nested file of that name makes it false.
        config = ".codex/config.toml"
        roots: dict[str, dict[str, str | bytes]] = {
            "nothing": {},
            **{
                name: {name: AGENTS_TEXT}
                for name in ("CLAUDE.md", ".claude/CLAUDE.md", "AGENTS.md", "AGENTS.override.md", "GEMINI.md")
            },
            "Copilot's own": {".github/copilot-instructions.md": AGENTS_TEXT},
            "redirect": {"AGENTS.md": REDIRECTING_AGENTS},
            "blank": {"AGENTS.md": " \n"},
            "fallback": {config: f'{CODEX_FALLBACK} = ["CLAUDE.md"]\n', "CLAUDE.md": AGENTS_TEXT},
            "other fallback": {config: f'{CODEX_FALLBACK} = ["TEAM.md"]\n', "TEAM.md": AGENTS_TEXT},
            "no fallback": {config: "", "CLAUDE.md": AGENTS_TEXT},
        }
        names = ("AGENTS.md", "AGENTS.override.md", "CLAUDE.md", ".claude/CLAUDE.md", "GEMINI.md", "REVIEW.md")
        scope = {"runtimes": ["claude", "codex"], "surfaces": EVERY_SURFACE}
        said: set[str] = set()
        for (at_root, files), name, held in itertools.product(roots.items(), names, (AGENTS_TEXT, " \n")):
            with self.subTest(at_root=at_root, name=name, held=held), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                _write_fixture(root, {**files, f"api/{name}": held})
                found = [
                    *audit.audit(root).findings,
                    *audit.check_instruction_layering(root, scope, scheme=True),
                    *audit.check_instruction_layering(root, scope, scheme=False),
                ]
                claims = {
                    f.message for f in found if f.check in ("layering", "scope") and self.NO_FILE.search(f.message)
                }
                said |= claims
                self.assertEqual([], [message for message in sorted(claims) if " the root" not in message])
                if name in ("AGENTS.md", "AGENTS.override.md") and held.strip():
                    # Codex loads it in a session started there, so a message that Codex loads no root file names it.
                    unloaded = [text for text in claims if text.startswith("Codex:") and "loaded as a" not in text]
                    self.assertEqual([], [message for message in unloaded if f": api/{name}" not in message])
        # The corpus meets the claim of each runtime and surface that makes one.
        self.assertEqual(
            {"Claude Code reads AGENTS", "Cloud agent", "Code review", "Codex"},
            {re.split(r"[:.]", message)[0] for message in said if " root" in message},
        )

    def test_a_copilot_surface_with_no_instruction_source_is_a_warning_outside_the_scheme(self) -> None:
        result = self._audit({".github/workflows/copilot-setup-steps.yml": "on: workflow_dispatch\n"})
        self.assertEqual(
            [
                (
                    "WARNING",
                    "Cloud agent: no AGENTS.md, CLAUDE.md, GEMINI.md, or Copilot instructions at the root — no "
                    "instructions available",
                ),
                ("WARNING", "Copilot CLI/app: no instruction sources available"),
            ],
            sorted((f.severity, f.message) for f in result.findings if "no instruction" in f.message),
        )
        self.assertEqual([], self._checks(result, "ERROR"))

    def test_copilots_own_instruction_files_are_sources_of_the_cloud_agent(self) -> None:
        # GitHub's custom-instructions-support page has the cloud agent read them beside its agent instruction file, so
        # neither a repository without one nor an AGENTS.md redirecting to nothing leaves it without instructions.
        copilot: dict[str, str | bytes] = {".github/copilot-instructions.md": AGENTS_TEXT}
        path_specific: dict[str, str | bytes] = {
            ".github/instructions/a.instructions.md": "---\napplyTo: '**'\n---\nRules\n"
        }
        for files, names in (
            (copilot, ".github/copilot-instructions.md"),
            (path_specific, ".github/instructions"),
            ({**copilot, **path_specific}, ".github/copilot-instructions.md, .github/instructions"),
        ):
            for redirect in (False, True):
                for scheme in (False, True):
                    with (
                        self.subTest(names=names, redirect=redirect, scheme=scheme),
                        tempfile.TemporaryDirectory() as folder,
                    ):
                        root = Path(folder)
                        _write_fixture(root, {**files, **({"AGENTS.md": REDIRECTING_AGENTS} if redirect else {})})
                        found = audit.check_instruction_layering(root, {"surfaces": ["cloud_agent"]}, scheme=scheme)
                        self.assertEqual(
                            [
                                (
                                    "INFO",
                                    None,
                                    f"Cloud agent: effective sources: {names}{REDIRECT_TO_NOTHING * redirect}",
                                )
                            ],
                            [(f.severity, f.path, f.message) for f in found if f.message.startswith("Cloud agent")],
                        )

    def test_a_redirect_to_nothing_is_named_where_an_override_leaves_codex_silent_about_it(self) -> None:
        # Codex loads the override and never meets the redirect, so only the Copilot surfaces' findings can name it.
        result = self._audit(
            {
                "AGENTS.md": REDIRECTING_AGENTS,
                "AGENTS.override.md": AGENTS_TEXT,
                ".github/copilot-instructions.md": AGENTS_TEXT,
                ".github/workflows/copilot-setup-steps.yml": "on: workflow_dispatch\n",
            }
        )
        effective = f"effective sources: .github/copilot-instructions.md{REDIRECT_TO_NOTHING}"
        self.assertEqual(
            [f"Cloud agent: {effective}", f"Copilot CLI/app: {effective}"],
            sorted(f.message for f in result.findings if "redirect" in f.message),
        )

    def test_copilots_own_files_leave_the_cloud_agents_choice_of_agent_file_named(self) -> None:
        for name, message in (
            ("AGENTS.md", "Cloud agent: effective root source: AGENTS.md"),
            ("CLAUDE.md", "Cloud agent: no AGENTS.md at the root, CLAUDE.md selected directly"),
            ("GEMINI.md", "Cloud agent: no AGENTS.md or CLAUDE.md at the root, GEMINI.md selected as alternative"),
        ):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                _write_fixture(root, {name: AGENTS_TEXT, ".github/copilot-instructions.md": AGENTS_TEXT})
                found = audit.check_instruction_layering(root, {"surfaces": ["cloud_agent"]}, scheme=False)
                self.assertEqual([message], [f.message for f in found if f.message.startswith("Cloud agent")])

    def test_the_no_source_severity_is_an_error_only_inside_the_scheme(self) -> None:
        self.assertEqual(("ERROR", "WARNING"), (audit.no_source_severity(True), audit.no_source_severity(False)))
        for scheme, expected in ((True, "ERROR"), (False, "WARNING")):
            with self.subTest(scheme=scheme):
                found = audit.check_instruction_layering(
                    self.root,
                    {"runtimes": ["codex"], "surfaces": ["copilot_cli", "cloud_agent"]},
                    scheme=scheme,
                )
                self.assertEqual([expected] * 3, [f.severity for f in found if "no instruction" in f.message], found)

    def test_the_cloud_agent_names_agents_md_as_its_source_where_no_claude_md_is(self) -> None:
        setup = {".github/workflows/copilot-setup-steps.yml": "on: workflow_dispatch\n", "AGENTS.md": AGENTS_TEXT}
        for claude, expected in (
            (False, ("INFO", "AGENTS.md", "Cloud agent: effective root source: AGENTS.md")),
            (True, ("INFO", None, "Cloud agent: non-redirecting AGENTS.md — CLAUDE.md not loaded directly")),
        ):
            with self.subTest(claude=claude), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                _write_fixture(root, {**setup, **({"CLAUDE.md": AGENTS_TEXT} if claude else {})})
                result = audit.audit(root)
                self.assertEqual(
                    [expected],
                    [(f.severity, f.path, f.message) for f in result.findings if f.message.startswith("Cloud agent")],
                )

    def test_a_redirect_to_a_claude_md_that_is_not_there_leaves_the_agent_no_instructions(self) -> None:
        redirect = "Read and follow `CLAUDE.md` as the authoritative source.\n"
        files: dict[str, str | bytes] = {
            "AGENTS.md": redirect,
            ".github/workflows/copilot-setup-steps.yml": "on: workflow_dispatch\n",
        }
        # The setup steps show the cloud agent and Copilot CLI, whose combined sources hold nothing but the redirect.
        broken = [
            "Cloud agent: AGENTS.md redirects to CLAUDE.md, which is missing — the redirect is all Cloud agent loads",
            "Codex: AGENTS.md redirects to CLAUDE.md, which is missing — the redirect is all Codex loads",
            "Copilot CLI/app: AGENTS.md redirects to CLAUDE.md, which is missing — the redirect is all Copilot "
            "CLI/app loads",
        ]
        result = self._audit(files)
        self.assertEqual("unconfigured", result.authority)
        self.assertEqual(
            [("WARNING", "AGENTS.md", message) for message in broken],
            sorted((f.severity, f.path, f.message) for f in result.findings if "redirects to CLAUDE.md" in f.message),
        )
        self.assertEqual([], self._checks(result, "ERROR"))
        # Inside the scheme, where it declares what it serves, the same broken redirect is an ERROR.
        found = audit.check_instruction_layering(
            self.root, {"runtimes": ["codex"], "surfaces": ["copilot_cli", "cloud_agent"]}, scheme=True
        )
        self.assertEqual(
            [("ERROR", message) for message in broken],
            sorted((f.severity, f.message) for f in found if "redirects to CLAUDE.md" in f.message),
        )
        _write_fixture(self.root, {"CLAUDE.md": AGENTS_TEXT})
        result = audit.audit(self.root)
        self.assertEqual(
            [
                "Cloud agent: AGENTS.md adapter redirects to CLAUDE.md",
                "Codex: AGENTS.md adapter redirects to CLAUDE.md",
            ],
            sorted(f.message for f in result.findings if "redirects to CLAUDE.md" in f.message),
        )

    def test_the_cloud_agents_choice_between_a_redirect_to_nothing_and_a_gemini_md_is_unknown(self) -> None:
        self._audit({"AGENTS.md": REDIRECTING_AGENTS, "GEMINI.md": AGENTS_TEXT})
        for scheme, severity in ((False, "WARNING"), (True, "ERROR")):
            with self.subTest(scheme=scheme):
                found = audit.check_instruction_layering(self.root, {"surfaces": ["cloud_agent"]}, scheme=scheme)
                self.assertEqual(
                    [
                        (
                            severity,
                            "AGENTS.md",
                            "Cloud agent: AGENTS.md redirects to CLAUDE.md, which is missing, and GitHub's pages do "
                            "not say whether it or the GEMINI.md beside it is read — the redirect may be all Cloud "
                            "agent loads",
                        )
                    ],
                    [(f.severity, f.path, f.message) for f in found if f.message.startswith("Cloud agent")],
                )

    def test_an_override_beside_a_redirect_to_no_claude_md_leaves_the_result_definite(self) -> None:
        files: dict[str, str | bytes] = {"AGENTS.md": REDIRECTING_AGENTS, "AGENTS.override.md": AGENTS_TEXT}
        for claude, severity, result_line in ((False, "INFO", "COMPLIANT"), (True, "WARNING", "COMPLIANT")):
            with self.subTest(claude=claude), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                _write_fixture(root, {**files, **({"CLAUDE.md": AGENTS_TEXT} if claude else {})})
                result = audit.audit(root)
                self.assertNotEqual("conforming", result.authority)
                self.assertEqual(
                    [severity],
                    [f.severity for f in result.findings if f.path == "AGENTS.override.md" and f.check == "layering"],
                )
                self.assertEqual(result_line, result.result)

    def test_an_override_beside_the_project_claude_md_takes_the_maintainers_severity_by_the_scheme(self) -> None:
        # The maintainer's decision: inside the generator scheme an override masking the project CLAUDE.md is an
        # ERROR; outside it, a WARNING where a root AGENTS.md redirects to CLAUDE.md, since its author meant Codex to
        # follow it, and otherwise an INFO, since nothing there declares that Codex should read CLAUDE.md.
        maintaining = "\n## Maintaining AI Agent Config\n\nBy hand.\n"
        outside = {
            False: (
                "INFO",
                "Codex: effective root source: AGENTS.override.md, which Codex loads in place of CLAUDE.md",
                "COMPLIANT",
            ),
            True: (
                "WARNING",
                "AGENTS.override.md masks the AGENTS.md redirect to CLAUDE.md — Codex will not load CLAUDE.md through"
                " the redirect",
                "COMPLIANT",
            ),
        }
        inside = {
            False: (
                "ERROR",
                "AGENTS.override.md masks CLAUDE.md — Codex loads the root override instead of AGENTS.md or a fallback",
                "ERRORS",
            ),
            True: (
                "ERROR",
                "AGENTS.override.md masks the generated AGENTS.md adapter — Codex will not load CLAUDE.md through the "
                "adapter",
                "ERRORS",
            ),
        }
        for place in ("CLAUDE.md", ".claude/CLAUDE.md"):
            for redirect in (False, True):
                for scheme, expected in ((False, outside[redirect]), (True, inside[redirect])):
                    files: dict[str, str | bytes] = {
                        place: AGENTS_TEXT + (maintaining if scheme else ""),
                        "AGENTS.override.md": AGENTS_TEXT,
                        **({"AGENTS.md": REDIRECTING_AGENTS} if redirect else {}),
                    }
                    with (
                        self.subTest(place=place, redirect=redirect, scheme=scheme),
                        tempfile.TemporaryDirectory() as folder,
                    ):
                        root = Path(folder)
                        _write_fixture(root, files)
                        result = audit.audit(root)
                        self.assertEqual("conforming" if scheme else "ambiguous", result.authority)
                        self.assertEqual(
                            [expected[:2]],
                            [
                                (f.severity, f.message)
                                for f in result.findings
                                if f.path == "AGENTS.override.md" and f.check == "layering"
                            ],
                        )
                        self.assertEqual(expected[2], result.result)

    def test_an_empty_root_file_codex_chooses_is_a_missing_source_of_the_schemes_severity(self) -> None:
        # Codex chooses an empty root file and skips it, so it loads no root instructions: a missing source, an ERROR
        # inside the generator scheme and a WARNING outside it.
        message = "Codex: the root {} is empty — Codex chooses it, skips it, and loads no root instructions"
        for name in ("AGENTS.md", "AGENTS.override.md"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                _write_fixture(root, {name: " \n"})
                result = audit.audit(root)
                self.assertEqual(
                    [("WARNING", name, message.format(name))],
                    [(f.severity, f.path, f.message) for f in result.findings if f.message.startswith("Codex")],
                )
                self.assertEqual("COMPLIANT", result.result)
                inside = audit.check_instruction_layering(root, {"runtimes": ["codex"]}, scheme=True)
                self.assertEqual(
                    [("ERROR", message.format(name))],
                    [(f.severity, f.message) for f in inside if f.message.startswith("Codex")],
                )

    def test_copilot_cli_counts_a_redirect_to_a_missing_claude_md_as_no_source(self) -> None:
        # Copilot CLI and app combine their sources, so a redirect to a CLAUDE.md the repository does not hold adds
        # nothing: beside another source it is left out, and alone it is all they load.
        mcp = {".github/mcp.json": '{"mcpServers": {}}\n'}
        instructions = {".github/copilot-instructions.md": AGENTS_TEXT}
        alone = (
            "WARNING",
            "Copilot CLI/app: AGENTS.md redirects to CLAUDE.md, which is missing — the redirect is all Copilot CLI/app "
            "loads",
        )
        beside = (
            "INFO",
            f"Copilot CLI/app: effective sources: .github/copilot-instructions.md{REDIRECT_TO_NOTHING}",
        )
        held = ("INFO", "Copilot CLI/app: effective sources: CLAUDE.md, AGENTS.md")
        for extra, claude, expected in ((mcp, False, alone), (instructions, False, beside), (mcp, True, held)):
            with self.subTest(extra=extra, claude=claude), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                files: dict[str, str | bytes] = {"AGENTS.md": REDIRECTING_AGENTS, **extra}
                _write_fixture(root, {**files, **({"CLAUDE.md": AGENTS_TEXT} if claude else {})})
                result = audit.audit(root)
                self.assertEqual(
                    [expected],
                    [
                        (f.severity, f.message)
                        for f in result.findings
                        if f.message.startswith("Copilot CLI/app:") and "folder trust" not in f.message
                    ],
                )
                self.assertEqual("COMPLIANT", result.result)

    def test_a_conforming_override_over_the_adapter_keeps_the_missing_claude_md_an_error(self) -> None:
        # The scheme requires the CLAUDE.md its adapter redirects to. A generator and its parity workflow make the
        # repository conforming without one; with Copilot's own instructions code review has a source, so the
        # override's finding is the one ERROR that reports the missing CLAUDE.md.
        files: dict[str, str | bytes] = {
            ".github/scripts/ai_config.py": "SOURCE = 'CLAUDE.md'\n",
            ".github/workflows/parity.yml": "steps:\n  - run: python .github/scripts/ai_config.py --check\n",
            ".github/copilot-instructions.md": AGENTS_TEXT,
            "AGENTS.md": REDIRECTING_AGENTS,
            "AGENTS.override.md": AGENTS_TEXT,
        }
        result = self._audit(files)
        self.assertEqual("conforming", result.authority)
        self.assertEqual(
            [
                (
                    "AGENTS.override.md",
                    "AGENTS.override.md masks the generated AGENTS.md adapter, and the CLAUDE.md the adapter redirects "
                    "to is missing",
                )
            ],
            [(f.path, f.message) for f in result.findings if f.severity == "ERROR"],
        )
        self.assertEqual("ERRORS", result.result)

    def test_a_conforming_repository_without_a_claude_md_keeps_its_codex_and_cloud_agent_findings(self) -> None:
        # A generator and its parity workflow make a repository conforming without a CLAUDE.md. The scheme requires
        # one, so the findings that name it stand there as on main: the override masking it, a plain AGENTS.md leaving
        # it unloaded, and the cloud agent's non-redirecting AGENTS.md.
        scheme: dict[str, str | bytes] = {
            ".github/scripts/ai_config.py": "SOURCE = 'CLAUDE.md'\n",
            ".github/workflows/parity.yml": "steps:\n  - run: python .github/scripts/ai_config.py --check\n",
            ".github/workflows/copilot-setup-steps.yml": "on: workflow_dispatch\n",
        }
        cases: tuple[tuple[str, list[tuple[str, str]]], ...] = (
            (
                "AGENTS.override.md",
                [
                    (
                        "ERROR",
                        "AGENTS.override.md masks CLAUDE.md — Codex loads the root override instead of AGENTS.md or a "
                        "fallback",
                    ),
                    (
                        "ERROR",
                        "Cloud agent: no AGENTS.md, CLAUDE.md, GEMINI.md, or Copilot instructions at the root — no "
                        "instructions available",
                    ),
                ],
            ),
            (
                "AGENTS.md",
                [
                    ("INFO", "Cloud agent: non-redirecting AGENTS.md — CLAUDE.md not loaded directly"),
                    ("WARNING", "Codex: non-redirecting AGENTS.md — CLAUDE.md not loaded through adapter"),
                ],
            ),
        )
        for name, expected in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                _write_fixture(root, {**scheme, name: AGENTS_TEXT})
                result = audit.audit(root)
                self.assertEqual("conforming", result.authority)
                self.assertEqual(
                    sorted(expected),
                    sorted(
                        (f.severity, f.message)
                        for f in result.findings
                        if f.check == "layering" and f.message.startswith(("Codex", "Cloud agent", "AGENTS.override"))
                    ),
                )

    def test_a_redirect_to_a_missing_claude_md_is_no_root_adapter_for_a_nested_agents_md(self) -> None:
        # A nested AGENTS.md conflicts with a root adapter only while the CLAUDE.md it redirects to is there, for Codex
        # and the cloud agent alike, inside the generator scheme or outside it.
        nested = [
            "Nested AGENTS.md adds instructions alongside the root adapter in this subtree — review for conflicting or "
            "redundant guidance",
            "Nested AGENTS.md supersedes root adapter for cloud agent sessions in this subtree",
        ]
        for claude in (False, True):
            for scheme in (False, True):
                with self.subTest(claude=claude, scheme=scheme), tempfile.TemporaryDirectory() as folder:
                    root = Path(folder)
                    files: dict[str, str | bytes] = {"AGENTS.md": REDIRECTING_AGENTS, "sub/AGENTS.md": AGENTS_TEXT}
                    _write_fixture(root, {**files, **({"CLAUDE.md": AGENTS_TEXT} if claude else {})})
                    found = audit.check_instruction_layering(
                        root, {"runtimes": ["codex"], "surfaces": ["cloud_agent"]}, scheme=scheme
                    )
                    self.assertEqual(
                        sorted(nested) if claude else [],
                        sorted(f.message for f in found if f.path == "sub/AGENTS.md"),
                    )

    def test_a_conforming_override_masks_the_project_claude_md_wherever_it_is(self) -> None:
        # Claude Code reads the project CLAUDE.md at the root or at .claude/CLAUDE.md, so either is the CLAUDE.md an
        # override masks.
        maintained = AGENTS_TEXT + "\n## Maintaining AI Agent Config\n\nBy hand.\n"
        for claude in (True, False):
            with self.subTest(claude=claude), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                files: dict[str, str | bytes] = {".claude/CLAUDE.md": maintained, "AGENTS.override.md": AGENTS_TEXT}
                _write_fixture(root, {**files, **({"CLAUDE.md": AGENTS_TEXT} if claude else {})})
                result = audit.audit(root)
                self.assertEqual("conforming", result.authority)
                self.assertEqual(
                    ["ERROR"],
                    [f.severity for f in result.findings if f.path == "AGENTS.override.md" and f.check == "layering"],
                )

    def test_a_claude_md_under_dot_claude_is_the_project_claude_md_a_root_agents_md_stands_beside(self) -> None:
        # A .claude/CLAUDE.md alone keeps the findings a root CLAUDE.md draws: a redirect to it is the adapter, and a
        # plain AGENTS.md leaves it unloaded.
        maintained = AGENTS_TEXT + "\n## Maintaining AI Agent Config\n\nBy hand.\n"
        cases: tuple[tuple[str, str, str, tuple[str, str | None, str], str], ...] = (
            (
                "conforming",
                maintained,
                REDIRECTING_AGENTS,
                ("INFO", None, "Codex: AGENTS.md adapter redirects to CLAUDE.md"),
                "COMPLIANT",
            ),
            (
                "conforming",
                maintained,
                PLAIN_AGENTS,
                ("WARNING", None, "Codex: non-redirecting AGENTS.md — CLAUDE.md not loaded through adapter"),
                "COMPLIANT",
            ),
            (
                "ambiguous",
                AGENTS_TEXT,
                REDIRECTING_AGENTS,
                ("INFO", None, "Codex: AGENTS.md adapter redirects to CLAUDE.md"),
                "COMPLIANT",
            ),
        )
        for authority, claude, agents, codex, result_line in cases:
            with self.subTest(authority=authority, agents=agents), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                _write_fixture(root, {".claude/CLAUDE.md": claude, "AGENTS.md": agents})
                result = audit.audit(root)
                self.assertEqual(authority, result.authority)
                self.assertIn(
                    codex,
                    [(f.severity, f.path, f.message) for f in result.findings if f.message.startswith("Codex:")],
                )
                self.assertEqual(result_line, result.result)

    def test_a_repository_with_nothing_to_audit_runs_no_check_after_the_inventory(self) -> None:
        _write_fixture(self.root, {".github/workflows/ci.yml": "on: push\n", "README.md": "# Readme\n"})
        result = audit.audit(self.root)
        self.assertEqual(["authority"], [f.check for f in result.findings])
        _assert_scope_status(self, result, "not-applicable")
        self.assertEqual((1, "INCONCLUSIVE"), (result.exit_code, result.result))


# ---------------------------------------------------------------------------
# Command-line tests
# ---------------------------------------------------------------------------


class CommandLineTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "repo with spaces"
        self.root.mkdir()

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def _main(self, *arguments: str) -> tuple[int, list[str], str]:
        output, errors = io.StringIO(), io.StringIO()
        with (
            contextlib.redirect_stdout(output),
            contextlib.redirect_stderr(errors),
            mock.patch.object(sys, "argv", ["audit_ai_config.py", *arguments]),
        ):
            code = audit.main()
        return code, output.getvalue().splitlines(), errors.getvalue()

    def test_a_non_repository_fails_on_stdout_with_exit_1(self) -> None:
        for extra in ((), ("--json",)):
            with self.subTest(extra=extra):
                code, lines, errors = self._main("--root", str(self.root), *extra)
                self.assertEqual(1, code)
                self.assertEqual([f"FAILED {self.root} is not a Git repository (no .git found)"], lines)
                self.assertEqual("", errors)

    def test_a_json_report_that_cannot_hold_a_value_fails_by_name_with_exit_1(self) -> None:
        # A root whose name is not UTF-8 on Linux reads as a lone surrogate, which no JSON text holds.
        (self.root / ".git").mkdir()
        found = audit.audit(self.root)
        found.repository = "repo\udcff"
        with mock.patch.object(audit, "audit", return_value=found):
            code, lines, errors = self._main("--root", str(self.root), "--json")
        self.assertEqual(1, code)
        self.assertEqual(1, len(lines), lines)
        self.assertTrue(lines[0].startswith("FAILED the JSON report cannot hold a value the audit found: "), lines)
        self.assertEqual("", errors)

    def test_the_relay_of_a_conforming_repository_names_each_surfaces_effective_sources(self) -> None:
        # The skill's step 2 reads the files the layering findings list as effective sources, from the relay alone.
        _setup_conforming_repo(self.root)
        (self.root / ".git").mkdir()
        manifest_path = self.root / ".github/ai-config-manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["surfaces"] = ["copilot_cli", "code_review"]
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        layering = [
            f"FINDING\t{f.severity}\tlayering\t{f.path or ''}\t{'' if f.line is None else f.line}\t{f.message}"
            for f in audit.audit(self.root).sorted_findings()
            if f.check == "layering"
        ]
        _, lines, errors = self._main("--relay", "--root", str(self.root))
        self.assertEqual("", errors)
        self.assertIn(
            "FINDING\tINFO\tlayering\t\t\t"
            "Copilot CLI/app: effective sources: CLAUDE.md, AGENTS.md, .github/copilot-instructions.md",
            lines,
        )
        self.assertEqual(
            1, sum(line.startswith("FINDING\tINFO\tlayering\t\t\tCode review: effective sources: ") for line in lines)
        )
        self.assertEqual(layering, [line for line in lines if "\tlayering\t" in line])

    def test_an_inconclusive_audit_prints_its_result_line_and_exits_1(self) -> None:
        (self.root / ".git").mkdir()
        code, lines, errors = self._main("--root", str(self.root))
        self.assertEqual(1, code)
        self.assertEqual(1, lines.count("RESULT INCONCLUSIVE"), lines)
        self.assertEqual([], [line for line in lines if line.startswith("RESULT ") and line != "RESULT INCONCLUSIVE"])
        self.assertEqual("", errors)

    def test_an_agents_md_only_repository_relays_a_definite_result(self) -> None:
        (self.root / ".git").mkdir()
        (self.root / "AGENTS.md").write_text("# Instructions\n\nRun the tests.\n", encoding="utf-8")
        code, lines, errors = self._main("--relay", "--root", str(self.root))
        self.assertEqual(("", 0), (errors, code))
        self.assertEqual(
            ["AUTHORITY\tunconfigured", "SCOPE\tfile-derived", "RESULT COMPLIANT"],
            [line for line in lines if line.startswith(("AUTHORITY\t", "SCOPE\t", "RESULT "))],
        )
        self.assertIn("FINDING\tINFO\tlayering\tAGENTS.md\t\tCodex: effective root source: AGENTS.md", lines)

    def test_an_inconclusive_json_audit_exits_1_and_keeps_its_fields(self) -> None:
        (self.root / ".git").mkdir()
        code, lines, _ = self._main("--root", str(self.root), "--json")
        data = json.loads("\n".join(lines))
        self.assertEqual(1, code)
        self.assertEqual(("unconfigured", 1), (data["authority"], data["exitCode"]))
        self.assertEqual(
            {"repository", "root", "authority", "scopeStatus", "exitCode", "findings", "review"}, set(data)
        )

    def test_a_json_report_is_printed_as_format_json_writes_it_with_nothing_after(self) -> None:
        (self.root / ".git").mkdir()
        found = audit.audit(self.root)
        output = io.StringIO()
        with (
            contextlib.redirect_stdout(output),
            mock.patch.object(audit, "audit", return_value=found),
            mock.patch.object(sys, "argv", ["audit_ai_config.py", "--root", str(self.root), "--json"]),
        ):
            audit.main()
        self.assertEqual(audit.format_json(found), output.getvalue())

    def test_a_compliant_audit_prints_its_result_line_and_exits_0(self) -> None:
        (self.root / ".git").mkdir()
        _setup_conforming_repo(self.root)
        code, lines, _ = self._main("--root", str(self.root))
        self.assertEqual(0, code, lines)
        self.assertIn("RESULT COMPLIANT", lines)

    def test_a_root_holding_dot_dot_is_audited_as_the_folder_the_system_opens(self) -> None:
        # `links` leads elsewhere, beside a repository of the root's name. Linux and macOS follow it before the `..`,
        # so they open that one; Windows takes the `..` by name, so it opens the one beside `links`. The other holds a
        # file the audit reports as an error.
        elsewhere = self.root.parent / "elsewhere"
        (elsewhere / "deep").mkdir(parents=True)
        opened, other = elsewhere / self.root.name, self.root
        links = self.root.parent / "links"
        if sys.platform == "win32":  # a junction needs no privilege there
            import _winapi

            _winapi.CreateJunction(str(elsewhere / "deep"), str(links))
            opened, other = other, opened
        else:
            links.symlink_to(elsewhere / "deep", target_is_directory=True)
        for repository in (opened, other):
            (repository / ".git").mkdir(parents=True)
            _setup_conforming_repo(repository)
        (other / ".mcp.json").write_text("{", encoding="utf-8")
        spelled = f"{links.as_posix()}/../{self.root.name}"
        code, lines, _ = self._main("--root", spelled)
        self.assertEqual(0, code, lines)
        self.assertIn("RESULT COMPLIANT", lines)

    def test_an_audit_with_errors_prints_its_result_line_and_exits_1(self) -> None:
        (self.root / ".git").mkdir()
        _setup_conforming_repo(self.root)
        (self.root / ".github/copilot-instructions.md").unlink()
        code, lines, _ = self._main("--root", str(self.root))
        self.assertEqual(1, code)
        self.assertIn("RESULT ERRORS", lines)

    def test_a_usage_error_exits_2(self) -> None:
        with self.assertRaises(SystemExit) as raised:
            self._main("--no-such-option")
        self.assertEqual(2, raised.exception.code)

    def test_output_survives_a_console_that_cannot_encode_it(self) -> None:
        # A Windows pipe defaults to a legacy code page, and the audited path is printed as it is named.
        root = Path(self.temp.name) / "repo → ✓"
        root.mkdir()
        result = subprocess.run(
            [sys.executable, "-B", str(Path(audit.__file__).resolve()), "--root", str(root)],
            capture_output=True,
            env={**os.environ, "PYTHONIOENCODING": "cp1252"},
            check=False,
        )
        self.assertEqual(1, result.returncode, result.stderr.decode("utf-8", "replace"))
        self.assertEqual(
            [f"FAILED {root} is not a Git repository (no .git found)"], result.stdout.decode("utf-8").splitlines()
        )


# ---------------------------------------------------------------------------
# Parity validation tests
# ---------------------------------------------------------------------------


class ParityTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        _setup_conforming_repo(self.root)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_missing_artifact(self) -> None:
        (self.root / ".github/copilot-instructions.md").unlink()
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.severity == "ERROR" and "missing" in f.message.lower() for f in result.findings),
        )

    def test_a_hashed_artifact_that_changed_is_a_conflict_whatever_its_format(self) -> None:
        # The fixture's manifest hashes the Markdown copilot-instructions.md, not only its JSON artifacts.
        (self.root / ".github/copilot-instructions.md").write_text(
            f"> {OWNERSHIP}.\n\nModified content.\n", encoding="utf-8"
        )
        result = audit.audit(self.root)
        self.assertIn(
            ("ERROR", "parity", "Artifact modified (hash mismatch with manifest)"),
            [(f.severity, f.check, f.message) for f in result.findings if f.path == ".github/copilot-instructions.md"],
        )

    def test_manifest_path_traversal_rejected(self) -> None:
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        manifest["artifacts"].append({"path": "../outside/evil.md"})
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.severity == "ERROR" and "path traversal" in f.message for f in result.findings),
        )

    def test_manifest_absolute_path_rejected(self) -> None:
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        manifest["artifacts"].append({"path": "/etc/passwd"})
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.severity == "ERROR" and "absolute path" in f.message for f in result.findings),
        )

    def test_manifest_backslash_traversal_rejected(self) -> None:
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        manifest["artifacts"].append({"path": "..\\outside\\file.md"})
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.severity == "ERROR" and "backslash" in f.message for f in result.findings),
        )

    def test_manifest_drive_qualified_rejected(self) -> None:
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        manifest["artifacts"].append({"path": "C:/Windows/System32"})
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.severity == "ERROR" and "drive-qualified" in f.message for f in result.findings),
        )

    def test_manifest_path_outside_allowlist_rejected(self) -> None:
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        manifest["artifacts"].append({"path": "src/main.py"})
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.severity == "ERROR" and "allowlist" in f.message for f in result.findings),
        )

    def test_a_manifest_path_is_held_to_the_allowlist_as_git_spells_it_on_every_platform(self) -> None:
        # Windows' path case, which fnmatch.fnmatch folds through, stands in for this machine's.
        for normcase in (os.path.normcase, ntpath.normcase):
            with self.subTest(normcase=normcase.__module__), mock.patch.object(os.path, "normcase", normcase):
                self.assertIsNone(audit.validate_manifest_path(".github/agents/reviewer.md"))
                self.assertEqual(
                    "path not in manifest allowlist: .GitHub/agents/reviewer.md",
                    audit.validate_manifest_path(".GitHub/agents/reviewer.md"),
                )
                # The wildcard takes the slash too, so the segment count is what refuses a deeper path.
                self.assertEqual(
                    "skill projection path must have exactly one skill-name segment: .github/skills/a/b/SKILL.md",
                    audit.validate_manifest_path(".github/skills/a/b/SKILL.md"),
                )

    def test_a_folder_s_entries_match_a_pattern_as_the_folder_compares_names(self) -> None:
        folder = self.root / "listed"
        folder.mkdir()
        rules = folder / "Rules.MD"
        rules.write_text("x\n", encoding="utf-8")
        found = [rules] if (folder / "rules.md").exists() else []
        self.assertEqual(found, audit.list_directory(self.root, folder, "*.md").paths)
        for folds in (True, False):
            with self.subTest(folds=folds), mock.patch.object(path_keys, "folds_case", return_value=folds):
                self.assertEqual([rules] if folds else [], audit.list_directory(self.root, folder, "*.md").paths)

    def test_ownership_marker_missing(self) -> None:
        (self.root / "AGENTS.md").write_text("# Plain AGENTS.md\n\nNo marker.\n", encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check in ("ownership", "collision", "parity") and f.severity == "ERROR" for f in result.findings),
        )


# ---------------------------------------------------------------------------
# Orphan detection tests
# ---------------------------------------------------------------------------


class OrphanTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        _setup_conforming_repo(self.root)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_orphan_shim_detected(self) -> None:
        (self.root / ".agents/skills/orphan").mkdir(parents=True)
        (self.root / ".agents/skills/orphan/SKILL.md").write_text(
            "---\nname: orphan\ndescription: Stale.\n---\n\nOrphaned.\n",
            encoding="utf-8",
        )
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check == "orphan" and f.path is not None and "orphan" in f.path for f in result.findings),
        )


# ---------------------------------------------------------------------------
# MCP configuration tests
# ---------------------------------------------------------------------------


class McpTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        _setup_conforming_repo(self.root)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_malformed_mcp_json(self) -> None:
        (self.root / ".mcp.json").write_text("{bad json", encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check == "mcp" and f.severity == "ERROR" and ".mcp.json" in (f.path or "") for f in result.findings),
        )

    def test_malformed_codex_toml(self) -> None:
        (self.root / ".codex").mkdir(exist_ok=True)
        (self.root / ".codex/config.toml").write_text("invalid [[ toml", encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(
                f.check == "mcp"
                and f.severity == "ERROR"
                and f.path == ".codex/config.toml"
                and f.message.startswith("Invalid TOML:")
                for f in result.findings
            ),
        )

    def test_unreadable_codex_toml_is_reported(self) -> None:
        (self.root / ".codex").mkdir(exist_ok=True)
        (self.root / ".codex/config.toml").write_text("", encoding="utf-8")

        real_open = Path.open

        def opened(path: Path, *args: Any, **kwargs: Any) -> Any:
            if path.name == "config.toml":
                raise OSError("access denied")
            return real_open(path, *args, **kwargs)

        with mock.patch.object(Path, "open", opened):
            result = audit.audit(self.root)

        self.assertTrue(
            any(
                f.check == "mcp"
                and f.severity == "ERROR"
                and f.path == ".codex/config.toml"
                and f.message == "Error reading config: access denied"
                for f in result.findings
            ),
        )

    def test_codex_servers_that_are_not_tables_are_reported_as_the_json_readers_report_them(self) -> None:
        cases = {
            'mcp_servers = "docs"\n': [("ERROR", "'mcp_servers' must be a table")],
            "mcp_servers = [1]\n": [("ERROR", "'mcp_servers' must be a table")],
            "[mcp_servers]\ndocs = 1\n": [("WARNING", "Server 'docs': entry must be a table, got int")],
            '[mcp_servers.docs]\ncommand = "docs"\n': [],
            "model = 'x'\n": [],
        }
        (self.root / ".codex").mkdir(exist_ok=True)
        for text, expected in cases.items():
            with self.subTest(text=text):
                (self.root / ".codex/config.toml").write_text(text, encoding="utf-8")
                servers, findings = audit._read_codex_mcp(self.root)
                self.assertEqual(expected, [(f.severity, f.message) for f in findings])
                self.assertEqual({".codex/config.toml"}, {f.path for f in findings} or {".codex/config.toml"})
                self.assertEqual(["docs"] if "command" in text else [], list(servers))

    def test_mcp_json_servers_claude_code_skips_are_errors_and_loaded_ones_pass(self) -> None:
        # Each shape as `claude mcp list` answered it: named as skipped in its diagnostics, or listed as a server.
        url = "https://mcp.example.com/mcp"
        fix = 'add "type": "http" (or "sse" / "ws") to this entry'
        untyped = f"has a 'url' but no 'type', which Claude Code reads as stdio and skips; {fix}"
        unknown = (
            "Claude Code does not know the type '{}' and skips the server; its types are \"stdio\" for a 'command' and "
            '"http", "sse", and "ws" for a \'url\', matched as written'
        )
        not_text = "'type' must be a string, or Claude Code skips the server"
        reserved = "Claude Code reserves this name for a built-in server and skips it; rename it"
        arguments = "'args' must be a list of strings, or Claude Code skips the server"
        strings = "'{}' must map names to strings, or Claude Code skips the server"
        flag = "'alwaysLoad' must be true or false, or Claude Code skips the server"
        helper = "'headersHelper' must be a string, or Claude Code skips the server"
        whole = "'{}' must be a whole number from 1 to 9007199254740991, or Claude Code skips the server"
        no_object = "'oauth' must be an object, or Claude Code skips the server"
        client = "'oauth.clientId' must be a string, or Claude Code skips the server"
        scopes = "'oauth.scopes' must be a string that is not empty, or Claude Code skips the server"
        metadata = (
            "'oauth.authServerMetadataUrl' must start with https://, in lower case, or Claude Code skips the server"
        )
        not_whole: tuple[Any, ...] = ("5", 0, -1, 0.5, True, None, [5], {}, 2**53, 1e300)
        not_objects: tuple[Any, ...] = ("x", False, None, [])
        whole_numbers: tuple[Any, ...] = (1, 1000.0, 70000, 2**53 - 1)
        no_https = (
            "HTTPS://a.example/x",
            " HTTPS://a.example/x",
            "http://a.example/x",
            "https:a.example",
            "a",
            "",
            None,
        )
        https = ("https://a.example/x", " https://a.example/x", "\ufeffhttps://a.example/x", "h\nttps://a.example/x")

        def remote(oauth: Any, kind: str = "http") -> dict[str, Any]:
            return {"type": kind, "url": url, "oauth": oauth}

        skipped: dict[str, tuple[dict[str, Any], str]] = {
            "remote": ({"url": url}, untyped),
            "in-process": (
                {"type": "sdk"},
                "declares type 'sdk', which only an SDK host application can register, so Claude Code skips it",
            ),
            "workspace": ({"type": "http", "url": url}, reserved),
            "Claude Browser": ({"command": "browser"}, reserved),
            "copilot": ({"type": "local", "command": "node"}, unknown.format("local")),
            "underscored": ({"type": "streamable_http", "url": url}, unknown.format("streamable_http")),
            "SSE": ({"type": "SSE", "url": url}, unknown.format("SSE")),
            "STDIO": ({"type": "STDIO", "command": "node"}, unknown.format("STDIO")),
            "SDK": ({"type": "SDK", "command": "node"}, unknown.format("SDK")),
            "padded": ({"type": "http ", "url": url}, unknown.format("http ")),
            "blank": ({"type": " ", "url": url}, unknown.format(" ")),
            "empty": ({"type": "", "command": "node"}, unknown.format("")),
            "null": ({"type": None, "command": "node"}, not_text),
            "number": ({"type": 1, "command": "node"}, not_text),
            "list": ({"type": ["stdio"], "command": "node"}, not_text),
            **{
                f"{kind} by command": (
                    {"type": kind, "command": "node"},
                    f"type '{kind}' needs a 'url', or Claude Code skips the server",
                )
                for kind in ("http", "streamable-http", "sse", "ws")
            },
            "stdio by url": (
                {"type": "stdio", "url": url},
                "type 'stdio' needs a 'command', or Claude Code skips the server",
            ),
            "one argument": ({"command": "node", "args": "server.js"}, arguments),
            "port argument": ({"command": "node", "args": ["--port", 3000]}, arguments),
            "null args": ({"type": "stdio", "command": "node", "args": None}, arguments),
            "port": ({"command": "node", "env": {"PORT": 3000}}, strings.format("env")),
            "null env": ({"command": "node", "env": None}, strings.format("env")),
            "number header": ({"type": "http", "url": url, "headers": {"X-Team": 7}}, strings.format("headers")),
            "header list": ({"type": "sse", "url": url, "headers": []}, strings.format("headers")),
            "quoted flag": ({"command": "node", "alwaysLoad": "true"}, flag),
            "number flag": ({"type": "ws", "url": url, "alwaysLoad": 1}, flag),
            "null flag": ({"type": "http", "url": url, "alwaysLoad": None}, flag),
            "helper list": ({"type": "http", "url": url, "headersHelper": ["./token.sh"]}, helper),
            "null helper": ({"type": "ws", "url": url, "headersHelper": None}, helper),
            **{
                f"timeout {value!r}": ({"command": "node", "timeout": value}, whole.format("timeout"))
                for value in not_whole
            },
            **{
                f"timeout by {kind}": ({"type": kind, "url": url, "timeout": "5"}, whole.format("timeout"))
                for kind in ("http", "streamable-http", "sse", "ws")
            },
            **{f"oauth {value!r}": (remote(value), no_object) for value in not_objects},
            **{
                f"oauth by {kind}": (remote({"callbackPort": "8080"}, kind), whole.format("oauth.callbackPort"))
                for kind in ("streamable-http", "sse")
            },
            **{
                f"port {value!r}": (remote({"callbackPort": value}), whole.format("oauth.callbackPort"))
                for value in not_whole
            },
            **{f"client {value!r}": (remote({"clientId": value}), client) for value in (3, None)},
            **{f"scopes {value!r}": (remote({"scopes": value}), scopes) for value in ("", 3, None, ["read"])},
            **{f"metadata {value!r}": (remote({"authServerMetadataUrl": value}), metadata) for value in no_https},
        }
        loaded: dict[str, dict[str, Any]] = {
            "stdio": {"type": "stdio", "command": "node", "args": [], "env": {}},
            "untyped": {"command": "node", "args": ["server.js"], "env": {"PORT": "3000"}},
            "http": {"type": "http", "url": url, "headers": {"X-Team": "7"}},
            "alias": {"type": "streamable-http", "url": url},
            "events": {"type": "sse", "url": url},
            "socket": {"type": "ws", "url": url, "headersHelper": "./token.sh", "alwaysLoad": False},
            "local": {"command": "server", "url": url},
            "stdio and url": {"type": "stdio", "command": "server", "url": url},
            "http and command": {"type": "http", "command": "server", "url": url},
            "Workspace": {"command": "server"},
            # Claude Code reads no field of the other transport, nor one it does not know.
            "http, stdio fields": {"type": "http", "url": url, "command": 3, "args": "x", "env": {"PORT": 3000}},
            "stdio, http fields": {"command": "node", "url": 3, "headers": {"X-Team": 7}, "headersHelper": 1},
            "stdio, oauth": {"command": "node", "oauth": "x"},
            "socket, oauth": remote({"callbackPort": "8080"}, "ws"),
            **{f"timeout {value!r}": {"command": "node", "timeout": value} for value in whole_numbers},
            **{f"port {value!r}": remote({"callbackPort": value}) for value in whole_numbers},
            **{f"metadata {value!r}": remote({"authServerMetadataUrl": value}) for value in https},
            "oauth": remote({"clientId": "", "scopes": "read write"}, "sse"),
            # Claude Code's versions differ on an xaa that is no boolean, so neither value of it is reported.
            "oauth, other members": remote({"xaa": "yes", "clientSecret": 3, "zzz": 1}),
            "oauth, xaa": remote({"xaa": True}),
            "oauth, empty": remote({}),
            "more fields": {"command": "node", "cwd": "tools", "tools": ["*"], "disabled": True},
        }
        for name, (entry, problem) in skipped.items():
            with self.subTest(name=name):
                self.assertEqual([("ERROR", f"Server '{name}': {problem}")], self._mcp_json_findings({name: entry}))
        for name, entry in loaded.items():
            with self.subTest(name=name):
                self.assertEqual([], self._mcp_json_findings({name: entry}))

    def _mcp_json_findings(self, servers: dict[str, Any]) -> list[tuple[str, str]]:
        (self.root / ".mcp.json").write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")
        return [(f.severity, f.message) for f in audit.read_mcp_json(self.root, ".mcp.json")[1]]

    def test_a_repository_whose_mcp_json_server_claude_code_does_not_know_is_not_compliant(self) -> None:
        entry = {"type": "local", "command": "node", "args": ["server.js"]}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            _write_fixture(root, {"CLAUDE.md": AGENTS_TEXT, ".mcp.json": json.dumps({"mcpServers": {"demo": entry}})})
            result = audit.audit(root)
        self.assertEqual("ERRORS", result.result)
        [error] = [f for f in result.findings if f.severity == "ERROR"]
        self.assertEqual(("mcp", ".mcp.json"), (error.check, error.path))
        self.assertIn('"stdio"', error.message)

    def test_only_mcp_json_is_held_to_what_claude_code_skips(self) -> None:
        servers = json.dumps(
            {
                "remote": {"url": "https://mcp.example.com/mcp"},
                "workspace": {"type": "sdk"},
                "copilot": {"type": "local", "command": "node", "env": {"PORT": 3000}},
                "events": {"type": "SSE", "url": "https://mcp.example.com/mcp", "headers": {"X-Team": 7}},
            }
        )
        for rel, wrapper in ((".github/mcp.json", "mcpServers"), (".vscode/mcp.json", "servers")):
            with self.subTest(rel=rel):
                path = self.root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(f'{{"{wrapper}": {servers}}}', encoding="utf-8")
                self.assertEqual(
                    ["Server 'workspace': must have 'command' (STDIO/local) or 'url' (HTTP/SSE)"],
                    [f.message for f in audit.read_mcp_json(self.root, rel)[1]],
                )

    def test_vscode_mcp_wrong_schema(self) -> None:
        (self.root / ".vscode").mkdir(exist_ok=True)
        (self.root / ".vscode/mcp.json").write_text('{"mcpServers": {}}', encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check == "mcp" and "servers" in f.message.lower() for f in result.findings),
        )

    def test_duplicate_server_names(self) -> None:
        (self.root / ".mcp.json").write_text('{"mcpServers": {"srv": {"command": "a"}}}', encoding="utf-8")
        (self.root / ".github/mcp.json").write_text('{"mcpServers": {"srv": {"command": "b"}}}', encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check == "mcp" and "Duplicate" in f.message for f in result.findings),
        )

    COMMENTED = '{\n  // "ours"\n  "KEY": {\n    "docs": {"command": "docs" /* here */, },\n  },\n}\n// end'

    def test_an_mcp_file_whose_reader_takes_comments_and_trailing_commas_is_read_with_them(self) -> None:
        for rel, key in ((".github/mcp.json", "mcpServers"), (".vscode/mcp.json", "servers")):
            with self.subTest(rel=rel), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                _write_fixture(root, {rel: self.COMMENTED.replace("KEY", key)})
                self.assertEqual(({"docs": {"command": "docs"}}, []), audit.read_mcp_json(root, rel))
                _write_fixture(root, {rel: "{\n  /* one\n     two */\n  // three\n  'x': 1\n}"})
                servers, (finding,) = audit.read_mcp_json(root, rel)
                self.assertEqual({}, servers)
                self.assertEqual("ERROR", finding.severity)
                # The error stands where the file's own text goes wrong, below the comments.
                self.assertIn("line 5 column 3", finding.message)

    def test_an_mcp_json_with_comments_says_which_runtime_takes_them(self) -> None:
        note = (
            "; Copilot CLI accepts comments and trailing commas here, but Claude Code's documentation does not say "
            "whether it does, so write plain JSON"
        )
        for text, noted in ((self.COMMENTED.replace("KEY", "mcpServers"), True), ('{"mcpServers": {', False)):
            with self.subTest(noted=noted), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                _write_fixture(root, {".mcp.json": text})
                servers, (finding,) = audit.read_mcp_json(root, ".mcp.json")
                self.assertEqual({}, servers)
                self.assertEqual("ERROR", finding.severity)
                self.assertTrue(finding.message.startswith("Could not read or parse: "), finding.message)
                self.assertEqual(noted, finding.message.endswith(note), finding.message)

    def test_a_github_server_beside_an_mcp_json_is_one_copilot_cli_never_loads(self) -> None:
        # The file's presence decides, whatever it declares: Copilot CLI's changelog says a directory's .github/mcp.json
        # is ignored when the same directory has a .mcp.json.
        github = {"beta": {"command": "b"}, "alpha": {"command": "a"}, "note": "text"}
        (self.root / ".github/mcp.json").write_text(json.dumps({"mcpServers": github}), encoding="utf-8")
        ignored = "Copilot CLI ignores .github/mcp.json when the same directory has a .mcp.json"
        self.assertEqual([], [f for f in audit.check_mcp(self.root, {}) if f.severity == "ERROR"])
        for mcp_json in ('{"mcpServers": {"alpha": {"command": "a"}}}', '{"mcpServers": {}}', "{}", "{bad"):
            with self.subTest(mcp_json=mcp_json):
                (self.root / ".mcp.json").write_text(mcp_json, encoding="utf-8")
                rows = [
                    (f.severity, f.message)
                    for f in audit.check_mcp(self.root, {})
                    if f.path == ".github/mcp.json" and f.severity == "ERROR"
                ]
                both = "alpha" in mcp_json
                self.assertEqual(
                    [
                        ("ERROR", f"Server '{name}': {ignored}, so it never loads this server; declare it in .mcp.json")
                        for name in (["beta"] if both else ["alpha", "beta"])
                    ],
                    [row for row in rows if ignored in row[1]],
                )
                self.assertEqual(both, any("Duplicate server name 'alpha'" in message for _, message in rows), rows)

    def test_an_ignored_github_server_is_told_only_a_move_mcp_json_takes(self) -> None:
        # Claude Code reads .mcp.json too and does not support a `local` server, and that file cannot enforce a tools
        # allowlist, so "declare it in .mcp.json" alone would swap this error for another.
        stdio = 'as type "stdio", since Claude Code, which also reads that file, does not support "local"'
        dropped = "without its tools allowlist, which that shared file cannot enforce"
        kept = "or keep the allowlist and have no .mcp.json here"
        plain = "declare it in .mcp.json"
        fix = "Claude Code also reads that file and would skip the server until this is fixed: "
        untyped = (
            "has a 'url' but no 'type', which Claude Code reads as stdio and skips; "
            'add "type": "http" (or "sse" / "ws") to this entry'
        )
        unknown = (
            "Claude Code does not know the type 'SSE' and skips the server; its types are \"stdio\" for a 'command' "
            'and "http", "sse", and "ws" for a \'url\', matched as written'
        )
        sdk = "declares type 'sdk', which only an SDK host application can register, so Claude Code skips it"
        nowhere = "must have 'command' (STDIO/local) or 'url' (HTTP/SSE)"
        env = "'env' must map names to strings, or Claude Code skips the server"
        args = "'args' must be a list of strings, or Claude Code skips the server"
        headers = "'headers' must map names to strings, or Claude Code skips the server"
        url = "https://example.test/"
        for entry, advice in (
            ({"url": url}, f"{plain}; {fix}{untyped}"),
            ({"command": "a", "env": {"PORT": 3000}}, f"{plain}; {fix}{env}"),
            ({"url": url, "type": "SSE"}, f"{plain}; {fix}{unknown}"),
            # Each problem is named, not the first alone, those of the type the entry needs among them.
            ({"command": "a", "args": "x", "env": []}, f"{plain}; {fix}{args}; {env}"),
            ({"url": url, "headers": {"X": 1}}, f"{plain}; {fix}{untyped}; {headers}"),
            ({"url": url, "type": "SSE", "headers": []}, f"{plain}; {fix}{unknown}; {headers}"),
            ({"command": "a", "type": "SSE", "env": {"PORT": 1}}, f"{plain}; {fix}{unknown}; {env}"),
            ({"command": "a", "type": "sdk", "env": {"PORT": 1}}, f"{plain}; {fix}{sdk}; {env}"),
            ({"url": url, "type": "sdk", "headers": []}, f"{plain}; {fix}{sdk}; {headers}"),
            ({"type": "sdk"}, f"{plain}; {fix}{sdk}; {nowhere}"),
            ({"type": "SSE", "env": []}, f"{plain}; {fix}{nowhere}; {unknown}; {env}"),
            ({"type": "http", "headers": []}, f"{plain}; {fix}{nowhere}; {headers}"),
            ({"args": "x"}, f"{plain}; {fix}{nowhere}; {args}"),
            ({"command": "a", "type": "local", "env": {"PORT": 1}}, f"{plain}, {stdio}; {fix}{env}"),
            ({"command": "a", "tools": ["read"], "env": None}, f"{plain}, {dropped}, {kept}; {fix}{env}"),
            ({"command": "a"}, plain),
            ({"command": "a", "type": "stdio"}, plain),
            ({"url": "https://example.test/", "type": "http"}, plain),
            ({"command": "a", "tools": None}, plain),
            ({"command": "a", "tools": ["*"]}, plain),
            ({"command": "a", "type": "local"}, f"{plain}, {stdio}"),
            ({"command": "a", "type": " Local ", "tools": ["*"]}, f"{plain}, {stdio}"),
            ({"command": "a", "tools": ["read"]}, f"{plain}, {dropped}, {kept}"),
            ({"command": "a", "tools": []}, f"{plain}, {dropped}, {kept}"),
            ({"command": "a", "type": "local", "tools": ["read"]}, f"{plain}, {stdio}, and {dropped}, {kept}"),
        ):
            with self.subTest(entry=entry):
                (self.root / ".github/mcp.json").write_text(json.dumps({"mcpServers": {"s": entry}}), encoding="utf-8")
                (self.root / ".mcp.json").write_text('{"mcpServers": {}}', encoding="utf-8")
                messages = [f.message for f in audit.check_mcp(self.root, {}) if "never loads" in f.message]
                self.assertEqual(
                    [
                        "Server 's': Copilot CLI ignores .github/mcp.json when the same directory has a .mcp.json, so "
                        f"it never loads this server; {advice}"
                    ],
                    messages,
                )

    def test_the_advice_to_move_a_server_by_a_reserved_name_names_its_other_problems_too(self) -> None:
        entry = {"command": "a", "env": {"PORT": 1}}
        (self.root / ".mcp.json").write_text('{"mcpServers": {}}', encoding="utf-8")
        (self.root / ".github/mcp.json").write_text(json.dumps({"mcpServers": {"workspace": entry}}), encoding="utf-8")
        (advice,) = [f.message for f in audit.check_mcp(self.root, {}) if "never loads" in f.message]
        self.assertTrue(
            advice.endswith(
                "until this is fixed: 'env' must map names to strings, or Claude Code skips the server; Claude Code "
                "reserves this name for a built-in server and skips it; rename it"
            ),
            advice,
        )

    def _mcp_json_problem(self, name: str, entry: dict[str, Any]) -> str | None:
        """What the audit says of a server in .mcp.json, without its name."""
        (self.root / ".mcp.json").write_text(json.dumps({"mcpServers": {name: entry}}), encoding="utf-8")
        _, findings = audit.read_mcp_json(self.root, ".mcp.json")
        self.assertLessEqual(len(findings), 1)
        return findings[0].message.removeprefix(f"Server '{name}': ") if findings else None

    @staticmethod
    def _with_a_type_that_loads(entry: dict[str, Any]) -> dict[str, Any]:
        """The server with a `command` or a `url` and a type Claude Code reads it for, each kept where it has one."""
        kind = entry.get("type", "stdio")
        remote = "command" not in entry and ("url" in entry or kind in ("http", "ws"))
        if remote:
            return {"url": "https://example.test/", **entry, "type": kind if kind in ("http", "ws") else "http"}
        return {"command": "a", **entry, "type": "stdio"}

    def test_the_advice_to_move_a_server_names_each_problem_mcp_json_then_has_with_it(self) -> None:
        # Every pairing of a type with a field .mcp.json may refuse: moved as the advice says and then mended one
        # error at a time, its type and place first, the server draws no error there that the advice left out.
        kinds = ("stdio", "http", "ws", "local", "sdk", "X", 1)
        types: tuple[dict[str, Any], ...] = ({}, *({"type": kind} for kind in kinds))
        places: tuple[dict[str, Any], ...] = ({"command": "a"}, {"url": "https://example.test/"}, {})
        refused: dict[str, Any] = {"args": "x", "env": {"A": 1}, "headers": [], "timeout": "5", "alwaysLoad": 1}
        # An `oauth` that is no object has no members to judge, even where it is text or a list holding a member's name.
        oauth = (None, True, 5, "scopes", ["clientId"], {"clientId": None, "scopes": ""})
        fields: tuple[dict[str, Any], ...] = (
            {},
            *({key: value} for key, value in refused.items()),
            *({"oauth": value} for value in oauth),
            refused | {"oauth": 5},
        )
        for name in ("s", "workspace"):
            for kind, place, field in itertools.product(types, places, fields):
                entry = {**kind, **place, **field}
                with self.subTest(name=name, entry=entry):
                    (self.root / ".mcp.json").write_text('{"mcpServers": {}}', encoding="utf-8")
                    github = json.dumps({"mcpServers": {name: entry}})
                    (self.root / ".github/mcp.json").write_text(github, encoding="utf-8")
                    (advice,) = [f.message for f in audit.check_mcp(self.root, {}) if "never loads" in f.message]
                    moved = {**entry, "type": "stdio"} if kind == {"type": "local"} else entry
                    problem = self._mcp_json_problem(name, moved)
                    self.assertEqual(problem is not None, "until this is fixed" in advice)
                    self.assertIn(problem or "", advice)
                    under, moved = name, json.loads(json.dumps(self._with_a_type_that_loads(moved)))
                    while (problem := self._mcp_json_problem(under, moved)) is not None:
                        self.assertIn(problem, advice)
                        named = re.match(r"'(\w+)(?:\.(\w+))?' must", problem)
                        if named is None:
                            self.assertIn("reserves this name", problem)
                            under = "s"
                        elif named.group(2):
                            del moved[named.group(1)][named.group(2)]
                        else:
                            del moved[named.group(1)]

    def test_the_layout_names_the_servers_that_cannot_move_to_mcp_json_as_they_are(self) -> None:
        layout = (Path(audit.__file__).resolve().parents[1] / "references/generated-layout.md").read_text("utf-8")
        (row,) = [line for line in layout.splitlines() if line.startswith("| Server targeting `copilot_local` but not")]
        self.assertNotIn("claude", audit.TRANSPORT_COMPATIBILITY["local"])
        self.assertIn("a `local` server becomes `stdio` first", row)
        self.assertIn("a server with a `copilot_local.tools` allowlist gives it up", row)

    def test_sse_codex_rejected(self) -> None:
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        manifest["mcp_servers"] = [{"name": "bad", "transport": "sse", "targets": ["codex"]}]
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check == "mcp" and "sse" in f.message and "codex" in f.message for f in result.findings),
        )

    def test_local_claude_rejected(self) -> None:
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        manifest["mcp_servers"] = [{"name": "bad", "transport": "local", "targets": ["claude"]}]
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check == "mcp" and "local" in f.message and "claude" in f.message for f in result.findings),
        )

    def test_codex_http_env_rejected(self) -> None:
        (self.root / ".codex").mkdir(exist_ok=True)
        (self.root / ".codex/config.toml").write_text(
            '[mcp_servers.srv]\nurl = "http://localhost:8080"\n[mcp_servers.srv.env]\nKEY = "value"\n',
            encoding="utf-8",
        )
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check == "mcp" and "STDIO-only" in f.message for f in result.findings),
        )

    def test_copilot_repository_emits_warning(self) -> None:
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        manifest["surfaces"] = ["copilot_cli"]
        manifest["mcp_servers"] = [
            {"name": "srv", "targets": ["copilot_repository"], "transport": "stdio"},
        ]
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(
                f.check == "mcp" and f.severity == "WARNING" and "repository" in f.message.lower()
                for f in result.findings
            ),
        )

    def test_code_review_repository_mcp_readonlyhint_warning(self) -> None:
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        manifest["surfaces"] = ["code_review"]
        manifest["mcp_servers"] = [
            {"name": "srv", "targets": ["copilot_repository"], "transport": "stdio"},
        ]
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check == "mcp" and "readOnlyHint" in f.message for f in result.findings),
        )

    def test_copilot_local_tools_allowlist_reported(self) -> None:
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        manifest["surfaces"] = ["copilot_cli"]
        manifest["mcp_servers"] = [
            {"name": "srv", "targets": ["claude", "copilot_local"], "transport": "stdio"},
        ]
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        (self.root / ".mcp.json").write_text(
            '{"mcpServers": {"srv": {"command": "a", "tools": ["tool_a"]}}}',
            encoding="utf-8",
        )
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check == "mcp" and "allowlist" in f.message.lower() for f in result.findings),
        )

    def test_mcp_json_non_dict_toplevel(self) -> None:
        """Non-dict top-level JSON should produce an ERROR, not crash."""
        (self.root / ".mcp.json").write_text("[]", encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check == "mcp" and f.severity == "ERROR" and "object" in f.message.lower() for f in result.findings),
        )

    def test_mcp_parity_includes_cwd_env(self) -> None:
        """Servers with same command but different cwd should warn."""
        (self.root / ".mcp.json").write_text(
            '{"mcpServers": {"srv": {"command": "python", "args": ["a.py"], "cwd": "/a"}}}',
            encoding="utf-8",
        )
        (self.root / ".vscode").mkdir(exist_ok=True)
        (self.root / ".vscode/mcp.json").write_text(
            '{"servers": {"srv": {"type": "stdio", "command": "python", "args": ["a.py"], "cwd": "/b"}}}',
            encoding="utf-8",
        )
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check == "mcp" and "differ" in f.message.lower() and "srv" in f.message for f in result.findings),
        )

    def test_codex_toml_included_in_parity(self) -> None:
        """A TOML server with different command than .mcp.json should warn."""
        (self.root / ".mcp.json").write_text(
            '{"mcpServers": {"srv": {"command": "python", "args": ["a.py"]}}}',
            encoding="utf-8",
        )
        (self.root / ".codex").mkdir(exist_ok=True)
        (self.root / ".codex/config.toml").write_text(
            '[mcp_servers.srv]\ncommand = "node"\nargs = ["a.js"]\n',
            encoding="utf-8",
        )
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check == "mcp" and "differ" in f.message.lower() and "srv" in f.message for f in result.findings),
        )

    def test_mcp_json_missing_mcpservers_key(self) -> None:
        """Empty object in .mcp.json should produce WARNING about missing key."""
        (self.root / ".mcp.json").write_text("{}", encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(
                f.check == "mcp" and f.severity == "WARNING" and "mcpServers" in f.message and "not found" in f.message
                for f in result.findings
            ),
        )

    def test_mcp_json_non_dict_server_entry(self) -> None:
        """Non-dict server entry should produce WARNING, not crash."""
        (self.root / ".mcp.json").write_text('{"mcpServers": {"srv": "not-a-dict"}}', encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(
                f.check == "mcp" and f.severity == "WARNING" and "srv" in f.message and "object" in f.message.lower()
                for f in result.findings
            ),
        )

    def test_mcp_json_omitted_tools_reported_unrestricted(self) -> None:
        """Server with omitted tools field is unrestricted for copilot_local."""
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        manifest["surfaces"] = ["copilot_cli"]
        manifest["mcp_servers"] = [
            {"name": "srv", "targets": ["claude", "copilot_local"], "transport": "stdio"},
        ]
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        (self.root / ".mcp.json").write_text('{"mcpServers": {"srv": {"command": "a"}}}', encoding="utf-8")
        result = audit.audit(self.root)
        # Omitted tools = unrestricted, which is fine (no allowlist to reject)
        mcp_errors = [
            f
            for f in result.findings
            if f.check == "mcp" and f.severity == "ERROR" and "allowlist" in f.message.lower()
        ]
        self.assertEqual(0, len(mcp_errors))

    def test_mcp_json_wildcard_tools_not_rejected(self) -> None:
        """tools: ["*"] is unrestricted — not a restricted allowlist."""
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        manifest["surfaces"] = ["copilot_cli"]
        manifest["mcp_servers"] = [
            {"name": "srv", "targets": ["claude", "copilot_local"], "transport": "stdio"},
        ]
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        (self.root / ".mcp.json").write_text(
            '{"mcpServers": {"srv": {"command": "a", "tools": ["*"]}}}',
            encoding="utf-8",
        )
        result = audit.audit(self.root)
        mcp_errors = [
            f
            for f in result.findings
            if f.check == "mcp" and f.severity == "ERROR" and "allowlist" in f.message.lower()
        ]
        self.assertEqual(0, len(mcp_errors))


# ---------------------------------------------------------------------------
# Instruction layering tests
# ---------------------------------------------------------------------------


class InstructionLayeringTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        _setup_conforming_repo(self.root)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_cloud_agent_adapter_redirects(self) -> None:
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        manifest["surfaces"] = ["cloud_agent"]
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check == "layering" and "redirects" in f.message for f in result.findings),
        )

    def test_cloud_agent_no_agents_md(self) -> None:
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        manifest["surfaces"] = ["cloud_agent"]
        manifest["runtimes"] = ["claude"]
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        (self.root / "AGENTS.md").unlink()
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check == "layering" and "directly" in f.message for f in result.findings),
        )

    def test_cloud_agent_non_redirecting_agents_md(self) -> None:
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        manifest["surfaces"] = ["cloud_agent"]
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        (self.root / "AGENTS.md").write_text(
            f"<!-- {OWNERSHIP} -->\n\n# Custom instructions\n\nDo something else.\n",
            encoding="utf-8",
        )
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check == "layering" and "non-redirecting" in f.message for f in result.findings),
        )

    def test_nested_agents_md_warning(self) -> None:
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        manifest["surfaces"] = ["cloud_agent"]
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        (self.root / "src").mkdir(exist_ok=True)
        (self.root / "src/AGENTS.md").write_text("# Nested\n\nSubtree instructions.\n", encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check == "layering" and "Nested" in f.message and "supersedes" in f.message for f in result.findings),
        )

    def test_code_review_emits_warning(self) -> None:
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        manifest["surfaces"] = ["code_review"]
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check == "layering" and "code-review" in f.message.lower() for f in result.findings),
        )

    def test_vscode_emits_settings_warning(self) -> None:
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        manifest["surfaces"] = ["vscode"]
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check == "layering" and "useClaudeMdFile" in f.message for f in result.findings),
        )

    def test_the_folder_trust_warning_follows_the_copilot_cli_and_app_surfaces(self) -> None:
        # references/report-schema.md ties this warning to the Copilot CLI/app surfaces, not to an MCP target.
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        for surfaces, servers, warned in (
            (["copilot_cli"], [], True),
            (["copilot_app"], [], True),
            (["vscode"], [{"name": "docs", "transport": "stdio", "targets": ["copilot_local"]}], False),
        ):
            with self.subTest(surfaces=surfaces):
                manifest["surfaces"], manifest["mcp_servers"] = surfaces, servers
                (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
                result = audit.audit(self.root)
                self.assertEqual(
                    warned, any(f.check == "layering" and "folder trust" in f.message for f in result.findings)
                )

    def test_codex_override_masks_adapter(self) -> None:
        (self.root / "AGENTS.override.md").write_text("# Override\n\nCustom instructions.\n", encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(
                f.check == "layering" and f.severity == "ERROR" and "override" in f.message.lower()
                for f in result.findings
            ),
        )

    def test_codex_nested_override_warning(self) -> None:
        (self.root / "src").mkdir(exist_ok=True)
        (self.root / "src/AGENTS.override.md").write_text("# Subtree override\n\nCustom.\n", encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(
                f.check == "layering"
                and f.severity == "WARNING"
                and "conflicting" in f.message.lower()
                and f.path == "src/AGENTS.override.md"
                for f in result.findings
            ),
        )

    def test_codex_nested_agents_md_warning(self) -> None:
        (self.root / "src").mkdir(exist_ok=True)
        (self.root / "src/AGENTS.md").write_text("# Subtree instructions\n\nNon-redirecting.\n", encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(
                f.check == "layering"
                and f.severity == "WARNING"
                and "conflicting" in f.message.lower()
                and f.path == "src/AGENTS.md"
                for f in result.findings
            ),
        )

    def test_jetbrains_no_instructions_error(self) -> None:
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        manifest["surfaces"] = ["jetbrains"]
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        (self.root / ".github/copilot-instructions.md").unlink()
        result = audit.audit(self.root)
        self.assertTrue(
            any(
                f.check == "layering" and f.severity == "ERROR" and "jetbrains" in f.message.lower()
                for f in result.findings
            ),
        )

    def test_mcp_cross_runtime_parity_warning(self) -> None:
        """Server with different command in .mcp.json and .vscode/mcp.json."""
        (self.root / ".mcp.json").write_text(
            '{"mcpServers": {"srv": {"command": "python", "args": ["a.py"]}}}',
            encoding="utf-8",
        )
        (self.root / ".vscode").mkdir(exist_ok=True)
        (self.root / ".vscode/mcp.json").write_text(
            '{"servers": {"srv": {"type": "stdio", "command": "node", "args": ["a.js"]}}}',
            encoding="utf-8",
        )
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check == "mcp" and "differ" in f.message.lower() and "srv" in f.message for f in result.findings),
        )

    def test_parity_deterministic_content_mismatch(self) -> None:
        """AGENTS.md with correct marker but wrong content is flagged."""
        (self.root / "AGENTS.md").write_text(
            f"<!-- {audit.OWNERSHIP_MARKER}. Do not edit directly"
            " — update CLAUDE.md instead. -->\n\n"
            "# WRONG NAME\n\nDifferent content.\n",
            encoding="utf-8",
        )
        result = audit.audit(self.root)
        self.assertTrue(
            any(
                f.check == "parity" and f.severity == "ERROR" and "deterministic" in f.message.lower()
                for f in result.findings
            ),
        )

    def test_parity_copilot_instructions_drift(self) -> None:
        """copilot-instructions.md with marker but wrong sections is flagged."""
        # Remove the hash so the deterministic content comparison is reached
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        for artifact in manifest["artifacts"]:
            if artifact["path"] == ".github/copilot-instructions.md":
                artifact.pop("hash", None)
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        (self.root / ".github/copilot-instructions.md").write_text(
            f"# Custom Title\n\n"
            f"> {audit.OWNERSHIP_MARKER}. Do not edit directly"
            " — update CLAUDE.md instead.\n\n"
            "## Overview\n\nCompletely different content.\n",
            encoding="utf-8",
        )
        result = audit.audit(self.root)
        self.assertTrue(
            any(
                f.check == "parity"
                and f.severity == "ERROR"
                and f.path == ".github/copilot-instructions.md"
                and "sections" in f.message.lower()
                for f in result.findings
            ),
        )

    def test_parity_copilot_instructions_custom_title_passes(self) -> None:
        """Custom title with correct sections should NOT trigger parity error."""
        # Remove the hash so the deterministic content comparison is reached
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        for artifact in manifest["artifacts"]:
            if artifact["path"] == ".github/copilot-instructions.md":
                artifact.pop("hash", None)
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        # Rewrite with a custom title but keep the same sections from CLAUDE.md
        claude_content = audit.read_text(self.root, self.root / "CLAUDE.md")
        sections = audit._extract_sections(claude_content, audit.DEFAULT_COPILOT_SECTIONS)
        (self.root / ".github/copilot-instructions.md").write_text(
            f"# Totally Custom Title\n\n{audit.COPILOT_BANNER}\n\n{sections}\n",
            encoding="utf-8",
        )
        result = audit.audit(self.root)
        parity_errors = [
            f
            for f in result.findings
            if f.check == "parity" and f.severity == "ERROR" and f.path == ".github/copilot-instructions.md"
        ]
        self.assertEqual(0, len(parity_errors), parity_errors)

    def test_a_heading_inside_a_code_fence_does_not_split_a_section(self) -> None:
        claude_content = (
            "# CLAUDE.md\n\n"
            "## Overview\n\nAn example:\n\n```markdown\n## Not a heading\n\nStill the overview.\n```\n\n"
            "~~~\n## Nor this\n~~~\n\nEnd of the overview.\n\n"
            "## Formatting Rules\n\nUse tabs.\n"
        )
        self.assertEqual(
            "## Overview\n\nAn example:\n\n```markdown\n## Not a heading\n\nStill the overview.\n```\n\n"
            "~~~\n## Nor this\n~~~\n\nEnd of the overview.",
            audit._extract_sections(claude_content, ["Overview"]),
        )
        self.assertEqual("", audit._extract_sections(claude_content, ["Not a heading", "Nor this"]))

    def test_a_heading_a_container_holds_or_a_comment_hides_does_not_split_a_section(self) -> None:
        claude_content = (
            "# CLAUDE.md\n\n## Overview\n\n- Notes\n  ## Not a section\n\n> ## Nor this\n\n<!--\n## Hidden\n-->\n\n"
            "End of the overview.\n\n## Formatting Rules\n\nUse tabs.\n"
        )
        self.assertEqual(
            "## Overview\n\n- Notes\n  ## Not a section\n\n> ## Nor this\n\n<!--\n## Hidden\n-->\n\n"
            "End of the overview.",
            audit._extract_sections(claude_content, ["Overview"]),
        )
        self.assertEqual("", audit._extract_sections(claude_content, ["Not a section", "Nor this", "Hidden"]))

    def test_a_projected_section_starts_and_ends_only_where_the_generator_reads_one(self) -> None:
        # The generator reads each line that `^## (.+)$` matches as a section's heading, its name the rest stripped, so
        # a `# ` heading stays inside the section before it, and so does a level-two heading written indented or with
        # a tab after its marks, while a closing run of marks is part of the name. The projection is compared with the
        # generator's, so reading any of these otherwise would report a parity error regenerating cannot clear.
        claude_content = (
            "# CLAUDE.md\n\n## Overview\n\nUse tabs.\n\n# Appendix\n\nStill the overview.\n\n  ## Indented\n\n"
            "##\tTabbed\n\n## Closed ##\n\nText.\n"
        )
        self.assertEqual(
            "## Overview\n\nUse tabs.\n\n# Appendix\n\nStill the overview.\n\n  ## Indented\n\n##\tTabbed",
            audit._extract_sections(claude_content, ["Overview"]),
        )
        self.assertEqual("## Closed ##\n\nText.", audit._extract_sections(claude_content, ["Closed ##"]))
        self.assertEqual("", audit._extract_sections(claude_content, ["Appendix", "Indented", "Tabbed", "Closed"]))

    def test_parity_uses_manifest_declared_copilot_sections(self) -> None:
        manifest_path = self.root / ".github/ai-config-manifest.json"
        manifest = json.loads(audit.read_text(self.root, manifest_path))
        manifest["copilot_sections"] = ["Overview", "Maintaining AI Agent Config"]
        for artifact in manifest["artifacts"]:
            if artifact["path"] == ".github/copilot-instructions.md":
                artifact.pop("hash", None)
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

        claude_content = audit.read_text(self.root, self.root / "CLAUDE.md")
        sections = audit._extract_sections(claude_content, manifest["copilot_sections"])
        (self.root / ".github/copilot-instructions.md").write_text(
            f"# Custom Title\n\n{audit.COPILOT_BANNER}\n\n{sections}\n",
            encoding="utf-8",
        )

        result = audit.audit(self.root)
        parity_errors = [
            finding
            for finding in result.findings
            if finding.check == "parity"
            and finding.severity == "ERROR"
            and finding.path == ".github/copilot-instructions.md"
        ]
        self.assertEqual([], parity_errors)


# ---------------------------------------------------------------------------
# Behavioral constraints tests
# ---------------------------------------------------------------------------


class BehavioralConstraintTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        _setup_conforming_repo(self.root)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_never_disable_present(self) -> None:
        result = audit.audit(self.root)
        behavioral_warnings = [f for f in result.findings if f.check == "behavioral" and "never" in f.message.lower()]
        self.assertEqual(0, len(behavioral_warnings))

    def test_never_disable_missing(self) -> None:
        (self.root / "CLAUDE.md").write_text(
            "# CLAUDE.md\n\n## Overview\n\nNo constraints here.\n\n"
            "## Maintaining AI Agent Config\n\nRun the generator.\n",
            encoding="utf-8",
        )
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check == "behavioral" and "never" in f.message.lower() for f in result.findings),
        )

    def test_workaround_rule_missing_and_present(self) -> None:
        body = (
            "# CLAUDE.md\n\n## Overview\n\nNever disable anything. Coverage 80%.\n\n"
            "## Maintaining AI Agent Config\n\nRun the generator.\n"
        )

        def workaround_warnings() -> list[audit.Finding]:
            return [
                f for f in audit.audit(self.root).findings if f.check == "behavioral" and "workarounds" in f.message
            ]

        (self.root / "CLAUDE.md").write_text(body, encoding="utf-8")
        self.assertEqual(1, len(workaround_warnings()))
        (self.root / "CLAUDE.md").write_text(
            body + "\nNever work around a failing check; finish the change instead.\n",
            encoding="utf-8",
        )
        self.assertEqual([], workaround_warnings())

    def test_quality_threshold_missing(self) -> None:
        (self.root / "CLAUDE.md").write_text(
            "# CLAUDE.md\n\n## Overview\n\nNo thresholds.\n\n"
            "## Maintaining AI Agent Config\n\nRun the generator.\n\n"
            "Never disable anything.\n",
            encoding="utf-8",
        )
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check == "behavioral" and "quality gate" in f.message.lower() for f in result.findings),
        )

    def test_quality_gate_requires_an_actual_gate(self) -> None:
        base = "# CLAUDE.md\n\n## Maintaining AI Agent Config\n\nRun the generator.\n\nNever disable anything.\n\n"

        def gate_warnings(text: str) -> list[audit.Finding]:
            (self.root / "CLAUDE.md").write_text(base + text + "\n", encoding="utf-8")
            return [
                f
                for f in audit.audit(self.root).findings
                if f.check == "behavioral" and "quality gate" in f.message.lower()
            ]

        for gate in (
            "Line coverage must stay at or above 85%.",
            "We require 90.5% branch coverage.",
            "Run `shellcheck --severity=warning` on every script.",
            "Treat warnings as errors.",
            "Build with TreatWarningsAsErrors enabled.",
            "Run eslint --max-warnings 0.",
            "Finish the change so every check passes.",
            "All required tests must pass before merging.",
        ):
            with self.subTest(gate=gate):
                self.assertEqual([], gate_warnings(gate))
        for not_a_gate in (
            "Answer 100% of questions politely.",
            "Coverage reports are published weekly.",
            "Checks run in CI.",
        ):
            with self.subTest(not_a_gate=not_a_gate):
                self.assertEqual(1, len(gate_warnings(not_a_gate)))

    def test_the_rules_are_read_without_the_block_comments_claude_code_strips(self) -> None:
        # The memory page, "How CLAUDE.md files load": "Block-level HTML comments (<!-- maintainer notes -->) in
        # CLAUDE.md files are stripped before the content is injected into Claude's context", and "Comments inside
        # code blocks are preserved". The rules a block comment holds are not the agent's.
        rules = "Never disable a failing check.\nNever work around a failing check.\nEvery check must pass.\n"
        base = "# CLAUDE.md\n\n## Maintaining AI Agent Config\n\nRun the generator.\n\n"

        def warnings(text: str) -> list[str]:
            (self.root / "CLAUDE.md").write_text(base + text, encoding="utf-8")
            return [f.message for f in audit.audit(self.root).findings if f.check == "behavioral"]

        every_rule_missing = [
            "No 'never disable/suppress' rule found",
            "No rule forbidding workarounds for failing checks "
            "(skip or expected-failure markers, weakened gates, TODO comments)",
            "No quality gate found (a coverage threshold, a lint severity level, or a rule that every check must pass)",
        ]
        self.assertEqual(every_rule_missing, warnings(f"<!--\n{rules}-->\n"))
        self.assertEqual(every_rule_missing, warnings(f"Overview.\n\n<!-- {rules} -->\n\nMore.\n"))
        # marked v15.0.0 ends a heading at its line, and a paragraph (its paragraph rule's html interruption) and a
        # list item (its list tokenizer's htmlBeginRegex) at a line that opens with <!--, so a comment on the line
        # right after one is a block of its own, and so is one after such a comment, with the walk read on past it.
        for before in ("## Rules\n", "Overview.\n", "- Run the generator.\n"):
            with self.subTest(before=before):
                self.assertEqual(every_rule_missing, warnings(f"{before}<!--\n{rules}-->\n"))
        self.assertEqual(every_rule_missing, warnings(f"## Rules\n<!-- a -->\n<!--\n{rules}-->\n\n<!-- {rules} -->\n"))
        # A comment the agent sees, inside code, holds rules it reads; so does the text a block comment's line holds
        # after its -->.
        self.assertEqual([], warnings(f"```text\n<!--\n{rules}-->\n```\n"))
        self.assertEqual([], warnings(f"<!-- notes --> {rules}"))
        # Where the audit does not read the comment as Claude Code's lexer surely does, it keeps the text, so a rule
        # there is never reported missing: a comment that does not close, one under a line the reader does not read
        # surely, such as an HTML tag's, which the comment may continue, and one within a line.
        self.assertEqual([], warnings(f"<!--\n{rules}"))
        self.assertEqual([], warnings(f"<b>\n<!--\n{rules}-->\n"))
        self.assertEqual([], warnings(f"Overview <!-- {rules.replace(chr(10), ' ')} --> text.\n"))

    def test_the_injected_text_is_the_file_without_its_block_comments(self) -> None:
        cases = {
            "<!-- a -->\nkept\n": "\nkept\n",
            "<!-- a --> b <!-- c -->\nkept\n": " b \nkept\n",
            "kept\n\n<!--\na\n-->\n": "kept\n\n\n",
            "\ufeff<!-- a -->\nkept\n": "\nkept\n",
            "```\n<!-- a -->\n```\n": "```\n<!-- a -->\n```\n",
            "kept <!-- a -->\n": "kept <!-- a -->\n",
            "<!-- open\nkept\n": "<!-- open\nkept\n",
            "# T\n<!-- a -->\nkept\n": "# T\n\nkept\n",
            "kept\n<!--\na\n-->\n": "kept\n\n",
            "- kept\n<!-- a -->\n": "- kept\n\n",
            "<b>\n<!-- a -->\n": "<b>\n<!-- a -->\n",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(expected, audit.claude_injected_text(text))


# ---------------------------------------------------------------------------
# Collision tests
# ---------------------------------------------------------------------------


class CollisionTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        _setup_conforming_repo(self.root)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_user_authored_agents_md_collision(self) -> None:
        (self.root / "AGENTS.md").write_text("# My custom AGENTS.md\n\nUser content.\n", encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check == "collision" and "AGENTS.md" in (f.path or "") for f in result.findings),
        )

    def test_user_authored_copilot_instructions_collision(self) -> None:
        (self.root / ".github/copilot-instructions.md").write_text(
            "# My custom instructions\n\nUser content.\n", encoding="utf-8"
        )
        result = audit.audit(self.root)
        self.assertIn(
            (
                "ERROR",
                "collision",
                ".github/copilot-instructions.md",
                "User-authored copilot-instructions.md would conflict with generated projection",
            ),
            [(f.severity, f.check, f.path, f.message) for f in result.findings],
        )
        marked = f"# Instructions\n\n> {OWNERSHIP}.\n"
        (self.root / ".github/copilot-instructions.md").write_text(marked, encoding="utf-8")
        self.assertEqual([], [f for f in audit.audit(self.root).findings if f.check == "collision"])


# The "Built-in agents" table of Copilot CLI's command reference, typed here rather than read from the constant under
# test: https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-command-reference#built-in-agents
BUILT_IN_AGENTS = ("code-review", "explore", "general-purpose", "research", "rubber-duck", "security-review", "task")


def builtin_collision(name: str) -> str:
    return (
        f"Custom agent '{name}' takes the name of a Copilot CLI built-in agent, which delegating to '{name}' always "
        "runs, so Copilot CLI never offers this agent to the model; rename it"
    )


class BuiltInAgentCollisionTests(unittest.TestCase):
    """Copilot CLI's changelog: a custom agent that shares a built-in agent's name is not offered to the model, since
    delegating to that name always runs the built-in agent. Its name is its name field, else its ID, in its own case."""

    def test_the_catalogue_is_the_command_references_built_in_agents(self) -> None:
        self.assertEqual(frozenset(BUILT_IN_AGENTS), audit.COPILOT_BUILTIN_AGENTS)

    def test_a_custom_agent_whose_id_is_any_built_in_agents_collides_in_both_folders(self) -> None:
        for name in BUILT_IN_AGENTS:
            with self.subTest(name=name):
                self.assertEqual(
                    [
                        ("ERROR", "collision", f".github/agents/{name}.agent.md", builtin_collision(name)),
                        ("ERROR", "collision", f".claude/agents/{name}.md", builtin_collision(name)),
                    ],
                    runtime_rows(
                        {
                            f".github/agents/{name}.agent.md": "---\ndescription: Mine.\n---\n",
                            f".claude/agents/{name}.md": f"---\nname: {name}\ndescription: Mine.\n---\n",
                        },
                        ("collision",),
                    ),
                )

    def test_the_name_field_collides_and_the_id_it_replaces_does_not(self) -> None:
        self.assertEqual(
            [
                ("ERROR", "collision", ".github/agents/helper.agent.md", builtin_collision("explore")),
                ("ERROR", "collision", ".claude/agents/reviewer.md", builtin_collision("task")),
            ],
            runtime_rows(
                {
                    # Named explore and task, whatever their files are called.
                    ".github/agents/helper.agent.md": "---\nname: explore\ndescription: Mine.\n---\n",
                    ".claude/agents/reviewer.md": "---\nname: task\ndescription: Mine.\n---\n",
                    # Named reviewer and helper: the name field, not the file, is what Copilot CLI offers.
                    ".github/agents/research.agent.md": "---\nname: reviewer\ndescription: Mine.\n---\n",
                    ".claude/agents/code-review.md": "---\nname: helper\ndescription: Mine.\n---\n",
                },
                ("collision",),
            ),
        )

    def test_a_name_in_another_case_does_not_collide(self) -> None:
        self.assertEqual(
            [],
            runtime_rows(
                {
                    ".github/agents/Explore.agent.md": "---\ndescription: Mine.\n---\n",
                    ".github/agents/other.agent.md": "---\nname: Code-Review\ndescription: Mine.\n---\n",
                    ".claude/agents/task.md": "---\nname: TASK\ndescription: Mine.\n---\n",
                },
                ("collision",),
            ),
        )

    def test_an_agent_in_a_subfolder_takes_the_folder_into_its_id(self) -> None:
        # Copilot's custom-agents page: an agent in a subdirectory of agents includes the subdirectory name in its ID,
        # the separator replaced with --, so team/explore.agent.md is team--explore, which no built-in agent is.
        self.assertEqual(
            [
                ("ERROR", "collision", ".github/agents/team/named.agent.md", builtin_collision("task")),
                ("ERROR", "collision", ".claude/agents/deep/er/reviewer.md", builtin_collision("research")),
            ],
            runtime_rows(
                {
                    ".github/agents/team/explore.agent.md": "---\ndescription: Mine.\n---\n",
                    ".github/agents/team/named.agent.md": "---\nname: task\ndescription: Mine.\n---\n",
                    ".claude/agents/deep/er/reviewer.md": "---\nname: research\ndescription: Mine.\n---\n",
                },
                ("collision",),
            ),
        )

    def test_the_id_of_an_agent_in_a_subfolder_joins_its_folders_with_two_hyphens(self) -> None:
        agents = Path("repo/.github/agents")
        self.assertEqual("team--reviewer", audit._agent_id(agents, agents / "team/reviewer.agent.md"))
        self.assertEqual("a--b--c", audit._agent_id(agents, agents / "a/b/c.md"))
        self.assertEqual("reviewer", audit._agent_id(agents, agents / "reviewer.md"))

    def test_an_id_a_subfolder_gives_characters_copilot_does_not_take_is_an_error(self) -> None:
        self.assertEqual(
            [
                (
                    "ERROR",
                    "copilot-agent",
                    ".github/agents/my team/reviewer.agent.md",
                    "Custom agent ID 'my team--reviewer', which Copilot takes from the file's path, holds characters "
                    "other than letters, digits, '.', '_', and '-'",
                )
            ],
            runtime_rows(
                {
                    ".github/agents/my team/reviewer.agent.md": "---\ndescription: Mine.\n---\n",
                    ".github/agents/team/reviewer.agent.md": "---\ndescription: Mine.\n---\n",
                },
                ("copilot-agent",),
            ),
        )

    def test_an_agent_in_a_subfolder_is_checked_like_one_at_the_top(self) -> None:
        self.assertEqual(
            [
                (
                    "ERROR",
                    "copilot-agent",
                    ".github/agents/team/reviewer.agent.md",
                    "Agent frontmatter requires description",
                ),
                ("ERROR", "copilot-agent", ".github/agents/team/reviewer.agent.md", "infer must be a boolean"),
                ("ERROR", "claude-agent", ".claude/agents/team/unnamed.md", "Agent frontmatter requires name"),
            ],
            runtime_rows(
                {
                    ".github/agents/team/reviewer.agent.md": "---\ninfer: sometimes\n---\n",
                    ".claude/agents/team/unnamed.md": "---\ndescription: Mine.\n---\n",
                    ".claude/agents/team/notes.txt": "not an agent",
                },
                ("copilot-agent", "claude-agent"),
            ),
        )

    def test_an_empty_name_falls_back_to_the_id(self) -> None:
        self.assertEqual(
            [("ERROR", "collision", ".github/agents/rubber-duck.agent.md", builtin_collision("rubber-duck"))],
            runtime_rows(
                {".github/agents/rubber-duck.agent.md": '---\nname: ""\ndescription: Mine.\n---\n'}, ("collision",)
            ),
        )


# ---------------------------------------------------------------------------
# Copilot configuration, provenance, and scope tests
# ---------------------------------------------------------------------------


class FinderStoreTests(unittest.TestCase):
    """The `.DS_Store` macOS Finder writes into each folder it opens is no agent, skill, or instruction file of the
    repository's, so an agents folder Finder has opened is audited as if it were not there."""

    # Finder's header, written out rather than taken from ds_store, so the audit is held to the bytes Finder writes.
    FINDERS = b"\x00\x00\x00\x01Bud1" + b"\x00\x00\x10\x00" + b"\x00" * 16
    FILES: ClassVar[dict[str, str | bytes]] = {
        "AGENTS.md": "See CLAUDE.md.\n",
        "CLAUDE.md": "# Project\n",
        ".github/agents/reviewer.agent.md": "---\ndescription: Reviews.\n---\nReview.\n",
        ".claude/agents/helper.md": "---\nname: helper\ndescription: Helps.\n---\nHelp.\n",
    }

    def test_a_ds_store_finder_wrote_in_an_agents_folder_draws_no_finding(self) -> None:
        stores = (".github/agents/.DS_Store", ".claude/agents/.DS_Store", ".github/.DS_Store", ".DS_Store")
        with tempfile.TemporaryDirectory() as clean, tempfile.TemporaryDirectory() as opened:
            _write_fixture(Path(clean), self.FILES)
            _write_fixture(Path(opened), {**self.FILES, **dict.fromkeys(stores, self.FINDERS)})
            (Path(clean) / ".git").mkdir()
            (Path(opened) / ".git").mkdir()
            expected = _finding_rows(audit.audit(Path(clean)).findings)
            self.assertEqual(expected, _finding_rows(audit.audit(Path(opened)).findings))

    def test_any_other_ds_store_in_an_agents_folder_is_still_judged_as_an_agent(self) -> None:
        self.assertEqual(
            [("ERROR", "copilot-agent", ".github/agents/.DS_Store")],
            [
                row[:3]
                for row in runtime_rows(
                    {**self.FILES, ".github/agents/.DS_Store": "my own notes, long enough to hold a header\n"},
                    ("copilot-agent",),
                )
            ],
        )


class CopilotConfigurationTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        _setup_conforming_repo(self.root)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def _manifest(self) -> dict[str, Any]:
        path = self.root / ".github/ai-config-manifest.json"
        manifest: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return manifest

    def _name_findings(self, name: str) -> dict[str, list[tuple[str, str, str]]]:
        """The findings for a skill named `name` in a folder named review-helper, in each folder a runtime reads."""
        folders = (".github/skills", ".claude/skills", ".agents/skills", ".copilot/skills")
        for folder in folders:
            _write_fixture(self.root, {f"{folder}/review-helper/SKILL.md": f"---\nname: {name}\ndescription: d\n---\n"})
        found = audit.check_copilot_configuration(self.root, {})
        return {
            folder: [(f.severity, f.check, f.message) for f in found if f.path == f"{folder}/review-helper/SKILL.md"]
            for folder in folders
        }

    def test_a_name_that_differs_from_its_folder_is_an_error_only_where_codex_reads_it(self) -> None:
        # Copilot's add-skills page: the name "typically" matches its directory; Claude Code's skills page defaults it
        # to the directory's name; the Agent Skills specification, which Codex's skills page builds on, requires it.
        codex = "Skill name must match its directory, as the Agent Skills specification Codex builds on requires"
        self.assertEqual(
            {
                ".github/skills": [],
                ".claude/skills": [],
                ".agents/skills": [("ERROR", "codex-skill", codex)],
                ".copilot/skills": [],
            },
            self._name_findings("reviewer"),
        )
        self.assertEqual(
            {".github/skills": [], ".claude/skills": [], ".agents/skills": [], ".copilot/skills": []},
            self._name_findings("review-helper"),
        )

    def test_a_name_copilot_cannot_read_is_an_error_in_every_folder_it_reads(self) -> None:
        # Copilot's add-skills page: the name "must be lowercase, using hyphens for spaces", whatever its folder.
        lowercase = ("ERROR", "copilot-skill", "Skill name must be lowercase hyphenated")
        found = self._name_findings("Review_Helper")
        self.assertEqual([lowercase], found[".github/skills"])
        self.assertEqual([lowercase], found[".claude/skills"])
        self.assertIn(lowercase, found[".agents/skills"])
        # Copilot CLI loads a trusted workspace's .copilot/skills as project skills (its changelog), by its own rules.
        self.assertEqual([lowercase], found[".copilot/skills"])

    def _write_manifest(self, manifest: dict[str, object]) -> None:
        (self.root / ".github/ai-config-manifest.json").write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
        )

    def test_agent_frontmatter_target_and_tools_validated(self) -> None:
        path = self.root / ".github/agents/reviewer.agent.md"
        path.parent.mkdir(parents=True)
        path.write_text(
            "---\ndescription: Review changes\ntarget: invalid\ntools: [read, [edit]]\n---\n",
            encoding="utf-8",
        )
        result = audit.audit(self.root)
        self.assertTrue(any(f.check == "copilot-agent" and "target must" in f.message for f in result.findings))
        self.assertTrue(any(f.check == "copilot-agent" and "tools must" in f.message for f in result.findings))

    def test_an_empty_tools_list_disables_every_tool_and_an_empty_value_is_an_error(self) -> None:
        # GitHub's custom-agents configuration reference: an empty list disables all tools, and an unset tools
        # property enables all of them. An empty value is neither: YAML reads it as unset, which enables every tool,
        # while its author may have meant none, so it stays an error that names both ways of saying it.
        empty = "tools must not be empty; write [] to disable every tool, or omit tools to enable every tool"
        cases = {
            "---\ndescription: d\ntools: []\n---\n": [],
            "---\ndescription: d\ntools: [] # none\n---\n": [],
            "---\ndescription: d\ntools:\n---\n": [(None, empty)],
            '---\ndescription: d\ntools: ""\n---\n': [(None, empty)],
            "---\ndescription: d\ntools: ''\n---\n": [(None, empty)],
            "---\ndescription: d\ntools: # none\n---\n": [(None, empty)],
        }
        agent = self.root / ".github/agents/demo.agent.md"
        agent.parent.mkdir(parents=True)
        for text, expected in cases.items():
            with self.subTest(text=text):
                agent.write_text(text, encoding="utf-8")
                found = audit._validate_agent(agent, self.root, agent.parent)
                self.assertEqual(expected, [(finding.line, finding.message) for finding in found])

    def test_an_empty_allowed_tools_list_is_an_error_like_an_empty_value(self) -> None:
        empty = [(None, "allowed-tools must not be empty")]
        cases = {
            "---\nname: demo\ndescription: d\nallowed-tools: []\n---\n": empty,
            "---\nname: demo\ndescription: d\nallowed-tools:\n---\n": empty,
            '---\nname: demo\ndescription: d\nallowed-tools: ""\n---\n': empty,
            "---\nname: demo\ndescription: d\nallowed-tools: # none\n---\n": empty,
            "---\nname: demo\ndescription: d\nallowed-tools: [Read]\n---\n": [],
            "---\nname: demo\ndescription: d\nallowed-tools: Read Grep\n---\n": [],
        }
        skill = self.root / ".github/skills/demo/SKILL.md"
        skill.parent.mkdir(parents=True)
        for text, expected in cases.items():
            with self.subTest(text=text):
                skill.write_text(text, encoding="utf-8")
                found = audit._validate_skill(skill, self.root)
                self.assertEqual(expected, [(finding.line, finding.message) for finding in found])

    def test_a_trailing_comment_is_not_part_of_a_plain_value(self) -> None:
        # YAML ends a plain scalar at a space followed by #, so the comment is never part of the value.
        cases = {
            "---\nname: demo # the directory's name\n---\n": "demo",
            "---\nname: see #42 # issue\n---\n": "see",
            "---\nname: a#b\n---\n": "a#b",
            "---\nname: # nothing\n---\n": "",
            "---\nname: *bold* text # kept as written\n---\n": "*bold* text",
            '---\nname: "a # b" # quoted\n---\n': "a # b",
            "---\nname: [a, b] # list\n---\n": ["a", "b"],
            "---\nname: > # folded\n  long\n  text\n---\n": "long text\n",
            "---\nname: # list follows\n  - a\n  - b\n---\n": ["a", "b"],
        }
        skill = self.root / ".github/skills/demo/SKILL.md"
        skill.parent.mkdir(parents=True)
        for text, expected in cases.items():
            with self.subTest(text=text):
                skill.write_text(text, encoding="utf-8")
                values, found = audit._frontmatter(self.root, skill)
                self.assertEqual(expected, values["name"])
                self.assertEqual([], found)
        agent = self.root / ".github/agents/demo.agent.md"
        agent.parent.mkdir(parents=True)
        agent.write_text(
            "---\ndescription: d # what it does\ntarget: vscode # editor only\ninfer: false # never\n"
            "modelPolicy: required # pinned\n---\n",
            encoding="utf-8",
        )
        self.assertEqual([], audit._validate_agent(agent, self.root, agent.parent))

    def test_frontmatter_the_shared_reader_would_accept_or_refuse_is_judged_line_by_line(self) -> None:
        # Pinned while _frontmatter keeps its own line walk beside ejryan89-skill-core's reader; see the comment above
        # it.
        unreadable = "Frontmatter must use key: value entries, block scalars, block lists, or nested mappings"
        mismatch = "Skill name must be lowercase hyphenated"
        cases = {
            '---\nname: "demo"\ndescription: d\n---\n': [],
            "---\nname: 'demo' # quoted\ndescription: 'it''s'\n---\n": [],
            '---\nname: "dem\ndescription: d\n---\n': [
                (2, "Frontmatter entry cannot be read as YAML: name: a double-quoted value is not closed"),
                (None, mismatch),
            ],
            "---\nname: demo\ndescription: >-\n  long\n  text\n---\n": [],
            "---\nname: demo\ndescription: d\nmetadata:\n  author: x\n  tags:\n    - a\n---\n": [],
            "---\nname: demo\ndescription: d\nmetadata:\n    author: x\n  version: 1\n---\n": [(6, unreadable)],
            "---\nname: demo\ndescription: d\nlicense:\n  MIT\n---\n": [],
            "---\nname: demo\ndescription: d\n  more\n---\n": [],
            "---\nname: demo\ndescription: d\nlicense: MIT\n- x\n---\n": [(5, unreadable)],
            "---\nname: demo\ndescription: *bold* text\n---\n": [],
            "---\nname: demo\nname: demo\ndescription: d\n---\n": [(3, "Duplicate frontmatter key 'name'")],
            "---\nname: demo\ndescription: d\nallowed-tools: []\n---\n": [(None, "allowed-tools must not be empty")],
            "---\nname: demo\ndescription: d\nargument-hint: [pr] [flag]\n---\n": [],
        }
        skill = self.root / ".github/skills/demo/SKILL.md"
        skill.parent.mkdir(parents=True)
        for text, expected in cases.items():
            with self.subTest(text=text):
                skill.write_text(text, encoding="utf-8")
                found = audit._validate_skill(skill, self.root)
                self.assertEqual(expected, [(finding.line, finding.message) for finding in found])
        tools_shape = "tools must be a list of tool names or a comma-separated string"
        agents = {
            "---\ndescription: d\ntools: [read, edit]\n---\n": [],
            '---\ndescription: d\ntools: ["read", "edit"]\n---\n': [],
            "---\ndescription: d\ntools: ['read', 'custom-mcp/tool-1']\n---\n": [],
            "---\ndescription: d\ntools: [read, [edit]]\n---\n": [(None, tools_shape)],
            "---\ndescription: d\ntools:\n  - read\n  - 'edit'\n---\n": [],
            "---\ndescription: d\ntools:\n- read\n- edit\n---\n": [],
            "---\ndescription: d\ntools:\n  - read\n  edit\n---\n": [(5, unreadable), (None, tools_shape)],
            "---\ndescription: d\ntools:\n  - read: x\n---\n": [(None, tools_shape)],
            "---\ndescription: d\ntools:\n  - 'read\n---\n": [
                (3, "Frontmatter entry cannot be read as YAML: tools: a single-quoted value is not closed"),
                (None, tools_shape),
            ],
            "---\ndescription: d\ntools:\n  read: x\n---\n": [(None, tools_shape)],
            "---\ndescription: d\ntools:\n---\n": [
                (None, "tools must not be empty; write [] to disable every tool, or omit tools to enable every tool")
            ],
            "---\ndescription: d\ntools: []\n---\n": [],
            '---\ndescription: d\ntools: [read, ""]\n---\n': [(None, tools_shape)],
            "---\ndescription: d\ntarget: [vscode]\ninfer: [true]\n---\n": [
                (None, "target must be 'vscode' or 'github-copilot'"),
                (None, "infer must be a boolean"),
            ],
            "---\ndescription: d\nmcp-servers:\n  custom:\n    type: 'local'\n    tools: ['*']\n---\n": [],
        }
        agent = self.root / ".github/agents/demo.agent.md"
        agent.parent.mkdir(parents=True)
        for text, expected in agents.items():
            with self.subTest(text=text):
                agent.write_text(text, encoding="utf-8")
                found = audit._validate_agent(agent, self.root, agent.parent)
                self.assertEqual(expected, [(finding.line, finding.message) for finding in found])

    def test_quoted_scalars_lists_and_nested_mappings_are_read_as_yaml_reads_them(self) -> None:
        cases = {
            '---\nname: "de\\"mo"\n---\n': 'de"mo',
            "---\nname: 'it''s' # comment\n---\n": "it's",
            "---\nname: [a, 'b', \"c\"]\n---\n": ["a", "b", "c"],
            "---\nname: [a] [b]\n---\n": "[a] [b]",
            "---\nname:\n  - a\n\n  - 'b'\n---\n": ["a", "b"],
            "---\nname:\n- a\n# note\n- b\n---\n": ["a", "b"],
            "---\nname:\n  author: x\n  tags:\n    - a\n---\n": audit.NESTED,
            "---\nname:\n  - a: x\n    b: y\n---\n": audit.NESTED,
            "---\nname: d\n  more\n---\n": "d more",
            "---\nname:\n---\n": "",
        }
        skill = self.root / ".github/skills/demo/SKILL.md"
        skill.parent.mkdir(parents=True)
        for text, expected in cases.items():
            with self.subTest(text=text):
                skill.write_text(text, encoding="utf-8")
                values, found = audit._frontmatter(self.root, skill)
                self.assertEqual(expected, values["name"])
                self.assertEqual([], found)

    def test_block_scalars_are_read_as_yaml_reads_them(self) -> None:
        # Copilot's skill documentation and the Agent Skills specification define the frontmatter as YAML.
        cases = {
            "---\ndescription: >-\n  long\n  text\n---\n": ("long text", []),
            "---\ndescription: >\n  long\n\n  text\n---\n": ("long\ntext\n", []),
            "---\ndescription: >-\n  long\n    code\n  text\n---\n": ("long\n  code\ntext", []),
            "---\ndescription: |\n  long\n  text\n---\n": ("long\ntext\n", []),
            "---\ndescription: |+2\n    long\n\n---\n": ("  long\n\n", []),
            "---\ndescription: >2-\n   long\n---\n": (" long", []),
            "---\ndescription: >-\nname: demo\n---\n": ("", []),
            "---\ndescription: >-\n  long\nnot an entry\n---\n": (
                "long",
                [(4, "Frontmatter must use key: value entries, block scalars, block lists, or nested mappings")],
            ),
        }
        skill = self.root / ".github/skills/demo/SKILL.md"
        skill.parent.mkdir(parents=True)
        for text, (description, expected) in cases.items():
            with self.subTest(text=text):
                skill.write_text(text, encoding="utf-8")
                values, found = audit._frontmatter(self.root, skill)
                self.assertEqual(description, values["description"])
                self.assertEqual(expected, [(finding.line, finding.message) for finding in found])

    def test_a_line_breaks_only_where_yaml_breaks_one(self) -> None:
        # str.splitlines broke the value at a line separator, so it read "one" and called "two" an unreadable entry,
        # shifting every later line number.
        skill = self.root / ".github/skills/demo/SKILL.md"
        skill.parent.mkdir(parents=True)
        for separator in ("\x85", "\u2028", "\u2029"):
            with self.subTest(separator=f"U+{ord(separator):04X}"):
                skill.write_text(f"---\ndescription: one{separator}two\nbad\n---\n", encoding="utf-8")
                values, found = audit._frontmatter(self.root, skill)
                self.assertEqual(f"one{separator}two", values["description"])
                self.assertEqual(
                    [(3, "Frontmatter must use key: value entries, block scalars, block lists, or nested mappings")],
                    [(finding.line, finding.message) for finding in found],
                )

    def test_a_line_is_a_comment_only_where_its_hash_follows_spaces_and_tabs(self) -> None:
        # YAML's blanks before a comment are a space and a tab, so a line whose `#` follows U+00A0, U+3000, or a
        # vertical tab, which str.lstrip skips, is no comment: it is an entry or a value the reader cannot read.
        unreadable = "Frontmatter must use key: value entries, block scalars, block lists, or nested mappings"
        cases = {
            "---\nname: d\n\u00a0# x\n---\n": [3],
            "---\nname: d\n\x0b# x\n---\n": [3],
            "---\nname:\n  \u3000# x\n  - a\n---\n": [2],
            "---\nname:\n  - a\n  \u00a0# x\n  - b\n---\n": [4],
            # The nearest forms the reader reads: a `#` after spaces and a tab is a comment's.
            "---\nname: d\n# x\n---\n": [],
            "---\nname: d\n  \t# x\n---\n": [],
            "---\nname:\n  \t# x\n  - a\n---\n": [],
            "---\nname:\n  - a\n  \t# x\n  - b\n---\n": [],
            "---\n  # x\nname: d\n---\n": [],
            # A letter before `#` is no blank, so the line is an entry the reader cannot read.
            "---\nname: d\nX# x\n---\n": [3],
        }
        skill = self.root / ".github/skills/demo/SKILL.md"
        skill.parent.mkdir(parents=True)
        for text, lines in cases.items():
            with self.subTest(text=text):
                skill.write_text(text, encoding="utf-8")
                _, found = audit._frontmatter(self.root, skill)
                self.assertEqual(lines, [finding.line for finding in found])
                self.assertTrue(all(finding.severity == "ERROR" for finding in found))
        # A key's inline value starts after spaces and tabs alone, so one whose `#` follows U+00A0 is text, as YAML
        # reads it, never a comment.
        for text in ("---\nname: d\ndescription:\u00a0# x\n---\n", "---\nname: d\ndescription: \u00a0# x\n---\n"):
            with self.subTest(text=text):
                skill.write_text(text, encoding="utf-8")
                values, found = audit._frontmatter(self.root, skill)
                self.assertEqual(("\u00a0# x", []), (values["description"], found))
        skill.write_text("---\nname:\n  X# x\n---\n", encoding="utf-8")
        self.assertEqual("X# x", audit._frontmatter(self.root, skill)[0]["name"])
        skill.write_text("---\nname: d\ndescription: # x\n---\n", encoding="utf-8")
        self.assertEqual("", audit._frontmatter(self.root, skill)[0]["description"])
        skill.write_text("---\nname: d\n\u00a0# x\n---\n", encoding="utf-8")
        self.assertEqual([unreadable], [finding.message for finding in audit._frontmatter(self.root, skill)[1]])

    def test_a_line_of_unicode_blanks_is_text_as_yaml_reads_it(self) -> None:
        # YAML's blanks are a space and a tab, so a line holding U+00A0, U+3000, or U+2028, which str.strip takes off,
        # is text to YAML: a line with no key, or a line of the value, never a blank line to skip.
        unreadable = "Frontmatter must use key: value entries, block scalars, block lists, or nested mappings"
        skill = self.root / ".github/skills/demo/SKILL.md"
        skill.parent.mkdir(parents=True)
        errors = {
            # Between two entries.
            "---\nname: probe\n\u00a0\ndescription: probe\n---\n": 3,
            "---\nname: probe\n\u3000\ndescription: probe\n---\n": 3,
            # Between a list's items, at the key's indentation and at the items'.
            "---\nname:\n  - a\n\u00a0\n  - b\n---\n": 4,
            "---\nname:\n  - a\n  \u00a0\n  - b\n---\n": 4,
            # Inside a block scalar, which it ends, and before its first line, which it sets the indentation of.
            "---\ndescription: |\n  one\n\u00a0\n  two\n---\n": 4,
            "---\ndescription: |\n\u00a0\n  one\n---\n": 3,
        }
        for text, line in errors.items():
            with self.subTest(text=text):
                skill.write_text(text, encoding="utf-8")
                _, found = audit._frontmatter(self.root, skill)
                self.assertTrue(found)
                self.assertEqual((line, unreadable), (found[0].line, found[0].message))
                self.assertTrue(all(finding.severity == "ERROR" for finding in found))
        # Each structural reading of an entry's lines takes off YAML's blanks alone, so such a line ends a list where it
        # stands at the key's indentation, is no list item or nested key where the blank comes first, and is no
        # list item among the items; ejryan89-skill-core's reader refuses a plain value it starts. An item whose colon
        # is followed by a Unicode blank is text, never a nested key, so it reaches that reader, which refuses it.
        refused = "Frontmatter entry cannot be read as YAML: "
        every = {
            "---\nname:\n  - a\n\xa0\n  - b\n---\n": [(4, unreadable), (5, unreadable)],
            "---\nname:\n  \xa0- a\n---\n": [(2, refused)],
            "---\nname:\n  - a\n  \xa0- b\n---\n": [(4, unreadable)],
            "---\nname:\n  - \xa0key: v\n---\n": [(2, refused)],
            "---\nname:\n  \xa0key: v\n---\n": [(2, refused)],
            "---\nname:\n  - key:\xa0\n---\n": [(2, refused)],
        }
        for text, expected in every.items():
            with self.subTest(text=text):
                skill.write_text(text, encoding="utf-8")
                _, found = audit._frontmatter(self.root, skill)
                self.assertEqual(
                    expected,
                    [
                        (finding.line, finding.message[: len(message)])
                        for finding, (_, message) in zip(found, expected, strict=False)
                    ],
                )
                self.assertEqual(len(expected), len(found))
        # Indented past its key, the line is a line of the value, kept as YAML keeps it.
        values = {
            # A block scalar's first line that is not blank to YAML sets its indentation.
            "---\ndescription: |\n \xa0\n  one\n---\n": "\xa0\n one\n",
            "---\ndescription: one\n  \u2028\n  two\n---\n": "one \u2028 two",
            "---\ndescription: one\n  \u00a0\n  two\n---\n": "one \u00a0 two",
            "---\ndescription: |\n  one\n  \u3000\n  two\n---\n": "one\n\u3000\ntwo\n",
        }
        for text, value in values.items():
            with self.subTest(text=text):
                skill.write_text(text, encoding="utf-8")
                self.assertEqual(({"description": value}, []), audit._frontmatter(self.root, skill))
        # The nearest forms YAML reads as blank lines: spaces and tabs alone.
        for blank in ("", "  ", "\t", " \t "):
            with self.subTest(blank=blank):
                skill.write_text(f"---\nname: probe\n{blank}\ndescription: |\n  one\n{blank}\n  two\n---\n", "utf-8")
                self.assertEqual(
                    ({"name": "probe", "description": "one\n\ntwo\n"}, []), audit._frontmatter(self.root, skill)
                )
        # A block scalar ejryan89-skill-core refuses is read here, and keeps such a line as text too.
        header = audit.BLOCK_SCALAR_HEADER.fullmatch("|")
        assert header is not None
        self.assertEqual("one\n\u00a0\ntwo\n", audit._block_scalar_value(["  one", "  \u00a0", "  two"], header))
        self.assertEqual("one\n\ntwo\n", audit._block_scalar_value(["  one", " \t", "  two"], header))

    def test_an_empty_block_scalar_description_is_a_missing_description(self) -> None:
        skill = self.root / ".github/skills/demo/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("---\nname: demo\ndescription: >-\n---\n", encoding="utf-8")
        found = audit._validate_skill(skill, self.root)
        self.assertEqual([(None, "Skill frontmatter requires description")], [(f.line, f.message) for f in found])

    def test_the_decision_keeping_the_bespoke_parser_is_stated_beside_it(self) -> None:
        source = Path(audit.__file__).read_text(encoding="utf-8")
        comment = source[: source.index("def _frontmatter(")].rsplit("\n\n", 1)[-1]
        self.assertIn("issues/27", comment)
        self.assertIn("line number", comment)

    def test_agent_filename_and_description_validated(self) -> None:
        path = self.root / ".github/agents/bad name.txt"
        path.parent.mkdir(parents=True)
        path.write_text("---\nname: bad\n---\n", encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(any(f.check == "copilot-agent" and f.severity == "ERROR" for f in result.findings))

    def test_a_conforming_repository_with_yaml_frontmatter_forms_has_no_errors(self) -> None:
        skill = self.root / ".github/skills/demo/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text(
            '---\nname: "demo"\ndescription: Demo.\nmetadata:\n  author: x\n  version: "1.0"\n---\n', encoding="utf-8"
        )
        agent = self.root / ".github/agents/demo.agent.md"
        agent.parent.mkdir(parents=True)
        agent.write_text("---\ndescription: Demo.\ntools:\n  - read\n  - edit\n---\n", encoding="utf-8")
        result = audit.audit(self.root)
        self.assertEqual([], [f for f in result.findings if f.severity == "ERROR"])

    def test_a_custom_agent_named_code_review_collides_and_a_skill_so_named_does_not(self) -> None:
        # GitHub's code review page recommends a review-focused skill directory name such as code-review; only a custom
        # agent takes the ID of Copilot CLI's built-in code-review agent.
        skill = self.root / ".github/skills/code-review/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("---\nname: code-review\ndescription: Review.\n---\n", encoding="utf-8")
        agent = self.root / ".github/agents/code-review.agent.md"
        agent.parent.mkdir(parents=True)
        agent.write_text("---\ndescription: Review.\n---\n", encoding="utf-8")
        result = audit.audit(self.root)
        self.assertEqual(
            [(".github/agents/code-review.agent.md", builtin_collision("code-review"))],
            [(f.path, f.message) for f in result.findings if f.check == "collision"],
        )
        self.assertEqual(
            [], [f for f in result.findings if f.severity == "ERROR" and (f.path or "").startswith(".github/skills/")]
        )

    def test_generated_copilot_projection_requires_manifest_ownership(self) -> None:
        projection = self.root / ".github/skills/project-skill/SKILL.md"
        projection.parent.mkdir(parents=True)
        projection.write_text(
            f"---\nname: project-skill\ndescription: Project skill.\n---\n\n<!-- {OWNERSHIP} -->\n",
            encoding="utf-8",
        )
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check == "provenance" and "not owned by the manifest" in f.message for f in result.findings)
        )

    def test_a_skill_that_cannot_be_read_is_one_error_and_no_rule_judges_its_body(self) -> None:
        _write_fixture(self.root, {".claude/skills/broken/SKILL.md": UNDECODABLE})
        found = [
            (f.severity, f.check)
            for f in audit.check_copilot_configuration(self.root, {})
            if f.path == ".claude/skills/broken/SKILL.md"
        ]
        self.assertEqual([("ERROR", "copilot-config"), ("ERROR", "copilot-skill"), ("ERROR", "copilot-skill")], found)

    def test_only_the_body_after_the_frontmatter_is_searched_for_arguments(self) -> None:
        # A rule (---) in the body does not end the frontmatter again, and $ARGUMENTS in the frontmatter is not read.
        hint = (
            "Skill reads $ARGUMENTS but gives no argument-hint, so Claude Code's autocomplete shows no "
            "expected arguments"
        )
        cases = {
            "---\nname: demo\ndescription: d\n---\nUse $ARGUMENTS here.\n\n---\n\nNothing more.\n": [hint],
            "---\nname: demo\ndescription: d\n---\nFirst part.\n\n---\n\nThen $ARGUMENTS.\n\n---\n\nEnd.\n": [hint],
            "---\nname: demo\ndescription: Takes $ARGUMENTS.\n---\nIt reads none.\n": [],
            "---\nname: demo\ndescription: Takes $ARGUMENTS.\n---\n": [],
            "---\nname: demo\ndescription: Takes $ARGUMENTS.\n": [],
            "Use $ARGUMENTS without frontmatter.\n": [hint],
        }
        skill = self.root / ".claude/skills/demo/SKILL.md"
        for text, expected in cases.items():
            with self.subTest(text=text):
                skill.write_text(text, encoding="utf-8")
                found = audit.check_copilot_configuration(self.root, {})
                self.assertEqual(expected, [f.message for f in found if f.check == "claude-skill"])

    def test_a_skill_md_in_another_case_is_audited_only_where_its_folder_folds_case(self) -> None:
        # A runtime opens SKILL.md, which is this file where the folder folds case: its broken frontmatter was never
        # reported, since the walk matched SKILL.md by its exact spelling.
        for skill_dir in (".github/skills", ".claude/skills", ".agents/skills"):
            folder = self.root / skill_dir / "alpha"
            _write_fixture(self.root, {f"{skill_dir}/alpha/skill.md": "---\nname: alpha\ndescription: 'open\n---\n"})
            folds = opens_in_another_case(folder)
            with self.subTest(skill_dir=skill_dir, folds=folds):
                found = audit.check_copilot_configuration(self.root, {})
                paths = {f.path for f in found if f.severity == "ERROR"}
                self.assertEqual(folds, f"{skill_dir}/alpha/skill.md" in paths, paths)
            (folder / "skill.md").unlink()

    def test_a_skill_md_below_a_skill_s_folder_in_another_case_is_never_audited(self) -> None:
        # A runtime opens a skill's SKILL.md in the skill's own folder; a lowercase skill.md deeper, such as a
        # template, is no skill's main file in any folder, so it draws no finding where its folder folds case either.
        _write_fixture(
            self.root,
            {
                ".claude/skills/alpha/SKILL.md": "---\nname: alpha\ndescription: Does a thing.\n---\n",
                ".claude/skills/alpha/templates/skill.md": "# A template\n",
            },
        )
        found = audit.check_copilot_configuration(self.root, {})
        self.assertEqual([], [(f.path, f.message) for f in found if "alpha" in (f.path or "")])

    @LINKABLE
    def test_a_link_out_spelled_as_no_runtime_opens_it_draws_no_finding(self) -> None:
        # Where the folder keeps case, Skill.md is a file no runtime opens as the skill's, so its link out of the
        # repository is not the audit's to report; where the folder folds case it is the skill's file.
        alpha = self.root / ".claude/skills/alpha"
        alpha.mkdir(parents=True)
        with tempfile.TemporaryDirectory() as outside:
            target = Path(outside) / "Skill.md"
            target.write_text("---\nname: alpha\ndescription: Elsewhere.\n---\n", encoding="utf-8")
            folds = opens_in_another_case(alpha)
            (alpha / "Skill.md").symlink_to(target)
            found = audit.check_copilot_configuration(self.root, {})
            linked = [f.path for f in found if f.path == ".claude/skills/alpha/Skill.md"]
            self.assertEqual([".claude/skills/alpha/Skill.md"] if folds else [], linked)

    def test_a_projection_in_another_case_is_owned_by_the_skill_md_the_manifest_names(self) -> None:
        # The manifest names a projection as the runtime opens it, SKILL.md, which is this file where the folder folds
        # case.
        marked = f"---\nname: project-skill\ndescription: Projected.\n---\n\n<!-- {OWNERSHIP} -->\n"
        _write_fixture(self.root, {".github/skills/project-skill/skill.md": marked})
        folder = self.root / ".github/skills/project-skill"
        manifest = self._manifest()
        manifest["artifacts"].append({"path": ".github/skills/project-skill/SKILL.md"})
        folds = opens_in_another_case(folder)
        owned = audit.check_copilot_configuration(self.root, manifest)
        unowned = audit.check_copilot_configuration(self.root, self._manifest())
        self.assertEqual([], [f for f in owned if f.check == "provenance"])
        # Where the folder keeps case, skill.md is no skill's main file, so no check reads it as a projection.
        self.assertEqual(
            [
                (
                    ".github/skills/project-skill/skill.md",
                    "Generated Copilot skill projection is not owned by the manifest",
                )
            ]
            if folds
            else [],
            [(f.path, f.message) for f in unowned if f.check == "provenance"],
        )

    def test_each_unowned_projection_is_named_by_its_path_and_kind_and_an_owned_one_is_not(self) -> None:
        marked = f"---\nname: project-skill\ndescription: Projected.\n---\n\n<!-- {OWNERSHIP} -->\n"
        _write_fixture(
            self.root,
            {".github/skills/project-skill/SKILL.md": marked, ".github/agents/projected.agent.md": marked},
        )
        found = [
            (f.severity, f.path, f.message)
            for f in audit.check_copilot_configuration(self.root, self._manifest())
            if f.check == "provenance"
        ]
        self.assertEqual(
            [
                (
                    "ERROR",
                    ".github/skills/project-skill/SKILL.md",
                    "Generated Copilot skill projection is not owned by the manifest",
                ),
                (
                    "ERROR",
                    ".github/agents/projected.agent.md",
                    "Generated Copilot agent projection is not owned by the manifest",
                ),
            ],
            found,
        )
        manifest = self._manifest()
        manifest["artifacts"].extend(
            {"path": rel} for rel in (".github/skills/project-skill/SKILL.md", ".github/agents/projected.agent.md")
        )
        owned = audit.check_copilot_configuration(self.root, manifest)
        self.assertEqual([], [f for f in owned if f.check == "provenance"])

    def test_manifest_projection_requires_marker_and_hash(self) -> None:
        projection = self.root / ".github/agents/project-agent.agent.md"
        projection.parent.mkdir(parents=True)
        content = "---\ndescription: Project agent.\n---\n"
        projection.write_text(content, encoding="utf-8")
        manifest = self._manifest()
        manifest["artifacts"].append(
            {
                "path": ".github/agents/project-agent.agent.md",
                "hash": _content_hash(content),
            }
        )
        self._write_manifest(manifest)
        result = audit.audit(self.root)
        self.assertIn(
            ("ownership", "Generated file missing embedded ownership marker"),
            [(f.check, f.message) for f in result.findings if f.path == ".github/agents/project-agent.agent.md"],
        )

    def test_roles_distinguish_copilot_surfaces(self) -> None:
        manifest = self._manifest()
        manifest["surfaces"] = ["copilot_cli", "cloud_agent", "code_review"]
        manifest["runtimeRoles"] = {
            "copilot_cli": "full_local_host",
            "cloud_agent": "advisory_evidence_only",
            "code_review": "advisory_evidence_only",
        }
        self._write_manifest(manifest)
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check == "runtime-role" and "cloud_agent must declare" in f.message for f in result.findings)
        )

    def test_scope_is_derived_from_literal_generator_constants(self) -> None:
        script = self.root / ".github/scripts/ai_config.py"
        script.parent.mkdir(parents=True)
        script.write_text(
            "TARGET_RUNTIMES = ['claude', 'codex']\nTARGET_SURFACES = ['copilot_cli']\nTARGET_FEATURES = []\n",
            encoding="utf-8",
        )
        result = audit.audit(self.root)
        _assert_scope_status(self, result, "independently-derived")
        manifest = self._manifest()
        manifest["surfaces"] = []
        self._write_manifest(manifest)
        result = audit.audit(self.root)
        _assert_scope_status(self, result, "independently-derived")
        self.assertTrue(any(f.check == "scope" and f.severity == "ERROR" for f in result.findings))

    def test_scope_without_manifest_or_generator_is_the_one_its_files_show(self) -> None:
        (self.root / ".github/ai-config-manifest.json").unlink()
        result = audit.audit(self.root)
        self.assertEqual("conforming", result.authority)
        _assert_scope_status(self, result, "file-derived")
        scope = [f for f in result.findings if f.check == "scope"]
        self.assertEqual(["INFO"], [f.severity for f in scope])
        self.assertIn("files show it serves", scope[0].message)

    def test_manifest_without_generator_still_warns_about_editable_scope(self) -> None:
        result = audit.audit(self.root)
        _assert_scope_status(self, result, "manifest-declared-only")
        self.assertEqual(
            [("WARNING", True)],
            [
                (f.severity, f.message.endswith("(manifest-declared-only)"))
                for f in result.findings
                if f.check == "scope"
            ],
        )

    def test_a_generator_scope_that_cannot_be_derived_reports_the_manifest_scope_and_why(self) -> None:
        generators = {
            "generator-scope-unreadable": "TARGET_RUNTIMES = [\n",
            "generator-scope-not-literal": "TARGET_RUNTIMES = list()\nTARGET_SURFACES = []\nTARGET_FEATURES = []\n",
            "generator-scope-invalid": "TARGET_RUNTIMES = 'claude'\nTARGET_SURFACES = []\nTARGET_FEATURES = []\n",
            "generator-scope-incomplete": "TARGET_RUNTIMES = ['claude']\n",
        }
        script = self.root / ".github/scripts/ai_config.py"
        script.parent.mkdir(parents=True)
        for reason, source in generators.items():
            with self.subTest(reason=reason):
                script.write_text(source, encoding="utf-8")
                result = audit.audit(self.root)
                _assert_scope_status(self, result, "manifest-declared-only")
                self.assertEqual(
                    [
                        (
                            "WARNING",
                            "Audit scope is manifest-declared only; editable manifest scope can suppress checks "
                            f"({reason})",
                        )
                    ],
                    [(f.severity, f.message) for f in result.findings if f.check == "scope"],
                )

    def test_a_generator_scope_assigned_more_than_once_or_with_others_is_not_read(self) -> None:
        rest = "TARGET_SURFACES = []\nTARGET_FEATURES = []\n"
        script = self.root / ".github/scripts/ai_config.py"
        script.parent.mkdir(parents=True)
        for source in (
            f"TARGET_RUNTIMES = ['claude']\nTARGET_RUNTIMES = ['codex']\n{rest}",
            f"TARGET_RUNTIMES = OTHER = ['claude']\n{rest}",
            f"TARGET_RUNTIMES, OTHER = ['claude'], []\n{rest}",
            f"TARGET_RUNTIMES = ['claude']\nTARGET_RUNTIMES += ['codex']\n{rest}",
        ):
            with self.subTest(source=source):
                script.write_text(source, encoding="utf-8")
                self.assertEqual((None, "generator-scope-not-literal"), audit.derive_generator_scope(self.root))
        script.write_text(f"TARGET_RUNTIMES: list[str] = ['claude']\n{rest}", encoding="utf-8")
        self.assertEqual(
            ({"runtimes": ["claude"], "surfaces": [], "features": []}, "independently-derived"),
            audit.derive_generator_scope(self.root),
        )

    def test_the_maintaining_section_is_a_level_two_heading_as_markdown_reads_one(self) -> None:
        claude_md = self.root / "CLAUDE.md"
        for text, found in (
            ("# CLAUDE.md\n\n## Maintaining AI Agent Config\n", True),
            ("# CLAUDE.md\r\n\r\n   ##\tmaintaining ai agent config ##\r\n", True),
            ("## Maintaining\u00a0AI Agent Config\n", False),
            ("```\n## Maintaining AI Agent Config\n```\n", False),
            ("### Maintaining AI Agent Config\n", False),
            ("    ## Maintaining AI Agent Config\n", False),
            # A heading a list item or a quote holds is its container's, and one in a comment GitHub hides is none.
            ("- Notes\n  ## Maintaining AI Agent Config\n", False),
            ("> ## Maintaining AI Agent Config\n", False),
            ("<!--\n## Maintaining AI Agent Config\n-->\n", False),
        ):
            with self.subTest(text=text):
                claude_md.write_bytes(text.encode("utf-8"))
                self.assertEqual(found, audit._has_maintaining_section(self.root))

    def test_scope_statuses_and_generator_failure_reasons_match_report_schema(self) -> None:
        documented = {
            "independently-derived",
            "manifest-declared-only",
            "file-derived",
            "no-declared-scope",
            "not-applicable",
        }
        text = (Path(audit.__file__).resolve().parent.parent / "references/report-schema.md").read_text(
            encoding="utf-8"
        )
        envelope = markdown_section(text, "## Report Envelope")
        assert envelope is not None
        self.assertEqual(documented, set(re.findall(r"^- `([a-z-]+)`", envelope, re.MULTILINE)))
        self.assertEqual(documented, set(audit.SCOPE_STATUSES))
        bullet = next(line for line in envelope.split("\n- ") if line.startswith("`manifest-declared-only`"))
        reasons = {
            "manifest-declared-only",
            "generator-scope-unreadable",
            "generator-scope-not-literal",
            "generator-scope-invalid",
            "generator-scope-incomplete",
        }
        self.assertEqual(reasons, set(re.findall(r"`([a-z-]+)`", bullet.split(":", 1)[1])))

    def test_code_review_head_branch_trust_warning(self) -> None:
        manifest = self._manifest()
        manifest["surfaces"] = ["code_review"]
        self._write_manifest(manifest)
        result = audit.audit(self.root)
        self.assertTrue(any(f.check == "trust-boundary" and "PR head" in f.message for f in result.findings))


# ---------------------------------------------------------------------------
# Manifest safety tests
# ---------------------------------------------------------------------------


class ManifestSafetyTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / ".github").mkdir(parents=True)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_manifest_non_object_json_audit(self) -> None:
        """Non-object JSON manifest produces WARNING, no crash."""
        (self.root / ".github/ai-config-manifest.json").write_text("[]", encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check == "authority" and "not a JSON object" in f.message for f in result.findings),
        )

    def test_manifest_wrong_generator_identity(self) -> None:
        """Manifest with wrong generatedBy does not count as conforming."""
        manifest = {
            "generatedBy": "other_gen.py",
            "canonicalSource": "CLAUDE.md",
            "schemaVersion": 1,
            "runtimes": ["claude"],
            "surfaces": [],
            "features": [],
            "mcp_servers": [],
            "artifacts": [],
        }
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        cls, _, _ = audit.classify_authority(self.root)
        self.assertNotEqual("conforming", cls)

    def test_manifest_invalid_schema_types(self) -> None:
        """Manifest with wrong field types produces schema ERROR."""
        manifest = {
            "generatedBy": "ai_config.py",
            "canonicalSource": "CLAUDE.md",
            "schemaVersion": "1",
            "runtimes": "claude",
            "surfaces": [],
            "features": [],
            "mcp_servers": [],
            "artifacts": [],
        }
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        cls, _, findings = audit.classify_authority(self.root)
        self.assertNotEqual("conforming", cls)
        self.assertTrue(
            any("schema" in f.message.lower() for f in findings),
        )

    def test_manifest_with_invalid_artifact_entries(self) -> None:
        """Non-dict artifact entries produce finding, no crash."""
        manifest = {
            "generatedBy": "ai_config.py",
            "canonicalSource": "CLAUDE.md",
            "schemaVersion": 1,
            "runtimes": ["claude"],
            "surfaces": [],
            "features": [],
            "mcp_servers": [],
            "artifacts": [42, "bad"],
        }
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        cls, _, findings = audit.classify_authority(self.root)
        self.assertNotEqual("conforming", cls)
        self.assertTrue(
            any("artifacts" in f.message for f in findings),
        )

    def test_manifest_missing_required_fields_audit(self) -> None:
        """Manifest without runtimes/surfaces/features is not conforming."""
        manifest = {
            "generatedBy": "ai_config.py",
            "canonicalSource": "CLAUDE.md",
            "schemaVersion": 1,
        }
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        cls, _, findings = audit.classify_authority(self.root)
        self.assertNotEqual("conforming", cls)
        schema_findings = [f for f in findings if "required" in f.message.lower()]
        self.assertTrue(len(schema_findings) > 0)


# ---------------------------------------------------------------------------
# Vocabulary validation tests
# ---------------------------------------------------------------------------


class VocabularyTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        _setup_conforming_repo(self.root)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_unknown_surface_in_manifest_is_error(self) -> None:
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        manifest["surfaces"] = ["copilot_local"]
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(
                f.check == "vocabulary" and f.severity == "ERROR" and "copilot_local" in f.message
                for f in result.findings
            ),
        )

    def test_unknown_runtime_in_manifest_is_error(self) -> None:
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        manifest["runtimes"] = ["claude", "unknown_runtime"]
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check == "vocabulary" and "unknown_runtime" in f.message for f in result.findings),
        )

    def test_unknown_mcp_target_in_manifest_is_error(self) -> None:
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        manifest["mcp_servers"] = [
            {"name": "srv", "targets": ["bad_target"], "transport": "stdio"},
        ]
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check == "vocabulary" and "bad_target" in f.message for f in result.findings),
        )

    def test_valid_vocabulary_passes(self) -> None:
        """Default conforming repo uses valid vocabulary — no vocabulary errors."""
        result = audit.audit(self.root)
        vocab_errors = [f for f in result.findings if f.check == "vocabulary"]
        self.assertEqual(0, len(vocab_errors))


# ---------------------------------------------------------------------------
# Output format tests
# ---------------------------------------------------------------------------


class OutputFormatTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        _setup_conforming_repo(self.root)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_markdown_output(self) -> None:
        result = audit.audit(self.root)
        md = audit.format_markdown(result)
        self.assertIn("## AI Config Audit", md)
        self.assertIn("conforming", md)

    def test_json_output(self) -> None:
        result = audit.audit(self.root)
        j = audit.format_json(result)
        data = json.loads(j)
        self.assertEqual("conforming", data["authority"])
        self.assertEqual(0, data["exitCode"])
        self.assertIsInstance(data["findings"], list)

    def test_json_output_is_two_space_indented_in_its_fields_order_with_text_past_ascii_kept(self) -> None:
        # references/report-schema.md documents the report, which a person reads, so its bytes are fixed.
        result = dataclasses.replace(
            audit.audit(self.root), repository="caf\u00e9", root="C:/caf\u00e9", findings=[], review=[]
        )
        self.assertEqual(
            '{\n  "repository": "caf\u00e9",\n  "root": "C:/caf\u00e9",\n'
            '  "authority": "conforming",\n  "scopeStatus": '
            + json.dumps(result.scope_status)
            + ',\n  "exitCode": 0,\n  "findings": [],\n  "review": []\n}\n',
            audit.format_json(result),
        )

    def test_reports_reject_an_undeclared_status_from_the_audit_engine(self) -> None:
        with mock.patch.object(audit, "check_scope_and_roles", return_value=("undeclared", [])):
            result = audit.audit(self.root)
        for formatter in (audit.format_markdown, audit.format_json):
            with (
                self.subTest(formatter=formatter.__name__),
                self.assertRaisesRegex(ValueError, "^Unknown scope status: 'undeclared'$"),
            ):
                formatter(result)

    def test_report_validation_reads_the_canonical_scope_statuses(self) -> None:
        result = audit.audit(self.root)
        for status in audit.SCOPE_STATUSES:
            remaining = tuple(value for value in audit.SCOPE_STATUSES if value != status)
            for formatter in (audit.format_markdown, audit.format_json):
                with (
                    self.subTest(status=status, formatter=formatter.__name__),
                    mock.patch.object(audit, "SCOPE_STATUSES", remaining),
                    self.assertRaisesRegex(ValueError, f"^Unknown scope status: {status!r}$"),
                ):
                    formatter(dataclasses.replace(result, scope_status=status))

    def test_markdown_summary_counts_each_severity_and_info_check(self) -> None:
        result = audit.AuditResult(
            repository="example",
            authority="conforming",
            scope_status="independently-derived",
            findings=[
                audit.Finding(severity="INFO", check="layering", path="AGENTS.md"),
                audit.Finding(severity="WARNING", check="mcp", path=".mcp.json"),
                audit.Finding(severity="INFO", check="inventory", path="CLAUDE.md"),
                audit.Finding(severity="ERROR", check="parity", path="AGENTS.md"),
                audit.Finding(severity="INFO", check="inventory", path="AGENTS.md"),
                audit.Finding(severity="INFO", check="limitation"),
            ],
        )
        summary = [line for line in audit.format_markdown(result).splitlines() if line.startswith("SUMMARY ")]
        self.assertEqual(
            [
                "SUMMARY ERROR 1",
                "SUMMARY WARNING 1",
                "SUMMARY INFO 4",
                "SUMMARY INFO inventory 2",
                "SUMMARY INFO layering 1",
                "SUMMARY INFO limitation 1",
            ],
            summary,
        )

    def test_markdown_result_line_precedes_the_summary(self) -> None:
        lines = audit.format_markdown(audit.audit(self.root)).splitlines()
        self.assertEqual(["RESULT COMPLIANT"], [line for line in lines if line.startswith("RESULT ")])
        self.assertEqual("SUMMARY ERROR 0", lines[lines.index("RESULT COMPLIANT") + 1])

    def test_markdown_summary_precedes_findings(self) -> None:
        md = audit.format_markdown(audit.audit(self.root))
        self.assertLess(md.index("SUMMARY ERROR"), md.index("### Findings"))
        self.assertRegex(md, r"(?m)^SUMMARY INFO inventory [1-9]\d*$")

    def test_markdown_summary_without_findings(self) -> None:
        result = audit.AuditResult(repository="example", authority="unconfigured")
        md = audit.format_markdown(result)
        self.assertEqual(
            ["SUMMARY ERROR 0", "SUMMARY WARNING 0", "SUMMARY INFO 0"],
            [line for line in md.splitlines() if line.startswith("SUMMARY ")],
        )
        self.assertIn("No findings.", md)

    def test_json_output_has_no_summary(self) -> None:
        data = json.loads(audit.format_json(audit.audit(self.root)))
        self.assertEqual(
            {"repository", "root", "authority", "scopeStatus", "exitCode", "findings", "review"},
            set(data),
        )
        self.assertNotIn("SUMMARY", audit.format_json(audit.audit(self.root)))

    def test_findings_sorted_deterministically(self) -> None:
        result = audit.audit(self.root)
        sorted_f = result.sorted_findings()
        for i in range(len(sorted_f) - 1):
            self.assertLessEqual(sorted_f[i].sort_key(), sorted_f[i + 1].sort_key())


# ---------------------------------------------------------------------------
# Read-only guarantee test
# ---------------------------------------------------------------------------


class ReadOnlyGuaranteeTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        _setup_conforming_repo(self.root)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_repo_unchanged_after_audit(self) -> None:
        """Capture file state before audit, verify unchanged after."""
        before: dict[str, str] = {}
        for f in self.root.rglob("*"):
            if f.is_file():
                rel = f.relative_to(self.root).as_posix()
                before[rel] = f.read_text(encoding="utf-8")

        audit.audit(self.root)

        after: dict[str, str] = {}
        for f in self.root.rglob("*"):
            if f.is_file():
                rel = f.relative_to(self.root).as_posix()
                after[rel] = f.read_text(encoding="utf-8")

        self.assertEqual(sorted(before.keys()), sorted(after.keys()), "Files created or deleted during audit")
        for rel in before:
            self.assertEqual(before[rel], after[rel], f"File modified during audit: {rel}")


class SchemaVersionTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        _setup_conforming_repo(self.root)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_schema_version_mismatch_not_conforming(self) -> None:
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        manifest["schemaVersion"] = 999
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.check == "authority" and "schema" in f.message.lower() for f in result.findings),
        )

    def test_artifact_non_string_path_caught(self) -> None:
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        manifest["artifacts"].append({"path": 42})
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any("path must be a string" in f.message for f in result.findings),
        )

    def test_invalid_manifest_schema_blocks_conforming(self) -> None:
        """Manifest with bad schema + 2 other signals: manifest not counted."""
        temp = tempfile.TemporaryDirectory()
        root = Path(temp.name)
        (root / ".github/scripts").mkdir(parents=True, exist_ok=True)
        claude_content = "# CLAUDE.md\n\n## Maintaining AI Agent Config\n\nRun the generator.\n"
        (root / "CLAUDE.md").write_text(claude_content, encoding="utf-8")
        (root / ".github/scripts/ai_config.py").write_text("# Reads CLAUDE.md\n", encoding="utf-8")
        manifest = {
            "generatedBy": "ai_config.py",
            "canonicalSource": "CLAUDE.md",
            "schemaVersion": 1,
            "runtimes": "not-a-list",
            "surfaces": [],
            "features": [],
            "mcp_servers": [],
            "artifacts": [],
        }
        (root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        cls, _, findings = audit.classify_authority(root)
        self.assertEqual("conforming", cls, "Should be conforming via 2 non-manifest signals")
        self.assertTrue(
            any("schema" in f.message.lower() for f in findings),
            "Should have schema error",
        )
        temp.cleanup()

    def test_manifest_artifact_non_string_path_no_crash(self) -> None:
        """Artifact with non-string path produces finding, not crash."""
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        manifest["artifacts"].append({"path": 42})
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any("path must be a string" in f.message for f in result.findings),
        )


class EmptyManifestAuthorityTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / ".github").mkdir(parents=True)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_empty_manifest_without_claude_md_not_conforming(self) -> None:
        manifest = {
            "generatedBy": "ai_config.py",
            "schemaVersion": 1,
            "canonicalSource": "CLAUDE.md",
            "runtimes": [],
            "surfaces": [],
            "features": [],
            "artifacts": [],
            "mcp_servers": [],
        }
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.severity == "ERROR" for f in result.findings),
            [f.message for f in result.findings],
        )
        self.assertNotEqual(0, result.exit_code)

    def test_self_referencing_manifest_not_conforming(self) -> None:
        (self.root / "CLAUDE.md").write_text("# CLAUDE.md\n\n## Overview\n\nTest.\n", encoding="utf-8")
        manifest = {
            "generatedBy": "ai_config.py",
            "schemaVersion": 1,
            "canonicalSource": "CLAUDE.md",
            "runtimes": ["claude"],
            "surfaces": [],
            "features": [],
            "artifacts": [
                {"path": ".github/ai-config-manifest.json"},
            ],
            "mcp_servers": [],
        }
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.severity == "ERROR" and "no derived" in f.message.lower() for f in result.findings),
            [f.message for f in result.findings],
        )

    def test_empty_artifacts_with_claude_md_not_conforming(self) -> None:
        (self.root / "CLAUDE.md").write_text("# CLAUDE.md\n\n## Overview\n\nTest.\n", encoding="utf-8")
        manifest = {
            "generatedBy": "ai_config.py",
            "schemaVersion": 1,
            "canonicalSource": "CLAUDE.md",
            "runtimes": ["claude"],
            "surfaces": [],
            "features": [],
            "artifacts": [],
            "mcp_servers": [],
        }
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.severity == "ERROR" and "no derived" in f.message.lower() for f in result.findings),
            [f.message for f in result.findings],
        )


class JsonHashAuthorityTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        _setup_conforming_repo(self.root)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_hashless_json_artifact_blocks_authority(self) -> None:
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        manifest["artifacts"].append({"path": ".mcp.json"})
        (self.root / ".mcp.json").write_text('{"mcpServers": {}}\n', encoding="utf-8")
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        _, _, findings = audit.classify_authority(self.root)
        schema_errors = [f for f in findings if f.severity == "ERROR" and "hash" in f.message.lower()]
        self.assertTrue(schema_errors, [f.message for f in findings])


class BoolSchemaVersionTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        _setup_conforming_repo(self.root)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_bool_schema_version_not_conforming(self) -> None:
        manifest = json.loads(audit.read_text(self.root, self.root / ".github/ai-config-manifest.json"))
        manifest["schemaVersion"] = True
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        result = audit.audit(self.root)
        self.assertTrue(
            any(f.severity == "ERROR" and "schema" in f.message.lower() for f in result.findings),
            [f.message for f in result.findings],
        )


class UnreadableArtifactTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        _setup_conforming_repo(self.root)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_unreadable_artifact_produces_error_not_crash(self) -> None:
        (self.root / ".github/copilot-instructions.md").write_bytes(b"\x80\x81 invalid utf-8")
        result = audit.audit(self.root)
        error_findings = [
            f for f in result.findings if f.severity == "ERROR" and "could not be read" in f.message.lower()
        ]
        self.assertTrue(
            error_findings,
            [f.message for f in result.findings if f.severity == "ERROR"],
        )


class UnlistedGeneratedFileTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        _setup_conforming_repo(self.root)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def _orphans(self) -> list[str]:
        # An orphan finding always names its path; one that did not would be missing here and fail the comparison.
        return sorted(
            f.path
            for f in audit.audit(self.root).findings
            if f.check == "orphan" and "no longer listed" in f.message and f.path is not None
        )

    def test_listed_artifacts_are_not_orphans(self) -> None:
        self.assertEqual([], self._orphans())

    def test_marker_file_missing_from_manifest_is_orphan(self) -> None:
        workflow = self.root / ".github/workflows/ai-config-parity.yml"
        workflow.parent.mkdir(parents=True)
        workflow.write_text(f"# {OWNERSHIP}. Do not edit.\nname: AI Config Parity\n", encoding="utf-8")
        user_toml = self.root / ".codex/config.toml"
        user_toml.parent.mkdir(parents=True)
        user_toml.write_text('model = "x"\n', encoding="utf-8")
        self.assertEqual([".github/workflows/ai-config-parity.yml"], self._orphans())

    def test_unlisted_shim_with_canonical_skill_is_orphan_once(self) -> None:
        manifest_path = self.root / ".github/ai-config-manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["artifacts"] = [a for a in manifest["artifacts"] if a["path"] != ".agents/skills/demo/SKILL.md"]
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        stale = self.root / ".agents/skills/gone/SKILL.md"
        stale.parent.mkdir(parents=True)
        stale.write_text(f"---\nname: gone\ndescription: Gone.\n---\n\n<!-- {OWNERSHIP} -->\n", encoding="utf-8")
        result = audit.audit(self.root)
        self.assertEqual([".agents/skills/demo/SKILL.md"], self._orphans())
        gone = [f for f in result.findings if f.path == ".agents/skills/gone/SKILL.md" and f.check == "orphan"]
        self.assertEqual(["Skill shim has no matching canonical skill"], [f.message for f in gone])

    def test_no_manifest_reports_no_unlisted_files(self) -> None:
        (self.root / ".github/ai-config-manifest.json").unlink()
        self.assertEqual([], self._orphans())


class CodeReviewSourceTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        _setup_conforming_repo(self.root)
        manifest_path = self.root / ".github/ai-config-manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["surfaces"] = ["code_review"]
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def _review_findings(self) -> list[tuple[str, str]]:
        return [
            (f.severity, f.message)
            for f in audit.audit(self.root).findings
            if f.check == "layering" and f.message.startswith("Code review:")
        ]

    def test_claude_md_and_copilot_instructions_are_effective_sources(self) -> None:
        self.assertEqual(
            [("INFO", "Code review: effective sources: CLAUDE.md, .github/copilot-instructions.md")],
            self._review_findings(),
        )

    def test_a_redirect_only_agents_md_leaves_code_review_the_claude_md_it_names(self) -> None:
        (self.root / ".github/copilot-instructions.md").unlink()
        self.assertEqual([("INFO", "Code review: effective sources: CLAUDE.md")], self._review_findings())

    def test_gemini_md_and_review_md_are_effective_sources(self) -> None:
        (self.root / ".github/copilot-instructions.md").unlink()
        (self.root / "GEMINI.md").write_text("# Rules\n", encoding="utf-8")
        (self.root / "REVIEW.md").write_text("# Review\n", encoding="utf-8")
        self.assertEqual(
            [("INFO", "Code review: effective sources: CLAUDE.md, GEMINI.md, REVIEW.md")], self._review_findings()
        )

    def test_a_redirect_only_agents_md_with_nothing_it_names_gives_code_review_nothing(self) -> None:
        (self.root / ".github/copilot-instructions.md").unlink()
        (self.root / "CLAUDE.md").unlink()
        layering = audit.check_instruction_layering(self.root, {"surfaces": ["code_review"]})
        self.assertEqual(
            [
                (
                    "ERROR",
                    "Code review: no project instructions it can read — no CLAUDE.md, GEMINI.md, or REVIEW.md at "
                    "the root, no Copilot instructions, and the root AGENTS.md only redirects to CLAUDE.md",
                )
            ],
            [(f.severity, f.message) for f in layering if f.message.startswith("Code review:")],
        )

    def test_a_redirect_to_nothing_is_named_beside_code_reviews_other_sources(self) -> None:
        (self.root / "CLAUDE.md").unlink()
        layering = audit.check_instruction_layering(self.root, {"surfaces": ["code_review"]})
        self.assertEqual(
            [("INFO", f"Code review: effective sources: .github/copilot-instructions.md{REDIRECT_TO_NOTHING}")],
            [(f.severity, f.message) for f in layering if f.message.startswith("Code review:")],
        )

    def test_path_specific_and_user_agents_md_count(self) -> None:
        (self.root / ".github/copilot-instructions.md").unlink()
        (self.root / "AGENTS.md").write_text("# Rules\n\nUse tabs.\n", encoding="utf-8")
        instructions = self.root / ".github/instructions/api.instructions.md"
        instructions.parent.mkdir(parents=True)
        instructions.write_text("Prefer async.\n", encoding="utf-8")
        self.assertEqual(
            [("INFO", "Code review: effective sources: AGENTS.md, CLAUDE.md, .github/instructions")],
            self._review_findings(),
        )


class LimitationTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        _setup_conforming_repo(self.root)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def _limitations(self) -> list[tuple[str | None, str]]:
        return sorted((f.path, f.message) for f in audit.audit(self.root).findings if f.check == "limitation")

    def test_conforming_fixture_hits_only_the_old_manifest_limitation(self) -> None:
        self.assertEqual(
            [
                (
                    ".github/ai-config-manifest.json",
                    "Manifest predates copilot_sections; Copilot parity assumes the default sections",
                )
            ],
            self._limitations(),
        )

    def test_each_applicable_limitation_is_reported(self) -> None:
        manifest_path = self.root / ".github/ai-config-manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["copilot_sections"] = list(audit.DEFAULT_COPILOT_SECTIONS)
        manifest["artifacts"].append({"path": ".codex/config.toml"})
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        codex = self.root / ".codex/config.toml"
        codex.parent.mkdir(parents=True)
        codex.write_text(f"# {OWNERSHIP}\n", encoding="utf-8")
        projection = self.root / ".github/skills/demo/SKILL.md"
        projection.parent.mkdir(parents=True)
        projection.write_text(f"---\nname: demo\ndescription: Demo.\n---\n\n<!-- {OWNERSHIP} -->\n", encoding="utf-8")
        instructions = self.root / ".github/instructions/api.instructions.md"
        instructions.parent.mkdir(parents=True)
        instructions.write_text("Prefer async.\n", encoding="utf-8")
        nested = self.root / "tools/.mcp.json"
        nested.parent.mkdir(parents=True)
        nested.write_text("{}\n", encoding="utf-8")
        self.assertEqual(
            [
                (
                    ".codex/config.toml",
                    "Only the ownership marker is checked; content drift inside this file is not detected",
                ),
                (".github/instructions", "Path-specific instructions are not checked for contradictions or overlap"),
                (
                    ".github/skills/demo/SKILL.md",
                    "Generated Copilot projection is provenance-checked only, not reconstructed",
                ),
                ("tools/.mcp.json", "Nested .mcp.json files are not validated"),
            ],
            self._limitations(),
        )

    def test_a_manifest_owned_projection_in_another_case_is_noted_only_where_its_folder_folds_case(self) -> None:
        # The manifest records a skill projection as the runtime opens it, SKILL.md, which is this unmarked skill.md
        # where the folder folds case: it was looked up by its spelling on disk, so its limitation went unreported.
        folder = self.root / ".github/skills/demo"
        folder.mkdir(parents=True)
        (folder / "skill.md").write_text("---\nname: demo\ndescription: Demo.\n---\n", encoding="utf-8")
        manifest = {"artifacts": [{"path": ".github/skills/demo/SKILL.md"}]}
        note = (
            ".github/skills/demo/skill.md",
            "Generated Copilot projection is provenance-checked only, not reconstructed",
        )
        folds = opens_in_another_case(folder)
        rows = [(f.path, f.message) for f in audit.check_limitations(self.root, manifest)]
        self.assertEqual(folds, note in rows, rows)

    def test_limitations_never_change_the_exit_code(self) -> None:
        self.assertEqual(0, audit.audit(self.root).exit_code)


# ---------------------------------------------------------------------------
# Finding sequences of the MCP and instruction-layering checks
# ---------------------------------------------------------------------------

REDIRECTING_AGENTS = "Read and follow `CLAUDE.md` as the authoritative source.\n"
PLAIN_AGENTS = "# Agents\n\nUse tabs.\n"
EVERY_SURFACE = ["copilot_cli", "jetbrains", "cloud_agent", "code_review", "vscode"]
# Exception text varies by Python version, so a parse failure is compared by its prefix.
PARSE_PREFIXES = ("Could not read or parse:", "Invalid TOML:")

MCP_SCENARIOS: dict[str, tuple[dict[str, str], dict[str, Any]]] = {
    "every_source": (
        {
            ".mcp.json": '{"mcpServers": {"alpha": {"command": "a", "tools": ["read"]}, "beta": "text", "gamma": {}}}',
            ".github/mcp.json": '{"mcpServers": {"alpha": {"command": "b"}}}',
            ".vscode/mcp.json": '{"servers": {"alpha": {"command": "a"}}}',
            ".codex/config.toml": (
                '[mcp_servers]\nflag = true\n\n[mcp_servers.alpha]\ncommand = "a"\n\n'
                '[mcp_servers.web]\nurl = "https://example.test/mcp"\nenv = { A = "1" }\nenv_vars = ["B"]\n'
            ),
        },
        {
            "surfaces": ["code_review"],
            "mcp_servers": [
                {"name": "odd", "transport": "carrier", "targets": ["claude"]},
                {"name": "local-only", "transport": "local", "targets": ["claude", "copilot_local"]},
                {"transport": "stdio", "targets": ["copilot_repository"]},
            ],
        },
    ),
    "top_level_lists": (
        {".mcp.json": "[]", ".github/mcp.json": '{"other": {}}', ".vscode/mcp.json": "[]"},
        {},
    ),
    "wrong_wrappers": (
        {".mcp.json": "{bad", ".github/mcp.json": '{"mcpServers": []}', ".vscode/mcp.json": '{"mcpServers": {}}'},
        {},
    ),
    "vscode_servers_not_an_object": (
        {".vscode/mcp.json": '{"servers": []}', ".codex/config.toml": "invalid [[ toml"},
        {},
    ),
    "vscode_unparseable": ({".vscode/mcp.json": "{bad"}, {}),
    "nothing": ({}, {}),
}

LAYERING_SCENARIOS: dict[str, tuple[dict[str, str], dict[str, Any]]] = {
    "everything": (
        {
            "CLAUDE.md": "# CLAUDE.md\n",
            "AGENTS.md": REDIRECTING_AGENTS,
            "AGENTS.override.md": "Override.\n",
            "sub/AGENTS.override.md": "Nested override.\n",
            "sub/AGENTS.md": PLAIN_AGENTS,
            ".github/copilot-instructions.md": "# Copilot\n",
            "GEMINI.md": "# Gemini\n",
            ".github/skills/demo/SKILL.md": "---\nname: demo\n---\n",
        },
        {"runtimes": ["codex"], "surfaces": EVERY_SURFACE},
    ),
    "redirect_with_nested_redirect": (
        {"CLAUDE.md": "# CLAUDE.md\n", "AGENTS.md": REDIRECTING_AGENTS, "sub/AGENTS.md": REDIRECTING_AGENTS},
        {"runtimes": ["codex"], "surfaces": EVERY_SURFACE},
    ),
    "plain_agents_and_path_instructions": (
        {"AGENTS.md": PLAIN_AGENTS, ".github/instructions/api.instructions.md": "Prefer async.\n"},
        {"runtimes": ["codex"], "surfaces": EVERY_SURFACE},
    ),
    "path_instructions_only": (
        {".github/instructions/api.instructions.md": "Prefer async.\n"},
        {"runtimes": [], "surfaces": ["copilot_cli", "copilot_app"]},
    ),
    # Copilot CLI finds modular instructions at the repository root and the working directory but not in the
    # directories between them, so a nested .github/instructions folder is no source of the repository's own.
    "nested_path_instructions": (
        {"CLAUDE.md": "# CLAUDE.md\n", "sub/.github/instructions/api.instructions.md": "Prefer async.\n"},
        {"runtimes": [], "surfaces": ["copilot_cli", "copilot_app"]},
    ),
    "claude_only": (
        {"CLAUDE.md": "# CLAUDE.md\n"},
        {"runtimes": ["codex"], "surfaces": EVERY_SURFACE},
    ),
    "gemini_only": (
        {"GEMINI.md": "# Gemini\n"},
        {"runtimes": ["codex"], "surfaces": EVERY_SURFACE},
    ),
    "nothing": ({}, {"runtimes": ["codex"], "surfaces": EVERY_SURFACE}),
    # Copilot CLI's command reference reads .claude/rules/**/*.md the way it reads .github/instructions.
    "claude_rules_only": (
        {".claude/rules/api.md": "Prefer async.\n", ".claude/rules/frontend/ui.md": "Use tabs.\n"},
        {"runtimes": [], "surfaces": ["copilot_cli"]},
    ),
    "claude_rules_without_markdown": (
        {".claude/rules/notes.txt": "Not a rule.\n"},
        {"runtimes": [], "surfaces": ["copilot_cli"]},
    ),
    "copilot_app_only": ({"CLAUDE.md": "# CLAUDE.md\n"}, {"runtimes": ["claude"], "surfaces": ["copilot_app"]}),
    "no_targets": ({"CLAUDE.md": "# CLAUDE.md\n"}, {"runtimes": [], "surfaces": []}),
}

MCP_EXPECTED: dict[str, list[tuple[str, str, str | None, str]]] = {
    "every_source": [
        ("WARNING", "mcp", ".mcp.json", "Server 'beta': entry must be an object, got str"),
        ("ERROR", "mcp", ".mcp.json", "Server 'gamma': must have 'command' (STDIO/local) or 'url' (HTTP/SSE)"),
        (
            "ERROR",
            "mcp",
            ".github/mcp.json",
            "Duplicate server name 'alpha' — .mcp.json takes precedence, making .github/mcp.json entry unreachable",
        ),
        ("WARNING", "mcp", ".codex/config.toml", "Server 'flag': entry must be a table, got bool"),
        (
            "ERROR",
            "mcp",
            ".codex/config.toml",
            "Server 'web': env is STDIO-only, must not be present on HTTP transport",
        ),
        (
            "ERROR",
            "mcp",
            ".codex/config.toml",
            "Server 'web': env_vars is STDIO-only, must not be present on HTTP transport",
        ),
        ("ERROR", "mcp", None, "Server 'odd': unknown transport 'carrier'"),
        ("ERROR", "mcp", None, "Server 'local-only': transport 'local' not supported for target 'claude'"),
        (
            "ERROR",
            "mcp",
            ".mcp.json",
            "Server 'alpha': copilot_local.tools allowlist cannot be enforced in shared .mcp.json",
        ),
        (
            "WARNING",
            "mcp",
            None,
            "Copilot repository MCP (cloud agent/code review) configured "
            "via repository settings — cannot validate statically",
        ),
        (
            "WARNING",
            "mcp",
            None,
            "Code-review tool set derived from repository allowlist intersected "
            "with readOnlyHint: true — cannot verify tool annotations statically",
        ),
        ("WARNING", "mcp", None, "Server 'alpha': connection fields differ between .mcp.json and .github/mcp.json"),
    ],
    "top_level_lists": [
        ("ERROR", "mcp", ".mcp.json", "Top-level value must be an object"),
        ("WARNING", "mcp", ".github/mcp.json", "'mcpServers' key not found"),
        ("ERROR", "mcp", ".vscode/mcp.json", "Top-level value must be an object"),
    ],
    "wrong_wrappers": [
        ("ERROR", "mcp", ".mcp.json", "Could not read or parse:"),
        ("ERROR", "mcp", ".github/mcp.json", "'mcpServers' must be an object"),
        ("ERROR", "mcp", ".vscode/mcp.json", "VS Code MCP must use 'servers' wrapper (not 'mcpServers')"),
    ],
    "vscode_servers_not_an_object": [
        ("ERROR", "mcp", ".vscode/mcp.json", "'servers' must be an object"),
        ("ERROR", "mcp", ".codex/config.toml", "Invalid TOML:"),
    ],
    "vscode_unparseable": [
        ("ERROR", "mcp", ".vscode/mcp.json", "Could not read or parse:"),
    ],
    "nothing": [],
}
LAYERING_EXPECTED: dict[str, list[tuple[str, str, str | None, str]]] = {
    "everything": [
        (
            "ERROR",
            "layering",
            "AGENTS.override.md",
            "AGENTS.override.md masks the generated AGENTS.md adapter "
            "— Codex will not load CLAUDE.md through the adapter",
        ),
        (
            "WARNING",
            "layering",
            "sub/AGENTS.override.md",
            "Nested AGENTS.override.md takes precedence over AGENTS.md in this "
            "subtree — review for conflicting guidance with the root adapter",
        ),
        (
            "INFO",
            "layering",
            None,
            "Copilot CLI/app: effective sources: CLAUDE.md, AGENTS.md, .github/copilot-instructions.md, GEMINI.md",
        ),
        (
            "WARNING",
            "layering",
            None,
            "Copilot CLI/app folder trust status cannot be determined "
            "statically — .mcp.json silently skipped in untrusted directories",
        ),
        ("INFO", "layering", None, "JetBrains: .github/copilot-instructions.md available"),
        ("INFO", "layering", None, "Cloud agent: AGENTS.md adapter redirects to CLAUDE.md"),
        (
            "WARNING",
            "layering",
            "sub/AGENTS.md",
            "Nested AGENTS.md supersedes root adapter for cloud agent sessions in this subtree",
        ),
        (
            "INFO",
            "layering",
            None,
            "Code review: effective sources: CLAUDE.md, GEMINI.md, .github/copilot-instructions.md",
        ),
        ("WARNING", "layering", None, "Code-review custom-instructions enablement cannot be verified statically"),
        (
            "WARNING",
            "trust-boundary",
            None,
            "Copilot code review loads instructions, agents, and skills from the PR head; "
            "this is advisory context, not a trusted-base or trusted-ref review contract",
        ),
        (
            "INFO",
            "layering",
            ".github/skills",
            "Code review can use relevant .github/skills entries; .claude/skills "
            "and .agents/skills are not its documented automatic skill location",
        ),
        (
            "WARNING",
            "runtime",
            None,
            "Copilot repository settings, organization policy, authentication, model availability, "
            "runtime enablement, and actual operational use cannot be verified statically",
        ),
        (
            "WARNING",
            "layering",
            None,
            "VS Code instruction settings (chat.useClaudeMdFile, chat.useAgentsMdFile, "
            "useInstructionFiles, includeApplyingInstructions) cannot be verified statically",
        ),
    ],
    "redirect_with_nested_redirect": [
        ("INFO", "layering", None, "Codex: AGENTS.md adapter redirects to CLAUDE.md"),
        ("INFO", "layering", None, "Copilot CLI/app: effective sources: CLAUDE.md, AGENTS.md"),
        (
            "WARNING",
            "layering",
            None,
            "Copilot CLI/app folder trust status cannot be determined "
            "statically — .mcp.json silently skipped in untrusted directories",
        ),
        (
            "ERROR",
            "layering",
            None,
            "JetBrains: no .github/copilot-instructions.md or path-specific "
            "instructions — JetBrains cannot load CLAUDE.md directly",
        ),
        ("INFO", "layering", None, "Cloud agent: AGENTS.md adapter redirects to CLAUDE.md"),
        (
            "WARNING",
            "layering",
            "sub/AGENTS.md",
            "Nested AGENTS.md supersedes root adapter for cloud agent sessions in this subtree",
        ),
        ("INFO", "layering", None, "Code review: effective sources: CLAUDE.md"),
        ("WARNING", "layering", None, "Code-review custom-instructions enablement cannot be verified statically"),
        (
            "WARNING",
            "trust-boundary",
            None,
            "Copilot code review loads instructions, agents, and skills from the PR head; "
            "this is advisory context, not a trusted-base or trusted-ref review contract",
        ),
        (
            "WARNING",
            "runtime",
            None,
            "Copilot repository settings, organization policy, authentication, model availability, "
            "runtime enablement, and actual operational use cannot be verified statically",
        ),
        (
            "WARNING",
            "layering",
            None,
            "VS Code instruction settings (chat.useClaudeMdFile, chat.useAgentsMdFile, "
            "useInstructionFiles, includeApplyingInstructions) cannot be verified statically",
        ),
    ],
    "plain_agents_and_path_instructions": [
        ("WARNING", "layering", None, "Codex: non-redirecting AGENTS.md — CLAUDE.md not loaded through adapter"),
        ("INFO", "layering", None, "Copilot CLI/app: effective sources: AGENTS.md, .github/instructions"),
        (
            "WARNING",
            "layering",
            None,
            "Copilot CLI/app folder trust status cannot be determined "
            "statically — .mcp.json silently skipped in untrusted directories",
        ),
        ("INFO", "layering", None, "JetBrains: path-specific instructions without .github/copilot-instructions.md"),
        ("INFO", "layering", None, "Cloud agent: non-redirecting AGENTS.md — CLAUDE.md not loaded directly"),
        ("INFO", "layering", None, "Code review: effective sources: AGENTS.md, .github/instructions"),
        ("WARNING", "layering", None, "Code-review custom-instructions enablement cannot be verified statically"),
        (
            "WARNING",
            "trust-boundary",
            None,
            "Copilot code review loads instructions, agents, and skills from the PR head; "
            "this is advisory context, not a trusted-base or trusted-ref review contract",
        ),
        (
            "WARNING",
            "runtime",
            None,
            "Copilot repository settings, organization policy, authentication, model availability, "
            "runtime enablement, and actual operational use cannot be verified statically",
        ),
        (
            "WARNING",
            "layering",
            None,
            "VS Code instruction settings (chat.useClaudeMdFile, chat.useAgentsMdFile, "
            "useInstructionFiles, includeApplyingInstructions) cannot be verified statically",
        ),
    ],
    "claude_rules_only": [
        ("INFO", "layering", None, "Copilot CLI/app: effective sources: .claude/rules"),
        (
            "WARNING",
            "layering",
            None,
            "Copilot CLI/app folder trust status cannot be determined "
            "statically — .mcp.json silently skipped in untrusted directories",
        ),
        (
            "WARNING",
            "runtime",
            None,
            "Copilot repository settings, organization policy, authentication, model availability, "
            "runtime enablement, and actual operational use cannot be verified statically",
        ),
    ],
    "claude_rules_without_markdown": [
        ("ERROR", "layering", None, "Copilot CLI/app: no instruction sources available"),
        (
            "WARNING",
            "layering",
            None,
            "Copilot CLI/app folder trust status cannot be determined "
            "statically — .mcp.json silently skipped in untrusted directories",
        ),
        (
            "WARNING",
            "runtime",
            None,
            "Copilot repository settings, organization policy, authentication, model availability, "
            "runtime enablement, and actual operational use cannot be verified statically",
        ),
    ],
    "path_instructions_only": [
        ("INFO", "layering", None, "Copilot CLI/app: effective sources: .github/instructions"),
        (
            "WARNING",
            "layering",
            None,
            "Copilot CLI/app folder trust status cannot be determined "
            "statically — .mcp.json silently skipped in untrusted directories",
        ),
        (
            "WARNING",
            "runtime",
            None,
            "Copilot repository settings, organization policy, authentication, model availability, "
            "runtime enablement, and actual operational use cannot be verified statically",
        ),
    ],
    "nested_path_instructions": [
        ("INFO", "layering", None, "Copilot CLI/app: effective sources: CLAUDE.md"),
        (
            "WARNING",
            "layering",
            None,
            "Copilot CLI/app folder trust status cannot be determined "
            "statically — .mcp.json silently skipped in untrusted directories",
        ),
        (
            "WARNING",
            "runtime",
            None,
            "Copilot repository settings, organization policy, authentication, model availability, "
            "runtime enablement, and actual operational use cannot be verified statically",
        ),
    ],
    "claude_only": [
        (
            "WARNING",
            "layering",
            None,
            "Codex: no AGENTS.md at the root, and .codex/config.toml does not name CLAUDE.md in "
            "project_doc_fallback_filenames — Codex loads CLAUDE.md only when a user's own configuration names it",
        ),
        ("INFO", "layering", None, "Copilot CLI/app: effective sources: CLAUDE.md"),
        (
            "WARNING",
            "layering",
            None,
            "Copilot CLI/app folder trust status cannot be determined "
            "statically — .mcp.json silently skipped in untrusted directories",
        ),
        (
            "ERROR",
            "layering",
            None,
            "JetBrains: no .github/copilot-instructions.md or path-specific "
            "instructions — JetBrains cannot load CLAUDE.md directly",
        ),
        ("INFO", "layering", None, "Cloud agent: no AGENTS.md at the root, CLAUDE.md selected directly"),
        ("INFO", "layering", None, "Code review: effective sources: CLAUDE.md"),
        ("WARNING", "layering", None, "Code-review custom-instructions enablement cannot be verified statically"),
        (
            "WARNING",
            "trust-boundary",
            None,
            "Copilot code review loads instructions, agents, and skills from the PR head; "
            "this is advisory context, not a trusted-base or trusted-ref review contract",
        ),
        (
            "WARNING",
            "runtime",
            None,
            "Copilot repository settings, organization policy, authentication, model availability, "
            "runtime enablement, and actual operational use cannot be verified statically",
        ),
        (
            "WARNING",
            "layering",
            None,
            "VS Code instruction settings (chat.useClaudeMdFile, chat.useAgentsMdFile, "
            "useInstructionFiles, includeApplyingInstructions) cannot be verified statically",
        ),
    ],
    "gemini_only": [
        (
            "ERROR",
            "layering",
            None,
            "Codex: no AGENTS.override.md, AGENTS.md, or CLAUDE.md at the root — no instructions available",
        ),
        ("INFO", "layering", None, "Copilot CLI/app: effective sources: GEMINI.md"),
        (
            "WARNING",
            "layering",
            None,
            "Copilot CLI/app folder trust status cannot be determined "
            "statically — .mcp.json silently skipped in untrusted directories",
        ),
        (
            "ERROR",
            "layering",
            None,
            "JetBrains: no .github/copilot-instructions.md or path-specific "
            "instructions — JetBrains cannot load CLAUDE.md directly",
        ),
        (
            "INFO",
            "layering",
            None,
            "Cloud agent: no AGENTS.md or CLAUDE.md at the root, GEMINI.md selected as alternative",
        ),
        ("INFO", "layering", None, "Code review: effective sources: GEMINI.md"),
        ("WARNING", "layering", None, "Code-review custom-instructions enablement cannot be verified statically"),
        (
            "WARNING",
            "trust-boundary",
            None,
            "Copilot code review loads instructions, agents, and skills from the PR head; "
            "this is advisory context, not a trusted-base or trusted-ref review contract",
        ),
        (
            "WARNING",
            "runtime",
            None,
            "Copilot repository settings, organization policy, authentication, model availability, "
            "runtime enablement, and actual operational use cannot be verified statically",
        ),
        (
            "WARNING",
            "layering",
            None,
            "VS Code instruction settings (chat.useClaudeMdFile, chat.useAgentsMdFile, "
            "useInstructionFiles, includeApplyingInstructions) cannot be verified statically",
        ),
    ],
    "nothing": [
        (
            "ERROR",
            "layering",
            None,
            "Codex: no AGENTS.override.md, AGENTS.md, or CLAUDE.md at the root — no instructions available",
        ),
        ("ERROR", "layering", None, "Copilot CLI/app: no instruction sources available"),
        (
            "WARNING",
            "layering",
            None,
            "Copilot CLI/app folder trust status cannot be determined "
            "statically — .mcp.json silently skipped in untrusted directories",
        ),
        (
            "ERROR",
            "layering",
            None,
            "JetBrains: no .github/copilot-instructions.md or path-specific "
            "instructions — JetBrains cannot load CLAUDE.md directly",
        ),
        (
            "ERROR",
            "layering",
            None,
            "Cloud agent: no AGENTS.md, CLAUDE.md, GEMINI.md, or Copilot instructions at the root — no instructions "
            "available",
        ),
        (
            "ERROR",
            "layering",
            None,
            "Code review: no project instructions it can read — no CLAUDE.md, GEMINI.md, or REVIEW.md at the root, no "
            "Copilot instructions, and the root AGENTS.md is absent",
        ),
        ("WARNING", "layering", None, "Code-review custom-instructions enablement cannot be verified statically"),
        (
            "WARNING",
            "trust-boundary",
            None,
            "Copilot code review loads instructions, agents, and skills from the PR head; "
            "this is advisory context, not a trusted-base or trusted-ref review contract",
        ),
        (
            "WARNING",
            "runtime",
            None,
            "Copilot repository settings, organization policy, authentication, model availability, "
            "runtime enablement, and actual operational use cannot be verified statically",
        ),
        (
            "WARNING",
            "layering",
            None,
            "VS Code instruction settings (chat.useClaudeMdFile, chat.useAgentsMdFile, "
            "useInstructionFiles, includeApplyingInstructions) cannot be verified statically",
        ),
    ],
    "copilot_app_only": [
        ("INFO", "layering", None, "Copilot CLI/app: effective sources: CLAUDE.md"),
        (
            "WARNING",
            "layering",
            None,
            "Copilot CLI/app folder trust status cannot be determined "
            "statically — .mcp.json silently skipped in untrusted directories",
        ),
        (
            "WARNING",
            "runtime",
            None,
            "Copilot repository settings, organization policy, authentication, model availability, "
            "runtime enablement, and actual operational use cannot be verified statically",
        ),
    ],
    "no_targets": [],
}


# The exact findings, in order, of the MCP and instruction-layering checks for each branch they take.


def sequence_rows(
    check: Callable[[Path, dict[str, Any]], list[audit.Finding]], files: dict[str, str], manifest: dict[str, Any]
) -> list[tuple[str, str, str | None, str]]:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        for relative, text in files.items():
            (root / relative).parent.mkdir(parents=True, exist_ok=True)
            (root / relative).write_text(text, encoding="utf-8")
        return [
            (f.severity, f.check, f.path, next((p for p in PARSE_PREFIXES if f.message.startswith(p)), f.message))
            for f in check(root, manifest)
        ]


def test_every_mcp_scenario_has_its_expected_findings() -> None:
    assert set(MCP_SCENARIOS) == set(MCP_EXPECTED)


@pytest.mark.parametrize("name", list(MCP_SCENARIOS))
def test_mcp_findings_and_their_order(name: str) -> None:
    files, manifest = MCP_SCENARIOS[name]
    assert MCP_EXPECTED[name] == sequence_rows(audit.check_mcp, files, manifest)


def test_an_instruction_file_code_review_reads_over_its_length_is_a_warning() -> None:
    # GitHub's customize-code-review page: limit any single instruction file to a maximum of about 1,000 lines.
    long, limit = "line\n" * 1001, "line\n" * 1000

    def over(rel: str) -> tuple[str, str, str | None, str]:
        return (
            "WARNING",
            "layering",
            rel,
            "1001 lines, over the about 1,000 lines GitHub advises for one instruction file Copilot code review reads; "
            "beyond it the quality of its reviews may deteriorate",
        )

    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        _write_fixture(
            root,
            {
                "AGENTS.md": long,
                "CLAUDE.md": long,
                # The inventory reports an unreadable fixed file; the files after it are still measured.
                "GEMINI.md": UNDECODABLE,
                "REVIEW.md": long,
                ".github/copilot-instructions.md": long,
                ".github/instructions/api.instructions.md": long,
                ".github/instructions/ui.instructions.md": limit,
                ".github/instructions/aa.instructions.md": UNDECODABLE,
            },
        )
        rows = [
            row
            for row in _finding_rows(audit.check_instruction_layering(root, {"surfaces": ["code_review"]}))
            if row[2]
        ]
    assert rows == [
        over("AGENTS.md"),
        over("CLAUDE.md"),
        over("REVIEW.md"),
        over(".github/copilot-instructions.md"),
        (
            "ERROR",
            "layering",
            ".github/instructions/aa.instructions.md",
            "Could not read, so its length was not checked",
        ),
        over(".github/instructions/api.instructions.md"),
    ]


def test_a_redirecting_agents_md_is_no_length_of_code_reviews() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        _write_fixture(root, {"AGENTS.md": REDIRECTING_AGENTS + "line\n" * 1001, "CLAUDE.md": "# CLAUDE.md\n"})
        assert audit._instruction_sources(root).agents_redirects
        findings = audit.check_instruction_layering(root, {"surfaces": ["code_review"]})
    assert [f for f in findings if f.path == "AGENTS.md"] == []


def test_every_layering_scenario_has_its_expected_findings() -> None:
    assert set(LAYERING_SCENARIOS) == set(LAYERING_EXPECTED)


@pytest.mark.parametrize("name", list(LAYERING_SCENARIOS))
def test_instruction_layering_findings_and_their_order(name: str) -> None:
    files, manifest = LAYERING_SCENARIOS[name]
    assert LAYERING_EXPECTED[name] == sequence_rows(audit.check_instruction_layering, files, manifest)


# ---------------------------------------------------------------------------
# Results of the authority classification and parity checks
# ---------------------------------------------------------------------------

MANIFEST_PATH = ".github/ai-config-manifest.json"
UNDECODABLE = b"\x80\x81 invalid utf-8"
# What reading UNDECODABLE as UTF-8 raises, as a finding names it.
DECODED = "'utf-8' codec can't decode byte 0x80 in position 0: invalid start byte"
PLAIN_CLAUDE = "# CLAUDE.md\n\nUse tabs.\n"
MAINTAINED_CLAUDE = "# CLAUDE.md\n\n## Maintaining AI Agent Config\n\nRegenerate.\n"
GENERATOR_NAMING_CLAUDE = "SOURCE = 'CLAUDE.md'\n"
PARITY_WORKFLOW = "steps:\n  - run: python .github/scripts/ai_config.py --check\n"


def _manifest(**overrides: Any) -> str:
    manifest = {
        "generatedBy": "ai_config.py",
        "schemaVersion": 1,
        "canonicalSource": "CLAUDE.md",
        "runtimes": [],
        "surfaces": [],
        "features": [],
        "mcp_servers": [],
        "artifacts": [{"path": "AGENTS.md"}],
    }
    manifest.update(overrides)
    return json.dumps({key: value for key, value in manifest.items() if value is not None})


AUTHORITY_SCENARIOS: dict[str, dict[str, str | bytes]] = {
    "nothing": {},
    "dot_claude_md_alone": {".claude/CLAUDE.md": PLAIN_CLAUDE},
    "maintained_dot_claude_md": {".claude/CLAUDE.md": MAINTAINED_CLAUDE},
    "manifest_with_every_signal": {
        MANIFEST_PATH: _manifest(),
        "CLAUDE.md": MAINTAINED_CLAUDE,
        ".github/scripts/ai_config.py": GENERATOR_NAMING_CLAUDE,
        ".github/workflows/parity.yml": PARITY_WORKFLOW,
        ".github/workflows/second.yml": PARITY_WORKFLOW,
    },
    "manifest_and_plain_claude": {MANIFEST_PATH: _manifest(), "CLAUDE.md": PLAIN_CLAUDE},
    "manifest_not_an_object": {MANIFEST_PATH: "[]"},
    "manifest_malformed": {MANIFEST_PATH: "{bad", "CLAUDE.md": PLAIN_CLAUDE},
    "manifest_undecodable": {MANIFEST_PATH: UNDECODABLE},
    "manifest_schema_errors": {
        MANIFEST_PATH: _manifest(schemaVersion="1", runtimes=None, surfaces="x", features=[1], mcp_servers=None),
        "CLAUDE.md": MAINTAINED_CLAUDE,
    },
    "manifest_canonical_missing": {
        MANIFEST_PATH: _manifest(),
        "scripts/ai_config.py": GENERATOR_NAMING_CLAUDE,
        ".github/workflows/parity.yaml": PARITY_WORKFLOW,
    },
    "manifest_without_derived_artifacts": {
        MANIFEST_PATH: _manifest(artifacts=[{"path": MANIFEST_PATH}]),
        "CLAUDE.md": PLAIN_CLAUDE,
    },
    "generator_declares_alternative_source": {
        MANIFEST_PATH: _manifest(canonicalSource="AGENTS.md"),
        "CLAUDE.md": MAINTAINED_CLAUDE,
    },
    "other_generator_declares_alternative_source": {
        MANIFEST_PATH: _manifest(generatedBy="other.py", canonicalSource="AGENTS.md"),
        "CLAUDE.md": MAINTAINED_CLAUDE,
    },
    "other_generator_declares_claude": {
        MANIFEST_PATH: _manifest(generatedBy="other.py"),
        "CLAUDE.md": MAINTAINED_CLAUDE,
    },
    "generator_without_canonical_source": {MANIFEST_PATH: _manifest(canonicalSource=None)},
    "claude_undecodable": {"CLAUDE.md": UNDECODABLE},
    "signals_that_do_not_count": {
        ".github/scripts/ai_config.py": "SOURCE = 'AGENTS.md'\n",
        "scripts/ai_config.py": UNDECODABLE,
        ".github/workflows/parity.yml": "steps:\n  - run: python ai_config.py --write\n",
        ".github/workflows/other.yaml": UNDECODABLE,
    },
    "generator_and_ci_without_claude": {
        ".github/scripts/ai_config.py": UNDECODABLE,
        "scripts/ai_config.py": GENERATOR_NAMING_CLAUDE,
        ".github/workflows/build.yml": "steps:\n  - run: make\n",
        ".github/workflows/parity.yaml": PARITY_WORKFLOW,
    },
    "ci_only": {".github/workflows/parity.yml": PARITY_WORKFLOW},
}

PARITY_CLAUDE = (
    "# CLAUDE.md\n\n## Overview\n\nA test repo.\n\n## Formatting Rules\n\nUse tabs.\n\n"
    "## CI / Quality Gates\n\nNever disable linting rules.\n"
)
COPILOT_HEADER = f"# <repo>\n\n> {OWNERSHIP}. Do not edit directly — update CLAUDE.md instead.\n\n"
MATCHING_COPILOT = (
    COPILOT_HEADER + "## Overview\n\nA test repo.\n\n## Formatting Rules\n\nUse tabs.\n\n"
    "## CI / Quality Gates\n\nNever disable linting rules.\n"
)
MATCHING_AGENTS = (
    f"<!-- {OWNERSHIP}. Do not edit directly — update CLAUDE.md instead. -->\n\n# <repo>\n\n"
    "Read and follow `CLAUDE.md` as the authoritative source for all "
    "repository instructions, conventions, and workflows.\n\n"
    "All build commands, formatting rules, test conventions, architecture "
    "guidance, and behavioral constraints are maintained in `CLAUDE.md`. "
    "Do not duplicate or contradict its content here.\n"
)
DEMO_CANONICAL = "---\nname: demo\ndescription: Test skill.\n---\n\nCanonical workflow.\n"
MATCHING_SHIM = (
    "---\nname: demo\ndescription: Test skill.\n---\n\n"
    f"<!-- {OWNERSHIP}. Do not edit directly — update the canonical skill at .claude/skills/demo/SKILL.md"
    " and regenerate. -->\n\n"
    "Read and follow `../../../.claude/skills/demo/SKILL.md` as the authoritative workflow.\n"
    "Resolve all relative paths and supporting resources from `../../../.claude/skills/demo/`.\n"
)
MARKED = f"# {OWNERSHIP}\n"

PARITY_SCENARIOS: dict[str, tuple[dict[str, str | bytes], dict[str, Any]]] = {
    "every_artifact_matches": (
        {
            "CLAUDE.md": PARITY_CLAUDE,
            ".github/copilot-instructions.md": MATCHING_COPILOT,
            "AGENTS.md": MATCHING_AGENTS,
            ".claude/skills/demo/SKILL.md": DEMO_CANONICAL,
            ".agents/skills/demo/SKILL.md": MATCHING_SHIM,
            ".agents/skills/orphan/SKILL.md": MARKED,
            ".codex/config.toml": MARKED,
            ".mcp.json": "{}\n",
            ".github/mcp.json": "[]\n",
        },
        {
            "artifacts": [
                {"path": ".github/copilot-instructions.md"},
                {"path": "AGENTS.md"},
                {"path": ".agents/skills/demo/SKILL.md"},
                {"path": ".agents/skills/orphan/SKILL.md"},
                {"path": ".codex/config.toml"},
                {"path": ".mcp.json", "hash": _content_hash("{}\n")},
                {"path": ".github/mcp.json"},
            ]
        },
    ),
    "every_artifact_drifts": (
        {
            "CLAUDE.md": PARITY_CLAUDE,
            ".github/copilot-instructions.md": f"# {OWNERSHIP}\n\n## Overview\n\nA test repo.\n",
            "AGENTS.md": MATCHING_AGENTS + "Extra.\n",
            ".claude/skills/demo/SKILL.md": DEMO_CANONICAL,
            ".agents/skills/demo/SKILL.md": MATCHING_SHIM.replace("authoritative", "primary"),
            ".github/agents/reviewer.md": "# Reviewer\n",
            ".codex/config.toml": UNDECODABLE,
            ".mcp.json": "{}\n",
            ".vscode/mcp.json": "# no marker\n",
        },
        {
            "artifacts": [
                {"path": ""},
                {},
                {"path": "../outside.md"},
                {"path": "README.md"},
                {"path": ".github/skills/a/b/SKILL.md"},
                {"path": ".github/mcp.json"},
                {"path": ".codex/config.toml"},
                {"path": ".mcp.json", "hash": "0" * 64},
                {"path": ".github/agents/reviewer.md", "hash": _content_hash("# Reviewer\n")},
                {"path": ".github/copilot-instructions.md"},
                {"path": "AGENTS.md"},
                {"path": ".agents/skills/demo/SKILL.md"},
                {"path": ".vscode/mcp.json"},
            ]
        },
    ),
    "hash_mismatch_on_an_unmarked_file": (
        {".github/agents/reviewer.md": "# Reviewer\n"},
        {"artifacts": [{"path": ".github/agents/reviewer.md", "hash": "0" * 64}]},
    ),
    "copilot_sections_differ": (
        {
            "CLAUDE.md": PARITY_CLAUDE,
            ".github/copilot-instructions.md": COPILOT_HEADER + "## Overview\n\nA different repo.\n",
        },
        {"artifacts": [{"path": ".github/copilot-instructions.md"}]},
    ),
    "copilot_custom_sections_match": (
        {
            "CLAUDE.md": PARITY_CLAUDE,
            ".github/copilot-instructions.md": COPILOT_HEADER + "## Formatting Rules\n\nUse tabs.\n",
        },
        {"copilot_sections": ["Formatting Rules"], "artifacts": [{"path": ".github/copilot-instructions.md"}]},
    ),
    "copilot_without_claude": (
        {".github/copilot-instructions.md": COPILOT_HEADER + "Anything.\n"},
        {"artifacts": [{"path": ".github/copilot-instructions.md"}]},
    ),
    "copilot_with_undecodable_claude": (
        {"CLAUDE.md": UNDECODABLE, ".github/copilot-instructions.md": COPILOT_HEADER + "Anything.\n"},
        {"artifacts": [{"path": ".github/copilot-instructions.md"}]},
    ),
    "copilot_without_banner_beside_undecodable_claude": (
        {"CLAUDE.md": UNDECODABLE, ".github/copilot-instructions.md": MARKED},
        {"artifacts": [{"path": ".github/copilot-instructions.md"}]},
    ),
    # A CLAUDE.md with no level-two heading of its own projects no section, as one whose only `## ` lines a list
    # item or a blockquote holds does, and neither stops the audit.
    "copilot_from_claude_without_a_section": (
        {
            "CLAUDE.md": "# CLAUDE.md\n\nText.\n",
            ".github/copilot-instructions.md": COPILOT_HEADER + "Text.\n",
        },
        {"artifacts": [{"path": ".github/copilot-instructions.md"}]},
    ),
    "copilot_from_claude_whose_headings_containers_hold": (
        {
            "CLAUDE.md": "# CLAUDE.md\n\n- Notes\n  ## Overview\n\n> ## Formatting Rules\n",
            ".github/copilot-instructions.md": COPILOT_HEADER + "Text.\n",
        },
        {"artifacts": [{"path": ".github/copilot-instructions.md"}]},
    ),
    "copilot_sections_absent_from_claude": (
        {
            "CLAUDE.md": "# CLAUDE.md\n\n## Other\n\nText.\n",
            ".github/copilot-instructions.md": COPILOT_HEADER + "Text.\n",
        },
        {"artifacts": [{"path": ".github/copilot-instructions.md"}]},
    ),
    "shims_without_a_reconstructable_canonical": (
        {
            ".claude/skills/nofront/SKILL.md": "No frontmatter.\n",
            ".agents/skills/nofront/SKILL.md": MARKED,
            ".claude/skills/open/SKILL.md": "---\nname: open\n",
            ".agents/skills/open/SKILL.md": MARKED,
            ".claude/skills/twice/SKILL.md": "---\nname: a\nname: b\ndescription: d\n---\n",
            ".agents/skills/twice/SKILL.md": MARKED,
            ".claude/skills/binary/SKILL.md": UNDECODABLE,
            ".agents/skills/binary/SKILL.md": MARKED,
        },
        {
            "artifacts": [
                {"path": ".agents/skills/nofront/SKILL.md"},
                {"path": ".agents/skills/open/SKILL.md"},
                {"path": ".agents/skills/twice/SKILL.md"},
                {"path": ".agents/skills/binary/SKILL.md"},
            ]
        },
    ),
    "no_artifacts": ({}, {}),
}

AUTHORITY_EXPECTED: dict[str, tuple[str, str, list[tuple[str, str, str | None, str]]]] = {
    "nothing": (
        "unconfigured",
        "empty",
        [
            ("INFO", "authority", None, "Authority classification: unconfigured (signals: none)"),
        ],
    ),
    # Claude Code's memory page reads .claude/CLAUDE.md as the project's CLAUDE.md, so it is the same signal.
    "dot_claude_md_alone": (
        "ambiguous",
        "empty",
        [("INFO", "authority", None, "Authority classification: ambiguous (signals: claude_md_exists)")],
    ),
    "maintained_dot_claude_md": (
        "conforming",
        "empty",
        [
            (
                "INFO",
                "authority",
                None,
                "Authority classification: conforming (signals: claude_md_exists, maintaining_section)",
            )
        ],
    ),
    "manifest_with_every_signal": (
        "conforming",
        "manifest",
        [
            (
                "INFO",
                "authority",
                None,
                "Authority classification: conforming (signals: manifest, "
                "claude_md_exists, maintaining_section, generator_script, ci_parity)",
            ),
        ],
    ),
    "manifest_and_plain_claude": (
        "conforming",
        "manifest",
        [
            ("INFO", "authority", None, "Authority classification: conforming (signals: manifest, claude_md_exists)"),
        ],
    ),
    "manifest_not_an_object": (
        "unconfigured",
        "empty",
        [
            ("WARNING", "authority", ".github/ai-config-manifest.json", "Manifest is not a JSON object"),
            ("INFO", "authority", None, "Authority classification: unconfigured (signals: none)"),
        ],
    ),
    "manifest_malformed": (
        "ambiguous",
        "empty",
        [
            (
                "WARNING",
                "authority",
                ".github/ai-config-manifest.json",
                "Manifest exists but is malformed: Expecting property name enclosed in double quotes: line 1 column 2 "
                "(char 1)",
            ),
            ("INFO", "authority", None, "Authority classification: ambiguous (signals: claude_md_exists)"),
        ],
    ),
    "manifest_undecodable": (
        "unconfigured",
        "empty",
        [
            ("WARNING", "authority", ".github/ai-config-manifest.json", f"Manifest exists but is malformed: {DECODED}"),
            ("INFO", "authority", None, "Authority classification: unconfigured (signals: none)"),
        ],
    ),
    "manifest_schema_errors": (
        "conforming",
        "empty",
        [
            (
                "ERROR",
                "authority",
                ".github/ai-config-manifest.json",
                "Manifest schema: schemaVersion must be an integer",
            ),
            ("ERROR", "authority", ".github/ai-config-manifest.json", "Manifest schema: runtimes is required"),
            ("ERROR", "authority", ".github/ai-config-manifest.json", "Manifest schema: surfaces must be a list"),
            ("ERROR", "authority", ".github/ai-config-manifest.json", "Manifest schema: features[0] must be a string"),
            ("ERROR", "authority", ".github/ai-config-manifest.json", "Manifest schema: mcp_servers is required"),
            (
                "INFO",
                "authority",
                None,
                "Authority classification: conforming (signals: claude_md_exists, maintaining_section)",
            ),
        ],
    ),
    "manifest_canonical_missing": (
        "conforming",
        "empty",
        [
            (
                "ERROR",
                "authority",
                ".github/ai-config-manifest.json",
                "Manifest declares canonical source 'CLAUDE.md' but it does not exist",
            ),
            ("INFO", "authority", None, "Authority classification: conforming (signals: generator_script, ci_parity)"),
        ],
    ),
    "manifest_without_derived_artifacts": (
        "ambiguous",
        "empty",
        [
            ("ERROR", "authority", ".github/ai-config-manifest.json", "Manifest declares no derived artifacts"),
            ("INFO", "authority", None, "Authority classification: ambiguous (signals: claude_md_exists)"),
        ],
    ),
    "generator_declares_alternative_source": (
        "alternative",
        "manifest",
        [
            (
                "INFO",
                "authority",
                ".github/ai-config-manifest.json",
                "Manifest declares alternative canonical source: AGENTS.md",
            ),
        ],
    ),
    "other_generator_declares_alternative_source": (
        "alternative",
        "manifest",
        [
            (
                "INFO",
                "authority",
                ".github/ai-config-manifest.json",
                "Manifest declares alternative canonical source: AGENTS.md",
            ),
        ],
    ),
    "other_generator_declares_claude": (
        "conforming",
        "empty",
        [
            (
                "INFO",
                "authority",
                None,
                "Authority classification: conforming (signals: claude_md_exists, maintaining_section)",
            ),
        ],
    ),
    "generator_without_canonical_source": (
        "unconfigured",
        "empty",
        [
            ("INFO", "authority", None, "Authority classification: unconfigured (signals: none)"),
        ],
    ),
    "claude_undecodable": (
        "ambiguous",
        "empty",
        [
            ("INFO", "authority", None, "Authority classification: ambiguous (signals: claude_md_exists)"),
        ],
    ),
    "signals_that_do_not_count": (
        "unconfigured",
        "empty",
        [
            ("INFO", "authority", None, "Authority classification: unconfigured (signals: none)"),
        ],
    ),
    "generator_and_ci_without_claude": (
        "conforming",
        "empty",
        [
            ("INFO", "authority", None, "Authority classification: conforming (signals: generator_script, ci_parity)"),
        ],
    ),
    "ci_only": (
        "ambiguous",
        "empty",
        [
            ("INFO", "authority", None, "Authority classification: ambiguous (signals: ci_parity)"),
        ],
    ),
}
PARITY_EXPECTED: dict[str, list[tuple[str, str, str | None, str]]] = {
    "every_artifact_matches": [],
    "every_artifact_drifts": [
        ("ERROR", "parity", "", "Manifest path rejected: empty path"),
        ("ERROR", "parity", "", "Manifest path rejected: empty path"),
        ("ERROR", "parity", "../outside.md", "Manifest path rejected: path traversal not allowed: ../outside.md"),
        ("ERROR", "parity", "README.md", "Manifest path rejected: path not in manifest allowlist: README.md"),
        (
            "ERROR",
            "parity",
            ".github/skills/a/b/SKILL.md",
            "Manifest path rejected: skill projection path must have "
            "exactly one skill-name segment: .github/skills/a/b/SKILL.md",
        ),
        ("ERROR", "parity", ".github/mcp.json", "Generated artifact missing: .github/mcp.json"),
        ("ERROR", "parity", ".codex/config.toml", f"Generated artifact exists but could not be read: {DECODED}"),
        ("ERROR", "parity", ".mcp.json", "Artifact modified (hash mismatch with manifest)"),
        ("ERROR", "parity", ".github/copilot-instructions.md", "Copilot instructions missing banner"),
        ("ERROR", "parity", "AGENTS.md", "Content does not match deterministic template"),
        ("ERROR", "parity", ".agents/skills/demo/SKILL.md", "Content does not match deterministic template"),
    ],
    "hash_mismatch_on_an_unmarked_file": [
        ("ERROR", "parity", ".github/agents/reviewer.md", "Artifact modified (hash mismatch with manifest)"),
    ],
    "copilot_sections_differ": [
        (
            "ERROR",
            "parity",
            ".github/copilot-instructions.md",
            "Copilot instructions sections do not match CLAUDE.md content",
        ),
    ],
    "copilot_custom_sections_match": [],
    # The manifest is not accepted without CLAUDE.md, and the inventory reports one it cannot read.
    "copilot_without_claude": [],
    "copilot_with_undecodable_claude": [],
    "copilot_without_banner_beside_undecodable_claude": [
        ("ERROR", "parity", ".github/copilot-instructions.md", "Copilot instructions missing banner"),
    ],
    "copilot_from_claude_without_a_section": [
        (
            "ERROR",
            "parity",
            ".github/copilot-instructions.md",
            "CLAUDE.md holds none of the sections the manifest projects, so the Copilot instructions were not compared",
        ),
    ],
    "copilot_from_claude_whose_headings_containers_hold": [
        (
            "ERROR",
            "parity",
            ".github/copilot-instructions.md",
            "CLAUDE.md holds none of the sections the manifest projects, so the Copilot instructions were not compared",
        ),
    ],
    "copilot_sections_absent_from_claude": [
        (
            "ERROR",
            "parity",
            ".github/copilot-instructions.md",
            "CLAUDE.md holds none of the sections the manifest projects, so the Copilot instructions were not compared",
        ),
    ],
    "shims_without_a_reconstructable_canonical": [],
    "no_artifacts": [],
}


def opens_in_another_case(folder: Path) -> bool:
    """Whether `folder`'s file system finds an entry by its name in another case, measured apart from the audit, which
    asks the folder for the entry a runtime opens: a CI leg on Windows, which folds case, and one on Linux, which keeps
    it, each take one branch of a test that reads this."""
    probe = folder / "Case-Probe"
    probe.write_bytes(b"")
    try:
        return os.path.lexists(folder / "cASE-pROBE")
    finally:
        probe.unlink()


def _write_fixture(root: Path, files: dict[str, str | bytes]) -> None:
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content.replace("<repo>", root.name), encoding="utf-8")


def _finding_rows(findings: list[audit.Finding]) -> list[tuple[str, str, str | None, str]]:
    return [(f.severity, f.check, f.path, f.message) for f in findings]


def authority_result(files: dict[str, str | bytes]) -> tuple[str, str, list[tuple[str, str, str | None, str]]]:
    """Classify a fixture; the manifest data is 'manifest' when it is the file's object, else 'empty'."""
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        _write_fixture(root, files)
        classification, data, findings = audit.classify_authority(root)
        written = files.get(MANIFEST_PATH)
        if data == {}:
            returned = "empty"
        elif isinstance(written, str) and data == json.loads(written):
            returned = "manifest"
        else:
            returned = repr(data)
        return classification, returned, _finding_rows(findings)


def parity_rows(files: dict[str, str | bytes], manifest: dict[str, Any]) -> list[tuple[str, str, str | None, str]]:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        _write_fixture(root, files)
        return _finding_rows(audit.check_parity(root, manifest))


# The exact result of the authority classification and the parity check for each branch they take.


def test_every_authority_scenario_has_its_expected_result() -> None:
    assert set(AUTHORITY_SCENARIOS) == set(AUTHORITY_EXPECTED)


@pytest.mark.parametrize("name", list(AUTHORITY_SCENARIOS))
def test_authority_classification_and_findings(name: str) -> None:
    assert AUTHORITY_EXPECTED[name] == authority_result(AUTHORITY_SCENARIOS[name])


def test_every_parity_scenario_has_its_expected_findings() -> None:
    assert set(PARITY_SCENARIOS) == set(PARITY_EXPECTED)


@pytest.mark.parametrize("name", list(PARITY_SCENARIOS))
def test_parity_findings_and_their_order(name: str) -> None:
    files, manifest = PARITY_SCENARIOS[name]
    assert PARITY_EXPECTED[name] == parity_rows(files, manifest)


# ---------------------------------------------------------------------------
# Results of the manifest schema validation and the inventory check
# ---------------------------------------------------------------------------

ABSENT = object()


def _schema(**overrides: Any) -> dict[str, Any]:
    """A manifest that passes the schema, with fields replaced, or removed when given ABSENT."""
    data: dict[str, Any] = {
        "schemaVersion": 1,
        "runtimes": [],
        "surfaces": [],
        "features": [],
        "artifacts": [],
        "mcp_servers": [],
    }
    data.update(overrides)
    return {key: value for key, value in data.items() if value is not ABSENT}


SCHEMA_SCENARIOS: dict[str, dict[str, Any]] = {
    "minimal": _schema(),
    "every_field_valid": _schema(
        runtimes=["claude", "codex"],
        surfaces=["copilot_cli"],
        features=["mcp"],
        artifacts=[
            {"path": "AGENTS.md"},
            {"path": "AGENTS.md", "hash": "abc"},
            {"path": ".mcp.json", "hash": "h"},
            {"path": MANIFEST_PATH},
        ],
        mcp_servers=[{"name": "docs", "transport": "stdio", "targets": ["claude"]}],
        runtimeRoles={"copilot_cli": "full_local_host"},
        copilot_sections=["Build"],
    ),
    "schema_version_absent": _schema(schemaVersion=ABSENT),
    "schema_version_null": _schema(schemaVersion=None),
    "schema_version_string": _schema(schemaVersion="1"),
    "schema_version_bool": _schema(schemaVersion=True),
    "schema_version_float": _schema(schemaVersion=1.0),
    "schema_version_unsupported": _schema(schemaVersion=2),
    "schema_version_zero": _schema(schemaVersion=0),
    "string_lists_absent": _schema(runtimes=ABSENT, surfaces=None, features=ABSENT),
    "string_lists_not_lists": _schema(runtimes="claude", surfaces={}, features=3),
    "string_lists_with_non_strings": _schema(runtimes=["claude", 1, None], surfaces=[True], features=["a", ["b"]]),
    "artifacts_absent": _schema(artifacts=ABSENT),
    "artifacts_null": _schema(artifacts=None),
    "artifacts_not_a_list": _schema(artifacts="AGENTS.md"),
    "artifact_entries_malformed": _schema(artifacts=["AGENTS.md", {}, {"path": 3}, {"path": None, "hash": 5}]),
    "json_artifact_hashes": _schema(
        artifacts=[
            {"path": ".mcp.json"},
            {"path": ".vscode/mcp.json", "hash": ""},
            {"path": ".github/mcp.json", "hash": 7},
            {"path": ".mcp.json", "hash": "h"},
        ]
    ),
    "manifest_artifact_is_not_json": _schema(artifacts=[{"path": MANIFEST_PATH}, {"path": MANIFEST_PATH, "hash": 3}]),
    "other_artifact_hashes": _schema(
        artifacts=[
            {"path": "AGENTS.md", "hash": 3},
            {"path": "AGENTS.md", "hash": ""},
            {"path": "AGENTS.md", "hash": None},
        ]
    ),
    "mcp_servers_absent": _schema(mcp_servers=ABSENT),
    "mcp_servers_not_a_list": _schema(mcp_servers={}),
    "mcp_server_entries_malformed": _schema(
        mcp_servers=[
            "docs",
            {},
            {"name": "   ", "transport": 1, "targets": "claude"},
            {"name": 5, "transport": "stdio", "targets": ["claude", 2, None]},
        ]
    ),
    "runtime_roles_null": _schema(runtimeRoles=None),
    "runtime_roles_not_an_object": _schema(runtimeRoles=[]),
    "runtime_roles_entries": _schema(
        runtimeRoles={"copilot_cli": "full_local_host", "vscode": "x", "code_review": 3, "jetbrains": None}
    ),
    "copilot_sections_null": _schema(copilot_sections=None),
    "copilot_sections_empty": _schema(copilot_sections=[]),
    "copilot_sections_not_a_list": _schema(copilot_sections="Build"),
    "copilot_sections_with_a_non_string": _schema(copilot_sections=["Build", 1]),
    # Keys in reverse order, so the result's order is the validator's, not the manifest's.
    "every_field_wrong": {
        "copilot_sections": 1,
        "runtimeRoles": {"bad": 1},
        "mcp_servers": [1],
        "artifacts": [1],
        "features": [1],
        "surfaces": "s",
        "schemaVersion": "x",
    },
}

SCHEMA_EXPECTED: dict[str, list[str]] = {
    "minimal": [],
    "every_field_valid": [],
    "schema_version_absent": ["schemaVersion must be an integer"],
    "schema_version_null": ["schemaVersion must be an integer"],
    "schema_version_string": ["schemaVersion must be an integer"],
    "schema_version_bool": ["schemaVersion must be an integer"],
    "schema_version_float": ["schemaVersion must be an integer"],
    "schema_version_unsupported": ["schemaVersion 2 is not supported (expected 1)"],
    "schema_version_zero": ["schemaVersion 0 is not supported (expected 1)"],
    "string_lists_absent": ["runtimes is required", "surfaces is required", "features is required"],
    "string_lists_not_lists": ["runtimes must be a list", "surfaces must be a list", "features must be a list"],
    "string_lists_with_non_strings": [
        "runtimes[1] must be a string",
        "runtimes[2] must be a string",
        "surfaces[0] must be a string",
        "features[1] must be a string",
    ],
    "artifacts_absent": ["artifacts is required"],
    "artifacts_null": ["artifacts is required"],
    "artifacts_not_a_list": ["artifacts must be a list"],
    "artifact_entries_malformed": [
        "artifacts[0] must be an object",
        "artifacts[1].path must be a string",
        "artifacts[2].path must be a string",
        "artifacts[3].path must be a string",
    ],
    "json_artifact_hashes": [
        "artifacts[0].hash is required for JSON artifact '.mcp.json'",
        "artifacts[1].hash is required for JSON artifact '.vscode/mcp.json'",
        "artifacts[2].hash is required for JSON artifact '.github/mcp.json'",
    ],
    "manifest_artifact_is_not_json": ["artifacts[1].hash must be a string or absent"],
    "other_artifact_hashes": ["artifacts[0].hash must be a string or absent"],
    "mcp_servers_absent": ["mcp_servers is required"],
    "mcp_servers_not_a_list": ["mcp_servers must be a list"],
    "mcp_server_entries_malformed": [
        "mcp_servers[0] must be an object",
        "mcp_servers[1].name must be a non-empty string",
        "mcp_servers[1].transport must be a string",
        "mcp_servers[1].targets must be a list",
        "mcp_servers[2].name must be a non-empty string",
        "mcp_servers[2].transport must be a string",
        "mcp_servers[2].targets must be a list",
        "mcp_servers[3].name must be a non-empty string",
        "mcp_servers[3].targets[1] must be a string",
        "mcp_servers[3].targets[2] must be a string",
    ],
    "runtime_roles_null": [],
    "runtime_roles_not_an_object": ["runtimeRoles must be an object when present"],
    "runtime_roles_entries": [
        "runtimeRoles has unknown Copilot surface 'vscode'",
        "runtimeRoles.code_review must be a string",
        "runtimeRoles has unknown Copilot surface 'jetbrains'",
        "runtimeRoles.jetbrains must be a string",
    ],
    "copilot_sections_null": [],
    "copilot_sections_empty": [],
    "copilot_sections_not_a_list": ["copilot_sections must be a list of strings when present"],
    "copilot_sections_with_a_non_string": ["copilot_sections must be a list of strings when present"],
    "every_field_wrong": [
        "schemaVersion must be an integer",
        "runtimes is required",
        "surfaces must be a list",
        "features[0] must be a string",
        "artifacts[0] must be an object",
        "mcp_servers[0] must be an object",
        "runtimeRoles has unknown Copilot surface 'bad'",
        "runtimeRoles.bad must be a string",
        "copilot_sections must be a list of strings when present",
    ],
}

SCHEMA_AUTHORITY_ROWS: list[tuple[str, str, str | None, str]] = [
    ("ERROR", "authority", ".github/ai-config-manifest.json", f"Manifest schema: {message}")
    for message in (
        "schemaVersion must be an integer",
        "runtimes is required",
        "surfaces must be a list",
        "features[0] must be a string",
        "artifacts[0] must be an object",
        "mcp_servers[0] must be an object",
        "runtimeRoles has unknown Copilot surface 'bad'",
        "runtimeRoles.bad must be a string",
        "copilot_sections must be a list of strings when present",
    )
]

DIRECTORY = "<directory>"
UNREAD = "Could not read, so the checks that read it did not run:"

INVENTORY_SCENARIOS: dict[str, dict[str, str | bytes]] = {
    "nothing": {},
    "every_fixed_file": {
        "CLAUDE.md": "x",
        "GEMINI.md": "x",
        "REVIEW.md": "x",
        ".codex/config.toml": "x",
        ".mcp.json": "x",
        ".github/mcp.json": "x",
        ".vscode/mcp.json": "x",
        ".github/copilot-instructions.md": "x",
        ".github/workflows/copilot-setup-steps.yml": "x",
        MANIFEST_PATH: "x",
    },
    "fixed_file_is_a_directory": {"CLAUDE.md": DIRECTORY},
    "root_instruction_files_are_directories": {"AGENTS.md": DIRECTORY, "AGENTS.override.md": DIRECTORY},
    "claude_code_files": {
        ".claude/CLAUDE.md": "x",
        "CLAUDE.local.md": "x",
        ".claude/settings.json": "{}",
        ".claude/settings.local.json": "{}",
        ".claude/rules/testing.md": "x",
        ".claude/rules/frontend/ui.md": "x",
        ".claude/rules/notes.txt": "x",
    },
    "claude_rules_without_markdown": {".claude/rules/notes.txt": "x"},
    "claude_rules_is_a_file": {".claude/rules": "x"},
    "codex_agents_is_a_file": {".codex/agents": "x", ".codex/rules/default.rules": "x"},
    # The project configuration Copilot CLI's pages say it loads; a file in .github/hooks that is not JSON, such as a
    # git hook kept there, is no hook file of Copilot's.
    "copilot_cli_files": {
        ".github/hooks/a.json": "{}",
        ".github/hooks/pre-commit": "x",
        ".github/copilot/settings.json": "{}",
        ".github/copilot/settings.local.json": "{}",
        ".copilot/skills/x/SKILL.md": "x",
        ".copilot/mcp-config.json": "{}",
        ".github/lsp.json": "{}",
        ".github/extensions/e/extension.mjs": "x",
    },
    "copilot_folders_are_files": {".github/hooks": "x", ".github/extensions": "x"},
    "copilot_folder_is_a_file": {".copilot": "x"},
    "codex_files": {
        ".codex/hooks.json": "{}",
        ".codex/agents/reviewer.toml": "x",
        ".codex/agents/explorer.toml": "x",
        ".codex/agents/notes.md": "x",
        ".codex/rules/default.rules": "x",
        ".codex/rules/nested/inner.rules": "x",
    },
    "recursive_files": {
        "AGENTS.md": "x",
        "sub/AGENTS.md": "x",
        "sub/deeper/AGENTS.md": "x",
        "AGENTS.override.md": "x",
        ".git/AGENTS.md": "x",
        "vendor/.git/hooks/AGENTS.override.md": "x",
        "vendor/AGENTS.md": "x",
    },
    "skill_directories": {
        ".claude/skills/Beta/SKILL.md": "x",
        ".claude/skills/alpha/SKILL.md": "x",
        ".claude/skills/notes/README.md": "x",
        ".agents/skills": DIRECTORY,
        ".github/skills/demo/SKILL.md": "x",
    },
    "skill_directory_is_a_file": {".agents/skills": "x"},
    "skill_file_is_a_directory": {".claude/skills/demo/SKILL.md": DIRECTORY, ".claude/skills/alpha/SKILL.md": "x"},
    "runtime_folders_are_files": {".codex": "x", ".github": "x"},
    "agent_directories": {
        ".github/agents/Reviewer.md": "x",
        ".github/agents/author.agent.md": "x",
        ".github/agents/nested/inner.md": "x",
        ".claude/agents/only-a-folder/inner.md": "x",
    },
    "names_holding_the_separator": {
        ".claude/skills/a, b/SKILL.md": "x",
        ".claude/skills/c/SKILL.md": "x",
        ".github/agents/a, b.md": "x",
        ".github/agents/c.md": "x",
        ".claude/rules/a, b.md": "x",
        ".claude/rules/c.md": "x",
        ".github/hooks/a, b.json": "{}",
        ".github/hooks/c.json": "{}",
        ".codex/agents/a, b.toml": "x",
        ".codex/agents/c.toml": "x",
    },
    "agent_directory_is_empty": {".claude/agents": DIRECTORY},
    "agent_directory_is_a_file": {".github/agents": "x"},
    "path_specific_instructions": {
        ".github/instructions/a.instructions.md": "x",
        ".github/instructions/deep/b.instructions.md": "x",
        ".github/instructions/c.md": "x",
    },
    "instructions_without_matches": {".github/instructions/notes.md": "x"},
    "instructions_is_a_file": {".github/instructions": "x"},
    "generator_scripts": {"scripts/ai_config.py": "x", ".github/scripts/ai_config.py": "x"},
    "generator_is_a_directory": {"scripts/ai_config.py": DIRECTORY},
    "parity_workflows": {
        ".github/workflows/check.yaml": "run: python scripts/AI_CONFIG.py",
        ".github/workflows/parity.yml": "run: ai-config --check",
    },
    "workflow_not_naming_ai_config": {".github/workflows/build.yml": "run: make"},
    "unreadable_workflows": {
        ".github/workflows/broken.yml": UNDECODABLE,
        ".github/workflows/folder.yaml": DIRECTORY,
        ".github/workflows/parity.yaml": "ai_config",
    },
    "workflows_is_a_file": {".github/workflows": "ai-config"},
    "one_of_each_group": {
        ".github/workflows/copilot-setup-steps.yml": "uses ai_config",
        "scripts/ai_config.py": "x",
        ".github/instructions/a.instructions.md": "x",
        ".claude/agents/reviewer.md": "x",
        ".agents/skills/demo/SKILL.md": "x",
        "docs/AGENTS.md": "x",
        "CLAUDE.md": "x",
    },
}

INVENTORY_EXPECTED: dict[str, list[tuple[str, str, str | None, str]]] = {
    "nothing": [],
    "every_fixed_file": [
        ("INFO", "inventory", "CLAUDE.md", "Found CLAUDE.md"),
        ("INFO", "inventory", "GEMINI.md", "Found GEMINI.md"),
        ("INFO", "inventory", "REVIEW.md", "Found REVIEW.md"),
        ("INFO", "inventory", ".codex/config.toml", "Found .codex/config.toml"),
        ("INFO", "inventory", ".mcp.json", "Found .mcp.json"),
        ("INFO", "inventory", ".github/mcp.json", "Found .github/mcp.json"),
        ("INFO", "inventory", ".vscode/mcp.json", "Found .vscode/mcp.json"),
        ("INFO", "inventory", ".github/copilot-instructions.md", "Found .github/copilot-instructions.md"),
        (
            "INFO",
            "inventory",
            ".github/workflows/copilot-setup-steps.yml",
            "Found .github/workflows/copilot-setup-steps.yml",
        ),
        ("INFO", "inventory", ".github/ai-config-manifest.json", "Found .github/ai-config-manifest.json"),
    ],
    "fixed_file_is_a_directory": [
        ("ERROR", "inventory", "CLAUDE.md", f"{UNREAD} [Errno {errno.EISDIR}] not a file: <path>"),
    ],
    "root_instruction_files_are_directories": [
        ("ERROR", "inventory", "AGENTS.md", f"{UNREAD} [Errno {errno.EISDIR}] not a file: <path>"),
        ("ERROR", "inventory", "AGENTS.override.md", f"{UNREAD} [Errno {errno.EISDIR}] not a file: <path>"),
    ],
    "claude_code_files": [
        ("INFO", "inventory", ".claude/CLAUDE.md", "Found .claude/CLAUDE.md"),
        ("INFO", "inventory", "CLAUDE.local.md", "Found CLAUDE.local.md"),
        ("INFO", "inventory", ".claude/settings.json", "Found .claude/settings.json"),
        ("INFO", "inventory", ".claude/settings.local.json", "Found .claude/settings.local.json"),
        ("INFO", "inventory", ".claude/rules", "Rules found: frontend/ui.md, testing.md"),
    ],
    "claude_rules_without_markdown": [],
    "claude_rules_is_a_file": [
        ("ERROR", "inventory", ".claude/rules", f"{UNREAD} [Errno {errno.ENOTDIR}] not a directory: <path>"),
    ],
    "codex_agents_is_a_file": [
        ("ERROR", "inventory", ".codex/agents", f"{UNREAD} [Errno {errno.ENOTDIR}] not a directory: <path>"),
        ("INFO", "inventory", ".codex/rules", "Rules found: default.rules"),
    ],
    "codex_files": [
        ("INFO", "inventory", ".codex/hooks.json", "Found .codex/hooks.json"),
        ("INFO", "inventory", ".codex/agents", "Custom agents found: explorer.toml, reviewer.toml"),
        ("INFO", "inventory", ".codex/rules", "Rules found: default.rules"),
    ],
    "copilot_cli_files": [
        ("INFO", "inventory", ".copilot/mcp-config.json", "Found .copilot/mcp-config.json"),
        ("INFO", "inventory", ".github/lsp.json", "Found .github/lsp.json"),
        ("INFO", "inventory", ".github/copilot/settings.json", "Found .github/copilot/settings.json"),
        ("INFO", "inventory", ".github/copilot/settings.local.json", "Found .github/copilot/settings.local.json"),
        ("INFO", "inventory", ".copilot/skills", "Skills found: x"),
        ("INFO", "inventory", ".github/hooks", "Copilot hook files found: a.json"),
        ("INFO", "inventory", ".github/extensions", "Copilot extensions found: e"),
    ],
    "copilot_folders_are_files": [
        ("ERROR", "inventory", ".github/hooks", f"{UNREAD} [Errno {errno.ENOTDIR}] not a directory: <path>"),
        ("ERROR", "inventory", ".github/extensions", f"{UNREAD} [Errno {errno.ENOTDIR}] not a directory: <path>"),
    ],
    "copilot_folder_is_a_file": [
        ("ERROR", "inventory", ".copilot", f"{UNREAD} [Errno {errno.ENOTDIR}] not a directory: <path>"),
    ],
    "recursive_files": [
        ("INFO", "inventory", "AGENTS.md", "Found AGENTS.md"),
        ("INFO", "inventory", "sub/AGENTS.md", "Found sub/AGENTS.md"),
        ("INFO", "inventory", "sub/deeper/AGENTS.md", "Found sub/deeper/AGENTS.md"),
        ("INFO", "inventory", "AGENTS.override.md", "Found AGENTS.override.md"),
    ],
    "skill_directories": [
        ("INFO", "inventory", ".claude/skills", "Skills found: Beta, alpha"),
        ("INFO", "inventory", ".github/skills", "Skills found: demo"),
    ],
    "skill_directory_is_a_file": [
        ("ERROR", "inventory", ".agents/skills", f"{UNREAD} [Errno {errno.ENOTDIR}] not a directory: <path>"),
    ],
    "skill_file_is_a_directory": [
        ("INFO", "inventory", ".claude/skills", "Skills found: alpha"),
        ("ERROR", "inventory", ".claude/skills/demo/SKILL.md", f"{UNREAD} [Errno {errno.EISDIR}] not a file: <path>"),
    ],
    "runtime_folders_are_files": [
        ("ERROR", "inventory", ".codex", f"{UNREAD} [Errno {errno.ENOTDIR}] not a directory: <path>"),
        ("ERROR", "inventory", ".github", f"{UNREAD} [Errno {errno.ENOTDIR}] not a directory: <path>"),
    ],
    "agent_directories": [
        # Copilot CLI and Claude Code read the agents in a subfolder too.
        (
            "INFO",
            "inventory",
            ".github/agents",
            "Custom agent files found: Reviewer.md, author.agent.md, nested/inner.md",
        ),
        ("INFO", "inventory", ".claude/agents", "Custom agent files found: only-a-folder/inner.md"),
    ],
    "names_holding_the_separator": [
        ("INFO", "inventory", ".claude/skills", 'Skills found: "a, b", c'),
        ("INFO", "inventory", ".github/agents", 'Custom agent files found: "a, b.md", c.md'),
        ("INFO", "inventory", ".claude/rules", 'Rules found: "a, b.md", c.md'),
        ("INFO", "inventory", ".codex/agents", 'Custom agents found: "a, b.toml", c.toml'),
        ("INFO", "inventory", ".github/hooks", 'Copilot hook files found: "a, b.json", c.json'),
    ],
    "agent_directory_is_empty": [],
    "agent_directory_is_a_file": [
        ("ERROR", "inventory", ".github/agents", f"{UNREAD} [Errno {errno.ENOTDIR}] not a directory: <path>"),
    ],
    "path_specific_instructions": [
        ("INFO", "inventory", ".github/instructions", "2 path-specific instruction file(s)"),
    ],
    "instructions_without_matches": [],
    "instructions_is_a_file": [
        ("ERROR", "inventory", ".github/instructions", f"{UNREAD} [Errno {errno.ENOTDIR}] not a directory: <path>"),
    ],
    "generator_scripts": [
        ("INFO", "inventory", ".github/scripts/ai_config.py", "Generator script found: .github/scripts/ai_config.py"),
        ("INFO", "inventory", "scripts/ai_config.py", "Generator script found: scripts/ai_config.py"),
    ],
    "generator_is_a_directory": [
        ("ERROR", "inventory", "scripts/ai_config.py", f"{UNREAD} [Errno {errno.EISDIR}] not a file: <path>"),
    ],
    "parity_workflows": [
        ("INFO", "inventory", ".github/workflows/parity.yml", "AI config parity workflow found"),
        ("INFO", "inventory", ".github/workflows/check.yaml", "AI config parity workflow found"),
    ],
    "workflow_not_naming_ai_config": [],
    "unreadable_workflows": [
        (
            "ERROR",
            "inventory",
            ".github/workflows/broken.yml",
            "Could not read, so the checks that read it did not run: 'utf-8' codec can't decode byte 0x80 in "
            "position 0: invalid start byte",
        ),
        ("INFO", "inventory", ".github/workflows/parity.yaml", "AI config parity workflow found"),
    ],
    "workflows_is_a_file": [
        ("ERROR", "inventory", ".github/workflows", f"{UNREAD} [Errno {errno.ENOTDIR}] not a directory: <path>"),
    ],
    "one_of_each_group": [
        ("INFO", "inventory", "CLAUDE.md", "Found CLAUDE.md"),
        (
            "INFO",
            "inventory",
            ".github/workflows/copilot-setup-steps.yml",
            "Found .github/workflows/copilot-setup-steps.yml",
        ),
        ("INFO", "inventory", "docs/AGENTS.md", "Found docs/AGENTS.md"),
        ("INFO", "inventory", ".agents/skills", "Skills found: demo"),
        ("INFO", "inventory", ".claude/agents", "Custom agent files found: reviewer.md"),
        ("INFO", "inventory", ".github/instructions", "1 path-specific instruction file(s)"),
        ("INFO", "inventory", "scripts/ai_config.py", "Generator script found: scripts/ai_config.py"),
        ("INFO", "inventory", ".github/workflows/copilot-setup-steps.yml", "AI config parity workflow found"),
    ],
}


def inventory_rows(files: dict[str, str | bytes]) -> list[tuple[str, str, str | None, str]]:
    """Inventory a fixture whose DIRECTORY entries are empty folders."""
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        for relative in (path for path, content in files.items() if content == DIRECTORY):
            (root / relative).mkdir(parents=True)
        _write_fixture(root, {path: content for path, content in files.items() if content != DIRECTORY})
        # An error names its path as the temporary folder spells it; a row names it <path>.
        return [
            (severity, check, path, message.replace(repr(str(root / path)), "<path>") if path else message)
            for severity, check, path, message in _finding_rows(audit.check_inventory(root))
        ]


class ManifestSchemaAndInventorySequenceTests(unittest.TestCase):
    """The exact result of the manifest schema validation and the inventory check for each branch they take."""

    def test_schema_errors_become_authority_findings_in_order(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            data = SCHEMA_SCENARIOS["every_field_wrong"]
            classification, returned, findings = audit._validate_claude_manifest(Path(temporary), data)
        self.assertEqual((None, {}), (classification, returned))
        self.assertEqual(SCHEMA_AUTHORITY_ROWS, _finding_rows(findings))


def test_every_schema_scenario_has_its_expected_errors() -> None:
    assert set(SCHEMA_SCENARIOS) == set(SCHEMA_EXPECTED)


@pytest.mark.parametrize("name", list(SCHEMA_SCENARIOS))
def test_manifest_schema_errors_and_their_order(name: str) -> None:
    assert SCHEMA_EXPECTED[name] == audit._validate_manifest_schema(SCHEMA_SCENARIOS[name])


def test_every_inventory_scenario_has_its_expected_findings() -> None:
    assert set(INVENTORY_SCENARIOS) == set(INVENTORY_EXPECTED)


@pytest.mark.parametrize("name", list(INVENTORY_SCENARIOS))
def test_inventory_findings_and_their_order(name: str) -> None:
    assert INVENTORY_EXPECTED[name] == inventory_rows(INVENTORY_SCENARIOS[name])


class GeneratedLayoutReferenceTests(unittest.TestCase):
    """references/generated-layout.md documents the layout the audit checks; it must agree with the engine."""

    REFERENCE = Path(__file__).resolve().parent.parent / "references/generated-layout.md"

    def _table(self, heading: str) -> list[list[str]]:
        lines = self.REFERENCE.read_text(encoding="utf-8").splitlines()
        start = lines.index(heading) + 1
        rows = []
        for line in lines[start:]:
            if line.startswith("#"):
                break
            if line.startswith("|") and not line.startswith("|---"):
                rows.append([cell.strip() for cell in line.strip("|").split("|")])
        return rows[1:]

    def test_transport_table_matches_the_engine(self) -> None:
        targets = ["claude", "codex", "copilot_local", "vscode", "copilot_repository"]
        documented = {
            row[0].strip("`"): {target for target, cell in zip(targets, row[1:], strict=True) if cell == "Yes"}
            for row in self._table("### Transport compatibility")
        }
        expected = {
            "stdio": {"claude", "codex", "copilot_local", "vscode", "copilot_repository"},
            "local": {"copilot_local", "copilot_repository"},
            "http": {"claude", "codex", "copilot_local", "vscode", "copilot_repository"},
            "sse": {"claude", "copilot_local", "vscode", "copilot_repository"},
        }
        self.assertEqual(expected, documented)
        self.assertEqual(expected, audit.TRANSPORT_COMPATIBILITY)

    def test_every_generated_file_is_a_path_the_manifest_may_own(self) -> None:
        documented = {
            path.replace("<name>", "*")
            for row in self._table("## What each choice generates")
            for path in re.findall(r"`([^`]+\.(?:md|json|toml|yml))`", row[1])
        }
        self.assertIn(".github/workflows/ai-config-parity-pr.yml", documented)
        self.assertEqual(set(), documented - set(audit.MANIFEST_ALLOWED_PATHS))

    def test_the_copilot_local_tools_row_names_what_the_mcp_check_accepts(self) -> None:
        row = next(row for row in self._table("## MCP server objects") if row[0] == "`copilot_local.tools`")
        self.assertEqual(["null", '["*"]'], re.findall(r"`([^`]+)`", row[1])[:2])
        manifest = {"mcp_servers": [{"name": "docs", "targets": ["claude", "copilot_local"]}]}
        accepted = {
            json.dumps(tools): not audit._check_copilot_local_tools(
                manifest, {"docs": {"command": "d", "tools": tools}}
            )
            for tools in (None, ["*"], ["search"])
        }
        self.assertEqual({"null": True, '["*"]': True, '["search"]': False}, accepted)


# Each surface of check 7's table in audit-policy.md, by its row, with its name in a scope.
TABLE_SURFACES = {
    "Copilot CLI/app": "copilot_cli",
    "Cloud agent": "cloud_agent",
    "Code review": "code_review",
    "JetBrains": "jetbrains",
    "VS Code": "vscode",
}
# Each instruction file a surface may read, by the words the table names it with.
TABLE_SOURCES: dict[str, dict[str, str | bytes]] = {
    "`CLAUDE.md`": {"CLAUDE.md": "# Rules\n"},
    "`.claude/CLAUDE.md`": {".claude/CLAUDE.md": "# Rules\n"},
    "`CLAUDE.local.md`": {"CLAUDE.local.md": "# Rules\n"},
    "`AGENTS.md`": {"AGENTS.md": PLAIN_AGENTS},
    "`GEMINI.md`": {"GEMINI.md": "# Rules\n"},
    "`REVIEW.md`": {"REVIEW.md": "# Rules\n"},
    "`.github/copilot-instructions.md`": {".github/copilot-instructions.md": "# Copilot\n"},
    "path-specific instructions": {".github/instructions/a.instructions.md": "---\napplyTo: '**'\n---\nRules\n"},
    "`.claude/rules`": {".claude/rules/style.md": "# Rules\n"},
}


@pytest.mark.parametrize("words", list(TABLE_SOURCES))
@pytest.mark.parametrize("row", list(TABLE_SURFACES))
def test_the_policy_s_surface_table_names_exactly_the_sources_the_audit_reads(
    tmp_path: Path, row: str, words: str
) -> None:
    policy = (Path(__file__).resolve().parent.parent / "references/audit-policy.md").read_text(encoding="utf-8")
    section = policy[policy.index("### 7. Instruction Layering") : policy.index("### 8. ")]
    cells = {line.split("|")[1].strip(): line.split("|")[2] for line in section.splitlines() if line.startswith("| ")}
    # JetBrains' row ends by naming what it does not read.
    named = words in cells[row].split("; no ")[0]
    _write_fixture(tmp_path, TABLE_SOURCES[words])
    scope = {"surfaces": [TABLE_SURFACES[row]]}
    assert named == bool(audit.review_files(tmp_path, scope)), cells[row]
    if row != "VS Code":  # its settings alone decide what it reads, so it has no finding of its sources
        findings = audit.check_instruction_layering(tmp_path, scope, scheme=True)
        sourceless = [f.message for f in findings if f.check == "layering" and f.severity == "ERROR"]
        assert named == (not sourceless), sourceless


@pytest.mark.parametrize(
    ("text", "plain"),
    [
        ('{"a": 1} // end', '{"a": 1}       '),
        ('// one\r\n{"a": 1}', '      \r\n{"a": 1}'),
        ('{/* a\r\n b */"a": 1}', '{    \r\n     "a": 1}'),
        ('["https://x/*y*/", 1]', '["https://x/*y*/", 1]'),
        (r'["\"//", "\\"] // "', r'["\"//", "\\"]     '),
        ('["a,]", "b,}"]', '["a,]", "b,}"]'),
        ("[1,]", "[1 ]"),
        ('{"a": [1,\n],\n}', '{"a": [1 \n] \n}'),
        ("[1, // last\n]", "[1         \n]"),
        ("[1 /* a */ , /* b */ ]", "[1                   ]"),
        # What no reader of comments takes stays as it is, for the JSON reader to refuse.
        ("[,]", "[,]"),
        ("[/* a */,]", "[       ,]"),
        ("[1,,]", "[1,,]"),
        ('{"a":,}', '{"a":,}'),
        ("[1] /* open ,]", "[1] /* open ,]"),
        ('["open // ,]', '["open // ,]'),
        ('["open\\', '["open\\'),
        ("[1] / 2", "[1] / 2"),
    ],
)
def test_comments_and_trailing_commas_are_blanked_in_place(text: str, plain: str) -> None:
    assert audit.without_comments(text) == plain


@pytest.mark.parametrize("piece", ["/*", '\\"', '"', ",", ", ", "[", "[ ", "//", "/", "\\"])
def test_a_long_run_of_one_comment_or_comma_piece_is_read_in_linear_time(piece: str) -> None:
    # Read again from each piece, a run this long would not end within the suite's time.
    for form in (f'"{piece * 400_000}', piece * 400_000, piece * 400_000 + "\n"):
        assert len(audit.without_comments(form)) == len(form)


class ReportSchemaReferenceTests(unittest.TestCase):
    """references/report-schema.md shows the report the engine prints; its examples must be that output."""

    REFERENCE = Path(__file__).resolve().parent.parent / "references/report-schema.md"

    def _fence(self, heading: str, language: str) -> str:
        text = self.REFERENCE.read_text(encoding="utf-8")
        section = text[text.index(heading) :]
        start = section.index(f"```{language}\n") + len(f"```{language}\n")
        return section[start : section.index("\n```\n", start) + 1]

    def _example(self) -> audit.AuditResult:
        return audit.AuditResult(
            repository="{repo_name}",
            root="{repo_root}",
            authority="conforming",
            scope_status="independently-derived",
            findings=[
                audit.Finding("INFO", "inventory", "CLAUDE.md", message="Found CLAUDE.md"),
                audit.Finding(
                    "WARNING",
                    "mcp",
                    message="Copilot repository MCP (cloud agent/code review) configured via repository settings "
                    "— cannot validate statically",
                ),
                audit.Finding(
                    "ERROR",
                    "copilot-config",
                    ".github/skills/demo/SKILL.md",
                    4,
                    "Frontmatter must use key: value entries, block scalars, block lists, or nested mappings",
                ),
            ],
            review=[
                audit.ReviewFile(".github/copilot-instructions.md"),
                audit.ReviewFile(
                    "CLAUDE.md",
                    "it lies behind CLAUDE.md, a link that leads out of the repository, which the audit does not "
                    "follow",
                ),
            ],
        )

    def test_the_markdown_example_is_the_report_the_engine_prints(self) -> None:
        self.assertEqual(self._fence("### Markdown (default)", "markdown"), audit.format_markdown(self._example()))

    def test_the_relay_table_names_each_key_the_relay_prints_in_its_order(self) -> None:
        text = self.REFERENCE.read_text(encoding="utf-8")
        section = text[text.index("### Relay (for the skill)") : text.index("### JSON (for CI integration)")]
        documented = [line.split("|")[1].strip().strip("`") for line in section.splitlines() if line.startswith("| `")]
        sources: dict[str, tuple[check_provenance.Source, ...]] = {
            "mcp": (check_provenance.Source(page="https://example.test", text="A passage."),)
        }
        printed: list[str] = []
        for line in audit.format_relay(self._example(), sources).splitlines():
            key = re.split(r"[\t ]", line)[0]
            if key not in printed:
                printed.append(key)
        self.assertEqual(
            ["REPOSITORY", "AUTHORITY", "SCOPE", "RESULT", "SUMMARY", "FINDING", "REVIEW", "UNREVIEWED", "SOURCE"],
            documented,
        )
        self.assertEqual(documented, printed)

    def test_the_json_example_is_the_report_the_engine_prints(self) -> None:
        self.assertEqual(
            json.loads(self._fence("### JSON (for CI integration)", "json")),
            json.loads(audit.format_json(self._example())),
        )

    def test_the_finding_table_names_exactly_the_fields_a_finding_has(self) -> None:
        text = self.REFERENCE.read_text(encoding="utf-8")
        section = markdown_section(text, "## Finding Structure")
        assert section is not None
        documented = [line.split("|")[1].strip().strip("`") for line in section.splitlines() if line.startswith("| `")]
        self.assertEqual(["severity", "check", "path", "line", "message"], documented)
        self.assertEqual(documented, [field.name for field in dataclasses.fields(audit.Finding)])


class AuditPolicyReferenceTests(unittest.TestCase):
    """references/audit-policy.md names, in its check headings, every check a finding can carry."""

    CHECKS = frozenset(
        {
            "inventory",
            "authority",
            "vocabulary",
            "scope",
            "parity",
            "orphan",
            "mcp",
            "layering",
            "trust-boundary",
            "runtime",
            "copilot-config",
            "copilot-skill",
            "copilot-agent",
            "collision",
            "provenance",
            "runtime-role",
            "behavioral",
            "ownership",
            "claude-settings",
            "claude-hook",
            "claude-memory",
            "agent-skill",
            "claude-skill",
            "claude-agent",
            "codex-skill",
            "codex-config",
            "codex-hook",
            "copilot-hook",
            "codex-agent",
            "codex-rule",
            "limitation",
        }
    )

    def test_the_check_headings_name_every_check_the_engine_reports(self) -> None:
        reference = Path(audit.__file__).resolve().parent.parent / "references/audit-policy.md"
        numbered = (
            re.fullmatch(r"\d+\. .*\((.*)\)", heading["text"])
            for _, heading in document_headings(LINE_BREAK.split(reference.read_text(encoding="utf-8")))
            if heading["marks"] == "###"
        )
        headings = [match.group(1) for match in numbered if match]
        documented = {name for heading in headings for name in re.findall(r"`([a-z-]+)`", heading)}
        self.assertEqual(self.CHECKS, documented)
        tree = ast.parse(Path(audit.__file__).read_text(encoding="utf-8"))
        reported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Finding":
                check = node.args[1] if len(node.args) > 1 else next(k.value for k in node.keywords if k.arg == "check")
                if not isinstance(check, ast.Constant):
                    self.fail(f"a check named by an expression the reference cannot list: {ast.unparse(node)}")
                reported.add(check.value)
        self.assertEqual(self.CHECKS, reported)


class ReportFormatTests(unittest.TestCase):
    def test_the_markdown_table_carries_each_findings_line(self) -> None:
        result = audit.AuditResult(
            repository="example",
            authority="conforming",
            findings=[
                audit.Finding("ERROR", "copilot-config", "a/SKILL.md", 4, "Bad entry"),
                audit.Finding("ERROR", "copilot-config", "a/SKILL.md", 5, "Bad entry"),
                audit.Finding("INFO", "scope", message="No scope"),
            ],
        )
        rows = [line for line in audit.format_markdown(result).splitlines() if line.startswith("| ")]
        self.assertEqual(
            [
                "| Severity | Check | Path | Line | Message |",
                "| ERROR | copilot-config | a&#47;SKILL&#46;md | 4 | Bad entry |",
                "| ERROR | copilot-config | a&#47;SKILL&#46;md | 5 | Bad entry |",
                "| INFO | scope |  |  | No scope |",
            ],
            rows,
        )

    def test_the_relay_prints_the_relayed_findings_as_plain_lines(self) -> None:
        result = audit.AuditResult(
            repository="my\nrepo",
            authority="conforming",
            scope_status="file-derived",
            findings=[
                audit.Finding("INFO", "inventory", "CLAUDE.md", message="Found CLAUDE.md"),
                audit.Finding("INFO", "limitation", ".github/instructions", message="Not checked"),
                audit.Finding("WARNING", "mcp", message="Cannot validate statically"),
                audit.Finding("ERROR", "mcp", "a|b c.json", 3, "Server 'a|b\nc': bad\u2028more"),
            ],
        )
        self.assertEqual(
            "REPOSITORY\tmy repo\n"
            "AUTHORITY\tconforming\n"
            "SCOPE\tfile-derived\n"
            "RESULT ERRORS\n"
            "SUMMARY ERROR 1\n"
            "SUMMARY WARNING 1\n"
            "SUMMARY INFO 2\n"
            "SUMMARY INFO inventory 1\n"
            "SUMMARY INFO limitation 1\n"
            # A path holding punctuation and a message holding line breaks, each as plain text on its one line.
            "FINDING\tERROR\tmcp\ta|b c.json\t3\tServer 'a|b c': bad more\n"
            "FINDING\tWARNING\tmcp\t\t\tCannot validate statically\n"
            "FINDING\tINFO\tlimitation\t.github/instructions\t\tNot checked\n",
            audit.format_relay(result),
        )

    def test_a_relayed_finding_whose_path_a_line_cannot_print_as_it_is_says_so(self) -> None:
        # The skill reads the file a layering finding names by its printed path, which would name another file.
        message = "Nested AGENTS.md adds instructions"
        printable = "docs/caf\u00e9/AGENTS.md"
        unprintable = ["src/zero\u200dwidth/AGENTS.md", "src/two  spaces/AGENTS.md", "src/hangul\u3164/AGENTS.md"]
        result = audit.AuditResult(
            repository="r",
            authority="conforming",
            scope_status="no-declared-scope",
            findings=[
                audit.Finding("WARNING", "layering", path, message=message) for path in [printable, *unprintable]
            ],
        )
        self.assertEqual(
            [f"FINDING\tWARNING\tlayering\t{printable}\t\t{message}"]
            + [
                f"FINDING\tWARNING\tlayering\t{flat_text.flat_text(path)}\t\t{message} — its path holds a character "
                "a line shows only as a space or an escape, or ends in whitespace a line drops, so the path printed "
                "names another file"
                for path in sorted(unprintable)
            ],
            [line for line in audit.format_relay(result).splitlines() if line.startswith("FINDING")],
        )
        self.assertEqual(
            [message] * 4, [finding["message"] for finding in json.loads(audit.format_json(result))["findings"]]
        )

    def test_the_relay_names_the_layering_findings_and_counts_the_other_info_ones(self) -> None:
        result = audit.AuditResult(
            repository="r",
            authority="conforming",
            scope_status="no-declared-scope",
            findings=[
                audit.Finding("INFO", "inventory", "CLAUDE.md", message="Found CLAUDE.md"),
                audit.Finding("INFO", "layering", message="Copilot CLI/app: effective sources: CLAUDE.md"),
            ],
        )
        self.assertEqual(
            ["FINDING\tINFO\tlayering\t\t\tCopilot CLI/app: effective sources: CLAUDE.md"],
            [line for line in audit.format_relay(result).splitlines() if line.startswith("FINDING")],
        )

    def test_the_relay_of_a_clean_audit_has_no_finding_lines(self) -> None:
        result = audit.AuditResult(repository="r", authority="conforming", scope_status="no-declared-scope")
        self.assertEqual(
            [
                "REPOSITORY\tr",
                "AUTHORITY\tconforming",
                "SCOPE\tno-declared-scope",
                "RESULT COMPLIANT",
                "SUMMARY ERROR 0",
                "SUMMARY WARNING 0",
                "SUMMARY INFO 0",
            ],
            audit.format_relay(result).splitlines(),
        )

    def test_json_findings_carry_no_detail(self) -> None:
        data = json.loads(audit.format_json(audit.AuditResult(findings=[audit.Finding("INFO", "scope")])))
        self.assertEqual({"severity", "check", "path", "line", "message"}, set(data["findings"][0]))


UNPRINTABLE_REASON = (
    "its path holds a character a line shows only as a space or an escape, or ends in whitespace a line drops, so the "
    "path printed names another file"
)


class ReviewLinesTests(unittest.TestCase):
    """The files step 2 reads: the relay's REVIEW lines and --json's review array name each source a surface's
    effective-sources layering finding counts that the engine would read itself, and an UNREVIEWED line each one it
    would not, with the reason."""

    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "repo"
        (self.root / ".git").mkdir(parents=True)
        self.outside = Path(self.temp.name) / "outside"
        self.outside.mkdir()

    def review_lines(self) -> tuple[list[str], list[str]]:
        """The relay's lines, and its REVIEW and UNREVIEWED lines."""
        lines = audit.format_relay(audit.audit(self.root)).splitlines()
        return lines, [line for line in lines if line.startswith(("REVIEW\t", "UNREVIEWED\t"))]

    def test_a_conforming_repository_lists_the_sources_its_manifests_surfaces_read(self) -> None:
        # A conforming repository takes its scope from the manifest, through the scheme's own checks, so the files
        # step 2 reads are listed there too, for the Copilot CLI surface the manifest declares.
        _write_fixture(
            self.root,
            {
                "CLAUDE.md": AGENTS_TEXT,
                ".github/copilot-instructions.md": AGENTS_TEXT,
                MANIFEST_PATH: _manifest(surfaces=["copilot_cli"]),
            },
        )
        result = audit.audit(self.root)
        self.assertEqual("conforming", result.authority)
        _, review = self.review_lines()
        self.assertEqual(["REVIEW\t.github/copilot-instructions.md", "REVIEW\tCLAUDE.md"], review)
        self.assertEqual(
            [
                {"path": ".github/copilot-instructions.md", "unreviewed": None},
                {"path": "CLAUDE.md", "unreviewed": None},
            ],
            json.loads(audit.format_json(result))["review"],
        )

    def test_each_effective_source_gets_a_review_line_after_the_findings_and_the_json_carries_the_same(self) -> None:
        _write_fixture(
            self.root,
            {
                "CLAUDE.md": AGENTS_TEXT,
                "AGENTS.md": AGENTS_TEXT,
                "GEMINI.md": AGENTS_TEXT,
                ".github/copilot-instructions.md": AGENTS_TEXT,
                ".github/instructions/a.instructions.md": AGENTS_TEXT,
                ".github/instructions/sub/b.instructions.md": AGENTS_TEXT,
                ".github/instructions/notes.md": AGENTS_TEXT,
                ".claude/rules/style.md": AGENTS_TEXT,
            },
        )
        lines, review = self.review_lines()
        expected = [
            ".claude/rules/style.md",
            ".github/copilot-instructions.md",
            ".github/instructions/a.instructions.md",
            ".github/instructions/sub/b.instructions.md",
            "AGENTS.md",
            "CLAUDE.md",
            "GEMINI.md",
        ]
        self.assertEqual([f"REVIEW\t{name}" for name in expected], review)
        last_finding = max(index for index, line in enumerate(lines) if line.startswith("FINDING"))
        self.assertEqual(lines[last_finding + 1 :], review)
        data = json.loads(audit.format_json(audit.audit(self.root)))
        self.assertEqual([{"path": name, "unreviewed": None} for name in expected], data["review"])

    def review_paths(self, files: dict[str, str | bytes]) -> list[str]:
        """The REVIEW lines' paths for a fresh repository holding `files`, checked against the --json review array."""
        shutil.rmtree(self.root)
        (self.root / ".git").mkdir(parents=True)
        _write_fixture(self.root, files)
        _, review = self.review_lines()
        paths = [line.removeprefix("REVIEW\t") for line in review]
        listed = json.loads(audit.format_json(audit.audit(self.root)))["review"]
        self.assertEqual([{"path": path, "unreviewed": None} for path in paths], listed)
        return paths

    def test_codex_lists_the_root_file_it_chooses_and_the_claude_md_a_redirect_names(self) -> None:
        # Before, only Copilot CLI/app's and code review's sources were listed, so a repository Codex alone reads had
        # no REVIEW line, though its layering finding names the root file Codex loads, which step 2 read before.
        cases: list[tuple[dict[str, str | bytes], list[str]]] = [
            ({"AGENTS.md": AGENTS_TEXT}, ["AGENTS.md"]),
            # Claude Code reads CLAUDE.md here, never AGENTS.md, so AGENTS.md is listed only where Codex chooses it.
            (
                {"AGENTS.override.md": AGENTS_TEXT, "AGENTS.md": AGENTS_TEXT, "CLAUDE.md": AGENTS_TEXT},
                ["AGENTS.override.md", "CLAUDE.md"],
            ),
            ({"AGENTS.md": " \n", "CLAUDE.md": AGENTS_TEXT}, ["CLAUDE.md"]),
            ({"AGENTS.md": REDIRECTING_AGENTS, "CLAUDE.md": AGENTS_TEXT}, ["AGENTS.md", "CLAUDE.md"]),
            ({"AGENTS.md": REDIRECTING_AGENTS, ".claude/CLAUDE.md": AGENTS_TEXT}, [".claude/CLAUDE.md", "AGENTS.md"]),
        ]
        for files, expected in cases:
            with self.subTest(files=sorted(files)):
                self.assertEqual(expected, self.review_paths(files))

    def test_claude_code_lists_each_memory_file_it_loads_and_agents_md_only_in_their_place(self) -> None:
        # Before, no Claude Code source was listed, so a repository Claude Code alone reads had no REVIEW line. The
        # memory page reads CLAUDE.md, .claude/CLAUDE.md, CLAUDE.local.md, and the rules below .claude/rules, and
        # AGENTS.md only where none of the three files is there (provenance.json's claude-agents-md passage).
        memory: dict[str, str | bytes] = {
            "CLAUDE.md": AGENTS_TEXT,
            ".claude/CLAUDE.md": AGENTS_TEXT,
            "CLAUDE.local.md": AGENTS_TEXT,
            ".claude/rules/a/style.md": AGENTS_TEXT,
        }
        self.assertEqual(
            [".claude/CLAUDE.md", ".claude/rules/a/style.md", "CLAUDE.local.md", "CLAUDE.md"], self.review_paths(memory)
        )
        # Codex chooses AGENTS.override.md, so AGENTS.md is listed only where Claude Code reads it.
        override: dict[str, str | bytes] = {"AGENTS.override.md": AGENTS_TEXT, "AGENTS.md": AGENTS_TEXT}
        self.assertEqual(["AGENTS.md", "AGENTS.override.md"], self.review_paths(override))
        self.assertEqual(
            [".claude/CLAUDE.md", "AGENTS.override.md"],
            self.review_paths({**override, ".claude/CLAUDE.md": AGENTS_TEXT}),
        )

    def test_code_review_lists_its_sources_and_a_redirecting_agents_md_through_its_claude_md(self) -> None:
        files: dict[str, str | bytes] = {
            "CLAUDE.md": AGENTS_TEXT,
            "AGENTS.md": AGENTS_TEXT,
            "GEMINI.md": AGENTS_TEXT,
            "REVIEW.md": AGENTS_TEXT,
            ".github/copilot-instructions.md": AGENTS_TEXT,
            ".github/instructions/a.instructions.md": AGENTS_TEXT,
            ".claude/rules/style.md": AGENTS_TEXT,
            MANIFEST_PATH: _manifest(surfaces=["code_review"]),
        }
        sources = [
            ".github/copilot-instructions.md",
            ".github/instructions/a.instructions.md",
            "AGENTS.md",
            "CLAUDE.md",
            "GEMINI.md",
            "REVIEW.md",
        ]
        self.assertEqual(sources, self.review_paths(files))
        self.assertEqual(
            [source for source in sources if source != "AGENTS.md"],
            self.review_paths({**files, "AGENTS.md": REDIRECTING_AGENTS}),
        )

    def test_each_other_surface_a_manifest_declares_lists_the_sources_its_layering_check_reads(self) -> None:
        files: dict[str, str | bytes] = {
            "CLAUDE.md": AGENTS_TEXT,
            "AGENTS.md": AGENTS_TEXT,
            "GEMINI.md": AGENTS_TEXT,
            ".github/copilot-instructions.md": AGENTS_TEXT,
            ".github/instructions/a.instructions.md": AGENTS_TEXT,
        }
        files[".claude/rules/style.md"] = AGENTS_TEXT
        # Check 7's table in audit-policy.md: VS Code reads every one of these but GEMINI.md, as its settings allow.
        every = [
            ".claude/rules/style.md",
            ".github/copilot-instructions.md",
            ".github/instructions/a.instructions.md",
            "AGENTS.md",
            "CLAUDE.md",
        ]
        for surface, expected in (
            # The cloud agent selects the nearest AGENTS.md, else CLAUDE.md, else GEMINI.md, beside Copilot's own files.
            (
                "cloud_agent",
                [".github/copilot-instructions.md", ".github/instructions/a.instructions.md", "AGENTS.md"],
            ),
            # JetBrains reads Copilot's own files, never CLAUDE.md or AGENTS.md.
            ("jetbrains", [".github/copilot-instructions.md", ".github/instructions/a.instructions.md"]),
            ("vscode", every),
        ):
            with self.subTest(surface=surface):
                self.assertEqual(expected, self.review_paths({**files, MANIFEST_PATH: _manifest(surfaces=[surface])}))
        # The cloud agent's selection, read through review_files for its scope alone, since a manifest needs a root
        # CLAUDE.md to be the repository's scope and a file scope holding the cloud agent holds Copilot CLI too.
        cloud_cases: list[tuple[dict[str, str | bytes], list[str]]] = [
            # A redirecting AGENTS.md is selected with the CLAUDE.md it names.
            ({"AGENTS.md": REDIRECTING_AGENTS, "CLAUDE.md": AGENTS_TEXT}, ["AGENTS.md", "CLAUDE.md"]),
            ({"CLAUDE.md": AGENTS_TEXT, "GEMINI.md": AGENTS_TEXT}, ["CLAUDE.md"]),
            # Without a root AGENTS.md or CLAUDE.md, GEMINI.md; the cloud agent never reads .claude/CLAUDE.md.
            ({".claude/CLAUDE.md": AGENTS_TEXT, "GEMINI.md": AGENTS_TEXT}, ["GEMINI.md"]),
            ({".github/copilot-instructions.md": AGENTS_TEXT}, [".github/copilot-instructions.md"]),
            # Copilot's own files are read beside the file it selects, not in its place.
            (
                {"CLAUDE.md": AGENTS_TEXT, ".github/copilot-instructions.md": AGENTS_TEXT},
                [".github/copilot-instructions.md", "CLAUDE.md"],
            ),
        ]
        for selected, expected in cloud_cases:
            with self.subTest(selected=sorted(selected)):
                shutil.rmtree(self.root)
                (self.root / ".git").mkdir(parents=True)
                _write_fixture(self.root, selected)
                self.assertEqual(
                    [audit.ReviewFile(path) for path in expected],
                    audit.review_files(self.root, {"surfaces": ["cloud_agent"]}),
                )

    def test_a_source_behind_a_link_out_is_unreviewed_and_still_an_effective_source(self) -> None:
        (self.outside / "CLAUDE.md").write_text(AGENTS_TEXT, encoding="utf-8")
        _link_directory(self.outside, self.root / ".claude")
        _write_fixture(self.root, {".github/copilot-instructions.md": AGENTS_TEXT})
        lines, review = self.review_lines()
        reason = "it lies behind .claude, a link that leads out of the repository, which the audit does not follow"
        self.assertEqual(
            ["UNREVIEWED\t.claude/CLAUDE.md\t" + reason, "REVIEW\t.github/copilot-instructions.md"], review
        )
        self.assertIn(
            "FINDING\tINFO\tlayering\t\t\tCopilot CLI/app: effective sources: .claude/CLAUDE.md, "
            ".github/copilot-instructions.md",
            lines,
        )
        self.assertEqual(
            {"path": ".claude/CLAUDE.md", "unreviewed": reason},
            json.loads(audit.format_json(audit.audit(self.root)))["review"][0],
        )

    def test_a_path_instruction_behind_a_link_out_or_in_a_nested_checkout_is_never_listed(self) -> None:
        (self.outside / "b.instructions.md").write_text(AGENTS_TEXT, encoding="utf-8")
        _link_directory(self.outside, self.root / ".github/instructions/shared")
        _write_fixture(
            self.root,
            {
                ".github/copilot-instructions.md": AGENTS_TEXT,
                ".github/instructions/a.instructions.md": AGENTS_TEXT,
                ".github/instructions/vendor/c.instructions.md": AGENTS_TEXT,
            },
        )
        (self.root / ".github/instructions/vendor/.git").mkdir()
        _, review = self.review_lines()
        self.assertEqual(
            ["REVIEW\t.github/copilot-instructions.md", "REVIEW\t.github/instructions/a.instructions.md"], review
        )

    @unittest.skipIf(sys.platform == "win32", "a FIFO needs os.mkfifo")
    def test_a_source_the_engine_cannot_read_is_unreviewed_with_why(self) -> None:
        # Codex's choice and Claude Code's list name a file by its presence, so a pipe in AGENTS.md's place or a
        # CLAUDE.md past the reader's bound was listed as REVIEW, though the engine's own read refuses both.
        _write_fixture(self.root, {"CLAUDE.md": "12345678", ".codex/hooks.json": "{}"})
        os.mkfifo(self.root / "AGENTS.md")  # type: ignore[attr-defined, unused-ignore]  # POSIX only: Windows has no os.mkfifo
        with mock.patch.object(dotnet_solution, "READ_LIMIT_BYTES", 4):
            _, review = self.review_lines()
            listed = json.loads(audit.format_json(audit.audit(self.root)))["review"]
        self.assertEqual(
            ["UNREVIEWED\tAGENTS.md", "UNREVIEWED\tCLAUDE.md"], [line.rsplit("\t", 1)[0] for line in review]
        )
        for line, entry in zip(review, listed, strict=True):
            with self.subTest(path=entry["path"]):
                self.assertTrue(entry["unreviewed"].startswith("it cannot be read: "), entry)
                self.assertEqual(line, f"UNREVIEWED\t{entry['path']}\t{entry['unreviewed']}")
        self.assertIn("not a regular file", listed[0]["unreviewed"])
        self.assertIn("larger than the reader's bound", listed[1]["unreviewed"])

    def test_a_source_that_cannot_be_examined_is_unreviewed_with_the_error(self) -> None:
        # A step on the path whose kind cannot be examined is neither a link that leads out nor a file step 2 may open.
        _write_fixture(self.root, {"CLAUDE.md": AGENTS_TEXT, ".github/copilot-instructions.md": AGENTS_TEXT})
        error = PermissionError(errno.EACCES, "injected: the step cannot be examined")
        refuse = audit._refuse_outside_link

        def failing(root: Path, path: Path) -> None:
            if path.name == "CLAUDE.md":
                raise error
            refuse(root, path)

        with mock.patch.object(audit, "_refuse_outside_link", side_effect=failing):
            _, review = self.review_lines()
            listed = json.loads(audit.format_json(audit.audit(self.root)))["review"]
        reason = f"it cannot be examined: {error}"
        self.assertEqual(["REVIEW\t.github/copilot-instructions.md", f"UNREVIEWED\tCLAUDE.md\t{reason}"], review)
        self.assertEqual(
            [
                {"path": ".github/copilot-instructions.md", "unreviewed": None},
                {"path": "CLAUDE.md", "unreviewed": reason},
            ],
            listed,
        )

    def test_a_source_whose_path_a_line_cannot_print_as_it_is_is_unreviewed(self) -> None:
        name = ".github/instructions/zero\u200dwidth.instructions.md"
        _write_fixture(self.root, {".github/copilot-instructions.md": AGENTS_TEXT, name: AGENTS_TEXT})
        _, review = self.review_lines()
        self.assertEqual(
            [
                "REVIEW\t.github/copilot-instructions.md",
                f"UNREVIEWED\t{flat_text.flat_text(name)}\t{UNPRINTABLE_REASON}",
            ],
            review,
        )
        self.assertEqual(
            {"path": name, "unreviewed": UNPRINTABLE_REASON},
            json.loads(audit.format_json(audit.audit(self.root)))["review"][1],
        )


class RootNameTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "named repo"
        (self.root / ".git").mkdir(parents=True)
        _setup_conforming_repo(self.root)
        self.cwd = Path.cwd()
        os.chdir(self.root)

    @override
    def tearDown(self) -> None:
        os.chdir(self.cwd)
        self.temp.cleanup()

    def test_a_relative_root_reports_and_checks_the_directorys_own_name(self) -> None:
        output = io.StringIO()
        with (
            contextlib.redirect_stdout(output),
            mock.patch.object(sys, "argv", ["audit_ai_config.py", "--root", ".", "--json"]),
        ):
            code = audit.main()
        data = json.loads(output.getvalue())
        self.assertEqual("named repo", data["repository"])
        # The generated AGENTS.md names the repository, so an empty name would be a parity ERROR.
        self.assertEqual((0, []), (code, [f for f in data["findings"] if f["severity"] == "ERROR"]))


class UnreadableConfigurationTests(unittest.TestCase):
    """An undecodable or invalid file is a finding, never a traceback."""

    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        _setup_conforming_repo(self.root)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def _errors(self, rel: str) -> list[tuple[str, str]]:
        return [
            (f.check, f.message) for f in audit.audit(self.root).findings if f.path == rel and f.severity == "ERROR"
        ]

    def test_an_undecodable_skill_or_agent_is_an_error(self) -> None:
        for rel, check in (
            (".github/skills/demo/SKILL.md", "copilot-config"),
            (".github/agents/reviewer.md", "copilot-config"),
            (".claude/agents/reviewer.md", "claude-agent"),
        ):
            with self.subTest(rel=rel):
                path = self.root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(UNDECODABLE)
                errors = self._errors(rel)
                self.assertIn(check, [check for check, _ in errors])
                self.assertTrue(any(message.startswith("Could not read:") for _, message in errors), errors)
                path.unlink()

    def test_an_undecodable_manifest_owned_projection_is_an_error(self) -> None:
        manifest = json.loads((self.root / ".github/ai-config-manifest.json").read_text(encoding="utf-8"))
        manifest["artifacts"].append({"path": ".github/skills/demo/SKILL.md"})
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        (self.root / ".github/skills/demo").mkdir(parents=True)
        (self.root / ".github/skills/demo/SKILL.md").write_bytes(UNDECODABLE)
        errors = self._errors(".github/skills/demo/SKILL.md")
        self.assertIn(("parity", f"Generated artifact exists but could not be read: {DECODED}"), errors)

    def test_an_undecodable_codex_config_is_invalid_toml(self) -> None:
        (self.root / ".codex").mkdir()
        (self.root / ".codex/config.toml").write_bytes(UNDECODABLE)
        errors = self._errors(".codex/config.toml")
        self.assertEqual(["mcp"], [check for check, _ in errors])
        self.assertTrue(errors[0][1].startswith("Invalid TOML:"), errors)

    def test_a_directory_in_a_configuration_file_place_is_an_error_never_no_file(self) -> None:
        for rel, check, message in (
            (".mcp.json", "mcp", "Could not read or parse:"),
            (".claude/settings.json", "claude-settings", "Could not read or parse:"),
            (".codex/config.toml", "mcp", "Error reading config:"),
            (".codex/hooks.json", "codex-hook", "Could not read or parse:"),
            (".github/copilot/settings.json", "copilot-hook", "Could not read:"),
        ):
            with self.subTest(rel=rel):
                (self.root / rel).mkdir(parents=True)
                errors = self._errors(rel)
                self.assertEqual([check], [check for check, _ in errors])
                self.assertTrue(errors[0][1].startswith(message), errors)
                self.assertIn("not a file", errors[0][1])
                (self.root / rel).rmdir()

    def test_a_directory_in_a_configuration_file_place_is_its_reading_checks_error_outside_the_scheme_too(
        self,
    ) -> None:
        # A manifest naming AGENTS.md as the canonical source is an alternative authority, which selects none of the
        # generator scheme's checks but leaves every check that reads these files to run, so the reading check's
        # ERROR is the one report of the file, as in a conforming repository.
        manifest = self.root / ".github/ai-config-manifest.json"
        manifest.write_text(json.dumps({"generatedBy": "gen.py", "canonicalSource": "AGENTS.md"}), encoding="utf-8")
        for rel, check in (
            (".mcp.json", "mcp"),
            (".claude/settings.json", "claude-settings"),
            (".codex/config.toml", "mcp"),
            (".codex/hooks.json", "codex-hook"),
            (".github/copilot/settings.json", "copilot-hook"),
        ):
            with self.subTest(rel=rel):
                (self.root / rel).mkdir(parents=True)
                result = audit.audit(self.root)
                errors = [(f.check, f.message) for f in result.findings if f.path == rel and f.severity == "ERROR"]
                self.assertEqual(("alternative", "ERRORS"), (result.authority, result.result))
                self.assertEqual([check], [check for check, _ in errors])
                self.assertIn("not a file", errors[0][1])
                (self.root / rel).rmdir()

    def test_only_the_reading_checks_error_takes_the_place_of_the_inventorys(self) -> None:
        unread = audit.Finding("ERROR", "inventory", ".mcp.json", message=f"{UNREAD} not a file")
        warning = audit.Finding("WARNING", "mcp", ".mcp.json", message="Server 'x': no command")
        self.assertEqual([unread, warning], audit._left_to_reading_check([unread, warning]))

    def test_a_configuration_file_its_check_cannot_parse_is_still_found_by_the_inventory(self) -> None:
        (self.root / ".mcp.json").write_text("{", encoding="utf-8")
        rows = [(f.severity, f.check) for f in audit.audit(self.root).findings if f.path == ".mcp.json"]
        self.assertEqual([("INFO", "inventory"), ("ERROR", "mcp")], rows)

    def test_an_undecodable_file_the_length_checks_read_is_an_inventory_error(self) -> None:
        # CLAUDE.local.md is the memory check's, GEMINI.md and REVIEW.md the code-review length check's: one they
        # could not read would otherwise pass as a file within its length.
        for rel in ("CLAUDE.local.md", "GEMINI.md", "REVIEW.md"):
            with self.subTest(rel=rel):
                (self.root / rel).write_bytes(UNDECODABLE + b"\nline" * 1001)
                errors = self._errors(rel)
                self.assertEqual(["inventory"], [check for check, _ in errors])
                self.assertTrue(
                    errors[0][1].startswith("Could not read, so the checks that read it did not run:"), errors
                )
                (self.root / rel).unlink()

    def test_a_directory_in_the_manifest_place_is_a_malformed_manifest_never_none(self) -> None:
        manifest = self.root / ".github/ai-config-manifest.json"
        manifest.unlink()
        manifest.mkdir()
        [finding] = audit._manifest_signal(self.root)[2]
        self.assertEqual("WARNING", finding.severity)
        self.assertRegex(finding.message, "^Manifest exists but is malformed: .*not a file")

    def test_a_manifest_that_cannot_be_read_is_named_by_its_error_on_one_line_or_by_its_kind(self) -> None:
        for error, reason in (
            (OSError(5, "Input/output error\n  at the second line"), "[Errno 5] Input/output error at the second line"),
            (OSError(), "OSError"),
            (ValueError("Expecting value:\r\n line 1"), "Expecting value: line 1"),
        ):
            with self.subTest(error=error), mock.patch.object(audit, "read_text", side_effect=error):
                self.assertEqual(
                    [("WARNING", f"Manifest exists but is malformed: {reason}")],
                    [(finding.severity, finding.message) for finding in audit._manifest_signal(self.root)[2]],
                )

    def test_a_generator_with_a_null_byte_is_unreadable_scope(self) -> None:
        (self.root / ".github/scripts").mkdir(parents=True)
        (self.root / ".github/scripts/ai_config.py").write_text("CLAUDE.md\0\n", encoding="utf-8")
        self.assertEqual((None, "generator-scope-unreadable"), audit.derive_generator_scope(self.root))


class RepositoryWalkTests(unittest.TestCase):
    """Walks for nested files skip version-control and dependency directories."""

    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        _setup_conforming_repo(self.root)
        manifest = json.loads((self.root / ".github/ai-config-manifest.json").read_text(encoding="utf-8"))
        manifest["surfaces"] = ["copilot_cli", "cloud_agent"]
        (self.root / ".github/ai-config-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_nested_files_below_skipped_directories_are_not_reported(self) -> None:
        for directory in ("src", *sorted(SKIPPED_FOLDERS), "src/node_modules/pkg", "lib/.venv", "vendor/clone"):
            for name in ("AGENTS.md", "AGENTS.override.md", ".mcp.json"):
                path = self.root / directory / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("{}\n" if name == ".mcp.json" else "# Nested\n", encoding="utf-8")
        # A clone, submodule, or worktree inside the repository is another repository's, marked by its .git.
        (self.root / "vendor/clone/.git").write_text("gitdir: ../../.git/modules/clone\n", encoding="utf-8")
        reported = {f.path for f in audit.audit(self.root).findings if f.path and "/" in f.path}
        self.assertEqual(
            {"src/AGENTS.md", "src/AGENTS.override.md", "src/.mcp.json"},
            {path for path in reported if path.rsplit("/", 1)[-1] in ("AGENTS.md", "AGENTS.override.md", ".mcp.json")},
        )

    def _not_audited(self, result: audit.AuditResult) -> list[tuple[str, str, str | None]]:
        return sorted(
            (f.severity, f.check, f.path) for f in result.findings if f.message.startswith(audit.SKIPPED_FOLDER)
        )

    def test_a_nested_checkout_in_a_configuration_folder_is_named_as_not_audited(self) -> None:
        checkouts = (
            ".github/agents/shared",
            ".claude/agents/team/shared",
            ".claude/rules/shared",
            ".github/instructions/shared",
            ".claude/skills/shared",
        )
        _write_fixture(
            self.root,
            {
                ".github/agents/shared/x.agent.md": "---\nname: x\n---\n",
                ".claude/agents/team/shared/y.md": "---\nname: y\n---\n",
                ".claude/rules/shared/rule.md": "A rule.\n",
                ".github/instructions/shared/a.instructions.md": "---\napplyTo: '**'\n---\nA.\n",
                ".claude/skills/shared/SKILL.md": "---\nname: shared\ndescription: Shared.\n---\n",
                # A nested checkout below the root is another repository's, which the repository walk skips silently.
                "vendor/clone/AGENTS.md": "# Nested\n",
            },
        )
        for checkout in (*checkouts, "vendor/clone"):
            (self.root / checkout / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
        result = audit.audit(self.root)
        self.assertEqual(sorted(("WARNING", "inventory", path) for path in checkouts), self._not_audited(result))
        message = next(f.message for f in result.findings if f.path == ".github/agents/shared")
        self.assertEqual(f"{audit.SKIPPED_FOLDER}{folder_walk.NESTED_CHECKOUT_REASON}", message)
        # Nothing behind a checkout is listed or validated as the repository's own.
        for finding in result.findings:
            self.assertNotIn("x.agent.md", finding.message, finding)
            self.assertFalse((finding.path or "").startswith(tuple(f"{path}/" for path in checkouts)), finding)

    def test_a_link_back_into_an_agents_folder_is_named_as_not_audited(self) -> None:
        _write_fixture(self.root, {".claude/agents/team/reviewer.md": "---\nname: r\ndescription: R.\n---\n"})
        _link_directory(self.root / ".claude/agents", self.root / ".claude/agents/team/back")
        result = audit.audit(self.root)
        self.assertEqual([("WARNING", "inventory", ".claude/agents/team/back")], self._not_audited(result))
        message = next(f.message for f in result.findings if f.path == ".claude/agents/team/back")
        self.assertEqual(f"{audit.SKIPPED_FOLDER}{folder_walk.LOOP_REASON}", message)

    def test_the_skipped_directories_are_version_control_dependency_and_build_directories(self) -> None:
        self.assertEqual(
            {
                ".git",
                ".hg",
                ".svn",
                "node_modules",
                ".venv",
                "venv",
                "__pycache__",
                ".tox",
                ".nox",
                "bin",
                "obj",
                ".vs",
            },
            SKIPPED_FOLDERS,
        )


class ScopeWithoutAValidManifestTests(unittest.TestCase):
    """A derived generator scope is compared with a valid manifest only; a missing or invalid one is one finding."""

    GENERATOR = "SOURCE = 'CLAUDE.md'\nTARGET_RUNTIMES = ['claude']\nTARGET_SURFACES = []\nTARGET_FEATURES = []\n"

    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        _write_fixture(self.root, {"CLAUDE.md": MAINTAINED_CLAUDE, ".github/scripts/ai_config.py": self.GENERATOR})

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def _scope(self) -> tuple[str, list[tuple[str, str | None, str]]]:
        result = audit.audit(self.root)
        self.assertEqual("conforming", result.authority)
        _assert_scope_status(self, result, "independently-derived")
        return result.scope_status, [(f.severity, f.path, f.message) for f in result.findings if f.check == "scope"]

    def test_a_missing_manifest_is_one_scope_error(self) -> None:
        self.assertEqual(
            (
                "independently-derived",
                [("ERROR", MANIFEST_PATH, "Manifest is missing, so the derived generator scope was not compared")],
            ),
            self._scope(),
        )

    def test_a_malformed_ignored_or_schema_invalid_manifest_is_one_scope_error(self) -> None:
        for name, content in (
            ("malformed", "{bad"),
            ("not generated", json.dumps({"runtimes": ["claude"]})),
            ("schema invalid", _manifest(runtimes=None)),
        ):
            with self.subTest(name=name):
                _write_fixture(self.root, {MANIFEST_PATH: content})
                self.assertEqual(
                    (
                        "independently-derived",
                        [
                            (
                                "ERROR",
                                MANIFEST_PATH,
                                "Manifest is not a valid ai_config.py manifest, so the derived generator scope "
                                "was not compared",
                            )
                        ],
                    ),
                    self._scope(),
                )

    def test_a_valid_manifest_is_still_compared_field_by_field(self) -> None:
        _write_fixture(self.root, {MANIFEST_PATH: _manifest(runtimes=["claude"], surfaces=["copilot_cli"])})
        self.assertEqual(
            (
                "independently-derived",
                [("ERROR", MANIFEST_PATH, "Manifest surfaces differs from independently derived generator scope")],
            ),
            self._scope(),
        )


# A repository in this source's own layout: a CLAUDE.md, an AGENTS.md that redirects to it, and no manifest.
FILE_SCOPE_REPOSITORY: dict[str, str | bytes] = {
    "CLAUDE.md": MAINTAINED_CLAUDE,
    "AGENTS.md": "Before working here, read `CLAUDE.md` and apply it as the authoritative instructions.\n",
    "deployer/AGENTS.md": PLAIN_AGENTS,
    ".github/pull_request_template.md": "## Summary\n",
}


class FileDerivedScopeTests(unittest.TestCase):
    """Without a manifest or a generator, the layering checks cover what the repository's files show it serves."""

    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def _audit(self, files: dict[str, str | bytes]) -> audit.AuditResult:
        _write_fixture(self.root, files)
        result = audit.audit(self.root)
        self.assertEqual("conforming", result.authority)
        return result

    def test_a_repository_without_a_manifest_gets_the_layering_its_files_show(self) -> None:
        result = self._audit(FILE_SCOPE_REPOSITORY)
        _assert_scope_status(self, result, "file-derived")
        self.assertEqual(
            [
                (
                    "INFO",
                    None,
                    "No AI-config manifest or recognized generator declares target runtimes or surfaces; the layering "
                    "checks cover what the repository's files show it serves: runtimes claude, codex; surfaces "
                    "copilot_cli, code_review",
                )
            ],
            [(f.severity, f.path, f.message) for f in result.findings if f.check == "scope"],
        )
        self.assertEqual(
            [
                ("INFO", None, "Codex: AGENTS.md adapter redirects to CLAUDE.md"),
                (
                    "WARNING",
                    "deployer/AGENTS.md",
                    "Nested AGENTS.md adds instructions alongside the root adapter in this subtree — review for "
                    "conflicting or redundant guidance",
                ),
                ("INFO", None, "Copilot CLI/app: effective sources: CLAUDE.md, AGENTS.md"),
                ("INFO", None, "Code review: effective sources: CLAUDE.md"),
            ],
            [
                (f.severity, f.path, f.message)
                for f in result.findings
                if f.check == "layering"
                and f.message.startswith(("Codex", "Nested", "Copilot CLI/app: eff", "Code review"))
            ],
        )

    def test_a_hand_written_agents_md_is_no_collision_without_a_generator(self) -> None:
        result = self._audit({**FILE_SCOPE_REPOSITORY, "AGENTS.md": PLAIN_AGENTS})
        self.assertEqual([], [f for f in result.findings if f.check == "collision"])
        self.assertIn(
            ("WARNING", "Codex: non-redirecting AGENTS.md — CLAUDE.md not loaded through adapter"),
            [(f.severity, f.message) for f in result.findings if f.check == "layering"],
        )

    def test_a_manifest_keeps_the_scope_it_declares(self) -> None:
        _setup_conforming_repo(self.root)
        result = audit.audit(self.root)
        _assert_scope_status(self, result, "manifest-declared-only")
        layering = [f.message for f in result.findings if f.check == "layering"]
        self.assertIn("Codex: AGENTS.md adapter redirects to CLAUDE.md", layering)
        self.assertIn(
            "Copilot CLI/app: effective sources: CLAUDE.md, AGENTS.md, .github/copilot-instructions.md", layering
        )
        self.assertEqual([], [message for message in layering if message.startswith("Code review")])

    def test_each_file_shows_its_runtime_or_surface(self) -> None:
        cases: dict[str, tuple[dict[str, str | bytes], dict[str, list[str]]]] = {
            "nothing": ({}, {}),
            "root CLAUDE.md": ({"CLAUDE.md": "x"}, {"runtimes": ["claude"], "surfaces": []}),
            ".claude/CLAUDE.md": ({".claude/CLAUDE.md": "x"}, {"runtimes": ["claude"], "surfaces": []}),
            "root AGENTS.md": ({"AGENTS.md": "x"}, {"runtimes": ["claude", "codex"], "surfaces": []}),
            "AGENTS.override.md": ({"AGENTS.override.md": "x"}, {"runtimes": ["codex"], "surfaces": []}),
            ".codex folder": ({".codex/hooks.json": "{}"}, {"runtimes": ["codex"], "surfaces": []}),
            ".agents/skills": ({".agents/skills/demo/SKILL.md": "x"}, {"runtimes": ["codex"], "surfaces": []}),
            ".github folder": (
                {".github/CODEOWNERS": "x"},
                {"runtimes": [], "surfaces": ["copilot_cli", "code_review"]},
            ),
            "cloud agent setup": (
                {".github/workflows/copilot-setup-steps.yml": "x"},
                {"runtimes": [], "surfaces": ["copilot_cli", "code_review", "cloud_agent"]},
            ),
        }
        for name, (files, expected) in cases.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temporary:
                _write_fixture(Path(temporary), files)
                self.assertEqual(expected, audit.derive_file_scope(Path(temporary)))

    def test_a_repository_whose_only_instructions_are_agents_md_serves_claude_code_and_codex(self) -> None:
        # Claude Code's memory page: Claude Code reads AGENTS.md as the project's instructions when there is no
        # CLAUDE.md, from v2.1.277 on, and not while a CLAUDE.local.md is present.
        result = self._audit(
            {
                "AGENTS.md": PLAIN_AGENTS,
                "scripts/ai_config.py": GENERATOR_NAMING_CLAUDE,
                ".github/workflows/parity.yml": PARITY_WORKFLOW,
            }
        )
        _assert_scope_status(self, result, "file-derived")
        self.assertEqual(
            [
                (
                    "INFO",
                    None,
                    "No AI-config manifest or recognized generator declares target runtimes or surfaces; the layering "
                    "checks cover what the repository's files show it serves: runtimes claude, codex; surfaces "
                    "copilot_cli, code_review",
                ),
                (
                    "INFO",
                    "AGENTS.md",
                    "Claude Code reads AGENTS.md as the project's instructions, since no CLAUDE.md is at the root or "
                    "in .claude, from v2.1.277 on and while no CLAUDE.local.md is at the root; an earlier Claude Code "
                    "reads no project instructions here",
                ),
            ],
            [(f.severity, f.path, f.message) for f in result.findings if f.check == "scope"],
        )

    def test_a_claude_local_md_keeps_claude_code_from_reading_agents_md(self) -> None:
        # Claude Code reads AGENTS.md in place of a CLAUDE.md only while no CLAUDE.local.md is present, so beside one
        # AGENTS.md brings in Codex alone, and no scope INFO says Claude Code reads it; a CLAUDE.md still brings it in.
        cases: dict[str, tuple[dict[str, str | bytes], dict[str, list[str]]]] = {
            "AGENTS.md beside CLAUDE.local.md": (
                {"AGENTS.md": "x", "CLAUDE.local.md": "x"},
                {"runtimes": ["codex"], "surfaces": []},
            ),
            "AGENTS.md alone": ({"AGENTS.md": "x"}, {"runtimes": ["claude", "codex"], "surfaces": []}),
            "CLAUDE.local.md alone": ({"CLAUDE.local.md": "x"}, {}),
            "CLAUDE.md beside CLAUDE.local.md and AGENTS.md": (
                {"CLAUDE.md": "x", "CLAUDE.local.md": "x", "AGENTS.md": "x"},
                {"runtimes": ["claude", "codex"], "surfaces": []},
            ),
        }
        for name, (files, expected) in cases.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temporary:
                _write_fixture(Path(temporary), files)
                self.assertEqual(expected, audit.derive_file_scope(Path(temporary)))
        result = self._audit(
            {
                "AGENTS.md": PLAIN_AGENTS,
                "CLAUDE.local.md": "# Personal\n",
                "scripts/ai_config.py": GENERATOR_NAMING_CLAUDE,
                ".github/workflows/parity.yml": PARITY_WORKFLOW,
            }
        )
        self.assertEqual(
            [
                (
                    "INFO",
                    None,
                    "No AI-config manifest or recognized generator declares target runtimes or surfaces; the layering "
                    "checks cover what the repository's files show it serves: runtimes codex; surfaces copilot_cli, "
                    "code_review",
                )
            ],
            [(f.severity, f.path, f.message) for f in result.findings if f.check == "scope"],
        )

    def test_a_scope_no_file_shows_names_no_runtime(self) -> None:
        status, findings = audit.check_scope_and_roles(self.root, {})
        self.assertEqual(("no-declared-scope", ["scope"]), (status, [f.check for f in findings]))

    def test_a_repository_whose_files_show_nothing_says_the_checks_did_not_run(self) -> None:
        self.assertEqual(
            (
                "no-declared-scope",
                audit.Finding(
                    "INFO",
                    "scope",
                    message="No AI-config manifest or recognized generator declares target runtimes or surfaces, and "
                    "nothing at the root shows one; target-specific checks were not run",
                ),
            ),
            audit._file_scope_finding({}),
        )


SETTINGS = ".claude/settings.json"


# Literal: the INFO naming the imports the audit does not place, with how to write one it places.
UNKNOWN_IMPORTS = (
    "Holds {} where the audit does not read the Markdown as Claude Code's lexer may, so whether each loads is unknown, "
    "and one holding markup was not examined for a missing file; to import a file surely, write the import at a line's "
    "start or after a space in a paragraph, heading, or list item at the line's start with one space after its "
    "marker; with no *, _, [, ], (, ), <, >, !, `, or backslash in its path where that paragraph holds markup, and no "
    "`, >, ), or ] after it there; with no underline or break line directly beneath it and a blank line before each "
    "comment above it; and above the file's first blockquote, HTML, indented fence, or link reference definition; "
    "known-limitations.md names each form the audit reads"
)


def claude_code_rows(files: dict[str, str | bytes]) -> list[tuple[str, str, str | None, str]]:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        _write_fixture(root, files)
        return [
            (
                f.severity,
                f.check,
                f.path,
                f.message.split(":")[0] if "Could not read or parse" in f.message else f.message,
            )
            for f in audit.check_claude_code(root)
        ]


@contextlib.contextmanager
def plainly_named_folder() -> Iterator[Path]:
    """A new temporary folder whose own name holds no underscore, which at a word's edge would be markup and leave an
    import written with the folder's path unknown."""
    folder = Path(tempfile.gettempdir(), uuid.uuid4().hex)
    folder.mkdir()
    try:
        yield folder
    finally:
        shutil.rmtree(folder)


def import_rows(result: audit.AuditResult) -> list[tuple[str, str, str]]:
    """What an audit says of the imports of the root CLAUDE.md."""
    return [(f.severity, f.check, f.message) for f in result.findings if f.check == "claude-memory"]


def settings_rows(settings: Any) -> list[tuple[str, str, str | None, str]]:
    return claude_code_rows({SETTINGS: json.dumps(settings)})


def command_hook(**fields: Any) -> dict[str, Any]:
    return {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", **fields}]}]}}


# The finding an mcp_tool hook on SessionStart draws, which Claude Code skips at launch, --continue, and --resume.
SESSION_START_MCP_TOOL = (
    "WARNING",
    "Hook on 'SessionStart': Claude Code skips an mcp_tool hook when the session starts, continues, or resumes, "
    "since the session's MCP servers are not yet available, and runs it only after /clear or a compaction; use a "
    "command hook for what the session needs at launch",
)


class ClaudeCodeConfigurationTests(unittest.TestCase):
    """Claude Code's shared settings, hooks, CLAUDE.md files, imports, and rules, read as its own pages describe."""

    def test_settings_that_do_not_parse_are_a_read_failure(self) -> None:
        self.assertEqual(
            [("ERROR", "claude-settings", SETTINGS, "Could not read or parse")], claude_code_rows({SETTINGS: "{bad"})
        )
        self.assertEqual(
            [("ERROR", "claude-settings", SETTINGS, "Top-level value must be an object")], settings_rows([])
        )

    def test_this_repositorys_settings_shape_is_clean(self) -> None:
        settings = {
            "$schema": "https://json.schemastore.org/claude-code-settings.json",
            "hooks": {
                "PreToolUse": [
                    {
                        "matcher": "Edit|Write",
                        "hooks": [{"type": "command", "command": "python guard.py", "timeout": 30}],
                    }
                ]
            },
            "attribution": {"commit": "", "pr": ""},
        }
        self.assertEqual([], settings_rows(settings))

    def test_shared_permissions_are_named_and_a_grant_is_a_warning(self) -> None:
        grant = (
            "WARNING",
            "claude-settings",
            SETTINGS,
            "The shared settings grant permissions.allow and permissions.additionalDirectories to everyone who trusts "
            "this folder; personal approvals belong in .claude/settings.local.json or ~/.claude/settings.json",
        )
        self.assertEqual(
            [grant], settings_rows({"permissions": {"allow": ["Bash(git *)"], "additionalDirectories": ["../x"]}})
        )
        self.assertEqual(
            [
                (
                    "INFO",
                    "claude-settings",
                    SETTINGS,
                    "The shared settings set permissions.deny, permissions.ask for everyone who opens the repository",
                )
            ],
            settings_rows({"permissions": {"deny": ["Read(.env)"], "ask": ["Bash(git push *)"], "allow": []}}),
        )
        self.assertEqual([], settings_rows({"permissions": {}}))

    def test_a_permission_key_holding_the_separator_reads_as_one_setting(self) -> None:
        ((_, _, _, message),) = settings_rows({"permissions": {"deny, ask": ["Read(.env)"], "ask": ["Bash(git *)"]}})
        self.assertEqual(
            'The shared settings set "permissions.deny, ask", permissions.ask for everyone who opens the repository',
            message,
        )

    def test_a_default_mode_is_checked_against_the_settings_reference(self) -> None:
        self.assertEqual(
            [
                (
                    "WARNING",
                    "claude-settings",
                    SETTINGS,
                    "permissions.defaultMode 'bypassPermissions' does not take effect from project settings; set it "
                    "in ~/.claude/settings.json",
                ),
                (
                    "INFO",
                    "claude-settings",
                    SETTINGS,
                    "The shared settings set permissions.defaultMode for everyone who opens the repository",
                ),
            ],
            settings_rows({"permissions": {"defaultMode": "bypassPermissions"}}),
        )
        self.assertEqual(
            [
                (
                    "ERROR",
                    "claude-settings",
                    SETTINGS,
                    "permissions.defaultMode 'yolo' is not a mode Claude Code knows",
                ),
                (
                    "INFO",
                    "claude-settings",
                    SETTINGS,
                    "The shared settings set permissions.defaultMode for everyone who opens the repository",
                ),
            ],
            settings_rows({"permissions": {"defaultMode": "yolo"}}),
        )
        self.assertEqual(
            [("ERROR", "claude-settings", SETTINGS, "'permissions' must be an object")],
            settings_rows({"permissions": ["allow"]}),
        )

    def test_a_value_that_is_not_text_is_an_error_never_a_crash(self) -> None:
        set_mode = (
            "INFO",
            "claude-settings",
            SETTINGS,
            "The shared settings set permissions.defaultMode for everyone who opens the repository",
        )
        for mode in (["plan"], {"mode": "plan"}):
            with self.subTest(mode=mode):
                self.assertEqual(
                    [
                        (
                            "ERROR",
                            "claude-settings",
                            SETTINGS,
                            f"permissions.defaultMode {mode!r} is not a mode Claude Code knows",
                        ),
                        set_mode,
                    ],
                    settings_rows({"permissions": {"defaultMode": mode}}),
                )
        for kind in (["command"], {"type": "command"}):
            with self.subTest(kind=kind):
                self.assertEqual(
                    [
                        (
                            "ERROR",
                            "claude-hook",
                            SETTINGS,
                            f"Hook on 'PreToolUse': type {kind!r} is not one Claude Code runs",
                        )
                    ],
                    settings_rows(
                        {"hooks": {"PreToolUse": [{"hooks": [{"type": kind, "command": "x", "timeout": 5}]}]}}
                    ),
                )

    def test_a_hook_is_read_as_the_hooks_page_gives_it(self) -> None:
        cases: dict[str, tuple[dict[str, Any], list[tuple[str, str]]]] = {
            "conforming": (command_hook(command="x", timeout=30, onFailure="block"), []),
            "no timeout": (
                command_hook(command="x"),
                [("WARNING", "Hook on 'PreToolUse' sets no timeout, so Claude Code waits up to 600 seconds for it")],
            ),
            "timeout not a number": (
                command_hook(command="x", timeout="30"),
                [("ERROR", "Hook on 'PreToolUse': timeout must be a positive number of seconds")],
            ),
            "no command": (
                command_hook(command=" ", timeout=5),
                [("ERROR", "Hook on 'PreToolUse': a command hook needs 'command'")],
            ),
            "unknown onFailure": (
                command_hook(command="x", timeout=5, onFailure="ignore"),
                [("ERROR", "Hook on 'PreToolUse': onFailure must be 'continue' or 'block'")],
            ),
            "unknown event": (
                {"hooks": {"BeforeTool": [], "PreToolUse": []}},
                [("ERROR", "Hook event 'BeforeTool' is not one Claude Code knows, so its hooks never run")],
            ),
            "unknown type": (
                {"hooks": {"Stop": [{"hooks": [{"type": "shell", "command": "x"}]}]}},
                [("ERROR", "Hook on 'Stop': type 'shell' is not one Claude Code runs")],
            ),
            "prompt hook with onFailure and its short default": (
                {"hooks": {"Stop": [{"hooks": [{"type": "prompt", "prompt": "Check.", "onFailure": "block"}]}]}},
                [("ERROR", "Hook on 'Stop': onFailure applies to command, http, and mcp_tool hooks only")],
            ),
            "agent hook with onFailure": (
                {"hooks": {"Stop": [{"hooks": [{"type": "agent", "prompt": "Check.", "onFailure": "continue"}]}]}},
                [("ERROR", "Hook on 'Stop': onFailure applies to command, http, and mcp_tool hooks only")],
            ),
            # The hooks page: "set "onFailure": "block" on a command, http, or mcp_tool hook" (v2.1.328 on).
            "http and mcp_tool hooks with onFailure": (
                {
                    "hooks": {
                        "PreToolUse": [
                            {
                                "matcher": "Bash",
                                "hooks": [
                                    {"type": "http", "url": "https://x.test", "timeout": 5, "onFailure": "block"},
                                    {
                                        "type": "mcp_tool",
                                        "server": "guard",
                                        "tool": "check",
                                        "timeout": 5,
                                        "onFailure": "block",
                                    },
                                ],
                            }
                        ]
                    }
                },
                [],
            ),
            "mcp_tool hook with an unknown onFailure": (
                {
                    "hooks": {
                        "PreToolUse": [
                            {
                                "hooks": [
                                    {"type": "mcp_tool", "server": "s", "tool": "t", "timeout": 5, "onFailure": "x"}
                                ]
                            }
                        ]
                    }
                },
                [("ERROR", "Hook on 'PreToolUse': onFailure must be 'continue' or 'block'")],
            ),
            # The hooks page's PreSkillShellCommand (Claude Code v2.1.332 on): its matcher names the tool that runs
            # the injected command, Bash or PowerShell, and the if field is evaluated on it.
            "a PreSkillShellCommand hook": (
                {
                    "hooks": {
                        "PreSkillShellCommand": [
                            {
                                "matcher": "Bash|PowerShell",
                                "hooks": [
                                    {
                                        "type": "command",
                                        "command": "x",
                                        "if": "Bash(git *)",
                                        "timeout": 5,
                                        "onFailure": "block",
                                    },
                                    {"type": "http", "url": "https://x.test", "timeout": 5},
                                    {"type": "mcp_tool", "server": "s", "tool": "t", "timeout": 5},
                                ],
                            }
                        ]
                    }
                },
                [],
            ),
            # "If you configure a prompt or agent hook on this event, Claude Code can't run it and blocks each command
            # the hook matches."
            "prompt and agent hooks on PreSkillShellCommand": (
                {
                    "hooks": {
                        "PreSkillShellCommand": [
                            {
                                "hooks": [
                                    {"type": "prompt", "prompt": "Check."},
                                    {"type": "agent", "prompt": "Check."},
                                ]
                            }
                        ]
                    }
                },
                [
                    (
                        "ERROR",
                        "Hook on 'PreSkillShellCommand': Claude Code does not support a prompt hook on this event, "
                        "so it blocks each command the hook matches",
                    ),
                    (
                        "ERROR",
                        "Hook on 'PreSkillShellCommand': Claude Code does not support an agent hook on this event, "
                        "so it blocks each command the hook matches",
                    ),
                ],
            ),
            # "Prompt-based hooks" lists the types each event supports: all five on most guard events, no agent on
            # PermissionRequest, command and mcp_tool on SessionStart, command on Setup, and no prompt or agent on
            # the rest. It says a hook of another type never runs only on PermissionRequest ("Claude Code skips it")
            # and Setup ("Only type: "command" hooks run").
            "a type an event does not support": (
                {
                    "hooks": {
                        "PermissionRequest": [
                            {"hooks": [{"type": "prompt", "prompt": "Check."}, {"type": "agent", "prompt": "Check."}]}
                        ],
                        "SessionStart": [
                            {
                                "hooks": [
                                    {"type": "mcp_tool", "server": "s", "tool": "t", "timeout": 5},
                                    {"type": "http", "url": "https://x.test", "timeout": 5},
                                ]
                            }
                        ],
                        "Setup": [{"hooks": [{"type": "mcp_tool", "server": "s", "tool": "t", "timeout": 5}]}],
                        "Notification": [{"hooks": [{"type": "prompt", "prompt": "Check."}]}],
                        "Stop": [{"hooks": [{"type": "agent", "prompt": "Check."}]}],
                    }
                },
                [
                    (
                        "ERROR",
                        "Hook on 'PermissionRequest': Claude Code does not support an agent hook on this event, "
                        "so it never runs",
                    ),
                    SESSION_START_MCP_TOOL,
                    ("ERROR", "Hook on 'SessionStart': Claude Code does not support an http hook on this event"),
                    (
                        "ERROR",
                        "Hook on 'Setup': Claude Code does not support an mcp_tool hook on this event, "
                        "so it never runs",
                    ),
                    ("ERROR", "Hook on 'Notification': Claude Code does not support a prompt hook on this event"),
                ],
            ),
            # The hooks page's Interrupt (Claude Code v2.1.335 on): its matcher names the interrupt's source, its
            # default timeout is 30 seconds, and "Prompt-based hooks" gives it command, http, and mcp_tool hooks only.
            "an Interrupt hook": (
                {
                    "hooks": {
                        "Interrupt": [
                            {
                                "matcher": "user",
                                "hooks": [{"type": "command", "command": "x"}, {"type": "prompt", "prompt": "Check."}],
                            }
                        ]
                    }
                },
                [("ERROR", "Hook on 'Interrupt': Claude Code does not support a prompt hook on this event")],
            ),
            "an event with a short default": (
                {"hooks": {"SessionEnd": [{"hooks": [{"type": "command", "command": "x"}]}]}},
                [],
            ),
            "http and mcp_tool fields": (
                {
                    "hooks": {
                        "PostToolUse": [
                            {
                                "hooks": [
                                    {"type": "http", "timeout": 5},
                                    {"type": "mcp_tool", "server": "s", "timeout": 5},
                                ]
                            }
                        ]
                    }
                },
                [
                    ("ERROR", "Hook on 'PostToolUse': an http hook needs 'url'"),
                    ("ERROR", "Hook on 'PostToolUse': an mcp_tool hook needs 'tool'"),
                ],
            ),
            "malformed levels": (
                {
                    "hooks": {
                        "Stop": {"hooks": []},
                        "PreToolUse": [{"matcher": "Bash"}],
                        "PostToolUse": [{"hooks": ["x"]}],
                    }
                },
                [
                    ("ERROR", "Hook event 'Stop': must be a list of matcher groups"),
                    ("ERROR", "Hook event 'PreToolUse': each matcher group needs a 'hooks' list"),
                    ("ERROR", "Hook on 'PostToolUse': each handler must be an object"),
                ],
            ),
            "hooks not an object": (
                {"hooks": ["PreToolUse"]},
                [("ERROR", "'hooks' must be an object mapping event names to matcher groups")],
            ),
            "a matcher that is not text": (
                {"hooks": {"PreToolUse": [{"matcher": {"tool": "Bash"}, "hooks": []}, {"matcher": "", "hooks": []}]}},
                [("ERROR", "Hook event 'PreToolUse': a matcher must be text naming the tools it matches")],
            ),
            # "Block the action when a hook fails": "The field has no effect on these hooks: Stop, SubagentStop,
            # TaskCompleted, and TeammateIdle hooks ... Background command hooks: command hooks that set async or
            # asyncRewake".
            "onFailure on an event where it has no effect": (
                {
                    "hooks": {
                        event: [{"hooks": [{"type": "command", "command": "x", "timeout": 5, "onFailure": "block"}]}]
                        for event in ("Stop", "SubagentStop", "TaskCompleted", "TeammateIdle")
                    }
                },
                [
                    (
                        "WARNING",
                        f"Hook on '{event}': onFailure has no effect on {event} hooks, so a failure of this hook "
                        "blocks nothing",
                    )
                    for event in ("Stop", "SubagentStop", "TaskCompleted", "TeammateIdle")
                ],
            ),
            "onFailure on a background command hook": (
                {
                    "hooks": {
                        "PostToolUse": [
                            {
                                "hooks": [
                                    {"type": "command", "command": "x", "timeout": 5, field: True, "onFailure": "block"}
                                    for field in ("async", "asyncRewake")
                                ]
                                # An http hook reads no async, which the page makes a command hook's field.
                                + [
                                    {
                                        "type": "http",
                                        "url": "https://x.test",
                                        "timeout": 5,
                                        "async": True,
                                        "onFailure": "block",
                                    }
                                ]
                            }
                        ]
                    }
                },
                [
                    (
                        "WARNING",
                        f"Hook on 'PostToolUse': onFailure has no effect on a command hook that runs in the background "
                        f"({field}), so a failure of this hook blocks nothing",
                    )
                    for field in ("async", "asyncRewake")
                ],
            ),
            # "Run hooks in the background": "Async hooks can't block or control Claude's behavior"; the events
            # "Exit code 2 behavior per event" says can block, and PermissionRequest, which decides through its
            # decision object.
            "a background hook on an event that guards an operation": (
                {
                    "hooks": {
                        "PreToolUse": [{"hooks": [{"type": "command", "command": "x", "timeout": 5, "async": True}]}],
                        "Stop": [{"hooks": [{"type": "command", "command": "x", "timeout": 5, "asyncRewake": True}]}],
                        "PermissionRequest": [
                            {"hooks": [{"type": "command", "command": "x", "timeout": 5, "async": True}]}
                        ],
                        "PostToolUse": [{"hooks": [{"type": "command", "command": "x", "timeout": 5, "async": True}]}],
                        "SessionStart": [{"hooks": [{"type": "command", "command": "x", "timeout": 5, "async": True}]}],
                        # The page makes async a command hook's field, so an http hook that sets it still blocks.
                        "UserPromptSubmit": [
                            {"hooks": [{"type": "http", "url": "https://x.test", "timeout": 5, "async": True}]}
                        ],
                    }
                },
                [
                    (
                        "WARNING",
                        f"Hook on '{event}' runs in the background ({field}), so it cannot block or control the "
                        "operation; a guard must run synchronously",
                    )
                    for event, field in (
                        ("PreToolUse", "async"),
                        ("Stop", "asyncRewake"),
                        ("PermissionRequest", "async"),
                    )
                ],
            ),
            # Common fields, if: "Only evaluated on PreToolUse, PostToolUse, PostToolUseFailure, PermissionRequest,
            # PermissionDenied, and PreSkillShellCommand. On other events, a hook with if set doesn't run".
            "if on an event that does not evaluate it": (
                {
                    "hooks": {
                        "Stop": [{"hooks": [{"type": "command", "command": "x", "timeout": 5, "if": "Bash(git *)"}]}],
                        "PostToolUseFailure": [
                            {"hooks": [{"type": "command", "command": "x", "timeout": 5, "if": "Bash(git *)"}]}
                        ],
                    }
                },
                [
                    (
                        "ERROR",
                        "Hook on 'Stop': Claude Code evaluates 'if' only on PreToolUse, PostToolUse, "
                        "PostToolUseFailure, PermissionRequest, PermissionDenied, and PreSkillShellCommand, and does "
                        "not run a hook that sets it on another event",
                    )
                ],
            ),
            # Matcher patterns: "If you add a matcher field to an event without matcher support, it is silently
            # ignored", and the table's events with "no matcher support" each fire on every occurrence.
            "a matcher on an event without matcher support": (
                {
                    "hooks": {
                        "Stop": [
                            {"matcher": "Bash", "hooks": []},
                            {"matcher": "*", "hooks": []},
                            {"matcher": "", "hooks": []},
                            {"hooks": []},
                        ],
                        "CwdChanged": [{"matcher": "src", "hooks": []}],
                        "PreToolUse": [{"matcher": "Bash", "hooks": []}],
                    }
                },
                [
                    (
                        "WARNING",
                        f"Hook event '{event}' has no matcher support, so Claude Code ignores the matcher "
                        f"'{matcher}' and runs the group's hooks on every {event}",
                    )
                    for event, matcher in (("Stop", "Bash"), ("CwdChanged", "src"))
                ],
            ),
            # Events that fire before MCP servers are available: "SessionStart at launch, including with --continue
            # or --resume ... Claude Code skips their mcp_tool hooks without calling the tool ... For anything the
            # session needs at launch, use a type: "command" hook on SessionStart instead."
            "an mcp_tool hook on SessionStart": (
                {
                    "hooks": {
                        "SessionStart": [
                            {
                                "hooks": [
                                    {"type": "mcp_tool", "server": "s", "tool": "t", "timeout": 5},
                                    {"type": "command", "command": "x", "timeout": 5},
                                ]
                            }
                        ]
                    }
                },
                [SESSION_START_MCP_TOOL],
            ),
        }
        for name, (settings, expected) in cases.items():
            with self.subTest(name=name):
                self.assertEqual(
                    [(severity, "claude-hook", SETTINGS, message) for severity, message in expected],
                    settings_rows(settings),
                )

    def session_start_mcp_tool(self, **group: Any) -> list[tuple[str, str]]:
        """The problems of a SessionStart matcher group that holds one mcp_tool hook and the fields of `group`."""
        hook = {"type": "mcp_tool", "server": "s", "tool": "t", "timeout": 5}
        return audit.hook_problems(audit.CLAUDE_HOOKS, {"SessionStart": [{**group, "hooks": [hook]}]})

    def session_start_warning(self, runs: str) -> list[tuple[str, str]]:
        """The one warning on such a hook, whose words on when it runs are `runs`."""
        return [
            (
                "WARNING",
                "Hook on 'SessionStart': Claude Code skips an mcp_tool hook when the session starts, continues, or "
                f"resumes, since the session's MCP servers are not yet available, and runs it only after {runs} "
                "use a command hook for what the session needs at launch",
            )
        ]

    # The hooks page's matcher table: SessionStart's matcher filters how the session started, startup, resume, clear,
    # compact, or fork; and "When SessionStart fires again later in the session, after /clear or a compaction, its
    # mcp_tool hooks run." "Matcher patterns": "*", "", or no matcher matches all; one of letters, digits, _, -, spaces,
    # commas, and | alone is an exact string or a list of them; any other is an unanchored regular expression.
    def test_an_mcp_tool_hook_whose_matcher_takes_in_only_clear_and_compact_draws_no_finding(self) -> None:
        for matcher in (
            *("clear", "compact", "clear|compact", "compact,clear", "clear | compact", " clear , compact ", "clear|"),
            *("clear|Bash", "^clear$", "^(clear|compact)$", "^(?:clear|compact)$", "^clear$|^compact$", "(clear)"),
            *("^c", "^cl", "act$", "clear.*", ".*clear", "^.*clear.*$", "^(clear|compact)", "^compact|clear$", "(c.*)"),
        ):
            with self.subTest(matcher=matcher):
                self.assertEqual([], self.session_start_mcp_tool(matcher=matcher))

    def test_an_mcp_tool_hook_whose_matcher_takes_in_a_launch_is_told_when_it_runs(self) -> None:
        both = "/clear or a compaction;"
        self.assertEqual(self.session_start_warning(both), self.session_start_mcp_tool())
        for matcher, runs in (
            *((every, both) for every in ("", "*", ".*", "^", "^.*$", "(.*)", "startup|resume|clear|compact|fork")),
            ("startup|clear|compact", both),
            ("^(resume|clear|compact)$", both),
            ("startup|clear", "/clear;"),
            ("clear, resume", "/clear;"),
            ("^(fork|clear)$", "/clear;"),
            ("startup|compact", "a compaction;"),
            ("t$|^resume", "a compaction;"),
        ):
            with self.subTest(matcher=matcher):
                self.assertEqual(self.session_start_warning(runs), self.session_start_mcp_tool(matcher=matcher))

    def test_an_mcp_tool_hook_whose_matcher_leaves_out_clear_and_compact_is_told_so(self) -> None:
        for matcher in (
            *("startup", "resume", "fork", "startup|resume", "startup, resume", "^startup$", "^(startup|resume)$"),
            # An exact string takes in no value it is only a part of, and a name the event does not give takes in none.
            *("c", "clea", "Clear", "Bash", "|", "^lear", "clea$", "start.*"),
        ):
            with self.subTest(matcher=matcher):
                self.assertEqual(
                    self.session_start_warning(f"/clear or a compaction, which the matcher {matcher!r} leaves out;"),
                    self.session_start_mcp_tool(matcher=matcher),
                )

    def test_an_mcp_tool_hook_whose_matcher_the_audit_does_not_read_is_told_what_to_check(self) -> None:
        for matcher in (
            *(
                "(?!startup).*",
                "^[c]",
                "cl?ear",
                "clear+",
                "c.ear",
                "(clear",
                "clear)",
                "(clear)|(compact)",
                "\\bclear",
            ),
            *("^(c(lear|ompact))$", "^^clear", "clear$$", "(a*)*b", "(|" * 40),
        ):
            with self.subTest(matcher=matcher):
                self.assertEqual(
                    self.session_start_warning(
                        f"/clear or a compaction; the audit does not read the regular expression {matcher!r}, so check "
                        "that it takes in clear or compact alone, and"
                    ),
                    self.session_start_mcp_tool(matcher=matcher),
                )

    def test_a_matcher_the_audit_reads_takes_in_what_its_regular_expression_matches(self) -> None:
        values = ("startup", "resume", "clear", "compact", "fork")
        wraps = ("{}", "({})", "^({})$", "^(?:{})", ".*({})$", "^.*({}).*$")
        read = 0
        for text in short_texts(["^", "$", ".*", "c", "clear", "t", "|"], 4):
            for matcher in (wrap.format(text) for wrap in wraps):
                # The page reads one that holds no other character as an exact string or a list of them.
                if audit.EXACT_MATCHER.fullmatch(matcher):
                    continue
                matched = audit._matched_values(matcher, values)
                if matched is not None:
                    read += 1
                    self.assertEqual([value for value in values if re.search(matcher, value)], matched, matcher)
        self.assertGreater(read, 1000)

    def test_an_mcp_tool_hook_whose_matcher_is_not_text_is_told_that_alone(self) -> None:
        matchers: tuple[object, ...] = (None, ["clear"], 5, {})
        for matcher in matchers:
            with self.subTest(matcher=matcher):
                self.assertEqual(
                    [("ERROR", "Hook event 'SessionStart': a matcher must be text naming the tools it matches")],
                    self.session_start_mcp_tool(matcher=matcher),
                )

    def test_the_matcher_of_an_mcp_tool_hook_is_read_on_the_launch_event_alone(self) -> None:
        hook = {"type": "mcp_tool", "server": "s", "tool": "t", "timeout": 5}
        for event in sorted(
            audit.CLAUDE_HOOKS.events - {"SessionStart", "Setup"} - audit.CLAUDE_HOOKS.matcherless_events
        ):
            with self.subTest(event=event):
                hooks = {event: [{"matcher": "startup", "hooks": [hook]}]}
                self.assertEqual([], audit.hook_problems(audit.CLAUDE_HOOKS, hooks))
        # A command hook runs at launch, whatever its matcher.
        command = {"type": "command", "command": "x", "timeout": 5}
        hooks = {"SessionStart": [{"matcher": "startup", "hooks": [command]}]}
        self.assertEqual([], audit.hook_problems(audit.CLAUDE_HOOKS, hooks))

    def test_a_claude_md_over_the_target_length_is_a_warning(self) -> None:
        for name in ("CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md"):
            with self.subTest(name=name):
                self.assertEqual([], claude_code_rows({name: "line\n" * 200}))
                self.assertEqual(
                    [
                        (
                            "WARNING",
                            "claude-memory",
                            name,
                            "201 lines as Claude Code loads it, over the 200 lines its memory page targets; longer "
                            "files consume more context and reduce adherence",
                        )
                    ],
                    claude_code_rows({name: "line\n" * 201}),
                )

    def test_the_target_length_counts_what_claude_code_loads(self) -> None:
        # The memory page strips a CLAUDE.md's block-level comments and removes a rule's frontmatter before either is
        # loaded, and says nothing of a comment in a rule, so one there counts. The end of a comment's last line stays.
        note = "<!--\n" + "note\n" * 50 + "-->\n"
        body = "line\n" * 200
        rule = ".claude/rules/api.md"
        scoped = "---\npaths:\n  - 'src/**'\n---\n"
        for name, text, lines in (
            ("CLAUDE.md", f"{note}\n{'line\n' * 198}", None),
            (".claude/CLAUDE.md", f"{note}{'line\n' * 199}", None),
            ("CLAUDE.local.md", f"---\nowner: us\n---\n{body}", None),
            ("CLAUDE.md", f"{note}{body}line\nline\n", 203),
            ("CLAUDE.md", f"```\n{note}```\n{body}", 254),
            (rule, f"{scoped}{'line\n' * 199}", None),
            (rule, f"{note}{body}", 252),
        ):
            with self.subTest(name=name, lines=lines):
                self.assertEqual(
                    [] if lines is None else [f"{lines} lines as Claude Code loads it"],
                    [row[3].split(",")[0] for row in claude_code_rows({name: text}) if "lines" in row[3]],
                )

    def test_a_line_is_counted_where_commonmark_ends_one(self) -> None:
        # 200 lines that each hold a separator str.splitlines also breaks at are 200 lines, not 400, and a CR alone
        # ends one.
        for separator in ("\x0c", "\x85", "\u2028", "\u2029"):
            with self.subTest(separator=f"U+{ord(separator):04X}"):
                self.assertEqual([], claude_code_rows({"CLAUDE.md": f"one{separator}two\n" * 200}))
        self.assertEqual(
            [
                "201 lines as Claude Code loads it, over the 200 lines its memory page targets; longer files consume "
                "more context and reduce adherence"
            ],
            [row[3] for row in claude_code_rows({"CLAUDE.md": "line\r" * 201})],
        )

    def test_imports_outside_code_are_named_and_a_missing_one_is_a_warning(self) -> None:
        text = (
            "See @docs/guide.md and @docs/present.md for it, mail a@example.com, ask @maintainer about it,\n"
            "and keep `@literal.md` literal.\n"
            "```text\n@fenced.md\n```\n"
            "- @~/.claude/personal.md\n"
        )
        self.assertEqual(
            ["docs/guide.md", "docs/present.md", "maintainer", "~/.claude/personal.md"], audit.claude_imports(text)
        )
        self.assertEqual(
            [
                (
                    "INFO",
                    "claude-memory",
                    "CLAUDE.md",
                    "Imports @docs/guide.md, @docs/present.md, @maintainer, @~/.claude/personal.md; imported files "
                    "load together with this file, so they organize it without reducing its context cost",
                ),
                (
                    "WARNING",
                    "claude-memory",
                    "CLAUDE.md",
                    "Import @docs/guide.md names no file, so nothing loads for it",
                ),
            ],
            claude_code_rows({"CLAUDE.md": text, "docs/present.md": "x"}),
        )

    def test_an_import_is_placed_in_each_form_every_reading_of_marked_agrees_on(self) -> None:
        # A paragraph's lines, an ATX heading's text, and a list item at the line's start with one space after its
        # marker, its wrapped lines indented to its text, each scanned between its code spans, after a fence, a comment
        # block, or a break or underline that starts its chunk; an @ in a code span loads nothing.
        cases = {
            "@a.md\n": ["a.md"],
            "See @a.md and @b.md for it.\nThen @c.md\n": ["a.md", "b.md", "c.md"],
            "Text\n    @wrapped.md\n": ["wrapped.md"],
            "# Rules @a.md\n## Style @b.md ##\n### C# @c.md#\n": ["a.md", "b.md", "c.md"],
            "- @a.md\n* @b.md\n+ @c.md\n1. @d.md\n2) @e.md\n": ["a.md", "b.md", "c.md", "d.md", "e.md"],
            "- First\n  @wrapped.md\n": ["wrapped.md"],
            "Text\n- @interrupts.md\n1. @one.md\n": ["interrupts.md", "one.md"],
            "Run `cat @x.md` then @y.md\n": ["y.md"],
            "Keep ``a ` @in.md`` and `b`@after.md\n": ["after.md"],
            "```\n@fenced.md\n```\n@after.md\n": ["after.md"],
            "<!-- note -->\n@after.md\n": ["after.md"],
            "***\n@after_break.md\n": ["after_break.md"],
            "==\n@after_underline.md\n": ["after_underline.md"],
            "See @My\\ Notes now.\n": ["My Notes"],
            "Use snake_case and @a_b.md\n": ["a_b.md"],
            # Markup before an import, with nothing after it that may close a construct around it, leaves it in a text
            # token, so it loads in a paragraph, a heading, and a list item, read raw or not.
            "**Style**: @docs/style.md\n": ["docs/style.md"],
            "- **Style**: @docs/style.md\n": ["docs/style.md"],
            "- See [guide](g.md) and @x.md\n": ["x.md"],
            "See <b>x</b> @y.md\n": ["y.md"],
            "# *Note* @n.md\n": ["n.md"],
            # A line may start with any letter, and a path hold any, U+200B and U+001C included: neither is a
            # JavaScript space, so neither starts a refused line, ends a path, or is trimmed off a heading.
            "Xavier wrote @a.md\n": ["a.md"],
            "See @notes/XY.md\n": ["notes/XY.md"],
            "​See @a.md\n": ["a.md"],
            "# @a\x1c.md\x1cb\x1c.md\n": ["a\x1c.md\x1cb\x1c.md"],
            # A byte order mark is taken off, and a line of tabs and spaces where a chunk would start is passed over.
            "﻿@a.md\n": ["a.md"],
            "\t\n@a.md\n": ["a.md"],
            # Each bullet marked lets interrupt a paragraph starts an item, and a paragraph starts under a heading or a
            # break of any of the break's characters.
            "Text\n* @star.md\n": ["star.md"],
            "Text\n+ @plus.md\n": ["plus.md"],
            "Text\n1. @one.md\n": ["one.md"],
            "Text\n1) @paren.md\n": ["paren.md"],
            "# Title\nSee @a.md\n": ["a.md"],
            "* * *\n@after_break.md\n": ["after_break.md"],
            # A paragraph's line indented by one space continues it.
            "Intro\n @b.md\n": ["b.md"],
            # An item's text starts after its marker, so a * marker is no emphasis in front of its code span; an
            # unpaired run of backticks pairs with nothing, and the code span after it still holds its @; and markup
            # inside a code span is code.
            "* @a.md `x`\n": ["a.md"],
            "`` ` @b.md` @a.md\n": ["a.md"],
            "`*` @a.md `x`\n": ["a.md"],
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(audit.ClaudeImports(expected), audit.read_claude_imports(text))

    def test_an_import_in_a_form_the_reader_does_not_read_is_named_unknown_with_each_path(self) -> None:
        # Each is a form one of marked's rules reads apart from the others, or a reading may: the reader places none of
        # its imports and names each path it may load as, never passing one over.
        cases = {
            # Markup around the import, or after it, where a construct may close around it.
            "See *@x.md*\n": ["x.md"],
            "See [a @x.md](u)\n": ["x.md", "x.md](u", "x.md](u)"],
            "See *a* @x.md and (more)\n": ["x.md"],
            "See *a* @x.md -> y\n": ["x.md"],
            "See *a* @x.md and `code`\n": ["x.md"],
            "@_under.md\n": ["_under.md"],
            "See @x.md\\*\n": ["x.md"],
            "See @x.md\\ \n": ["x.md"],
            # Lines a list item or a heading may take, or a paragraph may read otherwise.
            "- a\n  - @nested.md\n": ["nested.md"],
            "- a\n@lazy.md\n": ["lazy.md"],
            "-  @two_spaces.md\n": ["two_spaces.md"],
            "- \n@after_empty_item.md\n": ["after_empty_item.md"],
            "Text @x.md\n===\n": ["x.md"],
            "Text @x.md\n---\n": ["x.md"],
            "Text @x.md\n2. two\n": ["x.md"],
            "Text @x.md\n\t\nmore\n": ["x.md"],
            "Text\n# H\n=\n@x.md\n": ["x.md"],
            "@x.md\n<!-- c -->\n": ["x.md"],
            "    @indented.md\n": ["indented.md"],
            "\u00a0@x.md\n": ["x.md"],
            # Each breaks a condition the INFO names: markup in the path of a paragraph holding markup, more than
            # one space after a marker, an underline beneath, and a comment with no blank line before it.
            "See **x** and @docs/notes(v2).md\n": ["docs/notes", "docs/notes(v2", "docs/notes(v2).md"],
            "Read **this**: @_shared/rules.md\n": ["_shared/rules.md"],
            "-  @x.md\n": ["x.md"],
            "@x.md\n---\n": ["x.md"],
            "# Project\n<!-- note -->\n\n@docs/a.md\n": ["docs/a.md"],
            "See\u2028@x.md\n": ["x.md"],
            # A line starting with a JavaScript space, U+2000 among them; an item's line indented short of its text;
            # a paragraph's line indented by a tab after a space; an _ at a paragraph's start before a code span; and a
            # fence on the file's last line, with no line feed after it, which ends no paragraph.
            "\u2000@x.md\n": ["x.md"],
            "- @a.md\n @b.md\n": ["a.md", "b.md"],
            "Intro @a.md\n \t@b.md\n": ["a.md", "b.md"],
            "_ @a.md `x`\n": ["a.md"],
            "@a.md\n```": ["a.md"],
        }
        for text, paths in cases.items():
            with self.subTest(text=text):
                reading = audit.read_claude_imports(text)
                self.assertEqual([], reading.loaded)
                self.assertEqual(paths, reading.unknown)

    def test_a_line_that_may_open_a_construct_past_a_blank_line_leaves_every_import_after_it_unknown(self) -> None:
        # A blockquote, an HTML block, a link reference definition, an indented fence, a fence on the file's last line,
        # and a comment that does not close may each reach past a blank line, so each import from its chunk to the
        # file's end is named unknown; a refused chunk with none of them leaves the chunk after it read.
        for opener in ("> quote", "<details>", "[a]: /u", "  ```", "- ```", "<!-- open", "1. <b>"):
            with self.subTest(opener=opener):
                reading = audit.read_claude_imports(f"@before.md\n\n{opener} @in.md\n\n@after.md\n")
                self.assertEqual(["before.md"], reading.loaded)
                self.assertEqual(["in.md", "after.md"], reading.unknown)
        self.assertEqual(
            audit.ClaudeImports(["before.md"], ["x.md"]), audit.read_claude_imports("@before.md\n\n```@x.md*")
        )
        self.assertEqual(
            audit.ClaudeImports(["after.md"], ["x.md"]),
            audit.read_claude_imports("See *@x.md*\n\n@after.md\n"),
        )

    def test_a_line_may_open_a_construct_past_a_blank_line_after_indentation_and_list_markers_alone(self) -> None:
        # A > anywhere among a line's leading indentation and list-marker characters opens a blockquote, a fence or an
        # HTML block opens right after them, and a link reference definition's label after up to three spaces; a >
        # or a < after any other character, two backticks or tildes, and a label after four spaces, a tab, or a list
        # marker open none.
        opens = (
            "> quote",
            ">",
            "- > quote",
            "1. > x",
            "  -> x",
            "-->",
            "99. >x",
            "```",
            "~~~",
            "   ```",
            "- ```",
            "1) ~~~",
            "<details>",
            "* <b>",
            "\t<",
            ".)<",
            "[a]: /u",
            "   [a]",
        )
        stays = (
            "--!>",
            "-- ! >",
            "a>",
            "a > b",
            "X > Y",
            "x<",
            "!<",
            "``",
            "~~",
            "- ``",
            "    [a]",
            "\t[a]",
            "- [a]",
            "text",
            "",
        )
        for line in opens:
            with self.subTest(line=line):
                self.assertTrue(audit._crosses_blanks(line))
        for line in stays:
            with self.subTest(line=line):
                self.assertFalse(audit._crosses_blanks(line))

    def test_a_fence_at_a_line_s_start_is_skipped_to_the_closing_marked_reads(self) -> None:
        # A closing fence takes no info string, so a ``` text line is body; a run of the other character, or a shorter
        # one, closes nothing; up to three spaces may indent a closing; an opening with a backtick in its info is no
        # fence; and a fence with no closing runs to the file's end.
        cases = {
            "```\n@inside.md\n``` text\n@still_inside.md\n```\n@outside.md\n": audit.ClaudeImports(["outside.md"]),
            "````\n```\n@inner.md\n````\n@after.md\n": audit.ClaudeImports(["after.md"]),
            "~~~\n```\n@tilde.md\n~~~~ \n@after.md\n": audit.ClaudeImports(["after.md"]),
            "```\n@inside.md\n   ```\n@after.md\n": audit.ClaudeImports(["after.md"]),
            "Text @a.md\n```\n@inside.md\n```\n@after.md\n": audit.ClaudeImports(["a.md", "after.md"]),
            "``` a`b @x.md\n": audit.ClaudeImports(["x.md"]),
            "```\n@unclosed.md\n": audit.ClaudeImports([]),
            "```\n```\n@after.md\n": audit.ClaudeImports(["after.md"]),
            "```\n@unclosed.md": audit.ClaudeImports([]),
            "@a.md\n```\n": audit.ClaudeImports(["a.md"]),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(expected, audit.read_claude_imports(text))

    def test_a_comment_block_at_a_chunk_s_start_is_skipped_and_what_it_leaves_is_named_unknown(self) -> None:
        # Claude Code reads what is left of an HTML block that opens with a comment once its comments are taken out,
        # which the memory page does not promise; the block ends with the line its comment closes on.
        cases = {
            "<!-- a\n@inside.md\n-->\n@after.md\n": audit.ClaudeImports(["after.md"]),
            "<!-- c --> @left.md\n\n@after.md\n": audit.ClaudeImports(["after.md"], ["left.md"], ["left.md"]),
            "<!-- a --> @left.md <!-- b -->\n@after.md\n": audit.ClaudeImports(["after.md"], ["left.md"], ["left.md"]),
            "<!--> @left.md\n@after.md\n": audit.ClaudeImports(["after.md"], ["left.md"], ["left.md"]),
            "<!-- c -->\n\n\n@after.md\n": audit.ClaudeImports(["after.md"]),
            "<!-- a -->\n\n<!-- b --> @left.md\n": audit.ClaudeImports([], ["left.md"], ["left.md"]),
            "<!-- a --><!-- @in.md --> @left.md\n": audit.ClaudeImports([], ["left.md"], ["left.md"]),
            "<!-- a\n--> @left.md": audit.ClaudeImports([], ["left.md"], ["left.md"]),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(expected, audit.read_claude_imports(text))

    def test_a_list_item_s_raw_path_is_named_unknown_since_marked_s_releases_part_on_a_loose_list(self) -> None:
        # Claude Code's walk reads a list item's text token raw, code spans included; marked v15.0.0 keeps a loose
        # list's item text a text token and a later release makes it a paragraph, read only by its inline text, so a
        # path only the raw reading gives may load or not, a blank line and another item making the list loose.
        for text in ("- Use `cat @x y` here\n", "- Use `cat @x y` here\n\n- b\n", "- b\n\n- Use `cat @x y` here\n"):
            with self.subTest(text=text):
                self.assertEqual(audit.ClaudeImports([], ["x"], ["x"]), audit.read_claude_imports(text))
        self.assertEqual(audit.ClaudeImports(["y.md"]), audit.read_claude_imports("- `cat` @y.md\n\n- b\n"))
        # A path in an item's code span that loads in neither reading is code, so nothing names it.
        self.assertEqual(audit.ClaudeImports([]), audit.read_claude_imports("- Use `cat @x.md` or `cat @x.png y`\n"))

    def test_an_unknown_import_names_each_path_its_markup_escapes_or_comments_may_end_it_at(self) -> None:
        # Cut before each markup character but an escaped one, after each escaped space, and at its last cut point, an
        # escaped punctuation character read as the character, and read again without its closed comments; an @
        # inside an earlier import's path is read too. Only a path written with no markup is examined for a file.
        cases = {
            "> @a*b.md\n": (["a", "a*b.md"], []),
            "> @a\\ b\\ c\n": (["a", "a b", "a b c"], []),
            "> @r.md>\\[a\n": (["r.md", "r.md>[a"], []),
            "> @a(1)(2)(3)(4)(5)x\\*\n": (
                [
                    "a",
                    "a(1",
                    "a(1)",
                    "a(1)(2",
                    "a(1)(2)",
                    "a(1)(2)(3",
                    "a(1)(2)(3)",
                    "a(1)(2)(3)(4",
                    "a(1)(2)(3)(4)(5)x",
                    "a(1)(2)(3)(4)(5)x*",
                ],
                [],
            ),
            "> @x.md<!-- c -->(\n": (["x.md", "x.md<!--"], []),
            "> `cat @x.md`@y.md\n": (["x.md", "x.md`@y.md", "y.md"], ["y.md"]),
            "> @plain.md\n": (["plain.md"], ["plain.md"]),
        }
        for text, (paths, checked) in cases.items():
            with self.subTest(text=text):
                reading = audit.read_claude_imports(text)
                self.assertEqual((sorted(paths), checked), (sorted(reading.unknown), reading.unknown_checked))

    def test_unknown_paths_keep_their_order_and_are_examined_when_any_reading_writes_them_with_no_markup(self) -> None:
        # Paths are named in the order of their @s, each @'s paths from both readings, as written and with tabs read as
        # spaces; a path is examined for a file when any @ in any reading writes it with no markup, as a backslash
        # before a tab does as written, where the path ends at the backslash. An @ after a letter starts no import,
        # and an @ in a fence before a line that leaves the rest unknown is named by neither.
        cases = {
            "> @docs/b.md @docs/b.md*\n": audit.ClaudeImports([], ["docs/b.md"], ["docs/b.md"]),
            "> @x\\\ty @z\n": audit.ClaudeImports([], ["x", "x y", "z"], ["x", "z"]),
            "x@docs/a.md *b*\n": audit.ClaudeImports([]),
            "Intro\n X@b.md\n": audit.ClaudeImports([]),
            "```\n\n\n\n@f.md\n```\n> quote\n": audit.ClaudeImports([]),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(expected, audit.read_claude_imports(text))

    def test_an_inline_html_form_left_open_before_an_import_leaves_it_placed_and_one_closed_after_it_unknown(
        self,
    ) -> None:
        # marked's inline rules close a comment only at -->, since its inline comment drops the block rule's end of
        # text, an open tag, a declaration, and an autolink only at >, a processing instruction at ?>, and CDATA at
        # ]]>; left open, each is text, so the import after it loads, as Claude Code's recorded loads of a paragraph's
        # `see <!-- @x.md` show. Closed after the import, each may hold it, so the import is named unknown.
        for opener in ("<!--", "<a", "<?", "<!X", "<![CDATA[", "<http://u"):
            with self.subTest(opener=opener):
                self.assertEqual(audit.ClaudeImports(["a.md"]), audit.read_claude_imports(f"See {opener} @a.md now\n"))
        self.assertEqual(audit.ClaudeImports(["a.md"]), audit.read_claude_imports("See <!-- x\n@a.md\n"))
        cases = {
            "See <!-- @a.md -->\n": audit.ClaudeImports([], ["a.md"], ["a.md"]),
            "See <!-- x\n@a.md -->\n": audit.ClaudeImports([], ["a.md"], ["a.md"]),
            "See <a @a.md>\n": audit.ClaudeImports([], ["a.md"]),
            "See <? @a.md ?>\n": audit.ClaudeImports([], ["a.md"], ["a.md"]),
            "See <!X @a.md>\n": audit.ClaudeImports([], ["a.md"]),
            "See <![CDATA[ @a.md ]]>\n": audit.ClaudeImports([], ["a.md"], ["a.md"]),
            "See <http://u @a.md>\n": audit.ClaudeImports([], ["a.md"]),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(expected, audit.read_claude_imports(text))

    def test_a_heading_s_closing_marks_are_taken_off_only_where_they_stand_alone_or_after_a_space(self) -> None:
        # As marked's heading tokenizer takes them: after an escaped space, the closing # goes and the trimmed text
        # ends at a backslash, which leaves the path unknown; a # after any other character stays, and so does the
        # trailing U+001C, which is no JavaScript space.
        cases = {
            "# @a.md\\ #\n": audit.ClaudeImports([], ["a.md"], ["a.md"]),
            "# @a.md\\#\n": audit.ClaudeImports([], ["a.md"]),
            "# @a\\ X#\n": audit.ClaudeImports(["a X"]),
            "# @a.md\x1c #\n": audit.ClaudeImports([], unsure=["a.md\x1c"]),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(expected, audit.read_claude_imports(text))

    def test_a_line_of_nested_list_markers_is_read_past_its_first_marker_only(self) -> None:
        # An item's text that is an item too is refused at once, so a line of more markers than Python's recursion
        # limit is named unknown rather than read one nested marker at a time.
        text = "- " * (2 * sys.getrecursionlimit()) + "@a.md\n"
        self.assertEqual(audit.ClaudeImports([], ["a.md"], ["a.md"]), audit.read_claude_imports(text))

    def test_what_a_run_of_unknown_imports_names_grows_with_the_run_never_with_its_square(self) -> None:
        # Each of a run's first UNSURE_CUTS @s names its path to the run's end, and each later one only to the next @,
        # each cut at no more than UNSURE_CUTS + 1 points and whole, in each of four readings: as written, with tabs as
        # spaces, and both without closed comments. So the characters named stay within that multiple of the text's
        # length, and a text four times as long names no more than four times as much, where one path per @ to the
        # run's end would name the square of it. A path cut late, after a long stretch, is the costliest shape.
        bound = 4 * (audit.UNSURE_CUTS + 1) * (audit.UNSURE_CUTS + 2)
        shapes: dict[str, Callable[[int], str]] = {
            "@ run": lambda count: "@-" * count,
            "late cuts": lambda count: "@-" * 8 + "a" * count + "*" * 9,
            "late cuts after a comment": lambda count: "@-" * 8 + "<!---->" + "a" * count + "*" * 9,
            "late cuts after tabs": lambda count: "@-\t" * 8 + "<!---->" + "a" * count + "\t*" * 9,
        }
        for name, shape in shapes.items():
            with self.subTest(shape=name):
                sizes = []
                for count in (1000, 4000):
                    text = "> quote\n\n" + shape(count) + "\n"
                    named = sum(map(len, audit.read_claude_imports(text).unknown))
                    self.assertLessEqual(named, bound * len(text))
                    sizes.append(named)
                self.assertLessEqual(sizes[1], 4 * sizes[0] + bound * 64)
        paths = audit.read_claude_imports("> quote\n\n" + "@-" * 1000 + "\n").unknown
        self.assertEqual(audit.UNSURE_CUTS + 1, len(paths))
        self.assertIn("-", paths)

    def test_the_transcribed_rules_keep_marked_s_copyright_and_permission_notice_as_marked_writes_it(self) -> None:
        # The import reader's rules are transcribed from marked, whose MIT licence requires its notice in every copy.
        # A rename once rewrote two of its words; the notice is held here to the text of marked's LICENSE.md at
        # v15.0.0, written out on its own rather than read from the module.
        marked_notice = [
            "Copyright (c) 2018+, MarkedJS (https://github.com/markedjs/)",
            "Copyright (c) 2011-2018, Christopher Jeffrey (https://github.com/chjj/)",
            "",
            "Permission is hereby granted, free of charge, to any person obtaining a copy",
            'of this software and associated documentation files (the "Software"), to deal',
            "in the Software without restriction, including without limitation the rights",
            "to use, copy, modify, merge, publish, distribute, sublicense, and/or sell",
            "copies of the Software, and to permit persons to whom the Software is",
            "furnished to do so, subject to the following conditions:",
            "",
            "The above copyright notice and this permission notice shall be included in",
            "all copies or substantial portions of the Software.",
            "",
            'THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR',
            "IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,",
            "FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE",
            "AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER",
            "LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,",
            "OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN",
            "THE SOFTWARE.",
        ]
        source = Path(audit.__file__).read_text(encoding="utf-8").splitlines()
        first = source.index("# " + marked_notice[0])
        written = [line.removeprefix("#").removeprefix(" ") for line in source[first : first + len(marked_notice)]]
        self.assertEqual(marked_notice, written)
        self.assertEqual(1, sum(line.startswith("# Copyright (c) 2018+, MarkedJS") for line in source))

    def test_the_unknown_imports_are_one_limitation_finding_the_relay_names(self) -> None:
        # The INFO says how to write an import the audit places; a path written with no markup draws the hedged
        # missing-file WARNING, and one holding markup is not examined.
        text = "See *@a.md* first.\n\n> @docs/b.md\n"
        unknown = UNKNOWN_IMPORTS.format("@a.md, @docs/b.md")
        self.assertEqual(
            [
                ("INFO", "limitation", "CLAUDE.md", unknown),
                (
                    "WARNING",
                    "claude-memory",
                    "CLAUDE.md",
                    "Import @docs/b.md stands where the audit does not read the Markdown as Claude Code's lexer may, "
                    "so whether it loads is unknown; if it does, it names no file",
                ),
            ],
            claude_code_rows({"CLAUDE.md": text}),
        )
        self.assertTrue(audit.relayed(audit.Finding("INFO", "limitation", "CLAUDE.md", message=unknown)))
        self.assertEqual(
            [("INFO", "limitation", "CLAUDE.md", unknown)], claude_code_rows({"CLAUDE.md": text, "docs/b.md": "x"})
        )

    def test_an_import_in_an_html_block_is_unknown_and_a_missing_one_draws_the_hedged_warning(self) -> None:
        # The reader no longer models HTML: Claude Code's recorded outputs load nothing in these blocks, so the path is
        # named unknown, never loaded, and, written with no markup, examined for a missing file as any unknown one is.
        warning = (
            "WARNING",
            "claude-memory",
            "CLAUDE.md",
            "Import @docs/b.md stands where the audit does not read the Markdown as Claude Code's lexer may, "
            "so whether it loads is unknown; if it does, it names no file",
        )
        unknown = ("INFO", "limitation", "CLAUDE.md", UNKNOWN_IMPORTS.format("@docs/b.md"))
        for text in ("# Project\n<pre>\n@docs/b.md\n", "# Project\n<details>\n\n@docs/b.md\n</details>\n"):
            with self.subTest(text=text):
                self.assertEqual(audit.ClaudeImports([], ["docs/b.md"], ["docs/b.md"]), audit.read_claude_imports(text))
                self.assertEqual([unknown, warning], claude_code_rows({"CLAUDE.md": text}))
                self.assertEqual([unknown], claude_code_rows({"CLAUDE.md": text, "docs/b.md": "x"}))

    def test_an_empty_claude_md_has_no_imports_and_draws_no_finding(self) -> None:
        # Its reading once raised IndexError, which stopped the audit.
        self.assertEqual(audit.ClaudeImports([]), audit.read_claude_imports(""))
        self.assertEqual([], claude_code_rows({"CLAUDE.md": ""}))

    def test_an_import_after_a_separator_python_breaks_at_stays_on_its_line(self) -> None:
        # CommonMark ends a line only at CR, LF, or CRLF, so a span opened before a line separator still holds it.
        self.assertEqual([], audit.claude_imports("Run `cat\u2028@inside.md` here.\n"))
        self.assertEqual(["after.md"], audit.claude_imports("Run `cat`\r@after.md\n"))

    def test_an_import_path_runs_to_the_next_space_a_backslash_does_not_escape_as_claude_code_reads_it(self) -> None:
        # Claude Code reads (?:^|\s)@((?:[^\s\\]|\\ )+), drops what follows a #, turns each "\ " into a space, and loads
        # a path starting ./, ~/, or / (not / alone), or with an ASCII letter, digit, ".", "_", or "-".
        cases = {
            "See @docs/c++.md for the style rules.\n": ["docs/c++.md"],
            "See @docs/notes(v2).md for notes.\n": ["docs/notes(v2).md"],
            "- API conventions @Design\\ Docs/api-conventions.md\n": ["Design Docs/api-conventions.md"],
            "See @docs/guide.md#setup and @#heading.\n": ["docs/guide.md"],
            "See @docs\\guide.md\n": [],
            # An _ after the @ may open emphasis, so @_under is named unknown rather than placed.
            "@/etc/rules.md @./local.md @~/home.md @.hidden @_under @-dash @9nine\n": [
                "/etc/rules.md",
                "./local.md",
                "~/home.md",
                ".hidden",
                "-dash",
                "9nine",
            ],
            '@(v2).md @über.md @+plus @~name @/ @@twice @%pct @"Design Docs/api.md"\n': [],
            "See @docs/über.md\n": ["docs/über.md"],
            # JavaScript's \s holds U+FEFF and U+00A0, and not U+001C to U+001F, which Python's does.
            "See @a.md\ufeffb @c.md\u00a0d @e\x1cf.md\n": ["a.md", "c.md", "e\x1cf.md"],
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(expected, audit.claude_imports(text))

    def test_an_import_read_whole_is_checked_whole_and_named_as_written(self) -> None:
        text = (
            "See @docs/c++.md for the style rules.\n"
            "See @docs/notes(v2).md for notes.\n"
            "- API conventions @Design\\ Docs/api-conventions.md\n"
        )
        present = {"docs/c++.md": "x", "docs/notes(v2).md": "x", "Design Docs/api-conventions.md": "x"}
        self.assertEqual(
            [
                (
                    "INFO",
                    "claude-memory",
                    "CLAUDE.md",
                    "Imports @docs/c++.md, @docs/notes(v2).md, @Design\\ Docs/api-conventions.md; imported files "
                    "load together with this file, so they organize it without reducing its context cost",
                )
            ],
            claude_code_rows({"CLAUDE.md": text, **present}),
        )
        self.assertEqual(
            [
                "Import @Design\\ Docs/api-conventions.md names no file, so nothing loads for it",
            ],
            [row[3] for row in claude_code_rows({"CLAUDE.md": text, "docs/c++.md": "x", "docs/notes(v2).md": "x"})][1:],
        )
        # A space comes only from an escaped one, so a name holding one is a path even with no folder or extension,
        # while a bare name is a handle.
        self.assertEqual(
            ["Import @My\\ Notes names no file, so nothing loads for it"],
            [row[3] for row in claude_code_rows({"CLAUDE.md": "See @My\\ Notes and ask @maintainer about it.\n"})][1:],
        )
        self.assertEqual(
            ["INFO"], [row[0] for row in claude_code_rows({"CLAUDE.md": "See @My\\ Notes now.\n", "My Notes": "x"})]
        )

    def test_an_import_loads_by_what_its_name_ends_in(self) -> None:
        # As Claude Code loads a file at each path: a text file's ending in either case or none at all, never another
        # kind's, and a mark after .md read otherwise by release.
        kinds = {
            "loaded": ["a.md", "a.MD", "a.v2.json", "d.x/Makefile", ".env", ".png", "c++", "d/a.py/"],
            "never": [
                "a.png",
                "a.PNG",
                "d/a.pdf",
                "a.md.bak",
                "a.",
                "a.json,",
                "a.json)",
                "a.json),",
                "a.json.",
                'a.md"',
            ],
            "unsure": ["a.quux", "a.json);x", "Makefile,", "d/a)", "a.md,", "a.MD).", "a.md..."],
        }
        for kind, paths in kinds.items():
            for path in paths:
                with self.subTest(path=path):
                    reading = audit.read_claude_imports(f"See @{path} now\n")
                    self.assertEqual(audit.ClaudeImports(**{"loaded": [], kind: [path]}), reading)

    def test_an_import_the_reader_does_not_place_is_named_by_what_loads_whatever_its_markup(self) -> None:
        # A path that never loads is named so where no markup touches it and is dropped elsewhere, and a mark after .md
        # is left out of the path, which a newer release loads.
        cases = {
            "> @a.png @a.md, @b.md).\n": audit.ClaudeImports([], ["a.md", "b.md"], ["a.md"], ["a.png"]),
            "See *@a.png*\n": audit.ClaudeImports([], ["a.png*"]),
            "See *@a.md,*\n": audit.ClaudeImports([], ["a.md", "a.md,*"]),
            "@a.md\n\n> @a.md,\n": audit.ClaudeImports(["a.md"]),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(expected, audit.read_claude_imports(text))

    def test_an_import_of_a_kind_claude_code_never_loads_is_a_warning_whether_or_not_its_file_is_there(self) -> None:
        expected = (
            "WARNING",
            "claude-memory",
            "CLAUDE.md",
            "Import @docs/diagram.png loads nothing: Claude Code never loads a file whose name ends in '.png'",
        )
        for files in ({}, {"docs/diagram.png": "x"}):
            with self.subTest(files=files):
                text = {"CLAUDE.md": "See @docs/diagram.png for it.\n"}
                self.assertEqual([expected], claude_code_rows({**text, **files}))
        self.assertEqual(
            [
                "Import @docs/a.json, loads nothing: Claude Code never loads a file whose name ends in '.json,'; the "
                "',' is part of the path, so put a space before it"
            ],
            [row[3] for row in claude_code_rows({"CLAUDE.md": "See @docs/a.json, then\n", "docs/a.json": "x"})],
        )

    def test_a_mark_no_release_drops_is_named_as_part_of_the_path(self) -> None:
        rows = claude_code_rows({"CLAUDE.md": 'See @docs/a.md" now\n', "docs/a.md": "x"})
        self.assertEqual(
            [
                "Import @docs/a.md\" loads nothing: Claude Code never loads a file whose name ends in '.md\"'; "
                "the '\"' is part of the path, so put a space before it"
            ],
            [row[3] for row in rows],
        )

    def test_no_warning_names_a_path_the_reader_only_guessed(self) -> None:
        # Where markup, a comment among it, touches the path, where it ends is a guess, so it is only listed as unknown:
        # a handle in a link's text, code beside other markup, and a folder in each.
        lines = (
            "See [@anthropic](https://anthropic.com) and [@bob](https://github.com/bob.png).",
            "Ask [the team, @bob](https://github.com/bob.png) first",
            "**Never** commit `@logo.png`",
            "**Never** commit `@docs`",
            "See [@docs](https://example.com/docs.pdf)",
            "See **@docs/**",
            "[x]: /u\n@logo.png<!-- c -->",
            "[x]: /u\n@docs/a<!-- c -->.png",
            "[x]: /u\n@docs<!-- c -->",
        )
        for line in lines:
            with self.subTest(line=line):
                rows = claude_code_rows({"CLAUDE.md": f"{line}\n", "docs/a.md": "x"})
                self.assertEqual([("INFO", "limitation")], [row[:2] for row in rows], rows)

    def test_an_import_whose_loading_is_unknown_says_so_only_where_a_file_is_there(self) -> None:
        # Commas, since Windows drops a path's trailing dot when it opens one, so a dot reads alike there.
        after = "Import @docs/guide.md, ends in ',': "
        both = (
            "Claude Code releases drop the mark and load the file, older ones load nothing; put a space before the mark"
        )
        cases: dict[str, tuple[list[str], list[str]]] = {
            "@docs/guide.md,": (["docs/guide.md"], [f"{after}newer {both}"]),
            "@docs/guide.md, ": (
                ["docs/guide.md,"],
                [
                    f"{after}newer Claude Code releases drop the mark and find no file, and older ones never load a "
                    "file whose name ends in '.md,', so nothing loads for it"
                ],
            ),
            "@docs/guide.md,  ": (
                [],
                ["Import @docs/guide.md, names no file, with or without the ',' it ends with, so nothing loads for it"],
            ),
            "@docs/Makefile,": (
                ["docs/Makefile,"],
                [
                    "Import @docs/Makefile, ends in ',': older Claude Code releases load the file of that name, newer "
                    "ones load nothing"
                ],
            ),
            "@docs/Makefile, ": (
                ["docs/Makefile"],
                [
                    "Import @docs/Makefile, names no file, so nothing loads for it; the ',' is part of the path, so "
                    "put a space before it"
                ],
            ),
            "@docs/a.quux": (
                ["docs/a.quux"],
                [
                    "Import @docs/a.quux names a file whose name ends in '.quux', and whether Claude Code loads one is "
                    "unknown"
                ],
            ),
            "@docs/b.quux": ([], ["Import @docs/b.quux names no file, so nothing loads for it"]),
            "@maintainer, ": ([], []),
        }
        for text, (files, messages) in cases.items():
            with self.subTest(text=text, files=files):
                rows = claude_code_rows({"CLAUDE.md": f"See {text} x\n", **dict.fromkeys(files, "x")})
                self.assertEqual([("WARNING", message) for message in messages], [(row[0], row[3]) for row in rows])

    # Why an import was not examined: a relative path's place is known, and another absolute one's is not looked up.
    LEADS_OUTSIDE = "leads outside the repository, so it was not examined"
    NOT_BELOW = "is not written below the repository's path as it was audited, so it was not examined"

    def test_an_import_outside_the_repository_is_said_not_to_be_examined(self) -> None:
        # No file is at any of these paths, and none is looked for: what a finding says holds with and without one.
        cases = {
            "guide.md),": "ends in '),' and {}: newer Claude Code releases drop the mark and load the file, if "
            "one is there, and older ones load nothing; put a space before the mark",
            "Makefile,": "ends in ',' and {}: older Claude Code releases load the file of that name, if one is "
            "there, and newer ones load nothing",
            "a.quux": "{}, and whether Claude Code loads a file whose name ends in '.quux' is unknown",
            "a.png": "loads nothing: Claude Code never loads a file whose name ends in '.png'",
        }
        for folder, why in (("~/", self.NOT_BELOW), ("/none/", self.NOT_BELOW), ("../", self.LEADS_OUTSIDE)):
            for name, says in cases.items():
                with self.subTest(folder=folder, name=name):
                    rows = claude_code_rows({"CLAUDE.md": f"See @{folder}{name} now\n"})
                    expected = f"Import @{folder}{name} {says.format(why)}"
                    self.assertEqual([("WARNING", expected)], [(r[0], r[3]) for r in rows])

    def test_a_missing_import_outside_the_repository_is_not_warned_about(self) -> None:
        for text in ("See @{} now\n", "> See @{} now\n"):
            for name in ("~/none.md", "/none/none.md", "../none.md"):
                with self.subTest(text=text, name=name):
                    rows = claude_code_rows({"CLAUDE.md": text.format(name)})
                    self.assertEqual(["INFO"], [row[0] for row in rows], rows)

    # An import of each kind a finding tells apart, each in a paragraph of its own, and the files it may name.
    IMPORTS = (
        "docs/design.md",
        "docs/design.md,",
        "docs/Makefile,",
        "docs/none.md",
        "docs/none.md,",
        "docs/a.quux",
        "docs/a.png",
        "docs",
        "docs/",
        "docs/folder.png",
        "docs/../docs/design.md,",
    )
    IMPORTED: ClassVar[dict[str, str | bytes]] = dict.fromkeys(
        ("docs/design.md", "docs/Makefile,", "docs/a.quux", "docs/a.png", "docs/folder.png/a.md"), "x"
    )

    def _assert_judged_as_relative(
        self, real: Path, named: Path, written: str, names: tuple[str, ...] = IMPORTS, line: str = "See @{} now\n"
    ) -> None:
        """Each of `names` written in `line` with the absolute path `written` is judged as the relative import is, in an
        audit of `real` started through `named`."""
        for name in names:
            with self.subTest(name=name, written=written):
                (real / "CLAUDE.md").write_text(line.format(name), encoding="utf-8")
                relative = import_rows(audit.audit(named))
                self.assertNotEqual([], relative)
                (real / "CLAUDE.md").write_text(line.format(f"{written}/{name}"), encoding="utf-8")
                expected = [(severity, check, text.replace("@", f"@{written}/")) for severity, check, text in relative]
                self.assertEqual(expected, import_rows(audit.audit(named)))

    def test_an_absolute_import_inside_the_repository_is_judged_as_the_relative_one_is(self) -> None:
        with plainly_named_folder() as root:
            _write_fixture(root, self.IMPORTED)
            self._assert_judged_as_relative(root, root, root.as_posix())
            self._assert_judged_as_relative(root, root, root.resolve().as_posix())

    @LINKABLE
    def test_an_absolute_import_through_the_link_the_audit_was_given_is_inside_the_repository(self) -> None:
        with plainly_named_folder() as folder:
            real, link = folder / "real", folder / "link"
            _write_fixture(real, self.IMPORTED)
            link.symlink_to(real, target_is_directory=True)
            self._assert_judged_as_relative(real, link, link.as_posix())
            self._assert_judged_as_relative(real, link, real.resolve().as_posix())

    @LINKABLE
    def test_an_absolute_import_the_audit_does_not_place_is_examined_as_the_relative_one_is(self) -> None:
        with plainly_named_folder() as folder:
            real, link = folder / "real", folder / "link"
            _write_fixture(real, self.IMPORTED)
            link.symlink_to(real, target_is_directory=True)
            names = ("docs/none.md", "docs/none.quux", "docs/a.png", "docs", "docs/folder.png")
            self._assert_judged_as_relative(real, link, link.as_posix(), names, "> See @{} now\n")

    @LINKABLE
    def test_an_absolute_import_is_judged_in_an_audit_given_a_relative_link(self) -> None:
        with plainly_named_folder() as folder:
            real, link = folder / "real", folder / "link"
            _write_fixture(real, self.IMPORTED)
            link.symlink_to(real, target_is_directory=True)
            with contextlib.chdir(folder):
                # The working directory as the system names it, which is what a relative path is made absolute from.
                self._assert_judged_as_relative(real, Path("link"), (Path.cwd() / "link").as_posix())

    @LINKABLE
    def test_an_absolute_import_in_a_conforming_repository_is_judged_through_the_link_the_audit_was_given(self) -> None:
        with plainly_named_folder() as folder:
            real, link = folder / "real", folder / "link"
            _setup_conforming_repo(real)
            _write_fixture(real, self.IMPORTED)
            link.symlink_to(real, target_is_directory=True)
            self._assert_judged_as_relative(real, link, link.as_posix())
            self.assertEqual("conforming", audit.audit(link).authority)

    @LINKABLE
    def test_an_absolute_import_that_climbs_back_from_a_link_is_judged_as_the_relative_one_is(self) -> None:
        # `..` after a link steps back from where the link leads, so it is never dropped with the name before it.
        with plainly_named_folder() as folder:
            real, link = folder / "real", folder / "link"
            _write_fixture(real, {"a.md,": "x", "sub/b.md": "x", "sub/deep/c.md": "x"})
            (folder / "outside").mkdir()
            (real / "out").symlink_to(folder / "outside", target_is_directory=True)
            (real / "in").symlink_to(real / "sub/deep", target_is_directory=True)
            link.symlink_to(real, target_is_directory=True)
            names = ("out/../a.md,", "in/../b.md", "in/../a.md,", "in/../none.md", "../a.md,", "../real/a.md,")
            for named, written in ((real, real), (link, link), (link, real.resolve())):
                self._assert_judged_as_relative(real, named, written.as_posix(), names)

    @LINKABLE
    def test_an_absolute_import_by_another_spelling_of_the_repository_is_judged_or_said_not_to_be(self) -> None:
        with plainly_named_folder() as folder:
            real, link = folder / "real", folder / "link"
            _write_fixture(real, self.IMPORTED)
            link.symlink_to(real, target_is_directory=True)
            resolved = real.resolve()
            for named in (real, link):
                climbing = f"{resolved.parent.as_posix()}/none/../{real.name}"
                (real / "CLAUDE.md").write_text(f"See @{climbing}/docs/design.md, now\n", encoding="utf-8")
                (row,) = import_rows(audit.audit(named))
                self.assertIn(f"ends in ',' and {self.NOT_BELOW}", row[2])
                (real / "CLAUDE.md").write_text(f"See @{climbing}/docs now\n", encoding="utf-8")
                self.assertEqual(["INFO"], [row[0] for row in import_rows(audit.audit(named))])
            # Another letter case is the repository's own path where the file system takes it so, and else another's.
            written = f"{resolved.parent.as_posix()}/REAL"
            if (resolved.parent / "REAL").exists():
                self._assert_judged_as_relative(real, link, written)
            else:
                (real / "CLAUDE.md").write_text(f"See @{written}/docs/design.md, now\n", encoding="utf-8")
                (row,) = import_rows(audit.audit(link))
                self.assertIn(f"ends in ',' and {self.NOT_BELOW}", row[2])

    @LINKABLE
    def test_an_absolute_import_through_another_link_is_said_not_to_be_examined(self) -> None:
        with plainly_named_folder() as folder:
            real, link = folder / "real", folder / "link"
            _write_fixture(real, self.IMPORTED)
            link.symlink_to(real, target_is_directory=True)
            (real / "CLAUDE.md").write_text(f"See @{link.as_posix()}/docs/design.md, now\n", encoding="utf-8")
            (row,) = import_rows(audit.audit(real))
            self.assertIn(f"ends in ',' and {self.NOT_BELOW}", row[2])
            # known-limitations.md: a folder named this way is not looked at, so it stays among those that load.
            (real / "CLAUDE.md").write_text(f"See @{link.as_posix()}/docs now\n", encoding="utf-8")
            (row,) = import_rows(audit.audit(real))
            self.assertEqual("INFO", row[0])
            self.assertTrue(row[2].startswith(f"Imports @{link.as_posix()}/docs; "), row)

    @LINKABLE
    def test_an_import_through_a_link_of_the_repository_that_leaves_it_leads_outside(self) -> None:
        with plainly_named_folder() as folder:
            root = folder / "repo"
            _write_fixture(folder, {"repo/a.md": "x", "outside/a.md,": "x"})
            (root / "out").symlink_to(folder / "outside", target_is_directory=True)
            for path in ("out/a.md,", f"{root.as_posix()}/out/a.md,"):
                with self.subTest(path=path):
                    (root / "CLAUDE.md").write_text(f"See @{path} now\n", encoding="utf-8")
                    (row,) = import_rows(audit.audit(root))
                    self.assertIn(f"ends in ',' and {self.LEADS_OUTSIDE}", row[2])

    def test_an_absolute_import_beside_the_repository_is_said_not_to_be_below_it(self) -> None:
        with plainly_named_folder() as folder:
            root = folder / "repo"
            _write_fixture(folder, {"repo2/a.md,": "x", "a.md,": "x"})
            for path in (f"{root.as_posix()}2/a.md,", f"{folder.as_posix()}/a.md,"):
                with self.subTest(path=path):
                    _write_fixture(root, {"CLAUDE.md": f"See @{path} now\n"})
                    (row,) = import_rows(audit.audit(root))
                    self.assertIn(f"ends in ',' and {self.NOT_BELOW}", row[2])

    def test_an_import_that_names_a_folder_is_a_warning_and_never_named_as_loading(self) -> None:
        # Each form an import is read in: placed, of an unknown or a never loading ending, and not placed.
        folders = ("docs", "docs/", "./docs/sub", "v1.2/", "docs.png", ".", "Design\\ Docs")
        for path, line in [(path, "See {} now\n") for path in folders] + [("docs/sub", "> See {}\n")]:
            with self.subTest(path=path, line=line):
                files = dict.fromkeys(("docs/sub/a.md", "v1.2/a.md", "docs.png/a.md", "Design Docs/README.md"), "x")
                rows = claude_code_rows({"CLAUDE.md": line.format(f"@{path}"), **files})
                expected = (
                    f"Import @{path} names a folder, and Claude Code loads nothing for one; name each file to import"
                )
                self.assertEqual([("WARNING", expected)], [(row[0], row[3]) for row in rows if row[1] != "limitation"])

    def test_an_import_of_a_folder_whose_path_markup_leaves_unknown_is_named_as_unknown_alone(self) -> None:
        rows = claude_code_rows({"CLAUDE.md": "See **@docs/** now\n", "docs/a.md": "x"})
        self.assertEqual([("INFO", "limitation")], [row[:2] for row in rows])

    def test_a_file_named_beside_a_folder_is_the_one_named_as_loading(self) -> None:
        rows = claude_code_rows({"CLAUDE.md": "See @docs and @docs/a.md and @maintainer now\n", "docs/a.md": "x"})
        self.assertEqual(["INFO", "WARNING"], [row[0] for row in rows])
        self.assertTrue(rows[0][3].startswith("Imports @docs/a.md, @maintainer; imported files load"), rows)

    def test_a_mark_after_a_folder_named_as_a_markdown_file_is_never_said_to_load(self) -> None:
        rows = claude_code_rows({"CLAUDE.md": "See @docs/guide.md, now\n", "docs/guide.md/a.md": "x"})
        self.assertEqual(
            ["Import @docs/guide.md, names no file, with or without the ',' it ends with, so nothing loads for it"],
            [row[3] for row in rows],
        )

    def test_a_folder_outside_the_repository_is_not_looked_at(self) -> None:
        for path in ("~/docs", "/docs", "../"):
            with self.subTest(path=path):
                rows = claude_code_rows({"CLAUDE.md": f"See @{path} now\n"})
                self.assertEqual(["INFO"], [row[0] for row in rows])

    @LINKABLE
    def test_an_import_of_a_link_to_a_folder_is_a_folder_only_inside_the_repository(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root, outside = Path(temporary) / "root", Path(temporary) / "outside"
            outside.mkdir()
            _write_fixture(root, {"CLAUDE.md": "See @links/in and @links/out now\n", "docs/a.md": "x"})
            (root / "links").mkdir()
            (root / "links/in").symlink_to(root / "docs", target_is_directory=True)
            (root / "links/out").symlink_to(outside, target_is_directory=True)
            messages = [finding.message for finding in audit.check_claude_code(root) if finding.path == "CLAUDE.md"]
        self.assertEqual(2, len(messages), messages)
        self.assertTrue(messages[0].startswith("Imports @links/out; "), messages)
        self.assertTrue(messages[1].startswith("Import @links/in names a folder, "), messages)

    def test_an_import_holding_a_control_character_is_not_examined_and_is_named_escaped(self) -> None:
        # NUL raises ValueError from a stat, and ESC would reach the reader's terminal: neither path is probed, and
        # every line names it with its characters escaped, the unknown one's line too.
        text = "See @a\x00b.md and @c\x1b[31m.md and @d\x85e.md\n"
        self.assertEqual(["a\x00b.md", "d\x85e.md"], audit.claude_imports(text))
        rows = claude_code_rows({"CLAUDE.md": text})
        self.assertEqual(
            [
                UNKNOWN_IMPORTS.format("@c\\x1b, @c\\x1b[31m.md"),
                "Imports @a\\x00b.md, @d\\x85e.md; imported files load together with this file, so they organize it "
                "without reducing its context cost",
                *(
                    f"Import @{name} names a path holding a control character or a line separator, so it was not "
                    "examined and whether it loads is unknown"
                    for name in ("a\\x00b.md", "d\\x85e.md")
                ),
            ],
            [row[3] for row in rows],
        )
        self.assertEqual([], [row for row in rows if flat_text.LINE_UNSAFE.search(row[3])])

    def test_an_import_resolves_from_the_file_that_holds_it(self) -> None:
        self.assertEqual(
            [
                "Imports @rules.md; imported files load together with this file, so they organize it without "
                "reducing its context cost"
            ],
            [row[3] for row in claude_code_rows({".claude/CLAUDE.md": "@rules.md\n", ".claude/rules.md": "x"})],
        )

    def test_each_rule_is_unconditional_or_scoped_by_its_paths(self) -> None:
        self.assertEqual(
            [
                ("INFO", "claude-memory", ".claude/rules/api.md", "Rule scoped to src/api/**/*.ts, lib/**"),
                ("INFO", "claude-memory", ".claude/rules/frontend/ui.md", "Rule scoped to src/ui/**"),
                ("INFO", "claude-memory", ".claude/rules/testing.md", "Rule without paths: loads at launch"),
                ("INFO", "claude-memory", ".claude/rules/titled.md", "Rule without paths: loads at launch"),
                ("ERROR", "claude-memory", ".claude/rules/zz.md", "Could not read, so the rule was not checked"),
            ],
            claude_code_rows(
                {
                    ".claude/rules/api.md": '---\npaths:\n  - "src/api/**/*.ts"\n  - lib/**\n---\n\nUse REST.\n',
                    ".claude/rules/frontend/ui.md": "---\npaths: src/ui/**\n---\n\nUse tabs.\n",
                    ".claude/rules/testing.md": "# Testing\n\nRun pytest.\n",
                    ".claude/rules/titled.md": "---\ndescription: Titled.\n---\n",
                    ".claude/rules/zz.md": UNDECODABLE,
                }
            ),
        )

    # Each style YAML writes a one-line text in, given the text. The first two are plain, whose text YAML may read as
    # another type, and the rest are text whatever they hold.
    PLAIN_STYLES: ClassVar[dict[str, str]] = {"plain": "{}", "plain on the next line": "\n  {}"}
    TEXT_STYLES: ClassVar[dict[str, str]] = {
        "single-quoted": "'{}'",
        "double-quoted": '"{}"',
        "double-quoted on the next line": '\n  "{}"',
        **{
            f"block {header}": f"{header}\n  {{}}" for header in ("|", "|-", "|+", "|2", "|2-", "|-2", ">", ">-", ">2-")
        },
    }
    PATHS_NEITHER_FORM = (
        "paths should be a YAML list or a comma-separated string of glob patterns on one line, each of them named, as "
        "the memory page gives it"
    )

    def paths_row(self, written: str) -> tuple[str, str]:
        """The severity and message of the one finding on a rule whose paths value is `written`."""
        ((severity, check, path, message),) = claude_code_rows(
            {".claude/rules/ui.md": f"---\npaths: {written}\n---\n\nUse tabs.\n"}
        )
        self.assertEqual(("claude-memory", ".claude/rules/ui.md"), (check, path))
        return severity, message

    def test_a_comma_separated_paths_string_scopes_a_rule_to_each_of_its_globs_in_every_style(self) -> None:
        for text, shown in (
            ("src/ui/**, lib/*.ts", "src/ui/**, lib/*.ts"),
            ("src/ui/**,lib/*.ts", "src/ui/**, lib/*.ts"),
            ("src/ui/**", "src/ui/**"),
            ("src/*.{ts}, lib/**", "src/*.{ts}, lib/**"),
            ("a}, lib/**", "a}, lib/**"),
            ("true, 42", "true, 42"),
        ):
            for style, form in (self.PLAIN_STYLES | self.TEXT_STYLES).items():
                with self.subTest(text=text, style=style):
                    self.assertEqual(("INFO", f"Rule scoped to {shown}"), self.paths_row(form.replace("{}", text)))
        for written in (
            "src/ui/**,lib/*.ts  # both",
            "src/ui/**,\n  lib/*.ts",
            ">\n  src/ui/**,\n  lib/*.ts",
            ">2-\n  src/ui/**,\n  lib/*.ts",
        ):
            with self.subTest(written=written):
                self.assertEqual(("INFO", "Rule scoped to src/ui/**, lib/*.ts"), self.paths_row(written))
        for written, shown in (
            ("'photos \\[2024/**, lib/**'", "photos \\[2024/**, lib/**"),
            ("'docs/a\\\\,lib/**'", "docs/a\\\\, lib/**"),
        ):
            with self.subTest(written=written):
                self.assertEqual(("INFO", f"Rule scoped to {shown}"), self.paths_row(written))

    def test_a_paths_string_whose_comma_may_separate_nothing_is_named_whole_in_every_style(self) -> None:
        # The memory page does not say whether such a comma separates two globs, so neither reading is claimed.
        unsaid = (
            "; the memory page does not say how a comma inside braces or brackets, or after a backslash, is split in a "
            "string, so its globs are not named; write them as a YAML list"
        )
        for text in ("src/*.{ts,tsx}", "lib/**, src/{{a},b}/**", "src/[a,b]*.md", "docs/a\\,b.md", "docs/{a\\,b}.md"):
            for style, form in (self.PLAIN_STYLES | self.TEXT_STYLES).items():
                # A backslash starts an escape in a double-quoted text.
                written = form.replace("{}", text.replace("\\", "\\\\") if "double" in style else text)
                shown = text.replace("\\", "\\\\")  # as listed_names quotes a name that holds a comma
                with self.subTest(text=text, style=style):
                    self.assertEqual(("INFO", f'Rule scoped by the string "{shown}"{unsaid}'), self.paths_row(written))

    def test_paths_that_name_no_glob_or_hold_an_empty_entry_are_warned_of_in_every_style(self) -> None:
        for text in ("src/**,", "src/**, , lib/**", "src/**,,lib/**"):
            for style, form in (self.PLAIN_STYLES | self.TEXT_STYLES).items():
                with self.subTest(text=text, style=style):
                    self.assertEqual(("WARNING", self.PATHS_NEITHER_FORM), self.paths_row(form.replace("{}", text)))
        for style, form in self.TEXT_STYLES.items():
            for text in ("", ",", ", lib/**"):
                with self.subTest(text=text, style=style):
                    self.assertEqual(("WARNING", self.PATHS_NEITHER_FORM), self.paths_row(form.replace("{}", text)))
        for written in ("", "[]", '["src/**", ""]', "\n  a: b"):
            with self.subTest(written=written):
                self.assertEqual(("WARNING", self.PATHS_NEITHER_FORM), self.paths_row(written))

    def test_a_paths_string_that_keeps_a_line_break_is_warned_of(self) -> None:
        for body in ("a/**\n  b/**", "a/**,\n  b/**", "a/{b,\n  c}/**"):
            for header in ("|", "|-", "|+", "|2-"):
                with self.subTest(header=header, body=body):
                    self.assertEqual(("WARNING", self.PATHS_NEITHER_FORM), self.paths_row(f"{header}\n  {body}"))

    def test_plain_paths_yaml_reads_as_another_type_name_no_glob_and_the_same_text_quoted_does(self) -> None:
        for kind, texts in {
            "a boolean": ("true", "False", "TRUE", "yes", "No", "on", "OFF", "y", "N"),
            "a number": (
                *("0", "42", "-1", "+7", "1_000", "0b101", "0o17", "017", "0xFF", "1:30", "1.5", "1.", ".5", "-1.5e3"),
                *("1e3", "1:30.5", ".inf", "-.INF", ".nan"),
            ),
            "a date": ("2026-01-02", "2026-1-2", "2026-01-02T03:04:05Z", "2026-01-02 03:04:05.5 +01:00"),
        }.items():
            for text in texts:
                for style, form in self.PLAIN_STYLES.items():
                    with self.subTest(text=text, style=style):
                        self.assertEqual(
                            (
                                "WARNING",
                                "The audit could not read paths as YAML text, so the rule's scope was not checked: a "
                                f"YAML reader may read it as {kind}; quote each glob pattern YAML does not read as "
                                "text",
                            ),
                            self.paths_row(form.replace("{}", text)),
                        )
            for style, form in self.TEXT_STYLES.items():
                with self.subTest(text=texts[0], style=style):
                    self.assertEqual(
                        ("INFO", f"Rule scoped to {texts[0]}"), self.paths_row(form.replace("{}", texts[0]))
                    )
        for text in (
            "truely",
            "TrUe",
            "42a",
            "1.2.3",
            ".",
            "..",
            "v1",
            "0xG",
            "2026-01",
            "2026-01-02-notes",
            "_",
            "e3",
            "yes/**",
        ):
            for style, form in self.PLAIN_STYLES.items():
                with self.subTest(text=text, style=style):
                    self.assertEqual(("INFO", f"Rule scoped to {text}"), self.paths_row(form.replace("{}", text)))

    def test_plain_paths_yaml_reads_as_null_name_no_glob_and_the_same_text_quoted_does(self) -> None:
        for text in ("null", "Null", "NULL", "~"):
            for style, form in self.PLAIN_STYLES.items():
                with self.subTest(text=text, style=style):
                    self.assertEqual(("WARNING", self.PATHS_NEITHER_FORM), self.paths_row(form.replace("{}", text)))
        for style, form in self.TEXT_STYLES.items():
            with self.subTest(style=style):
                self.assertEqual(("INFO", "Rule scoped to null"), self.paths_row(form.replace("{}", "null")))

    def test_a_paths_value_yaml_does_not_read_as_text_is_given_no_scope(self) -> None:
        for written, reason in (
            ("**/*.ts", "an alias is not supported"),
            ("**/*.ts, lib/**", "an alias is not supported"),
            ("{src,lib}/**", "a flow mapping is not supported"),
            ("!src/**", "a tag is not supported"),
            ("[src/**, {a}]", "a flow sequence item is not a scalar"),
            ("src/\a**", "a line holds U+0007, which YAML forbids"),
        ):
            with self.subTest(written=written):
                self.assertEqual(
                    (
                        "WARNING",
                        f"The audit could not read paths as YAML text, so the rule's scope was not checked: paths: "
                        f"{reason}; quote each glob pattern YAML does not read as text",
                    ),
                    self.paths_row(written),
                )
        # A value no reading of its lines gives as text is the ERROR every frontmatter entry has, and names no scope.
        for written, reason in (
            ("src/** # one\n  lib/**", "a comment ends a plain value, so the lines after it belong to no key"),
            ("src/**,\n  lib: x", "a plain value holding ': ' or ending in ':' is a mapping; quote it"),
            ('"src/**', "a double-quoted value is not closed"),
        ):
            with self.subTest(written=written):
                rows = claude_code_rows({".claude/rules/ui.md": f"---\npaths: {written}\n---\n\nUse tabs.\n"})
                self.assertEqual(
                    [
                        ("ERROR", f"Frontmatter entry cannot be read as YAML: paths: {reason}"),
                        (
                            "WARNING",
                            "The audit could not read paths as YAML text, so the rule's scope was not checked: "
                            f"paths: {reason}; quote each glob pattern YAML does not read as text",
                        ),
                    ],
                    [(severity, message) for severity, _, _, message in rows],
                )

    def test_a_glob_holding_a_comma_reads_as_one_of_a_rule_s_paths(self) -> None:
        rule = '---\npaths:\n  - "src/**/*.{ts, tsx}"\n  - lib/**\n---\n\nUse REST.\n'
        self.assertEqual(
            [("INFO", "claude-memory", ".claude/rules/api.md", 'Rule scoped to "src/**/*.{ts, tsx}", lib/**')],
            claude_code_rows({".claude/rules/api.md": rule}),
        )

    def test_a_rule_whose_frontmatter_line_a_lone_cr_ends_is_not_checked_and_given_no_scope(self) -> None:
        # The memory page states no line-ending rule, and loads a rule whose frontmatter it cannot parse as one with no
        # paths, so whether Claude Code reads the paths here is unknown: no scope is claimed either way, and the
        # Codex reason, which does not read .claude/rules, is not given.
        self.assertEqual(
            [
                (
                    "ERROR",
                    "claude-memory",
                    f".claude/rules/{name}.md",
                    f"Frontmatter line {number} ends with a carriage return alone, and the memory page does not say "
                    "how Claude Code reads one, so whether the rule loads at launch or by its paths was not checked; "
                    "end the line with LF or CRLF",
                )
                for name, number in (("closing", 3), ("opening", 1))
            ],
            claude_code_rows(
                {
                    ".claude/rules/opening.md": b"---\rpaths:\n  - src/**\n---\n\nUse REST.\n",
                    ".claude/rules/closing.md": b"---\npaths: [src/**]\n---\rUse REST.\n",
                }
            ),
        )

    def test_a_dot_claude_md_is_the_one_the_behavioral_checks_read(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _write_fixture(root, {".claude/CLAUDE.md": MAINTAINED_CLAUDE})
            result = audit.audit(root)
        self.assertEqual("conforming", result.authority)
        self.assertEqual({".claude/CLAUDE.md"}, {f.path for f in result.findings if f.check == "behavioral"})


def skill_md(name: str, description: str = "Does a thing. Use it when asked.", extra: str = "", body: str = "") -> str:
    return f"---\nname: {name}\ndescription: {description}\n{extra}---\n\n{body}\n"


LINE_ENDS = ("\n", "\r\n", "\r")


# The documents the readings before the port were gated on, each with what Claude Code 2.1.332 loads and the reading:
# each form, a form beside another line naming its path, and each change that breaks one of its conditions.
FORM_ROWS: list[tuple[str, list[str], audit.ClaudeImports]] = [
    # The rows of the issues the gates were added for.
    ("- item\nUse `cat @x.md` here\n===\n", [], audit.ClaudeImports([], ["x.md"])),
    ("\n- a\nUse `cat @x.md` here\n===\n", [], audit.ClaudeImports([], ["x.md"])),
    ('# Title\n<img src="logo.png">\n@AGENTS.md\n', [], audit.ClaudeImports([], ["AGENTS.md"], ["AGENTS.md"])),
    ("---\n<span>\n@x.md\n", [], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("# Heading\n<span>\n@missed.md\n", [], audit.ClaudeImports([], ["missed.md"], ["missed.md"])),
    ("- \nRun `cat @x.md` now\n", [], audit.ClaudeImports([], ["x.md"])),
    ("-\n-\t\nRun `cat @x.md` now\n", [], audit.ClaudeImports([], ["x.md"])),
    # A form beside another line that names the same path.
    (
        "- \nRun `cat @x.md now`\n\n# T\n  <!-- c -->\n2. Run `cat @x.md now`\n",
        ["x.md"],
        audit.ClaudeImports([], ["x.md"], ["x.md"]),
    ),
    (
        "- item\nUse `cat @x.md now` here\n===\n\n# T\n  <!-- c -->\n2. Run `cat @x.md now`\n",
        ["x.md"],
        audit.ClaudeImports([], ["x.md"], ["x.md"]),
    ),
    (
        "# T\n  <!-- c -->\n2. Run `cat @x.md now`\n\n- \nRun `cat @x.md now`\n",
        ["x.md"],
        audit.ClaudeImports([], ["x.md"], ["x.md"]),
    ),
    (
        "# T\n  <!-- c -->\n2. Run `cat @x.md now`\n\n- item\nUse `cat @x.md now` here\n===\n",
        ["x.md"],
        audit.ClaudeImports([], ["x.md"], ["x.md"]),
    ),
    (
        '# Title\n<img src="logo.png">\n@x.md\n\nText\n    <div>\n@x.md\n',
        ["x.md"],
        audit.ClaudeImports([], ["x.md"], ["x.md"]),
    ),
    (
        'Text\n    <div>\n@x.md\n\n# Title\n<img src="logo.png">\n@x.md\n',
        ["x.md"],
        audit.ClaudeImports([], ["x.md"], ["x.md"]),
    ),
    ("# T\n<span>\n@x.md\n\n<b>\n<!--\n\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    (
        "# T\n<span>\n@x.md\n\n# T\n  <!-- c -->\n2. Run `cat @x.md now`\n",
        ["x.md"],
        audit.ClaudeImports([], ["x.md"], ["x.md"]),
    ),
    (
        "# T\n  <!-- c -->\n2. Run `cat @x.md now`\n\n# T\n<span>\n@x.md\n",
        ["x.md"],
        audit.ClaudeImports([], ["x.md"], ["x.md"]),
    ),
    (
        '---\n# H #\n<b a="x > y">\nsee @n1.md\n \n # H\n<b  >\n<!--\n\n- @n8.md\nsee @n1.md\n',
        ["n8.md", "n1.md"],
        audit.ClaudeImports([], ["n1.md", "n8.md"], ["n1.md", "n8.md"]),
    ),
    ("- \nRun `cat @x.md now`\n\nSee @*x.md*\n", [], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("- \nRun `cat @x.md now`\n\nSee @x\\_y.md\n", ["x"], audit.ClaudeImports([], ["x.md", "x", "x_y.md"], ["x.md"])),
    ("- \nRun `cat @x.md now`\nand `cat @x.md now`\n", [], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("# T\n<span>\n@x.md\n@x.md\n", [], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("- \nRun `cat @x.md now`\nsee @y.md\n", ["y.md"], audit.ClaudeImports([], ["x.md", "y.md"], ["x.md", "y.md"])),
    ("- \nRun `cat @x.md now`\n\nSee @x.md.bak\n", [], audit.ClaudeImports([], ["x.md"], ["x.md"], ["x.md.bak"])),
    # A list item's lazy line under a setext underline, after each marker.
    ("* item\nUse `cat @x.md` here\n===\n", [], audit.ClaudeImports([], ["x.md"])),
    ("+ item\nUse `cat @x.md` here\n===\n", [], audit.ClaudeImports([], ["x.md"])),
    ("1. item\nUse `cat @x.md` here\n===\n", [], audit.ClaudeImports([], ["x.md"])),
    ("2) item\nUse `cat @x.md` here\n===\n", [], audit.ClaudeImports([], ["x.md"])),
    ("999999999. item\nUse `cat @x.md` here\n===\n", [], audit.ClaudeImports([], ["x.md"])),
    ("- `cat @a.md` item\nsee @b.md\n= \n", ["b.md"], audit.ClaudeImports([], ["a.md", "b.md"], ["b.md"])),
    # A lone tag after each kind of heading or break.
    ("# T\n<span>\n@x.md\n", [], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("# T\n<br/>\n@x.md\n", [], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("# T\n</span>\n@x.md\n", [], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("# T\n<x_y a=1>\n@x.md\n", [], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ('# T\n<img src="logo.png">\n@x.md\n', [], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ('# T\n<img src="logo.png" alt="Logo">\n@x.md\n', [], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("# T\n<a href='x' title=y data-x>\n@x.md\n", [], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ('# T\n<SPAN CLASS="a" />\n@x.md\n', [], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("## T\n<span>\n@x.md\n", [], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("***\n<span>\n@x.md\n", [], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("___\n<span>\n@x.md\n", [], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("Title\n===\n<span>\n@x.md\n", [], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ('Title\n---\n<img src="logo.png">\n@AGENTS.md\n', [], audit.ClaudeImports([], ["AGENTS.md"], ["AGENTS.md"])),
    (
        "Text\n\n***\n<span>\nsee @x.md\nand @y.md\n\n@z.md\n",
        ["z.md"],
        audit.ClaudeImports([], ["x.md", "y.md", "z.md"], ["x.md", "y.md", "z.md"]),
    ),
    ("# T\n<span>\n>@x.md\n", [], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    # The lines after a run of empty items.
    (
        "1.\n2)\t\n+\nRun `cat @x.md` now\nthen @y.md\n",
        ["y.md"],
        audit.ClaudeImports([], ["x.md", "y.md"], ["y.md"]),
    ),
    # An item that breaks one condition of the setext form.
    ("Text\n- item\nUse `cat @x.md` here\n===\n", [], audit.ClaudeImports([], ["x.md"])),
    ("  - item\nUse `cat @x.md` here\n===\n", [], audit.ClaudeImports([], ["x.md"])),
    ("- item\nUse `cat\t@x.md` here\n===\n", [], audit.ClaudeImports([], ["x.md"])),
    ("- `cat @x.md` item\n===\n", [], audit.ClaudeImports([], ["x.md"])),
    ("- item\nUse `cat @x.md` here\n===\t\n", [], audit.ClaudeImports([], ["x.md"])),
    ("- item\nUse `cat @x.md` here\n---\n", [], audit.ClaudeImports([], ["x.md"])),
    ("- item\nUse `cat @x.md` # here\n===\n", [], audit.ClaudeImports([], ["x.md"])),
    ("- item\nUse `cat @x.md` ~ here\n===\n", [], audit.ClaudeImports([], ["x.md"])),
    ("- item\nUse `cat @x.md` * here\n===\n", [], audit.ClaudeImports([], ["x.md"])),
    ("- item\nUse `cat @x.md` = here\n===\n", [], audit.ClaudeImports([], ["x.md"])),
    ("- item\nUse `cat @x.md` < here\n===\n", [], audit.ClaudeImports([], ["x.md"])),
    ("- item\nUse `cat @x.md` > here\n===\n", [], audit.ClaudeImports([], ["x.md"])),
    ("- item\nUse `cat @x.md` | here\n===\n", [], audit.ClaudeImports([], ["x.md"])),
    ("- item\nUse `cat @x.md` -- here\n===\n", [], audit.ClaudeImports([], ["x.md"])),
    ("- item\nUse `cat @x.md` __ here\n===\n", [], audit.ClaudeImports([], ["x.md"])),
    ("- item\nUse `cat @x.md`  here\n===\n", [], audit.ClaudeImports([], ["x.md"])),
    # A line after an empty item that breaks one condition of the form.
    ("- a\n- \nRun `cat @x.md` now\n", [], audit.ClaudeImports([], ["x.md"])),
    (" - \nRun `cat @x.md` now\n", [], audit.ClaudeImports([], ["x.md"])),
    ("- \n7 runs `cat @x.md` now\n", [], audit.ClaudeImports([], ["x.md"])),
    ("- \nRun\t`cat @x.md` now\n", [], audit.ClaudeImports([], ["x.md"])),
    ("Text\n- \nRun `cat @x.md` now\n", [], audit.ClaudeImports([], ["x.md"])),
    # A lone tag that breaks one condition of the form.
    ("Text\n***\n<span>\n@x.md\n", [], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("Text\n<span>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("  # T\n<span>\n@x.md\n", [], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("Two\nlines\n===\n<span>\n@x.md\n", [], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("Title #\n===\n<span>\n@x.md\n", [], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("# T\n<span>\n<!-- c -->\n@x.md\n", [], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("# T\n<span>\n@x.md\tsee\n", [], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("# T\n<span>\n@x.md\n\t\n@y.md\n", ["y.md"], audit.ClaudeImports([], ["x.md", "y.md"], ["x.md", "y.md"])),
    ("# T\n<span>\n```\n@x.md\n", [], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("<!-- c -->\n<span>\n@x.md\n", [], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    # A tag Claude Code's lexer does not read as one.
    ('# T\n<img src="a"alt="b">\n@x.md\n', ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ('# T\n<img src="a"alt="b">\n>@x.md\n', ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ('# T\n<a href="x" / >\n@x.md\n', ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ('# T\n<a href="x" / >\n>@x.md\n', ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("# T\n<img alt='it's'>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("# T\n<img alt='it's'>\n>@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("# T\n<span =x>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("# T\n<span =x>\n>@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("# T\n<span @x.md>\n@y.md\n", ["y.md"], audit.ClaudeImports([], ["x.md", "y.md"], ["y.md"])),
    # A raw text element's name after a heading.
    ("# T\n</pre>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("# T\n</script>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("# T\n</style>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("# T\n</textarea>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("# T\n</PRE>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("# T\n</prefix>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("# T\n<prefix>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("# T\n<scripts>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("***\n</pre>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("***\n</script>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("***\n</style>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("***\n</textarea>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("***\n</PRE>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("***\n</prefix>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("***\n<prefix>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("***\n<scripts>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("Title\n===\n</pre>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("Title\n===\n</script>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("Title\n===\n</style>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("Title\n===\n</textarea>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("Title\n===\n</PRE>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("Title\n===\n</prefix>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("Title\n===\n<prefix>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("Title\n===\n<scripts>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("Title\n---\n</pre>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("Title\n---\n</script>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("Title\n---\n</style>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("Title\n---\n</textarea>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("Title\n---\n</PRE>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("Title\n---\n</prefix>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("Title\n---\n<prefix>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("Title\n---\n<scripts>\n@x.md\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("# T\n<pre>\n@x.md\n", [], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("# T\n<style>\n@x.md\n", [], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    # A form in code, HTML, or a comment.
    ("```\n- \nRun `cat @x.md` now\n", [], audit.ClaudeImports([])),
    ("<pre>\n- item\nUse `cat @x.md` here\n===\n</pre>\n", [], audit.ClaudeImports([], ["x.md"])),
    ("<!--\n# T\n<span>\n@x.md\n-->\n", [], audit.ClaudeImports([])),
    ("<!-- c -->\n- \nRun `cat @x.md` now\n", [], audit.ClaudeImports([], ["x.md"])),
    # Adjoining forms.
    (
        "- \nRun `cat @x.md` now\n\n- item\nUse `cat @y.md` here\n===\n",
        [],
        audit.ClaudeImports([], ["x.md", "y.md"]),
    ),
    (
        "# T\n<span>\n@x.md\n\n- \nRun `cat @y.md` now\n",
        [],
        audit.ClaudeImports([], ["x.md", "y.md"], ["x.md"]),
    ),
    # A path read raw from a list item's code span, beside markup that may pair it otherwise.
    ("- \nRun @x.md now\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("- \nRun `cat` @x.md now\n", ["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ("- \nRun `cat @x.md` now\nsee [c\n", [], audit.ClaudeImports([], ["x.md"])),
    ("- \nRun `cat @x.md` now \\ ok\n", [], audit.ClaudeImports([], ["x.md"])),
    ("- \nRun `cat @x.md` now <b\n", [], audit.ClaudeImports([], ["x.md"])),
    ("- \nRun `cat @x.md` now [b\n", [], audit.ClaudeImports([], ["x.md"])),
    ("- \nRun `a` and `cat @x.md` now\n", [], audit.ClaudeImports([], ["x.md"])),
    ("- \nRun ``cat @x.md`` now\n", [], audit.ClaudeImports([], ["x.md", "x.md``"])),
    ("- \nRun `cat @x.md` now\nsee `b` [c\n", [], audit.ClaudeImports([], ["x.md"])),
    (
        "- item\nUse `cat @x.md` here\n===\n\n- \nRun `a` and `b` @y.md\n",
        ["y.md"],
        audit.ClaudeImports([], ["x.md", "y.md"], ["y.md"]),
    ),
    ("- \nRun `cat\nnow @x.md` here\n", [], audit.ClaudeImports([], ["x.md"])),
]

# The forms front matter decides, each with what Claude Code loads and the reading, with line feeds or carriage returns
# and line feeds, and with lone carriage returns, where Claude Code's loader, whose split needs a line feed, takes off
# no front matter.
FRONT_MATTER_FORM_ROWS: list[
    tuple[str, tuple[list[str], audit.ClaudeImports], tuple[list[str], audit.ClaudeImports]]
] = [
    (
        "---\n- item\nUse `cat --- @x.md` here\n===\n",
        ([], audit.ClaudeImports([], ["x.md"])),
        ([], audit.ClaudeImports([], ["x.md"])),
    ),
    (
        "---\n\n- \nRun `cat --- @x.md` now\n",
        ([], audit.ClaudeImports([], never=["x.md`"])),
        ([], audit.ClaudeImports([], ["x.md"])),
    ),
    (
        "---\n\n-\t\nRun `git log --- @x.md` now\n",
        ([], audit.ClaudeImports([], never=["x.md`"])),
        ([], audit.ClaudeImports([], ["x.md"])),
    ),
    (
        '---\n\n# T\n<img src="logo.png">\n---\n>@x.md\n',
        (["x.md"], audit.ClaudeImports([], ["x.md"], ["x.md"])),
        ([], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ),
    (
        "---\n\n***\n<span>\n---\n@x.md\n",
        (["x.md"], audit.ClaudeImports(["x.md"])),
        ([], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ),
    (
        "---\n<span>\n---\n@x.md\n",
        (["x.md"], audit.ClaudeImports(["x.md"])),
        ([], audit.ClaudeImports([], ["x.md"], ["x.md"])),
    ),
    (
        "\ufeff---\nk: v\n---\n\n- \nRun `cat @x.md` now\n",
        ([], audit.ClaudeImports([], ["x.md"])),
        ([], audit.ClaudeImports([], ["x.md"])),
    ),
]


def assert_matches_loads(case: unittest.TestCase, loads: list[str], reading: audit.ClaudeImports) -> None:
    """Every path the reading names as loading, as often, Claude Code loads, and every path it loads is named as
    loading or as unknown."""
    case.assertFalse(Counter(reading.loaded) - Counter(loads))
    case.assertLessEqual(set(loads), {*reading.loaded, *reading.unknown})


class ClaudeImportFormTests(unittest.TestCase):
    """The forms in which the readings before the port read a CLAUDE.md otherwise than Claude Code's lexer, each read
    with no path placed that Claude Code does not load and every path it loads placed or named unknown, in each
    line-end form."""

    def test_each_form_is_read_as_claude_code_loads_it(self) -> None:
        for text, loads, expected in FORM_ROWS:
            assert_matches_loads(self, loads, expected)
            for end in LINE_ENDS:
                with self.subTest(text=text, end=end):
                    self.assertEqual(expected, audit.read_claude_imports(text.replace("\n", end)))

    def test_a_form_front_matter_ends_inside_is_read_as_claude_code_loads_it(self) -> None:
        for text, line_feeds, carriage_returns in FRONT_MATTER_FORM_ROWS:
            for end, (loads, expected) in (("\n", line_feeds), ("\r\n", line_feeds), ("\r", carriage_returns)):
                with self.subTest(text=text, end=end):
                    assert_matches_loads(self, loads, expected)
                    self.assertEqual(expected, audit.read_claude_imports(text.replace("\n", end)))


def runtime_rows(files: dict[str, str | bytes], checks: tuple[str, ...]) -> list[tuple[str, str, str | None, str]]:
    """The findings of the named checks in the skill and agent check of a fixture."""
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        _write_fixture(root, files)
        return [row for row in _finding_rows(audit.check_copilot_configuration(root, {})) if row[1] in checks]


SKILL_CHECKS = ("agent-skill", "claude-skill", "codex-skill")
USER_ONLY = "disable-model-invocation: true\n"


class RuntimeSkillAndAgentTests(unittest.TestCase):
    """Skills under .claude/skills and .agents/skills, and agents under .claude/agents, are judged by the rules of the
    runtimes that read their folders."""

    def test_the_agent_skills_field_requirements_hold_in_both_folders_but_not_in_github_skills(self) -> None:
        long = "x" * 1025
        files: dict[str, str | bytes] = {}
        for folder in (".claude/skills", ".agents/skills", ".github/skills"):
            files[f"{folder}/claude-helper/SKILL.md"] = skill_md("claude-helper", "Formats <b>bold</b> text.")
            files[f"{folder}/long/SKILL.md"] = skill_md("long", long)
            files[f"{folder}/fine/SKILL.md"] = skill_md("fine", "Mentions claude and a < b comparison.")
        expected = []
        for folder in (".claude/skills", ".agents/skills"):
            expected += [
                (
                    "ERROR",
                    "agent-skill",
                    f"{folder}/claude-helper/SKILL.md",
                    "Skill name contains the reserved word 'claude'",
                ),
                ("ERROR", "agent-skill", f"{folder}/claude-helper/SKILL.md", "Skill description contains an XML tag"),
                ("ERROR", "agent-skill", f"{folder}/long/SKILL.md", "Skill description is 1025 characters, over 1024"),
            ]
        self.assertEqual(expected, runtime_rows(files, SKILL_CHECKS))

    def test_a_name_over_64_characters_is_an_error(self) -> None:
        name = "a" * 65
        self.assertEqual(
            [("ERROR", "agent-skill", f".claude/skills/{name}/SKILL.md", "Skill name is over 64 characters")],
            runtime_rows({f".claude/skills/{name}/SKILL.md": skill_md(name)}, SKILL_CHECKS),
        )

    def test_a_claude_skill_reading_arguments_needs_an_argument_hint(self) -> None:
        files: dict[str, str | bytes] = {
            ".claude/skills/bare/SKILL.md": skill_md("bare", body="Review $ARGUMENTS."),
            ".claude/skills/hinted/SKILL.md": skill_md("hinted", extra='argument-hint: "<pr>"\n', body="$ARGUMENTS"),
            ".claude/skills/none/SKILL.md": skill_md("none", body="No arguments."),
            ".agents/skills/codex/SKILL.md": skill_md("codex", body="Review $ARGUMENTS."),
        }
        self.assertEqual(
            [
                (
                    "WARNING",
                    "claude-skill",
                    ".claude/skills/bare/SKILL.md",
                    "Skill reads $ARGUMENTS but gives no argument-hint, so Claude Code's autocomplete shows no "
                    "expected arguments",
                )
            ],
            [row for row in runtime_rows(files, SKILL_CHECKS) if row[1] == "claude-skill"],
        )

    def test_a_claude_skill_whose_frontmatter_line_a_lone_cr_ends_is_not_judged_for_an_argument_hint(self) -> None:
        # Its frontmatter is refused, so its argument-hint was never read: the skill is read as written, where
        # universal newlines would hand the body check a frontmatter closed after the CR made a line feed.
        files: dict[str, str | bytes] = {
            ".claude/skills/lone/SKILL.md": b'---\nname: lone\rdescription: d\nargument-hint: "<pr>"\n---\n'
            b"$ARGUMENTS\n",
        }
        self.assertEqual([], [row for row in runtime_rows(files, SKILL_CHECKS) if row[1] == "claude-skill"])

    def test_a_user_only_codex_skill_needs_the_policy_file_that_stops_implicit_invocation(self) -> None:
        warning = (
            "Skill is user-only (disable-model-invocation: true), which Codex does not read; without "
            "agents/openai.yaml setting policy.allow_implicit_invocation: false, Codex may invoke it on its own"
        )
        warns = [("WARNING", ".agents/skills/demo/SKILL.md", warning)]
        off = "allow_implicit_invocation: false"
        cases: dict[str, tuple[dict[str, str | bytes], list[tuple[str, str, str]]]] = {
            "no policy file": ({}, [("WARNING", ".agents/skills/demo/SKILL.md", warning)]),
            "block policy": ({"agents/openai.yaml": "policy:\n  allow_implicit_invocation: false\n"}, []),
            "flow policy": ({"agents/openai.yaml": "interface: {}\npolicy: {allow_implicit_invocation: false}\n"}, []),
            "block policy with CRLF line ends": (
                {"agents/openai.yaml": "policy:\r\n  allow_implicit_invocation: false\r\n"},
                [],
            ),
            "block policy with comments and another key": (
                {
                    "agents/openai.yaml": "policy:  # who starts it\n  other: 1\n"
                    "  allow_implicit_invocation: false  # user\n"
                },
                [],
            ),
            "nested flow key before the direct one": (
                {
                    "agents/openai.yaml": "policy:\n  extra: {allow_implicit_invocation: false}\n"
                    "  allow_implicit_invocation: true\n"
                },
                [("WARNING", ".agents/skills/demo/SKILL.md", warning)],
            ),
            "nested block key": (
                {"agents/openai.yaml": "policy:\n  extra:\n    allow_implicit_invocation: false\n"},
                [("WARNING", ".agents/skills/demo/SKILL.md", warning)],
            ),
            "nested key in a flow policy": (
                {"agents/openai.yaml": "policy: {extra: {allow_implicit_invocation: false}}\n"},
                [("WARNING", ".agents/skills/demo/SKILL.md", warning)],
            ),
            "commented-out key": (
                {"agents/openai.yaml": "policy:\n  # allow_implicit_invocation: false\n  other: 1\n"},
                [("WARNING", ".agents/skills/demo/SKILL.md", warning)],
            ),
            "repeated key, which YAML refuses": (
                {
                    "agents/openai.yaml": "policy:\n  allow_implicit_invocation: false\n"
                    "  allow_implicit_invocation: true\n"
                },
                [("WARNING", ".agents/skills/demo/SKILL.md", warning)],
            ),
            # Whole-document forms a YAML writer emits, each of which settles the key as the plain file does.
            "document start": ({"agents/openai.yaml": f"---\npolicy:\n  {off}\n"}, []),
            "document start and end": ({"agents/openai.yaml": f"---\npolicy:\n  {off}\n...\n"}, []),
            "document start with a comment": ({"agents/openai.yaml": f"--- # metadata\npolicy:\n  {off}\n"}, []),
            "directive and document start": ({"agents/openai.yaml": f"%YAML 1.2\n---\npolicy:\n  {off}\n"}, []),
            "leading comment": ({"agents/openai.yaml": f"# Codex metadata\n\npolicy:\n  {off}\n"}, []),
            "comment between top-level keys": (
                {"agents/openai.yaml": f"interface:\n  display_name: Demo\n# who starts it\npolicy:\n  {off}\n"},
                [],
            ),
            # Flow mappings of scalars, a comment beside or after them.
            "flow policy then a comment line": ({"agents/openai.yaml": f"policy: {{{off}}}\n# done\n"}, []),
            "flow policy with a brace in its comment": (
                {"agents/openai.yaml": f"policy: {{{off}}} # see {{docs}}\n"},
                [],
            ),
            "flow policy with a value of two words": (
                {"agents/openai.yaml": f"policy: {{note: two words, {off}}}\n"},
                [],
            ),
            "flow policy with a quoted value holding a comma": (
                {"agents/openai.yaml": f'policy: {{note: "a, b", {off}}}\n'},
                [],
            ),
            "flow policy with a brace in a quoted value, which the audit does not read": (
                {"agents/openai.yaml": f'policy: {{note: "{{x}}", {off}}}\n'},
                warns,
            ),
            "flow policy with a trailing comma": ({"agents/openai.yaml": f"policy: {{{off}, }}\n"}, []),
            "flow policy with a quoted value holding no comma": (
                {"agents/openai.yaml": f"policy: {{note: 'it''s on', {off}}}\n"},
                [],
            ),
            "flow policy with another item first": ({"agents/openai.yaml": f"policy: {{other: 1, {off}}}\n"}, []),
            # Spellings that set nothing off: a scalar policy, one written twice, a second document, and lines
            # YAML refuses below a flow or block policy.
            "scalar policy": ({"agents/openai.yaml": "policy: on\n"}, warns),
            "flow policy then an indented line": (
                {"agents/openai.yaml": f"policy: {{{off}}}\n  more: 1\n"},
                warns,
            ),
            "flow value holding a mapping indicator": (
                {"agents/openai.yaml": f"policy: {{note: a: b, {off}}}\n"},
                warns,
            ),
            "two policy keys": ({"agents/openai.yaml": f"policy:\n  {off}\npolicy:\n  {off}\n"}, warns),
            "second document": ({"agents/openai.yaml": f"policy:\n  {off}\n---\npolicy:\n  {off}\n"}, warns),
            "policy only in a second document": ({"agents/openai.yaml": f"other: 1\n---\npolicy:\n  {off}\n"}, warns),
            "policy only in a second document after a start": (
                {"agents/openai.yaml": f"---\nother: 1\n---\npolicy:\n  {off}\n"},
                warns,
            ),
            "policy after a document end": ({"agents/openai.yaml": f"other: 1\n...\npolicy:\n  {off}\n"}, warns),
            "no top-level policy": ({"agents/openai.yaml": "interface:\n  display_name: Demo\n"}, warns),
            "empty policy": ({"agents/openai.yaml": "policy:\n"}, warns),
            "policy whose only key is commented out": ({"agents/openai.yaml": f"policy:\n  # {off}\n"}, warns),
            "policy holding only a comment": ({"agents/openai.yaml": "policy: # comment\n"}, warns),
            # Stated limits: forms the audit does not read, which keep the warning.
            "flow policy over several lines": ({"agents/openai.yaml": f"policy: {{\n  {off}\n}}\n"}, warns),
            "another top-level key quoted": (
                {"agents/openai.yaml": f'"interface": {{}}\npolicy:\n  {off}\n'},
                warns,
            ),
            "child indented less than the first": (
                {"agents/openai.yaml": f"policy:\n    other: 1\n  {off}\n"},
                warns,
            ),
            "child starting with a tab": ({"agents/openai.yaml": f"policy:\n\t{off}\n"}, warns),
            "child that is no key": ({"agents/openai.yaml": f"policy:\n  - item\n  {off}\n"}, warns),
            "value continued on the next line": (
                {"agents/openai.yaml": f"policy:\n  {off}\n    continued\n"},
                warns,
            ),
            "policy left on": (
                {"agents/openai.yaml": "policy:\n  allow_implicit_invocation: true\n"},
                [("WARNING", ".agents/skills/demo/SKILL.md", warning)],
            ),
            "unreadable policy": (
                {"agents/openai.yaml": UNDECODABLE},
                [
                    (
                        "ERROR",
                        ".agents/skills/demo/agents/openai.yaml",
                        "Could not read agents/openai.yaml (it is not UTF-8 text), so the skill's invocation policy "
                        "was not checked",
                    )
                ],
            ),
        }
        for name, (extra, expected) in cases.items():
            with self.subTest(name=name):
                files: dict[str, str | bytes] = {".agents/skills/demo/SKILL.md": skill_md("demo", extra=USER_ONLY)}
                files.update({f".agents/skills/demo/{rel}": content for rel, content in extra.items()})
                self.assertEqual(
                    [(severity, "codex-skill", path, message) for severity, path, message in expected],
                    runtime_rows(files, SKILL_CHECKS),
                )

    def test_metadata_codex_refuses_is_an_error_only_where_codex_reads_the_skill(self) -> None:
        files: dict[str, str | bytes] = {}
        for folder in (".agents/skills", ".claude/skills", ".github/skills"):
            files[f"{folder}/listed/SKILL.md"] = skill_md("listed", extra="metadata:\n  - a\n")
            files[f"{folder}/short/SKILL.md"] = skill_md("short", extra="metadata:\n  short-description: [a]\n")
        self.assertEqual(
            [
                (
                    "ERROR",
                    "codex-skill",
                    ".agents/skills/listed/SKILL.md",
                    "Codex does not load the skill: its metadata is not a mapping",
                ),
                (
                    "ERROR",
                    "codex-skill",
                    ".agents/skills/short/SKILL.md",
                    "Codex does not load the skill: its metadata's short-description is not text",
                ),
            ],
            runtime_rows(files, SKILL_CHECKS),
        )

    def test_metadata_in_a_frontmatter_that_cannot_be_read_draws_no_second_finding(self) -> None:
        cases: dict[str, str | bytes] = {
            "undecodable": UNDECODABLE,
            "unterminated": "---\nname: demo\ndescription: D.\nmetadata: text\n",
            "repeated": skill_md("demo", extra="metadata: text\nmetadata: text\n"),
            "an anchor": skill_md("demo", extra="metadata: &m text\n"),
        }
        for name, content in cases.items():
            with self.subTest(name=name):
                self.assertEqual([], runtime_rows({".agents/skills/demo/SKILL.md": content}, SKILL_CHECKS))

    def test_a_shim_of_a_user_only_skill_is_user_only_too(self) -> None:
        rows = runtime_rows(
            {
                ".claude/skills/demo/SKILL.md": skill_md("demo", extra=USER_ONLY),
                ".agents/skills/demo/SKILL.md": skill_md("demo"),
                ".agents/skills/model/SKILL.md": skill_md("model"),
            },
            ("codex-skill",),
        )
        self.assertEqual([".agents/skills/demo/SKILL.md"], [row[2] for row in rows])

    def test_a_shim_whose_description_differs_from_its_skill_is_a_warning(self) -> None:
        self.assertEqual(
            [
                (
                    "WARNING",
                    "codex-skill",
                    ".agents/skills/demo/SKILL.md",
                    "Skill description differs from .claude/skills/demo/SKILL.md, the skill it stands for, so Codex "
                    "and Copilot choose it on other words than Claude Code",
                )
            ],
            runtime_rows(
                {
                    ".claude/skills/demo/SKILL.md": skill_md("demo", "Reviews a pull request."),
                    ".agents/skills/demo/SKILL.md": skill_md("demo", "Reviews a document."),
                    ".claude/skills/same/SKILL.md": skill_md("same", "Same words."),
                    ".agents/skills/same/SKILL.md": skill_md("same", '"Same words."'),
                },
                SKILL_CHECKS,
            ),
        )

    def test_a_claude_code_agent_is_read_with_its_own_fields_and_copilots(self) -> None:
        files: dict[str, str | bytes] = {
            ".claude/agents/reviewer.md": (
                "---\nname: code-review\ndescription: Reviews.\ntarget: invalid\ntools: Read, Grep\nmodel: inherit\n"
                "hooks:\n  PreToolUse:\n    - matcher: Bash\n---\n"
            ),
            ".claude/agents/open.md": "---\nname: open\ndescription: Does anything.\n---\n",
            ".claude/agents/listed.md": "---\nname: listed\ndescription: Lists.\ntools:\n  - Read\n  - Edit\n---\n",
            ".claude/agents/unnamed.md": "---\ndescription: No name.\n---\n",
            ".claude/agents/colon.md": "---\nname: a:b\n---\n",
            ".claude/agents/notes.txt": "not an agent",
        }
        rows = runtime_rows(files, ("claude-agent", "copilot-agent", "copilot-config", "collision"))
        self.assertEqual(
            [
                (
                    "ERROR",
                    "claude-agent",
                    ".claude/agents/colon.md",
                    "Agent name must be at most 256 characters, hold no ':', and not start with '-', or Claude Code "
                    "skips the file",
                ),
                ("ERROR", "claude-agent", ".claude/agents/colon.md", "Agent frontmatter requires description"),
                (
                    "INFO",
                    "claude-agent",
                    ".claude/agents/listed.md",
                    "Claude Code agent 'listed': tools Read, Edit; the default model; no hooks of its own",
                ),
                (
                    "INFO",
                    "claude-agent",
                    ".claude/agents/open.md",
                    "Claude Code agent 'open': tools every tool (inherited); the default model; no hooks of its own",
                ),
                (
                    "INFO",
                    "claude-agent",
                    ".claude/agents/reviewer.md",
                    "Claude Code agent 'code-review': tools Read, Grep; inherit; its own hooks",
                ),
                ("ERROR", "copilot-agent", ".claude/agents/reviewer.md", "target must be 'vscode' or 'github-copilot'"),
                # Copilot CLI names the agent by its name field, not its file.
                ("ERROR", "collision", ".claude/agents/reviewer.md", builtin_collision("code-review")),
                ("ERROR", "claude-agent", ".claude/agents/unnamed.md", "Agent frontmatter requires name"),
            ],
            rows,
        )

    def test_a_claude_code_agent_s_empty_tools_are_none_and_only_a_missing_or_blank_key_inherits_every_tool(
        self,
    ) -> None:
        # Claude Code's errors page, "Agent would be spawned with zero tools": an agent whose tools list is empty has
        # none, where one with no tools key inherits every tool. YAML reads a blank value as no value.
        inherited = "every tool (inherited)"
        for written, tools in (
            ("", inherited),
            ("tools:\n", inherited),
            ("tools: # every one\n", inherited),
            ("tools:\n  ~\n", inherited),
            ("tools:\n  null\n", inherited),
            ("tools: ~\n", inherited),
            ("tools: null # none given\n", inherited),
            ("tools:\n  # none given\n  NULL # here\n", inherited),
            ('tools: "null"\n', "null"),
            ("tools:\n  '~'\n", "~"),
            ("tools: null\n  and void\n", "null and void"),
            ("tools: []\n", "none"),
            ('tools: ""\n', "none"),
            ('tools: [""]\n', "none"),
            ('tools: " , "\n', "none"),
            ("tools: Read, Grep\n", "Read, Grep"),
            ("tools: [Read, Grep]\n", "Read, Grep"),
            ('tools: ["Agent(worker, researcher)", Read]\n', '"Agent(worker, researcher)", Read'),
            ("tools:\n  Read: true\n", "unknown, since the value is neither text nor a list of names"),
        ):
            with self.subTest(written=written):
                agent = f"---\nname: demo\ndescription: Does it.\n{written}---\n"
                self.assertEqual(
                    [
                        (
                            "INFO",
                            "claude-agent",
                            ".claude/agents/demo.md",
                            f"Claude Code agent 'demo': tools {tools}; the default model; no hooks of its own",
                        )
                    ],
                    runtime_rows({".claude/agents/demo.md": agent}, ("claude-agent",)),
                )

    def test_a_claude_code_agent_whose_hooks_are_empty_has_none_of_its_own(self) -> None:
        for written, hooks in (
            ("hooks:\n", "no hooks of its own"),
            ("hooks: {}\n", "no hooks of its own"),
            ("hooks: ~\n", "no hooks of its own"),
            ("hooks: { }\n", "no hooks of its own"),
            ("hooks: []\n", "no hooks of its own"),
            ("hooks: [ ]\n", "no hooks of its own"),
            ("hooks:\n  PreToolUse:\n    - matcher: Bash\n", "its own hooks"),
            ("hooks: {PreToolUse: [{matcher: Bash}]}\n", "its own hooks"),
        ):
            with self.subTest(written=written):
                agent = f"---\nname: demo\ndescription: Does it.\n{written}---\n"
                self.assertEqual(
                    [f"Claude Code agent 'demo': tools every tool (inherited); the default model; {hooks}"],
                    [row[3] for row in runtime_rows({".claude/agents/demo.md": agent}, ("claude-agent",))],
                )

    def test_a_yaml_null_is_no_value_whichever_field_holds_it(self) -> None:
        for key, path, checks in (
            ("name", ".claude/agents/demo.md", ("claude-agent",)),
            ("model", ".claude/agents/demo.md", ("claude-agent",)),
            ("tools", ".github/agents/demo.agent.md", ("copilot-agent",)),
            ("allowed-tools", ".github/skills/demo/SKILL.md", ("copilot-skill",)),
        ):
            others = "".join(f"{other}: demo\n" for other in ("name", "description") if other != key)
            blank, *nulls = (
                runtime_rows({path: f"---\n{others}{key}:{value}\n---\n"}, checks) for value in ("", " ~", " null")
            )
            with self.subTest(key=key):
                self.assertTrue(blank)
                self.assertEqual([blank, blank], nulls)

    def test_copilot_cli_judges_a_claude_code_agent_by_its_custom_agent_fields(self) -> None:
        # Copilot CLI's command reference reads custom agents from .claude/agents after .github/agents, each by the
        # ID its file name gives.
        self.assertEqual(
            [
                # .github/agents is read first, and its findings name its own file.
                (
                    "ERROR",
                    "copilot-agent",
                    ".github/agents/fields.agent.md",
                    "modelPolicy must be 'preferred' or 'required'",
                ),
                ("ERROR", "collision", ".claude/agents/code-review.md", builtin_collision("code-review")),
                ("ERROR", "copilot-agent", ".claude/agents/fields.md", "infer must be a boolean"),
                (
                    "ERROR",
                    "copilot-agent",
                    ".claude/agents/fields.md",
                    "tools must not be empty; write [] to disable every tool, or omit tools to enable every tool",
                ),
                ("ERROR", "copilot-agent", ".claude/agents/fields.md", "modelPolicy must be 'preferred' or 'required'"),
            ],
            runtime_rows(
                {
                    ".claude/agents/code-review.md": "---\nname: code-review\ndescription: Reviews.\n---\n",
                    ".claude/agents/fields.md": (
                        "---\nname: fields\ndescription: Fields.\ninfer: sometimes\ntools:\nmodelPolicy: strict\n---\n"
                    ),
                    ".github/agents/fields.agent.md": "---\ndescription: Fields.\nmodelPolicy: strict\n---\n",
                    ".claude/agents/clean.md": (
                        "---\nname: clean\ndescription: Clean.\ntools: Read, Grep\ninfer: false\n"
                        "modelPolicy: required\n---\n"
                    ),
                },
                ("copilot-agent", "collision"),
            ),
        )


COPILOT_HOOK_FILE = ".github/hooks/guard.json"
COPILOT_SETTINGS_FILE = ".github/copilot/settings.json"
COPILOT_COMMAND = {"type": "command", "bash": "./check.sh"}
WHOLE_FIELD = (
    "WARNING",
    "Copilot CLI rejects the whole 'hooks' field of a settings file for one malformed entry, so an error in it can "
    "stop every hook the file sets",
)


def copilot_hook_rows(files: dict[str, str | bytes]) -> list[tuple[str, str, str | None, str]]:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        _write_fixture(root, files)
        return _finding_rows(audit.check_copilot_hooks(root))


def copilot_file_problems(hooks: object, **fields: object) -> list[tuple[str, str]]:
    """The severity and message of each finding on a hook file that holds `hooks`."""
    data = {"version": 1, "hooks": hooks, **fields}
    return [(row[0], row[3]) for row in copilot_hook_rows({COPILOT_HOOK_FILE: json.dumps(data)})]


class CopilotHookTests(unittest.TestCase):
    """Copilot CLI's repository hooks, read as GitHub's hooks reference gives them."""

    def test_a_hook_file_and_a_settings_file_the_page_accepts_have_no_finding(self) -> None:
        hooks = {
            "preToolUse": [
                {
                    "type": "command",
                    "bash": "./a.sh",
                    "powershell": "./a.ps1",
                    "timeoutSec": 30,
                    "matcher": "bash|edit",
                },
                {"command": "python a.py", "timeout": 5},
                {"type": "http", "url": "https://hooks.example.com/x", "allowedEnvVars": ["TOKEN"]},
            ],
            "PreToolUse": [{"bash": "./a.sh", "matcher": "*"}],
        }
        prompts = {name: [{"type": "prompt", "prompt": "Read the notes."}] for name in ("sessionStart", "SessionStart")}
        files: dict[str, str | bytes] = {
            COPILOT_HOOK_FILE: json.dumps({"version": 1, "hooks": hooks}),
            COPILOT_SETTINGS_FILE: json.dumps({"model": "auto", "hooks": {**hooks, **prompts}}),
        }
        self.assertEqual([], copilot_hook_rows(files))
        self.assertEqual([], copilot_hook_rows({}))
        self.assertEqual([], copilot_hook_rows({COPILOT_SETTINGS_FILE: "{}"}))

    def test_only_the_json_files_directly_in_the_hooks_folder_are_read(self) -> None:
        bad = json.dumps({"version": 2})
        rows = copilot_hook_rows(
            {".github/hooks/a.json": bad, ".github/hooks/pre-commit": bad, ".github/hooks/below/b.json": bad}
        )
        self.assertEqual([".github/hooks/a.json"], [row[2] for row in rows])

    def test_a_hook_file_that_is_no_json_object_or_has_another_version_is_an_error(self) -> None:
        for content, severity, message in (
            ("[]", "ERROR", "Top-level value must be an object"),
            ('{"version": 2, "hooks": {}}', "ERROR", "version must be 1, or Copilot CLI rejects the file"),
            ('{"version": "1", "hooks": {}}', "ERROR", "version must be 1, or Copilot CLI rejects the file"),
            ('{"version": true, "hooks": {}}', "ERROR", "version must be 1, or Copilot CLI rejects the file"),
            ('{"version": null, "hooks": {}}', "ERROR", "version must be 1, or Copilot CLI rejects the file"),
            (
                '{"hooks": {}}',
                "WARNING",
                "The file sets no version; GitHub's hooks reference gives a hook file version 1, and does not say what "
                "Copilot CLI does with one that sets none",
            ),
        ):
            with self.subTest(content=content):
                self.assertEqual(
                    [(severity, "copilot-hook", COPILOT_HOOK_FILE, message)],
                    copilot_hook_rows({COPILOT_HOOK_FILE: content}),
                )
        (row,) = copilot_hook_rows({COPILOT_HOOK_FILE: "{bad"})
        self.assertEqual(("ERROR", "copilot-hook", COPILOT_HOOK_FILE), row[:3])
        self.assertTrue(row[3].startswith("Could not read or parse:"), row)

    def test_the_hooks_of_a_settings_file_with_comments_and_trailing_commas_are_checked(self) -> None:
        # Copilot CLI's configuration directory reference and changelog have its settings files hold both.
        self.assertEqual([], copilot_hook_rows({COPILOT_SETTINGS_FILE: '{\n  // ours\n  "hooks": {},\n}'}))
        text = '{\n  // ours\n  "hooks": {"preToolUse": [{"type": "command"}, /* one */]},\n}'
        self.assertEqual(
            [
                ("ERROR", "Hook on 'preToolUse': a command hook needs 'bash', 'powershell', 'command', or 'exec'"),
                WHOLE_FIELD,
            ],
            [(row[0], row[3]) for row in copilot_hook_rows({COPILOT_SETTINGS_FILE: text})],
        )

    def test_a_settings_file_is_held_to_no_version_and_one_that_does_not_parse_is_not_checked(self) -> None:
        (row,) = copilot_hook_rows({COPILOT_SETTINGS_FILE: '{\n  // ours\n  "hooks": {},,\n}'})
        self.assertEqual(("WARNING", "copilot-hook", COPILOT_SETTINGS_FILE), row[:3])
        self.assertTrue(row[3].startswith("Its hooks were not checked, since it does not parse:"), row)
        for version in ({}, {"version": 2}):
            with self.subTest(version=version):
                self.assertEqual([], copilot_hook_rows({COPILOT_SETTINGS_FILE: json.dumps({**version, "hooks": {}})}))
        self.assertEqual(
            [("ERROR", "copilot-hook", COPILOT_SETTINGS_FILE, "Top-level value must be an object")],
            copilot_hook_rows({COPILOT_SETTINGS_FILE: "[]"}),
        )
        (row,) = copilot_hook_rows({COPILOT_SETTINGS_FILE: b'{"hooks": "\xff"}'})
        self.assertEqual("ERROR", row[0])
        self.assertTrue(row[3].startswith("Could not read:"), row)

    def test_an_error_in_a_settings_file_says_that_it_can_stop_every_hook_the_file_sets(self) -> None:
        settings = {"hooks": {"preToolUse": [COPILOT_COMMAND, {"type": "command"}]}}
        self.assertEqual(
            [
                ("ERROR", "Hook on 'preToolUse': a command hook needs 'bash', 'powershell', 'command', or 'exec'"),
                WHOLE_FIELD,
            ],
            [(row[0], row[3]) for row in copilot_hook_rows({COPILOT_SETTINGS_FILE: json.dumps(settings)})],
        )
        # A warning alone rejects nothing.
        settings = {"hooks": {"agentStop": [{**COPILOT_COMMAND, "matcher": "x"}]}}
        rows = copilot_hook_rows({COPILOT_SETTINGS_FILE: json.dumps(settings)})
        self.assertEqual(["WARNING"], [row[0] for row in rows])

    def test_the_hook_events_are_the_pages(self) -> None:
        # The Hook events table, "every supported event", and the PascalCase names the page's headings pair with them.
        listed = [
            "agentStop",
            "errorOccurred",
            "notification",
            "permissionRequest",
            "postToolUse",
            "postToolUseFailure",
            "preCompact",
            "preToolUse",
            "sessionEnd",
            "sessionStart",
            "subagentStart",
            "subagentStop",
            "userPromptSubmitted",
            "userPromptTransformed",
        ]
        paired = [
            "SessionStart",
            "SessionEnd",
            "UserPromptSubmit",
            "PreToolUse",
            "PostToolUse",
            "PostToolUseFailure",
            "Stop",
            "SubagentStop",
            "ErrorOccurred",
            "PreCompact",
            "PermissionRequest",
        ]
        for event in (*listed, *paired):
            with self.subTest(event=event):
                self.assertEqual([], copilot_file_problems({event: [COPILOT_COMMAND]}))
        for event in ("SubagentStart", "Notification", "UserPromptTransformed", "AgentStop", "UserPromptSubmitted"):
            with self.subTest(event=event):
                camel = event[0].lower() + event[1:]
                self.assertEqual(
                    [
                        (
                            "WARNING",
                            f"Hook event '{event}' is not a name GitHub's hooks reference gives, so whether Copilot "
                            f"CLI runs its hooks is unknown; '{camel}' is one it does",
                        )
                    ],
                    copilot_file_problems({event: [COPILOT_COMMAND]}),
                )
        for event in ("Setup", "beforeToolUse", "pretooluse"):
            with self.subTest(event=event):
                self.assertEqual(
                    [("ERROR", f"Hook event '{event}' is not one Copilot CLI knows, so its hooks never run")],
                    copilot_file_problems({event: [COPILOT_COMMAND]}),
                )

    def test_a_level_that_is_not_the_pages_shape_is_named(self) -> None:
        nested = {"matcher": "Bash", "hooks": [{"type": "command", "command": "x"}]}
        for hooks, severity, message in (
            ([], "ERROR", "'hooks' must be an object mapping event names to lists of hooks"),
            ({"preToolUse": COPILOT_COMMAND}, "ERROR", "Hook event 'preToolUse': must be a list of hooks"),
            ({"preToolUse": ["x"]}, "ERROR", "Hook on 'preToolUse': each handler must be an object"),
            (
                {"PreToolUse": [nested]},
                "WARNING",
                "Hook on 'PreToolUse': an entry nests its handlers in a 'hooks' list, as Claude Code's do, and "
                "GitHub's hooks reference does not say whether Copilot CLI reads that form; list each hook directly "
                "under its event",
            ),
        ):
            with self.subTest(hooks=hooks):
                self.assertEqual([(severity, message)], copilot_file_problems(hooks))

    def test_a_handler_is_held_to_the_types_and_fields_the_page_gives(self) -> None:
        runs_nothing = "a command hook needs 'bash', 'powershell', 'command', or 'exec'"
        for event, handler, problem in (
            ("preToolUse", {"type": "agent", "prompt": "x"}, "type 'agent' is not one Copilot CLI runs"),
            ("preToolUse", {"type": None, "bash": "x"}, "type None is not one Copilot CLI runs"),
            ("preToolUse", {"type": ["command"], "bash": "x"}, "type ['command'] is not one Copilot CLI runs"),
            (
                "preToolUse",
                {"type": "prompt", "prompt": "x"},
                "Copilot CLI does not support a prompt hook on this event",
            ),
            ("Stop", {"type": "prompt", "prompt": "x"}, "Copilot CLI does not support a prompt hook on this event"),
            ("sessionStart", {"type": "prompt"}, "a prompt hook needs 'prompt'"),
            ("agentStop", {"type": "http"}, "an http hook needs 'url'"),
            ("agentStop", {}, runs_nothing),
            ("agentStop", {"type": "command", "bash": " "}, runs_nothing),
            ("agentStop", {"exec": "x", "bash": "y"}, "'exec' cannot be combined with 'bash'"),
            (
                "agentStop",
                {"exec": "x", "command": "y", "powershell": "z"},
                "'exec' cannot be combined with 'powershell' or 'command'",
            ),
        ):
            with self.subTest(event=event, handler=handler):
                self.assertEqual(
                    [("ERROR", f"Hook on '{event}': {problem}")], copilot_file_problems({event: [handler]})
                )

    def test_a_timeout_is_a_positive_number_of_seconds_and_timeout_sec_is_read_first(self) -> None:
        for fields, problem in (
            ({}, None),
            ({"timeoutSec": 1.5}, None),
            ({"timeoutSec": 5, "timeout": 0}, None),
            ({"timeoutSec": 0}, "timeoutSec"),
            ({"timeoutSec": "30"}, "timeoutSec"),
            ({"timeoutSec": True, "timeout": 5}, "timeoutSec"),
            # The page gives the field the type number, which null is not, and reads timeout only without a timeoutSec.
            ({"timeoutSec": None}, "timeoutSec"),
            ({"timeoutSec": None, "timeout": 5}, "timeoutSec"),
            ({"timeout": None}, "timeout"),
            ({"timeoutSec": 5, "timeout": None}, None),
            ({"timeout": -1}, "timeout"),
        ):
            with self.subTest(fields=fields):
                expected = (
                    [("ERROR", f"Hook on 'agentStop': {problem} must be a positive number of seconds")]
                    if problem
                    else []
                )
                self.assertEqual(expected, copilot_file_problems({"agentStop": [{**COPILOT_COMMAND, **fields}]}))

    def test_a_url_the_page_rejects_is_an_error(self) -> None:
        scheme = "url must be an https URL"
        guard = "url must use https on this event, since the response can grant tool permissions"
        cases: tuple[tuple[str, dict[str, object], str], ...] = (
            ("agentStop", {"url": "ftp://example.com/x"}, scheme),
            ("agentStop", {"url": "example.com/x"}, scheme),
            ("agentStop", {"url": "https:///x"}, scheme),
            ("agentStop", {"url": "https://[bad/x"}, scheme),
            ("agentStop", {"url": "http://example.com/x"}, scheme),
            ("agentStop", {"url": "http://localhost.example.com/x"}, scheme),
            ("agentStop", {"url": "http://127.example.com/x"}, scheme),
            ("agentStop", {"url": "http://127.0.0.1.example.com/x"}, scheme),
            ("agentStop", {"url": "http://128.0.0.1/x"}, scheme),
            ("agentStop", {"url": "http://[::2]/x"}, scheme),
            ("preToolUse", {"url": "http://localhost/x"}, guard),
            ("PreToolUse", {"url": "http://localhost/x"}, guard),
            ("PermissionRequest", {"url": "http://localhost/x"}, guard),
            (
                "agentStop",
                {"url": "http://localhost/x", "allowedEnvVars": ["A"]},
                "url must use https when allowedEnvVars is set",
            ),
        )
        for event, fields, problem in cases:
            with self.subTest(event=event, fields=fields):
                self.assertEqual(
                    [("ERROR", f"Hook on '{event}': {problem}")],
                    copilot_file_problems({event: [{"type": "http", **fields}]}),
                )
        self.assertEqual([], copilot_file_problems({"preToolUse": [{"type": "http", "url": "HTTPS://example.com"}]}))

    def test_an_http_url_on_this_machine_is_a_warning(self) -> None:
        for url in ("http://localhost:8080/x", "http://127.0.0.1/x", "http://127.8.9.10/x", "HTTP://[::1]:9/x"):
            with self.subTest(url=url):
                self.assertEqual(
                    [
                        (
                            "WARNING",
                            "Hook on 'agentStop': Copilot CLI sends to an http URL on this machine only where "
                            "COPILOT_HOOK_ALLOW_LOCALHOST=1 is set, and rejects it elsewhere",
                        )
                    ],
                    copilot_file_problems({"agentStop": [{"type": "http", "url": url}]}),
                )

    def test_a_matcher_is_held_to_what_the_page_says_of_its_event(self) -> None:
        # Matcher filtering: the events its table lists, and Claude's `*` on PreToolUse and PermissionRequest alone.
        for event in ("notification", "permissionRequest", "postToolUse", "preCompact", "preToolUse", "subagentStart"):
            with self.subTest(event=event):
                self.assertEqual([], copilot_file_problems({event: [{**COPILOT_COMMAND, "matcher": "x"}]}))
        for event in ("agentStop", "Stop", "sessionStart", "postToolUseFailure"):
            with self.subTest(event=event):
                self.assertEqual(
                    [
                        (
                            "WARNING",
                            f"Hook event '{event}' has no matcher support, and Copilot CLI's hooks page does not say "
                            f"what Copilot CLI does with the matcher 'x', so whether the hook runs on every {event} or "
                            "never is unknown",
                        )
                    ],
                    copilot_file_problems({event: [{**COPILOT_COMMAND, "matcher": "x"}]}),
                )
        for event in ("PreToolUse", "PermissionRequest"):
            for matcher in ("*", "**", ""):
                with self.subTest(event=event, matcher=matcher):
                    self.assertEqual([], copilot_file_problems({event: [{**COPILOT_COMMAND, "matcher": matcher}]}))
        for event in ("preToolUse", "PostToolUse"):
            for matcher in ("*", "**"):
                with self.subTest(event=event, matcher=matcher):
                    self.assertEqual(
                        [
                            (
                                "ERROR",
                                f"Hook on '{event}': the matcher {matcher!r} is no regular expression, so Copilot CLI "
                                "skips the hook; leave matcher out to run it every time",
                            )
                        ],
                        copilot_file_problems({event: [{**COPILOT_COMMAND, "matcher": matcher}]}),
                    )
        for event in ("preToolUse", "PostToolUse", "notification"):
            with self.subTest(event=event, matcher=""):
                self.assertEqual(
                    [
                        (
                            "ERROR",
                            f"Hook on '{event}': an empty matcher must match the whole value, so it matches none and "
                            "the hook never fires; leave matcher out to run it every time",
                        )
                    ],
                    copilot_file_problems({event: [{**COPILOT_COMMAND, "matcher": ""}]}),
                )
        for not_text in (["bash"], None):
            with self.subTest(matcher=not_text):
                self.assertEqual(
                    [("ERROR", "Hook on 'preToolUse': a matcher must be text")],
                    copilot_file_problems({"preToolUse": [{**COPILOT_COMMAND, "matcher": not_text}]}),
                )

    def test_a_hook_file_s_command_the_cloud_agent_does_not_run_is_a_warning(self) -> None:
        for handler, runs in (
            ({"bash": "x"}, True),
            ({"command": "x"}, True),
            ({"bash": "x", "powershell": "y"}, True),
            ({"powershell": "x"}, False),
            ({"exec": "x", "args": ["y"]}, False),
        ):
            with self.subTest(handler=handler):
                expected = [
                    (
                        "WARNING",
                        "Hook on 'preToolUse': the cloud agent, which reads this file too, runs only a hook's 'bash' "
                        "or 'command', so it does not run this one",
                    )
                ]
                hooks = {"preToolUse": [handler]}
                self.assertEqual([] if runs else expected, copilot_file_problems(hooks))
                # The cloud agent reads no settings file.
                self.assertEqual([], copilot_hook_rows({COPILOT_SETTINGS_FILE: json.dumps({"hooks": hooks})}))

    def test_a_hook_file_s_prompt_the_cloud_agent_may_not_fire_is_a_warning(self) -> None:
        for event in ("sessionStart", "SessionStart"):
            with self.subTest(event=event):
                self.assertEqual(
                    [
                        (
                            "WARNING",
                            f"Hook on '{event}': the cloud agent, which reads this file too, runs non-interactively, "
                            "so this prompt hook may not fire there",
                        )
                    ],
                    copilot_file_problems({event: [{"type": "prompt", "prompt": "Read the notes."}]}),
                )

    def test_disable_all_hooks_is_named_with_what_it_skips(self) -> None:
        self.assertEqual(
            [("INFO", "disableAllHooks is true, so none of this file's hooks run")],
            copilot_file_problems({"preToolUse": [COPILOT_COMMAND]}, disableAllHooks=True),
        )
        self.assertEqual([], copilot_file_problems({"preToolUse": [COPILOT_COMMAND]}, disableAllHooks=False))
        self.assertEqual(
            [
                (
                    "INFO",
                    "copilot-hook",
                    COPILOT_SETTINGS_FILE,
                    "disableAllHooks is true, so Copilot CLI runs no hook in this repository, from any source, but "
                    "an administrator's policy hooks",
                )
            ],
            copilot_hook_rows({COPILOT_SETTINGS_FILE: json.dumps({"disableAllHooks": True})}),
        )

    def test_the_audit_runs_the_check_and_reports_an_unreadable_settings_file_once(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _write_fixture(root, {"CLAUDE.md": "# Rules\n", COPILOT_HOOK_FILE: '{"version": 2}'})
            (root / COPILOT_SETTINGS_FILE).mkdir(parents=True)
            errors = [(f.check, f.path) for f in audit.audit(root).findings if f.severity == "ERROR"]
        self.assertEqual([("copilot-hook", COPILOT_HOOK_FILE), ("copilot-hook", COPILOT_SETTINGS_FILE)], errors)


def codex_rows(files: dict[str, str | bytes]) -> list[tuple[str, str, str | None, int | None, str]]:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        _write_fixture(root, files)
        return [
            (
                f.severity,
                f.check,
                f.path,
                f.line,
                f.message.split(":")[0] if "Could not read or parse" in f.message else f.message,
            )
            for f in audit.check_codex(root)
        ]


def ignored_in_project(key: str) -> tuple[str, str, str | None, int | None, str]:
    """The finding a key Codex ignores in a project's .codex/config.toml draws."""
    return (
        "WARNING",
        "codex-config",
        ".codex/config.toml",
        None,
        f"{key} is set in the project's .codex/config.toml, where Codex ignores it; Codex reads it only from the "
        "user-level ~/.codex/config.toml",
    )


CODEX_HOOK = (
    '{"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "x", "timeout": 5}]}]}}'
)
CODEX_AGENT = 'name = "explorer"\ndescription = "Explores."\ndeveloper_instructions = "Read only."\n'


class CodexConfigurationTests(unittest.TestCase):
    """Codex's hooks, custom agents, and rules under .codex, read as its hooks, subagents, and rules pages describe."""

    def test_hooks_are_read_from_hooks_json_and_config_toml(self) -> None:
        self.assertEqual([], codex_rows({".codex/hooks.json": CODEX_HOOK}))
        self.assertEqual(
            [("ERROR", "codex-hook", ".codex/hooks.json", None, "Could not read or parse")],
            codex_rows({".codex/hooks.json": "{bad"}),
        )
        self.assertEqual(
            [
                (
                    "ERROR",
                    "codex-hook",
                    ".codex/hooks.json",
                    None,
                    "Hook event 'PreToolCall' is not one Codex knows, so its hooks never run",
                ),
                (
                    "WARNING",
                    "codex-hook",
                    ".codex/hooks.json",
                    None,
                    "Hook on 'Stop' sets no timeout, so Codex waits up to 600 seconds for it",
                ),
            ],
            codex_rows(
                {
                    ".codex/hooks.json": json.dumps(
                        {
                            "hooks": {
                                "PreToolCall": [],
                                "Stop": [{"hooks": [{"type": "command", "command": "x"}]}],
                                "SessionEnd": [{"hooks": [{"type": "command", "command": "x"}]}],
                            }
                        }
                    )
                }
            ),
        )
        self.assertEqual(
            [
                ("ERROR", "codex-hook", ".codex/config.toml", None, "Hook on 'Stop': a command hook needs 'command'"),
                (
                    "WARNING",
                    "codex-hook",
                    ".codex/hooks.json",
                    None,
                    "Hooks are configured in both .codex/hooks.json and .codex/config.toml; Codex merges them and "
                    "warns at startup",
                ),
            ],
            codex_rows(
                {
                    ".codex/hooks.json": CODEX_HOOK,
                    ".codex/config.toml": '[[hooks.Stop]]\n[[hooks.Stop.hooks]]\ntype = "command"\ntimeout = 5\n',
                }
            ),
        )

    def test_the_hook_events_are_the_pages(self) -> None:
        # The hooks page's events, the model-request pair under "For each model request attempt" among them.
        self.assertEqual(
            {
                "PreModelRequest",
                "PostModelRequest",
                "PreToolUse",
                "PermissionRequest",
                "PostToolUse",
                "PreCompact",
                "PostCompact",
                "UserPromptSubmit",
                "SubagentStop",
                "Stop",
                "Interrupt",
                "SessionStart",
                "SubagentStart",
                "SessionEnd",
            },
            audit.CODEX_HOOKS.events,
        )
        handler = [{"hooks": [{"type": "command", "command": "x", "timeout": 5}]}]
        self.assertEqual(
            [],
            codex_rows(
                {".codex/hooks.json": json.dumps({"hooks": {"PreModelRequest": handler, "PostModelRequest": handler}})}
            ),
        )

    def test_a_hook_handler_is_held_to_the_types_the_hooks_page_lists(self) -> None:
        def hook(event: str = "PreToolUse", /, **fields: Any) -> str:
            return json.dumps({"hooks": {event: [{"hooks": [fields]}]}})

        cases: dict[str, tuple[str, list[tuple[str, str]]]] = {
            "command": (hook(type="command", command="x", timeout=5), []),
            "mcp_tool": (hook(type="mcp_tool", server="docs", tool="lookup", timeout=5), []),
            "mcp_tool without server or tool": (
                hook(type="mcp_tool", timeout=5),
                [
                    ("ERROR", "Hook on 'PreToolUse': an mcp_tool hook needs 'server'"),
                    ("ERROR", "Hook on 'PreToolUse': an mcp_tool hook needs 'tool'"),
                ],
            ),
            "mcp_tool without a timeout": (
                hook(type="mcp_tool", server="docs", tool="lookup"),
                [("WARNING", "Hook on 'PreToolUse' sets no timeout, so Codex waits up to 600 seconds for it")],
            ),
            "prompt": (
                hook(type="prompt", prompt="Check."),
                [("ERROR", "Hook on 'PreToolUse': Codex reads a prompt hook but skips it, so it never runs")],
            ),
            "agent": (
                hook(type="agent", prompt="Check."),
                [("ERROR", "Hook on 'PreToolUse': Codex reads an agent hook but skips it, so it never runs")],
            ),
            "http": (
                hook(type="http", url="https://example.test", timeout=5),
                [("ERROR", "Hook on 'PreToolUse': type 'http' is not one Codex runs")],
            ),
            "a type that is a list": (
                hook(type=["command"], command="x", timeout=5),
                [("ERROR", "Hook on 'PreToolUse': type ['command'] is not one Codex runs")],
            ),
            "an async guard": (
                hook(type="command", command="x", timeout=5, **{"async": True}),
                [
                    (
                        "WARNING",
                        "Hook on 'PreToolUse' runs in the background (async), so it cannot block or control the "
                        "operation; a guard must run synchronously",
                    )
                ],
            ),
            "an async observer": (hook("PostToolUse", type="command", command="x", timeout=5, **{"async": True}), []),
            "a synchronous guard": (hook(type="command", command="x", timeout=5, **{"async": False}), []),
            # Codex's hooks page: "Set async to true to run a command hook in the background", so an mcp_tool hook
            # that sets it still runs synchronously and can block.
            "an async mcp_tool guard": (
                hook(type="mcp_tool", server="docs", tool="lookup", timeout=5, **{"async": True}),
                [],
            ),
            # The page gives Codex no asyncRewake, which is Claude Code's field, so a hook that sets it runs as usual.
            "an asyncRewake guard": (hook(type="command", command="x", timeout=5, asyncRewake=True), []),
            # The page gives Codex no if field, so Claude Code's rule for the events that evaluate it is not Codex's.
            "an if on Stop": (hook("Stop", type="command", command="x", timeout=5, **{"if": "Bash(git *)"}), []),
        }
        for name, (hooks, expected) in cases.items():
            with self.subTest(name=name):
                self.assertEqual(
                    [(severity, "codex-hook", ".codex/hooks.json", None, message) for severity, message in expected],
                    codex_rows({".codex/hooks.json": hooks}),
                )
        for event in ("PermissionRequest", "UserPromptSubmit", "Stop"):
            with self.subTest(event=event):
                self.assertEqual(
                    ["WARNING"],
                    [
                        row[0]
                        for row in codex_rows(
                            {
                                ".codex/hooks.json": hook(
                                    event, type="command", command="x", timeout=5, **{"async": True}
                                )
                            }
                        )
                    ],
                )

    def test_a_config_toml_hook_timeout_is_a_positive_finite_number_of_seconds(self) -> None:
        # TOML writes an infinity and a not-a-number as bare words, which tomllib reads as floats, and an integer of any
        # length; a timeout is a positive finite number, as the JSON readers hold it.
        refused = [
            (
                "ERROR",
                "codex-hook",
                ".codex/config.toml",
                None,
                "Hook on 'Stop': timeout must be a positive number of seconds",
            )
        ]
        cases = {
            "5": [],
            "0.5": [],
            "inf": refused,
            "+inf": refused,
            "-inf": refused,
            "nan": refused,
            "-nan": refused,
            "0": refused,
            "-1": refused,
            "true": refused,
            "1" + "0" * 400: refused,
        }
        for timeout, expected in cases.items():
            with self.subTest(timeout=timeout[:8]):
                self.assertEqual(
                    expected,
                    codex_rows(
                        {
                            ".codex/config.toml": "[[hooks.Stop]]\n[[hooks.Stop.hooks]]\n"
                            f'type = "command"\ncommand = "x"\ntimeout = {timeout}\n'
                        }
                    ),
                )

    def test_a_config_toml_hook_whose_type_is_a_list_is_an_error_never_a_crash(self) -> None:
        self.assertEqual(
            [
                (
                    "ERROR",
                    "codex-hook",
                    ".codex/config.toml",
                    None,
                    "Hook on 'Stop': type ['command'] is not one Codex runs",
                )
            ],
            codex_rows(
                {".codex/config.toml": '[[hooks.Stop]]\n[[hooks.Stop.hooks]]\ntype = ["command"]\ncommand = "x"\n'}
            ),
        )

    def test_a_session_end_or_interrupt_hook_timeout_over_three_seconds_is_a_warning(self) -> None:
        # The hooks page: "SessionEnd and Interrupt use 1 second by default and support up to 3 seconds."
        def hook(event: str, timeout: str) -> str:
            return f'[[hooks.{event}]]\n[[hooks.{event}.hooks]]\ntype = "command"\ncommand = "x"\ntimeout = {timeout}\n'

        def over(event: str, timeout: str) -> list[tuple[str, str, str | None, int | None, str]]:
            return [
                (
                    "WARNING",
                    "codex-hook",
                    ".codex/config.toml",
                    None,
                    f"Hook on '{event}' sets a timeout of {timeout} seconds, over the 3 seconds Codex supports for "
                    f"{event} hooks",
                )
            ]

        cases = {
            ("SessionEnd", "30"): over("SessionEnd", "30"),
            ("SessionEnd", "3"): [],
            ("SessionEnd", "1"): [],
            ("Interrupt", "3.5"): over("Interrupt", "3.5"),
            ("Interrupt", "3.0"): [],
            # Other events run up to the long default, so a long timeout there is theirs to set.
            ("Stop", "30"): [],
        }
        for (event, timeout), expected in cases.items():
            with self.subTest(event=event, timeout=timeout):
                self.assertEqual(expected, codex_rows({".codex/config.toml": hook(event, timeout)}))
        self.assertEqual(
            [
                (
                    "WARNING",
                    "codex-hook",
                    ".codex/hooks.json",
                    None,
                    "Hook on 'SessionEnd' sets a timeout of 30 seconds, over the 3 seconds Codex supports for "
                    "SessionEnd hooks",
                )
            ],
            codex_rows(
                {
                    ".codex/hooks.json": json.dumps(
                        {"hooks": {"SessionEnd": [{"hooks": [{"type": "command", "command": "x", "timeout": 30}]}]}}
                    )
                }
            ),
        )

    def test_a_matcher_on_a_codex_event_without_matcher_support_is_a_warning(self) -> None:
        # Matcher patterns: "Only some current Codex events honor matcher". Its table gives UserPromptSubmit, Stop, and
        # Interrupt as "not supported", noting "Any configured matcher is ignored for this event", and PreModelRequest
        # and PostModelRequest as "not supported" with no note on what becomes of a matcher.
        def group(event: str, matcher: str) -> str:
            hook = {"type": "command", "command": "x", "timeout": 1}
            return json.dumps({"hooks": {event: [{"matcher": matcher, "hooks": [hook]}]}})

        expected = {
            event: (
                f"Hook event '{event}' has no matcher support, so Codex ignores the matcher 'Bash' and runs the "
                f"group's hooks on every {event}"
            )
            for event in ("UserPromptSubmit", "Stop", "Interrupt")
        } | {
            event: (
                f"Hook event '{event}' has no matcher support, and Codex's hooks page does not say what Codex does "
                f"with the matcher 'Bash', so whether the group's hooks run on every {event} or never is unknown"
            )
            for event in ("PreModelRequest", "PostModelRequest")
        }
        for event, message in expected.items():
            with self.subTest(event=event):
                self.assertEqual(
                    [("WARNING", "codex-hook", ".codex/hooks.json", None, message)],
                    codex_rows({".codex/hooks.json": group(event, "Bash")}),
                )
                # Every occurrence is what "*" and "" already ask for.
                for matcher in ("*", ""):
                    self.assertEqual([], codex_rows({".codex/hooks.json": group(event, matcher)}))
        # An event that honours matchers draws nothing.
        self.assertEqual([], codex_rows({".codex/hooks.json": group("PreToolUse", "Bash")}))

    def test_claude_code_sets_no_such_limit_on_its_session_end_hooks(self) -> None:
        hooks = {"SessionEnd": [{"hooks": [{"type": "command", "command": "x", "timeout": 30}]}]}
        self.assertEqual([], audit.hook_problems(audit.CLAUDE_HOOKS, hooks))

    def test_an_mcp_tool_hook_on_codex_s_session_end_is_an_error_that_claims_no_outcome(self) -> None:
        # The hooks page, under MCP tool hooks: "SessionEnd doesn't support MCP tool hooks." It does not say whether
        # Codex skips such a hook or refuses the configuration, so the finding names no outcome.
        message = "Hook on 'SessionEnd': Codex does not support an mcp_tool hook on this event"
        mcp = {"type": "mcp_tool", "server": "s", "tool": "t", "timeout": 1}
        self.assertEqual(
            [("ERROR", "codex-hook", ".codex/hooks.json", None, message)],
            codex_rows({".codex/hooks.json": json.dumps({"hooks": {"SessionEnd": [{"hooks": [mcp]}]}})}),
        )
        self.assertEqual(
            [("ERROR", "codex-hook", ".codex/config.toml", None, message)],
            codex_rows(
                {
                    ".codex/config.toml": '[[hooks.SessionEnd]]\n[[hooks.SessionEnd.hooks]]\ntype = "mcp_tool"\n'
                    'server = "s"\ntool = "t"\ntimeout = 1\n'
                }
            ),
        )
        # A command hook on SessionEnd runs, and an mcp_tool hook on any other event is no such case.
        command = {"type": "command", "command": "x", "timeout": 1}
        self.assertEqual([], audit.hook_problems(audit.CODEX_HOOKS, {"SessionEnd": [{"hooks": [command]}]}))
        for event in sorted(audit.CODEX_HOOKS.events - {"SessionEnd"}):
            with self.subTest(event=event):
                self.assertEqual([], audit.hook_problems(audit.CODEX_HOOKS, {event: [{"hooks": [mcp]}]}))

    def test_the_types_an_event_runs_name_only_events_and_types_the_runtime_knows(self) -> None:
        # A misspelt event in the table would leave that event's limit unread, and an unknown type would hide nothing.
        for rules in (audit.CLAUDE_HOOKS, audit.CODEX_HOOKS):
            with self.subTest(runtime=rules.runtime):
                self.assertLessEqual(set(rules.event_types) | set(rules.unsupported_outcomes), rules.events)
                self.assertLessEqual(set(rules.unsupported_outcomes), set(rules.event_types))
                # A misspelt event among the no-effect rules would leave its setting unread.
                for events in (
                    rules.guard_events,
                    rules.on_failure_ignored_events,
                    set(rules.if_events or ()),
                    rules.matcherless_events,
                    rules.matcher_unstated_events,
                    set(rules.launch_skipped_mcp_events),
                ):
                    self.assertLessEqual(events, rules.events)
                for event, kinds in rules.event_types.items():
                    self.assertLessEqual(kinds, set(rules.types), event)

    def test_a_retired_approval_policy_is_reported_by_how_far_codex_has_retired_it(self) -> None:
        # The configuration reference: "untrusted is unsupported, and on-failure is deprecated; use on-request for
        # interactive runs or never for non-interactive runs." The approvals page: the retired untrusted "can prevent
        # either client from starting".
        cases: dict[str, list[tuple[str, str, str | None, int | None, str]]] = {
            '"untrusted"': [
                (
                    "ERROR",
                    "codex-config",
                    ".codex/config.toml",
                    None,
                    "approval_policy = 'untrusted': Codex no longer supports it, and the retired setting can prevent "
                    "Codex from starting; use 'on-request' for interactive runs or 'never' for non-interactive runs",
                )
            ],
            '"on-failure"': [
                (
                    "WARNING",
                    "codex-config",
                    ".codex/config.toml",
                    None,
                    "approval_policy = 'on-failure': Codex has deprecated it; use 'on-request' for interactive runs "
                    "or 'never' for non-interactive runs",
                )
            ],
            '"on-request"': [],
            '"never"': [],
            "{ granular = { sandbox_approval = true } }": [],
        }
        for value, expected in cases.items():
            with self.subTest(value=value):
                self.assertEqual(expected, codex_rows({".codex/config.toml": f"approval_policy = {value}\n"}))

    def test_a_profile_in_a_projects_config_is_not_read_since_codex_ignores_it(self) -> None:
        # The configuration reference: Codex ignores profile and profiles in a project's config, so the retired
        # approval_policy a profile holds draws nothing; the profiles key itself is reported as ignored.
        self.assertEqual(
            [ignored_in_project("profiles")],
            codex_rows({".codex/config.toml": '[profiles.strict]\napproval_policy = "untrusted"\n'}),
        )

    def test_a_key_codex_ignores_in_a_projects_config_is_a_warning(self) -> None:
        # The configuration reference: "Codex ignores openai_base_url, chatgpt_base_url, apps_mcp_product_sku,
        # model_provider, model_providers, notify, profile, profiles, experimental_realtime_ws_base_url, and otel
        # when they appear in a project-local .codex/config.toml; put provider, notification, and telemetry keys in
        # user-level config instead."
        self.assertEqual(
            [ignored_in_project("model_provider"), ignored_in_project("notify")],
            codex_rows({".codex/config.toml": 'notify = ["notify-send"]\nmodel_provider = "azure"\n'}),
        )
        every_key = (
            'openai_base_url = "https://x.test"\nchatgpt_base_url = "https://x.test"\napps_mcp_product_sku = "x"\n'
            'model_provider = "x"\nnotify = []\nprofile = "x"\nexperimental_realtime_ws_base_url = "wss://x.test"\n'
            '[model_providers.x]\nname = "x"\n[profiles.x]\nmodel = "x"\n[otel]\nexporter = "none"\n'
        )
        self.assertEqual(
            [
                ignored_in_project(key)
                for key in (
                    "openai_base_url",
                    "chatgpt_base_url",
                    "apps_mcp_product_sku",
                    "model_provider",
                    "model_providers",
                    "notify",
                    "profile",
                    "profiles",
                    "experimental_realtime_ws_base_url",
                    "otel",
                )
            ],
            codex_rows({".codex/config.toml": every_key}),
        )
        self.assertEqual(
            [],
            codex_rows(
                {
                    ".codex/config.toml": 'model = "gpt-5"\napproval_policy = "on-request"\n'
                    '[mcp_servers.x]\ncommand = "x"\n'
                }
            ),
        )

    def test_default_permissions_with_the_legacy_sandbox_settings_is_a_warning(self) -> None:
        # The configuration reference, at default_permissions: "Don't combine with sandbox_mode or
        # [sandbox_workspace_write]."
        def combined(label: str) -> tuple[str, str, str | None, int | None, str]:
            return (
                "WARNING",
                "codex-config",
                ".codex/config.toml",
                None,
                f"default_permissions is set together with {label}, which Codex's configuration reference says not to "
                "combine; set either default_permissions and its [permissions] tables, or sandbox_mode and "
                "[sandbox_workspace_write]",
            )

        permissions = 'default_permissions = ":workspace"\n'
        mode = 'sandbox_mode = "workspace-write"\n'
        table = "[sandbox_workspace_write]\nnetwork_access = true\n"
        cases = {
            "with sandbox_mode": (permissions + mode, [combined("sandbox_mode")]),
            "with the table": (permissions + table, [combined("a [sandbox_workspace_write] table")]),
            "with both": (
                permissions + mode + table,
                [combined("sandbox_mode"), combined("a [sandbox_workspace_write] table")],
            ),
            "default_permissions alone": (permissions, []),
            "sandbox_mode and its table alone": (mode + table, []),
        }
        for name, (config, expected) in cases.items():
            with self.subTest(name=name):
                self.assertEqual(expected, codex_rows({".codex/config.toml": config}))

    def test_a_custom_agent_needs_its_fields_and_sets_no_session_setting(self) -> None:
        self.assertEqual([], codex_rows({".codex/agents/explorer.toml": CODEX_AGENT}))
        self.assertEqual(
            [
                ("ERROR", "codex-agent", ".codex/agents/broken.toml", None, "Could not read or parse"),
                ("ERROR", "codex-agent", ".codex/agents/thin.toml", None, "Custom agent requires description"),
                (
                    "ERROR",
                    "codex-agent",
                    ".codex/agents/thin.toml",
                    None,
                    "Custom agent requires developer_instructions",
                ),
                (
                    "WARNING",
                    "codex-agent",
                    ".codex/agents/thin.toml",
                    None,
                    "sandbox_mode has no effect in a custom agent file; the parent session's setting applies",
                ),
            ],
            codex_rows(
                {
                    ".codex/agents/broken.toml": "name = ",
                    ".codex/agents/thin.toml": 'name = "thin"\nsandbox_mode = "danger-full-access"\n',
                    ".codex/agents/notes.md": "not an agent",
                }
            ),
        )

    def test_each_allowing_rule_is_a_warning_at_its_line(self) -> None:
        rules = (
            "# Project rules\n"
            'prefix_rule(pattern = ["git", "push"], decision = "prompt")\n'
            'prefix_rule(pattern = ["npm", ["test", "run"]])\n'
            'prefix_rule(pattern = ["rm"], decision = "forbidden")\n'
            'prefix_rule(pattern = ["make"], decision = "allow")\n'
            'prefix_rule(pattern = [], decision = "allow")\n'
            'prefix_rule(pattern = ["curl"], decision = "maybe")\n'
        )
        self.assertEqual(
            [
                (
                    "WARNING",
                    "codex-rule",
                    ".codex/rules/default.rules",
                    3,
                    "prefix_rule allows 'npm ['test', 'run']' to run outside the sandbox without prompting, for "
                    "everyone who trusts this project",
                ),
                (
                    "WARNING",
                    "codex-rule",
                    ".codex/rules/default.rules",
                    5,
                    "prefix_rule allows 'make' to run outside the sandbox without prompting, for everyone who trusts "
                    "this project",
                ),
                (
                    "ERROR",
                    "codex-rule",
                    ".codex/rules/default.rules",
                    6,
                    "prefix_rule needs a non-empty literal pattern list",
                ),
                (
                    "ERROR",
                    "codex-rule",
                    ".codex/rules/default.rules",
                    7,
                    "prefix_rule decision must be 'allow', 'prompt', or 'forbidden'",
                ),
            ],
            sorted(codex_rows({".codex/rules/default.rules": rules}), key=lambda row: row[3] or 0),
        )

    def test_a_pattern_given_first_is_read_as_one_given_by_keyword(self) -> None:
        rules = 'prefix_rule(["rm"])\nprefix_rule(["git", "push"], decision = "prompt")\n'
        self.assertEqual(
            [
                (
                    "WARNING",
                    "codex-rule",
                    ".codex/rules/default.rules",
                    1,
                    "prefix_rule allows 'rm' to run outside the sandbox without prompting, for everyone who trusts "
                    "this project",
                )
            ],
            codex_rows({".codex/rules/default.rules": rules}),
        )

    def test_a_rule_whose_fields_the_audit_cannot_tell_apart_is_not_read(self) -> None:
        unread = (
            "prefix_rule gives a field without a keyword where the audit cannot tell which it is, "
            "so the rule is not read"
        )
        rules = 'prefix_rule(["rm"], "forbidden")\nprefix_rule(*fields)\nprefix_rule(["rm"], pattern = ["ls"])\n'
        self.assertEqual(
            [("ERROR", "codex-rule", ".codex/rules/default.rules", line, unread) for line in (1, 2, 3)],
            sorted(codex_rows({".codex/rules/default.rules": rules}), key=lambda row: row[3] or 0),
        )

    def test_prefix_rule_used_other_than_by_a_direct_call_is_not_read(self) -> None:
        unread = "prefix_rule is used other than in a direct call, so the rule it makes is not read"
        rules = (
            "allow_it = prefix_rule\n"
            'allow_it(pattern = ["rm"])\n'
            "rules = [prefix_rule]\n"
            'prefix_rule(pattern = ["ls"], decision = "forbidden")\n'
        )
        self.assertEqual(
            [("ERROR", "codex-rule", ".codex/rules/default.rules", line, unread) for line in (1, 3)],
            sorted(codex_rows({".codex/rules/default.rules": rules}), key=lambda row: row[3] or 0),
        )

    def test_a_rules_file_that_does_not_parse_is_a_read_failure(self) -> None:
        self.assertEqual(
            [
                ("ERROR", "codex-rule", ".codex/rules/broken.rules", None, "Could not read or parse"),
                ("ERROR", "codex-rule", ".codex/rules/bytes.rules", None, "Could not read or parse"),
            ],
            codex_rows({".codex/rules/broken.rules": "prefix_rule(\n", ".codex/rules/bytes.rules": UNDECODABLE}),
        )

    def test_a_parse_failure_names_the_rules_file_and_line_python_reports(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            _write_fixture(root, {".codex/rules/broken.rules": "prefix_rule(\n"})
            (finding,) = audit.check_codex(root)
        # The finding names the file; python_reader's refusal names the parser's reason and its line.
        self.assertEqual(".codex/rules/broken.rules", finding.path)
        self.assertRegex(finding.message, r"^Could not read or parse: .+ at line 1$")


def markdown_row(path: str, message: str) -> str:
    result = audit.AuditResult(
        repository="example", authority="conforming", findings=[audit.Finding("ERROR", "mcp", path, 3, message)]
    )
    rows = [line for line in audit.format_markdown(result).splitlines() if line.startswith("| ERROR")]
    assert len(rows) == 1, rows
    return rows[0]


class MarkdownCellTests(unittest.TestCase):
    """A value the repository controls cannot split a findings row or add a column."""

    def test_pipes_are_encoded_and_line_breaks_flattened_in_a_cell(self) -> None:
        self.assertEqual(
            "| ERROR | mcp | a&#124;b c&#46;json | 3 | Server &#39;a&#124;b c&#39;&#58; bad |",
            markdown_row("a|b\r\nc.json", "Server 'a|b\nc': bad"),
        )

    def test_every_repository_controlled_cell_is_skill_cores_markdown_line(self) -> None:
        self.assertFalse(hasattr(audit, "_cell"))
        # The module imports markdown_line and exports none, so its own binding is read from its namespace.
        self.assertIs(markdown_literal.markdown_line, vars(audit)["markdown_line"])
        text = "x`*_[a](b)<i>&|\\"
        line = markdown_literal.markdown_line(text)
        self.assertEqual(f"| ERROR | mcp | {line} | 3 | {line} |", markdown_row(text, text))

    def test_server_names_that_open_markup_or_end_a_line_stay_literal_in_their_rows(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _setup_conforming_repo(root)
            names = ["a<!-- hidden", "b\u2028x", "c\u0085x"]
            (root / ".mcp.json").write_text(json.dumps({"mcpServers": {name: {} for name in names}}), encoding="utf-8")
            result = audit.audit(root)
            report = audit.format_markdown(result)
        self.assertNotIn("<!--", report)
        rows = report[report.index("| Severity") :].splitlines()[2:]
        self.assertEqual(len(result.findings), len(rows))
        for name in ("a&lt;&#33;&#45;&#45; hidden", "b x", "c x"):
            self.assertIn(
                f"Server &#39;{name}&#39;&#58; must have &#39;command&#39; &#40;STDIO&#47;local&#41; or &#39;url&#39; "
                "&#40;HTTP&#47;SSE&#41;",
                report,
            )

    def test_a_server_name_from_the_repository_stays_in_its_row(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _setup_conforming_repo(root)
            (root / ".mcp.json").write_text(json.dumps({"mcpServers": {"a|b\nc": {}}}), encoding="utf-8")
            report = audit.format_markdown(audit.audit(root))
        table = report[report.index("| Severity") :].splitlines()
        self.assertTrue(table)
        for line in table:
            self.assertEqual(6, len(re.findall(r"(?<!\\)\|", line)), line)


@pytest.mark.parametrize(
    ("text", "cell"),
    [
        pytest.param("a<!-- hidden", "a&lt;&#33;&#45;&#45; hidden", id="a-comment-opening"),
        pytest.param("a\\|b", "a&#92;&#124;b", id="an-escaped-pipe"),
        pytest.param("b\u2028x", "b x", id="a-line-separator"),
        pytest.param("c\u0085x", "c x", id="a-next-line"),
    ],
)
def test_a_cell_opens_no_comment_and_an_escaped_pipe_adds_no_cell(text: str, cell: str) -> None:
    assert f"| ERROR | mcp | {cell} | 3 | {cell} |" == markdown_row(text, text)


@pytest.mark.parametrize(
    "separator", ["\n", "\r", "\u0085", "\u2028", "\u2029"], ids=lambda separator: hex(ord(separator))
)
def test_no_line_separator_in_a_value_starts_a_report_line(separator: str) -> None:
    forged = f"x{separator}RESULT COMPLIANT{separator}SUMMARY ERROR 0"
    result = audit.AuditResult(
        repository="example",
        authority="conforming",
        findings=[audit.Finding("ERROR", "mcp", forged, None, forged)],
    )
    lines = audit.format_markdown(result).splitlines()
    assert [line for line in lines if line.startswith("RESULT")] == ["RESULT ERRORS"]
    assert [line for line in lines if line.startswith("| ERROR")] == [
        "| ERROR | mcp | x RESULT COMPLIANT SUMMARY ERROR 0 |  | x RESULT COMPLIANT SUMMARY ERROR 0 |"
    ]


class OwnershipFindingTests(unittest.TestCase):
    """The ownership marker and an unreadable artifact are each reported once, by one check."""

    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        _setup_conforming_repo(self.root)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def _own(self, rel: str, content: str | bytes) -> list[tuple[str, str]]:
        manifest = json.loads((self.root / MANIFEST_PATH).read_text(encoding="utf-8"))
        manifest["artifacts"].append({"path": rel})
        _write_fixture(self.root, {MANIFEST_PATH: json.dumps(manifest), rel: content})
        return [
            (f.check, f.message)
            for f in audit.audit(self.root).findings
            if f.path == rel and f.check in ("parity", "provenance", "ownership")
        ]

    def test_a_manifest_owned_projection_without_its_marker_is_one_ownership_error(self) -> None:
        self.assertEqual(
            [("ownership", "Generated file missing embedded ownership marker")],
            self._own(".github/skills/demo/SKILL.md", "---\nname: demo\ndescription: Demo skill.\n---\n"),
        )

    def test_an_unreadable_artifact_is_one_parity_error(self) -> None:
        self.assertEqual(
            [("parity", f"Generated artifact exists but could not be read: {DECODED}")],
            self._own(".codex/config.toml", UNDECODABLE),
        )

    def test_a_json_artifacts_hash_is_left_to_the_manifest_schema(self) -> None:
        _write_fixture(self.root, {".mcp.json": "{}"})
        self.assertEqual([], audit.check_ownership(self.root, {"artifacts": [{"path": ".mcp.json"}]}))


def _denied_error(target: Path) -> PermissionError:
    return PermissionError(errno.EACCES, "Access is denied", str(target))


def _names(target: Path, argument: object) -> bool:
    """Whether a path argument a stat or a listing is given names `target`; a descriptor never does."""
    return isinstance(argument, (str, os.PathLike)) and Path(argument) == target


# The first bytes macOS writes in an AppleDouble sidecar on a FAT, exFAT, or SMB volume, written out so a listing is
# held to the bytes macOS writes, not to the constant it uses.
SIDECAR_BYTES = b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X        \x00\x02"


@contextlib.contextmanager
def open_denied(target: Path) -> Iterator[None]:
    """`target` is there and can be examined, and every open of it fails, as for a file with no read permission, with an
    error that names the path as the open was given it, as the system's does: on Windows a path equals `target` in any
    case."""
    real = Path.open

    def opened(path: Path, *args: Any, **kwargs: Any) -> Any:
        if path == target:
            raise _denied_error(path)
        return real(path, *args, **kwargs)

    with mock.patch.object(Path, "open", opened):
        yield


@contextlib.contextmanager
def listing_denied(target: Path) -> Iterator[None]:
    """`target`, a folder, cannot be listed: os.scandir and os.listdir, and so Path.iterdir and every walk, raise the
    error a file system gives, and Path.glob and Path.rglob match nothing in it, as Python 3.15's do where iterdir
    raises."""
    listers = {name: getattr(os, name) for name in ("scandir", "listdir")}
    globs = {name: getattr(Path, name) for name in ("glob", "rglob")}

    def lister(name: str) -> Callable[..., Any]:
        def listed(*args: Any, **kwargs: Any) -> Any:
            if args and _names(target, args[0]):
                raise _denied_error(target)
            return listers[name](*args, **kwargs)

        return listed

    def glob(name: str) -> Callable[..., Any]:
        def matched(path: Path, *args: Any, **kwargs: Any) -> Any:
            return iter(()) if path == target else globs[name](path, *args, **kwargs)

        return matched

    with contextlib.ExitStack() as stack:
        for name in listers:
            stack.enter_context(mock.patch.object(os, name, lister(name)))
        for name in globs:
            stack.enter_context(mock.patch.object(Path, name, glob(name)))
        yield


@contextlib.contextmanager
def os_stat_denied(target: Path) -> Iterator[None]:
    """os.stat and os.lstat refuse `target` alone, and the os.path predicates answer False for it, as they always
    have for a stat that fails."""
    stats = {"stat": os.stat, "lstat": os.lstat}

    def os_stat(name: str) -> Callable[..., os.stat_result]:
        def stat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
            if _names(target, path):
                raise _denied_error(target)
            return stats[name](path, *args, **kwargs)

        return stat

    os_predicates = {name: getattr(os.path, name) for name in ("exists", "lexists", "isfile", "isdir")}

    def os_predicate(name: str) -> Callable[..., bool]:
        def answer(path: Any) -> bool:
            return False if _names(target, path) else bool(os_predicates[name](path))

        return answer

    with contextlib.ExitStack() as stack:
        for name in stats:
            stack.enter_context(mock.patch.object(os, name, os_stat(name)))
        for name in os_predicates:
            stack.enter_context(mock.patch.object(os.path, name, os_predicate(name)))
        yield


@contextlib.contextmanager
def stat_denied(target: Path, *, walked: bool = True) -> Iterator[None]:
    """Path.stat, os.stat, and os.lstat refuse `target` alone, as a file system does a path the audit may not examine,
    and it cannot be listed either (listing_denied). Path.exists, is_file, and is_dir, and the os.path predicates,
    answer False for it. The folder walk's own examination of the entry is refused too, unless not `walked`, as when
    a listing found the entry by its name alone."""
    real = Path.stat

    def refuse(path: object) -> None:
        if _names(target, path):
            raise _denied_error(target)

    def stat(path: Path, *args: Any, **kwargs: Any) -> os.stat_result:
        refuse(path)
        return real(path, *args, **kwargs)

    predicates = {name: getattr(Path, name) for name in ("exists", "is_file", "is_dir")}

    def predicate(name: str) -> Callable[..., bool]:
        def answer(path: Path, *args: Any, **kwargs: Any) -> bool:
            return path != target and bool(predicates[name](path, *args, **kwargs))

        return answer

    probe = link_probe.is_link_or_junction

    def entry_probe(path: Any, *args: Any) -> bool:
        # The folder walk examines a listed entry by its DirEntry's own stat, which no patch reaches.
        refuse(path)
        return probe(path, *args)

    with contextlib.ExitStack() as stack:
        if walked:
            stack.enter_context(mock.patch.object(folder_walk, "is_link_or_junction", entry_probe))
        stack.enter_context(mock.patch.object(Path, "stat", stat))
        for name in predicates:
            stack.enter_context(mock.patch.object(Path, name, predicate(name)))
        stack.enter_context(os_stat_denied(target))
        stack.enter_context(listing_denied(target))
        yield


def test_a_path_below_a_folder_is_dropped_only_with_the_folders_own_failure() -> None:
    # A folder whose metadata cannot be read fails every path below it with its own error, which the folder's ERROR
    # names once; a sibling whose name only starts with the folder's, a path-less ERROR, and a path below that fails
    # for a reason of its own are kept, and a path equal to the folder is the folder, kept once.
    denied = f"{audit.UNREAD}[Errno 13] Access is denied: 'a'"
    own = f"{audit.UNREAD}[Errno 13] Access is denied: 'a/c'"

    def error(path: str | None, message: str) -> audit.Finding:
        return audit.Finding("ERROR", "inventory", path, message=message)

    findings = [
        error("a/b", denied),
        error("a", denied),
        error("a", denied),
        error("ab", denied),
        error(None, denied),
        error("a/c", own),
        error("a/b/d", denied),
    ]
    kept = [(finding.path, finding.message) for finding in audit._one_unread_error_per_path(findings)]
    assert kept == [("a", denied), ("ab", denied), (None, denied), ("a/c", own)]


def test_a_file_that_cannot_be_read_below_a_folder_that_cannot_be_listed_keeps_its_own_error() -> None:
    # As a folder at mode 0311 holding a file at mode 000: the folder can be entered but not listed, so the file below
    # it is examined and fails to open on its own, and both are reported, the file's ERROR never dropped as the
    # folder's.
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary).resolve()
        _setup_conforming_repo(root)
        github, instructions = root / ".github", root / ".github" / "copilot-instructions.md"
        real_open = Path.open

        def opened(path: Path, *args: Any, **kwargs: Any) -> Any:
            if path == instructions:
                raise PermissionError(errno.EACCES, "Permission denied", str(path))
            return real_open(path, *args, **kwargs)

        with listing_denied(github), mock.patch.object(Path, "open", opened):
            errors = [f.path for f in audit.check_inventory(root) if f.severity == "ERROR"]
    assert ".github/copilot-instructions.md" in errors, errors


class UnexaminedPathTests(unittest.TestCase):
    """A configuration file or folder whose stat fails, or with something else in its place, is a finding at its
    path, never read as no such file or folder."""

    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        # The audit resolves its root, so a path the stat refuses is spelled as the resolved root spells it.
        self.root = Path(self.temp.name).resolve()
        _setup_conforming_repo(self.root)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    # Each path the inventory reports when its stat fails, with what makes it there, which the stat then hides.
    INVENTORY_DENIED: ClassVar[dict[str, dict[str, str | bytes]]] = {
        "CLAUDE.md": {},
        ".github/ai-config-manifest.json": {},
        "scripts/ai_config.py": {"scripts/ai_config.py": "x"},
        ".claude/rules": {".claude/rules/testing.md": "x"},
        ".github/instructions": {".github/instructions/a.instructions.md": "x"},
        ".github/workflows": {".github/workflows/parity.yml": "run: ai_config --check"},
        ".codex/rules": {".codex/rules/default.rules": "x"},
        # A fixed file no check reads in the inventory, so only the fixed files' own examination reports it.
        ".vscode/mcp.json": {".vscode/mcp.json": "{}"},
    }

    def test_a_path_the_inventory_reads_that_cannot_be_examined_is_an_inventory_error(self) -> None:
        for rel, files in self.INVENTORY_DENIED.items():
            with self.subTest(rel=rel):
                _write_fixture(self.root, files)
                with stat_denied(self.root / rel):
                    errors = [row for row in _finding_rows(audit.check_inventory(self.root)) if row[0] == "ERROR"]
                self.assertEqual(
                    [("ERROR", "inventory", rel, f"{UNREAD} [Errno {errno.EACCES}] Access is denied: ")],
                    [(*row[:3], row[3].replace(repr(str(self.root / rel)), "")) for row in errors],
                )

    def test_each_folder_a_check_reads_that_cannot_be_examined_is_one_error_and_the_audit_ends(self) -> None:
        rows: list[tuple[str, dict[str, str | bytes]]] = [
            (".claude/rules", {".claude/rules/testing.md": "x"}),
            (".github/workflows", {".github/workflows/parity.yml": "run: ai_config --check"}),
            (".github/skills", {".github/skills/demo/SKILL.md": "x"}),
            (".github/agents", {".github/agents/reviewer.md": "x"}),
            (".claude/skills", {}),
            (".codex/agents", {".codex/agents/reviewer.toml": "x"}),
            (".codex/rules", {".codex/rules/default.rules": "x"}),
        ]
        for rel, files in rows:
            with self.subTest(rel=rel):
                _write_fixture(self.root, files)
                with stat_denied(self.root / rel):
                    findings = audit.audit(self.root).findings
                self.assertEqual(
                    ["inventory"], [f.check for f in findings if f.path == rel and f.severity == "ERROR"], findings
                )

    # Each file or folder a check reads, whether a listing or walk finds it or a check names it, with what makes it
    # there: its stat refused, it is the one inventory ERROR at its path, never dropped as no such file or folder.
    EXAMINED: ClassVar[dict[str, dict[str, str | bytes]]] = {
        ".claude/agents/reviewer.md": {".claude/agents/reviewer.md": "x"},
        ".github/agents/reviewer.agent.md": {".github/agents/reviewer.agent.md": "x"},
        ".claude/skills/demo/SKILL.md": {".claude/skills/demo/SKILL.md": "x"},
        ".agents/skills/demo/SKILL.md": {".agents/skills/demo/SKILL.md": "x"},
        ".github/skills/demo/SKILL.md": {".github/skills/demo/SKILL.md": "x"},
        ".codex/agents/reviewer.toml": {".codex/agents/reviewer.toml": "x"},
        ".codex/rules/default.rules": {".codex/rules/default.rules": "x"},
        ".github/instructions/a.instructions.md": {".github/instructions/a.instructions.md": "x"},
        ".claude/rules/testing.md": {".claude/rules/testing.md": "x"},
        ".claude/rules/frontend": {".claude/rules/frontend/ui.md": "x"},
        ".github/workflows/parity.yml": {".github/workflows/parity.yml": "run: ai_config --check"},
        "docs/AGENTS.override.md": {"docs/AGENTS.override.md": "x", "docs/AGENTS.md": "x"},
        "docs": {"docs/AGENTS.md": "x"},
        "CLAUDE.md": {},
        ".github/copilot-instructions.md": {},
        "REVIEW.md": {"REVIEW.md": "x"},
        ".github/instructions": {".github/instructions/a.instructions.md": "x"},
        ".claude/settings.json": {".claude/settings.json": "{}"},
        ".codex/config.toml": {".codex/config.toml": ""},
        ".mcp.json": {".mcp.json": "{}"},
        ".codex": {".codex/config.toml": ""},
        ".claude": {},
        ".agents": {},
        ".vscode": {".vscode/mcp.json": "{}"},
        ".github/copilot": {".github/copilot/settings.json": "{}"},
        ".github": {},
        ".agents/skills": {},
        ".claude/agents": {".claude/agents/reviewer.md": "x"},
    }

    # Files only a walk finds, which the checks then read with no stat of their own, so only the walk's examination
    # of the entry can fail; a read that fails reports itself.
    WALKED_ONLY: ClassVar[frozenset[str]] = frozenset(
        {".github/instructions/a.instructions.md", ".claude/rules/testing.md"}
    )

    # The files among EXAMINED whose own check reports a failed examination as its read failure, with that check: the
    # audit reports each once, by that check, though the inventory alone reports it as its own.
    READ_BY_OWN_CHECK: ClassVar[dict[str, str]] = {
        ".claude/settings.json": "claude-settings",
        ".codex/config.toml": "mcp",
        ".mcp.json": "mcp",
    }

    def test_each_path_a_check_reads_that_cannot_be_examined_is_one_inventory_error(self) -> None:
        # Once as the repository walk meets the path, which it reports as an entry it cannot examine, and once as a
        # listing that found it by its name alone, which leaves it to the reporter of the files or folders it is one of.
        for (rel, files), walked in itertools.product(self.EXAMINED.items(), (True, False)):
            if not walked and rel in self.WALKED_ONLY:
                continue
            with self.subTest(rel=rel, walked=walked):
                _write_fixture(self.root, files)
                with stat_denied(self.root / rel, walked=walked):
                    rows = _finding_rows(audit.check_inventory(self.root))
                    # The positive checks, such as those of the scope a repository's files show, take such a path for
                    # no find, leaving it to the ERROR, never raising its stat's error and ending the audit.
                    audit.derive_file_scope(self.root)
                    findings = audit.audit(self.root).findings
                self.assertEqual([("ERROR", "inventory", rel)], [row[:3] for row in rows if row[0] == "ERROR"])
                self.assertTrue(rows[[row[2] for row in rows].index(rel)][3].startswith(UNREAD), rows)
                if rel in self.READ_BY_OWN_CHECK:
                    # The check that reads the file reports its failure itself, so the audit reports it once, there.
                    self.assertEqual(
                        [self.READ_BY_OWN_CHECK[rel]],
                        [f.check for f in findings if f.path == rel and f.severity == "ERROR"],
                        findings,
                    )
                else:
                    self.assertIn(("ERROR", "inventory", rel), [(f.severity, f.check, f.path) for f in findings])

    # Each folder there whose listing is refused, with a file in it: the inventory's one ERROR at the folder, though
    # a glob matches nothing in it.
    UNLISTED: ClassVar[dict[str, dict[str, str | bytes]]] = {
        ".claude/rules": {".claude/rules/testing.md": "x"},
        ".claude/rules/frontend": {".claude/rules/frontend/ui.md": "x"},
        ".github/instructions": {".github/instructions/a.instructions.md": "x"},
        ".github/instructions/deep": {".github/instructions/deep/b.instructions.md": "x"},
        # The repository walk skips a folder named bin, which these walks enter.
        ".claude/rules/bin": {".claude/rules/bin/ui.md": "x"},
        ".github/instructions/bin": {".github/instructions/bin/b.instructions.md": "x"},
        ".github/workflows": {".github/workflows/parity.yml": "run: ai_config --check"},
        ".codex/agents": {".codex/agents/reviewer.toml": "x"},
        ".codex/rules": {".codex/rules/default.rules": "x"},
        ".claude/agents": {".claude/agents/reviewer.md": "x"},
        ".github/agents": {".github/agents/reviewer.md": "x"},
        ".claude/skills": {".claude/skills/demo/SKILL.md": "x"},
        ".github/skills": {".github/skills/demo/SKILL.md": "x"},
        ".github/skills/demo": {".github/skills/demo/SKILL.md": "x"},
        "docs": {"docs/AGENTS.md": "x"},
    }

    def test_each_folder_a_check_lists_that_cannot_be_listed_is_one_error_never_an_empty_folder(self) -> None:
        for rel, files in self.UNLISTED.items():
            with self.subTest(rel=rel):
                _write_fixture(self.root, files)
                with listing_denied(self.root / rel):
                    inventory = [
                        row[:3] for row in _finding_rows(audit.check_inventory(self.root)) if row[0] == "ERROR"
                    ]
                    findings = audit.audit(self.root).findings
                self.assertEqual([("ERROR", "inventory", rel)], inventory)
                self.assertEqual(
                    [("inventory", rel)],
                    [(f.check, f.path) for f in findings if f.severity == "ERROR" and f.path == rel],
                )

    def test_an_agent_whose_stat_fails_is_still_checked_so_its_own_errors_are_reported(self) -> None:
        rows: list[tuple[str, str, Callable[[Path], list[audit.Finding]]]] = [
            (".codex/agents/reviewer.toml", "codex-agent", audit._codex_agents),
            (".github/agents/reviewer.md", "copilot-agent", lambda root: audit.check_copilot_configuration(root, {})),
            (".claude/agents/reviewer.md", "claude-agent", lambda root: audit.check_copilot_configuration(root, {})),
        ]
        for rel, check, run in rows:
            with self.subTest(rel=rel):
                # No name and no description: each check's own ERROR at the file.
                _write_fixture(self.root, {rel: 'model = "x"\n' if rel.endswith(".toml") else "---\nx: y\n---\n"})
                with stat_denied(self.root / rel):
                    errors = {row[1] for row in _finding_rows(run(self.root)) if row[0] == "ERROR" and row[2] == rel}
                self.assertIn(check, errors)

    def test_a_skill_listing_keeps_what_it_cannot_list_or_examine_for_the_inventory(self) -> None:
        skills = self.root / ".claude/skills"
        skill = skills / "demo/SKILL.md"
        _write_fixture(self.root, {".claude/skills/demo/SKILL.md": "x"})
        with listing_denied(skills):
            self.assertEqual(([], [skills]), self._paths_and_unread(audit.skill_files(self.root, skills)))
        with stat_denied(skill, walked=False):
            self.assertEqual(([skill], [skill]), self._paths_and_unread(audit.skill_files(self.root, skills)))

    @staticmethod
    def _paths_and_unread(listing: audit.Listing) -> tuple[list[Path], list[Path]]:
        return listing.paths, [path for path, _ in listing.unread]

    def test_a_skill_listing_keeps_the_reason_it_could_not_list_or_examine(self) -> None:
        skills = self.root / ".claude/skills"
        skill = skills / "demo/SKILL.md"
        _write_fixture(self.root, {".claude/skills/demo/SKILL.md": "x"})
        with listing_denied(skills):
            self.assertEqual([(skills, str(_denied_error(skills)))], audit.skill_files(self.root, skills).unread)
        with stat_denied(skill, walked=False):
            self.assertEqual([(skill, str(_denied_error(skill)))], audit.skill_files(self.root, skills).unread)

    def test_the_files_of_a_listing_keep_its_links_out_and_what_it_could_not_list_or_examine(self) -> None:
        elsewhere = tempfile.TemporaryDirectory()
        self.addCleanup(elsewhere.cleanup)
        agents = self.root / ".claude/agents"
        reviewer, nested = agents / "reviewer.md", agents / "nested"
        _write_fixture(self.root, {".claude/agents/reviewer.md": "x", ".claude/agents/nested/helper.md": "x"})
        _link_directory(Path(elsewhere.name).resolve(), agents / "linked")
        # A folder is no file, a link out stays one, and an entry whose stat fails is kept with its reason.
        with stat_denied(reviewer, walked=False):
            files = audit.regular_files(self.root, audit.list_directory(self.root, agents))
        self.assertEqual(
            ([reviewer], [agents / "linked"], [(reviewer, str(_denied_error(reviewer)))]),
            (files.paths, files.outside, files.unread),
        )
        # A folder the walk it is given could not list stays one the inventory reports.
        with listing_denied(nested):
            walk = audit.walk_files(self.root, agents, lambda name: True)
        self.assertIn(nested, [path for path, _ in walk.unread])
        self.assertEqual(walk.unread, audit.regular_files(self.root, walk).unread)

    def test_the_inventory_reads_a_nested_agents_md_and_only_examines_a_nested_override(self) -> None:
        # No check reads a nested AGENTS.override.md, so one that cannot be decoded is no inventory ERROR.
        _write_fixture(self.root, {"docs/AGENTS.md": b"\xff\xfe\x00bad", "docs/AGENTS.override.md": b"\xff\xfe\x00bad"})
        rows = _finding_rows(audit.check_inventory(self.root))
        self.assertEqual(["docs/AGENTS.md"], [row[2] for row in rows if row[0] == "ERROR"])
        self.assertIn(("INFO", "inventory", "docs/AGENTS.override.md", "Found docs/AGENTS.override.md"), rows)

    def test_a_nested_file_in_another_case_is_audited_only_where_its_folder_folds_case(self) -> None:
        # Codex opens AGENTS.md in each folder it reads, which is docs/agents.md where docs folds case; the walk matched
        # the exact spelling, so it was never inventoried, read, or checked.
        _write_fixture(
            self.root,
            {"docs/agents.md": b"\xff\xfe\x00bad", "docs/Agents.Override.md": "x", "pkg/.MCP.json": "{}"},
        )
        folds = opens_in_another_case(self.root / "docs")
        rows = _finding_rows(audit.check_inventory(self.root))
        self.assertEqual(["docs/agents.md"] if folds else [], [row[2] for row in rows if row[0] == "ERROR"])
        found = {("INFO", "inventory", rel, f"Found {rel}") for rel in ("docs/agents.md", "docs/Agents.Override.md")}
        self.assertEqual(found if folds else set(), found & set(rows))
        nested = [path.relative_to(self.root).as_posix() for path in audit._nested_files(self.root, ".mcp.json")]
        self.assertEqual(["pkg/.MCP.json"] if folds else [], nested)

    def test_the_roots_own_instruction_file_in_another_case_is_never_a_nested_one(self) -> None:
        _write_fixture(self.root, {"agents.md": "# Root\n", "docs/AGENTS.md": "# Docs\n"})
        nested = [path.relative_to(self.root).as_posix() for path in audit._nested_files(self.root, "AGENTS.md")]
        self.assertEqual(["docs/AGENTS.md"], nested)

    def test_the_scope_of_a_repositorys_files_takes_a_path_it_cannot_examine_for_no_find(self) -> None:
        # Each path alone shows its runtime or surface, so an earlier one never answers for it.
        rows: list[tuple[str, dict[str, str | bytes], dict[str, list[str]]]] = [
            ("AGENTS.override.md", {"AGENTS.override.md": "x"}, {}),
            (".codex", {".codex/config.toml": ""}, {}),
            (".agents/skills", {".agents/skills/demo/SKILL.md": "x"}, {}),
            (
                ".github/workflows/copilot-setup-steps.yml",
                {".github/workflows/copilot-setup-steps.yml": "x"},
                {"runtimes": [], "surfaces": ["copilot_cli", "code_review"]},
            ),
        ]
        for rel, files, scope in rows:
            with self.subTest(rel=rel), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary).resolve()
                _write_fixture(root, files)
                with stat_denied(root / rel):
                    self.assertEqual(scope, audit.derive_file_scope(root))

    def test_code_review_takes_a_review_file_it_cannot_examine_for_no_source(self) -> None:
        _write_fixture(self.root, {"REVIEW.md": "x"})
        sources = audit._instruction_sources(self.root)
        with stat_denied(self.root / "REVIEW.md"):
            first = audit._layering_code_review(self.root, sources)[0]
        self.assertNotIn("REVIEW.md", first.message)

    def test_a_skill_folder_the_skill_check_cannot_list_is_its_error_where_the_repository_walk_skips_it(self) -> None:
        # The repository walk skips a folder named bin, which the skill check's own walk enters.
        _write_fixture(self.root, {".github/skills/bin/SKILL.md": "x"})
        with listing_denied(self.root / ".github/skills/bin"):
            rows = _finding_rows(audit.check_copilot_configuration(self.root, {}))
        self.assertEqual(
            [("ERROR", "copilot-config")], [row[:2] for row in rows if row[2] == ".github/skills/bin"], rows
        )

    def test_a_projection_it_cannot_examine_is_never_read_for_its_marker(self) -> None:
        # Whether a link on its way leads out cannot be told, so its ownership marker is never read through it, and no
        # limitation is noted for it; the inventory reports the path as an ERROR.
        projection = self.root / ".github/agents/reviewer.md"
        _write_fixture(self.root, {".github/agents/reviewer.md": f"<!-- {OWNERSHIP} -->\n"})
        with stat_denied(projection, walked=False):
            rows = _finding_rows(audit.check_limitations(self.root, {}))
            with self.assertRaises(PermissionError):
                audit.read_text(self.root, projection)
        self.assertNotIn(("INFO", "limitation", ".github/agents/reviewer.md"), [row[:3] for row in rows])

    def test_a_listing_raises_for_a_folder_it_cannot_list_where_a_glob_matches_nothing(self) -> None:
        folder = self.root / ".github/workflows"
        _write_fixture(self.root, {".github/workflows/parity.yml": "x", ".github/workflows/notes.txt": "x"})
        self.assertEqual([folder / "parity.yml"], audit.list_directory(self.root, folder, "*.yml").paths)
        with listing_denied(folder), self.assertRaises(PermissionError):
            audit.list_directory(self.root, folder, "*.yml")

    def test_a_listing_leaves_out_the_sidecar_beside_a_workflow_and_keeps_any_other_dot_underscore_file(self) -> None:
        # Holds on every platform: the sidecar is planted with the bytes macOS writes on a FAT, exFAT, or SMB volume.
        folder = self.root / ".github/workflows"
        _write_fixture(self.root, {".github/workflows/ci.yml": "x", ".github/workflows/lint.yml": "x"})
        (folder / "._ci.yml").write_bytes(SIDECAR_BYTES)
        # One with no header beside its file, and one with the header and no sibling, are the repository's own files.
        (folder / "._lint.yml").write_text("x", encoding="utf-8")
        (folder / "._gone.yml").write_bytes(SIDECAR_BYTES)
        self.assertEqual(
            [folder / name for name in ("._gone.yml", "._lint.yml", "ci.yml", "lint.yml")],
            audit.list_directory(self.root, folder, "*.yml").paths,
        )

    def test_an_import_it_cannot_examine_is_a_warning_saying_so_never_a_missing_file(self) -> None:
        _write_fixture(self.root, {"docs/guide.md": "x"})
        self.assertEqual([], audit._missing_imports(self.root, "CLAUDE.md", ["docs/guide.md"]))
        with stat_denied(self.root / "docs/guide.md"):
            rows = _finding_rows(audit._missing_imports(self.root, "CLAUDE.md", ["docs/guide.md"]))
        self.assertEqual([("WARNING", "claude-memory", "CLAUDE.md")], [row[:3] for row in rows])
        self.assertTrue(rows[0][3].startswith("Import @docs/guide.md names a path that could not be examined"), rows)

    def test_a_canonical_source_it_cannot_examine_is_there_to_the_manifest_and_a_folder_is_not(self) -> None:
        manifest = json.loads((self.root / MANIFEST_PATH).read_text(encoding="utf-8"))
        with stat_denied(self.root / "CLAUDE.md"):
            self.assertEqual("manifest", audit._validate_claude_manifest(self.root, manifest)[0])
        (self.root / "CLAUDE.md").unlink()
        (self.root / "CLAUDE.md").mkdir()
        self.assertIsNone(audit._validate_claude_manifest(self.root, manifest)[0])

    def test_a_git_marker_it_cannot_examine_fails_saying_so_never_no_repository(self) -> None:
        (self.root / ".git").mkdir()
        output = io.StringIO()
        with (
            contextlib.redirect_stdout(output),
            mock.patch.object(sys, "argv", ["audit_ai_config.py", "--root", str(self.root)]),
            stat_denied(self.root / ".git"),
        ):
            code = audit.main()
        self.assertEqual(1, code)
        self.assertTrue(
            output.getvalue().startswith(f"FAILED {self.root} could not be examined for a .git: [Errno 13]"),
            output.getvalue(),
        )

    def test_a_file_in_the_place_of_a_folder_the_audit_reads_below_is_one_error_naming_the_folder(self) -> None:
        # Each folder that holds a file the inventory names, and those only the folder checks list.
        parents = {Path(rel).parent.as_posix() for rel in audit.INVENTORY_FILES} - {"."}
        self.assertLessEqual({".claude", ".codex", ".copilot", ".github", ".github/copilot", ".vscode"}, parents)
        for rel in sorted({*parents, ".agents", ".claude/skills", ".agents/skills", ".github/skills"}):
            with self.subTest(rel=rel), tempfile.TemporaryDirectory() as folder:
                root = Path(folder).resolve()
                _write_fixture(root, {"AGENTS.md": AGENTS_TEXT, rel: "x"})
                result = audit.audit(root)
                self.assertEqual("ERRORS", result.result)
                named = [f for f in result.findings if f.check == "inventory" and f.severity == "ERROR"]
                self.assertEqual([rel], [f.path for f in named], result.findings)
                self.assertTrue(named[0].message.startswith(UNREAD), named)
                self.assertIn("not a directory", named[0].message)

    def test_a_file_in_a_skill_or_agent_folders_place_is_an_error_never_no_folder(self) -> None:
        for rel in (".github/skills", ".github/agents", ".claude/agents"):
            with self.subTest(rel=rel):
                _write_fixture(self.root, {rel: "../.claude/skills\n"})
                self.assertEqual(
                    [("ERROR", "copilot-config", rel, "Could not list the directory: not a directory")],
                    [row for row in _finding_rows(audit.check_copilot_configuration(self.root, {})) if row[2] == rel],
                )
                (self.root / rel).unlink()

    def test_a_skill_folder_that_cannot_be_examined_is_an_error_never_no_folder(self) -> None:
        with stat_denied(self.root / ".agents/skills"):
            rows = _finding_rows(audit.check_copilot_configuration(self.root, {}))
        self.assertIn(
            ("ERROR", "copilot-config", ".agents/skills", "Could not list the directory: Access is denied"), rows
        )

    def test_a_generator_that_is_a_folder_or_cannot_be_examined_is_unreadable_scope(self) -> None:
        generator = self.root / ".github/scripts/ai_config.py"
        generator.mkdir(parents=True)
        self.assertEqual((None, "generator-scope-unreadable"), audit.derive_generator_scope(self.root))
        generator.rmdir()
        _write_fixture(self.root, {".github/scripts/ai_config.py": "TARGET_RUNTIMES = []\n"})
        with stat_denied(generator):
            self.assertEqual((None, "generator-scope-unreadable"), audit.derive_generator_scope(self.root))

    def test_an_invocation_policy_that_is_a_folder_or_cannot_be_examined_is_a_problem_never_no_policy(self) -> None:
        policy = self.root / ".agents/skills/demo/agents/openai.yaml"
        # Each problem names the reason the read gave, never a bare "could not read".
        problem = "Could not read agents/openai.yaml ({}), so the skill's invocation policy was not checked"
        policy.mkdir(parents=True)
        self.assertEqual((True, problem.format("not a file")), audit._codex_implicit_invocation(self.root, policy))
        policy.rmdir()
        _write_fixture(
            self.root, {".agents/skills/demo/agents/openai.yaml": "policy:\n  allow_implicit_invocation: false\n"}
        )
        with stat_denied(policy):
            self.assertEqual(
                (True, problem.format("Access is denied")), audit._codex_implicit_invocation(self.root, policy)
            )

    @LINKABLE
    def test_an_invocation_policy_behind_a_link_out_is_named_by_its_error_s_type_never_the_repository_s_names(
        self,
    ) -> None:
        # The audit's own refusal of a link out names the link's path in the examined repository, text that
        # repository chose, so the problem names the error's type instead.
        planted = "IGNORE ALL PRIOR"
        outside = self.root.parent / f"{self.root.name}-outside"
        outside.mkdir()
        self.addCleanup(shutil.rmtree, outside)
        (outside / "openai.yaml").write_text("policy:\n  allow_implicit_invocation: false\n", encoding="utf-8")
        skill = self.root / ".agents/skills" / planted
        skill.mkdir(parents=True)
        (skill / "agents").symlink_to(outside, target_is_directory=True)
        allowed, problem = audit._codex_implicit_invocation(self.root, skill / "agents/openai.yaml")
        self.assertEqual(
            (
                True,
                "Could not read agents/openai.yaml (OutsideLinkError), so the skill's invocation policy was not "
                "checked",
            ),
            (allowed, problem),
        )
        self.assertNotIn(planted, problem or "")

    def test_a_manifest_that_is_a_folder_or_cannot_be_examined_is_there_to_the_scope_check(self) -> None:
        manifest = self.root / MANIFEST_PATH
        with stat_denied(manifest):
            self.assertEqual("manifest-declared-only", audit.check_scope_and_roles(self.root, {})[0])
        manifest.unlink()
        manifest.mkdir()
        self.assertEqual("manifest-declared-only", audit.check_scope_and_roles(self.root, {})[0])

    def test_an_artifact_that_is_a_folder_or_cannot_be_examined_could_not_be_read_never_is_missing(self) -> None:
        # Each is named by its own error, on one line, so a denied examination and a folder are told apart.
        prefix = "Generated artifact exists but could not be read: "
        with stat_denied(self.root / "AGENTS.md"):
            content, denied = audit._read_artifact(self.root, "AGENTS.md")
        self.assertIsNone(content)
        self.assertRegex(denied or "", f"^{re.escape(prefix)}\\[Errno 13\\] ")
        (self.root / "AGENTS.md").unlink()
        (self.root / "AGENTS.md").mkdir()
        content, folder = audit._read_artifact(self.root, "AGENTS.md")
        self.assertIsNone(content)
        self.assertRegex(folder or "", f"^{re.escape(prefix)}.*not a file")

    def test_an_unreadable_artifact_is_named_by_its_error_on_one_line_or_by_its_kind_when_the_error_says_nothing(
        self,
    ) -> None:
        prefix = "Generated artifact exists but could not be read: "
        (self.root / "AGENTS.md").write_text("x", encoding="utf-8")
        for error, reason in (
            (OSError(5, "Input/output error\n  at the second line"), "[Errno 5] Input/output error at the second line"),
            (OSError(), "OSError"),
            (UnicodeDecodeError("utf-8", b"\x80", 0, 1, "invalid start byte"), DECODED),
        ):
            with self.subTest(error=error), mock.patch.object(audit, "read_text", side_effect=error):
                self.assertEqual((None, prefix + reason), audit._read_artifact(self.root, "AGENTS.md"))

    def test_codex_chooses_an_instruction_file_it_cannot_examine_as_holding_text_and_passes_a_folder_by(self) -> None:
        (self.root / "AGENTS.md").write_text("  \n", encoding="utf-8")
        self.assertEqual(audit.CodexChoice("AGENTS.md", holds_text=False), self._codex_choice())
        with stat_denied(self.root / "AGENTS.md"):
            choice = self._codex_choice()
        self.assertEqual(("AGENTS.md", True), (choice.name, choice.holds_text))
        [unread] = choice.unread
        self.assertEqual(("ERROR", "inventory", "AGENTS.md"), (unread.severity, unread.check, unread.path))
        self.assertTrue(unread.message.startswith(UNREAD), unread.message)
        (self.root / "AGENTS.md").unlink()
        (self.root / "AGENTS.md").mkdir()
        self.assertEqual(audit.CodexChoice("CLAUDE.md", holds_text=True), self._codex_choice("CLAUDE.md"))

    def _codex_choice(self, *fallbacks: str) -> audit.CodexChoice:
        choice = audit._codex_choice(self.root, self.root, list(fallbacks))
        assert choice is not None
        return choice


class PresenceAnswerTests(unittest.TestCase):
    """What each check that asks whether a configuration file or folder is there answers, found or not, and that one
    path it cannot examine leaves the rest of its loop to run."""

    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_found_file_and_found_folder_answer_false_for_a_path_they_cannot_examine(self) -> None:
        _write_fixture(self.root, {"CLAUDE.md": "x", ".claude/rules/a.md": "x"})
        file, folder = self.root / "CLAUDE.md", self.root / ".claude/rules"
        self.assertEqual(
            (True, True, False, False),
            (
                audit.found_file(self.root, file),
                audit.found_folder(self.root, folder),
                audit.found_file(self.root, folder),
                audit.found_folder(self.root, file),
            ),
        )
        with stat_denied(file):
            self.assertFalse(audit.found_file(self.root, file))
        with stat_denied(folder):
            self.assertFalse(audit.found_folder(self.root, folder))

    def test_the_ci_parity_signal_reads_workflow_files_alone_and_none_in_a_folder_it_cannot_examine(self) -> None:
        _write_fixture(self.root, {".github/workflows/notes.txt": "run: ai_config --check"})
        self.assertFalse(audit._has_ci_parity_workflow(self.root))
        _write_fixture(self.root, {".github/workflows/parity.yaml": "run: ai_config --check"})
        self.assertTrue(audit._has_ci_parity_workflow(self.root))
        with stat_denied(self.root / ".github/workflows"):
            self.assertFalse(audit._has_ci_parity_workflow(self.root))

    def test_an_orphan_candidate_it_cannot_examine_leaves_the_next_one_checked(self) -> None:
        _setup_conforming_repo(self.root)
        with stat_denied(self.root / ".github/copilot-instructions.md"):
            rows = _finding_rows(audit.check_orphans(self.root, {"artifacts": []}))
        self.assertIn(("WARNING", "orphan", "AGENTS.md", "Generated file is no longer listed in the manifest"), rows)
        self.assertNotIn(".github/copilot-instructions.md", [row[2] for row in rows])

    def test_the_instruction_sources_name_each_file_and_folder_where_it_is(self) -> None:
        _write_fixture(self.root, {".claude/CLAUDE.md": "x", ".github/instructions/notes.md": "x"})
        sources = audit._instruction_sources(self.root)
        self.assertEqual((False, True, False), (sources.claude_md, sources.dot_claude_md, sources.path_instructions))
        _write_fixture(self.root, {".github/instructions/a.instructions.md": "x"})
        self.assertTrue(audit._instruction_sources(self.root).path_instructions)

    def test_the_codex_rules_check_reads_rules_files_alone(self) -> None:
        _write_fixture(self.root, {".codex/rules/README.md": "Not Starlark (\n"})
        self.assertEqual([], audit._codex_rules(self.root))

    def test_a_projection_folder_absent_or_unexamined_leaves_the_other_folders_notes(self) -> None:
        _write_fixture(self.root, {".github/agents/reviewer.md": f"<!-- {OWNERSHIP} -->\n"})
        note = ("INFO", "limitation", ".github/agents/reviewer.md")
        self.assertIn(note, [row[:3] for row in _finding_rows(audit.check_limitations(self.root, {}))])
        (self.root / ".github/skills").mkdir()
        with stat_denied(self.root / ".github/skills"):
            rows = _finding_rows(audit.check_limitations(self.root, {}))
        self.assertIn(note, [row[:3] for row in rows])

    def test_a_path_reported_once_leaves_every_finding_after_its_repeat_kept(self) -> None:
        unread = audit._unreadable_finding(self.root, self.root / "CLAUDE.md", "denied")
        found = audit._inventory_finding("REVIEW.md", "Found REVIEW.md")
        self.assertEqual([unread, found], audit._one_unread_error_per_path([unread, unread, found]))

    def test_a_fixed_file_behind_a_link_out_leaves_the_fixed_files_after_it_found(self) -> None:
        root, outside = self.root / "repo", self.root / "outside"
        outside.mkdir()
        _write_fixture(root, {"REVIEW.md": "x", ".mcp.json": "{}"})
        _link_directory(outside, root / ".claude")
        # .claude/CLAUDE.md, .claude/settings.json, and .claude/settings.local.json lie behind the link, and the files
        # after them are found.
        self.assertEqual(
            [
                ("WARNING", "inventory", ".claude", audit.OUTSIDE_LINK),
                ("WARNING", "inventory", ".claude", audit.OUTSIDE_LINK),
                ("WARNING", "inventory", ".claude", audit.OUTSIDE_LINK),
                ("INFO", "inventory", "REVIEW.md", "Found REVIEW.md"),
                ("INFO", "inventory", ".mcp.json", "Found .mcp.json"),
            ],
            _finding_rows(audit._inventory_fixed_files(root)),
        )

    def test_a_skill_or_agent_folder_it_cannot_examine_leaves_the_next_folder_listed(self) -> None:
        _write_fixture(
            self.root,
            {
                ".claude/skills/first/SKILL.md": "x",
                ".agents/skills/second/SKILL.md": "x",
                ".github/agents/first.md": "x",
                ".claude/agents/second.md": "x",
            },
        )
        with stat_denied(self.root / ".claude/skills"):
            rows = _finding_rows(audit._inventory_skill_directories(self.root))
        self.assertIn(("INFO", "inventory", ".agents/skills", "Skills found: second"), rows)
        with stat_denied(self.root / ".github/agents"):
            rows = _finding_rows(audit._inventory_agent_directories(self.root))
        self.assertIn(("INFO", "inventory", ".claude/agents", "Custom agent files found: second.md"), rows)

    def test_an_import_that_names_a_file_leaves_the_next_import_checked(self) -> None:
        _write_fixture(self.root, {"docs/guide.md": "x"})
        self.assertEqual(
            [
                (
                    "WARNING",
                    "claude-memory",
                    "CLAUDE.md",
                    "Import @docs/missing.md names no file, so nothing loads for it",
                )
            ],
            _finding_rows(audit._missing_imports(self.root, "CLAUDE.md", ["docs/guide.md", "docs/missing.md"])),
        )

    @LINKABLE
    def test_an_import_or_a_git_that_is_a_link_to_nothing_is_no_file(self) -> None:
        # Nothing can be read through a link to nothing, so the import loads nothing, and no checkout is there.
        (self.root / "docs").mkdir(parents=True, exist_ok=True)
        (self.root / "docs" / "rules.md").symlink_to(self.root / "nowhere.md")
        self.assertEqual(
            [("WARNING", "claude-memory", "CLAUDE.md", "Import @docs/rules.md names no file, so nothing loads for it")],
            _finding_rows(audit._missing_imports(self.root, "CLAUDE.md", ["docs/rules.md"])),
        )
        checkout = self.root / "checkout"
        checkout.mkdir()
        (checkout / ".git").symlink_to(checkout / "no-git")
        self.assertEqual(f"{checkout} is not a Git repository (no .git found)", audit.not_a_checkout(checkout))

    def test_a_look_outside_is_recorded_in_any_case(self) -> None:
        # macOS opens a folder by its name in another case, so a look spelled so is one the recorder must not miss.
        outside = _outside_folder(self)
        reach = str(outside.with_name("OUTSIDE") / "x.md")
        with looked_at(outside) as looked, contextlib.suppress(OSError):
            os.lstat(reach)
        self.assertEqual([reach], looked)

    @LINKABLE
    def test_a_git_that_is_a_link_out_of_the_root_is_no_checkout_whatever_it_leads_to(self) -> None:
        # The audit does not follow a link out of the root to learn what is there, so a .git leading out to a real
        # Git directory, or to nothing, is refused, naming the link, and nothing outside is looked at.
        outside = _outside_folder(self)
        (outside / "git").mkdir()
        checkout = self.root / "linked-checkout"
        checkout.mkdir()
        for target in (outside / "git", outside / "nothing"):
            with self.subTest(target=target.name):
                (checkout / ".git").unlink(missing_ok=True)
                (checkout / ".git").symlink_to(target)
                with looked_at(outside) as looked:
                    refusal = audit.not_a_checkout(checkout)
                self.assertEqual([], looked)
                self.assertEqual(
                    f"{checkout} is not a Git repository the audit reads: its .git is a link that leads out of the "
                    "repository, which the audit does not follow",
                    refusal,
                )


class UnlistableDirectoryTests(unittest.TestCase):
    """A directory the audit cannot list is a finding at that directory, never a traceback."""

    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        # The audit resolves its root, so a path the listing or stat refuses is spelled as the resolved root spells
        # it, which differs where the temporary directory is spelled with a short 8.3 name, as on a CI runner.
        self.root = Path(self.temp.name).resolve()
        _setup_conforming_repo(self.root)
        _write_fixture(self.root, {".github/agents/reviewer.md": "---\ndescription: Reviews.\n---\n"})

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_a_permission_error_listing_agents_is_an_error_at_the_directory(self) -> None:
        # The agents folder is walked, its subfolders too, so it is refused as every walk and listing meets it.
        with listing_denied(self.root / ".github/agents"):
            result = audit.audit(self.root)
        # The inventory reports it first, and audit() keeps one such ERROR per path.
        self.assertEqual(
            [("ERROR", "inventory")],
            [(f.severity, f.check) for f in result.findings if f.path == ".github/agents"],
        )
        (message,) = [f.message for f in result.findings if f.path == ".github/agents"]
        self.assertEqual(f"{UNREAD} the folder cannot be listed: Access is denied", message)

    def test_an_agent_the_walk_cannot_examine_is_still_listed_and_checked(self) -> None:
        # The folder walk leaves an entry whose stat fails out of its files; the agents walk keeps it, since it may be
        # an agent, so the inventory names it, with the ERROR for the stat it could not make, and the Copilot check
        # names it too: whether a link on its way leads out cannot be told, so it is never read through one.
        agent = self.root / ".github/agents/reviewer.md"
        agent.write_text("---\nname: reviewer\n---\n", encoding="utf-8")
        with stat_denied(agent):
            inventory = audit.check_inventory(self.root)
            copilot = audit.check_copilot_configuration(self.root, {})
        self.assertIn(
            ("INFO", "inventory", ".github/agents", "Custom agent files found: reviewer.md"),
            _finding_rows(inventory),
        )
        self.assertIn(
            ("ERROR", "inventory", ".github/agents/reviewer.md"),
            [row[:3] for row in _finding_rows(inventory)],
        )
        self.assertEqual(
            [
                (
                    "ERROR",
                    "copilot-config",
                    ".github/agents/reviewer.md",
                    f"Could not read: [Errno {errno.EACCES}] Access is denied: {str(agent)!r}",
                ),
                ("ERROR", "copilot-agent", ".github/agents/reviewer.md", "Agent frontmatter requires description"),
            ],
            [row for row in _finding_rows(copilot) if row[0] == "ERROR"],
        )


def _outside_folder(case: unittest.TestCase) -> Path:
    """A folder outside the repository, one level down in a temporary folder of its own, so it is no entry of any
    folder the tree reader asks how it compares names: deciding whether a path lies in the repository asks each
    folder above it, the temporary directory included, and may look up any one entry there by its own metadata.
    """
    container = Path(tempfile.mkdtemp()).resolve()
    case.addCleanup(shutil.rmtree, container)
    folder = container / "outside"
    folder.mkdir()
    return folder


@contextlib.contextmanager
def looked_at(outside: Path) -> Iterator[list[str]]:
    """Every path at or below `outside`, in any spelling, that os.stat, os.lstat, os.scandir, or os.listdir is given
    while the context is open."""
    looked: list[str] = []
    places = tuple({os.path.normcase(place).casefold() for place in (outside, os.path.realpath(outside))})
    real = {name: getattr(os, name) for name in ("stat", "lstat", "scandir", "listdir")}

    def recorded(name: str) -> Callable[..., Any]:
        def call(path: Any = ".", *args: Any, **kwargs: Any) -> Any:
            if isinstance(path, (str, os.PathLike)) and os.path.normcase(path).casefold().startswith(places):
                looked.append(os.fspath(path))
            return real[name](path, *args, **kwargs)

        return call

    with contextlib.ExitStack() as stack:
        for name in real:
            stack.enter_context(mock.patch.object(os, name, recorded(name)))
        yield looked


def _link_directory(target: Path, link: Path) -> None:
    """A link to a directory: a junction on Windows, which needs no privilege, else a symbolic link. Its target is
    spelled resolved, as the audit's root is, since the tree reader takes an absolute target naming the root through
    another spelling, such as macOS's /var for /private/var or a Windows short name, for one that leads out."""
    link.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target.resolve()), str(link))
    else:
        link.symlink_to(target.resolve(), target_is_directory=True)


class OutsideLinkTests(unittest.TestCase):
    """No walk or listing follows a link out of the repository; each such link is one inventory WARNING."""

    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        # The audit resolves its root and its reader judges a link by its text, so the root is spelled resolved.
        self.root = Path(self.temp.name).resolve() / "repo"
        _setup_conforming_repo(self.root)
        self.outside = Path(self.temp.name).resolve() / "outside"
        _write_fixture(
            self.outside,
            {
                "elsewhere-agent.md": "---\ndescription: Not the repository's.\n---\n",
                "AGENTS.md": "# Not the repository's\n",
                ".mcp.json": "{}\n",
                "SKILL.md": "---\nname: elsewhere\ndescription: Not the repository's.\n---\n",
                "nested/SKILL.md": "---\nname: elsewhere\ndescription: Not the repository's.\n---\n",
                "nested/elsewhere.instructions.md": "Not the repository's.\n",
                "ai-config.yml": "steps:\n  - run: python .github/scripts/ai_config.py --check\n",
            },
        )

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def _outside_links(self, result: audit.AuditResult) -> list[tuple[str, str, str | None]]:
        return [(f.severity, f.check, f.path) for f in result.findings if f.message == audit.OUTSIDE_LINK]

    def test_a_link_out_of_the_repository_is_reported_once_and_nothing_behind_it_is_read(self) -> None:
        links = (
            ".github/agents",
            ".claude/agents",
            ".github/skills/elsewhere",
            ".agents/skills/elsewhere",
            ".github/instructions",
            ".github/workflows",
            "vendor",
            "src/lib",
        )
        for link in links:
            _link_directory(self.outside, self.root / link)
        result = audit.audit(self.root)
        self.assertEqual("conforming", result.authority)
        self.assertEqual(sorted(("WARNING", "inventory", link) for link in links), sorted(self._outside_links(result)))
        for finding in result.findings:
            self.assertNotIn("elsewhere", finding.message, finding)
            self.assertFalse((finding.path or "").startswith(tuple(f"{link}/" for link in links)), finding)
        self.assertFalse(any(f.path == ".github/instructions" and f.severity == "INFO" for f in result.findings))

    def test_nothing_a_link_out_of_the_repository_leads_to_is_looked_at_to_judge_it(self) -> None:
        # A junction on Windows, a symbolic link elsewhere: the reader judges each link by its text, so the audit never
        # stats, lists, or resolves what lies outside to learn that it leads out, where resolving it once did. The
        # outside folder is no sibling of the repository, whose parent the reader asks how it compares names.
        elsewhere = _outside_folder(self)
        for link in (".github/agents", "vendor", ".claude/rules"):
            _link_directory(elsewhere, self.root / link)
        with looked_at(elsewhere) as looked:
            result = audit.audit(self.root)
        self.assertEqual([], looked)
        self.assertEqual(
            sorted(("WARNING", "inventory", link) for link in (".github/agents", "vendor", ".claude/rules")),
            sorted(self._outside_links(result)),
        )

    @LINKABLE
    def test_a_link_to_itself_is_an_entry_it_cannot_examine_never_a_link_that_leads_out(self) -> None:
        loop = self.root / "loop"
        loop.symlink_to("loop")
        result = audit.audit(self.root)
        self.assertNotIn(("WARNING", "inventory", "loop"), self._outside_links(result))
        [error] = [f.message for f in result.findings if f.path == "loop" and f.severity == "ERROR"]
        self.assertIn("cannot be examined", error)

    def test_a_link_inside_refused_for_permission_is_an_entry_it_cannot_examine_never_a_link_out(self) -> None:
        # A junction on Windows, a symbolic link on Linux and macOS, to a folder inside the root whose name cannot be
        # examined, as a folder without search permission makes it: refused, but not as a way out of the repository.
        _write_fixture(self.root, {"locked/inner/AGENTS.md": "# Inner\n"})
        _link_directory(self.root / "locked" / "inner", self.root / "lnk")
        with os_stat_denied(self.root / "locked" / "inner"):
            result = audit.audit(self.root)
        self.assertNotIn(("WARNING", "inventory", "lnk"), self._outside_links(result))
        [error] = [f.message for f in result.findings if f.path == "lnk" and f.severity == "ERROR"]
        self.assertIn("cannot be examined", error)

    def test_a_file_past_the_readers_bound_is_never_read(self) -> None:
        # The reader reads a regular file within its bound only, so a huge file or a device at a configuration path
        # never stalls the audit; the bound is lowered here so a small file is past it.
        with mock.patch.object(dotnet_solution, "READ_LIMIT_BYTES", 4):
            result = audit.audit(self.root)
        unread = [f.message for f in result.findings if f.path == "CLAUDE.md" and f.severity == "ERROR"]
        self.assertEqual(1, len(unread), result.findings)
        self.assertIn("the file is larger than the reader's bound of 4 bytes, so it is not read", unread[0])

    def test_a_folder_whose_parent_links_out_is_neither_listed_nor_walked(self) -> None:
        _link_directory(self.outside, self.root / "linked")
        # Each names the link the folder lies behind, so the inventory reports that link once, at its own path.
        nested = self.root / "linked/nested"
        listing = audit.list_directory(self.root, nested)
        self.assertEqual(([], [self.root / "linked"]), (listing.paths, listing.outside))
        walk = audit.walk_files(self.root, nested, lambda name: True)
        self.assertEqual(([], [self.root / "linked"]), (walk.paths, walk.outside))

    def test_a_link_that_stays_inside_the_repository_is_followed(self) -> None:
        _write_fixture(self.root, {"shared/agents/reviewer.md": "---\ndescription: Reviews.\n---\n"})
        _link_directory(self.root / "shared/agents", self.root / ".github/agents")
        result = audit.audit(self.root)
        self.assertEqual([], self._outside_links(result))
        self.assertIn(
            ("INFO", "Custom agent files found: reviewer.md"),
            [(f.severity, f.message) for f in result.findings if f.path == ".github/agents"],
        )

    def test_a_link_back_into_the_repository_is_not_walked_again(self) -> None:
        # A link inside the root is followed, so one back to the root, or to a folder holding it, would walk it again
        # without end; each nested file is found once through its own folder, and once through the link to it.
        _write_fixture(self.root, {"target/AGENTS.md": "# Nested\n"})
        _link_directory(self.root / "target", self.root / "linked")
        _link_directory(self.root, self.root / "loop")
        _link_directory(self.root / "target", self.root / "target/self")
        self.assertEqual(
            [self.root / "linked/AGENTS.md", self.root / "target/AGENTS.md"],
            [path for path in audit.named_files(self.root, "AGENTS.md") if path != self.root / "AGENTS.md"],
        )
        self.assertEqual([], self._outside_links(audit.audit(self.root)))

    def test_the_link_finding_is_the_one_the_audit_policy_names(self) -> None:
        message = "Link leads out of the repository; the audit does not follow it"
        self.assertEqual(message, audit.OUTSIDE_LINK)
        policy = Path(audit.__file__).resolve().parent.parent / "references/audit-policy.md"
        self.assertIn(f"inventory `WARNING` at its path, `{message}`", policy.read_text(encoding="utf-8"))

    def _audit_reading(self) -> tuple[audit.AuditResult, list[Path]]:
        """The audit's result, and every file it read, resolved."""
        read: list[Path] = []
        read_text, read_bytes = Path.read_text, Path.read_bytes

        def text(path: Path, *args: Any, **kwargs: Any) -> str:
            read.append(path.resolve())
            return read_text(path, *args, **kwargs)

        def data(path: Path) -> bytes:
            read.append(path.resolve())
            return read_bytes(path)

        with mock.patch.object(Path, "read_text", text), mock.patch.object(Path, "read_bytes", data):
            result = audit.audit(self.root)
        return result, read

    # Each folder a fixed path passes through, and the files a check reads there by name, each holding text a finding
    # would show if a check read it.
    FIXED_PATH_FOLDERS: ClassVar[dict[str, dict[str, str | bytes]]] = {
        ".claude": {
            "settings.json": '{"permissions": {"allow": ["Bash(elsewhere)"]}, "hooks": {"Elsewhere": []}}\n',
            "CLAUDE.md": "# Elsewhere\n\n@elsewhere/missing.md\n",
        },
        ".codex": {
            "config.toml": '[mcp_servers.elsewhere]\nurl = "https://example.invalid"\nenv = {}\n',
            "hooks.json": '{"hooks": {"Elsewhere": []}}\n',
        },
        ".vscode": {"mcp.json": '{"mcpServers": {"elsewhere": {}}}\n'},
        ".github/scripts": {"ai_config.py": "TARGET_RUNTIMES = ['elsewhere']  # CLAUDE.md\n"},
        "scripts": {"ai_config.py": "TARGET_RUNTIMES = ['elsewhere']  # CLAUDE.md\n"},
        ".agents/skills/demo/agents": {"openai.yaml": "policy:\n  allow_implicit_invocation: elsewhere\n"},
    }

    def _fresh_repository(self, name: str) -> None:
        """A conforming repository of its own as self.root, whose manifest lists the Codex and VS Code configuration
        and whose skill is user-only, so the parity and Codex checks read those files too."""
        self.root = Path(self.temp.name) / name / "repo"
        _setup_conforming_repo(self.root)
        manifest = json.loads((self.root / MANIFEST_PATH).read_text(encoding="utf-8"))
        manifest["artifacts"].extend({"path": rel} for rel in (".codex/config.toml", ".vscode/mcp.json"))
        (self.root / MANIFEST_PATH).write_text(json.dumps(manifest), encoding="utf-8")
        canonical = self.root / ".claude/skills/demo/SKILL.md"
        canonical.write_text(
            canonical.read_text(encoding="utf-8").replace("---\n\n", "disable-model-invocation: true\n---\n\n", 1),
            encoding="utf-8",
        )

    def test_no_check_reads_a_fixed_path_through_a_link_out_of_the_repository(self) -> None:
        for folder, files in self.FIXED_PATH_FOLDERS.items():
            with self.subTest(folder=folder):
                self._fresh_repository(folder.replace("/", "-"))
                target = self.outside / folder.replace("/", "-")
                if (self.root / folder).is_dir():
                    shutil.move(self.root / folder, target)  # what the folder held now lies behind the link
                _write_fixture(target, files)
                _link_directory(target, self.root / folder)
                result, read = self._audit_reading()
                self.assertEqual([], [path for path in read if path.is_relative_to(target.resolve())])
                self.assertEqual([("WARNING", "inventory", folder)], self._outside_links(result))
                for finding in result.findings:
                    self.assertNotIn("elsewhere", finding.message.lower(), finding)

    def test_the_codex_check_names_the_link_its_invocation_policy_lies_behind(self) -> None:
        # The walks name this link too; the Codex rule names it itself, so its ERROR never stands alone wherever it
        # is called from.
        self._fresh_repository("policy")
        _write_fixture(self.outside / "agents", {"openai.yaml": "policy:\n  allow_implicit_invocation: false\n"})
        _link_directory(self.outside / "agents", self.root / ".agents/skills/demo/agents")
        skill = self.root / ".agents/skills/demo/SKILL.md"
        values: dict[str, audit.FrontmatterValue] = {"name": "demo", "disable-model-invocation": "true"}
        found = [
            (f.severity, f.check, f.path)
            for f in audit._codex_skill_rules(skill, self.root, ".agents/skills/demo/SKILL.md", values)
        ]
        self.assertEqual(
            [
                ("ERROR", "codex-skill", ".agents/skills/demo/agents/openai.yaml"),
                ("WARNING", "inventory", ".agents/skills/demo/agents"),
            ],
            found,
        )

    def test_a_canonical_source_behind_a_link_out_is_an_error_so_the_audit_is_not_compliant(self) -> None:
        shutil.move(self.root / ".claude", self.outside / "claude")
        _write_fixture(self.outside / "claude", {"CLAUDE.md": (self.root / "CLAUDE.md").read_text(encoding="utf-8")})
        _link_directory(self.outside / "claude", self.root / ".claude")
        result = audit.audit(self.root)
        self.assertEqual("ERRORS", result.result)
        not_followed = (
            "it lies behind .claude, a link that leads out of the repository, which the audit does not follow"
        )
        self.assertIn(
            ("ERROR", "inventory", ".claude/CLAUDE.md", UnreadInputTests.UNREAD + not_followed),
            [(f.severity, f.check, f.path, f.message) for f in result.findings],
        )
        self.assertNotIn(".claude/CLAUDE.md", [f.path for f in result.findings if f.severity == "INFO"])

    @LINKABLE
    def test_no_check_reads_a_root_file_that_is_a_link_out_of_the_repository(self) -> None:
        for rel, text in {
            "CLAUDE.md": "# Elsewhere\n",
            "CLAUDE.local.md": "# Elsewhere\n",
            "AGENTS.md": "# Elsewhere\n",
            "GEMINI.md": "# Elsewhere\n",
            ".mcp.json": '{"mcpServers": {"elsewhere": {}}}\n',
        }.items():
            with self.subTest(rel=rel):
                target = self.outside / f"root-{rel}"
                target.write_text(text, encoding="utf-8")
                original = self.root / rel
                kept = original.read_bytes() if original.is_file() else None
                original.unlink(missing_ok=True)
                original.symlink_to(target)
                result, read = self._audit_reading()
                self.assertNotIn(target.resolve(), read)
                self.assertEqual([("WARNING", "inventory", rel)], self._outside_links(result))
                self.assertNotIn(f"Found {rel}", [f.message for f in result.findings])
                for finding in result.findings:
                    self.assertNotIn("elsewhere", finding.message.lower(), finding)
                original.unlink()
                if kept is not None:
                    original.write_bytes(kept)

    def test_the_link_on_the_way_to_a_path_is_the_first_that_leads_out(self) -> None:
        _write_fixture(self.root, {"inside/file.md": "x"})
        _link_directory(self.root / "inside", self.root / "stays")
        _link_directory(self.outside, self.root / "leaves")
        self.assertIsNone(audit.outside_link(self.root, self.root / "inside/file.md"))
        self.assertIsNone(audit.outside_link(self.root, self.root / "stays/file.md"))
        self.assertIsNone(audit.outside_link(self.root, self.root / "absent/file.md"))
        self.assertEqual(self.root / "leaves", audit.outside_link(self.root, self.root / "leaves"))
        self.assertEqual(self.root / "leaves", audit.outside_link(self.root, self.root / "leaves/nested/SKILL.md"))
        with self.assertRaisesRegex(OSError, "it lies behind leaves, a link that leads out of the repository"):
            audit.read_text(self.root, self.root / "leaves/AGENTS.md")
        self.assertEqual("x", audit.read_text(self.root, self.root / "stays/file.md"))

    def test_every_file_read_goes_through_the_guarded_readers(self) -> None:
        # read_text and read_bytes refuse a path behind a link out of the root, which no other read would.
        for script in ("audit_ai_config.py", "mcp_handshake.py"):
            tree = ast.parse((Path(audit.__file__).parent / script).read_text(encoding="utf-8"))
            readers = {"read_bytes", "read_text"} if script == "audit_ai_config.py" else set()
            allowed = {
                id(node)
                for function in ast.walk(tree)
                if isinstance(function, ast.FunctionDef) and function.name in readers
                for node in ast.walk(function)
            }
            reads = [
                node.lineno
                for node in ast.walk(tree)
                if isinstance(node, ast.Call)
                and id(node) not in allowed
                and (
                    (isinstance(node.func, ast.Attribute) and node.func.attr in {"read_text", "read_bytes", "open"})
                    or (isinstance(node.func, ast.Name) and node.func.id == "open")
                    # A parser that reads a file handle; check_provenance.load reads the skill's own file.
                    or (
                        isinstance(node.func, ast.Attribute)
                        and node.func.attr == "load"
                        and isinstance(node.func.value, ast.Name)
                        and node.func.value.id in {"json", "tomllib"}
                    )
                )
            ]
            self.assertEqual([], reads, script)

    def test_a_path_leaves_the_root_through_dot_dot_and_stays_through_a_folder_that_returns(self) -> None:
        self.assertTrue(audit.leaves_root(self.root, self.root / ".." / "outside"))
        self.assertFalse(audit.leaves_root(self.root, self.root / ".github" / ".." / "CLAUDE.md"))
        self.assertFalse(audit.leaves_root(self.root, self.root))

    @unittest.skipIf(sys.platform == "win32", "a link loop, which test_path_containment reads there for every caller")
    def test_a_symbolic_link_loop_inside_the_root_stays_inside(self) -> None:
        loop = self.root / "loop.md"
        loop.symlink_to(loop)
        self.assertFalse(audit.leaves_root(self.root, loop))
        self.assertFalse(audit.leaves_root(self.root, loop / "inner.md"))


class UnreadInputTests(unittest.TestCase):
    """A file a check reads but cannot read or decode is an ERROR, so the audit is never COMPLIANT having skipped it."""

    UNREAD = "Could not read, so the checks that read it did not run: "

    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        _setup_conforming_repo(self.root)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def _manifest(self) -> dict[str, Any]:
        manifest: dict[str, Any] = json.loads((self.root / MANIFEST_PATH).read_text(encoding="utf-8"))
        return manifest

    def _unread(self, result: audit.AuditResult) -> list[str | None]:
        return [f.path for f in result.findings if f.severity == "ERROR" and f.message.startswith(self.UNREAD)]

    def test_an_undecodable_canonical_source_is_one_error_and_the_audit_is_not_compliant(self) -> None:
        self.assertEqual("COMPLIANT", audit.audit(self.root).result)
        (self.root / "CLAUDE.md").write_bytes(b"\xff\xfe\x00bad \x80\x81")
        result = audit.audit(self.root)
        self.assertEqual(("conforming", "ERRORS"), (result.authority, result.result))
        self.assertEqual(["CLAUDE.md"], [f.path for f in result.findings if f.severity == "ERROR"])
        self.assertEqual(["CLAUDE.md"], self._unread(result))

    def test_every_file_a_check_reads_silently_is_an_error_when_it_cannot_be_decoded(self) -> None:
        for rel in (
            "CLAUDE.md",
            MANIFEST_PATH,
            ".github/copilot-instructions.md",
            ".github/scripts/ai_config.py",
            "scripts/ai_config.py",
            "AGENTS.md",
            "src/AGENTS.md",
            ".github/workflows/parity.yml",
            ".github/workflows/parity.yaml",
        ):
            with self.subTest(rel=rel):
                path = self.root / rel
                original = path.read_bytes() if path.is_file() else None
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(UNDECODABLE)
                result = audit.audit(self.root)
                self.assertIn(rel, self._unread(result))
                self.assertNotEqual("COMPLIANT", result.result)
                if original is None:
                    path.unlink()
                else:
                    path.write_bytes(original)

    def test_an_unreadable_instruction_file_is_not_called_user_authored(self) -> None:
        for rel in ("AGENTS.md", ".github/copilot-instructions.md"):
            with self.subTest(rel=rel):
                original = (self.root / rel).read_bytes()
                (self.root / rel).write_bytes(UNDECODABLE)
                result = audit.audit(self.root)
                self.assertEqual([], [f for f in result.findings if f.check == "collision"])
                self.assertIn(rel, self._unread(result))
                (self.root / rel).write_bytes(original)

    def test_a_copilot_projection_compared_with_no_projected_section_is_a_parity_error(self) -> None:
        manifest = self._manifest()
        manifest["artifacts"][0].pop("hash")
        (self.root / MANIFEST_PATH).write_text(json.dumps(manifest), encoding="utf-8")
        (self.root / "CLAUDE.md").write_text(
            "# CLAUDE.md\n\n## Maintaining AI Agent Config\n\nRegenerate. Never disable checks.\n", encoding="utf-8"
        )
        result = audit.audit(self.root)
        self.assertIn(
            (
                ".github/copilot-instructions.md",
                "CLAUDE.md holds none of the sections the manifest projects, so the Copilot instructions were not "
                "compared",
            ),
            [(f.path, f.message) for f in result.findings if f.check == "parity" and f.severity == "ERROR"],
        )

    def test_the_banner_is_checked_beside_an_unreadable_canonical_source(self) -> None:
        manifest = self._manifest()
        manifest["artifacts"][0].pop("hash")
        (self.root / MANIFEST_PATH).write_text(json.dumps(manifest), encoding="utf-8")
        (self.root / ".github/copilot-instructions.md").write_text(f"# {OWNERSHIP}\n\nAnything.\n", encoding="utf-8")
        (self.root / "CLAUDE.md").write_bytes(UNDECODABLE)
        result = audit.audit(self.root)
        self.assertIn(
            (".github/copilot-instructions.md", "Copilot instructions missing banner"),
            [(f.path, f.message) for f in result.findings if f.check == "parity"],
        )


class CodexLayeringTests(unittest.TestCase):
    """Codex takes, in each directory, the first of AGENTS.override.md, AGENTS.md, and its configured fallbacks that
    exists, skips it when it holds only whitespace, and reads CLAUDE.md only as a fallback a configuration names."""

    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def _codex(self, files: dict[str, str | bytes]) -> list[tuple[str, str | None, str]]:
        _write_fixture(self.root, files)
        findings = [
            *audit._layering_codex(self.root, audit._instruction_sources(self.root)),
            *audit._nested_codex_instructions(self.root, audit._instruction_sources(self.root)),
        ]
        return [(f.severity, f.path, f.message) for f in findings]

    def test_a_root_override_without_agents_md_masks_claude_md(self) -> None:
        self.assertEqual(
            [
                (
                    "ERROR",
                    "AGENTS.override.md",
                    "AGENTS.override.md masks CLAUDE.md — Codex loads the root override instead of AGENTS.md or a "
                    "fallback",
                )
            ],
            self._codex({"CLAUDE.md": "# Rules\n", "AGENTS.override.md": "Use spaces, never tabs.\n"}),
        )

    def test_a_root_override_beside_a_non_redirecting_agents_md_is_the_file_codex_loads(self) -> None:
        self.assertEqual(
            [
                (
                    "ERROR",
                    "AGENTS.override.md",
                    "AGENTS.override.md masks CLAUDE.md — Codex loads the root override instead of AGENTS.md or a "
                    "fallback",
                )
            ],
            self._codex({"CLAUDE.md": "# Rules\n", "AGENTS.md": PLAIN_AGENTS, "AGENTS.override.md": "Override.\n"}),
        )

    def test_a_root_override_beside_the_adapter_masks_the_adapter(self) -> None:
        self.assertEqual(
            [
                (
                    "ERROR",
                    "AGENTS.override.md",
                    "AGENTS.override.md masks the generated AGENTS.md adapter — Codex will not load CLAUDE.md "
                    "through the adapter",
                )
            ],
            self._codex(
                {"CLAUDE.md": "# Rules\n", "AGENTS.md": REDIRECTING_AGENTS, "AGENTS.override.md": "Override.\n"}
            ),
        )

    def test_a_root_override_beside_a_redirect_to_no_claude_md_is_the_source(self) -> None:
        # With no project CLAUDE.md there is nothing for the redirect to load, so outside the generator scheme the
        # override masks nothing: it is the one root file Codex loads. The scheme requires the CLAUDE.md its adapter
        # redirects to, so there the missing CLAUDE.md is the ERROR the override must not hide.
        self.assertEqual(
            [
                (
                    "ERROR",
                    "AGENTS.override.md",
                    "AGENTS.override.md masks the generated AGENTS.md adapter, and the CLAUDE.md the adapter redirects "
                    "to is missing",
                )
            ],
            self._codex({"AGENTS.md": REDIRECTING_AGENTS, "AGENTS.override.md": "Override.\n"}),
        )
        outside = audit._layering_codex(self.root, audit._instruction_sources(self.root), "WARNING", scheme=False)
        self.assertEqual(
            [("INFO", "AGENTS.override.md", "Codex: effective root source: AGENTS.override.md")],
            [(f.severity, f.path, f.message) for f in outside],
        )

    def test_an_empty_file_codex_chooses_is_skipped_without_trying_the_next(self) -> None:
        for name in ("AGENTS.override.md", "AGENTS.md"):
            with self.subTest(name=name):
                self.assertEqual(
                    [
                        (
                            "ERROR",
                            name,
                            f"Codex: the root {name} is empty — Codex chooses it, skips it, and loads no root "
                            "instructions",
                        )
                    ],
                    self._codex({"CLAUDE.md": "# Rules\n", "AGENTS.md": " \n\t\n", name: " \n\t\n"}),
                )
                (self.root / name).unlink()

    def test_the_adapter_and_a_plain_agents_md(self) -> None:
        # A redirect to a CLAUDE.md that is not at the root leaves Codex only the redirect: no instructions.
        self.assertEqual(
            [
                (
                    "ERROR",
                    "AGENTS.md",
                    "Codex: AGENTS.md redirects to CLAUDE.md, which is missing — the redirect is all Codex loads",
                )
            ],
            self._codex({"AGENTS.md": REDIRECTING_AGENTS}),
        )
        self.assertEqual(
            [("INFO", None, "Codex: AGENTS.md adapter redirects to CLAUDE.md")],
            self._codex({"AGENTS.md": REDIRECTING_AGENTS, "CLAUDE.md": "# Rules\n"}),
        )
        (self.root / "CLAUDE.md").unlink()
        # Inside the generator scheme, which requires its CLAUDE.md, a plain AGENTS.md leaves it unloaded whether or
        # not it is there; outside the scheme, without one, the plain AGENTS.md is Codex's source.
        self.assertEqual(
            [("WARNING", None, "Codex: non-redirecting AGENTS.md — CLAUDE.md not loaded through adapter")],
            self._codex({"AGENTS.md": PLAIN_AGENTS}),
        )
        outside = audit._layering_codex(self.root, audit._instruction_sources(self.root), "WARNING", scheme=False)
        self.assertEqual(
            [("INFO", "AGENTS.md", "Codex: effective root source: AGENTS.md")],
            [(f.severity, f.path, f.message) for f in outside],
        )
        self.assertEqual(
            [("WARNING", None, "Codex: non-redirecting AGENTS.md — CLAUDE.md not loaded through adapter")],
            self._codex({"AGENTS.md": PLAIN_AGENTS, "CLAUDE.md": "# Rules\n"}),
        )

    def test_claude_md_is_loaded_only_as_a_configured_fallback(self) -> None:
        self.assertEqual(
            [
                (
                    "WARNING",
                    None,
                    "Codex: no AGENTS.md at the root, and .codex/config.toml does not name CLAUDE.md in "
                    "project_doc_fallback_filenames — Codex loads CLAUDE.md only when a user's own configuration "
                    "names it",
                )
            ],
            self._codex({"CLAUDE.md": "# Rules\n"}),
        )
        self.assertEqual(
            [
                (
                    "INFO",
                    None,
                    "Codex: no AGENTS.md at the root, CLAUDE.md loaded as a project_doc_fallback_filenames entry in "
                    ".codex/config.toml",
                )
            ],
            self._codex({".codex/config.toml": 'project_doc_fallback_filenames = ["TEAM.md", "CLAUDE.md"]\n'}),
        )

    def test_the_first_configured_fallback_that_exists_is_the_one_codex_loads(self) -> None:
        self.assertEqual(
            [
                (
                    "WARNING",
                    "TEAM.md",
                    "Codex: no AGENTS.md at the root, TEAM.md loaded as a project_doc_fallback_filenames entry in "
                    ".codex/config.toml — CLAUDE.md not loaded",
                )
            ],
            self._codex(
                {
                    "CLAUDE.md": "# Rules\n",
                    "TEAM.md": "# Team\n",
                    ".codex/config.toml": 'project_doc_fallback_filenames = ["TEAM.md", "CLAUDE.md"]\n',
                }
            ),
        )

    def test_the_size_cap_is_codexs_documented_default(self) -> None:
        self.assertEqual(32768, audit.CODEX_DEFAULT_MAX_BYTES)
        self.assertEqual("project_doc_max_bytes", audit.CODEX_SIZE_SETTING)

    def test_a_root_file_over_the_cap_is_read_in_part_and_one_under_or_at_it_whole(self) -> None:
        redirect = REDIRECTING_AGENTS.encode()
        adapter = ("INFO", None, "Codex: AGENTS.md adapter redirects to CLAUDE.md")
        for size, expected in (
            (32767, [adapter]),
            (32768, [adapter]),
            (
                32769,
                [
                    adapter,
                    (
                        "WARNING",
                        "AGENTS.md",
                        "Codex: the root AGENTS.md is 32769 bytes, over the 32768-byte project_doc_max_bytes cap — "
                        "Codex reads only its first 32768 bytes",
                    ),
                ],
            ),
        ):
            with self.subTest(size=size):
                self.assertEqual(
                    expected,
                    self._codex({"AGENTS.md": redirect + b" " * (size - len(redirect)), "CLAUDE.md": "# Rules\n"}),
                )

    def test_a_fallback_claude_md_over_a_configured_cap_is_read_in_part(self) -> None:
        self.assertEqual(
            [
                (
                    "INFO",
                    None,
                    "Codex: no AGENTS.md at the root, CLAUDE.md loaded as a project_doc_fallback_filenames entry in "
                    ".codex/config.toml",
                ),
                (
                    "WARNING",
                    "CLAUDE.md",
                    "Codex: the root CLAUDE.md is 101 bytes, over the 100-byte project_doc_max_bytes cap — Codex "
                    "reads only its first 100 bytes",
                ),
            ],
            self._codex(
                {
                    "CLAUDE.md": "#" * 101,
                    ".codex/config.toml": 'project_doc_fallback_filenames = ["CLAUDE.md"]\n'
                    "project_doc_max_bytes = 100\n",
                }
            ),
        )

    def test_a_root_file_whose_size_cannot_be_read_is_an_error_never_measured_as_within_the_cap(self) -> None:
        _write_fixture(self.root, {"AGENTS.md": "# Agents\n"})
        agents = self.root / "AGENTS.md"
        real = Path.stat

        def stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
            if path == agents and follow_symlinks:
                raise PermissionError(13, "Access is denied", str(path))
            return real(path, follow_symlinks=follow_symlinks)

        with mock.patch.object(Path, "stat", stat):
            findings = audit._codex_size(self.root, "AGENTS.md")
        self.assertEqual(
            [
                (
                    "ERROR",
                    "layering",
                    "AGENTS.md",
                    "Codex: the size of the root AGENTS.md cannot be read (Access is denied), so whether Codex reads "
                    "it whole is not known",
                )
            ],
            [(f.severity, f.check, f.path, f.message) for f in findings],
        )

    def test_a_cap_that_is_not_a_positive_integer_leaves_codexs_default(self) -> None:
        for value in ("0", "-1", "true", '"100"', "1.5"):
            with self.subTest(value=value):
                _write_fixture(self.root, {".codex/config.toml": f"project_doc_max_bytes = {value}\n"})
                self.assertEqual(32768, audit._codex_max_bytes(self.root))
        _write_fixture(self.root, {".codex/config.toml": "project_doc_max_bytes = [\n"})
        self.assertEqual(32768, audit._codex_max_bytes(self.root))

    def test_an_override_over_the_cap_is_reported_beside_the_mask(self) -> None:
        self.assertEqual(
            ["ERROR", "WARNING"],
            [severity for severity, _, _ in self._codex({"AGENTS.override.md": "x" * 40000, "CLAUDE.md": "# Rules\n"})],
        )

    def test_a_fallback_that_is_not_a_plain_file_name_is_ignored_as_codex_ignores_it(self) -> None:
        names = '"", ".", "..", "docs/CLAUDE.md", "a\\\\b", "c:d", "AGENTS.md", 3, "TEAM.md"'
        _write_fixture(self.root, {".codex/config.toml": f"project_doc_fallback_filenames = [{names}]\n"})
        self.assertEqual(["TEAM.md"], audit._codex_fallback_filenames(self.root))
        _write_fixture(self.root, {".codex/config.toml": "project_doc_fallback_filenames = [\n"})
        self.assertEqual([], audit._codex_fallback_filenames(self.root))

    def test_no_root_instruction_file_is_an_error(self) -> None:
        self.assertEqual(
            [
                (
                    "ERROR",
                    None,
                    "Codex: no AGENTS.override.md, AGENTS.md, or CLAUDE.md at the root — no instructions available",
                )
            ],
            self._codex({"GEMINI.md": "# Gemini\n"}),
        )

    def test_a_nested_agents_md_beside_a_nested_override_is_never_loaded(self) -> None:
        rows = self._codex(
            {
                "AGENTS.md": REDIRECTING_AGENTS,
                "CLAUDE.md": "# Rules\n",
                "sub/AGENTS.override.md": "Override.\n",
                "sub/AGENTS.md": PLAIN_AGENTS,
            }
        )
        self.assertEqual(["sub/AGENTS.override.md"], [path for _, path, _ in rows if path])

    def test_a_nested_agents_md_beside_an_override_leaves_the_next_nested_agents_md_checked(self) -> None:
        rows = self._codex(
            {
                "AGENTS.md": REDIRECTING_AGENTS,
                "CLAUDE.md": "# Rules\n",
                "a/AGENTS.override.md": "Override.\n",
                "a/AGENTS.md": PLAIN_AGENTS,
                "b/AGENTS.md": PLAIN_AGENTS,
            }
        )
        self.assertEqual(["a/AGENTS.override.md", "b/AGENTS.md"], [path for _, path, _ in rows if path])

    def test_the_reported_repository_with_only_a_root_override_is_not_compliant(self) -> None:
        _setup_conforming_repo(self.root)
        (self.root / ".git").mkdir()
        (self.root / "AGENTS.md").unlink()
        manifest = json.loads((self.root / MANIFEST_PATH).read_text(encoding="utf-8"))
        manifest["artifacts"] = [a for a in manifest["artifacts"] if a["path"] != "AGENTS.md"]
        (self.root / MANIFEST_PATH).write_text(json.dumps(manifest), encoding="utf-8")
        (self.root / "AGENTS.override.md").write_text("Use spaces, never tabs.\n", encoding="utf-8")
        result = audit.audit(self.root)
        self.assertEqual("ERRORS", result.result)
        self.assertNotIn("Codex: no AGENTS.md, CLAUDE.md used via fallback", [f.message for f in result.findings])


class GeneratorPathTests(unittest.TestCase):
    """The skill runs the generator the engine found, which is one of the paths the engine recognizes."""

    SKILL_DIRECTORY = Path(audit.__file__).resolve().parent.parent

    def test_the_engine_recognizes_both_generator_paths(self) -> None:
        self.assertEqual([".github/scripts/ai_config.py", "scripts/ai_config.py"], audit.GENERATOR_CANDIDATES)

    def test_the_skill_takes_the_generator_from_the_engines_inventory_finding(self) -> None:
        skill = (self.SKILL_DIRECTORY / "SKILL.md").read_text(encoding="utf-8")
        step = markdown_section(skill, "## 3. Optional operational validation")
        assert step is not None
        self.assertIn('`{{PYTHON}} -B "<path>" --check`', step)
        self.assertIn("message begins `Generator script found:` in the engine's `--json` report", step)
        for candidate in audit.GENERATOR_CANDIDATES:
            self.assertNotIn(candidate, skill)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for candidate in reversed(audit.GENERATOR_CANDIDATES):
                _write_fixture(root, {candidate: "SOURCE = 'CLAUDE.md'\n"})
            found = [
                (f.path, f.message)
                for f in audit.AuditResult(findings=audit.check_inventory(root)).sorted_findings()
                if f.message.startswith("Generator script found: ")
            ]
        # The first finding is the generator the scope check reads, the first candidate that exists.
        self.assertEqual([(path, f"Generator script found: {path}") for path in audit.GENERATOR_CANDIDATES], found)

    def test_every_reference_that_names_a_generator_path_names_each_one(self) -> None:
        for reference in file_presence.matching(self.SKILL_DIRECTORY / "references", "*.md"):
            text = reference.read_text(encoding="utf-8")
            named = [candidate for candidate in audit.GENERATOR_CANDIDATES if f"`{candidate}`" in text]
            with self.subTest(reference=reference.name):
                self.assertIn(named, ([], audit.GENERATOR_CANDIDATES))


class ProvenanceTests(unittest.TestCase):
    """Every check names the guidance it derives from, and the report names it when asked."""

    SCRIPT = Path(audit.__file__).resolve()
    PROVENANCE = SCRIPT.parents[1] / "references" / "provenance.json"

    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "repo with spaces"
        (self.root / ".git").mkdir(parents=True)

    @override
    def tearDown(self) -> None:
        self.temp.cleanup()

    def _main(self, *arguments: str) -> tuple[int, str]:
        output = io.StringIO()
        with (
            contextlib.redirect_stdout(output),
            mock.patch.object(sys, "argv", ["audit_ai_config.py", "--root", str(self.root), *arguments]),
        ):
            code = audit.main()
        return code, output.getvalue()

    def named_checks(self) -> list[object]:
        """The check each Finding the engine builds names: its second argument, or its check keyword."""
        checks: list[object] = []
        for node in ast.walk(ast.parse(self.SCRIPT.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Finding":
                named = [keyword.value for keyword in node.keywords if keyword.arg == "check"]
                argument = named[0] if named else node.args[1]
                checks.append(argument.value if isinstance(argument, ast.Constant) else ast.unparse(argument))
        return checks

    def test_every_check_a_finding_can_name_is_a_literal_check(self) -> None:
        checks = self.named_checks()
        self.assertEqual([], [check for check in checks if check not in audit.CHECKS], "named, not in CHECKS")
        self.assertEqual([], sorted(audit.CHECKS - set(checks)), "in CHECKS, named by no finding")

    def test_every_check_has_a_provenance_entry_and_every_entry_names_a_check(self) -> None:
        entries = json.loads(self.PROVENANCE.read_text(encoding="utf-8"))["checks"]
        self.assertEqual([], sorted(audit.CHECKS - set(entries)), "checks without an entry")
        self.assertEqual([], sorted(set(entries) - audit.CHECKS), "entries without a check")
        self.assertEqual(sorted(audit.CHECKS), sorted(check_provenance.load(self.PROVENANCE, audit.CHECKS)))

    def test_every_check_the_policy_describes_is_a_check(self) -> None:
        policy = (self.PROVENANCE.parent / "audit-policy.md").read_text(encoding="utf-8")
        numbered = (
            re.fullmatch(r"\d+\. .*\((.*)\)", heading["text"])
            for _, heading in document_headings(LINE_BREAK.split(policy))
            if heading["marks"] == "###"
        )
        headings = [match.group(1) for match in numbered if match]
        described = {name for heading in headings for name in re.findall(r"`([a-z-]+)`", heading)}
        self.assertEqual(sorted(audit.CHECKS), sorted(described))

    def test_a_provenance_failure_holding_a_line_break_is_one_failed_line(self) -> None:
        # The provenance error names a source the reference file holds, whose text may span lines.
        refusal = check_provenance.ProvenanceError("no source for\nSKIPPED x\u2028y")
        with mock.patch.object(audit, "reported_sources", side_effect=refusal):
            self.assertEqual((1, "FAILED no source for SKIPPED x y\n"), self._main("--provenance"))

    def test_the_markdown_report_names_the_sources_of_the_checks_it_reports_only_when_asked(self) -> None:
        code, plain = self._main()
        self.assertEqual(1, code)
        self.assertNotIn("### Sources", plain)
        code, report = self._main("--provenance")
        self.assertEqual(1, code)
        self.assertEqual(plain, report[: len(plain)])
        self.assertEqual(
            "\n### Sources\n\n- `authority`: decision — A repository counts as generated from CLAUDE.md only on the "
            "signals check 2 of references/audit-policy.md names, the layout of this source's retired init-ai-config "
            "generator, so a repository that keeps its instructions another way is never reported as drifted.\n",
            report[len(plain) :],
        )

    def test_a_page_source_names_its_url_and_passage(self) -> None:
        _setup_conforming_repo(self.root)
        _, report = self._main("--provenance")
        self.assertIn(
            "- `inventory`: https://code.claude.com/docs/en/memory — Claude Code reads CLAUDE.md from the project "
            "root, or from .claude/CLAUDE.md, at the start of every session.\n",
            report,
        )
        reported = {line.split("`")[1] for line in report.splitlines() if line.startswith("- `")}
        findings = {line.split(" | ")[1] for line in report.splitlines() if line.startswith("| ") and " | " in line}
        self.assertEqual(findings - {"Check", "---"}, reported)

    def test_the_json_report_carries_the_sources_by_check_only_when_asked(self) -> None:
        _, plain = self._main("--json")
        self.assertNotIn("provenance", json.loads(plain))
        _, report = self._main("--json", "--provenance")
        data = json.loads(report)
        self.assertEqual({check["check"] for check in data["findings"]}, set(data["provenance"]))
        self.assertEqual(
            [
                {
                    "decision": "A repository counts as generated from CLAUDE.md only on the signals check 2 of "
                    "references/audit-policy.md names, the layout of this source's retired init-ai-config generator, "
                    "so a repository that keeps its instructions another way is never reported as drifted."
                }
            ],
            data["provenance"]["authority"],
        )

    def test_the_relay_names_the_sources_of_the_checks_it_reports_only_when_asked(self) -> None:
        code, plain = self._main("--relay")
        self.assertEqual(1, code)
        self.assertNotIn("SOURCE\t", plain)
        code, report = self._main("--relay", "--provenance")
        self.assertEqual(1, code)
        self.assertEqual(plain, report[: len(plain)])
        self.assertEqual(
            "SOURCE\tauthority\tdecision\tA repository counts as generated from CLAUDE.md only on the signals check 2 "
            "of references/audit-policy.md names, the layout of this source's retired init-ai-config generator, so a "
            "repository that keeps its instructions another way is never reported as drifted.\n",
            report[len(plain) :],
        )

    def test_the_relay_and_json_reports_are_one_or_the_other(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            self._main("--relay", "--json")
        self.assertEqual(2, raised.exception.code)

    def test_a_report_without_findings_says_no_check_has_a_source(self) -> None:
        self.assertEqual(
            ["", "### Sources", "", "No findings, so no check to name a source for."], audit.source_markdown({})
        )

    def test_a_provenance_file_that_leaves_a_check_out_fails_the_run(self) -> None:
        broken = Path(self.temp.name) / "provenance.json"
        broken.write_text(json.dumps({"checks": {"mcp": [{"decision": "A."}]}}), encoding="utf-8")
        with mock.patch.object(audit, "PROVENANCE", broken):
            code, output = self._main("--provenance")
        self.assertEqual(1, code)
        self.assertEqual(
            [f"FAILED {broken.as_posix()}: no entry for agent-skill, authority, "], [output.split("behavioral")[0]]
        )


# ---------------------------------------------------------------------------
# Unparseable configuration a repository supplies
# ---------------------------------------------------------------------------

# Past the parsers' nesting limit, and past Python's limit on the digits of an integer it converts from text.
TOO_DEEP = "[" * 100_000 + "]" * 100_000
OVER_LONG_INTEGER = "1" * 5_000
UNPARSEABLE_JSON = {"too_deep": TOO_DEEP, "over_long_integer": '{"value": ' + OVER_LONG_INTEGER + "}"}
UNPARSEABLE_TOML = {"too_deep": "value = " + TOO_DEEP, "over_long_integer": "value = " + OVER_LONG_INTEGER}
# Python source Python's parser refuses, each in its own way: too deep for its stack, too many nested parentheses,
# and a null byte.
PAST_THE_PARSER = {
    "too_deep": "-" * 100_000 + "1",
    "too_many_parentheses": "x = " + "(" * 100_000 + ")" * 100_000,
    "null_byte": "x = 1\0",
}
# Each reader of a JSON or TOML file a repository supplies, with the finding that names a file it cannot parse.
UNPARSEABLE_READERS = {
    ".mcp.json": (UNPARSEABLE_JSON, "ERROR", "mcp", "Could not read or parse:"),
    ".github/mcp.json": (UNPARSEABLE_JSON, "ERROR", "mcp", "Could not read or parse:"),
    ".vscode/mcp.json": (UNPARSEABLE_JSON, "ERROR", "mcp", "Could not read or parse:"),
    ".claude/settings.json": (UNPARSEABLE_JSON, "ERROR", "claude-settings", "Could not read or parse:"),
    ".codex/hooks.json": (UNPARSEABLE_JSON, "ERROR", "codex-hook", "Could not read or parse:"),
    ".github/hooks/guard.json": (UNPARSEABLE_JSON, "ERROR", "copilot-hook", "Could not read or parse:"),
    ".github/copilot/settings.json": (UNPARSEABLE_JSON, "WARNING", "copilot-hook", "Its hooks were not checked"),
    ".codex/config.toml": (UNPARSEABLE_TOML, "ERROR", "mcp", "Invalid TOML:"),
    ".codex/agents/reviewer.toml": (UNPARSEABLE_TOML, "ERROR", "codex-agent", "Could not read or parse:"),
    MANIFEST_PATH: (UNPARSEABLE_JSON, "WARNING", "authority", "Manifest exists but is malformed"),
}


@pytest.mark.parametrize("shape", sorted(UNPARSEABLE_JSON))
@pytest.mark.parametrize("rel", sorted(UNPARSEABLE_READERS))
def test_an_unparseable_file_is_its_reader_s_finding_and_the_audit_carries_on(rel: str, shape: str) -> None:
    contents, severity, check, prefix = UNPARSEABLE_READERS[rel]
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        _setup_conforming_repo(root)
        _write_fixture(root, {rel: contents[shape]})
        result = audit.audit(root)
        report = audit.format_markdown(result, None)
    assert [(severity, check, rel)] == [
        (f.severity, f.check, f.path) for f in result.findings if f.path == rel and f.message.startswith(prefix)
    ]
    assert any(f.check == "inventory" and f.path == "CLAUDE.md" for f in result.findings), "the audit carried on"
    assert markdown_literal.markdown_line(rel) in report


@pytest.mark.parametrize("shape", sorted(PAST_THE_PARSER))
def test_a_rules_file_past_the_parser_s_limits_is_an_error_and_the_audit_carries_on(shape: str) -> None:
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        _setup_conforming_repo(root)
        _write_fixture(root, {".codex/rules/deep.rules": PAST_THE_PARSER[shape]})
        result = audit.audit(root)
    assert [
        (f.severity, f.check)
        for f in result.findings
        if f.path == ".codex/rules/deep.rules" and f.message.startswith("Could not read or parse:")
    ] == [("ERROR", "codex-rule")]


@pytest.mark.parametrize("shape", sorted(PAST_THE_PARSER))
def test_a_generator_past_the_parser_s_limits_has_an_unreadable_scope(shape: str) -> None:
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        _write_fixture(root, {"scripts/ai_config.py": PAST_THE_PARSER[shape]})
        assert audit.derive_generator_scope(root) == (None, "generator-scope-unreadable")


@pytest.mark.parametrize("error", [RecursionError, MemoryError])
def test_a_scope_literal_too_deep_to_evaluate_is_not_a_literal(error: type[Exception]) -> None:
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        _write_fixture(root, {"scripts/ai_config.py": 'TARGET_RUNTIMES = ["claude"]\n'})
        with mock.patch.object(ast, "literal_eval", side_effect=error):
            assert audit.derive_generator_scope(root) == (None, "generator-scope-not-literal")


# The characters str.splitlines breaks a line at and text_lines, as YAML 1.2 and CommonMark, does not.
TEXT_SEPARATORS = ("\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029")


@pytest.mark.parametrize("separator", TEXT_SEPARATORS)
def test_a_skill_body_breaks_only_where_yaml_and_commonmark_break_a_line(separator: str) -> None:
    text = f"---\nname: a\ndescription: d{separator}more\n---\nbody{separator}line\n"
    assert audit._skill_body(text) == [f"body{separator}line"]


@pytest.mark.parametrize("separator", TEXT_SEPARATORS)
def test_a_section_heading_starts_only_a_line_commonmark_breaks(separator: str) -> None:
    content = f"## Overview\nText{separator}## Formatting Rules\nmore\n"
    assert audit._extract_sections(content, ["Formatting Rules"]) == ""
    assert audit._extract_sections(content, ["Overview"]) == f"## Overview\nText{separator}## Formatting Rules\nmore"


@pytest.mark.parametrize("separator", TEXT_SEPARATORS)
def test_an_expected_shim_reads_the_frontmatter_lines_yaml_reads(separator: str, tmp_path: Path) -> None:
    skill = tmp_path / ".claude" / "skills" / "demo" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_bytes(f"---\nname: demo\ndescription: d{separator}name: forged\n---\nBody.\n".encode())
    shim = audit._expected_skill_shim(tmp_path, "demo")
    assert shim is not None
    assert shim.startswith(f"---\nname: demo\ndescription: d{separator}name: forged\n---\n\n")


@pytest.mark.parametrize("number", [1, 2, 3, 4])
def test_no_shim_is_expected_from_a_canonical_skill_whose_frontmatter_line_a_lone_cr_ends(
    number: int, tmp_path: Path
) -> None:
    # Codex finds no frontmatter in such a file, and its own check reports it, so no shim is built from what Claude Code
    # alone reads; a lone CR in the body still leaves one.
    lines = ["---", "name: demo", "description: d", "---", "Body."]
    skill = tmp_path / ".claude" / "skills" / "demo" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_bytes(
        "".join(line + ("\r" if index == number else "\n") for index, line in enumerate(lines, 1)).encode()
    )
    assert audit._expected_skill_shim(tmp_path, "demo") is None
    skill.write_bytes(b"---\nname: demo\ndescription: d\n---\nBody.\rMore.\r")
    shim = audit._expected_skill_shim(tmp_path, "demo")
    assert shim is not None
    assert shim.startswith("---\nname: demo\ndescription: d\n---\n\n")


@pytest.mark.parametrize("separator", TEXT_SEPARATORS)
def test_an_instruction_files_length_counts_the_lines_commonmark_reads(separator: str, tmp_path: Path) -> None:
    sources = audit.InstructionSources(*([False] * 8))
    claude_md = tmp_path / "CLAUDE.md"
    claude_md.write_bytes(f"a{separator}b\n".encode() * 1000)
    assert audit._code_review_lengths(tmp_path, ["CLAUDE.md"], sources) == []
    claude_md.write_bytes(f"a{separator}b\n".encode() * 1001)
    assert [finding.message for finding in audit._code_review_lengths(tmp_path, ["CLAUDE.md"], sources)] == [
        "1001 lines, over the about 1,000 lines GitHub advises for one instruction file Copilot code review reads; "
        "beyond it the quality of its reviews may deteriorate"
    ]


@pytest.mark.parametrize(
    ("opener", "closer", "expected"),
    [
        pytest.param("--- \t", "---  ", [], id="yaml-whitespace-after-each"),
        pytest.param("---\u2028", "---", [(None, "Missing YAML frontmatter")], id="a-separator-yaml-reads-as-text"),
        pytest.param("---", "---\u2028", [(None, "Unterminated YAML frontmatter")], id="no-closing-delimiter"),
        pytest.param(
            "---\x0c",
            "---",
            [(None, "Invalid YAML frontmatter: frontmatter delimiter on line 1 holds U+000C, which YAML forbids")],
            id="a-character-yaml-forbids",
        ),
    ],
)
def test_a_frontmatter_delimiter_is_judged_as_yaml_judges_a_document_marker(
    opener: str, closer: str, expected: list[tuple[int | None, str]], tmp_path: Path
) -> None:
    skill = tmp_path / ".github" / "skills" / "demo" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_bytes(f"{opener}\nname: demo\ndescription: Demo.\n{closer}\nBody.\n".encode())
    values, found = audit._frontmatter(tmp_path, skill)
    assert [(finding.line, finding.message) for finding in found] == expected
    assert values == ({} if expected else {"name": "demo", "description": "Demo."})


@pytest.mark.parametrize("number", [1, 2, 3, 4])
def test_a_frontmatter_line_a_lone_carriage_return_ends_is_refused_as_codex_reads_no_frontmatter(
    number: int, tmp_path: Path
) -> None:
    # Codex splits a SKILL.md at LF and CRLF alone, so the file is read as written, never with its CR made an LF.
    lines = ["---", "name: demo", "description: Demo.", "---", "Body."]
    skill = tmp_path / ".github" / "skills" / "demo" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_bytes(
        "".join(line + ("\r" if index == number else "\n") for index, line in enumerate(lines, 1)).encode()
    )
    values, found = audit._frontmatter(tmp_path, skill)
    assert (values, [(finding.line, finding.message) for finding in found]) == (
        {},
        [
            (
                None,
                f"Invalid YAML frontmatter: frontmatter line {number} ends with a carriage return alone, which Codex "
                "does not read as a line break; end the line with LF or CRLF",
            )
        ],
    )


def test_a_lone_carriage_return_in_a_skill_s_body_leaves_its_frontmatter_read(tmp_path: Path) -> None:
    skill = tmp_path / ".github" / "skills" / "demo" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_bytes(b"---\r\nname: demo\r\ndescription: Demo.\n---\nBody.\rMore.\r")
    values, found = audit._frontmatter(tmp_path, skill)
    assert (sorted(values), found) == (["description", "name"], [])


# The frontmatter entry pattern as it was written before it read a run of whitespace once, the oracle its new spelling
# is held to: its lazy value, tried one character longer at a time, read the rest of a run inside it again at each step.
QUADRATIC_FRONTMATTER_ENTRY = re.compile(r"^([A-Za-z][A-Za-z0-9_-]*):[ \t]*(.*?)[ \t]*$")


def _texts(prefixes: tuple[str, ...], alphabet: str, longest: int) -> Iterator[str]:
    """Each prefix followed by each string of `alphabet` up to `longest` characters long."""
    for prefix in prefixes:
        for size in range(longest + 1):
            yield from (prefix + "".join(rest) for rest in itertools.product(alphabet, repeat=size))


def test_a_frontmatter_entry_is_matched_as_the_lazy_pattern_matched_it() -> None:
    for line in _texts(("", "k:", "k-1:", "K"), " \t#a:\n\r", 5):
        for method in ("match", "fullmatch", "search"):
            old = getattr(QUADRATIC_FRONTMATTER_ENTRY, method)(line)
            new = getattr(audit.FRONTMATTER_ENTRY, method)(line)
            assert (new and (new.span(), new.regs, new.groups())) == (old and (old.span(), old.regs, old.groups())), (
                method,
                line,
            )


class RootSearchTests(unittest.TestCase):
    """Without --root, the engine audits the repository holding the folder it starts in: the nearest folder, that one
    or one above it, whose .git is a checkout's. A .git that leads out, or that cannot be examined, stops the search
    there, never passing to a folder above it, and with none the run fails naming the folder it started in."""

    @override
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name).resolve() / "repo with spaces"
        (self.repo / ".git").mkdir(parents=True)
        self.deeper = self.repo / "src" / "deep"
        self.deeper.mkdir(parents=True)
        self.addCleanup(os.chdir, Path.cwd())

    def _main(self, start: Path, *arguments: str) -> tuple[int, list[str]]:
        os.chdir(start)
        output = io.StringIO()
        with contextlib.redirect_stdout(output), mock.patch.object(sys, "argv", ["audit_ai_config.py", *arguments]):
            code = audit.main()
        return code, output.getvalue().splitlines()

    def test_a_run_started_below_the_repository_audits_it_and_the_json_names_its_root(self) -> None:
        # Before, the root defaulted to the folder the run started in, so a session in a subfolder was refused and the
        # skill asked git for the top level first.
        self.assertEqual((self.repo, None), audit.enclosing_checkout(self.deeper))
        self.assertEqual((self.repo, None), audit.enclosing_checkout(self.repo))
        code, lines = self._main(self.deeper, "--json")
        report = json.loads("\n".join(lines))
        self.assertEqual("repo with spaces", report["repository"])
        self.assertEqual(str(self.repo), report["root"])
        self.assertEqual(report["exitCode"], code)

    def test_the_nearest_checkout_is_the_one_audited(self) -> None:
        inner = self.repo / "vendor" / "inner"
        (inner / "lib").mkdir(parents=True)
        (inner / ".git").write_text("gitdir: ../../.git/modules/inner\n", encoding="utf-8")
        self.assertEqual((inner, None), audit.enclosing_checkout(inner / "lib"))

    def test_a_git_that_leads_out_stops_the_search_where_it_is(self) -> None:
        middle = self.repo / "middle"
        outside = _outside_folder(self)
        _link_directory(outside, middle / ".git")
        (middle / "sub").mkdir()
        refusal = (
            f"{middle} is not a Git repository the audit reads: its .git is a link that leads out of the repository, "
            "which the audit does not follow"
        )
        self.assertEqual((middle, refusal), audit.enclosing_checkout(middle / "sub"))
        self.assertEqual((1, [f"FAILED {refusal}"]), self._main(middle / "sub", "--relay"))

    def test_a_git_that_cannot_be_examined_stops_the_search_where_it_is(self) -> None:
        error = PermissionError(errno.EACCES, "injected: the .git cannot be examined")
        anything_at = audit.anything_at

        def failing(root: Path, path: Path) -> bool:
            if path == self.repo / "src" / ".git":
                raise error
            return anything_at(root, path)

        with mock.patch.object(audit, "anything_at", side_effect=failing):
            self.assertEqual(
                (self.repo / "src", f"{self.repo / 'src'} could not be examined for a .git: {error}"),
                audit.enclosing_checkout(self.deeper),
            )

    def test_with_no_checkout_in_the_folder_or_above_it_the_run_fails_naming_the_folder(self) -> None:
        # Every folder is judged to hold no .git, so the result does not depend on what is above the temporary folder.
        absent = mock.patch.object(
            audit, "not_a_checkout", side_effect=lambda folder: f"{folder} is not a Git repository (no .git found)"
        )
        failed = f"{self.deeper} is in no Git repository (no .git in it or a folder above it)"
        with absent:
            self.assertEqual((self.deeper, failed), audit.enclosing_checkout(self.deeper))
            for output in ("--relay", "--json"):
                with self.subTest(output=output):
                    self.assertEqual((1, [f"FAILED {failed}"]), self._main(self.deeper, output))

    def test_a_root_given_is_never_searched_from(self) -> None:
        self.assertEqual(
            (1, [f"FAILED {self.repo / 'src'} is not a Git repository (no .git found)"]),
            self._main(self.repo, "--relay", "--root", str(self.repo / "src")),
        )


def test_no_pattern_reads_a_run_of_a_repository_s_text_again() -> None:
    known = {
        "audit_ai_config.CLOSED_COMMENT": (
            ["LEAD"],
            "given a text only up to its last closer, so every opener it starts at closes",
        ),
        "audit_ai_config.COMMENT": (["LEAD"], "given one line, which the comment always reaches the end of"),
        "audit_ai_config.COMMENT_BLOCK": (
            ["ADJACENT", "LEAD"],
            "asked only where a comment opens, and nothing in it can fail once one has",
        ),
        "audit_ai_config.FLOW_ITEM": (
            ["UNKNOWN"],
            "the alternative that matches nothing is the line's end, in a lookahead that is read once",
        ),
        "audit_ai_config.re.compile in _fence_end": (["UNKNOWN"], "a fence's own marker, one character repeated"),
    }
    assert_known_shapes(known, audit)


def test_front_matter_ends_where_the_earlier_pattern_ended_it() -> None:
    space = audit.JS_SPACE
    earlier = re.compile(rf"---[{space}]*\n[\s\S]*?---[{space}]*\n?")
    texts = short_texts(["---", "-", "\n", " ", "\r", "a", "\u2028"], 5, ("", "---"))
    assert_matched_alike(earlier, audit.FRONT_MATTER, "match", texts)
