"""The per-item plan: what one run does to every item, checked before rendering and carried out under the journal.

The dry run prints the plan and the deployment carries it out, so the two cannot disagree.
"""

from __future__ import annotations

import difflib
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import assert_never

import file_presence
from name_lists import listed_names
from text_lines import text_lines

from . import fsops, hashing, journal, manifest, platform_support, render, source, state_files
from .arguments import PROG, usage_error
from .context import Context
from .errors import DeployError, SourceRefusal, see_recovery
from .kinds import ADAPTER_KIND, AGENT_KIND, DEPENDENCY_KINDS, KINDS, MODIFIED, SHARED, SKILL, ItemKind
from .names import JOURNAL_FILE, checking_name, require_safe_name, transient_name
from .paths import Paths
from .report import (
    ACTION_LABELS,
    BACKUP_KEPT,
    DRY_RUN,
    DRY_RUN_ACTIONS,
    HELD,
    KEPT_WITH_SKILL,
    NO_BACKUP,
    SKIPPED_WITH_SKILL,
    Action,
    ReportLine,
    plural,
    print_report,
)
from .source import Source

KINDS_ALLOWED = {
    "check_source_forced_items": "the possible installs come from selectable skills and their dependency closure, "
    "owned shared assets they need, selectable skills' runtime adapters, and the agents they declare",
    "build": "plans skills first and names the kinds that depend on them: a skill left in place keeps its transitive "
    "skill dependencies, shared assets and agents, a runtime adapter selected with its skill is skipped with it, and "
    "each kind's rendered content has its own shape in render.Staged",
    "_retained": "another source's skills keep a shared asset too, but only this source's skills keep an agent, "
    "since two sources never own one agent; skill dependencies follow the recorded transitive graph",
}

DIFF_LINES_REPORTED = 40
# The line that ends a deployment report's diff past DIFF_LINES_REPORTED, with the count of the lines it leaves out.
DIFF_CUT = "... {count}; run with --dry-run for the whole diff"
# An unmanaged copy whose hash matches the rendered one while it holds what the hash leaves out (hashing.left_out).
ADOPTED_LEAVING_OUT = f"identical but for files the comparison leaves out, {BACKUP_KEPT}"


@dataclass(frozen=True)
class PlanEntry:
    """What this run does to one item: the dry run prints it, and the deployment carries out exactly that.

    state is what the run found at the destination: absent, wrong type, unmodified (it matches the manifest), modified,
    unmanaged and identical, unmanaged and differs, still needed (a retained dependency, left in place), or
    owned by another source (an item the file system treats as another source's, left unread).
    """

    name: str
    kind: ItemKind
    state: str
    action: Action
    reason: str = ""
    existing: str = ""  # the current copy's hash, when the destination has the expected type
    staged: str = ""  # the rendered copy's hash, for an item this run selects
    diff: tuple[str, ...] = ()
    previous: str = ""  # for a rename, the owned item's old name, whose copy the rendered one replaces
    held: bool = False  # the current copy holds what its hash leaves out (hashing.left_out), so its backup is kept

    def report_line(self, title: str, *, backed_up: bool = True) -> ReportLine:
        """The item's line in the report `title` names; a deployment whose backup of it is gone claims none."""
        dry = title == DRY_RUN
        reason = self.reason if backed_up else self.reason.replace(BACKUP_KEPT, NO_BACKUP)
        label = ACTION_LABELS[self.action][0 if dry else 1]
        return ReportLine(self.name, label, reason, self.diff if dry else reported_diff(self.diff), self.kind.label)


def reported_diff(diff: tuple[str, ...]) -> tuple[str, ...]:
    """A diff as a deployment report shows it: its first DIFF_LINES_REPORTED lines, and past them one line saying how
    many it leaves out and that the dry run shows them all."""
    if len(diff) <= DIFF_LINES_REPORTED:
        return diff
    left_out = plural(len(diff) - DIFF_LINES_REPORTED, "more line")
    return (*diff[:DIFF_LINES_REPORTED], DIFF_CUT.format(count=left_out))


def _tree_diff(destination: Path, staged: dict[str, bytes], label: str) -> list[str]:
    existing = hashing.read_tree(destination)
    lines: list[str] = []
    for relative in sorted(set(existing) | set(staged)):
        if relative not in staged:
            lines.append(f"Only in {platform_support.normalize(destination)}: {relative}")
            continue
        if relative not in existing:
            lines.append(f"Only in {label}: {relative}")
            continue
        if existing[relative] == staged[relative]:
            continue
        before = text_lines(existing[relative].decode("utf-8", "replace"))
        after = text_lines(staged[relative].decode("utf-8", "replace"))
        lines += difflib.unified_diff(
            before,
            after,
            f"{platform_support.normalize(destination)}/{relative}",
            f"{label}/{relative}",
            lineterm="",
        )
    return lines


def _plan_selected(
    context: Context,
    kind: ItemKind,
    name: str,
    owned_hash: str | None,
    staged_hash: str,
    staged_tree: dict[str, bytes] | None = None,
) -> PlanEntry:
    """Plan an item this run installs, with --force and --force-item applied."""
    destination = journal.root_directory(context.paths, kind.root) / name
    if not file_presence.is_occupied(destination):
        return PlanEntry(name, kind, "absent", "INSTALL", staged=staged_hash)
    if not kind.has_expected_type(destination):
        return PlanEntry(name, kind, "wrong type", "SKIP", f"destination is not {kind.type_name}", staged=staged_hash)
    existing = hashing.hash_path(destination)

    def found(state: str, action: Action, reason: str = "", diff: list[str] | None = None) -> PlanEntry:
        return PlanEntry(name, kind, state, action, reason, existing, staged_hash, tuple(diff or ()))

    forced = context.forced(kind, name)
    if owned_hash is not None:
        if hashing.matches_recorded(destination, existing, owned_hash):
            if existing == staged_hash:
                return found("unmodified", "UNCHANGED")
            # An update replaces the copy, and finalization keeps its backup when it holds what the hash leaves out.
            return found("unmodified", "UPDATE", HELD if hashing.left_out(destination) else "")
        if forced:
            return found("modified", "REPLACE", f"forced, {BACKUP_KEPT}")
        return found("modified", "SKIP", MODIFIED)
    if existing == staged_hash:
        # The hash leaves bytecode and sidecars out, so a copy holding any is not byte-identical, and finalization
        # keeps its backup (journal.backup_disposition).
        reason = ADOPTED_LEAVING_OUT if hashing.left_out(destination) else "byte-identical"
        return found("unmanaged and identical", "ADOPT", reason)
    if forced:
        return found("unmanaged and differs", "REPLACE", f"forced, was unmanaged, {BACKUP_KEPT}")
    diff = _tree_diff(destination, staged_tree, f"staged/{name}") if staged_tree is not None else []
    return found("unmanaged and differs", "SKIP", kind.unmanaged_reason, diff)


def _claims(context: Context, kind: ItemKind, name: str) -> list[tuple[ItemKind, str, str]]:
    """Every owned item the file system treats as this one: same root, same name key. Each as (kind, name, owner)."""
    key = platform_support.name_key(name)
    return [
        (other, existing, owner)
        for other in KINDS
        if other.root == kind.root
        for existing, owner in sorted(context.manifest.owners_of(other).items())
        if platform_support.name_key(existing) == key
    ]


def _plan_unselected(context: Context, kind: ItemKind, name: str, owned_hash: str) -> PlanEntry:
    """Plan an owned item this run no longer installs: removed when unmodified, otherwise left for the user.

    An item another source also owns under a name the file system treats as the same, which a manifest written before
    such names were refused can hold, is that source's file too, so this source only gives up its ownership.
    """
    for _, existing, owner in _claims(context, kind, name):
        if owner != context.source_id:
            reason = f"the same file as '{existing}', owned by source '{owner}'"
            return PlanEntry(name, kind, "owned by another source", "DROP", reason)
    destination = journal.root_directory(context.paths, kind.root) / name
    if kind.has_expected_type(destination):
        existing = hashing.hash_path(destination)
        if hashing.matches_recorded(destination, existing, owned_hash):
            held = bool(hashing.left_out(destination))
            reason = f"{kind.removal_reason}, {HELD}" if held else kind.removal_reason
            return PlanEntry(name, kind, "unmodified", "REMOVE", reason, existing, held=held)
        renamed = context.source.renamed.get(name)
        reason = f"{MODIFIED}, renamed '{renamed}' in the source" if renamed else MODIFIED
        return PlanEntry(name, kind, "modified", "PRESERVE", reason, existing)
    if file_presence.is_occupied(destination):
        return PlanEntry(name, kind, "wrong type", "PRESERVE", f"destination is not {kind.type_name}")
    return PlanEntry(name, kind, "absent", "DROP", "already absent")


def _plan_owned(context: Context, kind: ItemKind, name: str, owned_hash: str, staying: set[str]) -> PlanEntry:
    """Plan an owned item of a kind other than skills that this run does not install.

    An item that follows its skill is kept while that skill stays in the home, preserved or kept for another skill,
    when it would otherwise be removed; modified, misplaced, absent, or shared with another source, it is planned as
    any other item is, so keeping it never hides a change, recreates a file, or claims another source's.
    """
    entry = _plan_unselected(context, kind, name, owned_hash)
    if kind.follows_skill and name in staying and entry.action == "REMOVE":
        return replace(entry, state="still needed", action="KEEP", reason=KEPT_WITH_SKILL)
    return entry


def build(context: Context, wanted: Mapping[ItemKind, list[str]], staged: render.Staged) -> list[PlanEntry]:
    """Decide once what this run does to every item it selects or owns, in the order the deployment carries it out.

    The owned items it releases come first and then the items it installs, each pass in the kinds' order. Skills are
    planned before the rest because the others depend on them: a skill left in place keeps its transitive skill
    dependencies and their shared assets and agents, and an item that follows its skill, a runtime adapter, stays
    while its skill stays and is skipped with it.
    """
    owned = context.owned
    selected, adapters = wanted[SKILL], wanted[ADAPTER_KIND]
    unselected_skills = [
        _plan_unselected(context, SKILL, name, value)
        for name, value in sorted(owned.skills.items())
        if name not in selected
    ]
    skills = [
        _plan_selected(context, SKILL, name, owned.skills.get(name), staged.skill_hash(name), staged.skills[name])
        for name in selected
    ]
    survivors = sorted(
        entry.name
        for entry in [*unselected_skills, *skills]
        if entry.action in ("SKIP", "PRESERVE") and entry.name in owned.skills
    )
    removable_skills = {entry.name for entry in unselected_skills if entry.action == "REMOVE"}
    retained_skills = {
        name: reason
        for name, reason in _retained(context, SKILL, survivors, selected).items()
        if name in removable_skills
    }
    retained = {
        kind: retained_skills
        if kind is SKILL
        else _retained(context, kind, [*survivors, *retained_skills], wanted[kind])
        for kind in DEPENDENCY_KINDS
    }
    unselected_skills = [entry for entry in unselected_skills if entry.name not in retained_skills]
    staying = {*survivors, *retained_skills}
    kept = {kind: set(names) for kind, names in wanted.items()}
    for kind, items in retained.items():
        kept[kind] |= set(items)
    skipped_skills = {entry.name for entry in skills if entry.action == "SKIP"}
    adapter_entries: list[PlanEntry] = []
    for name in adapters:
        entry = _plan_selected(context, ADAPTER_KIND, name, owned.adapters.get(name), staged.adapter_hash(name))
        if name in skipped_skills:
            entry = replace(entry, action="SKIP", reason=SKIPPED_WITH_SKILL, diff=())
        adapter_entries.append(entry)
    # Each kind's rendered content has its own shape in render.Staged, so each hash is read through its own method.
    installs = {
        SKILL: skills,
        SHARED: [
            _plan_selected(context, SHARED, asset, owned.shared.get(asset), staged.shared_hash(asset))
            for asset in wanted[SHARED]
        ],
        ADAPTER_KIND: adapter_entries,
        AGENT_KIND: [
            _plan_selected(context, AGENT_KIND, name, owned.agents.get(name), staged.agent_hash(name))
            for name in wanted[AGENT_KIND]
        ],
    }
    return _renames(
        context,
        [
            *unselected_skills,
            *(
                PlanEntry(name, kind, "still needed", "KEEP", f"needed by {reason}")
                for kind, items in retained.items()
                for name, reason in items.items()
            ),
            *(
                _plan_owned(context, kind, name, value, staying)
                for kind in KINDS
                if kind is not SKILL
                for name, value in sorted(owned.of(kind).items())
                if name not in kept[kind]
            ),
            *(entry for kind in KINDS for entry in installs[kind]),
        ],
    )


def _renames(context: Context, entries: list[PlanEntry]) -> list[PlanEntry]:
    """Join each unmodified owned item the source renamed to its fresh install under the new name, as one rename.

    The old copy's removal and the new copy's install become one entry, carried out where the install was, so the
    reports name the move and the manifest moves the ownership with it. An old item modified, kept, or left for any
    other reason, or a new name already present, is planned as it would be without the rename.
    """
    installs = {(entry.kind, entry.name): entry for entry in entries if entry.action == "INSTALL"}
    renamed: dict[tuple[ItemKind, str], PlanEntry] = {}
    for entry in entries:
        new = context.source.renamed.get(entry.name)
        install = installs.get((entry.kind, new)) if new is not None and entry.action == "REMOVE" else None
        if install is not None:
            renamed[(install.kind, install.name)] = replace(
                install,
                state="renamed",
                action="RENAME",
                reason=f"from {entry.name}, {HELD}" if entry.held else f"from {entry.name}",
                existing=entry.existing,
                previous=entry.name,
                held=entry.held,
            )
    joined = {(entry.kind, entry.previous) for entry in renamed.values()}
    return [
        renamed.get((entry.kind, entry.name), entry)
        for entry in entries
        if entry.action != "REMOVE" or (entry.kind, entry.name) not in joined
    ]


def left_installed(context: Context, entries: list[PlanEntry], kind: ItemKind) -> set[str]:
    """The items of `kind` this source owns once the run has carried the entries out, as the manifest then records
    them: what it installed, and what it kept or left in place."""
    names = set(context.owned.of(kind))
    for entry in entries:
        if entry.kind is not kind or entry.action in ("SKIP", "PRESERVE", "KEEP"):
            continue
        names -= {entry.name, entry.previous}
        if entry.action not in ("REMOVE", "DROP"):
            names.add(entry.name)
    return names


def check_source_forced_items(src: Source, force_items: list[str]) -> None:
    """Reject names no selection can install, without reading ownership or prompting for a selection.

    Include opt-in roots, bundle members, and hidden dependencies; the selected run still checks its own items.
    """
    if not force_items:
        return
    selected = source.expand(src, [], sorted(name for name, skill in src.skills.items() if skill.selectable))
    needed = {asset for name in selected for asset in src.skills[name].shared_deps}
    check_forced_items(
        force_items,
        {
            SKILL: selected,
            SHARED: sorted(asset for asset in needed if src.shared_assets.get(asset) == "owner"),
            ADAPTER_KIND: [name for name in selected if src.skills[name].selectable],
            AGENT_KIND: source.agent_closure(src, selected),
        },
    )


def check_forced_items(force_items: list[str], wanted: Mapping[ItemKind, list[str]]) -> None:
    """Refuse, as a usage error, a --force-item that names no item this run installs, by either of its names."""
    accepted = {name: kind.item_name(name) for kind, names in wanted.items() for name in names}
    known = set(accepted) | set(accepted.values())
    unknown = [f"'{name}'" for name in dict.fromkeys(force_items) if name not in known]
    if not unknown:
        return
    named = " and ".join(unknown) if len(unknown) < 3 else f"{', '.join(unknown[:-1])}, and {unknown[-1]}"
    choices = sorted(set(accepted.values()))
    raise usage_error(
        f"--force-item names {named}, which this run does not install.",
        f"Name one of: {listed_names(choices, line=str)}."
        if choices
        else "This run installs nothing, so --force-item has nothing to replace.",
    )


def dry_run(entries: list[PlanEntry]) -> None:
    print_report(DRY_RUN, DRY_RUN_ACTIONS, [entry.report_line(DRY_RUN) for entry in entries])


def validate_shared_assets(context: Context, selected: list[str]) -> dict[str, str]:
    src = context.source
    assets = _declared_assets(src)
    needed = {dependency for name in selected for dependency in src.skills[name].shared_deps}
    for asset, role in sorted(assets.items()):
        _check_role(context.paths, asset, role)
        if role == "dependency" and asset in needed:
            _check_dependency(context, asset)
    for name in selected:
        for dependency in src.skills[name].shared_deps:
            if dependency not in assets:
                raise SourceRefusal(
                    f"ERROR: Skill '{name}' declares shared_dep "
                    f"'{dependency}' but it is not in source.json shared_assets",
                    f"Add '{dependency}' to shared_assets in source.json, or remove it from {name}'s shared_deps.",
                )
    return assets


def _declared_assets(src: Source) -> dict[str, str]:
    """source.json's shared assets and their roles, once every name is safe and none names a skill's file, another's,
    or the run's journal, which lies in the staging folder each asset is staged in under its own name.

    Names are compared as the file system compares them, so Guide.md and guide.md are one file on Windows.
    """
    assets: dict[str, str] = {}
    for asset, role in src.shared_assets.items():
        require_safe_name(asset, "shared asset name")
        if platform_support.name_key(asset) == platform_support.name_key(JOURNAL_FILE):
            raise SourceRefusal(
                f"ERROR: Shared asset '{asset}' takes the name of a run's journal, '{JOURNAL_FILE}', which the "
                "deployer reserves for its own files.",
                'Rename the asset; see "Shared assets" in docs/adding-a-skill.md.',
            )
        assets[asset] = role
    taken = {platform_support.name_key(name): (SKILL.noun, name) for name in sorted(src.skills)}
    for asset in sorted(assets):
        if asset in src.skills:
            raise SourceRefusal(
                f"ERROR: Shared asset '{asset}' collides with a skill of the same name", "Rename one of them."
            )
        key = platform_support.name_key(asset)
        if key in taken:
            noun, existing = taken[key]
            raise SourceRefusal(
                f"ERROR: Shared asset '{asset}' collides with {noun} '{existing}'.",
                f"The file system treats '{asset}' and '{existing}' as one name. Rename one of them.",
            )
        taken[key] = (SHARED.noun, asset)
    return assets


def _check_role(paths: Paths, asset: str, role: str) -> None:
    """A role is owner or dependency, and an owned asset is a file in this source."""
    if role not in ("owner", "dependency"):
        raise SourceRefusal(
            f"ERROR: Shared asset '{asset}' has invalid role '{role}' (must be 'owner' or 'dependency')",
            f"Give '{asset}' the role 'owner' or 'dependency' in source.json.",
        )
    if role != "owner":
        return
    # A stat that fails is refused with its reason, and something other than a file as not a file, never as missing.
    remedy = f"Add the file to the source, or give '{asset}' the role 'dependency' when another source owns it."
    if not state_files.is_present(paths.skills_src / asset, f"Owned shared asset '{asset}'", remedy, of_source=True):
        raise SourceRefusal(
            f"ERROR: source.json declares '{asset}' as owned but file not found at "
            f"{platform_support.normalize(paths.skills_src / asset)}",
            remedy,
        )


# The step each refusal of a needed dependency ends with: one missing or unowned, one this source owns, one whose
# owner's record is not an owner's, and one changed after its owner deployed it.
DEPLOY_OWNER_FIRST = "Deploy '{asset}' from the source that owns it first, then rerun with --dry-run."
OWN_IT = (
    "Give '{asset}' the role 'owner' in this source's source.json, since the manifest records this source owning it."
)
REDEPLOY_OWNER = (
    "Deploy '{asset}' again from source '{owner}', which the manifest names as its owner, then rerun with --dry-run."
)
RESTORE_OWNERS_COPY = (
    "Put back the copy source '{owner}' deployed, for example by deploying '{asset}' again from that source, then "
    "rerun with --dry-run."
)


def _check_dependency(context: Context, asset: str) -> None:
    """A needed dependency is installed, and another source owns it with the hash of what is installed. Each refusal
    ends with the step to take."""
    destination = context.paths.dest_dir / asset
    first = DEPLOY_OWNER_FIRST.format(asset=asset)
    # A stat that fails is refused with its reason, never given the remedy for a missing dependency.
    if not state_files.is_present(destination, f"Dependency '{asset}'", first):
        raise DeployError(
            f"ERROR: Dependency '{asset}' not found at destination ({platform_support.normalize(destination)})", first
        )
    owner = context.manifest.shared_owners.get(asset)
    if owner is None:
        raise DeployError(f"ERROR: Dependency '{asset}' has no owner in the manifest", first)
    if owner == context.source_id:
        raise SourceRefusal(
            f"ERROR: Dependency '{asset}' is declared as both dependency and owned by this source",
            OWN_IT.format(asset=asset),
        )
    redeploy = REDEPLOY_OWNER.format(asset=asset, owner=owner)
    recorded = context.manifest.entry(owner, SHARED.key, asset)
    entry: Mapping[str, object] = recorded or {}
    owner_role = "" if recorded is None else manifest.shared_role(entry)
    if owner_role != "owner":
        raise DeployError(
            f"ERROR: Dependency '{asset}' owner '{owner}' does not have role 'owner' (has '{owner_role}')", redeploy
        )
    expected = entry.get("hash", "")
    if not isinstance(expected, str) or not hashing.HASH_PATTERN.fullmatch(expected):
        raise DeployError(
            f"ERROR: Dependency '{asset}' owner '{owner}' has no valid SHA-256 hash in manifest", redeploy
        )
    if hashing.hash_path(destination) != expected:
        raise DeployError(
            f"ERROR: Dependency '{asset}' at destination does not match owner's manifest hash",
            RESTORE_OWNERS_COPY.format(asset=asset, owner=owner),
        )


def shared_to_stage(context: Context, selected: list[str], assets: dict[str, str]) -> list[str]:
    """The shared assets this source owns that the selected skills need, which this run renders and installs."""
    needed = {dependency for name in selected for dependency in context.source.skills[name].shared_deps}
    return sorted(asset for asset in needed if assets.get(asset) == "owner")


def _skill_dependencies(context: Context, survivors: list[str]) -> dict[str, str]:
    """Each owned dependency reachable from a survivor, with its first dependent, without crossing source ownership."""
    required_by: dict[str, str] = {}
    pending = list(reversed(survivors))
    visited: set[str] = set()
    while pending:
        name = pending.pop()
        if name in visited:
            continue
        visited.add(name)
        dependencies = [item for item in context.owned.deps_of(SKILL).get(name, []) if item in context.owned.skills]
        for item in dependencies:
            required_by.setdefault(item, name)
        pending.extend(reversed(dependencies))
    return {item: reason for item, reason in required_by.items() if item not in survivors}


def _retained(context: Context, kind: ItemKind, survivors: list[str], staged: list[str]) -> dict[str, str]:
    """Owned items of a kind skills depend on that this run does not install but keeps, each with what needs it.

    A skill another source deploys can depend on a shared asset this source owns, declared there with the role
    dependency, so another source's skills keep shared assets too. Skills and agents are deployed only by the source
    whose skill declares them. A retained skill's own dependencies survive too, from the recorded transitive graph.
    """
    required_by: dict[str, str] = {}
    if kind is SKILL:
        required_by = _skill_dependencies(context, survivors)
    else:
        for name in survivors:
            for item in context.owned.deps_of(kind).get(name, []):
                required_by.setdefault(item, name)
    if kind is SHARED:
        for other, entry in sorted(context.manifest.sources.items()):
            if other == context.source_id:
                continue
            for skill_entry in (entry.get(SKILL.key) or {}).values():
                for asset in skill_entry.get(SHARED.dependency_key, []):
                    required_by.setdefault(asset, f"source {other}")
    return {
        item: required_by[item] for item in sorted(context.owned.of(kind)) if item not in staged and item in required_by
    }


def _ensure_transient_available(item: str, base: Path) -> None:
    """Refuse an item whose transient backup name or checking name is taken, before the first change.

    A run moves the item to its transient backup name, and a rollback or a finalization moves a copy it would delete to
    its checking name, judging it there again. Something already at either name is no copy of this run's: a stale
    backup, or a copy an earlier run could put nowhere else, or one the user made, which a run reaching it would take
    for its own. A name whose stat fails raises here, refusing the plan.
    """
    transient = base / transient_name(item)
    if file_presence.is_occupied(transient):
        raise DeployError(
            f"ERROR: Refusing to deploy '{item}': transient backup "
            f"already exists at {platform_support.normalize(transient)}",
            "Resolve or remove the stale backup after verifying its contents, then retry.",
            see_recovery("Backups"),
        )
    checking = base / checking_name(item)
    if file_presence.is_occupied(checking):
        raise DeployError(
            f"ERROR: Refusing to deploy '{item}': a copy the deployer was checking is at "
            f"{platform_support.normalize(checking)}",
            "Compare it with the item beside it, keep whichever copy you want, move the other out of the root, then "
            "retry.",
            see_recovery("Backups"),
        )


def check_ownership(context: Context, wanted: Mapping[ItemKind, list[str]]) -> None:
    owned, source_id, paths = context.owned, context.source_id, context.paths
    ownership = see_recovery("Ownership held by another source")

    def transfer(subject: str, owner: str) -> DeployError:
        return DeployError(
            f"ERROR: {subject} is owned by source '{owner}'.",
            f"To take it over, run '{PROG} --migrate-from {owner}', then rerun this deployment.",
            ownership,
        )

    def collision(subject: str, name: str, other: ItemKind, existing: str, owner: str) -> DeployError:
        if existing == name:
            return DeployError(
                f"ERROR: {subject} collides with a {other.noun} owned by source '{owner}'.",
                "One name cannot be deployed as two kinds. "
                f"Rename it in one source, or stop deploying it from '{owner}'.",
                ownership,
            )
        if owner == source_id:
            remedy = (
                f"Keep the name '{existing}', or deploy once without it so that it is removed, then deploy '{name}'."
            )
        else:
            remedy = f"Rename it in one source, or stop deploying '{existing}' from '{owner}'."
        return DeployError(
            f"ERROR: {subject} collides with {other.noun} '{existing}' owned by source '{owner}'.",
            f"The file system treats '{name}' and '{existing}' as one name. {remedy}",
            ownership,
        )

    # An owned item under the same root whose name the file system treats as this one's is the same file: another
    # source's copy of this very item is a transfer, and anything else is a collision, such as a skill and a shared
    # asset of one name, or Guide.md and guide.md on Windows.
    for kind, names in wanted.items():
        base = journal.root_directory(paths, kind.root)
        for name in names:
            subject = f"{kind.title} '{name}'"
            for other, existing, owner in _claims(context, kind, name):
                if other is not kind or existing != name:
                    raise collision(subject, name, other, existing, owner)
                if owner != source_id:
                    raise transfer(subject, owner)
            _ensure_transient_available(name, base)
        for name in sorted(owned.of(kind)):
            if name not in names:
                _ensure_transient_available(name, base)
    candidates = [
        journal.root_directory(paths, kind.root) / name
        for kind, names in wanted.items()
        for name in [*names, *owned.of(kind)]
    ]
    for destination in candidates:
        link = hashing.find_link(destination)
        if link is not None:
            raise DeployError(
                f"ERROR: Destination '{destination.name}' contains a "
                f"symlink or junction: {platform_support.normalize(link)}",
                "Remove it or restore the deployed copy after verifying its contents, then retry.",
            )
    # Every root the run creates holds the .backups a replaced or changed copy is kept in, which the run reaches only
    # after the manifest commit, so its place is judged here, while nothing has changed.
    journal.check_backup_roots(paths)


def _replace(
    record: journal.Journal,
    root: str,
    base: Path,
    source_path: Path,
    name: str,
    staged_hash: str,
    existing: str | None,
    retain: bool,
) -> None:
    destination = base / name
    if existing is not None:
        record.backup(root, name, existing, retain=retain)
        fsops.move(destination, base / transient_name(name))
    record.install(root, name, staged_hash)
    fsops.move(source_path, destination)


def changed_roots(entries: list[PlanEntry]) -> list[str]:
    """The root of each item carrying the plan out changes, once each, in the plan's order."""
    return list(dict.fromkeys(entry.kind.root for entry in entries if _changes(entry.action)))


def _changes(action: Action) -> bool:
    match action:
        case "REMOVE" | "RENAME" | "INSTALL" | "UPDATE" | "ADOPT" | "REPLACE":
            return True
        case "UNCHANGED" | "SKIP" | "PRESERVE" | "KEEP" | "DROP":
            return False
        case _:
            assert_never(action)


def carry_out(record: journal.Journal, paths: Paths, staging_dir: Path, entry: PlanEntry) -> None:
    """Make the one filesystem change the plan entry names; unchanged, skipped, preserved, kept, and dropped items
    need none."""
    kind = entry.kind
    base = journal.root_directory(paths, kind.root)
    match entry.action:
        case "REMOVE":
            record.backup(kind.root, entry.name, entry.existing, retain=False)
            fsops.move(base / entry.name, base / transient_name(entry.name))
        case "RENAME":
            # The old copy is backed up as a removal is, and the rendered copy installed under the new name.
            record.backup(kind.root, entry.previous, entry.existing, retain=False)
            fsops.move(base / entry.previous, base / transient_name(entry.previous))
            _replace(
                record, kind.root, base, staging_dir / kind.staging / entry.name, entry.name, entry.staged, None, False
            )
        case "INSTALL" | "UPDATE" | "ADOPT" | "REPLACE":
            _replace(
                record,
                kind.root,
                base,
                staging_dir / kind.staging / entry.name,
                entry.name,
                entry.staged,
                entry.existing or None,
                entry.action == "REPLACE",
            )
        case "UNCHANGED":
            # An unchanged item already holds the rendered copy, so it is left as it is: never renamed, so a directory
            # a terminal or an editor holds open cannot fail the run, and never journaled, since nothing of it needs
            # rolling back, and the bytecode caches its scripts made stay.
            pass
        case "SKIP" | "PRESERVE" | "KEEP" | "DROP":
            pass
        case _:
            assert_never(entry.action)
