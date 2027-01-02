---
name: audit-repository
description: >-
  Run this repository's audits per release: before tagging, the release audit of the diff since the last tag and
  the twin sweep of each fix since it; after it, the rotation audit of one area read whole and the guidance audit
  of each runtime's published guidance. Writes the briefs for read-only readers, then files what they confirm.
argument-hint: "release [--since REF] | twins [--since REF] | rotation [--ask AREA] [--record TAG --briefs DIR [--unread]] | guidance [--record TAG]"
disable-model-invocation: true
allowed-tools: ["Bash(python -B .claude/skills/audit-repository/scripts/audit_repository.py *)", "PowerShell(python -B .claude/skills/audit-repository/scripts/audit_repository.py *)"]
---

Read and follow `../../../.claude/skills/audit-repository/SKILL.md`, a path relative to this file, as the authoritative workflow.
Run its commands from the repository root, the folder that holds `.agents` and `.claude`, and resolve every relative path it names from there.
On Codex, a command that reaches the network, or writes in `.agents`, in `.git`, or outside the checkout and the temporary folder, needs an approval to run outside the sandbox: see "Network access" and "Writing outside the workspace" in `docs/codex-support.md`.
