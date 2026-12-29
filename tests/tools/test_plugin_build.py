"""Regression suite for tools/plugin_build.py: assembling the Claude Code plugins from a source tree."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import threading
import zipfile
from collections.abc import Mapping
from contextlib import redirect_stdout
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import executable_locator
import frontmatter
import skill_menu
from presence_denial import denied as stat_denied
from skill_roots import SKILLS_ROOT, sibling_scripts
from test_private_folder import judged_folder_calls, recording_temporary_folders

sys.path.insert(0, str(sibling_scripts("audit-skill")))
sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))

import review_guard
import skill_inventory
from test_review_guard import make_run

from deployer import platform_support
from tools import plugin_agents, plugin_build

AGENT = "---\nname: {name}\ndescription: An agent.\ntools: Read\n{extra}---\n\nRun {{{{PYTHON}}}} -B it.\n"


class Source:
    """A source tree under a folder whose name has spaces, built one skill at a time."""

    def __init__(self, root: Path) -> None:
        self.root = root / "Source With Spaces"
        for folder in ("skills", "deploy-meta", "agents"):
            (self.root / folder).mkdir(parents=True)
        self.document: dict[str, object] = {"id": "test/fixture-skills", "bundles": {}}
        self.plugins = ["fixture-skills"]
        self.save()

    def save(self) -> None:
        (self.root / "source.json").write_text(json.dumps(self.document), encoding="utf-8", newline="\n")
        self.market(*self.plugins)

    def market(self, *names: str) -> None:
        """Write the marketplace file, listing these plugins."""
        entries = [
            {"name": name, "description": f"The {name} plugin.", "source": {"source": "archive"}} for name in names
        ]
        (self.root / ".claude-plugin").mkdir(exist_ok=True)
        (self.root / ".claude-plugin" / "marketplace.json").write_text(
            json.dumps({"name": "fixture", "plugins": entries}), encoding="utf-8", newline="\n"
        )

    def bundle(self, name: str, members: list[str], *, opt_in: bool = False) -> None:
        bundles = self.document["bundles"]
        assert isinstance(bundles, dict)
        bundles[name] = {"members": members, **({"opt_in": True} if opt_in else {})}
        if opt_in:
            self.plugins.append(f"fixture-skills-{name}")
        self.save()

    def skill(self, name: str, body: str = "Body.\n", **metadata: object) -> Path:
        directory = self.root / "skills" / name
        (directory / "scripts").mkdir(parents=True)
        (directory / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: Does {name}. Use it when asked.\n---\n\n{body}",
            encoding="utf-8",
            newline="\n",
        )
        meta = {"required_vars": [], "shared_deps": [], **metadata}
        (self.root / "deploy-meta" / f"{name}.json").write_text(json.dumps(meta), encoding="utf-8", newline="\n")
        if metadata.get("opt_in"):
            self.plugins.append(f"fixture-skills-{name}")
            self.save()
        return directory

    def agent(self, name: str, extra: str = "") -> None:
        (self.root / "agents" / f"{name}.md").write_text(
            AGENT.format(name=name, extra=extra), encoding="utf-8", newline="\n"
        )


@pytest.fixture
def source(tmp_path: Path) -> Source:
    return Source(tmp_path)


def assembled(source: Source, version: str = plugin_build.DEVELOPMENT_VERSION) -> plugin_build.Assembly:
    return plugin_build.assemble(
        plugin_build.load_source(source.root), plugin_build.load_catalogue(source.root), version
    )


def by_name(assembly: plugin_build.Assembly) -> dict[str, plugin_build.Plugin]:
    return {plugin.name: plugin for plugin in assembly.plugins}


def test_the_default_selection_is_one_plugin_named_for_the_repository_with_its_closure(source: Source) -> None:
    source.skill("core", selectable=False)
    source.skill("alpha", skill_deps=["core"])
    source.skill("beta")
    source.bundle("pair", ["beta"])
    plugins = by_name(assembled(source))
    assert list(plugins) == ["fixture-skills"]
    assert plugins["fixture-skills"].skills == ["alpha", "beta", "core"]
    assert "skills/core/SKILL.md" in plugins["fixture-skills"].files


def test_each_opt_in_bundle_and_skill_is_a_plugin_of_its_own_with_its_own_closure(source: Source) -> None:
    source.skill("core", selectable=False)
    source.skill("alpha")
    source.skill("dotnet-one", skill_deps=["core"])
    source.skill("solo", opt_in=True, skill_deps=["core"])
    source.bundle("dotnet", ["dotnet-one"], opt_in=True)
    plugins = by_name(assembled(source))
    assert list(plugins) == ["fixture-skills", "fixture-skills-dotnet", "fixture-skills-solo"]
    assert plugins["fixture-skills"].skills == ["alpha"]
    assert plugins["fixture-skills-dotnet"].skills == ["core", "dotnet-one"]
    assert plugins["fixture-skills-solo"].skills == ["core", "solo"]


def test_a_skill_ships_without_its_suites_and_with_python_answered_where_it_declares_it(source: Source) -> None:
    directory = source.skill("alpha", body="Run {{PYTHON}} -B tool.\n", required_vars=["PYTHON"])
    (directory / "scripts" / "tool.py").write_text("print('{{PYTHON}}')\n", encoding="utf-8", newline="\n")
    (directory / "scripts" / "test_tool.py").write_text("def test_it():\n    pass\n", encoding="utf-8", newline="\n")
    (directory / "scripts" / "data.bin").write_bytes(b"\xff\x00{{")
    files = by_name(assembled(source))["fixture-skills"].files
    assert sorted(files) == [
        ".claude-plugin/plugin.json",
        "skills/alpha/SKILL.md",
        "skills/alpha/scripts/data.bin",
        "skills/alpha/scripts/tool.py",
    ]
    assert files["skills/alpha/SKILL.md"].endswith(b"Run python -B tool.\n")
    assert files["skills/alpha/scripts/tool.py"] == b"print('python')\n"
    assert files["skills/alpha/scripts/data.bin"] == b"\xff\x00{{"


def test_a_token_a_skill_does_not_declare_is_refused_rather_than_shipped(source: Source) -> None:
    source.skill("alpha", body="Run {{PYTHON}} -B tool.\n")
    with pytest.raises(plugin_build.BuildError, match=r"keeps template tokens: skills/alpha/SKILL.md:\d+:Run"):
        assembled(source)


def test_an_item_needing_a_value_with_no_plugin_answer_is_left_out_with_its_dependents(source: Source) -> None:
    source.skill("rooted", selectable=False, required_vars=["SOURCE_ROOT"])
    source.skill("alpha", skill_deps=["rooted"])
    source.skill("beta")
    assembly = assembled(source)
    assert by_name(assembly)["fixture-skills"].skills == ["beta"]
    assert assembly.left_out == {"alpha": "rooted takes {{SOURCE_ROOT}}, which a plugin has no value for"}


ROOTED = (
    "---\nname: rooted\ndescription: Sweeps the repos under {{REPOS_ROOT}}. Use it when asked.\n---\n\n"
    'Run {{PYTHON}} -B sweep.py --repos-root "{{REPOS_ROOT}}" --protected "{{REPO_CLEANUP_PROTECTED}}" '
    '--regenerable "{{REPO_CLEANUP_REGENERABLE}}".\n'
)


def test_the_repositories_root_is_the_plugin_option_in_the_body_and_a_phrase_in_the_frontmatter(
    source: Source,
) -> None:
    # Claude Code substitutes a stored plugin option in a skill's body but leaves the frontmatter's placeholder as
    # written, so the description names the root in words.
    variables = ["PYTHON", "REPOS_ROOT", "REPO_CLEANUP_PROTECTED", "REPO_CLEANUP_REGENERABLE"]
    directory = source.skill("rooted", required_vars=variables)
    (directory / "SKILL.md").write_text(ROOTED, encoding="utf-8", newline="\n")
    solo = source.skill("solo", opt_in=True)
    # A script naming the option as text is no reason to declare it; only a variable the skill takes is.
    (solo / "scripts" / "names.py").write_text('OPTION = "${user_config.repos_root}"\n', encoding="utf-8")
    plugins = by_name(assembled(source))
    assert plugins["fixture-skills"].files["skills/rooted/SKILL.md"].decode("utf-8") == (
        "---\nname: rooted\ndescription: Sweeps the repos under your repositories root. Use it when asked.\n---\n\n"
        'Run python -B sweep.py --repos-root "${user_config.repos_root}" --protected "" --regenerable "".\n'
    )
    manifest = json.loads(plugins["fixture-skills"].files[skill_menu.PLUGIN_MANIFEST])
    assert manifest["userConfig"] == {
        "repos_root": {
            "type": "directory",
            "title": "Repositories root",
            "description": "The absolute path of the folder holding your git repositories, which repo-cleanup "
            "sweeps. It is used as typed.",
            "required": True,
        }
    }
    assert "userConfig" not in json.loads(plugins["fixture-skills-solo"].files[skill_menu.PLUGIN_MANIFEST])


def test_a_plugin_value_naming_an_option_no_plugin_declares_is_a_build_error(
    source: Source, monkeypatch: pytest.MonkeyPatch
) -> None:
    variables = ["PYTHON", "REPOS_ROOT", "REPO_CLEANUP_PROTECTED", "REPO_CLEANUP_REGENERABLE"]
    directory = source.skill("rooted", required_vars=variables)
    (directory / "SKILL.md").write_text(ROOTED, encoding="utf-8", newline="\n")
    monkeypatch.setattr(plugin_build, "PLUGIN_OPTIONS", {})
    with pytest.raises(plugin_build.BuildError, match=r"^no plugin option is declared for repos_root$"):
        assembled(source)


GUARD_HOOK = (
    "hooks:\n"
    "  PreToolUse:\n"
    '    - matcher: "Read|Bash"\n'
    "      hooks:\n"
    "        - type: command\n"
    "          command: >-\n"
    '            {{PYTHON}} -I -c "import os, runpy;\n'
    "            runpy.run_path(os.path.expanduser('~/.claude/skills/core/scripts/guard.py'))\"\n"
    "          timeout: 30\n"
    "          onFailure: block\n"
)


def test_an_agent_ships_answered_and_namespaced_where_a_skill_names_it(source: Source) -> None:
    source.agent("plain")
    source.skill("alpha", body="Start a subagent of type `plain`, not plain.\n", agent_deps=["plain"])
    plugin = by_name(assembled(source))["fixture-skills"]
    assert plugin.agents == ["plain"]
    assert plugin.files["agents/plain.md"].endswith(b"Run python -B it.\n")
    assert plugin.files["skills/alpha/SKILL.md"].endswith(
        b"Start a subagent of type `fixture-skills:plain`, not plain.\n"
    )
    assert skill_menu.PLUGIN_HOOKS not in plugin.files


def test_an_agents_hooks_move_into_the_plugins_hooks_file_with_its_scripts_under_the_plugin(source: Source) -> None:
    source.agent("guarded", extra=GUARD_HOOK)
    source.skill("beta", agent_deps=["guarded"])
    source.bundle("reviews", ["beta"])
    assembly = assembled(source)
    assert assembly.left_out == {}
    plugin = by_name(assembly)["fixture-skills"]
    agent = plugin.files["agents/guarded.md"].decode()
    assert agent == "---\nname: guarded\ndescription: An agent.\ntools: Read\n---\n\nRun python -B it.\n"
    arguments = (
        '-I -c "import os, runpy; runpy.run_path(os.path.join(os.environ['
        "'CLAUDE_PLUGIN_ROOT'], 'skills', 'core', 'scripts', 'guard.py'))\""
    )
    # Pinned as written rather than read from skill_menu: sh and PowerShell each read the whole command, sh starting
    # python or else python3 on its last line, PowerShell starting python and exiting with its status before it.
    command = (
        f"set -- \\\n$global:LASTEXITCODE = 1\nset -- \\\npython {arguments}\nset -- \\\nexit $LASTEXITCODE\n"
        f'p=$(command -v python); exec "${{p:-python3}}" {arguments}'
    )
    hooks = {
        "hooks": {
            "PreToolUse": [
                {
                    "matcher": "Read|Bash",
                    "hooks": [{"type": "command", "command": command, "timeout": 30, "onFailure": "block"}],
                }
            ]
        }
    }
    # The archive's checksum is pinned in the marketplace, so the hooks file's bytes are its format: two-space
    # indents, escaped past ASCII, and a newline.
    assert plugin.files[skill_menu.PLUGIN_HOOKS].decode("ascii") == json.dumps(hooks, indent=2) + "\n"
    assert plugin.files[skill_menu.PLUGIN_HOOKS].startswith(b'{\n  "hooks": {\n    "PreToolUse": [\n')


STOP_HOOK = (
    "hooks:\n"
    "  Stop:\n"
    "    - hooks:\n"
    "        - type: command\n"
    "          command: >-\n"
    "            {{PYTHON}} -I -c \"import os, runpy, sys; sys.argv.append('stop');\n"
    "            runpy.run_path(os.path.expanduser('~/.claude/skills/core/scripts/guard.py'))\"\n"
    "          timeout: 30\n"
)


def test_an_agents_stop_hook_moves_as_subagent_stop_matching_that_agent_alone(source: Source) -> None:
    # Claude Code runs an agent's own Stop hook as SubagentStop for that agent; a plugin's hooks file runs it for every
    # subagent of every session, so it matches the plugin's agent by its namespaced type, anchored at both ends.
    source.agent("guarded", extra=GUARD_HOOK + STOP_HOOK.removeprefix("hooks:\n"))
    source.skill("beta", agent_deps=["guarded"])
    source.bundle("reviews", ["beta"])
    plugin = by_name(assembled(source))["fixture-skills"]
    hooks = json.loads(plugin.files[skill_menu.PLUGIN_HOOKS])["hooks"]
    assert list(hooks) == ["PreToolUse", "SubagentStop"]
    [stop] = hooks["SubagentStop"]
    assert stop["matcher"] == "^fixture-skills:guarded$"
    [command] = stop["hooks"]
    assert sorted(command) == ["command", "timeout", "type"], "it never blocks: no onFailure"
    assert "sys.argv.append('stop')" in command["command"]
    assert "'CLAUDE_PLUGIN_ROOT'], 'skills', 'core', 'scripts', 'guard.py'" in command["command"]


def test_an_agent_type_a_matcher_cannot_name_as_itself_is_refused() -> None:
    # A plugin and an agent are each named in letters, digits, hyphens, and underscores, so their namespaced type is
    # its own matcher; any other character would be read by the matcher's regular expression.
    hooks: dict[str, plugin_agents.Node] = {"Stop": [{"hooks": []}]}
    assert plugin_agents.plugin_events(hooks, "suite:guarded_1") == {
        "SubagentStop": [{"matcher": "^suite:guarded_1$", "hooks": []}]
    }
    for agent_type in ("suite:guard.ed", "suite:guarded|Explore", "a:b:c", ""):
        with pytest.raises(plugin_agents.AgentError, match="cannot be matched as itself"):
            plugin_agents.plugin_events(hooks, agent_type)


def test_the_reviewer_agents_stop_hook_ships_as_subagent_stop_that_never_blocks() -> None:
    # The code-review reviewer's end mark, which check reads to tell an attempt that ended from one running.
    source = plugin_build.load_source(plugin_build.REPOSITORY_ROOT)
    assembly = plugin_build.assemble(source, plugin_build.load_catalogue(plugin_build.REPOSITORY_ROOT))
    carrying = [plugin for plugin in assembly.plugins if "code-review-reviewer" in plugin.agents]
    assert carrying
    for plugin in carrying:
        hooks = json.loads(plugin.files[skill_menu.PLUGIN_HOOKS])["hooks"]
        [stop] = hooks["SubagentStop"]
        assert stop["matcher"] == f"^{plugin.name}:code-review-reviewer$"
        [command] = stop["hooks"]
        assert "onFailure" not in command
        # The wrapper exits 0 on any exception, as the PostToolUse counter's does, and passes `stop`.
        assert "sys.argv.append('stop'); sys.excepthook = lambda kind, error, trace: os._exit(0);" in command["command"]
        pre = [hook["command"] for entry in hooks["PreToolUse"] for hook in entry["hooks"]]
        assert any("sys.argv.append('stops');" in line for line in pre), "the guard's claims are tracked"


def test_the_built_reviewer_s_own_commands_claim_an_attempt_then_mark_its_end(tmp_path: Path) -> None:
    # The plugin's PreToolUse and SubagentStop commands as plugin_agents writes them into the hooks file, each started
    # in a hook shell as Claude Code starts a plugin's hook, with CLAUDE_PLUGIN_ROOT naming the built plugin, and given
    # the events Claude Code gives the plugin's reviewer: the tracked claim marks its attempt's log `stops`, and the
    # end the agent-type matcher selects marks it `ended`, which check reads to spend an attempt whose reviewer ended.
    source = plugin_build.load_source(plugin_build.REPOSITORY_ROOT)
    assembly = plugin_build.assemble(source, plugin_build.load_catalogue(plugin_build.REPOSITORY_ROOT))
    plugin = next(plugin for plugin in assembly.plugins if "code-review-reviewer" in plugin.agents)
    output = tmp_path / "Plugins With Spaces"
    plugin_build.write(assembly, output, archive=False)
    hooks = json.loads(plugin.files[skill_menu.PLUGIN_HOOKS])["hooks"]
    [pre], [stop] = hooks["PreToolUse"], hooks["SubagentStop"]
    reviewer = f"{plugin.name}:code-review-reviewer"
    assert re.search(pre["matcher"], "Read")
    assert re.search(stop["matcher"], reviewer), "the end of the plugin's reviewer runs the command"
    assert not re.search(stop["matcher"], "code-review-reviewer"), "a deployed reviewer's end is not the plugin's"
    # The temporary directory the hooks find, which holds the claims folder and, as prepare makes it, the run.
    temporary = tmp_path / "Temporary With Spaces"
    run = make_run(temporary / "code-review-run-abc", ["generic-review"])
    shims = tmp_path / "shims"
    shims.mkdir()
    python = shims / "python"
    python.write_text(f"#!/bin/sh\nexec '{sys.executable}' \"$@\"\n", encoding="utf-8")
    python.chmod(0o755)  # Bash runs a program off Windows only when it is executable
    environment = {
        **os.environ,
        "PATH": str(shims),
        "CLAUDE_PLUGIN_ROOT": str(output / plugin.name),
        **dict.fromkeys(("TMPDIR", "TEMP", "TMP", "XDG_RUNTIME_DIR"), str(temporary)),
    }
    agent = {"agent_id": "a71dab35ebc1b97eb", "agent_type": reviewer}
    claim = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Read",
        "tool_input": {"file_path": str(run / "work" / "generic-review.prompt.md")},
        "cwd": str(tmp_path),
        **agent,
    }
    end = {"hook_event_name": "SubagentStop", "stop_hook_active": False, **agent}
    shell = hook_shells()[0]
    for entry, event, expected in (
        (pre, claim, [{"stops": True}]),
        (stop, end, [{"stops": True}, {"ended": True}]),
    ):
        [command] = entry["hooks"]
        completed = subprocess.run(
            [*shell, command["command"]],
            input=json.dumps(event),
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=environment,
            check=False,
        )
        assert (completed.returncode, completed.stdout, completed.stderr) == (0, "", ""), event["hook_event_name"]
        log = review_guard.read_log(run, "generic-review", 0).read_text(encoding="utf-8")
        assert [json.loads(line) for line in log.splitlines()] == expected, event["hook_event_name"]


@pytest.mark.parametrize(
    ("hook", "problem"),
    [
        (GUARD_HOOK.replace("os.path.expanduser('~/.claude/skills/", "('~/.claude/skills/"), "home's Claude folder"),
        ("hooks: none\n", "not a block mapping of event names"),
        ("hooks:\n  PreToolUse: {matcher: Read}\n", "agent guarded: hooks:"),
        ("hooks:\n  PreToolUse:\n    - matcher: Read\n    matcher: Bash\n", "share an indentation"),
        # The home's Claude folder in each other spelling a command may give it.
        *(
            (GUARD_HOOK.replace("os.path.expanduser('~/.claude/skills/core/scripts/guard.py')", f"'{path}'"), "home's")
            for path in (
                "$HOME/.claude/skills/core/scripts/guard.py",
                "${HOME}/.claude/settings.json",
                "%USERPROFILE%\\\\.claude\\\\skills\\\\core\\\\scripts\\\\guard.py",
                # Windows folds case, so this is the same folder.
                "%USERPROFILE%/.Claude/settings.json",
                "$env:USERPROFILE/.claude/agents",
            )
        ),
        (
            GUARD_HOOK.replace(
                "os.path.expanduser('~/.claude/skills/core/scripts/guard.py')",
                "os.path.join(os.path.expanduser('~'), '.claude', 'skills', 'core', 'scripts', 'guard.py')",
            ),
            "home's",
        ),
        # A sequence of scalars is not the subset the hooks are read from.
        ("hooks:\n  PreToolUse:\n    - Read\n", "not a key of its own: Read"),
        (GUARD_HOOK.replace("timeout: 30", "timeout: ²"), r"timeout is not a number of at most \d+ ASCII digits: ²"),
        (GUARD_HOOK.replace("timeout: 30", "timeout: 3" + "0" * 5000), r"timeout is not a number of at most \d+ ASCII"),
        # Python's arguments in a form sh and PowerShell read differently: an expansion one of them makes, an escape
        # only sh reads, a separator only sh reads outside quotes, or a second quoted string.
        *(
            (
                GUARD_HOOK.replace(' -I -c "import os, runpy;', f' -I -c "import os, runpy; {code};'),
                "hook's Python arguments",
            )
            for code in ("print('$HOME')", "print('`date`')", "print('\\\\x41')")
        ),
        (GUARD_HOOK.replace(' -I -c "import', ' -I; echo -c "import'), "hook's Python arguments"),
        (GUARD_HOOK.replace(' -I -c "import', ' -I "-X" -c "import'), "hook's Python arguments"),
        # An agent's own Stop matches nothing: the plugin's SubagentStop matches its agent, so a matcher of its own
        # would be replaced unread.
        (
            STOP_HOOK.replace("    - hooks:\n", '    - matcher: "Explore"\n      hooks:\n'),
            "a Stop entry is a mapping of hooks with no matcher of its own",
        ),
    ],
)
def test_hooks_a_plugin_cannot_carry_as_written_are_refused(source: Source, hook: str, problem: str) -> None:
    source.agent("guarded", extra=hook)
    source.skill("beta", agent_deps=["guarded"])
    with pytest.raises(plugin_build.BuildError, match=problem):
        assembled(source)


GUARD_ARGUMENTS = [
    "-I",
    "-c",
    "import os, runpy; runpy.run_path(os.path.join(os.environ['CLAUDE_PLUGIN_ROOT'], 'skills', 'core', 'scripts', "
    "'guard.py'))",
]
# A program that records the arguments it was started with, by the name it was started as, and exits as told.
RECORDER = (
    "import json, os, sys\n"
    "with open(os.path.join(os.environ['SHIM_RECORDS'], sys.argv[1]), 'w', encoding='utf-8') as record:\n"
    "    json.dump(sys.argv[2:], record)\n"
    "if os.environ.get('SHIM_WARNING'):\n"
    "    print(os.environ['SHIM_WARNING'], file=sys.stderr)\n"
    "sys.exit(int(os.environ['SHIM_STATUS']))\n"
)


def start_built_hook(
    source: Source,
    tmp_path: Path,
    shell: list[str],
    pythons: tuple[str, ...],
    status: int = 0,
    *,
    batch: bool = False,
    variables: Mapping[str, str] | None = None,
) -> tuple[subprocess.CompletedProcess[str], dict[str, list[str]]]:
    """Build the guarded agent's plugin, run its hook's command in `shell` with a PATH of the named Python shims
    alone, so no Python of the machine's is found by any name, and return the result and each shim's arguments. Each
    shim is a script Bash runs, Git Bash's included, or with `batch` a batch file, which PowerShell runs on Windows;
    `variables` are added to the environment the shell inherits."""
    source.agent("guarded", extra=GUARD_HOOK)
    source.skill("beta", agent_deps=["guarded"])
    hooks = json.loads(by_name(assembled(source))["fixture-skills"].files[skill_menu.PLUGIN_HOOKS])
    command = hooks["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    shims, records = tmp_path / "shims", tmp_path / "records"
    shims.mkdir()
    records.mkdir()
    recorder = tmp_path / "recorder.py"
    recorder.write_text(RECORDER, encoding="utf-8")
    for name in pythons:
        if batch:
            (shims / f"{name}.cmd").write_text(f'@"{sys.executable}" "{recorder}" {name} %*\r\n', encoding="utf-8")
            continue
        script = shims / name
        script.write_text(f"#!/bin/sh\nexec '{sys.executable}' '{recorder}' {name} \"$@\"\n", encoding="utf-8")
        script.chmod(0o755)  # Bash runs a program off Windows only when it is executable
    environment = {
        **os.environ,
        "PATH": str(shims),
        "SHIM_RECORDS": str(records),
        "SHIM_STATUS": str(status),
        **(variables or {}),
    }
    completed = subprocess.run(
        [*shell, command], capture_output=True, text=True, encoding="utf-8", env=environment, check=False
    )
    started = {record.name: json.loads(record.read_text(encoding="utf-8")) for record in records.iterdir()}
    return completed, started


def hook_shells() -> list[list[str]]:
    """Each POSIX shell Claude Code may run a plugin hook in on this platform, as it starts one: Git Bash on Windows;
    sh on macOS and Linux, beside Bash and dash, which is sh on Debian and Ubuntu, wherever they are found."""
    bash = platform_support.find_bash()
    if bash is None:
        raise AssertionError("Bash was not found; it is required for repository validation.")
    if platform_support.WINDOWS:
        return [[bash, "-c"]]
    sh = executable_locator.find_executable("sh")
    if sh is None:
        raise AssertionError("sh was not found; macOS and Linux both provide it.")
    dash = executable_locator.find_executable("dash")
    return [[bash, "-c"], [sh, "-c"], *([[dash, "-c"]] if dash else [])]


# The two PowerShells Claude Code may run a hook in on Windows without Git Bash: PowerShell 7, which validation needs
# on every platform, and Windows PowerShell 5.1, which every Windows has and which parses some text 7 reads.
# Claude Code runs a hook in PowerShell on Windows where Git Bash is not installed: PowerShell 7, which validation needs
# on every platform, or Windows PowerShell 5.1, which every Windows has and which parses some text 7 reads. Each case
# below runs under pwsh, and again under Windows PowerShell where it exists.
WINDOWS_POWERSHELL = "Windows PowerShell 5.1 exists only on Windows"


def powershell(name: str) -> list[str]:
    """The PowerShell named, started as a hook's shell, from this process's PATH."""
    found = (
        platform_support.find_pwsh(os.environ.get("PATH", ""))
        if name == "pwsh"
        else executable_locator.find_executable(name)
    )
    if found is None:
        raise AssertionError(f"{name} was not found; validation needs pwsh, and every Windows has powershell.")
    return [found, "-NoProfile", "-NonInteractive", "-Command"]


@pytest.mark.parametrize(
    ("pythons", "started"),
    [
        # Homebrew's and python.org's Python on macOS, and Linux without python-is-python3, name it python3 alone, and
        # a hook that started python alone blocked every matched tool call there.
        pytest.param(("python3",), "python3", id="python3 alone"),
        # Windows installers name Python python, and a python3 there may be the Microsoft Store's alias.
        pytest.param(("python", "python3"), "python", id="python first"),
        pytest.param(("python",), "python", id="python alone"),
    ],
)
def test_the_plugins_hook_starts_python_in_sh_and_bash_by_the_name_the_machine_gives_it(
    source: Source, tmp_path: Path, pythons: tuple[str, ...], started: str
) -> None:
    for number, shell in enumerate(hook_shells()):
        folder = tmp_path / str(number)
        folder.mkdir()
        completed, recorded = start_built_hook(Source(folder), folder, shell, pythons, status=3)
        # The guard's own status is the hook's, so a guard that fails blocks the call, as onFailure: block asks.
        assert (completed.returncode, recorded) == (3, {started: GUARD_ARGUMENTS}), (shell, completed.stderr)


def test_the_plugins_hook_with_no_python_by_either_name_fails_naming_python3(source: Source, tmp_path: Path) -> None:
    for number, shell in enumerate(hook_shells()):
        folder = tmp_path / str(number)
        folder.mkdir()
        completed, recorded = start_built_hook(Source(folder), folder, shell, ())
        assert recorded == {}
        assert completed.returncode != 0
        assert "python3" in completed.stderr, (shell, completed.stderr)


# Variables sh would expand in the lines it joins to a `set`, each set to an option that stops sh running commands.
OPTION_VARIABLES = {"ErrorActionPreference": "-n", "global": "-n", "LASTEXITCODE": "-n"}


def test_the_plugins_hook_in_sh_reads_no_inherited_variable_as_options(source: Source, tmp_path: Path) -> None:
    # `set -n` would let sh read the rest without running it and exit 0, letting every call through unguarded.
    for number, shell in enumerate(hook_shells()):
        for pythons, expected in ((("python3",), {"python3": GUARD_ARGUMENTS}), ((), {})):
            folder = tmp_path / f"{number}-{len(pythons)}"
            folder.mkdir()
            completed, recorded = start_built_hook(
                Source(folder), folder, shell, pythons, status=3, variables=OPTION_VARIABLES
            )
            assert recorded == expected, (shell, completed.stderr)
            assert completed.returncode == 3 if pythons else completed.returncode != 0, (shell, completed.stderr)


def warning_passes(source: Source, tmp_path: Path, name: str) -> None:
    # A PowerShell that took a native program's stderr for a failure would block every call the guard allows.
    completed, recorded = start_built_hook(
        source,
        tmp_path,
        powershell(name),
        ("python",),
        batch=platform_support.WINDOWS,
        variables={"SHIM_WARNING": "the guard warns"},
    )
    assert (completed.returncode, recorded) == (0, {"python": GUARD_ARGUMENTS}), completed.stderr
    assert "the guard warns" in completed.stderr


def status_passes(source: Source, tmp_path: Path, name: str, status: int) -> None:
    # Windows names Python python, and the guard's own status is the hook's.
    completed, recorded = start_built_hook(
        source, tmp_path, powershell(name), ("python", "python3"), status, batch=platform_support.WINDOWS
    )
    assert (completed.returncode, recorded) == (status, {"python": GUARD_ARGUMENTS}), completed.stderr


def missing_python_blocks(source: Source, tmp_path: Path, name: str) -> None:
    # A PowerShell that went on past the missing command would exit with no status of Python's, 0, and the hook would
    # let every call through unguarded.
    completed, recorded = start_built_hook(
        source, tmp_path, powershell(name), ("python3",), batch=platform_support.WINDOWS
    )
    assert recorded == {}
    assert completed.returncode != 0


def test_the_plugins_hook_under_pwsh_passes_a_guard_that_warns_on_stderr(source: Source, tmp_path: Path) -> None:
    warning_passes(source, tmp_path, "pwsh")


@pytest.mark.skipif(sys.platform != "win32", reason=WINDOWS_POWERSHELL)
def test_the_plugins_hook_under_windows_powershell_passes_a_guard_that_warns_on_stderr(
    source: Source, tmp_path: Path
) -> None:
    warning_passes(source, tmp_path, "powershell")


@pytest.mark.parametrize("status", [0, 3])
def test_the_plugins_hook_starts_python_under_pwsh_and_exits_with_its_status(
    source: Source, tmp_path: Path, status: int
) -> None:
    status_passes(source, tmp_path, "pwsh", status)


@pytest.mark.skipif(sys.platform != "win32", reason=WINDOWS_POWERSHELL)
@pytest.mark.parametrize("status", [0, 3])
def test_the_plugins_hook_starts_python_under_windows_powershell_and_exits_with_its_status(
    source: Source, tmp_path: Path, status: int
) -> None:
    status_passes(source, tmp_path, "powershell", status)


def test_the_plugins_hook_under_pwsh_with_no_python_fails_rather_than_passing(source: Source, tmp_path: Path) -> None:
    missing_python_blocks(source, tmp_path, "pwsh")


@pytest.mark.skipif(sys.platform != "win32", reason=WINDOWS_POWERSHELL)
def test_the_plugins_hook_under_windows_powershell_with_no_python_fails_rather_than_passing(
    source: Source, tmp_path: Path
) -> None:
    missing_python_blocks(source, tmp_path, "powershell")


@pytest.mark.parametrize("name", [".claudeRC", ".claude-plugin", ".claude_Notes", ".CLAUDE9"])
def test_a_command_naming_a_folder_that_only_starts_like_the_claude_folder_is_carried(
    source: Source, name: str
) -> None:
    hook = GUARD_HOOK.replace("os.path.expanduser('~/.claude/skills/core/scripts/guard.py')", f"'{name}/guard.py'")
    source.agent("guarded", extra=hook)
    source.skill("beta", agent_deps=["guarded"])
    hooks = json.loads(by_name(assembled(source))["fixture-skills"].files[skill_menu.PLUGIN_HOOKS])
    assert f"'{name}/guard.py'" in hooks["hooks"]["PreToolUse"][0]["hooks"][0]["command"]


def test_the_manifest_is_the_marketplace_entry_with_the_name_and_version_and_no_source(source: Source) -> None:
    source.skill("alpha")
    written = by_name(assembled(source, "1.2.3"))["fixture-skills"].files[skill_menu.PLUGIN_MANIFEST]
    # The archive's checksum is pinned in the marketplace, so the manifest's bytes are its format: two-space indents
    # in the entry's order, escaped past ASCII, and a newline.
    assert written == (
        b'{\n  "name": "fixture-skills",\n  "version": "1.2.3",\n  "description": "The fixture-skills plugin."\n}\n'
    )
    manifest = json.loads(written)
    assert manifest == {"name": "fixture-skills", "version": "1.2.3", "description": "The fixture-skills plugin."}
    default = json.loads(by_name(assembled(source))["fixture-skills"].files[skill_menu.PLUGIN_MANIFEST])
    assert default["version"] == "0.0.0-dev"


def test_the_plugins_name_and_version_win_over_an_entry_that_sets_them(source: Source) -> None:
    source.skill("alpha")
    catalogue = plugin_build.load_catalogue(source.root)
    catalogue["fixture-skills"] = {**catalogue["fixture-skills"], "name": "other", "version": "9.9.9"}
    assembly = plugin_build.assemble(plugin_build.load_source(source.root), catalogue, "1.2.3")
    manifest = json.loads(by_name(assembly)["fixture-skills"].files[skill_menu.PLUGIN_MANIFEST])
    assert manifest == {"name": "fixture-skills", "version": "1.2.3", "description": "The fixture-skills plugin."}


def test_a_manifest_value_no_json_file_can_hold_is_the_plugins_build_refusal(source: Source) -> None:
    # json_reader reads an escaped lone surrogate in the marketplace, which no UTF-8 file can hold.
    source.skill("alpha")
    catalogue = plugin_build.load_catalogue(source.root)
    catalogue["fixture-skills"] = {**catalogue["fixture-skills"], "description": "\ud800"}
    with pytest.raises(plugin_build.BuildError) as raised:
        plugin_build.assemble(plugin_build.load_source(source.root), catalogue, "1.2.3")
    assert str(raised.value) == (
        "plugin fixture-skills: .claude-plugin/plugin.json cannot be written: the value holds a lone surrogate "
        "U+D800, which UTF-8 cannot encode"
    )


def test_a_hook_value_no_json_file_can_hold_is_the_plugins_build_refusal(source: Source) -> None:
    # A double-quoted frontmatter value reads JSON's escapes through json_reader, which refuses a lone surrogate's, so
    # the agent is refused at its read, before the hooks file it would go into is written.
    source.agent("guarded", extra=GUARD_HOOK.replace('matcher: "Read|Bash"', 'matcher: "Read\\ud800"'))
    source.skill("beta", agent_deps=["guarded"])
    with pytest.raises(plugin_build.BuildError) as raised:
        assembled(source)
    assert (
        str(raised.value)
        == "agent guarded: hooks: matcher: a double-quoted value uses an escape this reader does not support"
    )


@pytest.mark.parametrize(
    ("listed", "problem"),
    [
        ((), "the marketplace lists no plugin, but the source makes fixture-skills"),
        (("fixture-skills", "other"), "lists fixture-skills, other, but the source makes fixture-skills"),
        (("a, b", "other"), 'lists "a, b", other, but the source makes fixture-skills'),
    ],
)
def test_the_marketplace_must_name_exactly_the_plugins_the_source_makes(
    source: Source, listed: tuple[str, ...], problem: str
) -> None:
    source.skill("alpha")
    source.market(*listed)
    with pytest.raises(plugin_build.BuildError, match=problem):
        assembled(source)


@pytest.mark.parametrize(
    "document", ['{"plugins": [{"name": "a"}, {"name": "a"}]}', '{"plugins": [{}]}', '{"plugins": {}}', "[]", "{"]
)
def test_a_marketplace_that_lists_no_plugin_once_by_name_is_refused(source: Source, document: str) -> None:
    (source.root / ".claude-plugin" / "marketplace.json").write_text(document, encoding="utf-8")
    with pytest.raises(plugin_build.BuildError, match=r"marketplace.json (must list|cannot be read)"):
        plugin_build.load_catalogue(source.root)


def test_a_source_tree_holding_a_plugin_manifest_is_refused(source: Source) -> None:
    (source.root / ".claude-plugin" / "plugin.json").write_text("{}", encoding="utf-8")
    with pytest.raises(plugin_build.BuildError, match="a source tree is never a plugin itself"):
        plugin_build.load_catalogue(source.root)


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="a symbolic link needs a privilege there, and only work on this repository runs this",
)
def test_a_plugin_manifest_that_is_a_link_to_nothing_is_no_manifest(source: Source) -> None:
    # Nothing can be read through a link to nothing, so the source tree holds no manifest of its own.
    (source.root / ".claude-plugin" / "plugin.json").symlink_to(source.root / "nowhere.json")
    assert plugin_build.load_catalogue(source.root)


def test_a_plugin_manifest_it_cannot_examine_is_refused_never_taken_for_none(source: Source) -> None:
    manifest = source.root / ".claude-plugin" / "plugin.json"
    with stat_denied(manifest), pytest.raises(plugin_build.BuildError) as raised:
        plugin_build.load_catalogue(source.root)
    assert (
        str(raised.value)
        == f"{manifest} cannot be examined: [Errno {errno.EACCES}] Access is denied: {str(manifest)!r}"
    )


def test_a_source_the_deployer_refuses_is_a_build_error(source: Source) -> None:
    source.skill("alpha", skill_deps=["missing"])
    with pytest.raises(plugin_build.BuildError, match="missing"):
        assembled(source)


def test_a_source_the_deployer_cannot_read_is_one_line_naming_it_without_the_deployer_s_debug_hint(
    source: Source,
) -> None:
    # A source folder that cannot be listed is the deployer's OSError refusal, which ends with its --debug hint.
    with stat_denied(source.root, stat=False), pytest.raises(plugin_build.BuildError) as raised:
        plugin_build.load_source(source.root)
    message = str(raised.value)
    assert "Could not read the source's folder" in message
    assert len(message.splitlines()) == 1
    assert "--debug" not in message


def test_an_archive_depends_on_its_files_alone_and_holds_each_with_a_fixed_time_and_mode() -> None:
    first = plugin_build.archive_bytes({"b/two.txt": b"2", "a/one.md": b"1"})
    second = plugin_build.archive_bytes({"a/one.md": b"1", "b/two.txt": b"2"})
    assert first == second
    with zipfile.ZipFile(io.BytesIO(first)) as archive:
        entries = archive.infolist()
        assert [entry.filename for entry in entries] == ["a/one.md", "b/two.txt"]
        assert {(entry.date_time, entry.external_attr >> 16, entry.compress_type) for entry in entries} == {
            ((1980, 1, 1, 0, 0, 0), 0o100644, zipfile.ZIP_STORED)
        }
        assert archive.read("b/two.txt") == b"2"


@pytest.mark.parametrize("inside", [".", "skills/alpha"])
def test_an_output_inside_the_source_tree_is_refused(source: Source, inside: str) -> None:
    source.skill("alpha")
    with pytest.raises(plugin_build.BuildError, match="inside the source tree"):
        plugin_build.output_directory(source.root / inside, source.root)


@pytest.mark.parametrize("inside", [".", "skills/alpha"])
def test_an_output_spelled_so_a_file_system_merges_it_with_the_source_tree_is_refused(
    source: Source, inside: str
) -> None:
    # The long s, U+017F, which APFS opens as `s`, for the source tree's `S`: there it is the source tree itself.
    source.skill("alpha")
    spelled = source.root.parent / source.root.name.replace("Source", "\N{LATIN SMALL LETTER LONG S}ource") / inside
    with pytest.raises(plugin_build.BuildError, match="inside the source tree"):
        plugin_build.output_directory(spelled, source.root)


def test_an_output_inside_a_skills_directory_is_refused(source: Source) -> None:
    target = SKILLS_ROOT / "never-written"
    with pytest.raises(plugin_build.BuildError, match="inside the skills directory"):
        plugin_build.output_directory(target, source.root)
    assert not target.exists()


def test_an_output_that_is_a_file_or_holds_files_is_refused_and_an_absent_one_is_made(tmp_path: Path) -> None:
    source_root = tmp_path / "source"
    (tmp_path / "full").mkdir()
    (tmp_path / "full" / "kept.txt").write_text("kept", encoding="utf-8", newline="\n")
    (tmp_path / "file").write_text("kept", encoding="utf-8", newline="\n")
    for name in ("full", "file"):
        with pytest.raises(plugin_build.BuildError, match="is not an empty directory"):
            plugin_build.output_directory(tmp_path / name, source_root)
    assert (tmp_path / "full" / "kept.txt").read_text(encoding="utf-8") == "kept"
    made = plugin_build.output_directory(tmp_path / "new folder" / "plugins", source_root)
    assert made.is_dir()


def test_an_output_finder_opened_counts_as_empty_and_one_holding_another_file_of_that_name_does_not(
    tmp_path: Path,
) -> None:
    opened = tmp_path / "opened"
    opened.mkdir()
    store = opened / ".DS_Store"
    store.write_bytes(b"\x00\x00\x00\x01Bud1" + b"\x00" * 16)
    assert plugin_build.output_directory(opened, tmp_path / "source") == opened.resolve()
    assert store.is_file()
    store.write_bytes(b"notes")
    with pytest.raises(plugin_build.BuildError, match="is not an empty directory"):
        plugin_build.output_directory(opened, tmp_path / "source")


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="a symbolic link needs a privilege there, and only work on this repository runs this",
)
@pytest.mark.parametrize("below", ["", "plugins", "missing/../link/plugins"])
def test_an_output_that_is_or_lies_below_a_link_to_nothing_is_refused_and_its_target_never_made(
    tmp_path: Path, below: str
) -> None:
    link = tmp_path / "link"
    link.symlink_to(tmp_path / "nowhere", target_is_directory=True)
    # The last case reaches the link through a `..` after a missing part, which resolving takes by name alone.
    requested = (tmp_path / below if below.startswith("missing") else link / below) if below else link
    with pytest.raises(plugin_build.BuildError) as raised:
        plugin_build.output_directory(requested, tmp_path / "source")
    assert (
        str(raised.value) == f"--output {requested} goes through {link}, a link to nothing; remove it or name another"
    )
    assert not os.path.lexists(tmp_path / "nowhere")
    assert not os.path.lexists(tmp_path / "missing")


@pytest.mark.parametrize("stat", [True, False])
def test_an_output_it_cannot_examine_or_list_is_refused_never_taken_for_an_empty_one(
    tmp_path: Path, stat: bool
) -> None:
    target = (tmp_path / "out").resolve()
    target.mkdir()
    with stat_denied(target, stat=stat), pytest.raises(plugin_build.BuildError) as raised:
        plugin_build.output_directory(target, tmp_path / "source")
    assert str(raised.value).startswith(
        f"--output {target} cannot be examined: [Errno {errno.EACCES}] Access is denied"
    )


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="a symbolic link needs a privilege there, and only work on this repository runs this",
)
def test_an_output_that_is_a_symbolic_link_loop_is_refused_naming_it(tmp_path: Path) -> None:
    loop = tmp_path / "loop"
    loop.symlink_to(loop)
    with pytest.raises(plugin_build.BuildError) as raised:
        plugin_build.output_directory(loop, tmp_path / "source")
    assert str(raised.value).startswith(f"--output {loop} cannot be examined: [Errno {errno.ELOOP}] ")


def run(arguments: list[str]) -> tuple[int, list[str]]:
    output = io.StringIO()
    with redirect_stdout(output):
        code = plugin_build.main(arguments)
    return code, output.getvalue().splitlines()


def test_main_writes_each_plugin_tree_and_reports_what_it_carries_and_left_out(source: Source, tmp_path: Path) -> None:
    source.skill("alpha", body="Run {{PYTHON}} it.\n", required_vars=["PYTHON"])
    source.skill("beta", required_vars=["SOURCE_ROOT"])
    output = tmp_path / "out put"
    code, lines = run(["--source", str(source.root), "--output", str(output)])
    assert code == 0
    tree = output.resolve() / "fixture-skills"
    assert lines == [
        f'OUTPUT "{output.resolve()}"',
        f'PLUGIN fixture-skills "{tree}"',
        "SKILL fixture-skills alpha",
        'LEFT_OUT beta "beta takes {{SOURCE_ROOT}}, which a plugin has no value for"',
    ]
    assert (tree / "skills" / "alpha" / "SKILL.md").read_bytes().endswith(b"Run python it.\n")
    assert sorted(path.relative_to(tree).as_posix() for path in tree.rglob("*") if path.is_file()) == [
        ".claude-plugin/plugin.json",
        "skills/alpha/SKILL.md",
    ]


def test_main_writes_reproducible_archives_with_their_digests(source: Source, tmp_path: Path) -> None:
    source.skill("alpha")
    code, lines = run(["--source", str(source.root), "--output", str(tmp_path / "out"), "--archive"])
    assert code == 0
    archive = (tmp_path / "out").resolve() / "fixture-skills.zip"
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    assert lines[1] == f'ARCHIVE fixture-skills "{archive}" {digest}'
    with zipfile.ZipFile(archive) as opened:
        assert opened.namelist() == [".claude-plugin/plugin.json", "skills/alpha/SKILL.md"]
    assert archive.read_bytes() == plugin_build.archive_bytes(by_name(assembled(source))["fixture-skills"].files)


def test_main_reports_a_failure_on_one_line_and_writes_nothing(source: Source, tmp_path: Path) -> None:
    source.skill("alpha", body="Run {{PYTHON}}\nagain.\n")
    code, lines = run(["--source", str(source.root), "--output", str(tmp_path / "out")])
    assert code == 1
    assert len(lines) == 1
    assert lines[0].startswith("FAILED plugin fixture-skills keeps template tokens:")
    assert not (tmp_path / "out").exists()


def test_an_agent_without_hooks_and_a_body_mentioning_hooks_is_kept_byte_for_byte() -> None:
    text = "---\nname: plain\ntools: Read\n---\n\nhooks: are not frontmatter here.\n"
    assert plugin_agents.plugin_agent(text) == (text, {})


def test_an_agents_hooks_with_two_events_and_a_plain_command_keep_their_order_and_values() -> None:
    text = (
        "---\nname: two\nhooks:\n  PreToolUse:\n    - matcher: Read\n      hooks:\n        - type: command\n"
        "          command: echo one\n  Stop:\n    - hooks:\n        - type: command\n          command: 'echo two'\n"
        "model: inherit\n---\n\nBody.\n"
    )
    definition, hooks = plugin_agents.plugin_agent(text)
    assert definition == "---\nname: two\nmodel: inherit\n---\n\nBody.\n"
    assert hooks == {
        "PreToolUse": [{"matcher": "Read", "hooks": [{"type": "command", "command": "echo one"}]}],
        "Stop": [{"hooks": [{"type": "command", "command": "echo two"}]}],
    }


def test_an_agents_hooks_are_read_where_yaml_ends_a_line_and_each_kept_line_keeps_its_break() -> None:
    text = (
        "---\r\nname: two\r\nhooks:\n  Stop:\r\n    - hooks:\n        - type: command\r\n          command: echo two\n"
        "model: inherit\n---\r\n\rBody.\r"
    )
    definition, hooks = plugin_agents.plugin_agent(text)
    assert definition == "---\r\nname: two\r\nmodel: inherit\n---\r\n\rBody.\r"
    assert hooks == {"Stop": [{"hooks": [{"type": "command", "command": "echo two"}]}]}


def test_an_agent_whose_frontmatter_line_a_lone_cr_ends_is_refused() -> None:
    with pytest.raises(frontmatter.FrontmatterError) as raised:
        plugin_agents.plugin_agent("---\nname: two\rhooks:\n  Stop: []\n---\nBody.\n")
    assert str(raised.value) == (
        "frontmatter line 2 ends with a carriage return alone, which Codex does not read as a line break; end the line "
        "with LF or CRLF"
    )


@pytest.mark.parametrize(
    ("event", "item"),
    [
        ("  PreToolUse:", "    \u00a0- matcher: Bash"),
        ("  \u00a0PreToolUse:", "    - matcher: Bash"),
        ("  PreToolUse:", "   \u2003- matcher: Bash"),
        ("  PreToolUse:", "    \t- matcher: Bash"),
    ],
)
def test_an_agents_hooks_line_indented_with_anything_but_spaces_is_refused(event: str, item: str) -> None:
    # YAML indents with spaces alone: a no-break space or another Unicode space is text to it, and a tab is no
    # indentation, so the line is neither the sequence item nor the key it reads as once stripped.
    text = (
        f"---\nname: probe\ndescription: probe\nhooks:\n{event}\n{item}\n      hooks:\n        - type: command\n"
        "          command: echo hi\n---\n\nBody.\n"
    )
    with pytest.raises(plugin_agents.AgentError) as raised:
        plugin_agents.plugin_agent(text)
    assert str(raised.value).startswith("hooks: a line is indented with a character other than a space:"), raised


@pytest.mark.parametrize("letter", ["\u212a", "\u017f", "\u0131", "\u0130", "\u00e9"])
def test_a_command_naming_the_claude_folder_before_a_letter_outside_ascii_is_refused(letter: str) -> None:
    # Only an ASCII letter, digit, `_`, or `-` makes another folder's name of `.claude`, as written: under
    # IGNORECASE the Kelvin sign, the long s, and the dotless and dotted i would match the class too, and pass where
    # an \u00e9 fails.
    text = (
        "---\nname: probe\nhooks:\n  PreToolUse:\n    - matcher: Bash\n      hooks:\n        - type: command\n"
        f"          command: cat ~/.claude{letter}/settings.json\n---\n\nBody.\n"
    )
    with pytest.raises(plugin_agents.AgentError) as raised:
        plugin_agents.plugin_agent(text)
    assert "the home's Claude folder" in str(raised.value)


def test_an_agents_hook_value_keeps_a_trailing_no_break_space_as_yaml_does() -> None:
    # YAML strips only spaces and tabs after a plain scalar, so a no-break space at its end is the value's own.
    text = (
        "---\nname: probe\nhooks:\n  PreToolUse:\n    - matcher: Bash\u00a0\n      hooks:\n        - type: command\n"
        "          command: echo hi\t\n---\n\nBody.\n"
    )
    _, hooks = plugin_agents.plugin_agent(text)
    assert hooks == {"PreToolUse": [{"matcher": "Bash\u00a0", "hooks": [{"type": "command", "command": "echo hi"}]}]}


def test_an_agents_hook_value_continued_on_a_line_ending_in_a_no_break_space_keeps_it_as_yaml_does() -> None:
    # A plain scalar's continuation line is folded in after its spaces and tabs are stripped, YAML's blanks alone, so
    # a no-break space at its end stays the value's own, as it does on the key's own line.
    text = (
        "---\nname: probe\nhooks:\n  PreToolUse:\n    - matcher: Bash\n      hooks:\n        - type: command\n"
        "          command: echo\n            hi\u00a0\t\n---\n\nBody.\n"
    )
    _, hooks = plugin_agents.plugin_agent(text)
    assert hooks == {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "echo hi\u00a0"}]}]}


@pytest.mark.parametrize("key", ["hooks :", "hooks\t:", "hooks  \t:"])
def test_an_agents_hooks_key_written_with_blanks_before_its_colon_is_read_from_the_line_the_frontmatter_reader_reads(
    key: str,
) -> None:
    # The frontmatter reader takes the key with blanks or tabs before its colon, so the hooks move from that line,
    # never a body line that starts with `hooks:`, and never a bare StopIteration.
    text = (
        f"---\nname: a\ndescription: d\n{key}\n  Stop:\n    - hooks:\n        - type: command\n"
        "          command: echo two\nmodel: inherit\n---\n\nhooks: are not frontmatter here.\n"
    )
    definition, hooks = plugin_agents.plugin_agent(text)
    assert definition == "---\nname: a\ndescription: d\nmodel: inherit\n---\n\nhooks: are not frontmatter here.\n"
    assert hooks == {"Stop": [{"hooks": [{"type": "command", "command": "echo two"}]}]}


@pytest.mark.parametrize(
    "key", ["hooks : none", "hooks :\t# a comment", "hooks:", "hooks : none\n  Stop:\n    - matcher: Read"]
)
def test_an_agents_hooks_key_with_an_inline_value_or_no_block_below_it_is_refused_by_name(key: str) -> None:
    text = f"---\nname: a\n{key}\nmodel: inherit\n---\n\nBody.\n"
    with pytest.raises(plugin_agents.AgentError) as raised:
        plugin_agents.plugin_agent(text)
    assert str(raised.value) == "hooks: not a block mapping of event names"


@pytest.mark.parametrize("second", ["hooks:", "hooks :"])
def test_an_agents_hooks_key_written_twice_is_refused_rather_than_one_block_left_behind(second: str) -> None:
    block = "\n  Stop:\n    - hooks:\n        - type: command\n          command: echo two\n"
    text = f"---\nname: a\nhooks:{block}{second}{block}---\n\nBody.\n"
    with pytest.raises(plugin_agents.AgentError) as raised:
        plugin_agents.plugin_agent(text)
    assert str(raised.value) == "hooks: written more than once, so no one block of event names can be moved"


def test_frontmatter_closed_after_a_crlf_takes_the_frontmatter_words_and_a_lone_cr_in_the_body_breaks_a_line() -> None:
    content = b'---\r\nname: x\r\ndescription: Sweeps {{REPOS_ROOT}}.\r\n---\r\n\rRun "{{REPOS_ROOT}}".\r'
    assert plugin_build.render("skills/x/SKILL.md", content, ["REPOS_ROOT"]) == (
        b'---\r\nname: x\r\ndescription: Sweeps your repositories root.\r\n---\r\n\rRun "${user_config.repos_root}".\r'
    )


def test_frontmatter_a_lone_cr_breaks_is_refused_rather_than_given_the_body_s_words() -> None:
    content = b'---\rname: x\rdescription: Sweeps {{REPOS_ROOT}}.\r---\r\rRun "{{REPOS_ROOT}}".\r'
    with pytest.raises(plugin_build.BuildError) as raised:
        plugin_build.render("skills/x/guide.md", content, ["REPOS_ROOT"])
    assert str(raised.value) == (
        "skills/x/guide.md cannot be read alike by every runtime: frontmatter line 1 ends with a carriage return "
        "alone, which Codex does not read as a line break; end the line with LF or CRLF"
    )


def test_a_leftover_token_is_reported_on_the_line_an_editor_shows_it_on() -> None:
    files = {"skills/x/SKILL.md": b"one\rtwo\r\nkeeps {{X}}\r"}
    assert plugin_build.leftover_tokens(files) == ["skills/x/SKILL.md:3:keeps {{X}}"]


def test_the_sources_readme_is_each_plugins_readme_and_a_source_without_one_gives_none(source: Source) -> None:
    source.skill("alpha")
    source.skill("solo", opt_in=True)
    assert plugin_build.load_readme(source.root) is None
    assert all("README.md" not in plugin.files for plugin in assembled(source).plugins)
    (source.root / ".claude-plugin" / "README.md").write_bytes(b"# Fixture\n")
    readme = plugin_build.load_readme(source.root)
    assert readme == b"# Fixture\n"
    catalogue = plugin_build.load_catalogue(source.root)
    plugins = plugin_build.assemble(plugin_build.load_source(source.root), catalogue, readme=readme).plugins
    assert [plugin.files["README.md"] for plugin in plugins] == [b"# Fixture\n", b"# Fixture\n"]


@pytest.mark.parametrize("place", ["folder", "unexamined"])
def test_a_readme_that_is_a_folder_or_cannot_be_examined_fails_the_build_never_builds_without_it(
    source: Source, tmp_path: Path, place: str
) -> None:
    source.skill("alpha")
    readme = source.root / ".claude-plugin" / "README.md"
    if place == "folder":
        readme.mkdir()
    else:
        readme.write_bytes(b"# Fixture\n")
    with stat_denied(readme) if place == "unexamined" else contextlib.nullcontext():
        code, lines = run(["--source", str(source.root), "--output", str(tmp_path / "out")])
    assert (code, len(lines)) == (1, 1)
    assert lines[0].startswith(f"FAILED {readme} cannot be read: ")
    assert ("Access is denied" if place == "unexamined" else "not a file") in lines[0]
    assert not (tmp_path / "out").exists()


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="a symbolic link needs a privilege there, and only work on this repository runs this",
)
@pytest.mark.parametrize(
    "place", ["README.md", "marketplace.json", "README.md to nothing", "folder", "folder holding a manifest"]
)
def test_a_link_at_the_plugin_folder_its_readme_or_its_marketplace_fails_the_build_never_read_through(
    source: Source, tmp_path: Path, place: str
) -> None:
    # A link a branch commits there would put a file from outside the checkout into every plugin built from it.
    source.skill("alpha")
    folder = source.root / ".claude-plugin"
    (folder / "README.md").write_bytes(b"# Fixture\n")
    outside = tmp_path / "outside"
    outside.mkdir()
    if place.startswith("folder"):
        linked = folder
        if place.endswith("manifest"):
            # Judged before the manifest's presence, which would follow the link to it.
            (folder / "plugin.json").write_text("{}", encoding="utf-8")
        folder.rename(outside / "plugin-folder")
        folder.symlink_to(outside / "plugin-folder", target_is_directory=True)
    else:
        linked = folder / place.split(" ")[0]
        (outside / linked.name).write_bytes(linked.read_bytes().replace(b"Fixture", b"Outside marker"))
        linked.unlink()
        linked.symlink_to(outside / ("nowhere" if place.endswith("nothing") else linked.name))
    code, lines = run(["--source", str(source.root), "--output", str(tmp_path / "out")])
    assert (code, lines) == (1, [f"FAILED {linked} is a link, which the build never reads through"])
    assert not (tmp_path / "out").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no FIFO")
def test_a_marketplace_that_is_a_fifo_is_refused_never_opened(source: Source) -> None:
    source.skill("alpha")
    marketplace = source.root / ".claude-plugin" / "marketplace.json"
    content = marketplace.read_bytes()
    marketplace.unlink()
    os.mkfifo(marketplace)  # type: ignore[attr-defined, unused-ignore]  # POSIX only: Windows has no os.mkfifo

    # A writer feeds the FIFO to whatever opens it, so a build that read it would read the marketplace and pass, not
    # block; the reader opened after the build lets the writer finish when the build never opened it.
    def feed() -> None:
        with contextlib.suppress(OSError):
            descriptor = os.open(marketplace, os.O_WRONLY)
            try:
                os.write(descriptor, content)
            finally:
                os.close(descriptor)

    writer = threading.Thread(target=feed, daemon=True)
    writer.start()
    try:
        with pytest.raises(plugin_build.BuildError) as raised:
            plugin_build.load_catalogue(source.root)
    finally:
        flags = os.O_RDONLY | os.O_NONBLOCK  # type: ignore[attr-defined, unused-ignore]  # POSIX only, as os.mkfifo
        reader = os.open(marketplace, flags)
        writer.join()
        os.close(reader)
    assert str(raised.value) == f"{marketplace} cannot be read: [Errno {errno.EINVAL}] not a file: {str(marketplace)!r}"


@pytest.mark.parametrize("place", ["folder", "missing", "unexamined"])
def test_a_marketplace_that_is_a_folder_missing_or_cannot_be_examined_is_refused_by_name(
    source: Source, place: str
) -> None:
    marketplace = source.root / ".claude-plugin" / "marketplace.json"
    if place != "unexamined":
        marketplace.unlink()
    if place == "folder":
        marketplace.mkdir()
    expected = {
        "folder": f"[Errno {errno.EISDIR}] not a file: {str(marketplace)!r}",
        "missing": "it is missing",
        "unexamined": f"[Errno {errno.EACCES}] Access is denied: {str(marketplace)!r}",
    }[place]
    with (
        stat_denied(marketplace) if place == "unexamined" else contextlib.nullcontext(),
        pytest.raises(plugin_build.BuildError) as raised,
    ):
        plugin_build.load_catalogue(source.root)
    assert str(raised.value) == f"{marketplace} cannot be read: {expected}"


def test_audit_skill_locates_each_skill_a_built_plugin_carries_and_measures_its_hooks(
    source: Source, tmp_path: Path
) -> None:
    source.skill("core", selectable=False, required_vars=["PYTHON"])
    source.skill("alpha", body="Start a `guard` subagent.\n", skill_deps=["core"], agent_deps=["guard"])
    source.skill("solo", opt_in=True, skill_deps=["core"])
    source.agent("guard", GUARD_HOOK)
    output = tmp_path / "out put"
    assert run(["--source", str(source.root), "--output", str(output)])[0] == 0
    home = tmp_path / "home"
    alpha = skill_inventory.locate("fixture-skills:alpha", home, None, output)
    assert alpha[-2:] == ["SCOPE plugin", f"PLUGIN fixture-skills {(output / 'fixture-skills').resolve().as_posix()}"]
    core = skill_inventory.locate("fixture-skills-solo:core", home, None, output)
    assert core[-1] == f"PLUGIN fixture-skills-solo {(output / 'fixture-skills-solo').resolve().as_posix()}"
    scanned = skill_inventory.scan([Path(alpha[1].split(" ", 1)[1]).parent])
    assert [line for line in scanned if line.startswith(("AGENT ", "PLUGIN_HOOK"))] == [
        f"AGENT fixture-skills:guard {(output / 'fixture-skills' / 'agents' / 'guard.md').resolve().as_posix()}",
        "PLUGIN_HOOK PreToolUse Read|Bash python timeout=30 on_failure=block",
    ]


def test_audit_skill_names_the_plugins_this_checkout_makes_for_each_skill_as_the_build_plans_them() -> None:
    # audit-skill reads the menu without the deployer's loader, so its reading is held to the build's on every skill.
    source = plugin_build.load_source(plugin_build.REPOSITORY_ROOT)
    closures, left_out = skill_menu.plugin_plan(source)
    for name in sorted(source.skills):
        lines = [
            line
            for line in skill_inventory.plugin_lines(plugin_build.REPOSITORY_ROOT / "skills" / name)
            if line.startswith(("CARRIED_BY", "LEFT_OUT"))
        ]
        carried = [f"CARRIED_BY {plugin}" for plugin, closure in closures.items() if name in closure]
        reasons = [
            f"LEFT_OUT {item} {reason}"
            for item, reason in left_out.items()
            if name in skill_menu.expand(source, [], skill_menu.members(source, item))
        ]
        assert lines == (carried or reasons), name


def test_a_default_output_is_made_in_the_temporary_directory_private_folder_judged(tmp_path: Path) -> None:
    # The build writes the plugins it archives there, so another account that could swap the folder would choose
    # what ships.
    with recording_temporary_folders() as calls:
        made = plugin_build.output_directory(None, tmp_path / "source")
    made.rmdir()
    assert judged_folder_calls(calls, "coding-agent-skills-plugins-") == [True]
