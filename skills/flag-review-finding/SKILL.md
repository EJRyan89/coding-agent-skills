---
name: flag-review-finding
description: "Add, list, edit, or resolve a structured code-review improvement flag. Use it when the user says a review finding was wrong, noisy, or missed something and wants that recorded."
argument-hint: "add [owner/repo#number [--finding LABEL]] CATEGORY BODY | list | findings owner/repo#number | edit ID [--category CATEGORY] [--body BODY] | resolve ID RESOLUTION"
allowed-tools: ["Bash({{PYTHON}} -B \"${CLAUDE_SKILL_DIR}/scripts/flag_review_finding.py\" *)", "PowerShell({{PYTHON}} -B \"${CLAUDE_SKILL_DIR}/scripts/flag_review_finding.py\" *)"]
---

# Flag a review finding

Use the configured code-review flag store through the commands below; do not edit the store, a Markdown ledger, or a review report. Each command prints one fact per line. A failure prints `FAILED <reason>` and changes nothing; show the reason. Keep each command's form: `--` before the free-text values lets one begin with `-`, and each value in a word of its own lets one hold braces. The commands pass a category, rationale, or resolution inside double quotes, where the shell changes some characters, so write each without dollar signs, backticks, backslashes, straight or curly double quotes, tabs, or line breaks, rephrasing any part that holds one, such as `5 dollars` for `$5`.

The user names a pull request as `owner/repo#number` or by its URL; pass it below as `--repository` and `--pull`. The earlier form, `--repository owner/repo --pull N`, means the same: go on with it, and say once in your report that the pull request is now given as `owner/repo#number`. Refuse any option but `--repository`, `--pull`, `--finding`, its older companion `--review-version`, `--category`, and `--body` by name before running anything. When the user names no job, ask whether to add a flag or list the open ones.

Add a flag with a category and rationale. Where evidence is available, support the rationale with it, such as the reviewer's instructions that bear on the finding or the part of its output that shows the cause. Add a flag without evidence just the same, and never delay or refuse one to gather it. Associate the flag with a pull request and finding when it concerns one, using the full `owner/repo` identity and the finding's label, such as `v2 F002`, as the review report shows it. When neither the user nor the conversation gives the label, list the pull request's open findings and ask the user which one they mean:

```bash
{{PYTHON}} -B "${CLAUDE_SKILL_DIR}/scripts/flag_review_finding.py" findings --repository "<owner/repo>" --pull "<number>"
```

It prints `FINDING v<version> <finding> <severity> <path>:<line> <headline>` per open or unverified finding, under the label its report shows, then `COUNT <n>`. Then add the flag with the label as written:

```bash
{{PYTHON}} -B "${CLAUDE_SKILL_DIR}/scripts/flag_review_finding.py" add --repository "<owner/repo>" --pull "<number>" --finding "<label>" -- "<category>" "<rationale>"
```

Without a finding, leave out the options before `--`. It prints `ADDED <flag id>`. When the user says a finding is wrong, add the flag with `--finding` and the category `false-positive` for a problem that is not there or `incorrect-claim` for a finding whose stated facts are wrong, spelled exactly so: the next re-review of that pull request then does not count the finding toward its verdict. A flag without `--finding`, or of any other category, such as `over-rated` or `missed`, leaves the finding counting.

List the open flags:

```bash
{{PYTHON}} -B "${CLAUDE_SKILL_DIR}/scripts/flag_review_finding.py" list
```

It prints `FLAG <flag id> <category> <target> <body>` per open flag, with the body cut to 160 characters and `-` as the target of a flag that names neither a repository nor a pull request, then `COUNT <n>`.

Correct an open flag's category, rationale, or both by its ID; what it names and its status stay as they are:

```bash
{{PYTHON}} -B "${CLAUDE_SKILL_DIR}/scripts/flag_review_finding.py" edit --category --body -- "<flag id>" "<category>" "<rationale>"
```

Leave out both the option and the value for one that stays. It prints `EDITED <flag id>`.

Resolve an open flag by its ID (such as `RF-000004`) with a non-empty resolution:

```bash
{{PYTHON}} -B "${CLAUDE_SKILL_DIR}/scripts/flag_review_finding.py" resolve -- "<flag id>" "<resolution>"
```

It prints `RESOLVED <flag id>`, or `ALREADY_RESOLVED <flag id>` when the flag was resolved earlier; it keeps that earlier resolution.
