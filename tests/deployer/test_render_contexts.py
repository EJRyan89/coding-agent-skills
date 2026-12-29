from __future__ import annotations

import json
import os
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import private_folder
from harness import DEPLOY_COMMAND  # importing harness also puts the repository root on sys.path for deployer
from markdown_sections import EXECUTABLE_FENCES, FENCE_LANGUAGES, find_fences

from deployer import hashing, platform_support, render
from deployer.errors import DeployError, SourceRefusal

# Where a unit test of the checks says they run; nothing is written there.
WORKSPACE = Path("C:/work")
# Prints, for each quote a PowerShell string opens with, the UTF-16 code units that string does not keep, as the parser
# itself reads a value holding one: it ends the string, or opens an expansion or an escape.
POWERSHELL_BREAKS_PROBE = """
$parser = [System.Management.Automation.Language.Parser]
foreach ($quote in [char]0x27, [char]0x22) {
    $broken = foreach ($code in 1..0xFFFF) {
        $value = 'a' + [char]$code + 'b'
        $tokens = $errors = $null
        $null = $parser::ParseInput($quote + $value + $quote, [ref]$tokens, [ref]$errors)
        $kept = -not $errors.Count -and $tokens.Count -eq 2 -and -not $tokens[0].NestedTokens
        if (-not ($kept -and [string]::Equals($tokens[0].Value, $value))) { '{0:x4}' -f $code }
    }
    [Console]::Out.WriteLine($broken -join ' ')
}
"""
# A rendered script ShellCheck flags on its second line.
FLAGGED_SCRIPT = b"#!/usr/bin/env bash\ncd $1\n"


class SubstitutionContextTests(unittest.TestCase):
    def test_a_value_a_context_refuses_names_where_to_change_it(self) -> None:
        # A configured value is answered again with configure; a derived one names where the deployer derives it.
        for key, step in (
            ("REPOS_ROOT", f"Run '{DEPLOY_COMMAND} configure' to give REPOS_ROOT a value without it."),
            ("HOME", "Skills cannot be deployed into a home folder whose path has other characters."),
            ("SOURCE_ROOT", "Move the checkout to a path without other characters, then deploy from there."),
        ):
            with self.subTest(key=key), self.assertRaises(DeployError) as raised:
                render.render_file("s/run.sh", f'echo "{{{{{key}}}}}"\n'.encode(), {key: 'a"b'})
            self.assertEqual(
                (
                    f"ERROR: Variable {key} cannot be safely substituted into s/run.sh (shell context): value contains "
                    "'\"'",
                    step,
                ),
                raised.exception.lines,
            )

    def test_each_adapter_frontmatter_refusal_names_the_change_to_skill_md(self) -> None:
        long = "x" * 1025
        for rendered, first, step in (
            (
                b"---\nname: alpha\n---\n\nBody\n",
                "ERROR: Skill 'alpha' has no description for its runtime adapter",
                'Give skills/alpha/SKILL.md a description; see "Description" in docs/adding-a-skill.md.',
            ),
            (
                f"---\nname: alpha\ndescription: {long}\n---\n\nBody\n".encode(),
                "ERROR: Skill 'alpha' description is 1025 characters; runtime adapters allow at most 1024",
                'Shorten the description in skills/alpha/SKILL.md; see "Description" in docs/adding-a-skill.md.',
            ),
            (
                b"---\nname: alpha\ndescription: \xff\n---\n",
                "ERROR: Skill 'alpha' frontmatter cannot be read: ",
                'Correct the frontmatter of skills/alpha/SKILL.md; see "Files" in docs/adding-a-skill.md.',
            ),
        ):
            with self.subTest(first=first), self.assertRaises(DeployError) as raised:
                render._adapter_frontmatter("alpha", rendered)
            self.assertEqual(2, len(raised.exception.lines), raised.exception.lines)
            self.assertTrue(raised.exception.lines[0].startswith(first), raised.exception.lines)
            self.assertEqual(step, raised.exception.lines[1])

    def test_json_values_are_escaped_inside_strings(self) -> None:
        rendered = render.render_file("s/config.json", b'{"root": "{{X}}"}', {"X": 'a"b\\c'})
        self.assertEqual({"root": 'a"b\\c'}, json.loads(rendered))

    def test_json_token_outside_a_string_must_still_parse(self) -> None:
        with self.assertRaisesRegex(DeployError, "Rendered JSON validation failed: s/config.json"):
            render.render_file("s/config.json", b'{"root": {{X}}}', {"X": "value"})

    def test_rendered_json_that_repeats_a_key_or_holds_nan_is_refused(self) -> None:
        for template in (b'{"root": "{{X}}", "root": 1}', b'{"root": "{{X}}", "other": NaN}'):
            with self.subTest(template=template), self.assertRaisesRegex(DeployError, "Rendered JSON validation"):
                render.render_file("s/config.json", template, {"X": "value"})

    def test_toml_token_outside_a_string_must_still_parse(self) -> None:
        # The parser's own reason closes the line, so it is taken from the parser rather than pinned to one release.
        with self.assertRaises(tomllib.TOMLDecodeError) as parsed:
            tomllib.loads("root = value\n")
        with self.assertRaises(DeployError) as caught:
            render.render_file("s/config.toml", b"root = {{X}}\n", {"X": "value"})
        self.assertEqual(
            (
                f"ERROR: Rendered TOML validation failed: s/config.toml: {parsed.exception}",
                'Correct that file in the source so it parses with its tokens substituted; see "Template values" in '
                "docs/adding-a-skill.md.",
            ),
            caught.exception.lines,
        )

    def test_toml_values_are_escaped_and_parsed(self) -> None:
        rendered = render.render_file("s/config.toml", b'root = "{{X}}"\n', {"X": 'C:/a "b"'})
        self.assertIn(b'root = "C:/a \\"b\\""', rendered)

    def test_shell_powershell_python_and_yaml_reject_unsafe_characters(self) -> None:
        cases = {
            "s/run.sh": "a'b",
            "s/run.ps1": "a$b",
            "s/tool.py": 'a"b',
            "s/config.yml": "a: b",
        }
        for logical, value in cases.items():
            with self.subTest(logical=logical), self.assertRaisesRegex(DeployError, "cannot be safely substituted"):
                render.render_file(logical, b"value {{X}}\n", {"X": value})

    def run_pwsh(self, *arguments: str) -> str:
        pwsh = platform_support.find_pwsh(os.environ.get("PATH", ""))
        if pwsh is None:
            self.fail("PowerShell 7 is a validation prerequisite")
        result = platform_support.run_tool([pwsh, "-NoLogo", "-NoProfile", "-NonInteractive", *arguments])
        self.assertEqual(0, result.returncode, result.output)
        return result.output

    def test_every_character_powershell_does_not_keep_in_a_string_is_refused_in_powershell(self) -> None:
        output = self.run_pwsh("-Command", POWERSHELL_BREAKS_PROBE)
        single, double = ({chr(int(code, 16)) for code in line.split()} for line in output.splitlines())
        # Pinned apart from the renderer's set, so a probe that finds nothing cannot pass.
        self.assertEqual(set("'\u2018\u2019\u201a\u201b"), single)
        self.assertEqual(set('"$`\u201c\u201d\u201e'), double)
        for character in sorted(single | double):
            for logical, template in (
                ("s/run.ps1", "Write-Output '{{X}}'\n"),
                ("s/SKILL.md", '```powershell\nWrite-Output "{{X}}"\n```\n'),
            ):
                with self.subTest(character=ascii(character), logical=logical):
                    with self.assertRaises(DeployError) as raised:
                        render.render_file(logical, template.encode(), {"X": f"a{character}b"})
                    self.assertEqual(
                        f"ERROR: Variable X cannot be safely substituted into {logical} (powershell context): value "
                        f"contains {character!r}",
                        raised.exception.lines[0],
                    )

    def test_a_powershell_value_with_spaces_arrives_whole_and_one_that_ends_its_string_is_refused(self) -> None:
        template = "Write-Output '{{X}}'\nWrite-Output \"{{X}}\"\n"
        kept = "My Repos (work) & co; a, b"
        with tempfile.TemporaryDirectory() as temporary:
            script = Path(temporary) / "run.ps1"
            options = ("-ExecutionPolicy", "Bypass", "-File", str(script))
            script.write_bytes(render.render_file("s/run.ps1", template.encode(), {"X": kept}))
            self.assertEqual([kept, kept], self.run_pwsh(*options).splitlines())
            for opened, closed in (("\u2019", "\u2018"), ("\u201d", "\u201c")):
                value = f"a{closed}; Write-Output INJECTED; {opened}b"
                with self.subTest(value=ascii(value)):
                    # Substituted as it is, the value ends its string and runs as a command.
                    script.write_bytes(template.replace("{{X}}", value).encode())
                    self.assertIn("INJECTED", self.run_pwsh(*options).splitlines())
                    with self.assertRaisesRegex(DeployError, "cannot be safely substituted into s/run.ps1"):
                        render.render_file("s/run.ps1", template.encode(), {"X": value})

    def test_a_typographic_quote_is_kept_where_the_language_keeps_it(self) -> None:
        for logical in ("s/run.sh", "s/tool.py", "s/config.yml"):
            with self.subTest(logical=logical):
                value = "a\u2019b\u201cc"
                self.assertEqual(f'x "{value}"\n'.encode(), render.render_file(logical, b'x "{{X}}"\n', {"X": value}))

    def test_markdown_applies_fence_context_and_leaves_prose_raw(self) -> None:
        prose = render.render_file("s/SKILL.md", b"Owner: {{X}}\n", {"X": "O'Brien"})
        self.assertEqual(b"Owner: O'Brien\n", prose)
        with self.assertRaisesRegex(DeployError, r"\(shell context\)"):
            render.render_file("s/SKILL.md", b"```bash\necho {{X}}\n```\n", {"X": "O'Brien"})
        json_block = render.render_file("s/SKILL.md", b'```json\n{"a": "{{X}}"}\n```\n', {"X": 'q"'})
        self.assertIn(b'{"a": "q\\""}', json_block)

    def test_markdown_frontmatter_takes_the_yaml_context(self) -> None:
        skill = b'---\nname: s\ndescription: "Sweep {{X}}"\n---\n\nUnder {{X}}\n'
        rendered = render.render_file("s/SKILL.md", skill, {"X": "C:/My Repos (work)"})
        self.assertEqual(
            b'---\nname: s\ndescription: "Sweep C:/My Repos (work)"\n---\n\nUnder C:/My Repos (work)\n', rendered
        )
        with self.assertRaisesRegex(DeployError, r"s/SKILL\.md \(yaml context\)"):
            render.render_file("s/SKILL.md", skill, {"X": 'C:/a"b'})
        self.assertEqual(
            b'---\nUnder "q"\n',
            render.render_file("s/notes.md", b"---\nUnder {{X}}\n", {"X": '"q"'}),
            "an opening rule that is never closed is not frontmatter",
        )

    def test_an_interpreter_outside_its_fixed_set_is_refused_wherever_it_would_render(self) -> None:
        # The configuration refuses such a value first; this holds render's own refusal, in contexts that would
        # otherwise escape it, accept it, or leave it raw.
        cases = {
            "s/SKILL.md": b"Run {{PYTHON}} -V\n",
            "s/run.sh": b"{{PYTHON}} -V\n",
            "s/run.ps1": b"{{PYTHON}} -V\n",
            "s/tool.py": b'PYTHON = "{{PYTHON}}"\n',
            "s/config.json": b'{"python": "{{PYTHON}}"}',
            "s/config.toml": b'python = "{{PYTHON}}"\n',
            "s/notes.txt": b"{{PYTHON}}\n",
        }
        for logical, content in cases.items():
            for value in ("pythonw", "py", ""):
                with self.subTest(logical=logical, value=value), self.assertRaises(DeployError) as raised:
                    render.render_file(logical, content, {"PYTHON": value})
                self.assertEqual(
                    (
                        f"ERROR: Variable PYTHON cannot be substituted into {logical}: {value!r} is not one of "
                        "python, python3",
                        "This platform's Python command is not one the deployer renders.",
                    ),
                    raised.exception.lines,
                )
        for value in ("python", "python3"):
            with self.subTest(value=value):
                self.assertEqual(
                    f"{value} -V\n".encode(), render.render_file("s/run.sh", b"{{PYTHON}} -V\n", {"PYTHON": value})
                )

    def test_undeclared_tokens_and_unknown_suffixes_are_left_untouched(self) -> None:
        self.assertEqual(b"{{Y}}", render.render_file("s/a.md", b"{{Y}}", {"X": "v"}))
        self.assertEqual(b"{{X}}", render.render_file("s/image.bin", b"{{X}}", {"X": "v"}))


class FenceTests(unittest.TestCase):
    """ejryan89-skill-core's fence reader as rendering and ShellCheck extraction read it: its forms, and each fence's
    context."""

    def fences(self, text: str) -> list[tuple[int, int | None, str, str]]:
        return [
            (fence.opener, fence.closer, fence.language, render.fence_context(fence))
            for fence in find_fences(text.split("\n"))
        ]

    def test_backtick_and_tilde_fences_follow_commonmark(self) -> None:
        cases = {
            "three backticks": ("```bash\necho\n```", [(0, 2, "bash", "shell")]),
            "tilde fence": ("~~~bash\necho\n~~~", [(0, 2, "bash", "shell")]),
            "closer longer than the opener": ("```sh\necho\n`````", [(0, 2, "sh", "shell")]),
            "four backticks hold a three-backtick line": (
                "````markdown\n```bash\necho\n```\n````",
                [(0, 4, "markdown", "text")],
            ),
            "a tilde closer does not close a backtick fence": ("```text\n~~~\n```", [(0, 2, "text", "text")]),
            "a tilde fence's info may hold backticks": ("~~~bash `x`\necho\n~~~", [(0, 2, "bash", "shell")]),
            "a backtick line with a backtick in its info is inline code": ("```a`b```\nprose", []),
            "a closer with info is not a closer": ("```text\n```bash\n```", [(0, 2, "text", "text")]),
            "an unclosed fence runs to the end": ("```bash\necho", [(0, None, "bash", "shell")]),
            "an indented fence inside a list item": ("1. Run:\n   ```bash\n   echo\n   ```", [(1, 3, "bash", "shell")]),
            "a fence on a list item's marker line": ("- ```bash\n  echo\n  ```", [(0, 2, "bash", "shell")]),
            "a fence in a blockquote": ("> ```bash\n> echo\n> ```\nprose", [(0, 2, "bash", "shell")]),
            "two fences": (
                "```bash\na\n```\ntext\n~~~ps1\nb\n~~~",
                [(0, 2, "bash", "shell"), (4, 6, "ps1", "powershell")],
            ),
        }
        for name, (text, expected) in cases.items():
            with self.subTest(case=name):
                self.assertEqual(expected, self.fences(text))

    def test_a_tilde_bash_fence_is_substituted_as_shell(self) -> None:
        with self.assertRaisesRegex(DeployError, r"\(shell context\)"):
            render.render_file("s/SKILL.md", b"~~~bash\necho {{X}}\n~~~\n", {"X": "O'Brien"})
        self.assertEqual(
            b"~~~text\necho O'Brien\n~~~\n",
            render.render_file("s/SKILL.md", b"~~~text\necho {{X}}\n~~~\n", {"X": "O'Brien"}),
        )

    def test_every_executable_label_takes_its_languages_context_and_no_other_label_does(self) -> None:
        expected = {
            **dict.fromkeys(("bash", "sh", "shell", "console", "zsh", "ksh", "dash"), "shell"),
            **dict.fromkeys(("powershell", "pwsh", "ps1"), "powershell"),
            **dict.fromkeys(("python", "python3", "py"), "python"),
            "fish": "fish",
            **dict.fromkeys(("cmd", "bat", "batch"), "cmd"),
            **dict.fromkeys(("javascript", "js", "node", "mjs", "cjs"), "javascript"),
            **dict.fromkeys(("typescript", "ts"), "typescript"),
        }
        self.assertEqual(set(expected), set(EXECUTABLE_FENCES))
        for label, context in expected.items():
            with self.subTest(label=label):
                self.assertEqual([(0, 2, label.upper(), context)], self.fences(f"```{label.upper()}\necho\n```"))
        self.assertEqual([(0, 2, "markdown", "text")], self.fences("```markdown\necho\n```"))
        self.assertEqual(set(FENCE_LANGUAGES), render.ESCAPED_LANGUAGES | render.UNESCAPED_CONTEXTS)

    def test_another_name_for_bash_or_python_holds_a_token_to_that_languages_unsafe_characters(self) -> None:
        for label, context, value in (
            ("zsh", "shell", "O'Brien"),
            ("ksh", "shell", "a$b"),
            ("dash", "shell", "a`b"),
            ("console", "shell", "a\\b"),
            ("py", "python", 'a"b'),
            ("python3", "python", "a\\b"),
        ):
            with self.subTest(label=label), self.assertRaisesRegex(DeployError, rf"\({context} context\)"):
                render.render_file("s/SKILL.md", f"```{label}\necho '{{{{X}}}}'\n```\n".encode(), {"X": value})
        self.assertEqual(
            b"```py\nprint('C:/My Repos (work)')\n```\n",
            render.render_file("s/SKILL.md", b"```py\nprint('{{X}}')\n```\n", {"X": "C:/My Repos (work)"}),
        )

    def test_a_token_in_a_fence_of_a_language_with_no_known_escaping_is_refused_whatever_its_value(self) -> None:
        for label, context in (
            ("cmd", "cmd"),
            ("bat", "cmd"),
            ("batch", "cmd"),
            ("fish", "fish"),
            ("js", "javascript"),
            ("node", "javascript"),
            ("ts", "typescript"),
        ):
            with self.subTest(label=label), self.assertRaises(DeployError) as raised:
                render.render_file("s/SKILL.md", f'```{label}\necho "{{{{X}}}}"\n```\n'.encode(), {"X": "plain"})
            self.assertEqual(
                (
                    "ERROR: Variable X cannot be substituted into s/SKILL.md: the deployer knows no escaping for a "
                    f"{context} fence",
                    "Write the example in a Bash, PowerShell, or Python fence.",
                ),
                raised.exception.lines,
            )
        fence = b"```cmd\necho %CD%\n```\n"
        self.assertEqual(
            fence + b"Under plain\n", render.render_file("s/SKILL.md", fence + b"Under {{X}}\n", {"X": "plain"})
        )

    def test_a_token_in_a_fence_under_a_label_the_deployer_does_not_know_is_refused_whatever_its_value(self) -> None:
        # Other names a reader may run as a shell, PowerShell, Python, or a batch file, an invented label, and none.
        for label in ("shell-script", "posh", "envrc", "shellsession", "py3", "dosbatch", "winbatch", "frob", ""):
            for value in ("plain", 'C:/a" ; echo pwned ; "'):
                with self.subTest(label=label, value=value):
                    with self.assertRaises(DeployError) as raised:
                        render.render_file("s/SKILL.md", f'```{label}\ncd "{{{{X}}}}"\n```\n'.encode(), {"X": value})
                    self.assertEqual(
                        (
                            "ERROR: Variable X cannot be substituted into s/SKILL.md: the deployer does not know its "
                            "fence's label, so it cannot tell whether the fence is run",
                            "Label the fence bash, powershell, or python if it holds commands, or text if it does not.",
                        ),
                        raised.exception.lines,
                    )
        fence = b"```posh\nGet-Item .\n```\n"
        self.assertEqual(
            fence + b"Under plain\n", render.render_file("s/SKILL.md", fence + b"Under {{X}}\n", {"X": "plain"})
        )

    def test_a_token_in_a_fence_labelled_as_text_renders_unchanged(self) -> None:
        for label in ("text", "TXT", "plaintext", "markdown", "md"):
            with self.subTest(label=label):
                self.assertEqual(
                    f"~~~{label}\necho O'Brien\n~~~\n".encode(),
                    render.render_file("s/SKILL.md", f"~~~{label}\necho {{{{X}}}}\n~~~\n".encode(), {"X": "O'Brien"}),
                )
                self.assertEqual([(0, 2, label, "text")], self.fences(f"```{label}\necho\n```"))
        for label in ("posh", "shell-script", ""):
            with self.subTest(label=label):
                self.assertEqual([(0, 2, label, "unknown")], self.fences(f"```{label}\necho\n```"))

    def test_an_inner_three_backtick_line_stays_in_a_four_backtick_fence(self) -> None:
        text = b"````text\n```bash\necho {{X}}\n```\n````\n"
        self.assertIn(b"echo O'Brien", render.render_file("s/SKILL.md", text, {"X": "O'Brien"}))

    def test_shellcheck_extraction_uses_the_same_detector(self) -> None:
        markdown = "~~~bash\necho one\n~~~\n\n````text\n```bash\necho never\n```\n````\n\n```sh\necho two\n`````\n"
        with tempfile.TemporaryDirectory() as workspace:
            staged = render.Staged(skills={"s": {"SKILL.md": markdown.encode("utf-8")}})
            units = render._extract_units(staged, Path(workspace))
            self.assertEqual(["s/SKILL.md block 1", "s/SKILL.md block 2"], [unit.origin for unit in units])
            bodies = [
                (Path(workspace) / unit.name).read_text(encoding="utf-8").removeprefix(render.SHELLCHECK_HEADER)
                for unit in units
            ]
        self.assertEqual(["echo one\n", "echo two\n"], bodies)

    def test_a_blockquoted_shell_fence_is_substituted_as_shell_and_extracted_without_its_markers(self) -> None:
        with self.assertRaisesRegex(DeployError, r"\(shell context\)"):
            render.render_file("s/SKILL.md", b"> ```bash\n> echo {{X}}\n> ```\n", {"X": "O'Brien"})
        with tempfile.TemporaryDirectory() as workspace:
            staged = render.Staged(skills={"s": {"SKILL.md": b"> ```bash\n> echo one\n>  echo two\n> ```\n"}})
            units = render._extract_units(staged, Path(workspace))
            body = (Path(workspace) / units[0].name).read_text(encoding="utf-8").removeprefix(render.SHELLCHECK_HEADER)
        self.assertEqual("echo one\n echo two\n", body)

    def test_an_indented_shell_fence_is_extracted_as_commonmark_gives_its_content(self) -> None:
        # A list item's fence loses the item's indentation, so its here-document closes at its delimiter and the
        # command after it is checked as a command, as a model given the fence runs it.
        markdown = b"1. Run:\n\n   ```bash\n   cat <<EOF\n     body\n   EOF\n   echo after\n   ```\n"
        with tempfile.TemporaryDirectory() as workspace:
            staged = render.Staged(skills={"s": {"SKILL.md": markdown}})
            units = render._extract_units(staged, Path(workspace))
            bodies = [
                (Path(workspace) / unit.name).read_text(encoding="utf-8").removeprefix(render.SHELLCHECK_HEADER)
                for unit in units
            ]
        self.assertEqual(["cat <<EOF\n  body\nEOF\necho after\n"], bodies)

    def test_a_fence_after_a_lone_cr_is_substituted_and_extracted_as_shell(self) -> None:
        # CommonMark ends a line at a lone CR, so the fence opens on its own line and its body takes the shell context.
        with self.assertRaisesRegex(DeployError, r"\(shell context\)"):
            render.render_file("s/SKILL.md", b"Intro\r```bash\recho {{X}}\r```\r", {"X": "O'Brien"})
        with tempfile.TemporaryDirectory() as workspace:
            staged = render.Staged(skills={"s": {"SKILL.md": b"Intro\r```bash\recho one\r```\r"}})
            units = render._extract_units(staged, Path(workspace))
            bodies = [
                (Path(workspace) / unit.name).read_text(encoding="utf-8").removeprefix(render.SHELLCHECK_HEADER)
                for unit in units
            ]
        self.assertEqual(["echo one\n"], bodies)

    def test_a_line_a_lone_cr_moves_out_of_a_fence_or_frontmatter_keeps_its_line_feed_reading_s_checks(self) -> None:
        # A reader that ends a line at LF alone still reads the line after the lone CR as code, so the value is checked
        # in both contexts, and refused where either refuses it or the two render it differently.
        for content, value, refusal in (
            (b"```bash\necho hi\r```\ncd '{{X}}'\n```\n", "/home/you/o'brien/repos", r"\(shell context\)"),
            (b"```powershell\nWrite-Output hi\r```\nWrite-Output '{{X}}'\n```\n", "a'b", r"\(powershell context\)"),
            (b'```json\n{}\r```\n{"a": "{{X}}"}\n```\n', 'q"', "the two render it differently"),
        ):
            with self.subTest(content=content), self.assertRaisesRegex(DeployError, refusal):
                render.render_file("s/SKILL.md", content, {"X": value})

    def test_a_value_both_readings_render_alike_is_substituted_once(self) -> None:
        content = b'```json\n{}\r```\n{"a": "{{X}}"}\n```\n'
        self.assertEqual(content.replace(b"{{X}}", b"plain"), render.render_file("s/SKILL.md", content, {"X": "plain"}))

    def test_a_shell_fence_either_reading_finds_is_extracted_once(self) -> None:
        # CommonMark closes the fence at the lone CR; a reader ending lines at LF alone reads on to the next fence line.
        content = b"```bash\necho hi\r```\necho done\n```\n"
        with tempfile.TemporaryDirectory() as workspace:
            staged = render.Staged(skills={"s": {"SKILL.md": content, "T.md": b"```bash\r\necho one\r\n```\r\n"}})
            units = render._extract_units(staged, Path(workspace))
            bodies = [
                (Path(workspace) / unit.name).read_bytes().decode().removeprefix(render.SHELLCHECK_HEADER)
                for unit in units
            ]
        self.assertEqual(["s/SKILL.md block 1", "s/SKILL.md block 2", "s/T.md block 1"], [u.origin for u in units])
        self.assertEqual(["echo hi\n", "echo hi\r```\necho done\n", "echo one\n"], bodies)

    def test_frontmatter_a_lone_cr_breaks_is_refused_naming_its_line(self) -> None:
        # YAML and Claude Code end a frontmatter line at a lone CR, but Codex reads no frontmatter there, so the file
        # is refused whatever its values, rather than rendered as one runtime reads it.
        for content, number in (
            (b"---\rname: {{X}}\r---\rBody\r", 1),
            (b"---\nname: s\r---\rdescription: {{X}}\n---\nBody\n", 2),
            (b"---\nname: {{X}}\n---\rBody\n", 3),
        ):
            with self.subTest(content=content), self.assertRaises(DeployError) as refused:
                render.render_file("s/SKILL.md", content, {"X": "plain"})
            self.assertEqual(
                (
                    f"ERROR: s/SKILL.md cannot be read alike by every runtime: frontmatter line {number} ends with a "
                    "carriage return alone, which Codex does not read as a line break; end the line with LF or CRLF",
                    "End each line of the source with LF or CRLF, not a lone CR, then retry.",
                ),
                tuple(refused.exception.lines),
            )

    def test_each_rendered_line_keeps_the_break_it_was_written_with(self) -> None:
        source = b"---\r\nname: s\n---\nA {{X}}\r\n```bash\recho {{X}}\n```\rlast {{X}}"
        rendered = render.render_file("s/SKILL.md", source, {"X": "plain"})
        self.assertEqual(b"---\r\nname: s\n---\nA plain\r\n```bash\recho plain\n```\rlast plain", rendered)

    def test_a_shell_fence_a_lone_cr_leaves_open_is_refused_naming_what_the_lone_cr_did(self) -> None:
        # Each fence is never closed for a reader ending lines at LF alone. The refusal says whether the lone CR ends a
        # line that closes it, or one that opens a fence CommonMark reads instead.
        closes = (
            "ERROR: A Bash code fence in s/SKILL.md is closed only where a lone carriage return ends a line: a reader "
            "that ends a line at a line feed alone reads it as never closed"
        )
        opens = (
            "ERROR: A lone carriage return in s/SKILL.md hides or changes the line that opens a code fence: a reader "
            "that ends a line at a line feed alone reads a Bash code fence there as never closed"
        )
        for form, content, message in (
            ("the closer follows it", b"Intro\n\n```bash\necho hi\r```\n", closes),
            ("the closer ends at it", b"```bash\necho hi\n```\rAfter.\n", closes),
            ("a list item's fence ends at it", b"- ```bash\n  echo\n  ```\rAfter.\n", closes),
            ("after an earlier lone CR", b"One\rtwo\r\n\n```bash\necho hi\r```\n", closes),
            ("it hides the opener of the fence around it", b"para\r~~~\n```bash\necho hi\n~~~\n", opens),
            ("it splits the label from its opener", b"```\rbash\necho hi\n", opens),
        ):
            with self.subTest(form=form), tempfile.TemporaryDirectory() as workspace:
                with self.assertRaises(SourceRefusal) as refused:
                    render._extract_units(render.Staged(skills={"s": {"SKILL.md": content}}), Path(workspace))
                self.assertEqual((message, render.LONE_CR_REMEDY), refused.exception.lines)

    def test_an_unclosed_tilde_shell_fence_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as workspace:
            staged = render.Staged(skills={"s": {"SKILL.md": b"~~~bash\necho\n"}})
            with self.assertRaisesRegex(DeployError, "Unclosed Bash code fence in s/SKILL.md"):
                render._extract_units(staged, Path(workspace))


class WorkspaceNameTests(unittest.TestCase):
    """Bash and ShellCheck name each rendered file in their output as they were given it. A tool that writes in a code
    page, as a native Windows program may, writes a character outside ASCII in the workspace's path back as another,
    so each tool runs in the workspace and is given only an ASCII name inside it."""

    def test_each_shell_file_is_named_by_its_index_with_its_own_suffix(self) -> None:
        # The name is ASCII whatever the file's own name; two names a case-folding file system takes for one stay
        # apart; and the suffix, kept as written, tells ShellCheck the dialect.
        files = {"scripts/run.sh": b"echo run\n", "scripts/Run.SH": b"echo Run\n", "scripts/x.bash": b"echo x\n"}
        with tempfile.TemporaryDirectory() as workspace:
            units = render._extract_units(render.Staged(skills={"s": files}), Path(workspace))
            self.assertEqual(
                [
                    render.ShellUnit("files/0.SH", "s/scripts/Run.SH", False),
                    render.ShellUnit("files/1.sh", "s/scripts/run.sh", False),
                    render.ShellUnit("files/2.bash", "s/scripts/x.bash", False),
                ],
                units,
            )
            self.assertEqual(
                [b"echo Run\n", b"echo run\n", b"echo x\n"],
                [(Path(workspace) / unit.name).read_bytes() for unit in units],
            )

    def test_a_shell_file_whose_suffix_folds_to_a_shell_s_is_named_in_ascii(self) -> None:
        # A long s case-folds to s, so each file is Bash; `.sh` leaves ShellCheck asking for a shebang, as it does for
        # any suffix but `.bash` as written.
        files = {"scripts/a.\u017fh": b"echo a\n", "scripts/b.ba\u017fh": b"echo b\n", "scripts/c.BASH": b"echo c\n"}
        with tempfile.TemporaryDirectory() as workspace:
            units = render._extract_units(render.Staged(skills={"s": files}), Path(workspace))
            self.assertEqual(
                [
                    render.ShellUnit("files/0.sh", "s/scripts/a.\u017fh", False),
                    render.ShellUnit("files/1.sh", "s/scripts/b.ba\u017fh", False),
                    render.ShellUnit("files/2.BASH", "s/scripts/c.BASH", False),
                ],
                units,
            )
            self.assertEqual(
                [b"echo a\n", b"echo b\n", b"echo c\n"],
                [(Path(workspace) / unit.name).read_bytes() for unit in units],
            )

    def test_a_finding_names_its_file_whatever_encoding_the_tool_writes_paths_in(self) -> None:
        # A Windows code page, as a native program may write in, and Latin-1, as a Linux locale may give the path in.
        for encoding in ("cp1252", "latin-1"):
            with self.subTest(encoding=encoding):
                calls = self.check_in(encoding)
                for arguments, cwd in calls:
                    self.assertTrue(all(argument.isascii() for argument in arguments[1:]), arguments)
                    self.assertIsNotNone(cwd)

    def check_in(self, encoding: str) -> list[tuple[list[str], object]]:
        """Check the script with tools that write each path back in `encoding`, read as UTF-8 as run_tool decodes it,
        and return each tool's arguments and working directory."""
        calls: list[tuple[list[str], object]] = []

        def tool(arguments: list[str], _environment: object = None, **options: object) -> object:
            calls.append((arguments, options.get("cwd")))
            if arguments[1:2] == ["-n"]:
                return platform_support.ToolResult(0, "")
            echoed = [path.encode(encoding, "replace").decode("utf-8", "replace") for path in arguments[3:]]
            return platform_support.ToolResult(
                1, "".join(f"{path}:2:4: warning: Quote it. [SC2086]\n" for path in echoed)
            )

        tools = {platform_support.BASH_NAME: "bash", "ShellCheck": "shellcheck"}
        with tempfile.TemporaryDirectory() as temporary:
            outside_ascii = Path(temporary) / "Jos\u00e9"
            outside_ascii.mkdir()
            with (
                mock.patch.object(private_folder, "temporary_directory", return_value=outside_ascii),
                mock.patch.object(render, "_require_tools", return_value=tools),
                mock.patch.object(platform_support, "run_tool", side_effect=tool),
                self.assertRaises(SourceRefusal) as refused,
            ):
                render.validate_executables(render.Staged(skills={"s": {"scripts/run.sh": FLAGGED_SCRIPT}}))
        self.assertEqual(
            (
                "ERROR: ShellCheck failed for rendered content: s/scripts/run.sh",
                "s/scripts/run.sh:2:4: warning: Quote it. [SC2086]",
                render.RENDERED_CHECK_REMEDY,
            ),
            refused.exception.lines,
        )
        return calls

    def test_shellcheck_s_finding_in_a_workspace_whose_path_holds_a_character_outside_ascii_names_its_file(
        self,
    ) -> None:
        # The real tools, on every platform the suites run on: where ShellCheck writes in a code page, as it may on
        # Windows, a path outside ASCII would leave its finding unattributed.
        with tempfile.TemporaryDirectory() as temporary:
            outside_ascii = Path(temporary) / "Jos\u00e9"
            outside_ascii.mkdir()
            with (
                mock.patch.object(private_folder, "temporary_directory", return_value=outside_ascii),
                self.assertRaises(SourceRefusal) as refused,
            ):
                render.validate_executables(render.Staged(skills={"s": {"scripts/run.sh": FLAGGED_SCRIPT}}))
        self.assertEqual("ERROR: ShellCheck failed for rendered content: s/scripts/run.sh", refused.exception.lines[0])
        self.assertTrue(refused.exception.lines[1].startswith("s/scripts/run.sh:2:"), refused.exception.lines)
        self.assertEqual(render.RENDERED_CHECK_REMEDY, refused.exception.lines[-1])


class ShellCheckBatchTests(unittest.TestCase):
    def test_units_past_one_command_line_run_in_batches_and_every_finding_is_reported_once(self) -> None:
        units = [render.ShellUnit(f"blocks/{n}.sh", f"s/SKILL.md block {n + 1}", True) for n in range(6)]
        failing = {"blocks/1.sh", "blocks/4.sh"}
        calls: list[list[str]] = []

        def shellcheck(
            arguments: list[str], _environment: object = None, **_options: object
        ) -> platform_support.ToolResult:
            calls.append(arguments)
            lines = [f"{path}:3:7: warning: Double quote to prevent globbing. [SC2086]" for path in arguments[3:]]
            found = [line for line in lines if line.split(":3:")[0] in failing]
            return platform_support.ToolResult(1 if found else 0, "".join(f"{line}\n" for line in found))

        # Room for three unit paths besides the program and its options, so six units need two commands.
        budget = len("shellcheck --norc --format=gcc") + 3 * len(" blocks/0.sh")
        with (
            mock.patch.object(render, "SHELLCHECK_COMMAND_BUDGET", budget),
            mock.patch.object(platform_support, "run_tool", side_effect=shellcheck),
            self.assertRaises(DeployError) as raised,
        ):
            render._run_shellcheck(units, "shellcheck", WORKSPACE)
        self.assertEqual(2, len(calls))
        self.assertTrue(all(len(" ".join(call)) <= budget for call in calls), calls)
        self.assertEqual([f"blocks/{n}.sh" for n in range(6)], [path for call in calls for path in call[3:]])
        self.assertEqual(
            (
                "ERROR: ShellCheck failed for rendered Bash block: s/SKILL.md block 2",
                "s/SKILL.md block 2:3:7: warning: Double quote to prevent globbing. [SC2086]",
                "s/SKILL.md block 5:3:7: warning: Double quote to prevent globbing. [SC2086]",
                render.RENDERED_CHECK_REMEDY,
            ),
            raised.exception.lines,
        )

    def test_each_batch_counts_the_whole_command_line_its_paths_join(self) -> None:
        # Paths shorter than any option the command carries, so a batch measured without one would take a path too many.
        units = [render.ShellUnit(f"{n}.sh", f"s/SKILL.md block {n + 1}", True) for n in range(6)]
        calls: list[list[str]] = []

        def shellcheck(
            arguments: list[str], _environment: object = None, **_options: object
        ) -> platform_support.ToolResult:
            calls.append(arguments)
            return platform_support.ToolResult(0, "")

        budget = len("shellcheck --norc --format=gcc") + 3 * len(" 0.sh")
        with (
            mock.patch.object(render, "SHELLCHECK_COMMAND_BUDGET", budget),
            mock.patch.object(platform_support, "run_tool", side_effect=shellcheck),
        ):
            render._run_shellcheck(units, "shellcheck", WORKSPACE)
        self.assertEqual([3, 3], [len(call) - 3 for call in calls])
        self.assertTrue(all(len(" ".join(call)) <= budget for call in calls), calls)

    def test_one_failing_unit_keeps_its_message(self) -> None:
        units = [render.ShellUnit("files/run.sh", "s/scripts/run.sh", False)]
        result = platform_support.ToolResult(1, "files/run.sh:2:1: error: Parsing stopped. [SC1073]\n")
        with (
            mock.patch.object(platform_support, "run_tool", return_value=result),
            self.assertRaises(DeployError) as raised,
        ):
            render._run_shellcheck(units, "shellcheck", WORKSPACE)
        self.assertEqual(
            (
                "ERROR: ShellCheck failed for rendered content: s/scripts/run.sh",
                "s/scripts/run.sh:2:1: error: Parsing stopped. [SC1073]",
                render.RENDERED_CHECK_REMEDY,
            ),
            raised.exception.lines,
        )

    def test_a_line_naming_no_unit_is_reported_beside_an_attributed_finding(self) -> None:
        units = [render.ShellUnit("files/run.sh", "s/scripts/run.sh", False)]
        output = (
            "files/run.sh:2:1: error: Parsing stopped. [SC1073]\n"
            "files/gone.sh: openBinaryFile: does not exist (No such file or directory)\n"
        )
        with (
            mock.patch.object(platform_support, "run_tool", return_value=platform_support.ToolResult(1, output)),
            self.assertRaises(DeployError) as raised,
        ):
            render._run_shellcheck(units, "shellcheck", WORKSPACE)
        self.assertEqual(
            (
                "ERROR: ShellCheck failed for rendered content: s/scripts/run.sh",
                "s/scripts/run.sh:2:1: error: Parsing stopped. [SC1073]",
                "files/gone.sh: openBinaryFile: does not exist (No such file or directory)",
                render.RENDERED_CHECK_REMEDY,
            ),
            raised.exception.lines,
        )

    def test_a_batch_that_fails_printing_nothing_is_named_by_its_exit_code(self) -> None:
        units = [render.ShellUnit("files/run.sh", "s/scripts/run.sh", False)]
        for code, output, ended in (
            (3, "", "3"),
            (3, " \r\n\t\n", "3"),
            (-15, "", "-15 (status SIGTERM)"),
            (3_221_225_477, "", "3221225477 (status 0xC0000005)"),
        ):
            with (
                self.subTest(code=code, output=output),
                mock.patch.object(platform_support, "run_tool", return_value=platform_support.ToolResult(code, output)),
                self.assertRaises(DeployError) as raised,
            ):
                render._run_shellcheck(units, "shellcheck", WORKSPACE)
            self.assertEqual(
                (
                    "ERROR: ShellCheck failed for rendered content",
                    f"ShellCheck exited with code {ended} and printed nothing",
                    render.SHELLCHECK_FAILED_REMEDY,
                ),
                raised.exception.lines,
            )

    def test_a_failure_naming_no_unit_ends_with_the_step_to_check_shellcheck_itself(self) -> None:
        units = [render.ShellUnit("files/run.sh", "s/scripts/run.sh", False)]
        output = "shellcheck: internal error\n"
        with (
            mock.patch.object(platform_support, "run_tool", return_value=platform_support.ToolResult(2, output)),
            self.assertRaises(DeployError) as raised,
        ):
            render._run_shellcheck(units, "shellcheck", WORKSPACE)
        self.assertEqual(
            (
                "ERROR: ShellCheck failed for rendered content",
                "shellcheck: internal error",
                render.SHELLCHECK_FAILED_REMEDY,
            ),
            raised.exception.lines,
        )


class RenderedRefusalStepTests(unittest.TestCase):
    """Each refusal of what rendering left behind ends with the step to take after the lines it reports."""

    def test_unexpanded_tokens_are_listed_then_the_step_to_declare_or_remove_them(self) -> None:
        staged = render.Staged(skills={"s": {"SKILL.md": b"Run it.\nUse {{UNDECLARED}} here.\n"}})
        with self.assertRaises(DeployError) as raised:
            render.reject_unexpanded_tokens(staged)
        self.assertEqual(
            (
                "ERROR: Unexpanded tokens found in staged output:",
                "s/SKILL.md:2:Use {{UNDECLARED}} here.",
                render.UNEXPANDED_REMEDY,
            ),
            raised.exception.lines,
        )

    def test_an_unexpanded_token_is_reported_on_the_line_commonmark_ends_it_on(self) -> None:
        for content in (b"Run it.\rNext.\rUse {{UNDECLARED}} here.\r", b"Run it.\r\nNext.\rUse {{UNDECLARED}} here.\n"):
            with self.subTest(content=content):
                staged = render.Staged(skills={"s": {"SKILL.md": content}})
                with self.assertRaises(DeployError) as raised:
                    render.reject_unexpanded_tokens(staged)
                self.assertEqual("s/SKILL.md:3:Use {{UNDECLARED}} here.", raised.exception.lines[1])

    def test_a_bash_syntax_failure_reports_bash_then_the_step(self) -> None:
        units = [render.ShellUnit("files/run.sh", "s/scripts/run.sh", False)]
        result = platform_support.ToolResult(2, "files/run.sh: line 2: syntax error\n")
        with (
            mock.patch.object(render, "run_bash_syntax_check", return_value=result),
            self.assertRaises(DeployError) as raised,
        ):
            render._check_bash_syntax(units, "bash", WORKSPACE)
        self.assertEqual(
            (
                "ERROR: Rendered Bash syntax validation failed: s/scripts/run.sh",
                "files/run.sh: line 2: syntax error",
                render.RENDERED_CHECK_REMEDY,
            ),
            raised.exception.lines,
        )

    def test_each_checker_s_line_is_read_whole_through_a_character_it_ends_no_line_at(self) -> None:
        # Bash, ShellCheck, and pwsh end a line at LF, or CRLF on Windows, never at a line separator a path may hold.
        unit = render.ShellUnit("files/run.sh", "s/scripts/run.sh", False)
        bash = platform_support.ToolResult(2, "files/run.sh: line 2: near 'a\u2028b'\r\n")
        with (
            mock.patch.object(render, "run_bash_syntax_check", return_value=bash),
            self.assertRaises(DeployError) as raised,
        ):
            render._check_bash_syntax([unit], "bash", WORKSPACE)
        self.assertEqual("files/run.sh: line 2: near 'a\u2028b'", raised.exception.lines[1])
        shellcheck = platform_support.ToolResult(1, "files/run.sh:2:1: note: 'a\u2028b' [SC1]\r\n")
        with (
            mock.patch.object(platform_support, "run_tool", return_value=shellcheck),
            self.assertRaises(DeployError) as raised,
        ):
            render._run_shellcheck([unit], "shellcheck", WORKSPACE)
        self.assertEqual("s/scripts/run.sh:2:1: note: 'a\u2028b' [SC1]", raised.exception.lines[1])
        with tempfile.TemporaryDirectory() as temporary:
            target = render.powershell_file_line(0)
            pwsh = platform_support.ToolResult(1, f"{target}\r\nMissing 'a\u2028b'.\r\n")
            with (
                mock.patch.object(platform_support, "run_tool", return_value=pwsh),
                self.assertRaises(DeployError) as raised,
            ):
                render._parse_powershell({"s/run.ps1": b"function Broken {\n"}, Path(temporary), "pwsh")
        self.assertEqual(
            (
                "ERROR: Rendered PowerShell syntax validation failed: s/run.ps1",
                "Missing 'a\u2028b'.",
                render.RENDERED_CHECK_REMEDY,
            ),
            raised.exception.lines,
        )

    def test_a_bash_syntax_check_that_fails_printing_nothing_is_bash_s_failure_not_the_source_s(self) -> None:
        # A Bash that printed nothing has said nothing about the source, so the step is to check Bash, as ShellCheck's.
        units = [render.ShellUnit("files/run.sh", "s/scripts/run.sh", False)]
        for code, output, ended in (
            (2, "", "2"),
            (2, " \r\n\t\n", "2"),
            (-15, "", "-15 (status SIGTERM)"),
            (3_221_225_477, "", "3221225477 (status 0xC0000005)"),
        ):
            result = platform_support.ToolResult(code, output)
            with (
                self.subTest(code=code, output=output),
                mock.patch.object(render, "run_bash_syntax_check", return_value=result),
                self.assertRaises(DeployError) as raised,
            ):
                render._check_bash_syntax(units, "/opt/my tools/bash", WORKSPACE)
            self.assertNotIsInstance(raised.exception, SourceRefusal)
            self.assertEqual(
                (
                    f"ERROR: {platform_support.BASH_NAME} failed checking rendered Bash syntax: s/scripts/run.sh",
                    f"bash exited with code {ended} and printed nothing",
                    f"Check that the {platform_support.BASH_NAME} at /opt/my tools/bash runs, then retry.",
                ),
                raised.exception.lines,
            )

    def test_a_bash_syntax_check_whose_lines_name_no_rendered_file_is_bash_s_failure(self) -> None:
        # Bash names the file it parsed on each syntax error, so lines that name none are Bash's own, as ShellCheck's.
        units = [render.ShellUnit("files/run.sh", "s/scripts/run.sh", True)]
        output = "bash: files/run.sh: No such file or directory\r\n"
        with (
            mock.patch.object(render, "run_bash_syntax_check", return_value=platform_support.ToolResult(127, output)),
            self.assertRaises(DeployError) as raised,
        ):
            render._check_bash_syntax(units, "bash", WORKSPACE)
        self.assertNotIsInstance(raised.exception, SourceRefusal)
        self.assertEqual(
            (
                f"ERROR: {platform_support.BASH_NAME} failed checking rendered Bash block syntax: s/scripts/run.sh",
                "bash: files/run.sh: No such file or directory",
                f"Check that the {platform_support.BASH_NAME} at bash runs, then retry.",
            ),
            raised.exception.lines,
        )

    def test_a_bash_syntax_failure_naming_the_file_keeps_every_line_bash_printed(self) -> None:
        units = [render.ShellUnit("files/run.sh", "s/scripts/run.sh", False)]
        output = "bash: warning: setlocale: LC_ALL: cannot change locale\nfiles/run.sh: line 2: syntax error\n"
        with (
            mock.patch.object(render, "run_bash_syntax_check", return_value=platform_support.ToolResult(2, output)),
            self.assertRaises(SourceRefusal) as raised,
        ):
            render._check_bash_syntax(units, "bash", WORKSPACE)
        self.assertEqual(
            (
                "ERROR: Rendered Bash syntax validation failed: s/scripts/run.sh",
                "bash: warning: setlocale: LC_ALL: cannot change locale",
                "files/run.sh: line 2: syntax error",
                render.RENDERED_CHECK_REMEDY,
            ),
            raised.exception.lines,
        )

    def test_a_powershell_parse_failure_reports_the_parser_then_the_step(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            target = render.powershell_file_line(0)
            result = platform_support.ToolResult(1, f"{target}\nMissing closing '}}' in statement block.\n")
            with (
                mock.patch.object(platform_support, "run_tool", return_value=result),
                self.assertRaises(DeployError) as raised,
            ):
                render._parse_powershell({"s/run.ps1": b"function Broken {\n"}, workspace, "pwsh")
        self.assertEqual(
            (
                "ERROR: Rendered PowerShell syntax validation failed: s/run.ps1",
                "Missing closing '}' in statement block.",
                render.RENDERED_CHECK_REMEDY,
            ),
            raised.exception.lines,
        )

    def test_a_powershell_parse_that_fails_printing_nothing_is_powershell_s_failure_not_the_source_s(self) -> None:
        for code, output, ended in (
            (3, "", "3"),
            (3, " \r\n\t\n", "3"),
            (-15, "", "-15 (status SIGTERM)"),
            (3_221_225_477, "", "3221225477 (status 0xC0000005)"),
        ):
            with (
                tempfile.TemporaryDirectory() as temporary,
                self.subTest(code=code, output=output),
                mock.patch.object(platform_support, "run_tool", return_value=platform_support.ToolResult(code, output)),
                self.assertRaises(DeployError) as raised,
            ):
                render._parse_powershell({"s/run.ps1": b"function Broken {\n"}, Path(temporary), "/opt/my tools/pwsh")
            self.assertNotIsInstance(raised.exception, SourceRefusal)
            self.assertEqual(
                (
                    "ERROR: PowerShell failed parsing rendered .ps1 files",
                    f"pwsh exited with code {ended} and printed nothing",
                    "Check that the PowerShell at /opt/my tools/pwsh runs, then retry.",
                ),
                raised.exception.lines,
            )

    def test_a_powershell_parse_whose_lines_name_no_rendered_file_is_powershell_s_failure(self) -> None:
        # The parse prints a file's path before that file's errors, so lines that name none are pwsh's own.
        output = "ConvertFrom-Json: Conversion from JSON failed.\r\n"
        with (
            tempfile.TemporaryDirectory() as temporary,
            mock.patch.object(platform_support, "run_tool", return_value=platform_support.ToolResult(1, output)),
            self.assertRaises(DeployError) as raised,
        ):
            render._parse_powershell({"s/run.ps1": b"function Broken {\n"}, Path(temporary), "pwsh")
        self.assertNotIsInstance(raised.exception, SourceRefusal)
        self.assertEqual(
            (
                "ERROR: PowerShell failed parsing rendered .ps1 files",
                "ConvertFrom-Json: Conversion from JSON failed.",
                "Check that the PowerShell at pwsh runs, then retry.",
            ),
            raised.exception.lines,
        )

    def test_a_powershell_parse_failure_after_other_lines_names_its_file_and_keeps_them(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            target = render.powershell_file_line(0)
            output = f"WARNING: a notice\n{target}\nMissing closing '}}' in statement block.\n"
            with (
                mock.patch.object(platform_support, "run_tool", return_value=platform_support.ToolResult(1, output)),
                self.assertRaises(SourceRefusal) as raised,
            ):
                render._parse_powershell({"s/run.ps1": b"function Broken {\n"}, workspace, "pwsh")
        self.assertEqual(
            (
                "ERROR: Rendered PowerShell syntax validation failed: s/run.ps1",
                "Missing closing '}' in statement block.",
                "WARNING: a notice",
                render.RENDERED_CHECK_REMEDY,
            ),
            raised.exception.lines,
        )

    def test_a_powershell_parse_names_the_file_by_its_index_in_the_list_it_was_given(self) -> None:
        # The parse prints the index of the file it refused in RENDERED_PS1_FILES, never its path, which pwsh writes in
        # the console's encoding; the index maps back to that file's logical name, whatever the order of the files.
        files = {"s/b.ps1": b"function Broken {\n", "s/a.ps1": b"Write-Output 'fine'\n"}
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            output = f"{render.powershell_file_line(1)}\nMissing closing '}}' in statement block.\n"
            with (
                mock.patch.object(
                    platform_support, "run_tool", return_value=platform_support.ToolResult(1, output)
                ) as run_tool,
                self.assertRaises(SourceRefusal) as raised,
            ):
                render._parse_powershell(files, workspace, "pwsh")
            given = json.loads(run_tool.call_args.args[1]["RENDERED_PS1_FILES"])
        self.assertEqual(
            [str(workspace / "powershell" / "0" / "s" / "a.ps1"), str(workspace / "powershell" / "1" / "s" / "b.ps1")],
            given,
        )
        self.assertEqual("ERROR: Rendered PowerShell syntax validation failed: s/b.ps1", raised.exception.lines[0])
        self.assertIn(f"'{render.POWERSHELL_FILE_MARK}' + $index", render.POWERSHELL_PARSE)
        self.assertTrue(render.POWERSHELL_FILE_MARK.isascii())

    def test_a_powershell_parse_line_holding_a_file_s_path_is_not_the_file_s_line(self) -> None:
        # The parse names a file only by its mark, so a path pwsh printed, in whatever encoding, names no file.
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            target = str(workspace / "powershell" / "0" / "s" / "run.ps1")
            with (
                mock.patch.object(
                    platform_support, "run_tool", return_value=platform_support.ToolResult(1, f"{target}\n")
                ),
                self.assertRaises(DeployError) as raised,
            ):
                render._parse_powershell({"s/run.ps1": b"function Broken {\n"}, workspace, "pwsh")
        self.assertNotIsInstance(raised.exception, SourceRefusal)
        self.assertEqual("ERROR: PowerShell failed parsing rendered .ps1 files", raised.exception.lines[0])


class PowerShellExtensionTests(unittest.TestCase):
    def test_invalid_scripts_are_parsed_regardless_of_extension_case(self) -> None:
        for suffix in (".ps1", ".PS1", ".Ps1"):
            with self.subTest(suffix=suffix):
                staged = render.Staged(skills={"alpha": {f"scripts/broken{suffix}": b"function Broken {\n"}})
                with self.assertRaisesRegex(
                    DeployError, r"Rendered PowerShell syntax validation failed: alpha/scripts/broken\." + suffix[1:]
                ):
                    render.validate_executables(staged)

    def test_valid_scripts_pass_and_non_powershell_suffixes_are_ignored(self) -> None:
        files = {f"scripts/fine{suffix}": b"Write-Output 'fine'\n" for suffix in (".ps1", ".PS1", ".Ps1")}
        files["scripts/notes.ps1.txt"] = b"function Broken {\n"
        render.validate_executables(render.Staged(skills={"alpha": files}))

    def test_a_broken_script_beside_a_fine_one_its_name_folds_to_is_still_parsed(self) -> None:
        # Each script is parsed from a folder of its own: in one folder a case-folding file system held the two as one
        # file, and the fine one written over the broken one passed it.
        files = {"scripts/X.ps1": b"function Broken {\n", "scripts/x.ps1": b"Write-Output 'fine'\n"}
        with self.assertRaisesRegex(DeployError, r"Rendered PowerShell syntax validation failed: alpha/scripts/X\.ps1"):
            render.validate_executables(render.Staged(skills={"alpha": files}))

    def test_a_broken_shell_file_beside_a_fine_one_its_name_folds_to_is_still_checked(self) -> None:
        # Each shell file is checked from a folder of its own, as each PowerShell script is.
        files = {
            "scripts/X.sh": b"#!/usr/bin/env bash\ncd $1 || exit\n",
            "scripts/x.sh": b"#!/usr/bin/env bash\nexit 0\n",
        }
        with self.assertRaisesRegex(DeployError, r"ShellCheck failed for rendered content: alpha/scripts/X\.sh"):
            render.validate_executables(render.Staged(skills={"alpha": files}))


class FoldedPathTests(unittest.TestCase):
    def staged(self, *names: str) -> render.Staged:
        return render.Staged(skills={"alpha": dict.fromkeys(names, b"")})

    def test_names_that_differ_only_in_case_are_refused_where_the_file_system_folds_case(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, mock.patch("path_keys.folds_case", return_value=True):
            for names, first, second, spellings in (
                (
                    ("scripts/fine.ps1", "scripts/fine.Ps1"),
                    "alpha/scripts/fine.Ps1",
                    "alpha/scripts/fine.ps1",
                    "alpha/scripts/fine.Ps1 and alpha/scripts/fine.ps1",
                ),
                (
                    ("Scripts/a.py", "scripts/b.py"),
                    "alpha/Scripts/a.py",
                    "alpha/scripts/b.py",
                    "alpha/Scripts and alpha/scripts",
                ),
            ):
                with self.subTest(names=names), self.assertRaises(DeployError) as raised:
                    render.refuse_folded_paths(self.staged(*names), Path(temporary))
                self.assertEqual(
                    f"ERROR: {first} and {second} name one file where the deployer stages them, since {spellings} "
                    "differ only in letter case and its file system compares names without it",
                    raised.exception.lines[0],
                )
                self.assertEqual(
                    "Rename one of them in the source so that no two names differ only in letter case, then rerun.",
                    raised.exception.lines[1],
                )

    def refused(self, first: str, second: str, staging_root: Path) -> tuple[str, ...]:
        with self.assertRaises(SourceRefusal) as raised:
            render.refuse_folded_paths(self.staged(first, second), staging_root)
        return tuple(raised.exception.lines)

    def test_names_that_differ_only_in_normalization_are_refused_as_that_whatever_the_folder_says_of_case(self) -> None:
        # The two print alike, so each is named with its characters outside ASCII escaped.
        for first, second, names, spellings in (
            (
                "caf\u00e9.md",
                "cafe\u0301.md",
                r"alpha/cafe\u0301.md and alpha/caf\xe9.md",
                r"alpha/cafe\u0301.md and alpha/caf\xe9.md",
            ),
            (
                "caf\u00e9/a.md",
                "cafe\u0301/b.md",
                r"alpha/cafe\u0301/b.md and alpha/caf\xe9/a.md",
                r"alpha/cafe\u0301 and alpha/caf\xe9",
            ),
        ):
            for folds in (True, False):
                with (
                    self.subTest(first=ascii(first), folds=folds),
                    tempfile.TemporaryDirectory() as temporary,
                    mock.patch("path_keys.folds_case", return_value=folds),
                ):
                    self.assertEqual(
                        (
                            f"ERROR: {names} can name one file, since {spellings} differ only in Unicode "
                            "normalization, which some file systems, macOS's among them, treat as one name",
                            "Rename one of them in the source so that no two names differ only in Unicode "
                            "normalization, then rerun.",
                        ),
                        self.refused(first, second, Path(temporary)),
                    )

    def test_names_that_differ_in_case_and_normalization_are_refused_naming_both(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, mock.patch("path_keys.folds_case", return_value=True):
            self.assertEqual(
                (
                    r"ERROR: alpha/CAFE\u0301.md and alpha/caf\xe9.md can name one file, since alpha/CAFE\u0301.md and "
                    r"alpha/caf\xe9.md differ only in letter case and Unicode normalization, which some file systems, "
                    "macOS's among them, treat as one name",
                    "Rename one of them in the source so that no two names differ only in letter case or Unicode "
                    "normalization, then rerun.",
                ),
                self.refused("CAFE\u0301.md", "caf\u00e9.md", Path(temporary)),
            )
        with tempfile.TemporaryDirectory() as temporary, mock.patch("path_keys.folds_case", return_value=False):
            render.refuse_folded_paths(self.staged("CAFE\u0301.md", "caf\u00e9.md"), Path(temporary))

    def test_an_accented_name_in_two_cases_is_refused_for_its_case_alone(self) -> None:
        for upper, lower in (("CAF\u00c9.md", "caf\u00e9.md"), ("CAFE\u0301.md", "cafe\u0301.md")):
            with (
                self.subTest(lower=ascii(lower)),
                tempfile.TemporaryDirectory() as temporary,
                mock.patch("path_keys.folds_case", return_value=True),
            ):
                line, _ = self.refused(upper, lower, Path(temporary))
                self.assertIn(f"alpha/{upper} and alpha/{lower} differ only in letter case and its file system", line)

    def test_two_real_files_named_in_two_normalization_forms_are_refused_on_every_file_system(self) -> None:
        # APFS and HFS+ keep one file under both names and Linux's file systems and NTFS keep two; the source is
        # refused on each, so it deploys alike everywhere.
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            for name in ("caf\u00e9.md", "cafe\u0301.md"):
                (folder / name).write_text("x\n", encoding="utf-8")
            line, _ = self.refused("caf\u00e9.md", "cafe\u0301.md", folder)
            self.assertIn("differ only in Unicode normalization", line)

    def test_names_that_differ_only_in_case_pass_where_the_file_system_keeps_case(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, mock.patch("path_keys.folds_case", return_value=False):
            render.refuse_folded_paths(self.staged("scripts/fine.ps1", "scripts/fine.Ps1"), Path(temporary))
        with tempfile.TemporaryDirectory() as temporary, mock.patch("path_keys.folds_case", return_value=True):
            render.refuse_folded_paths(self.staged("scripts/a.py", "scripts/b.py", "SKILL.md"), Path(temporary))


class NameValidationTests(unittest.TestCase):
    def test_trailing_newlines_never_pass_name_or_hash_validation(self) -> None:
        from deployer import names, source

        self.assertIsNotNone(names.safe_name_problem("alpha\n", "item"))
        self.assertFalse(source.is_valid_name("alpha\n"))
        self.assertIsNone(source.SOURCE_ID_PATTERN.fullmatch("owner/repo\n"))
        self.assertIsNone(hashing.HASH_PATTERN.fullmatch("sha256:" + "0" * 64 + "\n"))


class HashTests(unittest.TestCase):
    def test_tree_hash_is_independent_of_insertion_order_and_sensitive_to_paths(self) -> None:
        first = hashing.tree_hash({"a.txt": b"1", "b/c.txt": b"2"})
        second = hashing.tree_hash({"b/c.txt": b"2", "a.txt": b"1"})
        renamed = hashing.tree_hash({"a.txt": b"1", "b/d.txt": b"2"})
        self.assertEqual(first, second)
        self.assertNotEqual(first, renamed)
        self.assertRegex(first, hashing.HASH_PATTERN)
