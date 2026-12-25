"""Where skills live: a sibling skill's scripts, and the skills directories a script must not write inside.

A script reaches a skill_deps sibling's modules through `sibling_scripts`, after the one line that puts
ejryan89-skill-core on sys.path, so the layout is known here once, in the checkout, the deployed home, and a Claude Code
plugin alike: each holds its skills in one flat directory. `plugin_name` tells a plugin apart, for what a plugin names
otherwise, such as its agents, which Claude Code namespaces under the plugin's name.

A file left inside a skill directory makes the deployer see that skill as modified and stop updating it, so a
script refuses an explicit output path inside its own skills directory or one the deployer owns.
"""

from __future__ import annotations

from console import failed_line, use_utf8_output

from pathlib import Path
from typing import override

import json_reader
from executable_locator import absolute_home
from file_presence import MISSING, is_present, refusal_reason
from path_containment import refused_in

# This skill's own folder name, which every dependent's fixed sys.path line and every check of that line names.
SKILL_CORE = "ejryan89-skill-core"
# The skills directory holding ejryan89-skill-core, and so every skill that imports it: the source tree's skills/, the
# deployed ~/.claude/skills, or a plugin's skills/.
SKILLS_ROOT = Path(__file__).resolve().parents[2]
# A Claude Code plugin's manifest, beside the plugin's skills directory; neither the checkout nor the deployed home has
# one there.
PLUGIN_MANIFEST = Path(".claude-plugin") / "plugin.json"


class MissingSibling(SystemExit):
    """A sibling skill a script reaches is not beside it, or its scripts are of another kind or cannot be examined.

    `sibling_scripts` runs while a script imports, before `console.run_main` can turn an exception into a FAILED
    line, so the lookup prints the line `run_main` would, `FAILED MissingSibling: <message>` on stdout, and this exit
    then ends the script with exit code 1 and nothing on stderr, rather than with a traceback.
    """

    def __init__(self, name: str, message: str) -> None:
        super().__init__(1)
        self.name = name
        self.message = message

    @override
    def __str__(self) -> str:
        return self.message


def sibling_scripts(name: str) -> Path:
    """The scripts directory of the sibling skill `name`, for a script to put on sys.path.

    The skills directory is flat in the checkout, the deployed home, and a plugin alike, so the sibling is
    SKILLS_ROOT/<name>, beside ejryan89-skill-core. A sibling whose scripts are missing, a link to nothing included,
    ends the script with a remedy; scripts of another kind, or ones a stat cannot examine, end it named as such, never
    as missing.
    """
    found = find_sibling_scripts(name)
    if isinstance(found, str):
        raise _reported(name, found)
    return found


def find_sibling_scripts(name: str) -> Path | str:
    """The scripts directory of the sibling skill `name`, or the reason it cannot be used, with its remedy, as
    `sibling_scripts` would end on it. It prints nothing and raises nothing, for a caller that runs a sibling's script
    by its path rather than importing it, such as a pipeline whose stdout another program reads, and that refuses in
    its own words; it never puts the folder on sys.path."""
    scripts = SKILLS_ROOT / name / "scripts"
    reason = refusal_reason(scripts, folder=True)
    if reason is None:
        return scripts
    if reason != MISSING:
        return f"skill {name}'s scripts {scripts} {reason}"
    try:
        plugin = plugin_name()
    except ValueError as error:
        return f"skill {name} has no scripts under {SKILLS_ROOT}; reinstall the plugin: {error}"
    remedy = (
        f"update or reinstall the plugin {plugin}"
        if plugin is not None
        else "deploy the skills that declare it in skill_deps again"
    )
    return f"skill {name} has no scripts under {SKILLS_ROOT}; {remedy}"


def _reported(name: str, message: str) -> MissingSibling:
    """The exit for a sibling the lookup cannot use, once its FAILED line is out on stdout in UTF-8, as `run_main`
    prints one."""
    missing = MissingSibling(name, message)
    use_utf8_output()
    print(failed_line(missing))
    return missing


def plugin_name() -> str | None:
    """The name of the Claude Code plugin these skills run from, or None in the checkout and the deployed home.

    A plugin holds its manifest beside its skills directory, and Claude Code namespaces every component the plugin
    carries under the manifest's name, so an agent `reviewer` of plugin `suite` is `suite:reviewer`. A manifest that
    cannot be read, such as a directory in its place, is not JSON, or names no plugin raises ValueError: the skills run
    from a plugin whose name cannot be known.
    """
    manifest = SKILLS_ROOT.parent / PLUGIN_MANIFEST
    try:
        if not is_present(manifest):
            return None
        document: object = json_reader.read_file(manifest)
    except OSError as error:
        raise ValueError(f"{manifest} cannot be read: {error.strerror or error}") from error
    except ValueError as error:
        raise ValueError(f"{manifest} is not JSON: {error}") from error
    name = document.get("name") if isinstance(document, dict) else None
    if not isinstance(name, str) or not name:
        raise ValueError(f"{manifest} names no plugin")
    return name


# Why finding the home folder here is no write there.
HOME_READS_ALLOWED = {
    "deployed_skill_roots": "names the deployer's folders so a script can refuse to write inside them"
}


def deployed_skill_roots() -> tuple[Path, ...]:
    """The directories the deployer owns, whatever skills directory this script runs from; RelativeEnvironmentPath
    where the home is not an absolute path, so a script refuses to write rather than judge a folder relative to the
    working directory as outside them."""
    home = absolute_home()
    return home / ".claude" / "skills", home / ".agents" / "skills"


def skills_directory_holding(path: Path) -> Path | None:
    """The skills directory `path` may lie inside, the running skills' own or one the deployer owns, or None, for a
    caller that refuses a path inside one. Each is judged by `path_containment.refused_in`, as given and resolved by
    `resolved_path`, so every spelling of a path inside one is found, a link into one and a spelling a file system opens
    as one's among them, and a symbolic link loop, which is left unresolved, is compared as written and refused by the
    caller's own stat or write of it, never ended by Python 3.12's RuntimeError."""
    return next((root for root in (SKILLS_ROOT, *deployed_skill_roots()) if refused_in(path, root)), None)
