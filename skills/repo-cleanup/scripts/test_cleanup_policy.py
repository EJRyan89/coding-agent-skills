from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import cleanup_policy
from cleanup_policy import PolicyError, Refused, Regenerable, RegenerableFile

SKILL = Path(__file__).resolve().parents[1]
BRACKET = "holds a bracket; a file name pattern takes only * for any run of characters and ? for any one"
NOT_A_NAME = "is not a file name; a file is matched by its file name alone, never a path"
NO_LITERAL = (
    "is a pattern with no literal part, which would match every file; name a part of the file name besides * ? and ."
)
DOTNET = ("*.csproj", "*.vbproj", "*.fsproj")


def test_the_shipped_lists_are_exactly_the_documented_ones_and_live_beside_the_skill() -> None:
    assert SKILL / "references" / "cleanup-policy.json" == cleanup_policy.POLICY_FILE
    regenerable, protected = cleanup_policy.shipped()
    assert {"/".join(entry.directory): entry.projects for entry in regenerable} == {
        "__pycache__": (),
        ".pytest_cache": (),
        ".mypy_cache": (),
        ".ruff_cache": (),
        "node_modules/.cache": (),
        ".vs": (),
        "node_modules": ("package.json",),
        "bin": DOTNET,
        "obj": DOTNET,
    }
    assert not any(entry.added for entry in regenerable)
    assert protected == ("release/",)
    assert cleanup_policy.shipped_files() == (RegenerableFile(".coverage"),)


def test_the_script_holds_no_copy_of_either_list() -> None:
    script = (SKILL / "scripts" / "repo_cleanup.py").read_text(encoding="utf-8")
    for name in ("release/", "__pycache__", ".pytest_cache", "package.json", "csproj", "node_modules", ".coverage"):
        assert name not in script, name


def test_without_additions_the_policy_is_the_shipped_lists() -> None:
    policy = cleanup_policy.configured()
    assert (policy.regenerable, policy.protected) == cleanup_policy.shipped()
    assert policy.regenerable_files == cleanup_policy.shipped_files()
    assert (policy.added_regenerable(), policy.added_regenerable_files(), policy.added_protected) == ([], [], ())
    assert (policy.refused, policy.refused_files) == ((), ())
    assert policy.given == ("", "", "")


def test_added_files_are_added_after_the_shipped_ones_as_written_and_once() -> None:
    policy = cleanup_policy.configured(".venv", regenerable_files="coverage.xml  .DS_Store coverage.xml")
    assert policy.regenerable_files == (
        *cleanup_policy.shipped_files(),
        RegenerableFile("coverage.xml", added=True),
        RegenerableFile(".DS_Store", added=True),
    )
    assert policy.added_regenerable_files() == ["coverage.xml", ".DS_Store"]
    assert policy.added_regenerable() == [".venv"], "a directory addition stays a directory"
    assert (policy.refused, policy.refused_files) == ((), ())
    assert policy.given == (".venv", "", "coverage.xml  .DS_Store coverage.xml")


def test_a_directory_entry_never_names_a_file_nor_a_file_entry_a_directory() -> None:
    policy = cleanup_policy.configured("coverage.xml", regenerable_files=".venv")
    assert [entry.name for entry in policy.regenerable_files if entry.added] == [".venv"]
    assert [entry.directory for entry in policy.regenerable if entry.added] == [("coverage.xml",)]


@pytest.mark.parametrize(
    ("entry", "reason"),
    [
        ("/coverage.xml", "is an absolute path; name a file by its file name alone"),
        ("\\\\server\\coverage.xml", "is an absolute path; name a file by its file name alone"),
        ("C:coverage.xml", "is an absolute path; name a file by its file name alone"),
        ("..", "is a parent-relative path, which reaches outside the worktree"),
        ("../coverage.xml", "is a parent-relative path, which reaches outside the worktree"),
        ("build\\..\\coverage.xml", "is a parent-relative path, which reaches outside the worktree"),
        (".", "names the whole worktree"),
        ("coverage.[xj]ml", BRACKET),
        ("[", BRACKET),
        ("*.csproj.user]", BRACKET),
        ("build/coverage.xml", NOT_A_NAME),
        ("build\\coverage.xml", NOT_A_NAME),
        ("coverage.xml/", NOT_A_NAME),
        ("coverage.xml:stream", NOT_A_NAME),
        (".coverage", "is a shipped entry"),
        ("*", NO_LITERAL),
        ("?", NO_LITERAL),
        ("**", NO_LITERAL),
        ("*.*", NO_LITERAL),
        (".*", NO_LITERAL),
        ("*.", NO_LITERAL),
        ("?.?", NO_LITERAL),
        ("..*", NO_LITERAL),
        ("*..", NO_LITERAL),
        ("*/*.user", NOT_A_NAME),
        ("bin/*.user", NOT_A_NAME),
        ("*\\*.user", NOT_A_NAME),
        ("*.user/", NOT_A_NAME),
        ("*.user:stream", NOT_A_NAME),
        ("/*.user", "is an absolute path; name a file by its file name alone"),
        ("C:*.user", "is an absolute path; name a file by its file name alone"),
        ("../*.user", "is a parent-relative path, which reaches outside the worktree"),
        ("..\\*.user", "is a parent-relative path, which reaches outside the worktree"),
        ("*/../*.user", "is a parent-relative path, which reaches outside the worktree"),
    ],
)
def test_an_added_file_that_could_hold_work_is_refused_with_its_reason_and_not_used(entry: str, reason: str) -> None:
    policy = cleanup_policy.configured(regenerable_files=f"{entry} coverage.xml")
    assert policy.refused_files == (Refused(entry, reason),)
    assert policy.refused == (), "a refused file is never named among the directories"
    assert policy.added_regenerable_files() == ["coverage.xml"], "the other additions are still used"
    assert policy.regenerable_files == (*cleanup_policy.shipped_files(), RegenerableFile("coverage.xml", added=True))


def test_an_added_file_name_pattern_with_a_literal_part_is_used_as_written() -> None:
    # The last ones have a literal part of one character, each a letter, digit, or punctuation configure allows.
    patterns = (
        "*.csproj.user",
        "*.feature.cs",
        "coverage.xm?",
        ".coverage.*",
        "?a",
        "*~",
        "*.?y",
        "X*",
        "*.0",
        "_?",
        "*-",
    )
    policy = cleanup_policy.configured(regenerable_files=" ".join(patterns))
    assert policy.refused_files == ()
    assert policy.added_regenerable_files() == list(patterns)


@pytest.mark.parametrize(
    ("pattern", "name", "matches"),
    [
        ("*.csproj.user", "App.csproj.user", True),
        ("*.csproj.user", ".csproj.user", True),
        ("*.csproj.user", "App.csproj.user.bak", False),
        ("*.csproj.user", "App.CSPROJ.USER", False),
        ("*.csproj.user", "App.Csproj.user", False),
        ("coverage.xm?", "coverage.xml", True),
        ("coverage.xm?", "coverage.xm", False),
        ("coverage.xm?", "coverage.xmll", False),
        ("coverage.xm?", "COVERAGE.XML", False),
        ("*.user", "App/x.user", False),
        ("*.user", "App\\x.user", False),
        ("?.user", "/.user", False),
        ("*.user", "x:y.user", False),
        ("*.user", "C:x.user", False),
        ("x*", "x/", False),
        ("*.user", "", False),
    ],
)
def test_an_added_pattern_matches_one_file_name_in_its_letter_case_never_a_path(
    pattern: str, name: str, matches: bool
) -> None:
    (entry,) = [
        entry for entry in cleanup_policy.configured(regenerable_files=pattern).regenerable_files if entry.added
    ]
    assert entry.matches(name) is matches


def test_a_shipped_name_matches_only_itself_exactly() -> None:
    (shipped,) = cleanup_policy.shipped_files()
    assert shipped.matches(".coverage")
    for name in (".Coverage", ".COVERAGE", "x.coverage", ".coverage.1", "pkg/.coverage", ""):
        assert not shipped.matches(name), name
    assert not RegenerableFile("cov?rage").matches("coverage"), "a shipped name is never read as a pattern"
    assert not RegenerableFile("*").matches("anything"), "a shipped name is never read as a pattern"


def test_an_added_file_name_in_any_letters_digits_and_allowed_punctuation_is_used_as_written() -> None:
    names = ("Xcode-Report_v2.XML", "XX.log")
    policy = cleanup_policy.configured(regenerable_files=" ".join(names))
    assert policy.refused_files == ()
    assert policy.added_regenerable_files() == list(names)


def test_a_file_entry_with_no_name_is_refused() -> None:
    assert cleanup_policy.file_refusal("", set()) == "names no file"


def test_additions_are_added_after_the_shipped_entries_as_written_and_once() -> None:
    policy = cleanup_policy.configured(".venv .tox=tox.ini,setup.cfg  build/cache .venv", "hotfix/ support/ hotfix/")
    defaults, prefixes = cleanup_policy.shipped()
    assert policy.regenerable == (
        *defaults,
        Regenerable((".venv",), (), added=True),
        Regenerable((".tox",), ("tox.ini", "setup.cfg"), added=True),
        Regenerable(("build", "cache"), (), added=True),
    )
    assert policy.added_regenerable() == [".venv", ".tox=tox.ini,setup.cfg", "build/cache"]
    assert policy.protected == (*prefixes, "hotfix/", "support/")
    assert policy.added_protected == ("hotfix/", "support/")
    assert policy.refused == ()
    assert policy.given == (".venv .tox=tox.ini,setup.cfg  build/cache .venv", "hotfix/ support/ hotfix/", "")


def test_a_shipped_prefix_in_another_letter_case_is_not_an_addition() -> None:
    policy = cleanup_policy.configured(protected="RELEASE/ Release/")
    assert policy.added_protected == ()
    assert policy.protected == cleanup_policy.shipped()[1]


def test_a_protected_prefix_matches_a_branch_in_any_letter_case() -> None:
    policy = cleanup_policy.configured(protected="hotfix/")
    for name, prefix in (
        ("release/4.10", "release/"),
        ("Release/4.10", "release/"),
        ("hotfix/login", "hotfix/"),
        ("HOTFIX/login", "hotfix/"),
        ("hotfixes/login", None),
        ("topic/hotfix/login", None),
    ):
        assert policy.protecting(name) == prefix, name


@pytest.mark.parametrize(
    ("entry", "reason"),
    [
        ("=tox.ini", "names no directory"),
        ("/cache", "is an absolute path; name a directory inside the worktree"),
        ("\\\\server\\cache", "is an absolute path; name a directory inside the worktree"),
        ("C:/cache", "is an absolute path; name a directory inside the worktree"),
        ("c:cache", "is an absolute path; name a directory inside the worktree"),
        ("../cache", "is a parent-relative path, which reaches outside the worktree"),
        ("build/../../cache", "is a parent-relative path, which reaches outside the worktree"),
        ("..", "is a parent-relative path, which reaches outside the worktree"),
        (".", "names the whole worktree"),
        ("./", "names the whole worktree"),
        ("./cache", "holds an empty or '.' folder; write the path from the folder that holds the directory"),
        ("build//cache", "holds an empty or '.' folder; write the path from the folder that holds the directory"),
        ("*.egg-info", "holds a wildcard; a directory is matched by its name as written"),
        ("bin", "is a shipped entry; an addition cannot change the project files it needs"),
        ("node_modules=yarn.lock", "is a shipped entry; an addition cannot change the project files it needs"),
        ("node_modules\\.cache", "is a shipped entry; an addition cannot change the project files it needs"),
        (".tox=", "names an empty project file"),
        (".tox=tox.ini,,setup.cfg", "names an empty project file"),
        (".tox=sub/tox.ini", "names project file sub/tox.ini, which is not a file name beside the directory"),
        (".tox=..", "names project file .., which is not a file name beside the directory"),
        (".tox=**", "names project file **, which is not a file name beside the directory"),
        (".tox=a:b", "names project file a:b, which is not a file name beside the directory"),
        (".tox=a=b", "names project file a=b, which is not a file name beside the directory"),
        ("C:/cache=tox.ini", "is an absolute path; name a directory inside the worktree"),
    ],
)
def test_an_added_entry_that_could_hold_work_is_refused_with_its_reason_and_not_used(entry: str, reason: str) -> None:
    policy = cleanup_policy.configured(f"{entry} .venv")
    assert policy.refused == (Refused(entry, reason),)
    assert policy.added_regenerable() == [".venv"], "the other additions are still used"


def write_policy(directory: Path, document: object) -> Path:
    path = directory / "cleanup-policy.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def shipped_document(**changes: object) -> dict[str, object]:
    return {
        "schema_version": 1,
        "protected_prefixes": ["release/"],
        "regenerable": [{"directory": "__pycache__", "projects": []}],
        "regenerable_files": [".coverage"],
        **changes,
    }


def test_a_sound_shipped_file_is_read_as_written(tmp_path: Path) -> None:
    path = write_policy(
        tmp_path,
        shipped_document(
            regenerable=[{"directory": "bin", "projects": ["*.csproj"]}],
            regenerable_files=["coverage.xml", ".coverage"],
            protected_prefixes=["x/"],
        ),
    )
    assert cleanup_policy.shipped(path) == ((Regenerable(("bin",), ("*.csproj",)),), ("x/",))
    assert cleanup_policy.shipped_files(path) == (RegenerableFile("coverage.xml"), RegenerableFile(".coverage"))
    policy = cleanup_policy.configured("obj", "y/", path, regenerable_files=".DS_Store coverage.xml")
    assert policy.added_regenerable() == ["obj"]
    assert policy.added_regenerable_files() == [".DS_Store"]
    assert policy.refused_files == (Refused("coverage.xml", "is a shipped entry"),)


def test_a_shipped_file_may_name_no_regenerable_file(tmp_path: Path) -> None:
    path = write_policy(tmp_path, shipped_document(regenerable_files=[]))
    assert cleanup_policy.shipped_files(path) == ()
    policy = cleanup_policy.configured(path=path, regenerable_files=".coverage")
    assert policy.added_regenerable_files() == [".coverage"]


@pytest.mark.parametrize(
    ("document", "message"),
    [
        ("not json", "cannot read the cleanup policy"),
        (shipped_document(schema_version=2), r"\$\.schema_version must be one of 1"),
        (shipped_document(protected_prefixes=[]), r"\$\.protected_prefixes must be a non-empty array"),
        (shipped_document(protected_prefixes=[""]), r"\$\.protected_prefixes\[0\] must be a non-empty"),
        (shipped_document(regenerable=[{"directory": "x"}]), r"\$\.regenerable\[0\] must be an object with"),
        (shipped_document(extra=1), r"\$ must be an object of known fields"),
        (
            shipped_document(regenerable=[{"directory": "../x", "projects": []}]),
            r"\$\.regenerable\[0\] \.\./x is a parent-relative path",
        ),
        (
            shipped_document(regenerable=[{"directory": "x", "projects": []}, {"directory": "x", "projects": []}]),
            "names a directory more than once",
        ),
        (
            {key: value for key, value in shipped_document().items() if key != "regenerable_files"},
            r"\$ must be an object with",
        ),
        (shipped_document(regenerable_files=".coverage"), r"\$\.regenerable_files must be an array"),
        (shipped_document(regenerable_files=[1]), r"\$\.regenerable_files\[0\] must be a non-empty"),
        (shipped_document(regenerable_files=[""]), r"\$\.regenerable_files\[0\] must be a non-empty"),
        (
            shipped_document(regenerable_files=["build/.coverage"]),
            r"\$\.regenerable_files\[0\] build/\.coverage is not a file name",
        ),
        (shipped_document(regenerable_files=["*.xml"]), r"\$\.regenerable_files\[0\] \*\.xml holds a wildcard"),
        (
            shipped_document(regenerable_files=["coverage.xm?"]),
            r"\$\.regenerable_files\[0\] coverage\.xm\? holds a wildcard",
        ),
        (shipped_document(regenerable_files=[".."]), r"\$\.regenerable_files\[0\] \.\. is a parent-relative path"),
        (shipped_document(regenerable_files=[".coverage", ".coverage"]), "names a file more than once"),
    ],
)
def test_a_broken_shipped_file_stops_the_skill(tmp_path: Path, document: object, message: str) -> None:
    path = tmp_path / "cleanup-policy.json"
    path.write_text(document if isinstance(document, str) else json.dumps(document), encoding="utf-8")
    with pytest.raises(PolicyError, match=message):
        cleanup_policy.configured(path=path)


def test_a_missing_shipped_file_stops_the_skill(tmp_path: Path) -> None:
    with pytest.raises(PolicyError, match="cannot read the cleanup policy"):
        cleanup_policy.shipped(tmp_path / "absent.json")
