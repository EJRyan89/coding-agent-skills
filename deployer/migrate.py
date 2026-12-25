"""--migrate-from: move ownership of the items two sources both deploy from the old source to this one."""

from __future__ import annotations

from pathlib import Path

import file_presence

from . import hashing, journal, manifest, platform_support, source, state_files
from .context import Context
from .errors import DeployError, see_recovery
from .kinds import AGENT_KIND, KINDS, SHARED, SKILL, ItemKind
from .manifest import MANIFEST_REMEDY, SourceEntry, source_entry
from .report import ReportLine, members_recorded, print_report, requested_members

KINDS_ALLOWED = {
    "_migration_candidates": "this source takes over a shared asset only if it owns one, an agent only from its "
    "agents, and a skill only from its skills",
}


def _migration_candidates(context: Context, old_entry: SourceEntry, kind: ItemKind) -> list[str]:
    restore = (
        "Restore the copy the old source deployed, for example by deploying from that source again, "
        "then rerun --migrate-from.",
        see_recovery("Ownership held by another source"),
    )
    candidates: list[str] = []
    for name in sorted(old_entry.get(kind.key, {})):
        if kind is SHARED:
            if context.source.shared_assets.get(name) != "owner":
                continue
            put_back = (
                f"Put back skills/{name} in this checkout, or remove '{name}' from source.json's shared_assets, "
                "then rerun --migrate-from."
            )
            # A stat that fails is refused with its reason, and something other than a file as not a file, never as
            # a missing owner file.
            if not state_files.is_present(context.paths.skills_src / name, f"Owned shared asset '{name}'", put_back):
                raise DeployError(
                    f"ERROR: Cannot migrate shared asset '{name}': source owner file is missing.", put_back
                )
            if manifest.shared_role(old_entry[kind.key][name]) != "owner":
                continue
        elif kind is AGENT_KIND:
            if not name.endswith(kind.suffix) or kind.item_name(name) not in context.source.agents:
                continue
        elif name not in context.source.skills:
            continue
        expected = old_entry[kind.key][name]["hash"]
        subject = f"{kind.label} '{name}'" if kind.label else f"'{name}'"
        destination = journal.root_directory(context.paths, kind.root) / name
        if not kind.has_expected_type(destination):
            # Something of the other kind at the destination is named so, as the plan names it, never as missing; a
            # link to nothing is missing, since nothing can be read through it.
            state = f"is not {kind.type_name}" if file_presence.is_there(destination) else "is missing"
            raise DeployError(f"ERROR: Cannot migrate {subject}: destination {state}.", *restore)
        if not hashing.matches_recorded(destination, hashing.hash_path(destination), expected):
            raise DeployError(f"ERROR: Cannot migrate {subject}: destination differs from the old manifest.", *restore)
        candidates.append(name)
    return candidates


def _record_takeover(context: Context) -> None:
    """Record this checkout as the source's, as --take-over-source promised, when a migration moves nothing.

    A migration that moves items records the checkout with them. Without --take-over-source, or from the recorded
    checkout, the manifest is left as it is.
    """
    entry = context.manifest.source(context.source_id)
    if not context.options.take_over_source or entry is None:
        return
    recorded = entry.get("source_dir")
    current = context.paths.source_dir
    if recorded and platform_support.same_directory(Path(recorded), current):
        return
    entry["source_dir"] = platform_support.normalize(current)
    context.manifest.save()
    print(f"Recorded this checkout, {platform_support.normalize(current)}, as the source of '{context.source_id}'.")


def _carry_requests(
    context: Context, old: str, old_entry: SourceEntry, new_entry: SourceEntry, moved: set[str]
) -> None:
    """Carry each moved skill's request, on its own or through a bundle, to the root this source gives the skill.

    --all keeps an opt-in item only when it is requested, so a request has to move with its skills, in this source's
    terms: a moved skill the old source's requests stood for is requested here through the bundle this source puts it
    in, or on its own when this source offers it on its own. The old entry keeps its bundle requests while it keeps
    anything else: a bundle may hold members that stay with the old source, and its next deployment refuses the moved
    ones as another source's rather than removing the rest as no longer selected. `migrate` removes an old entry left
    with no item and no skill request, since its bundle requests then stand for nothing it still holds. An old entry
    that records no bundle members stands for what `requested_members` reads from its installed skills.

    This entry's own requests keep what they stood for. A bundle the migration carries a request into keeps the members
    its request already recorded beside the ones it gains, and every other bundle's record is left as it is. An entry
    an earlier release wrote, which records no members, is first recorded as standing for what it stood for: the skills
    its requests stand for become requested on their own, and each bundle request records the members this source
    gives it.
    """
    src = context.source
    requested = requested_members(context.manifest.ownership(old), src) & moved
    current = context.manifest.ownership(context.source_id)
    roots = set(source.root_names(src))
    skills = set(new_entry.get("requested_skills", [])) | (requested & roots)
    bundles = set(new_entry.get("requested_bundles", []))
    members = {name: set(values) for name, values in current.requested_bundle_members.items()}
    if not members_recorded(current):
        skills |= requested_members(current, src)
        members |= {bundle: set(src.bundles.get(bundle, ())) for bundle in bundles if bundle not in members}
    for bundle in {src.skill_bundle[name] for name in requested if name in src.skill_bundle}:
        bundles.add(bundle)
        members[bundle] = members.get(bundle, set()) | set(src.bundles[bundle])
    new_entry["requested_skills"] = sorted(skills)
    new_entry["requested_bundles"] = sorted(bundles)
    new_entry["requested_bundle_members"] = {name: sorted(members[name]) for name in sorted(members)}
    old_entry["requested_skills"] = [name for name in old_entry.get("requested_skills", []) if name not in moved]


def migrate(context: Context, old: str) -> None:
    paths, data = context.paths, context.manifest
    # A manifest whose stat fails is refused with its reason, and a directory in its place as not a file, never as
    # missing. The empty one a failed first deployment leaves, which records no source, is refused as a missing one.
    if not state_files.is_present(paths.manifest_file, "The manifest", *MANIFEST_REMEDY) or not data.sources:
        raise DeployError(
            "ERROR: Cannot migrate without an existing manifest.",
            "Nothing is deployed in this home, so there is nothing to take over: deploy without --migrate-from.",
        )
    old_entry = data.source(old)
    if old_entry is None:
        raise DeployError(
            f"ERROR: Migration source '{old}' is not present in the manifest.",
            f'Name a source ID listed under "sources" in {platform_support.normalize(paths.manifest_file)}.',
        )
    # In the table's order, so a refusal names the same item it always did.
    candidates = {kind.key: _migration_candidates(context, old_entry, kind) for kind in KINDS}
    if not any(candidates.values()):
        print("")
        print(f"No intersecting ownership entries to migrate from '{old}'.")
        _record_takeover(context)
        print("")
        return
    new_entry = data.sources.setdefault(context.source_id, source_entry("", None))
    new_entry["source_dir"] = platform_support.normalize(paths.source_dir)
    _carry_requests(context, old, old_entry, new_entry, set(candidates[SKILL.key]))
    for kind in KINDS:
        for name in candidates[kind.key]:
            new_entry.setdefault(kind.key, {})[name] = old_entry[kind.key].pop(name)
    # A bundle request alone does not keep the old source: it names no item, and any member that moved carried it
    # here. Nor does an old entry's selected_skills, which nothing reads any more.
    if not any(old_entry.get(key) for key in (*(kind.key for kind in KINDS), "requested_skills")):
        del data.sources[old]
    data.save()
    print("")
    print(f"Moved ownership from '{old}' to '{context.source_id}'.")
    print_report(
        "MIGRATED",
        ("MIGRATED",),
        [ReportLine(name, "MIGRATED", kind=kind.label) for kind in KINDS for name in candidates[kind.key]],
    )
