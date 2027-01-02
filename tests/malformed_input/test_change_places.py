"""Every place in a shipped skill's scripts that changes a file, and in a repository tool that changes a tracked one, is
held by a command the fault corpus drives under the change faults, or names why it changes no file a refusal must leave
as it was.

change_scan.py finds each function that calls a change step. A row of HELD names the commands, as their drivers name
them, whose drivers list the files the place changes in `changes`, or in `asked` for a file written only once GitHub
answers, so test_faults_unchangeable.py and test_faults_directory.py run each with each changed file but its first, and
each asked one, read-only, in a read-only folder, or a directory, and hold it to refusing before its first change and
before GitHub is asked. A row of NOT_HELD says why the place changes no file of the user's
that way: a file of the run's own, a throwaway one, a lock, a new file that replaces nothing, or one the harness cannot
reach, with what holds it instead. A place the scan finds that neither table holds, or a row whose place the scan no
longer finds, fails, so a script that starts changing files through one of the steps the scan reads is listed in the
pull request that makes it. A change a program the script starts makes, such as dotnet format, git, or a shell script,
is no call the scan reads: STARTED names each command that changes files that way, with why the harness does not
drive it, and a row naming no driver or script fails.
"""

from __future__ import annotations

from pathlib import Path

import change_scan
import faults
from reader_scan import REPOSITORY

MEMORY_AUDIT = "skills/curate-agent-memory/scripts/memory_audit.py"
CSHARP_LAYOUT = "skills/dotnet-format/scripts/csharp_layout.py"
FLAGS = "skills/flag-review-finding/scripts/flag_review_finding.py"
INSIGHTS = "skills/review-insights/scripts/review_insights.py"
DASHBOARD = "skills/update-pr-dashboard/scripts/dashboard_pipeline.py"
CORE = "skills/ejryan89-code-review-core/scripts"
ACTIVITY = "skills/github-activity-report/scripts/github_activity_report.py"

# Each place, with the commands whose drivers list the files it changes.
HELD: dict[str, tuple[str, ...]] = {
    "memory_audit.delete": (f"{MEMORY_AUDIT} delete",),
    "memory_audit.write_index": (f"{MEMORY_AUDIT} reindex",),
    "dependency_graph.write_graph": ("skills/dotnet-dependencies/scripts/dependency_graph.py graph",),
    "csharp_layout.write_source": (f"{CSHARP_LAYOUT} check", f"{CSHARP_LAYOUT} config"),
    "review_config.write_config": (f"{CORE}/review_config.py write",),
    "review_flags._write_store": (
        f"{FLAGS} add",
        f"{FLAGS} edit",
        f"{FLAGS} resolve",
        f"{INSIGHTS} decide",
        f"{INSIGHTS} decide-custom",
    ),
    "review_state.update_state": (f"{CORE}/review_pipeline.py advance", f"{CORE}/review_pipeline.py enumerate"),
    "review_batches.enumerate_batch": (f"{CORE}/review_pipeline.py enumerate",),
    "dashboard_pipeline.collect": (f"{DASHBOARD} collect",),
    "github_activity_report._record": (ACTIVITY,),
    "review_insights.write_report": (
        f"{INSIGHTS} report",
        f"{INSIGHTS} decide",
        f"{INSIGHTS} decide-custom",
        f"{INSIGHTS} synthesize",
    ),
    # The synthesis files staged beside a report, written by write_report before the report itself.
    "review_synthesis.Staged.write": (f"{INSIGHTS} report",),
    "dashboard_pipeline.rewrite_config": (f"{DASHBOARD} override", f"{DASHBOARD} repository"),
    "update_pr_dashboard._write_owned_section": (
        f"{DASHBOARD} update",
        f"{DASHBOARD} add",
        f"{DASHBOARD} edit",
        f"{DASHBOARD} remove",
    ),
    "update_pr_dashboard.change_items": (f"{DASHBOARD} add", f"{DASHBOARD} edit", f"{DASHBOARD} remove"),
    "update_pr_dashboard.update_dashboard_rows": (f"{DASHBOARD} update",),
    "audit_rules.write": ("tools/audit_rules.py",),
    "outside_review_runs.write_record": ("tools/outside_review.py record",),
    "reader_outputs.write": ("tools/reader_outputs.py",),
    "skill_shims.write": ("tools/skill_shims.py",),
}

RUN = "writes the review run's own files, in the run folder prepare makes and the run's end removes"
LOCK = "makes or removes review_io's lock folder, which every writer under the lock refuses an unchangeable file before"
STEP = "a change step of code-review-core's over ejryan89-skill-core's atomic_file, held through the places calling it"
THROWAWAY = "a throwaway file or folder of its own under the temporary directory, removed when it is done"
ONE_TRACKED = "replaces the one tracked file its command writes, which atomic_file refuses before a copy exists"
SCAFFOLD = (
    "writes a new skill's files where nothing is, and a write that fails part way removes them and puts the skill "
    "reference back, as test_new_skill.py holds"
)
# Each place that changes no file a refused command must leave as it was, with why.
NOT_HELD: dict[str, str] = {
    "review_io.atomic_write_text": STEP,
    "review_io.atomic_write_bytes": STEP,
    "review_io.atomic_write_json": STEP,
    "review_io.ResourceLock._take_file_lock": LOCK,
    "review_io.ResourceLock._claim": LOCK,
    "review_io.ResourceLock._reclaim_stale": LOCK,
    "review_io.ResourceLock._remove_directory": LOCK,
    "review_io._remove_made": LOCK,
    "github_activity_report._history_lock": "removes the lock file it made beside the history, once the history itself "
    "was refused when it cannot be written",
    "review_github.write_request": (
        "writes the request review_post.py sends, in a new folder of its own under the temporary directory, "
        "before any GitHub call; nothing a refused command must leave as it was"
    ),
    "review_input.run": (
        "writes the file the review names in CODE_REVIEW_CONDITION_OUTPUT, a new file of the review's own that it "
        "reads after the run, only once every read is done; the fault driver lists it among the outputs a refused run "
        "leaves unwritten"
    ),
    "skill_inventory.findings": (
        "writes report.findings.json beside the report, a file of the audit's own in the folder the report command "
        "makes, which a rerun replaces whole through atomic_file; test_audit_findings.py holds its write"
    ),
    "working_tree_changes._copy_index": (
        "writes the copy of a checkout's index into a new folder of its own under the temporary directory, removed "
        "when the listing ends; CopiedIndexTests in test_working_tree_changes.py holds the checkout's own index "
        "unchanged"
    ),
    "review_dispatch.next_role": RUN,
    "review_dispatch._check_roles": RUN,
    "review_dispatch.take_results": RUN,
    "review_dispatch._own_retry": RUN,
    "review_dispatch.workflow_script": RUN,
    "review_dispatch.run_host": RUN,
    "review_guard._prune_claims": RUN,
    "review_guard._prune": RUN,
    "review_guard._retire": RUN,
    "review_guard._drop_log": RUN,
    "review_hosts.new_claim": RUN,
    "review_hosts.record_host_process": RUN,
    "review_hosts.write_outcome": RUN,
    "review_hosts._write_diagnostic": RUN,
    "review_hosts.isolated_copilot_environment": RUN,
    "review_pipeline._write_request": RUN,
    "review_pipeline._write_roles": RUN,
    "review_canary.write_prior_records": "writes the records an earlier review left, once each is judged, into a new "
    "run's folder or the new fixture review-document builds",
    "review_pipeline._prepare_run": RUN,
    "review_pipeline._run_enumerate": "removes the new temporary folder it made for a batch it then could not write",
    "review_pipeline._run_prepare": RUN,
    "review_pipeline._archived_review": RUN + ", and the review record pair commit_record creates new",
    "review_pipeline.remove_recorded_run": RUN + ", and the run list naming it",
    "review_pipeline._save_run_list": "the list of runs a batch prepared, the pipeline's own hand-off between commands",
    "review_reviewer_setup._pull_changes": RUN,
    "review_run.remove_run": RUN,
    "review_run._write_run": RUN,
    "review_run.mark_dispatched": RUN,
    "review_runtime.materialize_reviewer": RUN,
    "review_runtime._populate_snapshot": RUN,
    "review_runtime.materialize_source_snapshot": RUN,
    "review_runtime.fetch_source_file": RUN,
    "review_runtime.materialize_source_snapshot_from_github": RUN,
    "review_runtime.write_adapter_request": RUN,
    "review_snapshot._write_diff": RUN,
    "review_snapshot._retake_snapshot": RUN,
    "review_snapshot._document_diffs": RUN,
    "review_specialists._give_condition_files": RUN,
    "review_specialists._write_shared": RUN,
    "review_specialists._write_analyzers": RUN,
    "review_specialists.write_entrypoint_analyzers": RUN,
    "review_specialists._write_role": RUN,
    "review_specialists.build_plan": RUN,
    "review_records.write_record_pair": (
        "creates a new record pair, which commit_record refuses where the record's name is taken or the report's holds "
        "anything but a file, and removes the Markdown it wrote when the JSON write fails and leaves no record; it "
        "replaces only a report an interrupted write left with no record"
    ),
    "review_documents._pdftotext": THROWAWAY,
    "review_documents._read_part": "opens a member of a zip package to read it, by the member and no mode, which the "
    "scan counts as a mode it cannot read; it writes nothing",
    "review_guard.append_to_log": RUN,
    "review_process.start_detached": RUN,
    "review_process._start_session": RUN,
    "github_client.subprocess_downloader": "writes gh's download to the file GitHubClient.download is given: a source "
    "archive in the throwaway folder review_runtime makes for it",
    "module_closure.copy_with_imports": "copies modules into a suite's own fixture; no shipped script calls it",
    "powershell_commands.listed": THROWAWAY,
    "review_document.left_behind": "removes, when a build fails, only the folders that build made by its own make, "
    "which refuses a name already taken: a fixture folder in the output directory, and the temporary or --output "
    "folders and those above them, by os.rmdir, which refuses one holding anything, so no file of the user's is "
    "changed; a refusal before the build writes reaches none of them, so the fault corpus has none to hold, and "
    "test_review_document.py's OutputTests hold it instead",
    "review_document.write_file": "writes a fixture into the --output folder, which must be new or empty, or a new "
    "temporary one",
    "review_synthesis.Staged.stage_run": "makes the synthesis agent's run folder, new for each report",
    "review_synthesis.Staged.discard_run": "removes the synthesis run folder the report it stages for made",
    "review_synthesis.remove_run": "removes a synthesis run folder once its result is recorded or a fresh one replaces "
    "it",
    "review_synthesis.spend_claim": "moves the synthesis run folder's run.json to the next attempt, replacing it "
    "whole, once recording found the current one claimed",
    "hub_state.write_record": "the record the shepherd's tick keeps of a clone's shared git configuration, hooks, and "
    "info files in the clone's git directory, written whole through json_writer.write; a failure is a problem line "
    "beside the report, never a refusal",
    "json_writer.write": "ejryan89-skill-core's JSON write over atomic_file, held through the places calling it",
    "refusing_rename.rename_or_refuse": (
        "ejryan89-skill-core's rename that refuses an existing destination, held through the places calling it: "
        "review_io's lock move-back, which LOCK names"
    ),
    "repo_cleanup.save_plan": "a plan or sweep record in the folder a sweep made for them",
    "repo_cleanup.prune_empty_parents": "removes, by rmdir, only the empty folders a confirmed worktree removal left",
    "tree_removal.remove_tree": "ejryan89-skill-core's removal of a folder, held through the places calling it",
    "repo_cleanup.delete_orphan": (
        "deletes one orphan directory the user confirmed; each confirmation is its own step, ending in its own "
        "DELETED_DIR or PRESERVED line, as the exit table says, never one refusal for several"
    ),
    "new_skill.scaffold": SCAFFOLD,
    "new_skill._remove_scaffold": SCAFFOLD,
    "new_skill.scaffold_repository": SCAFFOLD,
    "claude_import_records.write": (
        "writes both files only after running Claude Code on every document, and the harness stops a run that starts "
        "any program but git; it asks atomic_file.refuse_unreplaceable of each before the first, which "
        "test_claude_import_records.py holds"
    ),
    "record_job_seconds.main": ONE_TRACKED,
    "release_notes.main": ONE_TRACKED,
    "runtime_prompts.write": (
        "writes the samples that differ only after rendering every one, which starts a program, and the harness stops "
        "a run that starts any but git; it asks atomic_file.refuse_unreplaceable of each before the first, which "
        "test_runtime_prompts.py holds with a read-only sample among several"
    ),
    "skill_evals.write_results": ONE_TRACKED,
    "skill_reference.write": ONE_TRACKED,
}


CLEANUP = "skills/repo-cleanup/scripts/repo_cleanup.py"
GIT_REMOVES = (
    "git deletes the branches and removes the worktrees the user confirmed, each its own step ending in its own line, "
    "never one refusal for several, as its exit table says; the harness starts no program but git, and its git faults "
    "fail every git command"
)
# Each command that changes files through a program it starts, which the scan does not read, named as its driver is or
# by its script, with why the harness does not drive it under the change faults.
STARTED: dict[str, str] = {
    "skills/dotnet-format/scripts/run_dotnet_format.py": (
        "fix runs dotnet format, which rewrites the listed files itself; the harness starts no program but git, and a "
        "fix that fails part way names each file the formatter saved and each it did not on SAVED and UNFINISHED lines"
    ),
    f"{CLEANUP} delete-local": GIT_REMOVES,
    f"{CLEANUP} force-delete": GIT_REMOVES,
    f"{CLEANUP} remove-directory": GIT_REMOVES,
    f"{CLEANUP} sweep": GIT_REMOVES + ", and git fast-forwards each main worktree a sweep syncs",
    "skills/update-coding-agent-skills/scripts/update.sh": (
        "a Bash script, which the scan does not read: it runs git and the deployer, whose own changes the deployer "
        "journals and rolls back"
    ),
}


def problems(
    places: set[str], held: dict[str, tuple[str, ...]], not_held: dict[str, str], changing: set[str]
) -> list[str]:
    """What is wrong with the tables against the places the scan found and the commands whose drivers list the files
    they change: a place neither table holds, a row whose place the scan no longer finds, a place in both, a command a
    row names that no such driver runs, a reason left blank, and such a driver whose command no row names."""
    rows = set(held) | set(not_held)
    named = {command for commands in held.values() for command in commands}
    found = [f"{place}: no row holds it; list it in HELD or NOT_HELD" for place in sorted(places - rows)]
    found += [f"{row}: the scan no longer finds it; remove the row" for row in sorted(rows - places)]
    found += [f"{row}: in HELD and NOT_HELD" for row in sorted(set(held) & set(not_held))]
    found += [f"{command}: no driver lists the files it changes" for command in sorted(named - changing)]
    found += [f"{row}: names no reason" for row, reason in sorted(not_held.items()) if not reason.strip()]
    found += [
        f"{command}: its driver lists the files it changes, but no row names it" for command in sorted(changing - named)
    ]
    return found


def test_each_command_named_as_changing_files_through_a_program_it_starts_is_one_there_is() -> None:
    drivers = {driver.name for driver in faults.DRIVERS}
    unknown = [name for name in STARTED if name not in drivers and not (REPOSITORY / name).is_file()]
    assert unknown == [], "a STARTED row names a driver's command or a shipped skill's script"
    assert [name for name, reason in STARTED.items() if not reason.strip()] == []


def test_every_place_that_changes_a_file_is_held_or_named_not_held_and_every_row_a_place() -> None:
    changing = {driver.name for driver in faults.DRIVERS if driver.changes or driver.asked}
    places = {*change_scan.skill_places(), *change_scan.tool_places()}
    assert problems(places, HELD, NOT_HELD, changing) == []


def test_an_unlisted_place_fails_and_a_listed_one_passes() -> None:
    held: dict[str, tuple[str, ...]] = {"module.write": ("entry.py write",)}
    not_held = {"module.cache": "a throwaway file of its own"}
    changing = {"entry.py write"}
    assert problems({"module.write", "module.cache"}, held, not_held, changing) == []
    assert problems({"module.write", "module.cache", "module.delete"}, held, not_held, changing) == [
        "module.delete: no row holds it; list it in HELD or NOT_HELD"
    ]
    assert problems({"module.write"}, held, not_held, changing) == [
        "module.cache: the scan no longer finds it; remove the row"
    ]
    assert problems({"module.write", "module.cache"}, held, {"module.cache": " "}, changing) == [
        "module.cache: names no reason"
    ]
    assert problems({"module.write", "module.cache"}, held, not_held, {"other.py move"}) == [
        "entry.py write: no driver lists the files it changes",
        "other.py move: its driver lists the files it changes, but no row names it",
    ]
    assert problems({"module.write"}, held, {"module.write": "why"}, changing) == ["module.write: in HELD and NOT_HELD"]


def test_the_scan_finds_each_spelling_of_a_change_and_nothing_else() -> None:
    source = (
        "import os, shutil as sh, json_writer\n"
        "from atomic_file import replace_text as put, create_bytes\n"
        "from review_io import atomic_write_json\n"
        "from tree_removal import remove_tree\n"
        "def unlinked(path):\n    path.unlink()\n"
        "def replaced(a, b):\n    os.replace(a, b)\n"
        "def moved(a, b):\n    sh.move(a, b)\n"
        "def removed(path):\n    remove_tree(path)\n"
        "def written(path):\n    json_writer.write(path, {})\n"
        "def stepped(path):\n    put(path, '')\n"
        "def outer(path):\n    def inner():\n        path.write_text('')\n    return inner()\n"
        "class Store:\n    def save(self, path):\n        atomic_write_json(path, {})\n"
        "def promoted(staging, result):\n    staging.replace(result)\n"
        "def text(value):\n    return value.replace('a', 'b')\n"
        "def listed(items):\n    items.remove(1)\n"
        "def streamed(stream):\n    stream.write('x')\n"
        "def created(path):\n    create_bytes(path, b'')\n"
        "def made(path):\n    path.mkdir()\n"
        "def unimported(path):\n    replace_text(path, '')\n"
        "def os_path(path):\n    return os.path.exists(path)\n"
    )
    assert change_scan.changing_places("module", source) == [
        "module.unlinked",
        "module.replaced",
        "module.moved",
        "module.removed",
        "module.written",
        "module.stepped",
        "module.outer",
        "module.Store.save",
        "module.promoted",
    ]


def test_an_open_that_can_change_a_file_is_a_step_and_a_read_or_a_create_is_none() -> None:
    source = (
        "import io, shutil, tarfile\nfrom shutil import copy2 as copy\n"
        "def replaced(path):\n    path.open('wb')\n"
        "def appended(path):\n    open(path, 'a', encoding='utf-8')\n"
        "def updated(path):\n    io.open(path, mode='r+b')\n"
        "def named(path):\n    path.open(mode='w')\n"
        "def computed(path, mode):\n    path.open(mode)\n"
        "def unpacked(path, options):\n    open(path, **options)\n"
        "def spread(arguments):\n    open(*arguments)\n"
        "def copied(a, b):\n    shutil.copyfile(a, b)\n"
        "def copied_whole(a, b):\n    copy(a, b)\n"
        "def merged(a, b):\n    shutil.copytree(a, b, dirs_exist_ok=True)\n"
        "def read(path):\n    path.open()\n    open(path)\n    open(path, 'rb')\n    path.open(encoding='utf-8')\n"
        "def created(path):\n    path.open('xb')\n"
        "def archive(path):\n    tarfile.open(path, 'w')\n"
    )
    assert change_scan.changing_places("module", source) == [
        "module.replaced",
        "module.appended",
        "module.updated",
        "module.named",
        "module.computed",
        "module.unpacked",
        "module.spread",
        "module.copied",
        "module.copied_whole",
        "module.merged",
    ]


def test_a_tool_is_read_for_the_one_write_of_a_tracked_file_and_its_throwaway_writes_are_no_places(
    tmp_path: Path,
) -> None:
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "generate.py").write_text(
        "import atomic_file\nfrom atomic_file import replace_tracked as put\n"
        "def written(root):\n    atomic_file.replace_tracked(root, NAME, '')\n"
        "def renamed(root):\n    put(root, NAME, '')\n"
        "def throwaway(path):\n    path.write_text('')\n    path.unlink()\n",
        encoding="utf-8",
    )
    (tmp_path / "tools" / "test_generate.py").write_text("def x(p):\n    put(p, NAME, '')\n", encoding="utf-8")
    assert change_scan.tool_places(tmp_path) == ["generate.written", "generate.renamed"]


def test_a_module_s_own_step_resolves_by_its_name_and_its_stated_limits_are_not_read() -> None:
    own = (
        "def atomic_write_text(path, text):\n    pass\n"
        "def atomic_write_json(path, value):\n    atomic_write_text(path, '')\n"
    )
    assert change_scan.changing_places("review_io", own) == ["review_io.atomic_write_json"]
    limits = (
        "import os\n"
        "def handed_on(paths):\n    list(map(os.remove, paths))\n"
        "remove = os.remove\n"
        "def rebound(path):\n    remove(path)\n"
        "def a_file(handle):\n    handle.write('x')\n"
        "def a_descriptor(descriptor):\n    os.fdopen(descriptor, 'wb')\n"
        "def a_low_open(path):\n    os.open(path, os.O_WRONLY | os.O_TRUNC)\n"
        "def a_mode_or_time(path):\n    path.chmod(0o600)\n    path.touch()\n    os.utime(path)\n"
    )
    assert change_scan.changing_places("module", limits) == []


def test_skill_modules_leaves_out_every_suite_suite_names_names(tmp_path: Path) -> None:
    # A suite is told from a module by suite_names' rule, in every form it allows and any case, not by a test_ prefix.
    scripts = tmp_path / "skills" / "fixture" / "scripts"
    scripts.mkdir(parents=True)
    for name in (
        "module.py",
        *("Test_reader.py", "reader_test.py", "reader-test.py", "reader.test.py", "test-reader.py"),
    ):
        (scripts / name).write_text("VALUE = 1\n", encoding="utf-8")
    assert [name for name, _ in change_scan.skill_modules(tmp_path)] == ["module"]


def test_skill_modules_leaves_out_an_apple_double_sidecar_and_keeps_any_other_dot_underscore_module(
    tmp_path: Path,
) -> None:
    # macOS writes `._module.py` beside module.py on a FAT, exFAT, or SMB volume; a `._` file without the AppleDouble
    # header, or with no sibling, is the checkout's own.
    scripts = tmp_path / "skills" / "fixture" / "scripts"
    scripts.mkdir(parents=True)
    (scripts / "module.py").write_text("VALUE = 1\n", encoding="utf-8")
    (scripts / "._module.py").write_bytes(b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X        \x00\x02")
    (scripts / "._own.py").write_text("VALUE = 2\n", encoding="utf-8")
    assert [path.name for _, path in change_scan.skill_modules(tmp_path)] == ["._own.py", "module.py"]
