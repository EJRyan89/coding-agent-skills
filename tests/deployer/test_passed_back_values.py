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

    def run_in(self, shell: list[str], command: str, folder: Path) -> str:
        ran = platform_support.run_tool([*shell, command], cwd=folder)
        self.assertFalse((folder / RAN).exists(), f"the shell ran part of a name: {command}")
        self.assertEqual(0, ran.returncode, ran.output)
        return ran.output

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
                command = resolve.replace("${CLAUDE_SKILL_DIR}", forward(self.skills_dir / "dotnet-format"))
                lines = self.run_in(shell, command, checkout / "App").splitlines()
                printed = dict(line.split("\t")[:2] for line in lines)
                self.addCleanup(Path(printed["FILE_LIST"]).unlink, missing_ok=True)
                for command in later:
                    filled = command.replace("${CLAUDE_SKILL_DIR}", stand_in)
                    for value in ("REPO_ROOT", "SOLUTION", "FILE_LIST"):
                        filled = filled.replace(f"<{value}>", printed[value])
                    arguments = json.loads(self.run_in(shell, filled, checkout))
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
        stand_in = self.stand_in([build])
        for shell in self.shells():
            with self.subTest(shell=Path(shell[0]).stem):
                shutil.rmtree(
                    checkout / RAN, ignore_errors=True
                )  # what the shell before it ran, so each is judged alone
                filled = resolve.replace("${CLAUDE_SKILL_DIR}", forward(self.skills_dir / "review-document"))
                ran = platform_support.run_tool([*shell, filled.replace("<name>", "design.md")], cwd=checkout)
                paths = [
                    line.partition(" ")[2]
                    for line in ran.output.splitlines()
                    if line.startswith(("FOUND ", "CANDIDATE "))
                ]
                filled = build.replace("${CLAUDE_SKILL_DIR}", stand_in)
                built = [json.loads(self.run_in(shell, filled.replace("<path>", path), checkout))[1] for path in paths]
                self.assertEqual([str(Path("My Drafts (new)") / "design.md")], built, ran.output)
