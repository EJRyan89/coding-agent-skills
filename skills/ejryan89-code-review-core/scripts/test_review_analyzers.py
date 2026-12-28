from __future__ import annotations

import codecs
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, ClassVar, override

sys.path.insert(0, str(Path(__file__).resolve().parent))

from review_analyzers import (
    MAX_SETTINGS,
    UNREAD,
    ConfiguredRules,
    in_dotnet_build,
    inventory,
    inventory_with_rules,
    platform_families,
    reads_settings,
    rule_family,
    rule_key,
    rule_owners,
    tool_key,
    tool_names,
)

# The longest configured ID the inventory keeps: as long as the rule a finding may name.
LONG_RULE = "A" * 99 + "1"
# The characters str.splitlines breaks a line at and text_lines, as YAML 1.2 and CommonMark, does not.
TEXT_SEPARATORS = ("\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029")

SDK_PROJECT = """<?xml version="1.0" encoding="utf-8"?>
<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>net8.0</TargetFramework>
    <AnalysisMode>Recommended</AnalysisMode>
    <AnalysisLevelSecurity>latest-all</AnalysisLevelSecurity>
    <TreatWarningsAsErrors>true</TreatWarningsAsErrors>
    <Nullable>enable</Nullable>
  </PropertyGroup>
  <ItemGroup>
    <PackageReference Include="StyleCop.Analyzers" Version="1.1.118" PrivateAssets="all" />
    <PackageReference Include="Newtonsoft.Json" Version="13.0.3" />
    <PackageReference Include="AsyncFixer" Version="1.6.0" />
    <Analyzer Include="..\\tools\\TeamRules.dll" />
  </ItemGroup>
</Project>
"""
LEGACY_PROJECT = """<?xml version="1.0" encoding="utf-16"?>
<Project ToolsVersion="15.0" xmlns="http://schemas.microsoft.com/developer/msbuild/2003">
  <ItemGroup><PackageReference Include="Roslynator.Analyzers" Version="4.12.0" /></ItemGroup>
</Project>
"""
CENTRAL_PACKAGES = """<Project>
  <ItemGroup>
    <PackageVersion Include="SonarAnalyzer.CSharp" Version="9.0.0" />
    <GlobalPackageReference Include="Meziantou.Analyzer" Version="2.0.0" />
  </ItemGroup>
</Project>
"""
EDITORCONFIG = """root = true

[*.cs]
indent_style = space
dotnet_diagnostic.CA2000.severity = suggestion
dotnet_diagnostic.SA1101.severity = none
dotnet_analyzer_diagnostic.category-Security.severity = error
dotnet_analyzer_diagnostic.severity = warning
"""
PYPROJECT = """[project]
name = "fixture"

[tool.ruff]
line-length = 120

[tool.ruff.lint]
select = ["E", "F", "B"]
ignore = ["B008"]

[tool.mypy]
strict = true
"""


class InventoryTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)

    @override
    def tearDown(self) -> None:
        self.temporary.cleanup()

    def write(self, files: dict[str, str | bytes]) -> list[str]:
        for relative, content in files.items():
            target = self.root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, bytes):
                target.write_bytes(content)
            else:
                target.write_text(content, encoding="utf-8", newline="\n")
        return list(files)

    def settings(self, result: dict[str, Any], path: str) -> list[str]:
        return [entry["setting"] for entry in result["settings"] if entry["file"] == path]

    def test_dotnet_projects_packages_and_severities(self) -> None:
        paths = self.write(
            {
                "src/App/App.csproj": SDK_PROJECT,
                "src/Old/Old.csproj": codecs.BOM_UTF16_LE + LEGACY_PROJECT.encode("utf-16-le"),
                "Directory.Packages.props": CENTRAL_PACKAGES,
                ".editorconfig": EDITORCONFIG,
                "src/App/Program.cs": "class Program {}\n",
            }
        )
        result = inventory(self.root, paths)
        tools = {entry["tool"]: entry["files"] for entry in result["tools"]}
        self.assertEqual(
            {
                "AsyncFixer": ["src/App/App.csproj"],
                "Meziantou.Analyzer": ["Directory.Packages.props"],
                "Microsoft.CodeAnalysis.CSharp.CodeStyle": ["src/App/App.csproj"],
                "Microsoft.CodeAnalysis.NetAnalyzers": ["src/App/App.csproj"],
                "Roslynator.Analyzers": ["src/Old/Old.csproj"],
                "StyleCop.Analyzers": ["src/App/App.csproj"],
                "TeamRules": ["src/App/App.csproj"],
            },
            tools,
            "a central PackageVersion pins a version but adds no analyzer; a legacy project has no SDK analyzers",
        )
        self.assertEqual(
            [
                "<TargetFramework>net8.0</TargetFramework>",
                "<AnalysisMode>Recommended</AnalysisMode>",
                "<AnalysisLevelSecurity>latest-all</AnalysisLevelSecurity>",
                "<TreatWarningsAsErrors>true</TreatWarningsAsErrors>",
            ],
            self.settings(result, "src/App/App.csproj"),
        )
        self.assertEqual(
            [
                "[*.cs] dotnet_diagnostic.CA2000.severity = suggestion",
                "[*.cs] dotnet_diagnostic.SA1101.severity = none",
                "[*.cs] dotnet_analyzer_diagnostic.category-Security.severity = error",
                "[*.cs] dotnet_analyzer_diagnostic.severity = warning",
            ],
            self.settings(result, ".editorconfig"),
        )
        self.assertFalse(result["settings_truncated"])
        self.assertEqual(sorted(tools, key=str.casefold), tool_names(result))

    def test_python_shell_and_javascript_configuration(self) -> None:
        paths = self.write(
            {
                "pyproject.toml": PYPROJECT,
                "tools/ruff.toml": 'extend-select = ["UP"]\n',
                "setup.cfg": "[metadata]\nname = fixture\n\n[flake8]\nmax-line-length = 120\nextend-ignore = E203\n",
                "tox.ini": "[tox]\nenvlist = py311\n",
                "lib/.flake8": "[flake8]\nselect = E,W\n",
                ".shellcheckrc": "# project policy\nenable=require-variable-braces\ndisable=SC1091\n",
                "web/package.json": '{"devDependencies": {"eslint": "^9", "eslint-plugin-react": "^7",'
                ' "@typescript-eslint/eslint-plugin": "^8", "typescript": "^5"}}',
                "PSScriptAnalyzerSettings.psd1": "@{}\n",
                ".semgrep/rules.yml": "rules: []\n",
            }
        )
        result = inventory(self.root, paths)
        self.assertEqual(
            [
                "@typescript-eslint/eslint-plugin",
                "eslint",
                "eslint-plugin-react",
                "flake8",
                "mypy",
                "PSScriptAnalyzer",
                "ruff",
                "Semgrep",
                "ShellCheck",
            ],
            tool_names(result),
            "a setup.cfg or tox.ini without an analyzer section names no analyzer",
        )
        self.assertEqual(
            ['tool.ruff.lint.select = ["E", "F", "B"]', 'tool.ruff.lint.ignore = ["B008"]'],
            self.settings(result, "pyproject.toml"),
        )
        self.assertEqual(['extend-select = ["UP"]'], self.settings(result, "tools/ruff.toml"))
        self.assertEqual(["[flake8] extend-ignore = E203"], self.settings(result, "setup.cfg"))
        self.assertEqual(["[flake8] select = E,W"], self.settings(result, "lib/.flake8"))
        self.assertEqual(["enable=require-variable-braces", "disable=SC1091"], self.settings(result, ".shellcheckrc"))

    def test_a_setting_spread_over_lines_or_padded_is_listed_on_one_line(self) -> None:
        paths = self.write(
            {
                "App.csproj": (
                    '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
                    "<NoWarn>\n    CA1000;\n\tCA2000\u00a0;  CA2007\n</NoWarn>"
                    "</PropertyGroup></Project>"
                ),
                "setup.cfg": "[flake8]\nextend-ignore =\n    E203,\n    W503\u2003\n",
            }
        )
        result = inventory(self.root, paths)
        self.assertEqual(["<NoWarn>CA1000; CA2000 ; CA2007</NoWarn>"], self.settings(result, "App.csproj"))
        self.assertEqual(["[flake8] extend-ignore = E203, W503"], self.settings(result, "setup.cfg"))

    def test_unparseable_files_are_listed_as_unread_and_never_expanded(self) -> None:
        paths = self.write(
            {
                "Broken.csproj": "<Project Sdk='Microsoft.NET.Sdk'><PropertyGroup>",
                "Entities.props": '<?xml version="1.0"?><!DOCTYPE p [<!ENTITY a "aaaa">]><Project>&a;</Project>',
                ".editorconfig": "[*.cs\nbroken",
                "ruff.toml": "select = [\n",
                "pyproject.toml": "not toml = = =\n",
                "package.json": "{not json",
            }
        )
        result = inventory(self.root, paths)
        self.assertEqual(["ruff"], tool_names(result), "a broken pyproject.toml or package.json names no analyzer")
        self.assertEqual(
            [
                (".editorconfig", UNREAD),
                ("Broken.csproj", UNREAD),
                ("Entities.props", UNREAD),
                ("package.json", UNREAD),
                ("pyproject.toml", UNREAD),
                ("ruff.toml", UNREAD),
            ],
            [(entry["file"], entry["setting"]) for entry in result["settings"]],
        )

    def test_content_any_parser_raises_on_is_listed_unread_and_the_other_files_still_read(self) -> None:
        deep_array, overlong = "[" * 100_000 + "]" * 100_000, "9" * (sys.get_int_max_str_digits() + 1)
        paths = self.write(
            {
                "a/ruff.toml": f"select = {deep_array}\n",
                "b/.ruff.toml": f"line-length = {overlong}\n",
                "c/pyproject.toml": f"[tool.ruff]\nselect = {deep_array}\n",
                "d/pyproject.toml": f"[tool.mypy]\nlimit = {overlong}\n",
                "e/package.json": '{"devDependencies": {"eslint": ' + deep_array + "}}",
                "f/package.json": '{"devDependencies": {"eslint": ' + overlong + "}}",
                "g/package.json": '{"devDependencies": {"eslint-plugin-\\ud800": "1", "eslint": "1"}}',
                "h/ruff.toml": 'select = ["E"]\n',
            }
        )
        result = inventory(self.root, paths)
        self.assertEqual({"ruff": ["a/ruff.toml", "b/.ruff.toml", "h/ruff.toml"]}, self.tools(result))
        self.assertEqual(
            [*((path, UNREAD) for path in paths[:-1]), ("h/ruff.toml", 'select = ["E"]')],
            [(entry["file"], entry["setting"]) for entry in result["settings"]],
            "a lone surrogate, which no UTF-8 file holds, leaves a package.json unread",
        )

    def test_settings_are_bounded(self) -> None:
        lines = "".join(f"dotnet_diagnostic.CA{index:04d}.severity = none\n" for index in range(MAX_SETTINGS + 5))
        result = inventory(self.root, self.write({".globalconfig": "is_global = true\n" + lines}))
        self.assertEqual(MAX_SETTINGS, len(result["settings"]))
        self.assertEqual("is_global = true", result["settings"][0]["setting"])
        self.assertTrue(result["settings_truncated"])

    def test_a_settings_file_it_cannot_parse_past_the_cap_is_still_listed_unread(self) -> None:
        lines = "".join(f"disable=SC{index:04d}\n" for index in range(MAX_SETTINGS + 1))
        paths = self.write({".shellcheckrc": lines, "z/pyproject.toml": "[tool.ruff\n", "z/.ruff.toml": "select = [\n"})
        result = inventory(self.root, paths)
        self.assertTrue(result["settings_truncated"])
        self.assertEqual(MAX_SETTINGS + 2, len(result["settings"]))
        self.assertEqual([UNREAD], self.settings(result, "z/pyproject.toml"))
        self.assertEqual([UNREAD], self.settings(result, "z/.ruff.toml"))
        self.assertEqual(["z/.ruff.toml"], self.tools(result)["ruff"])

    def test_a_tool_lists_a_bounded_number_of_files(self) -> None:
        paths = self.write({f"src/P{index:02d}/P.csproj": SDK_PROJECT for index in range(12)})
        entry = next(item for item in inventory(self.root, paths)["tools"] if item["tool"] == "StyleCop.Analyzers")
        self.assertEqual(10, len(entry["files"]))
        self.assertEqual(2, entry["more_files"])

    def tools(self, result: dict[str, Any]) -> dict[str, list[str]]:
        return {entry["tool"]: entry["files"] for entry in result["tools"]}

    def test_an_empty_snapshot_has_the_schema_and_nothing_else(self) -> None:
        result = inventory(self.root, [])
        self.assertEqual({"schema_version": 1, "tools": [], "settings": [], "settings_truncated": False}, result)
        self.assertEqual([], tool_names(result))

    def test_sdk_analyzers_follow_the_project_kind(self) -> None:
        sdk = '<Project Sdk="Microsoft.NET.Sdk"></Project>\n'
        paths = self.write(
            {
                "vb/App.vbproj": sdk,
                "fs/App.fsproj": sdk,
                "element/App.csproj": '<Project><Sdk Name="Microsoft.NET.Sdk" /></Project>\n',
                "upper/App.CSPROJ": sdk,
                "empty/App.csproj": '<Project Sdk=""></Project>\n',
                "Directory.Build.props": sdk,
                "build/Common.targets": sdk,
            }
        )
        self.assertEqual(
            {
                "Microsoft.CodeAnalysis.CSharp.CodeStyle": ["element/App.csproj", "upper/App.CSPROJ"],
                "Microsoft.CodeAnalysis.NetAnalyzers": [
                    "element/App.csproj",
                    "fs/App.fsproj",
                    "upper/App.CSPROJ",
                    "vb/App.vbproj",
                ],
                "Microsoft.CodeAnalysis.VisualBasic.CodeStyle": ["vb/App.vbproj"],
            },
            self.tools(inventory(self.root, paths)),
            "an F# project has no code-style analyzer, an empty Sdk is not SDK-style, "
            "and props or targets are not projects",
        )

    def test_analyzer_items_and_analysis_properties(self) -> None:
        paths = self.write(
            {
                "build/Analyzers.targets": """<Project>
  <PropertyGroup>
    <NoWarn>CS1591;
      CA2007</NoWarn>
    <RunAnalyzers>  </RunAnalyzers>
    <WarningsAsErrors><Nested>CA1000</Nested></WarningsAsErrors>
    <AnalysisLevelStyle> latest </AnalysisLevelStyle>
    <LangVersion>latest</LangVersion>
    <CodeAnalysisRuleSet>team.ruleset</CodeAnalysisRuleSet>
  </PropertyGroup>
  <ItemGroup>
    <PackageReference Update="Ignored.Analyzers" Version="1.0.0" />
    <PackageReference Include="   " Version="1.0.0" />
    <PackageReference Include=" Padded.Analyzers " Version="1.0.0" />
    <PackageReference Include="British.Analysers" Version="1.0.0" />
    <PackageReference Include="asyncfixer" Version="1.0.0" />
    <PackageReference Include="Serilog" Version="1.0.0" />
    <PackageVersion Include="Pinned.Analyzers" Version="1.0.0" />
    <Reference Include="Referenced.Analyzers" />
    <Analyzer Include="tools\\Rules.Custom.dll" />
    <Analyzer Include="" />
  </ItemGroup>
</Project>
"""
            }
        )
        result = inventory(self.root, paths)
        self.assertEqual(["asyncfixer", "British.Analysers", "Padded.Analyzers", "Rules.Custom"], tool_names(result))
        self.assertEqual(
            [
                "<NoWarn>CS1591; CA2007</NoWarn>",
                "<AnalysisLevelStyle>latest</AnalysisLevelStyle>",
                "<CodeAnalysisRuleSet>team.ruleset</CodeAnalysisRuleSet>",
            ],
            self.settings(result, "build/Analyzers.targets"),
            "blank properties, properties with child elements, and unrelated properties are not settings",
        )

    def test_a_package_names_an_analyzer_only_as_nuget_compares_its_id(self) -> None:
        # NuGet compares ids with .NET's ordinal comparison ignoring case, under which a long s is no s: these two are
        # other packages than AsyncFixer and an analyser, while an id in another ASCII case is the same package.
        names = ("A\u017fyncfixer", "Foo.Analy\u017fer", "ASYNCFIXER", "Foo.ANALYSER")
        references = "".join(f'<PackageReference Include="{name}" Version="1.0.0" />' for name in names)
        paths = self.write({"App.csproj": f"<Project><ItemGroup>{references}</ItemGroup></Project>"})
        self.assertEqual(["ASYNCFIXER", "Foo.ANALYSER"], tool_names(inventory(self.root, paths)))

    def test_analyzer_items_merge_only_as_nuget_compares_their_names(self) -> None:
        # A long s is no s to NuGet's ordinal comparison, so these are two tools, while another ASCII case is one.
        items = ("a/A\u017fyncFixer.dll", "b/AsyncFixer.dll", "c/ASYNCFIXER.dll")
        analyzers = "".join(f'<Analyzer Include="{item}" />' for item in items)
        paths = self.write({"App.csproj": f"<Project><ItemGroup>{analyzers}</ItemGroup></Project>"})
        self.assertEqual(["A\u017fyncFixer", "AsyncFixer"], tool_names(inventory(self.root, paths)))

    def test_namespaced_legacy_properties_are_read(self) -> None:
        paths = self.write(
            {
                "Legacy.csproj": """<?xml version="1.0" encoding="utf-8"?>
<Project ToolsVersion="15.0" xmlns="http://schemas.microsoft.com/developer/msbuild/2003">
  <PropertyGroup><TreatWarningsAsErrors>true</TreatWarningsAsErrors></PropertyGroup>
</Project>
"""
            }
        )
        result = inventory(self.root, paths)
        self.assertEqual([], tool_names(result))
        self.assertEqual(
            ["<TreatWarningsAsErrors>true</TreatWarningsAsErrors>"], self.settings(result, "Legacy.csproj")
        )

    def test_a_tool_merges_case_insensitively_under_its_first_name_in_path_order(self) -> None:
        paths = self.write(
            {
                "B/B.csproj": "<Project><ItemGroup><PackageReference "
                'Include="stylecop.analyzers" /></ItemGroup></Project>',
                "a/A.csproj": "<Project><ItemGroup><PackageReference "
                'Include="StyleCop.Analyzers" /></ItemGroup></Project>',
            }
        )
        self.assertEqual(
            [{"tool": "StyleCop.Analyzers", "files": ["a/A.csproj", "B/B.csproj"]}],
            inventory(self.root, paths)["tools"],
        )

    def test_settings_follow_path_order_whatever_the_input_order(self) -> None:
        paths = self.write(
            {
                "z/.shellcheckrc": "disable=SC2034\n",
                "A/.shellcheckrc": "disable=SC1091\n",
                "m/.shellcheckrc": "disable=SC2086\n",
            }
        )
        self.assertEqual(
            ["A/.shellcheckrc", "m/.shellcheckrc", "z/.shellcheckrc"],
            [entry["file"] for entry in inventory(self.root, paths)["settings"]],
        )

    def test_editorconfig_and_globalconfig_severities(self) -> None:
        paths = self.write(
            {
                "config/team.globalconfig": "is_global = true\nglobal_level = 100\n"
                "dotnet_diagnostic.CA1000.severity = warning\n"
                "build_property.RootNamespace = App\n",
                ".editorconfig": "root = true\n"
                "IS_GLOBAL = false\n"
                "# dotnet_diagnostic.CA0001.severity = none\n"
                "; dotnet_diagnostic.CA0002.severity = none\n"
                "[*.cs]\n"
                "DOTNET_DIAGNOSTIC.IDE0005.SEVERITY = error\n"
                "dotnet_diagnostic.severity = none\n"
                "dotnet_style_qualification_for_field = false:warning\n"
                "dotnet_diagnostic.CA1001.severityx = none\n"
                "dotnet_diagnostic.CA1002.severity = none\n"
                "dotnet_diagnostic.CA1002.severity = error\n"
                "[DEFAULT]\n"
                "dotnet_diagnostic.CA1003.severity = 100%\n",
            }
        )
        result = inventory(self.root, paths)
        self.assertEqual([], tool_names(result), "severities configure analyzers but do not name one")
        self.assertEqual(
            [
                "IS_GLOBAL = false",
                "[*.cs] DOTNET_DIAGNOSTIC.IDE0005.SEVERITY = error",
                "[*.cs] dotnet_diagnostic.severity = none",
                "[*.cs] dotnet_diagnostic.CA1002.severity = error",
                "[DEFAULT] dotnet_diagnostic.CA1003.severity = 100%",
            ],
            self.settings(result, ".editorconfig"),
            "a repeated key keeps its last value, and DEFAULT is a plain section",
        )
        self.assertEqual(
            ["is_global = true", "global_level = 100", "dotnet_diagnostic.CA1000.severity = warning"],
            self.settings(result, "config/team.globalconfig"),
        )

    def test_an_indented_editorconfig_line_is_its_own_setting(self) -> None:
        # EditorConfig has no continuation lines, so configparser folded CA2000 into CA1000's value.
        paths = self.write(
            {
                ".editorconfig": "[*.cs]\n"
                "dotnet_diagnostic.CA1000.severity = warning\n"
                "    dotnet_diagnostic.CA2000.severity = error\n",
                "team.globalconfig": "  is_global = true\n"
                "dotnet_diagnostic.CA1000.severity = warning\n"
                "\tdotnet_diagnostic.CA2000.severity = error\n",
            }
        )
        result = inventory(self.root, paths)
        self.assertEqual(
            ["[*.cs] dotnet_diagnostic.CA1000.severity = warning", "[*.cs] dotnet_diagnostic.CA2000.severity = error"],
            self.settings(result, ".editorconfig"),
        )
        self.assertEqual(
            [
                "is_global = true",
                "dotnet_diagnostic.CA1000.severity = warning",
                "dotnet_diagnostic.CA2000.severity = error",
            ],
            self.settings(result, "team.globalconfig"),
        )

    def test_editorconfig_and_globalconfig_lines_are_read_as_the_compiler_reads_them(self) -> None:
        paths = self.write(
            {
                # A colon separates a key from its value; a # or ; after a value or a header starts a comment; a
                # form feed, which str.splitlines breaks at, is within a line; a next line ends one; and a key the
                # compiler lowers to the same one is the same key.
                ".editorconfig": "[*.cs] # C# files\n"
                "dotnet_diagnostic.CA1000.severity: warning\n"
                "dotnet_diagnostic.CA2000.severity = error ; too noisy\n"
                "dotnet_diagnostic.CA3000.severity = none # \f note\n"
                "dotnet_diagnostic.CA4000.severity = error\x85dotnet_diagnostic.CA5000.severity = none\n"
                "dotnet_diagnostic.CA6000.severity = error\n"
                "DOTNET_DIAGNOSTIC.CA6000.SEVERITY = none\n",
                "team.globalconfig": "is_global: true # every project\nglobal_level = 100\n",
            }
        )
        result = inventory(self.root, paths)
        self.assertEqual(
            [
                "[*.cs] dotnet_diagnostic.CA1000.severity = warning",
                "[*.cs] dotnet_diagnostic.CA2000.severity = error",
                "[*.cs] dotnet_diagnostic.CA3000.severity = none",
                "[*.cs] dotnet_diagnostic.CA4000.severity = error",
                "[*.cs] dotnet_diagnostic.CA5000.severity = none",
                "[*.cs] DOTNET_DIAGNOSTIC.CA6000.SEVERITY = none",
            ],
            self.settings(result, ".editorconfig"),
        )
        self.assertEqual(["is_global = true", "global_level = 100"], self.settings(result, "team.globalconfig"))

    def test_editorconfig_lines_that_are_neither_section_nor_setting_leave_it_unread(self) -> None:
        for text in ("[*.cs]\nbroken\n", "[*.cs]\n  = error\n", "[]\nroot = true\n"):
            with self.subTest(text=text):
                result = inventory(self.root, self.write({".editorconfig": text}))
                self.assertEqual([UNREAD], self.settings(result, ".editorconfig"))

    def test_ruff_and_pyproject_tool_tables(self) -> None:
        paths = self.write(
            {
                "a/pyproject.toml": '[tool.ruff]\nselect = ["E"]\n[tool.ruff.lint]\nextend-select = ["I"]\n'
                "[tool.pylint]\n[tool.pyright]\n[tool.bandit]\n"
                '[tool.flake8]\nextend-ignore = ["E203"]\nmax-line-length = 120\n',
                "b/pyproject.toml": "tool = 1\n",
                "c/pyproject.toml": '[project]\nname = "fixture"\n',
                "d/pyproject.toml": "[tool]\nruff = 1\nflake8 = 2\n",
                "e/ruff.toml": "lint = 1\nline-length = 100\n",
                "f/.ruff.toml": '[lint]\nignore = ["É501"]\nextend-ignore = []\n',
            }
        )
        result = inventory(self.root, paths)
        self.assertEqual(
            {
                "bandit": ["a/pyproject.toml"],
                "flake8": ["a/pyproject.toml", "d/pyproject.toml"],
                "pylint": ["a/pyproject.toml"],
                "pyright": ["a/pyproject.toml"],
                "ruff": ["a/pyproject.toml", "e/ruff.toml", "f/.ruff.toml"],
            },
            self.tools(result),
            "a pyproject names a tool by its section, but ruff only when its section is a table",
        )
        self.assertEqual(
            [
                'tool.ruff.select = ["E"]',
                'tool.ruff.lint.extend-select = ["I"]',
                'tool.flake8.extend-ignore = ["E203"]',
            ],
            self.settings(result, "a/pyproject.toml"),
        )
        self.assertEqual([], self.settings(result, "e/ruff.toml"))
        self.assertEqual(['lint.ignore = ["É501"]', "lint.extend-ignore = []"], self.settings(result, "f/.ruff.toml"))

    def test_flake8_setup_cfg_and_tox_ini(self) -> None:
        paths = self.write(
            {
                "setup.cfg": "[mypy]\nstrict = True\n[pylint.MESSAGES CONTROL]\ndisable = C0114\n"
                "[flake8]\nSelect = E,W\nextend_ignore =\n    E203,\n    W503\nmax-line-length = 120\n",
                "tox.ini": "[flake8]\nextend-select = B\n",
                "pkg/setup.cfg": "[mypy-pkg.*]\nignore_missing_imports = True\n",
                "lib/.flake8": "[other]\nselect = E\n",
                "bad/.flake8": "select = E\n",
                "bad/setup.cfg": "select = E\n",
                "bad/tox.ini": "[flake8\n",
            }
        )
        result = inventory(self.root, paths)
        self.assertEqual(
            {
                "flake8": ["bad/.flake8", "lib/.flake8", "setup.cfg", "tox.ini"],
                "mypy": ["setup.cfg"],
                "pylint": ["setup.cfg"],
            },
            self.tools(result),
            "a per-module mypy section alone, or a broken setup.cfg or tox.ini, names no analyzer",
        )
        self.assertEqual(
            ["[flake8] select = E,W", "[flake8] extend_ignore = E203, W503"], self.settings(result, "setup.cfg")
        )
        self.assertEqual(["[flake8] extend-select = B"], self.settings(result, "tox.ini"))
        self.assertEqual([], self.settings(result, "lib/.flake8"), "a .flake8 names flake8 even without the section")
        self.assertEqual(
            [("bad/.flake8", UNREAD), ("bad/setup.cfg", UNREAD), ("bad/tox.ini", UNREAD)],
            [(entry["file"], entry["setting"]) for entry in result["settings"] if entry["file"].startswith("bad/")],
        )

    def test_a_shared_ini_file_names_a_tool_only_by_a_section_the_tool_itself_reads(self) -> None:
        # flake8 and mypy look their one section up exactly; pylint reads `pylint` and each section `pylint.` starts.
        for section, tools in {
            "flake8": ["flake8"],
            "FLAKE8": [],
            "\ufb02ake8": [],
            "mypy": ["mypy"],
            "MyPy": [],
            "pylint": ["pylint"],
            "pylint.MESSAGES CONTROL": ["pylint"],
            "pylint.messages control": ["pylint"],
            "pylint.main": ["pylint"],
            "Pylint.main": [],
            "PYLINT": [],
            "pylintrc": [],
        }.items():
            for name in ("setup.cfg", "tox.ini"):
                with self.subTest(section=section, name=name):
                    result = inventory(self.root, self.write({name: f"[{section}]\nselect = E\n"}))
                    self.assertEqual(tools, tool_names(result))
                    settings = ["[flake8] select = E"] if section == "flake8" else []
                    self.assertEqual(settings, self.settings(result, name))
        result = inventory(self.root, self.write({".flake8": "[FLAKE8]\nselect = E\n"}))
        self.assertEqual((["flake8"], []), (tool_names(result), self.settings(result, ".flake8")))

    def test_a_tool_is_keyed_as_nuget_compares_ids_and_a_rule_as_the_compiler_lowers_it(self) -> None:
        self.assertEqual(tool_key("StyleCop.Analyzers"), tool_key("stylecop.ANALYZERS"))
        self.assertEqual(tool_key("\u00c9quipe.Analyzers"), tool_key("\u00e9quipe.analyzers"))
        for other in ("\u017ftylecop.analyzers", "\u212aestrel", "\u0130DE"):
            self.assertNotEqual(tool_key(other), tool_key(other.casefold()), other)
        for spelling in ("ide0005", "IDE0005", "\u0130DE0005"):
            self.assertEqual("ide0005", rule_key(spelling))
        self.assertNotEqual(rule_key("s1000"), rule_key("\u017f1000"))

    def test_shellcheck_directives(self) -> None:
        paths = self.write(
            {
                "shellcheckrc": "\n   \n  # indented comment\n  source-path=SCRIPTDIR  \nexternal-sources=true\n",
                "empty/.shellcheckrc": "",
            }
        )
        result = inventory(self.root, paths)
        self.assertEqual([{"tool": "ShellCheck", "files": ["empty/.shellcheckrc", "shellcheckrc"]}], result["tools"])
        self.assertEqual(["source-path=SCRIPTDIR", "external-sources=true"], self.settings(result, "shellcheckrc"))
        self.assertEqual([], self.settings(result, "empty/.shellcheckrc"))

    def test_a_shellcheckrc_line_ends_at_a_line_feed_alone_as_shellcheck_reads_it(self) -> None:
        for separator in ("\r", *TEXT_SEPARATORS):
            with self.subTest(separator=f"U+{ord(separator):04X}"):
                paths = self.write({".shellcheckrc": f"disable=SC1091{separator}SC2034\r\nexternal-sources=true\n"})
                result = inventory(self.root, paths)
                self.assertEqual(
                    ["disable=SC1091 SC2034", "external-sources=true"], self.settings(result, ".shellcheckrc")
                )

    def test_package_json_names_eslint_and_its_plugins(self) -> None:
        paths = self.write(
            {
                "a/package.json": '{"eslintConfig": {}, "dependencies": '
                '{"eslint-plugin": "1", "@acme/eslint-plugin": "1",'
                ' "@acme/eslint-plugin-rules": "1", "eslint-config-airbnb": "1", "@eslint/js": "1",'
                ' "typescript-eslint": "1"}, "peerDependencies": {"eslint-plugin-peer": "1"}}',
                "b/package.json": '["eslint"]',
                "c/package.json": '{"dependencies": ["eslint"], "devDependencies": "eslint"}',
            }
        )
        self.assertEqual(
            {
                "@acme/eslint-plugin": ["a/package.json"],
                "@acme/eslint-plugin-rules": ["a/package.json"],
                "eslint": ["a/package.json"],
                "eslint-plugin": ["a/package.json"],
            },
            self.tools(inventory(self.root, paths)),
            "configs, peers, and non-object documents or groups name nothing",
        )

    def test_named_configuration_files_are_listed_without_being_read(self) -> None:
        paths = [
            ".pylintrc",
            "mypy.ini",
            "web/biome.jsonc",
            "go/.golangci.toml",
            "rs/clippy.toml",
            "java/checkstyle.xml",
            ".rubocop.yml",
            "ui/eslint.config.mjs",
            ".semgrep.yml",
            ".semgrep/a/b.yaml",
            ".semgrep/rules.json",
            "sub/.semgrep/rules.yml",
            "README.md",
            "pyproject.toml.bak",
        ]
        result = inventory(self.root, paths)  # none of these files exists
        self.assertEqual(
            {
                "Biome": ["web/biome.jsonc"],
                "Checkstyle": ["java/checkstyle.xml"],
                "Clippy": ["rs/clippy.toml"],
                "eslint": ["ui/eslint.config.mjs"],
                "golangci-lint": ["go/.golangci.toml"],
                "mypy": ["mypy.ini"],
                "pylint": [".pylintrc"],
                "RuboCop": [".rubocop.yml"],
                "Semgrep": [".semgrep.yml", ".semgrep/a/b.yaml"],
            },
            self.tools(result),
            "Semgrep rules count only as YAML under the top-level .semgrep folder",
        )
        self.assertEqual([], result["settings"])

    def test_undecodable_or_missing_files(self) -> None:
        invalid = b"\x80 not utf-8\n"
        paths = self.write(
            dict.fromkeys(
                (
                    ".editorconfig",
                    "a/App.csproj",
                    "b/team.globalconfig",
                    "c/.shellcheckrc",
                    "d/ruff.toml",
                    "e/.ruff.toml",
                    "f/.flake8",
                    "g/setup.cfg",
                    "h/tox.ini",
                    "i/pyproject.toml",
                    "j/package.json",
                ),
                invalid,
            )
        )
        result = inventory(self.root, [*paths, "missing/.editorconfig", "missing/setup.cfg"])
        self.assertEqual(
            [(path, UNREAD) for path in (*paths, "missing/.editorconfig", "missing/setup.cfg")],
            [(entry["file"], entry["setting"]) for entry in result["settings"]],
        )
        # A file whose name alone names its tool still names it, as when it cannot be parsed, so a reviewer can
        # report that tool's coverage. A Windows-1252 comment once hid ShellCheck entirely.
        self.assertEqual(
            {"ShellCheck": ["c/.shellcheckrc"], "ruff": ["d/ruff.toml", "e/.ruff.toml"], "flake8": ["f/.flake8"]},
            self.tools(result),
        )

    def test_encodings_and_declarations(self) -> None:
        sdk = (
            '<?xml version="1.0" encoding="windows-1252"?>\n<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
            "<NoWarn>CS1591;é</NoWarn></PropertyGroup></Project>\n"
        )
        paths = self.write(
            {
                "be/App.csproj": codecs.BOM_UTF16_BE + sdk.encode("utf-16-be"),
                "bom/App.csproj": codecs.BOM_UTF8 + sdk.encode("utf-8"),
                ".editorconfig": codecs.BOM_UTF8 + b"[*.cs]\ndotnet_diagnostic.CA1000.severity = none\n",
                "Comment.props": "<Project><!-- see <!DOCTYPE in the docs --></Project>",
            }
        )
        result = inventory(self.root, paths)
        self.assertEqual(["be/App.csproj", "bom/App.csproj"], self.tools(result)["Microsoft.CodeAnalysis.NetAnalyzers"])
        self.assertEqual(
            ["<NoWarn>CS1591;é</NoWarn>"],
            self.settings(result, "be/App.csproj"),
            "a declaration naming another encoding never overrides the decoded text",
        )
        self.assertEqual(["<NoWarn>CS1591;é</NoWarn>"], self.settings(result, "bom/App.csproj"))
        self.assertEqual(["[*.cs] dotnet_diagnostic.CA1000.severity = none"], self.settings(result, ".editorconfig"))
        self.assertEqual([UNREAD], self.settings(result, "Comment.props"), "any declaration text refuses the file")

    def test_a_project_that_imports_its_sdk_is_sdk_style(self) -> None:
        paths = self.write(
            {
                "imported/App.csproj": (
                    '<Project><Import Project="Sdk.props" Sdk="Microsoft.NET.Sdk" />'
                    '<Import Project="Sdk.targets" Sdk="Microsoft.NET.Sdk" /></Project>\n'
                ),
                "legacy/App.csproj": '<Project><Import Project="Common.targets" /></Project>\n',
            }
        )
        tools = self.tools(inventory(self.root, paths))
        self.assertEqual(["imported/App.csproj"], tools["Microsoft.CodeAnalysis.NetAnalyzers"])
        self.assertEqual(["imported/App.csproj"], tools["Microsoft.CodeAnalysis.CSharp.CodeStyle"])

    def test_a_project_with_a_byte_that_is_not_utf8_is_read_as_the_dotnet_skills_read_it(self) -> None:
        project = (
            b'<Project Sdk="Microsoft.NET.Sdk"><!-- caf\xe9 --><PropertyGroup>'
            b"<AnalysisLevel>latest</AnalysisLevel></PropertyGroup></Project>\n"
        )
        paths = self.write({"App.csproj": project, ".editorconfig": b"# caf\xe9\n[*.cs]\nindent_size = 4\n"})
        result = inventory(self.root, paths)
        self.assertEqual(["App.csproj"], self.tools(result)["Microsoft.CodeAnalysis.NetAnalyzers"])
        self.assertEqual(["<AnalysisLevel>latest</AnalysisLevel>"], self.settings(result, "App.csproj"))
        self.assertEqual(
            [UNREAD], self.settings(result, ".editorconfig"), "a file of any other format is decoded strictly"
        )

    def test_settings_truncate_only_past_four_hundred(self) -> None:
        for count, truncated in ((400, False), (401, True)):
            with self.subTest(count=count):
                lines = "".join(f"disable=SC{index:04d}\n" for index in range(count))
                result = inventory(self.root, self.write({f"n{count}/.shellcheckrc": lines}))
                self.assertEqual(400, len(result["settings"]))
                self.assertEqual("disable=SC0399", result["settings"][-1]["setting"])
                self.assertEqual(truncated, result["settings_truncated"])

    def test_more_files_appears_only_past_ten(self) -> None:
        for count, more in ((10, None), (11, 1)):
            with self.subTest(count=count):
                paths = self.write({f"n{count}/P{index:02d}/.shellcheckrc": "" for index in range(count)})
                entry = inventory(self.root, paths)["tools"][0]
                self.assertEqual(paths[:10], entry["files"])
                self.assertEqual(more, entry.get("more_files"))
                self.assertEqual({"tool", "files"} | ({"more_files"} if more else set()), set(entry))

    def test_configured_rules_are_the_diagnostic_ids_every_read_analyzer_settings_file_names(self) -> None:
        paths = self.write(
            {
                ".editorconfig": "root = true\n"
                "[*.cs]\n"
                "dotnet_diagnostic.CT2021.severity = error\n"
                "DOTNET_DIAGNOSTIC.ide0005.SEVERITY = warning\n"
                "dotnet_diagnostic.IDE0005.severity = none\n"
                "dotnet_diagnostic.severity = none\n"
                "dotnet_analyzer_diagnostic.category-Style.severity = error\n"
                "dotnet_diagnostic.CA1001.severityx = none\n"
                "dotnet_diagnostic.Not.a.rule.severity = none\n"
                "dotnet_diagnostic.CA2000\u00ff.severity = none\n"
                "dotnet_diagnostic.LindhartAnalyserMissingAwaitWarning.severity = warning\n"
                "dotnet_diagnostic.AsyncifyInvocation.severity = warning\n"
                "dotnet_diagnostic.Contoso_Rule1.severity = warning\n"
                "dotnet_diagnostic._Leading.severity = warning\n"
                "dotnet_diagnostic.1001.severity = warning\n"
                f"dotnet_diagnostic.{LONG_RULE}.severity = warning\n"
                f"dotnet_diagnostic.{LONG_RULE}2.severity = warning\n"
                "# dotnet_diagnostic.CA0001.severity = none\n",
                "config/team.globalconfig": "is_global = true\ndotnet_diagnostic.MSTEST0001.severity = error\n",
                "broken/.editorconfig": "[*.cs]\ndotnet_diagnostic.SA1000.severity = error\nbroken\n",
            }
        )
        result, configured = inventory_with_rules(self.root, paths)
        self.assertEqual(inventory(self.root, paths), result, "the inventory itself is unchanged")
        self.assertEqual(
            ConfiguredRules(
                [
                    LONG_RULE,
                    "AsyncifyInvocation",
                    "Contoso_Rule1",
                    "CT2021",
                    "IDE0005",
                    "LindhartAnalyserMissingAwaitWarning",
                    "MSTEST0001",
                ],
                truncated=True,
            ),
            configured,
            "a key in another case is one rule under its last spelling; a category, a comment, or an ID not shaped "
            "as an ASCII identifier of at most 100 characters is no rule; and a file left unread configures none, so "
            "the rules are not known to be all",
        )

    def configured(self, files: dict[str, str | bytes]) -> ConfiguredRules:
        with tempfile.TemporaryDirectory() as folder:
            self.root = Path(folder)
            return inventory_with_rules(self.root, self.write(files))[1]

    def test_the_rule_ids_msbuild_properties_name_are_configured(self) -> None:
        for name in ("NoWarn", "WarningsAsErrors", "WarningsNotAsErrors", "nowarn", "WARNINGSASERRORS"):
            for path in ("App.csproj", "App.vbproj", "Directory.Build.props", "build/Team.targets"):
                with self.subTest(name=name, path=path):
                    value = "SA1600; CA2007 ,\n RCS1018;"
                    text = f"<Project><PropertyGroup><{name}>{value}</{name}></PropertyGroup></Project>"
                    self.assertEqual(
                        ConfiguredRules(["CA2007", "RCS1018", "SA1600"], truncated=False), self.configured({path: text})
                    )

    def test_a_condition_and_a_comment_leave_a_property_s_rules_configured(self) -> None:
        # No condition is evaluated: the repository names the rule in some build.
        text = (
            "<Project><PropertyGroup Condition=\"'$(CI)' == 'true'\">"
            "<NoWarn Condition=\"'$(Team)' != ''\">SA1600;<!-- why -->SA1601</NoWarn>"
            "</PropertyGroup></Project>"
        )
        self.assertEqual(ConfiguredRules(["SA1600", "SA1601"], truncated=False), self.configured({"A.csproj": text}))

    def test_a_property_s_reference_to_one_of_the_three_it_is_read_with_adds_nothing(self) -> None:
        for reference in ("$(NoWarn)", "$(nowarn)", "$(WarningsAsErrors)", "$(WarningsNotAsErrors)"):
            for value in (f"{reference};SA1600", f"SA1600,{reference}", f"{reference}SA1600"):
                with self.subTest(value=value):
                    text = f"<Project><PropertyGroup><NoWarn>{value}</NoWarn></PropertyGroup></Project>"
                    self.assertEqual(ConfiguredRules(["SA1600"], truncated=False), self.configured({"A.csproj": text}))

    def test_a_property_holding_an_expression_names_no_rule_and_says_the_rules_may_not_be_all(self) -> None:
        for expression in (
            "$(TeamNoWarn)",
            "$(NoWarnTeam)",
            "$(NoWarn.Replace(';SA1601', ''))",
            "$(NoWarn);$([MSBuild]::Escape('SA1601;SA1602'))",
            "$(NoWarn\u017f)",
            "@(TeamRules)",
            "%(TeamRules.Identity)",
            "SA1601%3BSA1602",
        ):
            with self.subTest(expression=expression):
                text = f"<Project><PropertyGroup><NoWarn>{expression};SA1600</NoWarn></PropertyGroup></Project>"
                self.assertEqual(ConfiguredRules([], truncated=True), self.configured({"A.csproj": text}))
        text = "<Project><PropertyGroup><TargetFramework>$(Team)</TargetFramework></PropertyGroup></Project>"
        self.assertEqual(ConfiguredRules([], truncated=False), self.configured({"A.csproj": text}), "names no rules")

    def test_a_number_alone_is_the_compiler_s_own_warning_and_a_malformed_id_is_none(self) -> None:
        # The compiler reads 1591 as CS1591 and 168 as CS0168, or as BC in Visual Basic, and splits at `;` and `,`
        # alone, so `1591 168` names nothing.
        for value, rules in (
            ("1591;168", ["BC0168", "BC1591", "CS0168", "CS1591"]),
            ("1591 168;SA1600 SA1601", []),
            ("\u0661\u0665\u0669\u0661;CA2000\u00ff;Ignore-prior;" + "9" * 101, []),
            (f"{LONG_RULE};{LONG_RULE}2;nullable", [LONG_RULE, "nullable"]),
        ):
            with self.subTest(value=value):
                text = f"<Project><PropertyGroup><NoWarn>{value}</NoWarn></PropertyGroup></Project>"
                self.assertEqual(ConfiguredRules(rules, truncated=False), self.configured({"A.csproj": text}))

    def test_an_unread_file_of_the_dotnet_settings_leaves_the_rules_not_known_to_be_all(self) -> None:
        unread: dict[str, str | bytes] = {
            "A.csproj": "<Project><PropertyGroup>",
            "Directory.Build.props": '<!DOCTYPE p [<!ENTITY a "aaaa">]><Project>&a;</Project>',
            ".editorconfig": "[*.cs]\nbroken\n",
            "team.ruleset": "<RuleSet><Rules>",
            "utf8.ruleset": b'<RuleSet><Rules><Rule Id="SA1600\x80" /></Rules></RuleSet>',
            "build/team.globalconfig": b"is_global = true\ndotnet_diagnostic.CA1000.severity = \x80\n",
        }
        for path, content in unread.items():
            with self.subTest(path=path):
                self.assertEqual(ConfiguredRules([], truncated=True), self.configured({path: content}))
        others: dict[str, str | bytes] = {
            "ruff.toml": "select = [\n",
            "package.json": "{",
            ".flake8": b"[flake8]\n\x80",
        }
        self.assertEqual(ConfiguredRules([], truncated=False), self.configured(others), "no .NET settings file")
        self.root = Path(self.temporary.name)
        self.assertTrue(inventory_with_rules(self.root, ["Gone.csproj"])[1].truncated, "a file that is not there")

    def test_a_dotnet_settings_file_left_out_of_the_snapshot_leaves_the_rules_not_known_to_be_all(self) -> None:
        self.root = Path(self.temporary.name)
        paths = self.write({"A.csproj": "<Project><PropertyGroup><NoWarn>SA1600</NoWarn></PropertyGroup></Project>"})
        for left_out, truncated in (
            ("build/team.ruleset", True),
            ("B.csproj", True),
            ("src/.editorconfig", True),
            ("build/team.globalconfig", True),
            ("Directory.Build.rsp", True),
            ("ruff.toml", False),
            ("src/huge.cs", False),
            (".", False),
        ):
            with self.subTest(left_out=left_out):
                result, configured = inventory_with_rules(self.root, paths, left_out=[left_out])
                self.assertEqual(ConfiguredRules(["SA1600"], truncated=truncated), configured)
                self.assertEqual(inventory(self.root, paths), result, "a file left out is not listed")

    def test_a_response_file_leaves_the_rules_not_known_to_be_all_and_is_never_read(self) -> None:
        for path in ("Directory.Build.rsp", "build/CSC.RSP"):
            with self.subTest(path=path):
                self.assertEqual(ConfiguredRules([], truncated=True), self.configured({path: "/nowarn:SA1601"}))
                self.assertFalse(reads_settings(path))
                # A lazy snapshot names a file it has not written.
                self.assertTrue(inventory_with_rules(self.root, ["gone/" + path])[1].truncated)

    def test_a_settings_file_a_project_names_that_no_reader_takes_leaves_the_rules_not_known_to_be_all(self) -> None:
        for element, truncated in (
            ('<GlobalAnalyzerConfigFiles Include="Style.editorconfig" />', True),
            ('<globalanalyzerconfigfiles Include="a.globalconfig;analyzers.txt" />', True),
            ('<EditorConfigFiles Include="$(TeamConfig)" />', True),
            ("<CodeAnalysisRuleSet>rules.xml</CodeAnalysisRuleSet>", True),
            ("<CompilerResponseFile>flags.txt</CompilerResponseFile>", True),
            ('<GlobalAnalyzerConfigFiles Include="$(MSBuildThisFileDirectory)team.globalconfig" />', False),
            ('<EditorConfigFiles Include="$(MSBuildThisFileDirectory).editorconfig; ..\\.editorconfig" />', False),
            ("<CodeAnalysisRuleSet>$(MSBuildThisFileDirectory)TEAM.RuleSet</CodeAnalysisRuleSet>", False),
            ("<CodeAnalysisRuleSet> </CodeAnalysisRuleSet>", False),
            ('<GlobalAnalyzerConfigFiles Remove="analyzers.txt" />', False),
        ):
            with self.subTest(element=element):
                held = {
                    "team.ruleset": "<RuleSet />",
                    "a.globalconfig": "",
                    "team.globalconfig": "",
                    ".editorconfig": "",
                }
                self.assertEqual(
                    ConfiguredRules([], truncated=truncated),
                    self.configured({"A.csproj": f"<Project><Group>{element}</Group></Project>", **held}),
                )

    def test_a_settings_file_a_project_names_that_the_repository_does_not_hold_leaves_the_rules_not_all(self) -> None:
        for element, truncated in (
            ("<CodeAnalysisRuleSet>AllRules.ruleset</CodeAnalysisRuleSet>", True),
            ("<CodeAnalysisRuleSet>$(PkgTeam_Rules)\\build\\other.ruleset</CodeAnalysisRuleSet>", True),
            ("<CodeAnalysisRuleSet>$(Name).ruleset</CodeAnalysisRuleSet>", True),
            ("<CompilerResponseFile>flags.rsp</CompilerResponseFile>", True),
            ('<GlobalAnalyzerConfigFiles Include="build/team.ruleset; ../outside/other.globalconfig" />', True),
            ('<EditorConfigFiles Include="..\\..\\outside\\.editorconfig" />', True),
            ("<CodeAnalysisRuleSet>..\\rules\\TEAM.ruleset</CodeAnalysisRuleSet>", False),
            ("<CodeAnalysisRuleSet>$([MSBuild]::Up('a/b'))team.ruleset</CodeAnalysisRuleSet>", False),
            ('<GlobalAnalyzerConfigFiles Include="config/*.globalconfig;config/tea?.globalconfig" />', False),
        ):
            with self.subTest(element=element):
                self.assertEqual(
                    ConfiguredRules([], truncated=truncated),
                    self.configured(
                        {"A.csproj": f"<Project><G>{element}</G></Project>", "build/team.ruleset": "<RuleSet />"}
                    ),
                )

    def test_a_file_a_project_imports_that_no_reader_takes_leaves_the_rules_not_known_to_be_all(self) -> None:
        for imported, truncated in (
            ("..\\Shared\\Shared.projitems", True),
            ("$(MSBuildThisFileDirectory)SHARED.projitems", True),
            ("team.props;Shared/Shared.projitems", True),
            ("build/*", True),
            ("team.ruleset", True),
            ("team.props", False),
            ("build/*.targets", False),
            ("$(MSBuildExtensionsPath)\\Other\\Other.projitems", False),
            ("$(MSBuildToolsPath)\\Microsoft.CSharp.targets", False),
            ("$(TeamImport)", False),
        ):
            with self.subTest(imported=imported):
                files: dict[str, str | bytes] = {
                    "A.csproj": f'<Project><Import Project="{imported}" /></Project>',
                    "Shared/Shared.projitems": "<Project><P><NoWarn>SA1601</NoWarn></P></Project>",
                    "team.props": "<Project />",
                    "team.ruleset": "<RuleSet />",
                }
                self.assertEqual(ConfiguredRules([], truncated=truncated), self.configured(files))
        self.root = Path(self.temporary.name)
        paths = self.write({"A.csproj": '<Project><Import Project="Shared.projitems" /></Project>'})
        for left_out, truncated in ((["Shared/Shared.projitems"], True), ([], False)):
            with self.subTest(left_out=left_out):
                self.assertIs(truncated, inventory_with_rules(self.root, paths, left_out=left_out)[1].truncated)

    def test_a_rule_set_that_includes_a_file_no_reader_takes_leaves_the_rules_not_known_to_be_all(self) -> None:
        for path, truncated in (("..\\base.ruleset", False), ("base.xml", True), ("allrules.ruleset", True)):
            with self.subTest(path=path):
                text = f'<RuleSet><Include Path="{path}" Action="Default" /></RuleSet>'
                files: dict[str, str | bytes] = {"team.ruleset": text, "build/base.ruleset": "<RuleSet />"}
                self.assertEqual(ConfiguredRules([], truncated=truncated), self.configured(files))

    # A settings file named only by its suffix, which pathlib reads as a name with none, and a text of it that
    # configures SA1600.
    PROPERTIES = "<Project><PropertyGroup><NoWarn>SA1600</NoWarn></PropertyGroup></Project>"
    NAMED_ONLY_BY_SUFFIX: ClassVar[dict[str, str]] = {
        ".ruleset": '<RuleSet><Rules><Rule Id="SA1600" Action="None" /></Rules></RuleSet>',
        "build/.RuleSet": '<RuleSet><Rules><Rule Id="SA1600" Action="None" /></Rules></RuleSet>',
        ".csproj": PROPERTIES,
        "src/.vbproj": PROPERTIES,
        ".fsproj": PROPERTIES,
        ".props": PROPERTIES,
        "build/.TARGETS": PROPERTIES,
        ".globalconfig": "is_global = true\ndotnet_diagnostic.SA1600.severity = none\n",
        "src/.editorconfig": "[*.cs]\ndotnet_diagnostic.SA1600.severity = none\n",
    }

    def test_a_settings_file_named_only_by_its_suffix_is_read_as_any_other(self) -> None:
        for path, text in self.NAMED_ONLY_BY_SUFFIX.items():
            with self.subTest(path=path):
                self.assertTrue(reads_settings(path), "a lazy snapshot writes it")
                self.assertEqual(ConfiguredRules(["SA1600"], truncated=False), self.configured({path: text}))

    def test_a_settings_file_named_only_by_its_suffix_that_is_not_read_marks_the_rules(self) -> None:
        for path in (*self.NAMED_ONLY_BY_SUFFIX, ".rsp", "build/.RSP"):
            with self.subTest(path=path):
                self.assertEqual(ConfiguredRules([], truncated=True), self.configured({path: "broken"}))
                self.root = Path(self.temporary.name)
                self.assertTrue(inventory_with_rules(self.root, [], left_out=[path])[1].truncated, "left out")
        self.assertFalse(reads_settings(".rsp"))

    def test_a_project_named_only_by_its_suffix_is_read_and_listed_as_any_other(self) -> None:
        self.root = Path(self.temporary.name)
        sdk_style = '<Project Sdk="Microsoft.NET.Sdk" />'
        paths = self.write({".csproj": sdk_style, "b/.vbproj": sdk_style.encode("utf-16"), "c/.fsproj": sdk_style})
        tools = {entry["tool"]: entry["files"] for entry in inventory(self.root, paths)["tools"]}
        self.assertEqual(
            {
                "Microsoft.CodeAnalysis.CSharp.CodeStyle": [".csproj"],
                "Microsoft.CodeAnalysis.NetAnalyzers": [".csproj", "b/.vbproj", "c/.fsproj"],
                "Microsoft.CodeAnalysis.VisualBasic.CodeStyle": ["b/.vbproj"],
            },
            tools,
        )

    def test_an_import_of_a_file_named_only_by_its_suffix_is_one_a_reader_takes(self) -> None:
        for imported, truncated in ((".props", False), ("build/.targets", False), ("build/.projitems", True)):
            with self.subTest(imported=imported):
                files: dict[str, str | bytes] = {
                    "A.csproj": f'<Project><Import Project="{imported}" /></Project>',
                    imported: "<Project />",
                }
                self.assertEqual(ConfiguredRules([], truncated=truncated), self.configured(files))

    def test_a_semgrep_rule_file_named_only_by_its_suffix_names_no_tool(self) -> None:
        # Semgrep takes a rule file by its pathlib suffixes, and a name that is only a suffix has none.
        for path, tools in ((".semgrep/.yml", []), (".semgrep/rules.yml", ["Semgrep"])):
            with self.subTest(path=path):
                self.assertEqual(tools, [entry["tool"] for entry in inventory(self.root, [path])["tools"]])

    def test_each_analyzer_an_item_names_in_one_list_is_listed(self) -> None:
        self.root = Path(self.temporary.name)
        items = (
            '<PackageReference Include="StyleCop.Analyzers; Newtonsoft.Json;AsyncFixer;" />'
            '<Analyzer Include="tools\\One.dll; tools/Two.dll" />'
        )
        paths = self.write({"A.csproj": f"<Project><ItemGroup>{items}</ItemGroup></Project>"})
        self.assertEqual(["AsyncFixer", "One", "StyleCop.Analyzers", "Two"], tool_names(inventory(self.root, paths)))

    def test_a_rule_set_s_rules_are_configured_whatever_action_it_gives_them_and_never_listed(self) -> None:
        text = (
            '<RuleSet Name="Team" ToolsVersion="17.0"><Include Path="team.ruleset" Action="Default" />'
            '<IncludeAll Action="Warning" /><Rules AnalyzerId="StyleCop.Analyzers" RuleNamespace="StyleCop.Analyzers">'
            '<Rule Id="SA1633" Action="None" /><Rule Id=" SA1600 " Action="Error" /><Rule Action="None" />'
            '<Rule Id="Not.a.rule" Action="None" /></Rules></RuleSet>'
        )
        for path in ("team.ruleset", "build/TEAM.RULESET"):
            for content in (text, codecs.BOM_UTF16_LE + text.encode("utf-16-le")):
                with self.subTest(path=path, encoded=isinstance(content, bytes)):
                    self.assertTrue(reads_settings(path), "a lazy snapshot writes it")
                    self.assertEqual(
                        ConfiguredRules(["SA1600", "SA1633"], truncated=False), self.configured({path: content})
                    )
        self.root = Path(self.temporary.name)
        result = inventory(self.root, self.write({"team.ruleset": text}))
        self.assertEqual(([], []), (result["tools"], result["settings"]))

    def test_a_test_package_or_sdk_names_the_family_of_the_analyzer_it_may_bring(self) -> None:
        reference = '<Project><ItemGroup><PackageReference Include="{}" Version="1.0.0" /></ItemGroup></Project>'
        cases = {
            **{
                reference.format(name): ("mstest",)
                for name in ("MSTest", "mstest.testframework", " MSTest ", "Serilog;MSTest")
            },
            **{
                reference.format(name): ("xunit",)
                for name in ("xunit", "xunit.v3", "xunit.v3.mtp-v1", "xunit.v3.mtp-v2", "xunit.v3.mtp-off")
            },
            **{
                reference.format(name): ("tm", "tums", "tunit", "tunitassertions", "tunu", "tuxu")
                for name in ("TUnit", "tunit.core", "TUnit.Assertions", "TUnit.Playwright")
            },
            '<Project><ItemGroup><GlobalPackageReference Include="xUnit" /></ItemGroup></Project>': ("xunit",),
            '<Project><ItemGroup><packagereference Include="xunit" /></ItemGroup></Project>': ("xunit",),
            '<Project Sdk="MSTest.Sdk" />': ("mstest",),
            '<Project Sdk="Microsoft.NET.Sdk; mstest.sdk/3.8.0" />': ("mstest",),
            '<Project><Sdk Name="MSTest.Sdk" Version="3.8.0" /></Project>': ("mstest",),
            '<Project><Import Project="Sdk.props" Sdk="MSTest.Sdk/3.8.0" /></Project>': ("mstest",),
            reference.format("xunit.core"): (),
            reference.format("TUnitExtras"): (),
            reference.format("M\u017fTest"): (),
            '<Project><ItemGroup><PackageVersion Include="xunit" Version="2.9.0" /></ItemGroup></Project>': (),
            '<Project><ItemGroup><PackageReference Update="xunit" Version="2.9.0" /></ItemGroup></Project>': (),
            '<Project><ItemGroup><Using Include="Xunit" /></ItemGroup></Project>': (),
            '<Project Sdk="Microsoft.NET.Sdk" />': (),
        }
        for text, families in cases.items():
            with self.subTest(text=text):
                paths = self.write({"Tests.csproj": text})
                result, configured = inventory_with_rules(self.root, paths)
                self.assertEqual(families, configured.families)
                self.assertEqual(([], False), (configured.rules, configured.truncated))
                self.assertFalse(
                    [tool for tool in tool_names(result) if "unit" in tool.casefold() or "mstest" in tool.casefold()],
                    "a package that may bring an analyzer is not listed as having it",
                )

    def test_item_and_property_names_are_read_in_any_case_as_msbuild_reads_them(self) -> None:
        paths = self.write(
            {
                "App.csproj": "<Project><PropertyGroup><nowarn>SA1600</nowarn><analysislevelStyle>latest"
                "</analysislevelStyle></PropertyGroup><ItemGroup>"
                '<packageReference Include="StyleCop.Analyzers" /><analyzer Include="Team.dll" /></ItemGroup></Project>'
            }
        )
        result = inventory(self.root, paths)
        self.assertEqual(["StyleCop.Analyzers", "Team"], tool_names(result))
        self.assertEqual(
            ["<nowarn>SA1600</nowarn>", "<analysislevelStyle>latest</analysislevelStyle>"],
            self.settings(result, "App.csproj"),
        )

    def test_a_rule_key_is_read_in_any_case_as_the_compiler_reads_it(self) -> None:
        key = "DOTNET_DIAGNOSTIC.CT2021.SEVERITY"
        self.assertNotIn("dotnet_diagnostic.", key, "the key is not spelled as the pattern spells it")
        configured = inventory_with_rules(self.root, self.write({".editorconfig": f"[*.cs]\n{key} = warning\n"}))[1]
        self.assertEqual(ConfiguredRules(["CT2021"], truncated=False), configured)

    def test_a_key_counts_as_a_diagnostic_setting_only_when_the_compiler_lowers_it_to_one(self) -> None:
        # The compiler lowers a key one character at a time and compares it ordinally: the long s and the dotless i
        # stay themselves, so these name no diagnostic, while the dotted capital I lowers to i, so that one does.
        paths = self.write(
            {
                ".editorconfig": (
                    "root = true\n[*.cs]\n"
                    "dotnet_diagno\u017ftic.XY1000.severity = error\n"
                    "dotnet_d\u0131agnostic.ZZ2000.severity = error\n"
                    "dotnet_analyzer_diagno\u017ftic.severity = error\n"
                    "dotnet_d\u0130agnostic.QQ3000.severity = error\n"
                )
            }
        )
        result, configured = inventory_with_rules(self.root, paths)
        self.assertEqual(
            ["[*.cs] dotnet_d\u0130agnostic.QQ3000.severity = error"], self.settings(result, ".editorconfig")
        )
        self.assertEqual(ConfiguredRules(["QQ3000"], truncated=False), configured)

    def test_a_rule_id_is_kept_when_the_compiler_lowers_it_to_an_identifier_and_kept_as_it_lowers_it(self) -> None:
        # The compiler lowers the dotted capital I to i and the Kelvin sign to k, so these keys configure IDE0005 and
        # KB1000; each is kept in the form the compiler reads it, so the plan holds ASCII identifiers alone.
        paths = self.write(
            {
                ".editorconfig": (
                    "[*.cs]\ndotnet_diagnostic.\u0130DE0005.severity = warning\n"
                    "dotnet_diagnostic.\u212aB1000.severity = warning\n"
                    "dotnet_diagnostic.\u017fA1000.severity = warning\n"
                )
            }
        )
        configured = inventory_with_rules(self.root, paths)[1]
        self.assertEqual(ConfiguredRules(["ide0005", "kb1000"], truncated=False), configured)

    def test_configured_rules_are_not_capped_with_the_settings(self) -> None:
        lines = "".join(f"dotnet_diagnostic.CA{index:04d}.severity = none\n" for index in range(MAX_SETTINGS + 5))
        result, configured = inventory_with_rules(
            self.root, self.write({".globalconfig": "is_global = true\n" + lines})
        )
        self.assertTrue(result["settings_truncated"])
        self.assertEqual(MAX_SETTINGS + 5, len(configured.rules))
        self.assertEqual(f"CA{MAX_SETTINGS + 4:04d}", configured.rules[-1])
        self.assertFalse(configured.truncated)

    def test_configured_rules_stop_at_five_thousand_and_say_so_only_past_it(self) -> None:
        for count, truncated in ((5_000, False), (5_001, True)):
            with self.subTest(count=count):
                lines = "".join(f"dotnet_diagnostic.CA{index:05d}.severity = none\n" for index in range(count))
                # A key repeated in another case once the cap is reached is the same rule, never one past it.
                again = "dotnet_diagnostic.ca00000.severity = error\n"
                paths = self.write({f"n{count}/.globalconfig": "is_global = true\n" + lines + again})
                configured = inventory_with_rules(self.root, paths)[1]
                self.assertEqual(5_000, len(configured.rules))
                self.assertEqual("ca00000", configured.rules[0])
                self.assertEqual("CA04999", configured.rules[-1])
                self.assertEqual(truncated, configured.truncated)


class DotnetBuildTests(unittest.TestCase):
    """Which files the .NET build reads, by name."""

    def test_a_suffix_casefolded_to_a_build_suffix_counts_as_the_stated_limit_says(self) -> None:
        # The stated limit beside in_dotnet_build: casefolding reads a long s as s, so the crafted name counts as C#
        # source, which only lets the coverage check refuse a known rule on it. A dotless i in place of the i of a
        # name it reads leaves that name unread.
        self.assertTrue(in_dotnet_build("src/A.CS"))
        self.assertTrue(in_dotnet_build("src/A.c\u017f"))
        self.assertFalse(in_dotnet_build("src/.ed\u0131torconfig"))
        self.assertFalse(in_dotnet_build("build/team.globalconf\u0131g"))

    def test_a_file_named_only_by_a_build_suffix_is_one_of_the_build(self) -> None:
        for path in (".cs", "src/.CSX", ".vb", ".razor", ".cshtml", ".csproj", ".props", ".rsp", "build/.ruleset"):
            with self.subTest(path=path):
                self.assertTrue(in_dotnet_build(path))
        for path in (".md", "cs", "src.cs/readme", "a.", ".", ".fsproj"):
            with self.subTest(path=path):
                self.assertFalse(in_dotnet_build(path))


class RuleOwnerTests(unittest.TestCase):
    """The listed analyzer a rule belongs to by its ID's family, which the platform fixes."""

    LISTED = (
        "Microsoft.CodeAnalysis.CSharp.CodeStyle",
        "microsoft.codeanalysis.netanalyzers",
        "Contoso.CodeAnalysis.MaintainabilityAnalyzers",
    )

    def test_ide_rules_belong_to_the_listed_code_style_analyzer_and_ca_rules_to_the_net_analyzers(self) -> None:
        self.assertEqual(["Microsoft.CodeAnalysis.CSharp.CodeStyle"], rule_owners("IDE0072", self.LISTED))
        self.assertEqual(["Microsoft.CodeAnalysis.CSharp.CodeStyle"], rule_owners("ide0005", self.LISTED))
        self.assertEqual(
            ["Microsoft.CodeAnalysis.NetAnalyzers"],
            rule_owners("CA1801", self.LISTED),
            "listed in any case, and named as the platform spells it",
        )
        both = [*self.LISTED, "Microsoft.CodeAnalysis.VisualBasic.CodeStyle"]
        self.assertEqual(
            ["Microsoft.CodeAnalysis.CSharp.CodeStyle", "Microsoft.CodeAnalysis.VisualBasic.CodeStyle"],
            rule_owners("IDE0005", both),
        )

    def test_owners_are_in_one_order_and_spelling_whatever_the_listed_ones(self) -> None:
        listed = ["Microsoft.CodeAnalysis.VisualBasic.CodeStyle", "microsoft.codeanalysis.csharp.codestyle"]
        expected = ["Microsoft.CodeAnalysis.CSharp.CodeStyle", "Microsoft.CodeAnalysis.VisualBasic.CodeStyle"]
        self.assertEqual(expected, rule_owners("IDE0005", listed))
        self.assertEqual(expected, rule_owners("IDE0005", reversed(listed)))

    def test_a_rule_of_no_family_or_of_an_unlisted_owner_belongs_to_none(self) -> None:
        for rule in ("CT2020", "CAS1000", "IDE", "IDE0005x", "0005", "E501", "arrange-act-assert"):
            with self.subTest(rule=rule):
                self.assertEqual([], rule_owners(rule, self.LISTED))
        self.assertEqual([], rule_owners("IDE0005", ["Microsoft.CodeAnalysis.NetAnalyzers"]))
        # NuGet keeps a long-s spelling of the platform's package apart from it, so it owns none of its rules.
        self.assertEqual([], rule_owners("CA1000", ["Micro\u017foft.CodeAnalysis.NetAnalyzers"]))

    def test_an_analyzer_the_platform_fixes_provides_its_own_families_alone(self) -> None:
        self.assertEqual(["ca"], platform_families("Microsoft.CodeAnalysis.NetAnalyzers"))
        self.assertEqual(["ca"], platform_families("MICROSOFT.CODEANALYSIS.NETANALYZERS"), "named in any case")
        self.assertEqual([], platform_families("Micro\u017foft.CodeAnalysis.NetAnalyzers"), "NuGet's other package")
        self.assertEqual(["ide"], platform_families("Microsoft.CodeAnalysis.CSharp.CodeStyle"))
        self.assertEqual(["ide"], platform_families("Microsoft.CodeAnalysis.VisualBasic.CodeStyle"))
        for tool in ("StyleCop.Analyzers", "Roslyn", "Microsoft.CodeAnalysis.CSharp", "ruff", ""):
            with self.subTest(tool=tool):
                self.assertEqual([], platform_families(tool))

    def test_a_rule_family_is_the_letters_before_its_number(self) -> None:
        self.assertEqual("ct", rule_family("CT2020"))
        self.assertEqual("mstest", rule_family("MSTEST0001"))
        self.assertEqual("xunit", rule_family("xUnit1004"))
        for rule in ("IDE", "1000", "CA-1000", "CA1000a", "Ca\u0131000", "CA\u0661000"):
            with self.subTest(rule=rule):
                self.assertIsNone(rule_family(rule))
