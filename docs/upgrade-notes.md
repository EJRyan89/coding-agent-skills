# Upgrade notes

What each release asks of a user who updates, one entry per change a user meets since the previous tag. The GitHub release notes open with the release's entries; [Releasing](releasing.md#versioning) defines the contracts and the levels.

An entry is written in the pull request that makes the change, under `## Upgrade note` in its body, and never in this file. The repository squash-merges with the body as the commit message, so each merged change carries its entry into `main`'s history. Before tagging, `python tools/release_notes.py <version> --write` writes the release's section here from the commits since the previous tag, newest first, and the release pull request commits it ([Before tagging](releasing.md#before-tagging)). Entries for changes merged before entries moved into pull request bodies were written here under `## Unreleased`; the script reads those from the commits that added them, so the next release's section holds them too.

A generated section starts with `Level: <level>.` just below its version heading, before the entries: the largest leading `Level:` word any entry names, in the order of the **Levels** list in [Versioning](releasing.md#versioning). With no entries it states `Level: none (no upgrade-note entries).`, not an inferred patch level. The summary does not replace an entry's explanation or user action: before stability, a minor may carry a change that would be major later, as that entry says. Published sections remain as released; the tool adds the summary only to the new section it generates.

Validation (`tests/run_validation.py`) compares the contract files in the working tree with the last tag reachable from `origin/main` and with the commit where `HEAD` meets `origin/main`, as [Versioning](releasing.md#versioning) says. It fails while an item the pull request itself changes is not named in backticks under `Contract:` in the pull request's own entry, even when an entry merged since the tag already names it, or while an item changed since the tag that the pull request leaves alone is named by no entry since that tag. In a pull request it reads the body, which CI passes it, and the commits merged into `origin/main`; a local run reads the branch's commit messages, or the body from a file passed with `--pr-body <file>`. It also fails on a section of this file that is not a version's, and on a pull request body whose entry heading an entry merged since that tag, or another entry of the body, already has. A field is a list item outside every code fence, and a fenced `- Level:` or `## ` line is an example's text, as GitHub renders it. The script keeps every entry of a pull request body, and for a heading two entries share it prints a `SHARED` line naming where each was read, so the release preparer merges them into one.

An entry is a `###` heading saying what changed, followed by these fields:

- `Level:` starts with a level word from the Versioning section: `patch`, `minor`, or `major`. Before `1.0.0`, a change that would be major is carried in a minor, and the entry says so.
- `Contract:` the contract items the entry covers, each in backticks, or `none` when the change touches no contract item. `none` is case-insensitive and may end with a period. An item a contract file holds is named as the validation failure names it. A shipped skill's arguments, status lines, and exit codes are contract items too, the skill invocation contract of [Versioning](releasing.md#versioning), though no file holds them: an entry for a change that adds, renames, or removes one, or gives one a new value, field, or meaning, names the skill and each such item, as in `` `repo-cleanup` `report` `` or `` `update-coding-agent-skills` `DEPLOY_PINNED` ``, and no check catches its absence. A repository skill under `.claude/skills/` is not deployed, so its arguments, status lines, and exit codes are no contract item, and an entry for a change to them says `Contract: none`. This is the one statement of how an entry names such a change; the other documents point here.
- `User action:` what the user must do after updating, or `none`.
- `Pull request:` the pull request as `#N`. The script adds it from the squash commit's title, so a body leaves it out.

A pull request whose change no user meets writes `None` under its `## Upgrade note`.

## v0.18.0

Level: minor.

### repo-cleanup says that a branch or worktree someone else removed is gone

- Level: patch, a fix.
- Contract: `repo-cleanup` `ALREADY_DELETED`, `repo-cleanup` `ALREADY_REMOVED`.
- User action: none. A branch, worktree, or leftover directory removed by hand between the sweep and your answer was reported as kept. Your answer now reports it as already gone, and adds no row for it to what the summary lists as preserved. A branch whose own worktree was removed is kept, and the reason now says that its worktree is gone; the next sweep asks about it again or deletes it.
- Pull request: #5013

### github-activity-report waits for another run that is writing the history

- Level: patch, a fix.
- Contract: none.
- User action: none. When another run is writing the history file, or its lock is refused for a moment, you are told to rerun once that has passed, and no longer to move the file or name another.
- Pull request: #5013

### Switching a clone to main by hand keeps an ignored file

- Level: patch, a documentation fix.
- Contract: none.
- User action: none. To switch a clone left on another branch before an update, use `git -C <clone> switch --no-overwrite-ignore main`. Without the option, git replaces an ignored file that stands where `main` holds one.
- Pull request: #5013

### audit-ai-config says where an absolute import, a moved MCP server, and a nested AGENTS.md stand

- Level: patch, a fix.
- Contract: none.
- User action: none. If the audit now warns about an absolute `@` import in your `CLAUDE.md`, it names a folder or a file that is not in the repository; name a file that is. If it now says it could not read a nested `AGENTS.md` or `AGENTS.override.md`, check that file's permissions.
- Pull request: #5012

### A review lock that is not released in time says what holds it

- Level: patch, a fix.
- Contract: none.
- User action: none. `Timed out waiting for lock` said that another review holds the lock, whatever the lock guards. It now names the work to wait for, such as `another change to the flag store`, and a lock folder left behind is to be deleted once none of that work is running.
- Pull request: #5010

### A document whose old text could not be read leaves the review incomplete

- Level: patch, a fix.
- Contract: `docs/code-review-operations-contract.md`.
- User action: none. When a pull request deletes a Word document or a PDF whose old text the review cannot read, or changes it to one whose extracted text is empty, the review names the file and is `INCOMPLETE` where it was an approval; for a PDF, installing a supported `pdftotext` is usually enough. On a pull request over GitHub's diff limit in a repository with no `checkout_path`, so is a review of any modified, renamed, or deleted Word document or PDF, a renamed one that did not change included, and of an added or a copied one whose text is empty, such as a scanned PDF. Set `checkout_path` for that repository to have their old text read.
- Pull request: #4977

### A commit made while cleanup runs keeps its branch

- Level: patch, since it corrects a loss of commits.
- Contract: `repo-cleanup` `PRESERVED`, which may now follow a branch's `DELETED` line when Git could not remove the branch's settings; `delete-local` then exits 1, where it exited 0.
- User action: none.
- Pull request: #4978

### audit-ai-config reports each .mcp.json server Claude Code skips

- Level: patch, a fix.
- Contract: none.
- User action: none. If the audit now reports a server in your `.mcp.json`, Claude Code was not loading it. Write its type as `stdio` for a command, or `http`, `sse`, or `ws` for a url, in lower case. Make `args` a list, and `env` and `headers` objects of names and values, with each value in quotes. Write `headersHelper` as one string, and `alwaysLoad` as `true` or `false` and `timeout` as a whole number above 0, both without quotes. If the audit names a field of `oauth`, give it the value the message asks for.
- Pull request: #4974

### audit-ai-config reports an AGENTS.override.md it cannot read

- Level: patch, a fix.
- Contract: none.
- User action: none. If the audit now says it could not read an `AGENTS.override.md`, or a file your `.codex/config.toml` names for Codex, check that file's permissions.
- Pull request: #4974

### A sweep or an update keeps an ignored file that stands in its way

- Level: patch, since it corrects a loss of files and changes no argument, status line, or exit code.
- Contract: none
- User action: none, unless a sweep or an update names an ignored file it would have replaced: move the file, or delete it when a build makes it again, then run it again.
- Pull request: #4973

### Cleanup leaves a checkout kept at the worktree area alone and names a worktree Git cannot read

- Level: patch, since it corrects what is offered for deletion and what is reported.
- Contract: `repo-cleanup` `remove-directory`, which also exits 1 for a directory whose area is itself a repository or a worktree, or cannot be told to be neither.
- User action: none. Run a new sweep rather than confirming a deletion an earlier version offered.
- Pull request: #4973

### A review lock or archive folder that a link leads into a skill is refused

- Level: patch, a fix.
- Contract: `docs/code-review-operations-contract.md`.
- User action: none, unless a `.locks` folder, or a folder of your review archive or its mirror, is a link into `~/.claude/skills` or `~/.agents/skills`. The command now ends with a `FAILED` line that names the link's path: remove the link, or lead it somewhere else.
- Pull request: #4972

### A finalize run again refuses another review in the recorded one's place

- Level: patch, a fix.
- Contract: none.
- User action: none. If `review-prs` prints `The archive moved since this review was recorded`, the files at the named path are not the review it archived: restore them, or move both out of the archive and run the `finalize --run` command the line gives. Where `review-document` gives that reason on an `UNREPORTED` line, restore them and run its `report` again. A batch stopped before you updated can be finished after it.
- Pull request: #4972

### audit-ai-config says when a CLAUDE.md import can never load

- Level: patch, a fix.
- Contract: none.
- User action: none. If the audit now warns that an import in your `CLAUDE.md` loads nothing, the agent never read that file: Claude Code loads no image, PDF, or other file whose name does not end as a text file's does. Remove the import, or put what the agent needs in a Markdown file. It loads nothing for a folder either, so import each file by name. If it warns about a comma or a period right after an import, put a space before the mark, since Claude Code releases differ in what they load for it.
- Pull request: #4946

### A long git error is cut in dotnet-format and repo-cleanup

- Level: patch: a line's form is unchanged, and only text past 500 characters is left out.
- Contract: none.
- User action: none.
- Pull request: #4947

### The code-review contract says what its records and locks already do

- Level: patch: the text is corrected, and no record, lock, or refusal changes.
- Contract: `docs/code-review-operations-contract.md`. `unreviewed_files` is in a record of version 2 or later and `diff_read` in one of version 4 or later. An earlier release refuses a record that holds a field added since it, whatever the record's version. The `guidance-search-stopped` line of a synthesis input has a table. On Windows, a lock not taken leaves the folders it made.
- User action: none.
- Pull request: #4943

### A listed name that holds a comma prints in double quotes

- Level: patch, a fix.
- Contract: none.
- User action: none, unless a script of yours reads a list of names from one of these messages: a name holding a comma, a semicolon, or a double quote, or beginning with "and ", is now in double quotes, with JSON's escapes.
- Pull request: #4934

### repo-cleanup deletes a leftover directory only while it holds what the sweep offered

- Level: patch, a fix.
- Contract: `repo-cleanup` `remove-directory`, which also exits 1 for a directory it cannot compare with what the sweep offered.
- User action: none. When a directory reported `ORPHAN` was replaced or changed before you confirmed, `remove-directory` now keeps it, says it no longer holds what the sweep offered, and exits 0; sweep again to be asked about what it holds now. A plan an earlier version saved cannot be compared, so its leftover directories stay with exit 1 until a new sweep. An edit in place that keeps a file's size and puts its modification time back, as some programs do on purpose, is not seen.
- Pull request: #4935

### repo-cleanup never offers a repository's own Git directory as a leftover

- Level: patch, a fix.
- Contract: `repo-cleanup` `remove-directory`, which also exits 1 for a folder that is part of the repository itself.
- User action: none. A repository kept at `REPOS_ROOT/Worktrees/<its name>` and swept by its absolute path had its own `.git`, and folders Git does not track in it, reported `ORPHAN`, and confirming one deleted it. That area is no longer searched, and an earlier plan that offers such a folder deletes nothing.
- Pull request: #4935

### A review interrupted just as it was recorded, or just as it was prepared, is no longer lost

- Level: patch, a fix.
- Contract: none.
- User action: none for a new review. If a command fails with `Review record <file> has no report <file> beside it`, an interruption of an earlier version left the archive so: follow the line, which says to restore the report from a backup, or, if the record is the newest version, to move it out of the folder and run `finalize --run` on its run folder again, or prepare the pull request again when that run is gone.
- Pull request: #4936

### A shallow checkout no longer gives a false answer about a binary's earlier deletion

- Level: patch, a fix.
- Contract: `docs/code-review-operations-contract.md`, under Formats: the Binary facts table's `deleted_earlier` and the Earlier deletion table's `detail`; and the threat model's row for a binary the review cannot read.
- User action: none, unless a repository's `checkout_path` in your code-review configuration is a shallow clone. Run `git fetch --unshallow` in it to get an exact answer; until then a review says the earlier deletion of a binary the pull request adds is unknown.
- Pull request: #4937

### A file saved at the last moment before a command replaces it is kept

- Level: patch, a fix.
- Contract: `docs/code-review-operations-contract.md`, the `update-pr-dashboard` row: an edit saved while an update runs is kept, except one made between its last read of the dashboard and the replace, and a dashboard that changes at every try to write it is refused.
- User action: none. `curate-agent-memory`'s `reindex --write`, `update-pr-dashboard`'s `override` and `repository`, and `python deploy.py configure` now compare the file again when the new one is ready and before each try to replace it, and end with the refusal they already had when it changed. `update-pr-dashboard`'s `update` makes the same comparison, writes its section into the dashboard as saved, and is refused with nothing written when the dashboard changes at every try. A save in the instant between that comparison and the replace is still lost, since an editor or a session that saves a memory takes no lock.
- Pull request: #4938

### github-activity-report keeps a finished month another run recorded meanwhile

- Level: patch, a fix.
- Contract: none.
- User action: none, unless two runs shared a `--history` file as a month ended and a past month there is still marked `is_partial`: run the report again with that user and enough `--months` to cover it, and it is counted once more.
- Pull request: #4938

### A configuration or history that changes during a command is no longer overwritten

- Level: minor: `github-activity-report --history` refuses a history on a file system with no file locks, which it took before. Before 1.0.0 a minor carries this.
- Contract: `github-activity-report` `FAILED`.
- User action: none, unless `github-activity-report --history` names a file on a file system with no file locks, as some network and synced folders are: move that history to a local disk, since the report now refuses it there. `update-pr-dashboard`'s `override` and `repository` commands and `review_config.py write` now take turns, and need a file system that supports file locks for the folder that holds the code-review configuration. `override` and `repository` end with a `FAILED` line, and `python deploy.py configure` with an error, when the file was changed while they worked; run the command again. `github-activity-report --history` keeps rows another run saves meanwhile, and needs a file system that supports file locks for the folder that holds the history.
- Pull request: #4916

### The MCP handshake and the update cut what another program says to a stated length

- Level: patch, a fix.
- Contract: none.
- User action: none. In `audit-ai-config`'s MCP handshake, a server that writes a line over 16 MiB fails with that reason. There, and in the reasons `update-coding-agent-skills` prints from git, `tar`, `deploy.py check`, Python, or its own helpers, text past 500 characters is cut and marked with `...`.
- Pull request: #4919

### The audit reports a `.github/mcp.json` server Copilot CLI never loads

- Level: patch, a fix.
- Contract: none.
- User action: if `audit-ai-config` now reports a server in `.github/mcp.json`, move it to `.mcp.json`. Copilot CLI ignores `.github/mcp.json` while a `.mcp.json` is in the same directory, so the server was never loaded there. Change a `local` server to `stdio` as you move it. A server with a `tools` allowlist must give it up, or stay in a repository with no `.mcp.json`.
- Pull request: #4906

### Comments and trailing commas are read where Copilot CLI and VS Code take them

- Level: patch, a fix.
- Contract: none.
- User action: none. `audit-ai-config` and its MCP handshake now read `.github/mcp.json`, `.vscode/mcp.json`, and `.github/copilot/settings.json` with comments and trailing commas. Expect new findings on such a file: its servers, and the hooks of the settings file, were not checked before. In `.mcp.json` a comment is still an error, since Claude Code does not document whether it accepts one.
- Pull request: #4906

### The MCP handshake says no server is declared only when none is

- Level: patch, a fix.
- Contract: `audit-ai-config` `NO_SERVERS`.
- User action: none, unless you read the handshake's lines in a script: `--server` naming an entry that is not a server, beside one that is, now ends with that entry's `CONFIG_WARNING` line and no `NO_SERVERS`. The exit code is still 0.
- Pull request: #4906

### The audit names nested instruction files instead of saying there are none

- Level: patch, a fix.
- Contract: none.
- User action: none. In a repository whose only instruction files are nested ones, `audit-ai-config` now names them and says where they apply, also beside a root `AGENTS.md` that redirects to a missing `CLAUDE.md`. For Codex it is still a warning: a session started at the root loads none of them, so add a root `AGENTS.md` if you start Codex there.
- Pull request: #4910

### A CLAUDE.md is measured as Claude Code loads it, and VS Code's sources are complete

- Level: patch, a fix.
- Contract: none.
- User action: none. `audit-ai-config` no longer counts front matter, or a `CLAUDE.md`'s block comments, toward the 200 lines Claude Code's page targets. Where VS Code is in scope, it also reads `.claude/CLAUDE.md`, `CLAUDE.local.md`, and `.claude/rules` for contradictions.
- Pull request: #4910

### The updater names a fetch that works in a clone of one branch

- Level: patch, a fix.
- Contract: none.
- User action: none. When the clone has neither `main` nor `origin/main`, `update-coding-agent-skills` now tells you to run `git fetch origin refs/heads/main:refs/heads/main`. The `git fetch origin` it named before changes nothing in a clone made with `--single-branch` of another branch, so the update stopped the same way again.
- Pull request: #4908

### curate-agent-memory keeps an index line another session saves while it rebuilds the index

- Level: patch, a fix: the refusal keeps the promise that a rebuild drops only entries for missing files and repeated links, and names the action it asks for.
- Contract: `curate-agent-memory` `reindex`.
- User action: none, unless `reindex --write` ends with `it changed after this run read it`: run it again, and it rebuilds from the index as it now stands.
- Pull request: #4914

### curate-agent-memory names no memory folder when a managed policy holds no JSON object

- Level: patch, a fix: Claude Code does not start on such a policy, and one that is not JSON was already refused.
- Contract: none.
- User action: none, unless a note says a managed settings file's or the `HKLM` policy's `top level is not an object`: have whoever manages that policy correct it.
- Pull request: #4914

### curate-agent-memory finds the memory folder beside an empty managed-settings.json

- Level: patch, a fix: Claude Code counts the empty file as `{}`.
- Contract: none.
- User action: none.
- Pull request: #4914

### curate-agent-memory finds the memory folder despite a malformed user policy on Windows

- Level: patch, a fix.
- Contract: none.
- User action: none. When the `Settings` value under `HKCU\SOFTWARE\Policies\ClaudeCode` is not text or not JSON, the skill now passes it over and says so, as Claude Code starts despite it, where it found no memory folder at all before.
- Pull request: #4904

### A review agent with a null tool list counts as one that has every tool

- Level: patch, a fix.
- Contract: none.
- User action: none, unless your configured review agent says `tools: null` or `tools: ~` and its text starts subagents. `review-prs` now refuses to run it as one reviewer: give it a specialists manifest, or list the tools it needs without `Agent` or `Task`. A reviewer profile with `model: null` now uses the configured `reviewer_model`, where it used the session's model, and `audit-skill` no longer reports a tool, model, or effort named `null`.
- Pull request: #4909

### deploy.py names the pin an uninstall removes, and check names the step that fits

- Level: patch, a fix.
- Contract: none.
- User action: none. An uninstall given `--at` at the pinned commit now says which pinned deployment it replaced. On Windows, when `python deploy.py check` cannot read Codex's sandbox mode, it gives the command to run by hand instead of settings to add. Its `python command` line names the section of the installation guide to read.
- Pull request: #4907

### A review tells its reviewers to read a file whose diff GitHub leaves out, and its report says why each file was not reviewed in full

- Level: minor: a review record gains an optional field, which an earlier release refuses. Before 1.0.0 a minor carries this.
- Contract: `docs/code-review-operations-contract.md`. A request's and a record's `coverage` gain the optional `unavailable_reasons`. A specialist's finding may be on any line of a file whose reason is `patch-left-out`.
- User action: none, unless machines on different releases share a review archive. An earlier release refuses a record that has `unavailable_reasons`, so update every machine that reads the archive. Records without the field are read as before. A pull request with such a file is still `INCOMPLETE`: read that file's change yourself.
- Pull request: #4892

### A review says when an error, not a decision, closed a condition

- Level: patch: which specialists run is unchanged, and a line is added.
- Contract: `docs/code-review-operations-contract.md`. `prepare` and `validate-reviewer` print a `NOTE` for a repository's condition script that exits 1 after a Python error.
- User action: none. If the `NOTE` names one of your scripts, fix the error; until then the specialists that condition gates do not run.
- Pull request: #4893

### A Word document's equations, symbols, and Strict Open XML text reach its reviewer

- Level: patch, a fix.
- Contract: `docs/code-review-operations-contract.md`.
- User action: none. A review of a Word document now shows each equation and symbol in its line, one drawn by a `SYMBOL` or `EQ` field included, reads a document saved as Strict Open XML, and reads a paragraph's formatting as it is now rather than as a tracked change says it was. A malformed document that holds text outside a paragraph or a table cell, a `SYMBOL` or `EQ` field whose code cannot be read whole, or a main or styles part of a kind the reader does not know, is refused, so its review ends `INCOMPLETE` with the reason.
- Pull request: #4894

### A file that cannot be saved is refused before the work, not after it

- Level: patch, a fix: each refusal comes earlier than it did.
- Contract: `docs/code-review-operations-contract.md`, `review-prs` `FAILED`, `update-pr-dashboard` `FAILED`, `github-activity-report` `FAILED`.
- User action: none, unless `review-prs` prints `FAILED <pull request> The review archive <folder> cannot take the next review` (or `The local mirror`): make that folder and its `.locks` folder writable, or name another in the configuration, then review the pull request again. When it names two versions, the archive and its mirror disagree: finalize the interrupted run it names, or reconcile the two. A `FAILED` line that names a history, a review state, or an `--output` means GitHub was never asked: make the file or its folder writable and run the command again.
- Pull request: #4901

### A binary's earlier deletion is found behind a merge, and is unknown where GitHub cannot show it

- Level: patch, a fix.
- Contract: `docs/code-review-operations-contract.md`, under Formats: the Binary facts table's `deleted_earlier` and the Earlier deletion table's `detail`.
- User action: none. For a repository reviewed without a checkout, a pull request that holds a merge commit now gives an added binary's earlier deletion as `unknown` unless GitHub lists one; configure a checkout to get an exact answer.
- Pull request: #4900

### A pull request whose review was interrupted while it was archived can be reviewed again

- Level: patch, a fix.
- Contract: none.
- User action: none. If a review failed with `Review destination already exists`, review that pull request again: the unfinished report is replaced. If a `finalize` was stopped, run it again: it no longer reports a review it had archived as failed, and it prints the lines the stopped call did not.
- Pull request: #4891

### A review reads a type's header and an analyzer's name as their own tools do

- Level: patch, a fix.
- Contract: none.
- User action: none. A review no longer takes a class with bases or a record with a constructor for a changed function, and names a generic function, or one declared after an attribute, by its own name. Its analyzer inventory lists flake8 or mypy for a `setup.cfg` or `tox.ini` only under the section that tool looks up, so a section written `[FLAKE8]` no longer counts, and lists pylint for any section starting `pylint.`. `review-insights` no longer merges two packages whose names differ by a look-alike letter.
- Pull request: #4890

### A reviewer whose declared files differ only in case is refused on every platform

- Level: minor: a reviewer that worked on Linux may be refused. Before 1.0.0 a minor carries this.
- Contract: `docs/code-review-operations-contract.md`. A reviewer's materialization refuses two declared files, or two folders on their way, that a file system ignoring case or Unicode form would merge, and names both.
- User action: if `prepare` or `validate-reviewer` says that the reviewer declares two such names, spell the folder one way in the manifest, or rename one file.
- Pull request: #4897

## v0.17.0

Level: minor.

### Four skills refuse a name a command cannot take back in double quotes

- Level: patch, a security fix: the refusals keep what the project already promises, that a repository a skill examines is read and never acts.
- Contract: none.
- User action: update before you next run `dotnet-format`, `review-document`, `dotnet-dependencies`, or `curate-agent-memory` in a repository you do not trust. Before this release, a name that repository's author chose, such as a solution named `App$(command).sln`, could reach a command line inside double quotes, where Bash and PowerShell run what `$(...)` holds. A runtime that does not ask before a command would have run it. Each of the four now refuses such a name, so after updating there is nothing more to do unless one of them refuses a file or folder because its name holds a dollar sign, a backtick, a double quote or curly double quote, or a backslash. Rename it, or, for a document, review a copy in another folder: `review-document`, asked for a document by its file name alone, now prints `UNSEARCHED` for such a folder instead of the document's path. For a temporary directory, set `TMPDIR`, or `TEMP` on Windows, to another folder. `audit-skill` and `repo-cleanup` refuse such a path of your own the same way.
- Pull request: #4848

### No message prints a token that a git URL or a git setting's name holds

- Level: patch, a fix.
- Contract: none.
- User action: none, unless `repo-cleanup` from v0.15.0 or v0.16.0 printed a git setting's name that holds a token: treat the token as exposed and rotate it. It could do so in a `MAIN_DIFFERS` line saying that its record of the previous tick could not be read. If you run this repository's `shepherd-pull-requests` skill, check its `HUB_DIFFERS` lines too, which named each git setting that changed. Such a name now shows `<credentials>` in the token's place.
- Pull request: #4604

### A review reads a .NET settings file whose whole name is its suffix

- Level: patch, a fix.
- Contract: none.
- User action: none. A review of a repository that holds a file named only `.ruleset`, `.rsp`, `.props`, or `.targets`, or a project file named the same way, now takes the rules it configures into account.
- Pull request: #4836

### repo-cleanup removes a worktree whose marked files are untouched but stored with CRLF

- Level: patch, a fix.
- Contract: none.
- User action: none. With `core.autocrlf` or `text=auto` on, an untouched file marked skip-worktree or assume-unchanged counted as an edit when git stores it with CRLF, so the worktree was kept.
- Pull request: #4847

### A flag store or review state that is a link is locked beside the file it leads to

- Level: minor: a defect fix after which a change to a linked store on a file system without file locks, such as some network disks, is refused, which the user acts on. Before 1.0.0 a minor carries this.
- Contract: `docs/code-review-operations-contract.md`.
- User action: none, unless your flag store or review state is a link. A change is now written to the file the link leads to, as "A linked history, memory index, flag store, review state, or configuration is updated where the link leads" says, and its lock is in a `.locks` folder beside that file, where it was beside the link. That folder must take new files, and a synced or dotfiles folder may want to ignore `.locks`. On a disk without file locks the change is refused and changes nothing: keep the file on a local disk.
- Pull request: #4813

### repo-cleanup checks a worktree with many deep files marked skip-worktree or assume-unchanged on Windows

- Level: patch, a fix.
- Contract: none.
- User action: none. A worktree with 100 or more such files, whose paths average over about 325 characters, was kept because git could not be started.
- Pull request: #4814

### A review no longer takes a longer file name for a binary's own

- Level: patch, a fix.
- Contract: `docs/code-review-operations-contract.md`.
- User action: none. This corrects the binary facts this release adds; no earlier release gave them.
- Pull request: #4815

### audit-skill starts when asked what a skill costs or whether its instructions match its scripts, on every model

- Level: patch, a fix.
- Contract: none.
- User action: none.
- Pull request: #4809

### A reviewer is told where an agent folder's code is held on every route

- Level: patch, a fix.
- Contract: none.
- User action: none. A review of a repository with no checkout, or on the Copilot CLI host, now tells its reviewers where to find a script kept in an agent folder, such as `.claude/`, that the pull request does not change.
- Pull request: #4806

### A file where a code-review lock's folder goes is refused at once and kept

- Level: patch, a fix.
- Contract: none.
- User action: none, unless a command prints `Cannot acquire lock <folder>: [Errno 20] not a directory`: move the file there out of the way once you know what it is, then retry. On Windows an earlier release renamed such a file to `<name>.stale.<hex>` beside the lock, where it still is.
- Pull request: #4805

### `review-prs` refuses a review state it could not write before it lists pull requests

- Level: patch, a fix.
- Contract: none.
- User action: none, unless `enumerate` refuses the state: for `a link to a file that is not there`, bring the file back, such as by mounting its disk, or remove the link; for `is read-only`, make it writable; for `is inside the skills directory`, name one elsewhere in `CODE_REVIEW_STATE`. Then retry.
- Pull request: #4805

### The code-review skills refuse a file, or a link to nothing, in the place of a folder above their stores

- Level: patch, a fix.
- Contract: none.
- User action: none. When a command names a file as not a directory, move that file away; when it names a link to a folder that is not there, bring the folder back, such as by mounting its disk, or remove the link.
- Pull request: #4787

### A problem raised again by any reviewer that raised it before counts once

- Level: minor. A request's prior findings gain a field, and the rule for who judges one changes.
- Contract: `docs/code-review-operations-contract.md`: `sources` in the Prior finding table, the `design_pass` and `shares_files` rows, "Whose prior finding it is", a specialist result's `repeats`, and a prior disposition's `rationale`.
- User action: none. On a re-review, several reviewers may judge one prior finding; the record keeps one disposition, whose rationale names each reviewer's. A prior finding and an open comment on a file renamed since go to the reviewers of the renamed file.
- Pull request: #4774

### A write to a flag store, review state, configuration, history, dashboard, or tracker record that is a link to a missing file is refused

- Level: minor: a defect fix that adds a refusal, which a user who made the link before the file it leads to acts on. Before 1.0.0 a minor carries this.
- Contract: none.
- User action: none, unless a command prints `a link to a file that is not there`: bring the file back, such as by mounting its disk, or remove the link. To start a new file behind a link, run the command without the link, move the file it wrote, and link it.
- Pull request: #4795

### review-insights says when a report's counts are missing reviews

- Level: minor, since `report` prints a new line.
- Contract: `review-insights` `RECORDS_MISSING`.
- User action: none. When the archive no longer holds reviews an earlier run of the same report analyzed, the skill now tells you how many before it asks for a decision. A script that reads the lines of `report` should accept `RECORDS_MISSING <count>` after `MARKDOWN` and any `GAP` line.
- Pull request: #4802

### audit-ai-config counts Copilot's own files among the cloud agent's instructions

- Level: patch, since a wrong finding goes away.
- Contract: `audit-ai-config` `layering`.
- User action: none.
- Pull request: #4791

### audit-ai-config reports a file in a configuration folder's place

- Level: minor, since an existing check reports a new `ERROR`.
- Contract: `audit-ai-config` `inventory` and `mcp`.
- User action: none unless an audit reports it. Then remove or rename the file, so that the folder can be there.
- Pull request: #4791

### A reviewer no longer opens another reviewer's result

- Level: patch, a fix.
- Contract: `docs/code-review-operations-contract.md`, the threat-model rows for the reviewer's own behaviour and for the texts a specialist is given: in Claude Code a reviewer is refused every other role's result, whatever is kept beside it under its name and more, the result assembled from every role's, and a search of a folder holding any of them.
- User action: none, unless a specialist's instructions tell it to search the run's `work` folder: have it search the source with the `source-search` command its prompt gives.
- Pull request: #4785

### A deletion repo-cleanup or the deployer cannot finish leaves permissions as they were

- Level: patch, a fix.
- Contract: none.
- User action: none for later runs. What a refused deletion leaves keeps its permissions, except that a file or folder in the folder being removed may gain owner write permission, and nothing a link leads to changes. If an earlier `repo-cleanup` run printed `PRESERVED` with `could not delete it`, a file or folder there, or one a link there leads to, may be write-only: run `chmod u+r` on a file, or `chmod u+rx` on a folder, to read it again.
- Pull request: #4741

### repo-cleanup asks GitHub about the repository git fetches from

- Level: patch, a defect fix.
- Contract: none.
- User action: none, unless `git config --get-regexp insteadof` shows a rewrite of a clone's origin from one GitHub repository to another. In such a clone, an earlier `repo-cleanup` may have deleted a local branch because its pull request merged in the repository the URL names as configured, though never in the one git fetches from. The branch's commits are still in that merged pull request. Branches are now judged by the pull requests of the repository git fetches from.
- Pull request: #4783

### A dry run refuses a home the deployment could not write in

- Level: minor. A dry run exits 1 where it exited 0, though only where the deployment itself would be refused.
- Contract: `deploy.py` `--dry-run`.
- User action: none. When a dry run says `Permission denied`, give your account write access to the path it names, and rerun. The lines are the deployment's: `Could not open the deployment lock`, `Could not make the deployment lock's record`, `Could not remove the stale lock`, `Backup path is not writable`, `Could not finish the deployment`, and, with an interrupted run waiting, `Recovery of run <run-id> failed at`. On Windows, a folder an access list denies is still refused only by the deployment.
- Pull request: #4734

### A specialist given only some of a pull request's texts can read each one it is given

- Level: patch, a fix.
- Contract: `docs/code-review-operations-contract.md`, the threat-model row for the pull request's title and the texts a specialist is given: such a role may read each text it is given.
- User action: none. In Claude Code, a specialist whose `inputs` hold exactly one of `description` and `comments` could not read that text before.
- Pull request: #4761

### A command the deployer or a skill reports as failed names the signal or Windows status that ended it

- Level: patch, words added to a failure message.
- Contract: none.
- User action: none. Where git, `gh`, or another program was ended rather than exiting, the message gives, for example, `git fetch failed with exit code -15 (status SIGTERM)`, where it gave the number alone. A message from `dotnet-dependencies`, `dotnet-format`, `repo-cleanup`, or a review does the same.
- Pull request: #4760

### A skill's message for a program that failed names the signal or Windows status that ended it

- Level: patch, words added to a failure message.
- Contract: none.
- User action: none. See "A command the deployer or a skill reports as failed names the signal or Windows status that ended it".
- Pull request: #4766

### review-insights keeps every recorded decision, and refuses a report whose archive is away

- Level: minor. The report gains fields under a new schema version, and `report` gains a refusal; both keep the promise that regenerating a report keeps its decisions.
- Contract: `docs/code-review-operations-contract.md`, the insights report's tables.
- User action: none. When `report` says the archive has no folder for a repository, put the archive back, or move that report's folder aside to start a new one. A decision an earlier release already dropped cannot be brought back; record it again with `decide` when a report raises its subject. Reports of earlier versions are read as before, but do not run an earlier release over a report this one wrote: it refuses the report's version.
- Pull request: #4776

### review-document reruns a reviewer that ran without its guard before it tells the user

- Level: patch, a fix.
- Contract: `docs/code-review-operations-contract.md`: "Reviewer behavior" states how `review-prs` and `review-document` rerun a reviewer, and the specialists manifest's `shares_files` and `design_pass` point at "Whose prior finding it is" in the contract. No field, value, or rule changes.
- User action: none.
- Pull request: #4763

### audit-ai-config reports a skill metadata that Codex refuses to load

- Level: minor, since an existing check reports a new `ERROR`.
- Contract: `audit-ai-config` `codex-skill`.
- User action: none unless an audit reports it. Then make the skill's `metadata` a mapping, and its `short-description` text.
- Pull request: #4777

### repo-cleanup, review-insights, and audit-skill's review input refuse a FIFO in a file's place instead of waiting on it

- Level: patch, a fix.
- Contract: none.
- User action: none.
- Pull request: #4767

### The report names the changed documents no document reviewer read

- Level: minor, a new optional record field.
- Contract: `docs/code-review-operations-contract.md`, `documents_without_reviewer` in the record's review coverage.
- User action: update every machine that reads the same archive, since an earlier release refuses a record that has this field, or either of the two others this release adds, `review.snapshot.measured_with` and `review.runtime`. `review-document owner/repo#number` reviews the documents the note names.
- Pull request: #4770

### A deployment says when Claude Code would not find it

- Level: patch. A new warning on stderr; exit codes and what is installed do not change.
- Contract: none.
- User action: none unless you set `CLAUDE_CONFIG_DIR` to a folder other than `~/.claude`. Then Claude Code finds none of the deployed skills until you link its `skills` and `agents` folders to the ones under `~/.claude`, as "Claude Code's configuration directory" in `docs/installation.md` shows.
- Pull request: #4751

### A linked history, memory index, flag store, review state, or configuration is updated where the link leads

- Level: patch. The command updates the file it reads, where it left that file stale.
- Contract: none.
- User action: none for a file that is still a link. If an earlier run replaced your link with a file, the newer content is in that file: copy it over the linked one, then make the link again.
- Pull request: #4747

### `check` says when Git is too old for `repo-cleanup`

- Level: patch. The skill already stopped on such a Git; `check` now says so before it is used.
- Contract: none.
- User action: none. If `check` says `repo-cleanup needs 2.36 or newer` beside your Git, update Git before you use that skill.
- Pull request: #4742

### The generic reviewer is given its own earlier findings in design files, and a repeat keeps its link when another reviewer reports the issue too

- Level: patch, a fix.
- Contract: `docs/code-review-operations-contract.md`: the specialists manifest's `design_pass`. On a re-review, a prior finding of the generic reviewer's own in a file the pass gives it goes to it; which other reviewers judge it too is in "A problem raised again by any reviewer that raised it before counts once". The finding's `source`: a finding that repeats another has the category of the finding it repeats. No field or value is added.
- User action: none.
- Pull request: #4740

### curate-agent-memory's report and dotnet-dependencies' list of solutions have one order on every platform

- Level: patch, a fix.
- Contract: none.
- User action: none. On Windows, where names mix case, the memories in `memory_audit.py audit`'s report and the solutions `dependency_graph.py` names when a folder holds two are now in the order macOS and Linux give, with capitals first.
- Pull request: #4718

### A pull request too large to review is refused before its reviewers start

- Level: patch. A review that could not be finished fails sooner, and no record is archived that a later re-review could not read.
- Contract: "Archive and state behavior" in `docs/code-review-operations-contract.md`, which now says up to what size a review run's files and its record are written, and that a larger one is refused where it is written.
- User action: none. For a `FAILED` line that says `more than the <limit> a later step reads`, split the pull request. When it comes from `finalize`, nothing was archived, and the reviewers' results are in the run folder it names.
- Pull request: #4732

### audit-skill reports a Ruby, Perl, or PHP script as not read

- Level: patch, a defect fix that changes no argument, line form, or exit code.
- Contract: none
- User action: none. Auditing a skill whose command runs a `.rb`, `.pl`, or `.php` script no longer reports the lines and exit codes only that script gives as `UNPRINTED` and `EXIT_MISMATCH`, or a grant that names the script as `NO_SCRIPT_ALLOWED`. A command that names a URL such as `https://<host>.sh/install` no longer prints `SCRIPT_MISSING`.
- Pull request: #4739

### A review report's Set aside note names the repeats it leaves out

- Level: patch. It adds a few words to one note in a report, and changes no argument, status line, exit code, or field.
- Contract: none.
- User action: none.
- Pull request: #4729

### A `..` after a link in a folder you name is read as the system opens it

- Level: patch. audit-ai-config's `--root` and curate-agent-memory's `--memory-dir` and `--repo` read the folder the system opens, where they read the one the text names. Only a path whose `..` follows a link, on Linux or macOS, names another folder. curate-agent-memory now prints a path you gave it with no `..` left in it.
- Contract: none.
- User action: none, unless you name such a path and meant the folder beside the link; then name it without the `..`.
- Pull request: #4716

### A crafted line in a skill no longer stalls its audit or review

- Level: patch. Every reader gives the answer it gave, without the wait, but for text nested past the limits below.
- Contract: Bash that nests an arithmetic expansion and a `${ }` in each other more than a few levels deep, or command substitutions more than a few dozen, is reported as not read. A link destination that nests more than 32 parentheses is text, as on GitHub.
- User action: none.
- Pull request: #4719

### A review no longer recommends an analyzer whose rules the repository's MSBuild settings, rule sets, or test packages may already cover

- Level: patch. It corrects which results `check` accepts, and changes no argument, status line, or exit code.
- Contract: `docs/code-review-operations-contract.md` (under Threat model, a new row for `*.ruleset` files, and the rows for MSBuild files, for `.editorconfig` and `*.globalconfig` files, and for the analyzer names and rule IDs taken from the head).
- User action: none. A reviewer whose result names such a rule as `known` is told why, and drops or corrects its analyzer suggestion in its self-check.
- Pull request: #4714

### review-insights no longer reports a retargeted pull request's reviews as inconsistent

- Level: patch. It corrects which reviews two signals compare, and changes no argument, status line, exit code, or field.
- Contract: `docs/code-review-operations-contract.md` (under Formats, the descriptions of `verdict_flips` and `reviewer_disagreements`, which now say that the reviews are of one head commit on one base branch).
- User action: none. Reports already written keep what they say; a report run again over the same dates uses the new comparison.
- Pull request: #4722

### A review reads the commit statuses and the workflows no check run shows

- Level: patch, a fix.
- Contract: `docs/code-review-operations-contract.md`: `pull_request.ci` of the request and of the record counts the head's commit statuses and its workflows whose end or wait no check run shows beside its check runs, in `state`, `total`, `read`, `failing`, `pending`, and `cancelled`; and `skills/ejryan89-code-review-core/references/review-adapter.schema.json`, the description of its `ci_dispositions`. No field or value is added.
- User action: none for an account that can read the repository's commit statuses and Actions. With a fine-grained token, allow read access to both; without it a review states the CI results as not read.
- Pull request: #4705

### A clone's owner can have git scan each push for private names

- Level: minor, a new option of a maintainer's tool, `tools/private_scan.py --push`, and a hook nothing installs.
- Contract: none.
- User action: none. An owner who keeps a private-term list can install the hook "Before a push" in `docs/releasing.md` gives.
- Pull request: #4713

### A long line in a skill, memory, or guidance file no longer stalls an audit

- Level: patch. Each reader gives the answer it gave, without the wait.
- Contract: none.
- User action: none. "A crafted line in a skill no longer stalls its audit or review" is the same fix in other readers.
- Pull request: #4702

### An XML namespace longer than 200 characters is refused

- Level: minor: a defect fix that adds a refusal, which the owner of a file that declares such a namespace acts on. Before 1.0.0 a minor carries this. `review-prs`, `review-document`, `dotnet-dependencies`, and `dotnet-format` refuse a file that declares an XML namespace longer than 200 characters, as they refuse one that declares a `DOCTYPE`. A review leaves such a Word document out as `unextractable` and is `INCOMPLETE`.
- Contract: none.
- User action: none, unless a file is refused with that reason; then shorten the namespace in the file.
- Pull request: #4690

### The private-name scan reads a file with `--file`, finds a name a line break splits, and prints no name

- Level: minor. A maintainer's tool gains an option, and the lines `docs/releasing.md` describes change: a `HIT` names the term by its line in the list and no longer prints the text, a `SCANNED` line follows `COMMIT`, and a refusal reads `FAILED not scanned: <reason>`. Exit codes are unchanged.
- Contract: none.
- User action: none. A maintainer reading a hit opens the line it names.
- Pull request: #4699

### review-document says when a document was not read in full

- Level: patch, one more sentence in the skill's answer.
- Contract: none.
- User action: none. When the reviewer left lines of a document's diff unread, the skill now says so with the findings and names the lines, as the report already does.
- Pull request: #4697

### The deployer and every skill need Python 3.14 or newer

- Level: minor. A raised tool floor, which would be major from 1.0.0: `deploy.py` and every skill's scripts refuse a Python older than 3.14.0. `deploy.py` refuses before it changes anything, so the skills already installed stay as they are.
- Contract: `MINIMUM_PYTHON` in `deployer/tools.py`.
- User action: with Python 3.14 or newer, none. Otherwise install it before you update, and make it the first `python3` on `PATH`, or the first `python` on Windows and for the Claude Code plugin, since the skills run that one. On Windows, run `winget install Python.Python.3.14`; on macOS, `brew install python`; on Linux, where a distribution's own `python3` can be older, use a version manager such as uv. "Installing the tools" in `docs/installation.md` has the details. With the plugin, install Python before you update the plugin: nothing there refuses first, and its reviewer guard then blocks the tool calls it checks until Python is new enough or the plugin is disabled.
- Pull request: #4689

### On Codex, flag-review-finding and curate-agent-memory are partial, and every skill that writes outside the workspace says so

- Level: minor, a new runtime-support capability, and declarations that now say what Codex's default sandbox refuses.
- Contract: `curate-agent-memory` `runtime_support` `codex`, `dotnet-format` `runtime_support` `codex`, `flag-review-finding` `runtime_support` `codex`, `repo-cleanup` `runtime_support` `codex`, `review-document` `runtime_support` `codex`, `review-insights` `runtime_support` `codex`, `review-prs` `runtime_support` `codex`, `update-coding-agent-skills` `runtime_support` `codex`, `update-pr-dashboard` `runtime_support` `codex`, `write-outside-workspace`, `audit-skill` `RUNTIME_NEEDS`
- User action: on Codex, approve these skills' writes when Codex asks. To run them without being asked, or through `codex exec`, allow the writes as "Writing outside the workspace" in `docs/codex-support.md` shows. On Claude Code and Copilot CLI, none.
- Pull request: #4683

### A crafted grant or `.editorconfig` line no longer stalls a review

- Level: patch. Each reader gives the answer it gave, without the wait. A review's `analyzers.json` lists a section name longer than 200 characters cut, ending in `...`.
- Contract: none.
- User action: none. "A crafted line in a skill no longer stalls its audit or review" is the same fix in other readers.
- Pull request: #4687

### The contract says when a tracker record's user_review_id is null

- Level: patch. A correction to the document: `update-pr-dashboard` writes the same record as before.
- Contract: `docs/code-review-operations-contract.md`.
- User action: none. The field is null only when neither the update's input nor the record before it named an ID for the review, so a program that reads the record may find an ID the last collection did not return.
- Pull request: #4678

### A stored time is read in one ISO 8601 form, and a flag or review with any other is refused by name

- Level: minor. A time the documents called ISO 8601 and the suite read, such as a week date, is now refused; nothing the suite writes is.
- Contract: `docs/code-review-operations-contract.md`, under Formats: the Review table's `reviewed_at` and the Flag table's `created_at` and `resolved_at` take the time form that section now states, and the Decision table's `decided_at` and the Synthesis table's `recorded_at` say their form is not checked. `review-insights`' `report --start` and `--end` take `YYYY-MM-DD` alone.
- User action: a script that passes `review-insights`' `report --start` or `--end` a date in another form, such as `20261109` or a week date, now gets a usage error, so have it pass `YYYY-MM-DD`. Otherwise none, unless a command stops with `FAILED` naming a time. For a flag, write its time in the flag store as the message shows. For a review, write the pair again with the tool that made it, or move it out of the archive. For a row of a `github-activity-report` history file, write its `captured_at` as the message shows.
- Pull request: #4679

### review-document's design reviewer is given a shorter prompt

- Level: patch, a smaller prompt for the same review.
- Contract: `docs/code-review-operations-contract.md`, whose `document_stage` row says what a stage leaves out of the design reviewer's prompt; no field changes.
- User action: none. The prompt no longer describes the pull request description, the other changed files, the review comments, the prior findings, or the analyzers, which a review of one document does not have or use. A finding from it carries no **Analyzer** line. A pull request's review is unchanged.
- Pull request: #4665

### audit-skill reads a use of tar, sort, or awk that may start another program as one that may run git

- Level: minor, a defect fix that fails closed where the readers failed open, and can add a runtime need or a refusal an audit or validation reported none for. Before 1.0.0 a minor carries this.
- Contract: `audit-skill` `RUNTIME_NEEDS`.
- User action: none. In a skill source tree, audit-skill now prints `RUNTIME_NEEDS sandbox-network git <value>` for a script that gives `tar` an option that starts a program, such as `-I` or `--use-compress-program`, gives `sort` `--compress-program`, or runs an `awk` program that calls `system()`, pipes to or from a command, or is in a file or a variable. To settle it, run the program as a command of its own, as `zstd -dc a.tar.zst | tar -xf -`.
- Pull request: #4668

### A repository that tracks a file with a colon or a backslash in its name can have its skill changes reviewed

- Level: patch, a fix.
- Contract: none.
- User action: none.
- Pull request: #4676

### Two staged names that differ only in Unicode normalization are refused as that

- Level: patch, a defect fix: the refusal blamed letter case and printed two names that look the same.
- Contract: none.
- User action: none, unless a deployment stops naming two such paths, shown with their accents escaped: rename one of them in the source, then rerun.
- Pull request: #4677

### A file whose name is in another case is found on macOS as it is on Windows

- Level: patch, a fix.
- Contract: none.
- User action: none. `curate-agent-memory`, `audit-ai-config`, `audit-skill`, and `repo-cleanup` now match a file's name against a pattern such as `*.md` as the folder holding it compares names, and `dotnet-format` reads a project's suffix in any case. `audit-skill` also reads the name of a command a skill's Bash or its shell fences run in any case, so it may report one such as `Cat x` that it passed over before; a `console` fence with no prompt, and a fence with no label or one it does not know, are still read as written. Where a folder keeps case, `curate-agent-memory` no longer takes `Notes.MD` for a memory file in an index entry or a deletion. A package's `.DLL` assembly is named on every platform, and a review record in another case than the pipeline writes is no record on Windows either.
- Pull request: #4664

### flag-review-finding edits a rationale that holds braces without asking

- Level: patch, a defect fix: what a user types to the skill does not change.
- Contract: `flag-review-finding` `edit`.
- User action: none. A command of your own that runs `flag_review_finding.py edit` now gives the options first and their values after the flag ID, in the options' order: `edit --category --body -- <flag id> <category> <rationale>`.
- Pull request: #4671

### audit-skill settles by rule what a finding is and which copy of a repeated passage stays

- Level: patch, prompt wording: an audit may count or place its findings differently on unchanged text.
- Contract: none.
- User action: none.
- Pull request: #4672

### A reviewer's source search finds the same lines under every locale

- Level: patch, a fix.
- Contract: none.
- User action: none. The search no longer depends on the locale a review runs under. A `.` in a reviewer's pattern matches one byte, so it no longer matches a character outside ASCII where the locale is a UTF-8 one, and the prompt gives the reviewer the form that does.
- Pull request: #4660

### audit-skill reports a fence whose label it does not know

- Level: minor, since `scan` prints a new cue, `unknown-fence`.
- Contract: `audit-skill` `CUE` `unknown-fence`, `audit-skill` `CUE` `shell-file-command`, `audit-skill` `IDLE_ALLOWED`, `audit-skill` `UNUSED_ALLOWED`, `audit-skill` `GRANTED_REPOSITORY_CODE`.
- User action: none. An audit now names each fence with no label, or one it does not know, suggests a label, and no longer calls a grant such a fence uses idle or unused.
- Pull request: #4640

### A review prepared before the update has to be prepared again

- Level: minor, a defect fix: a reviewer's search with an interval such as `.{0,10}` now runs. It brings a new stop no document promised, for a run prepared before the update. Before 1.0.0 a minor carries this.
- Contract: `docs/code-review-operations-contract.md` (under Formats, the snapshot record's `source` row, whose `VALUE_BREAKS` now includes the single quote, so a `checkout-lazy` snapshot also writes the paths holding one, and the threat model's row on the paths and patterns a reviewer asks for, whose commands give the value after `--` and take no single quote).
- User action: finish a review in progress before updating, or prepare it again afterwards. The updated reviewer guard denies the source commands in the prompts of a run prepared earlier, and says so. A lazy snapshot now also writes every path holding a single quote from the start, so a tree with many such files can reach the snapshot's size limit sooner.
- Pull request: #4652

### review-prs audits a skill change whose file path it could not place

- Level: minor, since the skill-audit route's input holds a new line, `REFUSED`.
- Contract: `audit-skill` `REFUSED`, `audit-skill` `OMITTED`.
- User action: none. A review of a pull request that changes a file with a path the snapshot cannot hold, such as one with a `?`, now runs the skill-audit reviewer and names the file, where it could close the route as if no skill had changed.
- Pull request: #4648

### A runtime that never asks for approval is told to ask in the conversation

- Level: patch, a fix.
- Contract: none.
- User action: none, unless a headless `codex exec` run uses `dotnet-format`: it may now report the formatter as not run, so put your approval of it in that run's prompt.
- Pull request: #4645

### An entrypoint reviewer that accounts for a check run is run again

- Level: patch, a result the review could never record is refused earlier.
- Contract: none.
- User action: none. If a repository's own entrypoint reviewer gives `ci_dispositions`, have it leave the field out.
- Pull request: #4651

### audit-ai-config and audit-skill leave out the .DS_Store Finder writes

- Level: patch, fewer output lines: `FINDING` and `FILE` lines no longer name a `.DS_Store` Finder wrote.
- Contract: `audit-ai-config` `FINDING`; `audit-skill` `FILE`, `TOTAL`, and `NO_FINDINGS_FILE`.
- User action: none.
- audit-ai-config no longer reports a `.DS_Store` that opens with Finder's header in `.github/agents` as a misnamed custom agent, so its `RESULT` is the one the folder would have without it. Any other `.DS_Store` there is still judged as an agent file.
- audit-skill's `inventory` no longer counts such a file in a `FILE data` line or the `TOTAL` lines, and its `findings` no longer prints `NO_FINDINGS_FILE` for a skill folder whose only difference from its commit is an untracked one.
- Pull request: #4486

### A script started by a Python older than the floor refuses it by name

- Level: patch, a fix: every script now refuses an interpreter below the floor with the line `deploy.py` already printed and exit 1, rather than failing with a traceback.
- Contract: none.
- User action: none.
- Pull request: #4602

### audit-skill reports an agent whose `tools` list is empty as granted none, and one whose `tools` it cannot read as unreadable

- Level: minor: `AGENT_TOOLS` gains a value and `AGENT_UNREADABLE` a reason, status lines an agent parses given a new form, though the user does nothing.
- Contract: `audit-skill` `AGENT_TOOLS`, `audit-skill` `AGENT_UNREADABLE`.
- User action: none. An agent definition whose `tools` is empty, as `[]` or `""`, now prints `AGENT_TOOLS <type> none`, since Claude Code starts such an agent without tools; it printed `all`. One whose `tools` holds text that is no tool entry, as `Read; Grep`, now prints `AGENT_UNREADABLE <path> tools <reason>` in place of a fragment as a tool.
- Pull request: #4599

### audit-skill and review-prs refuse a tool list whose grant leaves a parenthesis open or holds one in quotes that changes where it ends

- Level: minor: a defect fix that adds a refusal, which the author of a skill or agent with such a tool list acts on. Before 1.0.0 a minor carries this. Before the fix, the grants written after such a one could go unread, so a reviewer that grants `Agent` could be read as unable to start subagents.
- Contract: none.
- User action: in the grant the message names, close the open parenthesis, or take the quoted or escaped one out of the pattern, as `Bash(grep *)` for `Bash(grep "(" *)`.
- Pull request: #4599

### audit-ai-config checks Copilot CLI's repository hooks

- Level: minor, a new check that can turn a passing repository into a failing one.
- Contract: `audit-ai-config` `copilot-hook`.
- User action: fix each hook in `.github/hooks` or `.github/copilot/settings.json` that the audit now reports.
- Pull request: #4628

### audit-ai-config reports a Claude Code agent with an empty tools list as having no tools

- Level: patch, a fix.
- Contract: `audit-ai-config` `claude-agent`.
- User action: none.
- Pull request: #4628

### audit-skill reads Node's options before inline code and before a script

- Level: patch. A fix: a command the audit already meant to cue is now cued.
- Contract: `audit-skill` `CUE` `generated-code`, `audit-skill` `NO_SCRIPT_ALLOWED`.
- User action: none. An audit may name a `node` command that runs code after an option such as `--env-file`, and no longer reports a grant that names a script after one.
- Pull request: #4635

### A wide pre-push run keeps a skill's suites that reach a changed module through its other modules

- Level: patch. Contributor validation; no deployed skill or deployer behavior changes.
- Contract: none.
- User action: none. A contributor meets it before a push. For a wide change, `local_checks.py`'s `pre-push` run now also runs each suite in a changed module's own skill `scripts/` that imports it through other modules of that folder, so such a run can take a few minutes longer; a suite that reaches it only through another skill is still left to continuous integration.
- Pull request: #4636

### Two reviewers' findings on one defect are recorded as one when their titles name it alike, with both accounts

- Level: patch, a fix of how a review counts findings; no field, line, or exit status is added or removed.
- Contract: `docs/code-review-operations-contract.md`, under Formats: the record Finding table's `source` and `body`, and which finding's anchor, `cited`, and evidence a merged finding keeps.
- User action: none. In a review-insights report, findings whose headlines are in a script other than Latin are grouped by their own words, where all of one repository and category fell into one group.
- Pull request: #4616

### A dry run that meets a running or interrupted deployment no longer advises removing its backup

- Level: patch, a fix.
- Contract: none.
- User action: none. What to do when a dry run stops is in "A dry run refuses when a deployment ran while it read the home". A deployment whose previous copy of an item was removed while it ran now reports `no backup kept` for that item instead of `previous copy backed up`.
- Pull request: #4627

### A SQL routine or PowerShell function named with letters outside ASCII is read by its whole name

- Level: patch, a fix of what a pattern takes; no field, line, or exit status is added or removed.
- Contract: none.
- User action: none. A remote or a pull request URL whose host spells `github.com` with a look-alike letter is no longer read as GitHub's.
- Pull request: #4630

### The synthesis input's Guidance line table no longer doubles a word

- Level: patch, a wording fix of one format row; the field and its values are unchanged.
- Contract: `docs/code-review-operations-contract.md` (under Formats, the Guidance line table's `repositories` row, `synthesis-input:guidance`, which read "the sorted guidance files of its own its repository-scoped reviewers were built from" and now reads "the sorted guidance files of the repository's own that its repository-scoped reviewers were built from, leaving out the profiles the suite ships"; the files it names are unchanged).
- User action: none.
- Pull request: #4613

### A repository entrypoint reviewer is given the analyzer inventory, and its coverage is checked against it

- Level: minor, a new prompt input, a refusal of results a repository entrypoint reviewer could write before, and an unfinished entrypoint review that must be prepared again. Before 1.0.0 a minor carries this.
- Contract: the analyzer coverage `tool` row, the `.editorconfig` trust row, and a new trust row for the analyzer names and rule IDs a pull request's files give, in `docs/code-review-operations-contract.md`. The reason on a `RETRY` line for a finding's analyzer coverage, a specialist's included, no longer names the repository's analyzers or a configured rule, and the reason for any refusal of a repository entrypoint reviewer's result names a finding by its index, never by its `candidate_key` or path.
- User action: none beyond the step in "A review prepared before the update has to be prepared again": `check` and `finalize` end such a review by a repository entrypoint reviewer with `FAILED <run directory> <step> could not read the run's analyzer listing: <reason>; prepare the review again`.
- Pull request: #4499

### A review audits a skill whose change adds only prose

- Level: patch, a fix.
- Contract: none.
- User action: none. In a repository whose reviewers include `suite:skill-audit`, a pull request that adds only prose to a skill now starts that reviewer, which costs one more reviewer and may add findings.
- Pull request: #4475

### dotnet-format asks before it starts dotnet

- Level: minor. A deployed skill's prompts and one script's command line change; nothing is removed that a user's own configuration names.
- Contract: `dotnet-format` `allowed-tools`, `dotnet-format` `csharp_layout.py`, `dotnet-format` `msbuild_packages.py`, `dotnet-format` `PACKAGE`.
- User action: a script of your own that runs `csharp_layout.py config --solution <solution>` now fails, so drop `--solution` from it, and run `msbuild_packages.py package --repo-root <root> --solution <solution> --file-list <list>` for the `PACKAGE` line `config` printed. In Claude Code, approve the package check and each formatter run when the skill asks, or decline them in a repository you do not trust; the layout check still runs.
- Pull request: #4609

### audit-skill counts a skill's regression suites apart from its helpers

- Level: minor, since `inventory` prints a new line, `TOTAL test`.
- Contract: `audit-skill` `inventory`, `audit-skill` `TOTAL`, `audit-skill` `FILE`.
- User action: none. An audit now prints a `TOTAL test` line, and no `FILE` line for a regression suite unless a command of the skill names it.
- Pull request: #4606

### A console session's command is read through at most 100 unprompted lines

- Level: minor: a defect fix that adds a refusal, which the author of a skill with a longer console example acts on. Before 1.0.0 a minor carries this.
- Contract: none.
- User action: in a skill source of your own, shorten a console session's example whose command takes more than 100 lines with no prompt before them, or finish the command within 100 lines. The deployer refuses one that runs on longer, and audit-skill does not read past the bound.
- Pull request: #4611

### dotnet-format checks type-changed and copied files

- Level: patch, a fix.
- Contract: none.
- User action: none. A `.cs` file the branch turned from a link into a file, or copied while git is set to find copies, is now listed as a `FILE` and checked like any other changed file.
- Pull request: #4610

### A skill-audit review names every core module that measured, and says which of the snapshot's copies differ

- Level: minor, a new optional record field, a new report row, and more named hashes.
- Contract: `record.review.snapshot.measured_with`; `record.review.adapter.source_hashes`, which names each core module the skill-audit condition imports; the skill-audit trust row of `docs/code-review-operations-contract.md`.
- User action: none beyond the step in "The report names the changed documents no document reviewer read".
- Pull request: #4614

### audit-skill reads a grant's script as run only by an interpreter

- Level: patch, a fix.
- Contract: `audit-skill` `NO_SCRIPT_ALLOWED`, `audit-skill` `UNGRANTED`, `audit-skill` `REPOSITORY_CODE`.
- User action: none. Rerun an audit: a grant such as `cp "<script>" *` is now reported, a `python -u` grant no longer is, and a code span that only copies or reads a script is no longer checked as a command.
- Pull request: #4614

### Listing a checkout's changes never takes its index lock

- Level: patch, a fix.
- Contract: none.
- User action: none. dotnet-format's changed-file listing, change-skill's gates, implement-change's type checks and pre-push diff, the runtime canary's `--changed-since`, and validation's `--changed` read the working tree without refreshing its index, so a commit there at the same moment no longer fails with `Unable to create '.../index.lock': File exists` because of them. A file touched but unchanged is still no change. When dotnet-format cannot list the changed C# files, its FAILED line now reads `listing the C# files changed in the working tree failed: <reason>`.
- Pull request: #4597

### audit-ai-config reports an mcp_tool hook on Codex's SessionEnd

- Level: minor, a new `ERROR` finding a repository's configuration can now get, which asks the user to act once.
- Contract: `audit-ai-config` `FINDING`.
- User action: a new `codex-hook` `ERROR` reads "Hook on 'SessionEnd': Codex does not support an mcp_tool hook on this event". Codex's hooks page says `SessionEnd` doesn't support MCP tool hooks. Change such a hook to a `command` hook, or remove it.
- Pull request: #4597

### A deletion leftover with no record is kept and named, not deleted

- Level: patch, a fix of what the deployer deletes; no configuration or command changes.
- Contract: none.
- User action: if a `WARNING` names a leftover at `.<name>.deploying-del` or `.<name>.deploying-del.<token>`, move out of it anything you want to keep, then delete the path it names. A warning that a file "changed or was added after the deployer last looked at the copy" names that file. Move it elsewhere if you want it, then delete what the warning names. Finish an interrupted recovery with the release that started it before downgrading, since an earlier deployer refuses a journal holding the new `delete` line.
- Pull request: #4592

### audit-skill holds a script whose program only running names to network access

- Level: patch, a fix to a reader's fail-open reading.
- Contract: none.
- User action: none. An audit of a skill whose scripts run `"$@"`, `"$git" push`, `eval "$(...)"`, or `bash -c "$script"`, or a dashed git program such as `git-fetch`, may now name a `sandbox-network` need, and a runtime-support overclaim where the skill states network-free support.
- Pull request: #4515

### audit-skill reads overriding agents, indented code, runtime briefs, and delegations as their runtimes do

- Level: patch, a fix.
- Contract: `audit-skill` `RUNTIME_PROMPT`, `audit-skill` `UNGUARDED_SUBAGENT`, `audit-skill` `AGENT`, `audit-skill` `CUE`, `audit-skill` `RUNTIME_PROMPT_SAMPLE`, `audit-skill` `findings`, `audit-skill` `report`.
- User action: none. Rerun an audit to drop the false findings; a findings run that writes no file now also removes the one an earlier run left beside the same report.
- Pull request: #4515

### audit-ai-config inventories Copilot CLI's other project files

- Level: minor, new output lines: `FINDING` lines for the new files and skills, and a result that can change for a repository holding them.
- Contract: `audit-ai-config` `FINDING`
- User action: none.
- The inventory names Copilot CLI's repository hook files, its settings, language servers, and extensions, and a project `.copilot` folder's skills and MCP servers, and these files show the Copilot CLI surface outside the generator scheme, so a repository configured only through them is no longer `SCOPE not-applicable`.
- Skills in `.copilot/skills` are checked by Copilot's skill rules.
- A committed personal settings file, `.claude/settings.local.json` or `.github/copilot/settings.local.json`, is inventoried as `CLAUDE.local.md` is, and shows no surface on its own.
- Pull request: #4515

### A frontmatter line ending with a carriage return alone is refused

- Level: minor: a defect fix that adds a refusal, which the author of a skill or agent file with such a line end acts on; Codex already failed to load that file. Before 1.0.0 a minor carries this.
- Contract: `frontmatter.split`, which now takes the `DocumentLines` that the new `frontmatter.document_lines(text)` returns; a frontmatter file's text, which a script reads as written with the new `frontmatter.document_text(path)`; and the frontmatter of a SKILL.md or agent file, each of whose lines must end with LF or CRLF.
- User action: a skill author whose deployment, validation, or audit stops with `frontmatter line <n> ends with a carriage return alone, which Codex does not read as a line break; end the line with LF or CRLF` saves the file with LF or CRLF line ends. A script that called `frontmatter.split` with lines it split itself passes `frontmatter.document_lines(text)` instead, and one that read the file with `Path.read_text` reads it with `frontmatter.document_text(path)`.
- Pull request: #4515

### A review record names the runtime that started its reviewers, and its report says when no guard attested the dispatch

- Level: minor, a new optional record field and a new report row and note.
- Contract: `record.review.runtime`; `record.review.dispatch`, whose report row now says when it is not attested; `docs/code-review-operations-contract.md`'s record table names both.
- User action: none beyond the step in "The report names the changed documents no document reviewer read".
- Pull request: #4515

### review-insights refuses a decision the flag lock would leave half done and a synthesis whose staged run changed, and flag-review-finding refuses flag text double quotes do not keep

- Level: minor: commands refuse inputs they accepted. Before 1.0.0 a minor carries this.
- Contract: `review-insights` `decide` and `review-insights` `decide-custom`, refused before anything is written when the flag store's lock cannot be taken; `review-insights` `synthesize`, refused when the synthesis run's prompt or input copy changed after `report` staged them or the run records no hashes of them; `flag-review-finding` `add`, `flag-review-finding` `edit`, and `flag-review-finding` `resolve`, which refuse those characters in a category, rationale, or resolution.
- User action: a synthesis still pending from before this update is refused when recorded; run `review-insights report` for its range again to stage a new one. Anyone, person or script, who passes `flag-review-finding` `add`, `edit`, or `resolve` a category, rationale, or resolution holding a dollar sign, a backtick, a backslash, a straight or curly double quote, a control character such as a tab or a line break, or the line separator U+2028 or U+2029, all of which those commands accepted before, must rephrase it without them, as `5 dollars` for `$5`.
- Pull request: #4515

### A binary's reference search and deletion history match its name as itself

- Level: patch, a fix of two facts a reviewer is given; no field is added or removed.
- Contract: `docs/code-review-operations-contract.md`, under Formats: the Binary facts table's `references`; and the threat model's row for a binary the review cannot read.
- User action: none. This corrects the binary facts this release adds; no earlier release gave them.
- Pull request: #4515

### A name in another case matches on macOS as on Windows

- Level: patch, a fix that changes no contract.
- Contract: none.
- User action: none. See "A file whose name is in another case is found on macOS as it is on Windows".
- Pull request: #4510

### curate-agent-memory counts local settings git tracks under another case as the repository's, as Claude Code does

- Level: patch, a fix.
- Contract: none.
- User action: none. Where git tracks `.claude/settings.local.json` under another case, such as `.claude/SETTINGS.LOCAL.JSON`, and `permissions.blockReadsOutsideWorkingDirectories` is on, the skill no longer takes a memory folder that file chooses, which Claude Code does not load either.
- Pull request: #4478

### The analyzer coverage check reads a configured rule ID as the compiler lowers it and a tool's name as NuGet compares it

- Level: patch, a fix of what the coverage check refuses for crafted spellings; no field is added or removed.
- Contract: `docs/code-review-operations-contract.md`, under Formats: the Analyzer coverage table's `tool`; and the threat model's row for an `.editorconfig` or `*.globalconfig` file.
- User action: none.
- Pull request: #4508

### audit-ai-config reads every way a Codex rules file makes a rule, and only policy's own key in openai.yaml

- Level: minor, new output lines: two new `FINDING` `ERROR` messages for rules the audit does not read, and a `WARNING` that can now appear for a user-only skill's openai.yaml.
- Contract: `audit-ai-config` `FINDING`
- User action: none. A rules file that makes a rule through another name or passes a field positionally can call `prefix_rule` directly with keyword fields to be read. An openai.yaml can set `allow_implicit_invocation: false` directly under `policy`.
- Pull request: #4508

### repo-cleanup quotes summary items and refuses names a double-quoted argument does not keep, and review-insights refuses such a note

- Level: minor: a skill's printed lines and the inputs a command accepts change meaning. Before 1.0.0 a minor carries this.
- Contract: `repo-cleanup` `SUMMARY`, whose rows quote an item holding a comma and a space or a double quote and whose dirty-worktree and diverged details separate their parts with a semicolon; `repo-cleanup` `PRESERVED`, given for a branch or path that holds a dollar sign, a backtick, a straight or curly double quote, or a backslash in place of its offer; `repo-cleanup` `ERROR`, given for a repository whose path holds one; `review-insights` `decide` and `review-insights` `decide-custom`, whose `--note` refuses those characters, tabs, and line breaks.
- User action: for repo-cleanup, none: a branch or folder that is no longer offered is kept; rename it to have it offered again. For review-insights, a decision's `--note` holding a dollar sign, a backtick, a backslash, a straight or curly double quote, a tab, or a line break is now refused, and nothing is decided: rephrase the note without them, such as `5 dollars` for `$5`, and decide again.
- Pull request: #4507

### audit-skill refuses a link at an examined source's source.json, deploy-meta/ files, plugin manifest, or trigger scenarios

- Level: patch, since it fixes a read that went outside the examined tree and adds no argument.
- Contract: `audit-skill` `PLUGINS_UNREADABLE`, `audit-skill` `DECLARED_UNREADABLE`, `audit-skill` `TRIGGER_SCENARIO_UNREADABLE`, `audit-skill` `UNREADABLE`.
- User action: none. A source tree that keeps one of those files as a link now gets the refusal with its reason, or no plugin name for a manifest; make it a regular file to have the audit read it.
- Pull request: #4507

### audit-ai-config names a matcher on a Codex hook event that has no matcher support

- Level: minor, new output lines: new `FINDING` messages.
- Contract: `audit-ai-config` `FINDING`.
- User action: none.
- `codex-hook` `WARNING`: "Hook event '<event>' has no matcher support, so Codex ignores the matcher '<matcher>' and runs the group's hooks on every <event>", on `UserPromptSubmit`, `Stop`, and `Interrupt`.
- `codex-hook` `WARNING`: "Hook event '<event>' has no matcher support, and Codex's hooks page does not say what Codex does with the matcher '<matcher>', so whether the group's hooks run on every <event> or never is unknown", on `PreModelRequest` and `PostModelRequest`.
- Pull request: #4507

### The update refuses a tag named like main in any case, and WSL refuses any clone path that is not POSIX-absolute

- Level: minor: a status line's meaning changes, and the update refuses inputs it used to accept. Before 1.0.0 a minor carries this.
- Contract: `update-coding-agent-skills` `TAG_SHADOWS_BRANCH`, which now names tags in any case, and may follow a fetch that brought one; `update-coding-agent-skills` `FAILED`, given for a clone path under WSL that is not POSIX-absolute and for a clone whose tags `remote_refs.py` cannot list.
- User action: none unless the update stops. If it reports a tag such as `MAIN` or `Origin/Main`, delete it (`git tag -d <tag>` in the clone, or on origin) and run the update again. Under WSL, run the update with Git Bash on a Windows clone, as before.
- Pull request: #4507

### Release notes keep the nesting an upgrade note's pull request body gives it

- Level: patch, a change to a repository tool that no shipped skill or deployer contract holds.
- Contract: none.
- User action: none. `tools/release_notes.py` reads each merged pull request's body through `gh` when it prints or writes a release's section, or lists the entries `--check` finds missing, so `--write` needs `gh` signed in, as `--counts` does. It lays an entry out as the body does when the body's entry has the squash commit's words, whitespace aside. Each entry it leaves as the commit wrote it gets an `AS_COMMITTED "<heading>": <where>; <reason>; restore by hand any nesting its lists lost` line on stderr: check that entry's lists against its pull request.
- Pull request: #4507

### A token in a Markdown fence under a label the deployer does not know, or under none, stops the deployment

- Level: minor, a refusal the documents did not promise: "Template values" in `docs/adding-a-skill.md` gave a fence with any other label the value unchanged.
- Contract: the deployer's template substitution, under "Template values" in `docs/adding-a-skill.md`: a token in a fence whose label the deployer reads as no language, no data format, and not as text (`text`, `txt`, `plaintext`, `markdown`, or `md`), or in a fence with no label, is refused with `the deployer does not know its fence's label, so it cannot tell whether the fence is run` and the step `Label the fence bash, powershell, or python if it holds commands, or text if it does not.`
- User action: none for this source's skills, which hold no such fence. A source of your own, or a fork, whose skill holds one stops at the refusal before anything is written: label the fence as the step says, then deploy again.
- Pull request: #4507

### A binary's deletion history on the GitHub route reads a rename as a deletion and a list GitHub may have cut as unknown

- Level: patch, a fix that brings the GitHub route's answer to the checkout route's; no field is added or removed.
- Contract: `docs/code-review-operations-contract.md`, under Formats: the Binary facts table's `deleted_earlier` and the Earlier deletion table's `detail`.
- User action: none. This corrects the binary facts this release adds; no earlier release gave them.
- Pull request: #4500

### On macOS and Linux the development environment comes first on PATH

- Level: patch, a defect fix in a contributor-facing tool with no contract change.
- Contract: none.
- User action: none unless you develop in a clone. Then, on macOS and Linux, before starting Claude Code, Codex, or Copilot CLI in a clone, run `source ~/.venvs/coding-agent-skills/bin/activate`, or put the hub's `.venv/bin` first on `PATH`, as "Development environment" in `.github/CONTRIBUTING.md` says. The implement-change skill's `local_checks.py` refuses an interpreter without pytest, ruff, or mypy, naming it.
- Pull request: #4468

### On Windows the lock files stay

- Level: patch, a fix that changes no contract.
- Contract: none.
- User action: none. On Windows, `~/.claude/deployer/.deploy.lock` and a code-review lock's `<name>.held` file stay as empty files after a release, and an empty `.locks` folder may stay after a lock that was not taken; leave them, since the next run takes them as they are.
- Pull request: #4456

### audit-ai-config finds the repository holding the working directory

- Level: minor, since it adds a `FAILED` reason and a `--json` key and widens `--root`'s default, and removes none.
- Contract: `audit-ai-config` `FAILED <folder> is in no Git repository (no .git in it or a folder above it)`, the `audit-ai-config` `--root` default, now the repository holding the working directory where it was the working directory itself, and the `audit-ai-config` `--json` key `root`.
- User action: none. A run started in a folder below a repository's top now audits that repository where it failed with `is not a Git repository (no .git found)`; pass `--root` to audit another.
- Pull request: #4456

### Sidecars macOS writes are no change

- Level: patch, a fix that changes no contract.
- Contract: none.
- User action: none. On a FAT, exFAT, or SMB volume, the AppleDouble `._<name>` sidecars macOS writes beside each file no longer count as untracked changes in repo-cleanup's dirty check, audit-skill's changed files, or dotnet-format's targets.
- Pull request: #4456

### Refusals quote a listed name that holds a comma, and an interrupted review-document build names the folders it left

- Level: patch: printed lines gain quotes around a name that would otherwise read as two, and a FAILED line gains the folders a build left, with no change for a name without those characters or a build that left nothing.
- Contract: `review-document` `FAILED`, `audit-skill` `FAILED` and `STOP`, `dotnet-format` `STOP`, `dotnet-dependencies` `FAILED`, `review-insights` `PROBLEM`.
- User action: none.
- Pull request: #4456

### The canaries' checkout refusals end with the step that clears them

- Level: patch, a fix to a refusal's wording that changes what the line says, not what is refused, and no exit code.
- Contract: none.
- User action: none. The `FAILED` refusal line of `tools/skill_evals.py`, `tools/runtime_canary.py`, and `tools/plugin_canary.py`, repository tools, keeps its prefix and ends each `<why>` with `; <step>`, for example `its HEAD is detached at a commit no branch of origin holds; if the commit is your own, finish what git has under way there, such as a rebase, then run git switch -c <branch> to put it on a branch of your own, or push it to a branch of origin`.
- Pull request: #4416

### implement-change reads code blocks, fork branches, and path case as their programs do

- Level: patch, defect fixes in a repository skill.
- Contract: none
- User action: none. A contributor who pushes to a fork without `-u` can now run `pull_request.py open`. One who gives a path in another case than git's gets a `FAILED` line naming the tracked spelling.
- Pull request: #4416

### update-coding-agent-skills names a Python that cannot start and refuses WSL's bash for a Windows clone

- Level: patch, defect fixes that change the reasons on `FAILED` lines: each new stop ends a run that already failed, before anything is merged or deployed, and names its own remedy.
- Contract: `update-coding-agent-skills` `FAILED`.
- User action: none. Where the Python the skill runs cannot start, the update stops with `FAILED <python> cannot start: it exited <code>: <what it printed>`, where it used to print `(text not shown: flat_output.py exited <code>)`; install Python or put that command on `PATH`. Where WSL's `bash` runs the update on a Windows clone, as PowerShell's `bash` can under Codex or Copilot CLI, it stops with `FAILED WSL's bash updates only a clone named by an absolute POSIX path, and <path> is not one; for a Windows clone, run update.sh with Git Bash`. Started by an absolute bash path with no bash on `PATH`, the update now runs, where it exited 127. The first update from v0.16.0 still needs bash on `PATH`.
- Pull request: #4416

### Runtime support names git-bash, which a bare bash grant needs

- Level: patch: update-coding-agent-skills stays partial on Codex and Copilot CLI and its declaration now names a need it already had; a new capability a declaration may name.
- Contract: `git-bash`, `update-coding-agent-skills` `runtime_support` `codex`, `update-coding-agent-skills` `runtime_support` `copilot-cli`.
- User action: none for this repository's skills. In a skill source of your own, a skill that grants `Bash(bash ...)` or `PowerShell(bash ...)` and declares Codex or Copilot CLI `full` now draws an audit-skill finding; declare it partial there with `git-bash` among its needs.
- Pull request: #4416

### update-coding-agent-skills' commit lists show control and format characters as escapes

- Level: patch: the change shipped with the entry "update-coding-agent-skills shows control and format characters in git's text as escapes", which did not name these lines; this entry names them.
- Contract: `update-coding-agent-skills` `UPDATED`, `update-coding-agent-skills` `MAJOR_UPDATE`, `update-coding-agent-skills` `NOT_IN_RELEASE`.
- User action: none. v0.16.0 already does this; this entry names the lines its own left out.
- Pull request: #4416

### A dry run refuses when a deployment ran while it read the home

- Level: patch, since a new refusal names a race the dry run used to preview wrongly, and nothing a run writes changes.
- Contract: none.
- User action: none. A `--dry-run` that a deployment runs beside may now stop with `A deployment ran while this dry run read the home` and print no plan: rerun the dry run once no deployment is running. A run or `configure` that meets `configure`'s replace of the configuration on Windows now waits for it, rather than stopping with `No config found` or `Could not read the configuration`.
- Pull request: #4416

### update-pr-dashboard refuses a dashboard that is not a file and fails a comparison GitHub answers malformed

- Level: minor: commands refuse inputs they accepted. Before 1.0.0 a minor carries this.
- Contract: `update-pr-dashboard` `update`, which refuses a dashboard that is not a regular file and fails a pull request whose comparison GitHub answers with a field of the wrong kind; `update-pr-dashboard` `collect`, which fails a repository whose ancestry comparison GitHub answers so.
- User action: none.
- Pull request: #4416

### repo-cleanup refuses a repository whose origin has more than one URL

- Level: minor: a command refuses an input it accepted. Before 1.0.0 a minor carries this.
- Contract: `repo-cleanup` `ERROR`, given for a repository whose origin has more than one URL.
- User action: none for a checkout with one origin URL. For one with more, keep the URL origin should name with `git config --replace-all remote.origin.url <url>`, then sweep again. If the refusal stays, the other URL is set in your global git configuration or in a file it includes; remove it there.
- Pull request: #4416

### macOS's pdftotext hint names Homebrew's Poppler

- Level: patch, a fix that changes no contract.
- Contract: none.
- User action: none. On macOS, `python deploy.py check` and a PDF review that refuses an older `pdftotext` now say to run `brew install poppler`, where they named the Xpdf tools.
- Pull request: #4416

### change-skill's gates owe the audit-rule copies, the reader output records, and review-repository's samples

- Level: patch, a defect fix in a repository skill.
- Contract: none
- User action: none. A contributor whose change touches audit-skill's rule files, a recorded reader, or review-repository now sees the regeneration it owes from `change_skill.py gates`, and runs it before the pull request.
- Pull request: #4399

### Pull requests have a second required check, `Pull request title and body`

- Level: patch. Contributor CI: no deployed skill, deployer behavior, command, or schema changes.
- Contract: none.
- User action: none. A contributor whose title or body fails the check fixes it by editing the pull request; the edit reruns that check alone. After changing a pull request's base, push or close and reopen it. A local run of the legs' selection on a pull request can pass `--no-pr-checks`, as CI's legs do.
- Pull request: #4385

### A reviewer is given the changes to functions other files call, to check for a missing feature gate, and every reviewer is told to read the whole function before reporting a control-flow defect

- Level: minor: new prompt text and a new request field, both additive.
- Contract: `docs/code-review-operations-contract.md`: `request.shared_path_leads`, `request.shared_path_leads.leads[]`, and `request.shared_path_leads.leads[].caller_locations[]`.
- User action: none.
- Pull request: #4385

### The deployer leaves out the .DS_Store Finder writes

- Level: patch, a defect fix with no contract change.
- Contract: none.
- User action: none. A checkout whose folders hold the `.DS_Store` macOS Finder writes now deploys, without shipping the file, and a deployed skill whose folder Finder wrote one into is no longer skipped as modified. A skill an earlier deployment shipped with one is updated as usual; its previous copy, holding the file, is kept under `.backups/<run-id>/` with a warning, as for any file the deployer's comparison leaves out. One whose shipped file Finder has rewritten since is still skipped as modified; `--force-item <name>` replaces it and keeps a backup.
- Pull request: #4361

### A review's snapshot leaves out Copilot CLI's project configuration and Claude Code's .mcp.json

- Level: patch. A code review reads less of a pull request's agent configuration as source, as the contract already said it would; no command, argument, or status line changes.
- Contract: none
- User action: none. A review now leaves out, as `agent-instruction` exclusions that reviewers judge from the diff, every file under a `.copilot` folder at any depth, every file under a `.github/copilot` or `.github/extensions` folder, each `mcp.json` or `lsp.json` file directly in a `.github` folder, each `.json` file directly in a `.github/hooks` folder, and each file named `.mcp.json`, in any case. A code file under `.copilot`, by the suffixes a review reads in `.claude` and the other agent folders, is read at its held path in `source-snapshot-text` instead, as theirs are. A hook script in `.github/hooks`, and a `.json` file in a folder below it, are still reviewed as source.
- Pull request: #4361

### audit-ai-config step 2 reads only the files the engine lists

- Level: minor, since it adds output lines step 2 acts on and a `--json` key, and removes none.
- Contract: `audit-ai-config` `REVIEW`, `audit-ai-config` `UNREVIEWED`, and the `audit-ai-config` `--json` key `review`.
- User action: none; update to pick up the new lines. A tool that reads the relay keeps working, since every existing line is unchanged.
- Pull request: #4361

### deploy.py check reports the version of the Python command the skills run, on every platform

- Level: minor, a new `check` line on macOS and Linux and a new state of an existing one.
- Contract: `deployer/tools.py` (a floor on the skills' Python command, `SKILL_PYTHON`, the deployer's `MINIMUM_PYTHON`, which is unchanged), `deploy.py check` (the `python command` line)
- User action: none. If `check` lists `python3 command` (or `python command` on Windows) under `OUTDATED`, the first one on your `PATH`, which every skill's scripts run, is older than the deployer's floor even though the deployer itself may run under a newer Python; install a newer Python or put one first on `PATH`.
- Pull request: #4360

### A reviewer check set aside is told to stop by its own self-check, which a retry's prompt gives with its attempt

- Level: minor: a fix that changes the self-check a retry's prompt gives and adds a `validate-result` option, and that stops an unfinished review prepared before updating, which must be prepared again. Before 1.0.0 a minor carries this.
- Contract: `docs/code-review-operations-contract.md`, whose reviewer row holds the self-check to the attempt the reviewer claimed and whose threat model adds "A reviewer set aside"; `review-prs` `validate-result` and `review-document` `validate-result`, which take `--attempt N` and print `INVALID check set this role aside and handed it to a fresh reviewer; stop, and write nothing more` for an attempt the run has moved past.
- User action: none beyond the step in "A review prepared before the update has to be prepared again": such a run's retry prompts give a self-check the updated guard denies.
- Pull request: #4360

### An uninstall given --at no longer leaves the deployment pinned

- Level: patch, a defect fix with no contract change.
- Contract: none.
- User action: none for a new uninstall. An installation already left pinned by an earlier `deploy.py --uninstall --at <ref>`, which `deploy.py check` shows as `pinned with --at <ref>` with no skills deployed, is freed by running `deploy.py --uninstall` once more, or by deploying with `--unpin`.
- Pull request: #4341

### curate-agent-memory finds the memory folder as Claude Code does

- Level: patch, a fix of which folder the skill resolves.
- Contract: none.
- User action: none. Confirm the folder `resolve` prints, as before. In a worktree, or under managed settings, it may now name a different folder than before: the one Claude Code uses.
- Pull request: #4341

### The development dependencies move to ruff 0.17.7, mypy 2.5.0, and hypothesis 6.177.1

- Level: patch, a development-dependency move with no contract change.
- Contract: none.
- User action: contributors reinstall the development dependencies as "Development environment" in `.github/CONTRIBUTING.md` says, which on macOS and Linux is into a virtual environment; validation stops on a ruff or mypy below its floor and names it. Users who only deploy need nothing. The release pins ruff 0.17.8.
- Pull request: #4341

### --migrate-from refuses a source ID longer than 128 characters

- Level: patch, a defect fix with no contract change.
- Contract: none.
- User action: none. `deploy.py --migrate-from <id>` now refuses an ID longer than a source ID may be with `ERROR: Invalid migration source ID: <id>`, as it refuses a malformed one; no source or manifest can hold such an ID, so no migration that could succeed is refused.
- Pull request: #4341

### A reviewer claim whose read log cannot be made is denied at the claim, tracked or not

- Level: patch, a refusal moves earlier and names its cause.
- Contract: none.
- User action: none. A review whose run folder refuses the read log's create now shows the reviewer's denial naming why, where `check` refused the role as `UNGUARDED` and named the hook settings.
- Pull request: #4339

### Code review refuses to run in a Pi session

- Level: patch, a fix: a refusal of a session that was never supported.
- Contract: `review-prs` `FAILED`, `review-document` `FAILED`, `review-insights` `FAILED`, `--host`.
- User action: none for Claude Code, Codex and Copilot CLI. Run reviews from one of them, started from a terminal outside Pi. To keep Pi from loading the deployed adapters, add `"!~/.agents/skills/**"` to the `skills` list of Pi's settings, as Deploying in `docs/installation.md` says.
- Pull request: #4339

### A JSON file or review file that is not a regular file is refused as not a file, and a snapshot link with one fault

- Level: patch, a fix: a command that hung on a FIFO now fails, and two refusals are worded anew.
- Contract: none.
- User action: none.
  - A folder or other special file in the place of a JSON file a skill reads is refused as `... not a file: '<path>'` where the operating system's `Is a directory` was given before, for example `FAILED Cannot read valid JSON from <path>: [Errno 21] not a file: '<path>'`.
  - A symbolic link, junction, or other reparse point in a review run's source snapshot is refused as `Source snapshot contains a reparse point: <path>`, where a link to a folder gave `Source snapshot contains a reparse-point directory: <path>` and a link to a file `Source snapshot contains a non-regular file: <path>`.
- Pull request: #4339

### A binary the review cannot read reaches its reviewer with the facts prepare can prove about it, and a finding may name it at line 1

- Level: minor: new prompt text, a new request field, a new configuration key, and a new anchor for a finding, all additive.
- Contract: `docs/code-review-operations-contract.md`: `config.repositories.<repository>.binary_reference_globs`, `request.coverage.binary_facts`, `request.coverage.binary_facts.<path>`, and the `line` of a specialist finding, which may be `1` for a binary of `request.coverage.binary_facts`; `review-prs` `review_post.py review`, which refuses a finding on a binary file with a `FAILED` line naming the remedy.
- User action: none. Post a finding on a binary by hand as a comment on the file. A repository whose build or release files are of a kind the shipped list does not name can add globs for them under `binary_reference_globs`.
- Pull request: #4339

### verify refuses a runtime listing whose output passes 16 MiB

- Level: minor. A new refusal of `deploy.py verify`, which no documentation promised before.
- Contract: `deploy.py verify`, which prints `Cannot list its skills: its output passed 16777216 characters, far more than any skill listing, so it was stopped`, or the catalog probe's `Listed its skills, but cannot read which ones it offers the model (codex debug prompt-input): ...` with that reason, for a runtime that writes past the bound, where it used to keep the output until `no answer within <seconds> seconds`. A failed listing's stderr reason ends with `[output cut: <n> bytes past the first 16777216 not kept]` when the runtime wrote more than that to stderr.
- User action: none.
- Pull request: #4257

### audit-ai-config no longer counts a rule kept only in a block comment of CLAUDE.md

- Level: patch, a defect fix that brings an existing check to what Claude Code loads.
- Contract: none.
- User action: none, unless the audit now warns that a behavioral rule is missing. Then move the rule out of the HTML comment, since Claude Code strips a block-level comment before it loads the file.
- Pull request: #4255

### The hub guard is removed; the hub-state check names hub writes afterwards

- Level: minor, a removal that would be major after 1.0.0: `repo-cleanup`'s `MAIN_DIFFERS` no longer names a hub guard turned off.
- Contract: `repo-cleanup` `MAIN_DIFFERS`.
- User action: in a clone that set `coding-agent-skills.hubGuard` to true, run `git config --unset coding-agent-skills.hubGuard` before pulling the update, since nothing reads it any longer. A Claude Code session keeps the hooks it started with, and the old hook runs `tools/hub_guard.py`, which the update deletes, with `onFailure: block` whenever that setting is true, so a session started before the update refuses every Edit, Write, NotebookEdit, Bash, PowerShell, and Monitor call once the update is pulled and cannot repair itself. If you pulled first, unset it from a terminal outside those sessions; the old hook reads it on every call, so the refusals stop at once. Either way, end or restart every Claude Code session in the clone after pulling, so each loads the settings without the hook. A clone that never set it needs nothing. The first shepherd tick after updating replaces the earlier hub-state record and names nothing; an unset made after it shows once, on the next tick, as a configuration change. The shepherd tick's `HUB_DIFFERS` likewise no longer names a hub guard turned off. Until the deployed skills are updated, `repo-cleanup` from the previous release prints a `MAIN_DIFFERS` line in a clone where the updated shepherd has ticked: "its record of the previous tick, <path>, could not be read: record must be an object with fields guarded, opted_in, found an object without them". Nothing is wrong with the clone or the record. Update the deployed skills, and the line is gone; deleting the record helps only until the next tick.
- Pull request: #4328

### A review lock that is not taken leaves no lock folder behind

- Level: patch, a fix: a refused flag, archive, or state lock no longer leaves an empty `.locks` or lock folder.
- Contract: none.
- User action: none.
- Pull request: #4328

### The mutation gate measures each leg's reach once, in jobs of its own

- Level: patch, a change to the repository's own continuous integration.
- Contract: none.
- User action: none unless you contribute. Then, `unrun` cannot read the artifacts of a run made before this change, since that run's selection has no reach deal. Run the `Mutation` workflow again (`gh pr ready <number> --undo`, then `gh pr ready <number>`), then download that run's artifacts as before. `gh run download <run> --pattern 'mutation-*'` now also brings the deal, which `unrun` reads.
- Pull request: #4328

### curate-agent-memory finds a rule already in a README or contributing guide in .github/

- Level: patch. The audit reads two more files; no argument, status line, or exit code changes.
- Contract: none.
- User action: none. An audit may report more memories as already covered, in a repository that keeps either file in `.github/`.
- Pull request: #4252

### The mutation gate runs once a pull request is ready, not on every push

- Level: patch, a change to the repository's own continuous integration.
- Contract: none.
- User action: a contributor opens a pull request as a draft (`gh pr create --draft`) and marks it ready (`gh pr ready <number>`) once the change is final, which runs the `Mutation gate` once. To run it again after a push that changes a module it mutates, use `gh pr ready <number> --undo`, then `gh pr ready <number>`. A pull request opened ready gets the gate when it opens.
- Pull request: #4322

### audit-ai-config names hook and Codex config settings that have no effect

- Level: minor, new output lines: new `FINDING` messages.
- Contract: `audit-ai-config` `FINDING`.
- User action: none.
  - `claude-hook` `ERROR`: "Hook on '<event>': Claude Code evaluates 'if' only on PreToolUse, PostToolUse, PostToolUseFailure, PermissionRequest, PermissionDenied, and PreSkillShellCommand, and does not run a hook that sets it on another event".
  - `claude-hook` `WARNING`: "Hook event '<event>' has no matcher support, so Claude Code ignores the matcher '<matcher>' and runs the group's hooks on every <event>".
  - `claude-hook` `WARNING`: "Hook on '<event>' runs in the background (async|asyncRewake), so it cannot block or control the operation; a guard must run synchronously", now for Claude Code too.
  - `claude-hook` `WARNING`: "Hook on '<event>': onFailure has no effect on <event> hooks, so a failure of this hook blocks nothing", and "... on a command hook that runs in the background (<field>), ...".
  - `claude-hook` `WARNING`: "Hook on 'SessionStart': Claude Code skips an mcp_tool hook when the session starts, continues, or resumes, ...; use a command hook for what the session needs at launch".
  - A Codex `mcp_tool` hook with `async` on `PreToolUse`, `PermissionRequest`, `UserPromptSubmit`, or `Stop` no longer draws `codex-hook` `WARNING` "Hook on '<event>' runs in the background (async), so it cannot block or control the operation; a guard must run synchronously", since Codex runs only a `command` hook in the background.
  - A Claude Code `Interrupt` hook no longer draws `claude-hook` `ERROR` "Hook event 'Interrupt' is not one Claude Code knows, so its hooks never run".
  - `codex-config` `WARNING`: "<key> is set in the project's .codex/config.toml, where Codex ignores it; Codex reads it only from the user-level ~/.codex/config.toml".
- Pull request: #4249

### check and verify report a tool or runtime whose version probe cannot start, or whose version cannot be read, as UNUSABLE

- Level: minor. New output lines from `deploy.py check` and `deploy.py verify`, and `verify` fails a runtime whose version it cannot read, where it used to list that runtime's skills.
- Contract: `deploy.py check`, which reports a tool whose version probe the system cannot start as `UNUSABLE` with `version probe could not start it: <reason>`, and prints its whole report, where it used to stop with only the error. It also reports a ShellCheck, PowerShell, or Git from a checkout whose version probe refuses as `UNUSABLE` (Git used to be `FOUND`), and a Codex sandbox probe that cannot start as `UNUSABLE`. `deploy.py verify` prints `UNUSABLE: <runtime> <path>: <refusal>. Put right what it names, then rerun.` for a Codex CLI or Copilot CLI whose `--version` fails, prints no version, or cannot start, does not list its skills, and exits 1. `update-coding-agent-skills`: such a tool no longer ends the update with `FAILED`.
- User action: none. If `check` or `verify` now reports a tool `UNUSABLE`, put right what its line names.
- Pull request: #4247

## v0.16.0

Level: minor.

### The documented skill-audit route includes a skill's deploy metadata

- Level: patch, a fix.
- Contract: none.
- User action: a repository that added the skill-audit specialist from the "Skill folders" snippet in `docs/code-review-operations.md` adds `"(?i)(^|/)deploy-meta/[^/]+\\.json$"` to its `include`, so a change to a skill's metadata alone is audited.
- Pull request: #4224

### review_post drafts the findings of a pull request over GitHub's diff limit

- Level: patch, a fix.
- Contract: none.
- User action: none.
- Pull request: #4225

### The review lock never replaces a lock folder when it moves one back

- Level: patch, a fix of the review lock.
- Contract: none.
- User action: none. On a macOS or Linux file system without a no-replace rename, a stale-lock reclaim that must move a lock back now stops with the warning it gives for a failed move-back; delete the folder it names once no review is running.
- Pull request: #4219

### review-insights refuses a curly double quote in a synthesized title or a script target, and shows one in a category or analyzer name as `?`

- Level: patch, a fix.
- Contract: none.
- User action: none.
- Pull request: #4222

### The dashboard and review-insights count a flag only against the review whose archived record it names by hash

- Level: minor: a defect fix after which a flag added before `flag-review-finding` stored its review's hash no longer counts on the dashboard or in review-insights until the user adds it again, a loss the user acts on. Before 1.0.0 a minor carries this.
- Contract: `docs/code-review-operations-contract.md`, under Formats: the Recommendation table's `linked_flags`, the Reviewer count table's `flagged_findings`, and the Group line table's `flagged` count a flag only when it names its review by the hash of that review's archived record (`review_sha256`), and the Flag line table's `finding` names its finding only then, otherwise null.
- User action: a flag added before `flag-review-finding` stored the hash no longer counts; add it again with `flag-review-finding add` to have it counted, and regenerate a review-insights report written before this change.
- Pull request: #4223

### A git or GitHub CLI start that fails for want of a temporary file or a working folder is named as itself, not as a missing program

- Level: patch, a defect fix that changes the reason a failure gives, and no argument, status line, or exit code.
- Contract: none.
- User action: none. With no writable temporary directory, as in a read-only sandbox, a skill that runs git or the GitHub CLI fails with `Git could not be started:` or `GitHub CLI could not be started:` and the error that says no temporary directory is usable, where it said to install Git or the GitHub CLI. A working folder that does not exist is named the same way.
- Pull request: #4218

### update-coding-agent-skills shows control and format characters in git's text as escapes

- Level: minor: the `FAILED`, `DIRTY`, `CHECKOUT_FAILED`, `NOT_FAST_FORWARD`, `UNLISTED`, `PINNED`, and `DEPLOY_PINNED` lines show another program's text in a new form and gain a withheld-text form, status lines an agent parses given a new form, and the update gains a stop for a missing `flat_output.py` that names its remedy.
- Contract: `update-coding-agent-skills` `FAILED`, `update-coding-agent-skills` `DIRTY`, `update-coding-agent-skills` `CHECKOUT_FAILED`, `update-coding-agent-skills` `NOT_FAST_FORWARD`, `update-coding-agent-skills` `UNLISTED`, `update-coding-agent-skills` `PINNED`, `update-coding-agent-skills` `DEPLOY_PINNED`.
- User action: none. In what the update prints from git or `deploy.py check`, each control character, such as ESC, shows as a space, and each Unicode format or other invisible character, such as a right-to-left override, as its escape, such as `\u202e`, as on every other line a skill prints. These are a `FAILED` reason, the lines below `DIRTY`, `CHECKOUT_FAILED` and `NOT_FAST_FORWARD`, a listed commit's subject, the branch a `still on main:` line names, and a pin's ref. A `FAILED` reason now folds each run of whitespace to one space. If ejryan89-skill-core's `flat_output.py` cannot run, the text reads `(text not shown: flat_output.py exited <code>)` in its place, and the lines below a status are one `(lines not shown: flat_output.py exited <code>)` line; SKILL.md tells the agent to say the text was withheld. An installation without `flat_output.py` beside the skill stops with `FAILED no ejryan89-skill-core flat_output.py deployed beside update.sh: <path>`; redeploy to restore it.
- Pull request: #4217

### repo-cleanup's MAIN_DIFFERS line quotes a path that a comma, semicolon, quote, or leading "and " would blur

- Level: minor: the `MAIN_DIFFERS` line gains a quoted form for such a path, a status line an agent parses given a new form, as #3815 gave `REMOVED` and `PRESERVED` earlier in this release, though the user does nothing.
- Contract: `repo-cleanup` `MAIN_DIFFERS`.
- User action: none. Expect a `MAIN_DIFFERS` line naming an uncommitted or untracked path that holds a comma, a semicolon, or a double quote, or begins with `and `, to show that path in double quotes, as JSON writes a string, as `REMOVED` and `PRESERVED` already do. Every other path prints as before.
- Pull request: #4215

### The reviewer guard keeps source commands whose run or script path holds a smart single quote

- Level: patch, a fix of what a review reads.
- Contract: none.
- User action: none.
- Pull request: #4221

### A lazy snapshot writes a path holding a typographic single quote up front

- Level: patch, a fix of what a review reads.
- Contract: `docs/code-review-operations-contract.md` (under Formats, the snapshot record's `source` row, which said a `checkout-lazy` snapshot writes the paths holding a `$` and now says it writes those holding a `$` or a character of the reviewer guard's `VALUE_BREAKS`; the field's values are unchanged).
- User action: none.
- Pull request: #4210

### The hub guard refuses git subtree push to the hub and git send-email given any word

- Level: patch, a fix that fails closed where the guard failed open, in a repository tool no skill ships.
- Contract: none.
- User action: none. In a clone that opts in with `coding-agent-skills.hubGuard`, a session's `git subtree push` to the hub, or to a repository the guard cannot place such as a URL, is refused, as `git push` is. So is `git subtree` given a word the text does not settle, and `git send-email` given any word. Run those from a terminal.
- Pull request: #4212

### audit-ai-config reports a frontmatter line of a Unicode blank alone

- Level: patch, a defect fix: the audit reads such a line as YAML reads it, with the finding it already reports for a line YAML cannot read.
- Contract: none.
- User action: none. A repository whose Copilot skill or agent frontmatter holds a line of U+00A0, U+3000, or another non-YAML blank alone now gets a `copilot-config` ERROR naming that line; delete the line or make it empty.
- Pull request: #4203

### A re-review that closes every open finding lists them as addressed

- Level: patch, a fix that makes a re-review report keep the promise "Report" in `docs/code-review-operations.md` already made: that a re-review lists each entry it closed, with the version that closed it and why.
- Contract: none.
- User action: none. A re-review that closes every finding still open now follows its `No open findings.` line with the **Addressed since v<n>** section naming each closed entry, as a re-review that leaves some open already did. An initial review still writes `No findings.` alone.
- Pull request: #4130


### audit-skill names every Token footprint finding in one run, each MUST FIX with its evidence

- Level: patch, since the audit's judgment changes and the user does nothing.
- Contract: none.
- User action: none. An audit-skill run, and review-prs' skill-audit specialist on a change's added lines, now name every restatement and never-acted-on text in one run. Each MUST FIX names the line that already says the same thing, or what enforces a guarantee no step reads, and one that cannot name it is a SUGGESTION. Fold in every MUST FIX of one run, and the next run should find no new one in text it already read.
- Pull request: #4119

### audit-skill reads a PowerShell script a terminating error may end as exiting 1

- Level: patch, since the inventory stops reporting a false mismatch, and the user does nothing.
- Contract: `audit-skill` `EXIT_MISMATCH`.
- User action: none. A SKILL.md that states exit code 1 for a PowerShell script that sets `$ErrorActionPreference` to Stop, gives a command `-ErrorAction Stop`, or throws no longer gets `EXIT_MISMATCH` for it, since pwsh exits 1 when a terminating error ends a script.
- Pull request: #4117

### review-repository audits the skills a pull request changes under `skills/`

- Level: patch: a repository skill's new reviewer route and its condition; the change to the deployed audit-skill review input is the next entry's.
- Contract: none.
- User action: on each machine whose code-review configuration names `review-repository`, deploy `review-prs` and `audit-skill` from this release before reviewing a pull request based on it. The manifest is read at each pull request's base, and a deployed `review-prs` without the `suite:skill-audit` condition and `audit-skill` refuses it, so that machine's reviews of this repository fail until then.
- Pull request: #4118

### review-prs' skill-audit route opens on a withheld trigger scenario only when the frontmatter changes

- Level: patch: one fewer case starts the skill-audit reviewer, with nothing it could have anchored a finding on; no line or exit status changes.
- Contract: none.
- User action: none.
- Pull request: #4118

### A review's verdict counts the findings no review could verify until a review closes them

- Level: minor, a verdict that requested nothing now requests changes where an unverified finding would, the `RECORDED` line gains a field, and records are written at a version an earlier release refuses. Before 1.0.0 a minor carries this.
- Contract: `docs/code-review-operations-contract.md`, `review-prs` `RECORDED`, `review-document` `RECORDED`.
- User action: for each open pull request whose latest review record, written before this update, is `APPROVED` and holds unverified entries, which the dashboard's Findings cell shows as `unverified` beside an approval after `update-pr-dashboard` runs, run `review-prs` with `--re-review <owner/repo#number> --scope full --force`, since that record keeps the verdict it was written with and an unchanged head is reviewed again only with `--force`. An `INCOMPLETE` record that holds unverified entries at or above the policy bar would also request changes now; it approved nothing, so reviewing it again is optional. Read the `RECORDED` line's new `unverified=<n>` field, which sits between `open` and `flagged`, as findings the verdict still counts. Every machine that reads the review archive updates together: v0.15.0, which writes version 2 records, refuses the version 5 records this release writes.
- Pull request: #4116

### The hub guard refuses an option it does not read, and a redirection to a pattern, while a hub is in view

- Level: patch, a fix to the guard's refusals in an opted-in clone; no shipped skill or deployer contract changes.
- Contract: none.
- User action: none; in a clone with `coding-agent-skills.hubGuard` on, name a redirection's file in full, and leave Bash's options at their defaults in the commands a session runs.
- Pull request: #4113

### A lazy review snapshot writes every path holding a `$` up front

- Level: minor, since a lazy snapshot gains a refusal the contract promised against: files a pull request leaves unchanged once never failed it by their size, and a tree whose files holding a `$` take the written bytes past the size limit now fails it.
- Contract: `docs/code-review-operations-contract.md`: its "Paths a reviewer asks for on a lazy snapshot" row (`prepare` writes every path holding a `$` besides the changed files, the analyzer settings, and declared `reads`) and its size-limit row, and the `checkout-lazy` value of the run record's snapshot `source` field; `ejryan89-code-review-core` `SNAPSHOT`, the line `validate-reviewer` prints.
- User action: none, unless a repository's files holding a `$` take its lazy snapshot past the size limit, as the last sentence here says. On the checkout route, a file whose path holds a `$`, such as a Remix or TanStack Router route `app/routes/posts.$slug.tsx`, is written into the snapshot when `prepare` runs, rather than fetched with a command Claude Code asks about. validate-reviewer's `SNAPSHOT` line counts such a file under `files=` and a binary one under `excluded=binary:`, not under `fetchable=`. A tree whose `$` files take a lazy snapshot past the 256 MiB size limit is now refused, as it would be written whole; such a repository can leave the largest of those files out with `snapshot_exclude`, which `validate-reviewer`'s `SNAPSHOT` line shows the effect of. Every other repository has nothing to do.
- Pull request: #4115

### The hub guard refuses a command it could not read where it may run git or write a file

- Level: patch, a fix to the guard's refusals in an opted-in clone; no shipped skill or deployer contract changes.
- Contract: none.
- User action: none; in a clone with `coding-agent-skills.hubGuard` on, write commands in plain Bash, and install pwsh 7 where the PowerShell tool runs git.
- Pull request: #4107

### A re-review's reviewer weighs only the flags that name its archived review

- Level: minor: a defect fix after which no flag from an earlier release reaches a re-review's reviewer until the user adds it again, a loss the user acts on. Before 1.0.0 a minor carries this.
- Contract: `docs/code-review-operations-contract.md`.
- User action: no flag in a store written before this release names a review by its record, since flags store the hash of the review they name (`review_sha256`) only from #3785 in this release, so after updating none of them reaches a re-review's reviewer, as none sets anything aside. Add again with `flag-review-finding add` each such flag a reviewer should still weigh, which names the review by its record, and resolve the old one.
- Pull request: #4108

### A failed command's reason is one bounded line

- Level: patch, the wording of `FAILED`, `RETRY`, `UNLISTED`, and `REPOSITORY_FAILED` reasons.
- Contract: none.
- User action: none. A review whose condition script, git command, gh call, or Copilot CLI version check fails names the reason on one line, cut past 500 characters with `...` marking the cut. A condition script keeps the end of the first 64 KiB of what it printed, which its runner keeps; git, gh, and Copilot CLI keep the start, and a gh failure keeps whole the note after it that says a change's outcome is unknown or how many retries a read gave up after.
- Pull request: #4108

### A refusal of a reviewer's result no longer quotes a key the reviewer wrote

- Level: patch, a defect fix with no contract change.
- Contract: none.
- User action: none. A reviewer's result or findings file, review-insights' synthesis result, or the run's request, materialization record, or source snapshot metadata whose JSON repeats a key is refused as "the JSON repeats a key in one object", without the key. One that holds a field its format does not list is refused counting the fields ("found an unknown field", "found 2 unknown fields"; a specialist's "result has 2 fields its output contract does not list") rather than naming them. The configuration and the other files the maintainer writes still name both. A Copilot CLI result that is not valid JSON also names its staging file, and `review_post` names a findings file that is not valid JSON by its path. A renamed or copied file whose earlier path a reviewer prompt cannot carry is now an unavailable source, as one whose new path is refused already was.
- Pull request: #4104

### A folded block scalar in frontmatter keeps its lines' trailing spaces and tabs

- Level: patch, a defect fix: the frontmatter reader now reads a `>` value as YAML does.
- Contract: none.
- User action: none. A skill or agent whose folded `description` or other `>` value ends a line in spaces or tabs, or starts with an empty line, now deploys with them kept, as YAML reads it.
- Pull request: #4105

### Helper refusals name their cause

- Level: patch, defect fixes in what a failure line names.
- Contract: `update-coding-agent-skills` `FAILED`.
- User action: none. Three helper lines change:
  - `release_tags.py --naming`, which update-coding-agent-skills runs, prints `FAILED git rev-parse: <reason>` where git's `rev-parse` failed, such as for a pinned commit the clone lacks, in place of `FAILED git for-each-ref: <reason>`.
  - `private_folder.py temporary-directory <path>` prints `FAILED the temporary directory <path> is not a folder` for a file. On Linux and macOS, update-coding-agent-skills run where `TMPDIR` names a file now stops with `FAILED cannot make update.sh's temporary files: the temporary directory <path> is not a folder`, before `mktemp` fails on it later; set `TMPDIR` to a folder. On Windows the helper now also refuses a folder that does not exist, as it already did elsewhere. No user path meets that there: `update.sh` does not run the helper under Git Bash, and every Python caller passes the default temporary directory, which exists.
  - A `source.json` whose ID exceeds 128 characters is refused as `names a source ID that exceeds 128 characters`, as the deployer refuses it.
- Pull request: #4105

### The hub guard judges push's destination and git's dashed programs

- Level: patch, a fix to the guard's refusals in an opted-in clone; no shipped skill or deployer contract changes.
- Contract: none.
- User action: none; in a clone with `coding-agent-skills.hubGuard` on, push to a remote by its name, as `git push -u origin <branch>`, rather than to a URL written in the command.
- Pull request: #4106

### review-prs audits the skills a pull request changes, when a reviewer manifest asks for it

- Level: minor: a new optional manifest condition and suite profile, with nothing removed or renamed. A manifest that already sets `shares_files` also meets a change in how a re-review routes: its sharing specialist, when it runs, now gives the disposition of each prior finding in its own category, which the file's owner gave before, so a repeat of it keeps its link.
- Contract: `docs/code-review-operations-contract.md`, `deploy-meta/review-prs.json`.
- User action: none, for the routing change either. Deploying `review-prs` now deploys `audit-skill` with it as a skill dependency, which needs nothing `review-prs` does not already need; the skill-audit specialist runs that deployed copy, never the pull request's. To audit skill folders in your repository's reviews, add the `skill-audit` specialist and its `suite:skill-audit` condition to your specialists manifest, as "Skill folders" in `docs/code-review-operations.md` shows.
- Pull request: #4101

### A folder move reserves its destination on macOS and Linux file systems without the no-replace rename

- Level: patch, a defect fix in how the deployer moves a folder on a file system or C library without the no-replace rename.
- Contract: none.
- User action: none, unless a run stopped while it moved a folder on macOS or Linux and its recovery stops on a `WARNING` naming two paths, one an empty folder: remove only the path that is an empty folder, never the copy beside it, and rerun, as "When recovery fails" in `docs/recovery.md` says. After a committed run, an empty folder the `WARNING` `An empty folder was left at <path>` names, beside its item or under `.backups/<run-id>/`, holds nothing and may be removed.
- Pull request: #4093


### The deployer waits out another process holding an item open on Windows before it moves or deletes it

- Level: patch, a defect fix in how the deployer moves and deletes an item another process holds open.
- Contract: none.
- User action: none. On Windows, a deployment, a rollback, or recovery whose move or deletion meets a runtime or script holding a skill's file open now waits briefly and tries again, where it failed at once and rolled back or stopped; a refusal that lasts past the waits is reported as before, about a third of a second later.
- Pull request: #4092


### The hub guard reads globs and brace expansions whole and refuses send-pack into a hub

- Level: patch, a fix to the guard's refusals in an opted-in clone; no shipped skill or deployer contract changes.
- Contract: none.
- User action: none; in a clone with `coding-agent-skills.hubGuard` on, write a git call's words, a redirection's target, and a `send-pack` repository as literal paths outside the hub.
- Pull request: #4091

### curate-agent-memory reads MEMORY.md while another session replaces it

- Level: patch, a defect fix that changes no argument, status line, or exit code.
- Contract: none.
- User action: none. On Windows, a `reindex --write` that meets another session's replace of `MEMORY.md` no longer rebuilds it from scratch, losing its order and headings, and `audit`, `reindex`, and `delete` no longer refuse the memory directory for a moment.
- Pull request: #4099

### audit-skill's inventory can be held to a review's source snapshot

- Level: minor, new output lines, printed only when a review's input holds the inventory to a snapshot, as audit-skill's review input does for review-prs' skill-audit specialist (#4098, #4101, later in this release).
- Contract: `audit-skill` `OUTSIDE_UNREAD`, `audit-skill` `SCRIPT_UNREAD`, `audit-skill` `WITHHELD`; `WITHHELD` names the path in the snapshot it refuses.
- User action: none.
- Pull request: #4089

### audit-skill's `tools` no longer fails on an unreadable file whose settings it never reads

- Level: patch, a command that failed on a file whose content it never used now measures the skill; `inventory`, which sizes every file, still fails on it.
- Contract: none.
- User action: none.
- Pull request: #4089

### audit-skill reports an exit whose code another command gives as unread, not as a mismatch

- Level: minor, since `UNREAD_EXIT` gains a value form, `<started with errexit: <file> line <n>>`, and the inventory reports as unread exits it settled, a new output form the Levels list gives the minor level, though the user does nothing.
- Contract: `audit-skill` `EXIT_MISMATCH`, `audit-skill` `EXIT_UNREAD`, `audit-skill` `UNREAD_EXIT`.
- User action: none. A stated exit code that comes from argparse's `parser.exit`, `os.exec*`, `set -e`, a bare `exit`, an `exec`, or a Bash script's last command now prints `EXIT_UNREAD` rather than `EXIT_MISMATCH`, so `EXIT_MISMATCH` becomes rarer. The `UNREAD_EXIT` lines after it name each such exit, such as `UNREAD_EXIT <script> 1 <started with errexit: SKILL.md line 7>`, for a hand read. That read decides the finding: the code stands only when the exit is in a script the stated line's command runs and can give that code.
- Pull request: #4085

### A move refuses a destination another program makes in its window, on macOS and Linux

- Level: patch, a defect fix in how the deployer renames, and the path a refused move names on Windows.
- Contract: none.
- User action: none. On a file system or C library without the no-replace rename (exFAT or FAT on macOS; NFS, SMB, WSL's drvfs or FUSE on Linux; glibc before 2.28), a file move keeps the check before the rename, and a folder move first makes an empty folder at its destination and renames onto it (#4093, later in this release), so a folder another program makes there is refused and both are kept. A run stopped between the two leaves that empty folder, which recovery stops on, or warns of after a commit; remove it as "When recovery fails" in `docs/recovery.md` says.
- Pull request: #4079

### A lock file that is not a regular file is refused by its kind and kept

- Level: patch, a defect fix in the deployment, review and prune locks.
- Contract: none.
- User action: none. A FIFO, a socket, or a link to a device at a review lock's `.held` file is refused as `Cannot open lock <path>: [Errno 22] it is not a regular file, so its lock is not tried` and kept. It was refused as `Cannot lock <path>: Operation not supported`, whose step sent the folder to a local disk, and deleted. One put at the deployment's lock file after its look is refused as `Could not open the deployment lock: <path>: it is not a regular file, so its lock is not tried` and kept.
- Pull request: #4079

### The dry run refuses an interrupted run its recovery would refuse, with recovery's own warnings

- Level: minor. The refusal of a run recovery would refuse keeps a promise `docs/recovery.md` already made, that `cannot be recovered automatically` means the next deployment would stop too, and names its step. But a dry run that cannot judge a step now exits 1 with a line that names no step. Before 1.0.0 a minor carries this.
- Contract: `deploy.py` `--dry-run`.
- User action: none. `--dry-run` with an interrupted run whose recovery would refuse it now exits 1. It prints `Recovery of run <run-id> would stop:`, the `WARNING` lines recovery would print, and `ERROR: Run <run-id> cannot be recovered automatically; the next deployment will stop until it is reconciled by hand.`, where it said `Pending recovery` and exited 0. Reconcile the run as "When recovery fails" in `docs/recovery.md` says. Where the dry run cannot judge a step as recovery would, it exits 1 with `ERROR: The dry run cannot tell whether the next deployment will recover run <run-id>: <path>: <reason>.`; the deployment is not refused by it.
- Pull request: #4084

### The reviewer guard retires a reviewer whose run is gone or whose claim is unreadable, and denies a `..` a link could redirect

- Level: patch: a fix that refuses what was wrongly allowed, with new refusal texts.
- Contract: `docs/code-review-operations-contract.md`.
- User action: none. A reviewer that writes a path with `..` outside the skills folder is denied with the step to give the path without it.
- Pull request: #4078

### `prepare` refuses a run whose path a command's double quotes cannot keep

- Level: patch: a run its reviewers could never read now fails at once, naming the path and the remedy, instead of failing every reviewer's source command.
- Contract: `review-prs` `FAILED`, `review-document` `FAILED`, `review-insights` `FAILED`.
- User action: if `prepare` refuses a run for its path, set `TMPDIR`, or `TEMP` on Windows, to a folder whose path holds no double quote or curly double quote, backtick, dollar sign, line break, or two backslashes in a row, and does not end in a backslash; or, for the script path, install the skills in such a folder. If `review-insights report` refuses a synthesis for its path, write the report in such a folder.
- Pull request: #4078

### Reviewer guard hooks and the hub guard read their event as UTF-8 on Windows

- Level: patch, a defect fix that changes no argument, status line, or exit code.
- Contract: none.
- User action: none. On Windows, a review whose diff, result file, or reviewer messages hold U+201D, or another character code page 1252 cannot decode, no longer ends with every line of the diff unread or a reviewer unable to write its result. The hub guard no longer blocks a command holding such a character.
- Pull request: #4088

### audit-skill audits a skill whose command runs a script in a language it does not read

- Level: minor, since `UNREAD_EXIT` gains a new value form, `<the whole .<suffix> script, not read>` or `<the whole script, not read>`, a new output form that the Levels list in `docs/releasing.md` gives the minor level, though the user does nothing.
- Contract: `audit-skill` `FAILED`, `audit-skill` `UNREAD_EXIT`, `audit-skill` `EXIT_UNREAD`, `audit-skill` `UNEXPLAINED`.
- User action: none. A skill whose command runs a `.js`, `.mjs`, `.cjs`, or `.ts` script no longer stops the audit with `FAILED cannot read <script>: not Bash the grammar reads (...)`. Such a script is reported as unread: a stated exit code no other script gives prints as `EXIT_UNREAD`, followed by `UNREAD_EXIT <script> 1 <the whole .js script, not read>`, and each status word its text holds that the skill never names prints as `UNEXPLAINED`, for a hand read.
- Pull request: #4080

### audit-skill suggests a cheaper skill model only for a skill started with /name

- Level: patch, since the guidance follows the skills page as it reads now.
- Contract: none.
- User action: none. The `MODEL` suggestion to try `model: haiku`, and its warning about later subagents, are made only for a skill users start with `/name` or one that runs with `context: fork`, since a skill's `model` changes nothing when Claude starts the skill itself.
- Pull request: #4080

### A file in the place of skills/ or deploy-meta/ is refused as the source's content

- Level: patch, the wording and step of a refusal of a broken source tree.
- Contract: none.
- User action: none. A source whose `skills` or `deploy-meta` is a file, not a folder, is now refused with `ERROR: skills is not a directory: <path>` (or `deploy-meta`) and a step to replace it with a folder, and a source with no `skills` with `ERROR: No skills folder at <path>` and a step to add one, where each said to check that the checkout is complete. Under `--at`, those refusals, and one of a skill file whose name is not valid UTF-8, end with the step naming the commit.
- Pull request: #4077

### A review attempt is spent only once its reviewer has ended

- Level: minor: a fix that gives two status lines a new value and meaning. `check`'s `RETRY` carries a new reason, which step 4 of review-prs and review-document acts on, and `check` now prints `RUNNING` for a subagent reviewer, where it printed it only for the Copilot CLI host. Restarting the session is optional, since a claim the earlier agent definition makes is judged as before.
- Contract: `docs/code-review-operations-contract.md`, `review-prs` `RETRY`, `review-prs` `RUNNING`, `review-document` `RETRY`, `review-document` `RUNNING`.
- User action: none required. To get the new judgment, deploy again, or update the plugin, and start a new Claude Code session so the reviewer agent's Stop hook loads.
  - `check` now prints the same `RETRY` with the reason `no reviewer has started this attempt; start one if you have not started it` for an attempt whose reviewer has not started, and `RUNNING` for one whose tracked reviewer is still going. An attempt is spent once its reviewer has ended, or an hour after its own hand-out. `wait-reviewers` stops reporting a role `RUNNING` once the guard records that its reviewer ended, and leaves it for `check`.
- Pull request: #4074

### A diff line Read returned as Windows-1252 counts as read, and wait-reviewers waits for a reviewer still reading its diff

- Level: minor: `review-prs` `READY` takes a new meaning, each role owing no line of its diff, and `wait-reviewers` waits for a reviewer still reading. Crediting a windows-1252 line fixes a defect only on `main` since #4066, which no release holds.
- Contract: `docs/code-review-operations-contract.md`: the `code-review-reviewer` agent's PostToolUse hook, which now credits a line Read returned as one whole decoding, UTF-8 or windows-1252, each line on its own, and logs `{"unmatched": [line, total]}` for a first line it returned as neither; `review-prs` `READY`, which now also means each role owes no line of its diff.
- User action: deploy again. A run's read log may now hold the `unmatched` entry, which an earlier release refuses as a log line of another shape, so finish a run with the release that prepared it.
- Pull request: #4073

### audit-skill reads each exit only where it is written, and names every unread exit an EXIT_UNREAD rests on

- Level: minor, a new printed line and a narrower reading that reports some exits as unread where it settled them, before 1.0.0.
- Contract: `audit-skill` `EXIT_UNREAD`, `audit-skill` `EXIT_MISMATCH`, `audit-skill` `UNREAD_EXIT`.
- User action: none. After the last `EXIT_UNREAD` line comes an `UNREAD_EXIT <script> <line> <expression>` line for every exit they rest on, and only the scripts the skill reaches count: its own, those its commands run and the scripts beside them, and each ejryan89-skill-core module one of those imports. These forms that audit-skill settled are now unread where written: an exit call bound to a name, unpacked, or given to `functools.partial` or `getattr`; `sys`, `os`, or `builtins` taken as a value; `raise Usage(3)` of the skill's own SystemExit subclass that passes its callers' code on; an imported `main()`'s returns; a decorated function's or an `async def`'s returns; a class with another module's base that sets its own code; another module's `run_main`, and the skill's own referred to otherwise than by a plain call; and any import of a module that is neither Python's own nor read by the scan, even one never called. An `__name__` or `__doc__` of an exit call, and a data-only reference to a module's own function or class, are no longer unread. A Python script is read as exiting 1, which an uncaught exception gives, and `from argparse import ...` as exiting 2.
- Pull request: #4065

### audit-skill settles a status word or a stated exit code only from the scripts the skill reaches

- Level: patch, a defect fix that may report an `UNPRINTED` or an `EXIT_MISMATCH` line where audit-skill settled one before.
- Contract: `audit-skill` `UNPRINTED`, `audit-skill` `EXIT_MISMATCH`.
- User action: where audit-skill now reports `UNPRINTED` or `EXIT_MISMATCH` for a word or a code only an ejryan89-skill-core module no script of the skill reaches (imports or runs) gives, name a word or code a script the skill reaches gives. No skill in this repository gets one.
- Pull request: #4065

### A reviewer's read of its diff is counted, and a gap makes the review INCOMPLETE

- Level: minor, a new record version and a new field, and a review that had been approved may now read `INCOMPLETE`.
- Contract: `docs/code-review-operations-contract.md`: the review record (`schema_version` 4, each reviewer's `diff_read`, and `INCOMPLETE` for a diff not read in full); the run's `run.json` (`schema_version` 3, each role's `diff_file`); the `code-review-reviewer` agent's PostToolUse hook; an empty `DIFF_FILE` failing its pull request's `check`; the reviewer prompts' whole-diff rule. `review-prs` `RECORDED`, `review-document` `RECORDED`, for the `diff=<full|partial|unknown>` token.
- User action: deploy again, so the reviewer agent carries its new hook. A run prepared, or a review-insights synthesis staged, before the update is refused with its remedy: prepare or stage it again. A script that reads the `RECORDED` line's fields by position reads the report path one field later. #4116 later in this release moved the record on to version 5, so a user updating from v0.15.0 gets version 5 records, which v0.15.0 cannot read: update every machine that reads the review archive together. #4073 later in this release also credits a diff line Read returned as windows-1252.
- Pull request: #4066

### audit-ai-config checks every repository's agent support, whatever keeps its instructions

- Level: minor, since a printed result line takes a new meaning and some repositories' exit codes change.
- Contract: `audit-ai-config` `RESULT`, `audit-ai-config` `SCOPE`, `audit-ai-config` `FINDING`, `audit-ai-config` exit status.
- User action: none. Read `RESULT INCONCLUSIVE` by the reason the skill now gives with it.
  - A repository without the retired generator scheme gets the MCP, layering, skill and agent, Claude Code, and Codex checks, and a `RESULT COMPLIANT` (exit `0`) or `RESULT ERRORS` (exit `1`) where it got `RESULT INCONCLUSIVE`. Its `SCOPE` is `file-derived` or `no-declared-scope`, where it was `not-applicable`.
  - `RESULT ERRORS` now takes precedence over `RESULT INCONCLUSIVE`. `RESULT INCONCLUSIVE` now means no `ERROR`, with the reason in the lines beside it: nothing to audit (`SCOPE not-applicable`), no runtime the files show outside the scheme (`SCOPE no-declared-scope`), or a manifest naming another canonical source (`AUTHORITY alternative`).
  - Outside the scheme, a `.github` folder alone no longer brings Copilot CLI or code review into scope, and an `AGENTS.md` or a `CLAUDE.md` alone does not bring Copilot CLI either: only a file of Copilot's own does. Code review is never checked there. "No instruction source" for Codex, Copilot CLI/app, or the cloud agent is a `WARNING`, not an `ERROR`.
  - Outside the scheme, without a `CLAUDE.md` at the root or at `.claude/CLAUDE.md`, Codex's root file is named in an `INFO`, `Codex: effective root source: <file>`, in place of the findings that presume a `CLAUDE.md`. The cloud agent's root `AGENTS.md` is named the same way. Inside the scheme those findings stay.
  - A nested `AGENTS.md` under a root `AGENTS.md` that redirects to a missing `CLAUDE.md` no longer draws Codex's or the cloud agent's root-adapter `WARNING`, in a conforming repository too.
  - A root `AGENTS.md` that only redirects to a `CLAUDE.md` the repository holds in neither place is an `ERROR` in a conforming repository and a `WARNING` outside it, where it was an `INFO`.
  - Outside the scheme, an `AGENTS.override.md` beside a `CLAUDE.md` is an `INFO`, or a `WARNING` where a root `AGENTS.md` redirects to `CLAUDE.md`; inside it, the `ERROR` stays. Inside the scheme, an override over the generated adapter whose `CLAUDE.md` is missing is an `ERROR` saying so.
  - An empty root file Codex chooses, which leaves it no root instructions, takes the no-source severity: a `WARNING` outside the scheme, an `ERROR` inside it.
  - Copilot CLI/app no longer counts a root `AGENTS.md` that only redirects to a missing `CLAUDE.md` as a source: alone it is a finding of the no-source severity, `Copilot CLI/app: AGENTS.md redirects to CLAUDE.md, which is missing — the redirect is all Copilot CLI/app loads`.
  - Outside the scheme, a root `CLAUDE.md` where no file shows Codex gets an `INFO` saying Codex loads none of its instructions.
  - Outside the scheme, a `SCOPE no-declared-scope` run, such as one over a repository holding only `.claude/settings.json` or `.mcp.json`, is still `RESULT INCONCLUSIVE`, now with those files' checks run; its `SCOPE` line was `not-applicable`.
  - With `--json`, `exitCode` `1` with an `ERROR` finding means errors, and without one inconclusive.
- Pull request: #4062

### audit-ai-config names a CLAUDE.md import it does not read surely as unknown

- Level: patch, a defect fix: imports the audit could misplace are named as unknown instead.
- Contract: `audit-ai-config` `FINDING`.
- User action: none.
  - Each `CLAUDE.md` that holds an import the audit does not place gets one `limitation` `INFO`: "Holds <paths> where the audit does not read the Markdown as Claude Code's lexer may, so whether each loads is unknown, and one holding markup was not examined for a missing file; to import a file surely, write the import at a line's start or after a space in a paragraph, heading, or list item at the line's start with one space after its marker; with no *, _, [, ], (, ), <, >, !, `, or backslash in its path where that paragraph holds markup, and no `, >, ), or ] after it there; with no underline or break line directly beneath it and a blank line before each comment above it; and above the file's first blockquote, HTML, indented fence, or link reference definition; known-limitations.md names each form the audit reads". With `--relay` it is relayed as a limitation.
  - It replaces the `INFO` lines that named imports in or after the first blockquote, those read apart with a blockquote's link labels, those in a file past the budget or nesting cap, and those inside HTML.
  - The hedged missing-file `WARNING` reads "Import <path> stands where the audit does not read the Markdown as Claude Code's lexer may, so whether it loads is unknown; if it does, it names no file".
  - Move an import the `INFO` names into a form it describes to have it placed and checked.
- Pull request: #4057

### review-document cleans up a failed build's --output, refuses a curly double quote in it, and says why a case-renamed document is reviewed whole

- Level: minor: `build`'s `FAILED` line gains a refusal and two endings, and `BASE none` gains reasons, a case-renamed document with a second hard link moving from its committed base to none. Before 1.0.0 a minor carries this.
- Contract: `review-document` `FAILED`, `review-document` `BASE`.
- User action: none, with the following changes in what you see.
  - **Curly double quotes:** an `--output` holding U+201C, U+201D, or U+201E is now refused with `FAILED <path> holds <character>, which a quoted argument does not keep; name another --output`, so name another folder.
  - **A failed build:** it now removes each fixture folder it made in `--output` whole, with its contents, and the folders it made for `--output`, the directory and any missing parent, only while they hold nothing, so the same `--output` works on the next run. It removes a folder only while the entry at its path is still the one it made. A folder it left is named on the `FAILED` line after the build's reason: `; left <folder>, which could not be removed: <why>`, or `; left <folder>, which is no longer the folder this build made`.
  - **A case-keeping checkout:** a hard link spelled in another case than a committed file is now reviewed whole, with `BASE none the file is not committed`.
  - **macOS and Windows:** a document renamed only by case that has a second hard link is now reviewed whole, with `BASE none git tracks <name>, and this file has a second hard link, so whether that is this file cannot be told`, where it was reviewed against its committed version.
  - **A folder that cannot be listed:** where such a folder stops that check, the reason is `BASE none git tracks <name>, and whether that is this file cannot be told: <reason>`.
- Pull request: #4048

### A reviewer's source search refuses git grep output it cannot read, and leaves out a match whose path holds a line break

- Level: minor: a new refusal of git grep output of another shape, whose `FAILED` line names no step. Before 1.0.0 a minor carries this.
- Contract: `ejryan89-code-review-core` `FAILED`, which `source-search` prints as `FAILED git grep printed a line this cannot read: <path field>`.
- User action: none. `source-search`, which a review's reviewers run, now reads each git grep match by its fields. A match whose tracked path holds a line break, or runs past the read limit, is left out whole, as a path the snapshot excludes is, where its second line was read as a match in another file. Output of any other shape fails the search with that `FAILED` line, naming only the path field git printed, never a matched line. No ordinary repository meets either, since git grep prints only the shape now read.
- Pull request: #4047


### A specialist whose manifest sets `cites` names the code each finding is about, and the review checks it

- Level: minor, a new optional specialist manifest key and a new optional finding field in specialist results, adapter results, and records, which an earlier release refuses. Before 1.0.0 a minor carries this.
- Contract: `docs/code-review-operations-contract.md`, `skills/ejryan89-code-review-core/references/review-adapter.schema.json`.
- User action: none to keep reviewing as before: a specialist without `cites` is given the same prompt and judged as before. To use it, set `"cites": true` on a specialist whose instructions report code outside its added lines, but only once every machine that reviews with that manifest runs this release. An earlier release refuses a manifest that sets `cites`, and a record that holds `cited`, so once a flagged review is archived, an earlier release cannot read that pull request's records. Each finding of a flagged specialist names the code it is about in `cited`, which the review quotes as its evidence, and the report and a posted comment add a Cited line when that code is not the finding's own line. An entrypoint reviewer's result that gives `cited` is refused. This repository's own reviewer sets `cites` from #4054, later in this release.
- Pull request: #4046

### A rollback and a committed run's cleanup judge a copy again at .<item>.deploying-chk before deleting it

- Level: patch, a fix that adds one reserved name, two recovery stops, and one plan refusal, with no change to any command, option, or exit code.
- Contract: none.
- User action: none, unless a line below appears.
  - `Both <item> and .<item>.deploying-chk exist during rollback`, or `Cannot restore <item> while .<item>.deploying-chk exists during rollback`, stops recovery. Compare the copy at the checking name with the item, keep whichever you want, move the other out of the root, and rerun.
  - `Refusing to deploy '<item>': a copy the deployer was checking is at <path>` refuses the item, in the dry run too. Take the same step.
  - On Windows, a rollback renames the copy twice, so a scanner holding a file in it can now fail the second rename. Recovery stops as for any refused move, and a rerun retries it.
- Pull request: #4042

### The deployer waits out a reader holding the manifest, and check and verify a deployment replacing it, on Windows

- Level: patch, a fix that adds a short wait and retry to a write and a read, with no change to any command, line, or exit code.
- Contract: none.
- User action: none. On Windows:
  - a deployment whose write of the manifest meets another process holding it open now waits briefly and tries again, where it failed and rolled back, and so does `python deploy.py configure` for the configuration;
  - `python deploy.py check` and `python deploy.py verify` run while another deployment replaces the manifest now read it, where they stopped with `Could not read the manifest`, or answered as though nothing were deployed.

  On every platform, a manifest the user may not read is refused as before, about a third of a second later.
- Pull request: #4041

### curate-agent-memory's skill-source waits out a deployed manifest Windows hides during a deployment

- Level: patch, a fix that adds a short wait to a read, with no change to any argument, line, or exit code.
- Contract: none.
- User action: none. On Windows, `skill-source` run while a deployment replaces the deployer's manifest now reads it, where it could read as no deployment or fail to read the manifest. With no manifest at all it answers about a third of a second later.
- Pull request: #4044

### Printed lines show every character that renders as nothing as an escape

- Level: minor, as #3870's entry is: a hardening fix that changes how a printed line shows an invisible character, and widens #3870's refusal of a temporary directory whose path holds one to every character that renders as nothing. Before 1.0.0 a minor carries this.
- Contract: `ejryan89-code-review-core` `COMMENT`, `ejryan89-code-review-core` `BODY`, `review-insights` `RECOMMENDATION`, `review-insights` `ANALYZER`, `review-insights` `DECIDE`, `ejryan89-skill-core` `FAILED`.
- User action: none. A line any skill prints, and a review's Markdown report, now show each character that renders as nothing as its escape, where they showed the character itself, so no text hides in a `review-prs` posting draft you approve. That covers U+034F COMBINING GRAPHEME JOINER, a variation selector, a Hangul filler, and an unassigned code point, besides the format characters already escaped. A single emoji or text presentation selector right after a visible character still prints as it is, so an emoji reads as before. review-insights' `RECOMMENDATION`, `ANALYZER`, and `DECIDE` lines show such a character in a subject as `?u` and its hex digits, and `decide` accepts the subject as printed. A temporary directory whose path holds such a character is refused with `FAILED ... holds a character a line shows only as a space or an escape`: set `TMPDIR` to one without.
- Pull request: #4032

### Paths a line cannot print as it is are refused, not printed escaped

- Level: minor, a fix that fails closed where a printed path named another file, and refuses configured paths it accepted before. Before 1.0.0 a minor carries this.
- Contract: `docs/code-review-operations-contract.md`, `ejryan89-code-review-core` `FAILED`, `update-pr-dashboard` `FAILED`, `review-document` `FAILED`, `review-document` `UNSEARCHED`, `ejryan89-skill-core` `FAILED`, `curate-agent-memory` `FAILED`, `curate-agent-memory` `NOTE`, `audit-skill` `FAILED`, `dotnet-format` `FAILED`, `dotnet-format` `REFUSED`, `repo-cleanup` `ERROR`, `dotnet-dependencies` `SDK_NOT_ASKED`, `dotnet-dependencies` `FAILED`, `audit-ai-config` `FINDING`.
- User action: if `review_config.py validate` now refuses a path field with "holds a character a line shows only as a space or an escape, or ends in whitespace a line drops", move or rename that folder or file to a path without a control character, a tab, an invisible character, or trailing whitespace, and update the field. A review-prs `enumerate --output` or update-pr-dashboard `collect --output` path, a review-document `--output` or document name, a dotnet-dependencies `graph --output`, curate-agent-memory `audit --output`, or `review_config.py write --output` path, and a temporary directory such as `TMPDIR` are refused the same way: name one without such a character. curate-agent-memory refuses such a memory directory or repository and passes over such a skill source; audit-skill refuses to audit a skill at such a path; dotnet-format fails on such a repository root, which now includes one holding two spaces in a row, and passes over such a solution; repo-cleanup reports such a repository as an `ERROR` and leaves it alone. This includes a path holding U+200C or U+200D, as Persian and Indic names and joined emoji do. Rename the folder, or work from a path without such a character, and for dotnet-format, without two spaces in a row. dotnet-dependencies offers no `--project` rerun for such a project, and audit-ai-config says when a finding's path names another file, so review that file by hand. The shepherd repository skill prints `MERGED_UNPRINTABLE #<number> worktree "<path>"` for such a merged worktree, which you retire by hand from the hub, finding it with `git worktree list`, and `UNPRINTABLE_BRANCH #<number> <branch>` for such a branch, which it tells you about rather than messaging a session.
- Pull request: #4032

### A replayed rollback keeps an adopted item's restored copy

- Level: patch, a fix: recovery no longer deletes an item an earlier rollback restored.
- Contract: none.
- User action: none. A deployment whose recovery replays a rollback of an adopted item, or of one force-replaced with a copy identical to the deployed one, now leaves the item as the earlier rollback restored it, where it deleted the item and stopped with `Both <item> and backup are missing during rollback`.
- Pull request: #4030

### A reviewer manifest can hold a specialist to reading each file it reviews

- Level: minor, a new manifest value and a new refusal. Before 1.0.0 a minor carries this.
- Contract: `docs/code-review-operations-contract.md`, the specialists manifest's `reads_source` value `"files"`, "The source read's proof", and `review-prs` `RETRY`, whose new reason starts `the reviewer did not read`.
- User action: redeploy before reviewing a repository whose manifest sets `reads_source: "files"`: `prepare` and `validate-reviewer` read the manifest from the pull request's base, and an earlier release refuses the value. A manifest that does not set it needs nothing.
- Pull request: #4023

### The No source read note prints on a change of any size, and unread_source_lines only words it

- Level: minor, a configuration value's meaning changes: it no longer decides whether the note prints. Before 1.0.0 a minor carries this.
- Contract: `docs/code-review-operations-contract.md`, its `unread_source_lines` configuration value.
- User action: none. A `review-prs` or `review-document` report now names each reviewer that read no file of the source snapshot whatever the pull request's size. A change of at most `unread_source_lines` lines (200 by default) is called small in the note, as in `this small 69-line change`, and a change that adds or removes no line, such as a binary-only one, is `this change, which adds or removes no line`. A configuration that set `unread_source_lines` high to quiet the note can no longer do so.
- Pull request: #4013

### audit-ai-config reads CLAUDE.md imports as Claude Code's lexer does, and names those from a blockquote on as unknown

- Level: patch, a fix of how imports are read, with no argument, status line, or exit code changed.
- Contract: none.
- User action: none. `claude-memory` findings for a `CLAUDE.md` file's imports may move: an import Claude Code loads that the audit named only inside HTML, or did not name, is named, and one it does not load is no longer named. From the first blockquote, or the list that holds it, to the end of the file, every import is named as unknown, in the one `limitation` `INFO` per file that #4057 later in this release introduced, which also says how to write an import the audit places. An import there written with no markup, a path in a fenced code block included, still draws the missing-file `WARNING`, which says whether it loads is unknown.
- Pull request: #4010

### audit-skill says when a repeated key leaves a subagent's setting unread

- Level: minor, a new printed line that fails closed where the reader failed open.
- Contract: `audit-skill` `PINNED_UNREADABLE`, `audit-skill` `PINNED_SUBAGENT`.
- User action: none. `tools` prints `PINNED_UNREADABLE <file> <reason>` for each file where a key repeats where it reads a subagent's model or effort: a JSON data file one of whose objects repeats a key, a reference's frontmatter or an agent definition that writes `model` or `effort` twice, or a script's dict literal that repeats a setting key. It is printed beside the `PINNED_SUBAGENT` lines, never in place of one, and exits 0. A reference whose frontmatter refuses one setting key's value, as `effort: [low]`, now prints the other key's `PINNED_SUBAGENT` line, where it printed none.
- Pull request: #3995

### audit-ai-config reads three CLAUDE.md forms as Claude Code's lexer does

- Level: patch, a defect fix that changes which findings the audit gives, with no argument, status line, or exit code changed.
- Contract: none.
- User action: none. #4010 and #4057 later in this release replaced the reading this fix patched, so a user updating from v0.15.0 meets #4057's: an import in the block of a lone tag such as `<img src="logo.png">` right after a heading or a thematic break is named as unknown in the `limitation` `INFO`, and one written with no markup there is still examined for a missing file, whose `WARNING` says whether it loads is unknown. An import in a code span is not an import, a list item's text that a `===` underline makes a heading included.
- Pull request: #3978

### A verbose validation run prints each policy check's seconds, and the legs deal the policy checks by them

- Level: patch, contributor tooling: a new line under `-v` and a deal by recorded seconds, with no change to any option, exit status, or what a run selects.
- Contract: none.
- User action: none. A maintainer refreshing `tests/validation/job_seconds.json` gets the policy checks' seconds in it too.
- Pull request: #3988

### A Ctrl-C while a command is being put in its process tree no longer leaves it suspended or running

- Level: patch, a fix that keeps the tree's promise that no command runs or waits outside it, and changes no printed line or exit status.
- Contract: none.
- User action: none.
- Pull request: #3987

### `deploy.py check` names the machine on a `Platform` line, and a machine outside the tested platforms as `UNTESTED`

- Level: minor, a new `check` report line and action, `Platform` and `UNTESTED`, that change no exit status or behavior.
- Contract: none.
- User action: none. On a machine `check` reports as `UNTESTED`, read "Tested platforms" in `docs/installation.md`. Where Windows refuses every command, install the machine's native Python.
- Pull request: #3976

### audit-skill reports each role a JSON data file pins, at its own line

- Level: patch, a fix that prints a line the contract already promised for each pin.
- Contract: `audit-skill` `PINNED_SUBAGENT`.
- User action: none. An audit of a skill whose JSON data file sets the same model or effort for several roles now prints a `PINNED_SUBAGENT` line, and may raise a finding, for each role, where it printed one for the first role alone.
- Pull request: #3965

### On Windows, a command is let run from a snapshot of its own threads, and a Python that cannot take one has every command refused

- Level: minor, a refusal no document promised for a Python of another architecture than the machine's, which only that Python may meet. Before 1.0.0 a minor carries this.
- Contract: none.
- User action: none on a Python of the machine's own architecture, the one the Windows legs test, where a short command now starts faster on a busy machine. Under a 32-bit Python, or an x64 Python emulated on ARM64, Windows may refuse the thread capture, and every command the deployer or a skill starts is then refused, as `it could not be resumed in its Windows job object: PssCaptureSnapshot failed: ...`, rather than run outside its job. Install the machine's native Python to fix it.
- Pull request: #3961

### audit-ai-config reads the Markdown around a CLAUDE.md import as Claude Code's lexer does

- Level: patch, a defect fix that changes which findings the audit gives, with no argument, status line, or exit code changed.
- Contract: none.
- User action: none. #4010 and #4057 later in this release replaced this reading, so a user updating from v0.15.0 meets #4057's: an import whose surrounding markup the audit does not read surely, such as `_a _@c.md_` or `x*@c.md*`, is named as unknown in one `limitation` `INFO` per `CLAUDE.md`, not placed as `c.md` or read as no import. The readings-disagree `INFO` this pull request added is gone. A `~` is still plain text, so `~a @c.md~` names `c.md~`.
- Pull request: #3954

### Windows link handling in the shared readers, the locks, and the deployer's staged writes

- Level: patch, a fix with no new command, option, or printed line: the refusals are the ones Linux and macOS already gave.
- Contract: none.
- User action: none. On Windows, a run that failed with `ValueError: not a symbolic link` on a path through an app execution alias or a WSL link now names that path as one it does not follow, and a link to nothing at a lock or staged file's path is refused with the message other platforms gave.
- Pull request: #3947

### An incremental re-review holds a reviewer role to a source read only when it is given a file no reviewer has seen

- Level: patch, a defect fix that stops refusing results a review legitimately produces, with no change to a printed line or exit code.
- Contract: `docs/code-review-operations-contract.md`.
- User action: none. A specialist that sets `reads_source` is held in an initial review, a full re-review, and an incremental re-review that gives it a file the previous review left to no reviewer; otherwise, in an incremental re-review, `check` no longer retries or fails it for reading no file of the source snapshot, and its prompt no longer says it would. A run's plan records each such role's decision as `source_read_exempt`.
- Pull request: #3941

### A review or synthesis run prepared before updating is refused, and a source fetch alone no longer passes the source-read hold

- Level: patch, a defect fix whose new refusal enforces the documented promise that a retry is held to a claim of its own, and names the one action it asks.
- Contract: `review-prs` `FAILED`, `review-document` `FAILED`, `review-insights` `FAILED`.
- User action: a run prepared before updating fails with `FAILED <run> the run was prepared by an earlier release of the review pipeline; prepare the review again`: prepare the review again. A reviewer still running in such a run is denied every call, and its `source-file` and `source-search` commands fail with the same line. In `review-insights`, a synthesis that `report` staged before updating is refused when recorded with `FAILED the synthesis run was staged by an earlier release of review-insights; run report again`, and its agent is denied every call with the same reason: run `report` again, then the synthesis. A reviewer held to a source read (`reads_source`) must Read a file of the snapshot. Fetching with `source-file` and searching no longer pass the hold on their own, so the Read of the file `source-file` prints, which the reviewer prompt already asks for, is what counts.
- Pull request: #3937

### A role's rerun on Claude Code needs a guard claim of its own

- Level: minor. It is a defect fix that fails closed where `check` accepted a result, and a refusal the contract used to state as a limit. The reason and the lines are the ones an unclaimed first attempt already gets.
- Contract: `docs/code-review-operations-contract.md`, the threat-model row for the reviewer's own behaviour, which now holds each attempt to its own claim, and the "The claim's proof" stated limit, which no longer lets an earlier attempt's claim count for a rerun. A `review-insights` synthesis rerun after a record that refused its result is held to a claim of its own too. The `read_marks` mark this pull request added to `run.json` was removed, with `reads` and `source_reads`, by #3937 later in this release.
- User action: finish any review in flight with the earlier release before you update. Since #3937 later in this release, a run prepared before updating is refused with `the run was prepared by an earlier release of the review pipeline; prepare the review again`: prepare it again. A `review-insights` synthesis staged before updating is refused with `the synthesis run was staged by an earlier release of review-insights; run report again`: run `report` again. The claim a record cannot remove, which this pull request named in one more `FAILED` line, and an earlier attempt's log or count passing a retry, are gone with #3937.
- Pull request: #3930

### A rerun role's files read count each attempt's files

- Level: patch. The count is unchanged for a role with one attempt, and the record format is unchanged.
- Contract: none.
- User action: none.
- Pull request: #3930

### A reviewer manifest can hold a specialist to a source read

- Level: minor, a new optional reviewer-manifest key and a new refusal for roles that set it.
- Contract: `docs/code-review-operations-contract.md`, the specialists manifest table (`specialists-manifest.specialists[]`), which adds the optional `reads_source` key, and the threat-model row for the reviewer's own behaviour, which now holds a role that sets it to a source read.
- User action: none. An adapter that wants a specialist held sets `reads_source: true` on it; a manifest that sets it is refused by an earlier release.
- Pull request: #3925

### The No source read note names every reviewer that read no source file

- Level: patch, a reworded report note that now also names reviewers that only searched.
- Contract: `docs/code-review-operations-contract.md`, the review configuration's `unread_source_lines` row, whose note now names each reviewer that read no file of the source, whatever it searched.
- User action: none. #4013 later in this release prints the note on a change of any size and only calls a change within `unread_source_lines` small, so a user updating from v0.15.0 meets the note as #4013's entry describes.
- Pull request: #3925

### review-insights shows where the last report ended and the days a range leaves out

- Level: minor, new printed lines and a `scope` that takes the report's scope, with the skill's scope step now run every time.
- Contract: `review-insights` `scope` `--repository` and `--repository-set`, the report's own scope, with which `scope` prints only that scope's lines as the choice `named`; `review-insights` `LAST_PERIOD`, `review-insights` `NEXT_START`, and `review-insights` `NO_PERIOD`, each with the choice `current`, `default`, or `named`; `review-insights` `GAP`; `review-insights` `NO_PREVIOUS_PERIOD`.
- User action: none. Before asking for the date range, the skill now runs its scope step every time, also when you named the repositories or set, and offers the day after the latest recorded period as the start. A report whose start leaves days after the latest recorded period uncovered prints `GAP <first> <last>`, and the skill asks whether to report again from `<first>`. A synthesis with no earlier period to compare prints `NO_PREVIOUS_PERIOD` with the reason.
- Pull request: #3922

### Code files under agent-configuration folders are reviewed, held at a path that names no agent folder

- Level: minor, a widened snapshot that reviews files it left out before, a new optional manifest field, and a new diff header line. Before 1.0.0 a minor carries this.
- Contract: `docs/code-review-operations-contract.md` (under Adapter request, the source snapshot manifest's optional `held` object, mapping each held code file's path to the path it is held at, and the `held:` header line a changed held file's diff block gains; under Threat model, the "Agent-configuration paths" row, which now reads a code file kept in an agent folder at its held path, and the lazy-snapshot row, whose `reads` files are read where the snapshot writes them).
- User action: none. A review now reads a `.py`, `.pyi`, `.sh`, `.bash`, `.ps1`, `.psm1`, `.js`, `.mjs`, `.cjs`, `.ts`, `.mts`, `.cts`, `.jsx`, or `.tsx` file kept in a `.agents`, `.claude`, `.codex`, `.cursor`, or `.windsurf` folder, held in the snapshot under `source-snapshot-text/` with each such folder spelled `dot-`, which `source-snapshot.json` records under `held`; a changed one's diff block names where in a `held:` line, `source-file` takes either path, and `source-search` finds it. Such a file is limited, excluded by `snapshot_exclude`, and collision-checked as any other, so a changed one can now make a review `INCOMPLETE`. Instruction, definition, and settings files there stay `agent-instruction`.
- Pull request: #3919

### review-insights gives one analyzer recommendation per rule ID and prints its tools

- Level: minor, a new printed line and a report schema version, with decisions carried to the merged subject.
- Contract: `review-insights` `ANALYZER_TOOL`, `docs/code-review-operations-contract.md`.
- User action: none. Regenerate a report to merge its recommendations of one rule. A merged rule whose earlier recommendations had different decisions is `deferred` and is asked about again. A report written by this version (schema 10) cannot be read by an earlier release.
- Pull request: #3918

### Reviewers name an analyzer rule only when its documented behavior would flag the finding

- Level: patch, a reviewer instruction that narrows which `available` or `known` rules a finding names.
- Contract: none.
- User action: none.
- Pull request: #3918

### A specialist's analyzer coverage is checked by its rule ID as well as its tool

- Level: patch. It corrects which results `check` accepts, and changes no argument, status line, exit code, or schema.
- Contract: none.
- User action: none. A reviewer whose result names a listed analyzer's rule under another tool, or as `known`, is told which analyzer to name and fixes it in its self-check.
- Pull request: #3898

### The Linux and macOS validation legs run as three each

- Level: patch. Maintainer-facing CI layout. No command, printed line, exit code, or schema changes.
- Contract: none.
- User action: none. To rerun one leg's share locally, pass `--shard <index>/3`.
- Pull request: #3915

### The mutation gate records each mutant as its change, and `unrun` refuses an earlier run's artifacts

- Level: patch, a change to a repository tool's record that no shipped skill or deployer contract holds.
- Contract: none.
- User action: `tools/mutation_gate.py unrun` on the artifacts of a run made before this change stops with `mutants.json.modules[<n>].mutants[<n>] records the mutant as its module's whole text, as an earlier release of the gate wrote it, not as its change: run the Mutation workflow again to make mutants this gate reads`. Rerun the pull request's Mutation workflow and download its artifacts. A cached verdict from such a run is not carried, and the select step's log says why.
- Pull request: #3897

### review --post and edit refuse a pending reviews answer that repeats a node ID or lists one that is no node ID, and review --post one listing its review twice

- Level: patch, a fix that fails closed on an answer GitHub does not give.
- Contract: none.
- User action: none. `review --post` and `edit` are new in this release (#3801, #3883), so a user updating from v0.15.0 meets only the refusal: `review --post` prints `PENDING` and then `UNLISTED` naming it, the review still created, and `edit` drafts and sends nothing from such an answer.
- Pull request: #3894

### review-prs names each posted comment's node ID, so editing one needs no ID from you

- Level: minor, new lines of a shipped command and a changed step of a shipped skill.
- Contract: `ejryan89-code-review-core` `POSTED`, `ejryan89-code-review-core` `UNLISTED`.
- User action: none. After a post, `review_post.py review --post` prints `POSTED <finding> <path>:<line> <node id>` for each comment after its `PENDING` line, and `review-prs` uses that node ID when you ask to change a comment it just posted. A last `UNLISTED <reason>` line names the findings whose comments it could not match exactly, or a read that failed after the post; the review was still created and the command exits 0, and editing one of those comments needs its node ID from you, as before.
- Pull request: #3883

### github-activity-report names the `FAILED <type>` and `FAILED interrupted` lines a run can end with

- Level: patch. The skill's instructions now name two lines the script already printed; its output and exit codes are unchanged.
- Contract: none.
- User action: none. A run that ends with `FAILED <type>`, an unclassified error with no message, exits 1 and is reported unchanged, as `FAILED <type>: <message>` is. A run stopped part way, as by Ctrl+C, ends with `FAILED interrupted` and exits 130, and the agent tells the user that rerunning the whole command finishes the report.
- Pull request: #3879


### A cited path through a link above the repository or the memory store is judged by that tree's reader

- Level: patch. A fix that makes the audit refuse what it already refused for the tree's own spelling.
- Contract: none.
- User action: none.
- Pull request: #3872

### audit-skill reads builtins.SystemExit as SystemExit, and reads more forms of exit it cannot follow as unread

- Level: patch, a defect fix with no new printed word or argument.
- Contract: `audit-skill` `EXIT_UNREAD` and `EXIT_MISMATCH`.
- User action: none. audit-skill reads `raise builtins.SystemExit(3)` as exiting 3. These read as `EXIT_UNREAD` rather than as no exit:
  - an attribute of an exit call, as `sys.exit.__call__`;
  - a reference to a name from a module outside the scan kept where the reader does not follow it, as `run(yaml.safe_load)`;
  - a call, through an import, of a module whose code may keep one of its exiting functions in its state, as a decorator registry, `functools.singledispatch`'s `@handle.register`, `register("a", three)`, `setattr(K, "f", three)`, or a loop over it.
- Pull request: #3875

### Printed lines show Unicode format characters as escapes

- Level: minor, a hardening fix that changes how a printed line shows a Unicode format character, and a new refusal of a temporary directory whose path holds one, which no document promised and whose line names no step. Before 1.0.0 a minor carries this.
- Contract: `ejryan89-code-review-core` `COMMENT`, `ejryan89-code-review-core` `BODY`, `review-insights` `RECOMMENDATION`, `review-insights` `ANALYZER`, `review-insights` `DECIDE`, `ejryan89-skill-core` `FAILED`.
- User action: none, unless your temporary directory's path holds such a character. A line any skill prints shows each Unicode format character, such as a bidirectional override, a zero-width space, a byte order mark, or a soft hyphen, as its escape, such as `\u202e`, where it printed the character itself, so no bidirectional control reorders a `review-prs` posting draft you approve and no format character hides in it; what is posted is the body's real text. #4032 later in this release escapes every other character that renders as nothing too, a variation selector among them, so this pull request's exception for those no longer holds; right-to-left letters still render right to left. review-insights' `RECOMMENDATION`, `ANALYZER`, and `DECIDE` lines show such a character in a subject as `?u202e`, its escape with the backslash marked as every unsafe character is, and `decide` accepts the subject as that line printed it or as recorded. A temporary directory whose path holds such a character, such as a zero-width joiner, is refused with `FAILED ... holds a character a line shows only as a space or an escape`, since a printed path would name another folder: set `TMPDIR` to one without. In review-insights, a finding headline holding such a character may group apart from where it grouped before, so a recorded synthesis whose input holds one is superseded once on the next report. A new review report shows the escape too, and archived reports still validate.
- Pull request: #3870

### audit-ai-config names an import in * emphasis as Claude Code loads it, and one it cannot place as unknown

- Level: patch, a defect fix that changes which findings the audit gives, with no argument, status line, or exit code changed.
- Contract: none.
- User action: none. #3954 and #4057 later in this release replaced this reading, so a user updating from v0.15.0 meets #4057's: an import whose path holds a `*` or other markup in a paragraph that holds markup, as `* *@c.md*` or `x*@c.md*`, is named in its one `limitation` `INFO`, which lists the paths it may load as and checks none of them for a missing file, in place of the `INFO` this pull request added and the inside-HTML `INFO`.
- Pull request: #3873

### A diff naming a path that ends in a backslash no longer fails the run

- Level: patch, a fix that brings the reader in line with what git writes.
- Contract: none.
- User action: none.
- Pull request: #3867

### audit-ai-config names an import on a list item's line above a quoted

- Level: patch, a defect fix that changes which findings the audit gives, with no argument, status line, or exit code changed.
- Contract: none.
- User action: none. This pull request named an `@path` on a list item's line followed by a line of `-`, `=`, `---`, or `===` in another blockquote than the item's as an import. #4057 later in this release places an import only where no underline or break line stands directly beneath it and above the file's first blockquote, so such an import is named in its one `limitation` `INFO`, and a markup-free one draws the hedged missing-file `WARNING`; a user updating from v0.15.0 meets #4057's reading, not this pull request's.
- Pull request: #3859

### audit-skill reads a call of an imported function through the module that holds it, and one it cannot place as unread

- Level: patch, a defect fix with no new printed word or argument.
- Contract: `audit-skill` `EXIT_UNREAD` and `EXIT_MISMATCH`.
- User action: none. #4065 later in this release replaced the reading this pull request added: a function or a class imported from a module the scan reads is not followed, and that module's own exits are read where they are written; an import of a module outside the scan, or a relative import, makes the skill's codes unread at the import, and each unread exit is named on an `UNREAD_EXIT` line. A user updating from v0.15.0 meets #4065's reading, as its entry describes.
- Pull request: #3858

### A wide pre-push run keeps the suites that read or run a changed file, and a leg dealt nothing is refused

- Level: patch. Contributor validation; no deployed skill or deployer behavior changes.
- Contract: none.
- User action: none. A contributor meets it before a push. For a wide change, `local_checks.py`'s `pre-push` run now lists and runs every suite that reads or runs a changed file: the fault corpus for Python, the rendering suite for a skill file, the bundles suite for a skill's metadata, and the floor suites for a floor file. Its first line says "suites that read or run a changed file". A local `tests/run_validation.py -k <pattern> --shard <index>/<count>` whose leg is dealt nothing now exits 2 with `Shard <index>/<count> is dealt no policy check and no suite job: <selection>`, where it used to print "validation passed". Run that pattern without `--shard`, or on the leg that holds it.
- Pull request: #3847

### audit-skill reads a name in the scope Python reads it in, and a raise of an imported SystemExit subclass

- Level: patch, a defect fix with no new printed word or argument.
- Contract: `audit-skill` `EXIT_UNREAD`, `EXIT_MISMATCH`, and `UNPRINTED`.
- User action: none. audit-skill now reads a call through the binding its own scope sees, so a name rebound in one function no longer changes another's call. These read as `EXIT_UNREAD` rather than as a code or as no exit: a name its scope binds more than once, such as `leave = sys.exit` then `leave = print`; `exit` called before a module's own binding of the name; a parameter named `exit` or `sys` called as an exit; `exit` called where a star import of a module outside the scan, or one that binds `exit`, may bind it; and a raise of a class imported, by name or by a star import, from a module outside the scan or from another module of a cycle of imports. This pull request also read a raise of a SystemExit subclass a script beside it defines as the code it is given; #4065 later in this release follows no import, reading that module's own exits where they are written and naming each unread exit on an `UNREAD_EXIT` line, so a user updating from v0.15.0 meets #4065's reading.
- Pull request: #3836

### audit-ai-config names imports in a list item's code spans and sets apart those on code lines Claude Code may read as text

- Level: patch, a defect fix that changes which findings the audit gives, with no argument, status line, or exit code changed.
- Contract: none.
- User action: none. #4010 and #4057 later in this release replaced the reading this pull request refined, so a user updating from v0.15.0 meets #4057's: an `@path` inside a code span is no import, in a list item as elsewhere; one inside emphasis, as `- *@c.md*`, is named in #4057's one `limitation` `INFO` and not checked for a missing file; and one on a code line, such as an indented one, one after a tab, or one under a lone list marker, is named there too and still examined for a missing file, whose `WARNING` says whether it loads is unknown, in place of the code-line `INFO` this pull request gave.
- Pull request: #3833

### A suite that failed unmutated on a mutation gate leg leaves its survivors open, so the run is unfinished

- Level: patch. The mutation gate is contributor tooling, and a run it could not judge now says so instead of reporting a verdict.
- Contract: none.
- User action: none. A contributor meets it when a `Mutation` run's suite fails unmutated on a CI leg beside a mutant that survived or that no suite reached. Such a run used to finish, with those mutants counted as survivors. It is now unfinished: the summary's first line names the suite, its leg, and the mutants it leaves open, and the job fails. Fix what the log shows the suite failed on and rerun the gate, or run the gate's `unrun` step on that leg's platform, which runs those mutants again.
- Pull request: #3835

### A copied file GitHub's files API lists is reviewed as an added file, and a renamed or copied document as extracted text

- Level: patch, a defect fix.
- Contract: `review-prs` `NOTE`.
- User action: none. Without a `checkout_path`, on a pull request over GitHub's diff limit:
  - A copied file now reaches a manifest's `design_pass`.
  - A specialist whose `size_effort` covers a copied file starts at that effort. `prepare` and `validate-reviewer` print a `NOTE` naming the copy: `<id>'s size effort could not be judged: the diff gives "<path>" as a copy, counting the lines a copy adds against its source rather than the lines the file holds, so its size effort, <effort>, applies as if its threshold were passed`. With several copies it says `as copies`, and beside a file GitHub gives no count for, the two reasons are joined by `; and `.
  - A renamed or copied `.docx` or `.pdf` is extracted and reviewed.
- Pull request: #3834

### The context probe stops on a private-term list holding no term, or one that starts with a byte-order mark

- Level: patch, a fix. Each refusal is the `FAILED <reason>` line the probe already prints for a missing or unreadable list, with a new reason, and the counts it changes correct what the profile says it measures.
- Contract: none.
- User action: none, unless your term list is empty or saved with a byte-order mark. Then add your terms, or save the list as UTF-8 without a byte-order mark, before running the probe again.
- Pull request: #3826

### audit-skill reads more exit forms, and reads a PowerShell exit only where PowerShell runs it

- Level: patch, a defect fix with no new printed word or argument.
- Contract: `audit-skill` `EXIT_UNREAD`, `EXIT_MISMATCH`, and `UNPRINTED`.
- User action: none. audit-skill now reads a Python exit given a call of the script's own module-level function, as `sys.exit(main())` or `run_main(main)`, or a sign before a constant, as the code it gives, and a PowerShell `[Environment]::Exit(3)` or `$host.SetShouldExit(3)` as an exit with 3; the exits this pull request read through a bound name, `getattr`, `functools.partial`, or a SystemExit subclass that takes its code from its callers are read as unread where written since #4065 later in this release, each named on an `UNREAD_EXIT` line. A function annotated `-> int` is no longer read as a source of exit codes on its own: its returns count only where `sys.exit`, `raise SystemExit`, or `run_main` reaches it, so a code only such a function returned, with no exit reaching it, now prints `EXIT_MISMATCH`. It prints `EXIT_UNREAD` rather than `EXIT_MISMATCH` when an exit's code is an expression it cannot settle, as `sys.exit(len(errors))` or `[Environment]::Exit($rc)`, and when a PowerShell string's `$(...)`, `Invoke-Expression`, or `[scriptblock]::Create` runs an exit. A PowerShell `exit` inside a string's text or a comment, and a status word in a comment, no longer count, so a stated code or word only such text gave may now print `EXIT_MISMATCH` or `UNPRINTED`, and a status word a PowerShell print gives under a name in another case, as `write-host`, now counts as printed.
- Pull request: #3816

### Shared readers refuse a `#` right after a CR in Bash, read frontmatter by YAML's blanks alone, and name a ref whose object is missing

- Level: minor, reader fixes that refuse forms they read before: frontmatter values YAML reads as text, one of whose refusals names no step, and a ref that leads to an object the repository does not hold, whose line names no step. Before 1.0.0 a minor carries this.
- Contract: none.
- User action: none. A skill or agent whose frontmatter value starts with U+00A0 or another Unicode space, which YAML reads as text, is refused when deployed, with `a plain value starting with U+XXXX, a blank YAML reads as text, is not supported`: remove the character or quote the value. These values, which YAML reads as text and this reader read before, are now refused too: quote the value. A plain value with `-`, `?`, or `:` before U+00A0 or another Unicode space, as `-<NBSP>x` or `a:<NBSP>b`, with `a plain value starting with '-' and a space is not a scalar; quote it` (or `'?'`, `':'`) or `a plain value holding ': ' or ending in ':' is a mapping; quote it`; a folded `>` value with a more-indented line of U+00A0, with `a folded block scalar with more-indented lines is not supported`; and a double-quoted value followed by U+2028, with `a double-quoted value is not closed`. A repository whose branch names an object it does not hold now stops repo-cleanup and the other git lookups with `<reference> names <ref>, which leads to an object the repository does not hold`, or git's own `missing object referenced by` message: repair or delete the ref.
- Pull request: #3817

### audit-ai-config skips @path imports inside block-level HTML comments, and sets apart imports inside other HTML

- Level: patch, a defect fix that changes which findings the audit gives, with no argument, status line, or exit code changed.
- Contract: none.
- User action: none. An `@path` in a `CLAUDE.md` file inside a block-level HTML comment is no longer named as an import or checked for a file. The `claude-memory` `INFO` this pull request gave an import inside other HTML or another comment was replaced by #4057 later in this release, which names such an import in its one `limitation` `INFO` and gives a markup-free one the hedged missing-file `WARNING`, so a user updating from v0.15.0 meets #4057's reading.
- Pull request: #3810

### A rollback keeps an installed copy holding a .pyc or an AppleDouble sidecar, and stops

- Level: patch, a fix: a rollback no longer deletes a file its comparison leaves out.
- Contract: none.
- User action: none. A recovery that finds a copy its run installed holding a `.pyc` file, a `__pycache__` folder, or an AppleDouble `._<name>` sidecar now prints `WARNING: Cannot rollback install of <item>: it holds <names>, which the deployer's comparison leaves out`, naming each such file and `__pycache__` folder, and stops, as "When recovery fails" in docs/recovery.md describes. To finish the rollback, remove what the warning names from the item, after moving it elsewhere if you want to keep it, and rerun, and the next deployment's recovery rolls the run back. An adopted item, or one force-replaced with a copy identical to the deployed one, needs no reconciling by hand: #4030 later in this release made a replayed rollback keep such an item's restored copy (#3814).
- Pull request: #3809

### repo-cleanup quotes a path or repository it names when a comma, semicolon, quote, or leading "and " would blur it

- Level: minor: the `REMOVED`, `PRESERVED`, and `FAILED still dirty:` lines gain a quoted form for such a name, a status line an agent parses given a new form, though the user does nothing.
- Contract: `repo-cleanup` `REMOVED`, `repo-cleanup` `PRESERVED`, `repo-cleanup` `FAILED`.
- User action: none. Expect a `REMOVED` or `PRESERVED` line, or a `FAILED still dirty: ...` line, to print a path or repository holding a comma, a semicolon, or a double quote, or beginning with `and `, in double quotes, as JSON writes a string. Every other name prints as before.
- Pull request: #3815

### A copied file GitHub's files API gives no patch for no longer fails `prepare`

- Level: patch, a defect fix.
- Contract: none.
- User action: none. On the files-API route (no `checkout_path`, a pull request over GitHub's diff limit), a pull request with a copied file that GitHub gives no patch for, and whose old and new names differ in length, used to fail `prepare` with `Diff block without a resolvable path`. It now prepares.
- Pull request: #3805

### review-prs posts findings you choose as a pending review, through a new code-review-core command

- Level: minor, a new command and a new step of a shipped skill, with a new grant.
- Contract: `ejryan89-code-review-core` `review_post.py`, `ejryan89-code-review-core` `--post`, `ejryan89-code-review-core` `--config`, `ejryan89-code-review-core` `PAYLOAD`, `ejryan89-code-review-core` `COMMENT`, `ejryan89-code-review-core` `EDIT`, `ejryan89-code-review-core` `BODY`, `ejryan89-code-review-core` `DIGEST`, `ejryan89-code-review-core` `PENDING`, `ejryan89-code-review-core` `EDITED`, `ejryan89-code-review-core` `FAILED`, `review-prs` `allowed-tools`.
- User action: none. Asked to post findings you chose, `review-prs` now drafts them as one pending review, shows you each comment whole, and posts only after your yes; you submit the review on GitHub yourself. A finding off the pull request's added or changed lines, or from a review of an older head, is refused: after a push, re-review the pull request and post from the new review. Each draft names the pull request it is for, and its digest posts to no other. A post reads the configuration `CODE_REVIEW_CONFIG` names, or the default path, never `--config`. A `FAILED` line that says a write's outcome is unknown, or names what GitHub answered, may have been applied: check the pull request before posting again. In Claude Code the skill's grant covers the command's `--post` too, so the agent's question and the digest it posts with are what hold a post to the text you approved.
- Pull request: #3801

### audit-skill writes its report and a findings file in a temporary folder, and deploys code-review-core with it

- Level: minor, new status lines and output files of a shipped skill, and a new skill dependency. Before 1.0.0 a minor carries this.
- Contract: `audit-skill` `REPORT`, `audit-skill` `COMMIT`, `audit-skill` `FINDINGS`, `audit-skill` `NO_FINDINGS_FILE`, `audit-skill` `FAILED`, `deploy-meta/audit-skill.json`.
- User action: if `audit-skill` is among the skills you deploy, install `gh` 2.48.0 or newer, or update an older one, as "Installing the tools" in `docs/installation.md` says. Deploying `audit-skill` now deploys `ejryan89-code-review-core`, which requires `gh` 2.48.0 or newer. A missing or older `gh` does not stop the deployment:
  - Without `gh`, `python deploy.py` warns that selected skills use tools that are not installed, names `gh` as used by `audit-skill`, and deploys.
  - `python deploy.py check` lists `gh` as `MISSING`, or as `OUTDATED` when it is older than 2.48.0, as used by `audit-skill`, and still prints `Ready to deploy.` with exit status 0; `gh` is not needed to deploy.
  - `audit-skill` itself runs no `gh`, so an audit works without it.
  - An audit now writes `report.md`, and beside it `report.findings.json`, in a new owner-only folder under the temporary directory. In Claude Code it asks once to write the report, unless the session allows edits. It prints the commit it measured as `COMMIT <commit>`.
  - The findings file is a code-review reviewer result. Its `repository`, `review-document.local/skill-audit`, and its `pull_number`, 1, are placeholders; `head_sha` is the commit measured.
  - When the skill's folder has uncommitted or untracked files, lies in no checkout, or a finding names an untracked file, it prints `NO_FINDINGS_FILE <reason>` and writes only the report.
  - To audit a skill a pull request adds or changes, run the audit from a checkout of the pull request's branch.
  - Deploying `audit-skill` now also deploys `ejryan89-code-review-core` with its `code-review-reviewer` agent.
- Pull request: #3799

### prepare --runs ends RUNS <run list> pending=0 unread when it cannot read its run list

- Level: minor. A new ending of the `RUNS` line, a printed line, which "Versioning" in `docs/releasing.md` makes minor before 1.0.0.
- Contract: `review-prs` `RUNS`, `review-document` `RUNS`.
- User action: anything that reads a `prepare` call's `RUNS` line outside the skills should accept the `unread` ending, after the call's `FAILED` line, and prepare no more after it. It already ends the loop with `pending=0`.
- Pull request: #3791

### A file GitHub's files API gives no patch for counts as changed when its head blob or counts change

- Level: patch. The record format is unchanged, and the fingerprint of one kind of file changes meaning.
- Contract: in `docs/code-review-operations-contract.md`, `Patch fingerprint (record.review.patches.<path>)`.
- User action: none. The first re-review after the update counts each such file, a binary read from the files API included, as changed once, because a record from before fingerprinted it by its header alone, so its `auto` scope may choose a full review once. `record.review.patches.<path>.lines` now holds GitHub's `changes` count for a file whose patch GitHub leaves out, which the re-review scope's `full_lines` and `full_share` count, and which counts toward the change size the report's "No source read" note compares with `unread_source_lines` (since #4013 later in this release, that note prints on a change of any size). Anything that compares `record.review.patches` outside the skills should expect such a file's `sha256` to differ from an earlier record's.
- Pull request: #3791

### update-pr-dashboard no longer names a repository where you only replied to a review thread

- Level: patch. A defect fix that changes which repositories `UNTRACKED_REPOSITORY` lines name, and adds no argument, printed line, or exit code.
- Contract: `Tracker record (tracker)`, `update-pr-dashboard` `UNTRACKED_REPOSITORY`, `update-pr-dashboard` `UNTRACKED_CHECK_FAILED`.
- User action: none. A repository outside your set where you only replied to a review thread is no longer named as untracked. When the reviews that tell a reply from a review cannot be read, `collect` prints `UNTRACKED_CHECK_FAILED <reason>` and names no repository for that run.
- Pull request: #3790

### A review whose only blocking findings you flagged as wrong reads APPROVED_WITH_FLAGGED

- Level: minor, a new verdict value and record field, a `RECORDED` line with a new field, and a flag store version whose flags name their review. Before 1.0.0 a minor carries this.
- Contract: `review-prs` `RECORDED`, `review-document` `RECORDED`, and in `docs/code-review-operations-contract.md` `Record (record)`, whose `schema_version` this change raised to `3` (#4066 and #4116 later in this release raised it to `5`, the version this release writes), `Review (record.review)`, whose `verdict` adds `APPROVED_WITH_FLAGGED` and which adds `flagged`, `Flag store (flag-store)`, whose `schema_version` is now `3`, and `Flag (flag-store.flags[])`, which adds `review_sha256`.
- User action: an earlier release of these skills refuses the records this release writes, at `schema_version` `5` after #4066 and #4116 later in this release, so it cannot read an archive this release has reviewed into. Anything that parses a review record outside the skills accepts the `review.flagged` object and the verdict `APPROVED_WITH_FLAGGED`, which is not an approval to act on, and anything that parses the `RECORDED` line reads `flagged=<n>` before `addressed=<n>`; with #4116's `unverified=<n>` and #4066's `diff=<full|partial|unknown>`, the line reads `open=<n> unverified=<n> flagged=<n> addressed=<n> diff=<full|partial|unknown> <report>`, the report path last. To have a flagged finding set aside, flag it with the category `false-positive` or `incorrect-claim`, spelled exactly; a flag added before this update names no review, so it sets nothing aside: add it again with `flag-review-finding add`, then resolve the old one. Anything that reads the flag store outside the skills accepts `schema_version` `3` and each flag's `review_sha256`, and an earlier release of these skills cannot read the store once it is written as version 3.
- Pull request: #3785

### repo-cleanup takes `*` and `?` file name patterns in the regenerable files you add, and names every regenerable path it deleted with a worktree

- Level: minor. A configured variable and a `sweep` option accept a new form, a `REFUSED_ENTRY` gets a new reason, and the `REMOVED` line's last field names every path instead of the first five.
- Contract: `REPO_CLEANUP_REGENERABLE_FILES`, `repo-cleanup` `--regenerable-files`, `repo-cleanup` `REFUSED_ENTRY`, `repo-cleanup` `REMOVED`.
- User action: none. To add files whose names vary, such as Visual Studio's per-user `<Project>.csproj.user`, run `python deploy.py configure`, answer `REPO_CLEANUP_REGENERABLE_FILES` with a pattern such as `*.csproj.user`, and deploy again. A pattern matches a file's name alone, in its letter case, in any folder. It needs a part besides `*`, `?`, and dots, and may not hold a bracket. A refused pattern is printed as `REFUSED_ENTRY regenerable-files <entry> <reason>` and not used. A `REMOVED <path> <branch> deleted <n> regenerable paths: ...` line now names every path it deleted, where it named the first five and counted the rest.
- Pull request: #3782

### github-activity-report no longer counts a reply to a review thread as a review

- Level: patch. A defect fix that changes what two metrics count and the wording of their notes, and adds no argument, status line, or exit code.
- Contract: `github-activity-report` `prs_reviewed`, `github-activity-report` `reviews_submitted`.
- User action: none for a new report. A history file keeps the counts it recorded for closed months, replies included, since the report does not search a closed month again. To count such a month again, delete its rows from the file, or start a new history file; the next run then searches every month of its window.
- Pull request: #3783

### The reviewer guard refuses a read of a path the snapshot leaves out

- Level: patch. A defect fix at the reviewer guard that refuses more and changes no printed line or file.
- Contract: `docs/code-review-operations-contract.md`.
- User action: none. On Claude Code, a reviewer's Read, Grep, or Glob below the source snapshot may now name only a path its manifest holds, spelled exactly: a held or fetchable file, the manifest, or a folder on such a file's way, and so must the folders a pattern names before its first wildcard. Any other spelling is denied, and a snapshot manifest the guard cannot read denies every such call.
- Pull request: #3777

### update-pr-dashboard no longer takes a reply to a review thread as your review

- Level: patch. A defect fix that changes the section, status, and tracking of some pull requests, and adds no argument, printed line, or exit code.
- Contract: `Tracker record (tracker)`, `Tracker user review (tracker.user_reviews.<pull>)`.
- User action: none. On the next update, a pull request you only replied on is under To Review as `Open`. If you neither authored it nor were asked to review it, it is no longer on the dashboard at all. A pull request you replied on after reviewing it is placed and shown by your review, not by the reply.
- Pull request: #3773

### A size effort counts the lines of a file GitHub's files API gives no patch for

- Level: patch, a defect fix in a setting added in the release under way, plus one new `NOTE` text.
- Contract: `review-prs` `NOTE`, `docs/code-review-operations-contract.md` (`specialists-manifest.specialists[].size_effort`).
- User action: none. `size_effort` is new in this release (#3677); this change, made before release, has it count, on the files-API route (no `checkout_path`, a pull request over GitHub's diff limit), the added lines GitHub gives for a file whose patch GitHub leaves out toward `added_lines` and `new_file_lines`. Where GitHub gives no count, and the counted lines do not already pass a threshold the file could pass, the size effort applies and `prepare` prints `NOTE <selector> <id>'s size effort could not be judged: GitHub's files API gives neither the patch nor a count of the added lines of <paths>, so its size effort, <effort>, applies as if its threshold were passed`.
- Pull request: #3771

### github-activity-report saves a history per user and names every user who failed

- Level: minor. A behaviour change in what a failed run with a history leaves and prints: the history keeps the users that succeeded, and a run can print several `FAILED` lines. The exit code is still 1.
- Contract: `github-activity-report` `FAILED`.
- User action: none. With `--history`, each user's months are saved as soon as that user's searches succeed, and the run goes on past a user whose searches fail. It ends with a `FAILED <user>: <reason> [<kind>]` line for each user that failed, no table, and exit 1. Rerun with `--user` for only the users named and the same `--history`, then run the whole group for its table. A failure of the machine, the token, or the connection, `[prerequisite]`, `[execution]`, `[authentication]`, `[sso_partial]`, `[rate_limit]`, `[network]`, or `[timeout]`, stops the run at the user it hit, keeping the users saved before it; fix the cause and rerun the whole command. A history that cannot be written still stops the run with its `[history]` line; fix or move the file and rerun the whole command. Without a history, a group still stops at its first failed user.
- Pull request: #3770

### A cited path with one name after its root is checked, and the `..` limit is stated

- Level: patch. A defect fix that makes the audit check paths it skipped, and a documentation correction.
- Contract: none.
- User action: none. The memory audit now checks a cited path with one name after its root, such as `~/.zprofile` or `C:\x.md`, and reports it when it is missing. A relative `--repo`, `--memory-dir`, or `--root` holding `..` is read from the process's working directory, as before. From a folder you reached through a link, give an absolute path to name the folder beside the link.
- Pull request: #3772

### review-prs and update-pr-dashboard run their pipeline from the session's starting folder

- Level: patch. An instruction to the agent; no command, argument, printed line, exit code, or stored field changes.
- Contract: none.
- User action: none. Both skills now tell the agent to run every pipeline command from the folder the session started in and never `cd` into a repository's checkout, reaching a repository with `git -C <repo>`, an absolute path, or, in `review-prs`, `gh --repo`, so a review no longer loads a checkout's `CLAUDE.md` files and project memory into every reviewer because the agent changed folder between commands. A session started inside a checkout on purpose still gets `prepare`'s note about it. Neither skill's `allowed-tools` gains those commands, so they still ask for permission.
- Pull request: #3768


### A flag's rationale may cite supporting evidence

- Level: patch, an optional instruction to the agent that changes no contract.
- Contract: none.
- User action: none. When adding a flag, the agent may now include evidence in the rationale where it is available, such as the reviewer's instructions or the part of its output that shows the cause. A flag without evidence is accepted as before.
- Pull request: #3767

### The memory audit refuses a --repo or --user-dir that is not a folder

- Level: minor, a new refusal of an input that used to be accepted.
- Contract: `curate-agent-memory` `FAILED`.
- User action: name `--repo` and `--user-dir` by folders that exist. `memory_audit.py audit` now fails with `FAILED repository not found: <path>` or `FAILED user directory not found: <path>` for one with nothing there, and `FAILED repository <path> is not a folder` or `FAILED user directory <path> is not a folder` for one that is something else. Before, it reported no overlaps and every cited path missing.
- Pull request: #3759

### A case-colliding path in a pull request no longer fails its review

- Level: minor. A defect fix that adds a value to the snapshot manifest's `excluded_paths` reasons and to the coverage gaps, and turns a whole-review `FAILED` into a per-path coverage gap.
- Contract: `docs/code-review-operations-contract.md`, `review-prs` `FAILED`, `ejryan89-code-review-core` `EXCLUDED`, which `source-file` now prints as `EXCLUDED <path> name-collision` for a path the snapshot left out.
- User action: none. A pull request whose tree holds two paths a case-insensitive file system would merge, as a file or as a folder on their way, or a name that is another's Windows 8.3 short name, is now reviewed, on the checkout route's lazy snapshot as on the whole and tarball routes. Each path is judged where the snapshot writes it: a changed PDF's text is held apart from the PDF's own path and a binary file is written nowhere, so two PDFs that differ only in case are both kept, and of a binary file and a text file that differ only in case the binary one is left out as `binary` and the text one kept. Of two other spellings, the snapshot keeps the one git lists first and records each other as a `name-collision` exclusion, never written; on a lazy snapshot, an unchanged file's Windows 8.3 short name beside a changed long name is a `name-collision` too, where a whole snapshot keeps both. A pull request that changes a path left out is `INCOMPLETE`, with the path listed under "Not reviewed in full", and `update-pr-dashboard` shows that review as incomplete instead of offering the pull request again. `source-file` prints `EXCLUDED <path> name-collision` for such a path where it used to fail.
- Pull request: #3757

### A retried reviewer gets a prompt and result file of its own, and the reviewer check set aside is denied

- Level: minor: a fix that stops an unfinished review prepared before updating, which must be prepared again, where v0.15.0's contract stated the set-aside reviewer's write as a limit rather than promising the refusal. Before 1.0.0 a minor carries this.
- Contract: `docs/code-review-operations-contract.md`, whose row for a reviewer still writing drops its stated limit for a set-aside reviewer and states the retry's own files and the guard's denial; `review-prs` `RETRY` and `review-document` `RETRY`, which `check` prints naming the retry's own prompt file; `review-prs` `validate-result` and `check`, and `review-document` `validate-result` and `check`, whose reasons for a repository entrypoint's missing or unreadable result name no path.
- User action: none, unless a review prepared before updating is still unfinished: a `check` that sets one of its roles aside fails it, naming that the review be prepared again, so prepare such a review again. Start each `RETRY` from the prompt file its line names, as the skills now say. `validate-result` and `check` word a repository entrypoint's missing or unreadable result as a specialist's, `<id>: result file is missing`, `is not a file`, `is not valid JSON: <why>`, or `could not be read`, naming no path, where they used to print `Cannot read valid JSON from <path>: <why>`.
- Pull request: #3735

### prepare says when its run list could not be written

- Level: minor, an additive status-line form: the `RUNS` line gains an ` unwritten` ending a caller must read to end the prepare loop.
- Contract: `review-prs` `RUNS`, `review-document` `RUNS`, whose `RUNS <run list> pending=<n>` line, printed by `prepare`, ends `unwritten` when a write of the run list failed during the call.
- User action: anything that reads a `prepare` call's `RUNS` line outside the skills should accept the `unwritten` ending, after the call's `FAILED` line, and prepare no more after it, even while `pending` is above 0; the skills now stop there, report the `FAILED` line, and run `unfinalized`, which reports each pull request the list still holds as `UNPREPARED`.
- Pull request: #3735

### dotnet-dependencies prints a failed project's unread assets file before the answer it qualifies

- Level: patch, a defect fix to where a line prints and to what the skill tells the agent.
- Contract: `dotnet-dependencies` `UNREADABLE`, `dotnet-dependencies` `SDK_FAILED`.
- User action: none. A script that reads `ask_sdk.py`'s output by position finds the `UNREADABLE` line for a failed project's assets file right after that project's first `SDK_FAILED` line, no longer just before `SUMMARY`, and once for each failed project that shares the file, where it printed once in all.
- Pull request: #3742

### check, finalize, and the Copilot CLI host hold a review run's prompts and inputs to the hashes prepare recorded

- Level: minor: a stop asking for a review prepared before updating to be prepared again. v0.15.0's contract held reviewer files to `prepare`'s hashes in every dispatch mode, but prompts and inputs only in an inline run. Before 1.0.0 a minor carries this.
- Contract: `docs/code-review-operations-contract.md`, whose row for files changed after `prepare` now holds every prompt and input in every dispatch mode; `review-prs` `check` and `finalize`, and `review-document` `check` and `finalize`, which print `FAILED <run> <selector>: run files changed after prepare: <files>`, or `FAILED <run> <selector>: run.json records no hash of the files prepare wrote, as a run prepared before they were recorded, so the prompts its reviewers read cannot be checked; prepare the review again`.
- User action: prepare again any review prepared before updating: `check` and `finalize` refuse a run that records no `prepared`. `prepared` lies in `run.json`, which a reviewer outside the guard, such as a Codex subagent, could rewrite together with the files it hashes, as it can the `.accepted` digests; such a reviewer is bound by its prompt alone.
- Pull request: #3746

### update-pr-dashboard refuses a configuration inside a skills directory

- Level: patch, a fix that holds the dashboard's writes to the rule `review_config.py write` already keeps, as `skill_roots.py`'s contract promises.
- Contract: `update-pr-dashboard` `FAILED`.
- User action: if `override`, `repository`, or `update` now fails with `… is inside the skills directory …`, move the configuration outside every skills directory and name it with `--config` or `CODE_REVIEW_CONFIG`. The default configuration path is unaffected.
- Pull request: #3738

### Reads of a replaced configuration, state, store, claim, or record wait out Windows' hidden name

- Level: patch, a fix to a check's and a read's retry, with no change to any command, line, or exit code.
- Contract: `docs/code-review-operations-contract.md` (the replaced-read statement under Mutable files).
- User action: none.
- Pull request: #3738

### The memory audit refuses an --instructions file that is not there

- Level: minor, a new refusal of an input that used to be accepted.
- Contract: `curate-agent-memory` `FAILED`.
- User action: name each `--instructions` file by a path that exists. `memory_audit.py audit` now fails with `FAILED instruction file not found: <path>` for one with nothing there, a link to nothing included, rather than reporting no overlaps against it.
- Pull request: #3744

### resolve and skill-source take a --repo holding `..` by its text

- Level: patch, the documented reading now holds for every command.
- Contract: `curate-agent-memory` `--repo`, which `resolve` and `skill-source` now read by its text, as `audit` already did.
- User action: none. A `--repo` such as `<folder>/link/../proj` now names `<folder>/proj` in `resolve` and `skill-source`, as it already did in `audit`, rather than `proj` beside the folder the link leads to.
- Pull request: #3744

### The memory audit checks cited paths whose names hold `+`, `&`, or `%`

- Level: patch, more cited paths are checked.
- Contract: none.
- User action: none. A memory citing a missing `src/c++/a.cpp` or `docs/Q&A.md` is now reported as citing a missing path.
- Pull request: #3744

### repo-cleanup refuses a plan named through a link to its file

- Level: minor, a new refusal of a path that used to be read.
- Contract: `repo-cleanup` `FAILED`.
- User action: name a plan by the `PLAN` path the sweep printed. `delete-local`, `force-delete`, `remove-directory`, and `report` now fail with `FAILED <path> is a link or junction, which repo-cleanup never saves a plan as; name the file itself, at the path the sweep printed` (or `sweep record`) for a plan or record whose own name is a link, where such a name used to be read once and then left unreadable.
- Pull request: #3736

### repo-cleanup reads the default branch, branch tips, and fetched bases by their full ref names alone

- Level: patch, a lookalike ref no longer stands in for an absent one.
- Contract: `repo-cleanup` `FAILED`, whose reason for a failed ref lookup now reads `git lookup of <ref> failed in <repository>: <reason>`.
- User action: none. A branch or tag named like an absent ref, such as `refs/heads/main` or `main/x`, no longer counts as the default branch, a branch's tip, or a fetched base, so a branch only such a ref holds is kept and reported. A git failure while looking up a ref is now named `git lookup of <ref> failed in <repository>: <reason>`, where it was `git rev-parse failed in <repository>: <reason>`.
- Pull request: #3736

### The worktree listing names a Git older than 2.36

- Level: patch, a bare usage error becomes a named reason.
- Contract: `repo-cleanup` `FAILED`, whose reason on Git 2.31 to 2.35 now reads `git worktree list -z needs Git 2.36 or newer; found <version>`.
- User action: on Git 2.31 to 2.35, update Git to use repo-cleanup or `tools/worktrees.py list`. Both stop as before, now with `git worktree list -z needs Git 2.36 or newer; found <version>`.
- Pull request: #3736

### audit-ai-config reads a CLAUDE.md import as Claude Code does

- Level: patch, a defect fix to what the audit reads; no exit code or result changes.
- Contract: `audit-ai-config` `FINDING`.
- User action: none. Expect the `claude-memory` findings to change. `@docs/c++.md`, `@docs/notes(v2).md`, and `@Design\ Docs/api-conventions.md` are read whole. An import followed by a comma, or by a period on macOS and Linux, as in `See @docs/guide.md, then`, is a WARNING that ends `; Claude Code reads an import to the next space a backslash does not escape, so the ',' it ends with is part of its path`: move the punctuation away, or put a space before it, if you meant the import to load. An import whose path holds a control character or a line separator is a WARNING that ends `names a path holding a control character or a line separator, so it was not examined and whether it loads is unknown`.
- Pull request: #3732

### A frontmatter `#` after a blank other than a space or a tab is refused, not read as a comment

- Level: minor, a defect fix that fails closed where the reader failed open, and can refuse frontmatter it read before. Before 1.0.0 a minor carries this.
- Contract: `frontmatter.FrontmatterError`, which now refuses such a line with "a `#` after a blank YAML reads as text, not a comment, is not supported".
- User action: none for frontmatter written with spaces and tabs. A skill or agent whose frontmatter has a line where a `#` follows U+00A0, U+3000, or another Unicode space, a line after a quoted value's closing quote included, is now refused when that key is read: replace the blank with a space, or quote the value, as YAML would read it as text anyway. audit-ai-config now reports such a line in a Copilot skill's frontmatter as an ERROR, and reads a value that opens with such a blank, as `description:\u00a0# x`, as the text YAML reads, where it read as empty.
- Pull request: #3727

### Copilot CLI on Windows falls back to Windows PowerShell 5.1, and a parent folder's `.github/skills/` can hide a deployed skill

- Level: patch. A documentation correction: `docs/installation.md` and `docs/copilot-support.md` now match Copilot CLI's own documentation.
- Contract: none.
- User action: none. On Windows, GitHub Copilot CLI no longer needs PowerShell 6 or newer: it uses PowerShell 7 (`pwsh`) and falls back to Windows PowerShell 5.1 when `pwsh` is not installed. PowerShell 7 is still needed on Linux and macOS, for the validation suite, and for `audit-skill` on a skill with PowerShell scripts. Copilot CLI also reads a parent directory's `.github/skills/` after the repository's own `.github/skills/`, `.agents/skills/`, and `.claude/skills/` and before the personal folders, so a same-named skill there hides the deployed adapter in a session started below that directory; rename or remove that skill if a deployed skill is missing in such a session.
- Pull request: #3726


### prepare names a base that moved, keeps unrecorded pull requests pending, and always prints its RUNS line once the list exists

- Level: patch, fixes to a refusal's wording and to what a stopped call leaves in the run list.
- Contract: `review-prs` `prepare` and `review-document` `prepare`, whose `FAILED` line gains the `FAILED <selector> <type>: <message>` and `FAILED interrupted` forms, each followed by the `RUNS` line, still the last.
- User action: none. A base that moves while preparing is refused as `<selector> changed while it was being prepared (base <old> is now <new>); run prepare again`, where it used to name the unchanged head. A `prepare` that fails or is stopped part way leaves every pull request it did not record pending in the run list, so `unfinalized` reports it as `UNPREPARED` instead of `ALL_FINALIZED`. Its `FAILED` line is followed by its `RUNS <run list> pending=<n>` line, still the last, counting what the list on disk holds; an interruption prints `FAILED interrupted` before it and exits 130. The runs it prepared and did not record are removed. A pull request whose preparation raises an unexpected error fails alone, as `FAILED <selector> <type>: <message>`, instead of ending the call.
- Pull request: #3725

### finalize records the result check accepted, not the file as it stands later

- Level: patch, a fix: a reviewer still writing after `check` no longer fails the review.
- Contract: `docs/code-review-operations-contract.md`, whose threat model gains the row for the copy `check` keeps and the reviewer guard that holds it; `review-prs` `check` and `finalize`, and `review-document` `check` and `finalize`, whose `RETRY` gains a reason for a result that appeared while `check` ran and whose `finalize` refuses a changed or missing accepted copy and a role `check` accepted no result of.
- User action: none. `check` copies each reviewer result to `<result file>.accepted` and judges the copy, and `finalize` records the copies. A result a reviewer changes after `check` accepted it is left out for the one `check` accepted. An inline run makes no copy, and its sealed results are recorded. A result that appears after `check` looked for it is set aside with `RETRY ... result file appeared while check ran, after it looked for one; rerun the role`. `run.json` gains `accepted`, the SHA-256 of each copy. `finalize` fails with `<selector> <role>: <copy>, the copy of its result check accepted, changed or is gone since check; run check again` when a copy no longer matches it, and with `<selector> <role>: check has accepted no result of this role; run check, and rerun the role for any RETRY it prints` for a role `check` set aside or never accepted: run `check` again, and rerun each role it prints a `RETRY` for.
- Pull request: #3725

### The hub guard refuses PowerShell's `--%` before a program it reads, and a module's command by the module's name

- Level: patch, fail-closed fixes to the guard's refusals in an opted-in clone.
- Contract: none.
- User action: none. In a clone with `coding-agent-skills.hubGuard` on, write the words after git, `gh`, a wrapper, a shell, or `pwsh` without `--%`. `bin\tool.exe; git commit -m x` and `tools\build; git commit -m x` are now refused from a worktree: run the git write in a command of its own, and write a program in a folder as `.\<folder>\<program>` or `<folder>/<program>`. A write into a folder the guard protects is also refused under a spelling Unicode case folding takes to that folder's name, such as a long s (`ſ`) for `s`, which APFS opens as the same folder.
- Pull request: #3719

### audit-skill reads a Bash program it cannot read, a glob or brace word, or a quoted compound assignment as one that may run git

- Level: minor, a defect fix that fails closed where the readers failed open, and can add a runtime need or a refusal an audit or validation reported none for. Before 1.0.0 a minor carries this.
- Contract: `audit-skill` `RUNTIME_NEEDS`, `command_wrappers.REFUSED_BUILTINS`, `command_wrappers.builtin_refusal`, `bash_syntax.settled_text`, `bash_syntax.command_words`.
- User action: none. In a skill source tree, audit-skill now prints `RUNTIME_NEEDS sandbox-network git <value>` for a Bash script that runs a command whose program it cannot read, such as `timeout --sig TERM 5 git push`, `source lib.sh`, or `env "$tool" push`. It does the same for a git subcommand or program that is an unquoted glob or brace expansion, such as `git {push,x}`, `git pu?h`, or `{git,x} push`, and for a declaration whose quoted value spells a compound assignment holding a substitution or a parameter expansion, such as `declare -a a='($(x) 1)'`. The rule is whether the value, after its `(`, holds anything Bash expands again when it reads the value as an array's words: a command or process substitution, a `${ }` expansion, or a parameter, whose value may itself hold a substitution, as `v='$(x)'; declare -a a="($v)"` runs `x`. So `local pat="($prefix)"` is refused, while `local re='(^|/)x$'` and `readonly PATTERN='(feat|fix)'`, which hold none, are read as before. A skill's own scripts holding such a declaration, or naming a program by a glob or brace expansion, now fail this repository's command policy; quote the word, or write the array unquoted, as `declare -a a=($(x) 1)`.
- Pull request: #3723

### A command importing the code-review guard, and repo-cleanup, run where no temporary directory is usable

- Level: patch, a traceback becomes a command's own result.
- Contract: `repo-cleanup` `FAILED`, which gains `FAILED cannot find the seals folder: <reason>; set TMPDIR to a folder you can write`.
- User action: none. Where no temporary directory can be written, `review_pipeline.py`, `review_source.py`, and the other commands that import the reviewer guard, and `repo_cleanup.py`, now start, so `--help` prints its usage. A command that needs the folder ends with its `FAILED` line, such as repo-cleanup's `FAILED cannot find the seals folder: <reason>; set TMPDIR to a folder you can write`, and the reviewer guard denies a reviewer whose claims folder cannot be found with `the reviewer claims folder cannot be found: <reason>; set TMPDIR to a folder you can write`.
- Pull request: #3718

### A flag store, configuration, or insights report inside a skills directory is refused

- Level: minor, new refusals of paths that used to be accepted.
- Contract: `docs/code-review-operations-contract.md`, whose `archive_root`, `local_mirror_root`, `summary_root`, and `dashboard_file` rows and review state paragraph now say each must lie outside every skills directory; `flag-review-finding` `FAILED`, `review-insights` `FAILED`, and `review-prs` `FAILED`, each of which gains the refusal of a path inside a skills directory.
- User action: move anything you keep inside `~/.claude/skills`, `~/.agents/skills`, or the skills directory the suite runs from. Name a flag store outside them (`--store`, `CODE_REVIEW_FLAGS`), or `flag-review-finding` `add`, `edit`, and `resolve` fail with `FAILED <path> is inside the skills directory <root>; name a flag store outside every skills directory`. Point `archive_root`, `local_mirror_root`, `summary_root`, and `dashboard_file` outside them, or loading the configuration fails with `FAILED <field> <path> is inside the skills directory <root>; configure another`. `review_config.py write --output` inside one fails with `FAILED <path> is inside the skills directory <root>; write the configuration outside every skills directory`. review-insights' `synthesize`, `decide`, and `decide-custom` refuse a `--report` inside one with `FAILED <path> is inside the skills directory <root>; pass the insights.json a report printed`. `review_pipeline.py advance` refuses a `CODE_REVIEW_STATE` inside one with `FAILED <path> is inside the skills directory <root>; name a review state outside every skills directory`.
- Pull request: #3718

### Dashboard markers match only as whole lines

- Level: minor. Matching markers as whole lines keeps the contract's "the line that opens the owned section", but the refusal of a marker a rendered line equals is new: v0.15.0's contract asked only for a trimmed, non-empty single line, and the refusal's line names no step. Before 1.0.0 a minor carries this.
- Contract: `docs/code-review-operations-contract.md` (under Formats, `config.dashboard`'s `start_marker` and `end_marker`: matched as whole lines, and a marker a rendered line equals refused), `update-pr-dashboard` `FAILED`.
- User action: if `update` now fails with `Dashboard must contain exactly one marker pair: one line holding only the start marker and one holding only the end marker`, put each marker on a line of its own, with nothing before or after it on that line. If it fails with `The rendered section holds a line equal to a dashboard marker`, choose markers that no line the tracker writes equals. The default markers are unaffected.
- Pull request: #3717

### update-pr-dashboard collect fails only the repository whose archive cannot be read

- Level: patch, a fix that brings `collect` to the per-repository lines it already promised.
- Contract: `update-pr-dashboard` `REPOSITORY_FAILED`.
- User action: none.
- Pull request: #3717

### update-pr-dashboard's reads wait out a replace on Windows

- Level: patch, a fix to a read's retry with no change to any command, line, or exit code.
- Contract: `docs/code-review-operations-contract.md` (the replaced-read statement under Mutable files, which now names the dashboard, tracker record and configuration reads).
- User action: none.
- Pull request: #3717

### Reviewers are given per-language guidance for the files a pull request changes

- Level: minor, a new behavior of the generic reviewer, a new configuration key, a new manifest key, and new keys a record's adapter hashes may hold. Nothing already configured is refused.
- Contract: `docs/code-review-operations-contract.md` (`config.language_guidance_root`, `specialists-manifest.language_guidance`, the new `language-map` format, and the `suite:language/<name>` and `private:language/<name>` keys of `record.review.adapter.source_hashes`).
- User action: none. A generic-scope review now embeds the suite's TypeScript and JavaScript, Python, or C# guidance in the reviewer's prompt when the pull request changes such a file, and its record's `adapter.source_hashes` names each embedded file as `suite:language/<name>`. To give a repository's specialists the same guidance, list the languages in its manifest, as in `"language_guidance": ["suite:typescript"]`. To add a machine's own languages to generic-scope reviews, set `language_guidance_root` to a folder holding a `languages.json` and its guidance files in the suite's layout; a folder that cannot be read fails the review. Every reviewer prompt now lists each changed file as a JSON string. A configuration whose absolute path holds a NUL character, which no file system names, is now refused when it loads, naming the key.
- Pull request: #3710

### audit-skill reads a PowerShell program named at run time, or a function defined outside the top level, as one that may run git

- Level: minor, a defect fix that fails closed where the reader failed open, and can add a runtime need an audit reported none for. Before 1.0.0 a minor carries this.
- Contract: `audit-skill` `RUNTIME_NEEDS`.
- User action: none. In a skill source tree, audit-skill now prints `RUNTIME_NEEDS sandbox-network` for a skill whose PowerShell script runs a command whose program only running names, such as `& $git push` or `\Invoke-Expression '...'`, where it used to read nothing. This includes a script block run in place, `& { ... }` or `. { ... }`, which it now reports as possibly needing network where it reported nothing before. It does the same for a call to a program the script also defines as a function where pwsh would not run that function: after the call, in a branch, in a script block, in another function, in another named block or in `dynamicparam`, for a call in a `trap`, a class's method, or a script block handed to a cmdlet, and for a program `Start-Process` starts or `Get-Command -CommandType` names. A function defined at the script's top level before the call, in the same named block, is still the script's own.
- Pull request: #3698

### A replaced or removed copy holding Python bytecode or macOS sidecars is kept as a backup, with a warning

- Level: minor, a new output line and a kept backup where the run used to delete the copy, which fixes a loss of the user's files.
- Contract: none.
- User action: none. When a deployment adopts, updates, removes, or renames a skill whose folder holds `*.pyc` files, a `__pycache__` folder, or macOS `._<name>` sidecars, the previous copy is now kept in `.backups/<run-id>/<name>`, listed under `BACKED UP`, with `WARNING: <name>'s previous copy holds <file>, which the deployer's comparison leaves out, so it was kept at .backups/<run-id>/<name> instead of being deleted.`, and a recovery that finishes such a run prints `Preserved backup: <name> -> .backups/<run-id>/<name>`. Delete the backup once you have checked it. Such an adoption is reported as `identical but for files the comparison leaves out, previous copy backed up` instead of `byte-identical`. The dry run and the deployment's `UPDATE`, `REMOVE`, and `RENAME` lines for such a skill add `holds files the comparison leaves out, previous copy backed up`. A runtime adapter whose own folder alone holds such files keeps its own line naming `previous copy backed up` in the dry run and the deployment, as `docs/installation.md` says (#4214). A rollback of a run that fails before its commit is not covered by this check; #3809 later in this release makes such a rollback keep the installed copy and stop, as its own entry says.
- Pull request: #3700

### `deploy.py check` names both Codex sandbox settings Windows needs

- Level: patch, a corrected remedy on an existing line.
- Contract: none.
- User action: none. On Windows, the `codex sandbox` line's `UNUSABLE` remedy now reads `set [features] prefer_mxc = true with [windows] sandbox = "elevated" as its fallback in ~/.codex/config.toml`, the settings "Windows sandbox mode" in `docs/codex-support.md` gives. A machine set from the earlier wording with `prefer_mxc` alone has no sandbox where MXC is unavailable: add `[windows] sandbox = "elevated"`.
- Pull request: #3700

### audit-skill reads a shell exit given a variable, an exit call a value chooses, and a negative exit code as unread or as the code it is

- Level: patch, a defect fix that fails closed where the reader failed open, with no new printed word or argument.
- Contract: `audit-skill` `EXIT_UNREAD`.
- User action: none. audit-skill now prints `EXIT_UNREAD` rather than `EXIT_MISMATCH` for a stated exit code in more cases, for you to check by hand:
  - a Bash or PowerShell exit given a variable, an expression, or anything but plain digits, as `exit "$rc"` or `exit $rc`;
  - a Python exit call whose function an `or`, an if-expression, `:=`, or a subscript chooses;
  - an exit off the script's own class or object, as `sys.exit(Codes.STALE)`.

  A negative literal exit, as `sys.exit(-1)`, is now listed as the code it is.
- Pull request: #3699

### audit-skill reads web-fetch as a built-in subagent and counts a trigger scenario's unserved requests as near misses

- Level: patch, two defect fixes that make the inventory agree with Claude Code's page and with the skill evaluator.
- Contract: `audit-skill` `AGENT_UNDEFINED`, `audit-skill` `TRIGGER_SCENARIO`, `audit-skill` `TRIGGER_SCENARIO_UNREADABLE`.
- User action: none. A skill that starts Claude Code's built-in `web-fetch` subagent no longer draws `AGENT_UNDEFINED`. `TRIGGER_SCENARIO <path> <requests> <near misses>` counts the scenario's `unserved` requests among its near misses, as the evaluator runs them, and an `unserved` that is not a list prints `TRIGGER_SCENARIO_UNREADABLE <path> its unserved is not a list`.
- Pull request: #3705

### A specialists manifest can give added source files a design pass by the generic reviewer

- Level: minor, an addition: a new optional manifest key, which an earlier release refuses as an unknown field, and a new `validate-reviewer` status line.
- Contract: `docs/code-review-operations-contract.md`, its specialists manifest's `design_pass`; `ejryan89-code-review-core` `DESIGN`, the line `validate-reviewer` prints.
- User action: none. To use it, give a specialists manifest `"design_pass": {"include": ["<regex>"], "exclude": ["<regex>"]}`. Each file a pull request adds whose path `include` matches and `exclude` does not then goes to the generic reviewer too, for a design and ownership review. `validate-reviewer` prints `DESIGN files=<n>` for how many a pull adds.
- Pull request: #3690

### Reviewers are given the head's CI results and account for each failing run

- Level: minor, an addition before 1.0.0: a new reviewer input, a result field each reviewer of a head with failing check runs must give, and new record fields an earlier release refuses to read.
- Contract: `docs/code-review-operations-contract.md`: its request's `pull_request.ci`, its specialist result's `ci_dispositions`, its record's `pull_request.ci` and `ci_dispositions`, and its fixture pull request's `check_runs`; and `skills/ejryan89-code-review-core/references/review-adapter.schema.json`, its adapter result's `ci_dispositions`.
- User action: none. Each review now reads the head's check runs through `gh` (one page of runs, plus the annotations of up to 10 failing runs), so the account `gh` uses needs read access to checks, as GitHub's default token has. A read GitHub refuses is reported to the reviewers as unread and does not stop the review. A repository's own entrypoint reviewer is given no CI results.
- Pull request: #3686

### A specialist can start at a higher effort for a large change, and each record names the effort its reviewers ran at

- Level: minor, an addition: a new optional manifest key and a new optional record field, which an earlier release refuses to read.
- Contract: `docs/code-review-operations-contract.md`, its specialists manifest's `size_effort` and its record's `review.reviewers[].effort`; `review-prs` `NOTE`, for the note that a size effort was left out.
- User action: none. To use it, give a specialist in a specialists manifest `"size_effort": {"added_lines": <n>, "new_file_lines": <n>, "effort": "<effort>"}` with at least one threshold and an effort above its own `effort`. A size effort raises only an effort the specialist or `reviewer_effort` names; with neither, `prepare` and `validate-reviewer` print a `NOTE` that it was left out and the reviewer keeps the session's effort. A record written by this release names each reviewer's `effort` where the run started it at one, and the report shows it beside the model.
- Pull request: #3677

### The main channel no longer replaces a pin you make while an update runs

- Level: minor, a new deployer flag, `--unpin-release`, which the update passes in place of `--unpin` over its own release pin; additive, and it asks nothing of you.
- Contract: `deploy.py --unpin-release`, `update-coding-agent-skills` `DEPLOY_PINNED`. `deploy.py --all --unpin-release` replaces update-coding-agent-skills' own release pin, the one whose ref is `refs/tags/<a release tag naming its commit>`, and refuses any other pin as a run without `--unpin` does; it cannot be combined with `--at`, `--unpin`, or `--migrate-from` (exit 2). On the main channel, a pin you make with `deploy.py --at` after the update's `check` named its own pin now ends the update with `DEPLOY_PINNED <ref> <commit>`, where it used to be replaced.
- User action: none. To update past a pin the update stops at, rerun it with `--unpin`, as before.
- Pull request: #3678

### Update failure lines name an empty answer and the no-main step

- Level: patch, failure wording; no new refusal.
- Contract: `update-coding-agent-skills` `FAILED`. A Python helper that printed nothing is named in the reason (`release_tags.py printed nothing`, `release_tags.py exited <code> and printed nothing`, `remote_refs.py printed nothing`, `remote_refs.py exited <code> and printed nothing`, `private_folder.py printed nothing`, `private_folder.py exited <code> and printed nothing on stdout`), where the reason used to be empty or the interpreter's stderr. The stop `FAILED cannot read the pin with main's deploy.py: the clone has neither refs/heads/main nor refs/remotes/origin/main` now ends with `; run 'git fetch origin' in the clone, whose origin must be the repository it was cloned from, then retry`. A helper's stderr on a run that succeeded is no longer read as part of its answer.
- User action: none, unless the update stops with the no-main line. Then run `git fetch origin` in the clone and retry, as the line says.
- Pull request: #3678

### repo-cleanup deletes a `.coverage` file with a worktree, and a new setting adds other regenerable files

- Level: minor, a new shipped list entry, a new optional configured variable, and a new `sweep` option.
- Contract: `REPO_CLEANUP_REGENERABLE_FILES`, `deploy-meta/repo-cleanup.json`, `repo-cleanup` `--regenerable-files`, `repo-cleanup` `ADDED`, `repo-cleanup` `REFUSED_ENTRY`.
- User action: none to keep the other lists. A worktree whose branch's pull request merged or closed, and whose only ignored paths are regenerable, is now removed when they include an untracked plain `.coverage` file, and the summary names it. `configure` now also asks for `REPO_CLEANUP_REGENERABLE_FILES`, after `REPO_CLEANUP_REGENERABLE`; Enter at that prompt leaves it empty, which means no files beyond the shipped `.coverage`, and a configuration saved before it existed takes that empty value with no change. To add files such as `coverage.xml` or `.DS_Store`, answer it with their names separated by spaces and deploy again. The sweep prints each one it used as `ADDED regenerable-files <name>` and each it refused as `REFUSED_ENTRY regenerable-files <name> <reason>`.
- Pull request: #3679

## v0.15.0

Level: minor.

### audit-skill stops on a PowerShell script that names a form that may define an alias or a parameter default

- Level: minor, a defect fix that fails closed where the reader failed open, and a new stop no document promised, which a mere mention of such a form triggers too. Before 1.0.0 a minor carries this.
- Contract: `audit-skill` `FAILED`.
- User action: none. A skill whose PowerShell script calls `Set-Alias`, `New-Alias`, or `Import-Alias`, maps a drive onto the Alias or Function provider, names the `alias:` or `function:` drive, `$PSDefaultParameterValues`, or a command lookup action, now stops audit-skill with `FAILED cannot read a PowerShell script's commands: ...` naming the form and its text. A read stops it too, such as `Test-Path Function:\X`, as does a mere mention, such as a message holding `function:name`. A cmdlet called by its module-qualified name, such as `Microsoft.PowerShell.Utility\Invoke-Expression`, is now read as the cmdlet, so the git it runs counts toward the skill's runtime needs.
- Pull request: #3632

### audit-skill reads valid Python with a long chain, and reports a deploy-meta entry it cannot examine as unreadable plugins

- Level: patch, a fix of two defects that existed only within this release, and the wording of a refusal v0.14.0 printed.
- Contract: none.
- User action: none. audit-skill's inventory reads a script with a `+` or `elif` chain of a hundred or more links, which only within this release, since #2856, it refused as `not valid Python`; it fails only on one whose syntax tree nests past 200 levels, as `cannot read <script>: Python that nests deeper than the reader follows`. A `deploy-meta/` entry or folder it cannot examine, such as a link to itself, prints `PLUGINS_UNREADABLE <reason>` and the inventory goes on, where only within this release, since #2909, it ended in `FAILED`. Shared readers that refuse a tree past that limit say `nests deeper than the reader follows`, where v0.14.0 said `nests deeper than the Python parser can read`.
- Pull request: #3631

### The update reads deploy.py from main's tree, so a branch without one no longer stops it

- Level: patch, a defect fix that changes the reasons on `FAILED` lines, adds none, and changes no argument or exit code.
- Contract: `update-coding-agent-skills` `FAILED`.
- User action: none. A clone left on a branch without `deploy.py`, such as an orphan branch of documents, is now updated and switched to `main` like any other. `FAILED no deploy.py in <clone>` and `FAILED deploy.py in <clone> ...` are replaced by:
  - `FAILED no deploy.py at the root of <ref> in <clone>`;
  - `FAILED deploy.py at the root of <ref> in <clone> is not a file: git holds a <type> there, mode <mode>`;
  - `FAILED cannot read deploy.py at the root of <ref> in <clone>: <reason>`.

  `<ref>` is `refs/heads/main`, or `refs/remotes/origin/main` without a local main or after the fetch. A path that is not a repository now gets `FAILED cannot read <path> as a git repository: <reason>`, and a folder inside a clone gets `FAILED <path> is the folder <prefix> inside a clone, not the clone's top folder`, where both were refused as lacking `deploy.py`.
- Pull request: #3630

### dotnet-format refuses a FILE_LIST that is not a regular file

- Level: patch, a fix: the refusal is the `FAILED <reason>` line `run_dotnet_format.py` and `csharp_layout.py` already print, with a new reason that names the `resolve` step whose list the skill passes on.
- Contract: `dotnet-format` `FAILED`.
- User action: none. A `--file-list` or `--include-file` path that is not a regular file, such as a folder or a pipe, now ends in `FAILED <path> is not a file, as resolve writes a FILE_LIST` before anything opens it, where a pipe could leave the command waiting. Pass the path `resolve` printed on its `FILE_LIST` line.
- Pull request: #3629

### A read of a review run's run.json waits out a replace on Windows

- Level: patch, a fix to a read's retry with no change to any command, line, or exit code.
- Contract: none.
- User action: none. On Windows, a review whose reviewer guard or pipeline step read `run.json` while another step replaced it no longer fails with "could not be read", and a reviewer's `source-search` or `source-file` no longer fails with "holds no run.json file", for a file that was there throughout.
- Pull request: #3586

### The hub guard reads a module-qualified PowerShell command as the command it names

- Level: patch, a fix to the guard's reading in an opted-in clone; no shipped skill or deployer contract changes.
- Contract: none.
- User action: none. In a clone with `coding-agent-skills.hubGuard` on, `Microsoft.PowerShell.Management\Set-Location '<hub>'; git commit -m x` is now refused from a worktree, as the bare `Set-Location` form is.
- Pull request: #3581

### github-activity-report and review-document refuse a history or recorded report they cannot trust

- Level: minor, new refusals no document promised, with a line and kind each skill already prints (`[history]`, and review-document's `FAILED` and `UNREPORTED` lines) and a new reason that names no step.
- Contract: none.
- User action: none. A `--history` path that holds a named pipe, socket, or device now ends the run with `FAILED History file <path> cannot be read: not a file [history]` before GitHub is asked anything; name a regular file. A report or record edited after finalize wrote it is no longer copied; run the review again to get a report `report` copies.
- Pull request: #3577

### The hub guard reads a chain inside a PowerShell expression, and a file tool's refusal from the hub names its target

- Level: patch, a fix to the guard's reading and refusal wording in an opted-in clone; no shipped skill or deployer contract changes.
- Contract: none.
- User action: none. In a clone with `coding-agent-skills.hubGuard` on, a PowerShell command such as `Write-Output $(git status && git commit -m x)` is now refused from the hub, `Set-Location <hub> && Write-Output $(git commit -m x)` from anywhere, and `Set-Location <hub> | ForEach-Object { git commit -m x }` while a hub is in view; and an `Edit`, `Write`, or `NotebookEdit` refused from the hub says which file and, where git cannot read its checkout, to repair that checkout.
- Pull request: #3574

### local_checks.py prints a RUN command that repeats its run in Bash

- Level: patch, a fix of a repository skill's printed line, which existed only within this release, after #3511; nothing is asked of a user.
- Contract: none.
- User action: none. Each run's `RUN` line prints, quoted for Bash, the command and the variables the run is given (`GITHUB_BASE_REF`, `VALIDATION_MYPY_PLATFORM`), so it repeats that run exactly.
- Pull request: #3576

### --counts refuses a milestone listing that moved while it was read

- Level: patch, a defect fix in a repository tool, with no contract change.
- Contract: none.
- User action: none for a user who deploys. A maintainer whose `python tools/release_notes.py vX.Y.Z --counts` prints `ERROR: the listing of milestone vX.Y.Z gives #N more than once, ...` or `ERROR: two listings of milestone vX.Y.Z differ in #N, ...` runs it again once no issue is moving on or off the milestone.
- Pull request: #3575

### Code spans inside a code block are read as the block's text

- Level: patch, since it fixes how existing readers place a code span and adds or renames nothing.
- Contract: none.
- User action: none. A guidance file or memory that shows a path in a code example stops getting reports for it. A contributor who declares a revert writes the declaration in prose, not in a code block.
- Pull request: #3571

### The deployment lock leaves anything but its own kind of file or folder in its place

- Level: patch, a defect fix that refuses where a run deleted something it did not make.
- Contract: none.
- User action: none. A deployment and a dry run stop with `ERROR: The deployment lock's record <path> is not a folder.` (or `is a link, not the folder the deployer makes.`) when something other than a folder is at `~/.claude/deployer/.deploy.lock.d`, and both stop with `ERROR: The deployment lock's file <path> is not a regular file.` (or `is a link, not the regular file the deployer makes.`) when anything but a regular file, a link included, is at `~/.claude/deployer/.deploy.lock`, where a deployment refused a link to nothing with `ERROR: Could not open the deployment lock: <path>: a symbolic link to nothing is in the lock file's place; remove it` while a dry run passed it, a deployment deleted a FIFO there, and a deployment took a link to a file and removed the link at its end. Move it out of the way once you know what it is, and rerun.
- Pull request: #3570

### A configuration's tracker record is named after the file its folder opens, and one not named `<name>.json` keeps it under its whole file name

- Level: minor, a change that would be major later: configurations sharing a stem shared one record, and one given in another case could split one, and the fix moves the tracker record of some configurations with no automatic migration, so their next update starts a new record.
- Contract: `docs/code-review-operations-contract.md` (under Formats, the Tracker record (`tracker`) location: named after the file as its folder opens it, `<file name>-tracker.json` beside a configuration whose name is not `<name>.json`, and a configuration where the record goes refused).
- User action: none, unless your code-review configuration's record moves: a configuration file named other than `config.json` or `<name>.json`, such as `review.cfg`, or a configuration path that is a link to one; or, on a file system that folds case (macOS, Windows), a configuration stored or given as `config.json` in another case, such as `Config.json`; or, on one that keeps case, a configuration whose `.json` suffix is in another case, such as `work.JSON`. Then run one update before your next `override --set` or `review-arguments`, which are refused until the new record exists; the old record beside it is no longer read for that configuration and can be deleted. That first update starts from no record, so it names no review as stale since the last update and records each of your reviews' bases afresh, as the first update after the review was written would. A configuration file named as a record, such as `work.tracker.json` beside `work.json`, now makes `work.json`'s commands fail with `FAILED <record> holds a code-review configuration, not a tracker record: ...`; rename it.
- Pull request: #3568

### Tagging checks the release notes for their section, its level, and the line `--counts` prints

- Level: patch, a change to the maintainer's release procedure and a repository tool, with no contract change.
- Contract: none.
- User action: none for a user who deploys. A maintainer cutting a release writes the notes first, with the line `python tools/release_notes.py vX.Y.Z --counts` prints on a line of its own below the level. They then run `python tools/release_notes.py vX.Y.Z --check --notes '<file>'` and tag once it prints `CURRENT`. The notes' section must hold the committed section's `Level:` line as written. A `NOTES_INCOMPLETE` line names what the notes lack. A script that runs `--check` without `--notes` now stops with a usage error until it passes the notes file.
- Pull request: #3537

### audit-skill reads a subagent's type and relayed setting from code spans by whole backtick runs

- Level: patch, a fix to what it reads.
- Contract: `audit-skill` `AGENT`, `audit-skill` `AGENT_TOOLS`, `audit-skill` `AGENT_MODEL`, `audit-skill` `AGENT_CLAUDE_MD`, `audit-skill` `AGENT_HOOK`, `audit-skill` `AGENT_UNREADABLE`, `audit-skill` `AGENT_UNDEFINED`, `audit-skill` `AGENT_UNDECLARED`, `audit-skill` `UNGUARDED_SUBAGENT`, `audit-skill` `PINNED_SUBAGENT`, `audit-skill` `SUBAGENT_MODEL`, `audit-skill` `SUBAGENT_EFFORT`.
- User action: none.
- A subagent type a delegation line names in a code span of two or more backticks, as `` of type ``reviewer`` ``, is now read.
- A name inside a larger span, as ``` ``run type `reviewer` now`` ```, is no longer taken for one. So the lines about that agent, its `AGENT`, `AGENT_TOOLS`, `AGENT_MODEL`, `AGENT_CLAUDE_MD`, `AGENT_HOOK`, `AGENT_UNREADABLE`, and `PINNED_SUBAGENT` lines among them, are no longer printed for it.
- A printed line's value is relayed only when its span's first word is the status word, so ``` ``run `MODEL` here`` ``` relays nothing.
- A single-backtick span that opens with a status word and holds a sentence's end is now read whole, so its setting is relayed: ``Start its subagent on the `EFFORT x. Then` effort.`` now gives a `SUBAGENT_EFFORT` line, where it gave none before.
- Every skill in this repository, and every skill folder under `tests/fixtures/`, audits the same as before.
- Pull request: #3535

### update-coding-agent-skills, the code-review pipeline, audit-ai-config, and the deployer name the reason a failure gave

- Level: patch, refusal and message wording only; no exit code or decision changes.
- Contract: none.
- User action: none. The lines below change.
  - `update-coding-agent-skills`: what stands in the place of `deploy.py` or the core's script, and is not a file, is `FAILED deploy.py in <clone> is not a file`, or `FAILED ejryan89-skill-core <script> beside update.sh at <path> is not a file`. A path the stat cannot examine says `cannot be examined: <reason>`. Both used to read `FAILED no ...`. A missing file, a link to nothing included, still reads `FAILED no ...`. #3630 in this release replaced the `deploy.py` lines: see its entry.
  - The code-review pipeline:
    - the reviewer guard's denial reads `the review run <run> could not be read: <reason>`;
    - a damaged document reads `it is not a readable zip package (<error type>)` or `<part> cannot be read (<error type>)`.
  - `audit-ai-config`: the Codex policy finding reads `Could not read agents/openai.yaml (<the system's reason, or the error's type>), so the skill's invocation policy was not checked`. For a file that is not UTF-8 text it reads `Could not read agents/openai.yaml (it is not UTF-8 text), so the skill's invocation policy was not checked`. Both used to read `Could not read agents/openai.yaml, so the skill's invocation policy was not checked`.
  - `deploy.py`:
    - `ERROR: <KEY> cannot be canonicalized: <path>: <reason>`;
    - a lock whose record cannot be removed after a failed start reads `ERROR: Failed to initialize deployment lock: <error>; its record could not be removed either: <reason>`.
- Pull request: #3527

### audit-ai-config reads only CLAUDE.md's own headings for its maintaining section and Copilot sections

- Level: patch, a fix to what it reads.
- Contract: `audit-ai-config` `AUTHORITY`, `audit-ai-config` `RESULT`, `audit-ai-config` `FINDING`.
- User action: none in most repositories.
- A `## Maintaining` heading inside a list item, a blockquote, or a hidden comment no longer counts as CLAUDE.md's maintaining section, which can change the AUTHORITY and RESULT lines.
- A `## ` line inside a hidden comment no longer splits a projected Copilot section, where the generator splits one there. If CLAUDE.md holds one in a projected section, audit-ai-config now reports a parity mismatch. Take the line out of the comment and regenerate.
- Pull request: #3533

### audit-skill reads headings, subagent prompts, and console sessions as Markdown and Bash do

- Level: patch, a fix to what it reads.
- Contract: `audit-skill` `DOC_NO_TOC`, `audit-skill` `USED`, `audit-skill` `UNUSED_ALLOWED`, `audit-skill` `MISSING_ALLOWED`, `audit-skill` `UNGRANTED`, `audit-skill` `EXPANDS`, `audit-skill` `IDLE_ALLOWED`.
- User action: none.
  - A contents heading a list item holds is no table of contents.
  - A double-backtick subagent prompt's words neither use nor imply a tool, so they no longer show as `USED`, raise `MISSING_ALLOWED`, or hide an `UNUSED_ALLOWED` grant.
  - A console session's command that Bash finishes on unprompted lines is one command in the grant checks. It can print `UNGRANTED` or `EXPANDS` for a line that was output before, as `$ ls -1 |` followed by `  head "$FILE"`.
  - A grant used only on such a joined line is no longer idle, so its `IDLE_ALLOWED` line goes.
- Pull request: #3533

### The code-review core reads a bare path in a reviewer skill whole

- Level: patch, a fix to which files a repository's review skill names.
- Contract: none.
- User action: none.
- A path holding `%`, `+`, `@`, `~`, `&`, or `\` is read whole, and so is one after `@`, Claude Code's file mention.
- A path is never read from the middle of another after its `%` or `\`.
- Pull request: #3533

### The deployer checks a console session's commands, not its output

- Level: patch, a fix: a source refused for a session's output, or for a command Bash finishes on unprompted lines, now deploys.
- Contract: none.
- User action: none.
- Pull request: #3533

### audit-ai-config accepts PreSkillShellCommand hooks

- Level: patch, a defect fix: a configuration Claude Code accepts is no longer an error.
- Contract: `audit-ai-config` `FINDING`.
- User action: none. The `claude-hook` `FINDING` "Hook event 'PreSkillShellCommand' is not one Claude Code knows" no longer appears for a repository that configures the event.
- Two existing hook findings now name a handler type with the article it reads with: `claude-hook` and `codex-hook` "Hook on '<event>': a <type> hook needs '<field>'" reads "an http hook" and "an mcp_tool hook", and `codex-hook` "Codex reads a <type> hook but skips it" reads "an agent hook".
- Pull request: #3516

### audit-ai-config reports a hook handler of a type its event does not support

- Level: minor, a new `ERROR` finding a repository's configuration can now get, which asks the user to act once.
- Contract: `audit-ai-config` `FINDING`.
- User action: a new `claude-hook` `ERROR` reads "Hook on '<event>': Claude Code does not support a <type> hook on this event", with "an" before `agent`, `http`, and `mcp_tool`. It ends ", so it never runs" on `PermissionRequest` and `Setup`, and ", so it blocks each command the hook matches" on `PreSkillShellCommand`. Claude Code's hooks page, under "Prompt-based hooks", names the types each event supports: no `prompt` or `agent` on `ConfigChange`, `CwdChanged`, `DirectoryAdded`, `Elicitation`, `ElicitationResult`, `FileChanged`, `InstructionsLoaded`, `MessageDisplay`, `Notification`, `PostCompact`, `PostModelSwitch`, `PreCompact`, `PreModelSwitch`, `PreSkillShellCommand`, `SessionEnd`, `StopFailure`, `SubagentStart`, `WorktreeCreate`, or `WorktreeRemove`; no `agent` on `PermissionRequest`; only `command` and `mcp_tool` on `SessionStart`; and only `command` on `Setup`. Change such a hook to a type its event supports, or remove it.
- Pull request: #3516

### ejryan89-skill-core's closing-reference reader states its catalogue as tables

- Level: patch: the module gains `SEPARATORS_READ` and `REFERENCES_READ`, and no reading changes.
- Contract: `closing_references.SEPARATORS_READ`, `closing_references.REFERENCES_READ`.
- User action: none.
- Pull request: #3514

### The hub guard ends each refusal with a step that works where the session is, and refuses a git call after a two-directory cd

- Level: patch, a fix to the guard's refusal wording and reading in an opted-in clone; no shipped skill or deployer contract changes.
- Contract: none.
- User action: none. In a clone with `coding-agent-skills.hubGuard` on, a refusal tells a session to create a worktree only when the session is in the hub. From a worktree, a refusal of a call or write that acts on the hub says to make the change in a worktree, not the hub. A refusal of a word the guard cannot settle says to write the git call with literal words. A refusal the guard can give no in-session step for says to run the command from a terminal. A git call after `cd <dir> <other>` or `pushd <dir> <other>` by `&&` or `;` is now refused while a hub is guarded, since Bash 3.2, zsh, and ksh move to a directory the text does not settle.
- Pull request: #3512

### Before every push, a contributor runs implement-change's local_checks.py

- Level: patch, since only the contributor procedure changes and nothing a deployment reads.
- Contract: none.
- User action: none for a user who deploys. Before every push, a contributor runs `python -B .claude/skills/implement-change/scripts/local_checks.py --base origin/main`, adding `--title-file` and `--body-file` once they exist, until it prints `READY`. It runs `tests/run_validation.py --pre-push` and the changed files' type checks with `VALIDATION_MYPY_PLATFORM=win32`. `--pre-push` runs the `--changed` selection of a narrow change. For a change to the deployer or ejryan89-skill-core, or one whose selection holds more than 40% of the recorded job time, it runs the policy checks, the static checks, and the suites that read a changed file directly, on at most four workers. `--changed` also now selects the review routing suite for any change, and the cross-skill suite for a `SKILL.md`, an agent, a skill's metadata, or a validation policy.
- Pull request: #3511

### Before 1.0.0, a security defect is reported and fixed as a public issue

- Level: patch, a change to the security policy; nothing a user runs changes.
- Contract: none.
- User action: none. Before 1.0.0, report a suspected vulnerability as a public issue from the bug template, as `.github/SECURITY.md` now says; a reporter who prefers not to publish one may still use GitHub's private vulnerability reporting, which from 1.0.0 is the only route.
- Pull request: #3510

### A Bash or PowerShell check that fails without naming a rendered file names the tool, not the source

- Level: patch, refusal wording and step only.
- Contract: none.
- User action: none. A deployment whose `bash -n` fails printing nothing, or printing only lines that name no rendered file, now stops with `ERROR: Bash failed checking rendered Bash syntax: <file>` (`Git Bash` on Windows, `block syntax` for a Markdown block), Bash's lines or `bash exited with code <n> and printed nothing`, and `Check that the Bash at <program> runs, then retry.`; a PowerShell parse that does the same stops with `ERROR: PowerShell failed parsing rendered .ps1 files`, pwsh's lines or `pwsh exited with code <n> and printed nothing`, and `Check that the PowerShell at <program> runs, then retry.` Both used to say `Rendered Bash syntax validation failed` or `Rendered PowerShell syntax validation failed` and end with the step to correct the source, or under `--at` the step to name another commit.
- Pull request: #3505

### audit-skill reports the network need of a Python git call whose function a value chooses

- Level: patch, a fix that makes audit-skill report a need its documentation already promises, with no new line.
- Contract: none.
- User action: none. audit-skill may now print `RUNTIME_NEEDS sandbox-network git <value> <script>` for a skill whose Python script calls git through a function that an `or`, an `and`, an if-expression, an assignment expression (`:=`), or an indexed literal list, tuple, set, or dict chooses, as `(client.run or log)(["push"])`. It used to report no git call there.
- Pull request: #3498

### Every dotnet-dependencies query says when a project's restore went unread or was guessed from obj/

- Level: minor, since a run with an assets file outside the tree now exits 1 with an `UNREADABLE` line, and `SDK_NOT_ASKED` carries the rerun advice under every query.
- Contract: `dotnet-dependencies` `SDK_NOT_ASKED`, `dotnet-dependencies` `UNREADABLE`.
- User action: none. A script that reads `why --all`, `where`, `conflicts`, or `graph` output meets `SDK_NOT_ASKED <project> <reason>` lines before the answer. Under those queries, and under `why <name> --project` for a referenced project, the reason ends with the advice to rerun `why <name> --project <project>` through `ask_sdk.py`. A restore that a project's files place outside the examined tree is an `UNREADABLE` line, and the run exits 1, wherever the answer reads that project and the SDK did not answer it. A run through `ask_sdk.py` that the SDK answered for that project prints no such line, and neither does a query that does not reach the project; the same holds for a restore a link leads out to, which was reported on every query before.
- Pull request: #3497

### The shared Bash reader reads every expansion form as Bash does and refuses Bash 5.3's `${ command; }`

- Level: patch: readers read forms they misread and refuse forms they read as running nothing; no shipped skill holds one.
- Contract: `bash_syntax.EXPANSIONS_READ`, `bash_syntax.EXPANSIONS_REFUSED`, `bash_syntax.NOT_READ`, `bash_syntax.CURRENT_SHELL_OPENERS`, `bash_syntax.QUOTED_PATTERN`, `bash_syntax.SUBSTRING`, `bash_syntax.ANSI_C_ESCAPE`, `bash_syntax.ANSI_C_LETTERS`, `bash_syntax.TRANSLATED_SYNTAX`, `bash_syntax.TRANSLATED_REASON`, `bash_syntax.FORM_ONLY`, `bash_syntax.SUBSCRIPT`, `bash_syntax.SUBSCRIPT_START`, `bash_syntax.Lexer.in_subscript`, `bash_syntax.Word.refusal`, `bash_syntax.Lexer.refuse`, `bash_syntax.HereDocument.refusal`, `bash_syntax.double_quoted_word`, `bash_syntax.ansi_c_text`, `bash_syntax.spelled_expansion`, the hub guard's refusal of a word `bash_syntax` refuses, the pipe-race policy's refusal of a suite holding one, a word's `$[` part, and the refusals `Bash 5.3 runs the command after ...`, `an ANSI-C string inside a double-quoted ${ } spells ...`, `an ANSI-C string Bash expands as a double-quoted string ...`, and `a $$ before a single-quoted string holding a backslash ...`.
- User action: none. audit-skill's `scan` and `tools` output is unchanged on every shipped skill, compared with `main`'s reader; in a repository whose Bash holds `${ command; }`, `${| command; }`, or one of those ANSI-C strings, audit-skill reports that script as Bash the grammar does not read.
- Pull request: #3493

### review-insights reads every character of a Markdown path its guidance names in code

- Level: patch, a fix that reads a path in a code span with the characters a path holds, so more unsupplied references are found.
- Contract: none.
- User action: none.
- Pull request: #3504

### Updates from an earlier release still run `check` from the branch the clone is on, until one deploys this release

- Level: patch, a correction of what the update promises: the update this release ships reads the pin with `main`'s `deploy.py`, but every run until one deploys it is the earlier release's.
- Contract: none.
- User action: if the clone was left on a branch other than `main`, such as a pull request checked out with `gh pr checkout`, run `git -C <clone> switch main` before updating from v0.14.0 or earlier, or at the latest before rerunning the update with `--cross-major`. Every run of the earlier release's `update.sh`, until one deploys this release, runs `deploy.py check` as it is on the clone's branch, as you, before it fetches, stops, or switches anything: the run that stops with `MAJOR_UPDATE`, which every update from v0.14.0 into this release does, the `--cross-major` rerun after it, and a rerun after any other stop that leaves the clone on its branch, such as `FETCH_FAILED` or `NOT_FAST_FORWARD`. If such a run already ran from another author's branch, that branch's code ran as you, and switching to `main` removes neither the untracked or ignored files nor the `.git/hooks` it may have written: before the rerun, look with `git -C <clone> status --ignored` and check `.git/hooks`. Once a run deploys this release, updates read the pin with `main`'s `deploy.py`, as the entry "The update reads the pin with main's deployer, whatever branch the clone is on" says; its "User action: none" holds only from then on.
- Pull request: #3495

### audit-ai-config accepts onFailure on an mcp_tool hook

- Level: patch, a defect fix: a configuration Claude Code accepts is no longer an error.
- Contract: `audit-ai-config` `FINDING`.
- User action: none. A `claude-hook` `FINDING` for `onFailure` on an `mcp_tool` hook no longer appears. The `ERROR` for `onFailure` on a `prompt` or `agent` hook now reads "onFailure applies to command, http, and mcp_tool hooks only", where it said "command and http".
- Pull request: #3496

### The canaries refuse a branch that sets its upstream more than once

- Level: patch: the refusal fails closed where the reading failed open, and only a configuration no git command writes is newly refused.
- Contract: none.
- User action: none for a checkout git or gh set up. If `tools/skill_evals.py`, `tools/runtime_canary.py`, or `tools/plugin_canary.py` now refuses a branch that "sets branch.<name>.remote more than once", "sets branch.<name>.merge more than once", or "follows an empty name", the branch's upstream configuration was hand-edited: run `git branch --unset-upstream`, which removes every value, and set the upstream again with `git branch -u` if you want one.
- Pull request: #3397

### A dry run refuses a link to nothing at the lock file, and names lock failures as the deployment does

- Level: patch, refusal wording only.
- Contract: none.
- User action: none. A dry run that cannot examine or open the lock file now says `Could not open the deployment lock` (was `Could not finish the dry run`), and one that cannot read the lock's record says `Could not read the deployment lock's record`, as the deployment does. A link to nothing, or anything else that is not a regular file, at `~/.claude/deployer/.deploy.lock` is refused by both, as the entry "The deployment lock leaves anything but its own kind of file or folder in its place" says (#3570).
- Pull request: #3382

### An empty --canary-home or --migrate-from is refused instead of being ignored

- Level: patch, a defect fix that refuses a command line which silently dropped an option.
- Contract: `deploy.py --canary-home`, `deploy.py --migrate-from`.
- User action: none, unless a script passes one of these options from a variable that can be empty: `--canary-home ""` now exits 2 with `--canary-home must be an absolute path (got: )` instead of deploying into the real home, `--migrate-from ""` exits 2 with `Invalid migration source ID: ` instead of opening the selection menu, and either one given empty is refused beside the options it cannot run with, as a non-empty value is.
- Pull request: #3398

### `pull_request.py check` names only the base's repository's issues closed

- Level: patch, a printed fact that named another repository's issue as this one's is corrected.
- Contract: none.
- User action: none. implement-change's `pull_request.py check` and `open` print `CLOSES <n>` only for an issue of the repository the base's remote names, never for another repository's `owner/name#<n>` or URL, which stay refused as `CLOSES_LINE` or `TITLE_CLOSES`; when that remote names no GitHub repository, only a reference that names no repository is printed. A remote URL git cannot read is a `FAILED git remote:` or `FAILED git config:` line.
- Pull request: #3384

### The hub guard reads a pwsh start-up's -WorkingDirectory

- Level: patch, a fix to the guard's reading that restores what #2032 and #2093 made it.
- Contract: none.
- User action: none.
- Pull request: #3388

### The mutation gate names the signal or the Windows status that ended a process

- Level: patch, a printed line that now names what ended a process; the gate is contributor tooling.
- Contract: none.
- User action: none. The `Mutation` workflow's log and step summary give an exit a signal or a Windows status ended as, for example, `pytest exited -9 (status SIGKILL)` or `failed unmutated with exit code 3221225477 (status 0xC0000005)`, where they gave the number alone.
- Pull request: #3383

### The shared Bash reader refuses a command that turns on an option under which Bash reads the text after it otherwise

- Level: patch: readers refuse forms they used to misread, and no shipped skill holds one.
- Contract: `bash_syntax.OPTIONS_READ`, `bash_syntax.OPTIONS_REFUSED`, `bash_syntax.NOT_READ`, `bash_syntax.SET_LETTERS`, `bash_syntax.OPTION_VARIABLES`, `bash_syntax.option_refusal`, `bash_syntax.EXPANDS_TO_WORDS`, and the refusals `it turns on <option>: <reason>`, `it assigns <variable>, which <what it does>`, and `<set or shopt> is given a word the text does not settle, which may turn on an option the reader does not read`.
- User action: none. audit-skill's `scan` and `tools` output is unchanged on every shipped skill, compared with `main`'s reader; in a repository whose Bash script or fence turns on one of those options or assigns `POSIXLY_CORRECT` or `BASH_COMPAT`, audit-skill reports that script as Bash the grammar does not read.
- Pull request: #3367

### The PowerShell readers bind cmdlet and start-up arguments as pwsh binds them

- Level: patch: a defect fix; the readers refuse forms pwsh would bind differently than they read, and read start-up spellings they missed, and no shipped skill holds one.
- Contract: `powershell_startup.STANDARD_INPUT`, `powershell_commands.BOUND_COMMANDS`, `powershell_commands.GET_COMMAND_PARAMETERS`, `powershell_commands.INVOKE_EXPRESSION_PARAMETERS`, `powershell_commands.COMMON_PARAMETERS`, `powershell_commands.READ_MODES`, `powershell_commands.REFUSED_MODES`, `powershell_commands.NOT_READ`, `powershell_commands.listed`, `powershell_startup.PARAMETERS`, `powershell_startup.parameter_name`, `powershell_startup.parameter_kind`, `powershell_startup.READ_MODES`, `powershell_startup.NOT_READ`, and the removed `powershell_startup.takes_powershell_value`, `POWERSHELL_VALUE_PARAMETERS`, `POWERSHELL_VALUE_ALIASES`, and `POWERSHELL_SWITCHES`.
- User action: none. A script that splats a hashtable the source does not settle beside a positional program, calls `Get-Command` by verb, noun, abbreviation, fuzzy match, or wildcard, or runs a member of its result, is now refused by the command policy as a program it cannot read; assign the splatted hashtable once from a literal, or name the program by `-FilePath` or a literal name instead.
- Pull request: #3368

### dotnet-dependencies answers from the restore alone and asks dotnet nuget why only through ask_sdk.py

- Level: minor, a new argument and status line and a changed default output, which the skill's invocation contract covers.
- Contract: `dotnet-dependencies` `ask_sdk.py`, `dotnet-dependencies` `SDK_NOT_ASKED`, `dotnet-dependencies` `SDK_FAILED`, `dotnet-dependencies` `PATH`, `dotnet-dependencies` `REACHES`, `dotnet-dependencies` `WHERE`, `dotnet-dependencies` `TRUNCATED`, `dotnet-dependencies` `CONFLICT`.
- User action: none to keep working.
  - `why` no longer starts `dotnet` by default. A restored project's chains are marked `graph` where they were `sdk`.
  - A runtime-specific restore adds `<framework>/<runtime>` to the frameworks a `PATH`, `REACHES`, `WHERE`, `TRUNCATED`, or `CONFLICT` line names.
  - Below a project reference, `why`, `why --all`, `where`, and `conflicts` take what the starting project's restore records for the referenced project: the framework it resolves to and the packages that flow, at that restore's versions. So a chain the starting project builds with through the reference is printed, and one only the referenced project's own restore reaches is not, except below a private package or reference, which is walked on that project's own restore as a chain only the walk sees and named as such. `conflicts` names a flowing package at the version the starting project resolves, and a private route's version beside it, as `why` prints both. The order of the references changes none of these answers.
  - The SDK's artifacts layout (`UseArtifactsOutput`, `ArtifactsPath`) leaves the restore's place unsettled, so such a project gets an `SDK_NOT_ASKED` line.
  - A package reached through a project reference shows the version the starting project resolves, as `(v13.0.1, graph v12.0.3)`.
  - The `SDK_FAILED` lines whose reason opened `dotnet nuget why was not asked` are gone.
  - New status line `SDK_NOT_ASKED <project> <reason>`, on every query, once for each project whose packages its answer reads (#3497): the skill could not place the project's assets file. Either the place is unsettled, and the walk read the one in `obj/`, which may not be the one the build uses; or it lies outside the examined tree, and the walk read none. Rerun the query through `scripts/ask_sdk.py`, which your runtime asks you to approve, only for a repository you trust, since MSBuild and the .NET host then read and run what lies beyond the examined tree.
  - Scripts that matched `sdk` on a restored project's lines now see `graph`.
- Pull request: #3366

### The closing-reference reader reads a pull request's URL and names what it does not see in `NOT_READ`

- Level: patch: the reader refuses one more documented form, and no shipped skill prints or exits on what it reads.
- Contract: none.
- User action: none. A caller of ejryan89-skill-core's `closing_references` now reads a closing keyword before `https://github.com/<owner>/<repo>/pull/<n>` as a reference, and finds the spellings it does not see, with why, in `closing_references.NOT_READ`.
- Pull request: #3364

### The development dependencies install from requirements/

- Level: patch. Only the paths of contributor files change.
- Contract: none.
- User action: none for a user who deploys. A contributor installs the development dependencies with `python -m pip install --require-hashes --only-binary :all: -r requirements/requirements-dev.txt`, and finds the contributing guide, the code of conduct, and the security policy under `.github/`.
- Pull request: #3350

### Skills, the deployer, and gh ignore an inherited git trace, and read the branch beside a same-named tag

- Level: patch: each status line keeps its form and now says what its contract promised; the new refusal fails closed where the old reading failed open.
- Contract: `bounded_process.run_bounded`, `bounded_process.streaming`, `bounded_process.command_environment`, `repo-cleanup` `MAIN_DIFFERS`, `repo-cleanup` `ERROR`.
- User action: none. A git trace in your environment (`GIT_TRACE`, `GIT_TRACE2*`, `GIT_TRACE_PACKET`, and the rest) or a trace2 target in your git configuration no longer reaches any git a skill, the deployer, or gh runs, so a detached HEAD or an absent ref no longer stops a skill with a `FAILED` line naming a trace. `GIT_REDIRECT_STDOUT`, `GIT_REDIRECT_STDERR`, and `GIT_REDIRECT_STDIN` no longer reach them on Windows either. A hub on `main` beside a tag named `main` is fast-forwarded and reads as on `main`. The skill-eval, runtime, and plugin canaries refuse a checkout whose HEAD names a ref that is not a branch, and a branch that follows another remote even when a tag shares its name.
- Pull request: #3334

### A reviewer's source search may hold any character

- Level: patch, a fix to how reviewers search the head commit.
- Contract: none.
- User action: none. A reviewer's `source-search` pattern and `source-file` path are now given in single quotes, and the guard no longer refuses a `$`, a backtick, a double quote, or a backslash in them. Claude Code still asks before a command with a `$` before a letter, so reviewers are told to write `[$]`, and the guard denies a pattern that does not; a path holding one is still asked about (#3345).
- Pull request: #3344

### The deployer refuses a FIFO, socket, or device in a source or installed tree instead of hanging on it

- Level: patch: a defect fix that turns a hang into a refusal, for a file no checkout git made can hold.
- Contract: none.
- User action: none. A deployment or dry run that meets a special file now stops before any change with `ERROR: <Kind> found in deployable source tree: <path>` for one in the source, or `ERROR: Refusing to hash content containing a <kind>: <path>` for one in an installed copy, where `<kind>` is `FIFO (named pipe)`, `socket`, `character device`, `block device`, or `special file`. Remove the file and rerun. A deployment or dry run that finds anything but a regular file at the deployment lock file stops as the entry "The deployment lock leaves anything but its own kind of file or folder in its place" says.
- Pull request: #3340

### `deploy.py verify` ends a runtime's listing at its answer limit even while the runtime keeps writing

- Level: patch: a defect fix that makes the documented answer limit hold.
- Contract: none.
- User action: none. A runtime that writes output without answering is now reported as `Cannot list its skills: no answer within <seconds> seconds` at the limit, as `docs/recovery.md` states, where `verify` used to wait on it indefinitely.
- Pull request: #3340

### The shared command readers decide every Bash builtin, refusing a use that runs text they do not read

- Level: patch: the readers refuse uses they used to pass as running nothing, and no shipped skill holds one.
- Contract: `command_wrappers.REFUSED_BUILTINS`, `command_wrappers.OPTION_WRAPPERS`, `command_wrappers.RUNS_NOTHING`, `command_wrappers.NOT_READ`, `command_wrappers.builtin_refusal`, and the unread programs `unwrapped` now gives for a refused use, as `<unread> source runs a file's commands`.
- User action: none. audit-skill's output is unchanged on every shipped skill: for a script holding one of the refused uses it names no program past that use, as for any wrapper it cannot read (#3336).
- Pull request: #3333

### The hub guard keeps a git call unplaced after code it does not read, a later cd included

- Level: patch: the guard refuses a git write it used to place wrongly, and no repository script or documented command writes these forms.
- Contract: `hub_guard.Directory`, `hub_guard.UNREAD_CODE`, `hub_guard.Effect`, `hub_guard.POWERSHELL_MOVES`, and `hub_guard.POWERSHELL_SCRIPT`.
- User action: none. Consider a session in a guarded clone that runs a function, `eval`, `source`, `trap`, `alias`, a script file, or an exported function, then a `cd` and a git write. It gets the refusal that names the unplaced call, and runs the write as a command of its own, or with `git -C <dir>`. In PowerShell the same holds after a dot-sourced script, a hyphenated name, or `Invoke-Expression`, and inside an `if` or `foreach` body after a `Set-Location`; and in the hub, `. git commit -m x` is refused like the write without the dot.
- Pull request: #3337

### The hub guard follows the directory stack as Bash does and leaves the directory unknown after a callback builtin

- Level: patch: the guard refuses a git write it used to place wrongly, and no repository script or documented command uses these forms.
- Contract: `hub_guard.BUILTINS_NOT_FOLLOWED`, `hub_guard.FOLLOWED_BUILTINS`, `hub_guard.MOVES_NOTHING`, and `hub_guard.Directory`.
- User action: none. A session that runs `mapfile -C`, `readarray -C`, `compgen -F`, `jobs -x`, `dirs`, a `pushd` or `popd` with an option, or an assignment to `DIRSTACK` before a `popd` and a git write in a guarded clone gets the refusal that names the unplaced call. It places the write again with `git -C <dir>` or as a command of its own; after `dirs`, a `pushd` or `popd` with an option, or a `DIRSTACK` assignment, `cd <dir> &&` places it too, but not after a callback builtin (#3337).
- Pull request: #3323

### update-coding-agent-skills lists exactly the pulled commits, returns to the branch beside a same-named tag, and ignores git's traces

- Level: patch: each status line keeps its form, and now says what its contract already promised.
- Contract: `update-coding-agent-skills` `UPDATED`, `update-coding-agent-skills` `NOT_FAST_FORWARD`, `update-coding-agent-skills` `DIRTY`, `update-coding-agent-skills` `FAILED`, `update-coding-agent-skills` `UP_TO_DATE`.
- User action: none. A clone with no local main gets it as a branch tracking origin/main, even beside a `refs/remotes/main/HEAD`. `UPDATED` lists exactly the commits pulled, even beside a tag or branch named like a short commit id. After `NOT_FAST_FORWARD`, the clone is back on the branch it was found on even when a tag shares its name. `DIRTY` names only changed files, never a trace or a warning. A new `FAILED cannot look up refs/remotes/origin/main` line stops the update, before anything is switched or merged, when the fetch left no `origin/main`.
- Pull request: #3326

### The shared Bash grammar reads coprocesses and multi-line `[[ ]]`, and refuses what it does not read

- Level: patch: readers read two constructs as Bash does and refuse forms they used to misread, and no shipped skill holds one.
- Contract: `bash_syntax.NotRead`, `bash_syntax.NOT_READ`, and the refusals `` `]]` where a command should start ``, `` a `[[` is not closed ``, `` a loop whose body is a `{ }` group is not read ``, `` `coproc` names no command ``, `` a here-document body's substitution is not read (<reason>) ``, and `` a here-document's body holds an expansion the reader does not close ``.
- User action: none, unless a repository audit-skill reads holds a Bash script or fence with a `for` or `select` loop whose body is a `{ }` group, or a here-document body's substitution the grammar refuses. That script is now reported as Bash the grammar does not read, and is read again once the loop is written as `do ... done` or the substitution as Bash 4 and later read it.
- Pull request: #3314

### dotnet-format refuses an empty file name or one holding a NUL before writing its file list

- Level: patch, a refusal for a name git never lists, which the reader already refused or split.
- Contract: `dotnet-format` `FAILED`, which `dotnet_format_targets.py resolve` now also prints for a changed file with an empty name or one holding a NUL.
- User action: none.
- Pull request: #3309

### Validation refuses more respellings of the retired workflow-token claims

- Level: patch, since validation refuses more spellings of claims it already refused, with the same refusal line.
- Contract: none.
- User action: none. A contributor whose comment or document states a retired claim in a newly read spelling rewrites it to name the command, as the refusal says.
- Pull request: #3298

### review-repository reviews each added sentence about the workflow token

- Level: patch, a repository skill's new reviewer route and its condition; nothing deployed changes.
- Contract: none.
- User action: none. A machine whose code-review configuration names review-repository runs the `workflow-token` route on a pull request whose added lines mention the token.
- Pull request: #3298

### Commands refuse a file they cannot change before changing anything

- Level: patch, refusals moved ahead of the first write, with no new line form.
- Contract: `review-insights` `FAILED`, `flag-review-finding` `FAILED`, `review-prs` `FAILED`, `update-pr-dashboard` `FAILED`.
- User action: none. A `FAILED` line naming a read-only report, Markdown, flag store, or review state, or a file whose folder takes no new file, means nothing was written. Make the file or its folder writable and run the command again. A review-insights report whose stat fails is now refused before its lock, as `FAILED <report> cannot be examined: <reason>, so the report cannot be written`, where the line named the stat's error alone; nothing is written either way.
- Pull request: #3289

### A sanctioned tree read names the scopes that call it

- Level: patch. Contributors to the skills the tree read policy reads meet a stricter validation rule; no shipped behavior changes.
- Contract: `TREE_READ_ALLOWED`.
- User action: for a contributor, a `TREE_READ_ALLOWED` entry whose function, class, or method another scope calls names each caller, as `{scope: (reason, (caller, ...))}`, a caller in another module of the scripts folder written `<module>:<scope>`; a `<module>` entry or caller is refused, so move a module-level read or call into a function or a named assignment; and a call into a reading function of a sibling skill's scripts loaded through `sibling_scripts` is a read, routed through the tree reader or sanctioned. Validation prints `calls <scope>, which <module>'s TREE_READ_ALLOWED sanctions, from <caller>, which its entry does not name among the callers; name <caller> among them, or read through ejryan89-skill-core's tree_reader` for an unnamed caller and `TREE_READ_ALLOWED names <caller> among the callers of <scope>, but it does not call it; remove it from the entry` for a stale one.
- Pull request: #3288

### audit-skill reads PEP 695 bindings

- Level: patch, a fix to how audit-skill reads a script's exit codes and its repository-code declaration.
- Contract: none.
- User action: none. A script whose `RUNS_REPOSITORY_CODE` a `type` statement rebinds now declares nothing, and an exit code given by a name a type parameter hides is no longer read as the module constant of that name.
- Pull request: #3285

### audit-ai-config, curate-agent-memory, and review-insights follow no link out of the trees they read

- Level: patch. Each skill's reads now keep to the tree it examines, as #3157 settles.
- Contract: `audit-ai-config` `FINDING`, `audit-ai-config` `CONFIG_ERROR`, `curate-agent-memory` `FAILED`, `curate-agent-memory` `audit`, `review-insights` `GUIDANCE_UNREADABLE`.
- User action: none for trees with no symbolic link or junction leading out of them. audit-ai-config reports a link to a file leading out of the repository as `Link leads out of the repository; the audit does not follow it` whatever its name; takes a link whose absolute target names the repository through another spelling of its path for one leading out, and its handshake refuses an absolute server `cwd` so spelled as outside the repository: spell such a target or `cwd` as the repository's own path, or make the link relative; reports a file it cannot examine, or one larger than the tree reader's bound, as a file it could not read; does not report again a path below a folder whose ERROR it repeats word for word, as when that folder's own metadata cannot be read; and refuses a root whose `.git` is a link leading out of it with `<root> is not a Git repository the audit reads: its .git is a link that leads out of the repository, which the audit does not follow`, even where the link leads to a real Git directory: replace the link with the Git directory, or audit from the folder it leads to. curate-agent-memory fails resolve with `FAILED cannot read the settings file <path>: <reason>` where the repository's `.claude` folder, `.claude/settings.json`, or `.claude/settings.local.json` is a link leading out of it, such as one to a dotfiles folder, which `main` followed: copy the settings file into the repository, or pass `--memory-dir` to name the memory directory; reads a `--memory-dir` or `--repo` holding `..` by its text, each `..` dropping the name before it, and prints it absolute in the lines that name it; passes over an instruction file or folder reached through a link leading out of the repository (the user's configuration directory is still read through its links, since it is the user's own), fails the audit with `FAILED <reason>: <path>` on one the reader refuses for another reason, such as a link to itself, reports a cited path, relative or absolute, through one with `"exists": null` and the reader's reason, refuses a store whose `MEMORY.md` is such a link with `FAILED <dir> is not a memory directory: its MEMORY.md cannot be read: <reason>`, compares index targets without following links, and refuses a memory or instruction file larger than the reader's bound, or a pipe in its place, with `<path> cannot be read: <reason>`. review-insights' `GUIDANCE_UNREADABLE` line gives `a symbolic link or junction lies on the entry's path, which is never followed` for a link leading out (was `a symbolic link or junction leads the entry outside the tree`), and `the entry cannot be read: <reason>` for a file it cannot open (was `<ErrorType>: <reason>`). Replace a link with a copy to have the file read as the tree's own.
- Pull request: #3275

### The update reads the pin with main's deployer, whatever branch the clone is on

- Level: patch, the update's pin check no longer runs the deployer of a branch the clone was left on, and its new `FAILED` reasons name failures that stop before anything changes.
- Contract: `update-coding-agent-skills` `FAILED`.
- User action: none once a run deploys this release; until then, switch the clone to `main` first, as the entry "Updates from an earlier release still run `check` from the branch the clone is on, until one deploys this release" says. From then on, an update over a clone left on another branch, such as a pull request checked out with `gh pr checkout`, reads the installation's pin with `main`'s `deploy.py`, never the branch's. A clone with neither a local `main` nor `origin/main` stops with `FAILED cannot read the pin with main's deploy.py: ...` before anything runs. A ref git cannot look up, a tree it cannot read, or a temporary folder or archive of `main`'s tree that cannot be made stops it the same way, with a `FAILED` line naming that step: `cannot look up <ref>`, `cannot read the tree the clone is on`, `cannot create a temporary folder for main's tree`, or `cannot write main's tree out to read the pin with its deploy.py`.
- Pull request: #3265

### Validation refuses a skill script's exit code given through a constant outside 0, 1, and 2, or one it cannot read

- Level: patch, a repository validation policy; no deployed skill's arguments, lines, or exit codes change.
- Contract: none.
- User action: none for a user who deploys. A contributor whose skill script exits through a name now sees `exits <n>; scripts exit only 0, 1, or 2` for a constant outside the contract. A module-level or imported name the reader cannot settle gives `exits <name>, a code validation cannot read; give 0, 1, or 2 as an int literal or a constant bound to one`. Exit 0, 1, or 2, through a literal or a constant bound to one. Exit 130 only from an `except KeyboardInterrupt` clause, as `run_main` does.
- Pull request: #3269

### The deployer refuses a link at a source root, in deploy-meta, or for source.json

- Level: patch, a refusal that closes a trust-boundary gap; a checkout without links deploys as before.
- Contract: none.
- User action: none for a normal checkout. If a deployment now prints `ERROR: Symlink found in deployable source tree: <path>` or `ERROR: Reparse point found in deployable source tree: <path>` for `skills`, `agents`, `deploy-meta`, an entry of `deploy-meta`, or `source.json`, replace the link with the file or folder it points at, then retry.
- Pull request: #3263

### Reading a checkout's status never takes its index lock

- Level: patch, a read that wrote the index no longer does, and a count now matches the line it was documented as.
- Contract: none.
- User action: none. repo-cleanup's hub report, the shepherd-pull-requests tick, implement-change's `pull_request.py check`, and update-coding-agent-skills' `update.sh` read a checkout's status without refreshing its index, so a commit or a fast-forward there at the same moment no longer fails with `Unable to create '.../index.lock': File exists` because of them. implement-change's `check` counts untracked files in `UNCOMMITTED <count>` even where `status.showUntrackedFiles` is `no`, so a branch with an untracked file left over no longer passes as `READY`, and counts an untracked folder once where the setting is `all`.
- Pull request: #3256

### audit-skill reads exit codes given through annotated, nested, or imported constants, and reports a code it cannot check as EXIT_UNREAD

- Level: minor, a new status line of a shipped skill.
- Contract: `audit-skill` `EXIT_UNREAD`.
- User action: none. audit-skill no longer reports `EXIT_MISMATCH` for a code a script gives through an annotated or `Final` constant, one bound in a module-level `if`, `try`, or `with`, or one imported from a script beside it or from ejryan89-skill-core's. When a script exits with a constant it cannot read, a stated code no read exit gives prints as `EXIT_UNREAD <file> <line> <code>` instead. The session then reads the scripts and treats the line as `EXIT_MISMATCH` when no script exits with that code.
- Pull request: #3232

### review-insights writes record, person, and model text into insights.md as literal text

- Level: patch, a report that could render untrusted text as markup now shows it as text.
- Contract: none.
- User action: none. A report regenerated or decided after the update is rewritten in the new form: in the raw `insights.md`, such text's punctuation is written as character references, which render the same.
- Pull request: #3259

### The reviewer guard no longer denies a call on Windows when its read of the run meets `check`'s replace

- Level: patch, a defect fix.
- Contract: none.
- User action: none. On Windows, a reviewer's call could be denied with "the review run ... could not be read" when the guard read `run.json` while `check` replaced it. Such a read now waits up to about a third of a second for the replace to finish and reads the run.
- Pull request: #3166

### Code-review commands and the dashboard update no longer fail on Windows when another run replaces the file they read

- Level: patch, a defect fix.
- Contract: none.
- User action: none. On Windows, a `review-prs` batch or an `update-pr-dashboard` run could fail with "Cannot read valid JSON from ...", or the dashboard's read error, when it read the batch state, the tracker record, or the dashboard while another run replaced it. Such a read now waits up to about a third of a second and reads the file.
- Pull request: #3166

### dotnet-dependencies' why answers diamond-dense solutions without walking the chains it does not print

- Level: patch, a `why` that could stall now answers, with the same lines.
- Contract: none.
- User action: none.
- Pull request: #3237

### The checkout trust refusal names a branch of another remote as its cause, and the way out

- Level: patch, a fix to a refusal's wording that changes what the line says, not what is refused, and no exit code.
- Contract: none.
- User action: none. The `FAILED` refusal line of `tools/skill_evals.py`, `tools/runtime_canary.py`, and `tools/plugin_canary.py`, repository tools, changes its prefix `the checkout follows another repository's pull request: <why>` to `the checkout may follow another repository's pull request: <why>`, and its `<why>` for a branch of another remote from `its branch <b> follows <remote>, not origin` to `its branch <b> follows <remote>, a remote other than origin, as gh pr checkout sets for a fork's pull request; if the branch is your own, run git branch --unset-upstream, and push it to your fork without -u from then on`. A contributor whose branch follows their fork (`git push -u fork …`) runs `git branch --unset-upstream` before the model gates and pushes to the fork without `-u` from then on; a later push without `-u` alone leaves the upstream set. Anything matching the old prefix should match the new one.
- Pull request: #3229

### The twin sweep searches a construct line longer than git grep takes, and a git failure's reason is cut to one bounded line

- Level: patch, a repository skill's run that failed now completes, and its `FAILED` reason is shorter.
- Contract: none.
- User action: none. `audit_repository.py twins` searches a removed line longer than 8,000 bytes by its first 8,000 bytes and lists only the lines holding it whole, instead of ending with `FAILED git grep: fatal: In '-' at 1, ...`. A `FAILED <command>: <reason>` line for any git command the script runs keeps git's reason to its first 500 characters, ending with `...` when cut.
- Pull request: #3168

### Code-review `check` and other skill scripts no longer fail on Windows when another process reads the file they replace

- Level: patch, a defect fix.
- Contract: none.
- User action: none. On Windows, a skill script that replaced a file while another process read it, such as the code-review pipeline's `check` writing `run.json` while a reviewer's guard reads it, failed with "Access is denied". It now waits up to about a third of a second for the reader and finishes.
- Pull request: #3153

### The validation runner reports a passing suite's notes

- Level: patch, a fix to the contributor validation runner with no contract change; a contributor now reads a `NOTE <label>: <note>` line after a passing job's `ok` line, a `NOTED` block before any `RETRIED` or `FAILED` block, and a `Noted` entry in the step summary, for a report a passing suite prints through `validation_notes.note_line`, such as a test volume its teardown could not detach, where the run printed nothing.
- Contract: none.
- User action: none.
- Pull request: #3153

### `tools/worktrees.py` names a checkout git cannot read on an ERROR line

- Level: patch, since a contributor tool's refusal line changes wording and nothing asks a user to act.
- Contract: none.
- User action: none. `python tools/worktrees.py new` and `list` refuse a working directory whose checkout git cannot read as `ERROR: git could not tell which checkout holds <dir>: <reason>`, exit 1, where they ended with `FAILED GitError: <reason>`.
- Pull request: #3152

### review-document follows no link out of the trees it reads

- Level: patch. The skill's reads of a document, its checkout, its fixture, and the working directory now keep to each, as #3117 settles.
- Contract: `review-document` `FAILED`, `review-document` `SKIPPED`, `review-document` `DOCUMENT`.
- User action: none for a document, checkout, and working directory that hold no link leading out of them. `build` now fails with `FAILED <path> is not a path a fixture can hold: <reason>`, the tree reader's reason, where a link on the path's way in the fixture leads out of it or a name on its way cannot be examined, where it printed `FAILED <path> is not a path a fixture can hold: it lands outside the fixture`; a pull request's `build` without `--document` reports such a document as `SKIPPED <path> is not a path a fixture can hold: <reason>`, where it printed `SKIPPED <path> is not a path a fixture can hold: it lands outside the fixture`. A document that cannot be opened now fails `build` with `FAILED <path> cannot be read: <reason>`, where it printed the open's error, such as `FAILED [Errno 13] Permission denied: '<path>'`. A document whose name git tracks under another spelling, differing only in case, that is a symbolic link leading out of the checkout prints `DOCUMENT <path>` with the document's own path in the checkout, where it printed the tracked spelling.
- Pull request: #3148

### curate-agent-memory, audit-skill, audit-ai-config, dotnet-dependencies, dotnet-format, and the deployer no longer read macOS's `._` sidecars as your files

- Level: patch, a defect fix with no contract change.
- Contract: none.
- User action: none. On a FAT, exFAT, or SMB volume, the AppleDouble `._<name>` files macOS writes beside your files are no longer listed by curate-agent-memory as memories; read by audit-skill as an agent definition, a runtime prompt sample, or a script; read by audit-ai-config as a workflow, an agent, or a Codex file; read by dotnet-dependencies as a root solution; read by dotnet-format as a solution or project to format; or read by the deployer as a skill's metadata or an agent, which refused the deployment. The deployer no longer copies them into `~/.claude/skills` from a source checkout on such a volume, and when the skills folder is on one, the sidecar macOS writes beside a deployed file no longer makes the skill look locally modified.
- Pull request: #3154

### The reviewer guard no longer denies a first read whose claim was made but whose copy could not be removed

- Level: patch, a fix of a denial and of `FAILED` lines that existed only within this release, after #3104, #3084, and #3097.
- Contract: none.
- User action: none. A reviewer's first read whose claim's copy the file system would not remove while another read held the claim open is allowed, and files `review-document` and `curate-agent-memory` create finish when a reader holds them open for a moment.
- Pull request: #3140

### dotnet-dependencies, dotnet-format, audit-ai-config, audit-skill, and curate-agent-memory no longer read macOS's `._` sidecars as your files

- Level: patch, a defect fix with no contract change.
- Contract: none.
- User action: none. On a FAT, exFAT, or SMB volume, the AppleDouble `._<name>` files macOS writes beside your files are no longer found as projects or solutions, read as instruction or memory files, or counted in a skill's measure.
- Pull request: #3132

### audit-skill passes over a file or script that a link leads out of the skill folder

- Level: minor. The audit's measure of a skill folder now keeps to that folder, as #3116 settles, and a Markdown file or script over the reader's bound is a new stop no document promised.
- Contract: `audit-skill` `FILE`, `audit-skill` `OUTSIDE_READ`, `audit-skill` `REPO`, `audit-skill` `SKILL_FILE`, `audit-skill` `SKILL_DIR`, `audit-skill` `PLUGIN`, `audit-skill` `NESTED_REFERENCE`, `audit-skill` `NO_MAIN`, `audit-skill` `NOT_FOUND`, `audit-skill` `UNEXPLAINED`, `audit-skill` `UNPRINTED`, `audit-skill` `FAILED`, `audit-skill` `GRANTED_REPOSITORY_CODE`, `audit-skill` `REPOSITORY_CODE`.
- User action: none for a skill folder that holds no link leading out of it. For a file a symbolic link or junction brings in from outside the folder, expect no `FILE` line, an `OUTSIDE_READ` line where the skill's Markdown names it, and no `NESTED_REFERENCE` for it. A script a command runs through such a link, or through a linked `scripts` folder, is no longer compared with the Markdown, and its `RUNS_REPOSITORY_CODE` declaration gives no `GRANTED_REPOSITORY_CODE` or `REPOSITORY_CODE` line. A `SKILL.md` that is such a link reads as missing: `NO_MAIN` from `inventory`, `NOT_FOUND` from `locate`, and `FAILED` from `tools` and `scan`. Replace the link with a copy to have the file measured as the skill's own. A helper or data file larger than the reader's bound now counts 0 tokens, and a Markdown file that large fails the command naming it, as a script that large does `scan`, and `tools` when it reads the script. A folder or file named through a `..` prints its resolved name in `REPO`, `SKILL_FILE`, `SKILL_DIR`, and `PLUGIN`.
- Pull request: #3143

### dotnet-format's resolve refuses a changed file or solution named as a Windows device, as the formatter and layout checker do

- Level: patch, a defect fix: the stages now agree on names the later stages already refused.
- Contract: `dotnet-format` `REFUSED`, `dotnet-format` `STOP`. `dotnet_format_targets.py resolve` prints `REFUSED <path> <reason>` for a changed file, or a solution the search of the repository finds, with a segment Windows reserves as a device, and ends in `STOP no C# file changed vs <base> is left to format: each is REFUSED by its name or deleted` or `STOP every .sln or .slnx found under <root> is REFUSED` when nothing else is left.
- User action: none. On Linux and macOS, a C# file or solution named like `Con.cs` or inside a folder such as `Aux` is reported rather than formatted; rename it to have it formatted.
- Pull request: #3134

### dotnet-format keeps an MSBuild error line holding a lone CR whole

- Level: patch, a fix to a reason's text with no new line or exit code.
- Contract: none.
- User action: none. When MSBuild cannot evaluate a project whose path holds a carriage return, `config`'s `PACKAGE Roslynator.Formatting.Analyzers unknown` reason now carries the whole error line, where it cut the line at that character.
- Pull request: #3120

### A skill evaluation's `no_finding_above` can name the reviewer it judges

- Level: patch, since it changes a repository tool, not anything deployed.
- Contract: none. `tools/skill_evals.py` and `evaluate-skill` are repository tools, not deployed.
- User action: none for a user of the deployed skills. A contributor writing a scenario can give `no_finding_above` a `source`. It then fails a review where that reviewer did not run, or that could not read every changed file (its coverage lists unavailable sources), and it stands in for the verdict that a scenario expecting no finding otherwise names.
- Pull request: #3119

### dotnet-dependencies refuses a package in the NuGet cache that a link leads out of the cache

- Level: patch, a defect fix: the skill already promised to read only inside the trees it reads.
- Contract: `dotnet-dependencies` `UNREADABLE`.
- User action: none for a cache named through a link, which is resolved and read as before. A package folder inside the cache that is a symbolic link or junction to a folder outside the cache is now reported as `UNREADABLE <link> <reason>` and left unresolved; replace the link with the folder to have it read. A `packages.config` project whose `packages` folder lies above the checkout no longer reads it, so its packages lose their nuspec dependencies; pass `--root` at a folder that holds both, or move the `packages` folder into the checkout. A folder link below a package's `lib` folder that leads out of its packages folder or cache is now `UNREADABLE` too, on Windows a junction included. On Windows, a junction below a package's `lib` folder that stays inside its packages folder or the cache is no longer entered, so the assemblies below it are not named; replace the junction with the folder to have them named. A `lib` subfolder holding a `.git` entry is taken for a nested checkout and not entered either.
- Pull request: #3130

### dotnet-format refuses an analyzer configuration that a link leads out of the repository

- Level: minor, a defect fix: the skill already promised to read only inside the repository; and a changed source file over the read bound is a new `UNREADABLE` refusal no document promised.
- Contract: `dotnet-format` `FAILED`, `dotnet-format` `UNREADABLE`.
- User action: if an `.editorconfig` or `.globalconfig` in the repository is a symbolic link or junction to a file outside it, replace the link with a copy of the file, or keep the shared settings outside and accept that `csharp_layout.py config` fails naming it. A changed source file larger than the read bound is reported as unreadable and left unfixed.
- Pull request: #3123

### A reviewer claim the guard cannot make is denied naming why, and a refused hard link names the remedy

- Level: minor, since the reviewer guard now needs hard links where it keeps its claims (#3104): a claims folder on a file system without them denies every reviewer's first read, a stop no document promised. Before 1.0.0 a minor carries this.
- Contract: none.
- User action: if the folder the guard keeps its claims in, under `XDG_RUNTIME_DIR` or the temporary directory, is on FAT, exFAT, or a network share that refuses hard links, point the runtime or temporary directory at a file system with hard links, as the denial says. A first read whose claim cannot be made for another reason was denied with `the guard could not evaluate this call (OSError)`; it is now denied with `this reviewer's claim could not be made: <error>`.
- Pull request: #3115

### A review-document or fixture canary on a FAT, exFAT, or SMB volume no longer reviews macOS's `._` sidecars

- Level: patch, a defect fix with no contract change.
- Contract: none.
- User action: none. A fixture whose trees hold an AppleDouble `._<name>` file beside `<name>` now leaves it out of the pull request it shows.
- Pull request: #3114

### The reviewer guard writes a claim whole or not at all, and an unreadable claim names its remedy

- Level: patch, a defect fix to the reviewer guard's claim with no change to any command, line, or exit code.
- Contract: none.
- User action: none. A reviewer's claim is now written whole or not at all, put in place by a hard link, which the entry "A reviewer claim the guard cannot make is denied naming why, and a refused hard link names the remedy" says a claims folder now needs. A full disk or a killed hook call no longer leaves an empty or partial claim that denies every later call of that reviewer. A claim an older guard left unreadable denies its reviewer with "this reviewer's claim could not be read; run the role again with a fresh reviewer, which claims it anew", and a later claim removes it once it is 600 seconds old, so the reviewer's next read can claim afresh. A claim with fields of the wrong kind used to be removed at once and is now kept for those 600 seconds too.
- Pull request: #3104

### The hub guard compares a path with the hub through one containment reader

- Level: patch, a fix to the guard's reading in an opted-in clone that only refuses more; no shipped skill or deployer contract changes.
- Contract: none.
- User action: none. In a clone with `coding-agent-skills.hubGuard` on, the guard now refuses a configuration write from a git call at `<hub>/../elsewhere`, and judges a git call or an index under a spelling that differs from the hub's only in a non-ASCII letter's case or Unicode form as outside the hub. It refuses a write to any spelling of an include's file or of the global configuration's folder on every file system. On Windows, it reads a `-C` place spelled with a trailing dot as written and one with the `\\?\` prefix without it.
- Pull request: #3102

### review-document copies the report onto a file system without hard links

- Level: minor, a new meaning of `report`'s status lines and a refusal they can now carry.
- Contract: `review-document` `REPORT`, `review-document` `FAILED`, `review-document` `UNREPORTED`.
- User action: none. `report` still copies the report into an `--output` folder on a file system without hard links, such as FAT or exFAT, or a share that refuses them, now by reserving an empty `report.md` and replacing it; the refusal it gave there existed only within this release, after #3084. Until the copy lands, a reader there may meet an empty `report.md`. A copy that a kill or power loss stops leaves that empty `report.md`, and the next `report` refuses it as already there, with a reason saying it is empty: once no `report` runs, delete it and run `report` again.
- Pull request: #3096

### dotnet-dependencies asks the SDK only about a project whose every file it can judge

- Level: patch, a defect fix: the skill already promised to read only inside the examined tree.
- Contract: `dotnet-dependencies` `FAILED`.
- User action: none. A `--root` or `--project` whose `..` follows a link back to the checkout's top, such as one to `.`, now fails, where it was taken from the folder above the checkout; name the path without the `..`. The rules this change set for when `why` asks the SDK, and its `SDK_FAILED ... dotnet nuget why was not asked` lines, existed only within this release: #3366 made `why` start no `dotnet` and moved the SDK to `ask_sdk.py`, as the entry "dotnet-dependencies answers from the restore alone and asks dotnet nuget why only through ask_sdk.py" says.
- Pull request: #3103

### dotnet-format refuses a solution's listed project that a link leads outside the repository

- Level: minor: `config` prints a new `REFUSED` line, a solution listing such a project now gets the global tool where the SDK's command was chosen, and a changed file, a project or solution found beside one, or a solution the search of the repository finds, that is or lies through such a link ends the run. A changed file below a folder replaced by a link out, which a later step reported as a `REFUSED` line of its own, now ends `resolve` with `FAILED`. Before 1.0.0 a minor carries this.
- Contract: `dotnet-format` `REFUSED`, `dotnet-format` `FAILED`.
- User action: where a changed file, project, or solution now ends the run through a link, or a project is refused through one, keep it inside the repository rather than behind a link leading out of it. A solution formatted with the global tool for that reason needs the `dotnet-format` global tool installed.
- Pull request: #3101

### review-document's report refuses a link at report.md

- Level: patch, a fix of defects that existed only within this release, after #3070.
- Contract: none.
- User action: none. If `report.md` beside a fixture is a symbolic link or junction, `report` refuses it as already there, as the previous release did, now with the report's place in the reason. To get the copy, remove the link and run `report` again.
- Pull request: #3094

### curate-agent-memory's audit never leaves a partial report, and one FAILED line now means a report was written

- Level: minor, since `audit`'s `FAILED` line gains a meaning: one form of it now says a report was written.
- Contract: `curate-agent-memory` `FAILED`, whose new form `FAILED the audit report <path> is made, but <copy>, its copy beside it, cannot be removed: <reason>` names a report that is whole at `<path>`, and a temporary copy beside it that could not be removed.
- User action: a script that parses `memory_audit.py audit`'s output and takes every `FAILED` line to mean no report was written should read the report at `<path>` for that form, and delete the copy it names. The report, at `--output` as well as in the temporary directory, is now created with mode `0o600`, readable by its owner alone, where an `--output` took the process umask before. An `audit` whose write fails part way, as on a full disk, now leaves no report, so the next `audit --output` with the same path writes it. A partial report from an earlier failed run is still refused: delete it once. On a file system without hard links, such as FAT or exFAT, `audit --output` fails with the line `FAILED cannot write <output>: the file system refused to link the finished copy into place: <reason>`. Name an `--output` on another file system, or omit it.
- Pull request: #3097

### dotnet-dependencies refuses a --root a link inside the checkout leads out of, and asks the SDK about no project whose evaluation refused a file

- Level: minor: a `--root` folder or solution named through a link inside the checkout that leads out of it is a `FAILED` line where it was followed, and a `--root` holding a missing name before a `..`, such as `Missing/../R.sln`, now fails as missing on every platform. Before 1.0.0 a minor carries this.
- Contract: `dotnet-dependencies` `FAILED`.
- User action: where a `--root` now fails naming a link, pass `--root` at the place the link leads to; where it fails as missing, name the path without the `..`. This change's `SDK_FAILED` reason for a project whose evaluation refused a file existed only within this release: #3366 removed it.
- Pull request: #3087

### review-document's report never leaves a partial report.md

- Level: minor, since `report`'s `FAILED` and `UNREPORTED` lines gain a form that says the report was written.
- Contract: `review-document` `FAILED`, `review-document` `UNREPORTED`.
- User action: none. A `report` whose copy fails part way, such as on a full disk, now leaves no `report.md` beside the fixture, so the next `report` copies it instead of refusing it as already there. A `report.md` from an earlier failed copy is still refused: delete it once. A `FAILED` or `UNREPORTED` reason saying `<path> is made, but <copy>, its copy beside it, cannot be removed` means `report.md` was written whole and only the temporary copy beside it is left; delete that copy.
- Pull request: #3084

### audit-skill stops on a FAILED line rather than rerunning with the flag it suggests, and curate-agent-memory returns to its first step for either memory-directory failure

- Level: patch, prompt wording; no printed line or exit code changes.
- Contract: none.
- User action: none. When an audit-skill command prints `FAILED`, the agent now reports the line, which names its own reason, and stops, rather than rerunning with a flag the line suggests, such as `--home`. When curate-agent-memory's `audit` prints `FAILED <memory dir> ...` or `FAILED memory directory ...`, the agent goes back to choosing the memory directory, where it showed the second form and stopped.
- Pull request: #3082 and #3035

### Positional arguments are a ratchet

- Level: patch, a contributor-facing lint change with no contract change.
- Contract: none.
- User action: none. A contributor's function takes at most the positional arguments `max-positional-args` in `pyproject.toml` allows; make the later parameters keyword-only rather than raise it. A change that lowers the maximum lowers the ceiling and its literal in `CEILINGS` in `tests/validation/python_checks.py` with it.
- Pull request: #3079

### review-document's `report` takes the run list

- Level: minor, a new form of a shipped skill's command and a new status line.
- Contract: `review-document` `report`, `review-document` `UNREPORTED`, `review-document` `REPORT`.
- User action: none. A review started before the update and finished after it reports each run with `report --fixture "<fixture directory>" --report "<report>"`, as its `UNREPORTED` line says, since its run list names neither.
- Pull request: #3070

### dotnet-dependencies never reads or follows a link that leads outside the examined tree

- Level: minor: files it read are now reported unread with new `UNREADABLE` reasons, a linked root solution is a `FAILED` line, and a searched run whose tree holds any link leading outside, outside hidden and skipped folders, now exits 1 where it exited 0. Before 1.0.0 a minor carries this.
- Contract: `dotnet-dependencies` `UNREADABLE`, `dotnet-dependencies` `FAILED`.
- User action: where a new reason appears, the file or folder a link points at outside the repository is no longer read or searched, and the run exits 1. Read the line and carry on with the answer, which stands for everything else, or remove or replace the link (copy what it points at inside, or point it inside the repository), or pass `--root` at the real place. A script that reads the exit status as success now sees 1 for such a tree.
- Pull request: #3074

### update-coding-agent-skills tells you to sign in when origin refuses your SSH key

- Level: patch, prompt wording.
- Contract: none.
- User action: none. When `FETCH_FAILED`'s reason is a key `origin` refused, such as SSH's `Permission denied (publickey)`, the skill now says to sign in by running `git fetch` in the clone yourself and then rerun it, as it already did for an HTTPS credential.
- Pull request: #3067

### dotnet-dependencies says why the search for projects did not reach the project --project names

- Level: patch, since only the reason of a FAILED line changes, and the exit status stays 1.
- Contract: `dotnet-dependencies` `FAILED` line for a `--project` past the search's bound or in a folder it passes over.
- User action: none; pass `--root` at the project's solution or folder, as the line says, when it appears.
- Pull request: #3052

### Every Markdown reader places a fence where GitHub renders it

- Level: patch, a fix: the deployer, audit-skill, and audit-ai-config read a fence inside a list item or blockquote as ending with it, and a run indented four or more columns as indented code, as GitHub renders them. So the deployer now refuses, as an unclosed Bash fence, a Bash fence in a source's skill that its list item leaves before the closing run.
- Contract: none.
- User action: none.
- Pull request: #3040

### A deployment's unexpected error, and two recovery stops, now say what to do next

- Level: patch, refusal wording only.
- Contract: none.
- User action: none. `ERROR: Unexpected <type>: <message>` after a deployment step is now followed by `Rerun with --debug to see the traceback.`; `ERROR: Staging run is a symlink or junction and was not replayed: <path>` by the step to check and remove the link; and `ERROR: The manifest is missing or cannot be read, so recovery cannot tell whether run <run-id> was committed.` by the run's manual steps.
- Pull request: #3038

### A Closes line hidden in a comment or a code block is refused by the pull request body checks

- Level: patch, a new refusal in the repository's own pull request checks.
- Contract: none.
- User action: none for a user who deploys. A contributor whose body hides a `Closes #<number>` line in a comment or a code block deletes it, or moves it where the body shows it. implement-change's `check` names such a line `CLOSES_HIDDEN <line> <text>`.
- Pull request: #3039

### dotnet-dependencies' search for projects skips hidden folders and stops after 10000 folders

- Level: minor, since the search gains a bound and a reason for its `UNREADABLE` line, and finds no project in a hidden folder.
- Contract: `dotnet-dependencies` `UNREADABLE` for the folder the search stopped at, its `FAILED` line naming it, and exit `1` past the bound of `PROJECT_SEARCH_FOLDER_LIMIT` folders.
- User action: pass `--root` at the solution or at the folder holding the projects when a query's root holds no solution and a project you rely on sits in a hidden folder or past the bound, since the search no longer finds it there. A root that is or holds a solution needs nothing.
- Pull request: #3036

### Validation refuses a closing reference outside a Closes line of the body, and in the title

- Level: patch, a validation check that now refuses what `implement-change`'s check already refused.
- Contract: none.
- User action: none for skill users. A contributor whose pull request body names an issue after a closing keyword outside its own `Closes #<number>` line, or whose title holds one, rewords that reference without the keyword.
- Pull request: #3028

### Skills read code spans written with two or more backticks as GitHub does

- Level: patch, a defect fix in how code spans are read.
- Contract: none.
- User action: none. audit-skill may report a finding it missed before, or drop one it made up, on a Markdown line where a span written with two or more backticks stands beside a single-backtick span. curate-agent-memory's cited paths, the code-review reviewers' agent references, and review-insights' unsupplied guidance paths read such a line as GitHub renders it too.
- Pull request: #3024

### review-document's resolve stops after listing 10000 folders

- Level: minor, the bound of a command this release adds, as the entry "review-document finds a document named by its file name alone with its own resolve command" says.
- Contract: `review-document` `resolve`, `review-document` `UNSEARCHED`, `review-document` `CANDIDATE`, and exit `1` from `resolve` past its bound of `RESOLVE_FOLDER_LIMIT` folders.
- User action: none. Started in a very large folder, such as a home folder, `resolve` stops after listing 10000 folders, naming the folder where it stopped on an `UNSEARCHED` line, and the agent asks which file you mean. Give the document's path to skip the search.
- Pull request: #3022

### The dashboard says its Status is your latest deciding review

- Level: patch, wording of two dashboard summaries, which now say what the Status column already showed.
- Contract: none.
- User action: none. After the next `update-pr-dashboard` run, the To Review and Awaiting Response summaries say "Status reflects your own latest deciding review, which later comments leave standing.".
- Pull request: #3003

### The synthesis input's guidance list is empty for a repository reviewed only from another checkout

- Level: patch, a contract row corrected to what `reviewer_sources` has done since #2655; the format is unchanged.
- Contract: `Guidance line (synthesis-input:guidance)` in `docs/code-review-operations-contract.md`, whose `repositories` row now names reviewers read from another checkout.
- User action: none. The `synthesis-input:guidance` line's `repositories` row now says a repository reviewed only by a generic reviewer or by reviewers read from another checkout (`reviewer_root`) has an empty list.
- Pull request: #3003

### review-document finds a document named by its file name alone with its own resolve command

- Level: minor, since the skill gains a command and its status lines.
- Contract: `review-document` `resolve`, `review-document` `FOUND`, `review-document` `CANDIDATE`, `review-document` `NOT_FOUND`, `review-document` `UNSEARCHED`, and exit `1` from `resolve` beside an `UNSEARCHED` line.
- User action: none, except that `resolve` refuses a name holding a colon on every platform, though macOS and Linux allow one in a file name, and passes over hidden folders, so a document under one, such as `.github/`, is not found by its name alone; give such a document by its path.
- Pull request: #3005

### review-document and review-prs start for a document or pull request you name, before the agent reads it

- Level: patch, description and prompt wording.
- Contract: none.
- User action: none. Asking to review a document by its path or file name, your uncommitted edits to one, or a Word or PDF draft now starts `/review-document` before the agent reads or diffs the file itself. Asking to review a pull request named by number, `owner/repo#number`, or URL starts `/review-prs` before the agent fetches its diff. review-prs takes a pull request's URL as `owner/repo#number`, and asks which repository you mean for a number given without one. A request to review only a pull request's documents goes to review-document, not review-prs.
- Pull request: #2991

### audit-skill no longer reports a path a fenced command writes or hands its program as an outside read

- Level: patch, a fix that stops a false MUST FIX for a path a shell fence's command writes or passes to a program, and reads a Bash fence written with `$ ` prompts as a session.
- Contract: none.
- User action: none.
- Pull request: #2986

### curate-agent-memory reads index lines' code spans as GitHub does

- Level: patch, a defect fix in how code spans are read. audit-ai-config now reads an `@` import that the old pairing hid in a code span, and passes over one inside a span it missed. Two ways GitHub departs from CommonMark stay stated limits: a run of more than 80 backticks, and a later span after an unmatched run.
- Contract: none.
- User action: none, unless `reindex` reports `ADDED` for a memory the index already lists after you update. The older line is one GitHub never rendered as a link, because a backtick in its title paired with one in its hook. Delete that older line.
- Pull request: #2989

### A review skill's and a guidance file's Markdown links resolve from their own folder

- Level: patch, a defect fix that reads a link where GitHub and Claude Code read it.
- Contract: none.
- User action: none for most repositories. An entrypoint review skill (the `skill` a repository's code-review configuration names, with no manifest) now gives its reviewer the files it links beside it: `[rules](references/rules.md)` in `.claude/skills/review/SKILL.md` now reaches the reviewer as `.claude/skills/review/references/rules.md`. A link that starts with `/`, such as `[rules](/docs/rules.md)`, resolves from the repository root, in that skill and in review-insights' `GUIDANCE_UNSUPPLIED`, which no longer reports it as a path under the linking file's folder. A link's leading `./` is the linking file's folder, while a leading `./` in a code span or bare prose path is the repository root, in review-insights too, where `` `./x.md` `` now counts as given to a reviewer given `x.md`. A link is read only through its destination, so a path its text repeats no longer also gives the reviewer the root file of that name. If your review skill links a file by its path from the root, such as `[rules](docs/rules.md)`, that link now names `.claude/skills/review/docs/rules.md` and the reviewer no longer receives `docs/rules.md`: write it as `/docs/rules.md` or `../../../docs/rules.md`, or name it in a code span, and rerun `inspect-reviewer` to see its `REFERENCES`.
- Pull request: #2983

### implement-change's `draft --closes` reads leading zeros, and its usage error names the bound

- Level: patch, a change to a repository skill's argument reading; nothing ships.
- Contract: none.
- User action: none.
- Pull request: #2981

### A review lock's refusal names the folder it locks

- Level: patch, refusal wording only.
- Contract: none.
- User action: none. `Cannot lock <file>: <reason>; ...; keep <place> on a local disk` now names `the review archive`, `the flag store`, `the review state`, `the system temporary directory`, or `the review-insights reports`, whichever the refused lock guards. Before, every review lock named `the review state`.
- Pull request: #2985

### Markdown readers agree on which list item holds a line

- Level: patch, a fix: the skills that read Markdown blocks, code blocks, or headings through ejryan89-skill-core now agree on which list item or blockquote holds a line, and read it as GitHub renders it outside the limits ejryan89-skill-core's `markdown_sections` states.
- Contract: none.
- User action: none.
- Pull request: #2970

### curate-agent-memory reads and writes a MEMORY.md entry's file as CommonMark reads a link

- Level: patch, because it fixes a defect in how entries are read, with no status line or argument changed.
- Contract: none.
- User action: after `reindex --write`, check MEMORY.md for a memory whose file name holds a space, `#`, `?`, `%`, `&`, or a leading `<`. An older `reindex` escaped only a backslash and parentheses, so it wrote entries such as `- [Title](my rule.md)` or `- [C# notes](c#-notes.md)` that CommonMark reads as another file or no link. `reindex` now keeps that line and adds a correctly written entry, such as `- [Title](<my rule.md>)` or `- [c#-notes](c%23-notes.md)`. Run `reindex` without `--write` first: a `DROPPED missing` line for such an entry means its custom title and hook would be lost, so copy them first. Move any custom title or hook from a kept old line to the new one, then delete the old line. An entry with a percent-encoded or `<…>` file now names its memory. An entry inside a code block, or whose link has a title, is no longer an entry. An entry's title and hook are written as given, unless a backtick in them would pair with another into a code span over the target. Only then is each of the title's backticks written as `'`, and the hook's too when a backtick in a kept target still pairs with one in the hook.
- Pull request: #2967

### review-insights and the code-review pipeline read guidance and review skill links as CommonMark reads them

- Level: patch, because it fixes a defect in which files a link names.
- Contract: none.
- User action: none. `GUIDANCE_UNSUPPLIED` names the decoded file a link leads to, and an entrypoint reviewer is given a file its skill links in those spellings.
- Pull request: #2967

### implement-change refuses a fix body whose Forms considered section is unwritten

- Level: patch, from the Versioning section of docs/releasing.md: a repository skill's check now reports a body CI already refused.
- Contract: none.
- User action: none. A contributor whose `check` prints `FORMS_CONSIDERED placeholder`, `missing`, or `empty` writes the fix's forms into the section, as "Pull requests" in `docs/implementing-changes.md` asks.
- Pull request: #2969

### curate-agent-memory starts for a question about stale or repeated memories

- Level: patch, description wording.
- Contract: none.
- User action: none. Asking which of a project's memories are stale, out of date, or repeated now starts `/curate-agent-memory`; asking to save a new memory does not.
- Pull request: #2965

### github-activity-report's `--months` refuses leading zeros past two digits, and its usage error names the value

- Level: minor, a new refusal of a shipped skill's argument that no document promised: `--months` refuses a value with leading zeros past two digits, such as `012`, which it read as 12, and its usage error now reads `must be a whole number from 1 to 36 in ASCII digits, not '<value>'`.
- Contract: `github-activity-report` `--months`.
- User action: write `--months` without leading zeros past two digits, such as `12` rather than `012`.
- Pull request: #2964

### audit-skill reads a Markdown path in prose whole, and an absolute one as an outside read

- Level: patch, a fix that reads a path a skill names in prose as a link's destination is read.
- Contract: none.
- User action: none.
- Pull request: #2966

### A review lock refused by a file system with no file lock names the remedy

- Level: patch, refusal wording only.
- Contract: none.
- User action: none. `Cannot lock <file>: <reason>; a review lock needs a folder on a file system that supports file locks, which some network and synced folders do not` now ends `; keep <place> on a local disk`, naming the folder the refused lock guards (#2985), the remedy the deployment lock's refusal names.
- Pull request: #2962

### A shared asset named journal.jsonl is refused

- Level: minor, a new refusal of a shared asset name that deployed before and no document reserved: the deployer stages each asset beside the run's journal, so an owned `journal.jsonl` a selected skill needed broke the run partway, and the name is now reserved in every role.
- Contract: none.
- User action: none, unless a source of yours declares a shared asset named `journal.jsonl` in any case, with either role, including one that deployed without error because no selected skill needed it or another source owned it: rename it, since the deployer now refuses it with `ERROR: Shared asset '<name>' takes the name of a run's journal, 'journal.jsonl', which the deployer reserves for its own files.`.
- Pull request: #2968

### A lock file that is a link to nothing is refused

- Level: patch, a defect fix: a review whose lock file is a symbolic link to nothing used to create the file the link leads to and go on; a deployment's lock file is covered by #3570's entry.
- Contract: none.
- User action: none, unless a review stops with "a symbolic link to nothing is in the lock file's place; remove it", or review-prs' `prepare` or review-document refuses a run directory or `--output` that "goes through <link>, a link to nothing": remove the link it names, or name another directory, and run again.
- Pull request: #2955

### A skill whose file names differ only in letter case is refused where they would be one file

- Level: minor, a new deployer refusal no document promised: a deployment to a home on a file system that ignores letter case, from a source holding two names that differ only in it, used to stage one over the other and install whichever came last. Before 1.0.0 a minor carries this.
- Contract: none.
- User action: none, unless a deployment stops naming two such paths: rename one of them in the source, then rerun; under `--at`, deploy a commit where they differ by more than case.
- Pull request: #2955

### review-insights keeps a `#hashtag` guidance line, and guidance readers split Markdown blocks alike

- Level: patch, a fix that makes review-insights' guidance statements and curate-agent-memory's overlap passages read Markdown blocks as GitHub renders them.
- Contract: none.
- User action: none.
- Pull request: #2953

### audit-skill reads every link spelling CommonMark allows

- Level: patch, a defect fix. The inventory now measures and flags files linked in percent-encoded, `<…>`, absolute, and backslash spellings, which it left out with no line.
- Contract: none.
- User action: none.
- Pull request: #2954

### A refusal of a commit's files under --at names the commit

- Level: patch, since only the step some refusals end with changes, under `--at` alone.
- Contract: none.
- User action: none. Under `python deploy.py --at <ref>`, a refusal of that commit's files, such as a skill's frontmatter or metadata, `source.json`, a bundle, `renamed`, `skill_deps`, an agent, a shared asset, a name spelled in another case, or a rendered skill that fails its checks, now ends by asking you to name another commit, one the deployer at the clone's `HEAD` accepts, rather than to edit a file the commit holds. The deployer at `HEAD` may refuse what an older deployer accepted. The `source.json` step #2696 added reads the same way.
- Pull request: #2952

### A review lock refusal that may pass says to retry

- Level: patch, refusal wording only.
- Contract: none.
- User action: none. A `Cannot lock <file>: <reason>` from a review, the flag store, or the insights report that the file system may lift on a retry, such as a full lock table or a lock service that does not answer, now says to retry in a moment, and to keep the folder it names on a local disk only if it keeps refusing. A file system with no file locks at all still says a review lock needs a folder that supports them.
- Pull request: #2951

### update-pr-dashboard counts an AI review written after your review as new since your review, even at the commit you reviewed

- Level: patch, a defect fix that changes the counts the Findings cell shows, not its shape.
- Contract: none.
- User action: none. The Findings cell's `· N new, M addressed since your review` now counts the findings of every AI review written after your review, including one at the commit you reviewed. For example, after you review a pull request by hand and then confirm its `missing` candidate, the first AI review of that commit shows `N new since your review`, where the cell showed `unchanged since your review` before. A re-review after a retarget at the commit you reviewed counts the same way.
- Pull request: #2950

### update-coding-agent-skills' description names the minor-version stop before 1.0.0

- Level: patch, description wording only.
- Contract: none.
- User action: none. The `/update-coding-agent-skills` menu entry now says the update stops before a release that raises the minor version while the major is 0, as it always has.
- Pull request: #2947

### audit-skill reads an exit call Python refuses for its arguments as exiting 1

- Level: patch, a fix of false findings with no contract change.
- Contract: none.
- User action: none. `audit-skill` reads `sys.exit(code=4)` and `raise SystemExit(code=4)` as exiting 1, the TypeError Python raises for them, rather than 4. A SKILL.md that named 4 for such a call now gets an `EXIT_MISMATCH`; write `sys.exit(4)`.
- Pull request: #2942

### The update reads its own pin behind a tag of a tag on a Git before 2.42

- Level: patch, a defect fix; no line, argument, or exit code changes.
- Contract: none.
- User action: none. On a Git older than 2.42, a release tag that points at another tag object, rather than at the commit, was not read as a release, so `update-coding-agent-skills` stopped with `PINNED` at an installation its own update had pinned. It now reads such a tag as the release on any Git. A broken tag whose name is not a release's no longer stops the update with `FAILED`; a broken tag named like a release still does.
- Pull request: #2940

### audit-skill sizes every Markdown file a skill links

- Level: patch, a defect fix. The inventory now lists and sizes a linked Markdown file in a skipped folder or nested checkout, stopping with `UNREADABLE` and exit 1 when it is not UTF-8 text, as for any other file the skill loads, and reports a link that leaves the folder after its first part, such as `references/../../shared.md`, or through a linked folder as `OUTSIDE_READ` or `OUTSIDE_MISSING`.
- Contract: none.
- User action: none.
- Pull request: #2937

### curate-agent-memory reads guidance passages and a heading hook as GitHub renders them

- Level: patch, a fix that makes the overlap reader and the derived hook agree with GitHub's rendering.
- Contract: none.
- User action: none.
- Pull request: #2936

### update-pr-dashboard tells a review written again at the same commit from the one it recorded

- Level: minor, because a durable record the previous release cannot read gains new fields. The tracker record moves to version 4 on the next update, with no step from you. Versions 1 to 3 are still read, but the previous release refuses a version 4 record. After this release:
  - a review that `review-prs --re-review` writes again at the same head, such as on a retargeted pull request's new base, and that goes stale before the next update is named by `STALE_SINCE_LAST_UPDATE`;
  - a review you make again at the same commit, such as approving again after a retarget brought the pull request back to To Review, is compared from the base seen with it, so the pull request leaves To Review when its diff matches that base.

  A version 3 record names neither identity, and neither does a migrated legacy AI review, so on the first update after upgrading, such a review is told apart by its commit alone, as before.
- Contract: `Tracker record (tracker)`, whose `schema_version` is now `4`; `Tracker review (tracker.reviews.<pull>)`, which adds `reviewed_version`; and `Tracker user review (tracker.user_reviews.<pull>)`, which adds `user_review_id`, in `docs/code-review-operations-contract.md`.
- User action: none to upgrade. To go back to the previous release, first remove the tracker record (`tracker.json`, `<name>.tracker.json`, or `<file name>-tracker.json` beside the code-review configuration); the next update writes it again.
- Pull request: #2941

### The dry run waits for the lock, and four refusals name a step you can take

- Level: patch, since only refusal wording and how long a dry run waits before it refuses change.
- Contract: none.
- User action: none. A `--dry-run` beside another deployment now waits a few seconds, as a deployment does, before it stops with `Another deployment is running`. A linked-worktree refusal no longer says a dry run is allowed there. A `Could not lock` that the file system may lift on a retry now says to retry before moving the home to a local disk. Under `--at`, a commit whose `source.json` does not read names that commit and asks for another, rather than for the checkout's own `source.json`. After a failed recovery, the report says the lock's record was kept, which the next run removes.
- Pull request: #2939

### review-prs and update-pr-dashboard review a pull request retargeted with no new head when its merge base moved

- Level: patch, a fix: a pull request whose head is the reviewed head on another base commit, such as one GitHub retargeted to `main` once the lower pull request of its stack was squash-merged, is compared by its merge base with each base instead of skipped. A batch selects it, `prepare` reviews or re-reviews it, and the dashboard shows its AI review stale, or offers the user's approval again, when that merge base moved; one whose merge base is the same is still skipped, and `prepare` then prints `SKIP <selector> head <head> is already reviewed, and its changes on base <base> are unchanged`.
- Contract: `docs/code-review-operations-contract.md`, the `review-prs` row of "Skill behavior", which said a batch skips a pull request whose head is the reviewed head and now says it skips one whose head and base commit are those its latest review read, whose reviewed head on another base has the same merge base, or whose moved head's changed files compare as that review read them, and that `prepare` skips by the same rules; the `review-prs --re-review` row of "Skill behavior", which required a changed head unless forced and now also takes the reviewed head on another base whose merge base with it is not shown unchanged; and the `update-pr-dashboard` row of "Skill behavior", which now says the reviewed commit at the current head on another base is unchanged only while its merge base is the same, never read again from the base branch.
- User action: none.
- Pull request: #2927

### Development tools print STALE lines alike and refuse a stream line the JSON reader refuses

- Level: patch, development tools only.
- Contract: none.
- User action: none for a user who deploys. A contributor sees `python tools/runtime_prompts.py` print each missing, stale, or extra sample on a `STALE <sample>` line, as `skill_reference.py` and `skill_shims.py` print theirs. `tools/deployable_report.py summary` now refuses `--home` and `--source` as a usage error. A runtime canary, plugin canary, or skill evaluation whose Claude Code stream holds a line the JSON reader refuses now reports that stream as unreadable.
- Pull request: #2928

### review-prs batch runs skip a rebased pull request whose own changes are as reviewed

- Level: patch, a fix: a batch run leaves out a pull request whose head moved while its changed files stayed identical, in content and mode, to those its last review read, such as one a force push to a lower branch of a stack rebased. A file with another blob, which a file the rewritten lower branch also changes usually has, a changed mode, a review that recorded no base, and a comparison that cannot decide still select it, and a GitHub failure every later call would meet fails the repository's enumeration with `REPOSITORY_FAILED`, keeping its watermark.
- Contract: `docs/code-review-operations-contract.md`, the `review-prs` row of "Skill behavior", which said an unchanged reviewed head is skipped and now says a batch skips a pull request whose changed files are identical, in content and Git file mode, to those its latest review read; #2927's entry gives the rule for a reviewed head on another base.
- User action: none; pass `--force` to review every listed pull request regardless.
- Pull request: #2924

### update-pr-dashboard keeps a pull request you reviewed in its section when a rebase leaves its changes as you reviewed them

- Level: minor, a new field in a durable record the previous release cannot read: the tracker record gains `user_reviews` and, with #2941, moves to version 4 on the next update, with no step from you; versions 1 and 2 are still read, but the previous release refuses the new record. A rebase that leaves a pull request's own diff as you reviewed it, such as a force push to a lower branch of a stack, no longer moves it back to To Review or brings an approved one back. A review the first update after upgrading sees for the first time, after such a rebase already happened, still moves back once, as before, and so does one whose pull request an update did not collect, such as one scoped to other repositories, before the rebase.
- Contract: `Tracker record (tracker)`, which adds `user_reviews` (its `schema_version` is now `4`, with #2941), and `Tracker user review (tracker.user_reviews.<pull>)`, a new table, in `docs/code-review-operations-contract.md`.
- User action: none to upgrade. To go back to the previous release, remove the tracker record (`tracker.json`, `<name>.tracker.json`, or `<file name>-tracker.json` beside the code-review configuration) first; the next update writes it again.
- Pull request: #2923

### update-pr-dashboard keeps a rebased stack's reviews current when their own changes are as reviewed

- Level: patch, a fix: a rebase that leaves a pull request's own diff as it was, such as a force push to a lower branch of a stack, no longer makes its AI review stale or re-offers it. A rebase still makes it stale when it leaves a file the pull request changes with other content or mode, which a file the rewritten lower branch also changes usually is, when GitHub can no longer compare the base the review recorded, and for a migrated legacy review, which recorded no base.
- Contract: none.
- User action: none.
- Pull request: #2921

### update-pr-dashboard tracks a pull request you neither authored nor were asked to review only once you have reviewed it

- Level: minor, a narrower tracking rule than the previous release documented: a pull request you only pushed commits to or commented on outside a review is no longer shown or offered for review. One you reviewed in any state, a review comment included, still is. The tracker record's `pulls` follow the same rule, so the next update drops such a pull request from it, and `override` lists a status override set on one as `OVERRIDE_UNTRACKED`.
- Contract: `docs/code-review-operations-contract.md`, the tracker record's `pulls`, which now hold the pull requests the user authored, is asked to review, or has reviewed, rather than every one they took part in.
- User action: none; to keep such a pull request on the dashboard, review it, or ask to be requested as a reviewer.
- Pull request: #2921

### review-insights reads a blockquote or a thematic break after a list item as GitHub renders it

- Level: patch, a fix that makes the guidance reader agree with GitHub's rendering.
- Contract: none.
- User action: none.
- Pull request: #2915

### audit-skill sizes only a skill's own files

- Level: patch, a defect fix: the inventory now walks a skill folder as the repository's other searches do.
- Contract: none.
- User action: none.
- Pull request: #2912

### The runtime canary's KEPT names Copilot's policy hooks, user agents, and installed plugins, and Codex's managed hooks

- Level: patch, a fix to what a reported line states.
- Contract: none.
- User action: none.
- Pull request: #2913

### audit-ai-config reads indented code after a heading or fence that ends a list item as GitHub does

- Level: patch, a fix that makes the reader agree with GitHub's rendering.
- Contract: none.
- User action: none.
- Pull request: #2910

### audit-skill reads a byte-order mark in source.json or deploy metadata, and passes over a folder named like metadata, as the deployer does

- Level: patch, a fix that makes these readers agree with the deployer.
- Contract: none.
- User action: none.
- Pull request: #2909

### update-pr-dashboard names, lists, and clears status override keys it cannot match to a pull request

- Level: minor, new output lines: `update` now prints `OVERRIDE_UNMATCHABLE <key>` for a status override key whose repository GitHub would not allow, and `update` and the override listing print `OVERRIDE_DUPLICATE` for each of two or more keys that differ only in letter case. Before, either made every update, listing, set, and clear fail.
- Contract: `update-pr-dashboard` `OVERRIDE_UNMATCHABLE`, `update-pr-dashboard` `OVERRIDE_DUPLICATE`, `update-pr-dashboard` `CLEARED`, `docs/code-review-operations-contract.md`.
- User action: none. If an update prints `OVERRIDE_UNMATCHABLE <key>`, clear that key with `override --clear="<key>"`. If it prints `OVERRIDE_DUPLICATE` lines, neither key pins its pull request: clear the pull request, which removes every key of it and prints `CLEARED` for each as configured, then set the status you mean again.
- Pull request: #2908

### audit-skill reads a null name list or null bundles as none, as the deployer does

- Level: patch, a fix that makes these readers agree with the deployer.
- Contract: none.
- User action: none.
- Pull request: #2906

### check reports an npm-only Copilot CLI as unusable for the code-review skills

- Level: minor, a corrected report line that matches what the Copilot review host already did, and a new `check` line for the Copilot CLI that verification uses when it is not the program the reviews run.
- Contract: none.
- User action: none, unless you want Copilot reviews on Windows. In that case, install Copilot CLI's program from WinGet (`winget install GitHub.Copilot`) or the GitHub release, as the `check` line says. An npm install still serves `verify`, and `check` now shows it on a separate line, used by Copilot verification, whenever it is not the program the reviews run, so an outdated npm copy left on `PATH` shows there.
- Pull request: #2905

### audit-skill reads the git commands a trap's action runs

- Level: minor, a defect fix: the runtime-support derivation now sees the git commands Bash runs when a trap fires, and a trap action the Bash grammar refuses is a new stop no document promised.
- Contract: `audit-skill` `RUNTIME_NEEDS`, `audit-skill` `FAILED`.
- User action: none. A `RUNTIME_NEEDS sandbox-network git <subcommand>` line may now name a subcommand a Bash script runs in a trap's action, as `trap 'git push' EXIT`, and auditing a skill whose Bash script holds a trap action the Bash grammar refuses stops with `FAILED cannot read <script>: not Bash the grammar reads (<reason>)`.
- Pull request: #2904

### The macOS install help names official downloads

- Level: patch, a corrected help line that asks nothing of the user.
- Contract: none.
- User action: none. On macOS, the line after a missing-tool refusal now points at "Installing the tools" for official downloads, where it named MacPorts, which no document covers.
- Pull request: #2902

### audit-skill reads a console session's commands in its grant checks

- Level: patch, a fix to lines the audit reports, which asks nothing of the user.
- Contract: `audit-skill` `UNGRANTED`, `EXPANDS`, `IDLE_ALLOWED`, `SCRIPT_MISSING`, and `CUE` `shell-file-command`.
- User action: none. In a `console` fence that holds a prompt line, the grant checks now read only the prompted lines and the lines that continue them, without the prompt, so a granted command no longer prints `UNGRANTED` and its grant `IDLE_ALLOWED`, and an output line no longer prints `UNGRANTED`, `EXPANDS`, or `SCRIPT_MISSING`. Both the grant checks and the cue now read Pygments' prompt forms, such as `user@host:~$ `, `(venv) $ `, `[root@host dir]# `, and `% `; a bare `# ` still starts a comment.
- Pull request: #2901

### audit-skill joins a continued command in its grant checks

- Level: patch, a fix to lines the audit reports, which asks nothing of the user.
- Contract: `audit-skill` `UNGRANTED`, `EXPANDS`, `IDLE_ALLOWED`, and `SCRIPT_MISSING`.
- User action: none. In a `bash`, `sh`, `shell`, `zsh`, `ksh`, `dash`, `fish`, or `console` fence, a line ending in a backslash no other backslash escapes is now read with the next as one command, as Bash runs it, and reported on its first line, so `git status \` then ` --short` is checked as `git status --short` rather than as `git status` and `--short`. A grant written for the whole command now matches it, and a continuation line is no longer `UNGRANTED` on its own. A PowerShell backtick or `cmd` caret continuation is still read a line at a time.
- Pull request: #2901

### A case inside a substitution, and an indented fence, read as Bash and CommonMark read them

- Level: patch, a fix of readings that refused or misread Bash.
- Contract: none.
- User action: none. audit-skill no longer prints `BASH_UNREADABLE`, or stops with `FAILED`, for Bash that writes `$(case … in pattern) …;; esac)`, which Bash 4 and later read; and a deployment checks an indented Bash fence's content as CommonMark gives it, so a here-document in a list item closes where its author wrote it.
- Pull request: #2898

### audit-skill reads a console fence as a session

- Level: patch, a fix to a cue the audit vets, which asks nothing of the user.
- Contract: `audit-skill` `CUE` `shell-file-command`.
- User action: none. In a `console` fence that holds a `$ ` prompt line, the cue now reads only the prompted lines and the lines that continue them, after a backslash or with a `> ` prompt, so an output line is no longer cued. A `console` or `fish` fence's first word is matched as written, so `HEAD is now at …` or `Ls is fun` is no longer cued. A `cmd` or PowerShell fence still matches in any case.
- Pull request: #2895

### audit-skill names a Bash fence it cannot read

- Level: minor, a new output line, and a stop for a Bash script Bash would refuse that some skills meet once.
- Contract: `audit-skill` `BASH_UNREADABLE`, `audit-skill` `FAILED`, `audit-skill` `CUE` `shell-file-command`.
- User action: none. `scan` prints `BASH_UNREADABLE <file> <line> <reason>` for a `bash`, `sh`, `shell`, `zsh`, `ksh`, or `dash` fence Bash would refuse as written, including a script its `eval` or a shell's `-c` runs, where the line reader read such a line as running no file command, or that ends inside a here-document, and stops with `FAILED cannot read <script>: not Bash the grammar reads (<reason>)` for a Bash script it compares status lines with that Bash would refuse. The `shell-file-command` cue now reads such a fence, and an untagged one that is Bash, whole as Bash does, and a `console`, `fish`, `cmd`, or PowerShell fence by each line's first word, so a file command later in such a line, as after a pipe, no longer gets it there; a fence of a language that is no shell, such as `text` or `python`, no longer gets it at all.
- Pull request: #2890

### audit-skill names the PowerShell script whose Bash it cannot read

- Level: minor, a new stop for a skill whose PowerShell script hands Bash a script Bash would refuse, which the previous release read what it could of; the `FAILED BashSyntaxError: <reason>` it replaces existed only within this release, after #2881.
- Contract: `audit-skill` `FAILED`.
- User action: none. In a skill source tree, `tools` stops with `FAILED cannot read <script>: a Bash script it runs is not Bash the grammar reads (<reason>)` for a PowerShell script whose Bash `-c` script Bash would refuse. Fix the script.
- Pull request: #2886

### audit-skill's runtime derivation fails on a Bash script Bash would refuse

- Level: minor, a new stop for a skill's Bash script Bash would refuse, which some skills meet once and no document promised.
- Contract: `audit-skill` `FAILED`.
- User action: none. `tools` in a skill source tree prints `FAILED cannot read <script>: not Bash the grammar reads (<reason>)` for a skill's Bash script that Bash itself would refuse. Fix the script, which would fail when run. A here-document left unclosed is read as data to the script's end, as Bash reads it, so a git command written in it no longer counts toward the skill's runtime needs.
- Pull request: #2881

### The deployer reads a lone CR in a skill's Markdown as a line end

- Level: patch. The deployer reads lines where it should have; nothing a user configures changes.
- Contract: none.
- User action: none. A deployment refusal for an unexpanded token in a file saved with lone-CR line ends now names the line an editor shows. A token in a fence or frontmatter after a lone CR is checked in that fence's or the frontmatter's context. A shell fence that only a reader ending lines at LF alone finds is still checked by Bash and ShellCheck. A token on a line that a lone CR moves out of a fence or frontmatter is still checked in the context it had before, and is refused, with a step to end the source's lines with LF or CRLF, where the two contexts render it differently. A SKILL.md saved with CRLF line ends that holds a Bash fence, which was refused at deployment because ShellCheck read each CR in the fence (SC1017), now deploys. The configuration's refusal of a CR says "contains a carriage return" rather than "contains CRLF".
- Pull request: #2878

### audit-skill no longer reports a separator, a message, or a ref as a git subcommand a script runs

- Level: patch, a fix of false findings with no contract change.
- Contract: none.
- User action: none. `audit-skill` prints a `RUNTIME_NEEDS sandbox-network git <subcommand> <script>` line only for a call that starts git. A method called on a git call's output, a helper or an exception class named for git that starts no git, and a git client method that names its own subcommand, such as `commit_of("HEAD")`, no longer print one. The update's origin check and fetch report what they did before, and no longer start a second git after a failure git did not answer.
- Pull request: #2875

### The shepherd's tick names a hook or info file changed in the hub

- Level: patch, a new line of the repository's own `shepherd-pull-requests` skill, which is no user contract.
- Contract: none.
- User action: none. The tick prints `HUB_DIFFERS "<hub>" its git hooks or info files changed since the previous tick: <path> added|changed|removed, ...` for a hook in `.git/hooks/` (not a `.sample` file) or `.git/info/exclude` or `.git/info/attributes`. The first tick after updating records them and names nothing for them.
- Pull request: #2874

### repo-cleanup's report names a hub guard turned off

- Level: minor, a new output line.
- Contract: `repo-cleanup` `MAIN_DIFFERS`.
- User action: none. `repo-cleanup` only reads the record, `.git/hub-state.json`, and writes nothing new. In a clone a `shepherd-pull-requests` tick recorded opting in to the hub guard, `report` prints `MAIN_DIFFERS its coding-agent-skills.hubGuard is not true, though a tick recorded that this clone opted in` while the guard is off. To turn the guard off on purpose, also delete `.git/hub-state.json` in the hub.
- Pull request: #2870

### The shepherd's tick names a change to the hub's git configuration

- Level: patch, new lines of the repository's own `shepherd-pull-requests` skill, which is no user contract.
- Contract: none.
- User action: none. The tick records the hub's configuration in `.git/hub-state.json` and prints `HUB_DIFFERS "<hub>" its coding-agent-skills.hubGuard was true at the previous tick and is no longer`, `... its git configuration changed since the previous tick: <setting> added|changed|removed, ...`, or `... its record of the previous tick, <path>, could not be read|written: <reason>`. The first tick after updating records the configuration and names nothing for it.
- Pull request: #2870

### A failed deployment is never taken for the last committed one

- Level: patch, a defect fix in how a run draws its ID; the journal and the manifest keep their formats, so the previous release reads both.
- Contract: none.
- User action: none. A run that started in the same second as the last committed run could draw its ID, and when it then failed before its own commit, recovery completed it instead of rolling it back, leaving its `.deploying-bak` copies, staging folder, and lock for you to reconcile. A run now draws its ID again while it is the last committed run's, or names a staging folder or a `.backups/<run-id>` folder an earlier run left. A staging or backup folder whose stat fails while the run draws its ID now fails the run before it writes anything.
- Pull request: #2868

### repo-cleanup's report names how each main worktree differs from its default branch at origin's

- Level: minor, a new output line.
- Contract: `repo-cleanup` `MAIN_DIFFERS`.
- User action: none. The `report` step now prints a `MAIN_DIFFERS <difference>` line after a planned repository's lines for each way its main worktree differs from a clean checkout of its default branch at origin's: a change or an untracked file, another branch or a detached `HEAD`, commits ahead of or behind origin's branch, or no origin branch to compare it with (`git holds no <remote>/<default> to compare it with`). A quiet repository with such a line is listed on its own rather than in `QUIET`, and none counts as an error.
- Pull request: #2864

### Review reports and the dry run's diff break lines only where a line ends

- Level: patch, a defect fix in how text is split into lines; no line or exit code changes.
- Contract: none.
- User action: none. A code-review report's prose, quotes, evidence, and status, and a deployment's `--dry-run` diff, no longer break a line at a U+2028, U+2029, or U+0085 character, a vertical tab, a form feed, or an information separator, and a git failure is no longer read as starting a `fatal:` line after one.
- Pull request: #2863

### audit-skill reads a git command behind a g- or u-prefixed wrapper, and names a script nested too deep as not valid Python

- Level: patch, a defect fix in what the readers accept; no line or exit code changes.
- Contract: none.
- User action: none. audit-skill now reads the git command a script runs through Homebrew's or uutils' prefixed wrappers, such as `gtimeout`, `genv`, `gxargs`, or `utimeout`, as it reads the unprefixed one, so its grant and network checks may report a git subcommand they did not see before. A Python script whose syntax tree nests deeper than 200 levels is now reported as `cannot read <script>: Python that nests deeper than the reader follows` instead of ending the command in a `RecursionError`; #3631 in this release set that limit and wording, where this pull request had refused a `+` or `elif` chain of a hundred links as `not valid Python`. audit-ai-config treats such a Python file as one it cannot read.
- Pull request: #2856

### A fault in a separate git directory is the clone's, and an unread Python git subcommand needs the network

- Level: patch, since each fix makes a reader do what its documentation already says.
- Contract: none.
- User action: none. audit-skill may now report that a skill needs network access when its Python script runs git with a subcommand held in a variable or a starred value, printing the subcommand as `<value>`. update-coding-agent-skills reports a fault in a clone whose git directory is separate as `FAILED`, as its SKILL.md says, rather than `FETCH_FAILED` with the step to sign in.
- Pull request: #2852

### The hub guard trusts only a named list of the hub's own tools

- Level: patch, a refusal that existed only within this release: #2864 removed it, as the entry "The hub guard refuses only hub edits, git writes, and redirections" says.
- Contract: none.
- User action: none. Python running a hub script from the hub is not refused in this release.
- Pull request: #2858

### Failures name the reason the command gave, or its exit code

- Level: patch, a defect fix that adds the reason to existing messages and changes no status line or exit code.
- Contract: none.
- User action: none. Some messages now end with a reason. `deploy.py check`'s `UNUSABLE` line for a tool whose version probe fails ends with what the tool printed. audit-ai-config's `Generated artifact exists but could not be read` and `Manifest exists but is malformed` end with the error. `deploy.py check`'s `codex sandbox` line for a failed probe names `codex debug prompt-input failed with exit code <n>` and what Codex printed, in place of `named no sandbox mode`. A `pdftotext` probe that exits with an unexpected status is `version probe failed with exit status <n>`. `deploy.py --at`'s failed export, and a rendered PowerShell, Bash, or ShellCheck check that printed nothing, end with the exit code. A script that matched one of these messages exactly should match its start.
- Pull request: #2857

### The plugin's guard hook starts `python3` where no `python` is on `PATH`

- Level: patch, a defect fix in the plugin's hook.
- Contract: none.
- User action: none for the hook. On macOS, the plugin's skills still need `python`: put Homebrew's `$(brew --prefix python)/libexec/bin` on `PATH`, or link `python` to python.org's `python3`, as "The Claude Code plugin" in `docs/installation.md` says.
- Pull request: #2850

### audit-ai-config reports an MCP server definition nested past 100 levels on every Python version

- Level: patch, a defect fix with an existing line.
- Contract: none.
- User action: none. An MCP server whose definition nests deeper than 100 levels is now reported as `ERROR ... Server '<name>': its definition nests too deep to compare with the others` and is not started, on every supported Python. Before, Python 3.15 started it, and Python 3.12 reported it only past the interpreter's recursion limit.
- Pull request: #2848

### A path through a symbolic link loop gets the skill's own refusal on Python 3.12

- Level: patch, a defect fix: each refusal is one the script already prints.
- Contract: none.
- User action: none. On Python 3.12, a skill or code-review command given a path through a symbolic link loop ended with `FAILED RuntimeError: Symlink loop from '<path>'`; it now ends with its own refusal naming the path, such as `FAILED <path> cannot be examined: <reason>`. audit-ai-config reports a loop inside the repository once, as unreadable, with no false warning that it leads out of the repository.
- Pull request: #2843

### The hub guard judges the words of every program it does not know to write nothing while a hub is guarded

- Level: patch, a fix to the guard's refusals in an opted-in clone; no shipped skill or deployer contract changes.
- Contract: none.
- User action: none. The refusals of programs other than git that this change added existed only within this release: #2864 removed them, as the entry "The hub guard refuses only hub edits, git writes, and redirections" says. What remains is the refusal of a git call whose own repository's configuration names a cookie jar in the hub; change that configuration from a terminal.
- Pull request: #2841

### The hub guard refuses only hub edits, git writes, and redirections

- Level: patch, a change to the guard's refusals in an opted-in clone; no shipped skill or deployer contract changes.
- Contract: none.
- User action: none. In a clone with `coding-agent-skills.hubGuard` on, a session is refused only an edit of a hub file, a git call that acts on the hub outside its read-only forms (bare, through a wrapper such as `env` or `timeout`, in a literal `bash -c` script, or in a `pwsh` start-up's script), a git call whose own repository's configuration names a cookie jar in the hub, and a redirection into the hub. Any other program runs whatever its words, and a hub it leaves changed is named by the next `shepherd-pull-requests` tick or `repo-cleanup` report.
- Pull request: #2864

### Failures name the reason a command gave, audit-skill's tools fails on a doc that is not UTF-8, and a remote whose user holds ? or # is no GitHub remote

- Level: patch, defect fixes that bring each reason and refusal to what its contract already says.
- Contract: none.
- User action: none. dotnet-format's `PACKAGE Roslynator.Formatting.Analyzers unknown <reason>` for an MSBuild evaluation that failed now carries MSBuild's error lines after the exit code. audit-skill's `tools` ends with `FAILED cannot read <path>: not UTF-8 text` for a doc of the skill or of a dependency that is not UTF-8 text, as its documentation says, rather than measuring the rest. review-prs and repo-cleanup no longer read an origin such as `https://example.com#@github.com/owner/repo` as a GitHub repository: git fetches it from `example.com`.
- Pull request: #2847

### Validation requires ruff 0.17.4

- Level: patch, a development-dependency move with no contract change.
- Contract: none.
- User action: contributors reinstall the development dependencies with `python -m pip install --require-hashes --only-binary :all: -r requirements/requirements-dev.txt`; validation stops on a ruff below its floor and names it. #3061, later in this release, raised the floor again, to ruff 0.17.6. Users who only deploy need nothing.
- Pull request: #2842 and #3061

### A frontmatter delimiter holding a character YAML forbids is refused

- Level: minor, a new refusal no document promised, whose line names no step. Before 1.0.0 a minor carries this.
- Contract: none.
- User action: none, unless a skill or agent's `---` line holds a control character, which the deployer now refuses by its line number; remove it.
- Pull request: #2837

### review-insights decides custom-candidate rules only by the IDs the user was shown

- Level: minor, a new required argument and a changed status line; before 1.0.0 a change that would be major is carried in a minor.
- Contract: `review-insights` `decide-custom` `--rules`, `review-insights` `DECIDE_CUSTOM`.
- User action: none for the skill, which passes the `DECIDE_CUSTOM` line as printed. A `decide-custom` command written by hand needs `--rules` with the custom-candidate recommendation IDs; one saved from an earlier report fails until the report is run again.
- Pull request: #2825

### Code-review failures name the reason git or Copilot CLI gave

- Level: minor, failure wording, and a new refusal no earlier document promised: a reviewer guard read log line that is JSON but neither a path nor a search now fails `check` or `finalize`.
- Contract: none.
- User action: none. A failed `git cat-file` reads `The checkout did not return blob <id>: <reason>` (or `the size of blob`), content that does not hash to its blob reads `The checkout returned content that does not hash to blob <id>`, a reviewer file read that fails keeps that reason after `Cannot read declared reviewer file: <path>:`, a failed `copilot --version` reads `Cannot determine GitHub Copilot CLI version: <reason>`, `source-file` tells a blob the checkout did not return from content that does not hash to it, a git failure that printed nothing reads `git <subcommand> failed with exit code <n>` where it read `git command failed`, and git's multi-line errors, `git grep`'s included, are named on one line. A reviewer guard read log line that is JSON but neither a path nor a search now fails `check` or `finalize` naming the log and its line, where it was counted as nothing.
- Pull request: #2825

### deploy.py verify refuses a temporary directory another account could rename

- Level: patch, a defect fix that refuses a working directory no check ever judged.
- Contract: none.
- User action: none for most users. If `python deploy.py verify` stops with "a folder made in the temporary directory <path> could be replaced by another account", set `TMPDIR` to a folder of your own below folders no other account can write, then rerun it.
- Pull request: #2827

### dotnet-dependencies stops its search for Directory.Build.props where MSBuild's stops

- Level: patch, a defect fix that aligns the reader with MSBuild with no change to a command, status line, or exit code.
- Contract: none.
- User action: none. A link to nothing or a pipe named `Directory.Build.props`, `Directory.Build.targets`, or `Directory.Packages.props` at or above a project is now reported as an `UNREADABLE` line naming it, and a file of that name further up is no longer read. An `Import` of a link to nothing is reported as `a link to nothing, which MSBuild finds and cannot load` instead of `the file it names is not found`.
- Pull request: #2822

### A frontmatter holding a character YAML forbids is refused, and audits read an author's files as the runtime does

- Level: minor, a new refusal no document promised, whose line names no step: the deployer and every frontmatter reader refuse a frontmatter line holding a character YAML forbids. Before 1.0.0 a minor carries this.
- Contract: none.
- User action: none, unless a skill or agent you deploy holds a control character such as a form feed in its frontmatter: the deployer now refuses it, so remove the character.
- Pull request: #2826

### The hub guard refuses file utilities, writing cmdlets, and links it allowed before

- Level: patch, a fix to the guard's refusals in an opted-in clone; no shipped skill or deployer contract changes.
- Contract: none.
- User action: in a clone with `coding-agent-skills.hubGuard` on, a session now gets a refusal for:
  - a file tool's edit of `~/.gitconfig` or another git configuration file;
  - any command while `SSLKEYLOGFILE`, a saved `http.cookieFile`, or `fsmonitor.socketDir` names a hub file.

  Change the git configuration from a terminal, and restart the session without such a variable or setting. The refusals of file utilities, writing cmdlets, and links this change also added existed only within this release: #2864 removed them, as the entry "The hub guard refuses only hub edits, git writes, and redirections" says.
- Pull request: #2813

### deploy.py verify lists skills from a working directory that is a git repository of its own

- Level: patch, a defect fix: a project skill in a folder above the working directory no longer stands in for an adapter.
- Contract: none.
- User action: none. Verify now needs git, which every deployment already has, and stops with `ERROR: Git could not make verify's working directory <folder> a repository of its own: <reason>` when git cannot make one.
- Pull request: #2809

### A run is refused when TMPDIR names a temporary directory another account could rename

- Level: patch, a defect fix that narrows where a run's temporary folders may lie.
- Contract: none.
- User action: none in most cases. On macOS and Linux, a skill whose script makes a temporary folder or file, `update-coding-agent-skills`, `deploy.py --at`, and every deployment's rendered-script check now refuse a temporary directory that another account could rename or replace, or that lies below a folder another account can write and that is not sticky. The refusal names the folder and says `set TMPDIR to a folder of this user's own below folders no other account can write`. It comes in the script's existing failure line, or `ERROR: Could not ...` from the deployer. Linux's default `/tmp` and macOS's per-user temporary directory are not affected. A temporary folder a skill prints, such as a review run or a sweep's `PLANS`, is now named by its resolved path, such as `/private/var/folders/...` on macOS. On Python 3.12, a path given as a symbolic link loop where a skill checks that it lies outside the skills directories, such as `dotnet-dependencies graph --output`, is refused naming the path, where the run ended `FAILED RuntimeError`.
- Pull request: #2810

### dotnet-dependencies answers Exists() true for anything at the path, as MSBuild does

- Level: patch. It corrects an evaluation to match MSBuild.
- Contract: none.
- User action: none. An `Exists()` condition on a FIFO, a device, or a symbolic link to nothing now holds, as MSBuild evaluates it, so a package or item it guards is listed.
- Pull request: #2808

### code-review refuses a role whose read log is a folder as unguarded

- Level: patch. It is an edge of a refusal.
- Contract: none.
- User action: none. On Claude Code, a folder where a role's read log should be no longer fails `check` with `NotAFile`. The role counts nothing, and `finalize` refuses its result as one the reviewer guard never claimed, which `review_guard.claimed` already said.
- Pull request: #2808

### dotnet-dependencies names a .git marker, --output path, or --root link loop it cannot examine

- Level: patch, the wording of a refusal only.
- Contract: none.
- User action: none. A `.git` marker above `--root` whose stat fails, an `--output` path whose stat fails, a symbolic link loop included (#2810), or a `--root` that is a symbolic link loop, ends with `FAILED <path> cannot be examined: <reason>`. Before, it ended with the error's own text, which on Python 3.12 named a `RuntimeError` for the loop.
- Pull request: #2798

### A private state folder is refused, and a hand-set runtime directory is not followed, when a folder above it is another account's to rename

- Level: patch, a defect fix that narrows which folders hold repo-cleanup's seals and the reviewer guard's claims.
- Contract: none.
- User action: none in most cases. On macOS and Linux, where `XDG_RUNTIME_DIR` names a directory below a folder that another account owns, or that another account can write and that is not sticky, it is no longer followed, and the seals and claims lie in the temporary directory. A plan swept before updating from such a session is then refused as never saved, naming the seals folder it looked in, so run the sweep again. Where `TMPDIR` names such a place, repo-cleanup stops with a `FAILED` line and the reviewer guard denies the call, each naming the folder: set `TMPDIR` to a folder of your own below folders only root or you can rename. repo-cleanup's refusal of the seals folder now asks for that: it ends `make it a folder only you own and can write, where only root or you can rename it or any folder above it, or run from a session whose XDG_RUNTIME_DIR names such a folder, or whose TMPDIR does whenever XDG_RUNTIME_DIR is unset or not followed, then run the sweep again`. A value ending in `/..` is now judged by the folder it names, and a refusal names a folder by its path resolved through links.
- Pull request: #2797

### curate-agent-memory resolve names a file in the memory directory's place rather than reporting it missing

- Level: patch, a fix to what an existing status line means for one case; no line is added, renamed, or removed.
- Contract: `curate-agent-memory` `resolve`, `curate-agent-memory` `EXISTS`, `curate-agent-memory` `REFUSED`.
- User action: none. `resolve` now prints `EXISTS yes` and `REFUSED <dir> is not a folder` for a file where the memory directory belongs, where it printed `EXISTS no`, and words a stat that fails there `cannot be examined: <reason>` (was `cannot be looked at: <reason>`). `deploy.py`'s refusal of a checkout other than the recorded one says `which is no longer a folder` when something other than a folder stands in the recorded checkout's place (was `which no longer exists`).
- Pull request: #2795

### repo-cleanup seals and reviewer guard claims move to the runtime directory where one is set

- Level: patch, a defect fix that moves where per-user state lies and adds the folder to one refusal's wording.
- Contract: none.
- User action: none in most cases. On macOS and Linux, where `XDG_RUNTIME_DIR` names a directory you own with mode 0700, no link, as a Linux login session sets it, repo-cleanup's seals now lie in `$XDG_RUNTIME_DIR/repo-cleanup-seals-<user id>` and the reviewer guard's claims in `$XDG_RUNTIME_DIR/code-review-reviewer-claims-<user id>`; otherwise, and always on Windows, both stay in the temporary directory. A plan swept before updating, or from a session with another `XDG_RUNTIME_DIR`, is refused as never saved, naming the seals folder it looked in: run the sweep again. What is no longer read: on macOS and Linux, the `code-review-reviewer-claims` folder in the temporary directory, since the claims now carry the user id in their name; and, only where the runtime directory is followed, the `repo-cleanup-seals-<user id>` folder in the temporary directory. Either may be deleted then. Where no runtime directory is followed, `repo-cleanup-seals-<user id>` in the temporary directory is still the live seals folder, and on Windows `code-review-reviewer-claims` there is still the live claims folder: keep them.
- Pull request: #2787

### The hub guard judges where the inherited environment has git write

- Level: patch, a defect fix in a contributor-facing tool with no contract change.
- Contract: none.
- User action: none. In a clone that has opted into the guard, every command is refused while the session's environment names a guarded hub's file or folder in a `GIT_TRACE` variable, `GIT_REDIRECT_STDOUT`, or `GIT_REDIRECT_STDERR`, or the system or global configuration names one as a trace2 target (#2800). A git call or `gh` checkout is refused while the environment names a hub-held `GIT_OBJECT_DIRECTORY` or `GIT_COMMON_DIR` that is not the call's own. A worktree call whose repository shares a guarded hub's store is refused given another store or common directory, or any of `GIT_ALTERNATE_OBJECT_DIRECTORIES`, `GIT_SHALLOW_FILE`, `GIT_GRAFT_FILE`, and `GIT_REPLACE_REF_BASE` (#2800). Git run in a guarded hub is also refused given any `GIT_INDEX_FILE`, any other store, or `GIT_ALTERNATE_OBJECT_DIRECTORIES`. Restart the session without the variable, or remove the setting from a terminal.
- Pull request: #2790

### dotnet-dependencies names a --root it cannot examine

- Level: patch, a defect fix in a refusal's wording and in which entries the root search examines.
- Contract: none.
- User action: none. A `--root` folder that cannot be listed, a solution in it that cannot be examined, or a `--root` whose own stat fails, ends with `FAILED <path> cannot be examined: <reason>`. Before, it ended with the operating system error's own text. A `--root` holding an unrelated file whose stat fails is now answered, where that stat stopped the run.
- Pull request: #2786

### The deployer needs Python 3.12.0 or newer

- Level: minor. A raised tool floor, which would be major after 1.0.0: `deploy.py` refuses a Python older than 3.12.0, every 3.11 release included, before it changes anything, and `python deploy.py check` reports one as `OUTDATED`.
- Contract: `deployer/tools.py`.
- User action: install Python 3.12 or newer before updating, as "Installing the tools" in docs/installation.md says; on Python 3.12 or newer, none.
- Pull request: #2789

### Refusals name a path of the wrong kind, or one that cannot be examined, as such

- Level: patch, refusal wording only.
- Contract: none.
- User action: none. `repo-cleanup` refuses a `--repos-root` as `--repos-root <path> is missing`, `is not a folder`, or `cannot be examined: <reason>` (was `<path> is not a directory` for nothing there, and `<path> cannot be examined: <error>`).
- Pull request: #2784

### dotnet-dependencies names an Import of a folder as not a file

- Level: patch, report wording and a defect fix.
- Contract: none.
- User action: none. An `<Import>` whose path names a folder, or anything else that is not a file, is reported against its path with the reason `not a file`, where it was reported as `the Import of <path> is not read: the file it names is not found`. A config file beside a project whose stat fails is reported against that file and the project's other configs are still read, and a NuGet cache or package entry a stat cannot examine is named itself, never the folder above it.
- Pull request: #2782

### A listed C# file or a sibling's scripts of the wrong kind, or that cannot be examined, are named so

- Level: patch, refusal wording only.
- Contract: none.
- User action: none. `dotnet-format`'s layout check refuses a listed path that is a folder as `<path> is not a file` (was `does not exist`) and one it cannot examine as `<path> cannot be examined: <reason>` (was the stat's own error). A skill script whose sibling's `scripts` is a file, or cannot be examined, ends with `FAILED MissingSibling: skill <name>'s scripts <path> is not a folder` or `... cannot be examined: <reason>`, where it said the sibling had no scripts and asked for a redeployment, or ended in a traceback. `deploy.py` refuses a `deploy-meta/<name>.json` whose `skills/<name>` is a file as `ERROR: skills/<name> is not a directory` (was `deploy-meta/<name>.json has no matching skill directory`).
- Pull request: #2778

### The hub guard refuses git calls given an inherited `GIT_INDEX_FILE` that points into a guarded hub or is relative

- Level: patch, a defect fix in a contributor-facing tool with no contract change.
- Contract: none.
- User action: none. In a clone that opts into the hub guard, a session started with a `GIT_INDEX_FILE` that points at a guarded hub's index, or at another file a guarded hub holds, now runs no git call, except a call in a task worktree given a file in that worktree's own git directory, such as its `index` or `index.lock` (#2790), which is accepted. While a hub is guarded, a session started with a relative `GIT_INDEX_FILE` runs none either. Restart the session from an environment without the variable, or run the command from a terminal.
- Pull request: #2769

### A skill, bundle, or agent name, or a renamed old name, with consecutive hyphens is refused

- Level: minor. Before 1.0.0 this carries a change that narrows what a source may hold, which would be major later.
- Contract: none.
- User action: none for this repository's skills. In a source of your own, rename any skill, bundle, or agent whose name holds `--`, such as `pdf--processing`. Until you do, every run is refused before any change, `--uninstall` included. A `renamed` entry cannot carry the old name, since an old name with `--` is refused there too, so rename it with no entry, and expect the following from the next deployment:
  - An opt-in skill is no longer requested, so `--all` drops it: the old copy is removed and the new name is not installed. Request it again with `--include <new-name>`.
  - A copy you modified locally is kept, preserved under the old name, not removed. An unmodified copy is removed.
  - The new name is installed as a new skill when `--all` or your selection includes it.
- Pull request: #2773

### A symbolic link to nothing reads as missing, never as "not a file"

- Level: minor, refusal wording, a defect fix, and a new refusal no document promised: `next-role`'s refusal of a result file that is a link to nothing. Before 1.0.0 a minor carries this.
- Contract: none.
- User action: none. A symbolic link whose target does not exist now reads as the path missing wherever the skills, the deployer, and the repository's tools ask whether a file or folder is there. Refusals that said `is not a file`, `is not a folder`, or `not a file: <path>` for such a link now use the missing wording: for example `audit-skill` says `FAILED file not found: <path>`, the deployer's lock says `Lock exists but has no metadata (may be initializing).`, and `curate-agent-memory skill-source` notes `<path> is missing`. A reader that takes a missing file as empty, such as the dashboard's tracker record, now takes the link as empty too, and the next write replaces the link rather than creating the file it points to. `python -B tests/run_validation.py --pr-title` and `--pr-body` now say `does not exist` for a missing file, and still say `is not a file` for a folder. The code-review pipeline's `next-role` refuses a role whose result file is a link to nothing with `FAILED <role>'s result file <path> is a link to nothing, which a reviewer's write would follow; remove it, then run next-role again`, and `audit-ai-config` reports an `@import` that is a link to nothing as naming no file.
- Pull request: #2772

### audit-skill's inventory prints UNREADABLE in place of a cost, and dotnet-format's failed git listing names git's reason

- Level: patch, a defect fix that brings two status lines to what their skills already promise; no line is added, renamed, or removed.
- Contract: `audit-skill` `FILE`, `audit-skill` `TOTAL`, `dotnet-format` `FAILED`. For the skill's own Markdown that is not UTF-8 text, `inventory` prints only `UNREADABLE <path> <reason>`, with no `FILE` line, and counts nothing in `TOTAL`. `dotnet-format`'s `FAILED` line for a failed git listing reads `git <arguments> failed: <reason>`, the reason git's stderr on one line, or `exit code <n>`.
- User action: none.
- Pull request: #2765

### The update's own pin is any release tag on the pinned commit

- Level: minor, a defect fix that narrows which pins stop the update, and moves a pin set by hand with an older release's full ref, which it kept before. Before 1.0.0 a minor carries this.
- Contract: `update-coding-agent-skills` `PINNED`, `update-coding-agent-skills` `FAILED`.
- User action: if this defect already stopped your update with `PINNED refs/tags/<tag> <commit>`, where `<tag>` is a release on the deployed commit, run the update once with `--unpin`: the installed copy is the old one, which keeps reporting `PINNED` until a deployment replaces it, and from then on the update handles the pin itself. Otherwise none. `PINNED` no longer stops the update for a pin named `refs/tags/<tag>` when `<tag>` is any release tag on the pinned commit, not only the last, so a later release tagged on that commit no longer leaves the installation stuck. If you pinned by hand with the full name of an older release on the same commit as a later one, as in `deploy.py --all --at refs/tags/v1.0.0` where `v1.0.1` names the same commit, the update now moves that pin. Pin with the tag's short name, `--at v1.0.0`, to keep it. A pinned commit the clone does not hold now ends with `FAILED cannot read the release tags naming the pinned commit <commit>: <reason>` (was `reaching`). The deployer's matching refusal says `the release tags naming it`.
- Pull request: #2761

### repo-cleanup keeps its seals in a folder of your own and refuses one that is not

- Level: patch, a defect fix that moves where the seals lie and adds a refusal.
- Contract: none.
- User action: on macOS and Linux, run a fresh sweep after updating. The old `repo-cleanup-seals` folder is ignored there, so a plan or sweep record a sweep wrote before the update fails closed with `is not a plan repo-cleanup saved at this path` (or `sweep record`) until a new sweep saves it again. The seals now lie in `repo-cleanup-seals-<your user id>`, in the folder the entry "repo-cleanup seals and reviewer guard claims move to the runtime directory where one is set" names, and the old folder can be deleted. On Windows the folder keeps its name and nothing is needed. If a command prints `FAILED the seals folder is not yours alone: ...`, the folder is a link, not a directory, owned by another account, or writable by others: do as the line says, then run the sweep again.
- Pull request: #2757

### The Copilot CLI review host loads no skill or agent from the reviewer, the run, or the folders above it

- Level: patch, a defect fix that narrows what the Copilot CLI host loads.
- Contract: none.
- User action: none. A Copilot CLI review now adds only the run directory, excludes its skills from discovery, refuses a run directory holding `.github`, `.agents`, or `.claude`, and starts Copilot in a workspace that is a git repository of its own.
- Pull request: #2752

### update-coding-agent-skills and dotnet-format report a fetch that failed in the clone, or never ran, as itself

- Level: patch, a defect fix: two failures move from a status that blamed origin to the status that names them, and an empty commit list becomes an `UNLISTED` line the contract already defines.
- Contract: `update-coding-agent-skills` `FETCH_FAILED`, `update-coding-agent-skills` `FAILED`, `update-coding-agent-skills` `UNLISTED`, `dotnet-format` `FETCH_FAILED`, `dotnet-format` `FAILED`.
- User action: none. When `update-coding-agent-skills` prints `FAILED remote_refs.py fetch failed:` with a lock or write error, fix the clone as git says, for example by removing a stale lock file once no git process runs there, and rerun it. An `UNLISTED` line after `MAJOR_UPDATE` or `UPDATED unknown..<tag>` means the commits could not be listed, not that there are none. In `dotnet-format`, a git that cannot start ends the run with `FAILED git could not fetch origin: <reason>` and exit 1, where it printed `FETCH_FAILED` and exited 0.
- Pull request: #2751

### The hub guard's hook starts Python as `python3` where no `python` is on `PATH`

- Level: patch, a defect fix in a repository development hook.
- Contract: none.
- User action: none. A contributor whose guarded clone was blocked because no `python` was on `PATH` can remove any `python` link they added to work around it; the hook now finds `python3`.
- Pull request: #2745

### audit-ai-config audits a SKILL.md spelled in another case where its folder folds case, and skips @path imports in every fence

- Level: patch, a defect fix with no contract change.
- Contract: none.
- User action: none. Where a skill's folder folds case, as by default on macOS and Windows and on a Linux file system that folds case, a skill whose main file is `skill.md` is audited like `SKILL.md`, so findings for it may appear for the first time. A `@path` inside a fenced code block is no longer read as an import when the fence has an info-string line in its body or sits in a blockquote or list item.
- Pull request: #2749

### audit-skill carries the needs of an invoked skill whose SKILL.md is spelled in another case

- Level: patch, a defect fix with no contract change.
- Contract: none.
- User action: none. Where a sibling skill's folder folds case and holds `skill.md`, the skills that invoke it now show its needs in their `RUNTIME_NEEDS` lines.
- Pull request: #2749

## v0.14.0

Level: minor.

### Refusals name a path that cannot be examined, or one of the wrong kind, instead of calling it missing

- Level: patch, refusal wording only.
- Contract: none.
- User action: none. `review-document` refuses a document with nothing there as `<path> is missing` (was `is not a file`), `review-insights` refuses a report as `Cannot read insights report <path>: it is missing` (was `no such file`), `dotnet-dependencies` refuses a `--root` with nothing there as `<path> is missing` (was `is neither a solution file nor a directory`), and `curate-agent-memory` refuses a memory directory it cannot examine as `FAILED memory directory <path> cannot be examined: <reason>`. Elsewhere a refusal that called a folder in a file's place, a file in a folder's place, or a path a stat could not examine missing now says `is not a file`, `is not a folder`, or `cannot be examined: <reason>`, `--migrate-from` says `destination is not a directory` or `a file`, and `python tools/worktrees.py list` shows a file in a worktree's place as `not a folder`.
- Pull request: #2714

### The reviewer guard refuses a folder spelled with a sign NTFS keeps apart from a letter

- Level: patch, a defect fix that narrows what the reviewer guard admits to what the file system takes as one folder.
- Contract: none.
- User action: none. A reviewer that writes its result through a folder spelled with the Kelvin, Angstrom, or Ohm sign in place of the run's `K`, `Å`, or `Ω`, or in another case below a network share, is now refused.
- Pull request: #2711

### audit-skill reads built-in agents, SKILL.md, and exit calls as the runtime and validation do

- Level: patch, a fix of false findings with no contract change.
- Contract: none.
- User action: none. On a case-sensitive file system, rename a skill's `skill.md` to `SKILL.md` if `audit-skill` no longer finds it. The runtime does not open it under that name either.
- Pull request: #2713

### code-review refuses a `reviewer_root` that ends in whitespace or holds a line break

- Level: patch. It moves a refusal every run already hit to configuration time.
- Contract: none.
- User action: none for most users. If `review_config.py validate` now refuses your `reviewer_root` with "must be a non-empty trimmed single-line string", rename or move that checkout to a path without trailing whitespace or a line break and update `reviewer_root` to match.
- Pull request: #2710

### audit-ai-config's relay names the effective sources, and a configuration folder the audit skips is named

- Level: minor, a new output line: the relay prints a `FINDING` line for every `layering` finding, and the inventory a new `WARNING` for a folder it does not audit; nothing is asked of the user.
- Contract: `audit-ai-config` `FINDING`.
- User action: none. The relayed report now includes a `FINDING` line for every `layering` finding, so the skill reads each surface's effective sources from it. A nested checkout, such as a submodule, or a link back into a folder, below `.github/agents`, `.claude/agents`, `.claude/rules`, `.github/instructions`, or a skill folder, is reported as an inventory `WARNING`, `Folder not audited: <reason>`, since the audit does not read the agents, rules, or skills inside it.
- Pull request: #2707

### Release notes keep every pull request's upgrade note, and a body's entry heading must be new since the tag

- Level: patch. A fix for contributors: an older pull request's upgrade note that shared a heading with a newer one was dropped from the release section, and a fenced example line was read as an entry's field.
- Contract: none.
- User action: none for a user who deploys. A maintainer who sees a `SHARED` line from `tools/release_notes.py` merges the entries it names into one. A contributor whose body reuses an upgrade-note heading from since the last tag gives the entry a heading of its own.
- Pull request: #2709

### The runtime canary refuses a records line that is JSON but no object

- Level: patch, a defect fix in a repository development tool.
- Contract: none.
- User action: none. A contributor running the runtime canary sees a run whose records file holds such a line fail by its line, rather than being judged from the rest.
- Pull request: #2706

### Linux is a supported platform

- Level: minor, a platform the deployer and the skills now support.
- Contract: none.
- User action: none. On Linux or WSL, follow "On Linux" in `docs/installation.md` and run the commands as `python3`.
- Pull request: #2682

### macOS is a supported platform

- Level: minor, a platform the deployer and the skills now support.
- Contract: none.
- User action: none. On macOS, follow "On macOS" in `docs/installation.md` and run the commands as `python3`.
- Pull request: #2681

### The macOS PowerShell install route is Microsoft's package

- Level: patch, documentation and install-hint wording only.
- Contract: none.
- User action: none. On macOS, install PowerShell 7 from the `.pkg` on PowerShell's GitHub releases page (`osx-arm64` for Apple silicon, `osx-x64` for Intel), as "On macOS" in `docs/installation.md` says; Homebrew has no `powershell` cask. macOS support is new in this release, so no earlier release named one.
- Pull request: #2680

### The generic reviewer's instructions are hashed at prepare, and a run fails when they change mid-review

- Level: patch. It closes a gap where a redeployment mid-review changed what the generic reviewer followed without anyone noticing.
- Contract: the `ejryan89-code-review-core` refusals of `review_pipeline.py check`, `finalize`, and `next-role` for generic reviewer instructions that changed since prepare or whose hash prepare did not record; and the record's `record.review.adapter.source_hashes`, which now names `suite:generic-review` whenever the generic reviewer had a role.
- User action: do not redeploy the suite while a review is between `prepare` and `finalize`. A run prepared before this update that plans a generic role, or one that fails this way, is prepared again.
- Pull request: #2678

### A deployment no longer deletes a lock record a deployer from before the file lock took while it was removing a stale one

- Level: patch, a fix to the file lock #2671 introduced in this release: a deployment removes a stale `.deploy.lock.d` only while it is still the record it judged, so a v0.13.0 or earlier deployer running beside it keeps its own lock.
- Contract: none.
- User action: none. A `~/.claude/deployer/.deploy.lock.stale.<token>` folder that a deployment could not delete gets a warning on each run; delete it once no deployment is running.
- Pull request: #2677

### A local reviewer manifest in a repository nested in another working tree is refused

- Level: patch, a refusal the documentation already promised now reaches nested repositories.
- Contract: none.
- User action: if a configured `manifest` lies inside a submodule, clone, or other repository nested in a working tree of the reviewed repository, move it outside the repository and update the configuration.
- Pull request: #2676

### A reviewer file or suite profile changed after prepare now fails the pull request in every dispatch mode

- Level: patch. It closes a gap where a non-inline run, or any run after a suite redeployment, could record hashes its reviewers did not follow.
- Contract: the `ejryan89-code-review-core` refusals of `review_pipeline.py check`, `finalize`, and `next-role` for a reviewer that is not what prepare materialized, and the entrypoint check's refusals, now worded "Reviewer materialization …" instead of "Copilot reviewer materialization …".
- User action: do not redeploy the suite while a review is between `prepare` and `finalize`. A run that fails this way is prepared again.
- Pull request: #2664

### A reviewer's `trusted_ref` must be a full branch, tag, or remote-tracking ref, and a local `manifest` must lie outside the reviewed repository

- Level: minor. A configuration that loaded before can now be refused, which after `1.0.0` would be major.
- Contract: `config.repositories.<repository>.reviewer.trusted_ref`, `config.repositories.<repository>.reviewer.manifest`, and the `--ref` of `review_pipeline.py inspect-reviewer` and `validate-reviewer`, which now refuses a short name.
- User action: run `review_config.py validate`. Rewrite a `trusted_ref` such as `main` as `refs/heads/main`, a tag as `refs/tags/<tag>`, and a commit's object name as a branch or tag that holds it. Pass `--ref` to `inspect-reviewer` and `validate-reviewer` the same way. Move a local `manifest`, and the condition scripts beside it, out of the reviewed repository's checkout and its other worktrees.
- Pull request: #2672

### Deployments and reviews hold an operating-system lock, and two manual lock recoveries go away

- Level: minor, a defect fix whose arguments and exit codes are unchanged, with one new stop: a home, review archive, or state folder whose file system refuses file locks.
- Contract: none.
- User action: none. Deployments and reviews now hold an operating-system file lock, which ends with the process, so a crashed or killed run no longer leaves a lock to delete by hand. While a deployment runs, `~/.claude/deployer/.deploy.lock` exists beside `.deploy.lock.d`. A lock with no metadata is removed with a warning once it is a minute old. `ERROR: Failed to acquire lock after stale reclaim (contention).` is gone, and a lock an earlier deployment left moved aside is now a `WARNING`, not a refusal. A `.deploy.lock.stale.<pid>` folder an earlier deployer left, or a `.deploy.lock.stale.<token>` folder a deployment moved a stale record to and could not delete, is named with a warning on each run; delete it once no deployment is running. A home, review archive, or state folder on a network or synced folder that refuses file locks now stops with `Could not lock` or `Cannot lock`; move it to a local disk.
- Pull request: #2671

### Skills no longer start a git or gh wrapper script on Windows

- Level: minor, a defect fix that refuses a `.cmd`, `.bat`, or `.ps1` wrapper as the only `git`, `gh`, `dotnet`, or `dotnet-format`.
- Contract: none.
- User action: none, unless the only `git`, `gh`, `dotnet`, or `dotnet-format` on `PATH` is a `.cmd`, `.bat`, or `.ps1` wrapper, which `deploy.py check` now reports as missing; then install the program itself, from its installer or WinGet, or put its folder on `PATH`.
- Pull request: #2665

### The pull request dashboard has Repository, PR, and Status columns in every table

- Level: minor. The dashboard layout a user keeps changes on the first update, with nothing to do.
- Contract: none.
- User action: none. The next `update-pr-dashboard` run rewrites the owned section with separate Repository and PR columns and a Status column in every table. Status shows your own latest deciding review on others' pull requests, even after later comments (`Approved`, `Changes Requested`, `Reviewed with Comments`, or `Open`) and GitHub's decision on yours. Repositories in the default set are now written as `owner/repo` too. Anything that reads the dashboard's table columns by position should expect the new ones.
- Pull request: #2669

### A repository's reviewer can be read from another checkout with `reviewer_root`

- Level: minor, a new optional configuration key and a new record field and source value; existing configurations and records read as before.
- Contract: `config.repositories.<repository>.reviewer.reviewer_root`, `record.review.adapter.source_root`, `record.review.adapter.source` (`reviewer-root`).
- User action: none. To use specialists kept in another repository, set the reviewer's `reviewer_root` to a local clone's top folder and `trusted_ref` to the full ref to read it at, such as `refs/heads/main`, keep the `include` patterns in the repository's local manifest, and run `review_config.py validate`; see "A reviewer kept in another checkout" in `docs/code-review-operations.md`. Fetch that clone yourself to move its ref. A reader of review records outside this suite meets a new `review.adapter.source` value, `reviewer-root`, and the `source_root` field beside it.
- Pull request: #2655

### Repository tools mark each finding STALE

- Level: patch, since only contributors' tool output changes.
- Contract: none.
- User action: none. A contributor who reads `python tools/skill_reference.py` or `python tools/skill_shims.py` sees each finding led by `STALE `.
- Pull request: #2653

### More deployer refusals end with the step to take

- Level: patch, refusal and remedy wording only.
- Contract: none.
- User action: none. Refusals of the configuration, configure's answers, a `--canary-home`, the source tree and its metadata, rendering, and `--at` now end with the step to take on a line of their own; where a step was part of the `ERROR:` line, such as for a linked worktree or a CRLF configuration line, it now follows on its own line. A deployment stopped by unexpanded tokens, by the Bash or PowerShell syntax check of a rendered skill, or by ShellCheck now ends with the step to take, and a `source.json` that is not a file now points at `git show HEAD:source.json` for the copy to put back.
- Pull request: #2626 and #2652

### Claude Code's native reviewer subagents start at the configured effort

- Level: minor. A configured effort that Claude Code's native path used to drop now applies there, and `prepare` and `check` print `EFFORT` lines on Claude Code.
- Contract: `review-prs` `EFFORT`, `review-document` `EFFORT`.
- User action: none for a configuration that leaves `reviewer_effort` null and pins no specialist `effort`. Otherwise, Claude Code reviewers started one by one now run at that effort, as Workflow-started ones already did; clear the setting to keep the reviewer agent's effort.
- Pull request: #2650

### This repository's reviewer snapshots the hub guard's option catalogues

- Level: patch. It fixes a route that no catalogue change could reach.
- Contract: none.
- User action: on each machine that reviews this repository with `review-repository`, replace the entry's `snapshot_exclude` in the code-review configuration with the list `.claude/skills/review-repository/SKILL.md` now shows. Until then, a change to `tests/fixtures/hub-guard/` stays `INCOMPLETE` and reaches no reviewer, as before.
- Pull request: #2650

### The hub guard reads env as macOS's and the Rust coreutils' builds do

- Level: patch, a defect fix in a contributor-facing tool with no contract change.
- Contract: none.
- User action: none. In a clone that has opted into the guard, while a guarded hub is in view, `env --unset NAME` with the name as a separate word is now refused on every platform, since macOS's `env` runs `NAME` as its program; write `--unset=NAME`. `env -f FILE` and `--file=FILE` are now read, with the program after them, where they were refused.
- Pull request: #2634 and #2649

### audit-ai-config reads nested agents and Codex's retired settings, and relays plain lines

- Level: minor, a skill gains checks, an option, and the lines that option prints, and audits agents it did not read before.
- Contract: `audit-ai-config` `--relay` (exclusive with `--json`), `audit-ai-config` `REPOSITORY`, `audit-ai-config` `AUTHORITY`, `audit-ai-config` `SCOPE`, `audit-ai-config` `FINDING`, `audit-ai-config` `SOURCE`, beside the `RESULT` and `SUMMARY` lines the Markdown report already prints.
- User action: none for the skill, which runs `--relay` itself. A script that runs the engine directly and parses its default Markdown or `--provenance` output keeps getting that output, with its character entities; it gets the plain, tab-separated lines only by passing `--relay`. A repository whose `.codex/config.toml` sets `approval_policy = "untrusted"` now draws an `ERROR`; replace it with `on-request` or `never`, as Codex's configuration reference says. It may also warn of `approval_policy = "on-failure"`, of `default_permissions` set beside `sandbox_mode` or a `[sandbox_workspace_write]` table, and of a `SessionEnd` or `Interrupt` hook whose `timeout` is over 3 seconds. It now audits files in subfolders of `.github/agents` and `.claude/agents` as custom agents, under Copilot's path ID such as `team--reviewer`, so a file there that does not end in `.md` or `.agent.md`, or a Markdown file without an agent's frontmatter, now draws an `ERROR`; move such files out of the agents folders. A folder there that cannot be listed is now named as `the folder cannot be listed` with the operating system's reason.
- Pull request: #2646

### The deployer names a path it cannot examine, and `--help` exits 0 whatever the home variables hold

- Level: patch, defect fixes: each refusal now names its cause, and `--help` and usage errors exit as documented.
- Contract: none.
- User action: none. Where a stat fails, a deployment now stops with `ERROR: Could not tell whether …`, naming the path and the operating system's reason, for an owned shared asset or dependency, a configured directory, `--canary-home`, the `.git` that `--at` reads, an entry of `agents/`, or the manifest `--migrate-from` reads, where it said the path was missing; fix the permissions on the path it names and rerun. A file where a configured directory belongs is refused as `<KEY> is not a directory`. `python deploy.py --help` now exits 0, and a usage error 2, under a relative `COPILOT_HOME`, `USERPROFILE`, or `HOME`, where both exited 1; every command is still refused for a relative value. `check`'s blocked lead names every kind of problem the deploy tools have, and a previous copy whose hash cannot be taken after a committed run is kept with a warning naming why, not an `ERROR`.
- Pull request: #2635 and #2642

### `update-coding-agent-skills` keeps `FETCH_FAILED` for origin's failure

- Level: patch. It fixes a status that reported a local failure as origin's.
- Contract: `update-coding-agent-skills` `FETCH_FAILED`, `update-coding-agent-skills` `FAILED`.
- User action: none. A failure of the update's own `remote_refs.py`, such as a broken installation, now ends with `FAILED remote_refs.py <command> ...` instead of `FETCH_FAILED`; redeploy or repair the installation rather than signing in.
- Pull request: #2636

### A path the skills cannot examine is refused with the reason

- Level: patch. It fixes refusals that reported a failed stat as a missing path.
- Contract: none.
- User action: none. `repo-cleanup`, `github-activity-report --history`, and `audit-ai-config`'s MCP handshake now say a path `cannot be examined` with the operating system's error where they said it was not a repository, not a directory, or did not exist.
- Pull request: #2636

### A review reads closing issues only for a routed specialist, and keeps a refused issue counted

- Level: patch, a fix that brings the behavior to what the contract states.
- Contract: none.
- User action: none.
- Pull request: #2640

### A `.git` folder spelled in another case is recognized as its file system does

- Level: patch, a defect fix in comparisons the skills already promised.
- Contract: none.
- User action: none.
- Pull request: #2628

### Validation requires Bash 5.2

- Level: patch, a floor of the repository's own validation; the deployer checks no Bash floor.
- Contract: none.
- User action: none for a user who deploys. A contributor whose first `bash` on `PATH` is older than 5.2, such as macOS's own `/bin/bash` 3.2, installs a current one (`brew install bash` on a Mac) ahead of it on `PATH`; validation stops on an older Bash and names the floor.
- Pull request: #2627

### audit-ai-config reports every Copilot CLI built-in agent name as a collision

- Level: patch, a defect fix that brings an existing check to the runtime's documented behavior.
- Contract: none.
- User action: rename a custom agent the audit now reports, or give it another `name`. Copilot CLI never offers it to the model under a built-in agent's name.
- Pull request: #2625

### Paths and names compare as their file system compares them

- Level: patch, a defect fix in the comparison the deployer and the skills' scripts already promised.
- Contract: none.
- User action: none, in almost every case. A `repo-cleanup` plan or record saved before the update whose path lies in a Windows folder marked case-sensitive, or on a Linux file system that folds case, such as a Windows drive mounted in WSL, or holds a name written in decomposed Unicode, is named by a different seal now, so the script refuses to read it until you run the sweep again and save it anew.
- Pull request: #2619

### The adapter result schema describes the checks the validator already makes

- Level: patch, descriptions only; the accepted results are unchanged.
- Contract: `skills/ejryan89-code-review-core/references/review-adapter.schema.json`, `docs/code-review-operations-contract.md`.
- User action: none. An entrypoint reviewer that writes a `status` other than `complete`, or a `pull_number` or `head_sha` other than the request's, was already refused.
- Pull request: #2608

### audit-ai-config no longer reports a skill named code-review as a collision

- Level: patch. A defect fix: the finding contradicted GitHub's own advice for code review skills.
- Contract: none.
- User action: none. A repository that kept a review skill under another name only to pass the audit may name it `code-review`, which GitHub's code review page says makes code review more likely to use it; a custom agent named `code-review` is still an `ERROR`.
- Pull request: #2607

### The deployer runs on macOS

- Level: minor, a new platform the deployer accepts where it refused before.
- Contract: none.
- User action: none on Windows or Linux. On macOS, install the tools in "On macOS" in `docs/installation.md` and run the commands as `python3`. macOS is a supported platform from this release (#2681).
- Pull request: #2618

### `advance` reports the watermark the state holds and refuses a malformed batch file

- Level: minor, a defect fix that gives `WATERMARK` a new form and refuses a state holding one repository under two spellings; a malformed batch file gets the `FAILED` line `advance` already promised for its input.
- Contract: `review-prs` `WATERMARK`, which gains `WATERMARK <repository> unchanged: the state holds <date>` for a repository whose state already held that date or a later one, and whose `<from>` in a moved line is now the date the state held.
- User action: none. A script that reads `advance`'s lines should expect the new `unchanged: the state holds <date>` form. A review state edited by hand with a repository key in another case is now read as that repository and written back in lowercase; one with two spellings of a repository fails with `State repositories hold <repository> under more than one spelling` until you keep one.
- Pull request: #2609

### The canaries and skill evaluations refuse a Claude stream line that is no event, and the changelog watch reads GitHub's API with the job's token

- Level: patch, defect fixes in the repository's development tools.
- Contract: none.
- User action: none. A contributor running the runtime canary, the plugin canary, or `tools/skill_evals.py` sees a session whose stream holds a JSON line that is no object fail by that line, rather than being judged from the rest. `tools/skill_evals.py --write` or `--sample-read` whose results file cannot be written ends with `FAILED "<reason>"` in place of `WROTE`. `tools/runtime_changelogs.py` sends `GH_TOKEN`, when set, to `api.github.com` alone.
- Pull request: #2610

### deploy.py verify reads Codex's catalog when Codex has plugin skills

- Level: patch, a defect fix in a reader of Codex's output.
- Contract: none.
- User action: none. Where `verify` failed Codex with `its prompt input lists a skill in a shape this reader does not know: - computer-use:computer-use: ...`, it now reports each adapter.
- Pull request: #2603

### The Copilot CLI review host ignores your exported Copilot CLI settings

- Level: patch, a defect fix bringing the host to its documented isolation.
- Contract: none.
- User action: none. A `COPILOT_*` or `GITHUB_COPILOT_*` variable you export, such as `COPILOT_MODEL`, no longer reaches a code review that runs on the Copilot CLI host; `COPILOT_GITHUB_TOKEN` and `COPILOT_GH_HOST` still sign it in.
- Pull request: #2601

## v0.13.0

Level: minor.

### Deployer refusals name a step a guarded hub allows, and more of them end with a step

- Level: patch, refusal and remedy wording only.
- Contract: none.
- User action: none. A manifest a newer checkout wrote now asks you to update with `git pull --ff-only origin main`, and an unreadable `source.json` points at `git show HEAD:source.json` for the copy to put back. An unsafe shared asset name, a missing owner file during `--migrate-from`, the metadata checks of a skill, and an unreadable menu answer now end with the step to take.
- Pull request: #2567

### `inspect-reviewer` reports a local manifest it cannot examine as unreadable

- Level: patch. It fixes a status that misreported a manifest as missing.
- Contract: the `MANIFEST local` line of `review_pipeline.py inspect-reviewer`.
- User action: none. A script that reads the line should also expect `unreadable <reason>` beside `present` and `missing`.
- Pull request: #2566

### dotnet-dependencies and dotnet-format compare names as MSBuild and NuGet do

- Level: patch, a defect fix bringing the comparison to the one the consumers make.
- Contract: none
- User action: none. A package, assembly, or framework name, or a solution or project file's suffix, that differs from another only by a long s, a sharp s, the Kelvin sign, or a non-ASCII digit is now its own name, as MSBuild and NuGet read it.
- Pull request: #2565

### The canaries and skill evaluations refuse a checkout detached at a mirrored pull request head

- Level: patch. The checkout trust refusal now holds where it already claimed to, and the tools it guards are the repository's own development tools.
- Contract: none
- User action: none. A contributor who runs the runtime canary, the plugin canary, or `tools/skill_evals.py` from a detached HEAD that only a mirrored pull request ref (such as `refs/remotes/origin/pr/<n>`) holds is now refused. They read that pull request in full, then run from a branch of their own, as the refusal already asked for `gh pr checkout`.
- Pull request: #2557

### audit-ai-config's MCP handshake reports a response it refuses as refused, not as a timeout

- Level: patch, a defect fix that adds no option and changes no exit code.
- Contract: `HANDSHAKE_FAILED` gains the reason `the server's response to <method> was refused: <reason>`.
- User action: none. `deploy.py verify`'s `its skills/list answer was refused: <reason>` now covers the same forms: an answer nested past the recursion limit, and one whose `id` is spelled as a float.
- Pull request: #2549

### The hub guard reads `timeout -f` and `-p` and `sort --check-silent`, and keeps refusing the Rust coreutils' `env --file` and `--argv0`

- Level: patch, a defect fix in a contributor-facing tool with no contract change.
- Contract: none
- User action: none. In a clone that has opted into the guard, while a guarded hub is in view, `timeout -f`, `timeout -p`, and `sort --check-silent` are now understood where before they were refused; `env --file` and `env --argv0` remain refused.
- Pull request: #2556

### deploy.py verify reports a Codex skills/list answer it cannot read as refused, not as no answer

- Level: patch, a defect fix: a failure reported as a timeout now names its cause.
- Contract: `deploy.py verify` (`Cannot list its skills: its skills/list answer was refused: <reason>`, in place of `Cannot list its skills: no answer within <seconds> seconds` or `Cannot list its skills: it did not answer the skills/list request` when Codex answered with JSON the verifier does not read)
- User action: none. If you see the new reason, Codex answered with JSON that holds a repeated key, `NaN`, or a lone surrogate, which the reason names; report it.
- Pull request: #2553

### The hub guard refuses a dash value after a lone valued option, a gh flag before its subcommand, and paths past its lookup limit

- Level: patch, a defect fix in a contributor-facing tool with no contract change.
- Contract: none
- User action: none, in a clone that has not opted into the guard. In one that has, while a guarded hub is in view, a git read-only form whose valued option is written alone before a word starting with a dash, such as `git branch --format -l`, and a gh command with a flag other than `-R`, `--repo`, or `--hostname` before its subcommand, such as `gh pr -b x checkout 12`, are now refused, where before they were allowed. Attach the value, as `--format=-l`, and put gh's flags after its subcommand. With no hub in view, a command holding a part the guard does not read that names more than 32 directories is now refused rather than allowed with only the first 32 looked up.
- Pull request: #2547

### The hub guard allows only declared read-only git forms in a guarded hub

- Level: patch, a defect fix in a contributor-facing tool with no contract change.
- Contract: none
- User action: none. In a clone that opts into the hub guard, git in the hub runs only in the forms "The guard's contract" in `docs/parallel-sessions.md` lists, with options spelled in full; pull `main` with `git pull --ff-only origin main` rather than a bare `git pull --ff-only`, and run any other git from a worktree or a terminal.
- Pull request: #2472

### A review snapshot refuses another case or short name of a file it holds

- Level: patch, a fix whose refusal enforces what the snapshot already promised: no head path replaces the manifest or another snapshot file.
- Contract: none
- User action: none. A review of a pull request whose tree names the snapshot's manifest in another case, or names a file or folder the snapshot already wrote by another case or a Windows 8.3 short name, now fails before anything is written, naming both spellings, where it used to fail later with a misleading contract error. A reviewer whose declared files hold two such spellings, or, on the Copilot CLI host, a file named `materialization.json` in any case, is refused the same way; rename the declared file.
- Pull request: #2470

### The hub guard judges git's operand writers, in-place modes, and roots

- Level: patch, a defect fix in a contributor-facing tool with no contract change.
- Contract: none
- User action: none in a clone that has not opted into the guard. In one that has, while a hub is guarded the guard refuses `git interpret-trailers --in-place`, `git mailinfo`, `git merge-file` without `-p`, or `git worktree move` writing into the hub; `git checkout-index --prefix`, `git am --directory`, or `git apply --directory` pointing into the hub, from any checkout; and every `git apply --unsafe-paths`.
- Pull request: #2466

### audit-ai-config's MCP handshake bounds its writes and caps a paging cursor

- Level: patch, a defect fix that adds no option and changes no exit code.
- Contract: `HANDSHAKE_FAILED` gains the reasons `timed out sending a request` and `tools/list returned a nextCursor over 4096 characters`.
- User action: none.
- Pull request: #2465

### The update no longer asks for a credential when it fetches

- Level: patch, because it fixes a hang. No argument, status word, or exit code changes.
- Contract: none.
- User action: none. If the update stops with `FETCH_FAILED` naming a credential, run `git fetch` in the clone once to sign in, then rerun the update. The update that brings this release still runs the installed copy of `update.sh`, whose fetch may ask for a credential or wait on a remote that never answers: if it hangs, stop it, run `git fetch --tags origin` in the clone yourself, and rerun the update.
- Pull request: #2459

### The hub guard reads what git's options write and run, and refuses a writing git config

- Level: patch, a defect fix in a contributor-facing tool with no contract change.
- Contract: none
- User action: none in a clone that has not opted into the guard. In one that has, while a hub is guarded the guard refuses: a git option that writes a file into the hub, such as `git diff --output=<file>` or `git archive -o <file>`; a `git config` that writes, so turn the guard off from a terminal; a `-c` setting outside the guard's allow-list, such as `core.pager`; an option that runs a command, such as `rebase -x` or `fetch --upload-pack`; and a variable or substitution given to `diff`, `log`, `fetch`, `push`, and the other subcommands with such an option. Write such words literally. `TAR_OPTIONS`, `TAPE`, and `RIPGREP_CONFIG_PATH` are refused before any runner, `bash -c` included.
- Pull request: #2458

### A copy deleted beside a held deletion leftover is never deleted in place

- Level: patch. A rerun after a rollback or finalization stopped partway beside a held leftover now finishes instead of refusing or keeping a fragment as a backup.
- Contract: none
- User action: none. A warning may now name `.<name>.deploying-del.<token>`: delete it once nothing holds it open, as for `.<name>.deploying-del`.
- Pull request: #2455

### A skill's git and gh commands start no askpass helper

- Level: patch, a defect fix that brings the commands back to the documented "shows no prompt".
- Contract: none.
- User action: none. If a skill's push or fetch relied on an IDE's askpass dialog for a credential, configure a credential helper, or sign in to Git Credential Manager or gh, before running the skill.
- Pull request: #2454

### audit-skill reads the git subcommands a PowerShell script runs

- Level: patch, a defect fix: the runtime-support derivation now sees what the scripts it audits run.
- Contract: `audit-skill` `RUNTIME_NEEDS`, `audit-skill` `FAILED`
- User action: none. A `RUNTIME_NEEDS sandbox-network git <subcommand>` line may now name a `.ps1` script or a subcommand no literal names, such as `$sub`, and auditing a skill that has PowerShell scripts needs pwsh.
- Pull request: #2446

### A manifest whose recorded checkout is not text is refused

- Level: patch, since it refuses a malformed manifest no deployer writes, and no contract item changes.
- Contract: none
- User action: none, unless a hand edit left `source_dir` as something other than a path; the refusal names the manifest's remedy.
- Pull request: #2442

### `tools/skill_evals.py --write` keeps a model's measured row when no record of it counted

- Level: patch, a defect fix: a run that measured nothing no longer overwrites a measured result.
- Contract: none. `tools/skill_evals.py` and `evaluate-skill` are repository tools, not deployed.
- User action: none for a user of the deployed skills. A contributor who reads a `KEPT <model>` line fixes what that model's `NOT_COUNTED` lines name and runs the evaluation again to record it.
- Pull request: #2441

### The hub guard reads the git call after the `time` keyword's `--`

- Level: patch, a defect fix in a contributor-facing tool with no contract change.
- Contract: none
- User action: none, in a clone that has not opted into the guard. In one that has, a git call after `time --` or `time -p --`, such as `time -- git checkout main`, is now judged as the bare call: allowed from a worktree, and refused in the hub when it writes the hub, where before it was allowed.
- Pull request: #2440

### Values on the code-review and other skills' status lines stay on one line

- Level: patch, a fix to what the status lines print for a value holding a line break, a tab, or a control character; no line is added, renamed, or removed.
- Contract: `review-prs` `MATCH`, `review-prs` `FAILED`, `review-prs` `REPOSITORY_FAILED`, `review-prs` `NOTE`, `review-prs` `RETRY`, `review-prs` `INVALID`, `review-prs` `SKILL`, `review-prs` `UNMATCHED`, `review-prs` `REVIEWER`, `review-prs` `TOOLS`, `review-document` `DOCUMENT`, `review-document` `FAILED`, `review-insights` `FAILED`, `curate-agent-memory` `SKILL_FILE`, `repo-cleanup` `REFUSED_ENTRY`, `repo-cleanup` `POLICY`, `audit-ai-config` `FAILED`, `update-pr-dashboard` `SET`, `update-pr-dashboard` `WROTE`. Each value these and the same skills' other stdout lines print passes ejryan89-skill-core's `flat_text`, `fact_line`, or `single_line`: a tab, a control character, or a line break in it prints as a space, and a line's trailing whitespace is dropped, so one fact is one line. `repo-cleanup` prints `-` for an empty field of a `POLICY`, `ADDED`, or `REFUSED_ENTRY` line, as its other lines do.
- User action: none.
- Pull request: #2436

### audit-skill reads a git command a wrapper runs

- Level: patch, a defect fix that brings audit-skill's runtime needs to what validation and its documentation state.
- Contract: none
- User action: none. An audit of a skill whose Bash script runs `xargs git push` or a similar wrapped remote git command may now report the network need it missed.
- Pull request: #2435

### audit-ai-config names a JSON report it cannot write

- Level: patch, because the exit code is unchanged and the `FAILED <reason>` line the skill already documents gains one reason.
- Contract: `audit-ai-config` `FAILED <reason>`
- User action: none.
- Pull request: #2407

### update-coding-agent-skills says where it runs in a guarded clone

- Level: patch: a fix to the skill's guidance, with no new configuration or command.
- Contract: none.
- User action: in a clone with `coding-agent-skills.hubGuard` set, start the skill from a session outside the clone, or run its script from a terminal; from PowerShell, through `& "$env:ProgramFiles\Git\bin\bash.exe"`.
- Pull request: #2401

### A relative home folder is refused by name

- Level: patch, a defect fix: a relative `USERPROFILE` or `HOME` was read under the working directory.
- Contract: none.
- User action: none, unless your profile folder variable is a relative path; set it to an absolute one.
- Pull request: #2392

### repo-cleanup names a branch or path this plan already handled

- Level: patch, a defect fix: a branch or path the plan already deleted or removed was reported `PRESERVED`, against SKILL.md's "stays".
- Contract: `repo-cleanup` `ALREADY_DELETED`, `repo-cleanup` `ALREADY_REMOVED`
- User action: none. Naming one again prints `ALREADY_DELETED <branch>` or `ALREADY_REMOVED <path>`, still with exit 0, and the summary no longer lists it as preserved.
- Pull request: #2391

### dotnet-format's fix refuses a read-only or linked file before the formatter writes

- Level: patch, a defect fix bringing the fix to what `docs/skills.md` says it checks.
- Contract: `dotnet-format` `REFUSED`
- User action: none. `fix` prints `REFUSED <file> <reason>` for each read-only or linked file and exits 1, leaving it unwritten; make the file writable, or the path a real file, and run it again.
- Pull request: #2391

### curate-agent-memory counts the overlaps it leaves out

- Level: minor, an added report field the skill reads, which is additive under Versioning in `docs/releasing.md`.
- Contract: `curate-agent-memory` `overlaps_omitted`
- User action: none.
- Pull request: #2391

### A status override key past ten digits fails the configuration

- Level: patch, a defect fix: such a key loaded, then `update` and `override --clear` refused it.
- Contract: none
- User action: remove an override key of more than ten digits from the code-review configuration, which no GitHub pull request number reaches.
- Pull request: #2391

### A repository owner GitHub cannot have is refused

- Level: minor. A configuration naming an owner no GitHub login spells, such as `my.org/repo`, `a--b/repo`, or a 40-character owner, now fails to load, which asks its user to act; no repository GitHub holds is affected.
- Contract: none
- User action: you are affected only if a configured repository's owner holds a dot, a doubled, leading, or trailing hyphen, more than one `_`, or more than 39 characters. Correct it to the owner's login as GitHub shows it.
- Pull request: #2393

### Reviewers link only the same defect as a repeat

- Level: patch, a defect fix: a second defect in the same code no longer closes with the first.
- Contract: none
- User action: none.
- Pull request: #2393

### update-coding-agent-skills names git's reason when git fails, and compares release numbers of any length

- Level: patch. The status words and exit codes are unchanged. Only the reasons a `FAILED` line gives change, a `FAILED` line now always comes before anything is merged, and one case moves from `NOT_FAST_FORWARD` to `FAILED`.
- Contract: `update-coding-agent-skills` `FAILED`, `update-coding-agent-skills` `NOT_FAST_FORWARD`.
- `FAILED not a git repository: <clone>` becomes `FAILED cannot read <clone> as a git repository: <git's reason>`.
  - New reasons:
    - `FAILED cannot look up refs/heads/main: <reason>`;
    - `FAILED cannot tell whether refs/heads/main is an ancestor of refs/remotes/origin/main: <reason>`;
    - `FAILED cannot read the branch the clone is on: <reason>`;
    - `FAILED cannot read the commit the clone is on: <reason>`;
    - `FAILED cannot read the branch or the commit the clone is on: git named none`;
    - `FAILED cannot create a temporary file for git's errors: <reason>`;
    - `FAILED cannot compare release <current> with <target>: <reason>`.
- `FAILED cannot compare release tag <tag>: its <part> version has more than 18 digits` is gone, because such a release now compares exactly.
- The short-name failures of main before and after the fast-forward and of the deployed commit now stop before the checkout, leaving the clone as found.
- A `merge-base` that warns before exiting 1 is a `FAILED` line rather than `NOT_FAST_FORWARD`.
- User action: none.
- Pull request: #2382

### The hub guard refuses any slash word to Windows sort or find that isn't exactly a safe option

- Level: patch, a contributor-facing tool refusing more spellings of an option it already refused.
- Contract: none
- User action: none, in a clone that hasn't opted into the guard. In one that has, on Windows and while a guarded hub is in view, give `sort` and `find` paths that don't start with a slash, such as `./x` or `C:/x`, and write each slash option as a word of its own, in ASCII, with any value in the next word. `sort` there takes only the dash options `-r`, `-R`, and `-M`.
- Pull request: #2386

### dotnet-format reads `.editorconfig` lines as the compiler does

- Level: patch, a defect fix that brings the reading in line with the compiler.
- Contract: none.
- User action: none. A setting written with `:` or followed by a comment is now read, so `config` may stop reporting it as missing.
- Pull request: #2383

### audit-ai-config refuses a non-finite hook timeout and follows `CLAUDE.local.md` for AGENTS.md scope

- Level: patch, a defect fix in what the audit reports.
- Contract: none.
- User action: none. A Codex hook with `timeout = inf` or `nan` is now an `ERROR`, and a repository with only `AGENTS.md` and `CLAUDE.local.md` is no longer audited for Claude Code.
- Pull request: #2383

### The code-review configuration accepts an optional `reviewer_model`

- Level: minor. Additive: an optional key, null by default, so a configuration without it behaves as before; a previous release refuses a configuration that has it.
- Contract: `docs/code-review-operations-contract.md`
- User action: none. To run reviewers on a model by default, set `reviewer_model` to `sonnet`, `opus`, `haiku`, `fable`, or `inherit`; a specialist's own `model` still wins.
- Pull request: #2378

### The hub guard reads runners' and programs' options by an allow-list

- Level: minor, a contributor-facing tool's contract changing what it refuses.
- Contract: none
- User action: none, in a clone that has not opted into the guard. In one that has, while a guarded hub is in view, a command that gives a runner, `find`, `rg`, `sort`, or `tar` an option off its allow-list, or an abbreviated long option, is refused, and so are `tar`'s extraction and `-C`. Spell the option in full, or leave out an option that changes where the command runs or writes a file the command does not name; extract an archive outside a guarded hub's view.
- Pull request: #2371

### A repository Windows cannot keep in a folder of its own is refused, and its archived records are no longer read

- Level: minor. Before `1.0.0` a refusal that asks some users to act is a minor unless it only enforces a promise the documents already made, and none promised this one. It removes access to existing data: on every platform, a review, re-review, or `review-insights` report of such a repository is refused, `update-pr-dashboard`'s collection of a set holding it fails with the reason and, as any repository's failure does, writes no collection, the records an earlier release archived for it are no longer read, and a hand-written `reviewers/<owner>/<name>/manifest.json` for it is no longer found. On Windows those records had shared another repository's folder.
- Contract: none
- User action: you are affected only if a configured repository's owner or name ends in a dot, such as `owner/a.`, or is a Windows reserved device name, alone or before an extension (`con`, `prn`, `aux`, `nul`, `com0` to `com9`, `lpt0` to `lpt9`, `conin$`, `conout$`, such as `owner/con` or `owner/nul.js`); the refusal names the identity and the folder under `archive_root` it no longer reads or writes. No supported route reviews such a repository: remove it from your repository sets, and keep or move aside its folder under `archive_root` and its `reviewers/<owner>/<name>` folder, which nothing reads. On Windows, the records under the trimmed name's folder (`owner/a` for `owner/a.`) are that other repository's and its own mixed, and no record says which is which.
- Pull request: #2374

### A pull request adding a file named by whitespace alone is reviewed

- Level: patch, a defect fix: the review, review-document, and the tracker refused the whole file listing.
- Contract: none
- User action: none.
- Pull request: #2374

### review-insights names a guidance file it would not follow through a link, and a stopped search only when pairs were left

- Level: patch, a defect fix: the lines now say what the search and the read did.
- Contract: `review-insights` `GUIDANCE_UNREADABLE` `GUIDANCE_SEARCH_STOPPED`
- User action: none. `GUIDANCE_UNREADABLE` now also names a file reached through a link in the checkout, such as a `CLAUDE.md` linked to `AGENTS.md`; `GUIDANCE_SEARCH_STOPPED` appears only when the search left pairs uncompared, and its `pairs=` counts the pairs compared.
- Pull request: #2374

### A run's journal beside no manifest is refused, never rolled back

- Level: minor. The fix adds a refusal that takes back an automatic recovery the documents promised: a journal an earlier release left on a first deployment it never committed was rolled back, and is now reconciled by hand, so before 1.0.0 it is a minor rather than a patch.
- Contract: none
- User action: none, unless a deployment or dry run stops with `The manifest <path> is missing, but run <run-id>'s journal remains`. If you moved the manifest aside, put it back and rerun. Otherwise the run is one an earlier release left unfinished on a first deployment, before any manifest existed, and it was not committed: reconcile it by hand as "When recovery fails" in `docs/recovery.md` describes for a run that was not committed, then rerun with `--dry-run`.
- Pull request: #2375

### A day over GitHub's search cap is searched again in parts instead of being reported as capped

- Level: minor. Counts that were capped at 1000 results for a day now include every result whenever a second date can separate them, and the `WARNING` remains only for a part that still exceeds the cap. A run that meets such a day takes several minutes longer for each one.
- Contract: none
- User action: none. A month a history file records as `capped`, including one an earlier version capped, is now searched again on every run instead of being read back. The `WARNING` that said such a month "is read from the history file" is gone. While the month's search is still capped, the run shows the search's own `WARNING`. Once a run counts the month whole, the month is recorded uncapped and closed. The report should run in the background, since each day over the cap adds minutes no one can know in advance.
- Pull request: #2373

### A dry run can preview a source takeover

- Level: minor, a deployer flag pairing that was refused is now accepted.
- Contract: `deploy.py` `--take-over-source`
- User action: none. To preview taking a source over from a moved or re-cloned checkout, run `python deploy.py --all --take-over-source --dry-run` before deploying with the flag.
- Pull request: #2372

### A deletion the deployer stopped partway is finished, not kept as your change

- Level: patch, a defect fix: recovery no longer reports the deployer's own half-done deletion as a change made after the plan.
- Contract: none
- User action: none. A `.<name>.deploying-del` a warning names holds only what the deployer was deleting: delete it once nothing holds it open.
- Pull request: #2372

### JSON a skill, the deployer, or a tool writes is checked before it is written

- Level: patch. A value that could not be read back strictly, such as `NaN` or a lone surrogate, is now refused where the JSON is written rather than wherever it is read later. The hub guard refuses a command it would hand its PowerShell reader holding one. When a reason the hub guard or the code-review reviewer guard gives for a denial holds one, the guard still denies the call, with a fixed reason in its place.
- Contract: none
- User action: none
- Pull request: #2367

### Skills stop with their FAILED line on a file they cannot read or a git that fails

- Level: patch, defect fixes that bring each skill to the failure its documentation already names.
- Contract: `curate-agent-memory` `resolve`, `curate-agent-memory` `reindex`, `curate-agent-memory` `audit`, `flag-review-finding` `findings`
- User action: none. Where a skill now ends with `FAILED <reason>` naming a file or git's reason, such as `curate-agent-memory`'s `resolve` for a settings file it cannot read (once `NO_MEMORY_DIR` and exit 0) or `flag-review-finding`'s `findings` for a review record missing between versions, fix what it names and rerun.
- Pull request: #2366

### deploy.py names a skill folder that holds no SKILL.md

- Level: patch, a clearer refusal for the same refused source.
- Contract: none
- User action: none. `ERROR: Skill '<name>' has no SKILL.md file in skills/<name>` replaces `deploy-meta/<name>.json has no matching skill directory` when the folder is there; restore its `SKILL.md`.
- Pull request: #2366

### Every entry point states its exit codes in an exit table

- Level: patch, a contributor rule validation holds; no command changes.
- Contract: none
- User action: none for a user. A contributor adding an entry point or a subcommand writes its `Exit status:` table ("Script results" in `docs/adding-a-skill.md`) and a fault driver in `tests/malformed_input/faults_*.py`.
- Pull request: #2366

### The hub guard refuses every part of a command it does not understand

- Level: minor, a contributor-facing tool's contract changing what it refuses.
- Contract: none
- User action: none, in a clone that has not opted into the guard. In one that has, while a guarded hub is in view, a command holding a part the guard does not read, such as `export`, `eval`, `bash <script>`, a runner around git such as `timeout 60 git status`, arithmetic, a function definition, or a redirection to `"$out"`, is refused even when it names no git, where before it was allowed when the guard could model it; write it as plain commands with literal words. A hook that fails or times out now blocks the command rather than letting it run.
- Pull request: #2363

### update-coding-agent-skills names a deployed commit the clone lacks and a list git cannot read

- Level: minor, since `NOT_IN_CLONE` and `UNLISTED` are new output lines of a shipped skill, which Versioning places at minor; the rest is a defect fix.
- Contract: `update-coding-agent-skills` `NOT_IN_CLONE`, `update-coding-agent-skills` `UNLISTED`. `NOT_IN_CLONE <commit>` follows `MAJOR_UPDATE` or `UPDATED` when the clone does not hold the deployed commit `deploy.py check` names, and `<current>` or `<old>` is then `unknown`; `UNLISTED <range> <reason>` stands in place of a list of commits git could not read.
- User action: none for an installation whose clone still holds the deployed commit. Where the clone has lost it, the update that installs this change runs the installed copy of `update.sh`, which still ends `FAILED cannot read the release tags reaching the deployed commit`, and `--cross-major` does not get past that: deploy the release once by hand from the clone, with `git fetch --tags origin` and then `python deploy.py --all --at refs/tags/<tag>` (adding `--unpin` if the deployer refuses to replace a pin), as "Deploying an earlier commit" in `docs/recovery.md` describes; that records a commit the clone holds, and later updates report a lost commit with `NOT_IN_CLONE`.
- Pull request: #2344

### flag-review-finding reads a pull request number and a review version in ASCII digits alone

- Level: patch, a defect fix: a value `int()` read as another number, such as `1_0` or a digit of another script, is now refused, as "A number read from text is bounded" promises.
- Contract: `flag-review-finding` `--pull`, `flag-review-finding` `--review-version`
- User action: none. A `--pull` or `--review-version` of `0`, a negative number, or anything but ASCII digits is now a usage error that exits 2, rather than `FAILED Pull number must be positive` with exit 1 or a flag on a different number.
- Pull request: #2340

### review-document refuses a pull request whose file listing GitHub cut short or whose head moved during the build

- Level: patch, a defect fix. The skill promised to review each document a pull request changes, and a capped or mixed listing broke that promise without any sign.
- Contract: `review-document` `FAILED`, `docs/code-review-operations-contract.md`
- User action: none. For a pull request too large for GitHub's files listing, review its documents by path in a checkout of its head. After a `changed while its files were being read` failure, build again.
- Pull request: #2333

### `--at` refuses a commit that sets export-ignore or export-subst

- Level: patch, a fix that refuses a tree `--at` used to deploy other than its commit's, naming the attribute and path to remove.
- Contract: none
- User action: none, unless you deploy with `--at`, or update through `update-coding-agent-skills`, from a source whose attributes set `export-ignore` or `export-subst`; then remove those attributes from the commit or the clone, as the refusal says.
- Pull request: #2339

### `run_bounded` takes an `index_file` keyword

- Level: patch, an addition no existing caller meets.
- Contract: none
- User action: none. A skill author whose script needs git to read another index passes `index_file=<path>` to ejryan89-skill-core's `run_bounded`; a `GIT_INDEX_FILE` in a given `env` is still left out, whatever its value, as every other repository-selecting variable is.
- Pull request: #2339

### Deployment reports say when a diff is cut, and more refusals end with their step

- Level: patch, a defect fix that brings the reports to what `docs/installation.md` and `docs/recovery.md` promise.
- Contract: none.
- User action: none. A deployed file whose name is not valid UTF-8 is now refused by name: rename or remove it.
- Pull request: #2335

### A review record that is not JSON fails the insights report as an invalid pair, and a stray period folder no longer stops later reports

- Level: patch, a defect fix that brings two failures to the lines `review-insights` already documents.
- Contract: none.
- User action: none.
- Pull request: #2328

### A home, COPILOT_HOME, or CLAUDE_CONFIG_DIR that is not an absolute path is refused

- Level: patch, a fix that makes these reads follow the platform seam's rule that nothing is looked up relative to the working directory.
- Contract: none
- User action: none, unless `USERPROFILE` (Windows), `HOME` (elsewhere), `COPILOT_HOME`, or `CLAUDE_CONFIG_DIR` is set to a relative path; set it to an absolute path, or unset `COPILOT_HOME` or `CLAUDE_CONFIG_DIR`, as the refusal says.
- Pull request: #2330

### A repository whose name starts with a dot, such as an organization's `.github`, is accepted

- Level: patch, a defect fix. GitHub allows the name, and the configuration's mute list already took it.
- Contract: `docs/code-review-operations-contract.md`, `skills/ejryan89-code-review-core/references/review-adapter.schema.json`
- User action: none. The adapter schema's `repository` pattern accepts the same names, so an entrypoint reviewer's author who validates against it should take the updated schema. Every `dashboard.status_overrides` key an earlier release wrote still loads.
- Pull request: #2324

### dotnet-dependencies reads condition values as MSBuild does

- Level: patch, a defect fix that brings the condition reader to the behavior its docstring promises.
- Contract: none
- User action: none. An answer may now include or leave out an item whose condition compares numbers or booleans in a spelling MSBuild reads differently from Python, and a comparison MSBuild refuses is reported as `UNREADABLE` rather than settled.
- Pull request: #2338

### A source file or folder spelled in another case is refused

- Level: patch, a refusal of a source the deployer already could not deploy alike on both platforms.
- Contract: none.
- User action: none for this repository's source. A source of your own whose `SKILL.md`, `source.json`, `skills`, `deploy-meta`, or `agents` folder, metadata `.json`, or owned shared asset is spelled in another case is refused with the rename to make.
- Pull request: #2342

### A read-only configuration or manifest is refused rather than replaced

- Level: patch, a defect fix: the deployer now leaves a file the user made read-only as it was, on every platform, as the skills' scripts already do.
- Contract: none
- User action: none. To have `configure` or a deployment rewrite a file you made read-only, make it writable first; the refusal, `ERROR: The manifest is read-only: <path>` for the manifest, names the file, and a dry run gives it too.
- Pull request: #2337

### `curate-agent-memory` refuses to delete a read-only memory, before it deletes any

- Level: patch, a defect fix: a refusal the command promised to make before any deletion now comes first.
- Contract: none; the refusal is a `FAILED <name>: <reason>` line delete already prints.
- User action: none. To delete a memory you marked read-only, make it writable first; on Linux and macOS this is new.
- Pull request: #2332

### A deployment finishes when it cannot delete a leftover after its commit

- Level: patch, recovery and finalization now follow one documented rule, and a cleanup step after the commit no longer fails a finished deployment.
- Contract: none
- User action: none. If a deployment warns that a previous copy `could not be deleted`, delete that `<name>.deploying-bak` once nothing holds it open; the next deployment of that item refuses until it is gone.
- Pull request: #2306

### A dry run from another checkout is refused as the deployment refuses it

- Level: patch, the dry run now gives the answer the deployment gives, which `docs/recovery.md` promises: it never shows a plan or a pending recovery the deployment would refuse.
- Contract: none
- User action: none. If `--dry-run` now stops with `Source '<id>' is deployed from <path>, not from this checkout`, run it from the recorded checkout. If this checkout replaces the recorded one, deploy with `--take-over-source`, which a dry run also takes to preview the takeover. A dry run while another deployment runs now stops with `Another deployment is running`, as that deployment's own journal is not a recovery to report; rerun it once the deployment finishes.
- Pull request: #2306

### `verify` names Codex's cap on the skills budget when an adapter is omitted

- Level: patch, a reworded report line with the same status and exit code.
- Contract: none.
- User action: none. An adapter reported `OMITTED` is brought back by offering Codex fewer skills; raising `skills.max_context_tokens` helps only below the cap Codex sets, which "Checking discovery" in `docs/codex-support.md` points at.
- Pull request: #2304

### A path or folder a skill or the deployer cannot examine fails the step instead of reading as missing or empty

- Level: minor, a new value in a report field an agent parses.
- Contract: skill invocation: curate-agent-memory's report field `exists` can now be `null`, with an `unreadable` reason, beside `true` and `false`.
- User action: none. The curate-agent-memory report gives a cited path it cannot examine as `"exists": null` with an `"unreadable"` reason, apart from `"exists": false` for one that is not there. A `FAILED` line, or a deployer `ERROR: Could not ...` line, naming a folder or file now means it is there but could not be examined or listed. Fix its permissions or the share it lives on and run the step again.
- Pull request: #2282

### A deployer path that cannot be stat'ed is refused, not read as absent

- Level: patch, a defect fix: the deployer read a path it could not stat as missing, and could remove a skill whose files it could not stat, or move a pin a user made without `--unpin`.
- Contract: none
- User action: none. If `deploy.py` or `deploy.py verify` now stops naming a path and `Access is denied` or another reason, fix the permissions on the path it names and rerun. If it stops with `git --exec-path failed`, or `check` reports Git Bash `UNUSABLE`, put right what Git reports, or set `GIT_BASH`.
- Pull request: #2272

### A reviewer manifest's specialist can route on the title, choose its pull-request texts, and be given the issues the pull request closes

- Level: minor, a new optional manifest field and a new record field, both backward compatible.
- Contract: `docs/code-review-operations-contract.md` (`specialists-manifest.specialists[].title_types`, `specialists-manifest.specialists[].inputs`, `request.pull_request.closing_issues` and its `issues[]` with `unreadable`, `record.pull_request.closing_issues` and its `issues[]` with `unreadable`, `fixture-pull.closing_issues[]` with `unreadable`), `review-prs` `validate-reviewer` `TITLE`
- User action: none. A manifest that uses neither field reviews as before.
- Pull request: #2271

### A configuration path that cannot be examined or listed is reported, not taken for no file or an empty folder

- Level: patch, a defect fix: the audit, `dotnet-format`, and the tools read a path they could not examine or list as absent or empty.
- Contract: none
- User action: none. An audit or run that now reports such a path names it and the reason; put the kind of file or folder the runtimes read there, or make it readable.
- Pull request: #2270

### A code-review file or folder that cannot be read fails the step instead of reading as missing

- Level: patch, a defect fix.
- Contract: a migrated legacy review index (`legacy-review.json`) the file system will not let be stat'ed or read is no longer treated as unreviewed: `enumerate` and `collect` report it as that repository's `REPOSITORY_FAILED` line, and `prepare` fails naming it, rather than offering the pull request for review again. An index that is not there, or whose content is invalid, still reads as unreviewed.
- User action: none. A `FAILED` or `REPOSITORY_FAILED` line naming a flag store, batch state, legacy index, review record, archive folder, run file, insights report, or tracker record now means it is there but could not be read; fix its permissions or the share it lives on and run the step again.
- Pull request: #2269

### Skills report a file or folder they cannot look at instead of treating it as missing

- Level: patch. A defect fix: an unreadable path read as absent, or a folder that could not be listed read as empty, gave an empty answer or let a change go ahead, such as a skill not found, no metadata, a worktree with nothing to lose, an orphan already gone, or a new output folder. The lines are the ones each skill already prints for an unreadable or refused input, now printed for one whose stat fails too.
- Contract: none
- User action: none.
- Pull request: #2268

### A source, staging, or backup path the deployer cannot stat is refused, not read as absent

- Level: patch, a defect fix: the deployer refused a path it could not read, but read one it could not stat as missing.
- Contract: none
- User action: none. If `deploy.py` now stops with `ERROR: Could not ...` naming the source's `.git` or the `agents` folder, or with `Cannot list the staging runs`, or recovery keeps a run it cannot read, fix the permissions on the path it names and rerun.
- Pull request: #2266

## v0.12.0

Level: minor.

### The deploy-time ShellCheck reads no settings of yours

- Level: patch. The check now judges the rendered content as the repository's rules say; a user's settings no longer narrow it.
- Contract: none
- User action: none. A ShellCheck too old to accept `--norc` fails the deployment's check: update ShellCheck.
- Pull request: #2249

### A stopped cleanup stays reported, and only offered branches are deleted

- Level: patch, a defect fix that brings repo-cleanup back to its documented behavior.
- Contract: none.
- User action: none.
- Pull request: #2250

### A `.backups` that is not a real folder is refused before the deployment changes anything

- Level: patch. The refusal enforces the order `docs/design.md` already promises ("before it changes anything"), and the action it asks is the one it names.
- Contract: none
- User action: none, unless a deployment refuses with `Backup path contains a symlink or junction` or `Backup path is not a directory`: replace that `.backups` with a real directory after checking what it holds, and rerun. On `Backup path is not writable`, give your account write access to that `.backups`, or replace it with a directory you own, and rerun. A recovery that warns it kept a previous copy as `<name>.deploying-bak` leaves that copy for you to check and move out of the root.
- Pull request: #2254

### A file the deployer or a skill cannot stat is unreadable, not absent

- Level: patch, a defect fix: the helper now does what its docstring and `docs/lessons.md` promise.
- Contract: none
- User action: none. If `deploy.py` now stops with `ERROR: Could not tell whether the manifest is there`, or the same for the configuration or `source.json`, fix the permissions on the path it names and rerun.
- Pull request: #2252

### Names on dotnet-format's lines stay on one line

- Level: patch, a fix to what the status lines print for a name holding a line break, a tab, or a control character; no line is added, renamed, or removed.
- Contract: `dotnet-format` `FILE`, `dotnet-format` `REFUSED`, `dotnet-format` `SAVED`, `dotnet-format` `UNFINISHED`, `dotnet-format` `DIAGNOSTIC`, `dotnet-format` `VIOLATION`, `dotnet-format` `FIXED`, `dotnet-format` `FAILED`, `dotnet-dependencies` `FAILED`. Each value these and the skills' other lines print is flattened: a tab, a control character, or a line break in it prints as a space, so one fact is one line. `dotnet-format` now also names as `SAVED` a fixed file whose name holds a line separator.
- User action: none.
- Pull request: #2253

### check names Git as needed to deploy from a Git checkout

- Level: patch, a defect fix: `check` reported ready to deploy where the deployment refuses.
- Contract: none
- User action: none. If `check` now lists `Git` as `MISSING` and is not ready to deploy, install Git as "Installing the tools" in `docs/installation.md` says, or put it on `PATH`, then run `check` again.
- Pull request: #2180

### verify reads a Codex catalog whose skill paths hold a space or a parenthesis

- Level: patch, a defect fix: a catalog verify refused as a shape it does not know is read as Codex wrote it.
- Contract: none
- User action: none. A profile folder whose name holds a space or a parenthesis no longer makes `python deploy.py verify` fail Codex when Codex names its skills by absolute path.
- Pull request: #2179

### dotnet-format's layout fixer refuses a read-only file per file and checks every file before the first write

- Level: patch. A fix: `--fix` and `--apply` now refuse a read-only file with a `REFUSED` line and carry on, where they used to stop with `FAILED` after part of the tree was changed.
- Contract: `dotnet-format` `REFUSED`, `dotnet-format` `FIXED`
- User action: none.
- Pull request: #2158

### A state file an earlier release wrote with a lone surrogate is refused

- Level: patch, a defect fix: this release's JSON reader refuses a lone surrogate (#2061), and the refusal of such a state file now says why and what to do.
- Contract: none
- User action: none, unless a deployment stops with `holds a lone surrogate` for the manifest, or with a malformed journal entry or lock metadata that holds one. Then follow "A state file that does not read" in `docs/recovery.md`. For the manifest, put back a copy you trust, or move it out of `~/.claude/skills` and run `python deploy.py --all --dry-run`. A journal's run is reconciled as "When recovery fails" describes, and a stale lock is removed.
- Pull request: #2121

### A read-only file a skill would replace is refused

- Level: patch, a defect fix. The refusal makes Linux behave as Windows already did, and keeps the protection the user set on the file.
- Contract: none
- User action: none, unless you keep a file a skill writes read-only, such as a dashboard, history, or plan file. Make it writable before running the skill; the failure line names the file. `dotnet-format`'s layout fixer instead skips such a file with a `REFUSED` line and goes on, as the entry for #2158 says.
- Pull request: #2117

### `deploy.py check` names a tag holding a Unicode line separator

- Level: patch, a fix: a valid tag name no longer fails the check.
- Contract: none.
- User action: none.
- Pull request: #2115

### Status overrides that render one heading share one tracker section

- Level: patch, a defect fix: the contract row now states the comparison the tracker applies, which only merges sections that already showed one heading.
- Contract: `update-pr-dashboard` `status_overrides`
- User action: none.
- Pull request: #2069

### dotnet-format refuses an absolute file-list entry or solution, and reads its file list NUL-separated

- Level: patch, a defect fix: the scripts now apply the refusal their contract already stated, and the file list is internal to one run of the skill.
- Contract: `dotnet-format` `REFUSED`, `dotnet-format` `FILE_LIST`
- User action: none. A file list saved from an earlier version is refused; run the skill again to write a new one.
- Pull request: #2059

### A status override spaced like a computed state is refused, and spellings of one status share a section

- Level: patch, a defect fix; the newly refused value already rendered a duplicate computed section.
- Contract: none
- User action: if `update-pr-dashboard` now fails naming a status override that duplicates a computed tracker state, set that pull request's override to another status, or clear it, with `dashboard_pipeline.py override`.
- Pull request: #2014

### Review records count each reviewer's searches, and the report notes a reviewer that read no source of a large change

- Level: minor. An addition: each reviewer the guard held records `searches`, its searches of the source snapshot (a `Grep` of a folder, a `Glob`, or a `source-search`), apart from `files_read`, null when not counted; the report's Reviewers table gains a **Searches** column and a line saying what each read column measures; and a report notes each reviewer that read and searched no source when the pull request changes more lines than the new configuration value `unread_source_lines` (200 by default). The note changes no verdict. An earlier release refuses a record that has `searches`, and a canary's `STATS` reviewer lines end in `searches=<n>`.
- Contract: `docs/code-review-operations-contract.md`
- User action: none; set `unread_source_lines` in the code-review configuration to change when the note appears.
- Pull request: #2001

### A finding linked to one of another category is a new finding

- Level: patch. A fix: a reviewer's link across categories was recorded as a repeat, which hid the new finding.
- Contract: none
- User action: none. A re-review may now show a finding as new, and count it, where it showed a repeat before.
- Pull request: #2000

### A report's severity headings and the dashboard's Findings cell name repeats

- Level: patch, a display fix with no contract change.
- Contract: none
- User action: none. A severity heading with repeats now reads like `SUGGESTIONS (2 issues, 3 repeats)`, and the dashboard's Findings cell like `2S open (3 repeats)`; both still count each problem once. A dashboard collected before updating shows no repeats until its next update.
- Pull request: #1993

### A review that ran several specialists keeps each one's summary

- Level: patch, a defect fix whose record change is an optional field older records omit.
- Contract: `record.review.reviewers[].summary`
- User action: none. A record written by this version holds each specialist's own summary on its reviewer run, and its stored combined summary labels each role as `role: text` without bold markers; a reader of records that relied on the `**role:**` markers reads the per-reviewer `summary` instead. An earlier release refuses a record that has a reviewer's `summary`, as it refuses one with `searches` (#2001).
- Pull request: #1992

### verify and the shepherd refuse an answer of a shape they do not know

- Level: patch, a defect fix: each ends such an answer in the failure it already reports for one it cannot read.
- Contract: none
- User action: none
- Pull request: #1988

### A reader names a section or setting of another kind instead of reading it as empty

- Level: patch, a defect fix: each reader ends such input in the failure or report it documents.
- Contract: none
- User action: none
- Pull request: #1987

### Input nested past the shared depth limit is refused by name

- Level: patch, a defect fix: each parser ends such input in the refusal it documents.
- Contract: none
- User action: none
- Pull request: #1986

### audit-skill refuses a plugin hooks file it cannot read whole

- Level: patch, a defect fix: the scan ends in the refusal it already documents for a hooks file it cannot read.
- Contract: none
- User action: none
- Pull request: #1981

### `check` and `--at` name Git's reason when Git cannot read the checkout

- Level: patch, a fix: a refusal that misnamed its cause now names it, and no command, option, or file format changes.
- Contract: none.
- User action: none. Where `check` or `--at` now stops with Git's reason, put right what Git reports in the checkout, then retry.
- Pull request: #1966

### A JSON or XML file nested past 100 levels is refused by name

- Level: patch, a defect fix: each reader ends such a file in the refusal it documents, and no shipped file nests near the limit.
- Contract: none
- User action: none
- Pull request: #1972

### A guarded reviewer may read a snapshot file whose path no UTF-8 log can hold

- Level: patch, a fix: such a Read was denied as a call the guard could not evaluate, though it lay inside the reviewer's run.
- Contract: none
- User action: none. The read goes uncounted in the reviewer's `files_read` and `bytes_read`.
- Pull request: #1979

### A git failure in curate-agent-memory, the code-review pipeline, or review-document is reported, not taken for absence

- Level: patch, a defect fix: each names git's reason where it used to go on as if something were absent.
- Contract: none.
- User action: none. If one of them now fails naming git, fix what git names, such as a broken ref or an unparsable `.git/config`.
- Pull request: #1959

### A ref git cannot read is reported, not taken for missing

- Level: patch, a defect fix: repo-cleanup and dotnet-format report git's reason where they used to go on as if the ref did not exist.
- Contract: none.
- User action: none. If repo-cleanup now reports `ERROR git ... failed in <repository>` or dotnet-format `git could not resolve`, fix what git names, such as a broken ref file or an unparsable `.git/config`.
- Pull request: #1950

### A guidance version git cannot read fails the report

- Level: patch, a defect fix: a git failure is reported as one instead of as a guidance version that is not there.
- Contract: none.
- User action: none. If `report` now prints `FAILED git could not read <path> at <commit>`, fix what git names, or point the repository's `checkout_path` at a git checkout of it.
- Pull request: #1952

### The release adds a twin sweep before tagging

- Level: patch. Maintainer-facing only: "Before tagging" in `docs/releasing.md` gains step 9, run through `audit-repository twins`; nothing changes for an installation.
- Contract: none.
- User action: none.
- Pull request: #1945

### A checkout git cannot read is reported, not taken for none

- Level: patch, a defect fix: these commands stop with git's reason where they used to go on without the repository.
- Contract: none.
- User action: none. If audit-skill, shepherd-pull-requests, or review-insights now prints `FAILED git could not read the checkout at <dir>`, fix what git names, such as an unparsable `.git/config` or a `safe.directory` entry, and run it again.
- Pull request: #1947

### Codex network reasons point to the guide

- Level: patch, since only the wording of declared reasons changes; no level, need, or behavior changes.
- Contract: `dotnet-format` `runtime_support` `codex`, `github-activity-report` `runtime_support` `codex`, `repo-cleanup` `runtime_support` `codex`, `review-document` `runtime_support` `codex`, `review-prs` `runtime_support` `codex`, `update-coding-agent-skills` `runtime_support` `codex`, `update-pr-dashboard` `runtime_support` `codex`
- User action: none. A configuration that already opens Codex's network keeps working; "Network access" in `docs/codex-support.md` gives both routes, and warns against setting a permission profile together with `[sandbox_workspace_write]`.
- Pull request: #1927

### A number past the digit limit ends in each skill's own failure

- Level: patch, a defect fix: `flag-review-finding` and `dotnet-format` end such input in their documented `FAILED <reason>` line, and `audit-skill` reports it as an `EXIT_MISMATCH` line or skips a shell exit no shell takes.
- Contract: none
- User action: none
- Pull request: #1925

### The deploy menu names an answer that is no whole number

- Level: patch, a defect fix: the menu gives its documented refusal.
- Contract: none
- User action: none
- Pull request: #1920

### A JSON integer past the digit limit is refused by name

- Level: patch, a defect fix: each JSON reader ends such a file in the refusal it documents.
- Contract: none
- User action: none
- Pull request: #1919

### A relative GIT_BASH or PROGRAMFILES is ignored on Windows

- Level: patch, a fix that makes the lookups follow the platform seam's rule that nothing is looked up relative to the working directory.
- Contract: none.
- User action: none, unless `GIT_BASH` is set to a relative path; set it to the absolute path of Git's `bin\bash.exe`.
- Pull request: #1904

### dotnet-format's and audit-ai-config's scripts refuse a `--timeout` that is no limit

- Level: patch, a defect fix: the values now refused raised, ran without a bound, or timed out every command at once.
- Contract: `dotnet-format` `--timeout`, `audit-ai-config` `--timeout`. `run_dotnet_format.py --timeout` and `mcp_handshake.py --timeout` now refuse `nan`, `inf`, zero, a negative number, and text that is not a number with argparse's usage error, exit 2, which names the value: `argument --timeout: must be a positive number of seconds, not <value>`.
- User action: none.
- Pull request: #1914

### The duplication policy refuses a shared fact restated outside its owner

- Level: patch, a contributor-facing validation change with no contract change.
- Contract: none
- User action: none for a user who deploys. A contributor who writes git's value options, a suite-name pattern such as a `test_*.py` glob, or the code-review default configuration name as a literal outside its owner now fails validation. Import the fact or call what the owner offers, such as `is_suite_name`, or sanction it with `DUPLICATION_ALLOWED` as "Validation" in `docs/adding-a-skill.md` describes.
- Pull request: #1878

### JSON a skill reads may no longer repeat a key or hold NaN

- Level: patch, a defect fix: every reader already documented refusing a file it cannot read, and JSON leaves a repeated key and `NaN` undefined.
- Contract: none
- User action: none, unless a configuration or tracker file you edit by hand repeats a key in one object or holds `NaN` or `Infinity`: the skill now refuses it with its usual failure line, naming the key or the constant. Remove the repeat and run again.
- Pull request: #1874

### update-pr-dashboard refuses a pull-request number longer than ten digits

- Level: patch, since no GitHub pull request has such a number.
- Contract: `update-pr-dashboard` `FAILED`. It now also ends `update`, `review-arguments --confirm`, and `override --set` or `--clear` given a pull-request identity whose number has more than ten digits, and `update` given a tracker input file larger than the code-review core's `read_json` reads.
- User action: none.
- Pull request: #1874

### Contributors install the development lock with hash checking and wheels only

- Level: patch. A documented command and a printed hint gain the flags CI already passes.
- Contract: none
- User action: none for a user who deploys. A contributor installs the development dependencies with `python -m pip install --require-hashes --only-binary :all: -r requirements-dev.txt`.
- Pull request: #1869

### audit-skill reads a Python script's git network calls

- Level: patch. A fix: the derivation now matches what the runtimes need, and no shipped skill's declared support changes.
- Contract: `audit-skill` `RUNTIME_NEEDS`
- User action: none
- Pull request: #1868

### dotnet-format refuses a solution outside the repository

- Level: patch, a defect fix that brings the formatter and the layout checker in line with the skill's promise to act only inside the repository.
- Contract: `dotnet-format` `FAILED`. `run_dotnet_format.py check` and `fix` and `csharp_layout.py config` now also end with `FAILED the solution <solution> is refused: <reason>` when `--solution` lies outside the repository root, through `..`, an absolute path, a network share or device form, or a symbolic link or junction.
- User action: none. The solution `resolve` chooses always lies inside the root.
- Pull request: #1870

### Codex's guide gives a permission profile for network access

- Level: patch, a documentation change to the Codex guide.
- Contract: none
- User action: none. A machine that turned the network on with `[sandbox_workspace_write] network_access = true` keeps working. To move to the permission-profile route that "Network access" in `docs/codex-support.md` now gives, remove `sandbox_mode` and `[sandbox_workspace_write]` from `~/.codex/config.toml` first, since the two do not combine.
- Pull request: #1866

### The hub guard refuses a script pwsh reads from its standard input

- Level: patch, a defect fix in a contributor-facing tool with no contract change.
- Contract: none
- User action: none, in a clone that has not opted into the guard. In one that has, while a guarded hub is in view, a command that names git and pipes a script to `pwsh`, or runs `pwsh -Command -` or `pwsh -File -`, is now refused as one the guard cannot read, where before it was allowed. Pass the script with `pwsh -Command`, which the guard reads.
- Pull request: #1865

### The hub guard refuses a script bash or sh reads from its standard input

- Level: patch, a defect fix in a contributor-facing tool with no contract change.
- Contract: none
- User action: none, in a clone that has not opted into the guard. In one that has, while a guarded hub is in view, a command that names git and pipes a script to `bash` or `sh`, or runs `bash -s`, is now refused as one the guard cannot read, where before it was allowed. Pass the script with `bash -c` or a here-string, which the guard reads.
- Pull request: #1851

### review-insights names a repository whose guidance overlap search stopped at its budget

- Level: minor, a new output line.
- Contract: `review-insights` `GUIDANCE_SEARCH_STOPPED`
- User action: none. When a report prints `GUIDANCE_SEARCH_STOPPED <repo> pairs=<n>`, a missing `GUIDANCE_OVERLAP` for that repository does not mean its guidance agrees.
- Pull request: #1864

### review-insights refuses a report with a field missing or of the wrong kind, naming it

- Level: patch. A fix: `decide`, `decide-custom`, `synthesize`, and `report` already promised a `FAILED <reason>` last line.
- Contract: `review-insights` `FAILED`
- User action: none. A hand-edited report that lacks a field now fails with a line naming the field; restore it, or run `report` again for that range.
- Pull request: #1864

### The adapter result schema reads whitespace and line ends as the validator does

- Level: patch. A fix: the schema states only what `check` already accepts and refuses, now for every character.
- Contract: `skills/ejryan89-code-review-core/references/review-adapter.schema.json`
- User action: none. A tool that validated adapter results against the schema now accepts a field holding U+FEFF and refuses one that is blank by Python's whitespace or a title broken by a Python line end, as `check` always did.
- Pull request: #1863

### configure clears a repo-cleanup list with a lone `-`

- Level: patch. A defect fix: the prompt promised an empty answer meant none, and nothing let a user clear a list already set.
- Contract: none
- User action: none. To clear `REPO_CLEANUP_REGENERABLE` or `REPO_CLEANUP_PROTECTED`, answer `-` at its prompt instead of running `configure --reset`.
- Pull request: #1862

### Manifest refusals say what to do, and print forward-slash paths

- Level: patch, a defect fix that brings refusal output in line with what `docs/installation.md` already promises.
- Contract: none
- User action: none. A manifest the deployer refuses now ends with the step to take: put back a copy you trust, or move it out of the skills folder and rerun with `--dry-run`, as "A state file that does not read" in `docs/recovery.md` describes. A manifest a newer checkout wrote asks you to update this checkout with `git pull` or deploy from that checkout. On Windows, the manifest's path and the configuration file's path in a refusal print with forward slashes, as every other deployer path does.
- Pull request: #1861

### The hub guard reads a computed PowerShell provider path as Bash reads a computed export

- Level: patch, a defect fix in a contributor-facing tool with no contract change.
- Contract: none
- User action: none, in a clone that has not opted into the guard. In one that has, a PowerShell cmdlet that writes, removes, or renames an environment variable at a path or name the command computes, such as `Set-Item $p x` or `Set-Content $p x`, now leaves a later git call that writes the checkout unplaced, so it is refused while a guarded hub is in view, as after `export "$v"=x` in Bash. Write the path out, or end it in a literal file name such as `"$dir\out.txt"`.
- Pull request: #1850

### repo-cleanup drops `summary` and `sweep --plans`, and a never-offered confirmation exits 1

- Level: minor. A subcommand and an option are removed and an exit code changes, which before 1.0.0 a minor carries. The skill's own steps never ran either removed command, and they act on the printed lines, not the exit status.
- Contract: `repo-cleanup` `summary`, `repo-cleanup` `--plans`, `repo-cleanup` `delete-local`, `repo-cleanup` `force-delete`, `repo-cleanup` `remove-directory`
- User action: none for the skill. A script of your own that ran `repo_cleanup.py summary --plan <file>` runs `report --record <plans directory>` instead. One that passed `sweep --plans <directory>` drops the option and reads the directory from the `PLANS` line.
- Pull request: #1860

### audit-skill names a missing script, an unreadable trigger scenario, and the needs of a skill it invokes

- Level: minor, since the skill prints new output lines and gives `RUNTIME_NEEDS` a new evidence kind; a user who updates needs to do nothing.
- Contract: `audit-skill` `SCRIPT_MISSING`, `audit-skill` `TRIGGER_SCENARIO_UNREADABLE`, and `audit-skill` `RUNTIME_NEEDS` (the `skill <name>` evidence)
- User action: none
- Pull request: #1853

### The hub guard notes a checkout git cannot read, and worktrees list shows a count it could not take as unknown

- Level: patch, a defect fix in a contributor-facing tool with no contract change.
- Contract: none
- User action: none. In a clone that has opted into the guard, a checkout git answers with an error for is noted on stderr instead of passed over in silence. `python tools/worktrees.py list` shows a count it could not take as `?` with the state `unknown`, where before it showed `-` and `in progress`.
- Pull request: #1846

### A malformed hooks file, file list, or memory index is refused by name

- Level: patch, a defect fix that brings each reader in line with the refusal it already documents.
- Contract: none
- User action: none.
- audit-skill's scan ends with `FAILED <file> is not a JSON object` for a plugin hooks file that is not an object, where it read it as holding no hooks.
- dotnet-format ends with `FAILED <file> line <n> holds a NUL, which no path holds` for a file list with a NUL on a line.
- curate-agent-memory ends with `FAILED <dir> is not a memory directory: its MEMORY.md cannot be read: not a file` when a directory stands in the index's place, where it said the folder holds no `MEMORY.md`.
- Pull request: #1848

### A skill whose sibling skill is missing ends with a FAILED line

- Level: patch, a defect fix that brings the missing-sibling exit in line with the "Script results" contract.
- Contract: none
- User action: none. A skill script run without a sibling skill it needs now prints `FAILED MissingSibling: skill <name> has no scripts under <folder>; <remedy>` on stdout and exits 1, where it printed the reason on stderr. A git stream that has not exited in time is now reported as `had not exited after <n> seconds` instead of `gave no output`.
- Pull request: #1840

### The merge shepherd updates one pull request at a time and can hold one from merging

- Level: patch, a change to a repository skill's behavior and status lines; nothing ships.
- Contract: none
- User action: none. A shepherd session running `shepherd-pull-requests` now meets `HELD #<number> <branch> "<reason>"` for a pull request whose body holds a line `Shepherd-hold: <reason>`, which it does not arm and whose auto-merge it turns off. It also meets the `disarmed` action, and `next-tick` on every behind pull request but the one it updates. A `HUB` line naming a hub the tick runs in and could not fast-forward now exits 1.
- Pull request: #1845

### The release and rotation briefs ask four questions, and a duplicate search says when it was cut short

- Level: patch, a change to a repository skill's briefs and status lines; nothing ships.
- Contract: none
- User action: none. `audit-repository` now prints `QUESTION <name> <what>` lines and a `question` finding field for release and rotation runs, and `MATCHES_CUT <query> <limit>` after a duplicate search that found more issues than it lists.
- Pull request: #1845

### The hub guard reads `env -C<dir>`, and only the last of several `-C`

- Level: patch, a defect fix in a contributor-facing tool with no contract change.
- Contract: none
- User action: none, in a clone that has not opted into the guard. In one that has, a git call that `env -C<dir>` starts, with the directory attached, is now judged where `env` runs it, where before it was refused as an option the guard could not read. Given two `-C`, `env` runs its command in the last one, read from where `env` starts, and the guard now judges the call there rather than at the two joined.
- Pull request: #1843

### update-pr-dashboard can mute repositories it names as untracked

- Level: minor. An addition: `repository --ignore "<owner/repo or pattern>"` records an entry in the code-review configuration's new `dashboard.ignored_repositories`, printing `IGNORED <entry>`, and `--unignore` removes one, printing `UNIGNORED <entry>`. `collect` no longer prints `UNTRACKED_REPOSITORY` for a repository an entry matches, and prints `UNTRACKED_IGNORED <count>` when it mutes any. An entry that a repository of a set matches is refused.
- Contract: `update-pr-dashboard` `repository --ignore`, `update-pr-dashboard` `repository --unignore`, `update-pr-dashboard` `IGNORED`, `update-pr-dashboard` `UNIGNORED`, `update-pr-dashboard` `UNTRACKED_IGNORED`, `config.dashboard.ignored_repositories`
- User action: none. To silence a repository you will never track, ask the skill to mute it.
- Pull request: #1841

### A deeply nested or misshapen JSON file is refused by name, not as a RecursionError

- Level: patch, a defect fix that brings each reader in line with the refusal it already documents.
- Contract: none
- User action: none. repo-cleanup refuses a cleanup policy, plan, or sweep record nested past the recursion limit with its `FAILED cannot read ...` line, and review-insights refuses such a synthesis input, or one whose seal line is not an object, with `FAILED the synthesis input ...`. Both ended in `FAILED RecursionError` or `FAILED AttributeError` before. review-document refuses a recorded file saved with a byte-order mark as not a file it recorded.
- Pull request: #1839

### github-activity-report searches only the months a history lacks, and a deployer source refuses a repeated JSON key

- Level: patch. Fixes: a gap in a `github-activity-report` history no longer re-searches the closed months after it, and a history count too long to convert is a `[history]` failure rather than an unclassified one. The deployer now refuses a `deploy-meta` file or `source.json` that repeats a key or holds `NaN`, which it used to read as one of the values.
- Contract: none
- User action: none, unless you maintain your own skill source whose `deploy-meta` or `source.json` repeats a key; remove the repeat.
- Pull request: #1844

### audit-ai-config reports new findings for Codex hooks, Copilot's reading of .claude/agents and .claude/rules, and long code-review instructions

- Level: patch. These are defect fixes that bring the checks in line with the runtimes' current documentation. No argument, status line, or exit code changes.
- Contract: none
- User action: none. On your next audit, expect these new results:
  - an `ERROR` for a Codex `prompt`, `agent`, or `http` hook, or an `mcp_tool` hook without `server` or `tool`;
  - a `WARNING` for an `async` Codex guard;
  - `copilot-agent` and `collision` findings on `.claude/agents` files;
  - a `layering` `WARNING` for an instruction file over about 1,000 lines that code review reads;
  - an inventory `ERROR` for an undecodable `CLAUDE.local.md`, `GEMINI.md`, or `REVIEW.md`;
  - `.claude/rules` listed among Copilot CLI's sources;
  - Claude Code in the scope of a repository whose only instructions are `AGENTS.md`.
- Pull request: #1842

### The hub guard's hook command notes an opt-in git cannot read

- Level: patch, since it brings the hook command to the behavior the guard's contract already states and changes no contract item.
- Contract: none
- User action: none. A clone that sees the note has a `coding-agent-skills.hubGuard` value that is no boolean or a `.git/config` git cannot parse, and the guard is not running there until it is fixed.
- Pull request: #1838

### A pin whose release tags Git cannot read is refused with Git's reason

- Level: patch, a defect fix that corrects a refusal's stated cause; nothing that ran before stops now.
- Contract: none
- User action: none. If a deployment or the update stops with `ERROR: Refusing to replace the deployment pinned with --at <ref> to <commit>: Git could not read the release tags reaching it`, put right what Git reports in the clone, then retry.
- Pull request: #1835

### A JSON file that repeats a key or holds NaN is refused, not read

- Level: patch, a defect fix that brings each reader in line with the refusal it already documents.
- Contract: none
- User action: none. audit-ai-config reports its "Could not read or parse" `ERROR` for a `.mcp.json`, `.claude/settings.json`, or other configuration file that repeats a key or holds `NaN`; curate-agent-memory refuses such a settings file as unreadable; audit-skill, review-document, and the code-review skills end in their documented refusal or `FAILED` line; and the code-review analyzer inventory lists such a `package.json` as present but unread. Such a file was read with the repeated key's last value before; remove the repeat to have it read.
- Pull request: #1830

### verify reports a Codex adapter its skills budget leaves out, and refuses a catalog it cannot read

- Level: patch. These are defect fixes in a read-only command, and no contract item changes.
- Contract: none
- User action: none. If `python deploy.py verify` reports an adapter as `OMITTED`, Codex's skills budget is leaving that adapter out of the model's catalog. Deploy fewer skills, or raise `skills.max_context_tokens` in Codex's `config.toml`, as "Checking discovery" in `docs/codex-support.md` says.
- Pull request: #1831

### A deployment refuses a deployed folder it cannot list

- Level: patch, a defect fix: a folder that could not be listed was hashed and link-checked as empty.
- Contract: none
- User action: none. If a deployment names a folder it cannot list, make the folder readable or move it out of the deployed skill, then deploy again.
- Pull request: #1824

### audit-skill's scan fails on a script it cannot measure

- Level: patch, a defect fix: a script that is not UTF-8 text or not valid Python was left out of the status-line comparison without a sign.
- Contract: `audit-skill` `FAILED`. `scan` now also ends `FAILED cannot read <path>: not UTF-8 text` or `FAILED cannot read <path>: not valid Python` for a script whose status lines it compares.
- User action: none.
- Pull request: #1824

### A skill listing in a shape verify does not know is a discovery failure

- Level: patch, a defect fix: a listing verify misread is now reported as unread.
- Contract: none
- User action: none. If a runtime release changes its skill listing, `python deploy.py verify` prints `DISCOVERY_FAILED` with the entry's shape rather than a skill missing or turned off; report it.
- Pull request: #1823

### A directory in a configuration file's place is reported, not read as no file

- Level: patch, a defect fix that brings each reader in line with the refusal it already documents.
- Contract: none
- User action: none. audit-ai-config now reports an `ERROR` (or, for the manifest, its malformed-manifest warning) where a directory stands in place of `.mcp.json`, `.github/mcp.json`, `.vscode/mcp.json`, `.codex/config.toml`, `.claude/settings.json`, or `.github/ai-config-manifest.json`, where it reported nothing before; curate-agent-memory, audit-skill, dotnet-format, and review-document end in their documented refusal or `FAILED` line where they read the directory as absent or ended in a traceback.
- Pull request: #1820

### check reports a tool whose version it cannot read as unusable

- Level: patch, a defect fix: `check` stops reporting a tool as meeting its floor without reading its version.
- Contract: none
- User action: none. If `check` now lists `gh`, `copilot`, `codex`, `dotnet`, or Claude Code as `UNUSABLE` with a `version probe` reason, run that tool's `--version` to see why it fails, and repair or reinstall it.
- Pull request: #1804

### A deployment from a Git checkout refuses when Git cannot read its commit

- Level: patch, a defect fix: the deployer kept the promise to record the source commit at each deployment by silently recording none.
- Contract: none
- User action: if a deployment stops with `ERROR: Cannot read the commit checked out in <checkout>`, install Git or put right what Git reports in the checkout, then rerun.
- Pull request: #1801

### A state file the deployer cannot read is refused by name

- Level: patch, a defect fix: these files used to end the run as an unclassified `FAILED` line, or a folder in their place read as no file.
- Contract: none
- User action: if a run stops with `Manifest is malformed` or `<file> at <path> is not a file`, follow "A state file that does not read" in `docs/recovery.md`.
- Pull request: #1801

### curate-agent-memory reads a junctioned `.claude` as a link

- Level: patch, a defect fix with no contract change.
- Contract: none
- User action: none. On Windows, a repository whose `.claude` folder is a junction now has its `settings.local.json` counted as supplied by the repository, as Claude Code counts it, so a repository-level `autoMemoryDirectory` there gets the same trust and blocking notes as one in `settings.json`.
- Pull request: #1800

### A path or glob pattern holding a C1 control is refused, and the unguarded-reviewer reason names every setting that keeps the guard's hook from running

- Level: patch, two defect fixes: a check now refuses what its contract already promised to refuse, and a refusal reason names its causes completely.
- Contract: `review-prs` `check`, `review-document` `check`, `review-insights` `synthesize`, `docs/code-review-operations-contract.md`. Its format tables refuse a `snapshot_exclude` or `reads` pattern holding a line separator beside a control character. The refusal reason, printed in `RETRY <selector> <id> <prompt file> <reason>` and `FAILED <selector> <id> <reason>`, and by `synthesize` as `FAILED <reason>`, is now `the reviewer ran without its guard: the reviewer guard never claimed this role, as when a setting keeps its hook from running (disableAllHooks; allowManagedHooksOnly, which runs no hook an agent's frontmatter declares and no plugin's hook unless managed settings force-enable the plugin; or strictPluginOnlyCustomization locking hooks, which stops the frontmatter hooks of agents in ~/.claude/agents, or agents, which stops loading those agents), the code-review-reviewer agent or its hook did not load, or another agent type ran the role; let the code-review-reviewer agent load and run its hook, or prepare the review again with --inline`. For `synthesize`, the remedy reads `or follow the prompt yourself and record its result with --inline`.
- User action: on Claude Code with managed settings, the reviewer guard runs on the deployer route only without `allowManagedHooksOnly` and without a `hooks` or `agents` lock in `strictPluginOnlyCustomization`; otherwise review with `--inline`. A `snapshot_exclude` pattern or a condition's `reads` pattern holding a C1 control or a line separator must drop it. Nothing else.
- Pull request: #1793

### audit-ai-config reads no configuration through a link out of the repository

- Level: patch, a defect fix that makes the audit keep the promise its report already makes.
- Contract: none
- User action: none. A repository whose `.claude`, `.codex`, `.vscode`, or another configuration folder or file is a link or junction out of it now gets an `ERROR` for each file the audit could not read there, beside the link's `WARNING`. The optional handshake reports such a file as `CONFIG_ERROR` and starts none of its servers.
- Pull request: #1785

### audit-ai-config holds a skill's name to its folder only where Codex reads it

- Level: patch, a defect fix that brings a check in line with the pages it rests on.
- Contract: none
- User action: none. A skill whose `name` differs from its folder is no longer an `ERROR` under `.github/skills` or `.claude/skills`. Under `.agents/skills`, which Codex reads, it is now a `codex-skill` `ERROR`.
- Pull request: #1785

### SECURITY.md names every trust-model boundary, and the Copilot CLI host's statement names policy hooks

- Level: patch. Documentation of existing behavior: the security-sensitive areas now cover a standalone document, the PDF parser, and the content of a repository a skill examines, and the bounded Copilot CLI reviewer host is described as keeping the machine's policy hooks, which it always did.
- Contract: none
- User action: none
- Pull request: #1784

### dotnet-format refuses a listed file outside the repository root

- Level: patch, a fix: the user does nothing after updating.
- Contract: `dotnet-format` `REFUSED`, `dotnet-format` `FAILED`, and the exit codes of `csharp_layout.py check`, `csharp_layout.py config`, and `run_dotnet_format.py`. `REFUSED <entry> <reason>` now also names a FILE_LIST entry that is absolute, leaves the root through `..`, or is led out of it by a symbolic link or junction. The entry is never read or written, and the command exits 1. `csharp_layout.py config` ends with `FAILED no listed file lies inside the repository root` when it refuses every entry.
- User action: none.
- Pull request: #1782

### reindex and audit no longer follow an index entry outside the memory store

- Level: patch, a defect fix that brings `reindex` and `audit` to the rule their documentation already states.
- Contract: none.
- User action: none. An `UNREADABLE` line for an entry that reaches outside the store means you need to move that memory into the store, or remove the entry.
- Pull request: #1780

### The release step that records the validation legs' seconds records each platform's

- Level: patch. Maintainer-facing: "Before tagging" step 6 in `docs/releasing.md` now records Linux and Windows seconds, `tests/validation/job_seconds.json` keys its seconds by platform, and the Linux validation job runs as two legs.
- Contract: none
- User action: none; the maintainer's release step changes, and nothing changes for an installation.
- Pull request: #1779

### The local step before a pull request is the suites a change touches and the title and body checks; `--changed` is optional

- Level: patch, since only the contributor procedure changes and nothing a deployment reads.
- Contract: none.
- User action: none for a user who deploys. Before a pull request, a contributor runs the suites the change touches one at a time, each new regression test with the fix reverted, ruff and mypy for the changed files, and `python -B tests/run_validation.py --pr-title '<title file>' --pr-body '<body file>'`, which given alone runs only the pull request checks (#1792), as "Validation" in `docs/implementing-changes.md` lists; `--changed` is optional.
- Pull request: #1776

## v0.11.1

Level: patch.

### This release is a patch, though it adds a refusal

- Level: patch. Each change since v0.11.0 is a fix. The one new user action, adding `--unpin` to move a pin you made yourself, follows from the pin promise `SECURITY.md` already makes, so the refusal that asks for it holds an existing promise rather than adding a demand.
- Contract: none
- User action: none beyond the entries below.
- Pull request: #1686

### A pin you made by hand and an installed v0.11.0 update copy

- Level: patch, a one-time step for a release-channel user who pinned by hand.
- Contract: none
- User action: if you pinned with `deploy.py --at` and follow the release channel, the installed v0.11.0 copy of `update-coding-agent-skills` never passes `--unpin` there, so the v0.11.1 deployer refuses to move your pin and the old copy's advice to rerun with `--unpin` loops. Move the pin once from the clone with `python deploy.py --all --at refs/tags/v0.11.1 --unpin`, or switch to `main` for that run by starting `update-coding-agent-skills` with `--channel main --unpin`. From v0.11.1 on, the update skill's own `--unpin` works.
- Pull request: #1686

### A pin you make by hand over the update's own release pin is yours

- Level: patch, a defect fix with no contract change.
- Contract: none
- User action: none. If you pin with `deploy.py --at <tag>` or `--at <commit>` at the commit the update's release pin already holds, your ref is recorded, and the next release stops at your pin until you pass `--unpin`.
- Pull request: #1719

### repo-cleanup's commands use a plan or sweep record only as the script last saved it

- Level: patch, a defect fix that brings the confirmation commands in line with the skill's documented promise.
- Contract: `repo-cleanup` `FAILED`. It now also ends `delete-local`, `force-delete`, `remove-directory`, `summary`, `report`, `sweep --record <dir>`, and `sweep --plans <dir>` over a directory that holds a sweep record, when the plan or record is not as the script last saved it, when a plan's repository root is no longer a Git repository or its worktree areas are not the ones a sweep derives, when a plan has a field missing or malformed (naming the field, where it ended in `FAILED KeyError` before), and when `--record` names a directory inside a skills directory.
- User action: none. A plan made before this update is refused; run the sweep again for a new one.
- Pull request: #1688

### The Mutation gate mutates only the lines a pull request changes

- Level: patch, since it changes a contributor's advisory check and no contract.
- Contract: none
- User action: none for a user who updates. A contributor's `Mutation gate` summary now counts only the mutants on the lines the pull request adds or changes, with each module's changed lines in its table, and it names each changed module whose changed lines yield no mutant.
- Pull request: #1708

### A user's pin stays theirs when an update deploys at its commit

- Level: patch, a defect fix with no contract change.
- Contract: none
- User action: none. A pin you made with `deploy.py --at` keeps the ref you gave it when a deployment, the release update's included, lands on the pinned commit. The next release then stops at your pin until you pass `--unpin`. The refusal over a pin no longer suggests deploying another commit with `--at`, which is refused too.
- Pull request: #1707

### `deploy.py --at` and the update's release channel no longer replace a pin you made without `--unpin`

- Level: patch, a defect fix that holds the update to the pin promise `SECURITY.md` makes; the only new demand is `--unpin` where a run would otherwise have replaced your pin.
- Contract: `deploy.py` `--at`, `deploy.py` `--unpin`, `update-coding-agent-skills` `FAILED`, `update-coding-agent-skills` `DEPLOY_PINNED`. `--at` over a pin you made, at another commit, now refuses until `--unpin`, which `--at` now accepts. The update ends with `FAILED cannot read whether the installation is pinned: <reason>` when `deploy.py check` prints no deployed commit and pin it can read. `DEPLOY_PINNED` can now end the release channel too.
- User action: none, unless you move a pin you made with `--at` by hand. Then add `--unpin`, as in `python deploy.py --all --at <ref> --unpin`. If the update stops with `FAILED cannot read whether the installation is pinned`, run `python deploy.py check` in the clone and fix what it reports. To deploy over a pin you made, start the update with `--unpin`.
- Pull request: #1686

## v0.11.0

Level: minor.

### `review-prs` and `review-document` carry on past a reviewer result or run file the parser refuses

- Level: patch, a defect fix with no contract change.
- Contract: none
- User action: none. A reviewer result nested past the recursion limit or holding an integer past the digit limit is now that role's `RETRY` line, and an unreadable run file that run's `FAILED` line. Before, either stopped `check --runs` for the whole list, on every retry. A result whose text spells a lone surrogate is now retried at `check` instead of failing the review at `finalize`.
- Pull request: #1634

### audit-ai-config reports a file past Python's integer-digit or nesting limit, and audit-skill keeps each value it prints on its line

- Level: patch, a defect fix that brings two shipped skills' output in line with their documented contracts.
- Contract: `audit-skill` `AGENT_HOOK`, `audit-skill` `PLUGIN_HOOK`, `audit-skill` `AGENT_TOOLS`, `audit-skill` `AGENT_MODEL`. A value these lines carry now has its whitespace and control characters removed.
- User action: none.
- Pull request: #1633

### github-activity-report's history records the search cap, and an older history is searched again once

- Level: minor, a new column in a shipped skill's history file format, before 1.0.0.
- Contract: `github-activity-report` `--history`
- User action: none required. The first run on a history file written before this change searches every month in the window again, as long as a first run, and rewrites the file with the new `capped` column. Rows of users that run does not report get `capped` set to `unknown`, and their months are searched again the next time those users are reported. Anything else that reads the file should expect the extra column.
- Pull request: #1632

### repo-cleanup's sweep runs under Windows PowerShell with empty cleanup settings

- Level: patch, a defect fix in a shipped skill's rendered command with no contract change.
- Contract: none
- User action: none beyond deploying the update. Codex sessions on Windows that fall back to Windows PowerShell no longer fail the sweep with "expected one argument" when `REPO_CLEANUP_REGENERABLE` or `REPO_CLEANUP_PROTECTED` is empty, the default.
- Pull request: #1631

### configure and the deployment menu name what an ended input left out

- Level: patch, a fix that adds one line to an existing cancellation message.
- Contract: none.
- User action: none.
- Pull request: #1597

### `github-activity-report` reports a group or a team, and can keep a history file

- Level: minor, new arguments and new failure kinds for a shipped skill, before 1.0.0.
- Contract: `github-activity-report` `--user` (now repeatable), `--team`, `--history`, `--metric`, `[scope]`, `[team]`, `[history]`
- User action: none. One `--user` without `--history` behaves as before. To report a team, the `gh` token needs `read:org` (`gh auth refresh -s read:org`); keep any history file private.
- Pull request: #1589

### Validation fails a skill status line its Markdown never names, and a grant a step only implies

- Level: patch, a contributor-facing validation change with no contract change.
- Contract: none
- User action: none for a user. A contributor who changes a skill names each line its scripts print in its Markdown, or says why the agent need not act on it. A contributor also names each granted tool other than a shell, such as `Read`, in the step that uses it. `skill_inventory.py scan <skill folder>` prints the lines validation fails on.
- Pull request: #1586

### repo-cleanup joins the Claude Code plugin

- Level: minor, a skill added to the plugin and a new install-time option.
- Contract: `repo-cleanup` `sweep`. It now ends with `FAILED --repos-root is empty; set the root directory for your git repositories` or `FAILED --repos-root <value> is not an absolute path` when the root is empty or relative.
- User action: a plugin user who updates `coding-agent-skills@ejryan89` sets the `repos_root` option to the absolute path of the folder holding their git repositories, with `claude plugin configure coding-agent-skills@ejryan89` or from `/plugin`, then starts `/coding-agent-skills:repo-cleanup`. A deployer user does nothing.
- Pull request: #1577

### Copilot CLI no longer refuses every shell call in a trusted checkout of this repository on Windows

- Level: patch, a fix to the contributor-facing hub guard hook with no change to what the guard refuses for Claude Code.
- Contract: `.claude/settings.json` (its `PreToolUse` hook command now opens with `set \` and `exit 0`, which ends it under PowerShell, and reads the opt-in through `test` and `env -u`)
- User action: none. A Claude Code session started before the update keeps the old command, which decides the same way. A Copilot CLI session in a trusted checkout picks up the new command at its next start.
- Pull request: #1576

### Copilot reviews start again on Copilot CLI 1.0.103

- Level: patch, because it restores Copilot reviews and the canary on the Copilot CLI that updated itself to 1.0.103, and changes nothing on earlier versions.
- Contract: none.
- User action: none beyond updating and deploying. On Copilot CLI 1.0.103, a review through `review-prs` or `review-document` that failed at start with "--no-remote was removed" now runs.
- Pull request: #1575

### The review record's `reviewers` field is stated as written for a single reviewer too

- Level: patch, a correction of the format's statement to what records already hold; no record changes.
- Contract: `docs/code-review-operations-contract.md`
- User action: none.
- Pull request: #1570

### audit-skill prints the description's first sentence

- Level: minor, a new output line.
- Contract: `audit-skill` `DESCRIPTION_LEAD`
- User action: none.
- Pull request: #1569

### audit-ai-config documents a second cause of FAILED

- Level: patch, documentation of existing behavior.
- Contract: `audit-ai-config` `FAILED`
- User action: none.
- Pull request: #1569

### The adapter-result schema states what `check` refuses

- Level: patch, a published schema brought to the validator it describes; no result accepted before is refused.
- Contract: `skills/ejryan89-code-review-core/references/review-adapter.schema.json`
- User action: none. An entrypoint reviewer's author who checks results against the schema now sees there what `check` already refused: a head that is not 40 or 64 hexadecimal digits, a blank string, a repository that is not `owner/name`, and a finding path that leaves the repository. A `pull_number` of the wrong kind is now refused as `adapter-result.pull_number must be an integer of at least 1, found ...`, naming the schema's floor.
- Pull request: #1568

### Agent configuration in a nested `.github` folder stays out of the snapshot

- Level: patch, a defect fix that brings the snapshot to its contract.
- Contract: none
- User action: none. Files under a nested `.github/agents`, `.github/instructions`, `.github/prompts`, or `.github/skills` folder, and `*.instructions.md` under any `.github` folder, are now `agent-instruction` exclusions, so reviewers judge them from the diff alone.
- Pull request: #1568

### audit-ai-config judges skills and agents by each runtime that reads them, and Codex's own project files

- Level: minor, new checks that add findings, and a narrowed one: `.claude/agents` files leave Copilot's agent rules for Claude Code's.
- Contract: `audit-ai-config` `agent-skill`, `audit-ai-config` `claude-skill`, `audit-ai-config` `claude-agent`, `audit-ai-config` `codex-skill`, `audit-ai-config` `codex-hook`, `audit-ai-config` `codex-agent`, `audit-ai-config` `codex-rule`, `audit-ai-config` `copilot-agent`, `audit-ai-config` `inventory`
- User action: none. A repository with skills under `.claude/skills` or `.agents/skills`, agents under `.claude/agents`, or hooks, agents, or rules under `.codex` may meet new findings; a `.claude/agents` file that met a `copilot-agent` finding now meets Claude Code's rules instead.
- Pull request: #1565

### Validation runs pytest in strict mode, and CI installs the development locks as wheels only

- Level: patch, a contributor-facing validation change with no contract change.
- Contract: none
- User action: none for a user who updates. A contributor's suites now run under pytest's `strict = true`, so a duplicate parametrization id is an error beside an unregistered marker or an unknown option. CI installs `requirements-dev.txt` and `requirements-mutation.txt` with `--only-binary :all:`, so a pin is raised only to a version with a wheel for every Python and platform CI runs.
- Pull request: #1566

### audit-ai-config judges a repository without a manifest, and Claude Code's own project files

- Level: minor, a new scope status and new checks that add findings without changing an existing one's meaning.
- Contract: `audit-ai-config` `scopeStatus` (`file-derived`), `audit-ai-config` `claude-settings`, `audit-ai-config` `claude-hook`, `audit-ai-config` `claude-memory`, `audit-ai-config` `inventory`, `audit-ai-config` `authority`, `audit-ai-config` `layering`
- User action: none. A repository without `.github/ai-config-manifest.json` now gets layering findings for the runtimes its files show, and one with a `.claude/settings.json`, `.claude/rules`, or a long or importing `CLAUDE.md` gets findings about them; read the new warnings rather than expecting the earlier `COMPLIANT`.
- Pull request: #1563

### audit-skill audits a skill's plugin form and names the plugins that carry a skill

- Level: minor, a new argument form and new lines in a shipped skill's commands, before 1.0.0.
- Contract: `audit-skill` `locate`, `inventory`, `scan`. `locate` takes `[<plugin>:]<SkillName> [<plugin folder>]` and prints `SCOPE plugin` followed by `PLUGIN <name> <root>`, and its empty-name line is `STOP usage: audit-skill [<plugin>:]<SkillName> [<plugin folder>]`; `inventory` prints `CARRIED_BY <plugin>`, `PLUGIN_CARRIES skill|agent <name>`, `LEFT_OUT <item> <reason>`, and `PLUGINS_UNREADABLE <reason>`; `scan` prints `PLUGIN_HOOK <event> <matcher> <program> timeout=<seconds or default> on_failure=<value>` and names a plugin's agents as `<plugin>:<agent>`.
- User action: none. To audit a plugin's copy, start `/audit-skill <plugin>:<skill>`, or give the folder `tools/plugin_build.py` printed after the name.
- Pull request: #1562

### update-pr-dashboard adds a repository to its set and names repositories it does not track

- Level: minor, a new command and new status lines in a shipped skill's invocation contract.
- Contract: `update-pr-dashboard` `repository`, `update-pr-dashboard` `ADDED_REPOSITORY`, `update-pr-dashboard` `ADDED_TO_SET`, `update-pr-dashboard` `UNTRACKED_REPOSITORY`, `update-pr-dashboard` `UNTRACKED_CHECK_FAILED`
- User action: none. Any `UNTRACKED_REPOSITORY` line from the next `collect` of a set names a repository whose pull requests the dashboard has been missing. Ask the skill to track it rather than editing `config.json` by hand.
- Pull request: #1560

### `repo-cleanup` reads its deletion lists from a shipped data file, and you can add to them in `configure`

- Level: minor, new configured variables and new `sweep` arguments and status lines, all additive.
- Contract: `deploy-meta/repo-cleanup.json` (its `required_vars`, which now carry `REPO_CLEANUP_REGENERABLE` and `REPO_CLEANUP_PROTECTED`); the configured variables `REPO_CLEANUP_REGENERABLE` and `REPO_CLEANUP_PROTECTED` (new, empty by default); `repo-cleanup` `--regenerable` and `--protected` (new `sweep` arguments); `repo-cleanup` `POLICY`, `ADDED`, and `REFUSED_ENTRY` (new status lines, printed by `sweep` after `PLANS` and repeated first by `report`); `repo-cleanup` `SUMMARY` (its "Protected release worktrees" row is now "Protected worktrees").
- User action: none to keep the shipped lists. To add regenerable directories or protected branch prefixes, run `python deploy.py configure`, answer the `REPO_CLEANUP_REGENERABLE` prompt with entries such as `.venv .tox=tox.ini,setup.cfg` and the `REPO_CLEANUP_PROTECTED` prompt with prefixes such as `hotfix/`, and deploy again; the next sweep prints each entry it used or refused.
- Pull request: #1559

### audit-skill reports the agents a skill starts, each subagent's model and effort, and the skill's runtime support

- Level: minor, new status lines and findings from a shipped skill's commands, before 1.0.0.
- Contract: `audit-skill` `DECLARED`, `audit-skill` `AGENT`, `audit-skill` `AGENT_TOOLS`, `audit-skill` `AGENT_MODEL`, `audit-skill` `AGENT_CLAUDE_MD`, `audit-skill` `AGENT_HOOK`, `audit-skill` `AGENT_UNREADABLE`, `audit-skill` `AGENT_UNDEFINED`, `audit-skill` `AGENT_UNDECLARED`, `audit-skill` `UNGUARDED_SUBAGENT`, `audit-skill` `SUBAGENT_MODEL`, `audit-skill` `SUBAGENT_EFFORT`, `audit-skill` `PINNED_SUBAGENT`, `audit-skill` `RUNTIME`, `audit-skill` `RUNTIME_NEEDS`, `audit-skill` `RUNTIME_UNDECLARED`, `audit-skill` `RUNTIME_UNREADABLE`, `audit-skill` `RUNTIME_OVERCLAIMED`. `DECLARED` gains the kinds `agent`, `tool`, and `optional-tool`, and `DECLARED agent <name> via <skill>`.
- User action: none. A report's Scope now states Models, Subagents, and Runtime support where it stated the frontmatter model, and an audit can raise the new findings on a skill that passed before.
- Pull request: #1558

### audit-ai-config reports a .mcp.json server Claude Code skips

- Level: patch, a defect fix: the audit now reports servers Claude Code never loads, which it passed before.
- Contract: `audit-ai-config` `SKIPPED` (the handshake prints `transport=unknown`, not `transport=http`, for a JSON server with a `url` and no `type`)
- User action: none; a repository the audit now fails needs `"type": "http"` (or `"sse"` / `"ws"`) on each remote `.mcp.json` server, no `"type": "sdk"` entry there, and no server with a reserved built-in name.
- Pull request: #1553

### `review-prs` and `review-document` carry on past a head settings file the analyzer inventory cannot parse

- Level: patch, a defect fix with no contract change.
- Contract: none
- User action: none. A pull request whose head holds a `package.json`, `ruff.toml`, or `pyproject.toml` nested past the recursion limit, or holding an integer past the digit limit, is now reviewed with that file listed as unread. Before, it ended `prepare` for its whole group. A broken `pyproject.toml`, `package.json`, `setup.cfg`, or `tox.ini` now shows up in `analyzers.json` as unread instead of being left out.
- Pull request: #1552

### A deployment and `verify` say when COPILOT_HOME hides the adapters from Copilot CLI

- Level: patch, a defect fix that adds a warning and an explanation, with no contract change.
- Contract: none
- User action: none, unless you set `COPILOT_HOME` or start Copilot CLI with `--config-dir`. Copilot then reads none of the deployed skills; the deployment now warns, and to use them in Copilot leave `COPILOT_HOME` unset or set it to the `.copilot` folder of your home as the warning prints it, and start Copilot without `--config-dir`.
- Pull request: #1551

### audit-skill reports a runtime prompt's shape and a skill's trigger scenario

- Level: minor, since the skill prints new output lines and a user who updates needs to do nothing.
- Contract: `audit-skill` `TRIGGER_SCENARIO`, `audit-skill` `NO_TRIGGER_SCENARIO`, and the `audit-skill` `CUE` cues `after-reply`, `untrusted-after-contract`, and `emphasis`
- User action: none
- Pull request: #1548

### deploy.py verify names a failed `codex debug prompt-input` probe as that probe

- Level: patch, a defect fix: a message that named the wrong probe now names the one that failed.
- Contract: `deploy.py verify` (`Listed its skills, but cannot read which ones it offers the model (codex debug prompt-input): <reason>`, in place of `Cannot list its skills: <reason>` when only the catalog probe failed)
- User action: none. When you see the new sentence, run `codex debug prompt-input` by itself to see why it fails. The listing worked.
- Pull request: #1511

### The RECORDED line names its counts: new, open, and addressed findings

- Level: minor, a status line's field renamed and two fields added, before 1.0.0.
- Contract: `review-prs` `RECORDED`, `review-document` `RECORDED`. The line is now `RECORDED <selector> verdict=<verdict> new=<n> open=<n> addressed=<n> <report>`: `new` replaces `findings` and counts the findings the review raised, `open` counts the finding ledger's open entries after it, and `addressed` its entries closed as addressed.
- User action: anything that parses the `RECORDED` line outside the skills reads `new=` where it read `findings=`, and takes the report path after `addressed=<n>`.
- Pull request: #1547

### The update reads releases with the ejryan89-skill-core deployed beside it, not the clone's

- Level: patch, a defect fix in a shipped skill: one new `FAILED` reason and a fuller existing one, with no change to arguments, status words, or exit codes.
- Contract: `update-coding-agent-skills` `FAILED`. The new reason is `FAILED no ejryan89-skill-core release_tags.py deployed beside update.sh: <path>`, and `FAILED cannot read the commit of refs/tags/<tag>: <reason>` now ends with git's reason instead of nothing.
- User action: none from a v0.10.0 installation. An installation deployed at v0.9.0 whose clone already holds v0.10.0 or later stops with `FAILED cannot read the release tags reaching ...: ... can't open file '.../skills/skill-core/scripts/release_tags.py'`. Deploy once by hand from the clone with `python deploy.py --all --at refs/tags/<latest release>`, or `python3` where the deployer runs under that name. The update skill works from then on.
- Pull request: #1510

### The hub guard reads `nice -n5` and `stdbuf -oL`, and env and the prefix programs in PowerShell

- Level: patch, a defect fix in a contributor-facing tool with no contract change.
- Contract: none
- User action: none, in a clone that has not opted into the guard. In one that has, `nice -n5 git ...`, `stdbuf -oL git ...`, and other prefix options with their value attached are judged as the bare git call, allowed from a worktree, where before they were refused everywhere; a git call that `env`, `nohup`, `nice`, `timeout`, `stdbuf`, or the `time` program starts from the PowerShell tool is now refused in the hub where it was allowed; `git gitk` is no longer refused; and the guard's stderr notes begin `hub guard` rather than `worktrees guard`.
- Pull request: #1512

### audit-ai-config warns when Codex would read a root instruction file only in part

- Level: patch, a fix in what the audit reports; the user does nothing after updating.
- Contract: none.
- User action: none.
- Pull request: #1509

## v0.10.0

Level: minor.

### The hub guard reads a redirection before a command's name, and the `time` program's command

- Level: patch, a defect fix in a contributor-facing tool with no contract change.
- Contract: none
- User action: none, in a clone that has not opted into the guard. In one that has, a git call after a redirection that starts its command, such as `2>/dev/null git status` or `>out git commit`, is now judged as the bare call: allowed from a worktree, and in the hub refused only when it writes the hub, where before it was refused everywhere as unreadable. A git call the `time` program starts, as in `\time git commit` or `x=1 time git commit`, is now refused in the hub where it was allowed.
- Pull request: #1452

### On Claude Code, a reviewer result the reviewer guard never claimed is refused

- Level: minor, a new refusal and a new required argument to a shipped skill's command, before 1.0.0.
- Contract: `review-prs` `check`, `review-document` `check`, `review-insights` `synthesize`. The new refusal reason, printed in `RETRY <selector> <id> <prompt file> <reason>` and `FAILED <selector> <id> <reason>`, and by `synthesize` as `FAILED <reason>`, is `the reviewer ran without its guard: the reviewer guard never claimed this role, as when hooks are off (disableAllHooks, or allowManagedHooksOnly for a plugin's hooks), the code-review-reviewer agent or its hook did not load, or another agent type ran the role; enable hooks for the code-review-reviewer agent, or prepare the review again with --inline`. For `synthesize`, the remedy reads `or follow the prompt yourself and record its result with --inline`. `synthesize` now needs `--host RUNTIME` to record a result, and takes `--inline`.
- User action: on Claude Code, keep hooks enabled for the `code-review-reviewer` agent: no `disableAllHooks`, and for the plugin route no organization `allowManagedHooksOnly` that drops its hooks. Otherwise, review with `--inline`. Anything that calls `review_insights.py synthesize` outside the skill passes `--host`.
- Pull request: #1451

### Validation type-checks every root with mypy's strict mode, and a new root must join

- Level: patch, a contributor-facing validation change with no contract change.
- Contract: none
- User action: none for a user who updates. A contributor now meets `mypy --strict` in every file validation type-checks, the tests and `conftest.py` included. A pull request that adds a skill's `scripts/` or another type-check root lists it under `mypy-strict` in `pyproject.toml`'s `[tool.validation]`, and its code meets strict mode from the start; validation fails until it is listed.
- Pull request: #1450

### Validation type-checks ejryan89-code-review-core and review-document with mypy's strict mode

- Level: patch, a contributor-facing validation change with no contract change.
- Contract: none
- User action: none for a user who updates. A contributor changing `skills/ejryan89-code-review-core/scripts` or `skills/review-document/scripts` now meets `mypy --strict` there, in the skill's existing type-check job, as every other skill's `scripts/` already does.
- Pull request: #1449

### Validation type-checks the shipped and repository skills' scripts with mypy's strict mode

- Level: patch, a contributor-facing validation change with no contract change.
- Contract: none
- User action: none for a user who updates. A contributor changing a skill's `scripts/` (every shipped and repository skill but ejryan89-code-review-core and review-document, which follow) now meets `mypy --strict` there, in that skill's existing type-check job. That means every definition fully annotated, no bare generics, no `Any` returned where a type is declared, no implicit re-export (a suite imports a name from the module that defines it, or patches `os`, not `module.os`), and no unused `type: ignore`.
- Pull request: #1447

### Claude Code users can install the skills as a plugin from the repository's marketplace

- Level: minor, a second way to install that leaves the deployer and every deployed install as they were.
- Contract: `claude plugin marketplace add EJRyan89/coding-agent-skills`, `claude plugin install coding-agent-skills@ejryan89`, `claude plugin install coding-agent-skills-dotnet@ejryan89`, and the invocation form `/coding-agent-skills:<skill>` and `/coding-agent-skills-dotnet:<skill>`
- User action: none. A Claude Code user who wants the plugin runs `/plugin marketplace add EJRyan89/coding-agent-skills`, then `/plugin install coding-agent-skills@ejryan89`, once a release attaches the archives, and starts a skill as `/coding-agent-skills:<skill>`. The plugin carries neither `repo-cleanup` nor `update-coding-agent-skills`.
- Pull request: #1446

### Validation type-checks tools/ with mypy's strict mode

- Level: patch, a contributor-facing validation change with no contract change.
- Contract: none
- User action: none for a user who updates. A contributor changing `tools/` now meets `mypy --strict` there, in the job `static type check (mypy --strict tools)`. That means every definition fully annotated, no bare generics, no `Any` returned where a type is declared, no implicit re-export, and no unused `type: ignore`. The ejryan89-code-review-core and review-insights scripts and the `tests/validation` modules that `tools/` imports are held to it through that run too.
- Pull request: #1445

### Validation type-checks the deployer and deploy.py with mypy's strict mode

- Level: patch, a contributor-facing validation change with no contract change.
- Contract: none
- User action: none for a user who updates. A contributor changing `deployer/` or `deploy.py` now meets `mypy --strict` there, in a validation job of its own named `static type check (mypy --strict <root>)`. That means every definition fully annotated, no bare generics, no `Any` returned where a type is declared, no implicit re-export, and no unused `type: ignore`. `deploy.py` keeps `from __future__ import annotations`, so an annotation never runs before the version check.
- Pull request: #1442

### Validation type-checks ejryan89-skill-core with mypy's strict mode

- Level: patch, a contributor-facing validation change with no contract change.
- Contract: none
- User action: none for a user who updates. A contributor changing `skills/ejryan89-skill-core/scripts` now meets `mypy --strict` there. That means every definition fully annotated, no bare generics, no `Any` returned where a type is declared, no implicit re-export (a suite patches `os`, not `atomic_file.os`), and no unused `type: ignore`. A helper for one platform starts with a `sys.platform` check that raises elsewhere; code the suites also run on the other platform names `unused-ignore` in its ignore. An area added to `[tool.validation]` `mypy-strict` in `pyproject.toml` never leaves it.
- Pull request: #1440

### analyze-skill-cost is renamed audit-skill, and the hidden cores are renamed ejryan89-skill-core and ejryan89-code-review-core

- Level: minor. A renamed skill, which is major, carried in a minor before 1.0.0.
- Contract: `skills/analyze-skill-cost`, `skills/audit-skill`, `skills/skill-core`, `skills/ejryan89-skill-core`, `skills/code-review-core`, `skills/ejryan89-code-review-core`, `deploy-meta/analyze-skill-cost.json`, `deploy-meta/audit-skill.json`, `skills/ejryan89-code-review-core/references/review-adapter.schema.json` (moved with its skill, unchanged), `skills/ejryan89-skill-core/scripts/pdf_tool.py` (moved with its skill, its PDF provider floors unchanged)
- User action: run `python deploy.py --all` from the hub. The deployment moves each skill you have under an old name to its new one in one journaled step, which `--dry-run` lists under `RENAME` and the deployment under `RENAMED`:
  - `analyze-skill-cost` to `audit-skill`, with its runtime adapter;
  - `skill-core` to `ejryan89-skill-core`;
  - `code-review-core` to `ejryan89-code-review-core`, with the reviewer agent's guard hook now naming that folder.

A request you made for `analyze-skill-cost` carries to `audit-skill`. If you had modified one of the old skills, the update preserves it under its old name beside the new one, and its report line names the new name. An old core that a preserved skill still runs on stays with it. Carry your changes over, delete the old folder under `~/.claude/skills`, and the next deployment drops it. Start the audit as `/audit-skill <SkillName>`: `/analyze-skill-cost` no longer resolves. Update any permission rule or script you wrote for a path under `analyze-skill-cost/`, `skill-core/`, or `code-review-core/` to the new folder name.
- Pull request: #1439

### The hub guard places a git call after any prefix assignment Bash reads, subscripted ones included

- Level: patch, a defect fix in a contributor-facing tool.
- Contract: none; the guard now reads `NAME[SUBSCRIPT]=value git ...`, `NAME[SUBSCRIPT]+=value git ...`, and `NAME[SUBSCRIPT]=( ) git ...` as it reads `NAME=value git ...`, and `env` takes any `NAME=value` word.
- User action: none, in a clone that has not opted into the guard. In one that has, a git call after a subscripted prefix assignment, such as `a[1]=x git commit -m x` in the hub, is now refused where it was allowed, and so is one after `env 'a[1]=x'`.
- Pull request: #1437

### Every skill the model may start has a trigger scenario, and a changed description owes its run

- Level: patch, a contributor-facing validation policy and repository skill gate; no shipped skill changes.
- Contract: the `trigger_scenario_problems` validation policy, which fails on a model-invocable shipped skill without a trigger scenario of at least three requests and on a trigger scenario its loader refuses, and `change-skill`'s `GATE evaluate-skill <skill> trigger` line, with `GATE evaluate-skill <skill> if-prompt` now printed only for a skill with a review scenario
- User action: none for a user of the deployed skills. A contributor adding a model-invocable shipped skill writes its `tests/fixtures/skill-evals/<skill>/description/scenario.json`, and one changing such a skill's description runs `evaluate-skill` for it before the pull request.
- Pull request: #1438

### Argument counts and blind excepts are ratchets

- Level: patch, a contributor-facing lint change with no contract change.
- Contract: none
- User action: none. A contributor's function takes at most the arguments `max-args` in `pyproject.toml` allows; group the ones that travel together rather than raise it. A blind except, `except Exception` or `except BaseException`, is refused, and validation counts the ones kept with `# noqa: BLE001 - <reason>` and fails past `BLIND_EXCEPT_CEILING` in `tests/validation/python_checks.py`, so catch the exceptions the code expects. A change that lowers either count lowers its ceiling and literal with it.
- Pull request: #1436

### The return, idiom, comprehension, performance, and builtins lint rules hold the Python

- Level: patch, a contributor-facing lint change with no contract change.
- Contract: none
- User action: none. A contributor's Python meets ruff's `RET`, `PIE`, `C4`, `PERF`, and `A` rules: a list built by a loop that only appends is a comprehension or an `extend`, a dictionary whose every key takes one value is `dict.fromkeys`, a value is returned without first being named, and no variable, argument, class, or module takes a builtin's name. `python -m ruff check --fix` rewrites the findings ruff marks safe.
- Pull request: #1435

### code-review-core defines its severities, verdicts, dispositions, ledger states, and dispatch modes once, with types

- Level: patch, a typing refactor with no behavior or contract change.
- Contract: none
- User action: none
- Pull request: #1433

### review-prs reviews a pull request over GitHub's diff limits

- Level: minor, a new optional record field and new `NOTE` and `FAILED` lines, with no change asked of an existing configuration.
- Contract: `record.review.snapshot.diff`, `review-prs` `NOTE`, `review-prs` `FAILED`
- User action: none. A repository whose pull requests can pass the diff endpoint's limits, such as its 300 changed files, should set `checkout_path`. Without a checkout, the diff comes from GitHub's files API, which lists at most 3,000 files and leaves out the patch of a very large file diff, and such a review is `INCOMPLETE`.
- Pull request: #1432

### A damaged or hand-edited `run.json` fails with a line naming its first wrong field

- Level: patch, a defect fix: a run `prepare` wrote reads as before.
- Contract: `review-prs` `FAILED`, `review-document` `FAILED`
- User action: none. A `FAILED <run directory> <reason>` line from `check` or `finalize`, or a `FAILED <reason>` line from `next-role`, `wait`, or `dispatch`, for a run whose `run.json` was damaged or edited, now gives as its reason `run.<field> must be <expected>, found <found>`, such as `run.roles[1].model must be a non-empty string or null, found integer 5`; prepare the review again.
- Pull request: #1431

### The hub guard reads Bash array assignments

- Level: patch, a contributor-facing tool now reads a Bash shape it refused, with no contract change.
- Contract: none
- User action: none. In a clone that has opted into the guard, a Bash command holding `NAME=( )` or `NAME+=( )` that names git is now judged by where each git call acts, where before it was refused as unreadable.
- Pull request: #1430

### skill-core's error kinds and the deployer's plan actions and journal ops are typed vocabularies

- Level: patch, a typing refactor with no behavior or contract change.
- Contract: none
- User action: none
- Pull request: #1428

### A walk-through sets up a new Windows machine in order and names the conditions a fresh install meets

- Level: patch, a documentation addition with no contract change.
- Contract: none
- User action: none
- Pull request: #1427

### The pytest-style lint rules hold the suites

- Level: patch, a contributor-facing lint change with no contract change.
- Contract: none
- User action: none. In a test function or a helper it calls, a contributor writes the forms the `PT` rules hold: one condition per `assert`, `pytest.raises` around one statement, a `parametrize` table in its documented shape, and a mock's `return_value` in place of a lambda. A unittest test case still checks with its own assertion methods, since PT009 and PT027 are not selected.
- Pull request: #1425

### The suites' helpers assert directly, and a module-level TestCase is refused

- Level: patch, a contributor-facing test change with no contract change.
- Contract: none
- User action: none. A contributor checks in a test function, or a helper it calls, with a plain `assert` or `pytest.raises`, never through a `unittest.TestCase` made outside a class, which validation now refuses; a unittest test case keeps its own assertion methods.
- Pull request: #1424

### update-coding-agent-skills reads Partial on Codex, whose default sandbox turns off the network its fetch needs

- Level: minor, a runtime-support declaration that now says what Codex's default sandbox withholds.
- Contract: `update-coding-agent-skills` `runtime_support` `codex`
- User action: to run the update from Codex without approving each git call, or through `codex exec`, add `[sandbox_workspace_write]` with `network_access = true` to `~/.codex/config.toml`, as "Network access" in `docs/codex-support.md` shows.
- Pull request: #1423

### On Windows, check reports a pwsh that is the packaged PowerShell's alias, and the install command names the MSI build

- Level: minor, a new `check` line.
- Contract: `deploy.py check` (the `pwsh command` line)
- User action: if `check` reports `pwsh command` as `UNUSABLE`, run `winget uninstall --id Microsoft.PowerShell`, then `winget install --id Microsoft.PowerShell --installer-type wix`, as "PowerShell app execution alias" in `docs/codex-support.md` shows.
- Pull request: #1423

### audit-ai-config counts CLAUDE.md, GEMINI.md, and REVIEW.md as code review's instructions

- Level: patch, a check corrected to what GitHub's code review reads today.
- Contract: `audit-ai-config` `layering`
- User action: none. A repository that failed only on the code-review `layering` `ERROR` now passes.
- Pull request: #1423

### The regression suites may use a plain assert

- Level: patch, a contributor-facing lint change with no contract change.
- Contract: none
- User action: none. A contributor writing a test under `tests/` or in a skill's `scripts/test_*.py` checks with a plain `assert`, which pytest rewrites to show both sides when it fails, in place of a module-level `CHECK = unittest.TestCase()`; S101 still refuses an `assert` in every other module.
- Pull request: #1422

### tools/skill_evals.py is cut into modules by concern

- Level: patch, an internal refactor of a contributor tool with no change to its command line, output, or files.
- Contract: none
- User action: none
- Pull request: #1421

### code-review-core's pipeline is cut into modules by concern and its run state is typed

- Level: patch, an internal refactor with no change to any command, status line, or file.
- Contract: none
- User action: none
- Pull request: #1419

### code-review-core reads review records and reviewer results into typed shapes

- Level: patch, an internal refactor with no change to the record or result format.
- Contract: none
- User action: none
- Pull request: #1418

### analyze-skill-cost and audit-ai-config name the guidance each check derives from

- Level: minor, a new command, option, and status lines that add to the skills' contract without changing what was there.
- Contract: `analyze-skill-cost` `provenance`, `PAGE`, `DECISION`, `NOT_A_CHECK`; `audit-ai-config` `--provenance`, and the JSON report's `provenance` key.
- User action: none. Ask either skill why a finding holds to see the page and passage, or the decision, its check rests on.
- Pull request: #1415

### The deployer reads its manifest and journal into typed shapes

- Level: patch, an internal refactor with no change to the manifest or journal format.
- Contract: none
- User action: none
- Pull request: #1413

### review-insights runs its synthesis as the guarded code-review-reviewer, in a run under the temporary directory

- Level: minor, a changed meaning of two status lines and of two format fields, and a runtime support declaration narrowed on Codex and Copilot CLI.
- Contract: `review-insights` `SYNTHESIS_PROMPT`, `review-insights` `SYNTHESIS_RESULT`, `docs/code-review-operations-contract.md` (`insights.synthesis`), and the agent `code-review-reviewer`, which `review-insights` now starts in Claude Code
- User action: none. `report` stages the synthesis's run each time it writes a pending synthesis, so a synthesis left pending by an earlier version is staged again by the next `report`, which step 1 always runs. A `synthesis-prompt.md` an earlier version left beside a report is no longer read and can be deleted. A Claude Code session started before the update may not have the new agent description loaded, and starts the agent all the same.
- Pull request: #1410

### The hub guard's hook runs tools/hub_guard.py

- Level: patch, a contributor-facing tool split by concern with no change to what the guard refuses or prints.
- Contract: `.claude/settings.json` (its `PreToolUse` hook command now runs `python -B "$CLAUDE_PROJECT_DIR/tools/hub_guard.py"`, where it ran `tools/worktrees.py guard`)
- User action: none in a clone that has not opted into the guard. In one that has, nothing is required: a Claude Code session started before the update keeps the old hook command, which `tools/worktrees.py guard` still answers by running the moved guard; a session started after it runs `tools/hub_guard.py`. A script that imported the guard's functions from `tools.worktrees` imports them from `tools.hub_guard`.
- Pull request: #1408

### Reviewer effort reaches Codex reviewers and the Copilot CLI host

- Level: minor, a new status line in two shipped skills and a setting that now applies on two more runtimes.
- Contract: `review-prs` `EFFORT`, `review-document` `EFFORT`
- User action: none. A configured `reviewer_effort`, or a specialist manifest's `effort`, now sets the reasoning effort of each reviewer Codex starts, through `spawn_agent`'s `reasoning_effort`, and of the Copilot CLI host, through `--reasoning-effort`. Clear it if you set it only for the Workflow path in Claude Code.
- Pull request: #1409

### The capability the review skills lack on Codex and Copilot CLI is `fail-closed-agent-hooks`

- Level: minor, a renamed capability in the deployer operation contract, carried in a minor before 1.0.0. A declaration that names the old capability is refused.
- Contract: `fail-closed-agent-hooks`, `deploy-meta/review-document.json` (its `runtime_support`), `deploy-meta/review-insights.json` (its `runtime_support`), `deploy-meta/review-prs.json` (its `runtime_support`), `deploy-meta/update-pr-dashboard.json` (its `runtime_support`)
- User action: none for this repository's skills. In a skill source of your own, rename `agent-hooks` to `fail-closed-agent-hooks` in each `runtime_support` declaration. Drop `agent-delegation` from a Copilot CLI declaration, since Copilot CLI now offers it. `review-insights` stays partial on Copilot CLI, which lacks `fail-closed-agent-hooks` (#1410).
- Pull request: #1409

### `CLAUDE.md` states each rule once and points at the section that holds its enforcement

- Level: patch, a contributor-facing documentation change with no contract change.
- Contract: none
- User action: none. A contributor who looked in `CLAUDE.md` for how validation enforces a rule follows its pointer: the deployer's invariants are in `docs/design.md`, the validation runner under "The runner" in `CONTRIBUTING.md`, documentation-only selection under "Validation" in `docs/implementing-changes.md`, and the skill contract's rules in `docs/adding-a-skill.md` as before.
- Pull request: #1407

### The development and mutation dependencies are hash-locked, dependencies included

- Level: patch, a contributor-facing change to how the validation tools are pinned, with no contract change.
- Contract: none
- User action: none for a user who deploys. A contributor installs as before with `python -m pip install -r requirements-dev.txt`, which now checks every hash and installs only the locked versions. To change a pin, edit `requirements-dev.in` or `requirements-mutation.in`, not the `.txt` lock. Install pip-tools into a virtual environment of its own. Then run `python -m piptools compile --generate-hashes --allow-unsafe --strip-extras --no-emit-index-url requirements-dev.in` from the repository root on Windows, and again for `requirements-mutation.in`, as "Compiling a lock" in `docs/dependency-updates.md` says. Commit the input and the locks together.
- Pull request: #1406

### Skill evaluations run each scenario several times on request and judge whether a skill's description starts it

- Level: patch, a change to a contributor-facing tool and a repository skill.
- Contract: `tools/skill_evals.py` `--runs`, its `RUNS` line and the ` run=<run>` token on its per-run lines, the `trigger` scenario mode with `requests` and `near_misses`, and the `Runs` column of `docs/skill-evaluations.md`'s results table
- User action: none. A hand-kept copy of the results table adds the `Runs` column after `Passed`.
- Pull request: #1401

### Two test suites name their failures

- Level: patch, because only test suites change.
- Contract: none
- User action: none.
- Pull request: #1397

### The deployer's internal names and lock release are consolidated

- Level: patch, a refactor with no contract change; no deployment output, file, or journal entry changes.
- Contract: none
- User action: none
- Pull request: #1395

### The gh skills read Partial on Codex, which gives their commands no network by default

- Level: minor, a new runtime-support capability and declarations that now say what Codex's default sandbox withholds.
- Contract: `dotnet-format` `runtime_support` `codex`, `github-activity-report` `runtime_support` `codex`, `repo-cleanup` `runtime_support` `codex`, `review-document` `runtime_support` `codex`, `review-prs` `runtime_support` `codex`, `update-pr-dashboard` `runtime_support` `codex`, `sandbox-network`
- User action: to run these skills in Codex without approving each `gh` call, or through `codex exec`, add `[sandbox_workspace_write]` with `network_access = true` to `~/.codex/config.toml`, as "Network access" in `docs/codex-support.md` shows.
- Pull request: #1403

### On Windows, Codex's sandbox guidance recommends MXC, and check's codex sandbox line reports the configured mode

- Level: patch, documentation and wording with no change to what a setting does.
- Contract: `deploy.py check` (the `codex sandbox` line)
- User action: none needed. A Windows user may switch to MXC with `[features] prefer_mxc = true`, keeping `[windows] sandbox = "elevated"` as the fallback, and confirm with the `codex sandbox` command in "Windows sandbox mode".
- Pull request: #1403

### deploy.py verify names Codex's reason for an adapter it could not load, and fails a user-only adapter Codex offers the model

- Level: minor, a new verify status and a new reason on an existing one.
- Contract: `deploy.py verify` (`NOT FOUND` with `could not load it: <reason>`, and the new `EXPOSED` status)
- User action: none. An `EXPOSED` adapter means its `agents/openai.yaml` is not keeping it out of the model's catalog; redeploy, and report it if it persists.
- Pull request: #1403

### Runtime adapters carry the skill's argument hint and a user-only skill's real description

- Level: patch. A fix to what the generated adapters hold. The next deployment rewrites them, and the user does nothing.
- Contract: none. The runtime adapter `~/.agents/skills/<name>/SKILL.md` now carries the skill's `argument-hint` when it has one, and a user-only skill's adapter carries the skill's own `description` in place of the generic "Runtime adapter for the authoritative <skill> skill" line, beside `disable-model-invocation: true` and Codex's `agents/openai.yaml` as before.
- User action: none. Copilot CLI and Codex show the new frontmatter after the next deployment.
- Pull request: #1398

### Repository tools report their own failures precisely: the mutation gate's coverage steps, release_notes' defects, and a failed repository scaffold

- Level: patch, defect fixes in skill-core and in contributor-facing tools with no contract change.
- Contract: none
- User action: none. A contributor who records a test's cost in `RECORDED_TEST_SECONDS` records only a test that is not parametrized.
- Pull request: #1396

### review-document reads Partial on Codex, and the review skills' runtime support names the reviewer guard

- Level: patch, a correction of what the runtime-support declarations say, with no change to how a skill runs.
- Contract: `review-document` `runtime_support` `codex`, `review-document` `runtime_support` `copilot-cli`, `review-prs` `runtime_support` `codex`, `review-prs` `runtime_support` `copilot-cli`, `update-pr-dashboard` `runtime_support` `codex`, `update-pr-dashboard` `runtime_support` `copilot-cli`, `agent-hooks`
- User action: none. A Codex user of `review-document` should know its reviewer runs without the reviewer agent's guard, so the reviewer's prompt is its only boundary; run reviews of untrusted content from Claude Code.
- Pull request: #1394

### review-document's build prints the prepare arguments that name every fixture

- Level: minor, a new output line and a new refusal of an output directory whose path a quoted argument does not keep.
- Contract: `review-document` `PREPARE_ARGUMENTS`
- User action: none. An `--output`, or a temporary directory, whose path holds `"`, `$`, a backtick, or a backslash is now refused with a `FAILED` line naming it; name another `--output`.
- Pull request: #1360

### repo-cleanup and curate-agent-memory name every line their commands print

- Level: patch, documentation of lines the scripts already printed.
- Contract: `repo-cleanup` `FETCH_FAILED`, `curate-agent-memory` `INDEX_LINE`, `curate-agent-memory` `WOULD_WRITE`
- User action: none. repo-cleanup's sweep no longer records a `DEFAULT` line, which it never printed. The change-skill repository skill names its lines too.
- Pull request: #1360

### analyze-skill-cost names deterministic prose by cue and compares the status lines a skill names with what its scripts print

- Level: minor, new status lines and cue identifiers in a shipped skill's output.
- Contract: `analyze-skill-cost` `UNPRINTED`, `analyze-skill-cost` `EXIT_MISMATCH`, `analyze-skill-cost` `UNEXPLAINED`, `analyze-skill-cost` `assembled-arguments`, `analyze-skill-cost` `parsed-output`, `analyze-skill-cost` `carried-state`, `analyze-skill-cost` `owed-by-rules`, `analyze-skill-cost` `hand-drafted`
- User action: none. An audit may now report prose a script should replace and lines a skill's document and scripts disagree on; anything reading `scan`'s output by line prefix meets the three new lines after the `RUNTIME_PROMPT` lines.
- Pull request: #1353

### A changed installer or other listed binary over the 16 MiB limit is named as unreviewed instead of making the review INCOMPLETE

- Level: patch, a defect fix completing the previous release's handling of binary types the review does not read, with no contract change.
- Contract: none
- User action: none.
- Pull request: #1352

### A review names the binary file types it does not read, and any other changed binary makes it INCOMPLETE

- Level: minor. A changed binary of a type the review does not read is recorded under `review.coverage.unreviewed_files` and named in the report, and does not make the verdict `INCOMPLETE`. A changed binary of any other type now does. A repository's entry may set `unreviewed_suffixes` to add its own types. Records are written at `schema_version` 2, and version 1 records are still read without a migration. A previous release cannot read a version 2 record, which would be major from `1.0.0` on and is carried in a minor before it.
- Contract: `docs/code-review-operations-contract.md` (`config.repositories.<repository>.unreviewed_suffixes`, `request.coverage.unreviewed_files`, `record.review.coverage.unreviewed_files`, `record.schema_version` `2`)
- User action: none. If a repository's pull requests change binaries of a type the shipped list does not name and those reviews now end `INCOMPLETE`, add the suffixes to that repository's entry with `review_config.py write`, as in `"unreviewed_suffixes": [".bin"]`.
- Pull request: #1347

### update-coding-agent-skills follows the latest release by default, and main only when you opt in

- Level: minor, a changed default of the update skill and a new configured variable, which would be major after 1.0.0.
- Contract: `deploy-meta/update-coding-agent-skills.json` (its `required_vars`, which now carry `UPDATE_CHANNEL`); the configured variable `UPDATE_CHANNEL` (`release` or `main`, default `release`); `update-coding-agent-skills` `--channel` (new argument); `update-coding-agent-skills` `UP_TO_DATE` and `UPDATED` (on the release channel they name the release tag, and `UPDATED` lists the commits the release adds to the deployed commit); `update-coding-agent-skills` `NOT_IN_RELEASE` (new detail line); `update-coding-agent-skills` `NO_RELEASE` (new status line); `update-coding-agent-skills` `PINNED` (now only for a pin the user made, and on the release channel only for one at another commit than the release, after the fetch); `update-coding-agent-skills` `MAJOR_UPDATE` (on the release channel it compares the release tag the update would deploy and lists the commits up to it).
- User action: none to keep the new default. Your next update deploys the latest release and pins the installation there with `--at refs/tags/<tag>`. If the installation had followed `main` past that release, it steps back, and the update lists the commits it leaves after `NOT_IN_RELEASE`. To keep following `main`, run `python deploy.py configure` and answer `main` at the `UPDATE_CHANNEL` prompt, or start the skill with `--channel main` for one run. Until a release carries this change, the release it deploys holds the older copy of the skill. That copy stops at the pin with `PINNED refs/tags/<tag>`, and rerunning it with `--unpin` returns you to `main`. After the skill deploys a release, `python deploy.py --all` from the clone needs `--unpin`, as it does over any pin.
- Pull request: #1343

### review-prs can review a repository's pull requests in batches of a configured size

- Level: minor. Additive: a repository's entry may set `batch_size` to review that many pull requests per run, the oldest first, and `enumerate --batch-size N` overrides it for one run. `enumerate`'s `LISTED` line gains `deferred=<n>`, the eligible pull requests left for the next run, which the watermark never passes. The batch file's version is now 2. A previous release refuses a configuration that has `batch_size`.
- Contract: `docs/code-review-operations-contract.md` (`config.repositories.<repository>.batch_size`), `review-prs` `LISTED` (`deferred=<n>`), `review-prs` `enumerate --batch-size`
- User action: none. To review a large repository in chunks, add `"batch_size": 25` (or another size) to its entry with `review_config.py write`, and run `review-prs` again for each later chunk.
- Pull request: #1341

### A pull request runs a mutation gate beside Validation

- Level: patch, since it changes CI and contributor guidance, not anything a deployment installs.
- Contract: none
- User action: none. A contributor now sees a `Mutation gate` check on each pull request. Its step summary gives each changed module's kill ratio and surviving mutants, and is the record. The template's Validation section asks only for the judgment it dictates: kill each survivor on a changed line where the mutation alters behavior a caller relies on, or name it as equivalent. Nothing from the summary is copied into the pull request.
- Pull request: #1339

### deploy.py names the path and reason of each failure the recovery and installation guides describe

- Level: patch, defect fixes that make the deployer's messages match its documents.
- Contract: `ERROR: <tool> did not finish within <seconds> seconds` (now printed by `check` for the Codex sandbox probe, in place of `codex debug prompt-input named no sandbox mode`), `ERROR: Recovery of run <run-id> failed at <path>: <reason>` (in place of `WARNING: Failed to restore backup for <item>`), `ERROR: Could not finish the deployment: <path>: <reason>` (in place of `ERROR: Unexpected OSError: ...`), `Cancelled after the deployment began; its changes are reconciled before exit.` and `Deployment cancelled; reconciling the current journal before exit...` (in place of `ERROR: Unexpected KeyboardInterrupt: `), `ERROR: Could not finish recovery: <path>: <reason>` (in place of `ERROR: Unexpected OSError: ...` when recovery stops)
- User action: none. A script that matched one of the old lines should match the new one.
- Pull request: #1340

### A pull request declares a revert of a file to an older state of main

- Level: patch, since it changes contributor validation and no deployed skill, deployer command, or record.
- Contract: the pull request body's revert declaration, ``Reverts `<path>` to its state before <commit>``, on a line of its own outside an HTML comment, as "Pull requests" in `docs/implementing-changes.md` and the template state.
- User action: none for a user who deploys; a contributor whose pull request reverts a file on purpose adds the line to its body.
- Pull request: #1337

### review-prs and code-review-core declare Copilot CLI optional

- Level: patch, a metadata correction with no contract change.
- Contract: none
- User action: none. The two skills' metadata now matches what `python deploy.py check` reported all along: Copilot CLI is optional, and the review skills run fully without it.
- Pull request: #1335

### code-review-core no longer ships its test archive builder

- Level: minor, a file removed from a deployed hidden skill; nothing a user runs changes.
- Contract: none
- User action: none; the next deployment reports `ejryan89-code-review-core` under `RENAMED` (from `code-review-core`, as the rename entry for #1439 says) and installs it without `scripts/review_fixture.py`.
- Pull request: #1329

### The regression suites run through pytest, and skill-core no longer ships its test base

- Level: minor, a new development prerequisite for contributors and a file removed from a deployed hidden skill; nothing a user runs changes.
- Contract: none
- User action: none for a user who deploys; the next deployment reports `ejryan89-skill-core` under `RENAMED` (from `skill-core`, as the rename entry for #1439 says) and installs it without `scripts/git_test_base.py`. A contributor runs `python -m pip install -r requirements-dev.txt` to install pytest, runs a suite with `python -B -m pytest <suite>` from the repository root instead of `python <suite>`, and isolates a suite's git by nothing at all: the root `conftest.py` does it, and a test class or suite module adds settings as `git_config`.
- Pull request: #1327

### What changed, as a user meets it

- Level: patch; a record entry in a repository skill's reference file, nothing deployed.
- Contract: none
- User action: none
- Pull request: #1325

### Validation requires ruff 0.17.1

- Level: patch, a development-dependency move with no contract change.
- Contract: none
- User action: contributors reinstall the development dependencies with `python -m pip install -r requirements-dev.txt`; validation stops on ruff 0.17.0 and names the floor. Users who only deploy need nothing.
- Pull request: #1326

### Deployed skills no longer carry their regression suites

- Level: minor, a change to what a deployment holds; it asks nothing of the user.
- Contract: none
- User action: none. The next deployment reports each skill that had a suite under `UPDATED` and removes the suite files from `~/.claude/skills/<skill>/scripts/`. A skill you edited locally is preserved as before.
- Pull request: #1315

### Validation requires ruff 0.17.0

- Level: patch, a development-dependency move with no contract change.
- Contract: none
- User action: contributors reinstall the development dependencies with `python -m pip install -r requirements-dev.txt`; validation stops on ruff 0.16.10 and names the floor. Users who only deploy need nothing.
- Pull request: #1314

## v0.9.0

Level: minor.

### The hub guard reads an alias wherever its call runs, and its PowerShell reader matches the Bash one on quotes and `$env:` assignments

- Level: patch, a defect fix in a contributor-facing tool with no contract change.
- Contract: none
- User action: none, in a clone that has not opted into the guard. In one that has, these are now refused where they were allowed:
- from a worktree, an alias the repository defines that writes the hub, such as `git hop` for `!git -C "<hub>" commit`;
  - from a worktree, an alias that cannot be read;
- through the PowerShell tool, a refused subcommand quoted in part, such as `git com'mit'`;
- through the PowerShell tool, a command that sets a variable and then moves into the hub through it, such as `$env:TEMP = '<hub>'; Set-Location $env:TEMP; git commit`;
- through the PowerShell tool, a `pwsh -c` or `Invoke-Expression` string holding an environment variable, in a command that names git.

Through the PowerShell tool, a plain assignment of a literal location variable, such as `$env:GIT_WORK_TREE = '<this worktree>'; git commit` from that worktree, is now allowed where it was refused as unplaced. An alias that cannot be read is now allowed with a note in a repository with no guarded hub in view.
- Pull request: #1310

### An upgrade note names a shipped skill's changed argument, status line, or exit code under Contract

- Level: patch, a documentation change to the upgrade-note rule with no contract change.
- Contract: none
- User action: none. A contributor who changes a shipped skill's argument, status line, or exit code names the skill and each item in backticks under `Contract:`, as the `Contract:` field in `docs/upgrade-notes.md` says. A change to a repository skill's lines says `Contract: none`.
- Pull request: #1309

### review-document's fixes from #1220 are restored after a later merge reverted them

- Level: patch, defect fixes restored with no contract change.
- Contract: none
- User action: none. This change restores what #1220's entry in this release describes, and it changes no contract beyond that entry.
- Pull request: #1308

### dotnet-format requires the .NET SDK and leaves the deprecated global tool optional

- Level: minor, a changed tool requirement in the deployer operation contract: the skill's required tool is now the .NET SDK.
- Contract: `deploy-meta/dotnet-format.json` (its `tools` and `optional_tools`)
- User action: none if the .NET SDK 9.0.200 or newer is installed. With only the `dotnet-format` global tool, `python deploy.py check` now reports `dotnet (used by dotnet-format)` under `MISSING` and the global tool under `OPTIONAL`, and the skill stops on any `.slnx` or SDK-style `.sln`, as it already did; install the .NET SDK to format those. The global tool is still used, and still needed, only for a `.sln` holding a project older than SDK-style.
- Pull request: #1306

### The deployer refuses every Windows device name, COM0 and LPT0 included

- Level: patch, a defect fix: the deployer and the review snapshot now read one list.
- Contract: none
- User action: none, unless a source of yours names a skill, bundle, or item `com0`, `lpt0`, or a device name followed by spaces before an extension, such as `con .md`; rename it, since Windows opens each as a device.
- Pull request: #1306

### The fsops policy reads writes through `sys.modules` and a module's `__dict__`, and `--changed` reaches the deployer suites for a skill's metadata

- Level: patch, stricter validation of this repository's own code and a wider local selection, with no contract change.
- Contract: none
- User action: none. A contributor whose deployer code calls through `sys.modules[...]`, `module.__dict__[...]`, or a literal lookup of a module loader now sees the write counted. A call through any other subscript, or through a module named by anything but a literal, is now reported as unresolved. `python -B tests/run_validation.py --changed` now runs `tests/deployer/test_rendering_locking.py` and `tests/deployer/test_bundles_dependencies.py` for a change under `deploy-meta/`.
- Pull request: #1311

### The merge shepherd names a pull request in conflict with main and flattens GitHub text onto its lines

- Level: patch, a defect fix in a repository skill with one new status line; nothing ships.
- Contract: none
- User action: none. A shepherd session running `shepherd-pull-requests` now meets `CONFLICT #<number> <branch> head <commit> merge origin/main and resolve` for a pull request whose merge state is `DIRTY`, and the tick exits 1 while one is open; message the session that owns the branch once per head, as `SKILL.md` section 2 says. Branch, path, state, and step names in its lines are flattened onto one line.
- Pull request: #1307

### change-skill's gates owe the runtime canary for a flip of a skill's selectable flag

- Level: patch, a defect fix in a repository skill's gate.
- Contract: none
- User action: none. A contributor whose change flips `selectable` in a `deploy-meta` file now sees `GATE runtime-canary <skill>` and runs the `runtime-canary` repository skill before the pull request.
- Pull request: #1305

### audit-repository's remove-briefs deletes only a briefs directory holding its run's marker

- Level: patch, a defect fix in a repository skill.
- Contract: none
- User action: delete by hand any briefs directory left from a run before this change. `remove-briefs` now refuses it because it holds no `.audit-repository-briefs.json`. A run now writes that marker before its first brief.
- Pull request: #1305

### Claude Code needs 2.1.295 or newer for the code-review reviewer's guard to block when it cannot run

- Level: minor. A raised tool floor, which would be major after 1.0.0, and a change at the reviewer trust boundary: the `code-review-reviewer` agent's guard hook declares `onFailure: "block"`, so in Claude Code a reviewer's tool call is denied, no longer allowed, when the guard cannot start, times out, or exits with an unexpected status. Claude Code has its first floor, 2.1.295, the first release that honors the setting, and `python deploy.py check` reports an older one as `OUTDATED` (`needs 2.1.295 or newer`); Claude Code stays optional, so deploying is not blocked.
- Contract: `deployer/tools.py`
- User action: update Claude Code to 2.1.295 or newer (on Windows, 2.1.299 or newer also blocks a reviewer call when Git for Windows is not installed), then redeploy so the updated agent reaches `~/.claude/agents`.
- Pull request: #1276

### The runtime canary's `--changed-since` default and the release audit's default base are the last release, not the nearest tag

- Level: patch, a defect fix in two repository tools with no contract change.
- Contract: none
- User action: none for a release run. A contributor who relied on `python -B tools/runtime_canary.py --changed-since` or `audit_repository.py release` starting at a pre-release or other non-release tag passes that tag explicitly (`--changed-since <tag>`, `--since <tag>`); with no `vX.Y.Z` tag reaching `HEAD` both now fail and ask for one.
- Pull request: #1270

### The worktree survey writes no checkout's index and marks one git cannot read

- Level: patch, defect fixes in the repository's own tool with no contract change.
- Contract: none
- User action: none. `python tools/worktrees.py list` now reads each worktree without refreshing its index, and lists a checkout git cannot read, such as one whose `.git` file names a folder that is gone, as `unreadable` with dirty `-` instead of as a clean one.
- Pull request: #1271

### The filesystem-write and platform policies read more forms

- Level: patch, stricter validation of this repository's own code with no contract change.
- Contract: none
- User action: none for a user. A contributor's deployer change now fails validation when a sanctioned `tempfile` call names a `prefix` or `suffix` that is not a literal free of path separators; when it writes through `getattr(module, "name")`, `importlib.import_module("name")`, `operator.methodcaller` or `attrgetter`, a module passed as a value, `logging.config.dictConfig` or `fileConfig`, `zipapp.create_archive`, `venv.create` or `EnvBuilder`, or `Path.copy` or `Path.move`; or when it calls a callable another call returns, as in `factory()(path)`. Code under `deployer/`, `tools/`, `deploy.py`, or the validation runner now fails when it names a POSIX-only signal, signal function, process-group or child-wait call, or open flag, `os.add_dll_directory`, `sys.winver`, `sys.dllhandle`, the `winsound`, `_overlapped`, or `syslog` module, the `tasklist` command, a further Windows environment name such as `WINDIR` or `ProgramFiles(x86)`, or `pathlib.PureWindowsPath`, `WindowsPath`, or `PosixPath` outside `deployer/platform_support.py`, unless the module states why in `PLATFORM_ALLOWED`.
- Pull request: #1272

### The pool and command policies read more ways to change shared state or start a process

- Level: patch, a contributor-facing validation change with no contract change.
- Contract: none
- User action: none for a user who deploys. Contributors: a policy check now fails when it changes `os.environ` through an aliased `|=`, calls `os.dup2`, changes `os.environb`, reaches `os.environ` through `getattr` or `sys.modules`, or uses a lookup by a computed name that may reach a stream, the environment, or the working directory. A skill script now fails when it hands on a runner held in a dict or tuple indexed where it is written, or takes a runner from a module looked up by a computed name, and has no `COMMANDS_ALLOWED` reason for it. The policy also reads `os.startfile`, `pty.spawn`, an event loop's `subprocess_exec` and `subprocess_shell`, `asyncio.subprocess`'s runners, and a runner reached through `importlib.import_module`, `__import__`, or `sys.modules` as starting a process, and checks the program each one starts.
- Pull request: #1269

### The shepherd tick names a merged worktree pushed under another branch name, with every branch to delete

- Level: patch, a defect fix in a repository skill for working on this repository; nothing deployed changes.
- Contract: none
- User action: none. A shepherd session meets the `MERGED` line in a new shape, `MERGED #<number> worktree "<path>" branch <branch> [branch <branch>]`: one `branch <branch>` for each local branch to delete, the worktree's checked-out branch first and then the pull request's head branch when a local branch of that name exists; a detached worktree with no such branch has none. It now also names a worktree matched by commit, whose branch is not the pull request's.
- Pull request: #1268

### A GitHub login is read by GitHub's rule in github-activity-report and the code-review configuration

- Level: minor, input validation brought to GitHub's own rule, refusing a configuration key and argument values an earlier release accepted. That would be major after 1.0.0.
- Contract: the code-review configuration's `dashboard.author_names` keys (GitHub's login rule in `skills/skill-core/scripts/github_logins.py` replaces the pattern `[A-Za-z0-9][A-Za-z0-9-]{0,38}`), and the `github-activity-report` arguments `--org` and `--user`
- User action: none, unless your code-review configuration's `dashboard.author_names` names a login with two hyphens in a row or a trailing hyphen, which GitHub no longer issues: the configuration is then refused until you correct the key. `github-activity-report` refuses `--org` or `--user` values longer than thirty-nine characters, or with a misplaced hyphen or underscore, which name no GitHub account. Both now accept an Enterprise Managed Users login such as `mona_acme`.
- Pull request: #1261

### Fact lines replace every control character with a space

- Level: patch, a safety fix to how every skill prints text on one line.
- Contract: none
- User action: none. A control character in text a skill prints on one line, such as a terminal escape in a review finding's title or a Git message, is now a space in every skill, as it already was in `repo-cleanup`. In `repo-cleanup`, a branch or worktree whose name holds a C1 control character is now reported `PRESERVED` with the reason instead of offered for removal.
- Pull request: #1261

### The duplication policy reads repository skills and the validation policies

- Level: patch, a contributor-facing validation change with no contract change.
- Contract: none
- User action: none for a user who deploys. A contributor who copies a definition or a long constant between files under `.claude/skills/` or `tests/validation/`, or between one of them and `skills/`, `deployer/`, or `tools/`, now fails validation. Import one copy (a policy helper from `tests/validation/validation_support.py`), or sanction it with `DUPLICATION_ALLOWED` as "Validation" in `docs/adding-a-skill.md` describes.
- Pull request: #1263

### The code-review analyzer inventory counts a project that imports its SDK, and reads a project file with a byte that is not UTF-8

- Level: patch, a defect fix with no contract change. The inventory reviewers check `available` coverage against now lists the SDK's analyzers for a project whose SDK comes through an `Import`. It also reads a project file as `dotnet-dependencies` and `dotnet-format` do, instead of listing one with an invalid byte as unread.
- Contract: none
- User action: none
- Pull request: #1262

### update-coding-agent-skills no longer stops at a pre-release tag

- Level: minor. It changes when the skill's `MAJOR_UPDATE` status line fires: a tag with a suffix such as `-rc.1` is no longer a release, so only a final `vMAJOR.MINOR.PATCH` release that raises the breaking component stops the update.
- Contract: none
- User action: none. The repository publishes no suffixed tags.
- Pull request: #1259

### The shepherd tick names a pull request out of step with its branch, judges the newest run on a head, and updates a behind branch GitHub has not computed

- Level: patch, defect fixes in a repository skill for working on this repository; nothing deployed changes.
- Contract: none
- User action: none. A shepherd session meets a new line, `OUT_OF_STEP #<number> <branch> head <commit> branch <commit>`, which asks it to message the owner of `<branch>` to merge `origin/main` and push, a new `JUDGED ... superseded by run <id>` form, which needs nothing, and a new last line, `FAILED cannot read origin's branches: <reason>`.
- Pull request: #1255

### The deployer holds the Windows device names once

- Level: patch, an internal consolidation with no behavior change.
- Contract: none
- User action: none.
- Pull request: #1256

### update-coding-agent-skills ends with DEPLOY_PINNED when the deployer refuses a pin check did not name

- Level: minor. A new status line, `DEPLOY_PINNED <ref> <commit>`, for `update-coding-agent-skills`.
- Contract: the `update-coding-agent-skills` status lines
- User action: none. When `deploy.py check` does not name a pin but the deployment was made with `deploy.py --at`, the update now ends with `DEPLOY_PINNED <ref> <commit>` instead of `DEPLOY_FAILED 1`. Unlike `PINNED`, which stops before anything is fetched, the clone was fetched and fast-forwarded to `origin/main` (and switched to `main` if it was on another branch); nothing was deployed, and the installation stays at the pinned commit until you start the skill again with `--unpin`.
- Pull request: #1251

### review-prs and review-document carry one run list from `prepare` to every later pipeline command

- Level: minor, new pipeline arguments and status lines; every existing form is still accepted.
- Contract: `prepare --batch`, `prepare --runs`, `prepare --canary owner/repo#N`, a repeatable `prepare --fixture`, `prepare` taking more than four pull requests, `--runs` on `workflow`, `wait-reviewers`, `check`, `finalize`, and `unfinalized`, and the status lines `RUNS <run list> pending=<n>`, `UNPREPARED <selector>`, and `WORKFLOW none`.
- User action: none. A script of your own that reads `prepare`'s output sees a `RUNS` line last.
- Pull request: #1252

### repo-cleanup ends its run with a `report` command

- Level: minor, a new command and status lines in a shipped skill.
- Contract: `skills/repo-cleanup/SKILL.md` (the new `report` command, its `--record` and `--aborted` arguments, and its `REPO <path> <state>` lines with the new `aborted` state, `QUIET <path>...`, `PROCESSED <text>`, and `FAILED <reason>` lines; the sweep's new `--record` argument, which step 3's re-sweep passes; and the `sweep.record` file a sweep writes in its plans directory)
- User action: none.
- Pull request: #1248

### flag-review-finding add takes a finding by its report label

- Level: minor, an additive argument form: `--finding` accepts the report label `v2 F003`, which it refused before, and reads the review version from it. `--review-version 2 --finding F003` still works.
- Contract: the `flag-review-finding` `add` argument `--finding`, and its new refusal `FAILED Report label '<label>' names review version <n>, not <m>` for a `--review-version` that disagrees with the label beside it.
- User action: none.
- Pull request: #1249

### review-insights prints the report and decision arguments it used to leave to the session

- Level: minor, new status lines on existing commands with no existing line or argument changed.
- Contract: the `review-insights` status lines `SCOPE_ARGUMENTS` (printed by `scope`), `DECIDE` (printed by `report` and `synthesize` after each recommendation), and `DECIDE_CUSTOM` (printed by `report` after the custom candidates)
- User action: none. Redeploy to get the skill that passes them; a script that reads these commands' output by line kind sees the new lines.
- Pull request: #1250

### Validation reads the checkout it runs in whatever repository GIT_DIR names

- Level: patch, a defect fix in the validation runner with no contract change.
- Contract: none
- User action: none. A contributor who runs `python -B tests/run_validation.py` from a git hook or a shell that exports `GIT_DIR`, `GIT_WORK_TREE`, or `GIT_INDEX_FILE` now gets the checkout's file list, changed files, and branch, not another repository's.
- Pull request: #1247

### update-pr-dashboard builds the review-prs arguments with a new `review-arguments` command

- Level: patch, a new command the skill runs internally; what the user is asked and what `review-prs` receives are unchanged.
- Contract: none
- User action: none. Redeploy to pick up the skill. `dashboard_pipeline.py review-arguments --confirm owner/repo#N ... [--scope auto|full|incremental]` prints `SCOPE_NEEDED owner/repo#N` or one `REVIEW_ARGUMENTS <arguments>` line, and step 3 of the skill runs it in place of building the arguments itself.
- Pull request: #1246

### A shepherd-pull-requests repository skill runs the merge shepherd's tick

- Level: minor, a new repository skill for working on this repository; nothing deployed changes.
- Contract: none
- User action: none. A session that shepherds pull requests in the hub can run `/shepherd-pull-requests` on its repeating prompt in place of a prose check-in.
- Pull request: #1244

### implement-change opens a pull request through its own script

- Level: patch, a repository skill's procedure moved into a tested script. Nothing a deployment installs changes.
- Contract: none
- User action: none. A contributor following `implement-change` runs `.claude/skills/implement-change/scripts/pull_request.py` with `draft`, `check`, and `open` in step 8, in place of writing the body by hand and pasting the title into `gh pr create`.
- Pull request: #1240

### audit-repository looks up milestones and carried issues, splits large areas, and adds duplicate search and briefs removal

- Level: minor, a repository skill's new commands and status lines.
- Contract: none
- User action: none for users of the deployed skills. A contributor running the audits needs `gh` signed in, records the rotation area from a worktree (the main checkout is refused), runs `duplicates` before filing and `remove-briefs` after, and reads `BRIEF <area>-<part>` names when an area holds more than 60 files.
- Pull request: #1241

### change-skill reads contract sections and names the gates a change owes by script

- Level: patch, a repository skill's new commands for contributors; no shipped skill, deployer, or contract file changes.
- Contract: none
- User action: none. A contributor following `change-skill` now runs `python -B .claude/skills/change-skill/scripts/change_skill.py section "<title>"` to read a cited section, and `python -B .claude/skills/change-skill/scripts/change_skill.py gates` to list the `REGENERATE` and `GATE` lines the change owes.
- Pull request: #1242

### `tools/skill_evals.py` prints each failure's kind and the pull request's citation block

- Level: patch, a repository tool's output for contributors; no shipped skill or contract changes.
- Contract: none
- User action: none. A contributor running `evaluate-skill` now pastes the block between `CITATION BEGIN` and `CITATION END` into the pull request's Validation section. A `FAIL` line has its kind (`judgment`, `run`, or `record`) before its quoted reason, and each run that counts for nothing gets a `NOT_COUNTED` line.
- Pull request: #1245

### The runtime canary names the skills a change reaches, prints its record, and removes a home that passed

- Level: patch, a repository tool for contributors; no shipped skill or deployment contract changes.
- Contract: none
- User action: none for users. A contributor running the `runtime-canary` repository skill names the skills with `python -B tools/runtime_canary.py --changed-since origin/main` (or `--changed-since` alone for a release, from the latest tag), pastes the `RECORD_BEGIN` to `RECORD_END` block into the pull request, and passes `--keep-home` to keep the transcripts of a run that passed, which the canary otherwise deletes.
- Pull request: #1243

### `analyze-skill-cost` prints its own stop line and scans a skill folder

- Level: minor. The skill has a new status line and a new argument form.
- Contract: `skills/analyze-skill-cost/SKILL.md` (the new `STOP <message>` status line `skill_inventory.py locate` prints after `NOT_FOUND` and its `AVAILABLE` lines or after `AMBIGUOUS` lines, and alone for an empty name, where it printed `FAILED invalid skill name ''`; `locate`'s name argument, now optional; and `skill_inventory.py scan`'s skill-folder argument, which it takes beside files)
- User action: none. Deploy to get the new `SKILL.md` and script together.
- Pull request: #1239

### An entrypoint reviewer's finding on a file the pull request does not change is refused and retried

- Level: patch, a defect fix that holds the entrypoint result to the rule its prompt already states.
- Contract: none
- User action: none. A repository's entrypoint reviewer whose result names a file outside the pull request's diff gets a `RETRY` line from `check` naming the finding, as a specialist's off-diff finding does, and `finalize` fails on such a result rather than recording it.
- Pull request: #1232

### A missing `pdftotext` is reported with the versions to install

- Level: patch, a clearer message with no contract change.
- Contract: none
- User action: none. When no `pdftotext` is installed, `python deploy.py check`'s `pdftotext` line and a PDF review's refusal end with `install Xpdf 4.06 or newer or Poppler 26.10.0 or newer`, and on Linux the Xpdf hint after it, as the refusal of an unsupported `pdftotext` already did.
- Pull request: #1232

### The review-insights and repo-cleanup suites hold the behaviors earlier audits found untested

- Level: patch, test coverage with no change to the skills' behavior.
- Contract: none
- User action: none
- Pull request: #1236

### update-pr-dashboard documents that a pinned pull request is never offered for review

- Level: patch, a documentation correction; the skill already behaved this way.
- Contract: none
- User action: none. A pull request you pin with a status override keeps showing its AI review state, but is never offered for a review; clear the override or run `review-prs` on it to have it reviewed.
- Pull request: #1236

### The dotnet bundle has its own page

- Level: patch, documentation only.
- Contract: none
- User action: none. `docs/dotnet.md` describes what the `dotnet` bundle's skills share and how to select it.
- Pull request: #1230

### Deployer tests hold the recovery and migration promises and pin usage errors at exit 2

- Level: patch, test coverage and a documentation clarification; no behavior change.
- Contract: none
- User action: none
- Pull request: #1231

### Validation selects what a change reaches with `--changed`, refuses an empty `-k`, and fails on skipped tests and TODO comments

- Level: patch, contributor tooling with no contract change.
- Contract: none
- User action: none for a user who deploys. A contributor runs `python -B tests/run_validation.py --changed` for the local checks instead of a `-k` list; a reach no file name or import shows goes in `CHANGE_REACHES` in `tests/validation/job_selection.py`. A `-k` that matches no policy check and no suite exits 2. A unittest or pytest skip or expected-failure marker, other than a skip on the platform alone, and a `TODO`, `FIXME`, or `XXX` comment fail validation; a skip that must stay is sanctioned beside the code in a module-level `SKIP_ALLOWED`.
- Pull request: #1235

### Tagging checks the release's upgrade-notes section with `release_notes.py --check`

- Level: patch, a change to the maintainer's release procedure and repository tools with no contract change.
- Contract: none
- User action: none for a user who deploys. A maintainer cutting a release runs `git fetch origin main --tags` and `python tools/release_notes.py vX.Y.Z --check` before tagging and tags once it prints `CURRENT`. When it prints `BEHIND`, carry the entries it lists into the section through a pull request. `tools/deployable_report.py` has no `owned` command, and `leftovers` takes no `--owned`.
- Pull request: #1233

### github-activity-report documents that a refused argument exits 2

- Level: patch, a documentation correction of a stated exit code; the script already behaved this way.
- Contract: none
- User action: none. The skill's Failures section now says an argument the script refuses, such as an organization's display name in place of its login, exits 2 with the reason on stderr and nothing on stdout, rather than the `FAILED` line and exit 1 it promised.
- Pull request: #1229

### Repository tools refuse what they could not handle, and exit 2 for an input they cannot read

- Level: patch, defect fixes in repository tools; no shipped skill or contract changes.
- Contract: none
- User action: none for users of the shipped skills. Contributors meet these changes. `tools/new_skill.py` refuses a description over 1,024 characters and a name a repository skill already has, and checks `docs/skills.md` before it writes anything. It also prints a `REMAINING` line for each unused grant and each unrun `--tool`. `tools/worktrees.py new` takes only `feat`, `fix`, `docs`, `test`, `refactor`, `chore`, `ci`, `build`, or `inv` as the kind. `tools/release_notes.py --write`, `tools/deployable_report.py`, and `tools/runtime_prompts.py` exit 2 with an `ERROR:` or `FAILED` line naming the file they cannot read or write, where they ended with exit 1 before. `python tools/skill_shims.py` reports any file in `.agents/skills` other than a shim's own files, and a user-only repository skill's shim gains `agents/openai.yaml`.
- Pull request: #1225

### `deploy.py --uninstall` removes what this source deployed without a prompt

- Level: minor, a new deployer flag.
- Contract: `deploy.py --uninstall`
- User action: none. A script that uninstalls by piping `none` into the selection prompt, such as `'none' | python deploy.py` or `printf 'none\n' | python3 deploy.py`, keeps working. Replace it with `python deploy.py --uninstall`, and `python deploy.py --uninstall --dry-run` for the preview, so that it no longer depends on the prompt's wording or on the menu being shown.
- Pull request: #1223

### `deploy.py check` reports the Codex sandbox setting and the Python app execution aliases on Windows

- Level: minor, new output lines.
- Contract: `deploy.py check` (the `python command` and `codex sandbox` lines)
- User action: none. On Windows, a `python command` or `codex sandbox` line reported `UNUSABLE` names a machine setting Codex CLI needs before it can run a skill's scripts, with the section of `docs/codex-support.md` that says how to put it in place.
- Pull request: #1223

### A token in a fence of another name for Bash or Python is escaped, and one in a language the deployer cannot escape for is refused

- Level: minor, refusing input an earlier release deployed. That would be major after 1.0.0.
- Contract: `deploy.py` (the template sources a deployment renders: a template token in a fence of a language the deployer cannot escape for is refused, and one in a fence of another name for Bash or Python is held to that language's rule)
- User action: none, unless a source you deploy writes a template token in a `fish`, `cmd`, `bat`, `batch`, `javascript`, `js`, `node`, `mjs`, `cjs`, `typescript`, or `ts` fence. That deployment now stops before changing anything and names the file. Move the example into a Bash, PowerShell, or Python fence. A token in a `py`, `python3`, `console`, `zsh`, `ksh`, or `dash` fence is now refused when its value holds a character that is unsafe in that language, as in a `python` or `bash` fence.
- Pull request: #1223

### A redeploy leaves an unchanged item in place

- Level: patch, a behavior fix with no contract change.
- Contract: none
- User action: none. An item reported `UNCHANGED` is no longer moved aside and reinstalled, so the bytecode caches its scripts made stay. A directory a terminal or an editor holds open no longer fails a run that had nothing to change there.
- Pull request: #1223

### update-pr-tracker is renamed update-pr-dashboard

- Level: minor. A skill rename and a configuration key rename, carried in a minor before 1.0.0.
- Contract: `skills/update-pr-tracker`, `skills/update-pr-dashboard`, `deploy-meta/update-pr-tracker.json`, `deploy-meta/update-pr-dashboard.json`, `operation_repository_sets`
- User action: run `python deploy.py --all` from the hub. It removes `update-pr-tracker` and installs `update-pr-dashboard`. If you had modified `update-pr-tracker`, the update preserves it beside the new skill: carry your changes over, delete its folder under `~/.claude/skills`, and the next deployment drops it and its adapter. Rename an `update-pr-tracker` key under `operation_repository_sets` in the code-review configuration to `update-pr-dashboard`; until then every code-review operation refuses the configuration, naming the key. Start the skill as `/update-pr-dashboard`, and update any permission rule you wrote for the old script path, `update-pr-tracker/scripts/tracker_pipeline.py`, which is now `update-pr-dashboard/scripts/dashboard_pipeline.py`.
- Pull request: #1227

### The dashboard names reviews that went stale since the last update, and refuses an unmatched removal

- Level: minor. A new output line and a new refusal.
- Contract: `docs/code-review-operations-contract.md` (under Formats, the Tracker record (`tracker`) rows `schema_version`, now `1` or `2`, and the new `reviews`, and the new Tracker review (`tracker.reviews.<pull>`) table)
- User action: none. The first update after updating reads the version 1 record as holding no reviews, so it names none, and it writes a version 2 record. A `--remove` naming no pull request the dashboard holds now fails, naming it, where it used to be ignored.
- Pull request: #1227

### A configuration not named config.json keeps its tracker record under its own name

- Level: patch. A defect fix: two configurations in one folder shared one record.
- Contract: `docs/code-review-operations-contract.md` (under Formats, the Tracker record (`tracker`) location: `<name>.tracker.json` beside a configuration named `<name>.json`, and `tracker.json` only beside `config.json`)
- User action: none, unless your code-review configuration file is not named `config.json`. Then run one update before your next `override --set`, which is refused until the record `<name>.tracker.json` exists. The old `tracker.json` beside it is no longer read and can be deleted.
- Pull request: #1227

### Linked dashboards and configurations stay linked and keep their mode

- Level: patch. A defect fix.
- Contract: none
- User action: none. A dashboard or configuration reached through a symbolic link is now updated where the link leads, and the replaced file keeps its permissions instead of becoming `0600`. A dashboard or configuration with a second hard link is refused, naming it.
- Pull request: #1227

### review-insights ranks the signals it keeps and prints one GUIDANCE_UNREADABLE line per file

- Level: minor, a new `fallback=partial` value on a printed line and a stated order for the report's signals. The rest is defect fixes.
- Contract: `review-insights` `GUIDANCE_UNREADABLE` (the new `fallback=partial` value), and `docs/code-review-operations-contract.md` (under Formats, the Signals (`insights.signals`) rows `severity_drift`, `verdict_flips`, `reviewer_disagreements`, and `guidance_overlaps`, which now state the order the strongest are kept in, and the Reviewer disagreement row `reports`, which now states which findings are kept and in what order)
- User action: none. A script that reads `GUIDANCE_UNREADABLE` lines should accept `fallback=partial`: the working-tree copy could not be read, and only some of the versions reviewers were given were found at a pinning commit. Regenerate a report to have its verdict flips and reviewer disagreements ranked; a report whose signals were edited by hand into another shape is refused on load until it is regenerated.
- Pull request: #1226

### The repository searches in audit-ai-config, dotnet-format, and dotnet-dependencies skip one stated set of folders and every nested checkout, and never loop through a junction

- Level: patch, defect fixes with no contract change.
- Contract: none
- User action: none. `dotnet-format` no longer fails on a junction or on a malformed solution under `packages/`, `.vs/`, or a nested clone or worktree, and it no longer chooses a solution from those folders. A folder it cannot list now ends the run as `FAILED <folder>: the folder cannot be listed: <reason>`. `audit-ai-config` no longer reports `AGENTS.md`, `AGENTS.override.md`, or nested `.mcp.json` files under `bin/`, `obj/`, `.vs/`, or a nested checkout. It also no longer repeats them through a link back into the repository. `dotnet-dependencies`, searching a directory without a solution, reports each nested checkout as an `UNREADABLE` line and does not read its projects; to answer for a submodule's projects, run it with `--root` on the submodule.
- Pull request: #1222

### repo-cleanup keeps worktrees holding an operation, refs, or hidden edits, removes ones holding only build and IDE output, and refuses offers it could not name

- Level: patch, defect fixes in a shipped skill's judgement with no command or fact kind added.
- Contract: none
- User action: none. Expect a sweep to keep, and report with the reason, a worktree with a bisect, rebase, merge, cherry-pick, or revert in progress, a ref under `refs/worktree`, `refs/bisect`, or `refs/rewritten`, or an edited file whose skip-worktree or assume-unchanged bit hides it from `git status`. It now removes a merged worktree whose only ignored files are `.vs`, `bin` and `obj` beside a .NET project file, or `node_modules` beside a `package.json`, and reports them as "regenerable path" where it said "regenerable cache". It lists a branch, worktree, or directory whose name holds a line separator, a control character, or a byte that is not UTF-8 under "Preserved", not offered. When Windows keeps a worktree's folder after Git deleted its record and files, the branch's reason says so, and the folder is offered as a leftover. `remove-directory` refuses with exit 1 a confirmed orphan that now resolves outside its area. A confirmation on a plan no sweep applied says `run the sweep again for a new plan`.
- Pull request: #1224

### Repository skills report what they could not read or write and hold their names

- Level: patch, defect fixes in repository skills and one validation policy; no shipped skill changes.
- Contract: none
- User action: none for users of the shipped skills. For maintainers: a repository skill under `.claude/skills/` and its `.agents/skills/` shim must be named by the skill naming rules in "Files" of `docs/adding-a-skill.md`, with a frontmatter `name` equal to the folder's name. `audit_repository.py rotation --record` leaves the record unchanged when its write fails.
- Pull request: #1221

### review-document reviews a committed document under git's name, skips a pull request's links, refuses an oversized document, and pairs each report with its fixture

- Level: patch, defect fixes with no contract change.
- Contract: none
- User action: none. `build` now ends with a `FAILED` line naming git's reason when git cannot read a committed document, where it used to review the document whole. It refuses a document over the 16 MiB a review reads before writing a fixture. It prints `SKIPPED <path> is a symbolic link ...` or `... a submodule ...` for a pull request document GitHub answers that way, instead of failing the whole build. `report` refuses a recorded report whose record is not the review of the fixture it is given.
- Pull request: #1220

### The skill evaluation refuses input it cannot judge, holds --records to what a run is held to, and writes no machine path into its results

- Level: patch, defect fixes in a repository tool; no shipped skill changes.
- Contract: none
- User action: none for users of the shipped skills. For the maintainer's `evaluate-skill` runs: a `--records` record must be one code-review-core's record contract accepts, at the scenario's review version, with every reviewer held by the guard and reporting the model its file is named for. A skill name with no scenarios, a non-positive `--timeout`, `no_finding_above MUST_FIX`, a category the scenario's manifest does not list, a drive path, and a results table holding anything but its header, separator, and rows are refused before anything runs.
- Pull request: #1216

### dotnet-format runs the SDK's dotnet format on a .sln of SDK-style projects and reads analyzer settings and the Roslynator package as the build does

- Level: patch, defect fixes with no contract change.
- Contract: none
- User action: none. A `.sln` whose projects are all SDK-style is now formatted by the .NET SDK's `dotnet format`, so it needs the .NET SDK 9.0.200 or newer, already the `dotnet` floor `deploy.py check` reports, and the `dotnet-format` global tool is used only for a `.sln` holding a project in the older format; only that tool skips an ASP.NET project's files. `config` reports a severity set in a `.globalconfig` as the repository's own, honours `root = true` only before a file's first section, and reports the package `present`, `missing`, or `unknown <reason>` from MSBuild's evaluation. `check` reports a file it cannot decode as `UNREADABLE` and checks the rest, and a failed `fix` names its `SAVED` and `UNFINISHED` files.
- Pull request: #1217

### Validation reads more of each rule it states

- Level: patch, stricter repository validation with no contract change.
- Contract: none
- User action: none. A contributor whose change writes one of the forms these policies used to miss is told so by validation, by file and line.
- Pull request: #1219

### flag-review-finding bounds a flag's category and body and the store's size, and refuses a pull request or review version named alone

- Level: patch, defect fixes: new refusals of input the store's readers could not use, with no change to the store's format.
- Contract: `docs/code-review-operations-contract.md`
- User action: none. `add` and `edit` now refuse a category longer than 120 characters and a body longer than 4000, `add` refuses `--pull` without `--repository` and `--review-version` without `--finding`, and a change that would make the flag store larger than 4194304 bytes is refused, each with a `FAILED` line naming why and the store left as it was. A store that already holds such flags still loads.
- Pull request: #1211

### audit-ai-config reports what it could not read and how Codex really loads instructions

- Level: patch, defect fixes in the audit engine's findings and Markdown report, with no contract change.
- Contract: none
- User action: none. A repository the audit called `RESULT COMPLIANT` may now be `RESULT ERRORS` when a file a check reads cannot be decoded, a root `AGENTS.override.md` masks `CLAUDE.md`, or the root file Codex chooses is empty. A Codex setup that relies on `CLAUDE.md` without an `AGENTS.md` now draws a `WARNING`, unless `.codex/config.toml` names it in `project_doc_fallback_filenames`. A script that reads the Markdown findings table sees punctuation as character entities, so it should read the `--json` report instead.
- Pull request: #1215

### The MCP handshake reads .vscode/mcp.json as the audit does and refuses an unstartable server alone

- Level: patch, defect fixes in the handshake's status lines.
- Contract: none
- User action: none. A `.vscode/mcp.json` without its `servers` wrapper is now `CONFIG_ERROR` with exit 1, not `CONFIG_WARNING` and `NO_SERVERS`, and its malformed entries are reported. A server whose command, args, cwd, or env holds a NUL, or whose env name is empty or holds `=`, is now `HANDSHAKE_FAILED` with that reason, and the servers after it still run, where the whole run used to end `FAILED`.
- Pull request: #1215

### dotnet-dependencies reports a version it cannot settle, finds a central versions file above the solution, answers through the SDK in any CLI language, and reports linked folders

- Level: patch, defect fixes with no contract change.
- Contract: none
- User action: none. Answers change where the earlier reading was wrong. A `Version`, `VersionOverride`, `HintPath`, or central `PackageVersion` version whose property reference cannot be settled, such as one from a property no file sets or set after an import not read, is reported as an `UNREADABLE` line and not applied, so the hop reads `v?` and `conflicts` no longer reports its text as a version. A `Directory.Packages.props` above the solution's folder is found as MSBuild finds it: read inside the checkout, and reported as an import not read, by its path, above it. An import report for `Directory.Build.props`, `Directory.Build.targets`, or `Directory.Packages.props` names the found file's path rather than its bare name. `dotnet nuget why` runs with `DOTNET_CLI_UI_LANGUAGE=en`, so a non-English machine no longer prints an `SDK_FAILED` line for every restored project. An `SDK_FAILED` reason for an answer the script cannot read names the first line printed. When the script searches a directory for `.csproj` files, a junction, a symbolic link to a folder, or a folder it cannot list is reported as an `UNREADABLE` line and not entered, where a dangling or looping junction used to end the run `FAILED`. A failed `graph` query no longer leaves an empty temporary folder.
- Pull request: #1213

### A renamed file is routed by its old path and its new one, and a document the extractor fails on is skipped rather than ending prepare

- Level: patch, defect fixes in the code-review pipeline. The rename rule makes routing review what the manifest already names.
- Contract: `docs/code-review-operations-contract.md` (under Formats, the reviewer manifest's Specialist (`specialists-manifest.specialists[]`) row `include`: a renamed file is matched by its old path and its new one)
- User action: none. A specialist now reviews a file renamed out of its `include` pattern, or into its `exclude`, and `validate-reviewer` shows that route. A Word document or PDF whose text cannot be read for any reason is an `unextractable` coverage gap, and the review is `INCOMPLETE` rather than failed.
- Pull request: #1214

### This repository's reviewer routes more files to its specialists

- Level: patch, a fix to the repository's own reviewer manifest with no contract change.
- Contract: none
- User action: none. A machine whose code-review configuration names `review-repository` reads the manifest at each pull request's base, so reviews of pull requests based after this change start the added reviewers on their own.
- Pull request: #1210

### curate-agent-memory checks the memory store at the start and reports odd entries instead of failing on them

- Level: minor. New status lines (`REFUSED` from `resolve`, `UNREADABLE` from `reindex`), a new `unreadable` key in the audit report, and new refusals, each of which stops the run before anything is written.
- Contract: none
- User action: none. You may now see these:
- `resolve` reports a memory directory that holds no `MEMORY.md`, or lies inside a skills directory, as `REFUSED <reason>` and lists the other candidates, and `audit` refuses it with the same `FAILED` line that `reindex` and `delete` print. The skill stops at Step 1 or 2 instead of at Step 5.
- `audit --output` refuses an existing file, or one inside the memory directory, Claude Code's projects folder, or a skills directory.
- `resolve` prints `FAILED git could not read the repository: <reason>` when git is missing, times out, or fails, where it printed "not inside a Git repository", or fell back to the linked worktree's own folder.
- In a submodule or a repository with a separate Git directory, `resolve` derives the store from the working tree, not the Git directory; if you curated such a store before, the directory it names now differs.
  - `--repo <subdirectory>` resolves to the repository's top level.
- A directory or link named `*.md` in the store is reported as unreadable, not read.
- Pull request: #1207

### Skill and agent frontmatter that YAML refuses is refused at deployment

- Level: patch, defect fixes with no contract change. The frontmatter reader refuses shapes a runtime's YAML parser would not load, which it used to read as text.
- Contract: none
- User action: none, unless you deploy skills or agents of your own from this source. If a deployment reports a frontmatter value as `a mapping; quote it`, `not a scalar`, `indented with a tab`, or a value going on after a comment, quote the value or fix its indentation as the message says.
- Pull request: #1206

### analyze-skill-cost no longer requires HOME, reports unreadable Markdown, and judges each command of a joined line

- Level: minor, a new status line with a new exit status. The rest are defect fixes that bring the inventory in line with its documented rules, and a dropped required variable, which asks nothing of an existing configuration.
- Contract: `deploy-meta/analyze-skill-cost.json` (the `required_vars` list no longer names `HOME`), and the `analyze-skill-cost` status line `UNREADABLE <path> <reason>` from `skill_inventory.py`: `inventory` prints it for a Markdown file that is not UTF-8 text, where it counted the file as costing nothing, and exits 1 after it, and `tools` and `scan` fail on one
- User action: none. A configured `HOME` is still accepted, and redeploying picks up the new wording and script.
- Pull request: #1204

### configure reports a failed read of its configuration as a read, and a menu answer requests each item once

- Level: patch, defect fixes with no contract file changed.
- Contract: the `ERROR: Could not read the configuration` and `ERROR: Could not write the configuration` lines `deploy.py configure` now ends a file failure with, followed by the path remedy and the `--debug` hint, replacing `ERROR: Could not write configuration`; the path in every `deploy.py` command's `ERROR: Could not ...` line, now printed with forward slashes on Windows; `requested_bundles` and `requested_skills` in `.deploy-manifest.json`, which now hold each root once.
- User action: none, unless a script of yours matches `Could not write configuration` or a backslash path in a `deploy.py` error line. Match the new lines instead.
- Pull request: #1203

### The runtime canary ends a run at its limit with everything it started, and reports a runtime it cannot start as that skill's failure

- Level: patch, defect fixes in repository tools; no shipped skill changes.
- Contract: none
- User action: none for users of the shipped skills. For the maintainer's canary lines: a runtime the canary cannot start for a skill is now `RUNTIME <runtime> <skill> FAILED "cannot run <program>: <reason>"`, and the run goes on to its other skills, runtimes, and `MATRIX` lines, so no rerun with `--runtime` is needed to judge the rest. `timed out after <n> seconds` now means the session was ended at that limit, along with every process it started.
- Pull request: #1205

### update-coding-agent-skills compares the deployed commit's release, not local main's, and refuses a version it cannot compare

- Level: minor. The `MAJOR_UPDATE <current>..<target>` status line measures `<current>` by the commit `python deploy.py check` names as deployed, gains the value `unknown` when check names none, and lists the commits from that commit; `FAILED` gains a release tag whose major or minor has more than 18 digits and a deployed commit the clone does not hold.
- Contract: the `update-coding-agent-skills` status lines
- User action: none, unless the update now stops with `MAJOR_UPDATE`: a clone you pulled by hand past a release without redeploying, an installation whose `check` reports `Deployed commit: unknown`, or a pin you leave with `--unpin` to an older major. Read the release notes for `<target>` and start the skill again with `--cross-major`.
- Pull request: #1208

### github-activity-report refuses malformed pages and values, and a refused gh api request names GitHub's reason

- Level: patch, defect fixes with no contract change.
- Contract: none
- User action: none. A report for a login or organization GitHub cannot search now fails with GitHub's reason after `Validation Failed (HTTP 422)`. Check both logins' spelling and that the token can read the organization.
- Pull request: #1202

### review-prs waits for its native reviewers before checking them, and reports a run that prepared nothing as it is

- Level: patch, defect fixes in a skill's instructions with no contract change.
- Contract: none
- User action: none. After the next deployment, a review-prs run that starts reviewers as native subagents waits for them before `check`, instead of spending a reviewer's retry while it is still working, and an empty batch or a run where every pull request was skipped is no longer reported as failed.
- Pull request: #1201

### The hub guard refuses a git command it cannot place while a hub is guarded, and reads commands by each shell's grammar

- Level: patch, a contributor-facing tool with no contract change.
- Contract: none
- User action: none, in a clone that has not opted into the guard. In one that has, these are now refused where they were allowed: a git command that would write the checkout it runs in and whose directory, repository, or subcommand the text does not settle (a `$VAR` the command does not set, a `$( )`, a `cd` that only some paths run or whose target is not a directory, anything after `source`), a command naming git that the guard cannot read (Bash it cannot parse, a computed `bash -c` or `eval` script, a PowerShell command when `pwsh` cannot be started), `git fetch --update-head-ok` or `-u` in the hub, `git apply` with `--check` after `--` or with `--apply`, a `--git-dir` or `GIT_DIR` naming the hub's `.git` from anywhere, `git -C <hub> --work-tree=<worktree>` (it writes the hub's index), and an `Edit` or `Write` under the hub's `.git`. The refusal says what it could not settle; write the directory into the command. The notes "could not tell where `git <subcommand>` runs" and "could not find pwsh" now appear only outside every guarded hub; inside one they are refusal reasons.
- Pull request: #1200

### dotnet-dependencies evaluates a project as MSBuild does, its imports in order and each framework's build apart

- Level: patch, defect fixes in the evaluator with no contract change.
- Contract: none
- User action: none. Answers change where the earlier reading disagreed with MSBuild. A `Directory.Build.props`, an explicit `Import`, and a `Directory.Build.targets` are now read, so a `Choose` or condition on a framework they set is decided with it; this replaces the earlier promise that a `Choose` under a `Directory.Build.props` is reported rather than chosen, which now happens only when the file cannot be read. A `Choose` in `Directory.Packages.props` sees the framework as it is before the project body. A framework set from another property (`$(Tfm)`) is that property's value. An SDK-style project's frameworks are its `TargetFrameworks`, else its `TargetFramework`, never a `TargetFrameworkVersion` beside them; a legacy project's build is named by the framework its `TargetFrameworkVersion` names (`net472` for `v4.7.2`) and its `$(TargetFramework)` is unset. Item, property, and metadata names match without case; a `VersionOverride` child, a `HintPath` attribute, and the last of conditioned or repeated `Version` children are read; a `GlobalPackageReference` reaches every project. A project with no restore no longer counts an `Include` whose condition fails in every build it has (earlier, every `Include` counted whatever its condition); one that may apply, such as one under `$(Configuration)`, still counts. New `UNREADABLE` reasons: an `Import` not read (its condition or path cannot be settled, or its file is missing, unreadable, or outside the examined tree), after which every property is unsettled; an `AssemblyName` that cannot be settled; a metadata value whose condition cannot be settled; and an item whose name cannot be settled.
- Pull request: #1199

### An installation last deployed before bundle members were recorded keeps every installed skill on its next --all

- Level: patch. This fixes how the deployer reads a manifest entry written before bundle members were recorded, with no contract change.
- Contract: none
- User action: none. If your last deployment was by v0.6.0 or earlier, the next `--all` no longer removes the skills of an opt-in bundle you chose whose bundle the source has since renamed, given a new member, or that sits beside a skill v0.6.0 installed through a bundle request, so no `--include` is needed. It also no longer installs the rest of an opt-in bundle you never chose, when the installation was a version 7 manifest and only a dependency pulled one member in. One case reads wider: a skill installed only as another skill's dependency, which the source no longer has that skill depend on, now counts as chosen, and the dry run installs the rest of its opt-in bundle. If that bundle is not one you chose, deploy from the menu of `python deploy.py` and leave it out.
- Pull request: #1198

### The skill evaluation tool grants exact script paths and judges only the run's own record

- Level: patch, defect fixes in a repository tool, with no contract change for shipped skills.
- Contract: none
- User action: none for a user of the shipped skills. A contributor whose `tools/` module passes `--allowedTools` to Claude Code writes each grant as a string or an f-string, or returns them from a function of the module, and grants each script by its quoted path; validation now holds those grants to the skill grant rules.
- Pull request: #1195

### The runtime canary counts only a script the interpreter opened, and removes only a home holding its marker

- Level: patch, defect fixes in a repository tool; no shipped skill changes.
- Contract: none
- User action: none for users of the shipped skills. For the maintainer's canary lines: `RAN` now needs a script file the interpreter could open, so a missing script, a folder, or `python -m` is `FAILED "never ran a script from the skill"`, and a script that does not compile shows `exit=1` on Python 3.12 or later. `--remove-home` refuses a folder without the `.runtime-canary/home.json` marker each run now writes, so delete by hand any home an earlier version made.
- Pull request: #1194

### audit-ai-config refuses a handshake outside the repository and reports links that lead out of it

- Level: patch, defect fixes that bring the scripts to their documented bounds.
- Contract: none
- User action: none. The handshake now prints `CONFIG_ERROR <file> Server '<name>': cwd '<cwd>' is outside the repository` (or `command '<command>' is outside the repository`) and `SKIPPED` for a server whose working directory or relative command leads out of the repository, where it used to start it. The audit reports `Link leads out of the repository; the audit does not follow it` as an inventory `WARNING` for each such link instead of reading the files behind it. A line break in a Markdown report cell now appears as a space, not `<br>`.
- Pull request: #1189

### audit-repository briefs write each path and ref as a quoted JSON string

- Level: patch, a defect fix in a repository skill with no contract change.
- Contract: none
- User action: none for a user of the shipped skills. For the maintainer, an `audit-repository` brief now lists each path and ref as a JSON string in code formatting, which its reader unquotes as the brief says.
- Pull request: #1167

### change-skill grants and the repository tools' --root

- Level: patch, a defect fix in a repository skill and contributor-facing tools with no contract change.
- Contract: none
- User action: none. Contributors meet the new forms: `tools/new_skill.py`, `tools/skill_shims.py`, and `tools/skill_reference.py` refuse a `--root` without `source.json` and `.claude/skills`, or one in a skills directory, as a usage error. `change-skill` now pre-approves only `skill_shims.py --write`, `skill_reference.py --write`, and `skill_reference.py`, so any other form of those two prompts.
- Pull request: #1171

### dotnet-format refuses solution entries outside the repository and never writes through a link

- Level: minor, a new output line (`REFUSED`) an agent reads; before 1.0.0 it ships in the next release's minor level.
- Contract: `csharp_layout.py REFUSED`
- User action: none. A solution whose entries name a project outside the repository holding it, or a network-share or device path, now sees `REFUSED <entry> <reason>` for each from the layout configuration check, and those projects no longer count toward `PACKAGE`. A fix or an added `.editorconfig` setting for a file that is, or lies below, a symbolic link or Windows junction is reported as `REFUSED <path> <reason>` and left undone. A changed file whose name starts with `@` or `-` is passed to the formatter as `./<name>`.
- Pull request: #1154

### curate-agent-memory keeps every fact on one line, honors the block on outside reads, and moves rules into a skill's source

- Level: minor, a new `skill-source` command and changed `resolve`, `reindex`, and `delete` results.
- Contract: none
- User action: none. `resolve` reports no memory directory when `permissions.blockReadsOutsideWorkingDirectories` is on and a repository's settings chose the directory, and the skill asks you to choose one. A rule moved into a skill now lands in that skill's source checkout, so deploy again for the deployed skill to carry it.
- Pull request: #1155

### analyze-skill-cost reports a grant that names no script, and reads commands from every fence and from code spans

- Level: minor. A new output line: `skill_inventory.py tools` prints `NO_SCRIPT_ALLOWED <entry>` for a shell pattern whose text before its `*` names a program but no script, such as `python *`, `bash -c *`, or `git *`, which the audit reports as MUST FIX and validation refuses. The audit now reads commands from a fence wherever Markdown allows one (indented, in a list item, in a blockquote, under a label such as `zsh`) and from a code span in which a program runs a script.
- Contract: none
- User action: none. A skill audited before this release may now show `NO_SCRIPT_ALLOWED`, or `UNGRANTED` and `GRANTED_REPOSITORY_CODE` for a command it shows in a code span or a fence the audit did not read; grant each script by name, or the `git` or `gh` subcommand it runs. A contributor whose skill grants such a pattern sees validation fail until it names the script.
- Pull request: #1156

### update-coding-agent-skills stops at TAG_SHADOWS_BRANCH when a tag is named main or origin/main

- Level: minor, a new status line: the update reads and moves `main` and `origin/main` by their full names, so a tag of either name no longer stands in for the branch, and when such a tag is on `origin` or in the clone the update stops before fetching with `TAG_SHADOWS_BRANCH` followed by each tag. A clone that holds such a tag now stops where it used to update.
- Contract: none
- User action: none, unless the update stops at `TAG_SHADOWS_BRANCH`: then remove the listed tag from the clone with `git tag -d <name>`, or have it removed from `origin`, and rerun the update.
- Pull request: #1137

### repo-cleanup keeps a directory Git tracks files in under a worktree area, with a new PRESERVED reason

- Level: patch, a defect fix. The sweep adds a status line, a `PRESERVED <path> <reason>` naming the files Git tracks there or Git's error, in place of an `ORPHAN` offer, and `remove-directory` exits 1 when Git now tracks a file in a confirmed directory. No line kind is added or renamed.
- Contract: none
- User action: none
- Pull request: #1093

### code-review-core refuses an origin on another host, and dotnet-format refuses a file above the read bound

- Level: patch, defect fixes with no contract change.
- Contract: none
- User action: none. A configured repository whose checkout's origin is on a host other than github.com, even one whose path ends in `github.com/<owner>/<repo>`, is now refused when a review prepares, as not a recognizable GitHub remote; point that checkout's `origin` at github.com. `dotnet-format` now refuses a solution, project, or `.editorconfig` file larger than `READ_LIMIT_BYTES` in skill-core's `scripts/dotnet_solution.py`, or one that is not a regular file, with a `FAILED` line naming the file and the reason, as `dotnet-dependencies` already reports such a file `UNREADABLE`.
- Pull request: #1094

### Programs are never found through a relative PATH entry, and git is started at the path the locator finds

- Level: patch, defect fixes with no contract change.
- Contract: none
- User action: none, unless a program the skills or `deploy.py check` use is reachable only through a relative `PATH` entry such as `.` or `bin`. In that case, name its folder by its absolute path in `PATH`.
- Pull request: #1095

### The pull request tracker writes pull request titles and author names as literal text

- Level: patch, a defect fix with no contract change.
- Contract: none
- User action: none. The next `update` rewrites every row of the owned section with the new escaping, so a title's punctuation is stored as character entities and Markdown in a title shows literally. A dashboard that a title already broke, so that `update` refuses with `Dashboard must contain exactly one marker pair`, needs the stray marker removed by hand once; after that, no title can break it.
- Pull request: #1092

### Skills pre-approve only the scripts they run, by name

- Level: patch, a defect fix that narrows what skills pre-approve.
- Contract: none
- User action: none. If you approved a skill's `scripts/*` commands before, Claude Code may ask once more for the narrower named commands. A command that reaches another skill's scripts through `scripts/../../` now asks for approval in the starting skill's turn. A new skill scaffolded with `python tools/new_skill.py` now grants `scripts/<name with underscores>.py` by name rather than `scripts/*`.
- Pull request: #1078

### review-insights prints record text on one line, and review-document refuses a document path the pipeline gives no reviewer

- Level: patch, defect fixes in two skills' printed lines.
- Contract: none
- User action: none. A `REVIEWER`, `EXAMPLE`, or Markdown value holding a line break now shows it as a space. A document whose path the code-review pipeline would leave out of every prompt, such as one holding U+2028 or starting with a drive letter, is now skipped or refused by review-document with the plain refusal.
- Pull request: #1061

### review-prs and review-document pre-approve only the scripts they run, and advance refuses a batch dated after today

- Level: patch, a defect fix that narrows what two skills pre-approve.
- Contract: none
- User action: none. If you approved `code-review-core`'s scripts for these skills before, Claude Code may ask once more for the narrower named commands. A `code-review-core` command the skills never run, such as `review_config.py`, now asks for approval when run in the review's turn. `review_pipeline.py advance` now refuses, with `FAILED <file> is dated <date>, after today, <today>`, a batch file dated after today in UTC, which `enumerate` never writes.
- Pull request: #1060

### dotnet-dependencies refuses a referenced project outside the checkout, and any file above its read bound

- Level: patch, a defect fix with no contract change.
- Contract: none
- User action: none. A solution whose entries or `ProjectReference` items name a project outside the checkout holding it (or, outside a checkout, outside the solution's directory), or a network-share or device path, now sees an `UNREADABLE` line naming that project and the reason instead of its facts, and the run exits 1. A file larger than `READ_LIMIT_BYTES` in the skill's `scripts/msbuild_reader.py`, or one that is not a regular file, is reported the same way.
- Pull request: #1015

### PowerShell, git, and mypy are never taken from the working directory

- Level: patch, a defect fix with no contract change.
- Contract: none
- User action: none. `deploy.py check`, a deployment, and validation started from a folder that holds a program named `pwsh`, `powershell`, `git`, or `mypy` now use the one `PATH` names, never the one in that folder.
- Pull request: #1012

### The reviewer guard denies network, device, and out-of-root paths unresolved, and never claims a run nested in another

- Level: patch, a defect fix in the reviewer guard with no contract change.
- Contract: none
- User action: none. Redeploy to pick up the guard. A guarded reviewer that names a path outside the system temporary directory and `code-review-core`'s folder, or a network or device path, is now denied with "give an absolute path inside your review run folder" or "give a local path, not a network or device path" before the guard touches it.
- Pull request: #1014

### Skill documents describe what repo-cleanup, dotnet-dependencies, and runtime-canary already do

- Level: patch, documentation of existing behavior.
- Contract: none.
- User action: none.
- Pull request: #969

### Documentation of the renamed-bundle exception and the runner

- Level: patch, documentation only.
- Contract: none.
- User action: none.
- Pull request: #970

### The code-review documents describe review-insights' output and refusals as the code has them

- Level: patch, documentation corrections with no behavior change: the format tables' descriptions now match what the code already writes and refuses, and no field, value, or line changes.
- Contract: `docs/code-review-operations-contract.md`
- User action: none
- Pull request: #968

## v0.8.0

Level: minor.

### A plain `--all` installs no unchosen opt-in bundle from a home v0.6.0 last deployed into, and keeps a renamed one only while it holds no new skill

- Level: patch, defect fixes with no contract change.
- Contract: none
- User action: none, unless your last deployment was v0.6.0 from a source with an opt-in bundle and it preserved or skipped a locally modified skill. In that case, preview the next `--all` with `python deploy.py --all --dry-run`. It may report `REMOVE` for the skills of an opt-in bundle you chose that the source has since renamed, moved a skill out of, or given a new skill, or of one that deployment installed a skill through only by a bundle request it recorded: one typed as `--include <bundle>`, chosen from the menu, or a bundle a plain `--all` installed. If it does, run `python deploy.py --all --include <bundle>`, naming that bundle by its current name, and name each skill the source moved out of it by its new selection item, its new bundle or its own name, with another `--include`. Otherwise the next `--all` in such a home installs nothing from an opt-in bundle you never chose: it reports `UNCHANGED` where it used to report `FRESH INSTALL` for the rest of a bundle whose member another skill only depends on. It also keeps a renamed opt-in bundle's skills `UNCHANGED` beside a preserved skill that a newly installed skill depends on, and beside a skill v0.6.0 preserved after you deselected it.
- Pull request: #930 and #914

### The hub guard reads a location variable assigned in parentheses or in a multiple assignment

- Level: patch, a defect fix in the repository's hub guard.
- Contract: none
- User action: none. From a worktree, a PowerShell command that assigns `GIT_DIR`, `GIT_WORK_TREE`, or `GIT_COMMON_DIR` in parentheses or as a target of a multiple assignment and then runs a refused git subcommand is now judged as running in an unknown place, as the plain `$env:` assignment is, instead of being allowed as acting on the worktree.
- Pull request: #928

### dotnet-dependencies reports a Choose on an unset framework under a Directory.Build.props instead of choosing it

- Level: patch, a defect fix in the condition reader with no contract change. Under a `Directory.Build.props`, a `Choose` whose `When` tests `$(TargetFramework)` before the project file sets it is no longer chosen as if the framework were unset. Its items are reported as `UNREADABLE` lines, and the run exits 1, so a project its `When` removes is no longer silently `MISSING`.
- Contract: none
- User action: none
- Pull request: #927

### dotnet-dependencies chooses a Choose branch once for its items, and reports an unevaluable Remove without a restore

- Level: patch, defect fixes in the condition reader with no contract change: a `Remove` in a `Choose` branch MSBuild never enters is no longer applied, nor in a project with a restore any other item there (no silent `MISSING` for a project a never-entered `Otherwise` removes), while a project with no restore still counts every `Include` and `Update` whatever its condition, and under a `Directory.Build.props` a `Choose` on a framework the project has not set yet is reported rather than chosen, as #927's entry says; a project with no restore whose conditional `Remove` cannot be evaluated keeps the item and now prints an `UNREADABLE` line naming the `Remove`, exiting 1; and a project whose framework a `Choose` with an unevaluable `When` sets now names every framework its branches may give it.
- Contract: none
- User action: none
- Pull request: #912

### The hub guard reads a git location variable through \Environment::, variable notation on the provider, and a cast, and no longer through Environment::\name

- Level: patch, a defect fix in a contributor-facing tool with no contract change.
- Contract: none
- User action: none. From a worktree, `Set-Item \Environment::GIT_WORK_TREE <hub>; git reset --hard` and `${Environment::GIT_WORK_TREE} = '<hub>'; git reset --hard` are now allowed only with the note that the guard could not tell where git runs, and in the hub `Set-Item Environment::\GIT_DIR x; git commit` is refused, as it was before v0.8.0's audit fixes: the guard refuses more.
- Pull request: #913

### The hub guard reads a git location variable named in any case in Bash and set through PowerShell's Environment:: path

- Level: patch, a defect fix in a contributor-facing tool with no contract change.
- Contract: none
- User action: none. In a clone that opts into the hub guard, a Bash command such as `git_work_tree=<hub> git reset --hard` from a worktree is now refused, and `Set-Item Environment::GIT_WORK_TREE <hub>; git reset --hard` in PowerShell is allowed only with the note that the guard could not tell where git runs.
- Pull request: #884

### A plain `--all` keeps a chosen opt-in bundle's skills when v0.6.0 also installed a new skill while preserving one

- Level: patch. It fixes a defect in this release's handling of a manifest v0.6.0 wrote.
- Contract: none
- User action: none. The affected home was deployed by v0.5.0 or earlier with an opt-in bundle. It was then deployed by v0.6.0 while a skill was locally modified (preserved) or skipped, and that deployment also installed a skill the earlier installation didn't have. On such a home, the first `--all` after the source renamed the bundle or moved a member out of it reported `REMOVE` for the bundle's skills. It now reports them `UNCHANGED`, except where the entry for #930 and #914 above still asks you to name the bundle with `--include`. `--migrate-from` away from such an entry carries the request, and `deploy.py check` counts those skills' tools as required. If the new skill brought a dependency of its own, that dependency counts as chosen only when no bundle of the source holds it or the home holds every member of its bundle, so a later `--all` never installs the rest of an opt-in bundle you never chose for it. If the installation requested no skill on its own (only bundles), the entry reads as before.
- Pull request: #882

### repo-cleanup reports a refused branch deletion, never searches through a link, and matches a branch's upstream by its exact name

- Level: patch, defect fixes bringing the commands in line with their documented rules.
- Contract: none
- User action: none. `delete-local`, and the sweep, now exit 1 when Git refuses to delete a branch, including one whose worktree was just removed with it, where before they exited 0 after printing `PRESERVED`. A worktree area reached through a link or junction, such as a `.claude` that is one, is no longer searched for leftover directories, and `remove-directory` refuses, with exit 1, a directory that resolves outside its area. A branch counts as pushed under its own name, and so as finished once the default branch holds it, only when its upstream is exactly `origin/<its name>`: a branch tracking `origin/feature/<its name>` or another remote is now kept.
- Pull request: #881

### review-insights finds every nearby reviewer disagreement and credits each guidance version only to its own reviewers

- Level: patch. These are defect fixes in a skill this release added. The report schema is unchanged.
- Contract: `docs/code-review-operations-contract.md` (the `synthesis-input:guidance-file` `path` and `reviewers` rows, now one line per pinned version, and the recommendation target's `path` row, which bounds a `move-to-script` path)
- User action: none. A report can show disagreements a nearby same-severity finding used to hide. A guidance file that reviewers were given at different versions now has one line per version, each naming only its own reviewers. A guidance file the checkout cannot read prints a `GUIDANCE_UNREADABLE` line, and the report falls back to the reviewer's commit instead of failing. A synthesis whose `move-to-script` path holds a control character, a quote, a backtick, `$`, or a backslash, or is longer than 260 characters, is refused, and every printed `TARGET` line stays on one line.
- Pull request: #880

### dotnet-dependencies applies a conditional Remove only to its frameworks

- Level: patch, a defect fix in this release's condition reader with no contract change: a `ProjectReference`, `Reference`, or `PackageReference` `Remove` under a condition no longer removes the item for every framework, so a project removed for one framework is read and walked for the others (no silent `MISSING`), and a project with no restore removes an item only where the condition holds for every framework it names.
- Contract: none
- User action: none
- Pull request: #879

### dotnet-dependencies evaluates a Choose once, when it is reached

- Level: patch, a defect fix with no contract change: a project whose target framework comes from a `Choose`, or from a `PropertyGroup` whose condition reads the framework it sets, now names the framework MSBuild picks, where before a `When` that set the framework it tested handed over to the `Otherwise`.
- Contract: none
- User action: none
- Pull request: #879

### The update script ignores git's repository variables in any case on Windows

- Level: patch, a defect fix with no contract change: `update.sh` now unsets git's repository-selecting variables whatever their case, so a lower-case `git_dir` in the shell no longer points the update at another clone.
- Contract: none
- User action: none
- Pull request: #844

### flag-review-finding corrects an open flag's category and rationale

- Level: minor. A new `edit` command; the flag store's schema and every existing command are unchanged.
- Contract: `docs/code-review-operations-contract.md` (the `flag-review-finding` row under Skill behavior)
- User action: none
- Pull request: #842

### audit-ai-config counts path-specific instructions as a Copilot CLI/app source

- Level: patch. A repository with only `.github/instructions/**/*.instructions.md` and a Copilot CLI or Copilot app target now reports `Copilot CLI/app: effective sources: .github/instructions` instead of the `ERROR` "no instruction sources available", and a repository that has them beside other sources lists them too.
- Contract: none
- User action: none
- Pull request: #841

### A condition whose processes could not be ended is no longer reported as one that could not run

- Level: patch, since a failure that already failed the review now says what happened.
- Contract: none.
- User action: none; a review whose condition script started but whose processes could not be ended now ends with `FAILED` and `Condition script started, but its processes could not be ended: <script>: The job's processes may still run: ...` (or `The group's processes may still run: ...` on Linux) in place of `Condition script could not run: ...`. Those processes may still be running, so check for them before rerunning the review.
- Pull request: #840

### analyze-skill-cost reports inline Python written with the interpreter token

- Level: patch. A bug fix: the `generated-code` cue now finds `{{PYTHON}} -c`, and `python -c` or `python3 -c` with interpreter options before `-c`, so a source-tree audit raises the MUST FIX the skill already described.
- Contract: none
- User action: none. An audit of a skill that runs inline Python may now report a MUST FIX it did not before.
- Pull request: #839

### github-activity-report refuses a search response whose count is not a non-negative integer

- Level: patch, a defect fix: a malformed response is refused rather than used.
- Contract: none
- User action: none
- Pull request: #838

### `curate-agent-memory` lists candidate directories when the configured one is missing

- Level: patch, a defect fix: `memory_audit.py resolve` now prints the `CANDIDATE <dir>` lines its documentation promised when a settings-named `autoMemoryDirectory` does not exist or settings name no usable directory, so the skill offers the memory directories it found instead of an empty list.
- Contract: none.
- User action: none.
- Pull request: #837

### review-insights reports consistency signals and reads guidance text

- Level: minor. The insights report (schema 9) gains `signals` and a "Consistency signals" Markdown section, the synthesis input gains `guidance-file`, `severity-drift`, `verdict-flip`, `reviewer-disagreement`, `guidance-overlap`, and `guidance-unsupplied` lines, and synthesized recommendations gain the `consolidate` and `move-to-script` types and a cheapest-fix order within each priority.
- Contract: `docs/code-review-operations-contract.md` (the insights report's `schema_version`, now `9`, and its new `signals` field; the signal tables: `insights.signals` and its `severity_drift`, `verdict_flips`, `reviewer_disagreements`, `guidance_overlaps`, and `unsupplied_references` rows; the recommendation `type` rows, which gain `consolidate` and `move-to-script`, with the new `merge` field and the `target` rows those types change; and the synthesis-input `guidance-file`, `severity-drift`, `verdict-flip`, `reviewer-disagreement`, `guidance-overlap`, and `guidance-unsupplied` lines)
- User action: none. An existing report reads as before and gains its signals when it is regenerated. To give the synthesis your guidance text, set the repository's `checkout_path` in the code-review configuration.
- Pull request: #835

### `deploy.py --debug` shows the traceback of a failure no command handled

- Level: patch, a defect fix with no contract change: the documented `--debug` and `DEPLOYER_DEBUG` behavior now holds for every failure.
- Contract: none.
- User action: none. A run with `--debug` or `DEPLOYER_DEBUG=1` that ends with a `FAILED` line now prints its traceback on stderr after it.
- Pull request: #830

### The deployment lock no longer treats a Windows process it cannot open as gone

- Level: patch, a defect fix: on Windows, a lock holder whose process `OpenProcess` refuses with an error other than an invalid parameter is now reported running with an unreadable start time instead of gone.
- Contract: none
- User action: none. A deployment that meets such a lock now stops with "Lock PID <pid> is alive but its start time cannot be read" instead of reclaiming it; if no deployment is running, remove the lock as the message says.
- Pull request: #828

### dotnet-dependencies labels a conditional assembly, project, or central-version reference with the frameworks that hold it, and leaves a Target's items out

- Level: patch. It is a defect fix with no contract change. A `Reference`, `ProjectReference`, or central `PackageVersion` under a framework condition, and the chains through it, are now labelled only with the frameworks it holds for, where before they carried every framework. An item inside a `Target` is no longer read as a reference; an `UNREADABLE` line names it. An `UNREADABLE` reason for a condition the script cannot evaluate now says what it did instead: an item left out, an `Update` not applied, or a `Remove` not made. A project with a `When` that has no `Condition` is reported unreadable.
- Contract: none
- User action: none
- Pull request: #834

### A plain `--all` keeps a chosen opt-in bundle's skills after v0.6.0 preserved a skill through its manifest upgrade

- Level: patch. It fixes a defect in this release's handling of a manifest v0.6.0 wrote.
- Contract: none
- User action: none. The affected home was deployed by v0.5.0 or earlier with an opt-in bundle, then by v0.6.0 while a skill was locally modified (preserved) or skipped. On such a home, the first `--all` after the source renamed the bundle, or moved a member out of it, used to report `REMOVE` for the bundle's skills. It now reports them `UNCHANGED`, except where the entry for #930 and #914 above still asks you to name the bundle with `--include`. `--migrate-from` away from such an entry carries the request, and `deploy.py check` counts those skills' tools as required. One exception: if that installation requested no skill on its own (only bundles), the entry reads as before.
- Pull request: #832

### update-pr-tracker refuses an override for a pull request it does not track, and marks overrides it no longer tracks

- Level: minor. A command that accepted any well-formed key now refuses one the tracker does not hold, the listing has a new line, and the tracker keeps a new file.
- Contract: `docs/code-review-operations-contract.md`, its new tracker record format (`tracker`)
- User action: run `update-pr-tracker` once after updating, before setting a status override. `override --set` reads the `tracker.json` record that each update now writes beside the code-review configuration, and refuses every key until an update has written it. After that, it refuses a key for a pull request the last update did not track. Existing overrides are kept, and the listing now marks each one whose pull request the tracker no longer holds as `OVERRIDE_UNTRACKED`, so you can clear the ones you no longer need.
- Pull request: #833

### A condition's file stays within its 32 KiB cap and holds the count the prompt states

- Level: patch, a defect fix with no contract change: the file a condition gives its specialists is the script's own bytes, cut before a character the cap splits, and its length is the count the prompt and the plan state, where before a split character or bytes that are not UTF-8 made it larger than both.
- Contract: none
- User action: none
- Pull request: #829

### A review comment's author, path, and url are never blank

- Level: patch, a fix that holds records to what GitHub's reader already writes.
- Contract: `docs/code-review-operations-contract.md`
- User action: none.
- Pull request: #827

### repo-cleanup cleans branches main already holds and asks about local-only worktrees, detached worktrees, and leftover directories

- Level: minor, new behavior, new questions, and a new command.
- Contract: `skills/repo-cleanup/SKILL.md` (the new `remove-directory` command, its `--plan` and `--path` arguments, and its `REMOVED`, `DELETED_DIR`, and `PRESERVED <path> <reason>` status lines; the sweep's new `CONFIRM_DETACHED <path> <sha>` and `ORPHAN <path>` lines and the worktree `CONFIRM_LOCAL` now carries; and the `REMOVED` line `delete-local` prints for a worktree it removes with its branch)
- User action: none. A sweep now deletes a branch pushed under its own name with no pull request when the default branch holds it and its remote branch, removing its clean worktree. It asks before removing a clean worktree whose local-only branch you delete (`CONFIRM_LOCAL` now carries the worktree's path), a clean detached worktree whose commit is on the default branch or a remote branch (`CONFIRM_DETACHED`), and a directory in the worktree area that Git no longer tracks (`ORPHAN`), all through the new `remove-directory` command. The summary gains "Detached (kept)", "Orphans (kept)", and "Orphans deleted".
- Pull request: #822

## v0.7.0

Level: minor.

### A plain `--all` keeps a chosen opt-in bundle's skills in a home v0.5.0 or earlier last deployed into

- Level: patch. It fixes a defect in this release's handling of a manifest from v0.5.0 or earlier.
- Contract: none
- User action: none. On a home whose last deployment was v0.5.0 or v0.4.0, the first `--all` used to report `REMOVE` for a chosen opt-in bundle's skills when that release's `--migrate-from` had written the entry or the source had renamed or regrouped the bundle. It now reports them `UNCHANGED`. `--migrate-from` away from such an entry carries the request, and `deploy.py check` counts those skills' tools as required.
- Pull request: #805

### dotnet-dependencies keeps a project's bare and versioned platform frameworks apart

- Level: patch, a defect fix with no contract change: a project declaring both `net8.0-windows` and `net8.0-windows10.0.19041.0` (or any platform with and without a version) now gets `PATH`, `WHERE`, `CONFLICT`, and `REACHES` lines for each framework under its own name, each with its own direct packages, where before one framework was dropped and the other carried both frameworks' direct references.
- Contract: none
- User action: none
- Pull request: #803

### The runtime canary fails a run that checked no runtime, Claude Code alone under --discovery-only included

- Level: patch, a contributor-facing tool fix with no contract change.
- Contract: none
- User action: none
- Pull request: #794

### The Copilot review and the MCP handshake read the repository they name whatever GIT_DIR the shell exported

- Level: patch, a defect fix: a user whose shell sets `GIT_DIR` no longer has the Copilot CLI review, the MCP handshake, or `deploy.py verify` start a program that reads another repository.
- Contract: none
- User action: none
- Pull request: #791

### dotnet-dependencies prints a route the SDK and the walk both find once, applies a Choose's first true When, and keeps an older restore's direct packages

- Level: patch, a fix to a skill new in this release.
- Contract: none
- User action: none
- Pull request: #789

### A user who migrated or deployed with an earlier release keeps the opt-in bundle skills they chose

- Level: patch. A defect fix with no contract change: a plain `--all` no longer removes a chosen opt-in bundle's skills because an earlier release recorded the request without its members, or migrated it away, or because a migration rewrote a bundle's recorded members.
- Contract: none
- User action: none
- Pull request: #787

### review-document skips a pull request document its fixture cannot hold and reviews the rest

- Level: patch. A fix: a document whose path is too long for its fixture's folder, or lies under `source-snapshot-text/`, is skipped before any fixture is written, as the contract promised.
- Contract: none
- User action: none. Such a document is reported as `SKIPPED <path> <reason>` while the others are reviewed; with `--document`, the build fails with that reason.
- Pull request: #773

### A branch whose edit landed at another place, or in a file the base had changed, is kept rather than force-deleted

- Level: patch, a defect fix with no contract change.
- Contract: none
- User action: none
- Pull request: #774

### A skill reads the repository it names whatever GIT_DIR the shell exported

- Level: patch, a defect fix: a skill, the deployer, and `update-coding-agent-skills` run git without the repository-selecting variables a shell or a git hook exported, so a user whose shell sets `GIT_DIR` or `GIT_INDEX_FILE` no longer has a skill read, clean up, or fast-forward the wrong repository.
- Contract: none
- User action: none
- Pull request: #777

### review-repository's conditions read headers only between hunks, follow a rename's old name, and hold diff paths to the snapshot

- Level: patch, a fix to a repository skill that contributors run, with no contract change.
- Contract: none
- User action: none
- Pull request: #769

### The runtime canary fails a run that could not list a runtime's skills or checked no runtime

- Level: patch, a contributor-facing tool fix with no contract change.
- Contract: none
- User action: none
- Pull request: #776

### An incremental re-review keeps a never-reviewed file in the record's uncovered list

- Level: patch, a defect fix in how a re-review reports and reviews coverage.
- Contract: none
- User action: none
- Pull request: #775

### dotnet-dependencies labels a conditional package only with the frameworks that hold it, keeps the chains the SDK cannot see, and reports a failed dotnet nuget why

- Level: patch, a fix to a skill new in this release.
- Contract: none
- User action: none
- Pull request: #772

### A plain --all keeps the skills an opt-in bundle request installed when the source regroups them

- Level: patch. A defect fix with no contract change: a bundle request stands for the members it installed, so renaming the bundle, moving a skill out of it, or migrating into a source that groups it differently no longer removes them.
- Contract: none
- User action: none
- Pull request: #768

### A validation policy check takes the runner's streams and environment as parameters, never patching them

- Level: patch, a contributor-facing validation fix with no contract change.
- Contract: none
- User action: none
- Pull request: #750

### The runtime canary does not ask a runtime to list a hidden dependency

- Level: patch, a maintainer-facing tool fix with no contract change.
- Contract: none
- User action: none
- Pull request: #749

### The seconds recorder reads validation legs under their old name as well

- Level: patch, a maintainer-facing tool fix with no contract change.
- Contract: none
- User action: none
- Pull request: #744

### A program a tool starts and leaves at once is now ended with the tool

- Level: patch, a defect fix with no contract change.
- Contract: none
- User action: none
- Pull request: #743

### dotnet-format reports a solution it cannot read instead of passing it over

- Level: patch. A defect fix: a `.slnx` that is not well-formed XML, or declares a `DOCTYPE` or an entity, ends the run with `FAILED <solution> cannot be read: <reason>`, where it used to be read as a solution owning no changed file.
- Contract: none
- User action: none, unless the repository holds such a `.slnx`; fix or remove it.
- Pull request: #751

### A file a sharing specialist reviews is no longer reported as unreviewed

- Level: patch, a defect fix in how a review reports coverage.
- Contract: `docs/code-review-operations-contract.md` (the reviewer manifest's `uncovered` row and the `record.review.coverage.uncovered_files` row)
- User action: none
- Pull request: #745

### A branch whose only unmerged change is whitespace is kept, and the merge proof by content works under any diff setting

- Level: patch, a defect fix with no contract change.
- Contract: none
- User action: none
- Pull request: #742

### A worktree's untracked files keep it even when status.showUntrackedFiles is no

- Level: patch, a defect fix with no contract change.
- Contract: none
- User action: none
- Pull request: #742

### dotnet-dependencies answers every target framework and every assembly name, and reports unreadable inputs and SDK failures

- Level: patch. These are fixes to a skill new in this release. Against the unreleased `main`, its lines name the target frameworks they hold for, `why` finds an assembly named unlike its package or named by a `Reference` whether or not `dotnet` is installed, a failed `dotnet nuget why` prints `SDK_FAILED`, `graph` takes `--project`, and a `PackageReference Update` item no longer counts as a reference.
- Contract: none
- User action: none
- Pull request: #740

### The code-review pipeline reads a quoted diff path holding a character above U+00FF

- Level: patch, a defect fix with no contract change: code-review-core's reader of a diff header's path now goes through skill-core's one decoder, so a quoted path holding a character above U+00FF, which the old reader failed on, is read as the file it names.
- Contract: none
- User action: none
- Pull request: #739

### review-document refuses a pull request document whose path a fixture cannot hold

- Level: patch. A fix: a document path the source snapshot's unsafe-path rules refuse is refused before it is written, as the snapshot would have left it out.
- Contract: none.
- User action: none. A pull request document with such a path is now reported as `SKIPPED <path> is not a path a fixture can hold: <reason>`, or, with `--document`, fails with that line.
- Pull request: #737

### A plain --all leaves out an opt-in bundle or skill that is installed only as another skill's dependency

- Level: patch. A defect fix with no contract change: `--all` keeps an opt-in item only when it was requested, by `--include`, the menu, or, for a bundle, a member requested on its own.
- Contract: none
- User action: none; to add an opt-in bundle or skill you never chose, run `python deploy.py --all --include <name>` or choose it from the menu.
- Pull request: #738

### Git fixtures in the regression suites no longer run git's automatic maintenance

- Level: patch, a contributor-only fix to the test base with no user-facing change.
- Contract: none
- User action: none
- Pull request: #698

### review-document takes a document stage

- Level: minor. A new `--stage draft|review|final` option on `review-document`, and a new optional `document_stage` field in a fixture's `pull.json`; without them, reviews are as before.
- Contract: `docs/code-review-operations-contract.md` (the fixture `pull.json`'s `document_stage` row)
- User action: none
- Pull request: #696

### A pull request merges only when validation passes on Linux as well as on Windows

- Level: patch. CI only: the required `Validation` check now needs the `Validation on Linux` job, and the Windows legs are named `Windows shard <index>/<count>, Python <version>`; nothing a deployment or a skill does changes.
- Contract: none
- User action: none
- Pull request: #695

### review-repository routes process identity and the program lookup to its trust-boundary reviewer

- Level: patch. A repository skill's routing, which no deployed skill or contract carries.
- Contract: none
- User action: none
- Pull request: #691

### review-document reviews the documents a pull request changes

- Level: minor. A new form of the skill's argument: a pull request as `owner/repo#number` or its URL, with `--document` to narrow it to one document.
- Contract: none
- User action: none
- Pull request: #693

### repo-cleanup refreshes or ignores a dangling origin/HEAD instead of switching to a stale branch

- Level: patch, a defect fix with no contract change.
- Contract: none
- User action: none
- Pull request: #690

### A skill under a category folder in the source is refused

- Level: minor. Before `1.0.0` this carries what would later be major for a source that nests skills under `skills/<category>/<name>`. This repository's source has none.
- Contract: none
- User action: none for this repository's source. A fork or other source that nested skills under a category folder moves each one to `skills/<name>` and groups them with a bundle in `source.json`.
- Pull request: #692

### The deployer's hints name python3 on Linux

- Level: patch, a defect fix with no contract change.
- Contract: none
- User action: none. On Windows nothing changes; on Linux every hint the deployer prints names `python3 deploy.py`.
- Pull request: #689

### A new opt-in skill, dotnet-dependencies, and a dotnet bundle holding it with dotnet-format

- Level: minor. A new skill and a new opt-in bundle in the selection menu; nothing existing changes shape.
- Contract: `skills/dotnet-dependencies`, `deploy-meta/dotnet-dependencies.json` (a new skill directory and its `required_vars`, which name only `PYTHON`)
- User action: none, unless you want the skill: run `python deploy.py --all --include dotnet` or choose the `dotnet` bundle from the menu.
- Pull request: #688

### dotnet-format is selected through the dotnet bundle, and a bundle any member of which is installed is kept by --all

- Level: minor. `--include dotnet-format` is refused once the skill is a bundle member, and an installation holding `dotnet-format` is completed by the next `--all`, which adds `dotnet-dependencies`; before 1.0.0 a renamed selection root is carried in a minor.
- Contract: none
- User action: a script or habit that runs `python deploy.py --all --include dotnet-format` changes it to `--include dotnet`; a plain `--all` on an installation holding `dotnet-format` needs nothing.
- Pull request: #688

### Linux is described, and its fresh install is checked

- Level: minor, a platform the deployer now describes and checks, with Windows unchanged.
- Contract: none
- User action: none on Windows; on Linux, deploy as "On Linux" in docs/installation.md describes, running the commands as python3, while Linux support waits for the maintainer's runtime canary run.
- Pull request: #685

### A worktree whose ignored paths are all regenerable caches is removed with them, and a preserved worktree's line names its ignored paths

- Level: minor. New behavior a user meets: a merged worktree holding only `__pycache__`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`, or `node_modules/.cache` paths, which a sweep used to preserve, is now removed with those caches, and the `REMOVED` fact and the summary's "Worktrees removed" row carry the caches deleted; a preserved worktree's reason names the ignored paths instead of only counting them.
- Contract: none
- User action: none; a worktree kept only for such caches is cleaned up by the next sweep.
- Pull request: #684

### A branch merged into a non-default base, or tracking its base, is classified MERGED

- Level: patch, a defect fix with no contract change.
- Contract: none
- User action: none; a sweep after updating deletes such a branch where it kept it as `PR status unverified` or `PR history unmatched`.
- Pull request: #682

### A branch whose tip was rewritten after its pull request squash-merged is classified MERGED

- Level: patch, a defect fix with no contract change.
- Contract: none
- User action: none; a sweep after updating deletes such a branch where it kept it as `PR history unmatched`.
- Pull request: #678

### Shipped skills name Python by the platform's command

- Level: minor, the interpreter rendered per platform for the Linux port; on Windows the rendered skills are unchanged.
- Contract: `deploy-meta/analyze-skill-cost.json`, `deploy-meta/audit-ai-config.json`, `deploy-meta/curate-agent-memory.json`, `deploy-meta/dotnet-format.json`, `deploy-meta/flag-review-finding.json`, `deploy-meta/github-activity-report.json`, `deploy-meta/repo-cleanup.json`, `deploy-meta/review-document.json`, `deploy-meta/review-insights.json`, `deploy-meta/review-prs.json`, `deploy-meta/update-pr-tracker.json`
- User action: none; the deployer supplies `PYTHON` itself, and on Linux a redeployment renders `python3` into the skills' commands and grants.
- Pull request: #677

### The deployer core runs on Linux

- Level: minor, a new platform in the deployer core; the README's support claim stays Windows.
- Contract: none
- User action: none on Windows; on Linux you can configure, deploy, and verify with an absolute POSIX `REPOS_ROOT`, but Linux is not yet supported: the code-review skills have not run a review there, since no model has run a skill on Linux through the runtime canary.
- Pull request: #671

### A script reaches a sibling skill's scripts through skill-core's sibling_scripts

- Level: patch. A contributor's script header changes: after the fixed line that puts skill-core on `sys.path`, a script, suite, or tool puts each other sibling there through `sibling_scripts` from skill-core's `skill_roots.py`, and validation fails on a hand-written path to a sibling's scripts and on a lookup the skill does not declare in `skill_deps`.
- Contract: none
- User action: none
- Pull request: #669

### One guarded reader for untrusted XML in skill-core

- Level: patch, a refactor with no change a user meets: the analyzer inventory and dotnet-format refuse and read exactly the documents they did.
- Contract: none
- User action: none
- Pull request: #664

### A repository reviewer's evaluation scenarios run

- Level: patch. A maintainer tool gains a scenario shape; nothing ships or changes for an installation.
- Contract: none
- User action: none
- Pull request: #667

### A git fetch that hits a brief network fault is retried

- Level: patch, a resilience fix with no contract change.
- Contract: none
- User action: none; a skill's `git fetch` or `git ls-remote` that hits a dropped connection, a failed TLS handshake, or a host briefly not found now retries for a few seconds and goes on, and one that still fails says how many retries it gave up after.
- Pull request: #665

### The release step that records the validation legs' seconds takes the median of several runs

- Level: patch. Maintainer-facing: "Before tagging" step 6 in `docs/releasing.md` now reads several runs and `tests/validation/job_seconds.json` records `runs` in place of `run`.
- Contract: none
- User action: none; the maintainer's release step changes, and nothing changes for an installation.
- Pull request: #663

### The snapshot runtime checks each blob and source hash in one place

- Level: patch, a refactor with no behavior change.
- Contract: none
- User action: none; behavior is unchanged.
- Pull request: #662

### Skills find tools where check does, and a supported pdftotext behind Git's bundled one is used

- Level: patch, a defect fix with no contract change.
- Contract: none
- User action: none; a tool only in WinGet's Links folder now runs in the skills too, and with Git Bash's bundled pdftotext ahead on PATH, a supported pdftotext further down is used and check names the bundled copy as skipped, or the refusal names every copy found when none is supported.
- Pull request: #660

### A validation job ended before its first line is reported as that termination and started once more

- Level: patch, a fix to the contributor validation runner with no contract change; a contributor now reads a `RETRY` line and a `RETRIED` block, or a `FAILED` block that names the termination status and command, where the run said `Command failed with exit code 2147483652`.
- Contract: none
- User action: none
- Pull request: #661

### This repository's reviewer asks for a test for each changed function no test names

- Level: patch, a new route in a repository skill that does not ship.
- Contract: none.
- User action: none.
- Pull request: #659

### This repository's reviewer checks the documents that name a changed script

- Level: patch. A repository skill's reviewer gains a route; nothing that ships changes.
- Contract: none
- User action: none
- Pull request: #657

### A condition script can read the diff and hand its specialists a file, and a specialist can share its files

- Level: minor. Additive: a specialists manifest may set `shares_files`, and a condition script finds the diff in `CODE_REVIEW_DIFF_FILE` and may write `CODE_REVIEW_CONDITION_OUTPUT` for the specialists it opens; existing manifests and scripts run unchanged.
- Contract: `docs/code-review-operations-contract.md` (the reviewer manifest's specialist, `uncovered`, and condition rows)
- User action: none
- Pull request: #656

### review-prs prepare starts fewer git processes

- Level: patch, an efficiency fix with no contract change.
- Contract: none
- User action: none
- Pull request: #649

### A condition script or Copilot CLI run no Windows job object can hold fails the review instead of running without one

- Level: patch, a defect fix that makes the code keep the guarantee the contract already states.
- Contract: none
- User action: none; a review whose condition script or Copilot CLI run Windows will not put in a job object now ends with `FAILED` and `Condition script could not run: <script>: it could not join a Windows job object: ...` or `GitHub Copilot CLI could not run: ...`, naming the call that failed, and should be run from a session whose job allows another inside it.
- Pull request: #651

### The hub guard applies inherited and exported git location variables

- Level: patch, a defect fix with no contract change.
- Contract: none
- User action: none; with the hub guard on, a git command run while `GIT_DIR`, `GIT_WORK_TREE`, or `GIT_COMMON_DIR` is inherited or exported is now judged by that variable, so one naming another repository is allowed with a note instead of judged by the working directory.
- Pull request: #650

### A tool that hangs stops the run at a deadline

- Level: patch, a new controlled failure with no contract change.
- Contract: none
- User action: none; a validator or git that hangs now ends the run after the deadline `TOOL_DEADLINE_SECONDS` in `deployer/platform_support.py` sets, refusing before any change or rolling back after one, as "A tool that does not finish" in `docs/recovery.md` describes.
- Pull request: #648

### PDF review finds a pdftotext in WinGet's Links folder, and names Xpdf versions as Xpdf does

- Level: patch, a defect fix with no contract change.
- Contract: none
- User action: none; a supported `pdftotext` only in WinGet's Links folder, which `deploy.py check` already reported, is now used for PDF review too, and the refusal and `check` name Xpdf versions as `4.00` to `4.06`.
- Pull request: #646

### The command policy reports a command whose program it cannot read

- Level: patch, a validation policy that ships nothing; deployed skills behave as before.
- Contract: none
- User action: none. A contributor whose script starts a command whose program validation cannot read names it with a literal or a lookup, or states why beside the code in the module's `COMMANDS_ALLOWED`.
- Pull request: #643

### Repository reviewers load with fewer git processes, and an oversized base document is refused before it is read

- Level: patch, a fix with no contract change: reviewer files are read in batches by blob id, and a base document over the changed-file limit is refused by its size without being read.
- Contract: none
- User action: none; a changed document whose base version is over the changed-file size limit still shows every line as added, with the same note.
- Pull request: #641

### A stopped recovery says whether each interrupted run was committed

- Level: patch, a report fix with no contract change.
- Contract: none
- User action: none; when recovery stops, the report now says for each interrupted run whether it was committed to the manifest (installed) or not (rolled back by the next deployment), instead of that nothing was deployed.
- Pull request: #635

### Closing a stopped streaming command no longer waits up to ten seconds on a program holding its output

- Level: patch, a defect fix with no contract change.
- Contract: none
- User action: none; a skill whose streaming command is stopped while a program it started holds its output now returns about a second later instead of up to ten.
- Pull request: #637

### Validation finds more platform-specific code and archive writes

- Level: patch. Validation only: the platform and filesystem-write policies find forms they missed; nothing a user deploys or runs changes.
- Contract: none
- User action: none
- Pull request: #638

### A transient GitHub failure on a read is retried, and one on a change is reported as an unknown outcome

- Level: patch, a resilience fix with no contract change.
- Contract: none
- User action: none; a skill's read that meets a brief GitHub 502, 503, 504, or dropped connection now retries a few times before it fails with `(gave up after N retries)`, and a request that may have changed GitHub fails as `unknown_outcome`, which asks you to check GitHub before repeating it.
- Pull request: #636

### The repository reviewer routes host, record, process, and PDF code to the trust-boundary specialist

- Level: patch, a repository skill change that ships to no installation.
- Contract: none
- User action: none
- Pull request: #633

### Remaining whitespace flattening in skill scripts uses the shared helper

- Level: patch. An internal refactor; the printed output is unchanged.
- Contract: none
- User action: none
- Pull request: #634

### A regression suite that runs git inherits the shared test base

- Level: patch, a test-infrastructure change that ships no behavior.
- Contract: none
- User action: none. A contributor whose Python suite runs git, itself or through a module it imports, bases its test classes on `git_test_base.GitTestCase` from skill-core; validation fails otherwise.
- Pull request: #632

### A script that fails unexpectedly ends with a FAILED line and exit 1 instead of a traceback

- Level: patch, a fix that brings every entry point under the script-results contract it already promised.
- Contract: the skill scripts' `FAILED` status line and exit codes ("Script results"), now also printed for an unhandled error and, with exit 130, for Ctrl+C
- User action: none; a script that fails in a way it did not foresee now prints `FAILED <type>: <message>` and exits 1 instead of a traceback, and Ctrl+C prints `FAILED interrupted` and exits 130.
- Pull request: #631

### Malformed files report one error shape

- Level: patch. Validators report a field of the wrong kind in one shape and refuse a few values they accepted by mistake; no format changed.
- Contract: none
- User action: none; a malformed configuration, record, flag store, state file, fixture, or reviewer manifest now prints `FAILED <path> must be <expected>, found <found>`, naming the field from its file's root, such as `config.repositories.owner/repo.reviewer.protocol_version must be an integer, found boolean true`; correct that field.
- Pull request: #630

### The duplication policy also compares module-level constants and compiled patterns

- Level: patch, a validation policy with no change an installation meets.
- Contract: none
- User action: none
- Pull request: #628

### The design document separates what holds today from what the port adds

- Level: patch. Documentation only.
- Contract: none
- User action: none
- Pull request: #626

### Contributor guidance describes what CI runs on a pull request

- Level: patch, contributor guidance only.
- Contract: none
- User action: none
- Pull request: #625

### The contract states how each reviewer prompt reaches the review comments and defines dispositions_only for closed conditions

- Level: patch. Documentation of existing behavior; the record format is unchanged.
- Contract: `docs/code-review-operations-contract.md` (the review-comment threat-model row and the `dispositions_only` field definition)
- User action: none
- Pull request: #627

### SECURITY.md names the stop at an installation pinned with --at

- Level: patch, a documentation correction with no contract change.
- Contract: none
- User action: none, unless the installation was deployed with `deploy.py --at`; it receives no fixes until you start `update-coding-agent-skills` with `--unpin`, or update the clone and run `python deploy.py --all --unpin`, and a vulnerability reporter does one of those first.
- Pull request: #624

## v0.6.0

Level: minor.

### The Copilot CLI host finds the program past an npm shim on PATH

- Level: patch, a defect fix with no contract change.
- Contract: none
- User action: none
- Pull request: #620

### A deployment without --at refuses to replace a pinned deployment until it passes --unpin

- Level: minor. A new refusal and a new `--unpin` option on `deploy.py`: over a deployment made with `deploy.py --at`, a deployment without `--at` stops before it changes anything unless it passes `--unpin`.
- Contract: none
- User action: none, unless the installation was deployed with `deploy.py --at`; to move it back to the clone's `HEAD`, run `python deploy.py --all --unpin` from the clone, or start `update-coding-agent-skills` with `--unpin` when it stopped with `PINNED`.
- Pull request: #622

### A skill the deployer leaves in place keeps its runtime adapter

- Level: patch. A fix: a preserved skill, and a skill kept because a preserved skill needs it, keep their runtime adapters under `~/.agents/skills` instead of losing them as obsolete.
- Contract: none
- User action: a user whose kept or preserved skill lost its adapter in an earlier deployment redeploys that skill once to restore it.
- Pull request: #621

### The skill evaluation judges reviewers on exact model IDs

- Level: patch, a correction to a manual development gate that ships nothing.
- Contract: none.
- User action: none.
- Pull request: #605

### The design document records the port's platform decisions and the repository's direction

- Level: patch. Documentation only: the design document gains decisions and a direction section; nothing changes for an installation.
- Contract: none
- User action: none
- Pull request: #603

### Condition scripts and Copilot CLI are bounded in stdin, output, and descendants

- Level: patch. A fix: a specialists manifest's condition script reads no stdin and runs with prompts turned off, a condition's failure detail keeps at most 64 KiB of each stream and Copilot's diagnostic at most 1 MiB, each naming what it cut, and every process either starts is ended with it on exit or timeout, so a timeout no longer waits on a process holding its output.
- Contract: none
- User action: none
- Pull request: #601

### Pull request titles carry a type, and validation is CI's job

- Level: patch. A contributor workflow change: validation holds pull request titles to a typed prefix, and local runs are targeted while CI runs the full suite; nothing changes for an installation.
- Contract: none
- User action: none
- Pull request: #602

### The merged-pull watermark is the UTC date

- Level: patch. A fix: the batch date and every merge and update date the watermark is compared with are UTC dates, so a pull request merged later on the UTC day of a batch run that found nothing pending stays eligible.
- Contract: `docs/code-review-operations-contract.md`
- User action: none; east of UTC a pull request merged late in the UTC day after an earlier batch run may have been skipped, and `/review-prs --pull <owner/repo#number>` reviews it.
- Pull request: #596

### update-coding-agent-skills stops at a deployment pinned with deploy.py --at until you pass --unpin

- Level: minor. A new status line, `PINNED <ref> <commit>`, and a new argument, `--unpin`, for `update-coding-agent-skills`.
- Contract: the `update-coding-agent-skills` status lines and arguments
- User action: none, unless the installation was deployed with `deploy.py --at`; then the update stops with `PINNED <ref> <commit>` and changes nothing, and to move back to `main` start it again with `--unpin` or run `python deploy.py --all` from the clone.
- Pull request: #600

### The deployer needs Python 3.11.4 or newer

- Level: minor. A raised tool floor, which would be major after 1.0.0: `deploy.py` refuses a Python older than 3.11.4, the first 3.11 release whose `tarfile` has the extraction filters `deploy.py --at` uses, and `python deploy.py check` reports one as `OUTDATED`.
- Contract: `deployer/tools.py`
- User action: none on Python 3.11.4 or newer; otherwise update Python before the next deployment, as "Installing the tools" in docs/installation.md says.
- Pull request: #598

### deploy.py --at refuses a link or an unsafe member by name

- Level: patch. A fix: a commit whose tree holds a symbolic link, a hard link, or a special file, or a member the extraction filter refuses, is refused with an `ERROR:` line naming the member and why, before anything is deployed, instead of ending in a traceback.
- Contract: none
- User action: none
- Pull request: #598

### The Copilot CLI review host reads its prompt on standard input and refuses an npm shim

- Level: patch. A fix: the Copilot CLI host gives Copilot its prompt on standard input instead of as the `--prompt` argument, and refuses a `copilot.cmd`, `.bat`, or `.ps1` found on `PATH`, falling back to WinGet's `copilot.exe` or failing with an error that names the path and says to install the program from WinGet or the GitHub release.
- Contract: none
- User action: update and redeploy so the host picks up the change; a user whose Copilot CLI came from npm installs it from WinGet (`winget install GitHub.Copilot`) or the GitHub release before the next Copilot CLI review.
- Pull request: #599

### A boolean, decimal, or container schema version is refused in review-insights and repo-cleanup

- Level: patch, because the readers now enforce the documented integer versions; no format or version changes.
- Contract: none.
- User action: none.
- Pull request: #597

### An atomic code-review write closes its descriptor once when it fails

- Level: patch. A fix: a code-review state or record write that fails while writing, syncing, or replacing no longer closes its temporary file's descriptor twice, which could close an unrelated file another thread had just opened.
- Contract: none
- User action: none
- Pull request: #595

### Generated release sections state their overall upgrade level

- Level: minor. Additive output: the release-note tool writes the largest documented entry level below the version heading, or an explicit no-entry summary, and refuses unreadable entry levels before writing.
- Contract: none.
- User action: none. Published sections stay unchanged; entry explanations and migration actions remain authoritative.
- Pull request: #558

### Invalid pending merge dates report the standard review-operation error

- Level: patch. A fix: `advance` reports `FAILED Pull <number> has invalid mergedAt` for malformed pending merge dates instead of an uncaught date-parser error, leaving state unchanged.
- Contract: none.
- User action: none.
- Pull request: #556

### Shared reviewers are told the existing repeat dispositions and permitted read roots accurately

- Level: patch. Correct contradictory guidance without changing accepted results or the enforced boundary.
- Contract: none.
- User action: none.
- Pull request: #545

### PDF review requires a supported, identifiable Xpdf or Poppler parser at runtime

- Level: minor before 1.0.0: raised tool floors and enforced extraction refusals would be major after 1.0.0; `check` also adds the `UNUSABLE` report group.
- Contract: `deployer/tools.py` (the provider-specific tool requirements), `skills/skill-core/scripts/pdf_tool.py` (Xpdf 4.06 and Poppler 26.10.0 maintained-release floors), and `docs/code-review-operations-contract.md` (runtime PDF probe/refusal guarantees; existing snapshot and record formats remain unchanged).
- User action: for PDF review, install or upgrade a trusted Xpdf or Poppler command-line parser to its provider's floor and put that directory before any older Git-bundled parser on PATH. Run `python deploy.py check` in the reviewing environment. No action is needed for reviews without PDFs; refused PDFs are explicit coverage gaps, never silent skips. Version gating is not sandboxing or a guarantee against native parser exploits. No package manager on Windows currently delivers a parser that meets either floor (Poppler from WinGet is 25.07.0 against 26.10.0, and Git's bundled Xpdf is 4.0 against 4.06), so PDF review needs Xpdf installed from its publisher and placed ahead of Git's `bin` directory on PATH until packages catch up.
- Pull request: #542

### Evaluation guidance follows the evaluator's authoritative options

- Level: patch. A guidance fix: the repository evaluation skill uses a generic model-name hint, refers to the evaluator's help for accepted names and defaults, and describes concurrency and per-session timeouts rather than a dated measurement.
- Contract: none.
- User action: none.
- Pull request: #541

### New review reports display supplied prose literally

- Level: patch, because this fixes report rendering without changing record formats or review decisions.
- Contract: none.
- User action: update the deployed skills to use the literal projection for newly written reports. Existing reports are left unchanged; supplied Markdown/HTML now displays as text rather than formatting or active content.
- Pull request: #538

### Copilot entrypoint reviewers share the prepared input and result rules

- Level: patch, because the host now follows the existing reviewer protocol without changing arguments, configuration, or stored formats.
- Contract: none.
- User action: update and redeploy the code-review operations bundle to pick up the host prompt; no configuration migration is needed.
- Pull request: #537

### Nested run-like source directories remain readable within the claimed review

- Level: patch. Fix a legitimate source-read denial by keeping the claimed review root authoritative rather than interpreting source directory names as run metadata.
- Contract: none
- User action: none
- Pull request: #536

### Guarded command values refuse smart double quotes

- Level: patch. Tighten the existing conservative quoted-value rule to reject PowerShell smart double-quote delimiters without changing the Bash-only guarded tool surface or the existing terminal-backslash rejection.
- Contract: none
- User action: none, unless manually supplying a source path or pattern containing U+201C, U+201D, or U+201E; those command values are refused.
- Pull request: #536

### Review trust documentation distinguishes author bytes from trusted infrastructure and compatibility from parser safety

- Level: patch. Correct the documentation of existing fixture, PDF extraction, and release-note approval boundaries without changing behavior or requirements.
- Contract: `docs/code-review-operations-contract.md` (trust-model prose only; no format table changes).
- User action: none. PDF parser policy changes remain deferred pending verified provider and version evidence.
- Pull request: #535

### Malformed review configuration and reviewer manifests fail without tracebacks

- Level: patch, because invalid inputs now follow the existing error contract without changing valid formats.
- Contract: none.
- User action: none; correct malformed fields to the documented types before retrying.
- Pull request: #534

### Legacy reviews with missing or non-string verdicts are offered for an initial review instead of crashing

- Level: minor, because requiring a string narrows a durable-data contract before 1.0.0; valid string legacy indexes remain readable.
- Contract: `docs/code-review-operations-contract.md`.
- User action: none for valid migrated reviews. For an affected pull request, run `review-prs --pull owner/repo#N` to create an initial structured review rather than `--re-review`; no stored index or report is rewritten.
- Pull request: #533

### Repository audit brief-write failures report FAILED instead of tracebacks

- Level: patch. A fix to the documented expected-error behavior for temporary-directory allocation and brief writes.
- Contract: none.
- User action: none. If a brief write fails, its FAILED reason names the path; remove the retained temporary directory after diagnosing the failure.
- Pull request: #532

### Coverage notes name repository-configured snapshot exclusions

- Level: patch. A report-text fix: **Not reviewed in full** now names the repository's `snapshot_exclude` alongside size, safety, and document-extraction causes; coverage and verdict behavior are unchanged.
- Contract: none
- User action: none
- Pull request: #531

### One prepared pull's dispatch-write failure no longer hides the others

- Level: patch, because this fixes failure isolation and cleanup without changing invocation or stored formats.
- Contract: none; restores the documented `FAILED <selector> <reason>` and independent-pull behavior.
- User action: none. When cleanup also fails, inspect or delete the unpublished run directory named in its failure.
- Pull request: #530

### The hub guard accepts attached upstream values without treating them as rename flags

- Level: patch. A fix: `git branch -uorigin/main` is allowed like `-u origin/main`; value boundaries are respected while actual `-m`, `-M`, and `--move` forms remain refused.
- Contract: none.
- User action: none.
- Pull request: #529

### Invalid include names and refused canary-home values exit as usage errors

- Level: patch. A fix to the documented CLI behavior: these invalid values now exit 2 with the standard `--help` diagnostic, before claiming the home or recovering a pending deployment.
- Contract: none.
- User action: none; scripts distinguishing exit statuses should treat these refusals as command-line errors rather than deployment failures.
- Pull request: #528

### The branch-protection check distinguishes missing issue configuration from read failures and accepts YAML comments

- Level: patch. Fixes incorrect exit codes for absent issue-template configuration and false drift reports for a whitespace-separated comment after `blank_issues_enabled: false`.
- Contract: none
- User action: none
- Pull request: #527

### Concurrent flag resolution preserves the first resolution and reports already resolved

- Level: patch. Fixes `flag-review-finding resolve` reporting `FAILED` when another caller resolves the flag first; it now prints `ALREADY_RESOLVED` and preserves the earlier resolution and timestamp. Insight decisions likewise report competing resolutions without claiming them in their histories. A blank resolution is now a validation failure for an already-resolved flag too: where v0.5.0 printed `ALREADY_RESOLVED` and exited 0, it now prints `FAILED Resolution is required` and exits 1, as it already did for an open flag.
- Contract: none.
- User action: none.
- Pull request: #526

### Review artifact hashes must be full SHA-256 digests

- Level: patch, fixing enforcement of the existing documented rule without changing a format.
- Contract: none.
- User action: None for records generated by the pipeline, which already writes full SHA-256 digests. Hand-built records or prior-review fixtures with invalid artifact hashes must supply the correct payload/report SHA-256 digests rather than commit hashes.
- Pull request: #525

### Invalid force-item names are refused before deployment recovery

- Level: patch. Fix the documented refusal behavior: an unknown `--force-item` exits 2 before the lock, startup recovery, canary-home claim, or selection prompt, with accepted names and the help hint, rather than reporting a failed deployment. Known names still have to belong to the selected run.
- Contract: none.
- User action: none.
- Pull request: #524

### Malformed review versions and repository paths are refused

- Level: patch, because validators now enforce the existing documented integer and repository-relative path contracts; no supported format or version changes.
- Contract: none.
- User action: none for valid suite-generated or hand-written files. If a hand-written file used `true` or a decimal version, replace it with its documented integer. If a repository-relative field starts with a Windows drive, replace it with the intended repository-relative POSIX path before retrying. There is no automatic coercion or migration of malformed data.
- Pull request: #523

### Memory indexes preserve entries whose Markdown targets contain parentheses

- Level: patch, because this repairs existing link preservation and makes generated targets round-trip without changing commands or report formats.
- Contract: none.
- User action: none.
- Pull request: #522

### Repository-code declarations use the same process reader as command validation

- Level: patch. A validation fix: `RUNS_REPOSITORY_CODE` is no longer rejected for supported `os`, `asyncio`, or skill-core client calls. Unused process imports no longer keep a stale declaration current, and unresolved callable aliases or unreadable f-string command prefixes fail explicitly.
- Contract: none.
- User action: none for existing shipped skills; contributors should remove stale declarations only when the script starts no process, and retain declarations for scripts that execute target-repository code.
- Pull request: #521

### Document evaluation base commits do not run user Git hooks

- Level: patch. A fix: throwaway document-base setup overrides global and template-installed hooks with an empty temporary hook directory; signing remains disabled.
- Contract: none
- User action: none
- Pull request: #520

### Interrupting recovery of a failed deployment releases the lock and keeps the journal

- Level: patch. A fix to documented behavior: Ctrl+C during immediate rollback or committed-run recovery exits 130 without a traceback unless debug output was requested; unexpected recovery exceptions are reported and exit 1. Both release the lock and retain the journal for a safe retry.
- Contract: none.
- User action: none; rerun the deployment to finish recovery.
- Pull request: #519

### Case-variant memory indexes are no longer audited as memories or added to themselves

- Level: patch. A fix: Windows stores whose index is named `memory.md` or `Memory.md` now exclude that file from memory enumeration consistently in audit and reindex.
- Contract: none
- User action: none
- Pull request: #518

### Contributor validation reads f-string commands instead of ignoring them

- Level: patch. Fixes the declared-tool and shared-client command-policy bypass for Python f-strings.
- Contract: none.
- User action: contributors whose scripts fail the corrected checks must keep the program name literal, declare nonstandard tools, and run Git/GitHub commands through skill-core's shared clients. No action for installed skills.
- Pull request: #517

### Repeated evaluation scenario names count once

- Level: patch. A fix: repeated `--scenario` options now select each scenario once in first-occurrence order, preventing duplicate records output and temporary-directory collisions during model runs.
- Contract: none
- User action: none
- Pull request: #516

### Memory audits recognize alternative link spellings consistently with index rebuilding

- Level: patch. A fix: `./rule.md` and Windows case-only `RULE.md` links identify `rule.md` in both audit and reindex, instead of causing false unindexed findings or missed duplicates. Reports keep the original target spelling.
- Contract: none
- User action: none
- Pull request: #515

### Validation resolves filesystem and command calls through simple assignment aliases

- Level: patch. Fixes validation missing calls such as `writer = open; writer(path, "w")` and `runner = subprocess.run; runner("git status")`, and reports ambiguous callable aliases instead of guessing.
- Contract: none.
- User action: none for installed skills. Contributors whose validation reports a callable alias must use a single resolvable binding and route writes or commands through the existing approved helpers.
- Pull request: #513

### Closed specialist conditions no longer reopen intentionally skipped review scope

- Level: patch. Fixes generic fallback and ignored-file coverage to honor the documented specialist matching behavior.
- Contract: `docs/code-review-operations-contract.md`
- User action: none.
- Pull request: #514

### Preserved skills retain their deployed skill dependencies

- Level: minor. Before 1.0.0 this carries a change that would be major: the ownership manifest advances to schema 8, which older deployers refuse. Supported schema 6/7 manifests migrate automatically at the atomic commit; recorded `skill_deps` retain the transitive closure, shared assets, and agents.
- Contract: `deployer/manifest.py`
- User action: none for an ordinary update. Use the updated deployer after migration. Missing historical edges conservatively keep other same-source skills until an unmodified or forced selected deployment refreshes exact edges. Redeploy the source if an earlier deployment already removed dependency files; migration does not recreate them.
- Pull request: #512

### PowerShell syntax validation includes uppercase and mixed-case extensions

- Level: patch. A fix: deployment now parses rendered `.PS1` and `.Ps1` files as it already parsed `.ps1`, rejecting malformed scripts before installation.
- Contract: none
- User action: none for valid sources; if deployment now reports a syntax error in a previously unchecked file, fix that script in its source and redeploy.
- Pull request: #511

### Community guidance is available locally

- Level: patch, because the change clarifies documentation and makes the existing default policy available in clones.
- Contract: none.
- User action: none.
- Pull request: #509

### `deploy.py --at <ref>` deploys a release or earlier commit without moving the clone

- Level: minor. A new deploy option.
- Contract: none
- User action: none; to step back from a regression, run `python deploy.py --all --at <tag-or-commit>` from the clone on `main`, which deploys that commit's skills with the current deployer and leaves the clone's `HEAD` where it is (`check` names the pin). The pin stays until you lift it: a deployment without `--at` refuses to replace it, and `update-coding-agent-skills` stops with `PINNED` and changes nothing, until either is given `--unpin` (`python deploy.py --all --unpin` from the clone, or the update started again with `--unpin`), which replaces the pinned deployment and reports `Replaced the deployment pinned with --at <ref>`, as the entries for #600 and #622 say.
- Pull request: #507

### The README names the project Coding Agent Skills and states the platform without a version

- Level: patch. Documentation only: the README's title and its platform sentence change wording, and no behavior changes.
- Contract: none
- User action: none
- Pull request: #503

### The code-review contract's failure line, inline seal, manifest rule, and coverage row match the code

- Level: patch. A documentation fix that states what the code already does; no behavior changes.
- Contract: `docs/code-review-operations-contract.md` now says a `check` or `finalize` failure names its run directory (threat model), the inline seal also skips a fixture's throwaway repository and `recorded.json` (inline reviewer row), a reviewer manifest names no file twice in a list and gives no file two roles (reviewer manifests), the suite profile catalogue is named without its members, and `coverage.unavailable_sources` also holds changed documents whose text extraction was refused (request coverage row).
- User action: none
- Pull request: #504

**Deferred.** The v0.6.0 release audit deferred its drift and polish findings to v0.7.0: #609, #610, #611, #612, #613, #614, #615, #616, #617, #618, and #619, and the comments it added to #567, #576, and #579.

## v0.5.0

### A status override of `incomplete` is refused as a computed state

- Level: patch. A fix: `incomplete`, the AI review state of an unchanged head whose review could not read every changed file, is refused as a dashboard status override, in any case and trimmed, as `missing`, `current`, and `stale` already were; a configuration that holds one fails every command that reads it with `FAILED Dashboard status override <owner/repo#N> duplicates a computed tracker state`.
- Contract: `docs/code-review-operations-contract.md`
- User action: none, unless that message names an override; then rename or remove that entry in `dashboard.status_overrides` in the code-review configuration file by hand, since `tracker_pipeline.py override --clear` validates the file first and refuses it too.
- Pull request: #450

### A Word finding's location names the nearest styled heading, never a body paragraph that starts with #

- Level: patch. A fix: a body paragraph starting with `#`, such as `#1 priority is latency.`, is no longer taken for a heading in a later finding's `location`, which names the nearest styled heading above the line; in the extracted text such a paragraph now starts with `\#`, as Markdown escapes it.
- Contract: `docs/code-review-operations-contract.md`
- User action: none
- Pull request: #452

### The code-review contract names review-document's behavior

- Level: patch. The contract gains a Skill behavior row for `review-document` stating what the skill already does, and its opening names the bundle's public skills by that table rather than counting them; no behavior changes.
- Contract: `docs/code-review-operations-contract.md`
- User action: none
- Pull request: #453

### A review-insights synthesis no longer lists a suite profile as a repository's guidance file

- Level: patch. A fix: a reviewer whose manifest routes a specialist to `suite:design-review` no longer makes the synthesis list that reference among the repository's guidance files, and a recommendation targeting it is refused as any other path outside the set is.
- Contract: none
- User action: none
- Pull request: #451

### source-search no longer prints a changed Word document's bytes as matches

- Level: patch. A fix: `source-search` searched the zip of a Word document the pull request changes and printed its compressed bytes as `MATCH` lines; it now leaves out every document the snapshot holds as extracted text, as the contract already said.
- Contract: none
- User action: none
- Pull request: #449

### Several changes around a long run of identical paragraphs diff as those changes alone

- Level: patch: a fix to match the documented behavior; two or more paragraphs changed in a Word document or PDF around a run of identical paragraphs or table rows, such as a form edited at both ends or a table of identical rows with some rows filled in, now diff as those lines alone (before, the whole run showed as removed and added once it passed 200 lines), so the reviewer reads only the changes and a re-review's scope is those changes; this lifts the known limit the previous release's note named, and only a pair whose fewest changed lines take more than two million steps to find, such as thousands of changed rows in one long table, is still matched as before.
- Contract: none
- User action: none
- Pull request: #407

### A repetitive document's diff and re-review scope show only the change made

- Level: patch: a fix to match the documented behavior; one paragraph inserted, deleted, or changed in a Word document or PDF whose other paragraphs repeat, such as a form or a table of identical rows, now diffs as that one line at any length (before, every line on one side of it, all of them above 200 lines), so the reviewer reads only the change and a re-review's scope is that change; a known limit remains: two or more changes around a run of more than 200 identical lines still show the whole run as changed, as before.
- Contract: none
- User action: none
- Pull request: #406

### review-document refuses an --output that is not empty, never replaces a report.md, and refuses an edit that only renumbers the same lines of text

- Level: patch: a fix to match the documented behavior; `build --output DIR` is refused when `DIR` exists and is not an empty directory (before, only one holding `fixture`), `report` refuses to replace a `report.md` already beside the fixture, and a Word document or PDF whose edit changes no line of text but moves its labels, such as an inserted empty paragraph, is refused as unchanged text instead of reviewed on a diff with no hunk.
- Contract: none
- User action: none. Name a new or empty `--output`, or omit it for a new temporary directory; pass `--base none` to review a document whose text did not change.
- Pull request: #403

### A PDF's page and line labels no longer depend on which pdftotext is on PATH

- Level: patch. The snapshot runs `pdftotext` with `-raw`, so Xpdf (bundled with Git for Windows) and Poppler both read a PDF one line per line of text, in the order the PDF draws its text; before, Xpdf joined a paragraph's lines into one, so a finding's `page <p>, line <l>` differed by tool. The contract's snapshot paragraph and threat-model row now say so, including where the two can still differ (a line whose pieces are drawn apart, such as a raised suffix).
- Contract: `docs/code-review-operations-contract.md`
- User action: none
- Pull request: #387

### review-document reviews a PDF from its path, as the text the optional pdftotext extracts

- Level: minor: an addition; `review-document` accepts a `.pdf` it refused before, reviews it through the design-review specialist, and reports each finding's place as `page <p>, line <l>`, as a pull request's review of a PDF already does.
- Contract: none
- User action: none. A PDF needs `pdftotext` on `PATH`, which Git for Windows bundles and Git Bash puts there; without it `review-document` refuses the PDF and names the tool.
- Pull request: #386

### A pull request's changed PDF is reviewed as the text an optional pdftotext extracts, and its review is INCOMPLETE without it

- Level: minor: an optional tool and an extracted format are added, the snapshot manifest and the finding `location` gain values a previous record never held, and a record written before stays valid.
- Contract: `deployer/tools.py` (the new `pdftotext` floor, 4.0) and `docs/code-review-operations-contract.md` (the snapshot's `extracted` format `pdf`, its text held in `source-snapshot-text`, and the `location` form `page <p>, line <l>`).
- User action: none. Git for Windows bundles a `pdftotext` that Git Bash puts on `PATH`; `python deploy.py check` reports it, and without it a review of a changed PDF is `INCOMPLETE` and names the tool.
- Pull request: #379

### review-document reviews a Word document from its path

- Level: minor. Additive: `review-document <path>` accepts a `.docx`, which it refused before, and reviews it as its extracted text through the design-review specialist, reporting each finding's place in the document; a Word document whose text cannot be extracted, has no text, or whose edit leaves its text unchanged is refused by `build` with a `FAILED` line naming why. Text files behave as before.
- Contract: the `review-document` argument `<path>`, which accepts a `.docx`, and its `SKILL.md` statements on routing and on reporting a finding's location.
- User action: none
- Pull request: #378

### analyze-skill-cost reports grants that match no command, and grants in a hidden skill

- Level: minor. A new output line: `skill_inventory.py tools` prints `IDLE_ALLOWED <entry>` for a scoped Bash or PowerShell pattern that matches no command in the skill's shell fences or code spans, and `HIDDEN_ALLOWED` for a hidden skill with any `allowed-tools`. The audit reports both as MUST FIX.
- Contract: none
- User action: none. A skill audited before this release may now show these MUST FIX findings: remove the grant, or show the command it is for.
- Pull request: #375

### A pull request's changed Word document is reviewed as its extracted text

- Level: minor: the snapshot manifest, its exclusion reasons, and the review record gain optional, additive items, and a record written before stays valid.
- Contract: the format tables in `docs/code-review-operations-contract.md`: `record.findings[].location`, the snapshot manifest's `extracted` object, and the `unextractable` exclusion reason, a coverage gap.
- User action: none. A review of a pull request that changes a `.docx` can now report findings in it, and is `INCOMPLETE` when its text cannot be extracted.
- Pull request: #374

### A repository entrypoint reviewer starts from one self-contained prompt

- Level: patch. Prompt wording: the entrypoint reviewer's prompt states the request's facts and the adapter result's contract inline, with the same input rules as a specialist's prompt, and the Copilot CLI host's prompt names the diff and the description untrusted. No record, configuration, or manifest format changes.
- Contract: none
- User action: none
- Pull request: #371

### Reviewers are given the pull request's description, and records keep how much of it they saw

- Level: minor. Additive: a new reviewer input, `PULL_REQUEST_BODY_FILE`, named in every prompt; the adapter request's `pull_request` gains `body_file`, `body_characters`, and `body_given`; the review record's `pull_request` gains the optional `body_characters` and `body_given`, which older records lack and stay valid without; a fixture's `pull.json` takes an optional `body`; and `validate-reviewer` prints a `BODY` line after each `PULL` line.
- Contract: `docs/code-review-operations-contract.md` format tables (adapter request, record, fixture pull request)
- User action: none. A repository entrypoint reviewer may read the request's `body_file` as untrusted data.
- Pull request: #366

### analyze-skill-cost measures the prompt a skill's script writes for a subagent

- Level: minor. Additive: `skill_inventory.py scan` prints new lines after each `RUNTIME_PROMPT`: `RUNTIME_PROMPT_SAMPLE`, `RUNTIME_PROMPT_READ`, and `REPLY_BOUNDED` for a skill whose source tree keeps a rendered sample under `docs/runtime-prompts/<skill>/`, or `RUNTIME_PROMPT_UNSAMPLED` with the reason when it has none. When `analyze-skill-cost` audits `review-prs`, `review-document`, or `review-insights` from this repository, the report shows each prompt's size, its reads, and whether it bounds the reply, and the standing suggestion to audit the prompt by hand is gone. Audited outside a source tree, as with a deployed copy, it still makes that suggestion and says why.
- Contract: none
- User action: none
- Pull request: #361

### The audit-ai-config MCP handshake ends within --timeout and frames each message with a line feed

- Level: patch. Fixes: `mcp_handshake.py` bounds each server from its start to its stop by `--timeout`, plus up to ten seconds for a killed server to be reported gone, so a server whose launcher leaves a program holding its output no longer holds the run until that program ends. Each message it sends ends with `\n` alone, where on Windows it ended `\r\n`. It runs servers through skill-core's bounded process layer, whose `streaming` gains an environment parameter and a whole-session time limit; those are internal additions, and the git client's use of `streaming` is unchanged. The `HANDSHAKE_*`, `CONFIG_*`, `SKIPPED`, `NO_SERVERS`, and `FAILED` lines are unchanged.
- Contract: none
- User action: none
- Pull request: #358

### Correction to the v0.4.0 notes: audit-ai-config changed more frontmatter verdicts than block scalars

- Level: minor, the level v0.4.0 carried this at; this release changes nothing here, and the entry completes that release's notes, which stay as published. The v0.4.0 entry "audit-ai-config reports unreadable files as findings, accepts block scalars, and prints each finding's line" named block scalars only. Since v0.4.0, audit-ai-config also reads quoted scalars, flow and block lists, and nested mappings in skill and agent frontmatter as YAML reads them: a quoted value no longer keeps its quotes, a nested mapping such as `metadata` is no longer an `ERROR` on each indented line, and a block list under an agent's `tools:` is no longer an `ERROR` with "tools must not be empty". Since v0.4.0 it also reports frontmatter it cannot read as YAML as an `ERROR` at its line: a value such as an unclosed quote at the key's line, and a list or mapping line indented out of place at that line, with the message "Frontmatter must use key: value entries, block scalars, block lists, or nested mappings".
- Contract: none
- User action: none, unless CI matches audit-ai-config's frontmatter findings; expect fewer `ERROR`s for the forms above and match the new message for unreadable frontmatter.
- Pull request: #358

### The release procedure refreshes the validate legs' measured seconds

- Level: patch. Maintainer-facing: "Before tagging" in `docs/releasing.md` gains step 6, `python -B tools/record_job_seconds.py`, which rewrites `tests/validation/job_seconds.json` from the latest successful `main` validate run, committed in the release pull request. Nothing changes for an installation.
- Contract: none
- User action: none. A maintainer cutting a release runs the new step.
- Pull request: #357

### A specialist in a reviewer manifest may set `model` and `effort` to null

- Level: minor. Additive: a specialist's `model` and `effort` accept `null`, meaning no setting, as an absent key does: the profile's model, else the session's, and the configuration's `reviewer_effort`, else the session's effort. `validate-reviewer`'s `ROUTE` line now shows the configuration's `reviewer_effort` for a specialist that sets no effort of its own. A previous release refuses a manifest with a null setting.
- Contract: `docs/code-review-operations-contract.md`
- User action: none
- Pull request: #355

### curate-agent-memory states that a `MEMORY.md` hook is cut to 150 characters, and dotnet-format states its `SOLUTION` line

- Level: patch. Documentation only; no behavior changes. This corrects the v0.4.0 entry that said a `>` or `|` block-scalar `description` is "read whole" in the rebuilt `MEMORY.md`. It is read past its header and through all its lines. The hook is then collapsed to one line and cut to 150 characters, as every description has been. dotnet-format's `SKILL.md` now gives the `SOLUTION <solution> <score>` line format that `resolve` already printed.
- Contract: none
- User action: none
- Pull request: #353

### audit-ai-config reports a missing manifest, an ownership marker, and an unreadable directory once, and the handshake resolves relative commands

- Level: minor, because before `1.0.0` the minor level carries changes that would be major later: finding messages a CI filter may match change. A conforming repository with a generator and no valid manifest gets one `scope` `ERROR` ("Manifest is missing, ..." or "Manifest is not a valid ai_config.py manifest, ...") instead of three "Manifest <field> differs from independently derived generator scope" errors. A missing ownership marker is reported only as `ownership` "Generated file missing embedded ownership marker"; parity's "Generated file missing ownership marker" and provenance's "Manifest-owned Copilot ... projection lacks an ownership marker" are no longer emitted. An unlistable agent directory is a `copilot-config` `ERROR` where the audit used to stop with a traceback. Markdown cells escape `|` and line breaks. The handshake resolves a command with a directory part against the server's `cwd`, so such a server may now pass, and a non-string `cwd` now fails.
- Contract: `audit-ai-config` report findings (the `scope`, `parity`, `provenance`, `ownership`, and `copilot-config` messages above) and Markdown findings rows; no status line (`RESULT`, `SUMMARY`, `HANDSHAKE_*`, `CONFIG_*`) changes.
- User action: none, unless CI matches the removed messages; match the `ownership` or new `scope` message instead.
- Pull request: #349

### The review-insights report and its synthesis files are stated in the behavior contract

- Level: patch. Documentation and tests: the contract's Formats section now has tables for `insights.json`, the synthesis input, context, and result, which were already written in this shape. `synthesize` reports a category finding assessment without a text reference as a problem instead of failing with a traceback.
- Contract: `docs/code-review-operations-contract.md`
- User action: none
- Pull request: #347

### A deploy command line whose options cannot run together exits 2 and names the --help to read

- Level: minor. A deployer exit code changes: `--include` without `--all`, `--take-over-source --dry-run`, `--canary-home` with `--dry-run`, `--migrate-from`, or `--take-over-source`, `--migrate-from --dry-run`, an invalid `--migrate-from` source ID or this source's own, and a `--force-item` the run does not install now exit 2 with `Run 'python deploy.py --help' for usage.`, where they exited 1 without it. The messages are otherwise unchanged.
- Contract: none
- User action: none, unless a script checks for exit 1 from one of these refusals; check for 2 instead.
- Pull request: #345

### --migrate-from refuses the options it used to ignore

- Level: minor. A deployer flag changes: `--migrate-from` with `--all`, `--include`, `--force`, or `--force-item` now stops before anything changes with a usage error (exit 2), where it migrated and silently ignored them. `--take-over-source` still combines with it.
- Contract: none
- User action: none, unless a script passes those options with `--migrate-from`; run the migration alone, then deploy with them.
- Pull request: #345

### An unreadable manifest, source.json, or metadata file is reported as unreadable

- Level: patch. A fix: a file the deployer cannot read, such as one another process holds, is reported as `Could not read ...` with its path and the operating system's reason, instead of as malformed content. The exit code stays 1.
- Contract: none
- User action: none.
- Pull request: #345

### review-insights reports are schema 8, and no recommendation ID is given twice

- Level: minor. A durable report format change with an automatic upgrade: `insights.json` gains `next_recommendation_number`, so a subject a regeneration drops never has its `REC-` ID given to another subject or a synthesized recommendation. This release reads reports of versions 1 to 7 and upgrades them when it writes them. A previous release refuses a version 8 report. Before `1.0.0` this is carried in a minor.
- Contract: none
- User action: none
- Pull request: #344

### review-insights records a decision before resolving its flags, and holds a lock while it writes a report

- Level: patch. A fix: an accepted decision is written to the report before its flags are resolved. A flag store failure partway now fails with a reason naming the flags left open, and the decision stays recorded with the flags it did resolve. Running the same `decide` or `decide-custom` again resolves the rest. Two runs on one report no longer lose each other's writes.
- Contract: none
- User action: none
- Pull request: #344

### synthesize --check refuses a recorded synthesis, and a flag outside the range names its finding

- Level: patch. A fix: `review_insights.py synthesize --check` now prints `FAILED` for a report whose synthesis is already recorded, as recording does. In the synthesis input, a `flag` line's `finding` names the finding even when its review is outside the range, and is null only for a flag that names none. A result may cite that finding.
- Contract: none
- User action: none
- Pull request: #344

### review-insights refuses a summary_root inside a skills directory

- Level: minor. A configuration that worked before can now fail: `report` refuses a `summary_root` inside `~/.claude/skills`, `~/.agents/skills`, or the suite's own skills directory, because files left there make the deployer see a skill as modified.
- Contract: none
- User action: if your code-review configuration's `summary_root` is inside one of those directories, move it elsewhere and move its reports with it.
- Pull request: #344

### audit-ai-config verdicts and output lines follow the runtimes' documented frontmatter and its references

- Level: minor, because before 1.0.0 the minor level carries changes that would be major later. Two verdicts turn a passing repository into `RESULT ERRORS`: `allowed-tools: []`, and a Codex `mcp_servers` that is not a table. The JSON `scopeStatus` stops printing internal `generator-scope-*` values, and the handshake prints `CONFIG_WARNING` for a non-table Codex entry.
- Contract: `audit-ai-config` status lines (`scopeStatus`, `CONFIG_ERROR`, `CONFIG_WARNING`).
- User action: none; CI that keyed on a `generator-scope-*` `scopeStatus` reads `manifest-declared-only` and the reason in the `scope` warning instead.
- Pull request: #341

### update-pr-tracker's override documents match what the command does

- Level: patch. Documentation and dashboard wording only; no status line, argument, or format changes. Two statements in the v0.4.0 entry "update-pr-tracker sets and clears status overrides with a validated command" are now known to be false: the command does not change "nothing else in the file" (it keeps every value but rewrites the file with sorted keys and two-space indentation, as `review_config.py write` does), and it does not clear an override whose pull request has closed on its own (an override lasts until you clear it, which works the same once the pull request has closed).
- Contract: none
- User action: none
- Pull request: #339

### Upgrade notes are written in the pull request body and generated into docs/upgrade-notes.md at release

- Level: minor. A contributor-facing change: a pull request states what it asks of a user who updates under `## Upgrade note` in its body instead of under `## Unreleased` in `docs/upgrade-notes.md`, which now holds only release sections that `tools/release_notes.py` writes before tagging. Validation reads the body in CI and the commit messages since the last tag, and fails on a non-version section of the notes file.
- Contract: none
- User action: none. Contributors with an open pull request that adds an entry under `## Unreleased` move it into the body's `## Upgrade note` after merging `main`.
- Pull request: #333

### A specialists manifest that gives a file two roles is refused

- Level: minor. Before `1.0.0` this carries what would later be major: a specialists manifest is refused with `Adapter declares a file more than once` when one repository file has two roles (a top-level resource, a specialist's profile, a specialist's own resource, or a condition script), such as a guideline listed both at the top level, where it is read from the trusted ref, and by a specialist, where it is read from the pull request's base, or when a specialist's `resources` list a file twice. Before, only a file listed twice in the top-level `resources` was refused, and the record silently took one source. Several specialists may still share a profile or a guideline, and several conditions a script. An entrypoint manifest is checked as before.
- Contract: `docs/code-review-operations-contract.md`
- User action: if `validate-reviewer` or a review now fails with `Adapter declares a file more than once`, keep the file in one role: a guideline the specialists apply in their own `resources`, a file every specialist may read in the top-level `resources`.
- Pull request: #324

### files_read no longer counts the snapshot's manifest, and the contract states the category check and adapter.name as they are

- Level: patch. A fix: a reviewer's `files_read` and `bytes_read` no longer count `source-snapshot.json` when the reviewer reads it, since the contract counts files of the snapshot and `review.snapshot.files` leaves the manifest out; earlier records may count it. The contract now says that a specialist finding's `category` must be a string even without `finding_categories`, as it has been checked since the specialist result was stated, and that `review.adapter.name` is `generic` whenever the suite's generic reviewer ran, a fallback included, and otherwise the manifest's `id`. The operations guide no longer says `snapshot_exclude` saves the tarball's download: GitHub's whole tarball is still downloaded and hashed, and exclusion saves the write.
- Contract: `docs/code-review-operations-contract.md`
- User action: none
- Pull request: #324

### repo-cleanup asks before deleting a closed pull request's branch, and a stopped cleanup's heading clears

- Level: patch. Fixes: a clean linked worktree whose pull request closed without merging is still removed, but its branch is now kept and offered on a `CONFIRM_LOCAL` line, as a local branch with no remote is, instead of deleted with the worktree; the summary lists it under `Closed PR (kept)`, and `delete-local` and `force-delete` delete it as before. A worktree whose pull request merged is removed and its branch deleted without asking, as before, and the documents now say so. A summary headed `cleanup stopped partway` now describes only the command that failed: a later `delete-local` or `force-delete` on the same plan that completes is headed `cleanup complete`, and so is `summary` after it.
- Contract: none
- User action: none
- Pull request: #326

### repo-cleanup reports every action it took, including before a failure

- Level: minor. New output lines and fixes: when a step fails partway through cleaning a repository, the sweep now prints the repository's `PLAN` and its summary of what was done before the failure, headed `cleanup stopped partway (<reason>); done before it:`, then its `ERROR`; `delete-local` and `force-delete` print the summary before a `FAILED` line the same way. A repository with no plan summary now shows `CHECKOUT switched` and its `FF_DEFAULT` line, whose values are `forwarded <sha>`, `failed <reason>`, `diverged <ahead> <behind>`, and `skipped <reason>` (`ok` is gone; a default branch already current prints none). The summary's default branch row says when the run fast-forwarded the branch or switched to it, a default branch not fast-forwarded because of changes is listed under `Fast-forward skipped`, and `quiet` now means nothing changed. `Gone with open PR` is now `Open PR (kept)` and lists every branch with an open pull request. `delete-local` and `force-delete` exit 1 when Git refuses a deletion. A sweep that cannot reach GitHub prints only `FAILED` and creates no plans directory. A worktree holding ignored files, such as a `.env`, is now preserved instead of removed with them, `release` protection matches in any letter case, and a branch name that is not UTF-8 is printed with U+FFFD instead of stopping the output.
- Contract: none
- User action: none. A worktree now preserved for its ignored files is removed by hand once they are no longer needed.
- Pull request: #307

### review-document reviews one text document from its file path

- Level: minor. A new skill in the `code-review-operations` bundle: `review-document <path> [--base none|committed] [--output DIR]` reviews a Markdown or other text document that is not in a pull request as a one-file fixture canary, sending a Markdown or plain-text document to the design-review specialist and any other text file to the generic reviewer. A file committed in a git checkout is reviewed against its committed version, so only the uncommitted change is judged; any other file is reviewed whole. It needs the code-review configuration, reads nothing from GitHub, and posts nothing. A `.docx` or PDF is refused until text extraction exists. An installation that has the bundle gets it on its next update. "Document reviews" in `docs/code-review-operations.md` describes it.
- Contract: `skills/review-document`
- User action: none
- Pull request: #321

### Review comments reach a prompt cut to 4,000 characters, and the report escapes a title and a comment as text

- Level: patch. A fix: a reviewer's prompt lists each open review comment's body cut to 4,000 characters, with its full length and `GITHUB_COMMENTS_FILE`, which holds it whole, named after the cut; a body used to reach the prompt whole, up to GitHub's 65,536 characters. The prompt also escapes the line separators U+0085, U+2028, and U+2029 inside a body. The report's **Title** row and each **Review Comments** excerpt escape every character Markdown or HTML reads as markup, so a link, an image, or a tag in a pull request's title or a comment renders as written. The threat model in the operations contract gains rows for comment bodies, the title, and the head branch's name, and every row now names a test in `test_adversarial_inputs.py`.
- Contract: none
- User action: none
- Pull request: #319

### Specialists manifests can name the suite's design-review specialist, and a fixture can carry a manifest

- Level: minor. Additive: a specialist's `profile` in a specialists manifest may now be `suite:design-review`, a profile the suite ships for design documents, read from `code-review-core`'s deployed references rather than the repository. A record whose reviewer used one names it in `review.adapter.source_hashes` under `suite:design-review`, with the SHA-256 of the file that ran; an earlier release reads such a record, but refuses a manifest that names a suite profile. A fixture's `pull.json` may name a `manifest_path` in its `base/` tree, which a fixture canary then reviews with, read from the base commit; without it the generic reviewer reviews the fixture as before. "Design documents" under "Specialist reviewers" in `docs/code-review-operations.md` shows the route and the finding categories.
- Contract: `docs/code-review-operations-contract.md`
- User action: none
- Pull request: #317

### An inline review's self-check and source commands match review-prs's grant

- Level: patch. A fix: each reviewer prompt now gives its self-check, `source-file`, and `source-search` commands with the script path spelled as the session started `prepare`, `${CLAUDE_SKILL_DIR}/../code-review-core/scripts/` filled in, instead of the resolved path. In Claude Code, an inline role's commands now match `review-prs`'s grant rather than asking each time. Writing a role's result still asks, because no skill grant can name the system temporary directory. "Inline reviews" in the operations guide gives the allow rule a headless session needs.
- Contract: none
- User action: none
- Pull request: #316

### source-search judges binary files by their bytes, not by the checkout's attributes

- Level: patch. A fix: on a lazy snapshot, `source-search` let the configured checkout's `.gitattributes`, `.git/info/attributes`, or `core.attributesFile` decide what was binary, so a text file one marked `-diff` or `binary` was never searched and a binary file one marked `diff` was. It now searches every file of the head as text and keeps a match only in a file the snapshot's own test (no NUL byte in the first 8,000 bytes) finds text, testing a file it lists to fetch the first time that file matches. Its output is unchanged, and no Git floor is added.
- Contract: none
- User action: none
- Pull request: #315

### validate-reviewer measures the snapshot route prepare takes and reads the reviewer where prepare does

- Level: minor. New output fields, a new flag, and fixes: `validate-reviewer` now measures the source snapshot on the route `prepare` would take, which its `SNAPSHOT` line names as `source=checkout-lazy` or `source=checkout` beside a new `fetchable=<n>` count. On the lazy route only the files `prepare` writes (the changed files, the analyzer settings, and the paths declared `reads` match) count against the 256 MiB size limit, and every file it lists counts against the file-count limit, so a repository whose unchanged files pass 256 MiB is no longer refused while `prepare` accepts it. For each `--pull` it now reads the reviewer through `prepare`'s fallback, from the default branch's tip or as the suite's generic reviewer when the base predates the review skill, instead of failing, and its `PULL` line ends with `reviewer=<source>`, the `review.adapter.source` the record would name, followed by `prepare`'s `NOTE` on the fallback. `--host`, as on `prepare`, names the runtime that decides an `auto` runtime, since an entrypoint reviewer on the Copilot CLI host gets a whole snapshot.
- Contract: `docs/code-review-operations-contract.md`
- User action: none
- Pull request: #313

### On Codex, review-prs notes a reviewer's model instead of asking for a Claude alias

- Level: patch. A fix: Codex's native delegation takes only its own model identifiers, so where a specialist's manifest or profile names `sonnet`, `opus`, `haiku`, or `fable`, `prepare` and `check` on Codex now print a `NOTE` naming the model in place of the `MODEL` line, as they do for an inline role, and the reviewer runs on the session's model. The record's `model` is the one the reviewer reports, as before. Claude Code still gets the `MODEL` line. An inline retry no longer prints a `MODEL` line either.
- Contract: none
- User action: none
- Pull request: #305

### dotnet-format stops at its time limit even when the formatter leaves a build host running

- Level: patch. A fix: the formatter now runs through skill-core's bounded runner, writing its output to a file rather than a pipe, so a process it starts and leaves holding that output, such as a build host, no longer keeps a check or a fix waiting past `--timeout` (570 seconds by default) on Windows. It reads no stdin and runs with the git, Git Credential Manager, and gh prompts turned off, as every other bounded command does. The output, the `LOG` file, and the exit codes are unchanged.
- Contract: none
- User action: none
- Pull request: #304

### A skill left in place keeps the agents it was deployed with

- Level: minor. A fix with an addition to the ownership manifest that the previous release still reads: each skill's manifest entry gains `agent_deps`, the agent files it was deployed with, and a deployment that leaves a locally modified skill in place, deselected, skipped, or preserved by an uninstall, keeps those agents and reports them as `KEEP`, as it already kept the skill's shared assets. Before, the agent was removed as `no selected skill needs it` while the preserved skill still started it. `MANIFEST_VERSION` stays 7; a previous release ignores `agent_deps` and drops it when it rewrites the entry.
- Contract: `deployer/manifest.py`
- User action: none. An installation updated across this change records a skill's agents at the next deployment that selects the skill and finds it unmodified; until then a preserved skill keeps no agent.
- Pull request: #303

### update-pr-tracker reports a GitHub call that failed instead of marking reviews stale

- Level: minor. A new status line and a fix: when a GitHub call a comparison needs fails for any reason but a missing commit, `tracker_pipeline.py update` no longer reads it as unknown evidence, which marked every affected review `stale`, offered it for re-review, and exited 0. Network and timeout failures now stop the run at once with `FAILED <reason>`, as authentication and rate-limit failures already did. Any other failure, such as HTTP 403, an SSO-withheld result, or a server error, prints the new line `PULL_FAILED <owner/repo#N> <error>` for each pull request whose comparison failed, then `FAILED <n> of <m> pull requests could not be compared; the dashboard keeps its previous rows`, and exits 1 without writing the dashboard or printing a `CANDIDATE`. `collect` treats the same failures alike while placing the user's review commit: a network or timeout failure stops the collection, and any other but a missing commit fails its repository with `REPOSITORY_FAILED`, where before it showed the Findings cell without what moved since the user's review. A missing commit or branch is still unknown, as before.
- Contract: none
- User action: none. An update that now fails names each pull request GitHub could not compare; rerun it once GitHub answers, or leave out a pull request that fails on every run with `--remove`.
- Pull request: #300

### update-coding-agent-skills leaves a clone on the branch it was found on when it stops

- Level: patch. A fix: when local `main` has commits that `origin/main` lacks, `update-coding-agent-skills` now stops with `NOT_FAST_FORWARD` before switching branches, so a clone found on another branch stays on it, and the lines after the status list those local commits instead of Git's error. When Git refuses the fast-forward itself after the switch, for an untracked file in its way, the clone is switched back, or a `still on main:` line says why it could not be. An update still switches the clone to `main` and leaves it there, as before.
- Contract: none
- User action: none
- Pull request: #294

### audit-ai-config asks before its MCP handshake starts a repository's servers

- Level: minor. A fix with a new output line: in Claude Code, `audit-ai-config` pre-approves only its audit engine, so the opt-in handshake, which starts each MCP server the repository configures, now asks for approval before it runs. `analyze-skill-cost`'s `skill_inventory.py tools` prints `REPOSITORY_CODE` for a command that runs a script declaring `RUNS_REPOSITORY_CODE` and is left to prompt, and `GRANTED_REPOSITORY_CODE` for one a grant covers, in place of `UNGRANTED` for such a command.
- Contract: none
- User action: none. Approve the handshake command when you have authorized the operational validation.
- Pull request: #299

### review-insights prints categories and analyzer names screened, and decides them as printed

- Level: patch. A fix: a `RECOMMENDATION` line's category and an `ANALYZER` line's tool and rule are printed on one line, with whitespace flattened and `?` for a double quote, backtick, `$`, backslash, or control character, so a value from a record never breaks the one-fact-per-line output or reaches a shell unquoted. `decide` takes the subject as printed or as recorded, and the skill passes every value in double quotes. A synthesized title is now refused for a control character too. Records and reports are unchanged.
- Contract: none
- User action: none
- Pull request: #293

### The review state refuses a merged_since that is not a date, and enumerate fails only that repository

- Level: patch. A fix: `validate_state` now refuses a repository's `merged_since` whose first ten characters are not a `YYYY-MM-DD` calendar date, as the review state table already said, so such a `state.json` fails with one `FAILED` line naming the repository instead of a traceback from `enumerate`. A watermark that still cannot be read when `enumerate` lists its repository ends in `REPOSITORY_FAILED` for that repository, and the command exits 1 after the batch, as for any other failed repository. Every watermark `advance` writes is such a date, so a state the scripts wrote is read as before.
- Contract: `docs/code-review-operations-contract.md`
- User action: none. A `merged_since` edited by hand to something else is now refused; correct it to a `YYYY-MM-DD` date, or remove it to start that repository again from today.
- Pull request: #295

### A status override may not name a section the tracker renders, such as `My PRs`

- Level: minor. A fix that would be major from `1.0.0`: `dashboard.status_overrides` now refuses every section name `update-pr-tracker` renders, trimmed and in any case, which adds `my prs` to the refused states; `to review`, `awaiting response`, `drafts`, `my pull requests`, `missing`, `current`, and `stale` stay refused. An override named `My PRs` was accepted before, and the dashboard then showed that section twice and dropped every authored pull request not overridden; a configuration holding one now fails to load.
- Contract: `docs/code-review-operations-contract.md`
- User action: none, unless an override's status is `My PRs` in any case. Then rename or remove it in the code-review configuration file by hand, since `tracker_pipeline.py override` validates the file before changing it.
- Pull request: #292

### The reviewer guard refuses a self-check whose script or run ends in a backslash

- Level: patch. A fix: in Claude Code, the reviewer guard now holds a `code-review-reviewer`'s self-check command to the rule its source commands already followed, so no quoted script or run may end in a backslash, which would escape its closing quote. The self-check the pipeline writes is allowed as before.
- Contract: `docs/code-review-operations-contract.md`
- User action: none
- Pull request: #262

## v0.4.0

### A specialist condition may declare the snapshot paths it reads, so its review keeps the lazy snapshot

- Level: minor. Additive: a condition in a specialists manifest may list `reads`, glob patterns of the snapshot paths its script opens besides the changed files, matched as `snapshot_exclude` is. When every condition a review runs declares them, `prepare` keeps the checkout route's snapshot lazy, recorded as `checkout-lazy`, and writes the paths they match beside the changed files and the analyzer settings; the script sees no other path. A condition without `reads` keeps the whole snapshot, recorded as `checkout`, as before. A path `snapshot_exclude` matches is never written, declared or not. `validate-reviewer` runs each condition on the snapshot a review gives it, so its `CONDITION` lines match the review's. A previous release refuses a manifest that has `reads`.
- Contract: `docs/code-review-operations-contract.md`
- User action: none. To use it, add `reads` to each condition of a repository's manifest and check the conditions with `validate-reviewer`; the "Specialist reviewers" section of `docs/code-review-operations.md` gives an example.
- Pull request: #251

### A review skill the base predates is read from the default branch's tip, or the generic reviewer runs, and the record names the reviewer's source

- Level: minor. Additive: a pull request whose base commit predates the repository's configured review `skill`, with no `trusted_ref` configured, no longer fails `prepare` with `does not exist at`. The skill is read from the default branch's tip as origin reports it; when the tip lacks it too, or is the pull request's head, the suite's generic reviewer reviews that pull request. `prepare` prints a `NOTE` for either fallback. Each record's `review.adapter` gains `source`: `generic`, `trusted-ref`, `base`, `default-branch`, or `generic-fallback`, which the report shows as **Reviewer source**. A reviewer with a `trusted_ref` or a `manifest_path`, and a pull request whose base has the skill, behave as before. A previous release refuses a record that has `source`.
- Contract: `docs/code-review-operations-contract.md`
- User action: none
- Pull request: #252

### update-pr-tracker sets and clears status overrides with a validated command

- Level: minor. An addition: `tracker_pipeline.py override` lists the configuration's `dashboard.status_overrides` (`OVERRIDE <owner/repo#N> <status>`, then `OVERRIDES <n>`), and with `--set owner/repo#N=STATUS` or `--clear owner/repo#N` changes them in one validated write, printing `SET`, `CLEARED`, and `WROTE <configuration>`. It changes nothing else in the file and fills in no default. It refuses a computed state, a malformed key, or clearing an override that is not set, and clears an override whose pull request has closed. `update-pr-tracker` now tells the agent to use it when you ask for a pull request to be shown under a status of your own.
- Contract: none
- User action: none
- Pull request: #250

### A repository's snapshot_exclude leaves files out of its review snapshot, and a changed one still makes the review INCOMPLETE

- Level: minor. Additive: a repository's entry in the code-review configuration may list `snapshot_exclude`, glob patterns of files to leave out of its source snapshot, such as resources, designer files, and generated reports; without it nothing changes. A matching file is recorded in the snapshot's manifest under `excluded_paths` with the new reason `configured`, on the lazy, whole, and tarball routes alike: it is never written, `source-file` prints `EXCLUDED <path> configured` for it, and `source-search` leaves it out. A changed file it matches is an unavailable source, so that review is `INCOMPLETE`. `validate-reviewer` fails on a pattern that matches a file the reviewer declares, and its `SNAPSHOT` line counts `configured` exclusions. Each record's `review.snapshot` gains `excluded`, the head's paths left out by reason, which the report's Snapshot row and a canary's `STATS` snapshot line show. A previous release refuses a record that has it.
- Contract: `docs/code-review-operations-contract.md`
- User action: none. To use it, add `snapshot_exclude` to a repository's entry and run `validate-reviewer` for a repository reviewer; "Configuration" in `docs/code-review-operations.md` gives an example.
- Pull request: #249

### The Copilot CLI host re-reads the source snapshot only as far as it changed since prepare

- Level: patch. Faster with the same guarantee: for a run the Copilot CLI host reviews, `prepare` stamps the source snapshot in `run.json` (one SHA-256 over the manifest's bytes and each written file's path, size, and modification time), and the host, before it starts Copilot, checks the structure and the stamp and re-hashes only the files a time cannot vouch for and any fetched file. A stamp that no longer matches, or a run prepared before this release, has every file re-hashed as before. At 25,000 files the host's check went from minutes to about a second, and `prepare` spends about a second taking the stamp.
- Contract: none
- User action: none
- Pull request: #241

### The code-review contract states the specialist result and the review state, and enumerate exits 1 after a failed repository

- Level: minor. Before `1.0.0` this carries what would later be major. The contract's Formats section gains tables for the specialist result each reviewer writes and for the review state `review-prs` keeps (`state.json`), and its opening paragraph names its one exception, `review-insights`' own report. A specialist result now fails its check, and its reviewer is asked to fix it, when it holds a field its prompt's output contract does not list, when it gives its findings as `comments` instead of `findings`, or when a finding's `category` is not a string; before, these were accepted, and the extra fields were dropped. `review_pipeline.py enumerate` exits 1 after printing any `REPOSITORY_FAILED` line, as the tracker's `collect` does; it still lists the other repositories and writes the batch. The generic reviewer's instructions now follow its prompt's output contract and no longer name the adapter schema. The contract now says that the configuration file takes no lock, and why. The unused `references/review-output-template.md` is removed.
- Contract: `docs/code-review-operations-contract.md`
- User action: none. Nothing in `review-prs` acts on `enumerate`'s exit code. A repository specialist profile that tells its reviewer to add fields of its own needs no change: the prompt's output contract replaces any format a profile gives, and the reviewer's self-check names a field that does not belong.
- Pull request: #239

### update-coding-agent-skills stops at a release even when local main has no release tag

- Level: patch. A fix: the `MAJOR_UPDATE` stop now applies when no release tag reaches local `main`, which counts as version 0.0.0 and prints as `MAJOR_UPDATE untagged..<target>` (and `CROSSED untagged..<target>` with `--cross-major`); before, such an installation updated across any release unchecked. A release tag is `vMAJOR.MINOR.PATCH` with an optional pre-release suffix, the highest one reachable counts, and a tag of another shape, such as `v2x.0.0`, is ignored instead of disabling the check. With no release tag on `origin/main` the update proceeds as before.
- Contract: none
- User action: none. An installation whose clone has no release tag on local `main` stops once at the next release and asks for `--cross-major`, like any installation behind a breaking release.
- Pull request: #234

### analyze-skill-cost reads each plain-scalar grant on its own and fails on a file that is not UTF-8

- Level: patch. Fixes: a plain-scalar `allowed-tools` such as `Bash(p), PowerShell(p)` is read as two grants, where it was one Bash grant that printed false `UNPAIRED_ALLOWED` and `UNGRANTED` lines. `skill_inventory.py tools` and `scan` print `FAILED cannot read <path>: not UTF-8 text` and exit 1 for a file that is binary or not UTF-8, instead of an empty result. `scan` also marks a prose line naming a subagent as an `agent` cue. The delegation and model rules moved to a reference the skill reads only when they apply.
- Contract: none
- User action: none
- Pull request: #201

### audit-ai-config reports unreadable files as findings, accepts block scalars, and prints each finding's line

- Level: minor. Before `1.0.0` this carries what would later be major: the JSON report's findings no longer carry `detail`, which was always empty, and the Markdown findings table gains a `Line` column between `Path` and `Message`. An undecodable skill, agent, or `.codex/config.toml` is now an `ERROR` finding where the audit used to stop with a traceback, a `|` or `>` block scalar in skill or agent frontmatter is read as YAML reads it instead of being an `ERROR` per line, `--root .` names the directory, and nested-file checks skip version-control and dependency directories.
- Contract: none
- User action: none, unless a script reads the JSON `detail` field or the Markdown table by column position; drop the field and count the new column.
- Pull request: #230

### dotnet-format formats .slnx solutions with the .NET SDK, reports a failed fetch, and splits a long file list

- Level: minor. An addition: `dotnet-format` finds `.slnx` solutions as well as `.sln` and formats a `.slnx` with the .NET SDK's `dotnet format`, because the deprecated `dotnet-format` global tool, still used for a `.sln`, cannot open one; `dotnet` is a new optional tool with a floor of 9.0.200, the first SDK that reads `.slnx`, which `python deploy.py check` reports. `dotnet_format_targets.py resolve` stops with a `STOP` naming the SDK when the chosen solution is a `.slnx` and `dotnet` is not installed, prefers a `.sln` over a `.slnx` that owns as many changed files, prints `FETCH_FAILED <reason>` after `REPO_ROOT` when `git fetch origin` fails or does not finish and goes on with origin as last fetched, and reports a missing or stalled git, or a repository git refuses, with git's own reason instead of "not inside a Git repository". `run_dotnet_format.py` formats a file list too long for one Windows command line in several runs within its one time limit, where it used to fail with a raw operating-system error.
- Contract: `deployer/tools.py`
- User action: none for a `.sln`. To format a `.slnx` solution, install the .NET SDK 9.0.200 or newer.
- Pull request: #202

### curate-agent-memory changes only a memory store and is granted no Write

- Level: patch. Fixes: `memory_audit.py delete` and `reindex` refuse a directory that holds no `MEMORY.md` or lies inside a skills directory, printing one `FAILED <dir> ...` line and changing nothing, where they used to act on any directory. A `>` or `|` block-scalar `description` is read whole in the audit report and the rebuilt `MEMORY.md`, instead of as the `>-` header. The skill no longer grants `Write`; it edits with `Edit`, so creating a new destination file asks first.
- Contract: none
- User action: none. A memory directory Claude Code writes holds `MEMORY.md`; one that has lost it needs an empty `MEMORY.md` before `reindex` rebuilds it.
- Pull request: #200

### A review's snapshot from a checkout holds only the changed files, and reviewers fetch the rest

- Level: minor. An addition: on the checkout route `prepare` writes only the changed files and the analyzer settings into the source snapshot and lists every other file of the head with its blob id; each reviewer prompt names two commands of `code-review-core/scripts/review_source.py`, `source-file`, which writes a file from the commit by its blob id, and `source-search`, which runs `git grep` at the commit, and the reviewer guard allows both for the reviewer's own role. `review.snapshot.source` gains the value `checkout-lazy`, which an earlier release refuses to read, and `files_read` counts fetched files. The Copilot CLI host, and a specialists manifest whose routed specialist has a `when` condition, still get the whole snapshot, recorded as `checkout`. A fixture canary's repository now lives in its run until `finalize`.
- Contract: `docs/code-review-operations-contract.md`
- User action: none. The pipeline, the commands, and the reviewer guard deploy together with `code-review-core`.
- Pull request: #227

### deploy.py check also reports Git and Claude Code with their versions

- Level: minor. An addition: `check` lists `Git` (used by every skill; `MISSING` when it is not on `PATH`, which leaves deploying possible) and `Claude Code` (optional) with their versions, so its output is all the bug template asks for besides the model. Neither has a floor, and no other line changes.
- Contract: `deployer/tools.py`
- User action: none.
- Pull request: #231

### --force-item names an agent without its .md and refuses a name the run does not install

- Level: minor. A deployer flag changes: `--force-item` now accepts an agent's own name, such as `code-review-reviewer`, as well as its file name, and a run given a `--force-item` that matches no item it installs stops before anything changes, listing the names it accepts, where it used to ignore the name and deploy without replacing anything.
- Contract: none
- User action: none, unless a script passes `--force-item` a name that the run does not install; correct the name or drop it.
- Pull request: #224

### A batch review lists only the pull requests its watermark can still select

- Level: minor. An addition: `enumerate` prints `LISTED <repository> scan=<full|watermark> pages=<n> pulls=<n> read=<n> candidates=<n>` before each listed repository's `PULL` lines. A repository with a watermark now lists its open pull requests and its closed ones from the most recently updated back to the watermark, instead of its whole history, and only the pull requests that can still be selected are looked up in the archive. Which pull requests are selected does not change: a merged pull request is judged by its merge date, as the contract now states.
- Contract: none
- User action: none. A repository without a watermark lists its whole history once, as before, and `advance` then records one.
- Pull request: #216

### update-pr-tracker compares commits four at a time and prints how many GitHub calls it made

- Level: minor. An addition: `tracker_pipeline.py update` prints `GITHUB_CALLS <n>` after `UPDATED`. It now compares commits four at a time and reads a commit's file tree only when the two comparisons list the same files, so a pull request whose files differ is a change even where GitHub cannot list the repository's tree in full, which was unknown before.
- Contract: none
- User action: none.
- Pull request: #215

### Review records measure the source snapshot and what each reviewer read

- Level: minor. An addition: every new record carries the optional `review.snapshot` (its source, `checkout` or `tarball`, its files and bytes, and the seconds `prepare` spent fetching, materializing, and writing prompts) and, per reviewer, `files_read` and `bytes_read`, null when no guard counted its reads, as for an inline reviewer. An earlier release refuses to read a record that has them. The report gains a **Snapshot** row and a **Files read** column, `run.json` gains `snapshot` and `reads`, and a canary's `finalize` prints `STATS` lines. The reviewer guard now writes each role's read log in the run's `work` folder.
- Contract: `docs/code-review-operations-contract.md`
- User action: none. Records written before this release have neither field and read as before.
- Pull request: #206

## v0.3.0

### review-insights synthesizes findings and flags into targeted recommendations

- Level: minor. Additions: `report` writes a sealed synthesis input, context, and prompt beside `insights.json` and prints `SYNTHESIS_PROMPT`, `SYNTHESIS_RESULT`, `SYNTHESIS recorded`, or `SYNTHESIS skipped` before its other lines; the new `synthesize` command and its `VALID`, `PROBLEM`, `SYNTHESIZED`, `TITLE`, `TARGET`, `CHANGE`, `RATIONALE`, and `SYNTHESIZED_COUNT` lines; the `TOPIC`, `ASSESSMENT`, `ADDRESSED_BY`, and `FINDING` lines after each category recommendation once a synthesis is recorded; `decide-custom`; and, replacing the custom-candidate `ANALYZER` and `EXAMPLE` lines, which `report` no longer prints, one `CUSTOM_CANDIDATES` line with its `PATTERN`, `PATTERN_ASSESSMENT`, and `PATTERN_ADDRESSED_BY` lines; `decide --synthesized TITLE`; and report schema version 7, whose `synthesis` field and `synthesized` recommendations an earlier release refuses to read. The skill now starts one subagent per report to write the synthesis. The new `scope` command prints `CURRENT_REPOSITORY` or `NO_CURRENT_REPOSITORY` and `DEFAULT_SET`, and the skill, given no repository or set inside a configured checkout or its worktree, asks whether to analyze that repository or the default set.
- Contract: `docs/code-review-operations-contract.md`
- User action: none. Run `review-insights` again for a range to get its synthesis; a report written before this release has none until it is regenerated.
- Pull request: #190

### A specialists manifest can have findings name the kind of problem instead of the reviewer

- Level: minor. An addition: the optional top-level `finding_categories` in a specialists manifest, and `fallback_finding_category`, the one of them reviewers use when no other fits. With it, every reviewer gives each finding a `category` from the list, `check` refuses a finding without one, and records keep it; without it, nothing changes. An earlier release refuses a manifest that sets it.
- Contract: `docs/code-review-operations-contract.md`
- User action: none. To group findings by kind in records and in `review-insights`, add `finding_categories` to the manifest; reviews before then keep their reviewer-named categories.
- Pull request: #189

### Each skill declares which runtimes run it, and the runtime canary checks the declaration

- Level: minor. An addition: every `deploy-meta` file declares `runtime_support` (`full`, `partial`, or `none` for Claude Code, Codex, and Copilot CLI), `docs/skills.md` prints it as "Runtime support", and the runtime canary prints `NOT_ATTEMPTED` and `MATRIX` lines and exits 1 when a run disagrees with it. The deployer now refuses a source whose `runtime_support` is malformed; a source without one deploys as before.
- Contract: none
- User action: none. Before relying on a skill from Codex or Copilot CLI, check its row: the code reviews and the user-only skills run there in part.
- Pull request: #184

### review-prs runs canaries of local fixtures, as initial reviews and re-reviews

- Level: minor. Additions: `review-prs --canary --fixture DIR [--re-review --prior RECORD]` and the pipeline's `prepare --canary --fixture DIR [--re-review --prior RECORD]`, whose failure prints `FAILED <directory> <reason>`; the fixture's `pull.json` format; and the `fixture` field of `run.json`. A canary's `finalize` no longer reads the flag store, as a canary was documented never to.
- Contract: `docs/code-review-operations-contract.md`
- User action: none.
- Pull request: #179

### Reviews run inline where subagents cannot start, and specialists manifests no longer need agent-delegation

- Level: minor. Additions: `prepare --inline`, the `next-role` command and its `INLINE`, `INLINE_ROLE`, and `INLINE_DONE` lines, and the optional `review.dispatch` field every new record carries (`subagents`, `copilot-host`, or `inline`), which an earlier release refuses to read. A relaxed rule: a specialists manifest may leave `agent-delegation` out of `required_capabilities`, and then its specialists also run inline. On Copilot CLI, a review by the generic reviewer or by a specialists manifest without `agent-delegation` now runs inline instead of failing.
- Contract: `docs/code-review-operations-contract.md`
- User action: none. To let a specialists manifest run on Copilot CLI, remove `agent-delegation` from its `required_capabilities`; a manifest that keeps it runs only as subagents, as before.
- Pull request: #3

### flag-review-finding refuses a finding the archive does not have and lists a pull request's findings

- Level: minor. An addition and a refusal, carried in the pre-1.0 minor: the new `findings` subcommand prints `FINDING` lines; `add` now fails on a finding ID that is not of the form `F001` or that the named review does not have, which it used to save as a flag that never linked; and a flag store whose `finding_id` is not a string or null fails to load instead of crashing later. `review-insights` counts a finding and its repeats once and reports an outcome only when a later review judged it, so a regenerated report can show smaller counts.
- Contract: `docs/code-review-operations-contract.md`
- User action: none, unless a hand-edited flag store holds a `finding_id` that is neither a string nor null. Then every command that reads it prints `FAILED Flag finding ID is invalid`; set that value to null or the finding ID.
- Pull request: #165

### A review without checkout_path fails when GitHub's tarball is not the commit's exact tree

- Level: patch. A fix: the snapshot could leave out a changed file or hold bytes the commit does not hold.
- Contract: none
- User action: none, unless `prepare` prints `FAILED` saying GitHub's tarball is not the commit's exact tree. Then set `checkout_path` for that repository.
- Pull request: #141

### Item names the file system treats as one are one item, and the deployer's own suffixes are reserved

- Level: minor. A deployment that was accepted can now be refused, carried in the pre-1.0 minor. A source whose shared asset is a case variant of another source's item, such as `guide.md` beside `Guide.md`, is refused as a collision, and a name ending in `.deploying-bak` or containing `.tmp.` is refused for every kind of item.
- Contract: none
- User action: none for the skills this repository ships. Before updating, rename in its source any shared asset of your own whose name differs only in case from an item another source deploys, ends in `.deploying-bak`, or contains `.tmp.`, and deploy; the manifest reader refuses an entry with a reserved name.
- Pull request: #157

### A changed path no reviewer prompt can carry safely is an unavailable source

- Level: patch. The field's format is unchanged; it now also lists a changed path with a control character, a backslash, or an absolute, empty, `.`, or `..` segment, which no reviewer is given, so the review is `INCOMPLETE` instead of failing or reaching a prompt.
- Contract: `docs/code-review-operations-contract.md`
- User action: none.
- Pull request: #142

## v0.2.0

### init-ai-config is removed on update

- Level: minor. Major-level, a removed skill, carried in the pre-1.0 minor.
- Contract: `skills/init-ai-config`
- User action: none. Updating removes it; `audit-ai-config` stays.
- Pull request: #83

### update-coding-agent-skills stops at MAJOR_UPDATE on every v0.1.x installation

- Level: minor. While the major version is 0, a raised minor is the breaking component, so `v0.2.0` stops every `v0.1.x` installation.
- Contract: none
- User action: start `update-coding-agent-skills` again once with `--cross-major` after reading these notes.
- Pull request: #32

### deploy.py verify requires Codex CLI 0.88.0 or newer

- Level: minor. Major-level, a raised tool floor, carried in the pre-1.0 minor. Deployment is unaffected; `verify` reports an older Codex CLI as `OUTDATED` and fails.
- Contract: `deployer/tools.py`
- User action: update Codex CLI to 0.88.0 or newer before running `python deploy.py verify`.
- Pull request: #72

### The hidden skill-core skill is added

- Level: minor. A new skill, deployed as a dependency of the skills whose scripts share its modules; it is not offered for selection.
- Contract: `skills/skill-core`
- User action: none.
- Pull request: #104

### The code-review formats are stated as tables, and the unreferenced schemas are removed

- Level: patch. No script read the removed schemas, and the tables state the formats the code already enforced.
- Contract: `docs/code-review-operations-contract.md`, `skills/code-review-core/references/flag-record.schema.json`, `skills/code-review-core/references/legacy-review-index.schema.json`, `skills/code-review-core/references/review-config.schema.json`, `skills/code-review-core/references/review-record.schema.json`, `skills/code-review-core/references/review-request.schema.json`, `skills/code-review-core/references/reviewer-manifest.schema.json`
- User action: none.
- Pull request: #60

### The code-review formats gain optional fields

- Level: minor. Additive: a review record's `schema_version` stays 1, and records without a finding ledger stay valid and read as having no history. A reviewer's output no longer has to carry `prior_dispositions` when the request has no prior findings and may mark a finding as a `repeats` of another; the configuration gains the optional `model_names`; a re-review request's carried findings gain `flags`; trusted reviewer files are hashed as their exact committed bytes.
- Contract: `skills/code-review-core/references/review-adapter.schema.json`, `docs/code-review-operations-contract.md`
- User action: none. A `review-insights` report written before shows `-` in its new columns until it is regenerated.
- Pull request: #47, #67, #80, #82
