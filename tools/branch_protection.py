"""Confirm that main's live branch protection, merge, issue, and security settings hold what .github/CONTRIBUTING.md
states.

Usage:
  python tools/branch_protection.py

It reads main's branch protection, the repository's merge, Discussions, and security settings, the issue template
configuration on main, private vulnerability reporting, and the default workflow token's permissions through
`gh api`, for the repository the current checkout's remote names. It prints PROTECTED when every invariant holds, or
DRIFTED and one line per invariant that no longer holds, then each security setting as it found it. `gh` cannot read
them without a sign-in or without admin rights on the repository. The absence of the issue template configuration
counts as blank issues enabled, hence DRIFTED, not a read error. The release procedure in docs/releasing.md runs it
before tagging.

Exit status:
  0  PROTECTED: every invariant holds
  1  DRIFTED and one line per invariant that no longer holds, or a last line FAILED <reason>
  2  a usage error (it takes no argument), or an ERROR: line when `gh` cannot read the settings
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))
from console import run_main

import base64
import re
from collections.abc import Mapping

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import json_reader
from github_client import GitHubClient, GitHubError
from text_lines import text_lines

PROTECTION_ENDPOINT = "repos/{owner}/{repo}/branches/main/protection"
REPOSITORY_ENDPOINT = "repos/{owner}/{repo}"
REPORTING_ENDPOINT = "repos/{owner}/{repo}/private-vulnerability-reporting"
WORKFLOW_ENDPOINT = "repos/{owner}/{repo}/actions/permissions/workflow"
ISSUE_CONFIG = ".github/ISSUE_TEMPLATE/config.yml"
ISSUE_CONFIG_ENDPOINT = f"repos/{{owner}}/{{repo}}/contents/{ISSUE_CONFIG}?ref=main"
# A line of config.yml setting blank_issues_enabled, matched whole against each line where YAML ends one.
BLANK_ISSUES = re.compile(r"blank_issues_enabled:[ \t]*(\S+)(?:[ \t]+#.*)?[ \t]*")
REQUIRED_CHECK = "Validation"
# The second required check: the job of .github/workflows/pull-request-text.yml that judges a pull request's title and
# body on each event that changes them, which Validation no longer reruns.
TEXT_CHECK = "Pull request title and body"
REQUIRED_CHECKS = (REQUIRED_CHECK, TEXT_CHECK)
DUPLICATION_ALLOWED = {
    "TEXT_CHECK": (
        ".claude/skills/shepherd-pull-requests/scripts/shepherd_pull_requests.py reads the same check on each pull "
        "request's head, and that repository skill imports nothing from tools/"
    ),
}


def _get(document: Mapping[str, object], *path: str) -> object:
    value: object = document
    for key in path:
        if not isinstance(value, Mapping):
            return None
        value = value.get(key)
    return value


def _status(repository: Mapping[str, object], feature: str) -> str:
    """A `security_and_analysis` feature's status, or unknown when GitHub did not show it to this reader."""
    status = _get(repository, "security_and_analysis", feature, "status")
    return status if isinstance(status, str) else "unknown"


def security_settings(
    repository: Mapping[str, object], reporting: Mapping[str, object], workflow: Mapping[str, object]
) -> list[tuple[str, str]]:
    """Each security setting the repository relies on, as (name, the value found)."""
    enabled = reporting.get("enabled")
    token = workflow.get("default_workflow_permissions")
    return [
        ("secret scanning", _status(repository, "secret_scanning")),
        ("push protection", _status(repository, "secret_scanning_push_protection")),
        (
            "private vulnerability reporting",
            "enabled" if enabled is True else "disabled" if enabled is False else "unknown",
        ),
        ("Dependabot security updates", _status(repository, "dependabot_security_updates")),
        ("default workflow token", token if isinstance(token, str) else "unknown"),
    ]


def blank_issues_enabled(issue_config: Mapping[str, object]) -> bool:
    """Whether main's issue template chooser offers a blank issue, from the contents endpoint's answer for config.yml:
    GitHub offers one unless the file sets blank_issues_enabled to false, so anything unreadable counts as on."""
    content = issue_config.get("content")
    if issue_config.get("encoding") != "base64" or not isinstance(content, str):
        return True
    try:
        configuration = base64.b64decode(content).decode("utf-8")
    except ValueError:
        return True
    # YAML ends a line at CR, LF, and CRLF, so each is read whole where it does.
    setting = next((match for line in text_lines(configuration) if (match := BLANK_ISSUES.fullmatch(line))), None)
    return setting is None or setting.group(1).casefold() != "false"


def protection_problems(
    protection: Mapping[str, object],
    repository: Mapping[str, object],
    reporting: Mapping[str, object],
    workflow: Mapping[str, object],
    issue_config: Mapping[str, object],
) -> list[str]:
    """Report each invariant of main's protection, or of the repository's merge, issue, or security settings, that
    fails."""
    contexts = _get(protection, "required_status_checks", "contexts")
    expectations: list[tuple[bool, str]] = [
        *(
            (isinstance(contexts, list) and check in contexts, f"the `{check}` check is not required")
            for check in REQUIRED_CHECKS
        ),
        (
            _get(protection, "required_status_checks", "strict") is True,
            "required checks are not strict: a branch need not be up to date with main",
        ),
        (_get(protection, "required_linear_history", "enabled") is True, "linear history is not required"),
        (_get(protection, "enforce_admins", "enabled") is True, "the rules are not enforced for administrators"),
        (
            _get(protection, "required_conversation_resolution", "enabled") is True,
            "conversation resolution is not required",
        ),
        (
            _get(protection, "required_pull_request_reviews", "required_approving_review_count") == 0,
            "approvals are required, or pull requests are no longer required (expected 0 approvals)",
        ),
        (_get(protection, "allow_force_pushes", "enabled") is False, "force pushes to main are allowed"),
        (_get(protection, "allow_deletions", "enabled") is False, "deletion of main is allowed"),
        (repository.get("allow_squash_merge") is True, "squash merges are not allowed"),
        (repository.get("allow_merge_commit") is False, "merge commits are allowed"),
        (repository.get("allow_rebase_merge") is False, "rebase merges are allowed"),
        (
            repository.get("squash_merge_commit_title") == "PR_TITLE",
            "a squash commit's title is not the pull request's title (expected PR_TITLE)",
        ),
        (
            repository.get("squash_merge_commit_message") == "PR_BODY",
            "a squash commit's message is not the pull request's body, which carries its upgrade note "
            "(expected PR_BODY)",
        ),
        (repository.get("has_discussions") is False, "Discussions are enabled"),
        (
            not blank_issues_enabled(issue_config),
            f"blank issues are enabled: {ISSUE_CONFIG} on main does not set blank_issues_enabled: false",
        ),
        (_status(repository, "secret_scanning") == "enabled", "secret scanning is not enabled"),
        (_status(repository, "secret_scanning_push_protection") == "enabled", "push protection is not enabled"),
        (reporting.get("enabled") is True, "private vulnerability reporting is not enabled"),
        (
            _status(repository, "dependabot_security_updates") == "enabled",
            "Dependabot security updates are not enabled",
        ),
        (
            workflow.get("default_workflow_permissions") == "read",
            "the default workflow token is not read-only",
        ),
    ]
    return [problem for holds, problem in expectations if not holds]


def _read(client: GitHubClient, endpoint: str) -> dict[str, object]:
    try:
        output = client.run(["api", endpoint]).stdout
    except GitHubError as error:
        if endpoint == ISSUE_CONFIG_ENDPOINT and error.kind == "not_found":
            return {}
        raise ValueError(f"gh api {endpoint} failed: {error}") from error
    try:
        document = json_reader.loads(output)
    except ValueError as error:
        raise ValueError(f"gh api {endpoint} did not return JSON: {error}") from error
    if not isinstance(document, dict):
        raise ValueError(f"gh api {endpoint} did not return a JSON object")
    return document


def main(arguments: list[str] | None = None, client: GitHubClient | None = None) -> int:
    if arguments:
        print(__doc__, file=sys.stderr)
        return 2
    client = client or GitHubClient()
    try:
        protection = _read(client, PROTECTION_ENDPOINT)
        repository = _read(client, REPOSITORY_ENDPOINT)
        reporting = _read(client, REPORTING_ENDPOINT)
        workflow = _read(client, WORKFLOW_ENDPOINT)
        issue_config = _read(client, ISSUE_CONFIG_ENDPOINT)
    except ValueError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    problems = protection_problems(protection, repository, reporting, workflow, issue_config)
    print("DRIFTED" if problems else "PROTECTED")
    for problem in problems:
        print(f"- {problem}")
    print("Security settings:")
    for name, value in security_settings(repository, reporting, workflow):
        print(f"  {name}: {value}")
    return 1 if problems else 0


if __name__ == "__main__":
    run_main(lambda: main(sys.argv[1:]), errors="backslashreplace")
