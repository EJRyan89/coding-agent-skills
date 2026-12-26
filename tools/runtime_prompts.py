"""Keep a sample of the prompt a script writes at runtime for each subagent role RENDERERS names, for audit-skill.

Usage:
  python tools/runtime_prompts.py           report every missing, stale, or extra sample, each on a STALE <sample>
                                            line
  python tools/runtime_prompts.py --write   render every sample again, remove the extra ones, then report each sample
                                            still not current on a STALE <sample> line

Either prints a FAILED line naming the skill or the path when a skill's prompts cannot be rendered, whatever its
renderer raised, or a sample cannot be read or written; that is never reported as a stale sample.

Exit status:
  0  every sample is current, with or without --write
  1  a STALE line for a missing, stale, or extra sample, --write's for one still not current after it wrote, or a last
     line FAILED <reason>
  2  a usage error, or a FAILED line when a skill's prompts cannot be rendered or a sample cannot be read or written

A skill whose subagent reads a prompt file a script writes at runtime shows the audit nothing of that prompt in its own
files. This tool renders the prompts of the roles it samples from the repository's fixtures, the way a fixture canary
does, with no model and no network, in a throwaway folder under the system temporary directory, and keeps each as
docs/runtime-prompts/<skill>/<role>.txt, where `skill_inventory.py scan` measures it. RENDERERS names the skills and
each renderer the roles it samples, from fixed inputs. The throwaway folder reads as <temp> and this checkout as
<source>, so a sample names no machine's paths and renders the same everywhere; its paths are therefore shorter than a
real run's, and its estimate slightly low.
The entrypoint sample replaces the fixture's generated commit IDs with <base-commit> and <head-commit>.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import contextlib
import dataclasses
import importlib.util
import os
import re
import shutil
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from types import ModuleType
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))
sys.path.insert(0, str(sibling_scripts("review-document")))
sys.path.insert(0, str(sibling_scripts("review-insights")))

import atomic_file
import file_presence
import json_reader
import json_writer
import path_containment
import path_keys
import private_folder
import review_dispatch
import review_document
import review_hosts
import review_pipeline
import review_run
import review_synthesis
from executable_locator import PYTHON
from git_client import GitClient

from tools import skill_evals_runs, skill_evals_scenarios
from tools.checkout import checkout_root
from tools.stale_lines import report

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SAMPLES = Path("docs") / "runtime-prompts"
SCENARIOS = REPOSITORY_ROOT / "tests" / "fixtures" / "skill-evals" / "review-prs"
REVIEWER_SCENARIOS = REPOSITORY_ROOT / "tests" / "fixtures" / "skill-evals" / "review-repository"
# The pull request review-prs samples, which its generic reviewer reviews.
PULL_FIXTURE = SCENARIOS / "clean-change"
# The pull request whose new skill the suite's skill-audit specialist audits, from the measurements it is given.
SKILL_FIXTURE = SCENARIOS / "skill-audit-grants"
# The pull request that adds a binary the review cannot read, whose facts its generic reviewer's prompt names.
BINARY_FIXTURE = SCENARIOS / "binary-from-package"
# The pull request whose change to a function other files call reaches its reviewer as a shared-path lead.
SHARED_PATH_FIXTURE = SCENARIOS / "shared-path-ungated"
# The archive review-insights samples the synthesis of, over its repository and date range.
INSIGHTS_FIXTURE = REPOSITORY_ROOT / "tests" / "fixtures" / "skill-evals" / "review-insights" / "synthesis"
# The design document review-document samples, reviewed whole by the design-review specialist.
DESIGN_DOCUMENT = SCENARIOS / "design-clean" / "head" / "docs" / "design" / "export-download-links.md"
# The audit-repository repository skill's script, whose briefs its readers follow. A repository skill is no sibling
# sibling_scripts reaches, so its module is loaded from its file and never put on sys.path.
AUDIT_REPOSITORY_SCRIPT = REPOSITORY_ROOT / ".claude" / "skills" / "audit-repository" / "scripts"
AUDIT_REPOSITORY_SCRIPT /= "audit_repository.py"
# The name its module is registered under, which no import of the script or anything else uses.
AUDIT_REPOSITORY_MODULE = "_runtime_prompts_audit_repository"
WRITE_HINT = "run python tools/runtime_prompts.py --write"
# A placeholder for the throwaway folder or the checkout and the rest of the path that follows it.
PLACEHOLDER_PATH = re.compile(r"(<temp>|<source>)([\\/][^\s`'\"<>]*)")


# Each write the tracked-write policy of tests/validation/fsops_platform.py finds here that is no write of a tracked
# file, with why.
TRACKED_WRITES_ALLOWED = {
    "tempfile.mkdtemp": "makes the folder the samples are rendered in, under the temporary directory",
    "shutil.copytree": "copies the pull request fixture into the folder tempfile.mkdtemp made",
    "shutil.copyfile": "copies the design document fixture into the folder tempfile.mkdtemp made",
    "json_writer.write": "writes a fixture's configuration or pull record in the folder tempfile.mkdtemp made",
    "mkdir": "makes a fixture's folder in the folder tempfile.mkdtemp made",
    "write_text": "writes a fixture's staged result in the folder tempfile.mkdtemp made",
    "shutil.rmtree": "removes the folder tempfile.mkdtemp made once the samples are rendered",
    "unlink": "removes a sample no role renders any more, after refuse_linked_folders refuses a link on the way to it",
    "rmdir": "removes a role's folder no sample is left in, after refuse_linked_folders refuses a link on the "
    "way to it",
}


INDIRECTION_ALLOWED = {
    "_audit_repository_module": (
        "loads audit-repository's script from its file, since a repository skill is no sibling sibling_scripts "
        "reaches and validation's mypy_path names only a skills/<name>/scripts directory on sys.path; the file is "
        "named by AUDIT_REPOSITORY_SCRIPT, a literal path"
    ),
}


PRESENCE_ALLOWED = {
    "_prepared_prompts": (
        "a throwaway folder's cleanup in a finally, which an error of the stat must not replace; the folder's own "
        "removal after the render repeats it"
    ),
    "copilot_entrypoint": (
        "a throwaway folder's cleanup in a finally, which an error of the stat must not replace; the folder's own "
        "removal after the render repeats it"
    ),
}


class RenderError(RuntimeError):
    pass


def _prepared_prompts(fixture: Path, directory: Path) -> dict[str, str]:
    """Each role's prompt that `prepare --canary --fixture` writes, under a configuration of its own. The run goes
    through the pipeline's own removal, since it holds the fixture repository whose object files git leaves
    read-only."""
    config = directory / "config.json"
    json_writer.write(config, skill_evals_runs.review_config(directory), indent=2)
    run = directory / "run"
    try:
        prepared = review_pipeline.prepare_fixture(fixture, host="claude-code", config_path=config, run_directory=run)
        return {role["id"]: Path(role["prompt_file"]).read_text(encoding="utf-8") for role in prepared["roles"]}
    finally:
        if run.exists():  # a throwaway folder's cleanup, which the folder's own removal after the render repeats
            review_run.remove_run(run)


def review_prs(directory: Path) -> dict[str, str]:
    return {
        **_prepared_prompts(PULL_FIXTURE, directory),
        "skill-audit": _prepared_prompts(SKILL_FIXTURE, directory)["skill-audit"],
        "generic-review-binary": _prepared_prompts(BINARY_FIXTURE, directory)["generic-review"],
        "generic-review-shared-path": _prepared_prompts(SHARED_PATH_FIXTURE, directory)["generic-review"],
        "copilot-entrypoint": copilot_entrypoint(directory / "copilot"),
    }


def read_pull_record(path: Path) -> dict[str, Any]:
    """A scenario fixture's pull request record, or RenderError when it cannot be read or is not a JSON object. Its
    fields go on to the review pipeline, which reads each by kind."""
    try:
        pull = json_reader.read_file(path)
    except (OSError, ValueError) as exc:  # unreadable, not UTF-8, not JSON, or nested past the reader's limit
        raise RenderError(f"cannot read {path.name}: {exc}") from exc
    if not isinstance(pull, dict):
        raise RenderError(f"{path.name} is not a JSON object")
    return pull


def copilot_fixture(directory: Path) -> Path:
    """The pull fixture with a nondelegating trusted entrypoint and an open human comment, for the bounded host."""
    fixture = directory / "fixture"
    shutil.copytree(PULL_FIXTURE, fixture, ignore=file_presence.sidecars)
    manifest = {
        "schema_version": 1,
        "id": "copilot-entrypoint",
        "protocol_version": 1,
        "supports": ["initial", "re-review"],
        "required_capabilities": ["isolated-added-root", "read-diff", "write-result"],
        "entrypoint": "review/SKILL.md",
        "resources": [],
        "agent_profiles": [],
    }
    for tree in ("base", "head"):
        reviewer = fixture / tree / "review"
        reviewer.mkdir()
        json_writer.write(reviewer / "manifest.json", manifest)
        (reviewer / "SKILL.md").write_text("Review the change for correctness and report defects.\n", encoding="utf-8")
    pull_path = fixture / "pull.json"
    pull = read_pull_record(pull_path)
    pull["manifest_path"] = "review/manifest.json"
    pull["threads"] = [
        {
            "author": "reviewer",
            "path": "shortfalls.go",
            "line": 1,
            "body": "Please check the changed behavior.",
            "url": "https://example.invalid/review/1",
            "outdated": False,
        }
    ]
    json_writer.write(pull_path, pull)
    return fixture


def copilot_entrypoint(directory: Path) -> str:
    """Render the real bounded host's prompt through prepare and run_copilot, with a recording CLI and no model."""
    fixture = copilot_fixture(directory)
    config = directory / "config.json"
    configuration = skill_evals_runs.review_config(directory)
    configuration["runtime"] = "copilot-cli"
    json_writer.write(config, configuration)
    run = directory / "run"
    prompts: list[str] = []

    def runner(
        arguments: Sequence[str], cwd: Path, environment: Mapping[str, str], stdin: str
    ) -> review_hosts.ProcessResult:
        if "--version" in arguments:
            return review_hosts.ProcessResult(0, "GitHub Copilot CLI 1.0.88", "")
        prompts.append(stdin)
        review_hosts.staging_path(run, 1).write_text('{"status": "complete"}', encoding="utf-8")
        return review_hosts.ProcessResult(0, "", "")

    try:
        prepared = review_pipeline.prepare_fixture(fixture, host="copilot-cli", config_path=config, run_directory=run)
        services = review_run.Services(copilot_runner=runner, copilot_executable="copilot")
        with review_hosts.host_lock(run):
            claim = review_hosts.new_claim(run, generation=0, now=services.clock())
        review_dispatch.run_host(run, claim["token"], services)
        host = review_hosts.host_state(run, probe=services.probe, now=services.clock())
        if host.outcome != "dispatched":
            raise RenderError(f"Copilot prompt fixture host {host.status}/{host.outcome}: {host.reason}")
        request = json_reader.read_file(Path(prepared["request_path"]))
        pull = request["pull_request"]
        return prompts[0].replace(pull["base_sha"], "<base-commit>").replace(pull["head_sha"], "<head-commit>")
    finally:
        if run.exists():  # a throwaway folder's cleanup, which the folder's own removal after the render repeats
            review_run.remove_run(run)


def review_document_prompts(directory: Path) -> dict[str, str]:
    # A copy outside any checkout, so the fixture is named the same wherever this checkout is.
    document = directory / DESIGN_DOCUMENT.name
    shutil.copyfile(DESIGN_DOCUMENT, document)
    built = review_document.build(document, "none", directory / "document", GitClient())
    fixture = next(line.removeprefix("FIXTURE ") for line in built if line.startswith("FIXTURE "))
    return _prepared_prompts(Path(fixture), directory)


def review_repository(directory: Path) -> dict[str, str]:
    """Two specialists' prompts, each from a scenario that routes it, with the reviewer placed as a run places it: the
    sibling-spellings specialist's, which a fix's title routes and which is given the closing issue, from the scenario
    that plants a fix closing only the reproduced spelling; and the reader-change specialist's, which names each file
    it must read, from the scenario whose refactor drops a form a reader reported. They are the roles sampled for this
    skill: the closing issue and the files to read are what review-repository adds to a prompt, and the other
    specialists the scenarios route are written by the same pipeline that writes review-prs' samples."""
    sampled = {"sibling-spellings": "open-spelling", "reader-change": "reader-drop"}
    prompts: dict[str, str] = {}
    for role, name in sampled.items():
        scenario = skill_evals_scenarios.load_scenario("review-repository", REVIEWER_SCENARIOS / name)
        with skill_evals_scenarios.reviewed_fixture(scenario) as fixture:
            prompts[role] = _prepared_prompts(fixture, directory)[role]
    return prompts


def _audit_repository_module() -> ModuleType:
    """audit-repository's script, registered in sys.modules under a name no import uses before it runs: a
    dataclass looks its class's module up there when an annotation is a string, as the script's are."""
    spec = importlib.util.spec_from_file_location(AUDIT_REPOSITORY_MODULE, AUDIT_REPOSITORY_SCRIPT)
    if spec is None or spec.loader is None:
        raise RenderError(f"cannot load {AUDIT_REPOSITORY_SCRIPT.as_posix()}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def audit_repository(directory: Path) -> dict[str, str]:
    """The brief of each audit a reader follows, built by the script's own brief writers from fixed inputs in place of
    what git, gh, and the guidance record give a run: the release audit's and the rotation audit's for the deployer
    area, the guidance audit's for Claude Code with the files the script names for it, and the twin sweep's for a fix
    merged on its own and one a merge train landed. What an area or a runtime adds is the script's own, so a change to
    it changes the sample; the fixed changes, pages, and fixes stand for a run's, and the commits read as <base-commit>
    and <head-commit>."""
    module = _audit_repository_module()
    area, base, head = module.DEPLOYER, "<base-commit>", "<head-commit>"
    changes = [module.Change("M", "deployer/pipeline.py"), module.Change("A", "deployer/plan.py")]
    pages = [
        module.Page("https://example.com/skills", "claude-code", "how skills are found and loaded", ("v1.1.0",)),
        module.Page("https://example.com/sub-agents", "claude-code", "how subagents are defined and started", ()),
    ]
    changelog = module.Changelog("claude-code", "https://example.com/changelog", "markdown", "1.2.0")
    fix = module.Fix(
        "0" * 40,
        "fix(deployer): refuse a link in a skill's folder",
        1,
        ("if path.is_symlink():",),
        (module.Hit("deployer/plan.py", 12, "    if path.is_symlink():"),),
        False,
        removed=True,
    )
    landed = dataclasses.replace(fix, commit="1" * 40, pull=2, base="2" * 40)
    tracked = {path for path, _ in module.RUNTIME_FACTS["claude-code"]}
    return {
        "release": module.release_brief(area, changes, "v1.1.0", base, head),
        "rotation": module.rotation_brief(area, ["deploy.py", "deployer/plan.py"], head, [module.Issue(1, "A title")]),
        "guidance": module.guidance_brief(
            "Claude Code", pages, module.subject_facts("claude-code", tracked), head, changelog
        ),
        "twins": module.twin_brief([fix, landed], "v1.1.0", base, head, 1, 1),
    }


def review_insights(directory: Path) -> dict[str, str]:
    # The prompt Staged.stage_run writes into a synthesis run, with the throwaway folder as the run.
    scenario = skill_evals_scenarios.load_scenario("review-insights", INSIGHTS_FIXTURE)
    if scenario.repository is None or scenario.period is None:
        raise RenderError(f"{INSIGHTS_FIXTURE.name} is no synthesis scenario: it names no repository or date range")
    start, end = scenario.period
    prompt = review_synthesis.prompt_text(
        directory,
        script=REPOSITORY_ROOT / "skills" / "review-insights" / "scripts" / "review_insights.py",
        report_path=directory / "insights.json",
        repositories=[scenario.repository],
        span=f"{start} to {end}",
    )
    return {"synthesis": prompt}


# Each skill whose subagent reads a prompt a script writes at runtime, and how to render its prompts: from a throwaway
# folder, each role's prompt.
Renderers = dict[str, Callable[[Path], dict[str, str]]]
RENDERERS: Renderers = {
    "audit-repository": audit_repository,
    "review-document": review_document_prompts,
    "review-insights": review_insights,
    "review-prs": review_prs,
    "review-repository": review_repository,
}


def normalized(text: str, directory: Path) -> str:
    """The prompt with the throwaway folder as <temp> and this checkout as <source>; fails on any path left."""
    for path, placeholder in ((directory, "<temp>"), (REPOSITORY_ROOT, "<source>")):
        text = text.replace(str(path), placeholder).replace(path.as_posix(), placeholder)
    # The rest of each such path with forward slashes, so a sample reads the same whatever separator renders it.
    text = PLACEHOLDER_PATH.sub(lambda match: match.group(1) + match.group(2).replace("\\", "/"), text)
    # A command a prompt hands the reviewer names Python by the platform's command; a sample names it as Windows does.
    text = text.replace(f'{PYTHON} -B "', 'python -B "')
    temporary = path_containment.resolved_path(tempfile.gettempdir())
    for left in (str(temporary), temporary.as_posix()):
        if left.casefold() in text.casefold():
            raise RenderError(f"a rendered prompt still names {left}")
    return text


def rendered(renderers: Renderers) -> dict[Path, str]:
    """Every sample, by its path relative to the repository root."""
    samples: dict[Path, str] = {}
    for skill, render in sorted(renderers.items()):
        directory = path_containment.resolved_path(
            tempfile.mkdtemp(prefix="runtime-prompt-", dir=private_folder.temporary_directory())
        )
        try:
            try:
                prompts = render(directory)
            except RenderError:
                raise
            # A renderer runs a skill's own pipeline, whose errors are its own; any of them is a render failure, never
            # a stale sample.
            except Exception as exc:
                raise RenderError(f"{skill}'s prompts cannot be rendered: {type(exc).__name__}: {exc}") from exc
            samples.update(
                {SAMPLES / skill / f"{role}.txt": normalized(text, directory) for role, text in prompts.items()}
            )
        finally:
            shutil.rmtree(directory)
    return samples


def _sample(root: Path, relative: Path) -> str | None:
    """A sample's text, or None when it is not UTF-8 and so differs from every rendered prompt."""
    try:
        return (root / relative).read_text(encoding="utf-8")
    except UnicodeError:
        return None
    except OSError as exc:
        raise RenderError(f"cannot read {relative.as_posix()}: {exc}") from exc


def _present(root: Path, relative: Path) -> bool:
    """Whether a sample is there; one whose stat fails, or a folder in its place, is a RenderError, never missing."""
    try:
        return file_presence.is_present(root / relative)
    except OSError as exc:
        raise RenderError(f"cannot read {relative.as_posix()}: {exc}") from exc


def _raise(error: OSError) -> None:
    raise error


def _listed(root: Path) -> tuple[list[Path], list[Path]]:
    """The files, every entry that is not a folder, and the folders below the samples folder, each sorted, or none when
    there is no such folder. One whose stat fails, a file in its place, or a folder below it that cannot be listed is
    a RenderError, never an empty folder: os.walk raises there, where rglob would match nothing. The AppleDouble
    sidecars macOS writes beside each sample on a FAT, exFAT, or SMB volume are no samples: `file_presence.listed`
    leaves them out of each folder's listing."""
    samples = root / SAMPLES
    files: list[Path] = []
    folders: list[Path] = []
    try:
        if not file_presence.is_directory(samples):
            return [], []
        for folder, _, names in os.walk(samples, onerror=_raise):
            if Path(folder) != samples:
                folders.append(Path(folder))
            own = {path.name for path in file_presence.listed(Path(folder))}
            files.extend(Path(folder, name) for name in names if name in own)
    except OSError as exc:
        raise RenderError(f"cannot read {SAMPLES.as_posix()}: {exc}") from exc
    return sorted(files, key=path_keys.path_order), sorted(folders, key=path_keys.path_order)


def problems(root: Path, renderers: Renderers | None = None) -> list[str]:
    """Every sample that is missing, differs from what renders now, or renders from nothing; empty when current."""
    expected = rendered(RENDERERS if renderers is None else renderers)
    found: list[str] = []
    for relative, text in sorted(expected.items(), key=lambda sample: path_keys.path_order(sample[0])):
        if not _present(root, relative):
            found.append(f"{relative.as_posix()} does not exist; {WRITE_HINT}")
        elif _sample(root, relative) != text:
            found.append(f"{relative.as_posix()} is stale; {WRITE_HINT}")
    found.extend(
        f"{path.relative_to(root).as_posix()} is no rendered prompt; {WRITE_HINT}"
        for path in _listed(root)[0]
        if path.relative_to(root) not in expected
    )
    return found


def _removable(root: Path, expected: Mapping[Path, str]) -> tuple[list[Path], list[Path]]:
    """The extra files and the folders their removal leaves empty, the deepest folder last, once each is asked whether
    it can be removed: one that is read-only, or whose folder is, is a RenderError before anything is written or
    removed, so a refusal leaves the samples as they were rather than half rewritten.

    An extra whose stat the file system refuses cannot be asked; removing it needs no stat, so its removal answers,
    and a failure there is the RenderError write raises."""
    files, folders = _listed(root)
    kept = [root / relative for relative in expected]
    extras = [path for path in files if path.relative_to(root) not in expected]
    emptied = [folder for folder in folders if not any(path_containment.within(path, folder) for path in kept)]
    for path in [*extras, *emptied]:
        try:
            refused = atomic_file.is_read_only(path) or atomic_file.is_read_only(path.parent)
        except OSError:
            continue
        if refused:
            shown = path.relative_to(root).as_posix()
            raise RenderError(f"cannot remove {shown}: it or its folder is read-only; make it writable, then rerun")
    return extras, emptied


@contextlib.contextmanager
def _writing(relative: Path) -> Iterator[None]:
    """An OSError met while a sample is written, or asked whether it can be, as the RenderError naming it."""
    try:
        yield
    except OSError as exc:
        raise RenderError(f"cannot write {relative.as_posix()}: {exc}") from exc


def write(root: Path, renderers: Renderers | None = None) -> None:
    """Render every sample again and remove the extra ones. Each sample is replaced through a copy beside it, so a
    symbolic link in a sample's place, a link to nothing included, is replaced itself and never followed to create
    or change the file it leads to, and nothing is written or removed through a link at a folder on the way. A sample
    that cannot be replaced, as atomic_file.refuse_unreplaceable reads it, is a RenderError naming it before any is
    written or removed."""
    expected = rendered(RENDERERS if renderers is None else renderers)
    extras, emptied = _removable(root, expected)
    for relative in expected:
        with _writing(relative):
            atomic_file.refuse_unreplaceable(root, relative)
    for relative, text in expected.items():
        with _writing(relative):
            atomic_file.replace_tracked(root, relative, text)
    # Each extra file, then each folder left empty, the deepest first.
    for path in [*extras, *reversed(emptied)]:
        try:
            atomic_file.refuse_linked_folders(root, path.relative_to(root))
            if path in extras:
                path.unlink()
            else:
                path.rmdir()
        except OSError as exc:
            raise RenderError(f"cannot remove {path.relative_to(root).as_posix()}: {exc}") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--write", action="store_true", help="render every sample again and remove the extra ones")
    parser.add_argument("--root", type=checkout_root, default=REPOSITORY_ROOT, help=argparse.SUPPRESS)
    arguments = parser.parse_args(argv)
    try:
        if arguments.write:
            write(arguments.root)
        found = problems(arguments.root)
    except (OSError, RenderError) as exc:
        print(f"FAILED {exc}", file=sys.stderr)
        return 2
    return report(found)


if __name__ == "__main__":
    run_main(main, errors="backslashreplace")
