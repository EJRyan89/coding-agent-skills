"""Fixture tests for tests/validation/skill_grants.py.

Each policy fails on a violating input and passes on a conforming one.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("audit-skill")))

import skill_grants
import skill_inventory
from frontmatter import FrontmatterError
from skill_grants import (
    GRANTS_DOC,
    description_problems,
    repository_code_declaration_problems,
    repository_skill_files,
    repository_skill_problems,
    root_option_problems,
    skill_grant_problems,
    status_line_problems,
    suite_profile_word_problems,
    tool_grant_problems,
)
from skill_scripts import RESULTS_DOC
from validation_support import UnreadablePython, parse_python, write_fixture_tree

# The allowance a script that starts the command a repository configures states, since its program is not the
# script's to name.
CONFIGURED = '{"<module>": "starts the command the repository configures"}'


class SkillGrantsFixtures(unittest.TestCase):
    def test_repository_skill_shim_check_detects_each_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)

            def write(relative: str, text: str) -> None:
                (root / relative).parent.mkdir(parents=True, exist_ok=True)
                (root / relative).write_text(text, encoding="utf-8")

            pointer = (
                "Read and follow `../../../.claude/skills/{0}/SKILL.md`, a path relative to this file, as the "
                "authoritative workflow.\n"
                "Run its commands from the repository root, the folder that holds `.agents` and `.claude`, and "
                "resolve every relative path it names from there.\n"
                "A command that writes a shim under `.agents` needs an approval to run outside Codex's sandbox, "
                "which keeps `.agents` read-only.\n"
            )
            write(".claude/skills/good/SKILL.md", "---\nname: good\ndescription: Good.\n---\n\nBody.\n")
            write(
                ".agents/skills/good/SKILL.md", "---\nname: good\ndescription: Good.\n---\n\n" + pointer.format("good")
            )
            write(".claude/skills/missing/SKILL.md", "---\nname: missing\ndescription: Missing.\n---\n")
            write(".claude/skills/drifted/SKILL.md", "---\nname: drifted\ndescription: New.\n---\n")
            write(
                ".agents/skills/drifted/SKILL.md",
                "---\nname: drifted\ndescription: Old.\n---\n\n" + pointer.format("drifted"),
            )
            write(".claude/skills/astray/SKILL.md", "---\nname: astray\ndescription: Astray.\n---\n")
            write(
                ".agents/skills/astray/SKILL.md",
                "---\nname: astray\ndescription: Astray.\n---\n\n" + pointer.format("other"),
            )
            write(".claude/skills/bare/SKILL.md", "# No frontmatter\n")
            write(".agents/skills/stray/SKILL.md", "---\nname: stray\ndescription: Stray.\n---\n")
            differs = "differs from what python tools/skill_shims.py --write writes; run it"
            self.assertEqual(
                [
                    ".agents/skills/stray/SKILL.md has no .claude/skills/stray/SKILL.md; delete it",
                    f".agents/skills/astray/SKILL.md {differs}",
                    ".claude/skills/bare/SKILL.md has no closed frontmatter for its shim to carry",
                    f".agents/skills/drifted/SKILL.md {differs}",
                    ".claude/skills/missing/SKILL.md has no .agents/skills/missing/SKILL.md shim; "
                    "run python tools/skill_shims.py --write",
                ],
                repository_skill_problems(root),
            )

    def test_grant_policy_holds_repository_skills_to_the_repository_tools_they_run(self) -> None:
        own = "python -B tools/a.py"
        twin = json.dumps([f"Bash({own} *)", f"PowerShell({own} *)"])
        skills = {
            "bare": ('["Bash"]', own),
            "unpaired": (json.dumps([f"Bash({own} *)"]), own),
            # gh acts outside the conversation, so it may keep prompting; tools/b.py is the repository's own.
            "ungranted": (twin, f'{own}\npython -B tools/b.py\ngh pr create --body-file "<file>"'),
            "good": (twin, f'{own} "<skill>"'),
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    f".claude/skills/{skill}/SKILL.md": (
                        f"---\nname: {skill}\nallowed-tools: {allowed}\n---\n\n```bash\n{command}\n```\n"
                    )
                    for skill, (allowed, command) in skills.items()
                },
            )
            self.assertEqual(
                [
                    f".claude/skills/bare/SKILL.md grants Bash for every command; see {GRANTS_DOC}",
                    f".claude/skills/ungranted/SKILL.md:8 no Bash grant covers python -B tools/b.py; see {GRANTS_DOC}",
                    ".claude/skills/ungranted/SKILL.md:8 no PowerShell grant covers python -B tools/b.py; "
                    f"see {GRANTS_DOC}",
                    f".claude/skills/unpaired/SKILL.md grants Bash({own} *) in one shell only; see {GRANTS_DOC}",
                ],
                skill_grant_problems(root, repository_skill_files(root), skill_grants.runs_repository_script),
            )

    def test_root_option_policy_refuses_a_star_over_an_unbounded_root(self) -> None:
        parser = 'import argparse\nparser = argparse.ArgumentParser()\nparser.add_argument("--write")\n'
        tools = {
            # Each bounds --root through the checkout check, imported by name or reached through its module.
            "named": "from tools.checkout import checkout_root\n"
            + parser
            + ('parser.add_argument("--root", type=checkout_root)\n'),
            "module": "from tools import checkout\n"
            + parser
            + ('parser.add_argument("--root", type=checkout.checkout_root)\n'),
            # Each lets --root name any directory.
            "path": "from pathlib import Path\n" + parser + 'parser.add_argument("--root", type=Path)\n',
            "untyped": parser + 'parser.add_argument("--root")\n',
            "lookalike": "from tools.other import checkout_root\n"
            + parser
            + ('parser.add_argument("--root", type=checkout_root)\n'),
            "plain": parser,
        }
        skills = {f"star-{tool}": f"python tools/{tool}.py *" for tool in tools}
        # A grant with no * names one command, which cannot carry --root.
        skills["exact-path"] = "python tools/path.py --write"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    **{f"tools/{tool}.py": text for tool, text in tools.items()},
                    **{
                        f".claude/skills/{skill}/SKILL.md": (
                            f"---\nname: {skill}\nallowed-tools: "
                            f"{json.dumps([f'Bash({command})', f'PowerShell({command})'])}\n---\n"
                        )
                        for skill, command in skills.items()
                    },
                },
            )
            found = root_option_problems(root, repository_skill_files(root))
        self.assertEqual(
            [
                f".claude/skills/star-{tool}/SKILL.md grants {shell}(python tools/{tool}.py *), whose * covers "
                f"tools/{tool}.py --root, which it does not parse with tools.checkout.checkout_root; bound the option "
                f"or grant the forms the skill runs; see {GRANTS_DOC}"
                for tool in ("lookalike", "path", "untyped")
                for shell in ("Bash", "PowerShell")
            ],
            found,
        )

    def test_tool_grant_policy_holds_a_sessions_grants_to_the_skill_grant_rules(self) -> None:
        # A grant a tool passes with --allowedTools pre-approves its commands for the whole session, so a * that
        # continues a script's path matches any file named like it there too; a quoted path ends before the *. The
        # grants pass as one value, tools.claude_grants.grant_list's, which joins a list of them or a module
        # function's.
        wildcard = 'python -B "*review_pipeline.py" validate-result --run *'
        exact = '{PYTHON} -B "{folder}review_pipeline.py" validate-result --run *'
        imported = "from tools.claude_grants import grant_list\n"
        start = 'command = [\n    "claude",\n    "--allowedTools",\n'
        tools = {
            "wildcard": (
                f"{imported}{start}    grant_list(['Bash({wildcard})', 'PowerShell({wildcard})']),\n"
                '    "--model",\n]\n'
            ),
            "exact": (
                "from tools import claude_grants\n"
                "def grants(folder):\n"
                '    """The grants, each script by its quoted path."""\n'
                f"    return [f'Bash({exact})', f'PowerShell({exact})']\n"
                f"{start}    claude_grants.grant_list(grants('C:/home/')),\n]\n"
            ),
            "one_shell": f"PYTHON = 'python'\n{start}    f'Bash({exact})',\n]\n",
            "built": (
                f"{imported}COMMANDS = ('{wildcard}',)\nSHELLS = ('Bash', 'PowerShell')\n"
                f"{start}    grant_list(f'{{tool}}({{command}})' for command in COMMANDS for tool in SHELLS),\n]\n"
            ),
            "helper": (
                f"{imported}def grants():\n"
                "    script = 'review_pipeline.py'\n"
                "    return [f'Bash(python -B \"{script}\" *)', f'PowerShell(python -B \"{script}\" *)']\n"
                f"{start}    grant_list(grants()),\n]\n"
            ),
            # Several values, or a starred call that spreads into several, are the form Claude Code stops a launch on.
            "several": f"{start}    'Read',\n    'Agent',\n    '--model',\n]\n",
            "spread": f"def grants():\n    return ['Read', 'Agent']\n{start}    *grants(),\n]\n",
            # A grant_list the module defines itself is not tools.claude_grants', so it joins nothing this reads.
            "lookalike": f"def grant_list(grants):\n    return ' '.join(grants)\n{start}    grant_list(['Read']),\n]\n",
            # The option given last, with no value after it, passes nothing.
            "last": f"{start}]\n",
            # A grant_list call with any argument but its one list is not the form this reads.
            "keyword": f"{imported}{start}    grant_list(['Read'], extra=1),\n]\n",
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, {f"tools/{tool}.py": text for tool, text in tools.items()})
            found = tool_grant_problems(root)

        def unreadable(tool: str, line: int, source: str) -> str:
            return (
                f"tools/{tool}.py:{line} passes {source} to --allowedTools, which this policy cannot read as "
                f"grants; write each grant as a string or an f-string, in a list grant_list joins or returned from a "
                f"function of the module; see {GRANTS_DOC}"
            )

        def several(tool: str, line: int, sources: str) -> str:
            return (
                f"tools/{tool}.py:{line} passes {sources} to --allowedTools as separate values, which Claude Code "
                f"stops a launch on for some lists; join the grants into one value with "
                f"tools.claude_grants.grant_list; see {GRANTS_DOC}"
            )

        self.assertEqual(
            [
                unreadable("built", 6, "(f'{tool}({command})' for command in COMMANDS for tool in SHELLS)"),
                unreadable("helper", 7, "grants()"),
                unreadable("keyword", 4, "grant_list(['Read'], extra=1)"),
                f"tools/last.py:3 passes no value to --allowedTools; give it the grants as one value with "
                f"tools.claude_grants.grant_list; see {GRANTS_DOC}",
                unreadable("lookalike", 5, "grant_list(['Read'])"),
                f"tools/one_shell.py:4 grants Bash({exact}) in one shell only; see {GRANTS_DOC}",
                several("several", 3, "'Read', 'Agent'"),
                several("spread", 5, "*grants()"),
                *(
                    f"tools/wildcard.py:4 grants {shell}({wildcard}), whose * continues a path, so it reaches every "
                    f"skill's scripts through ..; grant each script by name; see {GRANTS_DOC}"
                    for shell in ("Bash", "PowerShell")
                ),
            ],
            found,
        )

    def test_tool_grant_policy_reads_each_spelling_of_each_tool_option_and_refuses_a_value_fused_to_one(self) -> None:
        # claude --help lists --allowedTools and --allowed-tools for the grants, --disallowedTools and
        # --disallowed-tools for the tools a session may not use, and --tools for the built-in tools it has, each
        # taking its list the same way, so each spelling takes one value; only the grants are held to the pattern
        # rules, since naming a tool to deny or to have approves nothing. An option fused to its value by = is a form
        # this does not read, so it is refused rather than passed.
        wildcard = 'python -B "*review_pipeline.py" validate-result --run *'
        imported = "from tools.claude_grants import grant_list\n"

        def command(*items: str) -> str:
            return "command = [\n    'claude',\n" + "".join(f"    {item},\n" for item in items) + "]\n"

        tools = {
            "hyphenated": imported
            + command("'--allowed-tools'", f"grant_list(['Bash({wildcard})', 'PowerShell({wildcard})'])"),
            "fused": command("'--allowedTools=Read'"),
            "fused_hyphenated": command("f'--allowed-tools={GRANTS}'"),
            "denied": command("'--disallowedTools'", "'Workflow'", "'--allowedTools'", "'Read'"),
            "denied_several": command("'--disallowedTools'", "'Workflow'", "'Agent'"),
            "denied_last": command("'--disallowed-tools'"),
            "denied_fused": command("'--disallowedTools=Workflow'"),
            # --tools, the built-in tools a session has, takes its list the same way.
            "tools_several": command("'--tools'", "'Bash'", "'Read'"),
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, {f"tools/{tool}.py": text for tool, text in tools.items()})
            found = tool_grant_problems(root)

        def fused(tool: str, text: str, option: str) -> str:
            return (
                f"tools/{tool}.py:3 passes {text!r} to Claude Code, {option} fused to its value by =, which this "
                f"policy cannot read; give {option} its one value as the item after it; see {GRANTS_DOC}"
            )

        self.assertEqual(
            [
                fused("denied_fused", "--disallowedTools=Workflow", "--disallowedTools"),
                f"tools/denied_last.py:3 passes no value to --disallowed-tools; give it the tools as one value with "
                f"tools.claude_grants.grant_list; see {GRANTS_DOC}",
                f"tools/denied_several.py:3 passes 'Workflow', 'Agent' to --disallowedTools as separate values, which "
                f"Claude Code stops a launch on for some lists; join the tools into one value with "
                f"tools.claude_grants.grant_list; see {GRANTS_DOC}",
                fused("fused", "--allowedTools=Read", "--allowedTools"),
                fused("fused_hyphenated", "--allowed-tools={GRANTS}", "--allowed-tools"),
                *(
                    f"tools/hyphenated.py:4 grants {shell}({wildcard}), whose * continues a path, so it reaches "
                    f"every skill's scripts through ..; grant each script by name; see {GRANTS_DOC}"
                    for shell in ("Bash", "PowerShell")
                ),
                f"tools/tools_several.py:3 passes 'Bash', 'Read' to --tools as separate values, which Claude Code "
                f"stops a launch on for some lists; join the tools into one value with tools.claude_grants.grant_list; "
                f"see {GRANTS_DOC}",
            ],
            found,
        )

    def test_tool_grant_policy_reports_a_tool_that_does_not_parse_and_reads_the_rest(self) -> None:
        wildcard = 'python -B "*review_pipeline.py" validate-result --run *'
        tools = {
            "broken": "def broken(:\n",
            # A tool after the one that does not parse is still read.
            "wildcard": (
                "from tools.claude_grants import grant_list\n"
                f"command = [\n    'claude',\n    '--allowedTools',\n    grant_list(['Bash({wildcard})',"
                f" 'PowerShell({wildcard})']),\n]\n"
            ),
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, {f"tools/{tool}.py": text for tool, text in tools.items()})
            with self.assertRaises(UnreadablePython) as raised:
                parse_python(root / "tools" / "broken.py")
            found = tool_grant_problems(root)
        self.assertEqual(
            [
                f"tools/broken.py {raised.exception}",
                *(
                    f"tools/wildcard.py:4 grants {shell}({wildcard}), whose * continues a path, so it reaches every "
                    f"skill's scripts through ..; grant each script by name; see {GRANTS_DOC}"
                    for shell in ("Bash", "PowerShell")
                ),
            ],
            found,
        )

    def test_description_policy_holds_repository_skills(self) -> None:
        descriptions = {
            "long": "x" * 1020 + " Use it when asked.",
            "silent": "Does things.",
            "user": "Does things.\ndisable-model-invocation: true",
            "good": "Does things. Use it when asked.",
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    f".claude/skills/{skill}/SKILL.md": f"---\nname: {skill}\ndescription: {text}\n---\n\nBody.\n"
                    for skill, text in descriptions.items()
                },
            )
            from tools import skill_reference

            self.assertEqual(
                [
                    ".claude/skills/long/SKILL.md: Skill 'long' description is 1039 characters; runtime adapters "
                    "allow at most 1024",
                    ".claude/skills/silent/SKILL.md: the model may start it, so its description must "
                    f"{skill_reference.WHEN_RULE}",
                ],
                description_problems(root, repository_skill_files(root)),
            )

    def test_skill_grant_policy_detects_unscoped_unpaired_unused_and_ungranted_grants(self) -> None:
        own = 'python -B "${CLAUDE_SKILL_DIR}/scripts/'
        script = f'{own}x.py" *'
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "deploy-meta").mkdir()
            skills = {
                "bare": ('["Bash"]', f'{own}x.py"'),
                "unpaired": (json.dumps([f"Bash({script})"]), f'{own}x.py"'),
                "ungranted": (
                    json.dumps([f"Bash({script})", f"PowerShell({script})"]),
                    f'{own}x.py"\npython -B "${{CLAUDE_SKILL_DIR}}/../core/scripts/y.py"\ngit status',
                ),
                "none": ('["Read"]', f'{own}x.py"'),
                "unused": (json.dumps([f"Bash({script})", f"PowerShell({script})", "Glob"]), f'{own}x.py"'),
                "expands": (json.dumps([f"Bash({script})", f"PowerShell({script})"]), f'{own}x.py" --cwd "$PWD"'),
                "good": (json.dumps([f"Bash({script})", f"PowerShell({script})"]), f'{own}x.py" --plan "<plan file>"'),
            }
            for skill, (allowed, command) in skills.items():
                (root / "deploy-meta" / f"{skill}.json").write_text("{}", encoding="utf-8")
                directory = root / "skills" / skill
                directory.mkdir(parents=True)
                (directory / "SKILL.md").write_text(
                    f"---\nname: {skill}\nallowed-tools: {allowed}\n---\n\n```bash\n{command}\n```\n", encoding="utf-8"
                )
            (root / "skills" / "asset").mkdir()
            self.assertEqual(
                [
                    f"skills/bare/SKILL.md grants Bash for every command; see {GRANTS_DOC}",
                    "skills/expands/SKILL.md:7 expands a shell variable, "
                    f'so it always prompts: {own}x.py" --cwd "$PWD"; '
                    f"see {GRANTS_DOC}",
                    f"skills/none/SKILL.md grants Read, which no step uses; see {GRANTS_DOC}",
                    f"skills/none/SKILL.md:6 runs a command without a shell grant; see {GRANTS_DOC}",
                    f"skills/ungranted/SKILL.md:8 no Bash grant covers "
                    f'python -B "${{CLAUDE_SKILL_DIR}}/../core/scripts/y.py"; see {GRANTS_DOC}',
                    f"skills/ungranted/SKILL.md:8 no PowerShell grant covers "
                    f'python -B "${{CLAUDE_SKILL_DIR}}/../core/scripts/y.py"; see {GRANTS_DOC}',
                    f"skills/unpaired/SKILL.md grants Bash({script}) in one shell only; see {GRANTS_DOC}",
                    f"skills/unused/SKILL.md grants Glob, which no step uses; see {GRANTS_DOC}",
                ],
                skill_grant_problems(root),
            )

    def test_grant_policy_fails_a_grant_whose_tool_a_step_only_implies(self) -> None:
        # "read the file" may be a script's read as well as the agent's, so only a step naming Read uses the grant.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deploy-meta/implied.json": "{}",
                    "deploy-meta/named.json": "{}",
                    "skills/implied/SKILL.md": '---\nname: implied\nallowed-tools: ["Read"]\n---\n\nread the file.\n',
                    "skills/named/SKILL.md": '---\nname: named\nallowed-tools: ["Read"]\n---\n\n`Read` the file.\n',
                },
            )
            self.assertEqual(
                [
                    "skills/implied/SKILL.md:6 implies Read, which it grants, but no step names it; name the tool in "
                    f"the step that uses it, or drop the grant; see {GRANTS_DOC}"
                ],
                skill_grant_problems(root),
            )

    def test_status_line_policy_fails_lines_the_markdown_and_its_scripts_disagree_on(self) -> None:
        script = 'def main() -> int:\n    print(f"WIDGET_DONE {1}")\n    return 0\n'
        run = '---\nname: {0}\n---\n\n```bash\npython -B "${{CLAUDE_SKILL_DIR}}/scripts/widget.py"\n```\n\n{1}\n'
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deploy-meta/drifted.json": "{}",
                    "deploy-meta/named.json": "{}",
                    "skills/drifted/scripts/widget.py": script,
                    "skills/drifted/SKILL.md": run.format("drifted", "It prints `GADGET_READY <name>`, or exits 3."),
                    "skills/named/scripts/widget.py": script,
                    "skills/named/SKILL.md": run.format("named", "It prints `WIDGET_DONE <count>` and exits 0."),
                    ".claude/skills/local/scripts/widget.py": script,
                    ".claude/skills/local/SKILL.md": run.format("local", "Run it."),
                },
            )
            self.assertEqual(
                [
                    "skills/drifted/SKILL.md:9 names GADGET_READY as output, which no script the skill reaches "
                    f"prints; see {RESULTS_DOC}",
                    "skills/drifted/SKILL.md:9 states exit code 3, which no script the skill reaches exits with; "
                    f"see {RESULTS_DOC}",
                    "skills/drifted/scripts/widget.py:2 prints a line starting WIDGET_DONE, which "
                    "skills/drifted/SKILL.md never names; name it where the agent acts on it, or say why the agent "
                    f"need not; see {RESULTS_DOC}",
                    ".claude/skills/local/scripts/widget.py:2 prints a line starting WIDGET_DONE, which "
                    ".claude/skills/local/SKILL.md never names; name it where the agent acts on it, or say why the "
                    f"agent need not; see {RESULTS_DOC}",
                ],
                status_line_problems(root),
            )

    def test_status_line_policy_fails_a_stated_code_an_unread_constant_leaves_unchecked(self) -> None:
        # The inventory reports a stated code as EXIT_UNREAD when an exit's constant is one it cannot read, so the
        # code may or may not be one the script exits with; validation refuses it as it refuses EXIT_MISMATCH.
        script = "import sys\n\nSTALE = 1 + 2\n\ndef main() -> None:\n    sys.exit(STALE)\n"
        run = '---\nname: {0}\n---\n\n```bash\npython -B "${{CLAUDE_SKILL_DIR}}/scripts/widget.py"\n```\n\n{1}\n'
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deploy-meta/unread.json": "{}",
                    "skills/unread/scripts/widget.py": script,
                    "skills/unread/SKILL.md": run.format("unread", "It exits 3 when the plan is stale."),
                },
            )
            self.assertEqual(
                [
                    "skills/unread/SKILL.md:9 states exit code 3, which no exit the inventory reads gives, and a "
                    "script the skill reaches exits with a code the inventory cannot read; give that exit an int "
                    "literal, or a constant bound to one in the script, a script beside it, or ejryan89-skill-core's, "
                    "and end a Bash script on an exit given digits, without errexit, a bare exit, or an exec; "
                    f"see {RESULTS_DOC}"
                ],
                status_line_problems(root),
            )

    def test_status_line_policy_reports_the_exit_unread_line_and_nothing_for_the_unread_exit_it_rests_on(self) -> None:
        # An UNREAD_EXIT line names the exit an EXIT_UNREAD rests on by its expression as written, which may hold
        # spaces, and has no finding of its own, so the policy reports the EXIT_UNREAD and the UNEXPLAINED line after
        # it, and nothing for the UNREAD_EXIT line between them.
        script = 'import sys\n\ndef main(extra: int) -> None:\n    print("DONE")\n    sys.exit(1 + extra)\n'
        run = '---\nname: {0}\n---\n\n```bash\npython -B "${{CLAUDE_SKILL_DIR}}/scripts/widget.py"\n```\n\n{1}\n'
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deploy-meta/spaced.json": "{}",
                    "skills/spaced/scripts/widget.py": script,
                    "skills/spaced/SKILL.md": run.format("spaced", "It exits 3 when the plan is stale."),
                },
            )
            lines = skill_inventory.status_lines(root / "skills" / "spaced")
            self.assertIn("1 + extra", next(line for line in lines if line.startswith("UNREAD_EXIT ")))
            self.assertEqual(
                [
                    "skills/spaced/SKILL.md:9 states exit code 3, which no exit the inventory reads gives, and a "
                    "script the skill reaches exits with a code the inventory cannot read; give that exit an int "
                    "literal, or a constant bound to one in the script, a script beside it, or ejryan89-skill-core's, "
                    "and end a Bash script on an exit given digits, without errexit, a bare exit, or an exec; "
                    f"see {RESULTS_DOC}",
                    "skills/spaced/scripts/widget.py:4 prints a line starting DONE, which skills/spaced/SKILL.md never "
                    f"names; name it where the agent acts on it, or say why the agent need not; see {RESULTS_DOC}",
                ],
                status_line_problems(root),
            )

    def test_status_line_policy_fails_a_stated_code_as_absent_past_an_unread_exit_the_skill_does_not_reach(
        self,
    ) -> None:
        # Any unread exit of any script read, ejryan89-skill-core's included, turned each stated code no read exit
        # gives into EXIT_UNREAD, so an unread exit in a core module no script of the skill imports hid a code no
        # script exits with.
        script = "import sys\n\nsys.exit(4)\n"
        helper = "import sys\n\ndef stop(code):\n    sys.exit(code)\n"
        run = '---\nname: {0}\n---\n\n```bash\npython -B "${{CLAUDE_SKILL_DIR}}/scripts/widget.py"\n```\n\n{1}\n'
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deploy-meta/reach.json": "{}",
                    "skills/ejryan89-skill-core/scripts/helper.py": helper,
                    "skills/reach/scripts/widget.py": script,
                    "skills/reach/SKILL.md": run.format("reach", "It exits 3 when the plan is stale."),
                },
            )
            self.assertEqual(
                [
                    "skills/reach/SKILL.md:9 states exit code 3, which no script the skill reaches exits with; "
                    f"see {RESULTS_DOC}"
                ],
                status_line_problems(root, [root / "skills" / "reach" / "SKILL.md"]),
            )

    def test_a_suite_profile_names_only_the_words_its_owner_prints(self) -> None:
        # A suite profile whose condition audit-skill owns names audit-skill's words as the lines its script writes for
        # the reviewer. ejryan89-code-review-core prints none of them, so those words are held to audit-skill's own
        # scripts instead; a word in any other core file is still held to core's.
        core = "skills/ejryan89-code-review-core"
        head = "---\nname: x\n---\n\nEach `GADGET_READY` line the condition prints names a skill.\n{0}"
        tree = {
            "deploy-meta/audit-skill.json": "{}",
            "deploy-meta/ejryan89-code-review-core.json": "{}",
            "skills/ejryan89-skill-core/scripts/helper.py": "VALUE = 1\n",
            "skills/audit-skill/SKILL.md": "---\nname: audit-skill\n---\n\nIt measures.\n",
            "skills/audit-skill/scripts/measure.py": 'print("GADGET_READY demo")\n',
            f"{core}/SKILL.md": "---\nname: ejryan89-code-review-core\n---\n\nThe suite.\n",
            f"{core}/scripts/review.py": 'print("REVIEWED")\n',
            f"{core}/references/other.md": "Each `GADGET_READY` line it prints names a skill.\n",
            f"{core}/references/skill-audit/judgment.md": "Judge it.\n",
            f"{core}/references/skill-audit/delegation-and-model.md": "Delegate it.\n",
        }
        cases: tuple[tuple[str, str, list[str]], ...] = (
            ("a word the owner prints", "", []),
            (
                "a word the owner never prints",
                "Each `GADGET_GONE` line it prints names a script.\n",
                [
                    f"{core}/references/skill-audit-reviewer.md:6 names GADGET_GONE as output, which no script "
                    f"audit-skill reaches prints; see {RESULTS_DOC}"
                ],
            ),
        )
        for name, extra, expected in cases:
            with self.subTest(name), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                write_fixture_tree(root, {**tree, f"{core}/references/skill-audit-reviewer.md": head.format(extra)})
                self.assertEqual(expected, suite_profile_word_problems(root))
                self.assertEqual(
                    [
                        f"{core}/references/other.md:1 names GADGET_READY as output, which no script the skill "
                        f"reaches prints; see {RESULTS_DOC}"
                    ],
                    status_line_problems(root, [root / core / "SKILL.md"]),
                )

    def test_status_line_policy_fails_a_command_naming_a_script_that_does_not_exist(self) -> None:
        # The inventory reports a command whose script is missing as SCRIPT_MISSING, which audit-skill's SKILL.md
        # makes a MUST FIX, so the policy fails it: a shipped skill's command through ${CLAUDE_SKILL_DIR} and a
        # repository skill's from the repository root alike. The root holds a space, so a path with one is read
        # whole, and the UNPRINTED line after the missing script's is still reported.
        shipped = (
            '---\nname: gone\n---\n\n```bash\npython -B "${CLAUDE_SKILL_DIR}/scripts/gone.py"\n```\n\n'
            "It prints `GADGET_READY`.\n"
        )
        local = "---\nname: local\n---\n\n```bash\npython -B tools/no_such_tool.py\n```\n\nRun it.\n"
        with tempfile.TemporaryDirectory(prefix="a space ") as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    ".git/HEAD": "ref: refs/heads/main\n",
                    "deploy-meta/gone.json": "{}",
                    "skills/gone/SKILL.md": shipped,
                    "skills/gone/scripts/helper.py": "VALUE = 1\n",
                    ".claude/skills/local/SKILL.md": local,
                },
            )
            self.assertEqual(
                [
                    "skills/gone/SKILL.md:6 runs ${CLAUDE_SKILL_DIR}/scripts/gone.py, which does not exist, so the "
                    f"command fails on every run; correct the path or add the script; see {RESULTS_DOC}",
                    "skills/gone/SKILL.md:9 names GADGET_READY as output, which no script the skill reaches prints; "
                    f"see {RESULTS_DOC}",
                    ".claude/skills/local/SKILL.md:6 runs tools/no_such_tool.py, which does not exist, so the "
                    f"command fails on every run; correct the path or add the script; see {RESULTS_DOC}",
                ],
                status_line_problems(root),
            )

    def test_status_line_policy_fails_an_inventory_line_of_a_kind_it_does_not_read(self) -> None:
        # The audit and this policy cannot disagree only while the policy reads every kind of line the inventory's
        # status_lines gives, so a kind it does not read, such as one the inventory adds later, fails by its line
        # rather than passing unread; the line after it is still read.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            skill_md = root / "skills" / "new" / "SKILL.md"
            lines = [
                f"SCRIPT_GONE {skill_md.as_posix()} 6 scripts/gone.py",
                f"UNPRINTED {skill_md.as_posix()} 9 GADGET_READY",
            ]
            with mock.patch.object(skill_inventory, "status_lines", return_value=lines):
                problems = status_line_problems(root, [skill_md])
        self.assertEqual(
            [
                f"skills/new/SKILL.md: the audit-skill inventory reports {lines[0]!r}, a kind of status line this "
                "policy does not read, so the audit and validation would disagree on it; read it in "
                "status_line_problems as audit-skill's SKILL.md reads it",
                f"skills/new/SKILL.md:9 names GADGET_READY as output, which no script the skill reaches prints; see "
                f"{RESULTS_DOC}",
            ],
            problems,
        )

    def test_a_suite_profile_word_is_read_past_another_kind_of_line_and_from_a_path_holding_a_space(self) -> None:
        # suite_profile_word_problems reads only the UNPRINTED lines of the owner's inventory, the others being the
        # owner's own and status_line_problems' to report, so a SCRIPT_MISSING line the owner's SKILL.md gives first
        # must not end the reading; and it splits an UNPRINTED line's detail from the right, so a profile file whose
        # name holds a space is named whole, with its line.
        core = "skills/ejryan89-code-review-core"
        profile = f"{core}/references/skill audit/the reviewer.md"
        tree = {
            "skills/ejryan89-skill-core/scripts/helper.py": "VALUE = 1\n",
            "skills/audit-skill/SKILL.md": (
                '---\nname: audit-skill\n---\n\n```bash\npython -B "${CLAUDE_SKILL_DIR}/scripts/gone.py"\n```\n'
            ),
            "skills/audit-skill/scripts/measure.py": 'print("GADGET_READY demo")\n',
            profile: "---\nname: x\n---\n\nIntro.\n\nEach `GADGET_GONE` line it prints names a script.\n",
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, tree)
            owner = root / "skills" / "audit-skill"
            self.assertTrue(skill_inventory.status_lines(owner)[0].startswith("SCRIPT_MISSING "))
            with mock.patch.dict(
                skill_grants.STATUS_WORDS_ELSEWHERE, {profile: ("audit-skill", "suite:x")}, clear=True
            ):
                problems = suite_profile_word_problems(root)
        self.assertEqual(
            [f"{profile}:7 names GADGET_GONE as output, which no script audit-skill reaches prints; see {RESULTS_DOC}"],
            problems,
        )

    def test_a_suite_profile_file_that_is_missing_is_reported(self) -> None:
        core = "skills/ejryan89-code-review-core"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "skills/ejryan89-skill-core/scripts/helper.py": "VALUE = 1\n",
                    "skills/audit-skill/SKILL.md": "---\nname: audit-skill\n---\n\nIt measures.\n",
                    "skills/audit-skill/scripts/measure.py": 'print("GADGET_READY demo")\n',
                    f"{core}/references/skill-audit-reviewer.md": "Read the rules.\n",
                    f"{core}/references/skill-audit/delegation-and-model.md": "Delegate it.\n",
                },
            )
            self.assertEqual(
                [
                    f"{core}/references/skill-audit/judgment.md is a file of the suite profile suite:skill-audit and "
                    "is missing, so the words it names cannot be held to audit-skill's scripts"
                ],
                suite_profile_word_problems(root),
            )

    def test_grant_policy_fails_a_sibling_grant_that_does_not_name_its_script(self) -> None:
        sibling = 'python -B "${CLAUDE_SKILL_DIR}/../core/scripts/'
        command = f'{sibling}y.py" run'
        skills = {
            "folder": json.dumps([f"Bash({sibling}*)", f"PowerShell({sibling}*)"]),
            "named": json.dumps([f'Bash({sibling}y.py" *)', f'PowerShell({sibling}y.py" *)']),
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            files: dict[str, str] = {}
            for skill, allowed in skills.items():
                files[f"deploy-meta/{skill}.json"] = "{}"
                files[f"skills/{skill}/SKILL.md"] = (
                    f"---\nname: {skill}\nallowed-tools: {allowed}\n---\n\n```bash\n{command}\n```\n"
                )
            write_fixture_tree(root, files)
            self.assertEqual(
                [
                    f"skills/folder/SKILL.md grants {tool}({sibling}*), a sibling skill's folder rather than one "
                    f"script by name; see {GRANTS_DOC}"
                    for tool in ("Bash", "PowerShell")
                ],
                skill_grant_problems(root),
            )

    def test_grant_policy_fails_a_wildcard_that_continues_a_path(self) -> None:
        # Claude Code normalizes no path in a shell grant, so a pattern whose * continues the path before it also
        # matches scripts/../../<other skill>/scripts/<script>.py; one that ends the path first matches one script.
        own = 'python -B "${CLAUDE_SKILL_DIR}/scripts/'
        shipped = {
            "folder": f"{own}*",
            "prefix": f'{own}x*.py" *',
            "named": f'{own}x.py" *',
        }
        repository = {"glued": "python -B tools/a.py*", "spaced": "python -B tools/a.py *"}
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            files: dict[str, str] = {}
            for skill, pattern in shipped.items():
                allowed = json.dumps([f"Bash({pattern})", f"PowerShell({pattern})"])
                files[f"deploy-meta/{skill}.json"] = "{}"
                files[f"skills/{skill}/SKILL.md"] = (
                    f'---\nname: {skill}\nallowed-tools: {allowed}\n---\n\n```bash\n{own}x.py" run\n```\n'
                )
            for skill, pattern in repository.items():
                allowed = json.dumps([f"Bash({pattern})", f"PowerShell({pattern})"])
                files[f".claude/skills/{skill}/SKILL.md"] = (
                    f"---\nname: {skill}\nallowed-tools: {allowed}\n---\n\n```bash\npython -B tools/a.py\n```\n"
                )
            write_fixture_tree(root, files)

            def problems(name: str, pattern: str) -> list[str]:
                return [
                    f"{name} grants {tool}({pattern}), whose * continues a path, so it reaches every skill's scripts "
                    f"through ..; grant each script by name; see {GRANTS_DOC}"
                    for tool in ("Bash", "PowerShell")
                ]

            self.assertEqual(
                [
                    *problems("skills/folder/SKILL.md", shipped["folder"]),
                    *problems("skills/prefix/SKILL.md", shipped["prefix"]),
                ],
                skill_grant_problems(root),
            )
            self.assertEqual(
                problems(".claude/skills/glued/SKILL.md", repository["glued"]),
                skill_grant_problems(root, repository_skill_files(root), skill_grants.runs_repository_script),
            )

    def test_grant_policy_fails_a_grant_that_names_a_program_but_no_script(self) -> None:
        # A pattern that ends at a program and its switches pre-approves whatever code or subcommand its * supplies.
        own = 'python -B "${CLAUDE_SKILL_DIR}/scripts/'
        failing = {
            "interpreter": ("python *", "python x"),
            "inline": ("bash -c *", "bash -c x"),
            "command": ("pwsh -Command *", "pwsh -Command x"),
            "git": ("git *", "git x"),
        }
        passing = {
            "script": (f'{own}x.py" *', f'{own}x.py" run'),
            "subcommand": ("gh pr create *", "gh pr create --fill"),
            "exact": ("git rev-parse --show-toplevel", "git rev-parse --show-toplevel"),
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            files: dict[str, str] = {}
            for skill, (pattern, command) in {**failing, **passing}.items():
                allowed = json.dumps([f"Bash({pattern})", f"PowerShell({pattern})"])
                files[f"deploy-meta/{skill}.json"] = "{}"
                files[f"skills/{skill}/SKILL.md"] = (
                    f"---\nname: {skill}\nallowed-tools: {allowed}\n---\n\n```bash\n{command}\n```\n"
                )
            write_fixture_tree(root, files)
            self.assertEqual(
                [
                    f"skills/{skill}/SKILL.md grants {tool}({pattern}), whose text before its * names no script or "
                    f"git or gh subcommand, so it pre-approves any code the * supplies; grant each script by name; "
                    f"see {GRANTS_DOC}"
                    for skill, (pattern, _) in sorted(failing.items())
                    for tool in ("Bash", "PowerShell")
                ],
                skill_grant_problems(root),
            )

    def test_grant_policy_reads_repository_code_commands_wherever_the_body_shows_them(self) -> None:
        # A code span, or an indented, list item, blockquoted, tilde, or zsh fence, shows a command as a top-level
        # bash fence does, so a grant over a script that runs repository code fails in each.
        own = 'python -B "${CLAUDE_SKILL_DIR}/scripts/'
        handshake = f'{own}start.py" --root "<repository root>"'
        declaring = (
            'import subprocess\n\nRUNS_REPOSITORY_CODE = "starts each configured server"\nsubprocess.run(command)\n'
            f"COMMANDS_ALLOWED = {CONFIGURED}\n"
        )
        shapes = {
            "span": f"Run `{handshake}` from the root.\n",
            "indented": f"1. Start the servers:\n\n    ```bash\n    {handshake}\n    ```\n",
            "marker": f"- ```bash\n  {handshake}\n  ```\n",
            "quoted": f"> ```bash\n> {handshake}\n> ```\n",
            "tilde": f"~~~sh\n{handshake}\n~~~\n",
            "zsh": f"```zsh\n{handshake}\n```\n",
        }
        wide = json.dumps(
            [f'{tool}({own}{script}.py" *)' for script in ("audit", "start") for tool in ("Bash", "PowerShell")]
        )
        narrow = json.dumps([f'Bash({own}audit.py" *)', f'PowerShell({own}audit.py" *)'])
        audit = f'Then run `{own}audit.py" --json`.\n'
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            files: dict[str, str] = {}
            for shape, body in shapes.items():
                for grant, allowed in (("wide", wide), ("narrow", narrow)):
                    skill = f"{shape}-{grant}"
                    files[f"deploy-meta/{skill}.json"] = "{}"
                    files[f"skills/{skill}/scripts/start.py"] = declaring
                    files[f"skills/{skill}/SKILL.md"] = (
                        f"---\nname: {skill}\nallowed-tools: {allowed}\n---\n\n{body}{audit}"
                    )
            write_fixture_tree(root, files)
            found = skill_grant_problems(root)
            for shape in shapes:
                with self.subTest(shape=shape):
                    wide_problems = [line for line in found if line.startswith(f"skills/{shape}-wide/")]
                    self.assertEqual(2, len(wide_problems), found)
                    for tool, line in zip(("Bash", "PowerShell"), wide_problems, strict=True):
                        self.assertIn(f"a {tool} grant pre-approves {handshake}, which runs code from the target", line)
                    self.assertEqual([], [line for line in found if line.startswith(f"skills/{shape}-narrow/")])

    def test_grant_policy_fails_grants_that_approve_nothing_the_skill_runs(self) -> None:
        own = 'python -B "${CLAUDE_SKILL_DIR}/scripts/'
        script = f'{own}x.py" *'
        hidden = "disable-model-invocation: true\nuser-invocable: false\n"
        skills = {
            "hidden": (f'{hidden}allowed-tools: ["Read"]\n', "Use the `Read` tool."),
            "quiet": (hidden, "Imported by other skills."),
            "idle": (
                "allowed-tools: " + json.dumps([f"Bash({script})", f"PowerShell({script})"]) + "\n",
                "```bash\ngit status\n```",
            ),
            "spanned": (
                'allowed-tools: ["Bash(git rev-parse --show-toplevel)", "PowerShell(git rev-parse --show-toplevel)"]\n',
                "Confirm the target is a repository: run `git rev-parse --show-toplevel`.",
            ),
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            files: dict[str, str] = {}
            for skill, (front, body) in skills.items():
                files[f"deploy-meta/{skill}.json"] = "{}"
                files[f"skills/{skill}/SKILL.md"] = f"---\nname: {skill}\n{front}---\n\n{body}\n"
            write_fixture_tree(root, files)
            self.assertEqual(
                [
                    f"skills/hidden/SKILL.md is hidden, so no turn starts it and its allowed-tools approve nothing; "
                    f"see {GRANTS_DOC}",
                    *(
                        f"skills/idle/SKILL.md grants {tool}({script}), which matches no command in its fences or code "
                        f"spans; see {GRANTS_DOC}"
                        for tool in ("Bash", "PowerShell")
                    ),
                ],
                skill_grant_problems(root),
            )

    def test_grant_policy_fails_a_grant_over_a_script_that_runs_repository_code(self) -> None:
        own = 'python -B "${CLAUDE_SKILL_DIR}/scripts/'
        handshake = f'{own}start.py" --root "<repository root>"'
        declaring = (
            'import subprocess\n\nRUNS_REPOSITORY_CODE = "starts each configured server"\nsubprocess.run(command)\n'
            f"COMMANDS_ALLOWED = {CONFIGURED}\n"
        )
        grants = {
            "wide": json.dumps(
                [f'{tool}({own}{script}.py" *)' for script in ("audit", "start") for tool in ("Bash", "PowerShell")]
            ),
            "narrow": json.dumps([f'Bash({own}audit.py" *)', f'PowerShell({own}audit.py" *)']),
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            files: dict[str, str] = {}
            for skill, allowed in grants.items():
                files[f"deploy-meta/{skill}.json"] = "{}"
                files[f"skills/{skill}/scripts/start.py"] = declaring
                files[f"skills/{skill}/SKILL.md"] = (
                    f"---\nname: {skill}\nallowed-tools: {allowed}\n---\n\n"
                    f'```bash\n{own}audit.py" --json\n{handshake}\n```\n'
                )
            write_fixture_tree(root, files)
            self.assertEqual([], repository_code_declaration_problems(root))
            self.assertEqual(
                [
                    f"skills/wide/SKILL.md:8 a {tool} grant pre-approves {handshake}, which runs code from the "
                    f"target repository; see {GRANTS_DOC}"
                    for tool in ("Bash", "PowerShell")
                ],
                skill_grant_problems(root),
            )

    def test_repository_code_declarations_report_unresolved_aliases_and_unreadable_commands(self) -> None:
        alias_error = "cannot resolve callable alias runner; use a single binding to a known callable"
        unread = (
            "; name the program with a literal or a lookup, or state why in COMMANDS_ALLOWED; "
            'see "Commands skills may run" in docs/adding-a-skill.md'
        )
        rebound = "import os\nrunner = os.system\nrunner = None\nrunner(command)\n"
        sources = (
            (rebound, [(5, alias_error)], False),
            (
                rebound + "from os import popen as valid_start\nvalid_start(command)\n",
                [
                    (5, alias_error),
                    (7, f"cannot read the program in `command`, which the module binds to nothing it reads{unread}"),
                ],
                True,
            ),
            (
                'import subprocess\nrunner = subprocess.run\nCOMMAND = f"{program} arguments"\nrunner(COMMAND)\n',
                [(4, f"cannot read f-string command without a literal program prefix{unread}")],
                True,
            ),
        )
        for source, errors, starts_process in sources:
            with self.subTest(source=source), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                name = "skills/a/scripts/start.py"
                write_fixture_tree(root, {name: 'RUNS_REPOSITORY_CODE = "starts servers"\n' + source})
                expected = [f"{name}:{line} {error}" for line, error in errors]
                if not starts_process:
                    expected.append(
                        f"{name}: declares RUNS_REPOSITORY_CODE but starts no process; remove the declaration"
                    )
                self.assertEqual(expected, repository_code_declaration_problems(root))

    def test_repository_code_declarations_must_be_readable_and_current(self) -> None:
        declared = 'RUNS_REPOSITORY_CODE = "starts servers"\n'
        command = '["server", "--stdio"]'
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "skills/a/scripts/good.py": f"from subprocess import Popen\n\n{declared}Popen({command})\n",
                    "skills/a/scripts/bounded.py": "import bounded_process\n\n"
                    f'RUNS_REPOSITORY_CODE: str = "x"\nbounded_process.run_bounded({command}, 5)\n',
                    "skills/a/scripts/plain.py": "import json\n",
                    "skills/a/scripts/empty.py": 'import subprocess\n\nRUNS_REPOSITORY_CODE = ""\n'
                    f"subprocess.run({command})\n",
                    "skills/a/scripts/twice.py": f"import subprocess\n\n{declared}{declared}"
                    f"subprocess.run({command})\n",
                    "skills/a/scripts/nested.py": f"import subprocess\n\n\ndef f() -> None:\n    {declared}"
                    f"    subprocess.run({command})\n",
                    ".claude/skills/b/scripts/stale.py": f"import json\n\n{declared}",
                    "skills/a/scripts/unpacked.py": 'import subprocess\n\nRUNS_REPOSITORY_CODE, OTHER = "x", 1\n'
                    f"subprocess.run({command})\n",
                    "skills/a/scripts/chained.py": 'import subprocess\n\nRUNS_REPOSITORY_CODE = OTHER = "x"\n'
                    f"subprocess.run({command})\n",
                    "skills/a/scripts/augmented.py": f"import subprocess\n\n{declared}RUNS_REPOSITORY_CODE += 'y'\n"
                    f"subprocess.run({command})\n",
                },
            )
            rule = "RUNS_REPOSITORY_CODE must be one module-level assignment of a non-empty reason"
            self.assertEqual(
                [
                    ".claude/skills/b/scripts/stale.py: declares RUNS_REPOSITORY_CODE but starts no process; "
                    "remove the declaration",
                    f"skills/a/scripts/augmented.py: {rule}",
                    f"skills/a/scripts/chained.py: {rule}",
                    f"skills/a/scripts/empty.py: {rule}",
                    f"skills/a/scripts/nested.py: {rule}",
                    f"skills/a/scripts/twice.py: {rule}",
                    f"skills/a/scripts/unpacked.py: {rule}",
                ],
                repository_code_declaration_problems(root),
            )


# A script that starts a configured command states why, beside the code, for each scope that starts one.
CONFIGURED_ALLOWANCE = f"COMMANDS_ALLOWED = {CONFIGURED}\n"


@pytest.mark.parametrize(
    "source",
    [
        pytest.param('import subprocess as sp\nsp.run(f"python {script}")\n', id="subprocess under an alias"),
        pytest.param(
            f"from subprocess import Popen as start\nstart(command)\n{CONFIGURED_ALLOWANCE}", id="Popen renamed"
        ),
        pytest.param(
            f"import os as operating\noperating.system(command)\n{CONFIGURED_ALLOWANCE}", id="os under an alias"
        ),
        pytest.param(
            f"from os import popen as start\nstart(cmd=command)\n{CONFIGURED_ALLOWANCE}", id="popen by keyword"
        ),
        pytest.param(
            f"from os import system\nrunner = system\nalias = runner\nalias(command)\n{CONFIGURED_ALLOWANCE}",
            id="system through aliases",
        ),
        pytest.param(
            f"import asyncio as tasks\ntasks.create_subprocess_exec(program=program)\n{CONFIGURED_ALLOWANCE}",
            id="asyncio exec by keyword",
        ),
        pytest.param(
            f"from asyncio import create_subprocess_shell as start\nstart(cmd=command)\n{CONFIGURED_ALLOWANCE}",
            id="asyncio shell renamed",
        ),
        pytest.param(
            f"import bounded_process as bounded\nbounded.run_bounded(command, 5)\n{CONFIGURED_ALLOWANCE}",
            id="run_bounded",
        ),
        pytest.param(
            f"from bounded_process import streaming as start\nstart(command, 5)\n{CONFIGURED_ALLOWANCE}",
            id="streaming renamed",
        ),
        pytest.param('from git_client import GitClient as Client\nClient().run(["status"])\n', id="GitClient renamed"),
        pytest.param('import github_client as api\napi.GitHubClient().run(["api"])\n', id="GitHubClient by module"),
        pytest.param(
            "from github_client import GitHubClient\nclient = GitHubClient\nalias = client\nalias()\n",
            id="GitHubClient through aliases",
        ),
        pytest.param(
            "import os\n"
            "def first():\n    runner = os.system\n    runner(command)\n"
            "def second():\n    runner = os.popen\n    runner(command)\n"
            'COMMANDS_ALLOWED = {"first": "starts the configured server", "second": "reads the configured server"}\n',
            id="a runner in each of two scopes",
        ),
    ],
)
def test_repository_code_declarations_accept_process_routes_but_refuse_their_grants(
    tmp_path: Path, source: str
) -> None:
    own = 'python -B "${CLAUDE_SKILL_DIR}/scripts/'
    command = f'{own}start.py" --root "<repository root>"'
    files: dict[str, str] = {}
    for skill, scripts in (("wide", ("audit", "start")), ("narrow", ("audit",))):
        grants = json.dumps([f'{tool}({own}{script}.py" *)' for script in scripts for tool in ("Bash", "PowerShell")])
        files[f"deploy-meta/{skill}.json"] = "{}"
        files[f"skills/{skill}/scripts/start.py"] = (
            'RUNS_REPOSITORY_CODE = "starts configured repository code"\n' + source
        )
        # Starting a process alone does not make an own-script command repository code.
        files[f"skills/{skill}/scripts/audit.py"] = "import os\nos.system(command)\n"
        files[f"skills/{skill}/SKILL.md"] = (
            f'---\nname: {skill}\nallowed-tools: {grants}\n---\n\n```bash\n{own}audit.py" --check\n{command}\n```\n'
        )
    write_fixture_tree(tmp_path, files)
    assert repository_code_declaration_problems(tmp_path) == []
    assert [
        f"skills/wide/SKILL.md:8 a {tool} grant pre-approves {command}, which runs code from the "
        f"target repository; see {GRANTS_DOC}"
        for tool in ("Bash", "PowerShell")
    ] == skill_grant_problems(tmp_path)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("import subprocess\n", id="an import"),
        pytest.param("from bounded_process import run_bounded\nrunner = run_bounded\n", id="a runner never called"),
        pytest.param("from github_client import GitHubClient\nclient = GitHubClient\n", id="a client never made"),
        pytest.param("import os\nos.getenv('COMMAND')\n", id="an environment lookup"),
        pytest.param("import asyncio\nasyncio.run(main())\n", id="asyncio.run"),
        pytest.param('import shutil\nshutil.which("python")\n', id="a program lookup"),
        pytest.param('COMMAND = ["python", script]\nprint(COMMAND)\n', id="a command never run"),
        pytest.param(
            "import os\nrunner = os.system\ndef run(runner):\n    runner(command)\n", id="a parameter shadows a runner"
        ),
        pytest.param("import os\ndef run():\n    os = service\n    os.system(command)\n", id="a local shadows os"),
        pytest.param("import subprocess\ndef run(command):\n    pass\nrun(command)\n", id="a function named run"),
        pytest.param("from .os import system\nsystem(command)\n", id="a relative module named os"),
    ],
)
def test_repository_code_declarations_refuse_imports_lookups_and_shadowed_calls_without_a_process(
    tmp_path: Path, source: str
) -> None:
    name = ".claude/skills/a/scripts/stale.py"
    write_fixture_tree(tmp_path, {name: 'RUNS_REPOSITORY_CODE = "starts servers"\n' + source})
    assert [
        f"{name}: declares RUNS_REPOSITORY_CODE but starts no process; remove the declaration"
    ] == repository_code_declaration_problems(tmp_path)


# The characters str.splitlines breaks a line at and text_lines, as YAML 1.2 and CommonMark, does not.
TEXT_SEPARATORS = ("\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029")
# The characters of them YAML forbids in a stream, which the frontmatter reader refuses.
YAML_FORBIDDEN = ("\x0b", "\x0c", "\x1c", "\x1d", "\x1e")


@pytest.mark.parametrize("separator", TEXT_SEPARATORS)
def test_a_grant_is_read_from_the_frontmatter_lines_yaml_reads(separator: str, tmp_path: Path) -> None:
    parser = 'import argparse\nparser = argparse.ArgumentParser()\nparser.add_argument("--root")\n'
    grant = json.dumps(["Bash(python tools/open.py *)"])
    write_fixture_tree(
        tmp_path,
        {
            "tools/open.py": parser,
            ".claude/skills/star/SKILL.md": f"---\nname: star{separator}allowed-tools: {grant}\n---\n",
        },
    )
    if separator in YAML_FORBIDDEN:
        with pytest.raises(FrontmatterError, match=f"line 1 holds U\\+{ord(separator):04X}"):
            root_option_problems(tmp_path, repository_skill_files(tmp_path))
    else:
        assert root_option_problems(tmp_path, repository_skill_files(tmp_path)) == []


# A grant runs a repository tool by Python under any name it answers to, after any of its options, with the script's
# path spelled as either shell reads it, or as a module of the tools folder; one whose options this cannot read is
# refused when it names a tool, since that tool may be what it runs.
@pytest.mark.parametrize(
    "pattern",
    [
        pytest.param("python tools/open.py *", id="the plain form"),
        pytest.param("python3 -B tools/open.py *", id="python3"),
        pytest.param("Python3.12 -B tools/open.py *", id="a versioned name in another case"),
        pytest.param("python.exe -B tools/open.py *", id=".exe"),
        pytest.param("/usr/bin/python3 -B tools/open.py *", id="a path to the interpreter"),
        pytest.param("C:\\Python312\\python.exe -B tools/open.py *", id="a Windows path to the interpreter"),
        pytest.param("py -3 tools/open.py *", id="the launcher with a version"),
        pytest.param("python -I tools/open.py *", id="-I"),
        pytest.param("python -IB tools/open.py *", id="flags in one word"),
        pytest.param("python -W error tools/open.py *", id="an option's value as the next word"),
        pytest.param("python -Werror tools/open.py *", id="an option's value joined"),
        pytest.param("python -IW error tools/open.py *", id="a value option behind a flag"),
        pytest.param("python -IXutf8 tools/open.py *", id="a value option behind a flag, its value joined"),
        pytest.param("python -- tools/open.py *", id="after --"),
        pytest.param("python -B ./tools/open.py *", id="./tools"),
        pytest.param("python -B tools\\open.py *", id="a backslash"),
        pytest.param("python -B .\\tools\\open.py *", id=".\\tools"),
        pytest.param('python -B "tools/open.py" *', id="the script quoted"),
        pytest.param('python "-B" tools/open.py *', id="an option quoted"),
        pytest.param("python -m tools.open *", id="the tool as a module"),
        pytest.param("python -mtools.open *", id="the tool as a module joined to -m"),
        pytest.param("python -B ././tools/open.py *", id="./ twice"),
    ],
)
def test_a_grant_runs_a_tool_by_any_spelling_python_reads(pattern: str, tmp_path: Path) -> None:
    parser = 'import argparse\nparser = argparse.ArgumentParser()\nparser.add_argument("--root")\n'
    write_fixture_tree(
        tmp_path,
        {
            "tools/open.py": parser,
            ".claude/skills/star/SKILL.md": (
                f"---\nname: star\nallowed-tools: {json.dumps([f'Bash({pattern})'])}\n---\n"
            ),
        },
    )
    assert root_option_problems(tmp_path, repository_skill_files(tmp_path)) == [
        f".claude/skills/star/SKILL.md grants Bash({pattern}), whose * covers tools/open.py --root, which it does not "
        f"parse with tools.checkout.checkout_root; bound the option or grant the forms the skill runs; "
        f"see {GRANTS_DOC}"
    ]


@pytest.mark.parametrize(
    ("pattern", "problem"),
    [
        pytest.param(
            "python -Q tools/open.py *",
            "names tools/open.py after '-Q', an option of Python's this cannot read",
            id="an option Python's catalogue lacks",
        ),
        pytest.param(
            "python --frobnicate tools/open.py *",
            "names tools/open.py after '--frobnicate', an option of Python's this cannot read",
            id="a long option Python's catalogue lacks",
        ),
        pytest.param("python -c pass tools/open.py *", None, id="-c runs its program text"),
        pytest.param("python -Q tools/missing.py *", None, id="an unread option before no tool there"),
        pytest.param("python -m pytest tools/open.py *", None, id="-m starts another module"),
        pytest.param("python -B scripts/open.py *", None, id="a script outside tools"),
        pytest.param("python -B tools/missing.py *", None, id="a tool by name that is not there"),
        pytest.param("python -B tools/open.py --write", None, id="no *"),
        pytest.param(
            "node tools/open.py *",
            "names tools/open.py after 'node', a program this does not read as Python",
            id="another program",
        ),
        pytest.param(
            "env tools/open.py *",
            "names tools/open.py after 'env', a program this does not read as Python",
            id="a wrapper that runs the tool by its first line",
        ),
        pytest.param(
            "env python -B tools/open.py *",
            "names tools/open.py after 'env', a program this does not read as Python",
            id="a wrapper that runs Python",
        ),
        pytest.param(
            "uv run tools/open.py *",
            "names tools/open.py after 'uv', a program this does not read as Python",
            id="a runner's subcommand",
        ),
        pytest.param(
            "nice -n 5 tools/open.py *",
            "names tools/open.py after 'nice', a program this does not read as Python",
            id="a wrapper with an option",
        ),
        pytest.param(
            "tools/open.py *",
            "runs tools/open.py itself, by the interpreter its first line names, not as this reads Python",
            id="the tool as the program",
        ),
        pytest.param(
            "./tools/open.py *",
            "runs tools/open.py itself, by the interpreter its first line names, not as this reads Python",
            id="the tool as the program by ./",
        ),
        pytest.param("env tools/missing.py *", None, id="a wrapper before no tool there"),
        pytest.param("gh pr view *", None, id="no tool named"),
        pytest.param("gh api repos/*/pulls *", None, id="a wildcard in a word that names no .py file"),
        pytest.param("python -B *", None, id="a lone * for the script, left to NO_SCRIPT_ALLOWED"),
    ],
)
def test_a_grant_whose_tool_cannot_be_read_is_refused(pattern: str, problem: str | None, tmp_path: Path) -> None:
    parser = 'import argparse\nparser = argparse.ArgumentParser()\nparser.add_argument("--root")\n'
    write_fixture_tree(
        tmp_path,
        {
            "tools/open.py": parser,
            "scripts/open.py": parser,
            ".claude/skills/star/SKILL.md": (
                f"---\nname: star\nallowed-tools: {json.dumps([f'Bash({pattern})'])}\n---\n"
            ),
        },
    )
    expected = (
        [
            f".claude/skills/star/SKILL.md grants Bash({pattern}), whose * may cover tools/open.py --root: it "
            f"{problem}, so which script it runs is not known; grant the tool as python -B tools/open.py; "
            f"see {GRANTS_DOC}"
        ]
        if problem
        else []
    )
    assert root_option_problems(tmp_path, repository_skill_files(tmp_path)) == expected


UNDER_TOOLS = "a path under tools/ that names no one tool"
UNPLAIN = "a spelling no plain repository path is, as a wildcard, a .. step, or a segment normalising drops makes it"


# A grant that runs a path under tools/ other than one tool by name, as a subfolder spells one, or a path no plain
# repository path is, as a wildcard, a .. step, a dot segment, or a doubled slash spells one, wherever it leads, is
# refused, failing closed, since Claude Code may match the * of either to a tool whose --root it covers.
@pytest.mark.parametrize(
    ("pattern", "script", "reason"),
    [
        pytest.param("python -B tools/./open.py *", "tools/./open.py", UNPLAIN, id="a dot segment"),
        pytest.param("python -B tools//open.py *", "tools//open.py", UNPLAIN, id="a doubled slash"),
        pytest.param("python -B tools/../tools/open.py *", "tools/../tools/open.py", UNPLAIN, id="a .. step"),
        pytest.param("python -B ./tools/./open.py *", "tools/./open.py", UNPLAIN, id="./ then a dot segment"),
        pytest.param("python -B t*/open.py *", "t*/open.py", UNPLAIN, id="a wildcard in the folder"),
        pytest.param("python -B */open.py *", "*/open.py", UNPLAIN, id="a wildcard for the folder"),
        pytest.param("python -B tools/op?n.py *", "tools/op?n.py", UNPLAIN, id="a one-character wildcard"),
        pytest.param("python -B tools/[o]pen.py *", "tools/[o]pen.py", UNPLAIN, id="a bracket wildcard"),
        pytest.param("python -m t*.open *", "t*/open.py", UNPLAIN, id="a wildcard in a module"),
        pytest.param(
            "python -B scripts/../tools/open.py *",
            "scripts/../tools/open.py",
            UNPLAIN,
            id="a .. step from another folder",
        ),
        pytest.param("python -B tools/sub/open.py *", "tools/sub/open.py", UNDER_TOOLS, id="a subfolder"),
        pytest.param("python -m tools.sub.open *", "tools/sub/open.py", UNDER_TOOLS, id="a subfolder's module"),
        pytest.param("python -B tools *", "tools", UNDER_TOOLS, id="the folder"),
    ],
)
def test_a_grant_of_a_path_that_names_no_one_tool_is_refused(
    pattern: str, script: str, reason: str, tmp_path: Path
) -> None:
    parser = 'import argparse\nparser = argparse.ArgumentParser()\nparser.add_argument("--root")\n'
    write_fixture_tree(
        tmp_path,
        {
            "tools/open.py": parser,
            "tools/sub/open.py": parser,
            ".claude/skills/star/SKILL.md": (
                f"---\nname: star\nallowed-tools: {json.dumps([f'Bash({pattern})'])}\n---\n"
            ),
        },
    )
    assert root_option_problems(tmp_path, repository_skill_files(tmp_path)) == [
        f".claude/skills/star/SKILL.md grants Bash({pattern}), whose * may cover {script} --root: it runs {script}, "
        f"{reason}, so which script it runs is not known; grant the tool as python -B tools/<name>.py; "
        f"see {GRANTS_DOC}"
    ]


# A grant whose start this does not read names a tool by a spelling no plain repository path is, so it is refused
# whether or not a tool is there, since the * may match it to one.
@pytest.mark.parametrize(
    ("pattern", "named", "problem"),
    [
        pytest.param(
            "env python -B t*/open.py *",
            "t*/open.py",
            "names t*/open.py after 'env', a program this does not read as Python",
            id="a wrapper before a wildcard",
        ),
        pytest.param(
            "python -Q tools/./open.py *",
            "tools/./open.py",
            "names tools/./open.py after '-Q', an option of Python's this cannot read",
            id="an unread option before a dot segment",
        ),
        pytest.param(
            "nice -n 5 scripts/../tools/open.py *",
            "scripts/../tools/open.py",
            "names scripts/../tools/open.py after 'nice', a program this does not read as Python",
            id="a wrapper before a .. step",
        ),
    ],
)
def test_an_unread_grant_naming_a_tool_by_no_plain_path_is_refused(
    pattern: str, named: str, problem: str, tmp_path: Path
) -> None:
    write_fixture_tree(
        tmp_path,
        {".claude/skills/star/SKILL.md": f"---\nname: star\nallowed-tools: {json.dumps([f'Bash({pattern})'])}\n---\n"},
    )
    assert root_option_problems(tmp_path, repository_skill_files(tmp_path)) == [
        f".claude/skills/star/SKILL.md grants Bash({pattern}), whose * may cover {named} --root: it {problem}, so "
        f"which script it runs is not known; grant the tool as python -B tools/<name>.py; see {GRANTS_DOC}"
    ]


# A repository skill's command runs the repository's own tool or test by the same reading, so a grant must cover it.
@pytest.mark.parametrize(
    ("command", "own"),
    [
        pytest.param("python -B tools/b.py", True, id="the plain form"),
        pytest.param("python3 -B tools/b.py", True, id="python3"),
        pytest.param("python -I tools/b.py", True, id="-I"),
        pytest.param("python -B ./tools/b.py", True, id="./tools"),
        pytest.param("python -B tools\\b.py", True, id="a backslash"),
        pytest.param("py -3 tests/b.py", True, id="the launcher, a test"),
        pytest.param("python -m tools.b", True, id="the tool as a module"),
        pytest.param("python -Q tools/b.py", True, id="an option this cannot read, failing closed"),
        pytest.param("python -c pass", False, id="-c"),
        pytest.param("python -m pytest tests/b.py", False, id="-m starts another module"),
        pytest.param("python -B scripts/b.py", False, id="a script outside tools and tests"),
        pytest.param("gh pr view", False, id="not Python"),
        pytest.param("env python -B tools/b.py", False, id="a wrapper, a stated limit that fails safe"),
        pytest.param("uv run python tools/b.py", False, id="a runner, a stated limit that fails safe"),
        pytest.param("python", False, id="Python alone"),
        pytest.param("python -m", False, id="-m as the last word"),
        pytest.param("python --", False, id="-- as the last word"),
        pytest.param("python -B scripts/../tools/b.py", True, id="a .. step into tools, failing closed"),
        pytest.param("python -B t*/b.py", True, id="a wildcard, failing closed"),
        pytest.param("python -B tools/./b.py", True, id="a dot segment"),
        pytest.param("python -Q scripts/../tools/b.py", True, id="an unread option before a .. step"),
    ],
)
def test_a_repository_skill_command_runs_its_own_tool_by_any_spelling(command: str, own: bool) -> None:
    assert bool(skill_grants.runs_repository_script(command)) is own
