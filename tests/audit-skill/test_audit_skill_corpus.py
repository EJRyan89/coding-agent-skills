"""The audit-skill cues and checks, held to the pull requests that fixed what they name.

Each folder under tests/fixtures/audit-skill/deterministic-prose holds a skill's SKILL.md as it stood before
the pull request that moved its deterministic prose into a script, and as that pull request left it; corpus.json names
the pull request, its merge commit, and the cues the text before it shows. Exactly those of the deterministic-prose
cues fire on the text before, and none fires on the text after.

status-lines holds a SKILL.md before and after a documentation fix that explained lines its script printed, with that
script as the fix left it, which the fix did not change. Each line corpus.json names as unexplained, of those the fix
explained, is UNEXPLAINED before it and not after it; a line the SKILL.md already named before the fix is not among
them.

runtime-prompt-shape holds a runtime prompt sample as it stood before the pull request that put its untrusted data
first and dropped its capitalised emphasis; corpus.json names the cues and lines the sample shows before it, and the
sample the source tree keeps today shows none.

unguarded-subagent holds a SKILL.md as it stood before the pull request that started its subagent as the guarded
reviewer type rather than a general-purpose one; corpus.json names the line, the skill dependency that declares the
guarded agent, and the agent. The text before it, in a source tree that declares that agent with this checkout's
definition, shows UNGUARDED_SUBAGENT on that line, and the skill the source tree keeps today shows none.

Every fixture is, byte for byte, the text its entry names at the commit or its parent, path included, so a
later rename of a skill or a name it mentions leaves the fixtures as their commits hold them. Each entry's commit is
the full merge commit of its pull request, and each family's folders and entries name the same fixtures.
"""

from __future__ import annotations

import io
import json
import re
import sys
from contextlib import redirect_stdout
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("audit-skill")))

import file_presence
import skill_inventory
from git_client import GitClient

REPOSITORY = Path(__file__).resolve().parents[2]
FIXTURES = REPOSITORY / "tests" / "fixtures" / "audit-skill"
CORPUS = json.loads((FIXTURES / "corpus.json").read_text(encoding="utf-8"))
PROSE_CUES = {name for name, _ in skill_inventory.PROSE_CUES}


def scan(*paths: Path) -> list[str]:
    output = io.StringIO()
    with redirect_stdout(output):
        code = skill_inventory.main(["scan", *(str(path) for path in paths)])
    assert code == 0, output.getvalue()
    return output.getvalue().splitlines()


def prose_cues(path: Path) -> set[str]:
    return {line.split()[3] for line in scan(path) if line.startswith("CUE ") and line.split()[3] in PROSE_CUES}


@pytest.mark.parametrize("skill", sorted(CORPUS["deterministic-prose"]))
def test_each_cue_fires_on_the_prose_its_pull_request_moved_into_a_script(skill: str) -> None:
    folder = FIXTURES / "deterministic-prose" / skill
    assert set(CORPUS["deterministic-prose"][skill]["cues"]) == prose_cues(folder / "before.md")


@pytest.mark.parametrize("skill", sorted(CORPUS["deterministic-prose"]))
def test_no_cue_fires_once_the_pull_request_moved_the_prose(skill: str) -> None:
    assert set() == prose_cues(FIXTURES / "deterministic-prose" / skill / "after.md")


def test_the_corpus_holds_every_cue_and_a_text_on_each_side_of_each_fix() -> None:
    named = {cue for entry in CORPUS["deterministic-prose"].values() for cue in entry["cues"]}
    assert named == PROSE_CUES
    for folder in file_presence.listed(FIXTURES / "deterministic-prose"):
        assert [path.name for path in file_presence.listed(folder)] == ["after.md", "before.md"]


def disagreements(fixtures: Path, corpus: dict[str, dict[str, object]]) -> list[str]:
    """Each folder of the fixtures that no corpus entry names, and each entry with no folder, at both levels: a family
    and the entries in it."""
    families = {path.name for path in fixtures.iterdir() if path.is_dir()}
    found = [f"folder {name} has no entry" for name in sorted(families - set(corpus))]
    found += [f"entry {name} has no folder" for name in sorted(set(corpus) - families)]
    for family in sorted(families & set(corpus)):
        folders = {path.name for path in (fixtures / family).iterdir() if path.is_dir()}
        found += [f"folder {family}/{name} has no entry" for name in sorted(folders - set(corpus[family]))]
        found += [f"entry {family}/{name} has no folder" for name in sorted(set(corpus[family]) - folders)]
    return found


def test_every_family_s_folders_and_entries_name_the_same_fixtures() -> None:
    assert disagreements(FIXTURES, CORPUS) == []


def test_a_folder_without_an_entry_or_an_entry_without_a_folder_disagrees_in_any_family(tmp_path: Path) -> None:
    for folder in ("status-lines/kept", "status-lines/orphan", "unlisted/one", "runtime-prompt-shape/kept"):
        (tmp_path / folder).mkdir(parents=True)
    corpus: dict[str, dict[str, object]] = {
        "status-lines": {"kept": {}},
        "runtime-prompt-shape": {"kept": {}, "gone": {}},
        "unguarded-subagent": {},
    }
    assert disagreements(tmp_path, corpus) == [
        "folder unlisted has no entry",
        "entry unguarded-subagent has no folder",
        "entry runtime-prompt-shape/gone has no folder",
        "folder status-lines/orphan has no entry",
    ]


def test_each_entry_names_the_full_merge_commit_of_its_pull_request() -> None:
    for family, entries in CORPUS.items():
        for name, entry in entries.items():
            assert re.fullmatch(r"[0-9a-f]{40}", entry["commit"]), (family, name, entry["commit"])
            subject = GitClient().output(["log", "-1", "--format=%s", entry["commit"]], directory=REPOSITORY)
            assert subject.rstrip().endswith(f"(#{entry['pull_request']})"), (family, name, subject)


@pytest.mark.parametrize("skill", sorted(CORPUS["status-lines"]))
def test_the_lines_a_documentation_fix_explained_are_unexplained_before_it_only(skill: str, tmp_path: Path) -> None:
    entry = CORPUS["status-lines"][skill]
    fixture = FIXTURES / "status-lines" / skill
    script = Path(entry["script"])
    found: dict[str, set[str]] = {}
    for side in ("before", "after"):
        root = tmp_path / side
        (root / ".git").mkdir(parents=True)
        skill_md = root / entry["path"]
        skill_md.parent.mkdir(parents=True)
        skill_md.write_text((fixture / f"{side}.md").read_text(encoding="utf-8"), encoding="utf-8")
        (root / script).parent.mkdir(parents=True)
        (root / script).write_text((fixture / f"{script.name}.txt").read_text(encoding="utf-8"), encoding="utf-8")
        lines = scan(skill_md.parent)
        found[side] = {line.split()[3] for line in lines if line.startswith("UNEXPLAINED ")}
        assert {line.split()[1] for line in lines if line.startswith("UNEXPLAINED ")} <= {
            (root / script).resolve().as_posix()
        }
    explained = set(entry["unexplained"])
    assert explained <= found["before"]
    assert set() == explained & found["after"]


def shape_cues(lines: list[str], sample: Path) -> list[list[object]]:
    prefix = f"CUE {sample.as_posix()} "
    return [[int(line.split()[2]), line.split()[3]] for line in lines if line.startswith(prefix)]


@pytest.mark.parametrize("role", sorted(CORPUS["runtime-prompt-shape"]))
def test_a_prompt_sample_shows_its_shape_cues_before_its_fix_and_none_after(role: str, tmp_path: Path) -> None:
    entry = CORPUS["runtime-prompt-shape"][role]
    (tmp_path / "deploy-meta").mkdir()
    (tmp_path / "deploy-meta" / f"{entry['skill']}.json").write_text("{}", encoding="utf-8")
    skill = tmp_path / "skills" / entry["skill"] / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("Start one subagent with this prompt: `Read <prompt file> and follow it.`\n", encoding="utf-8")
    before = tmp_path / entry["sample"]
    before.parent.mkdir(parents=True)
    before.write_bytes((FIXTURES / "runtime-prompt-shape" / role / "before.txt").read_bytes())
    assert entry["cues"] == shape_cues(scan(skill.parent), before)
    after = REPOSITORY / entry["sample"]
    lines = scan(REPOSITORY / "skills" / entry["skill"])
    assert f"REPLY_BOUNDED {after.as_posix()} yes" in lines
    assert shape_cues(lines, after) == []


@pytest.mark.parametrize("skill", sorted(CORPUS["unguarded-subagent"]))
def test_a_general_purpose_subagent_is_unguarded_before_its_fix_and_not_after(skill: str, tmp_path: Path) -> None:
    entry = CORPUS["unguarded-subagent"][skill]
    (tmp_path / "deploy-meta").mkdir()
    for name, metadata in (
        (skill, {"skill_deps": entry["skill_deps"]}),
        *((dependency, {"agent_deps": [entry["agent"]]}) for dependency in entry["skill_deps"]),
    ):
        (tmp_path / "deploy-meta" / f"{name}.json").write_text(json.dumps(metadata), encoding="utf-8")
    (tmp_path / "agents").mkdir()
    definition = f"{entry['agent']}.md"
    (tmp_path / "agents" / definition).write_bytes((REPOSITORY / "agents" / definition).read_bytes())
    before = tmp_path / entry["path"]
    before.parent.mkdir(parents=True)
    before.write_bytes((FIXTURES / "unguarded-subagent" / skill / "before.md").read_bytes())
    unguarded = [line for line in scan(before.parent) if line.startswith("UNGUARDED_SUBAGENT ")]
    assert unguarded == [f"UNGUARDED_SUBAGENT {before.as_posix()} {entry['line']} {entry['agent']}"]
    today = scan(REPOSITORY / Path(entry["path"]).parent)
    assert [line for line in today if line.startswith("UNGUARDED_SUBAGENT ")] == []
    assert f"AGENT {entry['agent']} {(REPOSITORY / 'agents' / definition).as_posix()}" in today


def corpus_texts() -> list[tuple[Path, str]]:
    """Each fixture file and the revision and path, `<revision>:<path>`, whose text it holds."""
    texts: list[tuple[Path, str]] = []
    for family in ("deterministic-prose", "status-lines"):
        for name, entry in CORPUS[family].items():
            folder = FIXTURES / family / name
            texts += [(folder / "before.md", f"{entry['commit']}^:{entry['path']}")]
            texts += [(folder / "after.md", f"{entry['commit']}:{entry['path']}")]
            if "script" in entry:
                script = Path(entry["script"])
                # The one script stands for both sides, so the fix left it as its parent had it.
                texts += [
                    (folder / f"{script.name}.txt", f"{commit}:{script.as_posix()}")
                    for commit in (entry["commit"], f"{entry['commit']}^")
                ]
    for name, entry in CORPUS["runtime-prompt-shape"].items():
        texts += [(FIXTURES / "runtime-prompt-shape" / name / "before.txt", f"{entry['commit']}^:{entry['sample']}")]
    for name, entry in CORPUS["unguarded-subagent"].items():
        texts += [(FIXTURES / "unguarded-subagent" / name / "before.md", f"{entry['commit']}^:{entry['path']}")]
    return texts


@pytest.mark.parametrize(("fixture", "revision"), corpus_texts(), ids=lambda value: str(value))
def test_each_fixture_is_the_named_commits_text_byte_for_byte(fixture: Path, revision: str) -> None:
    # A rename across the repository must not reach these texts: each is what its commit held, so a cue is held to
    # the prose a pull request actually changed.
    assert committed_text(revision) == fixture.read_bytes()


def committed_text(revision: str) -> bytes:
    """The bytes `git show <revision>` prints; a revision git cannot read fails with git's own message, never as
    empty text compared with the fixture."""
    shown = GitClient().run(["show", revision], directory=REPOSITORY)
    assert shown.returncode == 0, f"git show {revision} failed: {shown.stderr.strip()}"
    return shown.output_bytes()


def test_a_revision_git_cannot_read_fails_with_gits_message() -> None:
    with pytest.raises(AssertionError, match=r"git show 0{40}:missing\.md failed: fatal: "):
        committed_text("0" * 40 + ":missing.md")
