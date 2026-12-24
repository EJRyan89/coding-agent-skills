"""Tests for tools/captured_samples.py: every captured sample has its provenance, holds no machine's paths, token, or
email address, and is reported once a newer release of its runtime leaves it behind."""

from __future__ import annotations

import ast
import collections
import json
import os
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests" / "validation"))

import file_presence
from repository_hygiene import PROFILE

from tools import captured_samples
from tools.captured_samples import Sample, SampleError

REPOSITORY = Path(__file__).resolve().parents[2]
CAPTURED = REPOSITORY / "tests" / "fixtures" / "captured-output"
PROVENANCE = "provenance.json"
RUNTIMES = ("claude-code", "codex", "copilot-cli")
# A path into a real profile or home, as a capture names it before its folders are written <temp> and <home>: the
# private-reference policy's own spellings of one, with no account name allowed.
MACHINE_PATHS = re.compile(PROFILE, re.IGNORECASE)
# A path into a temporary folder, as a capture names it before the throwaway folder is written <temp>: macOS's per-user
# folder under /var/folders, its /private spelling, and /tmp, which Linux, Git Bash, and WSL give, each as a path's
# start; Windows' own temporary folder; and a hosted runner's job folder, `<drive>:\a\_temp` on Windows, each under
# any drive spelling. A user's temporary folder on Windows, and a runner's on Linux and macOS, lie in the profile or the
# home, which MACHINE_PATHS finds.
DRIVE = r"(?:[A-Za-z]:|(?<![\w.<>])/(?:[A-Za-z]|cygdrive/+[A-Za-z]|mnt/+[A-Za-z]))"
TEMPORARY_FOLDERS = re.compile(
    r"(?<![\w.<>])(?:/private)?/(?:var/+folders|tmp)/+(?=\w)"
    rf"|(?i:{DRIVE}[/\\]+(?:Windows[/\\]+Temp|a[/\\]+_temp)\b)"
)
# A credential or an address a capture can carry: a GitHub token by its documented prefixes, an Anthropic or OpenAI
# key, and an email address, as gh's answers name an author's or the one who armed auto-merge. Stated limits:
# - a token right after a word character, such as `access_token_ghp_...` or `1ghp_...`, is not found, since the prefix
#   must start a word;
# - a legacy 40-hex token, a JWT or other bearer token, an email address written `%40` or `\u0040` in place of its
#   `@`, and one whose domain is a single label, such as `root@localhost`, are not found;
# - `name@1.2.3` reads as an email address, so a capture that holds a version pinned that way, such as
#   `actions/checkout@v4.2.1` or `package@2.1.310`, cuts it and says so in its `how`.
SECRETS = re.compile(
    r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|sk-[\w-]{20,})|[\w.%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+"
)
# The programs other than the runtimes whose output is captured, each under the folder of its name.
PROGRAM_FOLDERS = {"gh": "gh"}
# The keys an account object in a gh sample keeps: its public login and whether it is a bot, never its node id,
# display name, or anything else about the account.
ACCOUNT_KEYS = frozenset({"login", "is_bot"})
SHEPHERD = REPOSITORY / ".claude" / "skills" / "shepherd-pull-requests" / "scripts" / "shepherd_pull_requests.py"
# Each gh sample the shepherd reads, with the constant naming the fields its command requested.
REQUESTED_FIELDS = {"gh/pr-view.json": "PULL_FIELDS", "gh/run-view.json": "RUN_FIELDS"}


def recorded() -> dict[str, dict[str, object]]:
    samples: dict[str, dict[str, object]] = json.loads((CAPTURED / PROVENANCE).read_text(encoding="utf-8"))["samples"]
    return samples


def test_every_sample_has_its_provenance_and_every_provenance_its_sample() -> None:
    files = {
        path.relative_to(CAPTURED).as_posix() for path in file_presence.matching(CAPTURED, "**/*") if path.is_file()
    }
    assert files - {PROVENANCE} == set(recorded())


def test_the_record_is_read_whole() -> None:
    samples = captured_samples.read(REPOSITORY, RUNTIMES)
    assert {sample.path for sample in samples} == set(recorded())
    copilot = next(sample for sample in samples if sample.path == "copilot/skill-list.json")
    assert copilot.versions == {"copilot-cli": (1, 0, 103)}
    entry = recorded()["copilot/skill-list.json"]
    assert (copilot.captured, copilot.how) == (entry["captured"], entry["how"])


@pytest.mark.parametrize("sample", sorted(recorded()))
def test_no_sample_names_a_machines_profile_home_or_temporary_folder(sample: str) -> None:
    text = (CAPTURED / sample).read_text(encoding="utf-8")
    assert (MACHINE_PATHS.findall(text), TEMPORARY_FOLDERS.findall(text)) == ([], [])


@pytest.mark.parametrize("sample", sorted(recorded()))
def test_no_sample_holds_a_token_or_an_email_address(sample: str) -> None:
    text = (CAPTURED / sample).read_text(encoding="utf-8")
    assert SECRETS.findall(text) == []


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("ghp_" + "a1" * 18, id="classic-token"),
        pytest.param("gho_" + "B2" * 18, id="oauth-token"),
        pytest.param("github_pat_" + "c3_" * 10, id="fine-grained-token"),
        pytest.param("sk-ant-api03-" + "d4" * 10, id="anthropic-key"),
        pytest.param('"authorEmail":"someone@example.com"', id="email"),
        pytest.param("12345+someone@users.noreply.github.com", id="noreply-email"),
    ],
)
def test_a_token_or_an_email_address_is_found(text: str) -> None:
    assert SECRETS.findall(text)


@pytest.mark.parametrize(
    "text",
    [
        pytest.param('"authorEmail":null', id="null-email"),
        pytest.param('"login":"someone"', id="login"),
        pytest.param("ghp_short", id="short-prefix"),
    ],
)
def test_a_null_field_a_login_or_a_short_prefix_is_no_secret(text: str) -> None:
    assert SECRETS.findall(text) == []


def account_problems(value: object, where: str = "") -> list[str]:
    """Each object in `value` that names an account by its login and keeps any key but ACCOUNT_KEYS, by its path."""
    if isinstance(value, list):
        return [problem for index, item in enumerate(value) for problem in account_problems(item, f"{where}.{index}")]
    if not isinstance(value, dict):
        return []
    extra = sorted(set(value) - ACCOUNT_KEYS) if "login" in value else []
    found = [f"{where or '.'} keeps {extra}"] if extra else []
    return found + [problem for key, item in value.items() for problem in account_problems(item, f"{where}.{key}")]


def gh_samples() -> list[str]:
    return sorted(sample for sample in recorded() if sample.startswith(f"{PROGRAM_FOLDERS['gh']}/"))


@pytest.mark.parametrize("sample", gh_samples())
def test_an_account_in_a_gh_sample_keeps_only_its_login_and_whether_it_is_a_bot(sample: str) -> None:
    assert account_problems(json.loads((CAPTURED / sample).read_text(encoding="utf-8"))) == []


def test_an_account_that_keeps_its_node_id_or_display_name_is_found() -> None:
    pull = json.loads((CAPTURED / "gh" / "pr-view.json").read_text(encoding="utf-8"))
    assert account_problems(pull) == []
    pull["autoMergeRequest"]["enabledBy"].update({"id": "MDQ6VXNlcjE=", "name": "Some One"})
    assert account_problems(pull) == [".autoMergeRequest.enabledBy keeps ['id', 'name']"]
    assert account_problems([{"author": {"login": "someone", "email": None}}]) == [".0.author keeps ['email']"]
    assert account_problems({"login": "someone"}) == []


def requested_fields(source: str, name: str) -> set[str]:
    """The fields the module-level string constant `name` in `source` requests, comma-separated."""
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and [getattr(target, "id", None) for target in node.targets] == [name]:
            return set(ast.literal_eval(node.value).split(","))
    raise AssertionError(f"the shepherd assigns no {name}")


@pytest.mark.parametrize(("sample", "constant"), sorted(REQUESTED_FIELDS.items()))
def test_a_shepherd_sample_holds_exactly_the_fields_the_shepherd_requests(sample: str, constant: str) -> None:
    # A field added to or dropped from the shepherd's request leaves the capture stale until it is captured again.
    captured = json.loads((CAPTURED / sample).read_text(encoding="utf-8"))
    assert set(captured) == requested_fields(SHEPHERD.read_text(encoding="utf-8"), constant)


def test_a_fields_constant_is_read_whole_and_one_missing_is_refused() -> None:
    source = 'X = 1\nFIELDS = (\n    "a,b,"\n    "c"\n)\n'
    assert requested_fields(source, "FIELDS") == {"a", "b", "c"}
    with pytest.raises(AssertionError, match="assigns no OTHER"):
        requested_fields(source, "OTHER")


@pytest.mark.parametrize(("program", "folder"), sorted(PROGRAM_FOLDERS.items()))
def test_every_sample_of_a_programs_output_records_that_programs_version_alone(program: str, folder: str) -> None:
    samples = [sample for sample in captured_samples.read(REPOSITORY, RUNTIMES) if sample.path.startswith(f"{folder}/")]
    assert samples, f"no sample of {program}'s output is recorded"
    assert {sample.path: set(sample.versions) for sample in samples} == {sample.path: {program} for sample in samples}


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("C:\\Users\\someone\\x", id="windows-profile"),
        pytest.param('"C:\\\\Users\\\\someone"', id="windows-profile-in-json"),
        pytest.param("/home/someone/x", id="linux-home"),
        pytest.param("/Users/someone/x", id="mac-home"),
        pytest.param("D:/Users/someone/x", id="another-drive"),
        pytest.param("/c/Users/someone/x", id="git-bash-profile"),
        pytest.param("/mnt/c/Users/someone/x", id="wsl-profile"),
        pytest.param("/var/home/someone/x", id="fedora-atomic-home"),
        pytest.param("\\\\wsl.localhost\\Ubuntu\\home\\someone", id="wsl-home-from-windows"),
    ],
)
def test_a_machines_profile_or_home_is_found(text: str) -> None:
    assert MACHINE_PATHS.findall(text)


@pytest.mark.parametrize(
    "text", [pytest.param("<home>\\.agents\\skills", id="placeholder"), pytest.param("~/.agents", id="tilde")]
)
def test_a_placeholder_is_no_machines_path(text: str) -> None:
    assert MACHINE_PATHS.findall(text) == []


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("/var/folders/xy/abc123/T/tmpq", id="macos-temporary-folder"),
        pytest.param("/private/var/folders/xy/abc123/T/tmpq", id="macos-temporary-folder-private"),
        pytest.param('"/tmp/tmpq1w2/home"', id="linux-tmp"),
        pytest.param("/private/tmp/tmpq", id="macos-tmp"),
        pytest.param("C:\\Windows\\Temp\\tmpq", id="windows-temp"),
        pytest.param("c:/windows/temp/tmpq", id="windows-temp-lower-case"),
        pytest.param("/c/Windows/Temp/tmpq", id="git-bash-windows-temp"),
        pytest.param("/mnt/c/Windows/Temp/tmpq", id="wsl-windows-temp"),
        pytest.param("D:\\a\\_temp\\tmpq", id="runner-job-temp"),
        pytest.param("/d/a/_temp/tmpq", id="git-bash-runner-job-temp"),
    ],
)
def test_a_temporary_folder_is_found(text: str) -> None:
    assert TEMPORARY_FOLDERS.findall(text)


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("<temp>\\home\\.agents", id="placeholder"),
        pytest.param("<temp>/tmp/x", id="placeholder-then-tmp"),
        pytest.param("https://example.com/tmp/x", id="url-path"),
        pytest.param("a.tmp/x", id="file-extension"),
        pytest.param("D:\\a\\_temporary", id="another-folder"),
        pytest.param("/tmp", id="bare-folder"),  # noqa: S108 - a text the pattern must not find, no folder used
    ],
)
def test_a_placeholder_or_another_path_is_no_temporary_folder(text: str) -> None:
    assert TEMPORARY_FOLDERS.findall(text) == []


def write_record(top: Path, record: object) -> Path:
    path = top / "tests" / "fixtures" / "captured-output" / PROVENANCE
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(record), encoding="utf-8")
    return top


GOOD = {"versions": {"codex": "0.163.0"}, "captured": "2026-10-24", "how": "codex --version"}


@pytest.mark.parametrize(
    ("record", "reason"),
    [
        pytest.param([], "names no sample", id="not-an-object"),
        pytest.param({"samples": {}}, "names no sample", id="no-sample"),
        pytest.param({"samples": {"a": {**GOOD, "extra": 1}}}, "exactly versions, captured, and how", id="extra-key"),
        pytest.param({"samples": {"a": {**GOOD, "versions": {}}}}, "names no runtime or program", id="no-runtime"),
        pytest.param(
            {"samples": {"a": {**GOOD, "versions": {"node": "2.0.0"}}}},
            "a: versions maps one of claude-code, codex, copilot-cli, gh, git to a version, not node",
            id="unknown-program",
        ),
        pytest.param({"samples": {"a": {**GOOD, "versions": {"gh": "2.104"}}}}, "not gh", id="short-program-version"),
        pytest.param({"samples": {"a": {**GOOD, "versions": {"codex": "0.163"}}}}, "not codex", id="short-version"),
        pytest.param({"samples": {"a": {**GOOD, "versions": {"codex": "0.1.2.3"}}}}, "not codex", id="long-version"),
        # A digit class matched an Arabic-Indic digit, and a part past the digit limit then read as no version at all.
        pytest.param(
            {"samples": {"a": {**GOOD, "versions": {"codex": "0.\u0661\u0666\u0663.0"}}}},
            "not codex",
            id="other-digits",
        ),
        pytest.param(
            {"samples": {"a": {**GOOD, "versions": {"codex": "0." + "1" * 4301 + ".0"}}}}, "not codex", id="past-limit"
        ),
        pytest.param({"samples": {"a": {**GOOD, "captured": "October"}}}, "captured is a date", id="not-a-date"),
        pytest.param({"samples": {"a": {**GOOD, "captured": "2026-02-30"}}}, "captured is a date", id="no-such-day"),
        pytest.param({"samples": {"a": {**GOOD, "captured": "20261024"}}}, "captured is a date", id="basic-format"),
        pytest.param({"samples": {"a": {**GOOD, "how": " "}}}, "how says how", id="no-how"),
    ],
)
def test_a_record_of_another_shape_is_refused(tmp_path: Path, record: object, reason: str) -> None:
    with pytest.raises(SampleError, match=re.escape(reason)):
        captured_samples.read(write_record(tmp_path, record), RUNTIMES)


@pytest.mark.parametrize(
    ("versions", "read"),
    [
        pytest.param({"gh": "2.104.0"}, {"gh": (2, 104, 0)}, id="gh"),
        pytest.param({"git": "2.50.1"}, {"git": (2, 50, 1)}, id="git"),
        pytest.param({"gh": "2.104.0", "codex": "0.163.0"}, {"gh": (2, 104, 0), "codex": (0, 163, 0)}, id="beside"),
    ],
)
def test_a_programs_version_is_read_beside_the_runtimes(
    tmp_path: Path, versions: dict[str, str], read: dict[str, tuple[int, ...]]
) -> None:
    top = write_record(tmp_path, {"samples": {"gh/a.json": {**GOOD, "versions": versions}}})
    assert captured_samples.read(top, RUNTIMES) == [Sample("gh/a.json", read, "2026-10-24", "codex --version")]


def test_a_record_that_is_not_utf8_is_refused(tmp_path: Path) -> None:
    top = write_record(tmp_path, {})
    (top / "tests" / "fixtures" / "captured-output" / PROVENANCE).write_bytes(b'{"samples": "\xe9"}')
    with pytest.raises(SampleError, match=re.escape("cannot read tests/fixtures/captured-output/provenance.json")):
        captured_samples.read(top, RUNTIMES)


def test_a_record_that_is_not_json_is_refused(tmp_path: Path) -> None:
    top = write_record(tmp_path, {})
    (top / "tests" / "fixtures" / "captured-output" / PROVENANCE).write_text("{", encoding="utf-8")
    with pytest.raises(SampleError, match=re.escape("cannot read tests/fixtures/captured-output/provenance.json")):
        captured_samples.read(top, RUNTIMES)


SAMPLES = [
    Sample("codex/a.txt", {"codex": (0, 163, 0)}, "2026-10-24", "a"),
    Sample("both.json", {"codex": (0, 160, 0), "copilot-cli": (1, 0, 103)}, "2026-10-24", "b"),
    Sample("copilot/c.txt", {"copilot-cli": (1, 0, 100)}, "2026-10-24", "c"),
    Sample("gh/d.json", {"gh": (2, 0, 0)}, "2026-10-24", "d"),
]


def lines_behind(samples: list[Sample], runtime: str, version: tuple[int, ...], label: str | None = None) -> list[str]:
    return [item.line for item in captured_samples.behind(samples, runtime, version, label)]


def test_a_sample_older_than_its_runtimes_version_is_behind_and_one_at_it_is_not() -> None:
    assert lines_behind(SAMPLES, "codex", (0, 163, 0)) == ["SAMPLE_BEHIND codex both.json 0.160.0 0.163.0"]
    assert lines_behind(SAMPLES, "copilot-cli", (1, 0, 103), "copilot") == [
        "SAMPLE_BEHIND copilot copilot/c.txt 1.0.100 1.0.103"
    ]
    assert captured_samples.behind(SAMPLES, "codex", (0, 163, 0)) == [
        captured_samples.Behind("codex", "both.json", "0.160.0", "0.163.0")
    ]
    assert captured_samples.behind(SAMPLES, "claude-code", (9, 0, 0)) == []
    assert captured_samples.behind(SAMPLES, "codex", (0, 159, 0)) == []
    # No watch reads a program's release, but a program's sample is never behind a runtime's.
    assert captured_samples.behind(SAMPLES, "codex", (9, 0, 0)) == [
        captured_samples.Behind("codex", "codex/a.txt", "0.163.0", "9.0.0"),
        captured_samples.Behind("codex", "both.json", "0.160.0", "9.0.0"),
    ]


def string_constants(source: str) -> set[str]:
    return {
        node.value for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Constant) and type(node.value) is str
    }


def named_samples(samples: list[str], source: str) -> set[str]:
    """The samples the suite's source names: by its path under the captured folder, or by its file name alone where no
    other sample has that name, as a path built from the folder and the name does."""
    constants = string_constants(source)
    names = collections.Counter(PurePosixPath(sample).name for sample in samples)
    return {
        sample
        for sample in samples
        if sample in constants or (names[PurePosixPath(sample).name] == 1 and PurePosixPath(sample).name in constants)
    }


def reading_modules() -> list[Path]:
    """The suites, and the malformed-input corpus's reader tables, whose well-formed documents the corpus suite
    reads."""
    tests = REPOSITORY / "tests"
    return sorted([*tests.rglob("test_*.py"), *(tests / "malformed_input").glob("readers_*.py")])


def test_every_sample_is_named_by_a_suite_that_reads_it() -> None:
    # A sample no suite names is real output no reader is held to, as an unread capture of --version was.
    samples = sorted(recorded())
    named: set[str] = set()
    for suite in reading_modules():
        if suite.resolve() != Path(__file__).resolve() and CAPTURED not in suite.resolve().parents:
            named |= named_samples(samples, suite.read_text(encoding="utf-8"))
    assert sorted(set(samples) - named) == []


@pytest.mark.parametrize(
    ("source", "named"),
    [
        pytest.param('read(CAPTURED / "codex/version.txt")', {"codex/version.txt"}, id="path"),
        pytest.param('read(CAPTURED / "codex" / "only.txt")', {"codex/only.txt"}, id="unique-name"),
        pytest.param('read(CAPTURED / "claude" / "version.txt")', set(), id="shared-name"),
        pytest.param('# reads codex/version.txt in a comment\nx = "codex/version.txt.bak"', set(), id="not-a-constant"),
    ],
)
def test_a_suite_names_a_sample_by_its_path_or_its_unique_file_name(source: str, named: set[str]) -> None:
    samples = ["claude/version.txt", "codex/version.txt", "codex/only.txt"]
    assert named_samples(samples, source) == named


def test_the_module_imports_on_its_own_from_any_folder(tmp_path: Path) -> None:
    # Isolated, so nothing but what the module puts on sys.path finds the checkout: ejryan89-skill-core's scripts,
    # whose calendar_date, json_reader, and versions are all it imports.
    module = REPOSITORY / "tools" / "captured_samples.py"
    program = f"import json, runpy, sys; runpy.run_path({str(module)!r}); print(json.dumps(sys.path[:1]))"
    done = subprocess.run(
        [sys.executable, "-I", "-c", program],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert done.returncode == 0, done.stderr
    core = REPOSITORY / "skills" / "ejryan89-skill-core" / "scripts"
    found = [os.path.normcase(entry) for entry in json.loads(done.stdout)]
    assert found == [os.path.normcase(str(core))]
