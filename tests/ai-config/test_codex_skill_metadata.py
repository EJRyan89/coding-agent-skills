"""audit-ai-config's reading of a skill's `metadata`, held to what Codex itself loads and refuses.

tests/fixtures/captured-output/codex/app-server-skill-metadata.jsonl holds Codex's own listing of SKILLS, which starts
no model. Once a newer Codex leaves the sample behind, tools/runtime_command_lines.py's weekly run names it
(SAMPLE_BEHIND). Captured again as its `how` in provenance.json says, it fails this suite if Codex has changed its mind
about any of them.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("audit-ai-config")))

import audit_ai_config

from deployer import discovery

SAMPLE = (
    Path(__file__).resolve().parents[1] / "fixtures" / "captured-output" / "codex" / "app-server-skill-metadata.jsonl"
)
# Each fixture skill by its folder and name, with the frontmatter it holds beside its name and description.
SKILLS = {
    "no-metadata": "",
    "metadata-mapping": "metadata:\n  author: x\n  short-description: A demo.\n",
    "metadata-nothing": "metadata:\n",
    "metadata-flow-mapping": "metadata: {author: x}\n",
    "metadata-quoted-key": 'metadata:\n  "a key": b\n',
    "metadata-quoted-key-before-blank": 'metadata:\n  "a key" : b\n',
    "metadata-spaced-key": "metadata:\n  a key: b\n",
    "metadata-anchored": "metadata: &m\n  author: x\n",
    "metadata-commented": "metadata: # note\n  # note\n\n  author: x\n",
    "metadata-flow-mapping-commented": "metadata: {author: x} # note\n",
    "metadata-flow-mapping-below": "metadata:\n  {author: x}\n",
    "metadata-text": "metadata: text\n",
    "metadata-text-below": "metadata:\n  text below\n",
    "metadata-text-with-colon": "metadata: a: b\n",
    "metadata-quoted-text-below": 'metadata:\n  "a: b"\n',
    "metadata-commented-text-below": "metadata:\n  text # a: b\n",
    "metadata-quoted-text-on-two-lines": 'metadata:\n  "a\n  b"\n',
    "metadata-address-below": "metadata:\n  https://example.com\n",
    "metadata-block-scalar": "metadata: |\n  text\n",
    "metadata-quoted-empty": 'metadata: ""\n',
    "metadata-number": "metadata: 5\n",
    "metadata-null": "metadata: null\n",
    "metadata-list": "metadata:\n  - a\n",
    "metadata-list-commented": "metadata: # note\n  # note\n\n  - a\n",
    "metadata-flow-list-below": "metadata:\n  [a]\n",
    "metadata-flow-list-of-mappings-below": "metadata:\n  [a: b]\n",
    "metadata-list-unindented": "metadata:\n- a\n",
    "metadata-list-of-mappings": "metadata:\n  - a: b\n",
    "metadata-flow-list": "metadata: [a]\n",
    "short-description-list": "metadata:\n  author: x\n  short-description:\n    - a\n",
    "short-description-list-unindented": "metadata:\n  short-description:\n  - a\n",
    "short-description-flow-list": "metadata:\n  short-description: [a]\n",
    "short-description-flow-list-of-mappings": "metadata:\n  short-description: [a: b]\n",
    "short-description-mapping": "metadata:\n  short-description:\n    a: b\n",
    "short-description-flow-mapping": "metadata:\n  short-description: {a: b}\n",
    "short-description-in-flow": "metadata: {author: x, short-description: [a]}\n",
    "short-description-quoted-key": 'metadata:\n  "short-description": [a]\n',
    "short-description-single-quoted-key": "metadata:\n  'short-description':\n    - a\n",
    "short-description-after-list-in-flow": "metadata: {tags: [a], short-description: [b]}\n",
    "short-description-quoted-key-in-flow": 'metadata: {"author": "x", "short-description": ["a"]}\n',
    "short-description-in-flow-lines": "metadata: {author: x,\n  short-description: [a]}\n",
    "short-description-in-flow-below": "metadata:\n  {short-description: {a: b}}\n",
    "short-description-text-in-flow": "metadata: {short-description: a}\n",
    "short-description-nested-in-flow": "metadata: {x: {short-description: [a]}}\n",
    "short-description-quoted-in-flow": 'metadata: {a: "b, short-description: [c]"}\n',
    "short-description-flow-list-commented": "metadata:\n  short-description: [a] # note: this\n",
    "short-description-flow-list-below": "metadata:\n  short-description:\n    [a: b]\n",
    "short-description-list-commented": "metadata:\n  short-description: # note\n    # note\n    - a\n",
    "short-description-text-below": "metadata:\n  short-description:\n    text below\n",
    "short-description-quoted-text-below": 'metadata:\n  short-description:\n    "a: b"\n',
    "short-description-last-nothing": "metadata:\n  author: x\n  short-description:\n",
    "short-description-nothing": "metadata:\n  short-description:\n  author: x\n",
    "short-description-number": "metadata:\n  short-description: 5\n",
    "short-description-block-scalar": "metadata:\n  short-description: |\n    - a\n",
    "short-description-nested": "metadata:\n  x:\n    short-description: [a]\n",
    "other-list": "metadata:\n  tags:\n    - a\n",
    "other-mapping": "metadata:\n  a:\n    b: c\n",
    "compatibility-long": f"compatibility: {'a' * 501}\n",
    "compatibility-empty": 'compatibility: ""\n',
    "compatibility-list": "compatibility:\n  - a\n",
}


def write_skills(root: Path) -> None:
    """Write SKILLS under `root`'s .agents/skills, where Codex reads a repository's skills."""
    for name, extra in SKILLS.items():
        folder = root / ".agents" / "skills" / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: Demo.\n{extra}---\n\nBody.\n", encoding="utf-8", newline="\n"
        )


def codex_refuses() -> set[str]:
    """The fixture skills the sample says Codex could not load."""
    refused = discovery.parse_codex_refusals(SAMPLE.read_text(encoding="utf-8").splitlines())
    return {refusal.directory.replace("\\", "/").rpartition("/")[2] for refusal in refused}


def test_the_sample_lists_every_fixture_skill_as_loaded_or_refused() -> None:
    loaded = discovery.parse_codex(SAMPLE.read_text(encoding="utf-8").splitlines())
    assert set(loaded).isdisjoint(codex_refuses())
    assert set(loaded) | codex_refuses() == set(SKILLS)


@pytest.mark.parametrize("name", SKILLS)
def test_the_audit_reports_a_skill_codex_refuses_and_no_other(name: str, tmp_path: Path) -> None:
    write_skills(tmp_path)
    reported = [
        (finding.severity, finding.check)
        for finding in audit_ai_config.check_copilot_configuration(tmp_path, {})
        if finding.path == f".agents/skills/{name}/SKILL.md" and finding.check == "codex-skill"
    ]
    assert reported == ([("ERROR", "codex-skill")] if name in codex_refuses() else [])
