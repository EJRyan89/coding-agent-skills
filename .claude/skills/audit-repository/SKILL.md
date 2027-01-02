---
name: audit-repository
description: >-
  Run this repository's audits per release: before tagging, the release audit of the diff since the last tag and
  the twin sweep of each fix since it; after it, the rotation audit of one area read whole and the guidance audit
  of each runtime's published guidance. Writes the briefs for read-only readers, then files what they confirm.
argument-hint: "release [--since REF] | twins [--since REF] | rotation [--ask AREA | --record TAG --briefs DIR [--unread]] | guidance [--record TAG]"
disable-model-invocation: true
allowed-tools: ["Bash(python -B .claude/skills/audit-repository/scripts/audit_repository.py *)", "PowerShell(python -B .claude/skills/audit-repository/scripts/audit_repository.py *)"]
---

# Audit the repository

Each release is audited before its tag and after it, as "Before tagging" and "After tagging" in `docs/releasing.md` require. `.claude/skills/audit-repository/scripts/audit_repository.py` does every deterministic step and prints one fact per line.

## 1. Choose the audit

- **release**, before tagging: every file changed since the last release, the highest `vX.Y.Z` tag `HEAD` holds.
- **twins**, before tagging: every fix merged since the last release. Readers judge which are twins, sites that still do what the fix stopped doing, and group them by pattern.
- **rotation**, after tagging: the one area the rotation record shows read whole least recently, with the issues the next milestone carries.
- **guidance**, after tagging: the published guidance of each runtime the deployer supports, and of Python, page by page as `.claude/skills/audit-repository/references/guidance.json` lists them, against the files that state facts about that runtime.

The two after tagging hold no release: what they find feeds the next milestone.

## 2. Run the script

From a worktree on the commit being audited, `origin/main` before a tag, never the hub, since `--record` writes files the hub must keep unchanged, run the script, giving as `<mode>` the name step 1 gives the audit the user asked for:

```bash
python -B .claude/skills/audit-repository/scripts/audit_repository.py '<mode>'
```

Add `--since '<ref>'` to `release` or `twins` to start from another base. Keep these lines for the later steps:

- `MILESTONE <severity> "<title>"`, or `none` for the title, and `PROVENANCE "<sentence>"`: step 5 files with both.
- `BRIEFS "<directory>"`, then one `BRIEF <name> "<file>"` per reader, each its whole prompt.
- `UNASKED <area> <question>`: a question that area has not been asked, most often because it is newer than the area's last whole read. Name each such area to the user with its questions, and when they choose one, run `rotation --ask '<area>'`, which briefs readers to search it for those questions alone. Its findings are confirmed and filed as the rotation audit's are.
- `FIX <commit> <pull> "<title>"`: twins' fixes, oldest first, a merge train's members at their reviewed heads. `FIXES 0` means no fix merged since the base: the sweep is done, with nothing to brief.
- `MECHANISM <name> <what>`: twins' mechanisms, one of which each pattern proposes.
- `DRIFT <kind> <what>`, `QUESTION <name> <what>`, `TEMPLATE <field> <what>`, and `SECTION <name> <what>`: the kinds of drift the briefs ask the readers to look for, the questions a release or rotation brief asks of every file, the fields of a finding or a twin, and the sections of a reader's report: what a finding step 4 confirms holds, and the fields step 5 files it with.

The rest are context, with nothing to do: `HEAD <commit>`, `BASE <ref> <commit>`, `CHANGED <count>`, `AREA <area> <count>`, `RECORD "<file>"`, `READ <area> <tag> <date>` or `UNREAD <area>`, `FILES <count>`, the files of the `NEXT` area that step 6 records; `CARRIED <number> "<title>"`; `READERS <area> <count>`; `CONSTRUCT` or `HITS <commit> <count>`, and `CONSTRUCT_CUT` or `HITS_CUT <commit> <limit>`; `GUIDANCE_RECORD "<file>"`; `SUBJECT <subject> <pages> <tag>`; `LEFT "<path>"`, a file an earlier rotation audit left unread, which its own brief, named for its area with `-unread`, asks for again; and `LEFT_GONE "<path>"`, one `HEAD` no longer holds.

A `FAILED` line is the last line and names its own reason, what stopped the run. When one names a merge train and its reason is that train's message, its title or its list, the script cannot read that form: report it, since the reader must be fixed. When it names a train for any other reason, clear what it names and run the sweep again. Either way, do not tag until a sweep finishes. A run that fails while writing the briefs prints no `BRIEFS` line and leaves its directory in place: the folder holding the file its `FAILED` line names. Once you have diagnosed the failure, remove that folder as step 6 says; a failure writing the marker, `.audit-repository-briefs.json`, leaves a folder `remove-briefs` refuses, so delete it yourself.

## 3. Start one reader per brief

Start one subagent per `BRIEF` line, in batches as large as the runtime allows, of a type that cannot edit where the runtime has one. A guidance brief's must be able to fetch the pages it names, as Claude Code's `Plan` type can. Give each this prompt: `Read <file> and follow it.`

A rotation brief also has its reader report, file by file, the last line it read, through the `coverage` command. A question sweep's brief, named for its area with `-questions`, has nothing to report there: its reader answers each question under Answers, and one that leaves a question out is asked it again. Once a rotation brief's readers end, ask what is left:

```bash
python -B .claude/skills/audit-repository/scripts/audit_repository.py coverage '<directory>'
```

`COVERED <brief> <read> <count>` counts the files of a brief read whole, and each `UNCOVERED <brief> <number> "<path>" <why>` names one that is not: `short` or `past-end` of its last line, `skimmed`, `unread`, or `not-reported`. Where a reader could not run the command, run it yourself with the list its report gives under Coverage, the brief's file in place of the directory; a list too long for a command line goes in on standard input, with `-` as its only item. Start a reader on each file still named, with the brief and the files' numbers. A last line is the reader's word: the command cannot tell a file searched from one read, nor a line the reader's tool cut short, so a brief whose report shows no reading of its files is not covered by its numbers.

## 4. Confirm before filing

A reader's finding is a lead, not a verdict. Open both sides it quotes and keep it only when both say what the reader claims; otherwise drop it or list it as unconfirmed. Merge findings two readers share.

For a twin, the two sides are the fix's diff and the twin's line at `HEAD`. Drop a site a `*_ALLOWED` table sanctions beside the code, one a validation policy under `tests/validation/` already holds, a suite's case of what the fix refuses, and one a later fix already corrected. Then merge the readers' patterns: one pattern per construct, each with its twins and the one mechanism you judge would stop it, the reader's or your own, and the `docs/lessons.md` pattern it is an instance of, or none.

Then search the open issues so nothing is filed twice, giving one query per confirmed finding, such as its file's name and a distinctive word of its title:

```bash
python -B .claude/skills/audit-repository/scripts/audit_repository.py duplicates '<query>' '<query>'
```

`MATCHES <query> <count>` and one `MATCH <query> <number> "<title>"` per open issue it found, queries numbered from 1, then `MATCHES_CUT <query> <limit>` when the query found more than it lists: narrow that query and search again. Drop a finding an open issue already covers, or name the issue beside it. Show the user the confirmed list, each with its severity and milestone, and for twins the patterns with their mechanisms, and ask before filing anything.

## 5. File

- File each confirmed finding as one issue written from the template its `template` field names in `.github/ISSUE_TEMPLATE/`, keeping the template's headings and quoting both sides. A bug's `## Introduced` section holds the finding's `introduced` field, confirmed as the template's comment asks, and the field's origin label goes on the issue: `hardening` when only a crafted input or an injected fault triggers it, otherwise `regression` when the introducing change is in the release under way or the last release tagged and `latent` when it is older, and no origin label when it is unknown. Open its body with the `PROVENANCE` sentence, end its first section with a `Question: <name>.` line when a `QUESTION` found it, then file it with `gh issue create --body-file '<file>' --milestone '<title>' --label '<template label>'`, adding `--label '<origin>'` for a bug with one, where the template label is the one the template's own `labels` names, which `--body-file` does not apply, and the title is the one its severity's `MILESTONE` line names. An enhancement that names one of this repository's checks as the one that missed a confirmed defect is an auditor gap, as "Outside review" in `docs/releasing.md` files it: add `--label auditor-gap`, since a release's notes count the gaps by that label. When that line says `none`, ask the user which milestone to create or use.
- A `trust-boundary` finding, or any finding that shows a way past a trust boundary, is a vulnerability, reported as `.github/SECURITY.md` says. Before `1.0.0`, file it as a public issue from the bug template like any other finding. From `1.0.0`, report it through a private security advisory, and never in a public issue, commit message, or pull request.
- **Release audit:** "What a release takes in" in `docs/releasing.md` says which confirmed defects are fixed before the tag, which waits for their pull requests. File one that may wait onto the milestone the `MILESTONE drift` line names. The release notes' scope section names it, and each drift and polish finding, as deferred.
- **Twin sweep:** file each confirmed twin from the bug template, naming its fix's pull request and its pattern, as above; twins of one pattern may share an issue. The tag waits until none is unfiled, and a twin of severity defect is fixed or waits as a release audit defect does. File each mechanism the user adopts as an enhancement issue naming its pattern's twins; its pull request adds or extends that pattern in `docs/lessons.md`.

## 6. Record

The filed issues are the audit's record, so no milestone gets a line. After a rotation audit, record its area for the tag just released, and merge the change through a pull request whose body names the areas both audits read, as `docs/releasing.md` requires: the release audit's areas, its `BRIEF` lines from the earlier run, and the rotation area, the `NEXT` line of this one:

```bash
python -B .claude/skills/audit-repository/scripts/audit_repository.py rotation --record '<tag>' --briefs '<directory>'
```

It refuses while a file is not read whole, naming each on an `UNCOVERED` line. Have those read, or, when the user agrees to leave them, add `--unread`, which records them for the next rotation audit to read first. `RECORDED <tag> <area> <date>` confirms the entry it appended to `.claude/skills/audit-repository/references/rotation.json`.

Record a question sweep with the same command and its own directory, once its readers answered every question, which the script cannot check. `RECORDED_QUESTIONS <tag> <area> <count>` confirms it, and the area keeps its turn to be read whole.

If a write fails, the `FAILED` line says the record is unchanged and names any copy left beside it to delete; fix the cause and run the command again.

After a guidance audit, record the tag the same way, in the same kind of pull request, which also gives each moved page its new address in that audit's `guidance.json` and moves each of its changelogs' `read_through` to the latest release whose entries the readers read; `RECORDED_PAGES <tag> <count>` confirms the pages the tag was appended to:

```bash
python -B .claude/skills/audit-repository/scripts/audit_repository.py guidance --record '<tag>'
```

When each audit's findings are filed, delete the directory its `BRIEFS` line named. `REMOVED "<directory>"` confirms it:

```bash
python -B .claude/skills/audit-repository/scripts/audit_repository.py remove-briefs '<directory>'
```
