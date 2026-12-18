"""The hub guard's PowerShell catalogue, held to PowerShell itself: every AST node type reflection finds in
System.Management.Automation.Language has a sample that PowerShell's parser makes it from, and the reader reads a
command statement by statement only where every node type in it is one POWERSHELL_UNDERSTOOD names, and otherwise
only its git calls and redirections, from a location left unknown once any command may move it. A type a later
PowerShell adds fails here until a sample makes it."""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import bounded_process
import resident_pwsh
from bounded_process import CUT_NOTE, Finished
from guard_limits import process_limits_held

from deployer import platform_support
from tools import hub_guard

# Prints, for the JSON list of commands on stdin, each one's node types, or the parser's first error.
PARSE_SAMPLES = r"""
$samples = [Console]::In.ReadToEnd() | ConvertFrom-Json
$out = foreach ($sample in $samples) {
    $tokens = $null; $errors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseInput($sample, [ref] $tokens, [ref] $errors)
    if ($errors.Count -gt 0) { , @("error: $($errors[0].Message)") }
    else { , @($ast.FindAll({ $true }, $true) | ForEach-Object { $_.GetType().Name } | Sort-Object -Unique) }
}
ConvertTo-Json -InputObject @($out) -Depth 4 -Compress
"""
NODE_TYPES = r"""
$language = [System.Management.Automation.Language.Ast]
$language.Assembly.GetTypes() |
    Where-Object { $_.IsPublic -and -not $_.IsAbstract -and $_.IsSubclassOf($language) } |
    ForEach-Object Name | Sort-Object | ConvertTo-Json -Compress
"""


def reader_environment() -> dict[str, str]:
    """The environment a real pwsh start of the guard's reader gets here: PATH, to find pwsh, and HOME where the run has
    one, since pwsh 7.7 on macOS crashes at start-up without it, as the hook's environment from Claude Code holds it."""
    home = os.environ.get("HOME")
    return {"PATH": os.environ.get("PATH", ""), **({"HOME": home} if home is not None else {})}


# A command PowerShell's parser makes each node type from.
NODE_SAMPLES = {
    "ScriptBlockAst": "Get-Date",
    "NamedBlockAst": "Get-Date",
    "PipelineAst": "Get-Date | Out-String",
    "PipelineChainAst": "Get-Date && Get-Date",
    "CommandAst": "Get-Date",
    "CommandParameterAst": "Get-ChildItem -Force",
    "CommandExpressionAst": "'text'",
    "StringConstantExpressionAst": "Get-Item 'x'",
    "ConstantExpressionAst": "Start-Sleep 1",
    "ExpandableStringExpressionAst": 'Write-Output "x$y"',
    "FileRedirectionAst": "Get-Date > out.txt",
    "MergingRedirectionAst": "Get-Date 2>&1",
    "VariableExpressionAst": "Write-Output $x",
    "ParenExpressionAst": "Write-Output (1)",
    # A chain inside an expression, whose commands run within the statement holding it, not as its own.
    "SubExpressionAst": "Write-Output $(Get-Date && Get-Date)",
    "ArrayExpressionAst": "Write-Output @(1)",
    "ArrayLiteralAst": "Write-Output 1,2",
    "HashtableAst": "Write-Output @{a=1}",
    "BinaryExpressionAst": "1 + 1",
    "UnaryExpressionAst": "-not 1",
    "TernaryExpressionAst": "$true ? 1 : 2",
    "IndexExpressionAst": "$a[0]",
    "ConvertExpressionAst": "[int]'1'",
    "TypeExpressionAst": "[int]",
    "AttributedExpressionAst": "[ValidateNotNull()]$x = 1",
    "UsingExpressionAst": "Write-Output $using:x",
    "MemberExpressionAst": "$x.Length",
    "InvokeMemberExpressionAst": "$x.ToString()",
    "BaseCtorInvokeMemberExpressionAst": "",
    "ScriptBlockExpressionAst": "Write-Output { 1 }",
    "AssignmentStatementAst": "$x = 1",
    "FunctionDefinitionAst": "function f { 1 }",
    "TypeDefinitionAst": "class C { }",
    "FunctionMemberAst": "class C { [void] M() { } }",
    "PropertyMemberAst": "class C { [int] $p }",
    "ConfigurationDefinitionAst": "Configuration C { }",
    "DynamicKeywordStatementAst": "",
    "UsingStatementAst": "using namespace System",
    "ParamBlockAst": "param($x)",
    "ParameterAst": "param($x)",
    "AttributeAst": "param([Parameter()] $x)",
    "NamedAttributeArgumentAst": "param([Parameter(Mandatory)] $x)",
    "TypeConstraintAst": "param([int] $x)",
    "IfStatementAst": "if ($true) { }",
    "SwitchStatementAst": "switch (1) { 1 { } }",
    "ForStatementAst": "for (;;) { break }",
    "ForEachStatementAst": "foreach ($x in 1) { }",
    "WhileStatementAst": "while ($false) { }",
    "DoWhileStatementAst": "do { } while ($false)",
    "DoUntilStatementAst": "do { } until ($true)",
    "TryStatementAst": "try { } catch { }",
    "CatchClauseAst": "try { } catch { }",
    "TrapStatementAst": "trap { }",
    "DataStatementAst": "data { 'x' }",
    "BlockStatementAst": "",
    "StatementBlockAst": "if ($true) { }",
    "BreakStatementAst": "break",
    "ContinueStatementAst": "continue",
    "ReturnStatementAst": "return",
    "ExitStatementAst": "exit",
    "ThrowStatementAst": "throw 'x'",
    "ErrorStatementAst": "",
    "ErrorExpressionAst": "",
}
# The types no sample here makes, and why each is refused all the same: the reader refuses every type
# POWERSHELL_UNDERSTOOD does not name, which the generic row below holds.
UNSAMPLED = {
    "BaseCtorInvokeMemberExpressionAst": "made for a class constructor's call to its base, which a tree search does "
    "not reach; the class around it is a TypeDefinitionAst, refused",
    "DynamicKeywordStatementAst": "made only for a keyword a DSC resource module defines",
    "BlockStatementAst": "made only for a workflow's parallel or sequence block, which PowerShell 7 refuses to parse",
    "ErrorStatementAst": "made only for text PowerShell cannot parse, which runs nothing",
    "ErrorExpressionAst": "made only for text PowerShell cannot parse, which runs nothing",
    # Off Windows, pwsh parses a Configuration only where PowerShell DSC for Linux has installed its schema store, so
    # the sample is a parse error there, which runs nothing; Windows parses it, and the row holds the type there.
    **(
        {}
        if platform_support.WINDOWS
        else {"ConfigurationDefinitionAst": "parsed only where PowerShell DSC's schema store is installed"}
    ),
}


UNLISTED = "the reader's statements do not list every PowerShell command where it runs"


def pwsh(script: str, stdin: str = "") -> str:
    found = platform_support.find_pwsh("")
    if found is None:
        found = platform_support.find_pwsh(os.environ.get("PATH", ""))
    if found is None:
        raise AssertionError("pwsh is not installed, and PowerShell lists the catalogue the guard is held to")
    result = subprocess.run(
        [found, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=120,
    )
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    return result.stdout


def understood() -> set[str]:
    return set(hub_guard.POWERSHELL_UNDERSTOOD)


def not_followed(types: set[str]) -> set[str]:
    return types - understood()


class NodeCatalogueTests(unittest.TestCase):
    def test_every_node_type_powershell_has_has_a_sample_and_each_understood_one_is_a_type_it_has(self) -> None:
        types = set(json.loads(pwsh(NODE_TYPES)))
        self.assertTrue(types)
        self.assertEqual(set(), types - set(NODE_SAMPLES))
        self.assertEqual(set(), understood() - types)
        self.assertTrue(not_followed(types), "some node types are never followed statement by statement")

    def test_each_sample_makes_its_type(self) -> None:
        sampled = {name: sample for name, sample in NODE_SAMPLES.items() if name not in UNSAMPLED}
        self.assertEqual(set(), {name for name, sample in NODE_SAMPLES.items() if not sample} - set(UNSAMPLED))
        results = json.loads(pwsh(PARSE_SAMPLES, json.dumps(list(sampled.values()))))
        for (name, sample), nodes in zip(sampled.items(), results, strict=True):
            with self.subTest(type=name, sample=sample):
                self.assertIn(name, nodes)

    def test_a_node_type_the_table_does_not_name_has_only_its_git_calls_read_from_a_location_left_unknown(self) -> None:
        hub = Path.cwd()
        commands = [
            {"elements": [{"kind": "word", "text": "Set-Location"}, {"kind": "word", "text": str(hub)}]},
            {"elements": [{"kind": "word", "text": "git"}, {"kind": "word", "text": "commit"}]},
        ]
        statements = [
            {"pipelines": [[0]], "operators": [], "stages": [[]], "blocks": [[]], "nested": []},
            {"pipelines": [[1]], "operators": [], "stages": [[]], "blocks": [[]], "nested": []},
        ]
        for nodes, place in ((["ScriptBlockAst", "CommandAst"], hub), (["ScriptBlockAst", "SomeNewAst"], None)):
            with self.subTest(nodes=nodes):
                reading = self.read(nodes, commands, statements)
                self.assertEqual([], reading.unread)
                [call] = reading.calls
                self.assertEqual(place, call.place.start)

    def test_a_command_no_statement_lists_has_its_git_call_read_from_a_location_left_unknown(self) -> None:
        # The reader once left a chain inside an expression out of both a statement's pipelines and its nested
        # commands, so its git call went unread; any command the statements leave out is read as in a tree the reader
        # does not follow, from where the text does not settle once a command in the tree may move the location.
        hub = Path.cwd()
        commands = [
            {"elements": [{"kind": "word", "text": "Set-Location"}, {"kind": "word", "text": str(hub)}]},
            {"elements": [{"kind": "word", "text": "git"}, {"kind": "word", "text": "commit"}]},
        ]
        # Listed as nested, the git call runs before the statement's own Set-Location, where the command started.
        for statements, place, notes in (
            (
                [{"pipelines": [[0]], "operators": [], "stages": [[1]], "blocks": [[]], "nested": [1]}],
                Path("/elsewhere"),
                [],
            ),
            ([{"pipelines": [[0]], "operators": [], "stages": [[]], "blocks": [[]], "nested": []}], None, [UNLISTED]),
            ([{"pipelines": [], "operators": [], "stages": [], "blocks": [], "nested": []}], None, [UNLISTED]),
            ([], None, [UNLISTED]),
        ):
            with self.subTest(statements=statements):
                reading = self.read(["ScriptBlockAst", "CommandAst"], commands, statements)
                self.assertEqual(notes, reading.notes)
                # A part of the command the guard could not read, refused where the text may run git or write.
                self.assertEqual((UNLISTED, hub_guard.PWSH_UNFINISHED_IT) if notes else None, reading.failed)
                [call] = reading.calls
                self.assertEqual(place, call.place.start)

    def test_a_statement_the_reader_does_not_list_whole_has_the_tree_read_as_one_it_does_not_follow(self) -> None:
        # Each pipeline's nested commands are read from where it starts, so a statement whose stages leave out, add,
        # repeat, or misplace a nested command, or whose pipelines are not lists of commands, is not read statement by
        # statement: the tree's git calls are read alone, as in a tree the reader does not follow, and none is left
        # unread.
        commands = [
            {"elements": [{"kind": "word", "text": "Set-Location"}, {"kind": "word", "text": "x"}]},
            {"elements": [{"kind": "word", "text": "git"}, {"kind": "word", "text": "status"}]},
        ]
        malformed: tuple[Any, ...] = (None, [], [[]], [[1], []], [[1, 1]], [[2]], [["1"]], [1], {"0": [1]})
        statements: list[Any] = [
            {
                "pipelines": [[0]],
                "operators": [],
                "nested": [1],
                **({} if stages is None else {"stages": stages}),
                **({} if blocks is None else {"blocks": blocks}),
            }
            # None of malformed lists the nested command once beside the pipeline, so with the other part empty, as
            # stages or as blocks, each leaves it unlisted, misplaced, or repeated.
            for stages, blocks in (*((stages, [[]]) for stages in malformed), *(([[]], blocks) for blocks in malformed))
        ]
        # A nested command listed in both the stage and the blocks.
        statements.append({"pipelines": [[0]], "operators": [], "stages": [[1]], "blocks": [[1]], "nested": [1]})
        statements += [
            {"pipelines": [], "operators": [], "stages": [[1]], "blocks": [[]], "nested": [0, 1]},
            # A statement with no pipelines of its own, whose stages are empty but whose blocks are not.
            {"pipelines": [], "operators": [], "stages": [], "blocks": [[1]], "nested": [0, 1]},
            {"pipelines": [0], "operators": [], "stages": [[1]], "blocks": [[]], "nested": [1]},
            {"pipelines": [["0"]], "operators": [], "stages": [[1]], "blocks": [[]], "nested": [1]},
            {"pipelines": [[0]], "operators": None, "stages": [[1]], "blocks": [[]], "nested": [1]},
            {"pipelines": [[0]], "operators": [], "stages": [[1]], "blocks": [[]], "nested": None},
            "statement",
        ]
        # Operators that do not stand one between each two pipelines, too few, too many, or not && or ||, would leave
        # a pipeline unread or read on the wrong side of its operator.
        two: dict[str, Any] = {"pipelines": [[0], [1]], "stages": [[], []], "blocks": [[], []], "nested": []}
        statements += [{**two, "operators": operators} for operators in ([], ["&&", "&&"], ["|"], [None], [["&&"]])]
        statements.append({"pipelines": [[0]], "operators": ["&&"], "stages": [[1]], "blocks": [[]], "nested": [1]})
        statements.append({"pipelines": [], "operators": ["&&"], "stages": [], "blocks": [], "nested": [0, 1]})
        for statement in statements:
            with self.subTest(statement=statement):
                reading = self.read(["ScriptBlockAst", "CommandAst"], commands, [statement])
                self.assertEqual([UNLISTED], reading.notes)
                self.assertEqual((UNLISTED, hub_guard.PWSH_UNFINISHED_IT), reading.failed)
                [call] = reading.calls
                self.assertIsNone(call.place.start)
        # Listed whole: in the stage, the git call runs before the pipeline's Set-Location, where the command started;
        # in the blocks, while the pipeline runs, after the Set-Location may have moved the location.
        for operator in ("&&", "||"):
            with self.subTest(operator=operator):
                chained = {**two, "operators": [operator]}
                reading = self.read(["ScriptBlockAst", "CommandAst"], commands, [chained])
                self.assertEqual([], reading.notes)
        for stages, blocks, place in (([[1]], [[]], Path("/elsewhere")), ([[]], [[1]], None)):
            with self.subTest(stages=stages, blocks=blocks):
                listed: dict[str, Any] = {
                    "pipelines": [[0]],
                    "operators": [],
                    "stages": stages,
                    "blocks": blocks,
                    "nested": [1],
                }
                reading = self.read(["ScriptBlockAst", "CommandAst"], commands, [listed])
                self.assertEqual([], reading.notes)
                [call] = reading.calls
                self.assertEqual(place, call.place.start)

    def test_read_statement_reads_no_statement_it_could_not_list_whole(self) -> None:
        # read_statement checks each statement's shape again, though reaches_every_command has refused every shape
        # it refuses: a statement it could not list whole is noted and leaves the location unknown, and none of its
        # commands is read, whichever part of it is not the list it reads.
        commands = [{"elements": [{"kind": "word", "text": "git"}, {"kind": "word", "text": "commit"}]}]
        whole: dict[str, Any] = {"pipelines": [[0]], "operators": [], "stages": [[]], "blocks": [[]], "nested": []}
        reading = hub_guard.Reading({}, "x")
        self.assertEqual(
            Path("/elsewhere"),
            hub_guard.PowerShellReader(reading, commands)
            .read_statement(whole, hub_guard.Directory(Path("/elsewhere")))
            .cwd,
        )
        self.assertEqual([], reading.notes)
        malformed: list[Any] = [{**whole, key: None} for key in whole]
        malformed.append({**whole, "stages": [[5]]})
        malformed.append({**whole, "operators": ["&&"]})
        malformed.append("statement")
        for statement in malformed:
            with self.subTest(statement=statement):
                reading = hub_guard.Reading({}, "x")
                reader = hub_guard.PowerShellReader(reading, commands)
                place = reader.read_statement(statement, hub_guard.Directory(Path("/elsewhere")))
                self.assertIs(hub_guard.UNKNOWN, place)
                self.assertEqual(["a PowerShell statement the reader could not list"], reading.notes)
                self.assertEqual([], reading.calls)
                # A part of the command the guard could not read, refused where the text may run git or write.
                self.assertEqual(
                    ("a PowerShell statement the reader could not list", hub_guard.PWSH_UNFINISHED_IT), reading.failed
                )

    def test_every_command_of_every_sample_is_one_a_statement_lists(self) -> None:
        # Each command pwsh's reader finds is in a statement's pipelines or its nested commands, so none goes unread,
        # for every node sample and for a chain inside each expression form and body.
        chain = "Get-Date && Get-Item x || Get-Date"
        forms = (
            "Write-Output $({chain})",
            "Write-Output @({chain})",
            "Write-Output ({chain})",
            'Write-Output "a $({chain}) b"',
            "$({chain})",
            "$x = {chain}",
            "Write-Output ($x = {chain})",
            "Write-Output @{{ a = $({chain}) }}",
            "Write-Output $({chain}) | Out-String && Write-Output $({chain})",
            "if ({chain}) {{ {chain} }}",
            "ForEach-Object -InputObject 1 {{ {chain} }}",
            "Get-Date | ForEach-Object -Process {{ }} -End {{ {chain} }} $({chain})",
            "Get-Date | Select-Object @{{ e = {{ {chain} }} }} | Where-Object {{ $({chain}) }}",
        )
        samples = [
            *(sample for sample in NODE_SAMPLES.values() if sample),
            *(form.format(chain=chain) for form in forms),
        ]
        listed = 0
        for sample in samples:
            with self.subTest(sample=sample):
                reading = hub_guard.Reading(reader_environment(), sample)
                with process_limits_held():
                    events = hub_guard.powershell_events(sample, reading)
                if events is None or events.get("statements") is None:
                    continue
                listed += 1
                reader = hub_guard.PowerShellReader(reading, events["commands"])
                self.assertTrue(reader.reaches_every_command(events["statements"]), events)
                for statement in events["statements"]:
                    staged = reader.stages_listed(
                        statement["pipelines"], statement.get("stages"), statement.get("blocks"), statement["nested"]
                    )
                    self.assertTrue(staged, statement)
        # Every chain form above is one the reader lists statement by statement.
        self.assertGreaterEqual(listed, len(forms))

    def read(self, nodes: list[str], commands: list[Any], statements: list[Any]) -> hub_guard.Reading:
        """The reader's reading of a tree of these node types, commands, and statements."""
        reading = hub_guard.Reading({}, "x")
        output = json.dumps({"nodes": nodes, "commands": commands, "statements": statements}).encode("utf-8")
        with (
            mock.patch.object(platform_support, "find_pwsh", return_value="pwsh"),
            mock.patch.object(hub_guard, "run_bounded", return_value=Finished(0, output, b"")),
        ):
            hub_guard.read_powershell(reading.text, Path("/elsewhere"), reading)
        return reading


class RedirectionReachTests(unittest.TestCase):
    def test_a_file_redirection_no_statement_reaches_is_a_part_the_guard_could_not_read(self) -> None:
        # The tree holds one file redirection, and the statements reach no command that carries it: a part of the
        # command the guard could not read, refused where the text may run git or write a file.
        output = json.dumps(
            {"nodes": ["ScriptBlockAst"], "commands": [], "statements": [], "fileRedirections": 1}
        ).encode("utf-8")
        reading = hub_guard.Reading({}, "x")
        with (
            mock.patch.object(platform_support, "find_pwsh", return_value="pwsh"),
            mock.patch.object(hub_guard, "run_bounded", return_value=Finished(0, output, b"")),
        ):
            hub_guard.read_powershell("x", Path.cwd(), reading)
        self.assertEqual(["a file redirection the reader did not reach"], reading.notes)
        self.assertEqual([], reading.unread)
        self.assertEqual(("a file redirection the reader did not reach", hub_guard.PWSH_UNFINISHED_IT), reading.failed)


class CommandNameTests(unittest.TestCase):
    def test_every_alias_function_and_verb_powershell_lists_is_one_the_guard_keeps_for_its_own_commands(self) -> None:
        script = (
            "ConvertTo-Json -Compress -InputObject @("
            "@(Get-Alias | ForEach-Object Name), "
            "@(Get-Command -CommandType Function | Where-Object { -not $_.ModuleName } | ForEach-Object Name), "
            "@(Get-Command -CommandType Cmdlet,Function | Where-Object { $_.Name -like '*-*' } | ForEach-Object Name))"
        )
        aliases, functions, commands = json.loads(pwsh(script))
        self.assertEqual(set(), {name.lower() for name in aliases} - hub_guard.POWERSHELL_ALIASES)
        self.assertEqual(
            set(),
            {name.lower() for name in functions if "-" not in name} - hub_guard.POWERSHELL_FUNCTIONS,
        )
        # Every cmdlet and function a hyphenated name gives, whatever its verb and whichever modules this machine
        # holds, as Tee-Object or a Windows module's Backup-BitLockerKeyProtector, is a command the guard reads only
        # where POWERSHELL_COMMANDS names it.
        self.assertTrue(commands)
        self.assertEqual(set(), {name for name in commands if not hub_guard.powershell_command(name)})
        for name in (
            *("iex", "Invoke-Expression", "Start-Process", "help", "C:", "exec", "Tee-Object"),
            *("BackupToAAD-BitLockerKeyProtector", "Delete-DeliveryOptimizationCache", "dotnet-format", "pre-commit"),
        ):
            with self.subTest(name=name):
                self.assertTrue(hub_guard.powershell_command(name))
        for name in ("git", "python", "shellcheck", "dotnet-format.exe", "/usr/local/bin/pre-commit", "C:\\x\\git"):
            with self.subTest(name=name):
                self.assertFalse(hub_guard.powershell_command(name))

    def test_each_cmdlet_the_table_names_is_qualified_by_the_module_powershell_gives_it(self) -> None:
        # The guard follows Module\Cmdlet only where the module is the one PowerShell says defines the cmdlet, and
        # PowerShell runs that qualified name as the cmdlet.
        cmdlets = sorted(set(hub_guard.POWERSHELL_COMMANDS.values()))
        script = (
            "$names = [Console]::In.ReadToEnd() | ConvertFrom-Json; "
            "ConvertTo-Json -Compress -InputObject @(foreach ($name in $names) { "
            "$command = Get-Command -Name $name -CommandType Cmdlet -ErrorAction Ignore; "
            "if ($null -eq $command) { , @('', '') } else { "
            '$qualified = Get-Command -Name "$($command.Source)\\$name" -ErrorAction Ignore; '
            ', @($command.Source, "$($qualified.Name)") } })'
        )
        sources = json.loads(pwsh(script, json.dumps(cmdlets)))
        defined = {cmdlet: source.lower() for cmdlet, (source, _) in zip(cmdlets, sources, strict=True) if source}
        self.assertEqual(defined, hub_guard.POWERSHELL_MODULES)
        for cmdlet, (source, qualified) in zip(cmdlets, sources, strict=True):
            if source:
                with self.subTest(cmdlet=cmdlet):
                    self.assertEqual(cmdlet, qualified.lower())

    def test_a_cmdlet_qualified_by_its_module_path_is_one_pwsh_runs_and_the_guard_does_not_follow(self) -> None:
        # pwsh off Windows runs a cmdlet qualified by its module's folder or manifest as the cmdlet, and pwsh on
        # Windows runs neither, in either separator; the guard, which follows a qualified cmdlet only by the module's
        # name, reads either as a command it does not read on every platform, which fails closed on Windows.
        script = (
            "$found = Get-Module -ListAvailable Microsoft.PowerShell.Management | Select-Object -First 1; "
            "$base = $found.ModuleBase -replace '\\\\', '/'; "
            '$manifest = "$base/Microsoft.PowerShell.Management.psd1"; '
            "$target = (Get-Item -LiteralPath $PSHOME).FullName; "
            "ConvertTo-Json -Compress -InputObject @(foreach ($module in $base, $manifest) { "
            "Set-Location -LiteralPath $base; "
            '& "$module\\Set-Location" -LiteralPath $target; '
            ', @("$module\\Set-Location", ((Get-Location).Path -eq $target)) })'
        )
        for name, moved in json.loads(pwsh(script)):
            with self.subTest(name=name):
                self.assertEqual(not platform_support.WINDOWS, moved)
                self.assertIsNone(hub_guard.powershell_cmdlet(name))
                self.assertTrue(hub_guard.powershell_command(name))

    def test_a_qualified_name_names_a_cmdlet_only_by_the_module_that_defines_it(self) -> None:
        for name, cmdlet, own in (
            ("Microsoft.PowerShell.Management\\Set-Location", "set-location", True),
            ("MICROSOFT.POWERSHELL.MANAGEMENT\\push-location", "push-location", True),
            ("microsoft.powershell.core\\ForEach-Object", "foreach-object", True),
            ("Microsoft.PowerShell.Utility\\Write-Output", "write-output", True),
            # Another module, none, or an alias: PowerShell runs a command the guard does not read, or none.
            ("Microsoft.PowerShell.Utility\\Set-Location", None, True),
            ("Microsoft.PowerShell.Core\\Set-Location", None, True),
            ("\\Set-Location", None, True),
            ("Microsoft.PowerShell.Management\\cd", None, True),
            ("SomeModule\\Invoke-Something", None, True),
            ("Microsoft.PowerShell.Utility\\Invoke-Expression", None, True),
            # A module by its path, a folder, a .psd1, or a .psm1, which PowerShell loads to run its command, and a
            # module part the text does not settle, ~, a drive, or several folders, which pwsh on Windows may read as
            # one.
            ("/usr/local/microsoft/powershell/7/Modules/Microsoft.PowerShell.Management\\Set-Location", None, True),
            ("/opt/m/Microsoft.PowerShell.Management/Microsoft.PowerShell.Management.psd1\\Set-Location", None, True),
            ("./Place.psm1\\Enter-Place", None, True),
            ("tools/x\\Set-Location", None, True),
            ("~\\Set-Location", None, True),
            ("C:\\tools\\Set-Location", None, True),
            ("C:/mods/M.psm1\\Set-Location", None, True),
            ("C:\\mods\\M.psm1\\Set-Location", None, True),
            ("sub\\Place.psm1\\Enter-Place", None, True),
            ("C:\\x\\a-b", None, True),
            # A module by its path, a folder holding / or a .psm1 or .psd1 by any separator, runs the command it exports
            # by whatever name, git's and a program's included.
            ("/opt/f/Fn2.psm1\\goplace", None, True),
            ("/opt/f/git\\git", None, True),
            ("/opt/f/git/git.psm1\\git", None, True),
            ("C:/Program Files/Git/cmd\\git.exe", None, True),
            ("C:\\mods\\M.psm1\\goplace", None, True),
            ("C:\\mods\\M.psd1\\git", None, True),
            ("Place.psm1\\goplace", None, True),
            (".\\Place.psm1\\goplace", None, True),
            ("/opt/f/x\\a/b", None, True),
            # A module by its name, which pwsh looks for on PSModulePath and loads, runs the command it exports by
            # whatever name too, a hyphen-free function's, git's, and a program's included.
            ("Fn3\\goplace3", None, True),
            ("tools\\git", None, True),
            ("tools\\dotnet-format.exe", None, True),
            # . or .. before a single backslash names a file, which PowerShell runs as a program, and so does a name
            # whose last part is a program's after a path of backslashes, a drive's or home's included.
            (".\\Set-Location", None, False),
            ("..\\Set-Location", None, False),
            ("C:Set-Location\\x", None, False),
            ("Microsoft.PowerShell.Management\\Set-Location\\", None, False),
            ("Microsoft.PowerShell.Management\\a/Set-Location", None, False),
            ("C:\\tools\\git", None, False),
            ("C:\\goplace3", None, False),
            ("~\\goplace3", None, False),
            ("Fn3\\a/goplace3", None, False),
            # A module folder by a path of backslashes alone, with a command of no hyphen, the text cannot tell from a
            # program's path: a stated limit.
            ("C:\\mods\\Place\\goplace", None, False),
        ):
            with self.subTest(name=name):
                self.assertEqual(cmdlet, hub_guard.powershell_cmdlet(name))
                self.assertEqual(own, hub_guard.powershell_command(name))
        # A module by its path or its name whose last part is also a program's name may be that program, on Windows as
        # C:/Program Files/Git/cmd\git.exe is, and as tools\git is in a folder tools where no module tools is found,
        # so its git call is read too.
        for name, program in (
            ("/opt/f/git\\git", True),
            ("C:/Program Files/Git/cmd\\git.exe", True),
            ("C:\\mods\\M.psd1\\git", True),
            ("/opt/f/Fn2.psm1\\goplace", True),
            ("/opt/f/Fn2.psm1\\Enter-Place", False),
            ("Microsoft.PowerShell.Management\\Set-Location", False),
            ("tools\\git", True),
            ("Fn3\\goplace3", True),
            ("Fn3\\Enter-Place", False),
            ("C:\\tools\\git", False),
            ("git", False),
        ):
            with self.subTest(name=name, program=program):
                self.assertEqual(program, hub_guard.also_a_program(name))

    def test_a_command_of_a_module_by_its_path_runs_whatever_its_name(self) -> None:
        # pwsh off Windows runs <module path>\<name> as the command that module exports by that name, a function named
        # as no cmdlet is, or as git, included, from a .psm1 and from a module folder alike; pwsh on Windows runs none,
        # and the guard reads each as a command it does not read on every platform.
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            mover = "function goplace { param($Where) Set-Location -LiteralPath $Where }\n"
            (folder / "Fn2.psm1").write_text(mover, encoding="utf-8")
            (folder / "git").mkdir()
            (folder / "git" / "git.psm1").write_text(
                "function git { param($Where) Set-Location -LiteralPath $Where }\n", encoding="utf-8"
            )
            base = folder.as_posix()
            names = [f"{base}/Fn2.psm1\\goplace", f"{base}/git\\git", f"{base}/git/git.psm1\\git"]
            script = (
                "$names = [Console]::In.ReadToEnd() | ConvertFrom-Json; "
                "$target = (Get-Item -LiteralPath $PSHOME).FullName; "
                "ConvertTo-Json -Compress -InputObject @(foreach ($name in $names) { "
                "Set-Location -LiteralPath ([IO.Path]::GetTempPath()); "
                "& $name $target; "
                "(Get-Location).Path -eq $target })"
            )
            moved = json.loads(pwsh(script, json.dumps(names)))
        for name, followed in zip(names, moved, strict=True):
            with self.subTest(name=name):
                self.assertEqual(not platform_support.WINDOWS, followed)
                self.assertTrue(hub_guard.powershell_command(name))
                self.assertIsNone(hub_guard.powershell_cmdlet(name))

    def test_each_alias_the_table_gives_a_cmdlet_is_the_one_powershell_gives_it(self) -> None:
        aliases = [name for name, cmdlet in hub_guard.POWERSHELL_COMMANDS.items() if name != cmdlet]
        script = (
            "$names = [Console]::In.ReadToEnd() | ConvertFrom-Json; "
            "ConvertTo-Json -Compress -InputObject @(foreach ($name in $names) { "
            # By its exact name: Get-Alias -Name reads ? and % as wildcards.
            "$alias = Get-Alias | Where-Object { $_.Name -eq $name } | Select-Object -First 1; "
            "if ($null -eq $alias) { '' } else { $alias.Definition } })"
        )
        resolved = json.loads(pwsh(script, json.dumps(aliases)))
        for name, definition in zip(aliases, resolved, strict=True):
            with self.subTest(alias=name):
                if definition:
                    self.assertEqual(hub_guard.POWERSHELL_COMMANDS[name], definition.lower())
                else:
                    # Where PowerShell gives the name no alias, as ls and cat on Linux, it runs the program, which,
                    # as the cmdlet would, moves no location, so the guard reads it alike either way.
                    self.assertNotIn(
                        hub_guard.POWERSHELL_COMMANDS[name], {"set-location", "push-location", "pop-location"}
                    )


def found_pwsh() -> str:
    found = platform_support.find_pwsh(os.environ.get("PATH", ""))
    if found is None:
        raise AssertionError("pwsh is not installed, and the guard's reader runs in it")
    return found


# Commands beyond the node samples whose reading takes another path: a parse error, which the reader answers with
# its message, text past ASCII, which travels base64-encoded, and a lone surrogate, which has no JSON form.
EDGE_SAMPLES = ("if (", "Get-Date |", "git commit -m 'café ü€'", "git commit -m \ud800", "")


class ResidentReaderTests(unittest.TestCase):
    """The resident pwsh the in-process tests read PowerShell through reads every command as the guard's own pwsh
    start does, keeps nothing from one read to the next, and fails the test that meets it misbehaving."""

    def read(self, command: str) -> tuple[dict[str, Any] | None, list[str], list[str]]:
        reading = hub_guard.Reading(reader_environment(), command)
        with process_limits_held():
            events = hub_guard.powershell_events(command, reading)
        return events, reading.notes, reading.unread

    def test_the_resident_reads_every_node_sample_as_a_real_pwsh_start_does(self) -> None:
        samples = [*NODE_SAMPLES.values(), *EDGE_SAMPLES]
        # No read below starts a pwsh of its own: were powershell_events to start its reader in a way
        # resident_pwsh.reads_its_reader no longer knows, every in-process read would quietly start pwsh again.
        started = AssertionError("a read started a pwsh of its own rather than reading in the resident")
        with (
            mock.patch.object(bounded_process, "run_bounded", side_effect=started),
            resident_pwsh.resident_reads(),
        ):
            resident = {sample: self.read(sample) for sample in samples}
            # The same samples read again in the other order: no read is shaped by the ones before it.
            again = {sample: self.read(sample) for sample in reversed(samples)}
        self.assertEqual(resident, again)
        for name, sample in [*NODE_SAMPLES.items(), *(("edge", sample) for sample in EDGE_SAMPLES)]:
            with self.subTest(type=name, sample=sample):
                self.assertEqual(self.read(sample), resident[sample])
                events = resident[sample][0]
                if name in NODE_SAMPLES and name not in UNSAMPLED:
                    self.assertIsNotNone(events)
                    self.assertIn(name, (events or {}).get("nodes", []))
        self.assertIn("PowerShell would not parse the command", " ".join(resident["if ("][1]))
        self.assertIn("could not hand pwsh the command", " ".join(resident["git commit -m \ud800"][1]))

    def test_only_the_reader_s_own_start_goes_to_the_resident(self) -> None:
        reader = [found_pwsh(), *resident_pwsh.READER_OPTIONS, hub_guard.powershell_reader()]
        self.assertTrue(resident_pwsh.reads_its_reader(reader))
        self.assertFalse(resident_pwsh.reads_its_reader([*reader[:-1], "Get-Date"]))
        self.assertFalse(resident_pwsh.reads_its_reader([reader[0], "-NoProfile", *reader[2:]]))
        real = Finished(0, b"real", b"")
        rows: tuple[tuple[list[str], dict[str, Any]], ...] = (
            (["git", "status"], {"input_bytes": b"x"}),
            ([*reader[:-1], "Get-Date"], {"input_bytes": b"x"}),
            # A start with an option powershell_events does not pass runs as it is.
            (reader, {"input_bytes": b"x", "cwd": Path.cwd()}),
        )
        for command, options in rows:
            with (
                self.subTest(command=command[-1][:20], options=sorted(options)),
                mock.patch.object(bounded_process, "run_bounded", return_value=real) as bounded,
                mock.patch.object(resident_pwsh, "resident", side_effect=AssertionError("not the reader")),
                resident_pwsh.resident_reads() as reads,
            ):
                self.assertEqual(real, reads.run_bounded(command, 5.0, **options))
                bounded.assert_called_once_with(command, 5.0, **options)

    def test_a_read_that_leaves_a_global_behind_is_a_malfunction(self) -> None:
        for reader, kept in (("$global:kept = 1", "variable kept"), ("function global:Kept { }", "function Kept")):
            with self.subTest(reader=reader):
                resident = resident_pwsh.ResidentPwsh(found_pwsh(), reader)
                self.addCleanup(resident.close)
                with self.assertRaisesRegex(resident_pwsh.Malfunction, kept):
                    resident.read(b"", 600.0, None)

    def test_a_malfunction_ends_the_resident_so_no_later_read_sees_what_it_left(self) -> None:
        # Left running, the second read would compare against a $before that already holds the leaked name, and
        # answer "seen" with no malfunction.
        reader = 'if ($global:kept) { "seen" } else { $global:kept = 1; "fresh" }'
        resident = resident_pwsh.ResidentPwsh(found_pwsh(), reader)
        self.addCleanup(resident.close)
        with self.assertRaisesRegex(resident_pwsh.Malfunction, "variable kept"):
            resident.read(b"", 600.0, None)
        self.assertIsNotNone(resident.process.poll())
        with self.assertRaisesRegex(resident_pwsh.Malfunction, "took no input"):
            resident.read(b"", 600.0, None)
        # Every other malfunction ends it too.
        for answer in (b"garbage\n", b"READ a b\n", b""):
            with self.subTest(answer=answer):
                answering = resident_pwsh.ResidentPwsh(found_pwsh(), "")
                self.addCleanup(answering.close)
                answering.answers.put(answer)
                with self.assertRaises(resident_pwsh.Malfunction):
                    answering.read(b"", 600.0, None)
                self.assertIsNotNone(answering.process.poll())

    def test_a_reader_s_own_variables_and_errors_end_with_its_read(self) -> None:
        # The reader's own preference makes its error stop it, as the guard's reader sets it; what it wrote before
        # the error is kept on stdout, and the error is on stderr, as pwsh writes them.
        reader = "$ErrorActionPreference = 'Stop'; $mine = [Console]::In.ReadToEnd(); Write-Output $mine; Write-Error x"
        resident = resident_pwsh.ResidentPwsh(found_pwsh(), reader)
        self.addCleanup(resident.close)
        for payload in (b"first", b"second"):
            with self.subTest(payload=payload):
                finished = resident.read(payload, 600.0, None)
                self.assertEqual((1, payload + b"\n"), (finished.returncode, finished.stdout))
                self.assertIn(b"x", finished.stderr)
        silent = resident_pwsh.ResidentPwsh(found_pwsh(), "")
        self.addCleanup(silent.close)
        self.assertEqual(Finished(0, b"", b""), silent.read(b"", 600.0, None))

    def test_a_resident_that_does_not_answer_in_time_is_ended(self) -> None:
        resident = resident_pwsh.ResidentPwsh(found_pwsh(), "Start-Sleep 60")
        self.addCleanup(resident.close)
        with self.assertRaises(subprocess.TimeoutExpired):
            resident.read(b"", 1.0, None)
        self.assertIsNotNone(resident.process.poll())

    def test_an_answer_that_is_not_one_is_a_malfunction(self) -> None:
        for answer, said in (
            (b"garbage\n", "answered b'garbage"),
            (b"READ x\n", "answered b'READ x"),
            (b"READ a b\n", "answered b'READ a b.*is not base64"),
            (b"", "ended"),
        ):
            with self.subTest(answer=answer):
                resident = resident_pwsh.ResidentPwsh(found_pwsh(), "")
                self.addCleanup(resident.close)
                resident.answers.put(answer)
                with self.assertRaisesRegex(resident_pwsh.Malfunction, said):
                    resident.read(b"", 600.0, None)

    def test_a_resident_that_takes_no_input_is_a_malfunction(self) -> None:
        resident = resident_pwsh.ResidentPwsh(found_pwsh(), "")
        resident.close()
        with self.assertRaisesRegex(resident_pwsh.Malfunction, "took no input"):
            resident.read(b"", 600.0, None)

    def test_a_malfunction_or_a_time_out_fails_the_test_that_met_it_whatever_the_guard_decided(self) -> None:
        class Broken:
            def __init__(self, failure: Exception) -> None:
                self.failure = failure

            def read(self, payload: bytes, timeout: float, output_limit: int | None) -> Finished:
                raise self.failure

        failures: tuple[tuple[Exception, str], ...] = (
            (resident_pwsh.Malfunction("it broke"), "it broke"),
            (subprocess.TimeoutExpired("pwsh", 5), "did not answer within"),
        )
        for failure, met in failures:
            with self.subTest(failure=type(failure).__name__):
                reads: list[tuple[dict[str, Any] | None, list[str], list[str]]] = []
                with (
                    self.assertRaisesRegex(AssertionError, f"the resident pwsh malfunctioned: .*{met}"),
                    mock.patch.object(resident_pwsh, "resident", return_value=Broken(failure)),
                    resident_pwsh.resident_reads(),
                ):
                    reads.append(self.read("git status"))
                # The guard read nothing, as it reads nothing from a pwsh that failed, and the test fails anyway.
                [(events, notes, _)] = reads
                self.assertIsNone(events)
                self.assertTrue(notes)

    def test_a_resident_that_ended_is_started_again_at_the_next_read(self) -> None:
        program = found_pwsh()
        first = resident_pwsh.resident(program)
        first.close()
        second = resident_pwsh.resident(program)
        self.assertIsNot(first, second)
        self.assertIs(second, resident_pwsh.resident(program))
        with resident_pwsh.resident_reads():
            self.assertIsNotNone(self.read("Get-Date")[0])

    def test_a_folder_the_first_read_stood_in_can_be_removed_while_the_resident_runs(self) -> None:
        # The in-process guard reads from inside a test's temporary folder, which the test removes as it ends.
        resident_pwsh.close_all()
        with tempfile.TemporaryDirectory() as folder, contextlib.chdir(folder):
            running = resident_pwsh.resident(found_pwsh())
        self.assertIsNone(running.process.poll())
        self.assertFalse(Path(folder).exists())

    def test_the_process_ending_ends_every_resident(self) -> None:
        running = resident_pwsh.resident(found_pwsh())
        resident_pwsh.close_all()
        self.assertIsNotNone(running.process.poll())
        self.assertIsNot(running, resident_pwsh.resident(found_pwsh()))

    def test_each_stream_is_kept_to_the_output_limit_as_run_bounded_keeps_it(self) -> None:
        self.assertEqual(b"abc", resident_pwsh.kept(b"abc", None))
        self.assertEqual(b"abc", resident_pwsh.kept(b"abc", 3))
        self.assertEqual(b"ab" + CUT_NOTE.format(cut=1, limit=2).encode(), resident_pwsh.kept(b"abc", 2))


class ScanSpellingTests(unittest.TestCase):
    """The spellings of git hub_guard.may_write reads in a command pwsh could not read are ones pwsh runs as git."""

    def test_each_typographic_quote_spelling_the_scan_reads_as_git_is_one_pwsh_runs_it_for(self) -> None:
        # A stub git first on PATH, never the real one, leaving a mark when pwsh runs it.
        with tempfile.TemporaryDirectory() as folder:
            stubs = Path(folder) / "bin"
            stubs.mkdir()
            stub = stubs / "git"
            stub.write_text('#!/bin/sh\n: > "$STUB_MARKS/git"\n', encoding="utf-8")
            stub.chmod(0o755)
            (stubs / "git.cmd").write_text('@type nul > "%STUB_MARKS%\\git"\r\n', encoding="utf-8")
            marks = Path(folder) / "marks"
            environment = {
                **os.environ,
                "PATH": os.pathsep.join([str(stubs), os.environ.get("PATH", "")]),
                "STUB_MARKS": str(marks),
            }
            for command in (
                "g\u2018\u2019it status",
                "g\u201a\u201bit status",
                "g\u201c\u201dit status",
                "g\u201c\u201eit status",
                "& \u2018git\u2019 status",
                "& \u201cgit\u201d status",
            ):
                with self.subTest(command=command):
                    marks.mkdir(exist_ok=True)
                    (marks / "git").unlink(missing_ok=True)
                    subprocess.run(
                        [found_pwsh(), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command],
                        env=environment,
                        capture_output=True,
                        encoding="utf-8",
                        check=False,
                        timeout=120,
                    )
                    self.assertTrue((marks / "git").exists(), f"pwsh did not run git for {command!r}")
                    self.assertEqual(hub_guard.GIT_TRIGGER, hub_guard.may_write(command))
