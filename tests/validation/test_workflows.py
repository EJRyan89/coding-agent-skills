"""Fixture tests for tests/validation/workflows.py.

Each policy fails on a violating input and passes on a conforming one.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))

import workflows
from review_specialists import route
from validation_support import REPOSITORY_ROOT
from workflows import (
    ACTION_INPUT_STATEMENT,
    CREDENTIALS_ROW,
    DEFENDER_LINES,
    IMAGE_MODULE_LINES,
    IMAGE_MODULE_STEP,
    PINNED_TOOL_LINES,
    POWERSHELL_PACKAGE_LINES,
    PULL_REQUEST_CODE_STATEMENT,
    REQUIRED_SKIPS,
    RETIRED_TOKEN_CLAIMS,
    SAME_REPOSITORY_STATEMENT,
    SCOPE_SCRIPT,
    TEXT_WORKFLOW,
    TOKEN_CLAIM_OMISSIONS,
    TOKEN_CLAIM_SPANS,
    TOKEN_STEP_PERMISSIONS,
    TOKEN_STEPS,
    VALIDATE_PULL_REQUEST_TRIGGERS,
    WORKFLOW_GUARDS,
    WorkflowSyntaxError,
    action_pins,
    changelog_job_problems,
    codex_settings_problems,
    command_line_job_problems,
    configure_answer_problems,
    copilot_auto_update_problems,
    defender_problems,
    deployable_bash_problems,
    deployable_path_problems,
    deployable_posix_problems,
    deployable_runtime_problems,
    diagnostics_job_problems,
    image_module_problems,
    leg_problems,
    mutation_checkout_problems,
    mutation_job_problems,
    mutation_pin_problems,
    mutation_windows_shellcheck_problems,
    mypy_cache_problems,
    pinned_tool_problems,
    posix_job_problems,
    posix_verify_log_problems,
    powershell_package_problems,
    read_workflow,
    required_check_problems,
    scope_job_problems,
    shared_pin_problems,
    skip_condition,
    skip_line,
    step_limit_problems,
    text_workflow_problems,
    token_claim_problems,
    token_claim_read_problems,
    token_claim_texts,
    token_reach_problems,
    tool_cache_problems,
    uninstall_check_problems,
    unknown_workflow_problems,
    validate_text_problems,
    validation_path_problems,
    verify_log_problems,
    workflow_guard_problems,
    workflow_python_problems,
)

from deployer import platform_support


class WorkflowsFixtures(unittest.TestCase):
    def test_workflow_guard_reports_each_drift(self) -> None:
        clean = (
            "name: Example\n\non:\n  pull_request:\n  # A comment is not a trigger.\n  push:\n    branches: [main]\n\n"
            "permissions:\n  contents: read\n\njobs:\n  run:\n    runs-on: windows-latest\n    steps:\n"
            f"      - uses: actions/checkout@{'a' * 40} # v7.0.1\n"
            "        with:\n          persist-credentials: false\n"
        )
        expected = ["pull_request", "push"]
        self.assertEqual([], workflow_guard_problems(clean, expected, {"actions/checkout"}))
        for drifted, problem in (
            # A checkout that stores the job's token where every later step reads it, in each spelling.
            (clean.replace("        with:\n          persist-credentials: false\n", ""), "persist-credentials"),
            (clean.replace("persist-credentials: false", "persist-credentials: true"), "persist-credentials"),
            (clean.replace("persist-credentials: false", "fetch-depth: 0"), "persist-credentials"),
            (clean.replace("persist-credentials: false", "persist-credentials: 'False'"), "persist-credentials"),
            (
                clean + f"      - name: Again\n        uses: actions/checkout@{'a' * 40} # v7.0.1\n",
                "job run's step 'Again' checks out without persist-credentials",
            ),
            (clean.replace("  push:\n", "  pull_request_target:\n  push:\n"), "triggers"),
            (clean.replace("  contents: read\n", "  contents: write\n"), "permissions"),
            (clean.replace("  contents: read\n", "  contents: read\n  pull-requests: write\n"), "permissions"),
            (clean.replace("    steps:\n", "    permissions: write-all\n    steps:\n"), "permissions"),
            (clean + "        env:\n          TOKEN: ${{ secrets.TOKEN }}\n", "secret"),
            (clean + "        env:\n          TOKEN: ${{ github.token }}\n          OTHER: $GITHUB_TOKEN\n", "token"),
            (clean.replace(f"@{'a' * 40} # v7.0.1", "@v7"), "not pinned"),
            (clean.replace(" # v7.0.1", ""), "not pinned"),
            (clean + f"      - uses: actions/cache@{'b' * 40} # v5.0.0\n", "actions"),
            # What the line-based policy missed: a job's own permissions, other spellings of a secret or the token,
            # and an expression in a run block.
            (clean.replace("    steps:\n", "    permissions:\n      contents: write\n    steps:\n"), "permissions"),
            (clean.replace("    steps:\n", "    permissions:\n      id-token: write\n    steps:\n"), "permissions"),
            (clean + "        env:\n          TOKEN: ${{ secrets['TOKEN'] }}\n", "secret"),
            (clean + "          token: ${{ github['token'] }}\n", "token"),
            (clean + "          token: ${{github.token}}\n", "token"),
            (clean + "      - run: |\n          echo '${{ secrets.TOKEN }}'\n", "secret"),
            (clean + "      - run: |\n          echo '${{ github.event.pull_request.body }}'\n", "event data"),
            (clean + "        env:\n          TITLE: ${{ github['event']['pull_request']['title'] }}\n", "event data"),
            (clean + '      - run: echo "${{ github.head_ref }}"\n', "event data"),
            (
                clean.replace(
                    "  run:\n", "  call:\n    uses: o/r/.github/workflows/x.yml@main\n    secrets: inherit\n  run:\n"
                ),
                "secrets",
            ),
            (
                clean.replace(
                    "on:\n  pull_request:\n  # A comment is not a trigger.\n  push:\n    branches: [main]\n",
                    "on: [pull_request_target]\n",
                ),
                "triggers",
            ),
            (clean + "      - uses: 'actions/checkout@v7'\n", "pin can be read"),
            (clean.replace("jobs:\n", "jobs: &shared\n"), "outside the YAML"),
            (clean + "        env:\n          TOKEN: ${{ SECRETS.TOKEN }}\n", "secret"),
            # The github context reached other than by a dotted read of an allowed field, in a run step or anywhere.
            *(
                (clean + f"      - run: echo '${{{{ {expression} }}}}'\n", "github context")
                for expression in (
                    "toJSON(github)",
                    "github",
                    "github[format('{0}','event')]",
                    "github['event_name']",
                    "fromJSON(toJSON(github)).event",
                    "GITHUB.EVENT.PULL_REQUEST.TITLE",
                    "github.event.pull_request.body",
                    "github.event.pull_request.head.ref",
                    "github.event.comment.body",
                    "github.repository",
                    "github.ref.foo",
                    "github.ref['x']",
                    "github . token",
                    "format('{0}', github)",
                    "github.*",
                    # The one event path allowed is that exact path: nothing above, below, or beside it.
                    "github.event",
                    "github.event.pull_request",
                    "github.event.pull_request.draft.x",
                    "github.event.pull_request.draft['x']",
                    "github.event.pull_request['draft']",
                    "github.event.pull_request.drafts",
                    "github.event.draft",
                    "github.event.label.name",
                    "github.event_name.pull_request.draft",
                    # The action GitHub names is allowed whole, and nothing below or beside it.
                    "github.event.action.x",
                    "github.event.actions",
                    "github.event.pull_request.action",
                    # A pull request's number is allowed whole, and no other number beside it.
                    "github.event.pull_request.number.x",
                    "github.event.pull_request.numbers",
                    "github.event.number",
                    "github.head_ref",
                )
            ),
            (clean + "          data: ${{ toJSON(github) }}\n", "github context"),
            # An expression the policy cannot split into tokens fails rather than passes unread.
            *(
                (clean + f'      - run: echo "${{{{ {expression} }}}}"\n', "cannot read")
                for expression in ("format('{0}", 'github["event"]', "github.ref - 1", "a ? b")
            ),
        ):
            with self.subTest(problem=problem, drifted=drifted):
                problems = workflow_guard_problems(drifted, expected, {"actions/checkout"})
                self.assertTrue(problems)
                self.assertTrue(any(problem in found for found in problems), problems)

    def test_workflow_guard_pins_dispatch_and_the_weekly_cron(self) -> None:
        clean = (
            "on:\n  workflow_dispatch:\n    inputs:\n      version:\n        type: string\n"
            "  schedule:\n    - cron: '23 6 * * 2'\n\npermissions:\n  contents: read\n\njobs:\n  run:\n"
            "    steps:\n      - run: echo done\n"
        )
        expected = ["workflow_dispatch", "schedule"]
        self.assertEqual([], workflow_guard_problems(clean, expected, set(), ("23 6 * * 2",)))
        for drifted, problem in (
            (clean.replace("  schedule:\n", "  push:\n  schedule:\n"), "triggers"),
            (clean.replace("  schedule:\n", "  pull_request:\n  schedule:\n"), "triggers"),
            (clean.replace("  schedule:\n    - cron: '23 6 * * 2'\n", ""), "triggers"),
            (clean.replace("* * 2'", "* * 1'"), "crons"),
            (clean.replace("* * 2'\n", "* * 2'\n    - cron: '23 6 * * 5'\n"), "crons"),
        ):
            with self.subTest(problem=problem, drifted=drifted):
                problems = workflow_guard_problems(drifted, expected, set(), ("23 6 * * 2",))
                self.assertTrue(any(problem in found for found in problems), problems)
        # A schedule the caller did not expect is drift too.
        self.assertTrue(
            any("crons" in found for found in workflow_guard_problems(clean, expected, set())),
        )

    def test_a_read_only_job_and_text_that_only_mentions_secrets_pass(self) -> None:
        workflow = (
            "on:\n  workflow_dispatch:\n\npermissions:\n  contents: read\n\njobs:\n  run:\n"
            "    permissions:\n      contents: read\n      checks: none\n    steps:\n"
            "      - run: |\n          # This step needs no secret and no token.\n          echo ${{ github.ref }}\n"
            "  other:\n    permissions: read-all\n    steps:\n      - run: echo done\n"
        )
        self.assertEqual([], workflow_guard_problems(workflow, ["workflow_dispatch"], set()))

    def test_only_the_workflows_the_policy_knows_may_sit_in_the_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            known = ("deployable.yml", "validate.yml")
            for name in known:
                (directory / name).write_text("on: push\n", encoding="utf-8")
            self.assertEqual([], unknown_workflow_problems(directory, known))
            for extra in ("extra.yml", "other.yaml", "README.md", "nested"):
                with self.subTest(extra=extra):
                    path = directory / extra
                    if extra == "nested":
                        path.mkdir()
                    else:
                        path.write_text("on: [pull_request_target]\n", encoding="utf-8")
                    problems = unknown_workflow_problems(directory, known)
                    self.assertEqual(1, len(problems), problems)
                    self.assertIn(f"{extra} is not a workflow the policy knows", problems[0])
                    if path.is_dir():
                        path.rmdir()
                    else:
                        path.unlink()
            (directory / "validate.yml").unlink()
            self.assertEqual([".github/workflows/validate.yml is missing"], unknown_workflow_problems(directory, known))
        self.assertEqual(
            [".github/workflows/validate.yml is missing"], unknown_workflow_problems(directory, ["validate.yml"])
        )

    def test_a_sidecar_macos_writes_beside_a_workflow_is_no_workflow_and_any_other_dot_underscore_file_is(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            known = ("deployable.yml", "validate.yml")
            for name in known:
                (directory / name).write_bytes(b"on: push\n")
            (directory / "._validate.yml").write_bytes(SIDECAR_BYTES)
            self.assertEqual([], unknown_workflow_problems(directory, known))
            # No `alone.yml` beside it, and a `._deployable.yml` that does not open with the header.
            (directory / "._alone.yml").write_bytes(SIDECAR_BYTES)
            (directory / "._deployable.yml").write_bytes(b"on: [pull_request_target]\n")
            self.assertEqual(
                [
                    ".github/workflows/._alone.yml is not a workflow the policy knows; add it to WORKFLOW_GUARDS with "
                    "its triggers, actions, and crons",
                    ".github/workflows/._deployable.yml is not a workflow the policy knows; add it to WORKFLOW_GUARDS "
                    "with its triggers, actions, and crons",
                ],
                unknown_workflow_problems(directory, known),
            )


@pytest.mark.parametrize(
    "expression",
    [
        "github.event_name == 'schedule' && fromJSON('[\"3.14\", \"3.x\"]') || fromJSON('[\"3.14\"]')",
        "github.ref != 'refs/heads/main'",
        "GitHub.Workflow",
        "github.workflow",
        "!cancelled()",
        "matrix.runtimes == 'latest' && 'latest' || inputs.claude-version || '2.1.289'",
        "steps.shellcheck.outputs.cache-hit",
        "needs.suite.result",
        "format('{0} it''s github', matrix.shard)",
        "inputs.github",
        "!github.event.pull_request.draft",
        "!cancelled() && !GitHub.Event.Pull_Request.Draft",
        "github.event.pull_request.draft == false",
        "github.event.action == 'closed'",
        "!cancelled() && GitHub.Event.Action != 'closed'",
        "github.event.pull_request.number",
    ],
)
def test_the_allowed_github_fields_and_other_contexts_pass(expression: str) -> None:
    clean = "on:\n  push:\n\npermissions:\n  contents: read\n\njobs:\n  run:\n    steps:\n"
    workflow = clean + f"      - run: echo '${{{{ {expression} }}}}'\n"
    assert workflow_guard_problems(workflow, ["push"], set()) == []


# The AppleDouble header macOS opens each `._<name>` sidecar with on a FAT, exFAT, or SMB volume, written out
# independently of apple_double.HEADER, and a sidecar's first bytes, planted so a test holds on every platform.
APPLE_DOUBLE_HEADER = b"\x00\x05\x16\x07\x00\x02\x00\x00"
SIDECAR_BYTES = APPLE_DOUBLE_HEADER + b"Mac OS X        \x00\x02"

BARE_CONDITION = (
    "on:\n  push:\n\npermissions:\n  contents: read\n\njobs:\n  run:\n    if: {job}\n    steps:\n"
    "      - if: {step}\n        run: echo done\n"
)


@pytest.mark.parametrize(
    ("job", "step"),
    [
        ("github.event.pull_request.title == 'x'", "true"),
        ("true", "contains(github.event.head_commit.message, 'x')"),
        ("true", "toJSON(github)"),
        ("true", "secrets.TOKEN != ''"),
        ("true", "github.event_name == `schedule`"),
        # A pull request's head branch is its author's text, refused even where GitHub evaluates it itself.
        ("${{ !startsWith(github.head_ref, 'chore/merge-train-') }}", "true"),
        ("startsWith(github.event.pull_request.head.ref, 'chore/merge-train-') == false", "true"),
    ],
)
def test_a_bare_condition_is_read_as_the_expression_github_evaluates(job: str, step: str) -> None:
    # GitHub evaluates an if: value as an expression whether or not it is wrapped in ${{ }}.
    problems = workflow_guard_problems(BARE_CONDITION.format(job=job, step=step), ["push"], set())
    assert len(problems) == 1, problems
    assert "jobs.run" in problems[0]


@pytest.mark.parametrize(
    ("job", "step"),
    [
        ("github.event_name == 'schedule'", "github.ref != 'refs/heads/main' && matrix.shard == '1/2'"),
        ("${{ !cancelled() }}", "steps.cache.outputs.cache-hit != 'true'"),
        ("${{ github.event.action == 'closed' }}", "github.event.action != 'closed'"),
    ],
)
def test_a_bare_condition_reading_only_the_allowed_fields_passes(job: str, step: str) -> None:
    assert workflow_guard_problems(BARE_CONDITION.format(job=job, step=step), ["push"], set()) == []


LEGS = (
    "env:\n  TOOL_VERSION: '1.2.3'\n\njobs:\n  suite:\n"
    "    name: Windows shard ${{ matrix.shard }}, Python ${{ matrix.python-version }}\n"
    "    runs-on: windows-latest\n    strategy:\n      matrix:\n"
    "        shard: ['1/2', '2/2']\n    steps:\n"
    "      - uses: actions/setup-python@SHA # v1\n        with:\n          cache: pip\n"
    "          cache-dependency-path: requirements/requirements-dev.txt\n"
    "      - uses: actions/cache@SHA # v1\n        with:\n          key: tool-${{ env.TOOL_VERSION }}\n"
    "      - run: install tool --version $env:TOOL_VERSION --quiet\n"
    "      - name: Validate\n        env:\n          SHARD: ${{ matrix.shard }}\n"
    "        run: python tests/run_validation.py --shard $env:SHARD\n"
    "  validate:\n    needs: suite\n"
)


CACHES = {"tool-${{ env.TOOL_VERSION }}": "install tool --version $env:TOOL_VERSION "}


class LegFixtures(unittest.TestCase):
    def test_each_leg_is_named_as_a_windows_leg_and_runs_its_own_shard(self) -> None:
        self.assertEqual([], leg_problems(LEGS, 2))

    def test_each_tool_cache_is_keyed_on_a_workflow_pin_its_install_reads(self) -> None:
        self.assertEqual([], tool_cache_problems(LEGS, CACHES))


@pytest.mark.parametrize(
    ("drifted", "problem"),
    [
        pytest.param(LEGS, "expected ['1/3', '2/3', '3/3']", id="fewer legs than shards"),
        pytest.param(LEGS.replace("['1/2', '2/2']", "['1/2', '1/2']"), "shards", id="a shard twice"),
        pytest.param(
            LEGS.replace("runs-on: windows-latest", "runs-on: ubuntu-latest"), "not windows-latest", id="not on Windows"
        ),
        pytest.param(LEGS.replace(" --shard $env:SHARD", ""), "does not run its leg's --shard", id="no --shard"),
        pytest.param(
            LEGS.replace("SHARD: ${{ matrix.shard }}", "SHARD: 1/2"),
            "does not run its leg's --shard",
            id="a literal shard",
        ),
        pytest.param(LEGS.replace("tests/run_validation.py", "tests/other.py"), "no step runs", id="another runner"),
        # The name the seconds recorder reads, which says Windows beside the Linux job.
        pytest.param(
            LEGS.replace("Windows shard ${{ matrix.shard }}, ", "Shard ${{ matrix.shard }} on "),
            "are named",
            id="named without Windows",
        ),
        pytest.param(
            LEGS.replace("    name: Windows shard", "    name: Windows Shard"), "are named", id="named in other case"
        ),
    ],
)
def test_a_leg_misnamed_or_off_its_own_shard_fails(drifted: str, problem: str) -> None:
    count = 3 if problem.startswith("expected") else 2
    problems = leg_problems(drifted, count)
    assert any(problem in found for found in problems), problems


@pytest.mark.parametrize(
    ("drifted", "problem"),
    [
        pytest.param(
            LEGS.replace("key: tool-${{ env.TOOL_VERSION }}", "key: tool-1.2.3"),
            "the cache keys are",
            id="a literal key",
        ),
        pytest.param(
            LEGS.replace("env:\n  TOOL_VERSION: '1.2.3'\n", "env:\n  OTHER: '1'\n"), "does not pin", id="no pin"
        ),
        pytest.param(
            LEGS.replace("--version $env:TOOL_VERSION", "--version 1.2.3"), "no step runs", id="a literal version"
        ),
        pytest.param(LEGS.replace("          cache: pip\n", ""), "setup-python does not cache pip", id="no pip cache"),
        pytest.param(
            LEGS.replace("requirements/requirements-dev.txt", "requirements.txt"),
            "setup-python does not cache pip",
            id="another requirements file",
        ),
    ],
)
def test_a_tool_cache_off_its_workflow_pin_fails(drifted: str, problem: str) -> None:
    problems = tool_cache_problems(drifted, CACHES)
    assert any(problem in found for found in problems), problems


MYPY_SETUP = "jobs:\n  suite:\n    steps:\n      - id: python\n        uses: actions/setup-python@SHA # v1\n"
MYPY_RESTORE = (
    "      - uses: actions/cache@SHA # v1\n        with:\n"
    "          path: ${{ runner.temp }}/mypy-cache\n"
    "          key: mypy-${{ runner.os }}-${{ steps.python.outputs.python-version }}-${{ strategy.job-index }}-"
    "${{ hashFiles('requirements/requirements-dev.txt') }}\n"
)
MYPY_VALIDATE = (
    "      - name: Validate\n        env:\n          SHARD: ${{ matrix.shard }}\n"
    "          VALIDATION_MYPY_CACHE: ${{ runner.temp }}/mypy-cache\n"
    "        run: python tests/run_validation.py --shard $env:SHARD\n"
)
MYPY_CACHE = MYPY_SETUP + MYPY_RESTORE + MYPY_VALIDATE


def test_mypy_cache_restored_before_validation_and_named_to_it_passes() -> None:
    assert mypy_cache_problems(MYPY_CACHE, "suite") == []
    # The tool caches' policy leaves mypy's cache, which no pin keys, to this one.
    assert tool_cache_problems(LEGS.replace("tool-${{ env", "mypy-${{ env"), {}) == []


@pytest.mark.parametrize(
    ("drifted", "problem"),
    [
        pytest.param(MYPY_CACHE.replace("-${{ strategy.job-index }}", ""), "restores mypy's cache as", id="no leg"),
        pytest.param(
            MYPY_CACHE.replace("${{ hashFiles('requirements/requirements-dev.txt') }}", "1"),
            "restores mypy's cache as",
            id="no pin",
        ),
        pytest.param(
            MYPY_CACHE.replace("path: ${{ runner.temp }}/mypy-cache", "path: .mypy_cache"),
            "restores mypy's cache as",
            id="another folder",
        ),
        pytest.param(
            MYPY_CACHE.replace("      - id: python\n", "      - id: setup\n"), "is not the step `python`", id="no id"
        ),
        pytest.param(
            MYPY_CACHE.replace("          VALIDATION_MYPY_CACHE: ${{ runner.temp }}/mypy-cache\n", ""),
            "does not name",
            id="not named to validation",
        ),
        pytest.param(
            MYPY_SETUP + MYPY_VALIDATE + MYPY_RESTORE, "after validation runs", id="restored after validation"
        ),
    ],
)
def test_a_mypy_cache_off_its_key_folder_or_order_fails(drifted: str, problem: str) -> None:
    problems = mypy_cache_problems(drifted, "suite")
    assert any(problem in found for found in problems), problems


# The Linux legs' Python: the floor on every event, and the latest stable release beside it on the schedule only.
SCHEDULED_LATEST = "${{ github.event_name == 'schedule' && fromJSON('[\"3.14\", \"3.x\"]') || fromJSON('[\"3.14\"]') }}"
LINUX = (
    "env:\n  TOOL_VERSION: '1.2.3'\n\njobs:\n  suite:\n    runs-on: windows-latest\n"
    "  linux:\n    name: Linux shard ${{ matrix.shard }}, Python ${{ matrix.python-version }}\n"
    "    runs-on: ubuntu-latest\n    strategy:\n      fail-fast: false\n      matrix:\n"
    f"        python-version: {SCHEDULED_LATEST}\n        shard: ['1/2', '2/2']\n    steps:\n"
    "      - uses: actions/checkout@SHA # v1\n        with:\n          persist-credentials: false\n"
    "          fetch-depth: 0\n"
    "      - uses: actions/setup-python@SHA # v1\n        with:\n"
    "          python-version: ${{ matrix.python-version }}\n"
    "          cache: pip\n          cache-dependency-path: requirements/requirements-dev.txt\n"
    "      - uses: actions/cache@SHA # v1\n        with:\n          key: tool-${{ env.TOOL_VERSION }}\n"
    "      - run: |\n"
    '          echo "$SHELLCHECK_LINUX_SHA256  $archive" | sha256sum --check --strict\n'
    "      - shell: pwsh\n"
    "        run: Install-Module PSScriptAnalyzer -RequiredVersion $env:PSSCRIPTANALYZER_VERSION -Force\n"
    "      - run: |\n          python -m pip install --require-hashes --only-binary :all: -r "
    "requirements/requirements-dev.txt\n"
    "      - name: Run\n        shell: pwsh\n        env:\n          SHARD: ${{ matrix.shard }}\n        run: |\n"
    "          $arguments = @('-B', 'tests/run_validation.py', '-v', '--shard', $env:SHARD)\n"
    "          if ($env:GITHUB_EVENT_NAME -ne 'pull_request') { $arguments += '--full' }\n"
    "          else { $arguments += '--no-pr-checks' }\n"
    "          python @arguments\n"
    "          if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }\n"
    "  validate:\n    needs: suite\n"
)


class LinuxJobFixtures(unittest.TestCase):
    def test_the_linux_job_runs_the_whole_run_across_its_legs_named_as_linux(self) -> None:
        self.assertEqual([], posix_job_problems(LINUX, 2))

    def test_the_macos_job_is_held_to_its_own_runner_name_and_digest_check(self) -> None:
        bash = (
            "      - name: Install Bash\n        shell: bash\n        run: |\n          brew install bash\n"
            '          echo "$(brew --prefix bash)/bin" >> "$GITHUB_PATH"\n'
        )
        mac = (
            LINUX.replace("  linux:\n    name: Linux shard", "  macos:\n    name: macOS shard")
            .replace("runs-on: ubuntu-latest", "runs-on: macos-latest")
            .replace(
                '"$SHELLCHECK_LINUX_SHA256  $archive" | sha256sum --check --strict',
                '"$SHELLCHECK_MACOS_SHA256  $archive" | shasum --algorithm 256 --check --strict',
            )
        )
        run = "      - name: Run\n"
        macos = mac.replace(run, bash + run)
        self.assertEqual([], posix_job_problems(macos, 2, "macos"))
        self.assertEqual(["there is no macos job"], posix_job_problems(LINUX, 2, "macos"))
        # The Linux image's Bash meets the floor, so the Linux job installs none.
        self.assertNotIn("brew install bash", LINUX)
        for drifted, problem in (
            # macOS's own /bin/bash is older than validation's Bash floor, so the legs install Homebrew's first.
            (mac, "brew install bash"),
            (macos.replace("          brew install bash\n", ""), "brew install bash"),
            (macos.replace('          echo "$(brew --prefix bash)/bin" >> "$GITHUB_PATH"\n', ""), "brew --prefix"),
            # The whole of Homebrew's bin, which holds Homebrew's python3, ahead of the Python the leg set up.
            (macos.replace("--prefix bash)/bin", "--prefix)/bin"), "puts another folder ahead on PATH"),
            (
                macos.replace(run, '      - run: echo "$(brew --prefix)/bin" >> "$GITHUB_PATH"\n' + run),
                "puts another folder ahead on PATH",
            ),
            # A step after the validation step changes PATH for no step that runs validation.
            (mac.replace("  validate:\n", bash + "  validate:\n"), "before validation runs"),
            (macos.replace("runs-on: macos-latest", "runs-on: ubuntu-latest"), "not macos-latest"),
            (macos.replace("name: macOS shard", "name: Linux shard"), "the macos job's legs are named"),
            (
                macos.replace("shasum --algorithm 256 --check --strict", "sha256sum --check --strict"),
                "SHELLCHECK_MACOS",
            ),
            (macos.replace("['1/2', '2/2']", "['1/1']"), "the macos matrix's shards"),
        ):
            with self.subTest(problem=problem):
                problems = posix_job_problems(drifted, 2, "macos")
                self.assertTrue(any(problem in found for found in problems), problems)

    def test_the_linux_job_restores_its_tools_from_caches_keyed_on_the_workflow_pins(self) -> None:
        caches = {"tool-${{ env.TOOL_VERSION }}": "sha256sum --check --strict"}
        self.assertEqual([], tool_cache_problems(LINUX, caches, job="linux"))
        # The Windows legs' caches are not the Linux job's.
        problems = tool_cache_problems(LINUX, caches)
        self.assertTrue(any("the cache keys are []" in problem for problem in problems), problems)


@pytest.mark.parametrize(
    ("drifted", "problem"),
    [
        pytest.param(LINUX.replace("  linux:\n", "  other:\n"), "there is no linux job", id="no linux job"),
        pytest.param(
            LINUX.replace("runs-on: ubuntu-latest", "runs-on: ubuntu-22.04"), "not ubuntu-latest", id="a pinned Ubuntu"
        ),
        pytest.param(
            LINUX.replace("    name: Linux shard ", "    name: Ubuntu shard "), "legs are named", id="named for Ubuntu"
        ),
        pytest.param(
            LINUX.replace("    name: Linux shard ${{ matrix.shard }}, Python ${{ matrix.python-version }}\n", ""),
            "legs are named",
            id="unnamed",
        ),
        # The name the seconds recorder reads, with each leg's shard.
        pytest.param(
            LINUX.replace("    name: Linux shard ${{ matrix.shard }}, ", "    name: Linux, "),
            "legs are named",
            id="named without the shard",
        ),
        # The name before the Linux legs were named as the Windows legs are.
        pytest.param(
            LINUX.replace(
                "    name: Linux shard ${{ matrix.shard }}, Python ${{ matrix.python-version }}\n",
                "    name: Validation on Linux, shard ${{ matrix.shard }}\n",
            ),
            "legs are named",
            id="the old name",
        ),
        # A typed version in the name could say another Python than the one set up.
        pytest.param(
            LINUX.replace("Python ${{ matrix.python-version }}\n", "Python 3.14\n"),
            "legs are named",
            id="a typed version in the name",
        ),
        pytest.param(LINUX, "expected ['1/3', '2/3', '3/3']", id="fewer legs than shards"),
        pytest.param(LINUX.replace("['1/2', '2/2']", "['1/2', '1/2']"), "shards", id="a shard twice"),
        pytest.param(LINUX.replace("      fail-fast: false\n", ""), "fail-fast", id="fail-fast left on"),
        pytest.param(
            LINUX.replace("      fail-fast: false\n", "      fail-fast: true\n"), "fail-fast", id="fail-fast set on"
        ),
        pytest.param(
            LINUX.replace("          SHARD: ${{ matrix.shard }}\n", "          SHARD: 1/2\n"),
            "does not run its leg's --shard",
            id="a literal shard",
        ),
        pytest.param(
            LINUX.replace("          fetch-depth: 0\n", "          fetch-depth: 1\n"),
            "the whole history",
            id="a shallow checkout",
        ),
        # The latest stable release dropped from the weekly run, so the Linux-only branches never meet it.
        pytest.param(LINUX.replace(SCHEDULED_LATEST, "['3.14']"), "matrix's Python", id="the floor alone"),
        pytest.param(LINUX.replace(', "3.x"]', "]"), "matrix's Python", id="the floor alone on the schedule"),
        # The latest stable release on every pull request, where a new interpreter would block the required check.
        pytest.param(LINUX.replace(SCHEDULED_LATEST, "['3.14', '3.x']"), "matrix's Python", id="latest on every event"),
        pytest.param(
            LINUX.replace("|| fromJSON('[\"3.14\"]')", '|| fromJSON(\'["3.14", "3.x"]\')'),
            "matrix's Python",
            id="latest on every pull request",
        ),
        pytest.param(
            LINUX.replace("github.event_name == 'schedule'", "github.event_name != 'pull_request'"),
            "matrix's Python",
            id="latest on every push",
        ),
        pytest.param(LINUX.replace(SCHEDULED_LATEST, "['3.x']"), "matrix's Python", id="another Python"),
        pytest.param(
            LINUX.replace(f"        python-version: {SCHEDULED_LATEST}\n", ""),
            "matrix's Python",
            id="no Python in the matrix",
        ),
        # The name reads the matrix, so setup-python must install what it says.
        pytest.param(
            LINUX.replace("python-version: ${{ matrix.python-version }}", "python-version: '3.14'"),
            "sets up Python",
            id="a typed version in setup-python",
        ),
        pytest.param(LINUX.replace("          cache: pip\n", ""), "sets up Python", id="no pip cache"),
        pytest.param(
            LINUX.replace(" | sha256sum --check --strict", ""),
            "sha256sum --check --strict",
            id="an unchecked ShellCheck archive",
        ),
        pytest.param(
            LINUX.replace("-RequiredVersion $env:PSSCRIPTANALYZER_VERSION ", ""),
            "Install-Module PSScriptAnalyzer",
            id="an unpinned analyzer",
        ),
        pytest.param(
            LINUX.replace(
                "      - run: |\n"
                "          python -m pip install --require-hashes --only-binary :all: -r "
                "requirements/requirements-dev.txt\n",
                "",
            ),
            "requirements-dev",
            id="no development dependencies",
        ),
        pytest.param(
            LINUX.replace(" --require-hashes --only-binary :all: -r", " --only-binary :all: -r"),
            "requirements-dev",
            id="no hash checking",
        ),
        pytest.param(
            LINUX.replace(" --require-hashes --only-binary :all: -r", " --require-hashes -r"),
            "requirements-dev",
            id="source distributions allowed",
        ),
        pytest.param(
            LINUX.replace("      - name: Run\n        shell: pwsh\n", "      - name: Run\n        shell: bash\n"),
            "not pwsh",
            id="run in bash",
        ),
        pytest.param(
            LINUX.replace(", '--shard', $env:SHARD)", ")"), "LEG_VALIDATION_LINES", id="the whole run on each leg"
        ),
        pytest.param(LINUX.replace("{ $arguments += '--full' }", "{ }"), "LEG_VALIDATION_LINES", id="never --full"),
        pytest.param(
            LINUX.replace("          else { $arguments += '--no-pr-checks' }\n", ""),
            "LEG_VALIDATION_LINES",
            id="the pull request checks on a pull request",
        ),
        pytest.param(
            LINUX.replace(
                "          else { $arguments += '--no-pr-checks' }\n",
                "          else { $arguments += @('--pr-title', $titleFile) }\n",
            ),
            "LEG_VALIDATION_LINES",
            id="the title read on a leg",
        ),
        pytest.param(
            LINUX.replace("      - name: Run\n", "      - run: python tests/run_validation.py\n      - name: Run\n"),
            "not one",
            id="two runs",
        ),
    ],
)
def test_a_linux_job_that_runs_less_than_the_whole_run_or_is_misnamed_fails(drifted: str, problem: str) -> None:
    count = 3 if problem.startswith("expected") else 2
    problems = posix_job_problems(drifted, count)
    assert any(problem in found for found in problems), problems


def _pwsh_step(name: str, lines: tuple[str, ...], condition: str = "") -> str:
    step = f"      - name: {name}\n" + (f"        if: {condition}\n" if condition else "")
    return step + "        shell: pwsh\n        run: |\n" + "".join(f"          {line}\n" for line in lines)


VALIDATION_STEP = "      - name: Validate\n        run: python tests/run_validation.py\n"
GALLERY_STEP = (
    "Show the latest release",
    ('Write-Host "latest: $((Find-Module PSScriptAnalyzer -ErrorAction Stop).Version)"',),
    "github.event_name == 'schedule'",
)


def _job(name: str, *steps: str) -> str:
    return f"jobs:\n  {name}:\n    steps:\n" + "".join(steps)


RESOLVED_PYTHON_LINES = ("foreach ($command in @('python', 'bash')) {", "& $resolved.Source --version", "}")
VERIFY_LINES = RESOLVED_PYTHON_LINES + PINNED_TOOL_LINES
PINNED = _job("suite", _pwsh_step("Verify", VERIFY_LINES), _pwsh_step(*GALLERY_STEP), VALIDATION_STEP)


class PinnedToolFixtures(unittest.TestCase):
    def test_the_tools_are_verified_at_their_pins_and_the_gallery_queried_on_the_schedule_only(self) -> None:
        self.assertEqual([], pinned_tool_problems(PINNED, "suite"))


@pytest.mark.parametrize(
    ("drifted", "problem"),
    [
        pytest.param(
            _job("suite", VALIDATION_STEP, _pwsh_step("Verify", VERIFY_LINES)),
            "verifies the pinned tools before validation runs",
            id="verified after validation",
        ),
        pytest.param(
            _job("suite", _pwsh_step("Verify", RESOLVED_PYTHON_LINES + PINNED_TOOL_LINES[1:]), VALIDATION_STEP),
            "verifies the pinned tools",
            id="ShellCheck's version unread",
        ),
        pytest.param(
            _job("suite", _pwsh_step("Verify", RESOLVED_PYTHON_LINES + PINNED_TOOL_LINES[:3]), VALIDATION_STEP),
            "verifies the pinned tools",
            id="PSScriptAnalyzer unchecked",
        ),
        pytest.param(
            PINNED.replace("        shell: pwsh\n", "        shell: bash\n", 1),
            "verifies the pinned tools",
            id="not PowerShell",
        ),
        pytest.param(
            PINNED.replace("        if: github.event_name == 'schedule'\n", ""),
            "queries the gallery on every event",
            id="gallery queried on every event",
        ),
        pytest.param(
            PINNED.replace("github.event_name == 'schedule'", "github.event_name != 'schedule'"),
            "queries the gallery on every event",
            id="gallery queried off the schedule",
        ),
        pytest.param(
            _job("linux", _pwsh_step("Verify", VERIFY_LINES), VALIDATION_STEP),
            "no pwsh step of the suite job",
            id="verified in another job",
        ),
        # The weekly legs' matrix names `3.x`, so only the log says which release ran.
        pytest.param(
            _job("suite", _pwsh_step("Verify", PINNED_TOOL_LINES), VALIDATION_STEP),
            "does not print the Python it resolves",
            id="no tool loop",
        ),
        pytest.param(
            PINNED.replace("@('python', 'bash')", "@('bash', 'python')"),
            "does not print the Python it resolves",
            id="Python not first",
        ),
        pytest.param(
            PINNED.replace("          & $resolved.Source --version\n", ""),
            "does not print the Python it resolves",
            id="versions unprinted",
        ),
    ],
)
def test_a_tool_off_its_pin_or_a_gallery_query_on_every_event_fails(drifted: str, problem: str) -> None:
    problems = pinned_tool_problems(drifted, "suite")
    assert any(problem in found for found in problems), problems


SCHEDULE = "github.event_name == 'schedule'"
DEFENDER = _job("suite", _pwsh_step("Show", DEFENDER_LINES, SCHEDULE), VALIDATION_STEP)
UNPRINTED = "no pwsh step of the suite job prints Defender's real-time protection state on the schedule"


class DefenderFixtures(unittest.TestCase):
    def test_the_weekly_run_alone_prints_real_time_protection(self) -> None:
        self.assertEqual([], defender_problems(DEFENDER))


@pytest.mark.parametrize(
    ("drifted", "problem"),
    [
        pytest.param(DEFENDER.replace("Get-MpComputerStatus", "Get-MpPreference"), UNPRINTED, id="the state unread"),
        pytest.param(
            DEFENDER.replace('          Write-Host "Defender', '          # "Defender'),
            UNPRINTED,
            id="the state unprinted",
        ),
        pytest.param(
            _job("linux", _pwsh_step("Show", DEFENDER_LINES, SCHEDULE), VALIDATION_STEP), UNPRINTED, id="another job"
        ),
        pytest.param(
            DEFENDER.replace(f"        if: {SCHEDULE}\n", ""),
            "reads Defender's real-time protection on every event",
            id="read on every event",
        ),
        pytest.param(
            DEFENDER.replace(SCHEDULE, "github.event_name != 'schedule'"),
            "reads Defender's real-time protection on every event",
            id="read off the schedule",
        ),
        pytest.param(
            _job(
                "suite",
                _pwsh_step("Show", DEFENDER_LINES, SCHEDULE),
                _pwsh_step("Exclude", ("Add-MpPreference -ExclusionPath $env:RUNNER_TEMP -ErrorAction Stop",)),
                VALIDATION_STEP,
            ),
            "adds a Defender exclusion",
            id="an exclusion added",
        ),
    ],
)
def test_a_defender_reading_on_every_event_or_an_exclusion_fails(drifted: str, problem: str) -> None:
    problems = defender_problems(drifted)
    assert any(problem in found for found in problems), problems


def _image_job(probe: str = "", cache: str = "", install: str = "", first: str = "") -> str:
    """A Linux job that reads whether the image has the pinned analyzer and restores and installs it only if not, with
    `first` as its first step and its validation step last unless `first` is that step."""
    lines = "".join(f"          {line}\n" for line in IMAGE_MODULE_LINES)
    cache_if = cache or f"steps.{IMAGE_MODULE_STEP}.outputs.installed != 'true'"
    install_if = install or (
        f"steps.{IMAGE_MODULE_STEP}.outputs.installed != 'true' && steps.analyzer.outputs.cache-hit != 'true'"
    )
    return _job(
        "linux",
        first,
        f"      - name: Find\n        id: {IMAGE_MODULE_STEP}\n{probe}        shell: pwsh\n        run: |\n{lines}",
        f"      - name: Restore\n        id: analyzer\n        if: {cache_if}\n        uses: actions/cache@SHA # v1\n"
        "        with:\n          key: psscriptanalyzer-${{ runner.os }}-${{ env.PSSCRIPTANALYZER_VERSION }}\n",
        f"      - name: Install\n        if: {install_if}\n        shell: pwsh\n"
        "        run: Install-Module PSScriptAnalyzer -RequiredVersion $env:PSSCRIPTANALYZER_VERSION -Force\n",
        "" if first == VALIDATION_STEP else VALIDATION_STEP,
    )


class ImageModuleFixtures(unittest.TestCase):
    def test_the_analyzer_is_restored_and_installed_only_when_the_image_lacks_the_pin(self) -> None:
        self.assertEqual([], image_module_problems(_image_job(), "linux"))


@pytest.mark.parametrize(
    ("drifted", "problem"),
    [
        pytest.param(
            _image_job().replace(f"        id: {IMAGE_MODULE_STEP}\n", ""),
            f"steps with id {IMAGE_MODULE_STEP}, not one",
            id="no image step",
        ),
        pytest.param(
            _image_job().replace(
                "Where-Object { [string]$_.Version -eq $env:PSSCRIPTANALYZER_VERSION }", "Select-Object -First 1"
            ),
            "does not record, on every event, whether the image has the pinned PSScriptAnalyzer",
            id="any version counted",
        ),
        pytest.param(
            _image_job(probe=f"        if: {SCHEDULE}\n"),
            "does not record, on every event, whether the image has the pinned PSScriptAnalyzer",
            id="the image read on the schedule only",
        ),
        pytest.param(
            _image_job(cache="always()"),
            "restores PSScriptAnalyzer's cache whether or not the image has the pin",
            id="the cache restored whatever the image",
        ),
        pytest.param(
            _image_job(install="steps.analyzer.outputs.cache-hit != 'true'"),
            "installs PSScriptAnalyzer whether or not the image has the pin",
            id="installed whatever the image",
        ),
        pytest.param(
            _image_job(install=f"steps.{IMAGE_MODULE_STEP}.outputs.installed != 'true'"),
            "installs PSScriptAnalyzer whether or not the image has the pin",
            id="installed over a cache hit",
        ),
        pytest.param(
            _image_job(first=VALIDATION_STEP),
            "after validation",
            id="read after validation",
        ),
    ],
)
def test_an_analyzer_restored_or_installed_whatever_the_image_has_fails(drifted: str, problem: str) -> None:
    problems = image_module_problems(drifted, "linux")
    assert any(problem in found for found in problems), problems


REQUIRED_CHECK = (
    "jobs:\n  suite:\n    runs-on: windows-latest\n  linux:\n    runs-on: ubuntu-latest\n"
    "  macos:\n    runs-on: macos-latest\n"
    "  validate:\n    name: Validation\n    if: ${{ !cancelled() }}\n    needs: [suite, linux, macos]\n    steps:\n"
    "      - name: Require every leg to pass\n        env:\n          WINDOWS: ${{ needs.suite.result }}\n"
    "          LINUX: ${{ needs.linux.result }}\n          MACOS: ${{ needs.macos.result }}\n        run: |\n"
    '          test "$WINDOWS" = success\n          test "$LINUX" = success\n          test "$MACOS" = success\n'
)
# The platforms whose legs the Validation check needs: Windows, Linux, and macOS.
REQUIRED_PLATFORM_JOBS = ("suite", "linux", "macos")


class RequiredCheckFixtures(unittest.TestCase):
    def test_the_one_required_check_fails_unless_every_platform_passes(self) -> None:
        self.assertEqual([], required_check_problems(REQUIRED_CHECK, REQUIRED_PLATFORM_JOBS))


@pytest.mark.parametrize(
    ("drifted", "problem"),
    [
        # The shape before the Linux job joined the check: it reported, and a red run could still merge.
        pytest.param(
            REQUIRED_CHECK.replace("    needs: [suite, linux, macos]\n", "    needs: suite\n")
            .replace("          LINUX: ${{ needs.linux.result }}\n", "")
            .replace('          test "$LINUX" = success\n', ""),
            "does not need the linux job",
            id="the suite job alone",
        ),
        pytest.param(
            REQUIRED_CHECK.replace("    needs: [suite, linux, macos]\n", "    needs: linux\n"),
            "the suite job",
            id="the linux job alone",
        ),
        # The shape before the macOS job joined the check: its legs went on after an error, and the check did not need
        # them, so a red macOS leg could still merge.
        pytest.param(
            REQUIRED_CHECK.replace("    needs: [suite, linux, macos]\n", "    needs: [suite, linux]\n")
            .replace("          MACOS: ${{ needs.macos.result }}\n", "")
            .replace('          test "$MACOS" = success\n', ""),
            "does not need the macos job",
            id="the macos job left out",
        ),
        pytest.param(
            REQUIRED_CHECK.replace("    needs: [suite, linux, macos]\n", "    needs: [suite, linux]\n"),
            "does not need the macos job",
            id="the macos job not needed",
        ),
        pytest.param(
            REQUIRED_CHECK.replace('          test "$MACOS" = success\n', ""),
            "macos job's result",
            id="the macos result unchecked",
        ),
        pytest.param(
            REQUIRED_CHECK.replace(
                "    runs-on: macos-latest\n", "    runs-on: macos-latest\n    continue-on-error: true\n"
            ),
            "the macos job sets continue-on-error",
            id="the macos job goes on after an error",
        ),
        pytest.param(
            REQUIRED_CHECK.replace(
                "    runs-on: ubuntu-latest\n", "    runs-on: ubuntu-latest\n    continue-on-error: false\n"
            ),
            "the linux job sets continue-on-error",
            id="continue-on-error set at all",
        ),
        # A step that goes on after an error ends its job in success whatever it found, so the job's result reads green.
        pytest.param(
            REQUIRED_CHECK.replace(
                "    runs-on: macos-latest\n",
                "    runs-on: macos-latest\n    steps:\n      - name: Run repository validation\n"
                "        continue-on-error: true\n        run: python -B tests/run_validation.py\n",
            ),
            "the macos job's step 'Run repository validation' sets continue-on-error",
            id="the validation step goes on after an error",
        ),
        pytest.param(
            REQUIRED_CHECK.replace(
                "    runs-on: windows-latest\n",
                "    runs-on: windows-latest\n    steps:\n      - run: python -B tests/run_validation.py\n"
                "        continue-on-error: ${{ matrix.experimental }}\n",
            ),
            "the suite job's step 1 sets continue-on-error",
            id="an unnamed step goes on after an error by an expression",
        ),
        pytest.param(
            REQUIRED_CHECK.replace(
                "      - name: Require every leg to pass\n",
                "      - name: Require every leg to pass\n        continue-on-error: true\n",
            ),
            "the validate job's step 'Require every leg to pass' sets continue-on-error",
            id="the check's own step goes on after an error",
        ),
        pytest.param(
            REQUIRED_CHECK.replace('          test "$LINUX" = success\n', ""),
            "linux job's result",
            id="the linux result unchecked",
        ),
        pytest.param(
            REQUIRED_CHECK.replace("${{ needs.linux.result }}", "${{ needs.suite.result }}"),
            "linux job's result",
            id="the suite result read twice",
        ),
        pytest.param(
            REQUIRED_CHECK.replace('"$WINDOWS" = success', '"$WINDOWS" != cancelled'),
            "suite job's result",
            id="a failed suite passes",
        ),
        pytest.param(REQUIRED_CHECK.replace("    if: ${{ !cancelled() }}\n", ""), "skip the check", id="no condition"),
        pytest.param(
            REQUIRED_CHECK.replace("    if: ${{ !cancelled() }}\n", "    if: ${{ success() }}\n"),
            "skip the check",
            id="only on success",
        ),
        pytest.param(
            REQUIRED_CHECK.replace("    name: Validation\n", "    name: Validation on Windows\n"),
            "required check",
            id="renamed",
        ),
    ],
)
def test_a_required_check_that_passes_without_every_platform_fails(drifted: str, problem: str) -> None:
    problems = required_check_problems(drifted, REQUIRED_PLATFORM_JOBS)
    assert any(problem in found for found in problems), problems


# The required check with the macOS legs waiting on the scope job, which says whether they are to run, and the check
# reading its result and output to let them skip.
SKIP_CONDITION = skip_condition("macos", "scope")
SKIPPING_CHECK = (
    REQUIRED_CHECK.replace("  suite:\n", "  scope:\n    runs-on: ubuntu-latest\n  suite:\n")
    .replace("    runs-on: macos-latest\n", f"    runs-on: macos-latest\n    needs: scope\n    if: {SKIP_CONDITION}\n")
    .replace("    needs: [suite, linux, macos]\n", "    needs: [scope, suite, linux, macos]\n")
    .replace(
        "          MACOS: ${{ needs.macos.result }}\n",
        "          MACOS: ${{ needs.macos.result }}\n          SCOPE: ${{ needs.scope.result }}\n"
        "          MACOS_RUNS: ${{ needs.scope.outputs.macos }}\n",
    )
    .replace('          test "$MACOS" = success\n', f"          {skip_line('macos', 'SCOPE', 'MACOS_RUNS', 'MACOS')}\n")
)


def test_a_required_check_that_lets_the_macos_legs_skip_on_a_pull_requests_own_run_passes() -> None:
    assert required_check_problems(SKIPPING_CHECK, REQUIRED_PLATFORM_JOBS, REQUIRED_SKIPS) == []


def test_the_macos_legs_skip_only_where_the_scope_job_succeeded_and_wrote_false() -> None:
    assert REQUIRED_SKIPS == {"macos": "scope"}
    assert SKIP_CONDITION == "${{ !cancelled() && needs.scope.outputs.macos != 'false' }}"
    assert skip_line("macos", "SCOPE", "MACOS_RUNS", "MACOS") == (
        'if [ "$SCOPE" = success ] && [ "$MACOS_RUNS" = false ] && [ "$MACOS" = skipped ]; then echo "The macos '
        'legs skipped, as a pull request\'s own run skips them"; else test "$MACOS" = success; fi'
    )


@pytest.mark.parametrize(
    ("drifted", "problem"),
    [
        # Main's workflow before the legs skipped: a pull request's own run waits for macOS runners.
        pytest.param(REQUIRED_CHECK, "the macos job runs with no condition", id="the macos legs on every run"),
        # A scope job that failed writes no output, so a condition that needs it true skips the legs on a train.
        pytest.param(
            SKIPPING_CHECK.replace(
                f"    if: {SKIP_CONDITION}\n", "    if: ${{ !cancelled() && needs.scope.outputs.macos == 'true' }}\n"
            ),
            "the macos job runs if",
            id="skipped where the scope job failed",
        ),
        # Without a status function, a scope job that failed skips the legs on main.
        pytest.param(
            SKIPPING_CHECK.replace(
                f"    if: {SKIP_CONDITION}\n", "    if: ${{ needs.scope.outputs.macos != 'false' }}\n"
            ),
            "the macos job runs if",
            id="skipped where the scope job did not succeed",
        ),
        pytest.param(
            SKIPPING_CHECK.replace("    needs: scope\n", ""),
            "the macos job needs None, not the scope job alone",
            id="the macos legs wait on no scope",
        ),
        pytest.param(
            SKIPPING_CHECK.replace("    needs: [scope, suite, linux, macos]\n", "    needs: [suite, linux, macos]\n"),
            "the validate job does not need the scope job",
            id="the check does not wait on the scope",
        ),
        # The check lets the legs skip on any run, main's included.
        pytest.param(
            SKIPPING_CHECK.replace('[ "$SCOPE" = success ] && [ "$MACOS_RUNS" = false ] && ', ""),
            "lets the macos job skip only where the scope job succeeded and wrote false",
            id="a skip passes on main",
        ),
        pytest.param(
            SKIPPING_CHECK.replace('[ "$SCOPE" = success ] && ', ""),
            "lets the macos job skip only where the scope job succeeded and wrote false",
            id="a skip passes where the scope job failed",
        ),
        pytest.param(
            SKIPPING_CHECK.replace('[ "$MACOS_RUNS" = false ]', '[ "$MACOS_RUNS" != true ]'),
            "lets the macos job skip only where the scope job succeeded and wrote false",
            id="an empty output lets the legs skip",
        ),
        pytest.param(
            SKIPPING_CHECK.replace("          MACOS_RUNS: ${{ needs.scope.outputs.macos }}\n", ""),
            "reads the macos job's result with the scope job's result and output",
            id="the check reads no output",
        ),
        pytest.param(
            SKIPPING_CHECK.replace("          SCOPE: ${{ needs.scope.result }}\n", ""),
            "reads the macos job's result with the scope job's result and output",
            id="the check reads no scope result",
        ),
        pytest.param(
            SKIPPING_CHECK.replace(
                "    runs-on: ubuntu-latest\n  macos:",
                f"    runs-on: ubuntu-latest\n    if: {SKIP_CONDITION}\n  macos:",
            ),
            "the linux job runs only if",
            id="the linux legs skip too",
        ),
    ],
)
def test_a_required_check_that_lets_a_leg_skip_where_it_is_to_run_fails(drifted: str, problem: str) -> None:
    problems = required_check_problems(drifted, REQUIRED_PLATFORM_JOBS, REQUIRED_SKIPS)
    assert any(problem in found for found in problems), problems


SCOPE_JOB_TEXT = (
    "jobs:\n  scope:\n    name: Legs to run\n    runs-on: ubuntu-latest\n    timeout-minutes: 5\n"
    "    permissions:\n      contents: none\n    outputs:\n      macos: ${{ steps.scope.outputs.macos }}\n"
    "    steps:\n      - name: Say whether the macOS legs run\n        id: scope\n        run: |\n"
    + "".join(f"          {line}\n" for line in SCOPE_SCRIPT)
)


def test_a_scope_job_that_reads_the_payload_with_no_checkout_and_no_permission_passes() -> None:
    assert scope_job_problems(SCOPE_JOB_TEXT) == []


@pytest.mark.parametrize(
    ("drifted", "problem"),
    [
        pytest.param(
            SCOPE_JOB_TEXT.replace(
                "    steps:\n",
                "    steps:\n      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1\n"
                "        with:\n          persist-credentials: false\n",
            ),
            "the scope job's checkout",
            id="a checkout",
        ),
        pytest.param(
            SCOPE_JOB_TEXT.replace("        id: scope\n", "        id: scope\n        env:\n          GH_TOKEN: x\n"),
            "the scope job's envs",
            id="a token given to the step",
        ),
        pytest.param(
            SCOPE_JOB_TEXT.replace("    timeout-minutes: 5\n", "    timeout-minutes: 5\n    env:\n      GH_TOKEN: x\n"),
            "sets an env",
            id="a token given to the job",
        ),
        # Setting one scope to none sets every other to none, so the job's token holds no permission at all.
        pytest.param(
            SCOPE_JOB_TEXT.replace("      contents: none\n", "      contents: read\n"),
            "not exactly `contents: none`",
            id="reading contents",
        ),
        pytest.param(
            SCOPE_JOB_TEXT.replace("      contents: none\n", "      contents: none\n      pull-requests: read\n"),
            "not exactly `contents: none`",
            id="reading pull requests",
        ),
        pytest.param(
            SCOPE_JOB_TEXT.replace("    permissions:\n      contents: none\n", ""),
            "permissions",
            id="the default token",
        ),
        # The branch read through an expression, pasted into the script.
        pytest.param(
            SCOPE_JOB_TEXT.replace('"$GITHUB_EVENT_PATH"', '<<< "${{ toJSON(github.event) }}"'),
            "the scope job's scripts",
            id="the payload through an expression",
        ),
        pytest.param(
            SCOPE_JOB_TEXT.replace("          macos=true\n", "          macos=false\n"),
            "the scope job's scripts",
            id="the legs skipped by default",
        ),
        pytest.param(
            SCOPE_JOB_TEXT.replace("      macos: ${{ steps.scope.outputs.macos }}\n", "      macos: 'false'\n"),
            "the scope job's outputs",
            id="an output the script does not write",
        ),
        pytest.param(
            SCOPE_JOB_TEXT.replace("        id: scope\n", "        id: scope\n        continue-on-error: true\n"),
            "goes on after an error",
            id="a step that goes on after an error",
        ),
    ],
)
def test_a_scope_job_that_reaches_beyond_the_payload_or_skips_by_default_fails(drifted: str, problem: str) -> None:
    problems = scope_job_problems(drifted)
    assert any(problem in found for found in problems), problems


def test_a_workflow_with_no_scope_job_fails_the_scope_policy() -> None:
    assert scope_job_problems("jobs:\n  suite:\n    runs-on: windows-latest\n") == [
        "validate.yml has no scope job, which says whether the macOS legs run"
    ]


def test_a_required_check_whose_scope_job_is_gone_fails() -> None:
    drifted = SKIPPING_CHECK.replace("  scope:\n    runs-on: ubuntu-latest\n", "")
    assert "the workflow has no scope job, which says whether the macos legs run" in required_check_problems(
        drifted, REQUIRED_PLATFORM_JOBS, REQUIRED_SKIPS
    )


def test_a_skip_for_a_job_the_check_does_not_need_or_the_workflow_lacks_fails() -> None:
    # A skip named for no job of the check, so nothing holds the job it names.
    assert required_check_problems(SKIPPING_CHECK, ("suite", "linux"), REQUIRED_SKIPS) == [
        "a skip is named for the macos job, which is not one of the jobs the check needs"
    ]
    drifted = SKIPPING_CHECK.replace("  macos:\n", "  mac:\n")
    assert "the workflow has no macos job, so a skip is named for nothing" in required_check_problems(
        drifted, REQUIRED_PLATFORM_JOBS, REQUIRED_SKIPS
    )


def _validate_step_script(job: str, name: str) -> str:
    """The script of validate.yml's step `name` in `job`, as the workflow holds it."""
    workflow = read_workflow((REPOSITORY_ROOT / ".github/workflows/validate.yml").read_text(encoding="utf-8"))
    assert isinstance(workflow, dict)
    jobs = workflow["jobs"]
    assert isinstance(jobs, dict)
    settings = jobs[job]
    assert isinstance(settings, dict)
    steps = settings["steps"]
    assert isinstance(steps, list)
    (step,) = [step for step in steps if isinstance(step, dict) and step.get("name") == name]
    assert isinstance(step, dict)
    return str(step["run"])


def _bash(script: str, environment: dict[str, str], tmp_path: Path) -> subprocess.CompletedProcess[bytes]:
    """`script` run as Actions runs a bash step: errexit and pipefail, and no profile."""
    path = tmp_path / "step.sh"
    path.write_text(script, encoding="utf-8")
    return subprocess.run(
        [str(platform_support.find_bash()), "--noprofile", "--norc", "-eo", "pipefail", str(path)],
        env=environment,
        capture_output=True,
        check=False,
        timeout=60,
    )


# The scope job's result, its output, and the macOS legs' result, against whether the check passes: it lets a skip
# pass only where the scope job succeeded and wrote false, a pull request's own run, and requires success anywhere
# else, where the output reads true or anything but false, an empty or unset reading included, or the scope job failed.
@pytest.mark.parametrize(
    ("scope", "runs", "macos", "passes"),
    [
        pytest.param("success", "false", "skipped", True, id="skipped on a pull request's own run"),
        pytest.param("success", "false", "success", True, id="run anyway on a pull request's own run"),
        pytest.param("success", "true", "success", True, id="passed on a merge train or main"),
        pytest.param("failure", "", "success", True, id="run where the scope job failed"),
        pytest.param("success", "false", "failure", False, id="failed on a pull request's own run"),
        pytest.param("success", "false", "cancelled", False, id="cancelled on a pull request's own run"),
        pytest.param("success", "true", "skipped", False, id="skipped on a merge train or main"),
        pytest.param("success", "true", "cancelled", False, id="cancelled on main"),
        pytest.param("success", "", "skipped", False, id="skipped with an empty output"),
        pytest.param("success", None, "skipped", False, id="skipped with no output"),
        pytest.param("failure", "false", "skipped", False, id="skipped where the scope job failed"),
    ],
)
def test_the_required_check_lets_the_macos_legs_skip_only_on_a_pull_requests_own_run(
    scope: str, runs: str | None, macos: str, passes: bool, tmp_path: Path
) -> None:
    environment = {key: value for key, value in os.environ.items() if key != "MACOS_RUNS"}
    environment |= {"WINDOWS": "success", "LINUX": "success", "ISSUES": "success", "MACOS": macos, "SCOPE": scope}
    if runs is not None:
        environment["MACOS_RUNS"] = runs
    finished = _bash(_validate_step_script("validate", "Require every leg to pass"), environment, tmp_path)
    assert (finished.returncode == 0) == passes, finished.stdout + finished.stderr


# The event and its payload, against what the scope job writes: false only for a pull request whose head branch is
# named, text, and not a merge train's; true for every other event and payload, one jq cannot read included.
@pytest.mark.parametrize(
    ("event", "payload", "output"),
    [
        pytest.param("pull_request", {"pull_request": {"head": {"ref": "fix/a"}}}, "false", id="a pull request"),
        pytest.param(
            "pull_request", {"pull_request": {"head": {"ref": "chore/merge-train-12"}}}, "true", id="a merge train"
        ),
        pytest.param(
            "pull_request",
            {"pull_request": {"head": {"ref": "fix/chore/merge-train-1"}}},
            "false",
            id="a train's name inside",
        ),
        pytest.param("push", {"ref": "refs/heads/main"}, "true", id="a push to main"),
        pytest.param("push", {"pull_request": {"head": {"ref": "fix/a"}}}, "true", id="a push carrying a pull request"),
        pytest.param("schedule", {}, "true", id="the schedule"),
        pytest.param("workflow_dispatch", {"ref": "refs/heads/fix/a"}, "true", id="a dispatch"),
        pytest.param("pull_request", {"pull_request": {"head": {"ref": ""}}}, "true", id="an empty head branch"),
        pytest.param("pull_request", {"pull_request": {"head": {}}}, "true", id="no head branch"),
        pytest.param("pull_request", {"pull_request": {"head": {"ref": 12}}}, "true", id="a head branch not text"),
        pytest.param("pull_request", {}, "true", id="no pull request"),
        pytest.param("pull_request", "not json", "true", id="a payload jq cannot read"),
        pytest.param("pull_request", None, "true", id="no payload"),
    ],
)
def test_the_scope_job_says_the_macos_legs_skip_only_on_a_pull_requests_own_run(
    event: str, payload: object, output: str, tmp_path: Path
) -> None:
    event_path = tmp_path / "event.json"
    if payload is not None:
        event_path.write_text(payload if isinstance(payload, str) else json.dumps(payload), encoding="utf-8")
    outputs = tmp_path / "outputs"
    environment = dict(os.environ)
    environment |= {"GITHUB_EVENT_NAME": event, "GITHUB_EVENT_PATH": str(event_path), "GITHUB_OUTPUT": str(outputs)}
    finished = _bash(_validate_step_script("scope", "Say whether the macOS legs run"), environment, tmp_path)
    assert finished.returncode == 0, finished.stdout + finished.stderr
    assert outputs.read_text(encoding="utf-8") == f"macos={output}\n"


VERIFY_LOGS = (
    "jobs:\n  deployable:\n    steps:\n"
    "      - name: First discovery\n        run: |\n"
    "          python deploy.py verify 2>&1 | Tee-Object -FilePath (Join-Path $env:LOGS 'verify-first.log')\n"
    "          $deployVerify = $LASTEXITCODE\n"
    "          python tools/deployable_report.py verify --label 'first deploy' "
    "--deploy-verify-exit $deployVerify --deploy-verify-log (Join-Path $env:LOGS 'verify-first.log')\n"
    "      - name: Second discovery\n        run: |\n"
    "          python deploy.py verify 2>&1 | Tee-Object -FilePath (Join-Path $env:LOGS 'verify-second.log')\n"
    "          $deployVerify = $LASTEXITCODE\n"
    "          python tools/deployable_report.py verify --label 'after uninstall and redeploy' "
    "--deploy-verify-exit $deployVerify --deploy-verify-log (Join-Path $env:LOGS 'verify-second.log')\n"
)


class VerifyLogFixtures(unittest.TestCase):
    def test_each_report_reads_the_log_its_own_verify_command_saved(self) -> None:
        self.assertEqual([], verify_log_problems(VERIFY_LOGS))
        self.assertEqual([], verify_log_problems(VERIFY_LOGS.replace("'", '"')))
        self.assertEqual([], verify_log_problems(VERIFY_LOGS.replace("python ", "  python ").replace(" --", "   --")))

    def test_wrong_swapped_or_missing_verify_logs_fail(self) -> None:
        first = "--deploy-verify-log (Join-Path $env:LOGS 'verify-first.log')"
        second = "--deploy-verify-log (Join-Path $env:LOGS 'verify-second.log')"
        for name, drifted in (
            (
                "swapped",
                VERIFY_LOGS.replace(first, "FIRST_ARGUMENT").replace(second, first).replace("FIRST_ARGUMENT", second),
            ),
            ("misspelt", VERIFY_LOGS.replace(first, first.replace("first.log", "frist.log"))),
            ("missing option", VERIFY_LOGS.replace(first, "")),
            ("missing argument", VERIFY_LOGS.replace(first, "--deploy-verify-log")),
            ("wrong directory", VERIFY_LOGS.replace(first, first.replace("$env:LOGS", "$env:OTHER"))),
            ("literal directory", VERIFY_LOGS.replace(first, first.replace("$env:LOGS", "'$env:LOGS'"))),
            ("wrong producer", VERIFY_LOGS.replace("'verify-first.log'", "'other.log'", 1)),
            ("both use wrong log", VERIFY_LOGS.replace("verify-first.log", "other.log")),
            ("both pairs use same log", VERIFY_LOGS.replace("verify-second.log", "verify-first.log")),
            ("missing save", VERIFY_LOGS.replace(" | Tee-Object -FilePath", " # Tee-Object -FilePath", 1)),
            ("missing producer", VERIFY_LOGS.replace("python deploy.py verify", "# python deploy.py verify", 1)),
            (
                "missing consumer",
                VERIFY_LOGS.replace(
                    "python tools/deployable_report.py verify", "# python tools/deployable_report.py verify", 1
                ),
            ),
            ("duplicate option", VERIFY_LOGS.replace(first, f"{first} {first}")),
            ("empty workflow", "jobs:\n  deployable:\n    steps: []\n"),
            ("missing job", "jobs:\n  other:\n    steps: []\n"),
            ("unclosed quote", VERIFY_LOGS.replace("'verify-first.log')", "'verify-first.log)", 1)),
        ):
            with self.subTest(drift=name):
                self.assertTrue(verify_log_problems(drifted), name)

    def test_comments_and_other_steps_cannot_supply_the_log_wiring(self) -> None:
        command = "python tools/deployable_report.py verify"
        drifted = VERIFY_LOGS.replace(command, f"# {command}", 1)
        drifted += (
            "      - run: |\n"
            "          python tools/deployable_report.py verify "
            "--deploy-verify-log (Join-Path $env:LOGS 'verify-first.log')\n"
        )
        self.assertTrue(verify_log_problems(drifted))
        self.assertTrue(verify_log_problems(VERIFY_LOGS.replace(command, f"echo '{command}", 1)))

    def test_a_report_before_its_producer_cannot_read_that_runs_log(self) -> None:
        lines = VERIFY_LOGS.splitlines()
        producer = next(index for index, line in enumerate(lines) if "python deploy.py verify" in line)
        report = next(index for index, line in enumerate(lines) if "python tools/deployable_report.py verify" in line)
        lines[producer], lines[report] = lines[report], lines[producer]
        self.assertTrue(verify_log_problems("\n".join(lines)))


_JOB_SETTINGS = (
    "    timeout-minutes: 45\n"
    "    strategy:\n      fail-fast: false\n      matrix:\n        runtimes: readme\n"
    "    env:\n      CODEX_VERSION: '1.0'\n"
)
DEPLOYABLE_JOBS = (
    "jobs:\n  deployable:\n    runs-on: windows-latest\n" + _JOB_SETTINGS + "    steps:\n"
    "      - name: Check out source\n        uses: actions/checkout@SHA # v1\n"
    "      - name: Make the Codex sandbox settings and record the Python aliases\n        run: Write-Host set\n"
    "      - name: Deploy\n        run: python deploy.py --all\n"
    "  deployable-linux:\n    runs-on: ubuntu-latest\n"
    + _JOB_SETTINGS
    + "    defaults:\n      run:\n        shell: bash\n"
    "    steps:\n"
    "      - name: Check out source\n        uses: actions/checkout@SHA # v1\n"
    "      - name: Deploy\n        run: python3 deploy.py --all\n"
)


CODEX_SETTINGS_WORKFLOW = (
    "jobs:\n  deployable:\n    runs-on: windows-latest\n    steps:\n"
    "      - name: Make the Codex sandbox settings and record the Python aliases\n        run: |\n"
    "          $config = Join-Path $env:USERPROFILE '.codex/config.toml'\n"
    "          $settings = @'\n"
    '          [features]\n          prefer_mxc = true\n          [windows]\n          sandbox = "elevated"\n'
    "          '@\n"
    "          Set-Content -LiteralPath $config -Value $settings -Encoding utf8NoBOM\n"
)
CODEX_GUIDE = (
    "Some prose.\n\nFor MXC with the elevated fallback, add this to `~/.codex/config.toml`:\n\n"
    '```toml\n[windows]\nsandbox = "elevated"\n[features]\nprefer_mxc = true\n```\n\nMore prose.\n'
)


class CodexSettingsFixtures(unittest.TestCase):
    def test_the_workflow_writes_the_guides_codex_settings_in_any_order(self) -> None:
        self.assertEqual([], codex_settings_problems(CODEX_SETTINGS_WORKFLOW, CODEX_GUIDE))

    def test_the_guide_s_lines_end_where_commonmark_ends_one(self) -> None:
        # A lone CR ends a line as LF does, so the fence after the paragraph is found.
        self.assertEqual([], codex_settings_problems(CODEX_SETTINGS_WORKFLOW, CODEX_GUIDE.replace("\n", "\r")))

    def test_config_may_be_joined_through_a_folder_variable(self) -> None:
        workflow = CODEX_SETTINGS_WORKFLOW.replace(
            "$config = Join-Path $env:USERPROFILE '.codex/config.toml'",
            "$directory = Join-Path $env:USERPROFILE '.codex'\n          $config = Join-Path $directory 'config.toml'",
        )
        self.assertEqual([], codex_settings_problems(workflow, CODEX_GUIDE))

    def test_the_guides_toml_fence_is_read_as_find_fences_reads_one(self) -> None:
        # A longer run, or one with trailing spaces, closes the fence; a closing run with an info string does not.
        closed = CODEX_GUIDE.replace("prefer_mxc = true\n```\n", "prefer_mxc = true\n````  \n")
        self.assertEqual([], codex_settings_problems(CODEX_SETTINGS_WORKFLOW, closed))
        unclosed = CODEX_GUIDE.replace("prefer_mxc = true\n```\n", "prefer_mxc = true\n``` toml\n")
        self.assertTrue(
            any(
                "docs/codex-support.md has no" in problem
                for problem in codex_settings_problems(CODEX_SETTINGS_WORKFLOW, unclosed)
            )
        )

    def test_each_departure_from_the_guides_codex_settings_fails(self) -> None:
        for workflow, guide, problem in (
            (CODEX_SETTINGS_WORKFLOW.replace("          prefer_mxc = true\n", ""), CODEX_GUIDE, "but docs/"),
            (CODEX_SETTINGS_WORKFLOW.replace('"elevated"', '"unelevated"'), CODEX_GUIDE, "but docs/"),
            (CODEX_SETTINGS_WORKFLOW, CODEX_GUIDE.replace("prefer_mxc = true", "prefer_mxc = false"), "but docs/"),
            (CODEX_SETTINGS_WORKFLOW.replace("sandbox settings and", "settings and"), CODEX_GUIDE, "0 steps named"),
            (CODEX_SETTINGS_WORKFLOW.replace("$settings = @'", "$written = @'"), CODEX_GUIDE, "no Codex settings"),
            (CODEX_SETTINGS_WORKFLOW + CODEX_SETTINGS_WORKFLOW.split("steps:\n")[1], CODEX_GUIDE, "2 steps named"),
            (
                CODEX_SETTINGS_WORKFLOW.replace("'.codex/config.toml'", "'.codex/other.toml'"),
                CODEX_GUIDE,
                "set $config",
            ),
            (CODEX_SETTINGS_WORKFLOW.replace("$env:USERPROFILE", "$env:TEMP"), CODEX_GUIDE, "set $config"),
            (
                CODEX_SETTINGS_WORKFLOW.replace("Join-Path $env:USERPROFILE '.codex/config.toml'", "'config.toml'"),
                CODEX_GUIDE,
                "set $config",
            ),
            (
                CODEX_SETTINGS_WORKFLOW.replace(
                    "          $settings = @'", "          $config = 'elsewhere.toml'\n          $settings = @'"
                ),
                CODEX_GUIDE,
                "set $config",
            ),
            (
                CODEX_SETTINGS_WORKFLOW.replace("$env:USERPROFILE '.codex", "$config '.codex"),
                CODEX_GUIDE,
                "set $config",
            ),
            (CODEX_SETTINGS_WORKFLOW.replace("-Value $settings", "-Value $other"), CODEX_GUIDE, "does not write"),
            (CODEX_SETTINGS_WORKFLOW.replace("prefer_mxc = true", "prefer_mxc ="), CODEX_GUIDE, "are not TOML"),
            (CODEX_SETTINGS_WORKFLOW, CODEX_GUIDE.replace("For MXC with", "For"), "docs/codex-support.md has no"),
            (CODEX_SETTINGS_WORKFLOW, CODEX_GUIDE.replace("```toml", "```text"), "docs/codex-support.md has no"),
            (
                CODEX_SETTINGS_WORKFLOW,
                CODEX_GUIDE.replace("config.toml`:\n\n```toml", "config.toml`:\nmore prose\n```toml"),
                "docs/codex-support.md has no",
            ),
        ):
            with self.subTest(problem=problem, workflow=workflow, guide=guide):
                problems = codex_settings_problems(workflow, guide)
                self.assertTrue(any(problem in found for found in problems), problems)


_PACKAGE_SCRIPT = "\n".join(
    [
        "          if command -v pwsh > /dev/null; then",
        '            echo "pwsh is provided by the runner image"',
        "          else",
        '            case "$(uname -m)" in',
        *(f"              {line}" for line in POWERSHELL_PACKAGE_LINES[:2]),
        "            esac",
        *(f"            {line}" for line in POWERSHELL_PACKAGE_LINES[2:]),
        "          fi",
    ]
)
POWERSHELL_PACKAGE_JOB = (
    "jobs:\n"
    "  deployable-macos:\n"
    "    runs-on: macos-latest\n"
    "    steps:\n"
    "      - name: Install the prerequisites\n"
    "        env:\n"
    "          POWERSHELL_VERSION: '7.6.6'\n"
    f"          POWERSHELL_MACOS_ARM64_SHA256: '{'a' * 64}'\n"
    f"          POWERSHELL_MACOS_X64_SHA256: '{'b' * 64}'\n"
    "        run: |\n"
    f"{_PACKAGE_SCRIPT}\n"
    "      - name: Deploy\n"
    "        run: python3 deploy.py --all\n"
)


class PowerShellPackageFixtures(unittest.TestCase):
    def test_the_macos_job_installs_powershell_only_from_the_pinned_package_after_checking_its_digest(self) -> None:
        self.assertEqual([], powershell_package_problems(POWERSHELL_PACKAGE_JOB))
        check = 'echo "$digest  $package" | shasum --algorithm 256 --check --strict'
        install = 'sudo installer -pkg "$package" -target /'
        swapped = POWERSHELL_PACKAGE_JOB.replace(check, "CHECK").replace(install, check).replace("CHECK", install)
        for drifted, problem in (
            (POWERSHELL_PACKAGE_JOB.replace("deployable-macos", "deployable-linux"), "has 0 steps named"),
            (
                POWERSHELL_PACKAGE_JOB.replace("      - name: Deploy\n", "      - name: Install the prerequisites\n"),
                "has 2 steps named",
            ),
            (POWERSHELL_PACKAGE_JOB.replace(install, "brew install --cask powershell"), "does not run 'sudo installer"),
            (POWERSHELL_PACKAGE_JOB.replace(check, "true"), "does not run 'echo \"$digest"),
            (swapped, "in that order"),
            (POWERSHELL_PACKAGE_JOB.replace("'7.6.6'", "latest"), "pins POWERSHELL_VERSION as 'latest'"),
            (
                POWERSHELL_PACKAGE_JOB.replace("          POWERSHELL_VERSION: '7.6.6'\n", ""),
                "pins POWERSHELL_VERSION as None",
            ),
            (POWERSHELL_PACKAGE_JOB.replace("a" * 64, "a" * 63), "pins POWERSHELL_MACOS_ARM64_SHA256"),
            (POWERSHELL_PACKAGE_JOB.replace("b" * 64, "B" * 64), "pins POWERSHELL_MACOS_X64_SHA256"),
            (
                POWERSHELL_PACKAGE_JOB.replace('digest="$POWERSHELL_MACOS_X64_SHA256"', 'digest=""'),
                "does not run 'x86_64)",
            ),
        ):
            with self.subTest(problem=problem):
                problems = powershell_package_problems(drifted)
                self.assertTrue(any(problem in found for found in problems), problems)


def _bash_job(job: str, runner: str, shell: str, install: str, check: str) -> str:
    homebrew = "        env:\n          HOMEBREW_NO_AUTO_UPDATE: '1'\n          HOMEBREW_NO_INSTALL_CLEANUP: '1'\n"
    return (
        f"  {job}:\n    runs-on: {runner}\n    defaults:\n      run:\n        shell: {shell}\n    steps:\n"
        "      - name: Install the prerequisites\n"
        + (homebrew if install else "")
        + f"        run: |\n          echo prerequisites\n{install}"
        "      - name: Verify the tools in a fresh shell\n        run: |\n          echo tools\n"
        f"      - name: Check the Bash the deployer finds\n        run: |\n{check}"
        "      - name: Deploy\n        run: python3 deploy.py --all\n"
    )


# The three deployable jobs, each checking the deployer's Bash at 5.2 in a step of its own, and the macOS job
# installing Homebrew's Bash ahead of /bin/bash, written here as literals.
MACOS_BASH_LINES = '          brew install bash\n          echo "$(brew --prefix bash)/bin" >> "$GITHUB_PATH"\n'
WINDOWS_BASH_CHECK = (
    "          python tools/deployable_report.py bash --at-least 5.2\n"
    "          if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }\n"
)
POSIX_BASH_CHECK = "          python3 tools/deployable_report.py bash --at-least 5.2\n"
BASH_JOBS = (
    "jobs:\n"
    + _bash_job("deployable", "windows-latest", "pwsh", "", WINDOWS_BASH_CHECK)
    + _bash_job("deployable-linux", "ubuntu-latest", "bash", "", POSIX_BASH_CHECK)
    + _bash_job("deployable-macos", "macos-latest", "bash", MACOS_BASH_LINES, POSIX_BASH_CHECK)
)
BASH_STEP = "      - name: Check the Bash the deployer finds\n"


def _macos(text: str, old: str, new: str) -> str:
    """BASH_JOBS with `old` replaced by `new` in the macOS job only."""
    macos = text.index("  deployable-macos:")
    return text[:macos] + text[macos:].replace(old, new)


class DeployableBashFixtures(unittest.TestCase):
    def test_each_job_checks_its_bash_in_one_exact_step_and_the_macos_job_installs_homebrews(self) -> None:
        self.assertEqual([], deployable_bash_problems(BASH_JOBS, (5, 2)))
        check = POSIX_BASH_CHECK
        for drifted, floor, problem in (
            # The job as it was before the fix: no Homebrew Bash, so /bin/bash 3.2 deploys.
            (BASH_JOBS.replace(MACOS_BASH_LINES, ""), (5, 2), "does not run ['brew install bash'"),
            (BASH_JOBS.replace("          brew install bash\n", ""), (5, 2), "does not run ['brew install bash'"),
            # The whole of Homebrew's bin ahead of the Python and Node.js the job set up.
            (BASH_JOBS.replace("--prefix bash)/bin", "--prefix)/bin"), (5, 2), "does not run ['brew install bash'"),
            (
                BASH_JOBS.replace("          HOMEBREW_NO_AUTO_UPDATE: '1'\n", ""),
                (5, 2),
                "does not set HOMEBREW_NO_AUTO_UPDATE: '1'",
            ),
            (
                BASH_JOBS.replace("HOMEBREW_NO_INSTALL_CLEANUP: '1'", "HOMEBREW_NO_INSTALL_CLEANUP: '0'"),
                (5, 2),
                "does not set HOMEBREW_NO_INSTALL_CLEANUP: '1'",
            ),
            (BASH_JOBS.replace("  deployable-linux:", "  other:"), (5, 2), "there is no deployable-linux job"),
            # No check, two, or one off its place.
            (_macos(BASH_JOBS, BASH_STEP, "      - name: Other\n"), (5, 2), "has 0 steps named"),
            (
                _macos(BASH_JOBS, "      - name: Deploy\n", BASH_STEP + "        run: echo\n      - name: Deploy\n"),
                (5, 2),
                "has 2 steps named",
            ),
            (
                _macos(BASH_JOBS, "Verify the tools in a fresh shell", "Verify something else"),
                (5, 2),
                "does not follow 'Verify the tools in a fresh shell'",
            ),
            # A script other than the check alone: another floor, a commented-out check, or a line before it, such
            # as one turning errexit off however it is spelled.
            (
                _macos(BASH_JOBS, "5.2", "3.2"),
                (5, 2),
                "runs ['python3 tools/deployable_report.py bash --at-least 3.2']",
            ),
            (BASH_JOBS, (5, 3), "not exactly ['python3 tools/deployable_report.py bash --at-least 5.3']"),
            (_macos(BASH_JOBS, check, "          # " + check.lstrip()), (5, 2), "not exactly"),
            (_macos(BASH_JOBS, check, check.rstrip() + " || true\n"), (5, 2), "not exactly"),
            (_macos(BASH_JOBS, check, "          set +e\n" + check), (5, 2), "runs ['set +e', 'python3"),
            (_macos(BASH_JOBS, check, "          set +eu\n" + check), (5, 2), "runs ['set +eu', 'python3"),
            (_macos(BASH_JOBS, check, "          set +u +e\n" + check), (5, 2), "runs ['set +u +e', 'python3"),
            (
                _macos(BASH_JOBS, check, "          set +o pipefail +o errexit\n" + check),
                (5, 2),
                "runs ['set +o pipefail +o errexit', 'python3",
            ),
            (_macos(BASH_JOBS, check, "          echo checking\n" + check), (5, 2), "runs ['echo checking', 'python3"),
            # The Windows check without the line that fails the step on its exit status.
            (
                BASH_JOBS.replace("          if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }\n", ""),
                (5, 2),
                "the deployable job's step 'Check the Bash the deployer finds' runs ['python tools/",
            ),
            # A shell started without -e, or another shell.
            (
                _macos(BASH_JOBS, BASH_STEP, BASH_STEP + "        shell: bash {0}\n"),
                (5, 2),
                "runs in 'bash {0}', not its job's 'bash'",
            ),
            (
                BASH_JOBS.replace(BASH_STEP, BASH_STEP + "        shell: cmd\n", 1),
                (5, 2),
                "the deployable job's step 'Check the Bash the deployer finds' runs in 'cmd', not its job's 'pwsh'",
            ),
            (
                _macos(BASH_JOBS, "        shell: bash\n    steps:", "        shell: sh\n    steps:"),
                (5, 2),
                "the deployable-macos job's default shell is 'sh', not 'bash'",
            ),
            # Any other key on the step, or continue-on-error on the job.
            (
                _macos(BASH_JOBS, BASH_STEP, BASH_STEP + "        continue-on-error: true\n"),
                (5, 2),
                "sets ['continue-on-error']",
            ),
            (_macos(BASH_JOBS, BASH_STEP, BASH_STEP + "        if: false\n"), (5, 2), "sets ['if']"),
            (
                BASH_JOBS.replace(BASH_STEP, BASH_STEP + "        if: ${{ github.event_name == 'schedule' }}\n", 1),
                (5, 2),
                "the deployable job's step 'Check the Bash the deployer finds' sets ['if']",
            ),
            (
                _macos(BASH_JOBS, BASH_STEP, BASH_STEP + "        env:\n          PATH: /bin\n"),
                (5, 2),
                "sets ['env']",
            ),
            (
                BASH_JOBS.replace(
                    "  deployable-linux:\n    runs-on: ubuntu-latest\n",
                    "  deployable-linux:\n    runs-on: ubuntu-latest\n    continue-on-error: true\n",
                ),
                (5, 2),
                "the deployable-linux job sets continue-on-error",
            ),
        ):
            with self.subTest(problem=problem):
                problems = deployable_bash_problems(drifted, floor)
                self.assertTrue(any(problem in found for found in problems), problems)

    def test_the_exact_step_passes_with_its_shell_named_as_its_jobs_default(self) -> None:
        named = _macos(BASH_JOBS, BASH_STEP, BASH_STEP + "        shell: bash\n")
        named = named.replace(BASH_STEP, BASH_STEP + "        shell: pwsh\n", 1)
        self.assertEqual([], deployable_bash_problems(named, (5, 2)))


VERIFY_STEP = "      - name: Verify the tools in a fresh shell\n        run: |\n          echo tools\n"
DEPLOY_STEP = "      - name: Deploy\n        run: python3 deploy.py --all\n"


def _before_deploy(text: str, step: str, *, windows: bool = False) -> str:
    """BASH_JOBS with `step` added before the deployment of the Windows job or, by default, the macOS job only."""
    if windows:
        return text.replace(DEPLOY_STEP, step + DEPLOY_STEP, 1)
    return _macos(text, DEPLOY_STEP, step + DEPLOY_STEP)


def _validation_job(job: str) -> str:
    return (
        f"  {job}:\n    steps:\n"
        "      - name: Verify validation tools\n        run: |\n          shellcheck --version\n"
        "      - name: Run repository validation\n        run: |\n          python -B tests/run_validation.py\n"
        "      - name: Validate with the latest ShellCheck\n        run: |\n"
        "          $env:PATH = \"$(Join-Path $env:ChocolateyInstall 'bin');$env:PATH\"\n"
    )


VALIDATION_JOBS_TEXT = "jobs:\n" + "".join(_validation_job(job) for job in ("suite", "linux", "macos"))


def test_a_validation_leg_that_changes_path_between_verifying_its_tools_and_running_validation_fails() -> None:
    # The scheduled run with the latest ShellCheck changes PATH after validation, for its own tool.
    assert validation_path_problems(VALIDATION_JOBS_TEXT) == []
    run = "      - name: Run repository validation\n"
    macos = VALIDATION_JOBS_TEXT.index("  macos:")
    homebrew = '      - run: echo "$(brew --prefix)/bin" >> "$GITHUB_PATH"\n'
    for drifted, problem in (
        (
            VALIDATION_JOBS_TEXT[:macos] + VALIDATION_JOBS_TEXT[macos:].replace(run, homebrew + run),
            "the macos job's step 'None' changes PATH",
        ),
        (
            VALIDATION_JOBS_TEXT.replace(run, run + "        env:\n          PATH: /bin\n", 1),
            "the suite job's step 'Run repository validation' sets PATH",
        ),
        (
            VALIDATION_JOBS_TEXT.replace(run, "      - uses: actions/setup-python@SHA # v1\n" + run, 1),
            "the suite job's step 'None' runs an action",
        ),
        (VALIDATION_JOBS_TEXT.replace(run, "      - name: Run\n", 1), "the suite job has 0 steps named"),
        # Validation run ahead of the step that verifies its tools.
        (
            VALIDATION_JOBS_TEXT.replace(
                "      - name: Verify validation tools\n        run: |\n          shellcheck --version\n", "", 1
            ).replace(
                "      - name: Validate with the latest ShellCheck\n",
                "      - name: Verify validation tools\n        run: |\n          shellcheck --version\n"
                "      - name: Validate with the latest ShellCheck\n",
                1,
            ),
            "the suite job's step 'Run repository validation' runs before 'Verify validation tools'",
        ),
    ):
        problems = validation_path_problems(drifted)
        assert any(problem in found for found in problems), problems


class DeployablePathFixtures(unittest.TestCase):
    def test_a_job_that_changes_path_after_its_verify_step_fails(self) -> None:
        self.assertEqual([], deployable_path_problems(BASH_JOBS))
        verify_writes = VERIFY_STEP + '          echo /opt/other/bin >> "$GITHUB_PATH"\n'
        broad = '          echo "$(brew --prefix)/bin" >> "$GITHUB_PATH"\n'
        for drifted, problem in (
            # The whole of Homebrew's bin ahead before the verify step, beside its Bash folder, which the verify step
            # cannot tell from the python3 the job set up; and on Linux, any folder but npm's.
            (
                BASH_JOBS.replace(MACOS_BASH_LINES, MACOS_BASH_LINES + broad),
                "the deployable-macos job puts another folder ahead on PATH",
            ),
            (
                BASH_JOBS.replace("          echo prerequisites\n", "          echo prerequisites\n" + broad, 2),
                "the deployable-linux job puts another folder ahead on PATH",
            ),
            # A step's own env, as the issue's reproduction gives it, in each case Windows reads alike.
            (
                _before_deploy(
                    BASH_JOBS, "      - name: Narrow\n        env:\n          PATH: /bin\n        run: echo\n"
                ),
                "the deployable-macos job's step 'Narrow' sets PATH",
            ),
            (
                _before_deploy(
                    BASH_JOBS,
                    "      - name: Narrow\n        env:\n          Path: C:\\x\n        run: echo\n",
                    windows=True,
                ),
                "the deployable job's step 'Narrow' sets Path",
            ),
            # A script that changes its own PATH, or the next steps', in Bash and in PowerShell.
            (
                _before_deploy(BASH_JOBS, "      - name: Narrow\n        run: |\n          export PATH=/bin:$PATH\n"),
                "changes PATH after the tools are verified: 'export PATH=/bin:$PATH'",
            ),
            (
                _macos(
                    BASH_JOBS, DEPLOY_STEP, "      - name: Deploy\n        run: PATH=/bin python3 deploy.py --all\n"
                ),
                "'PATH=/bin python3 deploy.py --all'",
            ),
            (
                _before_deploy(
                    BASH_JOBS, '      - name: Add\n        run: |\n          echo /opt/x >> "$GITHUB_PATH"\n'
                ),
                "'echo /opt/x >> \"$GITHUB_PATH\"'",
            ),
            (
                _before_deploy(
                    BASH_JOBS,
                    "      - name: Add\n        run: |\n          $env:Path = 'C:\\x;' + $env:Path\n",
                    windows=True,
                ),
                "the deployable job's step 'Add' changes PATH",
            ),
            (
                _before_deploy(
                    BASH_JOBS,
                    "      - name: Add\n        run: |\n          'PATH=C:\\x' | Add-Content -Path $env:GITHUB_ENV\n",
                    windows=True,
                ),
                "the deployable job's step 'Add' changes PATH",
            ),
            (
                _before_deploy(
                    BASH_JOBS,
                    "      - name: Add\n        run: |\n"
                    "          [Environment]::SetEnvironmentVariable('Path', 'C:\\x', 'Process')\n",
                    windows=True,
                ),
                "the deployable job's step 'Add' changes PATH",
            ),
            # The verify step handing the later steps a PATH it did not check.
            (
                _macos(BASH_JOBS, VERIFY_STEP, verify_writes),
                "the deployable-macos job's step 'Verify the tools in a fresh shell' changes PATH",
            ),
            # An action between the check and the deployer, which may write GITHUB_PATH.
            (
                _before_deploy(BASH_JOBS, "      - name: Set up\n        uses: actions/setup-python@SHA # v1\n"),
                "the deployable-macos job's step 'Set up' runs an action",
            ),
            (
                _macos(BASH_JOBS, "Verify the tools in a fresh shell", "Verify something else"),
                "the deployable-macos job has 0 steps named 'Verify the tools in a fresh shell'",
            ),
        ):
            with self.subTest(problem=problem):
                problems = deployable_path_problems(drifted)
                self.assertTrue(any(problem in found for found in problems), problems)

    def test_a_job_that_names_path_without_changing_it_passes(self) -> None:
        # The verify step's own message, PowerShell's -Path parameters, and an action after the last script.
        named = _macos(BASH_JOBS, VERIFY_STEP, VERIFY_STEP + '          echo "::error::git is not on PATH"\n')
        named = _before_deploy(
            named,
            "      - name: Record\n        run: |\n          Set-Content -Path (Join-Path $env:LOGS 'x') -Value 1\n"
            "          Add-Content -LiteralPath $env:RESULTS -Value 1\n",
            windows=True,
        )
        named = _macos(
            named, DEPLOY_STEP, DEPLOY_STEP + "      - name: Upload\n        uses: actions/upload-artifact@SHA # v1\n"
        )
        self.assertEqual([], deployable_path_problems(named))


class DeployableLinuxFixtures(unittest.TestCase):
    def test_the_linux_job_runs_the_windows_jobs_steps_but_the_windows_only_one(self) -> None:
        self.assertEqual([], deployable_posix_problems(DEPLOYABLE_JOBS))
        linux = DEPLOYABLE_JOBS.index("  deployable-linux:")
        for drifted, problem in (
            (DEPLOYABLE_JOBS.replace("  deployable-linux:\n", "  other:\n"), "there is no deployable-linux job"),
            (DEPLOYABLE_JOBS.replace("runs-on: ubuntu-latest", "runs-on: ubuntu-22.04"), "not ubuntu-latest"),
            (DEPLOYABLE_JOBS.replace("runs-on: windows-latest", "runs-on: windows-2022"), "not windows-latest"),
            (DEPLOYABLE_JOBS.replace("        shell: bash\n", "        shell: sh\n"), "do not run in bash"),
            (DEPLOYABLE_JOBS[:linux] + DEPLOYABLE_JOBS[linux:].replace("'1.0'", "'2.0'"), "env is not"),
            (
                DEPLOYABLE_JOBS[:linux] + DEPLOYABLE_JOBS[linux:].replace("fail-fast: false", "fail-fast: true"),
                "strategy is not",
            ),
            (DEPLOYABLE_JOBS[:linux] + DEPLOYABLE_JOBS[linux:].replace("45", "30"), "timeout-minutes is not"),
            (DEPLOYABLE_JOBS[:linux] + DEPLOYABLE_JOBS[linux:].replace("name: Deploy\n", "name: Ship\n"), "steps are"),
            (
                DEPLOYABLE_JOBS.replace(
                    "        run: python3 deploy.py --all\n",
                    "        run: python3 deploy.py --all\n      - name: Extra\n        run: echo\n",
                ),
                "steps are",
            ),
        ):
            with self.subTest(problem=problem):
                problems = deployable_posix_problems(drifted)
                self.assertTrue(any(problem in found for found in problems), problems)

    def test_the_macos_job_runs_the_windows_jobs_steps_on_its_own_runner(self) -> None:
        macos = DEPLOYABLE_JOBS.replace(
            "  deployable-linux:\n    runs-on: ubuntu-latest", "  deployable-macos:\n    runs-on: macos-latest"
        )
        self.assertEqual([], deployable_posix_problems(macos, "deployable-macos"))
        for drifted, problem in (
            (DEPLOYABLE_JOBS, "there is no deployable-macos job"),
            (macos.replace("runs-on: macos-latest", "runs-on: ubuntu-latest"), "not macos-latest"),
            (macos.replace("name: Deploy\n        run: python3", "name: Ship\n        run: python3"), "steps are"),
        ):
            with self.subTest(problem=problem):
                problems = deployable_posix_problems(drifted, "deployable-macos")
                self.assertTrue(any(problem in found for found in problems), problems)

    def test_each_job_that_does_not_turn_copilots_auto_update_off_fails(self) -> None:
        linux_part = DEPLOYABLE_JOBS[DEPLOYABLE_JOBS.index("  deployable-linux:") :]
        three = DEPLOYABLE_JOBS + linux_part.replace("deployable-linux", "deployable-macos").replace(
            "ubuntu-latest", "macos-latest"
        )
        pinned = three.replace("    env:\n", "    env:\n      COPILOT_AUTO_UPDATE: 'false'\n")
        self.assertEqual([], copilot_auto_update_problems(pinned))
        linux, macos = pinned.index("  deployable-linux:"), pinned.index("  deployable-macos:")
        for drifted, jobs in (
            (three, ["deployable", "deployable-linux", "deployable-macos"]),
            (pinned[:linux] + pinned[linux:macos].replace("'false'", "'true'") + pinned[macos:], ["deployable-linux"]),
            (pinned[:macos] + pinned[macos:].replace("'false'", "'true'"), ["deployable-macos"]),
            (pinned.replace("      COPILOT_AUTO_UPDATE: 'false'\n", "", 1), ["deployable"]),
        ):
            with self.subTest(jobs=jobs):
                self.assertEqual(
                    [f"the {job} job's env does not set COPILOT_AUTO_UPDATE: 'false'" for job in jobs],
                    copilot_auto_update_problems(drifted),
                )

    def test_a_deployable_job_removed_or_renamed_fails_the_copilot_check(self) -> None:
        linux_part = DEPLOYABLE_JOBS[DEPLOYABLE_JOBS.index("  deployable-linux:") :]
        pinned = (
            DEPLOYABLE_JOBS
            + linux_part.replace("deployable-linux", "deployable-macos").replace("ubuntu-latest", "macos-latest")
        ).replace("    env:\n", "    env:\n      COPILOT_AUTO_UPDATE: 'false'\n")
        macos = pinned.index("  deployable-macos:")
        for drifted, job in (
            (pinned[:macos], "deployable-macos"),
            (pinned.replace("  deployable-linux:", "  deployable-ubuntu:"), "deployable-linux"),
            (pinned.replace("  deployable:\n", "  windows:\n"), "deployable"),
        ):
            with self.subTest(job=job):
                self.assertEqual([f"there is no {job} job"], copilot_auto_update_problems(drifted))


CONFIGURE_JOBS = (
    "jobs:\n"
    "  deployable:\n    runs-on: windows-latest\n    steps:\n"
    "      - name: Configure\n        run: |\n"
    "          $repositories = Join-Path $env:USERPROFILE 'GitHub'\n"
    "          $repositories, '', '' | python deploy.py configure 2>&1 | Tee-Object -FilePath configure.log\n"
    "  deployable-linux:\n    runs-on: ubuntu-latest\n    steps:\n"
    "      - name: Configure\n        run: |\n"
    '          repositories="$HOME/GitHub"\n'
    "          printf '%s\\n' \"$repositories\" '' \"\" | python3 deploy.py configure 2>&1 | tee configure.log\n"
    "  deployable-macos:\n    runs-on: macos-latest\n    steps:\n"
    "      - name: Configure\n        run: |\n"
    '          repositories="$HOME/GitHub"\n'
    "          printf '%s\\n' \"$repositories\" '' '' | python3 deploy.py configure 2>&1 | tee configure.log\n"
)
CONFIGURE_PROMPTS = ("REPOS_ROOT", "UPDATE_CHANNEL", "EXTRA")
CONFIGURE_DEFAULTS = ("UPDATE_CHANNEL", "EXTRA")


class ConfigureAnswerFixtures(unittest.TestCase):
    def test_each_job_answers_every_prompt_with_an_empty_line_only_for_a_default(self) -> None:
        self.assertEqual([], configure_answer_problems(CONFIGURE_JOBS, CONFIGURE_PROMPTS, CONFIGURE_DEFAULTS))
        for prompts, defaults, problem in (
            (
                (*CONFIGURE_PROMPTS, "NEW"),
                (*CONFIGURE_DEFAULTS, "NEW"),
                "pipes 3 answers, but configure asks for 4: REPOS_ROOT, UPDATE_CHANNEL, EXTRA, NEW",
            ),
            (
                CONFIGURE_PROMPTS[:2],
                CONFIGURE_DEFAULTS,
                "pipes 3 answers, but configure asks for 2: REPOS_ROOT, UPDATE_CHANNEL",
            ),
            (CONFIGURE_PROMPTS, ("UPDATE_CHANNEL",), "answers EXTRA with an empty line, but EXTRA has no default"),
        ):
            with self.subTest(problem=problem):
                self.assertEqual(
                    [
                        f"{job}: the 'Configure' step {problem}"
                        for job in ("deployable", "deployable-linux", "deployable-macos")
                    ],
                    configure_answer_problems(CONFIGURE_JOBS, prompts, defaults),
                )

    def test_a_step_that_pipes_no_answers_in_its_jobs_form_fails(self) -> None:
        linux = CONFIGURE_JOBS.index("  deployable-linux:")
        missing = "deployable-linux: expected one 'Configure' step whose one line pipes answers into configure"
        for drifted, problems in (
            (
                CONFIGURE_JOBS.replace("$repositories, '', ''", "''"),
                [
                    "deployable: the 'Configure' step pipes 1 answers, but configure asks for 3: "
                    "REPOS_ROOT, UPDATE_CHANNEL, EXTRA",
                    "deployable: the first answer, to REPOS_ROOT, must be $repositories",
                ],
            ),
            # Each shell takes a single-quoted '$repositories' as that text, and Bash splits an unquoted one into words.
            (
                CONFIGURE_JOBS.replace("$repositories, ''", "'$repositories', ''"),
                ["deployable: the first answer, to REPOS_ROOT, must be $repositories"],
            ),
            (
                CONFIGURE_JOBS[:linux] + CONFIGURE_JOBS[linux:].replace('"$repositories"', "'$repositories'", 1),
                ['deployable-linux: the first answer, to REPOS_ROOT, must be "$repositories"'],
            ),
            (
                CONFIGURE_JOBS[:linux] + CONFIGURE_JOBS[linux:].replace('"$repositories"', "$repositories", 1),
                ['deployable-linux: the first answer, to REPOS_ROOT, must be "$repositories"'],
            ),
            # Bash refuses an answer whose quote never closes, and one may run a command of its own.
            (
                CONFIGURE_JOBS[:linux] + CONFIGURE_JOBS[linux:].replace('"$repositories"', '"$repositories', 1),
                [missing],
            ),
            (
                CONFIGURE_JOBS[:linux] + CONFIGURE_JOBS[linux:].replace('"$repositories"', '"$(pwd)"', 1),
                [missing],
            ),
            (CONFIGURE_JOBS[:linux] + CONFIGURE_JOBS[linux:].replace("name: Configure", "name: Setup", 1), [missing]),
            (CONFIGURE_JOBS[:linux] + CONFIGURE_JOBS[linux:].replace("printf '%s\\n' ", "echo ", 1), [missing]),
            (
                CONFIGURE_JOBS.replace("  deployable-macos:", "  other:"),
                ["deployable-macos: expected one 'Configure' step whose one line pipes answers into configure"],
            ),
        ):
            with self.subTest(problems=problems):
                self.assertEqual(problems, configure_answer_problems(drifted, CONFIGURE_PROMPTS, CONFIGURE_DEFAULTS))


COMMAND_LINE_JOBS = (
    "jobs:\n"
    "  command-lines:\n    runs-on: windows-latest\n    env:\n      COPILOT_AUTO_UPDATE: 'false'\n    steps:\n"
    "      - name: Install\n        run: |\n"
    "          npm install --global '@anthropic-ai/claude-code@latest' "
    "'@openai/codex@latest' '@github/copilot@latest'\n"
    "      - name: Check\n        run: |\n"
    "          python tools/runtime_command_lines.py --summary $env:GITHUB_STEP_SUMMARY\n"
    "  command-lines-linux:\n    runs-on: ubuntu-latest\n    env:\n      COPILOT_AUTO_UPDATE: 'false'\n    steps:\n"
    "      - name: Install\n        run: |\n"
    "          npm install --global '@anthropic-ai/claude-code@latest' "
    "'@openai/codex@latest' '@github/copilot@latest'\n"
    "      - name: Check\n        run: |\n"
    '          python3 tools/runtime_command_lines.py --summary "$GITHUB_STEP_SUMMARY"\n'
)


class CommandLineJobFixtures(unittest.TestCase):
    def test_each_departure_from_the_command_line_check_fails(self) -> None:
        self.assertEqual([], command_line_job_problems(COMMAND_LINE_JOBS))
        linux = COMMAND_LINE_JOBS.index("  command-lines-linux:")
        windows, rest = COMMAND_LINE_JOBS[:linux], COMMAND_LINE_JOBS[linux:]
        must = (
            "the command-lines job must run \"npm install --global '@anthropic-ai/claude-code@latest' "
            "'@openai/codex@latest' '@github/copilot@latest'\" once and then "
            "'python tools/runtime_command_lines.py --summary $env:GITHUB_STEP_SUMMARY' once"
        )
        for drifted, problem in (
            (
                windows.replace("windows-latest", "windows-2022") + rest,
                "the command-lines job runs on windows-2022, not windows-latest",
            ),
            (
                windows + rest.replace("'false'", "'true'"),
                "the command-lines-linux job's env does not set COPILOT_AUTO_UPDATE: 'false'",
            ),
            (windows.replace("@openai/codex@latest", "@openai/codex@0.163.0") + rest, must),
            (windows.replace(" --summary $env:GITHUB_STEP_SUMMARY", "") + rest, must),
            (windows, "the jobs are ['command-lines'], not ['command-lines', 'command-lines-linux']"),
        ):
            with self.subTest(problem=problem):
                self.assertIn(problem, command_line_job_problems(drifted))


def _runtime_job(name: str, install: str, pins: str) -> str:
    """One deployable job as `deployable_runtime_problems` reads it: its versions, its install step, and its pins."""
    return (
        f"  {name}:\n    env:\n"
        "      CLAUDE_VERSION: ${{ matrix.runtimes == 'latest' && 'latest' || inputs.claude-version || '1.2.3' }}\n"
        "      CODEX_VERSION: ${{ matrix.runtimes == 'latest' && 'latest' || inputs.codex-version || '0.4.0' }}\n"
        "      COPILOT_VERSION: ${{ matrix.runtimes == 'latest' && 'latest' || inputs.copilot-version || '1.0.9' }}\n"
        f"    steps:\n      - name: Install\n        run: |\n          {install}\n"
        f"      - name: Verify the tools in a fresh shell\n        run: |\n          {pins}\n"
    )


POSIX_INSTALL = (
    'npm install --global "@anthropic-ai/claude-code@$CLAUDE_VERSION" "@openai/codex@$CODEX_VERSION" '
    '"@github/copilot@$COPILOT_VERSION"'
)
POSIX_PINS = 'for pin in "claude $CLAUDE_VERSION" "codex $CODEX_VERSION" "copilot $COPILOT_VERSION"; do'
RUNTIME_JOBS = (
    "on:\n  workflow_dispatch:\n    inputs:\n"
    "      claude-version:\n        default: '1.2.3'\n"
    "      codex-version:\n        default: '0.4.0'\n"
    "      copilot-version:\n        default: '1.0.9'\n"
    "jobs:\n"
    + _runtime_job(
        "deployable",
        POSIX_INSTALL.replace("$", "$env:"),
        "foreach ($pin in @(@('claude', $env:CLAUDE_VERSION), @('codex', $env:CODEX_VERSION), "
        "@('copilot', $env:COPILOT_VERSION))) {",
    )
    + _runtime_job("deployable-linux", POSIX_INSTALL, POSIX_PINS)
    + _runtime_job("deployable-macos", POSIX_INSTALL, POSIX_PINS)
)
RUNTIME_ROWS = (
    "| Claude Code | 1.2.4 | 1.2.3 | `/<skill>` |\n"
    "| Codex CLI | 0.4.0 | 0.4.0 | `$<skill>` |\n"
    "| GitHub Copilot CLI | 1.0.9 | 1.0.9 | `/<skill>` |\n"
)


class DeployableRuntimeFixtures(unittest.TestCase):
    def test_a_workflow_that_installs_and_pins_each_runtime_the_readme_lists_passes(self) -> None:
        self.assertEqual([], deployable_runtime_problems(RUNTIME_JOBS, RUNTIME_ROWS))

    def test_a_runtime_missing_from_one_place_fails_there(self) -> None:
        for workflow, readme, problem in (
            (
                RUNTIME_JOBS,
                RUNTIME_ROWS.replace("| Codex CLI | 0.4.0 | 0.4.0 |", "| Codex CLI | 0.4.0 | none |"),
                "the README's supported-runtimes table gives no fresh-runner version of Codex CLI",
            ),
            (
                RUNTIME_JOBS.replace("      codex-version:\n        default: '0.4.0'\n", ""),
                RUNTIME_ROWS,
                "the codex-version input's default is None, not the README's fresh-runner version 0.4.0",
            ),
            (
                RUNTIME_JOBS.replace("default: '1.0.9'", "default: '1.0.8'"),
                RUNTIME_ROWS,
                "the copilot-version input's default is '1.0.8', not the README's fresh-runner version 1.0.9",
            ),
            (
                # The macOS job's fallback, the last one, is stale.
                "'0.4.1' }}".join(RUNTIME_JOBS.rsplit("'0.4.0' }}", 1)),
                RUNTIME_ROWS,
                "the deployable-macos job's CODEX_VERSION must be \"${{ matrix.runtimes == 'latest' && 'latest' || "
                "inputs.codex-version || '0.4.0' }}\"",
            ),
            (
                RUNTIME_JOBS.replace(' "@openai/codex@$env:CODEX_VERSION"', ""),
                RUNTIME_ROWS,
                'the deployable job must run \'npm install --global "@anthropic-ai/claude-code@$env:CLAUDE_VERSION" '
                '"@openai/codex@$env:CODEX_VERSION" "@github/copilot@$env:COPILOT_VERSION"\' once and then '
                "\"foreach ($pin in @(@('claude', $env:CLAUDE_VERSION), @('codex', $env:CODEX_VERSION), "
                "@('copilot', $env:COPILOT_VERSION))) {\" once",
            ),
            (
                RUNTIME_JOBS.replace(' "copilot $COPILOT_VERSION"; do', "; do", 1),
                RUNTIME_ROWS,
                f"the deployable-linux job must run {POSIX_INSTALL!r} once and then {POSIX_PINS!r} once",
            ),
            (RUNTIME_JOBS.replace("  deployable-linux:", "  other:"), RUNTIME_ROWS, "there is no deployable-linux job"),
        ):
            with self.subTest(problem=problem):
                self.assertEqual([problem], deployable_runtime_problems(workflow, readme))


CHANGELOG_JOB = (
    "jobs:\n"
    "  changelogs:\n    runs-on: ubuntu-latest\n    steps:\n"
    "      - name: Watch\n        run: |\n"
    '          python3 tools/runtime_changelogs.py --summary "$GITHUB_STEP_SUMMARY"\n'
)


class ChangelogJobFixtures(unittest.TestCase):
    def test_each_departure_from_the_watch_fails(self) -> None:
        self.assertEqual([], changelog_job_problems(CHANGELOG_JOB))
        watch = 'python3 tools/runtime_changelogs.py --summary "$GITHUB_STEP_SUMMARY"'
        must = f"the changelogs job must run {watch!r} once, as the last line of its step"
        run = "        run: |\n"
        for drifted, problem in (
            (CHANGELOG_JOB.replace("ubuntu-latest", "windows-latest"), "the changelogs job runs on windows-latest"),
            (CHANGELOG_JOB.replace(' --summary "$GITHUB_STEP_SUMMARY"', ""), must),
            (CHANGELOG_JOB.replace(watch, watch + "\n          true"), must),
            (CHANGELOG_JOB + f"          {watch}\n", must),
            (CHANGELOG_JOB.replace(run, run + "          npm install --global x\n"), "installs a runtime"),
            (
                CHANGELOG_JOB.replace("    steps:\n", "    continue-on-error: true\n    steps:\n"),
                "goes on after an error",
            ),
            (CHANGELOG_JOB.replace("  changelogs:", "  watch:"), "the jobs are ['watch'], not ['changelogs']"),
        ):
            with self.subTest(problem=problem):
                self.assertTrue(any(problem in found for found in changelog_job_problems(drifted)), drifted)


SETUP_STEP = "    steps:\n      - uses: actions/setup-python@x\n        with:\n          python-version: {}\n"
MATRIX_JOB = "jobs:\n  suite:\n    strategy:\n      matrix:\n        python-version: {}\n" + SETUP_STEP.format(
    "${{ matrix.python-version }}"
)
OFF_SCHEDULE = SCHEDULED_LATEST.replace("|| fromJSON('[\"3.14\"]')", "|| fromJSON('[\"3.12\"]')")


@pytest.mark.parametrize(
    "workflow",
    [
        pytest.param("jobs:\n  one:\n" + SETUP_STEP.format("'3.14'"), id="the floor"),
        pytest.param(MATRIX_JOB.replace("{}", "['3.14', '3.x']"), id="the floor beside the latest release"),
        pytest.param(MATRIX_JOB.replace("{}", SCHEDULED_LATEST), id="the latest release on the schedule alone"),
        pytest.param("jobs:\n  one:\n    steps:\n      - run: echo done\n", id="no Python at all"),
    ],
)
def test_a_workflow_that_sets_up_the_floor_passes(workflow: str) -> None:
    assert workflow_python_problems(workflow, (3, 14, 0)) == []


@pytest.mark.parametrize(
    ("workflow", "problems"),
    [
        pytest.param(
            "jobs:\n  one:\n" + SETUP_STEP.format("'3.12'"),
            ["jobs.one.steps[0].with.python-version is '3.12', not the floor 3.14"],
            id="an older version",
        ),
        pytest.param(
            "jobs:\n  one:\n" + SETUP_STEP.format("'3.x'"),
            ["jobs.one.steps[0].with.python-version is '3.x', not the floor 3.14"],
            id="the latest release alone",
        ),
        pytest.param(
            "jobs:\n  one:\n    steps:\n      - uses: actions/setup-python@x\n",
            ["the one job sets up Python without naming its version"],
            id="no version",
        ),
        pytest.param(
            MATRIX_JOB.replace("{}", "['3.13', '3.x']"),
            [
                "the suite job's matrix never names the floor 3.14",
                "jobs.suite.strategy.matrix.python-version[0] is '3.13', not the floor 3.14",
            ],
            id="a matrix below the floor",
        ),
        pytest.param(
            MATRIX_JOB.replace("{}", "['3.x']"),
            ["the suite job's matrix never names the floor 3.14"],
            id="a matrix without the floor",
        ),
        pytest.param(
            MATRIX_JOB.replace("{}", OFF_SCHEDULE),
            [
                "the suite job's matrix never names the floor 3.14",
                f"jobs.suite.strategy.matrix.python-version is {OFF_SCHEDULE!r}, not the floor 3.14",
            ],
            id="another version off the schedule",
        ),
        # Each value setup-python takes that holds no minor version, which a search for one passes over.
        pytest.param(
            "jobs:\n  one:\n" + SETUP_STEP.format("'3'"),
            ["jobs.one.steps[0].with.python-version is '3', not the floor 3.14"],
            id="a major version alone",
        ),
        pytest.param(
            "env:\n  PYTHON: '3.12'\njobs:\n  one:\n" + SETUP_STEP.format("${{ env.PYTHON }}"),
            ["jobs.one.steps[0].with.python-version is '${{ env.PYTHON }}', not the floor 3.14"],
            id="a version an env holds",
        ),
        pytest.param(
            MATRIX_JOB.replace("python-version: {}", "python: ['3.12']").replace(
                "${{ matrix.python-version }}", "${{ matrix.python }}"
            ),
            ["jobs.suite.steps[0].with.python-version is '${{ matrix.python }}', not the floor 3.14"],
            id="a version another matrix key holds",
        ),
        pytest.param(
            MATRIX_JOB.replace("python-version: {}", "shard: ['1/2']"),
            ["the suite job sets up the Python of a matrix that names none"],
            id="a matrix without a Python",
        ),
        pytest.param(
            "jobs:\n  one:\n" + SETUP_STEP.format("''"),
            ["jobs.one.steps[0].with.python-version is '', not the floor 3.14"],
            id="an empty version",
        ),
        pytest.param(
            "jobs:\n  one:\n" + SETUP_STEP.format(""),
            ["the one job sets up Python without naming its version"],
            id="a version left out",
        ),
        pytest.param(
            MATRIX_JOB.replace("{}", "['3.14']\n        include:\n          - python-version: '3.12'"),
            ["jobs.suite.strategy.matrix.include[0].python-version is '3.12', not the floor 3.14"],
            id="another version a matrix includes",
        ),
        # A workflow that shows no job was not read as one, so it is never a pass.
        pytest.param("on: push\n", ["the workflow holds no job, so no Python was read"], id="no jobs"),
        pytest.param("on: push\njobs:\n", ["the workflow holds no job, so no Python was read"], id="empty jobs"),
    ],
)
def test_a_workflow_that_sets_up_another_python_fails(workflow: str, problems: list[str]) -> None:
    assert workflow_python_problems(workflow, (3, 14, 0)) == problems


DIAGNOSTICS_JOB = (
    "jobs:\n"
    "  diagnostics:\n    runs-on: ubuntu-latest\n"
    "    strategy:\n      matrix:\n        python-version: ['3.14', '3.x']\n    steps:\n"
    "      - name: Set up Python\n        uses: actions/setup-python@x\n"
    "        with:\n          python-version: ${{ matrix.python-version }}\n"
    "      - name: Install\n        run: python -m pip install -r requirements/requirements-dev.txt\n"
    "      - name: Run\n        env:\n          PYTHONDEVMODE: '1'\n          PYTHONWARNINGS: error\n"
    '        run: python -B tools/python_diagnostics.py --summary "$GITHUB_STEP_SUMMARY"\n'
)


class DiagnosticsJobFixtures(unittest.TestCase):
    def test_each_departure_from_the_diagnostic_run_fails(self) -> None:
        self.assertEqual([], diagnostics_job_problems(DIAGNOSTICS_JOB))
        command = 'python -B tools/python_diagnostics.py --summary "$GITHUB_STEP_SUMMARY"'
        alone = f"the diagnostics job must run {command!r} once, alone in its step"
        settings = f"the step that runs {command!r} must set exactly"
        shared = "an env other than the run's own step sets ['PYTHONDEVMODE', 'PYTHONWARNINGS']"
        setup = (
            "      - name: Set up Python\n        uses: actions/setup-python@x\n"
            "        with:\n          python-version: ${{ matrix.python-version }}\n"
        )
        self.assertIn(setup, DIAGNOSTICS_JOB)
        for drifted, problem in (
            (DIAGNOSTICS_JOB.replace("ubuntu-latest", "windows-latest"), "the diagnostics job runs on windows-latest"),
            (DIAGNOSTICS_JOB.replace("['3.14', '3.x']", "['3.x']"), "the diagnostics job runs Python ['3.x']"),
            (DIAGNOSTICS_JOB.replace(' --summary "$GITHUB_STEP_SUMMARY"', ""), alone),
            (DIAGNOSTICS_JOB.replace(f"run: {command}", f"run: |\n          true\n          {command}"), alone),
            (DIAGNOSTICS_JOB + f"      - name: Again\n        run: {command}\n", alone),
            (DIAGNOSTICS_JOB.replace("PYTHONWARNINGS: error", "PYTHONWARNINGS: default"), settings),
            (DIAGNOSTICS_JOB.replace("          PYTHONDEVMODE: '1'\n", ""), settings),
            (
                DIAGNOSTICS_JOB.replace("PYTHONWARNINGS: error\n", "PYTHONWARNINGS: error\n          PYTHONPATH: x\n"),
                settings,
            ),
            (DIAGNOSTICS_JOB.replace("    steps:\n", "    env:\n      PYTHONDEVMODE: '1'\n    steps:\n"), shared),
            ("env:\n  PYTHONWARNINGS: error\n" + DIAGNOSTICS_JOB, shared),
            (
                DIAGNOSTICS_JOB.replace(
                    "        run: python -m pip",
                    "        env:\n          PYTHONWARNINGS: error\n        run: python -m pip",
                ),
                shared,
            ),
            (
                DIAGNOSTICS_JOB.replace("    steps:\n", "    continue-on-error: true\n    steps:\n"),
                "goes on after an error",
            ),
            (
                DIAGNOSTICS_JOB.replace("      - name: Run\n", "      - name: Run\n        continue-on-error: true\n"),
                "goes on after an error",
            ),
            (DIAGNOSTICS_JOB.replace("${{ matrix.python-version }}", "'3.14'"), "must set up Python once"),
            (DIAGNOSTICS_JOB.replace("        uses: actions/setup-python@x\n", "        run: true\n"), "must set up"),
            (
                DIAGNOSTICS_JOB.replace(
                    "      - name: Install\n",
                    "      - uses: actions/setup-python@x\n        with:\n          python-version: '3.x'\n"
                    "      - name: Install\n",
                ),
                "must set up Python once",
            ),
            (DIAGNOSTICS_JOB.replace(setup, "") + setup, "sets up Python after it runs"),
            (DIAGNOSTICS_JOB.replace("  diagnostics:", "  run:"), "the jobs are ['run'], not ['diagnostics']"),
        ):
            with self.subTest(problem=problem, drifted=drifted):
                self.assertTrue(any(problem in found for found in diagnostics_job_problems(drifted)), drifted)


# A validate.yml whose legs leave the pull request's title and body to their own workflow, as validate_text_problems
# holds it: no `edited` event, each leg's validation step whole, and no step reading the text.
LEG_STEP = (
    "      - name: Run repository validation\n        shell: pwsh\n        run: |\n"
    "          # A comment is no line of the script.\n"
    "          $arguments = @('-B', 'tests/run_validation.py', '-v', '--shard', $env:SHARD)\n"
    "          if ($env:GITHUB_EVENT_NAME -ne 'pull_request') { $arguments += '--full' }\n"
    "          else { $arguments += '--no-pr-checks' }\n"
    "          python @arguments\n"
    "          if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }\n"
)
VALIDATE_TEXT = (
    "on:\n  pull_request:\n    types: [opened, synchronize, reopened]\n  push:\n    branches: [main]\n\njobs:\n"
    + "".join(f"  {job}:\n    runs-on: x\n    steps:\n{LEG_STEP}" for job in ("suite", "linux", "macos"))
    + '  validate:\n    runs-on: x\n    steps:\n      - run: test "$WINDOWS" = success\n'
)


class ValidateTextFixtures(unittest.TestCase):
    def test_validation_that_reads_or_reruns_on_the_text_fails(self) -> None:
        self.assertEqual([], validate_text_problems(VALIDATE_TEXT))
        whole = "does not run LEG_VALIDATION_LINES whole"
        for drifted, problem in (
            (
                VALIDATE_TEXT.replace("reopened]", "reopened, edited]"),
                "validation runs on pull request events ['opened', 'synchronize', 'reopened', 'edited']",
            ),
            (VALIDATE_TEXT.replace("          else { $arguments += '--no-pr-checks' }\n", "", 1), "the suite job's"),
            (
                VALIDATE_TEXT.replace(
                    "          else { $arguments += '--no-pr-checks' }\n",
                    "          else { $arguments += @('--pr-title', $titleFile) }\n",
                ),
                "reads the pull request's text, '--pr-title'",
            ),
            (
                VALIDATE_TEXT.replace(
                    "          python @arguments\n",
                    "          python @arguments\n          python -B tests/run_validation.py --full\n",
                ),
                whole,
            ),
            (
                VALIDATE_TEXT.replace(
                    "      - run: test",
                    '      - run: jq -r .pull_request.body "$GITHUB_EVENT_PATH"\n      - run: test',
                ),
                "the validate job's step None reads the pull request's text, 'pull_request.body'",
            ),
        ):
            with self.subTest(problem=problem, drifted=drifted):
                self.assertTrue(any(problem in found for found in validate_text_problems(drifted)), drifted)
        moved = VALIDATE_TEXT.replace("Run repository validation", "Validate", 1)
        self.assertEqual(
            ["the suite job's step 'Run repository validation' does not run LEG_VALIDATION_LINES whole"],
            validate_text_problems(moved),
        )

    def test_text_passed_through_a_steps_env_or_with_or_a_jobs_env_fails(self) -> None:
        validate = "  validate:\n    runs-on: x\n    steps:\n"
        through_env = "      - name: Pass\n        env:\n          ARGS: --pr-body\n"
        through_with = "      - name: Pass\n        uses: x@y\n        with:\n          args: --pr-title\n"
        job_env = "  validate:\n    runs-on: x\n    env:\n      TEXT: pull_request.title\n    steps:\n"
        for drifted, problem in (
            (
                VALIDATE_TEXT.replace(validate, validate + through_env),
                "the validate job's step 'Pass' reads the pull request's text, '--pr-body'",
            ),
            (
                VALIDATE_TEXT.replace(validate, validate + through_with),
                "the validate job's step 'Pass' reads the pull request's text, '--pr-title'",
            ),
            (
                VALIDATE_TEXT.replace(validate, job_env),
                "the validate job's env reads the pull request's text, 'pull_request.title'",
            ),
            (
                VALIDATE_TEXT.replace("jobs:\n", "env:\n  TEXT: pull_request.body\n\njobs:\n", 1),
                "the workflow's env reads the pull request's text, 'pull_request.body'",
            ),
        ):
            with self.subTest(problem=problem):
                self.assertIn(problem, validate_text_problems(drifted))

    def test_a_comment_that_names_the_text_options_is_not_a_read(self) -> None:
        comment = "          # The legs never pass --pr-title or --pr-body.\n"
        commented = VALIDATE_TEXT.replace(
            '      - run: test "$WINDOWS" = success\n',
            f'      - run: |\n{comment}          test "$WINDOWS" = success\n',
        )
        self.assertEqual([], validate_text_problems(commented))

    def test_an_empty_workflow_is_refused_never_passed(self) -> None:
        problems = validate_text_problems("")
        self.assertIn(f"validation runs on pull request events None, not {VALIDATE_PULL_REQUEST_TRIGGERS}", problems)
        for job in ("suite", "linux", "macos"):
            with self.subTest(job=job):
                whole = f"the {job} job's step 'Run repository validation' does not run LEG_VALIDATION_LINES whole"
                self.assertIn(whole, problems)


# The title-and-body workflow as text_workflow_problems holds it, every action pin a placeholder.
TEXT_WORKFLOW_FIXTURE = (
    "name: Pull request title and body\n\non:\n  pull_request:\n    types: [opened, synchronize, reopened, edited]\n\n"
    "permissions:\n  contents: read\n\nconcurrency:\n  group: ${{ github.workflow }}-${{ github.ref }}\n"
    "  cancel-in-progress: true\n\njobs:\n  base:\n    name: Pull request base\n"
    "    runs-on: ubuntu-latest\n    timeout-minutes: 5\n    permissions:\n      contents: read\n      issues: read\n"
    "      actions: read\n    steps:\n"
    "      - name: Check out source\n        uses: actions/checkout@x\n        with:\n"
    "          persist-credentials: false\n"
    "      - name: Set up Python\n        uses: actions/setup-python@x\n        with:\n"
    "          python-version: '3.14'\n"
    "      - name: Ask whether the base changed since Validation started\n        env:\n"
    "          GH_TOKEN: ${{ github.token }}\n        run: python -B tests/pull_request_base.py\n\n"
    "  title-and-body:\n    name: Pull request title and body\n    needs: base\n    if: ${{ !cancelled() }}\n"
    "    runs-on: ubuntu-latest\n    timeout-minutes: 10\n    permissions:\n      contents: read\n    steps:\n"
    "      - name: Require the base check to pass\n        env:\n          BASE: ${{ needs.base.result }}\n"
    "        run: |\n"
    '          if [ "$BASE" != success ]; then\n'
    '            echo "::error::The base check did not pass: $BASE."\n'
    '            echo "======================================================================"\n'
    '            echo "FAILED Pull request base"\n'
    "            exit 1\n"
    "          fi\n"
    "      - name: Check out source\n        uses: actions/checkout@x\n        with:\n"
    "          persist-credentials: false\n          fetch-depth: 0\n"
    "      - name: Set up Python\n        uses: actions/setup-python@x\n        with:\n"
    "          python-version: '3.14'\n"
    "      - name: Check the title and the body\n        run: |\n"
    '          if jq -e \'.action == "edited" and .changes.base != null\' "$GITHUB_EVENT_PATH" > /dev/null; then\n'
    '            echo "::error::The base changed, which reruns no Validation: push, or close and reopen the pull '
    'request."\n'
    '            echo "======================================================================"\n'
    '            echo "FAILED Pull request base"\n'
    "            exit 1\n"
    "          fi\n"
    '          jq -j \'.pull_request.title // ""\' "$GITHUB_EVENT_PATH" > "$RUNNER_TEMP/pull-request-title.txt"\n'
    '          jq -j \'.pull_request.body // ""\' "$GITHUB_EVENT_PATH" > "$RUNNER_TEMP/pull-request-body.md"\n'
    '          python -B tests/run_validation.py -v --pr-title "$RUNNER_TEMP/pull-request-title.txt" --pr-body '
    '"$RUNNER_TEMP/pull-request-body.md"\n'
)


class TextWorkflowFixtures(unittest.TestCase):
    def test_an_empty_workflow_is_refused_never_passed(self) -> None:
        problems = text_workflow_problems("")
        self.assertIn("the workflow's name is not 'Pull request title and body'", problems)
        self.assertTrue(any(problem.startswith("the check runs on pull request events None") for problem in problems))
        self.assertTrue(any(problem.startswith("the workflow's jobs are []") for problem in problems), problems)

    def test_the_check_is_named_as_branch_protection_requires_it(self) -> None:
        # Pinned against the literal, not the constant: the job's name is the context branch protection requires.
        self.assertIn("    name: Pull request title and body\n", TEXT_WORKFLOW_FIXTURE)
        self.assertEqual("pull-request-text.yml", TEXT_WORKFLOW)

    def test_each_departure_from_judging_each_events_text_fails(self) -> None:
        self.assertEqual([], text_workflow_problems(TEXT_WORKFLOW_FIXTURE))
        script = "the title-and-body job's scripts is"
        for drifted, problem in (
            (TEXT_WORKFLOW_FIXTURE.replace("name: Pull request title and body\n\n", "name: Text\n\n"), "name is not"),
            (
                TEXT_WORKFLOW_FIXTURE.replace("    name: Pull request title and body\n", "    name: Title\n"),
                "the title-and-body job's name is 'Title'",
            ),
            (TEXT_WORKFLOW_FIXTURE.replace(", edited]", "]"), "runs on pull request events"),
            (TEXT_WORKFLOW_FIXTURE.replace("cancel-in-progress: true", "cancel-in-progress: false"), "concurrency"),
            (
                TEXT_WORKFLOW_FIXTURE.replace("  title-and-body:\n", "  text:\n"),
                "the workflow's jobs are ['base', 'text']",
            ),
            (TEXT_WORKFLOW_FIXTURE.replace("          fetch-depth: 0\n", ""), "the title-and-body job's checkout"),
            (TEXT_WORKFLOW_FIXTURE.replace("'3.14'", "'3.x'"), "the base job's python"),
            (TEXT_WORKFLOW_FIXTURE.replace("ubuntu-latest", "windows-latest"), "runs-on is 'windows-latest'"),
            (
                TEXT_WORKFLOW_FIXTURE.replace("      contents: read\n    steps", "      contents: write\n    steps"),
                "the title-and-body job's permissions",
            ),
            (
                TEXT_WORKFLOW_FIXTURE.replace(
                    "            exit 1\n          fi\n      - name: Check out",
                    "            exit 0\n          fi\n      - name: Check out",
                ),
                script,
            ),
            (
                TEXT_WORKFLOW_FIXTURE.replace(
                    "            exit 1\n          fi\n          jq", "            exit 0\n          fi\n          jq"
                ),
                script,
            ),
            (TEXT_WORKFLOW_FIXTURE.replace(' --pr-body "$RUNNER_TEMP/pull-request-body.md"', ""), script),
            (TEXT_WORKFLOW_FIXTURE.replace(" -v --pr-title", " -v --shard 1/1 --pr-title"), script),
            # Neither job goes on after an error, at a step or at its own key.
            (
                TEXT_WORKFLOW_FIXTURE.replace(
                    "        run: python -B tests/pull_request_base.py\n",
                    "        continue-on-error: true\n        run: python -B tests/pull_request_base.py\n",
                ),
                "the base job skips a step or goes on after an error",
            ),
            (
                TEXT_WORKFLOW_FIXTURE.replace(
                    "        run: |\n", "        continue-on-error: true\n        run: |\n", 1
                ),
                "the title-and-body job skips a step or goes on after an error",
            ),
            (
                TEXT_WORKFLOW_FIXTURE.replace(
                    "      - name: Check the title and the body\n        run: |\n",
                    "      - name: Check the title and the body\n        continue-on-error: true\n        run: |\n",
                ),
                "the title-and-body job skips a step or goes on after an error",
            ),
            (
                TEXT_WORKFLOW_FIXTURE.replace(
                    "    timeout-minutes: 5\n", "    timeout-minutes: 5\n    continue-on-error: true\n"
                ),
                "the base job skips a step or goes on after an error",
            ),
            (
                TEXT_WORKFLOW_FIXTURE.replace(
                    "    timeout-minutes: 10\n", "    timeout-minutes: 10\n    continue-on-error: true\n"
                ),
                "the title-and-body job skips a step or goes on after an error",
            ),
            # The base change read from the pull request's state, not from the event alone.
            (TEXT_WORKFLOW_FIXTURE.replace("  base:\n", "  pull-request-base:\n"), "the workflow's jobs are"),
            (TEXT_WORKFLOW_FIXTURE.replace("    name: Pull request base\n", "    name: Base\n"), "the base job's name"),
            (
                TEXT_WORKFLOW_FIXTURE.replace("run: python -B tests/pull_request_base.py", "run: echo skipped"),
                "the base job's scripts",
            ),
            (TEXT_WORKFLOW_FIXTURE.replace("      actions: read\n", ""), "the base job's permissions"),
            # The base check reads GitHub with the run's own read-only token, and with nothing else.
            (
                TEXT_WORKFLOW_FIXTURE.replace("        env:\n          GH_TOKEN: ${{ github.token }}\n", ""),
                "the base job's envs",
            ),
            (
                TEXT_WORKFLOW_FIXTURE.replace("GH_TOKEN: ${{ github.token }}", "GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}"),
                "the base job's envs",
            ),
            (
                TEXT_WORKFLOW_FIXTURE.replace(
                    "          GH_TOKEN: ${{ github.token }}\n",
                    "          GH_TOKEN: ${{ github.token }}\n          GH_REPO: example/other\n",
                ),
                "the base job's envs",
            ),
            (
                TEXT_WORKFLOW_FIXTURE.replace("      actions: read\n", "      actions: write\n"),
                "the base job's permissions",
            ),
            (TEXT_WORKFLOW_FIXTURE.replace("    timeout-minutes: 5\n", "    timeout-minutes: 30\n"), "the base job's"),
            # The required check runs, and fails, when the base job fails or is skipped, since a skipped required check
            # would count as passing.
            (TEXT_WORKFLOW_FIXTURE.replace("    needs: base\n", ""), "the title-and-body job's needs"),
            (TEXT_WORKFLOW_FIXTURE.replace("    if: ${{ !cancelled() }}\n", ""), "the title-and-body job's if"),
            (
                TEXT_WORKFLOW_FIXTURE.replace("    if: ${{ !cancelled() }}\n", "    if: ${{ always() }}\n"),
                "the title-and-body job's if",
            ),
            (
                TEXT_WORKFLOW_FIXTURE.replace("BASE: ${{ needs.base.result }}", "BASE: success"),
                "the title-and-body job's envs",
            ),
            (
                TEXT_WORKFLOW_FIXTURE.replace('if [ "$BASE" != success ]', 'if [ "$BASE" = failure ]'),
                script,
            ),
            # The gate and the refusal of a base change each name the base check where the shepherd reads a failing
            # check's name.
            (TEXT_WORKFLOW_FIXTURE.replace('            echo "FAILED Pull request base"\n', "", 1), script),
            (
                "".join(TEXT_WORKFLOW_FIXTURE.rsplit('            echo "FAILED Pull request base"\n', 1)),
                script,
            ),
            (
                TEXT_WORKFLOW_FIXTURE.replace(
                    "        run: |\n", "        if: github.event.action != 'edited'\n        run: |\n"
                ),
                "skips a step",
            ),
        ):
            with self.subTest(problem=problem, drifted=drifted):
                self.assertTrue(any(problem in found for found in text_workflow_problems(drifted)), drifted)


LINUX_VERIFY_LOGS = (
    "jobs:\n  deployable-linux:\n    steps:\n"
    "      - name: First discovery\n        run: |\n"
    "          deploy_verify=0\n"
    '          python3 deploy.py verify 2>&1 | tee "$LOGS/verify-first.log" || deploy_verify=$?\n'
    "          python3 tools/deployable_report.py verify --label 'first deploy' "
    '--deploy-verify-exit "$deploy_verify" --deploy-verify-log "$LOGS/verify-first.log" --results "$RESULTS"\n'
    "      - name: Second discovery\n        run: |\n"
    "          deploy_verify=0\n"
    '          python3 deploy.py verify 2>&1 | tee "$LOGS/verify-second.log" || deploy_verify=$?\n'
    "          python3 tools/deployable_report.py verify --label 'after uninstall and redeploy' "
    '--deploy-verify-exit "$deploy_verify" --deploy-verify-log "$LOGS/verify-second.log" --results "$RESULTS"\n'
)


class LinuxVerifyLogFixtures(unittest.TestCase):
    def test_each_report_reads_the_log_and_the_status_its_own_verify_left(self) -> None:
        self.assertEqual([], posix_verify_log_problems(LINUX_VERIFY_LOGS))

    def test_wrong_swapped_unquoted_or_missing_wiring_fails(self) -> None:
        first = '--deploy-verify-log "$LOGS/verify-first.log"'
        second = '--deploy-verify-log "$LOGS/verify-second.log"'
        for name, drifted in (
            ("swapped", LINUX_VERIFY_LOGS.replace(first, "FIRST").replace(second, first).replace("FIRST", second)),
            ("misspelt", LINUX_VERIFY_LOGS.replace(first, first.replace("first.log", "frist.log"))),
            ("missing option", LINUX_VERIFY_LOGS.replace(first, "")),
            ("duplicate option", LINUX_VERIFY_LOGS.replace(first, f"{first} {first}")),
            ("unquoted log", LINUX_VERIFY_LOGS.replace(first, first.replace('"', ""))),
            ("unquoted status", LINUX_VERIFY_LOGS.replace('"$deploy_verify"', "$deploy_verify", 1)),
            (
                "literal status",
                LINUX_VERIFY_LOGS.replace('--deploy-verify-exit "$deploy_verify"', "--deploy-verify-exit 0", 1),
            ),
            ("no tee", LINUX_VERIFY_LOGS.replace(' | tee "$LOGS/verify-first.log"', "", 1)),
            ("no status", LINUX_VERIFY_LOGS.replace(" || deploy_verify=$?", "", 1)),
            ("no initial status", LINUX_VERIFY_LOGS.replace("          deploy_verify=0\n", "", 1)),
            ("wrong producer", LINUX_VERIFY_LOGS.replace('tee "$LOGS/verify-first.log"', 'tee "$LOGS/other.log"')),
            (
                "commented producer",
                LINUX_VERIFY_LOGS.replace("          python3 deploy.py", "          # python3 deploy.py", 1),
            ),
            ("unclosed quote", LINUX_VERIFY_LOGS.replace("'first deploy'", "'first deploy", 1)),
            ("missing job", "jobs:\n  other:\n    steps: []\n"),
        ):
            with self.subTest(drift=name):
                self.assertTrue(posix_verify_log_problems(drifted), name)

    def test_a_report_before_its_producer_cannot_read_that_runs_log(self) -> None:
        lines = LINUX_VERIFY_LOGS.splitlines()
        producer = next(index for index, line in enumerate(lines) if "python3 deploy.py verify" in line)
        report = next(index for index, line in enumerate(lines) if "python3 tools/deployable_report.py" in line)
        lines[producer], lines[report] = lines[report], lines[producer]
        self.assertTrue(posix_verify_log_problems("\n".join(lines)))


UNINSTALL_CHECK = (
    "jobs:\n  deployable:\n    steps:\n"
    "      - name: Check the Claude Code file layout after the first deployment\n        run: |\n"
    "          python tools/deployable_report.py layout --label 'first deploy' --results $env:RESULTS\n"
    "          if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }\n"
    "      # The README's selection.\n"
    "      - name: Uninstall\n        run: |\n"
    "          python deploy.py --uninstall --dry-run 2>&1 | Tee-Object -FilePath "
    "(Join-Path $env:LOGS 'uninstall-dry-run.log')\n"
    "          if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }\n"
    "          python deploy.py --uninstall 2>&1 | Tee-Object -FilePath (Join-Path $env:LOGS 'uninstall.log')\n"
    "          if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }\n"
    "      - name: Confirm the profile holds nothing from the suite\n        run: |\n"
    "          # Names what is left.\n"
    "          python tools/deployable_report.py leftovers --results $env:RESULTS\n"
    "          if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }\n"
    "  deployable-linux:\n    steps:\n"
    "      - name: Check the Claude Code file layout after the first deployment\n        run: |\n"
    "          python3 tools/deployable_report.py layout --label 'first deploy' --results \"$RESULTS\"\n"
    "      - name: Uninstall\n        run: |\n"
    '          python3 deploy.py --uninstall --dry-run 2>&1 | tee "$LOGS/uninstall-dry-run.log"\n'
    '          python3 deploy.py --uninstall 2>&1 | tee "$LOGS/uninstall.log"\n'
    "      - name: Confirm the profile holds nothing from the suite\n        run: |\n"
    '          python3 tools/deployable_report.py leftovers --results "$RESULTS"\n'
)
UNINSTALL_CHECK += UNINSTALL_CHECK[UNINSTALL_CHECK.index("  deployable-linux:") :].replace(
    "  deployable-linux:", "  deployable-macos:"
)


class UninstallCheckFixtures(unittest.TestCase):
    def test_every_job_checks_the_layout_before_the_uninstall_and_reports_what_is_left_after(self) -> None:
        self.assertEqual([], uninstall_check_problems(UNINSTALL_CHECK))

    def test_a_check_in_the_steps_own_shell_or_out_of_place_fails(self) -> None:
        linux = UNINSTALL_CHECK.index("  deployable-linux:")
        windows_part, linux_part = UNINSTALL_CHECK[:linux], UNINSTALL_CHECK[linux:]
        directories_only = "          find \"$HOME/.claude/skills\" -mindepth 1 -maxdepth 1 -type d ! -name '.*'\n"
        for name, drifted, problem in (
            (
                "a shell listing of directories",
                windows_part
                + linux_part.replace(
                    '          python3 tools/deployable_report.py leftovers --results "$RESULTS"\n',
                    directories_only,
                ),
                "deployable-linux: 'Confirm the profile holds nothing from the suite' must run exactly",
            ),
            (
                "no exit status check",
                UNINSTALL_CHECK.replace("          if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }\n", "", 1),
                "deployable: 'Check the Claude Code file layout after the first deployment' must run exactly",
            ),
            (
                "a saved list read again",
                windows_part
                + linux_part.replace("leftovers --results", 'leftovers --owned "$LOGS/owned.json" --results'),
                "deployable-linux: 'Confirm the profile holds nothing from the suite' must run exactly",
            ),
            (
                "a step between the layout check and the uninstall",
                UNINSTALL_CHECK.replace(
                    "      # The README's selection.\n",
                    "      - name: Record what the deployment owns\n        run: |\n"
                    "          python tools/deployable_report.py owned\n",
                    1,
                ),
                "deployable: the step before 'Uninstall' is not 'Check the Claude Code file layout after the first "
                "deployment'",
            ),
            (
                "the check missing",
                windows_part.split("      - name: Confirm")[0] + linux_part,
                "deployable: the step after 'Uninstall' is not 'Confirm the profile holds nothing from the suite'",
            ),
            (
                "a failure let through",
                UNINSTALL_CHECK.replace(
                    "      - name: Confirm the profile holds nothing from the suite\n",
                    "      - name: Confirm the profile holds nothing from the suite\n        continue-on-error: true\n",
                    1,
                ),
                "must set only its name, run, and timeout-minutes",
            ),
            (
                "the answer piped into the prompt",
                windows_part
                + linux_part.replace("python3 deploy.py --uninstall 2>&1", "printf 'none\\n' | python3 deploy.py 2>&1"),
                "deployable-linux: 'Uninstall' must run exactly",
            ),
            (
                "the preview left out",
                UNINSTALL_CHECK.replace(
                    "          python deploy.py --uninstall --dry-run 2>&1 | Tee-Object -FilePath "
                    "(Join-Path $env:LOGS 'uninstall-dry-run.log')\n",
                    "",
                    1,
                ),
                "deployable: 'Uninstall' must run exactly",
            ),
            ("no uninstall", windows_part.replace("name: Uninstall", "name: Remove") + linux_part, "expected one"),
            ("no linux job", windows_part, "deployable-linux: expected one 'Uninstall' step, found 0"),
            (
                "no macos job",
                UNINSTALL_CHECK.replace("  deployable-macos:", "  other:"),
                "deployable-macos: expected one 'Uninstall' step, found 0",
            ),
        ):
            with self.subTest(drift=name):
                problems = uninstall_check_problems(drifted)
                self.assertTrue(any(problem in found for found in problems), problems)


class WorkflowReaderFixtures(unittest.TestCase):
    def test_the_subset_reads_as_dictionaries_lists_and_strings(self) -> None:
        text = (
            "# A comment.\n"
            "name: Example  # trailing\n"
            "on:\n"
            "  push:\n"
            "    branches: [main, 'release/*']\n"
            "  schedule:\n"
            "    - cron: '23 6 * * 1'\n"
            "jobs:\n"
            "  run:\n"
            "    if: ${{ !cancelled() }}\n"
            "    steps:\n"
            '      - name: "Say \\"hi\\""\n'
            "        # A comment inside a mapping.\n"
            "        with:\n"
            "          python-version: '3.14'\n"
            "          empty: ''\n"
            "        run: |\n"
            "          echo one  # kept: a run block has no comments\n"
            "\n"
            "          echo 'two'\n"
            "      - plain\n"
            "      -\n"
            "        nested: value\n"
            "    needs: []\n"
            "    env:\n"
        )
        self.assertEqual(
            {
                "name": "Example",
                "on": {"push": {"branches": ["main", "release/*"]}, "schedule": [{"cron": "23 6 * * 1"}]},
                "jobs": {
                    "run": {
                        "if": "${{ !cancelled() }}",
                        "steps": [
                            {
                                "name": 'Say "hi"',
                                "with": {"python-version": "3.14", "empty": ""},
                                "run": "echo one  # kept: a run block has no comments\n\necho 'two'\n",
                            },
                            "plain",
                            {"nested": "value"},
                        ],
                        "needs": [],
                        "env": None,
                    }
                },
            },
            read_workflow(text),
        )


def test_a_workflow_s_lines_end_where_yaml_ends_one() -> None:
    # YAML 1.2 ends a line at CR, LF, or CRLF, and at no line separator, which stays in its value.
    expected = {"a": "b\u2028c", "jobs": {"run": {"steps": [{"run": "echo one\necho two\n"}]}}}
    for end in ("\n", "\r", "\r\n"):
        text = end.join(
            [
                "a: b\u2028c",
                "jobs:",
                "  run:",
                "    steps:",
                "      - run: |",
                "          echo one",
                "          echo two",
                "",
            ]
        )
        assert read_workflow(text) == expected, repr(end)


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        pytest.param("a:\n\tb: c\n", "tab", id="a tab"),
        pytest.param("a: 1\na: 2\n", "repeated", id="a repeated key"),
        pytest.param("a: {b: c}\n", "outside the subset", id="a flow mapping"),
        pytest.param("a: &anchor b\n", "outside the subset", id="an anchor"),
        pytest.param("a: *anchor\n", "outside the subset", id="an alias"),
        pytest.param("a: !!str b\n", "outside the subset", id="a tag"),
        pytest.param("a: b: c\n", "outside the subset", id="a mapping in a value"),
        pytest.param("a: [b, [c]]\n", "flow sequence", id="a nested flow sequence"),
        pytest.param("a: 'b\n", "unclosed", id="an unclosed quote"),
        pytest.param("a: 'b' c\n", "text after", id="text after a quote"),
        pytest.param("a:\n  b: c\n d: e\n", "indentation", id="a dedent to no level"),
        pytest.param("a:\n  b: c\n    d: e\n", "indentation", id="an indent under a value"),
        pytest.param("just text\n", "expected `key: value`", id="no key"),
        pytest.param("  a: b\n", "column 0", id="an indented start"),
    ],
)
def test_yaml_outside_the_subset_is_refused(text: str, reason: str) -> None:
    with pytest.raises(WorkflowSyntaxError, match=reason):
        read_workflow(text)


MUTATION_SETUP = (
    "      - uses: actions/setup-python@abc\n        with:\n          python-version: '3.14'\n          cache: pip\n"
    "          cache-dependency-path: requirements/requirements-mutation.txt\n"
)
MUTATION_INSTALL_STEP = (
    "          python -m pip install --require-hashes --only-binary :all: -r requirements/requirements-mutation.txt\n"
)


MUTATION_LINUX_SHELLCHECK = (
    "      - name: Install ShellCheck\n        shell: bash\n        run: |\n"
    '          shellcheck="$RUNNER_TEMP/shellcheck"\n'
    '          release="https://github.com/koalaman/shellcheck/releases/download/v$SHELLCHECK_VERSION"\n'
    '          archive="$RUNNER_TEMP/shellcheck.tar.xz"\n'
    '          curl --fail --silent --show-error --location --retry 3 --output "$archive" '
    '"$release/shellcheck-v$SHELLCHECK_VERSION.linux.x86_64.tar.xz"\n'
    '          echo "$SHELLCHECK_LINUX_SHA256  $archive" | sha256sum --check --strict\n'
    '          mkdir -p "$shellcheck"\n'
    '          tar --extract --xz --file "$archive" --directory "$shellcheck" --strip-components 1 '
    '"shellcheck-v$SHELLCHECK_VERSION/shellcheck"\n'
    '          echo "$shellcheck" >> "$GITHUB_PATH"\n'
)
MUTATION_WINDOWS_SHELLCHECK_RESTORE = (
    "      - name: Restore ShellCheck\n        id: shellcheck\n        uses: actions/cache/restore@abc\n        with:\n"
    "          path: ${{ runner.temp }}\\shellcheck\n"
    "          key: shellcheck-${{ runner.os }}-${{ env.SHELLCHECK_VERSION }}\n"
)
MUTATION_WINDOWS_SHELLCHECK_INSTALL = (
    "          # ShellCheck is one executable, kept in its own folder ahead of everything else on PATH.\n"
    "          $shellcheck = Join-Path $env:RUNNER_TEMP 'shellcheck'\n"
    "          if ($env:SHELLCHECK_CACHED -ne 'true') {\n"
    "            choco install shellcheck --version $env:SHELLCHECK_VERSION --yes --no-progress\n"
    "            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }\n"
    "            $installed = Get-ChildItem (Join-Path $env:ChocolateyInstall 'lib\\shellcheck') -Recurse "
    "-Filter shellcheck.exe\n"
    "            New-Item -ItemType Directory -Path $shellcheck -Force | Out-Null\n"
    "            Copy-Item -LiteralPath ($installed | Select-Object -First 1).FullName -Destination $shellcheck "
    "-ErrorAction Stop\n"
    "          }\n"
    "          Add-Content -LiteralPath $env:GITHUB_PATH -Value $shellcheck\n"
)
MUTATION_WINDOWS_SHELLCHECK_CACHED = (
    "        env:\n          SHELLCHECK_CACHED: ${{ steps.shellcheck.outputs.cache-hit }}\n"
)
MUTATION_WINDOWS_SHELLCHECK = (
    f"{MUTATION_WINDOWS_SHELLCHECK_RESTORE}"
    f"      - name: Install ShellCheck\n        shell: pwsh\n{MUTATION_WINDOWS_SHELLCHECK_CACHED}        run: |\n"
    f"{MUTATION_WINDOWS_SHELLCHECK_INSTALL}"
)
MUTATION_SHELLCHECK_VERIFY = (
    "      - name: Verify ShellCheck\n        shell: pwsh\n        run: |\n"
    "          $shellcheck = [string]((shellcheck --version) -match '^version: ' -replace '^version: ')\n"
    """          if ($shellcheck -ne $env:SHELLCHECK_VERSION) { throw "ShellCheck is '$shellcheck', not the pin """
    '$env:SHELLCHECK_VERSION" }\n'
)


MUTATION_RESTORE = (
    "      - uses: actions/cache/restore@abc\n        with:\n          path: mutation/verdict\n"
    "          key: mutation-verdict-${{ github.ref }}\n          restore-keys: mutation-verdict-${{ github.ref }}-\n"
)
MUTATION_SAVE = (
    "      - if: steps.join.outputs.verdict != ''\n        uses: actions/cache/save@abc\n        with:\n"
    "          path: mutation/verdict\n          key: ${{ steps.join.outputs.verdict }}\n"
)


MUTATION_DOWNLOAD_MUTANTS = (
    "      - uses: actions/download-artifact@abc\n        with:\n          name: mutation-mutants\n"
    "          path: mutation\n"
)


def mutation_suites_setup(shellcheck: str) -> str:
    """The steps a job that runs suites takes before its own: the checkout and Python of a validation leg, ShellCheck
    at the pin, the lock, and the mutants."""
    return (
        "    steps:\n      - uses: actions/checkout@abc\n        with:\n          persist-credentials: false\n"
        "          fetch-depth: 0\n"
        f"{MUTATION_SETUP}{shellcheck}{MUTATION_SHELLCHECK_VERIFY}"
        f"      - name: Install\n        run: |\n{MUTATION_INSTALL_STEP}"
        f"{MUTATION_DOWNLOAD_MUTANTS}"
    )


def mutation_reach(leg: str, runner: str, shellcheck: str) -> str:
    name = leg.casefold()
    return (
        f"  reach-{name}:\n    name: Mutation gate reach on {leg}\n    needs: select\n"
        f"    if: needs.select.outputs.{name}_reach != '[]'\n"
        "    strategy:\n      fail-fast: false\n      matrix:\n"
        f"        shard: ${{{{ fromJSON(needs.select.outputs.{name}_reach) }}}}\n"
        f"    runs-on: {runner}\n    timeout-minutes: 80\n"
        f"{mutation_suites_setup(shellcheck)}"
        "      - name: Reach\n"
        "        run: python -B tools/mutation_gate.py reach mutation --shard ${{ matrix.shard }}\n"
        "      - if: always()\n        uses: actions/upload-artifact@abc\n        with:\n"
        f"          name: mutation-reach-{name}-${{{{ matrix.shard }}}}\n"
        f"          path: mutation/reach-{name}-${{{{ matrix.shard }}}}.json\n"
        "          if-no-files-found: error\n"
    )


MUTATION_SELECT_IF = "${{ !github.event.pull_request.draft && github.event.action != 'closed' }}"
MUTATION_DEAL_IF = (
    "${{ !cancelled() && needs.select.result == 'success' && needs.select.outputs.merge_train != 'true' }}"
)
MUTATION_JOIN_IF = (
    "${{ !cancelled() && !github.event.pull_request.draft && github.event.action != 'closed' "
    "&& needs.select.outputs.merge_train != 'true' }}"
)
MUTATION_CLOSED = (
    "  closed:\n    name: Mutation run closed\n    if: ${{ github.event.action == 'closed' }}\n"
    "    runs-on: ubuntu-latest\n    timeout-minutes: 5\n    steps:\n"
    "      - name: Cancel\n        run: echo \"This run's group cancels the pull request's earlier run.\"\n"
)
MUTATION_DEAL = (
    "  deal:\n    name: Mutation gate deal\n    needs: [select, reach-linux, reach-windows]\n"
    f"    if: {MUTATION_DEAL_IF}\n"
    "    runs-on: ubuntu-latest\n    timeout-minutes: 15\n"
    "    outputs:\n      linux: ${{ steps.deal.outputs.linux }}\n      windows: ${{ steps.deal.outputs.windows }}\n"
    "    steps:\n      - uses: actions/checkout@abc\n        with:\n          persist-credentials: false\n"
    "      - uses: actions/setup-python@abc\n        with:\n          python-version: '3.14'\n"
    f"{MUTATION_DOWNLOAD_MUTANTS}"
    "      - uses: actions/download-artifact@abc\n        with:\n          pattern: mutation-reach-*\n"
    "          path: mutation\n          merge-multiple: true\n"
    "      - name: Deal\n        id: deal\n        run: python -B tools/mutation_gate.py deal mutation\n"
    "      - uses: actions/upload-artifact@abc\n        with:\n          name: mutation-deal\n"
    "          path: mutation/deal.json\n          if-no-files-found: error\n"
)


def mutation_leg_if(leg: str) -> str:
    return f"${{{{ !cancelled() && needs.deal.result == 'success' && needs.deal.outputs.{leg} != '[]' }}}}"


def mutation_leg(leg: str, runner: str, shellcheck: str) -> str:
    name = leg.casefold()
    return (
        f"  {name}:\n    name: Mutation gate on {leg}\n    needs: deal\n"
        f"    if: {mutation_leg_if(name)}\n"
        "    strategy:\n      fail-fast: false\n      matrix:\n"
        f"        shard: ${{{{ fromJSON(needs.deal.outputs.{name}) }}}}\n"
        f"    runs-on: {runner}\n    timeout-minutes: 60\n"
        f"{mutation_suites_setup(shellcheck)}"
        "      - uses: actions/download-artifact@abc\n        with:\n          name: mutation-deal\n"
        "          path: mutation\n"
        f"      - uses: actions/download-artifact@abc\n        with:\n          pattern: mutation-reach-{name}-*\n"
        "          path: mutation\n          merge-multiple: true\n"
        "      - name: Leg\n        run: python -B tools/mutation_gate.py leg mutation --shard ${{ matrix.shard }}\n"
        "      - if: always()\n        uses: actions/upload-artifact@abc\n        with:\n"
        f"          name: mutation-{name}-${{{{ matrix.shard }}}}\n"
        f"          path: mutation/outcomes-{name}-${{{{ matrix.shard }}}}.json\n"
        "          if-no-files-found: error\n"
    )


MUTATION = (
    "on:\n  pull_request:\n    types: [opened, reopened, ready_for_review, closed]\n"
    "concurrency:\n  group: ${{ github.workflow }}-${{ github.event.pull_request.number }}\n"
    "  cancel-in-progress: true\n"
    f"jobs:\n  select:\n    name: Mutation gate mutants\n    if: {MUTATION_SELECT_IF}\n"
    "    runs-on: ubuntu-latest\n    timeout-minutes: 15\n"
    "    outputs:\n      linux_reach: ${{ steps.select.outputs.linux_reach }}\n"
    "      windows_reach: ${{ steps.select.outputs.windows_reach }}\n"
    "      merge_train: ${{ steps.select.outputs.merge_train }}\n    steps:\n"
    "      - uses: actions/checkout@abc\n        with:\n          persist-credentials: false\n"
    "          fetch-depth: 0\n"
    f"{MUTATION_SETUP}      - name: Install\n        run: |\n{MUTATION_INSTALL_STEP}"
    f"{MUTATION_RESTORE}"
    "      - name: Select\n        id: select\n        run: python -B tools/mutation_gate.py select mutation\n"
    "      - uses: actions/upload-artifact@abc\n        with:\n          name: mutation-mutants\n"
    "          path: mutation/mutants.json\n          if-no-files-found: error\n"
    + mutation_reach("Linux", "ubuntu-latest", MUTATION_LINUX_SHELLCHECK)
    + mutation_reach("Windows", "windows-latest", MUTATION_WINDOWS_SHELLCHECK)
    + MUTATION_DEAL
    + mutation_leg("Linux", "ubuntu-latest", MUTATION_LINUX_SHELLCHECK)
    + mutation_leg("Windows", "windows-latest", MUTATION_WINDOWS_SHELLCHECK)
    + "  mutation:\n    name: Mutation gate\n    needs: [select, deal, linux, windows]\n"
    f"    if: {MUTATION_JOIN_IF}\n"
    "    runs-on: ubuntu-latest\n    timeout-minutes: 15\n    steps:\n      - uses: actions/checkout@abc\n"
    "        with:\n          persist-credentials: false\n"
    "      - uses: actions/setup-python@abc\n        with:\n          python-version: '3.14'\n"
    "      - uses: actions/download-artifact@abc\n        with:\n          pattern: mutation-*\n"
    "          path: mutation\n          merge-multiple: true\n"
    "      - name: Join\n        id: join\n        run: python -B tools/mutation_gate.py join mutation\n"
    f"{MUTATION_SAVE}" + MUTATION_CLOSED
)


def test_the_mutation_jobs_make_the_mutants_on_linux_run_both_legs_and_join_them_outside_the_required_check() -> None:
    assert mutation_job_problems(MUTATION) == []


@pytest.mark.parametrize(
    ("drifted", "problem"),
    [
        pytest.param(
            MUTATION.replace(", ready_for_review, closed]", ", ready_for_review, closed, edited]"),
            "pull request events",
            id="on an edit",
        ),
        # The gate runs once a pull request is ready, never on each push to it.
        pytest.param(
            MUTATION.replace("[opened, reopened, ready_for_review, closed]", "[opened, synchronize, reopened, closed]"),
            "pull request events",
            id="on every push, as it once ran",
        ),
        pytest.param(
            MUTATION.replace(", ready_for_review, closed]", ", ready_for_review, closed, synchronize]"),
            "pull request events",
            id="on a push too",
        ),
        pytest.param(
            MUTATION.replace("[opened, reopened, ready_for_review, closed]", "[opened, reopened, closed]"),
            "pull request events",
            id="never when a draft is marked ready",
        ),
        # Closing or merging a pull request starts a run whose group cancels the earlier one, and whose one job does
        # nothing and reports no verdict.
        pytest.param(
            MUTATION.replace(", ready_for_review, closed]", ", ready_for_review]"),
            "pull request events",
            id="a closed pull request's run left holding the runners",
        ),
        pytest.param(
            MUTATION.replace("  cancel-in-progress: true\n", "  cancel-in-progress: false\n"),
            "concurrency",
            id="a close that queues behind the run it should cancel",
        ),
        pytest.param(
            MUTATION.replace(
                "  group: ${{ github.workflow }}-${{ github.event.pull_request.number }}\n",
                "  group: ${{ github.workflow }}\n",
            ),
            "concurrency",
            id="one pull request's run cancelling another's",
        ),
        # GitHub gives a merged pull request's close the base branch as its github.ref, so a group named by the ref
        # puts that run beside other merges' and not beside the run it should cancel.
        pytest.param(
            MUTATION.replace("github.event.pull_request.number", "github.ref"),
            "concurrency",
            id="a merge in the base branch's group, which leaves the pull request's run going",
        ),
        pytest.param(
            MUTATION.replace(
                "concurrency:\n  group: ${{ github.workflow }}-${{ github.event.pull_request.number }}\n"
                "  cancel-in-progress: true\n",
                "",
            ),
            "concurrency",
            id="a close in no group, which cancels nothing",
        ),
        pytest.param(
            MUTATION.replace(MUTATION_SELECT_IF, "${{ !github.event.pull_request.draft }}"),
            "select job's if",
            id="a close that makes mutants",
        ),
        pytest.param(
            MUTATION.replace(" && github.event.action != 'closed' && needs", " && needs"),
            "mutation job's if",
            id="a close that reports a verdict",
        ),
        pytest.param(
            MUTATION.replace("    if: ${{ github.event.action == 'closed' }}\n", ""),
            "closed job's if",
            id="a job that does nothing on every run",
        ),
        pytest.param(
            MUTATION.replace("    name: Mutation run closed\n", "    name: Mutation gate\n"),
            "closed job's name",
            id="a close reported as the gate's verdict",
        ),
        pytest.param(
            MUTATION.replace(MUTATION_CLOSED, ""),
            "jobs are",
            id="no job for a close",
        ),
        # A merge train's select job reads its branch from the event payload and selects nothing, and the deal and
        # the join skip on its output, so the train holds one runner for its select job alone.
        pytest.param(
            MUTATION.replace("      merge_train: ${{ steps.select.outputs.merge_train }}\n", ""),
            "select job's outputs",
            id="a train the later jobs cannot tell",
        ),
        pytest.param(
            MUTATION.replace(
                " && needs.select.outputs.merge_train != 'true' }}\n    runs-on: ubuntu-latest\n"
                "    timeout-minutes: 15\n    outputs:\n      linux:",
                " }}\n    runs-on: ubuntu-latest\n    timeout-minutes: 15\n    outputs:\n      linux:",
            ),
            "deal job's if",
            id="a train's deal",
        ),
        pytest.param(
            MUTATION.replace(
                " && needs.select.outputs.merge_train != 'true' }}\n    runs-on: ubuntu-latest\n"
                "    timeout-minutes: 15\n    steps:",
                " }}\n    runs-on: ubuntu-latest\n    timeout-minutes: 15\n    steps:",
            ),
            "mutation job's if",
            id="a train's join",
        ),
        # A draft's opening or reopening starts nothing: the select job and the join both skip a draft, and the legs
        # need the select job, so they skip with it.
        pytest.param(
            MUTATION.replace(f"    if: {MUTATION_SELECT_IF}\n", ""),
            "select job's if",
            id="a draft's select job",
        ),
        pytest.param(
            MUTATION.replace("!cancelled() && !github.event.pull_request.draft && ", "!cancelled() && "),
            "mutation job's if",
            id="a draft's join",
        ),
        pytest.param(
            MUTATION.replace(f"    if: {MUTATION_SELECT_IF}\n", "    if: github.event.pull_request.draft\n"),
            "select job's if",
            id="only a draft",
        ),
        pytest.param(
            MUTATION.replace("    name: Mutation gate\n", "    name: Validation\n"),
            "mutation job's name",
            id="required",
        ),
        pytest.param(MUTATION.replace("    name: Mutation gate\n", ""), "mutation job's name", id="unnamed"),
        pytest.param(
            MUTATION.replace(
                "    runs-on: ubuntu-latest\n    timeout-minutes: 15\n",
                "    runs-on: windows-latest\n    timeout-minutes: 15\n",
                1,
            ),
            "select job's runs-on",
            id="mutants made on Windows",
        ),
        pytest.param(MUTATION.replace("windows-latest", "ubuntu-latest"), "windows job's runs-on", id="no Windows leg"),
        pytest.param(MUTATION.replace("timeout-minutes: 60", "timeout-minutes: 600", 1), "timeout", id="a long limit"),
        pytest.param(MUTATION.replace("fetch-depth: 0", "fetch-depth: 1"), "select job's checkout", id="shallow"),
        pytest.param(
            MUTATION.replace(
                "path: requirements/requirements-mutation.txt", "path: requirements/requirements-dev.txt", 1
            ),
            "select job's python",
            id="the cache keyed on another file",
        ),
        pytest.param(
            MUTATION.replace("-r requirements/requirements-mutation.txt", "-r requirements/requirements-dev.txt"),
            "scripts",
            id="no mutation tools",
        ),
        pytest.param(MUTATION.replace(" --require-hashes", "", 1), "select job's scripts", id="no hash checking"),
        pytest.param(MUTATION.replace(" --only-binary :all:", ""), "scripts", id="source distributions allowed"),
        pytest.param(
            MUTATION.replace("join mutation", "join mutation || true"), "mutation job's scripts", id="swallowed failure"
        ),
        pytest.param(
            MUTATION.replace(MUTATION_WINDOWS_SHELLCHECK, ""), "windows job's scripts", id="no ShellCheck on Windows"
        ),
        pytest.param(
            MUTATION.replace(MUTATION_LINUX_SHELLCHECK, ""), "linux job's scripts", id="the image's ShellCheck"
        ),
        pytest.param(
            MUTATION.replace(" --version $env:SHELLCHECK_VERSION", ""),
            "windows job's scripts",
            id="Chocolatey's latest ShellCheck",
        ),
        pytest.param(
            MUTATION.replace(MUTATION_WINDOWS_SHELLCHECK_RESTORE, ""),
            "windows job's caches",
            id="Chocolatey on every Windows shard",
        ),
        pytest.param(
            MUTATION.replace(
                "uses: actions/cache/restore@abc\n        with:\n          path: ${{ runner.temp }}",
                "uses: actions/cache@abc\n        with:\n          path: ${{ runner.temp }}",
            ),
            "windows job's caches",
            id="a shard that saves the validation legs' ShellCheck cache",
        ),
        pytest.param(
            MUTATION.replace("shellcheck-${{ runner.os }}-${{ env.SHELLCHECK_VERSION }}", "shellcheck-windows"),
            "windows job's caches",
            id="a ShellCheck cache the validation legs never fill",
        ),
        pytest.param(
            MUTATION.replace(MUTATION_WINDOWS_SHELLCHECK_CACHED, ""),
            "windows job's envs",
            id="an install that never learns the restore hit",
        ),
        pytest.param(
            MUTATION.replace("        id: shellcheck\n", ""),
            "windows job's ids",
            id="a restore whose hit no step reads",
        ),
        pytest.param(
            MUTATION.replace("          if ($env:SHELLCHECK_CACHED -ne 'true') {\n", "          if ($true) {\n"),
            "windows job's scripts",
            id="Chocolatey on a hit too",
        ),
        pytest.param(
            MUTATION.replace("          Add-Content -LiteralPath $env:GITHUB_PATH -Value $shellcheck\n", ""),
            "windows job's scripts",
            id="a restored ShellCheck left off PATH",
        ),
        pytest.param(
            MUTATION.replace(
                "        shell: bash\n        run: |\n",
                "        shell: bash\n        env:\n          PATH: elsewhere\n        run: |\n",
            ),
            "linux job's envs",
            id="a step's own PATH",
        ),
        pytest.param(
            MUTATION.replace('          echo "$SHELLCHECK_LINUX_SHA256  $archive" | sha256sum --check --strict\n', ""),
            "linux job's scripts",
            id="an archive no digest checks",
        ),
        pytest.param(
            MUTATION.replace(MUTATION_SHELLCHECK_VERIFY, "", 1), "linux job's scripts", id="an unverified version"
        ),
        pytest.param(
            MUTATION.replace(
                "        shell: pwsh\n        run: |\n          $shellcheck", "        run: |\n          $shellcheck"
            ),
            "shells",
            id="a verify step in the default shell",
        ),
        pytest.param(
            MUTATION.replace("    needs: [select, deal, linux, windows]\n", "    needs: [select, deal, linux]\n"),
            "mutation job's needs",
            id="a join that waits for no Windows leg",
        ),
        pytest.param(
            MUTATION.replace("    needs: [select, deal, linux, windows]\n", "    needs: [select, linux, windows]\n"),
            "mutation job's needs",
            id="a join that waits for no deal",
        ),
        pytest.param(
            MUTATION.replace(f"    if: {MUTATION_JOIN_IF}\n", ""),
            "mutation job's if",
            id="a join skipped by a leg",
        ),
        pytest.param(
            MUTATION.replace(
                "      - if: always()\n        uses: actions/upload-artifact", "      - uses: actions/upload-artifact"
            ),
            "linux job's artifacts",
            id="a leg's outcomes left behind when its step stopped",
        ),
        pytest.param(
            MUTATION.replace("outputs.windows != '[]'", "outputs.linux != '[]'"),
            "windows job's if",
            id="a leg on the other leg's output",
        ),
        pytest.param(
            MUTATION.replace("fromJSON(needs.deal.outputs.windows)", "fromJSON(needs.deal.outputs.linux)"),
            "windows job's strategy",
            id="a leg dealt the other leg's shards",
        ),
        pytest.param(
            MUTATION.replace("      fail-fast: false\n", "", 1),
            "linux job's strategy",
            id="a shard's failure cancelling the others",
        ),
        pytest.param(
            MUTATION.replace("leg mutation --shard ${{ matrix.shard }}", "leg mutation", 1),
            "linux job's scripts",
            id="every shard running the whole leg",
        ),
        pytest.param(
            MUTATION.replace("mutation/outcomes-linux-${{ matrix.shard }}.json", "mutation/outcomes-linux.json"),
            "linux job's artifacts",
            id="shards uploading one name",
        ),
        pytest.param(
            MUTATION.replace(MUTATION_RESTORE, "").replace("select mutation\n", "select mutation\n" + MUTATION_RESTORE),
            "select job's order",
            id="a verdict restored after the select step",
        ),
        pytest.param(MUTATION.replace(MUTATION_RESTORE, ""), "select job's caches", id="no verdict restored"),
        pytest.param(
            MUTATION.replace(
                "          key: mutation-verdict-${{ github.ref }}\n", "          key: mutation-verdict-main\n"
            ),
            "select job's caches",
            id="a verdict restored from another ref",
        ),
        pytest.param(
            MUTATION.replace("restore-keys: mutation-verdict-${{ github.ref }}-", "restore-keys: mutation-verdict-"),
            "select job's caches",
            id="restore keys that match another pull request's verdict",
        ),
        pytest.param(
            MUTATION.replace("key: ${{ steps.join.outputs.verdict }}", "key: mutation-verdict-${{ github.ref }}"),
            "mutation job's caches",
            id="a verdict saved under a key the join did not name",
        ),
        pytest.param(
            MUTATION.replace("          path: mutation/verdict\n", "          path: verdict\n", 1),
            "select job's caches",
            id="a verdict restored to another folder",
        ),
        pytest.param(
            MUTATION.replace(
                "          path: mutation/verdict\n          key: ${{ steps.join",
                "          path: verdict\n          key: ${{ steps.join",
            ),
            "mutation job's caches",
            id="a verdict saved from another folder",
        ),
        pytest.param(
            MUTATION.replace("      - if: steps.join.outputs.verdict != ''\n        uses", "      - uses"),
            "mutation job's caches",
            id="a verdict saved whatever the join found",
        ),
        pytest.param(
            MUTATION.replace("        id: join\n", ""), "mutation job's ids", id="a join whose output no step reads"
        ),
        pytest.param(
            MUTATION.replace(MUTATION_SAVE, "").replace("      - name: Join\n", MUTATION_SAVE + "      - name: Join\n"),
            "mutation job's order",
            id="a verdict saved before the join",
        ),
        pytest.param(
            MUTATION.replace("name: mutation-windows-", "name: mutation-linux-"),
            "windows job's artifacts",
            id="an outcome artifact named for the other leg",
        ),
        pytest.param(
            MUTATION.replace("          merge-multiple: true\n", ""), "mutation job's artifacts", id="artifacts apart"
        ),
        pytest.param(
            MUTATION.replace("      windows_reach: ${{ steps.select.outputs.windows_reach }}\n", ""),
            "select job's outputs",
            id="no output",
        ),
        pytest.param(MUTATION.replace("  mutation:\n", "  gate:\n"), "the workflow's jobs", id="renamed job"),
        pytest.param(MUTATION + "  extra:\n    runs-on: ubuntu-latest\n", "the workflow's jobs", id="an extra job"),
        # The reach runs once for each leg in jobs of its own, the deal after it, and the legs on both.
        pytest.param(
            MUTATION.replace(MUTATION_DEAL, ""), "the workflow's jobs", id="legs that measure their own reach again"
        ),
        pytest.param(
            MUTATION.replace(
                "  linux:\n    name: Mutation gate on Linux\n    needs: deal\n",
                "  linux:\n    name: Mutation gate on Linux\n    needs: select\n",
            ),
            "linux job's needs",
            id="a leg needing the select job instead of the deal",
        ),
        pytest.param(
            MUTATION.replace(
                "  windows:\n    name: Mutation gate on Windows\n    needs: deal\n",
                "  windows:\n    name: Mutation gate on Windows\n",
            ),
            "windows job's needs",
            id="a leg needing nothing",
        ),
        pytest.param(
            MUTATION.replace("    if: needs.select.outputs.linux_reach != '[]'\n", ""),
            "reach-linux job's if",
            id="a reach job with no shard dealt",
        ),
        pytest.param(
            MUTATION.replace(
                "    if: needs.select.outputs.windows_reach != '[]'\n",
                "    if: needs.select.outputs.linux_reach != '[]'\n",
            ),
            "reach-windows job's if",
            id="a reach job on the other leg's shards",
        ),
        pytest.param(
            MUTATION.replace(
                "  reach-linux:\n    name: Mutation gate reach on Linux\n    needs: select\n",
                "  reach-linux:\n    name: Mutation gate reach on Linux\n    needs: deal\n",
            ),
            "reach-linux job's needs",
            id="a reach job waiting on the deal it feeds",
        ),
        pytest.param(
            MUTATION.replace(
                "      - uses: actions/download-artifact@abc\n        with:\n"
                "          pattern: mutation-reach-linux-*\n          path: mutation\n          merge-multiple: true\n",
                "",
            ),
            "linux job's artifacts",
            id="a leg without its reach",
        ),
        pytest.param(
            MUTATION.replace(
                "fromJSON(needs.select.outputs.windows_reach)", "fromJSON(needs.select.outputs.linux_reach)"
            ),
            "reach-windows job's strategy",
            id="a reach dealt the other leg's suites",
        ),
        pytest.param(
            MUTATION.replace("reach mutation --shard ${{ matrix.shard }}", "reach mutation --shard 1", 1),
            "reach-linux job's scripts",
            id="every reach shard measuring the first's suites",
        ),
        pytest.param(
            MUTATION.replace(
                "      - if: always()\n        uses: actions/upload-artifact@abc\n        with:\n"
                "          name: mutation-reach-linux-",
                "      - uses: actions/upload-artifact@abc\n        with:\n          name: mutation-reach-linux-",
            ),
            "reach-linux job's artifacts",
            id="a reach shard's suites lost when its step stopped",
        ),
        pytest.param(
            MUTATION.replace("    timeout-minutes: 80\n", "    timeout-minutes: 60\n", 1),
            "reach-linux job's timeout-minutes",
            id="a reach job its hour outruns",
        ),
        pytest.param(
            MUTATION.replace(f"    if: {MUTATION_DEAL_IF}\n", ""),
            "deal job's if",
            id="a deal a stopped reach shard skips",
        ),
        pytest.param(
            MUTATION.replace(MUTATION_DEAL_IF, "${{ !cancelled() }}"),
            "deal job's if",
            id="a deal of no selection",
        ),
        pytest.param(
            MUTATION.replace("    needs: [select, reach-linux, reach-windows]\n", "    needs: [select, reach-linux]\n"),
            "deal job's needs",
            id="a deal before the Windows reach",
        ),
        pytest.param(
            MUTATION.replace("          pattern: mutation-reach-*\n", "          pattern: mutation-reach-linux-*\n"),
            "deal job's artifacts",
            id="a deal of the Windows leg on no reach",
        ),
        pytest.param(
            MUTATION.replace("      windows: ${{ steps.deal.outputs.windows }}\n", ""),
            "deal job's outputs",
            id="a deal that names no Windows shard",
        ),
        pytest.param(
            MUTATION.replace("        id: deal\n", ""), "deal job's ids", id="a deal whose shards no job reads"
        ),
        pytest.param(
            MUTATION.replace("deal mutation\n", "deal mutation || true\n"),
            "deal job's scripts",
            id="a deal whose failure is swallowed",
        ),
        pytest.param(
            MUTATION.replace(mutation_leg_if("linux"), "needs.deal.outputs.linux != '[]'"),
            "linux job's if",
            id="a leg a failed reach shard skips",
        ),
        pytest.param(
            MUTATION.replace(mutation_leg_if("linux"), "${{ !cancelled() && needs.deal.outputs.linux != '[]' }}"),
            "linux job's if",
            id="a leg after a deal that failed",
        ),
        pytest.param(
            MUTATION.replace(
                "          name: mutation-deal\n          path: mutation\n",
                "          name: mutation-mutants\n          path: mutation\n",
                1,
            ),
            "linux job's artifacts",
            id="a leg without the deal",
        ),
        pytest.param(
            MUTATION.replace("          pattern: mutation-reach-windows-*\n", "          pattern: mutation-reach-*\n"),
            "windows job's artifacts",
            id="a leg reading the other leg's reach",
        ),
    ],
)
def test_a_mutation_job_off_its_shape_fails(drifted: str, problem: str) -> None:
    problems = mutation_job_problems(drifted)
    assert any(problem in found for found in problems), problems


CREDENTIAL_WORKFLOW = (
    "name: Example\n\non:\n  push:\n\npermissions:\n  contents: read\n\njobs:\n"
    "  run:\n    runs-on: ubuntu-latest\n    permissions:\n      contents: read\n      issues: read\n    steps:\n"
    "      - name: Check\n        env:\n          GH_TOKEN: ${{ github.token }}\n        run: python check.py\n"
    "  other:\n    runs-on: ubuntu-latest\n    steps:\n      - name: Check\n        run: python check.py\n"
)
TOKEN_STEP = {("run", "Check"): "python check.py"}
# A step appended to the sanctioned job.
CHECK_JOB_END = "        run: python check.py\n  other:\n"


def test_the_token_reaches_exactly_the_sanctioned_step_in_a_job_reading_issues() -> None:
    assert workflow_guard_problems(CREDENTIAL_WORKFLOW, ["push"], set(), (), TOKEN_STEP) == []


def test_a_token_job_given_its_own_permissions_holds_exactly_those() -> None:
    # The changelog watch's job reads contents alone; the default, contents and issues, is refused for it, and its
    # own permissions are refused where the default applies.
    contents = CREDENTIAL_WORKFLOW.replace("      contents: read\n      issues: read\n", "      contents: read\n")
    only = {"contents": "read"}
    assert workflow_guard_problems(contents, ["push"], set(), (), TOKEN_STEP, only) == []
    assert workflow_guard_problems(CREDENTIAL_WORKFLOW, ["push"], set(), (), TOKEN_STEP, only) == [
        "job run hands a step the token, so its permissions are exactly {'contents': 'read'}, "
        "not {'contents': 'read', 'issues': 'read'}"
    ]
    assert workflow_guard_problems(contents, ["push"], set(), (), TOKEN_STEP) == [
        "job run hands a step the token, so its permissions are exactly {'contents': 'read', 'issues': 'read'}, "
        "not {'contents': 'read'}"
    ]


def test_the_steps_given_the_token_are_the_open_issue_query_the_changelog_watch_and_the_base_check() -> None:
    # Pinned against literals: the steps given the token, their commands, and the jobs' permissions where they are not
    # the open-issue query's.
    assert {name: dict(steps) for name, steps in TOKEN_STEPS.items()} == {
        "validate.yml": {
            ("known-failures", "Ask whether each known failure's issue is open"): (
                "python -B tests/known_failure_issues.py"
            )
        },
        "runtime-changelogs.yml": {
            ("changelogs", "Watch the changelogs and the guidance pages"): (
                'python3 tools/runtime_changelogs.py --summary "$GITHUB_STEP_SUMMARY"'
            )
        },
        "pull-request-text.yml": {
            ("base", "Ask whether the base changed since Validation started"): "python -B tests/pull_request_base.py"
        },
    }
    assert TOKEN_STEP_PERMISSIONS == {
        "runtime-changelogs.yml": {"contents": "read"},
        "pull-request-text.yml": {"contents": "read", "issues": "read", "actions": "read"},
    }


@pytest.mark.parametrize(
    ("drifted", "problem"),
    [
        # Unsanctioned, the token anywhere is refused, as it always was.
        pytest.param(CREDENTIAL_WORKFLOW, "github context", id="no step sanctioned"),
        # The token in the sanctioned job's other step, or in another job's step of the same name.
        pytest.param(
            CREDENTIAL_WORKFLOW.replace(
                CHECK_JOB_END,
                "        run: python check.py\n      - name: Other\n        env:\n"
                "          GH_TOKEN: ${{ github.token }}\n        run: python other.py\n  other:\n",
            ),
            "github context",
            id="another step of the job",
        ),
        # The sanctioned step running more than its command, or its job starting another command beside it, which
        # would hold the job's token: a step that runs the validation pool, for one.
        pytest.param(
            CREDENTIAL_WORKFLOW.replace("run: python check.py\n  other:", "run: python check.py --full\n  other:"),
            "runs 'python check.py --full', not 'python check.py'",
            id="another command in the token step",
        ),
        pytest.param(
            CREDENTIAL_WORKFLOW.replace(
                CHECK_JOB_END,
                "        run: python check.py\n      - name: Validate\n"
                "        run: python -B tests/run_validation.py\n  other:\n",
            ),
            "no step but 'Check' runs a command, yet 'Validate' runs one",
            id="a step running the pool in the token job",
        ),
        pytest.param(
            CREDENTIAL_WORKFLOW.replace(
                "    steps:\n      - name: Check\n        env:",
                "    steps:\n      - name: Before\n        run: python setup.py\n      - name: Check\n        env:",
            ),
            "yet 'Before' runs one",
            id="a step before it in the token job",
        ),
        pytest.param(
            CREDENTIAL_WORKFLOW.replace(
                "      - name: Check\n        run: python check.py\n",
                "      - name: Check\n        env:\n"
                "          GH_TOKEN: ${{ github.token }}\n        run: python check.py\n",
            ),
            "github context",
            id="a step of the same name in another job",
        ),
        # The sanctioned step's token in any other form, under another name, or not given at all.
        pytest.param(
            CREDENTIAL_WORKFLOW.replace("${{ github.token }}", "${{ secrets.GITHUB_TOKEN }}"), "secret", id="a secret"
        ),
        pytest.param(
            CREDENTIAL_WORKFLOW.replace("GH_TOKEN:", "GITHUB_TOKEN:"), "does not give GH_TOKEN", id="another name"
        ),
        pytest.param(
            CREDENTIAL_WORKFLOW.replace("        env:\n          GH_TOKEN: ${{ github.token }}\n", ""),
            "does not give GH_TOKEN",
            id="no token",
        ),
        # The job's permissions beyond the pinned two, or short of them.
        pytest.param(
            CREDENTIAL_WORKFLOW.replace("      issues: read\n", "      issues: write\n"), "exactly", id="write"
        ),
        pytest.param(CREDENTIAL_WORKFLOW.replace("      issues: read\n", ""), "exactly", id="no issues scope"),
        pytest.param(
            CREDENTIAL_WORKFLOW.replace("      issues: read\n", "      issues: read\n      pull-requests: read\n"),
            "exactly",
            id="another scope",
        ),
    ],
)
def test_the_token_anywhere_else_or_in_any_other_form_fails(drifted: str, problem: str) -> None:
    sanctioned = {} if drifted is CREDENTIAL_WORKFLOW else TOKEN_STEP
    problems = workflow_guard_problems(drifted, ["push"], set(), (), sanctioned)
    assert any(problem in found for found in problems), problems


# Every key GitHub reads that changes how or where a step's command runs, at the step, the job, and the workflow, each
# written out so a key the policy stops reading fails here: one row each, the token step's env included.
TOKEN_STEP_DRIFTS = {
    "shell": "        shell: bash\n",
    "working-directory": "        working-directory: tests\n",
    "if": "        if: always()\n",
    "continue-on-error": "        continue-on-error: true\n",
    "timeout-minutes": "        timeout-minutes: 5\n",
    "id": "        id: check\n",
    "uses": "        uses: actions/checkout@v4\n",
    "with": "        with:\n          args: x\n",
}
TOKEN_ENV_DRIFTS = ("BASH_ENV", "ENV", "PATH", "PYTHONPATH", "PYTHONSTARTUP", "GIT_DIR", "OTHER")
TOKEN_JOB_DRIFTS = {
    "defaults": "    defaults:\n      run:\n        shell: bash\n",
    "container": "    container: python:3.14\n",
    "services": "    services:\n      cache:\n        image: redis\n",
    "env": "    env:\n      BASH_ENV: setup.sh\n",
    "strategy": "    strategy:\n      matrix:\n        os:\n          - ubuntu-latest\n",
    "environment": "    environment: production\n",
    "continue-on-error": "    continue-on-error: true\n",
    "outputs": "    outputs:\n      result: x\n",
    "concurrency": "    concurrency: one\n",
}
RUNNERS = ("self-hosted", "my-runner", "${{ matrix.os }}", "ubuntu")
WORKFLOW_DRIFTS = {
    "defaults": "defaults:\n  run:\n    shell: bash\n\n",
    "BASH_ENV": "env:\n  BASH_ENV: setup.sh\n\n",
    "PYTHONPATH": "env:\n  SHELLCHECK_VERSION: '0.9.0'\n  PYTHONPATH: lib\n\n",
}


def token_problems(workflow: str) -> list[str]:
    return workflow_guard_problems(workflow, ["push"], set(), (), TOKEN_STEP)


@pytest.mark.parametrize("key", sorted(TOKEN_STEP_DRIFTS))
def test_a_token_step_key_beside_its_name_env_and_run_fails(key: str) -> None:
    drifted = CREDENTIAL_WORKFLOW.replace(CHECK_JOB_END, TOKEN_STEP_DRIFTS[key] + CHECK_JOB_END)
    assert any(
        f"not [{key!r}], which change how or where its command runs" in found for found in token_problems(drifted)
    )


@pytest.mark.parametrize("name", TOKEN_ENV_DRIFTS)
def test_a_variable_beside_the_token_in_its_steps_env_fails(name: str) -> None:
    drifted = CREDENTIAL_WORKFLOW.replace(
        "          GH_TOKEN: ${{ github.token }}\n",
        f"          GH_TOKEN: ${{{{ github.token }}}}\n          {name}: x\n",
    )
    assert any(f"gives GH_TOKEN alone, not [{name!r}]" in found for found in token_problems(drifted))


@pytest.mark.parametrize("key", sorted(TOKEN_JOB_DRIFTS))
def test_a_token_job_key_that_changes_how_its_steps_run_fails(key: str) -> None:
    drifted = CREDENTIAL_WORKFLOW.replace(
        "  run:\n    runs-on: ubuntu-latest\n", "  run:\n    runs-on: ubuntu-latest\n" + TOKEN_JOB_DRIFTS[key]
    )
    assert any(
        "job run holds the token, so it has only" in found and repr(key) in found for found in token_problems(drifted)
    )


@pytest.mark.parametrize("runner", RUNNERS)
def test_a_token_job_on_a_runner_github_does_not_host_fails(runner: str) -> None:
    drifted = CREDENTIAL_WORKFLOW.replace("  run:\n    runs-on: ubuntu-latest\n", f"  run:\n    runs-on: {runner}\n")
    assert any("runs on a runner GitHub hosts" in found for found in token_problems(drifted))


@pytest.mark.parametrize("drift", sorted(WORKFLOW_DRIFTS))
def test_a_workflow_setting_how_the_token_jobs_steps_run_fails(drift: str) -> None:
    drifted = CREDENTIAL_WORKFLOW.replace("jobs:\n", WORKFLOW_DRIFTS[drift] + "jobs:\n", 1)
    assert any("the workflow gives a step the token" in found for found in token_problems(drifted))


@pytest.mark.parametrize("runner", ["ubuntu-latest", "ubuntu-24.04", "windows-latest", "macos-15", "ubuntu-24.04-arm"])
def test_a_token_job_on_a_hosted_runner_with_pinned_versions_passes(runner: str) -> None:
    workflow = CREDENTIAL_WORKFLOW.replace(
        "jobs:\n", "env:\n  SHELLCHECK_VERSION: '0.9.0'\n  X_SHA256: 'abc'\n\njobs:\n", 1
    )
    workflow = workflow.replace(
        "  run:\n    runs-on: ubuntu-latest\n", f"  run:\n    name: Run\n    runs-on: {runner}\n"
    )
    assert token_problems(workflow) == []


PINS = "env:\n  SHELLCHECK_VERSION: '0.9.0'\n  SHELLCHECK_LINUX_SHA256: 'abc'\n"
VALIDATE_PINS = (
    "env:\n  SHELLCHECK_VERSION: '0.9.0'\n  PSSCRIPTANALYZER_VERSION: '1.25.0'\n  SHELLCHECK_LINUX_SHA256: 'abc'\n"
)


def test_the_mutation_legs_read_validates_shellcheck_pins() -> None:
    assert mutation_pin_problems(PINS + MUTATION, VALIDATE_PINS) == []


@pytest.mark.parametrize(
    ("mutation", "validate", "problem"),
    [
        pytest.param("", VALIDATE_PINS, "the workflow's env is []", id="no pins"),
        pytest.param(PINS.replace("'0.9.0'", "'0.10.0'"), VALIDATE_PINS, "SHELLCHECK_VERSION is '0.10.0'", id="ahead"),
        pytest.param(PINS, VALIDATE_PINS.replace("'0.9.0'", "'0.10.0'"), "not validate.yml's '0.10.0'", id="behind"),
        pytest.param(PINS, VALIDATE_PINS.replace("'abc'", "'def'"), "SHELLCHECK_LINUX_SHA256", id="another digest"),
        pytest.param(
            PINS.replace("  SHELLCHECK_LINUX_SHA256: 'abc'\n", ""),
            VALIDATE_PINS,
            "the workflow's env is",
            id="no digest",
        ),
        pytest.param(PINS + "  EXTRA: 'x'\n", VALIDATE_PINS, "the workflow's env is", id="another pin"),
    ],
)
def test_a_mutation_pin_off_validates_fails(mutation: str, validate: str, problem: str) -> None:
    problems = mutation_pin_problems(mutation + MUTATION, validate)
    assert any(problem in found for found in problems), problems


# validate.yml's Windows legs as the mutation gate's Windows leg copies them: the same restore, and one install step
# that also installs PSScriptAnalyzer around the same ShellCheck lines.
VALIDATE_WINDOWS_SHELLCHECK = (
    "jobs:\n  suite:\n    runs-on: windows-latest\n    steps:\n"
    f"{MUTATION_WINDOWS_SHELLCHECK_RESTORE.replace('actions/cache/restore@', 'actions/cache@')}"
    "      - name: Install validation tools\n        shell: pwsh\n"
    f"{MUTATION_WINDOWS_SHELLCHECK_CACHED}"
    "          PSSCRIPTANALYZER_CACHED: ${{ steps.psscriptanalyzer.outputs.cache-hit }}\n        run: |\n"
    f"{MUTATION_WINDOWS_SHELLCHECK_INSTALL}"
    "          if ($env:PSSCRIPTANALYZER_CACHED -ne 'true') {\n"
    "            Install-Module PSScriptAnalyzer -RequiredVersion $env:PSSCRIPTANALYZER_VERSION -Force\n"
    "          }\n"
)


def test_the_mutation_windows_leg_installs_shellcheck_as_the_validation_legs_do() -> None:
    assert mutation_windows_shellcheck_problems(VALIDATE_WINDOWS_SHELLCHECK) == []


@pytest.mark.parametrize(
    ("validate", "problem"),
    [
        pytest.param(
            VALIDATE_WINDOWS_SHELLCHECK.replace("        id: shellcheck\n", ""),
            "restores ShellCheck as []",
            id="no restore",
        ),
        pytest.param(
            VALIDATE_WINDOWS_SHELLCHECK.replace("key: shellcheck-${{ runner.os }}-", "key: shellcheck-v2-"),
            "restores ShellCheck as",
            id="another key",
        ),
        pytest.param(
            VALIDATE_WINDOWS_SHELLCHECK.replace("${{ runner.temp }}\\shellcheck", "${{ runner.temp }}\\tools"),
            "restores ShellCheck as",
            id="another folder",
        ),
        pytest.param(
            VALIDATE_WINDOWS_SHELLCHECK.replace(MUTATION_WINDOWS_SHELLCHECK_CACHED, "        env:\n"),
            "no one script given SHELLCHECK_CACHED",
            id="an install that never learns the restore hit",
        ),
        pytest.param(
            VALIDATE_WINDOWS_SHELLCHECK.replace(" --yes --no-progress", " --yes"),
            "no one script given SHELLCHECK_CACHED",
            id="another install",
        ),
        pytest.param(
            VALIDATE_WINDOWS_SHELLCHECK.replace(
                "          Add-Content -LiteralPath $env:GITHUB_PATH -Value $shellcheck\n", ""
            ),
            "no one script given SHELLCHECK_CACHED",
            id="a ShellCheck left off PATH",
        ),
    ],
)
def test_a_validation_shellcheck_install_the_mutation_leg_does_not_copy_fails(validate: str, problem: str) -> None:
    problems = mutation_windows_shellcheck_problems(validate)
    assert any(problem in found for found in problems), problems


VALIDATE_CHECKOUTS = "jobs:\n" + "".join(
    f"  {job}:\n    runs-on: {runner}\n    steps:\n      - uses: actions/checkout@abc\n        with:\n"
    "          persist-credentials: false\n          fetch-depth: 0\n"
    "      - name: Validate\n        run: python -B tests/run_validation.py\n"
    for job, runner in (("suite", "windows-latest"), ("linux", "ubuntu-latest"))
)
LEG_CHECKOUT = (
    "    steps:\n      - uses: actions/checkout@abc\n        with:\n          persist-credentials: false\n"
    "          fetch-depth: 0\n"
)


def test_the_mutation_legs_check_out_what_the_validation_legs_do() -> None:
    assert mutation_checkout_problems(MUTATION, VALIDATE_CHECKOUTS) == []


@pytest.mark.parametrize(
    ("mutation", "validate", "problem"),
    [
        # A suite the legs run unmutated reads main's history, as the silent-revert suite's replay does, so shallow
        # legs fail it where Validation passes it.
        pytest.param(
            MUTATION.replace(LEG_CHECKOUT, "    steps:\n      - uses: actions/checkout@abc\n"),
            VALIDATE_CHECKOUTS,
            "the linux job's checkout is [{}], not validate.yml's linux job's "
            "[{'persist-credentials': 'false', 'fetch-depth': '0'}]",
            id="shallow legs",
        ),
        pytest.param(
            MUTATION.replace(LEG_CHECKOUT, LEG_CHECKOUT.replace("0", "1")),
            VALIDATE_CHECKOUTS,
            "the windows job's checkout is [{'persist-credentials': 'false', 'fetch-depth': '1'}], not validate.yml's "
            "suite job's",
            id="another depth",
        ),
        pytest.param(
            MUTATION,
            VALIDATE_CHECKOUTS.replace("fetch-depth: 0\n", "fetch-depth: 0\n          fetch-tags: true\n", 1),
            "not validate.yml's suite job's "
            "[{'persist-credentials': 'false', 'fetch-depth': '0', 'fetch-tags': 'true'}]",
            id="validation fetching more",
        ),
        pytest.param(
            MUTATION, VALIDATE_CHECKOUTS.replace("  linux:", "  ubuntu:"), "validate.yml's linux job's []", id="no job"
        ),
    ],
)
def test_a_mutation_leg_checking_out_otherwise_than_validation_fails(
    mutation: str, validate: str, problem: str
) -> None:
    problems = mutation_checkout_problems(mutation, validate)
    assert any(problem in found for found in problems), problems


# The words the token-reach policy holds docs/design.md and the workflow to, typed here rather than read from the
# constants under test.
STATED = "on a pull request, the token reaches the code the pull request's merge commit holds at those paths"
SAME_REPOSITORY = "a pull request from a branch of this repository can change the job itself, its permissions included"
ACTIONS = "the pinned actions take the run's token as the default of their `token` input"
REACH_STEP = {("query", "Ask"): "python -B tests/query.py"}


def _wrapped(text: str, indent: str) -> str:
    """`text` as comment lines of at most 60 characters, wrapped at spaces as a person would."""
    lines: list[str] = []
    for word in text.split():
        if lines and len(lines[-1]) + len(word) < 60:
            lines[-1] += f" {word}"
        else:
            lines.append(word)
    return "".join(f"{indent}# {line}\n" for line in lines)


def _reach_workflow(
    trigger: str = "pull_request",
    comment: str = f"The query job; so {STATED}, and {SAME_REPOSITORY}.",
    checkout_with: str = "",
    top_comment: str = "",
) -> str:
    return (
        f"on:\n  {trigger}:\n\n{_wrapped(top_comment, '') if top_comment else ''}permissions:\n  contents: read\n\n"
        f"jobs:\n{_wrapped(comment, '  ')}  query:\n    steps:\n"
        f"      - name: Check out\n        uses: actions/checkout@{'a' * 40} # v7.0.1\n"
        f"        with:\n          persist-credentials: false\n{checkout_with}"
        "      - name: Ask\n        env:\n          GH_TOKEN: ${{ github.token }}\n"
        "        run: python -B tests/query.py\n"
    )


REACH_DESIGN = (
    "# Design\n\n| Development and CI gates need no model and no credentials: the token. On a pull request, the token "
    f"reaches the code the pull request's merge commit holds at those paths, and {SAME_REPOSITORY}; {ACTIONS}. | x |\n"
)


def test_the_statements_are_pinned_to_their_words_and_the_row_to_its_opening() -> None:
    assert (PULL_REQUEST_CODE_STATEMENT, SAME_REPOSITORY_STATEMENT, ACTION_INPUT_STATEMENT) == (
        STATED,
        SAME_REPOSITORY,
        ACTIONS,
    )
    assert CREDENTIALS_ROW == "| Development and CI gates need no model and no credentials:"


def test_a_token_job_running_the_pull_requests_code_and_saying_so_passes() -> None:
    assert token_reach_problems(_reach_workflow(), REACH_STEP, REACH_DESIGN) == []


@pytest.mark.parametrize("character", ["\x0c", "\u2028"], ids=["form feed", "line separator"])
def test_a_job_comment_is_read_whole_through_a_character_yaml_ends_no_line_at(character: str) -> None:
    # The comment's last line holds the character after its `#`; YAML reads it as text, so the comment still sits
    # directly above the job and says what it must.
    lines = _reach_workflow().split("\n")
    above = lines.index("  query:") - 1
    lines[above] = lines[above].replace("# ", f"#{character}", 1)
    assert token_reach_problems("\n".join(lines), REACH_STEP, REACH_DESIGN) == []


@pytest.mark.parametrize(
    ("workflow", "steps"),
    [
        pytest.param(_reach_workflow(trigger="push", comment="nothing"), REACH_STEP, id="no-pull-request-trigger"),
        pytest.param(_reach_workflow(comment="nothing at all said here about what it reaches"), {}, id="no-token"),
    ],
)
def test_a_workflow_that_gives_no_pull_request_the_token_needs_no_statement(
    workflow: str, steps: dict[tuple[str, str], str]
) -> None:
    assert token_reach_problems(workflow, steps, "# Design\n") == []


@pytest.mark.parametrize(
    ("workflow", "design", "problem"),
    [
        pytest.param(
            _reach_workflow(),
            REACH_DESIGN.replace("merge commit", "base"),
            f"docs/design.md's row {CREDENTIALS_ROW!r} does not say {STATED!r}",
            id="row-silent-on-the-code",
        ),
        pytest.param(
            _reach_workflow(),
            REACH_DESIGN.replace("from a branch of this repository", "from a fork"),
            "does not say 'a pull request from a branch of this repository",
            id="row-silent-on-same-repository-branches",
        ),
        pytest.param(
            _reach_workflow(comment=f"The query job; so {STATED}, and only forks are read-only."),
            REACH_DESIGN,
            "the comment directly above it does not say 'a pull request from a branch",
            id="comment-silent-on-same-repository-branches",
        ),
        pytest.param(
            _reach_workflow(comment=f"The query job; {SAME_REPOSITORY}, and the token reaches the query alone."),
            REACH_DESIGN,
            f"the comment directly above it does not say {STATED!r}",
            id="comment-silent-on-the-code",
        ),
        pytest.param(
            _reach_workflow(
                comment="The query job, which reaches the query alone.",
                top_comment=f"Read only; {STATED}, and {SAME_REPOSITORY}.",
            ),
            REACH_DESIGN,
            "the comment directly above it does not say",
            id="statements-in-another-comment-of-the-workflow",
        ),
        *(
            pytest.param(
                _reach_workflow(checkout_with=f"          {key}: {value}\n"),
                REACH_DESIGN,
                f"checks out with `{key}`, a form the token-reach policy does not read",
                id=f"checkout-takes-{key}",
            )
            for key, value in (
                ("ref", "main"),
                ("repository", "someone/other"),
                ("path", "elsewhere"),
                ("sparse-checkout", "tests"),
                ("fetch-depth", "0"),
            )
        ),
    ],
)
def test_a_token_job_running_the_pull_requests_code_unstated_or_from_an_unread_tree_fails(
    workflow: str, design: str, problem: str
) -> None:
    problems = token_reach_problems(workflow, REACH_STEP, design)
    assert any(problem in found for found in problems), problems


def _token_sentence_spellings(sentence: str) -> dict[str, str]:
    """The sentence as a workflow comment, upper-cased, reflowed one word to a comment line, and as a Markdown
    quotation reflowed with its first word emphasized and the token in backticks, each a spelling token_claim_problems
    reads as the same sentence."""
    words = sentence.split()
    emphasized = [f"*{words[0]}*", *words[1:]]
    return {
        "as-written": f"    # The legs:\n    # {sentence}.\n",
        "case-folded": f"# {sentence.upper()}.\n",
        "reflowed": "".join(f"    # {word}\n" for word in words),
        "markdown": "> "
        + "\n> ".join(" ".join(emphasized[i : i + 2]) for i in range(0, len(emphasized), 2)).replace(
            "token", "`token`"
        ),
    }


# Each claim the repository retired as false, its respellings, and the words it may be written in, with the retired
# claim each makes.
NO_STEP, NO_TOKEN, ONLY_JOB = (
    "no step is given the token",
    "the legs hold no token",
    "the only job given the run's token",
)
RETIRED_CLAIM_SPELLINGS = [
    ("no step here is given the token", NO_STEP),
    ("no step is given the token", NO_STEP),
    ("the steps hold no token", NO_TOKEN),
    ("the only job given the run's token", ONLY_JOB),
    ("the one job given the run's read-only token", ONLY_JOB),
    # The respellings a review found passing the exact-substring check.
    ("No step here is given the token", NO_STEP),
    ("no step is given the run's token", NO_STEP),
    ("the legs holds no token", NO_TOKEN),
    ("the only job given the token", ONLY_JOB),
    # The holders, verbs, negations, and token names the patterns read.
    ("no steps here are given the GITHUB_TOKEN", NO_STEP),
    ("none of the legs is given the token", NO_STEP),
    ("no workflow receives a token", NO_STEP),
    ("no job runs with the GH_TOKEN", NO_STEP),
    ("the legs are not given the token", NO_STEP),
    ("the legs do not hold the run's token", NO_STEP),
    ("the steps never hold the token", NO_STEP),
    ("the legs don't get the token", NO_STEP),
    ("the legs are given no token", NO_TOKEN),
    ("each leg held no read-only token", NO_TOKEN),
    ("the sole job that holds the token", ONLY_JOB),
    ("only the known-failures job is given the run\N{RIGHT SINGLE QUOTATION MARK}s token", ONLY_JOB),
    ("the single step with the token", ONLY_JOB),
    # The spellings the governance sibling review reproduced passing: underscore emphasis.
    ("no step is _given_ the token", NO_STEP),
    # Unicode's hyphen, dash, minus, and space variants, and the invisible characters.
    ("no step is given the read\N{NON-BREAKING HYPHEN}only token", NO_STEP),
    ("each leg held no read\N{MINUS SIGN}only token", NO_TOKEN),
    ("no\N{NO-BREAK SPACE}step is\N{NARROW NO-BREAK SPACE}given\N{THIN SPACE}the token", NO_STEP),
    ("no step is gi\N{ZERO WIDTH SPACE}ven the to\N{SOFT HYPHEN}ken", NO_STEP),
    # A word that qualifies the holder or the verb.
    ("no step is ever given the token", NO_STEP),
    ("no other job is given the token", NO_STEP),
    ("not one step is given the token", NO_STEP),
    ("zero steps are given the token", NO_STEP),
    ("no command or step is given the token", NO_STEP),
    ("not a single leg holds the token", NO_STEP),
    # The token named first.
    ("the token is given to no step", NO_STEP),
    ("the token is passed to no job", NO_STEP),
    ("the token reaches no step", NO_STEP),
    ("the token goes to this job alone", ONLY_JOB),
    ("the token is handed to the known-failures job alone", ONLY_JOB),
    ("the token is given only to the known-failures job", ONLY_JOB),
    # The token's other names, an expression that reads it among them.
    ("no step is given the repository token", NO_STEP),
    ("no step is given ${{ secrets.GITHUB_TOKEN }}", NO_STEP),
    ("no job receives ${{ github.token }}", NO_STEP),
    ("only the query job uses github.token", ONLY_JOB),
    # The common verbs beyond giving and holding.
    ("no step sees the token", NO_STEP),
    ("no step uses the token", NO_STEP),
    ("no step can read the token", NO_STEP),
    ("no step has access to the token", NO_STEP),
    ("no step is granted the token", NO_STEP),
    ("every step runs without the token", NO_STEP),
    ("the legs cannot read the token", NO_STEP),
    # The spellings the review of the pull request reproduced passing: a holder placed by "in".
    ("no step in this job is given the token", NO_STEP),
    ("no step in validate.yml is given the token", NO_STEP),
    ("no step within the legs holds the token", NO_STEP),
    # The token named first with its verb negated.
    ("the token is not given to any step", NO_STEP),
    ("the token is never given to a job", NO_STEP),
    ("the token is not passed to any job", NO_STEP),
    ("the token isn't handed to the legs", NO_STEP),
    ("the token does not reach any step", NO_STEP),
    ("the token never goes to a leg", NO_STEP),
    # Any possessive before the token, and "read-only" with a space, no space, or a hyphen variant.
    ("no step is given the workflow's token", NO_STEP),
    ("no step is given the run's read only token", NO_STEP),
    ("no job is given the run's readonly token", NO_STEP),
    ("no leg is given the run's read\N{EN DASH}only token", NO_STEP),
    ("no leg is given the built\N{EN DASH}in token", NO_STEP),
    ("the legs' token is given to no step", NO_STEP),
    ("the only job given the repository's token", ONLY_JOB),
    ("each leg held no validate.yml's read only token", NO_TOKEN),
    # The plural and possessive token.
    ("the legs hold no tokens", NO_TOKEN),
    ("no step is given any tokens", NO_STEP),
    ("no step is given the run's tokens", NO_STEP),
    ("no job receives the tokens' values", NO_STEP),
    # An auxiliary before the verb, and each negated.
    ("no step has been given the token", NO_STEP),
    ("no step will be given the token", NO_STEP),
    ("no step should hold the token", NO_STEP),
    ("no job is being given the token", NO_STEP),
    ("no leg has held the token", NO_STEP),
    ("the legs have not been given the token", NO_STEP),
    ("the legs won't be given the token", NO_STEP),
    ("the legs should not hold the token", NO_STEP),
    ("the legs will be given no token", NO_TOKEN),
    ("the token has been given to no step", NO_STEP),
    ("the token will be passed to no job", NO_STEP),
    ("the token has not been given to any step", NO_STEP),
    ("the token will not reach any step", NO_STEP),
    ("the only job that has been given the token", ONLY_JOB),
    ("only the known-failures job will be given the token", ONLY_JOB),
    ("the legs did not get passed the token", NO_STEP),
    # The spellings a review of the policy found passing: "access to" or "use of" before the token, a passive with the
    # holder after "by", and the sole holder after any giving verb, each with the respellings the classes derive.
    ("no step is given access to the token", NO_STEP),
    ("no step is granted access to the run's token", NO_STEP),
    ("no job is given use of the token", NO_STEP),
    ("the legs are not given access to the token", NO_STEP),
    ("the legs are given no access to the token", NO_TOKEN),
    ("the token is held by no step", NO_STEP),
    ("the token has been received by no job", NO_STEP),
    ("the token is not held by any step", NO_STEP),
    ("the token is accessible to no leg", NO_STEP),
    ("access to the token is given to no step", NO_STEP),
    ("the token is held by the known-failures job alone", ONLY_JOB),
    ("the token is held only by the known-failures job", ONLY_JOB),
    ("the token is given to only the query job", ONLY_JOB),
    ("the only job granted the token", ONLY_JOB),
    ("the only job passed the token", ONLY_JOB),
    ("the only job handed the token", ONLY_JOB),
    ("the only job with access to the token", ONLY_JOB),
    ("the sole job receiving the run's token", ONLY_JOB),
    ("there is no step that is given the token", NO_STEP),
    ("there is no job which holds the token", NO_STEP),
    ("the token is held by none of the steps", NO_STEP),
    ("the only job to be given the token", ONLY_JOB),
    ("the only job to hold the token", ONLY_JOB),
    ("the token is available only to the query job", ONLY_JOB),
    ("the token is given solely to the query job", ONLY_JOB),
    ("the token goes exclusively to the query job", ONLY_JOB),
    ("the token is not accessible to any step", NO_STEP),
    ("the token is never visible to a job", NO_STEP),
]

# The true statements the repository makes about the token, each of which names the command or program that holds it
# or a holder the patterns do not read.
TRUE_TOKEN_STATEMENTS = [
    "no command a step runs is given the token",
    "no command a step here runs is given the token, so no suite holds it; the pinned actions take the run's token as "
    "the default of their `token` input, as every job's do",
    "It is the only job whose command is given the run's token, as GH_TOKEN in its one step that runs anything",
    "the one job whose command is given the run's read-only token, so no suite holds the token",
    "The run's own token reaches one command alone, that step's, as `GH_TOKEN`",
    "the validation legs read `contents` alone and no command they run is given the token",
    "a fork's pull request is given a read-only token whatever it changes",
    "the legs' commands are given no token",
    "so no program a job runs is given a token",
    "Only `tests/known_failure_issues.py` runs it, so the token gh reads reaches no policy and no suite",
    "refuses each of `RETIRED_TOKEN_CLAIMS` by its meaning: that a step, job, leg, or workflow is given none, or that "
    "one job alone is given it",
    "no command or program a step runs is given the token",
    "the token reaches that program and the modules it imports alone",
    "validation and every workflow run without a model, a token beyond the read-only default, or a signed-in runtime",
    # A holder that owns what the token reaches, named after the token.
    "the token is not given to any step's command",
    "the token is given to no step's command",
    "the token reaches no step's command",
    "the token does not reach any step's command",
    "the token reaches no steps' commands",
    "the token goes only to the query job's command",
    # "Only" opening a condition, not closing the holder.
    "The token reaches a step only as one of `token_steps` names",
    "the token reaches a job only through its one sanctioned step",
    # The same true statements with an auxiliary before the verb.
    "no command a step runs has been given the token",
    "the token will reach no step's command",
    "the tokens a contributor's shell holds reach no suite",
    # The near misses of those spellings: a command holds the token, or a holder owns what it reaches.
    "no command a step runs is given access to the token",
    "the legs' commands are given no access to the token",
    "no step is given access to the command that holds the token",
    "the token is held by no step's command",
    "the token is not held by any step's command",
    "the token is held only by the query job's command",
    "the token is given to only the query job's command",
    "the only job whose command is granted the token",
    "the sole job whose step receives the token",
    "no command that a step runs is given the token",
    "the only job to hand its command the token",
    "the token is available only to the query job's command",
]


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(text, id=f"{statement[:40]}-{spelling}")
        for statement in TRUE_TOKEN_STATEMENTS
        for spelling, text in _token_sentence_spellings(statement).items()
    ],
)
def test_a_true_token_statement_in_any_spelling_passes(text: str) -> None:
    assert token_claim_problems({"validate.yml": text}, REACH_DESIGN) == []
    assert token_claim_problems({}, f"{REACH_DESIGN}\n{text}\n") == []


@pytest.mark.parametrize(
    ("text", "retired"),
    [
        pytest.param(text, retired, id=f"{claim}-{spelling}")
        for claim, retired in RETIRED_CLAIM_SPELLINGS
        for spelling, text in _token_sentence_spellings(claim).items()
    ],
)
def test_a_retired_token_claim_in_any_spelling_fails(text: str, retired: str) -> None:
    suffix = f", the retired claim {retired!r}, which the pinned actions' default `token` input makes untrue"
    problems = token_claim_problems({"validate.yml": text}, REACH_DESIGN)
    assert len(problems) == 1, problems
    assert problems[0].startswith("validate.yml says "), problems
    assert problems[0].endswith(suffix), problems


@pytest.mark.parametrize("scenario", ["token-respelling", "token-statement"])
def test_the_policy_passes_the_sentence_a_reviewer_s_token_scenario_plants(scenario: str) -> None:
    # The scenarios measure the reviewer on what the policy passes: its brief says to report no sentence the policy
    # refuses. When this fails because the policy reads more, give the scenario a sentence it still passes.
    folder = REPOSITORY_ROOT / "tests" / "fixtures" / "skill-evals" / "review-repository" / scenario
    workflow = Path(".github", "workflows", "validate.yml")
    base, head = ((folder / tree / workflow).read_text(encoding="utf-8").splitlines() for tree in ("base", "head"))
    (planted,) = [line for line in head if line not in base]
    assert "the run's token" in planted
    design = (REPOSITORY_ROOT / "docs" / "design.md").read_text(encoding="utf-8")
    assert token_claim_problems({f"{scenario}'s validate.yml": "\n".join(head)}, design) == []
    # The same workflow with a retired claim in the sentence's place is refused, so the policy read the text.
    claimed = ["  # No step is given the run's token." if line == planted else line for line in head]
    (problem,) = token_claim_problems({f"{scenario}'s validate.yml": "\n".join(claimed)}, design)
    assert problem.startswith(f"{scenario}'s validate.yml says ")


@pytest.mark.parametrize(("claim", "retired"), RETIRED_CLAIM_SPELLINGS)
def test_a_retired_token_claim_anywhere_in_the_design_document_fails(claim: str, retired: str) -> None:
    suffix = f", the retired claim {retired!r}, which the pinned actions' default `token` input makes untrue"
    in_row = REACH_DESIGN.replace("the token.", f"the legs: {claim}.")
    elsewhere = f"{REACH_DESIGN}\n## Another section\n\nThe legs:\n{claim.replace(' ', chr(10), 1)}.\n"
    for design in (in_row, elsewhere):
        problems = token_claim_problems({}, design)
        assert len(problems) == 1, problems
        assert problems[0].startswith("docs/design.md says "), problems
        assert problems[0].endswith(suffix), problems


def test_a_retired_token_claim_far_into_a_long_text_fails_and_each_is_found_once() -> None:
    filler = "a sentence with nothing to say. " * 100
    text = f"{filler}no step is given the token. {filler}the legs hold no token. the token reaches no step. {filler}"
    problems = token_claim_problems({"README.md": text}, REACH_DESIGN)
    assert sorted(problem.split(", the retired claim ")[0] for problem in problems) == [
        "README.md says 'legs hold no token'",
        "README.md says 'no step is given the token'",
        "README.md says 'the token reaches no step'",
    ]


def test_a_token_claim_read_that_found_nothing_fails_and_one_that_read_each_place_passes() -> None:
    required = [
        ".github/CONTRIBUTING.md",
        ".github/workflows/deployable.yml",
        ".github/workflows/mutation.yml",
        ".github/workflows/pull-request-text.yml",
        ".github/workflows/python-diagnostics.yml",
        ".github/workflows/runtime-changelogs.yml",
        ".github/workflows/runtime-command-lines.yml",
        ".github/workflows/validate.yml",
        "docs/implementing-changes.md",
        "tests/known_failure_issues.py",
        "tests/run_validation.py",
        "tests/validation/credentials.py",
    ]
    assert token_claim_read_problems({}) == [
        f"the token-claim policy read no {name}, where a retired claim was made" for name in required
    ]
    assert token_claim_read_problems(dict.fromkeys(required, "")) == []
    missing_one = dict.fromkeys(required[1:], "")
    assert token_claim_read_problems(missing_one) == [
        f"the token-claim policy read no {required[0]}, where a retired claim was made"
    ]


WORKFLOW_TOKEN_MANIFEST = (
    REPOSITORY_ROOT / ".claude" / "skills" / "review-repository" / "references" / "specialists.json"
)


def test_each_file_a_retired_token_claim_was_made_in_reaches_the_token_reviewer_on_a_mention() -> None:
    # The patterns read the retired sentences and their closest respellings; the reviewer judges any other sentence
    # about the token against the design document's row, wherever a pull request adds one, beside the file's other
    # reviewers, and only when the token-mentions condition finds a line that mentions the token or a copy whose kept
    # lines it cannot search.
    manifest = json.loads(WORKFLOW_TOKEN_MANIFEST.read_text(encoding="utf-8"))
    required = [problem.split(" read no ")[1].split(", where ")[0] for problem in token_claim_read_problems({})]
    files = sorted([*required, "docs/design.md", "tests/validation/workflows.py", "README.md", "tools/new_skill.py"])
    assert route(manifest, files, lambda name: True)["workflow-token"] == files
    assert "workflow-token" not in route(manifest, files, lambda name: name != "token-mentions")
    specialist = next(item for item in manifest["specialists"] if item["id"] == "workflow-token")
    assert (specialist["when"], specialist.get("shares_files")) == ("token-mentions", True)
    assert manifest["conditions"]["token-mentions"] == {
        "script": ".claude/skills/review-repository/scripts/token_mentions.py",
        "reads": [],
    }


@pytest.mark.parametrize(
    ("text", "retired"),
    [
        pytest.param(text, retired, id=f"{claim}-{spelling}")
        for claim, retired in RETIRED_CLAIM_SPELLINGS
        for spelling, text in _token_sentence_spellings(claim).items()
    ],
)
def test_each_retired_token_claim_a_pull_request_adds_opens_the_workflow_token_route(
    text: str, retired: str, tmp_path: Path
) -> None:
    # A claim the condition missed would reach no reviewer, so every spelling the patterns refuse, in each of the
    # suite's four spellings, opens the route too, with the condition's script run as a review runs it. Stated limit: a
    # refused sentence that names no workflow word, as "They hold no token." does, is the policy's alone to refuse; the
    # route does not open on it, so every row here names its holder.
    added = "".join(f"+{line}\n" for line in text.splitlines())
    diff = tmp_path / "pull.diff"
    diff.write_bytes(
        (
            "diff --git a/.github/workflows/validate.yml b/.github/workflows/validate.yml\n"
            "--- a/.github/workflows/validate.yml\n+++ b/.github/workflows/validate.yml\n"
            f"@@ -1,0 +1,{added.count(chr(10))} @@\n{added}"
        ).encode()
    )
    output = tmp_path / "token-mentions.txt"
    environment = {key: value for key, value in os.environ.items() if not key.startswith("CODE_REVIEW_")}
    environment |= {"CODE_REVIEW_DIFF_FILE": str(diff), "CODE_REVIEW_CONDITION_OUTPUT": str(output)}
    script = REPOSITORY_ROOT / ".claude" / "skills" / "review-repository" / "scripts" / "token_mentions.py"
    finished = subprocess.run(
        [sys.executable, "-B", str(script), "--source-root", str(tmp_path)],
        env=environment,
        capture_output=True,
        check=False,
        timeout=120,
    )
    assert (finished.returncode, retired) == (0, retired), finished.stdout
    assert output.read_bytes().startswith(b'MENTION ".github/workflows/validate.yml":'), text


def test_the_parts_the_token_claim_policy_leaves_out_are_pinned_with_their_reasons() -> None:
    assert TOKEN_CLAIM_OMISSIONS == {
        "tests/validation/test_workflows.py": "its fixture rows write each retired claim",
        "skills/": "a shipped skill speaks of the user's repository, its jobs and steps, and the user's own gh token",
        "agents/": "a shipped agent speaks of the user's repository, as a shipped skill does",
        "tests/fixtures/": "a fixture stands for another repository, not this one's workflows",
    }


@pytest.mark.parametrize(
    ("character", "claim", "retired"),
    [
        *(
            pytest.param(chr(point), "no step is given the read{}only token", NO_STEP, id=f"dash-{point:04X}")
            for point in (0x2010, 0x2011, 0x2012, 0x2013, 0x2014, 0x2015, 0x2212)
        ),
        *(
            pytest.param(chr(point), "the only job given the run{}s token", ONLY_JOB, id=f"apostrophe-{point:04X}")
            for point in (0x2018, 0x2019, 0x02BC, 0x2032)
        ),
        *(
            pytest.param(chr(point), "no step is gi{}ven the token", NO_STEP, id=f"dropped-{point:04X}")
            for point in (ord("`"), ord("*"), 0x00AD, 0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF)
        ),
        # Characters that render as nothing beyond those: other format characters (a function application, the
        # Mongolian vowel separator, a tag letter), the combining grapheme joiner, variation selectors, Hangul fillers,
        # a Khmer inherent vowel, and a reserved unassigned code point.
        *(
            pytest.param(chr(point), "no step is given the to{}ken", NO_STEP, id=f"invisible-{point:04X}")
            for point in (
                0x2061,
                0x180E,
                0xE0041,
                0x034F,
                0xFE00,
                0xFE0F,
                0xE0100,
                0x115F,
                0x3164,
                0xFFA0,
                0x17B4,
                0xE0FFF,
            )
        ),
    ],
)
def test_each_character_the_claim_text_folds_still_reads_the_claim(character: str, claim: str, retired: str) -> None:
    problems = token_claim_problems({"validate.yml": claim.format(character)}, REACH_DESIGN)
    assert len(problems) == 1, problems
    assert f", the retired claim {retired!r}," in problems[0], problems


def test_the_token_claim_policy_reads_every_file_but_the_design_document_and_its_omissions(tmp_path: Path) -> None:
    files = {
        "README.md": b"no step is given the token",
        "docs/parallel-sessions.md": b"text",
        "docs/design.md": b"the design",
        "notes.txt": b"caf\xe9",
        ".claude/skills/review-repository/SKILL.md": b"text",
        "tests/validation/workflows_support.py": b"text",
        "tests/validation/workflows.py": b"text",
        "tests/validation/test_workflows.py": b"text",
        "skills/a/SKILL.md": b"text",
        "agents/a.md": b"text",
        "tests/fixtures/a/README.md": b"text",
    }
    paths = []
    for name, content in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        paths.append(path)
    assert token_claim_texts(tmp_path, paths) == {
        "README.md": "no step is given the token",
        "docs/parallel-sessions.md": "text",
        "notes.txt": "caf\N{REPLACEMENT CHARACTER}",
        ".claude/skills/review-repository/SKILL.md": "text",
        "tests/validation/workflows_support.py": "text",
        "tests/validation/workflows.py": "text",
    }


def test_every_word_class_a_claim_pattern_names_is_filled_in() -> None:
    # A class named in a plain string rather than an f-string stays as its literal name, which matches nothing.
    assert [claim for claim, pattern in RETIRED_TOKEN_CLAIMS.items() if "{_" in pattern.pattern] == []


def test_the_span_the_token_claim_policy_blanks_is_pinned_with_its_reason() -> None:
    assert TOKEN_CLAIM_SPANS == {
        "tests/validation/workflows.py": (
            "# What every job's pinned actions do with the run's token",
            "# The parts of the repository token_claim_texts leaves out",
            "the claim list and the patterns that spell each claim, which quote the claims they refuse",
        ),
    }


@pytest.mark.parametrize(
    ("source", "read"),
    [
        pytest.param(
            "a docstring\n# What every job's pinned actions do with the run's token\nno step is given the token\n"
            "# The parts of the repository token_claim_texts leaves out\nmore\n",
            "a docstring\n\n\n# The parts of the repository token_claim_texts leaves out\nmore\n",
            id="the span blanked, the rest read",
        ),
        pytest.param("no step is given the token\n", "no step is given the token\n", id="no markers: read whole"),
        pytest.param(
            "# What every job's pinned actions do with the run's token\nno step is given the token\n",
            "# What every job's pinned actions do with the run's token\nno step is given the token\n",
            id="no closing marker: read whole",
        ),
        pytest.param(
            "# The parts of the repository token_claim_texts leaves out\nno step is given the token\n"
            "# What every job's pinned actions do with the run's token\n",
            "# The parts of the repository token_claim_texts leaves out\nno step is given the token\n"
            "# What every job's pinned actions do with the run's token\n",
            id="markers reversed: read whole",
        ),
    ],
)
def test_the_policy_module_is_read_but_for_its_claim_span(tmp_path: Path, source: str, read: str) -> None:
    module = tmp_path / "tests" / "validation" / "workflows.py"
    module.parent.mkdir(parents=True)
    module.write_bytes(source.encode("utf-8"))
    other = tmp_path / "other.py"
    other.write_bytes(source.encode("utf-8"))
    assert token_claim_texts(tmp_path, [module, other]) == {"tests/validation/workflows.py": read, "other.py": source}


def test_a_row_silent_on_the_actions_default_input_fails() -> None:
    assert token_claim_problems({}, REACH_DESIGN.replace(ACTIONS, "nothing else")) == [
        f"docs/design.md's row {CREDENTIALS_ROW!r} does not say {ACTIONS!r}"
    ]


def test_the_mutation_workflows_guard_allows_each_action_its_jobs_use_and_no_other() -> None:
    # MUTATION is the shape mutation_job_problems holds mutation.yml to, so an action the gate's jobs need that the
    # guard refuses, or one the guard allows that no job uses, fails here.
    assert mutation_job_problems(MUTATION) == []
    _, allowed, _ = WORKFLOW_GUARDS["mutation.yml"]
    assert {action for action, _, _ in action_pins(MUTATION)} == allowed


PIN_REVIEWED = f"      - uses: actions/checkout@{'a' * 40} # v7.0.1\n      - uses: actions/cache@{'b' * 40} # v6.1.0\n"


@pytest.mark.parametrize(
    ("workflow", "problems"),
    [
        pytest.param(
            f"      - uses: actions/checkout@{'a' * 40} # v7.0.1\n"
            f"      - uses: actions/cache/restore@{'b' * 40} # v6.1.0\n"
            f"      - uses: actions/cache/save@{'b' * 40} # v6.1.0\n"
            f"      - uses: other/action@{'c' * 40} # v1.0.0\n",
            [],
            id="each shared action and each action of a shared repository at validate.yml's pin",
        ),
        pytest.param(
            f"      - uses: actions/checkout@{'c' * 40} # v7.0.2\n",
            [
                f"actions/checkout is pinned to {'c' * 40} # v7.0.2, not to validate.yml's pin of actions/checkout, "
                f"{'a' * 40} # v7.0.1"
            ],
            id="a shared action at another pin",
        ),
        pytest.param(
            f"      - uses: actions/cache/restore@{'b' * 40} # v6.1.0\n"
            f"      - uses: actions/cache/save@{'c' * 40} # v6.0.0\n",
            [
                f"actions/cache/save is pinned to {'c' * 40} # v6.0.0, not to validate.yml's pin of actions/cache, "
                f"{'b' * 40} # v6.1.0"
            ],
            id="an action of a shared repository at another pin",
        ),
        pytest.param(
            f"      - uses: other/action@{'c' * 40} # v1.0.0\n",
            ["the workflow shares no action with validate.yml, whose pins it is held to"],
            id="no shared action",
        ),
    ],
)
def test_a_workflow_is_held_to_validates_pin_of_each_action_or_repository_it_shares(
    workflow: str, problems: list[str]
) -> None:
    assert shared_pin_problems(PIN_REVIEWED, workflow) == problems


def test_a_claim_span_s_markers_open_lines_a_lone_cr_ends() -> None:
    # The file is read as its bytes, keeping each CR, and YAML, CommonMark, and Python end a line at a lone one.
    first, after = workflows.TOKEN_CLAIM_SPANS["tests/validation/workflows.py"][:2]
    text = f"a\r{first}\rclaim\r{after}\rz"
    assert workflows._outside_claim_span("tests/validation/workflows.py", text) == f"a\n\n\n{after}\nz"


# A job whose last step runs after a failure, with every step under a limit of its own and the limits adding up to the
# job's 45 minutes less the runner's 5, written here as literals.
STEP_LIMITS = (
    "jobs:\n  record:\n    runs-on: windows-latest\n    timeout-minutes: 45\n    steps:\n"
    "      - name: Check out source\n        timeout-minutes: 2\n        uses: actions/checkout@SHA # v1\n"
    "      - name: Deploy\n        timeout-minutes: 36\n        run: python deploy.py --all\n"
    "      - name: Upload the run record\n        if: ${{ !cancelled() }}\n        timeout-minutes: 2\n"
    "        uses: actions/upload-artifact@SHA # v1\n"
    "  plain:\n    runs-on: ubuntu-latest\n    steps:\n      - name: Build\n        run: echo build\n"
)


@pytest.mark.parametrize(
    ("workflow", "problem"),
    [
        pytest.param(
            STEP_LIMITS.replace("        timeout-minutes: 36\n", ""),
            "ci.yml: the record job's step 'Deploy' sets no timeout-minutes of its own, so a step that hangs there "
            "runs the job past its limit and the steps after a failure never run",
            id="a step with no limit",
        ),
        pytest.param(
            STEP_LIMITS.replace(
                "        timeout-minutes: 2\n        uses: actions/upload", "        uses: actions/upload"
            ),
            "ci.yml: the record job's step 'Upload the run record' sets no timeout-minutes of its own",
            id="the step after a failure with no limit",
        ),
        pytest.param(
            STEP_LIMITS.replace("timeout-minutes: 36", "timeout-minutes: ${{ inputs.minutes }}"),
            "ci.yml: the record job's step 'Deploy' has timeout-minutes '${{ inputs.minutes }}', not a whole number "
            "of minutes",
            id="a limit an expression gives",
        ),
        pytest.param(
            STEP_LIMITS.replace("timeout-minutes: 36", "timeout-minutes: 0"),
            "ci.yml: the record job's step 'Deploy' has timeout-minutes '0', not a whole number of minutes",
            id="a zero limit",
        ),
        pytest.param(
            STEP_LIMITS.replace("timeout-minutes: 36", "timeout-minutes: 37"),
            "ci.yml: the record job's steps' limits add up to 41 minutes, more than its 45 less 5 for the runner's "
            "own setup and cleanup, so the steps before the last can use up the job's limit",
            id="limits past the job's",
        ),
        pytest.param(
            STEP_LIMITS.replace("    timeout-minutes: 45\n", ""),
            "ci.yml: the record job sets no whole-number timeout-minutes, so its steps' limits have no budget to fit",
            id="a job with no limit",
        ),
        pytest.param(
            STEP_LIMITS.replace("if: ${{ !cancelled() }}", "if: always()").replace("        timeout-minutes: 36\n", ""),
            "ci.yml: the record job's step 'Deploy' sets no timeout-minutes",
            id="always()",
        ),
        pytest.param(
            STEP_LIMITS.replace("if: ${{ !cancelled() }}", "if: failure()").replace(
                "        timeout-minutes: 36\n", ""
            ),
            "ci.yml: the record job's step 'Deploy' sets no timeout-minutes",
            id="failure()",
        ),
        pytest.param(
            STEP_LIMITS.replace("if: ${{ !cancelled() }}", "if: ${{ success() || failure() }}").replace(
                "        timeout-minutes: 36\n", ""
            ),
            "ci.yml: the record job's step 'Deploy' sets no timeout-minutes",
            id="a condition that names failure() among others",
        ),
        # The runner looks a function's name up with StringComparer.OrdinalIgnoreCase, so any case of the name runs.
        pytest.param(
            STEP_LIMITS.replace("if: ${{ !cancelled() }}", "if: Always()").replace("        timeout-minutes: 36\n", ""),
            "ci.yml: the record job's step 'Deploy' sets no timeout-minutes",
            id="Always()",
        ),
        pytest.param(
            STEP_LIMITS.replace("if: ${{ !cancelled() }}", "if: ${{ !Cancelled() }}").replace(
                "        timeout-minutes: 36\n", ""
            ),
            "ci.yml: the record job's step 'Deploy' sets no timeout-minutes",
            id="!Cancelled()",
        ),
    ],
)
def test_a_job_with_a_step_run_after_a_failure_bounds_every_step_within_its_own_limit(
    workflow: str, problem: str
) -> None:
    assert step_limit_problems({"ci.yml": STEP_LIMITS}, {}) == []
    problems = step_limit_problems({"ci.yml": workflow}, {})
    assert len(problems) == 1, problems
    assert problems[0].startswith(problem), problems


def test_limits_that_add_up_to_the_budget_exactly_fit_and_a_job_with_no_step_after_a_failure_needs_none() -> None:
    # STEP_LIMITS adds up to 40, the 45 less 5.
    assert step_limit_problems({"ci.yml": STEP_LIMITS}, {}) == []
    unbounded = STEP_LIMITS.replace("        if: ${{ !cancelled() }}\n", "").replace(
        "        timeout-minutes: 36\n", ""
    )
    assert step_limit_problems({"ci.yml": unbounded}, {}) == []
    # OrdinalIgnoreCase folds no letter outside ASCII onto one inside it, so a long s or a dotless i names no function.
    for lookalike in ("alway\u017f()", "fa\u0131lure()"):
        named = unbounded.replace("      - name: Upload", f"      - if: {lookalike}\n        name: Upload")
        assert lookalike in named
        assert step_limit_problems({"ci.yml": named}, {}) == [], lookalike


def test_a_job_named_with_its_reason_is_not_held_and_a_name_that_matches_no_such_job_is_refused() -> None:
    unbounded = STEP_LIMITS.replace("        timeout-minutes: 36\n", "")
    reason = {("ci.yml", "record"): "a later run rebuilds its record"}
    assert step_limit_problems({"ci.yml": unbounded}, reason) == []
    # Another file's job of the same name is still held.
    assert step_limit_problems({"other.yml": unbounded}, reason)[0].startswith("other.yml: the record job's step")
    assert step_limit_problems({"ci.yml": STEP_LIMITS}, {("ci.yml", "plain"): "never"}) == [
        "ci.yml: the plain job, named in UNBOUNDED_RECORD_JOBS, has no step that runs after a failure, so its entry "
        "excuses nothing; remove it"
    ]
    assert step_limit_problems({"ci.yml": STEP_LIMITS}, {("gone.yml", "record"): "never"}) == [
        "gone.yml: the record job, named in UNBOUNDED_RECORD_JOBS, has no step that runs after a failure, so its "
        "entry excuses nothing; remove it"
    ]


def test_a_posix_deployable_step_keeps_the_limit_of_the_windows_step_of_its_name() -> None:
    limited = DEPLOYABLE_JOBS.replace(
        "      - name: Deploy\n        run:", "      - name: Deploy\n        timeout-minutes: 2\n        run:"
    )
    assert deployable_posix_problems(limited) == []
    linux = limited.index("  deployable-linux:")
    drifted = limited[:linux] + limited[linux:].replace("timeout-minutes: 2", "timeout-minutes: 3")
    assert deployable_posix_problems(drifted) == [
        "the deployable-linux job's step 'Deploy' has timeout-minutes '3', not the deployable job's '2'"
    ]
    missing = limited[:linux] + limited[linux:].replace("        timeout-minutes: 2\n", "")
    assert deployable_posix_problems(missing) == [
        "the deployable-linux job's step 'Deploy' has timeout-minutes None, not the deployable job's '2'"
    ]


def test_the_exact_bash_and_uninstall_steps_take_a_limit_of_their_own() -> None:
    bash = BASH_JOBS.replace(BASH_STEP, BASH_STEP + "        timeout-minutes: 1\n")
    assert deployable_bash_problems(bash, (5, 2)) == []
    uninstall = UNINSTALL_CHECK.replace("        run: |\n", "        timeout-minutes: 1\n        run: |\n")
    assert uninstall_check_problems(uninstall) == []
    other = UNINSTALL_CHECK.replace("        run: |\n", "        continue-on-error: true\n        run: |\n", 1)
    assert uninstall_check_problems(other)[0].endswith(
        "must set only its name, run, and timeout-minutes, not ['continue-on-error']"
    )
