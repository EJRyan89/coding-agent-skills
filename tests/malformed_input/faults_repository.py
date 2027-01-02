"""The fault drivers of deploy.py, the programs under tests/, and the repository skills' entry points under
.claude/skills/; see fault_table.py."""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

from fault_table import LINK_TO_NOTHING, MISSING, UNREADABLE, Driver, Fixture
from faults_tools import MANIFEST, MANIFEST_MISSING

from deployer.manifest import MANIFEST_VERSION

AUDIT = ".claude/skills/audit-repository/scripts/audit_repository.py"
CHANGE_SKILL = ".claude/skills/change-skill/scripts/change_skill.py"
PULL_REQUEST = ".claude/skills/implement-change/scripts/pull_request.py"
LESSONS_PATTERNS = ".claude/skills/implement-change/scripts/lessons_patterns.py"
PLATFORM_SIBLINGS = ".claude/skills/implement-change/scripts/platform_siblings.py"
FIX_BRIEF = ".claude/skills/implement-change/scripts/fix_brief.py"
LOCAL_CHECKS = ".claude/skills/implement-change/scripts/local_checks.py"
DOC_PASSAGES = ".claude/skills/review-repository/scripts/doc_passages.py"
UNTESTED = ".claude/skills/review-repository/scripts/untested_functions.py"
MENTIONS_CONDITION = ".claude/skills/review-repository/scripts/token_mentions.py"
SHEPHERD = ".claude/skills/shepherd-pull-requests/scripts/shepherd_pull_requests.py"
# The configuration deploy.py reads for this repository's source ID, under the fixture's home.
SOURCE_ID = "ejryan89/coding-agent-skills"
DEPLOYER_FOLDER = "{home}/.claude/deployer"
CONFIG = f"{DEPLOYER_FOLDER}/config/{hashlib.sha256(SOURCE_ID.encode()).hexdigest()[:12]}.config"
# The folder of the skills a run deploys and the manifest it reads, and the deployment lock's record.
SKILLS_FOLDER = "{home}/.claude/skills"
LOCK_RECORD = f"{DEPLOYER_FOLDER}/.deploy.lock.d"
# check reads the manifest before it starts a program; a link to nothing there reads as the manifest missing, so
# neither fault is one check refuses.
CHECK_ABSENT_MANIFEST = (
    "an absent manifest is a home with nothing deployed yet, which check reads as such before it starts each "
    "prerequisite program, which the harness stops; tests/deployer/test_check.py checks such a home"
)
# The rotation and guidance records audit_repository.py reads from the checkout it audits.
ROTATION = "{checkout}/.claude/skills/audit-repository/references/rotation.json"
GUIDANCE = "{checkout}/.claude/skills/audit-repository/references/guidance.json"
CATALOGUE = "{checkout}/skills/ejryan89-skill-core/scripts/runtime_support.py"
BRIEFS = "{root}/audit-repository-fixture"
KNOWN_FAILURES = "{checkout}/tests/malformed_input/known_failures.json"
MARKER = f"{BRIEFS}/.audit-repository-briefs.json"
REPORT = f"{BRIEFS}/other.0.coverage.json"
# A review condition's snapshot, its diff, and the file it writes.
SNAPSHOT = "{root}/snapshot"
DIFF = "{root}/change.diff"
CONDITION_OUTPUT = "{root}/condition.out"
CONDITION_ENVIRONMENT = {"CODE_REVIEW_DIFF_FILE": DIFF, "CODE_REVIEW_CONDITION_OUTPUT": CONDITION_OUTPUT}
# A pull request's template, title, and body, and the remote its branch is pushed to.
TEMPLATE = "## Summary\n\n<!-- What changed. -->\n"
TITLE_FILE = "{root}/title.txt"
BODY_FILE = "{root}/body.md"
BASE = ("--base", "origin/main")
# A GitHub repository origin may name, which no run reaches: gh's runner is the fault's, and git's never contacts it.
GITHUB_ORIGIN = "https://github.com/example/fixture.git"

STATUS_READ_ALLOWED = {
    "pushed_branch": (
        "refreshes the throwaway fixture's index on purpose, with the status's optional lock, so a run that compares "
        "the work folder before and after finds an index no later status rewrites"
    ),
}


def formatted(fixture: Fixture, template: str) -> Path:
    return Path(template.format(**fixture.values()))


def write(path: Path, text: str) -> None:
    """Write text with LF line ends on every platform, as a checkout's files and the deployer's configuration hold."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def configured_home(fixture: Fixture) -> None:
    """The configuration deploy.py reads for this source, naming a folder of the fixture's home as REPOS_ROOT."""
    repositories = fixture.home / "repos"
    repositories.mkdir()
    write(formatted(fixture, CONFIG), f"_source_id={SOURCE_ID}\nREPOS_ROOT={repositories.as_posix()}\n")


def checked_home(fixture: Fixture) -> None:
    """A home whose manifest records nothing deployed, which check and verify read before they start a program."""
    write(formatted(fixture, MANIFEST), json.dumps({"manifest_version": MANIFEST_VERSION, "sources": {}}))


def two_commits(fixture: Fixture) -> None:
    """A repository whose second commit is a fix that removes a line HEAD still holds elsewhere."""
    construct = "    return compute_the_total(values)\n"
    fixture.repository(
        {"tools/sum.py": f"def total(values):\n{construct}", "tools/other.py": f"def other():\n{construct}"}
    )
    write(fixture.work / "tools" / "sum.py", "def total(values):\n    return sum(values)\n")
    fixture.git("commit", "-q", "-am", "fix(tools): sum the values")


def briefs_directory(fixture: Fixture) -> None:
    """A briefs directory a release run wrote, directly in the temporary directory the run is given."""
    directory = formatted(fixture, BRIEFS)
    write(directory / "area.md", "# Brief\n")
    marker = formatted(fixture, MARKER)
    marker.write_text(json.dumps({"directory": directory.resolve().as_posix()}), encoding="utf-8")


def covered_briefs(fixture: Fixture) -> None:
    """A repository, and the briefs directory of a rotation run on its commit holding one reader's report."""
    two_commits(fixture)
    briefs_directory(fixture)
    marker = formatted(fixture, MARKER)
    head = (fixture.work / ".git" / "refs" / "heads" / "main").read_text(encoding="utf-8").strip()
    plan = {
        "head": head,
        "area": "infrastructure",
        "briefs": {"other": ["tools/sum.py"]},
        "questions": ["absence"],
        "whole": True,
    }
    marker.write_text(json.dumps(json.loads(marker.read_text(encoding="utf-8")) | plan), encoding="utf-8")
    write(formatted(fixture, REPORT), json.dumps({"brief": "other", "read": {"1": 2}}))


def snapshot(fixture: Fixture, documents: bool = True) -> None:
    """A review's snapshot holding a script, its suite, a document naming the script, and the manifest, and a diff
    changing the script."""
    root = formatted(fixture, SNAPSHOT)
    write(root / "tools" / "widget_tool.py", "def widget_total(values):\n    return sum(values)\n")
    write(root / "tests" / "tools" / "test_widget_tool.py", "import widget_tool\n")
    if documents:
        write(root / "docs" / "guide.md", "# Guide\n\nRun `python -B tools/widget_tool.py` daily.\n")
    write(root / "source-snapshot.json", json.dumps({"schema_version": 1, "source_hashes": {}, "excluded_paths": {}}))
    diff = (
        "diff --git a/tools/widget_tool.py b/tools/widget_tool.py\nindex 1111111..2222222 100644\n"
        "--- a/tools/widget_tool.py\n+++ b/tools/widget_tool.py\n@@ -1,2 +1,2 @@ def widget_total(values):\n"
        " def widget_total(values):\n-    return 0\n+    return sum(values)\n"
    )
    write(formatted(fixture, DIFF), diff)


def pushed_branch(fixture: Fixture) -> None:
    """A repository with a pull request template, its main on a local origin, and a branch past it pushed there, with
    a title and a body that pass every check."""
    origin = fixture.root / "origin.git"
    fixture.git("init", "-q", "--bare", "-b", "main", str(origin), folder=fixture.root)
    fixture.repository({".github/pull_request_template.md": TEMPLATE})
    fixture.git("remote", "add", "origin", str(origin))
    fixture.git("push", "-q", "origin", "main")
    fixture.git("switch", "-q", "-c", "fix/widget")
    write(fixture.work / "widget.txt", "widget\n")
    fixture.git("add", "widget.txt")
    fixture.git("commit", "-q", "-m", "fix: widget")
    fixture.git("push", "-q", "-u", "origin", "fix/widget")
    # A fetch the run repeats writes FETCH_HEAD as it is, so the work folder is compared as it was.
    fixture.git("fetch", "-q", "origin", "main")
    # Files no older than the index are racily clean, so each `git status` the run takes would write the index again;
    # aged, one refresh here leaves an index the run's status reads as it is.
    aged = time.time() - 60
    for path in (fixture.work / ".github" / "pull_request_template.md", fixture.work / "widget.txt"):
        os.utime(path, (aged, aged))
    fixture.git("status", "--porcelain")
    write(formatted(fixture, TITLE_FILE), "fix: widget\n")
    write(formatted(fixture, BODY_FILE), "## Summary\n\nThe widget.\n")


def strict_list_branch(fixture: Fixture) -> None:
    """The pushed branch, with the pyproject.toml whose strict list and mypy_path type-checks reads."""
    pushed_branch(fixture)
    write(formatted(fixture, PYPROJECT), "[tool.validation]\nmypy-strict = []\n\n[tool.mypy]\nmypy_path = []\n")


def template_repository(fixture: Fixture) -> None:
    fixture.repository({".github/pull_request_template.md": TEMPLATE})


def owed_issue(fixture: Fixture) -> None:
    """A known failure in the checkout's list, so the program asks git for the origin before it would ask GitHub; the
    same entry each run, so the checkout every run shares reads alike whichever ran first."""
    entry = {"reader": "fixture.reader", "case": "deep_nesting", "issue": 1}
    write(formatted(fixture, KNOWN_FAILURES), json.dumps([entry]))


BASE_EVENT = "{work}/event.json"


def base_event(fixture: Fixture) -> None:
    """The payload GitHub writes for a pull request's event, which the base check reads before it asks GitHub."""
    payload = {
        "action": "edited",
        "pull_request": {"number": 7, "head": {"sha": "0123456789abcdef0123456789abcdef01234567"}},
        "repository": {"full_name": "example/project"},
    }
    write(formatted(fixture, BASE_EVENT), json.dumps(payload))


def shepherd_hub(fixture: Fixture) -> None:
    fixture.repository()
    fixture.git("remote", "add", "origin", GITHUB_ORIGIN)


PR_TEMPLATE = "{work}/.github/pull_request_template.md"
PYPROJECT = "{work}/pyproject.toml"
# A pull request template is looked for by listing its folders, as GitHub reads one, so one that is not there is never
# opened: the run refuses as its docstring says, with "no pull request template" naming the file it looked for.
NO_TEMPLATE = "pull_request.py lists the template's folders, so a template that is not there is its documented refusal"
SNAPSHOT_MANIFEST = f"{SNAPSHOT}/source-snapshot.json"
# A snapshot without a manifest leaves nothing out, as conditions.snapshot_exclusions documents.
NO_MANIFEST = "conditions.snapshot_exclusions reads a snapshot with no manifest as one that leaves nothing out"


def condition(entry: str, inputs: tuple[str, ...], folders: tuple[str, ...] = (), **not_run: str) -> Driver:
    """A review condition run on the fixture's snapshot and diff, with the faults it is not run under by name."""
    return Driver(
        entry,
        "",
        ("--source-root", SNAPSHOT),
        snapshot,
        inputs,
        folders=folders,
        not_run=not_run,
        environment=CONDITION_ENVIRONMENT,
        outputs=(CONDITION_OUTPUT,),
    )


DRIVERS: list[Driver] = [
    Driver(
        "deploy.py",
        "configure",
        ("configure",),
        configured_home,
        (CONFIG,),
        from_checkout=True,
        not_run={
            MISSING: "configure writes the configuration, so one that is not there is a first run, which asks for "
            "each value, not a file it fails to read; tests/deployer/test_configure.py drives its prompts and the "
            "end of input"
        },
        handed_to_writer=(CONFIG,),
        folders=(
            "{home}/.claude",
            DEPLOYER_FOLDER,
        ),
    ),
    # check reads the manifest before it starts each prerequisite program to report its version, which the harness
    # stops, so only the faults it refuses there are run.
    Driver(
        "deploy.py",
        "check",
        ("check",),
        checked_home,
        (MANIFEST,),
        from_checkout=True,
        not_run=dict.fromkeys((MISSING, LINK_TO_NOTHING), CHECK_ABSENT_MANIFEST),
    ),
    # verify reads the manifest before it starts Codex and Copilot CLI to list their skills, which the harness stops.
    Driver(
        "deploy.py",
        "verify",
        ("verify",),
        checked_home,
        (MANIFEST,),
        from_checkout=True,
        not_run={MISSING: MANIFEST_MISSING},
        folders=(
            "{home}/.claude",
            SKILLS_FOLDER,
        ),
    ),
    # A dry run at a commit reads the configuration, then asks git for the commit before it renders anything.
    Driver(
        "deploy.py",
        "",
        ("--dry-run", "--all", "--at", "HEAD"),
        configured_home,
        (CONFIG,),
        git=True,
        from_checkout=True,
        folders=(
            "{home}/.claude",
            DEPLOYER_FOLDER,
            LOCK_RECORD,
        ),
    ),
    # A deployment takes its lock before it renders anything, which starts programs the harness stops.
    Driver(
        "deploy.py",
        "",
        ("--all",),
        configured_home,
        from_checkout=True,
        folders=(
            "{home}/.claude",
            SKILLS_FOLDER,
            f"{SKILLS_FOLDER}/.backups",
            f"{DEPLOYER_FOLDER}/staging",
            LOCK_RECORD,
        ),
    ),
    Driver(
        AUDIT, "release", ("release", "--repository", "{work}", "--since", "HEAD~1"), two_commits, git=True, gh=True
    ),
    Driver(AUDIT, "twins", ("twins", "--repository", "{work}", "--since", "HEAD~1"), two_commits, git=True, gh=True),
    Driver(
        AUDIT,
        "rotation",
        ("rotation", "--repository", "{checkout}"),
        inputs=(ROTATION,),
        git=True,
        gh=True,
        from_checkout=True,
    ),
    Driver(
        AUDIT,
        "guidance",
        ("guidance", "--repository", "{checkout}"),
        inputs=(GUIDANCE, CATALOGUE),
        git=True,
        gh=True,
        from_checkout=True,
    ),
    Driver(AUDIT, "duplicates", ("duplicates", "--repository", "{work}", "audit finding"), gh=True),
    Driver(
        AUDIT,
        "coverage",
        ("coverage", "--repository", "{work}", f"{BRIEFS}/other.md", "1=1"),
        covered_briefs,
        (MARKER, REPORT),
        git=True,
        not_run={
            f"{MISSING} {REPORT}": "a report that is not there covers no file, so each file it covered is named as not "
            "reported, and rotation --record refuses the area"
        },
        environment={"TMP": "{root}", "TEMP": "{root}", "TMPDIR": "{root}"},
        folders=(BRIEFS,),
    ),
    Driver(
        AUDIT,
        "remove-briefs",
        ("remove-briefs", BRIEFS),
        briefs_directory,
        (MARKER,),
        environment={"TMP": "{root}", "TEMP": "{root}", "TMPDIR": "{root}"},
        outputs=(BRIEFS,),
        folders=(BRIEFS,),
    ),
    Driver(
        CHANGE_SKILL,
        "section",
        ("section", "Files"),
        inputs=("{checkout}/docs/adding-a-skill.md",),
        from_checkout=True,
    ),
    Driver(CHANGE_SKILL, "gates", ("gates", "--base", "HEAD"), git=True, from_checkout=True),
    Driver(
        PULL_REQUEST,
        "draft",
        ("--repository", "{work}", "draft", "--closes", "1"),
        template_repository,
        (PR_TEMPLATE,),
        git=True,
        not_run={MISSING: NO_TEMPLATE},
    ),
    *(
        Driver(
            PULL_REQUEST,
            command,
            ("--repository", "{work}", command, "--title-file", TITLE_FILE, "--body-file", BODY_FILE, *BASE),
            pushed_branch,
            inputs,
            git=git,
            gh=git and command == "open",
            not_run=not_run,
        )
        for command in ("check", "open")
        for inputs, git, not_run in (
            ((TITLE_FILE, BODY_FILE), True, {}),
            ((PR_TEMPLATE,), False, {MISSING: NO_TEMPLATE}),
        )
    ),
    Driver(
        PULL_REQUEST,
        "type-checks",
        ("--repository", "{work}", "type-checks", *BASE),
        strict_list_branch,
        (PYPROJECT,),
        git=True,
    ),
    # The checks read the base, the changed files, and pyproject.toml before they start the validation runner, so each
    # fault stops them before any run; the fixture holds no runner for an unfaulted run to start.
    Driver(
        LOCAL_CHECKS,
        "",
        ("--repository", "{work}", *BASE),
        strict_list_branch,
        (PYPROJECT,),
        git=True,
    ),
    Driver(
        LESSONS_PATTERNS,
        "",
        ("tools/skill_shims.py",),
        inputs=("{checkout}/docs/lessons.md", "{checkout}/tools/skill_shims.py"),
        git=True,
        not_run={
            f"{MISSING} {{checkout}}/tools/skill_shims.py": "a file the change will add is not there yet, which the "
            "lister lists as NEW and meets through its module alone",
        },
        from_checkout=True,
    ),
    # The lister reads the files it is given, or, with none, every tracked Python and Markdown file git lists.
    Driver(
        PLATFORM_SIBLINGS,
        "",
        ("docs/installation.md",),
        inputs=("{checkout}/docs/installation.md",),
        from_checkout=True,
    ),
    Driver(PLATFORM_SIBLINGS, "", (), git=True, from_checkout=True),
    # The brief reads the checkout's files and its rules before it asks GitHub for the issue, so git's faults and the
    # rules' stop it before gh starts, and gh's stops it at the issue; a file the issue names is read only after that.
    Driver(
        FIX_BRIEF,
        "",
        ("1",),
        inputs=("{checkout}/.claude/skills/implement-change/references/brief.md",),
        git=True,
        gh=True,
        from_checkout=True,
    ),
    condition(DOC_PASSAGES, (DIFF,), (SNAPSHOT,)),
    condition(
        DOC_PASSAGES,
        (f"{SNAPSHOT}/docs/guide.md",),
        missing="a document the snapshot does not hold is one the route does not search; doc_passages.py fails only "
        "when the snapshot holds none of them, as its docstring says",
        directory="a folder is no document, so it is one the route does not search, as a document that is not there",
    ),
    condition(DOC_PASSAGES, (SNAPSHOT_MANIFEST,), missing=NO_MANIFEST),
    condition(UNTESTED, (DIFF,), (SNAPSHOT,)),
    condition(UNTESTED, (f"{SNAPSHOT}/tools/widget_tool.py",)),
    condition(UNTESTED, (SNAPSHOT_MANIFEST,), missing=NO_MANIFEST),
    condition(MENTIONS_CONDITION, (DIFF,)),
    Driver(SHEPHERD, "", ("--dry-run",), shepherd_hub, git=True, gh=True),
    Driver(
        "tests/known_failure_issues.py",
        "",
        (),
        owed_issue,
        (KNOWN_FAILURES, "{checkout}/tests/malformed_input/readers.py"),
        # gh is not run: the program asks GitHub only once `git remote get-url origin` names a GitHub repository,
        # which reads a remote only from the repository's own configuration, and the checkout copy every run shares
        # has none, which one run may not add for all. tests/validation/test_known_failures.py holds a gh that cannot
        # answer to a FAILED line.
        git=True,
        from_checkout=True,
    ),
    Driver(
        "tests/pull_request_base.py",
        "",
        (),
        base_event,
        (BASE_EVENT,),
        gh=True,
        environment={"GITHUB_EVENT_PATH": BASE_EVENT},
    ),
    Driver(
        "tests/run_validation.py",
        "",
        ("--pr-title", TITLE_FILE),
        lambda fixture: write(formatted(fixture, TITLE_FILE), "fix: widget\n"),
        (TITLE_FILE,),
        not_run={
            UNREADABLE: "run_validation.py starts each prerequisite tool to read its version before a policy check "
            "reads the title, and the harness stops a run that starts a program other than git or the process probe "
            "/bin/ps"
        },
    ),
]
NOT_RUN: dict[str, str] = {}
