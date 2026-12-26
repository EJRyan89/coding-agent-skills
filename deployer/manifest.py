"""The ownership manifest shared by every source deployed into a home directory."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import NotRequired, TypedDict, cast

import json_writer
from agent_skills import MAX_NAME
from atomic_file import is_read_only, read_refusals, while_refused
from git_client import OBJECT_NAME

from . import fsops, platform_support, state_files
from .errors import DEBUG_HINT, STATE_FILE, DeployError, os_error, see_recovery
from .hashing import HASH_PATTERN
from .kinds import ADAPTER_KIND, AGENT_KIND, DEPENDENCY_KINDS, KINDS, SHARED, SKILL, ItemKind, KindKey
from .names import safe_name_problem
from .source import is_valid_source_id
from .source_ref import REF_PATTERN

KINDS_ALLOWED = {
    "Manifest.ownership": "a skill entry also records the items it depends on, and a shared asset entry its role",
    "_valid_dependencies": "a skill names skill dependencies by skill names, agents by their file names, and shared "
    "assets by any safe name",
    "_validate": "each kind names its items its own way: a skill and its runtime adapter by a skill name and an agent "
    "by its file name, and only a shared asset entry has a role and only a skill entry dependencies",
}

MANIFEST_VERSION = 8
# The first version that records each skill's skill_deps; an older manifest's are upgraded in memory.
SKILL_DEPS_VERSION = 8
# Version 8 records direct skill dependencies so a skill left in place keeps its transitive closure. Older deployers
# refuse it rather than silently dropping those edges and removing dependencies. Versions 6/7 are upgraded in memory
# on read; the next atomic manifest commit saves the upgrade with the deployment's journaled changes.
# Version 7 added agent ownership; a version 6 manifest has no agents. Optional agent_deps and source_ref came later:
# an older entry without them records no agents for a preserved skill and no pinned ref, respectively.
OLDEST_READABLE_VERSION = 6
# The grammar names were deployed under before a source's names were held to the Agent Skills one, which refuses
# consecutive hyphens: a manifest recording such a name still reads, so a run refuses the name where the source gives
# it rather than calling the manifest malformed. Once the source renames it, with no renamed entry, since an old name
# with consecutive hyphens is refused there too, the deployed copy is one the source no longer has: removed when
# unmodified and preserved when modified, and a request recorded under the old name is not carried to the new one.
RECORDED_NAME_PATTERN = re.compile(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?")
DUPLICATION_ALLOWED = {
    "NAME_PATTERN": (
        "RECORDED_NAME_PATTERN is the grammar before skills/ejryan89-skill-core/scripts/agent_skills.py's NAME_PATTERN "
        "refused consecutive hyphens, read only from a manifest so a home deployed then still reads"
    ),
}
# What to do with a manifest the deployer cannot read, before it plans anything.
MANIFEST_REMEDY = (
    "Put back a copy you trust, or move it out of the skills folder and rerun with --dry-run.",
    see_recovery(STATE_FILE),
)


class ItemEntry(TypedDict):
    """One item's ownership entry, under its kind's key in a source entry.

    A shared asset's entry may record its role, and a skill's records the items of each kind it was deployed with,
    though an entry an older deployer wrote may lack a skill's agent_deps; `load` fills in skill_deps for a manifest
    older than SKILL_DEPS_VERSION.
    """

    hash: str
    role: NotRequired[str]
    skill_deps: NotRequired[list[str]]
    shared_deps: NotRequired[list[str]]
    agent_deps: NotRequired[list[str]]


class SourceEntry(TypedDict):
    """One source's entry under "sources", as `load` validates it and `source_entry` writes it.

    An entry an older deployer wrote may lack any field. source_dir, when present, is a path written as text, since a
    deployment refuses another checkout by it; deployed_at is not validated, since the deployer never reads it.
    selected_skills is no longer written, and an older entry keeps it until its source next deploys.
    """

    source_dir: NotRequired[str]
    source_commit: NotRequired[str]
    source_ref: NotRequired[str]
    deployed_at: NotRequired[object]
    requested_bundles: NotRequired[list[str]]
    requested_bundle_members: NotRequired[dict[str, list[str]]]
    requested_skills: NotRequired[list[str]]
    selected_skills: NotRequired[list[str]]
    skills: NotRequired[dict[str, ItemEntry]]
    shared: NotRequired[dict[str, ItemEntry]]
    wrappers: NotRequired[dict[str, ItemEntry]]
    agents: NotRequired[dict[str, ItemEntry]]


class ManifestData(TypedDict):
    """The manifest file's content; a field the deployer does not know is kept as it is."""

    manifest_version: int
    sources: dict[str, SourceEntry]
    last_run_id: NotRequired[str]


def source_entry(
    source_dir: str,
    deployed_at: str | None,
    *,
    commit: str | None = None,
    ref: str | None = None,
    requested_bundles: Collection[str] = (),
    requested_bundle_members: Mapping[str, list[str]] | None = None,
    requested_skills: Collection[str] = (),
    items: Mapping[KindKey, Mapping[str, ItemEntry]] | None = None,
) -> SourceEntry:
    """A source's entry as a deployment or a migration writes it, in the order the manifest has always held its fields.

    items maps each kind's key to its entries, written sorted by name; a kind it leaves out is written empty.
    """
    entry: SourceEntry = {"source_dir": source_dir}
    if commit is not None:
        entry["source_commit"] = commit
    if ref is not None:
        entry["source_ref"] = ref
    entry["deployed_at"] = deployed_at
    entry["requested_bundles"] = list(requested_bundles)
    entry["requested_bundle_members"] = dict(requested_bundle_members or {})
    entry["requested_skills"] = list(requested_skills)
    for kind in KINDS:
        entry[kind.key] = dict(sorted((items or {}).get(kind.key, {}).items()))
    return entry


def _by_kind() -> dict[str, dict[str, str]]:
    return {kind.key: {} for kind in KINDS}


def _by_dependency_kind() -> dict[str, dict[str, list[str]]]:
    return {kind.key: {} for kind in DEPENDENCY_KINDS}


@dataclass
class Ownership:
    hashes: dict[str, dict[str, str]] = field(default_factory=_by_kind)  # kind key -> item name -> hash
    # kind key -> skill name -> the items of that kind the skill was deployed with
    skill_deps: dict[str, dict[str, list[str]]] = field(default_factory=_by_dependency_kind)
    shared_roles: dict[str, str] = field(default_factory=dict)
    requested_skills: set[str] = field(default_factory=set)
    requested_bundles: set[str] = field(default_factory=set)
    # requested bundle -> the members the deployment that recorded the request expanded it to; an entry written
    # before members were recorded has none
    requested_bundle_members: dict[str, set[str]] = field(default_factory=dict)
    # whether the entry records the members of its bundle requests: an entry an earlier release wrote, by deploying or
    # by migrating, does not
    bundle_members_recorded: bool = False

    def of(self, kind: ItemKind) -> dict[str, str]:
        return self.hashes[kind.key]

    def deps_of(self, kind: ItemKind) -> dict[str, list[str]]:
        return self.skill_deps[kind.key]

    @property
    def skills(self) -> dict[str, str]:
        return self.of(SKILL)

    def installed_roots(self, declared: Mapping[str, Collection[str]]) -> set[str]:
        """The installed skills no other installed skill depends on, counting a dependency only when this entry records
        it and the source still declares it in `declared`, each skill's dependencies there.

        This is the reading of an entry that does not record what its bundle requests stood for. A skill a dependency
        explains is left out, so one installed only as another's dependency stands for no request. A dependency the
        entry records but the source no longer declares explains nothing: the upgrade of a manifest that recorded none
        filled in every other skill its source owned, and a skill an earlier deployment left in place kept that list,
        which no reading of the entry can tell from an exact one. Nor does a dependency the source declares but the
        entry does not record, so a skill a request stood for never becomes a dependency because the source added one,
        and the closure a skipped or preserved skill keeps, read from the entry alone, is unchanged. Every installed
        skill is then either one of these roots or a dependency the source declares of an installed skill, so reading
        the roots as chosen keeps every installed skill the source still offers. A dependency the source has dropped
        since makes its skill a root, which keeps that skill and completes its bundle.
        """
        recorded = self.deps_of(SKILL)
        explained = {
            dependency
            for name in self.skills
            for dependency in recorded.get(name, [])
            if dependency != name and dependency in declared.get(name, ())
        }
        return set(self.skills) - explained

    @property
    def shared(self) -> dict[str, str]:
        return self.of(SHARED)

    @property
    def adapters(self) -> dict[str, str]:
        return self.of(ADAPTER_KIND)

    @property
    def agents(self) -> dict[str, str]:
        return self.of(AGENT_KIND)


@dataclass
class Manifest:
    path: Path
    data: ManifestData
    owners: dict[str, dict[str, str]] = field(default_factory=_by_kind)  # kind key -> item name -> source ID
    # The SHA-256 of the text load read, or None for the empty manifest a missing file reads as, which the dry run
    # compares with the manifest as it stands once it has read the home.
    digest: str | None = None

    def owners_of(self, kind: ItemKind) -> dict[str, str]:
        return self.owners[kind.key]

    @property
    def skill_owners(self) -> dict[str, str]:
        return self.owners_of(SKILL)

    @property
    def shared_owners(self) -> dict[str, str]:
        return self.owners_of(SHARED)

    @property
    def sources(self) -> dict[str, SourceEntry]:
        return self.data.setdefault("sources", {})

    def source(self, source_id: str) -> SourceEntry | None:
        return self.sources.get(source_id)

    def source_commit(self, source_id: str) -> str | None:
        """The commit this source was last deployed from, or None for an entry written before it was recorded."""
        return (self.source(source_id) or {}).get("source_commit")

    def source_ref(self, source_id: str) -> str | None:
        """The ref a deployment made with --at named, or None when the source was last deployed as its checkout is."""
        return (self.source(source_id) or {}).get("source_ref")

    def ownership(self, source_id: str) -> Ownership:
        entry: SourceEntry = self.source(source_id) or {}
        owned = Ownership()
        for kind in KINDS:
            for name, value in entry.get(kind.key, {}).items():
                owned.of(kind)[name] = _hash_of(value)
                if kind is SKILL:
                    for dependency in DEPENDENCY_KINDS:
                        owned.deps_of(dependency)[name] = list(value.get(dependency.dependency_key, []))
                elif kind is SHARED:
                    owned.shared_roles[name] = str(shared_role(value))
        owned.requested_skills = set(entry.get("requested_skills", []))
        owned.requested_bundles = set(entry.get("requested_bundles", []))
        owned.requested_bundle_members = {
            name: set(members) for name, members in entry.get("requested_bundle_members", {}).items()
        }
        owned.bundle_members_recorded = "requested_bundle_members" in entry
        return owned

    def entry(self, source_id: str, kind: KindKey, name: str) -> ItemEntry | None:
        entry: SourceEntry = self.source(source_id) or {}
        value = entry.get(kind, {}).get(name)
        return value if isinstance(value, dict) else None

    def last_run_id(self) -> str:
        return self.data.get("last_run_id", "")

    def refuse_read_only(self) -> None:
        """Refuse a manifest that save could not replace, while nothing has changed: fsops.write_atomic refuses a
        read-only target, by atomic_file's is_read_only, which this reads too, so a run that went on would change the
        home and roll it all back at its commit."""
        if is_read_only(self.path):
            raise DeployError(
                f"ERROR: The manifest is read-only: {platform_support.normalize(self.path)}",
                "Make it writable, then retry.",
            )

    def save(self) -> None:
        """Replace the manifest file. A value the JSON writer refuses is a DeployError naming the file, which the
        run's journaled recovery handles. The paths the manifest records are refused before any write by the allowlist
        `config.derived_values` holds HOME and SOURCE_ROOT to, so none reaches it holding a lone surrogate. A name
        owned by two sources, or recorded as a skill and as a shared asset, which load refuses, is refused before any
        write too; a deployment refuses either collision while it plans, so none reaches it."""
        _owners_or_refusal(self.data)
        self.data["manifest_version"] = MANIFEST_VERSION
        try:
            text = json_writer.dumps(self.data, indent=2)
        except json_writer.JsonWriteRefused as exc:
            raise DeployError(
                f"ERROR: Cannot write the manifest {platform_support.normalize(self.path)}: {exc}", DEBUG_HINT
            ) from exc
        fsops.write_atomic(self.path, (text + "\n").encode("utf-8"))


def _is_recorded_name(name: str) -> bool:
    """A skill, bundle, or agent name a manifest may record: one a source may give, or one deployed before."""
    return (
        len(name) <= MAX_NAME
        and bool(RECORDED_NAME_PATTERN.fullmatch(name))
        and not platform_support.is_reserved_device_name(name)
    )


def _hash_of(value: object) -> str:
    recorded = value.get("hash") if isinstance(value, dict) else None
    return recorded if isinstance(recorded, str) else ""


def _is_agent_file(name: object) -> bool:
    """An agent's deployed file name: a safe name that is a valid item name followed by .md."""
    return (
        isinstance(name, str)
        and safe_name_problem(name, AGENT_KIND.noun) is None
        and name.endswith(AGENT_KIND.suffix)
        and _is_recorded_name(AGENT_KIND.item_name(name))
    )


def _valid_dependencies(values: object, kind: ItemKind) -> bool:
    """A skill entry's list of the items of one kind it depends on, each a name that kind's items may have."""
    if not isinstance(values, list):
        return False
    if kind is AGENT_KIND:
        return all(_is_agent_file(value) for value in values)
    if kind is SKILL:
        return all(isinstance(value, str) and _is_recorded_name(value) for value in values)
    return all(isinstance(value, str) and safe_name_problem(value, "shared dependency") is None for value in values)


def _validate_source_commit(source_id: str, entry: dict[object, object]) -> None:
    """A recorded commit is a full object name, so no manifest value passed to git is taken for an option; an entry
    written before it was recorded has none until it deploys.

    A deployment made with --at also records the ref it named, which is only ever printed, and only beside a commit.
    """
    if "source_commit" in entry:
        value = entry["source_commit"]
        if not isinstance(value, str) or not OBJECT_NAME.fullmatch(value):
            raise DeployError(f"ERROR: Manifest source '{source_id}' source_commit is malformed", *MANIFEST_REMEDY)
    if "source_ref" in entry:
        ref = entry["source_ref"]
        if "source_commit" not in entry or not isinstance(ref, str) or not REF_PATTERN.fullmatch(ref):
            raise DeployError(f"ERROR: Manifest source '{source_id}' source_ref is malformed", *MANIFEST_REMEDY)


def _validate(data: dict[object, object], sources: dict[object, object], version: int, path: Path) -> ManifestData:
    """The manifest as its shape, once no value that could later be joined to a path or trusted as a hash is malformed.

    sources and version are data's sources and manifest_version, which the caller has already read.
    """
    run_id = data.get("last_run_id", "")
    if not isinstance(run_id, str) or (run_id and safe_name_problem(run_id, "run ID") is not None):
        raise DeployError(
            f"ERROR: Manifest last_run_id is malformed: {platform_support.normalize(path)}", *MANIFEST_REMEDY
        )
    for source_id, entry in sources.items():
        if not is_valid_source_id(source_id):
            raise DeployError(f"ERROR: Manifest source ID is malformed: {source_id!r}", *MANIFEST_REMEDY)
        if not isinstance(entry, dict):
            raise DeployError(f"ERROR: Manifest source '{source_id}' is malformed", *MANIFEST_REMEDY)
        _validate_source_commit(source_id, entry)
        # A checkout recorded as anything but a path's text would let a deployment from another clone take the source
        # over unrefused.
        if "source_dir" in entry and not (isinstance(entry["source_dir"], str) and entry["source_dir"]):
            raise DeployError(f"ERROR: Manifest source '{source_id}' source_dir is malformed", *MANIFEST_REMEDY)
        # selected_skills is no longer written, but an older entry still carries it until its source next
        # deploys, so it is validated, never trusted, on read.
        for field_name in ("selected_skills", "requested_skills", "requested_bundles"):
            values = entry.get(field_name, [])
            if not isinstance(values, list) or not all(
                isinstance(value, str) and _is_recorded_name(value) for value in values
            ):
                raise DeployError("ERROR: Manifest selection fields are malformed", *MANIFEST_REMEDY)
        members = entry.get("requested_bundle_members", {})
        if not isinstance(members, dict) or not all(
            isinstance(name, str)
            and _is_recorded_name(name)
            and isinstance(values, list)
            and all(isinstance(value, str) and _is_recorded_name(value) for value in values)
            for name, values in members.items()
        ):
            raise DeployError("ERROR: Manifest selection fields are malformed", *MANIFEST_REMEDY)
        for kind in KINDS:
            items = entry.get(kind.key, {})
            if not isinstance(items, dict):
                raise DeployError("ERROR: Manifest selection fields are malformed", *MANIFEST_REMEDY)
            for name, value in items.items():
                named_like_skill = kind in (SKILL, ADAPTER_KIND)
                safe = isinstance(name, str) and safe_name_problem(name, "item") is None
                if (
                    not safe
                    or (named_like_skill and not _is_recorded_name(name))
                    or (kind is AGENT_KIND and not _is_agent_file(name))
                    or not isinstance(value, dict)
                    or not isinstance(value.get("hash"), str)
                    or not HASH_PATTERN.fullmatch(value["hash"])
                    or (kind is SHARED and shared_role(value) not in ("owner", "dependency"))
                    or (
                        kind is SKILL
                        and not all(
                            _valid_dependencies(
                                value.get(
                                    dependency.dependency_key,
                                    None if dependency is SKILL and version >= SKILL_DEPS_VERSION else [],
                                ),
                                dependency,
                            )
                            for dependency in DEPENDENCY_KINDS
                        )
                    )
                ):
                    raise DeployError(
                        f"ERROR: Manifest entry is malformed: source '{source_id}' {kind.key} {name!r}",
                        *MANIFEST_REMEDY,
                    )
    # Every field the shape gives a type was checked above; deployed_at, which it types as object, and a field it does
    # not name are kept as they are.
    return cast(ManifestData, data)


def shared_role(entry: Mapping[str, object]) -> object:
    """The role a shared asset's manifest entry records, reading an entry that records none as its owner's.

    Every deployer has written the role, but a hand-edited or foreign manifest may leave it out. This is the one
    reading of that: load's validation, the ownership read, the plan's check of a dependency's owner, and migration all
    read the role through it, so none of them takes the entry for another role."""
    return entry.get("role", "owner")


def _record_owners(data: ManifestData, kind: KindKey, label: str, owners: dict[str, str]) -> None:
    for source_id, entry in data["sources"].items():
        for name in entry.get(kind, {}):
            if name in owners and owners[name] != source_id:
                raise DeployError(
                    f"ERROR: {label} '{name}' is owned by both '{owners[name]}' and '{source_id}' in manifest",
                    *MANIFEST_REMEDY,
                )
            owners[name] = source_id


def _upgrade_dependencies(data: ManifestData) -> None:
    """Prepare an older manifest's missing edges without guessing from metadata newer than its installed skills.

    Unknown historical edges conservatively retain the source's other owned skills. A successful deployment replaces
    them with exact edges for each skill it installs; skipped and preserved skills keep the conservative graph.
    This changes only memory, so a dry run, a refusal, or a failed uncommitted deployment leaves the manifest intact.
    """
    if data["manifest_version"] >= SKILL_DEPS_VERSION:
        return
    for entry in data["sources"].values():
        skills = entry.get(SKILL.key, {})
        for name, details in skills.items():
            details.setdefault(SKILL.dependency_key, sorted(set(skills) - {name}))


def empty(path: Path) -> Manifest:
    """The manifest of a home no source has deployed to, which load reads a missing file as."""
    return Manifest(path, {"manifest_version": MANIFEST_VERSION, "sources": {}})


def save_if_missing(path: Path) -> None:
    """Save the empty manifest a missing one reads as, which a run does before it writes its journal.

    A journal is then only ever written beside a manifest, so one found beside none was moved or lost, never a first
    deployment's, and recovery refuses it rather than guess whether its run was committed. The empty manifest changes
    nothing the deployment reads, and stays if the run fails.
    """
    if not state_files.is_present(path, "The manifest", *MANIFEST_REMEDY):
        empty(path).save()


def load(path: Path, *, replaced: bool = False) -> Manifest:
    """The manifest at path, or the empty one a missing file reads as, refusing one the deployer cannot read.

    A read refused with PermissionError is tried again after atomic_file's short waits, as Windows refuses an open that
    meets another deployment's replace of the file while the replace holds the old one for delete. `check` and `verify`
    pass `replaced`, since they hold no deployment lock, so another deployment may be replacing the file: a name the
    replace hides for a moment, missing to the check or to the read, is then waited out too, rather than read as no
    manifest or refused. A reader under the lock meets no other deployment's replace, so a missing file is the empty
    manifest at once. The dry run holds no lock either and passes `replaced` too; once it has read the home, it
    compares the `digest` of its first load, the one that decided which checkout owns the source, with
    `current_digest` to refuse a deployment that committed meanwhile."""
    if not state_files.is_present(path, "The manifest", *MANIFEST_REMEDY, replaced=replaced):
        return empty(path)
    text = _read_text(path, replaced)
    raw = None if text is None else state_files.parse_json(text)
    if raw is None and text is not None and state_files.holds_lone_surrogate(text):
        raise DeployError(
            f"ERROR: Manifest {platform_support.normalize(path)} holds a lone surrogate, which an earlier"
            " release of the deployer could write and this one does not read.",
            *MANIFEST_REMEDY,
        )
    sources = raw.setdefault("sources", {}) if isinstance(raw, dict) else None
    if not isinstance(raw, dict) or not isinstance(sources, dict):
        raise DeployError(f"ERROR: Manifest is malformed: {platform_support.normalize(path)}", *MANIFEST_REMEDY)
    version = raw.get("manifest_version")
    if not isinstance(version, int) or isinstance(version, bool) or version < OLDEST_READABLE_VERSION:
        raise DeployError(f"ERROR: Manifest has unsupported schema version '{version}'", *MANIFEST_REMEDY)
    if version > MANIFEST_VERSION:
        raise DeployError(
            f"ERROR: Manifest schema version '{version}' is newer than supported version {MANIFEST_VERSION}",
            # A newer deployer wrote it, so this checkout is older than the one that last deployed. The pull is the
            # fast-forward that keeps a hub a clean checkout of main, since a deployment runs from the hub.
            "Update this checkout with 'git pull --ff-only origin main', or deploy from the checkout that wrote the "
            "manifest.",
        )
    data = _validate(raw, sources, version, path)
    _upgrade_dependencies(data)
    return Manifest(path, data, _owners_or_refusal(data), None if text is None else _digest(text))


def current_digest(path: Path) -> str | None:
    """The SHA-256 of the manifest's text as it stands, read as `load(path, replaced=True)` reads it, or None when no
    manifest is there, so it equals the `digest` of a load that read the same text. A read refused past the waits is
    refused as load refuses it, and text that is not UTF-8 gives a digest no load gives."""
    if not state_files.is_present(path, "The manifest", *MANIFEST_REMEDY, replaced=True):
        return None
    text = _read_text(path, True)
    return "not UTF-8" if text is None else _digest(text)


def _read_text(path: Path, replaced: bool) -> str | None:
    """The manifest's text, read through atomic_file's waits, or None when it is not UTF-8."""
    try:
        return while_refused(lambda: path.read_text(encoding="utf-8"), read_refusals(replaced=replaced))
    except OSError as exc:
        # A file another process holds, or one this user may not read, is not malformed: say which it is.
        raise os_error(exc, "read the manifest") from exc
    except UnicodeError:
        return None


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _owners_or_refusal(data: ManifestData) -> dict[str, dict[str, str]]:
    """Each kind's items by name with the source that owns each, or a refusal of a manifest that records one name as
    owned by two sources, or as a skill and as a shared asset: load refuses to read such a manifest, and save refuses
    to write one, so no run saves a manifest the next refuses."""
    owners = _by_kind()
    for kind in KINDS:
        _record_owners(data, kind.key, kind.title, owners[kind.key])
    _refuse_a_name_owned_as_skill_and_shared(data)
    return owners


def _refuse_a_name_owned_as_skill_and_shared(data: ManifestData) -> None:
    """Refuse a manifest that records one name as a skill and as a shared asset, which share one destination folder."""
    skills: dict[str, str] = {}
    shared: dict[str, str] = {}
    for source_id, entry in data["sources"].items():
        for kind, named in ((SKILL, skills), (SHARED, shared)):
            named.update(dict.fromkeys(cast(dict[str, object], entry.get(kind.key, {})), source_id))
    for name in sorted(skills):
        if name in shared:
            raise DeployError(
                f"ERROR: Destination name '{name}' is owned as a skill by '{skills[name]}' "
                f"and as a shared asset by '{shared[name]}' in manifest",
                *MANIFEST_REMEDY,
            )
