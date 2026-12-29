from __future__ import annotations

import hashlib
import os
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

import executable_locator
import file_presence
from path_containment import within
from runtime_support import RuntimeTable

from . import fsops, platform_support
from .arguments import usage_error
from .errors import DeployError, os_error

PRESENCE_ALLOWED = {
    "canary_home": (
        "names the requirement, an existing directory, which nothing there and a file there both fail alike; a stat "
        "that fails is refused with its reason before it"
    ),
}

RUNTIME_ALLOWED = {
    "CONFIGURATION_READERS codex": (
        "CODEX_HOME moves ~/.codex alone: Codex CLI still reads the adapters in ~/.agents/skills when it is set"
    ),
}


@dataclass(frozen=True)
class Paths:
    source_dir: Path
    home: Path
    # The tree the templates are read from, when it is not the checkout: a commit `--at` exported. The checkout stays
    # source_dir, the one the manifest records, the configuration reads, and SOURCE_ROOT names.
    tree_dir: Path | None = None
    # Copilot CLI's configuration directory, when COPILOT_HOME names one, as deploy.py read it at its start: a
    # deployment's report reads this field, verify reads COPILOT_HOME again from the environment it starts Copilot CLI
    # with, and a canary home clears it. None is the .copilot folder of the home.
    copilot_home: Path | None = None
    # What claude_config gives. Only the warning that Claude Code would not find a deployment reads it: nothing is
    # written where it points.
    claude_config: str | None = None

    @property
    def tree(self) -> Path:
        return self.tree_dir if self.tree_dir is not None else self.source_dir

    @property
    def source_file(self) -> Path:
        return self.tree / "source.json"

    @property
    def meta_dir(self) -> Path:
        return self.tree / "deploy-meta"

    @property
    def skills_src(self) -> Path:
        return self.tree / "skills"

    @property
    def agents_src(self) -> Path:
        return self.tree / "agents"

    @property
    def dest_dir(self) -> Path:
        return self.home / ".claude" / "skills"

    @property
    def adapter_dest_dir(self) -> Path:
        return self.home / ".agents" / "skills"

    @property
    def agent_dest_dir(self) -> Path:
        """Claude Code subagent definitions; one owned Markdown file per agent."""
        return self.home / ".claude" / "agents"

    @property
    def default_copilot_dir(self) -> Path:
        return self.home / ".copilot"

    @property
    def copilot_skills_dir(self) -> Path:
        """Copilot CLI's personal skills, which take precedence over the adapters: those of COPILOT_HOME when set."""
        return (self.copilot_home or self.default_copilot_dir) / "skills"

    @property
    def copilot_reads_adapters(self) -> bool:
        """Whether Copilot CLI reads adapter_dest_dir, which it does only while COPILOT_HOME is unset or names the
        .copilot folder of the home. Copilot compares the two spellings once each is resolved, letter case included, so
        the same folder spelled in another case on Windows still hides the adapters."""
        if self.copilot_home is None:
            return True
        return os.path.normpath(self.copilot_home) == os.path.normpath(self.default_copilot_dir)

    @property
    def deployer_dir(self) -> Path:
        return self.home / ".claude" / "deployer"

    @property
    def config_dir(self) -> Path:
        return self.deployer_dir / "config"

    @property
    def staging_root(self) -> Path:
        return self.deployer_dir / "staging"

    @property
    def lock_file(self) -> Path:
        return self.deployer_dir / ".deploy.lock"

    @property
    def lock_dir(self) -> Path:
        return self.deployer_dir / ".deploy.lock.d"

    @property
    def manifest_file(self) -> Path:
        return self.dest_dir / ".deploy-manifest.json"

    def config_file(self, source_id: str) -> Path:
        digest = hashlib.sha256(source_id.encode("utf-8")).hexdigest()[:12]
        return self.config_dir / f"{digest}.config"

    @property
    def managed_roots(self) -> tuple[Path, ...]:
        """Every directory the deployer reads recovery state from or writes into, beneath HOME."""
        return (
            self.dest_dir,
            self.adapter_dest_dir,
            self.agent_dest_dir,
            self.deployer_dir,
            self.config_dir,
            self.staging_root,
        )


# The variable that moves Copilot CLI's configuration directory from ~/.copilot. Copilot then reads personal skills from
# its skills folder alone and not from ~/.agents/skills. The --config-dir flag does the same for one session, unseen.
COPILOT_HOME = "COPILOT_HOME"


def copilot_home(environment: Mapping[str, str] | None = None) -> Path | None:
    """The directory COPILOT_HOME names, or None when it is unset or empty.

    A value that is not an absolute path is refused: Copilot CLI resolves it against the directory each session starts
    in, so no one folder is the one it reads skills from, and the deployer's own working directory is not it either.
    """
    try:
        return executable_locator.required_environment_path(COPILOT_HOME, environment)
    except executable_locator.RelativeEnvironmentPath as error:
        raise DeployError(
            f"ERROR: {error}, so GitHub Copilot CLI reads its configuration from a folder that depends on the "
            "directory it starts in.",
            f"Set {COPILOT_HOME} to an absolute path, or unset it, and run the command again; see \"Copilot's "
            'configuration directory" in docs/copilot-support.md.',
        ) from None


# The variable that moves Claude Code's configuration directory from ~/.claude, and with it the personal skills and
# agents Claude Code reads.
CLAUDE_CONFIG_DIR = "CLAUDE_CONFIG_DIR"


def claude_config() -> str | None:
    """CLAUDE_CONFIG_DIR as the environment gives it, relative or empty included, or None when it is unset."""
    return os.environ.get(CLAUDE_CONFIG_DIR)


# What reads the variable that moves each runtime's configuration, where moving it changes which skills the runtime
# finds of those a deployment installs.
CONFIGURATION_READERS: RuntimeTable[Callable[[], Path | str | None]] = {
    "claude-code": claude_config,
    "copilot-cli": copilot_home,
}


CANARY_MARKER = ".deploy-canary-home"
CANARY_MARKER_TEXT = (
    b"A --canary-home deployment used this directory as a throwaway home. Delete the directory when done.\n"
)


def canary_home(value: str) -> Path:
    """The throwaway home a --canary-home deployment uses, refused unless it cannot be anyone's real home.

    It must be a real directory strictly inside the temporary directory, and either empty, as `file_presence.listed`
    reads it, or already marked by an earlier canary deployment, so a second source can join it. The canonical path is
    returned, because a short name such as RUNNER~1 would be rejected as a configured value."""
    value = platform_support.normalize_path_input(value)
    if not platform_support.is_absolute(value):
        raise usage_error(f"--canary-home must be an absolute path (got: {value})")
    home = Path(value)
    if platform_support.is_link_or_junction(home):
        raise usage_error(f"--canary-home must not be a symlink or junction: {platform_support.normalize(home)}")
    # A stat that fails is refused with its reason, never as a missing directory.
    try:
        is_folder = file_presence.is_directory(home, other_is_absent=True)
    except OSError as exc:
        remedy = "Choose an empty directory you can read under the temporary directory, then retry."
        raise os_error(exc, "tell whether --canary-home is a directory", remedy) from exc
    if not is_folder:
        raise usage_error(f"--canary-home must be an existing directory: {platform_support.normalize(home)}")
    temporary = Path(platform_support.canonical_directory(tempfile.gettempdir()))
    resolved = Path(platform_support.canonical_directory(home))
    if not within(resolved, temporary, strict=True):
        raise usage_error(
            f"--canary-home must be inside the temporary directory {platform_support.normalize(temporary)} "
            f"(got: {platform_support.normalize(resolved)})"
        )
    try:
        entries = [entry.name for entry in file_presence.listed(resolved)]
    except OSError as exc:
        remedy = "Choose an empty directory you can read under the temporary directory, then retry."
        raise os_error(exc, "list --canary-home", remedy) from exc
    if entries and CANARY_MARKER not in entries:
        raise usage_error(
            "--canary-home must be an empty directory or one an earlier --canary-home deployment used: "
            f"{platform_support.normalize(resolved)}"
        )
    return resolved


def claim_canary_home(home: Path) -> None:
    """Mark a validated canary home, so a later --canary-home deployment of another source may join it. A marker whose
    stat fails is refused, never written over as though none were there."""
    marker = home / CANARY_MARKER
    try:
        marked = file_presence.is_occupied(marker)
    except OSError as exc:
        raise os_error(exc, "read the --canary-home marker") from exc
    if not marked:
        fsops.write_atomic(marker, CANARY_MARKER_TEXT)


def validate_managed_roots(paths: Paths) -> None:
    """Reject a symlink, junction, or non-directory at HOME, any managed root, or any directory between them.

    A link anywhere on these paths, HOME included, would redirect recovery deletions or installs outside HOME.
    """
    home = Path(paths.home)
    for root in paths.managed_roots:
        parts = Path(root).relative_to(home).parts
        components = [home, *(home.joinpath(*parts[:depth]) for depth in range(1, len(parts) + 1))]
        for component in components:
            if platform_support.is_link_or_junction(component):
                raise DeployError(
                    f"ERROR: Deployment path contains a symlink or junction: {platform_support.normalize(component)}",
                    "Replace it with a real directory, then retry.",
                )
            # A component whose stat fails raises, never passing as one that is not there.
            if file_presence.is_occupied(component) and not file_presence.is_directory(component, other_is_absent=True):
                raise DeployError(
                    f"ERROR: Deployment path component is not a directory: {platform_support.normalize(component)}",
                    "Move it aside after checking it, so the deployer can make the folder there, then retry.",
                )
