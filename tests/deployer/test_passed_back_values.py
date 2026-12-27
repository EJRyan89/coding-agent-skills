"""Rendered execution fixtures for the values a skill's script prints and its later commands take back.

Each runs the deployed skill as an agent does: its first command in a checkout whose author chose a hostile name, then
each later command its SKILL.md gives, with the values printed put in place of their placeholders, in Bash and in
PowerShell. The later commands name a stand-in script that prints its arguments, so what a shell made of each value is
seen and nothing else runs.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

from harness import REPOSITORY_ROOT, DeployerTestCase, forward, git
from markdown_sections import find_fences

from deployer import platform_support

# What a shell that expands the name makes in its working directory; Bash and PowerShell both have `mkdir`.
RAN = "ran-by-the-shell"
HOSTILE = f"$(mkdir {RAN})"
STAND_IN = "import json\nimport sys\n\nprint(json.dumps(sys.argv[1:]))\n"
LEGACY_PROJECT = '<Project ToolsVersion="15.0"><PropertyGroup /></Project>\n'


def solution(project: str) -> str:
    kind = "{FAE04EC0-301F-11D3-BF4B-00C04F79EFBC}"
    key = "{11111111-1111-1111-1111-111111111111}"
    return (
        "Microsoft Visual Studio Solution File, Format Version 12.00\n"
        f'Project("{kind}") = "App", "{project}", "{key}"\nEndProject\n'
    )


class PassedBackValueTests(DeployerTestCase):
    def shells(self) -> list[list[str]]:
        bash = platform_support.find_bash()
        pwsh = platform_support.find_pwsh(os.environ.get("PATH", ""))
        if bash is None or pwsh is None:
            self.fail("Bash and PowerShell 7 are validation prerequisites")
        return [[bash, "-c"], [pwsh, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command"]]

    def commands(self, name: str) -> list[str]:
        """Each command line of the deployed skill's Bash fences, in order."""
        lines = self.skill_text(name).splitlines()
        return [
            lines[index].strip()
            for fence in find_fences(lines)
            if fence.language == "bash"
            for index in fence.body()
            if lines[index].strip()
        ]

    def deploy_repository(self) -> None:
        self.make_config(json.loads((REPOSITORY_ROOT / "source.json").read_text(encoding="utf-8"))["id"])
        self.deploy_from(self.repository_source(), "--all", "--include", "dotnet")

    def stand_in(self, commands: list[str]) -> str:
        """A skill folder whose scripts, each one the commands name, print their arguments."""
        folder = self.root / "stand in"
        for script in re.findall(r"scripts/([a-z_]+\.py)", "\n".join(commands)):
            self.write(folder / "scripts" / script, STAND_IN)
        return forward(folder)

    def run_first(
        self, shell: list[str], command: str, skill: str, folder: Path, environment: dict[str, str] | None = None
    ) -> list[str]:
        """The lines the deployed skill's own script prints, whose values the later commands take."""
        command = command.replace("${CLAUDE_SKILL_DIR}", forward(self.skills_dir / skill))
        return platform_support.run_tool([*shell, command], environment, cwd=folder).output.splitlines()

    def run_later(self, shell: list[str], command: str, folder: Path) -> list[str]:
        """The arguments the shell gives the stand-in script of a command that holds a printed value, once it is seen
        to have run no part of the value."""
        ran = platform_support.run_tool([*shell, command], cwd=folder)
        self.assertFalse((folder / RAN).exists(), f"the shell ran part of a name: {command}")
        self.assertEqual(0, ran.returncode, ran.output)
        arguments: list[str] = json.loads(ran.output)
        return arguments

    def test_a_hostile_solution_name_reaches_no_dotnet_format_command_and_one_with_spaces_arrives_whole(self) -> None:
        self.deploy_repository()
        checkout = self.root / "My Checkout (dev)"
        self.write(checkout / "README.md", "fixture\n")
        git(checkout, "init", "--quiet", "--initial-branch=main")
        git(checkout, "add", "-A")
        git(checkout, "commit", "--quiet", "-m", "base")
        git(checkout, "update-ref", "refs/remotes/origin/main", "HEAD")
        self.write(checkout / "App" / "App.csproj", LEGACY_PROJECT)
        self.write(checkout / "App" / "Code.cs", "class C { }\n")
        self.write(checkout / "App" / f"App{HOSTILE}.sln", solution("App.csproj"))
        self.write(checkout / "My Solutions" / "All.sln", solution("..\\App\\App.csproj"))
        resolve, *later = self.commands("dotnet-format")
        self.assertIn(" resolve", resolve)
        taking = [command for command in later if "<SOLUTION>" in command]
        self.assertEqual(3, len(taking), "each command that takes the solution, or this fixture covers too little")
        stand_in = self.stand_in(later)
        for shell in self.shells():
            with self.subTest(shell=Path(shell[0]).stem):
                shutil.rmtree(
                    checkout / RAN, ignore_errors=True
                )  # what the shell before it ran, so each is judged alone
                lines = self.run_first(shell, resolve, "dotnet-format", checkout / "App")
                printed = dict(line.split("\t")[:2] for line in lines)
                self.addCleanup(Path(printed["FILE_LIST"]).unlink, missing_ok=True)
                for command in later:
                    filled = command.replace("${CLAUDE_SKILL_DIR}", stand_in)
                    for value in ("REPO_ROOT", "SOLUTION", "FILE_LIST"):
                        filled = filled.replace(f"<{value}>", printed[value])
                    arguments = self.run_later(shell, filled, checkout)
                    self.assertEqual(checkout.resolve(), Path(arguments[arguments.index("--repo-root") + 1]))
                    if command in taking:
                        self.assertEqual("My Solutions/All.sln", arguments[arguments.index("--solution") + 1])

    def test_a_hostile_folder_name_reaches_no_review_document_command_and_one_with_spaces_arrives_whole(self) -> None:
        self.deploy_repository()
        checkout = self.root / "My Checkout (dev)"
        self.write(checkout / f"docs{HOSTILE}" / "design.md", "# Theirs\n")
        self.write(checkout / "My Drafts (new)" / "design.md", "# Mine\n")
        commands = self.commands("review-document")
        resolve = next(command for command in commands if command.endswith(' resolve "<name>"'))
        build = next(command for command in commands if command.endswith(' build "<path>"'))
        filled = build.replace("${CLAUDE_SKILL_DIR}", self.stand_in([build]))
        for shell in self.shells():
            with self.subTest(shell=Path(shell[0]).stem):
                shutil.rmtree(
                    checkout / RAN, ignore_errors=True
                )  # what the shell before it ran, so each is judged alone
                lines = self.run_first(shell, resolve.replace("<name>", "design.md"), "review-document", checkout)
                paths = [line.partition(" ")[2] for line in lines if line.startswith(("FOUND ", "CANDIDATE "))]
                built = [self.run_later(shell, filled.replace("<path>", path), checkout)[1] for path in paths]
                self.assertEqual([str(Path("My Drafts (new)") / "design.md")], built, lines)

    def test_a_hostile_solution_name_reaches_no_dotnet_dependencies_command_and_one_with_spaces_arrives_whole(
        self,
    ) -> None:
        self.deploy_repository()
        checkout = self.root / "My Checkout (dev)"
        for name in (f"App{HOSTILE}.sln", "My App.sln", "Other.sln"):
            self.write(checkout / name, solution("App.csproj"))
        option = '--root "<solution or directory>"'
        self.assertIn(f"`{option}`", self.skill_text("dotnet-dependencies"))
        why = next(command for command in self.commands("dotnet-dependencies") if command.endswith(' why "<name>"'))
        query = why.replace("<name>", "Json")
        filled = f"{query} {option}".replace("${CLAUDE_SKILL_DIR}", self.stand_in([why]))
        for shell in self.shells():
            with self.subTest(shell=Path(shell[0]).stem):
                shutil.rmtree(
                    checkout / RAN, ignore_errors=True
                )  # what the shell before it ran, so each is judged alone
                lines = self.run_first(shell, query, "dotnet-dependencies", checkout)
                offered = re.search(r"more than one solution \((.*)\); name one with --root", lines[-1])
                names = [] if offered is None else offered[1].split(", ")
                roots = [
                    self.run_later(shell, filled.replace("<solution or directory>", name), checkout)[-1]
                    for name in names
                ]
                self.assertEqual(["My App.sln", "Other.sln"], roots, lines)

    def test_a_hostile_memory_directory_reaches_no_curate_agent_memory_command_and_one_with_spaces_arrives_whole(
        self,
    ) -> None:
        self.deploy_repository()
        checkout = self.root / "My Checkout (dev)"
        git(self.root, "init", "--quiet", "--initial-branch=main", str(checkout))
        # The repository's own settings choose the directory; the other one is the user's, under their projects.
        home = self.root / "My Home (dev)"
        settings = json.dumps({"autoMemoryDirectory": f"~/notes{HOSTILE}"})
        self.write(checkout / ".claude" / "settings.json", settings)
        self.write(home / f"notes{HOSTILE}" / "MEMORY.md", "")
        config = home / ".claude"
        self.write(config / "projects" / "other" / "memory" / "MEMORY.md", "")
        commands = self.commands("curate-agent-memory")
        resolve = next(command for command in commands if command.endswith(" resolve"))
        taking = [command for command in commands if '--memory-dir "<memory dir>"' in command]
        self.assertEqual(3, len(taking), "each command that takes the directory, or this fixture covers too little")
        stand_in = self.stand_in(taking)
        for shell in self.shells():
            with self.subTest(shell=Path(shell[0]).stem):
                shutil.rmtree(
                    checkout / RAN, ignore_errors=True
                )  # what the shell before it ran, so each is judged alone
                lines = self.run_first(
                    shell,
                    f'{resolve} --home "{forward(home)}"',
                    "curate-agent-memory",
                    checkout,
                    {"CLAUDE_CONFIG_DIR": str(config)},
                )
                kinds = ("MEMORY_DIR ", "CANDIDATE ")
                directories = [line.partition(" ")[2] for line in lines if line.startswith(kinds)]
                for command in taking:
                    filled = command.replace("${CLAUDE_SKILL_DIR}", stand_in).replace("<repository>", forward(checkout))
                    taken = []
                    for directory in directories:
                        arguments = self.run_later(shell, filled.replace("<memory dir>", directory), checkout)
                        taken.append(Path(arguments[arguments.index("--memory-dir") + 1]))
                    self.assertEqual([(config / "projects" / "other" / "memory").resolve()], taken, lines)
