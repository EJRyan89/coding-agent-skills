from __future__ import annotations

import contextlib
import errno
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import apple_double
import file_lock
import file_presence
import process_identity
from bash_agreement import assert_value_quoted, rendered_fragments
from harness import (
    REPOSITORY_ROOT,
    TAKES_THE_LOCK,
    DeployerTestCase,
    assert_refusal,
    failing_lock_metadata_write,
    forward,
    lock_entries,
    lock_file_released,
    make_directory_link,
    probe_returning,
    remove_directory_link,
    tree_state,
)
from markdown_sections import find_fences
from suite_names import is_suite_name
from test_presence_reads import stat_failing_at

from deployer import fsops, hashing, lock, platform_support, render
from deployer.errors import DeployError, SourceRefusal
from deployer.paths import Paths

# The first line of the refusal while another deployment holds the lock, with or without the PID its record names.
RUNNING = "ERROR: Another deployment is running"


class RenderedExecutableTests(DeployerTestCase):
    def test_update_channel_renders_the_configured_channel_or_its_default_and_executes_with_spaces(self) -> None:
        # update-coding-agent-skills passes the channel to its script as a quoted argument, as this fixture does.
        line = "printf '%s\\n' \"update channel {{UPDATE_CHANNEL}}\""
        self.make_source_json()
        directory = self.make_skill("alpha", f"Channel fixture\n\n```bash\n{line}\n```", ["UPDATE_CHANNEL"])
        self.write(directory / "run.sh", f"#!/usr/bin/env bash\n{line}\n")
        bash = platform_support.find_bash()
        if bash is None:
            self.fail("Git Bash is a validation prerequisite")
        for saved, channel in (
            ("", "release"),
            ("UPDATE_CHANNEL=main\n", "main"),
            ("UPDATE_CHANNEL=release\n", "release"),
        ):
            with self.subTest(saved=saved):
                self.make_config(extra=saved)
                self.deploy_ok("--all")
                expected = "update channel " + channel
                self.assertIn(f'"{expected}"', self.skill_text("alpha"))
                assert_value_quoted(rendered_fragments(self.skills_dir / "alpha"), expected)
                result = platform_support.run_tool([bash, forward(self.skills_dir / "alpha" / "run.sh")])
                self.assertEqual(0, result.returncode, result.output)
                self.assertEqual(expected, result.output.strip())

    def test_repo_cleanup_additions_render_as_configured_or_empty_and_execute_with_spaces(self) -> None:
        # repo-cleanup joins each list to its option, so the argument is never empty: Windows PowerShell 5.1 drops an
        # empty argument, which would let --regenerable take --protected as its value.
        program = (
            '{{PYTHON}} -c "import sys; print(sys.argv[1:])" '
            '--regenerable="{{REPO_CLEANUP_REGENERABLE}}" --regenerable-files="{{REPO_CLEANUP_REGENERABLE_FILES}}" '
            '--protected="{{REPO_CLEANUP_PROTECTED}}" "target"'
        )
        self.make_source_json()
        variables = ["PYTHON", "REPO_CLEANUP_REGENERABLE", "REPO_CLEANUP_REGENERABLE_FILES", "REPO_CLEANUP_PROTECTED"]
        directory = self.make_skill(
            "alpha", f"Additions fixture\n\n```bash\n{program}\n```\n\n```powershell\n{program}\n```", variables
        )
        self.write(directory / "run.sh", f"#!/usr/bin/env bash\n{program}\n")
        self.write(directory / "run.ps1", f"{program}\n")
        bash = platform_support.find_bash()
        pwsh = platform_support.find_pwsh(os.environ.get("PATH", ""))
        if bash is None or pwsh is None:
            self.fail("Bash and PowerShell 7 are validation prerequisites")
        # Codex falls back to Windows PowerShell, which docs/installation.md says is enough, so the skill runs there.
        windows_powershell = platform_support.find_executable("powershell") if platform_support.WINDOWS else None
        if platform_support.WINDOWS and windows_powershell is None:
            self.fail("Windows PowerShell ships with Windows")
        script = self.skills_dir / "alpha" / "run.ps1"
        options = ["-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)]

        def windows_run() -> str | None:
            if windows_powershell is None:
                return None
            ran = platform_support.run_tool([windows_powershell, *options])
            self.assertEqual(0, ran.returncode, ran.output)
            return ran.output.strip()

        # Unset, all render empty, which the script reads as no additions.
        self.make_config()
        self.deploy_ok("--all")
        self.assertIn('--regenerable="" --regenerable-files="" --protected=""', self.skill_text("alpha"))
        empty = str(["--regenerable=", "--regenerable-files=", "--protected=", "target"])
        from_bash = platform_support.run_tool([bash, forward(self.skills_dir / "alpha" / "run.sh")])
        from_pwsh = platform_support.run_tool([pwsh, *options])
        self.assertEqual((0, 0), (from_bash.returncode, from_pwsh.returncode), from_bash.output + from_pwsh.output)
        self.assertEqual(empty, from_bash.output.strip())
        self.assertEqual(empty, from_pwsh.output.strip())
        if windows_powershell is not None:
            self.assertEqual(empty, windows_run())
        regenerable = ".venv .tox=tox.ini,setup.cfg build/*.csproj"
        files = "coverage.xml .DS_Store test-results_1.trx *.csproj.user build?.log"
        protected = "hotfix/ support/v-1.2_x"
        self.make_config(
            extra=f"REPO_CLEANUP_REGENERABLE={regenerable}\nREPO_CLEANUP_REGENERABLE_FILES={files}\n"
            f"REPO_CLEANUP_PROTECTED={protected}\n"
        )
        self.deploy_ok("--all")
        assert_value_quoted(rendered_fragments(self.skills_dir / "alpha"), regenerable)
        assert_value_quoted(rendered_fragments(self.skills_dir / "alpha"), files)
        assert_value_quoted(rendered_fragments(self.skills_dir / "alpha"), protected)
        from_bash = platform_support.run_tool([bash, forward(self.skills_dir / "alpha" / "run.sh")])
        from_pwsh = platform_support.run_tool([pwsh, *options])
        self.assertEqual((0, 0), (from_bash.returncode, from_pwsh.returncode), from_bash.output + from_pwsh.output)
        # Each assertion names the spaced values themselves, which is how validation reads a run as covering them.
        self.assertEqual(
            str([f"--regenerable={regenerable}", f"--regenerable-files={files}", f"--protected={protected}", "target"]),
            from_bash.output.strip(),
        )
        self.assertEqual(
            str([f"--regenerable={regenerable}", f"--regenerable-files={files}", f"--protected={protected}", "target"]),
            from_pwsh.output.strip(),
        )
        if windows_powershell is not None:
            self.assertEqual(
                str(
                    [
                        f"--regenerable={regenerable}",
                        f"--regenerable-files={files}",
                        f"--protected={protected}",
                        "target",
                    ]
                ),
                windows_run(),
            )

    def test_rendered_bash_validates_and_executes_with_spaces(self) -> None:
        self.make_source_json()
        directory = self.make_skill(
            "alpha", "Rendered script fixture\n\n```bash\nprintf '%s\\n' \"{{REPOS_ROOT}}\"\n```", ["REPOS_ROOT"]
        )
        self.write(directory / "run.sh", "#!/usr/bin/env bash\nprintf '%s\\n' \"{{REPOS_ROOT}}\"\n")
        repos = self.root / "Repos With Spaces"
        self.make_config(repos_root=repos)
        self.deploy_ok("--all")
        assert_value_quoted(rendered_fragments(self.skills_dir / "alpha"), forward(repos))
        bash = platform_support.find_bash()
        if bash is None:
            self.fail("Git Bash is a validation prerequisite")
        result = platform_support.run_tool([bash, forward(self.skills_dir / "alpha" / "run.sh")])
        self.assertEqual(0, result.returncode, result.output)
        self.assertEqual(forward(repos), result.output.strip())

    def test_every_name_for_bash_and_python_renders_in_its_language_and_executes_with_spaces(self) -> None:
        shells = ("zsh", "ksh", "dash", "console")
        pythons = ("py", "python3")
        shell_line = "printf '%s\\n' \"{{REPOS_ROOT}}\""
        python_line = 'print("{{REPOS_ROOT}}")'
        fences = [f"```{label}\n{shell_line}\n```" for label in shells]
        fences += [f"```{label}\n{python_line}\n```" for label in pythons]
        self.make_source_json()
        self.make_skill("alpha", "Fence names fixture\n\n" + "\n\n".join(fences), ["REPOS_ROOT"])
        repos = self.root / "Repos With Spaces"
        self.make_config(repos_root=repos)
        self.deploy_ok("--all")
        lines = self.skill_text("alpha").split("\n")
        bodies = {fence.language: lines[fence.opener + 1] for fence in find_fences(lines)}
        self.assertEqual([*shells, *pythons], list(bodies))
        assert_value_quoted(rendered_fragments(self.skills_dir / "alpha"), forward(repos))
        bash = platform_support.find_bash()
        if bash is None:
            self.fail("Git Bash is a validation prerequisite")
        for label in shells:
            with self.subTest(label=label):
                result = platform_support.run_tool([bash, "-c", bodies[label]])
                self.assertEqual(0, result.returncode, result.output)
                self.assertEqual(forward(repos), result.output.strip())
        for label in pythons:
            with self.subTest(label=label):
                result = platform_support.run_tool([sys.executable, "-c", bodies[label]])
                self.assertEqual(0, result.returncode, result.output)
                self.assertEqual(forward(repos), result.output.strip())

    def test_staged_names_that_differ_only_in_case_are_refused_before_anything_is_deployed(self) -> None:
        # A source on a case-sensitive volume can hold both; staging them on a folding one would meet the first.
        self.make_source_json()
        self.make_skill("alpha", "Alpha")
        self.make_config()
        real = render.render

        def colliding(*arguments: Any, **options: Any) -> render.Staged:
            staged = real(*arguments, **options)
            staged.skills["alpha"].update({"scripts/Notes.txt": b"one\n", "scripts/notes.txt": b"two\n"})
            return staged

        written: list[Path] = []
        real_write = fsops.write_file

        def recorded(path: Path, content: bytes) -> None:
            written.append(path)
            real_write(path, content)

        real_refuse = render.refuse_folded_paths
        asked: list[Path] = []

        def refuse(staged: render.Staged, staging_root: Path) -> None:
            asked.append(staging_root)
            real_refuse(staged, staging_root)

        with (
            mock.patch.object(render, "render", colliding),
            mock.patch.object(render, "refuse_folded_paths", refuse),
            mock.patch("path_keys.folds_case", return_value=True),
            mock.patch.object(fsops, "write_file", recorded),
        ):
            result = self.deploy_fails(
                "--all", pattern=r"alpha/scripts/Notes\.txt and alpha/scripts/notes\.txt name one file"
            )
        self.assertIn("no two names differ only in letter case, then rerun.", result.output)
        # Refused before staging or the journal's first write, on a file system that folds case and one that does not.
        self.assertEqual([], written)
        paths = Paths(self.source, self.home)
        # Asked of the folder staging writes in, whose file system decides whether the two names are one.
        self.assertEqual([paths.staging_root], asked)
        self.assertFalse(os.path.lexists(paths.staging_root))
        self.assertFalse((self.skills_dir / "alpha").exists())

    def test_a_token_in_a_cmd_fence_is_refused_before_anything_is_deployed(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", 'Cmd fixture\n\n```cmd\necho "{{REPOS_ROOT}}"\n```', ["REPOS_ROOT"])
        self.make_config()
        self.deploy_fails("--all", pattern=r"knows no escaping for a cmd fence")
        self.assertFalse((self.skills_dir / "alpha").exists())

    def test_the_interpreter_renders_as_the_platform_names_it_and_executes_with_spaces(self) -> None:
        # The command word renders unquoted, as Python's command on this platform, beside a quoted spaced value.
        program = '{{PYTHON}} -c "import sys; print(sys.argv[1])" "{{REPOS_ROOT}}"'
        self.make_source_json()
        directory = self.make_skill(
            "alpha",
            f"Interpreter fixture\n\n```bash\n{program}\n```\n\n```powershell\n{program}\n```",
            ["PYTHON", "REPOS_ROOT"],
        )
        self.write(directory / "run.sh", f"#!/usr/bin/env bash\n{program}\n")
        self.write(directory / "run.ps1", f"{program}\n")
        repos = self.root / "Repos With Spaces"
        self.make_config(repos_root=repos)
        self.deploy_ok("--all")
        python = platform_support.PYTHON
        rendered = f'{python} -c "import sys; print(sys.argv[1])" "{forward(repos)}"'
        self.assertIn(f"```bash\n{rendered}\n```\n\n```powershell\n{rendered}\n```", self.skill_text("alpha"))
        assert_value_quoted(rendered_fragments(self.skills_dir / "alpha"), forward(repos))
        bash = platform_support.find_bash()
        pwsh = platform_support.find_pwsh(os.environ.get("PATH", ""))
        if bash is None or pwsh is None:
            self.fail("Bash and PowerShell 7 are validation prerequisites")
        from_bash = platform_support.run_tool([bash, forward(self.skills_dir / "alpha" / "run.sh")])
        from_pwsh = platform_support.run_tool(
            [pwsh, "-NoLogo", "-NoProfile", "-NonInteractive", "-File", str(self.skills_dir / "alpha" / "run.ps1")]
        )
        self.assertEqual((0, 0), (from_bash.returncode, from_pwsh.returncode), from_bash.output + from_pwsh.output)
        self.assertEqual(forward(repos), from_bash.output.strip())
        self.assertEqual(forward(repos), from_pwsh.output.strip())

    def test_a_platform_python_outside_its_fixed_set_is_refused_before_rendering(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "```bash\n{{PYTHON}} -V\n```", ["PYTHON"])
        self.make_config()
        for name in ("pythonw", "python3.11", "py", ""):
            with self.subTest(name=name), mock.patch.object(platform_support, "PYTHON", name):
                self.deploy_fails(
                    "--all",
                    pattern=re.escape(f"ERROR: PYTHON (the Python command) is {name!r}, not one of python, python3"),
                )
        self.assertFalse((self.skills_dir / "alpha").exists())

    def test_source_root_renders_the_deploying_clone_and_executes_with_spaces(self) -> None:
        self.make_source_json()
        directory = self.make_skill(
            "alpha", "Source fixture\n\n```bash\nprintf '%s\\n' \"{{SOURCE_ROOT}}\"\n```", ["SOURCE_ROOT"]
        )
        self.write(directory / "run.sh", "#!/usr/bin/env bash\nprintf '%s\\n' \"{{SOURCE_ROOT}}\"\n")
        self.make_config()
        clone = self.snapshot_source("Clone With Spaces (dev)")
        self.deploy_from(clone, "--all")
        self.assertIn(f'"{forward(clone)}"', self.skill_text("alpha"))
        assert_value_quoted(rendered_fragments(self.skills_dir / "alpha"), forward(clone))
        bash = platform_support.find_bash()
        if bash is None:
            self.fail("Git Bash is a validation prerequisite")
        result = platform_support.run_tool([bash, forward(self.skills_dir / "alpha" / "run.sh")])
        self.assertEqual(0, result.returncode, result.output)
        self.assertEqual(forward(clone), result.output.strip())

    def test_skill_directory_commands_run_as_claude_substitutes_them_and_as_the_adapter_states_with_spaces(
        self,
    ) -> None:
        self.home = self.root / "Home With Spaces (dev)"
        for directory in (self.skills_dir, self.home / ".claude" / "deployer" / "config"):
            directory.mkdir(parents=True)
        self.make_source_json()
        directory = self.make_skill(
            "alpha", 'Directory fixture\n\n```bash\npython -B "${CLAUDE_SKILL_DIR}/scripts/where.py" "a b"\n```'
        )
        self.write(
            directory / "scripts" / "where.py",
            "import sys\nfrom pathlib import Path\n\nprint(Path(__file__).resolve().parents[1].name, sys.argv[1])\n",
        )
        self.make_config()
        self.deploy_ok("--all")
        skill = self.skill_text("alpha")
        self.assertEqual((directory / "SKILL.md").read_text(encoding="utf-8"), skill, "deployed without rendering")
        adapter = (self.agents_dir / "alpha" / "SKILL.md").read_text(encoding="utf-8")
        stated = re.search(r"`\$\{CLAUDE_SKILL_DIR\}` stands for `([^`]+)`", adapter)
        if stated is None:
            self.fail(adapter)
        self.assertEqual(forward(self.skills_dir / "alpha"), stated.group(1))
        fence = re.search(r"```bash\n(.*?)\n```", skill, re.DOTALL)
        if fence is None:
            self.fail(skill)
        command = fence.group(1)
        bash = platform_support.find_bash()
        if bash is None:
            self.fail("Git Bash is a validation prerequisite")
        # Claude Code substitutes the native absolute path; Codex and Copilot use the one the adapter states.
        for value in (str(self.skills_dir / "alpha"), stated.group(1)):
            with self.subTest(value=value):
                assert_value_quoted([command.replace("${CLAUDE_SKILL_DIR}", value)], value)
                result = platform_support.run_tool([bash, "-c", command.replace("${CLAUDE_SKILL_DIR}", value)])
                self.assertEqual(0, result.returncode, result.output)
                self.assertEqual("alpha a b", result.output.strip())

    def test_bundled_skill_directory_paths_resolve_in_the_deployed_layout(self) -> None:
        source_id = json.loads((REPOSITORY_ROOT / "source.json").read_text(encoding="utf-8"))["id"]
        self.make_config(source_id)
        self.deploy_from(self.repository_source(), "--all", "--include", "dotnet")
        referenced = 0
        for document in sorted(self.skills_dir.glob("*/**/*.md")):
            skill = document.relative_to(self.skills_dir).parts[0]
            # A backslash ends a path too: allowed-tools patterns are JSON-quoted, so their quotes are escaped.
            for match in re.finditer(r"\$\{CLAUDE_SKILL_DIR\}/([^\"`\s\\]+)", document.read_text(encoding="utf-8")):
                referenced += 1
                path = match.group(1)
                with self.subTest(document=document.relative_to(self.skills_dir).as_posix(), path=path):
                    # A grant names each script, ending at its closing quote, never a folder a * continues, which
                    # would also match a `..` path to any deployed skill's scripts.
                    self.assertNotIn("*", path)
                    self.assertTrue((self.skills_dir / skill / path).resolve().exists())
        self.assertGreater(referenced, 20, "the bundled skills name their scripts through ${CLAUDE_SKILL_DIR}")
        for adapter in sorted(self.agents_dir.glob("*/SKILL.md")):
            with self.subTest(adapter=adapter.parent.name):
                self.assertIn(
                    f"`${{CLAUDE_SKILL_DIR}}` stands for `{forward(self.skills_dir / adapter.parent.name)}`",
                    adapter.read_text(encoding="utf-8"),
                )

    def test_bundled_templates_render_and_pass_real_executable_checks(self) -> None:
        source_id = json.loads((REPOSITORY_ROOT / "source.json").read_text(encoding="utf-8"))["id"]
        self.make_config(source_id)
        repository = self.repository_source()
        self.deploy_from(repository, "--all", "--include", "dotnet")
        # Every skill deploys each of its files but its regression suites, which stay in the source tree.
        left_out = 0
        for metadata in file_presence.matching(REPOSITORY_ROOT / "deploy-meta", "*.json"):
            with self.subTest(skill=metadata.stem):
                files = sorted(hashing.read_tree(REPOSITORY_ROOT / "skills" / metadata.stem))
                shipped = [relative for relative in files if not is_suite_name(PurePosixPath(relative).name)]
                left_out += len(files) - len(shipped)
                self.assertEqual(shipped, sorted(hashing.read_tree(self.skills_dir / metadata.stem)))
        self.assertGreater(left_out, 0, "the shipped skills hold suites, so the check above compares something")
        for relative in (
            "audit-ai-config/scripts/audit_ai_config.py",
            "dotnet-format/scripts/dotnet_format_targets.py",
            "repo-cleanup/scripts/repo_cleanup.py",
            "ejryan89-code-review-core/references/generic-reviewer.md",
            "ejryan89-code-review-core/scripts/review_guard.py",
            "ejryan89-skill-core/scripts/console.py",
            "ejryan89-skill-core/scripts/frontmatter.py",
            "ejryan89-skill-core/scripts/github_client.py",
            "ejryan89-skill-core/scripts/skill_roots.py",
            "update-coding-agent-skills/scripts/update.sh",
        ):
            with self.subTest(relative=relative):
                self.assertEqual(
                    (REPOSITORY_ROOT / "skills" / relative).read_bytes(),
                    (self.skills_dir / relative).read_bytes(),
                )
        # audit-skill imports the reader from ejryan89-skill-core and ships no copy of its own.
        self.assertFalse((self.skills_dir / "audit-skill" / "scripts" / "frontmatter.py").exists())
        # Every skill that runs gh imports ejryan89-skill-core's client; none ships a gh runner of its own.
        for script in sorted(self.skills_dir.glob("*/scripts/*.py")):
            if script.parent.parent.name != "ejryan89-skill-core":
                with self.subTest(script=script.name):
                    self.assertNotRegex(script.read_text(encoding="utf-8"), r'\[\s*"gh"')
        for name in ("audit-skill", "audit-ai-config", "repo-cleanup", "update-coding-agent-skills"):
            with self.subTest(skill=name):
                self.assertNotIn("{{", self.skill_text(name))
        self.assertIn(f'"{forward(repository)}"', self.skill_text("update-coding-agent-skills"))
        self.assertTrue((self.skills_dir / "runtime-compatibility.md").is_file())
        # The code-review bundle pulls in ejryan89-code-review-core, which ships the reviewer subagent, with its hook
        # naming Python as this platform does and every other byte as written.
        source = (REPOSITORY_ROOT / "agents" / "code-review-reviewer.md").read_bytes()
        python = platform_support.PYTHON.encode()
        self.assertEqual(
            source.replace(b"{{PYTHON}}", python), (self.claude_agents_dir / "code-review-reviewer.md").read_bytes()
        )
        self.assertIn(b"{{PYTHON}} -I -B -c", source)
        self.assertEqual(["code-review-reviewer.md"], sorted(self.owned("agents", source_id)))
        self.assertIn(
            f"read and apply `{forward(self.home)}/.claude/skills/runtime-compatibility.md`",
            (self.agents_dir / "review-prs" / "SKILL.md").read_text(encoding="utf-8"),
        )
        self.assertNotIn("runtime-compatibility", self.skill_text("review-prs"), "Claude runs skip the shared read")
        owned = self.owned("skills", source_id)
        self.assertEqual(
            sorted(path.stem for path in file_presence.matching(REPOSITORY_ROOT / "deploy-meta", "*.json")),
            sorted(owned),
        )
        # ejryan89-skill-core is a hidden dependency: installed beside its dependents, with no adapter for any runtime.
        self.assertFalse((self.agents_dir / "ejryan89-skill-core").exists())
        # Every entry point finds ejryan89-skill-core where the deployer put it, and prints under a legacy code page.
        entry_points = sorted(
            path.relative_to(REPOSITORY_ROOT / "skills")
            for path in file_presence.matching(REPOSITORY_ROOT / "skills", "*/scripts/*.py")
            if not is_suite_name(path.name)
            and re.search(r'^if __name__ == "__main__":', path.read_text(encoding="utf-8"), re.MULTILINE)
        )
        self.assertEqual(26, len(entry_points), entry_points)
        for entry_point in entry_points:
            with self.subTest(entry_point=entry_point.as_posix()):
                hook = entry_point.name == "review_guard.py"  # a hook reads its event on stdin and takes no options
                result = subprocess.run(
                    [sys.executable, "-B", str(self.skills_dir / entry_point), *([] if hook else ["--help"])],
                    input=b"{}" if hook else b"",
                    capture_output=True,
                    env={**os.environ, "PYTHONIOENCODING": "cp1252"},
                    check=False,
                )
                self.assertEqual(0, result.returncode, result.stderr.decode("utf-8", "replace"))

    def test_an_installation_without_skill_core_adds_it_on_update(self) -> None:
        # An installation from before ejryan89-skill-core has none; updating one installs it with the skills that import
        # it.
        source_id = json.loads((REPOSITORY_ROOT / "source.json").read_text(encoding="utf-8"))["id"]
        self.make_config(source_id)
        repository = self.repository_source()
        core = self.root / "ejryan89-skill-core"
        shutil.move(repository / "skills" / "ejryan89-skill-core", core)
        # What macOS writes beside each file on a FAT, exFAT, or SMB volume, which is no skill's metadata.
        (repository / "deploy-meta" / "._review-prs.json").write_bytes(apple_double.HEADER + bytes(8))
        metadata = {path: path.read_bytes() for path in file_presence.matching(repository / "deploy-meta", "*.json")}
        # The source then has no core for source.json's renamed to name, so the record leaves its old name out too.
        source_json = (repository / "source.json").read_bytes()
        document = json.loads(source_json)
        del document["renamed"]["skill-core"]
        (repository / "source.json").write_text(json.dumps(document), encoding="utf-8")
        (repository / "deploy-meta" / "ejryan89-skill-core.json").unlink()
        for path, text in metadata.items():
            document = json.loads(text)
            if "ejryan89-skill-core" in document.get("skill_deps", []):
                document["skill_deps"].remove("ejryan89-skill-core")
                path.write_text(json.dumps(document), encoding="utf-8")
        self.deploy_from(repository, "--all", "--include", "dotnet")
        self.assertFalse((self.skills_dir / "ejryan89-skill-core").exists())
        shutil.move(core, repository / "skills" / "ejryan89-skill-core")
        (repository / "source.json").write_bytes(source_json)
        for path, text in metadata.items():
            path.write_bytes(text)
        groups = self.report_groups(self.deploy_from(repository, "--all", "--dry-run").output, "DRY RUN")
        self.assertEqual(["ejryan89-skill-core"], groups.get("FRESH INSTALL"), groups)

    def test_shellcheck_failure_in_script_blocks_deployment(self) -> None:
        self.make_source_json()
        directory = self.make_skill("alpha", "ShellCheck fixture")
        self.write(directory / "run.sh", "#!/usr/bin/env bash\ncd $1 || exit\n")
        self.make_config()
        result = self.deploy_fails("--all", pattern="ShellCheck failed for rendered content: alpha/run.sh")
        self.assertIn("SC2086", result.output)
        self.assertFalse((self.skills_dir / "alpha").exists())

    def test_shellcheck_reads_no_setting_from_outside_the_source(self) -> None:
        # Each place ShellCheck reads its settings from on its own: an rc file in a folder above the rendered units,
        # one in the user's configuration folder, and SHELLCHECK_OPTS. Each turns the finding off when it is read.
        self.make_source_json()
        directory = self.make_skill("alpha", "ShellCheck fixture")
        self.write(directory / "run.sh", "#!/usr/bin/env bash\ncd $1 || exit\n")
        self.make_config()
        above = self.root / "rc-above"
        (above / "temporary").mkdir(parents=True)
        self.write(above / ".shellcheckrc", "disable=all\n")
        configuration = self.root / "rc-configuration"
        self.write(configuration / "shellcheckrc", "disable=all\n")
        cases = {
            "rc file above": (above / "temporary", {}),
            "configuration folder": (None, {"XDG_CONFIG_HOME": str(configuration)}),
            "SHELLCHECK_OPTS": (None, {"SHELLCHECK_OPTS": "--exclude=SC2086"}),
        }
        for case, (temporary, environment) in cases.items():
            with (
                self.subTest(case=case),
                mock.patch.object(tempfile, "tempdir", str(temporary) if temporary else tempfile.tempdir),
                mock.patch.dict(os.environ, environment),
            ):
                result = self.deploy_fails("--all", pattern="ShellCheck failed for rendered content: alpha/run.sh")
                self.assertIn("SC2086", result.output)

    def test_shellcheck_failure_in_markdown_block_names_the_block(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Markdown ShellCheck fixture\n\n```bash\ncd $1 || exit\n```")
        self.make_config()
        result = self.deploy_fails("--all", pattern="ShellCheck failed for rendered Bash block: alpha/SKILL.md block 1")
        self.assertNotRegex(result.output, r"ShellCheck failed.*(blocks|deploy-render)")
        self.assertFalse((self.skills_dir / "alpha").exists())

    def test_a_bash_fence_only_a_line_feed_reading_finds_is_checked(self) -> None:
        # CommonMark closes the fence at the lone CR, but a reader ending lines at LF alone reads the next line as code,
        # so that reading's blocks reach Bash and ShellCheck like any other; here Bash refuses the backticks the CR
        # leaves open.
        self.make_source_json()
        self.make_skill("alpha", "Fixture\n\n```bash\necho hi\r```\necho done\n```")
        self.make_config()
        self.deploy_fails("--all", pattern="Rendered Bash block syntax validation failed: alpha/SKILL.md block 2")
        self.assertFalse((self.skills_dir / "alpha").exists())

    def test_a_crlf_bash_fence_deploys(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Fixture\r\n\r\n```bash\r\necho ok\r\n```\r")
        self.make_config()
        self.deploy_ok("--all")
        self.assertIn(b"```bash\r\necho ok\r\n```", (self.skills_dir / "alpha" / "SKILL.md").read_bytes())

    def test_shell_fence_is_validated_like_a_bash_fence(self) -> None:
        self.make_source_json()
        self.make_skill(
            "alpha",
            "Shell fence fixture\n\n```shell\nprintf '%s\\n' \"{{REPOS_ROOT}}\"\n```",
            ["REPOS_ROOT"],
        )
        tricky = self.root / "re.pos (test) v1"
        self.make_config(repos_root=tricky)
        checked: list[tuple[str, str]] = []
        real = platform_support.run_tool

        def record(
            arguments: list[str], environment: dict[str, str] | None = None, *, cwd: Path | None = None
        ) -> platform_support.ToolResult:
            tool = Path(arguments[0]).stem.casefold()
            checked.extend(
                (tool, (cwd or Path()).joinpath(argument).read_text(encoding="utf-8"))
                for argument in arguments[1:]
                if argument.endswith(".sh") and "blocks" in argument
            )
            return real(arguments, environment, cwd=cwd)

        with mock.patch("deployer.platform_support.run_tool", side_effect=record):
            self.deploy_ok("--all")
        rendered = f"printf '%s\\n' \"{forward(tricky)}\"\n"
        self.assertEqual(["bash", "shellcheck"], sorted(tool for tool, text in checked if text.endswith(rendered)))

    def test_shellcheck_failure_in_shell_fence_names_the_block(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Shell fence fixture\n\n```shell\ncd {{REPOS_ROOT}}/$1 || exit\n```", ["REPOS_ROOT"])
        self.make_config()
        self.deploy_fails("--all", pattern="ShellCheck failed for rendered Bash block: alpha/SKILL.md block 1")
        self.assertFalse((self.skills_dir / "alpha").exists())

    def assert_bash_named_the_file(self, output: str) -> None:
        """Hold that the real Bash's syntax error named the file by the path the deployer passed it, which is how the
        deployer tells the source's error from Bash's own failure: on Windows, Git Bash keeps the drive-letter argument
        as given in its messages, never another form of it, or the refusal would name Bash's failure instead."""
        self.assertRegex(output, r"\n[^\n]*(run\.sh|\d+\.sh): line \d+: syntax error[^\n]*\n")
        self.assertIn(f"\n{render.RENDERED_CHECK_REMEDY}\n", output)
        self.assertNotIn(f"{platform_support.BASH_NAME} failed checking", output)

    def test_bash_syntax_error_in_shell_fence_blocks_deployment(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Shell fence fixture\n\n```shell\nif then\n```")
        self.make_config()
        result = self.deploy_fails(
            "--all", pattern="Rendered Bash block syntax validation failed: alpha/SKILL.md block 1"
        )
        self.assert_bash_named_the_file(result.output)

    def test_bash_syntax_error_blocks_deployment(self) -> None:
        self.make_source_json()
        directory = self.make_skill("alpha", "Syntax fixture")
        self.write(directory / "run.sh", "#!/usr/bin/env bash\nif then\n")
        self.make_config()
        result = self.deploy_fails("--all", pattern="Rendered Bash syntax validation failed: alpha/run.sh")
        self.assert_bash_named_the_file(result.output)

    def test_powershell_syntax_error_names_the_rendered_file_it_came_from(self) -> None:
        self.make_source_json()
        directory = self.make_skill("alpha", "PowerShell fixture")
        self.write(directory / "scripts" / "fine.ps1", "Write-Output 'fine'\n")
        self.write(directory / "scripts" / "broken.ps1", "function Broken {\n    Write-Output 'unclosed'\n")
        self.make_config()
        result = self.deploy_fails("--all", pattern="Rendered PowerShell syntax validation failed")
        lines = result.output.splitlines()
        failure = lines.index("ERROR: Rendered PowerShell syntax validation failed: alpha/scripts/broken.ps1")
        self.assertRegex(lines[failure + 1], r"\S", result.output)
        self.assertNotIn("fine.ps1", result.output)
        self.assertFalse((self.skills_dir / "alpha").exists())
        self.assertFalse(self.manifest_file.exists())

    def test_a_powershell_syntax_error_is_the_source_s_whatever_encoding_pwsh_writes_the_workspace_s_path_in(
        self,
    ) -> None:
        # pwsh writes in the console's encoding, the OEM code page on Windows and the locale's elsewhere, which need
        # not be the UTF-8 the deployer reads, so the parse names a file by what no encoding changes, never its path.
        powershell = platform_support.find_powershell()
        self.assertIsNotNone(powershell, "validation requires PowerShell")
        assert powershell is not None  # for the type checker, after the check above
        with (
            tempfile.TemporaryDirectory(prefix="render-é-", dir=self.root) as temporary,
            mock.patch.dict(os.environ, {"LC_ALL": "en_US.ISO8859-1"}),
            self.assertRaises(SourceRefusal) as raised,
        ):
            render._parse_powershell({"s/run.ps1": b"function Broken {\n"}, Path(temporary), powershell)
        self.assertEqual("ERROR: Rendered PowerShell syntax validation failed: s/run.ps1", raised.exception.lines[0])
        self.assertRegex(raised.exception.lines[1], r"\S")
        self.assertEqual(render.RENDERED_CHECK_REMEDY, raised.exception.lines[-1])

    def test_uppercase_powershell_syntax_error_blocks_deployment(self) -> None:
        self.make_source_json()
        directory = self.make_skill("alpha", "PowerShell fixture")
        self.write(directory / "scripts" / "broken.PS1", "function Broken {\n")
        self.make_config()
        self.deploy_fails("--all", pattern=r"Rendered PowerShell syntax validation failed: alpha/scripts/broken\.PS1")
        self.assertFalse((self.skills_dir / "alpha").exists())
        self.assertFalse(self.manifest_file.exists())

    def test_a_console_session_s_commands_are_checked_as_bash_and_its_output_is_not(self) -> None:
        # The output's apostrophe opens a quote Bash would never close, so only a reading of the session's commands,
        # as audit-skill reads them, deploys it; a command a `> ` continuation prompt carries on is joined to it.
        session = "```console\n$ echo hi\nit's done\n$ printf '%s\\n' \\\n> first\nfirst\n```"
        self.make_source_json()
        self.make_skill("alpha", f"Session fixture\n\n{session}")
        self.make_config()
        checked: list[str] = []
        real = platform_support.run_tool

        def record(
            arguments: list[str], environment: dict[str, str] | None = None, *, cwd: Path | None = None
        ) -> platform_support.ToolResult:
            checked.extend(
                (cwd or Path()).joinpath(argument).read_text(encoding="utf-8")
                for argument in arguments[1:]
                if argument.endswith(".sh") and "blocks" in argument
            )
            return real(arguments, environment, cwd=cwd)

        with mock.patch("deployer.platform_support.run_tool", side_effect=record):
            self.deploy_ok("--all")
        self.assertTrue(checked)
        self.assertTrue(all(text.endswith("\necho hi\nprintf '%s\\n' \\\nfirst\n") for text in checked), checked)

    def test_a_console_session_s_command_bash_finishes_on_unprompted_lines_deploys(self) -> None:
        # A here-document's body, a quoted string's next line, and a command after a pipe carry no prompt, and each
        # is part of the command Bash has not finished, never output read apart from it.
        sessions = [
            "```console\n$ cat <<EOF > notes.txt\nhello\nEOF\n```",
            '```console\n$ git commit -m "one\ntwo"\n[main 1a2b3c4] one\n```',
            "```console\n$ cat <<-EOF\n\thello\n\tEOF\n```",
            "```console\n$ git log --oneline |\n  head -n 1\n1a2b3c4 one\n```",
        ]
        self.make_source_json()
        self.make_skill("alpha", "Session fixture\n\n" + "\n\n".join(sessions))
        self.make_config()
        self.deploy_ok("--all")

    def test_a_console_session_s_command_bash_refuses_blocks_deployment(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Session fixture\n\n```console\n$ if then\nbash: syntax error\n```")
        self.make_config()
        self.deploy_fails("--all", pattern="Rendered Bash block syntax validation failed: alpha/SKILL.md block 1")

    def test_unclosed_bash_fence_blocks_deployment(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Fence fixture\n\n```bash\necho open")
        self.make_config()
        self.deploy_fails("--all", pattern="Unclosed Bash code fence in alpha/SKILL.md")

    def test_missing_shellcheck_blocks_rendered_bash(self) -> None:
        self.make_source_json()
        self.make_skill(
            "alpha", "Missing ShellCheck fixture\n\n```bash\nprintf '%s\\n' \"{{REPOS_ROOT}}\"\n```", ["REPOS_ROOT"]
        )
        self.make_config()
        real = platform_support.find_executable
        with mock.patch(
            "deployer.platform_support.find_executable",
            side_effect=lambda name: None if name == "shellcheck" else real(name),
        ):
            result = self.deploy_fails("--all", pattern="Tools required to validate the rendered skills were not found")
        if platform_support.WINDOWS:
            self.assertIn(
                "  - ShellCheck (lints rendered Bash): winget install --id koalaman.shellcheck", result.output
            )
            self.assertIn("open a new terminal", result.output)
            self.assertIn('For Chocolatey, Scoop, or direct downloads, see "Installing the tools" in', result.output)
        else:
            installer = "brew" if sys.platform == "darwin" else "sudo apt"
            self.assertIn(f"  - ShellCheck (lints rendered Bash): {installer} install shellcheck", result.output)
            routes = "For official downloads" if sys.platform == "darwin" else "or direct downloads"
            self.assertIn(f'{routes}, see "Installing the tools" in', result.output)
        self.assertNotIn("Bash (checks", result.output)
        self.assertFalse((self.skills_dir / "alpha").exists())

    def test_every_missing_validation_tool_is_reported_at_once(self) -> None:
        self.make_source_json()
        directory = self.make_skill("alpha", "Missing tools fixture\n\n```bash\necho ok\n```")
        self.write(directory / "scripts" / "check.ps1", "Write-Output 'ok'\n")
        self.make_config()
        with (
            mock.patch("deployer.platform_support.find_bash", return_value=None),
            mock.patch("deployer.platform_support.find_executable", return_value=None),
            mock.patch("deployer.platform_support.find_powershell", return_value=None),
        ):
            result = self.deploy_fails("--all", pattern="Tools required to validate the rendered skills were not found")
        windows = (
            "  - Git Bash (checks rendered Bash syntax): winget install --id Git.Git",
            "  - ShellCheck (lints rendered Bash): winget install --id koalaman.shellcheck",
            "  - PowerShell (parses rendered .ps1 files): winget install --id Microsoft.PowerShell "
            "--installer-type wix",
        )
        linux = (
            "  - Bash (checks rendered Bash syntax): sudo apt install bash",
            "  - ShellCheck (lints rendered Bash): sudo apt install shellcheck",
            "  - PowerShell (parses rendered .ps1 files): sudo snap install powershell --classic",
        )
        macos = (
            "  - Bash (checks rendered Bash syntax): brew install bash",
            "  - ShellCheck (lints rendered Bash): brew install shellcheck",
            "  - PowerShell (parses rendered .ps1 files): the .pkg for your Mac, osx-arm64 for Apple silicon or "
            "osx-x64 for Intel, from https://github.com/PowerShell/PowerShell/releases",
        )
        for line in {"win32": windows, "darwin": macos}.get(sys.platform, linux):
            self.assertIn(line, result.output)
        self.assertFalse((self.skills_dir / "alpha").exists())

    def test_content_without_shell_scripts_needs_no_validation_tools(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Plain instructions only")
        self.make_config()
        with (
            mock.patch("deployer.platform_support.find_bash", return_value=None),
            mock.patch("deployer.platform_support.find_executable", return_value=None),
            mock.patch("deployer.platform_support.find_powershell", return_value=None),
        ):
            self.deploy_ok("--all")
        self.assertTrue((self.skills_dir / "alpha" / "SKILL.md").is_file())

    def test_values_with_parentheses_and_dots_expand(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Path is {{REPOS_ROOT}}/sub", ["REPOS_ROOT"])
        tricky = self.root / "re.pos (test)"
        self.make_config(repos_root=tricky)
        self.deploy_ok("--all")
        self.assertIn(f"{forward(tricky)}/sub", self.skill_text("alpha"))

    def test_python_files_are_expanded(self) -> None:
        self.make_source_json()
        directory = self.make_skill("alpha", "Python fixture", ["REPOS_ROOT"])
        self.write(directory / "scripts" / "tool.py", 'ROOT = "{{REPOS_ROOT}}"\n')
        self.make_config()
        self.deploy_ok("--all")
        self.assertEqual(
            f'ROOT = "{forward(self.repos)}"\n',
            (self.skills_dir / "alpha" / "scripts" / "tool.py").read_text(encoding="utf-8"),
        )

    def test_value_unsafe_for_shell_context_is_refused_before_rendering(self) -> None:
        # The derived-value allowlist refuses the quote before any context sees it; render's own escaping, which
        # would refuse it in this shell fence too, is covered in test_render_contexts.py.
        self.home = self.root / "o'home"
        for directory in ("skills", "deployer/config"):
            (self.home / ".claude" / directory).mkdir(parents=True)
        self.make_source_json()
        self.make_skill("alpha", 'Shell fixture\n\n```bash\ncd "{{HOME}}" || exit\n```', ["HOME"])
        self.make_config()
        self.deploy_fails("--all", pattern="HOME \\(the home folder\\) contains disallowed character '''")
        self.assertFalse((self.skills_dir / "alpha").exists())

    def test_only_declared_variables_are_substituted(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Home {{HOME}} but repos {{REPOS_ROOT}}", ["HOME"])
        self.make_config()
        self.deploy_fails("--all", pattern="Unexpanded tokens found")

    def test_an_unexpanded_token_after_lone_cr_line_ends_is_reported_on_its_true_line(self) -> None:
        # make_skill writes six lines of frontmatter and a blank line before the content, so the token is on line 9
        # wherever CommonMark and an editor end a line; split at LF alone, it was reported on line 7.
        self.make_source_json()
        self.make_skill("alpha", "Intro\rMore\rUse {{UNDECLARED}} here.", ["HOME"])
        self.make_config()
        result = self.deploy_fails("--all", pattern="Unexpanded tokens found")
        self.assertIn("alpha/SKILL.md:9:Use {{UNDECLARED}} here.\n", result.output)


class LockTests(DeployerTestCase):
    def write_lock(self, info: dict[str, Any]) -> Path:
        directory = self.home / ".claude" / "deployer" / ".deploy.lock.d"
        directory.mkdir(parents=True)
        self.write(directory / "token", str(info.get("token", "old-token")))
        self.write(directory / "info.json", json.dumps(info))
        return directory

    def fixture(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Alpha content")
        self.make_config()

    def test_a_held_lock_is_released_when_its_block_ends_however_it_ends_unless_retained(self) -> None:
        paths = self.paths
        with lock.acquire(paths):
            self.assertTrue(self.lock_dir.is_dir())
        self.assertFalse(self.lock_dir.exists())
        self.assertTrue(lock_file_released(paths.lock_file))
        with self.assertRaises(KeyboardInterrupt), lock.acquire(paths):
            raise KeyboardInterrupt
        self.assertFalse(self.lock_dir.exists())
        with lock.acquire(paths) as held:
            self.assertTrue(paths.lock_file.is_file())
            self.assertIsNone(file_lock.take(paths.lock_file))
            held.retain()
        self.assertTrue((self.lock_dir / "token").is_file())
        self.assertTrue((self.lock_dir / "info.json").is_file())
        # A retained lock keeps its record for the next run to judge; its file lock ends with the run.
        self.assertTrue(lock_file_released(paths.lock_file))
        self.assertFalse(file_lock.held_elsewhere(paths.lock_file))

    def test_pid_reuse_is_detected_and_stale_lock_reclaimed(self) -> None:
        self.fixture()
        self.write_lock({"pid": 4242, "token": "old-token", "start_time": 1})
        result = self.deploy_ok("--all", probe=probe_returning(True, 2))
        self.assertRegex(result.output, "Stale lock detected \\(PID 4242 was reused\\)")
        self.assertTrue((self.skills_dir / "alpha" / "SKILL.md").is_file())
        self.assertFalse((self.home / ".claude" / "deployer" / ".deploy.lock.d").exists())

    def test_dead_lock_holder_is_reclaimed(self) -> None:
        self.fixture()
        self.write_lock({"pid": 4242, "token": "old-token", "start_time": 1})
        result = self.deploy_ok("--all", probe=probe_returning(False, None))
        self.assertIn("Stale lock detected (PID 4242 not running)", result.output)

    def test_a_dry_run_beside_a_stale_lock_warns_plans_and_changes_nothing(self) -> None:
        self.fixture()
        self.write_lock({"pid": 4242, "token": "old-token", "start_time": 1})
        before = tree_state(self.home)
        result = self.deploy_ok("--all", "--dry-run", probe=probe_returning(False, None))
        self.assertIn("Stale lock detected (PID 4242 not running)", result.output)
        self.assertEqual({"FRESH INSTALL": ["alpha"]}, self.report_groups(result.output, "DRY RUN"))
        # The lock stays as it was, never reclaimed or moved aside, and nothing else in the home changes.
        self.assertEqual(before, tree_state(self.home))

    def test_matching_process_identity_blocks_contention(self) -> None:
        self.fixture()
        self.write_lock({"pid": 4242, "token": "active-token", "start_time": 7})
        self.deploy_fails(
            "--all", pattern="Another deployment is running \\(PID 4242\\)", probe=probe_returning(True, 7)
        )
        self.assertFalse((self.skills_dir / "alpha").exists())
        self.assertTrue((self.home / ".claude" / "deployer" / ".deploy.lock.d" / "info.json").is_file())

    def test_unverifiable_live_lock_fails_closed(self) -> None:
        self.fixture()
        self.write_lock({"pid": 4242, "token": "x", "start_time": None})
        self.deploy_fails("--all", pattern="process identity cannot be verified", probe=probe_returning(True, 7))
        info = self.home / ".claude" / "deployer" / ".deploy.lock.d" / "info.json"
        self.write(info, json.dumps({"pid": 4242, "token": "x", "start_time": 7}))
        self.deploy_fails("--all", pattern="start time cannot be read", probe=probe_returning(True, None))

    def test_a_holder_windows_will_not_open_keeps_the_lock_unless_its_pid_names_no_process(self) -> None:
        self.fixture()
        self.write_lock({"pid": 4242, "token": "x", "start_time": 7})
        not_enough_quota, invalid_parameter = 1816, 87
        self.deploy_fails(
            "--all",
            pattern="start time cannot be read",
            probe=lambda pid: process_identity.open_failure_status(not_enough_quota),
        )
        self.assertFalse((self.skills_dir / "alpha").exists())
        self.assertTrue((self.home / ".claude" / "deployer" / ".deploy.lock.d" / "info.json").is_file())
        result = self.deploy_ok("--all", probe=lambda pid: process_identity.open_failure_status(invalid_parameter))
        self.assertIn("Stale lock detected (PID 4242 not running)", result.output)

    def test_lock_without_metadata_or_pid_fails_closed(self) -> None:
        self.fixture()
        directory = self.home / ".claude" / "deployer" / ".deploy.lock.d"
        directory.mkdir(parents=True)
        self.deploy_fails("--all", pattern="Lock exists but has no metadata")
        self.write(directory / "info.json", json.dumps({"token": "x"}))
        self.deploy_fails("--all", pattern="Lock metadata is malformed \\(no valid PID\\)")

    def assert_record_place_refused(self, kind: str) -> None:
        """A dry run and a deployment each refuse what is at the record's place as `kind`, before any change: the
        harness compares the home byte for byte, so what is there is neither moved aside nor deleted."""
        for arguments in (("--all", "--dry-run"), ("--all",)):
            with self.subTest(arguments=arguments):
                result = self.deploy_fails(*arguments, pattern="lock's record", probe=probe_returning(False, None))
                assert_refusal(
                    result.output.splitlines(),
                    f"ERROR: The deployment lock's record {forward(self.lock_dir)} {kind}.",
                    "Move it out of the way once you know what it is, then retry.",
                    'See "The deployment lock" in docs/recovery.md.',
                )
                self.assertNotIn("Stale lock detected", result.output)
                self.assertFalse((self.skills_dir / "alpha").exists())
                self.assertEqual([self.lock_dir], lock_entries(self.paths))

    def test_a_file_at_the_lock_record_is_refused_and_kept_by_a_dry_run_and_a_deployment(self) -> None:
        # Older than the grace a record with no metadata gets, so a judgment that took it for a record would remove it.
        self.fixture()
        self.lock_dir.parent.mkdir(parents=True, exist_ok=True)
        self.lock_dir.write_text("the user's notes\n", encoding="utf-8")
        then = time.time() - lock.RECORD_GRACE_SECONDS - 540
        os.utime(self.lock_dir, (then, then))
        self.assert_record_place_refused("is not a folder")
        self.assertEqual("the user's notes\n", self.lock_dir.read_text(encoding="utf-8"))

    def test_a_link_at_the_lock_record_is_refused_and_kept_with_what_it_leads_to(self) -> None:
        # The folder it leads to reads as a stale record, so a judgment that followed the link would remove the link.
        self.fixture()
        target = self.root / "elsewhere"
        target.mkdir()
        self.write(target / "token", "old-token")
        self.write(target / "info.json", json.dumps({"pid": 4242, "token": "old-token", "start_time": 1}))
        self.lock_dir.parent.mkdir(parents=True, exist_ok=True)
        make_directory_link(self.lock_dir, target)
        self.addCleanup(remove_directory_link, self.lock_dir)
        self.assert_record_place_refused("is a link, not the folder the deployer makes")
        self.assertEqual("old-token", (target / "token").read_text(encoding="utf-8"))

    def test_a_link_at_the_lock_file_is_refused_and_kept_by_a_dry_run_and_a_deployment(self) -> None:
        # A link to a folder is the kind each platform makes without privileges; a link to a file, which the release
        # unlinked as its own lock file, is covered with the FIFOs in test_special_files.py.
        self.fixture()
        target = self.root / "elsewhere"
        target.mkdir()
        self.paths.deployer_dir.mkdir(parents=True, exist_ok=True)
        make_directory_link(self.paths.lock_file, target)
        self.addCleanup(remove_directory_link, self.paths.lock_file)
        for arguments in (("--all", "--dry-run"), ("--all",)):
            with self.subTest(arguments=arguments):
                result = self.deploy_fails(*arguments, pattern="lock's file")
                assert_refusal(
                    result.output.splitlines(),
                    f"ERROR: The deployment lock's file {forward(self.paths.lock_file)} is a link, not the regular "
                    "file the deployer makes.",
                    "Move it out of the way once you know what it is, then retry.",
                    'See "The deployment lock" in docs/recovery.md.',
                )
                self.assertTrue(platform_support.is_link_or_junction(self.paths.lock_file))
        self.assertFalse((self.skills_dir / "alpha").exists())

    def test_a_lock_pid_outside_the_platforms_range_is_malformed_and_never_probed(self) -> None:
        # Truncated to the 32 bits Windows' OpenProcess takes, 2**32 + this PID names this live process.
        self.fixture()
        maximum = process_identity.PID_MAXIMUM
        probed: list[int] = []

        def probe(pid: int) -> process_identity.ProcessStatus:
            probed.append(pid)
            return process_identity.process_status(pid)

        for pid in (2**32 + os.getpid(), maximum + 1):
            with self.subTest(pid=pid):
                directory = self.write_lock({"pid": pid, "token": "x", "start_time": 7})
                try:
                    result = self.deploy_fails("--all", pattern="Lock metadata is malformed", probe=probe)
                    self.assertIn(
                        f"ERROR: Lock metadata is malformed (no valid PID): pid must be an integer from 1 to "
                        f"{maximum}, found integer {pid}.",
                        result.output,
                    )
                    self.assertEqual([], probed)
                    self.assertFalse((self.skills_dir / "alpha").exists())
                finally:
                    # The next case writes its own lock, whatever this one found.
                    shutil.rmtree(directory)

    def test_a_token_file_that_is_not_utf_8_leaves_the_lock_in_place_without_an_error(self) -> None:
        held = lock.acquire(self.paths)
        (self.lock_dir / "token").write_bytes(b"\xff\xfe")
        held.release()
        self.assertTrue(self.lock_dir.is_dir())

    def test_failed_lock_initialization_removes_the_new_lock(self) -> None:
        self.fixture()
        with failing_lock_metadata_write():
            self.deploy_fails("--all", pattern="Failed to initialize deployment lock: synthetic metadata write failure")
        self.assertFalse((self.home / ".claude" / "deployer" / ".deploy.lock.d").exists())
        self.assertFalse((self.skills_dir / "alpha").exists())
        self.deploy_ok("--all")

    def test_a_probe_oserror_during_lock_initialization_removes_the_new_lock(self) -> None:
        self.fixture()
        probe = mock.Mock(side_effect=OSError("synthetic process probe failure"))
        result = self.deploy_fails(
            "--all", pattern="Failed to initialize deployment lock: synthetic process probe failure", probe=probe
        )
        self.assertEqual(1, result.code, result.output)
        self.assertIn(
            "ERROR: Failed to initialize deployment lock: synthetic process probe failure\nRetry the deployment.\n",
            result.output,
        )
        probe.assert_called_once_with(platform_support.current_process_id())
        self.assertFalse(self.paths.lock_dir.exists())
        self.assertFalse(self.manifest_file.exists())
        self.assertFalse((self.skills_dir / "alpha").exists())
        self.deploy_ok("--all")

    def assert_failed_write_changes_nothing(self, fails: Callable[[Path], bool], message: str) -> None:
        self.fixture()
        self.deploy_ok("--all")
        manifest = self.manifest_file.read_bytes()
        self.make_skill("alpha", "Updated alpha")
        real_write = fsops.write_file

        def failing_write(path: Path, content: bytes) -> None:
            if fails(path):
                raise OSError(message)
            real_write(path, content)

        with mock.patch("deployer.fsops.write_file", side_effect=failing_write):
            self.deploy_fails("--all", pattern=message)
        self.assertIn("Alpha content", self.skill_text("alpha"))
        self.assertEqual(manifest, self.manifest_file.read_bytes())
        self.assertEqual([], list((self.home / ".claude" / "deployer" / "staging").iterdir()))
        self.assertFalse((self.home / ".claude" / "deployer" / ".deploy.lock.d").exists())
        self.deploy_ok("--all")
        self.assertIn("Updated alpha", self.skill_text("alpha"))

    def test_a_failed_staging_write_changes_nothing(self) -> None:
        self.assert_failed_write_changes_nothing(
            lambda path: "staging" in path.parts and path.name == "SKILL.md", "synthetic staging write failure"
        )

    def test_a_failed_journal_creation_changes_nothing(self) -> None:
        self.assert_failed_write_changes_nothing(
            lambda path: path.name == "journal.jsonl", "synthetic journal creation failure"
        )

    def test_a_failed_manifest_commit_rolls_the_deployment_back(self) -> None:
        """The manifest is written last, through fsops.write_atomic; when it fails, the journal undoes the run."""
        self.fixture()
        self.deploy_ok("--all")
        manifest = self.manifest_file.read_bytes()
        self.make_skill("alpha", "Updated alpha")
        real_write = fsops.write_atomic

        def failing_write(path: Path, content: bytes) -> None:
            if path == self.manifest_file:
                raise OSError("synthetic manifest write failure")
            real_write(path, content)

        with mock.patch("deployer.fsops.write_atomic", side_effect=failing_write):
            self.deploy_fails("--all", pattern="synthetic manifest write failure")
        self.assertIn("Alpha content", self.skill_text("alpha"))
        self.assertEqual(manifest, self.manifest_file.read_bytes())
        self.assertFalse((self.home / ".claude" / "deployer" / ".deploy.lock.d").exists())
        self.deploy_ok("--all")
        self.assertIn("Updated alpha", self.skill_text("alpha"))

    def test_a_read_only_manifest_is_refused_before_the_first_change_and_by_the_dry_run(self) -> None:
        # The commit's write_atomic refuses a read-only manifest on every platform, so the run refuses it first.
        self.fixture()
        self.deploy_ok("--all")
        self.make_skill("alpha", "Updated alpha")
        manifest = self.manifest_file.read_bytes()
        self.manifest_file.chmod(stat.S_IREAD)
        self.addCleanup(self.manifest_file.chmod, stat.S_IREAD | stat.S_IWRITE)
        refusal = f"ERROR: The manifest is read-only: {re.escape(forward(self.manifest_file))}\nMake it writable"
        with mock.patch("deployer.plan.carry_out", side_effect=AssertionError("the run changed an item")):
            for arguments in (("--all",), ("--all", "--dry-run")):
                with self.subTest(arguments=arguments):
                    self.deploy_fails(*arguments, pattern=refusal)
        self.assertIn("Alpha content", self.skill_text("alpha"))
        self.assertEqual(manifest, self.manifest_file.read_bytes())
        self.manifest_file.chmod(stat.S_IREAD | stat.S_IWRITE)
        self.deploy_ok("--all")
        self.assertIn("Updated alpha", self.skill_text("alpha"))

    def denied_at(self, path: Path) -> mock._patch[mock.MagicMock | mock.AsyncMock]:
        real_remove = fsops.remove

        def remove(target: Path) -> None:
            if target == path:
                raise PermissionError(13, "Access is denied", str(path))
            real_remove(target)

        return mock.patch("deployer.fsops.remove", side_effect=remove)

    def test_a_lock_that_cannot_be_released_is_reported_and_reclaimed_next_time(self) -> None:
        self.fixture()
        lock_dir = self.home / ".claude" / "deployer" / ".deploy.lock.d"
        with self.denied_at(lock_dir):
            result = self.deploy_ok("--all")
        self.assertIn(
            f"WARNING: Could not remove the deployment lock {forward(lock_dir)}: Access is denied. "
            "The next deployment reclaims it.\n",
            result.output,
        )
        self.assertNotIn("Traceback", result.output)
        self.assertTrue((self.skills_dir / "alpha" / "SKILL.md").is_file())
        result = self.deploy_ok("--all", probe=probe_returning(False, None))
        self.assertIn("Stale lock detected", result.output)
        self.assertFalse(lock_dir.exists())

    def acquire_as(self, pid: int, probe: lock.ProcessProbe) -> lock.Lock:
        """Acquire the lock as the process `pid`, as a separate deployment would, waiting for no holder."""
        with (
            mock.patch("deployer.platform_support.current_process_id", return_value=pid),
            mock.patch("deployer.lock.LOCK_WAIT_SECONDS", 0, create=True),
        ):
            return lock.acquire(self.paths, probe)

    def test_no_deployment_takes_the_lock_while_another_reclaims_a_stale_one(self) -> None:
        """Two reclaimers must never both hold the lock: A judges a dead PID's lock stale; B's whole acquire runs just
        before A removes or moves the stale lock, and C's just after. Only A may hold the lock, so B and C are
        refused."""
        self.write_lock({"pid": 4242, "token": "stale-token", "start_time": 1})

        def probe(pid: int) -> platform_support.ProcessStatus:
            return platform_support.ProcessStatus(pid != 4242, pid)

        outcomes: dict[str, str] = {}
        holders: list[lock.Lock] = []

        def contend(name: str, pid: int) -> None:
            try:
                holders.append(self.acquire_as(pid, probe))
            except DeployError as exc:
                outcomes[name] = "refused" if exc.lines[0].startswith(RUNNING) else exc.lines[0]
            else:
                outcomes[name] = "held"

        real_move, real_remove = fsops.move, fsops.remove
        arrived = {"done": False}

        def around(real: Callable[..., None]) -> Callable[..., None]:
            def step(source: Path, *rest: Path) -> None:
                if source != self.lock_dir or arrived["done"]:
                    real(source, *rest)
                    return
                arrived["done"] = True
                contend("B", 2002)
                try:
                    real(source, *rest)
                finally:
                    contend("C", 3003)

            return step

        with (
            mock.patch("deployer.fsops.move", around(real_move)),
            mock.patch("deployer.fsops.remove", around(real_remove)),
        ):
            try:
                holders.append(self.acquire_as(1001, probe))
                outcomes["A"] = "held"
            except DeployError as exc:
                outcomes["A"] = exc.lines[0]
        try:
            self.assertTrue(arrived["done"])
            self.assertEqual({"A": "held", "B": "refused", "C": "refused"}, outcomes)
            self.assertEqual([holders[0].token], [(self.lock_dir / "token").read_text(encoding="utf-8")])
        finally:
            for held in holders:
                held.release()
        self.assertEqual([], lock_entries(self.paths))

    def older_deployer_takes_the_record(self) -> None:
        """What a deployer from before the file lock does to a stale record, holding no file lock: move it aside, make
        and initialize its own record, and delete the one aside."""
        aside = self.lock_dir.parent / ".deploy.lock.stale.2002"
        self.lock_dir.rename(aside)
        self.write_lock({"pid": 2002, "token": "older-token", "start_time": 2002})
        shutil.rmtree(aside)

    def acquire_running_after_judgment(self, between: Callable[[], None]) -> lock.Lock:
        """Acquire as PID 1001, running `between` right after the judgment of the record already there."""

        def probe(pid: int) -> platform_support.ProcessStatus:
            return platform_support.ProcessStatus(pid != 4242, pid)

        real_judge = lock._judge_left_record

        def judge_then(paths: Paths, probe: lock.ProcessProbe) -> Any:
            judged = real_judge(paths, probe)
            between()
            return judged

        with mock.patch("deployer.lock._judge_left_record", judge_then):
            return self.acquire_as(1001, probe)

    def acquire_after_judgment(self, between: Callable[[], None]) -> DeployError:
        """Acquire as acquire_running_after_judgment does, and answer the refusal; a run that holds the lock instead
        fails the test."""
        try:
            held = self.acquire_running_after_judgment(between)
        except DeployError as exc:
            return exc
        held.release()
        raise self.failureException("the run held the lock beside the record another deployer took")

    def assert_only_the_older_record_is_left(self) -> None:
        self.assertEqual("older-token", (self.lock_dir / "token").read_text(encoding="utf-8"))
        self.assertEqual([self.lock_dir], lock_entries(self.paths))

    def test_a_deployer_from_before_the_file_lock_taking_the_record_after_the_judgment_keeps_it(self) -> None:
        """An older deployer reclaims the stale record between this run's judgment and its removal: the run moves the
        older deployer's record aside, sees it is not the one judged, moves it back, and is refused."""
        self.write_lock({"pid": 4242, "token": "stale-token", "start_time": 1})
        refusal = self.acquire_after_judgment(self.older_deployer_takes_the_record)
        self.assertEqual(f"{RUNNING} (PID 2002).", refusal.lines[0])
        self.assert_only_the_older_record_is_left()

    def test_a_record_without_metadata_that_gains_it_after_the_judgment_is_kept(self) -> None:
        self.lock_dir.mkdir(parents=True)
        then = time.time() - lock.RECORD_GRACE_SECONDS - 30
        os.utime(self.lock_dir, (then, then))

        def initialized() -> None:
            self.write(self.lock_dir / "token", "older-token")
            self.write(self.lock_dir / "info.json", json.dumps({"pid": 2002, "token": "older-token"}))

        refusal = self.acquire_after_judgment(initialized)
        self.assertEqual(f"{RUNNING} (PID 2002).", refusal.lines[0])
        self.assert_only_the_older_record_is_left()

    def test_a_link_to_the_judged_record_put_in_its_place_after_the_judgment_is_moved_back_and_refused(self) -> None:
        """Read through the link, what was moved aside has the judged folder's identity, but a link is no record the
        deployer makes, so it is moved back, never removed."""
        self.lock_dir.mkdir(parents=True)
        then = time.time() - lock.RECORD_GRACE_SECONDS - 30
        os.utime(self.lock_dir, (then, then))
        elsewhere = self.lock_dir.parent / "elsewhere"

        def linked() -> None:
            self.lock_dir.rename(elsewhere)
            make_directory_link(self.lock_dir, elsewhere)

        refusal = self.acquire_after_judgment(linked)
        self.addCleanup(remove_directory_link, self.lock_dir)
        self.assertEqual([f"{RUNNING}.", "Wait for it to finish, then retry."], list(refusal.lines))
        self.assertTrue(platform_support.is_link_or_junction(self.lock_dir))
        self.assertTrue(elsewhere.is_dir())
        self.assertEqual([self.lock_dir], lock_entries(self.paths))

    def test_a_record_moved_aside_whose_metadata_does_not_read_is_moved_back_and_refused(self) -> None:
        """What was moved aside cannot be told to be the record judged stale, so it is never deleted."""
        self.write_lock({"pid": 4242, "token": "stale-token", "start_time": 1})

        def metadata_unreadable() -> None:
            (self.lock_dir / "info.json").unlink()
            (self.lock_dir / "info.json").mkdir()

        refusal = self.acquire_after_judgment(metadata_unreadable)
        self.assertEqual([f"{RUNNING}.", "Wait for it to finish, then retry."], list(refusal.lines))
        self.assertTrue((self.lock_dir / "info.json").is_dir())
        self.assertEqual("stale-token", (self.lock_dir / "token").read_text(encoding="utf-8"))
        self.assertEqual([self.lock_dir], lock_entries(self.paths))

    def test_a_stale_record_gone_before_it_is_moved_aside_leaves_the_lock_to_the_run(self) -> None:
        self.write_lock({"pid": 4242, "token": "stale-token", "start_time": 1})
        held = self.acquire_running_after_judgment(lambda: shutil.rmtree(self.lock_dir))
        try:
            self.assertEqual(held.token, (self.lock_dir / "token").read_text(encoding="utf-8"))
            self.assertEqual([], list(self.lock_dir.parent.glob(".deploy.lock.stale.*")))
        finally:
            held.release()

    def test_a_record_taken_meanwhile_that_cannot_be_moved_back_is_named_where_it_was_moved(self) -> None:
        self.write_lock({"pid": 4242, "token": "stale-token", "start_time": 1})
        real_move = fsops.move

        def back_fails(source: Path, destination: Path) -> None:
            if destination == self.lock_dir:
                raise OSError(13, "synthetic move failure")
            real_move(source, destination)

        with mock.patch("deployer.fsops.move", back_fails):
            refusal = self.acquire_after_judgment(self.older_deployer_takes_the_record)
        (aside,) = self.lock_dir.parent.glob(".deploy.lock.stale.1001-*")
        self.assertEqual(
            [
                f"ERROR: Another deployment's lock was moved to {forward(aside)} and could not be moved back to "
                f"{forward(self.lock_dir)}: synthetic move failure.",
                "Delete it once no deployment is running, then retry.",
            ],
            list(refusal.lines[:2]),
        )
        self.assertEqual("older-token", (aside / "token").read_text(encoding="utf-8"))
        self.assertFalse(self.lock_dir.exists())

    def test_a_stale_record_moved_aside_that_cannot_be_deleted_is_named_and_the_run_goes_on(self) -> None:
        self.fixture()
        self.write_lock({"pid": 4242, "token": "stale-token", "start_time": 1})
        real_remove = fsops.remove

        def aside_stays(path: Path) -> None:
            if path.name.startswith(".deploy.lock.stale."):
                raise OSError(13, "synthetic remove failure")
            real_remove(path)

        with mock.patch("deployer.fsops.remove", aside_stays):
            result = self.deploy_ok("--all", probe=probe_returning(False, None))
        (aside,) = self.lock_dir.parent.glob(".deploy.lock.stale.*")
        self.assertIn(
            f"WARNING: Could not remove the stale lock moved aside to {forward(aside)}: synthetic remove failure. "
            "Delete it once no deployment is running.\n",
            result.output,
        )
        self.assertEqual("stale-token", (aside / "token").read_text(encoding="utf-8"))
        self.assertFalse(self.lock_dir.exists())
        self.assertTrue((self.skills_dir / "alpha" / "SKILL.md").is_file())

    def test_the_next_deployment_names_a_stale_record_left_aside_under_a_token_and_leaves_it(self) -> None:
        # This deployer moves a stale record aside under the reclaiming run's token, not a PID as one from before the
        # file lock did; the next deployment names that folder too, and neither judges nor deletes it.
        self.fixture()
        self.write_lock({"pid": 4242, "token": "stale-token", "start_time": 1})
        real_remove = fsops.remove

        def aside_stays(path: Path) -> None:
            if path.name.startswith(".deploy.lock.stale."):
                raise OSError(13, "synthetic remove failure")
            real_remove(path)

        with mock.patch("deployer.fsops.remove", aside_stays):
            self.deploy_ok("--all", probe=probe_returning(False, None))
        (aside,) = self.lock_dir.parent.glob(".deploy.lock.stale.*")
        self.assertRegex(aside.name, r"^\.deploy\.lock\.stale\.\d+-\d+-[0-9a-f]+$")
        warning = (
            f"WARNING: An earlier deployment left a lock moved aside at {forward(aside)}. "
            "Delete it once no deployment is running.\n"
        )
        self.assertIn(warning, self.deploy_ok("--all", "--dry-run").output)
        self.assertIn(warning, self.deploy_ok("--all").output)
        self.assertEqual("stale-token", (aside / "token").read_text(encoding="utf-8"))
        self.assertFalse(self.lock_dir.exists())
        self.assertTrue((self.skills_dir / "alpha" / "SKILL.md").is_file())

    def test_a_run_arriving_at_any_step_of_another_s_acquire_never_holds_the_lock_beside_it(self) -> None:
        self.write_lock({"pid": 4242, "token": "stale-token", "start_time": 1})
        steps = ("make_directories", "open_lock_file", "move", "remove", "make_directory", "write_atomic")

        def probe(pid: int) -> platform_support.ProcessStatus:
            return platform_support.ProcessStatus(pid != 4242, pid)

        for arriving in steps:
            with self.subTest(step=arriving):
                if not self.lock_dir.exists():
                    self.write_lock({"pid": 4242, "token": "stale-token", "start_time": 1})
                holders: list[lock.Lock] = []
                real = getattr(fsops, arriving)
                arrived = {"done": False}

                def step(
                    *arguments: Any,
                    real: Callable[..., Any] = real,
                    arrived: dict[str, bool] = arrived,
                    holders: list[lock.Lock] = holders,
                ) -> Any:
                    if not arrived["done"]:
                        arrived["done"] = True
                        with contextlib.suppress(DeployError):
                            holders.append(self.acquire_as(2002, probe))
                    return real(*arguments)

                with mock.patch(f"deployer.fsops.{arriving}", step), contextlib.suppress(DeployError):
                    holders.append(self.acquire_as(1001, probe))
                try:
                    self.assertTrue(arrived["done"])
                    self.assertEqual(1, len(holders), [held.token for held in holders])
                    self.assertEqual(holders[0].token, (self.lock_dir / "token").read_text(encoding="utf-8"))
                finally:
                    for held in holders:
                        held.release()

    def hold_the_file_lock(self) -> None:
        """Hold the deployment's file lock as another process would, until the test ends."""
        self.paths.deployer_dir.mkdir(parents=True, exist_ok=True)
        handle = file_lock.take(self.paths.lock_file)
        assert handle is not None
        self.addCleanup(file_lock.release, handle, self.paths.lock_file)

    def test_a_held_file_lock_refuses_a_deployment_and_a_dry_run_naming_the_holder_its_record_names(self) -> None:
        self.fixture()
        self.hold_the_file_lock()
        with mock.patch("deployer.lock.LOCK_WAIT_SECONDS", 0):
            for arguments in (("--all",), ("--all", "--dry-run")):
                with self.subTest(arguments=arguments):
                    result = self.deploy_fails(*arguments, pattern="Another deployment is running")
                    self.assertIn(
                        "ERROR: Another deployment is running.\nWait for it to finish, then retry.\n", result.output
                    )
            # The record names the holder, whatever its process; the file lock alone says it is held.
            self.write_lock({"pid": 4242, "token": "held-token", "start_time": 1})
            result = self.deploy_fails(
                "--all", pattern="Another deployment is running", probe=probe_returning(False, None)
            )
            self.assertIn("ERROR: Another deployment is running (PID 4242).\n", result.output)
        self.assertTrue((self.lock_dir / "info.json").is_file())
        self.assertFalse((self.skills_dir / "alpha").exists())

    def test_a_deployment_waits_for_a_holder_that_lets_the_lock_go(self) -> None:
        self.fixture()
        self.paths.deployer_dir.mkdir(parents=True, exist_ok=True)
        handle = file_lock.take(self.paths.lock_file)
        assert handle is not None
        slept: list[float] = []

        def sleep(seconds: float) -> None:
            # The holder lets the lock go while the run waits; any later sleep is left alone.
            slept.append(seconds)
            if len(slept) == 1:
                file_lock.release(handle, self.paths.lock_file)

        with mock.patch("deployer.lock.time.sleep", sleep):
            self.deploy_ok("--all")
        self.assertEqual(lock.LOCK_POLL_SECONDS, slept[0])
        self.assertTrue((self.skills_dir / "alpha" / "SKILL.md").is_file())

    def test_a_dry_run_waits_for_a_holder_that_lets_the_lock_go(self) -> None:
        # A dry run judges the lock as the deployment does, so a holder that ends within the wait, such as another
        # dry run's moment with the lock, never refuses it.
        self.fixture()
        self.paths.deployer_dir.mkdir(parents=True, exist_ok=True)
        handle = file_lock.take(self.paths.lock_file)
        assert handle is not None
        slept: list[float] = []

        def sleep(seconds: float) -> None:
            slept.append(seconds)
            if len(slept) == 1:
                file_lock.release(handle, self.paths.lock_file)

        with mock.patch("deployer.lock.time.sleep", sleep):
            self.deploy_ok("--all", "--dry-run")
        self.assertEqual(lock.LOCK_POLL_SECONDS, slept[0])
        self.assertFalse((self.skills_dir / "alpha").exists())

    def test_a_file_system_with_no_lock_is_named_by_a_deployment_and_a_dry_run(self) -> None:
        self.fixture()
        refused = OSError(errno.ENOTSUP, "No locks available")
        with mock.patch("file_lock._lock", side_effect=refused):
            for arguments in (("--all",), ("--all", "--dry-run")):
                with self.subTest(arguments=arguments):
                    if "--dry-run" in arguments:
                        self.paths.lock_file.parent.mkdir(parents=True, exist_ok=True)
                        self.paths.lock_file.touch()
                    result = self.deploy_fails(*arguments, pattern="Could not lock")
                    self.assertIn(
                        f"ERROR: Could not lock {forward(self.paths.lock_file)}: No locks available.\n"
                        "The deployment lock needs a folder on a file system that supports file locks, which some "
                        "network and synced folders do not; keep the home on a local disk.\n"
                        'See "The deployment lock" in docs/recovery.md.\n',
                        result.output,
                    )
        self.assertFalse((self.skills_dir / "alpha").exists())
        self.paths.lock_file.unlink()
        self.assertEqual([], lock_entries(self.paths))

    def test_a_lock_refusal_that_may_come_beside_a_holder_removes_no_file(self) -> None:
        # ENOLCK, a full lock table or a lock service that does not answer, may come while another process holds the
        # file's lock, so deleting the file would let the next run lock a new one beside that holder.
        self.fixture()
        self.hold_the_file_lock()
        real_remove = fsops.remove
        removed: list[Path] = []

        def remove(path: Path) -> None:
            removed.append(path)
            real_remove(path)

        for number in (errno.ENOLCK, errno.EIO):
            with self.subTest(errno=errno.errorcode[number]):
                with (
                    mock.patch("file_lock._lock", side_effect=OSError(number, "transient")),
                    mock.patch("deployer.fsops.remove", side_effect=remove),
                ):
                    result = self.deploy_fails("--all", pattern="Could not lock")
                # Pinned against a literal: such a refusal may pass, so its step is a retry, not another file system.
                self.assert_refusal(
                    result.output,
                    f"ERROR: Could not lock {forward(self.paths.lock_file)}: transient.",
                    "A file system may refuse a lock this way for a moment, as when its lock table is full or its lock "
                    "service does not answer; retry in a moment, and if it keeps refusing, keep the home on a local "
                    "disk.",
                    'See "The deployment lock" in docs/recovery.md.',
                )
                self.assertNotIn(self.paths.lock_file, removed)
                self.assertTrue(file_lock.held_elsewhere(self.paths.lock_file))
        self.assertFalse((self.skills_dir / "alpha").exists())

    def test_a_lock_file_that_cannot_be_opened_is_refused_with_the_reason(self) -> None:
        self.fixture()
        denied = PermissionError(13, "Access is denied", str(self.paths.lock_file))
        with mock.patch("deployer.fsops.open_lock_file", side_effect=denied):
            result = self.deploy_fails("--all", pattern="Could not open the deployment lock")
        self.assertIn(
            f"ERROR: Could not open the deployment lock: {forward(self.paths.lock_file)}: Access is denied\n",
            result.output,
        )
        # The dry run asks whether the lock is held, whose stat comes before its open, and names it as the deployment.
        self.paths.lock_file.parent.mkdir(parents=True, exist_ok=True)
        self.paths.lock_file.touch()
        with stat_failing_at(self.paths.lock_file):
            result = self.deploy_fails("--all", "--dry-run", pattern="Could not open the deployment lock")
        self.assertIn(
            f"ERROR: Could not open the deployment lock: {forward(self.paths.lock_file)}: Access is denied\n",
            result.output,
        )

    def test_a_lock_file_a_stopped_run_left_is_taken_and_removed(self) -> None:
        self.fixture()
        self.paths.lock_file.parent.mkdir(parents=True, exist_ok=True)
        self.paths.lock_file.write_bytes(b"")
        self.deploy_ok("--all")
        self.assertTrue(lock_file_released(self.paths.lock_file))
        self.assertFalse(self.lock_dir.exists())

    def test_a_record_without_metadata_past_the_grace_period_is_removed_with_a_warning(self) -> None:
        self.fixture()
        self.lock_dir.mkdir(parents=True)
        age = int(lock.RECORD_GRACE_SECONDS) + 30
        then = time.time() - age
        os.utime(self.lock_dir, (then, then))
        result = self.deploy_ok("--all", "--dry-run")
        self.assertRegex(result.output, r"WARNING: Stale lock detected \(no metadata for \d+ seconds\)\.")
        self.assertTrue(self.lock_dir.is_dir())
        result = self.deploy_ok("--all")
        found = re.search(r"WARNING: Stale lock detected \(no metadata for (\d+) seconds\)\.", result.output)
        assert found is not None, result.output
        self.assertGreaterEqual(int(found.group(1)), age)
        self.assertFalse(self.lock_dir.exists())
        self.assertTrue((self.skills_dir / "alpha" / "SKILL.md").is_file())

    def test_a_record_whose_metadata_is_not_a_file_is_judged_by_it_whatever_its_age(self) -> None:
        self.fixture()
        (self.lock_dir / "info.json").mkdir(parents=True)
        then = time.time() - lock.RECORD_GRACE_SECONDS - 30
        os.utime(self.lock_dir, (then, then))
        self.deploy_fails("--all", pattern="metadata at .* is not a file")
        self.assertTrue((self.lock_dir / "info.json").is_dir())

    def test_a_failed_metadata_write_after_removing_a_stale_lock_leaves_no_record(self) -> None:
        self.fixture()
        self.write_lock({"pid": 4242, "token": "stale-token", "start_time": 1})
        with failing_lock_metadata_write():
            result = self.deploy_fails(
                "--all",
                pattern="Failed to initialize deployment lock",
                probe=probe_returning(False, None),
                changes_home=TAKES_THE_LOCK,
            )
        self.assertIn(
            "ERROR: Failed to initialize deployment lock: synthetic metadata write failure\nRetry the deployment.\n",
            result.output,
        )
        self.assertEqual([], lock_entries(self.paths))
        self.assertFalse((self.skills_dir / "alpha").exists())
        self.deploy_ok("--all")
        self.assertTrue((self.skills_dir / "alpha" / "SKILL.md").is_file())

    def test_a_lock_an_earlier_deployer_left_aside_is_named_and_left_where_it_is(self) -> None:
        self.fixture()
        aside = self.home / ".claude" / "deployer" / ".deploy.lock.stale.4141"
        self.write(aside / "info.json", json.dumps({"pid": 4141, "token": "older-token", "start_time": 1}))
        warning = (
            f"WARNING: An earlier deployment left a lock moved aside at {forward(aside)}. "
            "Delete it once no deployment is running.\n"
        )
        self.assertIn(warning, self.deploy_ok("--all", "--dry-run").output)
        self.assertIn(warning, self.deploy_ok("--all").output)
        self.assertTrue((aside / "info.json").is_file())
        self.assertTrue((self.skills_dir / "alpha" / "SKILL.md").is_file())

    def test_an_empty_folder_a_move_aside_reserved_is_removed_without_a_warning(self) -> None:
        # fsops.move's fallback reserves the aside name with an empty folder before its rename; a run killed between
        # the two leaves that folder, which holds nothing of any record. The dry run says nothing of it and changes
        # nothing, and the deployment, holding the file lock, removes each, the one after a record kept included; one
        # holding anything is still named, on the error stream.
        self.fixture()
        deployer_dir = self.home / ".claude" / "deployer"
        reserved = [
            deployer_dir / ".deploy.lock.stale.1001-2002-abc",
            deployer_dir / ".deploy.lock.stale.5005-6006-def",
        ]
        for folder in reserved:
            folder.mkdir(parents=True)
        kept = deployer_dir / ".deploy.lock.stale.4141"
        self.write(kept / "info.json", json.dumps({"pid": 4141, "token": "older-token", "start_time": 1}))
        warning = (
            f"WARNING: An earlier deployment left a lock moved aside at {forward(kept)}. "
            "Delete it once no deployment is running.\n"
        )
        for arguments in (("--all", "--dry-run"), ("--all",)):
            with self.subTest(arguments=arguments):
                result = self.deploy_ok(*arguments)
                self.assertIn(warning, result.stderr)
                for folder in reserved:
                    self.assertNotIn(forward(folder), result.output)
        self.assertEqual([], [folder for folder in reserved if folder.exists()])
        self.assertTrue((kept / "info.json").is_file())
        self.assertTrue((self.skills_dir / "alpha" / "SKILL.md").is_file())

    def test_an_aside_folder_whose_listing_fails_is_named_and_kept(self) -> None:
        # Whether it is empty cannot be told, so it is no reservation: it is named as a record left aside is, by the
        # dry run and the deployment alike, and nothing removes it.
        self.fixture()
        aside = self.home / ".claude" / "deployer" / ".deploy.lock.stale.1001-2002-abc"
        aside.mkdir(parents=True)
        real_listed = file_presence.listed

        def unlistable(folder: Path) -> list[Path]:
            if folder == aside:
                raise PermissionError(errno.EACCES, "Access is denied", str(folder))
            return real_listed(folder)

        warning = (
            f"WARNING: An earlier deployment left a lock moved aside at {forward(aside)}. "
            "Delete it once no deployment is running.\n"
        )
        for arguments in (("--all", "--dry-run"), ("--all",)):
            with self.subTest(arguments=arguments), mock.patch.object(file_presence, "listed", unlistable):
                self.assertIn(warning, self.deploy_ok(*arguments).output)
        self.assertTrue(aside.is_dir())
        self.assertTrue((self.skills_dir / "alpha" / "SKILL.md").is_file())

    def test_an_empty_aside_folder_that_cannot_be_removed_is_named_and_kept(self) -> None:
        self.fixture()
        aside = self.home / ".claude" / "deployer" / ".deploy.lock.stale.1001-2002-abc"
        aside.mkdir(parents=True)
        refusal = OSError(errno.EBUSY, "Device or resource busy", str(aside))
        with mock.patch.object(fsops, "remove_empty_folder", side_effect=refusal) as removal:
            result = self.deploy_ok("--all")
        removal.assert_called_once_with(aside)
        self.assertEqual(
            1,
            result.stderr.count(
                f"WARNING: An earlier deployment left a lock moved aside at {forward(aside)}. "
                "Delete it once no deployment is running.\n"
            ),
        )
        self.assertTrue(aside.is_dir())
        self.assertTrue((self.skills_dir / "alpha" / "SKILL.md").is_file())

    def test_a_record_whose_stat_fails_is_refused_with_the_reason(self) -> None:
        self.fixture()
        self.write_lock({"pid": 4242, "token": "stale-token", "start_time": 1})
        for arguments in (("--all",), ("--all", "--dry-run")):
            with self.subTest(arguments=arguments):
                with stat_failing_at(self.lock_dir):
                    result = self.deploy_fails(
                        *arguments, pattern="read the deployment lock's record", probe=probe_returning(False, None)
                    )
                self.assertIn(
                    f"ERROR: Could not read the deployment lock's record: {forward(self.lock_dir)}: Access is denied\n",
                    result.output,
                )
        self.assertTrue((self.lock_dir / "info.json").is_file())

    def test_manifest_ownership_is_loaded_after_lock_acquisition(self) -> None:
        self.make_source_json("test/source-a")
        self.make_skill("alpha", "Identical content")
        self.make_config("test/source-a")
        source_a = self.snapshot_source("source-a")
        self.make_source_json("test/source-b")
        self.make_config("test/source-b")
        real_acquire = lock.acquire
        state = {"nested": False}

        def acquire_after_competitor(
            paths: Paths, probe: lock.ProcessProbe = platform_support.process_status
        ) -> lock.Lock:
            if not state["nested"]:
                state["nested"] = True
                self.deploy_from(source_a, "--all")
            return real_acquire(paths, probe)

        with mock.patch("deployer.lock.acquire", side_effect=acquire_after_competitor):
            self.deploy_fails(
                "--all",
                pattern="owned by source 'test/source-a'",
                changes_home="a competing deployment installs alpha while this one waits for the lock",
            )
        self.assertIn("alpha", self.owned("skills", "test/source-a"))
        self.assertNotIn("alpha", self.owned("skills", "test/source-b"))


class DryRunTests(DeployerTestCase):
    def test_dry_run_reports_actions_without_touching_disk(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Test {{HOME}}", ["HOME"])
        self.make_config()
        result = self.deploy_ok("--all", "--dry-run")
        self.assertIn("=== DRY RUN ===", result.output)
        self.assertEqual({"FRESH INSTALL": ["alpha"]}, self.report_groups(result.output, "DRY RUN"))
        self.assertFalse((self.skills_dir / "alpha").exists())
        self.assertFalse(self.manifest_file.exists())
        self.assertFalse((self.home / ".claude" / "deployer" / "staging").exists())
        self.assertFalse((self.home / ".claude" / "deployer" / ".deploy.lock.d").exists())

    def test_dry_run_reports_updates_conflicts_and_removals(self) -> None:
        self.make_source_json()
        self.make_skill("alpha", "Alpha")
        self.make_skill("beta", "Beta")
        self.make_config()
        self.deploy_ok("--all")
        self.append(self.skills_dir / "alpha" / "SKILL.md", "edit\n")
        self.remove_skill("beta")
        result = self.deploy_ok("--all", "--dry-run")
        groups = self.report_groups(result.output, "DRY RUN")
        self.assertEqual(["alpha (modified since last deploy)"], groups["CONFLICT"])
        self.assertEqual(["beta (deselected or absent from source)"], groups["REMOVE"])

    def test_dry_run_distinguishes_unchanged_items_from_updates(self) -> None:
        self.make_source_json(shared_assets={"shared.md": "owner"})
        self.make_shared_asset("shared.md")
        self.make_skill("alpha", "Alpha", shared_deps=["shared.md"])
        self.make_skill("beta", "Beta")
        self.make_config()
        self.deploy_ok("--all")
        result = self.deploy_ok("--all", "--dry-run")
        self.assertEqual(
            {"UNCHANGED": ["alpha", "beta", "shared.md (shared asset)"]},
            self.report_groups(result.output, "DRY RUN"),
        )
        self.append(self.source / "skills" / "beta" / "SKILL.md", "New instruction\n")
        self.make_shared_asset("shared.md", "# Revised shared asset")
        result = self.deploy_ok("--all", "--dry-run")
        groups = self.report_groups(result.output, "DRY RUN")
        self.assertEqual({"UPDATE": ["beta", "shared.md (shared asset)"], "UNCHANGED": ["alpha"]}, groups)

    def test_dry_run_groups_actions_with_attention_first_and_sorts_each_group(self) -> None:
        self.make_source_json()
        for name in ("zeta", "beta", "alpha", "mid"):
            self.make_skill(name, name)
        self.make_config()
        self.deploy_ok("--all")
        self.append(self.skills_dir / "mid" / "SKILL.md", "local edit\n")
        self.append(self.source / "skills" / "zeta" / "SKILL.md", "New instruction\n")
        self.make_skill("new", "New skill")
        result = self.deploy_ok("--all", "--dry-run")
        report = result.output[result.output.index("=== DRY RUN ===") :]
        self.assertEqual(
            "=== DRY RUN ===\n"
            "\n"
            "CONFLICT (1):\n"
            "  mid (modified since last deploy)\n"
            "\n"
            "UPDATE (1):\n"
            "  zeta\n"
            "\n"
            "FRESH INSTALL (1):\n"
            "  new\n"
            "\n"
            "UNCHANGED (2):\n"
            "  alpha\n"
            "  beta\n"
            "\n"
            "Replace conflicting items with --force-item NAME or --force (backups are kept).\n"
            "\n",
            report,
        )

    def test_deployment_summary_lists_items_alphabetically(self) -> None:
        self.make_source_json()
        for name in ("zeta", "beta", "alpha"):
            self.make_skill(name, name)
        self.make_config()
        result = self.deploy_ok("--all")
        self.assertIn(
            "=== DEPLOYED ===\n\nINSTALLED (3):\n  alpha\n  beta\n  zeta\n\nRun ID: ",
            result.output,
        )

    def test_deployment_report_folds_adapters_unless_they_need_attention(self) -> None:
        self.make_source_json()
        for name in ("alpha", "beta", "gamma", "omega"):
            self.make_skill(name, name)
        self.make_config()
        self.deploy_ok("--all")
        self.append(self.skills_dir / "alpha" / "SKILL.md", "local edit\n")
        self.append(self.source / "skills" / "beta" / "SKILL.md", "New instruction\n")
        self.append(self.source / "skills" / "omega" / "SKILL.md", "New instruction\n")
        self.append(self.agents_dir / "omega" / "SKILL.md", "local adapter edit\n")
        self.remove_skill("gamma")
        self.make_skill("delta", "delta")
        output = self.deploy_ok("--all").output
        report = output[output.index("=== DEPLOYED ===") : output.index("Run ID: ")]
        self.assertTrue(output.endswith("/.claude/skills/.deploy-manifest.json\n\n"), output)
        self.assertEqual(
            "=== DEPLOYED ===\n"
            "\n"
            "SKIPPED (2):\n"
            "  alpha (modified since last deploy)\n"
            "  omega (runtime adapter, modified since last deploy)\n"
            "\n"
            "REMOVED (1):\n"
            "  gamma (deselected or absent from source)\n"
            "\n"
            "UPDATED (2):\n"
            "  beta\n"
            "  omega\n"
            "\n"
            "INSTALLED (1):\n"
            "  delta\n"
            "\n"
            "Replace skipped items with --force-item NAME or --force (backups are kept).\n"
            "\n",
            report,
        )
        self.assertNotIn("Applying...", output)

    def test_force_hint_appears_only_when_force_can_resolve_the_problem(self) -> None:
        dry_hint = "Replace conflicting items with --force-item NAME or --force (backups are kept)."
        deploy_hint = "Replace skipped items with --force-item NAME or --force (backups are kept)."
        self.make_source_json()
        self.make_skill("alpha", "Alpha")
        self.make_skill("beta", "Beta")
        self.make_config()
        self.deploy_ok("--all")
        shutil.rmtree(self.skills_dir / "alpha")
        self.write(self.skills_dir / "alpha", "not a directory\n")
        preview = self.deploy_ok("--all", "--dry-run").output
        self.assertEqual(["alpha (destination is not a directory)"], self.report_groups(preview, "DRY RUN")["CONFLICT"])
        self.assertNotIn(dry_hint, preview)
        result = self.deploy_ok("--all").output
        self.assertIn("alpha (destination is not a directory)", self.report_groups(result, "DEPLOYED")["SKIPPED"])
        self.assertNotIn(deploy_hint, result)
        self.append(self.skills_dir / "beta" / "SKILL.md", "local edit\n")
        self.assertIn(dry_hint, self.deploy_ok("--all", "--dry-run").output)
        self.assertIn(deploy_hint, self.deploy_ok("--all").output)

    def test_report_lines_for_this_repository_fit_in_80_columns(self) -> None:
        source_id = json.loads((REPOSITORY_ROOT / "source.json").read_text(encoding="utf-8"))["id"]
        self.make_config(source_id)
        repository = self.repository_source()
        self.deploy_from(repository, "--all", "--include", "dotnet")
        for directory in (*self.skills_dir.iterdir(), *self.agents_dir.iterdir()):
            if directory.is_dir():
                self.append(directory / "SKILL.md", "local edit\n")
        outputs = (
            self.deploy_from(repository, "--all", "--dry-run").output,
            self.deploy_from(repository, "--all").output,
            self.deploy_from(repository, "--dry-run", stdin="none\n").output,
            self.deploy_from(repository, stdin="none\n").output,
        )
        self.assertIn("KEEP", self.report_groups(outputs[2], "DRY RUN"))
        for output in outputs:
            for line in output.splitlines():
                if not line.startswith(("Config: ", "Home: ", "Manifest: ")):
                    self.assertLessEqual(len(line), 80, line)

    def test_redirected_output_with_non_ascii_diff_does_not_crash(self) -> None:
        source_id = json.loads((REPOSITORY_ROOT / "source.json").read_text(encoding="utf-8"))["id"]
        self.make_config(source_id)
        self.write(self.skills_dir / "repo-cleanup" / "SKILL.md", "Locally edited → copy\n")
        result = self.run_entry_point(
            "--all",
            "--dry-run",
            environment={"HOME": str(self.home), "USERPROFILE": str(self.home), "PYTHONIOENCODING": "cp1252"},
        )
        self.assertEqual(0, result.code, result.output)
        self.assertIn(
            "repo-cleanup (unmanaged and differs from the rendered skill)",
            self.report_groups(result.output, "DRY RUN")["CONFLICT"],
        )
        self.assertIn("Locally edited → copy", result.output)
