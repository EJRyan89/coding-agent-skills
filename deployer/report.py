"""The reports a deployment prints: report lines grouped by action, their labels, and shared warnings."""

from __future__ import annotations

import sys
import textwrap
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import file_presence
from flat_text import flat_text

from . import journal, manifest, platform_support, source
from .arguments import VERIFY_COMMAND_LINE
from .errors import DeployError, see_recovery
from .kinds import ADAPTER, DIFFERS, DIFFERS_FROM_SKILL, KINDS, MODIFIED
from .paths import CLAUDE_CONFIG_DIR, COPILOT_HOME, Paths

KINDS_ALLOWED = {
    "_fold_adapters.repeats_skill": "a runtime adapter is a thin pointer to its skill, so only its lines fold into "
    "its skill's",
    "warn_claude_config": "skills and agents are the kinds Claude Code reads from its configuration directory",
}


@dataclass(frozen=True)
class ReportLine:
    name: str
    action: str
    detail: str = ""
    extra: tuple[str, ...] = ()
    kind: str = ""

    @property
    def text(self) -> str:
        detail = _detail(self.kind, self.detail)
        return f"  {self.name}{f' ({detail})' if detail else ''}"


# Lines naming one item are ordered by kind, in the table's order.
KIND_ORDER = {kind.label: index for index, kind in enumerate(KINDS)}


def _detail(*parts: str) -> str:
    return ", ".join(part for part in parts if part)


SKIPPED_WITH_SKILL = "its skill was skipped"
KEPT_WITH_SKILL = "its skill stays"
# The words that end a line whose run keeps the item's previous copy as a backup: a forced REPLACE, and a copy that
# holds what the hash leaves out, whose backup finalization keeps (journal.backup_disposition). The dry run says so as
# the deployment's BACKED UP and warning will, and an adapter whose line says so keeps its own line (_fold_adapters).
BACKUP_KEPT = "previous copy backed up"
# What a deployment's line says instead once finalization found no copy to keep.
NO_BACKUP = "no backup kept"
# An unmodified owned copy that holds what the hash leaves out.
HELD = f"holds files the comparison leaves out, {BACKUP_KEPT}"

DRY_RUN = "DRY RUN"
DEPLOYED = "DEPLOYED"
# What the plan does to one item, which plan.PlanEntry holds.
Action = Literal[
    "SKIP", "PRESERVE", "REPLACE", "REMOVE", "RENAME", "UPDATE", "INSTALL", "ADOPT", "DROP", "KEEP", "UNCHANGED"
]
# Each planned action, in report order with attention first, and its label in the dry run and the deployment report.
ACTION_LABELS: dict[Action, tuple[str, str]] = {
    "SKIP": ("CONFLICT", "SKIPPED"),
    "PRESERVE": ("PRESERVE", "PRESERVED"),
    "REPLACE": ("REPLACE", "REPLACED"),
    "REMOVE": ("REMOVE", "REMOVED"),
    "RENAME": ("RENAME", "RENAMED"),
    "UPDATE": ("UPDATE", "UPDATED"),
    "INSTALL": ("FRESH INSTALL", "INSTALLED"),
    "ADOPT": ("ADOPT", "ADOPTED"),
    "DROP": ("DROP OWNERSHIP", "DROPPED OWNERSHIP"),
    "KEEP": ("KEEP", "KEPT"),
    "UNCHANGED": ("UNCHANGED", "UNCHANGED"),
}
DRY_RUN_ACTIONS = tuple(dry for dry, _ in ACTION_LABELS.values())
DEPLOY_ACTIONS = tuple(applied for _, applied in ACTION_LABELS.values())
# Reasons that --force or --force-item resolve; a destination of the wrong type needs manual cleanup instead.
FORCEABLE = {label: frozenset({MODIFIED, DIFFERS, DIFFERS_FROM_SKILL}) for label in ACTION_LABELS["SKIP"]}
FORCE_HINTS = {
    DRY_RUN: "Replace conflicting items with --force-item NAME or --force (backups are kept).",
    DEPLOYED: "Replace skipped items with --force-item NAME or --force (backups are kept).",
}

ATTENTION_ACTIONS = frozenset(
    label for action, labels in ACTION_LABELS.items() if action in ("SKIP", "PRESERVE", "REPLACE") for label in labels
)


def _fold_adapters(lines: list[ReportLine]) -> list[ReportLine]:
    """Drop runtime adapter lines that only repeat their skill's line.

    An adapter is a thin pointer to its skill, so it keeps its own line only when it needs attention for a
    reason of its own, when it does something other than its skill and other than staying unchanged, or when its
    previous copy is kept as a backup (BACKUP_KEPT), which is its own change, whatever its skill's line says: a forced
    replacement, or an adoption, update, removal, or rename of an adapter folder that holds what the hash leaves out.
    """
    skill_actions = {line.name: line.action for line in lines if not line.kind}

    def repeats_skill(line: ReportLine) -> bool:
        if (
            line.kind != ADAPTER
            or line.name not in skill_actions
            or any(words in line.detail for words in (BACKUP_KEPT, NO_BACKUP))
        ):
            return False
        if line.action == "UNCHANGED" or line.detail in (SKIPPED_WITH_SKILL, KEPT_WITH_SKILL):
            return True
        return line.action == skill_actions[line.name] and line.action not in ATTENTION_ACTIONS

    return [line for line in lines if not repeats_skill(line)]


REPORT_WIDTH = 80


def wrap(text: str) -> str:
    """Wrap a long report line between words, never inside a hyphenated name, with an indented continuation."""
    return textwrap.fill(
        text, width=REPORT_WIDTH, subsequent_indent="    ", break_long_words=False, break_on_hyphens=False
    )


def paragraph(text: str) -> str:
    """Wrap a warning or a note between words, never inside a hyphenated name, with no indent."""
    return textwrap.fill(text, width=REPORT_WIDTH, break_long_words=False, break_on_hyphens=False)


def copilot_home_note(configured: Path, adapters: Path, default: Path) -> str:
    """Why Copilot CLI does not read the adapters while COPILOT_HOME names a directory other than its default, and
    what the user can do."""
    return (
        f"{COPILOT_HOME} is set to {platform_support.normalize(configured)}, so GitHub Copilot CLI reads personal "
        f"skills from {platform_support.normalize(configured / 'skills')} and not from "
        f"{platform_support.normalize(adapters)}, where the runtime adapters are. To use these skills in Copilot, "
        f"unset {COPILOT_HOME} or set it to {platform_support.normalize(default)}; see \"Copilot's configuration "
        'directory" in docs/copilot-support.md.'
    )


def print_report(title: str, order: tuple[str, ...], lines: list[ReportLine]) -> None:
    """Print report lines grouped by action, attention first and each group alphabetized, then any force hint."""
    lines = _fold_adapters(lines)
    forceable = any(line.detail in FORCEABLE.get(line.action, ()) for line in lines)
    print("")
    print(f"=== {title} ===")
    actions = [*order, *sorted({line.action for line in lines} - set(order))]
    for action in actions:
        group = sorted(
            (line for line in lines if line.action == action),
            key=lambda line: (line.name, KIND_ORDER.get(line.kind, len(KIND_ORDER)), line.kind, line.detail),
        )
        if not group:
            continue
        print("")
        print(f"{action} ({len(group)}):")
        for line in group:
            print(wrap(line.text))
            for extra in line.extra:
                print(extra)
    print("")
    if forceable and title in FORCE_HINTS:
        print(FORCE_HINTS[title])
        print("")


def plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


def warn_ignored_home(home: Path) -> None:
    """Warn on stderr when HOME names another directory than the profile folder this run uses."""
    ignored = platform_support.ignored_home_variable(home)
    if ignored is None:
        return
    _warn_paragraph(
        f"WARNING: HOME is set to {ignored}, but Claude Code, Codex, and Copilot CLI read skills from "
        f"{platform_support.RUNTIME_HOME}, so this run uses {platform_support.normalize(home)}. To deploy into a "
        "throwaway home instead, use --canary-home."
    )


def _warn_paragraph(text: str) -> None:
    # Flush first, so the warning cannot appear out of order when both streams go to one terminal or file.
    sys.stdout.flush()
    print("", file=sys.stderr)
    print(paragraph(text), file=sys.stderr)
    sys.stderr.flush()


# What warn_claude_config is given in place of the items' names to judge the folder itself, before any is installed.
WHOLE_FOLDER = ("",)


def warn_claude_config(paths: Paths, skills: Collection[str], agents: Collection[str]) -> None:
    """Warn on stderr when Claude Code, started with this run's CLAUDE_CONFIG_DIR, would not find each of these skills
    and agents, given by their deployed names. An item is found through any link that leads to it, its folder's or its
    own."""
    if paths.claude_config is None or not (skills or agents):
        return
    skills_dir, agents_dir = (platform_support.normalize(folder) for folder in (paths.dest_dir, paths.agent_dest_dir))
    see = 'see "Claude Code\'s configuration directory" in docs/installation.md.'
    named = Path(paths.claude_config)
    if not named.is_absolute():
        given = (
            f"set to {flat_text(paths.claude_config)}, which is not an absolute path"
            if paths.claude_config
            else "set but empty"
        )
        _warn_paragraph(
            f"WARNING: {CLAUDE_CONFIG_DIR} is {given}, so Claude Code reads personal skills and agents from a folder "
            f"that depends on the directory it starts in, not from {skills_dir} and {agents_dir}, where the deployer "
            f"installs them. Set it to an absolute path or unset it; {see}"
        )
        return
    read, installed, unlinked = [], [], []
    for what, folder, dest, names in (
        ("personal skills", named / "skills", paths.dest_dir, skills),
        ("agents", named / "agents", paths.agent_dest_dir, agents),
    ):
        missing = [name for name in names if not platform_support.same_directory(folder / name, dest / name)]
        if missing:
            read.append(f"{what} from {_shown(folder)}")
            installed.append(platform_support.normalize(dest))
            unlinked += missing if len(missing) < len(names) else []
    if not read:
        return
    not_linked = f"Not linked: {', '.join(sorted(unlinked))}. " if unlinked else ""
    _warn_paragraph(
        f"WARNING: {CLAUDE_CONFIG_DIR} is set to {_shown(named)}, so Claude Code reads {' and '.join(read)}, not from "
        f"{' and '.join(installed)}, where the deployer installs them. {not_linked}To use them with this setting, "
        f"link them from there; {see}"
    )


def _shown(path: Path) -> str:
    """A path the environment names, on one line whatever it holds."""
    return flat_text(platform_support.normalize(path))


def warn_copilot(paths: Paths, adapters: list[str]) -> None:
    """Warn on stderr when Copilot CLI will not use the adapters: COPILOT_HOME moves its personal skills elsewhere, or a
    same-named personal skill takes precedence. A personal skill's path whose stat fails is warned of with its reason,
    never read as no skill there."""
    if adapters and not paths.copilot_reads_adapters and paths.copilot_home is not None:
        print("", file=sys.stderr)
        note = copilot_home_note(paths.copilot_home, paths.adapter_dest_dir, paths.default_copilot_dir)
        print(paragraph(f"WARNING: {note}"), file=sys.stderr)
    shadowed: list[str] = []
    unreadable: list[str] = []
    for name in adapters:
        path = paths.copilot_skills_dir / name
        try:
            if file_presence.is_occupied(path):
                shadowed.append(f"  - {name} ({platform_support.normalize(path)})")
        except OSError as exc:
            unreadable.append(f"  - {name} ({platform_support.normalize(path)}: {exc.strerror or exc})")
    if not shadowed and not unreadable:
        return
    skills_dir = platform_support.normalize(paths.copilot_skills_dir)
    print("", file=sys.stderr)
    if shadowed:
        print(
            "WARNING: Higher-priority GitHub Copilot personal skills shadow generated runtime adapters:",
            file=sys.stderr,
        )
        print(*shadowed, sep="\n", file=sys.stderr)
    if unreadable:
        print(
            "WARNING: Could not tell whether GitHub Copilot personal skills shadow generated runtime adapters:",
            file=sys.stderr,
        )
        print(*unreadable, sep="\n", file=sys.stderr)
    print(
        f"The deployer will not modify {skills_dir}. Resolve these paths manually, then check "
        f"which copy Copilot uses with '{VERIFY_COMMAND_LINE}'.",
        file=sys.stderr,
    )


def members_recorded(owned: manifest.Ownership) -> bool:
    """Whether the manifest records the members of every bundle request, as each deployment and migration now does.

    An entry an earlier release wrote records none, whether that release deployed it or migrated into it.
    """
    return owned.bundle_members_recorded and owned.requested_bundles <= owned.requested_bundle_members.keys()


def requested_members(owned: manifest.Ownership, src: source.Source) -> set[str]:
    """The skills the manifest's requested roots stand for: each skill requested on its own and each member of a
    requested bundle.

    A bundle request stands for the members the deployment that recorded it expanded it to, so it survives the source
    renaming the bundle or moving a member out of it. An entry that records the members of every bundle it requests is
    read as recorded. One an earlier release wrote records none, and that release's --migrate-from recorded no bundle
    request at all, relying on the installed members, so such an entry's requests also stand for each installed skill
    that no other installed skill depends on by a dependency the entry records and this source still declares
    (`Ownership.installed_roots`). It is read from the installed skills rather than from the bundle this source gives
    the request's name, which may hold other skills since the source regrouped them. A name the source has since
    renamed, which its source.json records, stands for the skill's name now.
    """
    members = set(owned.requested_skills)
    for bundle in owned.requested_bundles:
        members |= owned.requested_bundle_members.get(bundle, set())
    if not members_recorded(owned):
        members |= owned.installed_roots({name: skill.skill_deps for name, skill in src.skills.items()})
    return {src.renamed.get(name, name) for name in members}


def currently_chosen(src: source.Source, owned: manifest.Ownership, name: str, kind: str) -> bool:
    """Whether a menu item is currently chosen from this source, which `--all` keeps and the menu marks.

    An item is chosen when the manifest's requested roots stand for it, never because it, or a bundle's member, is
    installed as another root's dependency: an opt-in item the user never chose stays out of `--all`. A skill is chosen
    when it was requested on its own or through a bundle that held it, whatever bundle, if any, holds it now. A bundle
    is chosen when it was requested itself or any of its members was requested: a bundle is atomic, so a skill that was
    deployed on its own, or through a bundle the source renamed, and then joined this bundle keeps being deployed by
    `--all`, which completes the bundle, instead of being removed as no longer selected.
    """
    requested = requested_members(owned, src)
    if kind == "bundle":
        return name in owned.requested_bundles or any(member in requested for member in src.bundles[name])
    return name in requested


RECOVERY_FAILED = "When recovery fails"


def report_failed_recovery() -> None:
    # Whether each run was committed is printed above, with the run, since an earlier run's changes may be installed.
    print("", file=sys.stderr)
    print("ERROR: Recovery failed, so this deployment stopped before deploying anything.", file=sys.stderr)
    print(
        f"Reconcile the run named above by hand, then rerun with --dry-run. {see_recovery(RECOVERY_FAILED)}",
        file=sys.stderr,
    )
    print("", file=sys.stderr)


def stop_for_pending_recovery(pending: list[journal.PendingRun]) -> bool:
    """Say which interrupted runs the next deployment will reconcile, and stop a dry run when there are any.

    Recovery changes what is installed, so a preview planned before it would describe the wrong tree, and its leftover
    .deploying-bak files would read as stale backups to delete by hand. A run recovery will not reconcile is named by a
    lead line, then the lines its recovery will print, in recovery's order, as journal.pending_runs recorded them, then
    its ERROR line, so no run's lines read as the run's before it; a run refused at its journal, before any step, has
    no lines, and its ERROR line alone names it. A run the preview cannot judge as recovery would is named by an ERROR
    line saying the dry run cannot tell, with why, and never as one recovery stops on."""
    if not pending:
        return False
    stuck = [run for run in pending if not run.recoverable and run.cannot_tell is None]
    untold = [run for run in pending if run.cannot_tell is not None]
    lines = [
        *(
            f"Pending recovery: the next deployment will recover run {run.run_id}."
            for run in pending
            if run.recoverable
        ),
        *(
            f"ERROR: The dry run cannot tell whether the next deployment will recover run {run.run_id}: "
            f"{run.cannot_tell}."
            for run in untold
        ),
        *(
            line
            for run in stuck
            for line in (
                *((f"Recovery of run {run.run_id} would stop:", *run.lines) if run.lines else ()),
                f"ERROR: Run {run.run_id} cannot be recovered automatically; the next deployment will stop until it "
                "is reconciled by hand.",
            )
        ),
        "The dry run stops here: recovery changes what is installed, so a preview before it would be wrong.",
        see_recovery(RECOVERY_FAILED if stuck else "Interrupted deployments"),
    ]
    if stuck or untold:
        raise DeployError(*lines)
    print("")
    print(*lines, sep="\n")
    print("")
    return True
