"""The deployment pipeline: select, render, validate, and apply under a journal.

This module orchestrates a run: the lock, recovery, the journal, and the commit. The menu is in selection.py, the
per-item plan and its execution in plan.py, the reports in report.py, and --migrate-from in migrate.py.
"""

from __future__ import annotations

import argparse
import dataclasses
import functools
import sys
import time
from pathlib import Path
from typing import TextIO, assert_never

import json_writer

from . import (
    config,
    errors,
    journal,
    lock,
    manifest,
    migrate,
    plan,
    platform_support,
    render,
    report,
    source,
    source_commit,
    source_ref,
)
from . import selection as selection_module
from .arguments import PROG, USAGE_ERROR, command_given, parse_command, usage_error
from .context import Context, Options
from .errors import Cancelled, DeployError, debug_requested, fail, print_error, see_recovery
from .kinds import ADAPTER_KIND, AGENT_KIND, DEPENDENCY_KINDS, KINDS, SHARED, SKILL, KindKey
from .manifest import ItemEntry, source_entry
from .names import JOURNAL_FILE, transient_name
from .paths import Paths, canary_home, claim_canary_home, validate_managed_roots
from .plan import PlanEntry
from .recovery_io import DISK
from .report import DEPLOY_ACTIONS, DEPLOYED, RECOVERY_FAILED

KINDS_ALLOWED = {
    "_commit_manifest": "a skill entry also records the items it depends on, and a shared asset entry its role",
    "_deploy": "each kind's wanted items come from their own step (the selected skills, the shared assets staged for "
    "them, their runtime adapters, and the agents they need), and plan.build plans each kind its own way; the last "
    "warning is about the two kinds Claude Code reads from its configuration directory",
}

INDIRECTION_ALLOWED = {
    "parse_arguments": "builds Options from every dest argparse parsed, so an option deployer/arguments.py adds "
    "reaches Options without a second list of its names",
}
TAKE_OVER_SOURCE = "--take-over-source"


def parse_arguments(namespace: argparse.Namespace, source_id: str) -> Options:
    """The deployment's options, with --migrate-from's source ID refused unless it names another valid source.

    The parser refuses options that cannot run together; this checks what only the source can rule out.
    """
    options = Options(**{key: value for key, value in vars(namespace).items() if key != "command"})
    if options.migrate_from is not None:
        if not source.is_valid_source_id(options.migrate_from):
            raise usage_error(f"Invalid migration source ID: {options.migrate_from}")
        if options.migrate_from == source_id:
            raise usage_error("--migrate-from must name a different source")
    return options


def _apply(
    context: Context, entries: list[PlanEntry], staged: render.Staged, run_id: str, replaced_pin: str | None
) -> None:
    paths = context.paths
    # The plan judged each root's .backups; this run's own folder under it is known only now, before the first write.
    journal.check_backup_roots(paths, run_id)
    staging_dir = paths.staging_root / run_id
    staged.write(staging_dir)
    record = journal.Journal(staging_dir / JOURNAL_FILE, run_id)
    journal.prepare_roots(paths)
    record.create()
    for entry in entries:
        plan.carry_out(record, paths, staging_dir, entry)
    _commit_manifest(context, entries, run_id, context.commit)
    settled = _finalize(context, record, run_id)
    journal.clear_run(staging_dir)
    _summary(context, run_id, entries, settled, replaced_pin)


def _commit_manifest(context: Context, entries: list[PlanEntry], run_id: str, commit: str | None) -> None:
    owned, data = context.owned, context.manifest
    recorded: dict[KindKey, dict[str, ItemEntry]] = {
        kind.key: {name: {"hash": value} for name, value in owned.of(kind).items()} for kind in KINDS
    }
    for name, owned_entry in recorded[SKILL.key].items():
        for dependency in DEPENDENCY_KINDS:
            owned_entry[dependency.dependency_key] = list(owned.deps_of(dependency).get(name, []))
    for name, owned_entry in recorded[SHARED.key].items():
        owned_entry["role"] = owned.shared_roles.get(name, "owner")
    for entry in entries:
        kind = entry.kind
        match entry.action:
            case "REMOVE" | "DROP":  # the action ends this source's ownership of the item
                recorded[kind.key].pop(entry.name, None)
            case "INSTALL" | "UPDATE" | "UNCHANGED" | "ADOPT" | "REPLACE" | "RENAME":  # it records the rendered copy
                # A rename's rendered copy takes the place of the old name's, whose ownership ends.
                recorded[kind.key].pop(entry.previous, None)
                details: ItemEntry = {"hash": entry.staged}
                if kind is SKILL:
                    details[SKILL.dependency_key] = sorted(context.source.skills[entry.name].skill_deps)
                    details[SHARED.dependency_key] = sorted(context.source.skills[entry.name].shared_deps)
                    details[AGENT_KIND.dependency_key] = source.agent_closure(context.source, [entry.name])
                elif kind is SHARED:
                    details["role"] = "owner"
                recorded[kind.key][entry.name] = details
            case "SKIP" | "PRESERVE" | "KEEP":  # the item keeps what the manifest recorded for it
                pass
            case _:
                assert_never(entry.action)
    data.data["last_run_id"] = run_id
    pinned = (data.source_ref(context.source_id), data.source_commit(context.source_id))
    # An uninstall, by --uninstall or the answer none, deploys nothing at --at's commit, so it records no pin and
    # removes the one it replaces, as _refuse_unpinning lets it.
    ref = (
        None
        if context.selection.deselect_all
        else source_ref.recorded_ref(context.paths.source_dir, context.pin, *pinned, unpin=context.options.unpin)
    )
    # An entry written before selected_skills was dropped loses it here: nothing reads it.
    data.sources[context.source_id] = source_entry(
        platform_support.normalize(context.paths.source_dir),
        time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        commit=commit,
        ref=ref,
        requested_bundles=context.selection.bundles,
        requested_bundle_members={name: sorted(context.source.bundles[name]) for name in context.selection.bundles},
        requested_skills=context.selection.skills,
        items=recorded,
    )
    data.save()


def _finalize(context: Context, record: journal.Journal, run_id: str) -> journal.Settled:
    """Settle each transient backup by journal.finish_backup, the rule recovery shares, and say what became of each.

    After the commit nothing refuses: a copy that cannot be deleted or moved under .backups stays beside its item,
    named with a warning, and one the run was to keep that is gone is named so too.
    """
    backups: list[tuple[str, str]] = []
    gone: set[tuple[str, str]] = set()
    for entry in list(record.entries):
        if entry["op"] != "backup":
            continue
        item = entry["item"]
        preserve = functools.partial(record.preserve, journal.entry_root(entry), item)
        root = journal.entry_root(entry)
        disposition, kept_at = journal.finish_backup(DISK, context.paths, run_id, entry, preserve)
        if kept_at is not None:
            backups.append((item, kept_at))
        elif disposition in ("delete", "gone"):
            gone.add((root, item))
        if kept_at is None and disposition == "gone":
            transient = journal.root_directory(context.paths, root) / transient_name(item)
            DISK.warn(
                f"No backup of {item} was kept: its previous copy is gone from {platform_support.normalize(transient)}."
            )
    return journal.Settled(backups, frozenset(gone))


def _summary(
    context: Context,
    run_id: str,
    entries: list[PlanEntry],
    settled: journal.Settled,
    replaced_pin: str | None,
) -> None:
    lines = [
        entry.report_line(DEPLOYED, backed_up=(entry.kind.root, entry.previous or entry.name) not in settled.gone)
        for entry in entries
    ]
    report.print_report(DEPLOYED, DEPLOY_ACTIONS, lines)
    if settled.kept:
        print(f"BACKED UP ({len(settled.kept)}):")
        for item, destination in sorted(settled.kept):
            print(f"  {item}: {destination}")
        print("")
    if replaced_pin is not None:
        print(f"Replaced {replaced_pin}.")
        print("")
    print(f"Run ID: {run_id}")
    print(f"Manifest: {platform_support.normalize(context.paths.manifest_file)}")
    print("")


def _replaced_pin(context: Context) -> str | None:
    """The deployment made with --at that this one replaces, described, or None when it replaces none.

    A deployment pinned to the same commit keeps the pin, and a user's pin its ref (source_ref.recorded_ref); any other
    moves the installation off it, which update-coding-agent-skills reports from the line this describes.
    """
    ref = context.manifest.source_ref(context.source_id)
    commit = context.manifest.source_commit(context.source_id)
    if ref is None or (context.pin is not None and context.pin.commit == commit):
        return None
    return f"the deployment pinned with --at {ref} to {source_commit.describe(context.paths.source_dir, commit)}"


def _refuse_unpinning(context: Context, replaced_pin: str | None) -> None:
    """Refuse a run that would replace a deployment made with --at, unless it passes --unpin or uninstalls.

    The deployer runs from the checkout's HEAD, so this holds a pin whichever update-coding-agent-skills started the
    run, even one that runs `--all`, or `--all --at refs/tags/<tag>`, over a pin it could not read; another --at, or a
    run given --unpin-release, may move only that skill's own pin at a release (source_ref.replaceable_release_pin,
    which refuses an unreadable one). The manifest is read under the lock, so whose the pin is is decided from the pin
    the run replaces, never from one a check read before it: a pin the user made since is refused here.
    """
    if replaced_pin is None or context.options.unpin or context.selection.deselect_all:
        return
    recorded = (context.manifest.source_ref(context.source_id), context.manifest.source_commit(context.source_id))
    release_pin_movable = context.pin is not None or context.options.unpin_release
    if release_pin_movable and source_ref.replaceable_release_pin(context.paths.source_dir, replaced_pin, *recorded):
        return
    # A run at any other commit, with --at or without, is refused here alike, so the pin is kept by changing nothing.
    move, rerun = (
        ("this checkout's HEAD", f"{PROG} --all --unpin")
        if context.pin is None
        else (context.pin.ref, f"{PROG} --all --at {context.pin.ref} --unpin")
    )
    raise DeployError(
        f"ERROR: Refusing to replace {replaced_pin} without --unpin.",
        f"To move it to {move}, rerun with --unpin, as in '{rerun}'; to keep the pin, change nothing.",
        see_recovery(source_ref.EARLIER_COMMIT),
    )


def _deploy(
    paths: Paths,
    options: Options,
    src: source.Source,
    values: dict[str, str],
    stdin: TextIO,
    run_id: str | None,
    pin: source_ref.Pin | None = None,
    *,
    baseline: journal.DryRunBaseline | None = None,
) -> int:
    """Plan the selected items and apply the plan as run `run_id`, or, for the dry run (`run_id` None), print it: then
    `baseline`, what the dry run found before its preview, is compared once the plan has read the home."""
    data = manifest.load(paths.manifest_file, replaced=run_id is None)
    # A deployment commits by saving the manifest, which a read-only one refuses, so it is refused here, before the
    # first change, and by the dry run, which answers as the deployment would.
    data.refuse_read_only()
    context = Context(paths, options, src, values, data, data.ownership(src.source_id), stdin, pin=pin)
    if options.migrate_from is not None:
        migrate.migrate(context, options.migrate_from)
        return 0
    selection = selection_module.select(context)
    if selection is None:
        return 0
    context.selection = selection
    replaced_pin = _replaced_pin(context)
    _refuse_unpinning(context, replaced_pin)
    selected = [] if selection.deselect_all else source.expand(src, selection.bundles, selection.skills)
    adapters = [name for name in selected if src.skills[name].selectable]
    report.warn_copilot(paths, adapters)
    selection_module.print_selection(src, selection, selected)
    selection_module.warn_missing_tools(src, selection)
    selection_module.require_variables(context, selected)
    # Under --at, a refusal of what the source holds names the commit; any other refusal here passes as it is.
    with source_ref.exported_refusals(pin):
        staged_shared = plan.shared_to_stage(context, selected, plan.validate_shared_assets(context, selected))
        agents = source.agent_closure(src, selected)
        wanted = {SKILL: selected, SHARED: staged_shared, ADAPTER_KIND: adapters, AGENT_KIND: agents}
        plan.check_forced_items(options.force_items, wanted)
        plan.check_ownership(context, wanted)
        staged = render.render(src, selected, adapters, staged_shared, values, paths.skills_src, agents)
        render.reject_unexpanded_tokens(staged)
        render.validate_executables(staged)
        render.refuse_folded_paths(staged, paths.staging_root)
    if run_id is not None:
        print("")
        print("Rendered and validated.")
    # Read once the checks have passed and before anything moves, by the dry run too, so a commit git cannot name is
    # refused while nothing has changed, and git runs while no deployed item is half replaced.
    context.commit = pin.commit if pin is not None else source_commit.head_commit(paths.source_dir)
    # Planned last, after the slow validation, so the destinations it read are the ones the deployment changes.
    entries = plan.build(context, wanted, staged)
    if run_id is None:
        journal.refuse_unwritable(paths, plan.changed_roots(entries))
        # The dry run's success line follows its re-check, so a refusal is never printed after it.
        if baseline is not None:
            journal.refuse_a_deployment_meanwhile(paths, baseline)
        print("")
        print("Rendered and validated in memory (dry run).")
        plan.dry_run(entries)
        if replaced_pin is not None:
            print(f"Would replace {replaced_pin}.")
            print("")
    else:
        _apply(context, entries, staged, run_id, replaced_pin)
    # Last, since it says who will not find what the report just listed, and of what the run leaves, as check judges it.
    left = {kind: plan.left_installed(context, entries, kind) for kind in (SKILL, AGENT_KIND)}
    report.warn_claude_config(paths, left[SKILL], left[AGENT_KIND])
    return 0


def _print_source(src: source.Source, home: Path) -> None:
    print("")
    print(f"Source: {source.label(src.source_id, src.name)}")
    print(f"Home: {platform_support.normalize(home)}")
    found = report.plural(len(src.skills), "skill")
    if src.bundles:
        found += f" and {report.plural(len(src.bundles), 'bundle')}"
    print(f"Found {found}.")
    report.warn_ignored_home(home)


RECOVERY_CANCELLED = "Cancelled during recovery; the next deployment finishes recovering before it deploys."


def _reject_other_checkout(paths: Paths, source_id: str, take_over: bool, *, dry_run: bool) -> manifest.Manifest:
    """Refuse a checkout other than the one the manifest records for this source, unless the user takes it over, and
    give the manifest that decided it, which the dry run's re-check compares with the one it reads last.

    Two clones share a source ID and a configuration, so a deployment from the wrong one would silently re-point every
    installed skill at it and remove whatever it lacks. A dry run with the flag says what the deployment would take
    over, and records nothing.
    """
    read = manifest.load(paths.manifest_file, replaced=dry_run)
    entry = read.source(source_id) or {}
    recorded = entry.get("source_dir")
    if not recorded or platform_support.same_directory(Path(recorded), paths.source_dir):
        return read
    current = platform_support.normalize(paths.source_dir)
    if not take_over:
        gone = source.checkout_gone(Path(recorded))
        raise DeployError(
            f"ERROR: Source '{source_id}' is deployed from {recorded}{gone}, not from this checkout, {current}.",
            f"Deploy from {recorded}; or, if this checkout replaces it, rerun with {TAKE_OVER_SOURCE} to record this "
            "checkout as its source.",
            see_recovery("Deploying from another checkout"),
        )
    owned = ", ".join(report.plural(len(entry.get(kind.key) or {}), kind.noun) for kind in KINDS)
    print("")
    if dry_run:
        print(f"Would take over source '{source_id}' from {recorded}: {owned}.")
        print(f"This checkout, {current}, would be recorded as their source if a deployment committed.")
        return read
    print(f"Taking over source '{source_id}' from {recorded}: {owned}.")
    print(f"This checkout, {current}, is recorded as their source when this deployment commits.")
    return read


def run(
    arguments: list[str],
    paths: Paths,
    *,
    probe: lock.ProcessProbe = platform_support.process_status,
    stdin: TextIO | None = None,
) -> int:
    """Deploy with deploy.py's options, as `python deploy.py` with no subcommand does."""
    namespace = parse_command(arguments)
    if isinstance(namespace, int):
        return namespace
    if namespace.command is not None:
        print_error(command_given(namespace.command))
        return USAGE_ERROR
    return execute(namespace, paths, probe=probe, stdin=stdin)


def execute(
    namespace: argparse.Namespace,
    paths: Paths,
    *,
    probe: lock.ProcessProbe = platform_support.process_status,
    stdin: TextIO | None = None,
) -> int:
    """Deploy the checkout, or, with --at, the tree of the commit it names, exported for the run and removed after."""
    stdin = stdin if stdin is not None else sys.stdin
    debug = debug_requested(namespace.debug)
    if namespace.at is None:
        return _execute(namespace, paths, None, probe, stdin, debug)
    try:
        platform_support.ensure_supported()
        pin = source_ref.resolve(paths.source_dir, namespace.at)
        exported = source_ref.export(paths.source_dir, pin.commit)
    except (DeployError, OSError, KeyboardInterrupt) as exc:
        return fail(exc, debug, "export the commit --at names")
    try:
        return _execute(namespace, dataclasses.replace(paths, tree_dir=exported / "tree"), pin, probe, stdin, debug)
    finally:
        source_ref.remove(exported)


def _execute(
    namespace: argparse.Namespace,
    paths: Paths,
    pin: source_ref.Pin | None,
    probe: lock.ProcessProbe,
    stdin: TextIO,
    debug: bool,
) -> int:
    try:
        paths, source_id, options, values, src = _prepare(namespace, paths, pin)
    except (DeployError, OSError, json_writer.JsonWriteRefused, KeyboardInterrupt) as exc:
        return fail(exc, debug, "prepare the deployment")
    _print_source(src, paths.home)
    if pin is not None:
        print(f"At: {pin.ref} ({pin.commit})")
    if options.dry_run:
        return _dry_run(paths, options, src, values, stdin, debug, pin, probe)
    try:
        values, held = _claim(paths, options, source_id, values, probe)
    except (DeployError, OSError, json_writer.JsonWriteRefused, KeyboardInterrupt) as exc:
        return fail(exc, debug, "prepare the deployment")
    # The one release point: every way out of this block releases the lock and removes its record, unless a failed
    # recovery retained the record.
    with held:
        step = "check the source checkout"
        try:
            _reject_other_checkout(paths, source_id, options.take_over_source, dry_run=False)
            step = "check the staging runs"
            journal.check_manifest_beside_runs(paths)
        except (DeployError, OSError, KeyboardInterrupt) as exc:
            return fail(exc, debug, step)
        try:
            recovered = journal.recover_incomplete(paths)
        except (Exception, KeyboardInterrupt) as exc:  # noqa: BLE001 - any failure while recovering ends in the one stopped-recovery report
            return _stopped_recovery(exc, debug, paths)
        if not recovered:
            _report_failed_recovery()
            return 1
        try:
            run_id = journal.new_run_id(paths)
            return _deploy(paths, options, src, values, stdin, run_id, pin)
        except DeployError as exc:
            if not isinstance(exc, Cancelled) and exc.exit_code != USAGE_ERROR:
                return _recover_from_failure(exc, debug, paths, held)
            # Selection cancellation and usage checks happen before staging or any destination change.
            print_error(exc, debug)
            return exc.exit_code
        except (Exception, KeyboardInterrupt) as exc:  # noqa: BLE001 - any failure after the lock is taken is recovered from before the run ends
            return _recover_from_failure(exc, debug, paths, held)


def _prepare(
    namespace: argparse.Namespace, paths: Paths, pin: source_ref.Pin | None
) -> tuple[Paths, str, Options, dict[str, str], source.Source]:
    """The run's paths (a canary home's, when given), source ID, options, configured values, and source."""
    platform_support.ensure_supported()
    source_id = source.load_source_id(paths) if pin is None else source_ref.exported_source_id(paths, pin)
    options = parse_arguments(namespace, source_id)
    if options.canary_home is not None:
        # The canary's runtimes read their configuration from the canary home, never from the folder the
        # user's COPILOT_HOME or CLAUDE_CONFIG_DIR names.
        paths = dataclasses.replace(paths, home=canary_home(options.canary_home), copilot_home=None, claude_config=None)
    validate_managed_roots(paths)
    # A canary home's values are set when it is claimed, after every check; the real configuration is unread.
    values = (
        {}
        if options.canary_home is not None
        else config.load(paths.config_file(source_id), source_id, paths.home, paths.source_dir)
    )
    with source_ref.exported_refusals(pin):
        src = source.discover(paths, source_id)
    selection_module.check_includes(src, options.include)
    plan.check_source_forced_items(src, options.force_items)
    return paths, source_id, options, values, src


def _dry_run(
    paths: Paths,
    options: Options,
    src: source.Source,
    values: dict[str, str],
    stdin: TextIO,
    debug: bool,
    pin: source_ref.Pin | None,
    probe: lock.ProcessProbe,
) -> int:
    """Report what a deployment would do, holding no lock and changing nothing, unless a recovery is pending."""
    try:
        # The deployment's own checks before it recovers, in its order, so a lock, a manifest, or a checkout it refuses
        # is refused here too, rather than answered with a pending recovery or a plan the deployment would never
        # reach. A live deployment's own journal is never reported as pending: its lock refuses the dry run first.
        # The deployment refuses a linked worktree before its lock, whatever the flag; a dry run without the flag may
        # preview one, which a recorded checkout refuses below, but one that would take the source over cannot.
        if options.take_over_source:
            source.reject_linked_worktree(paths)
        # Every read of the manifest waits out another process's replace, since the dry run holds no lock.
        lock.check_holder(paths, probe)
        owner_read = _reject_other_checkout(paths, src.source_id, options.take_over_source, dry_run=True)
        # Before any check that judges the run folders, so one a deployment leaves after that check reads as a change.
        baseline = journal.dry_run_baseline(paths, owner_read)
        with journal.unless_a_deployment_ran(paths, baseline):
            journal.check_manifest_beside_runs(paths, replaced=True)
            pending = journal.pending_runs(paths, replaced=True)
        # A deployment that took the lock while the preview read would have its own journal judged as interrupted.
        lock.check_holder(paths, probe)
        with journal.unless_a_deployment_ran(paths, baseline):
            if report.stop_for_pending_recovery(pending):
                return 0
            return _deploy(paths, options, src, values, stdin, None, pin, baseline=baseline)
    except (DeployError, OSError, json_writer.JsonWriteRefused, KeyboardInterrupt) as exc:
        return fail(exc, debug, "finish the dry run")


def _claim(
    paths: Paths, options: Options, source_id: str, values: dict[str, str], probe: lock.ProcessProbe
) -> tuple[dict[str, str], lock.Lock]:
    """Claim a canary home and its values, or refuse a linked worktree; then take the lock."""
    if options.canary_home is not None:
        # A throwaway home is discarded with its recorded source path, so a linked worktree may deploy into it. Its
        # values are checked first, so a home or checkout path they refuse leaves the home without a marker.
        values = config.canary(source_id, paths.home, paths.source_dir)
        claim_canary_home(paths.home)
    else:
        source.reject_linked_worktree(paths)
    return values, lock.acquire(paths, probe)


def _report_failed_recovery() -> None:
    # Whether each run was committed is printed above, with the run, since an earlier run's changes may be installed.
    print("", file=sys.stderr)
    print("ERROR: Recovery failed, so this deployment stopped before deploying anything.", file=sys.stderr)
    print(
        f"Reconcile the run named above by hand, then rerun with --dry-run. {see_recovery(RECOVERY_FAILED)}",
        file=sys.stderr,
    )
    print("", file=sys.stderr)


def _run_states(paths: Paths) -> list[str]:
    """Say, for each run whose journal remains, whether the manifest holds its changes or the retry rolls them back.

    A run committed before recovery stopped is installed, so the report must not say that nothing was deployed.
    """
    return [
        (errors.RUN_COMMITTED if committed else errors.RUN_NOT_COMMITTED).format(run_id=run_id)
        for run_id, committed in journal.journaled_runs(paths) or []
    ]


def _stopped_recovery(exc: BaseException, debug: bool, paths: Paths) -> int:
    """Report recovery stopped by Ctrl+C or an unexpected error; the caller releases the lock.

    Recovery replays its journal, which stays on disk until a run is reconciled, so the next deployment finishes it.
    """
    if isinstance(exc, KeyboardInterrupt):
        error: DeployError = Cancelled(RECOVERY_CANCELLED, *_run_states(paths))
    else:
        error = DeployError(
            errors.named(exc, "finish recovery"),
            errors.RECOVERY_STOPPED,
            *_run_states(paths),
            see_recovery(RECOVERY_FAILED),
        )
    error.__cause__ = exc
    print_error(error, debug)
    return error.exit_code


def _recover_from_failure(exc: BaseException, debug: bool, paths: Paths, held: lock.Lock) -> int:
    """Report a failed deployment, then recover its journal.

    An exception during recovery keeps the journal; unreconciled entries keep both it and the lock's record, which this
    retains so the caller's release leaves the record. The file lock ends with the run all the same.
    """
    outcome = "cancelled" if isinstance(exc, KeyboardInterrupt) else "failed"
    # An OSError, such as of a file another program holds open, ends as every command's does; Ctrl+C as a cancellation.
    if isinstance(exc, (OSError, KeyboardInterrupt)):
        exc = errors.converted(exc, errors.FINISH_THE_DEPLOYMENT, errors.DEPLOYMENT_CANCELLED)
    if isinstance(exc, DeployError):
        error = exc
    else:
        # An exception the deployer has no message for is a defect, whose step is to read its traceback.
        error = DeployError(errors.named(exc, errors.FINISH_THE_DEPLOYMENT), errors.DEBUG_HINT)
        error.__cause__ = exc
    print_error(error, debug)
    code = error.exit_code
    print(f"Deployment {outcome}; reconciling the current journal before exit...", file=sys.stderr)
    try:
        recovered = journal.recover_incomplete(paths)
    except (Exception, KeyboardInterrupt) as recovery_error:  # noqa: BLE001 - any failure while recovering ends in the one stopped-recovery report
        return _stopped_recovery(recovery_error, debug, paths)
    if not recovered:
        held.retain()
        print(
            "ERROR: Immediate recovery failed; deployment evidence and the lock's record were retained.",
            file=sys.stderr,
        )
        print(
            "The next run removes the record and retries recovery. If that fails too, "
            f"reconcile the run by hand. {see_recovery(RECOVERY_FAILED)}",
            file=sys.stderr,
        )
    print("", file=sys.stderr)
    return code
