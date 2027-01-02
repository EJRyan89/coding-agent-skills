"""The harness of the fault corpus's later faults, shown on fixture entry points: what later_faults.check
refuses of a run whose later git command fails, or whose disk fills after its first change, and what it lets pass.

The suites test_faults_later_<group>.py run the corpus's drivers under the same two faults.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "validation"))

import fault_check
import fault_runner
import later_faults
from fault_table import GIT_EXIT, GIT_TIMEOUT, LATER_GIT, MISSING, WRITE_FAILS, Driver
from later_faults import BUILDERS, REPOSITORYS, SHIPPED, TOOLS

CORE = fault_check.REPOSITORY / fault_check.SKILL_CORE
DOCSTRING = "A fixture.\n\nExit status:\n  0  done\n  1  a last line FAILED <reason>\n"
HEADER = (
    "import subprocess, sys, tempfile\nfrom pathlib import Path\nfrom console import run_main\n"
    "import atomic_file\nfrom git_client import GitClient\nfrom github_client import GitHubClient\n"
    "git = GitClient().output\n"
)
FIRST = "git(['--version'])\n"
SECOND = "git(['var', 'GIT_AUTHOR_IDENT'])\n"
WRITE = "Path('record.json').write_text('new')\n"
SWALLOWED = "try:\n    git(['var', 'GIT_AUTHOR_IDENT'])\nexcept Exception:\n    print('quiet')\n"
BOTH = ("{work}/first.json", "{work}/second.json")
REPLACE = "for name in ('first.json', 'second.json'):\n    atomic_file.replace_tracked(Path.cwd(), Path(name), 'new')\n"


@pytest.fixture
def entry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """What makes an entry point of a body, and the driver that runs it in this test's own repository."""
    monkeypatch.setattr(fault_check, "REPOSITORY", tmp_path)
    monkeypatch.setattr(fault_check, "SKILL_CORE", CORE)
    monkeypatch.setattr(fault_check, "shared_checkout", lambda: tmp_path / "checkout")

    def files(fixture: Any) -> None:
        for name in ("first.json", "first.md", "second.json"):
            (fixture.work / name).write_text("old", encoding="utf-8")

    def make(body: str, **options: Any) -> Driver:
        main = "".join(f"    {line}\n" for line in body.splitlines())
        (tmp_path / "entry.py").write_text(
            f'"""{DOCSTRING}"""\n{HEADER}def main() -> int:\n{main}    return 0\n'
            'if __name__ == "__main__":\n    run_main(main)\n',
            encoding="utf-8",
        )
        return Driver("entry.py", "", (), prepare=files, **{"git": True, **options})

    return make


def problem_of(driver: Driver, fault: str, path: str | None = None) -> str:
    """What later_faults.check refuses of the driver's runs, or "" when it refuses nothing."""
    try:
        later_faults.check(driver, fault, path)
    except AssertionError as failed:
        return str(failed)
    return ""


@pytest.mark.parametrize(
    ("body", "options", "problem"),
    [
        pytest.param(FIRST + SECOND, {}, "", id="a refusal naming git's reason"),
        pytest.param(FIRST + SWALLOWED, {}, "its output never names git's reason", id="a failure read as nothing"),
        pytest.param(FIRST + SWALLOWED, {"unnamed_git": {"var": "why"}}, "", id="an unnamed failure excused"),
        pytest.param(
            FIRST + SECOND,
            {"unnamed_git": {"var": "why"}},
            "no run needs the driver's unnamed_git entry 'var'",
            id="an unnamed failure excused that is named",
        ),
        pytest.param(
            FIRST + WRITE + SECOND,
            {},
            "it does not say it changed ['work/record.json']",
            id="a change before the failure left unsaid",
        ),
        pytest.param(FIRST + WRITE + "print('WROTE record.json')\n" + SECOND, {}, "", id="a change said"),
        pytest.param(FIRST + WRITE + SECOND, {"unsaid_git": {"var": "why"}}, "", id="an unsaid change excused"),
        pytest.param(
            FIRST + SECOND,
            {"unsaid_git": {"var": "why"}},
            "no run needs the driver's unsaid_git entry 'var'",
            id="an unsaid change excused that no run leaves",
        ),
        pytest.param(FIRST + WRITE + SWALLOWED.replace("'quiet'", "'bad config'"), {}, "", id="a change at exit 0"),
        pytest.param(
            FIRST
            + "try:\n    git(['var', 'GIT_AUTHOR_IDENT'])\nexcept Exception:\n    print('bad config')\n    return 5\n",
            {},
            "it exited 5, which its exit table does not name",
            id="an exit no table names",
        ),
        pytest.param(
            FIRST + "try:\n    git(['var', 'GIT_AUTHOR_IDENT'])\nexcept Exception:\n    import traceback\n"
            "    traceback.print_exc()\n    return 1\n",
            {},
            "it printed a traceback",
            id="a traceback",
        ),
        pytest.param(
            FIRST + "try:\n    git(['var', 'GIT_AUTHOR_IDENT'])\nexcept Exception:\n    print('bad config')\n"
            "    subprocess.run(['other'])\n",
            {},
            "the harness stopped it: started a program: other",
            id="a program started only after the failure",
        ),
        pytest.param(
            FIRST + SWALLOWED.replace("'quiet'", "'bad config'") + "subprocess.run(['other'])\n",
            {},
            "",
            id="a program the unfaulted run starts too",
        ),
    ],
)
def test_a_later_git_failure_is_named_with_what_had_changed(
    entry: Any, body: str, options: dict[str, Any], problem: str
) -> None:
    found = problem_of(entry(body, **options), LATER_GIT)
    assert problem in found if problem else found == ""


@pytest.mark.parametrize(
    ("change", "changed"),
    [
        pytest.param(WRITE, "record.json", id="a write"),
        pytest.param("Path('first.json').unlink()\n", "first.json", id="a removal"),
        pytest.param("git(['init', '--quiet', 'made'])\n", "made", id="a change git makes"),
        pytest.param(
            "subprocess.run(['git', 'init', '--quiet', 'made'], check=True)\n", "made", id="a git started by itself"
        ),
    ],
)
def test_a_command_repeated_after_a_change_is_failed_there_and_one_repeated_before_it_is_not(
    entry: Any, change: str, changed: str
) -> None:
    driver = entry(FIRST + SECOND + SECOND + change + SECOND + SECOND)
    commands = later_faults.run_once(driver, LATER_GIT)[1]["git"]
    assert [command[0] for command in commands if command[2] == "var"] == ["", "after change 1"]
    assert f"'work/{changed}" in problem_of(driver, LATER_GIT).partition("it does not say it changed ")[2]


def test_a_command_repeated_after_each_of_two_changes_is_failed_after_each(entry: Any) -> None:
    body = FIRST + SECOND + WRITE + "print('WROTE record.json')\n" + SECOND + "Path('first.json').unlink()\n" + SECOND
    driver = entry(body)
    commands = later_faults.run_once(driver, LATER_GIT)[1]["git"]
    assert [command[0] for command in commands] == ["", "", "after change 1", "after change 2"]
    assert "it does not say it changed ['work/first.json']" in problem_of(driver, LATER_GIT)


def test_what_watched_paths_hold_is_read_for_a_file_and_a_folder_and_what_cannot_be_read_is_no_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    alone, folder = tmp_path / "alone.json", tmp_path / "folder"
    (folder / "empty").mkdir(parents=True)
    for path in (alone, folder / "kept.json"):
        path.write_text("text", encoding="utf-8")
    watched = [str(alone), str(folder), str(tmp_path / "missing")]
    held = {alone: b"text", folder: None, folder / "empty": None, folder / "kept.json": b"text"}
    assert fault_runner.contents(watched) == held

    def refused(path: Path) -> bytes:
        raise PermissionError(13, "Permission denied (injected)", str(path))

    monkeypatch.setattr(Path, "read_bytes", refused)
    assert fault_runner.contents(watched) == dict.fromkeys(held)


def test_a_file_made_and_removed_between_two_git_commands_is_no_change(entry: Any) -> None:
    driver = entry(FIRST + SECOND + WRITE + "Path('record.json').unlink()\n" + SECOND)
    assert [command[0] for command in later_faults.run_once(driver, LATER_GIT)[1]["git"]] == ["", ""]


def test_a_watched_file_opened_to_write_and_left_as_it_was_is_no_change(entry: Any) -> None:
    # A program's start opens the null device to write, which Windows names as a file of the folder the run is in.
    driver = entry(FIRST + SECOND + "Path('first.json').open('a').close()\n" + SECOND)
    assert [command[0] for command in later_faults.run_once(driver, LATER_GIT)[1]["git"]] == ["", ""]


def test_a_streamed_command_runs_and_is_failed_as_any_other(entry: Any) -> None:
    streamed = (
        "with GitClient().stream(['var', 'GIT_AUTHOR_IDENT']) as stream:\n"
        "    print('READ', len(stream.readline()) > 0, stream.stderr().strip())\n"
    )
    driver = entry(FIRST + streamed)
    finished, record, _ = later_faults.run_once(driver, LATER_GIT)
    assert finished.stdout.split() == ["READ", "True"], finished
    failed, reached, _ = later_faults.run_once(driver, LATER_GIT, failing=record["git"][1])
    assert reached["reached"]
    assert failed.stdout.startswith("READ False fatal: bad config"), failed


def test_the_command_that_fails_runs_when_it_is_tried_again(entry: Any) -> None:
    driver = entry(FIRST + SWALLOWED + SECOND + "print('DONE')\n")
    command = later_faults.run_once(driver, LATER_GIT)[1]["git"][1]
    finished, record, _ = later_faults.run_once(driver, LATER_GIT, failing=command)
    assert record["reached"]
    assert finished.stdout.split() == ["quiet", "DONE"]


@pytest.mark.parametrize(
    ("folder", "label"),
    [
        ("tempfile.mkdtemp(prefix='made-')", "<made>"),
        ("Path(tempfile.gettempdir(), 'canary-' + __import__('secrets').token_hex(6))", "<made>"),
        ("Path.cwd() / 'made'", "<fixture>"),
    ],
)
def test_a_command_naming_a_made_up_folder_or_an_object_is_found_again_in_the_next_run(
    entry: Any, folder: str, label: str
) -> None:
    driver = entry(
        FIRST + f"folder = Path({folder})\nfolder.mkdir(exist_ok=True)\ntry:\n"
        "    git(['-C', str(folder), 'init', '--quiet'])\n"
        "    git(['-C', str(folder), 'rev-parse', __import__('secrets').token_hex(20)])\n"
        "finally:\n    __import__('shutil').rmtree(folder)\n",
        unsaid_git={} if label == "<made>" else {"init": "why", "rev-parse": "why"},
    )
    commands = later_faults.run_once(driver, LATER_GIT)[1]["git"]
    assert label in commands[1][3]
    assert commands[2][-1] == "<object>"
    assert "it never reached the fault" not in problem_of(driver, LATER_GIT)


def test_a_command_the_next_run_spells_another_way_is_no_run_of_its_failure(entry: Any) -> None:
    unlike = "git(['-c', 'fixture.word=' + __import__('secrets').token_hex(3), '--version'])\n"
    assert "it never reached the fault" in problem_of(entry(FIRST + unlike), LATER_GIT)


def test_gh_gives_the_driver_s_answer_and_fails_any_other_request_where_git_is_the_fault(entry: Any) -> None:
    asked = "GitHubClient().json(['api', 'rate_limit'], retry=False)\n"
    answered = {"gh": True, "gh_answers": {"rate_limit": "{}"}}
    assert problem_of(entry(asked + FIRST + SECOND, **answered), LATER_GIT) == ""
    # A driver that says nothing of gh is stopped there, before git, which is no run of a later git command.
    assert "it starts no git command" in problem_of(entry(asked + FIRST + SECOND), LATER_GIT)
    other = "GitHubClient().json(['api', 'user'], retry=False)\n"
    record = later_faults.run_once(entry(FIRST + other + SECOND, **answered), LATER_GIT)[1]
    assert (record["stopped"], record["reached"]) == (None, False)
    assert len(record["git"]) == 1, "the run went on past a gh request that fails"


def test_gh_answers_a_later_git_fault_s_run_and_another_git_fault_s_only_where_the_driver_gives_an_answer() -> None:
    plain = Driver("entry.py", "", (), git=True, gh=True)
    answering = Driver("entry.py", "", (), git=True, gh=True, gh_answers={"rate_limit": "{}"})
    assert fault_check.gh_answers(plain, LATER_GIT) == {"gh_answers": {}}
    assert fault_check.gh_answers(answering, LATER_GIT) == {"gh_answers": {"rate_limit": "{}"}}
    for fault in (GIT_EXIT, GIT_TIMEOUT):
        assert fault_check.gh_answers(plain, fault) == {}
        assert fault_check.gh_answers(answering, fault) == {"gh_answers": {"rate_limit": "{}"}}
    assert fault_check.gh_answers(answering, MISSING) == {}


@pytest.mark.parametrize(
    ("body", "options", "problem"),
    [
        pytest.param(
            REPLACE,
            {},
            "it does not say it changed ['work/first.json'] before second.json could not be",
            id="a change left unsaid",
        ),
        pytest.param(REPLACE, {"refusal_gaps": {WRITE_FAILS: "#1 the file"}}, "", id="a gap excuses it"),
        pytest.param(REPLACE.replace("'new')", "'new')\n    print(f'WROTE {name}')"), {}, "", id="a change said"),
        pytest.param(
            REPLACE.replace("'new')", "'new')\n    print(f'WROTE {name}')"),
            {"refusal_gaps": {WRITE_FAILS: "#1 the file"}},
            "its refusal gap is closed, so the driver's refusal_gaps entry goes: #1 the file",
            id="a gap that is closed",
        ),
        pytest.param(
            "for name in ('first.json', 'second.json'):\n    Path(name).unlink()\n",
            {},
            "it does not say it changed ['work/first.json']",
            id="a removal",
        ),
        pytest.param("print(Path('second.json').read_text())", {}, "it never reached the fault", id="a file only read"),
        pytest.param(
            REPLACE.replace("for", "try:\n  for").replace("\n    atomic", "\n      atomic")
            + "except OSError:\n    print('WROTE first.json')\n",
            {},
            "it exited 0, as if nothing were wrong",
            id="a failure read as nothing",
        ),
    ],
)
def test_a_disk_that_fills_after_the_first_change_is_refused_naming_the_files_changed(
    entry: Any, body: str, options: dict[str, Any], problem: str
) -> None:
    found = problem_of(entry(body, git=False, changes=BOTH, **options), WRITE_FAILS, BOTH[1])
    assert problem in found if problem else found == ""


def test_the_refused_file_s_own_path_says_nothing_of_the_file_beside_it(entry: Any) -> None:
    beside = ("{work}/first.json", "{work}/first.md")
    driver = entry(REPLACE.replace("second.json", "first.md"), git=False, changes=beside)
    found = problem_of(driver, WRITE_FAILS, beside[1])
    assert "it does not say it changed ['work/first.json'] before first.md could not be" in found


def test_a_file_is_said_by_its_name_or_that_of_the_file_beside_it_with_another_ending() -> None:
    changed = ["summary/insights.json", "summary/insights.md", "work/other.txt"]
    assert later_faults.unsaid(changed, "recorded in insights.json") == ["work/other.txt"]
    assert later_faults.unsaid(changed, "") == changed


@pytest.mark.parametrize(
    "output",
    [
        "",
        "FAILED git config failed in /work/repo: fatal: bad config line 1 in file .git/config",
        "FAILED fatal: bad config line 1 in file .git/config",
        "the configuration, my-config.json, config.json5 and other.config.json",
    ],
)
def test_git_s_reason_or_a_part_of_another_name_says_no_changed_file(output: str) -> None:
    changed = ["store/config.json", "work/repo/.git/config"]
    assert later_faults.unsaid(changed, output) == changed


@pytest.mark.parametrize("output", ["WROTE config.json", "wrote '/store/config.json'.", "C:\\store\\config.json: new"])
def test_a_file_s_whole_name_says_it(output: str) -> None:
    assert later_faults.unsaid(["store/config.json"], output) == []


def test_a_changed_config_the_command_never_names_is_refused_though_git_s_reason_names_one(entry: Any) -> None:
    driver = entry(FIRST + WRITE.replace("record", "config") + SECOND)
    assert "it does not say it changed ['work/config.json']" in problem_of(driver, LATER_GIT)


def test_the_suites_hold_every_run_of_both_faults_between_them() -> None:
    groups = [later_faults.runs(group) for group in (SHIPPED, BUILDERS, TOOLS, REPOSITORYS)]
    assert all(groups)
    every = fault_check.runs_of(LATER_GIT, WRITE_FAILS)
    assert sorted(run_id for group in groups for run_id in fault_check.run_ids(group)) == sorted(
        fault_check.run_ids(every)
    )
    entries = ("skills/a/scripts/a.py", "deploy.py", "tools/plugin_a.py", "tools/a.py", "tests/a.py")
    assert [later_faults.group_of(entry) for entry in entries] == [SHIPPED, SHIPPED, BUILDERS, TOOLS, REPOSITORYS]
