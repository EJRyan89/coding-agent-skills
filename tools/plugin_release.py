"""Build a release's plugin archives from its tag, pin their checksums in the marketplace, and check the pins.

Usage:
  python tools/plugin_release.py build vX.Y.Z [--output DIR] [--root DIR]
  python tools/plugin_release.py check [--root DIR]

`build` exports the tag's tree from the checkout, as `deploy.py --at` does, so the archives hold what the tag holds
whatever the checkout has moved on to, and assembles each plugin from it with tools/plugin_build.py, its manifest
carrying the tag's version without the `v`. It writes each archive into a new folder under the system temporary
directory, or into --output, for the release to attach, and then pins each plugin's entry in the checkout's
.claude-plugin/marketplace.json to it: an `archive` source naming the release asset the tag's archive is published as,
under the entry's `repository`, with the archive's `sha256`, which Claude Code refuses to install on a mismatch. That
file is the one this tool writes in the checkout, for a pull request to carry. It prints:

  ARCHIVE <plugin> "<path>" <sha256>   an archive built from the tag, for the release to attach
  PINNED <plugin> <tag> <sha256>       the marketplace entry now names it

`check` rebuilds, from the tag each pinned entry's URL names, every archive the checkout's marketplace pins, and
compares the digests. It prints, for each plugin:

  PIN_MATCHES <plugin> <tag>                       the pinned digest is the rebuilt archive's
  PIN_DIFFERS <plugin> <tag> <pinned> <rebuilt>    it is not
  UNPINNED <plugin> "<reason>"                     the entry names no release asset with a digest

Either command prints `FAILED <reason>` when the tag is not a release tag the checkout holds, its tree cannot be
assembled, the marketplace lists no plugin, a link of any kind stands at the marketplace or its .claude-plugin
folder, which is read as tools/plugin_build.py reads it, or a file cannot be read or written; `build` refuses before
it writes anything, and a pin or an archive it cannot write removes the archives it wrote and an output folder it made.

Exit status:
  0  build pinned every archive, or check found every pin matching
  1  a pin that does not match (PIN_DIFFERS or UNPINNED), or a last line FAILED <reason>
  2  a usage error
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import hashlib
import re
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import atomic_file
import file_presence
import json_writer
from flat_text import flat_text
from path_containment import resolved_path
from release_tags import is_release_tag

from deployer import source_ref
from deployer.errors import DeployError
from tools import plugin_build
from tools.checkout import ROOT_HELP, checkout_root

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
# Each write the tracked-write policy of tests/validation/fsops_platform.py finds here that is no write of a tracked
# file, with why.
TRACKED_WRITES_ALLOWED = {
    "atomic_file.TRACKED_FILE_MODE": "writes the marketplace through json_writer.write after read_marketplace refuses "
    "a link at the marketplace or at its folder",
}
# A release asset's URL: the repository's, its tag, and the archive's file name.
ASSET = re.compile(r"^(?P<repository>https://\S+?)/releases/download/(?P<tag>[^/]+)/(?P<file>[^/]+)\.zip$")


class ReleaseError(Exception):
    """A tag, tree, or marketplace a release cannot be built or checked from."""


def asset_url(repository: str, tag: str, plugin: str) -> str:
    return f"{repository.rstrip('/')}/releases/download/{tag}/{plugin}.zip"


def archives(root: Path, tag: str) -> dict[str, bytes]:
    """Each plugin's archive, built from the tag's tree with the tag's version, by plugin name."""
    if not is_release_tag(tag):
        raise ReleaseError(f"{tag} is not a release tag, vMAJOR.MINOR.PATCH")
    try:
        pin = source_ref.resolve(root, tag)
        export = source_ref.export(root, pin.commit)
    except DeployError as exc:
        raise ReleaseError(exc.one_line()) from exc
    try:
        tree = export / "tree"
        source, catalogue = plugin_build.load_source(tree), plugin_build.load_catalogue(tree)
        assembly = plugin_build.assemble(source, catalogue, tag[1:], plugin_build.load_readme(tree))
    except plugin_build.BuildError as exc:
        raise ReleaseError(f"the tree of {tag} cannot be assembled: {exc}") from exc
    finally:
        source_ref.remove(export)
    return {plugin.name: plugin_build.archive_bytes(plugin.files) for plugin in assembly.plugins}


def read_marketplace(root: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The checkout's marketplace document, and its plugin entries, which must each be an object. It is read as the
    build reads it, so a link at the marketplace or at its folder, or anything there but a regular file, is refused
    before anything is read through it or pinned."""
    try:
        document = plugin_build.marketplace_document(root, plugin_build.MARKETPLACE.as_posix())
    except plugin_build.BuildError as exc:
        raise ReleaseError(str(exc)) from exc
    if (
        not isinstance(document, dict)
        or not isinstance(plugins := document.get("plugins"), list)
        or not all(isinstance(entry, dict) for entry in plugins)
    ):
        raise ReleaseError(f"{plugin_build.MARKETPLACE.as_posix()} lists no plugins as objects")
    return document, plugins


def missing_folders(output: Path | None) -> list[Path]:
    """The folders `plugin_build.output_directory` would create for `output`, deepest first: the output, as it
    resolves, and each folder above it that nothing is at. A stat that fails raises its OSError."""
    if output is None:
        return []
    missing: list[Path] = []
    resolved = resolved_path(output)
    for current in (resolved, *resolved.parents):
        if file_presence.is_occupied(current):
            break
        missing.append(current)
    return missing


def _may_differ(path: Path, content: bytes) -> bool:
    """Whether the file at `path` no longer holds `content`, True too for one that cannot be read."""
    try:
        return path.read_bytes() != content
    except OSError:
        return True


def build(root: Path, tag: str, output: Path | None) -> list[str]:
    """Write the tag's archives into output and pin each marketplace entry to its release asset."""
    built = archives(root, tag)
    document, entries = read_marketplace(root)
    marketplace = root / plugin_build.MARKETPLACE
    if {entry.get("name") for entry in entries} != set(built):
        raise ReleaseError(f"the marketplace does not list exactly the plugins {tag} makes: {', '.join(built)}")
    for entry in entries:
        repository = entry.get("repository")
        if not isinstance(repository, str) or not repository.startswith("https://"):
            raise ReleaseError(
                f"marketplace entry {entry['name']} names no https repository its release assets live under"
            )
    # The pins add only ASCII text, so a marketplace the writer takes now it takes once pinned: refused here, before
    # the first archive is written.
    try:
        json_writer.dumps(document)
    except json_writer.JsonWriteRefused as exc:
        raise ReleaseError(f"{plugin_build.MARKETPLACE.as_posix()} cannot be written: {exc}") from exc
    unpinned = marketplace.read_bytes()
    try:
        # The folders output_directory makes, rather than the empty one it was given, go again when the build fails:
        # the output and each folder above it that was missing, deepest first.
        made = missing_folders(output)
    except OSError as exc:
        raise ReleaseError(f"--output {output} cannot be examined: {exc}") from exc
    folder = plugin_build.output_directory(output, root)
    if output is None:
        made = [folder]
    lines: list[str] = []
    written: list[Path] = []
    try:
        for entry in entries:
            name, repository = str(entry["name"]), str(entry["repository"])
            digest = hashlib.sha256(built[name]).hexdigest()
            path = folder / f"{name}.zip"
            written.append(path)
            path.write_bytes(built[name])
            entry["source"] = {"source": "archive", "url": asset_url(repository, tag, name), "sha256": digest}
            lines += [f'ARCHIVE {name} "{path}" {digest}', f"PINNED {name} {tag} {digest}"]
        json_writer.write(marketplace, document, indent=2, ensure_ascii=False, mode=atomic_file.TRACKED_FILE_MODE)
    except BaseException:
        # A marketplace or an archive that cannot be written leaves no archive behind: the output is as it was. An
        # interrupt may land once the marketplace is replaced, whose new pins need the archives.
        if _may_differ(marketplace, unpinned):
            raise
        for path in written:
            path.unlink(missing_ok=True)
        for created in made:
            created.rmdir()
        raise
    return lines


def check(root: Path) -> tuple[list[str], bool]:
    """Each pinned plugin's verdict against a rebuild from its tag, and whether every pin matches."""
    lines: list[str] = []
    rebuilt: dict[str, dict[str, bytes]] = {}
    entries = read_marketplace(root)[1]
    if not entries:
        raise ReleaseError(f"{plugin_build.MARKETPLACE.as_posix()} lists no plugin, so there is no pin to check")
    for entry in entries:
        name = str(entry.get("name"))
        source = entry.get("source")
        url = source.get("url") if isinstance(source, dict) else None
        digest = source.get("sha256") if isinstance(source, dict) else None
        match = ASSET.fullmatch(url) if isinstance(url, str) else None
        if match is None or match.group("file") != name or not isinstance(digest, str):
            lines.append(f"UNPINNED {name} {json_writer.dumps('its source names no release asset with a sha256')}")
            continue
        tag = match.group("tag")
        if tag not in rebuilt:
            rebuilt[tag] = archives(root, tag)
        if name not in rebuilt[tag]:
            lines.append(f"UNPINNED {name} {json_writer.dumps(f'{tag} makes no plugin of this name')}")
            continue
        actual = hashlib.sha256(rebuilt[tag][name]).hexdigest()
        lines.append(f"PIN_MATCHES {name} {tag}" if actual == digest else f"PIN_DIFFERS {name} {tag} {digest} {actual}")
    return lines, all(line.startswith("PIN_MATCHES ") for line in lines)


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python tools/plugin_release.py", description="Build, pin, and check a release's plugin archives."
    )
    # --root follows the command, as the usage shows it.
    rooted = argparse.ArgumentParser(add_help=False)
    rooted.add_argument("--root", type=checkout_root, default=REPOSITORY_ROOT, metavar="DIR", help=ROOT_HELP)
    commands = parser.add_subparsers(dest="command", required=True)
    built = commands.add_parser(
        "build", parents=[rooted], help="build the tag's archives and pin them in the marketplace"
    )
    built.add_argument("tag", help="the release tag, vMAJOR.MINOR.PATCH")
    built.add_argument("--output", type=Path, help="an absent or empty folder outside the checkout to write into")
    commands.add_parser("check", parents=[rooted], help="compare each pinned digest with a rebuild from its tag")
    options = parser.parse_args(arguments)
    try:
        if options.command == "build":
            print("\n".join(build(options.root, options.tag, options.output)))
            return 0
        lines, matched = check(options.root)
    except (ReleaseError, plugin_build.BuildError, OSError, json_writer.JsonWriteRefused) as exc:
        print(f"FAILED {flat_text(str(exc))}")
        return 1
    print("\n".join(lines))
    return 0 if matched else 1


if __name__ == "__main__":
    run_main(main, errors="backslashreplace")
