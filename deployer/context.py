"""The state one deployment run carries: its options, what the user selected, and what the manifest records."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TextIO

from . import manifest, source, source_ref
from .kinds import ItemKind
from .manifest import Ownership
from .paths import Paths


@dataclass
class Options:
    select_all: bool = False
    force: bool = False
    force_items: list[str] = field(default_factory=list)
    include: list[str] = field(default_factory=list)
    uninstall: bool = False
    dry_run: bool = False
    migrate_from: str | None = None
    take_over_source: bool = False
    canary_home: str | None = None
    at: str | None = None
    unpin: bool = False
    unpin_release: bool = False
    debug: bool = False


@dataclass
class Selection:
    bundles: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    deselect_all: bool = False


@dataclass
class Context:
    paths: Paths
    options: Options
    source: source.Source
    config: dict[str, str]
    manifest: manifest.Manifest
    owned: Ownership  # not manifest.Ownership: in this class body, manifest names the field above
    stdin: TextIO
    selection: Selection = field(default_factory=Selection)
    # The commit --at deploys, or None when the run deploys the checkout as it is.
    pin: source_ref.Pin | None = None
    # The commit the run deploys, read once the rendered skills pass their checks; None from a folder that is no Git
    # checkout.
    commit: str | None = None

    @property
    def source_id(self) -> str:
        return self.source.source_id

    def forced(self, kind: ItemKind, item: str) -> bool:
        """Whether --force, or --force-item with the item's deployed name or its own name, replaces it."""
        named = self.options.force_items
        return self.options.force or item in named or kind.item_name(item) in named
