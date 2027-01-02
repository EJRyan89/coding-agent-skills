"""The fault drivers of the tools/ entry points; see fault_table.py.

A tool that reads the repository it lies in runs from the fixture's checkout copy (`from_checkout`), and a tool that
writes a build, a generated file, or a scaffold names what it writes in `outputs`, so a refusal is held to leaving it
as it found it. A canary (runtime_canary, plugin_canary, skill_evals) is driven only as far as a refusal before any
runtime starts: the checkout's branch, which git reads first, or the fixture files a judging run reads.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from collections.abc import Callable

from fault_table import GIT_EXIT, MISSING, Driver, Fixture

from deployer.manifest import MANIFEST_VERSION

# The deployer's manifest under a fixture home, which deployable_report reads.
MANIFEST = "{home}/.claude/skills/.deploy-manifest.json"
# The results file deployable_report collects each pass in; an absent one starts an empty record, as its docstring says.
RESULTS = "{work}/results.json"
RESULTS_MISSING = "an absent results file starts an empty record, as deployable_report.py's docstring says"
MANIFEST_MISSING = (
    "an absent manifest is a home with nothing deployed, which the command refuses as such ('No skills are deployed', "
    "'No runtime adapters are deployed'), the manifest's own empty case in deployer/manifest.py's load"
)
# A search path that holds no program, so deployable_report finds no runtime and starts none.
NO_PROGRAMS = {"PATH": "{root}/no-programs"}
# The release tag plugin_release builds from, made in the fixture's checkout copy.
TAG = "v0.0.1"
# Two files each generator that rewrites several rewrites, in the order it writes them, made stale before each run.
STALE_RECORDS = (
    "tests/fixtures/reader-outputs/catalogue_tests.refusal.txt",
    "tests/fixtures/reader-outputs/frontmatter.parse.txt",
)
STALE_RULES = (
    "skills/ejryan89-code-review-core/references/skill-audit/judgment.md",
    "skills/ejryan89-code-review-core/references/skill-audit/delegation-and-model.md",
)
STALE_SHIMS = (".agents/skills/audit-repository/SKILL.md", ".agents/skills/review-repository/agents/openai.yaml")
# The outside-review record in the fixture's linked worktree, and the prompt folder of the clone a run was made in.
OUTSIDE_REVIEWS = "{work}/linked/docs/outside-reviews.json"
PROMPTED = "{work}/prompted/.outside-review"
EVALUATED = "tests/fixtures/skill-evals/review-prs/clean-change"
# What a fixture's search path starts with so that skill_evals finds a Claude Code, which nothing starts: the search
# path the suite runs with follows it, so git is still found, braces escaped for the arguments' formatting.
FAKE_CLAUDE_PATH = "{home}/bin" + os.pathsep + os.environ.get("PATH", "").replace("{", "{{").replace("}", "}}")


def deployed_home(fixture: Fixture) -> None:
    """A home one skill and its adapter are deployed into, as the deployer records them, and an empty results file."""
    digest = "sha256:" + "0" * 64
    entry = {"wrappers": {"alpha": {"hash": digest}}, "skills": {"alpha": {"hash": digest, "skill_deps": []}}}
    skills = fixture.home / ".claude" / "skills"
    (skills / "alpha").mkdir(parents=True)
    (skills / "alpha" / "SKILL.md").write_text("# alpha\n", encoding="utf-8")
    (skills / ".deploy-manifest.json").write_text(
        json.dumps({"manifest_version": MANIFEST_VERSION, "sources": {"fixture/source": entry}}), encoding="utf-8"
    )
    (fixture.root / "no-programs").mkdir()
    (fixture.work / "results.json").write_text("[]\n", encoding="utf-8")
    (fixture.work / "verify.log").write_text("", encoding="utf-8")


def tagged_checkout(fixture: Fixture) -> None:
    """The checkout copy with the release tag plugin_release builds from and each tag its marketplace pins, all at
    the copy's one commit."""
    marketplace = (fixture.checkout / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8")
    for tag in {TAG, *re.findall(r"/releases/download/(v\d+\.\d+\.\d+)/", marketplace)}:
        fixture.git("tag", "-f", tag, folder=fixture.checkout)


def outside_review(fixture: Fixture) -> None:
    """A hub, a linked worktree of it holding an outside-review record, and two clones of it at its commit, of which
    `prompted` was given a prompt for a run whose report covers its one file."""
    hub, linked = fixture.work / "hub", fixture.work / "linked"
    files = {"source.json": "{}\n", ".claude/skills/alpha/SKILL.md": "alpha\n", "deployer/plan.py": "plan = 1\n"}
    fixture.repository(files, folder=hub)
    start = (hub / ".git" / "refs" / "heads" / "main").read_text(encoding="utf-8").strip()
    record = hub / "docs" / "outside-reviews.json"
    record.parent.mkdir()
    record.write_text(json.dumps({"start": start, "runs": []}) + "\n", encoding="utf-8")
    (hub / "deployer" / "plan.py").write_text("plan = 2\n", encoding="utf-8")
    fixture.git("add", "-A", folder=hub)
    fixture.git("commit", "-q", "-m", "start the record", folder=hub)
    fixture.git("worktree", "add", "-q", "--detach", str(linked), folder=hub)
    for name in ("clone", "prompted"):
        fixture.git("clone", "-q", str(hub), str(fixture.work / name))
    head = (hub / ".git" / "refs" / "heads" / "main").read_text(encoding="utf-8").strip()
    folder = fixture.work / "prompted" / ".outside-review"
    folder.mkdir()
    run = {"from": {"deployer": start}, "carried": {}, "to": head, "whole": None, "repeat": False, "id": "0" * 32}
    (folder / "scope.json").write_text(json.dumps({**run, "files": ["deployer/plan.py"]}), encoding="utf-8")
    (folder / "report.md").write_text('COVERAGE read "deployer/plan.py"\n', encoding="utf-8")


def gate_folder(fixture: Fixture) -> None:
    """A mutation gate folder whose select step chose no module, which the join reports as such."""
    folder = fixture.work / "gate"
    folder.mkdir()
    record: dict[str, object] = {
        "base": "origin/main",
        "mutmut": "3.0.0",
        "head": "",
        "suites": [],
        "carried": None,
        "modules": [],
        "reach": {},
        "unmeasurable": {},
    }
    (folder / "mutants.json").write_text(json.dumps(record), encoding="utf-8")


def evaluation_records(fixture: Fixture) -> None:
    """A records folder holding one review record for the scenario judged."""
    folder = fixture.work / "records" / "clean-change"
    folder.mkdir(parents=True)
    (folder / "haiku.json").write_text("{}\n", encoding="utf-8")


def fake_claude(fixture: Fixture) -> None:
    """A Claude Code on the search path that is never started: skill_evals refuses the checkout before it starts it."""
    folder = fixture.home / "bin"
    folder.mkdir()
    for name in ("claude", "claude.cmd"):
        (folder / name).write_text("exit 1\n", encoding="utf-8")
        (folder / name).chmod(0o755)


# The probe names a git that fails by the error's class and git's kind of failure alone, never git's text, which can
# name a private path (docs/context-probe.md), so a git that exits 128 is refused without the reason this run looks
# for; its run under git's time limit still names its kind, `timeout`, and tests/tools/test_context_probe.py holds the
# kind-only line.
PROBE_GIT_TEXT = "the probe withholds git's text, which can name a private path, and names git's kind of failure alone"


def probed_repository(fixture: Fixture) -> None:
    """A repository holding one rule source for context_probe to profile, and a private-term list naming a term its
    profile does not hold."""
    folder = fixture.work / "repository"
    folder.mkdir()
    (folder / "CLAUDE.md").write_text("# Rules\n", encoding="utf-8")
    (fixture.work / "terms.txt").write_text("absent-term\n", encoding="utf-8")


def private_terms(fixture: Fixture) -> None:
    """A private-term list naming a term no tracked file of the checkout copy holds, and a body to post, which
    private_scan scans: the term is made here, so this source names only its prefix, and each run with no fault ends
    CLEAN."""
    (fixture.work / "terms.txt").write_text(f"qzv{uuid.uuid4().hex}\n", encoding="utf-8")
    (fixture.work / "body.md").write_text("A body to post.\n", encoding="utf-8")


def stale(*names: str) -> Callable[[Fixture], None]:
    """A prepare that makes each named file of the checkout copy stale, so the tool that generates it writes it."""

    def prepare(fixture: Fixture) -> None:
        for name in names:
            (fixture.checkout / name).write_bytes(b"Stale.\n")

    return prepare


def hub(fixture: Fixture) -> None:
    """The work folder as a hub checkout of its own, which ignores the worktrees folder as this repository does."""
    fixture.repository({".gitignore": ".claude/worktrees/\n"})


DRIVERS: list[Driver] = [
    Driver("tools/branch_protection.py", "", (), gh=True),
    # The probe's git calls read its own checkout's top and commit; a git that fails there stops the run.
    Driver(
        "tools/context_probe.py",
        "preview",
        ("preview", "{work}/repository", "--terms", "{work}/terms.txt"),
        prepare=probed_repository,
        inputs=("{work}/terms.txt",),
        git=True,
        not_run={GIT_EXIT: PROBE_GIT_TEXT},
        unnamed_git={"rev-parse": PROBE_GIT_TEXT, "cat-file": PROBE_GIT_TEXT},
    ),
    Driver(
        "tools/context_probe.py",
        "write",
        (
            "write",
            "{work}/repository",
            "--digest",
            "0" * 64,
            "--out",
            "{work}/profile.json",
            "--terms",
            "{work}/terms.txt",
        ),
        prepare=probed_repository,
        inputs=("{work}/terms.txt",),
        git=True,
        not_run={GIT_EXIT: PROBE_GIT_TEXT},
        unnamed_git={"rev-parse": PROBE_GIT_TEXT, "cat-file": PROBE_GIT_TEXT},
    ),
    Driver(
        "tools/deployable_report.py",
        "layout",
        ("layout", "--results", RESULTS, "--label", "fault", "--home", "{home}", "--source", "{checkout}"),
        prepare=deployed_home,
        inputs=(MANIFEST, RESULTS),
        not_run={MISSING: f"{MANIFEST_MISSING}; {RESULTS_MISSING}"},
        environment=NO_PROGRAMS,
        folders=("{home}/.claude/skills",),
    ),
    Driver(
        "tools/deployable_report.py",
        "verify",
        (
            "verify",
            "--results",
            RESULTS,
            "--label",
            "fault",
            "--deploy-verify-exit",
            "0",
            "--deploy-verify-log",
            "{work}/verify.log",
            "--home",
            "{home}",
            "--source",
            "{checkout}",
        ),
        prepare=deployed_home,
        inputs=(MANIFEST, RESULTS),
        not_run={MISSING: f"{MANIFEST_MISSING}; {RESULTS_MISSING}"},
        environment=NO_PROGRAMS,
        folders=("{home}/.claude/skills",),
    ),
    Driver(
        "tools/deployable_report.py",
        "leftovers",
        ("leftovers", "--results", RESULTS, "--home", "{home}", "--source", "{checkout}"),
        prepare=deployed_home,
        inputs=(MANIFEST, RESULTS),
        not_run={MISSING: f"{MANIFEST_MISSING}; {RESULTS_MISSING}"},
        environment=NO_PROGRAMS,
        folders=("{home}/.claude/skills",),
    ),
    Driver(
        "tools/deployable_report.py",
        "summary",
        ("summary", "--results", RESULTS, "--no-probe", "--summary", "{work}/summary.md"),
        prepare=deployed_home,
        inputs=(RESULTS,),
        not_run={MISSING: RESULTS_MISSING},
        environment=NO_PROGRAMS,
    ),
    Driver(
        "tools/mutation_gate.py",
        "join",
        ("join", "{work}/gate"),
        prepare=gate_folder,
        inputs=("{work}/gate/mutants.json",),
        folders=("{work}/gate",),
    ),
    # A leg reads the select step's record first; one that holds no module of this platform's leg asks git nothing,
    # and tests/tools/test_mutation_gate.py holds its check of HEAD.
    Driver(
        "tools/mutation_gate.py",
        "leg",
        ("leg", "{work}/gate"),
        prepare=gate_folder,
        inputs=("{work}/gate/mutants.json",),
        from_checkout=True,
    ),
    # A reach shard reads the select step's record first, and refuses a shard the selection deals no suites to before
    # it asks git for HEAD, which tests/tools/test_mutation_gate.py holds.
    Driver(
        "tools/mutation_gate.py",
        "reach",
        ("reach", "{work}/gate", "--shard", "1"),
        prepare=gate_folder,
        inputs=("{work}/gate/mutants.json",),
        from_checkout=True,
    ),
    # The deal reads the select step's record, and the reach records of each leg it runs, of which this one runs none.
    Driver(
        "tools/mutation_gate.py",
        "deal",
        ("deal", "{work}/gate"),
        prepare=gate_folder,
        inputs=("{work}/gate/mutants.json",),
        folders=("{work}/gate",),
    ),
    # The select step reads the changed lines through git before it makes any mutant.
    Driver(
        "tools/mutation_gate.py", "select", ("--base", "HEAD", "select", "{work}/gate"), git=True, from_checkout=True
    ),
    Driver(
        "tools/mutation_gate.py",
        "unrun",
        ("unrun", "{work}/gate"),
        prepare=gate_folder,
        inputs=("{work}/gate/mutants.json",),
    ),
    # A whole run in one process, which reads the changed lines through git before it makes any mutant.
    Driver("tools/mutation_gate.py", "", ("--base", "HEAD"), git=True, from_checkout=True),
    Driver(
        "tools/new_skill.py",
        "",
        ("fault-sample", "--description", "Sample a fault. Use it when a fault is sampled.", "--root", "{checkout}"),
        inputs=("{checkout}/source.json", "{checkout}/docs/skills.md"),
        from_checkout=True,
        outputs=(
            "{checkout}/skills/fault-sample",
            "{checkout}/deploy-meta/fault-sample.json",
            "{checkout}/docs/skills.md",
        ),
    ),
    Driver(
        "tools/plugin_build.py",
        "",
        ("--source", "{checkout}", "--output", "{work}/plugins"),
        inputs=("{checkout}/source.json", "{checkout}/.claude-plugin/marketplace.json"),
        from_checkout=True,
    ),
    Driver(
        "tools/plugin_canary.py",
        "",
        ("--discovery-only",),
        git=True,
        from_checkout=True,
    ),
    Driver(
        "tools/plugin_release.py",
        "build",
        ("build", TAG, "--root", "{checkout}", "--output", "{work}/release"),
        prepare=tagged_checkout,
        inputs=("{checkout}/.claude-plugin/marketplace.json",),
        git=True,
        from_checkout=True,
        outputs=("{checkout}/.claude-plugin/marketplace.json",),
    ),
    Driver(
        "tools/plugin_release.py",
        "check",
        ("check", "--root", "{checkout}"),
        prepare=tagged_checkout,
        inputs=("{checkout}/.claude-plugin/marketplace.json",),
        git=True,
        from_checkout=True,
    ),
    Driver(
        "tools/outside_review.py",
        "due",
        ("due", "--root", "{work}/linked"),
        prepare=outside_review,
        inputs=(OUTSIDE_REVIEWS,),
        git=True,
    ),
    Driver(
        "tools/outside_review.py",
        "prompt",
        ("prompt", "deployer", "--root", "{work}/linked", "--clone", "{work}/clone"),
        prepare=outside_review,
        inputs=(OUTSIDE_REVIEWS,),
        git=True,
    ),
    Driver(
        "tools/outside_review.py",
        "record",
        (
            *("record", "--root", "{work}/linked", "--clone", "{work}/prompted", "--agent", "codex", "--minutes", "9"),
            *("--report", f"{PROMPTED}/report.md", "--reported", "1", "--confirmed", "1", "--missed", "0"),
        ),
        prepare=outside_review,
        inputs=(OUTSIDE_REVIEWS, f"{PROMPTED}/scope.json", f"{PROMPTED}/report.md"),
        git=True,
        changes=(OUTSIDE_REVIEWS,),
    ),
    # The scan reads the list, then the commit HEAD names in the checkout copy it lies in.
    Driver(
        "tools/private_scan.py",
        "",
        ("--terms", "{work}/terms.txt"),
        prepare=private_terms,
        inputs=("{work}/terms.txt",),
        git=True,
        from_checkout=True,
    ),
    Driver(
        "tools/private_scan.py",
        "",
        ("--terms", "{work}/terms.txt", "--file", "{work}/body.md"),
        prepare=private_terms,
        inputs=("{work}/terms.txt", "{work}/body.md"),
    ),
    Driver("tools/project_release_sync.py", "", ("--check",), gh=True),
    Driver(
        "tools/record_job_seconds.py",
        "",
        ("1",),
        gh=True,
        from_checkout=True,
        outputs=("{checkout}/tests/validation/job_seconds.json",),
    ),
    Driver("tools/record_job_seconds.py", "", ("--legs",), gh=True, from_checkout=True),
    Driver(
        "tools/release_notes.py",
        "",
        ("v99.0.0", "--from", "HEAD", "--write"),
        inputs=("{checkout}/docs/releasing.md", "{checkout}/docs/upgrade-notes.md"),
        git=True,
        from_checkout=True,
        outputs=("{checkout}/docs/upgrade-notes.md",),
    ),
    Driver(
        "tools/runtime_canary.py",
        "",
        ("--discovery-only",),
        git=True,
        from_checkout=True,
    ),
    Driver(
        "tools/runtime_changelogs.py",
        "",
        ("--summary", "{work}/summary.md"),
        inputs=(
            "{checkout}/.claude/skills/audit-repository/references/guidance.json",
            "{checkout}/tests/fixtures/captured-output/provenance.json",
        ),
        from_checkout=True,
    ),
    Driver(
        "tools/runtime_command_lines.py",
        "",
        ("--runtime", "codex", "--summary", "{work}/summary.md"),
        inputs=("{checkout}/tests/fixtures/captured-output/provenance.json",),
        from_checkout=True,
    ),
    Driver(
        "tools/reader_outputs.py",
        "",
        ("--write",),
        inputs=(
            "{checkout}/tests/fixtures/reader-outputs/forms/frontmatter.parse.json",
            "{checkout}/tests/fixtures/reader-outputs/frontmatter.parse.txt",
        ),
        not_run={
            f"{MISSING} {{checkout}}/tests/fixtures/reader-outputs/frontmatter.parse.txt": (
                "a missing record is one --write writes, as reader_outputs.py's docstring says"
            ),
        },
        prepare=stale(*STALE_RECORDS),
        from_checkout=True,
        outputs=("{checkout}/tests/fixtures/reader-outputs",),
        changes=tuple(f"{{checkout}}/{name}" for name in STALE_RECORDS),
    ),
    Driver(
        "tools/runtime_prompts.py",
        "",
        ("--write",),
        inputs=(f"{{checkout}}/{EVALUATED}/pull.json",),
        git=True,
        from_checkout=True,
        outputs=("{checkout}/docs/runtime-prompts",),
        unnamed_git={
            "grep": "a caller search that fails costs its prompt one lead, as in a review, which goes on without it"
        },
    ),
    Driver(
        "tools/skill_evals.py",
        "",
        ("review-prs", "--scenario", "clean-change", "--model", "haiku", "--records", "{work}/records"),
        prepare=evaluation_records,
        inputs=(f"{{checkout}}/{EVALUATED}/scenario.json", "{work}/records/clean-change/haiku.json"),
        from_checkout=True,
    ),
    Driver(
        "tools/audit_rules.py",
        "",
        ("--write",),
        inputs=(
            "{checkout}/skills/audit-skill/references/judgment.md",
            "{checkout}/skills/audit-skill/references/delegation-and-model.md",
        ),
        from_checkout=True,
        outputs=("{checkout}/skills/ejryan89-code-review-core/references/skill-audit",),
    ),
    # Apart from the driver above, since each copy has its source's name, by which a run is identified.
    Driver(
        "tools/audit_rules.py",
        "",
        ("--write",),
        prepare=stale(*STALE_RULES),
        from_checkout=True,
        outputs=("{checkout}/skills/ejryan89-code-review-core/references/skill-audit",),
        changes=tuple(f"{{checkout}}/{name}" for name in STALE_RULES),
    ),
    Driver(
        "tools/skill_evals.py",
        "",
        ("review-prs", "--scenario", "clean-change", "--model", "haiku"),
        prepare=fake_claude,
        git=True,
        environment={"PATH": FAKE_CLAUDE_PATH},
        from_checkout=True,
    ),
    Driver(
        "tools/skill_reference.py",
        "",
        ("--write", "--root", "{checkout}"),
        inputs=(
            "{checkout}/docs/skills.md",
            "{checkout}/README.md",
            "{checkout}/source.json",
            "{checkout}/skills/repo-cleanup/SKILL.md",
            "{checkout}/deploy-meta/repo-cleanup.json",
        ),
        from_checkout=True,
        outputs=("{checkout}/docs/skills.md",),
    ),
    Driver(
        "tools/skill_shims.py",
        "",
        ("--write",),
        inputs=("{checkout}/.claude/skills/change-skill/SKILL.md",),
        from_checkout=True,
        outputs=("{checkout}/.agents",),
    ),
    # Apart from the driver above, whose missing skill is its own shim's problem, reported once the others are written.
    Driver(
        "tools/skill_shims.py",
        "",
        ("--write",),
        prepare=stale(*STALE_SHIMS),
        from_checkout=True,
        outputs=("{checkout}/.agents",),
        changes=tuple(f"{{checkout}}/{name}" for name in STALE_SHIMS),
    ),
    Driver(
        "tools/worktrees.py",
        "list",
        ("list",),
        prepare=hub,
        git=True,
        unnamed_git={
            "rev-list": "a count git could not take is shown as `?`, one cell of a table that lists the rest",
            "status": "a worktree git could not read is shown as `unreadable`, one row of a table that lists the rest",
        },
    ),
    Driver(
        "tools/worktrees.py",
        "new",
        ("new", "fix", "fault-sample"),
        prepare=hub,
        git=True,
    ),
]
NOT_RUN: dict[str, str] = {
    "tools/claude_import_records.py": (
        "refuses on every platform but macOS before it reads anything, and there starts sandbox-exec, which the "
        "harness stops as any program but git and the process probe /bin/ps; "
        "tests/tools/test_claude_import_records.py drives its records in another shape, its refused writes, "
        "and the runs that fail"
    ),
    "tools/deployable_report.py pin": (
        "reads no file and runs no git or gh through the clients: it starts the program --program names for its "
        "--version through platform_support.run_tool, which the harness stops for any program but git and the "
        "process probe /bin/ps"
    ),
    "tools/python_diagnostics.py": (
        "reads no input a user gives it: unless PYTHONDEVMODE=1 and PYTHONWARNINGS=error are in its environment it "
        "refuses with a usage error before reading anything; with them it copies "
        "tools/unraisable_record.py into a folder it makes under the system temporary directory, parses as JSON the "
        "one line its own probe process prints, runs pytest on whole suites, and reads the records its own child "
        "processes write in that folder, none of which is a file the harness's faults reach; "
        "tests/tools/test_python_diagnostics.py drives it on fixture suites, its refusals and a failed probe included"
    ),
    "tools/deployable_report.py bash": (
        "reads no file and runs no git or gh through the clients: it starts the Bash platform_support.find_bash finds "
        "for its --version through platform_support.run_tool, which the harness stops for any program but git and the "
        "process probe /bin/ps"
    ),
}
